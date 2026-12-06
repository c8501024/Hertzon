"""Hiding objects takes them out of the selection (#687), and picked points carry no float noise (#688)."""
import os

import numpy as np


def _app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_clean_point_sets_float_noise_to_zero():
    from hertzon.model.expr import clean_length, clean_point
    assert clean_point([2.77556e-17, -2.77556e-17, 0.0]).tolist() == [0.0, 0.0, 0.0]
    assert clean_length(-5e-8) == 0.0 and clean_length(1e-6) == 1e-6        # 1 µm is a real length
    assert clean_point([1e-3, -1e-16, 0.5]).tolist() == [1e-3, 0.0, 0.5]


def test_hidden_objects_leave_the_selection_and_drawn_points_have_no_noise(monkeypatch):
    app = _app()
    from hertzon.gui.doc import Pick
    from hertzon.gui.main_window import MainWindow
    w = MainWindow()
    monkeypatch.setattr(w, "maybe_save", lambda *a, **k: True)
    w.edit_new_primitives = False                              # no properties dialog after drawing
    try:
        w.show()
        d = w.doc.design
        d.add_object("CreateBox", "Air", Position="0,0,0", XSize="5", YSize="5", ZSize="5")
        d.add_object("CreateBox", "Box2", Position="6,0,0", XSize="1", YSize="1", ZSize="1")
        w.doc.commit("model")
        app.processEvents()
        w.doc.select([Pick("Air"), Pick("Box2")])
        w.set_visible(False)
        assert not d.obj("Air").visible and w.doc.selection == []
        w.doc.select([Pick("Air")])                            # picked in the model tree and shown again
        w.set_visible(True)
        assert d.obj("Air").visible and w.doc.selected_objects() == ["Air"]
        # #688: a box drawn from a corner snapped to the origin, with the noise of the display mesh
        n = 2.8e-17
        w._draw_finished("CreateBox", [np.array([n, -n, 0.0]), np.array([2e-3 + n, 1e-3, 0.0]),
                                       np.array([2e-3, 1e-3, 1e-3])])
        o = d.objects[-1]
        assert o.history[0].props["Position"] == "0,0,0"
    finally:
        w.close()


def test_points_in_object_coordinates_have_no_noise():
    from hertzon.model import objframe
    from hertzon.model.expr import Evaluator
    from hertzon.model.design import Design

    class A:
        faces, objects, edges, props = [], [], [], {}
    ev = Evaluator({}, model_unit="mm")
    txt = objframe.to_object_text(Design("D"), A(), [np.array([1e-17, 2e-3, -3e-18])], ev)
    assert txt == "0,2,0"
