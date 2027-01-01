"""Optical models are solved as an enlarged model.

OpenCASCADE takes points closer than 0.1 um for one point and its Boolean operations widen that tolerance further:
two waveguides 200 nm apart, given in metres, came out of the fragmentation as one closed shape without volume. A
waveguide of a few 100 nm is therefore solved SCALE times larger at a frequency SCALE times lower. Maxwell's equations
do not tell the two apart: permittivity and permeability are the same, a conductivity is divided by SCALE, and the
S-parameters, impedances, the effective and the group index are those of the real model.

Only the solver process sees the enlarged model. Its evaluator (``evaluator``) returns enlarged lengths and lowered
frequencies, and everything it stores goes through ``ScaledStore``, which writes the real lengths, frequencies,
propagation constants and fields; the window, the reports and the MCP server know nothing of it. Models below
``OPTICAL_HZ`` are solved in metres as ever.
"""
from __future__ import annotations

import json
import re

import numpy as np

from ..model.expr import C0, FREQ_UNITS, LENGTH_UNITS, OPTICAL_HZ, Evaluator
from .results import ResultStore

FACTOR = 1000.0         # micrometres become millimetres
# with elements of the circuit theory (R, L, C, Touchstone data over frequency) the model stays as it is
SCALABLE = {"Perfect E", "Perfect H", "Finite Conductivity", "Impedance", "Radiation", "PML", "Symmetry", "Primary",
            "Secondary", "Wave Port", "Floquet Port", "Incident Plane Wave"}

_STATE = {"scale": 1.0, "field": 1}


def scale() -> float:
    """How many times larger than the real model the solved one is (1 below the optical range)."""
    return _STATE["scale"]


def hz(f):
    """The real frequency of the frequency F of the solved model."""
    return f * _STATE["scale"] if _STATE["scale"] != 1 else f


def size_text(*lengths: float, digits: int = 4) -> str:
    """Lengths of the solved model (or the coordinates of a point) for a message, in real size: ``0.25 mm``,
    ``(1, 0, 2.5) mm``; of an enlarged model ``250 nm``."""
    f, unit = (1e3, "mm") if _STATE["scale"] == 1 else (1e9 / _STATE["scale"], "nm")
    t = ", ".join(f"{v * f:.{digits}g}" for v in lengths)
    return f"({t}) {unit}" if len(lengths) > 1 else f"{t} {unit}"


def freq_text(*freqs: float, digits: int = 6) -> str:
    """Frequencies of the solved model for a message, as those of the real one: ``2.45 GHz``, ``1, 2, 3 GHz``, light
    with its wavelength in vacuum: ``193.414 THz (1550 nm)``."""
    fs = [hz(float(f)) for f in freqs]
    if fs and min(fs) >= OPTICAL_HZ:
        return (", ".join(f"{f / 1e12:.{digits}g}" for f in fs) + " THz ("
                + ", ".join(f"{C0 / f * 1e9:.{digits}g}" for f in fs) + " nm)")
    return ", ".join(f"{f / 1e9:.{digits}g}" for f in fs) + " GHz"


def choose(design, lowest: float) -> float:
    """The scale of a design whose lowest frequency is LOWEST (Hz)."""
    kinds = {a.kind for a in [*design.boundaries, *design.excitations] if a.enabled}
    return FACTOR if lowest >= OPTICAL_HZ and kinds <= SCALABLE else 1.0


def activate(s: float, plane_wave: bool = False) -> None:
    """Everything this process solves from now on is S times enlarged. The fields of a port belong to 1 W, so they
    grow as the cross-section shrinks; those of a plane wave belong to its V/m and stay."""
    _STATE.update(scale=float(s), field=0 if plane_wave else 1)


def evaluator(ev: Evaluator, s: float) -> Evaluator:
    """EV for the enlarged model: lengths times S, frequencies divided by S."""
    if s == 1:
        return ev
    return Evaluator(ev.variables, ev.model_unit, {**{u: s for u in LENGTH_UNITS}, **{u: 1 / s for u in FREQ_UNITS}})


def enlarged(design, ev: Evaluator) -> Evaluator:
    """EV to build the bodies of DESIGN with in the window, the checks and the exports: enlarged like the model the
    solver builds, so that a body under 0.1 um has a shape there too and both number its faces alike. A design in nm or um
    without a setup yet counts as optical. What is built this way has to be brought back to its size (kernel.occ.draw)."""
    from .bridge import lowest_frequency
    lows = []
    for st in design.setups:
        try:
            lows.append(lowest_frequency(design, st, ev))
        except Exception:  # noqa: BLE001 - a static setup, or a frequency that is not valid yet
            return ev
    if not lows and design.units not in ("nm", "um"):
        return ev
    return evaluator(ev, choose(design, min(lows) if lows else OPTICAL_HZ))


# name of a stored value -> power of the scale from the solved to the real model (a length -1, a frequency +1);
# "field", "dof" and "power" depend on the excitation
_POWERS = [(re.compile(k), p) for k, p in (
    (r"freq(_\d+)?|frequencies|solved|gamma(_solved)?", 1),
    (r"nodes(_\d+)?|curv_disp|vis|sym_pos|gnd_pos|deembed|padding|lambda_low|box|lattice|(min|max|rms)_edge", -1),
    (r"wns", -2),
    (r"(min|max|mean|std|total)_vol", -3),
    (r"[EH]_\d+(_\d+)+", "field"),
    (r"sol_\d+_\d+", "dof"),              # coefficients of the edge functions: field times length
    (r"(Prad|Ploss)_\d+(_\d+)?", "power"))]


def _factor(name: str, back: bool = False) -> float:
    s = _STATE["scale"]
    if s == 1:
        return 1.0
    for rx, p in _POWERS:
        if rx.fullmatch(name):
            if p == "field":
                p = _STATE["field"]
            elif p == "dof":
                p = _STATE["field"] - 1
            elif p == "power":
                p = 0 if _STATE["field"] else -2
            return s ** (-p if back else p)
    return 1.0


def _times(v, f: float):
    if isinstance(v, (list, tuple)):
        return [_times(x, f) for x in v]
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return v
    return v * f


def real_json(data, back: bool = False):
    """The values of the solved model in DATA (dicts and lists) as those of the real one; back: the other way."""
    if _STATE["scale"] == 1:
        return data
    if isinstance(data, dict):
        out = {}
        for k, v in data.items():
            f = 1.0 if k == "nodes" else _factor(str(k), back)      # in JSON the number of them, in an npz the points
            out[k] = _times(v, f) if f != 1 else real_json(v, back)
        return out
    if isinstance(data, (list, tuple)):
        return [real_json(v, back) for v in data]
    return data


def real_arrays(arrays: dict, back: bool = False) -> dict:
    """As real_json for the arrays of an npz file; the type of each array stays."""
    if _STATE["scale"] == 1:
        return arrays
    out = {}
    for k, v in arrays.items():
        f = _factor(k, back)
        a = np.asarray(v)
        if f != 1:
            a = (a * f).astype(a.dtype)
        elif k == "meta":                       # the port modes, as JSON
            a = np.array(json.dumps(real_json(json.loads(str(a)), back)))
        out[k] = a
    return out


class ScaledStore(ResultStore):
    """The results of the enlarged model, stored as those of the real one (and read back enlarged)."""

    def write_json(self, name: str, data) -> None:
        super().write_json(name, real_json(data))

    def save_npz(self, name: str, **arrays) -> None:
        super().save_npz(name, **real_arrays(arrays))

    def write_touchstone(self, solution: str, freq, S, z0, path=None, power=None):
        return super().write_touchstone(solution, hz(np.asarray(freq, float)), S, z0, path, power)

    def read_json(self, name: str, default=None):
        return real_json(super().read_json(name, default), back=True)

    def sparams(self, solution: str) -> dict | None:
        d = super().sparams(solution)
        return None if d is None else {k: v if k in ("ports", "terminals") else real_arrays({k: v}, back=True)[k]
                                       for k, v in d.items()}


def open_store(folder) -> ResultStore:
    """The store the solver writes its results to."""
    return ScaledStore(folder) if _STATE["scale"] != 1 else ResultStore(folder)
