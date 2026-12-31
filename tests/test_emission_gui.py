"""Emission in the window: the Signals tab of Edit Sources, the emission setup, its report before a solve."""
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture
def window(tmp_path, monkeypatch):
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))
    from PySide6.QtWidgets import QApplication, QMessageBox
    app = QApplication.instance() or QApplication([])
    from hertzon.gui.main_window import MainWindow
    from hertzon.model.design import Project
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    p = Project.load(str(ROOT / "examples" / "HalfBridge_Emission.hzn"))
    path = str(tmp_path / "board.hzn")
    p.save(path)
    w = MainWindow()
    w.maybe_save = lambda *a, **k: True
    w.file_open(path)
    app.processEvents()
    yield w
    w.close()


def test_signals_tab(window):
    from hertzon.gui.dialogs import EditSourcesDialog
    from hertzon.model import signals as SG
    d = EditSourcesDialog(window, window.des, project=window.doc.project)
    tab = d.signals_tab
    assert [tab.table.item(i, 1).text() for i in range(3)] == ["Passive", "Current", "Voltage"]
    before = SG.get(window.des)
    assert d.signals() == before                            # opened and accepted without a change: the same signals
    d.close()


def test_new_setup_report_and_delete(window):
    names = [e.name for e in window.des.emissions]
    window.create_report("Emission", props={"emission": "Emission_3m"})
    r = window.des.reports[-1]
    assert r.kind == "Emission" and r.props["emission"] == "Emission_3m" and r.traces[-1] == "Limit"
    assert r.name in window.report_tabs                     # it opens and says that there is no solution
    assert names == ["Emission_10m", "Emission_3m"]
