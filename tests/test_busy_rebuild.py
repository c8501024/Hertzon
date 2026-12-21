"""The rebuild after an edit runs in a worker thread: the window keeps repainting and running its timers, the user's
input is dropped meanwhile, and a pulsing symbol shows at the pointer when it takes longer than SHOW_AFTER."""
import os
import threading
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("hertzon.gui.busy", exc_type=ImportError)       # Qt needs its system libraries


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_slow_work_keeps_the_window_alive_and_shows_the_symbol(app):
    from PySide6.QtCore import QTimer
    from hertzon.gui import busy
    from hertzon.gui.busy import BusyRunner
    ticks, where, status = [], [], []
    t = QTimer()
    t.timeout.connect(lambda: ticks.append(1))
    t.start(20)
    run = BusyRunner(status.append)
    run(lambda: (where.append(threading.current_thread().name), time.sleep(0.8)))
    t.stop()
    assert where == ["hertzon-rebuild"]                    # the work ran in the worker thread
    assert len(ticks) >= 15                                # the window's timers kept running (about 40 in 0.8 s)
    assert run.last_shown and not busy._BADGE.isVisible() and not run.running
    assert status[0].startswith("Building") and status[-1] == ""


def test_short_work_shows_nothing(app):
    from hertzon.gui import busy
    from hertzon.gui.busy import BusyRunner
    run = BusyRunner()
    run(lambda: time.sleep(0.05))
    assert not run.last_shown and (busy._BADGE is None or not busy._BADGE.isVisible())


def test_the_symbol_blocks_input_while_it_shows(app):
    # input to the windows is dropped by Qt while the (input-transparent) symbol is the modal window; no event filter
    # on the application (PySide can crash in one, #547)
    from PySide6.QtCore import QTimer
    from hertzon.gui import busy
    from hertzon.gui.busy import BusyRunner
    run, seen = BusyRunner(), []
    QTimer.singleShot(150, lambda: seen.append(app.activeModalWidget()))      # before SHOW_AFTER: nothing modal
    QTimer.singleShot(550, lambda: seen.append(app.activeModalWidget()))      # while the symbol shows
    run(lambda: time.sleep(0.8))
    assert seen == [None, busy._BADGE]
    assert app.activeModalWidget() is None                                     # input works again


def test_an_error_of_the_work_reaches_the_caller(app):
    from hertzon.gui.busy import BusyRunner

    def boom():
        raise ValueError("bad geometry")
    with pytest.raises(ValueError, match="bad geometry"):
        BusyRunner()(boom)


def test_the_symbol_pulses(app, monkeypatch):
    from hertzon.gui import busy
    from hertzon.gui.busy import PulseBadge
    monkeypatch.setattr(busy, "in_hertzon", lambda *a: True)
    b = PulseBadge()
    b.start()
    b.t0 -= 0.3
    img1 = b.grab().toImage()
    b.t0 -= 0.4
    img2 = b.grab().toImage()
    b.stop()
    assert img1 != img2 and not b.isVisible()


def test_the_symbol_shows_only_in_hertzon(app, monkeypatch):
    """Busy in the background or with the pointer over another program: the symbol window stays (Hertzon takes no
    input meanwhile) but draws nothing; back in Hertzon it pulses again."""
    from hertzon.gui import busy
    from hertzon.gui.busy import PulseBadge
    here = {"v": False}
    monkeypatch.setattr(busy, "in_hertzon", lambda *a: here["v"])
    b = PulseBadge()
    b.start()
    assert b.isVisible() and not b.visible_here
    empty = b.grab().toImage()
    here["v"] = True
    b.tick()
    full = b.grab().toImage()
    b.stop()
    assert b.visible_here and empty != full


def test_in_hertzon_needs_the_active_application(app):
    from PySide6.QtCore import Qt
    from hertzon.gui.busy import in_hertzon
    if app.applicationState() != Qt.ApplicationActive:
        assert not in_hertzon()


def test_a_rebuild_asked_for_during_a_rebuild_follows_it(app):
    pytest.importorskip("gmsh")
    from hertzon.gui.doc import Document
    from hertzon.model.design import Project
    p = Project()
    d = p.designs[0]
    d.variables["a"] = "1mm"
    d.add_object("CreateBox", name="Box", XSize="a", YSize="1mm", ZSize="1mm")
    doc = Document(p)
    calls = []

    def runner(fn):
        calls.append(1)
        if len(calls) == 1:
            d.variables["a"] = "3mm"       # a timer changes the model while the first build runs ...
            doc.rebuild()                  # ... and asks for a rebuild: it is not started now
            assert len(calls) == 1
        fn()
    doc.live_runner = runner
    doc.rebuild()
    assert len(calls) == 2 and not doc.busy                   # done right after the first one
    assert abs(doc.tess["Box"].bbox[3] - doc.tess["Box"].bbox[0] - 3e-3) < 1e-9 or \
        abs(doc.tess["Box"].bbox[3] - doc.tess["Box"].bbox[0] - 3) < 1e-6


def test_the_window_rebuilds_an_edit_in_the_worker(app, monkeypatch):
    pytest.importorskip("gmsh")
    from hertzon.gui.main_window import MainWindow
    from hertzon.kernel import occ as K
    w = MainWindow()
    w.des.variables["a"] = "1mm"
    w.des.add_object("CreateBox", name="Box", XSize="a", YSize="1mm", ZSize="1mm")
    w.doc.commit("model")
    threads = []
    orig = K.build_design

    def spy(*a, **k):
        threads.append(threading.current_thread().name)
        return orig(*a, **k)
    monkeypatch.setattr(K, "build_design", spy)
    w.des.variables["a"] = "2mm"
    w.doc.commit("model")
    assert threads == ["hertzon-rebuild"] and "Box" in w.doc.tess and not w.doc.busy
    w.doc.dirty = False
    w.doc._rebuilding = True                  # a close while the model is built waits
    assert not w.close()
    w.doc._rebuilding = False
    w.close()


def test_two_windows_never_build_at_the_same_time(app, monkeypatch):
    # all windows share one gmsh: a rebuild of another window while one builds waits until it is done
    pytest.importorskip("gmsh")
    from PySide6.QtCore import QTimer
    from hertzon.gui.busy import BusyRunner, building
    from hertzon.gui.doc import Document
    from hertzon.kernel import occ as K
    from hertzon.model.design import Project

    def doc_with_box(name):
        p = Project()
        p.designs[0].add_object("CreateBox", name=name, XSize="1mm", YSize="1mm", ZSize="1mm")
        d = Document(p)
        d.live_runner = BusyRunner()
        return d
    a, b = doc_with_box("A"), doc_with_box("B")
    spans, orig = [], K.build_design

    def spy(des, ev, names=None, **kw):
        t0 = time.perf_counter()
        if names == ["A"]:
            time.sleep(0.5)                       # a large model
        r = orig(des, ev, names=names, **kw)
        spans.append((names[0], t0, time.perf_counter()))
        return r
    monkeypatch.setattr(K, "build_design", spy)
    QTimer.singleShot(150, b.rebuild)             # the other window's rebuild comes while A builds
    a.rebuild()
    deadline = time.time() + 5
    while "B" not in b.tess and time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert "A" in a.tess and "B" in b.tess and not building()
    (n1, s1, e1), (n2, s2, e2) = spans
    assert (n1, n2) == ("A", "B") and s2 >= e1          # one after the other


def test_run_returns_the_result_and_shows_the_symbol_without_a_wait_cursor(app):
    # any long work of the window (field plots, checks, network): the Hertzon symbol, never the system's wait cursor
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from hertzon.gui import busy
    seen = []
    QTimer.singleShot(550, lambda: seen.append((app.activeModalWidget(), QApplication.overrideCursor())))
    where = []
    res = busy.run(lambda: (where.append(threading.current_thread().name), time.sleep(0.8), 42)[2])
    assert res == 42 and where == ["hertzon-busy"]
    assert seen == [(busy._BADGE, None)]
    assert not busy.waiting() and not busy.building() and app.activeModalWidget() is None


def test_a_second_computation_during_a_wait_is_refused_and_rebuilds_wait(app):
    from PySide6.QtCore import QTimer
    from hertzon.gui import busy
    got = []

    def during():
        got.append(busy.building())
        try:
            busy.run(lambda: None)
        except RuntimeError as e:
            got.append(str(e))
    QTimer.singleShot(100, during)
    busy.run(lambda: time.sleep(0.4))
    assert got[0] is True and "busy" in got[1]


def test_blocking_shows_the_symbol_for_work_in_the_window_thread(app):
    from hertzon.gui import busy
    with busy.blocking():
        assert busy._BADGE.isVisible()
    assert not busy._BADGE.isVisible()


def test_a_preview_shows_the_symbol_once_it_was_slow(app):
    # busy.adaptive: quiet while the same work was quick last time, the symbol (drawn at once) after a slow run
    from hertzon.gui import busy

    class Tool:
        @busy.preview()
        def refresh(self, wait):
            seen.append(busy._BADGE is not None and busy._BADGE.isVisible())
            time.sleep(wait)
    seen = []
    t = Tool()
    t.refresh(busy.SHOW_AFTER + 0.1)        # first time: unknown, quiet
    t.refresh(0.01)                         # last one slow: the symbol shows
    t.refresh(0.01)                         # last one quick: quiet again
    assert seen == [False, True, False] and not busy._BADGE.isVisible()
    # nested: run() inside blocking() runs in place and leaves the symbol on until the outer section ends
    with busy.blocking():
        assert busy.run(lambda: threading.current_thread().name) == threading.main_thread().name
        assert busy._BADGE.isVisible()
    assert not busy._BADGE.isVisible()


def test_the_design_tools_show_the_symbol_while_they_load(app, monkeypatch):
    # opening the design wizard, its structures and the phased array calculator takes a moment (plotting library,
    # synthesis): the Hertzon symbol shows meanwhile instead of a frozen window
    from hertzon.gui import busy
    from hertzon.gui.design_wizard import DesignWizard
    from hertzon.model.design import Project
    starts = []
    monkeypatch.setattr(busy.PulseBadge, "start", lambda self: starts.append(1) or self.show())
    dlg = DesignWizard(None, Project("t"), None, start="butler")
    dlg._next()
    assert starts == [1] and not busy._BADGE.isVisible()
    dlg._busy_times["butler"] = 1.0                         # a slow Butler preview: the next one shows the symbol
    dlg.refresh()
    assert starts == [1, 1]
