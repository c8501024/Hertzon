"""Long work in a worker thread while the window stays alive: it repaints, its timers run, and a pulsing Hertzon symbol
next to the mouse pointer shows that it is busy. Clicks and keys are not accepted meanwhile: until the symbol shows
they wait in the queue, then the symbol is an application-modal window (transparent, input goes through it to the
blocked windows below), so Qt drops them. Nothing happens behind the user's back when the work is done. No event
filter on the whole application: PySide can crash in one (#547, tests/test_columns.py).

The symbol is drawn only while the user is in Hertzon: Hertzon is the active application and the pointer is over one of
its windows. Busy work in the background (a rebuild asked for by the AI link, a timer) or a pointer over another program
shows nothing there; the window stays open but empty, so Hertzon's windows still take no input meanwhile.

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

from PySide6.QtCore import QEventLoop, QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget


def in_hertzon(pos: QPoint | None = None, own: QWidget | None = None) -> bool:
    """The user is in Hertzon now: it is the active application and the mouse pointer (``pos``, global) is over one
    of its visible windows (``own``, the symbol itself, does not count)."""
    app = QApplication.instance()
    if app is None or app.applicationState() != Qt.ApplicationActive:
        return False
    pos = QCursor.pos() if pos is None else pos
    return any(w is not own and w.isVisible() and w.frameGeometry().contains(pos) for w in app.topLevelWidgets())

#: work shorter than this shows no symbol (an edit of a small model stays as quiet as before)
SHOW_AFTER = 0.3
#: one pulse of the symbol, seconds
PULSE = 1.1
SIZE = 44                       # the symbol, pixels (logical)
OFFSET = QPoint(16, 18)         # from the mouse pointer to the symbol's top left corner

class PulseBadge(QWidget):
    """The Hertzon symbol next to the mouse pointer, pulsing: it grows and fades a little, with a ring going out."""

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowTransparentForInput | Qt.NoDropShadowWindowHint)
        self.setWindowModality(Qt.ApplicationModal)      # the other windows take no input while it shows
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
        self.visible_here = True        # drawn: the user is in Hertzon (in_hertzon); else the window stays empty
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
        cur = QCursor.pos()
        self.visible_here = in_hertzon(cur, self)
        p = cur + OFFSET - QPoint((self.box - SIZE) // 2, (self.box - SIZE) // 2)
        if self.pos() != p:
            self.move(p)
        self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802 - Qt name
        if not self.visible_here:       # in another program or over no Hertzon window: nothing to see
            return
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


_BADGE: PulseBadge | None = None     # one symbol for the whole process (only one wait runs at a time)
_WAITING = 0                         # wait() loops running in the window's thread
_BLOCKING = 0                        # blocking() sections running in the window's thread (nested)


def waiting() -> bool:
    """The window's thread waits for a worker thread (wait): no second long computation may start now."""
    return _WAITING > 0


def _badge() -> PulseBadge:
    global _BADGE
    if _BADGE is None:
        _BADGE = PulseBadge()
    return _BADGE


def wait(th: threading.Thread, status=None, text: str = "", tick=None) -> bool:
    """Wait in the window's thread until the worker thread ``th`` (started by the caller) ends. The window repaints
    and its timers run; clicks and keys wait in the queue for the first SHOW_AFTER seconds, then the pulsing symbol
    follows the mouse pointer and, being application-modal, makes Qt drop them. The symbol is the only busy sign:
    no wait cursor of the system. ``tick()`` runs every few milliseconds (a progress bar); ``status(text)`` shows the
    text in the status bar while the symbol shows. While it waits, ``building()`` is true: the worker may use gmsh,
    a rebuild asked for meanwhile follows when it is done. Returns whether the symbol was shown."""
    global _ACTIVE, _WAITING
    app = QApplication.instance()
    shown = False
    t0 = time.perf_counter()
    _ACTIVE += 1
    _WAITING += 1
    try:
        while th.is_alive():
            th.join(0.015)
            if tick is not None:
                tick()
            if not shown and time.perf_counter() - t0 > SHOW_AFTER and th.is_alive():
                shown = True
                _badge().start()
                if status and text:
                    status(text)
            # before the symbol shows, input waits; while it shows (modal), Qt drops input to the windows
            app.processEvents(QEventLoop.AllEvents if shown else QEventLoop.ExcludeUserInputEvents)
    finally:
        _ACTIVE -= 1
        _WAITING -= 1
        if shown:
            app.processEvents()           # input that waited goes to the blocked windows: dropped
            if not _WAITING and not _BLOCKING:
                _BADGE.stop()
            if status and text:
                status("")
    return shown


def run(fn, text: str = "", status=None):
    """``fn()`` in a worker thread while the window waits (wait): its result, or its error raised here. For work that
    does not touch Qt (files, network, numpy, gmsh). Without an application or called from a worker thread, fn runs
    in place. Asked for while another wait runs (a timer during it), it is refused: the work could collide."""
    if QApplication.instance() is None or threading.current_thread() is not threading.main_thread() or _BLOCKING:
        return fn()        # inside blocking() the symbol shows already and the thread is busy anyway
    if waiting():
        raise RuntimeError("Hertzon is still busy with another computation; try again when it is done")
    out: dict = {}

    def work() -> None:
        try:
            out["res"] = fn()
        except BaseException as e:  # noqa: BLE001 - handed to the caller below
            out["err"] = e
    th = threading.Thread(target=work, name="hertzon-busy", daemon=True)
    th.start()
    wait(th, status, text)
    if "err" in out:
        raise out["err"]
    return out.get("res")


class blocking:  # noqa: N801 - used like a function: ``with busy.blocking(): ...``
    """For the rare work that must run in the window's thread (making a large widget): the symbol shows at the
    pointer at once, drawn once (it cannot pulse while the thread is busy), instead of the system's wait cursor."""

    def __enter__(self):
        global _BLOCKING
        self.shown = QApplication.instance() is not None and threading.current_thread() is threading.main_thread() \
            and not waiting()
        if self.shown:
            _BLOCKING += 1
            if _BLOCKING == 1:             # nested: the symbol shows already
                b = _badge()
                b.start()
                b.repaint()
                QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
        return self

    def __exit__(self, *_):
        global _BLOCKING
        if self.shown:
            _BLOCKING -= 1
            if not _BLOCKING and not waiting():
                _BADGE.stop()
        return False


class adaptive:  # noqa: N801 - used like a function: ``with busy.adaptive(self, "draw"): ...``
    """For work in the window's thread that is quick for one input and slow for another (the preview of a design
    tool while typing): the symbol shows (as ``blocking``) when the same work of the same owner took longer than
    SHOW_AFTER the last time, so a quick preview stays quiet and a slow one does not look frozen."""

    def __init__(self, owner, key: str = ""):
        self.times = owner.__dict__.setdefault("_busy_times", {})
        self.key = key
        self.block: blocking | None = None

    def __enter__(self):
        if self.times.get(self.key, 0.0) > SHOW_AFTER:
            self.block = blocking()
            self.block.__enter__()
        self.t0 = time.perf_counter()
        return self

    def __exit__(self, *exc):
        self.times[self.key] = time.perf_counter() - self.t0
        if self.block is not None:
            self.block.__exit__(*exc)
        return False


def preview(key=None):
    """Method decorator: the method runs inside ``adaptive(self, key)``; key is the method's name, or
    ``key(self)`` (a key per tab or per structure, whose times differ)."""
    import functools

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(self, *a, **kw):
            with adaptive(self, key(self) if callable(key) else (key or fn.__name__)):
                return fn(self, *a, **kw)
        return wrapper
    return deco


class BusyRunner:
    """Runs ``fn`` in a worker thread; meanwhile the window keeps working (repaints, timers) without user input, and
    after SHOW_AFTER seconds the pulsing symbol follows the mouse pointer. Called from a worker thread, ``fn`` simply
    runs in place. Only one build runs at a time in the whole process (gmsh is shared by all windows): a second call
    while one runs is an error; ``Document.rebuild`` checks ``building()`` and waits."""

    def __init__(self, status=None):
        self.status = status            # callable(text) for the status bar, or None
        self.running = False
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
        self.running = True
        th.start()
        try:
            self.last_shown = wait(th, self.status, text)
        finally:
            self.running = False
        if err:
            raise err[0]
