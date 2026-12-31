"""Tools > Transmission Line Calculator: analysis, simulation and synthesis of the common transmission lines and guides.

A calculator only: it takes the cross-section and the substrate and returns the impedance, the effective
permittivity, the guided wavelength, the losses and the electrical length; or it finds the one dimension that
gives a wanted impedance (or cutoff frequency). Nothing is written into the project.

The closed forms are those of the circuit simulator (hertzon.solver.tlines): microstrip, coupled microstrip,
stripline, coplanar waveguide with and without a ground plane, and coaxial line. Added here: rectangular waveguide
(TE10, exact; conductor loss after Pozar), the substrate integrated waveguide (SIW), modelled as the dielectric
filled waveguide of the effective width after Deslandes and Wu (2006), W_eff = W - 1.08 d^2/p + 0.1 d^2/W, valid
for p/lambda_c < 0.25, with the rule p <= 2d for low leakage, and the first higher mode of the lines
(higher_mode). Sources, accuracy and limits of all formulas: docs/LINE_FORMULAS.md.

The planar lines can also be simulated (simulate): the cross-section with the metal thickness and, if wanted, a solder
mask, solved with the FEM mode solver at the frequency (hertzon.solver.xsection).

All values are SI (metres, hertz, ohm, S/m); the loss is in dB/m."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..solver import tlines as TL

C0 = TL.C0
ETA0 = TL.ETA0
NP_TO_DB = 20 / math.log(10)


@dataclass(frozen=True)
class Param:
    key: str
    label: str
    default: str
    kind: str = "length"        # length | number | conductivity | choice
    tip: str = ""
    zero: bool = False          # a length that may be 0
    choices: tuple[str, ...] = ()
    model: str = ""             # only with this roughness model


@dataclass(frozen=True)
class LineType:
    name: str
    params: tuple[Param, ...]
    targets: tuple[str, ...]            # what synthesis can aim at ("Z0", "Z0e", "fc")
    solvable: tuple[str, ...]           # the dimensions synthesis may change
    note: str = ""
    substrate: bool = True              # has Er / TanD (the dielectric between the conductors)
    simulated: tuple[str, ...] = ()     # the cross-sections of a simulation (xsection.XSec.kind), one per mode
    exact: str = ""                     # why there is no simulation


# a solder mask on laminate and copper; the formulas do not know it, the simulation does
MASK = (Param("Tm", "Thickness", "0um", tip="Thickness of the solder mask on the laminate and on the copper (0: none)"),
        Param("ErM", "Permittivity", "3.5", "number", "Permittivity of the solder mask"),
        Param("TanDM", "Loss tangent", "0.025", "number", "Loss tangent of the solder mask"))

HJ, HURAY = "Hammerstad-Jensen", "Huray"
ROUGH = (
    Param("RoughnessModel", "Roughness model", HJ, "choice",
          "Hammerstad-Jensen: from the RMS roughness, at most twice the loss of smooth metal. Huray: from nodules on the "
          "surface, for rough foil at high frequencies; it also raises the phase and Z0 a little", choices=(HJ, HURAY)),
    Param("Rq", "Surface roughness (RMS)", "0um",
          tip="RMS roughness of all metal surfaces; it increases the conductor loss. 0: smooth", zero=True, model=HJ),
    Param("NoduleRadius", "Nodule radius", "0.5um", tip="Radius of the nodules on all metal surfaces (typically 0.3 to "
          "1 um)", model=HURAY),
    Param("SurfaceRatio", "Hall-Huray surface ratio", "2.9", "number",
          "Surface of all nodules relative to the flat area below them. 0: smooth", model=HURAY))

_SUB = (Param("Er", "Permittivity Er", "3.66", "number"),
        Param("TanD", "Loss tangent", "0.0037", "number"),
        Param("Cond", "Conductivity", "5.8e7", "conductivity", "S/m of the metal (copper 5.8e7)"), *ROUGH)

TYPES: dict[str, LineType] = {t.name: t for t in (
    LineType("Microstrip",
             (Param("W", "Strip width W", "1.1mm"), Param("H", "Substrate height H", "0.508mm"),
              Param("T", "Metal thickness T", "35um")) + _SUB,
             ("Z0",), ("W", "H"),
             "Hammerstad-Jensen with strip thickness, dispersion after Kirschning and Jansen. No solder mask.",
             simulated=("MS",)),
    LineType("Coupled microstrip",
             (Param("W", "Strip width W", "1mm"), Param("S", "Gap S", "0.3mm"),
              Param("H", "Substrate height H", "0.508mm"), Param("T", "Metal thickness T", "35um")) + _SUB,
             ("Z0e", "Z0o"), ("W", "S"),
             "Even and odd modes after Kirschning and Jansen, with the side walls of thick strips. Differential "
             "impedance 2 Z0o, common mode Z0e/2. Air in the gap, no solder mask.",
             simulated=("CMSE", "CMSO")),
    LineType("Stripline",
             (Param("W", "Strip width W", "0.4mm"), Param("B", "Ground spacing B", "1mm"),
              Param("T", "Metal thickness T", "17um")) + _SUB,
             ("Z0",), ("W", "B"),
             "Centred strip between two ground planes: thick strip after Wheeler, exact without thickness (Cohn).",
             simulated=("SL",)),
    LineType("Coplanar waveguide",
             (Param("W", "Centre strip W", "1mm"), Param("S", "Gap S", "0.2mm"),
              Param("H", "Substrate height H", "0.508mm"), Param("T", "Metal thickness T", "35um")) + _SUB,
             ("Z0",), ("W", "S"),
             "No ground plane under the substrate. Conformal mapping with the side walls of the gaps, dispersion "
             "after Frankel. Air in the gaps, no solder mask.",
             simulated=("CPW",)),
    LineType("Grounded coplanar waveguide",
             (Param("W", "Centre strip W", "1mm"), Param("S", "Gap S", "0.2mm"),
              Param("H", "Substrate height H", "0.508mm"), Param("T", "Metal thickness T", "35um")) + _SUB,
             ("Z0",), ("W", "S"),
             "Ground plane under the substrate (conductor backed), with vias to the top grounds beside the gaps. "
             "Air in the gaps, no solder mask.",
             simulated=("GCPW",)),
    LineType("Coaxial line",
             (Param("Di", "Inner diameter", "1.27mm"), Param("Do", "Outer diameter (inside)", "4.11mm"))
             + _SUB, ("Z0",), ("Di", "Do"), "Exact TEM line.",
             exact="The formulas of the coaxial line are exact."),
    LineType("Rectangular waveguide",
             (Param("A", "Broad wall a", "22.86mm"), Param("Bw", "Narrow wall b", "10.16mm"),
              Param("Er", "Filling Er", "1", "number"), Param("TanD", "Loss tangent", "0", "number"),
              Param("Cond", "Conductivity", "5.8e7", "conductivity", "S/m of the walls"), *ROUGH),
             ("fc",), ("A",), "TE10 mode, exact. Impedance is the wave impedance Z_TE and the power-voltage Z_PV.",
             exact="The formulas of the rectangular waveguide are exact."),
    LineType("SIW",
             (Param("W", "Via row spacing W", "11mm", tip="centre to centre of the two via rows"),
              Param("D", "Via diameter d", "0.6mm"), Param("P", "Via pitch p", "1mm"),
              Param("H", "Substrate height H", "0.508mm")) + _SUB,
             ("fc",), ("W",),
             "Substrate integrated waveguide as the filled waveguide of width W_eff (Deslandes-Wu); leakage "
             "between the vias is not included, so keep p ≤ 2d and p < λc/4.",
             exact="An SIW has no constant cross-section: simulate it as a 3D design with its vias."),
)}


def used(kind: str, v: dict) -> tuple[Param, ...]:
    """The parameters of a line that count for its values v: those of the other roughness model do not."""
    return tuple(p for p in TYPES[kind].params if p.model in ("", v.get("RoughnessModel", HJ)))


def defaults(kind: str, ev) -> dict:
    """The values (SI) of a line with nothing entered."""
    return {p.key: p.default if p.kind == "choice" else ev.length(p.default) if p.kind == "length" else ev.value(p.default)
            for p in used(kind, {})}


@dataclass
class Result:
    rows: list[tuple[str, str]] = field(default_factory=list)      # (label, formatted value) for the dialog
    values: dict[str, float] = field(default_factory=dict)         # raw SI values by key
    warnings: list[str] = field(default_factory=list)


def _fmt_len(v: float) -> str:
    if not math.isfinite(v):
        return "-"
    a = abs(v)
    if a >= 1:
        return f"{v:.4g} m"
    if a >= 1e-3:
        return f"{v * 1e3:.4g} mm"
    return f"{v * 1e6:.4g} um"


def _fmt_f(v: float) -> str:
    if not math.isfinite(v):
        return "-"
    if v >= 1e9:
        return f"{v / 1e9:.4g} GHz"
    if v >= 1e6:
        return f"{v / 1e6:.4g} MHz"
    return f"{v:.4g} Hz"


def _about(f: float) -> str:
    return "about " + _fmt_f(float(f"{f:.3g}")) if math.isfinite(f) else "none"


def _waveguide(f: float, a: float, b: float, er: float, tand: float, cond: float, rq: float = 0.0,
               huray: tuple[float, float] | None = None) -> dict:
    """TE10 of a filled rectangular waveguide: cutoffs, beta, wave impedances and attenuation. The added reactance of
    Huray walls makes the guide a little wider: beta^2 grows by 2 beta times what the reactance adds to beta."""
    k = 2 * math.pi * f * math.sqrt(er) / C0
    eta = ETA0 / math.sqrt(er)
    fc10 = C0 / (2 * a * math.sqrt(er))
    out = {"fc10": fc10, "fc20": 2 * fc10,
               "fc01": C0 / (2 * b * math.sqrt(er)) if b > 0 else math.inf}
    if f <= fc10:
        out.update(beta=0.0, alpha=math.inf, zte=math.inf, zpv=math.inf, eeff=0.0)
        return out
    kc = math.pi / a
    beta = math.sqrt(k * k - kc * kc)
    ad = k * k * tand / (2 * beta)
    rs = TL.surface_resistance(f, TL.loss_conductivity(f, cond, rq) if huray is None else cond)
    ac = rs / (a ** 3 * b * beta * k * eta) * (2 * b * math.pi ** 2 + a ** 3 * k * k) if b > 0 else 0.0
    if huray is not None:
        loss, added = TL.rough_surface(f, cond, huray=huray)
        s = math.sqrt(1 + 2 * ac * added / beta)
        beta, ad, ac = beta * s, ad / s, ac * loss / s
    zte = eta * k / beta
    out.update(beta=beta, alpha=ad + ac, alpha_d=ad, alpha_c=ac, zte=zte, zpv=2 * b / a * zte,
               eeff=(beta * C0 / (2 * math.pi * f)) ** 2)
    return out


def siw_width(w: float, d: float, p: float) -> float:
    """Effective width of the equivalent waveguide (Deslandes and Wu, 2006)."""
    return w - 1.08 * d * d / p + 0.1 * d * d / w


# how to move the first higher mode up: what to change, its dimension, what to keep
SCALE = {"Microstrip": ("thinner substrate", "H", " with the same W/H"),
         "Coupled microstrip": ("thinner substrate", "H", " with the same W/H and S/H"),
         "Stripline": ("smaller ground spacing", "B", " with the same W/B"),
         "Coplanar waveguide": ("thinner substrate", "H", ""),
         "Grounded coplanar waveguide": ("thinner substrate", "H", " with the same W/H and S/H"),
         "Coaxial line": ("smaller line", "Do", " with the same Di/Do")}


SIMULATED_TO = 1.2          # a simulation goes a little above the first higher mode, which is only known approximately


def higher_mode(kind: str, v: dict[str, float]) -> tuple[float, str]:
    """(cutoff in Hz, name) of the first higher mode of a line, approximately: where the strip is half a wavelength
    wide in the dielectric (the fringing field counts as 0.4 H on both sides), or where the substrate itself guides
    a wave. TM0 of a substrate has no cutoff; it counts from where it runs as fast as the line and takes its power."""
    n = math.sqrt(v["Er"])
    if kind == "Coaxial line":
        return C0 / (math.pi * (v["Di"] + v["Do"]) / 2 * n), "TE11"
    if kind == "Stripline":
        return min((C0 / (n * (2 * v["W"] + math.pi * v["B"] / 2)), "half a wave across the strip"),
                   (C0 / (2 * n * v["B"]), "half a wave between the grounds"))
    h = v["H"]
    found = []
    if kind != "Coplanar waveguide":
        found.append((C0 / (n * (2 * v["W"] + 0.8 * h)), "half a wave across the strip"))
    if kind == "Grounded coplanar waveguide":           # the top grounds and their vias close the substrate
        found.append((C0 / (2 * n * h), "half a wave across the substrate"))
    elif v["Er"] > 1:
        q = h * math.sqrt(v["Er"] - 1)
        found += [(C0 / (4 * q), "TE1 wave of the substrate"),
                  (C0 * math.atan(v["Er"]) / (math.sqrt(2) * math.pi * q), "TM0 wave of the substrate")]
    return min(found) if found else (math.inf, "")


def _limits(kind: str, v: dict[str, float], f: float) -> list[str]:
    """Warnings: first higher mode and the range of the formulas."""
    out = []
    fc, name = higher_mode(kind, v)
    if f > fc:
        what, key, keep = SCALE[kind]
        size = float(f"{0.8 * v[key] * fc / f:.2g}")    # all sizes scale with 1/f; 20 % away from the cutoff
        out.append(f"Above the first higher mode, {_about(fc)} ({name}): the line carries more than one mode and the "
                   f"values no longer hold. With a {what} the mode starts higher: {key} of about {_fmt_len(size)} or "
                   f"less{keep}.")
    elif kind == "Microstrip" and f * v["H"] > 0.1 * C0:
        out.append("H is more than a tenth of the wavelength in air: beyond the range of the dispersion formulas.")
    elif kind == "Coupled microstrip" and f * v["H"] > 25e6:
        out.append("f times H is more than 25 GHz mm: beyond the range of the dispersion formulas.")
    depth = 1 / math.sqrt(math.pi * f * TL.MU0 * v["Cond"]) if v["Cond"] > 0 else 0.0
    if 0 < v.get("T", 0) < depth:
        out.append(f"T is less than the skin depth ({_fmt_len(depth)}): the loss is higher than shown.")
    elif 0 < v.get("T", 0) < 3 * depth:
        out.append(f"T is less than three skin depths ({_fmt_len(3 * depth)}): the loss is less accurate.")
    return out


def roughness(v: dict) -> dict:
    """The roughness of the metal for hertzon.solver.tlines: rq, or huray with that model."""
    if v.get("RoughnessModel", HJ) != HURAY:
        return {"rq": v.get("Rq", 0.0), "huray": None}
    if v["NoduleRadius"] <= 0 or v["SurfaceRatio"] < 0:
        raise ValueError("the nodule radius must be positive, the surface ratio not negative")
    return {"rq": 0.0, "huray": (v["NoduleRadius"], v["SurfaceRatio"])}


def formulas(kind: str, v: dict[str, float], f: float) -> tuple[tuple[float, complex], ...]:
    """(Z0, gamma) of every mode of a line from the closed forms: one, or even and odd mode of coupled microstrip."""
    def smooth(cond: float) -> tuple[tuple[float, complex], ...]:
        sub = v["Er"], v["TanD"], cond
        if kind == "Microstrip":
            return (TL.microstrip(f, v["W"], v["H"], v["T"], *sub),)
        if kind == "Coupled microstrip":
            return TL.coupled_microstrip(f, v["W"], v["S"], v["H"], v["T"], *sub)
        if kind == "Stripline":
            return (TL.stripline(f, v["W"], v["B"], v["T"], *sub),)
        if kind == "Coaxial line":
            return (TL.coax(f, v["Di"], v["Do"], *sub),)
        return (TL.cpw(f, v["W"], v["S"], v["H"], v["T"], *sub, kind.startswith("Grounded")),)
    return TL.rough_line(smooth, f, v["Cond"], **roughness(v))


def simulate(kind: str, v: dict[str, float], f: float, mask: dict[str, float] | None = None, python: str | None = None,
             stop=None) -> tuple[tuple[float, complex], ...]:
    """(Z0, gamma) of every mode of a line, for analyze(solved=...), from the FEM mode solver on its cross-section:
    seconds, in solver processes of their own. mask: a solder mask (the values of MASK). The solver treats the metal as
    perfect; the conductor loss, and the added inductance of Huray metal, are those of the formulas for the simulated
    impedance. stop: a threading.Event that ends it (xsection.XSecStopped)."""
    from ..solver import xsection as XS
    kinds = TYPES[kind].simulated
    if not kinds:
        raise ValueError(TYPES[kind].exact)
    if v["T"] >= v.get("B", math.inf):
        raise ValueError("the strip must be thinner than the ground spacing")
    fc = higher_mode(kind, v)[0]
    if f > SIMULATED_TO * fc:
        raise ValueError(f"above {SIMULATED_TO:g} times the first higher mode ({_about(fc)}) the line has no single "
                         "impedance")
    m = (mask["Tm"], mask["ErM"], mask["TanDM"]) if mask and mask["Tm"] > 0 and kind != "Stripline" else ()
    items = [XS.XSec(k, v["W"], v.get("S", 0.0), v["B"] if k == "SL" else v["H"], v["T"], v["Er"], v["TanD"], *m)
             for k in kinds]
    tables = XS.solve_at(items, f, python, stop)
    return TL.rough_line(lambda cond: tuple(tables[x].at(f, cond) for x in items), f, v["Cond"], **roughness(v))


def analyze(kind: str, v: dict[str, float], f: float, length: float = 0.0,
            solved: tuple[tuple[float, complex], ...] | None = None) -> Result:
    """Everything the dialog shows for the line `kind` with the values v (SI) at the frequency f: from the closed
    forms, or from the impedance and the propagation constant of a simulation (solved, see simulate). With a length,
    its electrical length and loss as well."""
    r = Result()
    beta = alpha = None

    def eeff(g: complex) -> float:
        return (g.imag * C0 / (2 * math.pi * f)) ** 2
    if kind == "Microstrip":
        (z0, g), = solved or formulas(kind, v, f)
        beta, alpha = g.imag, g.real
        r.values.update(Z0=z0, eeff=eeff(g))
        r.rows += [("Z0", f"{z0:.3f} ohm"), ("Effective permittivity", f"{r.values['eeff']:.4f}")]
        if not solved:
            z0s, ee0 = TL.microstrip_static(v["W"], v["H"], v["T"], v["Er"])
            r.values.update(Z0_static=z0s, eeff_static=ee0)         # of the shape, with smooth metal
            r.rows.append(("Static Z0 / eeff", f"{z0s:.3f} ohm / {ee0:.4f}"))
        if v["W"] / v["H"] < 0.1 or v["W"] / v["H"] > 20:
            r.warnings.append("W/H outside 0.1 ... 20: the closed form is less accurate.")
    elif kind == "Coupled microstrip":
        (ze, ge), (zo, go) = solved or formulas(kind, v, f)
        eee, eeo = eeff(ge), eeff(go)
        kc = (ze - zo) / (ze + zo)
        r.values.update(Z0e=ze, Z0o=zo, eeff_e=eee, eeff_o=eeo, Zdiff=2 * zo, Z0=math.sqrt(ze * zo), k=kc)
        r.rows += [("Even mode Z0e", f"{ze:.3f} ohm"), ("Odd mode Z0o", f"{zo:.3f} ohm"),
                   ("Differential 2 Z0o", f"{2 * zo:.3f} ohm"), ("Common mode Z0e/2", f"{ze / 2:.3f} ohm"),
                   ("sqrt(Z0e Z0o)", f"{math.sqrt(ze * zo):.3f} ohm"),
                   ("Coupling", f"{kc:.4f} ({20 * math.log10(max(kc, 1e-12)):.2f} dB)"),
                   ("eeff even / odd", f"{eee:.4f} / {eeo:.4f}")]
        beta, alpha = (ge.imag + go.imag) / 2, (ge.real + go.real) / 2
        if not solved:
            r.rows.append(("λg, loss, delay", "mean of even and odd mode"))
        if not all(0.1 <= v[k] / v["H"] <= 10 for k in "WS"):
            r.warnings.append("W/H or S/H outside 0.1 ... 10: the closed form is less accurate.")
    elif kind == "Stripline":
        if v["T"] >= v["B"]:
            raise ValueError("the strip must be thinner than the ground spacing")
        (z0, g), = solved or formulas(kind, v, f)
        beta, alpha = g.imag, g.real
        r.values.update(Z0=z0, eeff=eeff(g))
        r.rows += [("Z0", f"{z0:.3f} ohm"), ("Effective permittivity", f"{r.values['eeff']:.4f}")]
    elif kind in ("Coplanar waveguide", "Grounded coplanar waveguide"):
        (z0, g), = solved or formulas(kind, v, f)
        beta, alpha = g.imag, g.real
        r.values.update(Z0=z0, eeff=eeff(g))
        r.rows += [("Z0", f"{z0:.3f} ohm"), ("Effective permittivity", f"{r.values['eeff']:.4f}")]
        if kind.startswith("Grounded") and v["W"] + 2 * v["S"] > 2 * v["H"]:
            r.warnings.append("W + 2S larger than 2H: the line behaves more like a microstrip.")
    elif kind == "Coaxial line":
        if v["Di"] >= v["Do"]:
            raise ValueError("the inner diameter must be smaller than the outer one")
        (z0, g), = formulas(kind, v, f)
        beta, alpha = g.imag, g.real
        r.values.update(Z0=z0, eeff=v["Er"], fc_te11=higher_mode(kind, v)[0])
        r.rows.append(("Z0", f"{z0:.3f} ohm"))
    elif kind in ("Rectangular waveguide", "SIW"):
        if kind == "SIW":
            w, d, p = v["W"], v["D"], v["P"]
            if not 0 < d < p:
                raise ValueError("the via diameter must be smaller than the pitch")
            a = siw_width(w, d, p)
            b = v["H"]
            r.values["W_eff"] = a
            r.rows.append(("Effective width W_eff", _fmt_len(a)))
        else:
            a, b = v["A"], v["Bw"]
        wg = _waveguide(f, a, b, v["Er"], v["TanD"], v["Cond"], **roughness(v))
        r.values.update(fc=wg["fc10"], fc20=wg["fc20"])
        r.rows += [("TE10 cutoff", _fmt_f(wg["fc10"])), ("TE20 cutoff", _fmt_f(wg["fc20"]))]
        if kind == "Rectangular waveguide":
            r.rows.append(("TE01 cutoff", _fmt_f(wg["fc01"])))
            single = min(wg["fc20"], wg["fc01"])
        else:
            single = wg["fc20"]       # TE01 does not exist in a thin SIW (b << a)
        r.rows.append(("Recommended band", f"{_fmt_f(1.25 * wg['fc10'])} ... {_fmt_f(0.95 * single)}"))
        if wg["beta"] == 0.0:
            r.warnings.append("Below the TE10 cutoff: the mode does not propagate.")
            r.rows.append(("Mode", "evanescent"))
            r.values.update(Z0=math.nan, eeff=0.0)
        else:
            beta, alpha = wg["beta"], wg["alpha"]
            r.values.update(Z0=wg["zte"], Z_PV=wg["zpv"], eeff=wg["eeff"])
            r.rows += [("Wave impedance Z_TE", f"{wg['zte']:.2f} ohm"),
                       ("Power-voltage Z_PV", f"{wg['zpv']:.2f} ohm"),
                       ("Effective permittivity", f"{wg['eeff']:.4f}")]
            if f > single:
                r.warnings.append("Above the next cutoff: more than one mode propagates.")
        if kind == "SIW":
            lc = C0 / wg["fc10"]                                # TE10 cutoff wavelength (free space)
            r.rows.append(("Rules p/d, p/lambda_c", f"{p / d:.2f} (≤ 2), {p / lc:.3f} (< 0.25)"))
            if p > 2 * d:
                r.warnings.append("p > 2d: the via fence leaks; make the vias larger or closer.")
            if p >= 0.25 * lc:
                r.warnings.append("p >= lambda_c/4: outside the validity of W_eff, radiation between the vias.")
            if p < 1.25 * d:
                r.warnings.append("p < 1.25 d: the vias nearly touch (hard to manufacture).")
    else:
        raise ValueError(f"unknown line type {kind}")
    if kind in SCALE and not solved:
        r.values["f_higher"] = higher_mode(kind, v)[0]
        r.rows.append(("First higher mode", _about(r.values["f_higher"])))
        r.warnings += _limits(kind, v, f)
    if beta:
        lg = 2 * math.pi / beta
        r.values.update(beta=beta, alpha=alpha, lambda_g=lg)
        r.rows += [("Guided wavelength", _fmt_len(lg)), ("Quarter wave", _fmt_len(lg / 4)),
                   ("Loss", f"{alpha * NP_TO_DB:.4g} dB/m = {alpha * NP_TO_DB / 1000:.4g} dB/mm")]
        rough = TL.rough_surface(f, v["Cond"], **roughness(v))[0]
        if rough > 1:
            r.values["k_rough"] = rough
            r.rows.append(("Conductor loss, rough / smooth", f"{rough:.3f}"))
        if length > 0:
            deg = math.degrees(beta * length)
            r.values.update(phase=deg)
            r.rows += [("Electrical length", f"{deg:.2f} deg"),
                       ("Loss of the length", f"{alpha * NP_TO_DB * length:.4g} dB"),
                       ("Delay", f"{length * beta / (2 * math.pi * f) * 1e12:.4g} ps")]
    return r


def length_for(kind: str, v: dict[str, float], f: float, degrees: float) -> float:
    """Physical length of `degrees` electrical length at f."""
    r = analyze(kind, v, f)
    beta = r.values.get("beta")
    if not beta:
        raise ValueError("the line does not propagate at this frequency")
    return math.radians(degrees) / beta


def _bisect(fn, x0: float, target: float) -> float:
    """x > 0 with fn(x) = target, searched on a log scale from 1e-3 x0 to 1e3 x0 (fn monotonic there)."""
    lo, hi = math.log(x0 * 1e-3), math.log(x0 * 1e3)

    def g(t):
        try:
            return fn(math.exp(t)) - target
        except (ValueError, ZeroDivisionError, OverflowError):
            return math.nan
    n = 120
    ts = [lo + (hi - lo) * i / n for i in range(n + 1)]
    gs = [g(t) for t in ts]
    for (ta, ga), (tb, gb) in zip(zip(ts, gs), zip(ts[1:], gs[1:])):
        if math.isfinite(ga) and math.isfinite(gb) and ga * gb <= 0:
            for _ in range(80):
                tm = (ta + tb) / 2
                gm = g(tm)
                if not math.isfinite(gm):
                    break
                if ga * gm <= 0:
                    tb, gb = tm, gm
                else:
                    ta, ga = tm, gm
            return math.exp((ta + tb) / 2)
    raise ValueError("no dimension found that gives this value (out of the range of the model)")


def synthesize(kind: str, v: dict[str, float], f: float, solve: str | tuple[str, str],
               targets: dict[str, float]) -> dict[str, float]:
    """The dimension(s) `solve` that give the targets, the other values kept. Single targets: Z0 (ohm) or fc
    (Hz). Coupled microstrip: Z0e and Z0o together, solving W and S."""
    t = TYPES[kind]
    out = dict(v)
    if kind == "Coupled microstrip":
        ze_t, zo_t = targets["Z0e"], targets["Z0o"]
        if not ze_t > zo_t > 0:
            raise ValueError("Z0e must be larger than Z0o")
        # alternate: S sets the coupling (Z0e/Z0o), W the level (sqrt(Z0e Z0o)); converges in a few rounds
        for _ in range(60):
            def ratio(s):
                (ze, _), (zo, _) = formulas(kind, dict(out, S=s), f)
                return -(ze / zo)               # falls as S grows; negated to rise
            out["S"] = _bisect(ratio, out["S"], -(ze_t / zo_t))

            def level(w):
                (ze, _), (zo, _) = formulas(kind, dict(out, W=w), f)
                return -math.sqrt(ze * zo)
            w_new = _bisect(level, out["W"], -math.sqrt(ze_t * zo_t))
            done = abs(w_new / out["W"] - 1) < 1e-7
            out["W"] = w_new
            if done:
                break
        return out
    if solve not in t.solvable:
        raise ValueError(f"{solve} cannot be synthesized for {kind}")
    key, target = next(iter(targets.items()))

    def fn(x):
        vv = dict(out)
        vv[solve] = x
        if key == "fc":
            if kind == "SIW":
                return -siw_width(x, vv["D"], vv["P"])        # fc falls as the guide gets wider
            return -x
        return analyze(kind, vv, f).values[key]
    if key == "fc":
        a = C0 / (2 * target * math.sqrt(out["Er"]))           # TE10 width
        if kind == "Rectangular waveguide":
            out[solve] = a
        else:
            out[solve] = _bisect(fn, out[solve], -a)
        return out
    out[solve] = _bisect(fn, out[solve], target)
    return out
