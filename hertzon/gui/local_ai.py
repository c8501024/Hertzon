"""Set up local AI: one button downloads Ollama and a model that fits this computer, starts and tests them. The
window stays usable meanwhile; closing the dialog hides it, the download goes on."""
from __future__ import annotations

import os
import threading
import time

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtWidgets import (QButtonGroup, QDialog, QFrame, QHBoxLayout, QLabel, QMessageBox, QProgressBar,
                               QPushButton, QRadioButton, QVBoxLayout)

from ..localai import runtime
from . import theme


class _Worker(QThread):
    step = Signal(str, float, float)
    ended = Signal(str, float, str)          # tag, tokens per second, error ("" = ready, "cancelled")

    def __init__(self, tag: str, parent: QObject):
        super().__init__(parent)
        self.tag = tag
        self.cancel = threading.Event()
        self._last = 0.0

    def _progress(self, text: str, done: float, total: float) -> None:
        now = time.monotonic()
        if now - self._last > 0.2 or not total or done >= total:
            self._last = now
            self.step.emit(text, done, total)

    def run(self) -> None:
        try:
            speed = runtime.setup(self.tag, self._progress, self.cancel.is_set, os.getpid())
            self.ended.emit(self.tag, speed, "")
        except runtime.Cancelled:
            self.ended.emit(self.tag, 0.0, "cancelled")
        except Exception as e:  # noqa: BLE001  (shown in the dialog)
            self.ended.emit(self.tag, 0.0, str(e) or type(e).__name__)


def _gb(b: float) -> str:
    return f"{b / runtime.GB:.1f}" if b < 10e9 else f"{b / runtime.GB:.0f}"


class LocalAiDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.worker: _Worker | None = None
        self._rate: list[tuple[float, float]] = []
        self.setWindowTitle("Set Up Local AI")
        self.setMinimumWidth(520)
        v = QVBoxLayout(self)
        v.setSpacing(10)
        ram = runtime.total_ram()
        intro = QLabel("An open language model runs on this computer and works in the AI Chat with the Hertzon tools: no "
                       "account, no cost per message, nothing leaves the computer. Hertzon downloads the program "
                       "Ollama and the model, starts them and tests them.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        self.group = QButtonGroup(self)
        best, have = runtime.recommend(ram), runtime.ready()
        for i, m in enumerate(runtime.MODELS):
            tags = [t for t, on in ((f"needs {m.min_ram:.0f} GB of memory", not runtime.fits(m, ram)),
                                    ("recommended for this computer", m is best), ("set up", m.tag in have)) if on]
            b = QRadioButton(f"{m.title}  ·  {_gb(m.download)} GB" + (f"  ({', '.join(tags)})" if tags else ""))
            b.setEnabled(runtime.fits(m, ram))
            b.setChecked(m is best)
            self.group.addButton(b, i)
            v.addWidget(b)
            n = QLabel(f"{m.note} Licence {m.licence}.")
            n.setWordWrap(True)
            n.setContentsMargins(22, 0, 0, 4)
            n.setStyleSheet(theme.css(f"color:{theme.MUTED}"))
            v.addWidget(n)
        text = f"This computer has {ram:.0f} GB of memory. "
        if best is None:
            text += "That is too little for a model that can work with Hertzon."
        else:
            text += ("During an analysis on this computer Hertzon unloads the model, so that the solver has the memory; "
                     "afterwards it is loaded again.")
            if runtime.system()[0] != "darwin":
                text += (" Without a graphics card whose memory holds most of the model, answers take "
                         "very long here.")
        mem = QLabel(text)
        mem.setWordWrap(True)
        v.addWidget(mem)
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(theme.css(f"background:{theme.LINE}"))
        v.addWidget(line)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.hide()
        keep = self.bar.sizePolicy()             # its room is there from the start: nothing jumps or is cut off
        keep.setRetainSizeWhenHidden(True)
        self.bar.setSizePolicy(keep)
        v.addWidget(self.bar)
        row = QHBoxLayout()
        self.remove_btn = QPushButton("Remove…")
        self.remove_btn.setToolTip("Delete Ollama and the models Hertzon downloaded")
        self.remove_btn.clicked.connect(self._remove)
        row.addWidget(self.remove_btn)
        row.addStretch(1)
        self.go = QPushButton("Download and Set Up")
        self.go.setDefault(True)
        self.go.clicked.connect(self._go)
        row.addWidget(self.go)
        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.close)
        row.addWidget(self.close_btn)
        v.addLayout(row)
        self._idle()
        self.resize(560, self.layout().totalHeightForWidth(560))      # Qt alone takes 2/3 of the screen at most

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        self._say(self.status.text())            # the fonts are final now: room for every line

    def _idle(self) -> None:
        run = self.worker is not None
        self.go.setText("Stop" if run else "Download and Set Up")
        self.go.setEnabled(run or (runtime.supported() and self.group.checkedId() >= 0))
        self.close_btn.setText("Hide" if run else "Close")
        self.remove_btn.setEnabled(not run and runtime.home().is_dir())
        for i, m in enumerate(runtime.MODELS):
            self.group.button(i).setEnabled(not run and runtime.fits(m, runtime.total_ram()))
        self.bar.setVisible(run)

    def _say(self, text: str) -> None:
        """Show the status; the window grows when a longer text (an error) needs more lines."""
        self.status.setText(text)
        need = self.layout().totalHeightForWidth(self.width())
        if need > self.height():
            self.resize(self.width(), need)

    def _go(self) -> None:
        if self.worker is not None:
            self.worker.cancel.set()
            self.go.setEnabled(False)
            self._say("Stopping…")
            return
        m = runtime.MODELS[self.group.checkedId()]
        self._rate = []
        self.worker = _Worker(m.tag, self)
        self.worker.step.connect(self._step)
        self.worker.ended.connect(self._ended)
        self._idle()
        self.worker.start()

    def _step(self, text: str, done: float, total: float) -> None:
        if self.worker is None or self.worker.cancel.is_set():
            return
        if not total:
            self.bar.setRange(0, 0)
            self._say(f"{text}…")
            return
        self.bar.setRange(0, 1000)
        self.bar.setValue(int(1000 * min(1.0, done / total)))
        now = time.monotonic()
        if self._rate and done < self._rate[-1][1]:
            self._rate = []
        self._rate = [r for r in self._rate if now - r[0] < 20] + [(now, done)]
        left = ""
        dt, db = now - self._rate[0][0], done - self._rate[0][1]
        if dt > 3 and db > 0:
            s = (total - done) * dt / db
            left = f", about {s / 60:.0f} min left" if s > 90 else ", about a minute left"
        self._say(f"{text}: {_gb(done)} of {_gb(total)} GB{left}")

    def _ended(self, tag: str, speed: float, error: str) -> None:
        if self.worker is not None:
            self.worker.wait()
            self.worker.deleteLater()
        self.worker = None
        self._idle()
        if error == "cancelled":
            self._say("Stopped. The next setup goes on with what is already downloaded.")
        elif error:
            self._say(error)
            self.win.msgs.add("error", f"Local AI: {error}")
            self.show()
        else:
            m = runtime.model(tag)
            text = f"✓ {m.title} is ready ({speed:.0f} tokens per second on this computer)."
            self._say(text)
            self.win.msgs.add("info", f"Local AI: {m.title} is ready")
            self.win.set_ai_chat_enabled(True)
            self.win._make_ai_chat().widget().local_ready(tag, text + " Write your first message below.")
            self.close()

    def _remove(self) -> None:
        if QMessageBox.question(self, "Remove Local AI", "Delete Ollama and all models that Hertzon downloaded "
                                f"({_gb(runtime.disk_used())} GB)? Your chats stay.") != QMessageBox.Yes:
            return
        runtime.remove()
        self._say("Removed.")
        self._idle()


def open_setup(win) -> LocalAiDialog:
    d = getattr(win, "_local_ai", None)
    if d is None or d.worker is None:            # a new one shows the present state
        if d is not None:
            d.deleteLater()
        d = win._local_ai = LocalAiDialog(win)
    d.show()
    d.raise_()
    d.activateWindow()
    return d


def shutdown(win) -> None:
    """The window closes: stop a running setup (it can go on later) and the model server this window started."""
    d = getattr(win, "_local_ai", None)
    if d is not None and d.worker is not None:
        d.worker.cancel.set()
    runtime.stop(owner=os.getpid())              # also ends a request the setup waits for
    if d is not None and d.worker is not None:
        d.worker.wait(15000)
