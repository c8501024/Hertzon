"""The TDR report: plot, table and export show the same, unsuitable sweeps are refused in the plot (no FEM solve)."""
import csv
import os
from pathlib import Path

import numpy as np
import pytest

from test_tdr import line, sweep

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
EX = Path(__file__).resolve().parents[1] / "examples" / "TDR_Launch.hzn"
ZA, TA = 376.730313668 * 0.2, 0.04 / 299792458
STEP = [(ZA, TA), (ZA / 1.5, 1.5 * TA), (ZA, TA)]
PORTS = [{"number": k, "name": str(k), "kind": "Wave Port", "modes": 1} for k in (1, 2)]


def _store(st, name, f, sections):
    """Exact S-parameters as the solver stores them for wave ports that are not renormalized: referred to their Zo."""
    zo = np.full((len(f), 2), ZA, complex)
    st.save_sparams(name, f, line(f, sections, ZA, ZA), zo[0].real, PORTS, zo=zo, gamma=2j * np.pi * f[:, None] / 299792458.0 * np.ones(2))


@pytest.fixture
def doc(tmp_path):
    from PySide6.QtWidgets import QApplication
    from hertzon.gui.doc import Document
    from hertzon.model.design import Project
    from hertzon.solver.results import ResultStore, results_dir
    QApplication.instance() or QApplication([])
    p = Project.load(EX)
    p.designs = [p.design("KnownStep")]
    p.save(tmp_path / "t.hzn")
    st = ResultStore(results_dir(tmp_path / "t.hzn", "KnownStep", "Setup1"))
    f = sweep(1e8, 1e10)
    _store(st, "Sweep", f, STEP)
    _store(st, "High", f[9:], STEP)
    _store(st, "LastAdaptive", f[-1:], STEP)
    return Document(p)


def _csv(path):
    rows = list(csv.reader(open(path, encoding="utf-8-sig")))
    return rows[0], np.array(rows[1:], float)


def test_plot_table_and_export_show_the_same(doc, tmp_path):
    from hertzon.gui.reports import ReportWindow
    r, t = doc.design.reports
    r.props["markers"] = "130,800"
    w = ReportWindow(doc, r)
    assert [w.sol.itemText(i) for i in range(w.sol.count())] == ["Setup1 : High", "Setup1 : Sweep"]     # no LastAdaptive
    ax = w.fig.axes[0]
    assert ax.get_xlabel() == "Round-trip time [ps]" and "TDRZ(1) [Ω]" == ax.get_ylabel()
    x, y = ax.lines[0].get_data()
    assert np.interp([130, 450, 800], x, y) == pytest.approx([75.35, 51.05, 72.92], abs=0.1)
    assert [float(w.mtable.item(i, 2).text()) for i in (0, 1)] == pytest.approx([75.35, 72.92], abs=0.1)
    assert "rise time 100 ps" in w.info.text() and "50 ohm" in w.info.text()
    w.export_to(str(tmp_path / "p.csv"))
    head, rows = _csv(tmp_path / "p.csv")
    assert head == ["Round-trip time [ps]", "TDRZ(1) [Ω]"]
    np.testing.assert_allclose(rows, np.stack([x, y], 1), rtol=1e-8, atol=1e-8)
    tab = ReportWindow(doc, t)
    tab.export_to(str(tmp_path / "t.csv"))
    head, rows = _csv(tmp_path / "t.csv")
    assert head == [tab.table.horizontalHeaderItem(c).text() for c in range(3)]
    assert tab.table.rowCount() == len(rows) == len(x)
    assert float(tab.table.item(40, 1).text()) == pytest.approx(rows[40, 1], rel=1e-5)


def test_reference_impedance(doc):
    from hertzon.gui.reports import ReportWindow
    w = ReportWindow(doc, doc.design.reports[0])
    w._set_prop("reference", "75.35ohm")
    x, y = w.fig.axes[0].lines[0].get_data()
    assert y[0] == pytest.approx(75.35, abs=0.1) and np.interp(450, x, y) == pytest.approx(50.23, abs=0.1)
    w._set_prop("reference", "50+10j ohm")
    assert "not a real, positive impedance" in w.info.text() and not w.fig.axes


def test_unsuitable_sweep_leaves_no_curve(doc):
    from hertzon.gui.reports import ReportWindow
    w = ReportWindow(doc, doc.design.reports[0])
    assert w.fig.axes
    w.sol.setCurrentText("Setup1 : High")
    assert not w.fig.axes and "from 0.1GHz to 10GHz in" in " ".join(w.fig.texts[0].get_text().split())
    w.sol.setCurrentText("Setup1 : Sweep")
    assert w.fig.axes[0].lines
    w.report.traces[:] = ["dB(S(1,1))"]
    w.refresh()
    assert "not quantities over frequency" in w.info.text()


def test_new_report_takes_the_sweep_that_works(monkeypatch):
    from types import SimpleNamespace
    from hertzon.gui import reports
    from hertzon.gui.main_window import MainWindow
    sols = {"Setup1 : High": np.arange(10, 100) * 1e8, "Setup1 : Sweep": np.arange(1, 101) * 1e8}
    monkeypatch.setattr(reports, "load_solution", lambda doc, s, root=None: (None, s, {"freq": sols[s]}))
    assert [s for s in sols if MainWindow._tdr_sweep(SimpleNamespace(doc=None), s)] == ["Setup1 : Sweep"]


def test_mcp_creates_it():
    from hertzon.mcp.tools import REPORT_KINDS
    assert {"TDR", "TDR Table"} <= set(REPORT_KINDS)


def test_families_of_different_length_keep_their_times(doc, tmp_path):
    """Variations of a parametric setup: a curve each; the table and the export give each its own time column."""
    import json
    from hertzon.gui.reports import ReportWindow
    from hertzon.model.design import ParametricSetup
    from hertzon.solver.parametric import parametric_dir
    from hertzon.solver.results import ResultStore
    doc.design.parametrics.append(ParametricSetup("Par", setups=["Setup1"]))
    out, table, f = parametric_dir(doc.project.path, "KnownStep", "Par"), [], sweep(1e8, 1e10)
    for i, k in enumerate((1, 2)):
        _store(ResultStore(out / "variations" / f"v{i}" / "Setup1"), "Sweep", f, [(z, k * t) for z, t in STEP])
        table.append({"id": f"v{i}", "variables": {"L": f"{40 * k}mm"}, "state": {"Setup1": "done"}})
    (out / "table.json").write_text(json.dumps({"variables": ["L"], "variations": table}))
    for r in doc.design.reports:
        r.props["families"] = "Par"
    w = ReportWindow(doc, doc.design.reports[0])
    assert len(w.fig.axes[0].lines) == 2, w.info.text()
    doc.design.reports[1].traces[:] = ["TDRZ(1)"]
    t = ReportWindow(doc, doc.design.reports[1])
    assert t.table.columnCount() == 4, t.info.text()
    t.export_to(str(tmp_path / "f.csv"))
    assert next(csv.reader(open(tmp_path / "f.csv", encoding="utf-8-sig"))) == \
        [t.table.horizontalHeaderItem(c).text() for c in range(4)]
