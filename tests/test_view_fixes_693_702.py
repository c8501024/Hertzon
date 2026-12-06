"""3D view fixes: depth order and near plane of touching solids (#693), the camera after opening a design (#696),
no snapping to hidden points (#699), faces of see-through bodies pickable in face mode (#700) and the On Edge snap
(#702)."""
import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # an xcb QApplication breaks the focus of later tests


@pytest.fixture
def win(monkeypatch):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from hertzon.gui.main_window import MainWindow
    w = MainWindow()
    monkeypatch.setattr(w, "maybe_save", lambda *a, **k: True)
    w.msgs.add = lambda *a, **k: None
    w.edit_new_primitives = False
    from hertzon.gui.viewer import SNAP_MODES
    w.view.snap_modes = set(SNAP_MODES)                        # not what an earlier test left in the settings
    w.resize(1000, 800)
    w.show()
    app.processEvents()
    yield w, app
    w.close()


def _look(w, pos, focal, parallel=False):
    ren = w.view.plotter.renderer
    w.view.plotter.ren_win.SetSize(800, 600)       # the offscreen platform gives the widget no GL window size
    cam = ren.GetActiveCamera()
    cam.SetParallelProjection(parallel)
    cam.SetPosition(*pos)
    cam.SetFocalPoint(*focal)
    cam.SetViewUp(0, 1, 0)
    ren.ResetCameraClippingRange()
    w.view.plotter.render()
    return ren, cam


def test_smaller_solid_wins_the_shared_face_and_the_near_plane_follows_the_model(win):
    w, app = win
    d = w.doc.design
    d.add_object("CreateBox", "Sub", Position="-20,-20,0", XSize="40", YSize="40", ZSize="1.6")
    d.add_object("CreateBox", "Patch", Position="-5,-5,1.6", XSize="10", YSize="10", ZSize="0.035")
    d.add_object("CreateBox", "Air", Position="-30,-30,-10", XSize="60", YSize="60", ZSize="30")
    w.doc.commit("model")
    app.processEvents()
    lv = {n: w.view.actors[n].depth_level for n in ("Patch", "Sub", "Air")}
    assert lv["Patch"] < lv["Sub"] < lv["Air"] == w.view.DEPTH_LEVELS - 1
    import vtk
    f, u = vtk.reference(0.0), vtk.reference(0.0)
    w.view.actors["Air"].surface.GetMapper().GetRelativeCoincidentTopologyPolygonOffsetParameters(f, u)
    assert float(f) > 0 and float(u) > 0                       # pushed back
    # 3 mm above the patch, looking down: the near plane sits just in front of it, not at 1e-5 of the far plane.
    # The camera lies inside the air box, whose walls are far away to the sides.
    w.doc.design.obj("Air").transparency = 0.95
    w.view.restyle_all()
    ren, cam = _look(w, (0, 0, 1.635e-3 + 3e-3), (0, 0, 0))
    near, far = cam.GetClippingRange()
    assert 2.0e-3 < near < 3e-3 and far > 0.02
    # looking from the side at the board, from outside the air box: nothing in view is cut away
    ren, cam = _look(w, (0.2, 0, 0.001), (0, 0, 0.001))
    near, far = cam.GetClippingRange()
    assert near < 0.2 - 0.03                                   # in front of the air box wall at x = 30 mm


def test_opening_a_design_fits_once_and_not_again_on_the_next_edit(win):
    w, app = win
    d = w.doc.design
    d.add_object("CreateBox", "Box1", Position="0,0,0", XSize="5", YSize="5", ZSize="5")
    w.doc.commit("model")
    w.copy_design()
    names = [x.name for x in w.doc.project.designs]
    w._open_design(names[0])
    app.processEvents()
    w._open_design(names[1])
    app.processEvents()
    assert w.view._first_fit is False          # the switch fitted the view; the first edit must not fit it again
    w._open_design(names[0], fit=False)
    app.processEvents()
    assert w.view._first_fit is False


def test_see_through_body_is_pickable_in_face_mode_only(win):
    w, app = win
    d = w.doc.design
    d.add_object("CreateCylinder", "Vac", CenterPosition="0,0,0", Radius="3", Height="10")
    w.doc.commit("model")
    d.obj("Vac").transparency = 0.97
    w.view.restyle_all()
    s = w.view.actors["Vac"].surface
    assert not s.GetPickable()
    w.doc.set_selection_mode("face")
    app.processEvents()
    assert s.GetPickable()
    w.doc.set_selection_mode("object")
    app.processEvents()
    assert not s.GetPickable()


def _box_view(w, app):
    d = w.doc.design
    d.add_object("CreateBox", "Box1", Position="0,0,0", XSize="10", YSize="10", ZSize="10")
    w.doc.commit("model")
    app.processEvents()
    w.view.snap_tolerance = 4
    # from above, a little off to the side: the bottom corners show inside the top face
    ren, cam = _look(w, (0.002, 0.002, 0.06), (0.005, 0.005, 0.005))
    return ren


def test_hidden_corner_does_not_snap(win):
    w, app = win
    ren = _box_view(w, app)
    v = w.view
    hidden = np.array([0.01, 0.01, 0.0])
    D, _ = v._display_coords(hidden.reshape(1, 3))
    P, kind = v.snap_geometry(D[0])
    assert P is None or P[2] > 0.0099                          # nothing, or a point of the top face
    top = np.array([0.0, 0.0, 0.01])                           # a visible corner still snaps
    D, _ = v._display_coords(top.reshape(1, 3))
    P, kind = v.snap_geometry(D[0])
    assert kind == "vertex" and np.allclose(P, top)


def test_on_edge_snaps_onto_the_edge_after_the_other_modes(win):
    w, app = win
    _box_view(w, app)
    v = w.view
    assert "on_edge" in v.snap_modes
    q = np.array([0.0025, 0.0, 0.01])                          # a quarter along the front top edge
    D, _ = v._display_coords(q.reshape(1, 3))
    P, kind = v.snap_geometry(D[0] + np.array([0.0, 1.5]))     # 1.5 px off the line
    assert kind == "on_edge"
    assert abs(P[1]) < 1e-9 and abs(P[2] - 0.01) < 1e-9 and abs(P[0] - 0.0025) < 2e-4
    c = np.array([0.005, 0.0, 0.01])                           # the edge center still wins near it
    D, _ = v._display_coords(c.reshape(1, 3))
    P, kind = v.snap_geometry(D[0])
    assert kind == "edge_center"
    v.snap_modes.discard("on_edge")
    D, _ = v._display_coords(q.reshape(1, 3))
    assert v.snap_geometry(D[0])[1] != "on_edge"
    v.snap_modes.add("on_edge")


def test_on_edge_lies_on_the_arc_not_its_chord(win):
    w, app = win
    d = w.doc.design
    d.add_object("CreateCylinder", "Cyl", CenterPosition="0,0,0", Radius="10", Height="2")
    w.doc.commit("model")
    app.processEvents()
    v = w.view
    v.snap_tolerance = 4
    _look(w, (0, 0, 0.08), (0, 0, 0))
    a = np.radians(37.0)
    q = np.array([0.01 * np.cos(a), 0.01 * np.sin(a), 0.002])
    D, _ = v._display_coords(q.reshape(1, 3))
    P, kind = v.snap_geometry(D[0])
    assert kind == "on_edge"
    assert abs(np.hypot(P[0], P[1]) - 0.01) < 1e-9 and abs(P[2] - 0.002) < 1e-9


def test_new_snap_mode_starts_on_for_settings_that_never_saw_it(win, tmp_path):
    from PySide6.QtCore import QSettings
    w, _app = win
    s = QSettings(str(tmp_path / "h.ini"), QSettings.IniFormat)
    s.setValue("snap/modes", "grid,vertex")                    # saved by a version before On Edge
    w.settings = s
    w._restore_settings()
    assert w.view.snap_modes == {"grid", "vertex", "on_edge"}
    w.view.snap_modes = {"grid"}                               # switched off by the user: stays off
    w._save_window_settings()
    w._restore_settings()
    assert w.view.snap_modes == {"grid"}
