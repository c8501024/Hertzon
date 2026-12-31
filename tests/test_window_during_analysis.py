"""The window stays responsive during an analysis: the old results are deleted in the background (#656), field plots
and reports are redrawn deferred and grouped (#657), and a busy solver log is added in batches (#658)."""
import os
import time
import types

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def app():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


# ---- #656: a repeated analysis does not wait for the disk --------------------------------------------------------------
def test_old_results_go_aside_and_the_adaptive_state_is_moved(tmp_path):
    from hertzon.solver.results import delete_in_background, start_fresh
    out = tmp_path / "Setup1"
    out.mkdir()
    (out / "amr_state.npz").write_bytes(b"state" * 1000)
    (out / "fields_Sweep.npz").write_bytes(b"x" * 5000)
    (out / "ABORT").write_text("")
    (out / "convergence.json").write_text("{}")
    trash = start_fresh(out)
    assert sorted(p.name for p in out.iterdir()) == ["amr_state.npz"]          # the new folder: the state only
    assert (out / "amr_state.npz").read_bytes() == b"state" * 1000
    assert len(trash) == 1 and (trash[0] / "fields_Sweep.npz").exists()        # the rest waits to be deleted
    delete_in_background(trash)
    for _ in range(100):
        if not trash[0].exists():
            break
        time.sleep(0.05)
    assert not trash[0].exists()


def test_a_folder_that_cannot_be_renamed_is_emptied_in_place(tmp_path, monkeypatch):
    # Windows: a file of a just stopped solver can be locked, the folder cannot be renamed
    from pathlib import Path
    from hertzon.solver.results import start_fresh
    out = tmp_path / "Setup1"
    out.mkdir()
    (out / "amr_state.npz").write_bytes(b"state")
    (out / "ABORT").write_text("")

    def locked(self, target):
        raise PermissionError("locked")
    monkeypatch.setattr(Path, "rename", locked)
    assert start_fresh(out) == []
    assert sorted(p.name for p in out.iterdir()) == ["amr_state.npz"] and (out / "amr_state.npz").read_bytes() == b"state"


def test_leftovers_of_a_closed_hertzon_are_deleted_too(tmp_path):
    from hertzon.solver.results import start_fresh
    out = tmp_path / "Setup1"
    out.mkdir()
    (tmp_path / "Setup1.trash-1-2").mkdir()
    (tmp_path / "Setup10.trash-1-2").mkdir()                                    # another setup's: not touched
    trash = start_fresh(out)
    assert tmp_path / "Setup1.trash-1-2" in trash and tmp_path / "Setup10.trash-1-2" not in trash
    assert start_fresh(tmp_path / "New") == [] and (tmp_path / "New").is_dir()


# ---- #657: live refresh during the analysis ------------------------------------------------------------------------------
class _Timer:
    started: list = []

    def __init__(self, parent=None):
        self.active = False
        self.timeout = types.SimpleNamespace(connect=lambda fn: None)

    def setSingleShot(self, v):
        pass

    def isActive(self):
        return self.active

    def start(self, ms):
        self.active = True
        _Timer.started.append(ms)

    def stop(self):
        self.active = False


def _win(M, calls):
    w = types.SimpleNamespace(anim_bar=types.SimpleNamespace(frames=False), LIVE_MIN_MS=M.MainWindow.LIVE_MIN_MS,
                              LIVE_FACTOR=M.MainWindow.LIVE_FACTOR)
    w._redraw_field_plots = lambda: calls.append("plots")
    w._refresh_reports = lambda: calls.append("reports")
    w._live_run = lambda: M.MainWindow._live_run(w)
    w._live_refresh = lambda **k: M.MainWindow._live_refresh(w, **k)
    return w


def test_passes_are_covered_by_one_deferred_redraw(monkeypatch):
    pytest.importorskip("hertzon.gui.main_window", exc_type=ImportError)
    from hertzon.gui import main_window as M
    monkeypatch.setattr(M, "QTimer", _Timer)
    _Timer.started = []
    calls = []
    w = _win(M, calls)
    for i in range(5):                                       # five passes while the window was busy
        M.MainWindow._pass_data(w, "k", {"pass": i})
        M.MainWindow._pass_finished(w, "k", {"pass": i})
    assert _Timer.started == [400] and calls == []          # one timer, nothing drawn yet
    w._live_timer.active = False
    w._live_run()
    assert calls == ["plots", "reports"]


def test_the_wait_follows_the_cost_of_the_last_redraw(monkeypatch):
    pytest.importorskip("hertzon.gui.main_window", exc_type=ImportError)
    from hertzon.gui import main_window as M
    monkeypatch.setattr(M, "QTimer", _Timer)
    _Timer.started = []
    w = _win(M, [])
    w._live_refresh(plots=True)
    w._live_timer.active = False
    w._redraw_field_plots = lambda: time.sleep(0.2)          # a large model: the redraw takes 0.2 s
    w._live_run()
    w._live_refresh(plots=True)
    assert _Timer.started[-1] >= 1000                        # at least five times as long


def test_the_end_of_the_analysis_draws_at_once(monkeypatch):
    pytest.importorskip("hertzon.gui.main_window", exc_type=ImportError)
    from hertzon.gui import main_window as M
    monkeypatch.setattr(M, "QTimer", _Timer)
    calls = []
    w = _win(M, calls)
    M.MainWindow._pass_data(w, "k", {"pass": 1})             # a redraw is pending ...
    M.MainWindow._pass_data(w, "k", {})                      # ... the final one (msg empty) is drawn now
    assert calls == ["plots"]


# ---- #658: a busy solver log --------------------------------------------------------------------------------------------
def test_a_flood_of_debug_lines_is_cheap_and_complete_up_to_the_limit(app, no_collection):
    from hertzon.gui.panels import MessageManager
    m = MessageManager()
    m.show_debug = True
    t = time.perf_counter()
    for i in range(20_000):
        m.add("debug", f"line {i}")
    m.flush()
    assert time.perf_counter() - t < 3.0
    texts = [m.item(i).data(0x0100) for i in range(m.count())]
    assert texts == [f"line {i}" for i in range(20_000 - m.MAX_ITEMS, 20_000)]       # the newest, none skipped


def test_other_messages_keep_their_place_after_the_debug_lines_before_them(app):
    from hertzon.gui.panels import MessageManager
    m = MessageManager()
    m.show_debug = True
    for t in ("d1", "d2"):
        m.add("debug", t)
    m.add("error", "boom")
    m.add("debug", "d3")
    m.flush()
    assert [m.item(i).data(0x0100) for i in range(m.count())] == ["d1", "d2", "boom", "d3"]


def test_debug_lines_are_dropped_when_debug_is_off_and_clear_drops_pending_ones(app):
    from hertzon.gui.panels import MessageManager
    m = MessageManager()
    m.add("debug", "x")
    m.flush()
    assert m.count() == 0
    m.show_debug = True
    m.add("debug", "y")
    m.clear()
    m.flush()
    assert m.count() == 0
