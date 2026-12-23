"""Lumped ports on the pads of a KiCad board, from the pad down to the reference plane (docs/PCB_IMPORT.md).

:func:`place` finds for every chosen pad the edge the port sits on and the copper layer below it that has the
reference net there, or says why no port can be made. It only looks at what the import loads (nets, area), so the
dialog shows the same result before the import as the report does after it. :func:`make` adds the sheets and the
Lumped Ports to the design.

The edge is the inner one, towards the middle of the part, as for the pad ports of the circuit board view. Where the
middle does not tell the edge (a single pad, a signal pad between ground pads), it is the edge opposite to the one
the track leaves the pad at, so that the port sits at the end of the line.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import cached_property, partial

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, Point, box
from shapely.geometry.base import BaseGeometry

GROUP = "PCB Ports"
REFERENCE = "GND"
IMPEDANCE = "50ohm"
TOL = 1e-8                       # m: shorter overlaps of a port edge and copper do not count
SIDES = ((1, 0), (0, 1), (-1, 0), (0, -1))


@dataclass
class Pad:
    part: str                    # reference of the part (J1)
    number: str
    net: str
    layer: int                   # copper layer, 1 = top
    shape: BaseGeometry          # file coordinates (m), as in the copper of the layer
    angle: float = 0.0           # of the pad's own axes (degrees, counter-clockwise)
    footprint: str = ""          # its footprint (two parts can have the same reference)
    drilled: bool = False
    tracks: list[LineString] = field(default_factory=list)    # centre lines of its net on its layer that reach it
    id: str = ""                 # J1.1, with #1, #2 ... where a part has several pads of this number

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

    @property
    def width(self) -> float:
        return math.dist(*self.line) if self.line else 0.0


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
    """The side towards the middle of the part, None when the middle lies in the pad. Of two such sides (a pin at the
    end of a long row) the one with more room before the next pad of the part."""
    ends, me = part.ends(pad), next(k for k, p in enumerate(part.pads) if p is pad)
    ends = ends - np.tile((ends[me, :2] + ends[me, 2:]) / 2, 2)
    x0, y0, x1, y1 = ends[me]
    a0, b0, a1, b1 = np.delete(ends, me, axis=0).T
    mx, my = (ends[:, 0].min() + ends[:, 2].max()) / 2, (ends[:, 1].min() + ends[:, 3].max()) / 2
    if abs(mx) <= x1 and abs(my) <= y1:
        return None

    def room(s) -> float:
        if s[0]:
            facing, gap = (b0 < y1) & (b1 > y0), (a0 - x1) if s[0] > 0 else (x0 - a1)
        else:
            facing, gap = (a0 < x1) & (a1 > x0), (b0 - y1) if s[1] > 0 else (y0 - b1)
        return gap[facing & (gap > -TOL)].min(initial=math.inf)
    sx, sy = (1 if mx > 0 else -1, 0), (0, 1 if my > 0 else -1)
    first, second = (sx, sy) if abs(mx) >= abs(my) else (sy, sx)
    if min(abs(mx), abs(my)) < TOL:
        return first
    return second if room(second) > room(first) + TOL else first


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
        self._holes: tuple | None = None

    def copper(self, k: int, line: LineString) -> float:
        """The length of the line that lies on copper of layer k."""
        if k not in self._copper:
            self._copper[k] = shapely.STRtree(self.pl.copper(self.files[k]))
        tree = self._copper[k]
        on = tree.geometries[tree.query(line, predicate="intersects")]
        return float(shapely.length(shapely.intersection(on, line)).sum())

    def under(self, k: int, line: LineString) -> dict[str, float]:
        """The imported nets on layer k and the length of the line each of them covers."""
        if k not in self._nets:
            got = [(m, p) for m, g in self.pl.imported_nets(self.files[k]).items() for p in getattr(g, "geoms", [g])]
            shapely.prepare([p for _, p in got])
            self._nets[k] = shapely.STRtree([p for _, p in got]), [m for m, _ in got]
        tree, names = self._nets[k]
        out: Counter = Counter()
        for i in tree.query(line):
            g = tree.geometries[i]
            if g.covers(line):
                out[names[i]] += line.length
            elif g.intersects(line):
                out[names[i]] += g.intersection(line).length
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

    def hole_in(self, line: LineString, a: int, b: int) -> bool:
        """A plated hole between the layers a and b goes through the sheet or touches it."""
        if self._holes is None:
            got = [(LineString([(h.x, h.y), (h.x1, h.y1)]) if h.slot else Point(h.x, h.y), h.d / 2,
                    *sorted(f.drill.span or (1, self.n)))
                   for f in self.pl.drills() for h in f.drill.holes
                   if h.plated and self.pl.inside(h) and self.pl.hole_wanted(h)]
            self._holes = shapely.STRtree([q[0] for q in got]), got, max((q[1] for q in got), default=0.0)
        tree, holes, r_max = self._holes
        a, b = min(a, b), max(a, b)
        return any(holes[i][0].distance(line) < holes[i][1] + TOL and min(b, holes[i][3]) > max(a, holes[i][2])
                   for i in tree.query(line, predicate="dwithin", distance=r_max + TOL))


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
    out = []
    for name in dict.fromkeys(pl.ports):
        pad = by_id.get(name)
        if pad is None:
            raise ValueError(_unknown(name, pads))
        r = Placed(pad)
        out.append(r)
        if pad.drilled:
            r.reason = "it is a through-hole pad"
        elif pad.layer not in board.files or pad.layer > board.n:
            r.reason = "its copper layer is not loaded"
        elif not pl.net_wanted(pad.net):
            r.reason = f"its net {pad.net} is not imported" if pad.net else "it has no net, and only some nets are imported"
        elif area is not None and not area.covers(pad.shape):
            r.reason = "it is not fully inside the import area"
        elif not reference:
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
        f"No pad {name}: the files do not say which pads there are (that needs a KiCad board)."


def describe(r: Placed, layers: list[str], reference: str) -> str:
    """One line of the report."""
    p = r.pad
    if r.reason:
        return f"{p.id} ({p.net or 'no net'}): no port, {r.reason}"
    return (f"{p.id} ({p.net or 'no net'}): from {layers[p.layer - 1]} to {reference} on {layers[r.plane - 1]}, "
            f"{r.edge} of the pad ({r.why}), {r.width * 1e3:.4g} mm wide")


def make(des, pl, placed: list[Placed], rep, names: list[str], fmt) -> None:
    """The sheets and Lumped Ports in the design. names: stackup names of the copper layers, fmt: a length in m as
    text in design units."""
    from ..model import schema
    from ..model import stackup as S
    from ..model.design import Assignment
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
            rep.ports_not_made.append({"pad": r.pad.id, "net": r.pad.net, "reason": r.reason})
            continue
        down = r.plane > r.pad.layer
        z0, z1 = height(r.plane, down), height(r.pad.layer, not down)
        a, b = (f"{fmt(x - ox)},{fmt(y - oy)}" for x, y in r.line)
        m = f"{fmt((r.line[0][0] + r.line[1][0]) / 2 - ox)},{fmt((r.line[0][1] + r.line[1][1]) / 2 - oy)}"
        base = re.sub(r"\W+", "_", r.pad.part, flags=re.ASCII).strip("_") or "Pad"
        num = re.sub(r"\W+", "_", r.pad.id[len(r.pad.part) + 1:], flags=re.ASCII).strip("_")
        o = des.add_object("CreatePolyline", des.unique_name(f"{base}_P{num}"), material="vacuum",
                           Points=f"{a},{z0};{b},{z0};{b},{z1};{a},{z1}", Closed="True", Covered="True")
        o.orientation = S.BOARD_CS
        o.group = GROUP
        o.color = schema.EXCITATION_COLORS["Lumped Port"]
        props = schema.defaults(schema.EXCITATIONS["Lumped Port"])
        number = des.next_port_number()
        props.update(PortNumber=str(number), Impedance=IMPEDANCE, IntegrationLine=f"{m},{z0};{m},{z1}")
        name = des.unique_name(f"{base}_pad{num}")
        des.excitations.append(Assignment(name, "Lumped Port", props, objects=[o.name]))
        rep.lines.append(f"Port {number} ({name}): {describe(r, layers, reference)}, {IMPEDANCE}.")
        if r.note:
            rep.warnings.append(f"{r.pad.id}: {r.note}.")
        rep.ports.append({"number": number, "name": name, "object": o.name, "pad": r.pad.id, "net": r.pad.net,
                          "layer": layers[r.pad.layer - 1], "reference_layer": layers[r.plane - 1],
                          "edge": r.edge, "edge_from": r.why, "width_mm": round(r.width * 1e3, 6)})
    rep.made["ports"] = len(rep.ports)
