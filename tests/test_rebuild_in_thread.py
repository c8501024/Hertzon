"""The rebuild after an edit runs in a worker thread while the window keeps handling events (it does not freeze)."""
import threading
import types

import pytest

pytest.importorskip("hertzon.gui.main_window", exc_type=ImportError)   # Qt needs its system libraries


def _fake_qt(monkeypatch, M, events):
    class App:
        @staticmethod
        def setOverrideCursor(c): events.append("cursor")
        @staticmethod
        def restoreOverrideCursor(): events.append("restored")
        @staticmethod
        def processEvents(flags=None): events.append("events")
    import sys
    qtw = types.ModuleType("PySide6.QtWidgets")
    qtw.QApplication = App
    monkeypatch.setitem(sys.modules, "PySide6.QtWidgets", qtw)


def test_the_build_runs_in_another_thread_and_the_window_handles_events(monkeypatch):
    from hertzon.gui import main_window as M
    events, where = [], []
    _fake_qt(monkeypatch, M, events)
    win = types.SimpleNamespace(statusBar=lambda: types.SimpleNamespace(showMessage=lambda t: None, clearMessage=lambda: None))
    gate = threading.Event()

    def heavy():
        where.append(threading.current_thread() is threading.main_thread())
        gate.wait(0.2)
    M.MainWindow._rebuild_in_thread(win, heavy)
    assert where == [False] and events.count("events") >= 2 and events[0] == "cursor" and events[-1] == "restored"


def test_an_error_of_the_build_reaches_the_caller(monkeypatch):
    from hertzon.gui import main_window as M
    events = []
    _fake_qt(monkeypatch, M, events)
    win = types.SimpleNamespace(statusBar=lambda: types.SimpleNamespace(showMessage=lambda t: None, clearMessage=lambda: None))

    def heavy():
        raise RuntimeError("gmsh failed")
    with pytest.raises(RuntimeError, match="gmsh failed"):
        M.MainWindow._rebuild_in_thread(win, heavy)
    assert events[-1] == "restored"
