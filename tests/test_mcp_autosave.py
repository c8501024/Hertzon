"""run_simulation saves the project by itself, also a new one that has no file yet (window with the live link)."""
import json
import os
from pathlib import Path

import pytest


@pytest.fixture
def window(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui import file_folders
    from hertzon.gui.ai_link import AiLink
    from hertzon.gui.main_window import MainWindow
    folder = tmp_path / "projects"
    folder.mkdir()
    monkeypatch.setattr(file_folders, "save_dir", lambda *a, **k: str(folder))
    monkeypatch.setattr(file_folders, "remember_project", lambda *a, **k: None)
    w = MainWindow()
    monkeypatch.setattr(w, "_add_recent", lambda path: None)
    w.submitted = []
    monkeypatch.setattr(w.solver, "submit", w.submitted.append)
    return w, AiLink(w), folder


def _circuit(w):
    from hertzon.model.circuit import TYPES
    from hertzon.model.circuit import Component as C
    from hertzon.model.design import Design, circuit_setup
    net = Design(name="Net", kind="circuit")
    net.setups.append(circuit_setup())
    net.components = [C("P1", "PORT", 0, 40, 0, dict(TYPES["PORT"].props)),
                      C("R1", "R", 30, 0, 0, {"R": "50ohm"}), C("P2", "PORT", 60, 40, 0, dict(TYPES["PORT"].props))]
    w.doc.project.designs.append(net)


def test_a_new_project_is_saved_before_the_run(window):
    from hertzon.model.antennas import PatchSpec, patch_design
    w, link, folder = window
    patch, _ = patch_design(PatchSpec(f0=5.8))
    w.doc.project.designs.append(patch)
    w.doc.project.name = "Mine"
    (folder / "Mine.hzn").write_text("another project")
    (folder / "Mine_2.hznresults").mkdir()               # results left over: they would read as this project's
    r = link.handle("solve", {"design": patch.name, "setup": "Setup1"})
    assert Path(r["saved_as"]) == folder / "Mine_3.hzn"
    assert (folder / "Mine.hzn").read_text() == "another project"
    assert w.submitted[0].project_path == r["saved_as"] and not w.doc.dirty and w.doc.project.name == "Mine_3"
    # the next run saves the changes in the same file
    w.doc.project.design(patch.name).variables["Lp"] = "12.1mm"
    w.doc.dirty = True
    assert "saved_as" not in link.handle("solve", {"design": patch.name, "setup": "Setup1"})
    saved = json.loads((folder / "Mine_3.hzn").read_text(encoding="utf-8"))
    assert next(d for d in saved["designs"] if d["name"] == patch.name)["variables"]["Lp"] == "12.1mm"
    assert saved["name"] == "Mine_3"


def test_a_design_with_errors_leaves_no_file(window):
    w, link, folder = window
    with pytest.raises(RuntimeError, match="validation failed"):
        link.handle("solve", {"setup": "Setup1"})         # an empty design
    assert not list(folder.iterdir()) and not w.doc.project.path


def test_circuit_and_save_without_a_path(window):
    w, link, folder = window
    _circuit(w)
    r = link.handle("analyze_circuit", {"design": "Net", "setups": ["Setup1"]})
    assert r["Setup1"]["state"] == "done" and Path(r["saved_as"]).parent == folder
    w.doc.project.path = None
    assert Path(link.handle("save", {})).exists()


def test_a_folder_that_cannot_be_written(window, monkeypatch):
    w, link, _ = window
    _circuit(w)
    name = w.doc.project.name

    def refuse(path):
        raise PermissionError("not permitted")
    monkeypatch.setattr(w, "_save_project", refuse)
    with pytest.raises(RuntimeError, match="save_project with a path"):
        link.handle("analyze_circuit", {"design": "Net", "setups": ["Setup1"]})
    assert not w.doc.project.path and w.doc.project.name == name


def test_the_session_follows_the_new_file(window, monkeypatch):
    """The MCP tools: run_simulation in an untitled window, then save_project under another path."""
    from hertzon.mcp import live, tools
    w, link, folder = window
    _circuit(w)
    w.doc.set_design("Net")

    class Link:
        pid = os.getpid()

        def call(self, cmd, timeout=0, **args):
            return link.handle(cmd, args)
    monkeypatch.setattr(live, "windows", lambda *a, **k: [(Link(), link.handle("hello", {}))])
    monkeypatch.setattr(tools, "S", tools._Session())
    monkeypatch.setattr(tools.S, "designs", {}, raising=False)
    r = tools.t_run_simulation({})
    assert r["in_window"] and tools.S.default_path == r["saved_as"]
    new = str(folder / "Other.hzn")
    tools.t_save_project({"path": new})
    assert live.same_path(tools.S.default_path, new)
    assert tools.t_get_project({})["live_window"]         # still the window, not the file before
