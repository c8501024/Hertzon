"""Changing a variable rebuilds only the objects that use it (#655): the key of an object holds the variables its shape
uses, directly, through other variables, through the objects its commands build (tools, sweep paths) and through the
coordinate systems."""
import pytest

from hertzon.model.design import Command, Project
from hertzon.model.expr import Evaluator, used_variables


def test_used_variables_follow_other_variables():
    v = {"a": "5mm", "b": "a*2", "c": "7mm", "$p": "b+1mm", "unused": "1"}
    assert used_variables(v, '{"Radius": "b/2", "Axis": "Z"}') == {"b": "a*2", "a": "5mm"}
    assert used_variables(v, "$p") == {"$p": "b+1mm", "b": "a*2", "a": "5mm"}
    assert used_variables(v, "no names here 2.5mm") == {}
    assert used_variables({"x": "y", "y": "x"}, "x") == {"x": "y", "y": "x"}          # circular: ends


def _design(variables):
    pytest.importorskip("gmsh")                          # object_key lives in the kernel module
    p = Project()
    d = p.designs[0]
    d.variables.update(variables)
    d.add_object("CreateBox", name="BoxA", XSize="a", YSize="1mm", ZSize="1mm")
    d.add_object("CreateBox", name="BoxB", XSize="b", YSize="1mm", ZSize="1mm")
    d.add_object("CreateBox", name="BoxC", XSize="d", YSize="1mm", ZSize="1mm")
    d.add_object("CreatePolyline", name="Path", Points="0,0,0; 0,0,len")
    d.add_object("CreateCircle", name="Profile", Radius="0.2mm")
    d.obj("Profile").history.append(Command.new("SweepAlongPath", Tools="Path"))
    return p, d


def _keys(variables):
    from hertzon.kernel.occ import object_key
    p, d = _design(variables)
    ev = Evaluator({**p.variables, **d.variables}, d.units)
    return {o.name: object_key(d, o, ev) for o in d.objects}


BASE = {"a": "1mm", "b": "2mm", "c": "3mm", "d": "a*2", "len": "5mm"}


def test_only_the_objects_that_use_a_variable_get_a_new_key():
    k0 = _keys(BASE)
    assert _keys({**BASE, "c": "9mm"}) == k0                                       # nobody uses c
    k1 = _keys({**BASE, "a": "5mm"})
    assert k1["BoxA"] != k0["BoxA"] and k1["BoxC"] != k0["BoxC"]                  # BoxC through d = a*2
    assert k1["BoxB"] == k0["BoxB"]
    k2 = _keys({**BASE, "b": "9mm"})
    assert k2["BoxB"] != k0["BoxB"] and k2["BoxA"] == k0["BoxA"] and k2["BoxC"] == k0["BoxC"]


def test_a_sweep_follows_its_path():
    # the path of a sweep is built by the sweep: a changed path must rebuild it (before only booleans were followed)
    k0 = _keys(BASE)
    k1 = _keys({**BASE, "len": "8mm"})
    assert k1["Path"] != k0["Path"] and k1["Profile"] != k0["Profile"]
    assert k1["BoxA"] == k0["BoxA"]


def test_the_document_builds_only_what_changed(monkeypatch):
    pytest.importorskip("gmsh")
    from hertzon.gui.doc import Document
    from hertzon.kernel import occ as K
    p, d = _design(BASE)
    d.add_object("CreateRegion", name="Region", Padding="10")
    doc = Document(p)
    doc.rebuild()
    assert not doc.errors, doc.errors
    built = []
    orig = K.build_design

    def spy(des, ev, names=None, **kw):
        built.extend(names or [])
        return orig(des, ev, names=names, **kw)
    monkeypatch.setattr(K, "build_design", spy)
    d.variables["c"] = "4mm"                              # used by nothing
    doc.rebuild()
    assert built == []                                    # the region too stays (same box)
    d.variables["b"] = "1.5mm"                            # BoxB, inside the box of the others
    doc.rebuild()
    assert built == ["BoxB"]
    built.clear()
    d.variables["len"] = "30mm"                           # the path grows the model: sweep, path and region
    doc.rebuild()
    assert sorted(built) == ["Path", "Profile", "Region"]
    assert not doc.errors, doc.errors
