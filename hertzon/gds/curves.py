"""Lines and arcs for the outlines of a layout.

A layout has polygons only. A bend comes as hundreds of corners a few nanometres apart, rounded to the grid of the file
(1 nm). As a body it would have a face for each of them, and the mesh an edge at each face. :func:`outlines` draws the same
outlines with as few straight lines and arcs as possible:

* A straight line replaces corners that lie on it up to the rounding of the file, an arc those within the tolerance. Both go
  from corner to corner of the drawing and as far as they can. A corner that is meant as one stays: no arc gets round it within
  the tolerance, and a polygon with long edges stays a polygon.
* Shapes that share a part of their outline, such as a slab and the strip on it, get the same lines and arcs there. Otherwise
  slivers of a nanometre would lie between them. For this the outlines are cut where they meet or part, and each piece
  between two such points is drawn once.

Lengths are in nanometres, on the grid of 1 nm that :mod:`.layout` gives its shapes.
"""
from __future__ import annotations

import math

import numpy as np
import shapely
from shapely.geometry import Polygon

from ..pcbimport.arcs import Arc, Loop, Shape, _fit

ROUNDING = 0.75              # nm: a corner lies this close to the line or circle it was drawn on
MAX_SAGITTA = 0.22           # of the chord: an arc turns by 95 degrees at most
LINE_WINS = 0.8              # a line is taken when it covers this part of the length that an arc covers
SMALL_CIRCLE = 12            # corners: fewer are a polygon, not a circle


def _line(P: np.ndarray, i: int, j: int) -> bool:
    """The corners between P[i] and P[j] lie on the line between them."""
    if j - i < 2:
        return True
    d = P[j] - P[i]
    c = math.hypot(*d)
    if c < 1:
        return False
    q = P[i:j + 1] - P[i]
    return bool(np.abs(q @ (-d[1], d[0])).max() <= ROUNDING * c and np.diff(q @ d).min() > 0)


def _arc(P: np.ndarray, i: int, j: int, tol: float) -> float | None:
    """The rise over its chord of the arc from P[i] to P[j] that stays within tol of the drawn line, None if none does.
    It is positive to the left of the chord."""
    if j - i < 2:
        return None
    d = P[j] - P[i]
    c = math.hypot(*d)
    if c < 1:
        return None
    q = P[i:j + 1] - P[i]
    x, y = q @ d / c, q @ (-d[1], d[0]) / c
    if np.diff(x).min() <= 0:
        return None
    u = x[1:-1] / c
    w = 4 * u * (1 - u)
    s = float(w @ y[1:-1] / (w @ w))                # a parabola, then the circle
    x = np.r_[x[1:-1], (x[1:] + x[:-1]) / 2] - c / 2        # the corners and the middle of every edge
    y = np.r_[y[1:-1], (y[1:] + y[:-1]) / 2]
    n = j - i - 1

    def off(s: float) -> np.ndarray:
        """Distance of the points from the circle, positive outside."""
        a = abs(s)
        r = (c * c / 4 + a * a) / (2 * a)
        return np.hypot(x, math.copysign(1, s) * y - (a - r)) - r
    for _ in range(4):
        if not 1e-3 < abs(s) <= MAX_SAGITTA * c:
            return None
        e, h = off(s)[:n], 1e-4 * abs(s)
        g = (off(s + math.copysign(h, s))[:n] - e) / h
        s -= math.copysign(float(g @ e / (g @ g)), s)
    if not 1e-3 < abs(s) <= MAX_SAGITTA * c:
        return None
    return s if np.abs(off(s)).max() <= tol else None


def _furthest(ok, i: int, last: int) -> int:
    """The largest j up to last for which ok(j) holds, looking on from i + 1 (which always does)."""
    lo, step = i + 1, 1
    while lo < last:
        j = min(lo + step, last)
        if not ok(j):
            break
        lo, step = j, 2 * step
    else:
        return lo
    hi = j
    while hi - lo > 1:
        m = (lo + hi) // 2
        lo, hi = (m, hi) if ok(m) else (lo, m)
    return lo


def _pieces(P: np.ndarray, tol: float) -> list[tuple[int, int, float]]:
    """(first corner, last corner, rise over the chord or 0) of the lines and arcs along the open chain P."""
    n = len(P) - 1
    at = np.r_[0, np.cumsum(np.hypot(*np.diff(P, axis=0).T))]
    out, i = [], 0
    while i < n:
        a = _furthest(lambda j: _line(P, i, j), i, n)
        b = _furthest(lambda j: _line(P, i, j) or _arc(P, i, j, tol) is not None, i, n)
        if b == a or at[a] - at[i] >= LINE_WINS * (at[b] - at[i]):
            out.append((i, a, 0.0))
        else:
            out.append((i, b, _arc(P, i, b, tol) or 0.0))
        i = out[-1][1]
    # a short rest at the end of a curve is shared with the piece before it
    for k in range(len(out) - 1, 0, -1):
        (i, m, s), (_, j, t) = out[k - 1], out[k]
        if s and at[j] - at[m] < 0.3 * (at[m] - at[i]):
            h = int(np.searchsorted(at, (at[i] + at[j]) / 2))
            if i < h < j:
                s, t = (0.0 if _line(P, a, b) else _arc(P, a, b, tol) for a, b in ((i, h), (h, j)))
                if s is not None and t is not None:
                    out[k - 1:k + 1] = [(i, h, s), (h, j, t)]
    return out


def _arc_of(a: np.ndarray, b: np.ndarray, s: float) -> Arc:
    """The arc from a to b that rises by s to the left of its chord."""
    d = b - a
    c = math.hypot(*d)
    r = (c * c / 4 + s * s) / (2 * abs(s))
    left = np.array([-d[1], d[0]]) / c
    m = (a + b) / 2 + left * math.copysign(1, s) * (abs(s) - r)
    a0, a1 = (math.atan2(p[1] - m[1], p[0] - m[0]) for p in (a, b))
    # a rise to the left runs clockwise
    sweep = -((a0 - a1) % (2 * math.pi)) if s > 0 else (a1 - a0) % (2 * math.pi)
    return Arc((float(m[0]), float(m[1])), r, a0, sweep)


def _circle(P: np.ndarray, tol: float) -> Loop | None:
    """The closed ring P as one circle."""
    if len(P) < SMALL_CIRCLE:
        return None
    c = _fit(P)
    if c is None or c[3] > tol:
        return None
    mid = (P + np.roll(P, -1, axis=0)) / 2
    if np.abs(np.hypot(*(mid - c[:2]).T) - c[2]).max() > tol:
        return None
    area = float(np.sum(P[:, 0] * np.roll(P[:, 1], -1) - np.roll(P[:, 0], -1) * P[:, 1]))
    a0 = math.atan2(P[0][1] - c[1], P[0][0] - c[0])
    arc = Arc((c[0], c[1]), c[2], a0, math.copysign(2 * math.pi, area))
    return Loop([arc.point(0)], [arc])


def _start(P: np.ndarray, tol: float) -> int:
    """Where the closed ring P is cut to draw it: at its sharpest corner, of several at the lowest one."""
    keep = np.asarray(shapely.LinearRing(P).simplify(tol, preserve_topology=True).coords)[:-1]
    e = np.roll(keep, -1, axis=0) - keep
    turn = np.abs((np.arctan2(e[:, 1], e[:, 0]) - np.roll(np.arctan2(e[:, 1], e[:, 0]), 1) + math.pi) % (2 * math.pi) - math.pi)
    best = keep[turn >= turn.max() - math.radians(5)]
    p = best[np.lexsort(best.T)[0]]
    return int(np.argmin(np.hypot(*(P - p).T)))


def _noded(rings: list[np.ndarray]) -> list[np.ndarray]:
    """The rings with a corner wherever a corner of another ring lies on one of their edges (up to the rounding)."""
    if len(rings) < 2:
        return rings
    P = np.concatenate(rings)
    Q = np.concatenate([np.roll(r, -1, axis=0) for r in rings])
    own = np.repeat(np.arange(len(rings)), [len(r) for r in rings])
    e, p = shapely.STRtree(shapely.points(P)).query(shapely.linestrings(np.stack([P, Q], axis=1)), predicate="dwithin", distance=1.0)
    d = Q - P
    L = np.hypot(*d.T)
    t = ((P[p] - P[e]) * d[e]).sum(1) / L[e] ** 2
    near = (own[e] != own[p]) & (t * L[e] > 1) & ((1 - t) * L[e] > 1)
    more: dict[int, list] = {}
    for k, v, u in zip(e[near], p[near], t[near]):
        more.setdefault(int(k), []).append((u, tuple(P[v])))
    if not more:
        return rings
    out, k = [], 0
    for r in rings:
        q = []
        for v in r:
            q.append(tuple(v))
            q += [w for _, w in sorted(set(more.get(k, [])))]
            k += 1
        out.append(np.array([v for v, w in zip(q, q[-1:] + q[:-1]) if v != w]))
    return out


def _joints(rings: list[np.ndarray]) -> set[tuple[float, float]]:
    """The corners where outlines meet or part: more or fewer than two different edges end there."""
    ends: dict[tuple, set] = {}
    for r in rings:
        q = [tuple(v) for v in r]
        for a, b in zip(q, q[1:] + q[:1]):
            ends.setdefault(a, set()).add(b)
            ends.setdefault(b, set()).add(a)
    return {v for v, w in ends.items() if len(w) != 2}


def _tidy(r: np.ndarray, fixed: set, shortest: float) -> np.ndarray:
    """The ring without the corners that follow another one closer than shortest, unless outlines meet there."""
    keep: list = []
    for v in map(tuple, r):
        if keep and math.dist(v, keep[-1]) < shortest and v not in fixed:
            continue
        keep.append(v)
    while len(keep) > 3 and math.dist(keep[0], keep[-1]) < shortest and keep[-1] not in fixed:
        keep.pop()
    return np.array(keep)


def outlines(shapes: list[Polygon], tol: float = 1.5, marks=()) -> list[Shape]:
    """The shapes with lines and arcs for outlines (their corners are whole numbers). The bodies of all layers go in
    one call, so that shared outlines stay shared. No line or arc runs on past a corner in MARKS."""
    rings, where = [], []
    for k, p in enumerate(shapes):
        for h, r in enumerate([p.exterior, *p.interiors]):
            rings.append(np.asarray(r.coords, float)[:-1, :2])
            where.append((k, h))
    rings = _noded(rings)
    marks = {(float(x), float(y)) for x, y in marks} - (joints := _joints(rings))
    joints |= marks
    drawn: dict[tuple, list] = {}

    def chain(P: np.ndarray) -> tuple[list, list]:
        """Points and arcs along an open chain, its last point left out; the same for both directions."""
        q = [tuple(v) for v in P]
        back = q[::-1] < q
        key = tuple(q[::-1] if back else q)
        if key not in drawn:
            A = np.array(key)
            drawn[key] = [(A[i], A[j], s) for i, j, s in _pieces(A, tol)]
        pts, arcs = [], []
        for a, b, s in (drawn[key][::-1] if back else drawn[key]):
            a, b, s = (b, a, -s) if back else (a, b, s)
            pts.append((float(a[0]), float(a[1])))
            arcs.append(_arc_of(a, b, s) if s else None)
        return pts, arcs

    out = [Shape(Loop([], []), []) for _ in shapes]
    for (k, h), r in zip(where, rings):
        r = _tidy(r, joints, 2 * tol)
        if len(r) < 3:
            continue
        cuts = [i for i, v in enumerate(map(tuple, r)) if v in joints]
        loop = None if cuts else _circle(r, tol)
        if loop is None:
            cuts = cuts or [_start(r, tol)]
            r = np.roll(r, -cuts[0], axis=0)
            cuts = [c - cuts[0] for c in cuts] + [len(r)]
            r = np.vstack([r, r[:1]])
            pts, arcs = [], []
            for a, b in zip(cuts, cuts[1:]):
                p, q = chain(r[a:b + 1])
                pts += p
                arcs += q
            # a mark on a straight piece of the outline is no corner
            keep = [q not in marks or arcs[i - 1] or arcs[i] or not _line(np.array([pts[i - 1], q, pts[(i + 1) % len(pts)]]), 0, 2)
                    for i, q in enumerate(pts)]
            loop = Loop([q for q, k in zip(pts, keep) if k], [a for a, k in zip(arcs, keep) if k])
        if h == 0:
            out[k].outer = loop
        elif len(loop.points) + loop.n_arcs > 2 or loop.n_arcs == len(loop.points) == 1:
            out[k].holes.append(loop)
    return out
