"""Signals: what the ports of a design are connected to in operation, for post processing (no new solve).

The switches of a power board are ports. In operation each one is a voltage or a current that repeats with the switching
frequency: a trapezoid with ringing, or a waveform from a circuit simulation or an oscilloscope (CSV). Other ports hold passive
parts. From the signals follow the harmonics at every port (`harmonics`), and with the S-parameters the waves that go into the
ports (`solver.emission.port_waves`): the powers and phases of Edit Sources, for every harmonic.

Stored in Design.settings["Signals"] as JSON:
    {"active": bool,                      field plots and far fields use the signals instead of the powers of Edit Sources
     "Frequency": "100kHz" or "",         switching frequency; empty: found in the waveforms
     "ports": {port: {property: text}},   schema.SIGNAL
     "data": {file: {"t": [s], "columns": {name: [V or A]}}}}      the waveforms, so that a project needs no other file
"""
from __future__ import annotations

import functools
import json
import math
import re

import numpy as np

from . import schema
from .waveform_file import SignalError, content, corners, describe, find_period, hidden, joined, lost, read as read_csv, soft_start  # noqa: F401

DRIVEN = ("Voltage", "Current", "Source")
SEP = " : "                    # "file : column" of the property Column


# ---- storage --------------------------------------------------------------------------------------------------------
def get(design) -> dict | None:
    """The signals of a design, None while there are none."""
    try:
        s = json.loads((getattr(design, "settings", None) or {}).get("Signals", "") or "null")
    except ValueError:
        return None
    if not isinstance(s, dict):
        return None
    return {"active": bool(s.get("active")), "Frequency": str(s.get("Frequency", "") or ""),
            "ports": {k: {**schema.defaults(schema.SIGNAL), **v} for k, v in (s.get("ports") or {}).items()},
            "data": s.get("data") or {}}


def set_(design, signals: dict | None) -> None:
    """Store the signals; waveforms that no port uses are left out."""
    if not signals or not signals.get("ports"):
        design.settings.pop("Signals", None)
        return
    used = {tuple(p.get("Column", "").split(SEP, 1)) for p in signals["ports"].values() if p.get("Waveform") == "Data"}
    data = {}
    for name, d in (signals.get("data") or {}).items():
        cols = {c: v for c, v in d["columns"].items() if (name, c) in used}
        if cols:
            data[name] = {"t": d["t"], "columns": cols}
    design.settings["Signals"] = json.dumps({**signals, "data": data})


def active(design) -> bool:
    s = get(design)
    return bool(s and s["active"])


def _apart(t: np.ndarray) -> np.ndarray:
    """Points at the same time are a step: it becomes a very short edge."""
    same = np.r_[False, np.diff(t) <= 0]
    if not np.any(same):
        return t
    n = np.zeros(len(t))
    for i in np.flatnonzero(same):
        n[i] = n[i - 1] + 1
    return t + n * 1e-3 / max(n.max(), 1) * np.min(np.diff(t)[~same[1:]])


# ---- the signals as numbers -----------------------------------------------------------------------------------------
def _data(signals: dict, port: str, props: dict) -> tuple[np.ndarray, np.ndarray]:
    name, _, col = props.get("Column", "").partition(SEP)
    d = signals["data"].get(name)
    if d is None or col not in d["columns"]:
        raise SignalError(f"Signals, {port}: choose a waveform (load a CSV file)")
    return _apart(np.asarray(d["t"], float)), np.asarray(d["columns"][col], float)


def _driven(signals: dict) -> dict[str, dict]:
    return {n: p for n, p in signals["ports"].items() if p["Drive"] in DRIVEN}


def unfinished(signals: dict) -> dict[str, list[str]]:
    """The trapezoids without a level or an edge, port: what is missing. After the import of a board only the user knows them."""
    names = {"High": "the high level", "RiseTime": "the rise time", "FallTime": "the fall time"}
    return {n: miss for n, p in _driven(signals).items() if p["Waveform"] != "Data" and (miss := [t for k, t in names.items() if not p[k].strip()])}


def _ask(missing: dict[str, list[str]], frequency: bool = False) -> str:
    what = list(dict.fromkeys(t for x in missing.values() for t in x))
    return (f"Signals: enter {'the switching frequency, and ' if frequency else ''}"
            f"{' and '.join([', '.join(what[:-1]), what[-1]] if what[1:] else what)} of {', '.join(missing)}")


@functools.lru_cache(16)
def _found_period(t: bytes, v: bytes) -> float | None:
    return find_period(np.frombuffer(t), np.frombuffer(v))


@functools.lru_cache(16)
def _found_edges(t: bytes, v: bytes, bandwidth: float | None) -> dict | None:
    return hidden(np.frombuffer(t), np.frombuffer(v), bandwidth)


def _hidden(signals: dict, port: str, props: dict, ev) -> dict | None:
    """What counts at a port where the harmonics of its waveform are hidden (waveform_file.hidden); None where they are as they are."""
    if props["Waveform"] != "Data" or props["Spectrum"] == "Exact":
        return None
    return _found_edges(*(x.tobytes() for x in _data(signals, port, props)), bandwidth(port, props, ev))


def bandwidth(port: str, props: dict, ev) -> float | None:
    """The bandwidth (Hz) of the oscilloscope that measured the waveform of a port, None if it is not known."""
    text = props["Bandwidth"].strip()
    if not text:
        return None
    try:
        f = ev.freq(text)
    except Exception as e:  # noqa: BLE001  (not an expression)
        raise SignalError(f"Signals, {port}, Bandwidth: {e}") from e
    if not 1e6 <= f < math.inf:
        raise SignalError(f"Signals, {port}: a bandwidth of {f / 1e6:.4g} MHz is too low. Enter it with its unit, such as 500MHz")
    return f


def _own_period(signals: dict, port: str, props: dict) -> float | None:
    """The period (s) with which the waveform of a port switches; kept, since a long one takes a moment."""
    return _found_period(*(x.tobytes() for x in _data(signals, port, props)))


def period(signals: dict, ev) -> float:
    """The common period (s) of all signals."""
    text = signals["Frequency"].strip()
    if text:
        try:
            f = ev.freq(text)
        except Exception as e:  # noqa: BLE001  (not an expression)
            raise SignalError(f"Signals, switching frequency: {e}") from e
        if not 0 < f < math.inf:
            raise SignalError("Signals: the switching frequency must be positive")
        if f > 1e9:                                     # a number without a unit is in GHz
            raise SignalError(f"Signals: '{text}' is a switching frequency of {f / 1e9:.4g} GHz. Enter it with its unit, such as 100kHz")
        return 1 / f
    found = {}
    for n, p in _driven(signals).items():
        if p["Waveform"] == "Data":
            T = _own_period(signals, n, p)
            if T:
                found[n] = T
    if not found:
        raise SignalError("Signals: enter the switching frequency (no period was found in the waveforms)")
    T = float(np.median(list(found.values())))
    if any(abs(x - T) > 0.02 * T for x in found.values()):
        raise SignalError("Signals: the waveforms have different periods (" + ", ".join(
            f"{n}: {1e-3 / x:.4g} kHz" for n, x in found.items()) + "). Enter the switching frequency")
    return T


def _window(signals: dict, T: float) -> float:
    """Start of the evaluated period: the last full one that all waveforms have, for the steady state after a start-up."""
    ends = []
    for n, p in _driven(signals).items():
        if p["Waveform"] == "Data":
            t, _ = _data(signals, n, p)
            if t[-1] - t[0] < T * (1 - 1e-3):
                raise SignalError(f"Signals, {n}: the waveform lasts {1e6 * (t[-1] - t[0]):.4g} us, shorter than the period of "
                                  f"{1e6 * T:.4g} us")
            ends.append((t[-1], t[0]))
    if not ends:
        return 0.0
    start = min(e for e, _ in ends) - T
    if start < max(s for _, s in ends) - 1e-3 * T:
        raise SignalError("Signals: the waveforms do not cover a common period of time")
    return start


def _numbers(port: str, props: dict, ev, T: float) -> tuple[float, float, float, float, float, float]:
    """Of a trapezoid: low and high level, rise and fall time (s), time between the middles of the edges (s), time of a corner (s), 0 if sharp."""
    lacks = unfinished({"ports": {port: props}})
    if lacks:
        raise SignalError(_ask(lacks))

    lo, hi, duty, tr, tf, bend = (_number(port, props, ev, k) for k in ("Low", "High", "DutyCycle", "RiseTime", "FallTime", "CornerTime"))
    duty = duty / 100
    if not (tr > 0 and tf > 0):
        raise SignalError(f"Signals, {port}: the {'rise' if not tr > 0 else 'fall'} time must be positive. Without it the edge would have all "
                          "frequencies; enter what the data sheet or the oscilloscope says")
    if bend < 0:
        raise SignalError(f"Signals, {port}: the corner time is negative. Leave it empty for sharp corners")
    if not 0 < duty < 1 or min(duty, 1 - duty) * T < (tr + tf) / 2 + bend:
        raise SignalError(f"Signals, {port}: the edges do not fit into the period (duty cycle {100 * duty:g} %, period "
                          f"{1e6 * T:.4g} us)")
    return lo, hi, tr, tf, duty * T, bend


def _points(signals: dict, port: str, props: dict, ev, T: float, start: float, notes: list | None = None):
    """(times, values, ringing, corner time) of one period: straight lines between points, the ringing as [(time, amplitude)], and the time (s) over
    which the corners are round. The end has the value of the start; edges have a duration."""
    if props["Waveform"] == "Data":
        t0, v0 = _data(signals, port, props)
        inside = (t0 > start + 1e-12 * T) & (t0 < start + T * (1 - 1e-12))       # rounding must not make two points of one at the ends
        t = np.r_[start, t0[inside], start + T]
        v = np.r_[np.interp(start, t0, v0), v0[inside], np.interp(start + T, t0, v0)]
        jump, span = v[-1] - v[0], np.ptp(v)
        if notes is not None and abs(jump) > 0.02 * span > 0:
            notes.append(f"{port}: the waveform does not end its period where it started ({100 * abs(jump) / span:.0f} % of its "
                         "range apart); the difference is spread over the period")
        v = v - jump * (t - start) / T
        ring, bend = [], 0.0
    else:
        lo, hi, tr, tf, on, bend = _numbers(port, props, ev, T)
        off = tr / 2 + on - tf / 2
        t = _apart(np.array([0, tr, off, off + tf, T]))
        v = np.array([lo, hi, hi, lo, lo])
        amp = _number(port, props, ev, "RingAmplitude") / 100 * (hi - lo)
        ring = [(tr, amp), (off + tf, -amp)] if amp else []
    d = _later(port, props, ev)
    return t + d, v, [(x + d, a) for x, a in ring], bend


def _later(port: str, props: dict, ev) -> float:
    """By how much (s) the waveform of a port is shifted: a trapezoid, whose edge would begin at 0, also by the place of this edge in the period."""
    return _number(port, props, ev, "Delay") + (_number(port, props, ev, "Start") if props["Waveform"] != "Data" else 0.0)


def _number(port: str, props: dict, ev, key: str) -> float:
    """The value of a property of a signal; percent may carry their sign."""
    text = str(props[key] or "0").strip()
    label = next(p.label or p.name for p in schema.SIGNAL if p.name == key)
    try:
        x = float(ev.value(text.rstrip("% ") if key in ("DutyCycle", "RingAmplitude") else text))
    except Exception as e:  # noqa: BLE001  (not an expression)
        raise SignalError(f"Signals, {port}, {label}: {e}") from e
    if not math.isfinite(x):
        raise SignalError(f"Signals, {port}, {label}: not a number")
    return x


def _ring(props: dict, ev, port: str) -> tuple[float, float]:
    """(angular frequency, 1/decay time) of the ringing."""
    f, tau = ev.freq(props["RingFrequency"]), float(ev.value(props["RingDecay"]))
    if not (f > 0 and tau > 0):
        raise SignalError(f"Signals, {port}: the ringing needs a frequency and a decay time")
    return 2 * math.pi * f, 1 / tau


def _phases(t: np.ndarray, w: np.ndarray, n: np.ndarray, T: float) -> np.ndarray:
    """sum_i w_i exp(-2j pi n t_i / T) for integers n, with n = a B + b split into two short matrices."""
    B = max(1, int(math.sqrt(n.max() + 1)))
    x = np.mod(t / T, 1.0)
    hi, inv = np.unique(n // B, return_inverse=True)
    A = np.exp(-2j * np.pi * np.outer(hi, x * B % 1.0)) * w
    return (A @ np.exp(-2j * np.pi * np.outer(x, np.arange(B))))[inv, n % B]


def harmonics(signals: dict, port: str, ev, n, T: float | None = None, notes: list | None = None) -> np.ndarray:
    """Phasors (V or A, effective values, e^{+jwt}) of a port's signal at the harmonics n = 1, 2, ... of the period T: the
    exact Fourier series of the waveform as straight lines between its points, not of samples, so nothing is folded back
    from higher frequencies. The Envelope of a trapezoid is the upper bound of the spectrum of its edges, see _envelope."""
    n = np.atleast_1d(np.asarray(n, int))
    props = signals["ports"][port]
    if props["Drive"] not in DRIVEN:
        return np.zeros(len(n), complex)
    T = period(signals, ev) if T is None else T
    w = 2 * np.pi * n / T
    if props["Waveform"] != "Data" and props["Spectrum"] == "Envelope":
        return math.sqrt(2) / T * _envelope(port, props, ev, w, T)
    t, v, ring, bend = _points(signals, port, props, ev, T, _window(signals, T), notes)
    slope = np.diff(v) / np.diff(t)
    turn = slope - np.roll(slope, 1)                    # change of the slope at every point; the last point is the first one
    c = -_phases(t[:-1], turn, n, T) / (w * w * T) * np.sinc(n / T * bend)
    if ring:
        wr, s = _ring(props, ev, port)
        start, size = soft_start(bend, wr)
        shape = size * np.sinc(n / T * start) * wr / ((s + 1j * w) ** 2 + wr * wr)    # Fourier transform of exp(-s t) sin(wr t) from t = 0 on
        c = c + shape / T * sum(a * np.exp(-1j * w * x) for x, a in ring)
    if props["Waveform"] == "Data":
        c = c * lost(n / T, bandwidth(port, props, ev))
        if props["Spectrum"] != "Exact":
            c = c * joined(n / T, _data(signals, port, props)[0])
    edges = _hidden(signals, port, props, ev)
    if edges:
        on, later = w > 2 * np.pi * edges["start"], _later(port, props, ev)
        bound = [np.interp(w[on], 2 * np.pi * edges["freq"], edges[k]) for k in ("rise", "fall")]
        c[on] = _edges(w[on], [(s, b, x + later + k * edges["period"]) for k in range(max(round(T / edges["period"]), 1))
                               for s, b, x in zip((1, -1), bound, edges["at"])]) / T
    return math.sqrt(2) * c


def _edges(w: np.ndarray, edges: list[tuple]) -> np.ndarray:
    """Fourier transform of edges, each with the upper bound of its spectrum: (direction, bound of the transform of its slope, time of its middle). So
    the edges of all ports have the phase of their time only, as if each had its own smooth shape around its middle."""
    return sum(sign * bound * np.exp(-1j * w * x) for sign, bound, x in edges) / (1j * w)


def _envelope(port: str, props: dict, ev, w: np.ndarray, T: float) -> np.ndarray:
    """Fourier transform of one period of a trapezoid with the upper bound for each of its edges. The spectrum of a straight edge with the
    length t, sin(x) / x with x = w t / 2, has gaps at 1 / t, 2 / t, ...: its bound is min(1, 1 / x). The ringing adds to it by its
    magnitude, and round corners lower both."""
    lo, hi, tr, tf, on, bend = _numbers(port, props, ev, T)
    ring, wr = _number(port, props, ev, "RingAmplitude") / 100, 0.0
    if ring:
        wr, s = _ring(props, ev, port)
        ring = abs(ring) * w * wr / np.abs((s + 1j * w) ** 2 + wr * wr)
    edge, start = corners(w, bend, wr)
    middle = tr / 2 + _later(port, props, ev)
    return (hi - lo) * _edges(w, [(sign, np.minimum(1, 2 / (w * t)) * edge + ring * start, x)
                                  for sign, t, x in ((1, tr, middle), (-1, tf, middle + on))])


def waveform(signals: dict, port: str, ev, points: int = 2001, T: float | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(time from the start of the period in s, value) over one period, for a preview."""
    T = period(signals, ev) if T is None else T
    props, start = signals["ports"][port], _window(signals, T)
    t, v, ring, bend = _points(signals, port, props, ev, T, start)
    x = np.linspace(0, T, points) if props["Waveform"] == "Trapezoid" or len(t) > points else \
        np.unique(np.r_[np.linspace(0, T, points), np.mod(t - start, T)])
    # a round corner is the mean over its time
    mean = lambda f, time: np.mean([f(start + x + time * d) for d in (np.arange(16) - 7.5) / 16], 0) if time else f(start + x)  # noqa: E731
    y = mean(lambda at: np.interp(np.mod(at - t[0], T), t - t[0], v), bend)
    if ring:
        wr, s = _ring(props, ev, port)
        soft, size = soft_start(bend, wr)
        for x0, a in ring:                              # with all earlier periods
            y = y + a * size * mean(lambda at: np.imag(np.exp((1j * wr - s) * np.mod(at - x0, T)) / (1 - np.exp((1j * wr - s) * T))), soft)
    return x, y


def trapezoid(d: dict, unit: str = "V") -> dict:
    """The properties (schema.SIGNAL) of a trapezoid like the waveform that describe found, at the same place in time; {} for one
    that does not switch between two levels."""
    if "duty" not in d:
        return {}
    ns = lambda x: f"{1e9 * x:.4g}ns"  # noqa: E731
    zero, rise = 0.01 * (d["high"] - d["low"]), d.get("rise_fast", d["rise"])
    out = {"Waveform": "Trapezoid", **{k: f"{0.0 if abs(d[k.lower()]) < zero else d[k.lower()]:.4g}{unit}" for k in ("Low", "High")},
           "DutyCycle": f"{d['duty']:.4g}", "RiseTime": ns(rise), "FallTime": ns(d.get("fall_fast", d["fall"])),
           "CornerTime": ns(d["corner"]) if "corner" in d else "",
           "Start": ns((d["start"] + (d["rise"] - rise) / 2) % d["period"])}        # the middle of the edge stays
    if "ring_percent" in d:
        out.update(RingAmplitude=f"{d['ring_percent']:.3g}", RingFrequency=f"{d['ring_frequency'] / 1e6:.4g}MHz", RingDecay=ns(d["ring_decay"]))
    else:
        out["RingAmplitude"] = "0"
    return out


def shortest_pulse(signals: dict, names: list[str], ev, T: float) -> float:
    """The shortest time (s) that a trapezoid of the ports `names` stays at High or at Low, T without any."""
    on = [_numbers(n, p, ev, T)[4] for n, p in _driven(signals).items() if n in names and p["Waveform"] != "Data"]
    return min([min(t, T - t) for t in on], default=T)


def unit_of(column: str) -> str:
    """A for a column whose name says that it is a current: 'I(R1)', 'CH2 (A)', 'Drain current'; else V."""
    return "A" if _says(column) == "A" or re.search(r"\bcurrent\b", column, re.I) else "V"


def _says(column: str) -> str:
    """The unit, V or A, that the name of a column tells, as 'CH2 (A)' and 'V(sw)' do; '' without one."""
    m = re.search(r"(?:[\[(/,]|\bin\s|^)\s*(a|amps?|amperes?|v|volts?)\s*[\])]?\s*$", column, re.I) or re.match(r"\s*([iv])(?:[a-z]?\s*\(|[_ ])", column, re.I)
    return "" if not m else "V" if m.group(1)[0] in "vV" else "A"


def column_for(signals: dict, drive: str, file: str = "") -> str:
    """The column, 'file : column', that a port gets first: of a current one in A, else one in V, which no other port has if possible. Of this file,
    or of all; '' without any."""
    used = {p["Column"] for p in signals["ports"].values() if p["Waveform"] == "Data"}
    every = [f"{f}{SEP}{c}" for f, d in signals["data"].items() if file in ("", f) for c in d["columns"]]
    fits = [x for x in every if unit_of(x.partition(SEP)[2]) == ("A" if drive == "Current" else "V")] or every
    return next((x for x in fits if x not in used), fits[0] if fits else "")


def ringing_open(signals: dict, names: list[str]) -> list[str]:
    """The ports of `names` of which nobody said how their edges ring: a voltage or a current as a trapezoid, with an empty ringing. 0 says that
    there is none, a waveform of a file has what was measured, and behind R, L and C the circuit rings by itself."""
    return [n for n, p in _driven(signals).items() if n in names and p["Drive"] != "Source" and p["Waveform"] != "Data"
            and not p["RingAmplitude"].strip()]


def corner_time(port: str, props: dict, ev) -> float:
    """The time (s) of the corners of an entered trapezoid, 0 for sharp ones."""
    return _number(port, props, ev, "CornerTime") if props["Waveform"] != "Data" else 0.0


def sharp_from(signals: dict, names: list[str], ev) -> float | None:
    """The frequency (Hz) from which on the upper bound of entered edges with sharp corners is at least 3 dB more than that of round ones, None
    without such edges at the ports `names`. Hardly any corner of a real switch takes less than a quarter of its shorter edge."""
    edges = [min(_number(n, p, ev, k) for k in ("RiseTime", "FallTime")) for n, p in _driven(signals).items()
             if n in names and p["Waveform"] != "Data" and p["Spectrum"] == "Envelope" and not p["CornerTime"].strip()]
    return max(1 / (math.pi * x / 4) for x in edges) * math.sqrt(2) if edges else None


def hints(signals: dict, names: list[str], ev, T: float, ringing: bool = True) -> list[str]:
    """What looks like a mistake in the signals of the ports `names`, in words. ringing: also that theirs is open."""
    out, driven = [], {n: p for n, p in _driven(signals).items() if n in names}
    parts: dict[str, list[str]] = {}
    for n, p in driven.items():
        parts.setdefault(p["Group"].strip() or n, []).append(n)
    kinds = {p["Drive"] for p in driven.values()}
    lost = "The current that commutates between two switches makes the magnetic field of their loop, often the larger part of the emission: one " \
           "of them gets its voltage, the other its current"
    twice = [", ".join(x) for x in parts.values() if x[1:] and {driven[n]["Drive"] for n in x} == {"Voltage"}]
    if twice:
        out.append(f"{'; '.join(twice)}: only voltages, which short the loop between the switches. {lost}")
    elif kinds == {"Voltage"}:
        out.append(f"No port has a current. {lost}")
    if kinds == {"Current"}:
        out.append("No port has a voltage: the electric field of the switching node is missing")
    if "Current" in kinds and not any(p["Drive"] in ("Passive", "Source") for n, p in signals["ports"].items() if n in names):
        out.append("No port holds a capacitor (Passive): the current of the loop has no short way back")
    for n, p in driven.items():
        if p["Waveform"] != "Data":
            on = _numbers(n, p, ev, T)[4]
            if not 0.01 * T <= on <= 0.99 * T:
                out.append(f"{n}: a duty cycle of {100 * on / T:.3g} %, {1e9 * min(on, T - on):.3g} ns in a period. The unit is percent: 40, not 0.4")
    other: dict[str, list[str]] = {}
    for n, p in driven.items():
        own = _own_period(signals, n, p) if p["Waveform"] == "Data" else None
        if own and abs(T - max(round(T / own), 1) * own) > 0.05 * T:                # several whole periods are as good as one
            other.setdefault(f"{1e-3 / own:.3g} kHz", []).append(n)
    out += [f"{', '.join(x)}: the waveform switches at {f}, but the switching frequency is {1e-3 / T:.3g} kHz. Enter that of the waveform"
            for f, x in other.items()]
    for n, p in driven.items():
        column = p["Column"].partition(SEP)[2] if p["Waveform"] == "Data" and p["Drive"] != "Source" else ""
        if _says(column) == "V" and p["Drive"] == "Current":
            out.append(f"{n}: its current is the column {column}. Is this the right one, and are its values amperes? An oscilloscope that does not know "
                       "the ratio of the current probe writes volts")
        elif _says(column) == "A" and p["Drive"] == "Voltage":
            out.append(f"{n}: its voltage is the column {column}, a current. Choose that of the voltage")
    files: dict[str, dict[str, list]] = {}                      # file: {column: [(port, delay)]}
    for n, p in driven.items():
        if p["Waveform"] == "Data":
            files.setdefault(p["Column"].partition(SEP)[0], {}).setdefault(p["Column"], []).append((n, _later(n, p, ev)))
    for file, columns in files.items():
        once = [x[0] for x in columns.values() if len(x) == 1]                  # one waveform for several half bridges needs its delays
        late = [n for n, d in once if d > min(x for _, x in once) + 0.01 * T]
        if late:
            out.append(f"{', '.join(late)}: the waveform is shifted by its delay against the others in {file}. For those measured together enter 0")
    quiet = ringing_open(signals, names) if ringing else []
    if quiet:
        out.append(f"No ringing is entered{'' if len(quiet) == len(driven) else ' for ' + ', '.join(quiet)}. Most half bridges ring after an edge, between "
                   "about 30 and 300 MHz, with a very small loop up to 500 MHz, which raises the emission there by about 10 dB, or more when "
                   "little damps it: take its size, frequency and decay from an oscilloscope or a circuit simulation, or enter 0 if that shows none. "
                   "Until then the emission reports show in light red what it can add")
    off = [n for n in names if (signals["ports"].get(n) or {}).get("Drive", "Open") == "Open"]
    if off:
        out.append(f"Nothing is connected to {', '.join(off)}")
    return out


def describe_text(d: dict, unit: str = "V") -> str:
    """describe in words: '0 to 48 V, duty cycle 40 %, rise 20 ns, fall 35 ns (0 to 100 %), ...'."""
    if "duty" not in d and "period" in d:
        return f"{d['min']:.4g} to {d['max']:.4g} {unit}, repeats with {1e-3 * d['frequency']:.4g} kHz, but does not switch between two levels: " \
               "keep the waveform itself, no trapezoid is like it"
    if "duty" not in d:
        return f"{d['min']:.4g} to {d['max']:.4g} {unit}, no regular switching between two levels found. The file needs more than one whole period"
    num = lambda x, digits=3: f"{float(f'{x:.{digits}g}'):g}"  # noqa: E731  (1200, not 1.2e+03)
    level = lambda x: num(0.0 if abs(x) < 0.003 * (d["high"] - d["low"]) else x)  # noqa: E731
    goes = [f"the {name} level goes from {level(d[key][0])} to {level(d[key][1])} {unit}" for key, name in
            (("low_goes", "lower"), ("high_goes", "upper")) if key in d]
    text = f"{level(d['low'])} to {level(d['high'])} {unit}" + (f" ({', '.join(goes)})" if goes else "") + \
           f", duty cycle {num(d['duty'])} %, rise {num(1e9 * d['rise'])} ns, fall {num(1e9 * d['fall'])} ns (0 to 100 %)"
    if "corner" in d:
        text += f", corners {num(1e9 * d['corner'], 2)} ns"
    if "ring_percent" in d:
        text += f", ringing {num(d['ring_percent'], 2)} % at {num(d['ring_frequency'] / 1e6)} MHz, decay {num(1e9 * d['ring_decay'], 2)} ns"
    for key, edge in (("rise_fast", "rising"), ("fall_fast", "falling")):
        if key in d:
            text += f". The {edge} edge has more at high frequencies than a straight one, so for the emission it counts as {num(1e9 * d[key])} ns"
    if "missing" in d:
        text += f". A trapezoid would miss up to {d['missing']:.1f} dB of it near {num(d['missing_at'] / 1e6)} MHz: keep the waveform itself"
    if min(d["rise"], d["fall"]) < 2.5 * d["edge_step"]:
        text += f". The edges are as short as the distance of the points ({num(1e9 * d['edge_step'])} ns): in truth they may be faster, " \
                "measure with a shorter time per division"
    return text


def known(signals: dict, ev, T: float, f_max: float) -> list[str]:
    """Where the signals of the ports say less than the truth or nothing about the frequencies up to f_max, in words."""
    out = []
    exact = [n for n, p in _driven(signals).items() if p["Waveform"] != "Data" and p["Spectrum"] == "Exact"]
    if exact:
        out.append(f"{', '.join(exact)}: exact spectrum of straight edges. It has gaps at the multiples of 1 / rise time, where a real edge has "
                   "none, so the emission can be higher there: choose the Envelope for the upper bound")
    if _driven(signals) and 1 / T > 1e6 * (1 - 1e-9):
        out.append(f"The harmonics lie {1e-6 / T:.3g} MHz apart, so a narrow resonance of the board may lie between two of them. A duty cycle or a "
                   "switching frequency a few percent beside this one can raise the level by some dB: try several")
    for n, p in _driven(signals).items():
        if p["Waveform"] == "Data":
            out += [f"{n}: {x}" for x in _measured(signals, n, p, ev, T, f_max)]
    return out


BEYOND = "The waveform reaches the bandwidth of the oscilloscope, so a faster ringing would not show and the emission above may be higher. Measure with twice " \
         "the bandwidth"


def _measured(signals: dict, port: str, props: dict, ev, T: float, f_max: float) -> list[str]:
    """What counts up to f_max where a loaded waveform shows nothing, in words."""
    MHz = lambda x: f"{float(f'{x / 1e6:.2g}'):g} MHz"  # noqa: E731
    (f, why), width, edges = content(*_data(signals, port, props), T), bandwidth(port, props, ev), _hidden(signals, port, props, ev)
    out, unknown = [], width is None and (edges["noisy"] if edges else why == "noise")
    if edges and edges["start"] < f_max:
        text = f"above {MHz(width)} the oscilloscope shows too little" if edges["start"] > 0.99 * (width or math.inf) else \
            f"above about {MHz(edges['start'])} the noise of the oscilloscope hides the harmonics of the waveform" if why == "noise" else \
            f"above about {MHz(edges['start'])} the points of the waveform are too far apart, faster edges do not show"
        if unknown:
            return [f"{text}. There its edges count with sharp corners, as an upper bound. Enter the bandwidth of the oscilloscope with its probe: then they "
                    "count as measured, which is often 5 to 10 dB less"]
        text += ". There the spectrum of its edges counts" + (
            ", as measured" if edges["end"] > f_max else " with its upper bound" if edges["end"] < 1.1 * edges["start"] else
            f", as measured up to about {MHz(edges['end'])} and above with its upper bound")
        return [f"{text}. {BEYOND}" if edges["beyond"] and width < f_max else text]
    if f < f_max:
        out.append(f"above about {MHz(f)} " + (
            "the harmonics of the waveform are the noise of the oscilloscope. The emission there is an upper bound" if why == "noise" else
            "the points of the waveform are too far apart. Faster edges do not show in it, so the emission there may be higher") + (
            ". With the Envelope only the spectrum of its edges counts there" if props["Spectrum"] == "Exact" else ""))
    if unknown:
        out.append("enter the bandwidth of the oscilloscope with its probe. At it they show 3 dB too little and above it next to nothing, so the "
                   "emission there may be higher")
    return out


# ---- what hangs at a port -------------------------------------------------------------------------------------------
def impedance(props: dict, ev, f) -> np.ndarray:
    """Impedance (ohm) at the frequencies f: R, L and C in series."""
    f = np.asarray(f, float)
    w = 2 * np.pi * f
    z = np.zeros(len(f), complex)
    for key in ("R", "L", "C"):
        text = str(props.get(key, "")).strip()
        if not text:
            continue
        x = float(ev.value(text))
        if x < 0 or not math.isfinite(x) or (key == "C" and x == 0):
            raise SignalError(f"{key} = {text}: the value must be positive")
        z = z + (x if key == "R" else 1j * w * x if key == "L" else 1 / (1j * w * x))
    return z


def conditions(signals: dict, names: list[str], ev, n, T: float, notes: list | None = None):
    """What the ports `names` are connected to at the harmonics n: arrays (harmonic, port) p, q, s of p V + q I = s with the
    voltage V and the current I into the design, effective values. Ports without an entry are open. The waveform of a Current is the
    one through the part, from its plus to its minus like the drain current of a transistor: it leaves the design at the plus."""
    n = np.atleast_1d(np.asarray(n, int))
    p, q, s = (np.zeros((len(n), len(names)), complex) for _ in range(3))
    for k, name in enumerate(names):
        props = signals["ports"].get(name) or schema.defaults(schema.SIGNAL)
        d = props["Drive"]
        if d in ("Open", "Current"):
            q[:, k] = -1
        else:
            p[:, k] = 1
            if d in ("Source", "Passive"):
                try:
                    q[:, k] = impedance(props, ev, n / T)
                except SignalError as e:
                    raise SignalError(f"Signals, {name}: {e}") from e
        if d in DRIVEN:
            s[:, k] = harmonics(signals, name, ev, n, T, notes)
    return p, q, s


def check(design, ev) -> str | None:
    """What is wrong with the signals of a design, None if they can be used."""
    s = get(design)
    if s is None or not _driven(s):
        return "No port has a signal: Edit Sources > Signals"
    names = [e.name for e in design.ports()]
    lacks = {n: x for n, x in unfinished(s).items() if n in names}
    if lacks:                                            # all at once
        return _ask(lacks, not s["Frequency"].strip() and all(p["Waveform"] != "Data" for p in _driven(s).values()))
    try:
        T = period(s, ev)
        conditions(s, names, ev, [1], T)
        still = [n for n, p in _driven(s).items() if n in names and np.ptp(waveform(s, n, ev, 201, T)[1]) == 0]
    except Exception as e:  # noqa: BLE001  (also an expression that cannot be evaluated)
        return str(e)
    if len(still) == sum(n in names for n in _driven(s)):
        return f"Signals: nothing switches, the low and the high level of {', '.join(still)} are the same"
    return None
