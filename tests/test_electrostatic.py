"""Electrostatic designs (low frequency, first stage): the schema helpers, the validation and the solver on
problems with a closed-form answer (spherical capacitor, charged floating sphere, parallel plates)."""
import json
from pathlib import Path

import numpy as np
import pytest

from hertzon.model import schema
from hertzon.model.design import Assignment, FaceRef, Project, Setup

EPS0 = 8.8541878128e-12


def _design(sphere_charge: bool = False):
    p = Project()
    d = p.designs[0]
    d.settings["SolutionType"] = "Electrostatic"
    d.add_object("CreateSphere", "Outer", CenterPosition="0,0,0", Radius="10mm", material="vacuum")
    d.add_object("CreateSphere", "Inner", CenterPosition="0,0,0", Radius="5mm", material="pec")
    if sphere_charge:
        d.excitations.append(Assignment("Q1", "Charge", {"Charge": "1pC"}, objects=["Inner"]))
    else:
        d.excitations.append(Assignment("V1", "Voltage", {"Voltage": "1V"}, objects=["Inner"]))
    d.boundaries.append(Assignment("Gnd", "Ground", {}, faces=[FaceRef("Outer", 0)]))
    return p, d


def _solve(p, d, out: Path, **props) -> dict:
    from hertzon.solver.static import StaticBridge
    st = Setup("Setup1", props=schema.defaults(schema.STATIC_SETUP))
    st.props.update(props)
    d.setups.append(st)
    StaticBridge(p, d, st, out).run()
    res = json.loads((out / "static.json").read_text())
    res["convergence"] = json.loads((out / "convergence.json").read_text())
    return res


def test_schema_helpers():
    p, d = _design()
    assert schema.is_static(d)
    assert set(schema.boundary_table(d)) == {"Ground"}
    assert set(schema.excitation_table(d)) == {"Voltage", "Charge"}
    st = Setup("Setup1")
    assert schema.setup_props(d, st) is schema.STATIC_SETUP
    assert schema.assignment_props("excitation", "Voltage")[0].name == "Voltage"
    assert schema.assignment_props("excitation", "Lumped Port") == schema.EXCITATIONS["Lumped Port"]
    d.settings["SolutionType"] = "Modal"
    assert not schema.is_static(d)
    assert schema.boundary_table(d) is schema.BOUNDARIES


def test_validation_needs_a_fixed_potential():
    from hertzon.model.validate import validate
    p, d = _design(sphere_charge=True)
    d.boundaries.clear()
    msgs = [c.message for c in validate(p, d) if c.level == "error"]
    assert any("No Voltage or Ground" in m for m in msgs)
    assert not any("No excitations defined" in m for m in msgs)       # no port needed
    p, d = _design()
    d.excitations.append(Assignment("P1", "Lumped Port", schema.defaults(schema.EXCITATIONS["Lumped Port"]),
                                    objects=["Inner"]))
    checks = validate(p, d)
    assert not any("No Voltage or Ground" in c.message for c in checks)
    assert any(c.level == "warning" and "ignores it" in c.message for c in checks)


def test_spherical_capacitor(tmp_path):
    p, d = _design()
    res = _solve(p, d, tmp_path, PercentError="0.3")
    exact = 4 * np.pi * EPS0 * 0.005 * 0.01 / 0.005
    assert res["terminals"] == ["V1"]
    assert res["capacitance"][0][0] == pytest.approx(exact, rel=0.01)
    assert res["convergence"]["static"] and res["convergence"]["quantity"] == "Delta Energy"
    assert res["energy"] == pytest.approx(0.5 * exact, rel=0.01)
    f = np.load(tmp_path / "fields_LastAdaptive.npz")
    assert {"freq_0", "layout", "E_0_1", "D_0_1", "V_0_1", "E_0_2"} <= set(f.files)
    assert float(f["V_0_1"].max()) == pytest.approx(1.0, abs=0.02)
    rows = json.loads((tmp_path / "field_sources.json").read_text())
    assert [r["kind"] for r in rows] == ["Static", "Static"]


def test_floating_charged_sphere(tmp_path):
    p, d = _design(sphere_charge=True)
    res = _solve(p, d, tmp_path)
    c = 4 * np.pi * EPS0 * 0.005 * 0.01 / 0.005
    assert res["conductor_potentials"]["Inner"] == pytest.approx(1e-12 / c, rel=0.02)
    assert "capacitance" not in res                                  # no Voltage terminal: no matrix


def test_parallel_plates_matrix(tmp_path):
    p = Project()
    d = p.designs[0]
    d.settings["SolutionType"] = "Electrostatic"
    d.add_object("CreateBox", "Diel", Position="0,0,0", XSize="20mm", YSize="20mm", ZSize="1mm", material="FR4_epoxy")
    d.add_object("CreateBox", "Top", Position="0,0,1mm", XSize="20mm", YSize="20mm", ZSize="0.1mm",
                 material="copper")
    d.add_object("CreateBox", "Bot", Position="0,0,-0.1mm", XSize="20mm", YSize="20mm", ZSize="0.1mm",
                 material="copper")
    d.add_object("CreateRegion", "Region", material="vacuum")
    d.excitations.append(Assignment("T", "Voltage", {"Voltage": "1V"}, objects=["Top"]))
    d.excitations.append(Assignment("B", "Voltage", {"Voltage": "0V"}, objects=["Bot"]))
    res = _solve(p, d, tmp_path)
    C = np.array(res["capacitance"])
    er = float(p.material("FR4_epoxy").permittivity)
    ideal = EPS0 * er * 4e-4 / 1e-3
    assert C[0, 1] == pytest.approx(C[1, 0], rel=1e-3)               # reciprocity
    assert C[0, 0] > 0 and C[0, 1] < 0
    assert C[0, 0] == pytest.approx(-C[0, 1], rel=0.02)              # no third conductor: rows sum to zero
    assert ideal < C[0, 0] < 1.15 * ideal                            # plate formula plus fringing
    assert res["charges"][0] == pytest.approx(-res["charges"][1], rel=0.02)
