"""View > AI Chat (experimental): a chat with an AI agent docked in the Hertzon window.

Off by default; Tools > AI Assistants switches it on. The chat starts the Claude Code command line program that
the user installed and signed in to (subscription or own API key, always through Claude Code's own sign-in; Hertzon
never sees or stores credentials) as a child process and talks to it in its stream-json format. Claude Code reaches
Hertzon only through Hertzon's MCP server, which is bound to this window (HERTZON_LINK_PID), and loads the Hertzon
skills from claude-plugin/ of this installation. "Hertzon tools only" (the default) leaves Claude Code no shell and
no file writing: only reading in the project folder, skills, subagents and the Hertzon tools.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Qt, QTimer, Signal
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QScrollArea, QSizePolicy,
                               QToolButton, QVBoxLayout, QWidget)

from . import theme

SETTING = "ai/chat_enabled"
ROOT = Path(__file__).resolve().parents[2]
PLUGIN_DIR = ROOT / "claude-plugin"
SETUP_URL = "https://code.claude.com/docs/en/setup"

# status of a chat, with the colour of its dot
STATUS = {"idle": ("#a5abb6", "ready"), "working": ("#2f6db5", "working"),
          "solving": ("#7d4cb3", "waiting for a Hertzon analysis"), "done": ("#2e9e5b", "finished"),
          "error": ("#c4473a", "stopped with an error")}
SOLVE_TOOLS = {"run_simulation", "get_status", "compute_tuning"}
# "Hertzon tools only": Claude Code's built-in tools that stay; everything else (shell, file writing, web) is off
READ_TOOLS = ["Read", "Glob", "Grep", "Skill", "Agent", "TodoWrite", "ToolSearch"]
ACCESS = [("hertzon", "Hertzon tools only"), ("full", "Full access (your Claude Code settings)")]
MODELS = [("", "Default model"), ("sonnet", "Sonnet"), ("opus", "Opus"), ("haiku", "Haiku")]


def chat_enabled(settings) -> bool:
    return settings.value(SETTING, False, type=bool)


def claude_cli() -> str | None:
    from ..mcp.clients import _claude_cli
    return _claude_cli()


def mcp_config(pid: int) -> dict:
    """Claude Code's MCP configuration: only the Hertzon server, bound to the window with this process id."""
    from ..mcp.clients import server_spec
    s = server_spec()
    env = dict(s["env"])
    env["HERTZON_LINK_PID"] = str(pid)
    return {"mcpServers": {"hertzon": {"command": s["command"], "args": s["args"], "env": env}}}


def claude_args(mcp_file: str, access: str = "hertzon", model: str = "", session: str | None = None,
                system: str = "", plugin_dir: Path | None = PLUGIN_DIR) -> list[str]:
    """Arguments of the claude command for one chat (without the program)."""
    a = ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
         "--include-partial-messages", "--strict-mcp-config", "--mcp-config", mcp_file,
         "--allowedTools", "mcp__hertzon"]
    if access == "hertzon":
        # the project folder may hold a .claude/ or .mcp.json of someone else: only the user's own settings count
        a += ["--tools", ",".join(READ_TOOLS), "--setting-sources", "user"]
    if plugin_dir is not None and (plugin_dir / ".claude-plugin" / "plugin.json").is_file():
        a += ["--plugin-dir", str(plugin_dir)]
    if model:
        a += ["--model", model]
    if session:
        a += ["--resume", session]
    if system:
        a += ["--append-system-prompt", system]
    return a


def tool_label(name: str) -> str:
    return name.split("__", 2)[2] if name.startswith("mcp__") and name.count("__") >= 2 else name


def _short(v, n: int = 70) -> str:
    s = " ".join(str(v).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _args_summary(inp) -> str:
    if not isinstance(inp, dict):
        return ""
    parts = []
    for k in ("description", "name", "setup", "design", "structure", "kind", "path", "file_path", "pattern",
              "skill", "variable"):
        if k in inp and isinstance(inp[k], (str, int, float)):
            parts.append(str(inp[k]))
    return _short(", ".join(parts), 50)


def _result_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return ""


class StreamParser:
    """Turns Claude Code's stream-json lines into chat events:

    ("session", id) · ("text_delta", text) · ("text", full text of a finished block) ·
    ("tool_start", id, label, summary, parent) · ("tool_end", id, ok, summary) ·
    ("result", ok, text, cost_usd) · ("error", text)
    Text of subagents is left out (their tool calls are shown, under the subagent)."""

    def __init__(self):
        self.session: str | None = None
        self.names: dict[str, str] = {}

    def feed(self, msg: dict) -> list[tuple]:
        t = msg.get("type")
        out: list[tuple] = []
        sid = msg.get("session_id")
        if sid and sid != self.session:
            self.session = sid
            out.append(("session", sid))
        parent = msg.get("parent_tool_use_id")
        if t == "stream_event":
            ev = msg.get("event") or {}
            d = ev.get("delta") or {}
            if parent is None and ev.get("type") == "content_block_delta" and d.get("type") == "text_delta":
                out.append(("text_delta", d.get("text", "")))
        elif t == "assistant":
            for b in (msg.get("message") or {}).get("content") or []:
                if b.get("type") == "text" and parent is None:
                    out.append(("text", b.get("text", "")))
                elif b.get("type") == "tool_use":
                    name = b.get("name", "")
                    self.names[b.get("id", "")] = name
                    out.append(("tool_start", b.get("id", ""), tool_label(name), _args_summary(b.get("input")),
                                parent))
        elif t == "user":
            content = (msg.get("message") or {}).get("content")
            for b in content if isinstance(content, list) else []:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    txt = _result_text(b.get("content"))
                    out.append(("tool_end", b.get("tool_use_id", ""), not b.get("is_error"),
                                _short(txt.splitlines()[0] if txt.strip() else "", 60)))
        elif t == "result":
            ok = not msg.get("is_error") and msg.get("subtype", "success") == "success"
            text = msg.get("result") or ""
            if not ok and not text:
                text = "; ".join(str(e) for e in msg.get("errors") or []) or msg.get("subtype", "error")
            out.append(("result", ok, text, msg.get("total_cost_usd")))
        return out


def sign_in_hint(text: str) -> str | None:
    low = text.lower()
    if any(k in low for k in ("/login", "not logged in", "invalid api key", "authentication", "oauth", "log in")):
        return ("Claude Code is not signed in. Open a terminal, run claude once and sign in there (Claude "
                "subscription or your own API key); then send the message again.")
    return None


class ClaudeRunner(QObject):
    """One chat: the claude process, kept running between messages, started again with --resume when needed."""
    event = Signal(tuple)
    stopped = Signal(str)            # the process ended; text = what it wrote on stderr (for errors)

    def __init__(self, parent=None, program: str | None = None, cwd: str | None = None,
                 extra_env: dict | None = None):
        super().__init__(parent)
        self.program = program
        self.cwd = cwd
        self.extra_env = extra_env or {}
        self.args_for = lambda session: []          # set by the panel
        self.parser = StreamParser()
        self.proc: QProcess | None = None
        self._buf = b""
        self._err = b""
        self.turn_open = False

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.state() != QProcess.NotRunning

    def _start(self) -> bool:
        p = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):    # Hertzon itself may run inside a Claude Code shell
            env.remove(k)
        for k, v in self.extra_env.items():
            env.insert(k, v)
        p.setProcessEnvironment(env)
        if self.cwd:
            p.setWorkingDirectory(self.cwd)
        p.readyReadStandardOutput.connect(self._read)
        p.readyReadStandardError.connect(lambda: setattr(self, "_err", self._err + bytes(p.readAllStandardError())))
        p.finished.connect(self._finished)
        self._buf, self._err = b"", b""
        self.proc = p
        p.start(self.program, self.args_for(self.parser.session))
        if not p.waitForStarted(15000):
            self.proc = None
            self.event.emit(("error", f"Claude Code could not be started ({p.errorString()})"))
            return False
        return True

    def send(self, text: str) -> bool:
        if not self.running and not self._start():
            return False
        msg = {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": text}]}}
        self.proc.write((json.dumps(msg) + "\n").encode("utf-8"))
        self.turn_open = True
        return True

    def interrupt(self) -> None:
        """Stop the running answer: ask Claude Code to end the turn, end the process if it does not."""
        if not self.running:
            return
        req = {"type": "control_request", "request_id": f"stop-{time.time_ns()}", "request": {"subtype": "interrupt"}}
        self.proc.write((json.dumps(req) + "\n").encode("utf-8"))
        proc = self.proc
        QTimer.singleShot(4000, lambda: self._kill(proc) if self.turn_open and proc is self.proc else None)

    def _kill(self, proc) -> None:
        if proc.state() != QProcess.NotRunning:
            proc.kill()

    def shutdown(self) -> None:
        if self.running:
            self.proc.closeWriteChannel()
            if not self.proc.waitForFinished(2000):
                self.proc.kill()
                self.proc.waitForFinished(2000)

    def _read(self) -> None:
        self._buf += bytes(self.proc.readAllStandardOutput())
        while b"\n" in self._buf:
            line, self._buf = self._buf.split(b"\n", 1)
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue
            for ev in self.parser.feed(msg):
                if ev[0] == "result":
                    self.turn_open = False
                self.event.emit(ev)

    def _finished(self, *_):
        if self.proc is not None:
            self._buf += bytes(self.proc.readAllStandardOutput()) + b"\n"
            self._read()
        err = self._err.decode("utf-8", "replace").strip()
        was_open = self.turn_open
        self.turn_open = False
        self.proc = None
        self.stopped.emit(err if was_open else "")


# ---------------------------------------------------------------------------------------------------------------
# the dock: chat in the Hertzon look (navy, gold, flat)
# ---------------------------------------------------------------------------------------------------------------
def _dot(color: str, d: int = 9) -> QLabel:
    lab = QLabel()
    lab.setFixedSize(d + 6, d + 6)
    lab.setStyleSheet(f"background:{color}; border-radius:{d // 2}px; margin:3px;")
    return lab


def _label(text: str = "", css: str = "", fmt=Qt.PlainText) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setTextFormat(fmt)
    lab.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
    lab.setOpenExternalLinks(True)
    lab.setStyleSheet(css)
    lab.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
    return lab


class _Input(QPlainTextEdit):
    submit = Signal()

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not e.modifiers() & Qt.ShiftModifier:
            self.submit.emit()
            return
        super().keyPressEvent(e)


class _ToolGroup(QFrame):
    """The Hertzon actions (and other tool calls) between two texts of the agent, grey and foldable."""

    def __init__(self):
        super().__init__()
        self.setObjectName("tools")
        self.setStyleSheet(f"QFrame#tools{{background:{theme.WINDOW};border-radius:8px}} "
                           "QLabel{background:transparent}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(2)
        self.head = QToolButton()
        self.head.setCheckable(True)
        self.head.setChecked(True)
        self.head.setStyleSheet(f"QToolButton{{border:none;color:{theme.MUTED};font-size:12px;text-align:left}}")
        self.head.toggled.connect(self._fold)
        lay.addWidget(self.head)
        self.rows: dict[str, list] = {}
        self.order: list[str] = []
        self._fold(True)

    def _fold(self, open_: bool) -> None:
        for r in self.rows.values():
            r[0].setVisible(open_)
        self._title()

    def _title(self) -> None:
        n = len(self.rows)
        self.head.setText(f"{'▾' if self.head.isChecked() else '▸'} {n} action{'s' if n != 1 else ''}")

    def add(self, tid: str, label: str, summary: str, sub: bool) -> None:
        row = _label("", "font-size:12px", Qt.RichText)
        self.layout().addWidget(row)
        self.rows[tid] = [row, label, summary, sub, None]
        self.order.append(tid)
        row.setVisible(self.head.isChecked())
        self._paint(tid)
        self._title()

    def end(self, tid: str, ok: bool, summary: str) -> None:
        r = self.rows.get(tid)
        if r is None:
            return
        r[4] = ok
        if summary:
            r[2] = summary
        self._paint(tid)

    def _paint(self, tid: str) -> None:
        row, label, summary, sub, ok = self.rows[tid]
        mark = {None: f"<span style='color:{STATUS['working'][0]}'>●</span>",
                True: f"<span style='color:{STATUS['done'][0]}'>✓</span>",
                False: f"<span style='color:{STATUS['error'][0]}'>✗</span>"}[ok]
        esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")  # noqa: E731
        row.setText(f"{'&nbsp;&nbsp;&nbsp;↳ ' if sub else ''}{mark}&nbsp; <span style='font-family:monospace;"
                    f"color:{theme.INK}'>{esc(label)}</span>&nbsp;&nbsp;<span style='color:{theme.MUTED}'>"
                    f"{esc(summary)}</span>")

    def pending_names(self) -> set[str]:
        return {r[1] for r in self.rows.values() if r[4] is None}


class ChatPanel(QWidget):
    """The AI Chat dock: one chat with Claude Code for the project of this window."""
    statusChanged = Signal(str)

    def __init__(self, win, program: str | None = None):
        super().__init__()
        self.win = win
        self.program = program
        self.runner: ClaudeRunner | None = None
        self.status = "idle"
        self.title = "New chat"
        self._text_label: QLabel | None = None
        self._text = ""
        self._group: _ToolGroup | None = None
        self._tool_group: dict[str, _ToolGroup] = {}
        self._render = QTimer(self)
        self._render.setSingleShot(True)
        self._render.setInterval(60)
        self._render.timeout.connect(self._paint_text)
        self._build()

    # ---- layout ---------------------------------------------------------------------------------------------
    def _build(self) -> None:
        self.setObjectName("aichat")
        self.setStyleSheet("QWidget#aichat{background:white}")
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        head = QFrame()
        head.setObjectName("head")
        head.setStyleSheet(f"QFrame#head{{background:white;border-bottom:1px solid {theme.LINE}}}")
        h = QHBoxLayout(head)
        h.setContentsMargins(12, 8, 6, 8)
        self.dot = _dot(STATUS["idle"][0])
        h.addWidget(self.dot)
        tv = QVBoxLayout()
        tv.setSpacing(0)
        self.head_title = _label(self.title, f"color:{theme.INK};font-size:13px;font-weight:600")
        self.head_sub = _label("Claude · ready", f"color:{theme.MUTED}")
        tv.addWidget(self.head_title)
        tv.addWidget(self.head_sub)
        h.addLayout(tv, 1)
        new = QToolButton()
        new.setText("＋")
        new.setToolTip("New chat")
        new.setStyleSheet(f"QToolButton{{border:none;color:{theme.MUTED};font-size:15px;padding:2px 6px}}"
                          f"QToolButton:hover{{background:{theme.LINE};border-radius:4px}}")
        new.clicked.connect(self.new_chat)
        h.addWidget(new)
        v.addWidget(head)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        body.setObjectName("body")
        body.setStyleSheet("QWidget#body{background:white}")
        self.msgs = QVBoxLayout(body)
        self.msgs.setContentsMargins(14, 14, 14, 14)
        self.msgs.setSpacing(12)
        self.msgs.addStretch(1)                  # the newest message sits at the bottom, as in a chat
        self.scroll.setWidget(body)
        self.scroll.verticalScrollBar().rangeChanged.connect(
            lambda _a, b: self.scroll.verticalScrollBar().setValue(b))
        v.addWidget(self.scroll, 1)

        foot = QWidget()
        f = QVBoxLayout(foot)
        f.setContentsMargins(12, 6, 12, 12)
        box = QFrame()
        box.setObjectName("box")
        box.setStyleSheet("QFrame#box{background:white;border:1px solid #cfd4dc;border-radius:10px}")
        bx = QVBoxLayout(box)
        bx.setContentsMargins(10, 8, 8, 8)
        self.input = _Input()
        self.input.setPlaceholderText("Ask Claude about this project …")
        self.input.setFixedHeight(54)
        self.input.setStyleSheet("QPlainTextEdit{border:none;background:transparent;font-size:13px}")
        self.input.setToolTip("Enter sends, Shift+Enter starts a new line")
        self.input.submit.connect(self.send)
        bx.addWidget(self.input)
        r = QHBoxLayout()
        combo_css = (f"QComboBox{{border:1px solid {theme.LINE};border-radius:4px;padding:2px 8px;"
                     f"color:{theme.MUTED};background:white}} QComboBox::drop-down{{border:none;width:0px}}")
        self.access = QComboBox()
        for key, text in ACCESS:
            self.access.addItem(text + "  ▾", key)
        self.access.setStyleSheet(combo_css)
        self.access.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.access.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.access.setToolTip("Hertzon tools only: Claude works only through the Hertzon tools and may read files "
                               "in the project folder (no shell, no file writing).\nFull access: Claude Code "
                               "with your own settings and permissions.\nChanges the next chat.")
        r.addWidget(self.access)
        r.addStretch(1)
        self.model = QComboBox()
        for key, text in MODELS:
            self.model.addItem(text + "  ▾", key)
        self.model.setStyleSheet(combo_css)
        self.model.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.model.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        r.addWidget(self.model)
        self.go = QToolButton()
        self.go.setFixedSize(30, 30)
        self.go.clicked.connect(self._go_clicked)
        r.addWidget(self.go)
        bx.addLayout(r)
        f.addWidget(box)
        v.addWidget(foot)
        s = self.win.settings
        self.access.setCurrentIndex(max(0, self.access.findData(s.value("ai/chat_access", "hertzon"))))
        self.model.setCurrentIndex(max(0, self.model.findData(s.value("ai/chat_model", ""))))
        self.access.currentIndexChanged.connect(lambda: s.setValue("ai/chat_access", self.access.currentData()))
        self.model.currentIndexChanged.connect(lambda: s.setValue("ai/chat_model", self.model.currentData()))
        self._busy_button(False)

    def _busy_button(self, busy: bool) -> None:
        self.go.setText("■" if busy else "↑")
        self.go.setToolTip("Stop" if busy else "Send (Enter)")
        self.go.setStyleSheet(f"QToolButton{{background:{theme.NAVY};color:white;border-radius:15px;"
                              f"font-size:{13 if busy else 16}px;font-weight:700}}")

    def _go_clicked(self) -> None:
        if self.runner is not None and self.runner.turn_open:
            self.runner.interrupt()
        else:
            self.send()

    # ---- status ---------------------------------------------------------------------------------------------
    def set_status(self, st: str, note: str | None = None) -> None:
        self.status = st
        color, text = STATUS[st]
        self.dot.setStyleSheet(f"background:{color}; border-radius:4px; margin:3px;")
        self.head_sub.setText(f"Claude · {note or text}")
        self._busy_button(st in ("working", "solving"))
        self.statusChanged.emit(st)

    def seen(self) -> None:
        """The user looked at the chat: a finished chat goes back to ready."""
        if self.status == "done":
            self.set_status("idle")

    # ---- messages -------------------------------------------------------------------------------------------
    def _add(self, w, align=None) -> None:
        if align is not None:
            row = QHBoxLayout()
            row.addStretch(1)
            row.addWidget(w)
            self.msgs.addLayout(row)
        else:
            self.msgs.addWidget(w)

    def _user_bubble(self, text: str) -> None:
        lab = _label(text, f"background:{theme.GOLD_BG};color:{theme.INK};border-radius:10px;padding:8px 11px;"
                           "font-size:13px")
        lab.setMaximumWidth(340)
        longest = max((lab.fontMetrics().horizontalAdvance(t) for t in text.splitlines() or [""]), default=0)
        lab.setMinimumWidth(min(340, longest + 30))      # short messages one line, long ones wrap at 340
        self._add(lab, align=Qt.AlignRight)

    def note(self, text: str, color: str | None = None) -> None:
        self._close_text()
        self._group = None
        self._add(_label(text, f"color:{color or theme.MUTED};font-size:12px"))

    def _close_text(self) -> None:
        if self._text_label is not None:
            self._paint_text()
        self._text_label, self._text = None, ""

    def _paint_text(self) -> None:
        if self._text_label is not None:
            self._text_label.setText(self._text)

    def _on_event(self, ev: tuple) -> None:
        kind = ev[0]
        if kind == "text_delta":
            if self._text_label is None:
                self._group = None
                self._text_label = _label("", f"color:{theme.INK};font-size:13px", Qt.MarkdownText)
                self._add(self._text_label)
            self._text += ev[1]
            if not self._render.isActive():
                self._render.start()
        elif kind == "text":
            if self._text_label is None:
                self._group = None
                self._text_label = _label("", f"color:{theme.INK};font-size:13px", Qt.MarkdownText)
                self._add(self._text_label)
            self._text = ev[1]
            self._close_text()
        elif kind == "tool_start":
            _, tid, label, summary, parent = ev
            self._close_text()
            grp = self._tool_group.get(parent) if parent else None
            if grp is None:
                if self._group is None:
                    self._group = _ToolGroup()
                    self._add(self._group)
                grp = self._group
            grp.add(tid, ("Subagent" if label == "Agent" else label), summary, parent is not None)
            self._tool_group[tid] = grp
            self._update_running()
        elif kind == "tool_end":
            grp = self._tool_group.get(ev[1])
            if grp is not None:
                grp.end(ev[1], ev[2], ev[3])
            self._update_running()
        elif kind == "result":
            _, ok, text, cost = ev
            self._close_text()
            self._group = None
            if not ok:
                self.note(sign_in_hint(text) or f"Claude stopped: {text}", STATUS["error"][0])
                self.set_status("error")
            else:
                vis = self.isVisible() and self.window().isActiveWindow()
                self.set_status("idle" if vis else "done")
                if not vis:
                    self.win.msgs.add("info", f"AI Chat: Claude finished \"{self.title}\"")
        elif kind == "error":
            self.note(ev[1], STATUS["error"][0])
            self.set_status("error")

    def _update_running(self) -> None:
        pending = set()
        for g in set(self._tool_group.values()):
            pending |= g.pending_names()
        self.set_status("solving" if pending & SOLVE_TOOLS else "working")

    def _stopped(self, err: str) -> None:
        if err:
            self.note(sign_in_hint(err) or f"Claude Code ended: {_short(err, 300)}", STATUS["error"][0])
            self.set_status("error")
        elif self.status in ("working", "solving"):
            self.note("Stopped.")
            self.set_status("idle")

    # ---- sending --------------------------------------------------------------------------------------------
    def _project_dir(self) -> str:
        p = getattr(getattr(self.win.doc, "project", None), "path", None)
        if p and Path(p).parent.is_dir():
            return str(Path(p).parent)
        return str(Path.home())

    def _system_prompt(self) -> str:
        proj = getattr(self.win.doc, "project", None)
        path = getattr(proj, "path", None) or "not saved yet"
        design = getattr(self.win.doc, "design_name", "")
        return ("You are the AI chat inside the Hertzon window (Hertzon is an open-source electromagnetic design "
                "suite). Work on the project open in this window through the hertzon MCP tools: every change "
                "appears in the window and can be undone with Ctrl+Z, analyses run in its solve queue. "
                f"Project file: {path}; active design: {design}. Answer in the language the user writes in.")

    def _make_runner(self) -> ClaudeRunner | None:
        program = self.program or claude_cli()
        if not program:
            self.note(f"Claude Code was not found. Install it ({SETUP_URL}), run claude once in a terminal and "
                      "sign in there, then send the message again.", STATUS["error"][0])
            self.set_status("error")
            return None
        d = Path(os.environ.get("HERTZON_HOME") or (Path.home() / ".hertzon")) / "ai"
        d.mkdir(parents=True, exist_ok=True)
        cfg = d / f"mcp-{os.getpid()}.json"
        cfg.write_text(json.dumps(mcp_config(os.getpid()), indent=1), encoding="utf-8")
        r = ClaudeRunner(self, program, self._project_dir())
        access, model, system = self.access.currentData(), self.model.currentData(), self._system_prompt()
        r.args_for = lambda session: claude_args(str(cfg), access, model, session, system)
        r.event.connect(self._on_event)
        r.stopped.connect(self._stopped)
        return r

    def send(self) -> None:
        text = self.input.toPlainText().strip()
        if not text or (self.runner is not None and self.runner.turn_open):
            return
        link = getattr(self.win, "ai_link", None)
        if link is not None and not link.running and not link.start(auto_register=False):
            self.note("The link to this window could not be started (see the Message Manager).", STATUS["error"][0])
            return
        if self.runner is None:
            self.runner = self._make_runner()
            if self.runner is None:
                return
            self.title = _short(text, 40)
            self.head_title.setText(self.title)
        self.input.clear()
        self._close_text()
        self._group = None
        self._user_bubble(text)
        self.set_status("working")
        if not self.runner.send(text):
            self.set_status("error")

    def new_chat(self) -> None:
        self.shutdown()
        self.runner = None
        self._close_text()
        self._group = None
        self._tool_group.clear()
        while self.msgs.count() > 1:
            it = self.msgs.takeAt(1)
            if it.widget() is not None:
                it.widget().deleteLater()
            elif it.layout() is not None:
                lay = it.layout()
                while lay.count():
                    w = lay.takeAt(0).widget()
                    if w is not None:
                        w.deleteLater()
        self.title = "New chat"
        self.head_title.setText(self.title)
        self.set_status("idle")

    def shutdown(self) -> None:
        if self.runner is not None:
            self.runner.shutdown()
