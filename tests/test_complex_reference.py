"""Complex reference impedances: S-parameters as power waves a = (V + Zr I) / (2 sqrt(Re Zr)),
b = (V - Zr* I) / (2 sqrt(Re Zr)) for lumped ports and renormalized wave ports (a chip with a complex
impedance). Real references keep the old numbers to the last bit; a load of Zr* is matched."""
import json
import sys
import types
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hertzon.model.expr import Evaluator  # noqa: E402
from hertzon.solver import terminals as T  # noqa: E402
from hertzon.solver.results import ResultStore, deembed_renormalize, fem_waves, renormalize  # noqa: E402

RNG = np.random.default_rng(7)


def _z(n=2, nf=3):
    Z = RNG.normal(size=(nf, n, n)) + 1j * RNG.normal(size=(nf, n, n))
    return 20 * (Z + np.swapaxes(Z, 1, 2)) + 60 * np.eye(n)


def _waves(V, I, zr):
    r = np.sqrt(zr.real)
    return (V + zr * I) / (2 * r), (V - np.conj(zr) * I) / (2 * r)


def _old_renormalize(S, z0v, zref):
    """The renormalization before complex references, copied unchanged."""
    n = S.shape[1]
    I = np.eye(n)
    sq0, sqr = np.diag(np.sqrt(z0v)), np.diag(1 / np.sqrt(zref))
    out = np.empty_like(S)
    for k in range(len(S)):
        Z = sq0 @ (I + S[k]) @ np.linalg.inv(I - S[k]) @ sq0
        Zn = sqr @ Z @ sqr
        out[k] = (Zn - I) @ np.linalg.inv(Zn + I)
    return out


def test_real_references_are_unchanged_to_the_last_bit():
    S = T.s_from_z(_z(), [50.0, 50.0])
    for zref in ([75.0, 30.0], np.array([75.0, 30.0], complex)):
        z0v = np.array([50.0, 50.0], complex)
        assert np.array_equal(renormalize(S, z0v, np.asarray(zref, complex)), _old_renormalize(S, z0v, np.asarray(zref, complex)))
    ports = [{"number": 1, "renorm_ohm": 75.0}, {"number": 2, "renorm_ohm": 30.0}]
    got, z = deembed_renormalize(S, [50.0, 50.0], ports, None)
    assert np.array_equal(got, _old_renormalize(S, np.array([50, 50], complex), np.array([75, 30], complex)))
    assert not np.any(z.imag)


def test_power_waves_round_trip_and_conjugate_match():
    Z = _z()
    zr = np.array([12 - 150j, 30 + 20j])
    S = T.s_from_z(Z, zr)
    assert np.allclose(T.z_from_s(S, zr), Z, atol=1e-9)
    # a chip of 12 - 150j ohm sees the antenna 12 + 150j ohm: no reflection
    assert abs(T.s_from_z(np.array([[[12 + 150j]]]), [12 - 150j])[0, 0, 0]) < 1e-15
    # a load of Zr itself is not matched with power waves (it would be with pseudo-waves)
    assert abs(T.s_from_z(np.array([[[12 - 150j]]]), [12 - 150j])[0, 0, 0]) > 0.9


def test_power_waves_carry_the_power_and_the_available_power():
    Z = _z(nf=1)[0]
    zr = np.array([12 - 150j, 30 + 20j])
    S = T.s_from_z(Z, zr)
    I = RNG.normal(size=2) + 1j * RNG.normal(size=2)
    V = Z @ I
    a, b = _waves(V, I, zr)
    assert np.allclose(S @ a, b)
    assert np.allclose(np.abs(a) ** 2 - np.abs(b) ** 2, np.real(V * np.conj(I)))
    # one port: |a|^2 (1 - |S11|^2) is the power a source with internal impedance Zr delivers to the load
    zl, zs, vs = 40 + 90j, 12 - 150j, 1.0
    s11 = T.s_from_z(np.array([[[zl]]]), [zs])[0, 0, 0]
    i = vs / (zs + zl)
    p_load = 0.5 * abs(i) ** 2 * zl.real
    p_avail = abs(vs) ** 2 / (8 * zs.real)
    assert p_load / p_avail == pytest.approx(1 - abs(s11) ** 2)


def test_renormalize_from_the_solver_reference_to_a_complex_one():
    Z = _z()
    S50 = T.s_from_z(Z, [50.0, 50.0])
    zr = np.array([12 - 150j, 50.0])
    got = renormalize(S50, np.array([50.0, 50.0], complex), zr)
    assert np.allclose(got, T.s_from_z(Z, zr))
    # a lumped port: the FEM sheet is Re(Z), the S-parameters refer to the complex Z (ports.json keeps it as text)
    ports = [{"number": 1, "renorm_ohm": "(12-150j)"}, {"number": 2, "renorm_ohm": None}]
    S12 = T.s_from_z(Z, [12.0, 50.0])
    got, z = deembed_renormalize(S12, [12.0, 50.0], ports, None)
    assert np.allclose(got, T.s_from_z(Z, zr)) and z[0] == 12 - 150j


def test_terminal_s_with_a_complex_reference():
    Z = _z(nf=1)[0]
    zr = np.array([12 - 150j, 75.0])
    S50 = T.s_from_z(Z, [50.0, 50.0])
    D = np.diag(np.sqrt([50.0, 50.0])).astype(complex)
    St, Zt = T.terminal_s(S50, D, zr)
    assert np.allclose(Zt, Z) and np.allclose(St, T.s_from_z(Z, zr))


def test_complex_impedance_expressions():
    ev = Evaluator({"r": "12"})
    assert ev.complex_value("12-150j ohm") == 12 - 150j
    assert ev.complex_value("r - 150j") == 12 - 150j
    assert ev.complex_value("(12-150j)*1ohm") == 12 - 150j
    assert ev.complex_value("1kOhm") == 1000.0 and isinstance(ev.complex_value("50ohm"), float)
    with pytest.raises(ValueError):
        ev.value("12-150j ohm")               # every other field stays real
    assert ev.check("12-150j ohm") and not ev.check("12-150j ohm", allow_complex=True)


def test_z_parameters_and_impedance_of_complex_references():
    from hertzon.mcp.diagnostics import port_impedance
    from hertzon.solver.expressions import network
    Z = _z()
    zr = np.array([12 - 150j, 30 + 20j])
    pw = np.array([True, True])
    data = {"freq": np.array([1e9, 2e9, 3e9]), "S": T.s_from_z(Z, zr), "z0": zr, "power_waves": pw}
    assert np.allclose(network(data, "Z Parameter"), Z)
    assert np.allclose(network(data, "Y Parameter"), np.linalg.inv(Z))
    # a complex Zo without a complex reference (lossy wave port): Z from the real parts, as before
    old = {"freq": data["freq"], "S": data["S"], "z0": zr}
    sq = np.diag(np.sqrt(zr.real))
    want = np.array([sq @ np.linalg.solve(np.eye(2) - S, np.eye(2) + S) @ sq for S in data["S"]])
    assert np.array_equal(network(old, "Z Parameter"), want)
    one = {"freq": data["freq"], "S": T.s_from_z(Z[:, :1, :1], zr[:1]), "z0": zr[:1], "power_waves": pw[:1]}
    f, Zin, _, z0 = port_impedance(one, 0)
    assert np.allclose(Zin, Z[:, 0, 0]) and np.allclose(z0, zr[0])


def test_circuit_blocks_get_the_same_network_with_real_references():
    from hertzon.solver.circuit import real_reference
    Z = _z()
    zr = np.array([12 - 150j, 30 + 20j])
    S, z = real_reference(T.s_from_z(Z, zr), zr, [True, True])
    assert np.allclose(z, zr.real) and np.allclose(T.z_from_s(S, z), Z)
    S0 = T.s_from_z(Z, [50.0, 50.0])
    same, z0 = real_reference(S0, np.array([50.0, 50.0], complex), None)
    assert same is S0                                       # real data are not touched


def test_touchstone_keeps_the_complex_references(tmp_path):
    from hertzon.model.touchstone import read
    from hertzon.solver.results import touchstone_note
    Z = _z()
    zr = np.array([12 - 150j, 30 + 20j])
    S = T.s_from_z(Z, zr)
    st = ResultStore(tmp_path)
    path = st.write_touchstone("Sweep", np.array([1e9, 2e9, 3e9]), S, zr, tmp_path / "a.s2p", power=[True, True])
    text = path.read_text()
    assert "power waves" in text and "# HZ S RI R 12" in text
    # the data are written as shown
    first = [float(x) for x in text.splitlines()[-3].split()[1:3]]
    assert first == pytest.approx([S[0, 0, 0].real, S[0, 0, 0].imag], rel=1e-9)
    f, S2, r = read(path)
    assert r == 12 and np.allclose(T.z_from_s(S2, [r, r]), Z, atol=1e-6)
    assert touchstone_note(zr, 2, [True, True]) and touchstone_note(zr, 2, None) is None
    plain = st.write_touchstone("Sweep", np.array([1e9]), S[:1], np.array([50.0, 50.0]), tmp_path / "b.s2p")
    assert "complex" not in plain.read_text()


def test_fem_waves_give_the_same_voltages_and_currents():
    Z = _z(nf=1)
    z0s = np.array([50.0, 50.0])
    zr = np.array([12 - 150j, 75.0])
    S0 = T.s_from_z(Z, z0s)
    ports = [{"name": "P1", "number": 1, "renorm_ohm": "(12-150j)"}, {"name": "P2", "number": 2, "renorm_ohm": 75.0}]
    sp = {"S": T.s_from_z(Z, zr), "z0": zr, "z0_solver": z0s.astype(complex), "ports": ports,
          "power_waves": np.array([True, False])}
    a = np.array([1.0, 0.3j])
    a0 = np.array(list(fem_waves(sp, 0, {1: a[0], 2: a[1]}).values()))
    b0 = S0[0] @ a0
    b = sp["S"][0] @ a
    # the same port voltages and currents from both sets of waves
    V0, I0 = np.sqrt(50) * (a0 + b0), (a0 - b0) / np.sqrt(50)
    r = np.sqrt(zr.real)
    V, I = (np.conj(zr) * a + zr * b) / r, (a - b) / r
    assert np.allclose(V0, V) and np.allclose(I0, I)
    assert fem_waves({**sp, "z0_solver": None}, 0, {1: 1.0}) is None


def test_far_field_of_a_renormalized_port_uses_the_solver_waves(tmp_path):
    from hertzon.solver.ffquant import excited_quantities, farfield_quantities
    st = ResultStore(tmp_path)
    ports = [{"name": "P1", "number": 1, "kind": "Lumped Port", "renorm_ohm": "(12-150j)"},
             {"name": "P2", "number": 2, "kind": "Lumped Port", "renorm_ohm": 75.0}]
    st.write_json("ports.json", ports)
    Z = _z(nf=1)
    z0s = np.array([12.0, 50.0])
    zr = np.array([12 - 150j, 75.0])
    S = T.s_from_z(Z, zr)
    st.save_sparams("LastAdaptive", np.array([1e9]), S, zr, ports, z0_solver=z0s, power=[True, False])
    th, ph = np.linspace(0, np.pi, 19), np.linspace(0, 2 * np.pi, 37)
    Tg, _ = np.meshgrid(th, ph, indexing="ij")
    E1 = np.array([np.cos(Tg), 0 * Tg, -np.sin(Tg)]).astype(complex)
    E2 = np.array([0 * Tg, np.cos(Tg) + 0.5, 0 * Tg]).astype(complex)
    ff = {"theta": th, "phi": ph, "E_0_1": E1, "E_0_2": E2, "freq_0": np.array([1e9]),
          "Prad_0_1": np.array([0.5]), "Prad_0_2": np.array([0.4])}
    des = types.SimpleNamespace(settings={}, excitations=[], ports=lambda: [])
    q = excited_quantities(st, des, ff, "LastAdaptive", 0)
    a0 = fem_waves(st.sparams("LastAdaptive"), 0, {1: 1.0, 2: 0.0})
    assert abs(a0[2]) > 1e-3                     # port 2 is terminated in 75 ohm, in the solve in 50 ohm
    ref = farfield_quantities({**ff, "E_0_9": a0[1] * E1 + a0[2] * E2, "Prad_0_9": np.array([1.0])}, 9, 0)
    assert q["rETotal"] == pytest.approx(ref["rETotal"])
    assert q["_Pacc"][0] == pytest.approx(1 - np.sum(np.abs(S[0][:, 0]) ** 2))
    # without renormalization nothing changes
    st.save_sparams("Plain", np.array([1e9]), T.s_from_z(Z, [50.0, 50.0]), np.array([50.0, 50.0]), ports)
    q2 = excited_quantities(st, des, ff, "Plain", 0)
    assert q2["rETotal"] == pytest.approx(farfield_quantities(ff, 1, 0)["rETotal"])


def _board(z: str):
    from hertzon.model.design import Assignment, Project, Setup
    p = Project()
    d = p.designs[0]
    d.units = "mm"
    A = d.add_object
    A("CreateBox", "Sub", Position="0,0,0", XSize="30", YSize="24", ZSize="1.6").material = "FR4_epoxy"
    A("CreateRectangle", "Gnd", Position="0,0,0", Axis="Z", XSize="30", YSize="24")
    A("CreateRectangle", "Trace", Position="14.5,6,1.6", Axis="Z", XSize="1", YSize="12")
    A("CreateRectangle", "PortSheet", Position="14.5,6,0", Axis="Y", XSize="1", ZSize="1.6")
    A("CreateRegion", "Region", **{"PaddingType": "Absolute Offset", "+X": "15mm", "-X": "15mm", "+Y": "15mm",
                                   "-Y": "15mm", "+Z": "15mm", "-Z": "15mm"})
    d.boundaries.append(Assignment("PEC", "Perfect E", {}, objects=["Gnd", "Trace"]))
    d.boundaries.append(Assignment("Rad", "Radiation", {}, objects=["Region"]))
    d.excitations.append(Assignment("1", "Lumped Port", {"PortNumber": "1", "Impedance": z}, objects=["PortSheet"]))
    st = Setup("Setup1")
    st.props.update(Frequency="2GHz", MaximumPasses="1", CurvedElements="False")
    d.setups.append(st)
    return p, d, st


def _solve(tmp_path, z: str):
    em = pytest.importorskip("emerge")
    from hertzon.solver import bridge as B
    p, d, st = _board(z)
    out = tmp_path / z.replace(" ", "")
    b = B.Bridge(p, d, st, out)
    with em.Simulation(f"cref_{len(z)}", save_file=False) as m:
        b._run_in(m)
    return ResultStore(out).sparams("LastAdaptive")


def test_lumped_port_with_a_complex_impedance_solves(tmp_path):
    """The same model with a 30 ohm port and with a 30-40j ohm port: the second is the first referred to
    30-40j ohm as power waves; ports.json and the solution carry the references."""
    real = _solve(tmp_path, "30ohm")
    cplx = _solve(tmp_path, "30-40j ohm")
    zl = 30 * (1 + real["S"][0, 0, 0]) / (1 - real["S"][0, 0, 0])
    want = (zl - (30 + 40j)) / (zl + (30 - 40j))
    assert cplx["S"][0, 0, 0] == pytest.approx(want, abs=1e-6)
    assert np.ravel(cplx["z0"])[0] == pytest.approx(30 - 40j)
    assert np.ravel(cplx["z0_solver"])[0] == pytest.approx(30)
    assert "z0_solver" not in real and "power_waves" not in real and bool(cplx["power_waves"][0])
    assert json.loads(json.dumps(cplx["ports"]))[0]["renorm_ohm"] == "(30-40j)"


def test_a_complex_zo_of_a_port_that_is_not_renormalized_keeps_the_old_numbers():
    """Review of #651: port 1 renormalized to a real 50 ohm, port 2 not renormalized with a complex Zo (lossy
    line or Integration Line): bit for bit the old renormalization. With port 1 at a complex impedance, row 2
    keeps the old waves at its Zo."""
    S = T.s_from_z(_z(), [50.0, 50.0])
    z0v = np.array([47.0 + 0.0j, 49.7 - 0.8j])
    ports = [{"number": 1, "renorm_ohm": 50.0}, {"number": 2, "renorm_ohm": None}]
    got, z = deembed_renormalize(S, z0v, ports, None)
    assert np.array_equal(got, _old_renormalize(S, z0v, np.array([50.0, 49.7 - 0.8j])))
    ports[0]["renorm_ohm"] = "(12-150j)"
    got, z = deembed_renormalize(S, z0v, ports, None)
    sq0 = np.diag(np.sqrt(z0v))
    Z = np.array([sq0 @ np.linalg.solve(np.eye(2) - s, np.eye(2) + s) @ sq0 for s in S])
    # by hand: port 1 power waves at 12-150j, port 2 the old waves at its Zo
    k = np.array([np.sqrt(12.0), np.sqrt(z0v[1])])
    zr, zc = np.array([12 - 150j, z0v[1]]), np.array([12 + 150j, z0v[1]])
    want = np.array([np.linalg.solve((z_ + np.diag(zr)).T, (z_ - np.diag(zc)).T).T / k[:, None] * k[None, :] for z_ in Z])
    assert np.allclose(got, want)


def test_edit_sources_follow_the_port_numbers_not_the_list_order(tmp_path):
    """Review of #651: excitations listed P2, P1 with P1 renormalized: exciting P1 drives port 1."""
    from hertzon.solver.ffquant import excited_quantities, farfield_quantities
    st = ResultStore(tmp_path)
    ports = [{"name": "P2", "number": 2, "kind": "Lumped Port", "renorm_ohm": 75.0},
             {"name": "P1", "number": 1, "kind": "Lumped Port", "renorm_ohm": "(12-150j)"}]
    st.write_json("ports.json", ports)
    Z = _z(nf=1)
    zr = np.array([12 - 150j, 75.0])                 # rows of S by port number
    S = T.s_from_z(Z, zr)
    st.save_sparams("LastAdaptive", np.array([1e9]), S, zr, ports, z0_solver=np.array([12.0, 50.0]),
                    power=[True, False])
    th, ph = np.linspace(0, np.pi, 19), np.linspace(0, 2 * np.pi, 37)
    Tg, _ = np.meshgrid(th, ph, indexing="ij")
    E1 = np.array([np.cos(Tg), 0 * Tg, -np.sin(Tg)]).astype(complex)
    E2 = np.array([0 * Tg, np.cos(Tg) + 0.5, 0 * Tg]).astype(complex)
    ff = {"theta": th, "phi": ph, "E_0_1": E1, "E_0_2": E2, "freq_0": np.array([1e9]),
          "Prad_0_1": np.array([0.5]), "Prad_0_2": np.array([0.4])}
    des = types.SimpleNamespace(settings={"Sources": json.dumps({"P1": {"mag": 1, "phase": 0},
                                                                 "P2": {"mag": 0, "phase": 0}})},
                                excitations=[],
                                ports=lambda: [types.SimpleNamespace(name="P2"), types.SimpleNamespace(name="P1")])
    q = excited_quantities(st, des, ff, "LastAdaptive", 0)
    a0 = fem_waves(st.sparams("LastAdaptive"), 0, {1: 1.0, 2: 0.0})
    ref = farfield_quantities({**ff, "E_0_9": a0[1] * E1 + a0[2] * E2, "Prad_0_9": np.array([1.0])}, 9, 0)
    assert q["rETotal"] == pytest.approx(ref["rETotal"])
    assert q["_Pacc"][0] == pytest.approx(1 - np.sum(np.abs(S[0][:, 0]) ** 2))


def test_a_design_variable_can_hold_a_complex_impedance():
    """Review of #651: zchip = 12-150j ohm as a variable, used in an impedance field; elsewhere still an error."""
    from hertzon.solver.bridge import lumped_impedance
    ev = Evaluator({"zchip": "12-150j ohm", "w": "2mm"})
    assert lumped_impedance(ev, {"Impedance": "zchip"}) == 12 - 150j
    assert ev.complex_value("zchip + 0") == 12 - 150j
    with pytest.raises(ValueError):
        ev.value("zchip")
    assert ev.value("w") == pytest.approx(2e-3)
