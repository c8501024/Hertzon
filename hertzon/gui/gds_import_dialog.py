"""File > Import GDS (GDSII, OASIS): a cell of the layout of a photonic chip becomes a design that is ready to solve.

Left the layers of the cell with the material and the heights of each (the process fills them in), right the layout from above with the
cladding and the ports of the model. Shift + drag selects an area. Below the light, the surroundings, the ports and what will be made.
Nothing is made before Import.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QTransform
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QCompleter, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                               QPushButton, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from . import busy, theme
from ..gds import layout as L
from ..gds import model as M
from ..gds import process as T
from ..model import schema
from ..model.design import Design
from ..model.expr import ExprError
from ..model.materials import is_conductor
from .pcb_import_dialog import PreviewView

FILE_FILTER = "Chip layouts (*.gds *.gds2 *.gdsii *.oas *.oasis);;All files (*)"
COLORS = ("#8f96dc", "#d6a35c", "#63b78f", "#d67fa6", "#6fb7d6", "#b8b85a")       # of the layers in the preview
PORT_COLOR = schema.EXCITATION_COLORS["Wave Port"]
LIGHT = ("TE, field in the chip plane", "TM, field across the chip plane", "TE and TM, twice the size")
COLS = ["Layer", "Name", "Material", "Bottom", "Thickness", "Notes"]
WHERE = {"-x": "left", "+x": "right", "-y": "bottom", "+y": "top"}


def _path(rings) -> QPainterPath:
    """Closed outlines in nanometres as a path in metres."""
    path = QPainterPath()
    path.setFillRule(Qt.OddEvenFill)
    for r in rings:
        path.addPolygon(QPolygonF([QPointF(x * 1e-9, y * 1e-9) for x, y in r]))
        path.closeSubpath()
    return path


def _rings(polygons):
    return [np.asarray(r.coords) for q in polygons for r in (q.exterior, *q.interiors)]


class ChipView(PreviewView):
    """The layout from above: the layers, the cladding, the faces of the ports with their numbers, and the area."""

    EMPTY = "Open a layout (GDSII or OASIS)."
    USUAL = (0.0, np.inf)
    port_color = PORT_COLOR

    def __init__(self, parent=None):
        super().__init__(parent)
        self.shapes: list[tuple[QPainterPath, QColor]] = []
        self.hull = QPainterPath()
        self.marked = QPainterPath()
        self.boxes: list[tuple[str, tuple]] = []        # the cells in a cell that is too large to be drawn
        self.numbers: list[tuple[tuple[float, float], str, bool]] = []
        self.extent: tuple | None = None

    def bbox(self):
        return None if self.extent is None else (np.array(self.extent[:2]) * 1e-9, np.array(self.extent[2:]) * 1e-9)

    def _paint_shapes(self, p: QPainter) -> None:
        o = self.to_screen((0.0, 0.0))
        p.save()
        p.setTransform(QTransform(self.scale, 0, 0, -self.scale, o.x(), o.y()), True)

        def pen(color: str, width: float = 1.0) -> QPen:
            q = QPen(QColor(color), width)
            q.setCosmetic(True)
            return q
        p.setPen(pen("#7fa8bd"))
        p.setBrush(QColor(127, 168, 189, 60))
        p.drawPath(self.hull)
        for path, color in self.shapes:
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawPath(path)
        p.setBrush(Qt.NoBrush)
        p.setPen(pen("#c8d2d8"))
        for _, b in self.boxes:
            p.drawRect(QRectF(QPointF(b[0] * 1e-9, b[1] * 1e-9), QPointF(b[2] * 1e-9, b[3] * 1e-9)))
        p.setPen(pen("#ffffff", 1.5))
        p.drawPath(self.marked)
        p.restore()
        p.setPen(QColor("#c8d2d8"))
        for name, b in self.boxes:
            a, c = self.to_screen((b[0] * 1e-9, b[3] * 1e-9)), self.to_screen((b[2] * 1e-9, b[1] * 1e-9))
            if c.x() - a.x() > 60 and c.y() - a.y() > 14:
                p.drawText(QRectF(a, c), Qt.AlignCenter, p.fontMetrics().elidedText(name, Qt.ElideRight, int(c.x() - a.x()) - 6))

    def paintEvent(self, ev):
        super().paintEvent(ev)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        f = QFont(self.font())
        f.setBold(True)
        p.setFont(f)
        for q, text, used in self.numbers:
            c = self.to_screen(q)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(PORT_COLOR) if used else QColor("#707a80"))
            p.drawEllipse(c, 10, 10)
            p.setPen(QColor("#ffffff"))
            p.drawText(QRectF(c.x() - 10, c.y() - 10, 20, 20), Qt.AlignCenter, text)


class GdsImportDialog(QDialog):
    def __init__(self, parent, doc, path=None, settings=None):
        super().__init__(parent)
        self.project, self.settings = doc.project, settings
        self.file: L.Layout | None = None
        self.plan: M.Plan | None = None
        self.scene: M.Scene | None = None
        self.error = ""
        self._typed: dict[str, str] = {}        # the options the user has changed: they stay with the next cell
        self._edited = False                    # the table of the layers differs from the process
        self._find = False                      # the ports have to be looked for again
        self._filling = False
        self.setWindowTitle("Import GDS (GDSII, OASIS)")
        self.resize(1320, 880)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._update)
        lay = QVBoxLayout(self)

        bar = QHBoxLayout()
        b = QPushButton("Open...")
        b.setAutoDefault(False)
        b.clicked.connect(self._open)
        bar.addWidget(b)
        self.name = QLabel("no file")
        bar.addWidget(self.name)
        bar.addSpacing(12)
        bar.addWidget(QLabel("Cell"))
        self.cell = QComboBox()
        self.cell.setEditable(True)
        self.cell.setInsertPolicy(QComboBox.NoInsert)
        self.cell.completer().setFilterMode(Qt.MatchContains)
        self.cell.completer().setCompletionMode(QCompleter.PopupCompletion)
        self.cell.setMinimumWidth(320)
        self.cell.setToolTip("The cell to import. The cells that no other cell contains come first. Type a part of a name to find a cell")
        self.cell.activated.connect(self._cell_chosen)
        bar.addWidget(self.cell, 1)
        bar.addWidget(QLabel("Process"))
        self.process = QComboBox()
        self.process.setPlaceholderText("changed by you")
        self.process.setToolTip("What the layers are: it fills in the table below. The one that knows most layers of the cell is chosen")
        self.process.activated.connect(self._process_chosen)
        bar.addWidget(self.process)
        self.save = QPushButton("Save Process...")
        self.save.setAutoDefault(False)
        self.save.setToolTip("Keep the layers of the table under a name. Later imports find them by the layers of their cells")
        self.save.clicked.connect(self._save_process)
        bar.addWidget(self.save)
        self.forget = QPushButton("Delete")
        self.forget.setAutoDefault(False)
        self.forget.setToolTip("Forget a process you have saved")
        self.forget.clicked.connect(self._forget_process)
        bar.addWidget(self.forget)
        lay.addLayout(bar)

        split = QSplitter(Qt.Horizontal)
        self.layers = QTableWidget(0, len(COLS))
        self.layers.setHorizontalHeaderLabels(COLS)
        self.layers.verticalHeader().hide()
        self.layers.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.layers.setSelectionMode(QAbstractItemView.SingleSelection)
        self.layers.horizontalHeader().setStretchLastSection(True)
        self.layers.horizontalHeader().setToolTip("Checked layers become bodies. A layer is written as in the file, 1/0, or joined from several: 1/0 + 3/0 (both), "
                                                  "1/0 - 2/6 (without), 1/0 & 2/6 (where both are)")
        for c, w in enumerate((110, 85, 165, 60, 70)):
            self.layers.setColumnWidth(c, w)
        self.layers.itemChanged.connect(self._layer_changed)
        self.layers.currentCellChanged.connect(lambda r, *_: self._mark(r))
        split.addWidget(self.layers)
        right = QWidget()
        v = QVBoxLayout(right)
        v.setContentsMargins(0, 0, 0, 0)
        self.view = ChipView()
        self.view.on_crop = self._area_drawn
        v.addWidget(self.view, 1)
        v.addWidget(QLabel("Shift + drag: area to import. Click twice to measure, double-click to fit, wheel to zoom."))
        split.addWidget(right)
        split.setSizes([600, 720])
        lay.addWidget(split, 3)

        low = QHBoxLayout()
        for g in (self._light_box(), self._around_box()):
            g.setMaximumWidth(335)
            low.addWidget(g)
        low.addWidget(self._ports_box(), 2)
        g = QGroupBox("What will be made")
        v = QVBoxLayout(g)
        self.report = QPlainTextEdit()
        self.report.setReadOnly(True)
        v.addWidget(self.report)
        low.addWidget(g, 3)
        lay.addLayout(low, 2)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.ok = self.buttons.addButton("Import", QDialogButtonBox.AcceptRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self._fill_processes()
        self._show()
        if path:
            self.open(path)

    # ---- the boxes below ----------------------------------------------------------------------
    def _edit(self, key: str, text: str = "", hint: str = "", tip: str = "") -> QLineEdit:
        e = QLineEdit(text)
        e.setPlaceholderText(hint)
        e.setToolTip(tip)
        e.editingFinished.connect(lambda: self._option(key, e.text().strip()))
        return e

    def _materials(self, key: str, tip: str) -> QComboBox:
        cb = QComboBox()
        cb.addItems(self._material_names())
        cb.setToolTip(tip)
        cb.activated.connect(lambda *_: self._option(key, cb.currentText()))
        return cb

    def _material_names(self) -> list[str]:
        """Those for light first, no metals."""
        names = [m.name for m in self.project.all_materials() if not is_conductor(m) and not m.pec]
        return sorted(names, key=lambda n: not n.endswith("_optical"))

    def _light_box(self) -> QGroupBox:
        g = QGroupBox("Light")
        f = QFormLayout(g)
        row = QHBoxLayout()
        self.start = self._edit("start", "1500nm", tip="The band that is solved, as wavelengths or frequencies")
        self.stop = self._edit("stop", "1600nm", tip=self.start.toolTip())
        row.addWidget(self.start)
        row.addWidget(QLabel("to"))
        row.addWidget(self.stop)
        f.addRow("Wavelengths", row)
        self.light = QComboBox()
        self.light.addItems(LIGHT)
        self.light.setToolTip("With light of one polarization half of the model is enough when it is the same above and below the middle of the guides")
        self.light.activated.connect(lambda i: self._option("light", M.MODES[i]))
        f.addRow("Light", self.light)
        self.fine = QCheckBox("Fine mesh, for resonances")
        self.fine.setToolTip("60 nm instead of 90 nm in silicon. The resonances of a ring are then right to 0.2 nm instead of 1.2 nm, with about three times the "
                             "tetrahedra")
        self.fine.toggled.connect(lambda on: self._option("fine", on))
        f.addRow("", self.fine)
        self.modes = QSpinBox()
        self.modes.setRange(0, 20)
        self.modes.setSpecialValueText("automatic")
        self.modes.setToolTip("A port shows the light of its modes in the S-parameters and absorbs all other light. Automatic: enough modes for the light "
                              "chosen above. With two you also see how much goes into the second mode of a guide")
        self.modes.valueChanged.connect(lambda n: self._option("modes", n))
        f.addRow("Modes of each port", self.modes)
        self.area_on = QCheckBox("Only this area (coordinates of the layout, um):")
        self.area_on.toggled.connect(self._area_changed)
        f.addRow(self.area_on)
        row = QHBoxLayout()
        self.area = [QLineEdit() for _ in range(4)]
        for text, e in zip(("x0", "y0", "x1", "y1"), self.area):
            e.setMaximumWidth(75)
            e.editingFinished.connect(self._area_changed)
            row.addWidget(QLabel(text))
            row.addWidget(e)
        f.addRow(row)
        return g

    def _around_box(self) -> QGroupBox:
        g = QGroupBox("Around the guides")
        f = QFormLayout(g)
        self.below = self._materials("below", "The material under the guides")
        f.addRow("Below", self.below)
        self.around = self._materials("around", "The material beside and above the guides, and between them")
        f.addRow("Beside and above", self.around)
        self.side = self._edit("side", hint="automatic", tip="From the guides to the sides of the cladding. Automatic: seven times the distance in which the field beside "
                               "the guide falls to 1/e")
        f.addRow("Distance to the sides", self.side)
        self.height = self._edit("height", hint="automatic", tip="Of the cladding above and below the guides. Automatic: 5.5 times the distance in which the field falls "
                                 "to 1/e")
        f.addRow("Above and below", self.height)
        self.lead = self._edit("lead", "500nm", tip="Each guide goes straight on by this much before its port. The port moves its reference plane back to the end of the guide "
                               "in the layout")
        f.addRow("Lead before a port", self.lead)
        return g

    def _ports_box(self) -> QGroupBox:
        g = QGroupBox("Ports")
        g.setToolTip("Where guides reach the edge of the cell or of the area at a right angle. Uncheck those that are none; click a number to change it")
        v = QVBoxLayout(g)
        self.ports = QTableWidget(0, 4)
        self.ports.setHorizontalHeaderLabels(["Port", "Guide (um)", "Modes", "Where (um)"])
        self.ports.verticalHeader().hide()
        self.ports.horizontalHeader().setStretchLastSection(True)
        self.ports.itemChanged.connect(self._port_changed)
        v.addWidget(self.ports)
        return g

    # ---- file, cell and process ---------------------------------------------------------------
    def _open(self) -> None:
        start = str(self.file.path.parent) if self.file else ""
        path, _ = QFileDialog.getOpenFileName(self, "Import GDS", start, FILE_FILTER)
        if path:
            self.open(path)

    def open(self, path) -> None:
        """Read a layout file and show its largest cell."""
        try:
            self.file = busy.run(lambda: L.load(path), f"Reading {Path(path).name}")
        except L.LayoutError as e:
            QMessageBox.warning(self, "Import GDS", str(e))
            return
        self.name.setText(self.file.path.name)
        self.name.setToolTip(str(self.file.path))
        tops = self.file.tops
        self.cell.clear()
        self.cell.addItems(tops + sorted((n for n in self.file.cells if n not in tops), key=str.lower))
        self._edited = False
        self._replan()

    def _cell_chosen(self, *_) -> None:
        name = self.cell.currentText()
        if self.file is not None and name in self.file.cells and (self.plan is None or name != self.plan.cell):
            self._replan()

    def _process_chosen(self, *_) -> None:
        self._edited = False
        if self.file is not None:
            self._replan(self.process.currentText())

    def _replan(self, process: str = "") -> None:
        """The plan for the chosen cell, all of it. Layers and options the user has changed stay."""
        keep = process or (M.process_of(self.plan) if self._edited else "")
        cell, self.plan = self.cell.currentText(), None
        self.area_on.blockSignals(True)
        self.area_on.setChecked(False)
        self.area_on.blockSignals(False)
        try:
            self.plan = busy.run(lambda: M.plan(self.file, cell, keep, project=self.project, **self._typed), "Looking for guides")
        except (L.LayoutError, ExprError, ValueError) as e:
            self._typed = {}                # an option that cannot be read: without them
            try:
                self.plan = M.plan(self.file, cell, keep, project=self.project)
            except (L.LayoutError, ExprError, ValueError):
                self.layers.setRowCount(0)
                self.scene = None
                return self._show(str(e)[:1].upper() + str(e)[1:])
        box = self.file.size(cell)
        for e, v in zip(self.area, box):
            e.setText(f"{v / 1e3:.6g}")
        self._fill_processes()
        self._fill()
        self._update(fit=True)

    def _fill_processes(self) -> None:
        self.process.blockSignals(True)
        self.process.clear()
        self.process.addItems(list(T.processes()))
        self.process.setCurrentIndex(-1 if self._edited or self.plan is None else self.process.findText(self.plan.process))
        self.process.blockSignals(False)
        self.save.setEnabled(self.plan is not None and bool(self.plan.used()))
        self.forget.setEnabled(self.process.currentText() in T.OWN)

    def _save_process(self) -> None:
        name, ok = QInputDialog.getText(self, "Save Process", "Name:")
        name = name.strip()
        if not ok or not name:
            return
        if name in T.BUILT_IN:
            QMessageBox.warning(self, "Save Process", f"{name} comes with Hertzon. Choose another name.")
            return
        T.OWN[name] = M.process_of(self.plan)
        self._keep_processes()
        self.plan.process, self.plan.base, self._edited = name, T.OWN[name], False
        self._fill_processes()

    def _forget_process(self) -> None:
        T.OWN.pop(self.process.currentText(), None)
        self._keep_processes()
        self._edited = True
        self._fill_processes()

    def _keep_processes(self) -> None:
        if self.settings is not None:
            self.settings.setValue("gds/processes", T.dump(T.OWN))

    # ---- layers -------------------------------------------------------------------------------
    def _fill(self) -> None:
        """The widgets from the plan."""
        p, self._filling = self.plan, True
        have = p.layout.layers(p.cell)
        self.layers.setRowCount(0)
        self.layers.setRowCount(len(p.layers))
        names = self._material_names()
        for r, y in enumerate(p.layers):
            n = have.get(y.source)
            note = "; ".join(t for t in (y.note, f"{n} shape{'s' * (n != 1)}" if n else "") if t)
            for c, text in enumerate((y.source, y.name, None, y.bottom, y.thickness, note)):
                if c == 2:
                    cb = QComboBox()
                    cb.addItems([""] + names)
                    cb.setCurrentText(y.material)
                    cb.activated.connect(lambda *_, r=r, cb=cb: self._material_chosen(r, cb.currentText()))
                    self.layers.setCellWidget(r, c, cb)
                    continue
                it = QTableWidgetItem(text)
                if c == 0:
                    it.setCheckState(Qt.Checked if y.use else Qt.Unchecked)
                if c == 5:
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                self.layers.setItem(r, c, it)
            self._paint_row(r)
        for w, v in ((self.start, p.start), (self.stop, p.stop), (self.side, p.side), (self.height, p.height), (self.lead, p.lead)):
            w.setText(v)
        self.light.setCurrentIndex(M.MODES.index(p.light))
        self.below.setCurrentText(p.below)
        self.around.setCurrentText(p.around)
        self.fine.setChecked(p.fine)
        self.modes.setValue(p.modes)
        self._filling = False

    def _paint_row(self, r: int) -> None:
        """The colour of a layer in the preview; those that are not used are grey."""
        y = self.plan.layers[r]
        pm = QPixmap(12, 12)
        pm.fill(self._color(r) if y.use else Qt.transparent)
        self.layers.item(r, 0).setIcon(QIcon(pm))
        for c in (0, 1, 3, 4, 5):
            self.layers.item(r, c).setForeground(self.palette().text() if y.use else QColor(theme.ink("#909090")))

    def _color(self, r: int) -> QColor:
        return QColor(COLORS[sum(y.use for y in self.plan.layers[:r]) % len(COLORS)])

    def _layer_changed(self, it: QTableWidgetItem) -> None:
        if self._filling or it.column() == 5:
            return
        y, text = self.plan.layers[it.row()], it.text().strip()
        if it.column() == 0:
            try:
                L.parse(text)
            except L.LayoutError as e:
                QMessageBox.warning(self, "Import GDS", str(e))
                text = y.source
            y.source, y.use = text, it.checkState() == Qt.Checked
            if y.use and not y.material:
                y.material = T.SILICON
        else:
            setattr(y, {1: "name", 3: "bottom", 4: "thickness"}[it.column()], text)
        self._layers_changed()

    def _material_chosen(self, r: int, name: str) -> None:
        self.plan.layers[r].material = name
        self._layers_changed()

    def _layers_changed(self) -> None:
        self._edited, self._filling = True, True
        for r, y in enumerate(self.plan.layers):
            self.layers.item(r, 0).setText(y.source)
            self.layers.cellWidget(r, 2).setCurrentText(y.material)
            self._paint_row(r)
        self._filling = False
        self._fill_processes()
        self._changed()

    def _mark(self, r: int) -> None:
        """Show the outlines of the selected layer."""
        rings = []
        if self.plan is not None and 0 <= r < len(self.plan.layers):
            try:
                rings = self.file.drawn(self.plan.cell, self.plan.layers[r].source, self.plan.window)
            except L.LayoutError:
                pass
        self.view.marked = _path(rings)
        self.view.update()

    # ---- options, area and ports --------------------------------------------------------------
    def _option(self, key: str, value) -> None:
        if self._filling or self.plan is None or getattr(self.plan, key) == value:
            return
        setattr(self.plan, key, value)
        self._typed[key] = value
        self._changed()

    def _area_drawn(self, c) -> None:
        for e, v in zip(self.area, c):
            e.setText(f"{v * 1e6:.6g}")
        self.area_on.setChecked(True)
        self._area_changed()

    def _area_changed(self, *_) -> None:
        if self.plan is None:
            return
        window = None
        if self.area_on.isChecked():
            try:
                x0, y0, x1, y1 = (round(float(e.text().replace(",", ".")) * 1e3) for e in self.area)
            except ValueError:
                return
            window = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        if window != self.plan.window:
            self.plan.window = window
            self._changed()

    def _port_changed(self, it: QTableWidgetItem) -> None:
        if self._filling or it.column() != 0:
            return
        p = self.plan.ports[it.row()]
        p.use = it.checkState() == Qt.Checked
        text = it.text().strip()
        if text.isdigit() and 1 <= int(text) <= 999 and int(text) != p.number:
            other = next((q for q in self.plan.ports if q.number == int(text)), None)
            if other is not None:
                other.number = p.number
            p.number = int(text)
        self._changed(find=False)

    # ---- what will be made --------------------------------------------------------------------
    def _changed(self, find: bool = True) -> None:
        """Something is different: look again shortly, when the user has finished."""
        self._find |= find
        self.timer.start(150)

    def _update(self, fit: bool = False) -> None:
        """Find the ports again, and make the design for its report and the preview."""
        self.timer.stop()
        find, self._find = self._find, False
        p = self.plan
        if p is None:
            return self._show()

        def work():
            if not p.used():
                raise L.LayoutError("Check the layer of the guides, and choose its material, its height and its thickness.")
            if not p.readable():
                raise L.LayoutError("This cell has too many shapes to be read as a whole. Select an area with Shift + drag, or choose one of the cells in it.")
            if find:
                old = {(q.side, round(q.at)): q for q in p.ports}
                p.ports = M.find_ports(p, self.project)
                new = {(q.side, round(q.at)): q for q in p.ports}
                for k in old.keys() & new.keys():
                    new[k].use = old[k].use
                    if old.keys() == new.keys():
                        new[k].number = old[k].number
            return M.scene(p, self.project), M.build(self.project, Design(), p).text()
        self.scene, self.error = None, ""
        try:
            self.scene, text = busy.run(work, "Looking at the layout")
        except (L.LayoutError, ExprError, ValueError) as e:
            self.error = text = str(e)[:1].upper() + str(e)[1:]
        self._show(text, fit)

    def _show(self, text: str = "", fit: bool = False) -> None:
        """The report, the ports and the preview."""
        p, v, sc = self.plan, self.view, self.scene
        self.report.setPlainText(text or "Open a layout file to see its cells, layers and guides.")
        self.ok.setEnabled(sc is not None)
        self._filling = True
        ports = p.ports if p else []
        self.ports.setRowCount(len(ports))
        for r, q in enumerate(ports):
            first = QTableWidgetItem(str(q.number))
            first.setCheckState(Qt.Checked if q.use else Qt.Unchecked)
            self.ports.setItem(r, 0, first)
            axis = "y" if q.side[1] == "x" else "x"
            modes = str(sc.modes[q.number][0]) if sc and q.use else ""
            for c, t in ((1, f"{q.label or q.layer}, {q.width / 1e3:.3g} wide"), (2, modes), (3, f"{WHERE[q.side]}, {axis} = {q.at / 1e3:.6g}")):
                it = QTableWidgetItem(t)
                it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                self.ports.setItem(r, c, it)
        self.ports.resizeColumnsToContents()
        self._filling = False
        v.boxes, v.ports, v.numbers, v.shapes, v.hull = [], [], [], [], QPainterPath()
        if p is None:
            v.extent = None
            return v.update()
        v.title, v.extent, v.crop = p.cell, p.window or self.file.size(p.cell), None
        if p.window:
            v.crop = tuple(c * 1e-9 for c in p.window)
        if sc is not None:
            v.hull, v.extent = _path(_rings([sc.cladding])), sc.cladding.bounds
            v.shapes = [(_path(_rings(sc.shapes[y.name])), self._color(r)) for r, y in enumerate(p.layers) if y.use]
            self.side.setPlaceholderText(f"automatic, {sc.side / 1e3:g}um")
            self.height.setPlaceholderText(f"automatic, {sc.height / 1e3:g}um")
            for q, w, (a, b) in sc.ports:
                ends = ((w.at, a), (w.at, b)) if w.side.axis == 0 else ((a, w.at), (b, w.at))
                v.ports.append(tuple((x * 1e-9, y * 1e-9) for x, y in ends))
        elif p.readable():
            v.shapes = [(_path(self.file.drawn(p.cell, y.source, p.window)), self._color(r)) for r, y in enumerate(p.layers) if y.use]
        else:
            v.boxes = self.file.parts(p.cell)
        sides = {s.name: s for s in M.sides(sc.region)} if sc else {}
        for q in ports:
            if q.side in sides:
                s = sides[q.side]
                v.numbers.append((tuple(c * 1e-9 for c in ((s.edge, q.at) if s.axis == 0 else (q.at, s.edge))), str(q.number), q.use))
        v.fit() if fit else v.update()
        self._mark(self.layers.currentRow())

    # ---- closing ------------------------------------------------------------------------------
    def keyPressEvent(self, e) -> None:
        """Enter in a field ends the typing there; it does not start the import."""
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and isinstance(self.focusWidget(), (QLineEdit, QSpinBox, QComboBox)):
            e.accept()
            return
        super().keyPressEvent(e)

    def accept(self) -> None:
        if self.timer.isActive():
            self._update()
        if self.scene is not None:
            super().accept()

    def result(self) -> M.Plan:
        return self.plan
