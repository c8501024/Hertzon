"""Editing the board of a circuit beyond moving parts (the board editor's Arrange tools, #566).

align() lines the selected parts up on a common edge or centre, or spaces them evenly; locked parts stay and, if
any are selected, are the reference the others align to. With "Maintain Spacing" the parts only move towards the edge
until they would come closer than ALIGN_GAP to a part in their way, so parts side by side do not end up on each other.

move_by() shifts parts by a distance, flip() turns a group of parts into its mirror image. resize_line() moves one end
of a line along its axis (the grip at the end of a selected line).

extend_line() makes a microstrip line longer so that an open end reaches the pin of the same net straight ahead
of it (the other part already lies in line with it): the line's L in the schematic changes, nothing is added.

insert_bend() splits a microstrip line at a point into two lines with a 90 degree bend between them, turning left
or right on the board: a mitered bend (MMBEND) or a plain corner (the automatic corner junction of two lines at a
right angle), or a rounded bend (MCURVE). The schematic gets the second line and the bend, wired in place of the old line; the first piece
keeps the line's name and its place on the board, the bend and the second piece are placed on it.
"""
from __future__ import annotations

import copy
import math

from . import board as BD
from . import circuit as CK

KEEP = " (Maintain Spacing)"
ALIGN_MODES = ("Left", "Center", "Right", "Left" + KEEP, "Right" + KEEP, "Top", "Middle", "Bottom", "Top" + KEEP,
               "Bottom" + KEEP, "Distribute Horizontally", "Distribute Vertically")
ALIGN_GAP = 0.2                     # mm: spacing Maintain Spacing keeps between parts (closer parts stay as close)
MIRRORED = ("MCLIN", "MTEE", "MCORN", "MMBEND", "MCURVE", "MCROSS")   # parts whose mirror image is another shape
RESIZE = ("MLIN", "SLIN", "CPWLIN", "MLOC", "MLSC")      # lines whose end can be dragged (a stub: its far end)
MIN_LENGTH = 0.05                   # mm: shortest line resize_line() makes
ALIGN_TOL = 0.02                    # mm: a pin this close to the line's axis lies straight ahead of its end


class EditError(Exception):
    pass


def _mm(v: float) -> str:
    return f"{round(v, 6):.6g}mm"


def world_bbox(bp: BD.BoardPart, pl: BD.Placement) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = bp.outline()
    return BD.bbox([pl.world(p) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))])


# ---- align ---------------------------------------------------------------------------------------------------
def align(parts: dict[str, BD.BoardPart], board: BD.Board, names: list[str], mode: str) -> list[str]:
    """Move the parts names (placements of board, in place) to a common edge or centre, or space their centres
    evenly between the outermost two. Returns the parts that moved."""
    if mode not in ALIGN_MODES:
        raise EditError(f"unknown alignment {mode}")
    names = [n for n in names if n in parts and n in board.placements]
    if len(names) < (3 if mode.startswith("Distribute") else 2):
        raise EditError("select at least " + ("three" if mode.startswith("Distribute") else "two") + " parts")
    box = {n: world_bbox(parts[n], board.placements[n]) for n in names}
    locked = [n for n in names if board.placements[n].locked]
    free = [n for n in names if not board.placements[n].locked]
    moved = []

    def shift(n, dx, dy):
        if abs(dx) < 1e-9 and abs(dy) < 1e-9:
            return
        pl = board.placements[n]
        pl.x, pl.y = round(pl.x + dx, 6), round(pl.y + dy, 6)
        moved.append(n)

    if mode.startswith("Distribute"):
        ax = 0 if mode.endswith("Horizontally") else 1
        centre = {n: ((box[n][0] + box[n][2]) / 2, (box[n][1] + box[n][3]) / 2) for n in names}
        order = sorted(names, key=lambda n: centre[n][ax])
        first, last = centre[order[0]][ax], centre[order[-1]][ax]
        step = (last - first) / (len(order) - 1)
        for i, n in enumerate(order[1:-1], 1):
            if board.placements[n].locked:
                continue
            d = first + i * step - centre[n][ax]
            shift(n, d if ax == 0 else 0.0, d if ax == 1 else 0.0)
        return moved
    if mode.endswith(KEEP):
        for n, d in _pack(box, locked, free, mode[:-len(KEEP)]).items():
            shift(n, *d)
        return moved
    ref = [box[n] for n in (locked or names)]
    x0, y0 = min(b[0] for b in ref), min(b[1] for b in ref)
    x1, y1 = max(b[2] for b in ref), max(b[3] for b in ref)
    for n in free:
        b = box[n]
        if mode == "Left":
            shift(n, x0 - b[0], 0)
        elif mode == "Right":
            shift(n, x1 - b[2], 0)
        elif mode == "Center":
            shift(n, (x0 + x1) / 2 - (b[0] + b[2]) / 2, 0)
        elif mode == "Bottom":
            shift(n, 0, y0 - b[1])
        elif mode == "Top":
            shift(n, 0, y1 - b[3])
        elif mode == "Middle":
            shift(n, 0, (y0 + y1) / 2 - (b[1] + b[3]) / 2)
    return moved


def _pack(box, locked, free, side: str) -> dict[str, tuple[float, float]]:
    """How far each free part moves towards the side: to the outermost edge (that of the locked parts, if any), or
    until ALIGN_GAP before a part in its way (a part that is closer already keeps its distance)."""
    ax = 0 if side in ("Left", "Right") else 1
    sg = 1 if side in ("Left", "Bottom") else -1        # +1: towards smaller coordinates
    # (near edge, far edge) along the way, seen so that the parts move towards smaller values, and the extent across
    span = {n: (*sorted((sg * b[ax], sg * b[ax + 2])), b[1 - ax], b[3 - ax]) for n, b in box.items()}
    edge = min(span[n][0] for n in (locked or free))
    done = {n: span[n][:2] for n in locked}             # where the parts that are settled end up
    out = {}
    for n in sorted(free, key=lambda m: span[m]):
        near, far, c0, c1 = span[n]
        to = min(near, edge)
        for m, (_, end) in done.items():
            _, far0, m0, m1 = span[m]
            if max(c0, m0) - min(c1, m1) > ALIGN_GAP - 1e-9 or near < span[m][0]:       # passes it, or before it
                continue
            to = max(to, end + min(ALIGN_GAP, near - far0))
        to = min(to, near)
        done[n] = (to, to + far - near)
        d = sg * (to - near)
        out[n] = (d, 0.0) if ax == 0 else (0.0, d)
    return out


# ---- move and flip -------------------------------------------------------------------------------------------
def _free(parts, board: BD.Board, names) -> list[str]:
    names = [n for n in names if n in parts and n in board.placements]
    if not names:
        raise EditError("select the parts first")
    free = [n for n in names if not board.placements[n].locked]
    if not free:
        raise EditError("the selected parts are locked (L unlocks them)")
    return free


def _take_routes(board: BD.Board, names, fn) -> None:
    """Lines laid by Connect between two of the parts names go with them."""
    for r in board.routes:
        if r.a[0] in names and r.b[0] in names:
            r.pts = [fn(p) for p in r.pts]
            r.plain = [fn(p) for p in r.plain]


def move_by(parts: dict[str, BD.BoardPart], board: BD.Board, names: list[str], dx: float, dy: float) -> list[str]:
    """Shift the parts names by dx, dy (mm); locked ones stay. Returns the parts that moved."""
    free = _free(parts, board, names)
    for n in free:
        pl = board.placements[n]
        pl.x, pl.y = round(pl.x + dx, 6), round(pl.y + dy, 6)
    _take_routes(board, set(free), lambda p: (p[0] + dx, p[1] + dy))
    return free


def flip(parts: dict[str, BD.BoardPart], board: BD.Board, names: list[str], axis: str) -> tuple[list[str], list[str]]:
    """Mirror the parts names about the middle of their common extent: axis X swaps left and right, Y top and bottom.
    Lines, bends and junctions become their mirror image. The pads of a footprint and a 3D design block cannot (that
    would be the part on the other side of the board): these change their place and are turned only. Locked parts stay.
    Returns the parts that moved and notes."""
    if axis not in ("X", "Y"):
        raise EditError("the flip axis is X or Y")
    free = _free(parts, board, names)
    box = [world_bbox(parts[n], board.placements[n]) for n in free]
    k = 0 if axis == "X" else 1
    mid = min(b[k] for b in box) + max(b[k + 2] for b in box)
    image = (lambda p: (mid - p[0], p[1])) if axis == "X" else (lambda p: (p[0], mid - p[1]))
    turned = []
    for n in free:
        pl, bp = board.placements[n], parts[n]
        x, y = image((pl.x, pl.y))
        pl.x, pl.y = round(x, 6), round(y, 6)
        pl.rot = ((180.0 if axis == "X" else 0.0) - pl.rot) % 360
        if bp.type in MIRRORED:
            pl.mirror = not pl.mirror
        elif bp.type == "EM" or len(bp.pins) > 2 or bp.ports:
            turned.append(n)
    _take_routes(board, set(free), image)
    return free, ([f"{', '.join(turned)}: a footprint or 3D design has no mirror image on this side of the board, "
                   "placed and turned only"] if turned else [])


# ---- move the end of a line ----------------------------------------------------------------------------------
def line_ends(bp: BD.BoardPart) -> list[tuple[int, float, float]]:
    """The ends of a line that can be dragged: (end, x, y) in part coordinates. End 0 is pin 1, end 1 the far end; a
    stub has only the far one."""
    if bp.type not in RESIZE or not bp.copper:
        return []
    ln = BD.bbox(bp.copper[0].pts)[2]
    return ([(0, 0.0, 0.0)] if len(bp.pins) == 2 else []) + [(1, ln, 0.0)]


def resize_line(project, circuit, board: BD.Board, name: str, end: int, length: float) -> list[str]:
    """Make the line name length mm long by moving its end 0 (pin 1) or 1 along its axis; the other end stays where it
    is. The line's L in the schematic changes, for end 0 also its place. Returns what was done."""
    c = _comp(circuit, name)
    parts, _, _ = BD.board_parts(project, circuit)
    bp, pl = parts.get(name), board.placements.get(name)
    if bp is None or pl is None:
        raise EditError(f"{name} is not on the board")
    if end not in [e[0] for e in line_ends(bp)]:
        raise EditError(f"{name}: this end cannot be moved")
    if pl.locked:
        raise EditError(f"{name} is locked (unlock it first)")
    length = round(length, 6)
    if length < MIN_LENGTH:
        raise EditError(f"{name}: a line is at least {MIN_LENGTH:g} mm long")
    old, ln = c.props.get("L", ""), line_ends(bp)[-1][1]
    c.props["L"] = _mm(length)
    if end == 0:
        d = pl.turn((ln - length, 0.0))
        pl.x, pl.y = round(pl.x + d[0], 6), round(pl.y + d[1], 6)
    msg = [f"{name}: L {old} -> {c.props['L']}"]
    if old and CK._width(old) is None:
        msg.append(f"{name}: L was the expression {old}; it is a value now")
    return msg


# ---- extend a line -------------------------------------------------------------------------------------------
def _comp(circuit, name):
    c = next((c for c in circuit.components if c.name == name), None)
    if c is None:
        raise EditError(f"no part {name} in the schematic")
    return c


def extend_line(project, circuit, board: BD.Board, name: str) -> tuple[float, list[str]]:
    """Lengthen the microstrip line name so that each open end reaches the nearest pin of its net straight ahead
    (in line with the line's axis). The line's L in the schematic and, for the first end, its placement change.
    Returns the new length (mm) and what was done."""
    c = _comp(circuit, name)
    if c.type != "MLIN":
        raise EditError(f"{name} is not a microstrip line (MLIN)")
    parts, nodes, _ = BD.board_parts(project, circuit)
    bp, pl = parts.get(name), board.placements.get(name)
    if bp is None or pl is None:
        raise EditError(f"{name} is not on the board")
    if pl.locked:
        raise EditError(f"{name} is locked (unlock it first)")
    refs = BD.pin_refs(parts, board, nodes)
    ln = bp.pins[1].x
    gain = [0.0, 0.0]
    done = []
    for k in (0, 1):
        ns = nodes.get(name, [])
        if k >= len(ns) or ns[k] == 0:
            continue
        p = pl.world((bp.pins[k].x, bp.pins[k].y))
        d = pl.turn(bp.pins[k].d)
        best = None
        for other, j, x, y in refs.get(ns[k], []):
            if other == name:
                continue
            along = (x - p[0]) * d[0] + (y - p[1]) * d[1]
            across = abs(-(x - p[0]) * d[1] + (y - p[1]) * d[0])
            if along < 1e-6:          # behind the end, or already on it: that end is connected
                if math.hypot(x - p[0], y - p[1]) < 1e-6:
                    best = None
                    break
                continue
            if across <= ALIGN_TOL and (best is None or along < best[0]):
                best = (along, other, j)
        if best:
            gain[k] = best[0]
            done.append(f"pin {k + 1} to {best[1]} pin {best[2] + 1} (+{best[0]:.4g} mm)")
    if not done:
        raise EditError(f"{name}: no open end has a pin of its net straight ahead of it")
    old = c.props.get("L", "")
    new = ln + gain[0] + gain[1]
    c.props["L"] = _mm(new)
    if gain[0]:
        d = pl.turn(bp.pins[0].d)
        pl.x, pl.y = round(pl.x + d[0] * gain[0], 6), round(pl.y + d[1] * gain[0], 6)
    msg = [f"{name}: L {old} -> {c.props['L']}, " + ", ".join(done)]
    if old and CK._width(old) is None:
        msg.append(f"{name}: L was the expression {old}; it is a value now")
    return new, msg


# ---- insert a bend -------------------------------------------------------------------------------------------
def _placed_like(ctype: str, want: list[tuple[int, int]], name: str,
                 props: dict) -> CK.Component | None:
    """A component of ctype whose pins lie exactly at want (in order), trying every rotation and mirror."""
    probe = CK.Component(name, ctype, 0, 0, 0, dict(props))
    for mirror in (False, True):
        for rot in (0, 90, 180, 270):
            probe.rot, probe.mirror, probe.x, probe.y = rot, mirror, 0, 0
            offs0 = CK.pins(probe)
            probe.x, probe.y = want[0][0] - offs0[0][0], want[0][1] - offs0[0][1]
            if CK.pins(probe) == [tuple(w) for w in want]:
                return probe
    return None


def _attach(bp: BD.BoardPart, k: int, at, d_out) -> BD.Placement | None:
    """The placement that puts pin k of bp on the point at, facing the pin it meets (whose outward direction is
    d_out)."""
    for rot in (0.0, 90.0, 180.0, 270.0):
        d = BD.rot_pt(bp.pins[k].d, rot)
        if abs(d[0] + d_out[0]) < 1e-9 and abs(d[1] + d_out[1]) < 1e-9:
            q = BD.rot_pt((bp.pins[k].x, bp.pins[k].y), rot)
            return BD.Placement(round(at[0] - q[0], 6), round(at[1] - q[1], 6), rot)
    return None


def _equivalent(old_comps, old_wires, new_comps, new_wires, gone: str, a: tuple, b: tuple) -> bool:
    """The new schematic connects everything as the old one, with the line gone replaced by a chain from pin a to
    pin b (part, pin): the other parts' pins keep their nets, a joins the old pin 1 net, b the old pin 2 net, and
    nothing else touches the chain."""
    oid, _ = CK.nets(old_comps, old_wires)
    nid, _ = CK.nets(new_comps, new_wires)
    opins = {(c.name, k): oid.get(p) for c in old_comps for k, p in enumerate(CK.pins(c))}
    npins = {(c.name, k): nid.get(p) for c in new_comps for k, p in enumerate(CK.pins(c))}
    keep = [key for key in opins if key[0] != gone]
    for i, x in enumerate(keep):          # same partition of the remaining pins
        for y in keep[i + 1:]:
            if (opins[x] == opins[y]) != (npins.get(x) == npins.get(y)):
                return False
    old1, old2 = opins[(gone, 0)], opins[(gone, 1)]
    for key in keep:
        if (opins[key] == old1) != (npins.get(key) == npins.get(a)):
            return False
        if (opins[key] == old2) != (npins.get(key) == npins.get(b)):
            return False
    chain = {k for k in npins if k not in opins or k[0] == gone}
    inner = {npins[k] for k in chain if k not in (a, b)}
    return not any(npins.get(key) in inner for key in keep) and (npins.get(a) == 0) == (old1 == 0)


ROUND_W = 3.0                       # default radius of a rounded bend (centre line), in line widths


def round_limit(w: float, ln: float, at: float) -> float:
    """The largest radius (mm) of a rounded bend whose middle lies at the distance at on a line of length ln: half
    a line width of straight line stays on both sides."""
    return (min(at, ln - at) - w / 2) * 4 / math.pi


def round_radius(w: float, ln: float, at: float) -> float:
    """The radius (mm) offered for a rounded bend: three line widths, less where the line is too short."""
    return round(min(ROUND_W * w, math.floor(round_limit(w, ln, at) * 1e3) / 1e3), 4)


def insert_bend(project, circuit, board: BD.Board, name: str, at: float, turn: str = "Left",
                kind: str = "Miter", radius: float | None = None) -> list[str]:
    """Split the microstrip line name at the distance at (mm from its pin 1) into two lines with a 90 degree bend
    (kind Miter: MMBEND; Corner: the automatic corner junction) between them, the second line turning left or
    right on the board. A kind Round bend (MCURVE) of the centre line radius (mm; None: round_radius) has its middle
    at that distance, and the two lines are shorter by its arc: the whole keeps the length of the line. Changes the schematic (circuit.components, circuit.wires) and the placements of board.
    Returns what was done."""
    if turn not in ("Left", "Right") or kind not in ("Miter", "Corner", "Round"):
        raise EditError("turn is Left or Right, kind Miter, Corner or Round")
    c = _comp(circuit, name)
    if c.type != "MLIN":
        raise EditError(f"{name} is not a microstrip line (MLIN)")
    if kind == "Corner" and circuit.settings.get(CK.AUTO, "True") == "False":
        raise EditError("a plain corner needs the automatic junctions (Schematic: Auto Junctions); use Miter")
    parts, _, _ = BD.board_parts(project, circuit)
    bp, pl = parts.get(name), board.placements.get(name)
    if bp is None or pl is None:
        raise EditError(f"{name} is not on the board")
    if pl.locked:
        raise EditError(f"{name} is locked (unlock it first)")
    ln, w = bp.pins[1].x, bp.pins[0].w
    if not (w <= at <= ln - w):
        raise EditError(f"{name}: split at least one line width ({w:.3g} mm) from its ends")
    at = round(at, 4)
    la, lb = at, ln - at                                    # lengths of the two pieces
    if kind == "Round":
        rmax = round_limit(w, ln, at)
        r = round_radius(w, ln, at) if radius is None else round(radius, 4)
        if r <= w / 2 or r > rmax + 1e-6:
            raise EditError(f"{name}: a rounded bend here needs a radius of more than {w / 2:.3g} mm (half the line "
                            f"width) and at most {max(rmax, 0):.3g} mm (the line is {ln:.4g} mm long)")
        la, lb = round(at - math.pi * r / 4, 6), round(ln - at - math.pi * r / 4, 6)
    old_comps, old_wires = circuit.components, circuit.wires
    p1, p2 = CK.pins(c)
    u = ((p2[0] - p1[0]) // 80, (p2[1] - p1[1]) // 80)
    v = (-u[1], u[0])
    d_a = BD.rot_pt(bp.pins[1].d, pl.rot)                   # MS_a leaves its pin 2 in this direction on the board
    want = (-d_a[1], d_a[0]) if turn == "Left" else (d_a[1], -d_a[0])
    sub = {"Subst": c.props.get("Subst", ""), "W": c.props.get("W", "")}
    old_junctions = {tuple(sorted(j.arms)): j.name for j in
                     CK.netlist(old_comps, old_wires, circuit.settings.get(CK.AUTO, "True") != "False")[3]}
    add = lambda p, q, f=1: (p[0] + f * q[0], p[1] + f * q[1])
    # the turn on the board follows the pin order of the bend (a junction's arms come in the order of the parts),
    # not the schematic's drawing: both orders are tried, on both sides of the line in the schematic
    tries = [(side, flip, off) for side in (1, -1) for flip in (False, True)
             for off in range(80 if kind == "Corner" else 110, 400, 10)]
    for side, flip, off in tries:
        sv = (side * v[0], side * v[1])
        comps = [copy.deepcopy(o) for o in old_comps if o.name != name]
        wires = [copy.deepcopy(o) for o in old_wires]
        shift = (0, 0) if kind == "Corner" else (-30 * u[0], -30 * u[1])
        base = add(add(p1, shift), sv, off)
        ms_a = _placed_like("MLIN", [base, add(base, u, 80)], name, {**c.props, "L": _mm(la)})
        if ms_a is None:
            continue
        a2 = add(base, u, 80)
        new = [ms_a]
        if kind != "Corner":
            b = add(add(a2, u, 30), sv, -30)
            bt, extra = ("MMBEND", {"W2": ""}) if kind == "Miter" else ("MCURVE", {"Radius": _mm(r)})
            bend = _placed_like(bt, [b, a2] if flip else [a2, b], CK.next_name(comps + new, bt), {**sub, **extra})
            if bend is None:
                continue
            new.append(bend)
        else:
            b = a2
        ms_b = _placed_like("MLIN", [b, add(b, sv, -80)], CK.next_name(comps + new, "MLIN"),
                            {**c.props, "L": _mm(lb)})
        if ms_b is None:
            continue
        new.append(ms_b)
        if flip and kind == "Corner":
            new = [ms_b] + new[:-1]
        e = add(b, sv, -80)
        corner = add(p1, sv, off)
        w1 = [list(p1), list(corner)] + ([list(add(corner, shift))] if shift != (0, 0) else [])
        wires = wires + [CK.Wire(w1)]
        if e != p2:
            wires.append(CK.Wire([list(e), list(p2)]))
        comps = comps + new
        if not _equivalent(old_comps, old_wires, comps, wires, name, (name, 0), (ms_b.name, 1)):
            continue
        circuit.components, circuit.wires = comps, wires
        try:
            ok, placements, note = _place_chain(project, circuit, board, name, ms_b.name, pl, want, old_junctions)
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            circuit.components, circuit.wires = old_comps, old_wires
            continue
        board.placements.update(placements)
        n0 = len(board.routes)
        board.routes = [r for r in board.routes if name not in (r.a[0], r.b[0])]
        what = {"Miter": f"{new[1].name} (mitered bend)", "Corner": "a corner",
                "Round": f"{new[1].name} (rounded bend, radius {r:g} mm)" if kind == "Round" else ""}[kind]
        msg = [f"{name} split at {at:g} mm: {name} {_mm(la)}, {what}, "
               + f"{ms_b.name} {_mm(lb)}, turning {turn.lower()}"] + note
        if len(board.routes) < n0:
            msg.append(f"{n0 - len(board.routes)} route(s) at {name} removed: Connect again")
        return msg
    raise EditError(f"{name}: no room in the schematic to wire the bend in (move the parts around it apart)")


def _place_chain(project, circuit, board, name, last, pl, want, old_junctions):
    """Placements of the new chain on the board: the first piece where the line was, every next part on the free
    pin of the one before. ok is False when the last piece does not leave in the direction want."""
    parts, nodes, _ = BD.board_parts(project, circuit)
    place = {name: BD.Placement(pl.x, pl.y, pl.rot, False)}
    cur, k_out = name, 1
    seen = {name}
    while cur != last:
        bp = parts[cur]
        node = nodes[cur][k_out]
        p = place[cur].world((bp.pins[k_out].x, bp.pins[k_out].y))
        d = BD.rot_pt(bp.pins[k_out].d, place[cur].rot)
        nxt = next(((n, k) for n, ns in nodes.items() if n not in seen and n in parts
                    for k, m in enumerate(ns) if m == node), None)
        if nxt is None:
            return False, {}, []
        n, k = nxt
        q = _attach(parts[n], k, p, d)
        if q is None:
            return False, {}, []
        place[n] = q
        seen.add(n)
        cur, k_out = n, 1 - k
    bp = parts[last]
    d = BD.rot_pt(bp.pins[1].d, place[last].rot)
    if abs(d[0] - want[0]) > 1e-9 or abs(d[1] - want[1]) > 1e-9:
        return False, {}, []
    # automatic junctions elsewhere whose point moved keep their place on the board
    note = []
    for j in CK.netlist(circuit.components, circuit.wires, circuit.settings.get(CK.AUTO, "True") != "False")[3]:
        old = old_junctions.get(tuple(sorted(j.arms)))
        if old and old != j.name and old in board.placements and j.name not in place:
            place[j.name] = board.placements[old]
    return True, place, note
