"""Solid metal in the 3D FEM: a trace or an inner conductor drawn as a body, of copper or of a perfect conductor with an
impedance on it. Its surface has a field on one side only. Up to 0.5.7 a Finite Conductivity boundary on such a body was
a sheet with two sides (a part of the current flowed inside), and the adaptive passes refined the inside of the metal,
where the solve has no field."""
import json
from pathlib import Path

import numpy as np
import pytest

from hertzon.model import schema
from hertzon.model.design import Assignment, FaceRef, Project, Setup

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def _copper(name: str, **on) -> Assignment:
    return Assignment(name, "Finite Conductivity", {**schema.defaults(schema.BOUNDARIES["Finite Conductivity"]),
                                                    "Material": "copper"}, **on)


def _solve(p, tmp_path, monkeypatch, passes: int = 1) -> float:
    """Loss in the metal for 1 W into the first port after that many passes."""
    from hertzon.solver import bridge
    d = p.designs[0]
    d.setups = d.setups[:1]
    d.setups[0].sweeps = []
    d.setups[0].props.update(MaximumPasses=str(passes), MinimumPasses=str(passes), MaximumDeltaS="1e-9")
    save = bridge.Bridge.save_fields

    def with_losses(self, fields, label, *a, **k):          # a closed line stores no losses, it does not radiate
        save(self, fields, label, *a, **k)
        self.save_losses(fields, label)
    monkeypatch.setattr(bridge.Bridge, "save_fields", with_losses)
    path = tmp_path / "line.hzn"
    p.save(str(path))
    assert bridge.run(str(path), d.name, d.setups[0].name, str(tmp_path / "out")) == 0
    return float(np.real(np.load(tmp_path / "out" / "losses_LastAdaptive.npz")["Ploss_0"][0, 0]))


def _lossless(p, d, body: str, er: str) -> None:
    from hertzon.model.materials import Material
    p.materials.append(Material("Lossless", permittivity=er, loss_tangent="0"))
    d.obj(body).material = "Lossless"


@pytest.mark.parametrize("given_to", ["body", "face"])
def test_loss_of_a_solid_inner_conductor(tmp_path, monkeypatch, given_to):
    """50 ohm coax line with an inner conductor of 1 mm diameter at 5 GHz: Rs / (2 pi a) per length. The boundary is
    given to the copper body, or to the bore of the dielectric that lies on a perfect one. 0.5.7 found 0.83 times the
    loss."""
    pytest.importorskip("emerge")
    p = Project.load(str(EXAMPLES / "Coax.hzn"))
    d = p.designs[0]
    d.variables["L"] = "5mm"
    _lossless(p, d, "Dielectric", "2.1")
    if given_to == "body":
        d.obj("Inner").material = "copper"
        d.boundaries.append(_copper("Cu", objects=["Inner"]))
    else:
        from hertzon.kernel import occ as K
        K.ensure_gmsh("bore")
        area = np.asarray(K.tessellate(K.build_design(d, d.evaluator(p)))["Dielectric"].face_area)
        bore = [i for i, a in enumerate(area) if a == pytest.approx(2 * np.pi * 0.5e-3 * 5e-3, rel=0.02)]
        assert len(bore) == 1
        d.boundaries.append(_copper("Cu", faces=[FaceRef("Dielectric", bore[0])]))
    loss = _solve(p, tmp_path, monkeypatch)
    Rs = np.sqrt(np.pi * 5e9 * 4e-7 * np.pi / 5.8e7)
    assert loss == pytest.approx(Rs * 5e-3 / (2 * np.pi * 0.5e-3 * 50), rel=0.05)


def _microstrip(metal: str, boundary: Assignment | None = None):
    """5 mm of a 48 ohm line, 0.21 x 0.035 mm on 0.1 mm, at 10 GHz with the trace as a box."""
    p = Project.load(str(EXAMPLES / "Microstrip.hzn"))
    d = p.designs[0]
    d.variables.update(h="0.1mm", w="0.21mm", Lsub="5mm", Wsub="1.5mm")
    d.settings["FilterAirMargin"] = "0.8mm"
    _lossless(p, d, "Substrate", "3.66")
    cu = next(b for b in d.boundaries if b.name == "Copper_Trace")
    sheet = d.obj(cu.objects[0])
    at = sheet.history[0].props
    d.objects.remove(sheet)
    d.add_object("CreateBox", name="Trace", Position=at["Position"], XSize=at["XSize"], YSize=at["YSize"],
                 ZSize="35um").material = metal
    d.boundaries = [_copper("Cu_Ground", objects=["Ground"])] + ([boundary] if boundary else [])
    d.setups[0].props["Frequency"] = "10GHz"
    return p


def test_copper_on_a_perfect_conductor_is_copper(tmp_path, monkeypatch):
    """A body of copper, and a perfect conductor with the boundary of copper on it: the same mesh, the same loss. 0.5.7
    found 0.59 times the loss for the second one."""
    pytest.importorskip("emerge")
    loss = [_solve(_microstrip(*case), tmp_path, monkeypatch)
            for case in (("copper",), ("pec", _copper("Cu", objects=["Trace"])))]
    assert loss[1] == pytest.approx(loss[0], rel=1e-6)


def test_adaptive_passes_leave_the_metal_alone(tmp_path, monkeypatch):
    """The new tetrahedra go outside the trace, as many as the percentage of those outside; inside there are only
    those that fit the finer surface. In 0.5.7 two passes made six times as many tetrahedra inside as before."""
    pytest.importorskip("emerge")
    from hertzon.solver import bridge
    from hertzon.solver.emerge_patches import conductor_tets
    refine, seen = bridge._refine_aura, []

    def watch(m, error, pct, step):
        inside = conductor_tets(m.mw)[0]
        assert len(inside) and not np.any(error[inside]) and np.any(error)
        seen.append((m.mesh.n_tets, len(inside), pct))
        return refine(m, error, pct, step)
    monkeypatch.setattr(bridge, "_refine_aura", watch)
    loss = _solve(_microstrip("copper"), tmp_path, monkeypatch, passes=3)
    stats = json.loads((tmp_path / "out" / "mesh_stats.json").read_text(encoding="utf-8"))["objects"]
    last = {r["object"]: r["tets"] for r in stats}
    meshes = [(n, k) for n, k, _ in seen] + [(last["Total"], last["Trace"])]
    assert len(meshes) == 3
    for (n0, k0), (n1, k1), (_, _, pct) in zip(meshes, meshes[1:], seen):
        assert pct == pytest.approx(30 * (1 - k0 / n0), abs=0.06)
        assert 1.2 < (n1 - k1) / (n0 - k0) < 1.45
    assert meshes[-1][1] < 3 * meshes[0][1]
    # the exact resistance of trace and ground together is 4.18 Rs per mm (moments, 2D); 0.5.7: 1.23 times the loss
    exact = np.sqrt(np.pi * 10e9 * 4e-7 * np.pi / 5.8e7) * 4177 * 5e-3 / 47.6
    assert 0.9 < loss / exact < 1.17


def _faces(m, at) -> set[int]:
    """The face tags of the solver model with that centre (mm)."""
    import gmsh
    return {t for _, t in gmsh.model.getEntities(2)
            if np.allclose(np.asarray(gmsh.model.occ.getCenterOfMass(2, t)) * 1e3, at, atol=1e-3)}


def test_faces_with_one_side(tmp_path):
    """Perfect conductors that carry a boundary, on the body or on one face, and a copper sheet with a perfect and a
    copper via on it: which of them become a void, and which faces get the one-sided impedance."""
    em = pytest.importorskip("emerge")
    from hertzon.solver import bridge as B
    from hertzon.solver.edge_loss import SheetConductor, SheetImpedance
    p = Project()
    d = p.designs[0]
    d.units = "mm"

    def box(name, material, x, y, z, a, b, c):
        d.add_object("CreateBox", name, Position=f"{x},{y},{z}", XSize=f"{a}", YSize=f"{b}",
                     ZSize=f"{c}").material = material
    box("Air", "vacuum", -5, -5, -3, 20, 20, 8)
    box("Sub", "FR4_epoxy", 0, 0, 0, 10, 10, 1)
    d.add_object("CreateRectangle", "Ground", Position="0,0,0", Axis="Z", XSize="10", YSize="10")
    box("Via_PEC", "pec", 1, 1, 0, 1, 1, 1)
    box("Via_Cu", "copper", 8, 1, 0, 1, 1, 1)
    box("Trace", "pec", 4, 1, 1, 1, 8, 1)
    box("Block", "pec", 1, 5, 1, 2, 2, 1)
    box("Resistive", "pec", 7, 5, 1, 2, 2, 1)
    d.add_object("CreateRectangle", "Port", Position="4,1,0", Axis="Y", XSize="1", ZSize="1")
    from hertzon.kernel import occ as K
    K.ensure_gmsh("one_side")
    block = K.tessellate(K.build_design(d, d.evaluator(p)))["Block"]
    top = [i for i, c in enumerate(np.asarray(block.face_center) * 1e3) if np.allclose(c, (2, 6, 2), atol=1e-3)]
    d.boundaries += [_copper("Cu_Ground", objects=["Ground"]), _copper("Cu_Trace", objects=["Trace"]),
                     _copper("Cu_Top", faces=[FaceRef("Block", top[0])]),
                     Assignment("Film", "Impedance", {"Resistance": "50", "Reactance": "0"}, objects=["Resistive"])]
    d.excitations.append(Assignment("1", "Lumped Port", {"PortNumber": "1", "Impedance": "50ohm"}, objects=["Port"]))
    st = Setup("Setup1")
    st.props.update(Frequency="1GHz", LambdaRefinement="False", CurvedElements="False")
    d.setups.append(st)
    b = B.Bridge(p, d, st, tmp_path)
    with em.Simulation("one_side", save_file=False) as m:
        b.prepare(m)
        assert b.voided == {"Trace", "Block", "Resistive"}              # a sheet on it leaves Via_PEC as it was
        from emerge._emerge.physics.microwave.bcs.boundary_conditions import PEC
        two = {t for bc in m.mw.bc.oftype(SheetConductor) for t in bc.tags}
        one = {t for bc in m.mw.bc.oftype(SheetImpedance) for t in bc.tags}
        pec = {t for bc in m.mw.bc.oftype(PEC) for t in bc.tags}
        under_pec, under_cu = _faces(m, (1.5, 1.5, 0)), _faces(m, (8.5, 1.5, 0))
        assert under_pec and under_pec <= two and under_cu and under_cu <= one
        trace, top, side = _faces(m, (4.5, 5, 2)), _faces(m, (2, 6, 2)), _faces(m, (1, 6, 1.5))
        assert trace and trace | top <= one and top and side and side <= pec
        assert two.isdisjoint(one)


def test_solutions_with_a_boundary_on_solid_metal_are_outdated(monkeypatch):
    from hertzon.model import materials
    from hertzon.solver.keys import model_key
    imp = Assignment("Z", "Impedance", {"Resistance": "1", "Reactance": "0"}, objects=["Trace"])
    cases = {"plain": (_microstrip("copper"), False), "on pec": (_microstrip("pec", imp), True),
             "copper on copper": (_microstrip("copper", _copper("Cu", objects=["Trace"])), True),
             "on a face": (_microstrip("copper", _copper("Cu", faces=[FaceRef("Trace", 0)])), True),
             "as before": (_microstrip("copper", imp), False),
             "sheet": (Project.load(str(EXAMPLES / "Microstrip.hzn")), False)}
    new = {k: model_key(p, p.designs[0], p.designs[0].setups[0]) for k, (p, _) in cases.items()}
    monkeypatch.setattr(materials, "solid_conductors", lambda *a, **k: set())          # the keys of 0.5.7
    old = {k: model_key(p, p.designs[0], p.designs[0].setups[0]) for k, (p, _) in cases.items()}
    assert {k for k in cases if new[k] != old[k]} == {k for k, (_, outdated) in cases.items() if outdated}


def test_no_hint_for_one_sided_metal_bodies():
    """The hint that one impedance carries the current of both sides is for sheets."""
    from hertzon.model.validate import validate
    hints = {}
    for name, *boundary in (("body", _copper("Cu", objects=["Trace"])), ("sheet",)):
        p = _microstrip("copper", *boundary)
        for b in p.designs[0].boundaries:
            b.props["TwoSided"] = "False"
        hints[name] = [c.message for c in validate(p, p.designs[0]) if "is one-sided" in c.message]
    assert len(hints["body"]) == len(hints["sheet"]) == 1 and "Cu_Ground" in hints["body"][0]
