"""Points of a boundary or port that belong to its object (integration line, U vector).

They are given in the coordinates of the object as it was created: the object's orientation (coordinate
system) and its Move, Rotate, Mirror and Scale operations are applied to them, so the line follows the
object wherever it is moved. ``object_matrix`` is the affine map from those coordinates to global ones,
built the same way as the geometry kernel builds the object."""
from __future__ import annotations

import math
import re

import numpy as np

from . import coordsys

# assignment properties holding points that follow their object (and the lines of port modes 2, 3, ...:
# mode_line_key)
POINT_PROPS = ("IntegrationLine", "UVector")


def mode_line_key(mode: int) -> str:
    """Property holding the integration line of port mode ``mode`` (1-based): IntegrationLine for the first
    mode (as in older files and for lumped ports), IntegrationLine2, IntegrationLine3, ... for the others."""
    return "IntegrationLine" if mode <= 1 else f"IntegrationLine{mode}"


def point_keys(props: dict) -> list[str]:
    """The keys of props that hold points following the object."""
    return [k for k in props if k in POINT_PROPS or (k.startswith("IntegrationLine") and k[15:].isdigit())]
TRANSFORMS = ("Move", "Rotate", "Mirror", "Scale")
_AXIS = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}


def _translate(v) -> np.ndarray:
    M = np.eye(4)
    M[:3, 3] = v
    return M


def _about(c, L: np.ndarray) -> np.ndarray:
    """Linear map L acting about the point c."""
    M = np.eye(4)
    M[:3, :3] = L
    c = np.asarray(c, float)
    M[:3, 3] = c - L @ c
    return M


def _rotation(axis, angle: float) -> np.ndarray:
    k = np.asarray(axis, float)
    k = k / np.linalg.norm(k)
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + math.sin(angle) * K + (1 - math.cos(angle)) * (K @ K)


def rotation_axis(design, p: dict, ev) -> tuple[np.ndarray, np.ndarray]:
    """Global centre (m) and axis direction of a Rotate / Sweep Around Axis command: Axis and Center are
    given in the command's coordinate system (Global when not set)."""
    O, R = coordsys.frame(design, p.get("CoordinateSystem", coordsys.GLOBAL) or coordsys.GLOBAL, ev)
    c = O + R @ np.asarray(ev.point(p.get("Center", "0,0,0") or "0,0,0"), float)
    return c, R @ np.asarray(_AXIS[p.get("Axis", "Z")], float)


def command_matrix(cmd, ev, design=None) -> np.ndarray | None:
    """Affine map of one Move / Rotate / Mirror / Scale command (None for other commands)."""
    p = cmd.props
    if cmd.kind == "Move":
        return _translate(ev.vector(p["Vector"]))
    if cmd.kind == "Rotate":
        c, ax = rotation_axis(design, p, ev)
        return _about(c, _rotation(ax, ev.angle(p["Angle"])))
    if cmd.kind == "Mirror":
        n = np.asarray(ev.vector(p["Normal"]), float)
        n = n / (np.linalg.norm(n) + 1e-300)
        return _about(ev.point(p["Base"]), np.eye(3) - 2 * np.outer(n, n))
    if cmd.kind == "Scale":
        return _about(ev.point(p.get("Center", "0,0,0") or "0,0,0"), ev.value(p["Factor"]) * np.eye(3))
    return None


def object_matrix(design, obj, ev) -> np.ndarray:
    """Affine 4x4 map from the coordinates of the object as created to its place in the model."""
    M = np.eye(4)
    if obj.orientation and obj.orientation != coordsys.GLOBAL and obj.history[0].kind not in ("Import", "CreateRegion"):
        O, R = coordsys.frame(design, obj.orientation, ev)
        M = coordsys.matrix(O, R)
    for cmd in obj.history[1:]:
        if cmd.suppressed or cmd.kind not in TRANSFORMS:
            continue
        M = command_matrix(cmd, ev, design) @ M
    return M


def has_transform(obj) -> bool:
    """True when the object is moved away from where it was created (cheap, no evaluation)."""
    if obj.orientation and obj.orientation != coordsys.GLOBAL and obj.history[0].kind not in ("Import", "CreateRegion"):
        return True
    return any(c.kind in TRANSFORMS and not c.suppressed for c in obj.history[1:])


def owner(design, a):
    """The object the points of an assignment belong to: its first face or object."""
    names = [f.obj for f in a.faces] + list(a.objects) + [e.obj for e in a.edges]
    for n in names:
        if design.has_obj(n):
            return design.obj(n)
    return None


def assignment_matrix(design, a, ev) -> np.ndarray:
    o = owner(design, a)
    return np.eye(4) if o is None or not has_transform(o) else object_matrix(design, o, ev)


def _apply(M: np.ndarray, pts) -> list[np.ndarray]:
    return [M[:3, :3] @ np.asarray(p, float) + M[:3, 3] for p in pts]


def global_points(design, a, key: str, ev) -> list[np.ndarray]:
    """Points of property ``key`` of assignment ``a`` in global coordinates (metres)."""
    text = a.props.get(key, "").strip()
    if not text:
        return []
    return _apply(assignment_matrix(design, a, ev), ev.points(text))


def _fmt(x: float) -> str:
    s = f"{x:.10g}"
    return "0" if s == "-0" else s


def to_object_text(design, a, pts, ev, fmt=None) -> str:
    """Property text of global points (metres) in the coordinates of the assignment's object, in model units.

    ``fmt`` formats one coordinate already in model units (default: up to 10 significant digits)."""
    fmt = fmt or _fmt
    from .expr import clean_point
    M = np.linalg.inv(assignment_matrix(design, a, ev))
    s = ev.unit_scale
    # the transformation adds float noise to coordinates that are 0 (#688)
    return ";".join(",".join(fmt(x / s) for x in clean_point(p, design.units)) for p in _apply(M, pts))


def to_object_coords(design, a, text: str, ev) -> str:
    """Global points given as text turned into the coordinates of the assignment's object. The text stays as
    it is (expressions included) while the object is not moved."""
    o = owner(design, a)
    if not text.strip() or o is None or not has_transform(o):
        return text
    return to_object_text(design, a, ev.points(text), ev)


# primitives whose position and size the integration lines on them follow: (size property along x, y, z)
_SIZED = {"CreateBox": ("XSize", "YSize", "ZSize"), "CreateRectangle": ("XSize", "YSize", "ZSize")}
_NUMBER = re.compile(r"\s*[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?\s*([A-Za-z]+)?\s*")
_SIMPLE = re.compile(r"[A-Za-z_$][A-Za-z_0-9]*|\d+\.?\d*([eE][-+]?\d+)?")


def _is_number(text: str) -> bool:
    """A plain number, optionally with a unit (``1.5``, ``0.8mm``): no variables."""
    return bool(_NUMBER.fullmatch(str(text)))


def _term(text: str) -> str:
    text = text.strip()
    return text if _SIMPLE.fullmatch(text) else f"({text})"


def _axis_text(ev, pos: str, size: str | None, t: float) -> str:
    """Coordinate ``pos + t * size`` as an expression, written as simply as possible."""
    if size is None or t == 0:
        return pos.strip()
    part = _term(size) if t == 1 else f"{t:.6g}*{_term(size)}"
    p = pos.strip()
    return part if p in ("0", "0.0") else f"{p} + {part}"


def _primitive_axes(o):
    """(Position components, size text per axis or None) of the primitive the object is created from, None for
    other objects."""
    from . import schema
    from .expr import split_list
    cmd = o.history[0] if o.history else None
    if cmd is None or cmd.kind not in _SIZED:
        return None
    p = schema.upgrade_props(cmd.kind, dict(cmd.props))
    pos = split_list(p.get("Position", "0,0,0") or "0,0,0")
    if len(pos) != 3:
        return None
    sizes = [str(p.get(k, "1") or "1") for k in _SIZED[cmd.kind]]
    if cmd.kind == "CreateRectangle":
        sizes["XYZ".index(str(p.get("Axis", "Z")))] = None      # the normal of the sheet has no size
    return pos, sizes


def anchor_points(design, a, text: str, ev) -> str:
    """Points of assignment ``a`` (object coordinates, as stored) written relative to the rectangle or box its
    object is created from: each coordinate as Position + fraction * Size of that primitive, so that the points
    stay on the same spot of the sheet when its position or size changes with a variable (a port at the end of a
    line whose length is a variable). Only plain numbers are turned into expressions, and only when all points lie
    on the primitive and the primitive depends on variables along that axis; otherwise the text is returned as it
    is."""
    o = owner(design, a)
    parts = [p for p in str(text).split(";") if p.strip()]
    if o is None or not parts:
        return text
    from .expr import split_list
    coords = [split_list(p) for p in parts]
    if any(len(c) != 3 or not all(_is_number(x) for x in c) for c in coords):
        return text                       # expressions given by the user (or already anchored) stay
    axes = _primitive_axes(o)
    if axes is None:
        return text
    pos, sizes = axes
    try:
        pts = ev.points(text)
        p0 = [ev.length(x) for x in pos]
        s0 = [ev.length(s) if s is not None else 0.0 for s in sizes]
    except Exception:  # noqa: BLE001 - an object that cannot be evaluated keeps its points
        return text
    ext = max(max(abs(s) for s in s0), 1e-12)
    out, changed = [], False
    for P, C in zip(pts, coords):
        row = []
        for i in range(3):
            v, s = P[i], s0[i]
            if sizes[i] is not None and abs(s) > 1e-12:
                t = (v - p0[i]) / s
                if t < -1e-6 or t > 1 + 1e-6:
                    return text           # not on the primitive: nothing to follow
                t = min(max(float(f"{t:.6g}"), 0.0), 1.0)
                size = sizes[i]
            elif abs(v - p0[i]) <= 1e-6 * ext:
                t, size = 0.0, None
            else:
                return text               # off the plane of the sheet
            if _is_number(pos[i]) and (size is None or _is_number(size)):
                row.append(C[i])          # nothing variable along this axis
                continue
            e = _axis_text(ev, pos[i], size, t)
            try:
                ok = abs(ev.length(e) - v) <= max(1e-9, 1e-5 * abs(s))
            except Exception:  # noqa: BLE001
                ok = False
            if ok:                        # (mixed units in the expressions: keep the number)
                changed = True
            row.append(e if ok else C[i])
        out.append(",".join(row))
    return ";".join(out) if changed else text


def attach_points(design, a, text: str, ev) -> str:
    """Global points picked in the model (text) as stored on assignment ``a``: in the coordinates of its object
    (to_object_coords) and anchored to the sheet or box it is created from (anchor_points)."""
    return anchor_points(design, a, to_object_coords(design, a, text, ev), ev)


def line_keys(props: dict) -> list[str]:
    """The integration lines of all modes among the keys of props."""
    return [k for k in point_keys(props) if k.startswith("IntegrationLine")]


def anchor_lines(design, ev) -> None:
    """Integration lines stored as plain numbers (older files, lines from scripts) anchored to their sheet, so that
    they follow it from now on (anchor_points)."""
    for a in design.boundaries + design.excitations:
        for key in line_keys(a.props):
            try:
                a.props[key] = anchor_points(design, a, a.props.get(key, ""), ev)
            except Exception:  # noqa: BLE001 - a line that cannot be anchored stays as it is
                pass


def migrate_global_points(design, ev) -> list[str]:
    """Older files stored the points in global coordinates: turn them into the coordinates of their object.
    Returns messages for points that could not be converted."""
    msgs = []
    for a in design.boundaries + design.excitations:
        for key in point_keys(a.props):
            text = a.props.get(key, "")
            if not text.strip():
                continue
            try:
                a.props[key] = to_object_coords(design, a, text, ev)
            except Exception as e:  # noqa: BLE001
                msgs.append(f"{a.name}: {key} kept as it is ({e})")
    return msgs
