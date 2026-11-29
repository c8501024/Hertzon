"""Power dividers of the design wizard."""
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


class TeeDivider(Structure):
    """Lossless T-junction divider: the input splits at a tee into two quarter-wave transformers that bring the
    two halves of the input admittance back to the port impedance. No isolation between the outputs."""
    key = "tee"
    title = "T-junction divider"
    category = "divider"
    description = "With quarter-wave transformers, equal or unequal"
    use = "Simple splits, array feeds"
    status = AVAILABLE
    ports = 3
    fields = (
        Field("f0", "Centre frequency", 2.45, "GHz", 0.05, 100),
        Field("k", "Power ratio P3/P2", 1.0, "", 0.1, 10, 3),
        Field("z0", "Port impedance", 50.0, "ohm", 5, 300, 1),
        Field("bw", "Bandwidth", 20.0, "%", 1, 80, 1),
        Field("rl", "Return loss at port 1", 20.0, "dB", 6, 50, 1),
        Field("tol", "Split tolerance", 0.3, "dB", 0.05, 3, 2),
    )

    def default_name(self, spec: dict) -> str:
        return f"TeeDivider_{spec['f0']:g}GHz"

    @staticmethod
    def impedances(z0: float, k: float) -> tuple[float, float]:
        """Transformer impedances to ports 2 and 3: the input sees Z0 (1 + K) and Z0 (1 + K) / K in parallel
        (power ratio K = P3/P2), each transformed to Z0 by sqrt(Z_in Z0)."""
        return math.sqrt(z0 * z0 * (1 + k)), math.sqrt(z0 * z0 * (1 + k) / k)

    def synthesis(self, spec: dict, sub: Substrate) -> Synthesis:
        f0, z0, k = spec["f0"], spec["z0"], spec["k"]
        z2, z3 = self.impedances(z0, k)
        wf = sub.width(z0, f0)
        syn = Synthesis()
        for n, z in (("2", z2), ("3", z3)):
            w = sub.width(z, f0)
            syn.variables.append(Variable(f"Wt{n}", w, f"transformer to port {n}: width, {z:.1f} ohm"))
            syn.variables.append(Variable(f"Lt{n}", sub.lambda_g(w, f0) / 4 - wf / 2,
                                          f"transformer to port {n}: length, lambda_g/4 from the tee centre"))
        syn.variables.append(Variable("Wf", wf, f"feed width, {z0:g} ohm", include=False))
        syn.variables.append(Variable("lf", max(sub.lambda_g(wf, f0) / 8, 2 * sub.h), "feed line length",
                                      include=False))
        syn.note = (f"Power ratio K = P3/P2 = {k:g}: the input splits into {z0 * (1 + k):.1f} ohm and "
                    f"{z0 * (1 + k) / k:.1f} ohm, transformed to {z0:g} ohm by {z2:.1f} and {z3:.1f} ohm quarter-wave "
                    "lines. Port 1 in (bottom), 2 left, 3 right.")
        return syn

    def circuit(self, spec: dict, sub: Substrate, syn: Synthesis, name: str):
        from ..circuit import AUTO
        d = new_circuit(name, sub, syn)
        d.settings[AUTO] = "False"
        s = Schematic()
        s.parts.append(substrate_part(sub, -200, -120))
        sp = {"Subst": "Sub1"}
        # the tee with its branch (pin 3) pointing down to the input, the transformers to the left and right
        t = s.add("T1", "MTEE", 0, 0, 0, False, **sp, W1="Wt2", W2="Wt3", W3="Wf")
        feed1 = s.add("Feed1", "MLIN", 0, 110, 90, **sp, W="Wf", L="lf")
        s.net("in", s.pin(t, 2), s.pin(feed1, "top"))
        s.port(1, f"{spec['z0']:g}ohm", s.pin(feed1, "bottom"), "right")
        for n, side, dx in (("2", "left", -1), ("3", "right", 1)):
            tr = s.add(f"MS{n}", "MLIN", dx * 110, 0, 0, **sp, W=f"Wt{n}", L=f"Lt{n}")
            fd = s.add(f"Feed{n}", "MLIN", dx * 230, 0, 0, **sp, W="Wf", L="lf")
            inner, outer = ("right", "left") if side == "left" else ("left", "right")
            s.net(f"t{n}", s.pin(t, 0 if side == "left" else 1), s.pin(tr, inner))
            s.net(f"f{n}", s.pin(tr, outer), s.pin(fd, inner))
            s.port(int(n), f"{spec['z0']:g}ohm", s.pin(fd, outer), side)
        s.build(d)
        return d

    def goals(self, spec: dict) -> list[dict]:
        a, b = band(spec["f0"], spec["bw"])
        k, tol = spec["k"], spec["tol"]
        p2, p3 = 10 * math.log10(1 / (1 + k)), 10 * math.log10(k / (1 + k))
        return [goal("dB(S(1,1))", a, b, "<=", -spec["rl"]),
                goal("dB(S(2,1))", a, b, ">=", p2 - tol), goal("dB(S(2,1))", a, b, "<=", p2 + tol),
                goal("dB(S(3,1))", a, b, ">=", p3 - tol), goal("dB(S(3,1))", a, b, "<=", p3 + tol)]

    def sweep(self, spec: dict) -> tuple[float, float, int]:
        a, b = band(spec["f0"], max(2 * spec["bw"], 60))
        return a, b, 201


PACKAGES = ("Auto", "0201", "0402", "0603", "0805", "1206", "Sheet")


def resistor_package(spec: dict) -> str:
    """The chip size of the isolation resistor: chosen, or by frequency (a 0603 is about 1.6 mm long, a few
    hundredths of a wavelength at 4 GHz, too long higher up); "" for a plain sheet without pads."""
    pick = PACKAGES[int(spec.get("pkg", 0))]
    if pick == "Sheet":
        return ""
    if pick != "Auto":
        return pick
    f0 = spec["f0"]
    return "0603" if f0 < 4 else "0402" if f0 < 10 else "0201"


class Wilkinson(Structure):
    """Wilkinson divider (Pozar 7.3), equal or unequal. Equal: two quarter-wave arms of Z0 sqrt(2) and a resistor of
    2 Z0 between the outputs. Unequal (power ratio k = P3/P2 = K^2): arms of Z03 = Z0 sqrt((1 + K^2) / K^3) and
    Z02 = K^2 Z03, a resistor of Z0 (K + 1/K) and quarter-wave transformers of Z0 sqrt(K) and Z0 / sqrt(K) from the
    outputs (Z0 K and Z0 / K) to Z0. The arms go up and down from the input tee, turn and run parallel; the resistor
    bridges their ends, so both arms end at the same x (the risers make up the different electrical lengths)."""
    key = "wilkinson"
    title = "Wilkinson divider"
    category = "divider"
    description = "Equal or unequal split, isolated and matched outputs"
    use = "Splitting with isolated, matched outputs"
    status = AVAILABLE
    ports = 3
    fields = (
        Field("f0", "Centre frequency", 2.45, "GHz", 0.05, 100),
        Field("k", "Power ratio P3/P2", 1.0, "", 0.1, 10, 3,
              help="1 for an equal split; for example 2 sends two thirds of the power to port 3"),
        Field("z0", "Port impedance", 50.0, "ohm", 5, 300, 1),
        Field("bw", "Bandwidth", 20.0, "%", 1, 60, 1),
        Field("rl", "Return loss at all ports", 20.0, "dB", 6, 50, 1),
        Field("iso", "Isolation of the outputs", 20.0, "dB", 6, 50, 1),
        Field("tol", "Split tolerance", 0.3, "dB", 0.05, 3, 2, help="Around the ideal split, the losses included"),
        Field("pkg", "Resistor package", 0, choices=PACKAGES,
              help="Unequal split: the chip of the isolation resistor on its pads in the 3D layout. Auto: 0603 below "
                   "4 GHz, 0402 up to 10 GHz, 0201 above; Sheet: a lumped sheet across the gap, without pads"),
    )

    def default_name(self, spec: dict) -> str:
        return f"Wilkinson_{spec['f0']:g}GHz"

    @staticmethod
    def unequal(spec: dict) -> bool:
        return abs(spec.get("k", 1.0) - 1) > 1e-9

    @staticmethod
    def impedances(z0: float, k: float) -> tuple[float, float, float, float, float]:
        """(arm to port 2, arm to port 3, resistor, transformer to port 2, transformer to port 3) for the power
        ratio k = P3/P2 (Pozar 7.3, K^2 = k)."""
        kk = math.sqrt(k)
        z3 = z0 * math.sqrt((1 + k) / kk ** 3)
        return k * z3, z3, z0 * (kk + 1 / kk), z0 * math.sqrt(kk), z0 / math.sqrt(kk)

    def synthesis(self, spec: dict, sub: Substrate) -> Synthesis:
        if self.unequal(spec):
            return self._synthesis_unequal(spec, sub)
        f0, z0 = spec["f0"], spec["z0"]
        za = z0 * math.sqrt(2)
        wa, wf = sub.width(za, f0), sub.width(z0, f0)
        la = max(0.5, 2 * sub.min_feature)
        # arm: half the input tee, the riser la, the corner, the run lb and half the output tee
        lb = sub.lambda_g(wa, f0) / 4 - wf / 2 - la - wa - wa / 2
        syn = Synthesis([
            Variable("Wa", wa, f"arm width, {za:.1f} ohm"),
            Variable("Lb", lb, "arm run: lambda_g/4 less the riser, the corner and the tees"),
            Variable("La", la, "riser of each arm (sets the resistor length 2 La + Wa)", include=False),
            Variable("Wf", wf, f"feed width, {z0:g} ohm", include=False),
            Variable("lf", max(sub.lambda_g(wf, f0) / 8, 2 * sub.h), "feed line length", include=False),
        ])
        syn.note = (f"Arms of Z0 sqrt(2) = {za:.1f} ohm, a quarter guided wavelength from the input tee to the "
                    f"resistor; resistor 2 Z0 = {2 * z0:g} ohm (a lumped sheet of 2 La + Wa in 3D). Port 1 in (left), "
                    "2 and 3 out (right, top and bottom).")
        if lb < 2 * wa:
            syn.warnings.append("The arms are too short for the riser and the corner: use a lower frequency")
        return syn

    def _synthesis_unequal(self, spec: dict, sub: Substrate) -> Synthesis:
        f0, z0, k = spec["f0"], spec["z0"], spec["k"]
        z2, z3, r, zt2, zt3 = self.impedances(z0, k)
        wf = sub.width(z0, f0)
        wa = {2: sub.width(z2, f0), 3: sub.width(z3, f0)}
        wt = {2: sub.width(zt2, f0), 3: sub.width(zt3, f0)}
        q = {n: sub.lambda_g(wa[n], f0) / 4 for n in (2, 3)}
        la = max(0.5, 2 * sub.min_feature)
        # arm n from the centre of the input tee to the centre of its output tee: wf/2 + La_n + 1.5 Wa_n + Lb_n.
        # Both arms end at the same x (Lb3 = Lb2 + Wa2 - Wa3), so the resistor bridges them straight; the risers
        # La_n make up the different quarter wavelengths, the shorter one at the smallest riser
        rest = {2: q[2] - wf / 2 - 1.5 * wa[2], 3: q[3] - wf / 2 - 0.5 * wa[3] - wa[2]}
        lb = min(rest.values()) - la
        # the chip of the resistor must fit between the ends of the output tees (each as wide as its wider line):
        # otherwise both risers grow and the runs shrink by as much, so the arms keep their length
        pkg = resistor_package(spec)
        if pkg:
            from ..footprints import CHIPS
            gap_c, pad_l = CHIPS[pkg][:2]
            span = gap_c + 2 * pad_l + 2 * sub.min_feature
            ends = wf + sum(rest.values()) - 2 * lb + (wa[2] + wa[3]) / 2 \
                - (max(wa[2], wt[2]) + max(wa[3], wt[3])) / 2
            if ends < span:
                lb -= (span - ends) / 2
        syn = Synthesis([
            Variable("Wa2", wa[2], f"arm to port 2: width, {z2:.1f} ohm"),
            Variable("Wa3", wa[3], f"arm to port 3: width, {z3:.1f} ohm"),
            Variable("Lb", lb, "arm run to port 2 (the run to port 3 ends at the same x: Lb + Wa2 - Wa3)"),
            Variable("La2", rest[2] - lb, "riser of the arm to port 2"),
            Variable("La3", rest[3] - lb, "riser of the arm to port 3"),
            Variable("Wt2", wt[2], f"transformer to port 2: width, {zt2:.1f} ohm"),
            Variable("Lt2", sub.lambda_g(wt[2], f0) / 4, "transformer to port 2: length, lambda_g/4"),
            Variable("Wt3", wt[3], f"transformer to port 3: width, {zt3:.1f} ohm"),
            Variable("Lt3", sub.lambda_g(wt[3], f0) / 4, "transformer to port 3: length, lambda_g/4"),
            Variable("R_iso", r, "isolation resistor", unit="ohm"),
            Variable("Wf", wf, f"feed width, {z0:g} ohm", include=False),
            Variable("lf", max(sub.lambda_g(wf, f0) / 8, 2 * sub.h), "feed line length", include=False),
        ])
        syn.note = (f"Power ratio k = P3/P2 = {k:g} (K = {math.sqrt(k):.4g}): arms of {z2:.1f} ohm (port 2) and "
                    f"{z3:.1f} ohm (port 3), a quarter guided wavelength each; resistor {r:.1f} ohm between their ends "
                    f"(a lumped sheet in 3D across the gap between the arms); the outputs ({z0 * math.sqrt(k):.1f} and "
                    f"{z0 / math.sqrt(k):.1f} ohm) are brought to {z0:g} ohm by {zt2:.1f} and {zt3:.1f} ohm "
                    f"quarter-wave transformers. Resistor package: {resistor_package(spec) or 'a sheet without pads'}. "
                    "Port 1 in (left), 2 and 3 out (right, top and bottom). The 3D solves "
                    "include what the circuit leaves out (the resistor across the gap, the junctions): the "
                    "multi-fidelity optimization corrects for it.")
        if lb < 2 * max(wa.values()):
            syn.warnings.append("The arms are too short for the risers and the corners: use a lower frequency")
        return syn

    def circuit(self, spec: dict, sub: Substrate, syn: Synthesis, name: str):
        if self.unequal(spec):
            return self._circuit_unequal(spec, sub, syn, name)
        from ..circuit import AUTO
        d = new_circuit(name, sub, syn, {"R_iso": f"{2 * spec['z0']:g}ohm"})
        d.settings[AUTO] = "False"
        s = Schematic()
        s.parts.append(substrate_part(sub, -200, -260))
        sp = {"Subst": "Sub1"}
        z = f"{spec['z0']:g}ohm"
        feed1 = s.add("Feed1", "MLIN", 0, 0, 0, **sp, W="Wf", L="lf")
        t1 = s.add("T1", "MTEE", 70, 0, 90, False, **sp, W1="Wa", W2="Wa", W3="Wf")
        s.net("in", s.pin(feed1, "right"), s.pin(t1, 2))
        s.port(1, z, s.pin(feed1, "left"), "left")
        ends = []
        for n, sy in ((2, -1), (3, 1)):
            riser = s.add(f"MSr{n}", "MLIN", 70, sy * 70, 90, **sp, W="Wa", L="La")
            corner = s.add(f"C{n}", "MCORN", 70, sy * 140, 270 if sy < 0 else 90, sy > 0, **sp, W="Wa")
            run = s.add(f"MS{n}", "MLIN", 140, sy * 140, 0, **sp, W="Wa", L="Lb")
            tee = s.add(f"T{n}", "MTEE", 210, sy * 140, 0, sy > 0, **sp, W1="Wa", W2="Wf", W3="Wa")
            feed = s.add(f"Feed{n}", "MLIN", 280, sy * 140, 0, **sp, W="Wf", L="lf")
            s.net(f"r{n}", s.pin(t1, 0 if sy < 0 else 1), s.pin(riser, "bottom" if sy < 0 else "top"))
            s.net(f"c{n}", s.pin(riser, "top" if sy < 0 else "bottom"), s.pin(corner, 0))
            s.net(f"a{n}", s.pin(corner, 1), s.pin(run, "left"))
            s.net(f"t{n}", s.pin(run, "right"), s.pin(tee, 0))
            s.net(f"o{n}", s.pin(tee, 1), s.pin(feed, "left"))
            s.port(n, z, s.pin(feed, "right"), "right")
            ends.append(s.pin(tee, 2))
        res = s.add("R1", "R", 210, 0, 90, R="R_iso", Gap="2*La + Wa")
        s.net("ru", ends[0], s.pin(res, "top"))
        s.net("rd", ends[1], s.pin(res, "bottom"))
        s.build(d)
        return d

    def _circuit_unequal(self, spec: dict, sub: Substrate, syn: Synthesis, name: str):
        """As the equal divider, with an arm and a transformer of its own to each output; the run to port 3 is
        Lb + Wa2 - Wa3 long, so that the two arms end at the same x."""
        from ..circuit import AUTO
        d = new_circuit(name, sub, syn)
        d.settings[AUTO] = "False"
        s = Schematic()
        s.parts.append(substrate_part(sub, -200, -260))
        sp = {"Subst": "Sub1"}
        z = f"{spec['z0']:g}ohm"
        feed1 = s.add("Feed1", "MLIN", 0, 0, 0, **sp, W="Wf", L="lf")
        t1 = s.add("T1", "MTEE", 70, 0, 90, False, **sp, W1="Wa2", W2="Wa3", W3="Wf")
        s.net("in", s.pin(feed1, "right"), s.pin(t1, 2))
        s.port(1, z, s.pin(feed1, "left"), "left")
        # both outputs end on the board edge: the feed after the shorter transformer is longer by the difference
        # (the tee of each output is Wa_n wide along the line)
        d2 = syn.value("Wa3") / 2 + syn.value("Lt3") - syn.value("Wa2") / 2 - syn.value("Lt2")
        feeds = {2: "lf + (Wa3 - Wa2)/2 + Lt3 - Lt2", 3: "lf"} if d2 >= 0 else \
            {2: "lf", 3: "lf + (Wa2 - Wa3)/2 + Lt2 - Lt3"}
        ends = []
        for n, sy in ((2, -1), (3, 1)):
            wa = f"Wa{n}"
            riser = s.add(f"MSr{n}", "MLIN", 70, sy * 70, 90, **sp, W=wa, L=f"La{n}")
            corner = s.add(f"C{n}", "MMBEND", 70, sy * 140, 270 if sy < 0 else 90, sy > 0, **sp, W=wa)
            run = s.add(f"MS{n}", "MLIN", 140, sy * 140, 0, **sp, W=wa, L="Lb" if n == 2 else "Lb + Wa2 - Wa3")
            tee = s.add(f"T{n}", "MTEE", 210, sy * 140, 0, sy > 0, **sp, W1=wa, W2=f"Wt{n}", W3=wa)
            tr = s.add(f"MSt{n}", "MLIN", 290, sy * 140, 0, **sp, W=f"Wt{n}", L=f"Lt{n}")
            feed = s.add(f"Feed{n}", "MLIN", 380, sy * 140, 0, **sp, W="Wf", L=feeds[n])
            s.net(f"r{n}", s.pin(t1, 0 if sy < 0 else 1), s.pin(riser, "bottom" if sy < 0 else "top"))
            s.net(f"c{n}", s.pin(riser, "top" if sy < 0 else "bottom"), s.pin(corner, 0))
            s.net(f"a{n}", s.pin(corner, 1), s.pin(run, "left"))
            s.net(f"t{n}", s.pin(run, "right"), s.pin(tee, 0))
            s.net(f"o{n}", s.pin(tee, 1), s.pin(tr, "left"))
            s.net(f"f{n}", s.pin(tr, "right"), s.pin(feed, "left"))
            s.port(n, z, s.pin(feed, "right"), "right")
            ends.append(s.pin(tee, 2))
        # the chip on its pads, centred between the arm ends and joined to them by short leads
        pkg = resistor_package(spec)
        res = s.add("R1", "R", 210, 0, 90, R="R_iso", **({"Footprint": f"R_{pkg}"} if pkg else {}))
        s.net("ru", ends[0], s.pin(res, "top"))
        s.net("rd", ends[1], s.pin(res, "bottom"))
        s.build(d)
        return d

    def goals(self, spec: dict) -> list[dict]:
        a, b = band(spec["f0"], spec["bw"])
        k, tol = spec.get("k", 1.0), spec["tol"]
        p2, p3 = 10 * math.log10(1 / (1 + k)), 10 * math.log10(k / (1 + k))
        out = [goal(f"dB(S({i},{i}))", a, b, "<=", -spec["rl"]) for i in (1, 2, 3)]
        out.append(goal("dB(S(3,2))", a, b, "<=", -spec["iso"]))
        for o, p in ((2, p2), (3, p3)):
            out += [goal(f"dB(S({o},1))", a, b, ">=", p - tol), goal(f"dB(S({o},1))", a, b, "<=", p + tol)]
        return out

    def sweep(self, spec: dict) -> tuple[float, float, int]:
        a, b = band(spec["f0"], max(2 * spec["bw"], 60))
        return a, b, 201
