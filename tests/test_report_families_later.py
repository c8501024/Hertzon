"""A parametric setup added while a report window is open shows up in its Families list (#701)."""
import os
from pathlib import Path

EX = Path(__file__).resolve().parents[1] / "examples"


def test_parametric_setup_added_later_appears_in_families(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from hertzon.gui.doc import Document
    from hertzon.gui.reports import ReportWindow
    from hertzon.model.design import ParametricSetup, Project, Report
    QApplication.instance() or QApplication([])
    proj = Project.load(EX / "Microstrip.hzn")
    des = proj.designs[0]
    des.parametrics.clear()
    proj.save(tmp_path / "m.hzn")
    doc = Document(proj)
    w = ReportWindow(doc, Report("R", "Rectangular", "Setup1 : LastAdaptive", ["dB(S(1,1))"]))
    assert w.families is not None and not w._form.isRowVisible(w._fam_row)    # no parametric setup yet
    des.parametrics.append(ParametricSetup("ParA", setups=["Setup1"]))
    w.update_families()
    assert w._form.isRowVisible(w._fam_row)
    assert [w.families.itemText(i) for i in range(w.families.count())] == ["Nominal", "ParA"]
    w.families.setCurrentText("ParA")
    assert w.report.props["families"] == "ParA"
    des.parametrics.append(ParametricSetup("ParB", setups=["Setup1"]))      # a second one: the choice stays
    w.update_families()
    assert [w.families.itemText(i) for i in range(w.families.count())] == ["Nominal", "ParA", "ParB"]
    assert w.families.currentText() == "ParA"
    des.parametrics[:] = [p for p in des.parametrics if p.name != "ParA"]   # the chosen one removed
    w.update_families()
    assert w.families.currentText() == "Nominal" and w.report.props["families"] == ""
    des.parametrics.clear()
    w.update_families()
    assert not w._form.isRowVisible(w._fam_row)


def test_main_window_updates_open_reports_when_parametrics_change(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.main_window import MainWindow
    w = MainWindow()
    calls = []
    fake = type("R", (), {"update_families": lambda self: calls.append(1)})()
    monkeypatch.setattr(w, "report_tabs", {"R": fake}, raising=False)
    try:
        w.doc.changed.emit("analysis")
        assert calls == [1]
    finally:
        w.report_tabs = {}
        w.close()
