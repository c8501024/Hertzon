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


# ---- DC conduction ----------------------------------------------------------------------------
def _bar(dc_terminals: bool):
    p = Project()
    d = p.designs[0]
    d.settings["SolutionType"] = "DC Conduction"
    d.add_object("CreateBox", "Bar", Position="0,0,0", XSize="10mm", YSize="1mm", ZSize="1mm", material="copper")
    if dc_terminals:
        d.add_object("CreateBox", "E1", Position="-1mm,0,0", XSize="1mm", YSize="1mm", ZSize="1mm", material="pec")
        d.add_object("CreateBox", "E2", Position="10mm,0,0", XSize="1mm", YSize="1mm", ZSize="1mm", material="pec")
        d.add_object("CreateRegion", "Region", material="vacuum")
        d.excitations.append(Assignment("T1", "Voltage", {"Voltage": "1V"}, objects=["E1"]))
        d.excitations.append(Assignment("T2", "Voltage", {"Voltage": "0V"}, objects=["E2"]))
    else:
        d.excitations.append(Assignment("I1", "Current", {"Current": "2A"}, faces=[FaceRef("Bar", 0)]))
        d.boundaries.append(Assignment("Gnd", "Ground", {}, faces=[FaceRef("Bar", 1)]))
    return p, d


def test_dc_schema():
    p, d = _bar(True)
    assert schema.is_static(d) and schema.is_dc(d)
    assert set(schema.excitation_table(d)) == {"Voltage", "Current"}
    assert schema.assignment_props("excitation", "Current")[0].name == "Current"


def test_dc_bar_between_electrodes(tmp_path):
    p, d = _bar(True)
    res = _solve(p, d, tmp_path)
    sig = float(p.material("copper").conductivity)
    R = 0.01 / (sig * 1e-6)
    G = np.array(res["conductance"])
    assert res["kind"] == "DC Conduction"
    assert G[0, 0] == pytest.approx(1 / R, rel=1e-3) and G[0, 1] == pytest.approx(-1 / R, rel=1e-3)
    assert res["resistance_reference"] == "T1" and res["resistance_terminals"] == ["T2"]
    assert res["resistance"][0][0] == pytest.approx(R, rel=1e-3)          # the insulating air carries nothing
    assert res["power"] == pytest.approx(1 / R, rel=1e-3)                 # V^2 / R with 1 V
    f = np.load(tmp_path / "fields_LastAdaptive.npz")
    assert "J_0_1" in f.files and "D_0_1" not in f.files
    J = np.abs(f["J_0_1"][:, 0])
    assert J.max() == pytest.approx(1 / R / 1e-6, rel=0.02)              # I / A in the bar


def test_dc_current_excitation(tmp_path):
    p, d = _bar(False)
    res = _solve(p, d, tmp_path)
    sig = float(p.material("copper").conductivity)
    R = 0.01 / (sig * 1e-6)
    assert res["source_potentials"]["I1"] == pytest.approx(2 * R, rel=1e-3)
    assert res["power"] == pytest.approx(4 * R, rel=1e-3)


def test_dc_validation_needs_a_conductor():
    from hertzon.model.validate import validate
    p, d = _bar(True)
    d.obj("Bar").material = "vacuum"
    assert any("No conducting material" in c.message for c in validate(p, d) if c.level == "error")


# ---- reports and parametric sweeps of static quantities ---------------------------------------
def test_static_report_quantities(tmp_path):
    from hertzon.solver.expressions import eval_trace
    from hertzon.solver.results import ResultStore
    from hertzon.solver.static_results import static_data, static_quantities, static_solutions
    p, d = _bar(True)
    _solve(p, d, tmp_path)
    st = ResultStore(tmp_path)
    assert static_solutions(st) == ["LastAdaptive", "AdaptivePasses"]
    sig = float(p.material("copper").conductivity)
    R = 0.01 / (sig * 1e-6)
    last = static_data(st, "LastAdaptive")
    assert eval_trace(last, "R(T2,T2)")[1][0] == pytest.approx(R, rel=1e-3)
    assert eval_trace(last, "G(1,2)")[1][0] == pytest.approx(-1 / R, rel=1e-3)
    assert eval_trace(last, "I(T1) * 2")[1][0] == pytest.approx(2 / R, rel=1e-3)
    assert eval_trace(last, "V(E1)")[1][0] == pytest.approx(1.0, abs=1e-6)
    passes = static_data(st, "AdaptivePasses")
    assert passes["xaxis"] == "Pass" and len(eval_trace(passes, "Power")[1]) == len(passes["freq"]) >= 2
    assert static_quantities(last, "Resistance") == ["R(T2,T2)"]
    assert static_quantities(last, "Potential") == ["V(E1)", "V(E2)"]
    with pytest.raises(ValueError):
        eval_trace(last, "G(T1,T3)")


def test_parametric_capacitance(tmp_path):
    import os
    import subprocess
    import sys
    from hertzon.model.design import ParametricSetup
    from hertzon.solver.parametric import parametric_dir, read_table
    p = Project()
    d = p.designs[0]
    d.settings["SolutionType"] = "Electrostatic"
    d.variables["g"] = "1mm"
    d.add_object("CreateBox", "Diel", Position="0,0,0", XSize="20mm", YSize="20mm", ZSize="g", material="FR4_epoxy")
    d.add_object("CreateBox", "Top", Position="0,0,g", XSize="20mm", YSize="20mm", ZSize="0.1mm", material="copper")
    d.add_object("CreateBox", "Bot", Position="0,0,-0.1mm", XSize="20mm", YSize="20mm", ZSize="0.1mm",
                 material="copper")
    d.add_object("CreateRegion", "Region", material="vacuum")
    d.excitations.append(Assignment("T", "Voltage", {"Voltage": "1V"}, objects=["Top"]))
    d.boundaries.append(Assignment("Gnd", "Ground", {}, objects=["Bot"]))
    d.setups.append(Setup("Setup1", props=schema.defaults(schema.STATIC_SETUP)))
    d.parametrics.append(ParametricSetup("Par1", sweeps=[{"variable": "g", "type": "Linear count", "start": "0.5mm",
                                                         "stop": "1mm", "step": "2"}], setups=["Setup1"],
                                         calcs=[{"calc": "C(T,T)", "solution": "Setup1 : LastAdaptive",
                                                 "func": "Value", "start": "", "stop": ""}]))
    p.save(str(tmp_path / "plates.hzn"))
    out = parametric_dir(p.path, d.name, "Par1")
    r = subprocess.run([sys.executable, "-m", "hertzon.solver.parametric", p.path, d.name, "Par1", str(out)],
                       capture_output=True, text=True, env=os.environ, timeout=600)
    assert r.returncode == 0, r.stderr[-2000:]
    C = {v["variables"]["g"]: v["calcs"]["Value(C(T,T))"] for v in read_table(out)["variations"]}
    assert C["0.5mm"] == pytest.approx(2 * C["1mm"], rel=0.05)           # C ~ 1/gap (plus fringing)
