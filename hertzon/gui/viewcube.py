"""Navigation cube in a corner of the 3D view (#756): a click on a face, an edge or a corner turns the view
there, a drag on the cube rotates it, and the buttons under the cube zoom, fit and pan. It is painted into a
picture that a renderer of its own shows on top of the model, so exported pictures show it as on screen."""
from __future__ import annotations

import itertools
import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPen, QPolygonF, QTransform
from vtkmodules.util.numpy_support import numpy_to_vtk

from . import vtk_classes as vtk

HALF, CHAMFER = 0.5, 0.14                 # cube of side 1, width of the clickable edges and corners
SCALE = 0.9                               # half height of the cube's camera: the cube fits from every side
SIZES = {"Small": 100, "Medium": 130, "Large": 170}      # side of the cube's square, logical pixels
POSITIONS = ("Top right", "Top left", "Bottom right")
DEFAULTS = {"show": True, "size": "Medium", "position": "Top right", "buttons": True}
BUTTONS = ("zoom_in", "zoom_out", "fit", "pan")
BUTTON, GAP, MARGIN = 23, 2, 6            # logical pixels

# view direction (from the model to the camera) of each face: view name, label, up direction of the label
FACES = {(1, 0, 0): ("right", "Right", (0, 0, 1)), (-1, 0, 0): ("left", "Left", (0, 0, 1)),
         (0, 1, 0): ("back", "Back", (0, 0, 1)), (0, -1, 0): ("front", "Front", (0, 0, 1)),
         (0, 0, 1): ("top", "Top", (0, 1, 0)), (0, 0, -1): ("bottom", "Bottom", (0, 1, 0))}
PARTS = [d for d in itertools.product((-1, 0, 1), repeat=3) if any(d)]      # 6 faces, 12 edges, 8 corners

SHADES = {1: (247, 249, 252), 2: (224, 229, 238), 3: (205, 212, 226)}     # face, edge, corner
HOVERED = (160, 198, 250)
INK, TOP_INK, RIM = (77, 87, 107), (184, 128, 31), (148, 160, 180)


def polygon(part) -> np.ndarray:
    """Corner points of a face, edge or corner of the chamfered cube, counterclockwise seen from outside."""
    inner = HALF - CHAMFER
    pts = []
    for a in (i for i in range(3) if part[i]):
        free = [i for i in range(3) if not part[i]]
        for signs in itertools.product((-1, 1), repeat=len(free)):
            p = [inner * part[i] for i in range(3)]
            p[a] = HALF * part[a]
            for i, s in zip(free, signs):
                p[i] = inner * s
            pts.append(p)
    pts = np.array(pts, float)
    n = np.array(part, float) / np.linalg.norm(part)
    u = pts[0] - pts.mean(axis=0)
    u -= n * u.dot(n)
    u /= np.linalg.norm(u)
    v = np.cross(n, u)
    d = pts - pts.mean(axis=0)
    return pts[np.argsort(np.arctan2(d @ v, d @ u))]


_PLANES = [(np.array(p, float), float((polygon(p) @ np.array(p, float)).max())) for p in PARTS]


def hit(origin, direction):
    """The part (face, edge or corner) a ray meets first, None if it passes the cube."""
    origin, direction = np.asarray(origin, float), np.asarray(direction, float)
    enter, leave, part = -math.inf, math.inf, None
    for (n, h), p in zip(_PLANES, PARTS):
        along, dist = float(n @ direction), h - float(n @ origin)
        if abs(along) < 1e-12:
            if dist < 0:
                return None
        elif along < 0:
            if dist / along > enter:
                enter, part = dist / along, p
        else:
            leave = min(leave, dist / along)
    return part if enter <= leave else None


def _basis(cam):
    """View direction, screen right and screen up of a VTK camera."""
    f = np.array(cam.GetDirectionOfProjection(), float)
    f /= np.linalg.norm(f) or 1.0
    up = np.array(cam.GetViewUp(), float)
    up -= f * up.dot(f)
    up /= np.linalg.norm(up) or 1.0
    return f, np.cross(f, up), up


class ViewCube:
    def __init__(self, plotter, pixel_ratio, panning):
        """pixel_ratio(): screen pixels per logical pixel; panning(): whether the left mouse pans the view."""
        self.plotter, self.pixel_ratio, self.panning = plotter, pixel_ratio, panning
        self.settings = dict(DEFAULTS)
        self.hovered = None                     # ("part", direction) or ("button", name)
        self._drawn = None                      # what the picture was painted for
        rw = plotter.render_window
        rw.SetNumberOfLayers(max(3, rw.GetNumberOfLayers()))
        self.ren = vtk.vtkRenderer()
        self.ren.SetLayer(2)
        self.ren.InteractiveOff()
        rw.AddRenderer(self.ren)

        # a rectangle in screen pixels that shows the painted picture one to one
        self._points = vtk.vtkPoints()
        self._points.SetNumberOfPoints(4)
        cells = vtk.vtkCellArray()
        cells.InsertNextCell(4)
        for i in range(4):
            cells.InsertCellPoint(i)
        self._quad = vtk.vtkPolyData()
        self._quad.SetPoints(self._points)
        self._quad.SetPolys(cells)
        self._quad.GetPointData().SetTCoords(
            numpy_to_vtk(np.array([[0, 0], [1, 0], [1, 1], [0, 1]], np.float32), deep=True))
        mapper = vtk.vtkPolyDataMapper2D()
        mapper.SetInputData(self._quad)
        self._image = vtk.vtkImageData()
        self._texture = vtk.vtkTexture()
        self._texture.SetInputData(self._image)
        self._texture.InterpolateOff()
        self.actor = vtk.vtkTexturedActor2D()
        self.actor.SetMapper(mapper)
        self.actor.SetTexture(self._texture)
        empty = QImage(1, 1, QImage.Format_RGBA8888)
        empty.fill(Qt.transparent)
        self._set_picture(empty, 0, 0)
        self.ren.AddViewProp(self.actor)
        plotter.renderer.AddObserver("StartEvent", lambda *a: self.update())

    # ---- layout (logical pixels, origin at the top left of the view) -----------------------------
    def _view_size(self) -> tuple[float, float]:
        w, h = self.plotter.render_window.GetSize()
        r = self.pixel_ratio() or 1.0
        return w / r, h / r

    def square(self) -> tuple[float, float, float]:
        """Left, top and side of the cube's square."""
        W, H = self._view_size()
        side = SIZES.get(self.settings["size"], SIZES["Medium"])
        position = self.settings["position"]
        below = BUTTON + GAP if self.settings["buttons"] else 0
        left = MARGIN if position == "Top left" else W - side - MARGIN
        top = H - side - below - MARGIN if position == "Bottom right" else MARGIN
        return left, top, side

    def button_rects(self) -> dict[str, tuple[float, float, float, float]]:
        """Left, top, width and height of each button (none when they are off)."""
        if not (self.settings["show"] and self.settings["buttons"]):
            return {}
        left, top, side = self.square()
        width = len(BUTTONS) * BUTTON + (len(BUTTONS) - 1) * GAP
        x0 = left + (side - width) / 2
        return {name: (x0 + i * (BUTTON + GAP), top + side, BUTTON, BUTTON) for i, name in enumerate(BUTTONS)}

    def target(self, x: float, y: float):
        """What lies at (x, y): ("part", direction), ("button", name) or None (the model)."""
        if not self.settings["show"]:
            return None
        for name, (bx, by, w, h) in self.button_rects().items():
            if bx <= x < bx + w and by <= y < by + h:
                return "button", name
        left, top, side = self.square()
        if not (left <= x < left + side and top <= y < top + side):
            return None
        f, right, up = _basis(self.plotter.renderer.GetActiveCamera())
        u = (x - left - side / 2) / (side / 2) * SCALE
        v = (top + side / 2 - y) / (side / 2) * SCALE
        part = hit(right * u + up * v - f * 10, f)
        return ("part", part) if part else None

    # ---- drawing ---------------------------------------------------------------------------------
    def configure(self, **settings) -> None:
        self.settings.update({k: v for k, v in settings.items() if k in DEFAULTS and v is not None})
        self._drawn = None
        if not self.settings["show"]:
            self.hovered = None
        self.update()

    def hover(self, target) -> bool:
        """Highlight the part or button under the mouse; True if the highlight changed."""
        if target == self.hovered:
            return False
        self.hovered = target
        self.update()
        return True

    def update(self) -> None:
        """Paint the cube again if the camera of the model, the view or the highlight changed."""
        show = bool(self.settings["show"])
        self.ren.SetDraw(show)
        W, H = self._view_size()
        if not show or W <= 0 or H <= 0:
            return
        basis = _basis(self.plotter.renderer.GetActiveCamera())
        r = self.pixel_ratio() or 1.0
        key = (W, H, r, self.hovered, self.panning(), tuple(np.round(np.concatenate(basis), 6)))
        if key == self._drawn:
            return
        self._drawn = key
        left, top, side = self.square()
        height = side + (BUTTON + GAP if self.settings["buttons"] else 0)
        picture = QImage(int(math.ceil(side * r)), int(math.ceil(height * r)), QImage.Format_RGBA8888)
        picture.fill(Qt.transparent)
        painter = QPainter(picture)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        painter.scale(r, r)
        self._paint_cube(painter, side, basis)
        for name, (bx, by, w, h) in self.button_rects().items():
            self._paint_button(painter, name, QRectF(bx - left, by - top, w, h))
        painter.end()
        window_height = self.plotter.render_window.GetSize()[1]
        self._set_picture(picture, round(left * r), window_height - round(top * r) - picture.height())

    def _set_picture(self, picture: QImage, x: int, y: int) -> None:
        """Show picture with its lower left corner at the screen pixel (x, y)."""
        w, h = picture.width(), picture.height()
        rows = np.frombuffer(picture.constBits(), np.uint8, count=picture.sizeInBytes()).reshape(h, w, 4)[::-1]
        self._image.SetDimensions(w, h, 1)
        self._image.GetPointData().SetScalars(numpy_to_vtk(rows.reshape(-1, 4).copy(), deep=True))
        self._image.Modified()
        for i, (px, py) in enumerate(((x, y), (x + w, y), (x + w, y + h), (x, y + h))):
            self._points.SetPoint(i, px, py, 0)
        self._points.Modified()
        self._quad.Modified()

    def _paint_cube(self, painter: QPainter, side: float, basis) -> None:
        f, right, up = basis
        k, c = side / 2 / SCALE, side / 2

        def screen(p):
            return QPointF(c + float(p @ right) * k, c - float(p @ up) * k)
        font = QFont()
        font.setPixelSize(22)                   # in hundredths of the cube's side
        widest = max(QFontMetricsF(font).horizontalAdvance(label) for _, label, _ in FACES.values())
        fit = min(1.0, 0.84 * 200 * (HALF - CHAMFER) / widest)
        for part in PARTS:                      # a convex body: the parts facing the camera do not overlap
            n = np.array(part, float) / np.linalg.norm(part)
            facing = -float(n @ f)
            if facing <= 1e-9:
                continue
            rank = sum(map(abs, part))
            base = HOVERED if self.hovered == ("part", part) else SHADES[rank]
            shade = 0.88 + 0.12 * facing        # a little darker where the surface turns away
            painter.setPen(QPen(QColor(*RIM), 0.8))
            painter.setBrush(QColor(*(int(v * shade) for v in base)))
            painter.drawPolygon(QPolygonF([screen(p) for p in polygon(part)]))
            if rank > 1:
                continue
            _, label, upward = FACES[part]
            u = np.array(upward, float)
            across = np.cross(u, np.array(part, float))
            centre = screen(np.array(part, float) * HALF)
            painter.save()
            painter.setTransform(QTransform(float(across @ right) * k, -float(across @ up) * k,
                                            -float(u @ right) * k, float(u @ up) * k,
                                            centre.x(), centre.y()), True)
            painter.scale(0.01 * fit, 0.01 * fit)
            painter.setFont(font)
            painter.setPen(QColor(*(TOP_INK if part == (0, 0, 1) else INK)))
            painter.drawText(QRectF(-100, -50, 200, 100), Qt.AlignCenter, label)
            painter.restore()

    def _paint_button(self, painter: QPainter, name: str, rect: QRectF) -> None:
        lit = self.hovered == ("button", name) or name == "pan" and self.panning()
        painter.setPen(QPen(QColor(*RIM), 0.8))
        painter.setBrush(QColor(*(HOVERED if lit else SHADES[1])))
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
        painter.setPen(QPen(QColor(*INK), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        for line in _glyph(name):               # glyph coordinates: -0.5..0.5, y up
            painter.drawPolyline(QPolygonF([QPointF(rect.center().x() + x * rect.width(),
                                                    rect.center().y() - y * rect.height()) for x, y in line]))


def _glyph(name: str) -> list[list[tuple[float, float]]]:
    """Symbol of a button as line strips inside (-0.5..0.5)."""
    if name in ("zoom_in", "zoom_out"):
        circle = [(-0.07 + 0.21 * math.cos(t), 0.07 + 0.21 * math.sin(t)) for t in np.linspace(0, 2 * math.pi, 25)]
        lines = [circle, [(0.09, -0.09), (0.29, -0.29)], [(-0.19, 0.07), (0.05, 0.07)]]
        return lines + [[(-0.07, -0.05), (-0.07, 0.19)]] if name == "zoom_in" else lines
    if name == "fit":
        return [[(sx * 0.28, sy * 0.1), (sx * 0.28, sy * 0.28), (sx * 0.1, sy * 0.28)]
                for sx in (-1, 1) for sy in (-1, 1)]
    cross = [[(-0.3, 0), (0.3, 0)], [(0, -0.3), (0, 0.3)]]
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        tip = (0.3 * dx, 0.3 * dy)
        cross.append([(tip[0] - 0.1 * dx + 0.1 * dy, tip[1] - 0.1 * dy + 0.1 * dx), tip,
                      (tip[0] - 0.1 * dx - 0.1 * dy, tip[1] - 0.1 * dy - 0.1 * dx)])
    return cross
