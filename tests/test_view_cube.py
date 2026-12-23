"""Navigation cube (#756): faces, edges and corners turn the view, a drag rotates it, buttons zoom, fit and pan."""
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

pv = pytest.importorskip("pyvista")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import QPoint, Qt                        # noqa: E402
from PySide6.QtTest import QTest                             # noqa: E402

from hertzon.gui import viewcube as C                        # noqa: E402


def make_view():
    from hertzon.gui.doc import Document
    from hertzon.gui.viewer import ModelerView
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    v = ModelerView(Document())
    v.resize(900, 650)
    v.show()
    app.processEvents()
    v.view("front")
    v.plotter.render()
    return v


@pytest.fixture()
def view():
    v = make_view()
    yield v
    v.close()


def direction(v):
    """Unit vector from the model to the camera."""
    d = -np.array(v.plotter.camera.GetDirectionOfProjection())
    return d / np.linalg.norm(d)


def where(v, part):
    """A widget position on the given part of the cube as the camera sees it now."""
    left, top, side = v.cube.square()
    found = [(x, y) for x in np.arange(left, left + side) for y in np.arange(top, top + side)
             if v.cube.target(x, y) == ("part", part)]
    assert found, f"part {part} is not visible"
    x, y = np.mean(found, axis=0)
    return QPoint(int(round(x)), int(round(y)))


def button(v, name):
    x, y, w, h = v.cube.button_rects()[name]
    return QPoint(int(x + w / 2), int(y + h / 2))


def click(v, pos):
    QTest.mouseClick(v.plotter.interactor, Qt.LeftButton, Qt.NoModifier, pos)


def test_every_part_of_the_cube_is_a_flat_polygon_that_a_ray_along_its_normal_meets():
    assert [sum(map(abs, p)) for p in C.PARTS].count(1) == 6 and len(C.PARTS) == 26
    for part in C.PARTS:
        pts, n = C.polygon(part), np.array(part, float) / np.linalg.norm(part)
        assert np.ptp(pts @ n) == pytest.approx(0, abs=1e-12)
        assert C.hit(pts.mean(axis=0) + 5 * n, -n) == part
    assert C.hit((5, 5, 5), (0, 0, -1)) is None


def test_click_on_face_edge_and_corner(view):
    click(view, where(view, (0, -1, 0)))                     # the face in front
    assert direction(view) == pytest.approx((0, -1, 0), abs=1e-6)
    click(view, where(view, (1, -1, 0)))                     # its right edge
    assert direction(view) == pytest.approx(np.array((1, -1, 0)) / np.sqrt(2), abs=1e-6)
    click(view, where(view, (1, -1, 1)))                     # a corner
    assert direction(view) == pytest.approx(np.array((1, -1, 1)) / np.sqrt(3), abs=1e-6)
    click(view, where(view, (0, 0, 1)))
    assert direction(view) == pytest.approx((0, 0, 1), abs=1e-6)


def test_drag_on_the_cube_rotates_without_jumping_to_a_face(view):
    start = where(view, (0, -1, 0))
    w = view.plotter.interactor
    QTest.mousePress(w, Qt.LeftButton, Qt.NoModifier, start)
    for step in range(1, 6):
        QTest.mouseMove(w, start + QPoint(-8 * step, 0))
    QTest.mouseRelease(w, Qt.LeftButton, Qt.NoModifier, start + QPoint(-40, 0))
    d = direction(view)
    angle = np.degrees(np.arccos(np.clip(d @ (0, -1, 0), -1, 1)))
    assert 5 < angle < 40 and abs(d[2]) < 1e-6              # turned about Z by the drag
    assert view._rot_last is None and view._cube_press is None


def test_buttons_zoom_fit_and_pan(view):
    cam = view.plotter.camera
    view.set_orthographic(True)
    s = cam.GetParallelScale()
    click(view, button(view, "zoom_in"))
    assert cam.GetParallelScale() == pytest.approx(s / 1.25)
    click(view, button(view, "zoom_out"))
    assert cam.GetParallelScale() == pytest.approx(s)
    focal = np.array(cam.GetFocalPoint())
    start, w = button(view, "pan"), view.plotter.interactor
    QTest.mousePress(w, Qt.LeftButton, Qt.NoModifier, start)
    for step in range(1, 6):
        QTest.mouseMove(w, start + QPoint(-20 * step, 0))
    QTest.mouseRelease(w, Qt.LeftButton, Qt.NoModifier, start + QPoint(-100, 0))
    moved = np.array(cam.GetFocalPoint()) - focal
    pixel = 2 * cam.GetParallelScale() / w.height()
    assert moved == pytest.approx((100 * pixel, 0, 0), rel=0.03, abs=1e-9)     # the model follows the mouse
    assert view.nav_mode == ""
    click(view, button(view, "fit"))
    assert np.array(cam.GetFocalPoint()) == pytest.approx(focal, abs=1e-9)
    click(view, button(view, "pan"))                         # a click switches the Pan mode on and off
    assert view.nav_mode == "pan"
    click(view, button(view, "pan"))
    assert view.nav_mode == ""


def test_settings_size_position_and_hidden(view):
    left, top, side = view.cube.square()
    assert side == C.SIZES["Medium"] and top == C.MARGIN
    view.set_cube(position="Top left", size="Large")
    assert view.cube.square() == (C.MARGIN, C.MARGIN, C.SIZES["Large"])
    view.set_cube(position="Bottom right", buttons=False)
    assert view.cube.button_rects() == {}
    left, top, side = view.cube.square()
    height = view.plotter.render_window.GetSize()[1] / view.plotter.interactor.devicePixelRatioF()
    assert top + side == pytest.approx(height - C.MARGIN)
    assert view.cube.target(left + side / 2, top + side / 2) == ("part", (0, -1, 0))
    view.set_cube(show=False)
    assert view.cube.target(left + side / 2, top + side / 2) is None


def picture_check():
    """The cube is in the screenshot (exports show the view as it is) and gone when it is switched off."""
    view = make_view()

    def corner():
        view.plotter.render()
        img = view.plotter.screenshot(return_img=True)
        return img[:140, -140:].astype(int)
    shown = corner()
    view.set_cube(show=False)
    assert np.abs(shown - corner()).max() > 60
    view.set_cube(show=True)
    assert np.abs(shown - corner()).max() < 5
    view.close()


def test_the_cube_is_in_the_picture():
    # in its own process: other test files put the whole run on Qt's "offscreen" platform, which draws no 2D items
    env = dict(os.environ)
    env.pop("QT_QPA_PLATFORM", None)
    if sys.platform.startswith("linux"):
        env["QT_QPA_PLATFORM"] = "xcb"
    r = subprocess.run([sys.executable, __file__], env=env, capture_output=True, text=True, timeout=180)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-4000:]


def test_the_cube_is_off_while_drawing(view):
    before = direction(view)
    view.start_draw("CreateBox")
    click(view, where(view, (1, -1, 0)))                     # a point of the box, not a view change
    assert direction(view) == pytest.approx(before)


def test_options_dialog_sets_the_cube(view, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from hertzon.gui import dialogs
    from hertzon.gui.main_window import MainWindow
    w = MainWindow()
    try:
        w.settings = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
        dlg = dialogs.OptionsDialog(w, w)
        dlg.cube_size.setCurrentText("Off")
        dlg.apply()
        assert not w.view.cube.settings["show"] and w.view.cube.settings["size"] == "Medium"
        dlg = dialogs.OptionsDialog(w, w)
        assert dlg.cube_size.currentText() == "Off"           # read back from the settings
        dlg.cube_size.setCurrentText("Small")
        dlg.cube_position.setCurrentText("Top left")
        dlg.cube_buttons.setChecked(False)
        dlg.apply()
        assert w.view.cube.settings == {"show": True, "size": "Small", "position": "Top left", "buttons": False}
    finally:
        monkeypatch.setattr(w, "maybe_save", lambda *a, **k: True)
        w.close()
        w.deleteLater()


if __name__ == "__main__":
    picture_check()
    sys.stdout.flush()
    os._exit(0)            # as in conftest.py: Qt and VTK can crash while the interpreter tears them down
