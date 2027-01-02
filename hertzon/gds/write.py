"""A design as a layout file: bodies that lie in the plane of the chip become shapes, on a layer for each material and height.

The bodies are cut at half their height by the CAD kernel. A curve becomes a row of corners less than half a nanometre off it, on the
usual grid of 1 nm. The leads, the pieces of guide between a port and the reference plane of its S-parameters, are left out, so that
the file holds the component the S-parameters belong to. Each port is a label at its reference plane, which the import reads again.
Lengths are in nanometres, as in :mod:`.layout`.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import gmsh
import numpy as np
import shapely
from shapely.geometry import LineString, Polygon, box

from ..export import gerber as G
from ..kernel import occ as K
from ..model.design import Design, Project
from ..model.materials import is_conductor
from ..solver import scaling
from . import process as T
from .layout import LayoutError, available, parse, polygons_of
from .model import Side, design_name

OFF = 0.4                   # the corners of a curve are at most this far off it
SHEETS = ("Perfect E", "Finite Conductivity")       # boundaries that make a sheet a piece of metal
PINS = (1, 10)              # the layer of the labels: the pins of the open processes
CORNERS = 4000              # of one polygon; older readers take no more than 8190


@dataclass
class Group:
    """The bodies of one material between the same heights."""
    material: str
    bottom: float
    top: float
    bodies: list[str] = field(default_factory=list)
    shapes: list[Polygon] = field(default_factory=list)
    layer: str = ""             # in the file; 3/0 & 6/0 puts them on both
    use: bool = True


@dataclass
class Pin:
    """A port: where its reference plane crosses the guide, and the lead in front of it."""
    name: str
    at: tuple[float, float]
    plane: LineString
    lead: Polygon | None = None


@dataclass
class Sections:
    """The bodies of a design seen from above."""
    design: str
    groups: list[Group]
    pins: list[Pin]
    notes: list[str] = field(default_factory=list)

    def shapes(self, g: Group, leads: bool = False) -> list[Polygon]:
        """The shapes of a group as they are written, with the leads or without."""
        cut = [] if leads else [p.lead for p in self.pins if p.lead is not None]
        return g.shapes if not cut else polygons_of(shapely.difference(shapely.MultiPolygon(g.shapes), shapely.union_all(cut), grid_size=1))


def _ring(loop: G.Loop, k: float) -> list[tuple[float, float]]:
    out = []
    for s in loop.segs:
        full = 96 if s[0] == "L" else math.ceil(math.pi / math.acos(1 - min(OFF / (math.dist(s[1], s[3]) * k), 0.2)))
        out += G._sample_seg(s, full)[:-1]
    return [(x * k, y * k) for x, y in out]


def _shapes(faces, k: float) -> list[Polygon]:
    """Flat faces of the kernel, K nanometres in its unit, as polygons on the grid."""
    got = []
    for c in G._union(faces, OFF / k):
        outer, *holes = (r for r in (_ring(q, k) for q in (c.outer, *c.holes)) if len(r) > 2)
        got.append(shapely.make_valid(Polygon(outer, holes)))
    return polygons_of(shapely.union_all(got, grid_size=1)) if got else []


def _pins(des: Design, ev, ctx, k: float, middle: np.ndarray) -> tuple[list[Pin], list[str]]:
    """The ports in upright planes along x or y. MIDDLE of the model tells which way they look."""
    out, notes = [], []
    for e in des.excitations:
        faces = [f for o in e.objects for f in G._faces_of(ctx.built.get(o, []))]
        for f in e.faces:
            have = K.object_faces(ctx.built.get(f.obj, []))
            faces += have if f.face < 0 else have[f.face:f.face + 1]
        boxes = [gmsh.model.occ.getBoundingBox(2, f) for f in faces]
        if e.kind != "Wave Port" or not e.enabled or not boxes:
            continue
        lo, hi = np.min(boxes, 0)[:2] * k, np.max(boxes, 0)[3:5] * k
        axis = int(np.argmin(hi - lo))
        if hi[axis] - lo[axis] > 2:
            notes.append(f"port {e.name} is not in a plane across x or y: it has no label")
            continue
        edge, back = round((lo[axis] + hi[axis]) / 2), 0.0
        if e.props.get("Deembed") == "True":
            back = max(ev.length(e.props.get("DeembedDistance") or "0") * k, 0.0)
        side = Side(e.name, axis, 1 if edge > middle[axis] else -1, edge)
        a, b, c = float(lo[1 - axis]), float(hi[1 - axis]), edge - side.out * back
        plane = LineString([(c, a), (c, b)] if axis == 0 else [(a, c), (b, c)])
        out.append(Pin(e.name, plane.centroid.coords[0], plane, side.strip(a - 1, b + 1, 1, -back) if back else None))
    return out, notes


def sections(project: Project, des: Design) -> Sections:
    """Cut the bodies of a design. Each group gets the layer that a process has for its material and thickness."""
    prev = gmsh.model.getCurrent() if gmsh.isInitialized() else None
    K.ensure_gmsh("hertzon_gds")
    gmsh.model.remove()
    gmsh.model.add("hertzon_gds")
    try:
        return _sections(project, des)
    finally:
        gmsh.model.remove()
        if prev and prev != "hertzon_gds" and prev in gmsh.model.list():
            gmsh.model.setCurrent(prev)


def _sections(project: Project, des: Design) -> Sections:
    ev = scaling.enlarged(des, des.evaluator(project))
    k = 1e9 / ev.enlarged
    ctx = K.build_design(des, ev)
    notes = [f"{name} cannot be built: {e}" for name, e in ctx.errors.items()]
    ports = {o for e in des.excitations for o in e.objects}
    metal = {o: b.kind for b in des.boundaries if b.enabled and b.kind in SHEETS for o in b.objects}
    groups: list[Group] = []
    lo, hi = np.full(2, np.inf), np.full(2, -np.inf)
    for o in des.live_objects():
        dt = ctx.built.get(o.name, [])
        if not dt or not o.model or o.name in ports or o.history[0].kind == "CreateRegion" or not (o.dim == 3 or o.name in metal):
            continue
        boxes = np.array([gmsh.model.occ.getBoundingBox(d, t) for d, t in dt])
        lo, hi = np.minimum(lo, boxes[:, :2].min(0) * k), np.maximum(hi, boxes[:, 3:5].max(0) * k)
        bottom, top = (v * k for v in G._zrange(dt))
        if o.dim == 2 and top - bottom > 1:
            notes.append(f"sheet {o.name} does not lie in the plane of the chip: it is not written")
            continue
        material = o.material if o.dim == 3 else metal[o.name]
        g = next((g for g in groups if g.material == material and abs(g.bottom - bottom) < 1 and abs(g.top - top) < 1), None)
        if g is None:
            groups.append(g := Group(material, bottom, top))
        g.bodies.append(o.name)
        g.shapes += _shapes(G._section(dt, (bottom + top) / 2 / k) if o.dim == 3 else [(2, f) for f in G._faces_of(dt)], k)
    for g in groups:
        g.shapes = polygons_of(shapely.union_all(g.shapes, grid_size=1)) if g.shapes else []
    pins, more = _pins(des, ev, ctx, k, (lo + hi) / 2) if groups else ([], [])
    out = Sections(des.name, groups, pins, notes + more)
    assign(out, project, halved=any(b.enabled and b.kind == "Symmetry" for b in des.boundaries))
    # the labels belong in the middle of the guides
    written = shapely.union_all([q for g in groups if g.use for q in g.shapes])
    for p in pins:
        cut = shapely.intersection(written, p.plane.buffer(1, cap_style="flat"))
        pieces = [q for q in getattr(cut, "geoms", [cut]) if not q.is_empty]
        if pieces:
            c = min(pieces, key=lambda q: q.distance(p.plane.centroid)).centroid
            p.at = (round(c.x), round(c.y))
    return out


def assign(s: Sections, project: Project, process: str = "", halved: bool = False) -> None:
    """Give each group the layer of a process (the first that knows it) for its material and thickness, or a free one. Bodies around
    others, such as the cladding, and air are not written."""
    if process and process not in T.processes():
        raise LayoutError(f"there is no process '{process}', only {', '.join(T.processes())}")
    known = [T.processes()[process]] if process else list(T.processes().values())
    taken: set[str] = set()

    def layer(g: Group) -> str:
        """The simplest of the joined layers, without those cut out of it."""
        for q in known:
            for y in q.layers:
                t = _nm(y.thickness)
                if y.material == g.material and t and min(abs(g.top - g.bottom - t), abs(2 * (g.top - g.bottom) - t) if halved else t) < 0.05 * t:
                    return min((re.sub(r"\s*-.*", "", part).strip() for part in y.source.split("+")), key=len)
        return ""
    for g in s.groups:
        m = project.material(g.material)
        air = m is not None and g.top > g.bottom and not is_conductor(m) and g.material in ("vacuum", "air")
        around = any(o.material != g.material and o.bottom >= g.bottom - 1 and o.top <= g.top + 1 and o.shapes and g.shapes
                     and box(*shapely.union_all(g.shapes).bounds).buffer(1).contains(box(*shapely.union_all(o.shapes).bounds)) for o in s.groups)
        g.use, g.layer = bool(g.shapes) and not air and not around, layer(g)
        taken |= {g.layer} if g.use else set()
    for g in s.groups:
        if not g.layer:
            g.layer = next(f"{n}/0" for n in range(1, 10 ** 5) if f"{n}/0" not in taken)
            taken |= {g.layer} if g.use else set()


def _nm(text: str) -> float:
    from ..model.expr import Evaluator
    try:
        return Evaluator({}, "um").length(text) * 1e9
    except ValueError:
        return 0.0


def save(s: Sections, path, labels: bool = True, leads: bool = False, cell: str = "") -> list[str]:
    """Write the groups that are used to a GDSII file, or to an OASIS file when the name ends with .oas. Returns what was written."""
    if not available():
        raise LayoutError("Layouts are written by the Python package gdstk, which this installation does not have")
    import gdstk
    used, path = [g for g in s.groups if g.use and g.shapes], Path(path)
    if not used:
        raise LayoutError("there is no body to write")
    lib = gdstk.Library("Hertzon", unit=1e-6, precision=1e-9)
    c = lib.new_cell(cell or design_name(s.design))
    lines = []
    for g in used:
        first, *more = parse(g.layer)
        if any(sign != "&" for sign, _, _ in more):
            raise LayoutError(f"shapes cannot be written to '{g.layer}'. Give one layer, such as 1/0, or several joined by &")
        shapes = s.shapes(g, leads)
        for q in shapes:
            outer = gdstk.Polygon(np.asarray(q.exterior.coords)[:-1] / 1e3)
            holes = [gdstk.Polygon(np.asarray(r.coords)[:-1] / 1e3) for r in q.interiors]
            for p in gdstk.boolean(outer, holes, "not", precision=1e-4) if holes else [outer]:
                c.add(*(gdstk.Polygon(p.points, a, b) for _, a, b in (first, *more)))
        lines.append(f"Layer {g.layer}: {len(shapes)} shape{'s' * (len(shapes) != 1)} of {g.material}, {', '.join(g.bodies[:6])}"
                     + (f" and {len(g.bodies) - 6} more" if len(g.bodies) > 6 else ""))
    for p in s.pins if labels else []:
        c.add(gdstk.Label(p.name, (p.at[0] / 1e3, p.at[1] / 1e3), layer=PINS[0], texttype=PINS[1]))
    if labels and s.pins:
        lines.append(f"Labels on layer {PINS[0]}/{PINS[1]}: {', '.join(p.name for p in s.pins)}")
    if path.suffix.lower() in (".oas", ".oasis"):
        lib.write_oas(str(path))
    else:
        lib.write_gds(str(path), max_points=CORNERS)
    return lines
