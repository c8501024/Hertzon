"""Modeler > Export > 3D View: size, background and helpers of a picture of the 3D view (gui/view_export.py)."""
from __future__ import annotations
import os

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGroupBox,
                               QLabel, QSpinBox, QVBoxLayout)

from ..paper_export import PRESETS
from .view_export import SCREEN_DPI, ViewExport

SCREEN, CUSTOM = "As on screen", "Custom width"
FORMATS = {"PNG picture": ("png", False), "PDF": ("pdf", False), "PDF + LaTeX (lettering in a .pdf_tex file)": ("pdf", True),
           "SVG": ("svg", False), "EPS": ("eps", False)}
BACKGROUNDS = {"As on screen": "screen", "White": "white", "Transparent": "transparent"}


class ViewExportDialog(QDialog):
    """The first time: the view as on screen without the navigation cube, with axes and scale bar."""

    def __init__(self, view, settings=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Export 3D View")
        self.view, self.settings = view, settings
        lay = QVBoxLayout(self)
        form = QFormLayout()
        lay.addLayout(form)
        self.format = QComboBox()
        self.format.addItems(FORMATS)
        form.addRow("Format:", self.format)
        self.size = QComboBox()
        self.size.addItems([SCREEN, *PRESETS, CUSTOM])
        self.size.setToolTip("The IEEE templates set the width of one or two columns, lettering of 9 pt and 600 dpi")
        form.addRow("Size:", self.size)
        self.width = QDoubleSpinBox()
        self.width.setRange(10, 1000)
        self.width.setDecimals(1)
        self.width.setSuffix(" mm")
        form.addRow("Width:", self.width)
        self.font = QDoubleSpinBox()
        self.font.setRange(4, 48)
        self.font.setDecimals(1)
        self.font.setSuffix(" pt")
        self.font.setToolTip("Lettering of the scale bar, the axes and the colour bars at the printed width")
        form.addRow("Lettering:", self.font)
        self.dpi = QSpinBox()
        self.dpi.setRange(50, 1200)
        self.dpi.setSuffix(" dpi")
        self.dpi.setToolTip("Resolution of a PNG, and of the pictures inside a PDF, SVG or EPS")
        form.addRow("Resolution:", self.dpi)
        self.background = QComboBox()
        self.background.addItems(BACKGROUNDS)
        form.addRow("Background:", self.background)
        self.pixels = QLabel()
        form.addRow("", self.pixels)
        box = QGroupBox("Show")
        b = QVBoxLayout(box)
        self.axes = QCheckBox("Coordinate system")
        self.scale_bar = QCheckBox("Scale bar")
        self.grid = QCheckBox("Grid")
        self.cube = QCheckBox("Navigation cube")
        for w in (self.axes, self.scale_bar, self.grid, self.cube):
            b.addWidget(w)
        lay.addWidget(box)
        self.as_picture = QCheckBox("Embed the model as a picture")
        self.as_picture.setToolTip("PDF, SVG and EPS hold the faces and edges as shapes where that is possible. As a picture, "
                                   "curved surfaces stay smooth; the lettering stays text.")
        lay.addWidget(self.as_picture)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Export...")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._restore()
        self.size.currentTextChanged.connect(self._template)
        self.format.currentTextChanged.connect(self._update)
        for w in (self.width, self.dpi):
            w.valueChanged.connect(self._update)
        self._update()

    # ---- the last choices ----------------------------------------------------------------------------
    def _fields(self) -> dict:
        return {"format": self.format, "size": self.size, "background": self.background, "width": self.width,
                "font": self.font, "dpi": self.dpi, "axes": self.axes, "scale_bar": self.scale_bar, "cube": self.cube,
                "as_picture": self.as_picture}

    def _restore(self) -> None:
        self.width.setValue(next(iter(PRESETS.values())).width_mm)
        self.font.setValue(9)
        self.dpi.setValue(600)
        self.axes.setChecked(True)
        self.scale_bar.setChecked(True)
        grid = self.view.grid_actor
        self.grid.setChecked(grid is not None and bool(grid.GetVisibility()))
        self.grid.setEnabled(grid is not None)
        if self.settings is None:
            return
        for name, w in self._fields().items():
            v = self.settings.value(f"view_export/{name}")
            if v is None:
                continue
            try:
                if isinstance(w, QComboBox):
                    w.setCurrentText(str(v))            # an unknown entry changes nothing
                elif isinstance(w, QCheckBox):
                    w.setChecked(str(v).lower() in ("true", "1"))
                else:
                    w.setValue(type(w.value())(float(v)))
            except ValueError:
                pass

    def accept(self) -> None:
        if self.settings is not None:
            for name, w in self._fields().items():
                self.settings.setValue(f"view_export/{name}", w.currentText() if isinstance(w, QComboBox) else
                                       w.isChecked() if isinstance(w, QCheckBox) else w.value())
        super().accept()

    # ---- dependent fields ----------------------------------------------------------------------------
    def _template(self, name: str) -> None:
        preset = PRESETS.get(name)
        if preset is not None:
            self.width.setValue(preset.width_mm)
            self.font.setValue(preset.font_pt)
            self.dpi.setValue(preset.dpi)
            self.background.setCurrentText(next(k for k, v in BACKGROUNDS.items() if v == preset.background))
        elif name == SCREEN:
            self.background.setCurrentIndex(0)
        self._update()

    def _update(self, *_args) -> None:
        size = self.size.currentText()
        self.width.setEnabled(size == CUSTOM)
        self.font.setEnabled(size != SCREEN)
        self.dpi.setEnabled(size != SCREEN)
        self.as_picture.setEnabled(self.extension() != "png")
        w, h = self.view.plotter.render_window.GetSize()
        if size != SCREEN and w:
            W = self.width.value() / 25.4 * self.dpi.value()
            w, h = round(W), round(W * h / w)
        self.pixels.setText(f"{w} x {h} pixels")

    # ---- result --------------------------------------------------------------------------------------
    def extension(self) -> str:
        return FORMATS[self.format.currentText()][0]

    def options(self) -> ViewExport:
        screen = self.size.currentText() == SCREEN
        return ViewExport(width_mm=None if screen else self.width.value(), font_pt=None if screen else self.font.value(),
                          dpi=SCREEN_DPI if screen else float(self.dpi.value()),
                          background=BACKGROUNDS[self.background.currentText()],
                          grid=self.grid.isChecked() if self.grid.isEnabled() else None, axes=self.axes.isChecked(),
                          scale_bar=self.scale_bar.isChecked(), cube=self.cube.isChecked(),
                          shapes=not self.as_picture.isChecked(), latex=FORMATS[self.format.currentText()][1])


def with_extension(path: str, ext: str) -> str:
    return path if os.path.splitext(path)[1].lower() == "." + ext else f"{path}.{ext}"
