"""The import of a CAD file shows its progress from the window's thread only: the build runs in a worker thread, and the
progress dialog updated from there (with processEvents) could hang the import at 98 % ("Building the display mesh")."""
import os
import threading


def test_import_progress_only_from_the_window_thread(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QFileDialog, QProgressDialog
    QApplication.instance() or QApplication([])
    import gmsh
    from hertzon.kernel import occ as K
    K.ensure_gmsh("make_step")
    gmsh.model.add("make_step")
    for i in range(3):
        gmsh.model.occ.addBox(0.02 * i, 0, 0, 0.01, 0.01, 0.01)
    gmsh.model.occ.synchronize()
    step = tmp_path / "three.step"
    K.write_step(str(step))
    gmsh.model.remove()
    off_thread = []
    for meth in ("setValue", "setLabelText"):
        orig = getattr(QProgressDialog, meth)

        def spy(self, *a, _orig=orig):
            if threading.current_thread() is not threading.main_thread():
                off_thread.append(a)
            return _orig(self, *a)
        monkeypatch.setattr(QProgressDialog, meth, spy)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(step), "")))
    from hertzon.gui.main_window import MainWindow
    w = MainWindow()
    try:
        w.des.units = "mm"
        w.import_geometry()
        assert off_thread == []
        assert len([o for o in w.des.objects if o.history[0].kind == "Import"]) == 3
    finally:
        w.doc.dirty = False
        w.maybe_save = lambda *a: True
        w.close()
