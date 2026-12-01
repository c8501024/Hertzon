"""A worker thread that answers after its window was closed (the poll of the solver service in the analysis queue,
the update check) does not raise "Signal source has been deleted"."""
import os
import threading


def test_fetch_after_the_panel_is_deleted_is_silent(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    import shiboken6
    QApplication.instance() or QApplication([])
    from hertzon.gui import panels
    from hertzon.gui.qt_safe import safe_emit
    from hertzon.remote import local
    go, errors = threading.Event(), []

    def slow():
        go.wait(5)
        return []
    monkeypatch.setattr(local, "hosted_jobs", slow)
    old_hook = threading.excepthook
    threading.excepthook = lambda a: errors.append(a.exc_value)
    try:
        p = panels.ProgressPanel()
        before = set(threading.enumerate())
        p._poll_hosted()                         # the fetch runs in its thread ...
        sig = p.hostedFetched
        shiboken6.delete(p)                      # ... while the window closes
        go.set()
        for t in set(threading.enumerate()) - before:
            t.join(5)
        assert errors == []
        assert safe_emit(sig, []) is False
    finally:
        threading.excepthook = old_hook
