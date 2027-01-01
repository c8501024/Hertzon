"""Photonic parts of a circuit design: waveguide, phase shifter, directional coupler, splitter and grating coupler.

Each part is an S-matrix of guided light, as is a solved 3D design with optical ports. All of them are matched to the
waveguide on their pins, so light passes from one to the next without a reflection, and a pin without a connection absorbs
it. The circuit network works with admittances: Z_REF is the reference impedance that stands for "matched", the 50 ohm that
the S-parameters of wave ports without renormalization have.
"""
from __future__ import annotations

import numpy as np

from ..model import circuit as CK
from ..model.expr import C0, OPTICAL_HZ, freq_text

Z_REF = 50.0
LOSSLESS = 1 - 1e-9        # an S-matrix with the eigenvalue -1 (phase of 180 degrees) has no admittance matrix


class SolvedIndex:
    """The propagation constant of the first mode of a solved waveguide design over frequency: through the solved points
    (a spline from four, a parabola through three), continued with its slope (the group index) beside them."""

    def __init__(self, freq: np.ndarray, gamma: np.ndarray, group: float):
        self.freq, g = freq, gamma              # in rising order
        self.single = self.freq.size == 1
        if self.single:                     # the slope of the group index of the part
            self.freq = self.freq[0] * np.array([1.0, 1.001])
            g = np.array([g[0], g[0] + 2j * np.pi * (self.freq[1] - self.freq[0]) * group / C0])
        self.scale = self.freq.mean()
        x = self.freq / self.scale
        if x.size > 3:
            from scipy.interpolate import CubicSpline
            self.curve = CubicSpline(x, g)
        else:
            self.curve = np.polynomial.Polynomial.fit(x, g, x.size - 1)
        self.slope = self.curve.derivative() if x.size > 3 else self.curve.deriv()

    def __call__(self, f: float) -> complex:
        inside = float(np.clip(f, self.freq[0], self.freq[-1]))
        x = inside / self.scale
        return complex(self.curve(x)) + complex(self.slope(x)) * (f - inside) / self.scale


def solved_index(project, c: CK.Component, group: float) -> SolvedIndex:
    """The index of the waveguide part c from the design named in it: of its solution with the most frequencies."""
    from .circuit import CircuitError, em_solutions
    from .results import ResultStore, results_dir
    name = c.props["Design"].strip()
    if name not in {d.name for d in project.designs}:
        raise CircuitError(f"{c.name}: the project has no design '{name}' to take the index from")
    best = None
    for s in em_solutions(project, name):
        setup, label = s.split(" : ", 1)
        d = ResultStore(results_dir(project.path, name, setup)).sparams(label)
        if d is None or "gamma" not in d or np.ndim(d["gamma"]) != 2:
            continue
        solved = d.get("gamma_solved") is not None      # an interpolating sweep: gamma is exact at its solved points only
        f, g = (d["solved"], d["gamma_solved"]) if solved else (d["freq"], d["gamma"])
        f, first = np.unique(np.asarray(f, float).ravel(), return_index=True)
        g = np.asarray(g, complex)[first, 0]
        ok = np.isfinite(g)
        if ok.any() and (best is None or ok.sum() > best[0].size):
            best = f[ok], g[ok]
    if best is None:
        raise CircuitError(f"{c.name}: the design '{name}' has no solved waveguide mode yet. Analyze it first (Solve Ports "
                           "Only is enough), or enter the indices")
    return SolvedIndex(*best, group)


def params(c: CK.Component, ev, project, freqs, warnings: list[str]) -> dict:
    """The values of a photonic part in SI units, checked. warnings: gets what the results at freqs depend on."""
    from .circuit import CircuitError
    p, t = c.props, c.type

    def db(key: str) -> float:
        v = ev.value((p.get(key) or "0").replace("dB/cm", "").replace("dB", "").strip() or "0")
        if v < 0:
            raise CircuitError("the loss must not be negative")
        return v

    def wavelength(key: str) -> float:
        f = ev.freq(p[key])
        if f < OPTICAL_HZ:
            raise CircuitError(f"{p[key]} is no wavelength of light. Enter for example 1550nm")
        return f
    if t == "WGUIDE":
        out = {"L": ev.length(p["L"]), "loss": db("Alpha") * 100, "ng": ev.value(p["Ng"])}
        if out["L"] < 0:
            raise CircuitError("the length must not be negative")
        if p.get("Design", "").strip():
            g = out["gamma"] = solved_index(project, c, out["ng"])
            name, band = p["Design"].strip(), f"{C0 / g.freq[-1] * 1e9:.6g} to {C0 / g.freq[0] * 1e9:.6g} nm"
            if g.single:
                warnings.append(f"{c.name}: '{name}' is solved at one wavelength, which does not give its group index; "
                                f"{out['ng']:g} of the part is taken. Solve a sweep of '{name}'")
            elif min(freqs) < g.freq[0] * (1 - 1e-6) or max(freqs) > g.freq[-1] * (1 + 1e-6):
                warnings.append(f"{c.name}: '{name}' is solved from {band}; beside it the index continues with its slope")
        else:
            out.update(neff=ev.value(p["Neff"]), f0=wavelength("Lambda"))
            if out["neff"] <= 0 or out["ng"] <= 0:
                raise CircuitError("the indices must be positive")
        return out
    if t == "PHASE":
        return {"phase": ev.angle(p["Phase"]), "loss": db("Loss")}
    if t == "DCOUPLER":
        k = ev.value(p["K"])
        if not 0 <= k <= 1:
            raise CircuitError("the coupled power K is a part of 1 (0.5 for half of it)")
        return {"k": k, "loss": db("Loss")}
    if t == "YSPLIT":
        return {"loss": db("Loss")}
    if t == "GCOUPLER":
        half = ev.length(p["BW"]) / 2
        if half <= 0:
            raise CircuitError("the bandwidth must be positive")
        return {"loss": db("Loss"), "lambda0": C0 / wavelength("Lambda"), "half": half}
    raise KeyError(t)


def s_matrix(t: str, v: dict, f: float) -> np.ndarray:
    """S-matrix of a photonic part at the frequency f, a delay as a negative phase (exp(j w t))."""
    if t in ("WGUIDE", "PHASE", "GCOUPLER"):
        if t == "WGUIDE":
            g = v["gamma"](f) if "gamma" in v else 2j * np.pi / C0 * (v["f0"] * v["neff"] + (f - v["f0"]) * v["ng"])
            s = np.exp(-g * v["L"]) * 10 ** (-v["loss"] * v["L"] / 20)
        elif t == "PHASE":
            s = np.exp(-1j * v["phase"]) * 10 ** (-v["loss"] / 20)
        else:                               # a Gaussian over the wavelength, 3 dB less at half the bandwidth
            s = 10 ** (-(v["loss"] + 10 * np.log10(2) * ((C0 / f - v["lambda0"]) / v["half"]) ** 2) / 20)
        return np.array([[0, s], [s, 0]], complex)
    a = 10 ** (-v["loss"] / 20)
    if t == "DCOUPLER":                     # pins: 1 and 2 the ends of one guide, 3 and 4 those of the other
        through, cross = a * np.sqrt(1 - v["k"]), -1j * a * np.sqrt(v["k"])
        return np.array([[0, through, 0, cross], [through, 0, cross, 0], [0, cross, 0, through], [cross, 0, through, 0]])
    s = a / np.sqrt(2)                      # splitter: light that returns on one branch leaves half of itself outside
    return np.array([[0, s, s], [s, 0, 0], [s, 0, 0]], complex)


def admittance(t: str, v: dict, f: float) -> np.ndarray:
    S = s_matrix(t, v, f) * LOSSLESS
    one = np.eye(S.shape[0])
    return (one - S) @ np.linalg.inv(one + S) / Z_REF


def check_band(comps, freqs) -> str:
    """Why the photonic parts of a circuit cannot be analyzed at freqs ("": they can)."""
    parts = [c.name for c in comps if c.type in CK.PHOTONIC_TYPES]
    if not parts or not len(freqs) or min(freqs) >= OPTICAL_HZ:
        return ""
    return (f"The circuit has photonic parts ({', '.join(parts[:3])}{', ...' if len(parts) > 3 else ''}), its sweep starts at "
            f"{freq_text(min(freqs))}. Enter the sweep in wavelengths, for example from 1500nm to 1600nm")


def is_cross_section(project, design) -> bool:
    """A 3D design that solves only the modes of an optical waveguide (Solve Ports Only)."""
    try:
        ev = design.evaluator(project)
        return bool(design.setups) and all(st.props.get("PortsOnly") == "True" and ev.freq(st.props["Frequency"]) >= OPTICAL_HZ
                                           for st in design.setups)
    except Exception:  # noqa: BLE001 (a value with an error)
        return False


def sweep_of_block(project, design) -> bool:
    """A circuit with the sweep of a new one gets the wavelengths of its first optical block. True when changed."""
    from .circuit import data_range
    for c in design.components:
        band = data_range(project, c) if c.type in CK.NPORT_TYPES else None
        if band and band[0] >= OPTICAL_HZ:
            return CK.optical_sweep(design, *(f"{C0 / f * 1e9:.7g}nm" for f in (band[1], band[0])))
    return False
