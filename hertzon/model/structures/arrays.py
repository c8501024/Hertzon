"""Patch arrays of the design wizard (N x M patches, N and M powers of two, one pitch in both planes).

Every patch is fed from its side by a short microstrip line, yf above its lower radiating edge (the TM010 mode has
the same field there on both sides, so a patch fed from the right and its mirror image fed from the left radiate
in phase). The patches of a column pair face each other: the left one is fed from its right side, the right one
from its left side (the mirror image), and the line ends meet in the gap between them.

The wizard makes:
- the element: one patch on its cell (pitch x pitch), the line to a lumped port on the edge of the cell; the design
  that is optimized (Lp and yf),
- the elements: the N x M patches with one lumped port each at the end of its line (E1, E2, ... row by row), for
  the coupling and, with Edit Sources > From Circuit, the far field of the array with a feed (tutorial 17),
- the corporate feeds of a row (1:M) and of the columns (1:N), circuit and 3D design each, uniform or tapered, and
  the circuit that puts them in front of the EM block of the elements,
- the whole array as a circuit (uniform feed): an H-tree of microstrip tees in the gaps between the patches, a
  quarter-wave transformer in the stem of every tee, and the element as a 3D design block at every leaf (mirrored
  where the patch is fed from its left side). Create 3D Layout makes one 3D model of patches and feed from it.

The element can also be any 3D design of the project with one port on its edge (an inset-fed patch of the Design
Wizard, a circular patch, an own design): the elements and the whole array are then made of copies of it, on the
array's board (its own substrate and ground are left out). Or there is no element at all: the wizard makes the
feed network alone, with a port at the feed point of every element (the whole-array circuit with power ports in
place of the element blocks, and its 3D layout); any element goes on it afterwards (an EM block in place of each
port, or drawn in 3D). Elements fed along y (from below or above) all point the same way: the tree then fits only
a single row (a pair of rows fed from facing edges would radiate in opposite phase); mirrored column pairs radiate
in phase only when the element's current runs along y (a side-fed patch), not when it is fed along its resonant
length.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .. import circuit as CK
from .. import schema
from ..design import (
    Design,
    InfiniteSphere,
    Optimization,
    Project,
    Report,
    Setup,
    Sweep,
    circuit_setup,
)
from ..microstrip import C0
from .antennas import _assign, _Patch, _setup
from .base import (
    AVAILABLE,
    Field,
    Result,
    Substrate,
    Synthesis,
    Variable,
    apply_ranges,
    goal,
    new_circuit,
    substrate_part,
    unique,
)
from .circuits import Schematic
from .feeds import OUTPUTS, TAPERS, CorporateFeed

SIZES = ("1", "2", "4", "8", "16")
ELEMENTS = ("Side-fed patch", "3D design of the project", "None: the feed network only")
OWN, DESIGN, NONE = range(3)
ARRANGE = ("Automatic", "Same orientation", "Mirrored column pairs")
FEED_DIRS = ("From below (-y)", "From above (+y)", "From the right (+x)", "From the left (-x)")
DIR_VEC = ((0, -1), (0, 1), (1, 0), (-1, 0))     # the direction the line leaves the feed point in
SCALE = 100                         # schematic units per mm of the whole-array circuit


def _schematic_dir(a, b) -> tuple[int, int]:
    """Physical axis direction from schematic point a towards b (the schematic's y points down)."""
    dx, dy = b[0] - a[0], a[1] - b[1]
    if abs(dx) >= abs(dy):
        return (1 if dx >= 0 else -1), 0
    return 0, (1 if dy > 0 else -1)


def _orient(ctype: str, want: dict[int, tuple[int, int]], props: dict | None = None) -> tuple[int, bool]:
    """Rotation and mirror of a part so that its pins lie in the given physical directions from its centre."""
    for mirror in (False, True):
        for rot in (0, 90, 180, 270):
            c = CK.Component("x", ctype, 0, 0, rot, dict(props or {}), mirror)
            pts = CK.pins(c)
            if all(_schematic_dir((0, 0), pts[k]) == d for k, d in want.items()):
                return rot, mirror
    raise ValueError(f"no orientation of {ctype} for {want}")


@dataclass
class _Node:
    """A leaf (the port of an element) or a tee of the whole-array tree, in mm (y up)."""
    x: float
    y: float
    kind: str                                   # "leaf" or "tee"
    out: tuple[int, int] = (0, 0)               # direction the line to the parent leaves in
    arm_axis: tuple[int, int] = (1, 0)          # tee: axis of its two arms
    children: list = field(default_factory=list)
    mirror: bool = False                        # leaf: the element fed from its left side
    index: int = 0                              # leaf: element number (1 based, row by row)


@dataclass
class _Elem:
    """The element as the tree sees it (mm, relative to the centre of its cell, not mirrored): where the line
    attaches and the direction it leaves in, the copper the lines must keep clear of, and its 3D design."""
    port: tuple[float, float]
    out: tuple[int, int]
    copper: list = field(default_factory=list)  # shapely polygons
    design: str = ""                            # empty: no element (the feed network only)
    solution: str = ""
    size: tuple[float, float] = (0.0, 0.0)      # extent of the design (x, y)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def leaf(self, mirror: bool) -> tuple[tuple[float, float], tuple[int, int]]:
        (px, py), (ox, oy) = self.port, self.out
        return ((-px, py), (-ox, oy)) if mirror else ((px, py), (ox, oy))

    def shapes(self, x: float, y: float, mirror: bool) -> list:
        from shapely import affinity
        out = []
        for g in self.copper:
            if mirror:
                g = affinity.scale(g, -1, 1, origin=(0, 0))
            out.append(affinity.translate(g, x, y))
        return out


def _solution(d: Design) -> str:
    """The solution of a design that a block uses: its first sweep, else its adaptive solution."""
    if not d.setups:
        return "Setup1 : Sweep"
    st = d.setups[0]
    return f"{st.name} : {st.sweeps[0].name}" if st.sweeps else f"{st.name} : LastAdaptive"


def _share_variables(d: Design, element: Design, count: int) -> None:
    """The copies E1 ... E<count> of the element share one set of its variables (El_<name>), so that a tuned value
    is set once."""
    from .. import circuit_embed as CE
    names = {}
    for v in element.variables:
        for k in range(1, count + 1):
            names[CK.var_name(f"E{k}_{v}")] = CK.var_name(f"El_{v}")
    rv = CE._renamer(names)
    old = dict(d.variables)
    d.variables.clear()
    for k, v in old.items():
        if k in names:
            d.variables.setdefault(names[k], rv(v))
        else:
            d.variables[k] = rv(v)
    for o in d.objects:
        for cmd in o.history:
            cmd.props = {k: rv(v) for k, v in cmd.props.items()}
    for cs in d.coord_systems:
        cs.props = {k: rv(v) for k, v in cs.props.items()}
    for a in d.boundaries + d.excitations + d.mesh_ops:
        a.props = {k: rv(v) for k, v in a.props.items()}


def element_of(project: Project | None, name: str, sub: Substrate) -> _Elem:
    """The element of an array from a 3D design of the project: its one port (a vertical sheet on its edge), its
    copper seen from above and its extent; the centre of its cell is the centre of its extent."""
    from shapely.geometry import Polygon

    from .. import circuit_embed as CE
    if not name:
        return _Elem((0, 0), (1, 0), problems=["Choose the 3D design of the element"])
    if project is None:
        return _Elem((0, 0), (1, 0), problems=["The element must be a 3D design of the project"])
    try:
        d = project.design(name)
    except KeyError:
        return _Elem((0, 0), (1, 0), problems=[f"There is no design '{name}' in the project"])
    if getattr(d, "kind", "3d") != "3d":
        return _Elem((0, 0), (1, 0), problems=[f"'{name}' is not a 3D design"])
    if len(d.ports()) != 1:
        return _Elem((0, 0), (1, 0), problems=[f"The element '{name}' has {len(d.ports())} ports; it needs one: "
                                                "the port its feed line attaches to"])
    comp = CK.Component("E1", "EM", 0, 0, 0, {"Design": name, "Ports": "1"})
    try:
        g = CE.geometry(project, comp)
    except CE.EmbedError as e:
        return _Elem((0, 0), (1, 0), problems=[str(e).split(": ", 1)[-1]])
    x0, y0, x1, y1 = (v * 1e3 for v in g.bbox)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    pg = g.ports[0]
    copper = []
    for outline, holes in g.copper:
        poly = Polygon([(x * 1e3 - cx, y * 1e3 - cy) for x, y in outline],
                       [[(x * 1e3 - cx, y * 1e3 - cy) for x, y in h] for h in holes])
        copper.append(poly.buffer(0))
    el = _Elem((pg.centre[0] * 1e3 - cx, pg.centre[1] * 1e3 - cy), pg.out, copper, name, _solution(d),
               (x1 - x0, y1 - y0))
    hp = (pg.zmax - pg.zmin) * 1e3
    if pg.kind == "Lumped Port" and abs(hp - sub.h) > 0.01 * sub.h:
        el.warnings.append(f"The port of '{name}' is {hp:.4g} mm high, the array's substrate {sub.h:g} mm: build "
                           "the element on the same board")
    mats = {o.material for o in d.objects if o.name in g.board and getattr(o, "material", "")}
    if mats and sub.material not in mats:
        el.warnings.append(f"The substrate of '{name}' is {', '.join(sorted(mats))}, the array's {sub.material}: "
                           "the elements sit on the array's board")
    return el


def feed_point(spec: dict) -> _Elem:
    """No element: the feed point and the direction of the line from the specification, the element's extent as
    the area the lines keep clear of (none when it is zero)."""
    from shapely.geometry import box
    w, ln = spec["ew"], spec["el"]
    copper = [box(-w / 2, -ln / 2, w / 2, ln / 2)] if w > 0 and ln > 0 else []
    return _Elem((spec["fx"], spec["fy"]), DIR_VEC[int(spec["fdir"])], copper, size=(w, ln))


def ports_for_blocks(circuit: Design) -> Design:
    """A copy of the whole-array circuit with a power port (Z0 50 ohm, number element + 1) in place of every
    element block: the feed alone, its input port 1."""
    import copy
    c = copy.deepcopy(circuit)
    comps = []
    for x in c.components:
        if x.type == "EM":
            px, py = CK.pins(x)[0]
            k = int(x.name[1:]) + 1
            comps.append(CK.Component(f"P{k}", "PORT", px, py + 40, 0, {"Num": str(k), "Z0": "50ohm"}))
        else:
            comps.append(x)
    c.components = comps
    return c


def _tune_transformer(circuit: Design, f0: float, lq: float) -> float:
    """The transformer length Lq (mm) for the best input match of the feed at f0 (the tees take part of the
    quarter wave): a bounded search on the circuit with ports in place of the elements."""
    from scipy.optimize import minimize_scalar

    from ...solver.circuit import analyze
    feed = ports_for_blocks(circuit)
    p = Project("tune")
    p.designs = [feed]

    def mismatch(v):
        feed.variables["Lq"] = f"{v:.6g}mm"
        return abs(analyze(p, feed, [f0 * 1e9]).S[0][0, 0])
    r = minimize_scalar(mismatch, bounds=(0.7 * lq, 1.5 * lq), method="bounded", options={"xatol": 1e-3})
    return float(r.x) if r.fun < mismatch(lq) else lq


def _gain_reports() -> list[Report]:
    return [Report("Gain E-Plane", "Radiation Pattern", "Setup1 : LastAdaptive", ["dB(RealizedGainTotal)"],
                   {"cut": "Phi", "cut_value": "90", "plot": "Rectangular", "sphere": "Infinite Sphere1"}),
            Report("Gain H-Plane", "Radiation Pattern", "Setup1 : LastAdaptive", ["dB(RealizedGainTotal)"],
                   {"cut": "Phi", "cut_value": "0", "plot": "Rectangular", "sphere": "Infinite Sphere1"})]


class PatchArray(_Patch):
    """N x M rectangular patches fed from the side, at one pitch in both planes (rows along y, the E-plane;
    columns along x, the H-plane). See the module text for the designs that the wizard makes."""
    key = "array"
    title = "Patch array N×M"
    category = "antenna"
    description = "Side-fed patches or any 3D design as the element, or the feed network alone"
    use = "Higher gain, radar, point-to-point links"
    status = AVAILABLE
    ports = 1
    fields = (
        Field("f0", "Frequency", 10.0, "GHz", 0.3, 40),
        Field("rows", "Rows (E-plane, y)", 2, choices=SIZES),
        Field("cols", "Columns (H-plane, x)", 2, choices=SIZES),
        Field("pitch", "Element spacing", 0.6, "lambda", 0.3, 1.0, 3),
        Field("element", "Element", OWN, choices=ELEMENTS,
              help="Side-fed patch: the wizard's own element. 3D design of the project: any antenna with one port "
                   "on its edge (an inset-fed patch of the Design Wizard, a circular patch, an own design), copied "
                   "onto the array's board. None: the feed network alone, with a port at every feed point"),
        Field("design", "Element design", "", design=True, only=("element", DESIGN),
              help="A 3D design of the project with one port: a vertical port sheet on its edge where the feed "
                   "line attaches. Tune it alone first; its own substrate and ground are left out"),
        Field("arrange", "Arrangement", 0, choices=ARRANGE, only=("element", (DESIGN, NONE)),
              help="Automatic: an element fed from the side is mirrored in every second column (the feed lines of "
                   "a pair meet in the gap between them), one fed from below or above keeps its orientation. A "
                   "mirrored element radiates in phase only when its current runs along y"),
        Field("fx", "Feed point x", 0.0, "mm", -500, 500, 3, only=("element", NONE),
              help="Where the line attaches, from the centre of the element"),
        Field("fy", "Feed point y", 0.0, "mm", -500, 500, 3, only=("element", NONE)),
        Field("fdir", "Line leaves the feed point", 0, choices=FEED_DIRS, only=("element", NONE)),
        Field("ew", "Element width (x)", 0.0, "mm", 0, 1000, 3, only=("element", NONE),
              help="The lines keep clear of the element (width x length about its centre); 0: not checked"),
        Field("el", "Element length (y)", 0.0, "mm", 0, 1000, 3, only=("element", NONE)),
        Field("taper", "Amplitude taper", 0, choices=TAPERS,
              help="Of the feed in both planes: the taper of the array is the product of a row and a column "
                   "taper. The whole-array circuit is made for a uniform feed only"),
        Field("sll", "Side lobe level", 25.0, "dB", 13.5, 40, 1, help="Taylor or Chebyshev taper"),
        Field("z0", "Port impedance", 50.0, "ohm", 10, 300, 1),
        Field("rl", "Return loss of the element", 15.0, "dB", 3, 40, 1),
    )

    @staticmethod
    def size(spec: dict, which: str) -> int:
        return int(SIZES[int(spec[which])])

    def default_name(self, spec: dict) -> str:
        t = CorporateFeed.taper(spec)
        tag = "" if t == "Uniform" else f"_{t}{spec['sll']:g}dB"
        size = f"{self.size(spec, 'rows')}x{self.size(spec, 'cols')}"
        kind = int(spec.get("element", OWN))
        if kind == DESIGN and spec.get("design"):
            return f"Array{size}{tag}_{spec['design']}"
        if kind == NONE:
            return f"ArrayFeed{size}_{spec['f0']:g}GHz"
        return f"PatchArray{size}{tag}_{spec['f0']:g}GHz"

    @staticmethod
    def lines(spec: dict, sub: Substrate) -> dict:
        """The lines of the whole-array feed (mm): the Z0 line, the Z0/sqrt(2) quarter-wave transformer in the stem
        of a tee (its length is tuned on the circuit afterwards) and the input line."""
        f0, z0 = spec["f0"], spec["z0"]
        wf, wq = sub.width(z0, f0), sub.width(z0 / math.sqrt(2), f0)
        return {"Wf": wf, "Wq": wq, "Lq": sub.lambda_g(wq, f0) / 4,
                "lf": max(sub.lambda_g(wf, f0) / 8, 2 * sub.h)}

    def synthesis(self, spec: dict, sub: Substrate) -> Synthesis:
        if int(spec.get("element", OWN)) != OWN:
            return self._synthesis_other(spec, sub)
        from ..antennas import PatchSpec, nominal
        nom = nominal(PatchSpec(f0=spec["f0"], material=sub.material, er=sub.er, tand=sub.tand, h=sub.h, t=sub.t,
                                z_feed=spec["z0"], sigma=sub.sigma))
        lam = C0 / (spec["f0"] * 1e9) * 1e3
        ln = self.lines(spec, sub)
        wp, lp, wf = nom["Wp"], nom["Lp"], ln["Wf"]
        yf = min(max(nom["inset"], wf / 2 + sub.min_feature), lp / 2)
        pitch = spec["pitch"] * lam
        # the column gap of a pair holds the two feed lines and the tee between them
        room = (pitch - wp) / 2 - ln["Wq"] / 2
        le = max(room / 2, 2 * sub.min_feature)
        syn = Synthesis([
            Variable("Wp", wp, "patch width (x, the H-plane)", include=False),
            Variable("Lp", lp, "patch length (y, resonant)", lo=0.94 * lp, hi=1.06 * lp),
            Variable("yf", yf, "feed point: height of the side feed line above the lower patch edge (the "
                               "impedance)", lo=wf / 2 + sub.min_feature / 2, hi=lp / 2),
            Variable("Wf", wf, f"feed line width, {spec['z0']:g} ohm", include=False),
            Variable("le", le, "feed line length from the patch side to the port", include=False),
            Variable("pitch", pitch, f"element spacing, {spec['pitch']:g} free-space wavelengths", include=False),
        ])
        n, m = self.size(spec, "rows"), self.size(spec, "cols")
        syn.note = (f"{n} x {m} patches {wp:.2f} x {lp:.2f} mm, {pitch:.2f} mm apart, fed from the side "
                    f"{yf:.2f} mm above the lower edge (transmission line model, edge resistance {nom['rin']:.0f} "
                    "ohm). The patches of a column pair face each other (the right one is the mirror image). "
                    "Optimize the element first (its design holds the optimization), then copy Lp and yf into "
                    "the elements; Analyze the elements and choose Edit Sources > From Circuit with the feed "
                    "circuit, or lay out the whole-array circuit (Create 3D Layout) for one 3D model of patches "
                    "and feed.")
        if spec["pitch"] >= 0.9:
            syn.warnings.append("A spacing of 0.9 wavelengths or more gives grating lobes when the beam is steered")
        if wp > pitch:
            syn.warnings.append("The patches are wider than the spacing: use a larger spacing or a higher permittivity")
        elif room < 4 * sub.min_feature:
            syn.warnings.append("The gap between the patches is too narrow for the feed lines: use a larger spacing")
        return syn

    def _synthesis_other(self, spec: dict, sub: Substrate) -> Synthesis:
        """Another element (a 3D design of the project) or none: the spacing and the lines of the feed."""
        lam = C0 / (spec["f0"] * 1e9) * 1e3
        ln = self.lines(spec, sub)
        pitch = spec["pitch"] * lam
        syn = Synthesis([
            Variable("Wf", ln["Wf"], f"feed line width, {spec['z0']:g} ohm", include=False),
            Variable("pitch", pitch, f"element spacing, {spec['pitch']:g} free-space wavelengths", include=False),
        ])
        n, m = self.size(spec, "rows"), self.size(spec, "cols")
        if int(spec["element"]) == DESIGN:
            syn.note = (f"{n} x {m} copies of the 3D design '{spec['design']}', {pitch:.2f} mm apart, on the "
                        "array's board. Tune the element in its own design first. Analyze the elements and choose "
                        "Edit Sources > From Circuit with the feed circuit, or lay out the whole-array circuit "
                        "(Create 3D Layout) for one 3D model of elements and feed.")
        else:
            syn.note = (f"The feed network of {n} x {m} elements {pitch:.2f} mm apart: port 1 is the input, ports 2 "
                        f"to {n * m + 1} sit at the feed points (row by row). Put any element on it: in the circuit "
                        "an EM block of the element's 3D design in place of each port (then Create 3D Layout), or "
                        "draw the elements in its 3D design.")
        if spec["pitch"] >= 0.9:
            syn.warnings.append("A spacing of 0.9 wavelengths or more gives grating lobes when the beam is steered")
        return syn

    def goals(self, spec: dict) -> list[dict]:
        return [goal("dB(S(1,1))", spec["f0"], spec["f0"], "<=", -spec["rl"])]

    def mirrors(self, spec: dict, elem: _Elem | None) -> bool:
        """Whether the element is mirrored in every second column."""
        if self.size(spec, "cols") < 2:
            return False
        if elem is None:
            return True                                  # the side-fed patch
        a = int(spec["arrange"])
        return a == 2 or a == 0 and elem.out[0] != 0

    # ---- the 3D designs --------------------------------------------------------------------------------------
    @staticmethod
    def _patch(d: Design, k: int, x: str, y: str, mirror: bool) -> tuple:
        """Patch k centred at (x, y), its feed line from the right side (from the left: mirror) and the port sheet
        at the line end. Returns (patch, line, port sheet, integration line)."""
        pt = d.add_object("CreateRectangle", name=f"Patch{k}", Position=f"{x}-Wp/2,{y}-Lp/2,h", Axis="Z",
                          XSize="Wp", YSize="Lp")
        yl = f"{y}-Lp/2+yf"
        xs, xe = (f"{x}-Wp/2-le", f"{x}-Wp/2-le") if mirror else (f"{x}+Wp/2", f"{x}+Wp/2+le")
        ln = d.add_object("CreateRectangle", name=f"Feed{k}", Position=f"{xs},{yl}-Wf/2,h", Axis="Z", XSize="le",
                          YSize="Wf")
        sh = d.add_object("CreateRectangle", name=f"Port{k}", Position=f"{xe},{yl}-Wf/2,0", Axis="X", YSize="Wf",
                          ZSize="h")
        return pt, ln, sh, f"{xe},{yl},0;{xe},{yl},h"

    @staticmethod
    def _copper(d: Design, sub: Substrate, names: list[str]) -> None:
        _assign(d.boundaries, schema.BOUNDARIES, "Finite Conductivity", "Copper", names, UseMaterial="False",
                Conductivity=f"{sub.sigma:g}", UseThickness="True", Thickness="t_cu", TwoSided="False")

    def element(self, spec: dict, sub: Substrate, syn: Synthesis, name: str) -> Design:
        """One patch on its cell (pitch x pitch, cut at the port on the right), its optimization on the adaptive
        solution at f0. It is the 3D design block at every leaf of the whole-array circuit."""
        lam = C0 / (spec["f0"] * 1e9) * 1e3
        d = Design(name=name, units="mm")
        d.settings.update(AutoOpen="Auto Open", AutoOpenBoundary="Auto", AutoOpenPadding=f"{lam / 4:.4g}mm")
        d.variables.update({v.name: v.text() for v in syn.variables})
        d.variables.update(h=f"{sub.h:g}mm", t_cu=f"{sub.t:g}um")
        d.add_object("CreateBox", name="Substrate", material=f"Patch_Er{sub.er:g}", Position="-pitch/2,-pitch/2,0",
                     XSize="pitch/2+Wp/2+le", YSize="pitch", ZSize="h")
        gnd = d.add_object("CreateRectangle", name="Ground", Position="-pitch/2,-pitch/2,0", Axis="Z",
                           XSize="pitch/2+Wp/2+le", YSize="pitch")
        pt, ln, sh, line = self._patch(d, 1, "0", "0", False)
        self._copper(d, sub, [gnd.name, pt.name, ln.name])
        _assign(d.excitations, schema.EXCITATIONS, "Lumped Port", "1", [sh.name], PortNumber="1",
                Impedance=f"{spec['z0']:g}ohm", IntegrationLine=line)
        _setup(d, spec["f0"], 10.0)
        return d

    def elements(self, spec: dict, sub: Substrate, syn: Synthesis, name: str) -> Design:
        """The N x M patches with one lumped port each (E1, E2, ... row by row from x-, y-), no feed network."""
        n, m = self.size(spec, "rows"), self.size(spec, "cols")
        lam = C0 / (spec["f0"] * 1e9) * 1e3
        d = Design(name=name, units="mm")
        d.settings.update(AutoOpen="Auto Open", AutoOpenBoundary="Auto", AutoOpenPadding=f"{lam / 4:.4g}mm")
        d.variables.update({v.name: v.text() for v in syn.variables})
        d.variables.update(h=f"{sub.h:g}mm", t_cu=f"{sub.t:g}um", margin=f"{lam / 4:.4g}mm")
        bx, by = f"({m}*pitch/2+margin)", f"({n}*pitch/2+margin)"
        d.add_object("CreateBox", name="Substrate", material=f"Patch_Er{sub.er:g}", Position=f"-{bx},-{by},0",
                     XSize=f"2*{bx}", YSize=f"2*{by}", ZSize="h")
        gnd = d.add_object("CreateRectangle", name="Ground", Position=f"-{bx},-{by},0", Axis="Z", XSize=f"2*{bx}",
                           YSize=f"2*{by}")
        copper = [gnd.name]
        for r in range(n):
            for c in range(m):
                k = r * m + c + 1
                pt, ln, sh, line = self._patch(d, k, f"({c}-{(m - 1) / 2:g})*pitch", f"({r}-{(n - 1) / 2:g})*pitch",
                                               m > 1 and c % 2 == 1)
                copper += [pt.name, ln.name]
                _assign(d.excitations, schema.EXCITATIONS, "Lumped Port", f"E{k}", [sh.name], PortNumber=str(k),
                        Impedance=f"{spec['z0']:g}ohm", IntegrationLine=line)
        self._copper(d, sub, copper)
        return self._analysis(d, spec, n, m)

    def _board(self, spec: dict, sub: Substrate, syn: Synthesis, name: str) -> tuple[Design, object]:
        """A design with the board of the N x M cells (a quarter wavelength beyond them) and its ground."""
        n, m = self.size(spec, "rows"), self.size(spec, "cols")
        lam = C0 / (spec["f0"] * 1e9) * 1e3
        d = Design(name=name, units="mm")
        d.settings.update(AutoOpen="Auto Open", AutoOpenBoundary="Auto", AutoOpenPadding=f"{lam / 4:.4g}mm")
        d.variables.update({v.name: v.text() for v in syn.variables})
        d.variables.update(h=f"{sub.h:g}mm", t_cu=f"{sub.t:g}um", margin=f"{lam / 4:.4g}mm")
        bx, by = f"({m}*pitch/2+margin)", f"({n}*pitch/2+margin)"
        d.add_object("CreateBox", name="Substrate", material=f"Patch_Er{sub.er:g}", Position=f"-{bx},-{by},0",
                     XSize=f"2*{bx}", YSize=f"2*{by}", ZSize="h")
        gnd = d.add_object("CreateRectangle", name="Ground", Position=f"-{bx},-{by},0", Axis="Z", XSize=f"2*{bx}",
                           YSize=f"2*{by}")
        return d, gnd

    def elements_of(self, spec: dict, sub: Substrate, syn: Synthesis, name: str, elem: _Elem,
                    project: Project) -> tuple[Design, list[str]]:
        """The N x M copies of another element's 3D design on the array's board, one lumped port each (E1, E2,
        ... row by row from x-, y-), its own substrate and ground left out."""
        from .. import circuit_embed as CE
        n, m = self.size(spec, "rows"), self.size(spec, "cols")
        d, gnd = self._board(spec, sub, syn, name)
        self._copper(d, sub, [gnd.name])
        flip = self.mirrors(spec, elem)
        p = syn.value("pitch")
        warnings: list[str] = []
        geo: dict[bool, CE.EmGeometry] = {}
        for r in range(n):
            for c in range(m):
                k = r * m + c + 1
                mirror = flip and c % 2 == 1
                props = {"Design": elem.design, "Ports": "1", "OwnBoard": "False"}
                if mirror:
                    props["Mirror"] = "True"
                comp = CK.Component(f"E{k}", "EM", 0, 0, 0, props)
                if mirror not in geo:
                    geo[mirror] = CE.geometry(project, comp)
                g = geo[mirror]
                x0, y0, x1, y1 = g.bbox
                zg = g.ports[0].zmin
                move = (f"{(c - (m - 1) / 2) * p - (x0 + x1) / 2 * 1e3:.9g}mm,"
                        f"{(r - (n - 1) / 2) * p - (y0 + y1) / 2 * 1e3:.9g}mm,{-zg * 1e3:.9g}mm")
                _, w = CE.embed(d, g, comp, 0, move, {g.ports[0].name: (f"E{k}", f"{spec['z0']:g}ohm")})
                warnings += w
                port = next(e for e in d.excitations if e.name == f"E{k}")
                port.props["PortNumber"] = str(k)
        _share_variables(d, project.design(elem.design), n * m)
        return self._analysis(d, spec, n, m), list(dict.fromkeys(warnings))

    @staticmethod
    def _analysis(d: Design, spec: dict, n: int, m: int) -> Design:
        """Setup, sweep, far-field sphere and the reports of the elements' design."""
        f0 = spec["f0"]
        st = Setup("Setup1")
        st.props.update(Frequency=f"{f0:g}GHz", MaximumPasses="12", MaximumDeltaS="0.04", MinimumConvergedPasses="1")
        sw = Sweep("Sweep")
        sw.props.update(SweepType="Interpolating", Distribution="Linear Count", Start=f"{0.9 * f0:.6g}GHz",
                        Stop=f"{1.1 * f0:.6g}GHz", Count="201")
        st.sweeps.append(sw)
        d.setups.append(st)
        sph = InfiniteSphere("Infinite Sphere1")
        sph.props.update(ThetaStep="1deg", PhiStep="5deg")
        d.spheres.append(sph)
        mid = (n // 2) * m + m // 2 + 1 if n * m > 1 else 1
        d.reports = [Report("Element match", "Rectangular", "Setup1 : Sweep",
                            [f"dB(S({k},{k}))" for k in sorted({1, mid, n * m})])]
        if n * m > 1:
            near = [k for k in (mid + 1, mid - 1, mid + m, mid - m) if 1 <= k <= n * m and k != mid]
            d.reports.append(Report(f"Coupling to element {mid}", "Rectangular", "Setup1 : Sweep",
                                    [f"dB(S({k},{mid}))" for k in near]))
        d.reports += _gain_reports()
        return d

    # ---- the feed in front of the elements' EM block ---------------------------------------------------------
    def feed(self, spec: dict, sub: Substrate, count: int, taken: set[str]) -> Result:
        """The corporate feed of the wizard for count outputs at the array pitch (circuit and 3D design)."""
        vals = {"f0": spec["f0"], "n": OUTPUTS.index(str(count)), "d": spec["pitch"], "z0": spec["z0"],
                "taper": int(spec["taper"]), "sll": spec["sll"]}
        p = Project("taken")
        p.designs = [Design(name=t) for t in taken]
        return CorporateFeed().create(vals, sub, multi_fidelity=False, project=p)

    def array_circuit(self, spec: dict, name: str, ant: Design, rows: Result | None, cols: Result | None) -> Design:
        """The feed in front of the EM block of the elements: one column feed (1:N, along y) whose outputs feed a row
        feed each (1:M, along x), one power port at the input. A size of 1 has no feed in that direction."""
        n, m = self.size(spec, "rows"), self.size(spec, "cols")
        c = Design(name=name, kind="circuit")
        st = circuit_setup()
        st.sweeps[0].props.update(Start=f"{0.9 * spec['f0']:.6g}GHz", Stop=f"{1.1 * spec['f0']:.6g}GHz", Count="201")
        c.setups.append(st)
        comps = []

        def block(bname, r: Result, x, y):
            d3 = next(d for d in r.designs if getattr(d, "kind", "3d") == "3d")
            b = CK.Component(bname, "EM", x, y, 0, {"Design": d3.name, "Ports": str(len(d3.ports())),
                                                    "Model": CK.MODEL_CIRCUIT, "CircuitModel": r.main})
            comps.append(b)
            return b

        def net(comp, k, label):
            x, y = CK.pins(comp)[k]
            comps.append(CK.Component(f"N{len(comps)}", "LABEL", x, y, 0, {"Net": label}))

        port = CK.Component("In", "PORT", -400, 40, 0, {"Num": "1", "Z0": f"{spec['z0']:g}ohm"})
        comps.append(port)
        ant_blk = CK.Component("ANT", "EM", 500, 0, 0, {"Design": ant.name, "Solution": "Setup1 : Sweep",
                                                        "Ports": str(n * m)})
        comps.append(ant_blk)
        net(port, 0, "in")
        heads = []                                   # the net that feeds each row
        if cols is not None:
            colf = block("COLS", cols, -200, 0)
            net(colf, 0, "in")
            for r in range(n):
                net(colf, r + 1, f"r{r + 1}")
                heads.append(f"r{r + 1}")
        else:
            heads.append("in")
        for r, head in enumerate(heads):
            if rows is not None:
                row = block(f"ROW{r + 1}", rows, 150, -240 + 160 * r)
                net(row, 0, head)
                for col in range(m):
                    k = r * m + col
                    net(row, col + 1, f"e{k + 1}")
                    net(ant_blk, k, f"e{k + 1}")
            else:
                net(ant_blk, r, head)
        c.components = comps
        c.reports = [Report("Input match", "Rectangular", "Setup1 : Sweep", ["dB(S(1,1))"])]
        return c

    # ---- the whole array as one circuit ----------------------------------------------------------------------
    @staticmethod
    def levels(n: int, m: int) -> list[tuple[str, bool]]:
        """The levels of the tree from the leaves: (axis, inside). Inside the array the levels alternate x, y, x, ...
        (an H-tree: every tee sits in a gap between the patches); the levels left over when one direction is done
        lie outside the array (below it for x, right of it for y), as in a corporate feed."""
        nx, ny = int(math.log2(m)), int(math.log2(n))
        out, axis, inside = [], "x", nx > 0
        while nx or ny:
            if inside and (nx if axis == "x" else ny):
                out.append((axis, True))
            else:
                inside = False
                axis = "x" if nx else "y"
                out.append((axis, False))
            nx, ny = (nx - 1, ny) if axis == "x" else (nx, ny - 1)
            if inside:
                axis = "y" if axis == "x" else "x"
        return out

    def tree(self, spec: dict, sub: Substrate, syn: Synthesis, elem: _Elem | None = None) \
            -> tuple[_Node, list[str]]:
        """The leaves and tees of the whole-array feed (mm) and the reasons it cannot be laid out (empty: it can).
        elem: another element (or the feed point alone); None: the side-fed patch."""
        n, m = self.size(spec, "rows"), self.size(spec, "cols")
        v = {x.name: x.value for x in syn.variables}
        ln = self.lines(spec, sub)
        p = v["pitch"]
        wf, wq, lq = ln["Wf"], ln["Wq"], ln["Lq"]
        cl = max(2 * sub.min_feature, wf / 4)                 # clearance of a line to a patch
        problems = []
        grid = []
        flip = self.mirrors(spec, elem)
        if elem is None:
            wp, lp, yf, le = v["Wp"], v["Lp"], v["yf"], v["le"]
            a = -lp / 2 + yf                                   # feed height over the patch centre
        for r in range(n):
            row = []
            for c in range(m):
                x, y = (c - (m - 1) / 2) * p, (r - (n - 1) / 2) * p
                mirror = flip and c % 2 == 1
                if elem is None:
                    xe = x - wp / 2 - le if mirror else x + wp / 2 + le
                    row.append(_Node(xe, y + a, "leaf", (-1, 0) if mirror else (1, 0), mirror=mirror,
                                     index=r * m + c + 1))
                else:
                    (px, py), out = elem.leaf(mirror)
                    row.append(_Node(x + px, y + py, "leaf", out, mirror=mirror, index=r * m + c + 1))
            grid.append(row)
        off = 1.5 * wf + cl                                    # a tee beyond the ports of elements fed across its arms
        step = lq + 2 * wf + wq + 2 * cl                       # from one outside level to the next
        depth = {"x": -n * p / 2 - wq / 2 - cl - wf, "y": m * p / 2 + wq / 2 + cl + wf}
        last = None
        for axis, inside in self.levels(n, m):
            ax = (1, 0) if axis == "x" else (0, 1)
            d_out = (0, -1) if axis == "x" else (1, 0)        # outside: the stems point away from the array
            if axis == "x":
                pairs = [[(row[i], row[i + 1]) for i in range(0, len(row), 2)] for row in grid]
            else:
                pairs = [[(grid[i][j], grid[i + 1][j]) for j in range(len(grid[0]))] for i in range(0, len(grid), 2)]
            if not inside and elem is not None:
                # another element may reach beyond the array (a feed line to its port): start beyond the nodes
                kids = [c for prs in pairs for pr in prs for c in pr]
                if axis == "x":
                    depth["x"] = min(depth["x"], min(c.y for c in kids) - step)
                else:
                    depth["y"] = max(depth["y"], max(c.x for c in kids) + step)
            new = []
            for prs in pairs:
                out_row = []
                for c1, c2 in prs:
                    if inside:
                        tx, ty = (c1.x + c2.x) / 2, (c1.y + c2.y) / 2
                        if c1.kind == "leaf":
                            d1 = c1.out[0] * ax[0] + c1.out[1] * ax[1]
                            d2 = c2.out[0] * ax[0] + c2.out[1] * ax[1]
                            if d1 or d2:                       # along the arms: the two ports face each other
                                if (d1, d2) != (1, -1):
                                    problems.append("the elements of a pair do not face each other (mirror every "
                                                    "second column)")
                            elif c1.out != c2.out:
                                problems.append("the elements of a pair are fed from different sides")
                            else:                              # across the arms: the tee beyond the ports
                                tx, ty = tx + c1.out[0] * off, ty + c1.out[1] * off
                        t = _Node(tx, ty, "tee", arm_axis=ax, children=[c1, c2])
                        for ch, s in ((c1, 1), (c2, -1)):
                            if ch.kind == "tee":
                                ch.out = (ax[0] * s, ax[1] * s)
                    else:
                        if axis == "x":
                            t = _Node((c1.x + c2.x) / 2, depth["x"], "tee", arm_axis=ax, children=[c1, c2])
                        else:
                            t = _Node(depth["y"], (c1.y + c2.y) / 2, "tee", arm_axis=ax, children=[c1, c2])
                        for ch in (c1, c2):
                            if ch.kind == "tee":
                                ch.out = d_out
                            elif ch.out != d_out:
                                problems.append("a leaf does not face the outside feed")
                    out_row.append(t)
                new.append(out_row)
            if not inside:
                depth[axis] += -step if axis == "x" else step
            grid = new
            last = (axis, inside, d_out)
        root = grid[0][0]
        axis, inside, d_out = last
        # the stem of the root: away from the array outside; inside down (x arms) or to the left (y arms), or the
        # way the elements are fed when that is across its arms
        root.out = d_out if not inside else ((0, -1) if axis == "x" else (-1, 0))
        outs = {leaf.out for leaf in self.leaves(root)}
        if inside and len(outs) == 1:
            o = next(iter(outs))
            if o[0] * root.arm_axis[0] + o[1] * root.arm_axis[1] == 0:
                root.out = o
        if elem is not None:
            return root, problems
        # room: the tee of a column pair in the column gap, the tees between two rows in the row gap
        if m > 1 and (p - wp) / 2 - wq / 2 - le < sub.min_feature:
            problems.append(f"the column gap of {p - wp:.2f} mm is too narrow for the feed lines and a tee "
                            f"({2 * le + wq + 2 * sub.min_feature:.2f} mm)")
        if (p - wp) / 2 - wq / 2 < cl:
            problems.append("the transformers in the column gaps come too close to the patches")
        if n > 1 and m > 1 and abs(a) + wq / 2 + cl > (p - lp) / 2:
            problems.append(f"the tees between two rows lie {abs(a):.2f} mm off the middle of the {p - lp:.2f} mm "
                            "row gap and come too close to the patches")
        return root, problems

    @staticmethod
    def leaves(node: _Node) -> list[_Node]:
        if node.kind == "leaf":
            return [node]
        return [x for ch in node.children for x in PatchArray.leaves(ch)]

    def whole_array(self, spec: dict, sub: Substrate, syn: Synthesis, name: str, element: str,
                    elem: _Elem | None = None) -> tuple[Design | None, list[str]]:
        """The whole array as a circuit: the H-tree of tees with the element as a 3D design block at every leaf
        (no element: a power port at every leaf, numbered element + 1). None (and why) when the tree does not fit
        between the elements or the feed is tapered."""
        if CorporateFeed.taper(spec) != "Uniform":
            return None, [("The whole-array circuit is made for a uniform feed only; with a taper use the feed "
                           "circuit in front of the elements (Edit Sources > From Circuit)")]
        root, problems = self.tree(spec, sub, syn, elem)
        shapes: list = []                            # what the lines and tees cover (mm), for the check below
        ln = self.lines(spec, sub)
        wf, wq, lq, lf = ln["Wf"], ln["Wq"], ln["Lq"], ln["lf"]
        n, m = self.size(spec, "rows"), self.size(spec, "cols")
        p = syn.value("pitch")
        extra = Synthesis([Variable("Wf", wf, f"line width, {spec['z0']:g} ohm"),
                           Variable("Wq", wq, f"tee stem transformer width, {spec['z0'] / math.sqrt(2):.1f} ohm"),
                           Variable("Lq", lq, "tee stem transformer length, lambda_g/4 to the tee centre")])
        d = new_circuit(name, sub, extra)
        d.settings[CK.AUTO] = "False"
        s = Schematic()
        sp = {"Subst": "Sub1"}
        short: list[tuple[str, float]] = []

        def at(x, y):
            return round(x * SCALE / 10) * 10, round(-y * SCALE / 10) * 10

        def line(tag, x0, y0, d_, length, w, text=""):
            """A line from (x0, y0) along d_ (mm), its length text (empty: the number); returns its pins (start,
            end)."""
            if length < 0.02:
                short.append((tag, length))
            x1, y1 = x0 + d_[0] * length, y0 + d_[1] * length
            hw = (wq if w == "Wq" else wf) / 2
            shapes.append((min(x0, x1) - hw * abs(d_[1]), min(y0, y1) - hw * abs(d_[0]),
                           max(x0, x1) + hw * abs(d_[1]), max(y0, y1) + hw * abs(d_[0])))
            cen = at(x0 + d_[0] * length / 2, y0 + d_[1] * length / 2)
            c = s.add(tag, "MLIN", *cen, 0 if d_[0] else 90, **sp, W=w, L=text or f"{max(length, 0.01):.6g}mm")
            pts = CK.pins(c)
            start = next(q for q in pts if _schematic_dir(cen, q) == (-d_[0], -d_[1]))
            return start, next(q for q in pts if q != start)

        def stem(tag, start_pin, x0, y0, d_, length, child_pin):
            """From start_pin at (x0, y0) along d_ to the stem of a tee: the Z0 line, then the transformer."""
            # the two together keep their length when Lq is tuned
            a1, b1 = line(f"MS{tag}", x0, y0, d_, length - lq, "Wf", f"{length:.6g}mm-Lq")
            a2, b2 = line(f"MSq{tag}", x0 + d_[0] * (length - lq), y0 + d_[1] * (length - lq), d_, lq, "Wq", "Lq")
            s.net(f"s{tag}", start_pin, a1)
            s.net(f"q{tag}", b1, a2)
            s.net(f"t{tag}", b2, child_pin)

        def connect(tag, start_pin, x0, y0, d_, length, ch, child_pin):
            if ch.kind == "tee":
                stem(tag, start_pin, x0, y0, d_, length, child_pin)
            else:
                a1, b1 = line(f"MS{tag}", x0, y0, d_, length, "Wf")
                s.net(f"s{tag}", start_pin, a1)
                s.net(f"e{tag}", b1, child_pin)

        def place(node: _Node, tag: str):
            """The parts of node and below it; returns the pin its parent connects to."""
            if node.kind == "leaf" and elem is not None and not elem.design:
                rot, mir = _orient("PORT", {0: node.out})
                prt = s.add(f"Port{node.index + 1}", "PORT", *at(node.x - node.out[0] * 1.5,
                                                                node.y - node.out[1] * 1.5), rot, mir,
                            Num=node.index + 1, Z0=f"{spec['z0']:g}ohm")
                return CK.pins(prt)[0]
            if node.kind == "leaf":
                props = {"Design": element, "Solution": elem.solution if elem else "Setup1 : Sweep", "Ports": "1"}
                if node.mirror:
                    props["Mirror"] = "True"
                if elem is not None:
                    props["OwnBoard"] = "False"
                rot, mir = _orient("EM", {0: node.out}, props)
                blk = s.add(f"E{node.index}", "EM", *at(node.x - node.out[0] * 1.5, node.y - node.out[1] * 1.5),
                            rot, mir, **props)
                return CK.pins(blk)[0]
            ax = node.arm_axis
            rot, mir = _orient("MTEE", {0: (-ax[0], -ax[1]), 1: ax, 2: node.out})
            tee = s.add(f"T{tag}", "MTEE", *at(node.x, node.y), rot, mir, **sp, W1="Wf", W2="Wf", W3="Wq")
            ht = max(wq, wf) / 2
            shapes.append((node.x - ht, node.y - ht, node.x + ht, node.y + ht))
            tp = CK.pins(tee)
            for j, ch in enumerate(node.children):
                sgn = -1 if j == 0 else 1
                d_ = (ax[0] * sgn, ax[1] * sgn)
                px, py = node.x + d_[0] * wq / 2, node.y + d_[1] * wq / 2          # the arm pin
                ctag = f"{tag}_{j + 1}"
                cpin = place(ch, ctag)
                off = wf / 2 if ch.kind == "tee" else 0.0                         # a tee's stem pin, a leaf's port
                qx, qy = ch.x + ch.out[0] * off, ch.y + ch.out[1] * off
                along = (qx - px) * d_[0] + (qy - py) * d_[1]
                across = (qx - px) * abs(d_[1]) + (qy - py) * abs(d_[0])
                if abs(across) < 1e-6:                                              # straight on
                    connect(ctag, tp[j], px, py, d_, along, ch, cpin)
                    continue
                # the arm runs to a bend in line with the child, then back towards it
                back = (-ch.out[0], -ch.out[1])
                a1, b1 = line(f"MS{ctag}", px, py, d_, along - wf / 2, "Wf")
                bx, by = px + d_[0] * along, py + d_[1] * along
                brot, bmir = _orient("MMBEND", {0: (-d_[0], -d_[1]), 1: back})
                bend = s.add(f"B{ctag}", "MMBEND", *at(bx, by), brot, bmir, **sp, W="Wf")
                shapes.append((bx - wf / 2, by - wf / 2, bx + wf / 2, by + wf / 2))
                bp = CK.pins(bend)
                s.net(f"a{ctag}", tp[j], a1)
                s.net(f"b{ctag}", b1, bp[0])
                connect(f"{ctag}v", bp[1], bx + back[0] * wf / 2, by + back[1] * wf / 2, back, abs(across) - wf / 2,
                        ch, cpin)
            return tp[2]

        rpin = place(root, "1")
        # the input: the transformer of the root, the line to beyond the edge of the array, the port
        so = root.out
        sx, sy = root.x + so[0] * wf / 2, root.y + so[1] * wf / 2
        to_edge = {(0, -1): sy + n * p / 2, (-1, 0): sx + m * p / 2, (0, 1): n * p / 2 - sy,
                   (1, 0): m * p / 2 - sx}.get(so, 0.0)
        length = max(to_edge, lq) + lf
        a1, b1 = line("MSin", sx, sy, so, lq, "Wq", "Lq")
        a2, b2 = line("Feed1", sx + so[0] * lq, sy + so[1] * lq, so, length - lq, "Wf", f"{length:.6g}mm-Lq")
        s.net("root", rpin, a1)
        s.net("rq", b1, a2)
        s.port(1, f"{spec['z0']:g}ohm", b2, "right")
        s.parts.append(substrate_part(sub, min(c.x for c in s.parts) - 300, max(c.y for c in s.parts) + 300))
        s.build(d)
        f0 = spec["f0"]
        d.setups[0].sweeps[0].props.update(Start=f"{0.9 * f0:.6g}GHz", Stop=f"{1.1 * f0:.6g}GHz", Count="201")
        d.reports = [Report("Input match", "Rectangular", "Setup1 : Sweep", ["dB(S(1,1))"])]
        problems += [f"the line {tag} would be {length:.3f} mm long" for tag, length in short]
        if elem is not None and not problems:
            problems += self._clear(elem, root, shapes, n, m, p, wf, max(2 * sub.min_feature, wf / 4))
        if problems:
            return None, ["No whole-array circuit: " + "; ".join(dict.fromkeys(problems))]
        lq_best = _tune_transformer(d, f0, lq)
        d.variables["Lq"] = f"{lq_best:.6g}mm"
        # the stems keep their length: the Z0 part of each must stay
        if lq_best > lq and any(c.type == "MLIN" and c.props["L"].endswith("mm-Lq")
                                and float(c.props["L"][:-5]) - lq_best < 0.02 for c in d.components):
            d.variables["Lq"] = f"{lq:.6g}mm"
        warn = []
        if n * m >= 64:
            warn.append(f"The whole-array circuit has {n * m} element blocks: its 3D layout is a very large model")
        return d, warn

    def _clear(self, elem: _Elem, root: _Node, shapes: list, n: int, m: int, p: float, wf: float, cl: float) \
            -> list[str]:
        """Whether the lines and tees keep cl clear of the elements' copper (where a line meets its element's
        port, a disc of the line width around the port does not count)."""
        from shapely.geometry import Point, box
        from shapely.ops import unary_union
        cu = []
        for leaf in self.leaves(root):
            r, c = divmod(leaf.index - 1, m)
            cu += elem.shapes((c - (m - 1) / 2) * p, (r - (n - 1) / 2) * p, leaf.mirror)
        if not cu:
            return []
        copper = unary_union(cu).difference(unary_union([Point(x.x, x.y).buffer(wf) for x in self.leaves(root)]))
        near = min(box(*b).distance(copper) for b in shapes)
        if near < cl - 1e-9:
            return [f"a feed line comes {max(near, 0):.2f} mm close to an element (at least {cl:.2f} mm): the tree "
                    "does not fit between the elements; use a larger spacing, mirrored column pairs or the feed "
                    "circuit in front of the elements"]
        return []

    # ---- all designs -----------------------------------------------------------------------------------------
    def create(self, values: dict | None = None, sub: Substrate | None = None, name: str = "",
               range_pct: float = 20.0, multi_fidelity: bool = True, project: Project | None = None) -> Result:
        sub = sub or Substrate()
        spec = self.spec(values)
        syn = self.synthesis(spec, sub)
        n, m = self.size(spec, "rows"), self.size(spec, "cols")
        if n * m < 2:
            raise ValueError("An array needs at least two elements: more rows or columns")
        kind = int(spec["element"])
        if kind != OWN:
            return self._create_other(spec, sub, syn, name, project)
        taken = {d.name for d in project.designs} if project else set()
        base = unique(name or self.default_name(spec), taken)
        names: dict[str, str] = {}
        for k in ("Element", "Elements", "Feed", "Array"):
            names[k] = unique(f"{base}_{k}", taken | {base} | set(names.values()))
        taken |= set(names.values()) | {base}
        apply_ranges(syn, sub, range_pct)
        el = self.element(spec, sub, syn, names["Element"])
        op = Optimization("Optimization1", self.solution,
                          props=dict(schema.defaults(schema.OPTIMIZATION), Optimizer=self.optimizer))
        for v in syn.variables:
            op.variables.append({"name": v.name, "include": v.include, "min": v.text(v.lo), "max": v.text(v.hi)})
        op.goals = self.goals(spec)
        el.optimizations.append(op)
        ant = self.elements(spec, sub, syn, names["Elements"])
        designs, materials, warnings = [el, ant], self.materials3d(spec, sub), list(syn.warnings)
        feeds: dict[str, Result | None] = {}
        for which, count in (("rows", m), ("cols", n)):     # a row feed has M outputs, the column feed N
            if count < 2:
                feeds[which] = None
            elif which == "cols" and m == n:
                feeds[which] = feeds["rows"]                # the same feed serves both
            else:
                r = self.feed(spec, sub, count, taken)
                taken |= {d.name for d in r.designs}
                feeds[which] = r
                designs += r.designs
                materials += [x for x in r.materials if x.name not in {y.name for y in materials}]
                warnings += [f"Feed 1:{count}: {w}" for w in r.warnings]
        designs.append(self.array_circuit(spec, names["Feed"], ant, feeds["rows"], feeds["cols"]))
        whole, w = self.whole_array(spec, sub, syn, names["Array"], el.name)
        warnings += w
        if whole is not None:
            designs.append(whole)
        known = {x.name for x in project.materials} if project else set()
        notes = {el.name: "3D design, one patch on its cell with the optimization (Lp, yf)",
                 ant.name: f"3D design, the {n} x {m} patches with a lumped port each (E1 to E{n * m})",
                 designs[-1 if whole is None else -2].name:
                     "circuit, the feed networks in front of the elements' block (Edit Sources > From Circuit)"}
        for which, r in feeds.items():
            if r is not None:
                count = m if which == "rows" else n
                for d in r.designs:
                    notes.setdefault(d.name, f"{'circuit' if d.kind == 'circuit' else '3D design'}, corporate feed "
                                             f"1:{count}")
        if whole is not None:
            notes[whole.name] = ("circuit, the whole array: H-tree feed with the element as a block at every leaf "
                                 "(Create 3D Layout: one 3D model)")
        return Result(designs, el.name, op.name, syn, warnings, [x for x in materials if x.name not in known],
                      notes, ant.name)

    def _create_other(self, spec: dict, sub: Substrate, syn: Synthesis, name: str, project: Project | None) \
            -> Result:
        """Another element (a 3D design of the project): the elements, the feeds in front of them and the whole
        array. No element: the whole-array feed with a port at every feed point, as a circuit and its 3D layout."""
        n, m = self.size(spec, "rows"), self.size(spec, "cols")
        kind = int(spec["element"])
        elem = element_of(project, spec["design"], sub) if kind == DESIGN else feed_point(spec)
        if elem.problems:
            raise ValueError(elem.problems[0])
        taken = {d.name for d in project.designs} if project else set()
        base = unique(name or self.default_name(spec), taken)
        apply_ranges(syn, sub, 20.0)
        warnings = list(syn.warnings) + elem.warnings
        materials = self.materials3d(spec, sub)
        known = {x.name for x in project.materials} if project else set()
        if kind == NONE:
            if CorporateFeed.taper(spec) != "Uniform":
                raise ValueError("The feed network alone is made for a uniform feed only")
            cname = unique(f"{base}_Circuit", taken | {base})
            circ, w = self.whole_array(spec, sub, syn, cname, "", elem)
            if circ is None:
                raise ValueError(w[0])
            warnings += w
            from ..circuit_layout import layout_design
            tmp = Project(base)
            tmp.materials = (list(project.materials) if project else []) + materials
            tmp.designs = [circ]
            d3, w = layout_design(tmp, circ, base)
            d3.name = base
            # the board reaches a spacing beyond the lines, so that the elements fit on it
            d3.variables["Margin"] = f"{syn.value('pitch'):.6g}mm"
            warnings += w
            if self.mirrors(spec, elem):
                warnings.append("Every second column is mirrored: put the mirror image of the element there "
                                "(EM block property Mirror = True)")
            notes = {circ.name: f"circuit, the feed network: port 1 the input, ports 2 to {n * m + 1} at the feed "
                                "points (replace them by EM blocks of the element, then Create 3D Layout)",
                     d3.name: "3D design, the feed network with a lumped port at every feed point"}
            return Result([circ, d3], circ.name, "", syn, warnings,
                          [x for x in tmp.materials if x.name not in known], notes, d3.name)
        names = {k: unique(f"{base}_{k}", taken | {base}) for k in ("Elements", "Feed", "Array")}
        taken |= set(names.values()) | {base}
        ant, w = self.elements_of(spec, sub, syn, names["Elements"], elem, project)
        warnings += w
        designs = [ant]
        feeds: dict[str, Result | None] = {}
        for which, count in (("rows", m), ("cols", n)):
            if count < 2:
                feeds[which] = None
            elif which == "cols" and m == n:
                feeds[which] = feeds["rows"]
            else:
                r = self.feed(spec, sub, count, taken)
                taken |= {d.name for d in r.designs}
                feeds[which] = r
                designs += r.designs
                materials += [x for x in r.materials if x.name not in {y.name for y in materials}]
                warnings += [f"Feed 1:{count}: {w}" for w in r.warnings]
        fc = self.array_circuit(spec, names["Feed"], ant, feeds["rows"], feeds["cols"])
        designs.append(fc)
        whole, w = self.whole_array(spec, sub, syn, names["Array"], elem.design, elem)
        warnings += w
        notes = {ant.name: f"3D design, {n} x {m} copies of '{elem.design}' with a lumped port each (E1 to "
                           f"E{n * m}); the copies share its variables (El_...)",
                 fc.name: "circuit, the feed networks in front of the elements' block (Edit Sources > From Circuit)"}
        for which, r in feeds.items():
            if r is not None:
                count = m if which == "rows" else n
                for d in r.designs:
                    notes.setdefault(d.name, f"{'circuit' if d.kind == 'circuit' else '3D design'}, corporate feed "
                                             f"1:{count}")
        if whole is not None:
            designs.append(whole)
            notes[whole.name] = (f"circuit, the whole array: H-tree feed with '{elem.design}' as a block at every "
                                 "leaf (Create 3D Layout: one 3D model)")
        if self.mirrors(spec, elem):
            warnings.append(f"'{elem.design}' is mirrored in every second column: in phase only when its current "
                            "runs along y (fed from its side); check the far field of the elements")
        return Result(designs, ant.name, "", syn, warnings, [x for x in materials if x.name not in known], notes,
                      ant.name)
