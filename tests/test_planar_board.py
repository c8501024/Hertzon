"""Planar designs with the setup option Board "As drawn": the board ends at its outline, the ground is as large as drawn."""
import json

import numpy as np
import pytest

from hertzon.model import schema
from hertzon.model.design import Assignment, Command, Project, Setup, Sweep
from test_planar import EXAMPLES, _copper, _microstrip, _port

pytest.importorskip("hertzon_mom")


def _as_drawn(d):
    d.setups[0].props["Board"] = "As drawn"
    return d


def _cut(d, name, tool):
    d.obj(name).history.append(Command.new("Subtract", Tools=tool, KeepOriginals="False"))
    d.obj(tool).consumed_by = name


def _read(p, d):
    from hertzon.solver.planar import extract
    return extract(p, d, d.evaluator(p), 2.45e9, finite=True)


def _inverted_f():
    """Printed inverted-F antenna 1 mm from the edge of a 30 x 45 mm board, ground and antenna on top."""
    p = Project()
    d = p.designs[0]
    d.settings["SolutionType"] = "Planar MoM"
    from hertzon.model.materials import Material
    p.materials.append(Material(name="sub", permittivity="4.4", loss_tangent="0.02"))
    d.add_object("CreateBox", "Board", material="sub", Position="0,0,-1.6mm", XSize="30mm", YSize="45mm", ZSize="1.6mm")
    for name, x, y, w, h in (("Ground", 0, 0, 30, 40), ("Short", 8.1053, 40, 0.8, 4), ("Arm", 8.1053, 43.2, 20.8947, 0.8),
                             ("Feed", 10.9053, 40.5, 0.8, 2.7), ("PortSheet", 10.9053, 40, 0.8, 0.5)):
        d.add_object("CreateRectangle", name, Position=f"{x}mm,{y}mm,0", Axis="Z", XSize=f"{w}mm", YSize=f"{h}mm")
    d.boundaries.append(_copper("Copper", ["Ground", "Short", "Arm", "Feed"]))
    d.excitations.append(_port("1", 1, "PortSheet", "11.3053mm,40mm,0;11.3053mm,40.5mm,0"))
    st = Setup("Setup1", props=schema.defaults(schema.PLANAR_SETUP))
    st.props.update(Frequency="2.4GHz", Board="As drawn")
    sw = Sweep("Sweep")
    sw.props.update(Distribution="Linear Count", Start="2.2GHz", Stop="2.7GHz", Count="6")
    st.sweeps.append(sw)
    d.setups.append(st)
    return p, d


def test_new_setups_start_as_drawn_and_old_solutions_stay_valid(tmp_path):
    from hertzon.model.planar_stage import planar_copy
    from hertzon.solver.keys import model_key, setup_key
    from hertzon.solver.planar import finite_board
    assert schema.defaults(schema.PLANAR_SETUP)["Board"] == "As drawn"
    p, d = _microstrip()                          # Board "Infinite"
    st = d.setups[0]
    key = setup_key(st, d)
    assert not finite_board(st)
    p.save(tmp_path / "now.hzn")
    st.props.pop("Board")                         # a setup saved before the option existed
    assert setup_key(st, d) == key and not finite_board(st)
    p.save(tmp_path / "old.hzn")
    now, old = (Project.load(tmp_path / f).designs[0] for f in ("now.hzn", "old.hzn"))
    assert old.setups[0].props["Board"] == "Infinite" and setup_key(old.setups[0], old) == setup_key(now.setups[0], now)
    assert planar_copy(old).setups[0].props["Board"] == "As drawn"                # as the wizard makes a design planar
    st.props["Board"] = "As drawn"
    assert setup_key(st, d) != key and finite_board(st)
    # a 3D FEM design does not use the option: its solutions stay valid when it is left in the setup
    d.settings["SolutionType"] = "Modal"
    keys = model_key(p, d, st), setup_key(st, d)
    st.props.pop("Board")
    assert (model_key(p, d, st), setup_key(st, d)) == keys


def test_board_of_a_new_setup():
    """As drawn wherever that can be solved, else infinite with the reason."""
    from hertzon.solver.planar import add_boards, new_board
    p = Project()
    assert new_board(p, p.designs[0], 1e9) == ("As drawn", "")                    # nothing drawn yet
    p, d = _microstrip()
    assert new_board(p, d) == new_board(p, d, 3e9) == ("As drawn", "")
    board, why = new_board(p, d, 60e9)
    assert board == "Infinite" and "unknowns at 60 GHz" in why
    d.excitations[1].kind = "Wave Port"
    board, why = new_board(p, d, 3e9)
    assert board == "Infinite" and "Lumped Ports only" in why
    p, d = _microstrip()                                                          # the outer boundary is the ground
    d.objects = [o for o in d.objects if o.name != "Ground"]
    d.boundaries = [b for b in d.boundaries if b.name != "Gnd"]
    board, why = new_board(p, d, 3e9)
    assert board == "Infinite" and "ground" in why
    p, d = _microstrip()
    d.add_object("CreateBox", "Upper", material="sub", Position="-W/2,0,h", XSize="W", YSize="L", ZSize="h")
    assert new_board(p, d) == new_board(p, d, 3e9) == ("As drawn", "")
    d.obj("Upper").history[0].props["YSize"] = "L/2"                              # layers that do not end together
    board, why = new_board(p, d)
    assert board == "Infinite" and "different outlines" in why
    p, d = _inverted_f()                                                          # neither can be solved: no reason to change
    d.excitations[0].kind = "Wave Port"
    assert new_board(p, d, 2.4e9) == ("As drawn", "")
    # setups of a design that has become planar; an option that is set stays
    p, d = _microstrip()
    d.setups[0].props.pop("Board")
    d.setups.append(Setup("Setup2", props={"Frequency": "3GHz", "Board": "Infinite"}))
    d.setups.append(Setup("Setup3", props={"Frequency": "60GHz"}))
    why = add_boards(p, d)
    assert [s.props["Board"] for s in d.setups] == ["As drawn", "Infinite", "Infinite"]
    assert set(why) == {"Setup1", "Setup3"} and why["Setup1"] == "" and "unknowns" in why["Setup3"]


def test_window_gives_new_setups_a_board(monkeypatch):
    """Add Solution Setup and the change of the solution type in the window."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    mw = pytest.importorskip("hertzon.gui.main_window", exc_type=ImportError)
    from types import SimpleNamespace

    from PySide6.QtWidgets import QApplication, QDialog
    app = QApplication.instance() or QApplication([])

    def window(p, d):
        d.setups.clear()
        doc = SimpleNamespace(project=p, design=d, evaluator=lambda: d.evaluator(p), checkpoint=lambda: None,
                              commit=lambda *a, **k: None)
        w = SimpleNamespace(des=d, doc=doc, _check_port_backing=lambda: None,
                            msgs=SimpleNamespace(add=lambda level, text: said.append(text)))
        for name in ("add_setup", "_new_board", "_check_board", "solution_type"):
            setattr(w, name, getattr(mw.MainWindow, name).__get__(w))
        return w

    said, notes, answer = [], [], ["Infinite Board"]
    frequency = ["3GHz"]

    def edit(parent, doc, s, note=""):
        notes.append(note)
        s.props["Frequency"] = frequency[0]
        return True

    monkeypatch.setattr(mw, "edit_setup", edit)
    p, d = _microstrip()
    w = window(p, d)
    w._ask_board = lambda why, coarse: said.append(why) or (answer[0] if coarse else "Keep")
    w.add_setup()
    assert d.setups[0].props["Board"] == "As drawn" and notes == [""] and said == []
    frequency[0] = "60GHz"                       # too large at the frequency entered: asks
    w.add_setup()
    assert d.setups[1].props["Board"] == "Infinite" and "unknowns at 60 GHz" in said.pop()
    answer[0] = "Keep"
    w.add_setup()
    assert d.setups[2].props["Board"] == "As drawn" and d.setups[2].props["MeshLevel"] == "Fast" and said.pop()
    answer[0] = "Coarse Mesh"
    w.add_setup()
    assert d.setups[3].props["Board"] == "As drawn" and d.setups[3].props["MeshLevel"] == "Coarse" and said.pop()
    d.setups.pop()
    d.add_object("CreateBox", "Upper", material="sub", Position="-W/2,0,h", XSize="W", YSize="L/2", ZSize="h")
    w.add_setup()
    assert d.setups[3].props["Board"] == "Infinite" and "different outlines" in notes[-1] and said == []

    # a 3D FEM design becomes planar
    monkeypatch.setattr(mw, "SolutionTypeDialog", lambda doc, parent: SimpleNamespace(
        exec=lambda: QDialog.Accepted, result=lambda: {"SolutionType": "Planar MoM"}))
    p, d = _microstrip()
    w = window(p, d)
    d.settings["SolutionType"] = "Modal"
    d.setups.append(Setup("Setup1"))
    w.solution_type()
    assert d.setups[0].props["Board"] == "As drawn" and said == []
    p, d = _microstrip()
    d.excitations[0].kind = "Wave Port"
    w = window(p, d)
    d.settings["SolutionType"] = "Modal"
    d.setups.append(Setup("Setup1"))
    w.solution_type()
    assert d.setups[0].props["Board"] == "Infinite" and "Setup1: Board is 'Infinite'" in said.pop()
    app.processEvents()


def test_reads_the_board_as_drawn():
    """A ground that covers part of the board, a cut corner, a via, a vertical port and one across a gap."""
    p, d = _microstrip()
    d.obj("Ground").history[0].props["XSize"] = "0.75*W"
    d.add_object("CreateBox", "Corner", material="sub", Position="W/2-3mm,L-4mm,-1mm", XSize="5mm", YSize="6mm", ZSize="3mm")
    _cut(d, "Substrate", "Corner")
    d.add_object("CreateCylinder", "Via", material="copper", Position="-w/2+0.3mm,L-1mm,0", Axis="Z", Radius="0.15mm",
                 Height="h")
    d.obj("P2").history[0].props.update(Position="-w/2,L/2,h", Axis="Z", YSize="0.4mm")
    d.add_object("CreateRectangle", "Gap", Position="-w,L/2,h", Axis="Z", XSize="2*w", YSize="0.4mm")
    _cut(d, "Trace", "Gap")
    d.excitations[1].props["IntegrationLine"] = "0,L/2+0.4mm,h;0,L/2,h"
    m = _read(p, d)
    assert m.board.area == pytest.approx((20 * 30 - 3 * 4) * 1e-6, rel=1e-6)
    assert m.metal[0].area == pytest.approx(0.75 * 20 * 30 * 1e-6, rel=1e-6)
    assert m.planes == [] and len(m.vias) == 1 and m.vias[0]["r"] == pytest.approx(0.15e-3, rel=1e-6)
    a, b = m.ports
    assert a["ref"] == pytest.approx((0, 0), abs=1e-9) and a["dir"] == pytest.approx((0, -1)) and "gap" not in a
    assert b["ref"] == pytest.approx((0, 15.4e-3), abs=1e-9) and b["dir"] == pytest.approx((0, -1), abs=1e-9)
    assert b["gap"] == pytest.approx(0.4e-3) and b["width"] == pytest.approx(1.1e-3) and b["interface"] == 1
    d.excitations[1].props["IntegrationLine"] = ""  # across the sides that touch metal
    assert _read(p, d).ports[1]["ref"] == pytest.approx((0, 15e-3), abs=1e-9)
    geo = m.geometry()
    assert geo["ports"][1]["layer"] == 1 and geo["vias"][0]["n"] == 8 and len(geo["board"]["coordinates"][0]) == 7


def _four_layers():
    """Copper on four interfaces of a board of three dielectrics with fillings beside the inner copper: a line on top over
    the upper ground, one on the underside over the lower ground, a via between them through a hole in both grounds and a
    via that joins the grounds."""
    from hertzon.model.materials import Material
    p = Project()
    d = p.designs[0]
    d.settings["SolutionType"] = "Planar MoM"
    p.materials += [Material(name="core", permittivity="4.4", loss_tangent="0.02"),
                    Material(name="pre", permittivity="4.1", loss_tangent="0.015")]
    z = [0, 0.2, 0.235, 1.2, 1.235, 1.435]                 # mm: the 0.035 mm are the thickness of the inner copper
    for i, mat in enumerate(("pre", "pre", "core", "pre", "pre")):
        d.add_object("CreateBox", f"Layer{i}", material=mat, Position=f"0,0,{z[i]}mm", XSize="20mm", YSize="12mm",
                     ZSize=f"{z[i + 1] - z[i]:.6g}mm")
    sheets = {"Top": (2, 5.8, z[5], 8.3, 0.4), "Under": (9.7, 5.8, z[0], 8.3, 0.4), "Gnd1": (0, 0, z[1], 20, 12),
              "Gnd2": (0, 0, z[3], 20, 12)}
    for name, (x, y, h, w, l) in sheets.items():
        d.add_object("CreateRectangle", name, Position=f"{x}mm,{y}mm,{h}mm", Axis="Z", XSize=f"{w}mm", YSize=f"{l}mm")
    for name in ("Gnd1", "Gnd2"):
        d.add_object("CreateCircle", f"Hole{name}", CenterPosition=f"10mm,6mm,{sheets[name][2]}mm", Axis="Z", Radius="0.6mm")
        _cut(d, name, f"Hole{name}")
    d.add_object("CreateCylinder", "Through", material="copper", CenterPosition="10mm,6mm,0", Axis="Z", Radius="0.15mm",
                 Height=f"{z[5]}mm")
    d.add_object("CreateCylinder", "Joint", material="copper", CenterPosition=f"10mm,8mm,{z[1]}mm", Axis="Z",
                 Radius="0.15mm", Height=f"{z[3] - z[1]}mm")
    d.add_object("CreateRectangle", "P1", Position=f"2mm,5.8mm,{z[3]}mm", Axis="X", YSize="0.4mm", ZSize=f"{z[5] - z[3]}mm")
    d.add_object("CreateRectangle", "P2", Position="18mm,5.8mm,0", Axis="X", YSize="0.4mm", ZSize=f"{z[1]}mm")
    d.boundaries.append(_copper("Copper", list(sheets)))
    d.excitations += [_port("1", 1, "P1", f"2mm,6mm,{z[3]}mm;2mm,6mm,{z[5]}mm"),
                      _port("2", 2, "P2", f"18mm,6mm,{z[1]}mm;18mm,6mm,0")]
    st = Setup("Setup1", props=schema.defaults(schema.PLANAR_SETUP))
    st.props.update(Frequency="2GHz", Board="As drawn")
    d.setups.append(st)
    return p, d


def test_reads_a_board_of_several_layers():
    from hertzon.solver.planar import PlanarError, check_design, new_board
    p, d = _four_layers()
    assert new_board(p, d, 2e9) == ("As drawn", "")
    m = _read(p, d)
    # the filling is one layer with the prepreg next to it where no metal lies between them
    assert m.z == pytest.approx([0, 0.2e-3, 0.235e-3, 1.2e-3, 1.435e-3], abs=1e-9)
    assert [q["er"] for q in m.layers] == [4.1, 4.1, 4.4, 4.1] and m.layers[3]["names"] == ["Layer3", "Layer4"]
    assert sorted(m.metal) == [0, 1, 3, 4] and m.metal[1].area == pytest.approx((240 - np.pi * 0.36) * 1e-6, rel=1e-3)
    assert sorted((v["from"], v["to"]) for v in m.vias) == [(3, 1), (4, 0)]
    a, b = m.ports
    assert (a["ground"], a["interface"], a["invert"]) == (3, 4, False) and a["dir"] == pytest.approx((-1, 0))
    assert (b["ground"], b["interface"], b["invert"]) == (1, 0, False) and b["dir"] == pytest.approx((1, 0))
    d.excitations[1].props["IntegrationLine"] = ""         # upwards, as in 3D FEM: from the line to the ground above it
    b = _read(p, d).ports[1]
    assert (b["ground"], b["interface"], b["invert"]) == (1, 0, True)
    geo = m.geometry()
    assert len(geo["layers"]) == 4 and geo["ports"][1]["from"] == 1 and geo["ports"][1]["to"] == 0
    assert any("4 layer(s), metal on 4 interface(s), 2 via(s), 2 port(s)" in t for _, t in check_design(p, d))
    d.obj("P2").history[0].props["ZSize"] = "1.2mm"        # through the ground
    with pytest.raises(PlanarError, match="crosses the metal at z = 0.2 mm"):
        _read(p, d)
    d.obj("P2").history[0].props["ZSize"] = "0.1mm"
    with pytest.raises(PlanarError, match="from the metal on one face of a dielectric layer to that on another"):
        _read(p, d)
    p, d = _four_layers()
    d.obj("Joint").history[0].props["Height"] = "0.5mm"
    with pytest.raises(PlanarError, match="from one face of a dielectric layer to another"):
        _read(p, d)


def test_line_through_a_board_of_four_layers(tmp_path):
    """From the line on top through the via to the line on the underside; currents of all sheets and the far field."""
    from hertzon.model.design import InfiniteSphere
    from hertzon.solver import farfield_post
    from hertzon.solver.planar import PlanarRun
    from hertzon.solver.results import ResultStore
    p, d = _four_layers()
    PlanarRun(p, d, d.setups[0], tmp_path).run()
    assert json.loads((tmp_path / "status.json").read_text())["state"] == "done"
    store = ResultStore(tmp_path)
    S = store.npz("sparams_LastAdaptive.npz")["S"][0]
    assert abs(S[1, 0] - S[0, 1]) < 1e-5 and abs(S[1, 0]) > 0.9 and abs(S[0, 0]) < 0.3
    f = store.npz("fields_LastAdaptive.npz")
    assert [f[f"nodes_{i}"][0, 2] for i in range(4)] == pytest.approx([1.435e-3, 1.2e-3, 0.2e-3, 0])
    props = schema.defaults(schema.INFINITE_SPHERE) | {"ThetaStart": "0deg", "ThetaStop": "180deg", "ThetaStep": "5deg",
                                                       "PhiStart": "0deg", "PhiStop": "360deg", "PhiStep": "10deg"}
    d.spheres.append(InfiniteSphere("Sphere", props))
    ff = farfield_post.compute_sphere(store.npz("huygens_LastAdaptive.npz"), props, d.evaluator(p), d)
    U = (np.abs(ff["E_0_1"]) ** 2).sum(0) / 2 / 376.73
    rad = np.trapezoid(np.trapezoid(U, ff["phi"], axis=1) * np.sin(ff["theta"]), ff["theta"])
    assert rad == pytest.approx(ff["Prad_0_1"][0], rel=0.03)


def test_what_a_board_as_drawn_cannot_have():
    from hertzon.solver.planar import PlanarError, check_design
    p, d = _microstrip()
    d.add_object("CreateBox", "Upper", material="sub", Position="-W/2,0,h", XSize="W/2", YSize="L", ZSize="h")
    with pytest.raises(PlanarError, match="different outlines"):
        _read(p, d)
    d.obj("Upper").history[0].props.update(XSize="W", Position="-W/2,0,h+1mm")
    with pytest.raises(PlanarError, match="stacked without gaps"):
        _read(p, d)
    p, d = _microstrip()
    d.excitations[1].kind = "Wave Port"
    with pytest.raises(PlanarError, match="Lumped Ports only"):
        _read(p, d)
    p, d = _microstrip()
    d.boundaries[0].enabled = False                # no ground where the ports end: only drawn metal counts
    with pytest.raises(PlanarError, match="no ground on the bottom"):
        _read(p, d)
    p, d = _microstrip()
    d.add_object("CreateRectangle", "Side", Position="-W/2,0,0", Axis="X", YSize="L", ZSize="h")
    d.boundaries.append(Assignment("Plated", "Perfect E", {}, objects=["Side"]))
    with pytest.raises(PlanarError, match="vertical face"):
        _read(p, d)
    p, d = _microstrip()
    d.excitations[1].props["Impedance"] = "50+10j ohm"
    assert any(level == "error" and "real port impedance" in m for level, m in check_design(p, _as_drawn(d)))
    # the infinite board says where the option is
    p, d = _microstrip()
    d.obj("Ground").history[0].props["XSize"] = "W/2"
    d.add_object("CreateBox", "Below", material="air", Position="-W/2,0,-2mm", XSize="W", YSize="L", ZSize="2mm")
    assert any(level == "error" and "'As drawn'" in m for level, m in check_design(p, d))
    assert not any(level == "error" for level, m in check_design(p, _as_drawn(d)) if "covers only" in m)


def test_line_on_a_board_as_drawn():
    """The matched lossless line of test_planar with its real ends: the same phase as on the infinite board."""
    from hertzon.solver.planar_tune import solve_at
    p, d = _microstrip()
    far = solve_at(p, d, "Setup1", "Sweep", {})
    r = solve_at(p, _as_drawn(d), "Setup1", "Sweep", {})
    S = r["S"]
    assert S.shape == (21, 2, 2) and list(r["z0"]) == [50.0, 50.0] and r["unknowns"] > 500
    assert np.allclose(S[:, 0, 1], S[:, 1, 0], atol=1e-6)
    assert np.abs(S[:, 0, 0]).max() < 0.12
    lost = 1 - np.abs(S[:, 0, 0]) ** 2 - np.abs(S[:, 1, 0]) ** 2
    assert lost.min() > -1e-3 and lost.max() < 0.01                       # radiation at 5 GHz
    a, b = (np.unwrap(np.angle(q["S"][:, 1, 0])) for q in (r, far))
    assert np.ptp(a) == pytest.approx(np.ptp(b), rel=0.03)


def test_antenna_at_the_board_edge(tmp_path, monkeypatch):
    """S11, efficiency and pattern of the inverted-F antenna. References: adaptive 3D FEM of the same design (S11 of the
    finest mesh; at 2.45 GHz 89 % radiation efficiency, directivity 2.2 dBi to both sides of the board)."""
    from hertzon.mcp import tools
    from hertzon.model.design import InfiniteSphere
    from hertzon.solver import farfield_post
    from hertzon.solver.planar import PlanarRun
    from hertzon.solver.results import ResultStore, results_dir
    monkeypatch.setenv("HERTZON_MCP_MODE", "file")                          # no window that stays open after the test
    p, d = _inverted_f()
    d.setups[0].sweeps[0].props["SaveFarFields"] = "True"
    d.spheres.append(InfiniteSphere("Sphere", schema.defaults(schema.INFINITE_SPHERE)))
    p.save(str(tmp_path / "ifa.hzn"))
    project = str(tmp_path / "ifa.hzn")
    tmp_path = results_dir(project, d.name, "Setup1")
    tmp_path.mkdir(parents=True)
    PlanarRun(p, d, d.setups[0], tmp_path).run()
    assert json.loads((tmp_path / "status.json").read_text())["state"] == "done"
    r = np.load(tmp_path / "sparams_Sweep.npz")
    fem = np.array([0.465 + 0.002j, 0.206 - 0.068j, -0.03 + 0j, -0.189 + 0.151j])
    assert np.abs(r["S"][:4, 0, 0] - fem).max() < 0.09
    f = np.load(tmp_path / "fields_LastAdaptive.npz")
    assert set(f.files) >= {"nodes_0", "tris_0", "Jsurf_0_1_0"} and f["nodes_0"][:, 2] == pytest.approx(0)
    props = schema.defaults(schema.INFINITE_SPHERE) | {"ThetaStart": "0deg", "ThetaStop": "180deg", "ThetaStep": "5deg",
                                                        "PhiStart": "0deg", "PhiStop": "360deg", "PhiStep": "10deg"}
    store = ResultStore(tmp_path)
    for label, n in (("LastAdaptive", 1), ("Sweep", 6)):
        assert len(farfield_post.stored_frequencies(store, label)) == n
        ff = farfield_post.compute_sphere(store.npz(f"huygens_{label}.npz"), props, d.evaluator(p), d)
        assert "gnd" not in ff
        for k in range(n):
            U = (np.abs(ff[f"E_{k}_1"]) ** 2).sum(0) / 2 / 376.73
            rad = np.trapezoid(np.trapezoid(U, ff["phi"], axis=1) * np.sin(ff["theta"]), ff["theta"])
            assert rad == pytest.approx(ff[f"Prad_{k}_1"][0], rel=0.015)
            for t in (0, -1):
                assert 10 * np.log10(4 * np.pi * U[t, 0] / rad) == pytest.approx(2.15, abs=0.4)
    acc = 1 - np.abs(r["S"][:, 0, 0]) ** 2
    eff = [ff[f"Prad_{k}_1"][0] / acc[k] for k in range(6)]
    assert 0.85 < min(eff) and max(eff) < 0.92
    # the efficiency table of an AI assistant: some or all frequencies, the far fields of the sweep read once
    ask = {"project": project, "setup": "Setup1", "kind": "efficiency", "solution": "Sweep"}
    tools.t_get_results(ask)                                              # the sphere is computed and stored
    loads, load = [], ResultStore._load
    monkeypatch.setattr(ResultStore, "_load", lambda self, name: loads.append(name) or load(self, name))
    table = tools.t_get_results(ask)
    assert loads.count("farfield_Sphere_Sweep.npz") == 1 and "note" not in table
    assert [q["freq_GHz"] for q in table["rows"]] == pytest.approx([2.2, 2.3, 2.4, 2.5, 2.6, 2.7])
    assert [q["radiation_efficiency"] for q in table["rows"]] == pytest.approx(eff, abs=2e-3)
    assert [q["freq_GHz"] for q in tools.t_get_results(ask | {"frequencies": ["2.41GHz"]})["rows"]] == [2.4]
    table = tools.t_get_results(ask | {"max_points": 2})
    assert [q["freq_GHz"] for q in table["rows"]] == [2.2, 2.7] and "2 of 6" in table["note"]
    # without the option the far fields of the sweep go away
    d.setups[0].sweeps[0].props["SaveFarFields"] = "False"
    PlanarRun(p, d, d.setups[0], tmp_path).run()
    assert not (tmp_path / "huygens_Sweep.npz").exists() and (tmp_path / "huygens_LastAdaptive.npz").exists()


def test_more_frequencies_at_a_resonance(tmp_path):
    """The resonance lies between the frequencies of the sweep. With the option the solver adds some there, enough for what lies between
    them, and keeps those of the sweep. Far from the resonance nothing is added."""
    from scipy.interpolate import CubicSpline
    from hertzon.solver.keys import setup_key
    from hertzon.solver.planar import PlanarRun, solve_model
    p, d = _inverted_f()
    st, grid = d.setups[0], np.linspace(1e9, 4e9, 7)
    sw = st.sweeps[0].props
    sw.update(Start="1GHz", Stop="4GHz", Count="7", SaveFarFields="True")
    before = setup_key(st, d)
    assert "Resonances" in {q.name for q in schema.sweep_props(d)} and "Resonances" not in {q.name for q in schema.SWEEP}
    sw["Resonances"] = "False"
    assert setup_key(st, d) == before                                       # sweeps of older files have the option off
    sw["Resonances"] = "True"
    assert setup_key(st, d) != before
    PlanarRun(p, d, st, tmp_path).run()
    r, h = np.load(tmp_path / "sparams_Sweep.npz"), np.load(tmp_path / "huygens_Sweep.npz")
    f, S = r["freq"], r["S"][:, 0, 0]
    assert set(grid) <= set(f) and (np.diff(f) > 0).all() and 12 < len(f) < 28
    more = np.setdiff1d(f, grid)
    assert (abs(more - 2.45e9) > 1e9).sum() <= 2
    assert h["closer"][0] == 1 and [h[f"freq_{k}"][0] for k in range(len(f))] == list(f) and f"freq_{len(f)}" not in h
    at = np.array([1.21e9, 1.9e9, 2.31e9, 2.37e9, 2.44e9, 2.58e9, 2.83e9, 3.3e9, 3.77e9])
    want = solve_model(_read(p, d), 2.4e9, [("Sweep", at)])["Sweep"][1][:, 0, 0]
    assert abs(CubicSpline(f, S)(at) - want).max() < 0.004
    assert abs(CubicSpline(grid, S[np.searchsorted(f, grid)])(at) - want).max() > 0.2


@pytest.mark.parametrize("level, advice", [("Fast", "Use the Mesh Level Coarse, a lower"), ("Coarse", "Use fewer nets or a part of the board (Import PCB")])
def test_too_large_for_the_memory(monkeypatch, level, advice):
    from hertzon_mom import boardmodel

    from hertzon.solver import planar_board, sysmem
    p, d = _inverted_f()
    monkeypatch.setattr(boardmodel, "_free_memory", lambda: 3e8)
    monkeypatch.setattr(sysmem, "free_memory", lambda: 3e8)
    with pytest.raises(planar_board.PlanarError) as e:
        planar_board.solve_board(_read(p, d), 2.4e9, [], level)
    assert " unknowns need 0." in str(e.value) and "GB of memory, 0.3 GB are free. " + advice in str(e.value)


def test_low_frequencies(monkeypatch):
    """Far below its resonance the inverted-F antenna is a loop of copper through the port. The higher the frequency, the closer the
    current flows along the loop and in the skin of the metal: the inductance falls a little, and the resistance grows."""
    import hertzon_mom.boardmodel
    from hertzon.solver.planar import PlanarError, solve_model
    p, d = _inverted_f()
    model, warned = _read(p, d), []
    f = np.array([1e3, 1e5, 1e6, 10e6, 30e6, 100e6])
    s = solve_model(model, 2.4e9, [("Sweep", f)], warn=warned.append)["Sweep"][1][:, 0, 0]
    z = 50 * (1 + s) / (1 - s)
    inductance = z.imag / (2 * np.pi * f)
    assert inductance == pytest.approx(np.full(6, 5.6e-9), rel=0.08) and (np.diff(inductance) < 0).all()
    assert (np.diff(z.real) > 0).all() and z.real[1] == pytest.approx(z.real[0], rel=0.05)
    assert not warned
    with pytest.raises(PlanarError, match="1 kHz"):
        solve_model(model, 2.4e9, [("Sweep", np.array([10.0, 2.4e9]))])
    # an estimated error of S is a warning, not only a line
    monkeypatch.setattr(hertzon_mom.boardmodel, "UNSURE", 1e-9)
    solve_model(model, 2.4e9, [], warn=warned.append)
    assert len(warned) == 1 and "S may be off by" in warned[0]


def test_example_inverted_f():
    """examples/PlanarInvertedF_2G4.hzn: matched at 2.45 GHz, and the efficiency report has its far fields."""
    from hertzon.solver.planar_tune import solve_at
    p = Project.load(EXAMPLES / "PlanarInvertedF_2G4.hzn")
    d = p.designs[0]
    assert d.setups[0].props["Board"] == "As drawn" and d.setups[0].sweeps[0].props["SaveFarFields"] == "True"
    r = solve_at(p, d, "Setup1", "Sweep", {})
    s = np.abs(r["S"][:, 0, 0])
    assert r["freq"][s.argmin()] == pytest.approx(2.45e9, rel=0.012) and s.min() < 0.08


def test_install_check(capsys):
    """The check that the build runs on Windows and macOS solves the example of a board as drawn too."""
    from hertzon.solver.planar_tune import check
    assert check(str(EXAMPLES / "Microstrip.hzn")) == 0
    assert "board as drawn" in capsys.readouterr().out


def test_vias_side_by_side_are_thinned_out_on_request():
    from shapely.geometry import box
    from hertzon.solver.keys import setup_key
    from hertzon.solver.planar import PlanarModel, via_spacing
    from hertzon.solver.planar_board import thin_vias
    left, right = box(0, 0, 10e-3, 10e-3), box(10.1e-3, 0, 20e-3, 10e-3)          # two nets on top over one ground
    m = PlanarModel(z=[0, 1e-3], layers=[], planes=[], metal={0: box(0, 0, 20e-3, 10e-3), 1: left.union(right)})
    m.vias = [{"x": x * 1e-3, "y": y * 1e-3, "r": 2e-4, "n": 8, "from": 1, "to": 0, "name": f"v{x}{y}"}
              for x in (1, 2, 3, 9.8, 10.4, 19) for y in (4, 5, 6)]
    thin_vias(m, 2.5e-3)
    xy = [(round(v["x"] * 1e3, 1), round(v["y"] * 1e3, 1)) for v in m.vias]
    assert len(xy) < 9 and (19, 5) in xy
    assert any(9 < x < 10 for x, _ in xy) and any(10 < x < 11 for x, _ in xy)     # near each other, not the same net
    assert "18 vias thinned out" in m.notes[-1]
    p, d = _inverted_f()
    st = d.setups[0]
    key = setup_key(st, d)
    assert via_spacing(st, d.evaluator(p)) == 0
    st.props["ViaSpacing"] = "3mm"
    assert via_spacing(st, d.evaluator(p)) == pytest.approx(3e-3) and setup_key(st, d) != key
    st.props.pop("ViaSpacing")
    assert setup_key(st, d) == key
