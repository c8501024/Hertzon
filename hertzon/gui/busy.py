"""Long work in a worker thread while the window stays alive: it repaints, its timers run, and a pulsing Hertzon symbol
next to the mouse pointer shows that it is busy. Clicks and keys are not accepted meanwhile (they are dropped, not
queued, so nothing happens behind the user's back when the work is done).

Used for the rebuild of the model after an edit (a changed variable, a new object): before it ran in the window's
thread, and a large model froze the window ("not responding") until the geometry was built.

The work itself must not touch Qt; it runs alone in its thread (gmsh is used by one thread at a time: the window does
not start a second rebuild meanwhile, see ``Document.rebuild``, and the AI link waits until it is done).
"""
from __future__ import annotations

import math
import threading
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

#: work shorter than this shows no symbol (an edit of a small model stays as quiet as before)
SHOW_AFTER = 0.3
#: one pulse of the symbol, seconds
PULSE = 1.1
SIZE = 44                       # the symbol, pixels (logical)
OFFSET = QPoint(16, 18)         # from the mouse pointer to the symbol's top left corner

_INPUT = {QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick, QEvent.Wheel,
          QEvent.KeyPress, QEvent.KeyRelease, QEvent.Shortcut, QEvent.ShortcutOverride, QEvent.ContextMenu,
          QEvent.TabletPress, QEvent.TabletRelease, QEvent.TouchBegin, QEvent.TouchUpdate, QEvent.TouchEnd,
          QEvent.DragEnter, QEvent.DragMove, QEvent.Drop}


class _InputBlocker(QObject):
    """Drops the user's input to every window while the work runs; a close of the window waits too."""

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802 - Qt name
        t = ev.type()
        if t in _INPUT:
            return True
        if t == QEvent.Close and ev.spontaneous():
            ev.ignore()
            return True
        return False


class PulseBadge(QWidget):
    """The Hertzon symbol next to the mouse pointer, pulsing: it grows and fades a little, with a ring going out."""

    def __init__(self):
        super().__init__(None, Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowTransparentForInput | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        pm = QPixmap(str(Path(__file__).with_name("hertzon.png")))
        dpr = QApplication.primaryScreen().devicePixelRatio() if QApplication.primaryScreen() else 1.0
        self.logo = pm.scaled(int(SIZE * dpr), int(SIZE * dpr), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.logo.setDevicePixelRatio(dpr)
        self.box = int(SIZE * 1.6)
        self.setFixedSize(self.box, self.box)
        self.t0 = time.perf_counter()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)

    def start(self) -> None:
        self.t0 = time.perf_counter()
        self.tick()
        self.show()
        self.timer.start(30)

    def stop(self) -> None:
        self.timer.stop()
        self.hide()

    def phase(self) -> float:
        return ((time.perf_counter() - self.t0) / PULSE) % 1.0

    def tick(self) -> None:
        p = QCursor.pos() + OFFSET - QPoint((self.box - SIZE) // 2, (self.box - SIZE) // 2)
        if self.pos() != p:
            self.move(p)
        self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802 - Qt name
        ph = self.phase()
        beat = 0.5 - 0.5 * math.cos(2 * math.pi * ph)          # 0 .. 1 .. 0 over one pulse
        c = self.box / 2
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        qp.setRenderHint(QPainter.SmoothPixmapTransform)
        # the ring that goes out and fades
        r = SIZE * (0.45 + 0.35 * ph)
        ring = QColor("#2e86de")
        ring.setAlphaF(0.55 * (1 - ph))
        qp.setPen(QPen(ring, 2.5))
        qp.setBrush(Qt.NoBrush)
        qp.drawEllipse(QRectF(c - r, c - r, 2 * r, 2 * r))
        # the symbol, a little larger and brighter at the top of the beat
        s = SIZE * (0.86 + 0.14 * beat)
        qp.setOpacity(0.7 + 0.3 * beat)
        qp.drawPixmap(QRectF(c - s / 2, c - s / 2, s, s), self.logo, QRectF(self.logo.rect()))
        qp.end()


_ACTIVE = 0          # runners whose worker thread is building now (all windows of the process share one gmsh)


def building() -> bool:
    """A worker thread of any window is building geometry: nobody else may use gmsh until it is done."""
    return _ACTIVE > 0


class BusyRunner:
    """Runs ``fn`` in a worker thread; meanwhile the window keeps working (repaints, timers) without user input, and
    after SHOW_AFTER seconds the pulsing symbol follows the mouse pointer. Called from a worker thread, ``fn`` simply
    runs in place. Only one build runs at a time in the whole process (gmsh is shared by all windows): a second call
    while one runs is an error; ``Document.rebuild`` checks ``building()`` and waits."""

    def __init__(self, status=None):
        self.status = status            # callable(text) for the status bar, or None
        self.running = False
        self._badge: PulseBadge | None = None
        self.last_shown = False         # the symbol was shown during the last run (tests, telemetry)

    def __call__(self, fn, text: str = "Building the model ...") -> None:
        app = QApplication.instance()
        if app is None or threading.current_thread() is not threading.main_thread():
            fn()
            return
        if self.running or building():
            raise RuntimeError("geometry is being built in another thread")   # Document.rebuild waits instead
        err: list[BaseException] = []

        def work() -> None:
            try:
                fn()
            except BaseException as e:  # noqa: BLE001 - handed to the caller below
                err.append(e)
        th = threading.Thread(target=work, name="hertzon-rebuild", daemon=True)
        blocker = _InputBlocker()
        global _ACTIVE
        self.running = True
        _ACTIVE += 1
        self.last_shown = False
        app.installEventFilter(blocker)
        t0 = time.perf_counter()
        th.start()
        try:
            while th.is_alive():
                th.join(0.015)
                if not self.last_shown and time.perf_counter() - t0 > SHOW_AFTER and th.is_alive():
                    self.last_shown = True
                    if self._badge is None:
                        self._badge = PulseBadge()
                    self._badge.start()
                    QApplication.setOverrideCursor(Qt.BusyCursor)
                    if self.status:
                        self.status(text)
                app.processEvents()
        finally:
            app.removeEventFilter(blocker)
            if self.last_shown:
                self._badge.stop()
                QApplication.restoreOverrideCursor()
                if self.status:
                    self.status("")
            self.running = False
            _ACTIVE -= 1
        if err:
            raise err[0]
