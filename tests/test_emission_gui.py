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
    d.close()


def test_new_setup_report_and_delete(window):
    names = [e.name for e in window.des.emissions]
    window.create_report("Emission", props={"emission": "Emission_3m"})
    r = window.des.reports[-1]
    assert r.kind == "Emission" and r.props["emission"] == "Emission_3m" and r.traces[-1] == "Limit"
    assert r.name in window.report_tabs                     # it opens and says that there is no solution
    assert names == ["Emission_10m", "Emission_3m", "Emission_one_angle"]


def _solved():
    """An emission result: one harmonic per MHz, the peak at 148 MHz; 700 MHz only shows straight up."""
    f = np.arange(30, 1001) * 1e6
    level = 10 - 30 * abs(np.log(f / 148e6)) + np.where(f / 1e6 % 2 == 0, 0, -30)
    every = np.maximum(level + 1, np.where(abs(f - 700e6) < 1e5, 20.0, -90.0))
    lim = np.where(f <= 230e6, 30.0, 37.0)
    n = np.zeros(len(f))
    asked = []

    def over(at, height=None):
        asked.append((at, height))
        a = np.arange(361.0)
        v = 10 + 20 * np.log10(np.maximum(abs(np.cos(np.radians(a))), 1e-4))
        return {"freq": at, "Azimuth": a, "EmissionHorizontal": v - 5, "EmissionVertical": v, "Emission": v, "Limit": n[:361] + 30,
                "Margin": 30 - v, "EmissionAllAngles": n[:361] + 11, "AntennaHeight": n[:361] + (height or 1)}
    return {"freq": f, "Emission": level, "EmissionHorizontal": level - 5, "EmissionVertical": level, "Limit": lim,
            "Margin": lim - level, "AntennaHeight": n + 1, "Azimuth": n, "EmissionAllAngles": every, "MarginAllAngles": lim - every,
            "ElevationAllAngles": n + 90, "AzimuthAllAngles": n, "over_azimuth": over, "bytes": 1, "Vertical": n == 0,
            "period": 1e-6, "solved": f[::10], "notes": []}, asked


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
    assert round(rows[0][0]) == 148 and 700 in [round(x[0]) for x in rows]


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
