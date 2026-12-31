"""Planar MoM on a board that ends at its outline (setup option Board "As drawn", hertzon_mom.BoardModel).

The infinite board of planar.py has no edge and a ground plane without end. Here the board ends where it is drawn, and
so does the ground, which may have any shape or be missing: antennas on small boards or at the board edge, ground planes
with slots. The model is read in the same way, with these differences:

- Board: one or more dielectric layers with the same outline of any shape (boxes and other prisms along z, holes included).
- Metal: Perfect E or Finite Conductivity on the interfaces, the layers' lower and upper faces, numbered from 0 for the
  underside of the board. Ground planes are metal like any other. Vias go from one interface to another.
- Ports: Lumped Ports, either a vertical sheet from a ground to a line on another interface, or a sheet across a gap in the
  metal of one interface. The S-parameters are referred to the port impedance.
- Fields: surface currents of all interfaces and the far field in all directions, at the solution frequency and, with "Save
  far fields", at every frequency of a sweep. There are no E and H fields in the volume.
"""
from __future__ import annotations

import json
import time

import numpy as np

from .planar import SNAP, Extractor, PlanarError, PlanarModel, _bbox, _plan_segment, _plan_spread, _polys, \
    face_polygon, is_horizontal

THICKNESS = 35e-6             # m: metal without a thickness (as in edge_loss)
F_MIN = 1e3                   # Hz: checked down to here
CLOSER = 20                   # frequencies looked at for every one of a sweep that adds some at narrow resonances
MISSED = 0.002                # error of the S-parameters between its frequencies that such a sweep allows
MOST = 12000                  # unknowns up to which a new setup starts as drawn: 4 GB of memory, half a minute on four cores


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
        z = []
        for v in sorted(v for s in slabs for v in s[:2]):                    # heights within SNAP are one
            if z and v - z[-1][-1] < SNAP:
                z[-1].append(v)
            else:
                z.append([v])
        z = [float(np.mean(g)) for g in z]
        layers, outlines = [], []
        for lo, hi in zip(z[:-1], z[1:]):
            inside = [s for s in slabs if s[0] < lo + self.tol and s[1] > hi - self.tol]
            if not inside:
                raise PlanarError(f"No dielectric between z = {self._mm(lo)} and {self._mm(hi)}: the layers of a board must be "
                                  "stacked without gaps")
            er, tand = inside[0][2:4]
            for s in inside[1:]:
                if abs(s[2] - er) > 1e-9 or abs(s[3] - tand) > 1e-9:
                    raise PlanarError(f"'{s[4]}' and '{inside[0][4]}' are different dielectrics side by side: every layer of a "
                                      "board has one material")
            outline = unary_union([s[5].buffer(1e-7) for s in inside]).buffer(-1e-7) if len(inside) > 1 else inside[0][5]
            if len(_polys(outline)) > 1:
                raise PlanarError("The dielectric bodies are separate boards; the planar solver has one")
            names = sorted(s[4] for s in inside)
            if outlines and outline.symmetric_difference(outlines[0]).area > 1e-5 * outline.area:
                raise PlanarError(f"'{names[0]}' and '{layers[0]['names'][0]}' have different outlines. The layers of a board as "
                                  "drawn end at the same edge; set 'Board' to 'Infinite' in the solution setup or use a 3D FEM "
                                  "solution type")
            outlines.append(outline)
            layers.append({"h": hi - lo, "er": er, "tand": tand, "names": names})
        x0, y0, x1, y1 = outlines[0].bounds
        self.notes.append(f"Board as drawn: {self._mm(x1 - x0)} x {self._mm(y1 - y0)}, " + "; ".join(
            f"{self._mm(q['h'])} er {q['er']:.4g} tan d {q['tand']:.3g} ({', '.join(q['names'])})" for q in layers)
            + ". It ends at its outline, open space around it")
        return z, layers, outlines[0]

    def outer_ground(self, live, z, footprint, per_if: dict, names: dict) -> None:
        """The ground is what is drawn: the outer faces of the model are open, the underside of the board included."""

    def vertical_metal(self, obj: str, b) -> None:
        self.errors.append(f"'{obj}': {b.kind} on a vertical face. The planar solver has metal on the faces of the layers and "
                           "vias; use a row of vias for a plated edge")

    def finish(self, layers, metal, names, sig, vias) -> PlanarModel:
        metal = {i: g for i, g in metal.items() if not g.is_empty}
        if not metal:
            raise PlanarError("No metal on the board: assign Perfect E or Finite Conductivity to the sheets of the circuit")
        layers, metal, names = self.merge(layers, metal, names, vias)
        model = PlanarModel(z=list(self.z), layers=layers, planes=[], metal=metal,
                            metal_names={i: sorted(names.get(i, ())) for i in metal})
        model.board, model.outline = self.footprint, tuple(float(v) for v in self.footprint.bounds)
        model.sigma = self.conductivity(sig, [], names)
        model.thickness = self.thickness() if model.sigma else None
        for v in vias:
            ends = [int(np.argmin([abs(v[k] - z) for z in self.z])) for k in ("z0", "z1")]
            if ends[0] == ends[1] or any(abs(v[k] - self.z[i]) > self.tol for k, i in zip(("z0", "z1"), ends)):
                self.errors.append(f"Via '{v['name']}': it must go " + ("from the bottom to the top face of the board" if
                                   len(layers) == 1 else "from one face of a dielectric layer to another"))
            else:
                model.vias.append({"x": v["x"], "y": v["y"], "r": v["r"], "n": 8, "from": ends[1], "to": ends[0],
                                   "name": v["name"]})
        if len(layers) == 1 and 0 not in metal:
            self.notes.append("No metal is drawn on the bottom of the board: there is no ground plane")
        model.ports = self.ports(model)
        self.other_notes()
        if self.errors:
            raise PlanarError("The model has parts the planar solver does not support:\n- " + "\n- ".join(self.errors))
        model.notes = self.notes
        return model

    def merge(self, layers, metal, names, vias) -> tuple[list, dict, dict]:
        """Layers of the same material without metal in between are one, such as the filling beside inner copper and the
        dielectric next to it."""
        ends = [v[k] for v in vias for k in ("z0", "z1")]
        keep = [0]
        for i in range(1, len(layers)):
            a, b = layers[i - 1], layers[i]
            if i in metal or abs(a["er"] - b["er"]) > 1e-9 or abs(a["tand"] - b["tand"]) > 1e-9 or any(
                    abs(self.z[i] - v) <= self.tol for v in ends):
                keep.append(i)
        keep.append(len(layers))
        if len(keep) <= len(layers):
            layers = [{"h": self.z[b] - self.z[a], "er": layers[a]["er"], "tand": layers[a]["tand"],
                       "names": sorted({n for q in layers[a:b] for n in q["names"]})} for a, b in zip(keep[:-1], keep[1:])]
            self.z = [self.z[i] for i in keep]
            metal, names = ({k: x[i] for k, i in enumerate(keep) if i in x} for x in (metal, names))
        return layers, metal, names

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
                                   "ground to the line or a sheet across a gap in the metal")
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
        """A vertical sheet between the metal of two interfaces: the ground, which is below unless the metal above is the larger
        one there, and the line."""
        from shapely.geometry import Point
        from ..model.objframe import global_points
        A, B = _plan_segment(faces)
        w = float(np.hypot(*(B - A)))
        if w <= self.tol or _plan_spread(faces, A, B) > 10 * self.tol:
            raise PlanarError("the port face must be flat")
        ends = [int(np.argmin([abs(v - z) for z in self.z])) for v in (b[2], b[5])]
        if ends[0] == ends[1] or any(abs(v - self.z[i]) > self.tol for v, i in zip((b[2], b[5]), ends)):
            raise PlanarError(f"a vertical port must reach from the bottom of the board (z = {self._mm(self.z[0])}) up to "
                              f"its top (z = {self._mm(self.z[1])})" if len(self.z) == 2 else
                              "a vertical port must reach from the metal on one face of a dielectric layer to that on another, "
                              f"but goes from z = {self._mm(b[2])} to {self._mm(b[5])}")
        n = np.array([B[1] - A[1], A[0] - B[0]]) / w
        ref = 0.5 * (A + B)
        sides, area = [], []
        for i in ends:
            pieces = [g for g in _polys(model.metal.get(i)) if g.distance(Point(*ref)) < self.tol] if i in model.metal else []
            sides.append([any(g.buffer(self.tol).contains(Point(*(ref + s * 0.02 * w * n))) for g in pieces) for s in (1.0, -1.0)])
            if not any(sides[-1]):
                what = {0: "ground on the bottom", len(self.z) - 1: "metal on top"}.get(i, f"metal at z = {self._mm(self.z[i])}")
                raise PlanarError(f"there is no {what} of the board at the port. Draw it as a sheet with Perfect E or Finite "
                                  "Conductivity")
            area.append(sum(g.area for g in pieces))
        for i in range(ends[0] + 1, ends[1]):
            if i in model.metal and model.metal[i].distance(Point(*ref)) < self.tol:
                raise PlanarError(f"it crosses the metal at z = {self._mm(self.z[i])}")
        below = area[1] <= 1.5 * area[0]
        ground, line = ends if below else ends[::-1]
        d = -n if sides[1 if below else 0][0] else n  # out of the line
        up = True                                     # the direction of the port voltage
        if e.props.get("IntegrationLine", "").strip():
            a, z = (np.asarray(q, float) for q in global_points(self.design, e, "IntegrationLine", self.ev))
            up = bool(z[2] >= a[2])
        return {"ref": (float(ref[0]), float(ref[1])), "dir": (float(d[0]), float(d[1])), "width": w, "interface": line,
                "ground": ground, "invert": up != below}

    def gap_port(self, e, faces, b, model) -> dict:
        """A flat sheet across a gap in the metal of one interface, from its reference side to the driven metal."""
        from shapely.geometry import Point
        from shapely.ops import unary_union
        from ..model.objframe import global_points
        i = self.interface(0.5 * (b[2] + b[5]), e.name)
        if i is None or i not in model.metal:
            raise PlanarError("there is no metal at its height")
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


def thin_vias(model: PlanarModel, spacing: float) -> None:
    """Of vias closer to each other than `spacing` that connect the same two copper areas only one stays: the one nearest to
    the middle of the group. Vias that carry the same current side by side cost unknowns and change little."""
    from shapely.geometry import Point
    from shapely.strtree import STRtree
    trees = {i: (STRtree(ps), ps) for i, ps in ((i, _polys(m)) for i, m in model.metal.items())}

    def area(i, v):
        tree, _ = trees.get(i, (None, None))
        hit = tree.query(Point(v["x"], v["y"]), predicate="intersects") if tree is not None else []
        return int(hit[0]) if len(hit) else None
    groups: dict = {}
    for k, v in enumerate(model.vias):
        ends = tuple(sorted((i, area(i, v)) for i in (v["from"], v["to"])))
        # a via without copper at an end stays as it is
        groups.setdefault(ends if all(a is not None for _, a in ends) else k, []).append(k)
    keep = []
    for ks in groups.values():
        xy = np.array([[model.vias[k]["x"], model.vias[k]["y"]] for k in ks])
        left = list(np.lexsort((xy[:, 1], xy[:, 0])))
        while left:
            near = [j for j in left if np.hypot(*(xy[j] - xy[left[0]])) < spacing * (1 - 1e-9)]
            keep.append(ks[near[int(np.argmin(np.hypot(*(xy[near] - xy[near].mean(0)).T)))]])
            left = [j for j in left if j not in near]
    n = len(model.vias)
    if len(keep) < n:
        model.vias = [model.vias[k] for k in sorted(keep)]
        model.notes.append(f"{n} vias thinned out to {len(keep)}: of vias closer than {spacing * 1e3:g} mm that connect the same "
                           "copper areas one is solved (setup option)")


def board_geometry(model: PlanarModel) -> dict:
    """The geometry dictionary of hertzon_mom.BoardModel."""
    from shapely.geometry import mapping
    ports = []
    for p in model.ports:
        q = {k: p[k] for k in ("name", "width")} | {"ref": list(p["ref"]), "dir": list(p["dir"])}
        ports.append(q | ({"gap": p["gap"], "layer": p["interface"]} if "gap" in p else
                          {"from": p["ground"], "to": p["interface"], "invert": p["invert"]}))
    return {"layers": [{k: q[k] for k in ("h", "er", "tand")} for q in model.layers], "board": mapping(model.board),
            "metal": {i: [mapping(g) for g in _polys(m)] for i, m in sorted(model.metal.items())},
            "vias": [{k: v[k] for k in ("x", "y", "r", "n", "from", "to")} for v in model.vias], "ports": ports}


def too_large(model: PlanarModel, f: float) -> bool:
    """A board as drawn has more than MOST unknowns at the frequency f, with the mesh Fast. They grow with the frequency:
    lower ones first, so a frequency far too high takes no long mesh."""
    from hertzon_mom import BoardModel
    for g in (f / 16, f / 4, f):
        o = BoardModel(model.geometry(), fmax=g).layout
        if o.unknowns(o.ring(0.95 * g, g)) > MOST:
            return True
    return False


def _closer(grid: np.ndarray) -> np.ndarray:
    """A sweep with CLOSER times as many frequencies."""
    return np.unique(np.concatenate([grid, (grid[:-1, None] + np.diff(grid)[:, None] * np.arange(1, CLOSER) / CLOSER).ravel()]))


def _resonances(f: np.ndarray, grid: np.ndarray, S: np.ndarray, radiated: np.ndarray | None) -> np.ndarray:
    """Which of the frequencies f a sweep over the grid keeps: those of the grid, and others where a spline through what it has misses the
    S-parameters by more than MISSED or the radiated field strength by more than ten times this part of its highest value near there."""
    from scipy.interpolate import CubicSpline
    from scipy.ndimage import maximum_filter1d
    take = set(np.searchsorted(f, grid))
    if len(take) < 4:
        return np.array(sorted(take))
    y = [S.reshape(len(f), -1) / MISSED]
    if radiated is not None:
        E = np.sqrt(np.maximum(radiated, 0.0))
        y.append(E / (10 * MISSED * np.maximum(maximum_filter1d(E, 2 * CLOSER + 1, axis=0), 1e-300)))
    y, most = np.concatenate(y, 1), 4 * len(take)
    while True:
        k = np.array(sorted(take))
        off = np.abs(CubicSpline(f[k], y[k])(f) - y).max(1)
        more = {(a + b) // 2 for a, b in zip(k, k[1:]) if b - a > 1 and off[a:b].max() > 1}
        if not more or len(k) > most:
            return k
        take |= more


def solve_board(model: PlanarModel, f0: float, sweeps: list, mesh_level: str = "Fast", log=None, with_fields: bool = False,
                far_fields: tuple = (), closer: tuple = (), warn=None) -> dict:
    """solve_model of a board as drawn. All frequencies are solved together, so the sweeps share their matrices. 'fields'
    has (BoardSweep, its frequency numbers) of the solutions with currents and far fields."""
    from hertzon_mom import BoardModel
    log = log or (lambda s: None)
    names = ["LastAdaptive"] + [name for name, _ in sweeps]
    grids = [np.array([f0])] + [np.asarray(fr, float) for _, fr in sweeps]
    f = np.unique(np.concatenate(grids + [_closer(g) for name, g in zip(names, grids) if name in closer]))
    if f[0] < F_MIN:
        raise PlanarError(f"A board as drawn needs frequencies from {F_MIN / 1e3:g} kHz on")
    z0 = np.array([p["zref"] for p in model.ports], float)
    out = {"times": {}, "fields": {}}
    try:
        t = time.time()
        m = BoardModel(model.geometry(), sigma=model.sigma, fmax=float(f[-1]),
                       mesh_level=mesh_level.lower(), thickness=model.thickness or THICKNESS)
        out["times"]["mesh"] = time.time() - t
        log(f"Planar mesh: {sum(len(p.t) for p in m.layout.sheets.values())} triangles on the metal ({mesh_level.lower()} mesh)")
        for note in getattr(m.layout, "notes", ()):
            log("Coarse mesh: " + note)
        if (n := m.layout.unknowns()) > MOST and mesh_level != "Coarse":
            log(f"{n} unknowns on the metal alone: the Mesh Level Coarse is faster and good for emission, currents and inductances. "
                "For S-parameters of a board with a ground under all of it, the setup option Board 'Infinite' is")
        t = time.time()
        r = m.sweep(f, z0=z0, power=with_fields, log=log, warn=warn)
    except MemoryError as e:
        better = {"Accurate": "the Mesh Level Fast or Coarse", "Fast": "the Mesh Level Coarse"}.get(
            mesh_level, "fewer nets or a part of the board (Import PCB: Only these nets, Only this area)")
        from .sysmem import free_memory
        free = free_memory()
        raise PlanarError(f"Out of memory: {e}{f', {free / 1e9:.1f} GB are free' if free else ''}. Use {better}, a lower highest "
                          "frequency, 'Thin out vias' in the setup for a board with many vias, or 'Board' = 'Infinite'") from e
    except ValueError as e:
        raise PlanarError(str(e)) from e
    out["unknowns"], seconds = int(r.unknowns), time.time() - t
    for name, grid in zip(names, grids):
        k = np.searchsorted(f, grid)
        if name in closer:
            all_ = np.searchsorted(f, _closer(grid))
            k = all_[_resonances(f[all_], grid, r.s[all_], r.balance["radiated"][all_] if with_fields else None)]
            if len(k) > len(grid):
                log(f"Sweep '{name}': {len(k) - len(grid)} more frequencies at narrow resonances")
        out[name] = (f[k], r.s[k], np.tile(z0.astype(complex), (len(k), 1)))
        out["times"]["single" if name == "LastAdaptive" else name] = seconds
        if with_fields and (name == "LastAdaptive" or name in far_fields):
            out["fields"][name] = (r, k)
    return out


def port_fields(model: PlanarModel, r, k: int) -> dict:
    """The surface currents at frequency number k of a result as planar.save_port_fields stores them: {port number:
    {'layers': [(z, currents)]}}."""
    return {int(p["number"]): {"layers": [(float(model.z[i]), r.currents(k, j, i)) for i in
                                          sorted(model.metal, reverse=True)]}
            for j, p in enumerate(model.ports)}


def save_board_fields(store, model: PlanarModel, f0: float, results: dict, sweeps: list, info, closer: tuple = ()) -> None:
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
        save_sources(store, name, model, res, ks, name in closer)
    for j, p in enumerate(model.ports):
        b = {n: 100 * float(v[k0, j]) for n, v in r.balance.items()}
        info(f"Power at {f0 / 1e9:.6g} GHz into port {p['number']}: {b['radiated']:.1f} % radiated, {b['copper']:.1f} % lost in "
             f"the metal, {b['substrate']:.1f} % in the substrate, {b['reflected']:.1f} % reflected"
             + (f", {b['ports']:.1f} % to other ports" if len(model.ports) > 1 else ""))


def save_sources(store, label: str, model: PlanarModel, r, ks, closer: bool = False) -> None:
    """huygens_<label>.npz: what radiates at the frequencies number ks of a result for 1 W into each port, for
    sphere_fields: the arrays of BoardSweep.sources and the powers. closer: the frequencies are close enough at every resonance."""
    ks = np.unique(ks)
    ho = {"planar": np.array([1]), "board": np.array([model.z[0]]), "outline": np.array(model.outline), "stamp": np.array([int(time.time() * 1000) % 2 ** 31]),
          "numbers": np.array([int(p["number"]) for p in model.ports]), **({"closer": np.array([1])} if closer else {})}
    blocks = []
    for i, src in enumerate(r.sources(ks)):
        names = {}
        for name, x in src.items():
            arrays = x if isinstance(x, tuple) else (np.asarray(x),)
            names[name] = [f"src_{i}_{name}_{j}" for j in range(len(arrays))]
            ho.update((key, a.astype(np.complex64) if np.iscomplexobj(a) and name != "er" else a)
                      for key, a in zip(names[name], arrays))
        blocks.append(names)
    for k, at in enumerate(ks):
        ho[f"freq_{k}"] = np.array([r.f[at]])
        s = abs(r.s[at]) ** 2
        for j, p in enumerate(model.ports):
            ho[f"Prad_{k}_{p['number']}"] = np.array([r.balance["radiated"][at, j]])
            ho[f"Pacc_{k}_{p['number']}"] = np.array([1 - s[:, j].sum()])
    ho["blocks"] = np.array([json.dumps(blocks)])
    store.save_npz(f"huygens_{label}.npz", **ho)


def _blocks(huy: dict) -> list[dict]:
    """The sources in huygens_<label>.npz as BoardSweep.sources gives them."""
    blocks = []
    for names in json.loads(str(huy["blocks"][0])):
        block = {}
        for n, x in names.items():
            if n in ("h", "er") and not (isinstance(x, list) and isinstance(x[0], str)):      # solved with 0.5.0 or 0.5.1
                block[n] = x if n == "h" else complex(*x)
            elif len(x) > 1:
                block[n] = tuple(huy[a] for a in x)
            else:
                block[n] = huy[x[0]]
        blocks.append(block)
    return blocks


def board_thickness(huy: dict) -> float:
    return float(sum(np.sum(np.atleast_1d(huy[a])) for a in json.loads(str(huy["blocks"][0]))[0]["h"]))


def near_magnetic_field(huy: dict, f: float, points: np.ndarray) -> np.ndarray:
    """H (A/m, peak values; point, component, port) for 1 W into each port, at points in m with z from the lower face of
    the board, at a stored frequency."""
    from hertzon_mom.boardnear import magnetic_field
    return magnetic_field(_blocks(huy), f, points)


def sphere_fields(huy: dict, res: dict, shape: tuple, Tg: np.ndarray, Pg: np.ndarray, R=None) -> dict:
    """planar.sphere_fields of a board as drawn: the field in all directions, all frequencies at once."""
    from hertzon_mom.board import C0, far_fields
    blocks = _blocks(huy)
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
