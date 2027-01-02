"""Optimization of circuit designs: every evaluation is a circuit analysis in the optimizer process."""
import json
import time

import numpy as np
import pytest

from hertzon.model.circuit import Component as C
from hertzon.model.design import Design, Optimization, Project, circuit_setup
from hertzon.solver.optimize import Optimizer


def _transformer(tmp_path, optimizer="Conjugate Gradient"):
    """A quarter-wave line between a 50 ohm and a 100 ohm port: matched at 2 GHz for Z0 = sqrt(50 * 100)."""
    p = Project()
    d = Design(name="Match", kind="circuit")
    d.variables = {"zt": "50ohm"}
    d.components = [C("Port1", "PORT", 20, 40, 0, {"Z0": "50ohm"}),
                    C("TL1", "TLIN", 60, 0, 0, {"Z0": "zt", "E": "90deg", "F": "2GHz"}),
                    C("Port2", "PORT", 100, 40, 0, {"Z0": "100ohm"})]
    st = circuit_setup()
    st.sweeps[0].props.update(Start="1.9GHz", Stop="2.1GHz", Count="5")
    d.setups.append(st)
    op = Optimization("Opt1", "Setup1 : Sweep",
                      [{"name": "zt", "include": True, "min": "40ohm", "max": "100ohm"}],
                      [{"calc": "dB(S(1,1))", "start": "2GHz", "stop": "2GHz", "cond": "<=", "value": "-40",
                        "weight": "1"}],
                      {"Optimizer": optimizer, "MaxEvaluations": "400"})
    d.optimizations.append(op)
    p.designs.append(d)
    path = tmp_path / "match.hzn"
    p.save(path)
    return path


@pytest.mark.parametrize("optimizer", ["Conjugate Gradient", "Latin Hypercube + Nelder-Mead"])
def test_circuit_optimization_finds_the_quarter_wave_transformer(tmp_path, optimizer):
    out = tmp_path / "opt"
    out.mkdir()
    t = time.time()
    assert Optimizer(str(_transformer(tmp_path, optimizer)), "Match", "Opt1", out).run()
    assert time.time() - t < 30                              # no solver processes, no waiting between designs
    best = json.loads((out / "best.json").read_text())
    zt = float(best["variables"]["zt"].replace("ohm", ""))
    assert abs(zt - np.sqrt(5000)) < 1.5, zt
    hist = json.loads((out / "history.json").read_text())
    assert len(hist["evaluations"]) == json.loads((out / "summary.json").read_text())["evaluations"]
    assert not (out / "evals").exists()                     # nothing written per evaluation


def test_circuit_rejects_the_trust_region(tmp_path):
    with pytest.raises(ValueError, match="3D mesh"):
        Optimizer(str(_transformer(tmp_path, "Derivative Trust Region")), "Match", "Opt1", tmp_path)


def test_window_lists_circuit_optimizations_and_applies_the_best(tmp_path):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.main_window import MainWindow
    from hertzon.gui.optimization import goal_solutions
    from hertzon.gui.solve import optimization_dir
    path = _transformer(tmp_path)
    w = MainWindow()
    w.file_open(str(path))
    w.doc.set_design("Match")
    assert goal_solutions(w.des) == ["Setup1 : Sweep"]          # no adaptive solution in a circuit
    w.project_tree.rebuild()
    labels = []

    def walk(it):
        labels.append(it.text(0))
        for i in range(it.childCount()):
            walk(it.child(i))
    for i in range(w.project_tree.topLevelItemCount()):
        walk(w.project_tree.topLevelItem(i))
    assert "Optimization" in labels and "Opt1" in labels
    out = optimization_dir(str(path), "Match", "Opt1")
    out.mkdir(parents=True, exist_ok=True)
    assert Optimizer(str(path), "Match", "Opt1", out).run()
    w.apply_best_variables("Opt1")
    zt = float(w.des.variables["zt"].replace("ohm", ""))
    assert abs(zt - np.sqrt(5000)) < 1.5
    from hertzon.solver.results import ResultStore, results_dir
    data = ResultStore(results_dir(str(path), "Match", "Setup1")).sparams("Sweep")
    assert data is not None and np.abs(data["S"][2, 0, 0]) < 0.02    # analyzed again with the applied value


def test_the_end_of_an_optimization_says_how_to_apply_the_best_design(tmp_path):
    """Only a message, no dialog and no changed design; a click on it selects the optimization."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.main_window import MainWindow
    from hertzon.gui.solve import Job
    path = _transformer(tmp_path)
    w = MainWindow()
    w.file_open(str(path))
    w.doc.set_design("Match")
    msgs, ended = [], []
    w.solver.message.connect(lambda level, text: msgs.append((level, text)))
    loop = QEventLoop()
    w.solver.finished.connect(lambda key, ok: (ended.append(ok), loop.quit()))
    QTimer.singleShot(120000, loop.quit)
    w.solver.submit(Job(str(path), "Match", "", optimization="Opt1"))
    loop.exec()
    assert ended == [True], msgs
    hints = [t for level, t in msgs if level == "info" and "Apply Best Variables" in t]
    assert len(hints) == 1 and "Match - Opt1: the best design is evaluation" in hints[0], msgs
    assert "all goals met" in hints[0]
    assert w.des.variables["zt"] == "50ohm"
    w.goto_message(hints[0])
    assert w.project_tree.currentItem().text(0).startswith("Opt1")

    # no evaluated design: nothing to apply, no message
    msgs.clear()
    w.solver._best_design_hint(Job(str(path), "Match", "", optimization="Other"))
    # evaluations that miss the goals
    out = Job(str(path), "Match", "", optimization="Missed").out
    out.mkdir(parents=True)
    (out / "history.json").write_text(json.dumps({"variables": ["zt"], "evaluations": [
        {"eval": 1, "cost": 3.0}, {"eval": 2, "cost": 0.5}, {"eval": 3, "cost": None}]}))
    w.solver._best_design_hint(Job(str(path), "Match", "", optimization="Missed"))
    assert len(msgs) == 1 and "evaluation 2 (goals not fully met, cost 0.5)" in msgs[0][1]
    # a lost cloud server: the job is queued again, its result is not final
    job = Job(str(path), "Match", "", optimization="Missed")
    w.solver.queue.append(job)
    w.solver._best_design_hint(job, lost=True)
    w.solver.queue.clear()
    assert len(msgs) == 1


def test_space_mapping_corrects_a_shifted_fine_model(tmp_path, monkeypatch):
    """Space mapping on the hairpin filter with a stand-in for the 3D solve: the circuit itself, but with the
    length 0.5 mm longer and the gap 0.05 mm wider than the variables say (a model error of the kind the
    circuit has). The rounds find the 3D values whose response is the circuit optimum."""
    from hertzon.model.filters import HairpinSpec, hairpin_project
    from hertzon.solver import optimize as O
    from hertzon.solver.circuit import analyze
    from hertzon.solver.optimization import evaluate_goals
    from hertzon.solver.results import ResultStore
    p = hairpin_project(HairpinSpec(n=3))
    path = tmp_path / "hp.hzn"
    p.save(path)
    out = tmp_path / "opt"
    out.mkdir()
    opt = O.Optimizer(str(path), "Hairpin_N3", "HairpinSM", out)
    circ = p.designs[1]
    solved = []

    def fake_solve(self, points, phase, iteration):
        costs = []
        for x in points:
            self.n += 1
            texts = self.vars.texts(x)
            v = dict(zip(self.vars.names, self.vars.values(x)))
            circ.variables.update(texts)
            circ.variables["L"] = f"{v['L'] + 0.5:.6g}mm"
            circ.variables["g"] = f"{v['g'] + 0.05:.6g}mm"
            r = analyze(p, circ, self.freqs_fine)
            folder = self.out / "evals" / f"{self.n:04d}"
            ports = [{"name": n, "number": i + 1, "kind": "Circuit Port", "modes": 1} for i, n in enumerate(r.ports)]
            ResultStore(folder / "results").save_sparams(self.sol, r.freq, r.S, r.z0, ports)
            self.folders[self.n] = folder
            cost, _ = evaluate_goals(self.opt, {"freq": r.freq, "S": r.S, "z0": r.z0, "ports": ports}, self.ev)
            self.history.append({"eval": self.n, "variables": texts, "cost": cost})
            solved.append((v, cost))
            costs.append(cost)
        return costs
    from hertzon.solver.sweeps import sweep_frequencies
    sw = p.designs[0].setups[0].sweeps[0]
    opt.freqs_fine = sweep_frequencies(sw.props, opt.ev)
    monkeypatch.setattr(O.Optimizer, "_solve_batch", fake_solve)
    monkeypatch.setattr(O.Optimizer, "discard", lambda self, n: None)
    box = O.TR.minimize_box
    monkeypatch.setattr(O.TR, "minimize_box", lambda f, lo, hi, starts=6: box(f, lo, hi, starts=1))   # quicker
    opt.run()
    summary = json.loads((out / "summary.json").read_text())
    assert "circuit optimum" in summary["reason"] or "cost 0" in summary["reason"], summary["reason"]
    assert len(solved) <= 6
    first, last = solved[0], solved[-1]
    assert last[1] < first[1]
    # the length and the gap were corrected by the model error
    assert abs((first[0]["L"] - last[0]["L"]) - 0.5) < 0.1 and abs((first[0]["g"] - last[0]["g"]) - 0.05) < 0.02


def test_filter_assistant_inserts_the_circuit_model(monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QDialog
    QApplication.instance() or QApplication([])
    from hertzon.gui.filter_tool import HairpinFilterDialog
    from hertzon.gui.main_window import MainWindow
    w = MainWindow()
    for _ in range(2):                                   # the second time both designs are renamed
        dlg = HairpinFilterDialog(w, w.doc.project)
        dlg.refresh()
        monkeypatch.setattr(dlg, "exec", lambda: QDialog.Accepted)
        w._insert_generated(dlg, "hairpin filter")
    names = [d.name for d in w.doc.project.designs]
    assert {"Hairpin_N3", "Hairpin_N3_Circuit", "Hairpin_N3_2", "Hairpin_N3_2_Circuit"} <= set(names)
    sm = next(o for o in w.doc.project.design("Hairpin_N3_2").optimizations if o.name == "HairpinSM")
    assert sm.props["CoarseModel"] == "Hairpin_N3_2_Circuit"
    assert w.doc.design_name == "Hairpin_N3_2"


@pytest.mark.parametrize("bw, most", [(5, 1), (8, 400)])
def test_space_mapping_optimizes_the_circuit_from_the_design(tmp_path, monkeypatch, bw, most):
    """The circuit stage of a multi-fidelity optimization starts from the design's values (the synthesis of the
    wizard), not from the lower bounds of the variables, and stops at the first circuit that meets every goal: a
    design that meets them already is kept as it is (5 %), one close to them is found in a few hundred circuit
    evaluations (8 %; from the lower bounds the search was still at cost 15 after 900)."""
    from hertzon.model import structures as ST
    from hertzon.model.design import Project
    from hertzon.solver import optimize as O
    p = Project("t")
    r = ST.create_structure("butler", {"bw": bw}, project=p)
    p.designs += r.designs
    p.materials += r.materials
    path = tmp_path / "b.hzn"
    p.save(path)
    out = tmp_path / "o"
    out.mkdir()
    opt = O.Optimizer(str(path), r.main, r.optimization, out)
    seen = []
    cost = O.CoarseModel.cost

    def spy(self, x):
        c = cost(self, x)
        seen.append((np.array(x, float), c))
        return c
    monkeypatch.setattr(O.CoarseModel, "cost", spy)
    monkeypatch.setattr(O.Optimizer, "_solve_batch", lambda self, points, phase, it: [0.0] * len(points))
    opt.run()
    x0 = opt.vars.x0()
    assert np.allclose(seen[0][0], x0) and seen[0][0].min() > 0.05      # the design, inside the box
    assert len(seen) <= most and seen[-1][1] == 0                        # stops at the first circuit at cost 0
