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
    description = "Side-fed patches, corporate feed (circuit and 3D blocks)"
    use = "Higher gain, radar, point-to-point links"
    status = AVAILABLE
    ports = 1
    fields = (
        Field("f0", "Frequency", 10.0, "GHz", 0.3, 40),
        Field("rows", "Rows (E-plane, y)", 2, choices=SIZES),
        Field("cols", "Columns (H-plane, x)", 2, choices=SIZES),
        Field("pitch", "Element spacing", 0.6, "lambda", 0.3, 1.0, 3),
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
        return f"PatchArray{self.size(spec, 'rows')}x{self.size(spec, 'cols')}{tag}_{spec['f0']:g}GHz"

    @staticmethod
    def lines(spec: dict, sub: Substrate) -> dict:
        """The lines of the whole-array feed (mm): the Z0 line, the Z0/sqrt(2) quarter-wave transformer in the stem
        of a tee (its length is tuned on the circuit afterwards) and the input line."""
        f0, z0 = spec["f0"], spec["z0"]
        wf, wq = sub.width(z0, f0), sub.width(z0 / math.sqrt(2), f0)
        return {"Wf": wf, "Wq": wq, "Lq": sub.lambda_g(wq, f0) / 4,
                "lf": max(sub.lambda_g(wf, f0) / 8, 2 * sub.h)}

    def synthesis(self, spec: dict, sub: Substrate) -> Synthesis:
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

    def goals(self, spec: dict) -> list[dict]:
        return [goal("dB(S(1,1))", spec["f0"], spec["f0"], "<=", -spec["rl"])]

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

    def tree(self, spec: dict, sub: Substrate, syn: Synthesis) -> tuple[_Node, list[str]]:
        """The leaves and tees of the whole-array feed (mm) and the reasons it cannot be laid out (empty: it can)."""
        n, m = self.size(spec, "rows"), self.size(spec, "cols")
        v = {x.name: x.value for x in syn.variables}
        ln = self.lines(spec, sub)
        p, wp, lp, yf, le = v["pitch"], v["Wp"], v["Lp"], v["yf"], v["le"]
        wf, wq, lq = ln["Wf"], ln["Wq"], ln["Lq"]
        cl = max(2 * sub.min_feature, wf / 4)                 # clearance of a line to a patch
        a = -lp / 2 + yf                                       # feed height over the patch centre
        problems = []
        grid = []
        for r in range(n):
            row = []
            for c in range(m):
                x, y = (c - (m - 1) / 2) * p, (r - (n - 1) / 2) * p + a
                mirror = m > 1 and c % 2 == 1
                xe = x - wp / 2 - le if mirror else x + wp / 2 + le
                row.append(_Node(xe, y, "leaf", (-1, 0) if mirror else (1, 0), mirror=mirror, index=r * m + c + 1))
            grid.append(row)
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
            new = []
            for prs in pairs:
                out_row = []
                for c1, c2 in prs:
                    if inside:
                        t = _Node((c1.x + c2.x) / 2, (c1.y + c2.y) / 2, "tee", arm_axis=ax, children=[c1, c2])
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
        # the stem of the root: away from the array outside; inside down (x arms) or to the left (y arms)
        root.out = d_out if not inside else ((0, -1) if axis == "x" else (-1, 0))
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

    def whole_array(self, spec: dict, sub: Substrate, syn: Synthesis, name: str, element: str) \
            -> tuple[Design | None, list[str]]:
        """The whole array as a circuit: the H-tree of tees with the element as a 3D design block at every leaf.
        None (and why) when the tree does not fit between the patches or the feed is tapered."""
        if CorporateFeed.taper(spec) != "Uniform":
            return None, [("The whole-array circuit is made for a uniform feed only; with a taper use the feed "
                           "circuit in front of the elements (Edit Sources > From Circuit)")]
        root, problems = self.tree(spec, sub, syn)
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
            if node.kind == "leaf":
                props = {"Design": element, "Solution": "Setup1 : Sweep", "Ports": "1"}
                if node.mirror:
                    props["Mirror"] = "True"
                rot, mir = _orient("EM", {0: node.out}, props)
                blk = s.add(f"E{node.index}", "EM", *at(node.x - node.out[0] * 1.5, node.y - node.out[1] * 1.5),
                            rot, mir, **props)
                return CK.pins(blk)[0]
            ax = node.arm_axis
            rot, mir = _orient("MTEE", {0: (-ax[0], -ax[1]), 1: ax, 2: node.out})
            tee = s.add(f"T{tag}", "MTEE", *at(node.x, node.y), rot, mir, **sp, W1="Wf", W2="Wf", W3="Wq")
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
        to_edge = {(0, -1): sy + n * p / 2, (-1, 0): sx + m * p / 2}.get(so, 0.0)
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

    # ---- all designs -----------------------------------------------------------------------------------------
    def create(self, values: dict | None = None, sub: Substrate | None = None, name: str = "",
               range_pct: float = 20.0, multi_fidelity: bool = True, project: Project | None = None) -> Result:
        sub = sub or Substrate()
        spec = self.spec(values)
        syn = self.synthesis(spec, sub)
        n, m = self.size(spec, "rows"), self.size(spec, "cols")
        if n * m < 2:
            raise ValueError("An array needs at least two elements: more rows or columns")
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
        el.optimetrics.append(op)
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
