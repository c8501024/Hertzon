"""Edit Sources from a feed network: the waves a circuit sends into the ports of an EM block (the antenna array as
an N-port, coupling included) become the powers and phases of Edit Sources of its 3D design."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hertzon.model import circuit as CK  # noqa: E402
from hertzon.model import schema  # noqa: E402
from hertzon.model.circuit import Component as C, Wire as W  # noqa: E402
from hertzon.model.design import Assignment, Design, Project, Setup, circuit_setup  # noqa: E402
from hertzon.solver import feed_sources as FS  # noqa: E402
from hertzon.solver.results import ResultStore, results_dir  # noqa: E402

S11, S21, S22 = 0.2 + 0.1j, 0.15 - 0.3j, -0.1 + 0.25j     # two coupled elements, not matched


def _array_project(tmp_path) -> Project:
    """3D design 'Array' with two lumped ports solved at 1..3 GHz (adaptive 2 GHz), saved."""
    p = Project()
    p.path = str(tmp_path / "p.hzn")
    em = p.designs[0]
    em.name = "Array"
    for i in (1, 2):
        props = schema.defaults(schema.EXCITATIONS["Lumped Port"])
        props.update(PortNumber=str(i))
        em.excitations.append(Assignment(f"E{i}", "Lumped Port", props, objects=[]))
    st = Setup("Setup1")
    st.props.update(Frequency="2GHz")
    em.setups.append(st)
    fr = np.linspace(1e9, 3e9, 5)
    S = np.zeros((5, 2, 2), complex)
    S[:, 0, 0], S[:, 1, 0], S[:, 0, 1], S[:, 1, 1] = S11, S21, S21, S22
    results_dir(p.path, "Array", "Setup1").mkdir(parents=True)
    rs = ResultStore(results_dir(p.path, "Array", "Setup1"))
    ports = [{"name": "E1", "number": 1, "kind": "Lumped Port", "modes": 1},
             {"name": "E2", "number": 2, "kind": "Lumped Port", "modes": 1}]
    rs.save_sparams("Sweep", fr, S, 50.0, ports)
    rs.write_json("ports.json", ports)
    return p


def _circuit(p, comps, wires=()):
    d = Design(name="Feed", kind="circuit")
    d.setups.append(circuit_setup())
    d.components, d.wires = list(comps), list(wires)
    p.designs.append(d)
    p.save(p.path)
    return d


def _block():
    return C("EM1", "EM", 0, 0, 0, {"Design": "Array", "Solution": "Setup1 : Sweep", "Ports": "2"})


def _port(x, y):
    return C("Port1", "PORT", x, y + 40, 0, {"Z0": "50ohm"})


def test_one_element_driven_the_other_on_a_mismatched_load(tmp_path):
    p = _array_project(tmp_path)
    blk = _block()
    (x1, y1), (x2, y2) = CK.pins(blk)
    d = _circuit(p, [blk, _port(x1, y1), C("R1", "R", x2, y2 + 30, 90, {"R": "100ohm"}),
                     C("G1", "GND", x2, y2 + 70)])
    res = FS.feed_waves(p, d)
    assert res.design == "Array" and res.names == ["E1", "E2"] and res.frequency == pytest.approx(2e9)
    gl = 1 / 3                                     # 100 ohm on 50 ohm
    a2 = gl * S21 / (1 - gl * S22)
    assert np.allclose(res.a, [1.0, a2], atol=1e-9)
    assert np.allclose(res.b, np.array([[S11, S21], [S21, S22]]) @ res.a, atol=1e-9)
    src = res.sources()
    assert src["E1"]["mag"] == pytest.approx(1.0) and abs(src["E1"]["phase"]) < 1e-6
    assert src["E2"]["mag"] == pytest.approx(abs(a2) ** 2)
    assert src["E2"]["phase"] == pytest.approx(np.degrees(np.angle(a2)))


def test_split_with_a_line_keeps_the_power_and_writes_edit_sources(tmp_path):
    """Port1 feeds E1 directly and E2 through a 90 degree line: lossless, so the power that the drive does not
    get back is what the array accepts; the waves agree with the block's S."""
    p = _array_project(tmp_path)
    blk = _block()
    (x1, y1), (x2, y2) = CK.pins(blk)
    px = x1 - 140
    comps = [blk, _port(px, y1), C("TL1", "TLIN", px + 40, y1 + 100, 0, {"Z0": "50ohm", "E": "90deg", "F": "2GHz"})]
    wires = [W([[px, y1], [x1, y1]]), W([[px, y1], [px, y1 + 100]]), W([[px + 80, y1 + 100], [x2, y1 + 100], [x2, y2]])]
    d = _circuit(p, comps, wires)
    res = FS.apply(p, d, frequency=2e9, drive={"Port1": (2.0, 30.0)})
    rep = res.report()
    assert rep["P_drive_W"] == pytest.approx(2.0)
    assert rep["P_lost_in_network_W"] == pytest.approx(0.0, abs=1e-6)     # GMIN only
    assert np.allclose(res.b, np.array([[S11, S21], [S21, S22]]) @ res.a, atol=1e-9)
    assert all(np.isfinite(r["active_reflection_dB"]) for r in rep["elements"])
    saved = json.loads(p.design("Array").settings["Sources"])
    assert saved["E1"]["mag"] == pytest.approx(abs(res.a[0]) ** 2)
    assert saved["E2"]["phase"] == pytest.approx(np.degrees(np.angle(res.a[1])))


def test_errors_are_explained(tmp_path):
    p = _array_project(tmp_path)
    blk = _block()
    (x1, y1), _ = CK.pins(blk)
    d = _circuit(p, [blk, _port(x1, y1)])
    with pytest.raises(FS.FeedError, match="cover 1 to 3 GHz"):
        FS.feed_waves(p, d, frequency=5e9)
    with pytest.raises(FS.FeedError, match="No circuit port"):
        FS.feed_waves(p, d, drive={"Port9": (1, 0)})
    with pytest.raises(FS.FeedError, match="no EM block 'X'"):
        FS.feed_waves(p, d, block="X")
    assert FS.circuits_with(p, "Array") == ["Feed"]


def test_mcp_set_sources_from_circuit(tmp_path, monkeypatch):
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HERTZON_MCP_MODE", "file")
    from hertzon.mcp import tools
    from hertzon.mcp.protocol import Server
    tools.S.default_path = None
    tools.S.designs.clear()
    srv = Server("hertzon", "test", tools.INSTRUCTIONS, tools.TOOLS)
    p = _array_project(tmp_path)
    blk = _block()
    (x1, y1), (x2, y2) = CK.pins(blk)
    _circuit(p, [blk, _port(x1, y1), C("R1", "R", x2, y2 + 30, 90, {"R": "100ohm"}), C("G1", "GND", x2, y2 + 70)])

    def call(error=False, **args):
        res = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                          "params": {"name": "set_sources", "arguments": args}})["result"]
        text = "\n".join(c["text"] for c in res["content"] if c["type"] == "text")
        assert res["isError"] == error, text
        return text if error else json.loads(text)

    out = call(project=p.path, design="Feed",
               from_circuit={"circuit": "Feed", "frequency": "2GHz", "drive": {"Port1": {"power_W": 4}}})
    a2 = 2 * (1 / 3) * S21 / (1 - S22 / 3)
    rows = {r["name"]: r for r in out["sources"]}
    assert out["design"] == "Array" and out["edited"]
    assert rows["E1"]["power_W"] == pytest.approx(4) and rows["E2"]["power_W"] == pytest.approx(abs(a2) ** 2, rel=1e-5)
    assert out["feed"]["P_drive_W"] == pytest.approx(4) and len(out["feed"]["elements"]) == 2
    saved = json.loads(Project.load(p.path).design("Array").settings["Sources"])
    assert saved["E2"]["phase"] == pytest.approx(np.degrees(np.angle(a2)), abs=1e-4)
    assert "cover 1 to 3 GHz" in call(True, project=p.path, design="Array",
                                      from_circuit={"circuit": "Feed", "frequency": 9e9})
    assert "without" in call(True, project=p.path, design="Array", reset=True, from_circuit={"circuit": "Feed"})


def test_edit_sources_dialog_fills_from_the_circuit(tmp_path, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QDialog
    QApplication.instance() or QApplication([])
    from hertzon.gui.dialogs import EditSourcesDialog
    p = _array_project(tmp_path)
    blk = _block()
    (x1, y1), (x2, y2) = CK.pins(blk)
    _circuit(p, [blk, _port(x1, y1), C("R1", "R", x2, y2 + 30, 90, {"R": "100ohm"}), C("G1", "GND", x2, y2 + 70)])
    monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.Accepted)    # the From Circuit dialog: OK
    dlg = EditSourcesDialog(None, p.design("Array"), project=p)
    dlg._from_circuit()
    src, _ = dlg.values()
    a2 = (1 / 3) * S21 / (1 - S22 / 3)
    assert src["E1"]["mag"] == pytest.approx(1.0)
    assert src["E2"]["mag"] == pytest.approx(abs(a2) ** 2, rel=1e-5)
    assert src["E2"]["phase"] == pytest.approx(np.degrees(np.angle(a2)), abs=1e-3)
    assert "From Feed (EM1) at 2 GHz" in dlg.feed_info.text()


def test_blocks_on_their_circuit_model_are_part_of_the_network(tmp_path):
    """The feed itself is an EM block on its circuit model: without a block name the one with full-wave data of the
    3D design is meant."""
    p = _array_project(tmp_path)
    net = Design(name="Thru", kind="circuit")
    net.setups.append(circuit_setup())
    line = C("TL1", "TLIN", 0, 0, 0, {"Z0": "50ohm", "E": "360deg", "F": "2GHz"})      # a through at 2 GHz
    (ax, ay), (bx, by) = CK.pins(line)
    net.components = [line, C("Port1", "PORT", ax, ay + 40, 0, {"Z0": "50ohm", "Num": "1"}),
                      C("Port2", "PORT", bx, by + 40, 0, {"Z0": "50ohm", "Num": "2"})]
    p.designs.append(net)
    thru = C("TH", "EM", -300, 0, 0, {"Design": "Array", "Ports": "2", "Model": CK.MODEL_CIRCUIT,
                                      "CircuitModel": "Thru"})
    blk = _block()
    (x1, y1), (x2, y2) = CK.pins(blk)
    (t1x, t1y), (t2x, t2y) = CK.pins(thru)
    d = _circuit(p, [thru, blk, _port(t1x, t1y), C("R1", "R", x2, y2 + 30, 90, {"R": "100ohm"}),
                     C("G1", "GND", x2, y2 + 70)], wires=[W([[t2x, t2y], [x1, y1]])])
    res = FS.feed_waves(p, d)
    assert res.block == "EM1" and FS.circuits_with(p, "Array") == ["Feed"]
    assert np.allclose(res.a, [1.0, (1 / 3) * S21 / (1 - S22 / 3)], atol=1e-6)
