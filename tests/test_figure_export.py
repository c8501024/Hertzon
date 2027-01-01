"""Saving a report plot with a template for a paper, and as PDF + LaTeX."""
import os
import re
from pathlib import Path

import numpy as np
import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture
def report(tmp_path):
    from test_solved_points_plot import _window
    w, _, _ = _window(tmp_path, lambda f: f)
    w.resize(1000, 600)
    yield w
    w.close()


def test_template_size_and_lettering_and_the_screen_stays(report, tmp_path):
    from matplotlib.text import Text
    from PySide6.QtGui import QImage
    from hertzon.gui.figure_export import Choice
    from hertzon.paper_export import PRESETS

    fig = report.fig
    size = fig.get_size_inches().copy()
    fig.axes[0].set_xlim(2.2, 2.6)
    fonts = sorted({t.get_fontsize() for t in fig.findobj(Text) if t.get_text()})
    single = PRESETS["IEEE_TAP_SingleColumn"]
    drawn = []
    save = fig.savefig

    def savefig(*a, **k):
        drawn.append((fig.get_size_inches().copy(), {t.get_fontsize() for t in fig.findobj(Text) if t.get_text()},
                      fig.axes[0].get_xlim()))
        save(*a, **k)

    fig.savefig = savefig
    report.save_picture(str(tmp_path / "one.png"), Choice("PNG picture", single))
    inches, sizes, xlim = drawn[0]
    assert np.isclose(inches[0], 3.5) and sizes == {9.0} and np.allclose(xlim, (2.2, 2.6))
    assert QImage(str(tmp_path / "one.png")).width() == round(3.5 * single.dpi)
    assert np.allclose(fig.get_size_inches(), size) and np.allclose(fig.axes[0].get_xlim(), (2.2, 2.6))
    assert sorted({t.get_fontsize() for t in fig.findobj(Text) if t.get_text()}) == fonts


@pytest.mark.parametrize("suffix, start", [("pdf", b"%PDF"), ("eps", b"%!PS"), ("svg", b"<?xml"), ("tif", b"II")])
def test_formats(report, tmp_path, suffix, start):
    from hertzon.gui.figure_export import FORMATS, Choice
    name = next(k for k, v in FORMATS.items() if v == (suffix, False))
    path = tmp_path / f"plot.{suffix}"
    assert report.save_picture(str(path), Choice(name)) == [str(path)]
    assert path.read_bytes().startswith(start)


def test_pdf_tex_takes_the_lettering_out_of_the_pdf(report, tmp_path):
    from hertzon.gui.figure_export import PDF_TEX, Choice
    from hertzon.paper_export import PRESETS

    pdf = tmp_path / "s_11.pdf"
    report.report.name = "S_11 of 50% #1"
    report.refresh()
    files = report.save_picture(str(pdf), Choice(PDF_TEX, PRESETS["IEEE_TAP_DoubleColumn"]))
    assert files == [str(pdf), str(tmp_path / "s_11.pdf_tex")]
    tex = Path(files[1]).read_text(encoding="utf-8")
    assert r"S\_11 of 50\% \#1" in tex and r"Freq [GHz]" in tex and r"\detokenize{s_11.pdf}" in tex
    assert r"\rotatebox{90}" in tex                                  # the y axis label
    assert len(re.findall(r"\\put\(", tex)) >= 8                     # picture, title, labels, ticks, legend
    xs = [float(x) for x, _ in re.findall(r"\\put\(([-\d.]+),([-\d.]+)\)", tex)]
    assert all(-0.05 <= x <= 1.05 for x in xs)                       # no tick labels from outside the view
    pdftotext = pytest.importorskip("shutil").which("pdftotext")
    if pdftotext:
        import subprocess
        text = subprocess.run([pdftotext, str(pdf), "-"], capture_output=True, text=True).stdout
        assert not text.strip(), text


def test_formulas_stay_formulas_in_pdf_tex():
    from hertzon.paper_export import tex_escape
    assert tex_escape(r"$S_{11}$ of patch_1") == r"$S_{11}$ of patch\_1"       # subscript, as on screen
    assert tex_escape("S_11") == r"S\_11" and tex_escape("5 $") == r"5 \$"     # no formula: as typed
    assert tex_escape(r"$\mathdefault{10^{2}}$") == r"$\mathrm{10^{2}}$"       # tick labels of a log axis
    assert tex_escape("$50% µ$") == r"$50\% \ensuremath{\mu}$"


def test_preview_and_parts_left_out(report, tmp_path):
    from PySide6.QtGui import QImage
    from hertzon.gui.figure_export import PREVIEW, SavePlotDialog

    report.report.kind = "Rectangular"
    report.refresh()
    report.markers = [float(report.fig.axes[0].get_lines()[0].get_xdata()[1])]
    report.report.props.update(bandwidth="dB(S(1,1))", bw_level="-3")
    report.refresh()
    parts = report._removable_parts()
    assert parts == ["title", "legend", "markers", "bandwidth"]     # a discrete sweep has no circles
    lines = len(report.fig.axes[0].get_lines())
    dlg = SavePlotDialog(report, False, parts, report.preview_picture)
    picture = dlg.preview.pixmap()
    assert 0 < picture.width() <= PREVIEW[0] * 2 and 0 < picture.height() <= PREVIEW[1] * 2
    assert dlg.choice().hide == frozenset()                          # everything, as on screen
    for part in ("title", "markers", "bandwidth"):
        dlg.show_parts[part].setChecked(False)
    assert dlg.choice().hide == {"title", "markers", "bandwidth"}

    drawn = []
    save = report.fig.savefig

    def savefig(*a, **k):
        ax = report.fig.axes[0]
        drawn.append((ax.get_title(), len(ax.get_lines()), [t.get_text() for t in ax.texts],
                      ax.get_legend() is not None))
        save(*a, **k)

    report.fig.savefig = savefig
    report.save_picture(str(tmp_path / "clean.png"), dlg.choice())
    title, count, texts, legend = drawn[-1]
    assert title == "" and texts == [] and legend and count < lines
    assert QImage(str(tmp_path / "clean.png")).width() > 0
    ax = report.fig.axes[0]                                          # the screen keeps everything
    assert ax.get_title() and [t.get_text() for t in ax.texts] == ["m1"] and len(ax.get_lines()) == lines
    assert report.report.props["bandwidth"] == "dB(S(1,1))" and report.markers


def test_areas_keep_their_light_colour_without_transparency():
    """EPS draws everything opaque: the area between two curves is mixed with the white behind it, as a span is."""
    from matplotlib.figure import Figure
    from hertzon.gui.figure_export import flatten_alpha
    fig = Figure()
    ax = fig.add_subplot()
    area, span = ax.fill_between([0, 1], [0, 0], [1, 2], color="#c0392b", alpha=0.14, lw=0), ax.axvspan(0, 1, color="#c0392b", alpha=0.14)
    flatten_alpha(fig)
    assert area.get_alpha() is None and np.allclose(area.get_facecolor()[0], span.get_facecolor()) and np.allclose(area.get_facecolor()[0][:3], 0.965, atol=0.09)
