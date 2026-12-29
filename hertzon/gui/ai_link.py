"""Tools > AI Assistants: the live link for the Hertzon MCP server and the client registration dialog.

With the link on, the window listens on 127.0.0.1 (random port, random token in
~/.hertzon/links/<pid>.json, readable only by this user). The MCP server started by Claude Code,
Codex or VS Code then edits the open project through this window (with undo) and queues analyses
in its solve manager, so everything the assistant does is visible here.
"""
from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFontDatabase, QGuiApplication, QKeySequence
from PySide6.QtNetwork import QHostAddress, QTcpServer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QMessageBox,
                               QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from ..mcp import clients
from ..mcp.live import link_dir
from . import theme
from .ai_animation import AiAnimation

#: only read a few values of the window: answered at once, also while it computes. Without an answer to "hello" the
#: MCP server takes the window for gone and opens another one.
QUICK = ("hello", "animation_status")


def removed_clients(settings) -> list[str]:
    """Assistants the user removed Hertzon from in the dialog; the live link does not register those again."""
    v = settings.value("ai/removed", [])
    return [v] if isinstance(v, str) else list(v or [])


def show_restart_note(win, keys: list[str]) -> None:
    """The assistants read their server list only when they start: say what to restart, per assistant."""
    names = ", ".join(clients.TITLES[k] for k in keys)
    steps = "\n\n".join(clients.RESTART[k] for k in keys)
    win.msgs.add("info", f"Hertzon server registered for {names}; restart the assistant to use Hertzon there")
    QMessageBox.information(win, "AI Assistants",
                            f"Hertzon is now registered for {names}.\n\nTo use it, restart the assistant:\n\n{steps}"
                            "\n\nThen ask it, for example: \"Are you connected to Hertzon?\"")


class AiLink(QObject):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.server: QTcpServer | None = None
        self.token = ""
        self.file: Path | None = None
        self._busy = False
        self._bufs: dict = {}
        self.animation = AiAnimation(win)

    @property
    def running(self) -> bool:
        return self.server is not None

    def start(self, auto_register: bool = True) -> bool:
        if self.server is not None:
            return True
        srv = QTcpServer(self)
        if not srv.listen(QHostAddress.LocalHost, 0):
            self.win.msgs.add("error", f"AI assistant link: cannot listen ({srv.errorString()})")
            return False
        srv.newConnection.connect(self._on_connection)
        self.server = srv
        self.token = secrets.token_hex(16)
        d = link_dir()
        d.mkdir(parents=True, exist_ok=True)
        self.file = d / f"{os.getpid()}.json"
        self.file.write_text(json.dumps({"port": srv.serverPort(), "token": self.token, "pid": os.getpid(),
                                         "started": time.time()}), encoding="utf-8")
        try:
            os.chmod(self.file, 0o600)
        except OSError:
            pass
        self.win.msgs.add("info", "AI assistant link on: MCP clients can work in this window")
        if auto_register:
            QTimer.singleShot(0, self._auto_register)
        return True

    def _auto_register(self) -> None:
        skip = removed_clients(self.win.settings)
        try:
            done = clients.auto_register(skip)
        except Exception as e:  # noqa: BLE001
            self.win.msgs.add("warning", f"AI assistants: registering the Hertzon server failed ({e})")
            return
        if done:
            show_restart_note(self.win, done)

    def stop(self) -> None:
        if self.server is not None:
            self.server.close()
            self.server.deleteLater()
            self.server = None
        if self.file is not None:
            try:
                self.file.unlink(missing_ok=True)
            except OSError:
                pass
            self.file = None

    # ---- transport ----------------------------------------------------------------------------
    def _on_connection(self) -> None:
        while self.server is not None and self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            self._bufs[sock] = b""
            sock.readyRead.connect(lambda s=sock: self._on_read(s))
            sock.disconnected.connect(lambda s=sock: (self._bufs.pop(s, None), s.deleteLater()))

    def _on_read(self, sock) -> None:
        self._bufs[sock] = self._bufs.get(sock, b"") + bytes(sock.readAll())
        if b"\n" not in self._bufs[sock]:
            return
        from .busy import building
        quick = self._quick(self._bufs[sock])
        if not quick and (getattr(self.win.doc, "busy", False) or building()):
            # the window waits for a worker thread (the model is built, a plot computed: gmsh and the field kernels
            # are used by one thread at a time): answer when it is done
            QTimer.singleShot(50, lambda s=sock: self._on_read(s) if s in self._bufs else None)
            return
        line = self._bufs[sock].split(b"\n", 1)[0]
        self._bufs[sock] = b""
        try:
            req = json.loads(line.decode("utf-8"))
            if not secrets.compare_digest(str(req.get("token", "")), self.token):
                raise PermissionError("bad token")
            if quick:                            # may arrive while another request is handled: leaves _busy alone
                res = {"ok": True, "result": self.handle(req["cmd"], req.get("args") or {})}
            else:
                if self._busy:
                    raise RuntimeError("Hertzon is busy with another request; try again")
                if self.animation.running:       # its event loop runs, but the model must not change under it
                    raise RuntimeError("Hertzon is computing or saving an animation; wait for it with "
                                       "animate_field_plot(action='status')")
                self._busy = True
                try:
                    res = {"ok": True, "result": self.handle(req.get("cmd", ""), req.get("args") or {})}
                finally:
                    self._busy = False
        except Exception as e:  # noqa: BLE001
            res = {"ok": False, "error": f"{e}"}
        if sock not in self._bufs:               # the client gave up meanwhile
            return
        sock.write((json.dumps(res, default=str) + "\n").encode("utf-8"))
        sock.flush()
        sock.disconnectFromHost()

    @staticmethod
    def _quick(buf: bytes) -> bool:
        if len(buf) > 1000:                      # a project, not one of the short questions
            return False
        try:
            return json.loads(buf.split(b"\n", 1)[0].decode("utf-8")).get("cmd") in QUICK
        except (ValueError, AttributeError):
            return False

    # ---- commands -----------------------------------------------------------------------------
    def handle(self, cmd: str, a: dict):
        w, doc = self.win, self.win.doc
        if cmd == "hello":
            sv = w.solver
            return {"path": doc.project.path, "name": doc.project.name, "design": doc.design_name,
                    "designs": [d.name for d in doc.project.designs], "dirty": doc.dirty,
                    "solving": sv.job.key if sv.busy and sv.job else None, "queue": [j.key for j in sv.queue],
                    "pid": os.getpid()}
        if cmd == "get_project":
            return {"path": doc.project.path, "design": doc.design_name, "project": doc.project.to_dict()}
        if cmd == "set_project":
            doc.checkpoint()
            doc._restore(a["project"])
            des = a.get("design")
            if des and des != doc.design_name and any(d.name == des for d in doc.project.designs):
                doc.set_design(des)
            w.msgs.add("info", f"AI assistant: {a.get('label') or 'changed the project'} (Ctrl+Z to undo)")
            return {"errors": dict(doc.errors)}
        if cmd == "set_sources":
            # MCP set_sources: as Edit Sources in the window (one undo step, shown plots and reports follow)
            des = a.get("design")
            if des and des != doc.design_name and any(d.name == des for d in doc.project.designs):
                doc.set_design(des)
            doc.checkpoint()
            w._apply_sources(a.get("sources"), a.get("field_type") or "Total")
            w.msgs.add("info", f"AI assistant: {a.get('label') or 'Edit Sources'} (Ctrl+Z to undo)")
            return {}
        if cmd == "open_project":
            if doc.dirty:
                raise RuntimeError("the window has unsaved changes")
            w.file_open(a["path"])
            return {"path": doc.project.path}
        if cmd == "save":
            path = a.get("path")
            if path:
                if not path.lower().endswith(".hzn"):
                    path += ".hzn"
                w.save_as(path)
                return path
            self._save(always=True)
            return doc.project.path
        if cmd == "solve":
            from ..model.validate import validate
            from .solve import Job
            des = a.get("design") or doc.design_name
            if des != doc.design_name:
                doc.set_design(des)
            if not a.get("sweep") and getattr(doc.design, "kind", "3d") != "circuit":
                bad = [c.message for c in validate(doc.project, doc.design, doc.tess, doc.errors,
                                                        w.solid_overlaps()) if c.level == "error"]
                if bad:
                    raise RuntimeError("validation failed: " + "; ".join(bad))
            saved = self._save()
            job = Job(doc.project.path, des, a.get("setup") or "", mesh_only=bool(a.get("mesh_only")),
                      sweep=a.get("sweep") or "", optimization=a.get("optimization") or "",
                      parametric=a.get("parametric") or "")
            w.solver.submit(job)
            w.project_tree.rebuild()
            return {"key": job.key, **saved}
        if cmd == "open_report":
            # MCP set_report(open=true): the report as a tab of the window
            des = a.get("design") or doc.design_name
            if des != doc.design_name:
                doc.set_design(des)
            if not any(r.name == a["name"] for r in doc.design.reports):
                raise RuntimeError(f"no report named {a['name']!r}")
            w.open_report(a["name"])
            return {"opened": a["name"]}
        if cmd == "capture":
            # MCP show_result: a picture of a report, a field plot, the 3D view or a Solutions tab, drawn by the
            # widgets of this window (an open report tab and the 3D view as they are shown)
            import base64
            from . import capture
            des = a.get("design") or doc.design_name
            if des != doc.design_name:
                doc.set_design(des)
            size = tuple(a["size"]) if a.get("size") else None
            what = a.get("what")
            shown = True
            if what == "report":
                shown = a["name"] in w.report_tabs
                png = capture.report_png(doc, a["name"], w.report_tabs.get(a["name"]), size)
            elif what == "solutions":
                shown = False
                png = capture.solutions_png(doc, a.get("setup"), a.get("tab") or "Convergence", size)
            elif what in ("field_plot", "view"):
                png = capture.view_png(w, a.get("name") if what == "field_plot" else None, size)
            else:
                raise RuntimeError("what is report, field_plot, view or solutions")
            return {"png": base64.b64encode(png).decode("ascii"), "shown": shown and size is None}
        if cmd == "animate":
            # MCP animate_field_plot: Animate and Export GIF of the window; runs on, followed by animation_status
            return self.animation.start(a)
        if cmd == "animation_control":
            return self.animation.control(a)
        if cmd == "animation_status":
            return self.animation.status()
        if cmd == "cloud":
            return self._cloud(a)
        if cmd == "queue":
            sv = w.solver
            return {"running": sv.job.key if sv.busy and sv.job else None, "queued": [j.key for j in sv.queue]}
        if cmd == "abort":
            sv, key = w.solver, a.get("key", "")
            if sv.busy and sv.job and sv.job.key == key:
                sv.abort()
                return {"aborted": True}
            if any(j.key == key for j in sv.queue):
                sv.remove(key)
                return {"removed_from_queue": True}
            return {"aborted": False}
        if cmd == "tuning":
            # derivative tuning model of a solved setup (MCP compute_tuning)
            from .solve import Job
            from .trees import solution_state
            des = a.get("design") or doc.design_name
            if des != doc.design_name:
                doc.set_design(des)
            if solution_state(doc, a["setup"]) != "done":
                raise RuntimeError(f"analyze {a['setup']} first (with the current design)")
            if not doc.project.path:
                raise RuntimeError("save the project first")
            if doc.dirty:
                w.file_save()
            job = Job(doc.project.path, des, a["setup"], tuning=a["tuning"])
            w.solver.submit(job)
            return {"key": job.key}
        if cmd == "apply_evaluation":
            # an optimization result into the design (MCP apply_optimization), as Apply to Design
            des = a.get("design") or doc.design_name
            if des != doc.design_name:
                doc.set_design(des)
            row = a["row"]
            w.apply_evaluation(a["optimization"], row, f"evaluation {row.get('eval')} of {a['optimization']} "
                                                       "(AI assistant)")
            return {"applied": row.get("variables")}
        if cmd == "analyze_circuit":
            # a circuit is solved at once in the window (MCP run_simulation on a circuit design)
            import time as _time
            from ..solver.circuit import CircuitError, run_setup
            des = a.get("design") or doc.design_name
            if des != doc.design_name:
                doc.set_design(des)
            saved = self._save()
            if not w._solve_cross_sections():
                raise RuntimeError("the cross-sections of the full-wave line model could not be solved")
            out = {}
            for s in a.get("setups") or [x.name for x in doc.design.setups]:
                t = _time.time()
                try:
                    _, warns = run_setup(doc.project, doc.design, doc.design.setup(s))
                except CircuitError as e:
                    w.msgs.add("error", f"{des} {s}: {e}")
                    raise RuntimeError(f"{s}: {e}") from None
                for m in warns:
                    w.msgs.add("warning", f"{des}: {m}")
                w.msgs.add("info", f"{des} {s}: circuit solved in {_time.time() - t:.2f} s (AI assistant)")
                out[s] = {"state": "done", "seconds": round(_time.time() - t, 2), **({"warnings": warns} if warns else {})}
            w.project_tree.rebuild()
            w._refresh_reports()
            return {**out, **saved}
        raise RuntimeError(f"unknown command {cmd!r}")

    def _save(self, always: bool = False) -> dict:
        """Save before a run: the solver reads the project file. A project without a file gets one, without a
        dialog (nobody may sit at the window); the answer then names it as "saved_as"."""
        w, doc = self.win, self.win.doc
        if not doc.project.path:
            try:
                return {"saved_as": w.save_untitled()}
            except OSError as e:
                raise RuntimeError(f"the new project could not be saved ({e}); call save_project with a path in a "
                                   "folder that can be written") from None
        if doc.dirty or always:
            w.file_save()
        return {}

    def _cloud(self, a: dict) -> dict:
        """MCP cloud: where this window solves, the cloud offers with prices, a server of its own, its deletion."""
        from ..remote import keystore
        from ..remote.cloud import CloudHost, providers
        w = self.win
        s = w.settings
        get = keystore.getter(s)
        action = a.get("action", "status")
        prov = providers.current(get)
        if action == "use":
            target = a.get("target", "cloud")
            if target not in ("local", "remote", "cloud", "settings"):
                raise RuntimeError("target is local, remote, cloud or settings")
            if target == "cloud" and not providers.configured(get):
                raise RuntimeError("no cloud provider is set up: the user enters it in Tools > Options > Cloud")
            if target == "remote" and not w._remote_label():
                raise RuntimeError("no remote computer is set up: Tools > Options > Remote")
            if w.solver.busy or w.solver.queue:
                raise RuntimeError("this window is solving; change the target when its queue is empty")
            w.solve_target = None if target == "settings" else target
            if "own_server" in a:
                w.cloud_slot = f"w{os.getpid()}-{id(w):x}" if a.get("own_server") else ""
            if "server_type" in a:
                w.cloud_type = str(a.get("server_type") or "")
            w.apply_hpc_settings()
            r = w.solver.remote
            w.msgs.add("info", "AI assistant: analyses of this window run "
                       + ("on this computer" if r is None else f"on {r.address}"))
        elif action == "stop":
            cloud = getattr(w, "_cloud", None)
            if w.solver.busy and isinstance(w.solver.remote, CloudHost):
                raise RuntimeError("this window is solving on the server; wait or abort first")
            if not getattr(w, "cloud_slot", ""):
                raise RuntimeError("this window uses the server all windows share; it is deleted when the last "
                                   "window using it is done (or by the user: Delete Cloud Servers)")
            deleted = bool(cloud and cloud[1].delete("deleted by an AI assistant (MCP cloud stop)"))
            return {"deleted": deleted}
        elif action != "status" and action != "offers":
            raise RuntimeError("action is status, offers, use or stop")
        stype, loc = providers.placement(get, prov)
        stype = getattr(w, "cloud_type", "") or stype
        r = w.solver.remote
        out = {"solves_on": "local" if r is None else ("cloud" if isinstance(r, CloudHost) else "remote"),
               "solves_on_label": "this computer" if r is None else r.address,
               "remote_computer": w._remote_label() or None,
               "cloud": {"provider": providers.SHORT[prov], "configured": providers.configured(get),
                         "tested": prov not in providers.UNTESTED, "server_type": stype, "location": loc,
                         "own_server": bool(getattr(w, "cloud_slot", "")),
                         "idle_min": float(s.value("cloud/idle_min", 30))}}
        cloud = getattr(w, "_cloud", None)
        st = cloud[1].state() if cloud else {}
        out["cloud"]["server"] = {"name": st.get("name"), "running": True} if st else None
        if action == "offers":
            if not providers.configured(get):
                raise RuntimeError("no cloud provider is set up: the user enters it in Tools > Options > Cloud")
            client, _, _ = providers.from_settings(get)
            types = client.server_types(loc)
            currency = "USD" if prov in ("aws", "azure", "gcp") else "EUR"
            out["offers"] = [{"name": t["name"], "cores": t.get("cores"), "memory_gb": t.get("memory"),
                              "dedicated": t.get("dedicated"), "price_per_hour": t.get("price"),
                              "currency": t.get("currency") or currency} for t in types]
        return out


GREEN = "#2b8a4b"                     # found, registered


def _muted(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setStyleSheet(theme.css(f"color: {theme.MUTED};"))
    return lab


def _bold(w, larger: int = 0):
    f = w.font()
    f.setBold(True)
    if larger and f.pointSize() > 0:
        f.setPointSize(f.pointSize() + larger)
    w.setFont(f)
    return w


class _Card(QFrame):
    """A section of the dialog: a surface with a thin frame, rows in it separated by lines."""

    def __init__(self):
        super().__init__()
        self.setObjectName("Card")
        self.setStyleSheet(theme.css(f"QFrame#Card {{ background: palette(base); border: 1px solid {theme.LINE}; "
                                     "border-radius: 8px; }"))
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(16, 14, 16, 8)
        self.lay.setSpacing(0)

    def head(self, box: QWidget, text: str, badge: str = "") -> None:
        """The title or a switch with what it means below; rows start where the text of the title does."""
        self.indent = 22 if isinstance(box, QCheckBox) else 0
        row = QHBoxLayout()
        row.addWidget(_bold(box))
        if badge:
            b = QLabel(badge)
            colours = f"background: {theme.WINDOW}; color: {theme.MUTED};" if badge == "optional" else \
                f"background: {theme.GOLD_BG}; color: #7a5610;"
            b.setStyleSheet(theme.css(colours + " border-radius: 4px; padding: 1px 7px;"))
            row.addSpacing(4)
            row.addWidget(b)
        row.addStretch(1)
        self.lay.addLayout(row)
        note = _muted(text)
        note.setContentsMargins(self.indent, 4, 0, 10)
        self.lay.addWidget(note)

    def rule(self) -> None:
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(theme.css(f"background: {theme.LINE}; border: none;"))
        self.lay.addWidget(line)

    def row(self, name: str, note: str, *right: QWidget) -> None:
        self.rule()
        w = QWidget()
        w.setMinimumHeight(46 if note else 40)
        h = QHBoxLayout(w)
        h.setContentsMargins(self.indent, 5, 0, 5)
        h.setSpacing(8)
        names = QVBoxLayout()
        names.setSpacing(1)
        names.addStretch(1)
        names.addWidget(QLabel(name))
        if note:
            names.addWidget(_muted(note))
        names.addStretch(1)
        h.addLayout(names, 1)
        for r in right:
            h.addWidget(r, 0, Qt.AlignVCenter)
        self.lay.addWidget(w)


def _state(lab: QLabel, text: str, on: bool) -> None:
    lab.setText(f"●  {text}" if on else text)
    lab.setStyleSheet(theme.css(f"color: {GREEN if on else theme.MUTED};"))


def _button(text: str, slot, tip: str = "") -> QPushButton:
    b = QPushButton(text)
    b.setAutoDefault(False)                       # Enter closes the dialog, it does not register anything
    b.setToolTip(tip)
    b.setMinimumWidth(92)
    b.clicked.connect(lambda _=False: slot())
    return b


class AiAssistantsDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self._quiet = False
        self.setWindowTitle("AI Assistants (MCP)")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(14)
        top = QVBoxLayout()
        top.setSpacing(4)
        top.addWidget(_bold(QLabel("Work on your design with an AI assistant"), 3))
        top.addWidget(_muted("It builds models, assigns ports and boundaries, runs analyses and reads the results. Ask for "
                             "example: \"Build a 2.45 GHz patch antenna on FR4 and give me S11 and the gain.\""))
        lay.addLayout(top)
        lay.addWidget(self._chat_card())
        lay.addWidget(self._apps_card())
        lay.addWidget(self._manual_card())
        lay.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidget(page)
        self.scroll.setMinimumWidth(page.minimumSizeHint().width() + self.scroll.verticalScrollBar().sizeHint().width())
        outer.addWidget(self.scroll, 1)
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(theme.css(f"background: {theme.LINE}; border: none;"))
        outer.addWidget(line)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.setContentsMargins(20, 10, 20, 10)
        bb.button(QDialogButtonBox.Close).setDefault(True)
        bb.rejected.connect(self.reject)
        outer.addWidget(bb)
        width = 700
        theme.fit_screen(self, width, page.layout().totalHeightForWidth(width) + bb.sizeHint().height() + 1)
        QTimer.singleShot(50, self._refresh)

    def _chat_card(self) -> _Card:
        from . import ai_agents
        from .ai_chat import chat_enabled
        card = _Card()
        self.chat = QCheckBox("Show the AI chat in Hertzon")
        self.chat.setChecked(chat_enabled(self.win.settings))
        self.chat.toggled.connect(self._toggle_chat)
        card.head(self.chat, "A chat beside the model (View > AI Chat). It runs one of these agents on this computer, chosen for "
                             "each new chat. You sign in to the agent yourself; Hertzon never sees your credentials.",
                  "highly experimental")
        found = set(ai_agents.installed())
        self.agents = {}
        for k, a in ai_agents.AGENTS.items():
            st = self.agents[k] = QLabel()
            local = a.kind == "local"
            _state(st, ("Ready" if local else "Installed") if k in found else "Not set up" if local else "Not installed",
                   k in found)
            right = [st]
            if local:
                self.local = _button("Manage…" if k in found else "Set Up…", self._setup_local,
                                     "Download an open language model for the AI Chat that runs on this computer")
                right.append(self.local)
            elif k not in found and a.setup_url:
                right.append(_button("Install…", lambda u=a.setup_url: QDesktopServices.openUrl(QUrl(u)),
                                     f"Open the installation guide: {a.setup_url}"))
            card.row("Claude Code" if a.kind == "claude" else a.short, a.hint, *right)
        return card

    def _apps_card(self) -> _Card:
        card = _Card()
        card.head(QLabel("Use Hertzon from other AI apps"),
                  "Register Hertzon once with your app, restart the app and ask it. That is all it needs: it opens a Hertzon "
                  "window of its own to work in.")
        self.status, self.again, self.action = {}, {}, {}
        for c in clients.CLIENTS:
            st = self.status[c] = QLabel()
            _state(st, "Checking…", False)
            again = self.again[c] = _button("Register Again", lambda c=c: self._do(c, True),
                                            "Write the entry anew, for example after Hertzon was moved")
            again.hide()
            act = self.action[c] = _button("Register", lambda c=c: self._do(c, not self._registered(c)))
            act.setEnabled(False)
            card.row(clients.TITLES[c], "", st, again, act)
        card.rule()
        card.lay.addSpacing(12)
        self.live = QCheckBox("Also let them work in this open window")
        self.live.setChecked(self.win.ai_link.running)
        self.live.toggled.connect(self._toggle_live)
        undo = QKeySequence(QKeySequence.Undo).toString(QKeySequence.NativeText)
        card.head(self.live, f"Their changes to the project shown here appear at once, {undo} undoes them, and analyses run in the "
                             "queue of this window. Registering an app switches this on; switching it on registers the "
                             "installed apps.", "optional")
        return card

    def _manual_card(self) -> _Card:
        card = _Card()
        card.lay.setContentsMargins(10, 8, 16, 8)
        self.manual = QToolButton()
        self.manual.setText("Manual configuration")
        self.manual.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.manual.setArrowType(Qt.RightArrow)
        self.manual.setCheckable(True)
        self.manual.setAutoRaise(True)
        self.manual.setStyleSheet("QToolButton { border: none; background: transparent; padding: 4px; }")
        self.manual.toggled.connect(self._toggle_manual)
        row = QHBoxLayout()
        row.addWidget(_bold(self.manual))
        note = _muted("for other apps, or if registering fails")
        note.setWordWrap(False)
        row.addWidget(note)
        row.addStretch(1)
        card.lay.addLayout(row)
        self.manual_box = QWidget()
        v = QVBoxLayout(self.manual_box)
        v.setContentsMargins(12, 6, 0, 6)
        v.setSpacing(8)
        self.parts = clients.snippet_parts()
        self.which = QComboBox()
        self.which.addItems([p[0] for p in self.parts])
        self.where = _muted("")
        self.where.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.where.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        cp = _button("Copy", lambda: QGuiApplication.clipboard().setText(self.text.toPlainText()))
        row = QHBoxLayout()
        row.addWidget(self.which)
        row.addWidget(self.where, 1)
        row.addWidget(cp)
        v.addLayout(row)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.text.setFixedHeight(self.text.fontMetrics().lineSpacing() * 13)
        v.addWidget(self.text)
        self.manual_box.hide()
        card.lay.addWidget(self.manual_box)
        self.which.currentIndexChanged.connect(self._show_part)
        self._show_part(0)
        return card

    def _show_part(self, i: int) -> None:
        _, where, text = self.parts[i]
        self.where.setText(where)
        self.text.setPlainText(text)

    def _toggle_manual(self, on: bool) -> None:
        self.manual.setArrowType(Qt.DownArrow if on else Qt.RightArrow)
        self.manual_box.setVisible(on)
        if on:                                    # after the layout: show what just opened
            QTimer.singleShot(0, lambda: self.scroll.ensureWidgetVisible(self.manual_box))

    def _registered(self, client: str) -> bool:
        return self.action[client].text() == "Remove"

    def _toggle_chat(self, on: bool) -> None:
        from .ai_chat import warned
        if on and not warned(self.win.settings, self):
            self.chat.blockSignals(True)
            self.chat.setChecked(False)
            self.chat.blockSignals(False)
            return
        self.win.set_ai_chat_enabled(on)

    def _setup_local(self) -> None:
        from .local_ai import open_setup
        self.accept()                             # this dialog is modal, the setup goes on beside the work
        open_setup(self.win)

    def _toggle_live(self, on: bool) -> None:
        self.win.settings.setValue("ai/live_link", on)
        if on:
            self.win.ai_link.start(auto_register=not self._quiet)
            QTimer.singleShot(300, self._refresh)
        else:
            self.win.ai_link.stop()
            self.win.msgs.add("info", "AI assistant link off")

    def _refresh(self) -> None:
        from . import busy

        def ask() -> dict:
            out = {}
            for c in list(self.status):
                try:
                    out[c] = clients.status(c)
                    if out[c] == "not registered" and not clients.installed(c):
                        out[c] = "app not found"
                except Exception as e:  # noqa: BLE001
                    out[c] = f"unknown ({e})"
            return out
        try:
            texts = busy.run(ask)
        except RuntimeError:                      # busy with something else: asked again
            if self.isVisible():
                QTimer.singleShot(1000, self._refresh)
            return
        for c, lab in self.status.items():
            text = texts.get(c, "unknown")
            on = text == "registered"
            _state(lab, text[:1].upper() + text[1:] if len(text) < 30 else "Unknown", on)
            lab.setToolTip(text)
            self.again[c].setVisible(on)
            self.action[c].setText("Remove" if on else "Register")
            self.action[c].setEnabled(True)

    def _do(self, client: str, install: bool) -> None:
        from . import busy
        try:
            msg = busy.run(lambda: (clients.install if install else clients.remove)(client))
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, clients.TITLES[client], str(e))
            self._refresh()
            return
        removed = set(removed_clients(self.win.settings))
        (removed.discard if install else removed.add)(client)
        self.win.settings.setValue("ai/removed", sorted(removed))
        if install:
            keys = [client]
            if not self.live.isChecked():      # the link registers the other installed assistants too
                self._quiet = True
                self.live.setChecked(True)
                self._quiet = False
                skip = set(removed_clients(self.win.settings)) | {client}
                keys += clients.auto_register(skip)
            show_restart_note(self.win, keys)
        else:
            self.win.msgs.add("info", msg)
            QMessageBox.information(self, clients.TITLES[client], msg)
        self._refresh()
