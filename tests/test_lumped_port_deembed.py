"""De-embedding of lumped port parasitics (#717): the shunt C across the port sheet and the series L of the
current along it are removed from the S-parameters after the solve, exactly, for real and complex references.
Off (the default) the S-parameters stay the same to the last bit."""
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hertzon.model import schema  # noqa: E402
from hertzon.solver import terminals as T  # noqa: E402
from hertzon.solver import port_parasitics as PP  # noqa: E402
from hertzon.model.design import Project  # noqa: E402
from hertzon.solver.results import (deembed_lumped, deembed_lumped_terminals,  # noqa: E402
                                    deembed_renormalize)

RNG = np.random.default_rng(717)
F = np.array([0.5e9, 2e9, 6e9])


def _z(n=2):
    Z = RNG.normal(size=(len(F), n, n)) + 1j * RNG.normal(size=(len(F), n, n))
    return 20 * (Z + np.swapaxes(Z, 1, 2)) + 60 * np.eye(n)


def _embed(Z, L, C):
    """Port side of the network Z behind a series L, then a shunt C across every port (the parasitics)."""
    out = np.array(Z, complex)
    for k, f in enumerate(F):
        w = 2 * np.pi * f
        out[k] = out[k] + np.diag(1j * w * np.asarray(L))
        Y = np.linalg.inv(out[k]) + np.diag(1j * w * np.asarray(C))
        out[k] = np.linalg.inv(Y)
    return out


def test_parasitics_are_removed_exactly_with_a_real_reference():
    Z = _z(2)
    L, C = [0.4e-9, 0.2e-9], [0.07e-12, 0.0]
    zr = np.array([50.0, 75.0])
    S_true = T.s_from_z(Z, zr)
    S_meas = T.s_from_z(_embed(Z, L, C), zr)
    ports = [{"port_l": L[0], "port_c": C[0]}, {"port_l": L[1], "port_c": C[1]}]
    assert np.max(abs(deembed_lumped(S_meas, F, zr, ports) - S_true)) < 1e-12
    S, z = deembed_renormalize(S_meas, zr, ports, None, freq=F)
    assert np.max(abs(S - S_true)) < 1e-12 and np.allclose(z, zr)


def test_terminal_rows_with_a_complex_reference():
    Z = _z(3)
    L, C = [0.3e-9, 0.0, 0.5e-9], [0.05e-12, 0.0, 0.02e-12]
    zr = np.array([12 - 150j, 50, 30 + 5j])
    rows = [{"port_l": L[0], "port_c": C[0]}, {}, {"port_l": L[2], "port_c": C[2]}]
    S = deembed_lumped_terminals(T.s_from_z(_embed(Z, L, C), zr), F, zr, rows)
    assert np.max(abs(S - T.s_from_z(Z, zr))) < 1e-10
    zr_real = np.array([50.0, 50.0, 50.0])
    S = deembed_lumped_terminals(T.s_from_z(_embed(Z, L, C), zr_real), F, zr_real, rows)
    assert np.max(abs(S - T.s_from_z(Z, zr_real))) < 1e-12


def _boxed(Z, boxes):
    """Port side of Z behind a two-port box (ABCD per frequency, port side first) at every port: z11 - z12 (Z + z22)^-1 z21."""
    out = np.array(Z, complex)
    for k in range(len(F)):
        Zk = np.array(Z[k], complex)
        for i, bx in enumerate(boxes):
            if bx is None:
                continue
            a, b, c, d = (v[k] for v in bx)
            z11, z12, z21, z22 = a / c, (a * d - b * c) / c, 1 / c, d / c      # the box as Z
            # the box (port 2 on port i of the network, I_2 = -I_i) and its outer port; eliminate I_i
            M = np.zeros((len(Zk) + 1, len(Zk) + 1), complex)
            M[:len(Zk), :len(Zk)] = Zk
            M[i, i] += z22
            M[i, -1] = -z21
            M[-1, i] = -z12
            M[-1, -1] = z11
            Zf = M                                     # [V_net..., V_out] = M [I..., I_out] after the box
            keep = [j for j in range(len(Zk)) if j != i] + [len(Zk)]
            idx = [j for j in range(len(Zk) + 1) if j not in keep]
            Zk = (Zf[np.ix_(keep, keep)] - Zf[np.ix_(keep, idx)] @ np.linalg.inv(Zf[np.ix_(idx, idx)])
                  @ Zf[np.ix_(idx, keep)])
            order = list(range(i)) + [len(Zk) - 1] + list(range(i, len(Zk) - 1))
            Zk = Zk[np.ix_(order, order)]
        out[k] = Zk
    return out


def _port_box(L, C, zo, ee, d):
    """Shunt C, series L, then the line of length d (Zo, eps_eff per frequency), ABCD from the port."""
    w = 2 * np.pi * F
    g = 1j * w / PP.C0 * np.sqrt(ee)
    sh, se = (1 + 0 * w, 0 * w, 1j * w * C, 1 + 0 * w), (1 + 0 * w, 1j * w * L, 0 * w, 1 + 0 * w)
    ln = (np.cosh(g * d), zo * np.sinh(g * d), np.sinh(g * d) / zo, np.cosh(g * d))

    def mul(X, Y):
        return (X[0] * Y[0] + X[1] * Y[2], X[0] * Y[1] + X[1] * Y[3], X[2] * Y[0] + X[3] * Y[2],
                X[2] * Y[1] + X[3] * Y[3])
    return mul(mul(sh, se), ln)


def test_a_length_of_line_is_removed_exactly():
    Z = _z(2)
    zo, ee = np.array([47.0, 48.0, 49.0]) + 0.3j, np.array([2.8, 2.85, 2.9]) - 0.004j
    line = {"freq": F.tolist(), "zo": zo.real.tolist(), "zo_im": zo.imag.tolist(), "eeff": ee.real.tolist(),
            "eeff_im": ee.imag.tolist()}
    L, C = [0.4e-9, 0.0], [0.06e-12, 0.0]
    boxes = [_port_box(L[0], C[0], zo, ee, 0.004), None]
    S_meas = T.s_from_z(_boxed(Z, boxes), np.array([50.0, 50.0]))
    ports = [{"port_l": L[0], "port_c": C[0], "line": dict(line, d=0.004)}, {}]
    S, _ = deembed_renormalize(S_meas, [50.0, 50.0], ports, None, freq=F)
    assert np.max(abs(S - T.s_from_z(Z, np.array([50.0, 50.0])))) < 1e-11
    # complex terminal reference
    zr = np.array([20 - 40j, 50])
    S = deembed_lumped_terminals(T.s_from_z(_boxed(Z, boxes), zr), F, zr, ports)
    assert np.max(abs(S - T.s_from_z(Z, zr))) < 1e-9
    # a negative distance adds the line again
    back = [{"line": dict(line, d=-0.004)}, {}]
    S_in = T.s_from_z(Z, np.array([50.0, 50.0]))
    S_add = deembed_lumped(S_in, F, np.array([50.0, 50.0]), back)
    S_ref = T.s_from_z(_boxed(Z, [_port_box(0.0, 0.0, zo, ee, 0.004), boxes[1]]), np.array([50.0, 50.0]))
    assert np.max(abs(S_add - S_ref)) < 1e-11
    # without a distance the line is ignored
    assert np.array_equal(deembed_lumped(S_in, F, [50.0, 50.0], [{"line": dict(line, d=0.0)}, {}]), S_in)


def test_off_keeps_the_s_parameters_to_the_last_bit():
    S = T.s_from_z(_z(2), np.array([50.0, 50.0]))
    ports = [{"name": "1"}, {"name": "2", "port_l": 0.0, "port_c": 0.0}]
    S0, _ = deembed_renormalize(S, [50.0, 50.0], ports, None)
    S1, _ = deembed_renormalize(S, [50.0, 50.0], ports, None, freq=F)
    assert np.array_equal(S0, S) and np.array_equal(S1, S)


def test_fit_recovers_the_port_from_two_lines():
    f = np.linspace(0.5e9, 4e9, 6)
    w = 2 * np.pi * f
    L, C, Z = 0.41e-9, 0.067e-12, 49.5
    g = 1j * w / PP.C0 * np.sqrt(2.9 - 0.003j)
    S = []
    for length in (0.0216, 0.0432):
        s11, s21, s22 = PP._model(L, C, Z, g, w, length, 50.0, 50.0)
        S.append(np.stack([np.stack([s11, s21], -1), np.stack([s21, s22], -1)], -2))
    r = PP.fit(f, S[0], S[1], 0.0216, 0.0432)
    assert abs(r["port_l"] - L) < 1e-3 * L and abs(r["port_c"] - C) < 1e-3 * C and r["rms"] < 1e-6
    assert np.allclose(r["zo"], Z, rtol=1e-4)


def _board(port_y="0"):
    p = Project("t")
    d = p.designs[0]
    d.variables.update({"h": "1.5mm", "w": "3mm"})
    d.add_object("CreateBox", name="Sub", material="FR4_epoxy", Position="-20mm,0,0", XSize="40mm", YSize="30mm",
                 ZSize="h")
    d.add_object("CreateRectangle", name="Gnd", Position="-20mm,0,0", Axis="Z", XSize="40mm", YSize="30mm")
    d.add_object("CreateRectangle", name="Tr", Position="-w/2,0,h", Axis="Z", XSize="w", YSize="30mm")
    d.add_object("CreateRectangle", name="P1", Position=f"-w/2,{port_y},0", Axis="Y", XSize="w", ZSize="h")
    return p, d


BOXES = {"Sub": (-0.02, 0, 0, 0.02, 0.03, 0.0015), "Gnd": (-0.02, 0, 0, 0.02, 0.03, 0),
         "Tr": (-0.0015, 0, 0.0015, 0.0015, 0.03, 0.0015)}
PORT = (-0.0015, 0, 0, 0.0015, 0, 0.0015)


def test_the_line_side_and_its_objects():
    tol = 3e-7
    assert PP.line_side(PORT, (0, 1, 0), BOXES, {"Gnd", "Tr"}, tol) == 1.0
    assert PP.line_side(PORT, (0, -1, 0), BOXES, {"Gnd", "Tr"}, tol) == -1.0
    # a port in the middle of the trace: no line end
    mid = (-0.0015, 0.015, 0, 0.0015, 0.015, 0.0015)
    assert PP.line_side(mid, (0, 1, 0), BOXES, {"Gnd", "Tr"}, tol) == 0.0
    assert sorted(PP.line_objects((0, 0, 0.00075), (0, 1, 0), 0.003, 0.018, BOXES, {"P1"})) == ["Gnd", "Sub", "Tr"]


def test_auxiliary_line_project():
    from hertzon.model.design import Assignment
    p, d = _board()
    d.excitations.append(Assignment("1", "Lumped Port", {"PortNumber": "1", "PortParasitics": "Port simulation",
                                                         "IntegrationLine": "0,0,0;0,0,h"}, objects=["P1"]))
    d.boundaries.append(Assignment("PE", "Perfect E", {}, objects=["Gnd", "Tr"]))
    aux = PP.aux_project(p, d, d.excitations[0], (0, 0, 0.00075), (0, 1, 0), 0.003, BOXES, ["Sub", "Gnd", "Tr"],
                         0.009, 1e9, 4e9)
    a = aux.designs[0]
    assert [e.props["PortNumber"] for e in a.excitations] == ["1", "2"]
    assert all(e.props["PortParasitics"] == "None" for e in a.excitations)
    tr = a.obj("Tr")
    assert [c.kind for c in tr.history[1:]] == ["Section", "SweepAlongVector", "Move", "Intersect"]
    assert a.settings["AutoOpen"] == "Auto Open - Filter" and len(a.setups) == 1
    assert not a.obj("P1").model and d.obj("Tr").history[-1].kind == "CreateRectangle"   # the design is untouched


def test_lumped_port_schema():
    props = {p.name: p for p in schema.EXCITATIONS["Lumped Port"]}
    p = props["PortParasitics"]
    assert p.default == "None" and p.choices == ("None", "Port simulation", "Manual") and p.tab == "Post Processing"
    assert not schema.is_visible(props["PortInductance"], {"PortParasitics": "Port simulation"})
    assert schema.is_visible(props["PortCapacitance"], {"PortParasitics": "Manual"})
    assert schema.is_visible(props["DeembedDistance"], {"PortParasitics": "Port simulation"})
    assert not schema.is_visible(props["DeembedDistance"], {"PortParasitics": "Manual"})


def test_section_of_a_sheet_is_a_line_and_sweeps_to_a_sheet():
    from hertzon.kernel import occ as K
    from hertzon.model.design import Command
    import gmsh
    p, d = _board()
    for name in ("Tr", "Sub"):
        d.obj(name).history += [Command.new("Section", Base="0,5mm,0", Normal="0,1,0"),
                                Command.new("SweepAlongVector", Vector="0,2mm,0")]
    K.ensure_gmsh("test_section_sheet")
    ctx = K.build_design(d, d.evaluator(p))
    assert not ctx.errors
    assert {dim for dim, _ in ctx.built["Tr"]} == {2} and {dim for dim, _ in ctx.built["Sub"]} == {3}
    bb = gmsh.model.getBoundingBox(*ctx.built["Tr"][0])
    assert bb[1] == pytest.approx(5e-3, abs=1e-6) and bb[4] == pytest.approx(7e-3, abs=1e-6)
    assert bb[3] - bb[0] == pytest.approx(3e-3, abs=1e-6)


def test_both_ends_of_a_line_share_one_port_simulation():
    from hertzon.model.design import Assignment
    p, d = _board()
    d.add_object("CreateRectangle", name="P2", Position="-w/2,30mm,0", Axis="Y", XSize="w", ZSize="h")
    d.boundaries.append(Assignment("PE", "Perfect E", {}, objects=["Gnd", "Tr"]))
    for k, nm in enumerate(("P1", "P2"), 1):
        d.excitations.append(Assignment(str(k), "Lumped Port", {"PortNumber": str(k), "Impedance": "50ohm",
                                                                "PortParasitics": "Port simulation"}, objects=[nm]))
    keep = ["Sub", "Gnd", "Tr"]
    sig = []
    for e, c, n in ((d.excitations[0], (0, 0, 0.00075), (0, 1, 0)), (d.excitations[1], (0, 0.03, 0.00075), (0, -1, 0))):
        aux = PP.aux_project(p, d, e, c, n, 0.003, BOXES, keep, 0.009, 1e9, 4e9)
        sig.append(PP.signature(aux, c, n, (0, 0, 1), 0.003))
    assert sig[0] == sig[1]
    # another width is another port
    d.variables["w"] = "2mm"
    aux = PP.aux_project(p, d, d.excitations[0], (0, 0, 0.00075), (0, 1, 0), 0.003, BOXES, keep, 0.009, 1e9, 4e9)
    assert PP.signature(aux, (0, 0, 0.00075), (0, 1, 0), (0, 0, 1), 0.003) != sig[0]
