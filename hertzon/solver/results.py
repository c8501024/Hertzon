"""Result files of one analysis setup.

Layout: <project>.hznresults/<design>/<setup>/
    status.json, profile.json, convergence.json, ports.json, mesh_stats.json, auto_open.json
    sparams_<solution>.npz       (freq, S[nf,np,np], z0, solved)
    <solution>.s<N>p             Touchstone
    solution_<solution>.npz      FEM coefficients; fields_<solution>.npz is computed from it on demand
    fields_<solution>.npz, farfield_<sphere>_<solution>.npz, mesh.npz, eigenmodes.json
"""
from __future__ import annotations

import glob
import json
import ntpath
import os
import shutil
import threading
import time
import re
from pathlib import Path

import numpy as np


# stop_reason (bridge.adaptive_loop) in convergence.json: why the adaptive passes ended
STOP_REASONS = {
    "converged": "Delta S reached its target",
    "max_passes": "MaximumPasses reached",
    "tetrahedra_limit": "tetrahedra limit (MaximumRefinement) reached",
    "memory_guard": "memory guard: the next pass would not fit into the memory",
    "error_estimate": "the error estimate was not finite, the mesh could not be refined",
    "aborted": "aborted by the user",
}


def port_entries(port_map: list) -> list[dict]:
    """One entry per row of S: a port with several modes has a row per mode, in port number order."""
    out = []
    for q in sorted(port_map, key=lambda q: q.get("number", 0)):
        n = int(q.get("modes") or 1)
        names = q.get("mode_names") or [f"Mode{i + 1}" for i in range(n)]
        name = q.get("name", str(q.get("number", "")))
        out += [dict(q, mode=i + 1, label=name if n == 1 else f"{name}:{names[i]}") for i in range(n)]
    return out


def row_names(ports: list, terminals: list | None = None) -> list[str]:
    """Name of every row of S, usable in report expressions as S(P1_TraceP,P1_TraceN): the terminals of a
    terminal solution, else with ports of several modes PortName_M1, PortName_M2 (Floquet ports the mode,
    PortName_TE00) and the port name for a port with one mode. Without several modes or terminals the
    rows have no names (S(1,2)). A name that is no identifier stays the row number."""
    if terminals:
        out = [t for q in sorted(terminals, key=lambda q: q["number"]) for t in q["terminals"]]
    else:
        rows = port_entries(ports)
        if not any(int(q.get("modes") or 1) > 1 for q in ports):
            return [str(i + 1) for i in range(len(rows))]
        out = []
        for q in rows:
            name = q.get("name", "")
            if int(q.get("modes") or 1) == 1:
                out.append(name)
            else:
                mn = q.get("mode_names")
                out.append(f"{name}_{mn[q['mode'] - 1]}" if mn else f"{name}_M{q['mode']}")
    return [n if n.isidentifier() else str(i + 1) for i, n in enumerate(out)]


def s_labels(store) -> list[tuple[str, str]]:
    """(name, kind) of every row of the stored S-parameters (see row_names)."""
    term = store.read_json("terminals.json", None)
    ports = store.read_json("ports.json", []) or []
    if term:
        return [(n, "Terminal") for n in row_names(ports, term)]
    rows = port_entries(ports)
    return [(p["label"] if n.isdigit() else n, p["kind"]) for n, p in zip(row_names(ports), rows)]


def results_dir(project_path: str | Path, design: str, setup: str) -> Path:
    p = Path(project_path)
    return p.with_suffix((p.suffix or ".hzn") + "results") / _safe(design) / _safe(setup)


def studies_dir(project_path: str | Path, design: str) -> Path:
    """Folder of the optimization and parametric runs of a design (projects of version 0.1 used another name)."""
    new = results_dir(project_path, design, "Optimization")
    old = results_dir(project_path, design, "Optimetrics")
    return old if old.is_dir() and not new.exists() else new


def _safe(name: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)
    # "", "." or ".." would point the folder at the project's parent; results there get deleted on re-solve
    return safe if safe.strip(".") else "_" * max(1, len(safe))


def touchstone_note(z0, n: int, power=None) -> str | None:
    """Warning for a Touchstone export whose S-parameters refer to complex impedances (the rows of the mask
    power, a solution's "power_waves"): the format has one real reference impedance, so other programs read
    those data as referred to R."""
    if power is None or not np.any(power) or not np.size(z0):
        return None
    pw = np.resize(np.asarray(power, bool), n)
    zr = np.resize(np.asarray(z0, complex).ravel(), n)
    txt = ", ".join(f"{z.real:.6g}{z.imag:+.6g}j" if p else f"{z.real:.6g}" for z, p in zip(zr, pw))
    return (f"S-parameters are power waves referred to complex impedances ({txt} ohm). Touchstone 1.0 has one "
            "real reference impedance: other programs read these data as referred to R. Hertzon converts them "
            "exactly to R when it reads this file.")


# Windows refuses a path of MAX_PATH (260) characters or more, a folder from 248 on, unless long paths are enabled
# in the registry; it reports that as "No such file or directory". The prefix \\?\ lifts the limit per call.
WIN_MAX_PATH = 260
_LONG_FROM = 240
_WINDOWS = os.name == "nt"


def os_path(p) -> Path:
    r"""P for a file operation: on Windows a long absolute path gets the extended-length prefix \\?\ (UNC paths
    \\?\UNC\), so that results deep below a long project path can still be written and read. Short paths and
    other systems: P unchanged."""
    s = str(p)
    if not _WINDOWS or s.startswith("\\\\?\\"):
        return Path(p)
    a = ntpath.abspath(s)
    if len(a) < _LONG_FROM:
        return Path(p)
    if a.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + a[2:])
    return Path("\\\\?\\" + a)


def long_path_hint(ex: BaseException) -> str:
    """An explanation when EX failed on a path Windows refuses for its length, else ''."""
    if not isinstance(ex, OSError):
        return ""
    names = [str(x) for x in (getattr(ex, "filename", None), getattr(ex, "filename2", None)) if x]
    long = [x for x in names if len(x) >= WIN_MAX_PATH and not x.startswith("\\\\?\\")
            and (_WINDOWS or re.match(r"^[A-Za-z]:\\", x))]
    if not long:
        return ""
    return (f"The path has {len(long[0])} characters; Windows refuses paths of {WIN_MAX_PATH} characters or more "
            "unless long paths are enabled (registry value LongPathsEnabled = 1). Move the project to a shorter "
            "folder or shorten the names of the project, design, setup or sweep")


class ResultStore:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        os_path(self.folder).mkdir(parents=True, exist_ok=True)

    def _io(self, name: str) -> Path:
        """The file NAME of this store for a file operation (see os_path)."""
        return os_path(self.folder / name)

    # ---- writing --------------------------------------------------------------------------------
    def write_json(self, name: str, data) -> None:
        tmp = self._io(name + ".tmp")
        tmp.write_text(json.dumps(data, indent=1, default=_json_default), encoding="utf-8")
        _replace(tmp, self._io(name))

    compress = True         # False: files that the next adaptive pass replaces (a tenth of its time went to zlib)

    def save_npz(self, name: str, **arrays) -> None:
        tmp = self._io(name + ".tmp.npz")
        # field data hardly compresses (complex floats) and zlib is single-threaded: a field file of a few
        # 100 MB took 20 s per adaptive pass compressed, about 1 s written as it is
        big = sum(getattr(a, "nbytes", 0) for a in arrays.values()) > 32_000_000
        (np.savez if big or not self.compress else np.savez_compressed)(tmp, **arrays)
        _replace(tmp, self._io(name))

    def save_sparams(self, solution: str, freq, S, z0, ports, solved=None, gamma=None, zo=None,
                     terminals=None, ports_only: bool = False, z0_solver=None, power=None, zwave=None,
                     gamma_solved=None) -> None:
        """gamma, zo: propagation constant per port mode and characteristic impedance per port (terminal)
        over frequency; zwave: wave impedance per port mode; terminals: the terminals of a terminal solution; ports_only: only the port modes
        were solved (no S-parameters, no Touchstone file); gamma_solved: gamma at the frequencies ``solved`` of an
        interpolating sweep (between them gamma is interpolated)."""
        freq = np.asarray(freq, float).ravel()
        S = np.asarray(S, complex)
        if S.ndim == 2:
            S = S[None]
        z0 = np.asarray(z0)
        extra = {}
        if gamma is not None:
            extra["gamma"] = np.asarray(gamma, complex)
        if zo is not None:
            extra["zo"] = np.asarray(zo, complex)
        if zwave is not None:
            extra["zwave"] = np.asarray(zwave, complex)
        if gamma_solved is not None:
            extra["gamma_solved"] = np.asarray(gamma_solved, complex)
        if terminals is not None:
            extra["terminals"] = np.array(json.dumps(terminals))
        if ports_only:
            extra["ports_only"] = np.array(True)
        if z0_solver is not None:
            # the impedances the solver's port waves refer to, when S was renormalized: Edit Sources converts
            # its waves (referred to z0) to those of the solved port fields (fem_waves)
            extra["z0_solver"] = np.asarray(z0_solver, complex)
        if power is not None and np.any(power):
            # rows whose reference impedance is complex: power waves (terminals.wave_rows)
            extra["power_waves"] = np.asarray(power, bool)
        self.save_npz(f"sparams_{_safe(solution)}.npz", freq=freq, S=S, z0=z0,
                      solved=np.asarray(solved if solved is not None else freq, float),
                      ports=np.array(json.dumps(ports)), **extra)
        if not ports_only:
            self.write_touchstone(solution, freq, S, z0, power=power)

    def write_touchstone(self, solution: str, freq, S, z0, path: Path | str | None = None, power=None) -> Path:
        n = S.shape[1]
        ref = float(np.real(np.ravel(z0)[0])) if np.size(z0) else 50.0
        path = Path(path) if path else self.folder / f"{_safe(solution)}.s{n}p"
        from ..model.touchstone import CREF_TAG
        solver = "planar method of moments" if (self.folder / "planar.json").exists() else "EMerge FEM"
        lines = [f"! Generated by Hertzon ({solver})"]
        note = touchstone_note(z0, n, power)
        if note:
            # the data are written as shown (power waves to complex references); the format itself has one
            # real R, so the references follow as a comment that Hertzon reads back (model/touchstone.py)
            pw = np.resize(np.asarray(power, bool), n)
            zr = np.resize(np.asarray(z0, complex).ravel(), n)
            zr = np.where(pw, zr, zr.real)
            lines += [f"! {note}", "! " + CREF_TAG + " " + " ".join(f"{z.real:.10g} {z.imag:.10g}" for z in zr)]
        lines.append(f"# HZ S RI R {ref:g}")
        for k, f in enumerate(freq):
            vals = []
            M = S[k]
            # Touchstone 1.0 order: for 2 ports S11 S21 S12 S22, otherwise row major
            order = [(0, 0), (1, 0), (0, 1), (1, 1)] if n == 2 else [(i, j) for i in range(n) for j in range(n)]
            for i, j in order:
                vals += [f"{M[i, j].real:.10e}", f"{M[i, j].imag:.10e}"]
            if n <= 2:
                lines.append(f"{f:.10e} " + " ".join(vals))
            else:
                chunks = [vals[i:i + 8] for i in range(0, len(vals), 8)]
                lines.append(f"{f:.10e} " + " ".join(chunks[0]))
                lines += ["  " + " ".join(c) for c in chunks[1:]]
        os_path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    # ---- reading --------------------------------------------------------------------------------
    def read_json(self, name: str, default=None):
        return _read_json(self._io(name), default)

    def solutions(self) -> list[str]:
        out = []
        for p in sorted(os_path(self.folder).glob("sparams_*.npz")):
            out.append(p.stem[len("sparams_"):])
        if "LastAdaptive" in out:
            out.remove("LastAdaptive")
            out.insert(0, "LastAdaptive")
        return out

    def sparams(self, solution: str) -> dict | None:
        p = self._io(f"sparams_{_safe(solution)}.npz")
        if not p.exists():
            return None
        with np.load(p, allow_pickle=False) as d:
            out = {"freq": d["freq"], "S": d["S"], "z0": d["z0"], "solved": d["solved"],
                   "ports": json.loads(str(d["ports"]))}
            for k in ("gamma", "gamma_solved", "zo", "zwave", "z0_solver", "power_waves"):
                if k in d.files:
                    out[k] = d[k]
            if "terminals" in d.files:
                out["terminals"] = json.loads(str(d["terminals"]))
            if "ports_only" in d.files:
                out["ports_only"] = bool(d["ports_only"])
            return out

    def npz(self, name: str):
        if name.startswith("fields_") and name.endswith(".npz"):    # computed from the solution on demand
            from .lazy_fields import fields_npz
            return fields_npz(self, name[len("fields_"):-len(".npz")], lambda p: self._load(p.name))
        return self._load(name)

    def _load(self, name: str):
        p = self._io(name)
        if not p.exists():
            return None
        for i in range(5):
            try:
                with np.load(p, allow_pickle=False) as d:
                    return {k: d[k] for k in d.files}
            except (OSError, ValueError, EOFError):
                if i == 4:
                    raise
                time.sleep(0.1)


def _mode_frequency(data: dict) -> np.ndarray:
    """The frequency of every row of gamma: that of the solution, or the adaptive one over the passes."""
    f = np.asarray(data["freq"], float).ravel()
    return np.full(len(f), float(data["adaptive_freq"])) if data.get("xaxis") == "Pass" else f


def effective_index(data: dict) -> np.ndarray:
    """Effective index of every port mode (frequency x mode), gamma = j k0 n_eff: the real part is beta / k0, the
    imaginary part -alpha / k0 (negative with loss, like n - jk of a material)."""
    G = np.atleast_2d(np.asarray(data["gamma"], complex))
    f = _mode_frequency(data)
    return np.resize(G, (len(f), G.shape[1])) / (2j * np.pi * f[:, None] / 299792458.0)


def group_index(data: dict) -> np.ndarray:
    """Group index d beta / d k0 of every port mode (frequency x mode), from a spline through the solved frequencies
    (between them gamma is interpolated, its slope has steps). It contains the dispersion of the materials. NaN with a
    single frequency: a sweep is needed."""
    G = np.atleast_2d(np.asarray(data["gamma"], complex))
    f = _mode_frequency(data)
    out = np.full((len(f), G.shape[1]), np.nan)
    if data.get("xaxis") == "Pass" or len(G) != len(f):
        return out
    fs, Gs = f, G
    if data.get("gamma_solved") is not None:
        fs, Gs = np.asarray(data["solved"], float).ravel(), np.atleast_2d(np.asarray(data["gamma_solved"], complex))
    k = 2 * np.pi * f / 299792458.0
    kp, first = np.unique(2 * np.pi * fs / 299792458.0, return_index=True)
    if len(kp) < 2:
        return out
    from scipy.interpolate import CubicSpline
    for i in range(min(G.shape[1], Gs.shape[1])):
        b = Gs[first, i].imag
        if np.isfinite(b).all():
            # k0 scaled to about 1: the spline sees no huge numbers
            out[:, i] = CubicSpline(kp / kp[-1], b / kp[-1], bc_type="natural" if len(kp) == 2 else "not-a-knot")(
                k / kp[-1], 1)
    return out


def _read_json(p: Path, default=None):
    if not p.exists():
        return default
    for _ in range(5):   # the solver may be replacing the file right now (Windows: sharing violation)
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            time.sleep(0.05)
    return default


def running_status() -> dict:
    """status.json of a run that starts now: with the solver's process id and host, so that a reader can
    tell a run that is still going from one whose process ended without finishing (killed, crashed,
    interrupted): see run_status."""
    import os
    import socket
    return {"state": "running", "started": time.time(), "pid": os.getpid(), "host": socket.gethostname()}


def _process_alive(pid: int) -> bool:
    import os
    try:
        import psutil
        return psutil.pid_exists(pid) and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except ImportError:
        pass
    except Exception:  # noqa: BLE001  (gone between the two calls, no access ...)
        return False
    if os.name == "nt":
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return bool(ok) and code.value == 259          # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def run_status(folder: Path, default: dict | None = None) -> dict:
    """status.json of a result folder. A run left 'running' by a solver process that no longer exists on this
    computer is reported as 'aborted' (with "stale": true): the process was killed or crashed before it could
    write its final state."""
    d = _read_json(Path(folder) / "status.json", None)
    if not isinstance(d, dict):
        return dict(default or {})
    if d.get("state") == "running" and d.get("pid"):
        import socket
        if d.get("host") in (None, socket.gethostname()) and not _process_alive(int(d["pid"])):
            d = {**d, "state": "aborted", "stale": True,
                 "error": "the solver process ended without finishing (killed, crashed or interrupted)"}
    return d


def _replace(src: Path, dst: Path) -> None:
    """Atomic replace; retried because a reader may hold the target open on Windows."""
    for i in range(20):
        try:
            src.replace(dst)
            return
        except PermissionError:
            if i == 19:
                raise
            time.sleep(0.05)


def _json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, complex):
        return [o.real, o.imag]
    return str(o)


def fit_sparams(ff: np.ndarray, SS: np.ndarray, cutoffs: tuple = ()):
    """Rational (vector fitting) model of S-matrices SS (frequency x n x n) at the frequencies ff, as the
    interpolating sweep fits its solutions; returns f -> S(f). cutoffs: (fc, rows) of the wave port modes cut
    off at the edges of the band, rows their rows of S (see cutoff_axis)."""
    n = SS.shape[1]
    models = [[None] * n for _ in range(n)]
    for i in range(n):
        for j in range(n):
            x = cutoff_axis(ff, next((fc for fc, rows in cutoffs if i in rows or j in rows), None))
            fit = _rational_fit(x(ff), SS[:, i, j])
            models[i][j] = (lambda f, fit=fit, x=x: fit(x(f)))

    def call(f):
        out = np.zeros((len(f), n, n), complex)
        for i in range(n):
            for j in range(n):
                out[:, i, j] = models[i][j](f)
        return out
    return call


def cutoff_axis(ff: np.ndarray, fc: float | None):
    """The variable an S entry is fitted in. Next to the cutoff fc of a wave port mode its propagation constant
    goes as sqrt(f^2 - fc^2), a branch point at the band edge that no rational function of f follows: the
    phase of S(TE20) of a WR-90 guide 100 mm long from 13.2 to 40 GHz still had an error of 0.09 with 60
    samples. As a function of x = sqrt(f^2 - fc^2) that entry is a plain delay (3e-6). Only the entries of the
    modes cut off at fc take it: the others are smooth in f and extrapolate worse in x, which stretches the
    band towards fc. Below a cutoff (decaying modes, small S) the fit stays in f."""
    ff = np.asarray(ff, float)
    if fc is not None and fc <= ff.min():
        return lambda f: np.sqrt(np.maximum(np.asarray(f, float) ** 2 - fc ** 2, 0.0))
    return lambda f: np.asarray(f, float)


# order selection of the rational fit: an order is kept when it reproduces the samples at least twice as
# well as the last kept one; the search ends when the samples are met to FIT_EXACT, when no better order
# comes within a few steps once the error is at the solver's noise level (FIT_FLOOR), or when the pole basis
# turns degenerate (FIT_MAX_COND: excess poles move far off the band or onto each other and only fit noise)
FIT_EXACT, FIT_FLOOR, FIT_MAX_COND = 1e-5, 1e-3, 1e11


def _rational_fit(ff: np.ndarray, y: np.ndarray):
    """f -> y(f): vector fit of one S entry with the fewest pole pairs that reproduce the samples. A fixed
    pole count from the number of samples overfits smooth responses (a waveguide, a line): the surplus poles
    make the residue system singular (condition 1e17 and more, EMerge's "Ill Conditioned Matrix" warning)
    and the model chases solver noise between the samples. A wide band with many resonances or long lines
    (phase turns) still gets the poles it needs: the order grows as long as the fit improves."""
    from emerge._emerge.physics.microwave import adaptive_freq as vf
    ff = np.asarray(ff, float)
    y = np.asarray(y, complex)
    nmax = min(100, max(2, len(ff) // 2))
    s_scale = abs(ff[-1]) or 1.0
    y_scale = float(np.max(np.abs(y))) or 1.0
    s, ys = 1j * ff / s_scale, y / y_scale
    best = None                                  # (error, pole pairs, poles, residues, d, h)
    for k in range(1, nmax + 1):
        loc = np.linspace(s.imag[0], s.imag[-1], k + 2)[1:-1]
        poles = np.concatenate([[p * (-1e-2 + 1j), p * (-1e-2 - 1j)] for p in loc])
        try:
            for _ in range(10):
                poles = vf.vectfit_step(ys, s, poles)
                # conjugate pairs must stay neighbours: EMerge sorts by real part, then imaginary part, which
                # mixes two pairs of exactly the same real part (the order is the same otherwise)
                poles = poles[np.lexsort((poles.imag, np.abs(poles.imag), poles.real))]
            if k > 1 and np.linalg.cond(_pole_basis(s, poles)) > FIT_MAX_COND:
                break
            res, d, h = vf.calculate_residues(ys, s, poles)
        except (np.linalg.LinAlgError, AssertionError):
            break
        err = float(np.max(np.abs(vf.model(s, poles, res, d, h) - ys))) * y_scale
        if best is None or err < 0.5 * best[0]:
            best = (err, k, poles, res, d, h)
        if best[0] <= FIT_EXACT and k >= best[1] + 2 or best[0] <= FIT_FLOOR and k >= best[1] + 3:
            break
    if best is None:                             # not even one pole pair: the samples themselves (linear)
        return lambda f: np.interp(f, ff, y.real) + 1j * np.interp(f, ff, y.imag)
    _, _, poles, res, d, h = best
    poles, res, d, h = poles * s_scale, res * y_scale * s_scale, d * y_scale, h * y_scale / s_scale
    return lambda f: vf.model(1j * np.asarray(f, float), poles, res, d, h)


def _pole_basis(s: np.ndarray, poles: np.ndarray) -> np.ndarray:
    """The real least-squares matrix of the residue fit (as EMerge's vector fitting builds it): one column
    per real pole, two per complex-conjugate pair, plus the constant and the proportional term."""
    cols = []
    i = 0
    while i < len(poles):
        p = poles[i]
        if p.imag != 0 and i + 1 < len(poles):
            cols += [1 / (s - p) + 1 / (s - p.conjugate()), 1j / (s - p) - 1j / (s - p.conjugate())]
            i += 2
        else:
            cols.append(1 / (s - p))
            i += 1
    A = np.column_stack(cols + [np.ones_like(s), s])
    return np.vstack((A.real, A.imag))


def impedance_multipliers(ports: list, n: int) -> np.ndarray:
    """Impedance multiplier of every row of S (zmult of ports.json): impedance of the port in the full structure over
    that of the part a symmetry plane leaves in the model, 1 for a port no plane cuts."""
    m = [float(q.get("zmult") or 1.0) for q in ports[:n]]
    return np.array(m + [1.0] * (n - len(m)))


def deembed_renormalize(S: np.ndarray, z0, ports: list, beta, freq=None) -> tuple[np.ndarray, np.ndarray]:
    """Wave-port de-embedding (beta: propagation constant per frequency and port, or None without
    de-embedding), the removal of the parasitics of lumped ports (freq: the frequencies of S, None without)
    and renormalization of the S-matrices (frequency x n x n) of the port rows `ports` (port_entries).
    z0 and the parasitics are those of the solved model. A port cut by a symmetry plane (impedance_multipliers) is
    referred to the same part of its reference impedance; the returned impedances are those of the full structure.
    Returns (S, reference impedance per row)."""
    n = S.shape[1]
    mult = impedance_multipliers(ports, n)
    z0v = np.resize(np.asarray(z0, complex).ravel(), n)
    dist = np.array([float(q.get("deembed") or 0.0) for q in ports] + [0.0] * (n - len(ports)))
    if np.any(dist != 0) and beta is not None:
        ph = np.exp(1j * np.asarray(beta) * dist[None, :])
        S = S * ph[:, :, None] * ph[:, None, :]
    if freq is not None:
        S = deembed_lumped(S, freq, z0v.real, ports)
    zref = []
    for i in range(n):
        r = ports[i].get("renorm_ohm") if i < len(ports) else None
        zref.append(complex(r) / mult[i] if r is not None else z0v[i])
    zref = np.array(zref)
    if np.allclose(zref, z0v):
        return S, z0v * mult
    return renormalize(S, z0v, zref, power_rows(ports, n)), zref * mult


def lumped_parasitics(q: dict) -> tuple[float, float]:
    """(series L in H, shunt C in F) removed from the lumped port row q (port_entries), (0, 0) without."""
    return float(q.get("port_l") or 0.0), float(q.get("port_c") or 0.0)


def lumped_line(q: dict) -> dict | None:
    """The line behind a lumped port removed with its parasitics (port row q, port_entries): {"d": length in m,
    "freq", "zo", "eeff" (+ "zo_im", "eeff_im")} from the port simulation, None without."""
    line = q.get("line")
    return line if line and float(line.get("d") or 0.0) != 0.0 else None


def lumped_deembeds(q: dict) -> bool:
    """True if the lumped port row q removes anything (parasitics or a length of line)."""
    return lumped_parasitics(q) != (0.0, 0.0) or lumped_line(q) is not None


def _line_constants(line: dict, f: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(Zo, gamma) of the line of a port simulation at the frequencies f (linear in frequency between the
    frequencies of the port simulation, constant beyond)."""
    fl = np.asarray(line["freq"], float)

    def at(key):
        v = np.asarray(line.get(key) or [0.0] * len(fl), float)
        return np.interp(f, fl, v) if len(fl) > 1 else np.full(len(f), v[0])
    zo = at("zo") + 1j * at("zo_im")
    ee = at("eeff") + 1j * at("eeff_im")
    return zo, 1j * 2 * np.pi * f / 299792458.0 * np.sqrt(ee)


def lumped_box(q: dict, f) -> tuple | None:
    """ABCD (A, B, C, D per frequency) of the box cascaded in front of a lumped port to remove what lies between
    the port and the reference plane, None if nothing. Seen from the port: a shunt C across the terminals, a
    series L, then a line of length d to the plane. The inverse, line of length -d, series -L, shunt -C, undoes
    it exactly."""
    L, C = lumped_parasitics(q)
    line = lumped_line(q)
    if not L and not C and line is None:
        return None
    f = np.asarray(f, float)
    w = 2 * np.pi * f
    Zs, Yp = -1j * w * L, -1j * w * C                   # series -L, then shunt -C (the inverse box)
    M = (1 + Zs * Yp, Zs, Yp, np.ones_like(Zs))
    if line is not None:
        zo, g = _line_constants(line, f)
        gl = -g * float(line["d"])
        T = (np.cosh(gl), zo * np.sinh(gl), np.sinh(gl) / zo, np.cosh(gl))
        M = (T[0] * M[0] + T[1] * M[2], T[0] * M[1] + T[1] * M[3], T[2] * M[0] + T[3] * M[2],
             T[2] * M[1] + T[3] * M[3])
    return M


def deembed_lumped(S: np.ndarray, freq, z0, ports: list) -> np.ndarray:
    """Removes the parasitics of the lumped ports, and a length of the line behind them where asked, from S
    (frequency x n x n, referred to the real port impedances z0): seen from the port, the port adds a shunt
    capacitance C across its terminals and behind it a series inductance L to the structure. The inverse two-port
    (lumped_box) is cascaded in front of the port, exactly, so the reference plane moves from the port to the
    conductors, or along the line by its length. Rows without either stay unchanged to the last bit."""
    S = np.asarray(S, complex)
    n = S.shape[1]
    zr = np.resize(np.real(np.asarray(z0, complex)).ravel(), n)
    fl = np.resize(np.asarray(freq, float).ravel(), len(S))
    for i, q in enumerate(ports[:n]):
        box = lumped_box(q, fl)
        if box is None:
            continue
        A, B, Cc, D = box
        r = float(zr[i]) or 50.0
        den = A + B / r + Cc * r + D
        x11, x12 = (A + B / r - Cc * r - D) / den, 2 * (A * D - B * Cc) / den
        x21, x22 = 2 / den, (-A + B / r - Cc * r + D) / den
        S = S.copy()
        sii = S[:, i, i].copy()
        d = 1 - x22 * sii
        col, row = S[:, :, i].copy(), S[:, i, :].copy()      # S_ji and S_ik
        S += col[:, :, None] * (x22 / d)[:, None, None] * row[:, None, :]
        S[:, i, :] = (x12 / d)[:, None] * row
        S[:, :, i] = col * (x21 / d)[:, None]
        S[:, i, i] = x11 + x12 * x21 * sii / d
    return S


def deembed_lumped_terminals(S: np.ndarray, freq, zref, rows: list) -> np.ndarray:
    """deembed_lumped for terminal S-parameters (rows: the port_entries-like dict of each terminal, {} for
    terminals without parasitics). A complex terminal reference (power waves) goes through Z: the shunt C is
    taken out of the admittance, then the series L out of the impedance."""
    from .terminals import is_complex_ref, s_from_z, z_from_s
    S = np.asarray(S, complex)
    n = S.shape[1]
    # the parasitics are those of the solved model: so is the reference of a port cut by a symmetry plane
    zr = np.resize(np.asarray(zref, complex).ravel(), n) / impedance_multipliers(rows, n)
    if not is_complex_ref(zr):
        return deembed_lumped(S, freq, zr.real, rows)
    fl = np.resize(np.asarray(freq, float).ravel(), len(S))
    Z = z_from_s(S, zr)
    if any(lumped_line(q) is not None for q in rows[:n]):
        # a length of line: through a real 50 ohm reference, where the two-port cascade is exact
        r50 = np.full(n, 50.0)
        return s_from_z(z_from_s(deembed_lumped(s_from_z(Z, r50), fl, r50, rows), r50), zr)
    for k, f in enumerate(fl):
        w = 2 * np.pi * f
        Y = np.linalg.inv(Z[k])
        for i, q in enumerate(rows[:n]):
            Y[i, i] -= 1j * w * lumped_parasitics(q)[1]
        Z[k] = np.linalg.inv(Y)
        for i, q in enumerate(rows[:n]):
            Z[k, i, i] -= 1j * w * lumped_parasitics(q)[0]
    return s_from_z(Z, zr)


def pass_postprocess(S, f: float, ports: list, z0, terminals: list | None = None, gamma=None,
                     z0_solver=None) -> np.ndarray:
    """The port post-processing of LastAdaptive (bridge.postprocess_ports: wave-port de-embedding, lumped port
    parasitics and line, renormalization) applied to the solver S-matrix (n x n) of one adaptive pass at the
    frequency f. For results stored before the passes kept their post-processed S ("S_ports"), so that the
    AdaptivePasses solution shows what LastAdaptive shows (#778). ports: ports.json, z0 and terminals: those of
    LastAdaptive, gamma: the propagation constant per row at f (wave-port de-embedding), z0_solver: the
    solver's impedances when LastAdaptive is renormalized."""
    S = np.asarray(S, complex)[None]
    n = S.shape[1]
    fr = np.array([float(f)])
    if terminals:
        by_number = {q.get("number"): q for q in ports}
        rows = []
        for t in sorted(terminals, key=lambda t: t["number"]):
            q = by_number.get(t["number"]) or {}
            rows += [q if q.get("kind") == "Lumped Port" else {}] * len(t["terminals"])
        if any(lumped_deembeds(q) for q in rows):
            S = deembed_lumped_terminals(S, fr, z0, rows)
        return S[0]
    rows = port_entries(ports)[:n]
    beta = None
    if any(q.get("deembed") for q in rows) and gamma is not None:
        g = np.asarray(gamma, complex).ravel()
        if len(g) == n:
            beta = (g / 1j)[None]
    z = np.resize(np.asarray(z0_solver if z0_solver is not None else z0, complex).ravel(), n)
    return deembed_renormalize(S, z / impedance_multipliers(rows, n), rows, beta, freq=fr)[0][0]


def power_rows(ports: list, n: int) -> np.ndarray:
    """Rows of S whose renormalization impedance (renorm_ohm of port_entries) is complex: power waves there.
    A port that is not renormalized keeps its own impedance (also a complex Zo) and its old waves."""
    out = np.zeros(n, bool)
    for i, q in enumerate(ports[:n]):
        r = q.get("renorm_ohm")
        out[i] = r is not None and complex(r).imag != 0
    return out


def fem_waves(sp: dict, i: int, a: dict) -> dict | None:
    """Incident waves of the solved port fields, {port number: sqrt W}, for the incident waves a {port number:
    sqrt W} of the renormalized solution sp at its frequency index i. Renormalized S-parameters refer to other
    impedances (complex ones as power waves) than the port fields of the solver, and the ports are terminated
    in those impedances, so a superposition of the port fields needs the solver's waves: V and I of the ports
    from a and b = S a, and from them the solver's waves. None without renormalization (no z0_solver stored:
    the waves are the same) or with ports of several modes."""
    z0s = sp.get("z0_solver")
    if z0s is None:
        return None
    S = np.asarray(sp["S"][i], complex)
    n = S.shape[0]
    rows = port_entries(sp.get("ports") or [])
    if len(rows) != n or any(q.get("mode", 1) != 1 for q in rows):
        return None
    nums = [int(q.get("number", k + 1)) for k, q in enumerate(rows)]
    if len(set(nums)) != n or any(m not in nums for m in a):
        return None
    av = np.array([a.get(m, 0.0) for m in nums], complex)       # in the row order of S (by port number)

    def row(z):
        z = np.asarray(z, complex)
        return z[min(i, len(z) - 1)] if z.ndim == 2 else np.resize(z.ravel(), n)
    zr, zs = row(sp["z0"]), row(z0s)
    dist = np.array([float(q.get("deembed") or 0.0) for q in rows])
    g = sp.get("gamma")
    if np.any(dist != 0) and g is not None and np.ndim(g) == 2 and np.shape(g)[1] >= n:
        ph = np.exp(1j * (np.asarray(g[i], complex)[:n] / 1j) * dist)     # the de-embedding undone
        S = S / ph[:, None] / ph[None, :]
    b = S @ av
    pw = sp.get("power_waves")
    from .terminals import wave_rows
    zr, k, zc = wave_rows(zr, np.zeros(n, bool) if pw is None else pw)
    V = (zc * av + zr * b) / k                          # V = sqrt(z) (a + b) for the old waves
    I = (av - b) / k
    q = np.sqrt(zs)
    return dict(zip(nums, (V / q + q * I) / 2))


_FIELD_SP: dict = {}


def field_waves(st, f: float, a: dict, solution: str | None = None) -> dict | None:
    """fem_waves at the frequency f with the S-parameters of the solution of the plotted fields (else of any
    solution of the result folder st that has that frequency); None without renormalization."""
    ports = st.read_json("ports.json", []) or []
    if not any(q.get("renorm_ohm") is not None for q in ports if isinstance(q, dict)):
        return None                                     # quick: no S-parameters are read
    sols = st.solutions()
    if solution in sols:
        sols = [solution] + [s for s in sols if s != solution]
    for sol in sols:
        path = st.folder / f"sparams_{_safe(sol)}.npz"
        try:
            key = (str(path), path.stat().st_mtime_ns)
        except OSError:
            continue
        if key not in _FIELD_SP:            # read once per file version (animations ask every frame)
            if len(_FIELD_SP) > 16:
                _FIELD_SP.clear()
            _FIELD_SP[key] = st.sparams(sol)
        sp = _FIELD_SP[key]
        if sp is None or sp.get("z0_solver") is None or not len(sp["freq"]):
            continue
        fr = np.asarray(sp["freq"], float)
        i = int(np.argmin(np.abs(fr - f)))
        if abs(fr[i] - f) <= 1e-6 * max(f, 1.0):
            return fem_waves(sp, i, a)
    return None


def renormalize(S: np.ndarray, z0v: np.ndarray, zref: np.ndarray, power=None) -> np.ndarray:
    """S-matrices (frequency x n x n) referred to the port impedances z0v, referred to zref instead. The rows
    of the mask power (default: those with a complex zref) refer to their complex zref as power waves,
    a = (V + Zr I) / (2 sqrt(Re Zr)), so a load of Zr* is matched (terminals.wave_rows); without such a row
    the old formula is used unchanged."""
    from .terminals import mixed_s_from_z
    n = S.shape[1]
    I = np.eye(n)
    pw = (np.asarray(zref, complex).imag != 0) if power is None else np.resize(np.asarray(power, bool), n)
    if np.any(pw):
        sq0 = np.diag(np.sqrt(z0v))
        return mixed_s_from_z(np.array([sq0 @ (I + S[k]) @ np.linalg.inv(I - S[k]) @ sq0 for k in range(len(S))]),
                              zref, pw)
    sq0, sqr = np.diag(np.sqrt(z0v)), np.diag(1 / np.sqrt(zref))
    out = np.empty_like(S)
    for k in range(len(S)):
        Z = sq0 @ (I + S[k]) @ np.linalg.inv(I - S[k]) @ sq0
        Zn = sqr @ Z @ sqr
        out[k] = (Zn - I) @ np.linalg.inv(Zn + I)
    return out


OOM_CODES = (-9, 9, 137)      # SIGKILL (Linux out-of-memory killer): -9 from Python/ssh, 137 = 128 + 9 from a shell


def exit_reason(code: int, crashed: bool = True) -> str:
    """Plain words for the exit code of a solver process that ended without its own error message."""
    if code in (-1073741819, 3221225477):       # 0xC0000005: access violation, not memory
        return "The solver process crashed (access violation 0xC0000005)."
    if code in OOM_CODES:
        return ("The operating system killed the solver process (SIGKILL), almost always because the memory ran "
                "out. Lower 'Maximum Refinement' or the number of passes, or use a machine with more memory.")
    if code in (-1073741571, 3221225725):       # 0xC00000FD: stack overflow
        return "The solver process crashed (stack overflow 0xC00000FD)."
    if crashed:
        return ("The solver process was killed, most likely because it ran out of memory. "
                "Lower 'Maximum Refinement' or the number of passes.")
    return ""


def start_fresh(out, keep: tuple = ("amr_state.npz", "port_simulation", "port_zo")) -> list:
    """Empty the results folder ``out`` of an analysis that starts again, without waiting for the disk (#656): the old
    folder is renamed aside at once and deleted later (``delete_in_background``); the files in ``keep`` (the adaptive
    mesh state, hundreds of MB on a large model, the cached port simulations of lumped ports and the converged wave
    port faces) are moved into the new
    folder, not read and written again. When the
    folder cannot be renamed (Windows: a file of a just stopped solver is still locked), it is emptied in place with
    retries as before. Returns the folders to delete, also those an earlier Hertzon left behind."""
    out = Path(out)
    trash: list[Path] = []
    kept: dict[str, bytes] = {}
    if out.exists():
        aside = out.with_name(f"{out.name}.trash-{os.getpid()}-{time.time_ns()}")
        try:
            out.rename(aside)
            trash.append(aside)
        except OSError:
            for name in keep:
                try:
                    kept[name] = (out / name).read_bytes()
                except OSError:
                    pass
            for _ in range(20):
                shutil.rmtree(out, ignore_errors=True)
                if not out.exists():
                    break
                time.sleep(0.1)
    out.mkdir(parents=True, exist_ok=True)
    for name in keep:
        if trash:
            try:
                os.replace(trash[0] / name, out / name)
            except OSError:
                pass
        elif name in kept:
            (out / name).write_bytes(kept[name])
    trash += [p for p in out.parent.glob(f"{glob.escape(out.name)}.trash-*") if p.is_dir() and p not in trash]
    return trash


def delete_in_background(folders) -> None:
    """Delete folders in a daemon thread (the window does not wait for the disk). A folder that is left (Hertzon closed
    first) is deleted by the next start_fresh of the same setup."""
    folders = [Path(f) for f in folders]
    if not folders:
        return

    def work() -> None:
        for f in folders:
            shutil.rmtree(f, ignore_errors=True)
    threading.Thread(target=work, name="hertzon-delete-results", daemon=True).start()
