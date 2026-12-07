"""Create Object From Edge: each selected edge becomes a line object; the source stays unchanged and the line
follows it when its dimensions change."""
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


def _box():
    p = Project()
    d = p.designs[0]
    d.variables["w"] = "2mm"
    d.add_object("CreateBox", "A", Position="0,0,0", XSize="w", YSize="1", ZSize="1", material="pec")
    return p, d


def _edge_along_x(p, d, obj):
    """Index of an edge of obj that runs along x (from the box at y=0, z=0)."""
    K.ensure_gmsh("edge_idx")
    ctx = K.build_design(d, d.evaluator(p))
    for i, e in enumerate(K.object_edges(ctx.built[obj])):
        a, b = (np.asarray(gmsh.model.getValue(0, abs(v), [])) for _, v in
                gmsh.model.getBoundary([(1, e)], oriented=False))
        if abs(a[1]) < 1e-9 and abs(b[1]) < 1e-9 and abs(a[2]) < 1e-9 and abs(b[2]) < 1e-9:
            return i
    raise AssertionError("no edge along x")


def _length(ctx, name):
    return sum(gmsh.model.occ.getMass(*x) for x in ctx.built[name] if x[0] == 1)


def test_object_from_edges_makes_one_line_per_edge_and_keeps_the_source():
    p, d = _box()
    e = _edge_along_x(p, d, "A")
    new = F.object_from_edges(d, "A", [e, (e + 1) % 12])
    assert new == ["A_ObjectFromEdge", "A_ObjectFromEdge1"]
    assert all(d.obj(n).dim == 1 for n in new)
    assert [h.kind for h in d.obj("A").history] == ["CreateBox"]            # source unchanged
    assert d.obj(new[0]).history[-1].kind == "KeepEdges"
    K.ensure_gmsh("edge_keep")
    ctx = K.build_design(d, d.evaluator(p))
    assert not ctx.errors
    assert sum(gmsh.model.occ.getMass(*x) for x in ctx.built["A"] if x[0] == 3) == pytest.approx(2e-9)
    assert all(x[0] == 1 for n in new for x in ctx.built[n])
    assert _length(ctx, new[0]) == pytest.approx(2e-3)
    d.variables["w"] = "5mm"                                               # the line follows the source
    K.ensure_gmsh("edge_follow")
    ctx = K.build_design(d, d.evaluator(p))
    assert _length(ctx, new[0]) == pytest.approx(5e-3)


def test_object_from_edges_copies_consumed_tools():
    p, d = _box()
    d.add_object("CreateBox", "T", Position="0.5,0.5,0.5", XSize="0.5", YSize="1", ZSize="1")
    d.obj("T").consumed_by = "A"
    d.obj("A").history.append(Command.new("Subtract", Tools="T"))
    new = F.object_from_edges(d, "A", [0])
    tool = d.obj(new[0]).history[1].props["Tools"]
    assert tool != "T" and d.obj(tool).consumed_by == new[0]
    K.ensure_gmsh("edge_tools")
    ctx = K.build_design(d, d.evaluator(p))
    assert not ctx.errors and ctx.built[new[0]]


def test_keep_edges_without_valid_edges_is_an_error():
    p, d = _box()
    d.obj("A").history.append(Command("KeepEdges", {"Edges": "99"}))
    K.ensure_gmsh("edge_bad")
    ctx = K.build_design(d, d.evaluator(p))
    assert "A" in ctx.errors


def test_modeler_create_object_from_edge(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from hertzon.gui.doc import Pick
    from hertzon.gui.main_window import MainWindow
    w = MainWindow()
    monkeypatch.setattr(w, "maybe_save", lambda *a, **k: True)
    try:
        d = w.doc.design
        d.add_object("CreateBox", "A", Position="0,0,0", XSize="2", YSize="1", ZSize="1")
        d.add_object("CreateRectangle", "R", Position="5,0,0", Axis="Z", XSize="1", YSize="1")
        w.doc.commit("model")
        w.set_mode("edge")
        w.doc.select([Pick("A", 0), Pick("A", 3), Pick("R", 1)])
        w.object_from_edges()
        app.processEvents()
        names = {o.name for o in d.objects}
        assert {"A_ObjectFromEdge", "A_ObjectFromEdge1", "R_ObjectFromEdge"} <= names
        assert [h.kind for h in d.obj("A").history] == ["CreateBox"]
        assert w.doc.selection_mode == "object"
        assert sorted(p.obj for p in w.doc.selection) == ["A_ObjectFromEdge", "A_ObjectFromEdge1",
                                                          "R_ObjectFromEdge"]
        assert not any(n in w.doc.errors for n in names)
        assert all(w.doc.tess[n].dim == 1 for n in ("A_ObjectFromEdge", "R_ObjectFromEdge"))
    finally:
        w.close()
