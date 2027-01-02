"""MCP tools of the design assistants, optimizers, derivative tuning and circuits (file mode, no FEM solve)."""
import cmath
import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hertzon.mcp import tools  # noqa: E402
from hertzon.mcp.protocol import Server  # noqa: E402


@pytest.fixture()
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))      # no live Hertzon window
    monkeypatch.setenv("HERTZON_MCP_MODE", "file")
    tools.S.default_path = None
    tools.S.designs.clear()
    return Server("hertzon", "test", tools.INSTRUCTIONS, tools.TOOLS)


def raw(srv, _tool, **args):
    return srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": _tool, "arguments": args}})["result"]


def call(srv, _tool, **args):
    res = raw(srv, _tool, **args)
    text = "\n".join(c["text"] for c in res["content"] if c["type"] == "text")
    assert not res["isError"], text
    return json.loads(text)


def error(srv, _tool, **args) -> str:
    res = raw(srv, _tool, **args)
    assert res["isError"]
    return res["content"][0]["text"]


def test_new_tools_are_listed(server):
    names = {t["name"] for t in server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]}
    assert {"list_structures", "create_structure", "apply_optimization", "compute_tuning", "get_tuning",
            "create_circuit", "get_circuit", "edit_circuit", "circuit_layout", "import_3d_designs"} <= names
    # one way to every structure: the designers of patch, hairpin and diplexer are keys of create_structure;
    # their old tools stay callable for older prompts but are not listed
    assert not {"create_patch_antenna", "create_hairpin_filter", "create_hairpin_diplexer"} & names


def test_old_designer_tools_still_work(server, tmp_path):
    call(server, "create_project", path=str(tmp_path / "old.hzn"))
    p = call(server, "create_patch_antenna", frequency_ghz=2.45)
    assert p["design"] == "Patch_2.45GHz" and p["optimization"]["optimizer"] == "Derivative Trust Region"


def test_patch_and_hairpin_assistants_and_optimizers(server, tmp_path):
    call(server, "create_project", path=str(tmp_path / "a.hzn"))
    p = call(server, "create_structure", key="patch", spec={"f0": 2.45})
    assert p["design_3d"] == "Patch_2.45GHz" and p["optimization"] == "PatchOpt"
    assert p["optimizations"][0]["optimizer"] == "Derivative Trust Region"
    assert 27 < float(p["variables"]["Lp"].removesuffix("mm")) < 30
    s = call(server, "get_project", design="Patch_2.45GHz")
    assert s["optimizations"][0]["name"] == "PatchOpt" and s["optimizations"][0]["solution"] == "Setup1 : LastAdaptive"
    assert "Unknown material" in error(server, "create_structure", key="patch", spec={"frequency_ghz": 2.45},
                                       material="nothing")
    assert "not a substrate" in error(server, "create_structure", key="patch", spec={"frequency_ghz": 2.45},
                                      material="copper")
    assert "give spec ['frequency_ghz']" in error(server, "create_structure", key="patch")
    assert "unknown field" in error(server, "create_structure", key="patch", spec={"f0": 2.45, "Lp": 3})

    h = call(server, "create_structure", key="hairpin", spec={"passband_ghz": [2.3, 2.6], "resonators": 3})
    assert h["design_3d"] == "Hairpin_N3" and h["optimizations"][0]["name"] == "HairpinCG"
    assert h["optimization"] == "HairpinSM" and h["circuit_model"] == "Hairpin_N3_Circuit"
    assert h["stopbands_ghz"] == [[2.0, 2.2], [2.7, 2.9]]
    # the trust region takes at most six variables; the hairpin optimization has six, a seventh is refused
    o = call(server, "set_optimization", design="Hairpin_N3", name="HairpinCG", optimizer="Derivative Trust Region",
             props={"MaxRounds": 4})
    assert o["props"]["Optimizer"] == "Derivative Trust Region" and o["props"]["MaxRounds"] == "4"
    call(server, "set_design", design="Hairpin_N3", variables={"extra": "1mm"})
    rows = o["variables"] + [{"name": "extra", "min": "0.5mm", "max": "2mm"}]
    assert "at most 6" in error(server, "set_optimization", design="Hairpin_N3", name="HairpinCG", variables=rows)
    assert "optimizer must be" in error(server, "set_optimization", design="Hairpin_N3", name="HairpinCG",
                                        optimizer="Simplex")


def test_diplexer_assistant(server, tmp_path):
    call(server, "create_project", path=str(tmp_path / "d.hzn"))
    r = call(server, "create_structure", key="diplexer", spec={
        "channel_a": {"passband_ghz": [2.25, 2.45]}, "channel_b": {"passband_ghz": [2.65, 2.85], "resonators": 5},
        "isolation_db": 30})
    assert r["design_3d"] == "Diplexer_N3_N5" and r["circuit_model"] == "Diplexer_N3_N5_Circuit"
    assert [o["name"] for o in r["optimizations"]] == ["DiplexerSM", "DiplexerCG"]
    assert "g2_B" in r["optimizations"][0]["variables"] and "j_A" in r["optimizations"][0]["variables"]
    s = call(server, "get_project", design="Diplexer_N3_N5")
    assert {"Diplexer_N3_N5", "Diplexer_N3_N5_Circuit"} <= {d if isinstance(d, str) else d["name"] for d in s["designs"]}
    t = call(server, "create_structure", key="diplexer", spec={
        "channel_a": {"passband_ghz": [2.0, 2.15]}, "channel_b": {"passband_ghz": [2.6, 2.75]},
        "channel_c": {"passband_ghz": [2.3, 2.45]}})
    assert t["design_3d"] == "Triplexer_N3_N3_N3" and "j_C" in t["optimizations"][0]["variables"]
    assert "overlap" in error(server, "create_structure", key="diplexer", spec={
        "channel_a": {"passband_ghz": [2.3, 2.5]}, "channel_b": {"passband_ghz": [2.4, 2.6]}})


def test_apply_optimization_and_tuning_state(server, tmp_path):
    from hertzon.solver.results import _safe, studies_dir
    path = str(tmp_path / "o.hzn")
    call(server, "create_project", path=path)
    call(server, "create_structure", key="patch", spec={"f0": 5.8})
    assert "no evaluated design" in error(server, "apply_optimization", optimization="PatchOpt")
    folder = studies_dir(path, "Patch_5.8GHz") / _safe("PatchOpt")
    folder.mkdir(parents=True)
    (folder / "history.json").write_text(json.dumps({"variables": ["Lp", "inset"], "evaluations": [
        {"eval": 0, "variables": {"Lp": "12mm", "inset": "3mm"}, "cost": 4.0},
        {"eval": 1, "variables": {"Lp": "12.2mm", "inset": "3.1mm"}, "cost": 0.5},
        {"eval": 2, "variables": {"Lp": "12.4mm", "inset": "3.2mm"}, "cost": None}]}))
    (folder / "best.json").write_text(json.dumps({"eval": 1, "variables": {"Lp": "12.2mm", "inset": "3.1mm"}, "cost": 0.5}))
    (folder / "status.json").write_text(json.dumps({"state": "done"}))
    # a finished optimization says that its best values are not in the design until they are applied
    for tool in ("get_status", "get_results"):
        r = call(server, tool, optimization="PatchOpt")
        assert "not in the design" in r["next"] and "apply_optimization(optimization='PatchOpt')" in r["next"]
    r = error(server, "get_results", kind="sparameters")
    assert "Setup1 is not solved: run_simulation(setup='Setup1')" in r
    r = call(server, "apply_optimization", optimization="PatchOpt")
    assert r["evaluation"] == 1 and r["applied"] == {"Lp": "12.2mm", "inset": "3.1mm"}
    for tool in ("get_status", "get_results"):
        assert "next" not in call(server, tool, optimization="PatchOpt")
    v = call(server, "get_project")["variables"]
    assert v["Lp"] == "12.2mm" and v["inset"] == "3.1mm"
    assert call(server, "apply_optimization", optimization="PatchOpt", evaluation=0)["applied"]["Lp"] == "12mm"
    # tuning needs a solved setup and plain variables
    assert call(server, "get_tuning")["state"] == "not computed"
    assert "Analyze Setup1 first" in error(server, "compute_tuning", variables=["Lp"])
    assert "plain value" in error(server, "compute_tuning", variables=["nothing"])
    assert "1 to 6" in error(server, "compute_tuning", variables=[])


def test_results_of_a_waveguide(server, tmp_path):
    """Light: the modes with their indices over the wavelength. Solve Ports Only has no S-parameters (they were null)."""
    import numpy as np
    from hertzon.model.expr import C0
    from hertzon.solver.results import ResultStore, results_dir
    path = str(tmp_path / "w.hzn")
    call(server, "create_project", path=path, units="nm")
    call(server, "set_setup", name="Modes", props={"Frequency": "1550nm", "PortsOnly": "True"})
    f = C0 / np.array([1600e-9, 1550e-9, 1500e-9])
    n = np.array([[2.39, 1.43], [2.44, 1.47], [2.49, 1.51]])
    ports = [{"name": "In", "number": 1, "kind": "Wave Port", "modes": 2, "mode_names": None}]
    st = ResultStore(results_dir(path, "Design1", "Modes"))
    st.save_sparams("Band", f, np.full((3, 2, 2), np.nan), [50, 50], ports, gamma=2j * np.pi * f[:, None] / C0 * n,
                    ports_only=True)
    r = call(server, "get_results", setup="Modes", kind="summary")["solutions"]["Band"]
    assert r["wavelength_nm"] == [1600, 1550, 1500] and r["modes"]["In_M2"]["n_eff"] == [1.43, 1.47, 1.51]
    assert r["modes"]["In_M1"]["n_g"][1] == pytest.approx(2.44 + 1550 * 0.1 / 100, abs=0.01)     # n - wl dn/dwl
    assert "S" not in r and "Solve Ports Only" in r["note"]
    assert "kind='ports'" in error(server, "get_results", setup="Modes", kind="sparameters")
    st.save_sparams("Band", f, np.tile(0.1 * np.eye(2), (3, 1, 1)), [50, 50], ports)
    r = call(server, "get_results", setup="Modes", kind="sparameters", params=["S11"], frequencies=["1500nm"])
    assert r["rows"] == [{"freq_GHz": 199862, "wavelength_nm": 1500, "S11_dB": -20, "S11_deg": 0}]


def test_circuit_of_photonic_parts(server, tmp_path):
    """A ring of a coupler and a waveguide: the first photonic part sets the sweep to wavelengths."""
    call(server, "create_project", path=str(tmp_path / "ring.hzn"))
    call(server, "create_circuit", name="Ring")
    c = call(server, "edit_circuit", add=[
        {"type": "PORT", "name": "P1", "x": 0, "y": 0},
        {"type": "DCOUPLER", "name": "A", "attach": "P1:1", "props": {"K": "0.1"}},
        {"type": "PORT", "name": "P2", "attach": "A:2"},
        {"type": "WGUIDE", "name": "W", "x": 40, "y": 100, "props": {"L": "2*pi*10um", "Neff": "2.35", "Ng": "4.3", "Alpha": "30"}}],
        connect=[{"from": "A:3", "to": "W:1"}, {"from": "A:4", "to": "W:2"}])
    assert "the sweep now runs from 1500 to 1600 nm (set_setup changes it)" in c["changed"] and c["unconnected_pins"] == []
    assert call(server, "run_simulation")["Setup1"]["state"] == "done"
    r = call(server, "get_results", kind="sparameters", params=["S21"], frequencies=["1550nm"])
    t, x = math.sqrt(0.9), cmath.exp(-2j * math.pi * 2.35 * 2 * math.pi * 10 / 1.55) * 10 ** (-30 * 2 * math.pi * 1e-3 / 20)
    assert r["rows"][0]["wavelength_nm"] == 1550
    assert r["rows"][0]["S21_dB"] == pytest.approx(20 * math.log10(abs((t - x) / (1 - t * x))), abs=0.01)


def test_circuit_build_solve_layout_and_back(server, tmp_path):
    call(server, "create_project", path=str(tmp_path / "c.hzn"))
    c = call(server, "create_circuit", name="Line")
    assert c["kind"] == "circuit" and "MLIN" in c["library"] and c["setups"][0]["name"] == "Setup1"
    c = call(server, "edit_circuit", add=[
        {"type": "PORT", "name": "P1", "x": 0, "y": 0},
        {"type": "MLIN", "name": "MS1", "attach": "P1:1", "props": {"W": "1.1mm", "L": "20mm"}},
        {"type": "PORT", "name": "P2", "attach": "MS1:2"}])
    nets = c["nets"]
    assert sorted(nets.values()) == [["MS1:2", "P2:1"], ["P1:1", "MS1:1"]] or \
        sorted(sorted(v) for v in nets.values()) == [["MS1:1", "P1:1"], ["MS1:2", "P2:1"]]
    assert c["unconnected_pins"] == [] and c["ports"] == ["P1", "P2"]
    # a stub by wire: placed apart, connected with connect
    c = call(server, "edit_circuit", add=[{"type": "MLOC", "name": "St", "x": 300, "y": 200, "props": {"L": "5mm"}}],
             connect=[{"from": "St:1", "to": "MS1:2"}])
    assert any("St:1" in v and "MS1:2" in v for v in c["nets"].values())
    assert "has no property" in error(server, "edit_circuit", add=[{"type": "R", "props": {"Q": "1"}}])
    assert "Unknown part type" in error(server, "edit_circuit", add=[{"type": "XYZ"}])
    c = call(server, "edit_circuit", remove=["St"], remove_wires=[0])
    assert [p["name"] for p in c["parts"]] == ["Sub1", "P1", "MS1", "P2"] and c["wires"] == []
    # solve: a matched 50 ohm line passes everything
    r = call(server, "run_simulation")
    assert r["Setup1"]["state"] == "done"
    sp = call(server, "get_results", kind="sparameters", params=["S21", "S11"], frequencies=["2GHz"])
    row = sp["rows"][0]
    assert row["S21_dB"] > -0.5 and row["S11_dB"] < -20
    assert sp["minimum_over_all_frequencies"]["S11"]["dB"] <= row["S11_dB"]
    named = call(server, "get_results", kind="sparameters", solution=f"Setup1 : {sp['solution']}", max_points=3)
    assert named["solution"] == sp["solution"] and len(named["rows"]) == 3
    assert "is not one of setup" in error(server, "get_results", kind="sparameters", setup="Other", solution="Setup1 : X")
    img = raw(server, "render_image")
    assert img["content"][-1]["type"] == "image"
    # 3D layout and back
    lay = call(server, "circuit_layout", action="create")
    assert lay["layout"] == "Line_Layout" and lay["variables"]["MS1_L"] == "20mm"
    call(server, "set_design", design="Line_Layout", variables={"MS1_L": "22mm"})
    back = call(server, "circuit_layout", design="Line", action="to_schematic")
    assert back["circuit"] == "Line" and back["changes"]
    ms1 = next(p for p in call(server, "get_circuit", design="Line")["parts"] if p["name"] == "MS1")
    assert ms1["props"]["L"] == "22mm"
    up = call(server, "circuit_layout", design="Line", action="update")
    assert up["rebuilt"]
    # and a circuit recognized from the 3D layout
    rc = call(server, "circuit_layout", design="Line_Layout", action="from_3d")
    assert rc["from"] == "Line_Layout" and rc["circuit"] == "Line_Layout_Circuit"
    ms = [p for p in call(server, "get_circuit", design=rc["circuit"])["parts"] if p["type"] == "MLIN"]
    assert len(ms) == 1 and ms[0]["props"]["L"] == "MS1_L"
    assert call(server, "circuit_layout", design=rc["circuit"], action="sync")["differences"] == []
    call(server, "set_design", design="Line_Layout", variables={"MS1_L": "21mm"})
    sy = call(server, "circuit_layout", design=rc["circuit"], action="sync")
    assert [d["name"] for d in sy["differences"]] == ["MS1_L"]
    sy = call(server, "circuit_layout", design="Line_Layout", action="sync", direction="to_circuit")
    assert sy["circuit"] == rc["circuit"] and sy["done"]
    assert "not a circuit design" in error(server, "get_circuit", design="Line_Layout")


def test_3d_design_block_in_a_circuit(server, tmp_path):
    src = str(tmp_path / "src.hzn")
    call(server, "create_project", path=src)
    call(server, "create_structure", key="patch", spec={"f0": 2.45, "optimization": False})
    call(server, "create_project", path=str(tmp_path / "dst.hzn"))
    imp = call(server, "import_3d_designs", file=src)
    assert imp["imported"] == ["Patch_2.45GHz"]
    call(server, "create_circuit", name="Feed")
    c = call(server, "edit_circuit", add=[{"type": "PORT", "name": "P1", "x": 0, "y": 0},
                                          {"type": "MLIN", "name": "MS1", "attach": "P1:1"},
                                          {"type": "EM", "name": "Ant", "attach": "MS1:2",
                                           "props": {"Design": "Patch_2.45GHz"}}])
    ant = next(p for p in c["parts"] if p["name"] == "Ant")
    assert ant["props"]["Ports"] == "1" and len(ant["pins"]) == 1
    assert c["unconnected_pins"] == []
    assert "3D design" in error(server, "edit_circuit", add=[{"type": "EM", "props": {"Design": "Nope"}}])


def test_exports_stackup_pcb_designs_and_examples(server, tmp_path):
    ex = call(server, "list_examples")
    assert any(e["name"] == "Microstrip" for e in ex["examples"])
    o = call(server, "open_example", name="Microstrip", path=str(tmp_path / "ms.hzn"))
    assert Path(o["project"]).exists()
    # stackup on a new design, then Gerber export and import into another design
    call(server, "create_project", path=str(tmp_path / "b.hzn"))
    st = call(server, "set_stackup", copper_layers=2, thickness="1mm", substrate=["0", "0", "20", "10"])
    assert [L["kind"] for L in st["stackup"]["layers"]] == ["Copper", "Dielectric", "Copper"]
    assert st["objects_made"] and any(k.startswith("stk_") for k in st["variables"])
    top = st["coordinate_systems"][0]
    call(server, "set_coordinate_system", name=top, set_working=True)
    call(server, "add_object", kind="CreateRectangle", name="Trace", props={"XSize": "20", "YSize": "1"})
    call(server, "assign", category="boundary", kind="Finite Conductivity", objects=["Trace"])
    call(server, "set_coordinate_system", name="Global", set_working=True)
    g = call(server, "export", kind="gerber", path=str(tmp_path / "gerber"))
    assert g["written"], g["messages"]
    s = call(server, "export", kind="step", path=str(tmp_path / "b"))
    assert Path(s["written"]).stat().st_size > 0
    sc = call(server, "export", kind="script", path=str(tmp_path / "b"))
    assert "emerge" in Path(sc["written"]).read_text(encoding="utf-8").lower()
    assert "no setup" in error(server, "export", kind="touchstone", path=str(tmp_path / "x"))
    call(server, "set_design", new_design="Imported")
    imp = call(server, "import_pcb", design="Imported", files=g["written"])
    assert imp["stackup"] and imp["report"]
    assert "true arcs" in json.dumps(imp["report"])           # the default
    names = [o["name"] for o in call(server, "get_project", design="Imported")["objects"]]
    assert len(names) > 1
    # copy and delete designs
    c = call(server, "manage_design", design="Imported", action="copy")
    assert c["design"] == "Imported_copy"
    d = call(server, "manage_design", design="Imported_copy", action="delete")
    assert "Imported_copy" not in d["designs"]


def test_circuit_touchstone_export(server, tmp_path):
    call(server, "create_project", path=str(tmp_path / "t.hzn"))
    call(server, "create_circuit", name="RC")
    call(server, "edit_circuit", add=[{"type": "PORT", "name": "P1", "x": 0, "y": 0},
                                      {"type": "R", "name": "R1", "attach": "P1:1", "props": {"R": "25ohm"}},
                                      {"type": "PORT", "name": "P2", "attach": "R1:2"}])
    call(server, "run_simulation")
    t = call(server, "export", kind="touchstone", path=str(tmp_path / "rc"))
    assert t["written"].endswith(".s2p") and t["ports"] == 2


def test_window_commands_of_the_new_tools(tmp_path, monkeypatch):
    """The live-link commands the new tools send to a Hertzon window (handled directly, no socket)."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.ai_link import AiLink
    from hertzon.gui.main_window import MainWindow
    from hertzon.model.antennas import PatchSpec, patch_design
    from hertzon.model.circuit import TYPES
    from hertzon.model.circuit import Component as C
    from hertzon.model.design import Design, circuit_setup
    w = MainWindow()
    link = AiLink(w)
    net = Design(name="Net", kind="circuit")
    net.setups.append(circuit_setup())
    net.components = [C("P1", "PORT", 0, 40, 0, dict(TYPES["PORT"].props)),
                      C("R1", "R", 30, 0, 0, {"R": "50ohm"}), C("P2", "PORT", 60, 40, 0, dict(TYPES["PORT"].props))]
    patch, _ = patch_design(PatchSpec(f0=5.8))
    w.doc.project.designs += [net, patch]
    path = str(tmp_path / "w.hzn")
    w.doc.project.save(path)
    w.doc.project.path = path
    r = link.handle("analyze_circuit", {"design": "Net", "setups": ["Setup1"]})
    assert r["Setup1"]["state"] == "done"
    from hertzon.solver.results import ResultStore, results_dir
    data = ResultStore(results_dir(path, "Net", "Setup1")).sparams("Sweep")
    assert abs(data["S"][0, 1, 0]) == pytest.approx(2 / 3, rel=1e-3)        # 50 ohm in series between 50 ohm
    with pytest.raises(RuntimeError, match="analyze Setup1 first"):
        link.handle("tuning", {"design": patch.name, "setup": "Setup1",
                               "tuning": json.dumps({"sweep": "LastAdaptive", "variables": ["Lp"], "points": 3})})
    link.handle("apply_evaluation", {"design": patch.name, "optimization": "PatchOpt",
                                     "row": {"eval": 3, "variables": {"Lp": "12.1mm"}, "cost": 1.0}})
    assert w.doc.project.design(patch.name).variables["Lp"] == "12.1mm"


def test_step_export_is_in_millimetres(tmp_path):
    """The model is built in metres; the STEP file states millimetres, so its values must be millimetres
    (a 147 mm model came out with coordinates up to 0.147)."""
    import gmsh
    from hertzon.kernel import occ as K
    K.ensure_gmsh("hertzon_test_step")
    gmsh.model.remove()
    gmsh.model.add("hertzon_test_step")
    gmsh.model.occ.addBox(0, 0, 0, 0.147, 0.01, 0.002)
    gmsh.model.occ.synchronize()
    path = str(tmp_path / "box.step")
    K.write_step(path)
    gmsh.model.remove()
    text = Path(path).read_text()
    assert "SI_UNIT(.MILLI.,.METRE.)" in text and "147." in text
    gmsh.model.add("hertzon_test_step_in")
    try:
        old = gmsh.option.getString("Geometry.OCCTargetUnit")
        gmsh.option.setString("Geometry.OCCTargetUnit", "M")
        gmsh.model.occ.importShapes(path)
        gmsh.option.setString("Geometry.OCCTargetUnit", old)
        gmsh.model.occ.synchronize()
        bb = gmsh.model.getBoundingBox(-1, -1)
        assert bb[3] - bb[0] == pytest.approx(0.147, rel=1e-3)
    finally:
        gmsh.model.remove()


def test_switching_on_the_patch_sweep_keeps_the_model(server, tmp_path):
    """The patch assistant gives the open region a fixed padding (lambda/3 at f0, the automatic padding of the
    setup alone): switching the sweep on keeps the model key, so run_simulation(sweep=...) reuses the adaptive
    mesh. A design whose automatic air box grows gets a note from set_sweep and run_simulation(sweep=...)."""
    import numpy as np
    from hertzon.model.design import Project
    from hertzon.solver.keys import model_key, open_region_frequency
    from hertzon.solver.results import results_dir
    path = str(tmp_path / "s.hzn")
    call(server, "create_project", path=path)
    call(server, "create_structure", key="patch", spec={"f0": 2.45})
    p = Project.load(path)
    d = p.design("Patch_2.45GHz")
    st = d.setup("Setup1")
    assert float(d.settings["AutoOpenPadding"].removesuffix("mm")) == pytest.approx(299792458 / 2.45e9 / 3 * 1e3,
                                                                                    rel=1e-5)
    k0 = model_key(p, d, st)
    st.sweeps[0].props["Enabled"] = "True"
    assert model_key(p, d, st) == k0 and open_region_frequency(p, d, st) is None
    r = call(server, "set_sweep", name="Sweep", props={"Enabled": "True"})
    assert "note" not in r
    # a stored adaptive mesh of this model is reused without a note
    out = results_dir(path, d.name, "Setup1")
    out.mkdir(parents=True)
    np.savez(out / "amr_state.npz", key=np.array(k0))
    assert tools._stale_mesh_reason(tools.load({}), "Setup1", out) == ""
    # without the fixed padding the switched-on sweep enlarges the air box: the tools say so
    call(server, "set_sweep", name="Sweep", props={"Enabled": "False"})
    call(server, "set_design", settings={"AutoOpenPadding": ""})
    r = call(server, "set_sweep", name="Sweep", props={"Enabled": "True"})
    assert "air box" in r["note"] and "AutoOpenPadding" in r["note"]
    assert "air box" in tools._stale_mesh_reason(tools.load({}), "Setup1", out)


def test_wideband_sweep_and_short_padding_are_flagged(server, tmp_path):
    """A sweep is solved on the mesh adapted at the setup's frequencies (also when run alone on the stored mesh):
    a sweep far above them (UWB) and a fixed padding below lambda/4 at the lowest frequency are warned about by
    validate, set_sweep and run_simulation; the patch assistant's +-15 % sweep and its padding are not, and a
    broadband adaptation over the sweep clears the mesh warning."""
    from hertzon.model.design import Project
    from hertzon.model.validate import sweep_coverage
    path = str(tmp_path / "w.hzn")
    call(server, "create_project", path=path)
    call(server, "create_structure", key="patch", spec={"f0": 2.45})
    r = call(server, "set_sweep", name="Sweep", props={"Enabled": "True"})
    assert "warnings" not in r
    r = call(server, "set_sweep", name="UWB", props={"SweepType": "Interpolating", "Distribution": "Linear Count",
                                                     "Start": "1GHz", "Stop": "6GHz", "Count": "101"})
    w = r["warnings"]
    assert any("UWB reaches 6 GHz" in x and "Broadband" in x for x in w), w
    assert any("below lambda/4" in x and "1 GHz" in x for x in w), w
    p = Project.load(path)
    d = p.design("Patch_2.45GHz")
    st = d.setup("Setup1")
    st.props.update(SolutionFrequencyMode="Broadband", LowFrequency="1GHz", HighFrequency="6GHz")
    assert not any("reaches" in x for x in sweep_coverage(p, d, st))
    d.settings["AutoOpenPadding"] = ""                 # automatic: lambda/3 at the lowest sweep frequency
    assert sweep_coverage(p, d, st) == []


def test_sweep_choices_are_checked_and_points_take_semicolons(server, tmp_path):
    """An unknown Distribution (a typo) is refused instead of falling back to Linear Step 1-10 GHz; the case of a
    choice does not matter; Single Points accept ';' (as the schema says) and ','; the schema help of the sweep's
    Points is about frequencies, not polyline points."""
    call(server, "create_project", path=str(tmp_path / "c.hzn"))
    call(server, "create_structure", key="patch", spec={"f0": 2.45})
    msg = error(server, "set_sweep", name="P", props={"Distribution": "SinglePoints", "Points": "2.4GHz;2.5GHz"})
    assert "Distribution 'SinglePoints' is not valid" in msg and "Single Points" in msg
    r = call(server, "set_sweep", name="P", props={"SweepType": "discrete", "Distribution": "single points",
                                                   "Points": "2.4GHz;2.45GHz;2.5GHz"})
    assert r["props"]["Distribution"] == "Single Points" and r["props"]["SweepType"] == "Discrete"
    from hertzon.model.design import Project
    import numpy as np
    from hertzon.solver.sweeps import sweep_frequencies
    p = Project.load(str(tmp_path / "c.hzn"))
    d = p.design("Patch_2.45GHz")
    sw = next(w for w in d.setup("Setup1").sweeps if w.name == "P")
    assert np.allclose(sweep_frequencies(sw.props, d.evaluator(p)), [2.4e9, 2.45e9, 2.5e9])
    pts = next(x for x in call(server, "get_schema", section="sweep")["Sweep"] if x["name"] == "Points")
    assert "';'" in pts["help"] and "x, y, z" not in pts["help"]
    assert "not valid" in error(server, "set_setup", props={"BasisOrder": "Third Order"})


def test_report_issue_prefilled_link(server):
    from urllib.parse import parse_qs, urlparse
    r = call(server, "report_issue", title="Multi-section Wilkinson divider",
             problem="A 3-6 GHz divider needs two or more sections; the Design Wizard has only one.",
             proposal="A Wilkinson structure with a number of sections.")
    assert r["title"] == "[Missing tool] Multi-section Wilkinson divider"
    assert "## Proposal" in r["body"] and "## Environment" in r["body"] and "Hertzon " in r["body"]
    assert "## Example" not in r["body"]                    # empty parts are left out
    u = urlparse(r["url"])
    assert f"{u.scheme}://{u.netloc}{u.path}" == "https://github.com/c8501024/Hertzon/issues/new"
    q = parse_qs(u.query)
    assert q["title"] == [r["title"]] and q["body"] == [r["body"]] and not r["truncated"]


def test_report_issue_long_text_and_bad_input(server):
    from urllib.parse import parse_qs, urlparse
    r = call(server, "report_issue", title="Long", kind="bug", problem="x" * 20000)
    assert r["truncated"] and r["title"].startswith("[Bug]") and len(r["body"]) > 20000
    link_body = parse_qs(urlparse(r["url"]).query)["body"][0]
    assert len(link_body) <= 6000 and "full text is in the tool result" in link_body
    assert "title is required" in error(server, "report_issue", title=" ")
    assert "Unknown kind" in error(server, "report_issue", title="t", kind="wish")


def test_tuning_state_of_a_window_job(server, tmp_path, monkeypatch):
    """compute_tuning in a Hertzon window: get_tuning must not answer "not computed" for a model that was asked
    for. A job that ended without a model is "failed" with the error the solver wrote; a window that does not
    answer at once (busy) leaves a requested model "running" (Meta run O2: "not computed" right after
    compute_tuning, the agent gave up on the tuning)."""
    from hertzon.mcp import live, tools_more
    from hertzon.solver import tuning as T
    path = str(tmp_path / "t.hzn")
    call(server, "create_project", path=path)
    call(server, "create_structure", key="patch", spec={"f0": 5.8})

    class FakeWindow:
        def __init__(self):
            self.queue = {"running": None, "queued": []}
            self.down = False
            self.calls = []

        def call(self, cmd, timeout=None, **a):
            self.calls.append(cmd)
            if cmd == "queue":
                if self.down:
                    raise live.LinkError("timeout")
                return self.queue
            if cmd == "tuning":
                key = f"t - {a['design']} - {a['setup']} : tuning {json.loads(a['tuning'])['sweep']}"
                self.queue = {"running": key, "queued": []}
                return {"key": key}
            raise AssertionError(cmd)

    win = FakeWindow()
    real_load = tools_more.load
    monkeypatch.setattr(tools_more, "load", lambda args, **kw: tools_more.Ctx(real_load(args, **kw).proj,
                                                                             real_load(args, **kw).des, win))
    import hertzon.solver.results as R
    monkeypatch.setattr(R, "run_status", lambda out: {"state": "done"})
    out = R.results_dir(path, "Patch_5.8GHz", "Setup1")
    model = T.tuning_path(out, "LastAdaptive")
    out.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"old model")
    assert "could not be read" in error(server, "get_tuning")     # state done: it reads the (fake) model

    r = call(server, "compute_tuning", variables=["Lp"])
    assert r["in_window"] and "tuning" in win.calls
    assert not model.exists()           # the older model does not read as the new one
    assert call(server, "get_tuning")["state"] == "running"
    win.down = True                     # the window is busy and does not answer the queue question
    assert call(server, "get_tuning")["state"] == "running"
    win.down = False
    # the solver failed: its error reaches the assistant
    win.queue = {"running": None, "queued": []}
    T.write_tuning_status(out, "LastAdaptive", "failed", error="MorphError: 'xr' moves a port", step="Morphing")
    g = call(server, "get_tuning")
    assert g["state"] == "failed" and "MorphError" in g["error"] and g["failed_in"] == "Morphing"
    # the job ended without a word (aborted, killed): failed, not "not computed"
    T.write_tuning_status(out, "LastAdaptive", "running", pid=0)
    g = call(server, "get_tuning")
    assert g["state"] == "failed" and "without a model" in g["error"]
    # never asked for: not computed
    T.tuning_status_path(out, "LastAdaptive").unlink()
    assert call(server, "get_tuning")["state"] == "not computed"


def test_failed_tuning_run_writes_its_state(tmp_path, monkeypatch):
    """A tuning run that fails leaves status.json of the setup alone and writes the error to the state of the
    tuning model, where get_tuning reads it."""
    from hertzon.model.design import Project
    from hertzon.solver import bridge
    from hertzon.solver import tuning as T
    path = str(tmp_path / "f.hzn")
    Project().save(path)
    out = tmp_path / "out"
    out.mkdir()
    (out / "status.json").write_text('{"state": "done"}')
    monkeypatch.setenv("HERTZON_TUNING", json.dumps({"sweep": "Sweep", "variables": ["a"], "points": 3}))
    assert bridge.run(path, "NoSuchDesign", "Setup1", str(out)) == 1
    assert json.loads((out / "status.json").read_text())["state"] == "done"
    st = T.read_tuning_status(out, "Sweep")
    assert st["state"] == "failed" and st["error"] and "Traceback" in st["traceback"]


def test_structure_solver_choice(server, tmp_path):
    """create_structure(solver=...): MoM makes the patch a Planar MoM design, MoM then FEM adds its planar copy as
    the first stage of the optimization; structures the planar solver cannot read refuse it."""
    call(server, "create_project", path=str(tmp_path / "s.hzn"))
    m = call(server, "create_structure", key="patch", spec={"f0": 2.45}, solver="MoM")
    assert m["solver"] == "MoM" and m["optimization"] == "PatchOpt" and "'As drawn'" in m["planar_limits"]
    s = call(server, "get_project", design=m["design_3d"])
    assert s["settings"]["SolutionType"] == "Planar MoM"
    f = call(server, "create_structure", key="patch", spec={"f0": 2.45}, solver="mom then fem", name="P2")
    assert f["solver"] == "MoM then FEM" and f["planar_design"] == "P2_MoM" and f["optimization"] == "PatchOpt"
    s = call(server, "get_project", design="P2")
    assert s["settings"].get("SolutionType", "Modal") != "Planar MoM"
    assert s["optimizations"][0]["props"]["PlanarStage"] == "P2_MoM"
    s = call(server, "get_project", design="P2_MoM")
    assert s["settings"]["SolutionType"] == "Planar MoM" and s["optimizations"][0]["name"] == "PatchOpt"
    f = call(server, "create_structure", key="ifa", solver="MoM then FEM", name="I")
    assert f["design_3d"] == "I" and f["planar_design"] == "I_MoM" and "planar copy I_MoM" in f["next"]
    s = call(server, "get_project", design="I")
    assert s["optimizations"][0]["props"]["PlanarStage"] == "I_MoM"
    assert call(server, "get_project", design="I_MoM")["settings"]["SolutionType"] == "Planar MoM"
    f = call(server, "create_structure", key="ifa", solver="MoM", name="I2")
    assert f["solver"] == "MoM" and call(server, "get_project", design="I2")["settings"]["SolutionType"] == "Planar MoM"
    e = error(server, "create_structure", key="dipole", solver="MoM")
    assert "does not compute this structure" in e and "Planar MoM'" not in e
    assert "set_design(solution_type='Planar MoM')" in error(server, "create_structure", key="branchline", solver="MoM")
    assert "choose one of" in error(server, "create_structure", key="patch", spec={"f0": 2.45}, solver="SPICE")
    rows = {r["key"]: r for r in call(server, "list_structures")["structures"]}
    assert rows["patch"]["solvers"] == ["FEM", "MoM", "MoM then FEM"] and "solvers" not in rows["dipole"]
    assert rows["ifa"]["solvers"] == ["FEM", "MoM", "MoM then FEM"]
    assert [r["key"] for r in call(server, "list_structures", key="hairpin")["structures"]] == ["hairpin"]
    assert "No structure" in error(server, "list_structures", key="nothing")


def test_board_of_planar_setups(server, tmp_path):
    """A new planar setup gets the board as drawn where the design has one layer, else the infinite one, and the answer
    says why; a design that becomes planar gets the option too."""
    call(server, "create_project", path=str(tmp_path / "b.hzn"))
    d = call(server, "create_structure", key="patch", spec={"f0": 2.45}, solver="MoM")["design_3d"]
    p = json.loads((tmp_path / "b.hzn").read_text())
    assert [x["setups"][0]["props"]["Board"] for x in p["designs"] if x["name"] == d] == ["As drawn"]
    r = call(server, "set_setup", design=d, name="S2", props={"Frequency": "2.45GHz"})
    assert r["props"]["Board"] == "As drawn" and r["board"].startswith("As drawn")
    r = call(server, "set_setup", design=d, name="S2", props={"Frequency": "2.5GHz", "Board": "Infinite"})
    assert r["props"]["Board"] == "Infinite" and "board" not in r
    r = call(server, "set_setup", design=d, name="S3", props={"Frequency": "30GHz"})
    assert r["props"]["Board"] == "Infinite" and "unknowns" in r["board"]
    f = call(server, "create_structure", key="patch", spec={"f0": 2.45}, name="F")["design_3d"]
    r = call(server, "set_design", design=f, settings={"SolutionType": "Planar MoM"})
    assert all(t.startswith("As drawn") for t in r["board"].values()) and r["board"]
    assert "board" not in call(server, "set_design", design=f, settings={"AutoOpen": "Off"})
