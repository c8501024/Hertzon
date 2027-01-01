"""The window with models of integrated optics: sizes in nm, results over the wavelength, the effective index of a mode."""
import json
import os
import shutil
from pathlib import Path

import numpy as np
import pytest

from hertzon.model.design import Project, Report
from hertzon.solver import bridge, scaling
from hertzon.solver.results import effective_index, results_dir

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
pytestmark = pytest.mark.usefixtures("mesh_sizes_restored")


@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def solved(tmp_path_factory):
    """Project file with the modes of a coupler at 1500, 1550 and 1600 nm, stored where the window looks for them."""
    p = Project.load(EXAMPLES / "Photonics_StripWaveguide.hzn")
    p.designs[:] = [p.design("Coupler_Modes")]
    p.designs[0].setups[0].sweeps[0].props["Step"] = "50nm"
    path = tmp_path_factory.mktemp("photonics") / "Coupler.hzn"
    p.save(path)
    try:
        assert bridge.run(str(path), "Coupler_Modes", "Setup1", str(results_dir(path, "Coupler_Modes", "Setup1"))) == 0
    finally:
        scaling.activate(1.0)
    return path


def document(path):
    from hertzon.gui.doc import Document
    return Document(Project.load(path))


def test_a_report_over_the_wavelength_or_the_frequency(app, solved):
    from hertzon.gui.reports import ReportWindow
    w = ReportWindow(document(solved), Report("Index", "Rectangular", "Setup1 : Sweep", ["re(Neff(1))", "Ng(1)"]))
    # the sweep is given in nm, so is the plot, rising from left to right
    assert [w.xvar.itemText(i) for i in range(w.xvar.count())] == ["Wavelength", "Frequency"]
    assert w.xvar.currentText() == "Wavelength" and w._form.isRowVisible(w.xvar) and not w._form.isRowVisible(w.xfreq)
    ax = w.fig.axes[0]
    assert ax.get_xlabel() == "Wavelength [nm]" and list(ax.get_lines()[0].get_xdata()) == [1500, 1550, 1600]
    head, rows = w._export_rows()
    assert head[0] == "Wavelength [nm]" and [r[0] for r in rows] == [1500, 1550, 1600]
    assert rows[0][1] > rows[1][1] > rows[2][1] > 2.3                       # the index falls with the wavelength
    assert 4.0 < rows[1][2] < 4.3
    w._add_marker(1550.0)
    w.report.props.update(xmin="1500", xmax="1590")
    w.refresh()
    w.xvar.setCurrentIndex(1)
    assert w.fig.axes[0].get_xlabel() == "Freq [THz]"
    assert w.markers == pytest.approx([193.41448903]) and w.report.props["markers"].startswith("193.4144")
    assert w.fig.axes[0].get_xlim() == pytest.approx((188.549, 199.862), abs=1e-3)
    head, back = w._export_rows()
    assert head[0] == "Freq [THz]" and [r[0] for r in back] == pytest.approx([187.3702862, 193.414489, 199.8616387])
    assert [r[1:] for r in back] == [r[1:] for r in rows[::-1]]
    w.xvar.setCurrentIndex(0)
    assert w.markers == pytest.approx([1550]) and w.fig.axes[0].get_xlim() == pytest.approx((1500, 1590), abs=0.01)
    table = ReportWindow(document(solved), Report("T", "Data Table", "Setup1 : Sweep", ["re(Neff(1))"])).table
    assert table.horizontalHeaderItem(0).text() == "Wavelength [nm]"
    assert [table.item(r, 0).text() for r in range(3)] == ["1500", "1550", "1600"]


def test_the_axis_follows_the_units_of_the_sweep(app, solved):
    from hertzon.gui.reports import FreqAxis, ReportWindow, rising, x_axis
    doc = document(solved)
    doc.design.setups[0].sweeps[0].props.update(Start="187THz", Stop="200THz", Step="1THz")
    w = ReportWindow(doc, Report("Index", "Rectangular", "Setup1 : Sweep", ["re(Neff(1))"]))
    assert w.xvar.currentText() == "Frequency" and w.fig.axes[0].get_xlabel() == "Freq [THz]"
    # other models keep GHz, and have no wavelength to choose
    assert x_axis({"freq": np.array([1e9, 2e9])})[1:] == ("Freq [GHz]", "GHz")
    assert x_axis({"freq": np.array([1e9, 2e9])}, wavelength=True)[1] == "Freq [GHz]"
    axis = FreqAxis([2e14], wavelength=True)
    assert axis.x(axis.hz(1550.0)) == 1550
    x, y = rising(np.array([3.0, 2.0, 1.0]), np.array([1, 2, 3]))
    assert list(x) == [1, 2, 3] and list(y) == [3, 2, 1]


def test_an_index_over_a_size(app, solved):
    """The report over the variable of a parametric setup, as in the examples of the rib and the bend (here with the same
    solution for both sizes): at the wavelength of the setup, or at one of the sweep."""
    from hertzon.gui.reports import ReportWindow
    from hertzon.model.design import ParametricSetup
    from hertzon.solver.parametric import parametric_dir
    doc = document(solved)
    doc.design.parametrics.append(ParametricSetup("Gap", setups=["Setup1"]))
    out, rows = parametric_dir(str(solved), "Coupler_Modes", "Gap"), []
    for gap in ("200nm", "250nm"):
        shutil.copytree(results_dir(solved, "Coupler_Modes", "Setup1"), out / "variations" / gap / "Setup1")
        rows.append({"id": gap, "variables": {"gap": gap}, "state": {"Setup1": "done"}})
    (out / "table.json").write_text(json.dumps({"name": "Gap", "variations": rows}), encoding="utf-8")
    over_gap = {"families": "Gap", "family_x": "var:gap"}
    w = ReportWindow(doc, Report("Index", "Rectangular", "Setup1 : LastAdaptive", ["re(Neff(1))"], dict(over_gap)))
    ax = w.fig.axes[0]
    assert ax.get_xlabel() == "gap [nm]" and list(ax.get_lines()[0].get_xdata()) == [200, 250]
    assert ax.get_title().endswith("at 1550 nm") and ax.get_lines()[0].get_ydata()[0] == pytest.approx(2.457, abs=0.005)
    w = ReportWindow(doc, Report("Index", "Rectangular", "Setup1 : Sweep", ["re(Neff(1))"], dict(over_gap)))
    assert [w.xfreq.itemText(i)[-9:] for i in range(3)] == ["(1600 nm)", "(1550 nm)", "(1500 nm)"]
    w.xfreq.setCurrentIndex(2)
    assert w.fig.axes[0].get_title().endswith("at 1500 nm") and w.fig.axes[0].get_lines()[0].get_ydata()[0] > 2.48


def test_results_name_the_wavelength_and_the_effective_index(app, solved):
    from PySide6.QtWidgets import QComboBox, QTableWidget
    from hertzon.gui.fields import excitation_choices
    from hertzon.gui.panels import SolutionDataDialog
    from hertzon.gui.terminal_dialogs import port_field_meshes
    from hertzon.gui.trees import solution_state
    from hertzon.solver.results import ResultStore
    doc = document(solved)
    dlg = SolutionDataDialog(doc, "Setup1")
    tab = next(dlg.tabs.widget(i) for i in range(dlg.tabs.count()) if dlg.tabs.widget(i).findChildren(QTableWidget)
               and any(c.findText("Neff") >= 0 for c in dlg.tabs.widget(i).findChildren(QComboBox)))
    sol, fsel, kind, _ = tab.findChildren(QComboBox)[:4]
    sol.setCurrentText("Sweep")
    kind.setCurrentText("Neff")
    table = tab.findChildren(QTableWidget)[0]
    assert table.horizontalHeaderItem(0).text() == "Freq [THz] (wavelength)"
    assert table.item(1, 0).text() == "193.414 (1550 nm)" and fsel.itemText(2) == "193.414 THz (1550 nm)"
    _, info = port_field_meshes(doc, "1")
    assert "mode 1 (hybrid) at 193.414 THz (1550 nm): n_eff = 2.45" in info and "ohm" not in info
    st = ResultStore(results_dir(solved, "Coupler_Modes", "Setup1"))
    # every frequency of a sweep with Solve Ports Only keeps the modes of its own (it showed those of the last one)
    n = effective_index(st.sparams("Sweep")).real
    for k, nm in enumerate((1600, 1550, 1500)):
        _, info = port_field_meshes(doc, "1", "Setup1 : Sweep", mode=2, freq_index=k)
        assert f"({nm} nm): n_eff = {n[k, 1]:.5g}" in info
    assert n[0, 1] < n[1, 1] < n[2, 1]
    assert [text.split(", ")[-1][:9] for _, text in excitation_choices(st)] == ["n_eff 2.4"] * 2
    assert solution_state(doc, "Setup1") == "done"
    dlg.close()


def test_drawing_in_nanometres(app, monkeypatch, tmp_path):
    """A slab of 90 nm typed into the coordinate fields: below 0.1 um a length was taken for noise of the view, and the
    body could not be built. The grid, the default sweep and the import of a STEP file fit the model too."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFileDialog
    from hertzon.gui import main_window as MW
    from hertzon.model.design import Setup
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    w = MW.MainWindow()
    monkeypatch.setattr(w, "maybe_save", lambda *a, **k: True)
    w.edit_new_primitives = False
    w.show()
    try:
        w.des.units = "nm"
        w.start_draw("CreateBox")
        for p in (("-250", "0", "-45"), ("250", "1000", "-45"), ("250", "1000", "45")):
            for ed, v in zip((w.cx, w.cy, w.cz), p):
                ed.selectAll()
                QTest.keyClicks(ed, v)
            QTest.keyClick(w.cz, Qt.Key_Return)
            app.processEvents()
        o = w.des.objects[-1]
        props = o.history[0].props
        assert (props["Position"], props["XSize"], props["YSize"], props["ZSize"]) == ("-250,0,-45", "500", "1000", "90")
        t = w.doc.tess[o.name]
        assert t.bbox == pytest.approx((-250e-9, 0, -45e-9, 250e-9, 1e-6, 45e-9), abs=1e-15)
        assert t.volume == pytest.approx(500e-9 * 1e-6 * 90e-9, rel=1e-6)
        assert 1e-9 <= w.view.auto_spacing() <= 200e-9

        st = Setup("Setup1")
        st.props["Frequency"] = "1550nm"
        w.des.setups.append(st)
        monkeypatch.setattr(MW, "edit_sweep", lambda *a: True)
        w.add_sweep()
        assert [st.sweeps[0].props[k] for k in ("Start", "Stop", "Step")] == ["1500nm", "1600nm", "10nm"]
        st.props["Frequency"] = "10GHz"
        w.add_sweep()
        assert [st.sweeps[1].props[k] for k in ("Start", "Stop")] == ["5GHz", "15GHz"]
        st.props["Frequency"] = "1310nm"
        st.sweeps.clear()

        step = str(tmp_path / "slab.step")
        monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (step, "")))
        w.export_step()
        monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (step, "")))
        before = len(w.des.objects)
        w.import_geometry()
        assert len(w.des.objects) == before + 1
        again = w.doc.tess[w.des.objects[-1].name]
        assert again.bbox == pytest.approx(t.bbox, abs=1e-15) and again.volume == pytest.approx(t.volume, rel=1e-6)
    finally:
        w.doc.dirty = False
        w.close()
