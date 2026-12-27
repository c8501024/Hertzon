"""Saving a report plot: as on screen, or with a template for a paper (hertzon.paper_export), as PNG, TIFF,
PDF, EPS, SVG or "PDF + LaTeX"."""
from __future__ import annotations

import contextlib
import io
from dataclasses import dataclass
from pathlib import Path

import matplotlib
from matplotlib.backends.backend_pdf import RendererPdf
from matplotlib.colors import to_rgb, to_rgba
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.text import Text

from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QVBoxLayout

from ..paper_export import PRESETS, ExportPreset, TexLabel, write_pdf_tex

SCREEN, WHITE = "As on screen", "White"
PDF_TEX = "PDF + LaTeX (lettering in a .pdf_tex file)"
# name in the dialog: (file type, lettering in a .pdf_tex file)
FORMATS = {"PNG picture": ("png", False), "PDF": ("pdf", False), PDF_TEX: ("pdf", True), "EPS": ("eps", False),
           "SVG": ("svg", False), "TIFF picture": ("tif", False)}
MAX_HEIGHT_IN = 8.8                     # the tallest figure IEEE takes
# IEEE names Helvetica, Times New Roman and Arial; the later ones have the same widths, or are always there
PAPER_FONTS = ["Arial", "Helvetica", "Liberation Sans", "Nimbus Sans", "DejaVu Sans"]


@dataclass
class Choice:
    format: str = "PNG picture"
    preset: ExportPreset | None = None      # None: the size on screen
    white: bool = False                     # white background on the dark theme

    @property
    def suffix(self) -> str:
        return FORMATS[self.format][0]

    @property
    def latex(self) -> bool:
        return FORMATS[self.format][1]


class SavePlotDialog(QDialog):
    """Format, size and background of a saved plot. It opens with the plot as on screen."""

    def __init__(self, parent, dark: bool):
        super().__init__(parent)
        self.setWindowTitle("Save Plot")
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
        self.note = QLabel()
        self.note.setWordWrap(True)
        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.note)
        lay.addWidget(box)
        self.size.currentTextChanged.connect(lambda *_: self._update())
        self.format.currentTextChanged.connect(lambda *_: self._update())
        self._update()
        self.setMinimumWidth(420)

    def _update(self) -> None:
        preset = PRESETS.get(self.size.currentText())
        self.background.setEnabled(preset is None)
        if preset is not None and self.background.count() > 1:
            self.background.setCurrentText(WHITE)
        notes = []
        if preset is not None:
            notes.append(f"{preset.width_in:g} in ({preset.width_mm:.1f} mm) wide, {preset.font_pt:g} pt lettering, "
                         f"white background, pictures at {preset.dpi} dpi.")
        if FORMATS[self.format.currentText()][1]:
            notes.append("In the paper: \\input{name.pdf_tex}. The lettering takes the font of the paper.")
        self.note.setText("\n".join(notes))

    def choice(self) -> Choice:
        preset = PRESETS.get(self.size.currentText())
        return Choice(self.format.currentText(), preset, preset is None and self.background.currentText() == WHITE)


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
