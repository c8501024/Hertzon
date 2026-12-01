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
