"""Local AI with a real model, the way a user meets it:  python tests/local_ai_check.py [--model TAG] [--ask TEXT]

Opens the window, clicks "Download and Set Up", asks the new chat something that needs a Hertzon tool, starts an
analysis (the model has to give its memory back), closes the window (the model server has to end) and removes
everything again. No pytest test: it downloads Ollama (0.2 to 1.8 GB) and the model. .github/workflows/local-ai.yml runs
it on Windows, macOS and Linux when hertzon/localai or hertzon/gui/local_ai.py changes.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
T0 = time.monotonic()


def say(text: str) -> None:
    print(f"[{time.monotonic() - T0:6.0f} s] {text}", flush=True)


def wait(app, done, minutes: float, what: str, state=lambda: "") -> None:
    """Run the window until done(); print state() when it changes, at most every 15 seconds."""
    end, last, seen = time.monotonic() + 60 * minutes, 0.0, ""
    while not done():
        app.processEvents()
        time.sleep(0.02)
        if time.monotonic() - last > 15 and state() != seen:
            last, seen = time.monotonic(), state()
            say(seen)
        if time.monotonic() > end:
            raise SystemExit(f"{what}: not finished after {minutes:g} minutes ({state()})")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="qwen3.5:2b", help="any model of Ollama's library that can call tools")
    ap.add_argument("--ask", default="What are the designs of the open project called? Look with get_project.")
    ap.add_argument("--minutes", type=float, default=25, help="longest time for the download and for the answer")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    os.environ["HERTZON_HOME"] = tempfile.mkdtemp(prefix="hertzon-local-ai-")
    sys.path.insert(0, str(ROOT))

    from hertzon.localai import runtime
    from hertzon.net import use_os_certificates
    use_os_certificates()
    m = runtime.model(a.model) or runtime.Model(a.model, a.model, 3e9, 0, 32768, "", "")
    runtime.MODELS = (dataclasses.replace(m, min_ram=0),)          # the only choice of the dialog
    say(f"{runtime.system()}, {runtime.total_ram():.0f} GB of memory, {os.cpu_count()} processors, {m.tag}")

    from PySide6.QtWidgets import QApplication
    app = QApplication([])
    from hertzon.gui.main_window import MainWindow
    from hertzon.gui.local_ai import open_setup
    win = MainWindow()
    win.maybe_save = lambda *args, **kw: True
    kept = {k: win.settings.value(k) for k in win.settings.allKeys() if k.startswith("ai/")}
    win.settings.setValue("ai/chat_warned", True)
    try:
        win.show()
        project = Path(os.environ["HERTZON_HOME"]) / "Check.hzn"
        project.write_bytes((ROOT / "examples" / "Microstrip.hzn").read_bytes())
        win.file_open(str(project))

        d = open_setup(win)
        d.go.click()
        wait(app, lambda: d.worker is None, a.minutes, "setup", d.status.text)
        say(d.status.text())
        assert d.status.text().startswith("✓") and runtime.ready() == [m.tag]
        server = runtime._server_info()["pid"]

        panel = win._make_ai_chat().widget()
        assert panel.current.agent == "local" and panel.chosen_model() == m.tag
        panel.input.setPlainText(a.ask)
        panel.send()
        wait(app, lambda: panel.status not in ("working", "solving"), a.minutes, "answer",
             lambda: f"{panel.status}: " + json.dumps(panel.current.log[-1], ensure_ascii=False)[:300])
        calls = [c for e in panel.current.log if e["t"] == "tools" for c in e["calls"]]
        for e in panel.current.log:
            say(json.dumps(e, ensure_ascii=False))
        assert panel.status != "error" and any(c["ok"] for c in calls)

        # a local analysis: the model gives its memory back first
        def loaded() -> list:
            with runtime.request(runtime.running(), "/api/ps") as r:
                return json.load(r).get("models") or []
        assert loaded()
        ended = []
        win.solver.finished.connect(lambda key, ok: ended.append((key, ok)))
        win.analyze([win.des.setups[0].name])
        assert win.solver.busy and not loaded()
        wait(app, lambda: ended, 15, "analysis")
        say(f"analysis: {ended}")
        assert ended[0][1]

        # the next message loads the model again, and the chat shows it
        shown, view = [], panel.current.view
        real = view.progress
        view.progress = lambda text, done=0, total=0: (shown.append((text, done, total)), real(text, done, total))
        panel.input.setPlainText("Thank you. Answer with one word.")
        panel.send()
        wait(app, lambda: panel.status not in ("working", "solving"), a.minutes, "second answer")
        loading = [s for s in shown if s[0].startswith("Loading")]
        say(f"loading shown {len(loading)} times, in GB: {[(round(d / 1e9, 1), round(t / 1e9, 1)) for _, d, t in loading]}")
        assert panel.status != "error" and loading and view._progress is None

        import psutil
        win.close()
        app.processEvents()
        assert not psutil.pid_exists(server) and runtime.running() is None
        left = [p.info["exe"] for p in psutil.process_iter(["exe"])
                if p.info["exe"] and str(runtime.home()) in p.info["exe"]]
        assert not left, left
        runtime.remove()
        assert not runtime.home().exists()
        say("Local AI works; the model server has ended and everything is removed")
        return 0
    finally:
        for k in [k for k in win.settings.allKeys() if k.startswith("ai/")]:
            win.settings.remove(k)
        for k, v in kept.items():
            win.settings.setValue(k, v)
        runtime.stop()


if __name__ == "__main__":
    sys.exit(main())
