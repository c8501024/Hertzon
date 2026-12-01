"""Create Object From Face and Connect on faces: new objects from faces, the source objects stay unchanged."""
import os
import sys
from pathlib import Path

import gmsh
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hertzon.kernel import occ as K  # noqa: E402
from hertzon.model import faces as F  # noqa: E402
from hertzon.model.design import Command, Project  # noqa: E402


def _two_boxes():
    p = Project()
    d = p.designs[0]
    d.add_object("CreateBox", "A", Position="0,0,0", XSize="2", YSize="2", ZSize="2", material="pec")
    d.add_object("CreateBox", "B", Position="5,0.5,0.5", XSize="1", YSize="1", ZSize="1")
    return p, d


def _face_at_x(p, d, obj, x):
    """Index of the face of obj whose centre lies at x (mm)."""
    K.ensure_gmsh("faces_idx")
    ctx = K.build_design(d, d.evaluator(p))
    for i, f in enumerate(K.object_faces(ctx.built[obj])):
        if abs(gmsh.model.occ.getCenterOfMass(2, f)[0] - x * 1e-3) < 1e-9:
            return i
    raise AssertionError(f"no face of {obj} at x={x}")


def _volume(ctx, name):
    return sum(gmsh.model.occ.getMass(*x) for x in ctx.built[name] if x[0] == 3)


def test_connect_faces_of_two_solids_makes_a_new_solid():
    p, d = _two_boxes()
    fa, fb = _face_at_x(p, d, "A", 2), _face_at_x(p, d, "B", 5)
    name = F.connect_faces(d, [("A", fa), ("B", fb)])
    assert name == "A_B_Connect" and d.obj(name).dim == 3 and d.obj(name).material == "pec"
    tool = d.obj(name).history[-1].props["Tools"]
    assert d.obj(tool).consumed_by == name
    K.ensure_gmsh("faces_connect")
    ctx = K.build_design(d, d.evaluator(p))
    assert not ctx.errors
    assert _volume(ctx, "A") == pytest.approx(8e-9) and _volume(ctx, "B") == pytest.approx(1e-9)
    # frustum from a 2x2 to a 1x1 square over 3 mm: h/3 (A1 + A2 + sqrt(A1 A2))
    assert _volume(ctx, name) == pytest.approx(3e-3 / 3 * (4e-6 + 1e-6 + 2e-6), rel=1e-6)


def test_connect_follows_variables_and_two_faces_of_one_object():
    p, d = _two_boxes()
    d.variables["gap"] = "3mm"
    d.obj("B").history[0].props["Position"] = "2mm+gap,0.5,0.5"
    fa, fb = _face_at_x(p, d, "A", 2), _face_at_x(p, d, "B", 5)
    name = F.connect_faces(d, [("A", fa), ("B", fb)], ruled=True)
    assert d.obj(name).history[-1].props["Ruled"] == "True"
    d.variables["gap"] = "6mm"                                        # the copies use the same expressions
    K.ensure_gmsh("faces_follow")
    ctx = K.build_design(d, d.evaluator(p))
    assert _volume(ctx, name) == pytest.approx(6e-3 / 3 * 7e-6, rel=1e-6)
    f0, f1 = _face_at_x(p, d, "B", 8), _face_at_x(p, d, "B", 9)
    with pytest.raises(ValueError):
        F.face_profiles([("B", f0)])
    assert F.face_profiles([("B", f0), ("B", f1)]) == [("B", [f0]), ("B", [f1])]


def test_object_from_faces_keeps_the_source():
    p, d = _two_boxes()
    d.add_object("CreateBox", "T", Position="0.5,0.5,1", XSize="1", YSize="1", ZSize="1")
    d.obj("T").consumed_by = "A"
    d.obj("A").history.append(Command.new("Subtract", Tools="T"))
    fa = _face_at_x(p, d, "A", 2)
    new = F.object_from_faces(d, "A", [fa])
    assert new == ["A_ObjectFromFace"] and d.obj(new[0]).dim == 2
    assert d.obj("A").history[-1].kind == "Subtract"                 # source unchanged
    tool = d.obj(new[0]).history[1].props["Tools"]
    assert tool != "T" and d.obj(tool).consumed_by == new[0]         # own copy of the Subtract tool
    K.ensure_gmsh("faces_keep")
    ctx = K.build_design(d, d.evaluator(p))
    assert not ctx.errors
    assert _volume(ctx, "A") == pytest.approx(7e-9)
    assert sum(gmsh.model.occ.getMass(*x) for x in ctx.built[new[0]]) == pytest.approx(4e-6)
    c = np.asarray(gmsh.model.occ.getCenterOfMass(*ctx.built[new[0]][0]))
    assert c == pytest.approx([2e-3, 1e-3, 1e-3])


def test_modeler_connect_with_faces_selected(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from hertzon.gui.doc import Pick
    from hertzon.gui.main_window import MainWindow
    w = MainWindow()
    monkeypatch.setattr(w, "maybe_save", lambda *a, **k: True)
    try:
        d = w.doc.design
        d.add_object("CreateBox", "A", Position="0,0,0", XSize="2", YSize="2", ZSize="2")
        d.add_object("CreateBox", "B", Position="5,0.5,0.5", XSize="1", YSize="1", ZSize="1")
        w.doc.commit("model")
        fa, fb = _face_at_x(w.doc.project, d, "A", 2), _face_at_x(w.doc.project, d, "B", 5)
        w.set_mode("face")
        w.doc.select([Pick("A", fa), Pick("B", fb)])
        w.two_object_op("Connect")
        app.processEvents()
        assert "A_B_Connect" in {o.name for o in d.objects}
        assert [h.kind for h in d.obj("A").history] == ["CreateBox"]
        assert w.doc.selection_mode == "object" and [p.obj for p in w.doc.selection] == ["A_B_Connect"]
        assert "A_B_Connect" not in w.doc.errors
    finally:
        w.close()


@pytest.mark.parametrize("pos_b", ["5,0.5,0.5", "5,3,2"])
def test_connect_faces_facing_each_other_is_not_twisted(pos_b):
    """Facing faces of two solids have opposite normals; the loft must not twist (also off axis)."""
    p, d = _two_boxes()
    d.obj("B").history[0].props["Position"] = pos_b
    name = F.connect_faces(d, [("A", _face_at_x(p, d, "A", 2)), ("B", _face_at_x(p, d, "B", 5))])
    K.ensure_gmsh("faces_oblique")
    ctx = K.build_design(d, d.evaluator(p))
    assert _volume(ctx, name) == pytest.approx(3e-3 / 3 * 7e-6, rel=1e-6)


def test_connect_end_faces_of_two_cylinders():
    """A taper between the facing end faces of two coaxial cylinders is a frustum."""
    p = Project()
    d = p.designs[0]
    d.add_object("CreateCylinder", "C1", CenterPosition="0,0,0", Axis="X", Radius="1", Height="2")
    d.add_object("CreateCylinder", "C2", CenterPosition="5,0,0", Axis="X", Radius="0.5", Height="2")
    name = F.connect_faces(d, [("C1", _face_at_x(p, d, "C1", 2)), ("C2", _face_at_x(p, d, "C2", 5))])
    K.ensure_gmsh("faces_cyl")
    ctx = K.build_design(d, d.evaluator(p))
    assert not ctx.errors
    assert _volume(ctx, name) == pytest.approx(np.pi * 3e-3 / 3 * (1 + 0.25 + 0.5) * 1e-6, rel=1e-6)


@pytest.mark.parametrize("facing", [False, True])
def test_connect_square_to_circle_is_not_pinched(facing):
    """A square sheet lofted to a circle: the circle is split at the square's corners, so the loft lies between
    the frustum of the inscribed circle and the frustum of the squares (it used to pinch: -2 mm³)."""
    p = Project()
    d = p.designs[0]
    d.add_object("CreateRectangle", "R", Position="2,0,0", Axis="X", YSize="2", ZSize="2")
    if facing:
        d.add_object("CreateCylinder", "C", CenterPosition="5,1,1", Axis="X", Radius="0.5", Height="2")
        name = F.connect_faces(d, [("R", 0), ("C", _face_at_x(p, d, "C", 5))])
    else:
        d.add_object("CreateCircle", "C", CenterPosition="5,1,1", Axis="X", Radius="0.5")
        d.obj("C").consumed_by = name = "R"
        d.obj("R").history.append(Command.new("Connect", Tools="C"))
    K.ensure_gmsh("faces_circle")
    ctx = K.build_design(d, d.evaluator(p))
    assert not ctx.errors
    v = _volume(ctx, name)
    assert 3e-3 / 3 * (np.pi + np.pi / 4 + np.pi / 2) * 1e-6 < v < 3e-3 / 3 * (4 + 1 + 2) * 1e-6
