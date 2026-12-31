"""Results > EMC Test: the standard, the measuring distance and how the board lies on the table, with a picture of the test site
that follows the choices. It makes an emission setup and its reports."""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QSizePolicy, QVBoxLayout, QWidget)

from ..model import schema
from ..solver import emission as EM
from . import theme

LYING = (("Flat on the table", "+Z"), ("Flat, turned over", "-Z"), ("Standing, +X up", "+X"), ("Standing, -X up", "-X"),
         ("Standing, +Y up", "+Y"), ("Standing, -Y up", "-Y"))
TURNS = (("Full turn (as in the standard)", ""), ("4 angles, every 90 deg", "90deg"), ("2 angles, 180 deg apart", "180deg"), ("1 angle", "360deg"))
OWN = "Own step"
STANDARDS = {
    "EN 55032 Class B": "EN 55032 / CISPR 32 Class B: multimedia equipment at home",
    "EN 55032 Class A": "EN 55032 / CISPR 32 Class A: multimedia equipment, commercial",
    "EN IEC 61000-6-3": "EN IEC 61000-6-3: generic, residential areas",
    "EN IEC 61000-6-4": "EN IEC 61000-6-4: generic, industrial areas",
    "EN 55011 Group 1 Class B": "EN 55011 / CISPR 11 Group 1 Class B: industrial, scientific, medical, residential",
    "EN 55011 Group 1 Class A": "EN 55011 / CISPR 11 Group 1 Class A, up to 20 kVA",
    "FCC Part 15 Class B": "FCC Part 15 Class B: digital devices, residential",
    "FCC Part 15 Class A": "FCC Part 15 Class A: digital devices, commercial",
    "None": "No limit line"}
REPORTS = (("Emission", "", "As in the test: horizontal and vertical against the limit"),
           ("Emission", "all", "All angles: the highest of every direction, nothing hidden"),
           ("Emission", "sources", "By source: what each of them radiates alone"),
           ("Emission Angle", "sources", "Over the turntable angle, with the measured angles marked"),
           ("Emission Pattern", "", "By direction: polar cuts with the limit"),
           ("Emission Table", "", "Table of the highest peaks, with the share of each source"))


def limit_text(props: dict, distance: float) -> str:
    """The limit line in words: '30 dBµV/m to 230 MHz, 37 to 1000 MHz'."""
    f = np.r_[np.linspace(30, 1000, 971), np.linspace(1010, 6000, 500)]
    v = EM.limit_line(props, distance, f * 1e6)
    parts = []
    for i in range(len(f)):
        if np.isfinite(v[i]) and (i + 1 == len(f) or not abs(v[i + 1] - v[i]) < 0.01):
            parts.append((f[i], v[i]))
    return ", ".join(f"{y:.3g} dBµV/m to {x:.0f} MHz" if x < 1000 else f"{y:.3g} dBµV/m to {x / 1000:.3g} GHz" for x, y in parts) or "none"


class SitePicture(QWidget):
    """The test site from the side and from above, not to scale."""

    def __init__(self, size=(60.0, 40.0, 1.6), parent=None):
        super().__init__(parent)
        self.extent = np.maximum(np.asarray(size, float), 1e-9)       # of the model along x, y and z
        self.props: dict = {}
        self.site = None
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(560, 430)

    def sizeHint(self) -> QSize:
        return QSize(640, 480)

    def show_site(self, props: dict, site) -> None:
        self.props, self.site = dict(props), site
        self.update()

    # ---- drawing
    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = lambda s: QColor(s)  # noqa: E731
        self.ink, self.red = c(theme.ink("#1f2937")), c(theme.ink("#c0392b"))
        self.soft = c(theme.ink("#6b7280"))
        p.fillRect(self.rect(), c(theme.paper("#ffffff")))
        if self.site is None:
            return
        w, h = self.width(), self.height()
        self._side(p, QRectF(0, 0, w, h * 0.55))
        self._above(p, QRectF(0, h * 0.55, w, h * 0.45))
        p.end()

    def _text(self, p, x: float, y: float, s: str, color=None, align=Qt.AlignLeft, bold=False) -> None:
        f = QFont(self.font())
        f.setBold(bold)
        p.setFont(f)
        p.setPen(color or self.ink)
        w = p.fontMetrics().horizontalAdvance(s)
        p.drawText(QPointF(x - (w / 2 if align == Qt.AlignHCenter else w if align == Qt.AlignRight else 0), y), s)

    def _arrow(self, p, a: QPointF, b: QPointF, both=True) -> None:
        p.drawLine(a, b)
        ang = math.atan2(b.y() - a.y(), b.x() - a.x())
        p.save()
        p.setBrush(p.pen().color())
        for q, t in ((b, ang), (a, ang + math.pi))[:2 if both else 1]:
            p.drawPolygon(QPolygonF([q, *(QPointF(q.x() - 8 * math.cos(t + d), q.y() - 8 * math.sin(t + d)) for d in (0.4, -0.4))]))
        p.restore()

    def _side(self, p, r: QRectF) -> None:
        s = self.site
        lh = p.fontMetrics().height()
        floor = r.bottom() - lh - 12
        self._text(p, 12, lh + 4, "From the side", bold=True)
        x0, x1 = r.left() + r.width() * 0.26, r.right() - r.width() * 0.2
        ground = s.ground
        top = max(float(s.scan[-1]), 2.0) if ground else 2.0
        m = (floor - r.top() - lh - 22) / (top + 0.5)                  # pixels per metre upwards
        table = s.height if ground else 0.8
        ty = floor - table * m
        # floor
        p.setPen(QPen(self.soft, 1))
        if ground:
            p.fillRect(QRectF(12, floor, r.width() - 24, 5), QColor(theme.line("#9ca3af")))
            self._text(p, 14, floor + 5 + lh, "Metal floor (reflects up to 1 GHz)", self.soft)
        else:
            self._text(p, 14, floor + 5 + lh, "Free space: no floor, no reflection", self.soft)
        # table on the turntable
        wood, dark = QColor("#c99b63"), QColor("#8a6236")
        wide = min(r.width() * 0.17, 130)
        if ground:
            p.setPen(QPen(dark, 1))
            p.setBrush(QColor(theme.line("#cbd5e1")))
            p.drawRect(QRectF(x0 - wide * 0.62, floor - 4, wide * 1.24, 5))
            p.setBrush(wood)
            for dx in (-0.42, 0.36):
                p.drawRect(QRectF(x0 + dx * wide, ty + 7, wide * 0.06, floor - 4 - ty - 7))
            p.drawRect(QRectF(x0 - wide / 2, ty, wide, 7))
        # the board as it lies, magnified
        e = np.abs(s.R.T) @ self.extent
        k = min(wide * 0.62 / e[0], r.height() * 0.24 / e[2], wide * 0.62 / max(self.extent))
        bw, bh = max(5.0, e[0] * k), max(5.0, e[2] * k)
        p.setPen(QPen(QColor("#14532d"), 1))
        p.setBrush(QColor("#2e8b57"))
        p.drawRect(QRectF(x0 - bw / 2, ty - bh, bw, bh))
        name = lambda v: ("+" if v[np.argmax(abs(v))] > 0 else "-") + "XYZ"[int(np.argmax(abs(v)))]  # noqa: E731
        p.setPen(QPen(self.ink, 1.4))
        ox = x0 - wide * 0.5 - 18
        self._arrow(p, QPointF(ox, ty - 2), QPointF(ox, ty - 34), False)
        self._text(p, ox - 6, ty - 22, name(s.R[:, 2]), align=Qt.AlignRight)
        # antenna
        mid = QPointF(x0, ty - bh / 2)
        low, high = (floor - float(s.scan[0]) * m, floor - float(s.scan[-1]) * m) if ground else (mid.y(), mid.y())
        ay = low + 0.35 * (high - low)
        if ground:
            p.setPen(QPen(self.soft, 3))
            p.drawLine(QPointF(x1 + 16, floor), QPointF(x1 + 16, r.top() + 14))
        p.setPen(QPen(self.soft, 1, Qt.DashLine))
        p.drawLine(QPointF(mid.x() + bw / 2 + 4, mid.y()), QPointF(x1 - 6, ay))
        if ground:
            hx = mid.x() + (x1 - mid.x()) * (floor - mid.y()) / ((floor - mid.y()) + (floor - ay))
            p.drawLine(QPointF(mid.x() + bw / 2, mid.y()), QPointF(hx, floor))
            p.drawLine(QPointF(hx, floor), QPointF(x1 - 6, ay))
        p.setPen(QPen(self.ink, 2))
        p.drawLine(QPointF(x1 - 4, ay), QPointF(x1 + 16, ay))
        for i in range(5):
            n = 7 + 4 * i
            p.drawLine(QPointF(x1 - 4 + 5 * i, ay - n / 1.4), QPointF(x1 - 4 + 5 * i, ay + n / 1.4))
        if ground:
            p.setPen(QPen(self.red, 1.4))
            ax = x1 + 32
            if low - high > 12:
                self._arrow(p, QPointF(ax, low), QPointF(ax, high))
            step = "" if self.props.get("HeightStep") in ("", None) else f", step {self.props['HeightStep']}"
            text = f"{s.scan[0]:.3g} to {s.scan[-1]:.3g} m" if len(s.scan) > 1 else f"{s.scan[0]:.3g} m"
            self._text(p, ax + 8, (low + high) / 2, text, self.red)
            if step:
                self._text(p, ax + 8, (low + high) / 2 + lh, step[2:], self.red)
            # height of the table
            hx = x0 - wide * 0.5 - 18
            p.setPen(QPen(self.red, 1.4))
            self._arrow(p, QPointF(hx, floor), QPointF(hx, ty + 3))
            self._text(p, hx - 6, (floor + ty) / 2 + lh / 3, f"{table:.3g} m", self.red, Qt.AlignRight)
        # distance
        dy = floor - 14
        p.setPen(QPen(self.red, 1.4))
        self._arrow(p, QPointF(x0, dy), QPointF(x1, dy))
        text = f"{s.distance:.4g} m"
        tw = p.fontMetrics().horizontalAdvance(text) + 12
        p.fillRect(QRectF((x0 + x1 - tw) / 2, dy - lh / 2, tw, lh), QColor(theme.paper("#ffffff")))
        self._text(p, (x0 + x1) / 2, dy + lh / 3, text, self.red, Qt.AlignHCenter, True)

    def _above(self, p, r: QRectF) -> None:
        s = self.site
        lh = p.fontMetrics().height()
        p.setPen(QPen(QColor(theme.line("#d1d5db")), 1))
        p.drawLine(QPointF(12, r.top()), QPointF(r.right() - 12, r.top()))
        self._text(p, 12, r.top() + lh + 4, "From above", bold=True)
        R = min(r.height() / 2 - lh - 8, r.width() * 0.17)
        c = QPointF(r.left() + r.width() * 0.26, r.top() + r.height() / 2 + 2)
        p.setPen(QPen(self.soft, 1))
        p.setBrush(QColor(theme.paper("#f1f5f9")))
        p.drawEllipse(c, R, R)
        # wooden table and the board on it, at 0 deg
        t = R * 0.62
        p.setPen(QPen(QColor("#8a6236"), 1))
        p.setBrush(QColor("#c99b63"))
        p.drawRect(QRectF(c.x() - t, c.y() - t * 0.7, 2 * t, 1.4 * t))
        e = np.abs(s.R.T) @ self.extent
        k = min(1.4 * t / e[0], 1.0 * t / e[1], 1.4 * t / max(self.extent))
        bw, bh = max(5.0, e[0] * k), max(5.0, e[1] * k)
        p.setPen(QPen(QColor("#14532d"), 1))
        p.setBrush(QColor("#2e8b57"))
        p.drawRect(QRectF(c.x() - bw / 2, c.y() - bh / 2, bw, bh))
        name = lambda v: ("+" if v[np.argmax(abs(v))] > 0 else "-") + "XYZ"[int(np.argmax(abs(v)))]  # noqa: E731
        self._text(p, c.x() + (t + R) / 2, c.y() + lh / 3, name(s.R[:, 0]), align=Qt.AlignHCenter)
        # the directions in which the antenna sees the board
        at = s.measured
        p.setPen(QPen(self.red, 3))
        if at is None:
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(c, R, R)
        for a in np.degrees(at) if at is not None and len(at) <= 72 else ():
            x, y = c.x() + R * math.cos(math.radians(a)), c.y() - R * math.sin(math.radians(a))
            p.setPen(QPen(self.red, 1, Qt.DotLine))
            p.drawLine(c, QPointF(x, y))
            p.setPen(Qt.NoPen)
            p.setBrush(self.red)
            p.drawEllipse(QPointF(x, y), 5, 5)
            if len(at) <= 8 and a > 1:
                self._text(p, x + (10 if math.cos(math.radians(a)) > -0.1 else -10), y + (-6 if math.sin(math.radians(a)) > 0.1 else lh * 0.9),
                           f"{a:.4g}°", self.red, Qt.AlignLeft if math.cos(math.radians(a)) > -0.1 else Qt.AlignRight)
        # antenna to the right
        ax = r.right() - r.width() * 0.2
        p.setPen(QPen(self.soft, 1, Qt.DashLine))
        p.drawLine(QPointF(c.x() + R + 8, c.y()), QPointF(ax - 6, c.y()))
        p.setPen(QPen(self.ink, 2))
        p.drawLine(QPointF(ax - 4, c.y()), QPointF(ax + 18, c.y()))
        for i in range(5):
            n = 7 + 4 * i
            p.drawLine(QPointF(ax - 4 + 5 * i, c.y() - n), QPointF(ax - 4 + 5 * i, c.y() + n))
        self._text(p, ax + 26, c.y() + lh / 3, "Antenna")
        x = c.x() + R + 26
        if at is None:
            self._text(p, x, r.top() + lh + 4, "The table turns once around: no angle is missed", self.red)
        else:
            self._text(p, x, r.top() + lh + 4, f"Measured only at {len(at)} angle{'s' if len(at) > 1 else ''} (red)", self.red)
        self._text(p, x, r.bottom() - 10, f"0°: the {name(s.R[:, 0])} side of the board faces the antenna", self.soft)


class EmcTestDialog(QDialog):
    """The choices of an EMC test. props: the settings of the emission setup; reports(): what to make."""

    def __init__(self, parent, doc, props: dict | None = None, new: bool = True):
        super().__init__(parent)
        self.setWindowTitle("EMC Test")
        self.doc = doc
        self.base = {p.name: p.default for p in schema.EMISSION} | dict(props or {})
        self.props = dict(self.base)
        lay = QHBoxLayout(self)
        left = QVBoxLayout()
        lay.addLayout(left)
        form = QFormLayout()
        left.addLayout(form)
        self.standard = QComboBox()
        for key, text in STANDARDS.items():
            self.standard.addItem(text, key)
        if self.base["Limit"] == "Custom":
            self.standard.addItem("Own limit line (Properties of the emission setup)", "Custom")
        self.standard.setCurrentIndex(max(0, self.standard.findData(self.base["Limit"])))
        form.addRow("Standard:", self.standard)
        self.distance = self._combo(("10m", "3m"), self.base["Distance"])
        form.addRow("Measuring distance:", self.distance)
        self.up = QComboBox()
        for text, key in LYING:
            self.up.addItem(text, key)
        self.up.setCurrentIndex(max(0, self.up.findData(self.base["Up"])))
        form.addRow("Board on the table:", self.up)
        self.table = QLineEdit(self.base["TableHeight"])
        form.addRow("Table height:", self.table)
        self.turn = QComboBox()
        for text, key in TURNS:
            self.turn.addItem(text, key)
        self.turn.addItem(OWN, OWN)
        i = self.turn.findData(self.base["AngleStep"])
        self.turn.setCurrentIndex(i if i >= 0 else self.turn.count() - 1)
        form.addRow("Turntable:", self.turn)
        self.step = QLineEdit(self.base["AngleStep"] if i < 0 else "45deg")
        form.addRow("Angle step:", self.step)
        self.first = QLineEdit(self.base["AngleStart"])
        form.addRow("First angle:", self.first)
        self.antenna = QComboBox()
        self.antenna.addItem("1 to 4 m (as in the standard)", ("1m", "4m", ""))
        self.antenna.addItem("Fixed at 1 m", ("1m", "1m", ""))
        self.antenna.addItem("1, 2, 3 and 4 m", ("1m", "4m", "1m"))
        now = (self.base["ScanStart"], self.base["ScanStop"], self.base["HeightStep"])
        if now not in [self.antenna.itemData(k) for k in range(3)]:
            self.antenna.addItem(f"{now[0]} to {now[1]}" + (f", step {now[2]}" if now[2] else ""), now)
        self.antenna.setCurrentIndex(next(k for k in range(self.antenna.count()) if tuple(self.antenna.itemData(k)) == now))
        form.addRow("Antenna height:", self.antenna)
        self.floor = QComboBox()
        self.floor.addItem("Metal floor (test site)", "Ground plane")
        self.floor.addItem("None: free space", "Free space")
        self.floor.setCurrentIndex(max(0, self.floor.findData(self.base["Site"])))
        form.addRow("Floor:", self.floor)
        self.limit = QLabel()
        self.limit.setWordWrap(True)
        left.addWidget(self.limit)
        self.boxes: list[tuple[QCheckBox, str, str]] = []
        from .emission_view import sources
        several = len(sources(doc.design)) > 1
        if new:
            group = QGroupBox("Reports to create")
            gl = QVBoxLayout(group)
            for kind, angles, text in REPORTS:
                b = QCheckBox(text)
                b.setChecked(several if (kind, angles) == ("Emission", "sources") else True)
                b.setEnabled(several or (kind, angles) != ("Emission", "sources"))
                gl.addWidget(b)
                self.boxes.append((b, kind, angles))
            left.addWidget(group)
        self.sweep = None
        from ..model.emission_sweep import has_sweep
        if doc.design.setups and not has_sweep(doc.design, doc.evaluator()):
            self.sweep = QCheckBox("Add a sweep from 30 MHz to 1 GHz with far fields")
            self.sweep.setChecked(True)
            left.addWidget(self.sweep)
        note = QLabel("Computed is the board alone. Cables and the enclosure are not included, so this is an estimate and no proof of "
                      "compliance. All angles stay available whatever is chosen here.")
        note.setWordWrap(True)
        note.setStyleSheet(theme.css("color:#6b7280"))
        left.addWidget(note)
        left.addStretch(1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        left.addWidget(self.buttons)
        try:
            b = np.asarray(doc.model_bbox(), float)
            size = b[3:] - b[:3]
        except Exception:  # noqa: BLE001 - an empty model
            size = (60.0, 40.0, 1.6)
        self.picture = SitePicture(size, self)
        lay.addWidget(self.picture, 1)
        self._form = form
        for w in (self.standard, self.distance, self.up, self.turn, self.antenna, self.floor):
            w.currentTextChanged.connect(self._changed)
        for w in (self.table, self.step, self.first):
            w.textChanged.connect(self._changed)
        self._changed()

    def _combo(self, items, now: str) -> QComboBox:
        w = QComboBox()
        w.setEditable(True)
        w.addItems(items)
        w.setCurrentText(now)
        return w

    def _changed(self, *_) -> None:
        turn = self.turn.currentData()
        lo, hi, rise = self.antenna.currentData()
        ground = self.floor.currentData() == "Ground plane"
        for w, on in ((self.step, turn == OWN), (self.first, turn != ""), (self.table, ground), (self.antenna, ground)):
            self._form.setRowVisible(w, on)
        new = {**self.base, "Limit": self.standard.currentData(), "Distance": self.distance.currentText().strip(), "Up": self.up.currentData(),
               "Site": self.floor.currentData(), "TableHeight": self.table.text().strip(), "ScanStart": lo, "ScanStop": hi, "HeightStep": rise,
               "AngleStep": self.step.text().strip() if turn == OWN else turn, "AngleStart": self.first.text().strip() or "0deg"}
        try:
            site = EM.Site(new, self.doc.evaluator())
            text = limit_text(new, site.distance)
            self.limit.setText(f"Limit at {site.distance:.4g} m: {text}." + (
                " Converted from the distance of the standard with 20 dB per decade." if self._converted(new["Limit"], site.distance) else ""))
            self.limit.setStyleSheet("")
            self.props = new
            self.picture.show_site(new, site)
            ok = True
        except Exception as e:  # noqa: BLE001 - half typed text
            self.limit.setText(str(e))
            self.limit.setStyleSheet(theme.css("color:#c0392b"))
            ok = False
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(ok)

    @staticmethod
    def _converted(limit: str, distance: float) -> bool:
        table = EM._LIMITS.get(limit)
        return table is not None and not any(abs(d - distance) < 1e-6 for d in table)

    def reports(self) -> list[tuple[str, str]]:
        return [(kind, angles) for b, kind, angles in self.boxes if b.isChecked()]


def setup_name(props: dict, taken) -> str:
    """'EN_55032_Class_B_10m', with a number when there is one already."""
    import re
    base = re.sub(r"\W+", "_", f"{props['Limit'] if props['Limit'] != 'None' else 'EMC'} {props['Distance']}").strip("_")
    return next(n for n in [base, *(f"{base}_{i}" for i in range(2, 999))] if n not in taken)
