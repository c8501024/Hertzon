"""Couplers and hybrids of the design wizard."""
from __future__ import annotations

import itertools
import math

from .. import circuit as CK
from .. import schema
from ..microstrip import C0
from .base import (
    AVAILABLE,
    Field,
    Structure,
    Substrate,
    Synthesis,
    Variable,
    band,
    goal,
    new_circuit,
    substrate_part,
)
from .circuits import Schematic


class Branchline(Structure):
    """90 degree hybrid: a square of four quarter-wave lines. Port 1 in, 2 through (along the series arm),
    3 coupled (diagonal), 4 isolated."""
    key = "branchline"
    title = "Branchline coupler"
    category = "coupler"
    description = "90 degree hybrid, 3 dB or unequal split"
    use = "Balanced amplifiers, IQ modulators, Butler matrices"
    status = AVAILABLE
    ports = 4
    fields = (
        Field("f0", "Centre frequency", 2.45, "GHz", 0.05, 100),
        Field("c", "Coupling", 3.0, "dB", 1.5, 10, 2, help="Power to the coupled port 3 below the input"),
        Field("z0", "Port impedance", 50.0, "ohm", 5, 300, 1),
        Field("bw", "Bandwidth", 10.0, "%", 1, 40, 1),
        Field("rl", "Return loss and isolation", 20.0, "dB", 6, 50, 1),
        Field("tol", "Amplitude tolerance", 0.5, "dB", 0.05, 3, 2),
        Field("ptol", "Phase tolerance", 5.0, "deg", 0.5, 30, 1),
    )

    def default_name(self, spec: dict) -> str:
        return f"Branchline_{spec['f0']:g}GHz"

    @staticmethod
    def impedances(z0: float, c_db: float) -> tuple[float, float]:
        """(series arm, shunt arm) impedances for the coupling c_db: k = 10^(-C/20) the coupled voltage,
        Z_series = Z0 sqrt(1 - k^2), Z_shunt = Z_series / k (Pozar 7.5, generalized)."""
        k = 10 ** (-c_db / 20)
        zs = z0 * math.sqrt(1 - k * k)
        return zs, zs / k

    def synthesis(self, spec: dict, sub: Substrate) -> Synthesis:
        f0 = spec["f0"]
        zs, zp = self.impedances(spec["z0"], spec["c"])
        ws, wp, wf = sub.width(zs, f0), sub.width(zp, f0), sub.width(spec["z0"], f0)
        # the lines meet at tees: the electrical length runs from tee centre to tee centre, so each line is
        # shorter by the width of the crossing arm (half of it at each end)
        ls = sub.lambda_g(ws, f0) / 4 - wp
        lp = sub.lambda_g(wp, f0) / 4 - ws
        syn = Synthesis([
            Variable("Ws", ws, f"series arm: width, {zs:.1f} ohm"),
            Variable("Ls", ls, "series arm: length, lambda_g/4 between tee centres"),
            Variable("Wp", wp, f"shunt arm: width, {zp:.1f} ohm"),
            Variable("Lp", lp, "shunt arm: length, lambda_g/4 between tee centres"),
            Variable("Wf", wf, f"feed width, {spec['z0']:g} ohm", include=False),
            Variable("lf", max(sub.lambda_g(wf, f0) / 8, 2 * sub.h), "feed line length", include=False),
        ])
        syn.note = (f"k = 10^(-C/20) = {10 ** (-spec['c'] / 20):.4f}: series arms Z0 sqrt(1-k^2) = {zs:.1f} ohm, "
                    f"shunt arms Z_series/k = {zp:.1f} ohm, a quarter guided wavelength each between the tee "
                    "centres. Port 1 in, 2 through, 3 coupled, 4 isolated.")
        if ls <= 0 or lp <= 0:
            syn.warnings.append("The lines are too wide for their length: use a thinner substrate")
        return syn

    def circuit(self, spec: dict, sub: Substrate, syn: Synthesis, name: str):
        from ..circuit import AUTO
        d = new_circuit(name, sub, syn)
        d.settings[AUTO] = "False"             # the four tees are explicit parts
        s = Schematic()
        s.parts.append(substrate_part(sub, -260, -120))
        sp = {"Subst": "Sub1"}
        # corners: 1 top left, 2 top right, 3 bottom right, 4 bottom left; the branch (pin 3) of a tee points to
        # the shunt arm: down for the top tees, up for the mirrored bottom ones
        x0, x1, y0, y1 = 0, 300, 0, 300
        tees = {1: s.add("T1", "MTEE", x0, y0, 0, False, **sp, W1="Wf", W2="Ws", W3="Wp"),
                2: s.add("T2", "MTEE", x1, y0, 0, False, **sp, W1="Ws", W2="Wf", W3="Wp"),
                3: s.add("T3", "MTEE", x1, y1, 0, True, **sp, W1="Ws", W2="Wf", W3="Wp"),
                4: s.add("T4", "MTEE", x0, y1, 0, True, **sp, W1="Wf", W2="Ws", W3="Wp")}
        top = s.add("MS_top", "MLIN", (x0 + x1) // 2, y0, 0, **sp, W="Ws", L="Ls")
        bot = s.add("MS_bot", "MLIN", (x0 + x1) // 2, y1, 0, **sp, W="Ws", L="Ls")
        left = s.add("MS_left", "MLIN", x0, (y0 + y1) // 2, 90, **sp, W="Wp", L="Lp")
        right = s.add("MS_right", "MLIN", x1, (y0 + y1) // 2, 90, **sp, W="Wp", L="Lp")
        s.net("a", s.pin(tees[1], 1), s.pin(top, "left"))
        s.net("b", s.pin(top, "right"), s.pin(tees[2], 0))
        s.net("c", s.pin(tees[4], 1), s.pin(bot, "left"))
        s.net("d", s.pin(bot, "right"), s.pin(tees[3], 0))
        s.net("e", s.pin(tees[1], 2), s.pin(left, "top"))
        s.net("f", s.pin(left, "bottom"), s.pin(tees[4], 2))
        s.net("g", s.pin(tees[2], 2), s.pin(right, "top"))
        s.net("h", s.pin(right, "bottom"), s.pin(tees[3], 2))
        z0 = f"{spec['z0']:g}ohm"
        for num, tee, pin, dx, side in ((1, 1, 0, -110, "left"), (2, 2, 1, 110, "right"),
                                        (3, 3, 1, 110, "right"), (4, 4, 0, -110, "left")):
            t = tees[tee]
            feed = s.add(f"Feed{num}", "MLIN", t.x + dx, t.y, 0, **sp, W="Wf", L="lf")
            s.net(f"t{num}", s.pin(t, pin), s.pin(feed, "right" if side == "left" else "left"))
            s.port(num, z0, s.pin(feed, side), side)
        s.build(d)
        return d

    def goals(self, spec: dict) -> list[dict]:
        a, b = band(spec["f0"], spec["bw"])
        k2 = 10 ** (-spec["c"] / 10)
        thru = 10 * math.log10(1 - k2)
        tol, rl = spec["tol"], spec["rl"]
        return [goal("dB(S(1,1))", a, b, "<=", -rl),
                goal("dB(S(4,1))", a, b, "<=", -rl),
                goal("dB(S(2,1))", a, b, ">=", thru - tol), goal("dB(S(2,1))", a, b, "<=", thru + tol),
                goal("dB(S(3,1))", a, b, ">=", -spec["c"] - tol), goal("dB(S(3,1))", a, b, "<=", -spec["c"] + tol),
                goal("ang_deg(S(3,1)/S(2,1))", a, b, ">=", -90 - spec["ptol"]),
                goal("ang_deg(S(3,1)/S(2,1))", a, b, "<=", -90 + spec["ptol"])]

    def sweep(self, spec: dict) -> tuple[float, float, int]:
        a, b = band(spec["f0"], max(3 * spec["bw"], 40))
        return a, b, 201


ARRANGEMENTS = ("Feeds up and down", "Through line straight", "Ports left and right")
CORNERS = ("Mitered", "Square")
SECTIONS = ("1", "3", "5")
_C45 = 0.7071067811865476


def section_couplings(c0: float, n: int) -> list[float]:
    """Voltage coupling of the sections of a symmetric n-section coupler (n = 1, 3, 5), from the outside to the
    centre, with the coupling c0 at the centre frequency and a maximally flat response there (Pozar 7.6):
    C(theta) = 2 sin(theta) [c1 cos((n-1) theta) + c2 cos((n-3) theta) + ... + c_m / 2], flat at theta = 90 deg."""
    if n == 1:
        return [c0]
    if n == 3:
        return [c0 / 8, 10 * c0 / 8]
    if n == 5:
        return [3 * c0 / 128, 28 * c0 / 128, 178 * c0 / 128]
    raise ValueError("1, 3 or 5 sections")


class CoupledLineCoupler(Structure):
    """Quarter-wave coupled-line directional coupler (Pozar 7.6): Z0e,o = Z0 sqrt((1 +- c) / (1 -+ c)) with
    c = 10^(-C/20). Backward coupling: port 1 in, 2 through, 3 coupled (beside the input), 4 isolated. Three or
    five symmetric sections give a maximally flat coupling over a wider band. The feeds leave up and down, along
    the through line (coupled ports down) or to the left and right at 45 degrees."""
    key = "coupled"
    title = "Coupled-line coupler"
    category = "coupler"
    description = "Quarter-wave directional coupler, 6-25 dB, 1, 3 or 5 sections"
    use = "Power monitoring, sampling ports"
    status = AVAILABLE
    ports = 4
    fields = (
        Field("f0", "Centre frequency", 2.45, "GHz", 0.05, 100),
        Field("c", "Coupling", 15.0, "dB", 6, 30, 2),
        Field("z0", "Port impedance", 50.0, "ohm", 5, 300, 1),
        Field("bw", "Bandwidth", 20.0, "%", 1, 120, 1),
        Field("rl", "Return loss", 20.0, "dB", 6, 50, 1),
        Field("iso", "Isolation", 20.0, "dB", 6, 60, 1, help="Microstrip limits the directivity: the even and odd "
              "modes travel at different speeds"),
        Field("tol", "Coupling tolerance", 0.5, "dB", 0.05, 3, 2),
        Field("n", "Sections", 0, choices=SECTIONS, help="3 or 5 quarter-wave sections, symmetric and maximally "
              "flat: a wider band (the centre section is coupled more tightly than one section alone)"),
        Field("arr", "Ports", 0, choices=ARRANGEMENTS, help="Feeds up and down: 1 and 2 up, 3 and 4 down. Through "
              "line straight: 1 left, 2 right, 3 and 4 down. Ports left and right: 1 and 3 left, 2 and 4 right, "
              "the feeds leave at 45 degrees"),
        Field("corner", "Corners", 0, choices=CORNERS, help="The 90 degree corners of the feeds, mitered or "
              "square; they join the strip and the feed width flush"),
    )

    def default_name(self, spec: dict) -> str:
        n = int(SECTIONS[int(spec.get("n", 0))])
        return f"Coupler_{spec['c']:g}dB_{spec['f0']:g}GHz" + (f"_{n}sec" if n > 1 else "")

    @staticmethod
    def impedances(z0: float, c_db: float) -> tuple[float, float]:
        c = 10 ** (-c_db / 20)
        return z0 * math.sqrt((1 + c) / (1 - c)), z0 * math.sqrt((1 - c) / (1 + c))

    @staticmethod
    def sections(spec: dict) -> list[tuple[str, str, str]]:
        """The variables (width, gap, length) of every section from left to right (symmetric)."""
        n = int(SECTIONS[int(spec.get("n", 0))])
        if n == 1:
            return [("W", "S", "L")]
        half = [(f"W{k}", f"S{k}", f"L{k}") for k in range(1, (n + 1) // 2 + 1)]
        return half + half[-2::-1]

    def synthesis(self, spec: dict, sub: Substrate) -> Synthesis:
        from .filters import coupled_lines
        f0, z0 = spec["f0"], spec["z0"]
        n = int(SECTIONS[int(spec.get("n", 0))])
        c0 = 10 ** (-spec["c"] / 20)
        cs = section_couplings(c0, n)
        if max(cs) >= 0.95:
            raise ValueError(f"{spec['c']:g} dB with {n} sections needs a centre coupling of {max(cs):.2f}: "
                             "use weaker coupling or fewer sections")
        variables, gaps = [], []
        for k, ck in enumerate(cs, 1):
            ze, zo = z0 * math.sqrt((1 + ck) / (1 - ck)), z0 * math.sqrt((1 - ck) / (1 + ck))
            w, s, ee = coupled_lines(sub, ze, zo, f0)
            sfx = "" if n == 1 else str(k)
            where = "" if n == 1 else (" (centre)" if k == len(cs) else " (outer)" if k == 1 else "")
            variables += [
                Variable(f"W{sfx}", w, f"strip width{where}, Z0e/Z0o {ze:.1f}/{zo:.1f} ohm"),
                Variable(f"S{sfx}", s, f"gap{where}"),
                Variable(f"L{sfx}", C0 / (f0 * 1e9) / math.sqrt(ee) * 1e3 / 4,
                         "length, a quarter wavelength of the mean phase constant"),
            ]
            gaps.append(s)
        wf = sub.width(z0, f0)
        variables += [Variable("Wf", wf, f"feed width, {z0:g} ohm", include=False),
                      Variable("lf", max(sub.lambda_g(wf, f0) / 8, 2 * sub.h), "feed line length", include=False)]
        syn = Synthesis(variables)
        if n == 1:
            ze, zo = self.impedances(z0, spec["c"])
            syn.note = f"Coupling {spec['c']:g} dB: Z0e = {ze:.1f} ohm, Z0o = {zo:.1f} ohm, a quarter wavelength long. "
        else:
            syn.note = (f"Coupling {spec['c']:g} dB with {n} symmetric quarter-wave sections, maximally flat: "
                        f"section couplings {', '.join(f'{20 * math.log10(1 / c):.1f}' for c in cs)} dB "
                        "(outer to centre). ")
        syn.note += ("The strip is narrower than the feed: the corners join both widths flush. Port 1 in, "
                     "2 through, 3 coupled, 4 isolated.")
        if min(gaps) < sub.min_feature:
            syn.warnings.append(f"The gap {min(gaps):.3f} mm is below the smallest gap: use weaker coupling, fewer "
                                "sections or a thinner substrate (or a Lange coupler)")
        return syn

    # ---- circuit
    def circuit(self, spec: dict, sub: Substrate, syn: Synthesis, name: str):
        d = new_circuit(name, sub, syn)
        s = Schematic()
        s.parts.append(substrate_part(sub, -260, -200))
        sp = {"Subst": "Sub1"}
        z = f"{spec['z0']:g}ohm"
        arr = int(spec.get("arr", 0))
        corner_type = "MMBEND" if int(spec.get("corner", 0)) == 0 else "MCORN"
        secs = self.sections(spec)
        cls = []
        for k, (w, g, ln) in enumerate(secs):
            cl = s.add(f"CL{k + 1}", "MCLIN", 80 * k, 0, 0, **sp, W=w, S=g, L=ln)
            if cls:
                s.net(f"a{k}", s.pin(cls[-1], 1), s.pin(cl, 0))
                s.net(f"b{k}", s.pin(cls[-1], 3), s.pin(cl, 2))
            cls.append(cl)
        w_end = secs[0][0]
        # (coupled-line part and pin, corner rotation and mirror, vertical direction, port number, side)
        ends = ((cls[0], 0, 90, True, -1, 1, "left"), (cls[-1], 1, 0, True, -1, 2, "right"),
                (cls[0], 2, 270, False, 1, 3, "left"), (cls[-1], 3, 0, False, 1, 4, "right"))
        for cl, pin, rot, mir, sy, num, side in ends:
            px, py = s.pin(cl, pin)
            dx = -30 if side == "left" else 30
            if arr == 2 or (arr == 1 and sy < 0):        # a straight feed along the line
                fx = px + (-40 if side == "left" else 40)
                feed = s.add(f"Feed{num}", "MLIN", fx, py, 0, **sp, W="Wf", L="lf")
                s.net(f"e{num}", (px, py), s.pin(feed, "right" if side == "left" else "left"))
                s.port(num, z, s.pin(feed, side), side)
                continue
            corner = s.add(f"C{num}", corner_type, px + dx, py, rot, mir, **sp, W=w_end)
            # the corner joins the strip and the feed flush: the strip width at the pin to the coupled lines
            to_lines = s.pin(corner, "right" if side == "left" else "left")
            if CK.pins(corner).index(to_lines) == 1:
                corner.props.update(W="Wf", W2=w_end)
            else:
                corner.props.update(W2="Wf")
            feed = s.add(f"Feed{num}", "MLIN", px + dx, py + sy * 70, 90, **sp, W="Wf", L="lf")
            s.net(f"e{num}", (px, py), to_lines)
            s.net(f"f{num}", s.pin(corner, "top" if sy < 0 else "bottom"), s.pin(feed, "bottom" if sy < 0 else "top"))
            s.port(num, z, s.pin(feed, "top" if sy < 0 else "bottom"), side)
        s.build(d)
        if arr == 2:
            d.notes = ("The feeds leave the coupled lines at 45 degrees in the 3D design; the circuit has them as "
                       "straight lines of the same length (the bends are not modelled).")
        return d

    # ---- 3D design
    def design3d(self, project, circuit, spec: dict, sub: Substrate, name: str):
        """The coupled sections symmetric about the x axis from x = 0 to the sum of their lengths, the feeds
        joined flush at the ends (mitered or square corners, straight, or at 45 degrees), each ending on a board
        edge square to it, where a lumped port sits. The variables are the circuit's (same names)."""
        from ..circuit_layout import Pt, const, var
        from ..design import Command, Design, Setup, Sweep
        from ..materials import Material
        d = Design(name=name, units="mm")
        d.variables = dict(circuit.variables)
        d.variables["Margin"] = "5mm"
        d.settings.update(AutoOpen="Auto Open - Filter", FilterAirMargin="10mm", MaterialOverride="True")
        ev = d.evaluator(project)

        def ev_len(text: str) -> float:
            try:
                return ev.length(text)
            except Exception:  # noqa: BLE001
                return 0.0

        arr, mitered = int(spec.get("arr", 0)), int(spec.get("corner", 0)) == 0
        secs = self.sections(spec)
        h = var("h")
        Wf, lf, M = var("Wf"), var("lf"), var("Margin")
        xs = [const(0)]
        for _, _, ln in secs:
            xs.append(xs[-1] + var(ln))
        x_end = {-1: xs[0], 1: xs[-1]}

        def P(x, y):
            return Pt(x, y)

        def mirror(pts):
            return [P(q.x, q.y * -1) for q in pts]

        # the upper strip: along its outer edge from left to right, back along the gap. Where the gap changes
        # between sections, a 45 degree jog (as long as the inner edge moves) takes half its length from each
        # section: the strips of sections with very different gaps would not even touch at a straight step
        syn_vals = {k: ev_len(v) for k, v in circuit.variables.items() if k[:1] in "SW"}
        jog = [const(0)]
        for (_, ga, _), (_, gb, _) in itertools.pairwise(secs):
            sign = 1 if syn_vals.get(ga, 0) >= syn_vals.get(gb, 0) else -1
            jog.append((var(ga) - var(gb)) * (0.5 * sign))
        jog.append(const(0))
        top, bot = [], []
        for k, (w, g, _) in enumerate(secs):
            yi, yo = var(g) * 0.5, var(g) * 0.5 + var(w)
            a, b = xs[k] + jog[k] * 0.5, xs[k + 1] - jog[k + 1] * 0.5
            top += [P(a, yo), P(b, yo)]
            bot += [P(a, yi), P(b, yi)]
        upper = top + bot[::-1]
        polys = [("Strip_A", upper), ("Strip_B", mirror(upper))]
        w1, s1 = var(secs[0][0]), var(secs[0][1])
        inner, outer = s1 * 0.5, s1 * 0.5 + w1
        ports = []                       # (number, centre of the port edge, direction out of the board)
        names = {(-1, 1): 1, (1, 1): 2, (-1, -1): 3, (1, -1): 4}
        for (sx, sy), num in names.items():
            xe = x_end[sx]
            if arr == 2:                 # at 45 degrees: a chamfered join, a diagonal and a horizontal piece
                o = P(xe, outer * sy)
                ux, uy = sx * _C45, sy * _C45                   # along the diagonal
                nx, ny = sx * _C45, -sy * _C45                  # across it, towards the gap
                a_in = P(o.x + Wf * nx, o.y + Wf * ny)
                ld = lf * 0.5
                cd = P(o.x + Wf * (0.5 * nx) + ld * ux, o.y + Wf * (0.5 * ny) + ld * uy)
                end_out = P(cd.x - Wf * (0.5 * nx), cd.y - Wf * (0.5 * ny))
                end_in = P(cd.x + Wf * (0.5 * nx), cd.y + Wf * (0.5 * ny))
                xp = cd.x + lf * (0.5 * sx)
                polys.append((f"Join{num}", [P(xe, inner * sy), o, a_in]))
                polys.append((f"Diag{num}", [o, end_out, end_in, a_in]))
                polys.append((f"Bend{num}", [cd, end_out, P(cd.x, cd.y + Wf * (0.5 * sy))]))
                polys.append((f"Feed{num}", [P(cd.x, cd.y - Wf * 0.5), P(xp, cd.y - Wf * 0.5),
                                             P(xp, cd.y + Wf * 0.5), P(cd.x, cd.y + Wf * 0.5)]))
                ports.append((num, P(xp, cd.y), (sx, 0)))
            elif arr == 1 and sy > 0:    # the through line: straight feeds of the feed width
                yc = (inner + outer) * 0.5
                xp = xe + lf * sx
                polys.append((f"Feed{num}", [P(xe, yc - Wf * 0.5), P(xp, yc - Wf * 0.5), P(xp, yc + Wf * 0.5),
                                             P(xe, yc + Wf * 0.5)]))
                ports.append((num, P(xp, yc), (sx, 0)))
            else:                        # a corner of the feed by the strip width, then the feed away from the gap
                xc = xe + Wf * sx
                yp = (outer + lf) * sy
                if mitered:              # the triangle on the inside of the corner
                    polys.append((f"C{num}", [P(xe, outer * sy), P(xe, inner * sy), P(xc, outer * sy)]))
                else:
                    polys.append((f"C{num}", [P(xe, inner * sy), P(xc, inner * sy), P(xc, outer * sy),
                                              P(xe, outer * sy)]))
                polys.append((f"Feed{num}", [P(xe, outer * sy), P(xc, outer * sy), P(xc, yp), P(xe, yp)]))
                ports.append((num, P((xe + xc) * 0.5, yp), (0, sy)))

        # the board: to the ports, a margin where no port sits
        def num(q) -> float:
            return q.num({k: ev.length(d.variables[k]) if k else 0 for k in q})

        left = [q for n_, q, dd in ports if dd == (-1, 0)]
        right = [q for n_, q, dd in ports if dd == (1, 0)]
        ups = [q for n_, q, dd in ports if dd == (0, 1)]
        downs = [q for n_, q, dd in ports if dd == (0, -1)]
        allx = [q.x for _, poly in polys for q in poly]
        ally = [q.y for _, poly in polys for q in poly]
        x0 = left[0].x if left else min(allx, key=num) - M
        x1 = right[0].x if right else max(allx, key=num) + M
        y1 = ups[0].y if ups else max(ally, key=num) + M
        y0 = downs[0].y if downs else min(ally, key=num) - M
        mat = f"Sub1_Er{sub.er:g}"
        outline = [P(x0, y0), P(x1, y0), P(x1, y1), P(x0, y1)]
        pts = ";".join(f"{q.x.text()},{q.y.text()},0" for q in outline)
        board = d.add_object("CreatePolyline", name="Substrate", material=mat, Points=pts, Closed="True",
                             Covered="True")
        board.history.append(Command.new("SweepAlongVector", Vector="0,0,h"))
        gnd = d.add_object("CreatePolyline", name="Ground", Points=pts, Closed="True", Covered="True")

        def area(poly):
            v = [(num(q.x), num(q.y)) for q in poly]
            return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(v, v[1:] + v[:1]))

        objs = []
        for nm, poly in polys:
            if area(poly) < 0:           # counter-clockwise: the normal points up
                poly = poly[::-1]
            objs.append(d.add_object("CreatePolyline", name=nm, Points=";".join(
                f"{q.x.text()},{q.y.text()},{h.text()}" for q in poly), Closed="True", Covered="True"))
        traces = []
        for k, sy in ((0, 1), (1, -1)):  # one conductor per strip with its feeds
            o = objs[k]
            for other, (nm, _) in zip(objs[2:], polys[2:]):
                n_ = int("".join(ch for ch in nm if ch.isdigit()))
                if (n_ in (1, 2)) == (sy > 0):
                    o.history.append(Command.new("Unite", Tools=other.name, KeepOriginals="False"))
                    other.consumed_by = o.name
            traces.append(o.name)
        for n_, q, dd in sorted(ports, key=lambda p_: p_[0]):
            across = (0, 1) if dd[0] else (1, 0)
            a = P(q.x - Wf * (0.5 * across[0]), q.y - Wf * (0.5 * across[1]))
            b = P(q.x + Wf * (0.5 * across[0]), q.y + Wf * (0.5 * across[1]))
            o = d.add_object("CreatePolyline", name=f"Port{n_}", Closed="True", Covered="True",
                             Points=f"{a.x.text()},{a.y.text()},0;{b.x.text()},{b.y.text()},0;"
                                    f"{b.x.text()},{b.y.text()},h;{a.x.text()},{a.y.text()},h")
            xy = f"{q.x.text()},{q.y.text()}"
            _assign(d.excitations, schema.EXCITATIONS, "Lumped Port", str(n_), [o.name], PortNumber=str(n_),
                    Impedance=f"{spec['z0']:g}ohm", IntegrationLine=f"{xy},0;{xy},h")
        cu = {"UseMaterial": "False", "Conductivity": f"{sub.sigma:g}", "UseThickness": "True", "Thickness": "t_cu",
              "TwoSided": "True"}
        _assign(d.boundaries, schema.BOUNDARIES, "Finite Conductivity", "Copper_Traces", traces, **cu)
        _assign(d.boundaries, schema.BOUNDARIES, "Finite Conductivity", "Copper_Ground", [gnd.name], **cu)
        gaps = sorted({g for _, g, _ in secs})
        _assign(d.mesh_ops, schema.MESH_OPS, "Length Based On Selection", "Length_Traces", traces,
                MaxLength=gaps[0] if len(gaps) == 1 else f"min({', '.join(gaps)})")
        st = Setup("Setup1")
        st.props.update(MaximumPasses="10", MaximumDeltaS="0.02")
        st.sweeps.append(Sweep("Sweep"))
        d.setups.append(st)
        if not any(m.name == mat for m in project.materials):
            project.materials.append(Material(mat, permittivity=f"{sub.er:g}", loss_tangent=f"{sub.tand:g}",
                                              color="#2e7d32", description=f"Substrate of {circuit.name}"))
        return d, []

    def goals(self, spec: dict) -> list[dict]:
        a, b = band(spec["f0"], spec["bw"])
        tol = spec["tol"]
        return [goal("dB(S(1,1))", a, b, "<=", -spec["rl"]),
                goal("dB(S(4,1))", a, b, "<=", -spec["iso"]),
                goal("dB(S(3,1))", a, b, ">=", -spec["c"] - tol), goal("dB(S(3,1))", a, b, "<=", -spec["c"] + tol)]

    def sweep(self, spec: dict) -> tuple[float, float, int]:
        a, b = band(spec["f0"], max(3 * spec["bw"], 60))
        return max(a, 0.05 * spec["f0"]), b, 201


class RatRace(Structure):
    """180 degree hybrid (Pozar 7.8): a ring of Z0 sqrt(2), 1.5 guided wavelengths around. Going round: port 2,
    port 1, port 3 and port 4 a quarter wave apart, three quarters from 4 back to 2. Port 1 splits in phase to
    2 and 3, port 4 is isolated (the difference port). The ring is drawn as a ring in 3D (no curved line part in
    the circuit: its lines are the arc lengths between the tees)."""
    key = "ratrace"
    title = "Rat-race coupler"
    category = "coupler"
    description = "180 degree hybrid, 1.5 wavelength ring"
    use = "Balanced mixers, sum and difference networks"
    status = AVAILABLE
    ports = 4
    fields = (
        Field("f0", "Centre frequency", 2.45, "GHz", 0.05, 60),
        Field("z0", "Port impedance", 50.0, "ohm", 5, 300, 1),
        Field("bw", "Bandwidth", 10.0, "%", 1, 40, 1),
        Field("rl", "Return loss and isolation", 20.0, "dB", 6, 50, 1),
        Field("tol", "Amplitude tolerance", 0.5, "dB", 0.05, 3, 2, help="Around -3.01 dB, the losses included"),
    )
    # angles of the ports on the ring (degrees), as on the usual boards: 2 left, 1 and 3 below (60 degrees = a
    # quarter wave apart), 4 right; the three-quarter-wave arc from 4 back to 2 runs over the top
    ANGLES = {2: 180, 1: 240, 3: 300, 4: 0}

    def default_name(self, spec: dict) -> str:
        return f"RatRace_{spec['f0']:g}GHz"

    def synthesis(self, spec: dict, sub: Substrate) -> Synthesis:
        f0, z0 = spec["f0"], spec["z0"]
        zr = z0 * math.sqrt(2)
        wr, wf = sub.width(zr, f0), sub.width(z0, f0)
        rm = 3 * sub.lambda_g(wr, f0) / (4 * math.pi)
        syn = Synthesis([
            Variable("Wr", wr, f"ring width, {zr:.1f} ohm"),
            Variable("Rm", rm, "mean ring radius: 1.5 lambda_g around"),
            Variable("Wf", wf, f"feed width, {z0:g} ohm", include=False),
            Variable("lf", max(sub.lambda_g(wf, f0) / 8, 2 * sub.h), "feed line length beyond the ring",
                     include=False),
        ])
        syn.note = (f"Ring of Z0 sqrt(2) = {zr:.1f} ohm and 1.5 guided wavelengths, mean radius {rm:.2f} mm: port 1 "
                    "(lower left) splits in phase to 2 and 3 (a quarter wave on either side), port 4 (right) is "
                    f"isolated. The four {z0:g} ohm feeds leave the ring radially, 60 degrees apart, and end at "
                    "the board edges for the connectors.")
        if wr > rm / 3:
            syn.warnings.append("The ring is wide for its radius: use a thinner substrate")
        return syn

    def circuit(self, spec: dict, sub: Substrate, syn: Synthesis, name: str):
        from ..circuit import AUTO
        d = new_circuit(name, sub, syn)
        d.settings[AUTO] = "False"
        s = Schematic()
        s.parts.append(substrate_part(sub, -300, -200))
        sp = {"Subst": "Sub1"}
        tw = {"W1": "Wr", "W2": "Wr", "W3": "Wf"}
        # top row 2 - 1 - 3 with the feeds up, 4 at the lower right with its feed down
        t = {2: s.add("T2", "MTEE", 0, 0, 0, True, **sp, **tw), 1: s.add("T1", "MTEE", 200, 0, 0, True, **sp, **tw),
             3: s.add("T3", "MTEE", 400, 0, 0, True, **sp, **tw), 4: s.add("T4", "MTEE", 400, 300, 0, False, **sp, **tw)}
        quarter = "Rm*pi/3 - Wf"                 # arc between tee centres less half a tee at each end
        a = s.add("MS21", "MLIN", 100, 0, 0, **sp, W="Wr", L=quarter)
        b = s.add("MS13", "MLIN", 300, 0, 0, **sp, W="Wr", L=quarter)
        c = s.add("MS34", "MLIN", 500, 150, 90, **sp, W="Wr", L=quarter)
        e = s.add("MS4a", "MLIN", 200, 300, 0, **sp, W="Wr", L="Rm*pi/2 - Wf/2")
        g = s.add("MS4b", "MLIN", -100, 150, 90, **sp, W="Wr", L="Rm*pi/2 - Wf/2")
        s.net("n21", s.pin(t[2], 1), s.pin(a, "left"))
        s.net("n12", s.pin(a, "right"), s.pin(t[1], 0))
        s.net("n13", s.pin(t[1], 1), s.pin(b, "left"))
        s.net("n31", s.pin(b, "right"), s.pin(t[3], 0))
        s.net("n34", s.pin(t[3], 1), s.pin(c, "top"))
        s.net("n43", s.pin(c, "bottom"), s.pin(t[4], 1))
        s.net("n4a", s.pin(t[4], 0), s.pin(e, "right"))
        s.net("nab", s.pin(e, "left"), s.pin(g, "bottom"))
        s.net("n2b", s.pin(g, "top"), s.pin(t[2], 0))
        z0 = f"{spec['z0']:g}ohm"
        for n in (2, 1, 3, 4):
            up = n != 4
            tee = t[n]
            feed = s.add(f"Feed{n}", "MLIN", tee.x, tee.y + (-110 if up else 110), 90, **sp, W="Wf", L="lf")
            s.net(f"f{n}", s.pin(tee, 2), s.pin(feed, "bottom" if up else "top"))
            s.port(n, z0, s.pin(feed, "top" if up else "bottom"), "left" if n == 2 else "right")
        s.build(d)
        return d

    def design3d(self, project, circuit, spec: dict, sub: Substrate, name: str):
        """The ring as an annulus with four short feeds leaving it radially (ports 2, 1, 3, 4 at 180, 240, 300 and
        0 degrees), each ending on a board edge square to it, where a lumped port sits (the connector). The board
        follows the feeds: straight sides at 2 and 4, two chamfers at 1 and 3, a flat bottom between them. The
        variables are the circuit's (same names), so multi-fidelity needs no mapping."""
        from ..design import Command, Design, Setup, Sweep
        from ..materials import Material
        d = Design(name=name, units="mm")
        d.variables = dict(circuit.variables)
        # Rp: distance of the ports (board edges) from the centre; Yt: top edge; Sb: board beyond the chamfer feeds
        d.variables.update(Rp="Rm + Wr/2 + lf", Yt="Rm + Wr/2 + lf", Sb="min(Wf/2 + lf/2, 0.5*Rp)")
        d.settings.update(AutoOpen="Auto Open - Filter", FilterAirMargin="10mm", MaterialOverride="True")
        mat = f"Sub1_Er{sub.er:g}"
        c30, s30 = "0.866025404", "0.577350269"
        outline = ["-Rp,Yt", f"-Rp,-{s30}*Rp", f"-0.5*Rp + {c30}*Sb,-{c30}*Rp - 0.5*Sb",
                   f"0.5*Rp - {c30}*Sb,-{c30}*Rp - 0.5*Sb", f"Rp,-{s30}*Rp", "Rp,Yt"]
        board = d.add_object("CreatePolyline", name="Substrate", material=mat,
                             Points=";".join(f"{q},0" for q in outline), Closed="True", Covered="True")
        board.history.append(Command.new("SweepAlongVector", Vector="0,0,h"))
        gnd = d.add_object("CreatePolyline", name="Ground", Points=";".join(f"{q},0" for q in outline),
                           Closed="True", Covered="True")
        ring = d.add_object("CreateCircle", name="Ring", CenterPosition="0,0,h", Axis="Z", Radius="Rm + Wr/2",
                            NumberOfSegments="0")
        hole = d.add_object("CreateCircle", name="RingHole", CenterPosition="0,0,h", Axis="Z", Radius="Rm - Wr/2",
                            NumberOfSegments="0")
        ring.history.append(Command.new("Subtract", Tools=hole.name))
        hole.consumed_by = ring.name
        ports = []
        for n, ang in self.ANGLES.items():
            at = _turned(ang)
            # from the ring's centre line out to the port, Wf wide
            f = d.add_object("CreatePolyline", name=f"Feed{n}", Closed="True", Covered="True",
                             Points=";".join(f"{at(r, t)},h" for r, t in (("Rm", "-Wf/2"), ("Rp", "-Wf/2"),
                                                                         ("Rp", "Wf/2"), ("Rm", "Wf/2"))))
            ring.history.append(Command.new("Unite", Tools=f.name))
            f.consumed_by = ring.name
            # the port: an upright sheet across the feed's end, from the ground to the trace
            o = d.add_object("CreatePolyline", name=f"Port{n}", Closed="True", Covered="True",
                             Points=f"{at('Rp', '-Wf/2')},0;{at('Rp', 'Wf/2')},0;{at('Rp', 'Wf/2')},h;"
                                    f"{at('Rp', '-Wf/2')},h")
            ports.append((n, o, at("Rp", "0")))
        cu = {"UseMaterial": "False", "Conductivity": f"{sub.sigma:g}", "UseThickness": "True", "Thickness": "t_cu",
              "TwoSided": "True"}
        _assign(d.boundaries, schema.BOUNDARIES, "Finite Conductivity", "Copper_Traces", [ring.name], **cu)
        _assign(d.boundaries, schema.BOUNDARIES, "Finite Conductivity", "Copper_Ground", [gnd.name], **cu)
        for n, o, xy in sorted(ports, key=lambda q: q[0]):
            _assign(d.excitations, schema.EXCITATIONS, "Lumped Port", str(n), [o.name], PortNumber=str(n),
                    Impedance=f"{spec['z0']:g}ohm", IntegrationLine=f"{xy},0;{xy},h")
        _assign(d.mesh_ops, schema.MESH_OPS, "Length Based On Selection", "Length_Traces", [ring.name],
                MaxLength="0.5*min(Wr, Wf)")
        st = Setup("Setup1")
        st.props.update(MaximumPasses="10", MaximumDeltaS="0.02")
        st.sweeps.append(Sweep("Sweep"))
        d.setups.append(st)
        if not any(m.name == mat for m in project.materials):
            project.materials.append(Material(mat, permittivity=f"{sub.er:g}", loss_tangent=f"{sub.tand:g}",
                                              color="#2e7d32", description=f"Substrate of {circuit.name}"))
        return d, []

    def goals(self, spec: dict) -> list[dict]:
        a, b = band(spec["f0"], spec["bw"])
        tol, rl, p = spec["tol"], spec["rl"], -3.0103
        return [goal("dB(S(1,1))", a, b, "<=", -rl), goal("dB(S(4,4))", a, b, "<=", -rl),
                goal("dB(S(4,1))", a, b, "<=", -rl),
                goal("dB(S(2,1))", a, b, ">=", p - tol), goal("dB(S(2,1))", a, b, "<=", p + tol),
                goal("dB(S(3,1))", a, b, ">=", p - tol), goal("dB(S(3,1))", a, b, "<=", p + tol)]

    def sweep(self, spec: dict) -> tuple[float, float, int]:
        a, b = band(spec["f0"], max(3 * spec["bw"], 40))
        return a, b, 201

    def adapt(self, spec: dict) -> float | None:
        return spec["f0"]


def _turned(deg: float):
    """Point (r along, t across) of a direction ``deg`` degrees from +x, as an "x,y" expression text."""
    c, s = round(math.cos(math.radians(deg)), 9), round(math.sin(math.radians(deg)), 9)

    def term(k: float, v: str) -> str:
        if k == 0 or v == "0":
            return ""
        return f"({v})" if k == 1 else f"-({v})" if k == -1 else f"{k:.9g}*({v})"

    def join(*parts: str) -> str:
        out = ""
        for q in parts:
            if q:
                out += q if not out or q.startswith("-") else "+" + q
        return out or "0"

    return lambda r, t: f"{join(term(c, r), term(-s, t))},{join(term(s, r), term(c, t))}"


def _assign(lst, table, kind, name, objects, **props):
    from ..design import Assignment
    p = schema.defaults(table[kind])
    p.update(props)
    lst.append(Assignment(name, kind, p, objects=list(objects)))
