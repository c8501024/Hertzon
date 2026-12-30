"""Microstrip line analysis and synthesis.

With hfsynpy installed (as in the filterbench), its synthesis and analysis are used; otherwise the closed forms of
the circuit simulator (hertzon.solver.tlines). All lengths in metres.
"""
from __future__ import annotations

import math

C0 = 299792458.0


def _hfsynpy():
    try:
        import hfsynpy
        return hfsynpy
    except Exception:  # noqa: BLE001
        return None


def engine() -> str:
    """Name of the synthesis used (shown in the design dialogs)."""
    lib = _hfsynpy()
    if lib is None:
        return "built-in Hammerstad-Jensen (install hfsynpy for the filterbench synthesis)"
    try:
        from importlib.metadata import version
        return f"hfsynpy {version('hfsynpy')}"
    except Exception:  # noqa: BLE001
        return "hfsynpy"


def _args(h, er, t, f, tand, sigma) -> dict:
    return dict(eps_r=er, tand=tand, h=h, t=t, rough=0.0, sigma=sigma, mur=1.0, murc=1.0, frequency=f or 1e9)


def analyze(w: float, h: float, er: float, t: float = 0.0, f: float = 0.0, tand: float = 0.0,
            sigma: float = 5.8e7, builtin: bool = False) -> tuple[float, float]:
    """(Z0 in ohm, effective permittivity) of a strip of width w on a substrate of height h at frequency f."""
    lib = None if builtin else _hfsynpy()
    if lib is not None:
        r = lib.analyze_microstrip(**_args(h, er, t, f, tand, sigma), width=w)
        if math.isfinite(r.Z0_0) and math.isfinite(r.epsilon_eff) and r.epsilon_eff > 1:
            return float(r.Z0_0), float(r.epsilon_eff)
    from ..solver import tlines as TL
    if f <= 0:
        return TL.microstrip_static(w, h, t, er)
    z0, gamma = TL.microstrip(f, w, h, t, er, 0.0, 0.0)
    return z0, (gamma.imag * C0 / (2 * math.pi * f)) ** 2


def synthesize(z0: float, h: float, er: float, t: float = 0.0, f: float = 0.0, tand: float = 0.0,
               sigma: float = 5.8e7, builtin: bool = False) -> float:
    """Strip width (m) for the impedance z0."""
    lib = None if builtin else _hfsynpy()
    if lib is not None:
        try:
            r = lib.synthesize_microstrip(**_args(h, er, t, f, tand, sigma), z0_target=z0, ang_l_target=180.0)
            if math.isfinite(r.width) and r.width > 0:
                return float(r.width)
        except Exception:  # noqa: BLE001
            pass
    lo, hi = math.log(1e-3), math.log(1e2)               # bisection on log(w/h)
    for _ in range(200):
        mid = (lo + hi) / 2
        if analyze(h * math.exp(mid), h, er, t, f, builtin=True)[0] > z0:
            lo = mid
        else:
            hi = mid
    return h * math.exp((lo + hi) / 2)


def guided_wavelength(w: float, h: float, er: float, t: float, f: float, tand: float = 0.0,
                      sigma: float = 5.8e7) -> float:
    return C0 / f / math.sqrt(analyze(w, h, er, t, f, tand, sigma)[1])


def coupled_lines(w: float, s: float, h: float, er: float, t: float = 0.0) -> tuple[float, float, float, float]:
    """(Zoe, Zoo, eeff_e, eeff_o) of a symmetric coupled microstrip pair at low frequency: even and odd mode
    impedances in ohm and effective permittivities."""
    from ..solver.tlines import coupled_microstrip_static
    (ze, ee), (zo, eo) = coupled_microstrip_static(w, s, h, t, er)
    return ze, zo, ee, eo
