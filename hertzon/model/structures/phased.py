"""Phased array elements of the design wizard: one element of a large, electronically steered flat panel (a
satellite user terminal, a radar panel) solved as a periodic unit cell. The cell is the infinite array: every
element is driven with the same amplitude and the phase of the scan direction, so the port sees the active
(scan) impedance with all the mutual coupling, and a Floquet port above the cell takes the radiated power. A
large array is designed this way, one element in its lattice, and never as a full 3D model of every element.
"""
from __future__ import annotations

import math

from .. import schema
from ..design import Assignment, Command, Design, ParametricSetup, Report, Setup, Sweep
from ..microstrip import C0
from .antennas import circular_patch
from .base import AVAILABLE, Field, Structure, Substrate, Synthesis, Variable, goal

LATTICES = ("Triangular (hexagonal)", "Square")
POLARIZATIONS = ("RHCP", "LHCP", "Dual linear")
FOAM_ER = 1.07                          # spacer between the patches: a structural foam
PROBE = 0.6                             # mm, width of the probe (lumped port sheet)
FEEDS = ("Probes", "Aperture coupled (stripline)")
SLOT_W = 0.4                            # mm, width of the coupling slots
VIA_D = 0.3                             # mm, drill of the vias of the fence around the stripline


def stripline_width(z0: float, b: float, er: float) -> float:
    """Width (mm) of a centred stripline of impedance z0 between two grounds b apart (zero thickness, Cohn's exact
    formula Z0 = 30 pi / sqrt(er) K(k) / K(k'), k = sech(pi w / 2 b))."""
    from scipy.special import ellipk

    def z(w):
        k = 1 / math.cosh(math.pi * w / (2 * b))
        return 30 * math.pi / math.sqrt(er) * ellipk(k * k) / ellipk(1 - k * k)
    lo, hi = 1e-3 * b, 20 * b
    for _ in range(80):
        mid = math.sqrt(lo * hi)
        lo, hi = (mid, hi) if z(mid) > z0 else (lo, mid)
    return math.sqrt(lo * hi)


def element_spacing(f_max_ghz: float, scan_deg: float, lattice: int) -> float:
    """Largest element spacing (mm) without a grating lobe up to the scan angle at the highest frequency.

    Square lattice: d <= lambda / (1 + sin theta). Triangular lattice (equilateral, the rows d sqrt(3)/2 apart):
    the nearest grating lobe lies at 2 / (sqrt(3) d) in sin-space, so d <= 2 / sqrt(3) lambda / (1 + sin theta),
    15 % more than square: fewer elements for the same aperture."""
    lam = C0 / (f_max_ghz * 1e9) * 1e3
    d = lam / (1 + math.sin(math.radians(scan_deg)))
    return d * 2 / math.sqrt(3) if lattice == 0 else d


def offset_stripline_z(w: float, h1: float, h2: float, er: float) -> float:
    """Impedance (ohm) of a stripline of width w, h1 under one ground and h2 over the other (zero thickness):
    Cohn's approximation, two symmetric striplines of spacing 2 h1 and 2 h2 in parallel, Z = 2 Z1 Z2 / (Z1 + Z2)."""
    from scipy.special import ellipk

    def z(b):
        k = 1 / math.cosh(math.pi * w / (2 * b))
        return 30 * math.pi / math.sqrt(er) * ellipk(k * k) / ellipk(1 - k * k)
    z1, z2 = z(2 * h1), z(2 * h2)
    return 2 * z1 * z2 / (z1 + z2)


def offset_stripline_width(z0: float, h1: float, h2: float, er: float) -> float:
    """Width (mm) of an offset stripline of impedance z0 (offset_stripline_z)."""
    lo, hi = 1e-3 * min(h1, h2), 20 * (h1 + h2)
    for _ in range(80):
        mid = math.sqrt(lo * hi)
        lo, hi = (mid, hi) if offset_stripline_z(mid, h1, h2, er) > z0 else (lo, mid)
    return math.sqrt(lo * hi)


def aperture_feed(d: Design, material: str, X: str = "", Y: str = "", tag: str = "") -> dict:
    """The objects of the aperture coupled feed of one element (centre X, Y; tag in the names), in the unit cell
    and in the finite array alike. A crossed slot in the ground under the centre of the driven patch (slot 1 along
    y couples the x polarization, slot 2 along x the y polarization: both where the magnetic field of the patch
    mode is strongest), fed by two striplines on two layers: line 1 along x, h1 under the ground, line 2 along y,
    h12 deeper, crossing under line 1 at right angles. Each line crosses its slot lo off the centre, so it does
    not run along under the other slot (where it would shield that slot from the deeper line). Each line runs from its port across its slot into an open
    stub (lst1, lst2, about a quarter wave: a short at the slot); the last quarter wave lt before the port is a
    transformer (wt1, wt2) from the low resistance the slot couples into the line up to the port impedance.
    The feed channel is the substrate inside the via
    fence (h1 + h12 + h2 thick, its outer faces the fence and the ground below, ideal conductors), g away from
    the slots and lines. The ports are vertical sheets from the floor of the channel up to the line ends: the vias
    to the beamformer chip below. Returns {"slots", "copper", "ports": [(sheet, integration line), ...]}."""
    def at(x: str, y: str, z: str) -> str:
        return f"{X}+({x}),{Y}+({y}),{z}" if X else f"{x},{y},{z}"
    zf = "-(h1+h12+h2)"
    zl = ("-h1", "-(h1+h12)")
    boxes = []
    for nm, x, y, sx, sy in ((f"FeedChannel{tag}", "-ws/2-g", "-ls1/2-g", "ws+2*g", "ls1+2*g"),
                             (f"Cage{tag}b", "-ls2/2-g", "-ws/2-g", "ls2+2*g", "ws+2*g"),
                             (f"Cage{tag}c", "-lst1-g", "-lo-wt1/2-g", "xp+lst1+2*g", "wt1+2*g"),
                             (f"Cage{tag}d", "-lo-wt2/2-g", "-lst2-g", "wt2+2*g", "xp+lst2+2*g")):
        boxes.append(d.add_object("CreateBox", name=nm, material=material, Position=at(x, y, zf), XSize=sx,
                                  YSize=sy, ZSize="h1+h12+h2"))
    boxes[0].history.append(Command.new("Unite", Tools=",".join(o.name for o in boxes[1:])))
    for o in boxes[1:]:
        o.consumed_by = boxes[0].name
    slots = [d.add_object("CreateRectangle", name=f"Slot{tag}1", Position=at("-ws/2", "-ls1/2", "0"), Axis="Z",
                          XSize="ws", YSize="ls1"),
             d.add_object("CreateRectangle", name=f"Slot{tag}2", Position=at("-ls2/2", "-ws/2", "0"), Axis="Z",
                          XSize="ls2", YSize="ws")]
    l1 = d.add_object("CreateRectangle", name=f"Line{tag}1", Position=at("-lst1", "-lo-wf1/2", zl[0]), Axis="Z",
                      XSize="xp-lt+lst1", YSize="wf1")
    t1 = d.add_object("CreateRectangle", name=f"Transformer{tag}1", Position=at("xp-lt", "-lo-wt1/2", zl[0]), Axis="Z",
                      XSize="lt", YSize="wt1")
    l2 = d.add_object("CreateRectangle", name=f"Line{tag}2", Position=at("-lo-wf2/2", "-lst2", zl[1]), Axis="Z",
                      XSize="wf2", YSize="xp-lt+lst2")
    t2 = d.add_object("CreateRectangle", name=f"Transformer{tag}2", Position=at("-lo-wt2/2", "xp-lt", zl[1]), Axis="Z",
                      XSize="wt2", YSize="lt")
    for line, tr in ((l1, t1), (l2, t2)):
        line.history.append(Command.new("Unite", Tools=tr.name))
        tr.consumed_by = line.name
    p1 = d.add_object("CreateRectangle", name=f"Port{tag}1", Position=at("xp", "-lo-wt1/2", zf), Axis="X", YSize="wt1",
                      ZSize="h12+h2")
    p2 = d.add_object("CreateRectangle", name=f"Port{tag}2", Position=at("-lo-wt2/2", "xp", zf), Axis="Y", XSize="wt2",
                      ZSize="h2")
    ports = [(p1, f"{at('xp', '-lo', zf)};{at('xp', '-lo', zl[0])}"),
             (p2, f"{at('-lo', 'xp', zf)};{at('-lo', 'xp', zl[1])}")]
    return {"slots": slots, "copper": [l1.name, l2.name], "ports": ports}


def cp_sign(pol: int) -> int:
    """Phase of port 2 against port 1 in units of 90 degrees: RHCP -1 (x - j y, the wave along +z), LHCP +1."""
    return -1 if pol == 0 else 1


def active_reflection(port: int, pol: int) -> str:
    """Expression of the active reflection at a probe when both probes are driven for the polarization.

    a2 = s j a1 (s = cp_sign): at port 1 b1/a1 = S11 + s j S12, at port 2 b2/a2 = S22 - s j S21. Dual linear:
    one probe alone (the cell still holds the coupling to every other element of the same port)."""
    if pol == 2:
        return f"S({port},{port})"
    s = cp_sign(pol)
    if port == 1:
        return f"S(1,1){'+' if s > 0 else '-'}j*S(1,2)"
    return f"S(2,2){'-' if s > 0 else '+'}j*S(2,1)"


class StackedPatchCell(Structure):
    """Stacked circular patches over a ground plane in a periodic unit cell: a driven patch on the substrate fed by
    two orthogonal probes (ports 1 and 2), a parasitic patch on a foam spacer above it (the second resonance that
    makes the band wide) and a Floquet port above the cell. The scan angles are the variables scan_theta and
    scan_phi of the periodic boundaries; the circular polarization comes from driving the two probes 90 degrees
    apart (as the beamformer chip of every element does)."""
    key = "arraycell"
    title = "Phased array element"
    category = "antenna"
    description = "Stacked patch in its lattice, scan angles, CP"
    use = "Electronically steered flat panels, satellite user terminals"
    kind = "3d"
    coarse = ""
    optimizer = "Conjugate Gradient"     # the derivative tuning model has no periodic cells
    solution = "Setup1 : Sweep"
    status = AVAILABLE
    ports = 2
    fields = (
        Field("f1", "Lowest frequency", 10.7, "GHz", 0.5, 60),
        Field("f2", "Highest frequency", 12.7, "GHz", 0.5, 60),
        Field("scan", "Maximum scan angle", 60.0, "deg", 0, 75, 1,
              help="The element spacing keeps every grating lobe out of visible space up to this angle"),
        Field("lattice", "Lattice", 0, choices=LATTICES,
              help="Triangular: the elements on equilateral triangles (hexagonal aperture), 15 % fewer elements "
                   "than a square lattice for the same scan range"),
        Field("pol", "Polarization", 0, choices=POLARIZATIONS,
              help="RHCP / LHCP: the two probes driven 90 degrees apart; dual linear: each probe alone"),
        Field("feed", "Feed", 0, choices=FEEDS,
              help="Probes: two vias from below into the driven patch. Aperture coupled: two orthogonal slots in "
                   "the ground, fed by striplines between that ground and a second one below, a via fence around "
                   "them; nothing passes through the antenna layers, the feed does not radiate, and the chip side "
                   "is shielded"),
        Field("h1", "Feed: layer between the slots and line 1", 0.1, "mm", 0.03, 1, 3, only=("feed", 1),
              help="Aperture coupled feed: line 1 lies this far under the ground with the slots (a thin layer "
                   "couples the line strongly to its slot), ..."),
        Field("h12", "Feed: layer between line 1 and line 2", 0.1, "mm", 0.03, 1, 3, only=("feed", 1),
              help="... line 2 this much deeper, ..."),
        Field("h2", "Feed: layer under line 2", 0.3, "mm", 0.05, 2, 3, only=("feed", 1),
              help="... and this far over the ground below it (the beamformer side)"),
        Field("z0", "Port impedance", 50.0, "ohm", 10, 300, 1),
        Field("rl", "Active return loss in the band", 10.0, "dB", 3, 40, 1,
              help="Both probes driven for the polarization, at broadside and at the scan angle of the goals"),
        Field("scan_goal", "Scan angle of the goals", 45.0, "deg", 0, 75, 1,
              help="The optimization solves every design at broadside and scanned to this angle in the planes "
                   "phi = 0 and 90 degrees, and sums the cost (0: broadside only, a third of the time)"),
    )

    def spec(self, values: dict | None = None) -> dict[str, float]:
        out = super().spec(values)
        if out["f2"] <= out["f1"]:
            raise ValueError(f"{self.title}: the highest frequency must be above the lowest")
        return out

    def _create3d(self, spec, sub, syn, base, range_pct):
        r = super()._create3d(spec, sub, syn, base, range_pct)
        a = spec["scan_goal"]
        if a > 0:
            op = r.designs[0].optimizations[0]
            op.props["Variations"] = (f"scan_theta=0deg; scan_theta={a:g}deg, scan_phi=0deg; "
                                      f"scan_theta={a:g}deg, scan_phi=90deg")
        return r

    def default_name(self, spec: dict) -> str:
        return f"ArrayElement_{spec['f1']:g}_{spec['f2']:g}GHz"

    def sweep(self, spec: dict) -> tuple[float, float, int]:
        f1, f2 = spec["f1"], spec["f2"]
        m = 0.1 * (f2 - f1)
        return f1 - m, f2 + m, 101

    def materials3d(self, spec: dict, sub: Substrate) -> list:
        from ..materials import Material
        return [Material(f"Patch_Er{sub.er:g}", permittivity=f"{sub.er:g}", loss_tangent=f"{sub.tand:g}",
                         color="#2e7d32", description="Substrate of a patch antenna"),
                Material(f"Foam_Er{FOAM_ER:g}", permittivity=f"{FOAM_ER:g}", loss_tangent="0.0003",
                         color="#f3e5ab", description="Foam spacer between stacked patches")]

    def synthesis(self, spec: dict, sub: Substrate) -> Synthesis:
        f1, f2, lat = spec["f1"], spec["f2"], int(spec["lattice"])
        fc = math.sqrt(f1 * f2)
        lam_c = C0 / (fc * 1e9) * 1e3
        d = 0.98 * element_spacing(f2, spec["scan"], lat)
        # circular patches (they fit the hexagonal cell and keep the two probes alike): the driven patch a little
        # larger than a single patch at the bottom of the band, the parasitic patch resonating above the band in
        # the foam, the foam about lambda / 17 at the centre and the probes far out on the driven patch. The ratios
        # are those of the optimized Ku band element (10.7-12.7 GHz, RO4350B 0.508 mm, 60 deg triangular), where
        # the coupled pair gives the 17 % band
        a1 = 0.946 * circular_patch(f1, sub)["a"]
        a2 = 0.78 * 1.84118 * C0 / (2 * math.pi * f2 * 1e9 * math.sqrt(FOAM_ER)) * 1e3
        inner = d * (math.sqrt(3) / 2 if lat == 0 else 1.0)          # width of the cell between opposite sides
        rmax = 0.45 * inner
        warnings = []
        if a2 > rmax:
            a2 = rmax
            warnings.append(f"The parasitic patch is limited by the cell ({inner:.2f} mm across): the band may need "
                            "a thicker foam or a smaller scan range")
        hs = lam_c / 17.5
        xf = 0.72 * a1
        bw = 200 * (f2 - f1) / (f1 + f2)
        if int(spec.get("feed", 0)) == 1:
            # the slot loads the driven patch differently from the probes: the ratios of the optimized aperture
            # coupled Ku band element (same band and lattice, goals at broadside and 45 degrees)
            a1, a2, hs = 0.81 * a1, min(1.064 * a2, rmax), 1.3 * hs
        patches = [
            Variable("r1", a1, "radius of the driven patch (on the substrate)", lo=0.85 * a1, hi=min(rmax, 1.15 * a1)),
            Variable("r2", a2, "radius of the parasitic patch (on the foam)", lo=0.8 * a2, hi=min(rmax, 1.2 * a2)),
            Variable("hs", hs, f"foam spacer between the patches (er {FOAM_ER:g})", lo=0.6 * hs, hi=1.6 * hs)]
        if int(spec.get("feed", 0)) == 1:
            syn = Synthesis(patches + self._aperture_variables(spec, sub, d, inner, lam_c, warnings))
        else:
            syn = Synthesis(patches + [
                Variable("xf", xf, "probe distance from the centre (x for port 1, y for port 2)",
                         lo=max(PROBE, 0.3 * a1), hi=0.88 * a1),
                Variable("dx", d, "element spacing (nearest neighbours)", include=False),
                Variable("wp", PROBE, "probe width", include=False)])
        name = LATTICES[lat].split(" ")[0].lower()
        syn.note = (f"{name.capitalize()} lattice, spacing {d:.2f} mm ({d / (C0 / (f2 * 1e9) * 1e3):.3f} lambda at "
                    f"{f2:g} GHz): no grating lobe up to {spec['scan']:g} degrees scan. Band {f1:g}-{f2:g} GHz "
                    f"({bw:.0f} %): a driven circular patch (radius {a1:.2f} mm) on the substrate near the bottom of the "
                    f"band and a parasitic patch (radius {a2:.2f} mm) on {hs:.2f} mm foam near the top. The unit cell is the infinite "
                    "array: the ports see the active impedance with the coupling to all neighbours. The "
                    "optimization tunes the patches, the foam and the feed at broadside and at the scan angle of the "
                    "goals; the parametric setup ScanCheck then solves the scan angles up to the maximum.")
        if int(spec.get("feed", 0)) == 1:
            syn.note += (" Aperture coupled: a crossed slot in the ground under the driven patch, fed by two "
                         "striplines on two layers under it (each crossing its slot into an open stub), inside a via "
                         "fence; the ports are the vias from the line ends down to the beamformer.")
        syn.warnings += warnings
        return syn

    @staticmethod
    def _aperture_variables(spec, sub, d, inner, lam_c, warnings) -> list[Variable]:
        """Crossed slot, two striplines and via fence of the aperture coupled feed (see aperture_feed). The slots
        start a little longer than the patch radius, the stubs a quarter wave; the lines are offset striplines of
        the port impedance."""
        h1, h12, h2 = spec.get("h1", 0.1), spec.get("h12", 0.1), spec.get("h2", 0.3)
        wf1 = offset_stripline_width(spec["z0"], h1, h12 + h2, sub.er)
        wf2 = offset_stripline_width(spec["z0"], h1 + h12, h2, sub.er)
        g = max(1.5 * (h1 + h12 + h2), 0.5)                   # fence from the copper edges
        room = inner / 2 - g - 0.3                            # the fence stays inside the cell
        ls = min(0.2 * lam_c, 1.6 * room)                     # crossed slot, a little longer than the patch radius
        lg = lam_c / math.sqrt(sub.er)
        lst = min(0.25 * lg, 0.9 * room)                      # quarter wave stub: a short at the slot
        # start at the ratios of the optimized Ku band element: slots a little longer, the stubs shorter than a
        # quarter wave (they tune out the slot reactance), line 1 a little narrower and line 2 wider before the port
        ls1, ls2 = min(1.104 * ls, 2 * room), min(1.121 * ls, 2 * room)
        lst1, lst2 = 0.865 * lst, 0.633 * lst
        # the crossed slot under the centre couples tens of ohms into the line: the transformers start as plain
        # lines (wt = wf) and the optimization widens them where that helps
        lt = 0.25 * lg
        xp = min(lt + SLOT_W / 2 + 0.3, 0.95 * room)
        wt1, wt2 = 0.79 * wf1, 2.52 * wf2
        if lst < 0.2 * lg or xp < lt:
            warnings.append("The cell is small for the aperture coupled feed: the stubs or transformers are shorter "
                            "than a quarter wave")
        return [
            Variable("ls1", ls1, "length of slot 1 (along y, port 1)", lo=0.6 * ls, hi=min(1.5 * ls, 2 * room)),
            Variable("ls2", ls2, "length of slot 2 (along x, port 2)", lo=0.6 * ls, hi=min(1.5 * ls, 2 * room)),
            Variable("lst1", lst1, "open stub of line 1 beyond the slot", lo=0.4 * lst, hi=room),
            Variable("lst2", lst2, "open stub of line 2 beyond the slot", lo=0.4 * lst, hi=room),
            Variable("wt1", wt1, "width of the transformer of line 1", lo=0.6 * wf1, hi=min(5 * wf1, room)),
            Variable("wt2", wt2, "width of the transformer of line 2", lo=0.6 * wf2, hi=min(5 * wf2, room)),
            Variable("dx", d, "element spacing (nearest neighbours)", include=False),
            Variable("lt", min(lt, xp - SLOT_W), "length of the transformers (before the ports)", include=False),
            Variable("lo", 0.25 * ls, "offset of each line from the centre of its slot", include=False),
            Variable("ws", SLOT_W, "width of the slots", include=False),
            Variable("h1", h1, "feed layer between the slots and line 1", include=False),
            Variable("h12", h12, "feed layer between line 1 and line 2", include=False),
            Variable("h2", h2, "feed layer under line 2", include=False),
            Variable("wf1", wf1, f"width of line 1 ({spec['z0']:g} ohm)", include=False),
            Variable("wf2", wf2, f"width of line 2 ({spec['z0']:g} ohm)", include=False),
            Variable("xp", xp, "distance of the ports (vias to the chip) from the centre", include=False),
            Variable("g", g, "via fence: distance from the edges of the lines and slots", include=False),
            Variable("dv", VIA_D, "via drill of the fence", include=False),
        ]

    def model3d(self, spec: dict, sub: Substrate, syn: Synthesis, name: str) -> Design:
        f1, f2, lat = spec["f1"], spec["f2"], int(spec["lattice"])
        d = Design(name=name, units="mm")
        d.settings.update(AutoOpen="Off")
        d.variables.update({v.name: v.text() for v in syn.variables})
        # the Floquet port at a fixed height (half a wavelength above the tallest foam): the tuning model of the
        # optimization moves the patches and the foam, never the port
        hs_max = next(v.hi for v in syn.variables if v.name == "hs")
        air = sub.h + hs_max + 0.5 * C0 / (f1 * 1e9) * 1e3
        d.variables.update(h=f"{sub.h:g}mm", t_cu=f"{sub.t:g}um", zport=f"{air:.4g}mm", scan_theta="0deg",
                           scan_phi="0deg")
        # the cell: lattice vectors a1 = (dx, 0), a2 = (dx/2, dx sqrt(3)/2) or (0, dx), centred on the origin
        if lat == 0:
            d.variables["dy"] = "dx*sqrt(3)/2"
            a2x, a2y = "dx/2", "dy"
        else:
            d.variables["dy"] = "dx"
            a2x, a2y = "0", "dy"
        corners = [f"-dx/2-({a2x})/2,-({a2y})/2", f"dx/2-({a2x})/2,-({a2y})/2", f"dx/2+({a2x})/2,({a2y})/2",
                   f"-dx/2+({a2x})/2,({a2y})/2"]
        top = "zport"
        aperture = int(spec.get("feed", 0)) == 1

        def prism(nm: str, material: str, z0: str, height: str):
            o = d.add_object("CreatePolyline", name=nm, material=material,
                             Points=";".join(f"{c},{z0}" for c in corners), Closed="True", Covered="True")
            o.history.append(Command.new("SweepAlongVector", Vector=f"0,0,{height}"))
            return o

        cell = prism("Cell", "vacuum", "0", top)
        cell.transparency = 0.9
        prism("Substrate", f"Patch_Er{sub.er:g}", "0", "h")
        prism("Foam", f"Foam_Er{FOAM_ER:g}", "h", "hs")
        gnd = d.add_object("CreatePolyline", name="Ground", Points=";".join(f"{c},0" for c in corners),
                           Closed="True", Covered="True")
        p1 = d.add_object("CreateCircle", name="Patch", CenterPosition="0,0,h", Axis="Z", Radius="r1",
                          NumberOfSegments="0")
        p2 = d.add_object("CreateCircle", name="Parasitic", CenterPosition="0,0,h+hs", Axis="Z", Radius="r2",
                          NumberOfSegments="0")
        copper = [gnd.name, p1.name, p2.name]
        if aperture:
            feed = aperture_feed(d, f"Patch_Er{sub.er:g}")
            gnd.history.append(Command.new("Subtract", Tools=",".join(o.name for o in feed["slots"])))
            for o in feed["slots"]:
                o.consumed_by = gnd.name
            copper += feed["copper"]
            (pr1, l1), (pr2, l2) = feed["ports"]
            lines = (l1, l2)
        else:
            pr1 = d.add_object("CreateRectangle", name="Probe1", Position="xf,-wp/2,0", Axis="X", YSize="wp",
                               ZSize="h")
            pr2 = d.add_object("CreateRectangle", name="Probe2", Position="-wp/2,xf,0", Axis="Y", XSize="wp",
                               ZSize="h")
            lines = ("xf,0,0;xf,0,h", "0,xf,0;0,xf,h")
        _assign(d.boundaries, schema.BOUNDARIES, "Finite Conductivity", "Copper", copper,
                UseMaterial="False", Conductivity=f"{sub.sigma:g}", UseThickness="True", Thickness="t_cu",
                TwoSided="False")
        # the four side faces of the cell carry the periodic boundaries: Secondary = Primary moved by a1 or a2
        c = corners
        sides = {}
        for nm, (i, j) in (("SideA1m", (0, 3)), ("SideA1p", (1, 2)), ("SideA2m", (0, 1)), ("SideA2p", (3, 2))):
            pts = [f"{c[i]},0", f"{c[j]},0", f"{c[j]},{top}", f"{c[i]},{top}"]
            sides[nm] = d.add_object("CreatePolyline", name=nm, Points=";".join(pts), Closed="True",
                                     Covered="True").name
        for k, (m, p, i, j) in {"1": ("SideA1m", "SideA1p", 0, 3), "2": ("SideA2m", "SideA2p", 0, 1)}.items():
            u_m = f"{c[i]},0;{c[j]},0"
            ii, jj = (1, 2) if k == "1" else (3, 2)
            _assign(d.boundaries, schema.BOUNDARIES, "Primary", f"Primary_{k}", [sides[m]], UVector=u_m)
            _assign(d.boundaries, schema.BOUNDARIES, "Secondary", f"Secondary_{k}", [sides[p]], Primary=f"Primary_{k}",
                    UVector=f"{c[ii]},0;{c[jj]},0", PhaseMode="Scan Angles", ScanTheta="scan_theta",
                    ScanPhi="scan_phi")
        fp = d.add_object("CreatePolyline", name="PortTop", Points=";".join(f"{q},{top}" for q in corners),
                          Closed="True", Covered="True")
        z0 = f"{spec['z0']:g}ohm"
        _assign(d.excitations, schema.EXCITATIONS, "Lumped Port", "1", [pr1.name], PortNumber="1", Impedance=z0,
                IntegrationLine=lines[0])
        _assign(d.excitations, schema.EXCITATIONS, "Lumped Port", "2", [pr2.name], PortNumber="2", Impedance=z0,
                IntegrationLine=lines[1])
        _assign(d.excitations, schema.EXCITATIONS, "Floquet Port", "FP3", [fp.name], PortNumber="3",
                NumberOfModes="2")
        a, b, n = self.sweep(spec)
        st = Setup("Setup1")
        st.props.update(Frequency=f"{f2:g}GHz", MaximumPasses="15", MaximumDeltaS="0.02", MinimumConvergedPasses="1")
        sw = Sweep("Sweep")
        sw.props.update(SweepType="Interpolating", Distribution="Linear Count", Start=f"{a:.6g}GHz",
                        Stop=f"{b:.6g}GHz", Count=str(n))
        st.sweeps.append(sw)
        d.setups.append(st)
        sol = "Setup1 : Sweep"
        pol = int(spec["pol"])
        g1, g2 = active_reflection(1, pol), active_reflection(2, pol)
        d.reports.append(Report("Active return loss", "Rectangular", sol, [f"dB({g1})", f"dB({g2})"]))
        d.reports.append(Report("Probe coupling", "Rectangular", sol, ["dB(S(2,1))"]))
        # S indices: 1, 2 the probes, 3 = FP3:TE00, 4 = FP3:TM00. Radiated share of the element power: the sum
        # over both Floquet modes, both probes driven (CP) or probe 1 alone
        if pol == 2:
            rad = "dB10(mag(S(3,1))^2+mag(S(4,1))^2)"
        else:
            s = "+" if cp_sign(pol) > 0 else "-"
            rad = f"dB10((mag(S(3,1){s}j*S(3,2))^2+mag(S(4,1){s}j*S(4,2))^2)/2)"
        d.reports.append(Report("Radiated into the scan direction", "Rectangular", sol, [rad]))
        ps = ParametricSetup("ScanCheck", setups=["Setup1"])
        ps.sweeps.append({"variable": "scan_theta", "type": "Linear step", "start": "0deg",
                          "stop": f"{spec['scan']:g}deg", "step": f"{max(5.0, spec['scan'] / 4):g}deg", "sync": ""})
        ps.sweeps.append({"variable": "scan_phi", "type": "Linear step", "start": "0deg", "stop": "90deg",
                          "step": "90deg", "sync": ""})
        ps.calcs.append({"calc": f"dB({g1})", "solution": sol, "func": "Max", "start": f"{f1:g}GHz",
                         "stop": f"{f2:g}GHz"})
        d.parametrics.append(ps)
        d.notes = ("Unit cell of an infinite phased array. Change scan_theta / scan_phi to steer; ScanCheck solves "
                   "the scan angles (worst active return loss in the band per angle). Port 2 is driven "
                   f"{'-90' if cp_sign(pol) < 0 else '+90'} degrees against port 1 for {POLARIZATIONS[pol]}.")
        return d

    def goals(self, spec: dict) -> list[dict]:
        pol = int(spec["pol"])
        f1, f2, rl = spec["f1"], spec["f2"], spec["rl"]
        return [goal(f"dB({active_reflection(1, pol)})", f1, f2, "<=", -rl),
                goal(f"dB({active_reflection(2, pol)})", f1, f2, "<=", -rl)]


def _assign(lst, table, kind, name, objects, **props):
    p = schema.defaults(table[kind])
    p.update(props)
    lst.append(Assignment(name, kind, p, objects=list(objects)))


def lattice_positions(lattice_triangular: bool, d: float, rings: int) -> list[tuple[float, float]]:
    """Element centres (mm) of a small finite array: the centre element and `rings` rings around it (hexagonal
    rings in a triangular lattice: 7, 19, 37 elements; square rings in a square lattice: 9, 25, 49)."""
    out = []
    for i in range(-rings, rings + 1):
        for j in range(-rings, rings + 1):
            if lattice_triangular:
                if abs(i + j) > rings:
                    continue
                out.append((d * (i + j / 2), d * j * math.sqrt(3) / 2))
            else:
                out.append((d * i, d * j))
    out.sort(key=lambda p: (round(math.hypot(*p), 6), math.atan2(p[1], p[0])))
    return out


def finite_array(cell: Design, rings: int = 1, theta: float = 0.0, phi: float = 0.0, pol: int = 0,
                 name: str = "") -> Design:
    """A finite array of the unit cell `cell` (Design Wizard > Phased array element) as one 3D design: the same
    stack, the element at every lattice point of `rings` rings, two lumped ports per element (2 i - 1 and 2 i for
    element i, element 1 in the centre; probes or the striplines of the aperture coupled feed) and an open region. It checks the unit cell: the report gives the active
    reflection of the centre element with all elements driven for the beam (theta, phi) and the polarization, to
    compare with the cell at the same scan angle; the edge elements show how far the finite array differs from the
    infinite one. Only a small array is practical (19 elements are about 20 times the cell)."""
    tri = "sqrt(3)" in cell.variables.get("dy", "")
    ev = cell.evaluator()
    d = ev.length(cell.variables["dx"]) * 1e3
    pts = lattice_positions(tri, d, rings)
    out = Design(name=name or f"{cell.name}_Finite{len(pts)}", units="mm")
    out.settings.update(AutoOpen="Auto Open", AutoOpenBoundary="Auto")
    out.variables = {k: v for k, v in cell.variables.items() if k not in ("zport", "scan_theta", "scan_phi")}
    # the board: the hexagon / square around the outer ring, half a cell beyond it
    if tri:
        # the outer ring lies on a hexagon with its corners on the lattice axes, n d from the centre; its sides
        # move out by half a cell (d sqrt(3) / 4), the corners by d / 2
        r = (rings + 0.5) * d
        outline = [(r * math.cos(t), r * math.sin(t)) for t in (math.radians(60 * k) for k in range(6))]
    else:
        a = (rings + 0.5) * d
        outline = [(-a, -a), (a, -a), (a, a), (-a, a)]
    sub_mat = next((o.material for o in cell.objects if o.name == "Substrate"), "vacuum")
    foam_mat = next((o.material for o in cell.objects if o.name == "Foam"), "vacuum")

    def slab(nm, mat, z0, h):
        o = out.add_object("CreatePolyline", name=nm, material=mat,
                           Points=";".join(f"{x:.6g}mm,{y:.6g}mm,{z0}" for x, y in outline), Closed="True",
                           Covered="True")
        o.history.append(Command.new("SweepAlongVector", Vector=f"0,0,{h}"))
    slab("Substrate", sub_mat, "0", "h")
    slab("Foam", foam_mat, "h", "hs")
    gnd = out.add_object("CreatePolyline", name="Ground", Points=";".join(f"{x:.6g}mm,{y:.6g}mm,0" for x, y in outline),
                         Closed="True", Covered="True")
    copper = [gnd.name]
    aperture = any(o.name == "FeedChannel" for o in cell.objects)
    slots = []
    z0 = next((e.props.get("Impedance", "50ohm") for e in cell.excitations if e.kind == "Lumped Port"), "50ohm")
    for i, (x, y) in enumerate(pts, 1):
        X, Y = f"{x:.6g}mm", f"{y:.6g}mm"
        p1 = out.add_object("CreateCircle", name=f"Patch{i}", CenterPosition=f"{X},{Y},h", Axis="Z", Radius="r1",
                            NumberOfSegments="0")
        p2 = out.add_object("CreateCircle", name=f"Parasitic{i}", CenterPosition=f"{X},{Y},h+hs", Axis="Z",
                            Radius="r2", NumberOfSegments="0")
        copper += [p1.name, p2.name]
        if aperture:
            feed = aperture_feed(out, sub_mat, X, Y, str(i))
            slots += feed["slots"]
            copper += feed["copper"]
            (a, la), (b, lb) = feed["ports"]
        else:
            a = out.add_object("CreateRectangle", name=f"Probe{i}a", Position=f"{X}+xf,{Y}-wp/2,0", Axis="X",
                               YSize="wp", ZSize="h")
            b = out.add_object("CreateRectangle", name=f"Probe{i}b", Position=f"{X}-wp/2,{Y}+xf,0", Axis="Y",
                               XSize="wp", ZSize="h")
            la, lb = f"{X}+xf,{Y},0;{X}+xf,{Y},h", f"{X},{Y}+xf,0;{X},{Y}+xf,h"
        _assign(out.excitations, schema.EXCITATIONS, "Lumped Port", f"{2 * i - 1}", [a.name],
                PortNumber=f"{2 * i - 1}", Impedance=z0, IntegrationLine=la)
        _assign(out.excitations, schema.EXCITATIONS, "Lumped Port", f"{2 * i}", [b.name], PortNumber=f"{2 * i}",
                Impedance=z0, IntegrationLine=lb)
    if aperture:
        gnd.history.append(Command.new("Subtract", Tools=",".join(o.name for o in slots)))
        for o in slots:
            o.consumed_by = gnd.name
    _assign(out.boundaries, schema.BOUNDARIES, "Finite Conductivity", "Copper", copper,
            **{k: v for k, v in next(b.props for b in cell.boundaries if b.name == "Copper").items()})
    for st in cell.setups:
        s2 = Setup(st.name)
        s2.props.update(st.props)
        for sw in st.sweeps:
            w = Sweep(sw.name)
            w.props.update(sw.props)
            s2.sweeps.append(w)
        out.setups.append(s2)
    sol = "Setup1 : Sweep"
    out.reports.append(Report("Active return loss of the centre element", "Rectangular", sol,
                              [f"dB({active_expression(pts, 1, theta, phi, pol)})",
                               f"dB({active_expression(pts, 2, theta, phi, pol)})"]))
    edge = len(pts)
    out.reports.append(Report("Active return loss of an edge element", "Rectangular", sol,
                              [f"dB({active_expression(pts, 2 * edge - 1, theta, phi, pol)})"]))
    out.notes = (f"Finite array of {len(pts)} elements of {cell.name}: element i has the ports 2i-1 (x probe) and 2i "
                 f"(y probe), element 1 is the centre. The reports drive all elements for the beam theta {theta:g}, "
                 f"phi {phi:g} deg ({POLARIZATIONS[pol]}); compare the centre element with the unit cell at the "
                 "same scan angle.")
    return out


def active_expression(pts: list[tuple[float, float]], port: int, theta: float, phi: float, pol: int) -> str:
    """Active reflection at `port` of a finite array (two probes per element, element i at pts[i-1] in mm) with
    every element driven for the beam (theta, phi): b_p / a_p = sum_q S(p,q) a_q / a_p, a_q = c_q exp(-j k0 r.u),
    c = 1 at the x probe and s j at the y probe (s = cp_sign; linear: x probes only)."""
    u = math.sin(math.radians(theta)) * math.cos(math.radians(phi))
    v = math.sin(math.radians(theta)) * math.sin(math.radians(phi))

    def excitation(q: int) -> tuple[str, float] | None:
        x, y = pts[(q - 1) // 2]
        pol_x = q % 2 == 1
        if pol == 2 and not pol_x:
            return None
        c = "1" if pol_x else ("j" if cp_sign(pol) > 0 else "(-j)")
        return c, (x * u + y * v) * 1e-3                 # path difference (m)

    ep = excitation(port)
    if ep is None:
        return f"S({port},{port})"
    terms = []
    for q in range(1, 2 * len(pts) + 1):
        e = excitation(q)
        if e is None:
            continue
        c, r = e
        dr = r - ep[1]
        phase = f"*exp(-j*2*pi*Freq/299792458*({dr:.6g}))" if abs(dr) > 1e-12 else ""
        terms.append(f"S({port},{q})*{c}{phase}")
    return f"({'+'.join(terms)})/{ep[0]}"
