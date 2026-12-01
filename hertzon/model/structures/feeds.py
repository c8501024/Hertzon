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
        Field("z0", "Port impedance", 50.0, "ohm", 5, 300, 1),
        Field("bw", "Bandwidth", 10.0, "%", 1, 60, 1),
        Field("rl", "Return loss at the input", 20.0, "dB", 6, 50, 1),
        Field("tol", "Amplitude balance", 0.5, "dB", 0.05, 3, 2,
              help="Largest difference of any output from output 1 (port 2)"),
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
        return f"CorporateFeed{self.count(spec)}_{spec['f0']:g}GHz"

    def spacing(self, spec: dict) -> float:
        """Element spacing in mm."""
        return spec["d"] * 299.792458 / spec["f0"]

    def synthesis(self, spec: dict, sub: Substrate) -> Synthesis:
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
        if n >= 32:
            syn.warnings.append(f"{n} outputs: the 3D design spans about {n * spec['d']:.0f} wavelengths, too large for "
                                "a full-wave solve on a usual computer; optimize the circuit (multi-fidelity off)")
        if d / 2 - wq / 2 - wf / 2 < 2 * sub.min_feature:
            syn.warnings.append("The element spacing is too small for the tees of the last level: use a larger one")
        return syn

    def circuit(self, spec: dict, sub: Substrate, syn: Synthesis, name: str):
        from ..circuit import AUTO
        n, levels = self.count(spec), self.levels(spec)
        d = new_circuit(name, sub, syn)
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
        ports = []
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
                    arm = s.add(f"MS{tag}_{j + 1}", "MLIN", x + sx * (half // 2 + 15), y, 0, **sp, W="Wf",
                                L=f"{m:g}*d - Wq{lv}/2 - Wf/2")
                    bx = x + sx * half
                    # bend: the arm comes in from the tee side, the line leaves upward
                    bend = s.add(f"B{tag}_{j + 1}", "MMBEND", bx, y, 180 if sx < 0 else 0, sx > 0, **sp, W="Wf")
                    s.net(f"a{tag}_{j + 1}", s.pin(tee, 0 if sx < 0 else 1),
                          s.pin(arm, "right" if sx < 0 else "left"))
                    s.net(f"b{tag}_{j + 1}", s.pin(arm, "left" if sx < 0 else "right"),
                          s.pin(bend, "right" if sx < 0 else "left"))
                    last = lv == levels
                    up = s.add(f"MSr{tag}_{j + 1}", "MLIN", bx, y - 100, 90, **sp, W="Wf", L="lf" if last else "Lr")
                    s.net(f"u{tag}_{j + 1}", s.pin(bend, "top"), s.pin(up, "bottom"))
                    if last:
                        ports.append((bx, s.pin(up, "top")))
                    else:
                        nxt[bx] = s.pin(up, "top")
            stems = nxt
        for i, (_, at) in enumerate(sorted(ports)):
            s.port(i + 2, z, at, "right")
        s.build(d)
        return d

    def goals(self, spec: dict) -> list[dict]:
        """Match at the input, and every output against the first one in amplitude and phase. The tree is
        symmetric, so the circuit meets the balance by itself; the 3D solves show what the coupling of the lines
        does to it. The level of the outputs, -10 log10(N) dB less the line losses, follows from the match."""
        a, b = band(spec["f0"], spec["bw"])
        n, tol, ptol = self.count(spec), spec["tol"], spec["ptol"]
        out = [goal("dB(S(1,1))", a, b, "<=", -spec["rl"])]
        for o in range(3, n + 2):
            out += [goal(f"dB(S({o},1)/S(2,1))", a, b, ">=", -tol), goal(f"dB(S({o},1)/S(2,1))", a, b, "<=", tol),
                    goal(f"ang_deg(S({o},1)/S(2,1))", a, b, ">=", -ptol),
                    goal(f"ang_deg(S({o},1)/S(2,1))", a, b, "<=", ptol)]
        return out

    def sweep(self, spec: dict) -> tuple[float, float, int]:
        a, b = band(spec["f0"], max(2 * spec["bw"], 40))
        return a, b, 201
