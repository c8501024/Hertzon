"""Tuning of a planar design: every slider position solves the design again with the method of moments.

A planar design is solved in seconds, so its tuned response is not a derivative model as in a 3D design: the
design is read and solved again with the slider values (on a copy; the design itself changes only with Apply to
Design). gmsh, which reads the board, must not run in the window's thread, so each solve is a short process:

    python -m hertzon.solver.planar_tune PROJECT DESIGN SETUP SWEEP VALUES.json OUT.npz

`python -m hertzon.solver.planar_tune --check examples/Microstrip.hzn` solves a through line with its sweep and a board as
drawn once (the install check of the build on every platform).

VALUES.json maps variable names to values ("w": "2.1mm"); OUT.npz holds freq, S and z0 of the sweep (or of the
solution frequency for "LastAdaptive"). PlanarTuning offers what the reports use of a tuning model."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

from .optimization import fmt_value, split_value

ADAPTIVE = "LastAdaptive"
BOARD_EXAMPLE = "PlanarInvertedF_2G4.hzn"


def set_variables(project, design, values: dict) -> None:
    """Variables of the design, or of the project when the design has no own variable of that name."""
    pv = project.variables
    for k, v in values.items():
        (pv if k in pv and k not in design.variables else design.variables)[k] = v


def solve_at(project, design, setup_name: str, sweep: str, values: dict, log=None) -> dict:
    """S-parameters of the design with the given variable values over one sweep (or the solution frequency)."""
    from .planar import extract, finite_board, planar_frequencies, solve_model, via_spacing
    set_variables(project, design, values)
    setup = design.setup(setup_name)
    ev = design.evaluator(project)
    f0, sweeps = planar_frequencies(setup, ev)
    sweeps = [s for s in sweeps if s[0] == sweep] if sweep != ADAPTIVE else []
    model = extract(project, design, ev, f0, log=log, finite=finite_board(setup), spacing=via_spacing(setup, ev))
    out = solve_model(model, f0, sweeps, setup.props.get("MeshLevel", "Fast"), log=log)
    f, S, zc = out[sweep if sweeps else ADAPTIVE]
    zref = [p["zref"] for p in model.ports]
    zc = np.asarray(zc)
    z0 = np.array([float(np.mean(zc[:, k].real)) if z is None else z for k, z in enumerate(zref)], float)
    ports = [{"name": p["name"], "number": int(p["number"]), "kind": p.get("kind", "Lumped Port"), "modes": 1}
             for p in model.ports]
    return {"freq": np.asarray(f, float), "S": np.asarray(S), "z0": z0, "ports": ports,
            "unknowns": int(out["unknowns"])}


def check(path: str) -> int:
    """Install check of the method of moments (CI on every platform): the first design of a through-line example read
    as a planar design and solved over its sweep and, on the same mesh, at the highest frequency alone. |S21| must be
    close to 1 and both solutions equal. Then the board as drawn in the example BOARD_EXAMPLE of the same folder, see
    check_board."""
    from ..model.design import Project
    from .planar import extract, planar_frequencies, solve_model
    project = Project.load(Path(path))
    design = project.designs[0]
    design.settings["SolutionType"] = "Planar MoM"
    ev, t = design.evaluator(project), time.time()
    f0, sweeps = planar_frequencies(design.setups[0], ev)
    name, freq = sweeps[0]
    out = solve_model(extract(project, design, ev, f0), f0, [(name, freq), ("Alone", freq[-1:])],
                      log=lambda s: print(s, flush=True))
    alone = out["Alone"][1][0]
    s21, off = abs(alone[1, 0]), float(np.abs(out[name][1][-1] - alone).max())
    print(f"Planar check: |S21| = {s21:.3f} at {freq[-1] / 1e9:.4g} GHz, the sweep of {len(freq)} frequencies within "
          f"{off:.1e}, {out['unknowns']} unknowns, {time.time() - t:.1f} s")
    board = Path(path).with_name(BOARD_EXAMPLE)
    return 0 if s21 > 0.8 and off < 1e-3 and (not board.exists() or check_board(board)) else 1


def check_board(path: Path) -> bool:
    """The antenna on a board as drawn is matched at the solution frequency, and its pattern has the power that the
    losses leave."""
    from ..model.design import Project
    from .planar import extract, planar_frequencies, solve_model
    project = Project.load(path)
    design = project.designs[0]
    ev, setup, t = design.evaluator(project), design.setups[0], time.time()
    f0, sweeps = planar_frequencies(setup, ev)
    model = extract(project, design, ev, f0, finite=True)
    out = solve_model(model, f0, sweeps, log=lambda s: print(s, flush=True), with_fields=True)
    result, k = out["fields"][ADAPTIVE]
    s11, balance = abs(result.s[k[0], 0, 0]), float(result.balance["radiated"][k[0], 0])
    pattern = result.antenna_parameters(k[0])["total_efficiency"]
    print(f"Planar check, board as drawn: |S11| = {s11:.3f} at {f0 / 1e9:.4g} GHz, {100 * balance:.1f} % radiated, "
          f"{100 * pattern:.1f} % in the pattern, {out['unknowns']} unknowns, {time.time() - t:.1f} s")
    return bool(s11 < 0.2 and 0.8 < balance < 0.95 and abs(pattern - balance) < 0.03)


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "--check":
        return check(argv[1])
    if len(argv) != 6:
        print("usage: python -m hertzon.solver.planar_tune PROJECT DESIGN SETUP SWEEP VALUES.json OUT.npz",
              file=sys.stderr)
        return 2
    from ..model.design import Project
    proj_path, dname, setup, sweep, vals, out = argv
    project = Project.load(Path(proj_path))
    design = project.design(dname)
    t = time.time()
    r = solve_at(project, design, setup, sweep, json.loads(Path(vals).read_text(encoding="utf-8")),
                 log=lambda s: print(s, flush=True))
    tmp = Path(out).with_suffix(".part.npz")
    np.savez(tmp, freq=r["freq"], S=r["S"], z0=r["z0"], ports=json.dumps(r["ports"]),
             unknowns=r["unknowns"], seconds=time.time() - t)
    tmp.replace(out)
    return 0


class PlanarTuning:
    """S-parameters of a planar design at offsets of its variables, each solved on its own (in a process the
    tuning panel starts). Offers what the reports use of a derivative tuning model (variables, values, units,
    ranges, freq, sparams); a point not solved yet gives the last solved one."""

    planar = True

    def __init__(self, project, design, setup: str, sweep: str, names: list[str], span: float = 0.5):
        from .planar import planar_frequencies
        self.setup, self.sweep = setup, sweep
        self.variables = list(names)
        pv = project.variables
        raw = [design.variables[k] if k in design.variables else pv[k] for k in names]
        vals = [split_value(v) for v in raw]
        self.values = np.array([v[0] for v in vals], float)
        self.units = [v[1] for v in vals]
        self.ranges = np.array([(-span * abs(v), span * abs(v)) if v else (-1.0, 1.0) for v in self.values], float)
        self.caps = (True, True)
        self.ff = None
        self.grid = None
        f0, sweeps = planar_frequencies(design.setup(setup), design.evaluator(project))
        fr = dict(sweeps).get(sweep)
        self.freq = np.array([f0]) if sweep == ADAPTIVE or fr is None else np.asarray(fr, float)
        self.freq_out = self.freq
        self.meta = {"ports": [], "variables": self.variables}
        self._cache: dict = {}
        self.last = None                     # the last solved (S, z0): shown while a new point is solved
        self.last_time = 0.0
        self.unknowns = 0

    @staticmethod
    def key(dp) -> tuple:
        return tuple(np.round(np.asarray(dp, float), 12))

    def values_at(self, dp) -> dict:
        return {n: fmt_value(v0 + x, u)
                for n, v0, u, x in zip(self.variables, self.values, self.units, np.asarray(dp, float))}

    def solved(self, dp) -> bool:
        return self.key(dp) in self._cache

    def store(self, dp, path: Path) -> None:
        """Take the result of a solve process (OUT.npz) for the offsets dp."""
        with np.load(path, allow_pickle=False) as z:
            S, z0 = np.asarray(z["S"]), np.asarray(z["z0"], float)
            f = np.asarray(z["freq"], float)
            if not self.meta["ports"]:
                self.meta["ports"] = json.loads(str(z["ports"]))
            self.last_time = float(z["seconds"])
            self.unknowns = int(z["unknowns"])
        if len(f) != len(self.freq):            # the sweep solved other points: take its own
            self.freq = self.freq_out = f
        if len(self._cache) > 64:
            self._cache.clear()
        self._cache[self.key(dp)] = self.last = (S, z0)

    def sparams(self, dp) -> tuple[np.ndarray, np.ndarray]:
        hit = self._cache.get(self.key(dp)) or self.last
        if hit is None:
            raise RuntimeError("the tuned design is being solved")
        return hit

    def sweep_variable(self, k: int, i: int, values, dp):
        raise RuntimeError("a planar design has no derivative model to plot against a variable: use a Parametric "
                           "setup to sweep it")

    def has_farfield(self, *_a) -> bool:
        return False


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
