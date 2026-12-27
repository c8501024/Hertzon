"""MCP animate_field_plot: the arguments, the job that runs on in the window (gui.ai_animation) while the MCP server asks
for its state, and the live link, which answers "hello" and the state also while the window computes."""
import json
import os
import socket
import threading
import time
from types import SimpleNamespace as NS

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from hertzon.mcp import live, tools, tools_post as TP  # noqa: E402
from hertzon.mcp.protocol import Server, ToolError  # noqa: E402


class Window(QWidget):
    """A window with one field plot whose frames are pictures of one colour."""

    def __init__(self):
        super().__init__()
        from hertzon.gui.animation import AnimationBar
        self.shown, self.hidden, self.log = 0, [], []
        self.plot = NS(name="Mag_E1", quantity="Mag_E", solution="Setup1 : Sweep", props={})
        self.des = NS(field_plots=[self.plot], settings={})
        self.doc = NS(design_name="D", busy=False, project=NS(path="x.hzn", name="x", designs=[NS(name="D")]),
                      dirty=False)
        self.solver = NS(busy=False, job=None, queue=[])
        self.msgs = NS(add=lambda level, text: self.log.append((level, text)))
        self._overlay_info = {}
        self.view = NS(overlay_actors={}, set_overlay=self._set, plotter=NS(
            render=lambda: None, screenshot=lambda **_: np.full((20, 30, 3), 10 * self.shown, np.uint8)))
        self.choices = NS(variables=["Phase", "Frequency"], why="", freqs=[3e9, 1e9, 2e9], ports=[1], plots=[self.plot],
                          patterns=[])
        self.during = lambda: None
        self.anim_bar = AnimationBar(self)

    def _set(self, _name, meshes, render=True):
        self.shown = meshes

    def show_field_plot(self, name, focus=True):
        self.view.overlay_actors[name] = 1

    def hide_overlay(self, name):
        self.hidden.append(name)
        self.view.overlay_actors.pop(name)

    def animation_choices(self, fp):
        return self.choices

    def start_animation(self, fp, choices, variable, frames, step=None):
        self.asked = (variable, frames)
        for i in range(len(frames)):
            step(i, len(frames))
            self.during()
        self.anim_bar.load([fp.name], [(label, {fp.name: i}) for i, (label, _) in enumerate(frames)])
        self.anim_bar.play()
        return [fp.name]


@pytest.fixture
def win():
    app = QApplication.instance() or QApplication([])  # noqa: F841
    w = Window()
    yield w
    w.anim_bar.close_player()
    w.deleteLater()


def _finish(job, limit=30.0):
    t0 = time.time()
    while job.running and time.time() - t0 < limit:
        QApplication.processEvents()
    assert not job.running
    return job.status()


def test_the_job_computes_plays_and_saves_the_gif(win, tmp_path):
    from PIL import Image
    from hertzon.gui.ai_animation import AiAnimation
    job = AiAnimation(win)
    seen = []
    win.during = lambda: seen.append(job.status())
    win.view.overlay_actors["Other"] = 1
    path = str(tmp_path / "a.gif")
    first = job.start({"name": "Mag_E1", "steps": 5, "fps": 40, "gif": path, "only": True})
    assert first == {"state": "computing"}                       # returns at once, the window does the work later
    with pytest.raises(RuntimeError, match="already"):
        job.start({"name": "Mag_E1"})
    r = _finish(job)
    assert seen[-1] == {"state": "computing", "computed": "3/4"}
    assert win.asked[0] == "Phase" and [o["phase"] for _, o in win.asked[1]] == [0, 90, 180, 270]
    assert win.hidden == ["Other"]
    assert r["state"] == "playing" and r["frames"] == 4 and r["speed_fps"] == 40
    assert (r["gif"]["path"], r["gif"]["frames"], r["gif"]["width"], r["gif"]["height"]) == (path, 4, 30, 20)
    with Image.open(path) as g:
        assert g.size == (30, 20) and g.n_frames == 4
    # the player: at a frame, on, closed
    r = job.control({"action": "pause", "frame": 3})
    assert (r["state"], r["frame"], r["shows"]) == ("paused", 3, "Phase = 180 deg") and "gif" not in r
    with pytest.raises(RuntimeError, match="1 to 4"):
        job.control({"action": "pause", "frame": 5})
    assert job.control({"action": "play"})["state"] == "playing"
    assert job.control({"action": "close"})["state"] == "no animation"
    with pytest.raises(RuntimeError, match="no animation is open"):
        job.control({"action": "play"})


def test_a_frequency_animation_takes_the_stored_frequencies_in_range(win):
    from hertzon.gui.ai_animation import AiAnimation
    job = AiAnimation(win)
    job.start({"name": "Mag_E1", "variable": "Frequency", "start": 2e9, "phase": 30.0})
    _finish(job)
    assert [(o["freq"], o["fval"], o["phase"]) for _, o in win.asked[1]] == [(2, 2e9, 30.0), (0, 3e9, 30.0)]
    job.start({"name": "Mag_E1", "variable": "Frequency", "start": 2.5e9})
    r = _finish(job)
    assert r["state"] == "failed" and "1 of the 3 stored frequencies (1 to 3 GHz)" in r["error"]


def test_the_job_says_what_does_not_work(win):
    from hertzon.gui.ai_animation import AiAnimation
    job = AiAnimation(win)
    job.start({"name": "Mag_E1", "variable": "Excitation"})
    assert "possible: phase, frequency" in _finish(job)["error"]
    win.plot.quantity = "ComplexMag_E"                           # the amplitude: not over the phase
    job.start({"name": "Mag_E1", "variable": "Phase"})
    assert "possible: frequency" in _finish(job)["error"]
    win.plot.quantity = "Mag_E"
    job.start({"name": "Mag_E1", "steps": 3, "gif": "/no/such/folder/a.gif"})
    assert _finish(job)["state"] == "failed"
    assert win.log[-1][0] == "error"


def test_the_link_answers_while_the_window_computes(win, tmp_path, monkeypatch):
    """hello and the state of the animation are answered while a worker thread computes and while the job runs; without
    an answer the MCP server would open a second window. Changes of the project wait or are refused."""
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path))
    from hertzon.gui import busy
    from hertzon.gui.ai_link import AiLink
    link = AiLink(win)
    assert link.start(auto_register=False)
    info = json.loads(link.file.read_text(encoding="utf-8"))
    got = {}

    def ask(cmd, wait=5.0):
        with socket.create_connection(("127.0.0.1", info["port"]), timeout=wait) as s:
            s.sendall(json.dumps({"token": info["token"], "cmd": cmd, "args": {}}).encode() + b"\n")
            got[cmd] = json.loads(s.recv(1 << 16))
    try:
        busy.run(lambda: (ask("hello"), ask("animation_status")))         # building() is true here
        assert got["hello"]["result"]["name"] == "x"
        assert got["animation_status"]["result"] == {"state": "no animation"}
        link.animation.stage = "computing"
        th = threading.Thread(target=lambda: (ask("animation_status"), ask("get_project")))
        th.start()
        while th.is_alive():
            QApplication.processEvents()
        assert got["animation_status"]["result"]["state"] == "computing"
        assert not got["get_project"]["ok"] and "action='status'" in got["get_project"]["error"]
        assert link._quick(b'{"cmd": "hello"}\n') and not link._quick(b'{"cmd": "set_project"}\n')
    finally:
        link.animation.stage = ""
        link.stop()


# ---- the MCP side ---------------------------------------------------------------------------------
class Gui:
    def __init__(self, states):
        self.states, self.calls = list(states), []

    def call(self, cmd, timeout=0, **a):
        self.calls.append((cmd, a))
        if cmd == "animation_status":
            return dict(self.states.pop(0) if len(self.states) > 1 else self.states[0])
        return {}


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    from hertzon.model.design import Design, FieldPlot, Project
    d = Design(name="D")
    d.field_plots += [FieldPlot("Mag_E1", "Mag_E", "Setup1 : LastAdaptive"), FieldPlot("Mesh1", "Mesh", "Setup1")]
    proj = Project()
    proj.designs = [d]
    proj.path = str(tmp_path / "p.hzn")
    c = NS(proj=proj, des=d, gui=Gui([{"state": "computing", "computed": "1/4"}, {"state": "playing", "frames": 4}]))
    monkeypatch.setattr(TP, "load", lambda args: c)
    return c


def test_start_sends_the_job_and_waits_for_it(ctx, tmp_path):
    r = TP.t_animate_field_plot({"variable": "phase", "stop": "180deg", "steps": 10, "gif": "out/wave", "fps": 12})
    assert r == {"state": "playing", "frames": 4}
    cmd, job = ctx.gui.calls[0]
    assert cmd == "animate" and job["name"] == "Mag_E1"           # the newest field plot, not the mesh plot
    assert (job["variable"], job["start"], job["stop"], job["steps"], job["fps"]) == ("Phase", None, 180.0, 10, 12)
    assert job["gif"] == str((tmp_path / "out" / "wave.gif").resolve()) and (tmp_path / "out").is_dir()
    TP.t_animate_field_plot({"variable": "frequency", "start": "2GHz", "stop": 3e9})
    job = next(a for c, a in ctx.gui.calls[1:] if c == "animate")
    assert (job["start"], job["stop"]) == (2e9, 3e9)


def test_a_long_job_is_handed_back_and_a_failed_one_is_an_error(ctx):
    ctx.gui = Gui([{"state": "computing"}])
    r = TP.t_animate_field_plot({"wait_seconds": 0})
    assert r["state"] == "computing" and "action=status" in r["note"]
    ctx.gui = Gui([{"state": "failed", "error": "no solution yet"}])
    with pytest.raises(ToolError, match="no solution yet"):
        TP.t_animate_field_plot({})


@pytest.mark.parametrize("args, text", [
    ({"name": "X"}, "No field plot 'X'"), ({"action": "go"}, "action is one of"), ({"variable": "time"}, "variable is"),
    ({"steps": 5}, "Give variable"), ({"variable": "frequency", "steps": 5}, "steps is for"),
    ({"variable": "phase", "steps": 1}, "from 2 to 721"), ({"fps": 100}, "from 1 to 60"),
    ({"variable": "phase", "phase_deg": 3}, "phase_deg is for"), ({"variable": "excitation", "start": 1}, "leave out"),
    ({"action": "export"}, "needs gif"), ({"action": "pause", "gif": "a.gif"}, "gif is for")])
def test_wrong_arguments_are_explained(ctx, args, text):
    with pytest.raises(ToolError, match=text):
        TP.t_animate_field_plot(args)
    assert ctx.gui.calls == []


def test_without_a_window_the_tool_says_so(tmp_path, monkeypatch):
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path))
    monkeypatch.setenv("HERTZON_MCP_MODE", "file")
    monkeypatch.setattr(live, "windows", lambda *a, **k: [])
    tools.S.default_path = None
    srv = Server("hertzon", "test", tools.INSTRUCTIONS, tools.TOOLS)
    r = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "animate_field_plot", "arguments": {"action": "status"}}})["result"]
    assert r["isError"] and "live link" in r["content"][0]["text"]
