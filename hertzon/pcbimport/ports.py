"""Lumped ports on the pads of a KiCad board or an ODB++ job, from the pad down to the reference plane or across the gap between two
pads of a part (docs/PCB_IMPORT.md).

:func:`place` finds for every chosen pad the edge the port sits on and the copper layer below it that has the
reference net there, or says why no port can be made. It only looks at what the import loads (nets, area), so the
dialog shows the same result before the import as the report does after it. :func:`make` adds the sheets and the
Lumped Ports to the design.

The edge is the inner one, towards the middle of the part, as for the pad ports of the circuit board view. Where the
middle does not tell the edge (a single pad, a signal pad between ground pads), it is the edge opposite to the one
the track leaves the pad at, so that the port sits at the end of the line.

A port between two pads is a flat sheet in the gap, as wide as the narrower of the two edges that face each other. Between
through-hole pads it lies on the outer layer with the wider place for it, else on an inner one.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from functools import cached_property, partial

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.geometry.base import BaseGeometry

from ..model.footprints import inner_side

GROUP = "PCB Ports"
REFERENCE = "GND"
IMPEDANCE = "50ohm"
TOL = 1e-8                       # m: shorter overlaps of a port edge and copper do not count
SIDES = ((1, 0), (0, 1), (-1, 0), (0, -1))
JOINED = "joins the two pads"
ROWS = 96                        # places at which _beside looks across the gaps between copper


@dataclass
class Pad:
    part: str                    # reference of the part (J1)
    number: str
    net: str
    layer: int                   # copper layer, 1 = top
    shape: BaseGeometry          # file coordinates (m), as in the copper of the layer
    angle: float = 0.0           # of the pad's own axes (degrees, counter-clockwise)
    footprint: str = ""          # its footprint (two parts can have the same reference)
    stack: dict[int, BaseGeometry] = field(default_factory=dict)      # of a through-hole pad: its shape on every copper layer
    tracks: list[LineString] = field(default_factory=list)    # centre lines of its net on its layer that reach it
    id: str = ""                 # J1.1, with #1, #2 ... where a part has several pads of this number
    value: str = ""              # of the part, as written on the board (10uF/50V)

    @property
    def drilled(self) -> bool:
        return bool(self.stack)

    @property
    def layers(self) -> list[int]:
        """The copper layers it is on, the outer ones first."""
        k = sorted(self.stack) or [self.layer]
        return k if len(k) < 3 else [k[0], k[-1], *k[1:-1]]

    def on(self, k: int) -> Pad:
        return self if k == self.layer else replace(self, layer=k, shape=self.stack[k])

    def local(self, g: BaseGeometry) -> BaseGeometry:
        """g with the middle of the pad as origin and the axes of the pad as axes."""
        c = self.centre
        return affinity.rotate(affinity.translate(g, -c[0], -c[1]), -self.angle, origin=(0, 0))

    def file(self, g: BaseGeometry) -> BaseGeometry:
        c = self.centre
        return affinity.translate(affinity.rotate(g, self.angle, origin=(0, 0)), c[0], c[1])

    @cached_property
    def outline(self) -> BaseGeometry:
        """The pad around the origin, along its own axes."""
        return self.local(self.shape)

    @cached_property
    def centre(self) -> tuple[float, float]:
        """Middle of the pad's extent along its own axes."""
        o = (0.0, 0.0)
        x0, y0, x1, y1 = affinity.rotate(self.shape, -self.angle, origin=o).bounds
        p = affinity.rotate(Point((x0 + x1) / 2, (y0 + y1) / 2), self.angle, origin=o)
        return p.x, p.y


def name_pads(pads: list[Pad]) -> list[Pad]:
    """Give every pad its id; pads that share part and number are counted from the top left."""
    many = Counter(f"{p.part}.{p.number}" for p in pads)            # as text: A.1 with pad 2 and A with pad 1.2
    seen: Counter = Counter()
    for p in sorted(pads, key=lambda p: (p.layer, -round(p.centre[1], 7), round(p.centre[0], 7))):
        p.id = name = f"{p.part}.{p.number}"
        while many[name] > 1 and (p.id == name or p.id in many):
            seen[name] += 1
            p.id = f"{name}#{seen[name]}"
    return pads


def in_order(pads: list[Pad]) -> list[Pad]:
    """Pads by name, U2.10 after U2.9."""
    return sorted(pads, key=lambda p: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", p.id)])


@dataclass
class Placed:
    """The port of one pad: where it sits, or why there is none (reason)."""
    pad: Pad
    reason: str = ""
    edge: str = ""                                        # "left", "upper" ..., as seen from the top
    why: str = ""                                         # what decided the edge
    line: tuple[tuple[float, float], tuple[float, float]] | None = None     # top edge of the sheet, file coordinates
    plane: int = 0                                        # copper layer of the reference
    note: str = ""
    to: Pad | None = None                                 # port between two pads: the other pad, then line goes from it to
    sheet: tuple[tuple[float, float], ...] = ()           # pad across the gap and sheet has the corners of the port
    cut: bool = False                                     # the sheet reaches over copper of the pads (round pads)
    trim: bool = False                                    # the import cuts the copper back to the sheet
    clear: tuple[tuple[float, float], ...] = ()           # corners of the place where the import leaves out copper of other nets

    @property
    def width(self) -> float:
        return math.dist(*(self.sheet[:2] if self.sheet else self.line)) if self.line else 0.0

    @property
    def name(self) -> str:
        return f"{self.pad.id} to {self.to.id}" if self.to else self.pad.id


# ------------------------------------------------------------------------------------------------
# the edge
# ------------------------------------------------------------------------------------------------
def _nearest_side(x: float, y: float, hx: float, hy: float) -> tuple[int, int]:
    if abs(x) / hx >= abs(y) / hy:
        return (1 if x > 0 else -1), 0
    return 0, (1 if y > 0 else -1)


def _exits(pad: Pad, copper) -> tuple[set[tuple[int, int]], str]:
    """The sides a line leaves the pad at: where its tracks cross the edge, without tracks where other copper goes on
    (copper(line): the length of a line that lies on copper of the layer)."""
    x0, y0, x1, y1 = pad.outline.bounds
    frame, out = box(x0, y0, x1, y1), set()
    for t in pad.tracks:
        rest = pad.local(t).difference(frame)
        for g in getattr(rest, "geoms", [rest]):
            if g.length < TOL:
                continue
            for x, y in (g.coords[0], g.coords[-1]):
                if frame.exterior.distance(Point(x, y)) < TOL:
                    out.add(_nearest_side(x, y, x1, y1))
    if out:
        return out, "track"
    d = 5e-6                     # just outside of the pad
    for s in SIDES:
        a = LineString([(x1 + d, y0), (x1 + d, y1)]) if s[0] else LineString([(x0, y1 + d), (x1, y1 + d)])
        a = pad.file(affinity.scale(a, *((s[0], 1) if s[0] else (1, s[1])), origin=(0, 0)))
        if copper(a) > 0.2 * a.length:
            out.add(s)
    return out, "copper"


class _Part:
    """The pads of one part, with their extents along the axes of any of them."""

    def __init__(self, pads: list[Pad]):
        self.pads, self._ends = pads, {}

    def ends(self, pad: Pad) -> np.ndarray:
        """x0, y0, x1, y1 of every pad, along the axes of the pad (pads turned alike share them)."""
        if pad.angle not in self._ends:
            t = math.radians(pad.angle)
            turn = np.array([[math.cos(t), -math.sin(t)], [math.sin(t), math.cos(t)]])
            self._ends[pad.angle] = shapely.bounds(shapely.transform([p.shape for p in self.pads], lambda c: c @ turn))
        return self._ends[pad.angle]


def _inner_side(pad: Pad, part: _Part) -> tuple[int, int] | None:
    """The side towards the middle of the part, None when the middle lies in the pad."""
    ends, me = part.ends(pad), next(k for k, p in enumerate(part.pads) if p is pad)
    x0, y0, x1, y1 = ends[me]
    mx, my = (ends[:, 0].min() + ends[:, 2].max()) / 2, (ends[:, 1].min() + ends[:, 3].max()) / 2
    return None if x0 <= mx <= x1 and y0 <= my <= y1 else inner_side(ends, me, (mx, my), TOL)


def _side(pad: Pad, part: _Part, reference: str, copper):
    """The side of the port, what decided it and a note; side None: the note says why there is none."""
    others = [o for o in part.pads if o is not pad]
    inner = _inner_side(pad, part)
    ground = sum(1 for o in others if o.net == reference)
    between_grounds = ground >= 2 and all(o.net in (reference, "") for o in others)
    out, what = _exits(pad, copper)
    if inner is None or between_grounds:
        free = [s for s in SIDES if s not in out and (-s[0], -s[1]) in out]
        if len(free) == 1:
            return free[0], f"opposite to its {what}", ""
        if inner is None:
            return None, "", ("no track leaves the pad, so nothing tells which of its edges is meant" if not out else
                              "its tracks do not leave it at one side only, so nothing tells which of its edges is meant")
    note = "a track leaves the pad at the edge of the port, so the port is not at the end of the line" \
        if inner in out and what == "track" else ""
    return inner, "towards the middle of the part", note


def _edge_name(s: tuple[int, int], angle: float) -> str:
    a = (math.degrees(math.atan2(s[1], s[0])) + angle) % 360
    for k, name in enumerate(("right", "upper", "left", "lower", "right")):
        if abs(a - 90 * k) < 0.5:
            return f"{name} edge"
    return f"edge facing {a:.4g}° (0° = right, counter-clockwise)"


def _edge_line(pad: Pad, s: tuple[int, int]) -> LineString | None:
    """The top edge of the port sheet: the straight part of the pad edge. Where less than half of the edge is straight
    (round and oval pads) a line half as wide as the pad, just far enough inside that it lies on copper; None when the
    pad is not wide enough half way to its middle."""
    turn = math.degrees(math.atan2(s[1], s[0]))
    g = affinity.rotate(pad.outline, -turn, origin=(0, 0))          # the side now faces +x
    _, y0, x1, y1 = g.bounds
    flat = (0.0, 0.0)
    for p in getattr(g, "geoms", [g]):
        c = np.asarray(p.exterior.coords)
        on, run = np.abs(c[:, 0] - x1) < 1e-10, []
        for k in range(2 * len(c) - 2):                                      # twice round: a run over the start
            k %= len(c) - 1
            run = [*run, c[k, 1], c[k + 1, 1]] if on[k] and on[k + 1] else []
            if run and max(run) - min(run) > flat[1] - flat[0]:
                flat = (min(run), max(run))
    x, w = x1, y1 - y0
    if flat[1] - flat[0] < 0.5 * w - TOL:
        step = x1 / 100
        for k in range(1, 50):
            cut = g.intersection(LineString([(x1 - k * step, y0 - w), (x1 - k * step, y1 + w)]))
            part = max(getattr(cut, "geoms", [cut]), key=lambda q: q.length)
            if part.length >= 0.6 * w:
                x, m = x1 - k * step, (part.bounds[1] + part.bounds[3]) / 2
                flat = (m - 0.25 * w, m + 0.25 * w)
                break
        else:
            return None
    return pad.file(affinity.rotate(LineString([(x, flat[0]), (x, flat[1])]), turn, origin=(0, 0)))


# ------------------------------------------------------------------------------------------------
# the plane below
# ------------------------------------------------------------------------------------------------
class _Board:
    """What the import loads, indexed for questions about one pad edge."""

    def __init__(self, pl):
        self.pl, self.files, self.n = pl, pl.copper_files(), len(pl.stackup.copper())
        self.names = [pl.stackup.layers[i].name for i in pl.stackup.copper()]
        self._nets: dict[int, tuple[shapely.STRtree, list[str]]] = {}
        self._copper: dict[int, shapely.STRtree] = {}
        self._pads: dict[int, shapely.STRtree] = {}
        self._holes: tuple | None = None

    def copper(self, k: int, line: LineString) -> float:
        """The length of the line that lies on copper of layer k."""
        if k not in self._copper:
            self._copper[k] = shapely.STRtree(self.pl.copper(self.files[k]))
        tree = self._copper[k]
        on = tree.geometries[tree.query(line, predicate="intersects")]
        return float(shapely.length(shapely.intersection(on, line)).sum())

    def near(self, k: int, g: BaseGeometry) -> list[tuple[str, BaseGeometry]]:
        """The imported copper shapes of layer k near g, with their nets."""
        if k not in self._nets:
            got = [(m, p) for m, g in self.pl.imported_nets(self.files[k]).items() for p in getattr(g, "geoms", [g])]
            shapely.prepare([p for _, p in got])
            self._nets[k] = shapely.STRtree([p for _, p in got]), [m for m, _ in got]
        tree, names = self._nets[k]
        return [(names[i], tree.geometries[i]) for i in tree.query(g)]

    def spares(self, k: int, g: BaseGeometry, own: tuple[BaseGeometry, ...]) -> tuple[dict[str, float], str]:
        """What layer k loses where the copper that does not touch own is left out in g: the area of each net, and the net that
        cannot spare it, because a track would be cut in two, a piece would be gone or a pad lies there ('' when all can)."""
        if k not in self._pads:
            self._pads[k] = shapely.STRtree([p.shape for p in self.pl.pads() if p.layer == k])
        lost: Counter = Counter()
        for m, p in self.near(k, g):
            if any(p.intersects(q) for q in own) or p.intersection(g).area < TOL ** 2:
                continue
            left = [q.area for q in getattr(p.difference(g), "geoms", [p.difference(g)])]
            if max(left, default=0.0) < 0.75 * p.area or sum(left) - max(left) > 1e-9 or any(
                    p.contains(self._pads[k].geometries[i].centroid) for i in self._pads[k].query(g, predicate="intersects")):
                return lost, m
            lost[m] += p.area - sum(left)
        return lost, ""

    def under(self, k: int, line: LineString) -> dict[str, float]:
        """The imported nets on layer k and the length of the line each of them covers."""
        out: Counter = Counter()
        for m, g in self.near(k, line):
            if g.covers(line):
                out[m] += line.length
            elif g.intersects(line):
                out[m] += g.intersection(line).length
        return out

    def plane(self, pad: Pad, line: LineString, reference: str) -> tuple[int, str]:
        """The nearest layer below the pad (above it for a pad on the bottom) with the reference under the whole edge."""
        for k in range(pad.layer + 1, self.n + 1) if pad.layer < self.n else range(pad.layer - 1, 0, -1):
            if k not in self.files:
                continue
            under = self.under(k, line)
            if under[reference] > line.length - TOL:
                return k, ""
            others = sorted(m for m, v in under.items() if m != reference and v > TOL)
            if others:
                return 0, f"copper of {', '.join(others)} on {self.names[k - 1]} lies between the pad and {reference}"
            if under[reference] > TOL:
                return 0, f"{reference} on {self.names[k - 1]} is only under a part of the pad edge"
        return 0, f"no copper of {reference} under the pad edge"

    def _plated(self) -> tuple:
        """The plated holes: a tree of their middles, (hole, radius, first layer, last layer) of each and the largest radius."""
        if self._holes is None:
            got = [(h, h.d / 2, *sorted(f.drill.span or (1, self.n))) for f in self.pl.drills() for h in f.drill.holes
                   if h.plated and self.pl.inside(h) and self.pl.hole_wanted(h)]
            at = shapely.points(np.array([(q[0].x, q[0].y) for q in got]).reshape(-1, 2))
            for i, (h, *_) in enumerate(got):
                if h.slot:
                    at[i] = LineString([(h.x, h.y), (h.x1, h.y1)])
            self._holes = shapely.STRtree(at), got, max((q[1] for q in got), default=0.0)
        return self._holes

    def hole_in(self, g: BaseGeometry, a: int, b: int) -> bool:
        """A plated hole goes through the port or touches it: g is its line between the layers a and b, or the sheet on
        layer a = b."""
        tree, holes, r_max = self._plated()
        a, b = min(a, b), max(a, b)
        return any(tree.geometries[i].distance(g) < holes[i][1] + TOL
                   and (min(b, holes[i][3]) > max(a, holes[i][2]) or holes[i][2] <= a == b <= holes[i][3])
                   for i in tree.query(g, predicate="dwithin", distance=r_max + TOL))

    def bored(self, k: int, g: BaseGeometry) -> BaseGeometry:
        """The plated holes of layer k in and near g, a little wider than they are."""
        tree, holes, r_max = self._plated()
        return shapely.union_all([tree.geometries[i].buffer(1.02 * holes[i][1] + 1e-6) for i in tree.query(g, predicate="dwithin", distance=r_max)
                                  if holes[i][2] <= k <= holes[i][3]])


# ------------------------------------------------------------------------------------------------
# the gap between two pads
# ------------------------------------------------------------------------------------------------
def _facing(a: Pad, b: Pad) -> tuple[int, int] | None:
    """The side of pad a that faces pad b, None when they lie diagonally or on each other."""
    x0, y0, x1, y1 = a.outline.bounds
    u0, v0, u1, v1 = a.local(b.shape).bounds
    beside, above = min(y1, v1) - max(y0, v0) > TOL, min(x1, u1) - max(x0, u0) > TOL
    if beside and not above:
        return (1 if u0 > x0 else -1), 0
    if above and not beside:
        return 0, (1 if v0 > y0 else -1)
    return None


def _across(r: Placed, board: _Board) -> None:
    """The sheet of a port between two pads, or the reason why there is none: straight from pad to pad, else where the copper
    joined to one of them comes close to that of the other, else straight over an area of another net, which is left out there."""
    _straight(r, board)
    if not r.reason or r.reason.endswith(JOINED):
        return
    if _beside(r, board):
        r.reason = ""
        return
    over = Placed(r.pad, to=r.to)
    _straight(over, board, over=True)
    if over.clear and not over.reason:
        r.reason, r.line, r.sheet, r.cut, r.trim, r.clear, r.note = "", over.line, over.sheet, over.cut, over.trim, over.clear, over.note


def _straight(r: Placed, board: _Board, over: bool = False) -> None:
    """The sheet of a port in the straight gap between two pads that face each other, or the reason why there is none. over: copper
    of other nets in the gap is left out there (Placed.clear), as the part bridges it."""
    a, b = r.pad, r.to
    turned = (b.angle - a.angle + 45) % 90 - 45
    side = _facing(a, b) if abs(turned) < 1e-3 else None
    if side is None:
        r.reason = "the pads do not face each other"
        return
    turn = math.radians(round((a.angle - b.angle) / 90) * 90)
    c, s = round(math.cos(turn)), round(math.sin(turn))
    edges = _edge_line(a, side), _edge_line(b, (-(c * side[0] - s * side[1]), -(s * side[0] + c * side[1])))
    if None in edges:
        r.reason = f"{(a if edges[0] is None else b).id} has no copper wide enough for a port at this side"
        return
    # along x from pad a to pad b
    ahead = math.degrees(math.atan2(side[1], side[0]))

    def local(g: BaseGeometry) -> BaseGeometry:
        return affinity.rotate(a.local(g), -ahead, origin=(0, 0))

    def file(g: BaseGeometry) -> BaseGeometry:
        return a.file(affinity.rotate(g, ahead, origin=(0, 0)))
    (xa, a0, _, a1), (xb, b0, _, b1) = (local(e).bounds for e in edges)
    y0, y1 = max(a0, b0), min(a1, b1)
    if y1 - y0 < 0.5 * min(a1 - a0, b1 - b0):
        r.reason = "the pads face each other over less than half of their width"
        return
    strip = box(xa, y0, xb, y1)
    # the copper of the layer in the gap: joined to pad a, joined to pad b, any other
    zone, found, joined, other, across = file(strip.buffer(1e-6)), [], ([], []), [], set()
    for m, g in board.near(a.layer, zone):
        at = [k for k, p in enumerate((a, b)) if g.intersects(p.shape)]     # the net alone does not tell
        if len(at) == 2:
            across.add(m)
            continue
        g = local(g.intersection(zone))
        (joined[at[0]] if at else other).append(g)
        found.append(((a, b)[at[0]].net or (a, b)[at[0]].id if at else m, g))
    if across:
        r.reason = f"copper of {' and '.join(sorted(across))} {JOINED}"
        return
    # the ends of the pads count as straight: where they are round the sheet follows them (Placed.cut)
    fa, fb = local(a.shape).bounds[2], local(b.shape).bounds[0]
    ends = [shapely.union_all([*q, box(*e)]) for q, e in zip(joined, ((xa - 1e-6, y0, fa, y1), (fb, y0, xb + 1e-6, y1)))]
    lane = _lane(strip, *ends, [] if over else other)
    if lane is None or lane[3] - lane[1] < 0.5 * (y1 - y0) - TOL:
        gap = box(fa, y0, fb, y1)
        nets = " and ".join(sorted({m for m, g in found if g.intersection(gap).area > TOL * (y1 - y0)}))
        r.reason = f"copper of {nets} in the gap between the pads leaves less than half of its width free" if nets else \
            "the pads have no straight gap between them"
        return
    x0, v0, x1, v1 = lane
    notes = []
    if x1 - x0 < fb - fa - TOL:
        notes.append(f"copper joined to the pads makes the gap shorter ({(x1 - x0) * 1e3:.4g} of {(fb - fa) * 1e3:.4g} mm)")
    if v1 - v0 < y1 - y0 - TOL:
        notes.append(f"copper beside the port makes it narrower ({(v1 - v0) * 1e3:.4g} of {(y1 - y0) * 1e3:.4g} mm)")
    r.note = " and ".join(notes)
    # round pads: from the straight front of the pad back to where the sheet is on its copper at full width
    sheet = box(xa if x0 < fa + TOL else x0, v0, xb if x1 > fb - TOL else x1, v1)
    metal = shapely.union_all([*joined[0], *joined[1]])
    into = sheet.intersection(metal).area
    r.cut = bool(into > TOL * (v1 - v0))
    if r.cut and (a.drilled or b.drilled):                           # their round copper ends at a straight sheet, for every solver
        r.cut, r.trim = False, True
        if into > 5e-9:
            r.note = " and ".join([*notes, f"{into * 1e6:.2g} mm² of the round copper at its ends are left out"])
    m = (v0 + v1) / 2
    line = LineString([(sheet.bounds[2], m), (sheet.bounds[0], m)])                      # from pad b to pad a
    rest = [sheet]
    if r.cut:
        line, rest = line.difference(metal), sheet.difference(metal)
        rest = [q for q in getattr(rest, "geoms", [rest]) if q.area > TOL * (v1 - v0)]
    if line.geom_type != "LineString" or len(rest) != 1:
        r.reason = "the pads have no straight gap between them"
        return
    if board.hole_in(file(rest[0]), a.layer, a.layer):
        r.reason = "a plated hole goes through the gap between the pads"
        return
    if over:
        keep = 0.1 * (y1 - y0)                                   # nothing shorts the sides of the port
        gone = file(box(x0, v0 - keep, x1, v1 + keep))
        lost, stuck = board.spares(a.layer, gone, (a.shape, b.shape))
        if stuck or not lost:
            r.reason = f"copper of {stuck} runs through between the pads"
            return
        r.clear = tuple(gone.exterior.coords)[:4]
        r.note = " and ".join([*[r.note] * bool(r.note), f"copper of {' and '.join(sorted(lost))} runs through between the pads and is left out under the "
                               f"part ({sum(lost.values()) * 1e6:.2g} mm²)"])
    r.line = tuple(file(line).coords)
    x0, v0, x1, v1 = sheet.bounds
    r.sheet = tuple(file(Polygon([(x0, v0), (x0, v1), (x1, v1), (x1, v0)])).exterior.coords)[:4]


def _beside(r: Placed, board: _Board) -> bool:
    """A port where the copper joined to pad a and that joined to pad b face each other over the clearance between them, at the
    pads or right beside them, such as a pour of ground around the other pad. Ends of the copper that are not straight are cut
    back to the sheet (Placed.trim). False when there is no such place."""
    a, b = r.pad, r.to
    pa, pb = a.outline, a.local(b.shape)
    u = np.array(shapely.union(pa, pb).bounds)
    ca, cb = np.array(pa.centroid.coords[0]), np.array(pb.centroid.coords[0])
    edge = min(min(g.bounds[2] - g.bounds[0], g.bounds[3] - g.bounds[1]) for g in (pa, pb))
    full = min(max(g.bounds[2] - g.bounds[0], g.bounds[3] - g.bounds[1]) for g in (pa, pb))
    u += np.array([-1, -1, 1, 1]) * max(0.3 * edge, 0.3e-3)
    zone, own, other = a.file(box(*u)), ([pa], [pb]), []
    for _, g in board.near(a.layer, zone):
        at = [k for k, p in enumerate((a, b)) if g.intersects(p.shape)]
        if len(at) == 2:
            return False
        g = a.local(g.intersection(zone))
        (own[at[0]] if at else other).append(g)
    own, other = [shapely.union_all(q) for q in own], shapely.union_all(other)
    bored = a.local(board.bored(a.layer, zone))
    found = []
    for turn in _directions([*own, pa, pb]):                        # rows across the gap along these directions
        there, back = (partial(affinity.rotate, angle=t, origin=(0, 0)) for t in (-turn, turn))
        middle = np.array(there(Point(*(ca + cb) / 2)).coords[0])
        found += [(score, sheet, k, there, back) for score, sheet, k in _gaps(
            [there(q) for q in own], there(other), there(bored), there(box(*u)).bounds, full, middle, float(np.hypot(*(cb - ca))))]
    metal = shapely.union_all([*own, other])
    for _, (x0, y0, x1, y1), k, there, back in sorted(found, key=lambda q: -q[0])[:200]:
        # the ends between the rows: as far as the free place goes
        free = shapely.get_parts(box(x0 - 2e-5, y0, x1 + 2e-5, y1).difference(there(metal)))
        x0, _, x1, _ = max(free, key=shapely.area).bounds if len(free) else (x0, y0, x1, y1)
        g = back(box(x0, y0, x1, y1))
        sides = [back(LineString([(x, y0), (x, y1)])) for x in (x0, x1)][::-1 if k else 1]
        if g.intersection(other).area < TOL * full and not board.hole_in(a.file(g), a.layer, a.layer) and all(
                _reaches(q.difference(g), s, p) for q, s, p in zip(own, sides, (pa, pb))):
            break
    else:
        return False
    (p0, p1), (q0, q1) = (np.array(s.coords) for s in sides)       # the ends at pad a and at pad b, both the same way round
    r.sheet = tuple(a.file(Polygon([p0, p1, q1, q0])).exterior.coords)[:4]
    r.line = tuple(a.file(LineString([(q0 + q1) / 2, (p0 + p1) / 2])).coords)
    cut = g.intersection(shapely.union_all(own)).area
    r.trim = bool(cut > TOL * r.width)
    long = math.dist(*r.line)
    r.note = f"copper of the pads' nets comes closer to each other beside the straight way between them, so the port is there " \
             f"({long * 1e3:.3g} mm long, {r.width * 1e3:.3g} mm wide)" + (
                 f", and {cut * 1e6:.2g} mm² of copper that reach into it are left out" if cut > 5e-9 else "")
    return True


def _directions(shapes: list[BaseGeometry]) -> list[float]:
    """Along the axes of the pad and across the longest other straight edges of the copper (degrees)."""
    long: Counter = Counter()
    for g in shapes:
        for p in getattr(g, "geoms", [g]):
            for ring in (p.exterior, *p.interiors) if p.geom_type == "Polygon" else ():
                d = np.diff(np.asarray(ring.coords)[:, :2], axis=0)
                n = np.hypot(*d.T)
                for t, w in zip(np.degrees(np.arctan2(d[:, 1], d[:, 0]))[n > 1e-4] % 90, n[n > 1e-4]):
                    long[round(float(t), 2) % 90] += w
    others = [t for t, _ in long.most_common(6) if min(t, 90 - t) > 1]
    return [t + q for t in (0.0, *others[:2]) for q in (0.0, 90.0)]


def _gaps(own: list[BaseGeometry], other: BaseGeometry, bored: BaseGeometry, area, full: float, middle: np.ndarray, apart: float) -> list:
    """Free places between the copper own[0] and own[1] as (how good, (x0, y0, x1, y1), k), found with rows along x; k = 0 when own[0]
    is at the left end."""
    x0, y0, x1, y1 = area
    metal, solid = shapely.union_all([*own, other]), shapely.union_all(own).difference(bored)
    ys = np.linspace(y0, y1, ROWS)
    rows = shapely.linestrings([[(x0, y), (x1, y)] for y in ys])
    free, at = shapely.get_parts(shapely.difference(rows, metal), return_index=True)
    ends = shapely.bounds(free)[:, ::2]
    with np.errstate(invalid="ignore"):                             # GEOS sets the flag for corners that lie on each other
        left, right = (np.stack([shapely.distance(q, shapely.points(e, ys[at])) < TOL for q in own], 1) for e in ends.T)
    # how far the copper goes on behind both ends of a free piece, up to a hole or its other side
    metals, row = shapely.get_parts(shapely.intersection(rows, solid), return_index=True)
    runs, back = shapely.bounds(metals)[:, ::2], ends.copy()
    for i, (p, q) in enumerate(ends):
        for m0, m1 in runs[row == at[i]]:
            if abs(m1 - p) < TOL:
                back[i, 0] = m0
            if abs(m0 - q) < TOL:
                back[i, 1] = m1
    out = []
    for k in (0, 1):                                                # from the copper of a to that of b, and back
        on = np.flatnonzero(left[:, k] & right[:, 1 - k] & (ends[:, 1] - ends[:, 0] > 5e-5))
        for run in _runs(at[on], ends[on]):
            i = on[run]
            out += [(score, sheet, k) for score, sheet in _widest(ys[at[i]], ends[i], back[i], full,
                                                                  lambda q: float(np.hypot(*(q - middle))) / apart)]
    return out


def _runs(row: np.ndarray, ends: np.ndarray) -> list[list[int]]:
    """Groups of free pieces of rows that lie over each other in one row after the other."""
    out: list[list[int]] = []
    for i in range(len(row)):
        for q in out:
            j = q[-1]
            if row[i] == row[j] + 1 and min(ends[i, 1], ends[j, 1]) - max(ends[i, 0], ends[j, 0]) > TOL:
                q.append(i)
                break
        else:
            out.append([i])
    return out


def _widest(y: np.ndarray, ends: np.ndarray, back: np.ndarray, full: float, away) -> list[tuple[float, tuple]]:
    """The best rectangle (x0, y0, x1, y1) from each row of a run on, and how good it is: wide, up to `full`, near the middle of the
    pads (away) and with ends that are nearly straight. The free pieces of the rows at y go from ends[:, 0] to ends[:, 1], with copper
    behind them up to back."""
    out, n = [], len(y)
    step = y[1] - y[0] if n > 1 else 0.0
    for i in range(n):
        lo, hi = np.minimum.accumulate(ends[i:]), np.maximum.accumulate(ends[i:])
        thin = np.maximum.accumulate(back[i:, 0]), np.minimum.accumulate(back[i:, 1])
        best = (0.0, None)
        for j in range(i + 1, n):
            w = y[j] - y[i]
            uneven = (hi[j - i] - lo[j - i]).sum()                 # of both ends together
            short = (ends[i:j + 1, 1] - ends[i:j + 1, 0]).min()
            x0, x1 = lo[j - i, 0], hi[j - i, 1]
            if uneven > max(0.35 * short, 1e-4) or w > full + step or x0 < thin[0][j - i] + 2e-5 or x1 > thin[1][j - i] - 2e-5:
                break
            if w < max(0.15 * full, 2e-4):
                continue
            keep = 0.1 * w                                         # away from what ends the gap at the sides
            score = w / full - 0.4 * away(np.array([(x0 + x1) / 2, (y[i] + y[j]) / 2])) - 0.3 * uneven / (x1 - x0)
            if score > best[0]:
                best = score, (x0, y[i] + keep, x1, y[j] - keep)
        if best[1] is not None:
            out.append(best)
    return out


def _reaches(metal: BaseGeometry, side: BaseGeometry, pad: BaseGeometry) -> bool:
    """One piece of the metal has the whole side on its edge and touches the pad."""
    return any(g.intersects(pad) and g.buffer(1e-6).covers(side) for g in getattr(metal, "geoms", [metal]))


def _lane(strip: BaseGeometry, a: BaseGeometry, b: BaseGeometry, other: list[BaseGeometry]) \
        -> tuple[float, float, float, float] | None:
    """The widest rectangle around the middle of the strip that reaches from copper a (at the left) to copper b and has
    no other copper in it. Next to copper it keeps a tenth of the strip's width away, so that nothing shorts the side of
    the port. None when the middle is not free."""
    x0, y0, x1, y1 = strip.bounds
    others = shapely.union_all(other)
    metal = shapely.union_all([a, b, others])

    def free(u: float, v: float) -> tuple[float, float] | None:
        """From where to where the rows between u and v (no corner of the copper between them) are free."""
        got = []
        for y in (u + (v - u) * 0.01, v - (v - u) * 0.01):
            row = LineString([(x0, y), (x1, y)])
            if row.intersection(others).length > TOL:             # also behind copper that is joined to a pad
                return None
            row = row.difference(metal)
            ends = [q.bounds[::2] for q in getattr(row, "geoms", [row]) if q.length > TOL]
            ends = [e for e in ends if a.distance(Point(e[0], y)) < TOL and b.distance(Point(e[1], y)) < TOL]
            if len(ends) != 1:
                return None
            got += ends
        return got[0] if max(abs(p - q) for p, q in zip(*got)) < TOL else None

    ys = shapely.get_coordinates(metal.intersection(strip))[:, 1]
    ys = np.unique(np.concatenate([[y0, y1], ys[(ys > y0 + TOL) & (ys < y1 - TOL)]]))      # not the rounding at the sides
    ys = ys[np.concatenate([[True], np.diff(ys) > 1e-12])]
    lo = hi = min(int(np.searchsorted(ys, (y0 + y1) / 2, side="right")), len(ys) - 1)
    lo -= 1                                                     # ys[lo] to ys[hi]: the rows around the middle
    x = free(ys[lo], ys[hi])
    if x is None:
        return None

    def same(u: float, v: float) -> bool:
        e = free(u, v)
        return e is not None and max(abs(p - q) for p, q in zip(x, e)) < TOL
    while lo > 0 and same(ys[lo - 1], ys[lo]):
        lo -= 1
    while hi < len(ys) - 1 and same(ys[hi], ys[hi + 1]):
        hi += 1
    keep = 0.1 * (y1 - y0)

    def beside(y: float) -> bool:
        return LineString([(x[0] + 2e-6, y), (x[1] - 2e-6, y)]).intersection(metal).length > TOL
    return (x[0], ys[lo] + (keep if lo > 0 or beside(y0 - 5e-7) else 0),
            x[1], ys[hi] - (keep if hi < len(ys) - 1 or beside(y1 + 5e-7) else 0))


# ------------------------------------------------------------------------------------------------
# all ports of an import
# ------------------------------------------------------------------------------------------------
def place(pl) -> list[Placed]:
    """The ports of the chosen pads (``pl.ports``) in their order; ValueError for a pad the board does not have."""
    pads = pl.pads()
    by_id = {p.id: p for p in pads}
    reference, nets = pl.port_reference(), pl.net_names()
    area = box(*pl.crop).buffer(TOL, join_style="mitre") if pl.crop else None
    board = _Board(pl)
    parts: dict[tuple[str, str], list[Pad]] = defaultdict(list)
    for p in pads:
        parts[p.footprint, p.part].append(p)
    parts = {k: _Part(v) for k, v in parts.items()}
    out: list[Placed] = []

    def find(name: str) -> Pad:
        if name not in by_id:
            raise ValueError(_unknown(name, pads))
        return by_id[name]

    def unusable(pad: Pad) -> str:
        if pad.layer not in board.files or pad.layer > board.n:
            return "its copper layer is not loaded"
        if not pl.net_wanted(pad.net):
            return f"its net {pad.net} is not imported" if pad.net else "it has no net, and only some nets are imported"
        if area is not None and not area.covers(pad.shape):
            return "it is not fully inside the import area"
        return ""

    def between(a: Pad, b: Pad) -> Placed:
        """The port on a layer that both pads have: an outer one, there the wider place, else an inner one."""
        got = []
        for k in [k for k in a.layers if k in b.layers]:
            if k not in (1, board.n) and any(not q.reason for q in got):
                break
            r = Placed(a.on(k), to=b.on(k))
            r.reason = next((f"{p.id}: {unusable(p)}" for p in (r.pad, r.to) if unusable(p)), "")
            if not r.reason:
                _across(r, board)
            got.append(r)
        return max(got, key=lambda r: (not r.reason, round(r.width, 6)), default=Placed(a, "the pads are on different layers", to=b))
    for name in dict.fromkeys(p if isinstance(p, str) else tuple(p) for p in pl.ports):
        if not isinstance(name, str):
            if len(name) != 2 or name[0] == name[1]:
                raise ValueError(f"A port between pads needs two different pads, not {', '.join(name) or 'none'}")
            a, b = find(name[0]), find(name[1])
            why = "the pads belong to different parts" if (a.footprint, a.part) != (b.footprint, b.part) else \
                f"both pads are on the net {a.net}" if a.net and a.net == b.net else \
                "the same two pads have a port already" if any(q.to and (q.pad.id, q.to.id) == (b.id, a.id) and not q.reason for q in out) else ""
            out.append(Placed(a, why, to=b) if why else between(a, b))
            continue
        pad = find(name)
        r = Placed(pad)
        out.append(r)
        r.reason = "it is a through-hole pad" if pad.drilled else unusable(pad)
        if r.reason:
            continue
        if not reference:
            r.reason = f"the board has no net {REFERENCE}: choose the reference net of the ports"
        elif reference not in nets:
            r.reason = f"the board has no copper of the reference net {reference}"
        elif not pl.net_wanted(reference):
            r.reason = f"the reference net {reference} is not imported"
        elif pad.net == reference:
            r.reason = f"it is on the reference net {reference}"
        if r.reason:
            continue
        side, r.why, note = _side(pad, parts[pad.footprint, pad.part], reference, partial(board.copper, pad.layer))
        if side is None:
            r.reason = note
            continue
        r.note, r.edge = note, _edge_name(side, pad.angle)
        line = _edge_line(pad, side)
        if line is None:
            r.reason = f"the pad has no copper wide enough for a port at its {r.edge}"
            continue
        r.plane, r.reason = board.plane(pad, line, reference)
        if not r.reason and board.hole_in(line, pad.layer, r.plane):
            r.reason = f"a plated hole goes through the place of the port ({r.edge})"
        if not r.reason:
            r.line = tuple(line.coords)
    return out


def _unknown(name: str, pads: list[Pad]) -> str:
    part = name.rsplit(".", 1)[0]
    same = [p.id for p in pads if p.id.startswith(name + "#")] or [p.id for p in pads if p.part == part]
    if same:
        return f"No pad {name}. {part} has {', '.join(same[:40])}" + (" ..." if len(same) > 40 else "") + "."
    parts = sorted({p.part for p in pads})
    return (f"No pad {name}: the board has no part {part}. Name pads as part.number, e.g. {pads[0].id}. Parts: "
            f"{', '.join(parts[:40])}" + (" ..." if len(parts) > 40 else "") + ".") if pads else \
        f"No pad {name}: the files do not say which pads there are (that needs a KiCad board or an ODB++ job)."


def describe(r: Placed, layers: list[str], reference: str) -> str:
    """One line of the report."""
    p = r.pad
    if r.to:
        nets = f"{r.name} ({p.net or 'no net'} to {r.to.net or 'no net'})"
        return f"{nets}: no port, {r.reason}" if r.reason else \
            (f"{nets}: on {layers[p.layer - 1]} across the gap between the pads, {math.dist(*r.line) * 1e3:.4g} mm long, "
             f"{r.width * 1e3:.4g} mm wide")
    if r.reason:
        return f"{p.id} ({p.net or 'no net'}): no port, {r.reason}"
    return (f"{p.id} ({p.net or 'no net'}): from {layers[p.layer - 1]} to {reference} on {layers[r.plane - 1]}, "
            f"{r.edge} of the pad ({r.why}), {r.width * 1e3:.4g} mm wide")


def make(des, pl, placed: list[Placed], rep, names: list[str], fmt, copper: dict[int, list[tuple[str, Polygon]]]) -> None:
    """The sheets and Lumped Ports in the design. names: stackup names of the copper layers, fmt: a length in m as
    text in design units, copper: the copper objects of each layer with their shapes (from the origin)."""
    from ..model import schema
    from ..model import stackup as S
    from ..model.design import Assignment, Command
    if not placed:
        return
    reference = pl.port_reference()
    cu = [pl.stackup.layers[i] for i in pl.stackup.copper()]
    layers = [L.name for L in cu]
    ox, oy = (round(v, 9) for v in pl.origin)

    def height(k: int, upper: bool) -> str:
        """The face of the copper of layer k the port ends on: the sheet, or the upper or lower face of a solid."""
        v = f"{S.VAR_PREFIX}{names[k - 1]}"
        return f"{v}_zs" if cu[k - 1].representation != S.SOLID else f"{v}_z+{v}_t" if upper else f"{v}_z"
    allowed = "Lumped Port" in schema.excitation_table(des)
    for r in placed:
        if not r.reason and not allowed:
            r.reason = "this solution type has no Lumped Ports"
        if r.reason:
            rep.warnings.append(describe(r, layers, reference) + ".")
            rep.ports_not_made.append({"pad": r.pad.id, **({"to_pad": r.to.id} if r.to else {}), "net": r.pad.net,
                                       "reason": r.reason})
            continue
        a, b = (f"{fmt(x - ox)},{fmt(y - oy)}" for x, y in r.line)
        if r.to:                                                  # flat, on the face of the pads towards the board
            z = height(r.pad.layer, r.pad.layer == len(cu))
            points = ";".join(f"{fmt(x - ox)},{fmt(y - oy)},{z}" for x, y in r.sheet)
            line = f"{a},{z};{b},{z}"
        else:
            down = r.plane > r.pad.layer
            z0, z1 = height(r.plane, down), height(r.pad.layer, not down)
            points = f"{a},{z0};{b},{z0};{b},{z1};{a},{z1}"
            m = f"{fmt((r.line[0][0] + r.line[1][0]) / 2 - ox)},{fmt((r.line[0][1] + r.line[1][1]) / 2 - oy)}"
            line = f"{m},{z0};{m},{z1}"
        base = re.sub(r"\W+", "_", r.pad.part, flags=re.ASCII).strip("_") or "Pad"
        num = "_".join(re.sub(r"\W+", "_", p.id[len(p.part) + 1:], flags=re.ASCII).strip("_")
                       for p in (r.pad, r.to) if p)
        o = des.add_object("CreatePolyline", des.unique_name(f"{base}_P{num}"), material="vacuum",
                           Points=points, Closed="True", Covered="True")
        o.orientation = S.BOARD_CS
        o.group = GROUP
        o.color = schema.EXCITATION_COLORS["Lumped Port"]
        if r.cut:
            area = affinity.translate(Polygon(r.sheet), -ox, -oy)
            tools = [n for n, g in copper.get(r.pad.layer, []) if g.intersection(area).area > TOL * r.width]
            o.history.append(Command.new("Subtract", Tools=",".join(tools), KeepOriginals="True"))
        props = schema.defaults(schema.EXCITATIONS["Lumped Port"])
        number = des.next_port_number()
        props.update(PortNumber=str(number), Impedance=IMPEDANCE, IntegrationLine=line)
        name = des.unique_name(f"{base}_pad{num}")
        des.excitations.append(Assignment(name, "Lumped Port", props, objects=[o.name]))
        rep.lines.append(f"Port {number} ({name}): {describe(r, layers, reference)}, {IMPEDANCE}.")
        if r.note:
            rep.warnings.append(f"{r.name}: {r.note}.")
        rep.ports.append({"number": number, "name": name, "object": o.name, "pad": r.pad.id, "net": r.pad.net,
                          "layer": layers[r.pad.layer - 1],
                          **({"to_pad": r.to.id, "to_net": r.to.net, "length_mm": round(math.dist(*r.line) * 1e3, 6)}
                             if r.to else {"reference_layer": layers[r.plane - 1], "edge": r.edge, "edge_from": r.why}),
                          "width_mm": round(r.width * 1e3, 6)})
    rep.made["ports"] = len(rep.ports)
    leads = dict.fromkeys(r.pad.part for r in placed if not r.reason and r.to and r.pad.drilled and r.to.drilled)
    if leads:
        rep.warnings.append(f"Parts with leads: {', '.join(leads)}. Their leads and bodies above the board are not in the model. The loops they form "
                            "add to the inductance and to the radiated emission.")
