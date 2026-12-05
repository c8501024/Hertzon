"""Small window fixes: a field plot without a solution, the camera when bodies fail for a moment, and worker threads
that answer after the window was closed."""
import os
import threading
import types

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("hertzon.gui.main_window", exc_type=ImportError)   # Qt needs its system libraries


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


# ---- a field plot of a project without a solution ------------------------------------------------------------------
def _window(path, plots, setups=("Setup1",)):
    from hertzon.gui.main_window import MainWindow
    msgs = []
    w = types.SimpleNamespace(
        des=types.SimpleNamespace(field_plots=plots, setups=[types.SimpleNamespace(name=s) for s in setups]),
        doc=types.SimpleNamespace(project=types.SimpleNamespace(path=path), design_name="Design1"),
        msgs=types.SimpleNamespace(add=lambda level, text: msgs.append((level, text))), _overlay_info={})
    for name in ("_field_plot_setup", "_draw_field_plot"):
        setattr(w, name, getattr(MainWindow, name).__get__(w))
    return w, msgs


@pytest.mark.parametrize("quantity, solution", [("Mag_E", "Setup1 : LastAdaptive"), ("Mesh", "Setup1 : LastAdaptive"),
                                                ("RadiationField", "LastAdaptive")])
def test_an_unsaved_project_skips_its_field_plots_quietly(quantity, solution):
    # an example opened as a copy has no path: every field plot failed with "... not 'NoneType'"
    fp = types.SimpleNamespace(name="P1", quantity=quantity, solution=solution, props={})
    w, msgs = _window(None, [fp])
    assert w._draw_field_plot("P1", loud=True) is False
    assert [m[0] for m in msgs] == ["info"] and "no solution yet" in msgs[0][1]
    assert w._overlay_info["P1"].startswith("no solution yet")
    msgs.clear()
    assert w._draw_field_plot("P1", loud=False) is False and msgs == []


def test_a_saved_project_that_was_not_analyzed_is_no_error(tmp_path, monkeypatch):
    # saved, never analyzed: the message said "enable 'Save fields' in the setup"
    from hertzon.gui import trees
    from hertzon.solver.results import results_dir
    monkeypatch.setattr(trees, "result_dir", lambda doc, setup: results_dir(doc.project.path, doc.design_name, setup))
    fp = types.SimpleNamespace(name="P1", quantity="Mag_E", solution="Setup1 : LastAdaptive", props={})
    w, msgs = _window(str(tmp_path / "p.hzn"), [fp])
    assert w._draw_field_plot("P1", loud=True) is False
    assert [m[0] for m in msgs] == ["info"] and "'Setup1'" in msgs[0][1]


# ---- the camera ------------------------------------------------------------------------------------------------------
def _view(first_fit, tess, bodies):
    from hertzon.gui.viewer import ModelerView
    fits = []
    des = types.SimpleNamespace(live_objects=lambda: [types.SimpleNamespace(name=n) for n in bodies])
    v = types.SimpleNamespace(
        doc=types.SimpleNamespace(design=des, tess=tess), actors={}, _first_fit=first_fit,
        plotter=types.SimpleNamespace(renderer=types.SimpleNamespace(ResetCameraClippingRange=lambda: None)),
        refresh_cs=lambda: None, _remove_obj=lambda n: None, _make_actors=lambda n, t: object(), update_grid=lambda: None,
        refresh_selection=lambda full=False: None, _refresh_assignments=lambda: None, request_render=lambda: None,
        _depth_order=lambda: None,
        fit_all=lambda: fits.append(1))
    v.refresh_geometry = ModelerView.refresh_geometry.__get__(v)
    return v, fits


def test_bodies_that_fail_for_a_moment_do_not_refit_the_view():
    v, fits = _view(first_fit=False, tess={}, bodies=["Box"])      # a value that makes every body fail
    v.refresh_geometry()
    v.doc.tess = {"Box": object()}                                  # the value that is meant
    v.refresh_geometry()
    assert fits == []


def test_the_first_body_and_an_emptied_model_fit_the_view():
    v, fits = _view(first_fit=True, tess={"Box": object()}, bodies=["Box"])
    v.refresh_geometry()
    assert fits == [1] and not v._first_fit
    v.doc.tess = {}
    v.doc.design.live_objects = lambda: []
    v.refresh_geometry()
    assert fits == [1, 1] and v._first_fit


# ---- worker threads after the window was closed -----------------------------------------------------------------------
def _thread_errors(run):
    errors = []
    old = threading.excepthook
    threading.excepthook = lambda a: errors.append(a.exc_value)
    try:
        before = set(threading.enumerate())
        run()
        for t in set(threading.enumerate()) - before:
            t.join(5)
    finally:
        threading.excepthook = old
    return errors


def test_the_queue_poll_after_the_window_closed_is_silent(app, monkeypatch):
    import shiboken6
    from hertzon.gui import panels
    from hertzon.remote import local
    go = threading.Event()
    monkeypatch.setattr(local, "hosted_jobs", lambda: (go.wait(5), [])[1])

    def run():
        p = panels.ProgressPanel()
        p._poll_hosted()                     # the poll runs in its thread ...
        shiboken6.delete(p)                  # ... while the window closes
        go.set()
    assert _thread_errors(run) == []


def test_the_update_check_after_the_window_closed_is_silent(app, monkeypatch):
    import shiboken6
    from hertzon.gui import update_check
    go = threading.Event()

    def fetch():
        go.wait(5)
        raise OSError("offline")
    monkeypatch.setattr(update_check, "fetch_releases", fetch)

    def run():
        c = update_check.UpdateChecker("0.4.13")
        c.start()
        shiboken6.delete(c)
        go.set()
    assert _thread_errors(run) == []
