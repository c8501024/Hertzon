"""3D modeler window: VTK view with picking, highlighting, drawing and overlays."""
from __future__ import annotations

import math
import time
import types
from dataclasses import dataclass, field

import numpy as np
import pyvista as pv
from . import theme
from . import vtk_classes as vtk
from pyvistaqt import QtInteractor
from PySide6.QtCore import Qt, Signal, QPoint
from PySide6.QtWidgets import QApplication, QWidget, QVBoxLayout

from .doc import Document, Pick
from .viewcube import FACES, ViewCube
from ..model.schema import BOUNDARY_COLORS, EXCITATION_COLORS, STATIC_BOUNDARY_COLORS, MS_BOUNDARY_COLORS
from ..model.materials import normalize_color
from ..model.arcs import angular_arc


def _alt_key() -> bool:
    """Alt held now. VTK's Qt interactor only passes Ctrl and Shift on, so its GetAltKey() is always false."""
    from PySide6.QtWidgets import QApplication
    return bool(QApplication.queryKeyboardModifiers() & Qt.AltModifier)

HIGHLIGHT = "#e8b04a"          # selected objects, faces, edges
HIGHLIGHT_METAL = "#ffcf66"    # selected conductors: brighter than copper
SEL_EDGE = "#b06f00"           # dark gold outline of the selection: easy to see what was hit
HOVER = "#ffb000"              # pre-highlight under the mouse
BACKGROUND = ("#dfe3e8", "#f1f3f6")        # 3D view, bottom and top
# the colours of the 3D view the user can change (Tools > Options > Modeler), with their defaults (#757)
APPEARANCE = {"selection": HIGHLIGHT, "outline": SEL_EDGE, "bg_bottom": BACKGROUND[0], "bg_top": BACKGROUND[1]}
DARK_BACKGROUND = ("#22262e", "#353b47")   # the default background of the dark theme
LEGEND = ("#000000", "#ffffff", "#737a8c")        # colour bar: text, box, frame
LEGEND_DARK = ("#e8ebf0", "#1c2027", "#4d5566")   # on a dark background
PRESELECT = "#ffd27f"
PLANE_NORMAL = {"XY": 2, "YZ": 0, "XZ": 1, "ZX": 1}     # names XZ; ZX kept for old settings


def appearance_defaults() -> dict:
    """The default colours of the 3D view in the theme of this run."""
    if not theme.dark:
        return dict(APPEARANCE)
    return APPEARANCE | {"bg_bottom": DARK_BACKGROUND[0], "bg_top": DARK_BACKGROUND[1]}


def appearance_group() -> str:
    """Where the settings keep the colours the user chose: each theme has its own."""
    return "appearance_dark" if theme.dark else "appearance"


def _rgb(color: str):
    color = normalize_color(color).lstrip("#")
    return tuple(int(color[i:i + 2], 16) / 255 for i in (0, 2, 4))


def scene_stamp(plotter) -> tuple:
    """A stamp that changes whenever the picture of the plotter can change: the renderers, their cameras and
    lights, and every prop with its property, mapper and input data (VTK modification times)."""
    stamp = []
    for ren in plotter.renderers:
        cam = ren.GetActiveCamera()
        stamp += [ren.GetMTime(), cam.GetMTime() if cam is not None else 0]
        lights = ren.GetLights()
        lights.InitTraversal()
        for _ in range(lights.GetNumberOfItems()):
            stamp.append(lights.GetNextItem().GetMTime())
        props = ren.GetViewProps()
        props.InitTraversal()
        for _ in range(props.GetNumberOfItems()):
            prop = props.GetNextProp()
            stamp.append(prop.GetRedrawMTime() if hasattr(prop, "GetRedrawMTime") else prop.GetMTime())
            stamp.append(prop.GetVisibility())
    return tuple(stamp)


def render_on_change(plotter) -> None:
    """Keep the auto-update timer of a pyvistaqt plotter (it catches changes made without a render call) but
    render only when the scene changed since the last render. Rendering an unchanged scene five times a second
    kept the CPU busy while Hertzon was idle (several percent with anti-aliasing and sorted translucency)."""
    timer = getattr(plotter, "render_timer", None)
    if timer is None or not timer.isActive():
        return
    try:
        timer.timeout.disconnect(plotter._auto_render)
    except (RuntimeError, TypeError, AttributeError):
        return
    state = {"last": None}

    def drawn(*_args):
        # the stamp of what was drawn, taken when the render has finished: observers on the render's start
        # (scale bar, triad, clipping range) change the scene during the render, and the render itself runs
        # later than the request (Qt paints on its next pass). A stamp taken at the request would always
        # differ from the next tick's and draw the unchanged scene again and again.
        try:
            state["last"] = scene_stamp(plotter)
        except Exception:  # noqa: BLE001
            state["last"] = None

    def tick():
        try:
            now = scene_stamp(plotter)
        except Exception:  # noqa: BLE001  (half-closed plotter: let pyvistaqt decide)
            plotter._auto_render()
            return
        if now != state["last"]:
            plotter._auto_render()

    try:
        plotter.render_window.AddObserver("EndEvent", drawn)
    except AttributeError:
        timer.timeout.connect(plotter._auto_render)     # no render window to watch: keep pyvistaqt's timer
        return
    timer.timeout.connect(tick)


def sorted_translucency(plotter) -> bool:
    """Blend translucent surfaces depth-correctly under SSAA.

    With a render pass such as SSAA, VTK draws through plain render steps whose translucent pass blends
    the cells in mesh order without depth sorting. A closed translucent surface (the 3D radiation pattern)
    then shows a sharp seam along a meridian where the order of front and back cells flips. An order
    independent translucent pass in the render steps blends them correctly, as without SSAA."""
    try:
        from vtkmodules.vtkRenderingOpenGL2 import vtkOrderIndependentTranslucentPass
        steps = plotter.renderer._render_passes._pass_collection.GetItemAsObject(0)
        if steps is None or not hasattr(steps, "SetTranslucentPass"):
            return False
        if isinstance(steps.GetTranslucentPass(), vtkOrderIndependentTranslucentPass):
            return True
        oit = vtkOrderIndependentTranslucentPass()
        oit.SetTranslucentPass(steps.GetTranslucentPass())
        steps.SetTranslucentPass(oit)
        return True
    except Exception:  # noqa: BLE001 - private pyvista API; without it only the seam remains
        return False


@dataclass
class ObjActors:
    surface: object = None
    edges: object = None
    vertices: object = None
    mesh: pv.PolyData | None = None
    edge_mesh: pv.PolyData | None = None
    tess_id: int = 0
    dim: int = 3
    depth_level: int = -1           # polygon offset level of a solid, see ModelerView._depth_order


@dataclass
class DrawState:
    kind: str
    phases: int
    points: list = field(default_factory=list)
    preview: object = None
    current: np.ndarray | None = None
    seg_mode: str = "Line"                         # polyline segment type for the next points (edge type)
    modes: list = field(default_factory=list)     # segment type of every point after the first
    sweep: float = 0.0                             # center point arc: angle swept so far (rad, follows the cursor)
    sweep_ref: float = 0.0                         # its cursor angle at the last update
    ghost: list = field(default_factory=list)     # objects shown moved/mirrored while an operation is drawn


DRAW_PHASES = {"CreateBox": 3, "CreateCylinder": 3, "CreateCone": 4, "CreateSphere": 2, "CreateTorus": 3,
               "CreateRegularPolyhedron": 3, "CreateRectangle": 2, "CreateCircle": 2, "CreateEllipse": 3,
               "CreateRegularPolygon": 2, "CreatePolyline": 999, "Measure": 2,
               "MeasurePosition": 1, "MeasureAngle": 3,
               "OpMove": 2, "OpDupLine": 2, "OpMirror": 2, "OpDupMirror": 2,
               "CSOffset": 1, "CSRotated": 2, "CSBoth": 3, "IntegrationLine": 2,
               "PlaceComponent": 1}
# interactive operations on selected objects (Move / Duplicate Along Line / Mirror by clicking points)
OP_KINDS = {"OpMove", "OpDupLine", "OpMirror", "OpDupMirror"}
# drawn in global coordinates with free 3D points (not held to the plane of the first point)
FREE_KINDS = OP_KINDS | {"IntegrationLine", "PlaceComponent"}
# phases that move along the plane normal instead of in the plane
HEIGHT_PHASE = {"CreateBox": {2}, "CreateCylinder": {2}, "CreateCone": {3}, "CreateRegularPolyhedron": {2}}


SNAP_MODES = ("grid", "vertex", "edge_center", "face_center", "quadrant", "arc_center", "on_edge")
SNAP_LABELS = {"grid": "Grid", "vertex": "Vertex", "edge_center": "Edge Center", "face_center": "Face Center",
               "quadrant": "Quadrant", "arc_center": "Arc Center", "on_edge": "On Edge"}
# snap modes of versions before On Edge: settings that list only these never saw a newer mode, which then starts on
SNAP_MODES_V1 = ("grid", "vertex", "edge_center", "face_center", "quadrant", "arc_center")
# priority bonus in pixels: a vertex wins over an edge center at nearly the same spot, and so on
SNAP_PRIORITY = {"vertex": 0.0, "edge_center": 2.0, "quadrant": 2.0, "arc_center": 3.0, "face_center": 4.0}


def _seg_dist(q: np.ndarray, P: np.ndarray) -> float:
    """Distance of point q to the polyline P."""
    A, B = P[:-1], P[1:]
    d = B - A
    L2 = np.einsum("ij,ij->i", d, d)
    t = np.clip(np.einsum("ij,ij->i", q - A, d) / np.where(L2 > 0, L2, 1), 0, 1)
    return float(np.min(np.linalg.norm(A + d * t[:, None] - q, axis=1)))


def _circle(E: np.ndarray):
    """Centre, radius and normal when the polyline E lies on a circle, else None."""
    if len(E) < 4:
        return None
    closed = np.linalg.norm(E[0] - E[-1]) < 1e-9 * (1 + np.abs(E).max())
    i = len(E) // 3 if closed else len(E) // 2
    j = 2 * len(E) // 3 if closed else len(E) - 1
    a, b, c = E[0], E[i], E[j]
    ab, ac = b - a, c - a
    nrm = np.cross(ab, ac)
    nn = float(nrm @ nrm)
    if nn <= 1e-24 * max(float(ab @ ab), 1e-300) ** 2:
        return None
    ctr = a + (np.cross(nrm, ab) * (ac @ ac) + np.cross(ac, nrm) * (ab @ ab)) / (2 * nn)
    r = np.linalg.norm(E - ctr, axis=1)
    R = float(r.mean())
    if R <= 0 or np.ptp(r) > 1e-3 * R:
        return None
    return ctr, R, nrm / math.sqrt(nn)


def snap_candidates(t) -> dict[str, np.ndarray]:
    """Snap points of one tessellated object per snap mode (cached by the caller)."""
    out = {"vertex": np.asarray(t.vertices, float).reshape(-1, 3)}
    mids, centers, quads = [], [], []
    for E in t.edges:
        E = np.asarray(E, float)
        if len(E) < 2:
            continue
        seg = np.linalg.norm(np.diff(E, axis=0), axis=1)
        L = float(seg.sum())
        if L <= 0:
            continue
        circ = _circle(E)
        closed = np.linalg.norm(E[0] - E[-1]) <= 1e-9 * (1 + np.abs(E).max())
        if not closed:
            cum = np.concatenate([[0.0], np.cumsum(seg)])
            k = min(int(np.searchsorted(cum, L / 2)), len(E) - 1)
            k = max(k, 1)
            f = (L / 2 - cum[k - 1]) / max(seg[k - 1], 1e-300)
            mids.append(E[k - 1] + f * (E[k] - E[k - 1]))
        if circ is not None:
            ctr, R, nrm = circ
            centers.append(ctr)
            for e in np.eye(3):
                u = e - (e @ nrm) * nrm
                if np.linalg.norm(u) < 1e-6:
                    continue
                u = u / np.linalg.norm(u)
                for q in (ctr + R * u, ctr - R * u):
                    if _seg_dist(q, E) < 0.02 * R:
                        quads.append(q)
    out["edge_center"] = np.array(mids).reshape(-1, 3)
    out["arc_center"] = np.array(centers).reshape(-1, 3)
    out["quadrant"] = np.unique(np.round(np.array(quads).reshape(-1, 3), 12), axis=0)
    out["face_center"] = np.asarray(t.face_center, float).reshape(-1, 3) if t.dim >= 2 else np.zeros((0, 3))
    return out



def _vtk_matrix(O, R):
    m = vtk.vtkMatrix4x4()
    for i in range(3):
        for j in range(3):
            m.SetElement(i, j, float(R[i, j]))
        m.SetElement(i, 3, float(O[i]))
    return m


class WorkingCSActor:
    """draws the working coordinate system as an axis triad at its origin, the same screen size
    at every zoom (red X, green Y, blue Z).

    The renderer should be a layer drawn over the model (ModelerView._top_layer): the X/Y/Z captions are
    2D text that is never hidden, so with the shafts depth tested against the model they vanished inside
    a solid at the origin and the captions floated on its faces, away from any visible axis."""
    PIXELS = 70

    def __init__(self, renderer, name: str = "Global", pixels: int | None = None):
        self.ren = renderer
        self.name = name
        self.origin = np.zeros(3)
        if pixels:
            self.PIXELS = pixels
        self.axes = vtk.vtkAxesActor()
        self.axes.SetShaftTypeToLine()
        self.axes.SetConeRadius(0.25)
        self.axes.SetNormalizedTipLength(0.18, 0.18, 0.18)
        self.axes.SetPickable(False)
        self.axes.SetUseBounds(False)           # never part of Fit All
        for cap in (self.axes.GetXAxisCaptionActor2D(), self.axes.GetYAxisCaptionActor2D(),
                    self.axes.GetZAxisCaptionActor2D()):
            tp = cap.GetCaptionTextProperty()
            tp.SetColor(*((1, 1, 1) if theme.dark else (0, 0, 0)))
            tp.SetBold(True)
            tp.SetItalic(False)
            tp.SetShadow(False)
            tp.SetFontSize(13)
            cap.GetTextActor().SetTextScaleModeToNone()
        self.axes.GetXAxisShaftProperty().SetLineWidth(2)
        self.axes.GetYAxisShaftProperty().SetLineWidth(2)
        self.axes.GetZAxisShaftProperty().SetLineWidth(2)
        renderer.AddViewProp(self.axes)
        self.visible = True
        renderer.AddObserver("StartEvent", lambda *a: self.update())

    def set_visible(self, on: bool) -> None:
        self.visible = on
        self.axes.SetVisibility(on)

    def set_frame(self, O, R) -> None:
        """Place the triad at origin O with axes R (columns), e.g. a relative coordinate system."""
        self.origin = np.asarray(O, float)
        m = vtk.vtkMatrix4x4()
        for i in range(3):
            for j in range(3):
                m.SetElement(i, j, float(R[i, j]))
            m.SetElement(i, 3, float(O[i]))
        self.axes.SetUserMatrix(m)

    def remove(self) -> None:
        self.ren.RemoveViewProp(self.axes)

    def update(self) -> None:
        if not self.visible:
            return
        h = self.ren.GetSize()[1]
        if h < 50:
            return
        cam = self.ren.GetActiveCamera()
        if cam.GetParallelProjection():
            world_h = 2 * cam.GetParallelScale()
        else:
            o = self.origin
            d = abs(np.dot(o - np.array(cam.GetPosition()), np.array(cam.GetDirectionOfProjection())))
            world_h = 2 * max(d, 1e-9) * math.tan(math.radians(cam.GetViewAngle() / 2))
        L = self.PIXELS * world_h / h
        if L > 0 and math.isfinite(L):
            self.axes.SetTotalLength(L, L, L)
            self._keep_in_depth(cam, 1.5 * L)

    def _keep_in_depth(self, cam, r: float) -> None:
        """Widen the clipping range so the triad is drawn: it does not count for the camera bounds, and with
        the model far from the origin its shafts fell outside, leaving only the X/Y/Z captions on screen."""
        d = float(np.dot(self.origin - np.array(cam.GetPosition()), np.array(cam.GetDirectionOfProjection())))
        near, far = cam.GetClippingRange()
        lo, hi = d - r, d + r
        if not cam.GetParallelProjection():
            if hi <= 0:
                return                  # behind the camera
            lo = max(lo, 1e-3 * max(far, hi))
        if lo < near or hi > far:
            cam.SetClippingRange(min(near, lo), max(far, hi))


def focal_plane_point(cam, size, origin, fp, pos) -> np.ndarray:
    """Point under the display position pos (pixels in the render window) on the plane through fp normal
    to the view direction of cam; the renderer has the given size and origin in pixels."""
    fp = np.asarray(fp, float)
    w, h = size
    if w <= 0 or h <= 0:
        return fp
    nx = 2.0 * (pos[0] - origin[0]) / w - 1.0
    ny = 2.0 * (pos[1] - origin[1]) / h - 1.0
    cp = np.array(cam.GetPosition())
    dop = np.array(cam.GetDirectionOfProjection())
    up = np.array(cam.GetViewUp())
    up = up - dop * np.dot(up, dop)
    up /= np.linalg.norm(up) or 1.0
    right = np.cross(dop, up)
    if cam.GetParallelProjection():
        sy = cam.GetParallelScale()
        c = cp + dop * float(np.dot(fp - cp, dop))
    else:
        depth = float(np.dot(fp - cp, dop))
        sy = depth * math.tan(math.radians(cam.GetViewAngle() / 2))
        c = cp + dop * depth
    if cam.GetUseHorizontalViewAngle() and not cam.GetParallelProjection():
        sx, sy = sy, sy * h / w
    else:
        sx = sy * w / h
    P = c + right * nx * sx + up * ny * sy
    return P if np.all(np.isfinite(P)) else fp


def keep_focal_plane_in_view(ren) -> None:
    """After a clipping range reset: keep the near plane in front of the focal point. The reset puts the near
    plane at a fixed fraction of the far distance, so with the camera zoomed close to a surface (the focal
    point sits on it) the surface itself was clipped away."""
    cam = ren.GetActiveCamera()
    if cam.GetParallelProjection():
        return
    d = cam.GetDistance()
    near, far = cam.GetClippingRange()
    if d > 0 and near > 0.5 * d:
        cam.SetClippingRange(0.5 * d, max(far, 2 * d))


def _cell_view_ranges(act, cp, V):
    """Per cell of the actor's polydata (polygons, lines, points) the smallest and largest view coordinates
    (right, up, depth from the camera at cp), or None when the actor holds no plain polydata in world coordinates."""
    from vtkmodules.util.numpy_support import vtk_to_numpy
    m = act.GetMapper() if hasattr(act, "GetMapper") else None
    data = m.GetInput() if m is not None else None
    if data is None or not data.IsA("vtkPolyData") or data.GetNumberOfPoints() == 0:
        return None
    M = act.GetMatrix()
    if any(abs(M.GetElement(i, j) - (i == j)) > 1e-12 for i in range(4) for j in range(4)):
        return None
    Q = (vtk_to_numpy(data.GetPoints().GetData()).astype(float) - cp) @ V.T
    los, his = [], []
    for ca in (data.GetPolys(), data.GetLines(), data.GetVerts(), data.GetStrips()):
        if ca is None or ca.GetNumberOfCells() == 0:
            continue
        off = vtk_to_numpy(ca.GetOffsetsArray()).astype(np.int64)
        con = vtk_to_numpy(ca.GetConnectivityArray()).astype(np.int64)
        start = off[:-1][off[1:] > off[:-1]]
        if not len(start):
            continue
        X = Q[con]
        los.append(np.minimum.reduceat(X, start, axis=0))
        his.append(np.maximum.reduceat(X, start, axis=0))
    if not los:
        return None
    return np.vstack(los), np.vstack(his)


def raise_near_plane(ren, props, skip=()) -> None:
    """After a clipping range reset: put the near plane just in front of the nearest visible surface (#693).

    With the camera inside the scene bounds (the floor grid makes them wide, so nearly always when zoomed in) VTK
    puts the near plane at a tiny fraction of the far plane, and the 24-bit depth buffer then resolved only about
    z^2 / near / 2^24: a tenth of a millimetre a few centimetres from the camera, so faces that touch or lie a few
    hundredths of a millimetre apart were drawn in stripes. ``props``: the 3D props that count (all but ``skip``,
    the floor grid). The depth found is a lower bound of the nearest visible point (from bounding boxes, and from
    the single cells of a prop whose box holds the camera), so nothing visible is cut away; when that can't be
    worked out (the camera inside the box of a prop that isn't plain polydata) nothing changes."""
    cam = ren.GetActiveCamera()
    if cam.GetParallelProjection():
        return
    near, far = cam.GetClippingRange()
    cp = np.array(cam.GetPosition())
    dop = np.array(cam.GetDirectionOfProjection())
    up = np.array(cam.GetViewUp())
    up = up - dop * float(up @ dop)
    nu = float(np.linalg.norm(up))
    if nu <= 0:
        return
    up /= nu
    right = np.cross(dop, up)
    w, h = ren.GetSize()
    ty = math.tan(math.radians(cam.GetViewAngle() / 2))
    tx = ty * max(w, 1) / max(h, 1)
    if cam.GetUseHorizontalViewAngle():
        tx, ty = ty, ty * max(h, 1) / max(w, 1)
    # a little wider than the view: never cut what lies at its border
    tx, ty = tx * 1.05, ty * 1.05
    V = np.array([right, up, dop])
    zmin = math.inf
    for act in props:
        if any(act is k for k in skip) or not act.GetVisibility():
            continue
        b = act.GetBounds()
        if b is None or not np.all(np.isfinite(b)) or b[0] > b[1]:
            continue
        C = np.array([[b[i], b[2 + j], b[4 + k]] for i in (0, 1) for j in (0, 1) for k in (0, 1)])
        Q = (C - cp) @ V.T
        lo, hi = Q.min(0), Q.max(0)
        if hi[2] <= 0:
            continue                                  # behind the camera
        if lo[2] <= 0 and lo[0] <= 0 <= hi[0] and lo[1] <= 0 <= hi[1]:
            r = _cell_view_ranges(act, cp, V)         # the camera lies in the box: look at the cells themselves
            if r is None:
                return
            lo, hi = r
            front = hi[:, 2] > 0
            lo, hi = lo[front], hi[front]
            if not len(lo):
                continue
        else:
            lo, hi = lo[None], hi[None]
        dx = np.where(lo[:, 0] > 0, lo[:, 0], np.where(hi[:, 0] < 0, -hi[:, 0], 0.0))
        dy = np.where(lo[:, 1] > 0, lo[:, 1], np.where(hi[:, 1] < 0, -hi[:, 1], 0.0))
        z = np.maximum.reduce([lo[:, 2], dx / tx, dy / ty])
        z = z[z <= hi[:, 2]]                          # what reaches into the view
        if len(z):
            zmin = min(zmin, float(z.min()))
        if zmin <= near / 0.9:
            return
    if math.isfinite(zmin) and near < 0.9 * zmin < far:
        cam.SetClippingRange(0.9 * zmin, far)


def nice_length(x: float) -> float:
    """Largest 1/2/5 x 10^n not above x."""
    if not (x > 0 and math.isfinite(x)):
        return 1.0
    e = 10 ** math.floor(math.log10(x))
    for m in (5, 2, 1):
        if m * e <= x * (1 + 1e-12):
            return m * e
    return e


def world_to_display(ren, p) -> np.ndarray:
    """Display (pixel) coordinates of the world point p in the renderer ren."""
    ren.SetWorldPoint(float(p[0]), float(p[1]), float(p[2]), 1.0)
    ren.WorldToDisplay()
    return np.array(ren.GetDisplayPoint()[:2], float)


def pixels_per_world(ren, center=None) -> float:
    """Display pixels per world length (metre) in the plane through center parallel to the screen.

    The scale is measured where the model is, not at the focal point: in a perspective view the focal point
    can sit far in front of or behind the model (after zooming toward the cursor, panning ...), and the scale
    at the focal distance was then up to about twice the scale of the model. center None, or a point behind
    the camera: the focal point. An orthographic view has one scale everywhere; a perspective view maps a
    plane parallel to the screen with one scale too (set by the depth of the plane)."""
    cam = ren.GetActiveCamera()
    P, F, U = np.array(cam.GetPosition()), np.array(cam.GetFocalPoint()), np.array(cam.GetViewUp())
    d = F - P
    n = float(np.linalg.norm(d))
    if not n > 0:
        return 0.0
    d /= n
    right = np.cross(d, U)
    if not np.linalg.norm(right) > 0:
        return 0.0
    right /= np.linalg.norm(right)
    c = F if center is None else np.asarray(center, float)
    depth = float(np.dot(c - P, d))
    if not cam.GetParallelProjection() and not depth > 1e-9 * n:
        c, depth = F, n
    if cam.GetParallelProjection():
        delta = cam.GetParallelScale()
    else:
        delta = depth * math.tan(math.radians(cam.GetViewAngle() / 2))
    if not delta > 0:
        return 0.0
    a, b = world_to_display(ren, c), world_to_display(ren, c + right * delta)
    return float(np.linalg.norm(b - a)) / delta


def _colors(view) -> dict:
    """The view's colours; the defaults for a view that was never given any."""
    return getattr(view, "colors", APPEARANCE)


class ScaleBar:
    """length ruler at the bottom of the 3D view: alternating black/white blocks with
    0 / half / full length labels in the model unit, rescaled on every render (zoom, rotation, window size,
    display scaling).

    The scale is the one in the plane through center_fn() (the model centre, about which the view turns)
    parallel to the screen, in orthographic and perspective views alike (in a perspective view parts nearer to
    or farther from the camera than the centre appear larger or smaller)."""
    SEGMENTS = 4
    TARGET_PX = 200         # logical pixels (times the device pixel ratio)

    def __init__(self, renderer, unit_fn, center_fn=None, dpr_fn=None):
        self.ren, self.unit_fn = renderer, unit_fn
        self.center_fn = center_fn or (lambda: None)
        self.dpr_fn = dpr_fn or (lambda: 1.0)
        self.length = 0.0               # bar length in the model unit
        self.pixels = 0.0               # bar length in display pixels
        self.poly = vtk.vtkPolyData()
        mapper = vtk.vtkPolyDataMapper2D()
        mapper.SetInputData(self.poly)
        mapper.SetScalarModeToUseCellData()
        self.bar = vtk.vtkActor2D()
        self.bar.SetMapper(mapper)
        self.bar.SetPickable(False)
        self.ren.AddViewProp(self.bar)
        self.labels = []
        for _ in range(4):              # 0, half, full length (centred on their ticks), unit after the last
            t = vtk.vtkTextActor()
            tp = t.GetTextProperty()
            tp.SetFontSize(12)
            tp.SetColor(0, 0, 0)
            tp.SetJustificationToCentered()
            t.SetPickable(False)
            self.ren.AddViewProp(t)
            self.labels.append(t)
        self.visible = True
        renderer.AddObserver("StartEvent", lambda *a: self.update())

    def set_ink(self, color: str) -> None:
        """Colour of the labels."""
        for t in self.labels:
            t.GetTextProperty().SetColor(*_rgb(color))

    def set_visible(self, on: bool) -> None:
        self.visible = on
        self.bar.SetVisibility(on)
        for t in self.labels:
            t.SetVisibility(on)

    def _dpr(self) -> float:
        try:
            r = float(self.dpr_fn())
        except Exception:  # noqa: BLE001
            r = 1.0
        return r if r > 0 and math.isfinite(r) else 1.0

    def _font_size(self, r: float) -> int:
        """Font size of the labels for 12 logical pixels. VTK scales text by the render window's DPI / 72,
        and the Qt widget sets that DPI to 72 x the device pixel ratio: the size is given without that
        factor, or the labels came out twice as large on a Retina display and ran into the bar (#544)."""
        try:
            dpi = float(self.ren.GetRenderWindow().GetDPI())
        except Exception:  # noqa: BLE001
            dpi = 72.0
        if not (dpi > 0 and math.isfinite(dpi)):
            dpi = 72.0
        return max(1, round(12 * r * 72.0 / dpi))

    def update(self) -> None:
        if not self.visible:
            return
        r = self._dpr()
        w, h = self.ren.GetSize()
        if w < 50 * r or h < 50 * r:
            return
        try:
            center = self.center_fn()
        except Exception:  # noqa: BLE001
            center = None
        px_per_m = pixels_per_world(self.ren, center)
        if not px_per_m > 0:
            return
        unit, scale = self.unit_fn()             # scale: metres per model unit
        px_per_unit = px_per_m * scale
        length = nice_length(self.TARGET_PX * r / px_per_unit)
        L = length * px_per_unit
        self.length, self.pixels = length, L
        x0, y0, bh = (w - L) / 2, 28.0 * r, 7.0 * r
        pts = vtk.vtkPoints()
        cells = vtk.vtkCellArray()
        colors = vtk.vtkUnsignedCharArray()
        colors.SetNumberOfComponents(3)
        colors.InsertNextTuple3(0, 0, 0)        # outline: lines come before polys in the cell order
        n = 2                                   # white first half, black second half
        for i in range(n):
            xa, xb = x0 + L * i / n, x0 + L * (i + 1) / n
            k = pts.GetNumberOfPoints()
            for x, y in ((xa, y0), (xb, y0), (xb, y0 + bh), (xa, y0 + bh)):
                pts.InsertNextPoint(x, y, 0)
            cells.InsertNextCell(4, [k, k + 1, k + 2, k + 3])
            colors.InsertNextTuple3(*((255, 255, 255) if i % 2 == 0 else (0, 0, 0)))
        k = pts.GetNumberOfPoints()                         # outline
        for x, y in ((x0, y0), (x0 + L, y0), (x0 + L, y0 + bh), (x0, y0 + bh)):
            pts.InsertNextPoint(x, y, 0)
        lines = vtk.vtkCellArray()
        lines.InsertNextCell(5, [k, k + 1, k + 2, k + 3, k])
        self.poly.SetPoints(pts)
        self.poly.SetPolys(cells)
        self.poly.SetLines(lines)
        self.poly.GetCellData().SetScalars(colors)
        self.poly.Modified()
        fmt = lambda v: f"{v:g}"
        ty = int(y0 - 17 * r)
        fs = self._font_size(r)
        # every number centred on its tick (0, half, end); the unit follows the end number
        for t, (x, txt) in zip(self.labels, ((x0, "0"), (x0 + L / 2, fmt(length / 2)), (x0 + L, fmt(length)))):
            t.SetInput(txt)
            t.GetTextProperty().SetFontSize(fs)
            t.GetTextProperty().SetJustificationToCentered()
            t.SetDisplayPosition(int(round(x)), ty)
        u = self.labels[3]
        u.SetInput(f"({'µm' if unit == 'um' else unit})")
        u.GetTextProperty().SetFontSize(fs)
        u.GetTextProperty().SetJustificationToLeft()
        u.SetDisplayPosition(int(round(x0 + L + self._half_width(self.labels[2], r) + 4 * r)), ty)
        self.end_x = x0 + L

    def _half_width(self, actor, r: float) -> float:
        """Half the width in pixels of a text label (estimated from the font size without a text renderer)."""
        try:
            bb = [0.0] * 4
            actor.GetBoundingBox(self.ren, bb)
            if bb[1] > bb[0]:
                return (bb[1] - bb[0]) / 2
        except Exception:  # noqa: BLE001
            pass
        return 0.3 * 12 * r * len(actor.GetInput() or "")

    def label(self) -> str:
        """The text at the end of the bar, "20 (mm)": the same in orthographic and perspective views."""
        return f"{self.labels[2].GetInput() or ''} {self.labels[3].GetInput() or ''}".strip()


class ModelerView(QWidget):
    picked = Signal(object, bool)               # list[Pick], add
    contextMenuRequested = Signal(QPoint)
    doubleClicked = Signal(object)              # list[Pick] under the cursor: edit it (#729)
    drawFinished = Signal(str, list)            # kind, points (np arrays in metres)
    cursorMoved = Signal(object)                # np.ndarray | None (snapped working point)
    drawPhaseChanged = Signal(str)
    tabPressed = Signal()
    navModeChanged = Signal(str)                # "rotate" / "pan" while a View button holds the left mouse, "" off
    hoverInfo = Signal(str)                       # Tab while drawing: jump to the coordinate fields

    def __init__(self, doc: Document, parent=None):
        super().__init__(parent)
        self.doc = doc
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.plotter = QtInteractor(self)
        lay.addWidget(self.plotter.interactor)
        from .view_zoom import Trackpad
        self.trackpad = Trackpad(self.plotter.interactor)
        self.plotter.interactor.installEventFilter(self)
        p = self.plotter
        self.colors = appearance_defaults()
        p.set_background(self.colors["bg_bottom"], top=self.colors["bg_top"])
        p.enable_anti_aliasing("ssaa") if hasattr(p, "enable_anti_aliasing") else None
        sorted_translucency(p)
        render_on_change(p)
        try:
            p.iren.clear_key_event_callbacks()
        except Exception:  # noqa: BLE001
            pass
        p.add_axes(interactive=False, line_width=2, color="#ffffff" if theme.dark else "#3b4558",
                   xlabel="X", ylabel="Y", zlabel="Z")
        self.cube = ViewCube(p, lambda: self.plotter.interactor.devicePixelRatioF(), lambda: self.nav_mode == "pan")
        self._cube_press = None          # (target, start, dragged) while the left mouse is down on the cube
        self._cube_cursor = False
        self.scale_bar = ScaleBar(p.renderer, lambda: self.length_unit, self._scale_center,
                                  lambda: self.plotter.interactor.devicePixelRatioF())
        if theme.dark:
            self.scale_bar.set_ink("#ffffff")
        p.renderer.AddObserver("ResetCameraClippingRangeEvent", lambda *a: self._clipping_reset())
        # over the model, so the shafts stay with their X/Y/Z captions when a solid sits at the origin
        self.working_cs = WorkingCSActor(self._top_layer())
        self.actors: dict[str, ObjActors] = {}
        self.highlight_actors: list = []
        self.assignment_actors: list = []
        self.assignment_top_actors: list = []            # plane wave k / Eo arrows, drawn over the model
        self.direction_actors: list = []                 # Thicken sheet preview arrows
        self.overlay_actors: dict[str, list] = {}
        self.overlay_bars: dict[str, list[str]] = {}     # colour bar titles per overlay
        self.legend_box = True                           # box behind the colour bars (Tools > Options)
        self.bar_positions: dict[str, tuple[float, float]] = {}  # colour bars the user has dragged, per overlay
        self._bar_drag: tuple[str, float, float] | None = None   # overlay, grab offset in view fractions
        self.overlay_focus: set[str] | None = None       # overlays drawn full, the others half transparent
        self.grid_actor = None
        self.origin_actor = None
        self.show_grid = True
        self.grid_plane = "XY"
        self.wcs = (np.zeros(3), np.eye(3))      # working coordinate system (origin, axes) in global
        self._frame = self.wcs                   # frame of the current drawing operation
        self._cs_actors: list = []
        self.grid_spacing = None        # metres; None = automatic
        self.draw: DrawState | None = None
        self.snap_vertices = True       # legacy flag; snap_modes decides
        self.snap_modes: set[str] = set(SNAP_MODES)
        self.snap_tolerance = 12        # pixels
        self.snap_kind = ""             # what the last drawing point snapped to
        self.movement_mode = "3D"       # movement mode: 3D, In Plane, Out of Plane
        self.axis_lock: int | None = None   # X/Y/Z keys while drawing lock the movement to one axis
        self.length_unit = ("mm", 1e-3)
        self._dim_actor = None
        self.prehighlight = True        # highlight what a click would select
        self._hover = None              # (pos, list[Pick], key)
        self._hover_index = 0           # B key: next item behind the cursor
        self._hover_actors: list = []
        self._styled_sel: set[str] = set()     # selected objects when the colours were last set
        self._styled_mode = None
        self._edge_cache = None                 # screen-space edge picking: all edge segments, see _edge_segments
        self._hover_pos = None
        self._snap_cache: dict[int, tuple] = {}
        self._snap_marker = None
        self._press_pos = None
        self._band = None               # plain left drag on the model: (start pos, fill actor, outline actor)
        self._navigating = set()        # mouse buttons currently moving the camera (also while drawing)
        self.nav_mode = ""              # "rotate" / "pan": the left mouse moves the camera until switched off
        self.on_projection = None       # callback(orthographic: bool) after the projection changed
        self._rpress_pos = None
        self._first_fit = True
        self._setup_style()
        from PySide6.QtCore import QTimer
        self._style_timer = QTimer(self)
        self._style_timer.timeout.connect(self.ensure_style)
        self._style_timer.start(500)
        self._bars_timer = QTimer(self)                  # the view changed its size: once the 3D window follows
        self._bars_timer.setSingleShot(True)
        self._bars_timer.timeout.connect(self._bars_to_size)
        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.timeout.connect(self._update_hover)
        doc.geometryChanged.connect(self.refresh_geometry)
        doc.selectionChanged.connect(self.refresh_selection)
        QTimer.singleShot(0, self.fit_all)   # empty project: start on a 10 cm x 10 cm working area

    def _clipping_reset(self) -> None:
        ren = self.plotter.renderer
        try:
            props = ren.GetViewProps()
            acts = [props.GetItemAsObject(i) for i in range(props.GetNumberOfItems())]
            raise_near_plane(ren, [a for a in acts if isinstance(a, vtk.vtkProp3D)],
                             skip=(self.grid_actor, self.origin_actor))
        except Exception:  # noqa: BLE001
            pass
        keep_focal_plane_in_view(ren)

    # polygon offset levels of the solids, smallest body in front (#693)
    DEPTH_LEVELS = 4

    def _depth_order(self) -> None:
        """Two solids that share a face: the smaller one (the inner body, the patch on a substrate, the conductor in a
        dielectric) is drawn on the shared face, as the solver gives that face to it. Without it every solid had the
        same polygon offset and the GPU picked a winner per pixel (stripes). Larger bodies are pushed back by a few
        depth units, in at most DEPTH_LEVELS steps, so a body can't show through a thin one in front of it."""
        vols = {}
        for n, a in self.actors.items():
            t = self.doc.tess.get(n)
            if a.surface is not None and a.dim == 3 and t is not None:
                vols[n] = float(f"{abs(float(t.volume)):.6g}")
        distinct = sorted(set(vols.values()))
        rank = {v: i for i, v in enumerate(distinct)}
        top = max(len(distinct) - 1, 1)
        for n, v in vols.items():
            lvl = round((self.DEPTH_LEVELS - 1) * rank[v] / top) if len(distinct) > 1 else 0
            mp = self.actors[n].surface.GetMapper()
            if getattr(self.actors[n], "depth_level", None) != lvl:
                mp.SetRelativeCoincidentTopologyPolygonOffsetParameters(lvl, 2 * lvl)
                self.actors[n].depth_level = lvl

    def request_render(self) -> None:
        """Redraw the view once the current event is handled. Several changes in one step (geometry,
        selection, highlight) then cost one render instead of one each."""
        w = self.plotter.interactor
        if w.isVisible():
            w.update()                  # Qt merges repeated requests into one paint
        else:
            self.plotter.render()

    def _plain_actor(self, mesh, color: str, opacity: float = 1.0, line_width: float | None = None,
                     point_size: float | None = None, spheres: bool = False, pickable: bool = False):
        """Single-colour actor added straight to the renderer, styled like pyvista's add_mesh with a colour.
        add_mesh costs milliseconds per call and, with a name, searches all actors, so models with
        hundreds of objects took seconds to show."""
        mapper = vtk.vtkDataSetMapper()
        mapper.SetInputData(mesh)
        mapper.ScalarVisibilityOff()
        act = vtk.vtkActor()
        act.SetMapper(mapper)
        prop = act.GetProperty()
        prop.SetColor(*_rgb(color))
        prop.SetOpacity(opacity)
        prop.SetInterpolationToFlat()
        prop.SetSpecularPower(100.0)
        prop.SetPointSize(point_size or 5.0)
        if line_width is not None:
            prop.SetLineWidth(line_width)
        prop.SetRenderPointsAsSpheres(spheres)
        act.SetPickable(pickable)
        self.plotter.renderer.AddActor(act)
        return act

    def _drop_actor(self, act) -> None:
        self.plotter.renderer.RemoveActor(act)

    def warm_up(self) -> None:
        """Draw every pre-highlight and selection style once, unseen, right after the window is shown. The
        graphics driver builds the shaders for a style (half transparent faces, wide lines, vertex spheres)
        the first time it is drawn: without this the first hover or click in the 3D view hung while they
        were built, and everything ran smoothly afterwards."""
        if getattr(self, "_warmed", False):
            return
        self._warmed = True
        ren = self.plotter.renderer
        rw = self.plotter.render_window
        cam = ren.GetActiveCamera()
        c = np.array(cam.GetFocalPoint(), float)
        s = 1e-6 * max(float(cam.GetDistance()), 1e-9)         # far below one pixel
        pts = c + s * np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], float)
        t = types.SimpleNamespace(points=pts, tris=np.array([[0, 1, 2]]), tri_face=np.zeros(1, np.int32),
                                  edges=[pts[:2], pts[1:]], vertices=pts, dim=3)
        a = self._make_actors("", t)
        acts = [a.surface, a.edges, a.vertices]
        a.vertices.SetVisibility(True)
        face = a.mesh.extract_cells([0])
        edge = a.edge_mesh.extract_cells([0])
        point = pv.PolyData(pts[:1])
        # the pre-highlight styles of _update_hover
        hover = [self._plain_actor(a.mesh, HOVER, opacity=0.45), self._plain_actor(face, HOVER, opacity=0.6),
                 self._plain_actor(edge, HOVER, line_width=4),
                 self._plain_actor(point, HOVER, point_size=12, spheres=True)]
        for act in hover:
            act.GetMapper().SetResolveCoincidentTopologyToPolygonOffset()
            act.GetMapper().SetRelativeCoincidentTopologyPolygonOffsetParameters(-2, -2)
        # the selection styles of refresh_selection
        n = len(self.highlight_actors)
        self._add_highlight_mesh(a.mesh, HIGHLIGHT, opacity=0.35)
        self._add_highlight_mesh(face, HIGHLIGHT)
        acts += hover + self.highlight_actors[n:]
        del self.highlight_actors[n:]
        rim = self._plain_actor(edge, _colors(self)["outline"], line_width=2.5)
        rim.GetMapper().SetResolveCoincidentTopologyToPolygonOffset()
        rim.GetMapper().SetRelativeCoincidentTopologyLineOffsetParameters(-2, -300)
        acts += [rim, self._plain_actor(a.edge_mesh, _colors(self)["outline"], line_width=2.5),
                 self._plain_actor(edge, _colors(self)["outline"], line_width=5),
                 self._plain_actor(point, _colors(self)["outline"], point_size=14, spheres=True)]
        cullers = [ren.GetCullers().GetItemAsObject(i) for i in range(ren.GetCullers().GetNumberOfItems())]
        ren.GetCullers().RemoveAllItems()       # the tiny objects must be drawn, not culled
        swap = rw.GetSwapBuffers()
        try:
            rw.SwapBuffersOff()                 # drawn into the back buffer only, never shown
            rw.Render()
        except Exception:  # noqa: BLE001
            pass
        finally:
            rw.SetSwapBuffers(swap)
            for cl in cullers:
                ren.AddCuller(cl)
            for act in acts:
                self._drop_actor(act)
        self.request_render()

    # ------------------------------------------------------------------------------------------
    # interaction
    # ------------------------------------------------------------------------------------------
    def _setup_style(self) -> None:
        style = vtk.vtkInteractorStyleTrackballCamera()
        # register with pyvista too: it re-applies its own style on some calls (update_style), which
        # silently dropped our handlers (no picking, no context menu, zoom only to the centre)
        try:
            self.plotter.iren.style = style
        except Exception:  # noqa: BLE001
            pass
        self.plotter.iren.interactor.SetInteractorStyle(style)
        self.style = style
        g = self._guard
        style.AddObserver("LeftButtonPressEvent", g(self._on_left_press))
        style.AddObserver("LeftButtonReleaseEvent", g(self._on_left_release))
        style.AddObserver("RightButtonPressEvent", g(self._on_right_press))
        style.AddObserver("RightButtonReleaseEvent", g(self._on_right_release))
        style.AddObserver("MouseMoveEvent", g(self._on_move))
        style.AddObserver("MouseWheelForwardEvent", g(lambda *a: self.zoom_at_cursor(1.2)))
        style.AddObserver("MouseWheelBackwardEvent", g(lambda *a: self.zoom_at_cursor(1 / 1.2)))
        style.AddObserver("MiddleButtonPressEvent", g(self._on_middle_press))
        style.AddObserver("MiddleButtonReleaseEvent", g(self._on_middle_release))
        style.AddObserver("KeyPressEvent", g(self._on_key))
        style.AddObserver("CharEvent", lambda *a: None)
        self.picker = vtk.vtkCellPicker()
        self.picker.SetTolerance(0.002)
        self.line_picker = vtk.vtkCellPicker()
        self.line_picker.SetTolerance(0.006)
        self.point_picker = vtk.vtkPointPicker()
        self.point_picker.SetTolerance(0.01)

    def eventFilter(self, obj, ev):
        from PySide6.QtCore import QEvent
        if self._cube_event(ev):
            return True
        if self.draw is not None and ev.type() == QEvent.KeyPress and ev.key() in (Qt.Key_Tab, Qt.Key_Backtab):
            self.tabPressed.emit()
            return True
        from .view_zoom import pinch_factor
        if self.trackpad.touch(ev):
            return True
        d = self.trackpad.swipe(ev) if ev.type() == QEvent.Wheel else None
        if d is not None:                 # two-finger swipe on a trackpad
            x, y = ev.position().x(), ev.position().y()
            self._pan_by(self._display_pos(x, y), self._display_pos(x + d.x(), y + d.y()))
            return True
        f = pinch_factor(ev)
        if f is not None:                 # two-finger pinch on a trackpad
            # Qt gives position() of a gesture in the window, not in this widget (unlike mouse and wheel events)
            p = self.plotter.interactor.mapFromGlobal(ev.globalPosition())
            self.zoom_at_cursor(f, self._display_pos(p.x(), p.y()))
            return True
        return super().eventFilter(obj, ev)

    # ------------------------------------------------------------------------------------------
    # navigation cube (not while drawing: a click there enters a point)
    # ------------------------------------------------------------------------------------------
    def _cube_event(self, ev) -> bool:
        """Mouse events on the navigation cube and its buttons; True when the cube takes the event."""
        from PySide6.QtCore import QEvent
        if getattr(self, "cube", None) is None:      # events while the view is being made
            return False
        kind = ev.type()
        if kind == QEvent.Leave:
            self._cube_hover(None)
            return False
        if kind not in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.MouseMove,
                        QEvent.MouseButtonRelease):
            return False
        if kind != QEvent.MouseMove and ev.button() != Qt.LeftButton:
            return False
        x, y = ev.position().x(), ev.position().y()
        target = self.cube.target(x, y) if self.draw is None else None
        if kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
            if target is None:
                return False
            self._cube_press = (target, (x, y), False)
            return True
        if self._cube_press is None:
            if kind == QEvent.MouseButtonRelease or ev.buttons() != Qt.NoButton:
                return False                        # a drag that began on the model passes over the cube
            self._cube_hover(target)
            return target is not None
        pressed, start, dragged = self._cube_press
        if kind == QEvent.MouseMove:
            if not dragged and abs(x - start[0]) + abs(y - start[1]) > 4:
                dragged = True
                if pressed[0] == "part":
                    self._rot_last = self._display_pos(*start)
                elif pressed == ("button", "pan"):
                    self._focus_depth(self._view_centre())
                    self._cube_pan_last = self._display_pos(*start)
            self._cube_press = (pressed, start, dragged)
            if dragged and pressed[0] == "part":
                self._rotate_view(self._display_pos(x, y))
            elif dragged and pressed == ("button", "pan"):
                self._pan_by(self._cube_pan_last, self._display_pos(x, y))
                self._cube_pan_last = self._display_pos(x, y)
            return True
        self._cube_press = None
        self._rot_last = None
        if not dragged and target == pressed:
            self._cube_click(*pressed)
        return True

    def _cube_hover(self, target) -> None:
        if self.cube.hover(target):
            self.request_render()
        if target is not None:
            self._hover_timer.stop()                # no pre-highlight of the body under the cube
            self._hover_pos = None
            self._clear_hover()
            self.plotter.interactor.setCursor(Qt.PointingHandCursor)
            self._cube_cursor = True
        elif self._cube_cursor:
            self._cube_cursor = False
            if self.nav_mode:
                self.plotter.interactor.setCursor(Qt.SizeAllCursor if self.nav_mode == "pan" else Qt.OpenHandCursor)
            else:
                self.plotter.interactor.unsetCursor()

    def _cube_click(self, kind: str, what) -> None:
        if kind == "part":
            if what in FACES:
                self.view(FACES[what][0])
            else:
                self.look_from(what)
        elif what == "fit":
            self.fit_all()
        elif what == "pan":
            self.set_nav_mode("pan")
        else:
            self.zoom_at_cursor(1.25 if what == "zoom_in" else 1 / 1.25, self._view_centre())
        self.request_render()

    def set_cube(self, **settings) -> None:
        """Show, size, position and buttons of the navigation cube (keys of viewcube.DEFAULTS)."""
        self.cube.configure(**settings)
        self.request_render()

    def _display_pos(self, x: float, y: float) -> tuple[float, float]:
        """VTK display position (pixels from the bottom left) of a Qt position in the view."""
        r = self.plotter.interactor.devicePixelRatioF()
        return x * r, self.plotter.render_window.GetSize()[1] - y * r

    def _view_centre(self) -> tuple[float, float]:
        w, h = self.plotter.render_window.GetSize()
        return w / 2, h / 2

    def _pan_by(self, last, pos) -> None:
        """Move the view so that what lies on the focal plane follows the mouse from last to pos."""
        ren = self.plotter.renderer
        cam = ren.GetActiveCamera()
        fp = np.array(cam.GetFocalPoint())
        d = self._focal_plane_point(ren, fp, last) - self._focal_plane_point(ren, fp, pos)
        cam.SetPosition(*(np.array(cam.GetPosition()) + d))
        cam.SetFocalPoint(*(fp + d))
        ren.ResetCameraClippingRange()
        self.request_render()

    def _on_key(self, obj, ev):
        key = self.plotter.iren.interactor.GetKeySym() or ""
        k = key.lower()
        if self.draw is None:
            if k == "b":
                self.next_behind()
            return
        if self.draw.kind == "CreatePolyline" and k in SEG_KEYS:
            # right click > Set Edge Type (Straight / 3 Point Arc / Center Point Arc / Spline)
            if _center_pending(self.draw):
                return      # the center of an arc is placed: finish the arc first
            self.draw.seg_mode = SEG_KEYS[k]
            self.drawPhaseChanged.emit(self._phase_hint())
            self._update_preview()
            return
        if k in ("x", "y", "z"):
            i = "xyz".index(k)
            self.axis_lock = None if self.axis_lock == i else i
            self.drawPhaseChanged.emit(self._phase_hint())
            pos = self._event_pos()
            p = self._draw_point(pos)
            self.draw.current = p
            self._show_snap_marker(p, self.snap_kind)
            self._show_dimensions(p, pos)
            self._update_preview()
            self.cursorMoved.emit(p)

    def _guard(self, fn):
        """Mouse handlers must never leave the view in a half-pressed state: on an error report it and
        reset the interaction so selecting and the context menu keep working."""
        def wrapped(*args):
            try:
                fn(*args)
            except Exception as e:  # noqa: BLE001
                import traceback
                traceback.print_exc()
                try:
                    self.doc.message.emit("error", f"3D view: {type(e).__name__}: {e}")
                except Exception:  # noqa: BLE001
                    pass
                self.reset_interaction()
        return wrapped

    def ensure_style(self) -> None:
        """Re-install our interactor style if something replaced it."""
        iren = self.plotter.iren.interactor
        if iren.GetInteractorStyle() is not self.style:
            iren.SetInteractorStyle(self.style)

    def reset_interaction(self) -> None:
        """Release any camera interaction and pressed-button state (Escape also calls this)."""
        self.ensure_style()
        self._navigating.clear()
        self._bar_drag = None
        self._cube_press = None
        self._dolly = False
        self._panning = False
        self._mid_mode = None
        self._rot_last = None
        self._press_pos = None
        self._rpress_pos = None
        self._last_hits = None
        if getattr(self, "_band", None) is not None:
            self._show_band(None)
            self._band = None
        try:
            for end in (self.style.EndRotate, self.style.EndPan, self.style.EndDolly, self.style.EndSpin,
                        self.style.EndZoom):
                end()
        except Exception:  # noqa: BLE001
            pass

    def _event_pos(self):
        return self.plotter.iren.interactor.GetEventPosition()

    def _focal_plane_point(self, ren, fp, pos) -> np.ndarray:
        """The point under the display position pos on the plane through fp normal to the view direction,
        from the camera alone (view angle, aspect, view up). Mapping the display depth of fp back through
        the renderer instead broke down with fp outside the clipping range: that depth is then outside 0..1
        and the point came out far off or NaN."""
        return focal_plane_point(ren.GetActiveCamera(), ren.GetSize(), ren.GetOrigin(), fp, pos)

    # closest zoom: the camera stays this fraction of the model size away from the point it zooms to;
    # farthest zoom out: this multiple of the model size
    MIN_ZOOM_DISTANCE = 1e-4
    MAX_ZOOM_DISTANCE = 1e4

    def _zoom_limits(self) -> tuple[float, float]:
        try:
            b = np.asarray(self.view_bbox(), float)
            size = float(np.linalg.norm(b[3:] - b[:3]))
        except Exception:  # noqa: BLE001
            size = 0.0
        size = size if size > 0 and math.isfinite(size) else 0.1
        return self.MIN_ZOOM_DISTANCE * size, self.MAX_ZOOM_DISTANCE * size

    def _scale_center(self):
        """Where the scale bar measures: the model centre, about which the view turns (None: no model, the
        focal point)."""
        if not getattr(self.doc, "tess", None):
            return None
        b = np.asarray(self.doc.model_bbox(), float)
        return (b[:3] + b[3:]) / 2

    @staticmethod
    def _limit_zoom(factor: float, d: float, dmin: float, dmax: float) -> float:
        """The zoom factor that keeps the distance d / factor within dmin..dmax (1: no zoom)."""
        if factor > 1:
            return max(1.0, min(factor, d / dmin))
        if factor < 1:
            return min(1.0, max(factor, d / dmax))
        return 1.0

    def zoom_at_cursor(self, factor: float, pos=None) -> None:
        """Zoom in (factor > 1) or out about the point under the mouse, which stays fixed on screen.

        The zoom goes toward the object surface under the cursor: the focal plane is first moved to its depth
        (the view does not change), so the camera approaches the object and the scale bar, which measures at
        the focal distance, shows the scale of the object under the cursor. Zooming toward a point of the old
        focal plane instead let the camera close in on empty space in front of or behind the model: the scale
        bar ran down to 1e-11 mm while the model stopped growing. Zooming in stops at a small fraction of the
        model size, zooming out at a large multiple of it."""
        ren = self.plotter.renderer
        cam = ren.GetActiveCamera()
        pos = pos or self._event_pos()
        fp = np.array(cam.GetFocalPoint())
        cp = np.array(cam.GetPosition())
        dmin, dmax = self._zoom_limits()
        if cam.GetParallelProjection():
            P = self._focal_plane_point(ren, fp, pos)
            s = cam.GetParallelScale()
            factor = self._limit_zoom(factor, s, dmin, dmax)
            if factor == 1:
                return
            cam.SetParallelScale(s / factor)
            shift = (P - fp) * (1 - 1 / factor)
            cam.SetFocalPoint(*(fp + shift))
            cam.SetPosition(*(cp + shift))
        else:
            dop = np.array(cam.GetDirectionOfProjection())
            S = self._surface_point(pos, see_through=True)
            depth = float(np.dot(S - cp, dop)) if S is not None else 0.0
            if S is not None and depth > 0:
                fp = cp + dop * depth           # focal plane through the surface point: same view
                P = S
            else:
                P = self._focal_plane_point(ren, fp, pos)
                depth = float(np.dot(fp - cp, dop))
            factor = self._limit_zoom(factor, depth, dmin, dmax)
            if factor == 1:
                return
            cam.SetFocalPoint(*(P + (fp - P) / factor))
            cam.SetPosition(*(P + (cp - P) / factor))
        ren.ResetCameraClippingRange()
        if self.draw is not None:
            p = self._draw_point(pos)
            self.draw.current = p
            self._show_snap_marker(p, self.snap_kind)
        self.request_render()

    def _start_dolly(self) -> None:
        # not OnRightButtonDown: with Shift held VTK starts its environment rotation instead
        x, y = self._event_pos()
        self.style.FindPokedRenderer(x, y)
        self.style.StartDolly()

    def _start_pan(self) -> None:
        """Before a pan: see _focus_depth."""
        ModelerView._focus_depth(self, self._event_pos())
        self.style.OnMiddleButtonDown()

    def _focus_depth(self, pos) -> None:
        """Before a pan: the focal plane goes through the surface under pos (through the model centre over empty space);
        the view does not change. VTK's pan moves what lies on the focal plane 1:1 with the mouse and everything farther away
        slower. The wheel zoom puts the focal plane on the surface next to the camera (down to a ten-thousandth of the model
        size), and after some work the model followed the mouse at a hundredth of its speed or less."""
        try:
            ren = self.plotter.renderer
            cam = ren.GetActiveCamera()
            if not cam.GetParallelProjection():
                cp = np.array(cam.GetPosition())
                dop = np.array(cam.GetDirectionOfProjection())
                S = self._surface_point(pos, see_through=True)
                depth = float(np.dot(S - cp, dop)) if S is not None else 0.0
                if not depth > 1e-9:
                    c = self._scale_center()
                    depth = float(np.dot(np.asarray(c, float) - cp, dop)) if c is not None else 0.0
                if depth > 1e-9:
                    cam.SetFocalPoint(*(cp + dop * depth))
                    ren.ResetCameraClippingRange()
        except Exception:  # noqa: BLE001 - a pan must start whatever went wrong here
            pass

    def _on_middle_press(self, obj, ev):
        # middle drag rotates (also while drawing, the snap stays active),
        # Ctrl + middle pans, Shift + middle zooms
        self._navigating.add("middle")
        iren = self.plotter.iren.interactor
        self._mid_mode = "pan" if iren.GetControlKey() else "zoom" if iren.GetShiftKey() else "rotate"
        if self._mid_mode == "pan":
            ModelerView._start_pan(self)
        elif self._mid_mode == "zoom":
            self._start_dolly()
        else:
            self._rot_last = self._event_pos()

    def _on_middle_release(self, obj, ev):
        self._navigating.discard("middle")
        mode, self._mid_mode = getattr(self, "_mid_mode", "pan"), None
        if mode == "pan":
            self.style.OnMiddleButtonUp()
        elif mode == "zoom":
            self.style.EndDolly()
        else:
            self._rot_last = None
        if self.draw is not None:
            p = self._draw_point(self._event_pos())
            self.draw.current = p
            self._show_snap_marker(p, self.snap_kind)
            self._update_preview()

    def _on_left_press(self, obj, ev):
        self._press_pos = self._event_pos()
        self._bar_drag = None
        if self.draw is None and self.overlay_bars:
            self._bar_drag = self._bar_at(self._press_pos)
            if self._bar_drag is not None:      # drag the colour bar: no rotation, pan or selection
                self._navigating.discard("left")
                return
        if self.draw is None:
            self._navigating.discard("left")
        if self.draw is not None:
            # Alt + left drag rotates and Shift + left drag pans while drawing (#14); a plain click enters a point
            if _alt_key():
                self._navigating.add("left")
                self._rot_last = self._press_pos
            elif self.plotter.iren.interactor.GetShiftKey():
                self._navigating.add("left")
                self._panning = True
                ModelerView._start_pan(self)
            return
        iren = self.plotter.iren.interactor
        self._rot_last = None
        if self.nav_mode == "rotate":
            self._navigating.add("left")
            self._rot_last = self._press_pos
            return
        if self.nav_mode == "pan":
            self._navigating.add("left")
            self._panning = True
            ModelerView._start_pan(self)
            return
        if _alt_key() and iren.GetShiftKey():
            self._start_dolly()
            self._dolly = True
        elif _alt_key():
            self._dolly = False                 # Alt + left drag rotates (a click without a drag still selects)
            self._navigating.add("left")
            self._rot_last = self._press_pos
        elif iren.GetShiftKey():
            self._dolly = False
            self._panning = True
            ModelerView._start_pan(self)                   # Shift + left drag pans
        else:
            self._dolly = False                 # plain left drag: box selection (rotate with the middle button)
            self._show_band(None)               # a rectangle whose release was lost goes, it is not left behind
            self._band = (self._press_pos, None, None)

    def _on_left_release(self, obj, ev):
        if self._bar_drag is not None:
            self._bar_drag = None
            self._press_pos = None
            return
        pos = self._event_pos()
        moved = self._press_pos is None or abs(pos[0] - self._press_pos[0]) + abs(pos[1] - self._press_pos[1]) > 3
        self._press_pos = None
        band = self._band
        if band is not None:
            self._show_band(None)
            self._band = None
        if self.draw is not None:
            if "left" in self._navigating:
                self._navigating.discard("left")
                self._rot_last = None
                if getattr(self, "_panning", False):
                    self._panning = False
                    self.style.OnMiddleButtonUp()
                    p = self._draw_point(pos)
                    self.draw.current = p
                    self._show_snap_marker(p, self.snap_kind)
                    self._update_preview()
                if moved:
                    return
            if not moved:
                self._draw_click(pos)
            return
        if getattr(self, "_dolly", False):
            self._dolly = False
            self.style.EndDolly()
        elif getattr(self, "_panning", False):
            self._panning = False
            self.style.OnMiddleButtonUp()
        self._rot_last = None
        self._navigating.discard("left")
        if self.nav_mode:
            return                              # Rotate / Pan mode: the left mouse does not select
        add = bool(self.plotter.iren.interactor.GetControlKey())
        if not moved:
            last, now = getattr(self, "_last_click", None), time.monotonic()
            if last is not None and not add and now - last[0] <= QApplication.doubleClickInterval() / 1000 \
                    and abs(pos[0] - last[1][0]) + abs(pos[1] - last[1][1]) <= 3:
                # a double click edits what the first click selected; it does not step to the body behind (#729)
                self._last_click = None
                picks = self.pick(pos, cycle=False)
                self.picked.emit(picks, False)
                if picks:
                    self.doubleClicked.emit(picks)
                return
            self._last_click = (now, pos)
            self.picked.emit(self.pick(pos), add)
        elif band is not None:
            picks = self.box_picks(band[0], pos)
            if add:     # Ctrl + drag adds to the selection (a Ctrl click on one item toggles it)
                have = {(p.obj, p.index) for p in self.doc.selection}
                picks = [p for p in picks if (p.obj, p.index) not in have]
                if picks:
                    self.picked.emit(picks, True)
            else:
                self.picked.emit(picks, False)

    def _on_right_press(self, obj, ev):
        self._rpress_pos = self._event_pos()
        self._navigating.add("right")
        self.style.OnRightButtonDown()          # right drag zooms, also while drawing

    def _on_right_release(self, obj, ev):
        pos = self._event_pos()
        rp, self._rpress_pos = self._rpress_pos, None
        self._navigating.discard("right")
        self.style.OnRightButtonUp()
        if rp and abs(pos[0] - rp[0]) + abs(pos[1] - rp[1]) <= 3:
            if self.draw is not None and self.draw.kind == "CreatePolyline":
                self.finish_polyline()
                return
            if self.draw is not None:
                self.cancel_draw()
                return
            if not self.nav_mode:
                # the menu acts on what is under the cursor: a body there that is not selected yet is selected
                # first, as in the model tree, so Properties and the other entries do not edit the last one (#729)
                picks = self.pick(pos, cycle=False)
                have = {(p.obj, p.index) for p in self.doc.selection}
                if picks and not all((p.obj, p.index) in have for p in picks):
                    self.picked.emit(picks, False)
            h = self.plotter.interactor.height()
            ratio = self.plotter.interactor.devicePixelRatioF()
            self.contextMenuRequested.emit(QPoint(int(pos[0] / ratio), int(h - pos[1] / ratio)))

    def _rotate_view(self, pos) -> None:
        """Turntable rotation about the model centre: horizontal drag turns about the view's up
        axis, vertical drag tilts about the screen's horizontal axis; a constant angle per pixel and no
        roll drift, the model stays in view."""
        last = self._rot_last
        self._rot_last = pos
        if last is None:
            return
        dx, dy = pos[0] - last[0], pos[1] - last[1]
        if dx == 0 and dy == 0:
            return
        ren = self.plotter.renderer
        cam = ren.GetActiveCamera()
        h = max(1, self.plotter.interactor.height() * self.plotter.interactor.devicePixelRatioF())
        k = np.radians(300.0) / h               # a drag over the full view height turns by 300 deg
        b = np.asarray(self.doc.model_bbox(), float)
        c = (b[:3] + b[3:]) / 2 if self.doc.tess else np.array(cam.GetFocalPoint())
        P, F, U = (np.array(cam.GetPosition()), np.array(cam.GetFocalPoint()), np.array(cam.GetViewUp()))
        d = F - P
        d /= np.linalg.norm(d) or 1.0
        right = np.cross(d, U)
        right /= np.linalg.norm(right) or 1.0
        U = np.cross(right, d)

        def rot(axis, ang):
            axis = axis / (np.linalg.norm(axis) or 1.0)
            K = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
            return np.eye(3) + np.sin(ang) * K + (1 - np.cos(ang)) * K @ K
        R = rot(right, dy * k) @ rot(U, -dx * k)
        cam.SetPosition(*(c + R @ (P - c)))
        cam.SetFocalPoint(*(c + R @ (F - c)))
        cam.SetViewUp(*(R @ U))
        cam.OrthogonalizeViewUp()
        ren.ResetCameraClippingRange()
        self.request_render()

    def _on_move(self, obj, ev):
        if self._bar_drag is not None:
            self._drag_bar(self._event_pos())
            return
        if getattr(self, "_rot_last", None) is not None:
            self._rotate_view(self._event_pos())
            return
        if self.draw is not None and self._navigating:
            self.style.OnMouseMove()            # pan / rotate / zoom without leaving the draw mode
            p = self._draw_point(self._event_pos())
            self.draw.current = p
            self._show_snap_marker(p, self.snap_kind)
            return
        if self.draw is not None:
            pos = self._event_pos()
            p = self._draw_point(pos)
            self.draw.current = p
            self._show_snap_marker(p, self.snap_kind)
            self._show_dimensions(p, pos)
            self._update_preview()
            self.cursorMoved.emit(p)
            return
        if self._band is not None and not QApplication.mouseButtons() & Qt.LeftButton:
            # the release went elsewhere (another tab, window or dialog took the mouse): no rectangle stays
            self._show_band(None)
            self._band = None
            self._press_pos = None
        if self._band is not None and self._press_pos is not None:
            pos = self._event_pos()
            p0 = self._band[0]
            if self._band[1] is not None or abs(pos[0] - p0[0]) + abs(pos[1] - p0[1]) > 3:
                if self._hover_actors:
                    self._clear_hover(render=False)
                self._show_band(pos)
            return
        self.style.OnMouseMove()
        if self.prehighlight and not self._navigating and self._press_pos is None and self._rpress_pos is None:
            pos = self._event_pos()
            if self._hover_pos is None or abs(pos[0] - self._hover_pos[0]) + abs(pos[1] - self._hover_pos[1]) > 2:
                self._hover_index = 0
            self._hover_pos = pos
            if not self._hover_timer.isActive():
                self._hover_timer.start(40)
        elif self._hover_actors:
            self._clear_hover()

    # ------------------------------------------------------------------------------------------
    # picking
    # ------------------------------------------------------------------------------------------
    def _actor_owner(self, actor, part: str) -> str | None:
        for name, a in self.actors.items():
            if getattr(a, part) is actor:
                return name
        return None

    def _surface_hits(self, pos, max_hits: int = 12) -> list[tuple[float, str, int]]:
        """All object surfaces under the cursor, front to back. Coincident surfaces (a sheet lying on a
        solid face, e.g. a trace on a substrate) count as the same depth and the sheet comes first,
        as it is drawn on top."""
        ren = self.plotter.renderer
        # the picker sees only what lies between the clipping planes: after a body that grew the scene they still
        # held the old range, and the outermost body could not be picked (#619)
        ren.ResetCameraClippingRange()
        cam = np.array(ren.GetActiveCamera().GetPosition())
        hits, disabled = [], []
        try:
            for _ in range(max_hits):
                self.picker.Pick(pos[0], pos[1], 0, ren)
                actor = self.picker.GetActor()
                if actor is None:
                    break
                name = self._actor_owner(actor, "surface")
                actor.PickableOff()
                disabled.append(actor)
                if name is None:
                    continue
                d = float(np.linalg.norm(np.array(self.picker.GetPickPosition()) - cam))
                hits.append((d, name, int(self.picker.GetCellId())))
        finally:
            for a in disabled:
                a.PickableOn()
        if not hits:
            return []
        b = np.array(ren.ComputeVisiblePropBounds()).reshape(3, 2)
        tol = 1e-4 * max(float(np.linalg.norm(b[:, 1] - b[:, 0])), 1e-12)
        hits.sort(key=lambda h: h[0])
        out, i = [], 0
        while i < len(hits):            # group coincident hits, sheets before solids inside a group
            j = i
            while j + 1 < len(hits) and hits[j + 1][0] - hits[i][0] <= tol:
                j += 1
            grp = sorted(hits[i:j + 1], key=lambda h: self.actors[h[1]].dim)
            out += grp
            i = j + 1
        # a (mostly transparent) region around the model would catch every click: the objects inside
        # come first, the region is still reached by clicking again / B
        des = self.doc.design

        def background(h):
            if not des.has_obj(h[1]):
                return False
            o = des.obj(h[1])
            return o.history[0].kind == "CreateRegion" or float(o.transparency) >= 0.7
        front = [h for h in out if not background(h)]
        return front + [h for h in out if background(h)] if front else out

    def next_behind(self) -> None:
        """B key: pre-highlight the next object/face behind the one under the cursor."""
        if self._hover_pos is None:
            return
        self._hover_index += 1
        self._update_hover()

    def peek(self, pos, k: int = 0) -> tuple[list[Pick], int, int]:
        """What a click at pos would select, taking the k-th surface behind. Returns (picks, k, n)."""
        mode = self.doc.selection_mode
        if mode == "object":
            ln = self._nearest_edge(pos, dims=(0, 1))
            if ln is not None:
                return [Pick(ln[0], -1)], 0, 1
        if mode in ("object", "face"):
            hits = self._surface_hits(pos)
            if not hits:
                return [], 0, 0
            k = k % len(hits)
            _, name, cid = hits[k]
            if mode == "object":
                return [Pick(name, -1)], k, len(hits)
            mesh = self.actors[name].mesh
            if mesh is None or cid < 0:
                return [], k, len(hits)
            return [Pick(name, int(mesh.cell_data["face"][cid]))], k, len(hits)
        return self._pick_line_point(pos, mode), 0, 1

    def _update_hover(self) -> None:
        pos = self._hover_pos
        if pos is None or self.draw is not None or not self.prehighlight:
            self._clear_hover()
            return
        try:
            picks, k, n = self.peek(pos, self._hover_index)
        except Exception:  # noqa: BLE001
            picks, k, n = [], 0, 0
        self._hover_index = k
        key = (self.doc.selection_mode, tuple((p.obj, p.index) for p in picks))
        if self._hover is not None and self._hover[2] == key:
            self._hover = (pos, picks, key)
            return
        self._clear_hover(render=False)
        self._hover = (pos, picks, key)
        sel = {(s.obj, s.index) for s in self.doc.selection}
        for pk in picks:
            if (pk.obj, pk.index) in sel:
                continue
            a = self.actors.get(pk.obj)
            if a is None:
                continue
            mode = self.doc.selection_mode
            color = HOVER if _colors(self)["selection"] == HIGHLIGHT else _colors(self)["selection"]
            if mode == "object" and a.mesh is not None:
                self._hover_actors.append(self._plain_actor(a.mesh, color, opacity=0.45))
            elif mode == "face" and a.mesh is not None:
                sub = a.mesh.extract_cells(np.where(a.mesh.cell_data["face"] == pk.index)[0])
                if sub.n_cells:
                    self._hover_actors.append(self._plain_actor(sub, color, opacity=0.6))
            elif mode == "edge" and a.edge_mesh is not None:
                sub = a.edge_mesh.extract_cells(np.where(a.edge_mesh.cell_data["edge"] == pk.index)[0])
                self._hover_actors.append(self._plain_actor(sub, color, line_width=4))
            elif mode == "vertex":
                t = self.doc.tess.get(pk.obj)
                if t is not None and pk.index < len(t.vertices):
                    self._hover_actors.append(self._plain_actor(
                        pv.PolyData(np.asarray(t.vertices[pk.index], float).reshape(1, 3)), color,
                        point_size=12, spheres=True))
        for act in self._hover_actors:
            try:
                act.GetMapper().SetResolveCoincidentTopologyToPolygonOffset()
                act.GetMapper().SetRelativeCoincidentTopologyPolygonOffsetParameters(-2, -2)
            except Exception:  # noqa: BLE001
                pass
        if n > 1 and picks:
            self.hoverInfo.emit(f"{picks[0].obj}  ({k + 1}/{n} under the cursor, B: next behind)")
        else:
            self.hoverInfo.emit(picks[0].obj if picks else "")
        self.request_render()

    def _clear_hover(self, render: bool = True) -> None:
        for act in self._hover_actors:
            self._drop_actor(act)
        self._hover_actors = []
        self._hover = None
        if render:
            self.request_render()

    PICK_PX = 8     # screen distance (pixels) within which a line or edge is picked

    def _edge_segments(self):
        """Every edge polyline segment of all objects as flat arrays, rebuilt only when the objects change:
        (names, actors, points, segment start/end point, object of each segment, line of each segment, edge id
        of each line). Lines are numbered over all objects in the order of self.actors."""
        key = tuple((n, id(a.edge_mesh)) for n, a in self.actors.items())
        if self._edge_cache is not None and self._edge_cache[0] == key:
            return self._edge_cache[1]
        from vtkmodules.util.numpy_support import vtk_to_numpy
        names, acts, P, IA, IB, SO, SC, EID = [], [], [], [], [], [], [], []
        npt = ncell = 0
        for k, (name, a) in enumerate(self.actors.items()):
            names.append(name)
            acts.append(a)
            em = a.edge_mesh
            if em is None or em.n_cells == 0:
                continue
            ca = em.GetLines()
            off = vtk_to_numpy(ca.GetOffsetsArray()).astype(np.int64)
            con = vtk_to_numpy(ca.GetConnectivityArray()).astype(np.int64)
            i = np.arange(len(con) - 1)
            i = i[~np.isin(i, off[1:-1] - 1)]          # no segment from the end of one line to the next line
            P.append(np.asarray(em.points, float))
            IA.append(con[i] + npt)
            IB.append(con[i + 1] + npt)
            SO.append(np.full(len(i), k))
            SC.append(np.searchsorted(off, i, side="right") - 1 + ncell)
            EID.append(np.asarray(em.cell_data["edge"]))
            npt += em.n_points
            ncell += len(off) - 1
        cat = lambda L, dt: np.concatenate(L).astype(dt) if L else np.zeros(0, dt)  # noqa: E731
        data = (names, acts, np.vstack(P) if P else np.zeros((0, 3)), cat(IA, np.int64), cat(IB, np.int64),
                cat(SO, np.int64), cat(SC, np.int64), cat(EID, np.int64))
        # the meshes stay referenced with the cache, so a new mesh can never reuse an id in the key
        self._edge_cache = (key, data, [a.edge_mesh for a in acts])
        return data

    def _nearest_edge(self, pos, dims=None, px: float | None = None) -> tuple[str, int] | None:
        """Visible edge (or polyline) closest to the cursor in screen space, within PICK_PX pixels.
        Much easier to hit than a ray pick on a 1 px line. All segments at once (numpy): a loop over
        the lines took most of a second on models with hundreds of objects."""
        px = self.PICK_PX if px is None else px
        names, acts, X3, ia, ib, so, sc, eid = self._edge_segments()
        use = np.array([a.edge_mesh is not None and a.edges is not None and bool(a.edges.GetVisibility())
                        and (dims is None or a.dim in dims) for a in acts], bool)
        if not len(ia) or not use.any():
            return None
        keep = use[so]
        ia, ib, so, sc = ia[keep], ib[keep], so[keep], sc[keep]
        if not len(ia):
            return None
        ren = self.plotter.renderer
        w, h = ren.GetSize()
        cam = ren.GetActiveCamera()
        M = np.array([[cam.GetCompositeProjectionTransformMatrix(w / max(h, 1), -1, 1).GetElement(i, j)
                       for j in range(4)] for i in range(4)])
        X = np.c_[X3, np.ones(len(X3))] @ M.T
        wv = X[:, 3]
        ok = wv > 1e-12
        ws = np.where(ok, wv, 1)
        xy = np.empty((len(X3), 2))
        xy[:, 0] = (X[:, 0] / ws + 1) * 0.5 * w
        xy[:, 1] = (X[:, 1] / ws + 1) * 0.5 * h
        z = X[:, 2] / ws
        P = np.array(pos, float)
        A, B = xy[ia], xy[ib]
        d = B - A
        L2 = np.maximum((d ** 2).sum(1), 1e-12)
        t = np.clip(((P - A) * d).sum(1) / L2, 0, 1)
        dist = np.linalg.norm(A + t[:, None] * d - P, axis=1)
        dist[~(ok[ia] & ok[ib])] = np.inf
        # per line its closest segment (the first one on a tie), then the line nearest on screen, nearer in
        # depth among equally near ones, the first line on a full tie
        order = np.lexsort((dist, sc))
        first = np.r_[True, sc[order][1:] != sc[order][:-1]]
        j = order[first]
        j = j[dist[j] <= px]
        if not len(j):
            return None
        depth = z[ia[j]] + t[j] * (z[ib[j]] - z[ia[j]])
        b = j[np.lexsort((sc[j], depth, np.round(dist[j] / 2)))[0]]
        return names[int(so[b])], int(eid[sc[b]])

    def _pick_line_point(self, pos, mode) -> list[Pick]:
        ren = self.plotter.renderer
        if mode == "edge":
            hit = self._nearest_edge(pos)
            return [Pick(hit[0], hit[1])] if hit else []
        if mode == "vertex":
            self.point_picker.Pick(pos[0], pos[1], 0, ren)
            actor = self.point_picker.GetActor()
            name = self._actor_owner(actor, "vertices") if actor else None
            if name is None:
                return []
            return [Pick(name, int(self.point_picker.GetPointId()))]
        return []

    def pick(self, pos, cycle: bool = True) -> list[Pick]:
        """What lies under the screen position pos. A click again on the same spot steps to the next item behind;
        cycle=False keeps the item picked there last (a right click or the second click of a double click)."""
        mode = self.doc.selection_mode
        ren = self.plotter.renderer
        hv = self._hover
        if hv is not None and hv[2][0] == mode and abs(hv[0][0] - pos[0]) + abs(hv[0][1] - pos[1]) <= 3 \
                and self._hover_index > 0:
            # B was used: select exactly what is pre-highlighted
            self._last_hits = None
            picks = hv[1]
            self._clear_hover(render=False)
            return picks
        self._clear_hover(render=False)
        if mode == "object":
            ln = self._nearest_edge(pos, dims=(0, 1))
            if ln is not None:      # polylines have no surface: pick them by screen distance
                self._last_hits = None
                return [Pick(ln[0], -1)]
        if mode in ("object", "face"):
            hits = self._surface_hits(pos)
            if not hits:
                self._last_hits = None
                return []
            # clicking again on the same spot cycles through everything under the cursor (front to back)
            key = [mode] + [(h[1], h[2]) for h in hits]
            last = getattr(self, "_last_hits", None)
            k = 0
            if last and abs(last[0][0] - pos[0]) + abs(last[0][1] - pos[1]) <= 3 and last[1] == key:
                k = (last[2] + 1) % len(hits) if cycle else last[2]
            self._last_hits = (pos, key, k)
            _, name, cid = hits[k]
            if k > 0 and cycle:
                self.doc.message.emit("info", f"Picked {name} ({k + 1}/{len(hits)} under cursor; "
                                              "click again to select the next one behind)")
            if mode == "object":
                return [Pick(name, -1)]
            mesh = self.actors[name].mesh
            if mesh is None or cid < 0:
                return []
            return [Pick(name, int(mesh.cell_data["face"][cid]))]
        if mode == "edge":
            return self._pick_line_point(pos, mode)
        if mode == "vertex":
            self.point_picker.Pick(pos[0], pos[1], 0, ren)
            actor = self.point_picker.GetActor()
            name = self._actor_owner(actor, "vertices") if actor else None
            if name is None:
                return []
            return [Pick(name, int(self.point_picker.GetPointId()))]
        return []

    # ------------------------------------------------------------------------------------------
    # box selection
    # ------------------------------------------------------------------------------------------
    def _show_band(self, pos) -> None:
        """Draw the selection rectangle from the press position to pos (None removes it)."""
        if self._band is None:
            return
        p0, fill, line = self._band
        ren = self.plotter.renderer
        if pos is None:
            for act in (fill, line):
                if act is not None:
                    ren.RemoveViewProp(act)
            self._band = (p0, None, None)
            self.request_render()
            return
        x0, y0 = p0
        x1, y1 = pos
        corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        if fill is None:
            fill, line = vtk.vtkActor2D(), vtk.vtkActor2D()
            for act, opacity in ((fill, 0.12), (line, 0.9)):
                m = vtk.vtkPolyDataMapper2D()
                act.SetMapper(m)
                act.GetProperty().SetColor(*_rgb(_colors(self)["outline"]))
                act.GetProperty().SetOpacity(opacity)
                act.PickableOff()
                ren.AddViewProp(act)
            line.GetProperty().SetLineWidth(1.5)
            self._band = (p0, fill, line)
        pts = vtk.vtkPoints()
        for x, y in corners:
            pts.InsertNextPoint(x, y, 0)
        for act, closed in ((fill, False), (line, True)):
            cells = vtk.vtkCellArray()
            ids = [0, 1, 2, 3, 0] if closed else [0, 1, 2, 3]
            cells.InsertNextCell(len(ids))
            for i in ids:
                cells.InsertCellPoint(i)
            pd = vtk.vtkPolyData()
            pd.SetPoints(pts)
            pd.SetLines(cells) if closed else pd.SetPolys(cells)
            act.GetMapper().SetInputData(pd)
        self.request_render()

    def _box_parts(self, name: str, t, mode: str) -> list[tuple[int, np.ndarray]]:
        """The selectable parts of one object in a selection mode: (pick index, its points in world)."""
        if mode == "object":
            X = [np.asarray(t.points, float).reshape(-1, 3)] + [np.asarray(e, float).reshape(-1, 3)
                                                                  for e in t.edges]
            X = np.vstack(X) if X else np.empty((0, 3))
            return [(-1, X)] if len(X) else []
        if mode == "face":
            if not len(t.tris):
                return []
            tris, tf, P = np.asarray(t.tris), np.asarray(t.tri_face), np.asarray(t.points, float)
            return [(int(f), P[np.unique(tris[tf == f])]) for f in np.unique(tf)]
        if mode == "edge":
            return [(i, np.asarray(e, float).reshape(-1, 3)) for i, e in enumerate(t.edges) if len(e)]
        if mode == "vertex":
            return [(i, np.asarray(v, float).reshape(1, 3)) for i, v in enumerate(np.asarray(t.vertices))]
        return []

    def box_picks(self, p0, p1) -> list[Pick]:
        """Everything (objects, or faces / edges / vertices in those modes) of the visible objects that
        lies completely inside the screen rectangle p0-p1 and in front of the camera."""
        xmin, xmax = sorted((p0[0], p1[0]))
        ymin, ymax = sorted((p0[1], p1[1]))
        mode = self.doc.selection_mode
        out, seen = [], set()
        for name, t in self.doc.tess.items():
            a = self.actors.get(name)
            if a is None:
                continue
            shown = [act for act in (a.surface, a.edges) if act is not None]
            if not shown or not any(act.GetVisibility() for act in shown):
                continue
            seen.add(name)
            for index, X in self._box_parts(name, t, mode):
                if not len(X):
                    continue
                xy, ok = self._display_coords(X)
                if ok.all() and (xy[:, 0] >= xmin).all() and (xy[:, 0] <= xmax).all() \
                        and (xy[:, 1] >= ymin).all() and (xy[:, 1] <= ymax).all():
                    out.append(Pick(name, index))
        if mode == "object":
            # a group is one unit: take it only when every shown member is inside (the selection expands
            # a member to its whole group)
            from ..model import groups as G
            des = self.doc.design
            inside = {p.obj for p in out}
            out = [p for p in out if not des.has_obj(p.obj) or not des.obj(p.obj).group
                   or set(G.members(des, des.obj(p.obj).group)) & seen <= inside]
        return out

    # ------------------------------------------------------------------------------------------
    # geometry display
    # ------------------------------------------------------------------------------------------
    def refresh_cs(self) -> None:
        """Working CS (drawing frame, grid, triad): the only coordinate system shown in the view."""
        from ..model import coordsys
        des = self.doc.design
        ev = self.doc.evaluator()
        try:
            self.wcs = coordsys.frame(des, des.working_cs, ev)
        except (KeyError, ValueError, Exception):  # noqa: BLE001
            self.wcs = self._identity
        self.working_cs.set_frame(*self.wcs)
        self.working_cs.name = des.working_cs
        for a in self._cs_actors:
            a.remove()
        self._cs_actors = []
        self.update_grid()

    def refresh_geometry(self) -> None:
        des = self.doc.design
        try:
            self.refresh_cs()
        except Exception:  # noqa: BLE001
            pass
        live = {o.name: o for o in des.live_objects()}
        for name in list(self.actors):
            t = self.doc.tess.get(name)
            if name not in live or t is None or id(t) != self.actors[name].tess_id:
                self._remove_obj(name)
        for name, o in live.items():
            t = self.doc.tess.get(name)
            if t is None:
                continue
            if name not in self.actors:
                self.actors[name] = self._make_actors(name, t)
        self._depth_order()
        self.update_grid()
        self.refresh_selection(full=True)
        self._refresh_assignments()
        self.plotter.renderer.ResetCameraClippingRange()    # a body that grew the scene must not lie beyond the far plane
        if self._first_fit and self.doc.tess:
            self._first_fit = False
            self.fit_all()
        elif not live and not self._first_fit:
            # model emptied: back to the 10 cm working area. Bodies that only failed to build for a moment (a variable
            # value typed on the way to the one that is meant) are not an empty model: refitting then, and again when
            # they were back, moved the camera.
            self._first_fit = True
            self.fit_all()
        self.request_render()

    def _remove_obj(self, name: str) -> None:
        a = self.actors.pop(name, None)
        if a:
            for act in (a.surface, a.edges, a.vertices):
                if act is not None:
                    self._drop_actor(act)

    def _make_actors(self, name: str, t) -> ObjActors:
        a = ObjActors(tess_id=id(t), dim=int(getattr(t, "dim", 3)))
        if len(t.tris):
            # one vertex per (point, CAD face): normals are smooth inside a curved face and sharp at its
            # edges, so spheres and cones look round instead of faceted
            from ..kernel.display import face_smooth_polydata
            mesh = face_smooth_polydata(t.points, t.tris, t.tri_face)
            a.mesh = mesh
            a.surface = self._plain_actor(mesh, "#999999", pickable=True)
            a.surface.GetProperty().SetInterpolationToPhong()
            # coplanar faces: pull sheets forward by a hair so they win over the solid face they lie on,
            # small enough that a sheet behind a thin solid (ground under a substrate) stays hidden
            mp = a.surface.GetMapper()
            mp.SetResolveCoincidentTopologyToPolygonOffset()
            if t.dim == 2:
                mp.SetRelativeCoincidentTopologyPolygonOffsetParameters(-1, -1)
            else:
                mp.SetRelativeCoincidentTopologyPolygonOffsetParameters(0, 0)
        if t.edges:
            pts, lines, eids = [], [], []
            off = 0
            for i, e in enumerate(t.edges):
                if len(e) < 2:
                    continue
                pts.append(e)
                n = len(e)
                lines.append(np.r_[n, np.arange(off, off + n)])
                eids.append(i)
                off += n
            if pts:
                em = pv.PolyData(np.vstack(pts), lines=np.concatenate(lines))
                em.cell_data["edge"] = np.array(eids)
                a.edge_mesh = em
                a.edges = self._plain_actor(em, "#202020", line_width=1, pickable=True)
        if len(t.vertices):
            vm = pv.PolyData(np.asarray(t.vertices, float))
            a.vertices = self._plain_actor(vm, "#000000", point_size=7, spheres=True, pickable=True)
            a.vertices.SetVisibility(self.doc.selection_mode == "vertex")
        return a

    def _objects(self) -> dict:
        """Design objects by name, built once per refresh: Design.obj() searches the whole list, which
        made restyling hundreds of objects quadratic."""
        objs = {}
        for o in self.doc.design.objects:
            objs.setdefault(o.name, o)       # the first one, as Design.obj() finds it
        return objs

    def _style_obj(self, name: str, objs: dict | None = None) -> None:
        a = self.actors.get(name)
        o = (objs if objs is not None else self._objects()).get(name)
        if a is None or o is None:
            return
        vis = o.visible
        if a.surface is not None:
            prop = a.surface.GetProperty()
            prop.SetColor(*_rgb(o.color))
            op = max(0.0, min(1.0, 1.0 - float(o.transparency)))
            if self.overlay_actors:   # see field overlays through the model, like a transparent view
                op = min(op, 0.2)
            prop.SetOpacity(op)
            prop.SetRepresentationToWireframe() if o.wireframe else prop.SetRepresentationToSurface()
            a.surface.SetVisibility(vis)
            # an almost invisible body (air) must not catch the clicks meant for what is inside it, but in face mode
            # its faces are the ones ports and boundaries are assigned to (#700)
            a.surface.SetPickable(vis and (o.transparency < 0.95 or self.doc.selection_mode == "face"))
            if o.history[0].kind == "CreateRegion":
                a.surface.SetPickable(vis)
        if a.edges is not None:
            a.edges.SetVisibility(vis)
            # dark theme: edges seen against the background (lines, wireframe, air) are light
            light = theme.dark and (a.surface is None or o.wireframe or o.transparency > 0.5)
            a.edges.GetProperty().SetColor(*_rgb("#aab2c3" if light else "#202020"))
            a.edges.GetProperty().SetLineWidth(1)
            a.edges.GetProperty().SetOpacity(0.35 if o.transparency > 0.5 else 1.0)
        if a.vertices is not None:
            a.vertices.SetVisibility(vis and self.doc.selection_mode == "vertex")

    def restyle_all(self) -> None:
        self.refresh_selection(full=True)

    # ------------------------------------------------------------------------------------------
    # selection / assignment highlight
    # ------------------------------------------------------------------------------------------
    def _clear_highlight(self) -> None:
        for act in self.highlight_actors:
            self._drop_actor(act)
        self.highlight_actors = []

    def refresh_selection(self, full: bool = False) -> None:
        """Selection colours. Only the objects that were or are selected are restyled, unless full is set
        or the selection mode changed (vertex markers show or hide everywhere)."""
        self._clear_highlight()
        objs = self._objects()
        mode = self.doc.selection_mode
        sel = {s.obj for s in self.doc.selection}
        if full or mode != self._styled_mode:
            names = list(self.actors)
        else:
            names = [n for n in self._styled_sel | sel if n in self.actors]
        for n in names:
            self._style_obj(n, objs)
        for n in names:
            a = self.actors[n]
            if a.vertices is not None:
                a.vertices.SetVisibility(mode == "vertex")
        self._styled_sel, self._styled_mode = sel, mode
        for s in self.doc.selection:
            a = self.actors.get(s.obj)
            if a is None:
                continue
            hl = self._highlight_color(s.obj)
            if s.index < 0 or self.doc.selection_mode == "object":
                if a.surface is not None:
                    a.surface.GetProperty().SetColor(*_rgb(hl))
                    if s.obj in objs and objs[s.obj].transparency > 0.5:
                        self._add_highlight_mesh(a.mesh, hl, opacity=0.35)
                if a.edges is not None:
                    a.edges.GetProperty().SetColor(*_rgb(_colors(self)["outline"]))
                    a.edges.GetProperty().SetLineWidth(2.5)
            elif self.doc.selection_mode == "face" and a.mesh is not None:
                sub = a.mesh.extract_cells(np.where(a.mesh.cell_data["face"] == s.index)[0])
                self._add_highlight_mesh(sub, hl)
                try:                                  # red outline of the face
                    rim = sub.extract_surface(algorithm="dataset_surface").extract_feature_edges(boundary_edges=True, feature_edges=False,
                                                                      manifold_edges=False, non_manifold_edges=False)
                    if rim.n_cells:
                        act = self._plain_actor(rim, _colors(self)["outline"], line_width=2.5)
                        act.GetMapper().SetResolveCoincidentTopologyToPolygonOffset()
                        act.GetMapper().SetRelativeCoincidentTopologyLineOffsetParameters(-2, -300)
                        self.highlight_actors.append(act)
                except Exception:  # noqa: BLE001
                    pass
            elif self.doc.selection_mode == "edge" and a.edge_mesh is not None:
                sub = a.edge_mesh.extract_cells(np.where(a.edge_mesh.cell_data["edge"] == s.index)[0])
                self.highlight_actors.append(self._plain_actor(sub, _colors(self)["outline"], line_width=5))
            elif self.doc.selection_mode == "vertex":
                t = self.doc.tess.get(s.obj)
                if t is not None and s.index < len(t.vertices):
                    self.highlight_actors.append(self._plain_actor(
                        pv.PolyData(np.asarray(t.vertices[s.index], float).reshape(1, 3)), _colors(self)["outline"],
                        point_size=14, spheres=True))
        self.request_render()

    def _highlight_color(self, name: str) -> str:
        """Selection colour: a brighter gold for conductors; a colour chosen in the Options is used for both."""
        try:
            from ..model.materials import is_conductor
            o = self.doc.design.obj(name)
            if _colors(self)["selection"] == HIGHLIGHT and is_conductor(self.doc.project.material(o.material)):
                return HIGHLIGHT_METAL
        except Exception:  # noqa: BLE001
            pass
        return _colors(self)["selection"]

    def _add_highlight_mesh(self, mesh, color, opacity=1.0) -> None:
        if mesh is None or mesh.n_cells == 0:
            return
        act = self._plain_actor(mesh, color, opacity=opacity)
        mapper = act.GetMapper()
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-1.5, -2)
        self.highlight_actors.append(act)

    def show_thicken_arrows(self, names: list[str], reverse: bool = False, both: bool = False) -> None:
        """Arrows on the sheets in names pointing where Thicken sheet grows (both ways with both)."""
        from ..kernel.occ import thicken_direction
        self.clear_thicken_arrows(render=False)
        for name in names:
            a = self.actors.get(name)
            if a is None or a.dim != 2 or a.mesh is None or a.mesh.n_points < 3:
                continue
            P = np.asarray(a.mesh.points, float)
            c = P.mean(axis=0)
            # the normal of the best fitting plane; its sign does not matter, thicken_direction sets it
            n = np.linalg.svd(P - c, full_matrices=False)[2][-1]
            d = thicken_direction(n, reverse)
            size = float(np.linalg.norm(np.ptp(P, axis=0)))
            L = 0.3 * size if np.isfinite(size) and size > 0 else 1.0
            for v in ((d, -d) if both else (d,)):
                arrow = pv.Arrow(start=c, direction=v, scale=L, tip_length=0.25, tip_radius=0.08,
                                 shaft_radius=0.03)
                act = self.plotter.add_mesh(arrow, color="#c2185b", pickable=False, render=False,
                                            reset_camera=False)
                # drawn over the model, so an arrow pointing behind the sheet is not hidden by it
                self.plotter.renderer.RemoveActor(act)
                self._top_layer().AddActor(act)
                self.direction_actors.append(act)
        self.request_render()

    def clear_thicken_arrows(self, render: bool = True) -> None:
        for act in self.direction_actors:
            self._top_layer().RemoveActor(act)
        self.direction_actors = []
        if render:
            self.request_render()

    def _top_layer(self):
        """A renderer on top of the model with the same camera, for helpers that must stay visible."""
        r = getattr(self, "_top_ren", None)
        if r is None:
            rw = self.plotter.render_window
            rw.SetNumberOfLayers(max(2, rw.GetNumberOfLayers()))
            r = vtk.vtkRenderer()
            r.SetLayer(1)
            r.InteractiveOff()
            r.SetViewport(self.plotter.renderer.GetViewport())
            r.SetActiveCamera(self.plotter.renderer.GetActiveCamera())
            rw.AddRenderer(r)
            self._top_ren = r
        return r

    def show_assignments(self, assignments: list, kind_colors: dict | None = None) -> None:
        """Highlight the faces of boundaries/excitations (selected in the project tree)."""
        for act in self.assignment_actors:
            self.plotter.remove_actor(act, render=False)
        self.assignment_actors = []
        for act in self.assignment_top_actors:
            self._top_layer().RemoveActor(act)
        self.assignment_top_actors = []
        self._shown = (list(assignments), kind_colors)
        colors = {**BOUNDARY_COLORS, **STATIC_BOUNDARY_COLORS, **MS_BOUNDARY_COLORS, **EXCITATION_COLORS, **(kind_colors or {})}
        for a in assignments:
            color = colors.get(a.kind, "#ff00ff")
            refs = [(f.obj, f.face) for f in a.faces] + [(o, -1) for o in a.objects]
            for obj, face in refs:
                act = self.actors.get(obj)
                if act is None or act.mesh is None:
                    continue
                mesh = act.mesh if face < 0 else act.mesh.extract_cells(np.where(act.mesh.cell_data["face"] == face)[0])
                if mesh.n_cells == 0:
                    continue
                ac = self.plotter.add_mesh(mesh, color=color, opacity=0.85, pickable=False, render=False,
                                           reset_camera=False)
                m = ac.GetMapper()
                m.SetResolveCoincidentTopologyToPolygonOffset()
                m.SetRelativeCoincidentTopologyPolygonOffsetParameters(-2, -3)
                self.assignment_actors.append(ac)
            if a.kind == "Incident Plane Wave":
                self._plane_wave_arrows(a)
            # integration lines: lumped port / RLC, and one per mode of a wave port
            from ..model.objframe import global_points, point_keys
            keys = [k for k in point_keys(getattr(a, "props", {}) or {}) if k.startswith("IntegrationLine")]
            if a.kind == "Wave Port":
                n = max(1, int(float(a.props.get("NumberOfModes", "1") or 1)))
                keys = [k for k in keys if (int(k[15:]) if k[15:] else 1) <= n]
            for key in sorted(keys):
                if not a.props.get(key, "").strip():
                    continue
                try:
                    pts = global_points(self.doc.design, a, key, self.doc.evaluator())
                    if len(pts) == 2:
                        p0, p1 = np.asarray(pts[0]), np.asarray(pts[1])
                        arrow = pv.Arrow(start=p0, direction=p1 - p0, scale=float(np.linalg.norm(p1 - p0)),
                                         tip_length=0.25, tip_radius=0.08, shaft_radius=0.03)
                        self.assignment_actors.append(self.plotter.add_mesh(arrow, color="#000000", pickable=False,
                                                                            render=False, reset_camera=False))
                except Exception:  # noqa: BLE001
                    pass
        self.request_render()

    def _refresh_assignments(self) -> None:
        """Draws the shown boundaries/excitations again on the rebuilt geometry, so faces and integration
        lines follow their moved objects."""
        shown, colors = getattr(self, "_shown", ([], None))
        if not shown:
            return
        des = self.doc.design
        now = []
        for a in shown:
            try:
                now.append(des.assignment(a.name))
            except (KeyError, AttributeError):
                pass                        # deleted meanwhile
        self.show_assignments(now, colors)

    def _plane_wave_arrows(self, a) -> None:
        """draws the incident plane wave as its propagation vector k with the E vector at its tip."""
        from ..model import planewave
        try:
            k, e, origin = planewave.vectors(a.props, self.doc.evaluator())
        except Exception:  # noqa: BLE001
            return
        b = self.plotter.bounds
        size = float(np.linalg.norm([b[1] - b[0], b[3] - b[2], b[5] - b[4]]))
        size = size if np.isfinite(size) and size > 0 else 10.0
        L = 0.3 * size
        # both vectors start at the zero phase position, k (yellow) and Eo (red), same length and thickness.
        # They are drawn over the model like the working CS triad: their labels are 2D text that is never
        # hidden, so with a solid at the zero phase position the arrows were cut by its faces and edges
        # while k and Eo floated beside them.
        top = self._top_layer()
        dot = pv.Sphere(radius=0.04 * L, center=origin)
        parts = [(dot, "#f1c40f")]
        for d, col in ((k, "#f1c40f"), (e, "#e74c3c")):
            parts.append((pv.Arrow(start=origin, direction=d, scale=L, tip_length=0.2, tip_radius=0.06,
                                   shaft_radius=0.02), col))
        for mesh, col in parts:
            act = self.plotter.add_mesh(mesh, color=col, pickable=False, render=False, reset_camera=False)
            self.plotter.renderer.RemoveActor(act)
            top.AddActor(act)
            self.assignment_top_actors.append(act)
        lab = self.plotter.add_point_labels(np.array([origin + k * L * 1.1, origin + e * L * 1.1]),
                                            ["k", "Eo"], text_color=theme.ink("black"), font_size=14, shape=None,
                                            show_points=False, always_visible=True, render=False,
                                            reset_camera=False, name="pw_labels")
        self.assignment_actors.append(lab)

    # ------------------------------------------------------------------------------------------
    # overlays (fields, mesh)
    # ------------------------------------------------------------------------------------------
    def set_overlay(self, name: str, meshes: list[tuple[pv.DataSet, dict]], render: bool = True) -> None:
        self.remove_overlay(name, render=False)
        acts = []
        bars = []
        for mesh, kw in meshes:
            kw = dict(kw)
            sb = kw.get("scalar_bar_args")
            if kw.get("show_scalar_bar", True) and kw.get("scalars") is not None and isinstance(sb, dict) \
                    and sb.get("title"):
                # one colour bar per overlay: pyvista joins mappers with the same title into one bar
                # (and one colour range), so two Mag_E plots would share their scale
                sb = dict(sb, title=f"{name}\n{sb['title']}")
                kw["scalar_bar_args"] = sb
                bars.append(sb["title"])
            kw.setdefault("pickable", False)
            kw.setdefault("render", False)
            kw.setdefault("reset_camera", False)
            act = self.plotter.add_mesh(mesh, **kw)
            try:
                m = act.GetMapper()
                m.SetResolveCoincidentTopologyToPolygonOffset()
                m.SetRelativeCoincidentTopologyPolygonOffsetParameters(-2.5, -4)
                if getattr(mesh, "n_lines", 0) and mesh.n_lines == mesh.n_cells:
                    # mesh lines on top of a plotted surface (solver grid): drawn in front of it
                    m.SetRelativeCoincidentTopologyLineOffsetParameters(-2, -300)
            except Exception:  # noqa: BLE001
                pass
            try:
                act._hzn_opacity = float(act.GetProperty().GetOpacity())
            except Exception:  # noqa: BLE001
                pass
            acts.append(act)
        self.overlay_actors[name] = acts
        self.overlay_bars[name] = bars
        self._apply_overlay_focus()
        self._layout_bars()
        self.restyle_all()
        if render:
            self.request_render()

    def remove_overlay(self, name: str, render: bool = True) -> None:
        had = name in self.overlay_actors
        for act in self.overlay_actors.pop(name, []):
            self.plotter.remove_actor(act, render=False)
        for t in self.overlay_bars.pop(name, []):
            try:
                self.plotter.remove_scalar_bar(t, render=False)
            except Exception:  # noqa: BLE001
                pass
        if had and not self.overlay_actors:
            self.restyle_all()
        if had:
            self._layout_bars()
        if render:
            self.request_render()

    def clear_overlays(self) -> None:
        for n in list(self.overlay_actors):
            self.remove_overlay(n, render=False)
        self.request_render()

    def set_overlay_focus(self, names) -> None:
        """Overlays in names drawn as set up, all others at half their opacity; None: all as set up."""
        self.overlay_focus = set(names) if names else None
        self._apply_overlay_focus()
        self.request_render()

    def _apply_overlay_focus(self) -> None:
        foc = self.overlay_focus
        for name, acts in self.overlay_actors.items():
            f = 1.0 if foc is None or name in foc else 0.5
            for act in acts:
                try:
                    act.GetProperty().SetOpacity(getattr(act, "_hzn_opacity", 1.0) * f)
                except Exception:  # noqa: BLE001
                    pass

    def set_appearance(self, colors: dict) -> None:
        """Colours of the 3D view (keys of APPEARANCE; missing ones keep their default). On a dark background
        the scale bar and the axes are labelled white."""
        new = appearance_defaults() | {k: v for k, v in colors.items() if k in APPEARANCE and v}
        if new == self.colors:
            return
        self.colors = new
        p = self.plotter
        p.set_background(new["bg_bottom"], top=new["bg_top"])
        dark = self.on_dark()
        self._layout_bars()
        self.scale_bar.set_ink("#ffffff" if dark else "#000000")
        p.add_axes(interactive=False, line_width=2, color="#ffffff" if dark else "#3b4558",
                   xlabel="X", ylabel="Y", zlabel="Z")
        self.restyle_all()
        self.request_render()

    def on_dark(self) -> bool:
        """Whether the view has a dark background (the dark theme's, or one the user chose)."""
        return sum(w * c for w, c in zip((0.2126, 0.7152, 0.0722), _rgb(self.colors["bg_bottom"]))) < 0.4

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._bars_timer.start(0)

    def _bars_to_size(self) -> None:
        """The boxes of the colour bars are as wide as their titles need in this view."""
        if any(self.overlay_bars.values()):
            self._layout_bars()
            self.request_render()

    def _layout_bars(self) -> None:
        """Colour bars of several overlays side by side from the right edge; a bar the user has dragged stays
        where it was put. Each on a box, so that its text reads over any field or model colour (#771): light with dark
        text, on a dark background dark with light text."""
        try:
            have = dict(self.plotter.scalar_bars.items())
        except Exception:  # noqa: BLE001
            return
        right = 0.97
        for name in self.overlay_actors:
            for t in self.overlay_bars.get(name, []):
                bar = have.get(t)
                if bar is None:
                    continue
                try:
                    self._style_bar(bar)
                    right -= bar.GetWidth()
                    bar.SetPosition(*self.bar_positions.get(name, (max(0.0, right), 0.12)))  # below the cube
                    right -= 0.02
                except Exception:  # noqa: BLE001
                    pass

    def _style_bar(self, bar) -> None:
        bar.SetDrawBackground(self.legend_box)
        bar.SetDrawFrame(self.legend_box)
        ink, box, frame = LEGEND_DARK if self.on_dark() else LEGEND
        for tp in (bar.GetLabelTextProperty(), bar.GetTitleTextProperty()):
            tp.SetColor(*_rgb(ink))
        if self.legend_box:
            back = bar.GetBackgroundProperty()
            back.SetColor(*_rgb(box))
            back.SetOpacity(0.85)
            bar.GetFrameProperty().SetColor(*_rgb(frame))
            bar.SetTextPad(6)
            # VTK centres the lines of the title on the upper edge of the box: an empty line first brings them inside
            bar.SetTitle("\n" + (bar.GetTitle() or "").strip("\n"))
            bar.SetVerticalTitleSeparation(8)
        # the box is wider than the colour strip, so that the title lies inside it: at least 0.11 of the view, more
        # when the title needs it (long plot names, a narrow view); the colour strip keeps its width
        width = 0.11 if self.legend_box else 0.05
        if self.legend_box:
            w = self.plotter.renderer.GetSize()[0]
            if w > 0:
                width = min(max(width, (self._title_width(bar) + 16) / w), 0.6)
        bar.SetWidth(width)
        bar.SetBarRatio(0.22 * 0.11 / width if self.legend_box else 0.375)

    def _title_width(self, bar) -> int:
        """Width of a colour bar's title in pixels, as it is drawn."""
        m = vtk.vtkTextMapper()
        m.SetInput((bar.GetTitle() or "").strip())
        m.SetTextProperty(bar.GetTitleTextProperty())
        return m.GetWidth(self.plotter.renderer)

    def set_legend_box(self, on: bool) -> None:
        self.legend_box = bool(on)
        self._layout_bars()
        self.request_render()

    def _bar_at(self, pos) -> tuple[str, float, float] | None:
        """(overlay, dx, dy) of the colour bar under the event position, dx/dy from its corner in view
        fractions; None outside every bar."""
        w, h = self.plotter.renderer.GetSize()
        if w <= 0 or h <= 0:
            return None
        x, y = pos[0] / w, pos[1] / h
        try:
            have = dict(self.plotter.scalar_bars.items())
        except Exception:  # noqa: BLE001
            return None
        for name in reversed(list(self.overlay_actors)):
            for t in self.overlay_bars.get(name, []):
                bar = have.get(t)
                if bar is None or not bar.GetVisibility():
                    continue
                x0, y0 = bar.GetPosition()
                if x0 <= x <= x0 + bar.GetWidth() and y0 <= y <= y0 + bar.GetHeight():
                    return name, x - x0, y - y0
        return None

    def _drag_bar(self, pos) -> None:
        name, dx, dy = self._bar_drag
        w, h = self.plotter.renderer.GetSize()
        try:
            have = dict(self.plotter.scalar_bars.items())
        except Exception:  # noqa: BLE001
            return
        for t in self.overlay_bars.get(name, []):
            bar = have.get(t)
            if bar is None or w <= 0 or h <= 0:
                continue
            x = min(max(pos[0] / w - dx, 0.0), max(0.0, 1.0 - bar.GetWidth()))
            y = min(max(pos[1] / h - dy, 0.0), max(0.0, 1.0 - bar.GetHeight()))
            self.bar_positions[name] = (x, y)
            bar.SetPosition(x, y)
        self.request_render()

    # ------------------------------------------------------------------------------------------
    # view
    # ------------------------------------------------------------------------------------------
    EMPTY_HALF = 0.05          # half size (m) of the area shown while the model is empty

    def view_bbox(self):
        """Model bounding box, or the 10 cm x 10 cm working area of an empty model."""
        if not self.doc.tess:
            h = self.EMPTY_HALF
            return (-h, -h, -h, h, h, h)       # any drawing plane gets the full 10 cm x 10 cm
        return self.doc.model_bbox()

    def fit_all(self) -> None:
        if not self.doc.tess:
            b = self.view_bbox()
            if self.grid_actor is None:
                self.update_grid()
            n = PLANE_NORMAL[self.grid_plane]
            lo, hi = list(b[:3]), list(b[3:])
            lo[n] = hi[n] = 0.0
            self.plotter.reset_camera(bounds=(lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]), render=False)
        else:
            self.plotter.reset_camera(render=False)
        self.request_render()

    def fit_selection(self) -> None:
        objs = self.doc.selected_objects()
        if not objs:
            return self.fit_all()
        boxes = [self.doc.tess[o].bbox for o in objs if o in self.doc.tess]
        if boxes:
            b = np.array(boxes)
            self.plotter.reset_camera(bounds=(b[:, 0].min(), b[:, 3].max(), b[:, 1].min(), b[:, 4].max(),
                                              b[:, 2].min(), b[:, 5].max()), render=False)
            self.request_render()

    def look_from(self, direction) -> None:
        """View from an edge or corner of the navigation cube: direction from the model to the camera, Z up."""
        d = np.asarray(direction, float)
        self.plotter.view_vector(tuple(d / np.linalg.norm(d)), viewup=(0.0, 0.0, 1.0))
        self.request_render()

    def view(self, which: str) -> None:
        p = self.plotter
        {"iso": p.view_isometric, "top": p.view_xy, "bottom": lambda: p.view_xy(negative=True),
         "front": p.view_xz, "back": lambda: p.view_xz(negative=True), "right": p.view_yz,
         "left": lambda: p.view_yz(negative=True)}[which]()
        self.request_render()

    def screenshot(self, path: str) -> None:
        self.plotter.render()           # pending render requests are not drawn yet
        self.plotter.screenshot(path)

    def is_orthographic(self) -> bool:
        return bool(self.plotter.camera.GetParallelProjection())

    def set_orthographic(self, on: bool) -> None:
        """Orthographic (parallel) or perspective projection; the model keeps its size on screen."""
        cam = self.plotter.camera
        refit = False
        if bool(cam.GetParallelProjection()) != on:
            if on:
                cp = np.array(cam.GetPosition())
                d = float(np.linalg.norm(np.array(cam.GetFocalPoint()) - cp))
                try:
                    c = self._scale_center()
                except AttributeError:         # a stand-in view without a model
                    c = None
                if c is not None:
                    dm = float(np.dot(np.asarray(c, float) - cp, np.array(cam.GetDirectionOfProjection())))
                    if dm <= 0:
                        refit = True                # the model is behind the camera: nothing to keep the size of
                    elif d < 0.2 * dm:
                        # the focal plane sits on a surface right in front of the camera (the wheel zoom leaves it there): the
                        # window would be a fraction of a millimetre wide and the view empty. The model decides then.
                        d = dm
                cam.SetParallelScale(max(d, 1e-12) * math.tan(math.radians(cam.GetViewAngle() / 2)))
            cam.SetParallelProjection(on)
            ren = getattr(self.plotter, "renderer", None)           # a stand-in view has none
            if ren is not None:
                ren.ResetCameraClippingRange()
            if refit:
                self.fit_all()
        if self.on_projection is not None:
            self.on_projection(on)
        self.request_render()

    # ------------------------------------------------------------------------------------------
    # grid / working plane
    # ------------------------------------------------------------------------------------------
    def _grid_bounds(self) -> list[float]:
        """Model bounding box in the working CS, widened to take in the CS origin: the grid always reaches the
        origin, also when the model lies far away from it."""
        b = self.view_bbox()
        Ow, Rw = self.wcs
        if np.linalg.norm(Ow) > 0 or not np.allclose(Rw, np.eye(3)):
            C = np.array([[b[i] if (k >> j) & 1 == 0 else b[i + 3] for j, i in enumerate(range(3))]
                          for k in range(8)])
            L = (C - Ow) @ Rw
            b = list(L.min(axis=0)) + list(L.max(axis=0))
        return [min(b[i], 0.0) for i in range(3)] + [max(b[i + 3], 0.0) for i in range(3)]

    GRID_MAX_LINES = 200       # per direction; a far origin coarsens the automatic spacing

    def auto_spacing(self) -> float:
        if self.grid_spacing:
            return self.grid_spacing
        b = self.view_bbox()
        size = max(b[3] - b[0], b[4] - b[1], b[5] - b[2]) or 1e-3         # a model of micrometres gets a fine grid
        g = self._grid_bounds()
        extent = max(g[3] - g[0], g[4] - g[1], g[5] - g[2])
        raw = max(size / 20, extent / self.GRID_MAX_LINES)
        e = 10 ** math.floor(math.log10(raw))
        for m in (1, 2, 5, 10):
            if raw <= m * e:
                return m * e
        return 10 * e

    def update_grid(self) -> None:
        if self.grid_actor is not None:
            self.plotter.remove_actor(self.grid_actor, render=False)
            self.grid_actor = None
        if not self.show_grid:
            return
        s = self.auto_spacing()
        b = self._grid_bounds()
        Ow, Rw = self.wcs
        n = PLANE_NORMAL[self.grid_plane]
        axes = [i for i in range(3) if i != n]
        while max(b[i + 3] - b[i] for i in range(3)) / s > 10 * self.GRID_MAX_LINES:
            s *= 10                 # a fine fixed spacing over a far origin: draw every 10th line only
        pad = 0 if not self.doc.tess else 5 * s
        lo = [math.floor((b[i] - pad) / s + 1e-9) * s for i in range(3)]
        hi = [math.ceil((b[i + 3] + pad) / s - 1e-9) * s for i in range(3)]
        pts, lines = [], []
        a0, a1 = axes
        k = 0
        for v in np.arange(lo[a0], hi[a0] + s / 2, s):
            p0 = [0.0, 0.0, 0.0]
            p1 = [0.0, 0.0, 0.0]
            p0[a0] = p1[a0] = v
            p0[a1], p1[a1] = lo[a1], hi[a1]
            pts += [p0, p1]
            lines += [2, k, k + 1]
            k += 2
        for v in np.arange(lo[a1], hi[a1] + s / 2, s):
            p0 = [0.0, 0.0, 0.0]
            p1 = [0.0, 0.0, 0.0]
            p0[a1] = p1[a1] = v
            p0[a0], p1[a0] = lo[a0], hi[a0]
            pts += [p0, p1]
            lines += [2, k, k + 1]
            k += 2
        if not pts:
            return
        g = pv.PolyData(np.array(pts, float), lines=np.array(lines))
        self.grid_actor = self.plotter.add_mesh(g, color="#a3abb9", opacity=0.9, line_width=1, pickable=False,
                                                render=False, reset_camera=False, name="grid")
        self.grid_actor.GetProperty().SetLighting(False)     # unlit: same tone at every view angle
        if np.linalg.norm(Ow) > 0 or not np.allclose(Rw, np.eye(3)):
            self.grid_actor.SetUserMatrix(_vtk_matrix(Ow, Rw))

    # ------------------------------------------------------------------------------------------
    # drawing
    # ------------------------------------------------------------------------------------------
    _identity = (np.zeros(3), np.eye(3))

    def set_nav_mode(self, mode: str) -> None:
        """Rotate / Pan button: the left mouse rotates or pans until Escape or the same button again."""
        mode = "" if mode == self.nav_mode else mode
        if mode and self.draw is not None:
            self.cancel_draw()
        self.reset_interaction()
        self.nav_mode = mode
        if mode:
            self.plotter.interactor.setCursor(Qt.SizeAllCursor if mode == "pan" else Qt.OpenHandCursor)
            self._clear_hover()
        else:
            self.plotter.interactor.unsetCursor()
        self.navModeChanged.emit(mode)
        self.request_render()                        # the Pan button of the navigation cube

    def start_draw(self, kind: str) -> None:
        if self.nav_mode:
            self.set_nav_mode("")
        self.cancel_draw()
        # primitives are drawn in the working CS; measuring and move/mirror stay global
        local = not kind.startswith("Measure") and kind not in FREE_KINDS
        self._frame = self.wcs if local else self._identity
        self.draw = DrawState(kind, DRAW_PHASES.get(kind, 2))
        self.plotter.interactor.setCursor(Qt.CrossCursor)
        self.drawPhaseChanged.emit(self._phase_hint())

    def cancel_draw(self) -> None:
        if self.draw is not None and self.draw.preview is not None:
            self.plotter.remove_actor(self.draw.preview, render=False)
        self.draw = None
        self.axis_lock = None
        self._show_dimensions(None, None)
        self._show_snap_marker(None, "")
        self.plotter.interactor.unsetCursor()
        self.drawPhaseChanged.emit("")
        self.request_render()

    def _phase_hint(self) -> str:
        if self.draw is None:
            return ""
        k, n = self.draw.kind, len(self.draw.points)
        hints = {
            "CreateBox": ["Enter the first corner", "Enter the opposite corner of the base", "Enter the height"],
            "CreateCylinder": ["Enter the center", "Enter the radius", "Enter the height"],
            "CreateCone": ["Enter the center", "Enter the lower radius", "Enter the upper radius", "Enter the height"],
            "CreateSphere": ["Enter the center", "Enter the radius"],
            "CreateTorus": ["Enter the center", "Enter the major radius", "Enter the minor radius"],
            "CreateRegularPolyhedron": ["Enter the center", "Enter the start point", "Enter the height"],
            "CreateRectangle": ["Enter the first corner", "Enter the opposite corner"],
            "CreateCircle": ["Enter the center", "Enter the radius"],
            "CreateEllipse": ["Enter the center", "Enter the major radius", "Enter the minor radius"],
            "CreateRegularPolygon": ["Enter the center", "Enter the start point"],
            "Measure": ["Enter the first point", "Enter the second point"],
            "MeasurePosition": ["Enter the point"],
            "OpMove": ["Enter the reference point", "Enter the target point"],
            "OpDupLine": ["Enter the first point of the duplicate vector", "Enter the second point"],
            "OpMirror": ["Enter a point on the mirror plane", "Enter a point along the plane normal"],
            "OpDupMirror": ["Enter a point on the mirror plane", "Enter a point along the plane normal"],
            "CSOffset": ["Enter the origin of the new coordinate system"],
            "CSRotated": ["Enter a point on the new X axis", "Enter a point in the new XY plane"],
            "CSBoth": ["Enter the origin", "Enter a point on the new X axis", "Enter a point in the new XY plane"],
            "IntegrationLine": ["Enter the start point of the integration line (snaps to vertices and edge centers)",
                                "Enter the end point of the integration line"],
            "PlaceComponent": ["Click the centre of the component on the board surface (snaps to surfaces, "
                               "vertices and edge centers)"],
            "MeasureAngle": ["Enter a point on the first leg", "Enter the vertex of the angle",
                             "Enter a point on the second leg"],
        }.get(k)
        lock = f"  [locked to {'XYZ'[self.axis_lock]} axis, press {'XYZ'[self.axis_lock]} to release]" \
            if self.axis_lock is not None else ("  (X/Y/Z: lock axis, Tab: type coordinates)" if n else
                                                 "  (Tab: type coordinates)")
        if k == "CreatePolyline":
            seg = SEG_NAMES[self.draw.seg_mode]
            if self.draw.seg_mode == "CenterArc" and n:
                if _center_pending(self.draw):
                    return (f"[{seg}] Enter the end angle ({math.degrees(self.draw.sweep):.1f} deg; move the cursor"
                            " around the center to sweep)") + lock
                return f"[{seg}] Enter the center of the arc" + lock
            return (f"[{seg}] Enter a point (right click or Enter to finish, click the first point to close;"
                    " L/A/C/S: straight, 3 point arc, center point arc, spline)") + lock
        return (hints[n] if hints and n < len(hints) else "") + lock

    def _world_ray(self, pos):
        ren = self.plotter.renderer
        ren.SetDisplayPoint(pos[0], pos[1], 0.0)
        ren.DisplayToWorld()
        w0 = np.array(ren.GetWorldPoint()[:3]) / (ren.GetWorldPoint()[3] or 1)
        ren.SetDisplayPoint(pos[0], pos[1], 1.0)
        ren.DisplayToWorld()
        w1 = np.array(ren.GetWorldPoint()[:3]) / (ren.GetWorldPoint()[3] or 1)
        return w0, w1 - w0

    def _display_coords(self, X: np.ndarray, with_w: bool = False):
        """World points (N,3) to display pixels (N,2) and a mask of points in front of the camera (with_w: also the
        homogeneous w of each point, for perspective-correct interpolation along a segment)."""
        ren = self.plotter.renderer
        cam = ren.GetActiveCamera()
        M = cam.GetCompositeProjectionTransformMatrix(ren.GetTiledAspectRatio(), -1, 1)
        A = np.array([[M.GetElement(i, j) for j in range(4)] for i in range(4)])
        H = np.c_[X, np.ones(len(X))] @ A.T
        w = H[:, 3]
        ok = w > 1e-30
        w = np.where(ok, w, 1.0)
        nx, ny = H[:, 0] / w, H[:, 1] / w
        vp = ren.GetViewport()
        W, Hh = ren.GetRenderWindow().GetSize()
        x0, y0 = vp[0] * W, vp[1] * Hh
        sx, sy = (vp[2] - vp[0]) * W, (vp[3] - vp[1]) * Hh
        D = np.c_[x0 + (nx + 1) * sx / 2, y0 + (ny + 1) * sy / 2]
        return (D, ok, w) if with_w else (D, ok)

    def _candidates(self):
        pts, kinds = [], []
        for name, t in self.doc.tess.items():
            a = self.actors.get(name)
            if a is not None and getattr(a, "surface", None) is not None and not a.surface.GetVisibility() \
                    and (getattr(a, "edges", None) is None or not a.edges.GetVisibility()):
                continue
            c = self._snap_cache.get(id(t))
            if c is None or c[0] is not t:
                try:
                    c = (t, snap_candidates(t))
                except Exception:  # noqa: BLE001
                    c = (t, {})
                self._snap_cache[id(t)] = c
            for k, P in c[1].items():
                if k in self.snap_modes and len(P):
                    pts.append(P)
                    kinds += [k] * len(P)
        if len(self._snap_cache) > 4 * max(len(self.doc.tess), 1):
            live = {id(t) for t in self.doc.tess.values()}
            self._snap_cache = {k: v for k, v in self._snap_cache.items() if k in live}
        if not pts:
            return np.zeros((0, 3)), []
        return np.vstack(pts), kinds

    def snap_geometry(self, pos) -> tuple[np.ndarray | None, str]:
        """Nearest visible object snap point (vertex, edge center, face center, quadrant, arc center) within the
        snap tolerance in pixels; then, with none of those near, the nearest point on a visible edge (On Edge)."""
        X, kinds = self._candidates()
        if len(X):
            D, ok = self._display_coords(X)
            d = np.hypot(D[:, 0] - pos[0], D[:, 1] - pos[1])
            d[~ok] = np.inf
            score = d + np.array([SNAP_PRIORITY.get(k, 5.0) for k in kinds])
            score[d > self.snap_tolerance] = np.inf
            # points hidden behind a body don't snap (#699): the nearest visible one does
            for i in np.argsort(score, kind="stable")[:12]:
                if not np.isfinite(score[i]):
                    break
                if self._snap_visible(X[i], D[i]):
                    return X[i].copy(), kinds[i]
        if "on_edge" in self.snap_modes:
            q = self._on_edge_point(pos)
            if q is not None:
                return q, "on_edge"
        return None, ""

    def _snap_visible(self, P: np.ndarray, D: np.ndarray) -> bool:
        """The world point P (shown at the display position D) is not hidden behind an opaque surface. Transparent
        bodies (an air box, a see-through substrate) hide nothing."""
        ren = self.plotter.renderer
        pk = getattr(self, "_vis_picker", None)
        if pk is None:
            pk = self._vis_picker = vtk.vtkCellPicker()
            pk.SetTolerance(0.0)
            pk.PickFromListOn()
        pk.InitializePickList()
        n = 0
        for a in self.actors.values():
            s = a.surface
            if s is None or not s.GetVisibility() or not s.GetPickable():
                continue
            prop = s.GetProperty()
            if prop.GetOpacity() < self.SEE_THROUGH_OPACITY or prop.GetRepresentation() != vtk.VTK_SURFACE:
                continue
            pk.AddPickList(s)
            n += 1
        if not n or not pk.Pick(float(D[0]), float(D[1]), 0, ren) or pk.GetActor() is None:
            return True
        cam = ren.GetActiveCamera()
        cp = np.array(cam.GetPosition())
        dop = np.array(cam.GetDirectionOfProjection())
        hit = np.array(pk.GetPickPosition(), float)
        # a few pixels of slack: the point lies on the surface the ray hits (its own face, a neighbour at the corner)
        tol = 4.0 / max(pixels_per_world(ren, P), 1e-300)
        return float((hit - cp) @ dop) >= float((np.asarray(P, float) - cp) @ dop) - tol

    def _on_edge_point(self, pos) -> np.ndarray | None:
        """On Edge snap: the point of a visible edge nearest to the cursor on screen, within the snap tolerance. It
        lies on the edge itself: perspective-correct along the segment, and on the circle for an arc (#702)."""
        names, acts, X3, ia, ib, so, sc, eid = self._edge_segments()
        if not len(ia):
            return None
        use = np.array([a.edge_mesh is not None and a.edges is not None and bool(a.edges.GetVisibility())
                        for a in acts], bool)
        keep = use[so]
        ia, ib, so, sc = ia[keep], ib[keep], so[keep], sc[keep]
        if not len(ia):
            return None
        xy, ok, w = self._display_coords(X3, with_w=True)
        P = np.array(pos[:2], float)
        A, B = xy[ia], xy[ib]
        d = B - A
        L2 = np.maximum((d ** 2).sum(1), 1e-12)
        t = np.clip(((P - A) * d).sum(1) / L2, 0, 1)
        dist = np.linalg.norm(A + t[:, None] * d - P, axis=1)
        dist[~(ok[ia] & ok[ib])] = np.inf
        order = np.lexsort((dist, sc))                  # per line its closest segment
        first = np.r_[True, sc[order][1:] != sc[order][:-1]]
        j = order[first]
        j = j[dist[j] <= self.snap_tolerance]
        for b in j[np.argsort(dist[j], kind="stable")][:6]:
            wa, wb = w[ia[b]], w[ib[b]]
            den = (1 - t[b]) * wb + t[b] * wa
            u = float(t[b] * wa / den) if abs(den) > 1e-300 else float(t[b])
            Q = X3[ia[b]] + u * (X3[ib[b]] - X3[ia[b]])
            tess = self.doc.tess.get(names[int(so[b])])
            k = int(eid[sc[b]])
            if tess is not None and k < len(tess.edges):
                circ = _circle(np.asarray(tess.edges[k], float))
                if circ is not None:                    # onto the arc, not its chord
                    ctr, R, nrm = circ
                    v = Q - ctr
                    v = v - (v @ nrm) * nrm
                    if np.linalg.norm(v) > 0:
                        Q = ctr + R * v / np.linalg.norm(v)
            if self._snap_visible(Q, self._display_coords(Q.reshape(1, 3))[0][0]):
                return Q
        return None

    # surfaces drawn with less opacity count as see-through for zooming
    SEE_THROUGH_OPACITY = 0.99

    def _surface_point(self, pos, see_through: bool = False) -> np.ndarray | None:
        """3D movement mode: the point on the visible object surface under the cursor.

        see_through: look through transparent surfaces (an air box, a region, a transparent substrate) to
        the first opaque one under the cursor, and take a transparent one only where nothing opaque lies
        behind it. The wheel zoom uses this: it closed in on the face of the transparent air box above the
        board, so the board itself stopped growing long before its details could be seen."""
        ren = self.plotter.renderer
        pk = getattr(self, "_surf_picker", None)
        if pk is None:
            pk = self._surf_picker = vtk.vtkCellPicker()
            pk.SetTolerance(0.0005)
            pk.PickFromListOn()
        acts = [a.surface for a in self.actors.values()
                if a.surface is not None and a.surface.GetVisibility() and a.surface.GetPickable()]
        groups = [acts]
        if see_through:
            opaque = [s for s in acts if s.GetProperty().GetOpacity() >= self.SEE_THROUGH_OPACITY]
            if opaque and len(opaque) < len(acts):
                groups = [opaque, acts]
        for group in groups:
            pk.InitializePickList()
            for s in group:
                pk.AddPickList(s)
            if group and pk.Pick(pos[0], pos[1], 0, ren) and pk.GetActor() is not None:
                return np.array(pk.GetPickPosition(), float)
        return None

    def _show_dimensions(self, p, pos) -> None:
        """dx / dy / dz / length next to the cursor while drawing."""
        ren = self.plotter.renderer
        d = self.draw
        if p is None or d is None or not d.points or pos is None:
            if self._dim_actor is not None:
                self._dim_actor.SetVisibility(False)
            return
        if self._dim_actor is None:
            t = vtk.vtkTextActor()
            tp = t.GetTextProperty()
            tp.SetFontSize(13)
            tp.SetColor(0.1, 0.1, 0.1)
            tp.SetBackgroundColor(1.0, 1.0, 0.85)
            tp.SetBackgroundOpacity(0.9)
            tp.SetFrame(True)
            tp.SetFrameColor(0.5, 0.5, 0.5)
            t.PickableOff()
            ren.AddViewProp(t)
            self._dim_actor = t
        u, sc = self.length_unit
        dv = (np.asarray(p, float) - d.points[-1]) / sc
        L = float(np.linalg.norm(dv))
        self._dim_actor.SetInput(f"dX {dv[0]:.4g}  dY {dv[1]:.4g}  dZ {dv[2]:.4g}\nLength {L:.4g} {u}")
        self._dim_actor.SetPosition(pos[0] + 18, pos[1] - 40)
        self._dim_actor.SetVisibility(True)

    def _snap_plane(self, p: np.ndarray, n: int) -> np.ndarray:
        if "grid" in self.snap_modes:
            s = self.auto_spacing()
            q = np.round(p / s) * s
            q[n] = p[n]
            return q
        return p

    def _show_snap_marker(self, p: np.ndarray | None, kind: str) -> None:
        ren = self.plotter.renderer
        if self._snap_marker is None and (p is None or not kind):
            return
        if self._snap_marker is None:
            src = vtk.vtkGlyphSource2D()
            src.SetScale(13)
            src.FilledOff()
            mapper = vtk.vtkPolyDataMapper2D()
            mapper.SetInputConnection(src.GetOutputPort())
            mapper.ScalarVisibilityOff()
            act = vtk.vtkActor2D()
            act.SetMapper(mapper)
            act.GetProperty().SetLineWidth(2.5)
            act.PickableOff()
            ren.AddViewProp(act)
            self._snap_marker = (src, act)
        src, act = self._snap_marker
        if p is None or not kind:
            act.SetVisibility(False)
            return
        glyph = {"grid": "SetGlyphTypeToCross", "vertex": "SetGlyphTypeToSquare",
                 "edge_center": "SetGlyphTypeToTriangle", "face_center": "SetGlyphTypeToCircle",
                 "quadrant": "SetGlyphTypeToDiamond", "arc_center": "SetGlyphTypeToCircle",
                 "on_edge": "SetGlyphTypeToCross"}[kind]
        getattr(src, glyph)()
        src.SetRotationAngle(45 if kind == "on_edge" else 0)      # On Edge: x
        src.SetCross(kind == "arc_center")
        src.SetScale(11 if kind == "grid" else 17)
        color = (0.1, 0.35, 0.85) if kind == "grid" else (0.9, 0.1, 0.1)
        act.GetProperty().SetColor(*color)
        O, R = self._frame
        D, _ = self._display_coords((O + R @ np.asarray(p, float)).reshape(1, 3))
        act.SetPosition(float(D[0, 0]), float(D[0, 1]))
        act.SetVisibility(True)

    def _draw_point(self, pos) -> np.ndarray | None:
        """Working point under the cursor. Object snaps keep their full 3D position for the first point
        (the sheet or base lies in the plane through it); later in-plane points are projected
        into the plane through the first point. Height points move along the plane normal."""
        d = self.draw
        if d is None:
            return None
        O, R = self._frame
        o, v = self._world_ray(pos)
        o, v = R.T @ (o - O), R.T @ v            # draw in the working coordinate system
        n = PLANE_NORMAL[self.grid_plane]
        phase = len(d.points)
        geo, kind = self.snap_geometry(pos)
        if geo is not None:
            geo = R.T @ (geo - O)
        if self.axis_lock is not None and d.points:
            base = d.points[-1]
            axis = np.zeros(3)
            axis[self.axis_lock] = 1.0
            p = base.copy()
            if geo is not None:
                p[self.axis_lock] = geo[self.axis_lock]
            else:
                w = base - o
                a, b, c = axis @ axis, axis @ v, v @ v
                dd, e = axis @ w, v @ w
                den = a * c - b * b
                p = base + axis * ((b * e - c * dd) / den if abs(den) > 1e-30 else 0.0)
                if "grid" in self.snap_modes:
                    sp = self.auto_spacing()
                    p[self.axis_lock] = round(p[self.axis_lock] / sp) * sp
                kind = "grid" if "grid" in self.snap_modes else ""
            self.snap_kind = kind
            return p
        out_of_plane = self.movement_mode == "Out of Plane" and d.points
        if (phase in HEIGHT_PHASE.get(d.kind, set()) or out_of_plane) and d.points:
            base = d.points[-1]
            axis = np.zeros(3)
            axis[n] = 1.0
            p = base.copy()
            if geo is not None:
                p[n] = geo[n]
            else:
                w = base - o
                a, b, c = axis @ axis, axis @ v, v @ v
                dd, e = axis @ w, v @ w
                den = a * c - b * b
                t = (b * e - c * dd) / den if abs(den) > 1e-30 else 0.0
                p = base + axis * t
                if "grid" in self.snap_modes:
                    s = self.auto_spacing()
                    p[n] = round(p[n] / s) * s
                kind = "grid" if "grid" in self.snap_modes else ""
            self.snap_kind = kind
            return p
        if geo is None and (self.movement_mode == "3D" or d.kind == "PlaceComponent"):
            hit = self._surface_point(pos)
            if hit is not None:
                hit = R.T @ (hit - O)
                geo, kind = self._snap_plane(hit, n), ("grid" if "grid" in self.snap_modes else "")
        if geo is not None:
            p = geo
            if d.points and not d.kind.startswith("Measure") and d.kind not in FREE_KINDS:
                p[n] = d.points[0][n]
            self.snap_kind = kind
            return p
        offset = d.points[0][n] if d.points else 0.0
        if abs(v[n]) < 1e-15:
            return None
        t = (offset - o[n]) / v[n]
        p = self._snap_plane(o + t * v, n)
        p[n] = offset
        self.snap_kind = "grid" if "grid" in self.snap_modes else ""
        return p

    def _draw_click(self, pos) -> None:
        d = self.draw
        p = self._draw_point(pos)
        if p is None:
            return
        self.add_draw_point(p)

    def add_draw_point(self, p: np.ndarray) -> None:
        d = self.draw
        if d is None:
            return
        if d.kind == "CreatePolyline" and d.points and d.seg_mode == "CenterArc":
            # center point arc: first the center, then the end angle (the end point lies on the circle)
            p = np.asarray(p, float)
            if not _center_pending(d):
                if np.allclose(p, d.points[-1]):
                    return
                d.modes.append("CenterArc")
                d.points.append(p)
                d.sweep = d.sweep_ref = 0.0
            else:
                self._track_sweep(p)
                if abs(d.sweep) < 1e-9:
                    return
                d.modes.append(f"CenterArc:{math.degrees(d.sweep):.10g}")
                d.points.append(angular_arc(d.points[-2], d.points[-1], d.sweep, self._arc_plane())[-1])
                if np.allclose(d.points[-1], d.points[0]):
                    self.finish_polyline(closed=True)
                    return
            self.axis_lock = None
            if len(d.points) >= d.phases:
                self.finish_polyline()
                return
            self.drawPhaseChanged.emit(self._phase_hint())
            self._update_preview()
            return
        if d.kind == "CreatePolyline" and len(d.points) >= 2 and np.allclose(p, d.points[0]):
            d.points.append(np.asarray(p, float))
            d.modes.append(d.seg_mode)
            self.finish_polyline(closed=True)
            return
        if d.points and d.kind == "CreatePolyline":
            d.modes.append(d.seg_mode)
        d.points.append(np.asarray(p, float))
        self.axis_lock = None
        if d.kind == "CreatePolyline" and len(d.points) >= d.phases:
            self.finish_polyline()      # Draw > Line / Draw > Arc: done after one segment
            return
        if len(d.points) >= d.phases:
            pts = d.points
            kind = d.kind
            self.cancel_draw()
            self.drawFinished.emit(kind, pts)
            return
        self.drawPhaseChanged.emit(self._phase_hint())
        self._update_preview()

    def finish_polyline(self, closed: bool = False) -> None:
        d = self.draw
        if d is None:
            return
        pts = list(d.points)
        modes = list(d.modes)
        if _center_pending(d):      # an arc without its end angle: drop the center
            pts, modes = pts[:-1], modes[:-1]
        if closed and len(pts) > 1 and np.allclose(pts[-1], pts[0]):
            pts = pts[:-1]
            if modes and modes[-1] != "Line":
                # the closing segment is curved: keep the first point as explicit end point
                pts = pts + [pts[0]]
            else:
                modes = modes[:-1]
        self.last_segment_types = segment_spec(modes[:max(0, len(pts) - 1)], self._arc_plane())
        self.cancel_draw()
        if len(pts) >= 2:
            self.drawFinished.emit("CreatePolyline" + (":closed" if closed else ""), pts)

    def _update_preview(self) -> None:
        d = self.draw
        if d is None:
            return
        if d.preview is not None:
            self.plotter.remove_actor(d.preview, render=False)
            d.preview = None
        pts = list(d.points) + ([d.current] if d.current is not None else [])
        modes = None
        if d.kind == "CreatePolyline":
            nxt = d.seg_mode
            if _center_pending(d) and d.current is not None:
                self._track_sweep(d.current)
                nxt = f"CenterArc:{math.degrees(d.sweep):.10g}"
                self.drawPhaseChanged.emit(self._phase_hint())
            modes = d.modes + [nxt]
        mesh = preview_mesh(d.kind, pts, PLANE_NORMAL[self.grid_plane], modes)
        if d.kind in OP_KINDS and len(pts) >= 2:
            mesh = self._ghost_mesh(d, np.asarray(pts[0], float), np.asarray(pts[1], float), mesh)
        if mesh is not None:
            d.preview = self.plotter.add_mesh(mesh, color="#ff4fa0", opacity=0.45, line_width=2, pickable=False,
                                              render=False, reset_camera=False, show_edges=False)
            if self._frame is not self._identity:
                d.preview.SetUserMatrix(_vtk_matrix(*self._frame))
        self.request_render()

    def _arc_plane(self) -> str:
        """Plane of center point arcs: the grid plane (ArcPlane)."""
        return ARC_PLANE[PLANE_NORMAL[self.grid_plane]]

    def _track_sweep(self, p) -> None:
        """Center point arc: add the cursor's turn about the center since the last call to the swept angle,
        so the arc follows the mouse past 180 degrees and in both directions."""
        d = self.draw
        a = _plane_angle(d.points[-2], d.points[-1], p, PLANE_NORMAL[self.grid_plane])
        if a is None:
            return
        d.sweep += (a - d.sweep_ref + math.pi) % (2 * math.pi) - math.pi
        d.sweep_ref = a

    def _ghost_mesh(self, d, a: np.ndarray, b: np.ndarray, line):
        """Selected objects translated by b-a, or mirrored at the plane through a with normal b-a."""
        parts = [line] if line is not None else []
        v = b - a
        if np.linalg.norm(v) < 1e-15:
            return line
        for name in d.ghost:
            act = self.actors.get(name)
            if act is None or act.mesh is None:
                continue
            m = act.mesh.copy()
            if d.kind in ("OpMove", "OpDupLine"):
                m.points = m.points + v
            else:
                m = m.reflect(v / np.linalg.norm(v), point=a)
            parts.append(m.extract_surface() if not isinstance(m, pv.PolyData) else m)
        if not parts:
            return None
        out = parts[0]
        for q in parts[1:]:
            out = out.merge(q) if hasattr(out, "merge") else out
        return out


SEG_KEYS = {"l": "Line", "a": "Arc", "c": "CenterArc", "s": "Spline"}
SEG_NAMES = {"Line": "Straight", "Arc": "3 Point Arc", "CenterArc": "Center Point Arc", "Spline": "Spline"}
ARC_PLANE = {2: "XY", 0: "YZ", 1: "ZX"}      # plane normal index -> ArcPlane


def _center_pending(d) -> bool:
    """Center point arc: the center is placed, the end angle not yet."""
    return d is not None and bool(d.modes) and d.modes[-1] == "CenterArc"


def _plane_angle(start, center, p, n: int):
    """Angle of p about center, from the direction of start, counter-clockwise about axis n; None at the center."""
    i, j = (n + 1) % 3, (n + 2) % 3
    u = np.asarray(start, float) - np.asarray(center, float)
    v = np.asarray(p, float) - np.asarray(center, float)
    if np.hypot(v[i], v[j]) < 1e-15 or np.hypot(u[i], u[j]) < 1e-15:
        return None
    return math.atan2(u[i] * v[j] - u[j] * v[i], u[i] * v[i] + u[j] * v[j])


def segment_spec(modes: list[str], plane: str = "XY") -> str:
    """Per-point segment types (points 1..n-1) -> CreatePolyline SegmentTypes ('Line,Arc,Spline:4').

    A center point arc is "CenterArc" (center) followed by "CenterArc:<deg>" (end) -> 'AngularArc:<deg>:<plane>'."""
    out, i, n = [], 0, len(modes)
    while i < n:
        m = modes[i]
        if m == "CenterArc" and i + 1 < n and modes[i + 1].startswith("CenterArc:"):
            out.append(f"AngularArc:{modes[i + 1].split(':', 1)[1]}:{plane}")
            i += 2
        elif m == "Arc" and i + 1 < n and modes[i + 1] == "Arc":
            out.append("Arc")
            i += 2
        elif m == "Spline":
            j = i
            while j < n and modes[j] == "Spline":
                j += 1
            out.append(f"Spline:{j - i + 1}" if j - i >= 2 else "Line")
            i = j
        else:
            out.append("Line")
            i += 1
    return ",".join(out) if any(x != "Line" for x in out) else ""


def _arc3(a, b, c, n=24):
    a, b, c = (np.asarray(x, float) for x in (a, b, c))
    u, v = b - a, c - a
    w = np.cross(u, v)
    ww = w @ w
    if ww < 1e-24 * max(u @ u, 1e-30) ** 2:
        return np.array([a, c])
    ctr = a + (np.cross(w, u) * (v @ v) + np.cross(v, w) * (u @ u)) / (2 * ww)
    r = np.linalg.norm(a - ctr)
    e1 = (a - ctr) / r
    e2 = np.cross(w / np.sqrt(ww), e1)
    ang = lambda p: np.arctan2((p - ctr) @ e2, (p - ctr) @ e1) % (2 * np.pi)
    tb, tc = ang(b), ang(c)
    if tb > tc:  # going the other way round
        tc = tc - 2 * np.pi
    t = np.linspace(0, tc, n)
    return ctr + r * (np.cos(t)[:, None] * e1 + np.sin(t)[:, None] * e2)


def _spline(P, n=12):
    P = np.asarray(P, float)
    Q = np.vstack([2 * P[0] - P[1], P, 2 * P[-1] - P[-2]])
    out = [P[0]]
    for i in range(1, len(Q) - 2):
        p0, p1, p2, p3 = Q[i - 1], Q[i], Q[i + 1], Q[i + 2]
        for t in np.linspace(0, 1, n)[1:]:
            out.append(0.5 * (2 * p1 + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t ** 2
                              + (-p0 + 3 * p1 - 3 * p2 + p3) * t ** 3))
    return np.array(out)


def densify(P: list, modes: list[str], plane: str = "XY") -> np.ndarray:
    """Polyline points with arcs and splines expanded for display."""
    P = [np.asarray(p, float) for p in P]
    spec = segment_spec(modes[:len(P) - 1], plane)
    out, i = [P[0]], 0
    for tok in (spec.split(",") if spec else []):
        if tok.startswith("AngularArc"):
            ang = math.radians(float(tok.split(":")[1]))
            out += list(angular_arc(P[i], P[i + 1], ang, plane, max(2, int(abs(ang) / 0.1) + 2))[1:])
            i += 2
        elif tok == "Arc":
            out += list(_arc3(P[i], P[i + 1], P[i + 2])[1:])
            i += 2
        elif tok.startswith("Spline"):
            k = int(tok.split(":")[1])
            out += list(_spline(P[i:i + k])[1:])
            i += k - 1
        else:
            out.append(P[i + 1])
            i += 1
    out += P[i + 1:]
    return np.array(out)


def preview_mesh(kind: str, pts: list, n: int, modes: list | None = None):
    pts = [p for p in pts if p is not None]
    if not pts:
        return None
    P = [np.asarray(p, float) for p in pts]
    axis = np.zeros(3)
    axis[n] = 1
    try:
        if len(P) == 1:
            return pv.PolyData(P[0].reshape(1, 3))
        if kind in ("CreateBox", "CreateRectangle"):
            a, b = P[0], P[1]
            lo, hi = np.minimum(a, b), np.maximum(a, b)
            if kind == "CreateBox" and len(P) >= 3:
                h = P[2][n] - P[1][n]
                lo[n], hi[n] = min(a[n], a[n] + h), max(a[n], a[n] + h)
            if np.any(hi - lo <= 0) and kind == "CreateBox":
                hi = hi + (hi == lo) * 1e-9
            return pv.Box(bounds=(lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]))
        if kind in ("CreateCylinder", "CreateCircle", "CreateCone", "CreateRegularPolyhedron", "CreateRegularPolygon",
                    "CreateSphere", "CreateEllipse", "CreateTorus"):
            c = P[0]
            r = float(np.linalg.norm(P[1] - c)) or 1e-9
            if kind == "CreateSphere":
                return pv.Sphere(radius=r, center=c)
            if kind in ("CreateCylinder", "CreateRegularPolyhedron") and len(P) >= 3:
                h = P[2][n] - c[n]
                res = 6 if kind == "CreateRegularPolyhedron" else 48
                return pv.Cylinder(center=c + axis * h / 2, direction=axis, radius=r, height=abs(h) or 1e-9,
                                   resolution=res)
            if kind == "CreateCone" and len(P) >= 3:
                r2 = float(np.linalg.norm(P[2] - c))
                if len(P) >= 4:
                    h = P[3][n] - c[n]
                    return pv.Cylinder(center=c + axis * h / 2, direction=axis, radius=max(r, r2),
                                       height=abs(h) or 1e-9, resolution=48)
                return pv.Disc(center=c, inner=min(r, r2), outer=max(r, r2), normal=axis, c_res=48)
            res = 6 if kind == "CreateRegularPolygon" else 64
            return pv.Disc(center=c, inner=0, outer=r, normal=axis, c_res=res)
        if kind == "CreatePolyline" and modes:
            return pv.lines_from_points(densify(P, modes, ARC_PLANE[n]))
        if kind == "CSRotated":
            P = [np.zeros(3)] + list(P)
        if kind in ("CreatePolyline", "Measure", "MeasureAngle", "CSRotated", "CSBoth", "IntegrationLine") \
                or kind in OP_KINDS:
            line = pv.lines_from_points(np.array(P))
            return line
    except Exception:  # noqa: BLE001
        return None
    return None
