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

import csv
import io
import json
import math
import re
from pathlib import Path

import numpy as np

from . import schema

DRIVEN = ("Voltage", "Current", "Source")
SEP = " : "                    # "file : column" of the property Column
MOST_POINTS = 100_000          # per waveform file kept in a project


class SignalError(ValueError):
    pass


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


# ---- waveform files -------------------------------------------------------------------------------------------------
_TIME = {"s": 1.0, "ms": 1e-3, "us": 1e-6, "µs": 1e-6, "μs": 1e-6, "ns": 1e-9, "ps": 1e-12}


def _number(text: str, comma: bool) -> float | None:
    text = text.strip().strip('"')
    try:
        return float(text.replace(",", ".") if comma else text)
    except ValueError:
        return None


def read_csv(source) -> dict:
    """{"t": [s], "columns": {name: values}} of a text file from a circuit simulator or an oscilloscope: the first column is
    the time, separated by comma, semicolon, tab or spaces. Lines of text before the numbers are skipped, the last one with
    as many entries as the numbers names the columns; a time unit in it such as "Time (us)" or "Time [ns]" is used."""
    text = source if isinstance(source, str) and "\n" in source else Path(source).read_text(encoding="utf-8-sig", errors="replace")
    lines = [x for x in text.splitlines() if x.strip()]
    body = lines[len(lines) // 2] if lines else ""
    sep = next((c for c in (";", "\t", ",") if c in body), None)
    comma = sep != "," and "," in body                  # 1,5;2,0 has decimal commas

    def cells(line: str) -> list[str]:
        out = line.split() if sep is None else next(csv.reader(io.StringIO(line), delimiter=sep))
        while out and not out[-1].strip():
            out.pop()
        return [x.strip() for x in out]
    width = len(cells(body))
    if width < 2:
        raise SignalError("No waveform found: the file needs a column with the time and one with the signal")
    head, rows, skipped = None, [], 0
    for line in lines:
        c = cells(line)
        v = [_number(x, comma) for x in c]
        if len(c) >= width and None not in v[:width]:
            rows.append(v[:width])
        elif rows:
            skipped += 1
        elif len(c) == width:
            head = c
    if len(rows) < 4 or skipped > 0.01 * len(rows):
        raise SignalError(f"No waveform found: {len(rows)} lines with {width} numbers, {skipped} lines in between that are not")
    a = np.array(rows, float)
    if not np.all(np.isfinite(a)):
        raise SignalError("The waveforms have values that are not numbers (nan or inf)")
    names = head or ["Time"] + [f"Column {i + 1}" for i in range(1, width)]
    unit = re.search(r"[\[(/,]\s*(ms|us|µs|μs|ns|ps|s)\s*[\])]?\s*$", names[0], re.I)
    t = a[:, 0] * (_TIME[unit.group(1).lower()] if unit else 1.0)
    if np.any(np.diff(t) < 0):
        raise SignalError("The first column must be the time, rising from line to line")
    if len(t) > MOST_POINTS:
        raise SignalError(f"The file has {len(t)} points; {MOST_POINTS} fit into a project. Export fewer periods or a "
                          "larger time step (1 ns is enough up to 300 MHz)")
    cols = {}
    for i in range(1, width):
        n = names[i] or f"Column {i + 1}"
        while n in cols:
            n += "'"
        cols[n] = a[:, i].tolist()
    return {"t": t.tolist(), "columns": cols}


def find_period(t: np.ndarray, v: np.ndarray) -> float | None:
    """The period (s) of a waveform from its rising edges through the middle between its levels, None without a regular one."""
    lo, hi = np.percentile(v, [2, 98])
    if hi - lo <= 1e-9 * max(abs(hi), abs(lo), 1e-300):
        return None
    mid, band = (hi + lo) / 2, 0.2 * (hi - lo)
    edges, low = [], v[0] < mid
    for i in range(1, len(v)):                          # hysteresis: ringing around the middle is one edge
        if low and v[i] > mid + band:
            j = i
            while j > 0 and v[j - 1] > mid:
                j -= 1
            d = v[j] - v[j - 1] if j else 0.0
            edges.append(t[j] if d == 0 else t[j - 1] + (mid - v[j - 1]) / d * (t[j] - t[j - 1]))
            low = False
        elif not low and v[i] < mid - band:
            low = True
    gaps = np.diff(edges)
    if len(gaps) == 0:
        return None
    T = float(np.median(gaps))
    good = gaps[abs(gaps - T) < 0.1 * T]
    return float(good.mean()) if len(good) >= max(1, 0.7 * len(gaps)) else None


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


def period(signals: dict, ev) -> float:
    """The common period (s) of all signals."""
    if signals["Frequency"].strip():
        f = ev.freq(signals["Frequency"])
        if not f > 0:
            raise SignalError("Signals: the switching frequency must be positive")
        return 1 / f
    found = {}
    for n, p in _driven(signals).items():
        if p["Waveform"] == "Data":
            T = find_period(*_data(signals, n, p))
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


def _points(signals: dict, port: str, props: dict, ev, T: float, start: float, notes: list | None = None):
    """(times, values) of one period as straight lines between points, and the ringing [(time, amplitude)]. The end has the
    value of the start; edges have a duration."""
    if props["Waveform"] == "Data":
        t0, v0 = _data(signals, port, props)
        inside = (t0 > start) & (t0 < start + T)
        t = np.r_[start, t0[inside], start + T]
        v = np.r_[np.interp(start, t0, v0), v0[inside], np.interp(start + T, t0, v0)]
        jump, span = v[-1] - v[0], np.ptp(v)
        if notes is not None and abs(jump) > 0.02 * span > 0:
            notes.append(f"{port}: the waveform does not end its period where it started ({100 * abs(jump) / span:.0f} % of its "
                         "range apart); the difference is spread over the period")
        v = v - jump * (t - start) / T
        ring = []
    else:
        def num(key):
            x = float(ev.value(props[key] or "0"))
            if not math.isfinite(x):
                raise SignalError(f"Signals, {port}: {key} is not a number")
            return x
        lo, hi, duty, tr, tf = (num(k) for k in ("Low", "High", "DutyCycle", "RiseTime", "FallTime"))
        duty = duty / 100
        tr, tf = max(tr, 1e-9 * T), max(tf, 1e-9 * T)
        if not 0 < duty < 1 or duty * T < (tr + tf) / 2 or (1 - duty) * T < (tr + tf) / 2:
            raise SignalError(f"Signals, {port}: the edges do not fit into the period (duty cycle {100 * duty:g} %, period "
                              f"{1e6 * T:.4g} us)")
        off = tr / 2 + duty * T - tf / 2                # duty cycle: between the middles of the edges
        t = _apart(np.array([0, tr, off, off + tf, T]))
        v = np.array([lo, hi, hi, lo, lo])
        amp = num("RingAmplitude") / 100 * (hi - lo)
        ring = [(tr, amp), (off + tf, -amp)] if amp else []
    d = float(ev.value(props["Delay"] or "0"))
    return t + d, v, [(x + d, a) for x, a in ring]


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
    from higher frequencies."""
    n = np.atleast_1d(np.asarray(n, int))
    props = signals["ports"][port]
    if props["Drive"] not in DRIVEN:
        return np.zeros(len(n), complex)
    T = period(signals, ev) if T is None else T
    t, v, ring = _points(signals, port, props, ev, T, _window(signals, T), notes)
    w = 2 * np.pi * n / T
    slope = np.diff(v) / np.diff(t)
    bend = slope - np.roll(slope, 1)                    # change of the slope at every point; the last point is the first one
    c = -_phases(t[:-1], bend, n, T) / (w * w * T)
    if ring:
        wr, s = _ring(props, ev, port)
        shape = wr / ((s + 1j * w) ** 2 + wr * wr)      # Fourier transform of exp(-s t) sin(wr t) from t = 0 on
        c = c + shape / T * sum(a * np.exp(-1j * w * x) for x, a in ring)
    return math.sqrt(2) * c


def waveform(signals: dict, port: str, ev, points: int = 2001, T: float | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(time from the start of the period in s, value) over one period, for a preview."""
    T = period(signals, ev) if T is None else T
    props, start = signals["ports"][port], _window(signals, T)
    t, v, ring = _points(signals, port, props, ev, T, start)
    x = np.linspace(0, T, points) if props["Waveform"] == "Trapezoid" or len(t) > points else \
        np.unique(np.r_[np.linspace(0, T, points), np.mod(t - start, T)])
    y = np.interp(np.mod(start + x - t[0], T), t - t[0], v)
    if ring:
        wr, s = _ring(props, ev, port)
        for x0, a in ring:
            d = np.mod(start + x - x0, T)
            y = y + a * np.imag(np.exp((1j * wr - s) * d) / (1 - np.exp((1j * wr - s) * T)))      # all earlier periods
    return x, y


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
    voltage V and the current I into the design, effective values. Ports without an entry are open."""
    n = np.atleast_1d(np.asarray(n, int))
    p, q, s = (np.zeros((len(n), len(names)), complex) for _ in range(3))
    for k, name in enumerate(names):
        props = signals["ports"].get(name) or schema.defaults(schema.SIGNAL)
        d = props["Drive"]
        if d in ("Open", "Current"):
            q[:, k] = 1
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
    try:
        T = period(s, ev)
        conditions(s, [e.name for e in design.ports()], ev, [1], T)
    except Exception as e:  # noqa: BLE001  (also an expression that cannot be evaluated)
        return str(e)
    return None
