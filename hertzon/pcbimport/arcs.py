"""True arcs for the copper of the PCB import.

The readers make every arc and circle of straight segments whose corners lie exactly on the circle, and shapes are
merged, clipped and repaired as polygons. Afterwards :func:`curves` finds the runs of corners that lie on one circle
and makes them arcs again:

* a run needs at least MIN_CORNERS corners within TOL of one circle, turning the same way in small steps of about one
  size (MAX_TURN, MAX_RATIO), so the corners of a drawn octagon stay corners. Four are not enough: the corners at both
  ends of a straight side with the same chamfers always lie on a circle;
* where a merge or the import area cut a segment, the cut lies on the chord, a little inside the circle. That corner
  moves along the edge that cut it (or to the crossing of the two circles) onto the circle;
* everything else stays straight.

The result is checked like the segments were (no crossing, no touching rings, no contact with a neighbour);
what fails stays in segments.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry import Polygon

TOL = 5e-9                    # m: corners of an arc are this close to its circle (files have a grid of about 1 nm)
MIN_SAGITTA = 4 * TOL         # m: flatter runs cannot be told from a line
MAX_TURN = math.radians(10)   # largest step of an arc (48 segments per circle: 7.5 degrees)
MIN_EDGE = 0.1e-6             # m: shorter edges are dropped (the kernel cannot make them)
MIN_CORNERS = 5
MAX_RATIO = 3.0               # longest to median step of an arc
MIN_SEGMENTS = 48             # segments per circle of the readers when arcs are looked for
CHECK_STEP = math.radians(3)  # arcs are sampled in these steps for the checks


@dataclass
class Arc:
    center: tuple[float, float]
    radius: float
    start: float              # angle of the first point
    sweep: float              # signed, counter-clockwise positive

    def point(self, t: float) -> tuple[float, float]:
        a = self.start + self.sweep * t
        return self.center[0] + self.radius * math.cos(a), self.center[1] + self.radius * math.sin(a)


@dataclass
class Loop:
    """Closed loop: corners, and for each corner the arc to the next one (None: straight)."""
    points: list[tuple[float, float]]
    arcs: list[Arc | None]

    @property
    def n_arcs(self) -> int:
        return sum(a is not None for a in self.arcs)

    def sampled(self) -> list[tuple[float, float]]:
        out = []
        for p, a in zip(self.points, self.arcs):
            out.append(p)
            if a is not None:
                n = max(2, math.ceil(abs(a.sweep) / CHECK_STEP))
                out += [a.point(k / n) for k in range(1, n)]
        return out

    def path(self) -> tuple[list[tuple[float, float]], str]:
        """Points and segment types of a closed CreatePolyline. All lines: the corners and no types. With arcs
        (three points each) the last point is the first one again."""
        if not self.n_arcs:
            return self.points, ""
        pts, kinds = [self.points[0]], []
        n = len(self.points)
        for i, a in enumerate(self.arcs):
            if a is None:
                kinds.append("Line")
            else:
                k = max(1, math.ceil(abs(a.sweep) / math.pi - 1e-9))      # pieces of at most half a turn
                for j in range(k):
                    pts.append(a.point((j + 0.5) / k))
                    if j < k - 1:
                        pts.append(a.point((j + 1) / k))
                    kinds.append("Arc")
            pts.append(self.points[(i + 1) % n])
        return pts, ",".join(kinds)


@dataclass
class Shape:
    """Outline and holes of a copper shape."""
    outer: Loop
    holes: list[Loop] = field(default_factory=list)

    @property
    def n_arcs(self) -> int:
        return self.outer.n_arcs + sum(h.n_arcs for h in self.holes)

    def polygon(self) -> Polygon:
        return Polygon(self.outer.sampled(), [h.sampled() for h in self.holes])


def _fit(q: np.ndarray) -> tuple[float, float, float, float] | None:
    """Least squares circle through the points: x, y, radius, largest distance of a point from it."""
    m = q.mean(0)
    d = q - m
    s = np.abs(d).max()
    if s <= 0:
        return None
    d = d / s
    A = np.c_[d, np.ones(len(d))]
    b = (d ** 2).sum(1)
    sol, _, rank, _ = np.linalg.lstsq(A, b, rcond=None)
    if rank < 3:
        return None
    c = sol[:2] / 2
    r2 = sol[2] + c @ c
    if r2 <= 0:
        return None
    r = math.sqrt(r2)
    err = np.abs(np.hypot(*(d - c).T) - r).max()
    return c[0] * s + m[0], c[1] * s + m[1], r * s, err * s


def _sagitta(r: float, step: float) -> float:
    return r * (1 - math.cos(step / 2))


def _runs(P: np.ndarray) -> list[tuple[int, int, tuple]]:
    """(first corner, last corner, circle) of the arcs in the open chain P, in order."""
    n = len(P)
    e = np.diff(P, axis=0)
    ang = np.arctan2(e[:, 1], e[:, 0])
    turn = np.zeros(n)                              # turn[i]: at corner i, between edge i - 1 and edge i
    turn[1:-1] = (np.diff(ang) + math.pi) % (2 * math.pi) - math.pi
    small = (np.abs(turn) <= MAX_TURN) & (turn != 0)
    out, i = [], 0
    m = MIN_CORNERS - 1
    length = np.hypot(*e.T)
    while i + m < n:
        s = np.sign(turn[i + 1])
        if not (small[i + 1:i + m].all() and (np.sign(turn[i + 1:i + m]) == s).all()):
            i += 1
            continue
        end = i + m - 1                                 # corners i + 1 .. end - 1 turn the same way in small steps
        while end < n - 1 and small[end] and np.sign(turn[end]) == s:
            end += 1
        j, best = i + m, None
        while j <= end:
            c = _fit(P[i:j + 1])
            if c is None or c[3] > TOL or length[i:j].max() > MAX_RATIO * np.median(length[i:j]):
                break
            best, j = c, j + 1
        if best is not None:
            j -= 1
            steps = np.abs(turn[i + 1:j])
            if _sagitta(best[2], float(steps.max())) >= MIN_SAGITTA:
                out.append((i, j, best))
                i = j
                continue
        i += 1
    return out


def _nearest(points, w) -> np.ndarray | None:
    points = [np.asarray(p) for p in points]
    return min(points, key=lambda p: np.hypot(*(p - w))) if points else None


def _circle_line(c, r, a, b) -> list:
    d = b - a
    L = np.hypot(*d)
    if L <= 0:
        return []
    d = d / L
    t = (c - a) @ d
    foot = a + t * d
    h2 = r * r - ((foot - c) ** 2).sum()
    if h2 < 0:
        return []
    h = math.sqrt(h2)
    return [foot - h * d, foot + h * d]


def _circle_circle(c0, r0, c1, r1) -> list:
    d = c1 - c0
    L = np.hypot(*d)
    if L <= 0 or L > r0 + r1 or L < abs(r0 - r1):
        return []
    a = (r0 * r0 - r1 * r1 + L * L) / (2 * L)
    h = math.sqrt(max(0.0, r0 * r0 - a * a))
    m, k = c0 + a * d / L, np.array([-d[1], d[0]]) / L
    return [m + h * k, m - h * k]


def _on_chord(w, v, circle, step) -> bool:
    """w lies on the chord of the circle that would follow corner v (a segment cut by a merge)."""
    x, y, r, _ = circle
    off = r - math.hypot(w[0] - x, w[1] - y)
    return -TOL <= off <= _sagitta(r, step) + TOL and math.hypot(*(w - v)) <= 2 * r * math.sin(step / 2) + TOL


def fit_loop(coords, near=None) -> Loop:
    """The closed loop through the corners (first point not repeated) with its arcs. near: optional function of
    points (n, 2) and a distance that says which of them are close to something the arcs must not leave (the board edge,
    which has segments): an arc along it stays straight."""
    P = np.asarray(coords, float)[:, :2]
    n = len(P)
    straight = Loop([tuple(p) for p in P], [None] * n)
    if n < 6:
        return straight

    def ok_near(q, circle, step) -> bool:
        if near is None:
            return True
        mid = (q[1:] + q[:-1]) / 2
        return float(np.mean(near(mid, 2 * _sagitta(circle[2], step) + 2e-6))) <= 0.5

    def step_of(q, circle) -> float:
        L = np.hypot(*np.diff(q, axis=0).T).max()
        return 2 * math.asin(min(1.0, L / (2 * circle[2])))

    area = 0.5 * float(np.sum(P[:, 0] * np.roll(P[:, 1], -1) - np.roll(P[:, 0], -1) * P[:, 1]))
    c = _fit(P)
    if c is not None and c[3] <= TOL:
        q = np.vstack([P, P[:1]])
        st = step_of(q, c)
        if st <= MAX_TURN and _sagitta(c[2], st) >= MIN_SAGITTA and ok_near(q, c, st):
            a0 = math.atan2(P[0][1] - c[1], P[0][0] - c[0])
            arc = Arc((c[0], c[1]), c[2], a0, math.copysign(2 * math.pi, area))
            return Loop([tuple(P[0])], [arc])
        return straight
    # start behind the longest edge, then once more where an arc ends: no arc is cut by the start
    k = int(np.argmax(np.hypot(*(np.roll(P, -1, axis=0) - P).T))) + 1
    Q = np.roll(P, -k, axis=0)
    runs = _runs(np.vstack([Q, Q[:1]]))
    if not runs:
        return straight
    Q = np.roll(Q, -(runs[0][1] % n), axis=0)
    runs = _runs(np.vstack([Q, Q[:1]]))
    kept = []
    for a, b, circ in runs:
        q = Q[np.arange(a, b + 1) % n]
        st = step_of(q, circ)
        if ok_near(q, circ, st):
            kept.append([a, b, circ, st])
    if not kept:
        return straight
    # cut segments at the ends of the arcs: the cut corner moves onto the circle
    owner = {}                                      # corner -> arcs that reach it over a cut segment
    taken = {v % n for a, b, *_ in kept for v in range(a, b + 1)}
    for m, (a, b, circ, st) in enumerate(kept):
        for v, w in ((a, a - 1), (b, b + 1)):
            if w % n not in taken and _on_chord(Q[w % n], Q[v % n], circ, st):
                owner.setdefault(w % n, []).append((m, 1 if w > v else -1))
    R = Q.copy()
    for w, who in owner.items():
        circs = [kept[m][2] for m, _ in who]
        lim = 4 * max(_sagitta(kept[m][2][2], kept[m][3]) for m, _ in who) + TOL
        if len(who) == 1:
            other = Q[(w + who[0][1]) % n]
            x = _nearest(_circle_line(np.array(circs[0][:2]), circs[0][2], Q[w], other), Q[w])
        else:
            x = _nearest(_circle_circle(np.array(circs[0][:2]), circs[0][2], np.array(circs[1][:2]), circs[1][2]), Q[w])
        if x is None or np.hypot(*(x - Q[w])) > lim:
            continue
        R[w] = x
        for m, side in who:
            kept[m][1 if side > 0 else 0] += side
    # two arcs that run into each other with opposite turns: their last segments are in one line, so the corner between
    # them, where the circles touch, is gone
    first, last = {}, {}                            # arc -> its start or end point there
    for m, (a, b, circ, st) in enumerate(kept):
        k = (m + 1) % len(kept)
        a1, _, circ1, st1 = kept[k]
        if (b + 1) % n != a1 % n or b % n in owner or a1 % n in owner:
            continue
        c0, c1 = np.array(circ[:2]), np.array(circ1[:2])
        L = np.hypot(*(c1 - c0))
        if L <= 0 or abs(L - circ[2] - circ1[2]) > 4 * TOL:
            continue
        t = c0 + (c1 - c0) * circ[2] / L
        gap = shapely.LineString([Q[b % n], Q[a1 % n]]).distance(shapely.Point(t))
        if gap <= _sagitta(circ[2], st) + _sagitta(circ1[2], st1):
            last[m] = first[k] = t
    pts, arcs = [], []
    inside = np.zeros(n, bool)
    at = {}
    for m, (a, b, circ, _) in enumerate(kept):
        for v in range(a + 1, b + (m in last)):
            inside[v % n] = True
        p, q = first.get(m, R[a % n]), last.get(m, R[b % n])
        turn = float(np.sign(np.cross(np.append(Q[(a + 2) % n] - Q[(a + 1) % n], 0),
                                      np.append(Q[(a + 3) % n] - Q[(a + 2) % n], 0))[2]))
        a0, a1 = (math.atan2(v[1] - circ[1], v[0] - circ[0]) for v in (p, q))
        sweep = (a1 - a0) % (2 * math.pi) if turn > 0 else -((a0 - a1) % (2 * math.pi))
        at[a % n] = tuple(p), Arc((circ[0], circ[1]), circ[2], a0, sweep)
    for v in range(n):
        if not inside[v]:
            p, arc = at.get(v, (tuple(R[v]), None))
            pts.append(p)
            arcs.append(arc)
    # a moved corner can land on its neighbour
    keep = [i for i in range(len(pts)) if arcs[i] is not None or math.dist(pts[i], pts[(i + 1) % len(pts)]) >= MIN_EDGE]
    return Loop([pts[i] for i in keep], [arcs[i] for i in keep])


def straight_shape(p: Polygon, ring) -> Shape:
    """The shape in segments. ring: function that gives the corners of a ring to build ([] = none)."""
    def loop(r) -> Loop:
        q = [tuple(v) for v in ring(r.coords)]
        return Loop(q, [None] * len(q))
    return Shape(loop(p.exterior), [h for h in map(loop, p.interiors) if h.points])


def curves(polys: list[Polygon], ring, pinches, touch: float, edge=None) -> tuple[list[Shape], int]:
    """The shapes with true arcs, and the number of shapes that stay in segments because their arcs failed a check.

    ring: corners of a ring to build (see straight_shape); pinches: places where a polygon touches itself; touch:
    shapes closer than this touch for the kernel; edge: outline of the board, which is made of segments."""
    near = None
    if edge is not None:
        def near(q, dist):
            return shapely.dwithin(edge, shapely.points(q), dist)
    out, failed = [], set()
    for k, p in enumerate(polys):
        # a merge leaves points on the straight segments and doubled corners
        flat = straight_shape(p.simplify(TOL / 5, preserve_topology=True), ring)
        if not flat.outer.points:
            out.append(flat)
            continue
        loops = [flat.outer, *flat.holes]
        round_ = [fit_loop(v.points, near) for v in loops]
        s = Shape(round_[0], round_[1:])
        for _ in range(3):
            if not s.n_arcs:
                break
            g = s.polygon()
            where = [] if not g.is_valid else pinches(g)
            if g.is_valid and not where:
                break
            # rings at the places that touch go back to segments, the others keep their arcs
            bad = [j for j, v in enumerate(round_) if v.n_arcs and (not where or shapely.dwithin(
                shapely.linearrings(v.sampled()), shapely.points(where), 2 * touch).any())]
            failed.add(k)
            for j in bad or range(len(loops)):
                round_[j] = loops[j]
            s = Shape(round_[0], round_[1:])
        else:
            s = flat
        out.append(s)
    # an arc bulges out of its segments: not into a neighbour
    P = [s.polygon() if s.outer.points else Polygon() for s in out]
    if len(P) > 1:
        a, b = shapely.STRtree(P).query(P, predicate="dwithin", distance=touch)
        for i, j in zip(a, b):
            if i < j and (out[i].n_arcs or out[j].n_arcs) and polys[i].distance(polys[j]) > touch:
                for m in (i, j):
                    out[m] = straight_shape(polys[m], ring)
                    failed.add(int(m))
    return out, len(failed)
