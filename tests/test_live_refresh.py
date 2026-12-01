"""Field plots and reports are redrawn after an adaptive pass later, and not more often than the window can bear."""
import types

import pytest

pytest.importorskip("hertzon.gui.main_window", exc_type=ImportError)   # Qt needs its system libraries


def test_passes_are_covered_by_one_redraw(monkeypatch):
    from hertzon.gui import main_window as M
    started, calls = [], []

    class Timer:
        def __init__(self, parent=None):
            self.active = False
            self.timeout = types.SimpleNamespace(connect=lambda fn: None)

        def setSingleShot(self, v):
            pass

        def isActive(self):
            return self.active

        def start(self, ms):
            self.active = True
            started.append(ms)
    monkeypatch.setattr(M, "QTimer", Timer)
    win = types.SimpleNamespace(anim_bar=types.SimpleNamespace(frames=False))
    win._redraw_field_plots = lambda: calls.append("plots")
    win._refresh_reports = lambda: calls.append("reports")
    win._live_run = lambda: M.MainWindow._live_run(win)      # the timer is connected to it
    win.LIVE_PLOT_LIMIT, win.solver = M.MainWindow.LIVE_PLOT_LIMIT, types.SimpleNamespace(busy=False)
    for _ in range(5):                                   # five passes in a row
        M.MainWindow._live_refresh(win, plots=True, reports=True)
    assert len(started) == 1 and started[0] >= 400 and calls == []      # one timer, nothing drawn yet
    M.MainWindow._live_run(win)
    assert calls == ["plots", "reports"]


def test_a_slow_field_plot_is_not_redrawn_during_the_analysis(monkeypatch):
    from hertzon.gui import main_window as M
    msgs, drawn = [], []
    win = types.SimpleNamespace(anim_bar=types.SimpleNamespace(frames=False), LIVE_PLOT_LIMIT=-1.0,   # every redraw is "slow"
                                solver=types.SimpleNamespace(busy=True), _live_cost=0.0,
                                msgs=types.SimpleNamespace(add=lambda lv, t: msgs.append(t)),
                                _redraw_field_plots=lambda: drawn.append("plots"), _refresh_reports=lambda: None)
    win._live_todo = {"plots": True, "reports": False}
    M.MainWindow._live_run(win)
    assert win._live_plots_paused is True and "not updated during this analysis" in msgs[0]
    started = []
    win._live_refresh = lambda **k: started.append(k)
    M.MainWindow._pass_data(win, "k", {"pass": 3})          # the next pass: nothing is scheduled
    assert started == []
    win.project_tree = types.SimpleNamespace(rebuild=lambda: None)
    win._pass_data = lambda *a: drawn.append("final")
    win._auto_match_plots = lambda: None
    win._refresh_reports = lambda: None
    win._auto_report = None
    win.report_tabs = {}
    M.MainWindow._solve_finished(win, "k", True)            # finished: drawn again (the final plots), pause over
    assert win._live_plots_paused is False and drawn[-1] == "final"
