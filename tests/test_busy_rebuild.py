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
    assert run.last_shown and not run._badge.isVisible() and not run.running
    assert status[0].startswith("Building") and status[-1] == ""


def test_short_work_shows_nothing(app):
    from hertzon.gui.busy import BusyRunner
    run = BusyRunner()
    run(lambda: time.sleep(0.05))
    assert not run.last_shown and run._badge is None


def test_input_during_the_work_is_dropped_not_queued(app):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QLineEdit
    from hertzon.gui.busy import BusyRunner
    w = QLineEdit()
    w.show()

    def work():
        time.sleep(0.1)
        # a key typed while the model is built (posted from the "outside", as the system does)
        app.postEvent(w, QKeyEvent(QEvent.KeyPress, Qt.Key_A, Qt.NoModifier, "a"))
        time.sleep(0.3)
    BusyRunner()(work)
    app.processEvents()
    assert w.text() == ""                                  # not typed afterwards either
    app.postEvent(w, QKeyEvent(QEvent.KeyPress, Qt.Key_B, Qt.NoModifier, "b"))
    app.processEvents()
    assert w.text() == "b"                                 # input works again


def test_an_error_of_the_work_reaches_the_caller(app):
    from hertzon.gui.busy import BusyRunner

    def boom():
        raise ValueError("bad geometry")
    with pytest.raises(ValueError, match="bad geometry"):
        BusyRunner()(boom)


def test_the_symbol_pulses(app):
    from hertzon.gui.busy import PulseBadge
    b = PulseBadge()
    b.start()
    b.t0 -= 0.3
    img1 = b.grab().toImage()
    b.t0 -= 0.4
    img2 = b.grab().toImage()
    b.stop()
    assert img1 != img2 and not b.isVisible()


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
    w.close()
