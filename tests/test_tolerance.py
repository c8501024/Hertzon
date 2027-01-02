"""Optimization > Tolerance (#950): the limits of the tolerances, alone and combined, for circuits and Planar MoM."""
import itertools
import json
import os

import numpy as np
import pytest

from hertzon.model.circuit import Component as C
from hertzon.model.design import Design, Optimization, ParametricSetup, Project, Report, circuit_setup
from hertzon.solver import parametric as SP
from hertzon.solver import tolerance as T
from hertzon.solver.results import ResultStore, run_status

NOMINAL = {"w": "1mm", "s": "0.2mm", "h": "0.5mm", "er": "3.66", "c": "1pF"}
MAX = {"calc": "dB(S(1,1))", "solution": "Setup1 : Sweep", "func": "Max", "start": "2GHz", "stop": "2GHz"}


def tol(variable, lower, upper, **kw):
    return {"variable": variable, "lower": lower, "upper": upper, **kw}


def plan(*tols, nominal=NOMINAL, middle=False):
    ev = Design(name="D", variables=dict(nominal)).evaluator()
    return T.plan(ParametricSetup("T", tolerances=list(tols), props={"MiddleValues": str(middle)}), nominal, ev)


def s11_db(zt, rl):
    """S11 at 2 GHz: the quarter-wave line turns the port rl into zt^2 / rl."""
    z = zt ** 2 / rl
    return 20 * np.log10(abs((z - 50) / (z + 50)))


def _project(tmp_path, kind="circuit", tols=(tol("zt", "-10%", "10%"), tol("rl", "-5", "10"))):
    """A quarter-wave line (2 GHz) of 60 ohm between 50 and 100 ohm."""
    p = Project()
    d = Design(name="Match", kind=kind)
    d.variables = {"zt": "60ohm", "rl": "100ohm", "len": "90deg"}
    if kind == "circuit":
        d.components = [C("Port1", "PORT", 20, 40, 0, {"Z0": "50ohm"}),
                        C("TL1", "TLIN", 60, 0, 0, {"Z0": "zt", "E": "len", "F": "2GHz"}),
                        C("Port2", "PORT", 100, 40, 0, {"Z0": "rl"})]
    st = circuit_setup()
    st.sweeps[0].props.update(Start="1.9GHz", Stop="2.1GHz", Count="5")
    d.setups.append(st)
    d.parametrics.append(ParametricSetup("Tol1", setups=["Setup1"], calcs=[dict(MAX)], tolerances=[dict(t) for t in tols]))
    d.optimizations.append(Optimization("Opt1", "Setup1 : Sweep", goals=[
        {"calc": "dB(S(1, 1))", "start": "1.95GHz", "stop": "2.05GHz", "cond": "<=", "value": "-10", "weight": "1"}]))
    p.designs = [d]
    p.save(tmp_path / "match.hzn")
    return p, d


def _run(p):
    out = SP.parametric_dir(p.path, "Match", "Tol1")
    out.mkdir(parents=True, exist_ok=True)
    return SP.ParametricRun(p.path, "Match", "Tol1", out).run(), out


def _app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


# ---- the analyses ------------------------------------------------------------------------------------
def test_nominal_every_limit_alone_and_all_combinations():
    four = [tol("w", "-0.5mil", "0.5mil", group="etch"), tol("s", "-0.5mil", "0.5mil", group="etch", direction="-"),
            tol("h", "-10%", "10%"), tol("er", "-0.05", "0.05"), tol("c", "-5%", "5%")]
    rows, info = plan(*four)
    assert len(rows) == 1 + 2 * 4 + 2 ** 4 and info["note"] == ""
    assert rows[0]["variables"] == NOMINAL and not any(rows[0]["levels"].values())
    up = next(r["variables"] for r in rows if r["levels"] == {"etch": 1, "h": 0, "er": 0, "c": 0})
    assert (up["w"], up["s"], up["h"]) == ("1.0127mm", "0.1873mm", "0.5mm")          # the gap gets narrower
    assert {(r["levels"]["etch"], r["levels"]["h"], r["levels"]["er"], r["levels"]["c"]) for r in rows[9:]} == \
        set(itertools.product((-1, 1), repeat=4))
    rows, _ = plan(*four, middle=True)
    assert len(rows) == 3 ** 4 + 2 * 4                                              # and alone at half the limits
    assert len({json.dumps(r["variables"]) for r in rows}) == len(rows)
    assert any(r["variables"]["er"] == "3.685" for r in rows)


def test_one_sided_tolerance_is_not_solved_twice():
    rows, info = plan(tol("c", "0", "5%"), tol("h", "-10%", "10%"))
    assert [r["levels"]["c"] for r in rows].count(-1) == 0 and len(rows) == 6
    assert len({json.dumps(r["variables"]) for r in rows}) == 6


def test_a_small_tolerance_of_a_large_value_is_not_rounded():
    rows, _ = plan(tol("x", "-0.01", "0.01"), nominal={"x": "1234.567mil"})
    assert [r["variables"]["x"] for r in rows] == ["1234.567mil", "1234.557mil", "1234.577mil"]


def test_limits_in_another_unit_of_the_same_kind():
    ev = Design(name="D").evaluator()
    for text, nominal, want in (("-0.5mil", "1mm", -0.0127), ("-100fF", "1pF", -0.1), ("-500mohm", "50ohm", -0.5),
                                ("-50MHz", "2.4GHz", -0.05), ("-5 %", "-2mm", -0.1)):
        assert T.deviation(text, nominal, ev) == pytest.approx(want)


def test_one_tolerance_that_is_not_combined_misses_nothing():
    assert plan(tol("w", "-10%", "10%", combine="False"))[1]["note"] == ""


def test_analyses_that_are_not_solved_are_named():
    _, info = plan(tol("w", "-10%", "10%"))
    rows = [{"state": {"Setup1": s}, "calcs": {}} for s in ("done", "aborted", "pending")]
    assert any(x.startswith("2 of 3 analyses are not solved") for x in T.scope_text(info, rows))
    assert not any("not solved" in x for x in T.scope_text(info, rows[:1]))


def test_too_many_to_combine():
    nominal = {f"v{i}": "1mm" for i in range(7)}
    tols = [tol(v, "-10%", "10%") for v in nominal]
    rows, info = plan(*tols, nominal=nominal)
    assert len(rows) == 15 and "worst case can be missed" in info["note"] and "7 tolerances" in info["note"]
    tols[6]["combine"] = "False"
    rows, info = plan(*tols, nominal=nominal)
    assert len(rows) == 1 + 14 + 64 and "v6 is analyzed alone" in info["note"]


@pytest.mark.parametrize("bad, text", [
    (tol("w", "1mm", "2mm"), "negative or 0"), (tol("w", "", ""), "both limits are 0"), (tol("w", "x", "1mm"), "is no limit"),
    (tol("er", "-0.5mil", "0"), "is no limit"), (tol("w", "nan", "1mm"), "is no limit"), (tol("w", "-1GHz", "0"), "is no limit"),
    (tol("c", "-1nH", "0"), "is no limit"), (tol("q", "-1", "1"), "not a variable"),
    (tol("w", "-1%", "1%", group="h"), "Group 'h'")])
def test_wrong_limits_are_refused(bad, text):
    with pytest.raises(ValueError, match=text):
        plan(bad, tol("h", "-1%", "1%"))


def test_a_project_without_tolerances_is_written_as_before(tmp_path):
    p, d = _project(tmp_path)
    got = Project.load(p.path).designs[0].parametrics[0]
    assert got.tolerances == d.parametrics[0].tolerances
    d.parametrics = [ParametricSetup("Par1")]
    assert set(p.to_dict()["designs"][0]["parametrics"][0]) == {"name", "sweeps", "setups", "calcs", "props"}


def test_renamed_variable():
    from hertzon.model.varrename import rename_variable
    import inspect
    p = Project()
    d = Design(name="D", variables={"w": "1mm"})
    d.parametrics = [ParametricSetup("T", tolerances=[tol("w", "-1%", "1%")])]
    p.designs = [d]
    args = {"project": p, "proj": p, "design": d, "des": d, "old": "w", "new": "width"}
    rename_variable(*[args[k] for k in inspect.signature(rename_variable).parameters if k in args])
    assert d.parametrics[0].tolerances[0]["variable"] == "width"


# ---- results against the exact answer ------------------------------------------------------------------
def test_range_and_influences_are_exact(tmp_path):
    p, _ = _project(tmp_path)
    ok, out = _run(p)
    t = SP.read_table(out)
    assert ok and len(t["variations"]) == 9 and run_status(out)["failed"] == 0
    (a,) = T.assess(t)
    zt, rl = (54, 60, 66), (95, 100, 110)
    every = [s11_db(z, r) for z in zt for r in rl if (z == 60) == (r == 100) or 60 == z or r == 100]
    assert a["nominal"] == pytest.approx(s11_db(60, 100), abs=1e-5)
    assert (a["min"], a["max"]) == pytest.approx((min(every), max(every)), abs=1e-5)
    got = {x["name"]: (x["lower"], x["upper"]) for x in a["tolerances"]}
    assert got["zt"] == pytest.approx((s11_db(54, 100), s11_db(66, 100)), abs=1e-5)
    assert got["rl"] == pytest.approx((s11_db(60, 95), s11_db(60, 110)), abs=1e-5)
    assert a["worst"]["max"] == {"zt": -1, "rl": 1}
    text = " ".join(T.scope_text(t["tolerance"], t["variations"]))
    assert "Only zt, rl change, everything else is ideal" in text and "not varied: len" in text and "%" not in text


def test_frequency_of_a_resonance():
    """A series LC to ground: f = 1 / (2 pi sqrt(L C)), L +-5 %."""
    data = {"freq": np.linspace(0.9e9, 1.1e9, 2001), "z0": np.full((2001, 1), 50.0)}
    c = {"calc": "dB(S(1,1))", "func": "Frequency of Min"}
    for k in (0.95, 1.0, 1.05):
        f = data["freq"]
        z = 1 + 1j * (500 * k * f / 1e9 - 500 / (f / 1e9))
        data["S"] = (2 * z / (2 * z + 50))[:, None, None]
        v = SP.calc_value(c, data, Design(name="D").evaluator())
        assert v == pytest.approx(1e9 / np.sqrt(k), abs=0.6e5)
    assert SP.calc_value({**c, "start": "1GHz", "stop": "1.01GHz"}, data, Design(name="D").evaluator()) == 1e9


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
@pytest.mark.parametrize("name, stopped", [("zt", 0), ("rl", 1)])        # a line of 0 ohm gives nan, a port of 0 ohm stops
def test_failed_analyses_are_counted(tmp_path, name, stopped):
    p, d = _project(tmp_path, tols=(tol(name, "-100%", "10%"),))
    ok, out = _run(p)
    t = SP.read_table(out)
    assert ok and run_status(out)["failed"] == stopped
    assert "1 of 3 analyses failed" in " ".join(T.scope_text(t["tolerance"], t["variations"]))
    (a,) = T.assess(t)
    assert a["missing"] == 1 and a["tolerances"][0]["lower"] is None and a["max"] is not None


# ---- kinds of designs ----------------------------------------------------------------------------------
@pytest.mark.parametrize("solution, ok", [("Planar MoM", True), ("Modal", False)])
def test_planar_designs_yes_3d_designs_not_yet(tmp_path, monkeypatch, solution, ok):
    class Solver:
        error, progress = "", 100.0

        def __init__(self, n, x, texts, folder, cmd, env):
            z = float(texts["zt"].replace("ohm", "")) ** 2 / 100
            f = np.linspace(1.9e9, 2.1e9, 5)
            ResultStore(folder).save_sparams("Sweep", f, np.full((5, 1, 1), (z - 50) / (z + 50), complex),
                                            np.full((5, 1), 50.0), [{"name": "Port1"}])

        def finished(self):
            return True

        def succeeded(self):
            return True
    monkeypatch.setattr("hertzon.solver.optimize.Evaluation", Solver)
    p, d = _project(tmp_path, kind="3d", tols=(tol("zt", "-10%", "10%"),))
    d.settings["SolutionType"] = solution
    p.save(p.path)
    if not ok:
        with pytest.raises(ValueError, match="not yet for 3D designs"):
            _run(p)
        return
    done, out = _run(p)
    (a,) = T.assess(SP.read_table(out))
    assert done and a["max"] == pytest.approx(s11_db(54, 100), abs=1e-6)


# ---- window ----------------------------------------------------------------------------------------------
def test_report_shows_nominal_curve_range_and_goals(tmp_path):
    _app()
    from hertzon.gui.doc import Document
    from hertzon.gui.reports import FAMILY_ALL, ReportWindow
    p, _ = _project(tmp_path)
    _run(p)
    doc = Document(Project.load(p.path))
    doc.set_design("Match")
    tr, sol = "dB(S(1,1))", "Setup1 : Sweep"
    w = ReportWindow(doc, Report("XY", "Rectangular", sol, [tr], props={"families": "Tol1", "goals": "Opt1"}))
    ax = w.fig.axes[0]
    lines = {ln.get_label(): ln for ln in ax.get_lines()}
    assert set(lines) == {f"{tr}  nominal", f"Goal {tr} <= -10"}
    assert lines[f"{tr}  nominal"].get_ydata()[2] == pytest.approx(s11_db(60, 100), abs=1e-4)
    assert list(lines[f"Goal {tr} <= -10"].get_xdata()) == [1.95, 2.05]
    (a,) = T.assess(SP.read_table(SP.parametric_dir(p.path, "Match", "Tol1")))
    xy = ax.collections[0].get_paths()[0].vertices
    at = xy[np.isclose(xy[:, 0], 2.0), 1]
    assert (at.min(), at.max()) == pytest.approx((a["min"], a["max"]), abs=1e-4)
    assert "everything else is ideal" in w.info.text()
    # the exported data are the curves drawn, and the table has the same columns
    got = {n: (x, y) for n, x, y in w._export_curves()[1]}
    assert [len(y) for _, y in got.values()] == [5, 5, 5, 2]
    t = ReportWindow(doc, Report("T", "Data Table", sol, [tr], props={"families": "Tol1"}))
    assert [t.table.horizontalHeaderItem(c).text().split("  ")[-1].split(" [")[0] for c in range(1, 4)] == \
        ["nominal", "lowest", "highest"]
    assert float(t.table.item(2, 3).text()) == pytest.approx(a["max"], abs=1e-3)
    w = ReportWindow(doc, Report("All", "Rectangular", sol, [tr], props={"families": "Tol1", "family_show": FAMILY_ALL}))
    assert len(w.fig.axes[0].get_lines()) == 9 and not w.fig.axes[0].collections


def test_dialog_results_window_and_analysis(tmp_path, monkeypatch):
    _app()
    from hertzon.gui.main_window import MainWindow
    from hertzon.gui.tolerance import ToleranceDialog, ToleranceResults, new_tolerance
    p, _ = _project(tmp_path)
    w = MainWindow()
    try:
        w.file_open(p.path)
        w.doc.set_design("Match")
        new = new_tolerance(w.doc)
        assert new.tolerances == [] and [c["func"] for c in new.calcs] == ["Max"]      # the goal; no tolerance assumed
        dlg = ToleranceDialog(w, w.doc, new)
        monkeypatch.setattr("hertzon.gui.tolerance.QMessageBox.warning", lambda *a: None)
        assert not dlg._store()
        dlg._add()
        assert dlg.tols.item(0, 2).text() == "" and "both limits are 0" in dlg.status.text()
        dlg.tols.item(0, 2).setText("-10%")
        dlg.tols.item(0, 3).setText("10%")
        dlg.tols.cellWidget(0, 7).setCurrentText("Other")
        dlg.tols.item(0, 8).setText("data sheet")
        assert "3 analyses" in dlg.status.text() and dlg._store()
        assert new.tolerances == [tol("zt", "-10%", "10%", group="", direction="+", kind="Other", source="data sheet",
                                      combine="True")]
        ps = w.des.parametrics[0]
        dlg = ToleranceDialog(w, w.doc, ps, original=ps)
        before = [dict(t) for t in ps.tolerances]
        assert dlg._store() and [{k: t[k] for k in ("variable", "lower", "upper")} for t in ps.tolerances] == before
        # the limits are those of the nominal design, also while a variation is shown
        _run(p)
        w.show_variation("Tol1", {"zt": "54ohm", "rl": "100ohm"})
        jobs = []
        monkeypatch.setattr(w.solver, "submit", jobs.append)
        monkeypatch.setattr(w, "file_save", lambda: True)
        assert w.analyze_parametric("Tol1", show=False) and jobs[0].parametric == "Tol1"
        assert w.des.variables["zt"] == "60ohm"
        r = ToleranceResults(w, "Tol1", SP.parametric_dir(p.path, "Match", "Tol1"))
        cells = [[r.influence.item(i, c).text() for c in range(6)] for i in range(r.influence.rowCount())]
        assert [c[1] for c in cells] == ["zt alone", "rl alone", "All analyses, lowest to highest"]
        assert float(cells[0][2]) == pytest.approx(s11_db(54, 100), abs=0.01)
        assert r.table.rowCount() == 9 and "zt lower, rl upper" in r.summary.text() and "everything else is ideal" in r.scope.text()
    finally:
        w.doc.dirty = False
        w.close()


# ---- AI assistants -----------------------------------------------------------------------------------------
def test_mcp(tmp_path, monkeypatch):
    from hertzon.mcp import tools
    from hertzon.mcp.protocol import Server
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HERTZON_MCP_MODE", "file")
    p, d = _project(tmp_path)
    d.parametrics = []
    p.save(p.path)
    srv = Server("hertzon", "test", tools.INSTRUCTIONS, tools.TOOLS)

    def call(tool, error=False, **args):
        r = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": tool, "arguments": {"project": p.path, "design": "Match", **args}}})["result"]
        assert r["isError"] == error, r
        return r["content"][0]["text"] if error else json.loads(r["content"][0]["text"])
    assert "at least one tolerance" in call("set_tolerance", error=True)
    assert "kind must be one of" in call("set_tolerance", error=True, tolerances=[tol("zt", "-1%", "1%", kind="x")])
    r = call("set_tolerance", tolerances=[tol("zt", "-10%", "10%", source="data sheet")], calcs=[MAX])
    assert r["analyses"] == 3 and r["not_varied"] == ["rl", "len"] and r["created"]
    name = r["name"]
    assert "tolerance setup" in call("set_parametric", error=True, name=name)
    call("run_simulation", parametric=name)
    assert call("get_status", parametric=name, wait_seconds=60)["state"] == "done"
    r = call("get_results", parametric=name)
    assert r["results"][0]["max"] == pytest.approx(s11_db(54, 100), abs=1e-5)
    assert "everything else is ideal" in r["scope"][0]


def test_typing_a_limit_updates_the_number_of_analyses(tmp_path):
    """While a cell is edited its editor is the widget of the cell."""
    app = _app()
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLineEdit
    from hertzon.gui.doc import Document
    from hertzon.gui.tolerance import ToleranceDialog
    p, _ = _project(tmp_path, tols=(tol("zt", "-10%", "0"),))
    doc = Document()
    doc.project = p
    doc.set_design("Match")
    dlg = ToleranceDialog(None, doc, p.designs[0].parametrics[0])
    dlg.show()
    try:
        for text, want in (("10%", "3 analyses"), ("1GHz", "is no limit")):
            item = dlg.tols.item(0, 3)
            dlg.tols.setCurrentItem(item)
            dlg.tols.editItem(item)
            editor = dlg.tols.cellWidget(0, 3)
            assert isinstance(editor, QLineEdit)
            editor.selectAll()
            QTest.keyClicks(editor, text)
            QTest.keyClick(editor, Qt.Key_Tab)
            app.processEvents()
            assert want in dlg.status.text()
    finally:
        dlg.close()
