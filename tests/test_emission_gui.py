"""Emission in the window: the Signals tab of Edit Sources, the emission setup, its report before a solve."""
import os
import sys
from pathlib import Path

import numpy as np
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
    # what may be empty says what that means, and nothing is red
    means = {}
    for row in range(3):
        tab.table.selectRow(row)
        grid = tab.grid.table
        means |= {grid.item(r, 0).text(): grid.item(r, 2).text() for r in range(grid.rowCount()) if not (grid.item(r, 1) and grid.item(r, 1).text())
                  and grid.item(r, 2)}
        if row == 1:
            assert means["Ringing (% of the step)"] == "not known"
    assert not any("mpty expression" in x for x in means.values())
    d.close()


def test_several_ports_change_together(window):
    """The switches of a board with three half bridges get the same edges: select them and type them once."""
    from PySide6.QtCore import QItemSelectionModel as Q, Qt
    from hertzon.gui.dialogs import EditSourcesDialog
    d = EditSourcesDialog(window, window.des, project=window.doc.project)
    tab, ports = d.signals_tab, d.signals_tab.signals["ports"]

    def put(name, value):
        grid = tab.grid.table
        row = next(r for r in range(grid.rowCount()) if grid.item(r, 0).data(Qt.UserRole) == name)
        grid.item(row, 1).setText(value)
    tab.table.selectRow(1)
    tab.table.selectionModel().select(tab.table.model().index(2, 0), Q.Select | Q.Rows)
    assert tab.selected() == ["High_side", "Low_side"] and tab.port() == "High_side"
    put("RiseTime", "25ns")
    assert ports["High_side"]["RiseTime"] == ports["Low_side"]["RiseTime"] == "25ns" and "all 2 selected" in tab.info.text()
    put("High", "15A")                                       # not the 48 V of the other switch
    assert (ports["High_side"]["High"], ports["Low_side"]["High"]) == ("15A", "48V")
    tab.table.selectAll()                                    # the capacitor has no edges
    assert len(tab.selected()) == 3 and tab.port() == "High_side"
    put("FallTime", "")
    assert ports["C_link"]["FallTime"] == "10ns" and tab.table.item(1, 2).text() == "missing: Fall time"
    assert "enter the fall time of High_side" in tab.info.text()       # in place of the preview
    d.close()


def test_new_setup_report_and_delete(window):
    names = [e.name for e in window.des.emissions]
    window.create_report("Emission", props={"emission": "Emission_3m"})
    r = window.des.reports[-1]
    assert r.kind == "Emission" and r.props["emission"] == "Emission_3m" and r.traces[-1] == "Limit"
    assert r.name in window.report_tabs                     # it opens and says that there is no solution
    assert names == ["Emission_10m", "Emission_3m", "Emission_one_angle"]


def _solved(ringing=0.0, corner=0.0):
    """An emission result: one harmonic per MHz, the peak at 148 MHz; 700 MHz only shows straight up."""
    from hertzon.solver import emission as EM
    f = np.arange(30, 1001) * 1e6
    ring = EM.ringing(f, ringing, corner)
    level = 10 - 30 * abs(np.log(f / 148e6)) + np.where(f / 1e6 % 2 == 0, 0, -30)
    every = np.maximum(level + 1, np.where(abs(f - 700e6) < 1e5, 20.0, -90.0))
    lim = np.where(f <= 230e6, 30.0, 37.0)
    n = np.zeros(len(f))
    asked = []

    def over(at, height=None):
        asked.append((at, height))
        a = np.arange(361.0)
        v = 10 + 20 * np.log10(np.maximum(abs(np.cos(np.radians(a))), 1e-4))
        return {"freq": at, "measured": np.array([90.0]), "EmissionFullTurn": v, "Azimuth": a, "EmissionHorizontal": v - 5, "EmissionVertical": v, "Emission": v, "Limit": n[:361] + 30,
                "Margin": 30 - v, "EmissionAllAngles": n[:361] + 11, "AntennaHeight": n[:361] + (height or 1), "Ringing": n[:361] + EM.ringing(at, ringing),
                "RingingAllAngles": n[:361] + EM.ringing(at, ringing)}

    def pattern(at):
        t, p = np.meshgrid(np.radians(np.arange(181)), np.radians(np.arange(361)), indexing="ij")
        v = 1e-5 * np.sqrt(np.cos(t) ** 2 + (np.sin(t) * np.cos(p)) ** 2)
        return {"freq": at, "all": v, "parts": {"High_side": 0.8 * v, "Low_side": 0.2 * v}, "R": np.eye(3), "limit": 2e-5}
    return {"freq": f, "Emission": level, "EmissionHorizontal": level - 5, "EmissionVertical": level, "Limit": lim,
            "Margin": lim - level, "AntennaHeight": n + 1, "Azimuth": n, "EmissionAllAngles": every, "MarginAllAngles": lim - every,
            "ElevationAllAngles": n + 90, "AzimuthAllAngles": n, "over_azimuth": over, "bytes": 1,
            "EmissionFullTurn": level, "groups": ["High_side", "Low_side"], "shares": lambda k: {"High_side": 80.0, "Low_side": 20.0},
            "Emission_High_side": level - 1, "Emission_Low_side": level - 9, "pattern": pattern, "Vertical": n == 0,
            "period": 1e-6, "solved": f[::10], "notes": [], "Ringing": ring, "RingingAllAngles": ring, "ringing": ringing, "quiet": [],
            "round": bool(corner)}, asked


def test_all_angles_and_over_the_turntable(window, monkeypatch):
    """The plot as in the test, that of all angles, the table of both and the level over the angle at a peak."""
    from hertzon.gui import reports as R
    from hertzon.solver import emission as EM
    result, asked = _solved()
    monkeypatch.setattr(EM, "emission", lambda *a, **k: result)
    monkeypatch.setattr(R, "_emissions", {})
    window.create_report("Emission", props={"angles": "all"})
    r = window.des.reports[-1]
    assert r.traces == ["EmissionAllAngles", "Emission", "Limit"] and "angles" not in r.props and r.name == "Emission All Angles 1"
    tab = window.report_tabs[r.name]
    assert "elevation 90 deg" in tab.info.text() and "700 MHz" in tab.info.text()
    # at a place on the screen the strongest harmonic is meant, not the weak one next to it
    assert tab.harmonic_at(147e6) == 148e6
    tab.plotAt.emit("angle", tab.sol.currentText(), 148e6)
    r = window.des.reports[-1]
    assert r.kind == "Emission Angle" and r.props["freq"] == "148MHz" and asked[-1] == (148e6, None)
    tab = window.report_tabs[r.name]
    ax = tab.fig.axes[0]
    assert ax.get_xlabel() == "Azimuth [deg]" and "148 MHz" in ax.get_title() and ax.get_xlim() == (0, 360)
    tab.at_height.setText("1.5m")
    tab.at_height.editingFinished.emit()
    assert r.props["height"] == "1.5m" and asked[-1] == (148e6, 1.5) and "antenna at 1.5 m" in tab.info.text()
    tab.at_freq.setText("")
    tab.at_freq.editingFinished.emit()
    assert asked[-1][0] == 148e6                             # the peak closest to the limit
    head, rows = tab._export_rows()
    assert head[0] == "Azimuth [deg]" and len(rows) == 361
    # the table: the peaks of the test site and the one that only another angle shows
    window.create_report("Emission Table")
    head, rows = window.report_tabs[window.des.reports[-1].name]._export_rows()
    assert head[-2:] == ["Share_High_side [%]", "Share_Low_side [%]"] and rows[0][-2:] == [80, 20]
    assert round(rows[0][0]) == 148 and 700 in [round(x[0]) for x in rows]
    assert all(v == round(v, 1) for x in rows for v in x[1:])                  # tenths of a dB and of a percent


def test_ringing_that_is_missing_is_a_light_red_area(window, monkeypatch, tmp_path):
    """Over the highest curve, in every picture and in the exported numbers, and in words with the frequencies where it would be too much."""
    from hertzon.gui import reports as R
    from hertzon.solver import emission as EM
    asked = _solved()[1]
    result = [_solved(30.0)[0]]
    monkeypatch.setattr(EM, "emission", lambda *a, **k: result[0])
    monkeypatch.setattr(R, "_emissions", {})

    def area(tab):
        return [c for c in tab.fig.axes[0].collections if c.get_label().startswith("Ringing")]

    def shown(kind, **props):
        window.create_report(kind, props=props)
        return window.report_tabs[window.des.reports[-1].name]
    tab = shown("Emission")
    ax, (red,) = tab.fig.axes[0], area(tab)
    assert red.get_label() == "Ringing can add 30 dB" in [t.get_text() for t in ax.get_legend().get_texts()] and 0 < red.get_alpha() < 0.3
    x, y = red.get_paths()[0].vertices.T
    assert y.max() == pytest.approx(40, abs=0.1) and x[y.argmax()] == pytest.approx(148) and ax.get_ylim()[1] > 40
    assert "No ringing is entered. It can add about 30 dB around its frequency (light red): over the limit if it rings at" in tab.info.text()
    head, rows = tab._export_rows()
    k = head.index("Emission+Ringing [dBµV/m]")
    top = {round(x[k - 1]): x[k] for x in rows if np.isfinite(x[k])}
    assert top[148] == pytest.approx(40) and top[1000] == pytest.approx(result[0]["Emission"][-1])
    tab = shown("Emission", angles="all")                    # over all angles, not over the level of the test site
    (red,), head = area(tab), tab._export_rows()[0]
    assert red.get_paths()[0].vertices[:, 1].max() == pytest.approx(41, abs=0.1) and "EmissionAllAngles+RingingAllAngles [dBµV/m]" in head
    tab.report.traces[:] = ["Margin"]                        # a margin gets smaller
    tab.refresh()
    (red,), head = area(tab), tab._export_rows()[0]
    assert red.get_paths()[0].vertices[:, 1].min() == pytest.approx(-10, abs=0.1) and head[-1] == "Margin-Ringing [dB]"
    tab = shown("Emission Angle", freq="148MHz")
    assert len(area(tab)) == 1 and "no ringing is entered, which can add about 30 dB at this frequency" in tab.info.text() and asked == []
    assert "No ringing is entered, which can add about 30 dB at this frequency" in shown("Emission Pattern", freq="148MHz").info.text()
    (red,), tab = area(shown("Emission Angle", freq="600MHz")), shown("Emission Angle", freq="1000MHz")          # a part of it, nothing any more
    assert 0 < float(red.get_label().split()[3]) < 20 and not area(tab) and "inging" not in tab.info.text()
    assert not any("inging" in h for h in tab._export_rows()[0])
    tab = shown("Emission Table")
    head, rows = tab._export_rows()
    assert rows[0][head.index("Ringing [dB]")] == 30 and "around its frequency: over the limit if" in tab.info.text()        # no light red in a table
    result[0] = _solved(10.0, 5e-9)[0]                       # edges with round corners: the area is higher than the allowance, which counts from sharp ones
    R._emissions.clear()
    tab = shown("Emission")
    (red,), most = area(tab), 10 + 20 * np.log10(np.pi * 500e6 * 5e-9)
    assert red.get_label() == f"Ringing can add up to {most:.3g} dB" and "about 10 dB to the level of sharp corners around its frequency (light red)" in tab.info.text()
    result[0] = _solved()[0]                                 # the signals have their ringing now
    R._emissions.clear()
    tab = shown("Emission")
    assert not area(tab) and "inging" not in tab.info.text() and not any("inging" in h for h in tab._export_rows()[0])


def test_a_result_near_or_over_the_limit_is_said(window, monkeypatch):
    """A margin below the uncertainty of a measurement is not safe, and a level over the limit is not shown as a negative margin."""
    from hertzon.gui import reports as R
    from hertzon.solver import emission as EM
    result, _ = _solved()
    monkeypatch.setattr(EM, "emission", lambda *a, **k: result)
    monkeypatch.setattr(R, "_emissions", {})
    window.create_report("Emission")
    tab = window.report_tabs[window.des.reports[-1].name]

    def text(more):
        r = {**result, **{k: result[k] - more for k in ("Margin", "MarginAllAngles")}}
        return tab._emission_text({"emission": r, "setup": window.des.emissions[0]})
    assert ": 20.0 dB at 148 MHz" in text(0) and "All angles: 17.0 dB at 700 MHz" in text(0) and "uncertainty" not in text(0)
    assert ": 5.0 dB at 148 MHz" in text(15) and "less than the uncertainty of a measurement (6.3 dB). All angles: 2.0 dB" in text(15)
    over = text(23)
    assert "Over EN 5" in over and " by 3.0 dB</span> at 148 MHz" in over and "over by 6.0 dB</span> at 700 MHz" in over and "uncertainty" not in over
    assert "Above the line: " in over and "Above the line" not in text(15)


def test_setup_dialog_takes_empty_steps(window, monkeypatch):
    """Turntable and height step are empty by default; a step is kept."""
    from PySide6.QtWidgets import QMessageBox
    from hertzon.gui import dialogs as D
    said = []
    for how in ("warning", "critical", "information"):
        monkeypatch.setattr(QMessageBox, how, staticmethod(lambda *a, **k: said.append(a[2])))
    es = window.des.emissions[0]

    def ok(dlg):
        dlg.accept()
        return dlg.result()
    monkeypatch.setattr(D.NamedPropsDialog, "exec", ok)
    assert D.edit_emission(window, window.doc, es) and not said
    assert es.props["AngleStep"] == es.props["HeightStep"] == ""
    es.props["AngleStep"] = "45deg"
    assert D.edit_emission(window, window.doc, es) and es.props["AngleStep"] == "45deg" and not said


def test_polar_cuts(window, monkeypatch):
    """The report by direction: three cuts with the limit, one cut with the measured angle, the exported curves as drawn."""
    from hertzon.gui import reports as R
    from hertzon.solver import emission as EM
    result, _ = _solved()
    monkeypatch.setattr(EM, "emission", lambda *a, **k: result)
    monkeypatch.setattr(R, "_emissions", {})
    window.create_report("Emission Pattern", props={"freq": "148MHz"})
    r = window.des.reports[-1]
    tab = window.report_tabs[r.name]
    assert [a.get_title() for a in tab.fig.axes] == ["Horizontal", "Vertical at 0 deg", "Vertical at 90 deg"]
    assert "20 µV/m" in tab.info.text() and "148 MHz" in tab.info.text()
    r.props["cut"] = "Horizontal"
    tab.refresh()
    ax, = tab.fig.axes
    drawn = {x.get_label(): x for x in ax.lines if not x.get_label().startswith("_")}
    assert np.max(drawn["Emission"].get_ydata()) == pytest.approx(10) and drawn["Limit: EN 55032 Class B (residential)"].get_ydata()[0] == pytest.approx(20)
    assert np.degrees(drawn["Measured angles"].get_xdata()) == pytest.approx([90])
    curves = {n: (x, y) for n, x, y in tab._export_curves()[1]}
    assert curves["Emission [µV/m]"][1] == pytest.approx(drawn["Emission"].get_ydata()) and len(curves["Measured [µV/m]"][0]) == 1
    r.props["scale"] = "dBµV/m"
    tab.refresh()
    assert np.max(tab.cut_curves("Horizontal")[0][2]) == pytest.approx(20)
    assert "+X" in [t.get_text() for t in tab.fig.axes[0].get_xticklabels()][0]


def test_emc_test_makes_the_setup_and_its_reports(window, monkeypatch):
    """Right click on Results > EMC Test: the picture follows the choices, OK makes the emission setup and the reports."""
    from PySide6.QtWidgets import QDialog, QMenu
    from hertzon.gui import emc_test as T
    m = QMenu()
    window._fill_report_menu(m)
    assert m.actions()[0].text() == "EMC Test..."
    seen, ringing = [], False

    def choose(dlg):
        dlg.show()
        texts = [dlg.standard.itemText(i) for i in range(dlg.standard.count())]
        assert "EN IEC 61000-6-4 (industrial): equipment without its own standard" in texts
        assert all("(" in x for x in texts[:-1]) and texts[-1] == "No limit line"
        dlg.standard.setCurrentIndex(dlg.standard.findData("FCC Part 15 Class B"))
        assert "Converted" in dlg.limit.text()
        dlg.distance.setCurrentText("3m")
        assert "Converted" not in dlg.limit.text() and "40 dBµV/m to 88 MHz" in dlg.limit.text()
        assert dlg.ringing.isVisible() is not ringing and ("No ringing is entered for High_side." in dlg.ringing.text()) is not ringing
        dlg.distance.setCurrentText("three")
        assert not dlg.buttons.button(dlg.buttons.StandardButton.Ok).isEnabled()
        dlg.distance.setCurrentText("3m")
        before = dlg.picture.grab().toImage()
        sides = lambda: [dlg.front.itemData(i) for i in range(dlg.front.count())]  # noqa: E731
        assert sides() == ["+X", "+Y", "-X", "-Y"] and dlg.props["Front"] == "+X"
        dlg.front.setCurrentIndex(dlg.front.findData("-Y"))
        assert dlg.picture.grab().toImage() != before and np.array_equal(dlg.picture.site.R[:, 0], [0, -1, 0])
        dlg.up.setCurrentIndex(dlg.up.findData("-Z"))
        assert dlg.props["Front"] == "-Y" and sides() == ["+X", "-Y", "-X", "+Y"]               # turned over, the same side in front
        dlg.up.setCurrentIndex(dlg.up.findData("+Y"))
        assert dlg.props["Front"] == "+X"                                                       # this side points down now
        dlg.up.setCurrentIndex(dlg.up.findData("+X"))
        assert dlg.props["Front"] == "+Y" and sides() == ["+Y", "+Z", "-Y", "-Z"]
        dlg.front.setCurrentIndex(dlg.front.findData("+Z"))
        dlg.turn.setCurrentIndex(dlg.turn.findData("90deg"))
        drawn = []
        with monkeypatch.context() as c:
            c.setattr(T.SitePicture, "_text", lambda self, p, x, y, s, *a, **k: drawn.append(s))
            dlg.picture.grab()
        assert [x for x in drawn if x.endswith("°")] == ["0°", "90°", "180°", "270°"]         # unless another first angle is entered
        dlg.first.setText("45deg")
        assert dlg.picture.grab().toImage() != before
        assert np.degrees(dlg.picture.site.measured) == pytest.approx([45, 135, 225, 315])
        for b, kind, angles in dlg.boxes:
            b.setChecked(kind in ("Emission", "Emission Angle") and angles in ("", "sources"))
        seen.append(dlg)
        dlg.close()                         # tests of other dialogs look for the one that is visible
        return QDialog.Accepted
    monkeypatch.setattr(T.EmcTestDialog, "exec", choose)
    analyzed = []
    monkeypatch.setattr(window, "analyze", analyzed.append)     # offered at the end, the signals are there
    n = len(window.des.reports)
    window.emc_test()
    assert analyzed == [["Setup1"]] and [s.name for s in window.des.setups] == ["Setup1"]
    es = window.des.emissions[-1]
    assert es.name == "FCC_Part_15_Class_B_3m"
    assert {k: es.props[k] for k in ("Distance", "Up", "Front", "AngleStep", "AngleStart", "Limit", "TableHeight")} == {
        "Distance": "3m", "Up": "+X", "Front": "+Z", "AngleStep": "90deg", "AngleStart": "45deg", "Limit": "FCC Part 15 Class B", "TableHeight": "0.8m"}
    made = window.des.reports[n:]
    assert [r.kind for r in made] == ["Emission", "Emission", "Emission Angle"] and all(r.props["emission"] == es.name for r in made)
    assert made[1].traces == ["Emission", "Emission_High_side", "Emission_Low_side", "Limit"]
    window.doc.undo()
    assert es.name not in [e.name for e in window.des.emissions]
    # the switches of an imported board have no levels yet: the Signals tab opens before the analysis is offered
    from hertzon.model import signals as SG
    s = SG.get(window.des)
    s["ports"]["High_side"].update(High="", RiseTime="", RingAmplitude="15%", RingFrequency="150MHz")
    SG.set_(window.des, s)
    ringing = True
    opened = []
    monkeypatch.setattr(window, "edit_sources", lambda signals=False: opened.append((signals, len(analyzed))))
    window.emc_test()
    assert opened == [(True, 1)] and len(analyzed) == 2


def test_picture_of_the_board_from_every_side():
    """The board on the table of the EMC test: its own colours, what is near covers what is far, and nothing of the air around it."""
    from types import SimpleNamespace as N
    from PySide6.QtGui import QColor
    from hertzon.gui.board_image import EDGE, BoardImage
    box = np.array([[0, 1, 2], [0, 2, 3], [4, 6, 5], [4, 7, 6], [0, 5, 1], [0, 4, 5], [1, 5, 6], [1, 6, 2], [2, 6, 7], [2, 7, 3], [3, 7, 4], [3, 4, 0]])

    def solid(name, lo, hi, color, dim=3, **props):
        x = [[(lo, hi)[i][0], (lo, hi)[j][1], (lo, hi)[k][2]] for k in (0, 1) for i, j in ((0, 0), (1, 0), (1, 1), (0, 1))]
        return (N(name=name, color=color, **{"material": "FR4_epoxy", "transparency": 0.6, "model": True, **props}),
                N(points=np.array(x, np.float32), tris=box if dim == 3 else box[:2], dim=dim))
    parts = [solid("Top", (12, 6, 1), (20, 10, 1), "#ff0000", 2, material="vacuum", transparency=0),            # a sheet on the corner +X +Y
             solid("Board", (0, 0, 0), (20, 10, 1), "#00ff00"), solid("Bottom", (0, 0, -0.1), (8, 4, 0), "#0000ff", material="copper"),
             solid("Air", (-50, -50, -50), (50, 50, 50), "#ffffff", material="vacuum"), solid("Case", (-9, -9, -9), (30, 30, 30), "#111111", transparency=0.9),
             solid("Probe", (-5, 0, 0), (0, 5, 5), "#222222", model=False)]
    b = BoardImage(N(design=N(objects=[o for o, _ in parts]), tess={o.name: t for o, t in parts}))
    assert b.size == pytest.approx([20, 10, 1.1])

    def corners(right, up):
        """Left and right above, left and right below."""
        img = b.image(right, up)
        x, y = (6 * EDGE, img.width() - 6 * EDGE), (6 * EDGE, img.height() - 6 * EDGE)
        assert QColor(img.pixelColor(img.width() // 2, 0)).name() == "#14281e"                  # the line around the board
        return ["rgb"[int(np.argmax(QColor(img.pixelColor(i, j)).getRgb()[:3]))] for j in y for i in x]
    assert corners((1, 0, 0), (0, 1, 0)) == ["g", "r", "g", "g"]                                # from above
    assert corners((0, 1, 0), (-1, 0, 0)) == ["g", "g", "g", "r"]                               # +Y to the antenna
    assert corners((1, 0, 0), (0, -1, 0)) == ["b", "g", "g", "g"]                               # turned over: the other side of it
    img = b.image((1, 0, 0), (0, 1, 0))
    assert (img.width(), img.height()) == (600, 303) and b.image((1, 0, 0), (0, 0, 1)).height() == 39
    assert BoardImage(N(design=N(objects=[]), tess={})).image((1, 0, 0), (0, 1, 0)) is None


def test_plots_of_the_board_in_operation(window, monkeypatch):
    """EmissionPattern and NearMagneticField: settings in Properties, a wrong value is refused, no plot without a solution."""
    from hertzon.gui import plot_props as PP, site_fields as SF
    from PySide6.QtWidgets import QMessageBox
    said = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: said.append(a[2])))
    window.plot_site_field("NearMagneticField", ask=False)
    assert "Analyze" in said[0]
    window.plot_site_field("EmissionPattern", ask=False, freq="148MHz")
    fp = window.des.field_plots[-1]
    props, vals, maps = PP.rows(window.doc, fp)
    assert vals["emission"] == "Emission_10m" and vals["freq"] == "148MHz"
    assert next(p for p in props if p.name == "source").choices == ("All", "High_side", "Low_side")
    PP.apply(window.doc, fp, "scale", "2", maps)
    assert fp.props["scale"] == "2"
    with pytest.raises(ValueError):
        PP.apply(window.doc, fp, "freq", "fast", maps)
    assert SF.reason(window.doc, SF.EMISSION) == ""


def test_emc_test_of_a_design_without_setup_and_signals(window, monkeypatch):
    """A board that was just imported: the test adds the analysis that suits it, opens the signals and offers to analyze."""
    from PySide6.QtWidgets import QDialog, QMessageBox
    from hertzon.gui import dialogs as D, emc_test as T
    from hertzon.model.design import Setup
    from hertzon.model import schema
    d = window.des
    infinite = Setup("Setup1")
    infinite.props = {**schema.defaults(schema.PLANAR_SETUP), "Board": "Infinite"}
    d.setups[:], d.reports[:], d.emissions[:] = [infinite], [], []
    d.settings.pop("Signals")
    said, opened, analyzed = [], [], []

    def choose(dlg):
        said.append(dlg.sweep.text())
        return QDialog.Accepted

    def signals(dlg):
        opened.append(dlg.tabs.currentWidget() is dlg.signals_tab)
        return QDialog.Rejected
    monkeypatch.setattr(T.EmcTestDialog, "exec", choose)
    monkeypatch.setattr(D.EditSourcesDialog, "exec", signals)
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: said.append(a[2]) or QMessageBox.No))
    monkeypatch.setattr(window, "analyze", analyzed.append)
    window.emc_test()
    assert "Add the setup EMC" in said[0] and "'EMC' is solved" in said[1] and opened == [True] and not analyzed
    st = d.setups[-1]
    assert [s.name for s in d.setups] == ["Setup1", "EMC"] and infinite.props["Board"] == "Infinite"
    assert {k: st.props[k] for k in ("Board", "MeshLevel", "ViaSpacing", "Frequency")} == {
        "Board": "As drawn", "MeshLevel": "Coarse", "ViaSpacing": "", "Frequency": "1GHz"}
    assert [r.kind for r in d.reports] == ["Emission", "Emission", "Emission Angle", "Emission Pattern", "Emission Table"]
    assert {r.solution for r in d.reports} == {"EMC : EMC"}


def test_limit_lines_show_where_they_apply(window):
    """In the lists of the setup dialog and the Properties, with the stored value unchanged."""
    from PySide6.QtWidgets import QComboBox
    from hertzon.gui.props import PropertyGrid
    from hertzon.model import schema
    changed = []
    g = PropertyGrid()
    g.set(schema.EMISSION, dict(window.des.emissions[0].props), window.doc.evaluator())
    g.changed.connect(lambda *a: changed.append(a))
    combo = next(c for c in g.findChildren(QComboBox) if c.findText("FCC Part 15 Class A (commercial, industrial)") >= 0)
    assert combo.currentText() == "EN 55032 Class B (residential)" and combo.findText("Custom") >= 0
    combo.setCurrentText("EN IEC 61000-6-4 (industrial)")
    assert g.values["Limit"] == "EN IEC 61000-6-4" and changed


def test_both_switches_take_their_column_of_a_file(window, tmp_path):
    """Load Waveforms... with both switches selected: the voltage gets the column in V, the current that in A, and the bandwidth counts for both. A
    second file changes nothing by itself, and the text says so."""
    from PySide6.QtCore import QItemSelectionModel
    from hertzon.gui.dialogs import EditSourcesDialog
    t = np.arange(12500) * 2e-9
    v = np.interp((t / 1e-5) % 1 * 1e-5, [0, 1e-6, 1.02e-6, 4.995e-6, 5.025e-6, 1e-5], [0, 0, 1, 1, 0, 0]) + np.random.default_rng(1).normal(0, 0.004, len(t))
    for name in ("one.csv", "two.csv"):
        (tmp_path / name).write_text("Time (s),CH1 (V),CH2 (A)\n" + "".join(f"{a:.9e},{48 * b:.4f},{20 * b:.4f}\n" for a, b in zip(t, v)))
    d = EditSourcesDialog(window, window.des, project=window.doc.project)
    tab = d.signals_tab
    port = {tab.table.item(r, 0).text(): r for r in range(tab.table.rowCount())}
    tab.table.selectRow(port["High_side"])
    tab.table.selectionModel().select(tab.table.model().index(port["Low_side"], 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
    tab.load(path=str(tmp_path / "one.csv"))
    p = tab.signals["ports"]
    assert p["High_side"]["Column"] == "one.csv : CH2 (A)" and p["Low_side"]["Column"] == "one.csv : CH1 (V)" and "No port has it" not in tab.info.text()
    rows = {tab.grid.table.item(r, 0).text(): r for r in range(tab.grid.table.rowCount())}
    tab.grid.table.item(rows["Bandwidth"], 1).setText("500MHz")
    assert p["High_side"]["Bandwidth"] == p["Low_side"]["Bandwidth"] == "500MHz"
    tab.load(path=str(tmp_path / "two.csv"))
    assert p["High_side"]["Column"] == "one.csv : CH2 (A)" and "two.csv: 12500 points, CH1 (V), CH2 (A). No port has it yet" in tab.info.text()
    tab.take.click()
    assert p["High_side"]["Waveform"] == p["Low_side"]["Waveform"] == "Trapezoid"
    assert float(p["High_side"]["High"][:-1]) == pytest.approx(20, abs=0.1) and float(p["Low_side"]["High"][:-1]) == pytest.approx(48, abs=0.2)
    d.close()


def test_trapezoid_from_a_loaded_waveform(window, tmp_path, monkeypatch):
    """The Signals tab: what is in the file of an oscilloscope, up to where it is right, and a trapezoid from it."""
    from PySide6.QtWidgets import QMessageBox
    from hertzon.gui.dialogs import EditSourcesDialog
    from hertzon.model import signals as SG
    t = np.arange(12500) * 2e-9
    v = 48 * np.interp((t / 1e-5) % 1 * 1e-5, [0, 1e-6, 1.02e-6, 4.995e-6, 5.025e-6, 1e-5], [0, 0, 1, 1, 0, 0])
    v += np.random.default_rng(1).normal(0, 0.2, len(t))
    f = tmp_path / "scope.csv"
    f.write_text("Time (s),CH1 (V)\n" + "".join(f"{a:.9e},{b:.4f}\n" for a, b in zip(t, v)))
    d = EditSourcesDialog(window, window.des, project=window.doc.project)
    tab = d.signals_tab
    tab.table.selectRow(2)
    assert not tab.take.isEnabled()
    tab.signals["data"]["scope.csv"] = SG.read_csv(f)
    tab.signals["ports"]["Low_side"].update(Waveform="Data", Column="scope.csv : CH1 (V)")
    tab._selected()
    assert tab.take.isEnabled() and "duty cycle 40 %" in tab.info.text() and "noise" in tab.info.text()
    rows = {tab.grid.table.item(r, 0).text(): r for r in range(tab.grid.table.rowCount())}
    assert {"Waveform column", "Bandwidth", "Spectrum"} < set(rows) and not {"Corner time", "Rise time (0 to 100 %)", "Rising edge at"} & set(rows)
    assert tab.grid.table.item(rows["Bandwidth"], 2).text() == "not known" and "Enter the bandwidth of the oscilloscope" in tab.info.text()
    for text, answer in (("0.2MHz", "a bandwidth of 0.2 MHz is too low"), ("350MHz", "There the spectrum of its edges counts")):
        tab.grid.table.item(rows["Bandwidth"], 1).setText(text)
        assert answer in tab.info.text() and "Enter the bandwidth of" not in tab.info.text() and tab.take.isEnabled()
    tab.freq.setText("150kHz")
    tab.preview()
    assert "Low_side: the waveform switches at 100 kHz, but the switching frequency is 150 kHz" in tab.info.text()
    asked = []
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes))
    tab.take.click()
    assert tab.freq.text() == "100kHz" and "Use 100 kHz?" in asked[0]
    p = tab.signals["ports"]["Low_side"]
    assert p["Waveform"] == "Trapezoid" and float(p["High"][:-1]) == pytest.approx(48, abs=0.1) and p["Drive"] == "Voltage"
    assert float(p["RiseTime"][:-2]) == pytest.approx(20, abs=1.5) and "noise" not in tab.info.text() and not tab.take.isEnabled()
    rows = {tab.grid.table.item(r, 0).text(): r for r in range(tab.grid.table.rowCount())}
    assert "Corner time" in rows and "Bandwidth" not in rows
    # the edge stays where it is in the file, beside the delay of this port
    assert float(tab.grid.table.item(rows["Rising edge at"], 1).text()[:-2]) > 0 and p["Delay"] == "0ns"
    d.close()
