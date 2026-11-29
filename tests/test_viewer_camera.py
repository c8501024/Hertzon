"""Camera: panning after a wheel zoom and the orthographic view (#620)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # an xcb QApplication breaks the focus of later tests
import pytest
from PySide6.QtWidgets import QApplication

_OPEN = []


@pytest.fixture(autouse=True)
def _close_windows():
    """The shown windows of these tests would keep the focus and break later tests that type into widgets."""
    yield
    while _OPEN:
        w = _OPEN.pop()
        w.hide()                # close() would ask to save the project
    QApplication.processEvents()


def _cylinders_window():
    import numpy as np
    app = QApplication.instance() or QApplication([])
    import hertzon.gui.main_window as MW
    w = MW.MainWindow()
    _OPEN.append(w)
    w.resize(900, 700)
    w.show()
    w.msgs.add = lambda *a, **k: None
    w.des.add_object("CreateCylinder", name="Outer", material="copper", CenterPosition="0,0,-30mm", Axis="Z", Radius="12mm", Height="60mm")
    w.des.add_object("CreateCylinder", name="Inner", material="copper", CenterPosition="0,0,-30mm", Axis="Z", Radius="3mm", Height="60mm")
    w.doc.commit("model")
    app.processEvents()
    ren = w.view.plotter.renderer
    rw = w.view.plotter.render_window
    rw.SetOffScreenRendering(1)
    rw.SetSize(900, 700)
    return app, w, ren, np


def test_panning_moves_the_model_with_the_mouse_also_when_the_focal_plane_sits_next_to_the_camera():
    """The wheel zoom can leave the focal plane right in front of the camera; VTK's pan then moved the model by the focal
    distance over the model distance of the mouse movement (0 px for 100 px after some work). A pan starts with the focal plane
    through the surface under the cursor."""
    from hertzon.gui.viewer import world_to_display
    app, w, ren, np = _cylinders_window()
    cam = ren.GetActiveCamera()
    centre = np.zeros(3)
    cam.SetFocalPoint(*centre)
    cam.SetPosition(0.07, -0.06, 0.04)
    cam.SetViewUp(0, 0, 1)
    ren.ResetCameraClippingRange()
    dop = np.array(cam.GetDirectionOfProjection())
    cam.SetFocalPoint(*(np.array(cam.GetPosition()) + dop * 0.05e-3))          # as left by the wheel: 0.05 mm in front
    ren.ResetCameraClippingRange()
    iren = w.view.plotter.iren.interactor
    x0, y0 = world_to_display(ren, centre)
    before = world_to_display(ren, centre)
    iren.SetEventPosition(int(x0), int(y0))
    iren.SetLastEventPosition(int(x0), int(y0))
    w.view._start_pan()
    iren.SetLastEventPosition(int(x0), int(y0))
    iren.SetEventPosition(int(x0) + 100, int(y0))
    w.view.style.OnMouseMove()
    w.view.style.OnMiddleButtonUp()
    moved = abs(world_to_display(ren, centre)[0] - before[0])
    assert 70 < moved < 130, moved                                                 # the model follows the mouse (100 px)


def test_orthographic_after_the_focal_plane_collapsed_still_shows_the_model():
    """Orthographic took its window from the focal distance; the wheel zoom leaves the focal plane on a surface right in front of
    the camera (0.05 mm), so the window was 0.03 mm wide and the view empty. The model decides then."""
    app, w, ren, np = _cylinders_window()
    cam = ren.GetActiveCamera()
    w.view.fit_all()
    app.processEvents()
    cp = np.array(cam.GetPosition())
    dop = np.array(cam.GetDirectionOfProjection())
    cam.SetFocalPoint(*(cp + dop * 0.05e-3))
    ren.ResetCameraClippingRange()
    w.view.set_orthographic(True)
    b = np.array(w.doc.model_bbox(), float)
    size = float(np.linalg.norm(b[3:] - b[:3]))
    assert cam.GetParallelProjection() and cam.GetParallelScale() > 0.2 * size, cam.GetParallelScale() / size
    near, far = cam.GetClippingRange()
    depth = (np.array([[x, y, z] for x in (b[0], b[3]) for y in (b[1], b[4]) for z in (b[2], b[5])]) - np.array(cam.GetPosition())) @ np.array(cam.GetDirectionOfProjection())
    assert near <= depth.min() and far >= depth.max()                                # the model lies inside the clipping range
