"""Record the AI chat at work in the Hertzon window, for the website:

    python site/tools/record_ai_chat.py OUT_DIR --ask "Design a ..." [--agent local|claude] [--model TAG] [--theme light]

Opens a Hertzon window with an empty project, types the prompt into the AI Chat and photographs the window (no screen
recording permission needed) whenever it changed, until the agent has finished. Nothing is staged: the agent, the solver
runs and the times are real. OUT_DIR gets frames/*.jpg, frames.json (seconds since the prompt was sent, status of the
chat) and log.json (the chat with its times). The settings of the installed Hertzon are neither read nor changed.
Models of the local AI are taken from ~/.hertzon (or HERTZON_HOME).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    ap.add_argument("--ask", action="append", required=True, help="a prompt; several are sent one after the other")
    ap.add_argument("--agent", default="local")
    ap.add_argument("--model", default="", help="model of the agent (default: its first ready one)")
    ap.add_argument("--theme", default="light")
    ap.add_argument("--size", default="1600x1000")
    ap.add_argument("--chat-width", type=int, default=430)
    ap.add_argument("--fps", type=float, default=6)
    ap.add_argument("--minutes", type=float, default=20)
    ap.add_argument("--pause", type=float, default=2, help="seconds between the end of an answer and the next prompt")
    ap.add_argument("--project", default="PatchAntenna")
    a = ap.parse_args()
    a.out = a.out.resolve()
    frames = a.out / "frames"
    frames.mkdir(parents=True, exist_ok=False)
    os.environ["HERTZON_NO_UPDATE_CHECK"] = "1"

    # settings of this recording only
    from PySide6 import QtCore
    native = QtCore.QSettings
    ini = str(a.out / "settings.ini")

    class Settings(native):
        def __init__(self, *args):
            super().__init__(ini, native.IniFormat) if args and all(isinstance(x, str) for x in args) \
                else super().__init__(*args)
    QtCore.QSettings = Settings

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Hertzon")
    app.setStyle("Fusion")
    from hertzon.gui import theme
    s = Settings("Hertzon", "Hertzon")
    s.setValue(theme.SETTING, a.theme)
    s.setValue("ai/chat_enabled", True)
    s.setValue("ai/chat_warned", True)
    s.setValue("ai/chat_agent", a.agent)
    if a.model:
        s.setValue("ai/local_model" if a.agent == "local" else "ai/chat_model", a.model)
    s.sync()
    theme.apply(app, a.theme)
    from hertzon.gui.main_window import MainWindow
    win = MainWindow()
    win.maybe_save = lambda *args, **kw: True
    w, h = map(int, a.size.split("x"))
    win.move(0, 0)
    win.resize(w, h)
    win.show()
    t0 = [time.monotonic()]
    seen, log = [""], []

    def shot(force=False) -> None:
        pm = win.grab()
        img = pm.toImage()
        key = hashlib.md5(bytes(img.constBits())).hexdigest()
        if key == seen[0] and not force:
            return
        seen[0] = key
        name = f"{len(log):05d}.jpg"
        img.save(str(frames / name), "JPG", 93)
        log.append({"t": round(time.monotonic() - t0[0], 3), "f": name, "status": panel.status})

    def spin(sec: float, record=True) -> None:
        end = time.monotonic() + sec
        nxt = 0.0
        while time.monotonic() < end:
            app.processEvents()
            if record and time.monotonic() >= nxt:
                nxt = time.monotonic() + 1 / a.fps
                shot()
            time.sleep(0.005)

    project = a.out / f"{a.project}.hzn"
    if project.exists():
        win.file_open(str(project))
    else:
        win.set_project(win._empty_project(name=a.project))
        win.doc.project.path = str(project)
        win.file_save()
    dock = win._make_ai_chat()
    win.show_ai_chat(True)
    panel = dock.widget()
    win.resizeDocks([dock], [a.chat_width], Qt.Horizontal)
    spin(2, record=False)
    if a.model and panel.chosen_model() != a.model:
        raise SystemExit(f"{a.model} is not ready, the chat would use {panel.chosen_model()}")
    print("agent", panel.current.agent, "model", panel.chosen_model(), "project", win.doc.project.path, flush=True)

    events = []
    end = time.monotonic() + 60 * a.minutes
    for n, ask in enumerate(a.ask):
        for i in range(0, len(ask), 2):                    # typed at reading speed
            panel.input.setPlainText(ask[:i + 2])
            spin(0.03)
        spin(0.5)
        if n == 0:
            off = time.monotonic() - t0[0]
            for e in log:
                e["t"] = round(e["t"] - off, 3)
            t0[0] += off
        chat = panel.current
        view, start, stop = panel.current.view, panel.current.view.tool_start, panel.current.view.tool_end

        def on_start(tid, label, summary, parent, ok=None, start=start):
            events.append({"t": round(time.monotonic() - t0[0], 2), "tool": label, "args": summary})
            return start(tid, label, summary, parent, ok)

        def on_end(tid, ok, summary, stop=stop):
            events.append({"t": round(time.monotonic() - t0[0], 2), "end": ok, "summary": summary})
            return stop(tid, ok, summary)
        if n == 0:
            view.tool_start, view.tool_end = on_start, on_end
        events.append({"t": round(time.monotonic() - t0[0], 2), "user": ask})
        panel.send()
        spin(1)
        while panel.status in ("working", "solving", "waiting") and time.monotonic() < end:
            spin(0.2)
        events.append({"t": round(time.monotonic() - t0[0], 2), "status": panel.status})
        print(events[-1], flush=True)
        spin(a.pause)
    shot(True)
    (a.out / "frames.json").write_text(json.dumps(log))
    (a.out / "log.json").write_text(json.dumps({"events": events, "chat": chat.to_dict().get("log"),
                                                "model": panel.chosen_model()}, indent=1, default=str))
    win.file_save()
    print(len(log), "frames,", log[-1]["t"], "s", flush=True)
    win.close()
    app.processEvents()
    return 0


if __name__ == "__main__":
    sys.exit(main())
