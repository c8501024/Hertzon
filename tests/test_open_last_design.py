"""A project opens with the design that was open when it was last saved or closed (#703)."""
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # an xcb QApplication breaks the focus of later tests


@pytest.fixture
def win(monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from hertzon.gui.main_window import MainWindow
    w = MainWindow()
    w.settings = QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat)
    monkeypatch.setattr(w, "maybe_save", lambda *a, **k: True)
    w.msgs.add = lambda *a, **k: None
    yield w, app
    w.close()


def _project(w, tmp_path):
    d = w.doc.design
    d.add_object("CreateBox", "Box1", Position="0,0,0", XSize="5", YSize="5", ZSize="5")
    w.doc.commit("model")
    w.copy_design()
    w.copy_design()
    names = [x.name for x in w.doc.project.designs]
    w.doc.project.path = str(tmp_path / "p.hzn")
    return names


def test_saved_project_opens_with_the_design_open_at_saving(win, tmp_path):
    w, _app = win
    names = _project(w, tmp_path)
    w._open_design(names[2])
    w.file_save()
    w.file_close()
    w.settings.remove(w.OPEN_DESIGNS_KEY)               # another computer: only the file knows
    w.file_open(str(tmp_path / "p.hzn"))
    assert w.doc.design_name == names[2]


def test_closed_without_saving_opens_with_the_design_open_at_closing(win, tmp_path):
    w, _app = win
    names = _project(w, tmp_path)
    w._open_design(names[0])
    w.file_save()
    time.sleep(0.05)
    w._open_design(names[1])                            # switching designs changes nothing to save
    w.file_close()
    w.file_open(str(tmp_path / "p.hzn"))
    assert w.doc.design_name == names[1]


def test_saved_later_elsewhere_the_file_wins_and_a_missing_design_falls_back_to_the_first(win, tmp_path):
    from hertzon.model.design import Project
    w, _app = win
    names = _project(w, tmp_path)
    w._open_design(names[1])
    w.file_save()
    w.file_close()                                      # remembered here: names[1]
    time.sleep(1.2)
    p = Project.load(tmp_path / "p.hzn")                # saved later on another computer with names[2] open
    p.open_design = names[2]
    p.save(tmp_path / "p.hzn")
    w.file_open(str(tmp_path / "p.hzn"))
    assert w.doc.design_name == names[2]
    p.open_design = "Gone"
    p.save(tmp_path / "p.hzn")
    w.settings.remove(w.OPEN_DESIGNS_KEY)
    w.file_close()
    w.settings.remove(w.OPEN_DESIGNS_KEY)
    w.file_open(str(tmp_path / "p.hzn"))
    assert w.doc.design_name == names[0]
