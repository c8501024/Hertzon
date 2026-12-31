"""Waveforms from oscilloscopes and circuit simulators: reads the text files that they write (`read`) and says what a signal looks
like (`describe`): levels, period, edges, ringing."""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path

import numpy as np

MOST_POINTS = 100_000          # per file kept in a project
BEYOND = 1e30                  # oscilloscopes write such a value, or infinity, where the signal leaves the screen
_TIME = {"s": 1.0, "sec": 1.0, "second": 1.0, "seconds": 1.0, "ms": 1e-3, "us": 1e-6, "ns": 1e-9, "ps": 1e-12}
_NUMBER = r"([-+]?\d[\d.]*(?:e[-+]?\d+)?)"


class SignalError(ValueError):
    pass


def _text(source) -> str:
    """The text of a file in the encodings that such files have, with u for micro."""
    if isinstance(source, str) and "\n" in source:
        text = source
    else:
        raw = Path(source).read_bytes()
        try:
            text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", errors="replace")
    return text.replace("\u00b5", "u").replace("\u03bc", "u")


def _number(text: str, comma: bool) -> float | None:
    text = text.strip().strip('"')
    if text.strip("+-") in ("\u221e", "inf", "Infinity"):
        return np.inf
    try:
        return float(text.replace(",", ".") if comma else text)
    except ValueError:
        return None


def _unit(name: str) -> float:
    """The unit of a time column in seconds: 'Time (us)', '[ns]', 'in ms', 'second'."""
    m = re.search(r"(?:^|[\s\[(/,_])(ms|us|ns|ps|s|sec|seconds?)\s*[\])]?\s*$", name.strip(), re.I)
    return _TIME[m.group(1).lower()] if m else 1.0


def _is_units(names: list[str]) -> bool:
    """A line below the names of the columns that has only their units."""
    return all(re.fullmatch(r"\W*(sequence|seconds?|[numk]?(s|v|a|w|volts?|amps?|amperes?|watts?)|)\W*", x, re.I) for x in names) and any(names)


def read(source) -> dict:
    """{"t": [s], "columns": {name: values}, "notes": [text]} of a text file from a circuit simulator or an oscilloscope: the
    first column of numbers is the time, separated by comma, semicolon, tab or spaces. The lines above name the columns; a time
    unit such as "Time (us)" or "[ns]" is used, and so are the start and the step of files without the time of every point.
    A file with more points than fit into a project keeps its last periods."""
    lines = [x for x in _text(source).splitlines() if x.strip(" \t,;")]
    body = lines[len(lines) // 2] if lines else ""
    sep = next((c for c in (";", "\t", ",") if c in body), None)
    comma = sep != "," and "," in body                  # 1,5;2,0 has decimal commas
    cells = lambda line: [x.strip().strip('"') for x in (line.split() if sep is None else next(csv.reader([line], delimiter=sep)))]  # noqa: E731
    use = [k for k, x in enumerate(cells(body)) if _number(x, comma) is not None]
    if not use:
        raise SignalError("No waveform found: the file needs a column with the time and one with the signal")

    def values(line):
        c = cells(line)
        v = [_number(c[k], comma) if k < len(c) else None for k in use]
        return None if None in v else v
    first = next((k for k, x in enumerate(lines) if values(x) is not None), len(lines))
    try:
        text = "\n".join(lines[first:])
        a = np.loadtxt(io.StringIO(text.replace(",", ".") if comma else text), delimiter=sep, usecols=use, ndmin=2, comments=None)
    except ValueError:                                  # lines in between that are no numbers
        rows = [values(x) for x in lines[first:]]
        a = np.array([x for x in rows if x is not None], float).reshape(-1, len(use))
        if len(rows) - len(a) > 0.01 * len(a):
            raise SignalError(f"No waveform found: {len(a)} lines with {len(use)} numbers, {len(rows) - len(a)} lines in between "
                              "that are not") from None
    if len(a) < 4:
        raise SignalError(f"No waveform found: {len(a)} lines with {len(use)} numbers")
    names, top = _names(lines, first, cells, use)
    t, a, names = _time(a, names, top)
    for i, n in enumerate(names):                       # mV, mA, kV
        m = re.search(r"(?:[\[(/]|\bin\s)\s*([numk])([VA])\s*[\])]?\s*$", n)
        if m:
            a[:, i] *= {"n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3}[m.group(1)]
            names[i] = n[:m.start(1)] + n[m.start(2):]
    beyond = np.any(np.isinf(a) | (np.abs(a) > BEYOND), axis=1)
    if np.any(beyond):
        raise SignalError(f"{int(beyond.sum())} of {len(a)} points lie outside the screen of the oscilloscope. Measure again with a larger "
                          "vertical scale: cut-off tops change the spectrum")
    if not (np.all(np.isfinite(a)) and np.all(np.isfinite(t))):
        raise SignalError("The waveforms have values that are not numbers")
    t, a, notes = _fit(t, a)
    cols: dict[str, list] = {}
    for i, n in enumerate(names):
        n = n or f"Column {i + 2}"
        while n in cols:
            n += "'"
        cols[n] = a[:, i].tolist()
    return {"t": t.tolist(), "columns": cols, "notes": notes}


def _names(lines: list[str], first: int, cells, use: list[int]) -> tuple[list[str], str]:
    """The names of the columns with their units, and all text above the numbers."""
    top = "\n".join(lines[:max(first, 1)])
    pick = lambda c: [c[k] if k < len(c) else "" for k in use]  # noqa: E731
    head = [c for c in (cells(x.lstrip("#% ")) for x in lines[max(0, first - 4):first]) if len([x for x in c if x]) >= min(2, len(use))]
    if not head:                                        # a file whose first columns are the settings, line by line
        source = next((c[1] for c in map(cells, lines[:40]) if len(c) > 1 and c[0].lower() == "source"), "")
        return ["Time", *([source] if len(use) == 2 else [""] * (len(use) - 1))], top
    names = pick(head[-1])
    if _is_units(names) and len(head) > 1 and any(pick(head[-2])):
        above = pick(head[-2])
        units = [u.strip("()[] ") for u in names]
        names = [f"{'Channel ' * n.isdigit()}{n} ({u})" if n and u else n or u for n, u in zip(above, units)]
        names[0] = units[0] or names[0]
    return names, top


def _time(a: np.ndarray, names: list[str], top: str):
    """(time in s, signals, their names) of the table a: from its first column, or from the start and step in the text above."""
    n = np.arange(len(a))
    start = re.search(r"\bt0\s*=\s*" + _NUMBER, top, re.I), re.search(r"\btinc\s*=\s*" + _NUMBER, top, re.I)
    if all(start):
        t0, dt = (float(m.group(1)) for m in start)
        return t0 + dt * n, a, names if len(names) == a.shape[1] else [""] * a.shape[1]
    rows = [r for r in csv.reader(top.splitlines())]
    for r, q in zip(rows[:-1], rows[1:]):
        low = [x.strip().lower() for x in r]
        if "start" in low and "increment" in low and len(q) > low.index("increment"):
            t0, dt = float(q[low.index("start")]), float(q[low.index("increment")])
            return t0 + dt * a[:, 0], a[:, 1:], names[1:]
    if a.shape[1] > 1:
        t = a[:, 0] * _unit(names[0])
        step = np.diff(t)
        if np.all(step >= 0) and t[-1] > t[0]:
            if len(t) > 50 and np.mean(step == 0) > 0.1:    # times written with too few digits
                t = np.linspace(t[0], t[-1], len(t))
            return t, a[:, 1:], names[1:]
    step = re.search(r"(?:sample interval|sampling (?:interval|period)|hresolution)[^\d+-]*" + _NUMBER, top, re.I)
    if step and float(step.group(1)) > 0:
        return float(step.group(1)) * n, a, names if len(names) == a.shape[1] else [""] * a.shape[1]
    raise SignalError("The first column must be the time, rising from line to line")


def _fit(t: np.ndarray, a: np.ndarray):
    """Not more than MOST_POINTS: the last periods, then means of neighbours."""
    notes = []
    if len(t) <= MOST_POINTS:
        return t, a, notes
    n, k = len(t), int(np.argmax(np.ptp(a, axis=0) > 0))
    T = find_period(t, a[:, k])
    if T and t[-1] - t[0] > 3.2 * T:
        on = t >= t[-1] - 3.1 * T
        t, a = t[on], a[on]
        notes.append(f"Of {n} points the last three periods are kept")
    if len(t) > MOST_POINTS:
        m = int(np.ceil(len(t) / MOST_POINTS))
        use = len(t) // m * m
        t, a = t[:use].reshape(-1, m).mean(1), a[:use].reshape(-1, m, a.shape[1]).mean(1)
        dt = float(np.median(np.diff(t)))
        notes.append(f"Every {m} points are one now, {dt * 1e9:.3g} ns apart: nothing is left above about {0.35 / dt / 1e6:.3g} MHz. "
                     "Export fewer periods to keep it")
    return t, a, notes


# ---- what a waveform looks like -------------------------------------------------------------------------------------
def _crossings(t: np.ndarray, v: np.ndarray, level: float) -> np.ndarray:
    """Times at which v passes the level, with a sign for the direction: (time, +1 or -1)."""
    k = np.flatnonzero((v[:-1] < level) != (v[1:] < level))
    d = v[k + 1] - v[k]
    return np.stack([t[k] + (level - v[k]) / np.where(d == 0, 1, d) * (t[k + 1] - t[k]), np.sign(d)], 1)


def _edges(t: np.ndarray, v: np.ndarray, lo: float, hi: float) -> list[tuple[float, float, int]]:
    """(start, end, +1 or -1) of every change between the levels, from the last time at 10 % to the first at 90 %."""
    a, b = _crossings(t, v, lo + 0.1 * (hi - lo)), _crossings(t, v, lo + 0.9 * (hi - lo))
    marks = sorted([(x, 0, s) for x, s in a] + [(x, 1, s) for x, s in b])
    return [(x, y, 1 if p == 0 else -1) for (x, p, s), (y, q, r) in zip(marks[:-1], marks[1:]) if p != q and s == r == (1 if p == 0 else -1)]


def levels(v: np.ndarray) -> tuple[float, float]:
    """The two values at which a waveform stays longest, one in each half of its range: its settled levels without the ringing."""
    a, b = float(v.min()), float(v.max())
    if not b > a:
        return a, b
    count, at = np.histogram(v, 256, (a, b))
    wide = np.convolve(count, [1, 1, 1], "same")        # noise and the steps of the converter spread a level over a few bins
    out = []
    for k in (int(np.argmax(wide[:128])), 128 + int(np.argmax(wide[128:]))):
        out.append(float(np.median(v[(v >= at[max(k - 1, 0)]) & (v <= at[min(k + 2, 256)])])))
    return out[0], out[1]


def find_period(t: np.ndarray, v: np.ndarray) -> float | None:
    """The period (s) of a waveform from its rising edges through the middle between its levels, None without a regular one."""
    lo, hi = levels(v)
    if hi - lo <= 1e-9 * max(abs(hi), abs(lo), 1e-300):
        return None
    mid, band = (hi + lo) / 2, 0.2 * (hi - lo)
    # hysteresis: ringing around the middle is one edge
    state = np.where(v > mid + band, 1, np.where(v < mid - band, -1, 0))
    known = np.flatnonzero(state)
    rise = known[1:][(state[known[1:]] == 1) & (state[known[:-1]] == -1)]
    if len(rise) < 2:
        return None
    cross = _crossings(t, v, mid)
    up = cross[cross[:, 1] > 0, 0]
    edges = up[np.maximum(np.searchsorted(up, t[rise], side="right") - 1, 0)]
    gaps = np.diff(edges)
    T = float(np.median(gaps))
    good = gaps[abs(gaps - T) < 0.1 * T]
    return float(good.mean()) if len(good) >= max(1, 0.7 * len(gaps)) else None


def describe(t, v) -> dict:
    """What a waveform that switches between two levels looks like, in the terms of the trapezoid (schema.SIGNAL): 'period' and
    'frequency', the settled levels 'low' and 'high', 'duty' (%), 'rise' and 'fall' (s, 0 to 100 %, extrapolated from 10 to
    90 %), 'start' of the last rising edge (s), and where it rings 'ring_percent', 'ring_frequency' and 'ring_decay'; 'content', 'content_limit': see there; 'edge_step': distance
    of the points on the edges (s). Without a
    regular period only 'min' and 'max'."""
    t, v = np.asarray(t, float), np.asarray(v, float)
    out = {"points": len(t), "duration": float(t[-1] - t[0]), "step": float(np.median(np.diff(t))), "min": float(v.min()), "max": float(v.max())}
    T = find_period(t, v)
    if not T:
        return out
    lo, hi = levels(v)
    edges = _edges(t, v, lo, hi)
    rise, fall = ([y - x for x, y, s in edges if s == d] for d in (1, -1))
    if not rise or not fall or not hi > lo:
        return out
    out.update(period=T, frequency=1 / T, low=lo, high=hi, rise=float(np.median(rise)) / 0.8, fall=float(np.median(fall)) / 0.8)
    out["content"], out["content_limit"] = content(t, v, T)
    near = np.zeros(len(t) - 1, bool)                   # the distance of the points on the edges
    for x, y, _ in edges:
        near[max(np.searchsorted(t, x) - 1, 0):np.searchsorted(t, y) + 1] = True
    out["edge_step"] = float(np.median(np.diff(t)[near]))
    out["start"] = float(max(x for x, _, s in edges if s > 0) - 0.1 * out["rise"])
    middle = [((x + y) / 2, s) for x, y, s in edges]
    on = [b - a for (a, s), (b, r) in zip(middle[:-1], middle[1:]) if s > 0 > r]
    if on:
        out["duty"] = 100 * float(np.median(on)) / T
        out.update(_ringing(t, v, lo, hi, edges, min(np.median(on), T - np.median(on))))
    return out


def content(t, v, T: float) -> tuple[float, str]:
    """(Hz, why): up to which frequency a measured waveform with the period T says something. 'noise': above it the harmonics are
    those of the noise of the oscilloscope, 'step': the points are too far apart for more, '': there is no such limit below
    the frequency that the points allow."""
    t, v = np.asarray(t, float), np.asarray(v, float)
    on = t >= t[-1] - T
    t, v = t[on], v[on]
    if len(t) < 16:
        return 0.0, "step"
    dt = np.diff(t)
    steep = abs(np.diff(v)) > 0.05 * np.ptp(v)
    step = float(np.median(dt[steep])) if steep.any() else float(np.median(dt))
    top = 0.4 / max(step, 1e-15)
    n = int(np.clip(round(T / max(float(np.median(dt)), 1e-15)), 64, 4 * MOST_POINTS))
    # noise: second differences where the waveform rests, in the later half of what lies between two edges
    lo, hi = levels(v)
    edges = _crossings(t, v, (lo + hi) / 2)[:, 0]
    since = t - edges[np.maximum(np.searchsorted(edges, t, side="right") - 1, 0)] if len(edges) else np.full(len(t), np.inf)
    until = edges[np.minimum(np.searchsorted(edges, t), len(edges) - 1)] - t if len(edges) else np.full(len(t), np.inf)
    rest = np.flatnonzero((since > until) & (until > 0.02 * T))
    rest = rest[(rest > 0) & (rest < len(t) - 1)]
    even = np.ptp(dt) < 0.5 * np.median(dt)             # a simulator writes fewer points where nothing happens, and no noise
    if not even or len(rest) < 20:
        return top, "step"
    sigma = float(np.sqrt(np.mean((v[rest - 1] - 2 * v[rest] + v[rest + 1]) ** 2) / 6))
    x = np.linspace(t[0], t[0] + T, n, endpoint=False)
    y = np.interp(x, t, v)
    y = y - (y[-1] - y[0]) * (x - x[0]) / T
    a = 2 * abs(np.fft.rfft(y))[1:] / n
    f = np.arange(1, len(a) + 1) / T
    band = np.floor(6 * np.log2(f / f[0])).astype(int)
    level = np.sqrt(np.bincount(band, a ** 2) / np.maximum(np.bincount(band), 1))
    good = np.flatnonzero(level > 2 * 2 * sigma / np.sqrt(n))
    last = float(f[0] * 2 ** ((good[-1] + 1) / 6)) if len(good) else 0.0
    return (last, "noise") if last < 0.8 * top else (top, "step")


def _ringing(t, v, lo, hi, edges, length) -> dict:
    """The oscillation after the rising edges about the upper level."""
    found = []
    for x, y, s in edges:
        if s < 0:
            continue
        on = (t > y) & (t < y + 0.6 * length)
        if on.sum() < 8:
            continue
        a, b = t[on], v[on] - hi
        z = _crossings(a, b, 0.0)[:, 0]
        parts = [(p, q, np.abs(b[(a >= p) & (a <= q)]).max(initial=0.0)) for p, q in zip(z[:-1], z[1:])]
        big = [x for x in parts if x[2] > 0.03 * (hi - lo)]
        if len(big) < 3:
            continue
        big = big[:12]
        half = np.median([q - p for p, q, _ in big])
        peaks, size = np.array([(p + q) / 2 for p, q, _ in big]), np.array([x[2] for x in big])
        slope = np.polyfit(peaks, np.log(size), 1)[0]
        if slope < 0 and half > 0:
            first = float(np.exp(np.polyval(np.polyfit(peaks, np.log(size), 1), y)))
            found.append((100 * first / (hi - lo), 1 / (2 * half), -1 / slope))
    if not found:
        return {}
    a, f, tau = np.median(np.array(found), 0)
    return {"ring_percent": float(a), "ring_frequency": float(f), "ring_decay": float(tau)}
