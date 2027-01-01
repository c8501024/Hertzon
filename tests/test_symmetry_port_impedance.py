"""Ports cut by a symmetry plane: the impedance multiplier of the Symmetry boundary (2 for Perfect E, 0.5 for
Perfect H) gives port impedances and S-parameters of the full structure from a half or quarter model."""
import types

import numpy as np
import pytest

from hertzon.solver import terminals as T
from hertzon.solver.results import (deembed_lumped_terminals, deembed_renormalize, fem_waves, impedance_multipliers,
                                    pass_postprocess)

F = np.array([1e9, 2e9])
RNG = np.random.default_rng(3)
MULT = np.array([2.0, 0.5])


def _network():
    """Z of a full two-port and of the model of which port 1 is cut by a Perfect E, port 2 by a Perfect H plane."""
    Z = RNG.normal(size=(2, 2, 2)) + 1j * RNG.normal(size=(2, 2, 2))
    Z = 20 * (Z + np.swapaxes(Z, 1, 2)) + 60 * np.eye(2)
    return Z, Z / np.sqrt(MULT[:, None] * MULT[None, :])


# ---- port post-processing ------------------------------------------------------------------------
def test_ports_without_a_plane_are_unchanged():
    S = T.s_from_z(_network()[0], [50.0, 50.0])
    got, z = deembed_renormalize(S, [50.0, 50.0], [{"number": 1}, {"number": 2}], None)
    assert got is S and np.array_equal(z, [50.0, 50.0])
    assert np.array_equal(impedance_multipliers([{}], 3), [1.0, 1.0, 1.0])


@pytest.mark.parametrize("refs", [(None, None), (75.0, 30.0), ("(12-150j)", None)])
def test_cut_ports_give_the_network_of_the_full_structure(refs):
    Z, Zm = _network()
    z0 = np.array([50.0, 73.0])                     # of the full structure; the solver has the part of it
    ports = [{"number": i + 1, "renorm_ohm": r, "zmult": m} for i, (r, m) in enumerate(zip(refs, MULT))]
    S, z = deembed_renormalize(T.s_from_z(Zm, z0 / MULT), z0 / MULT, ports, None)
    want = np.array([complex(r) if r is not None else z0[i] for i, r in enumerate(refs)])
    assert np.allclose(z, want)
    assert np.allclose(S, T.s_from_z(Z, want))


def test_parasitics_of_a_cut_lumped_port():
    """L and C of the whole port are L / m and C m of its part in the model; also with terminals and per pass."""
    Z, Zm = _network()
    L, C = np.array([0.4e-9, 0.7e-9]), np.array([0.05e-12, 0.02e-12])
    z0 = np.array([50.0, 73.0])
    full = [{"number": i + 1, "kind": "Lumped Port", "port_l": L[i], "port_c": C[i]} for i in range(2)]
    cut = [dict(q, port_l=L[i] / MULT[i], port_c=C[i] * MULT[i], zmult=MULT[i]) for i, q in enumerate(full)]
    want = deembed_renormalize(T.s_from_z(Z, z0), z0, full, None, freq=F)[0]
    Sm = T.s_from_z(Zm, z0 / MULT)
    assert np.allclose(deembed_renormalize(Sm, z0 / MULT, cut, None, freq=F)[0], want)
    assert np.allclose(pass_postprocess(Sm[0], F[0], cut, z0), want[0])
    for zref in (z0, np.array([12 - 150j, 73.0])):
        a = deembed_lumped_terminals(T.s_from_z(Z, zref), F, zref, full)
        assert np.allclose(deembed_lumped_terminals(T.s_from_z(Zm, zref / MULT), F, zref, cut), a)


def test_solver_waves_of_a_renormalized_cut_port():
    """fem_waves (Edit Sources) with the impedances of the full structure: the waves of the solver's ports."""
    from hertzon.solver import bridge as B
    _, Zm = _network()
    z0m = np.array([40.0, 90.0])
    ports = [{"number": i + 1, "renorm_ohm": 50.0, "zmult": m} for i, m in enumerate(MULT)]
    Sm = T.s_from_z(Zm, z0m)
    S, z = deembed_renormalize(Sm, z0m, ports, None)
    z_solver = B.solver_reference(z0m, ports)
    assert np.allclose(z_solver, z0m * MULT)
    a = np.array([1.0, 0.3j])
    got = fem_waves({"S": S, "z0": z, "z0_solver": z_solver, "ports": ports}, 0, {1: a[0], 2: a[1]})
    V, I = np.sqrt(z) * (a + S[0] @ a), (a - S[0] @ a) / np.sqrt(z)        # full structure
    Vm, Im = V / np.sqrt(MULT), I * np.sqrt(MULT)                          # the model, same power waves
    assert np.allclose([got[1], got[2]], (Vm / np.sqrt(z0m) + np.sqrt(z0m) * Im) / 2)


def test_terminals_of_cut_lumped_ports():
    t = T.Terminals()
    t.ports = [{"name": f"P{i + 1}", "number": i + 1, "kind": "lumped", "z0": z, "terminals": [f"P{i + 1}"],
                "zref": [z], "zmult": MULT[i]} for i, z in enumerate((50.0, 75.0))]
    Z, Zm = _network()
    S = T.s_from_z(Zm, np.array([50.0, 75.0]) / MULT)
    assert np.allclose(t.transform(F, S, [1, 2]), T.s_from_z(Z, [50.0, 75.0]))
    assert np.allclose(T.interp_records(t.records, F)[1], [[50.0, 75.0]] * 2)


def test_multiplier_values():
    from hertzon.model.design import Assignment
    from hertzon.model.expr import Evaluator
    from hertzon.solver.bridge import impedance_multiplier
    ev = Evaluator({"m": "2"}, "mm")
    assert impedance_multiplier(ev, Assignment("S", "Symmetry", {"ImpedanceMultiplier": "1/m"})) == 0.5
    assert impedance_multiplier(ev, Assignment("S", "Symmetry", {})) == 1.0
    for bad in ("0", "-2"):
        with pytest.raises(RuntimeError, match="must be positive"):
            impedance_multiplier(ev, Assignment("S", "Symmetry", {"ImpedanceMultiplier": bad}))


def test_solutions_with_a_multiplier_of_older_versions_are_outdated():
    from hertzon.model.design import Assignment, Project, Setup
    from hertzon.solver import keys

    def blob(m, monkeypatch):
        p = Project()
        d = p.designs[0]
        d.boundaries.append(Assignment("S", "Symmetry", {"Type": "Perfect E", "ImpedanceMultiplier": m}))
        seen = []
        monkeypatch.setattr(keys.json, "dumps", lambda x, **k: seen.append(x) or "")
        keys.model_key(p, d, Setup("Setup1"))
        assert d.boundaries[0].props == {"Type": "Perfect E", "ImpedanceMultiplier": m}      # the design is untouched
        return seen[-1]["d"]["boundaries"][0]["props"]
    with pytest.MonkeyPatch.context() as mp:
        assert "_PortMultiplier" in blob("2", mp)
        assert "_PortMultiplier" not in blob("1", mp)           # the keys of all other solutions stay valid


@pytest.mark.parametrize("old", ["2", "0.5", "1"])
def test_older_projects_keep_their_results(old):
    """Before file version 3 the multiplier had no effect: it becomes 1, and the stored solution stays valid."""
    from hertzon.model.design import Assignment, Project, Setup, project_from_dict
    from hertzon.solver import keys
    p = Project()
    p.designs[0].boundaries.append(Assignment("S", "Symmetry", {"Type": "Perfect H", "ImpedanceMultiplier": old}))
    saved = p.to_dict()
    assert saved["version"] == 3
    assert project_from_dict(saved).designs[0].boundaries[0].props["ImpedanceMultiplier"] == old
    q = project_from_dict(dict(saved, version=2))
    b = q.designs[0].boundaries[0]
    assert b.props["ImpedanceMultiplier"] == "1"

    def blob(project):
        seen = []
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(keys.json, "dumps", lambda x, **k: seen.append(x) or "")
            keys.model_key(project, project.designs[0], Setup("Setup1"))
        return seen[-1]["d"]["boundaries"][0]["props"]
    assert blob(q) == {"Type": "Perfect H", "ImpedanceMultiplier": old}             # as 0.5.7 wrote it
    again = project_from_dict(q.to_dict())                                          # saved and opened again
    assert blob(again) == blob(q)
    b.props["ImpedanceMultiplier"] = "0.5"                                          # the user follows the warning
    assert blob(q) == {"Type": "Perfect H", "ImpedanceMultiplier": "0.5", "_PortMultiplier": "v1"}


# ---- geometry ------------------------------------------------------------------------------------
def _rect(x, y, z, dx, dy, plane="xy"):
    import gmsh
    t = gmsh.model.occ.addRectangle(0, 0, 0, dx, dy)
    if plane == "xz":
        gmsh.model.occ.rotate([(2, t)], 0, 0, 0, 1, 0, 0, np.pi / 2)
    elif plane == "yz":
        gmsh.model.occ.rotate([(2, t)], 0, 0, 0, 0, 0, 1, np.pi / 2)
        gmsh.model.occ.rotate([(2, t)], 0, 0, 0, 0, 1, 0, np.pi / 2)
    gmsh.model.occ.translate([(2, t)], x, y, z)
    return t


@pytest.fixture
def model():
    gmsh = pytest.importorskip("gmsh")
    from hertzon.kernel import occ as K
    K.ensure_gmsh("symmetry_ports")
    gmsh.model.add("symmetry_ports_case")
    yield gmsh
    gmsh.model.remove()


def _bridge(planes, kind="Lumped Port", props=None):
    from hertzon.solver.bridge import Bridge
    b = types.SimpleNamespace(sym_faces=[(k, n, t) for k, n, t, _ in planes], sym_mult={n: m for _, n, _, m in planes})
    port = types.SimpleNamespace(name="P1", kind=kind, props=props or {})
    return lambda tags: Bridge.port_multiplier(b, port, tags)


def test_only_ports_cut_by_the_plane_count(model):
    side = _rect(0, -5e-3, -5e-3, 10e-3, 10e-3, "yz")            # x = 0
    x0 = model.model.occ.getCenterOfMass(2, side)[0]
    assert abs(x0) < 1e-12
    cut = _rect(0, 0, -1e-3, 1e-3, 2e-3, "xz")                   # an edge at x = 0
    away = _rect(2e-3, 0, -1e-3, 1e-3, 2e-3, "xz")
    outside = _rect(0, 0, 8e-3, 1e-3, 2e-3, "xz")                # at x = 0, but beside the faces of the boundary
    inside = _rect(0, 0, 0, 1e-3, 1e-3, "yz")                    # in the plane, not cut by it
    model.model.occ.synchronize()
    mult = _bridge([("H", "Sym", [side], 0.5)])
    assert [mult([t]) for t in (cut, away, outside, inside)] == [0.5, 1.0, 1.0, 1.0]


def test_two_planes_multiply_and_one_plane_in_two_boundaries_counts_once(model):
    lower, upper = _rect(0, -5e-3, -5e-3, 10e-3, 5e-3, "yz"), _rect(0, -5e-3, 0, 10e-3, 5e-3, "yz")
    ground = _rect(0, -5e-3, 0, 10e-3, 10e-3)                    # z = 0
    port = _rect(0, 0, 0, 1e-3, 2e-3, "xz")
    tall = [_rect(0, 1e-3, -1e-3, 1e-3, 1e-3, "xz"), _rect(0, 1e-3, 0, 1e-3, 1e-3, "xz")]
    model.model.occ.synchronize()
    assert _bridge([("H", "A", [upper], 0.5), ("E", "B", [ground], 2.0)])([port]) == 1.0      # 0.5 x 2
    assert _bridge([("H", "A", [upper], 0.5), ("H", "B", [ground], 0.5)])([port]) == 0.25
    assert _bridge([("H", "A", [lower], 0.5), ("H", "B", [upper], 0.5)])(tall) == 0.5


def test_multiplier_one_and_the_wrong_type_are_named(model, monkeypatch):
    from hertzon.solver import bridge as B
    side, port = _rect(0, -5e-3, -5e-3, 10e-3, 10e-3, "yz"), _rect(0, 0, -1e-3, 1e-3, 2e-3, "xz")
    model.model.occ.synchronize()
    said = []
    monkeypatch.setattr(B, "warn", said.append)
    _bridge([("H", "Sym", [side], 1.0)])([port])
    assert len(said) == 1 and "Set the multiplier to 0.5" in said[0]
    _bridge([("H", "Sym", [side], 2.0)])([port])
    assert len(said) == 2 and "unusual for Perfect H" in said[1]
    _bridge([("H", "Sym", [side], 0.5)])([port])
    # a wave impedance is that of the full structure already, unless the S-parameters are referred to another one
    zw = {"ImpedanceDefinition": "Zwave", "Renormalize": "False"}
    _bridge([("H", "Sym", [side], 1.0)], "Wave Port", zw)([port])
    assert len(said) == 2
    _bridge([("H", "Sym", [side], 1.0)], "Wave Port", dict(zw, Renormalize="True"))([port])
    assert len(said) == 3


# ---- with EMerge: a parallel-plate line, Zo = eta h / w --------------------------------------------
def _plates(tmp_path, stype, cut, ports_only=False):
    """10 mm wide, 2 mm high, 20 mm long, magnetic walls at the sides; cut: a plane through the middle."""
    em = pytest.importorskip("emerge")
    from hertzon.kernel import occ as K
    from hertzon.model.design import Assignment, FaceRef, Project, Setup
    from hertzon.model.facetrack import track_faces
    from hertzon.solver import bridge as B
    from hertzon.solver.results import ResultStore
    w, h = (5 if cut == "H" else 10), (1 if cut == "E" else 2)
    p = Project()
    d = p.designs[0]
    d.settings["SolutionType"] = stype
    d.add_object("CreateBox", "Air", Position="0,0,0", XSize=f"{w}mm", YSize="20mm", ZSize=f"{h}mm").material = "air"
    K.ensure_gmsh("symmetry_line")
    t = K.tessellate(K.build_design(d, d.evaluator(p)))
    c, n = np.asarray(t["Air"].face_center), np.asarray(t["Air"].face_normal)

    def face(ax, side):
        k = [i for i in range(len(c)) if abs(n[i][ax]) > 0.99]
        return [FaceRef("Air", sorted(k, key=lambda i: c[i][ax])[side])]
    d.boundaries.append(Assignment("Wall", "Perfect H", {}, faces=face(0, 1)))
    d.boundaries.append(Assignment("Side", "Symmetry", {"Type": "Perfect H", "ImpedanceMultiplier": "0.5"},
                                   faces=face(0, 0)) if cut == "H" else
                        Assignment("Side", "Perfect H", {}, faces=face(0, 0)))
    if cut == "E":
        d.boundaries.append(Assignment("Middle", "Symmetry", {"Type": "Perfect E", "ImpedanceMultiplier": "2"},
                                       faces=face(2, 1)))
    for k in range(2):
        y = 20 * k
        d.excitations.append(Assignment(f"P{k + 1}", "Wave Port", {
            "PortNumber": str(k + 1), "NumberOfModes": "1", "ModeType": "TEM", "ImpedanceDefinition": "Zpv",
            "Renormalize": "True", "RenormImpedance": "50ohm", "Deembed": "False", "DeembedDistance": "0",
            "IntegrationLine": f"{w / 2}mm,{y}mm,0;{w / 2}mm,{y}mm,{h}mm"}, faces=face(1, k)))
    track_faces(d, t)
    st = Setup("Setup1")
    st.props.update(Frequency="3GHz", MaximumPasses="1", MinimumPasses="1")
    d.setups.append(st)
    out = tmp_path / f"{stype}_{cut}"
    b = B.Bridge(p, d, st, out)
    try:
        with em.Simulation(f"plates_{stype}_{cut}", save_file=False) as m:
            b.prepare(m)
            b.run_ports_only() if ports_only else b.run_adaptive()
    finally:
        B.TERMINALS = None
    return ResultStore(out).sparams("LastAdaptive")


@pytest.mark.parametrize("stype", ["Modal", "Terminal"])
@pytest.mark.parametrize("cut", ["", "E", "H"])
def test_half_lines_have_the_impedance_of_the_full_line(tmp_path, stype, cut):
    r = _plates(tmp_path, stype, cut)
    z = 376.730313668 * 2 / 10
    assert np.allclose(r["z0"], 50.0)
    assert np.allclose(r["zo"], z, rtol=2e-3)
    # S of a line of 75.3 ohm and 20 mm between 50 ohm ports
    g, l = 1j * 2 * np.pi * 3e9 / 299792458.0, 20e-3
    A, Bz, Cy = np.cosh(g * l), z * np.sinh(g * l), np.sinh(g * l) / z
    den = 2 * A + Bz / 50 + Cy * 50
    S11, S21 = (Bz / 50 - Cy * 50) / den, 2 / den
    assert abs(r["S"][0, 0, 0] - S11) < 3e-3
    assert abs(abs(r["S"][0, 1, 0]) - abs(S21)) < 3e-3


@pytest.mark.parametrize("cut", ["E", "H"])
def test_solve_ports_only_gives_the_full_line(tmp_path, cut):
    r = _plates(tmp_path, "Modal", cut, ports_only=True)
    assert np.allclose(r["z0"], 50.0)
    assert np.allclose(r["zo"], 376.730313668 * 2 / 10, rtol=2e-3)


# ---- port simulation (de-embedding of lumped ports) ------------------------------------------------
def _half_board():
    """The half x > 0 of a 3 mm trace on 1.5 mm, cut by a Perfect H plane, with a lumped port at y = 0."""
    from hertzon.model.design import Assignment, Project
    p = Project("t")
    d = p.designs[0]
    d.add_object("CreateBox", name="Sub", material="FR4_epoxy", Position="0,0,0", XSize="20mm", YSize="30mm", ZSize="1.5mm")
    d.add_object("CreateRectangle", name="Gnd", Position="0,0,0", Axis="Z", XSize="20mm", YSize="30mm")
    d.add_object("CreateRectangle", name="Tr", Position="0,0,1.5mm", Axis="Z", XSize="1.5mm", YSize="30mm")
    d.add_object("CreateRectangle", name="P1", Position="0,0,0", Axis="Y", XSize="1.5mm", ZSize="1.5mm")
    d.excitations.append(Assignment("1", "Lumped Port", {"PortNumber": "1", "Impedance": "50ohm",
                                                         "PortParasitics": "Port simulation"}, objects=["P1"]))
    d.boundaries.append(Assignment("PE", "Perfect E", {}, objects=["Gnd", "Tr"]))
    boxes = {"Sub": (0, 0, 0, 0.02, 0.03, 0.0015), "Gnd": (0, 0, 0, 0.02, 0.03, 0), "Tr": (0, 0, 0.0015, 0.0015, 0.03, 0.0015)}
    return p, d, boxes


@pytest.mark.parametrize("sign", [1.0, -1.0])
def test_the_line_of_a_cut_port_ends_at_the_plane(sign):
    pytest.importorskip("gmsh")
    from hertzon.kernel import occ as K
    from hertzon.solver import port_parasitics as PP
    p, d, boxes = _half_board()
    c, n = (0.00075, 0, 0.00075), (0, 1, 0)
    plane = ("H", np.array([sign, 0.0, 0.0]), 0.0, 0.5)
    aux = PP.aux_project(p, d, d.excitations[0], c, n, 0.003, boxes, ["Sub", "Gnd", "Tr"], 0.009, 1e9, 4e9,
                         signal=("Tr",), across=((1, 0, 0), 0.00075), planes=[plane])
    a = aux.designs[0]
    assert a.settings["AutoOpen"] == "Off" and not any(b.kind == "Symmetry" for b in d.boundaries)
    sym, rad = (next(b for b in a.boundaries if b.kind == k) for k in ("Symmetry", "Radiation"))
    assert sym.props == {"Type": "Perfect H", "ImpedanceMultiplier": "0.5"} and len(rad.faces) == 5
    K.ensure_gmsh("symmetry_port_simulation")
    t = K.tessellate(K.build_design(a, a.evaluator(aux)))
    air, face = t[sym.faces[0].obj], sym.faces[0].face
    assert np.allclose(air.face_normal[face], [-1, 0, 0]) and np.asarray(air.face_center)[face][0] == pytest.approx(0, abs=1e-12)
    lo, hi = np.asarray(air.points).min(0), np.asarray(air.points).max(0)
    for name in ("Sub", "Gnd", "Tr"):
        q = np.asarray(t[name].points)
        assert q[:, 0].min() == pytest.approx(0, abs=1e-12)                       # up to the plane
        assert np.all(q.min(0)[1:] > lo[1:]) and np.all(q.max(0) < hi)            # air on all other sides
    # another kind of plane is another line, also in the cache of the port simulations
    other = PP.aux_project(p, d, d.excitations[0], c, n, 0.003, boxes, ["Sub", "Gnd", "Tr"], 0.009, 1e9, 4e9,
                           planes=[("E", *plane[1:3], 2.0)])
    assert PP.signature(aux, c, n, (0, 0, 1), 0.003) != PP.signature(other, c, n, (0, 0, 1), 0.003)


def test_values_of_the_port_simulation_fit_the_port_in_the_model():
    """L, C and Zo of the whole port, referred to the part of it in the model, like its impedance."""
    from hertzon.solver.bridge import Bridge
    sim = {"port_l": 0.4e-9, "port_c": 0.02e-12, "line": {"freq": [1e9], "zo": [100.0], "zo_im": [1.0], "eeff": [3.0], "eeff_im": [0.0]}}
    b = types.SimpleNamespace(simulate_port=lambda *a: sim, ev=types.SimpleNamespace(length=lambda s: 1e-3))
    a = types.SimpleNamespace(name="1", props={"PortParasitics": "Port simulation", "Deembed": "True", "DeembedDistance": "1mm"})
    full, half = (Bridge.lumped_port_parasitics(b, a, 1e-3, 1e-3, [1], (0, 0, 1), m) for m in (1.0, 0.5))
    assert full["port_l"] == 0.4e-9 and full["line"]["zo"] == [100.0]
    assert half["port_l"] == pytest.approx(0.8e-9) and half["port_c"] == pytest.approx(0.01e-12)
    assert half["line"]["zo"] == [200.0] and half["line"]["zo_im"] == [2.0] and half["line"]["eeff"] == [3.0]
    Z, _ = _network()
    S = T.s_from_z(Z[:, :1, :1], [50.0])
    whole = deembed_renormalize(S, [50.0], [full], None, freq=F)[0]
    assert np.allclose(deembed_renormalize(S, [100.0], [dict(half, zmult=0.5)], None, freq=F)[0], whole)
