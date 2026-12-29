"""The 3D view as shapes, for SVG, PDF and EPS (gui/view_export.py).

VTK's own vector exporter (GL2PS) writes only a screen-sized picture with this OpenGL back end, so the shapes are made here:
every flat face becomes one polygon on the page, sorted from back to front (faces that pass through each other are
cut along the line where they meet), and every edge is cut into the parts that opaque faces leave visible. On the
page the depth of a flat face is a linear function of x and y, in perspective views too, which makes all of these
tests exact. Lengths are pixels of the picture with the origin at the lower left.
"""
from __future__ import annotations
from collections import defaultdict
from dataclasses import dataclass, field
import heapq

import numpy as np
import vtk
from vtkmodules.util.numpy_support import vtk_to_numpy

MAX_FACES = 4000            # more facets make files that editors and PDF viewers struggle with
MAX_SEGMENTS = 40000
TIE = 2e-6                  # depth difference (view depth is 2) below which two faces lie in one plane
LINE_TIE = 5e-6
MIN_AREA = 0.01             # square pixels
MIN_WIDTH = 0.02            # pixels; a narrower overlap is only a common edge
FONTS = ["Arial", "Helvetica", "Liberation Sans", "DejaVu Sans"]


def font_family() -> str:
    """The first of FONTS that is installed (DejaVu Sans comes with matplotlib)."""
    from matplotlib import font_manager
    for name in FONTS[:-1]:
        try:
            font_manager.findfont(name, fallback_to_default=False)
            return name
        except ValueError:
            continue
    return FONTS[-1]


class NotPossible(Exception):
    """The view cannot be drawn with shapes; the text says why (it follows "because")."""


@dataclass
class Face:
    shape: object               # shapely (multi)polygon on the page
    plane: np.ndarray           # depth = plane @ (x, y, 1)
    color: tuple
    opacity: float
    rank: tuple                 # of two faces in one plane the higher one is seen


@dataclass
class Line:
    points: np.ndarray          # (n, 2)
    color: tuple
    width: float                # pixels
    opacity: float = 1.0


@dataclass
class Edges:
    points: np.ndarray          # (n, 2, 3): the ends of the segments on the page, with their depth
    color: tuple
    width: float
    opacity: float = 1.0
    below: bool = False         # hidden by a face in the same plane (the grid), instead of drawn on it


@dataclass
class Fill:
    shape: object
    color: tuple
    opacity: float = 1.0
    seam: bool = False          # a hairline in its own colour closes the seam to the next facet


@dataclass
class Label:
    x: float
    y: float                    # of the anchor (align)
    text: str
    size: float                 # pixels
    color: tuple
    bold: bool = False
    italic: bool = False
    align: str = "c"            # what lies at (x, y): "c" the centre, "l" the middle of the left end


@dataclass
class Picture:
    x: float
    y: float
    pixels: np.ndarray          # RGB or RGBA
    size: tuple | None = None   # width and height on the page, or one pixel each


@dataclass
class Scene:
    background: tuple | None    # (bottom, top) colours
    items: list = field(default_factory=list)       # from back to front
    faceted: bool = False


def captions(axes) -> tuple:
    return axes.GetXAxisCaptionActor2D(), axes.GetYAxisCaptionActor2D(), axes.GetZAxisCaptionActor2D()


# ---- from the scene to the page ----------------------------------------------------------------------

def _matrix(m) -> np.ndarray:
    return np.array([[m.GetElement(i, j) for j in range(4)] for i in range(4)])


class Page:
    """World points of a renderer to pixels and depth (-1 near, 1 far)."""

    def __init__(self, ren):
        cam = ren.GetActiveCamera()
        self.m = _matrix(cam.GetCompositeProjectionTransformMatrix(ren.GetTiledAspectRatio(), -1, 1))
        self.origin = np.array(ren.GetOrigin(), float)
        self.size = np.array(ren.GetSize(), float)
        self.forward = np.array(cam.GetDirectionOfProjection())

    def __call__(self, pts) -> np.ndarray:
        q = np.c_[np.asarray(pts, float), np.ones(len(pts))] @ self.m.T
        if len(q) and q[:, 3].min() <= 1e-9:
            raise NotPossible("the camera is inside the model")
        q = q[:, :3] / q[:, 3:]
        q[:, :2] = self.origin + (q[:, :2] + 1) / 2 * self.size
        return q


def _lights(ren) -> list:
    """(direction to the light, colour x intensity) of the lights that are on."""
    out, cam, coll = [], ren.GetActiveCamera(), ren.GetLights()
    for i in range(coll.GetNumberOfItems()):
        li = coll.GetItemAsObject(i)
        if not li.GetSwitch():
            continue
        if li.GetLightType() == 1:                              # a headlight sits at the camera
            d = -np.array(cam.GetDirectionOfProjection())
        else:
            d = np.subtract(li.GetTransformedPosition(), li.GetTransformedFocalPoint())
        out.append((d / (np.linalg.norm(d) or 1.0), np.array(li.GetDiffuseColor()) * li.GetIntensity()))
    return out


def _shade(prop, normals, lights, forward) -> np.ndarray:
    """Colours as VTK lights them: the side facing the camera, without gloss (the view uses none)."""
    base = np.array(prop.GetDiffuseColor())
    if not prop.GetLighting():
        return np.tile(np.array(prop.GetColor()), (len(normals), 1))
    n = np.where((normals @ forward > 0)[:, None], -normals, normals)
    light = sum((np.clip(n @ d, 0, None)[:, None] * c for d, c in lights), np.zeros((len(n), 3)))
    return np.clip(prop.GetAmbient() * np.array(prop.GetAmbientColor()) + prop.GetDiffuse() * light * base, 0, 1)


def _polydata(actor):
    m = actor.GetMapper()
    data = m.GetInputDataObject(0, 0) if m is not None else None
    if data is None or data.GetNumberOfPoints() == 0:
        return None
    if not isinstance(data, vtk.vtkPolyData):
        f = vtk.vtkDataSetSurfaceFilter()
        f.SetInputData(data)
        f.Update()
        data = f.GetOutput()
    return data


def _triangles(data) -> np.ndarray:
    f = vtk.vtkTriangleFilter()
    f.SetInputData(data)
    f.PassLinesOff()
    f.PassVertsOff()
    f.Update()
    d = f.GetOutput()
    if d.GetPolys().GetNumberOfCells() == 0:
        return np.zeros((0, 3), int)
    return vtk_to_numpy(d.GetPolys().GetConnectivityArray()).reshape(-1, 3).astype(int)


def _segments(cells) -> np.ndarray:
    """Point pairs of the poly lines."""
    if cells.GetNumberOfCells() == 0:
        return np.zeros((0, 2), int)
    con = vtk_to_numpy(cells.GetConnectivityArray()).astype(int)
    off = vtk_to_numpy(cells.GetOffsetsArray()).astype(int)
    keep = np.ones(len(con) - 1, bool)
    keep[off[1:-1] - 1] = False                 # from the end of a line to the start of the next one
    return np.c_[con[:-1], con[1:]][keep]


def _flat_groups(P, tris):
    """Triangles of one plane together: (indices, unit normal) of each group."""
    a, b, c = (P[tris[:, i]] for i in range(3))
    n = np.cross(b - a, c - a)
    area = np.linalg.norm(n, axis=1)
    size = float(np.ptp(P, axis=0).max()) or 1.0
    ok = area > 1e-14 * size * size
    idx = np.flatnonzero(ok)
    n = n[ok] / area[ok][:, None]
    key = np.round(n, 5) + 0.0
    first = np.argmax(np.abs(key) > 1e-4, axis=1)
    sign = np.sign(key[np.arange(len(key)), first])
    n = n * sign[:, None]
    d = np.einsum("ij,ij->i", n, a[ok] - P.mean(axis=0)) / size
    groups = defaultdict(list)
    for i, k in zip(range(len(idx)), map(tuple, np.c_[np.round(n, 5) + 0.0, np.round(d, 5) + 0.0])):
        groups[k].append(i)
    return [(idx[g], n[g[0]]) for g in groups.values()]


def _actor_shapes(actor, order: int, page: Page, lights):
    """(faces, edges, faceted) of one actor."""
    import shapely
    prop, mapper = actor.GetProperty(), actor.GetMapper()
    data = _polydata(actor)
    if data is None or prop.GetOpacity() <= 0:
        return [], [], False
    if mapper.GetScalarVisibility() and (data.GetPointData().GetScalars() or data.GetCellData().GetScalars()):
        raise NotPossible("it shows fields or other values as colours")
    if actor.GetTexture() is not None or prop.GetEdgeVisibility():
        raise NotPossible("it shows a mesh or a texture")
    P = vtk_to_numpy(data.GetPoints().GetData()).astype(float)
    P = (np.c_[P, np.ones(len(P))] @ _matrix(actor.GetMatrix()).T)[:, :3]
    Q = page(P)
    style, opacity, lines = prop.GetRepresentation(), prop.GetOpacity(), []
    if style == 0 or data.GetVerts().GetNumberOfCells():
        raise NotPossible("it shows points")
    line_color = tuple(prop.GetColor())
    seg = _segments(data.GetLines())
    faces, faceted = [], False
    tris = _triangles(data)
    if len(tris) and style == 1:                                # wireframe: the edges of all cells
        e = np.sort(np.r_[tris[:, :2], tris[:, 1:], tris[:, ::2]], axis=1)
        seg = np.r_[seg, np.unique(e, axis=0)]
    elif len(tris):
        groups = _flat_groups(P, tris)
        if len(groups) > MAX_FACES:
            raise NotPossible(f"it has more than {MAX_FACES} facets")
        N = data.GetPointData().GetNormals()
        N = vtk_to_numpy(N).astype(float) if N is not None and prop.GetInterpolation() != 0 else None
        offset = 0.0
        if mapper.GetResolveCoincidentTopology():
            f, u = [vtk.reference(0.0), vtk.reference(0.0)]
            mapper.GetRelativeCoincidentTopologyPolygonOffsetParameters(f, u)
            offset = float(u)
        normals = []
        for g, n in groups:
            if N is not None:
                m = N[tris[g[0]]].mean(axis=0) if len(g) <= 2 else n
                if len(g) <= 2 and np.linalg.norm(m) > 0:
                    m = m / np.linalg.norm(m)
                    faceted |= bool(abs(m @ n) < 0.99995)
                    n = m if abs(m @ n) > 0.5 else n
            normals.append(n)
        colors = _shade(prop, np.array(normals).reshape(-1, 3), lights, page.forward)
        for (g, _), color in zip(groups, colors):
            T = Q[tris[g]]
            two = (T[:, 1, 0] - T[:, 0, 0]) * (T[:, 2, 1] - T[:, 0, 1]) - \
                (T[:, 1, 1] - T[:, 0, 1]) * (T[:, 2, 0] - T[:, 0, 0])
            if np.abs(two).sum() / 2 < MIN_AREA:
                continue                                        # seen from the side
            shape = shapely.unary_union(shapely.polygons(T[np.abs(two) > 1e-9][:, :, :2]))
            pts = T.reshape(-1, 3)
            mid = pts.mean(axis=0)
            k, *_ = np.linalg.lstsq(pts[:, :2] - mid[:2], pts[:, 2] - mid[2], rcond=None)
            faces.append(Face(shape, np.array([k[0], k[1], mid[2] - k @ mid[:2]]), tuple(color), opacity,
                              (-offset, order)))
    if len(seg):
        lines.append(Edges(Q[seg], line_color, prop.GetLineWidth(), opacity))
    return faces, lines, faceted


# ---- hidden surfaces ---------------------------------------------------------------------------------

def _half_page(k, side: float):
    """The part of the page (a square much larger than the picture) where k @ (x, y, 1) has the sign of side."""
    import shapely
    big = 1e6
    n = k[:2] / np.linalg.norm(k[:2])
    p = -k[2] / np.linalg.norm(k[:2]) * n
    t = np.array([-n[1], n[0]])
    return shapely.Polygon([p - big * t, p + big * t, p + big * t + side * big * n, p - big * t + side * big * n])


def _relation(a: Face, b: Face, common):
    """1: a lies behind b, -1: in front of it, 0: they do not overlap, None: they pass through each other."""
    import shapely
    if common.area < MIN_AREA or common.buffer(-MIN_WIDTH).is_empty:
        return 0
    xy = shapely.get_coordinates(common)
    dz = np.c_[xy, np.ones(len(xy))] @ (a.plane - b.plane)
    lo, hi = dz.min(), dz.max()
    if hi <= TIE and lo >= -TIE:
        return -1 if a.rank > b.rank else 1
    if hi > TIE and lo < -TIE:
        cut = [common.intersection(_half_page(a.plane - b.plane, s)) for s in (1, -1)]
        if all(c.area >= MIN_AREA and not c.buffer(-MIN_WIDTH).is_empty for c in cut):
            return None
        return 1 if cut[0].area > cut[1].area else -1
    return 1 if hi > -lo else -1


def sort_faces(faces: list) -> list:
    """The faces from back to front, cut where they pass through each other."""
    import shapely
    faces = list(faces)
    behind = {}                                 # (i, j): i has to be drawn before j
    gone, todo = set(), list(range(len(faces)))
    first = True
    while todo:
        if len(faces) - len(gone) > MAX_FACES:
            raise NotPossible(f"it has more than {MAX_FACES} facets")
        shapes = [f.shape for f in faces]
        tree = shapely.STRtree(shapes)
        q, r = tree.query([shapes[i] for i in todo], predicate="intersects")
        q = np.asarray(todo)[q]
        pairs = {(min(i, j), max(i, j)) for i, j in zip(q.tolist(), r.tolist())
                 if i != j and j not in gone and i not in gone}
        todo = []
        pairs = sorted(pairs)
        if first and len(pairs) > 60 * MAX_FACES:
            raise NotPossible("too many faces lie behind each other")
        first = False
        common = shapely.intersection([shapes[i] for i, _ in pairs], [shapes[j] for _, j in pairs]) if pairs else []
        for (i, j), c in zip(pairs, common):
            if i in gone or j in gone:
                continue
            rel = _relation(faces[i], faces[j], c)
            if rel is None:
                k = faces[i].plane - faces[j].plane
                parts = [shapes[i].intersection(_half_page(k, s)) for s in (1, -1)]
                gone.add(i)
                for part in parts:
                    if part.area >= MIN_AREA:
                        f = faces[i]
                        faces.append(Face(_areas(part), f.plane, f.color, f.opacity, f.rank))
                        todo.append(len(faces) - 1)
            elif rel:
                behind[(i, j) if rel > 0 else (j, i)] = True
    after, waits = defaultdict(list), dict.fromkeys((i for i in range(len(faces)) if i not in gone), 0)
    for i, j in behind:
        if i not in gone and j not in gone:
            after[i].append(j)
            waits[j] += 1
    ready = [i for i, n in waits.items() if n == 0]
    heapq.heapify(ready)
    out = []
    while ready:
        i = heapq.heappop(ready)
        out.append(faces[i])
        for j in after[i]:
            waits[j] -= 1
            if waits[j] == 0:
                heapq.heappush(ready, j)
    if len(out) < len(waits):
        raise NotPossible("some faces overlap each other in a circle, so that none is the front one")
    return out


def _areas(shape):
    """Only the polygons of a shape (a cut can leave points and lines)."""
    import shapely
    if shape.geom_type in ("Polygon", "MultiPolygon"):
        return shape
    return shapely.unary_union([g for g in getattr(shape, "geoms", []) if g.area > 0])


def visible_lines(faces: list, lines: list) -> dict:
    """The visible parts of the lines by the number of the face they are drawn before (len(faces): on top)."""
    import shapely
    out, cut_off = defaultdict(list), defaultdict(list)
    if sum(len(e.points) for e in lines) > MAX_SEGMENTS:
        raise NotPossible("it has too many edges")
    shapes = [f.shape for f in faces]
    rims = [s.boundary for s in shapes]
    for s in shapes:
        shapely.prepare(s)
    tree = shapely.STRtree(shapes)
    for edges in lines:
        segs, color, width, opacity = edges.points, edges.color, edges.width, edges.opacity
        tie = -LINE_TIE if edges.below else LINE_TIE
        near = defaultdict(list)
        if faces:
            q, r = tree.query(shapely.linestrings(segs[:, :, :2]), predicate="intersects")
            for i, j in zip(q.tolist(), r.tolist()):
                near[i].append(j)
        run, run_at, cut = [], None, False      # consecutive pieces at the same place become one line

        def close():
            if run:
                line = Line(np.array(run), color, width, opacity)
                (cut_off if cut else out)[run_at].append(line)
        was_hidden = False
        for i, (a, b) in enumerate(segs):
            if np.hypot(*(b - a)[:2]) < 1e-6:
                continue
            seg = shapely.LineString([a[:2], b[:2]])
            ts = {0.0, 1.0}
            for j in near[i]:
                ts.update(_cuts(seg, rims[j], a, b))
                k = faces[j].plane
                da, db = a[2] - k @ (a[0], a[1], 1), b[2] - k @ (b[0], b[1], 1)
                if (da > LINE_TIE and db < -LINE_TIE) or (da < -LINE_TIE and db > LINE_TIE):
                    ts.add(da / (da - db))
            ts = sorted(ts)
            for t0, t1 in zip(ts, ts[1:]):
                if t1 - t0 < 1e-9:
                    continue
                m = a + (t0 + t1) / 2 * (b - a)
                at, hidden = len(faces), False
                for j in near[i]:
                    if m[2] - faces[j].plane @ (m[0], m[1], 1) > tie and \
                            shapely.intersects_xy(shapes[j], m[0], m[1]):
                        if faces[j].opacity >= 1:
                            hidden = True
                            break
                        at = min(at, j)
                p, q = (a + t0 * (b - a))[:2], (a + t1 * (b - a))[:2]
                if not hidden and run and run_at == at and np.hypot(*(run[-1] - p)) < 1e-6:
                    run.append(q)
                    continue
                cut |= hidden and bool(run) and np.hypot(*(run[-1] - p)) < 1e-6
                close()
                cut = was_hidden and t0 > 0
                run, run_at = ([], None) if hidden else ([p, q], at)
                was_hidden = hidden
            was_hidden = False
        close()
    # a line that disappears behind an edge ends in the middle of that edge: it is drawn first
    return {k: cut_off[k] + out[k] for k in {*cut_off, *out}}


def _cuts(seg, rim, a, b) -> list:
    """Where along the segment (0 to 1) it meets the rim of a face."""
    import shapely
    c = shapely.get_coordinates(seg.intersection(rim))
    if not len(c):
        return []
    d = (b - a)[:2]
    t = (c - a[:2]) @ d / (d @ d)
    return [float(x) for x in t if 1e-9 < x < 1 - 1e-9]


# ---- the helpers of the view -------------------------------------------------------------------------

def _triad(axes, ren) -> list:
    """Shafts, tips and letters of an axis triad."""
    import shapely
    page, items = Page(ren), []
    coll = vtk.vtkPropCollection()
    axes.GetActors(coll)
    for i in range(coll.GetNumberOfItems()):
        a = coll.GetItemAsObject(i)
        a.GetMapper().Update()
        data = _polydata(a)
        if data is None or not a.GetVisibility():
            continue
        P = vtk_to_numpy(data.GetPoints().GetData()).astype(float)
        Q = page((np.c_[P, np.ones(len(P))] @ _matrix(a.GetMatrix()).T)[:, :3])
        prop, depth = a.GetProperty(), Q[:, 2].mean()
        color = np.array(prop.GetColor())
        if prop.GetLighting():
            color = prop.GetAmbient() * np.array(prop.GetAmbientColor()) + prop.GetDiffuse() * color
        color = tuple(np.clip(color, 0, 1))
        if data.GetPolys().GetNumberOfCells():
            hull = shapely.MultiPoint(Q[:, :2]).convex_hull
            if hull.geom_type == "Polygon":
                items.append((depth, Fill(hull, color)))
        else:
            for s in _segments(data.GetLines()):
                if np.hypot(*(Q[s[1]] - Q[s[0]])[:2]) > 1e-3:
                    items.append((depth, Line(Q[s][:, :2], color, prop.GetLineWidth())))
    out = [i for _, i in sorted(items, key=lambda x: -x[0])]
    if axes.GetAxisLabels():
        for c in captions(axes):
            t = _label(c.GetTextActor(), ren, c.GetCaption())
            if t is not None:
                out.append(t)
    return out


def _label(actor, ren, text=None):
    """A text actor as it was drawn last."""
    text = actor.GetInput() if text is None else text
    if not (text or "").strip():
        return None
    tp = actor.GetTextProperty()
    dpi = ren.GetRenderWindow().GetDPI()
    scaled = actor.GetScaledTextProperty() if actor.GetTextScaleMode() != 0 else tp
    x, y = actor.GetPositionCoordinate().GetComputedDoubleDisplayValue(ren)
    bb = [0.0] * 4
    actor.GetBoundingBox(ren, bb)
    return Label(x + (bb[0] + bb[1]) / 2, y + (bb[2] + bb[3]) / 2, text, scaled.GetFontSize() * dpi / 72,
                 tuple(tp.GetColor()), bool(tp.GetBold()), bool(tp.GetItalic()))


def _scale_bar(bar, ren) -> list:
    import shapely
    P = vtk_to_numpy(bar.poly.GetPoints().GetData()).astype(float)[:, :2]
    rgb = vtk_to_numpy(bar.poly.GetCellData().GetScalars()) / 255.0
    n = bar.poly.GetNumberOfLines()
    con = vtk_to_numpy(bar.poly.GetPolys().GetConnectivityArray()).reshape(-1, 4)
    items = [Fill(shapely.Polygon(P[c]), tuple(rgb[n + i])) for i, c in enumerate(con)]
    line = P[vtk_to_numpy(bar.poly.GetLines().GetConnectivityArray())]
    items.append(Line(line, tuple(rgb[0]), bar.bar.GetProperty().GetLineWidth()))
    return items + [t for t in (_label(a, ren) for a in bar.labels) if t is not None]


def _color_bar(bar, ren) -> list:
    """A colour bar as shapes and text, in the place and with the numbers VTK draws."""
    import shapely
    W, H = ren.GetSize()
    ox, oy = ren.GetOrigin()
    dpi = ren.GetRenderWindow().GetDPI()
    lut = bar.GetLookupTable()
    if lut is None or bar.GetOrientation() != 1:
        raise NotPossible("it shows a horizontal colour bar")
    x0, y0 = bar.GetPosition()[0] * W + ox, bar.GetPosition()[1] * H + oy
    w, h = bar.GetWidth() * W, bar.GetHeight() * H
    items = []
    box = shapely.box(x0, y0, x0 + w, y0 + h)
    if bar.GetDrawBackground():
        q = bar.GetBackgroundProperty()
        items.append(Fill(box, tuple(q.GetColor()), q.GetOpacity()))
    if bar.GetDrawFrame():
        q = bar.GetFrameProperty()
        items.append(Line(np.array(box.exterior.coords), tuple(q.GetColor()), q.GetLineWidth(), q.GetOpacity()))
    rect = [0, 0, 0, 0]
    bar.GetScalarBarRect(rect, ren)
    bx, by, bw, bh = rect[0] + ox, rect[1] + oy, rect[2], rect[3]
    lo, hi = lut.GetRange()
    log = bool(lut.UsingLogScale()) and lo > 0
    at = (lambda t: lo * (hi / lo) ** t) if log else (lambda t: lo + (hi - lo) * t)
    n = max(2, min(256, lut.GetNumberOfAvailableColors()))
    rgb = np.zeros((n, 1, 3))
    for i in range(n):
        c = [0.0, 0.0, 0.0]
        lut.GetColor(at((i + 0.5) / n), c)
        rgb[n - 1 - i, 0] = c
    items.append(Picture(bx, by, np.round(rgb * 255).astype(np.uint8), (bw, bh)))
    tp, k = bar.GetLabelTextProperty(), bar.GetNumberOfLabels()
    size = tp.GetFontSize() * dpi / 72
    pad = bar.GetTextPad() * dpi / 72
    fmt = bar.GetLabelFormat()
    for i in range(k):
        t = i / (k - 1) if k > 1 else 0.5
        v = at(t)
        text = fmt.format(v) if "{" in fmt else fmt % v
        items.append(Label(bx + bw + max(pad, 0.4 * size), by + t * bh, text.strip(), size, tuple(tp.GetColor()),
                           bool(tp.GetBold()), bool(tp.GetItalic()), "l"))
    tp = bar.GetTitleTextProperty()
    size = tp.GetFontSize() * dpi / 72
    for i, line in enumerate(reversed((bar.GetTitle() or "").split("\n"))):      # the last line lies on the bar
        if line.strip():
            items.append(Label(x0 + w / 2, by + bh + (i + 0.5) * size, line.strip(), size, tuple(tp.GetColor()),
                               bool(tp.GetBold()), bool(tp.GetItalic())))
    return items


def _text_width(text: str, size: float) -> float:
    from matplotlib.font_manager import FontProperties
    from matplotlib.textpath import TextPath
    return TextPath((0, 0), text, size=size, prop=FontProperties(family=font_family())).get_extents().width \
        if text.strip() else 0.0


def _ticks(lo: float, hi: float, log: bool, most: int = 6) -> list:
    """Round values from lo to hi as (position from 0 to 1, text)."""
    from matplotlib.ticker import LogLocator, MaxNLocator, ScalarFormatter
    if not hi > lo:
        return [(0.5, f"{lo:.3g}")]
    slack = 1e-9 * (hi - lo)
    if log:
        v = [x for x in LogLocator(numticks=most).tick_values(lo, hi) if lo * (1 - 1e-9) <= x <= hi * (1 + 1e-9)]
        if len(v) >= 3:
            return [(float(np.log(x / lo) / np.log(hi / lo)), f"{x:g}") for x in v]
    v = np.array([x for x in MaxNLocator(most, steps=[1, 2, 2.5, 5, 10]).tick_values(lo, hi)
                  if lo - slack <= x <= hi + slack])
    v[np.abs(v) < slack] = 0.0
    big = np.abs(v).max()
    if big >= 1e5 or big < 1e-3:
        text = [f"{x:.3g}" for x in v]
    else:                                       # the same number of decimals at every tick
        f = ScalarFormatter(useOffset=False, useMathText=False)
        f.set_scientific(False)
        f.create_dummy_axis()
        f.axis.set_view_interval(lo, hi)
        f.axis.set_data_interval(lo, hi)
        f.set_locs(v)
        text = [f(x) for x in v]
    at = np.log(v / lo) / np.log(hi / lo) if log else (v - lo) / (hi - lo)
    return [(float(t), x) for t, x in zip(at, text)]


def _paper_bars(view, size: float) -> list:
    """The colour bars for a figure with lettering of a fixed size: slim, without a frame, with round numbers.
    They stand at the right edge, in a narrow figure the second one at the left; a bar the user has dragged stays where it was put."""
    import shapely
    ren = view.plotter.renderer
    W, H = ren.GetSize()
    have = dict(view.plotter.scalar_bars.items())
    names = [(name, t) for name in view.overlay_actors for t in view.overlay_bars.get(name, [])]
    bars = [(name, have[t]) for name, t in names if t in have and have[t].GetVisibility()]
    titles = [[x.strip() for x in (b.GetTitle() or "").split("\n") if x.strip()] for _, b in bars]
    quantities = [t[-1] if t else "" for t in titles]
    items, right, left = [], W - 0.6 * size, 0.6 * size
    for (name, bar), title, quantity in zip(bars, titles, quantities):
        lut = bar.GetLookupTable()
        if lut is None:
            continue
        lo, hi = lut.GetRange()
        log = bool(lut.UsingLogScale()) and lo > 0
        title = title if quantities.count(quantity) > 1 else title[-1:]     # the plot's name only to tell them apart
        ticks = _ticks(lo, hi, log)
        bw, gap = 0.9 * size, 0.45 * size
        numbers = bw + gap + max(_text_width(t, size) for _, t in ticks)
        width = max([numbers] + [_text_width(t, size) for t in title])
        height = min(0.5 * H, 16 * size)
        moved = view.bar_positions.get(name)
        at_left = not moved and right < W - size and right - width < 0.7 * W    # no room beside the first: other side
        x = moved[0] * W if moved else left if at_left else right - width
        x = min(max(x, 0.3 * size), W - 0.3 * size - width)
        room = (1.25 * len(title) + 0.6) * size             # for the title above the bar
        y = moved[1] * H if moved else (H - height - room) / 2
        y = min(max(y, (7 if at_left else 0.8) * size), H - 0.3 * size - height - room)
        if at_left:
            left = x + width + 1.2 * size
        elif not moved:
            right = x - 1.2 * size
        x0 = x + (width - numbers) / 2                      # title and bar have the same middle
        q = bar.GetLabelTextProperty()
        ink = tuple(q.GetColor())
        if view.legend_box:                                 # keeps the numbers readable over the model
            pad = 0.35 * size
            items.append(Fill(shapely.box(x - pad, y - 0.6 * size - pad / 2, x + width + pad, y + height + room),
                              tuple(bar.GetBackgroundProperty().GetColor()), 0.85))
        n = 256
        rgb = np.zeros((n, 1, 3))
        for i in range(n):
            c, t = [0.0, 0.0, 0.0], (i + 0.5) / n
            lut.GetColor(lo * (hi / lo) ** t if log else lo + (hi - lo) * t, c)
            rgb[n - 1 - i, 0] = c
        items.append(Picture(x0, y, np.round(rgb * 255).astype(np.uint8), (bw, height)))
        thin = 0.055 * size
        items.append(Line(np.array(shapely.box(x0, y, x0 + bw, y + height).exterior.coords), ink, thin))
        for t, text in ticks:
            at = y + t * height
            items.append(Line(np.array([[x0 + bw, at], [x0 + bw + 0.2 * size, at]]), ink, thin))
            items.append(Label(x0 + bw + gap, at, text, size, ink, align="l"))
        for i, line in enumerate(reversed(title)):
            items.append(Label(x + width / 2, y + height + (1.1 + 1.25 * i) * size, line, size, ink))
    return items


def _cube(cube) -> list:
    if not cube.settings["show"]:
        return []
    w, h, _ = cube._image.GetDimensions()
    px = vtk_to_numpy(cube._image.GetPointData().GetScalars()).reshape(h, w, 4)[::-1].copy()
    x, y, _ = cube._points.GetPoint(0)
    return [Picture(x, y, px)]


def _props(ren) -> list:
    props = ren.GetViewProps()
    return [props.GetItemAsObject(i) for i in range(props.GetNumberOfItems())]


def helper_props(view) -> dict:
    """The props that helpers() draws, with the renderer of each: axes, scale bar and colour bars."""
    ren = view.plotter.renderer
    out = {p: ren for p in (view.scale_bar.bar, *view.scale_bar.labels)}
    out |= {bar: ren for bar in dict(view.plotter.scalar_bars.items()).values()}
    out[view.working_cs.axes] = view.working_cs.ren
    marker = getattr(ren, "axes_widget", None)
    if marker is not None and marker.GetEnabled() and isinstance(marker.GetOrientationMarker(), vtk.vtkAxesActor):
        axes = marker.GetOrientationMarker()
        for r in view.plotter.render_window.GetRenderers():
            if r is not ren and r.HasViewProp(axes):
                out[axes] = r
    return out


def helpers(view, font_px: float | None = None) -> list:
    """Axes, scale bar, colour bars and navigation cube as they are drawn now; with font_px, the size of the
    lettering in a figure, the colour bars are laid out for it."""
    ren, items = view.plotter.renderer, []
    for a, r in helper_props(view).items():
        if a.GetVisibility():
            if isinstance(a, vtk.vtkAxesActor):
                items += _triad(a, r)
            elif isinstance(a, vtk.vtkScalarBarActor) and font_px is None:
                items += _color_bar(a, r)
    if font_px is not None:
        items += _paper_bars(view, font_px)
    if view.scale_bar.visible:
        items += _scale_bar(view.scale_bar, ren)
    return items + _cube(view.cube)


def collect(view, background, opaque_only: bool = False) -> Scene:
    """The model as it is drawn now (without the helpers), or NotPossible."""
    ren, known = view.plotter.renderer, helper_props(view)
    page, lights = Page(ren), _lights(ren)
    faces, lines, scene = [], [], Scene(background)
    for i, a in enumerate(_props(ren)):
        if not a.GetVisibility() or a in known:
            continue
        if not isinstance(a, vtk.vtkActor):
            raise NotPossible("it shows dimensions or labels over the model")
        f, li, faceted = _actor_shapes(a, i, page, lights)
        if a is view.grid_actor:
            for e in li:
                e.below = True
        faces += f
        lines += li
        scene.faceted |= faceted
        if len(faces) > MAX_FACES:
            raise NotPossible(f"it has more than {MAX_FACES} facets")
    if any(a.GetVisibility() and a not in known for a in _props(view.working_cs.ren)):
        raise NotPossible("it shows arrows or marks over the model")
    if opaque_only and any(f.opacity < 1 for f in faces):
        raise NotPossible("it has translucent faces, which EPS cannot hold (PDF and SVG can)")
    faces = sort_faces(faces)
    placed = visible_lines(faces, lines)
    for i, f in enumerate(faces):
        scene.items += placed.get(i, [])
        scene.items.append(Fill(f.shape, f.color, f.opacity, f.opacity >= 1))
    scene.items += placed.get(len(faces), [])
    return scene


def flatten(scene: Scene, height: float) -> None:
    """Without transparency: lines and pictures mixed with the background they lie on."""
    low, high = (np.array(c, float) for c in scene.background)
    back = lambda y: low + (high - low) * np.clip(np.asarray(y, float) / height, 0, 1)[..., None]  # noqa: E731
    for it in scene.items:
        if isinstance(it, Line) and it.opacity < 1:
            it.color = tuple(it.opacity * np.array(it.color) + (1 - it.opacity) * back(it.points[:, 1].mean()))
            it.opacity = 1.0
        elif isinstance(it, Fill) and it.opacity < 1:
            it.color = tuple(it.opacity * np.array(it.color) + (1 - it.opacity) * back(it.shape.centroid.y))
            it.opacity = 1.0
        elif isinstance(it, Picture) and it.pixels.shape[2] == 4:
            h, w = it.pixels.shape[:2]
            a = it.pixels[..., 3:] / 255.0
            rows = back(it.y + h - 0.5 - np.arange(h))[:, None, :] * 255
            it.pixels = np.round(it.pixels[..., :3] * a + (1 - a) * rows).astype(np.uint8)


# ---- files -------------------------------------------------------------------------------------------

def _figure(size_in, W: float, H: float):
    from matplotlib.figure import Figure
    fig = Figure(figsize=size_in)
    fig.patch.set_visible(False)
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_axis_off()
    ax.set_xlim(0, W)
    ax.set_ylim(0, H)
    return fig, ax


def _save(fig, path: str, dpi: float, size_px, opaque: bool) -> None:
    import io
    import matplotlib
    fmt = path.rsplit(".", 1)[-1].lower()
    # lettering stays text: editable, searchable and in the fonts of the document
    with matplotlib.rc_context({"svg.fonttype": "none", "pdf.fonttype": 42, "ps.fonttype": 42,
                                "path.simplify": False}):
        if fmt != "png":
            fig.savefig(path, format=fmt, dpi=dpi, transparent=True)
            return
        from PIL import Image
        fig.set_size_inches((size_px[0] + 0.01) / dpi, (size_px[1] + 0.01) / dpi)     # whole pixels, not one less
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=dpi, transparent=True)
        img = Image.open(buf)
        (img.convert("RGB") if opaque else img).save(path, dpi=(dpi, dpi))


def _image(ax, px, x0, y0, x1, y1, z) -> None:
    ax.imshow(px, extent=(x0, x1, y0, y1), aspect="auto", interpolation="none", zorder=z)


def _path(shape):
    from matplotlib.path import Path
    parts = [g for g in getattr(shape, "geoms", [shape]) if g.geom_type == "Polygon" and not g.is_empty]
    rings = [np.asarray(r.coords) for g in parts for r in (g.normalize().exterior, *g.normalize().interiors)]
    if not rings:
        return None
    return Path.make_compound_path(*(Path(r, closed=True) for r in rings))


def write_scene(path: str, scene: Scene, size_in, size_px, dpi: float) -> None:
    import shapely
    from matplotlib.lines import Line2D
    from matplotlib.patches import PathPatch
    W, H = size_px
    pt = 72.0 / dpi                             # points per pixel
    family = font_family()
    fig, ax = _figure(size_in, W, H)
    if scene.background is not None:
        low, high = (np.array(c, float) for c in scene.background)
        if np.allclose(low, high):
            ax.add_patch(PathPatch(_path(shapely.box(0, 0, W, H)), facecolor=tuple(low), edgecolor="none", zorder=0))
        else:
            t = (np.arange(256)[::-1, None, None] + 0.5) / 256
            _image(ax, np.round((low + (high - low) * t) * 255).astype(np.uint8), 0, 0, W, H, 0)
    for z, it in enumerate(scene.items, 1):
        if isinstance(it, Fill):
            q = _path(it.shape)
            if q is not None:
                ax.add_patch(PathPatch(q, facecolor=it.color, alpha=it.opacity if it.opacity < 1 else None,
                                       edgecolor=it.color if it.seam else "none", linewidth=0.15 if it.seam else 0,
                                       joinstyle="round", zorder=z))
        elif isinstance(it, Line):
            ax.add_line(Line2D(it.points[:, 0], it.points[:, 1], color=it.color, linewidth=it.width * pt,
                               alpha=it.opacity if it.opacity < 1 else None, solid_capstyle="butt" if len(it.points) == 2 else "round",
                               solid_joinstyle="round", zorder=z))
        elif isinstance(it, Label):
            ax.text(it.x, it.y, it.text, fontsize=it.size * pt, color=it.color, family=family,
                    ha="left" if it.align == "l" else "center", va="center",
                    weight="bold" if it.bold else "normal", style="italic" if it.italic else "normal",
                    parse_math=False, zorder=z)
        else:
            h, w = it.pixels.shape[:2]
            w, h = it.size or (w, h)
            _image(ax, it.pixels, it.x, it.y, it.x + w, it.y + h, z)
    ax.set_xlim(0, W)                           # pictures change the limits
    ax.set_ylim(0, H)
    _save(fig, path, dpi, size_px, scene.background is not None)
