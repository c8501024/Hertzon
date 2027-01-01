"""Saving a report plot: as on screen, or with a template for a paper (hertzon.paper_export), as PNG, TIFF,
PDF, EPS, SVG or "PDF + LaTeX"."""
from __future__ import annotations

import contextlib
import io
from dataclasses import dataclass
from pathlib import Path

import matplotlib
from matplotlib.backends.backend_pdf import RendererPdf
from matplotlib.collections import PolyCollection
from matplotlib.colors import to_rgb, to_rgba
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.text import Text

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                               QVBoxLayout)

from ..paper_export import PRESETS, ExportPreset, TexLabel, write_pdf_tex

SCREEN, WHITE = "As on screen", "White"
PDF_TEX = "PDF + LaTeX (lettering in a .pdf_tex file)"
# name in the dialog: (file type, lettering in a .pdf_tex file)
FORMATS = {"PNG picture": ("png", False), "PDF": ("pdf", False), PDF_TEX: ("pdf", True), "EPS": ("eps", False),
           "SVG": ("svg", False), "TIFF picture": ("tif", False)}
MAX_HEIGHT_IN = 8.8                     # the tallest figure IEEE takes
# IEEE names Helvetica, Times New Roman and Arial; the later ones have the same widths, or are always there
PAPER_FONTS = ["Arial", "Helvetica", "Liberation Sans", "Nimbus Sans", "DejaVu Sans"]
# parts of a plot a saved picture can leave out: name in the dialog
PARTS = {"title": "Title", "legend": "Legend", "markers": "Markers", "bandwidth": "Bandwidth / beamwidth",
         "solved_points": "Solved frequencies (circles)"}
PREVIEW = (560, 420)                    # pixels of the preview in the dialog


@dataclass
class Choice:
    format: str = "PNG picture"
    preset: ExportPreset | None = None      # None: the size on screen
    white: bool = False                     # white background on the dark theme
    hide: frozenset = frozenset()           # parts left out (PARTS)

    @property
    def suffix(self) -> str:
        return FORMATS[self.format][0]

    @property
    def latex(self) -> bool:
        return FORMATS[self.format][1]


class SavePlotDialog(QDialog):
    """Format, size, background and contents of a saved plot, with a preview. It opens with the plot as on screen."""

    def __init__(self, parent, dark: bool, parts=(), render=None):
        super().__init__(parent)
        self.setWindowTitle("Save Plot")
        self._render = render                   # (Choice, width, height) -> PNG bytes
        form = QFormLayout()
        self.format = QComboBox()
        self.format.addItems(FORMATS)
        form.addRow("Format:", self.format)
        self.size = QComboBox()
        self.size.addItems([SCREEN, *PRESETS])
        form.addRow("Size:", self.size)
        self.background = QComboBox()
        self.background.addItems([SCREEN, WHITE] if dark else [SCREEN])
        form.addRow("Background:", self.background)
        form.setRowVisible(self.background, dark)          # the light theme is white already
        self.show_parts: dict[str, QCheckBox] = {}
        for k, part in enumerate(parts):
            box = self.show_parts[part] = QCheckBox(PARTS[part])
            box.setChecked(True)
            form.addRow("Show:" if not k else "", box)
        self.note = QLabel()
        self.note.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        left = QVBoxLayout()
        left.addLayout(form)
        left.addWidget(self.note)
        left.addStretch(1)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addLayout(left, 1)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        if render is not None:
            self.preview.setFixedSize(*PREVIEW)
            top.addWidget(self.preview)
        lay.addLayout(top)
        lay.addWidget(buttons)
        for combo in (self.size, self.format, self.background):
            combo.currentTextChanged.connect(lambda *_: self._update())
        for box in self.show_parts.values():
            box.toggled.connect(lambda *_: self._update())
        self.note.setMinimumWidth(300)
        self._update()

    def _update(self) -> None:
        preset = PRESETS.get(self.size.currentText())
        self.background.setEnabled(preset is None)
        if preset is not None and self.background.count() > 1:
            self.background.blockSignals(True)
            self.background.setCurrentText(WHITE)
            self.background.blockSignals(False)
        notes = []
        if preset is not None:
            notes.append(f"{preset.width_in:g} in ({preset.width_mm:.1f} mm) wide, {preset.font_pt:g} pt lettering, "
                         f"white background, pictures at {preset.dpi} dpi.")
        if FORMATS[self.format.currentText()][1]:
            notes.append("In the paper: \\input{name.pdf_tex}. The lettering takes the font of the paper "
                         "(not the one of the preview).")
        self.note.setText("\n".join(notes))
        self._show_preview()

    def _show_preview(self) -> None:
        if self._render is None:
            return
        ratio = self.devicePixelRatioF()
        try:
            data = self._render(self.choice(), round(PREVIEW[0] * ratio), round(PREVIEW[1] * ratio))
            picture = QPixmap()
            picture.loadFromData(data, "PNG")
            picture.setDevicePixelRatio(ratio)
            self.preview.setPixmap(picture)
        except Exception as e:  # noqa: BLE001   (saving says what is wrong; the dialog stays usable)
            self.preview.setText(f"No preview: {e}")

    def choice(self) -> Choice:
        preset = PRESETS.get(self.size.currentText())
        hide = frozenset(part for part, box in self.show_parts.items() if not box.isChecked())
        return Choice(self.format.currentText(), preset,
                      preset is None and self.background.currentText() == WHITE, hide)


@contextlib.contextmanager
def paper_settings(preset: ExportPreset | None):
    """matplotlib's settings while a plot is drawn and saved: embedded TrueType fonts in PDF and EPS, and for a
    template its font and lettering size."""
    rc = {"pdf.fonttype": 42, "ps.fonttype": 42}
    if preset is not None:
        rc |= {"font.family": ["sans-serif"], "font.sans-serif": PAPER_FONTS, "font.size": preset.font_pt,
               "svg.fonttype": "none"}
    with matplotlib.rc_context(rc):
        yield


def fit_to_preset(fig, preset: ExportPreset) -> None:
    """The figure at the template's width and lettering size, in the shape it has on screen (between 2:1 and
    1:1.2, so that a very wide or tall window still gives a readable figure)."""
    w, h = fig.get_size_inches()
    ratio = min(1.2, max(0.5, h / w))
    fig.set_size_inches(preset.width_in, min(MAX_HEIGHT_IN, preset.width_in * ratio), forward=False)
    for ax in fig.axes:
        ax.tick_params(which="both", labelsize=preset.font_pt)
    for text in fig.findobj(Text):
        text.set_fontsize(preset.font_pt)


def flatten_alpha(fig) -> None:
    """EPS has no transparency (it would be drawn opaque): mix transparent colours with the white behind them."""

    def mix(colour, alpha):
        r, g, b, a = to_rgba(colour)
        a = a if alpha is None else alpha
        return tuple(1 - a + a * c for c in (r, g, b)) + (1.0 if a > 0 else 0.0,)

    for art in fig.findobj(lambda a: isinstance(a, (Line2D, Patch))):
        alpha = art.get_alpha()
        if isinstance(art, Line2D):
            if alpha is not None and alpha < 1:
                art.set_color(mix(art.get_color(), alpha))
                art.set_alpha(None)
        else:
            face, edge = mix(art.get_facecolor(), alpha), mix(art.get_edgecolor(), alpha)
            art.set_alpha(None)
            art.set_facecolor(face)
            art.set_edgecolor(edge)
    for art in fig.findobj(lambda a: isinstance(a, PolyCollection) and a.get_array() is None):      # the area between two curves
        alpha = art.get_alpha()
        face, edge = ([mix(c, alpha) for c in colours] for colours in (art.get_facecolor(), art.get_edgecolor()))
        art.set_alpha(None)
        art.set_facecolor(face)
        art.set_edgecolor(edge)


def preview(fig, choice: Choice, width: int, height: int) -> bytes:
    """The figure as it is drawn now, as a PNG that fits width x height pixels."""
    if choice.suffix == "eps":
        flatten_alpha(fig)
    w, h = fig.get_size_inches()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=min(width / w, height / h))
    return buf.getvalue()


def save(fig, path: str, choice: Choice) -> list[str]:
    """Save the figure as it is drawn now; returns the files written."""
    dpi = choice.preset.dpi if choice.preset is not None else fig.dpi
    if choice.suffix == "eps":
        flatten_alpha(fig)
    if choice.latex:
        return [path, save_pdf_tex(fig, path, choice.preset)]
    fig.savefig(path, format=choice.suffix, dpi=dpi)
    return [path]


def save_pdf_tex(fig, path: str, preset: ExportPreset | None) -> str:
    """The PDF without lettering at path and the .pdf_tex file that puts it back; returns that file."""
    drawn: dict[int, tuple] = {}
    draw = Text.draw

    def record(text, renderer):
        if text.get_visible() and text.get_text().strip():
            box = text.get_window_extent(renderer)
            width, height = fig.bbox.width, fig.bbox.height
            drawn[id(text)] = (text, box.x0 / width, box.y0 / height, box.x1 / width, box.y1 / height)
        return draw(text, renderer)

    Text.draw = record                  # only what is really drawn: not the tick labels outside the view
    try:
        fig.savefig(io.BytesIO(), format="pdf")
    finally:
        Text.draw = draw
    labels = []
    for text, x0, y0, x1, y1 in drawn.values():
        x, align, angle = (x0 + x1) / 2, "c", text.get_rotation() % 360
        if not angle and text.get_horizontalalignment() == "left":
            x, align = x0, "l"
        elif not angle and text.get_horizontalalignment() == "right":
            x, align = x1, "r"
        lines = text.get_text().split("\n")
        for k, line in enumerate(lines):
            y = y1 - (k + 0.5) * (y1 - y0) / len(lines)
            labels.append(TexLabel(x, y, line, preset.font_pt if preset else float(text.get_fontsize()),
                                   to_rgb(text.get_color()), align, angle,
                                   bold=str(text.get_fontweight()) in ("bold", "semibold", "600", "700")))
    # the same figure without its letters; the layout and the boxes behind the lettering stay
    letters = RendererPdf.draw_text, RendererPdf.draw_mathtext
    RendererPdf.draw_text = RendererPdf.draw_mathtext = lambda *args, **kwargs: None
    try:
        fig.savefig(path, format="pdf")
    finally:
        RendererPdf.draw_text, RendererPdf.draw_mathtext = letters
    width_in, height_in = fig.get_size_inches()
    return write_pdf_tex(str(Path(path)), float(width_in), float(height_in), labels)
