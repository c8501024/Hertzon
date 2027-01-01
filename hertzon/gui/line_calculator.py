"""Tools > Transmission Line Calculator: a calculator for microstrip, coupled microstrip, stripline, coplanar
waveguide (with and without ground), coaxial line, rectangular waveguide and SIW (hertzon.model.line_calc).

The line types are listed with a small picture of their cross-section; the chosen one is drawn large with its
dimensions, in proportion to the values entered (within readable limits), and the dimension of the field being
edited is marked. The formulas are live; "Simulate with FEM" solves the cross-section of a planar line, also with a
solder mask, in the background and shows its values beside theirs. Synthesis finds the chosen dimension for a wanted
impedance (or cutoff frequency of the guides) and the length for a wanted electrical length. Nothing is written into
the project; the dialog stays open beside the main window."""
from __future__ import annotations

import math
import threading
import time

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import theme
from ..model import line_calc as LC
from ..model.expr import Evaluator
from .theme import GOLD, GOLD_BG, INK, LINE, MUTED, NAVY, WINDOW

WARN = "#9a5a00"
WARN_BG = "#fdf1dc"
SUBSTRATE = QColor("#dfe8d2")          # laminate, light green
SUBSTRATE_EDGE = QColor("#a9bd92")
FILL_AIR = QColor("#eef3fa")           # air filled guide
COPPER = QColor("#c27c3a")
COPPER_EDGE = QColor("#8f5420")
MASK = QColor("#8fc7a0")               # solder mask
MASK_EDGE = QColor("#4f9166")
DIM = QColor("#4a5468")

TARGET_LABELS = {"Z0": ("Z0", "50ohm"), "Z0e": ("Z0e", "70ohm"), "Z0o": ("Z0o", "36ohm"), "fc": ("fc (TE10)", "7GHz")}

# which values show as large tiles; the rest of the results go to the table below them
TILES = {
    "Coupled microstrip": (("Z0e", "Z0 even", "ohm"), ("Z0o", "Z0 odd", "ohm"), ("Zdiff", "Z diff", "ohm"),
                           ("k", "Coupling", "dB")),
    "Rectangular waveguide": (("fc", "fc TE10", "Hz"), ("Z0", "Z TE", "ohm"), ("lambda_g", "λg", "m"),
                              ("alpha", "Loss", "dB/mm")),
    "SIW": (("fc", "fc TE10", "Hz"), ("W_eff", "W eff", "m"), ("lambda_g", "λg", "m"), ("alpha", "Loss", "dB/mm")),
}
DEFAULT_TILES = (("Z0", "Z0", "ohm"), ("eeff", "ε eff", ""), ("lambda_g", "λg", "m"), ("alpha", "Loss", "dB/mm"))
IN_TILES = {"Z0", "Effective permittivity", "Guided wavelength", "Loss", "Even mode Z0e", "Odd mode Z0o",
            "Differential 2 Z0o", "Coupling", "TE10 cutoff", "Wave impedance Z_TE", "Effective width W_eff"}


def _substrates() -> list[tuple[str, str, str]]:
    """(name, permittivity, loss tangent) of the dielectrics of the material library."""
    from ..model import materials as M
    out = []
    for m in M.SYSTEM_BY_NAME.values():
        try:
            if float(m.conductivity) == 0 and not m.pec and float(m.permittivity) > 1.0001:
                out.append((m.name, m.permittivity, m.loss_tangent))
        except ValueError:
            continue
    return out


# ---- drawing of the cross-sections --------------------------------------------------------------------------
def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


class Sketch:
    """Draws one line type into a rectangle: material, metal and (with labels) the dimension lines."""

    def __init__(self, p: QPainter, rect: QRectF, labels: bool = True, highlight: str = ""):
        self.p, self.r, self.labels, self.hl = p, rect, labels, highlight
        self.font = QFont(p.font())
        self.font.setPointSizeF(9.5)
        p.setRenderHint(QPainter.Antialiasing)

    # primitives
    def box(self, x, y, w, h, fill: QColor, edge: QColor) -> None:
        self.p.setPen(QPen(edge, 1.0))
        self.p.setBrush(QBrush(fill))
        self.p.drawRect(QRectF(x, y, w, h))

    def metal(self, x, y, w, h) -> None:
        self.box(x, y, w, max(h, 1.5), COPPER, COPPER_EDGE)

    def _pen(self, key: str) -> QPen:
        on = bool(key) and key == self.hl
        return QPen(QColor(GOLD) if on else DIM, 2.0 if on else 1.0)

    def _arrow(self, tip: QPointF, dx: float, dy: float, pen: QPen) -> None:
        n = math.hypot(dx, dy) or 1
        ux, uy = dx / n, dy / n
        s = 6.0
        pts = [tip, QPointF(tip.x() - s * ux + 3 * uy, tip.y() - s * uy - 3 * ux),
               QPointF(tip.x() - s * ux - 3 * uy, tip.y() - s * uy + 3 * ux)]
        self.p.setBrush(pen.color())
        self.p.setPen(Qt.NoPen)
        self.p.drawPolygon(QPolygonF(pts))

    def _text(self, x, y, text: str, key: str, align=Qt.AlignCenter) -> None:
        on = bool(key) and key == self.hl
        f = QFont(self.font)
        f.setBold(on)
        f.setItalic(not on)
        self.p.setFont(f)
        rect = QRectF(x - 60, y - 10, 120, 20)
        if align == Qt.AlignLeft:
            rect = QRectF(x, y - 10, 120, 20)
        elif align == Qt.AlignRight:
            rect = QRectF(x - 120, y - 10, 120, 20)
        if on:
            tw = self.p.fontMetrics().horizontalAdvance(text) + 10
            cx = {Qt.AlignLeft: x + tw / 2 - 5, Qt.AlignRight: x - tw / 2 + 5}.get(align, x)
            self.p.setPen(Qt.NoPen)
            self.p.setBrush(QColor(GOLD_BG))
            self.p.drawRoundedRect(QRectF(cx - tw / 2, y - 9, tw, 18), 4, 4)
        self.p.setPen(QColor(INK) if on else DIM)
        self.p.drawText(rect, align | Qt.AlignVCenter, text)

    def dim_h(self, x1, x2, y, ext_from: float | None, text: str, key: str, below: bool = False) -> None:
        if not self.labels:
            return
        pen = self._pen(key)
        if ext_from is not None:
            self.p.setPen(QPen(pen.color(), 0.8, Qt.DashLine))
            self.p.drawLine(QPointF(x1, ext_from), QPointF(x1, y))
            self.p.drawLine(QPointF(x2, ext_from), QPointF(x2, y))
        self.p.setPen(pen)
        if x2 - x1 >= 16:
            self.p.drawLine(QPointF(x1, y), QPointF(x2, y))
            self._arrow(QPointF(x1, y), -1, 0, pen)
            self._arrow(QPointF(x2, y), 1, 0, pen)
        else:                                       # narrow: arrows from outside
            self.p.drawLine(QPointF(x1 - 14, y), QPointF(x2 + 14, y))
            self._arrow(QPointF(x1, y), 1, 0, pen)
            self._arrow(QPointF(x2, y), -1, 0, pen)
        self._text((x1 + x2) / 2, y + (13 if below else -12), text, key)

    def dim_v(self, x, y1, y2, ext_from: float | None, text: str, key: str, left: bool = True,
              text_y: float | None = None) -> None:
        if not self.labels:
            return
        pen = self._pen(key)
        if ext_from is not None:
            self.p.setPen(QPen(pen.color(), 0.8, Qt.DashLine))
            self.p.drawLine(QPointF(ext_from, y1), QPointF(x, y1))
            self.p.drawLine(QPointF(ext_from, y2), QPointF(x, y2))
        self.p.setPen(pen)
        if y2 - y1 >= 16:
            self.p.drawLine(QPointF(x, y1), QPointF(x, y2))
            self._arrow(QPointF(x, y1), 0, -1, pen)
            self._arrow(QPointF(x, y2), 0, 1, pen)
        else:
            self.p.drawLine(QPointF(x, y1 - 14), QPointF(x, y2 + 14))
            self._arrow(QPointF(x, y1), 0, 1, pen)
            self._arrow(QPointF(x, y2), 0, -1, pen)
        y = (y1 + y2) / 2 if text_y is None else text_y
        if left:
            self._text(x - 7, y, text, key, Qt.AlignRight)
        else:
            self._text(x + 7, y, text, key, Qt.AlignLeft)

    def label(self, x, y, text: str, key: str = "") -> None:
        if self.labels:
            self._text(x, y, text, key)

    # line types
    def draw(self, kind: str, v: dict[str, float]) -> None:
        getattr(self, "_" + {"Microstrip": "ms", "Coupled microstrip": "cms", "Stripline": "sl",
                             "Coplanar waveguide": "cpw", "Grounded coplanar waveguide": "gcpw",
                             "Coaxial line": "coax", "Rectangular waveguide": "wg", "SIW": "siw"}[kind])(v)

    def _frame(self, top_room: float = 0.32, bottom_room: float = 0.16):
        r = self.r
        m = 0.13 * r.width() if self.labels else 0.04 * r.width()
        x0, x1 = r.left() + m, r.right() - m
        y_top = r.top() + (top_room * r.height() if self.labels else 0.30 * r.height())
        y_bot = r.bottom() - (bottom_room * r.height() if self.labels else 0.14 * r.height())
        return x0, x1, y_top, y_bot

    def _planar(self, v: dict, strips: list[tuple[float, float]], bottom_ground: bool = True,
                gnd_sides: tuple[float, float] | None = None):
        """Substrate of height H with metal on it; returns the pixel geometry for the dimensions."""
        x0, x1, y_top, y_bot = self._frame()
        hp = y_bot - y_top
        g = 5.0 if self.labels else 2.5
        t = _clamp(v.get("T", 0) / max(v.get("H", 1), 1e-12) * hp, 2.0, 9.0) if self.labels else 2.0
        self.box(x0, y_top, x1 - x0, hp, SUBSTRATE, SUBSTRATE_EDGE)
        if self.labels and v.get("Tm", 0) > 0:
            m = _clamp(v["Tm"] / v["H"] * hp, 3.0, 8.0)
            coat = QPainterPath()
            coat.addRect(QRectF(x0, y_top - m, x1 - x0, m))
            for a, b in [*strips, *([(x0, gnd_sides[0]), (gnd_sides[1], x1)] if gnd_sides else [])]:
                a, b = max(a - m, x0), min(b + m, x1)
                part = QPainterPath()
                part.addRect(QRectF(a, y_top - t - m, b - a, t + m))
                coat = coat.united(part)
            self.p.setPen(QPen(MASK_EDGE, 1.0))
            self.p.setBrush(QBrush(MASK))
            self.p.drawPath(coat.simplified())
            self._text(x0 + 4, y_top - t - m - 11, "solder mask", "Tm", Qt.AlignLeft)
        if bottom_ground:
            self.metal(x0, y_bot, x1 - x0, g)
        for a, b in strips:
            self.metal(a, y_top - t, b - a, t)
        if gnd_sides:
            self.metal(x0, y_top - t, gnd_sides[0] - x0, t)
            self.metal(gnd_sides[1], y_top - t, x1 - gnd_sides[1], t)
        return y_top, y_bot, t

    def _dim_t(self, v: dict, x: float, top: float, t: float, ext_from: float) -> None:
        """The metal thickness, its letter above the solder mask."""
        self.dim_v(x, top - t, top, ext_from, "T", "T", left=False, text_y=top - t - 14 if v.get("Tm", 0) > 0 else None)

    @staticmethod
    def _scale(x0: float, x1: float, hp: float, total: float, h: float) -> float:
        """Pixels per metre: the substrate height fills hp, unless the width does not fit then."""
        return min(hp / h, 0.62 * (x1 - x0) / max(total, 1e-12))

    def _ms(self, v):
        x0, x1, y_top, y_bot = self._frame()
        s = self._scale(x0, x1, y_bot - y_top, v["W"], v["H"])
        w = _clamp(v["W"] * s, 10, 0.62 * (x1 - x0))
        cx = (x0 + x1) / 2
        top, bot, t = self._planar(v, [(cx - w / 2, cx + w / 2)])
        self.dim_h(cx - w / 2, cx + w / 2, top - t - 16, top - t - 2, "W", "W")
        self.dim_v(x0 - 10, top, bot, x0, "H", "H")
        self._dim_t(v, cx + w / 2 + 22, top, t, cx + w / 2)
        self.label((x0 + cx - w / 2) / 2, (top + bot) / 2, "εr, tanδ", "Er")

    def _cms(self, v):
        x0, x1, y_top, y_bot = self._frame()
        s = self._scale(x0, x1, y_bot - y_top, 2 * v["W"] + v["S"], v["H"])
        w = _clamp(v["W"] * s, 10, 0.3 * (x1 - x0))
        gp = _clamp(v["S"] * s, 4, 0.3 * (x1 - x0))
        cx = (x0 + x1) / 2
        a, b = (cx - gp / 2 - w, cx - gp / 2), (cx + gp / 2, cx + gp / 2 + w)
        top, bot, t = self._planar(v, [a, b])
        self.dim_h(a[0], a[1], top - t - 16, top - t - 2, "W", "W")
        self.dim_h(a[1], b[0], top - t - 40, top - t - 2, "S", "S")
        self.dim_v(x0 - 10, top, bot, x0, "H", "H")
        self._dim_t(v, b[1] + 22, top, t, b[1])
        self.label((x0 + a[0]) / 2, (top + bot) / 2, "εr, tanδ", "Er")

    def _sl(self, v):
        x0, x1, y_top, y_bot = self._frame(0.24, 0.16)
        hp = y_bot - y_top
        s = self._scale(x0, x1, hp, v["W"], v["B"])
        w = _clamp(v["W"] * s, 10, 0.62 * (x1 - x0))
        t = _clamp(v["T"] * s, 2.0, 8.0) if self.labels else 2.0
        cx, cy = (x0 + x1) / 2, (y_top + y_bot) / 2
        g = 5.0 if self.labels else 2.5
        self.box(x0, y_top, x1 - x0, hp, SUBSTRATE, SUBSTRATE_EDGE)
        self.metal(x0, y_top - g, x1 - x0, g)
        self.metal(x0, y_bot, x1 - x0, g)
        self.metal(cx - w / 2, cy - t / 2, w, t)
        self.dim_h(cx - w / 2, cx + w / 2, cy - t / 2 - 14, cy - t / 2 - 2, "W", "W")
        self.dim_v(x0 - 10, y_top, y_bot, x0, "B", "B")
        self.dim_v(cx + w / 2 + 22, cy - t / 2, cy + t / 2, cx + w / 2, "T", "T", left=False)
        self.label((x0 + cx - w / 2) / 2, y_bot - 0.22 * hp, "εr, tanδ", "Er")

    def _cpw_common(self, v, backed: bool):
        x0, x1, y_top, y_bot = self._frame()
        s = self._scale(x0, x1, y_bot - y_top, v["W"] + 2 * v["S"], v["H"])
        w = _clamp(v["W"] * s, 10, 0.4 * (x1 - x0))
        gp = _clamp(v["S"] * s, 5, 0.2 * (x1 - x0))
        cx = (x0 + x1) / 2
        a, b = cx - w / 2, cx + w / 2
        top, bot, t = self._planar(v, [(a, b)], bottom_ground=backed, gnd_sides=(a - gp, b + gp))
        if backed:                                   # vias from the top grounds to the ground plane
            wv = 6.0 if self.labels else 2.0
            for xv in (x0 + 0.3 * (a - gp - x0), x1 - 0.3 * (x1 - b - gp)):
                self.metal(xv - wv / 2, top, wv, bot - top)
        self.dim_h(a, b, top - t - 16, top - t - 2, "W", "W")
        self.dim_h(b, b + gp, top - t - 40, top - t - 2, "S", "S")
        self.dim_v(x0 - 10, top, bot, x0, "H", "H")
        self._dim_t(v, b + gp + 24, top, t, b + gp + 8)
        self.label((a - gp + a) / 2 - 0.12 * (x1 - x0), (top + bot) / 2 + 4, "εr, tanδ", "Er")

    def _cpw(self, v):
        self._cpw_common(v, False)

    def _gcpw(self, v):
        self._cpw_common(v, True)

    def _coax(self, v):
        r = self.r
        cx, cy = r.center().x(), r.center().y() + (0.06 * r.height() if self.labels else 0)
        ro = 0.33 * min(r.width(), r.height()) if self.labels else 0.42 * min(r.width(), r.height())
        ri = _clamp(v["Di"] / max(v["Do"], 1e-12), 0.08, 0.85) * ro
        ring = 7.0 if self.labels else 2.5
        self.p.setPen(QPen(COPPER_EDGE, 1.0))
        self.p.setBrush(COPPER)
        self.p.drawEllipse(QPointF(cx, cy), ro + ring, ro + ring)
        self.p.setBrush(SUBSTRATE)
        self.p.setPen(QPen(SUBSTRATE_EDGE, 1.0))
        self.p.drawEllipse(QPointF(cx, cy), ro, ro)
        self.p.setBrush(COPPER)
        self.p.setPen(QPen(COPPER_EDGE, 1.0))
        self.p.drawEllipse(QPointF(cx, cy), ri, ri)
        self.dim_h(cx - ri, cx + ri, cy + ro + ring + 14, cy, "Di", "Di", below=True)
        self.dim_h(cx - ro, cx + ro, cy - ro - ring - 14, cy - ro * 0.4, "Do", "Do")
        self.label(cx + (ri + ro) / 2 * 0.72, cy + (ri + ro) / 2 * 0.72, "εr", "Er")

    def _wg(self, v):
        x0, x1, y_top, y_bot = self._frame(0.12, 0.2)
        if self.labels:
            x0, x1 = x0 + 0.08 * (x1 - x0), x1 - 0.08 * (x1 - x0)
        a, b = v["A"], v["Bw"]
        s = min((x1 - x0) / a, (y_bot - y_top) / b)
        w, h = a * s, b * s
        cx, cy = (x0 + x1) / 2, (y_top + y_bot) / 2
        g = 6.0 if self.labels else 2.5
        self.box(cx - w / 2 - g, cy - h / 2 - g, w + 2 * g, h + 2 * g, COPPER, COPPER_EDGE)
        filled = v.get("Er", 1) > 1.0001
        self.box(cx - w / 2, cy - h / 2, w, h, SUBSTRATE if filled else FILL_AIR,
                 SUBSTRATE_EDGE if filled else QColor("#b9c6d8"))
        if self.labels:                              # TE10: E across the narrow wall, strongest in the middle
            pen = QPen(QColor(NAVY), 1.4)
            for i in range(1, 10):
                x = cx - w / 2 + w * i / 10
                amp = math.sin(math.pi * i / 10) * 0.36 * h
                self.p.setPen(pen)
                self.p.drawLine(QPointF(x, cy + amp), QPointF(x, cy - amp))
                if amp > 4:
                    self._arrow(QPointF(x, cy - amp), 0, -1, pen)
            self.p.setPen(QColor(NAVY))
            self.p.setFont(self.font)
            self.p.drawText(QRectF(cx - w / 2 + 6, cy - h / 2 + 2, 120, 18), Qt.AlignLeft | Qt.AlignVCenter,
                            "E field, TE10")
        self.dim_h(cx - w / 2, cx + w / 2, cy + h / 2 + g + 14, cy + h / 2 + g + 2, "a", "A", below=True)
        self.dim_v(cx + w / 2 + g + 16, cy - h / 2, cy + h / 2, cx + w / 2 + g + 2, "b", "Bw", left=False)

    def _siw(self, v):
        r = self.r
        if not self.labels:                          # icon: top view only
            x0, x1 = r.left() + 2, r.right() - 2
            y0, y1 = r.top() + 0.18 * r.height(), r.bottom() - 0.18 * r.height()
            self.box(x0, y0, x1 - x0, y1 - y0, SUBSTRATE, SUBSTRATE_EDGE)
            self.p.setBrush(COPPER)
            self.p.setPen(Qt.NoPen)
            for i in range(6):
                x = x0 + (i + 0.5) * (x1 - x0) / 6
                for y in (y0 + 3.5, y1 - 3.5):
                    self.p.drawEllipse(QPointF(x, y), 2.2, 2.2)
            return
        # top view (left) and cross-section (right)
        left = QRectF(r.left(), r.top(), 0.58 * r.width(), r.height())
        right = QRectF(r.left() + 0.62 * r.width(), r.top(), 0.38 * r.width(), r.height())
        w_, d, pch = v["W"], v["D"], v["P"]
        x0, x1 = left.left() + 0.12 * left.width(), left.right() - 0.02 * left.width()
        y0, y1 = left.top() + 0.16 * left.height(), left.bottom() - 0.2 * left.height()
        # a sketch, not to scale along the line: about seven vias in view, the width W to scale across
        s = max((y1 - y0) / (w_ + 2.5 * pch), 1e-12)
        sx = (x1 - x0) / (7.0 * pch)
        cy = (y0 + y1) / 2
        ya, yb = cy - w_ * s / 2, cy + w_ * s / 2
        self.box(x0, y0, x1 - x0, y1 - y0, SUBSTRATE, SUBSTRATE_EDGE)
        self.p.save()
        self.p.setClipRect(QRectF(x0, y0, x1 - x0, y1 - y0))
        self.p.setBrush(QColor(194, 124, 58, 50))     # top metal between the via rows (translucent)
        self.p.setPen(Qt.NoPen)
        self.p.drawRect(QRectF(x0, ya, x1 - x0, yb - ya))
        step = pch * sx
        rv = _clamp(d * sx / 2, 2.5, 0.45 * step)
        xs = [x0 + 0.5 * step + i * step for i in range(8)]
        self.p.setBrush(COPPER)
        self.p.setPen(QPen(COPPER_EDGE, 1.0))
        for x in xs:
            for y in (ya, yb):
                self.p.drawEllipse(QPointF(x, y), rv, rv)
        aeff = LC.siw_width(w_, d, pch) * s
        self.p.setPen(QPen(QColor(NAVY), 1.0, Qt.DashLine))
        self.p.drawLine(QPointF(x0, cy - aeff / 2), QPointF(x1, cy - aeff / 2))
        self.p.drawLine(QPointF(x0, cy + aeff / 2), QPointF(x1, cy + aeff / 2))
        self.p.restore()
        self.dim_v(x0 - 10, ya, yb, x0, "W", "W")
        self.dim_h(xs[1], xs[2], ya - rv - 12, ya - rv, "p", "P")
        self.dim_h(xs[4] - rv, xs[4] + rv, ya - rv - 12, ya - rv, "d", "D")
        self.p.setPen(QColor(NAVY))
        self.p.setFont(self.font)
        self.p.drawText(QRectF(x0 + 8, cy - 10, x1 - x0 - 16, 20), Qt.AlignCenter, "W eff (dashed)")
        f = QFont(self.font)
        f.setBold(True)
        self.p.setFont(f)
        self.p.setPen(QColor(MUTED))
        self.p.drawText(QRectF(left.left(), left.bottom() - 16, left.width(), 18), Qt.AlignCenter, "Top view")
        self.p.drawText(QRectF(right.left(), right.bottom() - 16, right.width(), 18), Qt.AlignCenter,
                        "Cross-section")
        # cross-section: substrate between two metal layers, the via rows as walls
        cx0, cx1 = right.left() + 0.22 * right.width(), right.right() - 0.06 * right.width()
        hh = _clamp(v["H"] / max(w_, 1e-12) * (cx1 - cx0), 12, 0.45 * right.height())
        cy0 = right.center().y() - hh / 2
        self.box(cx0, cy0, cx1 - cx0, hh, SUBSTRATE, SUBSTRATE_EDGE)
        self.metal(cx0, cy0 - 4, cx1 - cx0, 4)
        self.metal(cx0, cy0 + hh, cx1 - cx0, 4)
        wv = _clamp(d / max(w_, 1e-12) * (cx1 - cx0), 3, 12)
        self.metal(cx0, cy0, wv, hh)
        self.metal(cx1 - wv, cy0, wv, hh)
        self.dim_v(cx0 - 10, cy0, cy0 + hh, cx0, "H", "H")
        self.dim_h(cx0 + wv / 2, cx1 - wv / 2, cy0 + hh + 22, cy0 + hh + 5, "W", "W", below=True)
        self.label((cx0 + cx1) / 2, cy0 - 18, "εr", "Er")


class SketchView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.kind, self.values, self.highlight = "Microstrip", {}, ""
        self.setMinimumHeight(190)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def show_line(self, kind: str, values: dict, highlight: str = "") -> None:
        self.kind, self.values, self.highlight = kind, values, highlight
        self.update()

    def paintEvent(self, _e) -> None:
        p = theme.painter(QPainter(self))
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(LINE), 1))
        p.setBrush(QColor("#ffffff"))
        p.drawRoundedRect(r, 8, 8)
        if self.values:
            try:
                Sketch(p, r.adjusted(16, 16, -16, -16), True, self.highlight).draw(self.kind, self.values)
            except (KeyError, ValueError, ZeroDivisionError, IndexError):
                pass
        p.end()


def type_icon(kind: str, size: QSize | None = None) -> QIcon:
    size = size or QSize(56, 36)
    v = LC.defaults(kind, Evaluator(model_unit="mm"))
    pm = QPixmap(size * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    Sketch(p, QRectF(0, 0, size.width(), size.height()), False).draw(kind, v)
    p.end()
    return QIcon(pm)


# ---- the dialog -------------------------------------------------------------------------------------------
STYLE = f"""
QDialog {{ background: {WINDOW}; }}
QListWidget#Types {{ background: #ffffff; border: 1px solid {LINE}; border-radius: 8px; padding: 6px; outline: 0; }}
QListWidget#Types::item {{ padding: 6px 4px; border-radius: 6px; color: {INK}; }}
QListWidget#Types::item:selected {{ background: {GOLD_BG}; color: {INK}; }}
QListWidget#Types::item:hover:!selected {{ background: #f3f4f7; }}
QFrame#Card {{ background: #ffffff; border: 1px solid {LINE}; border-radius: 8px; }}
QFrame#Tile {{ background: {WINDOW}; border: none; border-radius: 6px; }}
QLabel#Title {{ color: {INK}; font-size: 17px; font-weight: 600; }}
QLabel#Note {{ color: {MUTED}; }}
QLabel#Section {{ color: {MUTED}; font-weight: 600; padding-top: 4px; }}
QLabel#TileName {{ color: {MUTED}; }}
QLabel#TileValue {{ color: {INK}; font-size: 19px; font-weight: 600; }}
QLabel#TileSim {{ color: {NAVY}; }}
QLabel#Key {{ color: {MUTED}; }}
QLabel#Warn {{ color: {WARN}; background: {WARN_BG}; border: 1px solid #f0d3a0; border-radius: 6px;
    padding: 6px 8px; }}
QLabel#Msg {{ color: {MUTED}; }}
QLineEdit {{ background: #ffffff; border: 1px solid #d3d7de; border-radius: 5px; padding: 4px 6px; }}
QLineEdit:focus {{ border: 1px solid {GOLD}; }}
QComboBox {{ background: #ffffff; border: 1px solid #d3d7de; border-radius: 5px; padding: 3px 6px; }}
QPushButton {{ background: #ffffff; border: 1px solid #d3d7de; border-radius: 5px; padding: 5px 12px; }}
QPushButton:hover {{ border-color: {GOLD}; }}
QPushButton#Primary {{ background: {GOLD}; color: #ffffff; border: 1px solid {GOLD}; font-weight: 600; }}
QPushButton#Primary:hover {{ background: #b8862a; }}
"""


class Column(QWidget):
    """A column that is never lower than its contents. Wrapped texts, which get higher the narrower they are, do not
    count in the smallest size of a window: two messages at once would squeeze the values above them."""

    def event(self, e) -> bool:
        if e.type() in (QEvent.LayoutRequest, QEvent.Resize) and self.layout():
            self.setMinimumHeight(max(self.layout().minimumHeightForWidth(self.width()), 0))
        return super().event(e)


def _card() -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("Card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(14, 10, 14, 12)
    lay.setSpacing(8)
    return f, lay


def _label(text: str, name: str) -> QLabel:
    lb = QLabel(text)
    lb.setObjectName(name)
    return lb


def _fmt(value, unit: str) -> tuple[str, str]:
    """(number, unit) of a tile."""
    if value is None or not math.isfinite(value):
        return "–", ""
    if unit == "Hz":
        return (f"{value / 1e9:.4g}", "GHz") if value >= 1e9 else (f"{value / 1e6:.4g}", "MHz")
    if unit == "m":
        return (f"{value * 1e3:.4g}", "mm") if value >= 1e-3 else (f"{value * 1e6:.4g}", "µm")
    if unit == "dB/mm":
        return f"{value * LC.NP_TO_DB / 1000:.3g}", "dB/mm"
    if unit == "dB":
        return f"{20 * math.log10(max(value, 1e-12)):.2f}", "dB"
    if unit == "ohm":
        return f"{value:.2f}", "Ω"
    return f"{value:.4f}", ""


def _deviation(value: float, base: float, unit: str) -> str:
    """How far value is from base: in percent, or in dB."""
    if not base or not math.isfinite(value) or not math.isfinite(base):
        return ""
    if unit == "dB":
        text, zero = f"{20 * math.log10(max(value, 1e-12) / max(base, 1e-12)):+.2f} dB", "0.00 dB"
    else:
        text, zero = f"{100 * (value / base - 1):+.1f} %", "0.0 %"
    return zero if text[1:] == zero else text


class Choice(QComboBox):
    """A choice among the inputs, read and set like a text field."""

    def __init__(self, choices, text: str):
        super().__init__()
        self.addItems(choices)
        self.setText(text)
        self.textChanged = self.currentTextChanged

    def text(self) -> str:
        return self.currentText()

    def setText(self, text: str) -> None:
        self.setCurrentText(text)


class LineCalculatorDialog(QDialog):
    simulated = Signal(object, object, str)      # from the thread of a simulation: job, values of the modes, error

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Transmission Line Calculator")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setStyleSheet(theme.css(STYLE))
        self.ev = Evaluator(model_unit="mm")
        self.texts: dict[str, dict[str, str]] = {}           # the entries of each line type while the dialog lives
        self.fields: dict[str, QLineEdit] = {}
        self.targets: dict[str, QLineEdit] = {}
        self.result = None                  # of the formulas
        self.simulation = None              # of the simulation, None: not simulated with these values
        self._solved: dict[tuple, tuple] = {}
        self._job: dict | None = None       # the simulation that runs
        self._compare = False               # show the simulated values where there are any
        self._current = ""
        self._focus = ""

        root = QHBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)

        # line types with their pictures
        self.types = QListWidget()
        self.types.setObjectName("Types")
        self.types.setIconSize(QSize(56, 36))
        self.types.setFixedWidth(300)
        for kind in LC.TYPES:
            it = QListWidgetItem(type_icon(kind), kind)
            it.setSizeHint(QSize(270, 48))
            self.types.addItem(it)
        root.addWidget(self.types)

        column = Column()
        main = QVBoxLayout(column)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(10)
        self.title = _label("", "Title")
        self.note = _label("", "Note")
        self.note.setWordWrap(True)
        main.addWidget(self.title)
        main.addWidget(self.note)
        self.sketch = SketchView()
        main.addWidget(self.sketch, 3)

        cols = QHBoxLayout()
        cols.setSpacing(10)
        in_card, in_lay = _card()
        self.inputs = QGridLayout()
        self.inputs.setHorizontalSpacing(10)
        self.inputs.setVerticalSpacing(5)
        in_lay.addLayout(self.inputs)
        in_lay.addStretch(1)
        cols.addWidget(in_card, 1)
        res_card, res_lay = _card()
        head = QHBoxLayout()
        head.addWidget(_label("Results", "Section"))
        head.addStretch(1)
        self.calculate = QPushButton("Calculate")
        self.calculate.setToolTip("The values of the formulas (they also follow every change of the inputs)")
        self.calculate.clicked.connect(self._calculate)
        self.simulate = QPushButton("Simulate with FEM")
        self.simulate.setObjectName("Primary")
        self.simulate.clicked.connect(self._simulate)
        head.addWidget(self.calculate)
        head.addWidget(self.simulate)
        res_lay.addLayout(head)
        self.tiles = QGridLayout()
        self.tiles.setSpacing(8)
        res_lay.addLayout(self.tiles)
        self.table = QGridLayout()
        self.table.setHorizontalSpacing(12)
        self.table.setVerticalSpacing(3)
        res_lay.addLayout(self.table)
        self.sim_msg = _label("", "Msg")
        self.sim_msg.setWordWrap(True)
        self.sim_msg.hide()
        res_lay.addWidget(self.sim_msg)
        self.warn = _label("", "Warn")
        self.warn.setWordWrap(True)
        self.warn.hide()
        res_lay.addWidget(self.warn)
        res_lay.addStretch(1)
        cols.addWidget(res_card, 1)
        main.addLayout(cols, 4)

        syn_card, syn_lay = _card()
        syn_lay.addWidget(_label("Synthesis", "Section"))
        self.syn = QHBoxLayout()
        self.syn.setSpacing(8)
        syn_lay.addLayout(self.syn)
        self.syn_msg = _label("", "Msg")
        syn_lay.addWidget(self.syn_msg)
        main.addWidget(syn_card)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        bottom.addWidget(close)
        main.addLayout(bottom)
        root.addWidget(column, 1)

        self.freq = QLineEdit("10GHz")
        self.length = QLineEdit("10mm")
        self.length.setToolTip("Physical length of the line: its electrical length, loss and delay are shown")
        self.freq.textChanged.connect(self._analyze)
        self.length.textChanged.connect(self._analyze)
        self.deg = QLineEdit("90deg")
        self.deg.returnPressed.connect(self._length)
        self.mask: dict[str, QLineEdit] = {}                 # the solder mask, the same for all line types
        for p in LC.MASK:
            e = self.mask[p.key] = QLineEdit(p.default)
            e.setToolTip(p.tip + ". For the simulation: the formulas have no solder mask")
            e.textChanged.connect(self._analyze)
        self.simulated.connect(self._simulated)
        self._clock = QTimer(self)
        self._clock.setInterval(500)
        self._clock.timeout.connect(self._tick)

        self.types.currentTextChanged.connect(self._set_kind)
        self.types.setCurrentRow(0)
        self.resize(1100, 780)

    # ---- the entries of a line type ------------------------------------------------------------------------
    @staticmethod
    def _clear(layout, keep=()) -> None:
        while layout.count():
            it = layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()                  # at once; deleteLater only runs in the next event loop turn
                w.setParent(None)
                if w not in keep:
                    w.deleteLater()
            elif it.layout() is not None:
                LineCalculatorDialog._clear(it.layout(), keep)

    def set_kind(self, kind: str) -> None:
        self.types.setCurrentRow(list(LC.TYPES).index(kind))

    def _set_kind(self, kind: str) -> None:
        if not kind:
            return
        if self._current:
            self.texts[self._current] = {k: e.text() for k, e in self.fields.items()} | \
                {"_t_" + k: e.text() for k, e in self.targets.items()} | {"_deg": self.deg.text()}
        self._current = kind
        t = LC.TYPES[kind]
        saved = self.texts.get(kind, {})
        self.title.setText(kind)
        self.note.setText(t.note)

        # inputs: geometry, material, frequency and length
        self._clear(self.inputs, keep=(self.freq, self.length, *self.mask.values()))
        self.fields = {}
        row = 0
        mat_keys = {"Er", "TanD", "Cond", *(p.key for p in LC.ROUGH)}
        self._rough_fields = []              # (roughness model, field) of the values of one model
        for title, params in (("Geometry", [p for p in t.params if p.key not in mat_keys]),
                              ("Material", [p for p in t.params if p.key in mat_keys])):
            self.inputs.addWidget(_label(title, "Section"), row, 0, 1, 2)
            row += 1
            if title == "Material" and t.substrate:
                lib = QComboBox()
                lib.addItem("Pick from the material library…", None)
                for name, er, tand in _substrates():
                    lib.addItem(name, (er, tand))
                lib.currentIndexChanged.connect(lambda _i, c=lib: self._from_library(c))
                self.inputs.addWidget(lib, row, 0, 1, 2)
                row += 1
            for p in params:
                e = Choice(p.choices, saved.get(p.key, p.default)) if p.kind == "choice" else \
                    QLineEdit(saved.get(p.key, p.default))
                e.setToolTip(p.tip or "A value with its unit (mm, um, mil ...); without a unit: mm")
                e.textChanged.connect(self._analyze)
                e.installEventFilter(self)
                e.setProperty("dim", p.key)
                self.fields[p.key] = e
                if p.model:                  # in the row of the roughness model: the window does not grow
                    rough.addWidget(e, 2 if p.key == "SurfaceRatio" else 3)
                    self._rough_fields.append((p.model, e))
                    continue
                name = _label(p.label, "Key")
                self.inputs.addWidget(name, row, 0)
                if p.kind == "choice":
                    self._rough_name = name
                    rough = QHBoxLayout()
                    rough.setSpacing(5)
                    rough.addWidget(e)
                    self.inputs.addLayout(rough, row, 1)
                else:
                    self.inputs.addWidget(e, row, 1)
                row += 1
        self.fields["RoughnessModel"].textChanged.connect(self._show_rough)
        self._show_rough()
        if self._takes_mask():
            fields = QHBoxLayout()
            fields.setSpacing(5)
            for (key, e), part in zip(self.mask.items(), (4, 3, 3)):
                e.setProperty("dim", key)
                fields.addWidget(e, part)
                e.show()
            self.inputs.addWidget(_label("Solder mask T, Er, tanδ", "Key"), row, 0)
            self.inputs.addLayout(fields, row, 1)
            row += 1
        self.inputs.addWidget(_label("Frequency and length", "Section"), row, 0, 1, 2)
        row += 1
        for lbl, e in (("Frequency", self.freq), ("Physical length", self.length)):
            self.inputs.addWidget(_label(lbl, "Key"), row, 0)
            self.inputs.addWidget(e, row, 1)
            e.show()
            row += 1
        self.inputs.setColumnStretch(1, 1)

        # synthesis bar
        self._clear(self.syn, keep=(self.deg,))
        self.targets = {}
        for k in t.targets:
            label, default = TARGET_LABELS[k]
            e = QLineEdit(saved.get("_t_" + k, default))
            e.setFixedWidth(84)
            e.returnPressed.connect(self._synthesize)
            self.targets[k] = e
            self.syn.addWidget(_label(label, "Key"))
            self.syn.addWidget(e)
        self.syn.addWidget(_label("by changing", "Key"))
        self.solve = QComboBox()
        self.solve.setToolTip("The dimension the synthesis changes; all other values are kept")
        if kind == "Coupled microstrip":
            self.solve.addItem("W and S", ("W", "S"))
        else:
            for k in t.solvable:
                self.solve.addItem(next(p.label for p in t.params if p.key == k), k)
        self.syn.addWidget(self.solve)
        go = QPushButton("Synthesize")
        go.setObjectName("Primary")
        go.clicked.connect(self._synthesize)
        self.syn.addWidget(go)
        self.syn.addSpacing(18)
        self.syn.addWidget(_label("Length of", "Key"))
        self.deg.setText(saved.get("_deg", self.deg.text() or "90deg"))
        self.deg.setFixedWidth(70)
        self.syn.addWidget(self.deg)
        self.deg.show()
        go_len = QPushButton("Set length")
        go_len.setToolTip("Sets the physical length to this electrical length at the frequency")
        go_len.clicked.connect(self._length)
        self.syn.addWidget(go_len)
        self.syn.addStretch(1)
        self.syn_msg.setText("")
        self.syn_msg.hide()
        self.simulate.setEnabled(bool(t.simulated))
        self.simulate.setToolTip(t.exact or "Solves the cross-section with the FEM mode solver at the frequency "
                                 "(about 5 to 30 seconds), with the metal thickness and the solder mask")
        for b in self.findChildren(QPushButton):            # Enter in a field calculates, and changes nothing
            b.setAutoDefault(b is self.calculate)
        self.calculate.setDefault(True)
        self._focus = ""
        self._analyze()

    def _show_rough(self, *_) -> None:
        """Only the values of the chosen roughness model. The window keeps its width: a field that is shown sets the
        smallest width at once, so those of the other model and the old results must not count any more by then."""
        model = self.fields["RoughnessModel"]
        chosen = model.text()
        two = chosen == LC.HURAY                                 # two values share the row with the model
        self._rough_name.setText("Roughness: radius, ratio" if two else "Surface roughness (RMS)")
        for of, e in self._rough_fields:
            if of != chosen:
                e.hide()
        model.setMinimumWidth(72 if two else 0)                  # the width of its text
        model.setMaximumWidth(72 if two else 16777215)           # Qt's "no limit"
        self.table.parentWidget().layout().activate()
        for of, e in self._rough_fields:
            if of == chosen:
                e.show()

    def eventFilter(self, obj, event):
        if isinstance(obj, QLineEdit) and event.type() in (QEvent.FocusIn, QEvent.FocusOut):
            self._focus = obj.property("dim") if event.type() == QEvent.FocusIn else ""
            self.sketch.show_line(self._current, self.sketch.values, self._focus)
        return super().eventFilter(obj, event)

    def _from_library(self, combo: QComboBox) -> None:
        d = combo.currentData()
        if d and "Er" in self.fields:
            self.fields["Er"].setText(str(d[0]))
            self.fields["TanD"].setText(str(d[1]))

    def _takes_mask(self) -> bool:
        """A line with its strip on top of the laminate."""
        t = LC.TYPES[self._current]
        return bool(t.simulated) and "H" in {p.key for p in t.params}

    # ---- values ------------------------------------------------------------------------------------------
    def values(self) -> dict[str, float]:
        out = {}
        for p in LC.used(self._current, {"RoughnessModel": self.fields["RoughnessModel"].text()}):
            txt = self.fields[p.key].text()
            if p.kind == "choice":
                out[p.key] = txt
                continue
            out[p.key] = self.ev.length(txt) if p.kind == "length" else self.ev.value(txt)
            if p.kind == "length" and (out[p.key] < 0 or out[p.key] == 0 and not p.zero):
                raise ValueError(f"{p.label} must {'not be negative' if p.zero else 'be positive'}")
        if out.get("Er", 1) < 1:
            raise ValueError("the permittivity must be at least 1")
        LC.roughness(out)                    # raises for values that make no sense
        return out

    def mask_values(self) -> dict[str, float] | None:
        """The solder mask, None without one."""
        if not self._takes_mask() or not self.mask["Tm"].text().strip():
            return None
        out = {p.key: self.ev.length(self.mask[p.key].text()) if p.kind == "length"
               else self.ev.value(self.mask[p.key].text()) for p in LC.MASK}
        if out["Tm"] < 0 or out["ErM"] < 1 or out["TanDM"] < 0:
            raise ValueError("Solder mask: the thickness and the loss tangent cannot be negative, the permittivity is "
                             "at least 1")
        return out if out["Tm"] > 0 else None

    def frequency(self) -> float:
        f = self.ev.freq(self.freq.text())
        if f <= 0:
            raise ValueError("the frequency must be positive")
        return f

    def _error(self, text: str) -> None:
        self.warn.setText(text)
        self.warn.show()

    def _analyze(self) -> None:
        if not self._current:
            return
        try:
            v, mask = self.values(), self.mask_values()
        except Exception as e:  # noqa: BLE001 (incomplete input while typing)
            self._error(str(e))
            return
        self.sketch.show_line(self._current, v | (mask or {}), self._focus)
        try:
            f = self.frequency()
            ln = max(self.ev.length(self.length.text()), 0.0) if self.length.text().strip() else 0.0
            r = LC.analyze(self._current, v, f, ln)
            key = self._key(v, mask, f)
            solved = self._solved.get(key) if self._compare else None
            sim = LC.analyze(self._current, v, f, ln, solved) if solved else None
        except Exception as e:  # noqa: BLE001
            self._error(str(e))
            return
        self.result, self.simulation = r, sim
        if self._job and self._job["key"] != key:
            self._stop()
        self._show(r, sim)
        if self._job is None:
            coat = f"{mask['Tm'] * 1e6:.4g} µm solder mask" if mask else ""
            if sim:
                self._sim_msg("Simulated" + (f" with {coat}" if coat else " without solder mask" if self._takes_mask()
                                             else "") + "; the conductor loss is from the formulas.")
            else:
                self._sim_msg(f"The formulas do not include the {coat}: simulate it with FEM." if coat else "")

    def _show(self, r: LC.Result, sim: LC.Result | None) -> None:
        """The values of the formulas and, where there are any, those of the simulation."""
        self._clear(self.tiles)
        for i, (key, name, unit) in enumerate(TILES.get(self._current, DEFAULT_TILES)):
            num, u = _fmt(r.values.get(key), unit)
            tile = QFrame()
            tile.setObjectName("Tile")
            tl = QVBoxLayout(tile)
            tl.setContentsMargins(10, 6, 10, 6)
            tl.setSpacing(0)
            tl.addWidget(_label(name, "TileName"))
            val = _label(theme.css(f"{num} <span style='font-size:12px; font-weight:400; color:{MUTED}'>{u}</span>"),
                         "TileValue")
            val.setTextInteractionFlags(Qt.TextSelectableByMouse)
            tl.addWidget(val)
            if sim and key in sim.values:
                num, u = _fmt(sim.values[key], unit)
                val = _label(f"FEM {num} {u}  ({_deviation(sim.values[key], r.values[key], unit)})", "TileSim")
                val.setToolTip("Simulated value and its difference from the formula")
                val.setTextInteractionFlags(Qt.TextSelectableByMouse)
                tl.addWidget(val)
            self.tiles.addWidget(tile, i // 2, i % 2)
        self._clear(self.table)
        rows = [(label, text) for label, text in r.rows if label not in IN_TILES]
        if sim:
            self.table.addWidget(_label("Formulas", "Section"), 0, 1)
            self.table.addWidget(_label("FEM", "Section"), 0, 2)
        for row, (label, text) in enumerate(rows, 1):
            self.table.addWidget(_label(label, "Key"), row, 0)
            for col, value in enumerate([text] + ([dict(sim.rows).get(label, "")] if sim else []), 1):
                val = QLabel(value)
                val.setTextInteractionFlags(Qt.TextSelectableByMouse)
                self.table.addWidget(val, row, col)
        self.table.setColumnStretch(1, 1)
        self.table.setColumnStretch(2, 1 if sim else 0)
        self.warn.setText("\n".join(r.warnings))
        self.warn.setVisible(bool(r.warnings))

    # ---- the simulation ------------------------------------------------------------------------------------
    def _key(self, v: dict, mask: dict | None, f: float) -> tuple:
        """What a simulation depends on."""
        return (self._current, *v.values(), *(mask or {}).values(), f)

    def _sim_msg(self, text: str, error: bool = False) -> None:
        self.sim_msg.setStyleSheet(theme.css(f"color: {WARN if error else MUTED};"))
        self.sim_msg.setText(text)
        self.sim_msg.setVisible(bool(text))

    def _calculate(self) -> None:
        self._compare = False
        self._analyze()

    def _simulate(self) -> None:
        """Starts the simulation, or stops the one that runs."""
        if self._job:
            self._stop()
            self._analyze()
            return
        self._compare = True
        self._analyze()
        try:
            v, mask, f = self.values(), self.mask_values(), self.frequency()
        except Exception as e:  # noqa: BLE001
            self._error(str(e))
            return
        key = self._key(v, mask, f)
        if key in self._solved:
            return
        from .solve import solver_python
        job = {"key": key, "stop": threading.Event(), "start": time.monotonic()}
        self._job, kind, python = job, self._current, solver_python()

        def work() -> None:
            solved, error = None, ""
            try:
                solved = LC.simulate(kind, v, f, mask, python, job["stop"])
            except ValueError as e:
                error = f"No simulation: {e}."
            except Exception as e:  # noqa: BLE001 (shown in the dialog)
                error = f"The simulation failed: {str(e) or type(e).__name__}"
            try:
                self.simulated.emit(job, solved, error)
            except RuntimeError:            # the dialog is gone
                pass
        self.simulate.setText("Stop")
        threading.Thread(target=work, name="hertzon-line-simulation", daemon=True).start()
        self._clock.start()
        self._tick()

    def _tick(self) -> None:
        if self._job:
            self._sim_msg(f"Simulating the cross-section with FEM… {time.monotonic() - self._job['start']:.0f} s")

    def _stop(self) -> None:
        if self._job:
            self._job["stop"].set()
        self._job = None
        self._clock.stop()
        self.simulate.setText("Simulate with FEM")

    def _simulated(self, job: dict, solved, error: str) -> None:
        if solved:
            self._solved[job["key"]] = solved
        if job is not self._job:            # stopped meanwhile
            return
        self._stop()
        self._analyze()
        if error:
            self._sim_msg(error, True)

    def done(self, code: int) -> None:
        self._stop()
        super().done(code)

    def closeEvent(self, event) -> None:
        self._stop()
        super().closeEvent(event)

    def _set_length_text(self, e: QLineEdit, metres: float) -> None:
        e.setText(f"{metres * 1e3:.5g}mm")

    def _msg(self, text: str, error: bool = False) -> None:
        self.syn_msg.setStyleSheet(theme.css(f"color: {WARN if error else MUTED};"))
        self.syn_msg.setText(text)
        self.syn_msg.setVisible(bool(text))

    def _synthesize(self) -> None:
        try:
            v, f = self.values(), self.frequency()
            tg = {k: (self.ev.freq(e.text()) if k == "fc" else self.ev.value(e.text()))
                  for k, e in self.targets.items()}
            solve = self.solve.currentData()
            out = LC.synthesize(self._current, v, f, solve, tg)
        except Exception as e:  # noqa: BLE001
            self._msg(str(e), True)
            return
        keys = solve if isinstance(solve, tuple) else (solve,)
        for k in keys:
            self._set_length_text(self.fields[k], out[k])
        self._msg("Set " + ", ".join(f"{k} = {out[k] * 1e3:.5g} mm" for k in keys))

    def _length(self) -> None:
        try:
            deg = math.degrees(self.ev.angle(self.deg.text()))
            ln = LC.length_for(self._current, self.values(), self.frequency(), deg)
        except Exception as e:  # noqa: BLE001
            self._msg(str(e), True)
            return
        self._set_length_text(self.length, ln)
        self._msg(f"Length of {deg:g}°: {ln * 1e3:.5g} mm")
