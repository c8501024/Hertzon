"""MCP: many edits in one call (apply_history), copies (duplicate) and run_python off by default."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hertzon.mcp import settings, tools  # noqa: E402
from hertzon.mcp.protocol import Server  # noqa: E402
from hertzon.model.design import Project  # noqa: E402


@pytest.fixture()
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))      # no live Hertzon window
    monkeypatch.setenv("HERTZON_MCP_MODE", "file")
    monkeypatch.delenv("HERTZON_MCP_PYTHON", raising=False)
    tools.S.default_path = None
    tools.S.designs.clear()
    return Server("hertzon", "test", tools.INSTRUCTIONS, tools.TOOLS)


def _call(srv, tool, **args):
    r = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}})
    res = r["result"]
    text = "\n".join(c["text"] for c in res["content"] if c["type"] == "text")
    return res["isError"], text


def call(srv, tool, **args):
    err, text = _call(srv, tool, **args)
    assert not err, text
    return json.loads(text)


def _listed(srv):
    return {t["name"]: t for t in srv.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]}


def test_apply_history_builds_a_layout_in_one_write(server, tmp_path, monkeypatch):
    p = tmp_path / "h.hzn"
    call(server, "create_project", path=str(p), units="mm")
    writes = []
    save = Project.save
    monkeypatch.setattr(Project, "save", lambda self, path: (writes.append(path), save(self, path))[1])
    r = call(server, "apply_history", steps=[
        {"tool": "set_design", "args": {"variables": {"w": "10mm"}}},
        {"tool": "add_object", "args": {"kind": "CreateBox", "name": "Sub", "material": "FR4_epoxy",
                                        "props": {"Position": "-w,-w,0", "XSize": "2*w", "YSize": "2*w",
                                                  "ZSize": "1.6mm"}}},
        {"tool": "add_object", "args": {"kind": "CreateCylinder", "name": "Via",
                                        "props": {"CenterPosition": "-5mm,0,0", "Radius": "0.3mm",
                                                  "Height": "1.6mm"}}},
        {"tool": "duplicate", "args": {"object": "Via", "mode": "line", "vector": "2.5mm,0,0", "total": 5}},
        {"tool": "add_object", "args": {"kind": "CreateBox", "name": "Hole",
                                        "props": {"Position": "-1mm,-1mm,0", "XSize": "2mm", "YSize": "2mm",
                                                  "ZSize": "1.6mm"}}},
        {"tool": "add_operation", "args": {"object": "Sub", "kind": "Subtract", "props": {"Tools": "Hole"}}},
        {"tool": "assign", "args": {"category": "boundary", "kind": "Perfect E", "objects": ["Via"]}},
    ])
    assert len(writes) == 1                                  # one write after the last step
    assert r["steps"] == 7
    assert set(r["objects_added"]) == {"Sub", "Via", "Via_1", "Via_2", "Via_3", "Via_4", "Hole"}
    assert "Hole" not in r["geometry"] and r["geometry"]["Sub"]["dim"] == 3
    xs = sorted((g["bbox_min"][0] + g["bbox_max"][0]) / 2 for n, g in r["geometry"].items() if n.startswith("Via"))
    assert xs == pytest.approx([-5, -2.5, 0, 2.5, 5], abs=1e-6)
    s = call(server, "get_project")
    assert {"Sub", "Via_4"} <= {o["name"] for o in s["objects"]}


def test_apply_history_changes_nothing_when_a_step_fails(server, tmp_path):
    p = tmp_path / "h.hzn"
    call(server, "create_project", path=str(p), units="mm")
    call(server, "add_object", kind="CreateBox", name="A", props={"XSize": "1", "YSize": "1", "ZSize": "1"})
    before = p.read_bytes()
    err, text = _call(server, "apply_history", steps=[
        {"tool": "add_object", "args": {"kind": "CreateBox", "name": "B"}},
        {"tool": "add_object", "args": {"kind": "CreateCylinder", "name": "C", "props": {"Center": "1,2,3"}}},
    ])
    assert err and "Step 2 (add_object)" in text and "Center" in text and "nothing was changed" in text
    assert p.read_bytes() == before
    err, text = _call(server, "apply_history", steps=[{"tool": "run_simulation", "args": {}}])
    assert err and "cannot be a step" in text
    err, text = _call(server, "apply_history", steps=[
        {"tool": "add_object", "args": {"kind": "CreateBox", "name": "B"}},
        {"tool": "add_operation", "args": {"object": "B", "kind": "Unite", "props": {"Tools": "Nope"}}}])
    assert err and "Step 2" in text and "Nope" in text
    assert p.read_bytes() == before
    assert [o["name"] for o in call(server, "get_project")["objects"]] == ["A"]


def test_duplicate_around_axis_and_mirror_keep_the_history(server, tmp_path):
    call(server, "create_project", path=str(tmp_path / "d.hzn"), units="mm")
    call(server, "add_object", kind="CreateBox", name="Arm", props={"Position": "5,-0.5,0", "XSize": "4",
                                                                   "YSize": "1", "ZSize": "1"})
    call(server, "add_object", kind="CreateBox", name="Cut", props={"Position": "6,-0.5,0", "XSize": "1",
                                                                   "YSize": "1", "ZSize": "1"})
    call(server, "add_operation", object="Arm", kind="Subtract", props={"Tools": "Cut"})
    r = call(server, "duplicate", object="Arm", mode="axis", axis="Z", angle="90deg", total=4)
    assert r["objects_added"] == ["Arm_1", "Arm_2", "Arm_3"]
    assert r["geometry"]["Arm_2"]["bbox_max"][0] == pytest.approx(-5, abs=1e-6)     # 180 deg
    assert r["geometry"]["Arm_1"]["faces_total"] == r["geometry"]["Arm_3"]["faces_total"] > 6   # the cut is kept
    objs = {o["name"]: o for o in call(server, "get_project")["objects"]}
    assert "Cut_1" not in objs or objs.get("Cut_1", {}).get("consumed_by") == "Arm_1"
    r = call(server, "duplicate", objects=["Arm"], mode="mirror", base="0,0,0", normal="1,0,0")
    assert r["geometry"][r["objects_added"][0]]["bbox_max"][0] == pytest.approx(-5, abs=1e-6)
    err, text = _call(server, "duplicate", object="Arm", mode="line", vector="1,0", total=3)
    assert err and "vector" in text


def test_run_python_is_off_until_the_user_allows_it(server, tmp_path, monkeypatch):
    call(server, "create_project", path=str(tmp_path / "p.hzn"), units="mm")
    assert "run_python" not in _listed(server) and "apply_history" in _listed(server)
    err, text = _call(server, "run_python", code="print(1)")
    assert err and "turned off" in text and "apply_history" in text
    settings.set_python_allowed(True)                       # Tools > AI Assistants
    t = _listed(server)["run_python"]
    assert t["annotations"] == {"destructiveHint": True}
    assert call(server, "run_python", code="print(6*7)")["output"].strip() == "42"
    monkeypatch.setenv("HERTZON_MCP_PYTHON", "0")           # the environment wins
    assert "run_python" not in _listed(server)
    settings.set_python_allowed(False)
    monkeypatch.setenv("HERTZON_MCP_PYTHON", "1")
    assert "run_python" in _listed(server)


def test_modeler_duplicate_uses_the_same_copies(monkeypatch):
    """Duplicate in the modeler goes through hertzon.model.duplicate too: copies with their tool objects."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from hertzon.gui.main_window import MainWindow
    from hertzon.model import duplicate as DUP
    w = MainWindow()
    monkeypatch.setattr(w, "maybe_save", lambda *a, **k: True)
    try:
        d = w.doc.design
        d.add_object("CreateBox", "A", Position="0,0,0", XSize="2", YSize="2", ZSize="1")
        d.add_object("CreateBox", "T", Position="0.5,0.5,0", XSize="1", YSize="1", ZSize="1")
        tools._append_operation(d, "A", "Subtract", {"Tools": "T"})
        w.doc.commit("model")
        w._duplicate(["A"], DUP.along_line("3,0,0", 3))
        app.processEvents()
        names = [o.name for o in w.doc.design.objects]
        assert {"A_1", "A_2", "T_1", "T_2"} <= set(names)
        a2 = w.doc.design.obj("A_2")
        assert a2.history[-1].kind == "Move" and a2.history[-1].props["Vector"] == "(3)*2,(0)*2,(0)*2"
        assert a2.history[1].props["Tools"] == "T_2" and w.doc.design.obj("T_2").consumed_by == "A_2"
    finally:
        w.close()
