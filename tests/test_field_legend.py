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
