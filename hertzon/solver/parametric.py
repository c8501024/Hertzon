"""Optimization > Parametric (parametric sweep): the variations of the sweep definitions and the process
that solves them.

python -m hertzon.solver.parametric PROJECT DESIGN NAME OUTDIR

Every variation is a copy of the project with the swept variables set, in OUTDIR/variations/<id>/ (design.hzn
and one result folder per setup, the same layout as the nominal results). A variation whose stored solution
still matches (model and setup keys) is not solved again. The variations of a circuit are analyzed in this
process, one after the other and always anew (CircuitVariation). The table with the state and the calculations of
every variation is OUTDIR/table.json. A file OUTDIR/ABORT stops the run. A run without one solved variation ends
as failed, with the first error.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import os
import shutil
import sys
import time
import traceback
from pathlib import Path

import numpy as np

from ..model.design import Project
from .optimization import split_value, in_unit, fmt_value
from .results import ResultStore, results_dir, _safe, run_status, running_status

SHORT = {"Linear step": "LIN", "Linear count": "LINC", "Decade count": "DEC", "Octave count": "OCT",
         "Exponential count": "EXP"}


def parametric_dir(project_path: str, design: str, name: str) -> Path:
    """Results of a parametric setup (next to the analysis setups of the design)."""
    from .results import studies_dir
    return studies_dir(project_path, design) / _safe(name)


def sweepable(project, design) -> dict[str, str]:
    """Variables with a plain value (number and unit): design variables, then project variables ($name)."""
    out = {}
    for src in (design.variables, getattr(project, "variables", {}) or {}):
        for k, v in src.items():
            if split_value(v) is not None and k not in out:
                out[k] = v
    return out


# ---------------------------------------------------------------------------------------------
# sweep definitions -> values -> table
# ---------------------------------------------------------------------------------------------
def describe(e: dict) -> str:
    """description column: '10mm' or 'LIN 8mm 12mm 1mm'."""
    t = e.get("type", "Linear step")
    if t == "Single value":
        return str(e.get("start", ""))
    return f"{SHORT.get(t, t)} {e.get('start', '')} {e.get('stop', '')} {e.get('step', '')}"


def entry_values(e: dict, ev=None) -> list[str]:
    """Values of one sweep definition, in the unit of its start value."""
    name = e.get("variable", "")
    sv = split_value(e.get("start", ""))
    if sv is None:
        raise ValueError(f"{name}: start '{e.get('start', '')}' must be a number (with unit)")
    a, unit = sv
    kind = e.get("type", "Linear step")
    if kind == "Single value":
        return [fmt_value(a, unit)]
    b = in_unit(e.get("stop", ""), unit, ev)
    if kind == "Linear step":
        step = in_unit(e.get("step", ""), unit, ev)
        if step == 0 or (b - a) * step < 0:
            raise ValueError(f"{name}: the step {e.get('step')} does not lead from {e.get('start')} to {e.get('stop')}")
        n = int(np.floor((b - a) / step + 1e-9))
        xs = a + step * np.arange(n + 1)
    else:
        try:
            n = int(float(e.get("step", "")))
        except ValueError:
            raise ValueError(f"{name}: the count '{e.get('step')}' must be a whole number") from None
        if n < 1:
            raise ValueError(f"{name}: the count must be at least 1")
        if kind == "Linear count":
            xs = np.linspace(a, b, n) if n > 1 else np.array([a])
        else:
            if a <= 0 or b <= 0:
                raise ValueError(f"{name}: {kind} needs a positive start and stop")
            if kind == "Exponential count":
                xs = np.geomspace(a, b, n) if n > 1 else np.array([a])
            else:                                  # n points per decade / octave
                base = 10.0 if kind == "Decade count" else 2.0
                k = int(np.floor(np.log(b / a) / np.log(base) * n + 1e-9))
                xs = a * base ** (np.arange(k + 1) / n)
    return [fmt_value(float(f"{x:.12g}"), unit) for x in xs]


def variable_values(ps, ev=None) -> dict[str, list[str]]:
    """Values of every swept variable (several definitions of one variable are joined, in order)."""
    out: dict[str, list[str]] = {}
    for e in ps.sweeps:
        vals = out.setdefault(e["variable"], [])
        for v in entry_values(e, ev):
            if v not in vals:
                vals.append(v)
    return out


def variation_table(ps, ev=None) -> list[dict[str, str]]:
    """All variations: every combination of the variables; variables with the same Sync # step together."""
    values = variable_values(ps, ev)
    groups: list[list[str]] = []
    sync_of: dict[str, list[str]] = {}
    for e in ps.sweeps:
        name, s = e["variable"], str(e.get("sync", "") or "").strip()
        if any(name in g for g in groups):
            continue
        if s and s in sync_of:
            sync_of[s].append(name)
            continue
        g = [name]
        groups.append(g)
        if s:
            sync_of[s] = g
    axes = []
    for g in groups:
        n = {len(values[v]) for v in g}
        if len(n) > 1:
            raise ValueError("Synchronized variables need the same number of values: " +
                             ", ".join(f"{v} ({len(values[v])})" for v in g))
        axes.append([{v: values[v][i] for v in g} for i in range(n.pop())])
    if not axes:
        return []
    rows = []
    for combo in itertools.product(*axes):
        row = {}
        for part in combo:
            row.update(part)
        rows.append(row)
    return rows


def plan_variations(project, design, ps) -> tuple[list[dict], dict | None]:
    """The variations of a parametric or tolerance setup, [{"variables": texts}], and for a tolerance setup also the
    "levels" of every variation and the description of its tolerances (tolerance.plan)."""
    from . import tolerance
    ev = design.evaluator(project)
    if tolerance.is_tolerance(ps):
        if not tolerance.supported(design):
            raise ValueError("Tolerance works for circuits and Planar MoM designs, not yet for 3D designs")
        return tolerance.plan(ps, sweepable(project, design), ev)
    return [{"variables": r} for r in variation_table(ps, ev)], None


def _variation_hash(texts: dict[str, str]) -> str:
    return hashlib.sha1(json.dumps(texts, sort_keys=True).encode()).hexdigest()[:8]


def variation_id(texts: dict[str, str]) -> str:
    """The folder name of a variation: short, because the path below it (setup, solution files) is long and
    Windows refuses paths of 260 characters or more; the values themselves are in the table."""
    return f"v-{_variation_hash(texts)}"


def legacy_variation_id(texts: dict[str, str]) -> str:
    """The folder name of a variation up to 0.4.13 (the values in the name), still read so that solved
    variations of earlier runs are reused."""
    label = _safe("_".join(f"{k}{v}" for k, v in texts.items()).replace("$", ""))[:48]
    return f"{label}-{_variation_hash(texts)}"


def variation_folder(out: Path, texts: dict[str, str]) -> str:
    """The folder name of a variation below OUT/variations: the legacy name when an earlier version solved it
    there (so its solution is reused), else the short one."""
    vid, old = variation_id(texts), legacy_variation_id(texts)
    if not (out / "variations" / vid).exists() and (out / "variations" / old).is_dir():
        return old
    return vid


def variation_label(texts: dict[str, str]) -> str:
    return " ".join(f"{k}='{v}'" for k, v in texts.items())


def variation_project(project: Project, design: str, texts: dict[str, str], save_fields: bool) -> Project:
    p = project.clone()
    d = p.design(design)
    for k, v in texts.items():
        if k in d.variables or k not in p.variables:
            d.variables[k] = v
        else:
            p.variables[k] = v
    d.optimizations, d.parametrics = [], []
    d.reports, d.field_plots = [], []
    if not save_fields:
        for st in d.setups:
            st.props["SaveFields"] = "False"
            for sw in st.sweeps:
                sw.props["SaveFields"] = "False"
    return p


def calc_value(c: dict, data: dict, ev, outvars=None) -> float:
    """A calculation (Calculations tab): an expression reduced over its frequency range."""
    from .expressions import eval_expr
    f = np.asarray(data["freq"], float)
    order = np.argsort(f)
    f = f[order]
    y = eval_expr(data, c["calc"], outvars)
    y = (np.real(y) if np.iscomplexobj(y) else np.asarray(y, float))[order]
    func = c.get("func", "Value")
    lo = float(ev.freq(c["start"])) if str(c.get("start", "")).strip() else f[0]
    if func == "Value":
        return float(np.interp(lo, f, y)) if len(f) > 1 else float(y[0])
    hi = float(ev.freq(c["stop"])) if str(c.get("stop", "")).strip() else f[-1]
    lo, hi = min(lo, hi), max(lo, hi)
    grid = np.r_[lo, f[(f > lo) & (f < hi)], hi] if hi > lo else np.array([lo])
    v = np.interp(grid, f, y) if len(f) > 1 else y
    if func.startswith("Frequency of"):          # in Hz, one of the analyzed frequencies (or an end of the range)
        return float(grid[np.argmax(v) if func.endswith("Max") else np.argmin(v)])
    if func == "Max":
        return float(v.max())
    if func == "Min":
        return float(v.min())
    if func == "Peak to Peak":
        return float(v.max() - v.min())
    if len(grid) > 1:                            # mean over frequency
        trap = getattr(np, "trapezoid", None) or np.trapz
        return float(trap(v, grid) / (grid[-1] - grid[0]))
    return float(v.mean())


def calc_name(c: dict) -> str:
    rng = c.get("start", "") if c.get("func", "Value") == "Value" else f"{c.get('start', '')}-{c.get('stop', '')}"
    rng = rng.strip("-")
    return f"{c.get('func', 'Value')}({c['calc']})" + (f" @ {rng}" if rng else "")


_TABLES: dict[str, tuple[float, dict]] = {}


def read_table(folder: Path) -> dict:
    return _read_cached(Path(folder) / "table.json")


def _read_cached(f: Path) -> dict:
    """A JSON file of a run, read again only when it changed (the GUI asks for it on every redraw)."""
    try:
        mt = f.stat().st_mtime
    except OSError:
        return {}
    hit = _TABLES.get(str(f))
    if hit and hit[0] == mt:
        return hit[1]
    try:
        t = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    _TABLES[str(f)] = (mt, t)
    return t


def current_values(project, design) -> dict[str, str]:
    return {**(getattr(project, "variables", {}) or {}), **design.variables}


def design_variations(project, design) -> list[tuple[str, dict, Path]]:
    """(parametric setup, variables, folder) of every variation with at least one solved setup."""
    out = []
    if not getattr(project, "path", None):
        return out
    for ps in design.parametrics:
        for texts, folder in solved_variations(project.path, design.name, ps.name):
            out.append((ps.name, texts, folder))
    return out


def _variation_keys(project, design, setup: str, save_fields: bool) -> dict:
    """Keys of the current design as the variation run stored them (fields not saved in its setup copy)."""
    import copy
    from .keys import model_key, setup_key
    s = design.setup(setup)
    mk = model_key(project, design, s)
    if not save_fields:
        s = copy.deepcopy(s)
        s.props["SaveFields"] = "False"
        for sw in s.sweeps:
            sw.props["SaveFields"] = "False"
    return {"model_key": mk, "setup_key": setup_key(s, design)}


def matching_variation(project, design, setup: str) -> Path | None:
    """Result folder of `setup` in a solved parametric variation that is the current design: the swept
    variables have the current values and the stored keys match (shows the solution of the current
    variation without solving again)."""
    if not getattr(project, "path", None) or not design.parametrics:
        return None
    cur = current_values(project, design)
    for ps in design.parametrics:
        out = parametric_dir(project.path, design.name, ps.name)
        for r in read_table(out).get("variations", []):
            if r.get("state", {}).get(setup) != "done" or any(cur.get(k) != v for k, v in r["variables"].items()):
                continue
            folder = out / "variations" / r["id"] / _safe(setup)
            try:
                keys = _variation_keys(project, design, setup, ps.props.get("SaveFields", "False") == "True")
            except KeyError:
                return None
            if _is_current(folder, keys):
                return folder
    return None


def optimization_setup(op) -> str:
    """The setup an optimization solves (its goals are on 'Setup : Sweep')."""
    return str(getattr(op, "solution", "") or "").partition(":")[0].strip()


def evaluation_dir(project_path: str, design: str, name: str, n: int) -> Path:
    """Result folder of evaluation n of an optimization (hertzon.solver.optimize)."""
    return parametric_dir(project_path, design, name) / "evals" / f"{int(n):04d}" / "results"


def optimization_evaluations(project, design, setup: str) -> list[tuple[str, dict, Path, bool]]:
    """(optimization, history row, result folder, best) of every evaluation of the optimizations on `setup`
    whose results are still there (S-parameters and convergence; the best one also keeps mesh and fields)."""
    out = []
    if not getattr(project, "path", None):
        return out
    for op in design.optimizations:
        if optimization_setup(op) != setup:
            continue
        run = parametric_dir(project.path, design.name, op.name)
        rows = _read_cached(run / "history.json").get("evaluations", [])
        ok = [r for r in rows if r.get("cost") is not None]
        best = min(ok, key=lambda r: r["cost"])["eval"] if ok else None
        for r in rows:
            folder = evaluation_dir(project.path, design.name, op.name, r.get("eval", 0))
            if (folder / "status.json").exists():
                out.append((op.name, r, folder, r.get("eval") == best))
        # while the optimization runs: the evaluations being solved (in the history once their cost is known)
        if run_status(run).get("state") == "running":
            last = max((int(r.get("eval", 0)) for r in rows), default=0)
            for folder in sorted((run / "evals").glob("[0-9][0-9][0-9][0-9]/results")):
                n = int(folder.parent.name)
                if n > last and (folder / "status.json").exists():
                    state = run_status(folder).get("state", "")
                    out.append((op.name, {"eval": n, "state": state}, folder, False))
    return out


def evaluation_label(name: str, row: dict, best: bool = False) -> str:
    if "state" in row and "cost" not in row:
        return f"{name}: evaluation {row.get('eval')} ({'solving' if row['state'] == 'running' else row['state']})"
    cost = f"cost {row['cost']:.4g}" if row.get("cost") is not None else "failed"
    return f"{name}: evaluation {row.get('eval')}{' (best)' if best else ''}, {cost}, " + \
        variation_label(row.get("variables", {}))


def matching_evaluation(project, design, setup: str) -> Path | None:
    """Result folder of `setup` in an evaluation of an optimization that is the current design: its variables
    have the current values and the stored keys match (after 'Apply to Design' the solution of the evaluation
    is shown without solving again). The evaluations solve with the fields of the sweeps off, like a
    parametric variation without 'Save fields'."""
    if not getattr(project, "path", None) or not design.optimizations:
        return None
    cur = current_values(project, design)
    found = [(r, folder, best) for _, r, folder, best in optimization_evaluations(project, design, setup)
             if r.get("variables") and all(cur.get(k) == v for k, v in r["variables"].items())]
    if not found:
        return None
    try:
        keys = _variation_keys(project, design, setup, save_fields=False)
    except KeyError:
        return None
    # the best evaluation first: it keeps its mesh and fields
    for r, folder, _ in sorted(found, key=lambda t: (not t[2], t[0].get("cost") is None, t[0].get("cost") or 0)):
        if _is_current(folder, keys):
            return folder
    return None


def adopt_evaluation(project, design, setup: str, folder: Path) -> Path:
    """Take the solution of an optimization evaluation (the current design, see matching_evaluation) over as
    the solution of `setup`: its files replace the nominal ones, so that everything working on the nominal
    solution (derivative tuning on its adaptive mesh, continuing the passes, Solution Data, fields) uses it as
    if the design had been analyzed. Returns the nominal folder."""
    import shutil
    from .keys import model_key, setup_key
    nominal = results_dir(project.path, design.name, setup)
    if run_status(nominal).get("state") == "running":
        raise RuntimeError(f"{setup} is being solved")
    folder = Path(folder)
    status = json.loads((folder / "status.json").read_text(encoding="utf-8"))
    s = design.setup(setup)
    # the evaluation solved the same model (equal model keys); its setup copy had the fields of the sweeps
    # off and only the goal sweep on, both of which keep a solution valid (setup_key)
    status.update(model_key=model_key(project, design, s), setup_key=setup_key(s, design), adopted_from=str(folder))
    nominal.mkdir(parents=True, exist_ok=True)
    for f in nominal.iterdir():
        if f.is_dir():
            shutil.rmtree(f, ignore_errors=True)
        else:
            f.unlink(missing_ok=True)
    for f in folder.iterdir():
        if f.name != "status.json":
            (shutil.copytree(f, nominal / f.name) if f.is_dir() else shutil.copy2(f, nominal / f.name))
    ResultStore(nominal).write_json("status.json", status)
    return nominal


def solution_variations(project, design, setup: str) -> list[tuple[str, Path]]:
    """(label, result folder of `setup`) of every solved parametric variation and every optimization evaluation
    with results: the design variations the Solution Data window can show."""
    out = []
    if not getattr(project, "path", None):
        return out
    for ps in design.parametrics:
        folder = parametric_dir(project.path, design.name, ps.name)
        for r in read_table(folder).get("variations", []):
            if r.get("state", {}).get(setup) in ("done", "failed"):
                f = folder / "variations" / r["id"] / _safe(setup)
                if f.exists():
                    out.append((f"{ps.name}: {variation_label(r['variables'])}", f))
    for name, r, folder, best in optimization_evaluations(project, design, setup):
        out.append((evaluation_label(name, r, best), folder))
    return out


def solution_dir(project, design, setup: str) -> Path:
    """Where the results of `setup` for the current design are: the nominal folder, or the folder of the
    parametric variation or optimization evaluation the design is set to when the nominal solution does not
    match it."""
    nominal = results_dir(project.path, design.name, setup)
    var = matching_variation(project, design, setup) or matching_evaluation(project, design, setup)
    if var is None:
        return nominal
    try:
        from .keys import model_key, setup_key
        s = design.setup(setup)
        keys = {"model_key": model_key(project, design, s), "setup_key": setup_key(s, design)}
        if _is_current(nominal, keys) or run_status(nominal).get("solved_for") == keys:     # solved_for: a circuit
            return nominal
    except KeyError:
        pass
    return var


def solved_variations(project_path: str, design: str, name: str) -> list[tuple[dict, Path]]:
    """(variables, folder) of the variations of a parametric setup that have results."""
    out = parametric_dir(project_path, design, name)
    rows = read_table(out).get("variations", [])
    res = []
    for r in rows:
        folder = out / "variations" / r["id"]
        if any(s == "done" for s in r.get("state", {}).values()) and folder.exists():
            res.append((r["variables"], folder))
    return res


# ---------------------------------------------------------------------------------------------
# the process
# ---------------------------------------------------------------------------------------------
def _setup_keys(project, design: str, setup: str) -> dict:
    from .keys import model_key, setup_key
    d = project.design(design)
    s = d.setup(setup)
    return {"model_key": model_key(project, d, s), "setup_key": setup_key(s, d)}


def _is_current(folder: Path, keys: dict) -> bool:
    try:
        st = json.loads((folder / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return st.get("state") == "done" and st.get("model_key") == keys["model_key"] and \
        st.get("setup_key", "") == keys["setup_key"]


class CircuitVariation:
    """One variation of a circuit, analyzed at once in this process (same interface as optimize.Evaluation). The
    results have the layout and the keys of a solved 3D variation, so reports and Design Variation read both alike."""

    def __init__(self, project: Project, design: str, setup: str, folder: Path, progress=None):
        from .circuit import run_setup
        self.error, self.warnings, self.progress = "", [], 100.0
        st = ResultStore(folder)
        d = project.design(design)
        try:
            _, self.warnings = run_setup(project, d, d.setup(setup), progress, out=folder)
            st.write_json("status.json", {**st.read_json("status.json", {}), **_setup_keys(project, design, setup)})
        except Exception as ex:  # noqa: BLE001
            self.error = str(ex) or type(ex).__name__
            st.write_json("status.json", {"state": "failed", "error": self.error, "circuit": True})

    def finished(self) -> bool:
        return True

    def succeeded(self) -> bool:
        return not self.error

    def kill(self) -> None:
        pass


class ParametricRun:
    def __init__(self, project_path: str, design: str, name: str, out: Path):
        from .expressions import output_variables
        self.proj = Project.load(project_path)
        self.des = self.proj.design(design)
        self.ps = next(o for o in self.des.parametrics if o.name == name)
        self.circuit = getattr(self.des, "kind", "3d") == "circuit"
        self.out = out
        self.ev = self.des.evaluator(self.proj)
        plan, tolerance = plan_variations(self.proj, self.des, self.ps)
        self.kind = "Parametric" if tolerance is None else "Tolerance"
        self.rows = [r["variables"] for r in plan]
        self.levels = [{k: r[k] for k in ("levels", "sample") if k in r} for r in plan]      # of a tolerance setup
        if not self.rows:
            raise ValueError("The parametric setup has no sweep definition")
        setups = [s for s in self.ps.setups if any(x.name == s for x in self.des.setups)]
        if not setups:
            raise ValueError("Choose at least one setup to simulate (General tab)")
        self.setups = setups
        self.save_fields = self.ps.props.get("SaveFields", "False") == "True"
        self.parallel = max(1, int(float(self.ps.props.get("ParallelVariations", "1") or 1)))
        self.cores = max(1, int(os.environ.get("HERTZON_CORES") or os.cpu_count() or 1))
        self.outvars = output_variables(self.des)
        self.t0 = time.time()
        self._written = 0.0
        self._warned: set[str] = set()
        self.table = {"name": name, "variables": list(self.rows[0].keys()), "setups": setups,
                      "calcs": [calc_name(c) for c in self.ps.calcs], "variations": []}
        if tolerance is not None:
            self.table["tolerance"] = tolerance

    def aborted(self) -> bool:
        return (self.out / "ABORT").exists()

    def _write(self, force: bool = True) -> None:
        """table.json; the variations of a circuit take milliseconds, so then at most twice a second (and at the end)."""
        if force or not self.circuit or time.time() - self._written > 0.5:
            ResultStore(self.out).write_json("table.json", self.table)
            self._written = time.time()

    def _start(self, k: int, row: dict, setup: str, folder: Path, path: Path, workers: int):
        """Solve one setup of one variation: a circuit at once, a 3D design in a solver process of its own."""
        if self.circuit:
            total = len(self.table["variations"]) * len(self.setups)

            def progress(done, n, text=""):             # full-wave line model: its cross-sections take seconds
                emit("progress", value=100 * (k - 1 + done / max(1, n)) / total, text=f"{self.kind} {self.ps.name}: {text}")
            p = Project.load(path)
            p.path = self.proj.path                     # its 3D design blocks and files are next to the project
            e = CircuitVariation(p, self.des.name, setup, folder, progress)
            for w in e.warnings:
                if w not in self._warned:               # most warnings are the same for every variation
                    self._warned.add(w)
                    log(f"{variation_label(row['variables'])}, {setup}: {w}", "warning")
            return e
        from .optimize import Evaluation
        cmd = [sys.executable, "-m", "hertzon.solver.run", str(path), self.des.name, setup, str(folder)]
        return Evaluation(k, [], row["variables"], folder, cmd, self._env(workers))

    def _first_error(self) -> str:
        """The first error of a run that solved nothing, "" when at least one setup of a variation is solved."""
        states = [v for r in self.table["variations"] for v in r["state"].values()]
        if not states or any(v != "failed" for v in states):
            return ""
        row = self.table["variations"][0]
        s = self.setups[0]
        n = len(self.table["variations"])
        return (f"all {n} variations failed. First error" if n > 1 else "the variation failed") + \
            f" ({variation_label(row['variables'])}, {s}): {row['error'][s]}"

    def _env(self, workers: int) -> dict:
        from .optimize import ROOT
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        per = str(max(1, self.cores // max(1, workers)))
        env["HERTZON_CORES"] = per
        for v in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMBA_NUM_THREADS"):
            env[v] = per
        if workers > 1:
            env["HERTZON_SWEEP_WORKERS"] = "1"
        env["HERTZON_MESH_ONLY"] = "0"
        env["HERTZON_ONLY_SWEEP"] = ""
        return env

    def _calcs(self, row: dict) -> None:
        folder = self.out / "variations" / row["id"]
        vals = {}
        for c in self.ps.calcs:
            name = calc_name(c)
            try:
                setup, _, sol = [x.strip() for x in str(c.get("solution", "")).partition(":")]
                from .static_results import is_static_result, static_data
                st = ResultStore(folder / _safe(setup))
                data = static_data(st, sol) if is_static_result(st) else st.sparams(sol)
                if data is None:
                    raise RuntimeError(f"no solution '{c.get('solution')}'")
                from .expressions import with_pairs
                vals[name] = calc_value(c, with_pairs(data, self.des), self.ev, self.outvars)
            except Exception as ex:  # noqa: BLE001
                vals[name] = None
                log(f"{variation_label(row['variables'])}: {name}: {ex}", "warning")
        row["calcs"] = vals

    def _strip(self, folder: Path) -> None:
        if self.save_fields:
            return
        for f in list(folder.glob("solution_*.npz")) + list(folder.glob("fields_*.npz")) + \
                [folder / "mesh.npz", folder / "amr_state.npz"]:
            try:
                f.unlink(missing_ok=True)          # keep S-parameters, convergence and the log only
            except OSError:
                pass

    def run(self) -> bool:
        (self.out / "ABORT").unlink(missing_ok=True)
        n = len(self.rows)
        log(f"{self.kind} '{self.ps.name}': {n} variation(s) of {', '.join(self.table['variables'])}, "
            f"setup(s) {', '.join(self.setups)}")
        if self.table.get("tolerance", {}).get("note"):
            log(self.table["tolerance"]["note"], "warning")
        from .tolerance import distribution_text, is_monte_carlo
        if is_monte_carlo(self.table.get("tolerance")):
            log(f"The nominal design and {distribution_text(self.table['tolerance'])}")
            if self.circuit:                              # never reused: the samples of another seed would pile up
                keep = {variation_folder(self.out, texts) for texts in self.rows}
                for old in (self.out / "variations").glob("v-*"):
                    if old.name not in keep:
                        shutil.rmtree(old, ignore_errors=True)
        tasks = []                                        # (row, setup, folder, design path)
        for texts, levels in zip(self.rows, self.levels):
            vid = variation_folder(self.out, texts)
            vfold = self.out / "variations" / vid
            vfold.mkdir(parents=True, exist_ok=True)
            p = variation_project(self.proj, self.des.name, texts, self.save_fields)
            path = vfold / "design.hzn"
            p.save(path)
            row = {"id": vid, "variables": texts, "state": {}, "error": {}, "calcs": {}}
            row.update(levels)
            self.table["variations"].append(row)
            for s in self.setups:
                folder = vfold / _safe(s)
                # the keys do not cover the data a circuit reads (3D solutions, Touchstone files): never reused
                if not self.circuit and _is_current(folder, _setup_keys(p, self.des.name, s)):
                    row["state"][s] = "done"
                else:
                    row["state"][s] = "pending"
                    tasks.append((row, s, folder, path))
            if not any(v == "pending" for v in row["state"].values()):
                self._calcs(row)
        self._write()
        reused = n * len(self.setups) - len(tasks)
        if reused:
            log(f"{reused} solution(s) of earlier runs are still valid and are reused")
        workers = 1 if self.circuit else max(1, min(self.parallel, len(tasks)))
        running: list[tuple] = []                         # (task, evaluation)
        queue = list(tasks)
        done, total, last = 0, max(1, len(tasks)), 0.0
        k = 0
        while queue or running:
            if self.aborted():
                for _, e in running:
                    e.kill()
                for row in self.table["variations"]:
                    for s, v in row["state"].items():
                        if v in ("pending", "running"):
                            row["state"][s] = "aborted"
                self._write()
                break
            while queue and len(running) < workers:
                task = queue.pop(0)
                row, s, folder, path = task
                shutil.rmtree(folder, ignore_errors=True)
                folder.mkdir(parents=True, exist_ok=True)
                k += 1
                row["state"][s] = "running"
                log(f"Variation {self.table['variations'].index(row) + 1} of {n}: {variation_label(row['variables'])}"
                    + (f", {s}" if len(self.setups) > 1 else ""))
                self._write(force=False)
                running.append((task, self._start(k, row, s, folder, path, workers)))
            for item in list(running):
                (row, s, folder, _), e = item
                if not e.finished():
                    continue
                running.remove(item)
                done += 1
                ok = e.succeeded()
                row["state"][s] = "done" if ok else "failed"
                if not ok:
                    row["error"][s] = e.error or f"solver ended with code {e.proc.returncode} (see solver.log)"
                    log(f"{variation_label(row['variables'])}, {s}: {row['error'][s]}", "warning")
                self._strip(folder)
                if not any(v in ("pending", "running") for v in row["state"].values()):
                    self._calcs(row)
                self._write(force=False)
                emit("param", done=done, total=len(tasks))
            now = time.time()
            if now - last > 0.5:
                last = now
                frac = (done + sum(e.progress / 100 for _, e in running)) / total
                emit("progress", value=100 * frac, text=f"{self.kind} {self.ps.name}: {done} of {len(tasks)} solved")
            if not self.circuit:
                time.sleep(0.2)
        self._write()
        stopped = self.aborted()
        failed = sum(1 for r in self.table["variations"] for v in r["state"].values() if v == "failed")
        error = "" if stopped else self._first_error()
        if error:
            ResultStore(self.out).write_json("status.json", {"state": "failed", "finished": time.time(),
                                                             "failed": failed, "error": error})
            emit("failed", error=error)
            return False
        state = "aborted" if stopped else "done"
        ResultStore(self.out).write_json("status.json", {"state": state, "finished": time.time(), "failed": failed})
        if stopped:
            log(f"{self.kind} '{self.ps.name}' aborted", "warning")
            return False
        log(f"{self.kind} '{self.ps.name}' finished: {n} variation(s)" + (f", {failed} failed" if failed else ""))
        emit("progress", value=100, text="Done")
        emit("done", elapsed=time.time() - self.t0)
        return True


def emit(kind: str, **data) -> None:
    from .optimize import emit as _emit
    _emit(kind, **data)


def log(msg: str, level: str = "info") -> None:
    emit("log", level=level, msg=msg)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    if len(sys.argv) != 5:
        print("usage: python -m hertzon.solver.parametric PROJECT DESIGN NAME OUTDIR", file=sys.stderr)
        return 2
    out = Path(sys.argv[4])
    out.mkdir(parents=True, exist_ok=True)
    try:
        ResultStore(out).write_json("status.json", running_status())
        run = ParametricRun(sys.argv[1], sys.argv[2], sys.argv[3], out)
        return 0 if run.run() else 3 if run.aborted() else 1
    except Exception as ex:  # noqa: BLE001
        emit("log", level="error", msg=f"{type(ex).__name__}: {ex}")
        emit("traceback", text=traceback.format_exc())
        try:
            ResultStore(out).write_json("status.json", {"state": "failed", "error": str(ex)})
        except Exception:  # noqa: BLE001
            pass
        emit("failed", error=str(ex))
        return 1


if __name__ == "__main__":
    sys.exit(main())
