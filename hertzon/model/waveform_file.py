"""Waveforms from oscilloscopes and circuit simulators: reads the text files that they write (`read`) and says what a signal looks
like (`describe`): levels, period, edges, ringing."""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path

import numpy as np

MOST_POINTS = 100_000          # per file kept in a project
LOW = 2 * np.pi * 20e6         # the emission begins at 30 MHz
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


def levels(v: np.ndarray) -> tuple[float, float]:
    """The two values at which a waveform stays longest, well apart from each other: its settled levels without the ringing."""
    a, b = float(v.min()), float(v.max())
    if not b > a:
        return a, b
    count, at = np.histogram(v, 256, (a, b))
    wide = np.convolve(count, [1, 1, 1], "same")        # noise and the steps of the converter spread a level over a few bins
    first = int(np.argmax(wide))
    other = int(np.argmax(np.where(abs(np.arange(256) - first) > 38, wide, -1)))
    lo, hi = sorted((first, other))
    return tuple(float(np.median(v[(v >= at[max(k - 1, 0)]) & (v <= at[min(k + 2, 256)])])) for k in (lo, hi))


def _regular(below: np.ndarray, here: np.ndarray, above: np.ndarray, least: float) -> tuple | None:
    """(period, quick changes back per period, time that the changes take, [(time, direction, time it takes)] of those that switch) from the
    crossings of a level, of one a bit lower and one a bit higher; None without a period. Of one direction the quickest changes, once per period,
    and of the other direction the quickest one between two of them: a converter whose current stops rings slowly until the next period, which is
    no switching. A strong ringing after an edge passes the level several times in a row: together one change, or none if it ends where it began."""
    if len(here) < 3:
        return None
    gaps = np.diff(here[:, 0])
    group = np.r_[0, np.cumsum(gaps > 0.01 * gaps.max())]
    at = here[np.searchsorted(group, np.arange(group[-1] + 1))[np.bincount(group) % 2 == 1]]
    took = np.empty(len(at))
    for sign, a, b in ((1, below[:, 0], above[:, 0]), (-1, above[:, 0], below[:, 0])):
        on, x = at[:, 1] == sign, at[at[:, 1] == sign, 0]
        took[on] = np.r_[b, np.inf][np.searchsorted(b, x)] - np.r_[-np.inf, a][np.searchsorted(a, x, "right")]
    took = np.maximum(took, least)
    for sign in sorted((1, -1), key=lambda s: took[at[:, 1] == s].min(initial=np.inf)):
        same = at[:, 1] == sign
        quick = same & (took < 3 * took[same].min(initial=np.inf))
        own = at[quick, 0]
        gaps = np.diff(own)
        T = float(np.median(gaps)) if len(gaps) else 0.0
        good = gaps[abs(gaps - T) < 0.1 * T]
        if len(good) < max(1, 0.7 * len(gaps)):
            continue
        T = float(good.mean())
        other, long = at[~same, 0], took[~same]
        place = np.searchsorted(own, other)             # 0: before the first one, then between two, at last behind the last one
        back = [min(np.flatnonzero(place == k), key=lambda i: long[i], default=None) for k in range(len(own) + 1)]
        inner = [i for i in back[1:-1] if i is not None and np.isfinite(long[i])]
        if not inner:
            continue
        usual, phase = np.median(long[inner]), np.median((other[inner] - own[0]) % T)
        inner += [i for i in (back[0], back[-1]) if i is not None and long[i] < 2 * usual and
                  abs((other[i] - own[0] - phase + T / 2) % T - T / 2) < 0.1 * T]
        found = np.concatenate([np.stack([x, np.full(len(x), s), y], 1) for x, s, y in
                                ((own, sign, took[quick]), (other[inner], -sign, long[inner]))])
        many = ((long < 3 * usual) & (place > 0) & (place < len(own))).sum() / (len(own) - 1)
        return T, float(many), max(float(usual), float(np.median(took[quick]))), found[np.argsort(found[:, 0])]
    return None


def _switching(t: np.ndarray, v: np.ndarray) -> tuple[float | None, list[np.ndarray]]:
    """(period or None, [[(time, +1 or -1, time for a twentieth of the height)] of the changes that switch]) of a waveform: the period that most
    levels show, and the changes of the level where they are few and quick, in a tenth of the height at least. The noise of the settled levels, the
    ramp of a current and a slow oscillation are elsewhere. As a second try those of the level where they are few: a current that starts from zero
    has no edge there, but the ringing at its start looks like one."""
    low, high, n = float(v.min()), float(v.max()), 40
    cross = [_crossings(t, v, x) for x in np.linspace(low, high, n + 2)] if high > low else []
    rows = [_regular(*cross[k:k + 3], 0.5 * float(np.median(np.diff(t)))) for k in range(len(cross) - 2)]
    T = np.array([r[0] if r else np.nan for r in rows])
    votes = np.array([(abs(T - x) < 0.02 * x).sum() for x in T])
    if not votes.max(initial=0):
        return None, []
    good = abs(T / T[votes > votes.max() / 3].max() - 1) < 0.02
    few = max(1.0, min(r[1] for r, x in zip(rows, good) if x)) + 0.5
    slow = 1.7 * min(r[2] for r, x in zip(rows, good) if x and r[1] < few)
    found = []
    for most in (slow, np.inf):
        on = np.r_[False, [bool(x) and r[1] < few and r[2] <= most for r, x in zip(rows, good)], False]
        start, end = np.flatnonzero(on[1:] & ~on[:-1]), np.flatnonzero(~on[1:] & on[:-1])
        k = int(np.argmax(end - start))
        if end[k] - start[k] >= n / 10 or most > slow:
            found.append(rows[(start[k] + end[k] - 1) // 2])
    return found[0][0], [r[3] for r in found]


def find_period(t: np.ndarray, v: np.ndarray) -> float | None:
    """The period (s) of a waveform that switches, None without a regular one."""
    return _switching(t, v)[0]


def _line(t: np.ndarray, v: np.ndarray, x: float, w: float, part: tuple, least: float, near: float) -> np.ndarray:
    """The straight line (slope, value at the time 0) that the waveform follows beside the change at x: in this part of the distance w to the next
    change. If it is no line there within `least` (effective value), such as the slow ringing of a converter whose current has stopped, the
    tangent at x of a parabola closer to it, at least `near` away, where the change itself is over."""
    near = min(near, 0.03 * abs(w))
    best, line = np.inf, np.zeros(2)
    for k in range(9):
        ends = sorted((x + part[0] * w, x + part[1] * w))
        lo, hi = np.searchsorted(t, ends)
        a, b = (t[lo:hi], v[lo:hi]) if hi - lo >= 8 else ((q := np.linspace(*ends, 16)), np.interp(q, t, v))
        fit = np.polyfit(a - x, b, 2 if k else 1)
        rest = float(np.std(b - np.polyval(fit, a - x)))
        if rest < 0.9 * best:
            best, line = rest, np.array([fit[-2], fit[-1] - fit[-2] * x])
        elif best <= least:
            break
        if hi - lo < 16 or part[0] * abs(w) / 2 < near:
            break
        w /= 2
    return line


def _edges(t: np.ndarray, v: np.ndarray, T: float, at: np.ndarray) -> list[tuple]:
    """(start, end, before, after, lines, bend) of the last ones of the changes `at`: the times at 10 and 90 % between the values that the straight
    lines (slope, value at the time 0) before and after a change have at its place. The lines leave out the ringing after a change.
    bend: the time and the value at which one line goes on as the other without a step, or None: the change is a ramp."""
    at = at[-12:]
    ends, size = np.r_[t[0], at[:, 0], t[-1]], float(np.ptp(v))
    least = 0.003 * size + 1.1 * (_noise(t, v, T) or 0.0)                                      # the steps of an 8-bit converter, and the noise
    near = 8 * np.r_[at[0, 2], at[:, 2], at[-1, 2]]
    lines = [(_line(t, v, a, b - a, (0.4, 0.8), least, p), _line(t, v, b, a - b, (0.1, 0.6), least, q)) if b - a > 0.01 * T else None
             for a, b, p, q in zip(ends[:-1], ends[1:], near[:-1], near[1:])]                   # behind the one change, before the next
    out, short = [], []
    for old, new, last, (x, sign, _), following in zip(lines[:-1], lines[1:], ends[:-2], at, ends[2:]):
        if old is None or new is None:
            continue
        pairs = (old[1], new[0]), (old[0], new[0]), (old[1], new[1]), (old[0], new[1])
        steps = [s if 0 < (s := sign * float(np.polyval(q - p, x))) < 1.1 * size else 0.0 for p, q in pairs]
        if max(steps) < 0.1 * size:                     # the ringing at the start of a ramp
            continue
        # a change in the middle of a ramp or of a slow swing: from the line behind the change before, or to the one before the next
        pair = pairs[0 if steps[0] > 0.1 * size else int(np.argmax(steps))]
        before, after = (float(np.polyval(p, x)) for p in pair)
        meet = float(np.roots(pair[1] - pair[0])[0]) if pair[0][0] != pair[1][0] else np.inf
        bend = None
        if last < meet < following:                     # the line that the waveform follows between there and x tells whether it is a bend
            off = [abs(np.interp((meet + x) / 2, t, v) - np.polyval(p, (meet + x) / 2)) for p in pair]
            bend = (meet, float(np.polyval(pair[1], meet))) if off[int(meet < x)] < off[int(meet > x)] else None
        near = slice(*np.searchsorted(t, ((last + x) / 2, (x + following) / 2)))
        if near.stop - near.start < 2:
            continue
        share = (v[near] - before) / (after - before or 1.0)
        a, b = (c[c[:, 1] > 0, 0] for c in (_crossings(t[near], share, level) for level in (0.1, 0.9)))
        b = b[b >= x][:1] if np.interp(x, t[near], share) < 0.9 else b[b <= x][-1:]
        a = a[a <= b[0]] if len(b) else b
        if len(a):
            (short if min(x - last, following - x) < 0.05 * T else out).append((float(a[-1]), float(b[0]), before, after, pair, bend))
    return out if len({e[3] > e[2] for e in out}) == 2 else sorted(out + short)


def describe(t, v, bandwidth: float | None = None) -> dict:
    """What a waveform that switches between two levels looks like, in the terms of the trapezoid (schema.SIGNAL): 'period' and
    'frequency', the settled levels 'low' and 'high', 'duty' (%), 'rise' and 'fall' (s, 0 to 100 %, extrapolated from 10 to
    90 %), 'start' of the last rising edge (s), and where it rings 'ring_percent', 'ring_frequency' and 'ring_decay'; 'low_goes' and 'high_goes',
    the first and the last value of a level that changes, such as the ramp of a current; 'rise_fast' and 'fall_fast' (s) where an edge has the
    spectrum of a faster one, 'corner' (s), 'missing' and 'missing_at': see _cover; 'content', 'content_limit': see content; 'edge_step':
    distance of the points on the edges (s). Always 'min' and 'max', and for a waveform that repeats without being like a trapezoid only its period
    and content with them. bandwidth (Hz): that of the oscilloscope with its probe; what they take away of the ringing and of the spectrum is added
    again, see `lost`."""
    out, spectra = _look(np.asarray(t, float), np.asarray(v, float), bandwidth)
    return {**out, **_cover(out, spectra)} if spectra else out


def lost(f, bandwidth: float | None):
    """The factor by which an oscilloscope with this bandwidth (Hz) shows too little at the frequencies f: 3 dB there, as behind one resistor and
    capacitor. Most fall a bit less before. Above its bandwidth the factor stays, nobody knows it."""
    return np.sqrt(1 + np.minimum(np.asarray(f, float) / bandwidth, 1) ** 2) if bandwidth else 1.0


def joined(f, t) -> np.ndarray | float:
    """The factor by which the spectrum of straight lines between samples at the times t (s) is too low at the frequencies f (Hz): what lies between
    two samples is round. 1 for the points of a circuit simulator, which are as close as the waveform needs."""
    step = np.diff(t)
    mean = float(np.median(step))
    return 1 / np.sinc(np.minimum(np.asarray(f, float) * mean, 0.4)) ** 2 if step.min() > 0.5 * mean and step.max() < 1.5 * mean else 1.0


def _look(t: np.ndarray, v: np.ndarray, bandwidth: float | None = None) -> tuple[dict, dict | None]:
    """(what describe says without _cover, the spectra of the edges, None without regular ones)."""
    out = {"points": len(t), "duration": float(t[-1] - t[0]), "step": float(np.median(np.diff(t))), "min": float(v.min()), "max": float(v.max())}
    T, tries = _switching(t, v)
    if T:
        out.update(period=T, frequency=1 / T)
        out["content"], out["content_limit"] = content(t, v, T)
    for at in tries:
        edges = _edges(t, v, T, at)
        up, down = ([e for e in edges if (e[3] > e[2]) == d] for d in (True, False))
        on = [x for a, b in zip(edges[:-1], edges[1:]) if a[3] > a[2] and b[3] < b[2] and (x := (b[0] + b[1] - a[0] - a[1]) / 2) < T]
        if on:
            rise, fall = (float(np.median([e[1] - e[0] for e in x])) / 0.8 for x in (up, down))
            on = float(np.median(on))
            if (rise + fall) / 2 < min(on, T - on):
                break
    else:
        return out, None
    # one height for both edges of the trapezoid: their mean in the power that they have from 30 MHz on, so a slow edge hardly counts. The level
    # that is the same at both stays
    below, above = (np.array([np.median([e[k] for e in up]), np.median([e[5 - k] for e in down])]) for k in (2, 3))
    swing = float(np.sqrt(np.average((above - below) ** 2, weights=[min(1.0, 1e-8 / x) ** 2 for x in (rise, fall)])))
    low = float(below.mean() if np.ptp(below) <= np.ptp(above) else above.mean() - swing)
    out.update(low=low, high=low + swing, rise=rise, fall=fall)
    for key, a, b in (("high_goes", up, down), ("low_goes", down, up)):
        a, b = (float(np.median([e[5][1] if e[5] else e[k] for e in x])) for k, x in ((3, a), (2, b)))
        if abs(b - a) > 0.1 * swing:
            out[key] = (a, b)
    near = np.zeros(len(t) - 1, bool)                   # the distance of the points on the edges
    for x, y, *_ in edges:
        near[max(np.searchsorted(t, x, "right") - 1, 0):np.searchsorted(t, y)] = True
    out["edge_step"] = float(np.median(np.diff(t)[near]))
    out["start"], out["duty"] = max(e[0] for e in up) - 0.1 * rise, 100 * on / T
    rest, last = min(on, T - on), t >= t[-1] - T
    sigma, digit = _noise(t[last], v[last], T) or 0.0, _step(v) / 12 ** 0.5
    noise, quiet = np.hypot(sigma, max(digit, 0.0015 * swing)) / swing, max(float(np.hypot(sigma, digit)) / swing, 1e-5)
    out.update(_ringing(t, v / swing, edges, swing, rest, float(np.clip(4 * noise, 0.01, 0.04))))
    if "ring_percent" in out:
        out["ring_percent"] *= float(lost(out["ring_frequency"], bandwidth))
    return out, _spectra(t, v / swing, out, edges, noise, quiet, bandwidth)


def soft_start(corner: float, wr: float) -> tuple[float, float]:
    """(time (s) over which a ringing with the angular frequency wr starts where the corners take this time, factor for its size). It starts as
    softly as the edge bends, but within half of its own period, and is as large afterwards as with a sharp corner."""
    time = min(corner, np.pi / wr)
    return time, float(1 / np.sinc(wr * time / 2 / np.pi))


def corners(w, time: float, wr: float = 0.0) -> tuple:
    """(factor for the edges, factor for the ringing) with which round corners change the upper bound of a spectrum at the angular frequencies w. A
    corner that takes this time is a piece of a parabola, the sharp one averaged over it: sin(x) / x with x = w time / 2, at most 1 / x. At its own
    frequency wr the ringing stays as high as with a sharp corner, and above it is never higher."""
    if not time:
        return 1.0, 1.0
    edge = np.minimum(1, 2 / (w * time))
    if not wr:
        return edge, edge
    start, size = soft_start(time, wr)
    return edge, np.where(w <= wr, size * np.sinc(w * start / 2 / np.pi), np.minimum(1, 2 * size / (w * start)))


def _spectra(t, v, out: dict, edges: list[tuple], noise: float, quiet: float, bandwidth: float | None = None) -> dict:
    """The spectra of the measured edges, v in parts of the swing. 'w': angular frequencies; 'rise', 'fall': (power of the Fourier transform of the
    slope with the noise in it, that of the noise alone, number of edges), the mean over the last edges and over 4 % of the frequency; 'step' (s);
    'seen': where the points are close enough; 'known': below the bandwidth; 'clear': where both edges together stand 10 dB above the noise `quiet`.
    `noise` is at least what the steps of an 8-bit converter make. Only the places where the waveform moves faster than about 10 MHz count, whatever
    moves there."""
    step, T = out["edge_step"], out["period"]
    first = t[np.searchsorted(t, t[-1] - 5.5 * T)]          # from a point on: a value between two lacks high frequencies
    x = np.arange(first, t[-1], max(step, T / 65536))
    step, y = float(x[1] - x[0]), np.interp(x, t, v)
    wide = max(int(25e-9 / step), 4)
    mean = lambda z, n: np.convolve(np.pad(z, n, "edge"), np.ones(2 * n + 1) / (2 * n + 1), "valid")  # noqa: E731
    lively = mean((y - mean(y, wide)) ** 2, 8) > (1.6 * noise) ** 2
    lively = mean((mean(lively.astype(float), wide) > 1e-9).astype(float), wide)[1:-1]              # and what is close to it, with soft ends
    bends = np.diff(y, 2) * lively                          # a straight part has none, so it may end anywhere
    middle = np.array([(e[5][0] if e[5] else (e[0] + e[1]) / 2) for e in edges])
    gap = min(np.diff(middle).min(), T) if len(middle) > 1 else T / 2
    lo, hi = np.r_[middle[0] - gap / 2, (middle[1:] + middle[:-1]) / 2], np.r_[(middle[1:] + middle[:-1]) / 2, middle[-1] + gap / 2]
    parts: dict = {"rise": [], "fall": []}
    for e, a, b in zip(edges, lo, hi):
        i, j = np.searchsorted(x[1:-1], (a, b))
        whole = a >= x[0] and b <= x[-1]
        parts["rise" if e[3] > e[2] else "fall"].append((whole, i, j))
    size = 4 * 2 ** int(np.ceil(np.log2(max(8, *(j - i for found in parts.values() for _, i, j in found)))))
    w = 2 * np.pi * np.fft.rfftfreq(size, step)[1:]
    near, far = np.searchsorted(w, 0.98 * w), np.searchsorted(w, 1.02 * w)                      # noise has narrow peaks, a signal has none
    result: dict = {"w": w, "step": step, "quiet": quiet, "seen": w < 0.8 * np.pi / step, "known": w <= 2 * np.pi * (bandwidth or np.inf)}
    gain = lost(w / 2 / np.pi, bandwidth) ** 2
    for key, found in parts.items():
        found = [f for f in found if f[0]][-5:] or found[-1:]
        power = np.mean([abs(np.fft.rfft(bends[i:j], size)[1:]) ** 2 for _, i, j in found], 0) / (2 - 2 * np.cos(w * step))
        power = np.r_[0, np.cumsum(power)]
        floor = max(np.mean([(lively[i:j] ** 2).sum() for _, i, j in found]), 8) * noise ** 2 * (2 - 2 * np.cos(w * step))
        result[key] = gain * (power[far] - power[near]) / (far - near), gain * floor, len(found)
    result["clear"] = sum(result[key][0] - 10 * (quiet / noise) ** 2 * result[key][1] for key in parts) > 0
    return result


def _cover(out: dict, spectra: dict) -> dict:
    """What a trapezoid with the values of `out` would miss of the spectra of the measured edges.
    'rise_fast', 'fall_fast': the length (s) of the straight edge that covers the spectrum of an edge with a fast part, a step or a small ringing
    in it.
    'corner': the corner time (s) that the spectra allow, see _corner_time.
    'missing', 'missing_at' (dB, Hz): where no such edge does, by more than 2 dB above 20 MHz; a trapezoid is no picture of such a signal. No
    frequency counts at which the noise is closer than 13 dB."""
    w, seen, wr = spectra["w"], spectra["seen"], 2 * np.pi * out.get("ring_frequency", 0.0)
    ring, beside = _ring_bound(out, w), (w < 0.6 * wr) | (w > 1.6 * wr)         # next to the ringing its size decides, not the edge
    own, fast, above = {}, {}, 0.0
    for key in ("rise", "fall"):
        power, floor, edges = spectra[key]
        above = above + power - 20 * floor
        own[key] = np.maximum(np.sqrt(np.maximum(power - floor, 0)) - 2 * np.sqrt(floor / edges), 0)            # at least this much is not noise
        more = seen & beside & (power > 20 * floor) & (own[key] > 1.12 * (np.minimum(1, 2 / (w * out[key])) + ring))
        if more.any():
            fast[key] = max(spectra["step"], float((2 / (w * (own[key] - ring))[more]).min()))
            if fast[key] > 0.85 * out[key]:
                del fast[key]
    use = seen & (w > LOW) & (above > 0)
    for times in ({**out, **fast}, out):
        straight = [np.minimum(1, 2 / (w * times[key])) for key in own]
        lack = sum(x ** 2 for x in own.values()) / sum((x + ring) ** 2 for x in straight)
        if not use.any() or lack[use].max() < 10 ** 0.2:
            longest = max(min(times[key] for key in own), np.pi / wr if wr else 0.0)
            return {**{f"{key}_fast": x for key, x in fast.items()}, **_corner_time(spectra, straight, ring, wr, longest)}
    k = int(np.argmax(np.where(use, lack, 0)))
    return {"missing": float(10 * np.log10(lack[k])), "missing_at": float(w[k] / 2 / np.pi)}


def _ring_bound(out: dict, w):
    """The upper bound of the spectrum of the ringing in `out` at the angular frequencies w, as part of the swing like that of an edge; 0 without."""
    if "ring_percent" not in out:
        return 0.0
    wr, s = 2 * np.pi * out["ring_frequency"], 1 / out["ring_decay"]
    return out["ring_percent"] / 100 * w * wr / abs((s + 1j * w) ** 2 + wr * wr)


def _clear_to(spectra: dict) -> float:
    """The highest angular frequency at which the spectra of the edges stand clear of the noise, within the bandwidth; 0 without any above LOW."""
    w = spectra["w"][spectra["clear"] & spectra["seen"] & spectra["known"]]
    return float(w[-1]) if len(w) and w[-1] > LOW else 0.0


def _corner_time(spectra: dict, edges: list, ring, wr: float, longest: float) -> dict:
    """{'corner': s}: the longest corner time with which a trapezoid, the upper bounds of its edges and of its ringing, still covers the spectra of
    the measured edges up to the highest frequency that is clear; {} where it makes no difference. Above that frequency nobody knows more: up to
    1 GHz the corner takes no more away than there, as if the spectrum fell on like that of a sharp corner."""
    w = spectra["w"]
    on = (w > LOW) & (w <= _clear_to(spectra))
    if not on.any():
        return {}
    w, edges, ring = w[on], [x[on] for x in edges], ring[on] if wr else 0.0
    real = [np.sqrt(np.maximum(spectra[key][0][on], 0)) for key in ("rise", "fall")]                            # with the noise
    sums = np.hypot, np.add                                                     # both edges together: on average, and where they add up
    need = [np.minimum(f(*(x + ring for x in edges)), f(*real)) * (1 - 1e-9) for f in sums]
    best = 0.0
    for time in np.geomspace(0.1e-9, max(longest, 0.1e-9), 80):
        a, b = corners(w, time, wr)
        if any((f(*(x * a + ring * b for x in edges)) < x).any() for f, x in zip(sums, need)):
            break
        best = float(time)
    best *= min(1.0, w[-1] / (2e9 * np.pi))
    return {"corner": best} if best > 1e-9 / np.pi else {}


def hidden(t, v, bandwidth: float | None = None) -> dict | None:
    """The upper bound of the spectrum of a loaded waveform where its harmonics are hidden: by the noise of the oscilloscope, by the distance of the
    points, or above its bandwidth (Hz). The noise of a whole period hides them, but the edges take a small part of it, and what moves there stands
    out further. None for a waveform without regular edges. 'start' (Hz): where it is needed, see content; 'end' (Hz): up to where the edges stand
    10 dB above the noise, at most the bandwidth. There they count as measured. Above it the spectrum falls on like that of a sharp corner, by 40 dB
    per decade, or as that of the trapezoid with these corners and this ringing, if that is less, but not below what is still seen above the
    bandwidth. 'noisy': from an oscilloscope. Without its bandwidth nobody knows what it takes away: then the bound is at least that of the trapezoid
    with sharp corners. 'beyond': the edges stand clear up to the bandwidth and no ringing is seen well below it. One above it would not show, and the
    trapezoid says nothing there. 'freq' (Hz), 'rise', 'fall': the bounds for the Fourier transform of the slope (V or A); 'at': the middles of the
    last edges (s), 'period' (s)."""
    out, spectra = _look(np.asarray(t, float), np.asarray(v, float), bandwidth)
    last = _clear_to(spectra) if spectra else 0.0
    if not last:
        return None
    w, seen, wr, width = spectra["w"], spectra["seen"], 2 * np.pi * out.get("ring_frequency", 0.0), 2 * np.pi * (bandwidth or np.inf)
    beyond = last > 0.8 * width and not 0 < wr < 0.5 * width
    passed = seen & spectra["clear"] & ~spectra["known"]                        # through the oscilloscope above its bandwidth, with the loss of a
    more = passed * 10 ** (0.15 * (np.clip(w / width, 1, 2) ** 2 - 1))          # gaussian one: 3 dB at the bandwidth as in `lost`, 12 dB at twice it
    x = np.geomspace(LOW, 2 * np.pi * 20e9, 700)
    near = [slice(i, max(j, i + 1)) for i, j in zip(np.searchsorted(w, 0.97 * x), np.searchsorted(w, 1.03 * x))]
    highest = lambda y, above: np.array([y[k].max() if q < w[seen][-1] else above for q, k in zip(x, near)])  # noqa: E731
    fits, ring = _cover(out, spectra), _ring_bound(out, x)
    bends = corners(x, fits.get("corner", 0.0), wr)
    end, middle = (x > 0.8 * last) & (x <= last), out["start"] + out["rise"] / 2
    result = {"start": max(min(out["content"], bandwidth or np.inf), LOW / 2 / np.pi), "end": float(last / 2 / np.pi), "freq": x / 2 / np.pi,
              "at": (middle, middle + out["duty"] / 100 * out["period"]), "period": out["period"], "noisy": spectra["quiet"] > 1e-4, "beyond": beyond}
    for key in ("rise", "fall"):
        size, straight = np.sqrt(np.maximum(spectra[key][0], 0)), np.minimum(1, 2 / (x * fits.get(f"{key}_fast", out[key])))
        measured, still = highest(size, np.inf), highest(size * more, 0.0)
        fall = (measured * x)[end].max(initial=0.0) / x
        if "missing" not in fits and not beyond:
            like = straight * bends[0] + ring * bends[1]
            fall = np.minimum(fall, like * max(1.0, (measured / like)[end].max(initial=0.0)))
        bound = np.where(x <= last, measured, np.where(x <= width, np.minimum(measured, fall), np.maximum(fall, still)))
        result[key] = (out["high"] - out["low"]) * (
            np.maximum(bound, straight + ring) if result["noisy"] and not bandwidth else bound)
    return result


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


def _step(v) -> float:
    """The distance of the values that the converter of an oscilloscope can give, 0 for a waveform that has none."""
    values = np.unique(v)
    return float(np.median(np.diff(values))) if 30 < len(values) < len(v) / 8 else 0.0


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
        for x, y, before, after, lines, bend in edges:
            if bend:                                    # a ramp: what rings begins about where the two lines meet
                x = y = bend[0] - 0.1 * length
            on = (t > y) & (t < y + 0.6 * length)
            if (after > before) != up or on.sum() < 8:
                continue
            a = t[on]
            b = v[on] - np.where(a < (bend[0] if bend else a[0]), *(np.polyval(p, a) for p in lines)) / swing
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
            if decay < 0 and half > 0:                                          # no longer than what is seen of it: noise hardly decays
                found.append((100 * float(np.exp(at)), 1 / (2 * half), min(-1 / decay, 2 * len(big) * half)))
        if found:
            size, f, tau = (float(x) for x in np.median(np.array(found), 0))
            if size * f * tau > best:
                best, out = size * f * tau, {"ring_percent": size, "ring_frequency": f, "ring_decay": tau}
    return out
