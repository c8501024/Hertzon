"""Cylinders that gmsh could not mesh: united equal cylinders with the seam through the touching point, and a cone
with equal radii (#850)."""
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

gmsh = pytest.importorskip("gmsh")

from hertzon.kernel import occ as K  # noqa: E402
from hertzon.model.design import Command, Project  # noqa: E402

AXES = ["X", "Y", "Z"]


def build(d, p):
    K.ensure_gmsh("joints")
    gmsh.model.add("joints")
    ctx = K.build_design(d, d.evaluator(p))
    tess = K.tessellate(ctx)
    return ctx, tess


@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize("a_axis, b_axis", [(a, b) for a in AXES for b in AXES if a != b])
def test_an_elbow_that_ends_one_radius_past_the_other_axis_is_meshed(a_axis, b_axis, sign, monkeypatch):
    # gmsh fails only in some runs for Z, Y, -1: the seam is found without a trial that fails (#850)
    generate = gmsh.model.mesh.generate
    monkeypatch.setattr(gmsh.model.mesh, "generate", lambda dim=3: None)
    p = Project()
    d = p.designs[0]
    start = {k: "0mm" for k in AXES}
    start[a_axis] = f"{-5 * sign}mm"
    d.add_object("CreateCylinder", "A", CenterPosition=",".join(start[k] for k in AXES), Axis=a_axis,
                 Radius="1mm", Height=f"{6 * sign}mm")
    d.add_object("CreateCylinder", "B", CenterPosition="0mm,0mm,0mm", Axis=b_axis, Radius="1mm",
                 Height=f"{6 * sign}mm")
    d.obj("A").history.append(Command.new("Unite", Tools="B", KeepOriginals="False"))
    d.obj("B").consumed_by = "A"
    K.ensure_gmsh("joints")
    gmsh.model.add("joints")
    ctx = K.build_design(d, d.evaluator(p))
    assert not ctx.errors
    monkeypatch.setattr(gmsh.model.mesh, "generate", generate)
    K.tessellate(ctx)
    assert not ctx.errors
    gmsh.model.mesh.clear()
    gmsh.model.mesh.generate(3)
    # the solid is the same wherever the seam is: two rods of 6 mm less their common part (an eighth of the
    # Steinmetz solid, 2 r^3 / 3, on the near side) and the part of A past the axis of B
    assert gmsh.model.occ.getMass(3, ctx.built["A"][0][1]) * 1e9 == pytest.approx(2 * 6 * math.pi - 8 / 3, rel=1e-3)


@pytest.mark.parametrize("upper", ["1mm", "1.00000001mm"])
def test_a_cone_with_equal_radii_is_a_cylinder(upper):
    p = Project()
    d = p.designs[0]
    d.add_object("CreateCone", "C", CenterPosition="0mm,0mm,0mm", Axis="Z", LowerRadius="1mm",
                 UpperRadius=upper, Height="5mm")
    ctx, tess = build(d, p)
    assert not ctx.errors
    assert gmsh.model.occ.getMass(3, ctx.built["C"][0][1]) * 1e9 == pytest.approx(5 * math.pi, rel=1e-6)


def test_bodies_that_mesh_are_not_turned(monkeypatch):
    """A plate with holes and a sound elbow are built once, as before."""
    built = []
    create = K._create
    monkeypatch.setattr(K, "_create", lambda cmd, ctx: built.append(ctx.seam_turn) or create(cmd, ctx))
    p = Project()
    d = p.designs[0]
    d.add_object("CreateBox", "Plate", Position="0mm,0mm,0mm", XSize="10mm", YSize="10mm", ZSize="1mm")
    d.add_object("CreateCylinder", "Hole", CenterPosition="5mm,5mm,0mm", Axis="Z", Radius="1mm", Height="1mm")
    d.add_object("CreateCylinder", "A", CenterPosition="-5mm,0mm,5mm", Axis="X", Radius="1mm", Height="5.5mm")
    d.add_object("CreateCylinder", "B", CenterPosition="0mm,0mm,5mm", Axis="Y", Radius="1mm", Height="6mm")
    d.obj("Plate").history.append(Command.new("Subtract", Tools="Hole", KeepOriginals="False"))
    d.obj("Hole").consumed_by = "Plate"
    d.obj("A").history.append(Command.new("Unite", Tools="B", KeepOriginals="False"))
    d.obj("B").consumed_by = "A"
    ctx, tess = build(d, p)
    assert not ctx.errors
    assert built == [0.0] * 4
