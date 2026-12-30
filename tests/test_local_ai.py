"""Local AI: choice of the model, setup, and the agent with a stand-in for the model server and Hertzon's real MCP
server. No download, no model."""
import dataclasses
import http.server
import io
import json
import os
import sys
import tarfile
import threading
import time
import urllib.request
from pathlib import Path

import pytest

from hertzon.localai import agent, runtime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "no-ollama"))
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))


class Ollama:
    """A stand-in for the model server: answers /api/chat from a list, keeps the requests."""

    def __init__(self):
        outer = self
        self.answers, self.requests, self.unloaded, self.created = [], [], [], []
        self.slow = threading.Event()

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, lines, code=200):
                self.send_response(code)
                self.end_headers()
                for d in lines:
                    self.wfile.write((json.dumps(d) + "\n").encode())
                    self.wfile.flush()

            def do_GET(self):  # noqa: N802
                self._send([{"version": "0"} if self.path == "/api/version" else {"models": [{"model": "m"}]}])

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/generate":
                    outer.unloaded.append(body)
                    self._send([{}])
                elif self.path == "/api/create":
                    outer.created.append(body)
                    self._send([{"status": "success"}])
                elif self.path == "/api/pull":
                    self._send(outer.answers.pop(0))
                else:
                    outer.requests.append(body)
                    a = outer.answers.pop(0)
                    if a == "slow":
                        self._send([{"message": {"content": "I"}}])
                        outer.slow.set()
                        time.sleep(5)
                    elif isinstance(a, tuple):
                        self._send([{"error": a[1]}], a[0])
                    else:
                        self._send([{"message": m} for m in a] + [{"done": True}])
        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.http.server_port}"


@pytest.fixture
def ollama(monkeypatch):
    o = Ollama()
    monkeypatch.setattr(runtime, "start", lambda owner=0: o.url)
    yield o
    o.http.shutdown()


def call(name, /, **args):
    return [{"tool_calls": [{"function": {"name": name, "arguments": args}}]}]


# ---- choice of the model and setup ------------------------------------------------------------------------------
def test_recommended_model():
    assert runtime.recommend(64).tag == "qwen4:35b-a3b"
    assert runtime.recommend(32).tag == runtime.recommend(31.3).tag == "muse-glimmer-1.5:30b"
    assert runtime.recommend(16).tag == "qwen3.5:9b"
    assert runtime.recommend(8) is None
    nano = next(m for m in runtime.MODELS if m.gguf)                # offered from 64 GB up, not recommended yet
    assert runtime.fits(nano, 64) and not runtime.fits(nano, 48)


def _package(monkeypatch, sha=None):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w:gz") as t:
        i = tarfile.TarInfo("ollama")
        i.size = 4
        t.addfile(i, io.BytesIO(b"prog"))
    data = b.getvalue()
    import hashlib
    monkeypatch.setitem(runtime.OLLAMA_FILES, runtime.system(),
                        ("ollama-darwin.tgz", sha or hashlib.sha256(data).hexdigest(), len(data)))
    monkeypatch.setattr(runtime.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(data))


def test_program_is_checked_and_unpacked(monkeypatch):
    _package(monkeypatch)
    old = runtime.home() / "ollama-0.1.0"
    old.mkdir(parents=True)
    runtime.install_program(lambda *a: None, lambda: False)
    assert runtime.program().read_bytes() == b"prog"
    assert not old.exists() and not list(runtime.home().glob("*.part"))


def test_damaged_or_stopped_download_leaves_nothing(monkeypatch):
    _package(monkeypatch, sha="0" * 64)
    with pytest.raises(runtime.LocalAiError, match="checksum"):
        runtime.install_program(lambda *a: None, lambda: False)
    with pytest.raises(runtime.Cancelled):
        runtime.install_program(lambda *a: None, lambda: True)
    assert runtime.program() is None and not list(runtime.home().iterdir())


def test_missing_zstd_is_said_before_the_download(monkeypatch):
    monkeypatch.setitem(runtime.OLLAMA_FILES, runtime.system(), ("ollama-linux-amd64.tar.zst", "0" * 64, 1))
    monkeypatch.setattr(runtime.shutil, "which", lambda name: None)
    monkeypatch.setattr(runtime.urllib.request, "urlopen", lambda *a, **k: pytest.fail("downloaded"))
    with pytest.raises(runtime.LocalAiError, match="needs the program zstd"):
        runtime.install_program(lambda *a: None, lambda: False)


@pytest.mark.parametrize("name", ["p.zip", "p.tgz", "p.tar.zst"])
def test_unpack_every_kind_and_stop(name, tmp_path):
    src, to = tmp_path / "src", tmp_path / "to"
    (src / "lib").mkdir(parents=True)
    (src / "lib" / "a.txt").write_text("abc")
    if name.endswith(".zst") and not runtime.shutil.which("zstd"):
        pytest.skip("no zstd here")
    if name.endswith(".zip"):
        runtime.shutil.make_archive(str(tmp_path / "p"), "zip", src)
    else:
        with tarfile.open(tmp_path / "p.tar", "w") as t:
            t.add(src / "lib", "lib")
        cmd = ["gzip", "-S", ".gz"] if name.endswith(".tgz") else ["zstd", "-q"]
        runtime.subprocess.run([*cmd, str(tmp_path / "p.tar")], check=True)
        if name.endswith(".tgz"):
            (tmp_path / "p.tar.gz").rename(tmp_path / name)
    with pytest.raises(runtime.Cancelled):
        runtime._unpack(tmp_path / name, name, to, lambda: True)
    runtime._unpack(tmp_path / name, name, to)
    assert (to / "lib" / "a.txt").read_text() == "abc"


def test_rename_waits_for_a_virus_scanner(tmp_path, monkeypatch):
    (tmp_path / "a").mkdir()
    real, tries = os.replace, []

    def replace(a, b):
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError(13, "in use")
        real(a, b)
    monkeypatch.setattr(runtime.os, "replace", replace)
    runtime._rename(tmp_path / "a", tmp_path / "b", seconds=20)
    assert (tmp_path / "b").is_dir() and len(tries) == 3
    tries.clear()
    with pytest.raises(PermissionError):
        runtime._rename(tmp_path / "b", tmp_path / "c", seconds=0)


def test_setup_downloads_checks_and_remembers(monkeypatch, ollama):
    _package(monkeypatch)
    ollama.answers = [[{"status": "pulling manifest"}, {"digest": "a", "total": 100, "completed": 40},
                       {"digest": "a", "total": 100, "completed": 100}, {"status": "success"}],
                      call("set_frequency", GHz=2.45)]
    seen = []
    # the stand-in answers in the streaming form; the check wants one object
    monkeypatch.setattr(runtime.json, "load", lambda r: json.loads(r.readline()))
    ollama.answers.append([{"content": "A patch antenna"}])          # the speed is measured apart from the tool call
    runtime.setup("qwen3.5:9b", lambda *a: seen.append(a))
    assert "tools" not in ollama.requests[-1] and len(ollama.requests) == 2
    assert runtime.ready() == ["qwen3.5:9b"]
    assert any(s[0] == "Downloading the model" and s[1] == 40 for s in seen)


def test_model_without_tool_call_is_refused(monkeypatch, ollama):
    ollama.answers = [[{"content": "Done!"}]]
    monkeypatch.setattr(runtime.json, "load", lambda r: json.loads(r.readline()))
    with pytest.raises(runtime.LocalAiError, match="did not use the tool"):
        runtime.check(ollama.url, "qwen3.5:9b")


@pytest.fixture
def files(monkeypatch):
    """A web server with one file that breaks off after `cut` bytes, as long as there are cuts."""
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802
            start = int(self.headers["Range"].split("=")[1].rstrip("-"))
            f.starts.append(start)
            if f.status != 206:
                self.send_response(f.status)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Length", str(len(f.data) - start))
            self.end_headers()
            self.wfile.write(f.data[start:f.cuts.pop(0) if f.cuts else None])
    f = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    f.data, f.cuts, f.starts, f.status = os.urandom(3_000_000), [], [], 206
    import hashlib
    f.gguf = runtime.Gguf(f"http://127.0.0.1:{f.server_port}/m.gguf", hashlib.sha256(f.data).hexdigest(), len(f.data),
                          "form", {"min_p": 0.005})
    threading.Thread(target=f.serve_forever, daemon=True).start()
    yield f
    f.shutdown()


def test_model_file_goes_on_after_a_break_and_a_stop(files):
    files.cuts = [1_200_000, 2_000_000]
    part = runtime.fetch(files.gguf, lambda *a: None, lambda: False, pause=0)
    assert part.read_bytes() == files.data and files.starts == [0, 1_200_000, 2_000_000]
    part.unlink()
    files.starts.clear()
    seen = []
    with pytest.raises(runtime.Cancelled):
        runtime.fetch(files.gguf, lambda *a: seen.append(a), lambda: len(seen) >= 1, pause=0)
    kept = runtime._partial(files.gguf).stat().st_size
    assert 0 < kept < len(files.data)
    assert runtime.fetch(files.gguf, lambda *a: None, lambda: False).read_bytes() == files.data
    assert files.starts == [0, kept]


def test_model_file_that_is_damaged_or_gone(files):
    files.gguf = dataclasses.replace(files.gguf, sha="0" * 64)
    with pytest.raises(runtime.LocalAiError, match="checksum"):
        runtime.fetch(files.gguf, lambda *a: None, lambda: False, pause=0)
    assert not runtime._partial(files.gguf).exists()
    files.starts.clear()
    files.status = 404
    with pytest.raises(runtime.LocalAiError, match="could not be downloaded"):
        runtime.fetch(files.gguf, lambda *a: None, lambda: False, pause=0)
    assert files.starts == [0]                                       # no use to try again


def test_setup_of_a_model_file(monkeypatch, ollama, files):
    _package(monkeypatch)
    m = dataclasses.replace(next(m for m in runtime.MODELS if m.gguf), gguf=files.gguf)
    monkeypatch.setattr(runtime, "MODELS", (m,))
    get = runtime.urllib.request.urlopen                             # the package of Ollama, else the real thing
    monkeypatch.setattr(runtime.urllib.request, "urlopen", lambda r, **k: get(r, **k) if isinstance(r, str)
                        else urllib.request.build_opener().open(r, **k))
    ollama.answers = [call("set_frequency", GHz=2.45), [{"content": "A patch antenna"}]]
    monkeypatch.setattr(runtime.json, "load", lambda r: json.loads(r.readline()))
    runtime.setup(m.tag, lambda *a: None)
    assert runtime.ready() == [m.tag]
    assert (runtime.home() / "models" / "blobs" / f"sha256-{files.gguf.sha}").read_bytes() == files.data
    assert ollama.created == [{"model": m.tag, "files": {"model.gguf": f"sha256:{files.gguf.sha}"}, "renderer": "form",
                               "parser": "form", "parameters": {"min_p": 0.005}, "stream": False}]
    assert ollama.requests[0]["think"] == "low" and not runtime._partial(files.gguf).exists()


def test_no_disk_space(monkeypatch):
    monkeypatch.setattr(runtime.shutil, "disk_usage", lambda p: type("U", (), {"free": 1e9})())
    with pytest.raises(runtime.LocalAiError, match="disk space"):
        runtime.setup("qwen4:35b-a3b", lambda *a: None)


def test_model_of_an_installed_ollama_is_reused(tmp_path, monkeypatch):
    src = tmp_path / "models"
    monkeypatch.setenv("OLLAMA_MODELS", str(src))
    assert runtime.adopt("qwen4:35b-a3b") == 0
    blob = "a" * 64
    m = src / "manifests" / "registry.ollama.ai" / "library" / "qwen4" / "latest"
    m.parent.mkdir(parents=True)
    m.write_text(json.dumps({"config": {"digest": "sha256:../x"}, "layers": [{"digest": "sha256:" + blob}]}))
    (src / "blobs").mkdir()
    (src / "blobs" / ("sha256-" + blob)).write_bytes(b"12345")
    assert runtime.adopt("qwen4:35b-a3b") == runtime.adopt("qwen4:35b-a3b") == 5
    mine = runtime.home() / "models" / "blobs" / ("sha256-" + blob)
    assert mine.samefile(src / "blobs" / ("sha256-" + blob))
    mine.unlink()
    assert (src / "blobs" / ("sha256-" + blob)).read_bytes() == b"12345"


def test_unload_before_an_analysis(monkeypatch, ollama):
    assert runtime.unload() is False                       # no server of Hertzon: nothing is asked
    runtime._write(runtime._server_file(), {"pid": 1, "port": 1})
    monkeypatch.setattr(runtime, "running", lambda: ollama.url)
    assert runtime.unload() is True
    assert ollama.unloaded == [{"model": "m", "keep_alive": 0}]


def test_stop_leaves_foreign_processes_alone():
    runtime._write(runtime._server_file(), {"pid": os.getpid(), "port": 1, "owner": 5})
    runtime.stop(owner=6)
    assert runtime._server_file().exists()
    runtime.stop(owner=5)                                  # this test process is not a server of Hertzon
    assert not runtime._server_file().exists()


# ---- the agent --------------------------------------------------------------------------------------------------
class Out:
    def __init__(self):
        self.events = []

    def write(self, s):
        self.events.append(json.loads(s))

    def flush(self):
        pass


@pytest.fixture
def bot(ollama):
    mcp = agent.Mcp({"command": sys.executable, "args": ["-m", "hertzon.mcp"],
                     "env": {"PYTHONPATH": str(Path(__file__).resolve().parents[1])}}, threading.Event())
    a = agent.Agent(mcp, "qwen3.5:9b", "You are in Hertzon.", None, 0, Out())
    a.ollama = ollama
    yield a
    mcp.close()


def results(a):
    return [b for e in a.out.events if e["type"] == "user" for b in e["message"]["content"]]


def test_agent_calls_hertzon_tools(bot):
    bot.ollama.answers = [call("list_structures"), call("tool_info", name="list_examples"),
                          call("use_tool", name="list_examples", arguments="{}"), [{"content": "Fer"}, {"content": "tig"}]]
    bot.turn("Was gibt es?")
    assert [r["is_error"] for r in results(bot)] == [False] * 3
    names = [b["name"] for e in bot.out.events if e["type"] == "assistant" for b in e["message"]["content"]
             if b["type"] == "tool_use"]
    assert names == ["mcp__hertzon__list_structures", "mcp__hertzon__tool_info", "mcp__hertzon__list_examples"]
    assert bot.out.events[-1]["type"] == "result" and not bot.out.events[-1]["is_error"]
    assert bot.messages[-1]["content"] == "Fertig"
    first, last = bot.ollama.requests[0]["messages"], bot.ollama.requests[-1]["messages"]
    assert last[:len(first)] == first                      # the beginning stays: the server need not read it again
    again = agent.Agent(bot.mcp, "qwen3.5:9b", "", bot.session, 0, Out())
    assert again.messages == bot.messages


def test_large_answers_fit_a_local_model(bot):
    text, _, ok = bot.do({"name": "list_structures", "arguments": {}})
    assert ok and len(text) < 5000 and "butler: Butler matrix" in text         # all of them, to the last one
    text, _, ok = bot.do({"name": "list_structures", "arguments": {"key": "hairpin"}})
    assert ok and len(agent.clip(text)) == len(text) and '"fields"' in text
    args, note = agent.smaller("get_results", {"kind": "sparameters", "frequencies": [f"{i}MHz" for i in range(301)]})
    assert len(args["frequencies"]) == agent.MAX_POINTS and "301" in note
    assert (args["frequencies"][0], args["frequencies"][-1]) == ("0MHz", "300MHz")
    assert agent.smaller("get_results", {"max_points": 301})[0]["max_points"] == agent.MAX_POINTS
    assert agent.smaller("get_results", {"max_points": 20}) == ({"max_points": 20}, "")


def test_issue_link_goes_to_the_chat_not_through_the_model(bot):
    bot.ollama.answers = [call("use_tool", name="report_issue", arguments={"title": "No IFA", "problem": "x " * 900}),
                          [{"content": "Done"}]]
    bot.turn("Melde das")
    texts = [b["text"] for e in bot.out.events if e["type"] == "assistant" for b in e["message"]["content"]
             if b["type"] == "text"]
    assert texts[0].startswith("[Open the prepared issue on GitHub](https://github.com/c8501024/Hertzon/issues/new?title=")
    answer = next(m["content"] for m in bot.messages if m["role"] == "tool")
    assert "issues/new" not in answer and "already shows" in answer and "No IFA" in answer


def test_every_tool_is_offered_in_full_or_by_name(bot):
    full = {t["function"]["name"] for t in bot.tools}
    assert set(agent.CORE) <= set(bot.mcp.tools)
    assert set(bot.mcp.tools) == (full - {"tool_info", "use_tool"}) | set(bot.more)
    assert all(n in bot.system for n in bot.more)
    assert all(bot_limit(bot, m) > 20000 for m in runtime.MODELS)      # room for the conversation in every model


def bot_limit(bot, m):
    return agent.Agent(bot.mcp, m.tag, "x" * 500, None, 0, Out()).limit


def test_repeated_error_ends_the_turn(bot):
    bot.ollama.answers = [call("no_such_tool", a=1)] * 5
    bot.turn("x")
    assert "repeated a failing call" in bot.out.events[-1]["result"]
    assert len(bot.ollama.requests) == 3


def test_unknown_thinking_effort_falls_back(bot):
    bot.think = "low"
    bot.ollama.answers = [(400, "think value not supported"), [{"content": "ok"}]]
    bot.turn("x")
    assert "think" in bot.ollama.requests[0] and "think" not in bot.ollama.requests[1]
    assert not bot.out.events[-1]["is_error"]


def test_stop_while_the_model_writes(bot):
    bot.ollama.answers = ["slow"]
    t = threading.Thread(target=bot.turn, args=("x",))
    t.start()
    assert bot.ollama.slow.wait(5)
    t0 = time.monotonic()
    bot.stop.set()
    t.join(4)
    assert not t.is_alive() and time.monotonic() - t0 < 2
    assert bot.messages[-1]["role"] == "assistant"         # the next message continues a well-formed conversation


def test_analysis_is_followed_without_the_model(bot, monkeypatch):
    seen = []

    def tool(name, args):
        seen.append((name, args))
        if name == "run_simulation":
            return '{\n "started": true\n}\nDesign guides: {x}'.replace("{x}", ""), [], True
        return json.dumps({"state": "running" if len(seen) < 4 else "done", "passes": 5}, indent=1), [], True
    monkeypatch.setattr(bot.mcp, "tool", tool)
    text, _, ok = bot.do({"name": "run_simulation", "arguments": {"setup": "S1"}})
    assert ok and '"done"' in text
    assert [n for n, _ in seen] == ["run_simulation"] + ["get_status"] * 3
    assert seen[1][1]["setup"] == "S1"


def test_compact_keeps_the_task_and_pairs():
    msgs = []
    for k in range(4):
        msgs.append({"role": "user", "content": f"task {k}"})
        for _ in range(5):
            msgs.append({"role": "assistant", "content": "", "thinking": "t" * 500,
                         "tool_calls": [{"function": {"name": "a", "arguments": {}}}]})
            msgs.append({"role": "tool", "tool_name": "a", "content": "r" * 5000})
        msgs.append({"role": "user", "content": agent.PICTURE, "images": ["x"]})
    assert agent.compact(msgs, 30000)
    assert agent.size(msgs) <= 18000
    assert "task 3" in [m["content"] for m in msgs]
    assert sum(m["role"] == "tool" for m in msgs) == sum(bool(m.get("tool_calls")) for m in msgs)
    assert not agent.compact(msgs, 30000)


# ---- in the window ----------------------------------------------------------------------------------------------
def test_chat_offers_setup_then_runs_the_agent(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QToolButton
    from hertzon.gui.chat_text import ChatText
    app = QApplication.instance() or QApplication([])
    from hertzon.gui import ai_agents, ai_chat, local_ai
    from test_ai_chat import _Win
    monkeypatch.setattr(ai_agents, "installed", lambda: ["claude"])
    (tmp_path / "p.hzn").write_text("{}", encoding="utf-8")
    panel = ai_chat.ChatPanel(_Win(str(tmp_path / "p.hzn")))
    opened = []
    monkeypatch.setattr(local_ai, "open_setup", lambda win: opened.append(win))
    panel.agent_box.setCurrentIndex(panel.agent_box.findData("local"))
    b = next(b for b in panel.findChildren(QToolButton) if b.text() == ai_chat.ACTIONS["local_setup"])
    b.click()
    assert opened and panel.current.agent == "local"
    assert panel.current.model == "" and panel.head_sub.text() == "Local AI · ready"

    monkeypatch.setattr(runtime, "ready", lambda: ["qwen3.5:9b"])
    panel.local_ready("qwen3.5:9b", "ready")
    assert panel.current.model == "qwen3.5:9b" and panel.model.currentText() == "Qwen3.5 9B"
    assert panel.access.isHidden() and not panel.model.isHidden()
    assert "Qwen3.5 9B" in panel.head_sub.text()
    # the real agent process; without the program it says so in the chat
    panel.input.setPlainText("Hallo")
    panel.send()
    args = panel.runner.args_for(None)
    assert args[:2] == ["-m", "hertzon.localai.agent"]
    end = time.monotonic() + 60
    while panel.status == "working" and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.02)
    assert panel.status == "error"
    assert any("Local AI is not set up yet" in w.text() for w in panel.findChildren(ChatText))
    assert panel.current.transcript                        # kept with the project
    panel.shutdown()


def test_switching_agents_keeps_their_models(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui import ai_agents, ai_chat
    from test_ai_chat import _Win
    monkeypatch.setattr(ai_agents, "installed", lambda: ["claude", "local"])
    monkeypatch.setattr(runtime, "ready", lambda: ["muse-glimmer-1.5:30b", "qwen3.5:9b"])
    win = _Win(str(tmp_path / "p.hzn"))
    win.settings["ai/chat_model"] = "opus"
    panel = ai_chat.ChatPanel(win)
    assert panel.current.model == "opus"
    panel.agent_box.setCurrentIndex(panel.agent_box.findData("local"))
    assert panel.current.model == "muse-glimmer-1.5:30b"
    panel.agent_box.setCurrentIndex(panel.agent_box.findData("claude"))
    assert panel.current.model == "opus" and win.settings["ai/chat_model"] == "opus"


def test_setup_dialog_closes():
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from hertzon.gui.local_ai import LocalAiDialog
    d = LocalAiDialog(None)
    for leave in (d.close_btn.click, d.close, lambda: QTest.keyClick(d, Qt.Key_Escape)):
        d.show()
        app.processEvents()
        leave()
        assert not d.isVisible()


def test_setup_dialog_says_what_a_model_needs(monkeypatch):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from hertzon.gui.local_ai import LocalAiDialog
    monkeypatch.setattr(runtime, "total_ram", lambda: 15.7)
    d = LocalAiDialog(None)
    d.show()
    app.processEvents()
    assert d.height() >= d.layout().totalHeightForWidth(d.width())      # no line is cut off
    big, large, middle, small = (d.group.button(i) for i in range(4))
    assert "needs 48 GB of memory" in big.text() and not big.isEnabled()
    assert "needs 64 GB of memory" in large.text() and not large.isEnabled()
    assert "needs 32 GB of memory" in middle.text() and not middle.isEnabled()
    assert "recommended" in small.text() and "needs" not in small.text() and small.isEnabled() and small.isChecked()
    d.show()
    app.processEvents()
    d._say("The model could not be downloaded. " * 20)          # a long error: the window grows, nothing is cut off
    assert d.height() >= d.layout().totalHeightForWidth(d.width())
    d.close()


# ---- the model is loaded: the chat shows it ---------------------------------------------------------------------
def _told(monkeypatch, memory, in_memory=lambda: False, seconds=0.4):
    """What Progress tells while the model's process holds memory() bytes of a model of 10 GB."""
    monkeypatch.setattr(agent.Progress, "EVERY", 0.02)
    monkeypatch.setattr(agent.Progress, "PAUSE", 0.1)
    monkeypatch.setattr(runtime, "loaded", lambda url, tag, timeout=5: in_memory())
    monkeypatch.setattr(runtime, "model_size", lambda url, tag: 10e9)
    monkeypatch.setattr(runtime, "model_memory", memory)
    out = []
    p = agent.Progress(out.append, "m")
    p.server("http://x")
    time.sleep(seconds)
    p.end()
    p.end()
    return [(e["state"], e.get("done"), e.get("total")) for e in out]


def test_progress_of_loading_is_measured(monkeypatch):
    mem = iter([1e9, 4e9, 9e9])
    told = _told(monkeypatch, lambda: next(mem, 12e9))              # more than the model: no value any more
    assert told == [("loading", 1e9, 10e9), ("loading", 4e9, 10e9), ("loading", 9e9, 10e9), ("loading", 0, 0),
                    ("", None, None)]


def test_progress_without_a_measure_has_no_value(monkeypatch):
    assert _told(monkeypatch, lambda: 0.0) == [("loading", 0, 0), ("", None, None)]
    told = _told(monkeypatch, lambda: 3e9)                          # stands still: a graphics card is filled
    assert told == [("loading", 3e9, 10e9), ("loading", 0, 0), ("", None, None)]


def test_progress_after_loading_and_for_a_fast_answer(monkeypatch):
    assert _told(monkeypatch, lambda: 0.0, lambda: True) == [("reading", 0, 0), ("", None, None)]
    assert _told(monkeypatch, lambda: 0.0, seconds=0) == []


def test_loading_is_told_while_the_server_does_not_answer(monkeypatch):
    asked, free = [], threading.Event()

    def silent():                                                   # not loaded; the next request hangs (macOS)
        asked.append(1)
        return len(asked) > 1 and free.wait(5)
    threading.Timer(0.3, free.set).start()
    told = _told(monkeypatch, lambda: 0.0, silent, seconds=0.6)
    assert told == [("loading", 0, 0), ("reading", 0, 0), ("", None, None)] and len(asked) == 2


def test_loaded_model_and_its_size(ollama):
    assert runtime.loaded(ollama.url, "m") and not runtime.loaded(ollama.url, "n")
    assert runtime.model_size(ollama.url, "m") == 0
    assert runtime.model_memory() == 0                              # no server of ours


def test_agent_tells_loading_before_its_answer(bot, monkeypatch):
    monkeypatch.setattr(agent.Progress, "EVERY", 0.02)
    monkeypatch.setattr(runtime, "start", lambda owner=0: time.sleep(0.3) or bot.ollama.url)
    bot.ollama.answers = [[{"content": "Hi"}], (500, "broken")]
    bot.turn("Hallo")
    kinds = [e.get("state", e["type"]) for e in bot.out.events]
    assert kinds == ["loading", "", "stream_event", "assistant", "result"]
    bot.out.events.clear()
    bot.turn("Hallo")
    assert [e.get("state", e["type"]) for e in bot.out.events] == ["loading", "", "result"]       # also on an error


def test_chat_shows_the_loading_bar():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from hertzon.gui.ai_chat import StreamParser
    from hertzon.gui.main_window import MainWindow
    win = MainWindow()
    try:
        panel = win._make_ai_chat().widget()
        panel.new_chat("local")
        c = panel.current
        c.model = "qwen4:35b-a3b"
        c.set_status("working")
        parser = StreamParser()

        def tell(**d):
            for ev in parser.feed({"type": "system", "subtype": "local_progress", **d}):
                c.on_event(ev)
        tell(state="loading", done=0, total=0)
        bar = c.view._progress
        assert (bar.bar.minimum(), bar.bar.maximum()) == (0, 0)                  # moves, no value
        assert bar.label.toPlainText() == "Loading Qwen4 35B-A3B into memory …"
        assert panel.head_sub.text().endswith("· loading")
        tell(state="loading", done=12e9, total=37e9)
        assert c.view._progress is bar and bar.bar.value() == 324
        assert bar.label.toPlainText() == "Loading Qwen4 35B-A3B into memory: 12.0 of 37.0 GB"
        tell(state="reading")
        assert bar.label.toPlainText() == "Reading the conversation …" and bar.bar.maximum() == 0
        tell(state="")
        assert c.view._progress is None and panel.head_sub.text().endswith("working")
        for end in (lambda: c.on_event(("error", "x")), lambda: c.stopped("")):   # gone on an error and on Stop
            c.set_status("working")
            tell(state="loading")
            end()
            assert c.view._progress is None and c.phase == ""
        assert "Loading" not in json.dumps(c.to_dict())                           # not kept in the chat file
    finally:
        win.maybe_save = lambda *a, **k: True
        win.close()
        app.processEvents()
