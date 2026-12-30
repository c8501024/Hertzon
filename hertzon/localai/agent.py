"""The agent of a Local AI chat: python -m hertzon.localai.agent --mcp-config FILE --model TAG ...

A process of its own per chat, as every agent of the AI Chat. It reads messages and writes events on stdin and stdout
in the form ai_chat.ClaudeRunner and StreamParser know (stream-json), asks the model server on this computer and calls
the tools of Hertzon's MCP server, which is bound to the window. It has no other tools: no shell, no files, no web.

A model on a laptop reads slowly and holds little, so the agent
- gives the model the common tools in full and the others by name (tool_info, use_tool),
- keeps the beginning of the conversation unchanged, so the server need not read it again for each step,
- shortens old tool answers when the conversation gets too long,
- waits for an analysis itself, without the model, whose memory the solver may need.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.error
import uuid
from pathlib import Path

from . import runtime

CORE = ("get_context", "create_project", "open_project", "get_project", "save_project", "set_design", "add_object",
        "modify_object", "add_operation", "delete", "get_geometry", "assign", "modify_assignment", "set_setup",
        "set_sweep", "set_far_field_sphere", "validate", "run_simulation", "get_status", "get_results", "get_schema",
        "list_structures", "create_structure", "design_guide", "set_report", "line_calc")
WAITING = ("running", "queued")
PICTURE = "[The picture of the last tool call]"
MAX_STEPS = 80                    # tool rounds for one message
MAX_POINTS = 61                   # rows of a result table the model gets
MAX_ANSWER = 16000                # characters of one tool answer the model gets
SAME_ERROR = 3                    # the same failing call that often in a row: stop

SYSTEM = """{system}

Rules
- Use the tools for everything you state about the project; never invent results or numbers.
- Standard structures (patch, dipole, IFA, filters, couplers, dividers ...): list_structures (names),
  list_structures(key) for the fields of one, then create_structure.
  Model by hand only what is missing there.
- Values are strings with units: "10mm", "2.45GHz", "w/2+1mm". Vectors are "x,y,z". get_schema lists the kinds and
  properties. Pass only what you want to change.
- Order for a model made by hand: set_design, add_object, assign (boundaries, ports), set_setup, set_sweep, validate,
  run_simulation, get_results.
- run_simulation answers when the analysis is finished: do not poll get_status.
- When a tool reports an error, read it and correct the call; do not repeat it unchanged.
- The chat shows Markdown; keep tables to four columns.
- Resonance, minimum and bandwidth come from get_results kind=summary, which looks at every frequency.
- What no tool has computed is an estimate: say so.
- Write only in the language of the user.
- Say so when an analysis did not converge. When the task is done, answer briefly with the numbers that matter.

More tools, by name only: {more}
To use one of them, call tool_info(name) for its description and arguments, then use_tool(name, arguments)."""

EXTRA = [
    {"type": "function", "function": {
        "name": "tool_info", "description": "Description and arguments of one of the further Hertzon tools.",
        "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}}},
    {"type": "function", "function": {
        "name": "use_tool", "description": "Call one of the further Hertzon tools (read tool_info first).",
        "parameters": {"type": "object", "properties": {"name": {"type": "string"}, "arguments": {"type": "object"}},
                       "required": ["name", "arguments"]}}},
]


class Interrupted(Exception):
    """The user pressed stop."""


# ---- Hertzon's MCP server ---------------------------------------------------------------------------------------
class Mcp:
    def __init__(self, spec: dict, stop: threading.Event):
        self.stop = stop
        env = dict(os.environ)
        env.update({k: str(v) for k, v in (spec.get("env") or {}).items()})
        kw = {"creationflags": 0x08000000} if os.name == "nt" else {}
        self.proc = subprocess.Popen([spec["command"], *spec["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, env=env, **kw)
        self._id = 0
        self._in: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "hertzon-local-ai", "version": "1"}}, interruptible=False)
        self._send({"method": "notifications/initialized"})
        self.tools = {t["name"]: t for t in self.call("tools/list", {}, interruptible=False)["tools"]}

    def _read(self) -> None:
        for line in self.proc.stdout:
            try:
                self._in.put(json.loads(line))
            except ValueError:
                continue
        self._in.put(None)

    def _send(self, msg: dict) -> None:
        self.proc.stdin.write((json.dumps({"jsonrpc": "2.0", **msg}) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def call(self, method: str, params: dict, interruptible: bool = True) -> dict:
        self._id += 1
        rid = self._id
        self._send({"id": rid, "method": method, "params": params})
        while True:
            if interruptible and self.stop.is_set():
                self._send({"method": "notifications/cancelled", "params": {"requestId": rid}})
                raise Interrupted
            try:
                m = self._in.get(timeout=0.2)
            except queue.Empty:
                continue
            if m is None:
                self._in.put(None)
                raise RuntimeError("The Hertzon tool server ended.")
            if m.get("id") != rid:                      # the late answer of a cancelled call
                continue
            if m.get("error"):
                raise ValueError(m["error"].get("message") or str(m["error"]))
            return m.get("result") or {}

    def tool(self, name: str, args: dict) -> tuple[str, list[str], bool]:
        """Text, PNG images (base64) and success of a tool call."""
        try:
            r = self.call("tools/call", {"name": name, "arguments": args})
        except ValueError as e:
            return f"Error: {e}", [], False
        parts = r.get("content") or []
        text = "\n".join(dense(p.get("text", "")) for p in parts if p.get("type") == "text")
        return text, [p["data"] for p in parts if p.get("type") == "image"], not r.get("isError")

    def close(self) -> None:
        try:
            self.proc.stdin.close()
            self.proc.wait(3)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()


# ---- the conversation -------------------------------------------------------------------------------------------
def session_file(session: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,80}", session):
        raise ValueError("bad session id")
    return runtime.home().parent / "local-chats" / f"{session}.json"


def size(messages: list[dict]) -> int:
    """Characters of the messages as the model gets them (an image counts as 4000)."""
    return sum(len(m.get("content") or "") + len(m.get("thinking") or "") + 4000 * len(m.get("images") or [])
               + (len(json.dumps(m["tool_calls"])) if m.get("tool_calls") else 0) for m in messages)


def compact(messages: list[dict], limit: int) -> bool:
    """Shorten the conversation in place to about `limit` characters: first the old tool answers, thoughts and
    pictures, then whole early turns. The messages of the running turn stay complete in number and order (every tool
    call keeps its answer). True if something changed: the server then reads the conversation anew."""
    if size(messages) <= limit:
        return False
    target = int(0.6 * limit)                     # well below the limit, so that this does not happen at every step
    tools = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    keep = set(tools[-3:])
    for i, m in enumerate(messages[:-1]):
        m.pop("images", None)
        m.pop("thinking", None)
        if m.get("role") == "tool" and i not in keep and len(m["content"]) > 400:
            m["content"] = m["content"][:300] + "\n[... shortened; call the tool again if you need it]"
        if size(messages) <= target:
            return True
    while size(messages) > target:
        users = [i for i, m in enumerate(messages) if m.get("role") == "user" and m["content"] != PICTURE]
        if len(users) < 2:
            break
        del messages[users[0]:users[1]]
    if size(messages) > target:                   # one long turn: its largest answers
        for m in sorted((m for m in messages if m.get("role") == "tool"), key=lambda m: -len(m["content"])):
            m["content"] = m["content"][:1500] + "\n[... shortened]"
            if size(messages) <= target:
                break
    return True


def clip(text: str, limit: int = MAX_ANSWER) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n[... {len(text) - limit} more characters left out; ask for less, e.g. one kind or name]"


def dense(text: str) -> str:
    """JSON without its indentation: a quarter less to read."""
    try:
        return json.dumps(json.loads(text), ensure_ascii=False)
    except ValueError:
        return text


def smaller(name: str, args: dict) -> tuple[dict, str]:
    """The call with an answer that fits a local model, and what the model must know about it."""
    if name == "list_structures" and not args.get("key"):
        return {"brief": True}, ""
    if name != "get_results":
        return args, ""
    args, note = dict(args), ""
    f = args.get("frequencies")
    if isinstance(f, list) and len(f) > MAX_POINTS:
        step = (len(f) - 1) / (MAX_POINTS - 1)
        args["frequencies"] = [f[round(i * step)] for i in range(MAX_POINTS)]
        note = f"\n[{MAX_POINTS} of the {len(f)} frequencies, evenly chosen]"
    n = args.get("max_points")
    if isinstance(n, (int, float)) and n > MAX_POINTS:
        args["max_points"] = MAX_POINTS
        note = f"\n[at most {MAX_POINTS} rows, evenly chosen; give frequencies for a closer look]"
    return args, note


def issue_link(text: str) -> tuple[str, str]:
    """The answer of report_issue without its link of thousands of characters, and the link: the agent shows it
    itself, a model would write it again letter by letter, slowly and with mistakes."""
    try:
        d, end = json.JSONDecoder().raw_decode(text)          # a short guide may follow the first answer
        url = d.pop("url")
    except (ValueError, KeyError, AttributeError):
        return text, ""
    d["next"] = ("Nothing was sent. The chat already shows the user a link that opens the prepared issue on GitHub; it "
                 "is posted when the user presses Submit there. Do not write a link yourself.")
    return json.dumps(d, ensure_ascii=False) + text[end:], url


def arguments(raw) -> dict:
    """The arguments of a tool call; some models write them as text, or an inner object as text."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "{}")
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


class Progress:
    """Tells the chat what a silent model server does until its answer begins: ("loading") the model is read into
    memory, at the first message, after an analysis and after a pause; ("reading") the model reads the conversation.
    A share is told only while it is measured: the memory of the model's process grows. Otherwise the chat shows a bar
    without a value."""
    EVERY = 0.5
    PAUSE = 5.0                   # seconds without growth: the memory says nothing (graphics card), no value

    def __init__(self, emit, tag: str):
        self._emit, self.tag = emit, tag
        self._end = threading.Event()
        self._loaded = threading.Event()
        self._last = None
        self._size = self._top = self._grown = 0.0
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def server(self, url: str) -> None:
        """The server runs. Call it before the question: while a model is loaded the server may not answer (macOS)."""
        try:
            if runtime.loaded(url, self.tag):
                self._loaded.set()
                return
            self._size = runtime.model_size(url, self.tag)
        except (OSError, ValueError):
            pass
        threading.Thread(target=self._wait_loaded, args=(url,), daemon=True).start()

    def _wait_loaded(self, url: str) -> None:
        while not self._end.wait(self.EVERY):
            try:
                if runtime.loaded(url, self.tag, timeout=600):       # answers when it is loaded, at the latest
                    self._loaded.set()
                    return
            except (OSError, ValueError):
                pass

    def _tell(self, state: str, done: float = 0, total: float = 0) -> None:
        now = (state, round(done / 1e8), round(total / 1e8))
        if now != self._last:
            self._last = now
            self._emit({"type": "system", "subtype": "local_progress", "state": state, "done": done, "total": total})

    def _run(self) -> None:
        while not self._end.wait(self.EVERY):
            if self._loaded.is_set():
                self._tell("reading")
            else:
                self._tell("loading", *self._share())

    def _share(self) -> tuple[float, float]:
        now, mem = time.monotonic(), runtime.model_memory()
        if mem > self._top + 1e7:
            self._top, self._grown = mem, now
        real = 0.02 * self._size < self._top < self._size and now - self._grown < self.PAUSE
        return (self._top, self._size) if real else (0, 0)

    def end(self) -> None:
        if self._end.is_set():
            return
        self._end.set()
        self._thread.join(10)
        if self._last is not None:
            self._emit({"type": "system", "subtype": "local_progress", "state": ""})


class Agent:
    def __init__(self, mcp: Mcp, tag: str, system: str, session: str | None, owner: int, out=None):
        self.mcp = mcp
        self.stop = mcp.stop
        self.model = runtime.model(tag) or runtime.Model(tag, tag, 0, 0, 32768, "", "")
        self.owner = owner
        self.out = out or sys.stdout
        self._writing = threading.Lock()
        self.messages: list[dict] = []
        if session and session_file(session).is_file():
            self.session = session
            self.messages = json.loads(session_file(session).read_text(encoding="utf-8"))["messages"]
        else:
            self.session = uuid.uuid4().hex
        core = [n for n in CORE if n in mcp.tools]
        self.more = sorted(n for n in mcp.tools if n not in core)
        self.tools = [self._schema(n) for n in core] + EXTRA
        self.system = SYSTEM.format(system=system, more=", ".join(self.more))
        self.think = self.model.think
        # a token is about 3.3 characters of this text; a quarter of the context stays free for thinking and answers
        self.limit = int(0.75 * self.model.context * 3.3) - len(self.system) - len(json.dumps(self.tools))
        self._url = ""

    def _schema(self, name: str) -> dict:
        t = self.mcp.tools[name]
        return {"type": "function", "function": {"name": name, "description": t["description"],
                                                 "parameters": t["inputSchema"]}}

    def emit(self, d: dict) -> None:
        d["session_id"] = self.session
        with self._writing:                        # Progress writes from its own thread
            self.out.write(json.dumps(d) + "\n")
            self.out.flush()

    # ---- the model ----------------------------------------------------------------------------------------------
    def ask(self) -> dict:
        """One answer of the model; its text goes out while it is written."""
        compact(self.messages, self.limit)
        body = {"model": self.model.tag, "stream": True, "tools": self.tools, "keep_alive": "10m",
                "options": {"num_ctx": self.model.context},
                "messages": [{"role": "system", "content": self.system}, *self.messages]}
        if self.think:
            body["think"] = self.think
        msg = {"role": "assistant", "content": ""}
        thinking, calls = "", []
        progress = Progress(self.emit, self.model.tag)
        try:
            self._url = runtime.start(self.owner)
            progress.server(self._url)
            with runtime.request(self._url, "/api/chat", body, timeout=1200) as r:
                for line in _lines(r, self.stop):
                    progress.end()
                    d = json.loads(line)
                    if d.get("error"):
                        raise RuntimeError(d["error"])
                    m = d.get("message") or {}
                    thinking += m.get("thinking") or ""
                    if m.get("content"):
                        msg["content"] += m["content"]
                        self.emit({"type": "stream_event", "parent_tool_use_id": None, "event": {
                            "type": "content_block_delta", "delta": {"type": "text_delta", "text": m["content"]}}})
                    calls += m.get("tool_calls") or []
        except urllib.error.HTTPError as e:
            text = runtime.error_text(e)
            if e.code == 400 and "think" in text.lower() and self.think:
                progress.end()
                self.think = None                  # a model without this thinking effort: its default
                return self.ask()
            raise RuntimeError(text) from None
        finally:
            progress.end()
        if thinking:
            msg["thinking"] = thinking
        if calls:
            msg["tool_calls"] = [{"function": {"name": str((c.get("function") or {}).get("name") or ""),
                                               "arguments": arguments((c.get("function") or {}).get("arguments"))}}
                                 for c in calls]
        return msg

    # ---- a message of the user ----------------------------------------------------------------------------------
    def turn(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})
        ok, end = True, ""
        try:
            end = self._steps()
        except Interrupted:
            end = "Stopped."
        except Exception as e:  # noqa: BLE001  (shown in the chat)
            ok, end = False, str(e) or type(e).__name__
        self._close_turn(end if not ok or end == "Stopped." else "")
        self.save()
        self.emit({"type": "result", "subtype": "success" if ok else "error", "is_error": not ok, "result": end})

    def _close_turn(self, note: str) -> None:
        """After a stop or an error every tool call still needs an answer, and the turn an end."""
        last = next((i for i in range(len(self.messages) - 1, -1, -1) if self.messages[i].get("tool_calls")), None)
        if last is not None:
            missing = self.messages[last]["tool_calls"][len(self.messages) - last - 1:] \
                if all(m.get("role") == "tool" for m in self.messages[last + 1:]) else []
            for c in missing:
                self.messages.append({"role": "tool", "tool_name": c["function"]["name"], "content": "Not done."})
        if note and self.messages[-1].get("role") != "assistant":
            self.messages.append({"role": "assistant", "content": f"[{note}]"})

    def _steps(self) -> str:
        failed, times = "", 0
        for _ in range(MAX_STEPS):
            msg = self.ask()
            if not msg["content"].strip() and not msg.get("tool_calls"):
                raise RuntimeError("The model gave an empty answer. Send the message again or say it in other words.")
            self.messages.append(msg)
            calls = msg.get("tool_calls") or []
            ids = [f"t{uuid.uuid4().hex[:12]}" for _ in calls]
            blocks = [{"type": "text", "text": msg["content"]}] if msg["content"].strip() else []
            for tid, c in zip(ids, calls):
                name, args = self._target(c["function"])
                blocks.append({"type": "tool_use", "id": tid, "name": f"mcp__hertzon__{name}", "input": args})
            self.emit({"type": "assistant", "parent_tool_use_id": None, "message": {"content": blocks}})
            if not calls:
                return ""
            pictures: list[str] = []
            for tid, c in zip(ids, calls):
                text, images, ok = self.do(c["function"])
                link = ""
                if ok and self._target(c["function"])[0] == "report_issue":
                    text, link = issue_link(text)
                self.messages.append({"role": "tool", "tool_name": c["function"]["name"], "content": clip(text)})
                pictures += images
                self.emit({"type": "user", "message": {"content": [
                    {"type": "tool_result", "tool_use_id": tid, "content": text[:2000], "is_error": not ok}]}})
                if link:
                    self.emit({"type": "assistant", "parent_tool_use_id": None, "message": {"content": [
                        {"type": "text", "text": f"[Open the prepared issue on GitHub]({link})"}]}})
                key = "" if ok else json.dumps(c["function"], sort_keys=True)
                times = times + 1 if key and key == failed else 1
                failed = key
                if failed and times >= SAME_ERROR:
                    raise RuntimeError(f"The model repeated a failing call of {self._target(c['function'])[0]} "
                                       f"{times} times: {text[:300]}")
            if pictures and self.model.vision:
                for m in self.messages:                       # one picture at a time: the newest
                    m.pop("images", None)
                self.messages.append({"role": "user", "content": PICTURE,
                                      "images": pictures[-1:]})
        raise RuntimeError(f"Stopped after {MAX_STEPS} steps. Send a message to go on.")

    # ---- tools --------------------------------------------------------------------------------------------------
    def _target(self, f: dict) -> tuple[str, dict]:
        """The Hertzon tool behind a call (use_tool names another one)."""
        name, args = f["name"], f["arguments"]
        if name == "use_tool":
            return str(args.get("name") or "use_tool"), arguments(args.get("arguments"))
        return name, args

    def do(self, f: dict) -> tuple[str, list[str], bool]:
        name, args = self._target(f)
        if name == "tool_info":
            t = self.mcp.tools.get(str(args.get("name")))
            if t is None:
                return f"Error: no tool {args.get('name')!r}. Tools: {', '.join(self.more)}", [], False
            return json.dumps({"name": t["name"], "description": t["description"], "arguments": t["inputSchema"]},
                              ensure_ascii=False), [], True
        if name not in self.mcp.tools:
            return f"Error: no tool {name!r}. Further tools: {', '.join(self.more)}", [], False
        args, note = smaller(name, args)
        text, images, ok = self.mcp.tool(name, args)
        text += note if ok else ""
        if ok and name == "run_simulation":
            text = self._wait(text, args)
        return text, images, ok

    def _wait(self, text: str, args: dict) -> str:
        """Follow a started analysis to its end without the model."""
        try:
            started = json.loads(text[:text.rindex("}") + 1] if "}" in text else text)
        except ValueError:
            started = {}
        if not (isinstance(started, dict) and started.get("started")):
            return text
        ask = {k: args[k] for k in ("path", "project", "design", "setup", "sweep", "parametric", "optimization")
               if k in args and k in (self.mcp.tools["get_status"]["inputSchema"].get("properties") or {})}
        while True:
            status, _, ok = self.mcp.tool("get_status", {**ask, "wait_seconds": 60})
            m = re.search(r'"state":\s*"(\w+)"', status)
            if not ok or m is None or m[1] not in WAITING:
                return f"{text}\nThe analysis has ended. Status:\n{status}"
            time.sleep(0.2)

    def save(self) -> None:
        f = session_file(self.session)
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp")
        kept = [{k: v for k, v in m.items() if k != "images"} for m in self.messages]
        tmp.write_text(json.dumps({"model": self.model.tag, "messages": kept}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, f)


def _lines(r, stop: threading.Event):
    """The lines of a streamed answer; Interrupted as soon as the user stops, also while the model still reads. The
    server ends the answer when the connection closes."""
    q: queue.Queue = queue.Queue()

    def read():
        try:
            for line in r:
                q.put(line)
            q.put(None)
        except Exception as e:  # noqa: BLE001
            q.put(e)
    threading.Thread(target=read, daemon=True).start()
    while True:
        if stop.is_set():
            _hang_up(r)
            raise Interrupted
        try:
            x = q.get(timeout=0.1)
        except queue.Empty:
            continue
        if x is None:
            return
        if isinstance(x, Exception):
            raise RuntimeError(f"The model server broke off: {x}")
        if x.strip():
            yield x


def _hang_up(r) -> None:
    import socket
    try:
        r.fp.raw._sock.shutdown(socket.SHUT_RDWR)      # close() alone would wait for the reading thread
    except (AttributeError, OSError):
        pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mcp-config", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--system", default="")
    ap.add_argument("--resume")
    ap.add_argument("--owner", type=int, default=0)
    a = ap.parse_args(argv)
    for s in (sys.stdin, sys.stdout):
        s.reconfigure(encoding="utf-8")
    stop = threading.Event()
    inbox: queue.Queue = queue.Queue()

    def read():
        for line in sys.stdin:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if m.get("type") == "control_request":
                stop.set()
            elif m.get("type") == "user":
                inbox.put("".join(p.get("text", "") for p in m["message"]["content"]))
        stop.set()
        inbox.put(None)
    threading.Thread(target=read, daemon=True).start()
    spec = json.loads(Path(a.mcp_config).read_text(encoding="utf-8"))["mcpServers"]["hertzon"]
    mcp = Mcp(spec, stop)
    agent = Agent(mcp, a.model, a.system, a.resume, a.owner)
    agent.emit({"type": "system", "subtype": "init", "model": a.model})
    while (text := inbox.get()) is not None:
        stop.clear()
        agent.turn(text)
    mcp.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
