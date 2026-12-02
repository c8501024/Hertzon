"""Feed networks of the design wizard."""
from __future__ import annotations

import math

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

OUTPUTS = ("2", "4", "8", "16", "32", "64")
TAPERS = ("Uniform", "Taylor", "Chebyshev")
JUNCTIONS = ("T-junction", "Wilkinson")


def amplitudes(n: int, taper: str, sll: float) -> list[float]:
    """Relative amplitudes of the n elements (left to right, the largest 1): uniform, Taylor (nbar from the side lobe
    level, at least 2, sampled at the element positions) or Dolph-Chebyshev with side lobes sll dB down."""
    if taper == "Uniform" or n < 3:
        return [1.0] * n
    from scipy.signal.windows import chebwin, taylor
    if taper == "Taylor":
        a_ = math.acosh(10 ** (sll / 20)) / math.pi
        nbar = max(2, min(n // 2, math.ceil(2 * a_ * a_ + 0.5)))
        w = taylor(n, nbar=nbar, sll=sll, norm=False)
    else:
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            w = chebwin(n, at=sll)
    return [float(v / max(w)) for v in w]


class CorporateFeed(Structure):
    """Corporate (parallel) feed 1:N, N = 2, 4, ..., 64: a binary tree of T-junctions with equal paths, so every
    output gets the same amplitude and phase. Each tee splits into two port-impedance lines (Z0 / 2 in parallel);
    a quarter-wave transformer of Z0 / sqrt(2) in its stem brings that back to Z0. The arms of a tee run sideways
    to mitered bends and up to the next tee; the outputs lie in a row at the element spacing, all pointing up
    (where the elements attach), the input below the middle. All tees of one level share their transformer, so
    the tree stays symmetric while it is optimized."""
    key = "corporate"
    title = "Corporate feed 1:N"
    category = "feed"
    description = "Equal phase tree of T-junctions for patch arrays"
    use = "Feeding 2-64 elements of an array in phase"
    status = AVAILABLE
    ports = 5
    fields = (
        Field("f0", "Centre frequency", 2.45, "GHz", 0.05, 100),
        Field("n", "Outputs", 1, choices=OUTPUTS, help="Number of outputs (elements): 2 to 64. From 32 on the 3D design of the whole tree is too large for a full-wave solve on a usual computer: optimize the circuit"),
        Field("d", "Element spacing", 0.7, "lambda", 0.3, 3, 3,
              help="Distance of neighbouring outputs in free-space wavelengths at the centre frequency"),
        Field("junction", "Junction", 0, choices=JUNCTIONS,
              help="T-junction: lossless, the outputs are not isolated. Wilkinson: each split is a Wilkinson divider "
                   "with a resistor of 2 Z0 (a lumped sheet in 3D): matched, isolated outputs"),
        Field("taper", "Amplitude taper", 0, choices=TAPERS,
              help="Uniform: all outputs equal. Taylor or Chebyshev: the outputs fall off towards the edges for side "
                   "lobes the given level below the main beam; the tees split unequally"),
        Field("sll", "Side lobe level", 25.0, "dB", 13.5, 40, 1, help="Taylor or Chebyshev taper"),
        Field("z0", "Port impedance", 50.0, "ohm", 5, 300, 1),
        Field("bw", "Bandwidth", 10.0, "%", 1, 60, 1),
        Field("rl", "Return loss at the input", 20.0, "dB", 6, 50, 1),
        Field("tol", "Amplitude balance", 0.5, "dB", 0.05, 3, 2,
              help="Largest difference of any output from output 1 (port 2)"),
        Field("iso", "Isolation of neighbouring outputs", 20.0, "dB", 6, 50, 1, help="Wilkinson junctions"),
        Field("ptol", "Phase balance", 5.0, "deg", 0.5, 45, 1,
              help="Largest phase difference of any output from output 1 (port 2)"),
    )

    @staticmethod
    def count(spec: dict) -> int:
        return int(OUTPUTS[int(spec.get("n", 1))])

    @staticmethod
    def levels(spec: dict) -> int:
        return round(math.log2(CorporateFeed.count(spec)))

    def default_name(self, spec: dict) -> str:
        t = self.taper(spec)
        tag = ("_Wilkinson" if self.wilkinson(spec) else "") + ("" if t == "Uniform" else f"_{t}{spec['sll']:g}dB")
        return f"CorporateFeed{self.count(spec)}{tag}_{spec['f0']:g}GHz"

    @staticmethod
    def taper(spec: dict) -> str:
        return TAPERS[int(spec.get("taper", 0))]

    def weights(self, spec: dict) -> list[float]:
        return amplitudes(self.count(spec), self.taper(spec), spec.get("sll", 25.0))

    def plan(self, spec: dict) -> dict:
        """The tees by (level, index from the left): the power to the left and right half of the outputs below it,
        and the names of the quarter-wave transformers at the start of its arms (None: the arm is a plain line,
        an equal split). A tee and its mirror image share their names: 'o' the outer arm, 'i' the inner one."""
        n, levels = self.count(spec), self.levels(spec)
        a = self.weights(spec)
        out = {}
        for lv in range(1, levels + 1):
            tees = 2 ** (lv - 1)
            b = n // tees
            for k in range(tees):
                pl = sum(v * v for v in a[k * b:k * b + b // 2])
                pr = sum(v * v for v in a[k * b + b // 2:(k + 1) * b])
                km = tees - 1 - k
                arms = [None, None]
                if abs(pl - pr) > 1e-9 * (pl + pr):
                    u = f"{lv}_{min(k, km) + 1}"
                    outer, inner = (f"Wo{u}", f"Lo{u}"), (f"Wi{u}", f"Li{u}")
                    arms = [outer, inner] if k < km else [inner, outer]
                out[(lv, k)] = {"p": (pl, pr), "arms": arms}
        return out

    def spacing(self, spec: dict) -> float:
        """Element spacing in mm."""
        return spec["d"] * 299.792458 / spec["f0"]

    @staticmethod
    def wilkinson(spec: dict) -> bool:
        return JUNCTIONS[int(spec.get("junction", 0))] == "Wilkinson"

    def synthesis(self, spec: dict, sub: Substrate) -> Synthesis:
        if self.wilkinson(spec):
            return self._synthesis_wilkinson(spec, sub)
        f0, z0 = spec["f0"], spec["z0"]
        n, levels = self.count(spec), self.levels(spec)
        zq = z0 / math.sqrt(2)
        wf, wq = sub.width(z0, f0), sub.width(zq, f0)
        lq = sub.lambda_g(wq, f0) / 4
        d = self.spacing(spec)
        syn = Synthesis()
        for lv in range(1, levels + 1):
            # the transformer runs from the bend (or the input line) below to the tee: the tee takes half its
            # width of the arms (Wf / 2) off the quarter wave
            syn.variables.append(Variable(f"Wq{lv}", wq, f"transformer of the level {lv} tee{'s' if lv > 1 else ''}: "
                                                         f"width, {zq:.1f} ohm"))
            syn.variables.append(Variable(f"Lq{lv}", lq - wf / 2, f"transformer of level {lv}: length, lambda_g/4 "
                                                                  "to the tee centre"))
        z_j = z0 / 2
        seen = set()
        for (lv, _k), t in sorted(self.plan(spec).items()):
            m = 2 ** (self.levels(spec) - lv) / 2
            for arm, p in zip(t["arms"], t["p"]):
                if arm is None or arm[0] in seen:
                    continue
                seen.add(arm[0])
                zt = math.sqrt(z_j * sum(t["p"]) / p * z0)
                wt = sub.width(zt, f0)
                lt = sub.lambda_g(wt, f0) / 4
                side = "outer" if arm[0].startswith("Wo") else "inner"
                syn.variables.append(Variable(arm[0], wt, f"{side} arm of the level {lv} tees: transformer width, "
                                                          f"{zt:.1f} ohm"))
                syn.variables.append(Variable(arm[1], lt, f"{side} arm of the level {lv} tees: transformer length, "
                                                          "lambda_g/4"))
                if not 20 <= zt <= 130:
                    syn.warnings.append(f"Arm transformer of {zt:.0f} ohm at level {lv}: hard to make; use a higher "
                                        "side lobe level")
                if m * d - wq / 2 - wf / 2 - lt < 2 * sub.min_feature:
                    syn.warnings.append(f"The arms of level {lv} are too short for their transformers: use a larger "
                                        "element spacing")
        syn.variables += [
            Variable("d", d, f"element spacing, {spec['d']:g} free-space wavelengths", include=False),
            Variable("Wf", wf, f"line width, {z0:g} ohm", include=False),
            Variable("lf", max(sub.lambda_g(wf, f0) / 8, 2 * sub.h), "input and output line length", include=False),
            Variable("Lr", max(sub.lambda_g(wf, f0) / 16, 2 * wf, 2 * sub.h),
                     "riser from a bend to the next transformer", include=False),
        ]
        syn.note = (f"{n} outputs, {levels} level{'s' if levels > 1 else ''} of T-junctions: each tee splits into two "
                    f"{z0:g} ohm arms ({z0 / 2:g} ohm in parallel), a quarter-wave transformer of Z0/sqrt(2) = "
                    f"{zq:.1f} ohm in its stem brings that to {z0:g} ohm. Equal paths: all outputs in phase. Spacing "
                    f"{d:.2f} mm. Port 1 in (bottom centre), ports 2 to {n + 1} out (top, left to right). The outputs "
                    "are not isolated from each other (no resistors).")
        if self.taper(spec) != "Uniform":
            a = self.weights(spec)
            syn.note += (f" {self.taper(spec)} taper for {spec['sll']:g} dB side lobes, amplitudes from the edge to "
                         f"the centre: {', '.join(f'{v:.3f}' for v in a[:max(1, n // 2)])}. A tee splits the power of "
                         "its two halves: its arms start with quarter-wave transformers from sqrt(Z0/2 P/P_arm Z0) "
                         "to Z0.")
        if n >= 32:
            syn.warnings.append(f"{n} outputs: the 3D design spans about {n * spec['d']:.0f} wavelengths, too large for "
                                "a full-wave solve on a usual computer; optimize the circuit (multi-fidelity off)")
        if d / 2 - wq / 2 - wf / 2 < 2 * sub.min_feature:
            syn.warnings.append("The element spacing is too small for the tees of the last level: use a larger one")
        return syn

    def circuit(self, spec: dict, sub: Substrate, syn: Synthesis, name: str):
        if self.wilkinson(spec):
            return self._circuit_wilkinson(spec, sub, syn, name)
        from ..circuit import AUTO
        n, levels = self.count(spec), self.levels(spec)
        plan = self.plan(spec)
        xs = self.positions(spec, plan)
        d = new_circuit(name, sub, syn, {k: v for k, v in xs.items() if not k.startswith("(")})
        d.settings[AUTO] = "False"
        s = Schematic()
        sp = {"Subst": "Sub1"}
        z = f"{spec['z0']:g}ohm"
        dx, dy = 320, 300                 # schematic grid: outputs dx apart, levels dy apart (y grows down)
        y0 = 0
        s.parts.append(substrate_part(sub, -n * dx // 2 - 200, y0 + 300))
        # input: the line up from port 1, then the transformer of level 1 into the stem of the root tee
        feed = s.add("Feed1", "MLIN", 0, y0 + 230, 90, **sp, W="Wf", L="lf")
        s.port(1, z, s.pin(feed, "bottom"), "right")
        below = s.pin(feed, "top")
        # the tees of a level at their x; the stem of each comes from below (the pin 'below' of its x)
        stems = {0: below}
        ports, risers = [], []
        for lv in range(1, levels + 1):
            y = y0 - (lv - 1) * dy
            half = dx * 2 ** (levels - lv) // 2           # schematic: tee centre to bend centre
            m = 2 ** (levels - lv) / 2                    # the same in element spacings
            nxt = {}
            for k, (x, pin_below) in enumerate(sorted(stems.items())):
                tag = f"{lv}_{k + 1}"
                tr = s.add(f"MSq{tag}", "MLIN", x, y + 130, 90, **sp, W=f"Wq{lv}", L=f"Lq{lv}")
                tee = s.add(f"T{tag}", "MTEE", x, y, 0, False, **sp, W1="Wf", W2="Wf", W3=f"Wq{lv}")
                s.net(f"q{tag}", pin_below, s.pin(tr, "bottom"))
                s.net(f"s{tag}", s.pin(tr, "top"), s.pin(tee, 2))
                for j, sx in enumerate((-1, 1)):
                    trn = plan[(lv, k)]["arms"][j]
                    filler = f"{m:g}*d - Wq{lv}/2 - Wf/2"
                    if xs:
                        # tapered: the tee sits where both paths are electrically equal (see positions)
                        xc, xt = self.xname(lv + 1, 2 * k + j, levels, n), f"X{tag}"
                        filler = f"{xt} - {xc} - Wq{lv}/2 - Wf/2" if sx < 0 else f"{xc} - {xt} - Wq{lv}/2 - Wf/2"
                    if trn is None:
                        arm = s.add(f"MS{tag}_{j + 1}", "MLIN", x + sx * (half // 2 + 15), y, 0, **sp, W="Wf",
                                    L=filler)
                    else:
                        # a quarter-wave transformer from the tee, then the line of Wf to the bend
                        tr_a = s.add(f"MSt{tag}_{j + 1}", "MLIN", x + sx * 80, y, 0, **sp, W=trn[0], L=trn[1])
                        arm = s.add(f"MS{tag}_{j + 1}", "MLIN", x + sx * (half // 2 + 70), y, 0, **sp, W="Wf",
                                    L=f"{filler} - {trn[1]}")
                        s.net(f"t{tag}_{j + 1}", s.pin(tr_a, "left" if sx < 0 else "right"),
                              s.pin(arm, "right" if sx < 0 else "left"))
                        tee.props["W1" if sx < 0 else "W2"] = trn[0]
                        arm_in = tr_a
                    bx = x + sx * half
                    # bend: the arm comes in from the tee side, the line leaves upward
                    bend = s.add(f"B{tag}_{j + 1}", "MMBEND", bx, y, 180 if sx < 0 else 0, sx > 0, **sp, W="Wf")
                    s.net(f"a{tag}_{j + 1}", s.pin(tee, 0 if sx < 0 else 1),
                          s.pin(arm if trn is None else arm_in, "right" if sx < 0 else "left"))
                    s.net(f"b{tag}_{j + 1}", s.pin(arm, "left" if sx < 0 else "right"),
                          s.pin(bend, "right" if sx < 0 else "left"))
                    last = lv == levels
                    up = s.add(f"MSr{tag}_{j + 1}", "MLIN", bx, y - 100, 90, **sp, W="Wf", L="lf" if last else "Lr")
                    s.net(f"u{tag}_{j + 1}", s.pin(bend, "top"), s.pin(up, "bottom"))
                    # a tee is as high as its wider arm: the paths through tees of other widths end lower
                    if last:
                        ports.append((bx, s.pin(up, "top")))
                        risers.append((bx, up))
                    else:
                        nxt[bx] = s.pin(up, "top")
            stems = nxt
        if xs:
            # tapered: each output line makes up its path's height to the highest one, so all end in a row
            for i, (_, up) in enumerate(sorted(risers, key=lambda r: r[0])):
                up.props["L"] = f"lf + Ho{i + 1}"
        for i, (_, at) in enumerate(sorted(ports)):
            s.port(i + 2, z, at, "right")
        s.build(d)
        return d

    # ---- Wilkinson tree
    def _synthesis_wilkinson(self, spec: dict, sub: Substrate) -> Synthesis:
        """Each split a Wilkinson divider standing upright: from the junction the arms of Z0 sqrt(2) go sideways by
        La, turn up and run Lb to the output tees, which the resistor of 2 Z0 bridges; a quarter guided wave from
        the junction to the output tee. Above, each output goes up by Lr, turns outward and runs to the next
        divider (or the output) at its x."""
        if self.taper(spec) != "Uniform":
            raise ValueError("Corporate feed: the amplitude taper is built with T-junctions; choose T-junction or "
                             "a uniform taper")
        f0, z0 = spec["f0"], spec["z0"]
        n, levels = self.count(spec), self.levels(spec)
        za = z0 * math.sqrt(2)
        wf, wa = sub.width(z0, f0), sub.width(za, f0)
        la = max(0.5, 2 * sub.min_feature)
        lb = sub.lambda_g(wa, f0) / 4 - wf / 2 - la - 1.5 * wa
        d = self.spacing(spec)
        syn = Synthesis()
        for lv in range(1, levels + 1):
            syn.variables.append(Variable(f"Wa{lv}", wa, f"arms of the level {lv} dividers: width, {za:.1f} ohm"))
            syn.variables.append(Variable(f"Lb{lv}", lb, f"arms of the level {lv} dividers: run, lambda_g/4 less "
                                                         "the riser, the corner and the tees"))
        syn.variables += [
            Variable("La", la, "sideways piece of each arm (sets the resistor length)", include=False),
            Variable("d", d, f"element spacing, {spec['d']:g} free-space wavelengths", include=False),
            Variable("Wf", wf, f"line width, {z0:g} ohm", include=False),
            Variable("lf", max(sub.lambda_g(wf, f0) / 8, 2 * sub.h), "input and output line length", include=False),
            Variable("Lr", max(sub.lambda_g(wf, f0) / 16, 2 * wf, 2 * sub.h),
                     "line up from a divider before it turns outward", include=False),
        ]
        syn.note = (f"{n} outputs, {levels} level{'s' if levels > 1 else ''} of Wilkinson dividers: arms of Z0 sqrt(2) "
                    f"= {za:.1f} ohm, a quarter guided wave from the junction to the resistor of 2 Z0 = {2 * z0:g} ohm "
                    f"(a lumped sheet in 3D). Matched and isolated outputs, all in phase. Spacing {d:.2f} mm. Port 1 "
                    f"in (bottom centre), ports 2 to {n + 1} out (top, left to right).")
        if lb < 2 * wa:
            syn.warnings.append("The divider arms are too short for the riser and the corner: use a lower frequency")
        if d / 2 - wf / 2 - la - wa / 2 - wf < 2 * sub.min_feature:
            syn.warnings.append("The element spacing is too small for the dividers of the last level: use a larger "
                                "one")
        if n >= 32:
            syn.warnings.append(f"{n} outputs: the 3D design spans about {n * spec['d']:.0f} wavelengths, too large for "
                                "a full-wave solve on a usual computer; optimize the circuit (multi-fidelity off)")
        return syn

    def _circuit_wilkinson(self, spec: dict, sub: Substrate, syn: Synthesis, name: str):
        from ..circuit import AUTO
        n, levels = self.count(spec), self.levels(spec)
        d = new_circuit(name, sub, syn, {"R_iso": f"{2 * spec['z0']:g}ohm"})
        d.settings[AUTO] = "False"
        s = Schematic()
        sp = {"Subst": "Sub1"}
        z = f"{spec['z0']:g}ohm"
        dx, dy = 320, 560
        s.parts.append(substrate_part(sub, -n * dx // 2 - 200, 300))
        feed = s.add("Feed1", "MLIN", 0, 230, 90, **sp, W="Wf", L="lf")
        s.port(1, z, s.pin(feed, "bottom"), "right")
        stems = {0: s.pin(feed, "top")}
        ports = []
        for lv in range(1, levels + 1):
            y = -(lv - 1) * dy
            half = dx * 2 ** (levels - lv) // 2
            m = 2 ** (levels - lv) / 2
            wa = f"Wa{lv}"
            nxt = {}
            for k, (x, pin_below) in enumerate(sorted(stems.items())):
                tag = f"{lv}_{k + 1}"
                tee = s.add(f"T{tag}", "MTEE", x, y, 0, False, **sp, W1=wa, W2=wa, W3="Wf")
                s.net(f"s{tag}", pin_below, s.pin(tee, 2))
                ends = []
                for j, sx in enumerate((-1, 1)):
                    jt = f"{tag}_{j + 1}"
                    inner, outer = ("right", "left") if sx < 0 else ("left", "right")
                    side = s.add(f"MSa{jt}", "MLIN", x + sx * 60, y, 0, **sp, W=wa, L="La")
                    cx = x + sx * 120
                    corner = s.add(f"C{jt}", "MMBEND", cx, y, 180 if sx < 0 else 0, sx > 0, **sp, W=wa)
                    run = s.add(f"MSb{jt}", "MLIN", cx, y - 100, 90, **sp, W=wa, L=f"Lb{lv}")
                    # the output tee: the arm in from below, the line on upward, the branch inward to the resistor
                    out = s.add(f"To{jt}", "MTEE", cx, y - 190, 270, sx > 0, **sp, W1=wa, W2="Wf", W3=wa)
                    s.net(f"a{jt}", s.pin(tee, 0 if sx < 0 else 1), s.pin(side, inner))
                    s.net(f"c{jt}", s.pin(side, outer), s.pin(corner, inner))
                    s.net(f"r{jt}", s.pin(corner, "top"), s.pin(run, "bottom"))
                    s.net(f"o{jt}", s.pin(run, "top"), s.pin(out, 0))
                    ends.append(s.pin(out, 2))
                    up = s.add(f"MSu{jt}", "MLIN", cx, y - 290, 90, **sp, W="Wf", L="Lr")
                    s.net(f"u{jt}", s.pin(out, 1), s.pin(up, "bottom"))
                    # turn outward, run to the x of the next divider (or the output), turn up again
                    bx = x + sx * half
                    b1 = s.add(f"Bo{jt}", "MMBEND", cx, y - 380, 180 if sx > 0 else 0, sx > 0, **sp, W="Wf")
                    arm = s.add(f"MS{jt}", "MLIN", (cx + bx) // 2, y - 380, 0, **sp, W="Wf",
                                L=f"{m:g}*d - Wf/2 - La - {wa}/2 - Wf")
                    b2 = s.add(f"B{jt}", "MMBEND", bx, y - 380, 180 if sx < 0 else 0, sx > 0, **sp, W="Wf")
                    s.net(f"v{jt}", s.pin(up, "top"), s.pin(b1, "bottom"))
                    s.net(f"h{jt}", s.pin(b1, outer), s.pin(arm, inner))
                    s.net(f"g{jt}", s.pin(arm, outer), s.pin(b2, inner))
                    last = lv == levels
                    rise = s.add(f"MSr{jt}", "MLIN", bx, y - 480, 90, **sp, W="Wf", L="lf" if last else "Lr")
                    s.net(f"w{jt}", s.pin(b2, "top"), s.pin(rise, "bottom"))
                    if last:
                        ports.append((bx, s.pin(rise, "top")))
                    else:
                        nxt[bx] = s.pin(rise, "top")
                res = s.add(f"R{tag}", "R", x, y - 190, 0, R="R_iso", Gap="2*La + Wf")
                s.net(f"rl{tag}", ends[0], s.pin(res, "left"))
                s.net(f"rr{tag}", ends[1], s.pin(res, "right"))
            stems = nxt
        for i, (_, at) in enumerate(sorted(ports)):
            s.port(i + 2, z, at, "right")
        s.build(d)
        return d

    @staticmethod
    def xname(lv: int, k: int, levels: int, n: int) -> str:
        """x of the tee k (from 0) of level lv, or past the last level of the output k (a fixed expression)."""
        return f"X{lv}_{k + 1}" if lv <= levels else f"({k - (n - 1) / 2:g}*d)"

    def heights(self, spec: dict, plan: dict) -> tuple[list[str], str]:
        """Tapered tree: per output the sum of the half heights of the tees on its path (a tee is as high as its wider
        arm), and the largest of them; the output lines make up the difference so that all outputs end in a row."""
        n, levels = self.count(spec), self.levels(spec)

        def tall(t):
            w = [a[0] if a else "Wf" for a in t["arms"]]
            return f"max({w[0]}, {w[1]})/2" if w[0] != w[1] else f"{w[0]}/2"
        sums = ["(" + " + ".join(tall(plan[(lv, i >> (levels - lv + 1))]) for lv in range(1, levels + 1)) + ")"
                for i in range(n)]
        return sums, f"max({', '.join(sums)})"

    def positions(self, spec: dict, plan: dict) -> dict[str, str]:
        """Tapered tree: the x of every tee (variables X<level>_<k>) so that all paths are electrically equal. The
        arm transformers have different lengths (their widths differ), and every arm runs a quarter wave in its
        transformer plus Wf to the next tee; a tee therefore moves off the middle of its children by half the
        difference of their transformer lengths plus half the difference of the excess E<level>_<k> of their
        subtrees, the length in Wf a path from a tee is longer than its straight run (an output line longer than lf
        to end in a row counts too). Empty for a uniform tree."""
        if all(t["arms"] == [None, None] for t in plan.values()):
            return {}
        n, levels = self.count(spec), self.levels(spec)
        sums, top = self.heights(spec, plan)
        out = {"Htop": top}
        for i, h in enumerate(sums):
            out[f"Ho{i + 1}"] = f"Htop - {h}"
        for lv in range(levels, 0, -1):
            for k in range(2 ** (lv - 1)):
                arms = plan[(lv, k)]["arms"]
                lt = [a[1] if a else "0mm" for a in arms]
                xl, xr = self.xname(lv + 1, 2 * k, levels, n), self.xname(lv + 1, 2 * k + 1, levels, n)
                el, er = (f"E{lv + 1}_{2 * k + 1}", f"E{lv + 1}_{2 * k + 2}") if lv < levels else \
                    (f"Ho{2 * k + 1}", f"Ho{2 * k + 2}")
                out[f"X{lv}_{k + 1}"] = f"({xl} + {xr})/2 + ({lt[0]} - {lt[1]} + {er} - {el})/2"
                out[f"E{lv}_{k + 1}"] = f"X{lv}_{k + 1} - {xl} - {lt[0]} + {el}"
        return out

    def goals(self, spec: dict) -> list[dict]:
        """Match at the input, and every output against the first one in amplitude and phase. The tree is
        symmetric, so the circuit meets the balance by itself; the 3D solves show what the coupling of the lines
        does to it. The level of the outputs, -10 log10(N) dB less the line losses, follows from the match."""
        a, b = band(spec["f0"], spec["bw"])
        n, tol, ptol = self.count(spec), spec["tol"], spec["ptol"]
        w = self.weights(spec)
        out = [goal("dB(S(1,1))", a, b, "<=", -spec["rl"])]
        for o in range(3, n + 2):
            r = 20 * math.log10(w[o - 2] / w[0])
            out += [goal(f"dB(S({o},1)/S(2,1))", a, b, ">=", round(r - tol, 4)),
                    goal(f"dB(S({o},1)/S(2,1))", a, b, "<=", round(r + tol, 4)),
                    goal(f"ang_deg(S({o},1)/S(2,1))", a, b, ">=", -ptol),
                    goal(f"ang_deg(S({o},1)/S(2,1))", a, b, "<=", ptol)]
        if self.wilkinson(spec):
            out += [goal(f"dB(S({o},{o}))", a, b, "<=", -spec["rl"]) for o in range(2, n + 2)]
            out += [goal(f"dB(S({o + 1},{o}))", a, b, "<=", -spec["iso"]) for o in range(2, n + 1)]
        return out

    def sweep(self, spec: dict) -> tuple[float, float, int]:
        a, b = band(spec["f0"], max(2 * spec["bw"], 40))
        return a, b, 201


class SeriesFeed(Structure):
    """Series feed 1:N, N = 2 to 8: one line with N - 1 taps, each a T-junction. A quarter-wave transformer of
    Z0/sqrt(2) on the line brings each junction to Z0/2; from there the tap and the line on take their share of the
    power through quarter-wave transformers back to Z0 (tap: sqrt(Z0/2 r Z0), r the remaining power over the tap's
    share; on: sqrt(Z0/2 r/(r - 1) Z0)). The last output ends the line after a bend, with a quarter wave of Z0 so
    that every output path has one. The taps lie one guided wavelength apart (in phase at broadside): half a
    wavelength of line between the two transformers. A tap is as high as its wider line transformer; the output
    lines make up the difference so that the outputs end in a row, and the line between two taps is shorter by
    what the next output line is longer, so that all outputs stay in phase. Uniform or tapered amplitudes."""
    key = "series"
    title = "Series feed 1:N"
    category = "feed"
    description = "Taps along one line, a guided wavelength apart"
    use = "Compact linear arrays fed from one end; narrowband (the beam squints with frequency)"
    status = AVAILABLE
    ports = 5
    fields = (
        Field("f0", "Centre frequency", 2.45, "GHz", 0.05, 100),
        Field("n", "Outputs", 4, "", 2, 8, 0, integer=True),
        Field("taper", "Amplitude taper", 0, choices=TAPERS,
              help="Uniform: all outputs equal. Taylor or Chebyshev: the outputs fall off towards the ends for side "
                   "lobes the given level below the main beam"),
        Field("sll", "Side lobe level", 25.0, "dB", 13.5, 40, 1, help="Taylor or Chebyshev taper"),
        Field("z0", "Port impedance", 50.0, "ohm", 5, 300, 1),
        Field("bw", "Bandwidth", 5.0, "%", 1, 30, 1, help="Of the match and the amplitudes; the phases are "
                                                         "optimized at the centre frequency (the beam squints)"),
        Field("rl", "Return loss at the input", 20.0, "dB", 6, 50, 1),
        Field("tol", "Amplitude balance", 0.5, "dB", 0.05, 3, 2,
              help="Largest difference of any output from its share against output 1 (port 2)"),
        Field("ptol", "Phase balance", 5.0, "deg", 0.5, 45, 1,
              help="Largest phase difference of any output from output 1 (port 2) at the centre frequency"),
    )

    def default_name(self, spec: dict) -> str:
        t = CorporateFeed.taper(spec)
        tag = "" if t == "Uniform" else f"_{t}{spec['sll']:g}dB"
        return f"SeriesFeed{int(spec['n'])}{tag}_{spec['f0']:g}GHz"

    def weights(self, spec: dict) -> list[float]:
        return amplitudes(int(spec["n"]), CorporateFeed.taper(spec), spec.get("sll", 25.0))

    def ratios(self, spec: dict, loss: float = 1.0, w: list[float] | None = None) -> list[float]:
        """r of each tap: the power still on the line over the tap's share. loss is the power ratio a section of
        line between two taps loses: an output further on needs that much more from the line."""
        a2 = [v * v for v in (w or self.weights(spec))]
        return [sum(p * loss ** j for j, p in enumerate(a2[i:])) / a2[i] for i in range(len(a2) - 1)]

    @staticmethod
    def section_loss(spec: dict, sub: Substrate) -> float:
        """Power ratio lost on a guided wavelength of the Z0 line (conductor and dielectric)."""
        from ...solver.tlines import microstrip
        f = spec["f0"] * 1e9
        w = sub.width(spec["z0"], spec["f0"]) * 1e-3
        _, g = microstrip(f, w, sub.h * 1e-3, sub.t * 1e-6, sub.er, sub.tand, sub.sigma)
        return math.exp(2 * g.real * 2 * math.pi / g.imag)

    def synthesis(self, spec: dict, sub: Substrate) -> Synthesis:
        """The closed formulas, then a few rounds on the circuit at f0: the shares asked of the taps are corrected by
        what the outputs got (the narrow transformers of a strong taper lose and reflect more than the formulas
        say), and the lines between the taps by the phase step they leave."""
        w = self.weights(spec)
        syn = self._synthesis(spec, sub, w)
        if int(spec["n"]) < 2:
            return syn
        for _ in range(5):
            out = self._outputs(spec, sub, syn)
            got = [abs(v) / abs(out[0]) for v in out]
            want = [v / w[0] for v in self.weights(spec)]
            w = [a * t / g for a, t, g in zip(w, want, got)]
            lc = {v.name: v.value for v in syn.variables if v.name.startswith("Lc")}
            syn = self._synthesis(spec, sub, w)
            for v in syn.variables:
                if v.name in lc:
                    v.value = lc[v.name]
            self._phase_lines(spec, sub, syn)
        return syn

    def _outputs(self, spec: dict, sub: Substrate, syn: Synthesis):
        import numpy as np

        from ...solver.circuit import analyze
        from ..design import Project
        p = Project("tune")
        c = self.circuit(spec, sub, syn, "tune")
        p.designs = [c]
        return analyze(p, c, np.array([spec["f0"] * 1e9])).S[0, 1:, 0]

    def _synthesis(self, spec: dict, sub: Substrate, w: list[float]) -> Synthesis:
        f0, z0, n = spec["f0"], spec["z0"], int(spec["n"])
        zj = z0 / 2
        zq = math.sqrt(z0 * zj)
        wf, wq = sub.width(z0, f0), sub.width(zq, f0)
        syn = Synthesis()
        loss = self.section_loss(spec, sub)
        lgf = sub.lambda_g(wf, f0)
        rs = self.ratios(spec, loss, w)
        for i, r in enumerate(rs, 1):
            za, zb = math.sqrt(zj * r * z0), math.sqrt(zj * r / (r - 1) * z0)
            wa, wb = sub.width(za, f0), sub.width(zb, f0)
            syn.variables += [
                Variable(f"Wq{i}", wq, f"tap {i}: line transformer before the junction, width, {zq:.1f} ohm"),
                Variable(f"Lq{i}", sub.lambda_g(wq, f0) / 4, f"tap {i}: line transformer before, length"),
                Variable(f"Wa{i}", wa, f"tap {i}: transformer up to the output, width, {za:.1f} ohm"),
                Variable(f"La{i}", sub.lambda_g(wa, f0) / 4, f"tap {i}: transformer up to the output, length"),
                Variable(f"Wb{i}", wb, f"tap {i}: line transformer after the junction, width, {zb:.1f} ohm"),
                Variable(f"Lb{i}", sub.lambda_g(wb, f0) / 4, f"tap {i}: line transformer after, length"),
            ]
            if i < n - 1:
                syn.variables.append(Variable(f"Lc{i}", lgf / 2 - (wa + sub.width(math.sqrt(zj * rs[i] * z0), f0))
                                              / 2, f"line from tap {i} to tap {i + 1} between their transformers: "
                    "half a guided wavelength less the junctions"))
            else:
                syn.variables.append(Variable(f"Lc{i}", 3 * lgf / 4 - wa / 2 - wf, f"line from tap {i} to the "
                                              "last output: three quarters of a guided wavelength less the "
                                              "junction and the bend"))
            for z, what in ((za, "tap"), (zb, "line")):
                if not 20 <= z <= 130:
                    syn.warnings.append(f"Tap {i}: {what} transformer of {z:.0f} ohm, hard to make; use fewer outputs "
                                        "or a higher side lobe level")
        syn.variables += [
            Variable(f"La{n}", lgf / 4, "last output: a quarter wave of Z0 (as every output has)", include=False),
            Variable("Wf", wf, f"line width, {z0:g} ohm", include=False),
            Variable("lgf", lgf, "guided wavelength of the Z0 line", include=False),
            Variable("lf", max(lgf / 8, 2 * sub.h), "input and output line length", include=False),
        ]
        d = lgf
        syn.note = (f"{n} outputs on one line, one guided wavelength apart (about {d:.1f} mm = "
                    f"{d * f0 / 299.792458:.2f} free-space wavelengths), all in phase at {f0:g} GHz. Each junction "
                    f"sits at Z0/2 behind a {zq:.1f} ohm quarter-wave transformer; the tap and the line on take their "
                    "share through quarter-wave transformers; the shares make up for the loss of the line ("
                    f"{10 * math.log10(loss):.2f} dB a section). Port 1 in (left), ports 2 to "
                    f"{n + 1} out (top, left to right). The beam squints with frequency; the outputs are not isolated.")
        self._phase_lines(spec, sub, syn)
        if CorporateFeed.taper(spec) != "Uniform":
            syn.note += (f" {CorporateFeed.taper(spec)} taper for {spec['sll']:g} dB side lobes, amplitudes: "
                         f"{', '.join(f'{v:.3f}' for v in self.weights(spec))}.")
        return syn

    def _phase_lines(self, spec: dict, sub: Substrate, syn: Synthesis, steps: int = 2) -> None:
        """The junctions add a little phase that the closed formulas leave out: solve the circuit at f0 and shorten
        or lengthen each line between two taps by the phase step it leaves."""
        import numpy as np
        n, lgf = int(spec["n"]), syn.value("lgf")
        for _ in range(steps):
            ph = np.degrees(np.unwrap(np.angle(self._outputs(spec, sub, syn))))
            for i in range(1, n):
                v = next(v for v in syn.variables if v.name == f"Lc{i}")
                v.value += (ph[i] - ph[i - 1]) / 360 * lgf

    def circuit(self, spec: dict, sub: Substrate, syn: Synthesis, name: str):
        from ..circuit import AUTO
        n = int(spec["n"])
        # heights of the taps above the line (a tee is as high as its wider line transformer), the largest, and
        # what each output line adds; the line between two taps is shorter by the difference
        h = [f"max(Wq{i}, Wb{i})/2 + La{i}" for i in range(1, n)] + [f"Wf/2 + La{n}"]
        extra = {"Htop": f"max({', '.join(f'({x})' for x in h)})"}
        for i, x in enumerate(h, 1):
            extra[f"Ho{i}"] = f"Htop - ({x})"
        d = new_circuit(name, sub, syn, extra)
        d.settings[AUTO] = "False"
        s = Schematic()
        sp = {"Subst": "Sub1"}
        z = f"{spec['z0']:g}ohm"
        dx = 480
        s.parts.append(substrate_part(sub, -300, 200))
        feed = s.add("Feed1", "MLIN", -150, 0, 0, **sp, W="Wf", L="lf")
        s.port(1, z, s.pin(feed, "left"), "left")
        prev = s.pin(feed, "right")
        for i in range(1, n + 1):
            x = (i - 1) * dx
            if i < n:
                q = s.add(f"MSq{i}", "MLIN", x - 90, 0, 0, **sp, W=f"Wq{i}", L=f"Lq{i}")
                tee = s.add(f"T{i}", "MTEE", x, 0, 0, True, **sp, W1=f"Wq{i}", W2=f"Wb{i}", W3=f"Wa{i}")
                s.net(f"i{i}", prev, s.pin(q, "left"))
                s.net(f"q{i}", s.pin(q, "right"), s.pin(tee, 0))
                up_from = s.pin(tee, 2)
                b = s.add(f"MSb{i}", "MLIN", x + 90, 0, 0, **sp, W=f"Wb{i}", L=f"Lb{i}")
                fil = s.add(f"MSf{i}", "MLIN", x + 230, 0, 0, **sp, W="Wf", L=f"Lc{i} - (Ho{i + 1} - Ho{i})")
                s.net(f"b{i}", s.pin(tee, 1), s.pin(b, "left"))
                s.net(f"f{i}", s.pin(b, "right"), s.pin(fil, "left"))
                prev = s.pin(fil, "right")
                wa = f"Wa{i}"
            else:
                bend = s.add("B_end", "MMBEND", x, 0, 0, True, **sp, W="Wf")
                s.net("end", prev, s.pin(bend, "left"))
                up_from = s.pin(bend, "top")
                wa = "Wf"
            a = s.add(f"MSa{i}", "MLIN", x, -100, 90, **sp, W=wa, L=f"La{i}")
            o = s.add(f"MSo{i}", "MLIN", x, -220, 90, **sp, W="Wf", L=f"lf + Ho{i}")
            s.net(f"a{i}", up_from, s.pin(a, "bottom"))
            s.net(f"o{i}", s.pin(a, "top"), s.pin(o, "bottom"))
            s.port(i + 1, z, s.pin(o, "top"), "right")
        s.build(d)
        return d

    def goals(self, spec: dict) -> list[dict]:
        """Match at the input and the outputs at their share against the first one over the band; the phases at
        the centre frequency only (a series feed squints: the phase between taps grows with frequency)."""
        a, b = band(spec["f0"], spec["bw"])
        pa = pb = spec["f0"]
        n, tol, ptol = int(spec["n"]), spec["tol"], spec["ptol"]
        w = self.weights(spec)
        out = [goal("dB(S(1,1))", a, b, "<=", -spec["rl"])]
        for o in range(3, n + 2):
            r = 20 * math.log10(w[o - 2] / w[0])
            out += [goal(f"dB(S({o},1)/S(2,1))", a, b, ">=", round(r - tol, 4)),
                    goal(f"dB(S({o},1)/S(2,1))", a, b, "<=", round(r + tol, 4)),
                    goal(f"ang_deg(S({o},1)/S(2,1))", pa, pb, ">=", -ptol),
                    goal(f"ang_deg(S({o},1)/S(2,1))", pa, pb, "<=", ptol)]
        return out

    def sweep(self, spec: dict) -> tuple[float, float, int]:
        a, b = band(spec["f0"], max(3 * spec["bw"], 20))
        return a, b, 201


BUTLER_STEPS = (-135.0, -45.0, 45.0, 135.0)
BUTLER_INPUT_STEPS = (-45.0, 135.0, -135.0, 45.0)    # phase step between neighbouring outputs, inputs 1 to 4


class ButlerMatrix(Structure):
    """Butler matrix 4x4: four 3 dB branchline hybrids, a crossover (a three-branch 0 dB coupler) between the two
    columns, two phase-shifter lines over and under it, and a second crossover that puts the outputs in order. Each
    input gives four outputs of equal amplitude with a constant phase step of +-45 or +-135 degrees (one beam
    each). Inputs 1 to 4 on the left, outputs 5 to 8 on the right, top to bottom.

    The hybrids have series arms Z0/sqrt(2) (Ws, Ls) and shunt arms Z0 (Wp, Lp); the crossovers series arms
    Z0/sqrt(2) (Wsx, Lsx), outer shunt arms Z0 (Wpx) and a middle one of Z0/2 (Wpm), all Lpx high, so a crossover is
    exactly as high as the gap between the two hybrids of a column. The phase shifters and the two outer outputs
    detour over (under) the crossovers: their horizontal run is fixed by the layout, their height (Lv1, Lv2) sets
    the phase. All hybrids share their variables, both crossovers theirs."""
    key = "butler"
    title = "Butler matrix 4x4"
    category = "feed"
    description = "Hybrids, crossovers, phase shifters"
    use = "Switched-beam antennas: four inputs, four beams of a four-element array"
    status = AVAILABLE
    ports = 8
    fields = (
        Field("f0", "Centre frequency", 2.45, "GHz", 0.05, 100),
        Field("z0", "Port impedance", 50.0, "ohm", 5, 300, 1),
        Field("bw", "Bandwidth", 8.0, "%", 1, 30, 1),
        Field("rl", "Return loss and isolation", 15.0, "dB", 6, 50, 1, help="At every input, and between the "
              "inputs"),
        Field("il", "Insertion loss", 1.5, "dB", 0.1, 6, 2, help="Largest loss of any output below -6.02 dB (the "
              "lines and junctions of a microstrip Butler matrix lose some 0.5 to 1 dB)"),
        Field("tol", "Amplitude balance", 1.0, "dB", 0.1, 3, 2, help="Of every output against output 5"),
        Field("ptol", "Phase tolerance", 10.0, "deg", 1, 45, 1, help="Of the phase step between neighbouring "
              "outputs at the centre frequency"),
    )

    def default_name(self, spec: dict) -> str:
        return f"Butler4x4_{spec['f0']:g}GHz"

    def synthesis(self, spec: dict, sub: Substrate) -> Synthesis:
        f0, z0 = spec["f0"], spec["z0"]
        zs = z0 / math.sqrt(2)
        ws, wp, wm, wf = sub.width(zs, f0), sub.width(z0, f0), sub.width(z0 / 2, f0), sub.width(z0, f0)
        lgf = sub.lambda_g(wf, f0)
        k = self._scale(spec, sub)
        ls = k * sub.lambda_g(ws, f0) / 4 - wp
        lp = k * sub.lambda_g(wp, f0) / 4 - ws
        lsx = k * sub.lambda_g(ws, f0) / 4 - (wp + wm) / 2
        lpx = k * sub.lambda_g(wp, f0) / 4 - ws
        syn = Synthesis([
            Variable("Ws", ws, f"hybrids: series arm width, {zs:.1f} ohm"),
            Variable("Ls", ls, "hybrids: series arm length, lambda_g/4 between tee centres"),
            Variable("Wp", wp, f"hybrids: shunt arm width, {z0:g} ohm"),
            Variable("Lp", lp, "hybrids: shunt arm length, lambda_g/4 between tee centres"),
            Variable("Wsx", ws, f"crossovers: series arm width, {zs:.1f} ohm"),
            Variable("Lsx", lsx, "crossovers: series arm length, lambda_g/4 between tee centres"),
            Variable("Wpx", wp, f"crossovers: outer shunt arm width, {z0:g} ohm"),
            Variable("Wpm", wm, f"crossovers: middle shunt arm width, {z0 / 2:g} ohm"),
            Variable("Lpx", lpx, "crossovers: shunt arm length, lambda_g/4 between tee centres"),
            Variable("Lv1", lgf * 135 / 720, "phase shifters: height of the detour over (under) the crossover"),
            Variable("Lv2", lgf * 90 / 720, "outer outputs: height of the detour over (under) the output "
                                             "crossover"),
            Variable("Wf", wf, f"line width, {z0:g} ohm", include=False),
            Variable("Lg", lgf / 8, "line between a hybrid and a crossover", include=False),
            Variable("lf", max(lgf / 8, 2 * sub.h), "input and output line length", include=False),
        ])
        if min(ls, lp, lsx, lpx) <= 0:
            syn.warnings.append("The lines are too wide for their length: use a thinner substrate")
        self._phase_lines(spec, sub, syn)
        steps = self.steps(spec, sub, syn)
        syn.note = (f"Hybrids: series arms {zs:.1f} ohm, shunt arms {z0:g} ohm; crossovers: series arms {zs:.1f} "
                    f"ohm, shunt arms {z0:g} ohm and {z0 / 2:g} ohm in the middle, a quarter guided wavelength "
                    "each between the tee centres. The phase shifters and the outer outputs detour over and under "
                    "the crossovers; their heights are tuned at f0 for equal phase steps. Inputs 1 to 4 (left, top "
                    "to bottom), outputs 5 to 8 (right, top to bottom); phase steps between neighbouring outputs: "
                    + ", ".join(f"input {i}: {s:+.0f} deg" for i, s in enumerate(steps, 1)) + ".")
        return syn

    @staticmethod
    def _scale(spec: dict, sub: Substrate) -> float:
        """The tees of a branchline square add less length than their width: a square of quarter waves between the
        tee centres isolates best a few per cent above f0. The factor on the lengths between the tee centres that
        brings the best isolation of a 3 dB hybrid to f0."""
        import numpy as np
        from ...solver.circuit import analyze
        from ..design import Project
        from .couplers import Branchline
        b = Branchline()
        bs = b.spec({"f0": spec["f0"], "z0": spec["z0"], "c": 3.0})
        syn = b.synthesis(bs, sub)
        p = Project("tune")
        c = b.circuit(bs, sub, syn, "tune")
        p.designs = [c]
        f = spec["f0"] * 1e9 * np.linspace(0.85, 1.15, 121)
        try:
            S = analyze(p, c, f).S
        except Exception:  # noqa: BLE001
            return 1.0
        return float(f[int(np.argmin(np.abs(S[:, 3, 0])))] / (spec["f0"] * 1e9))

    # ---- analysis at f0 ----------------------------------------------------------------------------------------
    def _S(self, spec: dict, sub: Substrate, syn: Synthesis):
        import numpy as np
        from ...solver.circuit import analyze
        from ..design import Project
        p = Project("tune")
        c = self.circuit(spec, sub, syn, "tune")
        p.designs = [c]
        return analyze(p, c, np.array([spec["f0"] * 1e9])).S[0]

    @staticmethod
    def _steps_of(S, i: int):
        import numpy as np
        return [float(np.degrees(np.angle(S[o + 1, i] / S[o, i]))) for o in range(4, 7)]

    def _phase_lines(self, spec: dict, sub: Substrate, syn: Synthesis, rounds: int = 4) -> None:
        """Lv1 and Lv2 for equal phase steps of input 1 at f0 (Newton on the circuit): Lv1 moves the outputs of
        the upper output hybrid (5, 7) against those of the lower one (6, 8), Lv2 the outer outputs (5, 8)."""
        import numpy as np
        v = {x.name: x for x in syn.variables}

        def err():
            s = self._steps_of(self._S(spec, sub, syn), 0)
            return np.array([(s[1] - s[0] + 180) % 360 - 180, (s[2] - s[1] + 180) % 360 - 180])
        for _ in range(rounds):
            e = err()
            if np.max(np.abs(e)) < 0.2:
                break
            J = np.zeros((2, 2))
            for k, n in enumerate(("Lv1", "Lv2")):
                v[n].value += 0.2
                J[:, k] = (err() - e) / 0.2
                v[n].value -= 0.2
            try:
                d = np.linalg.solve(J, -e)
            except np.linalg.LinAlgError:
                break
            lim = 0.25 * syn.value("Lg") * 8 / 4
            d = np.clip(d, -lim, lim)
            for k, n in enumerate(("Lv1", "Lv2")):
                v[n].value = max(v[n].value + d[k], syn.value("Wf"))

    def steps(self, spec: dict, sub: Substrate, syn: Synthesis) -> list[float]:
        """The phase step of each input, the nearest of -135, -45, 45 and 135 degrees to what the circuit gives."""
        import numpy as np
        S = self._S(spec, sub, syn)
        out = []
        for i in range(4):
            m = float(np.degrees(np.angle(np.mean(np.exp(1j * np.radians(self._steps_of(S, i)))))))
            out.append(min(BUTLER_STEPS, key=lambda t: abs((m - t + 180) % 360 - 180)))
        return out

    # ---- circuit -----------------------------------------------------------------------------------------------
    def circuit(self, spec: dict, sub: Substrate, syn: Synthesis, name: str):
        from ..circuit import AUTO
        d = new_circuit(name, sub, syn)
        d.settings[AUTO] = "False"
        s = Schematic()
        sp = {"Subst": "Sub1"}
        z = f"{spec['z0']:g}ohm"
        s.parts.append(substrate_part(sub, -300, -400))
        n = [0]

        def net(a, b):
            n[0] += 1
            s.net(f"n{n[0]}", a, b)

        def line(nm, x, y, w, ln, vertical=False):
            return s.add(nm, "MLIN", x, y, 90 if vertical else 0, **sp, W=w, L=ln)

        def square(tag, x0, y0, ws, ls, wps, lp, wf="Wf"):
            """A branchline square (hybrid: 2 tees a row, crossover: 3) with its top left tee at x0, y0; the tees
            by position: [top row left to right], [bottom row left to right]."""
            cols = len(wps)
            top, bot = [], []
            for row, lst, mir, y in ((0, top, False, y0), (1, bot, True, y0 + 300)):
                for k in range(cols):
                    w1 = wf if k == 0 else ws
                    w2 = wf if k == cols - 1 else ws
                    lst.append(s.add(f"T{tag}{'TB'[row]}{k + 1}", "MTEE", x0 + 300 * k, y, 0, mir, **sp,
                                     W1=w1, W2=w2, W3=wps[k]))
                for k in range(cols - 1):
                    m = line(f"MS{tag}{'TB'[row]}{k + 1}", x0 + 300 * k + 150, y, ws, ls)
                    net(s.pin(lst[k], 1), s.pin(m, "left"))
                    net(s.pin(m, "right"), s.pin(lst[k + 1], 0))
            for k in range(cols):
                m = line(f"MS{tag}V{k + 1}", x0 + 300 * k, y0 + 150, wps[k], lp, True)
                net(s.pin(top[k], 2), s.pin(m, "top"))
                net(s.pin(m, "bottom"), s.pin(bot[k], 2))
            return top, bot

        hyb = ("Ws", "Ls", ("Wp", "Wp"), "Lp")
        crs = ("Wsx", "Lsx", ("Wpx", "Wpm", "Wpx"), "Lpx")
        H1 = square("H1", 0, 0, hyb[0], hyb[1], hyb[2], hyb[3])
        H2 = square("H2", 0, 600, hyb[0], hyb[1], hyb[2], hyb[3])
        X1 = square("X1", 600, 300, crs[0], crs[1], crs[2], crs[3])
        H3 = square("H3", 1500, 0, hyb[0], hyb[1], hyb[2], hyb[3])
        H4 = square("H4", 1500, 600, hyb[0], hyb[1], hyb[2], hyb[3])
        X2 = square("X2", 2100, 300, crs[0], crs[1], crs[2], crs[3])

        def link(nm, a, b, x, y):
            m = line(nm, x, y, "Wf", "Lg")
            net(a, s.pin(m, "left"))
            net(s.pin(m, "right"), b)

        link("MSg1", s.pin(H1[1][1], 1), s.pin(X1[0][0], 0), 450, 300)     # H1 bottom right - X1 top left
        link("MSg2", s.pin(H2[0][1], 1), s.pin(X1[1][0], 0), 450, 600)     # H2 top right - X1 bottom left
        link("MSg3", s.pin(X1[0][2], 1), s.pin(H3[1][0], 0), 1350, 300)    # X1 top right - H3 bottom left
        link("MSg4", s.pin(X1[1][2], 1), s.pin(H4[0][0], 0), 1350, 600)    # X1 bottom right - H4 top left
        link("MSg5", s.pin(H3[1][1], 1), s.pin(X2[0][0], 0), 1950, 300)    # H3 bottom right - X2 top left
        link("MSg6", s.pin(H4[0][1], 1), s.pin(X2[1][0], 0), 1950, 600)    # H4 top right - X2 bottom left

        def detour(tag, start, x0, x1, y, up, h1, h2, h3, lv):
            """From start (a pin on the left) right by h1, up (down) by lv, right by h2, down (up) by lv and right
            by h3; returns the right end of the last line."""
            dy = -200 if up else 200
            l1 = line(f"MS{tag}a", x0 + 75, y, "Wf", h1)
            b1 = s.add(f"B{tag}1", "MMBEND", x0 + 150, y, 0, up, **sp, W="Wf")          # left - up (down)
            v1 = line(f"MS{tag}b", x0 + 150, y + dy // 2, "Wf", lv, True)
            b2 = s.add(f"B{tag}2", "MMBEND", x0 + 150, y + dy, 270 if up else 90, not up, **sp, W="Wf")
            l2 = line(f"MS{tag}c", (x0 + x1) // 2, y + dy, "Wf", h2)
            b3 = s.add(f"B{tag}3", "MMBEND", x1 - 150, y + dy, 0, not up, **sp, W="Wf")
            v2 = line(f"MS{tag}d", x1 - 150, y + dy // 2, "Wf", lv, True)
            b4 = s.add(f"B{tag}4", "MMBEND", x1 - 150, y, 90 if up else 270, up, **sp, W="Wf")
            l3 = line(f"MS{tag}e", x1 - 75, y, "Wf", h3)
            near, far = ("bottom", "top") if up else ("top", "bottom")
            net(start, s.pin(l1, "left"))
            net(s.pin(l1, "right"), s.pin(b1, "left"))
            net(s.pin(b1, far), s.pin(v1, near))
            net(s.pin(v1, far), s.pin(b2, near))
            net(s.pin(b2, "right"), s.pin(l2, "left"))
            net(s.pin(l2, "right"), s.pin(b3, "left"))
            net(s.pin(b3, near), s.pin(v2, far))
            net(s.pin(v2, near), s.pin(b4, far))
            net(s.pin(b4, "right"), s.pin(l3, "left"))
            return s.pin(l3, "right")

        # phase shifters: their run spans the crossover and the two links (fixed by the layout)
        hs = "2*Lsx + 2*Wpx + Wpm - 2*Wf"
        end = detour("S1", s.pin(H1[0][1], 1), 300, 1500, 0, True, "Lg", hs, "Lg", "Lv1")
        net(end, s.pin(H3[0][0], 0))
        end = detour("S2", s.pin(H2[1][1], 1), 300, 1500, 900, False, "Lg", hs, "Lg", "Lv1")
        net(end, s.pin(H4[1][0], 0))
        # outer outputs: over (under) the output crossover to the line of the other outputs
        ho = "2*Lsx + 2*Wpx + Wpm - Lg - 2*Wf"
        o5 = detour("O5", s.pin(H3[0][1], 1), 1800, 3000, 0, True, "Lg", ho, "Lg + lf", "Lv2")
        o8 = detour("O8", s.pin(H4[1][1], 1), 1800, 3000, 900, False, "Lg", ho, "Lg + lf", "Lv2")
        for num, pin_, side, x, y in ((1, s.pin(H1[0][0], 0), "left", -75, 0),
                                      (2, s.pin(H1[1][0], 0), "left", -75, 300),
                                      (3, s.pin(H2[0][0], 0), "left", -75, 600),
                                      (4, s.pin(H2[1][0], 0), "left", -75, 900)):
            f = line(f"Feed{num}", x, y, "Wf", "lf")
            net(pin_, s.pin(f, "right"))
            s.port(num, z, s.pin(f, "left"), "left")
        for num, pin_, y in ((6, s.pin(X2[0][2], 1), 300), (7, s.pin(X2[1][2], 1), 600)):
            f = line(f"Feed{num}", 2775, y, "Wf", "lf")
            net(pin_, s.pin(f, "left"))
            s.port(num, z, s.pin(f, "right"), "right")
        s.port(5, z, o5, "right")
        s.port(8, z, o8, "right")
        s.build(d)
        return d

    def goals(self, spec: dict) -> list[dict]:
        """Inputs 1 and 2 (3 and 4 are their mirror images): match, isolation from the other inputs and the four
        outputs above -6.02 dB less the insertion loss and within the balance of output 5 over the band; the phase
        steps at f0."""
        a, b = band(spec["f0"], spec["bw"])
        f0, tol, ptol, rl = spec["f0"], spec["tol"], spec["ptol"], spec["rl"]
        out = []
        for i in (1, 2):
            out.append(goal(f"dB(S({i},{i}))", a, b, "<=", -rl))
            out += [goal(f"dB(S({j},{i}))", a, b, "<=", -rl) for j in range(1, 5) if j != i]
            out += [goal(f"dB(S({o},{i}))", a, b, ">=", round(-6.02 - spec["il"], 4)) for o in range(5, 9)]
            for o in range(6, 9):
                out += [goal(f"dB(S({o},{i})/S(5,{i}))", a, b, ">=", -tol),
                        goal(f"dB(S({o},{i})/S(5,{i}))", a, b, "<=", tol)]
            st = BUTLER_INPUT_STEPS[i - 1]
            for o in range(5, 8):
                c = f"ang_deg(S({o + 1},{i})/S({o},{i}))"
                out += [goal(c, f0, f0, ">=", st - ptol), goal(c, f0, f0, "<=", st + ptol)]
        return out

    def sweep(self, spec: dict) -> tuple[float, float, int]:
        a, b = band(spec["f0"], max(3 * spec["bw"], 30))
        return a, b, 201
