"""The agents the AI Chat can talk to, and the Agent Client Protocol (ACP) runner for all but Claude Code.

Claude Code runs in its own stream-json mode (ai_chat.ClaudeRunner); every other agent speaks ACP
(https://agentclientprotocol.com, JSON-RPC 2.0 over the agent's stdin/stdout): Hertzon starts the program the user
installed and signed in to, gives it the Hertzon MCP server bound to this window and shows what it does. Like Claude
Code, each agent signs in through its own program; Hertzon never sees credentials.
"""
from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

PROTOCOL_VERSION = 1


@dataclass(frozen=True)
class Agent:
    key: str
    title: str                     # shown in the chat and the Project Manager
    programs: tuple[str, ...] = () # command names, first found wins
    args: tuple[str, ...] = ()
    kind: str = "acp"              # "claude" (stream-json), "acp" or "local" (Hertzon's own agent, hertzon/localai)
    setup_url: str = ""
    sign_in: str = ""              # how the user signs in, shown when the agent says it is not signed in
    hint: str = ""                 # what it needs, below its name in Tools > AI Assistants

    @property
    def short(self) -> str:
        """The name without the sign-in: "Gemini CLI (API key)" -> "Gemini CLI" (chat header, input)."""
        return self.title.split(" (")[0]


AGENTS: dict[str, Agent] = {a.key: a for a in (
    Agent("claude", "Claude", ("claude",), kind="claude", setup_url="https://code.claude.com/docs/en/setup",
          sign_in="run claude once in a terminal and sign in (Claude subscription or your own API key)",
          hint="Claude subscription or your own API key"),
    Agent("gemini", "Gemini CLI (API key)", ("gemini",), ("--acp",),
          setup_url="https://geminicli.com/docs/get-started/installation/",
          sign_in="set your Gemini API key (GEMINI_API_KEY) or run gemini once in a terminal",
          hint="Gemini API key; for a Google account use Antigravity"),
    Agent("antigravity", "Antigravity (Google account)", ("agy",), ("acp",), setup_url="https://antigravity.google/docs/cli/acp/",
          sign_in="run agy acp --login once in a terminal (Google account)",
          hint="Google account"),
    Agent("codex", "Codex", ("codex-acp",), setup_url="https://github.com/zed-industries/codex-acp",
          sign_in="run codex once in a terminal and sign in (ChatGPT account or OpenAI API key)",
          hint="ChatGPT account or OpenAI API key, through codex-acp"),
    Agent("local", "Local AI", kind="local", hint="An open model on this computer, no account"),
)}


def agent(key: str) -> Agent:
    return AGENTS.get(key) or Agent(key, key.capitalize(), (key,))


def find_program(a: Agent) -> str | None:
    """The agent's program; programs started from the start menu often lack the PATH of a terminal, so the usual
    install locations of npm, Homebrew and user installs are tried as well."""
    if a.kind == "claude":
        from ..mcp.clients import _claude_cli
        return _claude_cli()
    if a.kind == "local":                       # set up: the program and at least one model
        from ..localai import runtime
        return str(runtime.program()) if runtime.ready() else None
    home = Path.home()
    for name in a.programs:
        p = shutil.which(name)
        if not p and os.name != "nt":
            from ..mcp.clients import login_path
            p = shutil.which(name, path=login_path() or None) if login_path() else None
        if p:
            return p
        if os.name == "nt":
            appdata = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
            cands = [appdata / "npm" / f"{name}.cmd", home / ".local" / "bin" / f"{name}.exe"]
        else:
            cands = [home / ".local" / "bin" / name, home / ".npm-global" / "bin" / name,
                     Path("/opt/homebrew/bin") / name, Path("/usr/local/bin") / name]
        for c in cands:
            if c.is_file():
                return str(c)
    return None


def installed() -> list[str]:
    """Keys of the agents found on this computer, in the order of AGENTS."""
    return [k for k, a in AGENTS.items() if find_program(a)]


def offered() -> list[str]:
    """The agents a new chat can choose: those found, Claude Code and Local AI always (the chat then helps to set
    them up)."""
    from ..localai import runtime
    found = installed()
    return [k for k in AGENTS if k in found or k == "claude" or (k == "local" and runtime.supported())]


def command(program: str, args: list[str]) -> tuple[str, list[str]]:
    """npm installs Windows programs as .cmd files, which only cmd.exe can start."""
    if os.name == "nt" and program.lower().endswith((".cmd", ".bat")):
        return os.environ.get("COMSPEC", "cmd.exe"), ["/c", program, *args]
    return program, list(args)


def acp_mcp_servers(cfg: dict) -> list[dict]:
    """The MCP servers of a Claude-style configuration in ACP's form (env as name/value pairs)."""
    out = []
    for name, s in cfg["mcpServers"].items():
        out.append({"name": name, "command": s["command"], "args": list(s["args"]),
                    "env": [{"name": k, "value": str(v)} for k, v in s.get("env", {}).items()]})
    return out


def _text(content) -> str:
    """Text of an ACP content block, or of a tool call's content list."""
    if isinstance(content, dict):
        if content.get("type") == "text":
            return content.get("text", "")
        if content.get("type") == "content":
            return _text(content.get("content"))
        return ""
    if isinstance(content, list):
        return " ".join(t for t in (_text(c) for c in content) if t)
    return ""


def is_hertzon_tool(tool: dict) -> bool:
    """Is this tool call (or permission request) one of the Hertzon MCP tools?"""
    meta = (tool.get("_meta") or {})
    for v in meta.values():
        if isinstance(v, dict) and str((v.get("mcp") or {}).get("server_name", "")).lower() == "hertzon":
            return True
    text = f"{tool.get('name') or ''} {tool.get('title') or ''}".lower()
    return "mcp__hertzon" in text or "(hertzon" in text or "hertzon mcp" in text or text.startswith("hertzon")


class AcpRunner(QObject):
    """One chat with an ACP agent: the process, kept running between messages; a new process loads the earlier
    session (session/load) when the agent can, else it starts a new one.

    Emits the same events as ai_chat.StreamParser, plus ("permission", request id, title, options, tool)."""
    event = Signal(tuple)
    stopped = Signal(str)

    class _State:
        session: str | None = None

    def __init__(self, parent=None, program: str | None = None, args: list[str] | None = None,
                 cwd: str | None = None, mcp: list[dict] | None = None, version: str = ""):
        super().__init__(parent)
        self.program = program
        self.args = list(args or [])
        self.cwd = cwd
        self.mcp = mcp or []
        self.version = version
        self.parser = AcpRunner._State()           # .session, as the Claude runner's parser
        self.context = ""                          # sent before the first message of a new session
        self.proc: QProcess | None = None
        self.turn_open = False
        self.caps: dict = {}
        self._buf = b""
        self._err = b""
        self._id = 0
        self._pending: dict[int, object] = {}
        self._queue: list[str] = []
        self._ready = False
        self._loading = False
        self._text = ""
        self._new_session = False
        self.session_lost = False

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.state() != QProcess.NotRunning

    # ---- JSON-RPC ----------------------------------------------------------------------------------------
    def _write(self, msg: dict) -> None:
        msg["jsonrpc"] = "2.0"
        self.proc.write((json.dumps(msg) + "\n").encode("utf-8"))

    def _request(self, method: str, params: dict, done) -> None:
        self._id += 1
        self._pending[self._id] = done
        self._write({"id": self._id, "method": method, "params": params})

    def _respond(self, rid, result=None, error: str | None = None) -> None:
        if not self.running:
            return
        if error is not None:
            self._write({"id": rid, "error": {"code": -32601, "message": error}})
        else:
            self._write({"id": rid, "result": result if result is not None else {}})

    # ---- process ----------------------------------------------------------------------------------------
    def _start(self) -> bool:
        p = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
            env.remove(k)
        if os.name != "nt":                     # node for npm-installed agents (apps get a short PATH)
            from ..mcp.clients import program_path
            env.insert("PATH", program_path())
        p.setProcessEnvironment(env)
        if self.cwd:
            p.setWorkingDirectory(self.cwd)
        p.readyReadStandardOutput.connect(self._read)
        p.readyReadStandardError.connect(lambda: setattr(self, "_err", self._err + bytes(p.readAllStandardError())))
        p.finished.connect(self._finished)
        self._buf, self._err, self._ready, self._pending = b"", b"", False, {}
        self.proc = p
        prog, args = command(self.program, self.args)
        p.start(prog, args)
        if not p.waitForStarted(15000):
            self.proc = None
            self.event.emit(("error", f"The agent could not be started ({p.errorString()})"))
            return False
        self._request("initialize", {"protocolVersion": PROTOCOL_VERSION,
                                     "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                                            "terminal": False},
                                     "clientInfo": {"name": "hertzon", "title": "Hertzon", "version": self.version}},
                      self._initialized)
        return True

    def _initialized(self, res, err) -> None:
        if err:
            self._fail(f"The agent did not start the conversation: {err}")
            return
        self.caps = (res or {}).get("agentCapabilities") or {}
        sid = self.parser.session
        if sid and self.caps.get("loadSession"):
            self._loading = True
            self._request("session/load", {"sessionId": sid, "cwd": self.cwd, "mcpServers": self.mcp},
                          lambda r, e: self._loaded(sid, e))
        else:
            if sid:
                self.session_lost = True
            self._session_new()

    def _session_new(self) -> None:
        self._request("session/new", {"cwd": self.cwd, "mcpServers": self.mcp}, self._created)

    def _loaded(self, sid: str, err) -> None:
        self._loading = False
        if err:                                     # the agent forgot the session: a new one
            self.session_lost = True
            self._session_new()
            return
        self._go()

    def _created(self, res, err) -> None:
        if err:
            self._fail(f"The agent did not open a session: {err}")
            return
        sid = (res or {}).get("sessionId")
        self.parser.session = sid
        self._new_session = True
        self.event.emit(("session", sid))
        self._go()

    def _go(self) -> None:
        self._ready = True
        while self._queue:
            self._prompt(self._queue.pop(0))

    def _fail(self, text: str) -> None:
        self.turn_open = False
        self._queue.clear()
        self.event.emit(("result", False, text, None))

    # ---- chat -------------------------------------------------------------------------------------------
    def send(self, text: str) -> bool:
        if not self.running and not self._start():
            return False
        self.turn_open = True
        if self._ready:
            self._prompt(text)
        else:
            self._queue.append(text)
        return True

    def _prompt(self, text: str) -> None:
        blocks = []
        if self._new_session and self.context:
            blocks.append({"type": "text", "text": self.context})
        self._new_session = False
        blocks.append({"type": "text", "text": text})
        self._text = ""
        self._request("session/prompt", {"sessionId": self.parser.session, "prompt": blocks}, self._prompted)

    def _flush(self) -> None:
        if self._text:
            self.event.emit(("text", self._text))
        self._text = ""

    def _prompted(self, res, err) -> None:
        self._flush()
        self.turn_open = False
        if err:
            self.event.emit(("result", False, str(err), None))
            return
        reason = (res or {}).get("stopReason", "end_turn")
        if reason in ("refusal", "max_tokens", "max_turn_requests"):
            self.event.emit(("result", False, {"refusal": "The agent refused to go on.",
                                               "max_tokens": "The answer reached the agent's length limit.",
                                               "max_turn_requests": "The agent reached its step limit."}[reason],
                             None))
        else:
            self.event.emit(("result", True, "", None))

    def interrupt(self) -> None:
        if not self.running or not self.turn_open:
            return
        self._write({"method": "session/cancel", "params": {"sessionId": self.parser.session}})
        proc = self.proc
        QTimer.singleShot(6000, lambda: proc.kill() if self.turn_open and proc is self.proc
                          and proc.state() != QProcess.NotRunning else None)

    def answer_permission(self, rid, option_id: str | None) -> None:
        self._respond(rid, {"outcome": {"outcome": "selected", "optionId": option_id}} if option_id
                      else {"outcome": {"outcome": "cancelled"}})

    def shutdown(self) -> None:
        if self.running:
            self.proc.closeWriteChannel()
            if not self.proc.waitForFinished(2000):
                self.proc.kill()
                self.proc.waitForFinished(2000)

    # ---- what the agent sends ---------------------------------------------------------------------------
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
            if isinstance(msg, dict):
                self._handle(msg)

    def _handle(self, msg: dict) -> None:
        if "method" not in msg:                       # a response to one of our requests
            done = self._pending.pop(msg.get("id"), None)
            if done is not None:
                e = msg.get("error")
                done(msg.get("result"), (e.get("message") or str(e)) if isinstance(e, dict) else e)
            return
        m, params, rid = msg["method"], msg.get("params") or {}, msg.get("id")
        if m == "session/update":
            if not self._loading:                     # session/load replays the earlier conversation: not shown
                self._update(params.get("update") or {})
        elif m == "session/request_permission" and rid is not None:
            tool = params.get("toolCall") or {}
            self.event.emit(("permission", rid, tool.get("title") or tool.get("name") or "a tool",
                             params.get("options") or [], tool))
        elif rid is not None:
            self._respond(rid, error=f"Hertzon does not offer {m}")

    def _update(self, u: dict) -> None:
        kind = u.get("sessionUpdate")
        if kind == "agent_message_chunk":
            t = _text(u.get("content"))
            if t:
                self._text += t
                self.event.emit(("text_delta", t))
        elif kind == "tool_call":
            self._flush()
            tid = u.get("toolCallId", "")
            from .ai_chat import _args_summary
            self.event.emit(("tool_start", tid, _label(u), _args_summary(u.get("rawInput")), None))
            if u.get("status") in ("completed", "failed"):
                self.event.emit(("tool_end", tid, u["status"] == "completed", _first(_text(u.get("content")))))
        elif kind == "tool_call_update":
            if u.get("status") in ("completed", "failed"):
                self.event.emit(("tool_end", u.get("toolCallId", ""), u["status"] == "completed",
                                 _first(_text(u.get("content")) or _text_raw(u.get("rawOutput")))))

    def _finished(self, *_):
        if self.proc is not None:
            self._buf += bytes(self.proc.readAllStandardOutput()) + b"\n"
            self._read()
        err = self._err.decode("utf-8", "replace").strip()
        was_open = self.turn_open
        self._flush()
        self.turn_open = False
        self._ready = False
        self.proc = None
        for done in list(self._pending.values()):
            try:
                done(None, "the agent ended")
            except Exception:  # noqa: BLE001
                pass
        self._pending.clear()
        self.stopped.emit(err[-2000:] if was_open else "")


def _label(u: dict) -> str:
    title = str(u.get("title") or u.get("name") or u.get("kind") or "tool")
    for cut in (" (hertzon MCP Server)", " (hertzon)"):     # Gemini names MCP tools "<tool> (<server> MCP Server)"
        title = title.replace(cut, "")
    if title.startswith("mcp__hertzon__"):
        title = title[len("mcp__hertzon__"):]
    return title[:60]


def _first(text: str) -> str:
    line = text.strip().splitlines()[0] if text.strip() else ""
    return line if len(line) <= 60 else line[:59] + "…"


def _text_raw(v) -> str:
    if isinstance(v, str):
        return v
    if isinstance(v, dict):
        return _text(v.get("content")) or str(v.get("output") or "")
    return ""
