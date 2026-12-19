"""PEC backing of wave ports.

A wave port solves the modes of its face and absorbs them there. It needs the field on one side only: the other
side has to be closed, by metal (a PEC body behind the port) or by the end of the solved region (a port on an
outer face of the model). With air on both sides (a port sheet in the middle of the air, which is where every
port ends up when Auto Open pads the model on all sides) the field passes the port into the air behind it, the
port mode is not the mode of the line and the S-parameters drift from pass to pass (#723).

``interior_wave_ports`` finds such ports from the display tessellation (point-in-solid tests a hair in front of
and behind the port face), ``backing_plan`` proposes a PEC box behind the port (side away from the model, a
thickness of a tenth of the port) and ``add_backing`` creates it. A PEC solid on the port is made a void by the
solver, which backs the port as metal. The other way is a closed model: ``closing_plan`` / ``close_at_port`` end
the air region at the port plane (no padding on that side, the open boundary off that face; Auto Open becomes an
explicit region), possible when nothing of the model lies beyond the port plane.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .design import Design, FaceRef, GeoObject
from .expr import ExprError, split_list

AXES = "XYZ"
SIZE_KEYS = ("XSize", "YSize", "ZSize")
# irrational ray direction: never parallel to a face or edge of an axis-aligned model
_RAY = np.array([0.5773502691896258, 0.4142135623730951, 0.7034573128513817])
_RAY /= np.linalg.norm(_RAY)


@dataclass
class PortFace:
    """The triangles of a port and what lies in front of and behind it."""
    tris: np.ndarray                  # (M, 3, 3) metres
    normal: np.ndarray                # unit normal (area weighted)
    center: np.ndarray
    lo: np.ndarray
    hi: np.ndarray
    samples: np.ndarray               # points on the face
    planar: bool
    objects: set[str] = field(default_factory=set)


@dataclass
class Backing:
    """A PEC box behind a wave port: CreateBox properties (design units, expressions where the port sheet has
    them) and the box in metres for the preview."""
    port: str
    axis: int                         # 0, 1, 2: normal of the port
    side: int                         # +1 / -1: the box lies on this side of the port plane
    thickness: str
    props: dict[str, str]
    lo: np.ndarray
    hi: np.ndarray
    default_side: int
    orientation: str = "Global"       # coordinate system of the box (that of the port sheet it follows)

    @property
    def side_label(self) -> str:
        return f"{'+' if self.side > 0 else '-'}{AXES[self.axis]}"


def _tris(tess: dict, ref: FaceRef) -> np.ndarray | None:
    t = tess.get(ref.obj)
    if t is None:
        return None
    tri = np.asarray(t.tris)
    if ref.face >= 0:
        tri = tri[np.asarray(t.tri_face) == ref.face]
    if not len(tri):
        return None
    return np.asarray(t.points, float)[tri]


def port_face(tess: dict, a) -> PortFace | None:
    """Triangles, normal and sample points of the faces of a port (faces and whole sheets)."""
    refs = list(a.faces) + [FaceRef(o) for o in a.objects]
    parts = [x for x in (_tris(tess, r) for r in refs) if x is not None]
    if not parts:
        return None
    T = np.concatenate(parts)
    cr = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    area = np.linalg.norm(cr, axis=1)
    keep = area > area.max() * 1e-9
    T, cr, area = T[keep], cr[keep], area[keep]
    # orient every triangle like the first (sheets of several faces may be wound differently)
    ref_n = cr[np.argmax(area)] / area.max()
    sgn = np.where(cr @ ref_n < 0, -1.0, 1.0)
    n = (cr * sgn[:, None]).sum(axis=0)
    n /= np.linalg.norm(n) or 1.0
    planar = bool(np.all(np.abs((cr / area[:, None]) @ n) > 1 - 1e-6))
    cen = T.mean(axis=1)
    # evenly spread triangles, biggest first so that the samples cover the face
    order = np.argsort(-area)
    pick = order[np.linspace(0, len(order) - 1, min(len(order), 24)).astype(int)]
    P = T.reshape(-1, 3)
    return PortFace(T, n, (cen * area[:, None]).sum(axis=0) / area.sum(), P.min(axis=0), P.max(axis=0),
                    np.unique(cen[pick], axis=0), planar, {r.obj for r in refs})


def inside(t, pts: np.ndarray) -> np.ndarray:
    """Points inside the closed surface of a solid's tessellation (parity of ray crossings)."""
    pts = np.atleast_2d(np.asarray(pts, float))
    out = np.zeros(len(pts), bool)
    lo, hi = np.asarray(t.bbox[:3], float), np.asarray(t.bbox[3:], float)
    cand = np.all((pts >= lo - 1e-12) & (pts <= hi + 1e-12), axis=1)
    if not cand.any():
        return out
    V = np.asarray(t.points, float)[np.asarray(t.tris)]
    v0, e1, e2 = V[:, 0], V[:, 1] - V[:, 0], V[:, 2] - V[:, 0]
    h = np.cross(_RAY, e2)
    det = np.einsum("ij,ij->i", e1, h)
    ok = np.abs(det) > 1e-30
    v0, e1, e2, h, det = v0[ok], e1[ok], e2[ok], h[ok], det[ok]
    inv = 1.0 / det
    for i in np.nonzero(cand)[0]:
        s = pts[i] - v0
        u = np.einsum("ij,ij->i", s, h) * inv
        q = np.cross(s, e1)
        v = (q @ _RAY) * inv
        d = np.einsum("ij,ij->i", e2, q) * inv
        hit = (u >= 0) & (v >= 0) & (u + v <= 1) & (d > 0)
        out[i] = bool(np.count_nonzero(hit) % 2)
    return out


def _solids(project, design: Design, tess: dict) -> tuple[list, list]:
    """(conductors, other solids) of the model as tessellations: a conductor (PEC or a metal the solver treats
    by its surface, or a solid with Perfect E on all faces) closes the side of a port."""
    from .materials import is_conductor
    pec_objs = {o for b in design.boundaries if b.enabled and b.kind == "Perfect E" for o in b.objects}
    cond, other = [], []
    for o in design.live_objects():
        t = tess.get(o.name)
        if not o.model or t is None or t.dim != 3:      # a port on a face of a solid keeps that solid
            continue
        try:
            metal = is_conductor(project.material(o.material))
        except KeyError:
            metal = False
        (cond if metal or o.name in pec_objs else other).append(t)
    return cond, other


def _auto_open(design: Design) -> bool:
    return design.settings.get("AutoOpen", "Off") != "Off"


def side_closed(project, design: Design, tess: dict, pf: PortFace, side: int,
                solids: tuple[list, list] | None = None) -> bool:
    """True when every point a hair behind the port face on this side is metal or outside the solved region."""
    cond, other = solids or _solids(project, design, tess)
    eps = 1e-4 * float(np.linalg.norm(pf.hi - pf.lo)) or 1e-9
    q = pf.samples + side * eps * pf.normal
    metal = np.zeros(len(q), bool)
    for t in cond:
        metal |= inside(t, q)
    if _auto_open(design):
        return bool(metal.all())        # the padded air box is all around the model
    solved = np.zeros(len(q), bool)
    for t in other:
        solved |= inside(t, q)
    return bool(np.all(metal | ~solved))


def interior_wave_ports(project, design: Design, tess: dict) -> list[str]:
    """Wave ports with the solved region on both sides (no metal behind them, not on an outer face)."""
    out = []
    solids = None
    for e in design.ports():
        if e.kind != "Wave Port":
            continue
        pf = port_face(tess, e)
        if pf is None:
            continue
        solids = solids or _solids(project, design, tess)
        if not side_closed(project, design, tess, pf, 1, solids) and \
                not side_closed(project, design, tess, pf, -1, solids):
            out.append(e.name)
    return out


def interior_message(name: str, design: Design) -> str:
    where = ("inside the air that Auto Open adds on all sides of the model" if _auto_open(design)
             else "inside the solved region")
    return (f"Wave port '{name}' lies {where}, with the field on both sides of it. A wave port needs metal behind "
            "it or has to lie on an outer face of the model; otherwise the port mode is wrong and the "
            "S-parameters do not converge. Add a PEC backing or end the air at the port plane (closed model): "
            "port Properties, tab PEC Backing.")


# ------------------------------------------------------------------------------------------------------------
# backing box
# ------------------------------------------------------------------------------------------------------------
def _fmt(x: float) -> str:
    return f"{float(f'{x:.6g}'):g}"


def suggested_thickness(pf: PortFace, unit_scale: float, units: str) -> str:
    """A tenth of the smaller side of the port, one significant digit, in design units."""
    ext = np.sort(pf.hi - pf.lo)[1:]           # the two in-plane sizes of a planar port
    v = max(float(ext[0]), 1e-12) / 10 / unit_scale
    e = 10 ** np.floor(np.log10(v))
    return f"{_fmt(round(v / e) * e)}{units}"


def _model_center(design: Design, tess: dict, skip: set[str]) -> np.ndarray | None:
    boxes = [np.asarray(tess[o.name].bbox, float) for o in design.live_objects()
             if o.model and o.name not in skip and o.name in tess]
    if not boxes:
        return None
    b = np.asarray(boxes)
    return (b[:, :3].min(axis=0) + b[:, 3:].max(axis=0)) / 2


def default_side(project, design: Design, tess: dict, pf: PortFace, axis: int) -> int:
    """The side away from the model: the one with no solid right behind the port, else away from the centre."""
    cond, other = _solids(project, design, tess)
    eps = 1e-4 * float(np.linalg.norm(pf.hi - pf.lo)) or 1e-9
    n = np.zeros(3)
    n[axis] = 1.0
    count = []
    for s in (1, -1):
        q = pf.samples + s * eps * n
        hit = np.zeros(len(q), bool)
        for t in cond + other:
            hit |= inside(t, q)
        count.append(int(hit.sum()))
    if count[0] != count[1]:
        return 1 if count[0] < count[1] else -1
    c = _model_center(design, tess, pf.objects)
    if c is None:
        return -1
    return 1 if pf.center[axis] >= c[axis] else -1


def _sheet(design: Design, a) -> GeoObject | None:
    """The rectangle a port is assigned to, when its sizes are still the ones it was drawn with."""
    names = list(a.objects) + [f.obj for f in a.faces if f.face < 0]
    if len(names) != 1 or a.faces and a.objects or any(f.face >= 0 for f in a.faces):
        return None
    try:
        o = design.obj(names[0])
    except KeyError:
        return None
    if len(o.history) != 1 or o.history[0].kind != "CreateRectangle":
        return None
    return o


def _is_number(s: str) -> bool:
    try:
        float(s)
        return True
    except ValueError:
        return False


def _length_expr(ev, s: str, units: str) -> str:
    """s as an expression with a length unit: a value without a unit is in design units, but next to a value
    with a unit it would be read in metres (#781: ``-10-0.4mm`` is -10.0004 m)."""
    if ev._eval(s)[1]:
        return s
    return f"{s}{units}" if _is_number(s) else f"({s})*1{units}"


def _minus(a: str, b: str, ev=None, units: str = "") -> str:
    """a - b of two lengths, with both in the same units when only one of them has a unit."""
    if ev is not None and units:
        ua, ub = ev._eval(a)[1], ev._eval(b)[1]
        if ua != ub:
            a, b = _length_expr(ev, a, units), _length_expr(ev, b, units)
    wrap = lambda s: s if s.replace(".", "").replace("_", "").isalnum() else f"({s})"
    return f"{a}-{wrap(b)}"


def _sheet_frame(design: Design, o: GeoObject, ev, axis: int, side: int) -> tuple[int, int] | None:
    """(axis, side) of the box behind the port in the coordinate system of the port sheet o, None when the
    sheet's normal is not that axis there."""
    from . import coordsys
    try:
        _, R = coordsys.frame(design, o.orientation or "Global", ev)
    except (KeyError, ValueError):
        return None
    d = np.zeros(3)
    d[axis] = side
    dl = np.asarray(R, float).T @ d
    la = int(np.argmax(np.abs(dl)))
    if abs(dl[la]) < 1 - 1e-6 or o.history[0].props.get("Axis", "Z") != AXES[la]:
        return None
    return la, 1 if dl[la] > 0 else -1


def backing_plan(project, design: Design, tess: dict, a, thickness: str | None = None,
                 side: int = 0) -> Backing:
    """The PEC box behind wave port ``a``: ``side`` 0 picks the side away from the model."""
    pf = port_face(tess, a)
    if pf is None:
        raise ValueError(f"Port '{a.name}' has no faces in the model")
    axis = int(np.argmax(np.abs(pf.normal)))
    if not pf.planar or abs(pf.normal[axis]) < 1 - 1e-6:
        raise ValueError(f"Port '{a.name}' is not a flat face normal to X, Y or Z: draw the backing box by hand")
    ev = design.evaluator(project)
    scale = ev.unit_scale
    units = design.units
    thickness = (thickness or "").strip() or suggested_thickness(pf, scale, units)
    t = ev.length(thickness)
    if t <= 0:
        raise ExprError("The thickness must be greater than zero")
    dflt = default_side(project, design, tess, pf, axis)
    side = side or dflt
    c = float(pf.lo[axis] + pf.hi[axis]) / 2
    lo, hi = pf.lo.copy(), pf.hi.copy()
    lo[axis], hi[axis] = (c, c + t) if side > 0 else (c - t, c)
    o = _sheet(design, a)
    local = _sheet_frame(design, o, ev, axis, side) if o is not None else None
    orientation = "Global"
    if local is not None:
        # the box follows the expressions of the port sheet, in the sheet's coordinate system
        la, ls = local
        p = o.history[0].props
        pos = split_list(p.get("Position", "0,0,0"))
        sizes = [p.get(k, "1") for k in SIZE_KEYS]
        if ls < 0:
            pos[la] = _minus(pos[la], thickness, ev, units)
        sizes[la] = thickness
        orientation = o.orientation or "Global"
    else:
        pos = [_fmt(v / scale) for v in lo]
        sizes = [_fmt((h - l) / scale) for l, h in zip(lo, hi)]
        sizes[axis] = thickness
        if side < 0:
            pos[axis] = _minus(_fmt(c / scale), thickness, ev, units)
    props = {"Position": ",".join(pos), **dict(zip(SIZE_KEYS, sizes))}
    return Backing(a.name, axis, side, thickness, props, lo, hi, dflt, orientation)


def add_backing(design: Design, plan: Backing, name: str | None = None) -> GeoObject:
    """The PEC box of ``plan`` in the model (in the coordinate system of the port sheet it follows)."""
    o = design.add_object("CreateBox", name or f"{plan.port}_Backing", material="pec", **plan.props)
    o.orientation = plan.orientation
    return o


def backed_by(project, design: Design, tess: dict, a) -> list[str]:
    """Metal solids right behind the port (on either side)."""
    pf = port_face(tess, a)
    if pf is None:
        return []
    from .materials import is_conductor
    eps = 1e-4 * float(np.linalg.norm(pf.hi - pf.lo)) or 1e-9
    q = np.concatenate([pf.samples + eps * pf.normal, pf.samples - eps * pf.normal])
    out = []
    for o in design.live_objects():
        t = tess.get(o.name)
        if not o.model or t is None or t.dim != 3:
            continue
        try:
            if not is_conductor(project.material(o.material)):
                continue
        except KeyError:
            continue
        if inside(t, q).any():
            out.append(o.name)
    return out


# ------------------------------------------------------------------------------------------------------------
# closing the model at the port plane
# ------------------------------------------------------------------------------------------------------------
OPEN_KINDS = ("Radiation", "PML", "Layered Impedance", "Finite Conductivity", "Perfect H", "Impedance")


@dataclass
class Closing:
    """The other way to close a wave port: the air region ends at the port plane, so the port lies on an outer
    face of the model. ``region``: the region object that loses its padding on ``key`` (with Auto Open: None, an
    explicit region with the padding of Auto Open replaces it)."""
    port: str
    key: str                          # "+X", "-Y", ...: the side of the model the port closes
    region: str | None
    padding: str                      # Auto Open: the padding of the new region on the other sides (design units)
    boundary: str                     # Auto Open: the open boundary of the new region

    @property
    def face(self) -> int:
        """Face index of the region box on that side (OCC box: -X, +X, -Y, +Y, -Z, +Z)."""
        return 2 * AXES.index(self.key[1]) + (1 if self.key[0] == "+" else 0)


def _model_bbox(design: Design, tess: dict) -> np.ndarray | None:
    """Bounding box of the objects the region is padded around (the region objects themselves left out)."""
    boxes = [np.asarray(tess[o.name].bbox, float) for o in design.live_objects()
             if o.model and o.name in tess and o.history[0].kind != "CreateRegion"]
    if not boxes:
        return None
    b = np.asarray(boxes)
    return np.r_[b[:, :3].min(axis=0), b[:, 3:].max(axis=0)]


def _auto_padding(project, design: Design) -> tuple[float, str]:
    """Padding (m) and open boundary of the air box that Auto Open builds (as solver/bridge.build_auto_open)."""
    ev = design.evaluator(project)
    st = design.settings
    if st.get("AutoOpen") == "Auto Open - Filter":
        return ev.length(st.get("FilterAirMargin", "12mm") or "12mm"), "Radiation"
    kind = "PML" if st.get("AutoOpenBoundary", "Auto") == "PML" else "Radiation"
    pad = str(st.get("AutoOpenPadding", "") or "").strip()
    if pad:
        return ev.length(pad), kind
    from ..solver.bridge import lowest_frequency
    fs = []
    for s in design.setups:
        try:
            fs.append(lowest_frequency(design, s, ev))
        except Exception:  # noqa: BLE001
            pass
    lam = 299792458.0 / (min(fs) if fs else 1e9)
    return (lam / 4 if kind == "PML" else lam / 3), kind


def closing_plan(project, design: Design, tess: dict, a) -> Closing:
    """Ending the air at the plane of wave port ``a``. Possible when the port is a flat face normal to X, Y or Z
    on the outside of the model's bounding box: nothing of the model lies beyond the port plane."""
    pf = port_face(tess, a)
    if pf is None:
        raise ValueError(f"Port '{a.name}' has no faces in the model")
    axis = int(np.argmax(np.abs(pf.normal)))
    if not pf.planar or abs(pf.normal[axis]) < 1 - 1e-6:
        raise ValueError(f"Port '{a.name}' is not a flat face normal to X, Y or Z")
    bb = _model_bbox(design, tess)
    if bb is None:
        raise ValueError("The model is empty")
    c = float(pf.lo[axis] + pf.hi[axis]) / 2
    tol = 1e-6 * float(np.max(bb[3:] - bb[:3]) or 1.0)
    if abs(c - bb[3 + axis]) <= tol:
        key = "+" + AXES[axis]
    elif abs(c - bb[axis]) <= tol:
        key = "-" + AXES[axis]
    else:
        raise ValueError(f"Parts of the model lie beyond the plane of port '{a.name}': the air cannot end there. "
                         "Use the PEC backing, or move the port to the end of the model.")
    regions = [o for o in design.live_objects() if o.model and o.history[0].kind == "CreateRegion"]
    if regions:
        return Closing(a.name, key, regions[0].name, "", "")
    if not _auto_open(design):
        raise ValueError("The model has no air region to end at the port plane")
    margin, kind = _auto_padding(project, design)
    pad = _fmt(margin / design.evaluator(project).unit_scale) + design.units
    return Closing(a.name, key, None, pad, kind)


def close_at_port(project, design: Design, plan: Closing) -> str:
    """Ends the air region at the port plane: the region gets no padding on that side and its open boundary
    leaves that face. With Auto Open an explicit region with the padding of Auto Open (fixed from now on) and
    its open boundary on the other faces takes its place. Returns a message for the log."""
    from .design import Assignment
    from . import schema
    if plan.region is not None:
        r = design.obj(plan.region)
        r.history[0].props[plan.key] = "0"
        for b in design.boundaries:
            if not b.enabled or b.kind not in OPEN_KINDS:
                continue
            listed = [f.face for f in b.faces if f.obj == r.name]
            if r.name not in b.objects and not listed:
                continue
            keep = set(range(6)) if (r.name in b.objects or -1 in listed) else set(listed)
            keep.discard(plan.face)
            b.objects = [o for o in b.objects if o != r.name]
            b.faces = [f for f in b.faces if f.obj != r.name] + [FaceRef(r.name, i) for i in sorted(keep)]
        return f"Region '{r.name}': no padding on {plan.key}, so port '{plan.port}' lies on its outer face"
    pr = {"PaddingType": "Absolute Offset"}
    for ax in AXES:
        for s in "+-":
            pr[s + ax] = "0" if s + ax == plan.key else plan.padding
    old = design.settings.get("AutoOpen", "Off")
    reg = design.add_object("CreateRegion", name=design.unique_name("Region"), material="air", **pr)
    bnd = Assignment(design.unique_name(plan.boundary), plan.boundary, schema.defaults(schema.BOUNDARIES[plan.boundary]),
                     faces=[FaceRef(reg.name, i) for i in range(6) if i != plan.face])
    design.boundaries.append(bnd)
    design.settings["AutoOpen"] = "Off"
    return (f"{old} replaced by the region '{reg.name}' (padding {plan.padding}, none on {plan.key}) with a "
            f"{plan.boundary} boundary '{bnd.name}': port '{plan.port}' lies on its outer face")

