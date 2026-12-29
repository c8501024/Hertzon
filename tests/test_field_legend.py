"""Legends of field plots (#771): a light box behind each colour bar, draggable, the place remembered."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

pv = pytest.importorskip("pyvista")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture()
def view():
    from hertzon.gui.doc import Document
    from hertzon.gui.viewer import ModelerView
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    v = ModelerView(Document())
    v.resize(800, 600)
    v.show()
    app.processEvents()
    yield v
    v.close()


def plot(v, name="Mag_E1"):
    mesh = pv.Sphere()
    mesh["f"] = mesh.points[:, 2]
    v.set_overlay(name, [(mesh, {"scalars": "f", "show_scalar_bar": True,
                                 "scalar_bar_args": {"title": "Mag_E [V/m]", "vertical": True}})])
    return dict(v.plotter.scalar_bars.items())[v.overlay_bars[name][0]]


def test_box_on_by_default_and_switchable(view):
    bar = plot(view)
    assert bar.GetDrawBackground() and bar.GetDrawFrame()
    view.set_legend_box(False)
    assert not bar.GetDrawBackground() and not bar.GetDrawFrame()


def test_drag_moves_bar_and_the_place_is_kept(view):
    bar = plot(view)
    w, h = view.plotter.renderer.GetSize()
    x0, y0 = bar.GetPosition()
    grab = (int((x0 + bar.GetWidth() / 2) * w), int((y0 + bar.GetHeight() / 2) * h))
    hit = view._bar_at(grab)
    assert hit and hit[0] == "Mag_E1"
    view._bar_drag = hit
    view._drag_bar((grab[0] - int(0.4 * w), grab[1]))
    moved = bar.GetPosition()
    assert moved[0] == pytest.approx(x0 - 0.4, abs=0.01)
    bar = plot(view)                                     # the plot is redrawn: the bar stays where it was put
    assert bar.GetPosition() == pytest.approx(moved)
    assert view._bar_at((2, 2)) is None


@pytest.mark.parametrize("width", [500, 1400])
def test_title_lies_inside_the_box(view, width):
    """A long plot name in a narrow view: the box grows with its title, so that the text never leaves the light box
    (on the dark theme it would be black on dark there); two bars do not overlap."""
    from hertzon.gui.fields import _bar
    bars = []
    for name in ("ComplexMag_Jsurf_Copper", "Gain3D"):
        mesh = pv.Sphere()
        mesh[name] = mesh.points[:, 2]
        view.set_overlay(name, [(mesh, {"scalars": name, "show_scalar_bar": True,
                                        "scalar_bar_args": _bar("ComplexMag_Jsurf" if not bars else "GainTotal", "dB")})])
        bars.append(name)
    view.resize(width, 600)                              # with the plots shown: the boxes follow
    for _ in range(3):
        QtWidgets.QApplication.instance().processEvents()
    have = dict(view.plotter.scalar_bars.items())
    bars = [have[view.overlay_bars[n][0]] for n in bars]
    w = view.plotter.renderer.GetSize()[0]
    assert abs(w - width) < 20
    for bar in bars:
        assert view._title_width(bar) < bar.GetWidth() * w
        assert 0.02 * w < bar.GetWidth() * bar.GetBarRatio() * w < 0.03 * w          # the colour strip keeps its width
    first, second = bars
    assert second.GetPosition()[0] + second.GetWidth() < first.GetPosition()[0]
    assert first.GetPosition()[0] + first.GetWidth() == pytest.approx(0.97)


def test_dark_view_has_a_dark_box_with_light_text(view, tmp_path):
    """On a dark background the box is dark and the text light, with and without the box; a figure for paper made
    from the dark view has the light box and black text, and the view is as before afterwards."""
    from hertzon.gui.view_export import ViewExport, _apply_choices, _undo_list
    from hertzon.gui.viewer import DARK_BACKGROUND
    bar = plot(view)
    texts = (bar.GetLabelTextProperty(), bar.GetTitleTextProperty())
    assert min(bar.GetBackgroundProperty().GetColor()) > 0.9 and all(max(t.GetColor()) < 0.1 for t in texts)
    view.set_appearance({"bg_bottom": DARK_BACKGROUND[0], "bg_top": DARK_BACKGROUND[1]})
    dark = lambda: (max(bar.GetBackgroundProperty().GetColor()) < 0.2                      # noqa: E731
                    and all(min(t.GetColor()) > 0.8 for t in texts))
    assert dark()
    with _undo_list() as undo:
        _apply_choices(view, ViewExport(background="white"), undo)
        assert min(bar.GetBackgroundProperty().GetColor()) > 0.9 and all(max(t.GetColor()) < 0.1 for t in texts)
    assert dark()
    view.set_legend_box(False)
    assert not bar.GetDrawBackground() and dark()
    view.set_appearance({})
    assert not dark()
