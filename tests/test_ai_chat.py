"""View > AI Chat: off by default, the claude command line, the stream-json parser, the dock with a stand-in for
Claude Code, and the MCP server bound to one window."""
from __future__ import annotations

import json
import os
import sys
import textwrap
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from hertzon.gui import ai_chat  # noqa: E402
from hertzon.mcp import live  # noqa: E402


def shown(view) -> list[str]:
    """The texts of a chat: messages and the rows of its actions."""
    from PySide6.QtWidgets import QLabel
    from hertzon.gui.chat_text import ChatText
    return [w.text().replace("\u200b", "") for k in (ChatText, QLabel) for w in view.findChildren(k)]


def test_chat_is_off_by_default(tmp_path):
    from PySide6.QtCore import QSettings
    s = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    assert ai_chat.chat_enabled(s) is False
    s.setValue(ai_chat.SETTING, True)
    assert ai_chat.chat_enabled(s) is True


def test_claude_arguments_hertzon_only():
    a = ai_chat.claude_args("/tmp/m.json", "hertzon", "sonnet", "abc", "be brief")
    assert a[:1] == ["-p"]
    assert a[a.index("--input-format") + 1] == "stream-json"
    assert a[a.index("--output-format") + 1] == "stream-json"
    assert "--strict-mcp-config" in a and a[a.index("--mcp-config") + 1] == "/tmp/m.json"
    assert a[a.index("--allowedTools") + 1] == "mcp__hertzon"
    tools = a[a.index("--tools") + 1].split(",")
    assert "Bash" not in tools and "Write" not in tools and "Edit" not in tools and "Read" in tools
    assert a[a.index("--setting-sources") + 1] == "user"
    assert a[a.index("--model") + 1] == "sonnet"
    assert a[a.index("--resume") + 1] == "abc"
    assert a[a.index("--append-system-prompt") + 1] == "be brief"
    assert a[a.index("--plugin-dir") + 1] == str(ai_chat.PLUGIN_DIR)      # the skills of this installation


def test_claude_arguments_full_access_keeps_user_settings():
    a = ai_chat.claude_args("/tmp/m.json", "full")
    assert "--tools" not in a and "--setting-sources" not in a and "--resume" not in a and "--model" not in a


def test_mcp_config_binds_this_window():
    cfg = ai_chat.mcp_config(4242)
    srv = cfg["mcpServers"]["hertzon"]
    assert srv["args"] == ["-m", "hertzon.mcp"]
    assert srv["env"]["HERTZON_LINK_PID"] == "4242"
    assert list(cfg["mcpServers"]) == ["hertzon"]


def test_stream_parser():
    p = ai_chat.StreamParser()
    ev = p.feed({"type": "system", "subtype": "init", "session_id": "s1"})
    assert ev == [("session", "s1")]
    ev = p.feed({"type": "stream_event", "session_id": "s1", "parent_tool_use_id": None,
                 "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hal"}}})
    assert ev == [("text_delta", "Hal")]
    ev = p.feed({"type": "assistant", "session_id": "s1", "parent_tool_use_id": None, "message": {"content": [
        {"type": "text", "text": "Hallo"},
        {"type": "tool_use", "id": "t1", "name": "mcp__hertzon__run_simulation", "input": {"setup": "Setup1"}}]}})
    assert ev == [("text", "Hallo"), ("tool_start", "t1", "run_simulation", "Setup1", None)]
    # text of a subagent is not shown, its tool calls are
    ev = p.feed({"type": "assistant", "session_id": "s1", "parent_tool_use_id": "a1", "message": {"content": [
        {"type": "text", "text": "inner"}, {"type": "tool_use", "id": "t2", "name": "Read", "input": {}}]}})
    assert ev == [("tool_start", "t2", "Read", "", "a1")]
    ev = p.feed({"type": "user", "session_id": "s1", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "6 passes\nmore"}]}]}})
    assert ev == [("tool_end", "t1", True, "6 passes")]
    # indented JSON, as Hertzon's tools answer: its first line "{" is no summary, the arguments stay in the list
    ev = p.feed({"type": "user", "session_id": "s1", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": json.dumps({"started": True}, indent=1)}]}})
    assert ev == [("tool_end", "t1", True, "")]
    ev = p.feed({"type": "result", "subtype": "success", "is_error": False, "result": "ok", "session_id": "s1",
                 "total_cost_usd": 0.01})
    assert ev == [("result", True, "ok", 0.01)]
    ev = p.feed({"type": "result", "subtype": "error_during_execution", "is_error": True, "session_id": "s1"})
    assert ev[0][:2] == ("result", False)


def test_sign_in_hint():
    assert ai_chat.sign_in_hint("Invalid API key · Please run /login")
    assert ai_chat.sign_in_hint("all good") is None


def test_bound_pid_filters_windows(tmp_path, monkeypatch):
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path))
    d = live.link_dir()
    d.mkdir(parents=True)
    for pid in (os.getpid(), 999999):
        (d / f"{pid}.json").write_text(json.dumps({"port": 1, "token": "x", "pid": pid}), encoding="utf-8")
    seen = []
    monkeypatch.setattr(live.GuiLink, "call", lambda self, cmd, timeout=0, **a: seen.append(self.pid) or {"ok": 1})
    monkeypatch.setattr(live, "pid_alive", lambda pid: True)
    monkeypatch.setenv("HERTZON_LINK_PID", "999999")
    assert [k.pid for k, _ in live.windows()] == [999999]
    monkeypatch.delenv("HERTZON_LINK_PID")
    assert sorted(k.pid for k, _ in live.windows()) == sorted([os.getpid(), 999999])


FAKE = textwrap.dedent('''
    import json, sys
    args = sys.argv[1:]
    sid = args[args.index("--resume") + 1] if "--resume" in args else "sess-1"
    print(json.dumps({"type": "system", "subtype": "init", "session_id": sid}), flush=True)
    for line in sys.stdin:
        msg = json.loads(line)
        if msg.get("type") != "user":
            continue
        text = msg["message"]["content"][0]["text"]
        out = [
            {"type": "stream_event", "session_id": sid, "parent_tool_use_id": None,
             "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Echo: "}}},
            {"type": "assistant", "session_id": sid, "parent_tool_use_id": None, "message": {"content": [
                {"type": "text", "text": "Echo: " + text},
                {"type": "tool_use", "id": "t1", "name": "mcp__hertzon__get_context", "input": {}}]}},
            {"type": "user", "session_id": sid, "message": {"content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": "1 window"}]}},
            {"type": "result", "subtype": "success", "is_error": False, "result": "done", "session_id": sid},
        ]
        for o in out:
            print(json.dumps(o), flush=True)
''')


class _Settings(dict):
    def value(self, k, default=None, type=None):  # noqa: A002
        return self.get(k, default)

    def setValue(self, k, v):  # noqa: N802
        self[k] = v


class _Msgs:
    def __init__(self):
        self.lines = []

    def add(self, kind, text):
        self.lines.append((kind, text))


class _Win:
    def __init__(self, path):
        self.settings = _Settings({"ai/chat_warned": True})
        self.msgs = _Msgs()
        self.ai_link = None
        self.doc = type("D", (), {"project": type("P", (), {"path": path})(), "design_name": "D1"})()


def test_chat_panel_with_stand_in(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))
    fake = tmp_path / "fake_claude.py"
    fake.write_text(FAKE, encoding="utf-8")
    (tmp_path / "p.hzn").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    tp = ai_chat.transcript_path(str(tmp_path), "sess-1")     # what Claude Code keeps of the session
    tp.parent.mkdir(parents=True)
    tp.write_text("{}\n", encoding="utf-8")
    win = _Win(str(tmp_path / "p.hzn"))
    panel = ai_chat.ChatPanel(win, program=sys.executable)
    real = ai_chat.claude_args
    monkeypatch.setattr(ai_chat, "claude_args", lambda *a, **k: [str(fake)] + real(*a, **k))
    panel.input.setPlainText("Hallo Hertzon")
    panel.send()
    assert panel.status == "working"
    assert panel.title == "Hallo Hertzon"
    for _ in range(400):
        app.processEvents()
        if panel.status not in ("working", "solving"):
            break
        panel.runner.proc.waitForReadyRead(25)
    assert panel.status in ("idle", "done"), panel.status
    texts = shown(panel)
    assert "Hallo Hertzon" in texts
    assert any(t == "Echo: Hallo Hertzon" for t in texts)
    assert any("get_context" in t and "1 window" in t for t in texts)
    assert panel.runner.parser.session == "sess-1"
    assert Path(panel.runner.cwd) == tmp_path                   # the agent works in the project folder
    cfg = json.loads((tmp_path / "home" / "ai" / f"mcp-{os.getpid()}.json").read_text(encoding="utf-8"))
    assert cfg["mcpServers"]["hertzon"]["env"]["HERTZON_LINK_PID"] == str(os.getpid())
    assert cfg["mcpServers"]["hertzon"]["env"]["HERTZON_GUIDES"] == "plugin"     # has the skills: not sent twice
    # a stopped process is started again with --resume of the same session
    panel.runner.shutdown()
    app.processEvents()
    assert not panel.runner.running
    panel.input.setPlainText("noch einmal")
    panel.send()
    for _ in range(400):
        app.processEvents()
        if panel.status not in ("working", "solving"):
            break
        panel.runner.proc.waitForReadyRead(25)
    assert any(t == "Echo: noch einmal" for t in shown(panel))
    # the chat is in Project.hzai next to the project, with the session to go on with
    data = json.loads((tmp_path / "p.hzai").read_text(encoding="utf-8"))
    assert data["format"] == ai_chat.FILE_FORMAT
    (saved,) = data["agents"]["claude"]["chats"]
    assert saved["title"] == "Hallo Hertzon" and saved["session"] == "sess-1"
    assert [i["t"] for i in saved["log"]] == ["user", "text", "tools", "user", "text", "tools"]
    assert saved["log"][2]["calls"][0] == {"id": "t1", "label": "get_context", "summary": "1 window", "ok": True}
    first = panel.current
    panel.new_chat()
    app.processEvents()
    assert panel.title == "New chat" and panel.runner is None
    assert first.runner is not None                             # the other chat keeps its process
    assert [c[1] for c in panel.chat_list()] == ["Hallo Hertzon"]   # an empty chat is not saved
    panel.shutdown()


def _wait(app, panel):
    for _ in range(400):
        app.processEvents()
        if panel.status not in ("working", "solving"):
            return
        if panel.runner is not None and panel.runner.proc is not None:
            panel.runner.proc.waitForReadyRead(25)


def test_chats_are_saved_with_the_project_and_go_on(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    fake = tmp_path / "fake_claude.py"
    fake.write_text(FAKE, encoding="utf-8")
    proj = tmp_path / "a" / "Antenna.hzn"
    proj.parent.mkdir()
    proj.write_text("{}", encoding="utf-8")
    seen_args = []
    real = ai_chat.claude_args
    monkeypatch.setattr(ai_chat, "claude_args", lambda *a, **k: seen_args.append(a) or [str(fake)] + real(*a, **k))
    # Claude Code's own copy of the conversation
    tp = ai_chat.transcript_path(str(proj.parent), "sess-1")
    tp.parent.mkdir(parents=True)
    tp.write_text('{"type":"user"}\n', encoding="utf-8")
    win = _Win(str(proj))
    panel = ai_chat.ChatPanel(win, program=sys.executable)
    statuses = []
    panel.statusChanged.connect(statuses.append)
    for text in ("erster Chat", None, "zweiter Chat"):
        if text is None:
            panel.new_chat()
            continue
        panel.input.setPlainText(text)
        panel.send()
        _wait(app, panel)
    assert "working" in statuses and statuses[-1] in ("idle", "done")
    assert [c[1] for c in panel.chat_list()] == ["erster Chat", "zweiter Chat"]
    panel.rename_chat(panel.chat_list()[0][0], "Patch tunen")
    panel.shutdown()
    hzai = proj.with_suffix(".hzai")
    chats = ai_chat.load_chats(hzai)
    assert [c["title"] for c in chats] == ["Patch tunen", "zweiter Chat"]
    assert ai_chat.unpack(chats[0]["transcript"]) == b'{"type":"user"}\n'
    assert not list(hzai.parent.glob("*.tmp"))                 # written atomically

    # the project moves to another computer: the chats are shown, the conversation goes on with --resume
    tp.unlink()
    moved = tmp_path / "b" / "Antenna.hzn"
    moved.parent.mkdir()
    proj.rename(moved)
    hzai.rename(moved.with_suffix(".hzai"))
    win2 = _Win(str(moved))
    p2 = ai_chat.ChatPanel(win2, program=sys.executable)
    assert [c[1] for c in p2.chat_list()] == ["Patch tunen", "zweiter Chat"]
    p2.open_chat(p2.chat_list()[0][0])
    texts = shown(p2.current.view)
    assert "erster Chat" in texts and "Echo: erster Chat" in texts
    seen_args.clear()
    p2.input.setPlainText("weiter")
    p2.send()
    _wait(app, p2)
    assert seen_args and seen_args[0][3] == "sess-1"           # --resume of the saved session
    assert ai_chat.transcript_path(str(moved.parent), "sess-1").read_bytes() == b'{"type":"user"}\n'
    assert any(t == "Echo: weiter" for t in shown(p2.current.view))
    p2.delete_chat(p2.chat_list()[1][0], ask=False)
    p2.shutdown()
    assert [c["title"] for c in ai_chat.load_chats(moved.with_suffix(".hzai"))] == ["Patch tunen"]


def test_unsaved_project_writes_chats_with_its_first_save(tmp_path):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    win = _Win(None)
    panel = ai_chat.ChatPanel(win, program="/nonexistent")
    panel.current.log.append({"t": "user", "text": "hi"})
    panel.chats.append(panel.current)
    panel.save()                                                # nowhere to write yet
    win.doc.project.path = str(tmp_path / "New.hzn")
    panel.project_saved()
    assert [c["title"] for c in ai_chat.load_chats(tmp_path / "New.hzai")] == ["New chat"]


def test_chat_file_rejects_unsafe_ids(tmp_path):
    f = tmp_path / "x.hzai"
    f.write_text(json.dumps({"format": ai_chat.FILE_FORMAT, "agents": {"claude": {"chats": [
        {"id": "../../evil", "title": "x"}, {"id": "abcdef12", "session": "../../../etc/passwd"}]}}}),
        encoding="utf-8")
    chats = ai_chat.load_chats(f)
    assert [c["id"] for c in chats] == ["abcdef12"] and chats[0]["session"] is None
    assert ai_chat.load_chats(tmp_path / "missing.hzai") == []
    assert ai_chat.chat_file("/p/Antenna.hzn") == Path("/p/Antenna.hzai") and ai_chat.chat_file(None) is None


def test_missing_claude_is_explained(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(ai_chat, "claude_cli", lambda: None)
    panel = ai_chat.ChatPanel(_Win(None))
    panel.input.setPlainText("hi")
    panel.send()
    app.processEvents()
    assert panel.status == "error"
    assert any("Claude Code was not found" in t for t in shown(panel))
    # the note carries a button that opens a terminal to install Claude Code and sign in
    from PySide6.QtWidgets import QToolButton
    from hertzon.mcp import clients
    opened = []
    monkeypatch.setattr(clients, "open_claude_terminal", lambda cli: opened.append(cli))
    btn = next(b for b in panel.findChildren(QToolButton) if b.text() == ai_chat.ACTIONS["install"])
    btn.click()
    assert opened == [None]
    assert any(it.get("action") == "install" for it in panel.current.log)


def test_sign_in_button_after_sign_in_error(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QToolButton
    from hertzon.mcp import clients
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(ai_chat, "claude_cli", lambda: "/x/claude")
    opened = []
    monkeypatch.setattr(clients, "open_claude_terminal", lambda cli: opened.append(cli))
    panel = ai_chat.ChatPanel(_Win(None))
    if panel.current is None:
        panel.new_chat()
    chat = panel.current
    chat.on_event(("result", False, "Not logged in · Please run /login", None))
    app.processEvents()
    btn = next(b for b in panel.findChildren(QToolButton) if b.text() == ai_chat.ACTIONS["sign_in"])
    btn.click()
    assert opened == ["/x/claude"]


@pytest.mark.parametrize("on", [False, True])
def test_main_window_menu_follows_setting(on, monkeypatch):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from hertzon.gui.main_window import MainWindow
    w = MainWindow()
    monkeypatch.setattr(w, "maybe_save", lambda *a, **k: True)
    try:
        w.set_ai_chat_enabled(on)
        app.processEvents()
        assert w.a_ai_chat.isVisible() and w.a_ai_chat.isChecked() is on   # always in the View menu
        assert (w._ai_chat_dock is not None and not w._ai_chat_dock.isHidden()) is on
        top = w.project_tree.topLevelItem(0)
        names = [top.child(i).text(0) for i in range(top.childCount())]
        assert ("AI" in names) is on                              # the AI node only while the chat is on
    finally:
        w.set_ai_chat_enabled(False)
        w.close()


@pytest.mark.parametrize("answer", [False, True])
def test_switching_on_asks_first(answer, monkeypatch):
    """Tools > AI Assistants: the chat is highly experimental, switching it on asks once more."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from hertzon.gui import ai_link
    from hertzon.gui.main_window import MainWindow
    w = MainWindow()
    monkeypatch.setattr(w, "maybe_save", lambda *a, **k: True)
    asked = []
    monkeypatch.setattr(ai_chat, "confirm_enable", lambda parent: asked.append(1) or answer)
    warned = w.settings.value("ai/chat_warned")
    w.settings.remove("ai/chat_warned")                          # the warning comes once per user
    try:
        w.set_ai_chat_enabled(False)
        dlg = ai_link.AiAssistantsDialog(w)
        dlg.chat.setChecked(True)
        app.processEvents()
        assert asked == [1]
        assert dlg.chat.isChecked() is answer and w.a_ai_chat.isChecked() is answer
        assert w.settings.value(ai_chat.SETTING, False, type=bool) is answer
        dlg.chat.setChecked(False)                                  # switching off does not ask
        assert asked == [1] and not w.a_ai_chat.isChecked()
        assert "highly experimental" in ai_chat.WARNING and "still want to try" in ai_chat.WARNING
        dlg.close()
    finally:
        w.set_ai_chat_enabled(False)
        w.settings.remove("ai/chat_warned")
        if warned is not None:
            w.settings.setValue("ai/chat_warned", warned)
        w.close()



def test_assistants_dialog_rows(monkeypatch):
    """Tools > AI Assistants: each app shows its state and the button that applies; Copy takes one configuration."""
    import json
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication, QPushButton
    app = QApplication.instance() or QApplication([])
    from hertzon.gui import ai_link
    from hertzon.gui.main_window import MainWindow
    monkeypatch.setattr(ai_link.clients, "status", lambda c: "registered" if c == "codex" else "not registered")
    monkeypatch.setattr(ai_link.clients, "installed", lambda c: c != "antigravity")
    w = MainWindow()
    monkeypatch.setattr(w, "maybe_save", lambda *a, **k: True)
    try:
        dlg = ai_link.AiAssistantsDialog(w)
        assert not any(b.isEnabled() for b in dlg.action.values())   # nothing to press before the state is known
        dlg._refresh()
        assert dlg.action["codex"].text() == "Remove" and not dlg.again["codex"].isHidden()
        assert dlg.action["claude"].text() == "Register" and dlg.again["claude"].isHidden()
        assert dlg.status["antigravity"].text() == "App not found" and dlg.action["antigravity"].isEnabled()
        done = []
        monkeypatch.setattr(dlg, "_do", lambda c, install: done.append((c, install)))
        for b in (dlg.action["codex"], dlg.again["codex"], dlg.action["claude"]):
            b.click()
        assert done == [("codex", False), ("codex", True), ("claude", True)]
        assert dlg.manual_box.isHidden()
        dlg.manual.setChecked(True)
        assert not dlg.manual_box.isHidden()
        dlg.which.setCurrentText("Antigravity")
        next(b for b in dlg.manual_box.findChildren(QPushButton) if b.text() == "Copy").click()
        app.processEvents()
        assert "hertzon" in json.loads(QGuiApplication.clipboard().text())["mcpServers"]
        dlg.close()
    finally:
        w.close()


FAKE_ACP = textwrap.dedent('''
    import json, sys
    def out(o):
        o["jsonrpc"] = "2.0"; print(json.dumps(o), flush=True)
    sessions = set()
    log = open(sys.argv[1], "a") if len(sys.argv) > 1 else None
    pending = {}
    for line in sys.stdin:
        msg = json.loads(line)
        if log: log.write(line); log.flush()
        m = msg.get("method")
        if m == "initialize":
            out({"id": msg["id"], "result": {"protocolVersion": 1, "agentCapabilities": {"loadSession": True}}})
        elif m == "session/new":
            assert msg["params"]["mcpServers"][0]["name"] == "hertzon"
            sessions.add("g-1"); out({"id": msg["id"], "result": {"sessionId": "g-1"}})
        elif m == "session/load":
            sid = msg["params"]["sessionId"]
            out({"method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "OLD REPLAY"}}}})
            out({"id": msg["id"], "result": {}})
        elif m == "session/prompt":
            sid = msg["params"]["sessionId"]
            text = msg["params"]["prompt"][-1]["text"]
            U = lambda u: out({"method": "session/update", "params": {"sessionId": sid, "update": u}})
            U({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Gemini: "}})
            U({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}})
            U({"sessionUpdate": "tool_call", "toolCallId": "c1", "title": "get_context (hertzon MCP Server)",
               "kind": "other", "status": "pending", "rawInput": {}})
            out({"id": 900, "method": "session/request_permission", "params": {"sessionId": sid,
                 "toolCall": {"toolCallId": "c1", "title": "get_context (hertzon MCP Server)",
                              "_meta": {"gemini-cli": {"mcp": {"server_name": "hertzon"}}}},
                 "options": [{"optionId": "ok", "name": "Allow", "kind": "allow_once"},
                             {"optionId": "no", "name": "Reject", "kind": "reject_once"}]}})
            out({"id": 901, "method": "session/request_permission", "params": {"sessionId": sid,
                 "toolCall": {"toolCallId": "c2", "title": "rm -rf /", "kind": "execute"},
                 "options": [{"optionId": "ok", "name": "Allow", "kind": "allow_once"},
                             {"optionId": "no", "name": "Reject", "kind": "reject_once"}]}})
            pending[msg["id"]] = sid
        elif "result" in msg and msg.get("id") in (900, 901):
            pending.setdefault("answers", []).append(msg["result"]["outcome"].get("optionId"))
            if len(pending["answers"]) == 2:
                pid = next(k for k in pending if k != "answers")
                sid = pending.pop(pid)
                out({"method": "session/update", "params": {"sessionId": sid, "update": {
                    "sessionUpdate": "tool_call_update", "toolCallId": "c1", "status": "completed",
                    "content": [{"type": "content", "content": {"type": "text", "text": "1 window"}}]}}})
                out({"id": pid, "result": {"stopReason": "end_turn"}})
                pending.pop("answers")
''')


def test_acp_agent_chat(tmp_path, monkeypatch):
    """A chat with an ACP agent (stand-in for Gemini CLI): MCP server passed, answers and tool calls shown,
    Hertzon tools allowed and a shell command refused in "Hertzon tools only", session loaded again later."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from hertzon.gui import ai_agents
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))
    fake = tmp_path / "fake_acp.py"
    fake.write_text(FAKE_ACP, encoding="utf-8")
    wire = tmp_path / "wire.jsonl"
    monkeypatch.setattr(ai_agents, "installed", lambda: ["claude", "gemini"])
    (tmp_path / "p.hzn").write_text("{}", encoding="utf-8")
    win = _Win(str(tmp_path / "p.hzn"))
    panel = ai_chat.ChatPanel(win, program=sys.executable)
    panel.programs["gemini"] = (sys.executable, str(fake), str(wire))
    assert [panel.agent_box.itemData(i) for i in range(panel.agent_box.count())] == ["claude", "gemini", "local"]
    panel.new_chat("gemini")
    assert panel.current.agent == "gemini" and not panel.model.isVisible()
    panel.input.setPlainText("Hallo Gemini")
    panel.send()
    _wait(app, panel)
    assert panel.status in ("idle", "done"), panel.status
    texts = shown(panel.current.view)
    assert "Gemini: Hallo Gemini" in texts
    assert any("get_context" in t and "1 window" in t for t in texts)
    assert any("Refused rm -rf /" in t for t in texts)
    sent = [json.loads(x) for x in wire.read_text(encoding="utf-8").splitlines()]
    answers = {m["id"]: m["result"]["outcome"].get("optionId") for m in sent if m.get("id") in (900, 901)}
    assert answers == {900: "ok", 901: "no"}
    first = next(m for m in sent if m.get("method") == "session/prompt")
    assert first["params"]["prompt"][0]["text"].startswith("[Hertzon]")       # context with the first message
    srv = next(m for m in sent if m.get("method") == "session/new")["params"]["mcpServers"][0]
    assert {"name": "HERTZON_LINK_PID", "value": str(os.getpid())} in srv["env"]
    assert panel.current.session == "g-1"
    tree = panel.tree_data()
    assert [(k, len(c)) for k, _, c in tree] == [("claude", 0), ("gemini", 1)]
    # later (another process): session/load, its replay is not shown again
    panel.current.runner.shutdown()
    app.processEvents()
    panel.input.setPlainText("weiter")
    panel.send()
    _wait(app, panel)
    sent = [json.loads(x) for x in wire.read_text(encoding="utf-8").splitlines()]
    assert any(m.get("method") == "session/load" and m["params"]["sessionId"] == "g-1" for m in sent)
    texts = shown(panel.current.view)
    assert "Gemini: weiter" in texts and not any("OLD REPLAY" in t for t in texts)
    # continue with Claude: the earlier chat goes with the first message
    cid = panel.current.id
    panel.continue_with(cid, "claude", full=False)
    assert panel.current.agent == "claude" and panel.current.handover.startswith("[Hertzon] This chat continues")
    assert "Hallo Gemini" in panel.current.handover and "get_context" in panel.current.handover
    full = ai_chat.handover(panel.chat(cid).log, "x", "Gemini CLI", True)
    assert "User: weiter" in full and "Gemini CLI: Gemini: weiter" in full
    panel.shutdown()


def test_chat_off_by_default_even_with_live_link(tmp_path):
    from PySide6.QtCore import QSettings
    s = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    assert ai_chat.chat_enabled(s) is False
    s.setValue("ai/live_link", True)
    assert ai_chat.chat_enabled(s) is False                # MCP alone does not switch it on
    s.setValue(ai_chat.SETTING, True)
    assert ai_chat.chat_enabled(s) is True


@pytest.mark.parametrize("answer", [False, True])
def test_ai_chat_button_asks_once_then_toggles(answer, monkeypatch):
    """The AI Chat button (Desktop ribbon) and View > AI Chat: off by default, the first click asks."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from hertzon.gui.main_window import MainWindow
    w = MainWindow()
    monkeypatch.setattr(w, "maybe_save", lambda *a, **k: True)
    asked = []
    monkeypatch.setattr(ai_chat, "confirm_enable", lambda parent: asked.append(1) or answer)
    warned = w.settings.value("ai/chat_warned")
    w.settings.remove("ai/chat_warned")
    try:
        w.set_ai_chat_enabled(False)
        assert w.a_ai_chat.isVisible() and not w.a_ai_chat.isChecked()
        w.toggle_ai_chat()
        app.processEvents()
        assert asked == [1]
        assert w.settings.value(ai_chat.SETTING, False, type=bool) is answer
        assert w.a_ai_chat.isChecked() is answer
        if answer:
            w.toggle_ai_chat()                                       # later clicks only hide and show
            app.processEvents()
            assert w._ai_chat_dock.isHidden() and asked == [1]
            w.toggle_ai_chat()
            app.processEvents()
            assert not w._ai_chat_dock.isHidden() and asked == [1]
    finally:
        w.set_ai_chat_enabled(False)
        w.settings.remove("ai/chat_warned")
        if warned is not None:
            w.settings.setValue("ai/chat_warned", warned)
        w.close()


def test_warning_once_at_first_message(monkeypatch):
    asked = []
    monkeypatch.setattr(ai_chat, "confirm_enable", lambda parent: asked.append(1) or True)
    s = _Settings()
    assert ai_chat.warned(s, None) and ai_chat.warned(s, None)
    assert asked == [1]


def test_hertzon_tool_detection():
    from hertzon.gui.ai_agents import is_hertzon_tool, acp_mcp_servers
    assert is_hertzon_tool({"_meta": {"gemini-cli": {"mcp": {"server_name": "hertzon"}}}})
    assert is_hertzon_tool({"title": "mcp__hertzon__run_simulation"})
    assert not is_hertzon_tool({"title": "Shell rm -rf", "kind": "execute"})
    m = acp_mcp_servers({"mcpServers": {"hertzon": {"command": "/py", "args": ["-m", "hertzon.mcp"],
                                                     "env": {"A": "1"}}}})
    assert m == [{"name": "hertzon", "command": "/py", "args": ["-m", "hertzon.mcp"],
                  "env": [{"name": "A", "value": "1"}]}]


def test_model_versions_and_other_model(tmp_path, monkeypatch):
    """The model list offers fixed versions (Opus 5.5, Opus 5.6 ...) besides the aliases; "Other model …" takes
    any name, keeps it in the list, and the name goes to claude --model unchanged."""
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))
    (tmp_path / "p.hzn").write_text("{}", encoding="utf-8")
    win = _Win(str(tmp_path / "p.hzn"))
    panel = ai_chat.ChatPanel(win, program=sys.executable)
    keys = [panel.model.itemData(i) for i in range(panel.model.count())]
    assert {"opus", "claude-opus-5-5", "claude-opus-5-6"} <= set(keys) and keys[-1] == ai_chat.OTHER_MODEL
    panel.model.setCurrentIndex(panel.model.findData("claude-opus-5-5"))
    assert win.settings.value("ai/chat_model") == "claude-opus-5-5"
    assert panel.current is None or panel.current.model == "claude-opus-5-5"
    assert "Opus 5.5" in panel.head_sub.text() or panel.current is None
    # "Other model …": a typed name is used and stays in the list; Cancel keeps the previous model
    monkeypatch.setattr(ai_chat.QInputDialog, "getText", staticmethod(lambda *a, **k: (" opus[1m] ", True)))
    panel.model.setCurrentIndex(panel.model.findData(ai_chat.OTHER_MODEL))
    assert panel.model.currentData() == "opus[1m]" and win.settings.value("ai/chat_model") == "opus[1m]"
    assert win.settings.value(ai_chat.CUSTOM_MODELS) == ["opus[1m]"]
    monkeypatch.setattr(ai_chat.QInputDialog, "getText", staticmethod(lambda *a, **k: ("", False)))
    panel.model.setCurrentIndex(panel.model.findData(ai_chat.OTHER_MODEL))
    assert panel.model.currentData() == "opus[1m]"
    monkeypatch.setattr(ai_chat.QInputDialog, "getText", staticmethod(lambda *a, **k: ("x; rm -rf", True)))
    panel.model.setCurrentIndex(panel.model.findData(ai_chat.OTHER_MODEL))
    assert panel.model.currentData() == "opus[1m]"
    a = ai_chat.claude_args("cfg.json", "hertzon", "claude-opus-5-6")
    assert a[a.index("--model") + 1] == "claude-opus-5-6"
    assert ai_chat.model_label("claude-opus-5-6") == "Opus 5.6" and ai_chat.model_label("opus[1m]") == "opus[1m]"
    # a new panel (next start) lists the typed name again
    panel2 = ai_chat.ChatPanel(win, program=sys.executable)
    assert panel2.model.currentData() == "opus[1m]"
    panel.shutdown()
    panel2.shutdown()


def test_default_model_names_the_real_model(tmp_path, monkeypatch):
    """ "Default model" says which model that is: from Claude Code's settings, else as the last chat reported it."""
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.delenv("ANTHROPIC_MODEL", raising=False)
    assert ai_chat.model_title("claude-opus-5-5") == "Opus 5.5" and ai_chat.model_title("opus[1m]") == "Opus (1M)"
    ev = ai_chat.StreamParser().feed({"type": "system", "subtype": "init", "model": "claude-opus-5-6",
                                      "session_id": "s1"})
    assert ("model", "claude-opus-5-6") in ev
    win = _Win(None)
    panel = ai_chat.ChatPanel(win, program=sys.executable)
    i = panel.model.findData("")
    assert panel.model.itemText(i) == "Default model"
    panel.default_model_seen("claude-opus-5-6")
    assert panel.model.itemText(i) == "Default model (Opus 5.6)"
    assert ai_chat.ChatPanel(win, program=sys.executable).model.itemText(i) == "Default model (Opus 5.6)"
    (tmp_path / "claude").mkdir()
    (tmp_path / "claude" / "settings.json").write_text('{"model": "sonnet"}', encoding="utf-8")
    assert ai_chat.ChatPanel(win, program=sys.executable).model.itemText(i) == "Default model (Sonnet)"


def test_sign_in_is_confirmed_in_the_chat(tmp_path, monkeypatch):
    """After Sign in, Hertzon asks claude auth status until it reports the sign-in and says so in green."""
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication
    from hertzon.mcp import clients
    app = QApplication.instance() or QApplication([])
    flag = tmp_path / "signed_in"
    fake = tmp_path / "fake_auth.py"
    fake.write_text(textwrap.dedent(f"""
        import json, os
        ok = os.path.exists({str(flag)!r})
        print(json.dumps({{"loggedIn": ok, "authMethod": "claude.ai" if ok else "none",
                           "email": "a@b.c" if ok else None}}))
    """), encoding="utf-8")
    monkeypatch.setattr(clients, "open_claude_terminal", lambda cli: None)
    monkeypatch.setattr(ai_chat.ChatPanel, "SIGN_IN_POLL_MS", 50)
    monkeypatch.setattr(ai_chat, "claude_cli", lambda: None)
    panel = ai_chat.ChatPanel(_Win(None), program=sys.executable)
    monkeypatch.setattr(ai_chat.ai_agents if hasattr(ai_chat, "ai_agents") else __import__(
        "hertzon.gui.ai_agents", fromlist=["x"]), "command", lambda prog, args: (sys.executable, [str(fake)]))
    if panel.current is None:
        panel.new_chat()
    panel.claude_terminal("sign_in")

    def wait(ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
    wait(400)
    texts = lambda: shown(panel)      # noqa: E731
    assert not any("Signed in" in t for t in texts())
    flag.write_text("x")
    for _ in range(40):
        wait(100)
        if any("Signed in" in t for t in texts()):
            break
    assert any("Signed in to Claude Code (a@b.c" in t for t in texts())
    assert not panel._auth_timer.isActive()


LONG = "https://github.com/c8501024/Hertzon/issues/new?title=" + "%5BMissing%20tool%5D%20(a)" * 80


def test_long_words_never_widen_the_chat():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from hertzon.gui import ai_chat
    view = ai_chat.ChatView()
    view.resize(320, 600)
    view.show()
    view.user(f"See {LONG}")
    view.text(f"Link: {LONG}\n\n`{LONG}`\n\n| a | b |\n|---|---|\n| {'x' * 90} | {'y' * 90} |\n\n"
              f"```\n{'z' * 200}\n```")
    view.tool_start("t", "a_tool_with_a_long_name_" * 3, "/a/path/" + "w" * 60, None)
    view.note("Error " + "v" * 200)
    view.permission("Bash: " + "u" * 200, [{"optionId": str(i), "name": "n" * 60} for i in range(3)], lambda *a: None)
    for width in (320, 700, 280):
        view.resize(width, 600)
        for _ in range(5):
            app.processEvents()
        assert view.widget().width() == view.viewport().width()
        for w in view.findChildren(ai_chat.ChatText):
            if w.isVisible():
                x = w.mapTo(view.viewport(), w.rect().topLeft()).x()
                assert x >= 0 and x + w.width() <= view.viewport().width()
                assert w.document().size().height() <= w.viewport().height() + 1        # nothing cut off
                assert w.document().size().width() <= w.viewport().width() + 1


def test_table_right_below_a_sentence_is_a_table():
    from PySide6.QtGui import QTextTable
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from hertzon.gui import chat_text
    rows = "| Quantity | Value |\n|---|:--:|\n| S11 | -22 dB |\n| Gain | 3.4 dBi |"

    def tables(text):
        w = chat_text.ChatText(text, markdown=True)
        app.processEvents()
        return [(t.rows(), t.columns()) for t in w.document().rootFrame().childFrames() if isinstance(t, QTextTable)]
    assert tables(f"**Results:**\n{rows}") == [(3, 2)]
    assert tables(f"- a list\n{rows}\n\nThen:\n{rows}") == [(3, 2), (3, 2)]
    assert tables(f"Results:\n\n{rows}") == [(3, 2)]                    # as before
    assert tables(f"```\nResults:\n{rows}\n```") == []                  # code stays as it is
    for same in (f"```\nResults:\n{rows}\n```", f"Results:\n\n{rows}", "a | b\nc", "Title\n---", "|S11|\ntext"):
        assert chat_text.separate_tables(same) == same


def test_every_address_is_a_link(monkeypatch):
    from PySide6.QtCore import QUrl
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui import chat_text
    w = chat_text.ChatText(f"**Link:** {LONG}\n\n`{LONG}` (see https://hertzon.org/a_(b)). [here]({LONG})", markdown=True)
    found = []
    b = w.document().begin()
    while b.isValid():
        it = b.begin()
        while not it.atEnd():
            f = it.fragment()
            if f.charFormat().isAnchor():
                found.append((f.charFormat().anchorHref(), f.text()))
            it += 1
        b = b.next()
    assert [u for u, _ in found] == [LONG, LONG, "https://hertzon.org/a_(b)", LONG]
    assert max(len(t) for _, t in found) <= chat_text.LONG_URL          # long ones are shown short
    opened = []
    monkeypatch.setattr(chat_text.QDesktopServices, "openUrl", lambda u: opened.append(u.scheme()))
    for u in (LONG, "file:///etc/passwd", "javascript:1"):
        w.anchorClicked.emit(QUrl(u))
    assert opened == ["https"]
