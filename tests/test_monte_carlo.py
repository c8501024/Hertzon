"""Optimization > Tolerance, method Monte Carlo (#950): random samples between the limits, for circuits and Planar MoM."""
import json

import numpy as np
import pytest
from scipy.stats import kstest, truncnorm, uniform

from hertzon.model.design import ParametricSetup, Project, Report
from hertzon.solver import parametric as SP
from hertzon.solver import tolerance as T
from hertzon.solver.optimization import split_value
from hertzon.solver.results import run_status
from test_tolerance import MAX, NOMINAL, _app, _project, _run, s11_db, tol

MC = {"Method": "Monte Carlo"}
TR, SOL = "dB(S(1,1))", "Setup1 : Sweep"


def plan(*tols, nominal=NOMINAL, **props):
    from hertzon.model.design import Design
    ev = Design(name="D", variables=dict(nominal)).evaluator()
    return T.plan(ParametricSetup("T", tolerances=list(tols), props={**MC, **{k: str(v) for k, v in props.items()}}), nominal, ev)


def values(rows, name):
    return np.array([split_value(r["variables"][name])[0] for r in rows if r.get("sample")])


def project(tmp_path, tols=(tol("zt", "-10%", "10%"),), **props):
    p, d = _project(tmp_path, tols=tols)
    d.parametrics[0].props.update(MC, **{k: str(v) for k, v in props.items()})
    p.save(p.path)
    return p, d


# ---- the samples ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("sigmas, exact", [(3, truncnorm(-3, 3, scale=1 / 3)), (1, truncnorm(-1, 1)), (None, uniform(-1, 2))])
def test_distribution(sigmas, exact):
    u = T.random_levels(1, "w", 20000, sigmas)
    assert abs(u).max() <= 1 and kstest(u, exact.cdf).pvalue > 1e-3
    other = T.random_levels(1, "h", 20000, sigmas)                      # the tolerances are independent
    assert abs(np.corrcoef(u, other)[0, 1]) < 0.03


def test_the_seed_gives_the_same_samples_again():
    a = plan(tol("w", "-10%", "10%"), tol("h", "-10%", "10%"), Samples=50)[0]
    assert a == plan(tol("w", "-10%", "10%"), tol("h", "-10%", "10%"), Samples=50)[0]
    more = plan(tol("h", "-10%", "10%"), tol("w", "-10%", "10%"), tol("c", "-5%", "5%"), Samples=80)[0]
    assert np.array_equal(values(more, "w")[:50], values(a, "w"))       # more samples and another tolerance keep them
    assert not np.any(values(plan(tol("w", "-10%", "10%"), Samples=50, Seed=2)[0], "w") == values(a, "w"))
    # the numbers themselves: a stored seed has to mean the same on every computer and in every later version
    assert [r["variables"]["w"] for r in a[:4]] == ["1mm", "0.9601449955mm", "1.034414198mm", "0.9945392348mm"]


def test_a_group_shares_its_random_number():
    rows, _ = plan(tol("w", "-0.5mil", "0.5mil", group="etch"), tol("s", "-0.5mil", "0.5mil", group="etch", direction="-"),
                   tol("h", "-10%", "10%"), Samples=100)
    w, s, h = (values(rows, k) for k in "wsh")
    assert np.allclose(w + s, 1.2) and np.ptp(w) > 0.01                # the gap gets narrower by what the trace gets wider
    assert abs(np.corrcoef(w, h)[0, 1]) < 0.4


def test_nominal_design_first_and_unequal_limits():
    rows, info = plan(tol("c", "0", "5%"), tol("er", "-0.1", "0.3"), Samples=2000, Distribution="Uniform")
    assert len(rows) == 2001 and rows[0]["variables"] == {"c": "1pF", "er": "3.66"} and T.is_nominal(rows[0])
    assert not any(T.is_nominal(r) for r in rows[1:])
    c, er = values(rows, "c"), values(rows, "er")                       # centred between the limits
    assert 1 <= c.min() < 1.001 and 1.049 < c.max() <= 1.05 and er.mean() == pytest.approx(3.76, abs=0.01)
    assert 3.56 <= er.min() and er.max() <= 3.96 and info["not_varied"] == ["w", "s", "h"]


@pytest.mark.parametrize("props, text", [({"Samples": 19}, "from 20 to 2000"), ({"Samples": 2001}, "from 20 to 2000"),
                                         ({"Samples": "many"}, "no whole number"), ({"Samples": 20.5}, "no whole number"),
                                         ({"Seed": -1}, "0 or a positive"), ({"LimitSigmas": 0}, "from 0.1 to 100"),
                                         ({"LimitSigmas": "nan"}, "no number")])
def test_wrong_options_are_refused(props, text):
    with pytest.raises(ValueError, match=text):
        plan(tol("w", "-1%", "1%"), **props)


def test_standard_deviation_is_shown():
    ps = ParametricSetup("T", props=dict(MC))
    assert T.deviation_text(ps, tol("w", "-0.3", "0.3"), "1mm") == "0.1mm"
    ps.props["Distribution"] = "Uniform"
    assert T.deviation_text(ps, tol("w", "-0.3", "0.3"), "1mm") == "0.1732mm"


def test_shares_as_numpy_and_without_missing_values():
    v = np.random.default_rng(1).normal(size=(101, 3))
    v[:20, 1] = np.nan
    v[:90, 2] = np.inf
    q = T.shares(v)
    for name, p in T.SHARES:
        assert q[name][:2] == pytest.approx([np.percentile(v[:, 0], p), np.percentile(v[20:, 1], p)])
        assert np.isnan(q[name][2])                                     # only 11 values
    assert T.shares(v[:19]) is None


# ---- results against the exact answer -------------------------------------------------------------------
def test_spread_against_the_exact_distribution(tmp_path):
    """One tolerance, S11 rises with the impedance falling: its quantiles are S11 at the quantiles of the impedance."""
    n = 600
    p, _ = project(tmp_path, Samples=n)
    ok, out = _run(p)
    t = SP.read_table(out)
    assert ok and len(t["variations"]) == n + 1
    (s,) = T.statistics(t)
    zt = truncnorm(-3, 3, loc=60, scale=2)
    assert s["nominal"] == pytest.approx(s11_db(60, 100), abs=1e-5) and s["samples"] == n and s["missing"] == 0
    for name, q in (("median", 0.5), ("5 %", 0.05), ("95 %", 0.95)):
        x = zt.ppf(1 - q)
        slope = abs(s11_db(x + 0.01, 100) - s11_db(x - 0.01, 100)) / 0.02
        error = slope * np.sqrt(q * (1 - q) / n) / zt.pdf(x)            # standard error of a quantile of n samples
        assert abs(s[name] - s11_db(x, 100)) < 4 * error and error < 0.25          # of a range of 4 dB
    z = values(t["variations"], "zt")                                  # and every sample is solved with its own values
    assert (s["min"], s["max"]) == pytest.approx((s11_db(z.max(), 100), s11_db(z.min(), 100)), abs=1e-4)
    assert s["max_sample"] == int(np.argmin(z)) + 1
    text = " ".join(T.scope_text(t["tolerance"], t["variations"]))
    assert "600 random samples, normal distribution cut off at the limits (3 standard deviations), seed 1" in text
    assert "assumption" in text and "not real boards" in text and "yield" not in text.lower()


def test_stopped_run(tmp_path, monkeypatch):
    """The samples solved so far are shown, with their number; the same setup solves all of them afterwards."""
    _app()
    p, _ = project(tmp_path, Samples=60)
    solve, n = SP.CircuitVariation, []

    def stop(*a, **kw):
        n.append(1)
        if len(n) == 31:
            (SP.parametric_dir(p.path, "Match", "Tol1") / "ABORT").touch()
        return solve(*a, **kw)
    monkeypatch.setattr(SP, "CircuitVariation", stop)
    ok, out = _run(p)
    t = SP.read_table(out)
    (s,) = T.statistics(t)
    assert not ok and run_status(out)["state"] == "aborted"
    assert s["samples"] == 30 and s["missing"] == 30 and s["median"] is not None
    assert "30 of 61 analyses are not solved" in " ".join(T.scope_text(t["tolerance"], t["variations"]))
    ax = _report(p).fig.axes[0]
    assert any("5 to 95 % of 30 samples" in x for x in ax.get_legend_handles_labels()[1])
    monkeypatch.setattr(SP, "CircuitVariation", solve)
    assert _run(p)[0]
    (full,) = T.statistics(SP.read_table(out))
    assert full["samples"] == 60 and full["nominal"] == s["nominal"]


def test_too_few_solved_samples_have_no_shares(tmp_path):
    table = {"calcs": ["c"], "variations": [{"levels": {"a": 0}, "calcs": {"c": 5.0}}] +
             [{"levels": {"a": 0.1}, "sample": k, "calcs": {"c": float(k)}} for k in range(1, 20)]}
    (s,) = T.statistics(table)
    assert (s["median"], s["5 %"], s["min"], s["max"], s["nominal"]) == (None, None, 1, 19, 5)


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_samples_without_a_value_are_counted(tmp_path):
    p, _ = project(tmp_path, tols=(tol("rl", "-200%", "0"),), Samples=40, Distribution="Uniform")      # a port below 0 ohm
    _run(p)
    t = SP.read_table(SP.parametric_dir(p.path, "Match", "Tol1"))
    (s,) = T.statistics(t)
    bad = int(np.sum(values(t["variations"], "rl") <= 0))
    print("MISSING", s["missing"], "BAD", bad)
    assert 5 < bad < 35 and s["missing"] == bad and s["samples"] == 40 - bad
    assert f"{bad} of 41 analyses failed" in " ".join(T.scope_text(t["tolerance"], t["variations"]))


def test_results_of_an_earlier_seed_are_removed(tmp_path):
    p, d = project(tmp_path, Samples=20)
    _, out = _run(p)
    d.parametrics[0].props["Seed"] = "2"
    p.save(p.path)
    _run(p)
    assert {f.name for f in (out / "variations").iterdir()} == {r["id"] for r in SP.read_table(out)["variations"]}


def test_a_limits_setup_is_unchanged(tmp_path):
    """Without the new options (a project of an earlier version) the setup is the limits method and is written as it was."""
    p, d = _project(tmp_path)
    for k in ("Method", "Samples", "Distribution", "LimitSigmas", "Seed"):
        assert k not in d.parametrics[0].props
    before = json.dumps(p.to_dict()["designs"][0]["parametrics"])
    got = Project.load(p.path)
    assert json.dumps(got.to_dict()["designs"][0]["parametrics"]) == before
    rows, info = SP.plan_variations(got, got.designs[0], got.designs[0].parametrics[0])
    assert len(rows) == 9 and not T.is_monte_carlo(info) and not any("sample" in r for r in rows)


def test_planar_mom_reuses_the_samples_of_a_shorter_run(tmp_path, monkeypatch):
    from hertzon.solver.results import ResultStore
    solved = []

    class Solver:
        error, progress = "", 100.0

        def __init__(self, n, x, texts, folder, cmd, env):
            solved.append(texts["zt"])
            z = split_value(texts["zt"])[0] ** 2 / 100
            f = np.linspace(1.9e9, 2.1e9, 5)
            st = ResultStore(folder)
            st.save_sparams("Sweep", f, np.full((5, 1, 1), (z - 50) / (z + 50), complex), np.full((5, 1), 50.0), [{"name": "Port1"}])
            q = Project.load(cmd[3])
            st.write_json("status.json", {"state": "done", **SP._setup_keys(q, "Match", "Setup1")})

        def finished(self):
            return True

        def succeeded(self):
            return True
    monkeypatch.setattr("hertzon.solver.optimize.Evaluation", Solver)
    p, d = _project(tmp_path, kind="3d", tols=(tol("zt", "-10%", "10%"),))
    d.settings["SolutionType"] = "Planar MoM"
    d.parametrics[0].props.update(MC, Samples="20")
    p.save(p.path)
    assert _run(p)[0] and len(solved) == 21
    d.parametrics[0].props["Samples"] = "30"
    p.save(p.path)
    ok, out = _run(p)
    assert ok and len(solved) == 31 and T.statistics(SP.read_table(out))[0]["samples"] == 30
    d.settings["SolutionType"] = "Modal"
    p.save(p.path)
    with pytest.raises(ValueError, match="not yet for 3D designs"):
        _run(p)


# ---- window ---------------------------------------------------------------------------------------------
def _report(p, kind="Rectangular", **props):
    from hertzon.gui.doc import Document
    from hertzon.gui.reports import ReportWindow
    doc = Document(Project.load(p.path))
    doc.set_design("Match")
    return ReportWindow(doc, Report("R", kind, SOL, ["S(1,1)" if kind == "Smith Chart" else TR], props={"families": "Tol1", **props}))


def test_report(tmp_path):
    _app()
    from hertzon.gui.reports import FAMILY_ALL
    p, _ = project(tmp_path, tols=(tol("zt", "-10%", "10%"), tol("rl", "-5", "10")), Samples=40)
    _run(p)
    (s,) = T.statistics(SP.read_table(SP.parametric_dir(p.path, "Match", "Tol1")))
    w = _report(p)
    ax = w.fig.axes[0]
    assert set(ax.get_legend_handles_labels()[1]) == {f"{TR}  nominal", f"{TR}  median of 40 samples",
                                                      f"{TR}  5 to 95 % of 40 samples", f"{TR}  lowest to highest of 40 samples"}
    want = {"nominal": s["nominal"], "median": s["median"], "5 %": s["5 %"], "95 %": s["95 %"], "lowest": s["min"],
            "highest": s["max"]}
    got = {n.split("  ")[-1]: y[2] for n, _, y in w._export_curves()[1]}            # at 2 GHz
    assert got == pytest.approx(want, abs=1e-5) and list(got) == list(want)
    drawn = {ln.get_label(): ln.get_ydata()[2] for ln in ax.get_lines()}            # the export has what is drawn
    assert drawn[f"{TR}  median of 40 samples"] == pytest.approx(got["median"])
    for c in ax.collections:
        xy = c.get_paths()[0].vertices
        at = xy[np.isclose(xy[:, 0], 2.0), 1]
        keys = ("5 %", "95 %") if "5 to 95" in c.get_label() else ("lowest", "highest")
        assert (at.min(), at.max()) == pytest.approx([got[k] for k in keys])
    # the distribution is named in the plot, and so in every picture of it
    assert "40 random samples, normal distribution" in ax.get_title() and "seed 1" in ax.get_title()
    w.fig.set_size_inches(3.5, 2.6)                                                 # a column of a paper
    w.fig.canvas.draw()
    box = ax.title.get_window_extent()
    assert box.x0 >= 0 and box.x1 <= w.fig.bbox.width
    t = _report(p, "Data Table")
    assert [t.table.horizontalHeaderItem(c).text().split("  ")[-1].split(" [")[0] for c in range(1, 7)] == list(want)
    assert "40 random samples" in t.info.text()
    # every sample: one entry in the legend, and one curve per sample in the export
    w = _report(p, family_show=FAMILY_ALL)
    assert len(w.fig.axes[0].get_lines()) == 41
    assert w.fig.axes[0].get_legend_handles_labels()[1] == [f"{TR}  nominal", f"{TR}  40 samples"]
    names = [n.split("  ")[-1] for n, _, _ in w._export_curves()[1]]
    assert names == ["nominal"] + [f"sample {k}" for k in range(1, 41)]
    assert len(_report(p, "Smith Chart").fig.axes[0].get_legend().get_texts()) == 2
    # over a variable: a cloud of points
    (line,) = _report(p, family_x="var:zt", family_freq="2e9").fig.axes[0].get_lines()
    assert len(line.get_xdata()) == 41 and line.get_linestyle() == "None"


def test_one_frequency(tmp_path):
    _app()
    p, d = project(tmp_path, Samples=20)
    d.setups[0].sweeps[0].props.update(Start="2GHz", Stop="2GHz", Count="1")
    p.save(p.path)
    _run(p)
    w = _report(p)
    assert len(w.fig.axes[0].get_legend_handles_labels()[1]) == 4, w.info.text()


def test_dialog_and_results_window(tmp_path):
    app = _app()
    from hertzon.gui.main_window import MainWindow
    from hertzon.gui.tolerance import COMBINE, DEVIATION, ToleranceDialog, ToleranceResults
    p, _ = _project(tmp_path)
    w = MainWindow()
    try:
        w.file_open(p.path)
        w.doc.set_design("Match")
        ps = w.des.parametrics[0]
        dlg = ToleranceDialog(w, w.doc, ps, original=ps)
        assert dlg.method.currentText() == "Limits" and "9 analyses" in dlg.status.text()
        assert dlg.tols.isColumnHidden(DEVIATION) and not dlg.tols.isColumnHidden(COMBINE)
        dlg.method.setCurrentText("Monte Carlo")
        app.processEvents()
        assert not dlg.tols.isColumnHidden(DEVIATION) and dlg.tols.isColumnHidden(COMBINE)
        assert [dlg.tols.item(r, DEVIATION).text() for r in (0, 1)] == ["2ohm", "2.5ohm"]
        assert "201 analyses" in dlg.status.text() and "normal distribution" in dlg.status.text()
        rows = [q.name for q in dlg.grid.grids["General"].props if q.visible_if]
        assert "Samples" in rows and "Method" not in rows
        dlg.values["Samples"] = "5"
        dlg._update()
        assert "from 20 to 2000" in dlg.status.text()
        dlg.values["Samples"] = "25"
        assert dlg._store() and ps.props["Method"] == "Monte Carlo"
        p.designs[0].parametrics[0] = ps
        p.save(p.path)
        _run(p)
        r = ToleranceResults(w, "Tol1", SP.parametric_dir(p.path, "Match", "Tol1"))
        head = [r.influence.horizontalHeaderItem(c).text() for c in range(r.influence.columnCount())]
        cells = [r.influence.item(0, c).text() for c in range(len(head))]
        assert head[:5] == ["Result", "Nominal", "Median", "5 %", "95 %"] and cells[-1] == "25"
        assert float(cells[1]) == pytest.approx(s11_db(60, 100), abs=0.01)
        assert [r.table.item(k, 0).text() for k in range(3)] == ["nominal", "sample 1", "sample 2"]
        assert "25 random samples" in r.scope.text()
    finally:
        w.doc.dirty = False
        w.close()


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
    tols = [tol("zt", "-10%", "10%")]
    assert "from 20 to 2000" in call("set_tolerance", error=True, tolerances=tols, props={**MC, "Samples": 5})
    assert "is not valid" in call("set_tolerance", error=True, tolerances=tols, props={**MC, "Distribution": "Cauchy"})
    r = call("set_tolerance", tolerances=tols, calcs=[MAX], props={**MC, "Samples": 30, "Seed": 7})
    assert r["analyses"] == 31 and "seed 7" in r["samples"]
    call("run_simulation", parametric=r["name"])
    assert call("get_status", parametric=r["name"], wait_seconds=60)["state"] == "done"
    r = call("get_results", parametric=r["name"])
    assert r["method"] == "Monte Carlo" and r["results"][0]["nominal"] == pytest.approx(s11_db(60, 100), abs=1e-5)
    assert r["results"][0]["5 %"] < r["results"][0]["median"] < r["results"][0]["95 %"]
    assert "30 random samples" in r["scope"][0] and "yield" not in json.dumps(r).lower()
