"""View > AI Chat (experimental): a chat with an AI agent docked in the Hertzon window.

Off by default; the AI Chat button (Desktop ribbon), View > AI Chat or Tools > AI Assistants switch it on. The chat starts the Claude Code command line program that
the user installed and signed in to (subscription or own API key, always through Claude Code's own sign-in; Hertzon
never sees or stores credentials) as a child process and talks to it in its stream-json format. Claude Code reaches
Hertzon only through Hertzon's MCP server, which is bound to this window (HERTZON_LINK_PID), and loads the Hertzon
skills from claude-plugin/ of this installation. "Hertzon tools only" (the default) leaves Claude Code no shell and
no file writing: only reading in the project folder, skills, subagents and the Hertzon tools.
"""
from __future__ import annotations

import base64
import gzip
import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QInputDialog, QLabel, QMenu, QMessageBox,
                               QPlainTextEdit, QProgressBar, QScrollArea, QSizePolicy, QSpacerItem, QStackedWidget, QToolButton, QVBoxLayout,
                               QWidget)

from . import theme
from .chat_text import ChatText

SETTING = "ai/chat_enabled"
ROOT = Path(__file__).resolve().parents[2]
PLUGIN_DIR = ROOT / "claude-plugin"
SETUP_URL = "https://code.claude.com/docs/en/setup"
ACTIONS = {"sign_in": "Sign in…", "install": "Install and sign in…",
           "local_setup": "Set up local AI…"}      # buttons under a note

# status of a chat, with the colour of its dot
STATUS = {"idle": ("#a5abb6", "ready"), "working": ("#2f6db5", "working"),
          "solving": ("#7d4cb3", "waiting for a Hertzon analysis"), "done": ("#2e9e5b", "finished"),
          "error": ("#c4473a", "stopped with an error"), "waiting": ("#d9822b", "waiting for you")}
LOCAL_INTRO = ("Local AI runs an open language model on this computer: no account, no cost per message, and nothing "
               "leaves the computer. Hertzon downloads what it needs (7 to 37 GB) and sets it up.")
SOLVE_TOOLS = {"run_simulation", "get_status", "compute_tuning"}
# "Hertzon tools only": Claude Code's built-in tools that stay; everything else (shell, file writing, web) is off
READ_TOOLS = ["Read", "Glob", "Grep", "Skill", "Agent", "TodoWrite", "ToolSearch"]
ACCESS = [("hertzon", "Hertzon tools only"), ("full", "Full access")]
# Claude models of a new chat: the aliases follow the newest model of a family, the versions stay fixed.
# "Other model …" takes any model name that Claude Code accepts (newer models, opus[1m] ...).
MODELS = [("", "Default model"), ("opus", "Opus (newest)"), ("sonnet", "Sonnet (newest)"),
          ("haiku", "Haiku (newest)"), ("claude-fable-5-2", "Fable 5.2"), ("claude-opus-5-6", "Opus 5.6"),
          ("claude-opus-5-5", "Opus 5.5"), ("claude-opus-5", "Opus 5"), ("claude-sonnet-5-6", "Sonnet 5.6"),
          ("claude-sonnet-5-5", "Sonnet 5.5"), ("claude-haiku-5-5", "Haiku 5.5")]
OTHER_MODEL = "__other__"         # the entry "Other model …" (never passed to Claude Code)
CUSTOM_MODELS = "ai/chat_custom_models"


def model_label(key: str) -> str:
    """The name of a model in the chat: its title in MODELS, else the name typed under "Other model …"."""
    return dict(MODELS).get(key, key)


DEFAULT_MODEL_SEEN = "ai/chat_default_model"      # the model Claude Code took for the last chat without --model


def model_title(name: str) -> str:
    """A short name for a model id as Claude Code reports it: claude-opus-5-5 -> Opus 5.5, opus -> Opus."""
    if not name:
        return ""
    if name in dict(MODELS) and name not in ("opus", "sonnet", "haiku"):
        return dict(MODELS)[name]
    m = re.fullmatch(r"(?:claude-)?(fable|opus|sonnet|haiku)(?:-(\d+)(?:-(\d{1,2}))?)?(?:-\d{8})?(\[1m\])?", name)
    if not m:
        return name
    fam, major, minor, big = m.groups()
    ver = f" {major}" + (f".{minor}" if minor else "") if major else ""
    return f"{fam.capitalize()}{ver}{' (1M)' if big else ''}"


def chat_enabled(settings) -> bool:
    return settings.value(SETTING, False, type=bool)


WARNING = ("The AI chat is highly experimental. It has hardly been tried with real agents yet: it may behave "
           "unexpectedly, stop in the middle of a task or change your project in ways you did not intend (Ctrl+Z "
           "undoes changes to the model). Analyses it starts run on this computer or your cloud account, and the "
           "conversation uses the plan or API credits of the agent you chat with (Claude, Gemini, Codex ...).\n\n"
           "Do you still want to try it?")


def confirm_enable(parent) -> bool:
    """Switching the chat on asks once more: it is highly experimental."""
    head, rest = WARNING.split(". ", 1)
    box = QMessageBox(QMessageBox.Warning, "AI Chat (highly experimental)", f"<b>{head}.</b>", QMessageBox.NoButton,
                      parent)
    box.setInformativeText(rest)
    grid = box.layout()             # a message box sizes itself to its text: a spacer keeps it readable
    grid.addItem(QSpacerItem(460, 0, QSizePolicy.Minimum, QSizePolicy.Expanding), grid.rowCount(), 0, 1,
                 grid.columnCount())
    yes = box.addButton("Try it", QMessageBox.AcceptRole)
    no = box.addButton("Cancel", QMessageBox.RejectRole)
    box.setDefaultButton(no)
    box.exec()
    return box.clickedButton() is yes


def warned(settings, parent) -> bool:
    """The warning once per user: when the chat is switched on, or at the first message if it is already on."""
    if settings.value("ai/chat_warned", False, type=bool):
        return True
    if confirm_enable(parent):
        settings.setValue("ai/chat_warned", True)
        return True
    return False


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


def has_plugin(plugin_dir: Path | None) -> bool:
    return plugin_dir is not None and (plugin_dir / ".claude-plugin" / "plugin.json").is_file()


def claude_args(mcp_file: str, access: str = "hertzon", model: str = "", session: str | None = None,
                system: str = "", plugin_dir: Path | None = PLUGIN_DIR) -> list[str]:
    """Arguments of the claude command for one chat (without the program)."""
    a = ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
         "--include-partial-messages", "--strict-mcp-config", "--mcp-config", mcp_file,
         "--allowedTools", "mcp__hertzon"]
    if access == "hertzon":
        # the project folder may hold a .claude/ or .mcp.json of someone else: only the user's own settings count
        a += ["--tools", ",".join(READ_TOOLS), "--setting-sources", "user"]
    if has_plugin(plugin_dir):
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
    for k in ("description", "name", "key", "setup", "design", "structure", "kind", "path", "file_path", "pattern",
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
    ("result", ok, text, cost_usd) · ("error", text) ·
    ("progress", state, done, total): Local AI, "loading" (bytes; 0, 0 = not known), "reading" or "" (over)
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
        if t == "system" and msg.get("subtype") == "init" and msg.get("model"):
            out.append(("model", str(msg["model"])))
        if t == "system" and msg.get("subtype") == "local_progress":
            out.append(("progress", str(msg.get("state") or ""), float(msg.get("done") or 0),
                        float(msg.get("total") or 0)))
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
                    first = txt.strip().splitlines()[0].strip() if txt.strip() else ""
                    if first.startswith(("{", "[")):         # JSON: its first line says nothing, the
                        first = ""                           # arguments of the call stay beside its name
                    out.append(("tool_end", b.get("tool_use_id", ""), not b.get("is_error"), _short(first, 60)))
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
        return ("Claude Code is not signed in yet. Click Sign in: a terminal opens with Claude Code, sign in there "
                "(Claude subscription or your own API key), close it and send the message again.")
    return None


class ClaudeRunner(QObject):
    """One chat: the claude process, kept running between messages, started again with --resume when needed."""
    event = Signal(tuple)
    stopped = Signal(str)            # the process ended; text = what it wrote on stderr (for errors)

    def __init__(self, parent=None, program: str | None = None, cwd: str | None = None,
                 extra_env: dict | None = None, name: str = "Claude Code"):
        super().__init__(parent)
        self.name = name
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
        if os.name != "nt":                     # node for npm's claude, git, ... (apps get a short PATH)
            from ..mcp.clients import program_path
            env.insert("PATH", program_path())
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
        from .ai_agents import command                     # npm's claude.cmd needs cmd.exe
        p.start(*command(self.program, self.args_for(self.parser.session)))
        if not p.waitForStarted(15000):
            self.proc = None
            self.event.emit(("error", f"{self.name} could not be started ({p.errorString()})"))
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
# the chats of a project: <project>.hzai next to the .hzn
# ---------------------------------------------------------------------------------------------------------------
FILE_FORMAT = "hertzon-ai-chats"
_SAFE_ID = re.compile(r"[A-Za-z0-9_-]{6,80}")


def chat_file(project_path) -> Path | None:
    """The chat file of a project: Antenna.hzn -> Antenna.hzai (None for an unsaved project)."""
    return Path(project_path).with_suffix(".hzai") if project_path else None


def save_chats(path: Path, chats: list[dict]) -> None:
    """Write the chat file atomically (a temporary file next to it, then replaced), so a crash never leaves half
    a file."""
    data = {"format": FILE_FORMAT, "version": 1, "agents": {}}
    for c in chats:
        data["agents"].setdefault(c.get("agent", "claude"), {"chats": []})["chats"].append(c)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def load_chats(path: Path | None) -> list[dict]:
    """The chats in a chat file, oldest first; a missing or damaged file gives none."""
    if path is None or not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict) or data.get("format") != FILE_FORMAT:
        return []
    out = []
    for agent, a in (data.get("agents") or {}).items():
        for c in (a or {}).get("chats") or []:
            if isinstance(c, dict) and isinstance(c.get("id"), str) and _SAFE_ID.fullmatch(c["id"]):
                c["agent"] = agent
                if c.get("session") and not _SAFE_ID.fullmatch(str(c["session"])):
                    c["session"] = None
                out.append(c)
    return sorted(out, key=lambda c: c.get("created", ""))


# Claude Code keeps the conversation of a session in <config>/projects/<folder>/<session>.jsonl. The chat file
# holds a compressed copy, so a chat goes on after the project moved to another folder or computer.
def claude_config_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude"))


def transcript_path(cwd: str, session: str) -> Path:
    return claude_config_dir() / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(cwd)) / f"{session}.jsonl"


def find_transcript(cwd: str, session: str) -> Path | None:
    if not session or not _SAFE_ID.fullmatch(session):
        return None
    p = transcript_path(cwd, session)
    if p.is_file():
        return p
    return next(iter(sorted((claude_config_dir() / "projects").glob(f"*/{session}.jsonl"))), None)


def pack(data: bytes) -> str:
    return base64.b64encode(gzip.compress(data, 6)).decode("ascii")


def unpack(text: str) -> bytes:
    return gzip.decompress(base64.b64decode(text))


def restore_transcript(cwd: str, session: str, packed: str) -> bool:
    """Put the conversation where Claude Code looks for it before --resume; True if it is there."""
    if not session or not _SAFE_ID.fullmatch(session):
        return False
    target = transcript_path(cwd, session)
    if target.is_file():
        return True
    src = find_transcript(cwd, session)
    try:
        data = src.read_bytes() if src is not None else (unpack(packed) if packed else None)
    except (OSError, ValueError, EOFError):
        data = None
    if not data:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return True


def handover(log: list[dict], title: str, agent_title: str, full: bool) -> str:
    """The earlier chat for another agent ("Continue with"): the whole chat (shortened from the start when it is
    long) or a short version (the user's messages, the actions and the last answer)."""
    head = (f"[Hertzon] This chat continues the chat \"{title}\" with {agent_title} about this project. "
            + ("Here it is" if full else "Here is a short version of it") + "; go on from there.\n\n")
    lines: list[str] = []
    if full:
        for it in log:
            t = it.get("t")
            if t == "user":
                lines.append(f"User: {it.get('text', '')}")
            elif t == "text":
                lines.append(f"{agent_title}: {it.get('text', '')}")
            elif t == "tools":
                lines.append("Actions: " + ", ".join(f"{c.get('label', '')} ({c.get('summary', '')})"
                                                    for c in it.get("calls") or []))
        body = "\n\n".join(lines)
        limit = 40000
        if len(body) > limit:
            body = "[... the beginning is left out ...]\n" + body[-limit:]
    else:
        users = [_short(it.get("text", ""), 300) for it in log if it.get("t") == "user"]
        acts = []
        for it in log:
            for c in (it.get("calls") or []) if it.get("t") == "tools" else []:
                if c.get("label") and c["label"] not in acts:
                    acts.append(c["label"])
        last = next((it.get("text", "") for it in reversed(log) if it.get("t") == "text"), "")
        body = ("The user asked:\n" + "\n".join(f"- {u}" for u in users)
                + (f"\n\nActions used: {', '.join(acts)}" if acts else "")
                + (f"\n\nLast answer of {agent_title}:\n{last[-2000:]}" if last else ""))
    return head + body


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------------------------------------------
# the dock: chat in the Hertzon look (navy, gold, flat)
# ---------------------------------------------------------------------------------------------------------------
def _dot(color: str, d: int = 9) -> QLabel:
    lab = QLabel()
    lab.setFixedSize(d + 6, d + 6)
    lab.setStyleSheet(theme.css(f"background:{color}; border-radius:{d // 2}px; margin:3px;"))
    return lab


def dot_icon(color: str, d: int = 10) -> QIcon:
    pm = QPixmap(d + 4, d + 4)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(Qt.NoPen)
    p.drawEllipse(2, 2, d, d)
    p.end()
    return QIcon(pm)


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
        self.setStyleSheet(theme.css(f"QFrame#tools{{background:{theme.WINDOW};border-radius:8px}} "
                           "QLabel{background:transparent}"))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(2)
        self.head = QToolButton()
        self.head.setCheckable(True)
        self.head.setChecked(True)
        self.head.setStyleSheet(theme.css(f"QToolButton{{border:none;color:{theme.MUTED};"
                                          "font-size:12px;text-align:left}"))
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

    def add(self, tid: str, label: str, summary: str, sub: bool, ok=None) -> None:
        row = QLabel()
        row.setWordWrap(True)
        row.setTextFormat(Qt.RichText)
        row.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row.setStyleSheet("font-size:12px")
        row.setMinimumWidth(40)
        self.layout().addWidget(row)
        self.rows[tid] = [row, label, summary, sub, ok]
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
        mark = {None: theme.css(f"<span style='color:{STATUS['working'][0]}'>●</span>"),
                True: theme.css(f"<span style='color:{STATUS['done'][0]}'>✓</span>"),
                False: theme.css(f"<span style='color:{STATUS['error'][0]}'>✗</span>"),
                "stopped": theme.css(f"<span style='color:{STATUS['idle'][0]}'>–</span>")}[ok]
        # a break (zero width) every 12 characters: a label is never narrower than its longest word
        esc = lambda s: re.sub(r"(\S{12})(?=\S)", "\\1\u200b", s).replace(  # noqa: E731
            "&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        row.setText(theme.css(f"{'&nbsp;&nbsp;&nbsp;↳ ' if sub else ''}{mark}&nbsp; <span style='font-family:monospace;"
                    f"color:{theme.INK}'>{esc(label)}</span>&nbsp;&nbsp;<span style='color:{theme.MUTED}'>"
                    f"{esc(summary)}</span>"))

    def pending_names(self) -> set[str]:
        return {r[1] for r in self.rows.values() if r[4] is None}


class _Progress(QWidget):
    """A line of text with a bar: with a value where one is measured, otherwise a moving one."""

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)
        self.label = ChatText("", f"color:{theme.MUTED};font-size:12px")
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(10)
        self.bar.setMinimumWidth(40)
        lay.addWidget(self.label)
        lay.addWidget(self.bar)

    def show_state(self, text: str, done: float, total: float) -> None:
        known = 0 < done <= total
        self.label.setText(f"{text}: {done / 1e9:.1f} of {total / 1e9:.1f} GB" if known else f"{text} …")
        self.bar.setRange(0, 1000 if known else 0)
        if known:
            self.bar.setValue(int(1000 * done / total))


class ChatView(QScrollArea):
    """The messages of one chat."""

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)      # everything in it wraps
        self._bubbles: list[ChatText] = []
        body = QWidget()
        body.setObjectName("body")
        body.setStyleSheet(theme.css("QWidget#body{background:white}"))
        self.msgs = QVBoxLayout(body)
        self.msgs.setContentsMargins(14, 14, 14, 14)
        self.msgs.setSpacing(12)
        self.msgs.addStretch(1)                  # the newest message sits at the bottom, as in a chat
        self.setWidget(body)
        self.verticalScrollBar().rangeChanged.connect(lambda _a, b: self.verticalScrollBar().setValue(b))
        self._text_label: ChatText | None = None
        self._text = ""
        self.on_action = None                     # the button of a note (sign in, install) calls this
        self._progress: _Progress | None = None
        self._group: _ToolGroup | None = None
        self.tool_group: dict[str, _ToolGroup] = {}
        self._render = QTimer(self)
        self._render.setSingleShot(True)
        self._render.setInterval(60)
        self._render.timeout.connect(self._paint_text)

    def _add(self, w, align=None) -> None:
        if align is not None:
            row = QHBoxLayout()
            row.addStretch(1)
            row.addWidget(w)
            self.msgs.addLayout(row)
        else:
            self.msgs.addWidget(w)

    def user(self, text: str) -> None:
        self.close_text()
        self._group = None
        lab = ChatText(text, f"background:{theme.GOLD_BG};color:{theme.INK};border-radius:10px;font-size:13px", margin=9)
        lab.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._bubbles.append(lab)
        self._fit_bubble(lab)
        self._add(lab, align=Qt.AlignRight)

    def _fit_bubble(self, lab: ChatText) -> None:
        """Short messages in one line, long ones wrap at 85 % of the chat."""
        lab.setFixedWidth(max(40, min(lab.natural_width(), int(0.85 * (self.viewport().width() - 28)))))

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        for lab in self._bubbles:
            self._fit_bubble(lab)

    def note(self, text: str, color: str | None = None, action: str | None = None) -> None:
        self.close_text()
        self._group = None
        lab = ChatText(text, f"color:{color or theme.MUTED};font-size:12px")
        if not action or action not in ACTIONS or self.on_action is None:
            self._add(lab)
            return
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        v.addWidget(lab)
        b = QToolButton()
        b.setText(ACTIONS[action])
        b.setStyleSheet(theme.css(f"QToolButton{{border:1px solid {theme.LINE};border-radius:4px;padding:4px 12px;"
                        f"background:{theme.NAVY};color:white}}"))
        b.clicked.connect(lambda _=False: self.on_action(action))
        row = QHBoxLayout()
        row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        self._add(box)

    def close_text(self) -> None:
        if self._text_label is not None:
            self._paint_text()
        self._text_label, self._text = None, ""

    def _paint_text(self) -> None:
        if self._text_label is not None:
            self._text_label.setText(self._text)

    def _open_text(self) -> None:
        if self._text_label is None:
            self._group = None
            self._text_label = ChatText("", f"color:{theme.INK};font-size:13px", markdown=True)
            self._add(self._text_label)

    def text_delta(self, t: str) -> None:
        self._open_text()
        self._text += t
        if not self._render.isActive():
            self._render.start()

    def text(self, t: str) -> None:
        self._open_text()
        self._text = t
        self.close_text()

    def tool_start(self, tid: str, label: str, summary: str, parent, ok=None) -> None:
        self.close_text()
        grp = self.tool_group.get(parent) if parent else None
        if grp is None:
            if self._group is None:
                self._group = _ToolGroup()
                self._add(self._group)
            grp = self._group
        grp.add(tid, ("Subagent" if label == "Agent" else label), summary, parent is not None, ok)
        self.tool_group[tid] = grp

    def tool_end(self, tid: str, ok: bool, summary: str) -> None:
        grp = self.tool_group.get(tid)
        if grp is not None:
            grp.end(tid, ok, summary)

    def progress(self, text: str, done: float = 0, total: float = 0) -> None:
        """What the agent does before it can answer, as the last line of the chat; no text = over."""
        if not text:
            if self._progress is not None:
                self.msgs.removeWidget(self._progress)
                self._progress.hide()
                self._progress.deleteLater()
                self._progress = None
            return
        if self._progress is None:
            self.close_text()
            self._progress = _Progress()
            self._add(self._progress)
        self._progress.show_state(text, done, total)

    def end_turn(self) -> None:
        self.close_text()
        self._group = None

    def permission(self, title: str, options: list[dict], answer) -> None:
        """The agent asks before it uses a tool: a card with its choices (orange, as the dot of a waiting chat)."""
        self.close_text()
        self._group = None
        card = QFrame()
        card.setObjectName("perm")
        card.setStyleSheet(theme.css(f"QFrame#perm{{background:white;border:1px solid {STATUS['waiting'][0]};"
                           "border-left:4px solid " + STATUS["waiting"][0] + ";border-radius:8px}"
                           "QLabel{background:transparent}"))
        v = QVBoxLayout(card)
        v.setContentsMargins(10, 8, 10, 8)
        v.addWidget(ChatText(f"The agent wants to use: {title}", f"color:{theme.INK};font-size:12px;font-weight:600",
                             shorten=False))          # what the user allows is shown in full
        names = [str(o.get("name") or o.get("optionId") or "?") for o in options]
        row = QHBoxLayout() if sum(map(len, names)) < 32 else QVBoxLayout()       # long choices one below the other
        buttons = []

        def pick(oid, name):
            for b in buttons:
                b.setEnabled(False)
            done.setText(f"→ {name}")
            done.show()
            answer(oid, name)
        for o in options or [{"optionId": None, "name": "Cancel", "kind": "reject_once"}]:
            b = QToolButton()
            name = str(o.get("name") or o.get("optionId") or "?")
            b.setText(_short(name, 36))
            b.setToolTip(name)
            b.setMinimumWidth(40)                    # narrower than its text if the chat is
            allow = str(o.get("kind", "")).startswith("allow")
            b.setStyleSheet(theme.css(f"QToolButton{{border:1px solid {theme.LINE};border-radius:4px;padding:3px 10px;"
                            f"background:{theme.NAVY if allow else 'white'};color:{'white' if allow else theme.INK}}}"
                            "QToolButton:disabled{background:#eef0f3;color:#9aa0aa}"))
            b.clicked.connect(lambda _=False, o=o: pick(o.get("optionId"), o.get("name") or ""))
            buttons.append(b)
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        done = ChatText("", f"color:{theme.MUTED};font-size:12px")
        done.hide()
        v.addWidget(done)
        self._add(card)

    def pending(self) -> set[str]:
        out: set[str] = set()
        for g in set(self.tool_group.values()):
            out |= g.pending_names()
        return out

    def replay(self, log: list[dict]) -> None:
        """Show a chat read from the chat file."""
        for it in log:
            t = it.get("t")
            if t == "user":
                self.user(it.get("text", ""))
            elif t == "text":
                self.text(it.get("text", ""))
            elif t == "note":
                self.note(it.get("text", ""), it.get("color"), it.get("action"))
            elif t == "tools":
                self.close_text()
                self._group = None
                for c in it.get("calls") or []:
                    ok = c.get("ok")
                    self.tool_start(c.get("id", ""), c.get("label", ""), c.get("summary", ""), c.get("parent"),
                                    "stopped" if ok is None else bool(ok))
                self._group = None
        self.end_turn()


class Chat(QObject):
    """One chat with an agent: what was said (the log, saved in the chat file), its view and its process."""
    changed = Signal(object)          # status or title changed
    finished = Signal(object)         # an answer is complete (save the chat file)

    def __init__(self, panel: "ChatPanel", data: dict | None = None):
        super().__init__(panel)
        self.panel = panel
        d = data or {}
        self.id = d.get("id") or uuid.uuid4().hex
        self.agent = d.get("agent") or panel.agent_key()
        self.title = d.get("title") or "New chat"
        self.created = d.get("created") or _now()
        self.updated = d.get("updated") or self.created
        self.access = d.get("access") or panel.access.currentData()
        self.model = d.get("model") if "model" in d else panel.chosen_model()
        self.session = d.get("session") or None
        self.transcript = d.get("transcript") or ""
        self.log: list[dict] = list(d.get("log") or [])
        st = d.get("status", "idle")
        self.status = st if st in ("idle", "done", "error") else "idle"     # no process runs after loading
        self.cost = float(d.get("cost_usd") or 0.0)
        self.asked_setup = False           # the hint to set up Local AI was shown
        self.handover = d.get("handover") or ""      # the earlier chat of another agent, sent with the 1st message
        self.runner = None                 # ClaudeRunner or ai_agents.AcpRunner
        self.view = ChatView()
        self.view.on_action = panel.note_action
        self._calls: dict[str, dict] = {}
        self._tools: dict | None = None
        self.phase = ""                    # what Local AI does before it answers (for the head)
        if self.log:
            self.view.replay(self.log)
            for it in self.log:
                for c in it.get("calls") or [] if it.get("t") == "tools" else []:
                    if c.get("ok") is None:
                        c["ok"] = False

    @property
    def busy(self) -> bool:
        return self.runner is not None and self.runner.turn_open

    def to_dict(self) -> dict:
        return {"id": self.id, "agent": self.agent, "title": self.title, "created": self.created,
                "updated": self.updated, "status": self.status if self.status in ("idle", "done", "error")
                else "idle", "access": self.access, "model": self.model, "session": self.session,
                "cost_usd": round(self.cost, 4), "log": self.log, "transcript": self.transcript,
                **({"handover": self.handover} if self.handover else {})}

    def set_status(self, st: str) -> None:
        if st != self.status:
            self.status = st
            self.changed.emit(self)

    def rename(self, title: str) -> None:
        self.title = title
        self.changed.emit(self)

    # ---- what happens ---------------------------------------------------------------------------------------
    def note(self, text: str, color: str | None = None, action: str | None = None) -> None:
        self._tools = None
        self.log.append({"t": "note", "text": text, **({"color": color} if color else {}),
                         **({"action": action} if action else {})})
        self.view.note(text, color, action)

    def send(self, text: str, runner_factory) -> bool:
        if self.busy:
            return False
        if self.runner is None:
            self.runner = runner_factory(self)
            if self.runner is None:
                return False
        if not self.log:
            self.title = _short(text, 40)
        self._tools = None
        self.log.append({"t": "user", "text": text})
        self.view.user(text)
        self.set_status("working")
        self.changed.emit(self)
        if self.handover:
            text, self.handover = self.handover + "\n\n---\n\n" + text, ""
        if not self.runner.send(text):
            self.set_status("error")
            return False
        return True

    def _progress(self, state: str = "", done: float = 0, total: float = 0) -> None:
        """Local AI: the model is loaded or reads. Not kept in the chat file."""
        if not state and not self.phase:
            return
        from ..localai import runtime
        m = runtime.model(self.model)
        name = m.title if m else self.model or "the model"
        self.view.progress({"loading": f"Loading {name} into memory", "reading": "Reading the conversation"}
                           .get(state, ""), done, total)
        phase = {"loading": "loading", "reading": "reading"}.get(state, "")
        if phase != self.phase:
            self.phase = phase
            self.changed.emit(self)

    def on_event(self, ev: tuple) -> None:
        kind = ev[0]
        v = self.view
        if kind == "progress":
            self._progress(*ev[1:])
            return
        if kind not in ("session", "model"):
            self._progress()
        if kind == "session":
            self.session = ev[1]
        elif kind == "model":
            if not self.model and self.agent == "claude":
                self.panel.default_model_seen(ev[1])
        elif kind == "text_delta":
            v.text_delta(ev[1])
        elif kind == "text":
            self._tools = None
            self.log.append({"t": "text", "text": ev[1]})
            v.text(ev[1])
        elif kind == "tool_start":
            _, tid, label, summary, parent = ev
            call = {"id": tid, "label": label, "summary": summary, "ok": None}
            if parent:
                call["parent"] = parent
            grp = self._calls.get(parent, {}).get("_group") if parent else None
            if grp is None:
                if self._tools is None:
                    self._tools = {"t": "tools", "calls": []}
                    self.log.append(self._tools)
                grp = self._tools
            grp["calls"].append(call)
            self._calls[tid] = dict(call=call, _group=grp)
            v.tool_start(tid, label, summary, parent)
            self._running()
        elif kind == "tool_end":
            c = self._calls.get(ev[1])
            if c is not None:
                c["call"]["ok"] = bool(ev[2])
                if ev[3]:
                    c["call"]["summary"] = ev[3]
            v.tool_end(ev[1], ev[2], ev[3])
            self._running()
        elif kind == "result":
            _, ok, text, cost = ev
            v.end_turn()
            self._tools = None
            if isinstance(cost, (int, float)):
                self.cost = float(cost)
            self.updated = _now()
            if not ok:
                hint = sign_in_hint(text) if self.agent == "claude" else None
                self.note(hint or f"{self.agent_short} stopped: {text}", STATUS["error"][0], "sign_in" if hint else None)
                self.set_status("error")
            else:
                self.set_status("idle" if self.panel.watching(self) else "done")
            self._keep_transcript()
            self.finished.emit(self)
        elif kind == "error":
            self.note(ev[1], STATUS["error"][0])
            self.set_status("error")
        elif kind == "permission":
            self._permission(*ev[1:])

    @property
    def agent_title(self) -> str:
        from .ai_agents import agent
        return agent(self.agent).title

    @property
    def agent_short(self) -> str:
        from .ai_agents import agent
        return agent(self.agent).short

    def _permission(self, rid, title: str, options: list[dict], tool: dict) -> None:
        """An ACP agent asks before a tool call. "Hertzon tools only": the Hertzon tools and reading are allowed,
        everything else (shell, writing files, web) is refused without asking; full access asks the user."""
        from .ai_agents import _label as tool_title, is_hertzon_tool
        runner = self.runner
        title = tool_title({"title": title})

        def opt(kinds):
            return next((o.get("optionId") for k in kinds for o in options if o.get("kind") == k), None)
        if self.access == "hertzon":
            if is_hertzon_tool(tool) or tool.get("kind") in ("read", "search", "think"):
                runner.answer_permission(rid, opt(("allow_once", "allow_always")))
            else:
                runner.answer_permission(rid, opt(("reject_once", "reject_always")))
                self.note(f"Refused {title}: this chat may use only the Hertzon tools (switch a new chat to full "
                          "access to allow more).", STATUS["waiting"][0])
            return
        before = self.status
        self.set_status("waiting")
        if not self.panel.watching(self):
            self.panel.win.msgs.add("info", f"AI Chat: {self.agent_title} asks for permission in \"{self.title}\"")

        def answer(oid, name):
            self.log.append({"t": "note", "text": f"{title}: {name}"})
            if runner is self.runner and runner.running:
                runner.answer_permission(rid, oid)
            self.set_status(before if before in ("working", "solving") else "working")
        self._tools = None
        self.view.permission(title, options, answer)

    def _running(self) -> None:
        self.set_status("solving" if self.view.pending() & SOLVE_TOOLS else "working")

    def stopped(self, err: str) -> None:
        self._progress()
        for c in self._calls.values():
            if c["call"]["ok"] is None:
                c["call"]["ok"] = False
        if err:
            hint = sign_in_hint(err) if self.agent == "claude" else None
            self.note(hint or (sign_in_hint(err) if self.agent != "local" else None) or f"{self.agent_title} ended: {_short(err, 300)}",
                      STATUS["error"][0], "sign_in" if hint else None)
            self.set_status("error")
            self.finished.emit(self)
        elif self.status in ("working", "solving"):
            self.note("Stopped.")
            self.set_status("idle")
            self.finished.emit(self)

    def _keep_transcript(self) -> None:
        if self.agent == "local":
            from ..localai.agent import session_file
            try:
                self.transcript = pack(session_file(self.session or "").read_bytes())
            except (OSError, ValueError):
                pass
            return
        if self.agent != "claude":            # ACP agents keep their sessions themselves (session/load)
            return
        cwd = self.runner.cwd if self.runner is not None else self.panel.project_dir()
        p = find_transcript(cwd, self.session or "")
        if p is not None:
            try:
                self.transcript = pack(p.read_bytes())
            except OSError:
                pass

    def shutdown(self) -> None:
        if self.runner is not None:
            self.runner.shutdown()


class FlatCombo(QComboBox):
    """A flat combo of the chat footer: the current text with a small arrow, the list without it."""
    ARROW = "  ▾"

    def paintEvent(self, _event) -> None:
        from PySide6.QtWidgets import QStyle, QStyleOptionComboBox, QStylePainter
        p = QStylePainter(self)
        opt = QStyleOptionComboBox()
        self.initStyleOption(opt)
        opt.currentText = opt.currentText + self.ARROW
        p.drawComplexControl(QStyle.CC_ComboBox, opt)
        p.drawControl(QStyle.CE_ComboBoxLabel, opt)


class ChatPanel(QWidget):
    """The AI Chat dock: the chats of the project of this window, each with its own Claude Code process."""
    chatsChanged = Signal()              # a chat was added, removed, renamed or changed its status
    statusChanged = Signal(str)          # status of the chat shown

    def __init__(self, win, program: str | None = None):
        super().__init__()
        self.win = win
        self.program = program
        self.programs: dict = {}             # agent key -> program (tests: a stand-in)
        self.chats: list[Chat] = []
        self.current: Chat | None = None
        self._file: Path | None = None
        self._build()
        self.load_project()

    # the chat shown (older code and the tests speak of the panel's status, title and runner)
    @property
    def status(self) -> str:
        return self.current.status if self.current else "idle"

    @property
    def title(self) -> str:
        return self.current.title if self.current else "New chat"

    @property
    def runner(self) -> ClaudeRunner | None:
        return self.current.runner if self.current else None

    # ---- layout ---------------------------------------------------------------------------------------------
    def _build(self) -> None:
        self.setObjectName("aichat")
        self.setStyleSheet(theme.css("QWidget#aichat{background:white}"))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        head = QFrame()
        head.setObjectName("head")
        head.setStyleSheet(theme.css(f"QFrame#head{{background:white;border-bottom:1px solid {theme.LINE}}}"))
        h = QHBoxLayout(head)
        h.setContentsMargins(12, 8, 6, 8)
        self.dot = _dot(STATUS["idle"][0])
        h.addWidget(self.dot)
        tv = QVBoxLayout()
        tv.setSpacing(0)
        self.head_title = ChatText("New chat", f"color:{theme.INK};font-size:13px;font-weight:600")
        self.head_sub = ChatText("Claude · ready", f"color:{theme.MUTED}")
        tv.addWidget(self.head_title)
        tv.addWidget(self.head_sub)
        h.addLayout(tv, 1)
        btn_css = (f"QToolButton{{border:none;color:{theme.MUTED};font-size:15px;padding:2px 6px}}"
                   f"QToolButton:hover{{background:{theme.LINE};border-radius:4px}}"
                   "QToolButton::menu-indicator{image:none;width:0px}")
        self.list_btn = QToolButton()
        self.list_btn.setText("☰")
        self.list_btn.setToolTip("Chats of this project")
        self.list_btn.setStyleSheet(theme.css(btn_css))
        self.list_btn.setPopupMode(QToolButton.InstantPopup)
        self.list_menu = QMenu(self.list_btn)
        self.list_menu.aboutToShow.connect(self._fill_list)
        self.list_btn.setMenu(self.list_menu)
        h.addWidget(self.list_btn)
        new = QToolButton()
        new.setText("＋")
        new.setToolTip("New chat (the arrow: choose the agent)")
        new.setStyleSheet(theme.css(btn_css.replace("QToolButton::menu-indicator{image:none;width:0px}", "")
                          + "QToolButton::menu-button{border:none;width:12px}"))
        new.setPopupMode(QToolButton.MenuButtonPopup)
        self.new_menu = QMenu(new)
        self.new_menu.aboutToShow.connect(self._fill_new)
        new.setMenu(self.new_menu)
        new.clicked.connect(lambda: self.new_chat())
        h.addWidget(new)
        v.addWidget(head)

        self.stack = QStackedWidget()
        v.addWidget(self.stack, 1)

        foot = QWidget()
        f = QVBoxLayout(foot)
        f.setContentsMargins(12, 6, 12, 12)
        box = QFrame()
        box.setObjectName("box")
        box.setStyleSheet(theme.css("QFrame#box{background:white;border:1px solid #cfd4dc;border-radius:10px}"))
        bx = QVBoxLayout(box)
        bx.setContentsMargins(10, 8, 8, 8)
        self.input = _Input()
        self.input.setPlaceholderText("Ask Claude about this project …")
        self.input.setFixedHeight(54)
        self.input.setStyleSheet(theme.css("QPlainTextEdit{border:none;background:transparent;font-size:13px}"))
        self.input.setToolTip("Enter sends, Shift+Enter starts a new line")
        self.input.submit.connect(self.send)
        bx.addWidget(self.input)
        r = QHBoxLayout()
        combo_css = (f"QComboBox{{border:1px solid {theme.LINE};border-radius:4px;padding:2px 8px;"
                     f"color:{theme.MUTED};background:white}} QComboBox::drop-down{{border:none;width:0px}}")
        self.agent_box = FlatCombo()
        self.agent_box.setStyleSheet(theme.css(combo_css))
        self.agent_box.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.agent_box.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.agent_box.setToolTip("The agent of a new chat (only agents installed on this computer are listed; "
                                  "Tools > AI Assistants shows which ones Hertzon knows).\nGemini CLI and "
                                  "Antigravity both use Google's Gemini models: Gemini CLI with a Gemini API key, "
                                  "Antigravity with your Google account.")
        r.addWidget(self.agent_box)
        self.access = FlatCombo()
        for key, text in ACCESS:
            self.access.addItem(text, key)
        self.access.setStyleSheet(theme.css(combo_css))
        self.access.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.access.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.access.setToolTip("Hertzon tools only: the agent works only through the Hertzon tools and may read "
                               "files in the project folder (no shell, no file writing, no web).\nFull access: "
                               "Claude Code with your own settings and permissions; the other agents ask you in the "
                               "chat before each tool they use.\nChanges the next new chat.")
        r.addWidget(self.access)
        r.addStretch(1)
        self.model = FlatCombo()
        self._fill_models()
        self.model.setStyleSheet(theme.css(combo_css))
        self.model.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.model.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.model.setToolTip("Model of the next new chat")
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
        self._select_model(s.value("ai/chat_model", ""))
        self.fill_agents()
        self._show_models()
        for b in (self.agent_box, self.access, self.model):
            self._hug(b)
            b.currentIndexChanged.connect(lambda _=0, b=b: self._hug(b))
        self.access.currentIndexChanged.connect(self._combo_changed)
        self.model.currentIndexChanged.connect(self._model_changed)
        self.agent_box.currentIndexChanged.connect(self._agent_changed)
        self._busy_button(False)

    @staticmethod
    def _hug(box: QComboBox) -> None:
        """A flat combo as wide as its current text (the list shows the full names)."""
        box.setFixedWidth(box.fontMetrics().horizontalAdvance(box.currentText() + FlatCombo.ARROW) + 22)
        fm = box.view().fontMetrics()                                       # the list shows whole names
        box.view().setTextElideMode(Qt.ElideNone)
        box.view().setMinimumWidth(max((fm.horizontalAdvance(box.itemText(i)) for i in range(box.count())),
                                       default=0) + 40)

    def fill_agents(self) -> None:
        """The agents a new chat can choose (ai_agents.offered)."""
        from . import ai_agents
        keys = ai_agents.offered()
        cur = self.agent_box.currentData() or self.win.settings.value("ai/chat_agent", "claude")
        self.agent_box.blockSignals(True)
        self.agent_box.clear()
        for k in keys:
            self.agent_box.addItem(ai_agents.agent(k).title, k)
        self.agent_box.setCurrentIndex(max(0, self.agent_box.findData(cur)))
        self.agent_box.blockSignals(False)
        self._hug(self.agent_box)

    def _custom_models(self) -> list[str]:
        v = self.win.settings.value(CUSTOM_MODELS, [])
        v = [v] if isinstance(v, str) else list(v or [])
        return [m for m in v if m and m not in dict(MODELS)]

    def _fill_models(self) -> None:
        """MODELS, the names typed earlier under "Other model …", and "Other model …" itself; for Local AI the
        models set up on this computer."""
        self.model.blockSignals(True)
        self.model.clear()
        self._models_of = "local" if self.agent_key() == "local" else "claude"
        if self._models_of == "local":
            from ..localai import runtime
            for tag in runtime.ready():
                self.model.addItem(runtime.model(tag).title, tag)
            self.model.addItem("Set up another model …" if self.model.count() else "Set up …", OTHER_MODEL)
            self.model.blockSignals(False)
            return
        for key, text in MODELS:
            self.model.addItem(self.default_model_text() if key == "" else text, key)
        for key in self._custom_models():
            self.model.addItem(key, key)
        self.model.addItem("Other model …", OTHER_MODEL)
        self.model.setItemData(self.model.count() - 1, "Type the name of any model Claude Code accepts, "
                               "e.g. claude-opus-5-6 or opus[1m]", Qt.ToolTipRole)
        self.model.blockSignals(False)

    def default_model_text(self) -> str:
        """ "Default model (Opus 5.5)": the model Claude Code takes without --model, from its settings or, where
        it chooses by itself (by plan), as it reported it for the last chat; plain "Default model" before that."""
        from ..mcp.clients import claude_default_model
        name = claude_default_model() or self.win.settings.value(DEFAULT_MODEL_SEEN, "") or ""
        return f"Default model ({model_title(str(name))})" if name else "Default model"

    def default_model_seen(self, name: str) -> None:
        if name and name != self.win.settings.value(DEFAULT_MODEL_SEEN, ""):
            self.win.settings.setValue(DEFAULT_MODEL_SEEN, name)
        i = self.model.findData("")
        if i >= 0 and self.model.itemText(i) != self.default_model_text():
            self.model.setItemText(i, self.default_model_text())
            self._hug(self.model)
        self._show_head()

    def _select_model(self, key: str) -> None:
        """Show a model in the combo; a name not in the list yet is added (a chat saved with a typed name)."""
        key = key or ""
        if self.model.findData(key) < 0:
            self.model.blockSignals(True)
            self.model.insertItem(self.model.count() - 1, key, key)
            self.model.blockSignals(False)
        self.model.blockSignals(True)
        self.model.setCurrentIndex(max(0, self.model.findData(key)))
        self.model.blockSignals(False)
        self._hug(self.model)

    def chosen_model(self) -> str:
        m = self.model.currentData()
        return "" if m in (None, OTHER_MODEL) else m

    def _model_setting(self) -> str:
        return "ai/local_model" if self.agent_key() == "local" else "ai/chat_model"

    def _show_models(self, key: str | None = None) -> None:
        """The models of the chosen agent, with this one (else the last choice) selected."""
        if getattr(self, "_models_of", "") != ("local" if self.agent_key() == "local" else "claude"):
            self._fill_models()
        key = self.win.settings.value(self._model_setting(), "") if key is None else key
        if self.agent_key() == "local" and self.model.findData(key or "") < 0:       # removed or never set up
            self.model.blockSignals(True)
            self.model.setCurrentIndex(0)
            self.model.blockSignals(False)
            self._hug(self.model)
        else:
            self._select_model(key or "")

    def _agent_changed(self) -> None:
        self._show_models()
        self._combo_changed()
        c = self.current
        if self.agent_key() == "local" and c is not None and not c.log and not c.asked_setup:
            from ..localai import runtime
            if not runtime.ready():
                c.asked_setup = True
                c.view.note(LOCAL_INTRO, None, "local_setup")

    def local_ready(self, tag: str, text: str) -> None:
        """Local AI was set up: a new chat with it."""
        self.win.settings.setValue("ai/local_model", tag)
        self._models_of = ""
        self.fill_agents()
        self.new_chat("local")
        if self.agent_box.currentData() != "local":
            self.agent_box.setCurrentIndex(self.agent_box.findData("local"))
        self._show_models(tag)
        self._combo_changed()
        self.current.view.note(text, STATUS["done"][0])

    def note_action(self, action: str) -> None:
        """The button under a note."""
        if action == "local_setup":
            from .local_ai import open_setup
            open_setup(self.win)
        else:
            self.claude_terminal(action)

    def _model_changed(self) -> None:
        if self.model.currentData() == OTHER_MODEL and self.agent_key() == "local":
            self._show_models()
            self.note_action("local_setup")
            return
        if self.model.currentData() == OTHER_MODEL:
            prev = self.win.settings.value("ai/chat_model", "")
            name, ok = QInputDialog.getText(self, "Other model", "Name of the Claude model (as for claude --model, "
                                            "e.g. claude-opus-5-6, opus[1m]):", text=prev or "")
            name = re.sub(r"\s+", "", name or "")
            if not ok or not name or not re.fullmatch(r"[A-Za-z0-9._:\[\]@/-]{1,100}", name):
                self._select_model(prev)
                return
            if name not in dict(MODELS):
                customs = [m for m in self._custom_models() if m != name] + [name]
                self.win.settings.setValue(CUSTOM_MODELS, customs[-8:])
                self._fill_models()
            self._select_model(name)
        self._combo_changed()

    def agent_key(self) -> str:
        return self.agent_box.currentData() or "claude"

    def _combo_changed(self) -> None:
        s = self.win.settings
        s.setValue("ai/chat_access", self.access.currentData())
        if self.model.currentData() != OTHER_MODEL:
            s.setValue(self._model_setting(), self.model.currentData())
        s.setValue("ai/chat_agent", self.agent_key())
        c = self.current
        if c is not None and not c.log:          # an empty chat takes the new choice
            c.access, c.model, c.agent = self.access.currentData(), self.chosen_model(), self.agent_key()
            self._show_head()

    def _busy_button(self, busy: bool) -> None:
        self.go.setText("■" if busy else "↑")
        self.go.setToolTip("Stop" if busy else "Send (Enter)")
        self.go.setStyleSheet(theme.css(f"QToolButton{{background:{theme.NAVY};color:white;border-radius:15px;"
                              f"font-size:{13 if busy else 16}px;font-weight:700}}"))

    def _go_clicked(self) -> None:
        c = self.current
        if c is not None and c.busy:
            c.runner.interrupt()
        else:
            self.send()

    def _fill_new(self) -> None:
        from .ai_agents import agent
        m = self.new_menu
        m.clear()
        for i in range(self.agent_box.count()):
            k = self.agent_box.itemData(i)
            m.addAction(f"New chat with {agent(k).title}", lambda k=k: self.new_chat(k))

    def continue_with(self, cid: str, agent_key: str, full: bool) -> None:
        """A new chat with another agent that gets the earlier chat (whole or short) with its first message."""
        src = self.chat(cid)
        if src is None:
            return
        self.new_chat(agent_key)
        c = self.current
        c.handover = handover(src.log, src.title, src.agent_title, full)
        c.note(f"Continues \"{src.title}\" ({src.agent_title}) with "
               + ("the whole chat" if full else "a short version of it") + ", sent with your first message.")
        c.log.clear()                 # the note is shown, the chat still counts as empty until the first message
        self._show_head()

    def _fill_list(self) -> None:
        m = self.list_menu
        m.clear()
        for c in reversed(self.chats):
            a = m.addAction(dot_icon(STATUS[c.status][0]), c.title, lambda c=c: self.open_chat(c.id))
            a.setCheckable(True)
            a.setChecked(c is self.current)
        if not self.chats:
            m.addAction("(no chats yet)").setEnabled(False)
        m.addSeparator()
        m.addAction("New chat", self.new_chat)
        if self.current is not None and self.current in self.chats:
            from .ai_agents import agent
            others = [self.agent_box.itemData(i) for i in range(self.agent_box.count())]
            sub = m.addMenu("Continue with")
            cid = self.current.id
            for k in others:
                if k == self.current.agent:
                    continue
                t = agent(k).title
                sub.addAction(f"{t}, with the whole chat", lambda k=k: self.continue_with(cid, k, True))
                sub.addAction(f"{t}, with a short version", lambda k=k: self.continue_with(cid, k, False))
            sub.setEnabled(not sub.isEmpty())
            m.addAction("Rename this chat...", lambda: self.rename_chat(self.current.id))
            m.addAction("Delete this chat", lambda: self.delete_chat(self.current.id))

    # ---- status ---------------------------------------------------------------------------------------------
    def _show_head(self) -> None:
        c = self.current
        st = c.status if c else "idle"
        color, text = STATUS[st]
        text = c.phase if c and c.phase and st == "working" else text
        self.dot.setStyleSheet(theme.css(f"background:{color}; border-radius:4px; margin:3px;"))
        self.head_title.setText(c.title if c else "New chat")
        claude = c is None or c.agent == "claude"
        model = (model_label(c.model) if c.model else model_title(str(self.win.settings.value(
            DEFAULT_MODEL_SEEN, "") or ""))) if c and claude else ""
        who = "Claude" if c is None else c.agent_short
        self.head_sub.setText(f"{who}{' ' + model if model else ''} · {text}")
        self._busy_button(st in ("working", "solving", "waiting"))
        empty = c is None or not c.log
        self.agent_box.setEnabled(empty)          # the agent of a chat is fixed with its first message
        if c is not None:
            i = self.agent_box.findData(c.agent)
            if i >= 0 and i != self.agent_box.currentIndex():
                self.agent_box.blockSignals(True)
                self.agent_box.setCurrentIndex(i)
                self.agent_box.blockSignals(False)
                self._hug(self.agent_box)
                self._show_models(c.model if c.log else None)
        local = c is not None and c.agent == "local"
        if local and c.model:
            from ..localai import runtime
            m = runtime.model(c.model)
            self.head_sub.setText(f"{who} · {m.title if m else c.model} · {text}")
        self.model.setVisible(claude or (local and bool(self.model.itemData(0) != OTHER_MODEL)))    # the other agents use the model set in their own program
        self.access.setVisible(not local)         # Local AI has only the Hertzon tools
        self.input.setPlaceholderText(f"Ask {who} about this project …")

    def set_status(self, st: str, note: str | None = None) -> None:
        if self.current is not None:
            self.current.set_status(st)

    def watching(self, chat: Chat) -> bool:
        """The user sees this chat now (a chat finished there is not 'new')."""
        return chat is self.current and self.isVisible() and self.window().isActiveWindow()

    def seen(self) -> None:
        """The user looked at the chat: a finished chat goes back to ready."""
        if self.current is not None and self.current.status == "done":
            self.current.set_status("idle")

    def note(self, text: str, color: str | None = None) -> None:
        if self.current is not None:
            self.current.note(text, color)

    def claude_terminal(self, action: str = "sign_in") -> None:
        """Open a terminal with Claude Code (installed first where it is missing) for the user to sign in; the next
        message starts Claude Code anew, so it uses the new sign-in."""
        from ..mcp.clients import open_claude_terminal
        cli = self.program or claude_cli()
        manual = open_claude_terminal(cli)
        for chat in self.chats:
            if chat.agent == "claude" and chat.runner is not None and not chat.busy:
                chat.runner.shutdown()
                chat.runner = None
        if manual:
            self.note("No terminal could be opened. Run this in a terminal, sign in, then send the message again:\n"
                      + manual, STATUS["error"][0])
        else:
            self.note("A window for signing in to Claude Code is open. Hertzon shows here when the sign-in worked.")
        self._watch_sign_in()

    SIGN_IN_POLL_MS = 3000
    SIGN_IN_MAX_S = 15 * 60

    def _watch_sign_in(self) -> None:
        """Ask "claude auth status" every few seconds until it reports a sign-in (shown in the chat in green) or
        15 minutes are over. Runs in the background, the window stays usable."""
        if getattr(self, "_auth_timer", None) is None:
            self._auth_timer = QTimer(self)
            self._auth_timer.setInterval(self.SIGN_IN_POLL_MS)
            self._auth_timer.timeout.connect(self._poll_sign_in)
            self._auth_proc = None
        self._auth_until = time.monotonic() + self.SIGN_IN_MAX_S
        self._auth_timer.start()

    def _poll_sign_in(self) -> None:
        if time.monotonic() > self._auth_until:
            self._auth_timer.stop()
            self.note("No sign-in to Claude Code was seen. Click Sign in again to retry.", STATUS["waiting"][0],
                      "sign_in")
            return
        if self._auth_proc is not None:
            return
        cli = self.program or claude_cli()
        if not cli:
            return                                  # still installing
        from .ai_agents import command
        p = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
            env.remove(k)
        p.setProcessEnvironment(env)
        p.finished.connect(lambda *_: self._sign_in_status(p))
        p.errorOccurred.connect(lambda *_: self._sign_in_status(p))
        self._auth_proc = p
        p.start(*command(cli, ["auth", "status", "--json"]))

    def _sign_in_status(self, p) -> None:
        if self._auth_proc is not p:
            return
        self._auth_proc = None
        from ..mcp.clients import parse_auth_status
        d = parse_auth_status(bytes(p.readAllStandardOutput()).decode("utf-8", "replace"))
        p.deleteLater()
        if not d.get("loggedIn") or not self._auth_timer.isActive():
            return
        self._auth_timer.stop()
        who = d.get("email") or d.get("account") or ""
        plan = d.get("subscriptionType") or d.get("authMethod") or ""
        extra = ", ".join(str(x) for x in (who, plan) if x and x != "none")
        self.note(f"✓ Signed in to Claude Code{' (' + extra + ')' if extra else ''}. You can send your message now.",
                  STATUS["done"][0])

    def _chat_changed(self, chat: Chat) -> None:
        if chat is self.current:
            self._show_head()
            self.statusChanged.emit(chat.status)
        self.chatsChanged.emit()

    def _chat_finished(self, chat: Chat) -> None:
        if chat.status == "done":
            self.win.msgs.add("info", f"AI Chat: {chat.agent_title} finished \"{chat.title}\"")
        self.save()

    # ---- chats ----------------------------------------------------------------------------------------------
    def _adopt(self, chat: Chat) -> Chat:
        chat.changed.connect(self._chat_changed)
        chat.finished.connect(self._chat_finished)
        self.stack.addWidget(chat.view)
        return chat

    def _show(self, chat: Chat) -> None:
        self.current = chat
        self.stack.setCurrentWidget(chat.view)
        self._show_head()
        if chat.status == "done" and self.isVisible():
            chat.set_status("idle")
        self.statusChanged.emit(chat.status)
        self.chatsChanged.emit()

    def chat_list(self) -> list[tuple[str, str, str]]:
        """(id, title, status) of the saved chats of this project, oldest first (the Project Manager)."""
        return [(c.id, c.title, c.status) for c in self.chats]

    def tree_data(self) -> list[tuple[str, str, list[tuple[str, str, str]]]]:
        """The Project Manager's AI node: (agent key, title, its chats) for every installed agent and every agent
        that has chats in this project (Local AI not before it is set up)."""
        from ..localai import runtime
        from .ai_agents import agent
        keys = [self.agent_box.itemData(i) for i in range(self.agent_box.count())]
        if "local" in keys and not runtime.ready():
            keys.remove("local")
        keys += [c.agent for c in self.chats if c.agent not in keys]
        return [(k, agent(k).title, [(c.id, c.title, c.status) for c in self.chats if c.agent == k]) for k in keys]

    def chat(self, cid: str) -> Chat | None:
        return next((c for c in self.chats if c.id == cid), None)

    def open_chat(self, cid: str) -> None:
        c = self.chat(cid)
        if c is not None:
            self._show(c)

    def new_chat(self, agent: str | None = None) -> None:
        """An empty chat (with this agent, else the one chosen below); it joins the project's chats with its first
        message. Other chats keep running."""
        if agent and self.agent_box.findData(agent) >= 0:
            self.agent_box.setCurrentIndex(self.agent_box.findData(agent))
        if self.current is not None and not self.current.log:
            self._combo_changed()
            self.input.setFocus()
            return
        self._show(self._adopt(Chat(self)))
        self.input.setFocus()

    def rename_chat(self, cid: str, title: str | None = None) -> None:
        c = self.chat(cid)
        if c is None:
            return
        if title is None:
            title, ok = QInputDialog.getText(self, "Rename Chat", "Name:", text=c.title)
            if not ok:
                return
        if title.strip():
            c.rename(title.strip())
            self.save()

    def delete_chat(self, cid: str, ask: bool = True) -> None:
        c = self.chat(cid)
        if c is None:
            return
        if ask and QMessageBox.question(self, "Delete Chat", f"Delete the chat \"{c.title}\"?") != QMessageBox.Yes:
            return
        c.shutdown()
        self.chats.remove(c)
        self.stack.removeWidget(c.view)
        c.view.deleteLater()
        c.deleteLater()
        if c is self.current:
            self.current = None
            if self.chats:
                self._show(self.chats[-1])
            else:
                self.new_chat()
        self.save()
        self.chatsChanged.emit()

    def _clear(self) -> None:
        for c in self.chats + ([self.current] if self.current and self.current not in self.chats else []):
            c.shutdown()
            self.stack.removeWidget(c.view)
            c.view.deleteLater()
            c.deleteLater()
        self.chats, self.current = [], None

    # ---- the chat file next to the project ------------------------------------------------------------------
    def _project_path(self) -> str | None:
        return getattr(getattr(self.win.doc, "project", None), "path", None)

    def load_project(self) -> None:
        """The project of the window changed (open, new, close): show its chats; running chats of the previous
        project end."""
        self._clear()
        self._file = chat_file(self._project_path())
        for d in load_chats(self._file):
            self.chats.append(self._adopt(Chat(self, d)))
        if self.chats:
            self._show(max(self.chats, key=lambda c: c.updated))
        else:
            self._show(self._adopt(Chat(self)))
        self.chatsChanged.emit()

    def project_saved(self) -> None:
        """The project was saved, maybe under a new name: the chats go to the chat file next to it."""
        f = chat_file(self._project_path())
        if f is not None and f != self._file:
            self._file = f
            self.save()

    def save(self) -> None:
        """Write the chats with at least one message (after each answer, rename, delete)."""
        for c in ([self.current] if self.current is not None else []):
            if c.log and c not in self.chats:
                self.chats.append(c)
        if self._file is None:
            self._file = chat_file(self._project_path())
        if self._file is None or not self._file.parent.is_dir():
            return                            # an unsaved project: written with its first save
        if not self.chats and not self._file.exists():
            return
        try:
            save_chats(self._file, [c.to_dict() for c in self.chats])
        except OSError as e:
            self.win.msgs.add("warning", f"AI Chat: cannot save {self._file.name}: {e}")

    # ---- sending --------------------------------------------------------------------------------------------
    def project_dir(self) -> str:
        p = self._project_path()
        if p and Path(p).parent.is_dir():
            return str(Path(p).parent)
        return str(Path.home())

    _project_dir = project_dir

    def _system_prompt(self) -> str:
        proj = getattr(self.win.doc, "project", None)
        path = getattr(proj, "path", None) or "not saved yet"
        design = getattr(self.win.doc, "design_name", "")
        return ("You are the AI chat inside the Hertzon window (Hertzon is an open-source electromagnetic design "
                "suite). Work on the project open in this window through the hertzon MCP tools: every change "
                "appears in the window and can be undone with Ctrl+Z, analyses run in its solve queue. "
                f"Project file: {path}; active design: {design}. Answer in the language the user writes in.")

    def _make_local_runner(self, chat: Chat):
        """Hertzon's own agent with a model on this computer, a process like the others (hertzon/localai)."""
        from ..localai import runtime
        from ..localai.agent import session_file
        ready = runtime.ready()
        if not ready:
            chat.note(LOCAL_INTRO, None, "local_setup")
            chat.set_status("idle")
            return None
        if chat.model not in ready:
            if chat.model and chat.log:
                chat.note(f"The model {chat.model} is not on this computer; the chat goes on with "
                          f"{runtime.model(ready[0]).title}.")
            chat.model = ready[0]
        from ..mcp.clients import server_spec
        spec = server_spec()
        r = ClaudeRunner(chat, spec["command"], self.project_dir(), dict(spec["env"]), name="Local AI")
        r.parser.session = chat.session
        cfg = self._write_mcp_config(plugin=False)

        def args_for(session):
            if session:
                f = session_file(session)
                if not f.is_file() and chat.transcript:
                    try:
                        f.parent.mkdir(parents=True, exist_ok=True)
                        f.write_bytes(unpack(chat.transcript))
                    except (OSError, ValueError):
                        pass
                if not f.is_file():
                    chat.note("The earlier conversation of this chat is not available here; it starts anew.")
                    session = r.parser.session = None
            return (["-m", "hertzon.localai.agent", "--mcp-config", str(cfg), "--model", chat.model,
                     "--owner", str(os.getpid()), "--system", self._system_prompt()]
                    + (["--resume", session] if session else []))
        r.args_for = args_for
        r.event.connect(chat.on_event)
        r.stopped.connect(chat.stopped)
        return r

    def _write_mcp_config(self, plugin: bool) -> Path:
        d = Path(os.environ.get("HERTZON_HOME") or (Path.home() / ".hertzon")) / "ai"
        d.mkdir(parents=True, exist_ok=True)
        cfg = d / f"mcp-{os.getpid()}{'' if plugin else '-local'}.json"
        servers = mcp_config(os.getpid())
        if plugin and has_plugin(PLUGIN_DIR):   # the skills come with --plugin-dir: the server need not send them
            servers["mcpServers"]["hertzon"]["env"]["HERTZON_GUIDES"] = "plugin"
        cfg.write_text(json.dumps(servers, indent=1), encoding="utf-8")
        return cfg

    def _make_runner(self, chat: Chat):
        if chat.agent == "local":
            return self._make_local_runner(chat)
        if chat.agent != "claude":
            return self._make_acp_runner(chat)
        program = self.program or claude_cli()
        if not program:
            chat.note("Claude Code was not found on this computer. Click Install and sign in: a terminal opens, "
                      f"installs Claude Code with its official installer ({SETUP_URL}) and starts it, so you only "
                      "have to sign in there. Then close it and send the message again.", STATUS["error"][0],
                      "install")
            chat.set_status("error")
            return None
        cfg = self._write_mcp_config(plugin=True)
        cwd = self.project_dir()
        r = ClaudeRunner(chat, program, cwd)
        r.parser.session = chat.session
        system = self._system_prompt()

        def args_for(session):
            # a chat from the chat file: its conversation may have to be put back where Claude Code looks
            if session and not restore_transcript(cwd, session, chat.transcript):
                chat.note("The earlier conversation of this chat is not available here; Claude starts it anew.")
                session = None
                r.parser.session = None
            return claude_args(str(cfg), chat.access, chat.model, session, system)
        r.args_for = args_for
        r.event.connect(chat.on_event)
        r.stopped.connect(chat.stopped)
        return r

    def _make_acp_runner(self, chat: Chat):
        from . import ai_agents
        from .. import __version__
        a = ai_agents.agent(chat.agent)
        program = self.programs.get(chat.agent) or ai_agents.find_program(a)
        if not program:
            chat.note(f"{a.title} was not found. Install it ({a.setup_url}), {a.sign_in}, then send the message "
                      "again.", STATUS["error"][0])
            chat.set_status("error")
            return None
        program, args = (program, list(a.args)) if isinstance(program, str) else (program[0], list(program[1:]))
        r = ai_agents.AcpRunner(chat, program, args, self.project_dir(),
                                ai_agents.acp_mcp_servers(mcp_config(os.getpid())), __version__)
        r.parser.session = chat.session
        r.context = ("[Hertzon] " + self._system_prompt() + " Before you design, tune or judge a design, read the "
                     "guide that fits with the hertzon tool design_guide.")
        r.event.connect(chat.on_event)
        r.stopped.connect(chat.stopped)
        r.event.connect(lambda ev, r=r: ev[0] == "session" and r.session_lost and chat.note(
            "The earlier conversation of this chat is not available in the agent any more; it starts anew."))
        return r

    def send(self) -> None:
        text = self.input.toPlainText().strip()
        c = self.current
        if not text or c is None or c.busy:
            return
        if not warned(self.win.settings, self):
            return
        link = getattr(self.win, "ai_link", None)
        if link is not None and not link.running and not link.start(auto_register=False):
            c.note("The link to this window could not be started (see the Message Manager).", STATUS["error"][0])
            return
        self.input.clear()
        if c not in self.chats:
            self.chats.append(c)
        c.send(text, self._make_runner)
        self._show_head()
        self.chatsChanged.emit()

    def shutdown(self) -> None:
        for c in self.chats + ([self.current] if self.current and self.current not in self.chats else []):
            c.shutdown()
