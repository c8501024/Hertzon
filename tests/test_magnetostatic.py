"""Magnetostatic designs: the schema helpers, the validation, the solver on problems with a closed-form answer
(coax inductance, the axial field of a permanent magnet, two coupled rings), the report quantities and the fields
of the plots."""
import json
from pathlib import Path

import numpy as np
import pytest

from hertzon.model import schema
from hertzon.model.design import Assignment, FaceRef, Project, Setup

MU0 = 4e-7 * np.pi


def _coil(**kw):
    props = schema.defaults(schema.MS_EXCITATIONS["Coil"])
    props.update(kw)
    return props


def _coax():
    """Copper wire (radius 2 mm) on the axis of a 10 mm cylinder, 10 mm long; the current enters at one end face
    of the wire and leaves at the other, the outer faces close the flux (return conductor)."""
    p = Project()
    d = p.designs[0]
    d.settings["SolutionType"] = "Magnetostatic"
    d.add_object("CreateCylinder", "Outer", CenterPosition="0,0,0", Radius="10mm", Height="10mm", Axis="Z",
                 material="vacuum")
    d.add_object("CreateCylinder", "Inner", CenterPosition="0,0,0", Radius="2mm", Height="10mm", Axis="Z",
                 material="copper")
    d.excitations.append(Assignment("Wire", "Coil", _coil(Current="2A"), faces=[FaceRef("Inner", 1),
                                                                                  FaceRef("Inner", 2)]))
    return p, d


def _points(out: Path) -> np.ndarray:
    """The points of the stored fields (corners, and edge midpoints of tet10 fields, of every tetrahedron)."""
    m = np.load(out / "mesh.npz")
    f = np.load(out / "fields_LastAdaptive.npz")
    C = m["nodes"][m["tets"]]
    if "tet10" in f.files:
        from hertzon.solver.lazy_fields import TET10_EDGES
        C = np.concatenate([C, np.stack([(C[:, i] + C[:, j]) / 2 for i, j in TET10_EDGES], axis=1)], axis=1)
    return C.reshape(-1, 3)


def _solve(p, d, out: Path, **props) -> dict:
    from hertzon.solver.magnetostatic import MagnetostaticBridge
    st = Setup("Setup1", props=schema.defaults(schema.MS_SETUP))
    st.props.update(props)
    d.setups.append(st)
    MagnetostaticBridge(p, d, st, out).run()
    res = json.loads((out / "static.json").read_text())
    res["convergence"] = json.loads((out / "convergence.json").read_text())
    return res


def test_schema_helpers():
    p, d = _coax()
    assert schema.is_static(d) and schema.is_magnetostatic(d) and not schema.is_dc(d)
    assert set(schema.boundary_table(d)) == {"Magnetic Symmetry", "Magnetic Insulation"}
    assert set(schema.excitation_table(d)) == {"Coil", "Permanent Magnet"}
    assert schema.setup_props(d, Setup("S")) is schema.MS_SETUP
    assert "SolveMatrix" not in schema.defaults(schema.MS_SETUP)
    assert schema.assignment_props("excitation", "Coil")[0].name == "Current"
    assert schema.assignment_props("boundary", "Magnetic Symmetry") == []
    assert any(n == "Magnetostatic" and on for n, _, on in schema.LOW_FREQUENCY_TYPES)
    d.settings["SolutionType"] = "Electrostatic"
    assert not schema.is_magnetostatic(d) and set(schema.excitation_table(d)) == {"Voltage", "Charge"}


def test_validation():
    from hertzon.model.validate import validate
    p, d = _coax()
    d.setups.append(Setup("Setup1", props=schema.defaults(schema.MS_SETUP)))
    assert not [c for c in validate(p, d) if c.level == "error"]
    d.excitations[0].faces = d.excitations[0].faces[:1]
    assert any("two faces of one object" in c.message for c in validate(p, d) if c.level == "error")
    d.excitations.clear()
    d.excitations.append(Assignment("V1", "Voltage", {"Voltage": "1V"}, objects=["Inner"]))
    checks = validate(p, d)
    assert any(c.level == "error" and "No Coil or Permanent Magnet" in c.message for c in checks)
    assert any(c.level == "warning" and "ignores it" in c.message for c in checks)


def test_coax_inductance_resistance_and_fields(tmp_path):
    p, d = _coax()
    res = _solve(p, d, tmp_path, PercentError="0.5")
    L = MU0 * 0.01 / (2 * np.pi) * (0.25 + np.log(5))
    assert res["kind"] == "Magnetostatic" and res["coils"] == ["Wire"]
    assert res["inductance"][0][0] == pytest.approx(L, rel=0.02)
    assert res["flux_linkage"][0] == pytest.approx(2 * res["inductance"][0][0], rel=1e-9)
    assert res["energy"] == pytest.approx(0.5 * 4 * res["inductance"][0][0], rel=0.01)
    sig = float(p.material("copper").conductivity)
    assert res["resistance_dc"][0] == pytest.approx(0.01 / (sig * np.pi * 4e-6), rel=0.05)    # faceted wire
    conv = res["convergence"]
    assert conv["static"] and conv["magnetostatic"] and len(conv["passes"]) >= 2
    assert "C" in conv["passes"][-1]                                     # the inductance of every pass
    f = np.load(tmp_path / "fields_LastAdaptive.npz")
    assert {"B_0_1", "H_0_1", "A_0_1", "J_0_1", "B_0_2", "J_0_2"} <= set(f.files)
    B = np.linalg.norm(f["B_0_1"], axis=1)
    P = _points(tmp_path)
    r = np.hypot(P[:, 0], P[:, 1])
    air = (r > 3e-3) & (r < 9e-3)
    dev = np.abs(B[air] * r[air] / (MU0 * 2 / (2 * np.pi)) - 1)       # Ampere: B = mu0 I / (2 pi r)
    assert np.median(dev) < 0.01 and np.percentile(dev, 99) < 0.05
    J = np.linalg.norm(f["J_0_1"], axis=1)
    assert np.median(J[r < 1.5e-3]) == pytest.approx(2 / (np.pi * 4e-6), rel=0.05)
    H = np.linalg.norm(f["H_0_1"], axis=1)
    assert np.allclose(H, B / MU0, rtol=1e-3, atol=1e-6)               # no magnetic material
    rows = json.loads((tmp_path / "field_sources.json").read_text())
    assert [r["number"] for r in rows] == [1, 2] and rows[1]["label"] == "1 A per turn in Wire"


def test_permanent_magnet_axis_field(tmp_path):
    """Axially magnetised cylinder (radius a, height 2h): Bz in its centre is Br h / sqrt(h^2 + a^2)."""
    p = Project()
    d = p.designs[0]
    d.settings["SolutionType"] = "Magnetostatic"
    d.settings["AutoOpen"] = "Auto Open"
    d.settings["AutoOpenPadding"] = "25mm"
    d.add_object("CreateCylinder", "Mag", CenterPosition="0,0,-5mm", Radius="5mm", Height="10mm", Axis="Z",
                 material="vacuum")
    d.excitations.append(Assignment("PM", "Permanent Magnet", {"Remanence": "1", "Direction": "0,0,2"},
                                    objects=["Mag"]))
    res = _solve(p, d, tmp_path, PercentError="1", MaximumPasses="4")
    assert res["coils"] == [] and res["inductance"] == [] and res["magnets"][0]["remanence"] == [0, 0, 1]
    assert res["energy"] > 0
    f = np.load(tmp_path / "fields_LastAdaptive.npz")
    B = f["B_0_1"].real
    P = _points(tmp_path)
    centre = np.linalg.norm(P, axis=1) < 1.5e-3
    assert centre.any()
    exact = 5e-3 / np.hypot(5e-3, 5e-3)
    assert np.mean(B[centre, 2]) == pytest.approx(exact, rel=0.03)
    H = f["H_0_1"].real
    assert np.mean(H[centre, 2]) < 0                                    # the demagnetising field inside


def test_report_quantities(tmp_path):
    from hertzon.solver.expressions import eval_trace
    from hertzon.solver.results import ResultStore
    from hertzon.solver.static_results import static_data, static_quantities, static_solutions
    p, d = _coax()
    res = _solve(p, d, tmp_path)
    st = ResultStore(tmp_path)
    assert static_solutions(st) == ["LastAdaptive", "AdaptivePasses"]
    last = static_data(st, "LastAdaptive")
    L = res["inductance"][0][0]
    assert last["static_kind"] == "Magnetostatic"
    assert eval_trace(last, "L(Wire,Wire)")[1][0] == pytest.approx(L)
    assert eval_trace(last, "L(1,1) * 1e9")[1][0] == pytest.approx(L * 1e9)
    assert eval_trace(last, "Psi(Wire)")[1][0] == pytest.approx(2 * L)
    assert eval_trace(last, "Coupling(Wire,Wire)")[1][0] == pytest.approx(1.0)
    assert eval_trace(last, "Rdc(Wire)")[1][0] == pytest.approx(res["resistance_dc"][0])
    assert eval_trace(last, "Energy")[1][0] == pytest.approx(res["energy"])
    passes = static_data(st, "AdaptivePasses")
    assert passes["xaxis"] == "Pass" and len(eval_trace(passes, "L(Wire,Wire)")[1]) == len(passes["freq"]) >= 2
    assert static_quantities(last, "Inductance") == ["L(Wire,Wire)"]
    assert static_quantities(last, "Flux Linkage") == ["Psi(Wire)"]
    with pytest.raises(ValueError):
        eval_trace(passes, "Rdc(Wire)")


def test_two_rings_mutual_inductance(tmp_path):
    """Two coaxial copper rings (tori, R = 10 mm, wire radius 1 mm, 10 mm apart) as windings around the z axis."""
    from scipy.special import ellipe, ellipk
    p = Project()
    d = p.designs[0]
    d.settings["SolutionType"] = "Magnetostatic"
    d.settings["AutoOpen"] = "Auto Open"
    d.settings["AutoOpenPadding"] = "40mm"
    d.add_object("CreateTorus", "R1", CenterPosition="0,0,-5mm", MajorRadius="10mm", MinorRadius="1mm",
                 material="copper")
    d.add_object("CreateTorus", "R2", CenterPosition="0,0,5mm", MajorRadius="10mm", MinorRadius="1mm",
                 material="copper")
    d.excitations.append(Assignment("A", "Coil", _coil(Current="1A", Turns="10"), objects=["R1"]))
    d.excitations.append(Assignment("B", "Coil", _coil(Current="2A", Turns="5"), objects=["R2"]))
    res = _solve(p, d, tmp_path, PercentError="1", MaximumPasses="5")
    L = np.array(res["inductance"])
    R, a, dz = 10e-3, 1e-3, 10e-3
    k2 = 4 * R * R / ((2 * R) ** 2 + dz * dz)
    k = np.sqrt(k2)
    M = MU0 * R * ((2 / k - k) * ellipk(k2) - 2 / k * ellipe(k2))        # two circular filaments
    Ls = MU0 * R * (np.log(8 * R / a) - 1.75)                             # ring of round wire, uniform current
    assert res["coils"] == ["A", "B"]
    assert L[0, 1] == pytest.approx(L[1, 0], rel=1e-6)
    assert L[0, 1] == pytest.approx(50 * M, rel=0.05)
    assert L[0, 0] == pytest.approx(100 * Ls, rel=0.05)
    assert L[1, 1] / 25 == pytest.approx(L[0, 0] / 100, rel=0.02)
    np.testing.assert_allclose(res["flux_linkage"], L @ np.array([1.0, 2.0]), rtol=1e-9)
    sig = float(p.material("copper").conductivity)
    np.testing.assert_allclose(res["resistance_dc"], np.array([100, 25]) * 2 * np.pi * R / (sig * np.pi * a * a),
                               rtol=0.08)           # the faceted wire is thinner than the round one


def test_parametric_inductance(tmp_path):
    """A parametric sweep of the wire radius: L(Wire,Wire) per variation follows the coax formula."""
    import os
    import subprocess
    import sys
    from hertzon.model.design import ParametricSetup
    from hertzon.solver.parametric import parametric_dir, read_table
    p, d = _coax()
    d.variables["rw"] = "2mm"
    d.obj("Inner").history[0].props["Radius"] = "rw"
    d.setups.append(Setup("Setup1", props=schema.defaults(schema.MS_SETUP)))
    d.parametrics.append(ParametricSetup("Par1", sweeps=[{"variable": "rw", "type": "Linear count", "start": "1mm",
                                                         "stop": "2mm", "step": "2"}], setups=["Setup1"],
                                         calcs=[{"calc": "L(Wire,Wire)", "solution": "Setup1 : LastAdaptive",
                                                 "func": "Value", "start": "", "stop": ""}]))
    p.save(str(tmp_path / "coax.hzn"))
    out = parametric_dir(p.path, d.name, "Par1")
    r = subprocess.run([sys.executable, "-m", "hertzon.solver.parametric", p.path, d.name, "Par1", str(out)],
                       capture_output=True, text=True, env=os.environ, timeout=600)
    assert r.returncode == 0, r.stderr[-2000:]
    L = {v["variables"]["rw"]: v["calcs"]["Value(L(Wire,Wire))"] for v in read_table(out)["variations"]}
    for rw in (1e-3, 2e-3):
        exact = MU0 * 0.01 / (2 * np.pi) * (0.25 + np.log(10e-3 / rw))
        assert L[f"{rw * 1e3:g}mm"] == pytest.approx(exact, rel=0.03)
