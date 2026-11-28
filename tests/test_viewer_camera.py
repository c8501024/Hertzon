"""The camera: pan, orthographic view, clipping range, view cube, wheel zoom."""
from PySide6.QtWidgets import QApplication


def _cylinders_window():
    import numpy as np
    app = QApplication.instance() or QApplication([])
    import hertzon.gui.main_window as MW
    w = MW.MainWindow()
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


def test_dragging_the_view_cube_rotates_the_view_and_a_click_still_snaps_to_a_side():
    import numpy as np
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    QApplication.instance() or QApplication([])
    import hertzon.gui.main_window as MW
    w = MW.MainWindow()
    w.resize(1400, 900)
    w.show()
    QApplication.processEvents()
    v = w.view
    wi = v.plotter.interactor
    cx, cy = 0.94 * wi.width(), (1 - 0.89) * wi.height()

    def ev(t, x, y, btn=Qt.LeftButton, btns=Qt.LeftButton):
        return QMouseEvent(t, QPointF(x, y), QPointF(x, y), btn, btns, Qt.NoModifier)

    def cam():
        return np.array(v.plotter.camera.position)
    p0 = cam()
    assert v.eventFilter(wi, ev(QEvent.MouseButtonPress, cx, cy))
    for i in range(1, 12):
        v.eventFilter(wi, ev(QEvent.MouseMove, cx - i * 8, cy + i * 3, Qt.NoButton, Qt.LeftButton))
    assert v.eventFilter(wi, ev(QEvent.MouseButtonRelease, cx - 88, cy + 33))
    p1 = cam()
    assert np.linalg.norm(p1 - p0) > 1e-6                      # the drag turned the camera
    assert not v._cube_drag and v._rot_last is None and "left" not in v._navigating
    v.eventFilter(wi, ev(QEvent.MouseButtonPress, cx, cy))
    v.eventFilter(wi, ev(QEvent.MouseButtonRelease, cx, cy))
    assert np.linalg.norm(cam() - p1) > 1e-6                   # a click without a drag turns to that side


def test_the_near_plane_does_not_cut_the_part_when_zoomed_in_inside_a_large_scene():
    """A small part in a large radiation box and grid: VTK puts the near plane at 1 % of the far one, and the part, which
    reaches toward the camera from the focal point on its surface, was clipped away when zoomed in."""
    import numpy as np
    import vtk
    from hertzon.gui.viewer import keep_focal_plane_in_view

    def box(b):
        s = vtk.vtkCubeSource()
        s.SetBounds(*b)
        m = vtk.vtkPolyDataMapper()
        m.SetInputConnection(s.GetOutputPort())
        a = vtk.vtkActor()
        a.SetMapper(m)
        return a
    ren = vtk.vtkRenderer()
    ren.AddObserver("ResetCameraClippingRangeEvent", lambda *a: keep_focal_plane_in_view(ren))
    part = (-0.002, 0.002, -0.002, 0.002, -0.005, 0.005)
    for b in (part, (-0.2, 0.2, -0.2, 0.2, -0.2, 0.2), (-0.2, 0.2, -0.2, 0.2, 0, 0)):
        ren.AddActor(box(b))
    cam = ren.GetActiveCamera()
    tgt = np.array([0.002, 0, 0])
    d = np.array([1, -1, 0.7]) / np.linalg.norm([1, -1, 0.7])
    for dist in (0.1, 0.02, 0.005):
        cam.SetFocalPoint(*tgt)
        cam.SetPosition(*(tgt + d * dist))
        cam.SetViewUp(0, 0, 1)
        ren.ResetCameraClippingRange()
        near, far = cam.GetClippingRange()
        corners = np.array([[x, y, z] for x in part[:2] for y in part[2:4] for z in part[4:]])
        depth = (corners - np.array(cam.GetPosition())) @ np.array(cam.GetDirectionOfProjection())
        assert near <= depth[depth > 0].min() and far >= depth.max(), dist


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


def test_the_near_plane_does_not_cut_a_tube_wall_next_to_the_camera_in_a_large_scene():
    """VTK keeps the near plane at 0.1 % of the far one; with a 400 mm air box around a tube the wall 5 mm from the camera was cut."""
    app, w, ren, np = _cylinders_window()
    w.des.add_object("CreateBox", name="Air", material="air", Position="-200mm,-200mm,-200mm", XSize="400mm", YSize="400mm", ZSize="400mm")
    w.des.obj("Air").transparency = 0.9
    w.doc.commit("model")
    app.processEvents()
    cam = ren.GetActiveCamera()
    cp = np.array([0.0, -0.017, -0.02])
    cam.SetPosition(*cp)
    cam.SetFocalPoint(0.0, 0.0, 0.03)
    cam.SetViewUp(0, 1, 0)
    ren.ResetCameraClippingRange()
    near, far = cam.GetClippingRange()
    pts = np.asarray(w.view.actors["Outer"].mesh.points, float)
    depth = (pts - cp) @ np.array(cam.GetDirectionOfProjection())
    assert near <= depth[depth > 0].min(), (near, depth[depth > 0].min())


def test_the_wheel_zooms_about_the_view_centre_and_keeps_the_focal_plane_at_the_model():
    """The focal plane stays through the model centre, so a pan follows
    the model however often the wheel was used (the zoom toward the cursor left it on the nearest wall)."""
    app, w, ren, np = _cylinders_window()
    cam = ren.GetActiveCamera()
    w.view.fit_all()
    app.processEvents()
    c = (lambda b: (b[:3] + b[3:]) / 2)(np.array(w.doc.model_bbox(), float))
    dist = lambda: float(np.dot(c - np.array(cam.GetPosition()), np.array(cam.GetDirectionOfProjection())))   # noqa: E731
    d0 = dist()
    for _ in range(5):
        w.view.zoom_about_centre(1.2)
    assert abs(dist() - d0 / 1.2 ** 5) < 1e-9 * d0 and abs(cam.GetDistance() - dist()) < 1e-9 * d0
    for _ in range(5):
        w.view.zoom_about_centre(1 / 1.2)
    assert abs(dist() - d0) < 1e-9 * d0                                              # in and out again: back where it was
    w.view.set_orthographic(True)
    s0 = cam.GetParallelScale()
    w.view.zoom_about_centre(1.2)
    assert abs(cam.GetParallelScale() - s0 / 1.2) < 1e-12 * s0


def test_the_wheel_zooms_toward_the_cursor_unless_the_option_asks_for_the_centre(monkeypatch):
    from hertzon.gui import view_options
    app, w, ren, np = _cylinders_window()
    calls = []
    monkeypatch.setattr(w.view, "zoom_at_cursor", lambda f, pos=None: calls.append("cursor"))
    monkeypatch.setattr(w.view, "zoom_about_centre", lambda f: calls.append("centre"))
    monkeypatch.setattr(view_options, "enabled", lambda key, default=None: False)
    w.view.wheel_zoom(1.2)
    monkeypatch.setattr(view_options, "enabled", lambda key, default=None: key == "view/wheel_zoom_about_centre")
    w.view.wheel_zoom(1.2)
    assert calls == ["cursor", "centre"]
