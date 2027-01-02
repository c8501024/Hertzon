"""Small GUI fixes: project tree click on the selected item (#751), results windows of a new run (#752),
field plot double click (#758), nominal value in the parametric setup (#759)."""
from __future__ import annotations

import json
import os
import time

import pytest

pytest.importorskip("PySide6")


@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _old(path, age: float = 60.0) -> None:
    t = time.time() - age
    os.utime(path, (t, t))


# ---- #751 -------------------------------------------------------------------------------------------
def test_click_on_selected_item_emits_selection_again(app):
    from pathlib import Path
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from hertzon.gui.doc import Document
    from hertzon.gui.trees import ROLE, ProjectTree
    from hertzon.model.design import Project
    ex = Path(__file__).resolve().parents[1] / "examples"
    doc = Document(Project.load(ex / "Microstrip.hzn"))
    tree = ProjectTree(doc)
    tree.resize(300, 600)
    tree.show()
    got = []
    tree.itemSelectedData.connect(got.append)
    it = next(tree.topLevelItem(0).child(i) for i in range(tree.topLevelItem(0).childCount())
              if (tree.topLevelItem(0).child(i).data(0, ROLE) or ("",))[0] == "design")
    pos = tree.visualItemRect(it).center()
    QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.NoModifier, pos)
    assert got and got[-1] == it.data(0, ROLE)
    n = len(got)
    QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.NoModifier, pos)    # selected already: emitted again
    assert len(got) == n + 1 and got[-1] == it.data(0, ROLE)
    tree.close()


# ---- #752 -------------------------------------------------------------------------------------------
def test_parametric_results_of_a_new_run_hide_the_previous_table(app, tmp_path):
    from hertzon.gui.optimization import ParametricResults
    f = tmp_path / "table.json"
    f.write_text(json.dumps({"variables": ["a"], "setups": ["Setup1"],
                             "variations": [{"variables": {"a": "1mm"}, "state": {"Setup1": "done"}}]}))
    _old(f)
    old = ParametricResults(None, "P", tmp_path)               # View Analysis Result: the stored table
    assert old.table.rowCount() == 1
    old.timer.stop()
    w = ParametricResults(None, "P", tmp_path, since=time.time(), variables=["b", "c"])
    assert w.table.rowCount() == 0
    assert [w.table.horizontalHeaderItem(c).text() for c in range(w.table.columnCount())] == ["#", "b", "c"]
    assert "b, c" in w.info.text()
    # the new run writes its table: shown from then on
    f.write_text(json.dumps({"variables": ["b", "c"], "setups": ["Setup1"],
                             "variations": [{"variables": {"b": "1", "c": "2"}, "state": {"Setup1": "pending"}},
                                            {"variables": {"b": "2", "c": "2"}, "state": {"Setup1": "pending"}}]}))
    w.refresh()
    assert w.table.rowCount() == 2 and w.since is None
    w.timer.stop()


def test_optimization_results_of_a_new_run_hide_the_previous_history(app, tmp_path):
    from hertzon.gui.optimization import OptimizationResults, read_history
    h = tmp_path / "history.json"
    h.write_text(json.dumps({"variables": ["a"], "evaluations": [{"eval": 1, "cost": 2.0, "variables": {"a": "1"}}]}))
    s = tmp_path / "summary.json"
    s.write_text(json.dumps({"reason": "done"}))
    _old(h)
    _old(s)
    assert len(read_history(tmp_path)[1]) == 1
    start = time.time()
    assert read_history(tmp_path, start) == ([], [], None)
    w = OptimizationResults(None, "O", tmp_path, since=start, variables=["x"])
    assert w.table.rowCount() == 0 and "x" in w.info.text() and not w.b_best.isEnabled()
    h.write_text(json.dumps({"variables": ["x"], "evaluations": [{"eval": 1, "cost": 1.0, "variables": {"x": "3"}}]}))
    w.refresh()
    assert w.table.rowCount() == 1 and w.since is None
    w.timer.stop()


# ---- #758 -------------------------------------------------------------------------------------------
def test_double_click_on_field_plot_shows_it_in_the_3d_tab():
    from hertzon.gui.main_window import MainWindow

    class Stub:
        def __init__(self):
            self.calls = []

        def _focus_field_plot(self, name):
            self.calls.append(("focus", name))

        def modify_field_plot(self, name):
            self.calls.append(("modify", name))
    st = Stub()
    MainWindow._project_activated(st, ("fieldplot", "Mag_E1"))
    assert st.calls == [("focus", "Mag_E1")]


def test_focus_field_plot_switches_to_the_3d_tab():
    from hertzon.gui.main_window import MainWindow

    class Tabs:
        index = 2

        def setCurrentIndex(self, i):
            self.index = i

    class Doc:
        def select(self, s):
            self.sel = s

    class Stub:
        tabs, doc = Tabs(), Doc()

        def show_overlays(self, sel):
            self.shown = sel
    st = Stub()
    MainWindow._focus_field_plot(st, "P")
    assert st.tabs.index == 0 and st.shown == ["P"] and st.doc.sel == []


# ---- #759 -------------------------------------------------------------------------------------------
def test_sweep_entry_shows_the_nominal_value(app):
    from hertzon.gui.optimization import SweepEntryDialog
    dlg = SweepEntryDialog(None, {"L": "10mm", "W": "2.5mm"})
    assert dlg.nominal.text() == "10mm"
    dlg.var.setCurrentText("W")
    assert dlg.nominal.text() == "2.5mm"


def test_parametric_definitions_show_the_nominal_value(app):
    from pathlib import Path
    from hertzon.gui.doc import Document
    from hertzon.gui.optimization import ParametricDialog, new_parametric
    from hertzon.model.design import Project
    ex = Path(__file__).resolve().parents[1] / "examples"
    doc = Document(Project.load(ex / "Microstrip.hzn"))
    dlg = ParametricDialog(None, doc, new_parametric(doc))
    dlg.sweeps.append({"variable": "w", "type": "Linear step", "start": "2mm", "stop": "3mm", "step": "0.5mm"})
    dlg._fill_defs()
    heads = [dlg.defs.horizontalHeaderItem(c).text() for c in range(dlg.defs.columnCount())]
    assert heads == ["Sync #", "Variable", "Nominal", "Description"]
    assert dlg.defs.item(0, 2).text() == dlg.variables["w"] != ""
    dlg.close()
