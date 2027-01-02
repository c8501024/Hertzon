"""Variables as a table editor (#727): renaming follows into every expression, copy / paste / duplicate /
delete, sorting by column, double click edits, and variable names complete as you type."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # an xcb QApplication breaks the focus of later tests
from PySide6.QtWidgets import QApplication


def _app():
    return QApplication.instance() or QApplication([])


def _project():
    from hertzon.model.design import Project, Setup, Sweep, Report, ParametricSetup, Optimization
    p = Project()
    d = p.designs[0]
    d.variables.update({"w": "1mm", "w1": "2*w", "Z": "3mm", "L": "w+w1"})
    d.add_object("CreateBox", "Box1", Position="0,0,w", XSize="w", YSize="w1", ZSize="w*2+obj_w")
    d.add_object("CreateCylinder", "Cyl1", CenterPosition="0,0,0", Radius="w/2", Height="Z", Axis="Z")
    s = Setup("Setup1")
    s.props["Frequency"] = "1GHz*w/1mm"
    s.sweeps.append(Sweep("Sweep"))
    d.setups.append(s)
    d.reports.append(Report("R", "Rectangular", "Setup1 : Sweep", traces=["dB(S(1,1))", "w*2"]))
    d.parametrics.append(ParametricSetup("PS", sweeps=[{"variable": "w", "type": "Linear Step", "start": "1mm",
                                                        "stop": "2*w1", "step": "0.1mm", "sync": ""}]))
    d.optimizations.append(Optimization("O", variables=[{"name": "w", "include": True, "min": "0.5mm", "max": "w1"}]))
    return p, d


def test_renaming_a_variable_renames_every_use_and_nothing_else():
    from hertzon.model.varrename import rename_variable, uses
    p, d = _project()
    assert uses(p, d, "w") >= 8
    n = rename_variable(p, d, "w", "width")
    assert list(d.variables) == ["width", "w1", "Z", "L"]          # same place, same value
    assert d.variables["width"] == "1mm" and d.variables["w1"] == "2*width" and d.variables["L"] == "width+w1"
    box = d.obj("Box1").history[0].props
    assert box["Position"] == "0,0,width" and box["XSize"] == "width" and box["YSize"] == "w1"
    assert box["ZSize"] == "width*2+obj_w"                           # whole words only
    assert d.setups[0].props["Frequency"] == "1GHz*width/1mm"
    assert d.reports[0].traces == ["dB(S(1,1))", "width*2"]
    assert d.parametrics[0].sweeps[0]["variable"] == "width" and d.parametrics[0].sweeps[0]["stop"] == "2*w1"
    assert d.optimizations[0].variables[0]["name"] == "width"
    assert n >= 8
    # a choice is not an expression: renaming the variable Z leaves the axis Z alone
    rename_variable(p, d, "Z", "H")
    cyl = d.obj("Cyl1").history[0].props
    assert cyl["Height"] == "H" and cyl["Axis"] == "Z"
    import pytest
    for bad in ("w1", "1x", "a b", ""):
        with pytest.raises(ValueError):
            rename_variable(p, d, "width", bad)


def test_a_project_variable_is_renamed_in_every_design_where_it_is_not_hidden():
    from hertzon.model.design import Design
    from hertzon.model.varrename import rename_variable
    p, d = _project()
    p.variables["h"] = "1.6mm"
    d.variables["sub"] = "h*2"
    d2 = Design(name="D2")
    d2.variables["h"] = "0.5mm"                                    # its own h hides the project variable
    d2.variables["t"] = "h/2"
    p.designs.append(d2)
    rename_variable(p, None, "h", "thick", project_level=True)
    assert p.variables == {"thick": "1.6mm"}
    assert d.variables["sub"] == "thick*2"
    assert d2.variables["t"] == "h/2"


def test_design_properties_dialog_is_a_table_editor(monkeypatch):
    app = _app()
    from types import SimpleNamespace
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QAbstractItemView
    from PySide6.QtWidgets import QMessageBox
    from hertzon.gui.dialogs import VariablesDialog
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: warned.append(a[2])))
    doc = SimpleNamespace(project=SimpleNamespace(variables={}),
                          design=SimpleNamespace(name="D", units="mm", stackup=None,
                                                 variables={"w": "10mm", "a": "2*w", "m": "3mm"}))
    dlg = VariablesDialog(doc)
    got = []
    dlg.on_apply = lambda v, r: got.append((v, r))
    dlg.show()
    app.processEvents()
    t = dlg.table

    def names():
        return [t.item(r, 0).text() for r in range(t.rowCount())]
    # rename in place: the values that use it follow, the renames go to the model on Apply
    t.item(names().index("w"), 0).setText("width")
    assert dlg.vars == {"width": "10mm", "a": "2*width", "m": "3mm"}
    t.item(names().index("a"), 0).setText("m")                    # taken: refused, nothing changes
    assert "a" in dlg.vars and dlg.vars["m"] == "3mm" and "exists already" in warned[-1]
    dlg.apply()
    assert got == [({"width": "10mm", "a": "2*width", "m": "3mm"}, [("w", "width")])] and dlg.renames == []
    # sorting by a column header, again the other way; the variables keep their order
    dlg._sort_by(0)
    assert names() == ["a", "m", "width"]
    dlg._sort_by(0)
    assert names() == ["width", "m", "a"]
    dlg._sort_by(2)                                               # by evaluated value: 3mm, 10mm, 20mm
    assert names() == ["m", "width", "a"]
    assert list(dlg.vars) == ["width", "a", "m"]
    # copy, paste (a taken name with another value gets a free one), duplicate
    t.clearSelection()
    t.selectRow(names().index("width"))
    dlg.copy()
    assert QApplication.clipboard().text() == "width\t10mm"
    QApplication.clipboard().setText("width\t10mm\nwidth\t12mm\nnew = 5mm")
    dlg.paste()
    assert dlg.vars["width_1"] == "12mm" and dlg.vars["new"] == "5mm" and "width_2" not in dlg.vars
    t.clearSelection()
    t.selectRow(names().index("m"))
    dlg.duplicate()
    assert dlg.vars["m_1"] == "3mm"
    # delete (unused: no question)
    t.clearSelection()
    t.selectRow(names().index("m_1"))
    dlg._remove()
    assert "m_1" not in dlg.vars
    # double click on the evaluated value edits the value
    r = names().index("m")
    dlg._double_clicked(r, 2)
    assert t.state() == QAbstractItemView.EditingState and t.currentColumn() == 1
    assert dlg.delegate.editor is not None and hasattr(dlg.delegate.editor, "_hzn_words")
    dlg.close()


def test_value_fields_complete_variable_names():
    app = _app()
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLineEdit
    from hertzon.gui.word_complete import WordCompleter
    ed = QLineEdit()
    ed.show()
    wc = WordCompleter(ed, ["width", "w1", "height"])
    QTest.keyClicks(ed, "2*wi")
    app.processEvents()
    assert wc.completer.popup().isVisible()
    assert wc.completer.currentCompletion() == "width"
    wc.insert("width")
    assert ed.text() == "2*width"
    ed.setText("")
    QTest.keyClicks(ed, "10mm")                                    # a unit after a number is not a variable
    app.processEvents()
    assert not wc.completer.popup().isVisible()
    ed.close()


def test_the_properties_panel_renames_copies_and_sorts_design_variables(monkeypatch):
    app = _app()
    from hertzon.gui.main_window import MainWindow
    w = MainWindow()
    monkeypatch.setattr(w, "maybe_save", lambda *a, **k: True)
    try:
        w.show()
        d = w.doc.design
        d.variables.update({"w": "2mm", "b": "3*w"})
        d.add_object("CreateBox", "Box1", Position="0,0,0", XSize="w", YSize="b", ZSize="1")
        w.doc.commit("model")
        w.props.show_design()
        app.processEvents()
        g = w.props.tabs.widget(0)
        assert g.renamable and g.sortable
        t = g.table
        row = next(r for r in range(t.rowCount()) if t.item(r, 0).text() == "w")
        t.item(row, 0).setText("width")                            # rename in place
        app.processEvents()
        assert list(d.variables) == ["width", "b"] and d.variables["b"] == "3*width"
        assert d.obj("Box1").history[0].props["XSize"] == "width"
        g = w.props.tabs.widget(0)
        assert [g.table.item(r, 0).text() for r in range(g.table.rowCount())] == ["width", "b"]
        g._sort_by(0)
        assert [g.table.item(r, 0).text() for r in range(g.table.rowCount())] == ["b", "width"]
        w.props.copy_variables(["width"])
        assert QApplication.clipboard().text() == "width\t2mm"
        w.props.paste_variables()                                  # same name, same value: nothing new
        assert list(d.variables) == ["width", "b"]
        w.props.duplicate_variables(["width"])
        assert d.variables["width_1"] == "2mm"
        g = w.props.tabs.widget(0)
        assert [g.table.item(r, 0).text() for r in range(g.table.rowCount())] == ["b", "width", "width_1"]
        w.props.delete_variables(["width_1"])
        assert "width_1" not in d.variables
    finally:
        w.close()
