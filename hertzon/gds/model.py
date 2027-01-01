"""From a layout to a design that is ready to solve.

1. :func:`plan` takes a cell and the layers that matter (:mod:`.process`) and finds where guides reach the edge of the region.
2. :func:`build` makes the design: the guides with their lines and arcs (:mod:`.curves`), the cladding, a wave port at each of these
   places, the mesh, the open sides, a setup and reports.

The rule of the PCB import holds here too: what is loaded is simulated, and the report names what is not.

A guide goes straight on for a short piece, the lead, before its port, and the port moves its reference plane back by that piece:
the fields of a bend or a taper that starts right at the edge have died away at the port. The cladding is a box, or goes along with
the guides when that saves a quarter of its volume, since memory and time grow with the volume. Lengths are in nanometres, as in
:mod:`.layout`.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from typing import NamedTuple

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon, box

from ..model import schema
from ..model.design import Assignment, Command, Design, FaceRef, FieldPlot, Setup, Sweep
from ..model.design import Report as Plot
from ..model.expr import C0, Evaluator
from ..model.materials import default_color, dispersive_eps, is_conductor, library_material
from . import curves
from . import process as T
from .layout import Layout, LayoutError, parse, polygons_of
from .process import NITRIDE, SILICA, SILICON, Layer

COLORS = {SILICON: "#7d7fa6", SILICA: "#bcd8e8", NITRIDE: "#6fa58d"}
MODES = ("TE", "TM", "TE and TM")
NARROWEST = 0.1                         # of the wavelength: a narrower guide is the tip of a taper, not a port
WIDEST = 4000                           # a wider one is no guide
INSET = 5                               # the end of a guide may be uneven by this much
PER_WAVELENGTH = 5                      # mesh edges per wavelength in the material
ALONG = 0.75                            # of the box: the cladding goes along with the guides when it needs less than this
TETS = 5.9                              # tetrahedra per cube of their edge length
GROWTH = 0.41                           # how fast the edges grow with the distance from a guide, up to those of the cladding
MOST = 3_000_000                        # tetrahedra: with more in the guides alone nothing is made
MOST_MODES = 8                          # of a port, when they are counted here
CUTOFF = 0.02                           # the normalized index at which a mode is about to be led: the effective index method is late there


@dataclass
class Port:
    """A place where a guide crosses the edge of the region at a right angle."""
    side: str                   # -x, +y, +x or -y
    at: float                   # its middle along the side
    width: float
    layer: str
    label: str = ""
    number: int = 0
    use: bool = True
    angle: float = 0.0          # degrees between the guide and the normal of the side

    @property
    def ends(self) -> tuple[float, float]:
        return self.at - self.width / 2, self.at + self.width / 2


@dataclass
class Plan:
    layout: Layout
    cell: str
    layers: list[Layer]
    window: tuple[float, float, float, float] | None = None     # the part of the cell to import, None: all of it
    process: str = ""           # the name of the one the layers come from, and its layers
    base: T.Process = field(default_factory=lambda: T.Process(()), repr=False)
    start: str = "1500nm"
    stop: str = "1600nm"
    light: str = "TE"           # of MODES
    below: str = SILICA         # the material under the guides, and the one around and above them
    around: str = SILICA
    fine: bool = False          # a mesh for resonance wavelengths
    modes: int = 0              # of each port, 0: enough to have the light that was asked for among them
    lead: str = "500nm"
    side: str = ""              # distances from the guides to the walls of the cladding, empty: from the decay of the field
    height: str = ""
    ports: list[Port] = field(default_factory=list)
    _shapes: tuple = field(default=(None, None), repr=False)

    def used(self) -> list[Layer]:
        return [y for y in self.layers if y.use]

    def readable(self) -> bool:
        """An area is chosen, or the cell is small enough to be read as a whole."""
        return self.window is not None or not self.layout.large(self.cell)

    def band(self) -> tuple[float, float]:
        return tuple(C0 / Evaluator({}, "um").freq(v) * 1e9 for v in (self.start, self.stop))

    def wavelength(self) -> float:
        """The middle of the band."""
        return sum(self.band()) / 2

    def index(self, material: str, project=None) -> float:
        """Refractive index of a material in the middle of the band, 0 for a metal."""
        m = project.material(material) if project else library_material(material)
        if m is None:
            raise LayoutError(f"there is no material '{material}'")
        if is_conductor(m):
            return 0.0
        eps = dispersive_eps(m, Evaluator({}, "um"))
        return math.sqrt((eps(C0 / self.wavelength() * 1e9) if eps else complex(float(m.permittivity or 1))).real)

    def heights(self, project=None) -> dict[str, tuple[float, float]]:
        """Lower and upper face of the layers that are used."""
        names = [y.name for y in self.used()]
        for n in names:
            if not re.fullmatch(r"[A-Za-z]\w*", n, re.ASCII):
                raise LayoutError(f"'{n}' is no name for a layer. Use letters, digits and _, a letter first")
            if names.count(n) > 1:
                raise LayoutError(f"there are two layers with the name {n}")
        ev = Evaluator({**(project.variables if project else {}), **variables(self)}, "um")
        out = {}
        for y in self.used():
            z, t = (ev.length(f"{y.name}_{k}") * 1e9 for k in "zt")
            if t <= 0:
                raise LayoutError(f"layer {y.name} has no thickness")
            out[y.name] = (z, z + t)
        return out

    def shapes(self) -> dict[str, list[Polygon]]:
        """The shapes of the layers that are used, in the window."""
        key = (self.cell, self.window, tuple((y.name, y.source) for y in self.used()))
        if self._shapes[0] != key:
            self._shapes = (key, {y.name: self.layout.shapes(self.cell, y.source, self.window) for y in self.used()})
        return self._shapes[1]


def variables(pl: Plan) -> dict[str, str]:
    """The heights of the layers as variables of the design."""
    return {f"{y.name}_{k}": v for y in pl.used() for k, v in (("z", y.bottom), ("t", y.thickness))}


def _present(source: str, have) -> str:
    """A layer expression without the layers a file does not have, empty when nothing is left."""
    out = ""
    for sign, a, b in parse(source):
        here = f"{a}/{b}"
        if here in have:
            out = f"{out} {sign} {here}" if out else here if sign == "+" else ""
        elif sign == "&":
            out = ""
    return out


def plan(layout: Layout, cell: str = "", process="", window=None, project=None, **options) -> Plan:
    """The import of a cell (the largest one) with the layers of a process: its name, a :class:`.process.Process`, or the one that
    knows most of the layers of the cell."""
    cell = cell or layout.tops[0]
    have, known = layout.layers(cell), T.processes()
    if isinstance(process, T.Process):
        q, process = process, ""
    else:
        process = process or T.match(have)
        if process not in known:
            raise LayoutError(f"there is no process '{process}', only {', '.join(known)}")
        q = known[process]
    rows = [replace(y, source=_present(y.source, have)) for y in q.layers]
    rows = [y for y in rows if y.source]
    taken = {f"{a}/{b}" for y in rows for _, a, b in parse(y.source)}
    rows += [Layer(k, f"Layer{k.replace('/', '_')}", use=False, note=q.others.get(k, "")) for k in have if k not in taken]
    options = {"below": q.below, "around": q.around, **options}
    # cells of design kits tell their light: ebeam_gc_te1550
    m = re.search(r"(?:^|_)(te|tm)?_?([89]\d\d|1[2-6]\d\d)(?=_|$)", cell.lower())
    if m:
        middle = int(m.group(2))
        options = {"start": f"{middle - 50}nm", "stop": f"{middle + 50}nm", "light": (m.group(1) or "te").upper(), **options}
    pl = Plan(layout, cell, rows, window, process, q, **options)
    if pl.used() and pl.readable():
        try:
            pl.ports = find_ports(pl, project)
        except LayoutError:
            pass                # scene() says what is wrong: the layers and the area may still be changed
    return pl


def process_of(pl: Plan) -> T.Process:
    """The layers of a plan as a process for other cells: with those this cell does not have."""
    have, rows = pl.layout.layers(pl.cell), []
    for y in pl.used():
        whole = next((q.source for q in pl.base.layers if _present(q.source, have) == y.source), y.source)
        rows.append(replace(y, source=whole, note=""))
    rows += [q for q in pl.base.layers if not _present(q.source, have)]
    return T.Process(tuple(rows), {**pl.base.others, **{y.source: y.note for y in pl.layers if not y.use and y.note}}, pl.below, pl.around)


# ------------------------------------------------------------------------------------------------
# what a guide needs: effective index and decay of its field
# ------------------------------------------------------------------------------------------------
def film_index(core: float, low: float, high: float, t: float, wavelength: float, te: bool = True, order: int = 0) -> float:
    """Effective index of a mode of a film of thickness t between two materials, 0 when the film does not lead it."""
    lo, hi, k = max(low, high), core, 2 * math.pi * t / wavelength

    def excess(n: float) -> float:
        q = math.sqrt(core * core - n * n)
        return k * q - order * math.pi - sum(math.atan((1 if te else (core / m) ** 2) * math.sqrt(max(n * n - m * m, 0.0)) / q) for m in (low, high))
    if core <= lo or excess(lo) <= 0:
        return 0.0
    for _ in range(50):
        n = (lo + hi) / 2
        lo, hi = (n, hi) if excess(n) > 0 else (lo, n)
    return lo


def decay(core: float, low: float, high: float, t: float, w: float, wavelength: float, te: bool = True) -> float:
    """The distance in which the field next to a guide of width w and thickness t falls to 1/e (effective index method)."""
    clad = max(low, high)
    film = film_index(core, low, high, t, wavelength, te)
    n = film_index(film, clad, clad, w, wavelength, not te) if film else 0.0
    return wavelength / (2 * math.pi * math.sqrt(max(n * n - clad * clad, 0.02)))


def _decay(pl: Plan, layers, project=None) -> float:
    """The longest decay of the field beside the guides at the ports (without ports: beside guides of usual width)."""
    low, high, z = pl.index(pl.below, project), pl.index(pl.around, project), pl.heights(project)
    n = {y.name: pl.index(y.material, project) for y in pl.used()}
    size = {(p.layer, p.width) for p in pl.ports if p.use} or {(y, 0.35 * pl.wavelength()) for y in layers}
    return max((decay(n[y], low, high, z[y][1] - z[y][0], w, pl.wavelength(), te) for y, w in size
                for te in ((True,) if pl.light == "TE" else (False,))), default=150.0)


def led_modes(pl: Plan, p: Port, slabs=(), project=None) -> list[tuple[float, str]]:
    """The modes that the guide of a port leads at the short end of the band, with their effective indices, the highest first
    (effective index method). Half a model has those of one polarization. Layers that go on beside the guide, SLABS, are its
    cladding there."""
    low, high, z = pl.index(pl.below, project), pl.index(pl.around, project), pl.heights(project)
    n, wl, out = {y.name: pl.index(y.material, project) for y in pl.used()}, min(pl.band()), []
    for light in (pl.light,) if symmetric(pl, project) else MODES[:2]:
        film, *rest = (film_index(n[k], low, high, z[k][1] - z[k][0], wl, light == "TE") for k in (p.layer, *slabs))
        beside = max(low, high, *rest)
        for m in range(MOST_MODES):
            v = film_index(film, beside, beside, p.width, wl, light != "TE", m)
            if v * v - beside * beside <= CUTOFF * (film * film - beside * beside):
                break
            out.append((v, light))
    return sorted(out, reverse=True) or [(max(low, high), MODES[0])]


# ------------------------------------------------------------------------------------------------
# where guides reach the edge of the region
# ------------------------------------------------------------------------------------------------
class Side(NamedTuple):
    """A side of a rectangle. Positions count along it, distances outwards."""
    name: str
    axis: int                   # the axis across it
    out: int
    edge: float                 # its coordinate on that axis

    def strip(self, a: float, b: float, near: float, far: float) -> Polygon:
        """The rectangle from a to b along the side between two distances."""
        u, v = sorted((self.edge + self.out * near, self.edge + self.out * far))
        return box(u, a, v, b) if self.axis == 0 else box(a, u, b, v)

    def covered(self, g, distance: float = 0.0, span: tuple[float, float] | None = None) -> list[tuple[float, float]]:
        """The pieces that g covers of the line at a distance."""
        if g.is_empty:
            return []
        a, b = span or (g.bounds[1 - self.axis] - 1, g.bounds[3 - self.axis] + 1)
        c = self.edge + self.out * distance
        line = shapely.intersection(g, LineString(((c, a), (c, b)) if self.axis == 0 else ((a, c), (b, c))))
        got: list[tuple[float, float]] = []
        for u, v in sorted((q.bounds[1 - self.axis], q.bounds[3 - self.axis]) for q in getattr(line, "geoms", [line]) if q.length > 0):
            if got and u - got[-1][1] < 1:
                u, v = got[-1][0], max(got.pop()[1], v)
            got.append((u, v))
        return got


def sides(region) -> list[Side]:
    """The sides of a region clockwise from the left one, the order in which ports count."""
    x0, y0, x1, y1 = region
    return [Side("-x", 0, -1, x0), Side("+y", 1, 1, y1), Side("+x", 0, 1, x1), Side("-y", 1, -1, y0)]


def _meets(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def _leaves(g, side: Side, a: float, b: float) -> float | None:
    """The angle in degrees to the normal of the side at which a guide leaves between a and b. None: it is not the end of a
    guide but the flank of something (a ring that touches the side, the long edge of a slab)."""
    w = b - a
    inner = [q for q in side.covered(g, -w / 4, (a - w, b + w)) if _meets(q, (a, b))]
    if len(inner) != 1 or not 0.6 * w <= inner[0][1] - inner[0][0] <= 1.6 * w:
        return None
    if shapely.area(shapely.intersection(g, side.strip(a, b, 0, -1.5 * w))) < 0.6 * 1.5 * w * w:
        return None
    return math.degrees(math.atan((sum(inner[0]) - a - b) / 2 / (w / 4)))


def _narrow(g):
    """The parts of a shape that are narrower than the widest guide."""
    r = WIDEST / 2
    wide = g.buffer(-r, join_style="mitre").buffer(r + 1, join_style="mitre")
    return g.difference(wide).buffer(-25, join_style="mitre").buffer(25, join_style="mitre")


def guides(pl: Plan, project=None) -> tuple[dict, object]:
    """The layers that guide light with their shapes, the strongest first, and the part of them that carries it: all of the
    layers with the most index times thickness, and the narrow parts of the others, which elsewhere are the slab beside a rib."""
    z, clad = pl.heights(project), max(pl.index(pl.below, project), pl.index(pl.around, project))
    got = {}
    for y in pl.used():
        n, shapes = pl.index(y.material, project), pl.shapes()[y.name]
        if shapes and n > clad + 0.05:
            got[y.name] = (n * (z[y.name][1] - z[y.name][0]), shapely.MultiPolygon(shapes))
    if not got:
        raise LayoutError("no layer that is used guides light here: none has shapes of a material with a higher index than the cladding")
    size = mesh_sizes(pl, project)
    n = sum(TETS * g.area * (z[k][1] - z[k][0]) / size[k] ** 3 for k, (_, g) in got.items())
    if n > MOST:
        raise LayoutError(f"the guides alone would have {n / 1e6:.0f} million tetrahedra. Choose a smaller area or another cell")
    got = dict(sorted(got.items(), key=lambda q: -q[1][0]))
    most = next(iter(got.values()))[0]
    return ({k: g for k, (_, g) in got.items()}, shapely.union_all([g if v >= 0.8 * most else _narrow(g) for v, g in got.values()]))


def _teeth(pieces: list[Port], wavelength: float) -> list[Port]:
    """The pieces at one side that are teeth of a grating: five or more with gaps of less than a third of the wavelength."""
    rows: list[list[Port]] = []
    for p in sorted(pieces, key=lambda p: p.at):
        if rows and p.ends[0] - rows[-1][-1].ends[1] < wavelength / 3:
            rows[-1].append(p)
        else:
            rows.append([p])
    return [p for r in rows if len(r) >= 5 for p in r]


def find_ports(pl: Plan, project=None) -> list[Port]:
    """The places where guides leave the region. They keep the numbers of their labels (opt1, opt2), the others count clockwise
    from the lower left."""
    layers, light = guides(pl, project)
    out: list[Port] = []
    pins = [q for q in pl.layout.labels(pl.cell) if re.fullmatch(r"[A-Za-z_]{0,12}\d{0,2}", q[0].strip())]
    for side in sides(light.bounds):
        here: list[Port] = []
        for name, g in layers.items():
            for a, b in side.covered(g, -INSET):
                if not NARROWEST * pl.wavelength() <= b - a <= WIDEST:
                    continue
                if any(_meets(p.ends, (a - 2, b + 2)) for p in here):
                    continue            # the slab of a rib, or a second layer on the same guide
                label = next((t.strip() for t, *q in pins if abs(q[side.axis] - side.edge) <= 150 and a <= q[1 - side.axis] <= b), "")
                angle = _leaves(g, side, a, b)
                if label or angle is not None:
                    here.append(Port(side.name, (a + b) / 2, b - a, name, label, angle=angle or 0.0))
        teeth = _teeth(here, pl.wavelength())
        out += [p for p in here if p.label or p not in teeth]
    order = [s.name for s in sides(light.bounds)]
    out.sort(key=lambda p: (order.index(p.side), p.at if p.side in ("-x", "+y") else -p.at))
    free = set(range(1, len(out) + 1))
    for p in out:
        k = int(re.search(r"\d*$", p.label).group() or 0)
        if k in free:
            p.number = k
            free.remove(k)
    for p, k in zip([p for p in out if not p.number], sorted(free)):
        p.number = k
    return sorted(out, key=lambda p: p.number)


# ------------------------------------------------------------------------------------------------
# the model seen from above
# ------------------------------------------------------------------------------------------------
@dataclass
class Wall:
    """A flat end of the cladding: across a guide, or a side of the box."""
    side: Side
    edge: float                 # the wall is at the variable's distance outwards of here
    at: float
    span: tuple[float, float]
    variable: str               # lead or side


@dataclass
class Scene:
    """What a plan becomes, seen from above: for the preview and for the design."""
    region: tuple[float, float, float, float]
    shapes: dict[str, list[Polygon]]    # with the leads
    marks: list[tuple[float, float]]    # corners where the leads begin
    cladding: Polygon
    along: bool                         # the cladding goes along with the guides instead of being a box
    ports: list[tuple[Port, Wall, tuple[float, float]]]     # with the wall of each and the span of its face
    modes: dict[int, tuple[int, tuple[int, ...]]]   # of the port with this number: how many, and which of them are the light that was asked for
    guessed: bool                       # which ones these are may be wrong
    walls: list[Wall]
    side: float
    height: float                       # of the cladding above and below the guides


def _nice(v: float, lo: float, hi: float, step: float = 100) -> float:
    return min(max(math.ceil(v / step) * step, lo), hi)


def _led(g, side: Side, a: float, b: float, d: float):
    """g with its end from a to b going on by d, and the corners where that begins."""
    flat = next((q for q in side.covered(g) if _meets(q, (a, b))), (0.0, 0.0))
    start = 0
    if abs((flat[1] - flat[0]) / (b - a) - 1) < 0.02:
        a, b = flat
    else:                       # an uneven end is cut off straight
        a, b, start = round(a), round(b), -INSET
        g = shapely.difference(g, side.strip(a - INSET, b + INSET, start, INSET), grid_size=1)
    c = side.edge + side.out * start
    return shapely.union(g, side.strip(a, b, start, d), grid_size=1), [(c, v) if side.axis == 0 else (v, c) for v in (a, b)]


def _along(light, side: float, cuts: list[Polygon]) -> Polygon | None:
    """The cladding that goes along with the guides at a distance and ends where it is cut, None when it is not one piece."""
    g = polygons_of(shapely.difference(light.buffer(side, quad_segs=4), shapely.union_all(cuts)))
    g = [Polygon(q.exterior, [h for h in q.interiors if Polygon(h).area > side * side]) for q in g]
    g = polygons_of(shapely.set_precision(shapely.union_all(g).simplify(0.05 * side), 1))
    return g[0] if len(g) == 1 and light.difference(shapely.union_all([g[0], *cuts])).area < 1 else None


def scene(pl: Plan, project=None) -> Scene:
    layers, light = guides(pl, project)
    region, ports = light.bounds, [p for p in pl.ports if p.use]
    ev, usual = Evaluator(dict(project.variables) if project else {}, "um"), _decay(pl, layers, project)
    gap = round(ev.length(pl.side) * 1e9) if pl.side else _nice(7 * usual, 600, 4000)
    height = round(ev.length(pl.height) * 1e9) if pl.height else _nice(5.5 * usual, 500, 3000)
    lead = round(ev.length(pl.lead) * 1e9)

    # a wall with ports is a lead away from the ends of the guides, and further when other guides come closer to it than GAP
    walls: dict[str, Wall] = {}
    for s in sides(region):
        mine = [p.ends for p in ports if p.side == s.name]
        edge, d = s.edge, gap
        if mine:
            rest = shapely.difference(light, shapely.union_all([s.strip(a - gap, b + gap, -1e8, 1e8) for a, b in mine]))
            near = gap if rest.is_empty else abs(s.edge - rest.bounds[s.axis + (2 if s.out > 0 else 0)])
            edge, d = s.edge + s.out * max(0, math.ceil(gap - near - lead)), lead
        walls[s.name] = Wall(s, edge, edge + s.out * d, (0.0, 0.0), "lead" if mine else "side")
    corners = [walls[k].at for k in ("-x", "-y", "+x", "+y")]
    for w in walls.values():
        w.span = (corners[1 - w.side.axis], corners[3 - w.side.axis])
    cladding, along = box(*corners), False

    # the ends of guides with a port go on to the wall, and so does what the window cuts
    shapes, marks, torn = {}, [], False
    for y in pl.used():
        g = shapely.MultiPolygon(pl.shapes()[y.name])
        whole = pl.window and shapely.union_all(pl.layout.shapes(pl.cell, y.source, tuple(np.add(pl.window, (-20, -20, 20, 20)))))
        for w in walls.values():
            s = w.side
            for a, b in s.covered(g, -INSET):
                port = any(p.side == s.name and _meets(p.ends, (a, b)) for p in ports)
                if port or (whole and shapely.area(shapely.intersection(whole, s.strip(a, b, 0, 10))) > 5 * (b - a)):
                    torn |= not port
                    g, c = _led(g, s, a, b, abs(w.at - s.edge))
                    marks += c
        shapes[y.name] = g

    if ports and not torn:
        away = [(walls[p.side].side, p, abs(walls[p.side].at - walls[p.side].side.edge)) for p in ports]
        tight = _along(shapely.union_all([light, *(s.strip(*p.ends, -INSET, d) for s, p, d in away)]), gap,
                       [s.strip(p.ends[0] - gap - 1, p.ends[1] + gap + 1, d, d + 2 * gap) for s, p, d in away])
        if tight is not None and tight.area < ALONG * cladding.area:
            cladding, along = tight, True
    ends = []
    for p in ports:
        w = walls[p.side]
        if along:
            w = replace(w, span=next(q for q in w.side.covered(cladding, abs(w.at - w.side.edge)) if q[0] < p.at < q[1]))
        near = [q for q in ports if q.side == p.side]
        lo = max([w.span[0], p.ends[0] - gap] + [(p.ends[0] + q.ends[1]) / 2 for q in near if q.at < p.at])
        hi = min([w.span[1], p.ends[1] + gap] + [(p.ends[1] + q.ends[0]) / 2 for q in near if q.at > p.at])
        ends.append((p, w, (round(lo), round(hi))))
    modes, guessed, both = {}, False, not symmetric(pl, project)
    for p in ports:
        s, (a, b) = walls[p.side].side, p.ends
        slabs = [k for k, g in layers.items() if k != p.layer and (s.covered(g, -INSET, (a - 300, a - 50)) or s.covered(g, -INSET, (b + 50, b + 300)))]
        led = led_modes(pl, p, slabs, project)
        found = (next((i for i, (_, light) in enumerate(led, 1) if light == q), 0) for q in (MODES[:2] if pl.light == MODES[2] else (pl.light,)))
        own = tuple(i for i in found if i) or (1,)
        unsure = both and (own != (1,) or any(led[0][0] - v < 0.1 for v, light in led if light != led[0][1]))
        # the port absorbs all other light; the TM mode of a rib comes after modes of the slab
        many = MOST_MODES if slabs and pl.light != MODES[0] else min(len(led), MOST_MODES) if unsure else 1
        modes[p.number] = max(*own, pl.modes or many), own
        guessed |= unsure
    return Scene(region, {k: polygons_of(shapely.intersection(g, cladding, grid_size=1)) for k, g in shapes.items()}, marks, cladding, along,
                 ends, modes, guessed, [w for _, w, _ in ends] if along else list(walls.values()), gap, height)


# ------------------------------------------------------------------------------------------------
# the design
# ------------------------------------------------------------------------------------------------
@dataclass
class Report:
    lines: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    not_loaded: list[str] = field(default_factory=list)

    def text(self) -> str:
        out = ["GDS import", "", *self.lines]
        for title, items in (("Not loaded (not simulated):", self.not_loaded), ("Check:", self.warnings)):
            out += ["", title, *(f"  - {x}" for x in items)] if items else []
        return "\n".join(out)


def symmetric(pl: Plan, project=None) -> bool:
    """The model is the same above and below the middle of the guides, so half of it is enough for light of one polarization."""
    return len(set(pl.heights(project).values())) == 1 and pl.below == pl.around and pl.light != MODES[2]


def mesh_sizes(pl: Plan, project=None) -> dict[str, float]:
    """The longest edges of the mesh in the layers, and under "" in the cladding."""
    k = PER_WAVELENGTH * (1.5 if pl.fine else 1)
    of = {y.name: y.material for y in pl.used()} | {"": pl.around}
    return {name: max(round(pl.wavelength() / k / pl.index(m, project), -1), 10) for name, m in of.items() if pl.index(m, project)}


def tetrahedra(pl: Plan, sc: Scene, project=None) -> int:
    """About how many tetrahedra the first mesh has, within 20 % for the 18 models it was compared with."""
    return int(float(f"{sum(_tetrahedra(pl, sc, project)):.2g}"))


def _tetrahedra(pl: Plan, sc: Scene, project) -> tuple[float, float]:
    """Those in the guides and around them, where the edges grow, and those of the usual size in the rest of the cladding."""
    z, size, outer = pl.heights(project), mesh_sizes(pl, project), mesh_sizes(pl, project)[""]
    rest, n, half = sc.cladding.area * _thick(z, sc), 0.0, 2 if symmetric(pl, project) else 1
    for k, g in sc.shapes.items():
        if k in size:
            area, t, h = sum(q.area for q in g), z[k][1] - z[k][0], min(size[k], outer)
            rest, n = rest - area * t, n + area * t / h ** 3
            n += (2 * area + t * sum(q.length for q in g)) * ((h ** -2 - outer ** -2) / 2 - (outer - h) / outer ** 3) / GROWTH
    return TETS * n / half, TETS * rest / outer ** 3 / half


def _thick(z: dict[str, tuple[float, float]], sc: Scene) -> float:
    return max(b for _, b in z.values()) - min(a for a, _ in z.values()) + 2 * sc.height


def memory(pl: Plan, sc: Scene, tets: int, project=None) -> tuple[float, float, float]:
    """Gigabytes that a model with TETS tetrahedra at the start needs for its first pass and a sweep, those it needs when it is
    refined, and those of this computer (0: unknown). Measured on 18 models: for each tetrahedron the factorization of a thick model
    needs more than that of a flat one, above all in the cladding."""
    try:
        import psutil
        have = psutil.virtual_memory().total / 2 ** 30
    except Exception:  # noqa: BLE001
        have = 0.0
    edges = _thick(pl.heights(project), sc) / mesh_sizes(pl, project)[""] / (2 if symmetric(pl, project) else 1)
    fine, rest = _tetrahedra(pl, sc, project)
    share = rest / (fine + rest)
    factor = 52 + 6 * (1 - share) * edges + 3.3 * share * edges ** 1.5      # kB for each of them
    fields = 2.7 * sum(m for m, _ in sc.modes.values())         # of each mode at the 25 wavelengths a sweep solves
    first, refined = (0.46 + n * tets / 2 ** 20 * (1.15 * factor + fields) for n in (1, 1.3))
    return first, refined, have


def _um(v: float) -> str:
    """Nanometres as a number in the unit of the design."""
    return f"{v / 1e3:.6f}".rstrip("0").rstrip(".") if abs(v) >= 1e-3 else "0"


def _counted(n: int, what: str) -> str:
    return f"{n} {what}" + ("" if n == 1 else "s")


def build(project, des, pl: Plan) -> Report:
    """Make the model of a plan in an empty design."""
    rep, sc, z = Report(), scene(pl, project), pl.heights(project)
    layers = [y for y in pl.used() if sc.shapes[y.name]]
    half, sizes, wl = symmetric(pl, project), mesh_sizes(pl, project), pl.wavelength()
    x0, y0, x1, y1 = sc.region
    near = 2 * x0 - x1 <= 0 <= 2 * x1 - x0 and 2 * y0 - y1 <= 0 <= 2 * y1 - y0
    origin = (0.0, 0.0) if near else (x0, y0)       # far out on a chip few digits would be left for the details
    des.units = "um"
    des.variables.update({k: v for k, v in variables(pl).items() if k[:-2] in [y.name for y in layers]})
    des.variables.update({"lead": pl.lead} if sc.ports else {})
    des.variables.update({"above": f"{_um(sc.height)}um", **({} if half else {"below": f"{_um(sc.height)}um"})})
    des.variables.update({} if sc.along else {"side": f"{_um(sc.side)}um"})

    def at(x: float, y: float) -> list[str]:
        """A point of the layout. On a wall of the cladding it moves with the variable of the wall."""
        out = []
        for axis, v, u in ((0, x, y), (1, y, x)):
            w = next((w for w in sc.walls if w.side.axis == axis and abs(v - w.at) < 0.5 and w.span[0] - 1 <= u <= w.span[1] + 1), None)
            out.append(f"{_um(w.edge - origin[axis])}um{'+' if w.side.out > 0 else '-'}{w.variable}" if w else _um(v - origin[axis]))
        return out

    def body(name: str, shape, material: str, bottom: str, thickness: str) -> str:
        pts, kinds = shape.outer.path()
        holes = [h.path() for h in shape.holes]
        o = des.add_object("CreatePolyline", name=des.unique_name(name), material=material, Closed="True", Covered="True",
                           Points=";".join(",".join((*at(*q), bottom)) for q in pts), SegmentTypes=kinds,
                           Holes="|".join(";".join(",".join((*at(*q), bottom)) for q in h) for h, _ in holes),
                           HoleSegmentTypes="|".join(t for _, t in holes) if any(t for _, t in holes) else "")
        o.history.append(Command.new("ThickenSheet", Thickness=thickness))
        o.color, o.transparency = COLORS.get(material, default_color(material)), 0.85 if material in (pl.below, pl.around) else 0.0
        return o.name

    # the bodies
    low, top = min(layers, key=lambda y: z[y.name][0]).name, max(layers, key=lambda y: z[y.name][1]).name
    middle = f"{low}_z+{low}_t/2"
    floor = middle if half else f"{low}_z-below"
    height = f"{low}_t/2+above" if half else f"{low}_t+below+above" if low == top else f"{top}_z+{top}_t-{low}_z+below+above"
    flat = [(y, q) for y in layers for q in sc.shapes[y.name]]
    *drawn, hull = curves.outlines([q for _, q in flat] + [sc.cladding], marks=sc.marks)
    _plain(hull.outer, sc.walls)
    if pl.below == pl.around:
        claddings = [body("Cladding", hull, pl.around, floor, height)]
    else:
        claddings = [body("Cladding_Below", hull, pl.below, floor, "below"), body("Cladding", hull, pl.around, f"{low}_z", height.replace("+below", ""))]
    bodies: dict[str, list[str]] = {}
    for y in layers:
        got = [d for d, (k, _) in zip(drawn, flat) if k is y]
        bottom, thickness = (f"{y.name}_z+{y.name}_t/2", f"{y.name}_t/2") if half else (f"{y.name}_z", f"{y.name}_t")
        bodies[y.name] = [body(y.name + (str(i) if len(got) > 1 else ""), d, y.material, bottom, thickness) for i, d in enumerate(got, 1)]
        arcs = sum(d.n_arcs for d in got)
        rep.lines.append(f"{y.name}: {_counted(len(got), 'shape')} of layer {y.source}, {y.material}, {_um(z[y.name][1] - z[y.name][0])} um thick"
                         + (f", with {_counted(arcs, 'arc')}" if arcs else "") + ".")

    # ports
    names = {}
    for p, w, (a, b) in sc.ports:
        k = 1 - w.side.axis
        start, end = (at(w.at, q) if k else at(q, w.at) for q in (a, b))
        u, v = (q if q[-1].isalpha() else f"{q}um" for q in (start[k], end[k]))         # a plain number next to a length would be metres
        size = _um(b - a) if (u, v) == (f"{start[k]}um", f"{end[k]}um") else f"{v}-({u})"
        sheet = des.add_object("CreateRectangle", name=f"PortFace{p.number}", Position=",".join((*start, floor)), Axis="YX"[k],
                               **{"XY"[k] + "Size": size, "ZSize": height})
        sheet.transparency = 0.8
        names[p.number] = p.label if p.label.isidentifier() and p.label not in names.values() else f"P{p.number}"
        q = schema.defaults(schema.EXCITATIONS["Wave Port"])
        gone = _um(abs(w.edge - w.side.edge))
        q.update(PortNumber=str(p.number), NumberOfModes=str(sc.modes[p.number][0]), Deembed="True", DeembedDistance="lead" + (f"+{gone}um" if gone != "0" else ""))
        des.excitations.append(Assignment(names[p.number], "Wave Port", q, objects=[sheet.name]))

    # mesh, open sides, symmetry
    for name, objects in [*((y.name, bodies[y.name]) for y in layers), ("", claddings)]:
        if name in sizes:
            q = schema.defaults(schema.MESH_OPS["Length Based Inside Selection"])
            q.update(MaxLength=f"{sizes[name]:g}nm")
            des.mesh_ops.append(Assignment(f"{name or 'Cladding'}_Mesh", "Length Based Inside Selection", q, objects=objects))
    faces = _walls(hull, sc)
    last = 1 + sum(len(r.points) for r in (hull.outer, *hull.holes))
    open_ = [FaceRef(c, i) for c in claddings for i in faces] + [FaceRef(claddings[-1], last)] + ([] if half else [FaceRef(claddings[0], 0)])
    des.boundaries.append(Assignment("Open", "Radiation", schema.defaults(schema.BOUNDARIES["Radiation"]), faces=open_))
    if half:
        q = schema.defaults(schema.BOUNDARIES["Symmetry"])
        q.update(Type="Perfect E" if pl.light == "TM" else "Perfect H")
        des.boundaries.append(Assignment("Middle", "Symmetry", q, faces=[FaceRef(claddings[0], 0)]))

    _solve(des, pl, _rows(names, sc.modes), f"{wl:g}nm", middle if low == top else f"{_strongest(pl, project)}_z+{_strongest(pl, project)}_t/2")
    _tell(rep, pl, sc, names, half, tetrahedra(pl, sc, project), origin, project)
    return rep


def design_name(cell: str, taken=()) -> str:
    """A name for the design of a cell that is not taken. Generated names of cells lose their tail of settings."""
    base = re.sub(r"\W+", "_", re.split(r"_gdsfactoryp|\$", cell)[0]).strip("_")[:40] or "Chip"
    return next(n for n in (base, *(f"{base}_{i}" for i in range(2, 10 ** 6))) if n not in taken)


def insert(project, pl: Plan, current: Design | None = None, name: str = "") -> tuple[Design, Report]:
    """Make the design of a plan in a project. It takes the place of the current design when that is empty."""
    empty = current is not None and current.kind == Design.kind and not any(
        (current.objects, current.variables, current.boundaries, current.excitations, current.setups, current.stackup, current.notes))
    others = [d for d in project.designs if not (empty and d is current)]
    des = Design(name=name or design_name(pl.cell, {d.name for d in others}))
    if des.name in {d.name for d in others}:
        raise LayoutError(f"there is a design {des.name} already")
    rep = build(project, des, pl)
    project.designs[:] = [des if d is current else d for d in project.designs] if empty else [*others, des]
    return des, rep


def _plain(loop, walls: list[Wall]) -> None:
    """Take the corners out of the outline of the cladding that lie inside one of its walls: the guides end there."""
    keep = [not any(abs(q[w.side.axis] - w.at) < 0.5 and w.span[0] + 1 < q[1 - w.side.axis] < w.span[1] - 1 for w in walls) for q in loop.points]
    loop.points[:], loop.arcs[:] = [q for q, k in zip(loop.points, keep) if k], [q for q, k in zip(loop.arcs, keep) if k]


def _walls(hull, sc: Scene) -> list[int]:
    """The side faces of the cladding that are open: all but those a port covers from end to end. A thickened sheet counts its
    bottom as face 0, then a face for each edge of its outline and of its holes, then its top."""
    full = [w for w in sc.walls if sum(b - a for _, v, (a, b) in sc.ports if v.side.name == w.side.name and v.span == w.span) >= w.span[1] - w.span[0] - 2]
    out, i = [], 0
    for r in (hull.outer, *hull.holes):
        for a, b in zip(r.points, r.points[1:] + r.points[:1]):
            i += 1
            if not any(abs(a[w.side.axis] - w.at) < 0.5 and abs(b[w.side.axis] - w.at) < 0.5
                       and w.span[0] - 1 <= (a[1 - w.side.axis] + b[1 - w.side.axis]) / 2 <= w.span[1] + 1 for w in full):
                out.append(i)
    return out


def _strongest(pl: Plan, project=None) -> str:
    return next(iter(guides(pl, project)[0]))


def _rows(names: dict[int, str], modes: dict[int, tuple[int, tuple[int, ...]]]) -> tuple[list[list[str]], str]:
    """What S calls the light that was asked for at each port, for each polarization, and the excitation of a field plot that sends
    it into the first port. Ports with one mode count by their place; when one has several, all go by their names."""
    ks = sorted(names)
    if all(modes[k][0] == 1 for k in ks):
        return [[str(i) for i, _ in enumerate(ks, 1)]], str(ks[0]) if ks else ""
    return ([[names[k] if modes[k][0] == 1 else f"{names[k]}_M{m}" for k, m in zip(ks, own)] for own in zip(*(modes[k][1] for k in ks))],
            str(modes[ks[0]][1][0]))


def _solve(des, pl: Plan, rows: tuple[list[list[str]], str], wavelength: str, middle: str) -> None:
    """The setup with a sweep over the band, the reports and the picture of the light."""
    st = Setup("Setup1")
    st.props.update(Frequency=wavelength, MaximumPasses="2", MaximumDeltaS="0.02")
    sw = Sweep("Sweep")
    sw.props.update(SweepType="Interpolating", Distribution="Linear Step", Start=pl.start, Stop=pl.stop, Step="1nm")
    st.sweeps.append(sw)
    des.setups.append(st)
    lights, source = rows
    if not source:
        return
    traces = {"Transmission": [f"dB(S({k},{first}))" for first, *others in lights for k in others],
              "Reflection": [f"dB(S({first},{first}))" for first, *_ in lights],
              "Loss": ["-10*log10(" + "+".join(f"mag(S({k},{first}))^2" for k in others) + ")" for first, *others in lights if others]}
    des.reports += [Plot(name=k, kind="Rectangular", solution="Setup1 : Sweep", traces=v) for k, v in traces.items() if v]
    fp = FieldPlot("Mag_E_Chip", "Mag_E", "Setup1 : LastAdaptive", plane=f"XY@{middle}")
    fp.props.update(port=source, freq="0", phase="0")
    des.field_plots.append(fp)


def _tell(rep: Report, pl: Plan, sc: Scene, names, half: bool, tets: int, origin, project=None) -> None:
    """What was made, what is left out and what to look at."""
    x0, y0, x1, y1 = sc.region
    rep.lines.insert(0, f"Cell {pl.cell} of {pl.layout.path.name}, {_um(round(x1 - x0))} x {_um(round(y1 - y0))} um"
                     + (" from the selected area" if pl.window else "") + ".")
    if origin != (0.0, 0.0):
        rep.lines.append(f"The origin of the design is the point ({_um(origin[0])}, {_um(origin[1])}) um of the layout.")
    where = {"-x": "left", "+x": "right", "-y": "bottom", "+y": "top"}
    for p, w, _ in sc.ports:
        rep.lines.append(f"Port {p.number}{f' ({p.label})' if p.label not in ('', str(p.number)) else ''}: {where[p.side]}, at {'yx'[w.side.axis]} = "
                         f"{_um(round(p.at - origin[1 - w.side.axis]))} um, guide {_um(round(p.width))} um wide, {_counted(sc.modes[p.number][0], 'mode')}.")
    rep.lines.append(("The cladding goes along with the guides" if sc.along else "The cladding is a box around the guides")
                     + f", {_um(sc.side)} um beside and {_um(sc.height)} um above and below them"
                     + (f". Only the upper half is solved, which {pl.light} light allows." if half else "."))
    first, refined, have = memory(pl, sc, tets, project)
    rep.lines.append(f"Mesh: about {tets:,} tetrahedra and {math.ceil(first)} GB of memory in the first pass, {math.ceil(refined)} GB in the second.")
    for y in pl.layers:
        if not y.use:
            rep.not_loaded.append(f"layer {y.source}" + (f" ({y.note})" if y.note else ""))
    if have and first > 0.9 * have:
        rep.warnings.append(f"The model needs about {first:.0f} GB of memory and this computer has {have:.0f} GB. Choose a smaller area, or solve it "
                            "on a larger computer or a cloud server.")
    elif have and refined > 0.9 * have:
        rep.warnings.append(f"The second pass needs about {refined:.0f} GB of memory and this computer has {have:.0f} GB: the solver stops after the first "
                            "one when that is too much.")
    if not sc.ports:
        rep.warnings.append("No guide crosses the edge at a right angle, so there is no port. Select an area whose edge cuts the guides where they "
                            "are straight.")
    for p, w, (a, b) in sc.ports:
        if abs(p.angle) > 3:
            rep.warnings.append(f"The guide at port {p.number} meets the edge at an angle of {abs(p.angle):.0f} degrees to the normal. It should cross it at a "
                                "right angle: move the edge of the area.")
        close = [q.number for q, v, (c, d) in sc.ports if q is not p and v.side.name == w.side.name and q.number > p.number
                 and max(q.ends[0] - p.ends[1], p.ends[0] - q.ends[1]) < 0.5 * sc.side]
        if close:
            rep.warnings.append(f"The guides at the ports {p.number} and {close[0]} are so close that they share their light at the edge. Let the area end "
                                "where they are further apart.")
    if sc.guessed:
        light, where = (MODES[0], "in the plane of the chip") if pl.light == MODES[0] else (MODES[1], "along z")
        rep.warnings.append(f"Light of both polarizations is solved, and the {light} mode is taken to be number "
                            f"{' or '.join(sorted({str(own[-1]) for _, own in sc.modes.values()}))} of the modes of a port. To check it, analyze the setup with Solve "
                            f"Ports Only, which is quick: in Port Field Display it is the first mode with most of E {where}. If it has another number, change "
                            "it in the reports; if it is missing, give the ports more modes.")
    if any(q.interiors for k in _rings(pl, sc, project) for q in k) and not pl.fine:
        rep.warnings.append("A closed ring: for the exact wavelengths of its resonances choose the fine mesh.")


def _rings(pl: Plan, sc: Scene, project=None) -> list[list[Polygon]]:
    return [sc.shapes[k] for k in guides(pl, project)[0]]
