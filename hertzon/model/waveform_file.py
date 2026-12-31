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


def _levels(v: np.ndarray) -> tuple[float, float]:
    """The two values at which a waveform stays longest, well apart from each other, the more frequent one first: its settled levels
    without the ringing."""
    a, b = float(v.min()), float(v.max())
    if not b > a:
        return a, b
    count, at = np.histogram(v, 256, (a, b))
    wide = np.convolve(count, [1, 1, 1], "same")        # noise and the steps of the converter spread a level over a few bins
    first = int(np.argmax(wide))
    other = int(np.argmax(np.where(abs(np.arange(256) - first) > 38, wide, -1)))
    return tuple(float(np.median(v[(v >= at[max(k - 1, 0)]) & (v <= at[min(k + 2, 256)])])) for k in (first, other))


def levels(v: np.ndarray) -> tuple[float, float]:
    """The lower and the upper one of these values."""
    a, b = _levels(v)
    return min(a, b), max(a, b)


def _changes(t: np.ndarray, v: np.ndarray) -> np.ndarray:
    """(time, +1 or -1) of every change from one level to the other. They count close to the more frequent level, since the other one can be a ramp,
    such as the current of a switch in a converter. Noise and a strong ringing pass that value several times in a row: together one change,
    or none if they end where they began."""
    first, other = _levels(v)
    if abs(other - first) <= 1e-9 * max(abs(other), abs(first), 1e-300):
        return np.zeros((0, 2))
    cross = _crossings(t, v, first + 0.25 * (other - first))
    if len(cross) < 2:
        return cross
    gaps = np.diff(cross[:, 0])
    group = np.r_[0, np.cumsum(gaps > 0.02 * gaps.max())]
    return cross[np.searchsorted(group, np.arange(group[-1] + 1))[np.bincount(group) % 2 == 1]]


def find_period(t: np.ndarray, v: np.ndarray) -> float | None:
    """The period (s) of a waveform from its rising edges, None without a regular one."""
    at = _changes(t, v)
    gaps = np.diff(at[at[:, 1] > 0, 0])
    if not len(gaps):
        return None
    T = float(np.median(gaps))
    good = gaps[abs(gaps - T) < 0.1 * T]
    return float(good.mean()) if len(good) >= max(1, 0.7 * len(gaps)) else None


def _edges(t: np.ndarray, v: np.ndarray, T: float) -> list[tuple]:
    """(start, end, before, after, slope, bend) of the last changes of level: the last time at 10 % and the first at 90 % between the values that the
    straight lines before and after a change have at its place, and the slope of the line after it. The lines go through what lies between two changes
    without the ringing at its begin and the next edge. bend: the value at which one line goes on as the other without a step, or None."""
    ends = np.r_[t[0], _changes(t, v)[:, 0], t[-1]][-14:]
    part = lambda a, b: slice(np.searchsorted(t, a, "right"), np.searchsorted(t, b))  # noqa: E731
    lines = []
    for a, b in zip(ends[:-1], ends[1:]):
        on = part(a + 0.4 * (b - a), a + 0.8 * (b - a))
        lines.append(np.polyfit(t[on] - a, v[on], 1) if on.stop - on.start >= 8 and b - a > 0.01 * T else None)
    out = []
    for i in range(1, len(ends) - 1):
        if lines[i - 1] is None or lines[i] is None:
            continue
        x, before, after = ends[i], float(np.polyval(lines[i - 1], ends[i] - ends[i - 1])), float(lines[i][1])
        old, new = lines[i - 1][0], lines[i][0]
        back = (after - before) / (new - old) if new != old else np.inf                         # the lines meet this long before the change
        half = np.interp(x - back / 2, t, v) - np.array([before - old * back / 2, after - new * back / 2]) if abs(back) < T else np.zeros(2)
        bend = float(after - new * back) if abs(half[int(back > 0)]) < abs(half[int(back < 0)]) else None
        near = part((ends[i - 1] + x) / 2, (x + ends[i + 1]) / 2)
        share = (v[near] - before) / (after - before or 1.0)
        a, b = (_crossings(t[near], share, level) for level in (0.1, 0.9))
        b = b[b[:, 1] > 0, 0]
        a = a[(a[:, 1] > 0) & (a[:, 0] <= b[0]), 0] if len(b) else b
        if len(a):
            out.append((float(a[-1]), float(b[0]), before, after, float(new), bend))
    return out


def describe(t, v) -> dict:
    """What a waveform that switches between two levels looks like, in the terms of the trapezoid (schema.SIGNAL): 'period' and
    'frequency', the settled levels 'low' and 'high', 'duty' (%), 'rise' and 'fall' (s, 0 to 100 %, extrapolated from 10 to
    90 %), 'start' of the last rising edge (s), and where it rings 'ring_percent', 'ring_frequency' and 'ring_decay'; 'ramp', the first and the last
    value of a level that is one; 'rise_fast' and 'fall_fast' (s) where an edge has the spectrum of a faster one, 'missing' and 'missing_at': see
    _cover; 'content', 'content_limit': see content; 'edge_step': distance of the points on the edges (s). Without a regular period only 'min' and
    'max'."""
    t, v = np.asarray(t, float), np.asarray(v, float)
    out = {"points": len(t), "duration": float(t[-1] - t[0]), "step": float(np.median(np.diff(t))), "min": float(v.min()), "max": float(v.max())}
    T = find_period(t, v)
    if not T:
        return out
    edges = _edges(t, v, T)
    up, down = ([e for e in edges if (e[3] > e[2]) == d] for d in (True, False))
    if not up or not down:
        return out
    rise, fall = (float(np.median([e[1] - e[0] for e in x])) / 0.8 for x in (up, down))
    # one height for both edges of the trapezoid: their mean in the power that they have from 30 MHz on, so a slow edge hardly counts. The level that is
    # the same at both stays
    below, above = (np.array([np.median([e[k] for e in up]), np.median([e[5 - k] for e in down])]) for k in (2, 3))
    swing = float(np.sqrt(np.average((above - below) ** 2, weights=[min(1.0, 1e-8 / x) ** 2 for x in (rise, fall)])))
    low = float(below.mean() if np.ptp(below) <= np.ptp(above) else above.mean() - swing)
    out.update(period=T, frequency=1 / T, low=low, high=low + swing, rise=rise, fall=fall)
    for a, b in ((up[-1], down[-1]), (down[-1], up[-1])):
        a, b = a[3] if a[5] is None else a[5], b[2] if b[5] is None else b[5]
        if abs(b - a) > 0.1 * swing:
            out["ramp"] = (float(a), float(b))
    out["content"], out["content_limit"] = content(t, v, T)
    near = np.zeros(len(t) - 1, bool)                   # the distance of the points on the edges
    for x, y, *_ in edges:
        near[max(np.searchsorted(t, x) - 1, 0):np.searchsorted(t, y) + 1] = True
    out["edge_step"] = float(np.median(np.diff(t)[near]))
    out["start"] = max(e[0] for e in up) - 0.1 * rise
    on = [(b[0] + b[1] - a[0] - a[1]) / 2 for a, b in zip(edges[:-1], edges[1:]) if a[3] > a[2] and b[3] < b[2]]
    if on:
        out["duty"] = 100 * float(np.median(on)) / T
        rest, last = min(np.median(on), T - np.median(on)), t >= t[-1] - T
        noise = np.hypot((_noise(t[last], v[last], T) or 0) / swing, 0.0015)                    # and the steps of an 8-bit converter
        out.update(_ringing(t, v / swing, edges, swing, rest, float(np.clip(4 * noise, 0.01, 0.03))))
        out.update(_cover(t, v / swing, out, up, down, rest, noise))
    return out


def _cover(t, v, out: dict, up, down, rest: float, noise: float) -> dict:
    """What a trapezoid with the values of `out` would miss of the spectrum of the measured edges (v in parts of the swing, its noise too).
    'rise_fast', 'fall_fast': the length (s) of the straight edge that covers the spectrum of an edge with a fast part, a step or a small ringing in it.
    'missing', 'missing_at' (dB, Hz): where no such edge does, by more than 2 dB above 10 MHz; a trapezoid is no picture of such a signal.
    Frequencies at which the noise is closer than 13 dB do not count."""
    slow = max(out["rise"], out["fall"])
    length = 2.25 * slow + min(max(2 * slow, 4 * out.get("ring_decay", 0)), rest / 2)
    step = max(out["edge_step"], length / 16384)
    n = int(max(length / step, 8))
    size = 4 * 2 ** int(np.ceil(np.log2(n)))
    w = 2 * np.pi * np.fft.rfftfreq(size, step)[1:]
    floor = 2 * n * noise ** 2 * (1 - np.cos(w * step))
    seen, ring, beside = w < 0.8 * np.pi / step, 0.0, True
    if "ring_percent" in out:
        wr, s = 2 * np.pi * out["ring_frequency"], 1 / out["ring_decay"]
        ring = out["ring_percent"] / 100 * w * wr / abs((s + 1j * w) ** 2 + wr * wr)
        beside = (w < 0.6 * wr) | (w > 1.6 * wr)            # next to the ringing its size decides, not the edge
    own, fast = {}, {}
    for key, edges in (("rise", up), ("fall", down)):
        at = [a for a in (e[0] - 1.125 * slow for e in edges) if a >= t[0] and a + n * step <= t[-1]][-5:]
        if not at:
            return {}
        power = np.mean([abs(np.fft.rfft(np.diff(np.interp(a + step * np.arange(n + 1), t, v)), size)[1:]) ** 2 for a in at], 0)
        own[key] = np.maximum(power - floor, 0)
        least = np.sqrt(own[key]) - 2 * np.sqrt(floor / len(at))                                # at least this much is not noise
        more = seen & beside & (power > 20 * floor) & (least > 1.12 * (np.minimum(1, 2 / (w * out[key])) + ring))
        if more.any():
            fast[key] = max(step, float((2 / (w * (least - ring))[more]).min()))
            if fast[key] > 0.85 * out[key]:
                del fast[key]
    use = seen & (w > 2 * np.pi * 10e6) & (own["rise"] + own["fall"] > 40 * floor)
    for times in ({**out, **fast}, out):
        lack = (own["rise"] + own["fall"]) / sum((np.minimum(1, 2 / (w * times[key])) + ring) ** 2 for key in own)
        if not use.any() or lack[use].max() < 10 ** 0.2:
            return {f"{key}_fast": x for key, x in fast.items()}
    k = int(np.argmax(np.where(use, lack, 0)))
    return {"missing": float(10 * np.log10(lack[k])), "missing_at": float(w[k] / 2 / np.pi)}


def _noise(t, v, T: float) -> float | None:
    """The noise (effective value) of one period of a measured waveform: second differences where it rests, in the later half of what lies between two
    edges. None without any: a simulator writes fewer points where nothing happens."""
    dt = np.diff(t)
    lo, hi = levels(v)
    edges = _crossings(t, v, (lo + hi) / 2)[:, 0]
    since = t - edges[np.maximum(np.searchsorted(edges, t, side="right") - 1, 0)] if len(edges) else np.full(len(t), np.inf)
    until = edges[np.minimum(np.searchsorted(edges, t), len(edges) - 1)] - t if len(edges) else np.full(len(t), np.inf)
    rest = np.flatnonzero((since > until) & (until > 0.02 * T))
    rest = rest[(rest > 0) & (rest < len(t) - 1)]
    if np.ptp(dt) >= 0.5 * np.median(dt) or len(rest) < 20:
        return None
    return float(np.sqrt(np.mean((v[rest - 1] - 2 * v[rest] + v[rest + 1]) ** 2) / 6))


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
    sigma = _noise(t, v, T)
    if sigma is None:
        return top, "step"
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


def _ringing(t, v, edges, swing, length, least) -> dict:
    """The oscillation after the edges about the line that follows, of the rising or the falling ones: those with the higher peak in the spectrum. A
    trapezoid rings after both. v in parts of the swing; half waves count from `least` on."""
    best, out = 0.0, {}
    for up in (True, False):
        found = []
        for x, y, before, after, slope, _ in edges:
            on = (t > y) & (t < y + 0.6 * length)
            if (after > before) != up or on.sum() < 8:
                continue
            a, b = t[on], v[on] - (after + slope * (t[on] - x)) / swing
            z = _crossings(a, b, 0.0)[:, 0]
            parts = [(p, q, np.abs(b[(a >= p) & (a <= q)]).max(initial=0.0)) for p, q in zip(z[:-1], z[1:])]
            big = [part for part in parts if part[2] > least]
            if len(big) < 3:
                continue
            half = np.median([q - p for p, q, _ in big[:3]])                # one half wave after the other: later there is only noise
            row = next((k for k in range(1, len(big)) if big[k][0] - big[k - 1][1] > 0.5 * half or
                        not 0.4 < (big[k][1] - big[k][0]) / half < 2.5), 12)
            big = big[:min(row, 12)]
            if len(big) < 3:
                continue
            half = np.median([q - p for p, q, _ in big])
            peaks, size = np.array([(p + q) / 2 for p, q, _ in big]), np.array([part[2] for part in big])
            begin = max(y + (y - x) / 8, peaks[0] - half)                       # the end of the edge, which a slow one hardly shows
            decay, at = np.polyfit(peaks - begin, np.log(size), 1, w=size)
            if decay < 0 and half > 0:
                found.append((100 * float(np.exp(at)), 1 / (2 * half), -1 / decay))
        if found:
            size, f, tau = (float(x) for x in np.median(np.array(found), 0))
            if size * f * tau > best:
                best, out = size * f * tau, {"ring_percent": size, "ring_frequency": f, "ring_decay": tau}
    return out
