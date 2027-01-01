"""Geometry kernel on top of the gmsh OpenCASCADE interface.

The same builder is used by the GUI (for display and picking) and by the solver
process (inside EMerge's gmsh model), so face indices mean the same thing in both.
"""
from __future__ import annotations

import collections
import hashlib
from pathlib import Path
import json
import math
import os
from dataclasses import dataclass, field, replace
from typing import Callable

import gmsh
import numpy as np

from ..model.design import Design, GeoObject, Command
from ..model import schema
from ..model.arcs import angular_arc, arc_center
from ..model.expr import Evaluator, ExprError

occ = None  # set lazily to gmsh.model.occ


class GeometryError(RuntimeError):
    pass


def ensure_gmsh(model_name: str = "hertzon") -> None:
    if not gmsh.isInitialized():
        gmsh.initialize(interruptible=False)
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setNumber("General.Verbosity", 1)
    try:
        gmsh.model.setCurrent(model_name)
    except Exception:  # noqa: BLE001
        gmsh.model.add(model_name)


def _occ():
    return gmsh.model.occ


AXIS_VEC = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}
# in-plane (u, v) directions for sheets with a given normal axis
AXIS_UV = {"Z": ((1, 0, 0), (0, 1, 0)), "X": ((0, 1, 0), (0, 0, 1)), "Y": ((0, 0, 1), (1, 0, 0))}


def _orient_from_z(dimtags, axis: str, center) -> None:
    """Rotate geometry built along +Z so that it is aligned with ``axis`` about ``center``."""
    cx, cy, cz = center
    if axis == "X":
        _occ().rotate(dimtags, cx, cy, cz, 0, 1, 0, math.pi / 2)
    elif axis == "Y":
        _occ().rotate(dimtags, cx, cy, cz, 1, 0, 0, -math.pi / 2)


def _polygon_surface(pts: list[tuple[float, float, float]]) -> list[tuple[int, int]]:
    o = _occ()
    ptags = [o.addPoint(*p) for p in pts]
    ltags = [o.addLine(ptags[i], ptags[(i + 1) % len(ptags)]) for i in range(len(ptags))]
    loop = o.addCurveLoop(ltags)
    return [(2, o.addPlaneSurface([loop]))]


def _curve_loops(curves: list[int]) -> list[list[int]]:
    """Order the curves of a line object into closed chains, the largest (outer boundary) first.

    A united line object keeps its curves in the order of the boolean result, not along the outline; the
    curve loop needs them end to end. Further closed chains are holes of the largest one."""
    def ends(c):
        bnd = gmsh.model.getBoundary([(1, c)], combined=False, oriented=False)
        pts = [np.asarray(gmsh.model.getValue(0, abs(t), []), float) for _, t in bnd]
        return (pts[0], pts[-1]) if pts else None
    info = {c: ends(c) for c in curves}
    size = max((float(np.abs(q).max()) for e in info.values() if e for q in e), default=1.0)
    tol = 1e-7 * max(size, 1e-30)
    same = lambda a, b: float(np.linalg.norm(a - b)) <= tol   # noqa: E731
    left, chains = list(curves), []
    while left:
        c = left.pop(0)
        chain = [c]
        if info[c] is not None and not same(*info[c]):
            start, end = info[c]
            while not same(start, end):
                nxt = next((k for k in left if info[k] is not None and (same(info[k][0], end) or same(info[k][1], end))), None)
                if nxt is None:
                    raise GeometryError("The lines do not form a closed loop")
                left.remove(nxt)
                chain.append(nxt)
                end = info[nxt][1] if same(info[nxt][0], end) else info[nxt][0]
        chains.append(chain)

    def extent(chain):
        lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
        for c in chain:
            lo = np.minimum(lo, gmsh.model.getBoundingBox(1, c)[:3])
            hi = np.maximum(hi, gmsh.model.getBoundingBox(1, c)[3:])
        return float(np.linalg.norm(hi - lo))
    return sorted(chains, key=extent, reverse=True)


def _segment_types(spec: str, n: int) -> list[tuple[str, int, list[str]]]:
    """'Line,Arc,Spline:4,AngularArc:90:XY' -> [(kind, number of points incl. shared start, extra arguments)].

    AngularArc (center point arc) uses start, center and end point; its arguments are the sweep angle
    (unitless = degrees, counter-clockwise about the plane normal) and the plane (XY, YZ or ZX, default XY)."""
    out = []
    for tok in (spec or "").split(","):
        tok = tok.strip()
        if not tok:
            continue
        kind, *args = tok.split(":")
        kind = {"line": "Line", "arc": "Arc", "3 point arc": "Arc", "spline": "Spline", "angulararc": "AngularArc",
                "center point arc": "AngularArc", "centerarc": "AngularArc"}.get(kind.strip().lower(), "Line")
        if kind == "AngularArc":
            out.append((kind, 3, [a.strip() for a in args]))
            continue
        default = {"Line": 2, "Arc": 3, "Spline": 3}[kind]
        try:
            num = int(args[0]) if args and args[0].strip() else default
        except ValueError:
            num = default
        out.append((kind, max(2, num), []))
    return out


def _reversed_types(spec: str, n: int) -> str:
    """Segment types of the same curve through n points run backwards."""
    out, i = [], 0
    for kind, cnt, args in _segment_types(spec, n):
        if i >= n - 1:
            break
        i += cnt - 1
        if kind == "AngularArc":
            out.append(":".join([kind, f"-({args[0]})" if args and args[0] else "0", *args[1:]]))
        else:
            out.append(f"Spline:{cnt}" if kind == "Spline" else kind)
    return ",".join((["Line"] * max(0, n - 1 - i) + out[::-1]))


def polygon_crossing(pts) -> tuple[int, int] | None:
    """The first pair of edges (i, j) of the closed polygon through pts (edge i runs from point i to point i + 1)
    that cross or touch although they are not neighbours, else None. A covered polyline whose outline crosses
    itself has no inside: OpenCASCADE does not reject it but can loop for a very long time on its face (the
    mesher and the window hang), so it is caught here with a clear message instead."""
    q = np.asarray(pts, float)
    if len(q) >= 3 and np.allclose(q[-1], q[0]):
        q = q[:-1]
    n = len(q)
    if n < 4:
        return None
    # into the plane of the polygon (best fit), 2D coordinates
    c = q - q.mean(axis=0)
    _, s, vt = np.linalg.svd(c, full_matrices=False)
    size = float(np.ptp(q, axis=0).max())
    if size <= 0 or s[1] <= 1e-12 * size:
        return None
    p = c @ vt[:2].T
    a, b = p, np.roll(p, -1, axis=0)
    d = b - a
    tol = 1e-9 * size

    def cross(u, v):
        return u[..., 0] * v[..., 1] - u[..., 1] * v[..., 0]
    for i in range(n - 2):
        js = np.arange(i + 2, n if i > 0 else n - 1)     # not the neighbours i - 1 and i + 1
        if not len(js):
            continue
        aj, dj = a[js], d[js]
        o1 = cross(d[i], aj - a[i])
        o2 = cross(d[i], aj + dj - a[i])
        o3 = cross(dj, a[i] - aj)
        o4 = cross(dj, b[i] - aj)
        li, lj = np.linalg.norm(d[i]), np.linalg.norm(dj, axis=1)
        # orientations scaled to distances; a crossing has the ends of each edge on both sides of the other
        s1, s2 = o1 / max(li, 1e-300), o2 / max(li, 1e-300)
        s3, s4 = o3 / np.maximum(lj, 1e-300), o4 / np.maximum(lj, 1e-300)
        hit = (s1 * s2 <= tol * tol) & (s3 * s4 <= tol * tol)
        col = (np.abs(s1) <= tol) & (np.abs(s2) <= tol)
        # their extents must overlap as well: edges almost in line pass the test above however far apart they are
        t0 = (aj - a[i]) @ d[i] / max(li * li, 1e-300)
        t1 = (aj + dj - a[i]) @ d[i] / max(li * li, 1e-300)
        e = tol / max(li, 1e-300)
        hit = (hit | col) & (np.maximum(t0, t1) >= -e) & (np.minimum(t0, t1) <= 1 + e)
        k = np.flatnonzero(hit)
        if len(k):
            return i, int(js[k[0]])
    return None


def _collinear(a, b, c) -> bool:
    a, b, c = (np.asarray(x, float) for x in (a, b, c))
    L = max(np.linalg.norm(c - a), np.linalg.norm(b - a), 1e-30)
    return np.linalg.norm(np.cross(b - a, c - a)) < 1e-9 * L * L


def _axis_in_cs(p: dict, ev: Evaluator, ctx, kind: str):
    """Global centre and axis of Rotate / Sweep Around Axis (given in the command's coordinate system)."""
    from ..model import objframe
    try:
        c, ax = objframe.rotation_axis(ctx.design, p, ev)
    except (KeyError, ValueError) as e:
        raise GeometryError(f"{kind}: coordinate system: {e}") from e
    return [float(x) for x in c], [float(x) for x in ax]


def _axis_frame(loc: np.ndarray, axis: str) -> np.ndarray:
    """Points given in a local frame with +Z = axis -> global coordinates (same convention as _orient_from_z)."""
    x, y, z = loc[:, 0], loc[:, 1], loc[:, 2]
    if axis == "X":
        return np.c_[z, y, -x]
    if axis == "Y":
        return np.c_[x, z, -y]
    return loc.copy()


def _path_pieces(P: list, bend: float) -> list[tuple]:
    """Polyline through P with every corner rounded by radius ``bend``:
    [("line", a, b) | ("arc", a, centre, b, axis, angle)]."""
    Q = [np.asarray(P[0], float)]
    for q in P[1:]:
        q = np.asarray(q, float)
        if np.linalg.norm(q - Q[-1]) > 1e-9 * max(bend, 1e-12):
            Q.append(q)
    P = Q
    if len(P) < 2:
        raise GeometryError("Sweep path is degenerate")
    seg_len = [float(np.linalg.norm(P[i + 1] - P[i])) for i in range(len(P) - 1)]
    out, cur = [], P[0]
    for i in range(1, len(P) - 1):
        u1 = (P[i] - P[i - 1]) / seg_len[i - 1]
        u2 = (P[i + 1] - P[i]) / seg_len[i]
        half = math.acos(float(np.clip(-u1 @ u2, -1, 1))) / 2
        if half > math.pi / 2 - 1e-6:       # straight on: no corner
            continue
        tan_h = math.tan(half)
        R = min(bend, 0.45 * min(seg_len[i - 1], seg_len[i]) * tan_h)
        t = R / tan_h
        a1, a2 = P[i] - u1 * t, P[i] + u2 * t
        bis = (-u1 + u2)
        bis = bis / np.linalg.norm(bis)
        ctr = P[i] + bis * R / math.sin(half)
        axis = np.cross(a1 - ctr, a2 - ctr)
        axis = axis / np.linalg.norm(axis)
        out.append(("line", cur, a1))
        out.append(("arc", a1, ctr, a2, axis, math.pi - 2 * half))
        cur = a2
    out.append(("line", cur, P[-1]))
    return [x for x in out if x[0] == "arc" or np.linalg.norm(x[2] - x[1]) > 1e-12]


def _sweep_pieces(prof: list, pieces: list) -> list[tuple[int, int]]:
    """Sweep a profile along lines and arcs by extruding / revolving it piece by piece (exact cylinders and
    tori, unlike a BSpline pipe), then unite the pieces."""
    o = _occ()
    dim = max(d for d, _ in prof)
    cur = [d for d in prof if d[0] == dim]
    bodies = []
    for pc in pieces:
        if pc[0] == "line":
            ex = o.extrude(cur, *(pc[2] - pc[1]))
        else:
            _, a, c, b, axis, ang = pc
            ex = o.revolve(cur, *c, *axis, ang)
        top = []
        for i, d in enumerate(ex):
            if d[0] == dim + 1:
                bodies.append(d)
                if i > 0 and ex[i - 1][0] == dim:
                    top.append(ex[i - 1])
        cur = top
    o.remove([d for d in prof if d[0] == dim], recursive=True)
    if len(bodies) == 1:
        return bodies
    out, _ = o.fuse(bodies[:1], bodies[1:])
    return [d for d in out if d[0] == dim + 1]


def _round_wire(pts: list, r: float) -> list[tuple[int, int]]:
    """Round wire of radius r along straight segments whose corners are rounded (bondwires)."""
    o = _occ()
    P = [np.asarray(q, float) for q in pts]
    pieces = _path_pieces(P, 3 * r)
    tng = pieces[0][2] - pieces[0][1] if pieces[0][0] == "line" else np.cross(pieces[0][4], pieces[0][1] - pieces[0][2])
    circ = o.addCircle(*P[0], r, zAxis=list(tng / np.linalg.norm(tng)))
    disk = o.addPlaneSurface([o.addCurveLoop([circ])])
    return _sweep_pieces([(2, disk)], pieces)


def _sweep_along(dt: list, path: list, trihedron: str) -> list[tuple[int, int]]:
    """Sweep Along Path. A polyline path gets its corners rounded so the swept body stays valid."""
    o = _occ()
    o.synchronize()
    curves = [t for d, t in path if d == 1]
    types = {gmsh.model.getType(1, c) for c in curves}
    dim = max(d for d, _ in dt)
    prof = [d for d in dt if d[0] == dim]
    if types <= {"Line"}:
        # ordered vertices of the polyline
        pts = []
        for c in curves:
            vs = gmsh.model.getBoundary([(1, c)], oriented=True)
            ends = [np.asarray(gmsh.model.getValue(0, abs(t), []), float) for _, t in vs]
            if not pts:
                pts += ends
            else:
                pts.append(ends[1] if np.allclose(ends[0], pts[-1]) else ends[0])
        bx = _bbox(prof)
        size = max(bx[3] - bx[0], bx[4] - bx[1], bx[5] - bx[2])
        res = _sweep_pieces(prof, _path_pieces(pts, 0.75 * size))
    else:
        if dim == 2:
            _check_profile_crosses(prof, curves)
        out = o.addPipe(prof, o.addWire(curves), trihedron or "DiscreteTrihedron")
        res = [d for d in out if d[0] == dim + 1]
        o.remove(prof, recursive=True)      # the pipe is a copy, the profile would stay as a loose sheet
    o.remove(path, recursive=True)
    if not res:
        raise GeometryError("Sweep along path failed")
    return res


def _check_profile_crosses(prof: list, curves: list[int]) -> None:
    """A sheet lying along the path gives a degenerate OCC pipe whose display mesh never finishes.
    Such a profile (e.g. a circle drawn in XY at a helix along Z) is turned perpendicular to the path
    and moved to the path start, so the sweep is what the user meant."""
    o = _occ()
    n = _face_normal(prof)
    c = curves[0]
    lo, _ = gmsh.model.getParametrizationBounds(1, c)
    t = np.asarray(gmsh.model.getDerivative(1, c, [lo[0]]), float)
    t /= np.linalg.norm(t) + 1e-300
    if abs(float(n @ t)) >= 0.5:
        return
    start = np.asarray(gmsh.model.getValue(1, c, [lo[0]]), float)
    cen = np.asarray(o.getCenterOfMass(*prof[0]), float)
    ax = np.cross(n, t)
    s_ = np.linalg.norm(ax)
    if s_ > 1e-12:
        ang = math.atan2(s_, float(n @ t))
        o.rotate(prof, *cen, *(ax / s_), ang)
    o.translate(prof, *(start - cen))
    o.synchronize()


def _pipe(wire: int, path: np.ndarray, radius: float) -> list[tuple[int, int]]:
    """Solid round wire of ``radius`` swept along the curve ``wire`` (Sweep Along Path)."""
    o = _occ()
    o.synchronize()
    try:
        lo, _ = gmsh.model.getParametrizationBounds(1, wire)
        tng = np.asarray(gmsh.model.getDerivative(1, wire, [lo[0]]), float)[:3]
        start = np.asarray(gmsh.model.getValue(1, wire, [lo[0]]), float)[:3]
    except Exception:  # noqa: BLE001
        tng, start = path[1] - path[0], path[0]
    circ = o.addCircle(*start, radius, zAxis=list(tng / np.linalg.norm(tng)))
    disk = o.addPlaneSurface([o.addCurveLoop([circ])])
    w = o.addWire([wire])
    out = o.addPipe([(2, disk)], w, "DiscreteTrihedron")
    # the pipe is a copy: the profile disk and the path stayed behind as loose entities, and a loose
    # face in the solver model has no tetrahedra on either side (KeyError when the mesh is read)
    o.remove([(2, disk), (1, wire)], recursive=True)
    return [d for d in out if d[0] == 3]


# optional callable(fraction, text) for long geometry builds (STL import progress dialog)
PROGRESS = None


def _faceted_solid(V: np.ndarray, faces: list[list[int]]) -> list[tuple[int, int]]:
    """Closed polyhedron from vertices and planar faces (segmented cone / sphere)."""
    o = _occ()
    pt = [o.addPoint(*map(float, v)) for v in V]
    lines: dict[tuple[int, int], int] = {}

    def line(a, b):
        k = (min(a, b), max(a, b))
        if k not in lines:
            lines[k] = o.addLine(pt[k[0]], pt[k[1]])
        return lines[k] if a < b else -lines[k]
    surfs = []
    for k, f in enumerate(faces):
        loop = o.addCurveLoop([line(f[i], f[(i + 1) % len(f)]) for i in range(len(f))])
        surfs.append(o.addPlaneSurface([loop]))
        if PROGRESS is not None and k % 250 == 0:
            PROGRESS(k / len(faces), f"Building faces {k}/{len(faces)}")
    if PROGRESS is not None:
        PROGRESS(1.0, "Sewing the solid ...")
    sl = o.addSurfaceLoop(surfs)
    return [(3, o.addVolume([sl]))]


def sphere_polyhedron(n: int):
    """Unit sphere polyhedron with n corners spread evenly (no poles): exact Platonic solids for
    4/6/12, otherwise a Fibonacci point set; faces are the triangles of the convex hull."""
    from scipy.spatial import ConvexHull
    if n == 4:
        V = np.array([[1, 1, 1], [1, -1, -1], [-1, 1, -1], [-1, -1, 1]], float) / np.sqrt(3)
    elif n == 6:
        V = np.vstack([np.eye(3), -np.eye(3)])
    elif n == 12:
        g = (1 + 5 ** 0.5) / 2
        V = np.array([[0, s1, s2 * g] for s1 in (1, -1) for s2 in (1, -1)], float)
        V = np.vstack([V, np.roll(V, 1, 1), np.roll(V, 2, 1)])
        V /= np.linalg.norm(V[0])
    else:
        i = np.arange(n) + 0.5
        z = 1 - 2 * i / n
        t = np.pi * (1 + 5 ** 0.5) * i
        s = np.sqrt(1 - z * z)
        V = np.stack([s * np.cos(t), s * np.sin(t), z], 1)
    faces = []
    for f in ConvexHull(V).simplices:
        a, b, c = V[f]
        faces.append(list(f) if np.dot(np.cross(b - a, c - a), a + b + c) > 0 else [f[0], f[2], f[1]])
    return V, faces


def _frame_of(axis: str):
    u, v = (np.asarray(a, float) for a in AXIS_UV[axis])
    return u, v, np.asarray(AXIS_VEC[axis], float)


def _regular_polygon(center, start, n: int, axis: str) -> list[tuple[float, float, float]]:
    c = np.asarray(center, float)
    s = np.asarray(start, float) - c
    a = np.asarray(AXIS_VEC[axis])
    s = s - a * (s @ a)
    if np.linalg.norm(s) < 1e-15:
        raise GeometryError("Start position must not coincide with the center")
    pts = []
    for i in range(n):
        ang = 2 * math.pi * i / n
        # Rodrigues rotation of s about a
        r = s * math.cos(ang) + np.cross(a, s) * math.sin(ang) + a * (a @ s) * (1 - math.cos(ang))
        pts.append(tuple(c + r))
    return pts


@dataclass
class BuildContext:
    design: Design
    ev: Evaluator
    imports: dict[str, list[tuple[int, int]]] = field(default_factory=dict)
    built: dict[str, list[tuple[int, int]]] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    warnings: dict[str, str] = field(default_factory=dict)     # built, but probably not as meant
    stack: list[str] = field(default_factory=list)
    seam_turn: float = 0.0              # cylinders and cones are turned by this about their axis (_build_meshable)
    import_uses: collections.Counter | None = None     # Imports per (file, simplify, body), see _only_user
    booleans: set[str] = field(default_factory=set)    # objects with boolean tools, and those tools


EQUATION_MODES = ("Cartesian", "Cylindrical", "Y = f(X)")


def equation_curve_points(p: dict, ev: Evaluator) -> np.ndarray:
    """Points of an equation based curve at NumOfPointsOnCurve equal steps of the parameter from tStart to
    tEnd (metres). The parameter is called t (also _t, which always works, even when a design variable is named t).
    Cartesian: X(t), Y(t), Z(t). Cylindrical: r(t), phi(t), z(t) in the three function fields (phi in
    radians, or with deg). Y = f(X): the parameter is X itself (model units), Y and Z are functions of it.
    The functions may use design variables and units; plain numbers are model units."""
    t0, t1 = ev.value(p.get("tStart", "0")), ev.value(p.get("tEnd", "1"))
    n = ev.integer(p.get("NumOfPointsOnCurve", "60") or "60")
    if n < 2:
        raise GeometryError("The equation curve needs at least two points")
    if not t1 != t0:
        raise GeometryError("The start and end of the parameter must differ")
    mode = p.get("CoordinateSystem", "Cartesian") or "Cartesian"
    if mode not in EQUATION_MODES:
        raise GeometryError(f"Unknown coordinate system '{mode}' of the equation curve")
    funcs = [str(p.get(f"{c}tFunction", "0") or "0") for c in "XYZ"]
    out = []
    for t in np.linspace(t0, t1, n):
        v = {**ev.variables, "_t": repr(float(t))}
        v.setdefault("t", repr(float(t)))
        e = Evaluator(v, ev.model_unit, ev._scale)
        try:
            if mode == "Cylindrical":
                r, z = e.length(funcs[0]), e.length(funcs[2])
                phi = e.angle(funcs[1]) if _has_unit(funcs[1]) else e.value(funcs[1])   # plain: radians
                out.append([r * math.cos(phi), r * math.sin(phi), z])
            elif mode == "Y = f(X)":
                out.append([float(t) * e.unit_scale, e.length(funcs[1]), e.length(funcs[2])])
            else:
                out.append([e.length(f) for f in funcs])
        except ExprError as err:
            raise GeometryError(f"Equation curve at t = {t:.6g}: {err}") from err
    P3 = np.asarray(out, float)
    if not np.all(np.isfinite(P3)):
        raise GeometryError("The equation curve has points that are not finite numbers")
    return P3


def _has_unit(text: str) -> bool:
    from ..model.expr import _strip_units
    return _strip_units(text)[1]


def _create(cmd: Command, ctx: BuildContext) -> list[tuple[int, int]]:
    ev, p, o = ctx.ev, cmd.props, _occ()
    k = cmd.kind
    if k == "CreateBox":
        x, y, z = ev.point(p["Position"])
        dx, dy, dz = ev.length(p["XSize"]), ev.length(p["YSize"]), ev.length(p["ZSize"])
        if min(abs(dx), abs(dy), abs(dz)) <= 0:
            raise GeometryError("Box sizes must be non-zero")
        x, dx = (x + dx, -dx) if dx < 0 else (x, dx)
        y, dy = (y + dy, -dy) if dy < 0 else (y, dy)
        z, dz = (z + dz, -dz) if dz < 0 else (z, dz)
        return [(3, o.addBox(x, y, z, dx, dy, dz))]
    if k in ("CreateCylinder", "CreateCone"):
        c = ev.point(p["CenterPosition"])
        h = ev.length(p["Height"])
        ax = np.asarray(AXIS_VEC[p["Axis"]]) * h
        if k == "CreateCylinder":
            r = ev.length(p["Radius"])
            nseg = ev.integer(p.get("NumberOfSegments", "0") or "0")
            if r <= 0 or h == 0:
                raise GeometryError("Radius and height must be non-zero")
            if nseg >= 3:
                start = np.asarray(c) + np.asarray(AXIS_UV[p["Axis"]][0]) * r
                surf = _polygon_surface(_regular_polygon(c, start, nseg, p["Axis"]))
                out = o.extrude(surf, *ax)
                return [d for d in out if d[0] == 3]
            dt = [(3, o.addCylinder(*c, *ax, r))]
            if ctx.seam_turn:
                o.rotate(dt, *c, *ax, ctx.seam_turn)
            return dt
        r1, r2 = ev.length(p["LowerRadius"]), ev.length(p["UpperRadius"])
        if r1 < 0 or r2 < 0 or (r1 == 0 and r2 == 0) or h == 0:
            raise GeometryError("Invalid cone dimensions")
        nseg = ev.integer(p.get("NumberOfSegments", "0") or "0")
        if nseg >= 3:
            u, v, _ = _frame_of(p["Axis"])
            c0 = np.asarray(c, float)
            ang = 2 * np.pi * np.arange(nseg) / nseg
            ring = lambda r, z0: [c0 + z0 + r * (np.cos(a) * u + np.sin(a) * v) for a in ang]  # noqa: E731
            V, faces = [], []
            if r1 > 0:
                V += ring(r1, 0)
            else:
                V.append(c0)
            n0 = len(V)
            if r2 > 0:
                V += ring(r2, ax)
            else:
                V.append(c0 + ax)
            for i in range(nseg):
                j = (i + 1) % nseg
                a = [i, j] if r1 > 0 else [0]
                b = [n0 + j, n0 + i] if r2 > 0 else [n0]
                faces.append(a + b)
            if r1 > 0:
                faces.append(list(range(nseg))[::-1])
            if r2 > 0:
                faces.append(list(range(n0, n0 + nseg)))
            return _faceted_solid(np.array(V), faces)
        # OpenCASCADE refuses a cone with equal radii (within its tolerance), which is a cylinder
        dt = [(3, o.addCylinder(*c, *ax, r1) if abs(r1 - r2) <= 1e-7 else o.addCone(*c, *ax, r1, r2))]
        if ctx.seam_turn:
            o.rotate(dt, *c, *ax, ctx.seam_turn)
        return dt
    if k == "CreateSphere":
        r = ev.length(p["Radius"])
        if r <= 0:
            raise GeometryError("Radius must be positive")
        nv = ev.integer(p.get("NumberOfVertices", "0") or "0")
        nseg = ev.integer(p.get("NumberOfSegments", "0") or "0")
        # old projects without NumberOfVertices: same corner count as the former UV sphere. Once the
        # property exists (the dialog only offers that one), 0 means the true sphere.
        if "NumberOfVertices" not in p and nseg >= 3:
            nv = nseg * (max(2, nseg // 2) - 1) + 2
        if nv > 0:
            if nv < 4:
                raise GeometryError("A faceted sphere needs at least 4 vertices (tetrahedron)")
            V, faces = sphere_polyhedron(nv)
            V = np.asarray(ev.point(p["CenterPosition"]), float) + r * V
            return _faceted_solid(np.array(V), faces)
        return [(3, o.addSphere(*ev.point(p["CenterPosition"]), r))]
    if k == "CreateTorus":
        c = ev.point(p["CenterPosition"])
        return [(3, o.addTorus(*c, ev.length(p["MajorRadius"]), ev.length(p["MinorRadius"]),
                               zAxis=list(AXIS_VEC[p["Axis"]])))]
    if k == "CreateRegularPolyhedron":
        c = ev.point(p["CenterPosition"])
        pts = _regular_polygon(c, ev.point(p["StartPosition"]), max(3, ev.integer(p["NumberOfSides"])), p["Axis"])
        surf = _polygon_surface(pts)
        ax = np.asarray(AXIS_VEC[p["Axis"]]) * ev.length(p["Height"])
        return [d for d in o.extrude(surf, *ax) if d[0] == 3]
    if k == "CreateRectangle":
        x0 = np.asarray(ev.point(p["Position"]))
        u, v = (np.asarray(a, float) for a in AXIS_UV[p["Axis"]])
        sa, sb = schema.RECT_SIZES[p["Axis"]]
        p = schema.upgrade_props(k, dict(p))
        w, h = ev.length(p.get(sa, "1")), ev.length(p.get(sb, "1"))
        if w == 0 or h == 0:
            raise GeometryError("Rectangle sizes must be non-zero")
        return _polygon_surface([tuple(x0), tuple(x0 + u * w), tuple(x0 + u * w + v * h), tuple(x0 + v * h)])
    if k in ("CreateCircle", "CreateEllipse"):
        c = ev.point(p["CenterPosition"])
        if k == "CreateCircle":
            r1 = r2 = ev.length(p["Radius"])
            nseg = ev.integer(p.get("NumberOfSegments", "0") or "0")
            if nseg >= 3:
                start = np.asarray(c) + np.asarray(AXIS_UV[p["Axis"]][0]) * r1
                return _polygon_surface(_regular_polygon(c, start, nseg, p["Axis"]))
        else:
            r1 = ev.length(p["MajorRadius"])
            r2 = r1 * ev.value(p["Ratio"])
            if r2 > r1:
                r1, r2 = r2, r1
        if r1 <= 0 or r2 <= 0:
            raise GeometryError("Radius must be positive")
        dt = [(2, o.addDisk(*c, r1, r2))]
        _orient_from_z(dt, p["Axis"], c)
        return dt
    if k == "CreateRegularPolygon":
        c = ev.point(p["CenterPosition"])
        return _polygon_surface(_regular_polygon(c, ev.point(p["StartPosition"]),
                                                 max(3, ev.integer(p["NumberOfSides"])), p["Axis"]))
    if k == "CreatePolyline":
        pts = ev.points(p["Points"])
        if len(pts) < 2:
            raise GeometryError("A polyline needs at least two points")
        closed = p.get("Closed") == "True"
        def chain(pts, types, closed):
            """Curves through the points, and whether the last point is the first one again."""
            ptags = [o.addPoint(*q) for q in pts]
            n = len(ptags)
            ends_on_start = n > 2 and np.allclose(pts[-1], pts[0])
            if ends_on_start:   # curved closing segment: the last point is the start point
                o.remove([(0, ptags[-1])])
                ptags[-1] = ptags[0]
            segs = []
            i = 0
            # segment types: Line (2 points), 3 Point Arc (3), Spline (n points), Center Point Arc (start, center,
            # end); points are shared
            for kind, cnt, args in _segment_types(types, n):
                j = min(n - 1, i + cnt - 1)
                if j <= i:
                    break
                if kind == "AngularArc" and j - i == 2:
                    # AngularArc: the angle decides the end point, the stored end point is only a copy of it
                    ang = ev.angle(args[0]) if args and args[0] else 0.0
                    plane = args[1] if len(args) > 1 else "XY"
                    arc = angular_arc(pts[i], pts[i + 1], ang, plane)
                    ctr = arc_center(pts[i], pts[i + 1], plane)
                    tol = 1e-9 * max(np.abs(arc).max(), 1e-30)
                    if abs(ang) < 1e-12 or np.linalg.norm(arc[0] - ctr) < tol:
                        raise GeometryError("A center point arc needs a start point off its center and an angle")
                    if not np.allclose(arc[-1], pts[j], rtol=0, atol=tol):
                        ptags[j] = o.addPoint(*arc[-1])
                        pts[j] = tuple(arc[-1])
                        if j == n - 1:
                            ends_on_start = np.allclose(arc[-1], pts[0], rtol=0, atol=tol)
                            if ends_on_start:
                                ptags[j] = ptags[0]
                    c = o.addPoint(*ctr)
                    tags = [ptags[i]] + [o.addPoint(*q) for q in arc[1:-1]] + [ptags[j]]
                    segs += [o.addCircleArc(p0, c, p1) for p0, p1 in zip(tags, tags[1:])]
                elif kind == "Arc" and j - i == 2:
                    if _collinear(pts[i], pts[i + 1], pts[j]):
                        segs.append(o.addLine(ptags[i], ptags[j]))
                    else:
                        segs.append(o.addCircleArc(ptags[i], ptags[i + 1], ptags[j], center=False))
                elif kind == "Spline" and j - i >= 2:
                    segs.append(o.addSpline(ptags[i:j + 1]))
                else:
                    segs += [o.addLine(ptags[q], ptags[q + 1]) for q in range(i, j)]
                i = j
            if i < n - 1:
                segs += [o.addLine(ptags[q], ptags[q + 1]) for q in range(i, n - 1)]
            if closed and not ends_on_start:
                segs.append(o.addLine(ptags[-1], ptags[0]))
            return segs, ends_on_start

        n = len(pts)
        segs, ends_on_start = chain(pts, p.get("SegmentTypes", ""), closed)
        if closed and p.get("Covered") == "True":
            straight = all(kind == "Line" for kind, _, _ in _segment_types(p.get("SegmentTypes", ""), n))
            hit = polygon_crossing(pts) if straight and n <= 20000 else None
            if hit is not None:
                m = len(pts) - 1 if ends_on_start else len(pts)
                raw = [t.strip() for t in p["Points"].split(";") if t.strip()]
                i, j = hit

                def edge(k):     # with the points as entered (design units)
                    return f"from {raw[k]} to {raw[(k + 1) % m]}" if len(raw) == len(pts) else \
                        f"from point {k + 1} to point {(k + 1) % m + 1}"
                raise GeometryError(f"The outline crosses itself: the edge {edge(i)} meets the edge {edge(j)}. "
                                    "A covered polyline must be a simple polygon; move the points so that no "
                                    "edges cross or touch, or split it into several polylines and unite them")
            loops = [o.addCurveLoop(segs)]

            def newell(q):   # normal of a planar loop (its direction gives the orientation)
                q = np.asarray(q, float)
                return np.cross(q, np.roll(q, -1, axis=0)).sum(axis=0)
            n_out = newell(pts)
            hole_types = (p.get("HoleSegmentTypes") or "").split("|")
            for h, text in enumerate((p.get("Holes") or "").split("|")):
                hp = ev.points(text) if text.strip() else []
                types = hole_types[h] if h < len(hole_types) else ""
                curved = any(kind != "Line" for kind, _, _ in _segment_types(types, len(hp)))
                if not curved and len(hp) >= 3 and np.allclose(hp[-1], hp[0]):
                    hp = hp[:-1]
                if len(hp) < 3:
                    if text.strip():
                        raise GeometryError("A hole of a polyline needs at least three points")
                    continue
                if float(np.dot(newell(hp), n_out)) < 0:   # OCC takes the holes with the outer orientation
                    hp = hp[::-1]
                    types = _reversed_types(types, len(hp)) if curved else ""
                loops.append(o.addCurveLoop(chain(hp, types if curved else "", True)[0]))
            return [(2, o.addPlaneSurface(loops))]
        return [(1, s) for s in segs]
    if k == "CreateBondwire":
        # bondwire, JEDEC 4-point profile: up by H1, over at the top, down to the end pad
        a = np.asarray(ev.point(p["StartPosition"]), float)
        b = np.asarray(ev.point(p["EndPosition"]), float)
        h1 = ev.length(p["H1"])
        h2 = ev.length(p["H2"])
        d = ev.length(p["Diameter"])
        hor = b - a
        hor[2] = 0.0
        L = float(np.linalg.norm(hor))
        if L <= 0 or d <= 0:
            raise GeometryError("Bondwire needs distinct end points and a positive diameter")
        u = hor / L
        top = max(a[2] + h1, b[2] + h2)
        up = np.array([0, 0, top - a[2]])
        pts = [a, a + up, a + u * L * 0.125 + up, b]
        if p.get("Type", "JEDEC 4-Point") == "JEDEC 5-Point":
            pts = [pts[0], pts[1], pts[2], b - u * L * 0.25 + np.array([0, 0, (top - b[2]) * 0.6]), b]
        pts = [np.asarray(q, float) for q in pts]
        # straight segments with the bends rounded (tangent continuous path for the sweep)
        return _round_wire(pts, d / 2)
    if k == "CreateHelix":
        c = np.asarray(ev.point(p["CenterPosition"]), float)
        r = ev.length(p["Radius"])
        pitch = ev.length(p["Pitch"])
        turns = ev.value(p["Turns"])
        wr = ev.length(p.get("WireRadius", "0") or "0")
        if r <= 0 or turns <= 0:
            raise GeometryError("Radius and turns must be positive")
        sgn = 1.0 if p.get("RightHanded", "True") == "True" else -1.0
        nseg = ev.integer(p.get("NumberOfSegmentsPerTurn", "0") or "0")
        if nseg >= 3:
            # segmented helix: straight segments, nseg per turn
            m = max(1, int(math.ceil(turns * nseg)))
            t = np.linspace(0, 2 * math.pi * turns, m + 1)
        else:
            m = max(32, int(math.ceil(turns * 64)))
            t = np.linspace(0, 2 * math.pi * turns, m + 1)
        loc = np.c_[r * np.cos(sgn * t), r * np.sin(sgn * t), pitch * t / (2 * math.pi)]
        P3 = _axis_frame(loc, p["Axis"]) + c
        if nseg >= 3 and wr > 0:
            # one pipe along the polyline with slightly rounded corners (piecewise fusing is far slower)
            pieces = _path_pieces(list(P3), 1.5 * wr)
            curves = []
            last = o.addPoint(*pieces[0][1])    # consecutive pieces share their end points
            for pc in pieces:
                end = o.addPoint(*(pc[2] if pc[0] == "line" else pc[3]))
                if pc[0] == "line":
                    curves.append(o.addLine(last, end))
                else:
                    curves.append(o.addCircleArc(last, o.addPoint(*pc[2]), end))
                last = end
            tng = P3[1] - P3[0]
            circ = o.addCircle(*P3[0], wr, zAxis=list(tng / np.linalg.norm(tng)))
            disk = o.addPlaneSurface([o.addCurveLoop([circ])])
            try:
                out = o.addPipe([(2, disk)], o.addWire(curves), "DiscreteTrihedron")
                o.remove([(2, disk)] + [(1, c_) for c_ in curves], recursive=True)
                return [d for d in out if d[0] == 3]
            except Exception:  # noqa: BLE001
                # OCC cannot pipe some many-corner paths: the smooth curve through the corners is
                # within a fraction of the wire radius of the segmented one
                o.remove([(2, disk)], recursive=True)
                o.remove([(1, c_) for c_ in curves], recursive=True)
        if nseg >= 3 and wr <= 0:
            pts = [o.addPoint(*q) for q in P3]
            lines = [(1, o.addLine(pts[i], pts[i + 1])) for i in range(len(pts) - 1)]
            return lines
        wire = o.addSpline([o.addPoint(*q) for q in P3])
        if wr <= 0:
            return [(1, wire)]
        return _pipe(wire, P3, wr)
    if k == "CreateEquationCurve":
        P3 = equation_curve_points(p, ev)
        closed = p.get("Closed", "False") == "True"
        if np.linalg.norm(P3[-1] - P3[0]) <= 1e-9 * max(1.0, float(np.abs(P3).max())):
            P3, closed = P3[:-1], True          # the curve comes back to its start: closed on its own
        if len(P3) < 2:
            raise GeometryError("The equation curve needs at least two distinct points")
        tags = [o.addPoint(*q) for q in P3]
        if p.get("CurveType", "Spline") == "Polyline" or len(P3) == 2:
            ends = tags + tags[:1] if closed else tags
            curves = [o.addLine(a, b) for a, b in zip(ends, ends[1:])]
        else:
            curves = [o.addSpline(tags + tags[:1] if closed else tags)]
        if closed and p.get("Covered", "False") == "True":
            return [(2, o.addPlaneSurface([o.addCurveLoop(curves)]))]
        return [(1, c_) for c_ in curves]
    if k == "CreateSpiral":
        c = np.asarray(ev.point(p["CenterPosition"]), float)
        r0 = ev.length(p["InnerRadius"])
        pitch = ev.length(p["Pitch"])
        turns = ev.value(p["Turns"])
        w = ev.length(p.get("Width", "0") or "0")
        if turns <= 0 or pitch <= 0:
            raise GeometryError("Pitch and turns must be positive")
        if w >= pitch:
            raise GeometryError("Width must be smaller than the pitch")
        sgn = 1.0 if p.get("RightHanded", "True") == "True" else -1.0
        m = max(16, int(math.ceil(turns * 32)))
        t = np.linspace(0, 2 * math.pi * turns, m + 1)

        def curve(dr):
            rr = r0 + pitch * t / (2 * math.pi) + dr
            if np.any(rr <= 0):
                raise GeometryError("Inner radius too small for the width")
            return _axis_frame(np.c_[rr * np.cos(sgn * t), rr * np.sin(sgn * t), 0 * t], p["Axis"]) + c
        if w <= 0:
            return [(1, o.addSpline([o.addPoint(*q) for q in curve(0.0)]))]
        a, b = curve(-w / 2), curve(w / 2)
        pa = [o.addPoint(*q) for q in a]
        pb = [o.addPoint(*q) for q in b]
        loop = o.addCurveLoop([o.addSpline(pa), o.addLine(pa[-1], pb[-1]), o.addSpline(pb[::-1]),
                               o.addLine(pb[0], pa[0])])
        return [(2, o.addPlaneSurface([loop]))]
    if k == "Import":
        path = p["File"]
        simp = int(float(p.get("Simplify", "0") or 0))
        key = (path, simp)
        if key not in ctx.imports:
            try:
                if path.lower().endswith(".stl"):
                    out = import_stl(path, ev.unit_scale, simplify=simp)
                else:
                    out = import_cad(path, ev.unit_scale, ev.enlarged)
            except Exception as e:  # noqa: BLE001
                raise GeometryError(f"Cannot import '{path}': {e}") from e
            ctx.imports[key] = out
        bodies = ctx.imports[key]
        idx = ev.integer(p.get("Body", "0") or "0")
        if idx >= len(bodies):
            raise GeometryError(f"Body {idx} not found in '{path}' ({len(bodies)} bodies)")
        # An Import that shares its body with another one, or whose object takes part in a boolean, gets its own
        # copy of the body read from the file (#685): a Subtract that consumes its tool would otherwise take that
        # body with it, and a later Import of the same body (the <tool>_tool copy of a Subtract from two objects)
        # would be copied from nothing. Every other Import takes the body as it is (#753): the bodies read from the
        # files and not taken are removed at the end of the build, and OpenCASCADE's removal takes time that grows
        # with the square of their number (minutes for a CAD design of a few hundred parts, in every solve).
        if not _only_user(path, simp, idx, ctx):
            return [o.copy([bodies[idx]])[0]]
        body, bodies[idx] = bodies[idx], None
        return [body]
    raise GeometryError(f"Unknown create command {k}")


def _only_user(path: str, simplify: int, idx: int, ctx: BuildContext) -> bool:
    """Whether the object being built is the only one that needs this body of this file, and is built once: no
    other Import of the design names it, and the object neither has boolean tools (a seam in the way builds it a
    second time, _build_meshable) nor is the tool of another object."""
    if not ctx.stack:
        return False
    if ctx.import_uses is None:
        ctx.import_uses, ctx.booleans = collections.Counter(), set()
        for o in ctx.design.objects:
            for c in o.history:
                if c.kind == "Import":
                    try:
                        body = ctx.ev.integer(c.props.get("Body", "0") or "0")
                        ctx.import_uses[c.props.get("File", ""), int(float(c.props.get("Simplify", "0") or 0)), body] += 1
                    except (ExprError, ValueError):
                        pass                    # that object reports its own error when it is built
                tools = [t.strip() for t in c.props.get("Tools", "").split(",") if t.strip()]
                if tools:
                    ctx.booleans.update([o.name, *tools])
    return ctx.import_uses[path, simplify, idx] == 1 and ctx.stack[-1] not in ctx.booleans


# the unit of the coordinates of a model for OpenCASCADE, by Evaluator.enlarged: an enlarged model is in millimetres
CAD_UNITS = {1.0: "M", 1000.0: "MM"}


def import_cad(path: str, unit_scale: float, enlarged: float = 1.0) -> list[tuple[int, int]]:
    """STEP/IGES/BREP bodies in metres (the model is built in SI units). STEP and IGES carry their
    length unit, OpenCASCADE converts it; BREP has none and is read in model units (as STL).
    unit_scale, enlarged: those of the Evaluator. An enlarged model (integrated optics) is read in millimetres at once,
    in metres a layer of less than 0.1 um lost its thickness.

    STEP and IGES are translated once and kept as BREP (~/.hertzon/cad_cache, keyed by path, size and
    modification time): translating a large assembly takes minutes, reading its BREP seconds, and the file is
    read again for every build (window, MCP, each simulation and optimization step)."""
    ext = Path(path).suffix.lower()
    if ext not in (".step", ".stp", ".iges", ".igs"):
        return _import_cad_file(path, ext, unit_scale)
    try:
        cache = _cad_cache_file(path, enlarged)
        if not cache.exists():
            _write_cad_cache(path, ext, cache, enlarged)
        return _read_brep_m(cache)
    except Exception:  # noqa: BLE001
        return _import_cad_file(path, ext, unit_scale, enlarged)    # no cache: read the file itself


def _cad_cache_file(path: str, enlarged: float = 1.0) -> Path:
    p = Path(path).resolve()
    st = p.stat()
    what = "v1" if enlarged == 1 else f"v1x{enlarged:g}"
    key = hashlib.sha1(f"{what}|{p}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:20]
    d = Path.home() / ".hertzon" / "cad_cache"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{p.stem}_{key}.brep"


def write_step(path: str, enlarged: float = 1.0) -> None:
    """Write the current gmsh model (coordinates in metres) as a STEP file. A STEP file states its unit
    (millimetres); without OCCTargetUnit = M the metre values were written as millimetres, 1000x too small.
    enlarged: 1000 for a model built by an evaluator with that Evaluator.enlarged, whose coordinates are millimetres."""
    old = gmsh.option.getString("Geometry.OCCTargetUnit")
    gmsh.option.setString("Geometry.OCCTargetUnit", CAD_UNITS[enlarged])
    try:
        gmsh.write(path)
    finally:
        gmsh.option.setString("Geometry.OCCTargetUnit", old)


def _read_brep_m(file: Path) -> list[tuple[int, int]]:
    """A BREP file whose coordinates are metres, read as they are."""
    old = gmsh.option.getString("Geometry.OCCTargetUnit")
    gmsh.option.setString("Geometry.OCCTargetUnit", "")
    try:
        return _occ().importShapes(str(file), highestDimOnly=True)
    finally:
        gmsh.option.setString("Geometry.OCCTargetUnit", old)


def _write_cad_cache(path: str, ext: str, cache: Path, enlarged: float = 1.0) -> None:
    """Translate the STEP/IGES file once in a scratch model (bodies in metres, in import order) and write it as
    BREP; the first import and every later one then read the same BREP, so the body order is the same."""
    cur = gmsh.model.getCurrent()
    gmsh.model.add("_hertzon_cad_cache")
    try:
        out = _import_cad_file(path, ext, 1.0, enlarged)
        _occ().synchronize()
        if not out:
            raise GeometryError(f"no bodies in '{path}'")
        tmp = cache.with_name(f"{cache.stem}.{os.getpid()}.tmp.brep")
        gmsh.write(str(tmp))
        tmp.replace(cache)
    finally:
        gmsh.model.remove()
        gmsh.model.setCurrent(cur)


def _import_cad_file(path: str, ext: str, unit_scale: float, enlarged: float = 1.0) -> list[tuple[int, int]]:
    old = gmsh.option.getString("Geometry.OCCTargetUnit")
    gmsh.option.setString("Geometry.OCCTargetUnit",
                          CAD_UNITS[enlarged] if ext in (".step", ".stp", ".iges", ".igs") else "")
    try:
        out = _occ().importShapes(path, highestDimOnly=True)
    finally:
        gmsh.option.setString("Geometry.OCCTargetUnit", old)
    if ext not in (".step", ".stp", ".iges", ".igs") and out and unit_scale != 1.0:
        _occ().dilate(out, 0, 0, 0, unit_scale, unit_scale, unit_scale)
    return out


def read_stl(path: str) -> tuple[np.ndarray, np.ndarray]:
    """Vertices (merged) and triangles of an ASCII or binary STL file."""
    data = open(path, "rb").read()
    n = int.from_bytes(data[80:84], "little") if len(data) >= 84 else -1
    if n >= 0 and len(data) == 84 + 50 * n:
        rec = np.frombuffer(data[84:], dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
        P = rec["v"].reshape(-1, 3).astype(float)
    else:
        txt = data.decode("latin-1")
        import re as _re
        nums = _re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", txt)
        if not nums:
            raise GeometryError("No triangles found in the STL file")
        P = np.array(nums, float)
    if len(P) % 3:
        raise GeometryError("Corrupt STL file")
    span = float(np.ptp(P, axis=0).max()) or 1.0
    key = np.round(P / (span * 1e-9)).astype(np.int64)
    _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    V = P[first]
    T = inv.reshape(-1, 3)
    T = T[(T[:, 0] != T[:, 1]) & (T[:, 1] != T[:, 2]) & (T[:, 0] != T[:, 2])]
    return V, T


def _stl_faces(V: np.ndarray, T: np.ndarray) -> list[list[int]]:
    """Merge edge-adjacent coplanar triangles into polygons (a CAD box becomes 6 faces, not 12 triangles).
    Regions whose boundary is not one simple loop keep their triangles."""
    nrm = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])
    nrm /= np.linalg.norm(nrm, axis=1, keepdims=True) + 1e-300
    dist = np.einsum("ij,ij->i", nrm, V[T[:, 0]])
    span = float(np.ptp(V, axis=0).max()) or 1.0
    parent = list(range(len(T)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    edge_tri: dict = {}
    for t, tri in enumerate(T):
        for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
            edge_tri.setdefault((min(a, b), max(a, b)), []).append(t)
    for ts in edge_tri.values():
        if len(ts) == 2:
            i, j = ts
            if nrm[i] @ nrm[j] > 1 - 1e-9 and abs(dist[i] - dist[j]) < 1e-7 * span:
                parent[find(i)] = find(j)
    groups: dict = {}
    for t in range(len(T)):
        groups.setdefault(find(t), []).append(t)
    faces = []
    for ts in groups.values():
        if len(ts) == 1:
            faces.append([int(x) for x in T[ts[0]]])
            continue
        cnt: dict = {}
        for t in ts:
            tri = T[t]
            for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
                k = (min(a, b), max(a, b))
                cnt[k] = cnt.get(k, 0) + 1
        nxt = {}
        ok = True
        for t in ts:
            tri = T[t]
            for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
                if cnt[(min(a, b), max(a, b))] == 1:
                    if a in nxt:
                        ok = False
                    nxt[a] = b
        loop = []
        if ok and nxt:
            start = next(iter(nxt))
            cur = start
            while True:
                loop.append(int(cur))
                cur = nxt[cur]
                if cur == start or len(loop) > len(nxt):
                    break
            ok = len(loop) == len(nxt)
        if ok:
            faces.append(loop)
        else:
            faces += [[int(x) for x in T[t]] for t in ts]
    return faces


def simplify_stl(V: np.ndarray, T: np.ndarray, target: int) -> tuple[np.ndarray, np.ndarray]:
    """Shape-preserving decimation (quadric error metric, fast-simplification, MIT): coplanar and
    nearly coplanar triangles are merged first, sharp features are kept."""
    import fast_simplification
    P, F = fast_simplification.simplify(np.asarray(V, float), np.asarray(T, np.int32), target_count=int(target))
    return np.asarray(P, float), np.asarray(F, np.int64)


def stl_deviation(V, T, V2, T2) -> float:
    """Largest distance of the original STL vertices from the simplified surface (same units)."""
    import pyvista as pv
    a = pv.PolyData(np.asarray(V, float), np.hstack([np.full((len(T), 1), 3), T]).ravel())
    b = pv.PolyData(np.asarray(V2, float), np.hstack([np.full((len(T2), 1), 3), T2]).ravel())
    return float(np.abs(a.compute_implicit_distance(b)["implicit_distance"]).max())


def _stl_cache_file(path: str, unit_scale: float, simplify: int = 0):
    """BREP cache of a converted STL (building thousands of planar faces is slow; reading BREP is fast)."""
    import hashlib
    from pathlib import Path
    p = Path(path).resolve()
    st = p.stat()
    key = hashlib.sha1(f"v1|{p}|{st.st_size}|{st.st_mtime_ns}|{unit_scale!r}|{simplify}".encode()).hexdigest()[:20]
    d = Path.home() / ".hertzon" / "stl_cache"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{p.stem}_{key}.brep"


def import_stl(path: str, unit_scale: float, count_only: bool = False, simplify: int = 0) -> list[tuple[int, int]]:
    """STL import (imports STL as faceted solids). Coordinates are in model units; each
    connected shell becomes one body. The converted solids are cached as BREP, so opening a project
    again (or re-importing the same file) only reads the cache."""
    if not count_only:
        try:
            cache = _stl_cache_file(path, unit_scale, simplify)
        except Exception:  # noqa: BLE001
            cache = None
        if cache is not None and cache.exists():
            if PROGRESS is not None:
                PROGRESS(0.5, "Reading cached STL geometry ...")
            out = gmsh.model.occ.importShapes(str(cache), highestDimOnly=True)
            return [(d, t) for d, t in out if d == 3]
        if cache is not None:
            cur = gmsh.model.getCurrent()
            gmsh.model.add("_hertzon_stl_cache")
            try:
                _import_stl_build(path, unit_scale, simplify=simplify)
                gmsh.model.occ.synchronize()
                tmp = cache.with_suffix(".tmp.brep")
                gmsh.write(str(tmp))
                tmp.replace(cache)
            finally:
                gmsh.model.remove()
                gmsh.model.setCurrent(cur)
            out = gmsh.model.occ.importShapes(str(cache), highestDimOnly=True)
            return [(d, t) for d, t in out if d == 3]
    return _import_stl_build(path, unit_scale, count_only, simplify)


def _import_stl_build(path: str, unit_scale: float, count_only: bool = False,
                      simplify: int = 0) -> list[tuple[int, int]]:
    V, T = read_stl(path)
    if simplify and 0 < simplify < len(T):
        if PROGRESS is not None:
            PROGRESS(0.001, f"Simplifying {len(T)} -> {simplify} triangles ...")
        V, T = simplify_stl(V, T, simplify)
    if len(T) > 40000:
        raise GeometryError(f"STL has {len(T)} triangles; more than 40000 are too many for a CAD solid. "
                            "Decimate it first (e.g. MeshLab / Blender).")
    V = V * unit_scale
    # connected components over shared vertices
    parent = list(range(len(V)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for a, b, c in T:
        ra, rb, rc = find(a), find(b), find(c)
        parent[rb] = ra
        parent[find(rc)] = ra
    comp: dict = {}
    for t, tri in enumerate(T):
        comp.setdefault(find(tri[0]), []).append(t)
    if count_only:
        return [(3, 0)] * len(comp)
    out = []
    for ts in comp.values():
        Tc = T[ts]
        used = np.unique(Tc)
        remap = np.full(len(V), -1)
        remap[used] = np.arange(len(used))
        Vc, Tc = V[used], remap[Tc]
        faces = _stl_faces(Vc, Tc)
        edges: dict = {}
        for tri in Tc:
            for x, y in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
                k = (min(x, y), max(x, y))
                edges[k] = edges.get(k, 0) + 1
        if any(c_ != 2 for c_ in edges.values()):
            raise GeometryError("STL shell is not closed (watertight); only closed shells can become solids")
        out += _faceted_solid(Vc, faces)
    return out


def _face_normal(dimtags) -> np.ndarray:
    gmsh.model.occ.synchronize()
    d, t = dimtags[0]
    lo, hi = gmsh.model.getParametrizationBounds(2, t)
    uv = [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2]
    n = np.asarray(gmsh.model.getNormal(t, uv))
    return n / (np.linalg.norm(n) + 1e-300)


def thicken_direction(normal, reverse: bool = False) -> np.ndarray:
    """Direction of Thicken sheet for a sheet normal: pointing to the positive side of the sheet's main axis
    (+Z for a sheet in XY), opposite with ``reverse``. The face normal itself follows the winding of the
    outline, i.e. how the sheet was drawn (a rectangle dragged to -X, a polyline drawn clockwise), so its
    sign is not used. Also used by the direction preview of the GUI."""
    n = np.asarray(normal, float)
    n = n / (np.linalg.norm(n) + 1e-300)
    main = int(np.flatnonzero(np.abs(n) > np.abs(n).max() - 1e-9)[0])   # first axis on a tie
    n = -n if n[main] < 0 else n
    return -n if reverse else n


def migrate_thicken_direction(design: Design, ev: Evaluator) -> list[str]:
    """Older files thickened along the face normal, whose sign follows how the sheet was drawn. Set Reverse
    direction where that normal pointed to the negative side, so these sheets keep their old shape. The
    sheets are built up to each Thicken sheet step in a separate gmsh model. Returns messages for steps that
    could not be checked (they keep the new default direction)."""
    from dataclasses import replace
    steps = [(obj, i) for obj in design.objects for i, c in enumerate(obj.history)
             if c.kind == "ThickenSheet" and c.props.get("BothSides") != "True"]
    if not steps:
        return []
    prev = gmsh.model.getCurrent() if gmsh.isInitialized() else None
    msgs = []
    for obj, i in steps:
        ensure_gmsh("hertzon-migrate")
        try:
            dt = _build_object(replace(obj, history=obj.history[:i]), BuildContext(design, ev))
            n = _face_normal(dt)
            obj.history[i].props["ReverseDirection"] = str(bool(thicken_direction(n) @ n < 0))
        except Exception as e:  # noqa: BLE001
            msgs.append(f"{obj.name}: Thicken sheet direction not checked ({e})")
        finally:
            gmsh.model.remove()
    if prev:
        gmsh.model.setCurrent(prev)
    return msgs


def _sheet_plane(part: list[tuple[int, int]]) -> tuple[np.ndarray, np.ndarray] | None:
    """Unit normal (with the face's orientation) and centre of a sheet made of one plane face, else None."""
    faces = [t for d, t in part if d == 2]
    if len(faces) != 1 or gmsh.model.getType(2, faces[0]) != "Plane":
        return None
    lo, hi = gmsh.model.getParametrizationBounds(2, faces[0])
    n = np.asarray(gmsh.model.getNormal(faces[0], [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2]), float)[:3]
    return n / (np.linalg.norm(n) or 1.0), np.asarray(gmsh.model.occ.getCenterOfMass(2, faces[0]), float)


def _circle_as_arcs(loop: list[int], other: list[int]) -> list[int] | None:
    """For a loft of a full circle (one closed curve) to a polygon of 2 to 64 curves: wires of circular arcs that
    end where the polygon's corners, seen from its centre, meet the circle, for each start corner and both senses
    (the caller keeps the largest loft). None otherwise."""
    if len(loop) != 1 or not 2 <= len(other) <= 64 or gmsh.model.getType(1, abs(loop[0])) not in ("Circle",
                                                                                                    "Ellipse"):
        return None
    o, c = _occ(), abs(loop[0])
    lo, hi = gmsh.model.getParametrizationBounds(1, c)
    P = np.asarray(gmsh.model.getValue(1, c, list(np.linspace(lo[0], hi[0], 9)[:8])), float).reshape(-1, 3)
    ctr = np.asarray(o.getCenterOfMass(1, c), float)
    rr = np.linalg.norm(P - ctr, axis=1)
    r = float(rr.mean())
    end = np.asarray(gmsh.model.getValue(1, c, [hi[0]]), float)
    if not r or np.ptp(rr) > 1e-6 * r or np.linalg.norm(P[0] - end) > 1e-6 * r:
        return None                                                     # an ellipse or an arc, not a full circle
    n = np.cross(P[1] - P[0], P[2] - P[0])
    n /= np.linalg.norm(n) or 1.0
    corners = []
    for t in other:
        for _, v in gmsh.model.getBoundary([(1, abs(t))], oriented=False):
            x = np.asarray(gmsh.model.getValue(0, abs(v), []), float)
            if not any(np.linalg.norm(x - y) < 1e-9 * (r or 1) for y in corners):
                corners.append(x)
    if len(corners) < 2:
        return None
    co = np.mean(corners, axis=0)
    e1 = (P[0] - ctr) / r
    e2 = np.cross(n, e1)
    ang = []
    for x in corners:
        d = x - co
        d -= (d @ n) * n
        if np.linalg.norm(d) > 1e-12:
            ang.append(float(np.arctan2(d @ e2, d @ e1)) % (2 * np.pi))
    ang = sorted(set(round(a, 12) for a in ang))
    full = []                                                           # arcs below 180 degrees
    for a, b in zip(ang, ang[1:] + [ang[0] + 2 * np.pi]):
        full.append(a)
        if b - a > np.pi - 1e-6:
            full.append((a + b) / 2)
    if len(full) < 2:
        return None
    centre = o.addPoint(*ctr)
    pts = [o.addPoint(*(ctr + r * (np.cos(a) * e1 + np.sin(a) * e2))) for a in full]
    # every start corner in both senses (the loft starts at the first point of each wire; only the right pair
    # is not twisted); for many corners only the two senses
    starts = range(len(pts)) if len(pts) <= 16 else [0]
    seqs = [pts[k:] + pts[:k] for k in starts]
    seqs += [s_[::-1] for s_ in seqs]
    return [o.addWire([o.addCircleArc(seq[i], centre, seq[(i + 1) % len(seq)]) for i in range(len(seq))])
            for seq in seqs]


def _sheet_cut_nothing(blank: list[tuple[int, int]], tools: dict[str, list[tuple[int, int]]],
                       ctx: BuildContext) -> str:
    """Why a Subtract left a sheet unchanged, for the sheets among the tools that lie parallel to it but off its
    plane (they cut nothing, #782); "" when no tool does (a tool beside the sheet is no mistake)."""
    o = _occ()
    try:
        n = _face_normal(blank)
        c = np.asarray(o.getCenterOfMass(*blank[0]), float)
    except Exception:  # noqa: BLE001
        return ""
    off = []
    for name, dts in tools.items():
        faces = [x for x in dts if x[0] == 2]
        if not faces:
            continue
        try:
            nt = _face_normal(faces[:1])
        except Exception:  # noqa: BLE001
            continue
        if abs(float(n @ nt)) < 1 - 1e-6:
            continue
        dist = abs(float((np.asarray(o.getCenterOfMass(*faces[0]), float) - c) @ n))
        if dist > 0:
            off.append(f"'{name}' lies {dist / ctx.ev.unit_scale:.4g} {ctx.design.units} off it")
    if not off:
        return ""
    return ("Subtract cut nothing from the sheet: a sheet only cuts a sheet in the same plane, and "
            + ", ".join(off) + ". Check the position and the coordinate system of the tool.")


def _apply(cmd: Command, dt: list[tuple[int, int]], ctx: BuildContext, owner: str) -> list[tuple[int, int]]:
    ev, p, o = ctx.ev, cmd.props, _occ()
    k = cmd.kind
    if k == "Move":
        o.translate(dt, *ev.vector(p["Vector"]))
        return dt
    if k == "Rotate":
        c, ax = _axis_in_cs(p, ev, ctx, k)
        o.rotate(dt, *c, *ax, ev.angle(p["Angle"]))
        return dt
    if k == "Mirror":
        b = np.asarray(ev.point(p["Base"]))
        n = np.asarray(ev.vector(p["Normal"]), float)
        n = n / (np.linalg.norm(n) + 1e-300)
        o.mirror(dt, n[0], n[1], n[2], float(-(n @ b)))
        return dt
    if k == "Scale":
        f = ev.value(p["Factor"])
        o.dilate(dt, *ev.point(p.get("Center", "0,0,0") or "0,0,0"), f, f, f)
        return dt
    if k in ("ThickenSheet", "SweepAlongVector", "SweepAroundAxis", "Cover"):
        dim = max(d for d, _ in dt)
        if k == "Cover":
            if dim != 1:
                return dt
            o.synchronize()
            faces = [(2, o.addPlaneSurface([o.addCurveLoop(c)])) for c in _curve_loops([t for d, t in dt if d == 1])]
            if len(faces) > 1:   # inner chains are holes (cut, so their drawing direction does not matter)
                faces, _ = o.cut(faces[:1], faces[1:])
            o.synchronize()
            return faces
        if k == "ThickenSheet":
            if dim != 2:
                raise GeometryError("Thicken sheet needs a sheet object")
            t = ev.length(p["Thickness"])
            n = thicken_direction(_face_normal(dt), p.get("ReverseDirection") == "True")
            if p.get("BothSides") == "True":
                o.translate(dt, *(-n * t))
                t *= 2
            out = o.extrude(dt, *(n * t))
        elif k == "SweepAlongVector":
            out = o.extrude(dt, *ev.vector(p["Vector"]))
        else:
            c, ax = _axis_in_cs(p, ev, ctx, k)
            ang = ev.angle(p["Angle"])
            ang = min(ang, 2 * math.pi)
            out = o.revolve(dt, *c, *ax, ang)
        res = [d for d in out if d[0] == dim + 1]
        o.remove([d for d in out if d[0] == dim and d not in res], recursive=True)
        return res
    if k in ("Unite", "Subtract", "Intersect"):
        tools: list[tuple[int, int]] = []
        by_name: dict[str, list[tuple[int, int]]] = {}
        for tname in [t.strip() for t in p.get("Tools", "").split(",") if t.strip()]:
            if not ctx.design.has_obj(tname):
                raise GeometryError(f"Tool object '{tname}' does not exist")
            by_name[tname] = _build_object(ctx.design.obj(tname), ctx)
            tools += by_name[tname]
        if not tools:
            return dt
        sheet = k == "Subtract" and bool(dt) and all(d == 2 for d, _ in dt)
        area0 = sum(o.getMass(d, t) for d, t in dt) if sheet else 0.0
        if k == "Unite":
            out, _ = o.fuse(dt, tools)
        elif k == "Subtract":
            # a sheet keeps its tools until it is known whether they cut anything (to tell why not)
            out, _ = o.cut(dt, tools, removeTool=not sheet)
            if sheet:
                if out and abs(sum(o.getMass(d, t) for d, t in out if d == 2) - area0) <= 1e-9 * area0:
                    note = _sheet_cut_nothing([x for x in out if x[0] == 2], by_name, ctx)
                    if note:
                        ctx.warnings[owner] = note
                o.remove([x for x in tools if x not in out], recursive=True)
        else:
            out, _ = o.intersect(dt, tools)
        top = max((d for d, _ in out), default=0)
        out = [d for d in out if d[0] == top]
        if not out:
            raise GeometryError(f"{k} produced an empty object")
        return out
    if k == "Split":
        # the plane lies in the coordinate system of the command (XY, YZ, XZ or Custom Base/Normal);
        # the kept half space is a slab on the chosen side that reaches over the whole object
        from ..model import coordsys
        try:
            O, R = coordsys.frame(ctx.design, p.get("CoordinateSystem", "Global") or "Global", ev)
        except (KeyError, ValueError) as e:
            raise GeometryError(f"Split: coordinate system: {e}") from e
        plane = p.get("Plane", "XY")
        if plane == "Custom":
            b = O + R @ np.asarray(ev.point(p.get("Base", "0,0,0") or "0,0,0"), float)
            n = R @ _plane_normal(p, ev)
        else:
            b, n = O, R[:, {"XY": 2, "YZ": 0, "XZ": 1}[plane]]
        if p.get("Keep", "Positive") != "Positive":
            n = -n
        xmin, ymin, zmin, xmax, ymax, zmax = _bbox(dt)
        lo, hi = np.array([xmin, ymin, zmin]), np.array([xmax, ymax, zmax])
        c = (lo + hi) / 2
        dist = (c - b) @ n
        size = 2 * (np.linalg.norm(hi - lo) + abs(dist)) + 1e-6
        disk = o.addDisk(*(c - n * dist), size, size, zAxis=list(n))
        half = o.extrude([(2, disk)], *(n * size))
        box = [d for d in half if d[0] == 3][0][1]
        out, _ = o.intersect(dt, [(3, box)])
        if not out:
            raise GeometryError("Split removed the whole object (it lies completely on the other side of the plane)")
        return out
    if k in ("SweepAlongPath", "Connect", "Imprint"):
        tools = _tools(p, ctx)
        if not tools:
            raise GeometryError(f"{k} needs a second object")
        if k == "SweepAlongPath":
            # the profile (this object) is swept along the path object, the path is consumed
            if not any(d == 1 for d, _ in tools):
                raise GeometryError("The path must be a line or polyline")
            return _sweep_along(dt, tools, p.get("Trihedron", "DiscreteTrihedron"))
        if k == "Connect":
            # Connect: loft between two sheets (-> solid) or two lines (-> sheet)
            o.synchronize()
            p1, p2 = _sheet_plane(dt), _sheet_plane(tools)
            flip = False
            if p1 and p2:
                # two plane faces whose normals point opposite ways along the loft (for example facing faces of
                # two solids, each normal pointing out) give a twisted loft: the second boundary runs backwards
                (n1, c1), (n2, c2) = p1, p2
                axis = c2 - c1 if np.linalg.norm(c2 - c1) > 1e-12 else n1
                flip = (n1 @ axis) * (n2 @ axis) < 0
            wires, loops = [], []
            for part in (dt, tools):
                dim = max(d for d, _ in part)
                if dim == 2 and flip and part is tools:
                    face = [t for d, t in part if d == 2][0]
                    loop = [int(t) for t in o.getCurveLoops(face)[1][0]]    # the outer boundary, in order
                    wires.append(o.addCurveLoop([-t for t in reversed(loop)]))
                    loops.append(loop)
                    continue
                if dim == 2:
                    bnd = gmsh.model.getBoundary([d for d in part if d[0] == 2], combined=True, oriented=True)
                    curves = [abs(t) for d, t in bnd]
                else:
                    curves = [t for d, t in part if d == 1]
                wires.append(o.addWire(curves))
                loops.append(curves)
            solid = max(d for d, _ in dt) == 2
            ruled = p.get("Ruled", "False") == "True"
            out = None
            for i in (0, 1):
                arcs = _circle_as_arcs(loops[i], loops[1 - i])
                if arcs:
                    # a circle against a polygon: the circle in as many arcs as the polygon has corners, else
                    # the loft pinches; of the starts and senses the one that gives the largest (untwisted) loft
                    best = None
                    for w in arcs:
                        ws = list(wires)
                        ws[i] = w
                        cand = o.addThruSections(ws, makeSolid=solid, makeRuled=ruled)
                        o.synchronize()
                        top = max(d for d, _ in cand)
                        size = sum(o.getMass(*d) for d in cand if d[0] == top)
                        if best is None or size > best[0]:
                            if best:
                                o.remove(best[1], recursive=True)
                            best = (size, cand)
                        else:
                            o.remove(cand, recursive=True)
                    out = best[1]
                    break
            if out is None:
                out = o.addThruSections(wires, makeSolid=solid, makeRuled=ruled)
            o.remove(dt + tools, recursive=True)
            top = max(d for d, _ in out)
            return [d for d in out if d[0] == top]
        # Imprint: the tool's intersection lines/faces are imprinted on the blank, the tool disappears
        out, mp = o.fragment(dt, tools)
        keep = [x for m in mp[:len(dt)] for x in m]
        drop = [x for m in mp[len(dt):] for x in m if x not in keep]
        if drop:
            o.remove(drop, recursive=True)
        top = max(d for d, _ in keep)
        # the blank keeps the pieces as one object: same material, faces split along the tool
        return [d for d in keep if d[0] == top]
    if k == "Chamfer":
        o.synchronize()
        d = ev.length(p["Distance"])
        if d <= 0:
            raise GeometryError("Chamfer distance must be positive")
        solid = any(dd == 3 for dd, _ in dt)
        vids = [int(e) for e in p.get("Vertices", "").split(",") if e.strip()]
        if vids:
            if solid:
                raise GeometryError("Vertices can be chamfered on sheets; select the edges of a solid")
            verts = object_vertices(dt)
            corners = {verts[i] for i in vids if 0 <= i < len(verts)}
            if not corners:
                raise GeometryError("No valid vertices selected for chamfer")
            return _fillet_sheet(dt, corners, d, "Chamfer")
        edges = object_edges(dt)
        faces = set(object_faces(dt))
        ids = [int(e) for e in p.get("Edges", "").split(",") if e.strip()]
        curves = [edges[i] for i in ids if 0 <= i < len(edges)]
        if not curves:
            raise GeometryError("No valid edges selected for chamfer")
        if not solid:
            return _fillet_sheet(dt, {abs(v) for c in curves
                                      for _, v in gmsh.model.getBoundary([(1, c)], oriented=False)}, d, "Chamfer")
        surfs = []
        for c in curves:
            adj = [s_ for s_ in gmsh.model.getAdjacencies(1, c)[0] if s_ in faces]
            if not adj:
                raise GeometryError("Edge has no face on this object")
            surfs.append(adj[0])
        try:
            out = o.chamfer([t for dd, t in dt if dd == 3], curves, surfs, [d])
        except Exception as e:  # noqa: BLE001
            raise GeometryError(f"Chamfer failed, the distance is probably too large for the selected edges ({e})")
        if not out:
            raise GeometryError("Chamfer failed, the distance is probably too large for the selected edges")
        return out
    if k in ("UncoverFaces", "KeepFaces", "SweepFacesAlongNormal"):
        o.synchronize()
        faces = object_faces(dt)
        ids = {int(e) for e in p.get("Faces", "").split(",") if e.strip()}
        sel = [faces[i] for i in sorted(ids) if 0 <= i < len(faces)]
        if not sel:
            raise GeometryError("No valid faces selected")
        if k == "SweepFacesAlongNormal":
            # extrude the faces along their normals and unite the result with the object
            dist = ev.length(p["Distance"])
            new = []
            for f in sel:
                cp = o.copy([(2, f)])
                o.synchronize()
                pc = gmsh.model.getParametrizationBounds(2, f)
                uv = [(pc[0][0] + pc[1][0]) / 2, (pc[0][1] + pc[1][1]) / 2]
                nrm = np.asarray(gmsh.model.getNormal(f, uv), float)
                ctr = np.asarray(gmsh.model.occ.getCenterOfMass(2, f))
                # outward: point the normal away from the body centre
                body = np.asarray(gmsh.model.occ.getCenterOfMass(*[d for d in dt if d[0] == 3][0]))
                if nrm @ (ctr - body) < 0:
                    nrm = -nrm
                ex = o.extrude(cp, *(nrm * dist))
                new += [d for d in ex if d[0] == 3]
            fused, _ = o.fuse([d for d in dt if d[0] == 3], new)
            return [d for d in fused if d[0] == 3]
        keep = sel if k == "KeepFaces" else [f for f in faces if f not in sel]
        cps = o.copy([(2, f) for f in keep])
        o.remove(dt, recursive=True)
        return cps
    if k == "KeepEdges":
        # Create Object From Edge: a copy of the selected edges (curves), the rest of the object is dropped
        o.synchronize()
        edges = object_edges(dt)
        ids = {int(e) for e in p.get("Edges", "").split(",") if e.strip()}
        sel = [edges[i] for i in sorted(ids) if 0 <= i < len(edges)]
        if not sel:
            raise GeometryError("No valid edges selected")
        cps = o.copy([(1, e) for e in sel])
        o.remove(dt, recursive=True)
        return cps
    if k == "KeepBody":
        idx = ev.integer(p.get("Body", "0") or "0")
        top = max(d for d, _ in dt)
        bodies = [d for d in dt if d[0] == top]
        if not 0 <= idx < len(bodies):
            raise GeometryError(f"Body {idx} does not exist ({len(bodies)} bodies)")
        o.remove([b for b in bodies if b != bodies[idx]], recursive=True)
        return [bodies[idx]]
    if k == "Section":
        # Section: cross section of the object with a plane -> sheet
        b = np.asarray(ev.point(p.get("Base", "0,0,0") or "0,0,0"), float)
        n = _plane_normal(p, ev)
        xmin, ymin, zmin, xmax, ymax, zmax = _bbox(dt)
        big = 4 * max(xmax - xmin, ymax - ymin, zmax - zmin, 1e-6)
        c = np.array([(xmin + xmax) / 2, (ymin + ymax) / 2, (zmin + zmax) / 2])
        c = c - n * ((c - b) @ n)
        disk = o.addDisk(*c, big, big, zAxis=list(n))
        if any(d[0] == 3 for d in dt):
            out, _ = o.intersect([d for d in dt if d[0] == 3], [(2, disk)])
            res = [d for d in out if d[0] == 2]
        else:
            res = _section_sheet([d for d in dt if d[0] == 2], (2, disk), b, n)
        if not res:
            raise GeometryError("The plane does not cut the object")
        return res
    if k == "Fillet":
        o.synchronize()
        r = ev.length(p["Radius"])
        if r <= 0:
            raise GeometryError("Fillet radius must be positive")
        solid = any(d == 3 for d, _ in dt)
        vids = [int(e) for e in p.get("Vertices", "").split(",") if e.strip()]
        if vids:
            if solid:
                raise GeometryError("Vertices can be filleted on sheets; select the edges of a solid")
            verts = object_vertices(dt)
            corners = {verts[i] for i in vids if 0 <= i < len(verts)}
            if not corners:
                raise GeometryError("No valid vertices selected for fillet")
            return _fillet_sheet(dt, corners, r)
        edges = object_edges(dt)
        ids = [int(e) for e in p.get("Edges", "").split(",") if e.strip()]
        curves = [edges[i] for i in ids if 0 <= i < len(edges)]
        if not curves:
            raise GeometryError("No valid edges selected for fillet")
        if not solid:
            # edges of a sheet (projects of 0.2.3): the corners at both ends of each edge
            return _fillet_sheet(dt, {abs(v) for c in curves
                                      for _, v in gmsh.model.getBoundary([(1, c)], oriented=False)}, r)
        try:
            out = o.fillet([t for d, t in dt if d == 3], curves, [r])
        except Exception as e:  # noqa: BLE001
            raise GeometryError(f"Fillet failed, the radius is probably too large for the selected edges ({e})")
        if not out:
            raise GeometryError("Fillet failed, the radius is probably too large for the selected edges")
        return out
    raise GeometryError(f"Unknown operation {k}")


def _fillet_sheet(dt: list[tuple[int, int]], corners: set[int], r: float,
                  kind: str = "Fillet") -> list[tuple[int, int]]:
    """Fillet (or Chamfer) of a planar sheet: rounds (or bevels) the corners (vertex tags). Each face is
    extruded to a temporary solid, its edges through those corners are filleted (chamfered) and the face in
    the original plane is kept."""
    o = _occ()
    what = "radius" if kind == "Fillet" else "distance"
    faces = [t for d, t in dt if d == 2]
    if not faces:
        raise GeometryError(f"{kind} needs a solid or a sheet")
    xmin, ymin, zmin, xmax, ymax, zmax = _bbox(dt)
    diag = max(math.dist((xmin, ymin, zmin), (xmax, ymax, zmax)), 1e-12)
    tol = 1e-6 * diag
    h = 0.1 * diag
    out: list[tuple[int, int]] = []
    done = []
    for f in faces:
        verts = {abs(v) for _, v in gmsh.model.getBoundary([(2, f)], oriented=False, recursive=True)}
        sel = [v for v in verts if v in corners]
        if not sel:
            out.append((2, f))
            continue
        lo, hi = gmsh.model.getParametrizationBounds(2, f)
        uv = [(lo[0] + (hi[0] - lo[0]) * s, lo[1] + (hi[1] - lo[1]) * t)
              for s in (0.25, 0.5, 0.75) for t in (0.25, 0.5, 0.75)]
        nrms = np.asarray(gmsh.model.getNormal(f, [x for p in uv for x in p]), float).reshape(-1, 3)
        n = nrms[4] / np.linalg.norm(nrms[4])
        if np.any(np.abs(nrms @ n) < 1 - 1e-6):
            raise GeometryError(f"{kind} of a sheet works only on flat sheets")
        tops = {v: np.asarray(gmsh.model.getValue(0, v, [])) for v in sel}
        cp = o.copy([(2, f)])
        ex = o.extrude(cp, *(n * h))
        vols = [d for d in ex if d[0] == 3]
        o.synchronize()
        edges = []
        vcurves = {abs(t) for fc in gmsh.model.getBoundary(vols, oriented=False)
                   for _, t in gmsh.model.getBoundary([fc], oriented=False)}
        for c in sorted(vcurves):
            ends = [np.asarray(gmsh.model.getValue(0, abs(v), []))
                    for _, v in gmsh.model.getBoundary([(1, c)], oriented=False)]
            if len(ends) != 2:
                continue
            for p0 in tops.values():
                if any(np.linalg.norm(a - p0) < tol and np.linalg.norm(b - p0 - n * h) < tol
                       for a, b in (ends, ends[::-1])):
                    edges.append(c)
        if len(edges) != len(sel):
            o.remove(vols, recursive=True)
            raise GeometryError(f"{kind} of a sheet: the selected corners were not found")
        try:
            if kind == "Fillet":
                filleted = o.fillet([t for _, t in vols], edges, [r])
            else:
                # each edge runs along the extrusion, so both its faces are side faces: equal distances
                side = [gmsh.model.getAdjacencies(1, c)[0][0] for c in edges]
                filleted = o.chamfer([t for _, t in vols], edges, side, [r])
        except Exception as e:  # noqa: BLE001
            o.remove(vols, recursive=True)
            raise GeometryError(f"{kind} failed, the {what} is probably too large for the selected corners ({e})")
        o.synchronize()
        p0 = np.asarray(o.getCenterOfMass(2, f))
        keep = []
        for _, s_ in gmsh.model.getBoundary(filleted, oriented=False):
            s_ = abs(s_)
            c = np.asarray(o.getCenterOfMass(2, s_))
            lo, hi = gmsh.model.getParametrizationBounds(2, s_)
            ns = np.asarray(gmsh.model.getNormal(s_, [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2]), float)
            if abs((c - p0) @ n) < tol and abs(ns @ n) > 1 - 1e-6:
                keep.append(s_)
        if len(keep) != 1:
            o.remove(filleted, recursive=True)
            raise GeometryError(f"{kind} of a sheet failed")
        new = o.copy([(2, keep[0])])
        o.remove(filleted, recursive=True)
        done.append((2, f))
        out += new
    if done:
        o.remove(done, recursive=True)
    return out


def _tools(p: dict, ctx: BuildContext) -> list[tuple[int, int]]:
    tools: list[tuple[int, int]] = []
    for tname in [t.strip() for t in p.get("Tools", "").split(",") if t.strip()]:
        if not ctx.design.has_obj(tname):
            raise GeometryError(f"Object '{tname}' does not exist")
        tools += _build_object(ctx.design.obj(tname), ctx)
    return tools


def _plane_normal(p: dict, ev) -> np.ndarray:
    n = np.asarray(ev.vector(p.get("Normal", "0,0,1") or "0,0,1"), float)
    if np.linalg.norm(n) < 1e-300:
        raise GeometryError("The plane normal must not be zero")
    return n / np.linalg.norm(n)


def _bbox(dt) -> tuple[float, float, float, float, float, float]:
    lo = np.full(3, np.inf)
    hi = np.full(3, -np.inf)
    for d, t in dt:
        b = _occ().getBoundingBox(d, t)
        lo = np.minimum(lo, b[:3])
        hi = np.maximum(hi, b[3:])
    return (*lo, *hi)  # type: ignore[return-value]


def _place(dt, O, R) -> None:
    """Moves dt from a coordinate system (origin O, axes R) to global. A rotation and a translation keep the
    exact surfaces (planes, cylinders ...); a general affine transform would turn them into B-splines, on
    which fillets and chamfers fail."""
    o = _occ()
    R = np.asarray(R, float)
    if abs(np.linalg.det(R) - 1) > 1e-9:
        from ..model import coordsys
        o.affineTransform(dt, list(coordsys.matrix(O, R)[:3, :].ravel()))
        return
    ang = math.acos(max(-1.0, min(1.0, (np.trace(R) - 1) / 2)))
    if ang > 1e-12:
        if math.pi - ang > 1e-6:
            axis = np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]])
        else:                                   # half turn: the axis from the symmetric part
            B = (R + np.eye(3)) / 2
            axis = B[:, int(np.argmax(np.diag(B)))]
        o.rotate(dt, 0, 0, 0, *(axis / np.linalg.norm(axis)), ang)
    if np.linalg.norm(O) > 0:
        o.translate(dt, *map(float, O))


def _build_object(obj: GeoObject, ctx: BuildContext) -> list[tuple[int, int]]:
    if obj.name in ctx.stack:
        raise GeometryError(f"Circular boolean reference through '{obj.name}'")
    ctx.stack.append(obj.name)
    try:
        dt = _create(obj.history[0], ctx)
        if obj.orientation and obj.orientation != "Global" and obj.history[0].kind not in ("Import", "CreateRegion"):
            # Orientation: the creation command is given in this coordinate system
            from ..model import coordsys
            O, R = coordsys.frame(ctx.design, obj.orientation, ctx.ev)
            _place(dt, O, R)
        for cmd in obj.history[1:]:
            if cmd.suppressed:
                continue
            dt = _apply(cmd, dt, ctx, obj.name)
        return dt
    finally:
        ctx.stack.pop()


# angles for a second try when the seam of a cylinder or cone is in the way (_build_meshable): no round numbers,
# so the turned seam does not run through another symmetric point
SEAM_TURNS = (math.radians(37), math.radians(73))


def _seam_split(curves: list[int]) -> bool:
    """Whether the seam (the curves on both sides of a face, twice in ``curves``) goes on beyond a point of the
    boundary and the rest of the boundary touches itself (four curves end in one point)."""
    def ends(cs):
        pts = [abs(t) for c in cs for _, t in gmsh.model.getBoundary([(1, c)], combined=False, oriented=False)]
        return [pts.count(t) for t in set(pts)]
    seam = [c for c in set(curves) if curves.count(c) > 1]
    return max(ends(seam), default=0) > 1 and max(ends(c for c in curves if c not in seam), default=0) >= 4


def _seam_fails(dt: list[tuple[int, int]]) -> bool:
    """gmsh cannot mesh a cylinder or cone face whose seam runs through a point where the face touches another one
    ("Impossible to mesh periodic surface", #850). Only faces that another curved face cuts (boundary curves other
    than lines and circles) are tried, so a rod, a plain hole or a plate with many vias costs nothing.
    With some directions of the bodies gmsh fails only in a part of its runs, so a trial can miss it: a face with
    a seam in several pieces and a boundary that touches itself counts as failing without one."""
    _occ().synchronize()
    faces = [d for d in dt if d[0] == 2]
    solids = [d for d in dt if d[0] == 3]
    if solids:
        faces += gmsh.model.getBoundary(solids, combined=False, oriented=False)
    bounds = {}                                  # face tag -> its curve tags
    for f in {abs(t) for _, t in faces}:
        if gmsh.model.getType(2, f) in ("Cylinder", "Cone"):
            curves = [abs(t) for _, t in gmsh.model.getBoundary([(2, f)], combined=False, oriented=False)]
            if any(gmsh.model.getType(1, c) not in ("Line", "Circle") for c in curves):
                if _seam_split(curves):
                    return True
                bounds[f] = curves
    if not bounds:
        return False
    show = [(2, f) for f in bounds] + [(1, c) for c in {c for cs in bounds.values() for c in cs}]
    show += list({(0, abs(t)) for _, t in gmsh.model.getBoundary(
        [d for d in show if d[0] == 1], combined=False, oriented=False)})
    options = ("Mesh.MeshOnlyVisible", "Mesh.MeshSizeMax", "Mesh.MeshSizeFromCurvature")
    keep = {k: gmsh.option.getNumber(k) for k in options}
    everything = gmsh.model.getEntities()
    try:
        gmsh.model.setVisibility(everything, 0)
        gmsh.model.setVisibility(show, 1)
        for k, v in zip(options, (1, 1e22, 0)):
            gmsh.option.setNumber(k, v)
        gmsh.model.mesh.generate(2)
        return False
    except Exception as e:  # noqa: BLE001
        return "periodic surface" in str(e)
    finally:
        gmsh.model.mesh.clear()
        gmsh.model.setVisibility(everything, 1)
        for k, v in keep.items():
            gmsh.option.setNumber(k, v)


def _build_meshable(obj: GeoObject, ctx: BuildContext) -> list[tuple[int, int]]:
    """_build_object; a body of booleans that gmsh cannot mesh because of a seam is built again with the cylinders
    and cones turned about their own axes (the same solid, the seam elsewhere). Every other body stays as it was."""
    dt = _build_object(obj, ctx)
    if not any(c.props.get("Tools") for c in obj.history[1:] if not c.suppressed) or not _seam_fails(dt):
        return dt
    for turn in SEAM_TURNS:
        _occ().remove(dt, recursive=True)
        ctx.seam_turn = turn
        try:
            dt = _build_object(obj, ctx)
        finally:
            ctx.seam_turn = 0.0
        if not _seam_fails(dt):
            break
    return dt


def region_box(design: Design, ctx: BuildContext, cmd: Command, bbox) -> list[tuple[int, int]]:
    p = cmd.props
    xmin, ymin, zmin, xmax, ymax, zmax = bbox
    ext = np.array([xmax - xmin, ymax - ymin, zmax - zmin])
    big = max(ext.max(), 1e-9)
    pads = {}
    for key, i in (("X", 0), ("Y", 1), ("Z", 2)):
        for s in "+-":
            raw = p.get(s + key, "0")
            if p.get("PaddingType") == "Absolute Offset":
                pads[s + key] = ctx.ev.length(raw)
            else:
                pads[s + key] = ctx.ev.value(raw) / 100.0 * (ext[i] if ext[i] > 1e-12 else big)
    x0, y0, z0 = xmin - pads["-X"], ymin - pads["-Y"], zmin - pads["-Z"]
    dx = xmax + pads["+X"] - x0
    dy = ymax + pads["+Y"] - y0
    dz = zmax + pads["+Z"] - z0
    return [(3, _occ().addBox(x0, y0, z0, dx, dy, dz))]


def model_bbox(built: dict[str, list[tuple[int, int]]], design: Design):
    dts = []
    for o in design.live_objects():
        if o.model and o.name in built and o.history[0].kind != "CreateRegion":
            dts += built[o.name]
    if not dts:
        return (-0.5e-3, -0.5e-3, -0.5e-3, 0.5e-3, 0.5e-3, 0.5e-3)
    return _bbox(dts)


def model_names(design: Design) -> list[str]:
    """Names of the live objects that are part of the model (Model switched on). Objects with Model off are
    drawn only: the solver builds none of them, so they change neither the mesh nor the solution."""
    return [o.name for o in design.live_objects() if o.model]


def _too_small(obj, ev) -> str:
    """Why OpenCASCADE refused a body: it takes points closer than 0.1 um for one."""
    for cmd in obj.history:
        for p in schema.GEOMETRY.get(cmd.kind, []):
            if p.type != "length":
                continue
            try:
                v = abs(ev.length(cmd.props.get(p.name, p.default)))
            except Exception:  # noqa: BLE001
                continue
            if 1e-12 < v <= 1.01e-7:
                return f" ({p.name} is {v * 1e9:.4g} nm: bodies need more than 100 nm in every direction)"
    return ""


def build_design(design: Design, ev: Evaluator, names: list[str] | None = None,
                 extra_bbox=None, on_progress: Callable[[str], None] | None = None) -> BuildContext:
    """Build live objects into the current gmsh model. Errors are collected per object."""
    ctx = BuildContext(design, ev)
    live = [o for o in design.live_objects() if names is None or o.name in names]
    regions = [o for o in live if o.history[0].kind == "CreateRegion"]
    for obj in live:
        if obj in regions:
            continue
        if on_progress:
            on_progress(obj.name)
        try:
            ctx.built[obj.name] = _build_meshable(obj, ctx)
        except (GeometryError, ExprError, Exception) as e:  # noqa: BLE001
            ctx.errors[obj.name] = str(e) + _too_small(obj, ctx.ev)
    for obj in regions:
        try:
            bb = model_bbox(ctx.built, design) if extra_bbox is None else extra_bbox
            dt = region_box(design, ctx, obj.history[0], bb)
            for cmd in obj.history[1:]:
                if not cmd.suppressed:
                    dt = _apply(cmd, dt, ctx, obj.name)
            ctx.built[obj.name] = dt
        except Exception as e:  # noqa: BLE001
            ctx.errors[obj.name] = str(e)
    # drop the bodies read from the files that no Import took as they are (_only_user)
    read = [dt for lst in ctx.imports.values() for dt in lst if dt is not None]
    if read:
        _occ().remove(read, recursive=True)
    _occ().synchronize()
    return ctx


# overlap volumes of solid pairs, kept between Validation Checks (#698): (key a, key b) -> m^3, and key -> volume
_OVERLAP_CACHE: dict = {}
_OVERLAP_CACHE_MAX = 50000


def _overlap_key(design: Design, obj: GeoObject, ev: Evaluator) -> str:
    """object_key plus the size and date of every file the object reads (its own Imports and those of its tools)."""
    files = []

    def walk(o: GeoObject, seen: set) -> None:
        for c in o.history:
            f = c.props.get("File", "") if c.kind == "Import" else ""
            if f:
                try:
                    st = os.stat(f)
                    files.append([f, st.st_size, st.st_mtime_ns])
                except OSError:
                    files.append([f])
            for t in c.props.get("Tools", "").split(","):
                t = t.strip()
                if t and design.has_obj(t) and t not in seen:
                    seen.add(t)
                    walk(design.obj(t), seen)
    walk(obj, {obj.name})
    return object_key(design, obj, ev) + "|" + json.dumps(files)


def _boxes_meet(a, b, pad: float = 0.0) -> bool:
    return all(a[k] < b[k + 3] + pad and b[k] < a[k + 3] + pad for k in range(3))


def solid_overlaps(design: Design, ev: Evaluator, names: list[str],
                   boxes: dict | None = None) -> list[tuple[str, str, float, float, float]]:
    """Pairs of the named solids of different materials that share volume: (a, b, overlap volume, volume of a,
    volume of b), in m^3. Built in a scratch model (the current model is restored). Pairs of the same material are
    not checked (an overlap of one material changes nothing for the solve). ``boxes``: bounding boxes (xmin, ymin,
    zmin, xmax, ymax, zmax) of the display tessellation; solids whose boxes (with a margin) meet no other solid of
    another material are never built. The overlap of each pair is kept (keyed by both objects' definitions and the
    files they read), so an unchanged pair is not intersected again (#698). An EV that enlarges the model
    (Evaluator.enlarged) changes neither the boxes nor the volumes: both are those of the real model."""
    big = ev.enlarged
    mats = {n: str(design.obj(n).material) for n in names}
    pairs = [(a, b) for i, a in enumerate(names) for b in names[i + 1:] if mats[a] != mats[b]]
    if boxes:
        def padded(n):
            bx = boxes.get(n)
            return None if bx is None else (bx, 0.02 * max(bx[3] - bx[0], bx[4] - bx[1], bx[5] - bx[2], 0.0) + 1e-9)
        pb = {n: padded(n) for n in names}
        pairs = [(a, b) for a, b in pairs if pb[a] is None or pb[b] is None
                 or _boxes_meet(pb[a][0], pb[b][0], pb[a][1] + pb[b][1])]
    if not pairs:
        return []
    keys = {n: _overlap_key(design, design.obj(n), ev) for n in {x for p in pairs for x in p}}
    C = _OVERLAP_CACHE
    todo = [(a, b) for a, b in pairs if (keys[a], keys[b]) not in C or keys[a] not in C or keys[b] not in C]
    if todo:
        if len(C) > _OVERLAP_CACHE_MAX:
            C.clear()
        if not gmsh.isInitialized():
            ensure_gmsh()
        cur = gmsh.model.getCurrent()
        gmsh.model.add("hertzon_overlap")
        try:
            need = sorted({x for p in todo for x in p}, key=names.index)
            ctx = build_design(design, ev, names=need)
            occ = _occ()
            solids = {n: [d for d in ctx.built.get(n, []) if d[0] == 3] for n in need}
            solids = {n: dt for n, dt in solids.items() if dt}
            for n, dt in solids.items():
                C[keys[n]] = sum(occ.getMass(3, t) for _, t in dt) / big ** 3
            box = {n: _bbox(dt) for n, dt in solids.items()}
            for a, b in todo:
                if a not in solids or b not in solids:
                    continue
                if not _boxes_meet(box[a], box[b]):
                    C[(keys[a], keys[b])] = 0.0
                    continue
                try:
                    r, _ = occ.intersect(solids[a], solids[b], removeObject=False, removeTool=False)
                except Exception:  # noqa: BLE001
                    continue
                C[(keys[a], keys[b])] = sum(occ.getMass(3, t) for d, t in r if d == 3) / big ** 3
                # only the new result volumes go: a solid that lies completely inside the other one is its own
                # intersection, and removing it took it out of the scratch model, so every later pair with it found
                # nothing (#615)
                new = [e for e in r if e not in solids[a] and e not in solids[b]]
                if new:
                    occ.remove(new, recursive=True)
        finally:
            gmsh.model.remove()
            try:
                gmsh.model.setCurrent(cur)
            except Exception:  # noqa: BLE001
                pass
    out = []
    for a, b in pairs:
        v, va, vb = C.get((keys[a], keys[b])), C.get(keys[a]), C.get(keys[b])
        if v is None or va is None or vb is None:
            continue
        if v > 1e-6 * min(va, vb):
            out.append((a, b, v, va, vb))
    return out


def sheet_placement(design: Design, ev: Evaluator, conductor=None) -> list[tuple[str, str, str]]:
    """Where the model sheets lie in the model solids: (sheet, solid, how) with how
    'along-conductor' (the sheet runs along the inside of a conductor solid and splits it, conductor(name) ->
    bool), 'across-conductor' (it crosses a conductor: an inner copper plane through a via, normal), 'through'
    (through the inside of another solid: an inner layer, normal) or 'ends-inside' (an edge of the sheet ends
    inside the solid, it is not on one of its faces). Built in a scratch model. Also lists objects that almost
    touch (near_contacts, solids and sheets): (a, b, "gap:<distance in m>") and (a, b, "tangent:<m>")."""
    if not gmsh.isInitialized():
        ensure_gmsh()
    cur = gmsh.model.getCurrent()
    gmsh.model.add("hertzon_sheets")
    try:
        ctx = build_design(design, ev, names=model_names(design))
        occ = _occ()
        live = {o.name: o for o in design.live_objects() if o.model}
        sheets = {n: [d for d in dt if d[0] == 2] for n, dt in ctx.built.items() if n in live
                  and max(d for d, _ in dt) == 2}
        solids = {n: [d for d in dt if d[0] == 3] for n, dt in ctx.built.items() if n in live
                  and max(d for d, _ in dt) == 3 and live[n].history[0].kind != "CreateRegion"}
        sheets = {n: dt for n, dt in sheets.items() if dt}
        solids = {n: dt for n, dt in solids.items() if dt}
        occ.synchronize()
        allb = _bbox([d for dt in list(sheets.values()) + list(solids.values()) for d in dt])
        size = max(allb[3] - allb[0], allb[4] - allb[1], allb[5] - allb[2], 1e-12)
        eps = max(1e-4 * size, 1e-6)        # well above the kernel tolerance (1e-7)
        box = {n: _bbox(dt) for n, dt in {**sheets, **solids}.items()}

        def inside(vol: list, p) -> bool:
            return any(gmsh.model.isInside(3, t, list(p)) for _, t in vol)

        out = []
        for s, sdt in sheets.items():
            edges = gmsh.model.getBoundary(sdt, combined=True, oriented=False, recursive=False)
            mids = []
            for _, c in edges:
                lo, hi = gmsh.model.getParametrizationBounds(1, abs(c))
                mids.append(np.asarray(gmsh.model.getValue(1, abs(c), [(lo[0] + hi[0]) / 2]), float))
            for v, vdt in solids.items():
                a, b = box[s], box[v]
                if not all(a[k] <= b[k + 3] + eps and b[k] <= a[k + 3] + eps for k in range(3)):
                    continue
                how = ""
                try:      # on a copy: the kernel may hand back the sheet itself when it lies fully inside
                    r, _ = occ.intersect(occ.copy(sdt), vdt, removeObject=True, removeTool=False)
                except Exception:  # noqa: BLE001
                    r = []
                r = [x for x in r if x not in sdt and x not in vdt]
                occ.synchronize()
                cut = 0.0
                for d, t in r:
                    if d != 2:
                        continue
                    c = np.asarray(occ.getCenterOfMass(2, t), float)
                    uv = gmsh.model.getParametrization(2, t, list(c))
                    n = np.asarray(gmsh.model.getNormal(t, list(uv)), float)
                    if np.linalg.norm(n) and inside(vdt, c + eps * n) and inside(vdt, c - eps * n):
                        how = "through"
                        cut += occ.getMass(2, t)
                if how and conductor is not None and conductor(v):
                    # a sheet across a conductor (an inner copper plane through a via) is normal; one along
                    # it (a fence sheet that splits the vias on it) cuts more than its smallest cross-section
                    ext = sorted(b[k + 3] - b[k] for k in range(3))
                    how = "along-conductor" if cut > 1.5 * ext[0] * ext[1] else "across-conductor"
                if r:
                    occ.remove(r, recursive=True)
                    occ.synchronize()
                if how:
                    out.append((s, v, how))
                steps = [eps * np.array(e) for e in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1),
                                                     (0, 0, -1))]
                if any(all(inside(vdt, m + e) for e in steps) for m in mids):
                    out.append((s, v, "ends-inside"))
        # objects that almost touch (solids and sheets): how = "gap:<m>" or "tangent:<m>"
        try:
            near = near_contacts({n: dt for n, dt in {**sheets, **solids}.items()})
        except Exception:  # noqa: BLE001
            near = []
        out += [(a, b, f"{kind}:{d / ev.enlarged:.6g}") for a, b, kind, d in near]
        return out
    finally:
        gmsh.model.remove()
        try:
            gmsh.model.setCurrent(cur)
        except Exception:  # noqa: BLE001
            pass


NEAR_CONTACT_GAP = 20e-6      # m: faces of two objects closer than this (but not touching) break the mesh
NEAR_CONTACT_REL = 1e-3       # ... or this fraction of the model size, if that is smaller (on-chip models)


def _faces_of(dt) -> list[int]:
    if not dt:
        return []
    if max(d for d, _ in dt) == 3:
        return [abs(t) for _, t in gmsh.model.getBoundary([d for d in dt if d[0] == 3], combined=False,
                                                          oriented=False)]
    return [t for d, t in dt if d == 2]


def _plane_of(f: int):
    """(unit normal with its largest component positive, offset n . x) of a planar face."""
    lo, hi = gmsh.model.getParametrizationBounds(2, f)
    n = np.asarray(gmsh.model.getNormal(f, [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2]), float)
    if not np.linalg.norm(n):
        return None
    n /= np.linalg.norm(n)
    if n[np.argmax(np.abs(n))] < 0:
        n = -n
    c = np.asarray(_occ().getCenterOfMass(2, f), float)
    return n, float(n @ c)


def _cylinder_of(f: int):
    """(point on the axis, unit axis, radius, axial extent (t0, t1) along the axis) of a cylindrical face."""
    lo, hi = gmsh.model.getParametrizationBounds(2, f)
    us = [lo[0] + (hi[0] - lo[0]) * k for k in (0.1, 0.45, 0.8)]
    vm = (lo[1] + hi[1]) / 2
    pts = np.asarray(gmsh.model.getValue(2, f, [x for u in us for x in (u, vm)]), float).reshape(-1, 3)
    nrm = np.asarray(gmsh.model.getNormal(f, [x for u in us for x in (u, vm)]), float).reshape(-1, 3)
    a = np.cross(nrm[0], nrm[2])
    if np.linalg.norm(a) < 1e-6:
        return None
    a /= np.linalg.norm(a)
    q = pts - np.outer(pts @ a, a)                          # into the plane normal to the axis
    A, B, C = q
    ab, ac = B - A, C - A
    w = np.cross(ab, ac)
    if np.linalg.norm(w) < 1e-30:
        return None
    c = A + (np.cross(w, ab) * (ac @ ac) + np.cross(ac, w) * (ab @ ab)) / (2 * (w @ w))   # circumcentre
    r = float(np.linalg.norm(A - c))
    ends = np.asarray(gmsh.model.getValue(2, f, [us[1], lo[1], us[1], hi[1]]), float).reshape(-1, 3)
    t = sorted(float((e - c) @ a) for e in ends)
    return c, a, r, (t[0], t[1])


def _segment_of(e: int):
    vs = gmsh.model.getBoundary([(1, e)], combined=False, oriented=False)
    if len(vs) != 2:
        return None
    p = [np.asarray(gmsh.model.getValue(0, abs(v), []), float) for _, v in vs]
    return p[0], p[1]


def describe_surface(tag: int, volume_owner: dict[int, list[str]]) -> str:
    """Words for a gmsh surface number (the mesher's error messages only give that): what kind of face it is, where it
    is in the model and which objects it bounds. volume_owner: gmsh volume tag -> object names."""
    typ = gmsh.model.getType(2, tag)
    x0, y0, z0, x1, y1, z1 = (round(v * 1e3, 3) + 0.0 for v in gmsh.model.getBoundingBox(2, tag))   # mm, no gmsh padding
    parts = [f"gmsh surface {tag} is a {typ} face"]
    if typ == "Cylinder":
        cy = _cylinder_of(tag)
        if cy is not None:
            _, a, r, _ = cy
            axis = "xyz"[int(np.argmax(np.abs(a)))] if float(np.max(np.abs(a))) > 0.999 else "an oblique direction"
            parts.append(f"radius {r * 1e3:.4g} mm, axis along {axis}")
    try:
        parts.append(f"area {gmsh.model.occ.getMass(2, tag) * 1e6:.4g} mm2")
    except Exception:  # noqa: BLE001
        pass
    parts.append(f"spanning x {x0:.4g}..{x1:.4g}, y {y0:.4g}..{y1:.4g}, z {z0:.4g}..{z1:.4g} mm")
    up, _ = gmsh.model.getAdjacencies(2, tag)
    owners = sorted({n for v in up for n in volume_owner.get(abs(int(v)), [])})
    parts.append("it bounds " + (" and ".join(f"'{o}'" for o in owners) if owners else "no object that can be named"))
    return ", ".join(parts)


def near_contacts(built: dict, tol: float | None = None) -> list[tuple[str, str, str, float]]:
    """Places where two objects almost touch, in the current (synchronized) model: (a, b, kind, distance in m).
    kind 'gap': parallel plane faces of the two objects are closer than tol but not coincident (a gap or an
    overlap of a few micrometres; gmsh then fails with "Unknown model face" or "Invalid boundary mesh").
    kind 'tangent': a straight edge or a plane face of one object touches a cylinder of the other tangentially
    (within tol), e.g. a via exactly as wide as the sheet that ends on it; the slivers there give NaN error
    estimates. A thin solid (copper on a substrate) is not a gap: only gaps under half the thickness of the solids
    count."""
    names = [n for n, dt in built.items() if dt]
    if len(names) < 2:
        return []
    allb = _bbox([d for n in names for d in built[n]])
    size = max(allb[3] - allb[0], allb[4] - allb[1], allb[5] - allb[2], 1e-12)
    if tol is None:
        tol = min(NEAR_CONTACT_GAP, NEAR_CONTACT_REL * size)
    lo_tol = 1e-9 * max(size, 1.0)
    planes, cyls, segs = [], [], []        # (object, ...)
    thick = {}
    for n in names:
        dt = built[n]
        b = np.asarray(_bbox(dt), float)
        solid = max(d for d, _ in dt) == 3
        thick[n] = (b[3:] - b[:3]) if solid else None
        for f in dict.fromkeys(_faces_of(dt)):
            try:
                typ = gmsh.model.getType(2, f)
                if typ == "Plane":
                    pl = _plane_of(f)
                    if pl is not None:
                        planes.append((n, pl[0], pl[1], np.asarray(_occ().getBoundingBox(2, f), float)))
                elif typ == "Cylinder":
                    cy = _cylinder_of(f)
                    if cy is not None:
                        cyls.append((n, *cy))
            except Exception:  # noqa: BLE001
                continue
        curves = {abs(t) for _, t in gmsh.model.getBoundary(
            [(2, f) for f in _faces_of(dt)], combined=False, oriented=False)} if _faces_of(dt) else set()
        for c in curves:
            try:
                if gmsh.model.getType(1, c) == "Line":
                    sg = _segment_of(c)
                    if sg is not None:
                        segs.append((n, *sg))
            except Exception:  # noqa: BLE001
                continue

    found: dict[tuple, tuple] = {}

    def add(a, b, kind, d):
        key = (min(a, b), max(a, b), kind)
        if key not in found or d < found[key][3]:
            found[key] = (key[0], key[1], kind, d)

    def half_thickness(name, nrm) -> float:
        t = thick[name]
        return np.inf if t is None else 0.5 * float(np.abs(t) @ np.abs(nrm))

    # parallel planes: bucket by normal, sort by offset
    buckets: dict[tuple, list] = {}
    for p in planes:
        buckets.setdefault(tuple(np.round(p[1], 6)), []).append(p)
    for group in buckets.values():
        group.sort(key=lambda p: p[2])
        for i, (na, nrm, oa, ba) in enumerate(group):
            for nb, _, ob, bb in group[i + 1:]:
                d = ob - oa
                if d >= tol:
                    break
                if na == nb or d <= lo_tol:
                    continue
                # the two faces must face each other: their boxes overlap across the plane
                inplane = np.abs(nrm) < 0.999
                if not all(ba[k] < bb[k + 3] - tol and bb[k] < ba[k + 3] - tol for k in range(3) if inplane[k]):
                    continue
                if d < min(half_thickness(na, nrm), half_thickness(nb, nrm)):
                    add(na, nb, "gap", d)

    def coaxial(name, c, a, r) -> bool:
        """name has a cylinder on the same axis with the same radius: coincident round faces (a coax whose
        dielectric is the outer conductor minus the inner one) are conformal, the straight seam edge of that
        face lies on the other cylinder by construction and is no tangential touch."""
        for n2, c2, a2, r2, _ in cyls:
            if n2 == name and abs(r2 - r) <= lo_tol and abs(abs(float(a2 @ a)) - 1) < 1e-9:
                dv = (c2 - c) - a * float((c2 - c) @ a)
                if float(np.linalg.norm(dv)) <= lo_tol:
                    return True
        return False

    # cylinders against straight edges and plane faces of other objects
    for nc, c, a, r, (t0, t1) in cyls:
        span = (t1 - t0) * 1e-6
        for ns, p0, p1 in segs:
            if ns == nc:
                continue
            u = p1 - p0
            L = float(np.linalg.norm(u))
            if L < 1e-15:
                continue
            u = u / L
            w = np.cross(a, u)
            if np.linalg.norm(w) < 1e-9:                    # parallel to the axis
                dv = (p0 - c) - a * float((p0 - c) @ a)
                d = float(np.linalg.norm(dv))
                s0, s1 = sorted((float((p0 - c) @ a), float((p1 - c) @ a)))
                if abs(d - r) < tol and s0 < t1 - span and s1 > t0 + span and not coaxial(ns, c, a, r):
                    add(nc, ns, "tangent", abs(d - r))
                continue
            # closest points of the axis line c + s a and the edge line p0 + t u
            dp = p0 - c
            b_ = float(a @ u)
            den = 1 - b_ * b_
            s = (float(dp @ a) - b_ * float(dp @ u)) / den
            t = (b_ * float(dp @ a) - float(dp @ u)) / den
            d = float(np.linalg.norm(c + s * a - (p0 + t * u)))
            if abs(d - r) < tol and -tol <= t <= L + tol and t0 - tol <= s <= t1 + tol:
                add(nc, ns, "tangent", abs(d - r))
        for np_, nrm, off, bb in planes:
            if np_ == nc or abs(float(nrm @ a)) > 1e-6:
                continue
            d = abs(float(nrm @ c) - off)
            if abs(d - r) >= tol:
                continue
            foot = c + nrm * (off - float(nrm @ c))           # the axis projected on the plane
            pts = [foot + a * t0, foot + a * t1]
            if any(all(bb[k] - tol <= q[k] <= bb[k + 3] + tol for k in range(3)) for q in pts) or \
                    all(bb[k] - tol <= (pts[0][k] + pts[1][k]) / 2 <= bb[k + 3] + tol for k in range(3)):
                add(nc, np_, "tangent", abs(d - r))
    return sorted(found.values())


# ------------------------------------------------------------------------------------------------
# Topology enumeration (stable order = gmsh boundary order)
# ------------------------------------------------------------------------------------------------
def object_faces(dt: list[tuple[int, int]]) -> list[int]:
    dim = max(d for d, _ in dt) if dt else 0
    if dim == 3:
        faces = gmsh.model.getBoundary([d for d in dt if d[0] == 3], combined=True, oriented=False, recursive=False)
        out, seen = [], set()
        for d, t in faces:
            if t not in seen:
                seen.add(t)
                out.append(abs(t))
        return out
    if dim == 2:
        return [t for d, t in dt if d == 2]
    return []


def object_edges(dt: list[tuple[int, int]]) -> list[int]:
    dim = max(d for d, _ in dt) if dt else 0
    if dim == 1:
        return [t for d, t in dt if d == 1]
    faces = object_faces(dt)
    out, seen = [], set()
    for f in faces:
        for d, t in gmsh.model.getBoundary([(2, f)], combined=False, oriented=False):
            t = abs(t)
            if t not in seen:
                seen.add(t)
                out.append(t)
    return out


def object_vertices(dt: list[tuple[int, int]]) -> list[int]:
    out, seen = [], set()
    for e in object_edges(dt):
        for d, t in gmsh.model.getBoundary([(1, e)], combined=False, oriented=False):
            t = abs(t)
            if t not in seen:
                seen.add(t)
                out.append(t)
    return out


# ------------------------------------------------------------------------------------------------
# Tessellation for display / picking / face matching
# ------------------------------------------------------------------------------------------------
@dataclass
class Tess:
    points: np.ndarray            # (N,3) float32
    tris: np.ndarray              # (M,3) int32
    tri_face: np.ndarray          # (M,) face index within the object
    edges: list[np.ndarray]       # polyline per edge index
    vertices: np.ndarray          # (K,3)
    dim: int
    bbox: tuple
    face_area: list[float] = field(default_factory=list)
    face_normal: list[tuple] = field(default_factory=list)
    face_center: list[tuple] = field(default_factory=list)
    volume: float = 0.0

    def times(self, f: float) -> "Tess":
        """The same body F times as large."""
        return replace(self, points=(self.points * f).astype(self.points.dtype), edges=[e * f for e in self.edges],
                       vertices=self.vertices * f, bbox=tuple(v * f for v in self.bbox),
                       face_area=[a * f * f for a in self.face_area],
                       face_center=[tuple(v * f for v in c) for c in self.face_center], volume=self.volume * f ** 3)


def _section_sheet(sheets: list, disk: tuple, b: np.ndarray, n: np.ndarray) -> list:
    """Cut of sheets with the plane (point b, normal n) given as the disk: the lines where they cross it (the
    common part of a sheet and a crossing disk is empty in OCC, so the sheet is split by the disk and its edges
    in the plane are kept)."""
    o = gmsh.model.occ
    if not sheets:
        o.remove([disk], recursive=True)
        return []
    out, omap = o.fragment(sheets, [disk])
    o.synchronize()
    pieces = [d for m in omap[:len(sheets)] for d in m]
    edges = []
    for d in pieces:
        for _, e in gmsh.model.getBoundary([d], combined=False, oriented=False):
            lo, hi = gmsh.model.getParametrizationBounds(1, abs(e))
            pts = np.asarray(gmsh.model.getValue(1, abs(e), list(np.linspace(lo[0], hi[0], 5))), float)
            pts = pts.reshape(-1, 3)
            size = max(float(np.linalg.norm(pts[-1] - pts[0])), float(np.linalg.norm(pts[2] - pts[0])), 1e-12)
            if np.max(np.abs((pts - b) @ n)) <= 1e-6 * size + 1e-12 and abs(e) not in edges:
                edges.append(abs(e))
    res = o.copy([(1, e) for e in edges]) if edges else []
    o.remove(out, recursive=True)
    o.synchronize()
    return res


def configure_display_mesh(diag: float, quality: str = "normal") -> None:
    # elements per full turn on curved faces: enough for a round outline (spheres, cylinders)
    n = {"coarse": 18, "normal": 36, "fine": 64}[quality]
    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", n)
    gmsh.option.setNumber("Mesh.MeshSizeMax", max(diag / 4, 1e-9))
    gmsh.option.setNumber("Mesh.MeshSizeMin", 0)
    set_apex_floor(diag / 200)
    gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
    gmsh.option.setNumber("Mesh.MeshSizeFromPoints", 0)
    gmsh.option.setNumber("Mesh.Algorithm", 6)
    gmsh.option.setNumber("Mesh.Optimize", 0)


def _cone_apexes() -> np.ndarray:
    """Tips of cone surfaces (zero radius). Curvature there is infinite, so curvature-based
    sizing would refine without end and the mesher hangs."""
    pts = []
    for _, s in gmsh.model.getEntities(2):
        if gmsh.model.getType(2, s) != "Cone":
            continue
        verts = {abs(t) for _, t in gmsh.model.getBoundary([(2, s)], combined=False, oriented=False, recursive=True)}
        on_curve = set()
        for _, c in gmsh.model.getBoundary([(2, s)], combined=False, oriented=False):
            if gmsh.model.getType(1, abs(c)) != "Line":
                on_curve |= {abs(t) for _, t in gmsh.model.getBoundary([(1, abs(c))], oriented=False)}
        pts += [gmsh.model.getValue(0, v, []) for v in verts - on_curve]
    return np.asarray(pts, float).reshape(-1, 3)


def set_apex_floor(floor: float) -> None:
    """Minimum element size near cone tips (only there; a global MeshSizeMin upsets OCC spheres)."""
    global _APEX_CB
    apex = _cone_apexes()
    gmsh.model.mesh.removeSizeCallback()
    _APEX_CB = None
    if not len(apex):
        return

    pts = [tuple(map(float, a)) for a in apex]
    r2 = (4 * floor) ** 2

    def cb(dim, tag, x, y, z, lc):  # plain Python: called for every size query
        if lc >= floor:
            return lc
        for ax, ay, az in pts:
            if (x - ax) ** 2 + (y - ay) ** 2 + (z - az) ** 2 < r2:
                return floor
        return lc
    _APEX_CB = cb
    gmsh.model.mesh.setSizeCallback(cb)


_APEX_CB = None


_ALL_NODES: list = []     # [lut, coords] of the whole display mesh, filled lazily per tessellation


def node_table() -> tuple[np.ndarray, np.ndarray]:
    """(lut, coords) of every node of the current mesh: coords[lut[node tag]].

    Element node tags of a face must be looked up here, not in getNodes(2, face, includeBoundary=True): that
    leaves out the nodes of curves and points embedded in the face. OCC keeps internal edges and vertices
    that a boolean leaves inside a face (slots and pockets of imported STEP bodies), gmsh meshes them as
    embedded entities, and the triangles of the face use their nodes. The per-face lookup then failed with
    "index N is out of bounds for axis 0 with size M", or quietly used wrong points."""
    ntags, coords, _ = gmsh.model.mesh.getNodes()
    X = coords.reshape(-1, 3)
    lut = np.full(int(ntags.max()) + 1 if len(ntags) else 1, -1, np.int64)
    lut[ntags.astype(np.int64)] = np.arange(len(ntags))
    return lut, X


def element_points(lut: np.ndarray, X: np.ndarray, enodes) -> np.ndarray:
    """Coordinates of element node tags (any shape) from a node_table."""
    en = np.asarray(enodes, np.int64)
    idx = lut[en] if len(en) and en.max() < len(lut) else np.full(en.shape, -1, np.int64)
    if (idx < 0).any():
        raise ValueError("element nodes missing from the node table")
    return X[idx]


def _all_nodes():
    if not _ALL_NODES:
        _ALL_NODES[:] = list(node_table())
    return _ALL_NODES


def _entity_tris(dim: int, tag: int):
    if (dim, tag) in _PASS_CACHE:
        return _PASS_CACHE[(dim, tag)]
    types, _, enodes = gmsh.model.mesh.getElements(dim, tag)
    if len(types) and _ALL_NODES:
        # fast path: one bulk node table instead of a getNodes call per face (STL imports: 10k faces)
        glut, GX = _ALL_NODES
        used = np.unique(np.concatenate([e.astype(np.int64) for e in enodes]))
        X = GX[glut[used]]
        lut = np.full(int(used.max()) + 1, -1, np.int64)
        lut[used] = np.arange(len(used))
        conn = []
        for t, en in zip(types, enodes):
            if t == 2:
                conn.append(lut[en.astype(np.int64)].reshape(-1, 3))
            elif t == 3:
                q = lut[en.astype(np.int64)].reshape(-1, 4)
                conn.append(np.vstack([q[:, [0, 1, 2]], q[:, [0, 2, 3]]]))
        return X, (np.vstack(conn) if conn else np.zeros((0, 3), np.int64))
    ntags, coords, _ = gmsh.model.mesh.getNodes(dim, tag, includeBoundary=True)
    X = coords.reshape(-1, 3)
    if len(ntags) == 0 or not len(types):
        return X, np.zeros((0, 3), np.int64)
    lut = np.full(int(ntags.max()) + 1, -1, np.int64)
    lut[ntags] = np.arange(len(ntags))
    used = np.unique(np.concatenate([e.astype(np.int64) for e in enodes]))
    if used.max() >= len(lut) or (lut[used] < 0).any():
        # nodes of embedded curves or points (internal edges of the face): the table of the whole mesh
        lut, X = node_table()
    conn = []
    for t, en in zip(types, enodes):
        if t == 2:     # 3-node triangle
            conn.append(lut[en.astype(np.int64)].reshape(-1, 3))
        elif t == 3:   # quad -> two triangles
            q = lut[en.astype(np.int64)].reshape(-1, 4)
            conn.append(np.vstack([q[:, [0, 1, 2]], q[:, [0, 2, 3]]]))
    tris = np.vstack(conn) if conn else np.zeros((0, 3), np.int64)
    return X, tris


def _curve_polyline(tag: int) -> np.ndarray:
    if (1, tag) in _PASS_CACHE:
        return _PASS_CACHE[(1, tag)]
    if _ALL_NODES:
        types, _, enodes = gmsh.model.mesh.getElements(1, tag)
        if len(types) == 1 and types[0] == 1 and len(enodes[0]):
            # 2-node line elements come ordered along the curve
            e = enodes[0].astype(np.int64).reshape(-1, 2)
            if np.all(e[1:, 0] == e[:-1, 1]):
                glut, GX = _ALL_NODES
                return GX[glut[np.r_[e[:, 0], e[-1, 1]]]]
    _, coords, params = gmsh.model.mesh.getNodes(1, tag, includeBoundary=False, returnParametricCoord=True)
    X = coords.reshape(-1, 3)
    lo, hi = gmsh.model.getParametrizationBounds(1, tag)
    a = np.asarray(gmsh.model.getValue(1, tag, [lo[0]])).reshape(1, 3)
    b = np.asarray(gmsh.model.getValue(1, tag, [hi[0]])).reshape(1, 3)
    if len(X):
        X = X[np.argsort(params[: len(X)])]
    return np.vstack([a, X, b])


def tessellate(ctx: BuildContext, quality: str = "normal") -> dict[str, Tess]:
    all_dt = [dt for lst in ctx.built.values() for dt in lst]
    if not all_dt:
        return {}
    bb = _bbox(all_dt)
    diag = float(np.linalg.norm(np.array(bb[3:]) - np.array(bb[:3])))
    configure_display_mesh(diag, quality)
    if PROGRESS is not None:
        PROGRESS(1.0, "Building the display mesh ...")
    gmsh.model.mesh.clear()
    _PASS_CACHE.clear()
    try:
        _generate_planar_first()
    except Exception:  # noqa: BLE001
        if not mesh_empty_faces(diag / 40):
            _tessellate_fallbacks(ctx, diag)
    out: dict[str, Tess] = {}
    _ALL_NODES.clear()
    try:
        _all_nodes()
    except Exception:  # noqa: BLE001
        _ALL_NODES.clear()
    for name, dt in ctx.built.items():
        if name in ctx.errors:
            continue
        try:
            out[name] = _tess_object(dt)
        except Exception as e:  # noqa: BLE001
            ctx.errors[name] = f"Display tessellation failed: {e}"
    _ALL_NODES.clear()
    return out


def draw(design: Design, ev: Evaluator, names: list[str] | None = None, quality: str = "normal", extra_bbox=None,
         on_progress: Callable[[str], None] | None = None,
         on_built: Callable[[], None] | None = None) -> tuple[BuildContext, dict[str, Tess]]:
    """build_design and tessellate, with the result in real size when EV builds the model enlarged (Evaluator.enlarged).
    extra_bbox: in real size too. on_progress: called with the name of each object, on_built: once all are built."""
    f = ev.enlarged
    if f != 1 and extra_bbox is not None:
        extra_bbox = tuple(v * f for v in extra_bbox)
    ctx = build_design(design, ev, names=names, extra_bbox=extra_bbox, on_progress=on_progress)
    if on_built is not None:
        on_built()
    tess = tessellate(ctx, quality) if ctx.built else {}
    return ctx, ({n: t.times(1 / f) for n, t in tess.items()} if f != 1 else tess)


def empty_faces() -> list[int]:
    """Surfaces of the current model without triangles (their meshing failed)."""
    out = []
    for _, s in gmsh.model.getEntities(2):
        if (2, s) in _PASS_CACHE:
            continue
        _, _, enodes = gmsh.model.mesh.getElements(2, s)
        if not any(len(e) for e in enodes):
            out.append(s)
    return out


def mesh_empty_faces(hmax: float) -> bool:
    """Second try for the surfaces a failed 2D mesh left empty. Trimmed B-spline faces from CAD
    exports (degenerate poles, edges of a few micrometres) often break the frontal mesher only
    with curvature based sizing; without it, and with a size limit instead, they mesh. The display
    mesh of everything meshed so far is kept (as in _generate_planar_first), then only the empty
    faces are meshed again. True when no surface is left empty."""
    bad = empty_faces()
    if not bad:
        return False          # the failure was elsewhere (curves, volumes)
    _ALL_NODES.clear()
    for _, s in gmsh.model.getEntities(2):
        if s not in bad and (2, s) not in _PASS_CACHE:
            _PASS_CACHE[(2, s)] = _entity_tris(2, s)
    for _, c in gmsh.model.getEntities(1):
        if (1, c) not in _PASS_CACHE:
            try:
                _PASS_CACHE[(1, c)] = _curve_polyline(c)
            except Exception:  # noqa: BLE001
                pass
    keep = {k: gmsh.option.getNumber(k) for k in ("Mesh.MeshSizeFromCurvature", "Mesh.MeshSizeMax",
                                                    "Mesh.MeshOnlyVisible")}
    everything = gmsh.model.getEntities()
    try:
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 0)
        gmsh.option.setNumber("Mesh.MeshSizeMax", min(keep["Mesh.MeshSizeMax"], max(hmax, 1e-9)))
        gmsh.option.setNumber("Mesh.MeshOnlyVisible", 1)
        gmsh.model.setVisibility(everything, 0)
        cl = _closure([(2, s) for s in bad])
        gmsh.model.setVisibility(cl, 1)
        gmsh.model.mesh.clear()
        try:
            gmsh.model.mesh.generate(2)
        except Exception:  # noqa: BLE001
            pass
        for e in cl:      # curves of the re-meshed faces: take the new discretisation
            if e[0] == 1:
                _PASS_CACHE.pop(e, None)
    finally:
        for k, v in keep.items():
            gmsh.option.setNumber(k, v)
        gmsh.model.setVisibility(everything, 1)
    return not empty_faces()


def _tessellate_fallbacks(ctx: BuildContext, diag: float) -> None:
    _PASS_CACHE.clear()
    try:
        # free-form faces (lofts) often need a finer display mesh
        gmsh.option.setNumber("Mesh.MeshSizeMax", max(diag / 20, 1e-9))
        gmsh.model.mesh.clear()
        gmsh.model.mesh.generate(2)
    except Exception:  # noqa: BLE001
        if not mesh_empty_faces(diag / 40):
            _PASS_CACHE.clear()
            _mesh_skipping_bad(ctx)


# display mesh of entities meshed in an earlier pass (see _generate_planar_first)
_PASS_CACHE: dict[tuple[int, int], object] = {}


def _closure(ents: list) -> list:
    out = set(ents)
    out |= {(d, abs(t)) for d, t in gmsh.model.getBoundary(ents, combined=False, oriented=False, recursive=True)}
    out |= {(d, abs(t)) for d, t in gmsh.model.getBoundary(ents, combined=False, oriented=False)}
    return list(out)


def _resolve_planar_curves(ents, n_turn: float, skip=(), curved=()) -> None:
    """Without curvature sizing (the plane pass) a circle in a flat face (ring, circular sheet, polygon
    with a round hole) got only the global size: a dozen segments, and inner and outer circle of a thin
    ring not matching. Give every curved edge its segments by how far its tangent turns, twice as many
    as curvature sizing per turn: in a flat face they cost nothing, and the inner and outer circle of a
    thin ring (rat race, coupled lines) then show no zigzag. Edges of curved faces (curved) get as many
    as curvature sizing gives them in the curved pass, so the flat face meshed now and the curved face
    meshed later meet node for node: left to the global size, the end cap of a cylinder (a coax, a
    connector barrel) was a heptagon inside a round wall, with dark wedges between them. Edges in skip
    (fixed by an earlier pass) are left alone."""
    if n_turn <= 0:
        return
    skip, curved = set(skip), set(curved)
    for d, t in ents:
        if d != 1 or (d, t) in skip or gmsh.model.getType(1, t) == "Line":
            continue
        try:
            lo, hi = gmsh.model.getParametrizationBounds(1, t)
            u = np.linspace(lo[0], hi[0], 65)
            T = np.asarray(gmsh.model.getDerivative(1, t, list(u))).reshape(-1, 3)
            T = T / np.maximum(np.linalg.norm(T, axis=1, keepdims=True), 1e-300)
            turn = float(np.sum(np.arccos(np.clip(np.sum(T[1:] * T[:-1], axis=1), -1.0, 1.0))))
        except Exception:  # noqa: BLE001
            continue
        n = int(np.ceil((1 if (d, t) in curved else 2) * n_turn * turn / (2 * np.pi)))
        if n > 1:
            gmsh.model.mesh.setTransfiniteCurve(t, n + 1)


def _thin_tube(e, model_diag: float) -> bool:
    """A swept pipe (BSpline surface), or a round face of a body much longer than the radius, or with a radius
    tiny against the model: a wire, a bondwire, the inner conductor of a coax."""
    typ = gmsh.model.getType(*e)
    if typ == "BSpline surface":
        return True
    if typ not in ("Cylinder", "Torus"):
        return False
    try:
        lo, hi = gmsh.model.getParametrizationBounds(*e)
        k = gmsh.model.getCurvature(2, e[1], [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2])[0]
        vols = gmsh.model.getAdjacencies(*e)[0]        # the body of the face (a bondwire: the whole wire)
        b = np.asarray(_bbox([(3, int(v)) for v in vols] or [e]), float)
    except Exception:  # noqa: BLE001
        return False
    return abs(k) * max(10 * float(np.linalg.norm(b[3:] - b[:3])), model_diag) > 400


def _plain_tube(e) -> list[int]:
    """The rim circles of an uncut cylinder face (two full circles and the seam), else []. Such a face of a thin
    wire gets a display mesh of its own (_tube_strip): round like any cylinder, but without the isotropic
    curvature sizing that fills its whole length with tiny triangles."""
    if gmsh.model.getType(*e) != "Cylinder":
        return []
    rims = []
    for _, c in gmsh.model.getBoundary([e], combined=False, oriented=False):
        c = abs(c)
        typ = gmsh.model.getType(1, c)
        if typ == "Circle":
            lo, hi = gmsh.model.getParametrizationBounds(1, c)
            if abs(hi[0] - lo[0] - 2 * np.pi) > 1e-6:
                return []
            if c not in rims:
                rims.append(c)
        elif typ != "Line":
            return []
    return rims if len(rims) == 2 else []


def _tube_strip(rims: list[int]) -> tuple[np.ndarray, np.ndarray]:
    """Display triangles of an uncut cylinder face: one band of triangles between the meshed rim circles, so
    the face meets the end caps node for node and its outline is as round as theirs."""
    A, B = (_curve_polyline(c) for c in rims)
    A, B = A[:-1], B[:-1]                        # closed polylines: the last point repeats the first
    ca, cb = A.mean(axis=0), B.mean(axis=0)
    ax = (cb - ca) / max(float(np.linalg.norm(cb - ca)), 1e-300)
    u = A[0] - ca
    u -= ax * float(u @ ax)
    u /= max(float(np.linalg.norm(u)), 1e-300)
    v = np.cross(ax, u)

    def ring(P, c):
        d = P - c
        a = np.mod(np.arctan2(d @ v, d @ u), 2 * np.pi)
        o = np.argsort(a)
        return P[o], a[o]
    A, aa = ring(A, ca)
    B, ab = ring(B, cb)
    X, T = _band(A, aa, B, ab)
    # outward normals
    a, b, c = X[T[:, 0]], X[T[:, 1]], X[T[:, 2]]
    m = (a + b + c) / 3 - ca
    m -= np.outer(m @ ax, ax)
    flip = np.einsum("ij,ij->i", np.cross(b - a, c - a), m) < 0
    T[flip] = T[flip][:, [0, 2, 1]]
    return X, T


def _band(A: np.ndarray, aa: np.ndarray, B: np.ndarray, ab: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Triangles between two closed rings of points round an axis, both sorted by their angle (aa, ab in
    [0, 2 pi)): walk both rings by angle, equal or unequal node counts."""
    na, nb = len(A), len(B)
    aa, ab = np.r_[aa, aa[0] + 2 * np.pi], np.r_[ab, ab[0] + 2 * np.pi]
    tris, i, j = [], 0, 0
    while i < na or j < nb:
        if j >= nb or (i < na and aa[i + 1] <= ab[j + 1]):
            tris.append((i % na, (i + 1) % na, na + j % nb))
            i += 1
        else:
            tris.append((i % na, na + (j + 1) % nb, na + j % nb))
            j += 1
    return np.vstack([A, B]), np.asarray(tris, np.int64).reshape(-1, 3)


def _cylinder_frame(e) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Axis point, axis direction and two radial directions of a cylinder face, from its parametrisation."""
    lo, hi = gmsh.model.getParametrizationBounds(*e)
    P = np.asarray(gmsh.model.getValue(2, e[1], [lo[0], lo[1], lo[0] + np.pi, lo[1],
                                                 lo[0], hi[1], lo[0] + np.pi, hi[1]])).reshape(4, 3)
    c0, c1 = (P[0] + P[1]) / 2, (P[2] + P[3]) / 2
    ax = (c1 - c0) / max(float(np.linalg.norm(c1 - c0)), 1e-300)
    x = P[0] - c0
    x /= max(float(np.linalg.norm(x)), 1e-300)
    return c0, ax, x, np.cross(ax, x)


def _cylinder_angle(X: np.ndarray, frame) -> np.ndarray:
    c0, _, x, y = frame
    d = np.asarray(X, float).reshape(-1, 3) - c0
    return np.mod(np.arctan2(d @ y, d @ x), 2 * np.pi)


def _cut_tube(e) -> list[list[int]]:
    """The two ends of a cylinder face that runs once round its axis, as groups of curves, else []. An end is
    a rim circle or, where the cylinder is fused with or cut by another body, the curves of that cut (the
    inner conductor of a coax united with a tilted dipole arm, #476). Each end has to go once round the
    axis without turning back, so the face is a band between them; the seam lines are left out."""
    if gmsh.model.getType(*e) != "Cylinder":
        return []
    try:
        lo, hi = gmsh.model.getParametrizationBounds(*e)
        if abs(hi[0] - lo[0] - 2 * np.pi) > 1e-6:
            return []
        count: dict[int, int] = {}
        for _, c in gmsh.model.getBoundary([e], combined=False, oriented=False):
            count[abs(c)] = count.get(abs(c), 0) + 1
        ends = []
        for c, n in count.items():
            if n == 2 and gmsh.model.getType(1, c) == "Line":
                continue                        # the seam: bounds the face on both sides
            if n != 1:
                return []
            ends.append(c)
        # curves joined at their end points form one end of the band
        group = {c: c for c in ends}

        def root(c):
            while group[c] != c:
                c = group[c]
            return c
        at: dict[int, int] = {}
        for c in ends:
            for _, pt in gmsh.model.getBoundary([(1, c)], combined=False, oriented=False):
                if abs(pt) in at:
                    group[root(c)] = root(at[abs(pt)])
                else:
                    at[abs(pt)] = c
        loops: dict[int, list[int]] = {}
        for c in ends:
            loops.setdefault(root(c), []).append(c)
        if len(loops) != 2:
            return []
        frame = _cylinder_frame(e)
        for grp in loops.values():
            turn = 0.0
            for c in grp:
                clo, chi = gmsh.model.getParametrizationBounds(1, c)
                t = np.linspace(clo[0], chi[0], 65)
                du = np.diff(_cylinder_angle(gmsh.model.getValue(1, c, t), frame))
                turn += float(np.abs(np.mod(du + np.pi, 2 * np.pi) - np.pi).sum())
            if abs(turn - 2 * np.pi) > 1e-3 * 2 * np.pi:
                return []                       # does not go round, or turns back
        return list(loops.values())
    except Exception:  # noqa: BLE001
        return []


def _cut_tube_strip(e, ends: list[list[int]]) -> tuple[np.ndarray, np.ndarray]:
    """Display triangles of a cut cylinder face (see _cut_tube): one band between the meshed curves of its two
    ends, with their nodes, so it meets the neighbouring faces node for node and keeps the full number of
    segments per turn of their discretisation."""
    rings = []
    frame = _cylinder_frame(e)
    r = 1.0 / max(abs(gmsh.model.getCurvature(2, e[1], list(np.mean(gmsh.model.getParametrizationBounds(*e),
                                                                       axis=0)))[0]), 1e-300)
    for grp in ends:
        X = np.vstack([_curve_polyline(c) for c in grp])
        a = _cylinder_angle(X, frame)
        o = np.argsort(a, kind="stable")
        X, a = X[o], a[o]
        # curve end points come once per curve (OCC: equal within its tolerance): keep one of each
        keep = np.r_[True, np.linalg.norm(np.diff(X, axis=0), axis=1) > 1e-4 * r]
        X, a = X[keep], a[keep]
        if len(X) > 1 and np.linalg.norm(X[-1] - X[0]) <= 1e-4 * r:
            X, a = X[:-1], a[:-1]
        rings.append((X, a))
    (A, aa), (B, ab) = rings
    X, T = _band(A, aa, B, ab)
    # outward like the face: the normal of a cylinder points away from its axis
    c0, ax = frame[0], frame[1]
    a, b, c = X[T[:, 0]], X[T[:, 1]], X[T[:, 2]]
    m = (a + b + c) / 3 - c0
    m -= np.outer(m @ ax, ax)
    flip = np.einsum("ij,ij->i", np.cross(b - a, c - a), m) < 0
    T[flip] = T[flip][:, [0, 2, 1]]
    return X, T


ROUND_FACE_BUDGET = 3600           # display triangles one cut cylinder face may cost


def _round_segments(e, curv: float) -> float:
    """Segments per turn for the interior of a cut cylinder face: as many as the triangle budget allows between 8 (the
    coarse pipe sizing) and min(curv, 24), in steps of 8 / 12 / 16 / 24."""
    try:
        _, _, r, (t0, t1) = _cylinder_of(e[1])
        length = max(abs(t1 - t0), 1e-12)
        n = math.sqrt(ROUND_FACE_BUDGET * math.pi * r / length)   # triangles ~ n**2 * length / (pi * r)
    except Exception:  # noqa: BLE001
        return 8.0
    top = min(curv, 24.0)
    for step in (24.0, 16.0, 12.0):
        if n >= step and step <= top:
            return step
    return 8.0 if top >= 8 else top


def _generate_planar_first() -> None:
    """Display mesh in passes. Thin tubes (helix wire, swept pipes, wires, bondwires: see _thin_tube) get a
    coarser curvature sizing: it is isotropic, so the thin tube radius would also set the size along the
    whole length -> tens of thousands of display triangles. That limit holds only for those faces; other
    cylinders and spheres, also ones fused with the tube, keep the full sizing (a single helix in the model
    used to make every cylinder coarse)."""
    _PASS_CACHE.clear()
    S = gmsh.model.getEntities(2)
    curv = gmsh.option.getNumber("Mesh.MeshSizeFromCurvature")
    diag = float(np.linalg.norm(np.subtract(*np.reshape(_bbox(S), (2, 3))[::-1]))) if S else 0.0
    swept = [e for e in S if _thin_tube(e, diag)]
    # straight wires (a dipole arm, a monopole, a coax inner conductor): their rims get the full number of
    # segments per turn and the face one band of triangles between them, not the coarse sizing of pipes
    tubes = {e: r for e in swept for r in [_plain_tube(e)] if r}
    # cut wires (a coax inner conductor fused with a dipole arm): a band between the curves of both ends
    cut = {e: g for e in swept if e not in tubes for g in [_cut_tube(e)] if g}
    swept = [e for e in swept if e not in tubes and e not in cut]
    rest = [e for e in S if e not in swept and e not in tubes and e not in cut]
    # lines and points outside every face (wires, helix lines) go with the last pass
    in_faces = set(_closure(swept + rest)) if swept or rest else set()
    loose = [e for e in gmsh.model.getEntities(1) + gmsh.model.getEntities(0) if e not in in_faces]
    n_rim = max(int(np.ceil(curv)), 3)
    for rims in tubes.values():
        for c in rims:
            gmsh.model.mesh.setTransfiniteCurve(c, n_rim + 1)
    for ends in cut.values():
        for c in (c for grp in ends for c in grp):
            lo, hi = gmsh.model.getParametrizationBounds(1, c)
            if gmsh.model.getType(1, c) == "Circle" and abs(hi[0] - lo[0] - 2 * np.pi) <= 1e-6:
                gmsh.model.mesh.setTransfiniteCurve(c, n_rim + 1)
    # A thin cylinder that is cut (a hole or a notch in it, tubes united across each other: every body with many
    # booleans) is no plain tube, but with the coarse sizing of pipes alone its rims came out with 8 or 9 segments per
    # turn, an octagon. Its round boundary curves get the same number of segments per turn as any cylinder, the
    # interior stays coarse: the triangles between them are long, the face is round.
    cut_round = [e for e in swept if gmsh.model.getType(*e) == "Cylinder"]
    if cut_round:
        swept = [e for e in swept if e not in cut_round]
        bounds = {(1, abs(t)) for _, t in gmsh.model.getBoundary(cut_round, combined=False, oriented=False)}
        _resolve_planar_curves(sorted(bounds), curv / 2)
    try:
        # Cut thin cylinders: the interior sizing is the number of segments per turn that keeps the face within a
        # triangle budget (_round_segments), so a thick tube is smooth (24 per turn) and a very long thin one falls
        # back towards the coarse sizing of pipes. 8 per turn alone put an octagon into the middle of a tube whose
        # rims were round (a waist); no interior nodes at all gave triangles spanning a quarter of the circle.
        buckets: dict[float, list] = {}
        for e in cut_round:
            buckets.setdefault(_round_segments(e, curv), []).append(e)
        groups = [(buckets[n], float(n)) for n in sorted(buckets, reverse=True)] + \
                 ([(swept, min(curv, 8))] if swept else []) + ([(rest, curv)] if rest else [])
        before: list = []
        for i, (faces, c) in enumerate(groups):
            last = i == len(groups) - 1
            if last:
                fixed = []
                if before:
                    # edges shared with an earlier pass keep its node count, so both sides of the seam match
                    fixed = [e for e in set(_closure(before)) & set(_closure(faces))
                             if e[0] == 1 and e in _PASS_CACHE and gmsh.model.getType(*e) != "Line"]
                    for _, t in fixed:
                        gmsh.model.mesh.setTransfiniteCurve(t, len(_PASS_CACHE[(1, t)]))
                _mesh_faces(faces, c, last=True, loose=loose, fixed=fixed,
                            alone=not (tubes or cut) and not before and not (c and faces is swept))
            else:
                _mesh_faces(faces, c, last=False)
                before = before + faces
        for e, rims in tubes.items():
            _PASS_CACHE[e] = _tube_strip(rims)
        for e, ends in cut.items():
            _PASS_CACHE[e] = _cut_tube_strip(e, ends)
    finally:
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", curv)
        gmsh.option.setNumber("Mesh.MeshOnlyVisible", 0)
        gmsh.model.setVisibility(gmsh.model.getEntities(), 1)
        if _APEX_CB is not None:
            gmsh.model.mesh.setSizeCallback(_APEX_CB)


def _mesh_faces(faces: list, curv: float, last: bool, loose: list = (), fixed: list = (),
                alone: bool = False) -> None:
    """Display mesh of some faces. Curvature sizing costs time for every face, also for flat ones
    (a 50-segment sphere has 1250 of them), so with many plane faces these are meshed first without
    it. The triangles of every pass but the last one are kept in _PASS_CACHE (gmsh holds one mesh)."""
    planes = [e for e in faces if gmsh.model.getType(*e) == "Plane"]
    curved = [e for e in faces if e not in planes]
    if len(planes) >= 50 and curved:
        passes = [(planes, 0.0), (curved, curv)]
    else:
        passes = [(faces, curv if curved else 0.0)]
    on_curved = _closure(curved) if curved else []
    for i, (grp, c) in enumerate(passes):
        final = last and i == len(passes) - 1
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", c)
        cl = (_closure(grp) if grp else []) + (list(loose) if final else [])
        if c == 0:
            gmsh.model.mesh.removeSizeCallback()    # apex floor only matters with curvature sizing
            _resolve_planar_curves(cl, curv, skip=fixed, curved=on_curved)
        elif _APEX_CB is not None:
            gmsh.model.mesh.setSizeCallback(_APEX_CB)
        if alone and len(passes) == 1:
            gmsh.model.mesh.generate(2)       # the whole model in one go
            return
        gmsh.option.setNumber("Mesh.MeshOnlyVisible", 1)
        gmsh.model.setVisibility(gmsh.model.getEntities(), 0)
        gmsh.model.setVisibility(cl, 1)
        gmsh.model.mesh.clear()
        gmsh.model.mesh.generate(2)
        for d, t in cl:
            if final:
                _PASS_CACHE.pop((d, t), None)    # shared edges: take the (finer) last-pass discretisation
            elif d == 2:
                _PASS_CACHE[(2, t)] = _entity_tris(2, t)
            elif d == 1:
                _PASS_CACHE[(1, t)] = _curve_polyline(t)


def _mesh_skipping_bad(ctx: BuildContext) -> None:
    """One object breaks the display mesh: find it (mesh each object alone) and mesh the others."""
    def closure(dt):
        ents = set(dt)
        for d in gmsh.model.getBoundary(dt, combined=False, oriented=False, recursive=True):
            ents.add((d[0], abs(d[1])))
        for dim in (1, 2):
            for d in gmsh.model.getBoundary([x for x in dt if x[0] > dim], combined=False, oriented=False):
                ents.add((d[0], abs(d[1])))
        return list(ents)
    gmsh.option.setNumber("Mesh.MeshOnlyVisible", 1)
    try:
        everything = gmsh.model.getEntities()
        bad = []
        for name, dt in ctx.built.items():
            gmsh.model.setVisibility(everything, 0)
            gmsh.model.setVisibility(closure(dt), 1)
            gmsh.model.mesh.clear()
            try:
                gmsh.model.mesh.generate(2)
            except Exception as e:  # noqa: BLE001
                bad.append(name)
                ctx.errors[name] = f"Display tessellation failed: {e}"
        gmsh.model.setVisibility(everything, 0)
        good = [x for n, dt in ctx.built.items() if n not in bad for x in closure(dt)]
        gmsh.model.setVisibility(good, 1)
        gmsh.model.mesh.clear()
        gmsh.model.mesh.generate(2)
    finally:
        gmsh.option.setNumber("Mesh.MeshOnlyVisible", 0)
        gmsh.model.setVisibility(gmsh.model.getEntities(), 1)


SAG_TOL = 0.02              # a display edge of a cylinder face may cut at most this fraction of the radius


def _refine_cylinder(X: np.ndarray, T: np.ndarray, c, a, r: float):
    """Split the interior edges of a cylinder face that cut the circle too deep (relative sag > SAG_TOL), the new node
    on the exact cylinder. The mesh of a cut thin tube has few nodes along its length, so its triangles are long and
    connect nodes far apart in angle: their chords made the outline of the tube a zigzag and the tube a waist. Boundary
    edges stay (they are shared with the neighbouring faces), so seams still match."""
    X, T = np.asarray(X, float), np.asarray(T, np.int64)
    c, a = np.asarray(c, float), np.asarray(a, float)
    for _ in range(5):
        if len(T) == 0 or len(T) > 150000:
            break
        E = np.sort(np.stack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]], axis=1).reshape(-1, 2), axis=1)
        n = len(X)
        key = E[:, 0] * n + E[:, 1]
        uk, inv, cnt = np.unique(key, return_inverse=True, return_counts=True)
        i, j = uk // n, uk % n
        m = (X[i] + X[j]) / 2 - c
        ax = m @ a
        q = m - np.outer(ax, a)
        rd = np.linalg.norm(q, axis=1)
        mark = (cnt == 2) & (rd < (1 - SAG_TOL) * r) & (rd > 1e-12 * r)
        if not mark.any():
            break
        new = np.full(len(uk), -1, np.int64)
        idx = np.flatnonzero(mark)
        new[idx] = n + np.arange(len(idx))
        X = np.vstack([X, c + np.outer(ax[idx], a) + q[idx] / rd[idx, None] * r])
        M = new[inv].reshape(-1, 3)             # new node on edge k of every triangle, or -1
        bits = (M >= 0) @ np.array([1, 2, 4])
        parts = [T[bits == 0]]
        rot = lambda sel, s: (np.take_along_axis(T[sel], (np.arange(3)[None, :] + s[:, None]) % 3, 1),
                              np.take_along_axis(M[sel], (np.arange(3)[None, :] + s[:, None]) % 3, 1))
        for b, edge in ((1, 0), (2, 1), (4, 2)):                          # one marked edge: two triangles
            sel = bits == b
            if sel.any():
                v, mm = rot(sel, np.full(sel.sum(), edge))
                parts += [np.stack([v[:, 0], mm[:, 0], v[:, 2]], 1), np.stack([mm[:, 0], v[:, 1], v[:, 2]], 1)]
        for b, un in ((3, 2), (6, 0), (5, 1)):                            # two marked edges, edge `un` is not
            sel = bits == b
            if sel.any():
                v, mm = rot(sel, np.full(sel.sum(), (un + 1) % 3))
                A, B, C, m0, m1 = v[:, 0], v[:, 1], v[:, 2], mm[:, 0], mm[:, 1]
                d1 = np.linalg.norm(X[A] - X[m1], axis=1) <= np.linalg.norm(X[m0] - X[C], axis=1)
                parts += [np.stack([m0, B, m1], 1),
                          np.where(d1[:, None], np.stack([A, m0, m1], 1), np.stack([A, m0, C], 1)),
                          np.where(d1[:, None], np.stack([A, m1, C], 1), np.stack([m0, m1, C], 1))]
        sel = bits == 7
        if sel.any():
            v, mm = T[sel], M[sel]
            parts += [np.stack([v[:, 0], mm[:, 0], mm[:, 2]], 1), np.stack([mm[:, 0], v[:, 1], mm[:, 1]], 1),
                      np.stack([mm[:, 2], mm[:, 1], v[:, 2]], 1), mm]
        T = np.vstack(parts)
    return X, T


def _tess_object(dt: list[tuple[int, int]]) -> Tess:
    dim = max(d for d, _ in dt)
    faces = object_faces(dt)
    pts, tris, tf = [], [], []
    off = 0
    areas, normals, centers = [], [], []
    for i, f in enumerate(faces):
        X, T = _entity_tris(2, f)
        if len(T) and gmsh.model.getType(2, f) == "Cylinder":
            try:
                cyl = _cylinder_of(f)
                if cyl is not None:
                    X, T = _refine_cylinder(X, T, cyl[0], cyl[1], cyl[2])
            except Exception:  # noqa: BLE001
                pass
        pts.append(X)
        tris.append(T + off)
        tf.append(np.full(len(T), i, np.int32))
        off += len(X)
        try:
            areas.append(gmsh.model.occ.getMass(2, f))
            centers.append(tuple(gmsh.model.occ.getCenterOfMass(2, f)))
        except Exception:  # noqa: BLE001
            areas.append(0.0)
            centers.append((0.0, 0.0, 0.0))
        if len(T):
            a, b, c = X[T[:, 0]], X[T[:, 1]], X[T[:, 2]]
            n = np.cross(b - a, c - a).sum(axis=0)
            nn = np.linalg.norm(n)
            normals.append(tuple(n / nn) if nn > 0 else (0.0, 0.0, 0.0))
        else:
            normals.append((0.0, 0.0, 0.0))
    edges = [_curve_polyline(e) for e in object_edges(dt)]
    verts = []
    for v in object_vertices(dt):
        verts.append(gmsh.model.getValue(0, v, []))
    if dim == 1:
        verts = []
        for e in edges:
            if len(e):
                verts += [e[0], e[-1]]
    vol = 0.0
    if dim == 3:
        vol = sum(gmsh.model.occ.getMass(3, t) for d, t in dt if d == 3)
    P = np.vstack(pts).astype(np.float64) if pts else np.zeros((0, 3))
    allp = np.vstack([P] + [e for e in edges if len(e)]) if (len(P) or edges) else np.zeros((1, 3))
    bbox = (*allp.min(axis=0), *allp.max(axis=0)) if len(allp) else (0,) * 6
    return Tess(points=P, tris=np.vstack(tris).astype(np.int64) if tris else np.zeros((0, 3), np.int64),
                tri_face=np.concatenate(tf) if tf else np.zeros(0, np.int32), edges=edges,
                vertices=np.asarray(verts, float).reshape(-1, 3), dim=dim, bbox=tuple(bbox),
                face_area=areas, face_normal=normals, face_center=centers, volume=vol)


def object_key(design: Design, obj: GeoObject, ev: Evaluator) -> str:
    """Cache key covering everything an object's shape depends on."""
    def hist(o: GeoObject, seen: set) -> list:
        res = [o.name, o.orientation, [(c.kind, c.props, c.suppressed) for c in o.history]]
        for c in o.history:
            # every command that builds other objects: Unite/Subtract/Intersect, and SweepAlongPath, Connect and
            # Imprint (their path, profiles or imprinted objects); a changed path rebuilds the sweep
            for t in c.props.get("Tools", "").split(","):
                t = t.strip()
                if t and design.has_obj(t) and t not in seen:
                    seen.add(t)
                    res.append(hist(design.obj(t), seen))
        return res
    shape = json.dumps([hist(obj, {obj.name}), design.units,
                        [(c.name, c.reference, c.props) for c in design.coord_systems]], sort_keys=True, default=str)
    # only the variables the shape uses (directly or through other variables): with all of them in the key, a change of
    # any variable rebuilt and tessellated every object of the model (#655)
    from ..model.expr import used_variables
    payload = [shape, sorted(used_variables(ev.variables, shape).items())]
    return hashlib.sha1(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


# ---- display tessellation cache for imported (STL) objects ---------------------------------------
def _tess_cache_file(design: Design, obj: GeoObject, ev: Evaluator, quality: str) -> Path | None:
    """Imported faceted objects take long to tessellate (thousands of faces); their display mesh is
    kept on disk, keyed by the object definition and the imported file's size and date."""
    imports = [c for c in obj.history if c.kind == "Import"]
    if not imports:
        return None
    stamp = []
    for c in imports:
        try:
            st = Path(c.props.get("File", "")).stat()
            stamp.append((st.st_size, st.st_mtime_ns))
        except OSError:
            return None
    key = hashlib.sha1((object_key(design, obj, ev) + quality + str(stamp) + "v2").encode()).hexdigest()[:24]
    return Path.home() / ".hertzon" / "tess_cache" / f"{key}.npz"


def save_tess(path: Path, t: Tess) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lens = np.array([len(e) for e in t.edges], np.int64)
        E = np.vstack([e for e in t.edges if len(e)]) if len(lens) and lens.sum() else np.zeros((0, 3))
        tmp = path.with_suffix(".tmp.npz")
        np.savez(tmp, points=t.points, tris=t.tris, tri_face=t.tri_face, edges=E, edge_len=lens,
                 vertices=t.vertices, dim=np.array([t.dim]), bbox=np.array(t.bbox, float),
                 face_area=np.array(t.face_area, float), face_normal=np.array(t.face_normal, float).reshape(-1, 3),
                 face_center=np.array(t.face_center, float).reshape(-1, 3), volume=np.array([t.volume]))
        tmp.replace(path)
    except OSError:
        pass


def load_tess(path: Path) -> Tess | None:
    try:
        with np.load(path) as d:
            off = np.r_[0, np.cumsum(d["edge_len"])]
            E = d["edges"]
            return Tess(points=d["points"], tris=d["tris"], tri_face=d["tri_face"],
                        edges=[E[a:b] for a, b in zip(off[:-1], off[1:])], vertices=d["vertices"],
                        dim=int(d["dim"][0]), bbox=tuple(float(x) for x in d["bbox"]),
                        face_area=[float(x) for x in d["face_area"]],
                        face_normal=[tuple(x) for x in d["face_normal"]],
                        face_center=[tuple(x) for x in d["face_center"]], volume=float(d["volume"][0]))
    except (OSError, KeyError, ValueError):
        return None
