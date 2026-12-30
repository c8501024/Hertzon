"""Board view of a circuit design: the parts on the PCB (2D layout), seen from the top.

Every part with a physical form is shown with its copper (pads, lines, junctions) to scale in mm. Drag a part to
move it (it snaps to the grid, and a pin snaps onto a pin of the same net nearby), R turns the selected parts by
90 degrees, L locks them (a locked part is not dragged, turned or moved by Auto Place). With one part selected,
Position shows its X, Y and rotation; a typed value places it exactly. Thin lines (ratsnest) show connections of
the schematic the board does not make yet; copper of two nets on each other is outlined in red. The Track tool draws copper: click the corners, double-click or
right-click to end; Del deletes the selected parts' placement back to automatic or a selected track.

3D design blocks (Wilkinson, rat-race, filters of the Design Wizard, any 3D design with ports on its edge) are
parts too, with their copper seen from the top. Connect lays lines of one impedance (Z0) for the connections
still missing (only those of the selected parts, if any are selected), round the other copper with circular
(Arc) or mitered bends and a taper where a pin is wider or narrower; they are part of the circuit simulation.
Match Phase gives the selected routes the same insertion phase at f0 with meanders. Double-click a bend of a
route to set its radius, or a miter for a 90 degree bend. A route whose parts were
moved is outlined in red: Connect lays it again after deleting it.
Create 3D Layout (Simulation ribbon) builds the 3D design from this board; the ribbon also switches between the
schematic and the board (Editor group)."""
from __future__ import annotations

import copy
import math

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QCursor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLayout,
    QMenu,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import theme
from ..model import board as BD
from ..model import board_edit as BE
from ..model import routing as RT
from .theme import MUTED
from .view_zoom import Trackpad, pan, pinch_factor, wheel_factor, zoom

S = 100.0                         # scene units per mm (y down on the screen: scene y = -S * board y)
GRID_MM = 0.05
SNAP_MM = 0.3                     # a pin within this distance of a pin of its net snaps onto it
LIFTED_Z = -1e-6                  # a part picked from below: above the other parts, still below tracks and routes
GRIP_PX = 5                       # half the size of the grip at the end of a selected line
CLICK_PX = 3                      # a press and release this close together is a click, not a drag
COPPER = QColor("#c9952f")
COPPER_SEL = QColor("#e8b54a")
RLC = QColor("#c4473a")
RATS = QColor("#2f6db5")
BAD = QColor("#d0021b")
BOARD_BG = QColor("#1f3b28")


# the Align menu: the underlined letter picks the entry while the menu is open (A, then L: left edges)
ALIGN_TEXT = {"Left": "&Left", "Center": "&Center", "Right": "&Right", "Left" + BE.KEEP: "L&eft" + BE.KEEP,
              "Right" + BE.KEEP: "Ri&ght" + BE.KEEP, "Top": "&Top", "Middle": "&Middle", "Bottom": "&Bottom",
              "Top" + BE.KEEP: "To&p" + BE.KEEP, "Bottom" + BE.KEEP: "B&ottom" + BE.KEEP, "Distribute Horizontally": "Distribute &Horizontally",
              "Distribute Vertically": "Distribute &Vertically"}


class FlowLayout(QLayout):
    """Widgets in a row that wraps onto the next line when the window is too narrow (the tool groups)."""

    def __init__(self, parent=None, spacing: int = 6):
        super().__init__(parent)
        self._items = []
        self.setSpacing(spacing)

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, w: int) -> int:
        return self._lay(QRect(0, 0, w, 0), False)

    def setGeometry(self, rect) -> None:
        super().setGeometry(rect)
        self._lay(rect, True)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        # narrow on purpose: the board shares the central area with the 3D modeler and must let the docks be
        # widened; a group wider than the area is cut at its right edge rather than widening the window
        size = QSize()
        for it in self._items:
            size = size.expandedTo(it.minimumSize())
        m = self.contentsMargins()
        return QSize(min(size.width(), 120) + m.left() + m.right(), size.height() + m.top() + m.bottom())

    def _lay(self, rect, apply: bool) -> int:
        m = self.contentsMargins()
        r = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, line = r.x(), r.y(), 0
        for it in self._items:
            hint = it.sizeHint()
            if x + hint.width() > r.right() + 1 and line > 0:
                x, y, line = r.x(), y + line + self.spacing(), 0
            if apply:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self.spacing()
            line = max(line, hint.height())
        return y + line - rect.y() + m.bottom()


def to_scene(x: float, y: float) -> QPointF:
    return QPointF(x * S, -y * S)


def to_board(p: QPointF) -> tuple[float, float]:
    return p.x() / S, -p.y() / S


def snap_mm(v: float) -> float:
    return round(v / GRID_MM) * GRID_MM


class PartItem(QGraphicsItem):
    """A part on the board, drawn in its own coordinates; the item's position and rotation are the placement."""

    def __init__(self, editor: BoardEditor, bp: BD.BoardPart, mirror: bool = False):
        super().__init__()
        self.editor, self.bp = editor, bp
        self.mirror = mirror              # drawn as its mirror image (y to -y), before the item's rotation
        self.setFlags(QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemIsMovable |
                      QGraphicsItem.ItemSendsGeometryChanges)
        self.bad = False
        self.locked = False
        x0, y0, x1, y1 = self._outline()
        m = 0.3
        self._rect = QRectF(x0 * S - m * S, -y1 * S - m * S, (x1 - x0 + 2 * m) * S, (y1 - y0 + 2 * m) * S)
        if bp.type in ("PORT", "VDC", "IDC"):
            self._rect = self._rect.united(QRectF(-0.4 * S, -0.4 * S, 0.8 * S, 0.8 * S))
        cx, cy = ((0.0, -0.55) if bp.type in ("PORT", "VDC", "IDC") else ((x0 + x1) / 2, (y0 + y1) / 2))
        tw = 2.0 if bp.type != "EM" else max(2.0, 8 * min(2.0, 0.08 * max(x1 - x0, y1 - y0)))
        self._paint_rect = self._rect.united(QRectF((cx - tw) * S, (-cy - tw) * S, 2 * tw * S, 2 * tw * S))  # the name
        self.setToolTip(f"{bp.name} ({bp.type}{', ' + bp.footprint if bp.footprint else ''})")
        # smaller parts lie above larger ones (a port on an antenna stays clickable), all below tracks and routes
        area = self._rect.width() * self._rect.height() / (S * S)
        self.base_z = -area / (1.0 + area)
        self.setZValue(self.base_z)

    def _outline(self) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = self.bp.outline()
        return (x0, -y1, x1, -y0) if self.mirror else (x0, y0, x1, y1)

    def set_locked(self, on: bool) -> None:
        """A locked part stays where it is: it cannot be dragged, turned or moved by Auto Place."""
        self.locked = on
        self.setFlag(QGraphicsItem.ItemIsMovable, not on)
        self.update()

    def lift(self) -> None:
        """On top of the other parts until it is deselected (picked by clicking again at the same place)."""
        self.setZValue(LIFTED_Z)

    def boundingRect(self) -> QRectF:
        return self._paint_rect

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addRect(self._rect)
        return path

    def paint(self, p: QPainter, _opt, _w=None) -> None:
        sel = self.isSelected()
        p.save()
        if self.mirror:
            p.scale(1, -1)
        for cu in self.bp.copper:
            p.setPen(QPen(BAD if self.bad else QColor("#3a2a10"), 0))
            p.setBrush(QBrush(COPPER_SEL if sel else COPPER))
            if cu.holes:
                path = QPainterPath()
                path.setFillRule(Qt.OddEvenFill)
                for ring in [cu.pts] + list(cu.holes):
                    path.addPolygon(QPolygonF([QPointF(x * S, -y * S) for x, y in ring]))
                    path.closeSubpath()
                p.drawPath(path)
            else:
                p.drawPolygon(QPolygonF([QPointF(x * S, -y * S) for x, y in cu.pts]))
        for ring in self.bp.sheets:
            p.setPen(QPen(QColor("#5a1010"), 0))
            p.setBrush(QBrush(RLC))
            p.drawPolygon(QPolygonF([QPointF(x * S, -y * S) for x, y in ring]))
        if self.bp.lumped:
            a, b, w = self.bp.lumped.a, self.bp.lumped.b, self.bp.lumped.w
            if abs(a[1] - b[1]) < 1e-9:
                r = QRectF(min(a[0], b[0]) * S, -(a[1] + w / 2) * S, abs(b[0] - a[0]) * S, w * S)
            else:
                r = QRectF((a[0] - w / 2) * S, -max(a[1], b[1]) * S, w * S, abs(b[1] - a[1]) * S)
            p.setPen(QPen(QColor("#5a1010"), 0))
            p.setBrush(QBrush(RLC))
            p.drawRect(r)
        for vx, vy, dv, _ in self.bp.vias:
            p.setPen(QPen(QColor("#202020"), 0))
            p.setBrush(QBrush(QColor("#606060")))
            p.drawEllipse(QPointF(vx * S, -vy * S), dv / 2 * S, dv / 2 * S)
        if self.bp.body:
            p.setPen(QPen(QColor("#d8d8d8"), 0, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawPolygon(QPolygonF([QPointF(x * S, -y * S) for x, y in self.bp.body]))
        p.restore()
        if self.bp.type in ("PORT", "VDC", "IDC"):
            p.setPen(QPen(QColor("#7fb2ff"), 0))
            p.setBrush(QBrush(QColor("#2f6db5")))
            p.drawEllipse(QPointF(0, 0), 0.25 * S, 0.25 * S)
        if sel:
            p.setPen(QPen(QColor("white"), 0, Qt.DotLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(self._rect)
            if not self.locked and self.editor.grip_part() is self:
                t = p.worldTransform()
                a = 2 * GRIP_PX / max(1e-9, math.hypot(t.m11(), t.m12()))
                p.setPen(QPen(QColor("#202020"), 0))
                p.setBrush(QBrush(QColor("white")))
                for _, x, y in BE.line_ends(self.bp):
                    p.drawRect(QRectF(x * S - a / 2, -y * S - a / 2, a, a))
        if self.locked:
            self._paint_lock(p)
        # the name, upright whatever the rotation
        x0, y0, x1, y1 = self._outline()
        if self.bp.type in ("PORT", "VDC", "IDC"):
            cx, cy = 0.0, -0.55              # under the port marker
        else:
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        p.save()
        p.translate(cx * S, -cy * S)
        p.rotate(-self.rotation())
        f = QFont(self.editor.font())
        size = 0.25 if self.bp.type != "EM" else max(0.25, min(2.0, 0.08 * max(x1 - x0, y1 - y0)))
        f.setPixelSize(max(6, int(size * S)))
        p.setFont(f)
        p.setPen(QColor("white"))
        p.drawText(QRectF(-8 * size * S, -0.8 * size * S, 16 * size * S, 1.6 * size * S), Qt.AlignCenter,
                   self.bp.name)
        p.restore()

    def _paint_lock(self, p: QPainter) -> None:
        """A small padlock in the top right corner of the part, upright whatever the rotation."""
        r = self._rect
        t = p.worldTransform()
        px = 1.0 / max(1e-9, math.hypot(t.m11(), t.m12()))      # scene units per screen pixel
        a = min(14 * px, 0.45 * min(r.width(), r.height()))      # about 14 pixels, inside the part
        p.save()
        p.translate(r.right() - 0.6 * a, r.top() + 0.6 * a)
        p.rotate(-self.rotation())
        p.setPen(QPen(QColor("#f0f0f0"), 0.12 * a))
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(-0.28 * a, -0.55 * a, 0.56 * a, 0.6 * a), 0, 180 * 16)
        p.setPen(QPen(QColor("#202020"), 0))
        p.setBrush(QBrush(QColor("#f0f0f0")))
        p.drawRect(QRectF(-0.4 * a, -0.25 * a, 0.8 * a, 0.6 * a))
        p.restore()

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemSelectedHasChanged and not value:
            self.setZValue(self.base_z)
        if change == QGraphicsItem.ItemPositionChange and not self.editor.loading:
            x, y = to_board(value)
            x, y = self.editor.snap_group(self, x, y) or self.editor.snap_part(self, snap_mm(x), snap_mm(y))
            return to_scene(x, y)
        if change == QGraphicsItem.ItemPositionHasChanged and not self.editor.loading:
            self.editor.moved()
        return super().itemChange(change, value)

    def placement(self) -> BD.Placement:
        x, y = to_board(self.pos())
        return BD.Placement(round(x, 6), round(y, 6), (-self.rotation()) % 360, self.locked,
                            self.mirror)


class TrackItem(QGraphicsPathItem):
    def __init__(self, index: int, tr: BD.Track):
        super().__init__()
        self.index = index
        path = QPainterPath(to_scene(*tr.pts[0]))
        for q in tr.pts[1:]:
            path.lineTo(to_scene(*q))
        self.setPath(path)
        pen = QPen(COPPER, tr.w * S, Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin)
        self.setPen(pen)
        self.setFlags(QGraphicsItem.ItemIsSelectable)
        self.setToolTip(f"Track {index + 1}, {tr.w:g} mm (not in the schematic)")


class RouteItem(QGraphicsPathItem):
    """A line laid by Connect (routing.py)."""

    def __init__(self, index: int, r: BD.Route, ok: bool, tip: str):
        super().__init__()
        self.index = index
        geo = RT.polygon(r)
        path = QPainterPath()
        path.setFillRule(Qt.OddEvenFill)
        for g in getattr(geo, "geoms", [geo]):
            if g.is_empty:
                continue
            for ring in [g.exterior] + list(g.interiors):
                path.addPolygon(QPolygonF([to_scene(x, y) for x, y in list(ring.coords)[:-1]]))
                path.closeSubpath()
        self.setPath(path)
        self.ok = ok
        self.setBrush(QBrush(COPPER))
        self.setPen(QPen(QColor("#3a2a10") if ok else BAD, 0 if ok else 2, Qt.SolidLine if ok else Qt.DashLine))
        self.setFlags(QGraphicsItem.ItemIsSelectable)
        self.setZValue(1)
        self.setToolTip(tip)

    def paint(self, p: QPainter, opt, w=None) -> None:
        self.setBrush(QBrush(COPPER_SEL if self.isSelected() else COPPER))
        super().paint(p, opt, w)


class BoardView(QGraphicsView):
    trackpad = None                     # set once the view exists; events come before

    def __init__(self, editor: BoardEditor):
        super().__init__(editor.scene)
        self.editor = editor
        self.setRenderHint(QPainter.Antialiasing)
        self.setDragMode(QGraphicsView.RubberBandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.trackpad = Trackpad(self.viewport())
        self.setMouseTracking(True)
        self.setBackgroundBrush(BOARD_BG)

    def wheelEvent(self, e) -> None:
        d = self.trackpad.swipe(e)
        if d is None:
            zoom(self, wheel_factor(e), 100.0)
        else:
            pan(self, d.x(), d.y())
        e.accept()

    def viewportEvent(self, e) -> bool:
        if self.trackpad is not None and self.trackpad.touch(e):
            return True
        f = pinch_factor(e)
        if f is None:
            return super().viewportEvent(e)
        zoom(self, f, 100.0)
        return True

    def mousePressEvent(self, e) -> None:
        self._press = None
        if self.editor.track_press(self.mapToScene(e.position().toPoint()), e.button()):
            return
        if e.button() == Qt.LeftButton and e.modifiers() == Qt.NoModifier:
            under = self.editor.parts_at(self.mapToScene(e.position().toPoint()))
            if len(under) > 1 and under[0].isSelected() and len(self.scene().selectedItems()) == 1:
                self._press = (e.position().toPoint(), under)
        if e.button() == Qt.LeftButton and self.editor.grip_press(self.mapToScene(e.position().toPoint())):
            return
        super().mousePressEvent(e)
        if e.button() == Qt.LeftButton:
            self.editor.drag_start()

    def mouseMoveEvent(self, e) -> None:
        p = self.mapToScene(e.position().toPoint())
        self.editor.track_move(p)
        self.editor.show_cursor(p)
        if self.editor.grip_move(p):
            return
        super().mouseMoveEvent(e)
        if not e.buttons() and not self.editor.track_mode:
            grip = self.editor.grip_at(p)
            self.viewport().setCursor(Qt.ArrowCursor if grip is None else
                                      Qt.SizeHorCursor if grip[0].placement().wdir((1, 0))[0] else Qt.SizeVerCursor)

    def contextMenuEvent(self, e) -> None:
        if self.editor.track_mode:          # the right click ends the track
            return
        p = self.mapToScene(e.pos())
        under = self.editor.parts_at(p)
        if under and not under[0].isSelected():
            self.scene().clearSelection()
            under[0].setSelected(True)
        self.editor.context_menu(e.globalPos(), p, under[0] if under else None)

    def mouseReleaseEvent(self, e) -> None:
        if not self.editor.grip_release():      # a click on a grip without a move still picks the part below
            super().mouseReleaseEvent(e)
            self.editor.release()
        press, self._press = getattr(self, "_press", None), None
        if press and (e.position().toPoint() - press[0]).manhattanLength() <= CLICK_PX:
            self.editor.pick_below(press[1])     # a second click at the same place: the part below

    def mouseDoubleClickEvent(self, e) -> None:
        if self.editor.track_finish():
            return
        p = self.mapToScene(e.position().toPoint())
        if self.editor.edit_bend(p):
            return
        under = self.editor.parts_at(p)
        if under and e.button() == Qt.LeftButton and not under[0].bp.name.startswith("~"):
            self.editor.editRequested.emit(under[0].bp.name)
            return
        super().mouseDoubleClickEvent(e)

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_R:
            self.editor.rotate_selected()
        elif e.key() == Qt.Key_L:
            self.editor.toggle_lock()
        elif e.key() == Qt.Key_A and e.modifiers() == Qt.NoModifier:
            self.editor.align_popup()
        elif e.key() in (Qt.Key_X, Qt.Key_Y) and e.modifiers() == Qt.NoModifier:
            self.editor.flip_selected("X" if e.key() == Qt.Key_X else "Y")
        elif e.key() == Qt.Key_M and e.modifiers() == Qt.NoModifier:
            self.editor.ask_move()
        elif e.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.editor.delete_selected()
        elif e.key() == Qt.Key_Escape:
            self.editor.track_cancel()
            self.editor.grip_cancel()
        else:
            super().keyPressEvent(e)


class BoardEditor(QWidget):
    """The board of the active circuit design; changes go through the document (undo, dirty flag)."""
    layoutRequested = Signal()        # Create 3D Layout from the board
    schematicRequested = Signal()     # back to the schematic
    componentsSelected = Signal(list)  # names of the selected parts (Properties panel)
    editRequested = Signal(str)       # the properties dialog of a part (as a double-click in the schematic)

    def __init__(self, doc, parent=None):
        super().__init__(parent)
        self.doc = doc
        self.loading = False
        self.scene = QGraphicsScene(self)
        self.items: dict[str, PartItem] = {}
        self.parts: dict[str, BD.BoardPart] = {}
        self.nodes: dict[str, list[int]] = {}
        self.board = BD.Board()
        self._rats: list = []
        self._track_pts: list[tuple[float, float]] = []
        self._track_preview: QGraphicsPathItem | None = None
        self.track_mode = False
        self._dirty = False
        self._storing = False
        self._group: dict = {}            # the parts of a drag of several parts: item -> where it started (mm)
        self._group_pins: tuple | None = None
        self._grip: dict | None = None    # the line end being dragged
        self.notes: list[str] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        bar = QWidget()                  # the tool groups in a row, wrapping onto a second line when narrow
        flow = FlowLayout(bar, spacing=4)
        flow.setContentsMargins(6, 2, 6, 2)
        self.bar = bar
        row = None

        def group(title):
            """A titled group of the toolbar (like a ribbon group): its controls in a row, the name below."""
            nonlocal row
            box = QFrame()
            h = QHBoxLayout(box)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(4)
            if flow.count():               # a line between the groups, at the left of every group but the first
                sep = QFrame()
                sep.setFrameShape(QFrame.VLine)
                sep.setFrameShadow(QFrame.Sunken)
                h.addWidget(sep)
            v = QVBoxLayout()
            h.addLayout(v)
            v.setContentsMargins(4, 0, 4, 0)
            v.setSpacing(1)
            row = QHBoxLayout()
            row.setSpacing(4)
            row.setContentsMargins(0, 0, 0, 0)
            v.addLayout(row)
            cap = QLabel(title)
            cap.setAlignment(Qt.AlignCenter)
            cap.setStyleSheet(theme.css(f"color: {MUTED}; font-size: 8pt;"))
            v.addWidget(cap)
            flow.addWidget(box)
            return box

        def add(w):
            row.addWidget(w)
            return w

        def btn(text, tip, fn):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            return add(b)

        def spin(lo, hi, dec, step, suffix, value, tip="", width=96):
            sb = QDoubleSpinBox()
            sb.setRange(lo, hi)
            sb.setDecimals(dec)
            sb.setSingleStep(step)
            sb.setSuffix(suffix)
            sb.setValue(value)
            sb.setKeyboardTracking(False)
            if tip:
                sb.setToolTip(tip)
            sb.setMaximumWidth(width)
            return add(sb)

        group("Edit")
        btn("Rotate (R)", "Turn the selected parts by 90 degrees", self.rotate_selected)
        self.flip_btn = add(QPushButton("Flip"))
        self.flip_btn.setToolTip("The mirror image of the selected parts, in place: a bend then turns the other way")
        fm = QMenu(self.flip_btn)
        fm.addAction("Left to Right (X)", lambda: self.flip_selected("X"))
        fm.addAction("Top to Bottom (Y)", lambda: self.flip_selected("Y"))
        self.flip_btn.setMenu(fm)
        self.move_btn = btn("Move (M)", "Move the selected parts by a distance in X and Y", self.ask_move)
        self.lock_btn = btn("Lock (L)", "Lock the selected parts where they are: they cannot be dragged or turned, "
                            "and Auto Place keeps them. Again to unlock", self.toggle_lock)
        self.props_btn = btn("Properties", "Edit the values of the selected part as in the schematic (also a "
                             "double-click on the part); the Properties panel shows them too", self.edit_selected)

        group("Arrange")
        self.align_btn = add(QPushButton("Align (A)"))
        self.align_btn.setToolTip("Line the selected parts up on an edge or centre, or space them evenly. Locked "
                                  "parts stay where they are and are the reference the others align to")
        self.align_menu = QMenu(self.align_btn)
        self._fill_align(self.align_menu, keys=True)
        self.align_menu.aboutToShow.connect(self._align_enabled)
        self.align_btn.setMenu(self.align_menu)
        self.extend_btn = btn("Extend Line", "Make the selected microstrip line longer until its open end reaches "
                              "the pin of its net straight ahead (the line's L in the schematic changes). Right-click "
                              "a line to insert a bend", self.extend_selected)

        group("Position")
        add(QLabel("X"))
        self.pos_x = spin(-10000.0, 10000.0, 3, 0.05, " mm", 0.0,
                          "X of the selected part's origin on the board (type a value and press Enter)")
        add(QLabel("Y"))
        self.pos_y = spin(-10000.0, 10000.0, 3, 0.05, " mm", 0.0, "Y of the selected part's origin on the board")
        self.pos_rot = add(QComboBox())
        self.pos_rot.addItems(["0°", "90°", "180°", "270°"])
        self.pos_rot.setToolTip("Rotation of the selected part, counter-clockwise")
        self.pos_x.editingFinished.connect(self._position_edited)
        self.pos_y.editingFinished.connect(self._position_edited)
        self.pos_rot.activated.connect(lambda _i: self._position_edited())

        group("Board")
        btn("Auto Place", "Place all parts again as the schematic is drawn: the placement so far is replaced "
            "(locked parts stay), the tracks are deleted", self.auto_place)
        btn("Fit", "Show the whole board", self.fit_all)

        group("Draw")
        self.track_btn = btn("Track", "Draw a track: click the corners, double-click or right-click to end, Esc "
                             "cancels. Tracks are copper the schematic does not have (DC routing)", self.toggle_track)
        self.track_btn.setCheckable(True)
        add(QLabel("width"))
        self.track_w = spin(0.05, 5.0, 2, 0.05, " mm", 0.3, width=80)

        group("Route")
        btn("Connect", "Lay lines of the impedance Z0 for the connections still missing (only those of the selected "
            "parts, if any): round the other copper, with Arc or Miter bends and a taper where a pin is wider or "
            "narrower. The lines are part of the circuit simulation", self.connect)
        add(QLabel("Z0"))
        self.z0 = spin(5.0, 200.0, 1, 1.0, " ohm", 50.0, width=84)
        self.bend_style = add(QComboBox())
        self.bend_style.addItems(list(RT.STYLES))
        self.bend_style.setToolTip("Bends of the lines Connect lays: circular (radius 3 line widths) or 50 % mitered")
        btn("Match Phase", "Give the selected routes the same insertion phase at f0: the shorter ones get a meander",
            self.match_phase)
        add(QLabel("f0"))
        self.f0 = spin(0.001, 1000.0, 3, 0.1, " GHz", 1.0)

        lay.addWidget(bar)
        st = QHBoxLayout()
        st.setContentsMargins(0, 0, 0, 0)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setStyleSheet(theme.css(f"color: {MUTED}; padding: 2px 8px;"))
        st.addWidget(self.status, 1)
        self.cursor_label = QLabel()
        self.cursor_label.setStyleSheet(theme.css(f"color: {MUTED}; padding: 2px 8px;"))
        self.cursor_label.setToolTip("Position of the mouse on the board")
        st.addWidget(self.cursor_label)
        lay.addLayout(st)
        self.view = BoardView(self)
        lay.addWidget(self.view, 1)
        self.scene.selectionChanged.connect(self._sync_selection)
        self._sync_selection()

    @property
    def des(self):
        return self.doc.design

    # ---- loading and storing -------------------------------------------------------------------------------
    def rebuild(self) -> None:
        if getattr(self.des, "kind", "3d") != "circuit" or self._storing:
            return
        self.loading = True
        self.scene.clear()
        self.items.clear()
        self._group, self._group_pins, self._grip = {}, None, None
        self._rats = []
        self._track_preview = None
        self.parts, self.nodes, notes = BD.board_parts(self.doc.project, self.des)
        saved = BD.load(self.des)
        if saved is None:
            self.board, more = BD.auto_place(self.doc.project, self.des)
        else:
            self.board, more = BD.complete(self.doc.project, self.des, saved)
        self.notes = list(dict.fromkeys(notes + more))
        for name, bp in self.parts.items():
            pl = self.board.placements.get(name, BD.Placement())
            it = PartItem(self, bp, pl.mirror)
            it.setPos(to_scene(pl.x, pl.y))
            it.setRotation(-pl.rot)
            it.set_locked(pl.locked)
            self.scene.addItem(it)
            self.items[name] = it
        for i, tr in enumerate(self.board.tracks):
            self.scene.addItem(TrackItem(i, tr))
        self._route_tips()
        o = self.board.opts
        if "z0" in o:
            self.z0.setValue(float(o["z0"]))
        if o.get("style") in RT.STYLES:
            self.bend_style.setCurrentText(o["style"])
        try:
            f0 = float(o["f0"]) if "f0" in o else RT.analysis_frequency(self.doc.project, self.des)
            self.f0.setValue(f0 / 1e9)
        except (TypeError, ValueError):
            pass
        for i, r in enumerate(self.board.routes):
            self.scene.addItem(RouteItem(i, r, BD.route_ok(self.parts, self.board, r), self._tips.get(i, "")))
        self.loading = False
        self.refresh()
        self._sync_selection()

    def _route_tips(self) -> None:
        self._tips = {}
        try:
            _, sub = RT.substrate(self.doc.project, self.des)
        except RT.RouteError:
            sub = None
        f0 = float(self.board.opts.get("f0", 0) or 0) or None
        for i, r in enumerate(self.board.routes):
            t = (f"Route {i + 1}: {r.a[0]} pin {r.a[1] + 1} to {r.b[0]} pin {r.b[1] + 1}, {r.z0:g} ohm, "
                 f"W {r.w:.4g} mm, length {RT.length(r):.4g} mm")
            if sub is not None and f0:
                try:
                    t += f", phase {RT.phase(r, sub, f0):.2f} deg at {f0 / 1e9:g} GHz"
                except Exception:  # noqa: BLE001
                    pass
            if r.group:
                t += f", phase group {r.group}" + (f" ({r.offset:+g} deg)" if r.offset else "")
            if not BD.route_ok(self.parts, self.board, r):
                t += ". A part moved: delete it and Connect again"
            self._tips[i] = t

    def _collect(self) -> BD.Board:
        b = BD.Board({n: it.placement() for n, it in self.items.items()}, list(self.board.tracks),
                     list(self.board.routes), dict(self.board.opts))
        return b

    def store(self) -> None:
        """The placement as it is now into the circuit design (one undo step)."""
        self.doc.checkpoint()
        self.board = self._collect()
        BD.store(self.des, self.board)
        self._storing = True            # the scene already shows it: no rebuild from the change signal
        try:
            self.doc.commit("circuit", geometry=False)
        finally:
            self._storing = False

    # ---- moving --------------------------------------------------------------------------------------------
    def snap_part(self, item: PartItem, x: float, y: float) -> tuple[float, float]:
        """A pin of the moved part within SNAP_MM of a pin of the same net on another part snaps onto it."""
        bp = item.bp
        pl = item.placement()
        ns = self.nodes.get(bp.name, [])
        best = None
        others = BD.anchors(self.parts, self._collect_except(bp.name), self.nodes)
        for k, pin in list(enumerate(bp.pins)) + list(bp.extra):
            if k >= len(ns) or ns[k] == 0:
                continue
            px, py = pl.turn((pin.x, pin.y))
            for name, ox, oy in others.get(ns[k], []):
                dx, dy = ox - (x + px), oy - (y + py)
                dd = math.hypot(dx, dy)
                if dd < SNAP_MM and (best is None or dd < best[0]):
                    best = (dd, dx, dy)
        if best:
            return x + best[1], y + best[2]
        return x, y

    def drag_start(self) -> None:
        """The mouse was pressed: several selected parts will move as one group."""
        sel = [it for it in self.selected_parts() if not it.locked]
        self._group = {it: to_board(it.pos()) for it in sel} if len(sel) > 1 else {}
        self._group_pins = None

    def snap_group(self, item: PartItem, x: float, y: float) -> tuple[float, float] | None:
        """The place of a part that is dragged with others: all of them move by the same distance (on the grid, or so
        that a pin of the group meets a pin of its net outside it), so their places to each other stay. None when no
        group is dragged."""
        if item not in self._group:
            return None
        if self._group_pins is None:
            mine, names = [], {it.bp.name for it in self._group}
            for it, (px, py) in self._group.items():
                ns, pl = self.nodes.get(it.bp.name, []), it.placement()
                for k, pin in list(enumerate(it.bp.pins)) + list(it.bp.extra):
                    if k < len(ns) and ns[k] != 0:
                        q = pl.turn((pin.x, pin.y))
                        mine.append((ns[k], px + q[0], py + q[1]))
            others = BD.anchors(self.parts, self._collect(), self.nodes)
            self._group_pins = [(ox - px, oy - py) for net, px, py in mine for name, ox, oy in others.get(net, [])
                                if name not in names]
        x0, y0 = self._group[item]
        dx, dy = snap_mm(x - x0), snap_mm(y - y0)
        near = min(self._group_pins, key=lambda q: math.hypot(q[0] - dx, q[1] - dy), default=None)
        if near is not None and math.hypot(near[0] - dx, near[1] - dy) < SNAP_MM:
            dx, dy = near
        return x0 + dx, y0 + dy

    # ---- the grips at the ends of a selected line -----------------------------------------------------------
    def grip_part(self) -> PartItem | None:
        """The line that shows grips: the only selected part, not locked."""
        sel = self.selected_parts()
        return sel[0] if len(sel) == 1 and not sel[0].locked and BE.line_ends(sel[0].bp) else None

    def grip_at(self, p: QPointF) -> tuple[PartItem, int] | None:
        """The line and its end whose grip is at the scene point p."""
        it = self.grip_part()
        if it is None or self.track_mode:
            return None
        r = (GRIP_PX + 2) / max(1e-9, self.view.transform().m11())
        pl = it.placement()
        for end, x, y in BE.line_ends(it.bp):
            q = to_scene(*pl.world((x, y)))
            if max(abs(q.x() - p.x()), abs(q.y() - p.y())) <= r:
                return it, end
        return None

    def grip_press(self, p: QPointF) -> bool:
        hit = self.grip_at(p)
        if hit is None:
            return False
        it, end = hit
        pl, ln = it.placement(), BE.line_ends(it.bp)[-1][1]
        name = it.bp.name
        # pins of the same net at this end, straight ahead of the line: the end snaps to them
        ns = self.nodes.get(name, [])
        stops = []
        if end < len(it.bp.pins) and end < len(ns):
            u = pl.turn((1.0, 0.0))
            for other, ox, oy in BD.anchors(self.parts, self._collect_except(name), self.nodes).get(ns[end], []):
                along = (ox - pl.x) * u[0] + (oy - pl.y) * u[1]
                if abs((oy - pl.y) * u[0] - (ox - pl.x) * u[1]) <= BE.ALIGN_TOL:
                    stops.append(along if end == 1 else ln - along)
        self._grip = {"it": it, "end": end, "pl": pl, "len": ln, "new": ln, "stops": stops, "preview": None, "from": p}
        return True

    def grip_move(self, p: QPointF) -> bool:
        g = self._grip
        if g is None:
            return False
        if g["preview"] is None and (p - g["from"]).manhattanLength() * self.view.transform().m11() <= CLICK_PX:
            return True                   # still a click
        pl, ln = g["pl"], g["len"]
        u, (x, y) = pl.turn((1.0, 0.0)), to_board(p)
        along = (x - pl.x) * u[0] + (y - pl.y) * u[1]
        new = max(snap_mm(along if g["end"] == 1 else ln - along), BE.MIN_LENGTH)
        near = min(g["stops"], key=lambda v: abs(v - new), default=None)
        if near is not None and abs(near - new) < SNAP_MM and near >= BE.MIN_LENGTH:
            new = near
        g["new"] = new
        w = BD.bbox(g["it"].bp.copper[0].pts)[3]
        a, b = (0.0, new) if g["end"] == 1 else (ln - new, ln)
        path = QPainterPath()
        path.addPolygon(QPolygonF([to_scene(*pl.world(q)) for q in ((a, -w), (b, -w), (b, w), (a, w))]))
        path.closeSubpath()
        if g["preview"] is None:
            g["preview"] = QGraphicsPathItem()
            g["preview"].setZValue(20)
            g["preview"].setPen(QPen(QColor("white"), 0))
            self.scene.addItem(g["preview"])
        g["preview"].setPath(path)
        self.status.setText(f"{g['it'].bp.name}: L = {new:.4g} mm ({new - ln:+.4g} mm)")
        return True

    def grip_cancel(self) -> None:
        g, self._grip = self._grip, None
        if g is not None and g["preview"] is not None:
            self.scene.removeItem(g["preview"])

    def grip_release(self) -> bool:
        g = self._grip
        if g is None:
            return False
        self.grip_cancel()
        if abs(g["new"] - g["len"]) > 1e-9:
            self._schematic_edit("Length", lambda b: BE.resize_line(self.doc.project, self.des, b, g["it"].bp.name,
                                                                    g["end"], g["new"]))
        return True

    def _collect_except(self, name: str) -> BD.Board:
        return BD.Board({n: it.placement() for n, it in self.items.items() if n != name}, list(self.board.tracks),
                        list(self.board.routes), dict(self.board.opts))

    def parts_at(self, p: QPointF) -> list[PartItem]:
        """The parts under a scene point, topmost first."""
        return [it for it in self.scene.items(p) if isinstance(it, PartItem)]

    def pick_below(self, under: list[PartItem]) -> None:
        """Select the part below the clicked one (by size, the largest wraps round to the smallest)."""
        order = sorted(under, key=lambda it: -it.base_z)
        nxt = order[(order.index(under[0]) + 1) % len(order)]
        self.scene.clearSelection()
        nxt.setSelected(True)
        nxt.lift()

    # ---- arrange: align, properties, extend, insert a bend ------------------------------------------------
    def edit_selected(self) -> None:
        sel = [it for it in self.selected_parts() if not it.bp.name.startswith("~")]
        if len(sel) != 1:
            self.status.setText("Properties: select one part")
            return
        self.editRequested.emit(sel[0].bp.name)

    def _arrange(self, what: str, fn) -> None:
        """Change the placement of the selected parts (one undo step); fn(board, names) returns the parts that moved
        and notes."""
        names = [it.bp.name for it in self.selected_parts()]
        b = self._collect()
        b.routes = copy.deepcopy(b.routes)
        try:
            moved, notes = fn(b, names)
        except BE.EditError as e:
            self.status.setText(f"{what}: {e}")
            return
        self._apply(b, [], what)
        self._reselect(names)
        self.status.setText(f"{what}: " + " · ".join([f"{len(moved)} part(s) moved", *notes]))

    def flip_selected(self, axis: str) -> None:
        self._arrange("Flip", lambda b, names: BE.flip(self.parts, b, names, axis))

    def move_selected(self, dx: float, dy: float) -> None:
        self._arrange("Move", lambda b, names: (BE.move_by(self.parts, b, names, dx, dy), []))

    def ask_move(self) -> None:
        """Move the selected parts by a typed distance."""
        if not self.selected_parts():
            self.status.setText("Move: select the parts first")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Move by X, Y")
        form = QFormLayout(dlg)
        boxes = []
        for axis in ("X", "Y"):
            sb = QDoubleSpinBox()
            sb.setRange(-10000.0, 10000.0)
            sb.setDecimals(3)
            sb.setSingleStep(GRID_MM)
            sb.setSuffix(" mm")
            form.addRow(axis, sb)
            boxes.append(sb)
        boxes[0].selectAll()
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if dlg.exec() == QDialog.Accepted and any(sb.value() for sb in boxes):
            self.move_selected(boxes[0].value(), boxes[1].value())

    def _fill_align(self, menu: QMenu, keys: bool = False) -> QMenu:
        """The alignments as entries of a menu; keys: with the letter that picks each while the menu is open."""
        for i, mode in enumerate(BE.ALIGN_MODES):
            if i in (5, 10):
                menu.addSeparator()
            a = menu.addAction(ALIGN_TEXT[mode] if keys else mode, lambda md=mode: self.align_selected(md))
            a.setData(mode)
        return menu

    def _align_enabled(self, menu: QMenu | None = None) -> None:
        """Entries that need more parts than are selected are greyed out."""
        n = len(self.selected_parts())
        for a in (menu or self.align_menu).actions():
            if a.data():
                a.setEnabled(n >= (3 if a.data().startswith("Distribute") else 2))

    def align_popup(self) -> None:
        """The Align menu at the mouse pointer (key A)."""
        if len(self.selected_parts()) < 2:
            self.status.setText("Align: select two or more parts (Distribute: three)")
            return
        view = self.view.viewport()
        at = QCursor.pos()
        if not view.rect().contains(view.mapFromGlobal(at)):
            at = view.mapToGlobal(view.rect().center())
        self.align_menu.popup(at)

    def align_selected(self, mode: str) -> None:
        b = self._collect()
        try:
            moved = BE.align(self.parts, b, [it.bp.name for it in self.selected_parts()], mode)
        except BE.EditError as e:
            self.status.setText(f"Align: {e}")
            return
        names = [it.bp.name for it in self.selected_parts()]
        if moved:
            self._apply(b, [], "Align")
            self._reselect(names)
            self.status.setText(f"Align {mode}: {len(moved)} part(s) moved")

    def _schematic_edit(self, what: str, fn) -> list[str] | None:
        """A change of the schematic and the board together (one undo step); fn(board) does it and returns notes."""
        names = [it.bp.name for it in self.selected_parts()]
        self.doc.checkpoint()
        b = self._collect()
        try:
            notes = fn(b)
        except BE.EditError as e:
            self.doc.discard_last()
            self.rebuild()
            self.status.setText(f"{what}: {e}")
            return None
        BD.store(self.des, b)
        self.doc.commit("circuit", geometry=False)
        self.rebuild()
        self._reselect(names)
        self.status.setText(f"{what}: " + " · ".join(notes[:3]))
        return notes

    def _reselect(self, names) -> None:
        for n in names:
            if n in self.items:
                self.items[n].setSelected(True)

    def extend_selected(self) -> None:
        lines = [it for it in self.selected_parts() if it.bp.type == "MLIN"]
        if len(lines) != 1:
            self.status.setText("Extend Line: select one microstrip line")
            return
        name = lines[0].bp.name
        self._schematic_edit("Extend Line",
                             lambda b: BE.extend_line(self.doc.project, self.des, b, name)[1])

    def insert_bend(self, name: str, at: float, turn: str, kind: str, radius: float | None = None) -> None:
        self._schematic_edit("Insert Bend",
                             lambda b: BE.insert_bend(self.doc.project, self.des, b, name, at, turn, kind, radius))

    def ask_round_bend(self, name: str, at: float, turn: str) -> None:
        """A rounded bend: asks for its radius first."""
        pins = self.parts[name].pins
        w, ln = pins[0].w, pins[1].x
        rmax = BE.round_limit(w, ln, at)
        if rmax > w / 2:
            radius, ok = QInputDialog.getDouble(
                self, "Rounded Bend", f"Radius of the centre line (mm), at most {rmax:.4g} mm here:",
                BE.round_radius(w, ln, at), 0.0, 1e4, 3)
            if not ok:
                return
        else:
            radius = None                   # no room: insert_bend says what is missing
        self.insert_bend(name, at, turn, "Round", radius)

    def moved(self) -> None:
        self._dirty = True
        self.refresh()
        self._sync_selection()

    def release(self) -> None:
        self._group, self._group_pins = {}, None
        if self._dirty:
            self._dirty = False
            self.store()

    def selected_parts(self) -> list[PartItem]:
        return [it for it in self.scene.selectedItems() if isinstance(it, PartItem)]

    def rotate_selected(self) -> None:
        sel = [it for it in self.selected_parts() if not it.locked]
        if not sel:
            if self.selected_parts():
                self.status.setText("Rotate: the selected parts are locked (L unlocks them)")
            return
        for it in sel:
            it.setRotation(it.rotation() - 90)
        self.store()
        self.refresh()
        self._sync_selection()

    def toggle_lock(self) -> None:
        """Lock the selected parts, or unlock them if all of them are locked."""
        sel = self.selected_parts()
        if not sel:
            self.status.setText("Lock: select the parts to lock first")
            return
        on = not all(it.locked for it in sel)
        for it in sel:
            it.set_locked(on)
        self.store()
        self._sync_selection()

    # ---- the position of the selected part ----------------------------------------------------------------
    def _sync_selection(self) -> None:
        """Position fields and the Lock button follow the selection: one part shows its X, Y and rotation."""
        if not hasattr(self, "pos_x"):
            return
        sel = self.selected_parts()
        one = sel[0] if len(sel) == 1 else None
        for w in (self.pos_x, self.pos_y, self.pos_rot):
            w.blockSignals(True)
        if one is not None:
            pl = one.placement()
            self.pos_x.setValue(pl.x)
            self.pos_y.setValue(pl.y)
            self.pos_rot.setCurrentIndex(round(pl.rot / 90.0) % 4)
        for w in (self.pos_x, self.pos_y, self.pos_rot):
            w.setEnabled(one is not None and not one.locked)
            w.blockSignals(False)
        tip = ("Select one part to see and type its position" if one is None else
               f"{one.bp.name} is locked (L unlocks it)" if one.locked else "")
        for w in (self.pos_x, self.pos_y, self.pos_rot):
            w.setStatusTip(tip)
        self.lock_btn.setText("Unlock (L)" if sel and all(it.locked for it in sel) else "Lock (L)")
        self.lock_btn.setEnabled(bool(sel))
        self.props_btn.setEnabled(one is not None and not one.bp.name.startswith("~"))
        self.align_btn.setEnabled(len(sel) >= 2)
        for w in (self.flip_btn, self.move_btn):
            w.setEnabled(any(not it.locked for it in sel))
        self.extend_btn.setEnabled(one is not None and one.bp.type == "MLIN" and not one.locked)
        if not self.loading:
            self.componentsSelected.emit([it.bp.name for it in sel])

    def _position_edited(self) -> None:
        """X, Y or rotation typed in: the part goes exactly there (no grid, no snapping)."""
        sel = self.selected_parts()
        if len(sel) != 1 or sel[0].locked:
            return
        it = sel[0]
        pl = it.placement()
        x, y, rot = round(self.pos_x.value(), 6), round(self.pos_y.value(), 6), 90.0 * self.pos_rot.currentIndex()
        if abs(x - pl.x) < 1e-9 and abs(y - pl.y) < 1e-9 and abs((rot - pl.rot) % 360) < 1e-9:
            return
        self.loading = True               # no snapping: the typed value is the position
        try:
            it.setPos(to_scene(x, y))
            it.setRotation(-rot)
        finally:
            self.loading = False
        self.store()
        self.refresh()

    def show_cursor(self, p: QPointF) -> None:
        x, y = to_board(p)
        self.cursor_label.setText(f"x {x:.2f}  y {y:.2f} mm")

    def context_menu(self, pos, at: QPointF | None = None, part: PartItem | None = None) -> None:
        sel = self.selected_parts()
        m = QMenu(self)
        if part is not None and part.bp.type == "MLIN" and not part.locked and at is not None:
            pin0 = part.placement().world((0.0, 0.0))
            d = BD.rot_pt((1.0, 0.0), part.placement().rot)
            x, y = to_board(at)
            s = round(((x - pin0[0]) * d[0] + (y - pin0[1]) * d[1]) / GRID_MM) * GRID_MM
            ins = m.addMenu(f"Insert Bend at {s:.4g} mm")
            for turn in ("Left", "Right"):
                ins.addAction(f"Rounded bend, turning {turn.lower()}...",
                              lambda t=turn, n=part.bp.name, s=s: self.ask_round_bend(n, s, t))
            for kind in ("Miter", "Corner"):
                for turn in ("Left", "Right"):
                    ins.addAction(f"{'Mitered bend' if kind == 'Miter' else 'Corner'}, turning {turn.lower()}",
                                  lambda k=kind, t=turn, n=part.bp.name, s=s: self.insert_bend(n, s, t, k))
            m.addAction("Extend Line", self.extend_selected)
            m.addSeparator()
        if len(sel) == 1 and not sel[0].bp.name.startswith("~"):
            m.addAction("Properties...", self.edit_selected)
        if len(sel) >= 2:
            self._align_enabled(self._fill_align(m.addMenu("Align (A)")))
        if sel:
            free = not all(it.locked for it in sel)
            m.addAction("Rotate (R)", self.rotate_selected).setEnabled(free)
            m.addAction("Flip Left to Right (X)", lambda: self.flip_selected("X")).setEnabled(free)
            m.addAction("Flip Top to Bottom (Y)", lambda: self.flip_selected("Y")).setEnabled(free)
            m.addAction("Move by X, Y... (M)", self.ask_move).setEnabled(free)
            m.addAction("Unlock (L)" if all(it.locked for it in sel) else "Lock (L)", self.toggle_lock)
            m.addSeparator()
        if any(isinstance(it, (TrackItem, RouteItem)) for it in self.scene.selectedItems()):
            m.addAction("Delete (Del)", self.delete_selected)
            m.addSeparator()
        m.addAction("Fit", self.fit_all)
        m.exec(pos)

    def delete_selected(self) -> None:
        tracks = sorted((it.index for it in self.scene.selectedItems() if isinstance(it, TrackItem)), reverse=True)
        routes = sorted((it.index for it in self.scene.selectedItems() if isinstance(it, RouteItem)), reverse=True)
        if not tracks and not routes:
            return
        for i in tracks:
            del self.board.tracks[i]
        for i in routes:
            del self.board.routes[i]
        self.store()
        self.rebuild()

    # ---- automatic connections -----------------------------------------------------------------------------
    def connect(self) -> None:
        only = {it.bp.name for it in self.scene.selectedItems() if isinstance(it, PartItem)} or None
        try:
            b, warnings = RT.connect(self.doc.project, self.des, self._collect(), self.z0.value(),
                                     self.bend_style.currentText(), only, f=self.f0.value() * 1e9)
        except RT.RouteError as e:
            self.status.setText(f"Connect: {e}")
            return
        self._apply(b, warnings, "Connect")

    def match_phase(self) -> None:
        idx = sorted(it.index for it in self.scene.selectedItems() if isinstance(it, RouteItem))
        if len(idx) < 2:
            self.status.setText("Match Phase: select two or more routes (click, Ctrl+click)")
            return
        offsets = self._ask_offsets(idx)
        if offsets is None:
            return
        try:
            b, warnings, ph = RT.match_phase(self.doc.project, self.des, self._collect(), idx, self.f0.value() * 1e9,
                                             offsets)
        except RT.RouteError as e:
            self.status.setText(f"Match Phase: {e}")
            return
        warnings = [", ".join(f"Route {i + 1}: {v:.2f} deg" for i, v in sorted(ph.items()))] + warnings
        self._apply(b, warnings, "Match Phase")

    def _ask_offsets(self, idx: list[int]) -> dict[int, float] | None:
        """The phase of each selected route relative to the group, in degrees (0 for all: equal phase)."""
        dlg = QDialog(self)
        dlg.setWindowTitle("Match Phase")
        form = QFormLayout(dlg)
        form.addRow(QLabel(f"Insertion phase at {self.f0.value():g} GHz relative to the group\n"
                           "(0 for all routes: equal phase; +90 deg: this route lags 90 deg more)"))
        boxes = {}
        for i in idx:
            r = self.board.routes[i]
            sb = QDoubleSpinBox()
            sb.setRange(-3600.0, 3600.0)
            sb.setDecimals(1)
            sb.setSuffix(" deg")
            sb.setValue(r.offset or 0.0)
            form.addRow(f"Route {i + 1} ({r.a[0]} to {r.b[0]})", sb)
            boxes[i] = sb
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if dlg.exec() != QDialog.Accepted:
            return None
        return {i: sb.value() for i, sb in boxes.items()}

    def edit_bend(self, p: QPointF) -> bool:
        """Double-click on a bend of a route: its radius, or a miter for a 90 degree bend."""
        x, y = to_board(p)
        hit = None
        for it in self.scene.items(p):
            if isinstance(it, RouteItem):
                r = self.board.routes[it.index]
                i = RT.corner_at(r, (x, y))
                if i is not None:
                    hit = (it.index, i)
                    break
        if hit is None:
            for k, r in enumerate(self.board.routes):     # near a bend, not on its copper (inside an arc)
                i = RT.corner_at(r, (x, y))
                if i is not None:
                    hit = (k, i)
                    break
        if hit is None:
            return False
        k, i = hit
        r = self.board.routes[k]
        ang = RT.corner_angle(r, i)
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Bend {i + 1} of Route {k + 1}")
        form = QFormLayout(dlg)
        form.addRow(QLabel(f"{ang:.0f} degree bend, line width {r.w:.4g} mm"))
        rad = QDoubleSpinBox()
        rad.setRange(0.0, 100.0)
        rad.setDecimals(3)
        rad.setSuffix(" mm")
        rad.setValue(r.radii[i] if i < len(r.radii) and r.radii[i] > 0 else RT.RADIUS_W * r.w)
        rad.setToolTip("Radius of the centre line; made smaller where the straight pieces leave less room")
        form.addRow("Radius", rad)
        miter = QCheckBox("Mitered (50 %) instead of a circular bend")
        miter.setEnabled(abs(ang - 90) < 1e-3)
        miter.setChecked(i < len(r.radii) and r.radii[i] <= 0)
        miter.toggled.connect(lambda on: rad.setEnabled(not on))
        rad.setEnabled(not miter.isChecked())
        form.addRow(miter)
        every = QCheckBox("All bends of this route")
        form.addRow(every)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if dlg.exec() != QDialog.Accepted:
            return True
        b = self._collect()
        r = b.routes[k]
        corners = list(range(len(r.pts) - 2)) if every.isChecked() else [i]
        warnings = RT.set_bend(r, corners, 0.0 if miter.isChecked() else rad.value())
        self._apply(b, warnings, "Bend")
        return True

    def _apply(self, b: BD.Board, warnings: list[str], what: str) -> None:
        self.doc.checkpoint()
        BD.store(self.des, b)
        self._storing = True
        try:
            self.doc.commit("circuit", geometry=False)
        finally:
            self._storing = False
        self.rebuild()
        if warnings:
            self.status.setText(f"{what}: " + " · ".join(warnings[:4]))

    def auto_place(self) -> None:
        keep = {n: it.placement() for n, it in self.items.items() if it.locked}
        if QMessageBox.question(self, "Auto Place", "Place all parts again as the schematic is drawn?\n\n"
                                "The placement so far is replaced and the tracks are deleted"
                                + (f"; the {len(keep)} locked part(s) stay where they are." if keep else ".")
                                + " Undo (Ctrl+Z) brings it back.") != QMessageBox.Yes:
            return
        self.doc.checkpoint()
        b, _ = BD.auto_place(self.doc.project, self.des)
        b.placements.update(keep)
        b.tracks = []
        BD.store(self.des, b)
        self.doc.commit("circuit", geometry=False)      # rebuilds through the change signal
        self.rebuild()
        self.fit_all()

    # ---- ratsnest, overlaps, status ------------------------------------------------------------------------
    def refresh(self) -> None:
        for r in self._rats:
            self.scene.removeItem(r)
        self._rats = []
        b = self._collect()
        rats = BD.ratsnest(self.parts, b, self.nodes)
        for _net, a, c in rats:
            path = QPainterPath(to_scene(*a))
            path.lineTo(to_scene(*c))
            it = QGraphicsPathItem(path)
            it.setPen(QPen(RATS, 0, Qt.DashLine))
            it.setZValue(10)
            self.scene.addItem(it)
            self._rats.append(it)
        bad = {n for pair in BD.overlaps(self.parts, b, self.nodes) for n in pair}
        for n, it in self.items.items():
            if it.bad != (n in bad):
                it.bad = n in bad
                it.update()
        msg = [f"{len(rats)} connection(s) missing (dashed)" if rats else "All connections made"]
        if bad:
            msg.append(f"copper of different nets on each other: {', '.join(sorted(bad))}")
        msg += self.notes[:3]
        self.status.setText(" · ".join(msg))

    def fit_all(self) -> None:
        r = self.scene.itemsBoundingRect()
        if r.isValid():
            self.view.fitInView(r.adjusted(-S, -S, S, S), Qt.KeepAspectRatio)

    # ---- tracks --------------------------------------------------------------------------------------------
    def toggle_track(self) -> None:
        self.track_mode = self.track_btn.isChecked()
        self.view.setDragMode(QGraphicsView.NoDrag if self.track_mode else QGraphicsView.RubberBandDrag)
        if not self.track_mode:
            self.track_cancel()

    def _snap_track(self, p: QPointF) -> tuple[float, float]:
        x, y = to_board(p)
        x, y = snap_mm(x), snap_mm(y)
        # onto a pin nearby
        best = None
        for pts in BD.anchors(self.parts, self._collect(), self.nodes).values():
            for _n, ox, oy in pts:
                dd = math.hypot(ox - x, oy - y)
                if dd < SNAP_MM and (best is None or dd < best[0]):
                    best = (dd, ox, oy)
        if best:
            x, y = best[1], best[2]
        if self._track_pts:            # horizontal or vertical from the last corner
            lx, ly = self._track_pts[-1]
            if abs(x - lx) >= abs(y - ly):
                y = ly
            else:
                x = lx
        return x, y

    def track_press(self, p: QPointF, button) -> bool:
        if not self.track_mode:
            return False
        if button == Qt.RightButton:
            self.track_finish()
            return True
        self._track_pts.append(self._snap_track(p))
        return True

    def track_move(self, p: QPointF) -> None:
        if not self.track_mode or not self._track_pts:
            return
        pts = self._track_pts + [self._snap_track(p)]
        path = QPainterPath(to_scene(*pts[0]))
        for q in pts[1:]:
            path.lineTo(to_scene(*q))
        if self._track_preview is None:
            self._track_preview = QGraphicsPathItem()
            self._track_preview.setZValue(20)
            self.scene.addItem(self._track_preview)
        self._track_preview.setPen(QPen(COPPER_SEL, self.track_w.value() * S, Qt.SolidLine, Qt.SquareCap,
                                        Qt.MiterJoin))
        self._track_preview.setPath(path)

    def track_finish(self) -> bool:
        if not self.track_mode:
            return False
        pts = [q for i, q in enumerate(self._track_pts) if i == 0 or q != self._track_pts[i - 1]]
        self.track_cancel()
        if len(pts) >= 2:
            self.board = self._collect()
            self.board.tracks.append(BD.Track(pts, self.track_w.value()))
            self.store()
            self.rebuild()
        return True

    def track_cancel(self) -> None:
        self._track_pts = []
        if self._track_preview is not None:
            self.scene.removeItem(self._track_preview)
            self._track_preview = None
