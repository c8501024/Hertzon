"""Planar solutions of a 3D design (SolutionType "Planar MoM"): a 2.5D method of moments (hertzon-mom).

The 3D model is read as a layered board, and only what the planar solver computes is accepted:

- Dielectric layers: solid boxes of dielectric materials, stacked without gaps from the lowest one up. Their size
  in x and y does not matter: the layers are laterally infinite. Air and vacuum bodies and regions are the open
  half space above the stack and are not needed.
- Ground planes: Perfect E or Finite Conductivity on a horizontal sheet or face that covers the whole footprint of
  the dielectric layers, or the outer boundary (Perfect E) under the lowest layer when that is the bottom of the
  model. The lowest interface must be one (the ground). One at the top interface covers the stack
  (stripline), inner ones are reference planes; metal on different sides of a plane does not couple.
- Metal: Perfect E or Finite Conductivity on horizontal sheets or faces at the interfaces between layers, or
  conductor bodies there (a copper box: its outline, the thickness is left out).
- Vias: vertical conductor cylinders from a metal layer to another one or to the ground plane below it.
- Ports: Lumped Ports (a vertical sheet from the plane below up to the end of a line) and Wave Ports (a vertical
  face that a single line ends on), in any horizontal direction. The solver adds a feed line outside the port and refers the
  S-parameters to the port plane. A lumped port is referred to its impedance, a wave port to the impedance of
  its line (or the renormalization impedance).

Anything else that would change the result (Lumped RLC, Impedance and Perfect H boundaries, partial grounds,
non-box dielectrics, anisotropic materials) stops the solve with a message that names it. Things the planar
solver has no use for (Radiation boundaries, Auto Open, mesh operations, far field spheres) are listed in the
log as not used.

With the setup option Board "As drawn" the board ends at its outline and the ground is as large as it is drawn,
see planar_board.
"""
from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..model import schema
from ..model.materials import debye, djordjevic_sarkar, is_conductor

METAL_BOUNDARIES = schema.PLANAR_BOUNDARIES
UNUSED_BOUNDARIES = ("Radiation", "PML")          # the open half space of the planar solver replaces them
SNAP = 1e-8                   # m: grid the outlines of metal faces are snapped to
TOUCH = 1e-7                  # m: tolerance of OCC, edges of faces that touch are up to this far apart
PLANE_COVER = 0.99            # a conductor covering this fraction of the board footprint is a ground plane
MESH_LEVELS = ("Fast", "Accurate")
SMOOTH_METAL = "surface roughness not used (the planar solver has smooth metal)"   # end of a note, a warning in Validate


class PlanarError(RuntimeError):
    """The model is not a layered board the planar solver can compute (the message says what to change)."""

    def reasons(self) -> list[str]:
        """The parts of the model that stop it, one by one."""
        return [line.lstrip("- ") for line in str(self).splitlines()
                if line.strip() and not line.startswith("The model has parts")]


@dataclass
class PlanarModel:
    """The board as the planar solver sees it (SI units)."""
    z: list[float]                              # interface heights, z[0] = lowest interface
    layers: list[dict]                          # dielectric layers bottom-up: h, er, tand, names
    planes: list[int]                           # interfaces that are solid ground planes (0 always)
    metal: dict[int, object] = field(default_factory=dict)       # interface -> shapely geometry
    metal_names: dict[int, list[str]] = field(default_factory=dict)
    sigma: float | None = None                  # conductivity of the metal (None: PEC)
    vias: list[dict] = field(default_factory=list)
    ports: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)      # what is not used, for the log
    outline: tuple | None = None                # (xmin, ymin, xmax, ymax) of the dielectric layers
    board: object | None = None                 # Board "As drawn": the outline of the board (shapely), else infinite
    thickness: float | None = None              # Board "As drawn": thickness of the metal, for its loss

    def geometry(self) -> dict:
        """hertzon-mom geometry (stack format; a board as drawn: planar_board)."""
        from shapely.geometry import mapping
        if self.board is not None:
            from .planar_board import board_geometry
            return board_geometry(self)
        names = {i: f"L{i}" for i in self.metal}
        geo = {"stack": [{"h": l["h"], "er": l["er"], "tand": l["tand"]} for l in self.layers],
               "planes": [p for p in self.planes if p != 0],
               "layers": [{"name": names[i], "interface": i,
                           "polys": [mapping(g) for g in _polys(self.metal[i])]} for i in sorted(self.metal)],
               "ports": [{"name": p["name"], "ref": list(p["ref"]), "axis": p["axis"], "dir": list(p["dir"]),
                          "width": p["width"], "layer": names[p["interface"]]} for p in self.ports],
               "vias": [{"x": v["x"], "y": v["y"], "r": v["r"], "n": v.get("n", 8), "from": names[v["from"]],
                         "to": "ground" if v["to"] is None else names[v["to"]]} for v in self.vias]}
        return geo


def _polys(g) -> list:
    if g.is_empty:
        return []
    return list(g.geoms) if g.geom_type in ("MultiPolygon", "GeometryCollection") else [g]


# ================================================================================================
# geometry of the built model (current gmsh model, as hertzon.kernel.occ.build_design left it)
# ================================================================================================
def _bbox(dt) -> np.ndarray:
    """Exact bounding box of entities from their vertices (OCC pads its boxes by its tolerance, ~1e-7 m); entities
    without vertices fall back to the padded box. Curved faces (a cylinder) bulge beyond their vertices in x and y:
    callers that need those use areas and centres of mass."""
    import gmsh
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
    for d, t in dt:
        verts = gmsh.model.getBoundary([(d, t)], combined=False, oriented=False, recursive=True) if d > 0 else [(0, t)]
        pts = [gmsh.model.getValue(0, abs(v), []) for dv, v in verts if dv == 0]
        if pts:
            P = np.reshape(pts, (-1, 3))
            lo, hi = np.minimum(lo, P.min(0)), np.maximum(hi, P.max(0))
        else:
            b = gmsh.model.occ.getBoundingBox(d, t)
            lo, hi = np.minimum(lo, b[:3]), np.maximum(hi, b[3:])
    return np.r_[lo, hi]


def _curve_points(c: int, tol: float) -> np.ndarray:
    """Points along curve c: its end points for a line, else one every 5 degrees of turn (at least 8)."""
    import gmsh
    lo, hi = gmsh.model.getParametrizationBounds(1, c)
    typ = gmsh.model.getType(1, c)
    if typ == "Line":
        n = 2
    else:
        n = 9
        try:
            # length / radius of curvature at the middle: the turn angle of an arc
            u = np.linspace(lo[0], hi[0], 33)
            P = np.reshape(gmsh.model.getValue(1, c, list(u)), (-1, 3))
            L = float(np.sum(np.linalg.norm(np.diff(P, axis=0), axis=1)))
            k = gmsh.model.getCurvature(1, c, [float(u[16])])[0]
            n = max(9, int(math.ceil(abs(k) * L / math.radians(5))) + 1)
        except Exception:  # noqa: BLE001
            n = 33
        n = min(n, 361)
    u = np.linspace(lo[0], hi[0], n)
    return np.reshape(gmsh.model.getValue(1, c, list(u)), (-1, 3))


def face_polygon(f: int, tol: float):
    """A flat horizontal face of the gmsh model as a shapely geometry (holes and arcs included)."""
    import gmsh
    import shapely
    from shapely.geometry import LineString
    from shapely.ops import polygonize, unary_union
    lines = []
    z = None
    for _, c in gmsh.model.getBoundary([(2, f)], oriented=False, combined=False):
        P = _curve_points(abs(c), tol)
        z = P[0, 2]
        # curves that meet share a vertex and both end there: their own ends differ by up to the OCC tolerance, and each
        # rounded alone they can fall on two sides of half a step, which opened the outline and lost the whole face
        V = np.reshape([gmsh.model.getValue(0, v, []) for _, v in
                        gmsh.model.getBoundary([(1, abs(c))], oriented=False, combined=False)], (-1, 3))
        for i in (0, -1):
            if len(V):
                P[i] = V[np.argmin(np.linalg.norm(V - P[i], axis=1))]
        lines.append(LineString(P[:, :2]))
    parts = list(polygonize(unary_union(lines)))
    keep = [p for p, odd in zip(parts, _odd(parts, lines)) if odd]
    if abs(sum(p.area for p in keep) - gmsh.model.occ.getMass(2, f)) > 0.01 * sum(p.area for p in keep):
        keep = []                                     # an outline that is not a set of closed loops: ask the kernel, which is slow
        for poly in parts:
            try:
                hits = [gmsh.model.isInside(2, f, [x, y, z]) > 0 for x, y in _inner_points(poly)]
            except Exception:  # noqa: BLE001
                hits = [True]
            if 2 * sum(hits) > len(hits):
                keep.append(poly)
    return shapely.set_precision(unary_union(keep).buffer(0), SNAP)


def _odd(parts, lines) -> list[bool]:
    """The parts that lie within an odd number of the closed loops which the lines make: the inside of a face with holes."""
    c = [np.asarray(q.coords) for q in lines]
    a, b = np.concatenate([q[:-1] for q in c]), np.concatenate([q[1:] for q in c])
    out = []
    for p in parts:
        x, y = p.representative_point().coords[0][:2]
        cross = (a[:, 1] > y) != (b[:, 1] > y)
        i, j = a[cross], b[cross]
        out.append(bool(np.sum(i[:, 0] + (y - i[:, 1]) / (j[:, 1] - i[:, 1]) * (j[:, 0] - i[:, 0]) > x) % 2))
    return out


def join_outlines(polys):
    """The union of outlines. Sheets that touch become one piece, also where their edges are up to TOUCH apart: rounded
    to the grid, the edges of rotated sheets differ by a step."""
    import shapely
    from shapely.ops import unary_union
    g = unary_union(polys).buffer(0)
    grown = unary_union([p.buffer(TOUCH, join_style=2, mitre_limit=100) for p in polys])
    closed = shapely.set_precision(grown.buffer(-TOUCH, join_style=2, mitre_limit=100), SNAP)
    return g if len(_polys(closed)) == len(_polys(g)) and abs(closed.area - g.area) < 1e-9 * g.area else closed


def _inner_points(poly, n: int = 5) -> list[tuple[float, float]]:
    """Up to n points inside a polygon, the centres of its largest triangles. OCC's test of a single point can be
    wrong where the point lines up with vertices of the outline (seen on a feed network), so the majority counts."""
    from shapely.ops import triangulate
    tri = sorted((t for t in triangulate(poly) if poly.contains(t.centroid)), key=lambda t: -t.area)[:n]
    return [(t.centroid.x, t.centroid.y) for t in tri] or [poly.representative_point().coords[0][:2]]


def _plan_points(faces) -> np.ndarray:
    """(x, y) of the vertices of faces."""
    import gmsh
    vs = {abs(t) for _, t in gmsh.model.getBoundary([(2, f) for f in faces], combined=False, oriented=False,
                                                   recursive=True)}
    return np.array([gmsh.model.getValue(0, v, [])[:2] for v in sorted(vs)])


def _plan_segment(faces) -> tuple[np.ndarray, np.ndarray]:
    """End points of the trace of vertical faces in the plan (the two vertices farthest apart)."""
    P = _plan_points(faces)
    if len(P) < 2:
        return np.zeros(2), np.zeros(2)
    D = np.linalg.norm(P[:, None] - P[None], axis=2)
    i, j = np.unravel_index(np.argmax(D), D.shape)
    a, b = P[i], P[j]
    # a fixed orientation (independent of the vertex order): from smaller to larger x, else y
    return (a, b) if (a[0], a[1]) <= (b[0], b[1]) else (b, a)


def _plan_spread(faces, A, B) -> float:
    """Largest distance of the faces' vertices from the line A-B in the plan (0 for a vertical plane face)."""
    P = _plan_points(faces)
    u = (B - A) / max(np.hypot(*(B - A)), 1e-30)
    q = P - A
    return float(np.max(np.abs(q[:, 0] * u[1] - q[:, 1] * u[0]))) if len(P) else 0.0


def is_horizontal(f: int, tol: float) -> tuple[bool, float]:
    import gmsh
    if gmsh.model.getType(2, f) != "Plane":
        return False, 0.0
    b = _bbox([(2, f)])
    return b[5] - b[2] < tol, 0.5 * (b[2] + b[5])


class Extractor:
    """Reads a built design (hertzon.kernel.occ.build_design in the current gmsh model) into a PlanarModel."""
    open_space = "the space above the board is open"

    def __init__(self, project, design, ev, built: dict, frequency: float, log=None):
        self.project, self.design, self.ev, self.built = project, design, ev, built
        self.f0 = frequency
        self.log = log or (lambda kind, msg: None)
        bb = _bbox([dt for lst in built.values() for dt in lst]) if built else np.zeros(6)
        self.size = float(np.max(bb[3:] - bb[:3])) if built else 1.0
        self.tol = 1e-6 * max(self.size, 1e-6)
        self.notes: list[str] = []
        self.errors: list[str] = []

    # ---- helpers --------------------------------------------------------------------------
    def material(self, name: str):
        return self.project.material(name)

    def free_space(self, mat) -> bool:
        try:
            er = float(np.real(self.ev.value(mat.permittivity)))
            tand = float(np.real(self.ev.value(mat.loss_tangent or "0")))
            sig = float(np.real(self.ev.value(mat.conductivity or "0")))
        except Exception:  # noqa: BLE001
            return False
        return abs(er - 1) < 1e-3 and tand == 0 and sig == 0 and not mat.pec

    def eps(self, mat, name: str) -> tuple[float, float]:
        """Relative permittivity and loss tangent of a layer material (at the solution frequency when dispersive)."""
        ev = self.ev
        if getattr(mat, "anisotropic", False):
            raise PlanarError(f"'{name}': anisotropic material '{mat.name}' is not supported by the planar solver")
        kind = getattr(mat, "dispersion", "None") or "None"
        if kind == "None":
            return float(np.real(ev.value(mat.permittivity))), float(np.real(ev.value(mat.loss_tangent or "0")))
        if kind == "Djordjevic-Sarkar":
            e = djordjevic_sarkar(float(np.real(ev.value(mat.permittivity))),
                                  float(np.real(ev.value(mat.loss_tangent or "0"))),
                                  ev.freq(mat.measured_frequency))(self.f0)
        else:
            e = debye(float(np.real(ev.value(mat.eps_static))), float(np.real(ev.value(mat.eps_infinity))),
                      ev.freq(mat.relaxation_frequency))(self.f0)
        self.notes.append(f"'{name}': dispersive material '{mat.name}' taken at {self.f0 / 1e9:g} GHz "
                          f"(er {e.real:.4g}, tan d {-e.imag / e.real:.3g}) over the whole sweep")
        return float(e.real), float(-e.imag / e.real)

    def sigma_of(self, b) -> float | None:
        """Conductivity of a metal boundary (None: PEC)."""
        if b.kind == "Perfect E":
            return None
        p = b.props
        if p.get("UseMaterial", "True") == "True":
            mat = self.material(p.get("Material", "copper"))
            if mat.pec:
                return None
            return float(np.real(self.ev.value(mat.conductivity)))
        return float(np.real(self.ev.value(p["Conductivity"])))

    def faces_of(self, a) -> list[tuple[str, int]]:
        """(object, gmsh face) of an assignment: whole objects (a sheet's faces, a body's boundary) and single faces."""
        from ..kernel import occ as K
        out = []
        for f in a.faces:
            dt = self.built.get(f.obj)
            if not dt:
                continue
            faces = K.object_faces(dt)
            if f.face < 0:
                out += [(f.obj, t) for t in faces]
            elif f.face < len(faces):
                out.append((f.obj, faces[f.face]))
        for name in a.objects:
            dt = self.built.get(name)
            if dt:
                out += [(name, t) for t in K.object_faces(dt)]
        return out

    # ---- the model ------------------------------------------------------------------------
    def run(self) -> PlanarModel:
        des = self.design
        live = [o for o in des.live_objects() if o.model]
        # bodies: dielectric layers, conductor bodies, ignored air
        diel, cond_bodies = [], []
        for o in live:
            dt = self.built.get(o.name)
            if not dt:
                continue
            dim = max(d for d, _ in dt)
            if o.history[0].kind == "CreateRegion":
                self.notes.append(f"'{o.name}': region not used ({self.open_space} in the planar solver)")
                continue
            if dim != 3:
                continue
            mat = self.material(o.material)
            if is_conductor(mat):
                cond_bodies.append((o, dt, mat))
            elif self.free_space(mat):
                self.notes.append(f"'{o.name}': air body not used ({self.open_space})")
            else:
                diel.append((o, dt, mat))
        metal_bnd = [b for b in des.boundaries if b.enabled and b.kind in METAL_BOUNDARIES]
        rough = [b.name for b in metal_bnd if b.kind == "Finite Conductivity" and schema.is_rough(b.props, self.ev)]
        if rough:
            self.notes.append(f"{', '.join(rough)}: {SMOOTH_METAL}")
        for b in des.boundaries:
            if not b.enabled or b.kind in METAL_BOUNDARIES:
                continue
            if b.kind in UNUSED_BOUNDARIES:
                self.notes.append(f"Boundary '{b.name}' ({b.kind}) not used ({self.open_space})")
            else:
                self.errors.append(f"Boundary '{b.name}': {b.kind} boundaries are not supported by the planar solver")
        # boundaries assigned to a whole body make it a conductor body
        for b in metal_bnd:
            for name in b.objects:
                for i, (o, dt, mat) in enumerate(diel):
                    if o.name == name:
                        cond_bodies.append((o, dt, mat))
                        diel.pop(i)
                        break
        if not diel:
            raise PlanarError("The planar solver needs dielectric layers (solid boxes of a dielectric material); "
                              "the model has none")
        z, layers, footprint = self.stack(diel)
        self.z = z
        self.footprint = footprint
        # metal faces per interface, with their conductivity
        per_if: dict[int, list] = {}
        names: dict[int, set] = {}
        sig: dict = {}
        body_names = {o.name for o, _, _ in cond_bodies}
        for b in metal_bnd:
            s = self.sigma_of(b)
            for obj, f in self.faces_of(b):
                if obj in body_names:
                    continue            # a conductor body: its outline below
                flat, zf = is_horizontal(f, self.tol)
                if not flat:
                    self.vertical_metal(obj, b)
                    continue
                i = self.interface(zf, obj)
                if i is None:
                    continue
                per_if.setdefault(i, []).append(face_polygon(f, self.tol))
                names.setdefault(i, set()).add(obj)
                sig.setdefault(s, set()).add(obj)
        vias = []
        for o, dt, mat in cond_bodies:
            v = self.via_of(o, dt)
            if v is not None:
                vias.append(v)
                continue
            i, poly = self.slab_of(o, dt)
            per_if.setdefault(i, []).append(poly)
            names.setdefault(i, set()).add(o.name)
            s = None if mat.pec else float(np.real(self.ev.value(mat.conductivity)))
            sig.setdefault(s, set()).add(o.name)
        self.outer_ground(live, z, footprint, per_if, names)
        return self.finish(layers, {i: join_outlines(p) for i, p in per_if.items()}, names, sig, vias)

    def vertical_metal(self, obj: str, b) -> None:
        self.notes.append(f"'{obj}': a vertical face with {b.kind} is not used (metal is flat in the planar solver)")

    def finish(self, layers: list, metal: dict, names: dict, sig: dict, vias: list) -> PlanarModel:
        """The model from its metal: {interface: polygons}, the names of the objects there, their conductivities."""
        z, footprint = self.z, self.footprint
        # ground planes: metal covering the whole footprint
        planes = []
        for i, g in sorted(metal.items()):
            cover = g.intersection(footprint).area / max(footprint.area, 1e-30)
            if cover >= PLANE_COVER:
                planes.append(i)
            elif i == 0:
                raise PlanarError(
                    f"The ground at z = {self._mm(z[0])} covers only {100 * cover:.0f} % of the board, but an infinite "
                    "board needs a solid ground plane under all of it. Set 'Board' to 'As drawn' in the solution setup "
                    "(a ground of any size and shape) or use a 3D FEM solution type")
        if 0 not in planes:
            raise PlanarError(f"An infinite board needs a ground plane: Perfect E or Finite Conductivity on a sheet "
                              f"or face under the whole board at z = {self._mm(z[0])}. For a board without a ground set "
                              "'Board' to 'As drawn' in the solution setup")
        for p in planes:
            metal.pop(p)
            if p != 0:
                self.notes.append(f"Interface at z = {self._mm(z[p])}: solid ground plane")
        metal = {i: g for i, g in metal.items() if not g.is_empty}
        if not metal:
            raise PlanarError("No metal on the layers: assign Perfect E or Finite Conductivity to the sheets of the "
                              "circuit")
        model = PlanarModel(z=list(z), layers=layers, planes=planes, metal=metal,
                            metal_names={i: sorted(names.get(i, ())) for i in metal})
        model.outline = tuple(float(v) for v in footprint.bounds)
        model.sigma = self.conductivity(sig, planes, names)
        model.vias = self.check_vias(vias, model)
        model.ports = self.ports(model)
        self.other_notes()
        if self.errors:
            raise PlanarError("The model has parts the planar solver does not support:\n- " + "\n- ".join(self.errors))
        model.notes = self.notes
        return model

    def outer_ground(self, live, z, footprint, per_if: dict, names: dict) -> None:
        """Faces left without a boundary on the outside of the model are Perfect E. When the lowest layer is the
        bottom of the model, its underside is therefore a ground plane (unless a Radiation or PML boundary is on
        it). The other outer faces (side walls, a lid) are not used: the planar board is laterally infinite and
        open above."""
        bodies = [self.built[o.name] for o in live
                  if self.built.get(o.name) and max(d for d, _ in self.built[o.name]) == 3]
        if not bodies:
            return
        zmin = _bbox([dt for dts in bodies for dt in dts])[2]
        if abs(zmin - z[0]) > self.tol:
            return
        for b in self.design.boundaries:
            if b.enabled and b.kind not in METAL_BOUNDARIES:
                for obj, f in self.faces_of(b):
                    flat, zf = is_horizontal(f, self.tol)
                    if flat and abs(zf - z[0]) <= self.tol:
                        return          # an open bottom: no ground there
        per_if.setdefault(0, []).append(footprint)
        names.setdefault(0, set()).add("outer boundary")
        self.notes.append(f"The underside of the model at z = {self._mm(z[0])} is the outer boundary (Perfect E): "
                          "ground plane. The other outer faces are not used (the board is laterally infinite and "
                          "open above)")

    def _mm(self, v: float) -> str:
        return f"{v * 1e3:.6g} mm"

    def stack(self, diel) -> tuple[list[float], list[dict], object]:
        """Interface heights, layers and the footprint (union of the layer outlines) of the dielectric bodies."""
        from shapely.geometry import box
        from shapely.ops import unary_union
        import gmsh
        slabs = []
        for o, dt, mat in diel:
            b = _bbox(dt)
            vol = sum(gmsh.model.occ.getMass(d, t) for d, t in dt if d == 3)
            bvol = float(np.prod(b[3:] - b[:3]))
            if bvol <= 0 or abs(vol - bvol) > 1e-3 * bvol:
                raise PlanarError(f"'{o.name}': only flat dielectric layers (axis-aligned boxes) are supported by the "
                                  "planar solver")
            er, tand = self.eps(mat, o.name)
            slabs.append((b[2], b[5], er, tand, o.name, box(b[0], b[1], b[3], b[4])))
        z = []
        for v in sorted([s[0] for s in slabs] + [s[1] for s in slabs]):      # heights within SNAP are one
            if z and v - z[-1][-1] < SNAP:
                z[-1].append(v)
            else:
                z.append([v])
        z = [float(np.mean(g)) for g in z]
        layers = []
        for a, b_ in zip(z[:-1], z[1:]):
            inside = [s for s in slabs if s[0] < a + self.tol and s[1] > b_ - self.tol]
            if not inside:
                raise PlanarError(f"No dielectric between z = {self._mm(a)} and {self._mm(b_)}: the layers must be "
                                  "stacked without gaps")
            er = {round(s[2], 9) for s in inside}
            td = {round(s[3], 9) for s in inside}
            if len(er) > 1 or len(td) > 1:
                raise PlanarError("Different dielectrics side by side between z = "
                                  f"{self._mm(a)} and {self._mm(b_)} ({', '.join(s[4] for s in inside)}): the planar "
                                  "solver needs one material per layer")
            layers.append({"h": b_ - a, "er": inside[0][2], "tand": inside[0][3],
                           "names": sorted({s[4] for s in inside})})
        # every slab spans whole layers; the footprint is the board outline (the lowest layer)
        foot = unary_union([s[5] for s in slabs if abs(s[0] - z[0]) < self.tol])
        self.notes.append("Dielectric layers (bottom up): " + "; ".join(
            f"{self._mm(l['h'])} er {l['er']:.4g} tan d {l['tand']:.3g} ({', '.join(l['names'])})" for l in layers)
            + ". The layers are infinite in x and y in the planar solver; the board edge is not modelled (setup option "
              "Board)")
        return z, layers, foot

    def interface(self, zf: float, obj: str) -> int | None:
        k = int(np.argmin([abs(zf - zz) for zz in self.z]))
        if abs(self.z[k] - zf) > max(self.tol, 1e-9):
            self.errors.append(f"'{obj}': metal at z = {self._mm(zf)} is not on an interface of the dielectric layers")
            return None
        return k

    def via_of(self, o, dt) -> dict | None:
        """A vertical conductor cylinder: {'x', 'y', 'r', 'z0', 'z1', 'name'}; None for any other body."""
        import gmsh
        from ..kernel import occ as K
        faces = K.object_faces(dt)
        types = [gmsh.model.getType(2, f) for f in faces]
        if sorted(types) != ["Cylinder", "Plane", "Plane"]:
            return None
        for f, t in zip(faces, types):
            if t == "Plane" and not is_horizontal(f, self.tol)[0]:
                return None
        b = _bbox(dt)
        h = b[5] - b[2]
        side = [f for f, t in zip(faces, types) if t == "Cylinder"][0]
        r = gmsh.model.occ.getMass(2, side) / (2 * math.pi * h)
        c = gmsh.model.occ.getCenterOfMass(3, [t for d, t in dt if d == 3][0])
        return {"x": c[0], "y": c[1], "r": r, "z0": b[2], "z1": b[5], "name": o.name}

    def slab_of(self, o, dt) -> tuple[int, object]:
        """A thin conductor body on an interface: (interface, outline)."""
        b = _bbox(dt)
        t = b[5] - b[2]
        thin = min(l["h"] for l in self._layers_h()) if hasattr(self, "z") else t
        for zf in (b[2], b[5]):
            k = int(np.argmin([abs(zf - zz) for zz in self.z]))
            if abs(self.z[k] - zf) < max(self.tol, 1e-9) and t < 0.5 * thin:
                face = self._flat_face(dt, zf)
                if face is not None:
                    self.notes.append(f"'{o.name}': conductor body taken as a sheet on z = {self._mm(self.z[k])} "
                                      f"(its thickness {self._mm(t)} is left out)")
                    return k, face_polygon(face, self.tol)
        raise PlanarError(f"'{o.name}': conductor body that is neither a thin sheet on a layer interface nor a "
                          "vertical via cylinder; the planar solver cannot model it")

    def _layers_h(self):
        return [{"h": b - a} for a, b in zip(self.z[:-1], self.z[1:])]

    def _flat_face(self, dt, zf: float) -> int | None:
        from ..kernel import occ as K
        best, area = None, 0.0
        import gmsh
        for f in K.object_faces(dt):
            flat, zz = is_horizontal(f, self.tol)
            if flat and abs(zz - zf) < max(self.tol, 1e-9):
                a = gmsh.model.occ.getMass(2, f)
                if a > area:
                    best, area = f, a
        return best

    def conductivity(self, sig: dict, planes: list[int], names: dict) -> float | None:
        """One conductivity for the metal of the layers (the planar solver has one; ground planes are lossless)."""
        on_planes = set().union(*[names.get(p, set()) for p in planes]) if planes else set()
        used = {s: objs - on_planes for s, objs in sig.items()}
        used = {s: o for s, o in used.items() if o}
        if not used:
            return None
        if len(used) > 1:
            finite = [s for s in used if s is not None]
            pick = min(finite) if finite else None
            self.notes.append("Metal with different conductivities ("
                              + "; ".join(f"{'PEC' if s is None else f'{s:.3g} S/m'}: {', '.join(sorted(o))}"
                                          for s, o in used.items())
                              + f"): the planar solver uses one, {('PEC' if pick is None else f'{pick:.3g} S/m')}, "
                              "for all of them")
            return pick
        s = next(iter(used))
        if planes and any(names.get(p) for p in planes):
            self.notes.append("Ground planes are lossless (perfect conductors) in the planar solver")
        return s

    def check_vias(self, vias: list[dict], model: PlanarModel) -> list[dict]:
        from shapely.geometry import Point
        out = []
        for v in vias:
            k0 = int(np.argmin([abs(v["z0"] - zz) for zz in self.z]))
            k1 = int(np.argmin([abs(v["z1"] - zz) for zz in self.z]))
            if abs(self.z[k0] - v["z0"]) > 1e-9 + self.tol or abs(self.z[k1] - v["z1"]) > 1e-9 + self.tol:
                self.errors.append(f"Via '{v['name']}': its ends are not on interfaces of the layers")
                continue
            if k1 in model.planes:
                self.errors.append(f"Via '{v['name']}': a via to an upper ground plane is not supported yet")
                continue
            if k1 not in model.metal:
                self.errors.append(f"Via '{v['name']}': no metal pad at its top end")
                continue
            ring = Point(v["x"], v["y"]).buffer(v["r"] * 1.05, 32)
            if not model.metal[k1].buffer(self.tol).contains(ring):
                self.errors.append(f"Via '{v['name']}': its top end needs a metal pad around it")
                continue
            below = max(p for p in model.planes if p <= k1) if k1 else 0
            to = None if k0 == below else k0
            if to is not None and (to not in model.metal or not model.metal[to].buffer(self.tol).contains(ring)):
                self.errors.append(f"Via '{v['name']}': its bottom end needs a metal pad or the ground plane below")
                continue
            out.append({"x": v["x"], "y": v["y"], "r": v["r"], "n": 8, "from": k1, "to": to, "name": v["name"]})
        return out

    def ports(self, model: PlanarModel) -> list[dict]:
        from shapely.geometry import LineString, Point, Polygon
        ev = self.ev
        out = []
        for e in self.design.ports():
            if e.kind not in schema.PLANAR_EXCITATIONS:
                self.errors.append(f"Port '{e.name}': {e.kind}s are not supported by the planar solver")
                continue
            faces = [f for _, f in self.faces_of(e)]
            if not faces:
                self.errors.append(f"Port '{e.name}' has no faces")
                continue
            b = _bbox([(2, f) for f in faces])
            # the port face is vertical; its trace in the plan is a segment A-B in any direction
            A, B = _plan_segment(faces)
            L = float(np.hypot(*(B - A)))
            if b[5] - b[2] <= self.tol or L <= self.tol or _plan_spread(faces, A, B) > 10 * self.tol:
                self.errors.append(f"Port '{e.name}': the port face must be a vertical rectangle")
                continue
            u = (B - A) / L                           # along the port face
            n = np.array([u[1], -u[0]])               # its horizontal normal
            ax = "X" if abs(n[0]) >= abs(n[1]) else "Y"
            c = np.r_[0.5 * (A + B), 0.5 * (b[2] + b[5])]
            if e.kind == "Lumped Port":
                k = int(np.argmin([abs(b[5] - zz) for zz in self.z]))
                if abs(self.z[k] - b[5]) > 1e-9 + self.tol or k not in model.metal:
                    self.errors.append(f"Port '{e.name}': its top edge must end on the metal of a layer")
                    continue
                below = max(p for p in model.planes if p < k)
                if abs(b[2] - self.z[below]) > 1e-9 + self.tol:
                    self.errors.append(f"Port '{e.name}': a lumped port must reach from the ground plane below "
                                       f"(z = {self._mm(self.z[below])}) up to the line")
                    continue
                w = L
                ref = (float(c[0]), float(c[1]))
            else:
                hits = []
                for k, g in model.metal.items():
                    if not (b[2] - self.tol <= self.z[k] <= b[5] + self.tol):
                        continue
                    seg = LineString([tuple(A), tuple(B)])
                    cut = g.buffer(self.tol * 10).intersection(seg)
                    for part in (cut.geoms if hasattr(cut, "geoms") else [cut]):
                        if part.length > 10 * self.tol:
                            hits.append((k, part))
                if len(hits) != 1:
                    self.errors.append(f"Port '{e.name}': a wave port needs exactly one line ending on it in the planar "
                                       f"solver (found {len(hits)})")
                    continue
                k, part = hits[0]
                w = float(part.length - 20 * self.tol)
                ref = (part.centroid.x, part.centroid.y)
            # the metal must be on one side only: the solver's feed line goes out on the other
            g = model.metal[k]
            probe = 0.25 * max(w, 1e-6)
            side = [g.buffer(self.tol).contains(Point(ref[0] + s * probe * n[0], ref[1] + s * probe * n[1]))
                    for s in (1.0, -1.0)]
            if side[0] == side[1]:
                self.errors.append(f"Port '{e.name}': the line must end at the port (metal on one side only)")
                continue
            d = -n if side[0] else n
            # no other metal in front of the port (the solver's feed line runs there)
            r0, t = np.array(ref), np.array([-d[1], d[0]])
            feed = Polygon([r0 - t * w, r0 + t * w, r0 + t * w + d * 3 * w, r0 - t * w + d * 3 * w])
            front = feed.difference(Point(ref).buffer(self.tol * 10))
            if g.intersection(front).area > 1e-6 * w * w:
                self.errors.append(f"Port '{e.name}': metal in front of the port; the line must end at the port with "
                                   "free space beyond it")
                continue
            p = e.props
            num = ev.integer(p["PortNumber"])
            if e.kind == "Lumped Port":
                from .bridge import lumped_impedance
                z = complex(lumped_impedance(ev, p))
                if abs(z.imag) > 0:
                    self.errors.append(f"Port '{e.name}': a complex port impedance is not supported by the planar "
                                       "solver")
                    continue
                zref = float(z.real)
            elif p.get("Renormalize") == "True":
                from .bridge import reference_impedance
                zref = float(np.real(reference_impedance(ev, p["RenormImpedance"])))
            else:
                zref = None
            if p.get("Deembed") == "True":
                self.errors.append(f"Port '{e.name}': de-embedding is not supported by the planar solver yet")
            out.append({"name": e.name, "number": num, "kind": e.kind, "ref": ref, "axis": ax,
                        "dir": (float(d[0]), float(d[1])), "width": w, "interface": k, "zref": zref})
        out.sort(key=lambda q: q["number"])
        if not out and not self.errors:
            raise PlanarError("The planar solver needs at least one port")
        return out

    def other_notes(self) -> None:
        des = self.design
        if des.settings.get("AutoOpen", "Off") != "Off":
            self.notes.append(f"Auto Open not used ({self.open_space} in the planar solver)")
        if des.mesh_ops:
            self.notes.append("Mesh operations not used (the planar solver meshes the metal itself)")
        for e in des.excitations:
            if e.enabled and e.kind not in schema.PLANAR_EXCITATIONS:
                self.errors.append(f"Excitation '{e.name}': {e.kind} is not supported by the planar solver")


def finite_board(setup) -> bool:
    """Setup option Board: the board ends at its outline (True) or goes on in x and y (False)."""
    return setup.props.get("Board", "Infinite") == "As drawn"


TOO_LARGE = "as drawn it needs more than"        # begins the reason of new_board that the mesh Coarse may remove


def new_board(project, design, frequency: float | None = None, mesh_level: str = "Fast") -> tuple[str, str]:
    """(option Board of a new setup of this design, why it is not "As drawn"). A setup starts with the board as it is drawn
    wherever that can be solved. "Infinite" is for designs that only the infinite board reads (Wave Ports, the outer
    boundary as ground, layers with different outlines) and, at a given frequency, for boards that are too
    large, such as big arrays, unless the mesh is Coarse."""
    ev, f = design.evaluator(project), frequency or 1e9
    try:
        model = extract(project, design, ev, f, finite=True)
    except PlanarError as e:
        try:
            extract(project, design, ev, f)
        except PlanarError:                           # not complete yet, or nothing that the planar solver reads
            return "As drawn", ""
        return "Infinite", e.reasons()[0]
    except Exception:  # noqa: BLE001 - a geometry that cannot be built yet
        return "As drawn", ""
    if frequency and mesh_level != "Coarse":
        from .planar_board import MOST, too_large
        if too_large(model, f):
            return "Infinite", f"{TOO_LARGE} {MOST} unknowns at {f / 1e9:.4g} GHz, an infinite board is solved faster"
    return "As drawn", ""


def add_boards(project, design) -> dict[str, str]:
    """The option Board for setups that have none, those of a 3D FEM design that has become planar: {setup: why it is not
    "As drawn"}."""
    out = {}
    for s in design.setups:
        if "Board" not in s.props:
            try:
                f = design.evaluator(project).freq(s.props["Frequency"])
            except Exception:  # noqa: BLE001 - the frequency is checked with the setup
                f = None
            s.props["Board"], out[s.name] = new_board(project, design, f, s.props.get("MeshLevel", "Fast"))
    return out


def via_spacing(setup, ev) -> float:
    """Setup option "Thin out vias closer than" in m, 0 without it."""
    text = str(setup.props.get("ViaSpacing", "") or "").strip()
    return ev.length(text) if text and finite_board(setup) else 0.0


def extract(project, design, ev, frequency: float, log=None, finite: bool = False, spacing: float = 0.0) -> PlanarModel:
    """Build the design into a scratch gmsh model and read it as a layered board. finite: a board that ends at its
    outline (finite_board of the setup); spacing: its vias are thinned out to this distance (via_spacing)."""
    import gmsh
    from ..kernel import occ as K
    if finite:
        from .planar_board import BoardExtractor as Reader
    else:
        Reader = Extractor
    K.ensure_gmsh()
    current = None
    try:
        current = gmsh.model.getCurrent()
    except Exception:  # noqa: BLE001
        pass
    gmsh.model.add("hertzon_planar")
    try:
        ctx = K.build_design(design, ev, names=K.model_names(design))
        if ctx.errors:
            raise PlanarError("; ".join(f"Geometry error in '{n}': {e}" for n, e in ctx.errors.items()))
        model = Reader(project, design, ev, ctx.built, frequency, log=log).run()
        if finite and spacing > 0:
            from .planar_board import thin_vias
            thin_vias(model, spacing)
        return model
    finally:
        gmsh.model.remove()
        if current:
            try:
                gmsh.model.setCurrent(current)
            except Exception:  # noqa: BLE001
                pass


def check_design(project, design) -> list[tuple[str, str]]:
    """Validation Check of a planar design: ("ok" | "info" | "warning" | "error", message) for what the planar solver
    reads, what it does not use and what stops it."""
    ev = design.evaluator(project)
    f0, finite = 1e9, any(finite_board(st) for st in design.setups[:1])
    for st in design.setups:
        try:
            f0 = ev.freq(st.props.get("Frequency", "1GHz"))
            finite = finite_board(st)
            break
        except Exception:  # noqa: BLE001
            pass
    try:
        model = extract(project, design, ev, f0, finite=finite)
    except PlanarError as e:
        return [("error", line) for line in e.reasons()]
    except Exception as e:  # noqa: BLE001 - a check must never stop the Validation Check
        return [("error", f"The planar model could not be read: {type(e).__name__}: {e}")]
    out = [("warning" if n.endswith(SMOOTH_METAL) else "info", n) for n in model.notes]
    out.append(("ok", f"Planar board: {len(model.layers)} layer(s), metal on {len(model.metal)} interface(s), "
                      f"{len(model.vias)} via(s), {len(model.ports)} port(s)"))
    return out


# ================================================================================================
# solve
# ================================================================================================
def planar_frequencies(setup, ev, only: str | None = None) -> tuple[float, list[tuple[str, np.ndarray]]]:
    """The solution frequency and the frequencies of every enabled sweep; only: of this sweep alone, enabled or
    not ("LastAdaptive": of none)."""
    from .sweeps import sweep_frequencies
    f0 = ev.freq(setup.props.get("Frequency", "5GHz"))
    sweeps = []
    for sw in setup.sweeps:
        if (sw.name != only) if only else (sw.props.get("Enabled", "True") != "True"):
            continue
        fr = np.asarray(sweep_frequencies(sw.props, ev), float)
        if len(fr):
            sweeps.append((sw.name, np.unique(fr)))
    return f0, sweeps


def solve_model(model: PlanarModel, f0: float, sweeps: list, mesh_level: str = "Fast", log=None,
                threads: int = 0, with_fields: bool = False, volume: bool = False, far_fields: tuple = (), closer: tuple = (), warn=None) -> dict:
    """Mesh and solve: S at the solution frequency and over every sweep. Returns
    {'LastAdaptive': (f, S, zc), sweep name: (f, S, zc), 'unknowns': N, 'times': {...}}. For a board as drawn only:
    far_fields, the sweeps whose far fields are wanted, closer, the sweeps with more frequencies at narrow resonances, and warn, called with
    what makes a result doubtful (else log)."""
    if model.board is not None:
        from .planar_board import solve_board
        return solve_board(model, f0, sweeps, mesh_level, log, with_fields, far_fields, closer, warn)
    from hertzon_mom import Model, rb_sweep
    from hertzon_mom.solver import renorm
    log = log or (lambda s: None)
    fs = [f0] + [f for _, fr in sweeps for f in (fr.min(), fr.max())]
    fmin, fmax = min(fs), max(fs)
    geo = model.geometry()
    t = time.time()
    m = Model(geo, sigma=model.sigma, fmin=fmin, fmax=fmax, mesh_level=mesh_level.lower())
    out = {"unknowns": int(m.mesh.Ne), "times": {"mesh": time.time() - t}}
    log(f"Planar mesh: {m.mesh.Ne} unknowns on {len(m.mesh.tris)} triangles ({mesh_level.lower()} mesh)")
    zref = [p["zref"] for p in model.ports]

    def refer(S, zc):
        if all(z is None for z in zref):
            return renorm(S, zc, None)
        z0 = np.array([zc[k].real if z is None else z for k, z in enumerate(zref)], float)
        return renorm(S, zc, z0)

    def single(f):
        S, gam, _, X = m.solve(float(f))
        zc = m.port_zc(float(f), gam)
        return refer(S, zc), zc, X

    wide = [len(fr) > 1 and fr.max() - fr.min() >= 1e-6 * fr.max() for _, fr in sweeps]
    # the first sweep over the solution frequency brings the currents there as well
    home = next((i for i, (_, fr) in enumerate(sweeps) if wide[i] and fr.min() <= f0 <= fr.max()), None)
    order = sorted(range(len(sweeps)), key=lambda i: i != home)
    if home is None:
        t = time.time()
        S, zc, X = single(f0)
        out["LastAdaptive"] = (np.array([f0]), S[None], zc[None])
        out["times"]["single"] = time.time() - t
    for i in order:
        name, fr = sweeps[i]
        t = time.time()
        if not wide[i]:
            rows = [single(f) for f in fr]
            out[name] = (fr, np.array([r[0] for r in rows]), np.array([r[1] for r in rows]))
        else:
            f, S, mid, tm, err = rb_sweep(m, float(fr.min()), float(fr.max()), freqs=fr, z0=None, at=[f0] if i == home else (),
                                          log=lambda s, n=name: log(f"Sweep '{n}': {s}"))
            ZC = tm["zc"]
            out[name] = (f, np.array([refer(S[j], ZC[j]) for j in range(len(f))]), ZC)
            log(f"Sweep '{name}': {len(f)} frequencies from {len(mid)} factorised matri{'x' if len(mid) == 1 else 'ces'}")
            if i == home:
                X = tm["X"][0]
        out["times"][name] = time.time() - t
        if i == home:
            out["times"]["single"] = out["times"][name]                 # solved together
    if home is not None or with_fields:
        S, gam = m.waves(X, f=f0)                                       # also for the currents of driven ports below
        zc = m.port_zc(f0, gam)
        out["LastAdaptive"] = (np.array([f0]), refer(S, zc)[None], zc[None])
    if with_fields:
        t = time.time()
        out["fields"] = port_fields(m, model, f0, X, volume)
        out["times"]["fields"] = time.time() - t
    return out


def field_grid(model: PlanarModel, cells: int = 80) -> tuple[tuple, np.ndarray]:
    """Window (xmin, ymin, xmax, ymax) and heights (in the stack, z = 0 at the bottom ground) of the E and H grid:
    the board outline; six heights in every layer, just inside its faces and between, and twelve above the board
    up to half its size (none above a top ground plane)."""
    if model.outline is None:
        from shapely.ops import unary_union
        b = unary_union(list(model.metal.values())).bounds
        m = 0.1 * max(b[2] - b[0], b[3] - b[1])
        model.outline = (b[0] - m, b[1] - m, b[2] + m, b[3] + m)
    x0, y0, x1, y1 = model.outline
    L = max(x1 - x0, y1 - y0)
    zs = np.asarray(model.z, float) - model.z[0]
    hs = []
    for a, b in zip(zs[:-1], zs[1:]):
        hs += list(a + (b - a) * np.linspace(0.02, 0.98, 6))
    if len(model.z) - 1 not in model.planes:
        T = zs[-1]
        hs += list(zs[-1] + np.geomspace(0.02 * T, max(0.5 * L, 3 * T), 12))
    return (x0, y0, x1, y1), np.array(hs)


def port_fields(m, model: PlanarModel, f0: float, X, volume: bool = False) -> dict:
    """Surface currents and far field samples of every port at f0, each port driven with 1 W incident and the
    others terminated in their line impedance (hertzon_mom.currents): {port number: {...}}. volume: also E and H
    on a grid in and above the board (hertzon_mom.nearfield)."""
    from hertzon_mom.currents import surface_currents
    from hertzon_mom.farfield import far_field_samples, far_field_from_samples
    out = {}
    radiates = not m.stack.covered
    for k, p in enumerate(model.ports):
        layers = []
        for li, s_if in enumerate(m.layer_if):
            cur = surface_currents(m, f0, port=k, X=X, layer=li)
            if len(cur["tris"]):
                layers.append((float(model.z[int(s_if)]), cur))
        x, b, zc = m.port_drive(X, k)
        x = x * np.sqrt(2.0 / zc[k])                                   # 1 W incident
        pacc = float(1.0 - np.sum(zc * abs(b) ** 2) / zc[k])
        smp, prad = [], 0.0
        if radiates:
            smp = far_field_samples(m, x)
            th = np.linspace(0, np.pi / 2, 61); ph = np.linspace(0, 2 * np.pi, 121)
            T, P = np.meshgrid(th, ph, indexing="ij")
            Et, Ep = far_field_from_samples(m.stack, smp, f0, T, P)
            U = (abs(Et) ** 2 + abs(Ep) ** 2) / (2 * ETA0)
            prad = float(np.trapezoid(np.trapezoid(U * np.sin(th)[:, None], ph, axis=1), th))
        out[int(p["number"])] = {"layers": layers, "samples": smp, "P_accepted": pacc, "P_radiated": prad}
        if volume:
            from hertzon_mom.nearfield import near_fields
            win, hs = field_grid(model)
            L = max(win[2] - win[0], win[3] - win[1])
            wmin = min(q["width"] for q in model.ports)
            nf = near_fields(m, x, f0, hs, bounds=win, cell=min(L / 80, max(L / 200, wmin / 4)))
            out[int(p["number"])]["volume"] = {"x": nf["x"], "y": nf["y"], "z": nf["z"] + model.z[0],
                                               "E": nf["E"].astype(np.complex64), "H": nf["H"].astype(np.complex64)}
    return out


ETA0 = 376.730313668


def save_port_fields(store, label: str, f0: float, fields: dict, geometry: dict) -> None:
    """fields_<label>.npz (surface current per metal layer and port, for Plot Fields) and, when the board
    radiates, huygens_<label>.npz with the far field current samples (farfield_post evaluates the infinite
    spheres from it, sphere_fields; planar_board.save_sources writes the one of a board as drawn)."""
    fo = {"planar": np.array([1]), "freq_0": np.array([f0])}
    for num, d in fields.items():
        for li, (z, cur) in enumerate(d["layers"]):
            if f"nodes_{li}" not in fo:
                fo[f"nodes_{li}"] = np.column_stack([cur["nodes"], np.full(len(cur["nodes"]), z)])
                fo[f"tris_{li}"] = np.asarray(cur["tris"], np.int64)
            J = np.zeros((len(cur["J"]), 3), np.complex128)
            J[:, :2] = cur["J"]
            fo[f"Jsurf_0_{num}_{li}"] = J
        if "volume" in d:
            v = d["volume"]
            fo.update(grid_x=v["x"], grid_y=v["y"], grid_z=v["z"])
            fo[f"E_0_{num}"], fo[f"H_0_{num}"] = v["E"], v["H"]
    store.save_npz(f"fields_{label}.npz", **fo)
    if "board" in geometry:
        return
    if not all(d["samples"] for d in fields.values()):
        (store.folder / f"huygens_{label}.npz").unlink(missing_ok=True)
        return
    ho = {"planar": np.array([1]), "stamp": np.array([int(time.time() * 1000) % 2 ** 31]),
          "freq_0": np.array([f0]),
          "stack": np.array([json.dumps({"stack": geometry["stack"], "planes": geometry.get("planes", [])})])}
    for num, d in fields.items():
        ho[f"Prad_0_{num}"] = np.array([d["P_radiated"]])
        ho[f"Pacc_0_{num}"] = np.array([d["P_accepted"]])
        for i, smp in enumerate(d["samples"]):
            ho[f"pts_0_{num}_{i}"] = smp["pts"]
            ho[f"w_0_{num}_{i}"] = smp["w"]
            ho[f"J_0_{num}_{i}"] = smp["J"]
            ho[f"if_0_{num}_{i}"] = np.array([smp["interface"]])
    store.save_npz(f"huygens_{label}.npz", **ho)


def sphere_fields(huy: dict, res: dict, shape: tuple, Tg: np.ndarray, Pg: np.ndarray, R=None) -> dict:
    """The far field file content of an infinite sphere of a planar solution: E (3, theta, phi) in cartesian
    components (r e^{jkr} normalized) of every port, from the stored current samples; zero below the ground
    plane of an infinite board."""
    if "board" in huy:
        from .planar_board import sphere_fields as whole_sphere
        return whole_sphere(huy, res, shape, Tg, Pg, R)
    from hertzon_mom.farfield import far_field_from_samples
    from hertzon_mom.stack import Stack
    sd = json.loads(str(huy["stack"][0]))
    stack = Stack(sd["stack"], planes=sd.get("planes", ()))
    res["gnd"] = np.array([2, 0.0, 1.0])
    ports = sorted({int(k.split("_")[2]) for k in huy if k.startswith("Prad_")})
    for k in sorted({key.split("_")[1] for key in huy if key.startswith("freq_")}):
        f = float(huy[f"freq_{k}"][0])
        for num in ports:
            smp = []
            i = 0
            while f"pts_{k}_{num}_{i}" in huy:
                smp.append({"pts": huy[f"pts_{k}_{num}_{i}"], "w": huy[f"w_{k}_{num}_{i}"],
                            "J": huy[f"J_{k}_{num}_{i}"], "interface": int(huy[f"if_{k}_{num}_{i}"][0])})
                i += 1
            Et, Ep = far_field_from_samples(stack, smp, f, Tg, Pg)
            st, ct, sp, cp = np.sin(Tg), np.cos(Tg), np.sin(Pg), np.cos(Pg)
            E = np.stack([Et * ct * cp - Ep * sp, Et * ct * sp + Ep * cp, -Et * st])
            if R is not None:
                E = R.T @ E
            res[f"E_{k}_{num}"] = E.reshape((3,) + tuple(shape))
            res[f"Prad_{k}_{num}"] = huy[f"Prad_{k}_{num}"]
        res[f"freq_{k}"] = np.array([f])
    return res


class PlanarRun:
    """The solver process of a planar setup: extract, solve, store the results like a driven solution."""

    def __init__(self, project, design, setup, out: Path):
        from .results import ResultStore
        self.project, self.design, self.setup, self.out = project, design, setup, Path(out)
        self.ev = design.evaluator(project)
        self.store = ResultStore(self.out)
        self.t0 = time.time()
        self.profile: list = []

    def step(self, name: str, t: float) -> None:
        from .bridge import peak_memory
        self.profile.append({"task": name, "elapsed": time.time() - t, "total": time.time() - self.t0,
                             "memory": peak_memory()})
        self.store.write_json("profile.json", self.profile)

    def only_sweep(self, model_key: str) -> str | None:
        """The one sweep to solve: the sweep of the goals in an optimization, or Analyze on a sweep while the other
        sweeps on disk still belong to this model. None: every enabled sweep."""
        goal = os.environ.get("HERTZON_GOAL_SWEEP", "")
        if goal:
            return goal
        only = os.environ.get("HERTZON_ONLY_SWEEP", "")
        if only and (self.store.read_json("status.json", {}) or {}).get("model_key") not in (None, model_key):
            for sw in self.setup.sweeps:             # the model changed: the other sweeps are solved again too
                if sw.name == only:
                    sw.props["Enabled"] = "True"
            return None
        return only or None

    def run(self) -> None:
        from .bridge import emit, info, warn, solver_threads, hard_exit, _mark_compiled
        from .keys import model_key, setup_key
        from .results import running_status
        keys = {"model_key": model_key(self.project, self.design, self.setup),
                "setup_key": setup_key(self.setup, self.design)}
        (self.out / "ABORT").unlink(missing_ok=True)
        if os.environ.get("HERTZON_MESH_ONLY") == "1":
            raise PlanarError("Generate Mesh is for 3D FEM: a planar design meshes its metal in every analysis")
        self.store.write_json("status.json", running_status())
        threads = solver_threads(self.setup)
        try:
            import numba
            numba.set_num_threads(min(threads, numba.config.NUMBA_NUM_THREADS))
        except Exception:  # noqa: BLE001
            pass
        info(f"Using {threads} core(s)")
        emit("progress", value=3, text="Reading the layered board")
        t = time.time()
        f0, sweeps = planar_frequencies(self.setup, self.ev, self.only_sweep(keys["model_key"]))
        finite = finite_board(self.setup)
        model = extract(self.project, self.design, self.ev, f0, finite=finite, spacing=via_spacing(self.setup, self.ev))
        for n in model.notes:
            info(n)
        info(f"Planar model: {len(model.layers)} layer(s), metal on {len(model.metal)} interface(s), "
             f"{len(model.vias)} via(s), {len(model.ports)} port(s), "
             + ("PEC metal" if model.sigma is None else f"metal conductivity {model.sigma:.4g} S/m"))
        self.step("Geometry", t)
        # written first: it marks the folder (Touchstone header, field plots) as planar; completed at the end
        self.store.write_json("planar.json", {"notes": model.notes})
        port_map = [{"name": p["name"], "number": p["number"], "kind": p["kind"], "modes": 1, "mode_names": None,
                     "renorm": None, "renorm_ohm": None, "deembed": 0.0} for p in model.ports]
        self.store.write_json("ports.json", port_map)
        (self.store.folder / "terminals.json").unlink(missing_ok=True)
        emit("progress", value=10, text="Planar solve")
        level = self.setup.props.get("MeshLevel", "Fast")
        t = time.time()
        volume = self.setup.props.get("SaveFields", "False") == "True"
        if volume and finite:
            info("E and H fields in and above the board are not available for a board as drawn: only surface currents "
                 "and far fields are computed")
        elif volume:
            info("E and H fields in and above the board will be computed at the solution frequency")
        far = tuple(sw.name for sw in self.setup.sweeps if finite and sw.props.get("SaveFarFields", "False") == "True")
        closer = tuple(sw.name for sw in self.setup.sweeps if finite and sw.props.get("Resonances", "False") == "True")
        res = solve_model(model, f0, sweeps, level, log=info, threads=threads, with_fields=True, volume=volume,
                          far_fields=far, closer=closer, warn=warn)
        n = res["unknowns"]
        t2 = time.time()
        if finite:
            from .planar_board import save_board_fields
            save_board_fields(self.store, model, f0, res["fields"], [s for s, _ in sweeps], info, closer)
        else:
            save_port_fields(self.store, "LastAdaptive", f0, res["fields"], model.geometry())
            what = "Surface currents, E and H fields" if volume else "Surface currents"
            info(f"{what} and far field data at {f0 / 1e9:.6g} GHz computed in "
                 f"{res['times']['fields']:.1f} s")
        self.step("Fields", t2)
        for name in ["LastAdaptive"] + [s for s, _ in sweeps]:
            f, S, zc = res[name]
            z0 = np.array([p["zref"] if p["zref"] is not None else float(np.mean(zc[:, k].real))
                           for k, p in enumerate(model.ports)], float)
            self.store.save_sparams(name, f, S, z0, port_map, zo=zc)
            if name != "LastAdaptive" and not (finite and len(sweeps) > 1):
                info(f"Sweep '{name}' finished in {res['times'][name]:.1f} s")
        if finite and len(sweeps) > 1:           # a board as drawn solves all frequencies of the setup together
            info(f"{len(sweeps)} sweeps finished together in {res['times'][sweeps[0][0]]:.1f} s")
        self.step("Planar solve", t)
        conv = {"passes": [{"pass": 1, "tets": n, "time": res["times"]["mesh"] + res["times"]["single"]}],
                "converged": True, "planar": True, "unknowns": n, "mesh_level": level, "frequencies": [f0],
                "final_tets": n, "running": False}
        self.store.write_json("convergence.json", conv)
        emit("convergence", **conv)
        self.store.write_json("planar.json", {"unknowns": n, "mesh_level": level, "notes": model.notes,
                                              "layers": model.layers, "planes": model.planes,
                                              "board": "As drawn" if finite else "Infinite",
                                              "sigma": model.sigma, "times": res["times"],
                                              "ports": [{k: v for k, v in p.items()} for p in model.ports]})
        self.store.write_json("status.json", {"state": "done", "finished": time.time(),
                                              "elapsed": time.time() - self.t0, **keys})
        _mark_compiled()
        emit("progress", value=100, text="Solution complete")
        emit("done", elapsed=time.time() - self.t0)
        hard_exit()
