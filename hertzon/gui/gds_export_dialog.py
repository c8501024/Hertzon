"""File > Export > GDS: the bodies of a design from above as the layers of a layout file, GDSII or OASIS.

Left the bodies by material and height with the layer of each, right what will be written.
"""
from __future__ import annotations

from pathlib import Path

import shapely
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainterPath, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from . import busy
from ..gds import layout as L
from ..gds import process as T
from ..gds import write as W
from ..gds.model import design_name
from .gds_import_dialog import COLORS, ChipView, _path, _rings

COLS = ["Layer", "Material", "Height (um)", "Bodies"]
FILE_FILTER = "GDSII (*.gds);;OASIS (*.oas)"


class GdsExportDialog(QDialog):
    def __init__(self, parent, project, des, settings=None):
        super().__init__(parent)
        self.project, self.des, self.settings = project, des, settings
        self.written: list[str] = []
        self.path = ""
        self._filling = False
        self.sections = busy.run(lambda: W.sections(project, des), "Cutting the bodies")
        self.setWindowTitle(f"Export GDS: {des.name}")
        self.resize(1150, 640)
        lay = QVBoxLayout(self)

        bar = QHBoxLayout()
        bar.addWidget(QLabel("Cell"))
        self.cell = QLineEdit(design_name(des.name))
        self.cell.setToolTip("The name of the cell in the file")
        bar.addWidget(self.cell, 1)
        bar.addWidget(QLabel("Layers of"))
        self.process = QComboBox()
        self.process.addItems(["any process", *T.processes()])
        self.process.setToolTip("Gives each material and thickness the layer of this process")
        last = settings.value("gds/export_process", "") if settings is not None else ""
        self.process.setCurrentText(last if last in T.processes() else "any process")
        self.process.activated.connect(self._assign)
        bar.addWidget(self.process)
        lay.addLayout(bar)

        split = QSplitter(Qt.Horizontal)
        self.table = QTableWidget(len(self.sections.groups), len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setToolTip("Checked bodies are written, to the layer given here as in 1/0. 3/0 & 6/0 writes them to both")
        self.table.itemChanged.connect(self._changed)
        split.addWidget(self.table)
        right = QWidget()
        v = QVBoxLayout(right)
        v.setContentsMargins(0, 0, 0, 0)
        self.view = ChipView()
        self.view.EMPTY = "No body lies in the plane of the chip."
        v.addWidget(self.view, 1)
        v.addWidget(QLabel("Click twice to measure, double-click to fit, wheel to zoom."))
        split.addWidget(right)
        split.setSizes([480, 670])
        lay.addWidget(split, 1)

        self.labels = QCheckBox("Labels at the ports, on layer 1/10")
        self.labels.setChecked(True)
        self.labels.setToolTip("A label in the middle of each guide at the reference plane of its port. File > Import GDS finds the ports by them")
        self.labels.toggled.connect(self._show)
        lay.addWidget(self.labels)
        self.leads = QCheckBox("With the leads before the ports")
        self.leads.setToolTip("Off: the guides end at the reference planes of the ports, as the component does that the S-parameters describe")
        self.leads.setEnabled(any(p.lead is not None for p in self.sections.pins))
        self.leads.toggled.connect(self._show)
        lay.addWidget(self.leads)
        self.note = QLabel("\n".join(self.sections.notes))
        self.note.setWordWrap(True)
        self.note.setVisible(bool(self.sections.notes))
        lay.addWidget(self.note)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.ok = self.buttons.addButton("Export...", QDialogButtonBox.AcceptRole)
        self.buttons.accepted.connect(self._export)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        if self.process.currentIndex():
            self._assign()
        self._fill()
        self.view.fit()

    def _assign(self, *_) -> None:
        name = self.process.currentText() if self.process.currentIndex() else ""
        W.assign(self.sections, self.project, name, halved=any(b.enabled and b.kind == "Symmetry" for b in self.des.boundaries))
        if self.settings is not None:
            self.settings.setValue("gds/export_process", name)
        self._fill()

    def _fill(self) -> None:
        self._filling = True
        for r, g in enumerate(self.sections.groups):
            first = QTableWidgetItem(g.layer)
            first.setCheckState(Qt.Checked if g.use else Qt.Unchecked)
            self.table.setItem(r, 0, first)
            height = f"{g.bottom / 1e3:.4g}" + (f" to {g.top / 1e3:.4g}" if g.top - g.bottom > 0.5 else "")
            for c, t in ((1, g.material), (2, height), (3, ", ".join(g.bodies))):
                it = QTableWidgetItem(t)
                it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                it.setToolTip(t)
                self.table.setItem(r, c, it)
            self._paint(r)
        for c, w in enumerate((95, 130, 90)):
            self.table.setColumnWidth(c, w)
        self._filling = False
        self._show()

    def _paint(self, r: int) -> None:
        pm = QPixmap(12, 12)
        pm.fill(self._color(r) if self.sections.groups[r].use else Qt.transparent)
        self.table.item(r, 0).setIcon(QIcon(pm))

    def _color(self, r: int) -> QColor:
        return QColor(COLORS[sum(g.use for g in self.sections.groups[:r]) % len(COLORS)])

    def _changed(self, it: QTableWidgetItem) -> None:
        if self._filling or it.column() != 0:
            return
        g, text = self.sections.groups[it.row()], it.text().strip()
        try:
            L.parse(text)
            g.layer = text
        except L.LayoutError as e:
            QMessageBox.warning(self, "Export GDS", str(e))
        g.use = it.checkState() == Qt.Checked
        self._fill()

    def _show(self, *_) -> None:
        s, v = self.sections, self.view
        v.title, v.hull, v.shapes, v.numbers = self.cell.text(), QPainterPath(), [], []
        drawn = []
        for r, g in enumerate(s.groups):
            if g.use and g.shapes:
                drawn.append((self._color(r), s.shapes(g, self.leads.isChecked())))
        # the smaller ones on top of a slab below them
        for color, shapes in sorted(drawn, key=lambda d: -sum(q.area for q in d[1])):
            v.shapes.append((_path(_rings(shapes)), color))
        boxes = [q for _, shapes in drawn for q in shapes]
        v.extent = shapely.MultiPolygon(boxes).bounds if boxes else None
        if self.labels.isChecked():
            v.numbers = [(tuple(c * 1e-9 for c in p.at), p.name[-2:], True) for p in s.pins]
        v.update()
        self.ok.setEnabled(bool(boxes))

    def _export(self) -> None:
        start = f"{self.cell.text() or 'Chip'}.gds"
        if self.project.path:
            start = str(Path(self.project.path).with_name(start))
        path, chosen = QFileDialog.getSaveFileName(self, "Export GDS", start, FILE_FILTER)
        if not path:
            return
        if not path.lower().endswith(L.SUFFIXES):
            path += ".oas" if "oas" in chosen else ".gds"
        try:
            self.written = W.save(self.sections, path, self.labels.isChecked(), self.leads.isChecked(), self.cell.text().strip())
        except (L.LayoutError, OSError, ValueError, RuntimeError) as e:
            QMessageBox.warning(self, "Export GDS", str(e))
            return
        self.path = path
        self.accept()
