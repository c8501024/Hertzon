"""3D radiation patterns on the model: solution and frequency per plot, the settings of field plots and patterns in
Properties, and the animation of a pattern over frequency with one colour scale and size reference."""
import os

import numpy as np
import pytest

FREQS = [2e9, 1e9, 3e9]             # in the order of solving, not ascending


@pytest.fixture
def win(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from hertzon.gui import doc as D, radiation as R
    from hertzon.gui.main_window import MainWindow
    from hertzon.model import schema
    from hertzon.model.design import FieldPlot, InfiniteSphere, Setup, Sweep
    from hertzon.solver.results import ResultStore
    R._cache.clear()
    w = MainWindow()
    monkeypatch.setattr(w, "maybe_save", lambda *a, **k: True)
    w.show()
    d = w.doc.design
    d.add_object("CreateBox", "Box1", Position="0,0,0", XSize="10mm", YSize="10mm", ZSize="10mm")
    d.setups.append(Setup("Setup1", props=schema.defaults(schema.SETUP),
                          sweeps=[Sweep("FF", schema.defaults(schema.SWEEP))]))
    d.spheres.append(InfiniteSphere("Sphere1"))
    w.doc.project.path = str(tmp_path / "p.hzn")
    st = ResultStore(D.result_dir(w.doc, "Setup1"))
    st.folder.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(1)
    vis = rng.normal(size=(3, 40)) * 0.05
    for label, fs in (("LastAdaptive", [2.4e9]), ("FF", FREQS)):
        arr = {"vis": vis, "wns": vis / np.linalg.norm(vis, axis=0) * 1e-4, "stamp": np.array([1])}
        for k, f in enumerate(fs):
            arr.update({f"freq_{k}": np.array([f]), f"E_{k}_1": rng.normal(size=(3, 40)) * (k + 1) + 0j,
                        f"H_{k}_1": rng.normal(size=(3, 40)) / 377 + 0j, f"Prad_{k}_1": np.array([0.5])})
        st.save_npz(f"huygens_{label}.npz", **arr)
        n = len(fs)
        st.save_sparams(label, fs, np.full((n, 1, 1), 0.1 + 0j), np.full((n, 1), 50.0), ["1"])
    d.field_plots.append(FieldPlot("Pat", "RadiationField", "LastAdaptive",
                                   props={"sphere": "Sphere1", "trace": "dB(rETotal)", "range": "30", "scale": "0.6"}))
    w.doc.commit("model")
    monkeypatch.setattr("hertzon.gui.main_window.solution_state", lambda *a: "ok")
    w.settle = lambda n=8: [app.processEvents() for _ in range(n)]
    yield w
    w.close()


def _row(win, title, tab=None):
    g = win.props.tabs.currentWidget() if tab is None else win.props.tabs.widget(tab)
    for r in range(g.table.rowCount()):
        if g.table.item(r, 0).text() == title:
            return g.table.cellWidget(r, 1) or g.table.item(r, 1)
    raise KeyError(title)


def _bar_title(win, name="Pat"):
    return win.view.overlay_bars.get(name, [""])[0]


def test_solutions_and_frequencies(win):
    from hertzon.gui import radiation as R
    assert R.resolve(win.doc, "LastAdaptive", "Sphere1") == "Setup1 : LastAdaptive"      # older projects
    assert R.solutions(win.doc, "Sphere1") == ["Setup1 : LastAdaptive", "Setup1 : FF"]
    fs = R.frequencies(win.doc, "Setup1 : FF", "Sphere1")
    assert fs == [(1, 1e9), (0, 2e9), (2, 3e9)]
    assert R.pick(fs, "2.9e9") == 2 and R.pick(fs, "", "FF") == 1 and R.pick(fs, None, "LastAdaptive") == 0


def test_pattern_settings_in_properties(win):
    fp = win.des.field_plots[0]
    win._project_selected(("fieldplot", "Pat"))
    assert win.props.target == ("fieldplot", "Pat")
    assert _row(win, "Solution").currentText() == "Setup1 : LastAdaptive"
    assert "2.4 GHz" in _bar_title(win), [win.msgs.item(i).text() for i in range(win.msgs.count())]
    _row(win, "Solution").setCurrentText("Setup1 : FF")
    win.settle()
    c = _row(win, "Frequency")
    assert [c.itemText(i) for i in range(c.count())] == ["1 GHz", "2 GHz", "3 GHz"]
    assert c.currentText() == "2 GHz"                         # the nearest one to 2.4 GHz
    c.setCurrentText("3 GHz")
    win.settle()
    assert fp.solution == "Setup1 : FF" and float(fp.props["freq"]) == 3e9
    assert "3 GHz" in _bar_title(win) and "at 3 GHz (Setup1 : FF)" in win._overlay_info["Pat"]
    assert _row(win, "Frequency") is c                        # the panel keeps the focus for the next one
    _row(win, "Dynamic range [dB]").setText("20 dB")
    win.settle()
    assert fp.props["range"] == "20" and _row(win, "Dynamic range [dB]").text() == "20"
    _row(win, "Dynamic range [dB]").setText("x")               # not usable: the old value again
    win.settle()
    assert fp.props["range"] == "20" and _row(win, "Dynamic range [dB]").text() == "20"
    win.doc.undo()
    win.doc.undo()                                            # panel and view follow
    win.settle()
    assert _row(win, "Frequency").currentText() == "2 GHz" and "2 GHz" in _bar_title(win)
    _row(win, "Name").setText("Pattern")
    win.settle()
    assert win.props.target == ("fieldplot", "Pattern") and list(win.view.overlay_actors) == ["Pattern"]


def test_sphere_shows_its_pattern_settings(win):
    win._project_selected(("sphere", "Sphere1"))
    assert [win.props.tabs.tabText(i) for i in range(win.props.tabs.count())] == ["General", "Pat"]
    _row(win, "Solution").setCurrentText("Setup1 : FF")
    win.settle()
    assert win.des.field_plots[0].solution == "Setup1 : FF" and win.props.target == ("sphere", "Sphere1")
    # without a pattern on the model: one click shows it
    win.des.field_plots.clear()
    win.doc.commit("fields", geometry=False)
    win.settle()
    g = win.props.tabs.currentWidget()
    g._set("ShowPattern", "True")
    win.settle()
    assert [p.solution for p in win.des.field_plots] == ["Setup1 : LastAdaptive"]
    assert _row(win, "Frequency").currentText() == "2.4 GHz"


def test_field_plot_settings_in_properties(win, monkeypatch):
    from hertzon.gui import fields as F
    from hertzon.model.design import FieldPlot
    freqs = {"Setup1 : LastAdaptive": [2.4e9], "Setup1 : FF": FREQS}
    monkeypatch.setattr(F, "field_solutions", lambda doc: list(freqs))
    monkeypatch.setattr(F, "solution_frequencies", lambda doc, s: freqs[s])
    drawn = []
    monkeypatch.setattr(win, "show_field_plot", lambda n, focus=True: drawn.append(n))
    fp = FieldPlot("M", "Mag_E", "Setup1 : LastAdaptive", plane="XY@", props={"freq": "0", "port": "1", "phase": "0"})
    win.des.field_plots.append(fp)
    win.props.show_field_plot("M")
    _row(win, "Solution").setCurrentText("Setup1 : FF")
    win.settle()
    assert fp.props["freq"] == "0" and _row(win, "Frequency").currentText() == "2 GHz"
    _row(win, "Frequency").setCurrentText("1 GHz")
    _row(win, "Phase [deg]").setText("90")
    _row(win, "Plot on").setCurrentText("XZ")
    _row(win, "Cut position").setText("2mm")
    _row(win, "Quantity").setCurrentText("Vector_E")
    win.settle()
    assert (fp.props["freq"], fp.props["phase"], fp.plane, fp.quantity) == ("1", "90", "XZ@2mm", "Vector_E")
    assert drawn == ["M", "M"]                                # several changes in a row are drawn once


def test_animation_over_frequency_keeps_scale_and_size(win, monkeypatch):
    from hertzon.gui import animation as A
    fp = win.des.field_plots[0]
    fp.solution = "Setup1 : FF"
    win._project_selected(("fieldplot", "Pat"))
    assert win.anim_plot == "Pat"
    seen = []
    monkeypatch.setattr(A.AnimationSetupDialog, "exec",
                        lambda dlg: seen.append([dlg.var.itemText(i) for i in range(dlg.var.count())]) or 1)
    win.toggle_animation()
    win.anim_bar.pause()
    assert seen == [["Frequency"]] and win.anim_bar.names == ["Pat"]
    fr = win.anim_bar.frames
    assert [label for label, _ in fr] == ["Freq = 1 GHz", "Freq = 2 GHz", "Freq = 3 GHz"]
    mesh = [p["Pat"][0] for _, p in fr]
    assert len({tuple(kw["clim"]) for _, kw in mesh}) == 1
    assert [f"{g} GHz" in kw["scalar_bar_args"]["title"] for g, (_, kw) in zip((1, 2, 3), mesh)] == [True] * 3
    # the radius is the same function of the value in every frame
    lo, hi = mesh[0][1]["clim"]
    b = np.asarray(win.doc.model_bbox())
    c, R = (b[:3] + b[3:]) / 2, 0.6 * np.linalg.norm(b[3:] - b[:3])
    peaks = []
    for g, kw in mesh:
        v = np.asarray(g.point_data[kw["scalars"]])
        assert np.allclose(np.linalg.norm(g.points - c, axis=1), R * np.clip((v - lo) / (hi - lo), 0, None), atol=1e-6 * R)
        peaks.append(v.max())
    assert np.isclose(max(peaks), hi) and min(peaks) < hi
    win.anim_bar.slider.setValue(2)
    win.anim_bar.b_close.click()                              # back to the plot's own frequency and scale
    assert "1 GHz" in _bar_title(win) and not win.anim_bar.frames


def test_one_frequency_cannot_be_animated(win, monkeypatch):
    from hertzon.gui import main_window as MW
    said = []
    monkeypatch.setattr(MW.QMessageBox, "information", lambda *a: said.append(a[2]))
    win._project_selected(("fieldplot", "Pat"))
    win.toggle_animation()
    assert said and "Save far fields" in said[0] and not win.anim_bar.frames


def test_pattern_follows_the_coordinate_system_of_the_sphere():
    from hertzon.gui import radiation as R
    th, ph = np.radians([0.0, 90.0]), np.radians([0.0, 90.0])
    d = {"theta": th, "phi": ph, "v": np.zeros((2, 2)), "quantity": "GainTotal", "unit": "dB", "freq": 1e9,
         "R": np.array([[0.0, 0, 1], [1, 0, 0], [0, 1, 0]])}           # local z is global x
    g = R._meshes((-1, 0, 0, 1, 0, 0), {"range": "30", "scale": "0.5"}, d, 0.0)[0][0]
    assert np.allclose(g.points[0], [1, 0, 0])


def test_dialog_changes_solution_and_frequency(win, monkeypatch):
    from PySide6.QtWidgets import QComboBox, QDialog

    def choose(dlg):
        qty, sol, freq = dlg.findChildren(QComboBox)
        qty.setCurrentText("dB(DirTotal)")
        sol.setCurrentText("Setup1 : FF")
        assert freq.currentText() == "2 GHz"
        freq.setCurrentText("1 GHz")
        return QDialog.Accepted
    monkeypatch.setattr(QDialog, "exec", choose)
    win.modify_field_plot("Pat")
    fp = win.des.field_plots[0]
    assert fp.solution == "Setup1 : FF" and fp.props["trace"] == "dB(DirTotal)" and float(fp.props["freq"]) == 1e9
    assert "DirTotal [dB]\n1 GHz" in _bar_title(win)
    win.overlay_pattern("Sphere1")
    assert win.des.field_plots[1].solution == "Setup1 : FF"
