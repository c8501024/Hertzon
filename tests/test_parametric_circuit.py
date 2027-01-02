"""Parametric sweep of a circuit design (#951): analyzed in the parametric process, drawn as families in reports;
a run in which every variation fails ends as failed."""
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from hertzon.model.circuit import Component as C
from hertzon.model.design import Design, ParametricSetup, Project, Report, circuit_setup
from hertzon.solver import parametric as SP
from hertzon.solver.results import ResultStore, results_dir, run_status

ROOT = Path(__file__).resolve().parents[1]
ZT = ["50ohm", "60ohm", "70ohm"]


def _s11(zt: str) -> float:
    """|S11| at 2 GHz: the quarter-wave line turns the 100 ohm port into zt^2 / 100."""
    z = float(zt.replace("ohm", "")) ** 2 / 100
    return abs((z - 50) / (z + 50))


def _project(tmp_path, kind="circuit"):
    """The circuit of the report: a quarter-wave line (2 GHz) of impedance zt between 50 and 100 ohm."""
    p = Project()
    d = Design(name="Match", kind=kind)
    d.variables = {"zt": "50ohm"}
    if kind == "circuit":
        d.components = [C("Port1", "PORT", 20, 40, 0, {"Z0": "50ohm"}),
                        C("TL1", "TLIN", 60, 0, 0, {"Z0": "zt", "E": "90deg", "F": "2GHz"}),
                        C("Port2", "PORT", 100, 40, 0, {"Z0": "100ohm"})]
    st = circuit_setup()
    st.sweeps[0].props.update(Start="1.9GHz", Stop="2.1GHz", Count="5")
    d.setups.append(st)
    d.parametrics.append(ParametricSetup("Par1", sweeps=[
        {"variable": "zt", "type": "Linear count", "start": "50ohm", "stop": "70ohm", "step": "3"}], setups=["Setup1"]))
    p.designs = [d]
    p.save(tmp_path / "match.hzn")
    return p, d


def _run(p) -> tuple[bool, Path]:
    out = SP.parametric_dir(p.path, "Match", "Par1")
    out.mkdir(parents=True, exist_ok=True)
    return SP.ParametricRun(p.path, "Match", "Par1", out).run(), out


def _app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_variations_of_a_circuit_are_solved(tmp_path):
    p, _ = _project(tmp_path)
    out = tmp_path / "out"
    r = subprocess.run([sys.executable, "-m", "hertzon.solver.parametric", p.path, "Match", "Par1", str(out)],
                       env={**os.environ, "PYTHONPATH": str(ROOT)}, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert run_status(out)["state"] == "done" and run_status(out)["failed"] == 0
    rows = SP.read_table(out)["variations"]
    assert [x["variables"]["zt"] for x in rows] == ZT and all(x["state"] == {"Setup1": "done"} for x in rows)
    for x in rows:
        d = ResultStore(out / "variations" / x["id"] / "Setup1").sparams("Sweep")
        assert abs(d["S"][2, 0, 0]) == pytest.approx(_s11(x["variables"]["zt"]), abs=1e-6)


def test_a_block_reads_its_file_next_to_the_project_and_again_in_every_run(tmp_path):
    """A Touchstone file changes without the circuit: the stored variations must not be taken for current."""
    p, d = _project(tmp_path)
    d.components = [C("Port1", "PORT", 20, 40, 0, {"Z0": "50ohm"}),
                    C("X1", "SNP", 50, 30, 0, {"File": "load.s1p", "N": "1"})]
    from hertzon.model import circuit as CK
    x, y = CK.pins(d.components[1])[0]                    # the port goes onto the pin of the block
    d.components[0].x, d.components[0].y = x, y + 40
    p.save(p.path)
    for s in (0.25, 0.5):
        (tmp_path / "load.s1p").write_text(f"# GHz S RI R 50\n1 {s} 0\n3 {s} 0\n")
        ok, out = _run(p)
        assert ok, run_status(out)
        solved = SP.solved_variations(p.path, "Match", "Par1")
        assert len(solved) == 3
        for _, folder in solved:
            assert np.allclose(ResultStore(folder / "Setup1").sparams("Sweep")["S"][:, 0, 0], s, atol=1e-6)


def test_every_variation_of_a_circuit_fails(tmp_path, capsys):
    p, d = _project(tmp_path)
    d.components = d.components[1:2]                       # no port
    p.save(p.path)
    ok, out = _run(p)
    st = run_status(out)
    assert not ok and st["state"] == "failed" and st["failed"] == 3
    assert st["error"].startswith("all 3 variations failed. First error (zt='50ohm', Setup1): ") and "no port" in st["error"]
    text = capsys.readouterr().out
    assert '"type": "failed"' in text and '"type": "done"' not in text
    r = subprocess.run([sys.executable, "-m", "hertzon.solver.parametric", p.path, "Match", "Par1", str(out)],
                       env={**os.environ, "PYTHONPATH": str(ROOT)}, capture_output=True, text=True, timeout=120)
    assert r.returncode == 1


@pytest.mark.parametrize("bad, state", [(ZT, "failed"), (ZT[:1], "done")])
def test_failed_variations_of_a_3d_design(tmp_path, monkeypatch, bad, state):
    """The same for 3D designs: failed without one solved variation, done (with the number that failed) otherwise."""
    class Solver:
        def __init__(self, n, x, texts, folder, cmd, env):
            self.error, self.progress = f"no mesh for {texts['zt']}" if texts["zt"] in bad else "", 100.0

        def finished(self):
            return True

        def succeeded(self):
            return not self.error
    monkeypatch.setattr("hertzon.solver.optimize.Evaluation", Solver)
    p, _ = _project(tmp_path, kind="3d")
    ok, out = _run(p)
    st = run_status(out)
    assert (st["state"], st["failed"], ok) == (state, len(bad), state == "done")
    assert ("First error (zt='50ohm', Setup1): no mesh for 50ohm" in st.get("error", "")) == (state == "failed")


def test_variations_of_a_circuit_as_families_in_reports(tmp_path):
    _app()
    from hertzon.gui.doc import Document
    from hertzon.gui.reports import ReportWindow
    p, _ = _project(tmp_path)
    assert _run(p)[0]
    doc = Document(Project.load(p.path))
    doc.set_design("Match")
    tr, sol = "dB(S(1,1))", "Setup1 : Sweep"

    def lines(w):
        return {ln.get_label(): ln for ln in w.fig.axes[0].get_lines() if not ln.get_label().startswith("_")}
    w = ReportWindow(doc, Report("XY", "Rectangular", sol, [tr], props={"families": "Par1"}))
    got = lines(w)
    assert set(got) == {f"{tr}  zt='{z}'" for z in ZT}
    for z in ZT:
        y = np.asarray(got[f"{tr}  zt='{z}'"].get_ydata())
        assert y.min() == pytest.approx(20 * np.log10(_s11(z)), abs=1e-3)
    # over the swept variable at 2 GHz
    w = ReportWindow(doc, Report("X", "Rectangular", sol, [tr], props={
        "families": "Par1", "family_x": "var:zt", "family_freq": "2000000000.0"}))
    (ln,) = lines(w).values()
    assert list(ln.get_xdata()) == [50, 60, 70]
    assert ln.get_ydata() == pytest.approx([20 * np.log10(_s11(z)) for z in ZT], abs=1e-3)
    assert len(lines(ReportWindow(doc, Report("S", "Smith Chart", sol, ["S(1,1)"], props={"families": "Par1"})))) >= 3
    t = ReportWindow(doc, Report("T", "Data Table", sol, [tr], props={"families": "Par1"}))
    assert t.table.columnCount() == 4 and t.table.rowCount() == 5


def test_window_analyzes_and_shows_the_variations_of_a_circuit(tmp_path, monkeypatch):
    _app()
    from hertzon.gui.doc import result_dir
    from hertzon.gui.main_window import MainWindow
    from hertzon.gui.optimization import ParametricDialog
    from hertzon.solver.circuit import run_setup
    p, _ = _project(tmp_path)
    w = MainWindow()
    try:
        w.file_open(p.path)
        w.doc.set_design("Match")

        def labels():
            out = []

            def walk(it):
                out.append(it.text(0))
                for i in range(it.childCount()):
                    walk(it.child(i))
            w.project_tree.rebuild()
            for i in range(w.project_tree.topLevelItemCount()):
                walk(w.project_tree.topLevelItem(i))
            return out
        assert "Par1" in labels()
        dlg = ParametricDialog(w, w.doc, w.des.parametrics[0], on_apply=lambda o: None)
        assert [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())] == ["Sweep Definitions", "Table", "General"]
        jobs = []
        monkeypatch.setattr(w.solver, "submit", jobs.append)
        monkeypatch.setattr(w, "preflight", lambda: pytest.fail("the 3D validation ran for a circuit"))
        assert w.analyze_parametric("Par1", show=False) and jobs[0].parametric == "Par1"
        assert _run(p)[0]
        assert {f"zt='{z}'" for z in ZT} <= {x.replace("  [shown]", "") for x in labels()}
        nominal = results_dir(p.path, "Match", "Setup1")
        w.show_variation("Par1", {"zt": "70ohm"})
        shown = result_dir(w.doc, "Setup1")
        assert shown != nominal
        assert abs(ResultStore(shown).sparams("Sweep")["S"][2, 0, 0]) == pytest.approx(_s11("70ohm"), abs=1e-6)
        # the circuit analyzed with these values: its own results are shown from now on
        run_setup(w.doc.project, w.des, w.des.setup("Setup1"))
        assert result_dir(w.doc, "Setup1") == nominal
        # with other values the variation is the solution of the circuit again
        w.show_variation("Par1", {"zt": "60ohm"})
        assert abs(ResultStore(result_dir(w.doc, "Setup1")).sparams("Sweep")["S"][2, 0, 0]) == \
            pytest.approx(_s11("60ohm"), abs=1e-6)
    finally:
        w.doc.dirty = False
        w.close()


def test_mcp_runs_the_sweep_of_a_circuit(tmp_path, monkeypatch):
    from hertzon.mcp import tools
    from hertzon.mcp.protocol import Server
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HERTZON_MCP_MODE", "file")
    p, _ = _project(tmp_path)
    srv = Server("hertzon", "test", tools.INSTRUCTIONS, tools.TOOLS)

    def call(tool, **args):
        r = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": tool, "arguments": {"project": p.path, "design": "Match", **args}}})["result"]
        assert not r["isError"], r
        return json.loads(r["content"][0]["text"])
    call("run_simulation", parametric="Par1")
    st = call("get_status", parametric="Par1", wait_seconds=60)
    assert st["state"] == "done" and st["variations_done"] == 3
