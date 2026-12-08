"""Field plots and other post-processing are computed in a worker thread while the window waits with the pulsing
Hertzon symbol (gui.busy): the window keeps drawing, also while an analysis runs, and no system wait cursor shows."""
import os
import threading
import time
import types

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("hertzon.gui.main_window", exc_type=ImportError)


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _win():
    rows = []
    w = types.SimpleNamespace(progress=types.SimpleNamespace(post_progress=lambda t, v=0.0: rows.append((t, v))),
                              _status_text=lambda t: None)
    w.rows = rows
    return w


def test_post_processing_runs_in_a_worker_with_the_symbol(app):
    from PySide6.QtWidgets import QApplication
    from hertzon.gui import busy
    from hertzon.gui.main_window import MainWindow
    w, seen, where = _win(), [], []
    from PySide6.QtCore import QTimer
    QTimer.singleShot(550, lambda: seen.append((app.activeModalWidget(), QApplication.overrideCursor())))

    def fn(prog):
        where.append(threading.current_thread().name)
        prog(0.5)
        # inside: field data or far fields asked for by the plot run in place and report to the same row
        inner = MainWindow.run_post(w, "Computing field data", lambda p: (p(0.75), "inner")[1])
        time.sleep(0.8)
        return inner
    assert MainWindow.run_post(w, "Field plot 'Mag_E1'", fn) == "inner"
    assert where == ["hertzon-post"] and seen == [(busy._BADGE, None)]
    assert any(t == "Field plot 'Mag_E1'" and v == 75 for t, v in w.rows) and w.rows[-1] == (None, 0.0)
    assert not w._post_busy and not busy.waiting()


def test_a_plot_asked_for_during_a_wait_is_drawn_afterwards(app, monkeypatch):
    # a timer (an adaptive pass) or the end of the analysis asks for a plot while the window waits: it is not computed
    # in a second thread at the same time, but drawn when the wait is over
    from hertzon.gui import busy
    from hertzon.gui import main_window as M
    monkeypatch.setattr(M, "solution_state", lambda doc, setup: "ok")
    asked = []
    w = types.SimpleNamespace(des=types.SimpleNamespace(field_plots=[types.SimpleNamespace(name="Mag_E1",
                                                                                           solution="Setup1 : X")]),
                              _field_plot_setup=lambda fp: "Setup1", doc=None,
                              _live_refresh=lambda **k: asked.append(k))
    got = []
    from PySide6.QtCore import QTimer
    QTimer.singleShot(50, lambda: got.append(M.MainWindow._draw_field_plot(w, "Mag_E1", loud=True)))
    busy.run(lambda: time.sleep(0.3))
    assert got == [False] and asked == [{"plots": True}] and w._plots_waiting == {"Mag_E1"}


def test_the_view_snapshot_copies_the_display_meshes():
    import pyvista as pv
    from hertzon.gui import fields as F
    mesh = pv.Sphere()
    view = types.SimpleNamespace(actors={"A": types.SimpleNamespace(mesh=mesh, edge_mesh=None)})
    snap = F.ViewSnapshot(view, ["A", "A", "missing"])
    assert set(snap.actors) == {"A"} and snap.actors["A"].mesh is not mesh
    assert snap.actors["A"].mesh.n_points == mesh.n_points and snap.actors["A"].edge_mesh is None
