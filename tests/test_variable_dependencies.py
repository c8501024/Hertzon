"""Changing one variable rebuilds only the objects that depend on it (the key of an object holds the variables it uses)."""
import pytest

from hertzon.model.design import Project
from hertzon.model.expr import Evaluator, used_variables


def test_used_variables_follow_other_variables():
    v = {"a": "5mm", "b": "a*2", "c": "7mm", "$p": "b+1mm", "unused": "1"}
    assert used_variables(v, '{"Radius": "b/2", "Axis": "Z"}') == {"b": "a*2", "a": "5mm"}
    assert used_variables(v, "$p") == {"$p": "b+1mm", "b": "a*2", "a": "5mm"}
    assert used_variables(v, "no names here 2.5mm") == {}
    assert used_variables({"x": "y", "y": "x"}, "x") == {"x": "y", "y": "x"}          # circular: ends


def _keys(variables):
    pytest.importorskip("gmsh")                         # object_key lives in the kernel module
    from hertzon.kernel.occ import object_key
    p = Project()
    d = p.designs[0]
    d.variables.update(variables)
    d.add_object("CreateBox", name="BoxA", XSize="a", YSize="1mm", ZSize="1mm")
    d.add_object("CreateBox", name="BoxB", XSize="b", YSize="1mm", ZSize="1mm")
    d.add_object("CreateBox", name="BoxC", XSize="d", YSize="1mm", ZSize="1mm")
    ev = Evaluator({**p.variables, **d.variables}, d.units)
    return {o.name: object_key(d, o, ev) for o in d.objects}


def test_only_the_objects_that_use_a_variable_get_a_new_key():
    base = {"a": "1mm", "b": "2mm", "c": "3mm", "d": "a*2"}
    k0 = _keys(base)
    assert _keys({**base, "c": "9mm"}) == k0                                       # nobody uses c
    k1 = _keys({**base, "a": "5mm"})
    assert k1["BoxA"] != k0["BoxA"] and k1["BoxC"] != k0["BoxC"]                  # BoxC through d = a*2
    assert k1["BoxB"] == k0["BoxB"]
    k2 = _keys({**base, "b": "9mm"})
    assert k2["BoxB"] != k0["BoxB"] and k2["BoxA"] == k0["BoxA"] and k2["BoxC"] == k0["BoxC"]
