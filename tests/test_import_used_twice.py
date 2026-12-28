"""#685: an imported body subtracted from two objects (Subtract gives the first blank a copy <tool>_tool, the last
one the tool itself) cut both objects. The first Subtract used to consume the body read from the file, and the
copy for the second was made from nothing ("Subtract produced an empty object")."""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gmsh

from hertzon.kernel import occ as K
from hertzon.model.design import Command, Design
from hertzon.model.expr import Evaluator


def _volumes(ctx):
    return {n: sum(gmsh.model.occ.getMass(d, t) for d, t in dts if d == 3) for n, dts in ctx.built.items()}


@pytest.mark.parametrize("copy_first", [True, False])
def test_an_imported_body_subtracted_from_two_objects(tmp_path, monkeypatch, copy_first):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    K.ensure_gmsh("gen")
    o = gmsh.model.occ
    o.addBox(0, 0, 0, 2, 2, 2)                 # block 1: the part, inside Air and Board
    o.addBox(10, 0, 0, 1, 1, 1)
    o.synchronize()
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    step = tmp_path / "blocks.step"
    gmsh.write(str(step))
    gmsh.option.setString("Geometry.OCCTargetUnit", "")
    gmsh.model.remove()

    d = Design("D")
    d.add_object("CreateBox", "Air", Position="-5,-5,-5", XSize="20", YSize="20", ZSize="20")
    d.add_object("CreateBox", "Board", Position="-1,-1,-1", XSize="4", YSize="4", ZSize="4")
    part = d.add_object("Import", "Part", File=str(step), Body="0")
    tool = copy.deepcopy(part)                 # what MainWindow.boolean makes for the first blank
    tool.name = "Part_tool"
    tool.consumed_by = "Air"
    part.consumed_by = "Board"
    if copy_first:
        d.objects.insert(d.objects.index(part), tool)
    else:
        d.objects.append(tool)
    d.obj("Air").history.append(Command.new("Subtract", Tools="Part_tool", KeepOriginals="False"))
    d.obj("Board").history.append(Command.new("Subtract", Tools="Part", KeepOriginals="False"))

    gmsh.model.add("t")
    try:
        ctx = K.build_design(d, Evaluator({}, model_unit="mm"))
        assert ctx.errors == {}
        v = _volumes(ctx)
        assert v["Air"] == pytest.approx((20 ** 3 - 8) * 1e-9, rel=1e-6)
        assert v["Board"] == pytest.approx((4 ** 3 - 8) * 1e-9, rel=1e-6)
        # the bodies read from the file are gone, only Air and Board are left
        assert len(gmsh.model.getEntities(3)) == 2
    finally:
        gmsh.model.remove()


def test_a_body_only_one_import_needs_is_taken_as_read(tmp_path, monkeypatch):
    """#753: no copy and no removal for it (the removal of the bodies read takes quadratic time); a body two
    Imports name, or of an object with a boolean, is still copied."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    K.ensure_gmsh("gen")
    o = gmsh.model.occ
    for x in (0, 10, 20, 30):
        o.addBox(x, 0, 0, 2, 2, 2)
    o.synchronize()
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    step = tmp_path / "blocks.step"
    gmsh.write(str(step))
    gmsh.option.setString("Geometry.OCCTargetUnit", "")
    gmsh.model.remove()

    d = Design("D")
    d.add_object("Import", "Alone", File=str(step), Body="0")
    d.add_object("Import", "Twin", File=str(step), Body="1")
    d.add_object("Import", "Other_twin", File=str(step), Body="1")
    cut = d.add_object("Import", "Cut", File=str(step), Body="2")     # body 3 of the file: no Import at all
    d.add_object("CreateBox", "Hole", Position="20,0,0", XSize="1", YSize="1", ZSize="1").consumed_by = "Cut"
    cut.history.append(Command.new("Subtract", Tools="Hole", KeepOriginals="False"))

    gmsh.model.add("t")
    try:
        ctx = K.build_design(d, Evaluator({}, model_unit="mm"))
        assert ctx.errors == {}
        (bodies,) = ctx.imports.values()
        assert [b is None for b in bodies] == [True, False, False, False]
        v = _volumes(ctx)
        assert v["Alone"] == pytest.approx(8e-9, rel=1e-6) and v["Cut"] == pytest.approx(7e-9, rel=1e-6)
        assert v["Twin"] == pytest.approx(8e-9, rel=1e-6) and v["Other_twin"] == pytest.approx(8e-9, rel=1e-6)
        # nothing read from the file is left over: one solid per object, and no loose faces
        assert len(gmsh.model.getEntities(3)) == 4
        assert len(gmsh.model.getEntities(2)) == 3 * 6 + 9
    finally:
        gmsh.model.remove()
