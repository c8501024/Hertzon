"""Planar MoM on a board that ends at its outline (setup option Board "As drawn", hertzon_mom.BoardModel).

The infinite board of planar.py has no edge and a ground plane without end. Here the board ends where it is drawn, and
so does the ground, which may have any shape or be missing: antennas on small boards or at the board edge, ground planes
with slots. The model is read in the same way, with these differences:

- Board: one dielectric layer of any outline (boxes and other prisms along z, holes included).
- Metal: Perfect E or Finite Conductivity on the two faces of the board. Vias go from face to face.
- Ports: Lumped Ports, either a vertical sheet from the ground on the bottom up to a line on top, or a sheet across a gap
  in the metal of one face. The S-parameters are referred to the port impedance.
- Fields: surface currents of both faces and the far field in all directions, at the solution frequency and, with "Save
  far fields", at every frequency of a sweep. There are no E and H fields in the volume.
"""
from __future__ import annotations

import json
import time

import numpy as np

from .planar import Extractor, PlanarError, PlanarModel, SeveralLayers, _bbox, _plan_segment, _plan_spread, _polys, \
    face_polygon, is_horizontal

THICKNESS = 35e-6             # m: metal without a thickness (as in edge_loss)
F_MIN = 1e6                   # Hz: single precision ends below
MOST = 12000                  # unknowns up to which a new setup starts as drawn: 6 GB of memory, a minute on four cores


class BoardExtractor(Extractor):
    """Reads a built design as one board with an edge."""

    open_space = "the space around the board is open"

    def flat_region(self, dt, zf: float):
        """Union of the flat faces of a body at the height zf."""
        from shapely.ops import unary_union
        from ..kernel import occ as K
        out = []
        for f in K.object_faces(dt):
            flat, zz = is_horizontal(f, self.tol)
            if flat and abs(zz - zf) < max(self.tol, 1e-9):
                out.append(face_polygon(f, self.tol))
        return unary_union(out).buffer(0)

    def stack(self, diel):
        import gmsh
        from shapely.ops import unary_union
        slabs = []
        for o, dt, mat in diel:
            b = _bbox(dt)
            h = b[5] - b[2]
            outline = self.flat_region(dt, b[2]) if h > self.tol else None
            vol = sum(gmsh.model.occ.getMass(d, t) for d, t in dt if d == 3)
            if outline is None or outline.is_empty or abs(vol - outline.area * h) > 1e-3 * vol:
                raise PlanarError(f"'{o.name}': the board must be a flat plate with vertical sides for the planar solver")
            slabs.append((b[2], b[5], *self.eps(mat, o.name), o.name, outline))
        lo, hi = slabs[0][:2]
        for s in slabs[1:]:
            if abs(s[0] - lo) > self.tol or abs(s[1] - hi) > self.tol:
                raise SeveralLayers(f"'{s[4]}' and '{slabs[0][4]}' lie at different heights. A board as drawn has one "
                                    "dielectric layer; for more layers set 'Board' to 'Infinite' in the solution setup or "
                                    "use a 3D FEM solution type")
            if abs(s[2] - slabs[0][2]) > 1e-9 or abs(s[3] - slabs[0][3]) > 1e-9:
                raise PlanarError(f"'{s[4]}' and '{slabs[0][4]}' are different dielectrics side by side: a board as drawn "
                                  "has one material")
        board = unary_union([s[5].buffer(1e-7) for s in slabs]).buffer(-1e-7) if len(slabs) > 1 else slabs[0][5]
        if len(_polys(board)) > 1:
            raise PlanarError("The dielectric bodies are separate boards; the planar solver has one")
        er, tand, names = slabs[0][2], slabs[0][3], sorted(s[4] for s in slabs)
        x0, y0, x1, y1 = board.bounds
        self.notes.append(f"Board as drawn: {self._mm(x1 - x0)} x {self._mm(y1 - y0)}, {self._mm(hi - lo)} er {er:.4g} tan d "
                          f"{tand:.3g} ({', '.join(names)}). It ends at its outline, open space around it")
        return [float(lo), float(hi)], [{"h": float(hi - lo), "er": er, "tand": tand, "names": names}], board

    def outer_ground(self, live, z, footprint, per_if: dict, names: dict) -> None:
        """The ground is what is drawn: the outer faces of the model are open, the underside of the board included."""

    def vertical_metal(self, obj: str, b) -> None:
        self.errors.append(f"'{obj}': {b.kind} on a vertical face. The planar solver has metal on the two faces of the board "
                           "and vias; use a row of vias for a plated edge")

    def finish(self, layers, metal, names, sig, vias) -> PlanarModel:
        metal = {i: g for i, g in metal.items() if not g.is_empty}
        if 1 not in metal:
            raise PlanarError(f"No metal on the top face of the board (z = {self._mm(self.z[1])}): assign Perfect E or "
                              "Finite Conductivity to the sheets of the circuit")
        model = PlanarModel(z=list(self.z), layers=layers, planes=[], metal=metal,
                            metal_names={i: sorted(names.get(i, ())) for i in metal})
        model.board, model.outline = self.footprint, tuple(float(v) for v in self.footprint.bounds)
        model.sigma = self.conductivity(sig, [], names)
        model.thickness = self.thickness() if model.sigma else None
        for v in vias:
            if abs(v["z0"] - self.z[0]) > self.tol or abs(v["z1"] - self.z[1]) > self.tol:
                self.errors.append(f"Via '{v['name']}': it must go from the bottom to the top face of the board")
            else:
                model.vias.append({"x": v["x"], "y": v["y"], "r": v["r"], "n": 8, "from": 1, "to": 0, "name": v["name"]})
        if 0 not in metal:
            self.notes.append("No metal is drawn on the bottom of the board: there is no ground plane")
        model.ports = self.ports(model)
        self.other_notes()
        if self.errors:
            raise PlanarError("The model has parts the planar solver does not support:\n- " + "\n- ".join(self.errors))
        model.notes = self.notes
        return model

    def thickness(self) -> float:
        """Thickness of the metal: of the boundaries that use one (the smallest), else 35 um."""
        found = set()
        for b in self.design.boundaries:
            if b.enabled and b.kind == "Finite Conductivity" and b.props.get("UseThickness", "True") == "True":
                try:
                    found.add(float(np.real(self.ev.value(b.props["Thickness"]))))
                except (KeyError, ValueError):
                    pass
        found = {t for t in found if t > 0}
        if len(found) > 1:
            self.notes.append(f"Metal of different thickness: {self._mm(min(found))} is used for all of it (loss at the "
                              "edges)")
        return min(found) if found else THICKNESS

    # ---- ports ----------------------------------------------------------------------------------------------------
    def ports(self, model: PlanarModel) -> list[dict]:
        from .bridge import lumped_impedance
        out = []
        for e in self.design.ports():
            if e.kind != "Lumped Port":
                self.errors.append(f"Port '{e.name}': a board as drawn has Lumped Ports only, a vertical sheet from the "
                                   "ground up to the line or a sheet across a gap in the metal")
                continue
            faces = [f for _, f in self.faces_of(e)]
            if not faces:
                self.errors.append(f"Port '{e.name}' has no faces")
                continue
            z = complex(lumped_impedance(self.ev, e.props))
            if abs(z.imag) > 0 or z.real <= 0:
                self.errors.append(f"Port '{e.name}': the planar solver needs a real port impedance")
                continue
            if e.props.get("PortParasitics", "None") != "None":
                self.notes.append(f"Port '{e.name}': De-embed port parasitics is not used by the planar solver")
            b = _bbox([(2, f) for f in faces])
            try:
                p = self.wall_port(e, faces, b, model) if b[5] - b[2] > self.tol else self.gap_port(e, faces, b, model)
            except PlanarError as err:
                self.errors.append(f"Port '{e.name}': {err}")
                continue
            out.append({"name": e.name, "number": self.ev.integer(e.props["PortNumber"]), "kind": e.kind,
                        "zref": float(z.real), **p})
        out.sort(key=lambda q: q["number"])
        if not out and not self.errors:
            raise PlanarError("The planar solver needs at least one port")
        return out

    def wall_port(self, e, faces, b, model) -> dict:
        """A vertical sheet from the ground up to the metal on top."""
        from shapely.geometry import Point
        A, B = _plan_segment(faces)
        w = float(np.hypot(*(B - A)))
        if w <= self.tol or _plan_spread(faces, A, B) > 10 * self.tol:
            raise PlanarError("the port face must be flat")
        if abs(b[2] - self.z[0]) > self.tol or abs(b[5] - self.z[1]) > self.tol:
            raise PlanarError(f"a vertical port must reach from the bottom of the board (z = {self._mm(self.z[0])}) up to "
                              f"its top (z = {self._mm(self.z[1])})")
        n = np.array([B[1] - A[1], A[0] - B[0]]) / w
        ref = 0.5 * (A + B)
        for i, what in ((0, "ground on the bottom"), (1, "metal on top")):
            g = model.metal[i].buffer(self.tol) if i in model.metal else None
            side = [g is not None and g.contains(Point(*(ref + s * 0.02 * w * n))) for s in (1.0, -1.0)]
            if not any(side):
                raise PlanarError(f"there is no {what} of the board at the port. Draw it as a sheet with Perfect E or Finite "
                                  "Conductivity")
        d = -n if side[0] else n                      # out of the line on top
        return {"ref": (float(ref[0]), float(ref[1])), "dir": (float(d[0]), float(d[1])), "width": w, "interface": 1}

    def gap_port(self, e, faces, b, model) -> dict:
        """A flat sheet across a gap in the metal of one face, from its reference side to the driven metal."""
        from shapely.geometry import Point
        from shapely.ops import unary_union
        from ..model.objframe import global_points
        i = self.interface(0.5 * (b[2] + b[5]), e.name)
        if i is None or i not in model.metal:
            raise PlanarError("there is no metal on its face of the board")
        P = unary_union([face_polygon(f, self.tol) for f in faces])
        R = P.minimum_rotated_rectangle
        if P.is_empty or P.area < 0.999 * R.area:
            raise PlanarError("a port across a gap must be a rectangle")
        c = np.array(R.exterior.coords)[:4]
        mid, sides = c.mean(0), (c[1] - c[0], c[2] - c[1])
        line = e.props.get("IntegrationLine", "").strip()
        if line:
            a, z = (np.asarray(q, float)[:2] for q in global_points(self.design, e, "IntegrationLine", self.ev))
            v = z - a
        else:                                         # across the two sides that touch metal
            g = model.metal[i].buffer(10 * self.tol)
            ends = [all(g.contains(Point(*(mid + s * 0.5 * v))) for s in (1.0, -1.0)) for v in sides]
            if sum(ends) != 1:
                raise PlanarError("set its integration line, from the reference side to the driven metal")
            v = sides[ends.index(True)]
            v = v if v[np.argmax(abs(v))] > 0 else -v
        along = [abs(v @ s) / max(np.hypot(*v) * np.hypot(*s), 1e-30) for s in sides]
        k = int(np.argmax(along))
        if along[k] < 0.999:
            raise PlanarError("its integration line must run straight across the gap")
        gap, w = float(np.hypot(*sides[k])), float(np.hypot(*sides[1 - k]))
        d = sides[k] / gap * np.sign(v @ sides[k])
        ref = mid - 0.5 * gap * d
        return {"ref": (float(ref[0]), float(ref[1])), "dir": (float(d[0]), float(d[1])), "width": w, "gap": gap,
                "interface": i}


def board_geometry(model: PlanarModel) -> dict:
    """The geometry dictionary of hertzon_mom.BoardModel."""
    from shapely.geometry import mapping
    polys = lambda i: [mapping(g) for g in _polys(model.metal[i])] if i in model.metal else []
    ports = []
    for p in model.ports:
        q = {k: p[k] for k in ("name", "width")} | {"ref": list(p["ref"]), "dir": list(p["dir"])}
        ports.append(q | ({"gap": p["gap"], "layer": ("bottom", "top")[p["interface"]]} if "gap" in p else {}))
    return {"h": model.layers[0]["h"], "board": mapping(model.board), "polys": polys(1), "ground": polys(0),
            "vias": [{k: v[k] for k in ("x", "y", "r", "n")} for v in model.vias], "ports": ports}


def too_large(model: PlanarModel, f: float) -> bool:
    """A board as drawn has more than MOST unknowns at the frequency f, with the mesh Fast. They grow with the frequency:
    lower ones first, so a frequency far too high takes no long mesh."""
    from hertzon_mom import BoardModel
    for g in (f / 16, f / 4, f):
        o = BoardModel(model.geometry(), model.layers[0]["er"], fmax=g).layout
        ring = o.ring(0.95 * g, g)
        if sum(p.n for p in (o.top, o.bottom, ring) if p) + ring.nt > MOST:
            return True
    return False


def solve_board(model: PlanarModel, f0: float, sweeps: list, mesh_level: str = "Fast", log=None, with_fields: bool = False,
                far_fields: tuple = ()) -> dict:
    """solve_model of a board as drawn. All frequencies are solved together, so the sweeps share their matrices. 'fields'
    has (BoardSweep, its frequency numbers) of the solutions with currents and far fields."""
    from hertzon_mom import BoardModel
    log = log or (lambda s: None)
    names = ["LastAdaptive"] + [name for name, _ in sweeps]
    grids = [np.array([f0])] + [np.asarray(fr, float) for _, fr in sweeps]
    f, at = np.unique(np.concatenate(grids), return_inverse=True)
    if f[0] < F_MIN:
        raise PlanarError(f"A board as drawn needs frequencies above {F_MIN / 1e6:g} MHz")
    layer, z0 = model.layers[0], np.array([p["zref"] for p in model.ports], float)
    out = {"times": {}, "fields": {}}
    try:
        t = time.time()
        m = BoardModel(model.geometry(), layer["er"], layer["tand"], sigma=model.sigma, fmax=float(f[-1]),
                       mesh_level=mesh_level.lower(), thickness=model.thickness or THICKNESS)
        out["times"]["mesh"] = time.time() - t
        faces = [p for p in (m.layout.top, m.layout.bottom) if p]
        log(f"Planar mesh: {sum(len(p.t) for p in faces)} triangles on the metal ({mesh_level.lower()} mesh)")
        if (n := sum(p.n for p in faces)) > MOST:
            log(f"{n} unknowns on the metal alone: a board of this size with a ground under all of it is solved faster with "
                "the setup option Board 'Infinite'")
        t = time.time()
        r = m.sweep(f, z0=z0, power=with_fields, log=log)
    except MemoryError as e:
        raise PlanarError(f"Out of memory: {e}. Use the mesh Fast, a lower highest frequency, or 'Board' = 'Infinite'") from e
    except ValueError as e:
        raise PlanarError(str(e)) from e
    out["unknowns"], seconds = int(r.unknowns), time.time() - t
    for name, grid, k in zip(names, grids, np.split(at, np.cumsum([len(g) for g in grids])[:-1])):
        out[name] = (grid, r.s[k], np.tile(z0.astype(complex), (len(grid), 1)))
        out["times"]["single" if name == "LastAdaptive" else name] = seconds
        if with_fields and (name == "LastAdaptive" or name in far_fields):
            out["fields"][name] = (r, k)
    return out


def port_fields(model: PlanarModel, r, k: int) -> dict:
    """The surface currents at frequency number k of a result as planar.save_port_fields stores them: {port number:
    {'layers': [(z, currents)]}}."""
    return {int(p["number"]): {"layers": [(float(model.z[i]), r.currents(k, j, sheet)) for i, sheet in
                                          ((1, "top"), (0, "bottom")) if i in model.metal]}
            for j, p in enumerate(model.ports)}


def save_board_fields(store, model: PlanarModel, f0: float, results: dict, sweeps: list, info) -> None:
    """Currents at the solution frequency and the far fields of every result; far fields of sweeps that have none any
    more are removed. Logs where the power goes."""
    from .planar import save_port_fields
    r, (k0,) = results["LastAdaptive"]
    save_port_fields(store, "LastAdaptive", f0, port_fields(model, r, k0), model.geometry())
    for name in sweeps:
        if name not in results:
            for old in [store.folder / f"huygens_{name}.npz", *store.folder.glob(f"farfield_*_{name}.npz")]:
                old.unlink(missing_ok=True)
    for name, (res, ks) in results.items():
        save_sources(store, name, model, res, ks)
    for j, p in enumerate(model.ports):
        b = {n: 100 * float(v[k0, j]) for n, v in r.balance.items()}
        info(f"Power at {f0 / 1e9:.6g} GHz into port {p['number']}: {b['radiated']:.1f} % radiated, {b['copper']:.1f} % lost in "
             f"the metal, {b['substrate']:.1f} % in the substrate, {b['reflected']:.1f} % reflected"
             + (f", {b['ports']:.1f} % to other ports" if len(model.ports) > 1 else ""))


def save_sources(store, label: str, model: PlanarModel, r, ks) -> None:
    """huygens_<label>.npz: what radiates at the frequencies number ks of a result for 1 W into each port, for
    sphere_fields: the arrays of BoardSweep.sources and the powers."""
    ks = np.unique(ks)
    ho = {"planar": np.array([1]), "board": np.array([model.z[0]]), "stamp": np.array([int(time.time() * 1000) % 2 ** 31]),
          "numbers": np.array([int(p["number"]) for p in model.ports])}
    blocks = []
    for i, src in enumerate(r.sources(ks)):
        names = {}
        for name, x in src.items():
            if name == "h":
                names[name] = float(x)
            elif name == "er":
                names[name] = [complex(x).real, complex(x).imag]
            else:
                arrays = x if isinstance(x, tuple) else (x,)
                names[name] = [f"src_{i}_{name}_{j}" for j in range(len(arrays))]
                ho.update((key, a.astype(np.complex64) if np.iscomplexobj(a) else a) for key, a in zip(names[name], arrays))
        blocks.append(names)
    for k, at in enumerate(ks):
        ho[f"freq_{k}"] = np.array([r.f[at]])
        s = abs(r.s[at]) ** 2
        for j, p in enumerate(model.ports):
            ho[f"Prad_{k}_{p['number']}"] = np.array([r.balance["radiated"][at, j]])
            ho[f"Pacc_{k}_{p['number']}"] = np.array([1 - s[:, j].sum()])
    ho["blocks"] = np.array([json.dumps(blocks)])
    store.save_npz(f"huygens_{label}.npz", **ho)


def sphere_fields(huy: dict, res: dict, shape: tuple, Tg: np.ndarray, Pg: np.ndarray, R=None) -> dict:
    """planar.sphere_fields of a board as drawn: the field in all directions, all frequencies at once."""
    from hertzon_mom.board import C0, far_fields
    blocks = []
    for names in json.loads(str(huy["blocks"][0])):
        blocks.append({n: x if n == "h" else complex(*x) if n == "er" else
                       tuple(huy[a] for a in x) if n in ("top", "bottom", "up", "bare") else huy[x[0]] for n, x in names.items()})
    Et, Ep = far_fields(blocks, Tg, Pg)
    ct, st, cp, sp = np.cos(Tg), np.sin(Tg), np.cos(Pg), np.sin(Pg)
    for k in range(len(Et)):
        f = float(huy[f"freq_{k}"][0])
        shift = np.exp(2j * np.pi * f / C0 * float(huy["board"][0]) * ct)      # the origin of the model, not of the board
        for j, num in enumerate(huy["numbers"]):
            t, p = Et[k, :, j] * shift, Ep[k, :, j] * shift
            E = np.stack([t * ct * cp - p * sp, t * ct * sp + p * cp, -t * st])
            res[f"E_{k}_{num}"] = (E if R is None else R.T @ E).reshape((3,) + tuple(shape))
            res[f"Prad_{k}_{num}"] = huy[f"Prad_{k}_{num}"]
        res[f"freq_{k}"] = np.array([f])
    return res
