"""Translate a design into an EMerge simulation and run one analysis setup.

Runs in its own process (``python -m hertzon.solver.run``). Progress and results
are reported as JSON lines on stdout prefixed with ``@@HZN``; result files are
written into the setup's results folder.
"""
from __future__ import annotations

import inspect

import json
import math
import os
import sys
import threading
import time
import traceback
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..model.design import Project, Design, Setup, Assignment, FaceRef
from ..model.expr import Evaluator, fmt_optical
from ..model.materials import EMERGE_DISPERSION, OPTICAL_MODELS, dispersive_eps, is_conductor
from ..model import schema
from ..kernel import occ as K
from . import facematch
from . import cad_repair
from . import sparta_setup
from . import port_modes as PM
from . import scaling
from .results import (ResultStore, port_entries, deembed_renormalize, impedance_multipliers, running_status,
                      lumped_deembeds, deembed_lumped_terminals, STOP_REASONS)
from .sweeps import single_point_warning, sweep_frequencies  # noqa: F401  (re-exported: bridge.sweep_frequencies)
from .emerge_compat import amr as _amr

C0 = 299792458.0
ETA0 = 376.730313668                   # free space wave impedance (ohm)
CUTOFF_PROBES, CUTOFF_PROBE_STEP = 8, 1.5     # wave port without modes: mode analyses up to 1.5^8 = 26x higher
FLOQUET_MODES = ["TE00", "TM00"]     # modes of a Floquet port in S-parameter order
FF_OFFSET = 1 / 8     # far-field box of a scattering problem: distance from the scatterers in wavelengths
TAG = "@@HZN "


_EMIT_LOCK = threading.Lock()       # sweep progress is also reported from the solver threads


_PROGRESS = {"file": None, "phase": None, "since": 0.0, "written": 0.0, "text": ""}


def emit(kind: str, **data) -> None:
    if kind in ("pass", "convergence"):
        data = scaling.real_json(data)
    line = TAG + json.dumps({"type": kind, **data}, default=float) + "\n"
    with _EMIT_LOCK:
        sys.stdout.write(line)
        sys.stdout.flush()
        if kind == "progress":
            _PROGRESS["text"] = str(data.get("text", ""))      # the step a failure is reported in
            _note_progress(str(data.get("text", "")), data.get("value"))


def _note_progress(text: str, value) -> None:
    """progress.json of the result folder: the phase of the run and when it started, so a status query can tell
    a long phase from a hung one (get_status showed only "running" for 50 minutes). Written when the phase
    changes and at most every 2 s otherwise."""
    p = _PROGRESS["file"]
    if p is None:
        return
    now = time.time()
    phase = text.split(":")[0].strip()
    if phase != _PROGRESS["phase"]:
        _PROGRESS["phase"], _PROGRESS["since"] = phase, now
    elif now - _PROGRESS["written"] < 2.0:
        return
    _PROGRESS["written"] = now
    try:
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"phase": text, "value": value, "phase_started": _PROGRESS["since"],
                                   "updated": now, "pid": os.getpid()}, default=float), encoding="utf-8")
        tmp.replace(p)
    except OSError:
        pass


def info(msg: str) -> None:
    emit("log", level="info", msg=msg)


def warn(msg: str) -> None:
    emit("log", level="warning", msg=msg)


class MeshRetry(Exception):
    """The initial mesh failed in a way the solver can work around: run() builds the model once more with the
    objects in ``rebuild`` rebuilt (cad_repair.rebuild_bodies) and the hairline gaps between conductors in
    ``fills`` closed (cad_repair.apply_fills)."""

    def __init__(self, message: str, rebuild: list | None = None, fills: list | None = None):
        super().__init__(message)
        self.rebuild = rebuild or []
        self.fills = fills or []


# builds after a failed initial mesh at most in one analysis (each rebuilds and meshes the model once more)
MAX_MESH_RETRIES = 4


class SolveAbort(RuntimeError):
    pass


# --------------------------------------------------------------------------------------------
# Far field helpers
# --------------------------------------------------------------------------------------------
def box_quadrature(bounds, panel: float, skip=()) -> tuple[np.ndarray, np.ndarray]:
    """Gauss points and outward area vectors (3, N) on the faces of the box (x0, y0, z0, x1, y1, z1):
    4 x 4 Gauss-Legendre points on panels of at most `panel`; faces (axis, 0 low / 1 high) in skip are left out."""
    g, gw = np.polynomial.legendre.leggauss(4)
    pts, wts = [], []
    for ax in range(3):
        u, v = [i for i in range(3) if i != ax]
        rule = []
        for i in (u, v):
            a, b = float(bounds[i]), float(bounds[i + 3])
            n = max(1, math.ceil((b - a) / panel))
            e = np.linspace(a, b, n + 1)
            h = np.diff(e) / 2
            rule.append(((e[:-1] + h)[:, None] + h[:, None] * g).ravel())
            rule.append((h[:, None] * gw).ravel())
        U, V = np.meshgrid(rule[0], rule[2], indexing="ij")
        A = np.outer(rule[1], rule[3]).ravel()
        for side in (0, 1):
            if (ax, side) in skip:
                continue
            P = np.empty((3, U.size))
            P[u], P[v], P[ax] = U.ravel(), V.ravel(), bounds[ax + 3 * side]
            N = np.zeros((3, U.size))
            N[ax] = A if side else -A
            pts.append(P)
            wts.append(N)
    return np.concatenate(pts, axis=1), np.concatenate(wts, axis=1)


# --------------------------------------------------------------------------------------------
# Frequency helpers
# --------------------------------------------------------------------------------------------
EIGEN_SEARCHES = 8      # eigenmode: searches with a rising search frequency
EIGEN_STEP = 1.4        # factor between two search frequencies


def adaptive_frequencies(setup: Setup, ev: Evaluator) -> list[float]:
    p = setup.props
    if setup.eigen:     # an eigenmode setup has no solution frequency: its minimum frequency sizes the mesh
        return [ev.freq(p.get("MinimumFrequency", "1GHz") or "1GHz")]
    mode = p.get("SolutionFrequencyMode", "Single")
    if mode == "Multi-Frequencies":
        from ..model.schema import frequency_list
        return sorted(ev.freq(x) for x in frequency_list(p.get("MultiFrequencies", "")))
    if mode == "Broadband":
        return broadband_frequencies(ev.freq(p["LowFrequency"]), ev.freq(p["HighFrequency"]),
                                     p.get("BroadbandFrequencies", "3"))
    return [ev.freq(p["Frequency"])]


def broadband_frequencies(f_low: float, f_high: float, n="3") -> list[float]:
    """The adaptive frequencies of a broadband setup: n (at least 2, default 3) evenly spaced from f_low to
    f_high, so the middle of the band is adapted too and not only its edges."""
    try:
        n = int(float(n))
    except (TypeError, ValueError):
        n = 3
    lo, hi = sorted((float(f_low), float(f_high)))
    if hi <= lo:
        return [lo]
    return [float(f) for f in np.linspace(lo, hi, max(2, n))]


def adaptive_delta_s(setup: Setup, ev: Evaluator) -> list[float]:
    """Max Delta S of each adaptive frequency, in the order of adaptive_frequencies: Multi-Frequencies entries may
    carry their own ("2.45GHz:0.01"), all others use the setup's Max Delta S."""
    p = setup.props
    default = float(p.get("MaximumDeltaS", "0.02") or "0.02")
    fa = adaptive_frequencies(setup, ev)
    if setup.eigen or p.get("SolutionFrequencyMode", "Single") != "Multi-Frequencies":
        return [default] * len(fa)
    from ..model.schema import frequency_entries
    own = []
    for x, ds in frequency_entries(p.get("MultiFrequencies", "")):
        try:
            v = float(ds) if ds else default
        except ValueError:
            v = default
        own.append((ev.freq(x), v if v > 0 else default))
    own.sort(key=lambda t: t[0])
    return [v for _, v in own] if len(own) == len(fa) else [default] * len(fa)


def _sweep_extremes(setup: Setup, ev: Evaluator, pick) -> list[float]:
    """pick (min or max) of the frequencies of every switched-on sweep of the setup. The open region is sized
    from them (switching a sweep on or off changes the model: keys.open_region_frequency)."""
    out = []
    for sw in setup.sweeps:
        if sw.props.get("Enabled", "True") != "True":
            continue
        try:
            f = float(pick(sweep_frequencies(sw.props, ev)))
        except Exception:  # noqa: BLE001
            continue
        if np.isfinite(f) and f > 0:
            out.append(f)
    return out


def lowest_frequency(design: Design, setup: Setup, ev: Evaluator) -> float:
    return min(adaptive_frequencies(setup, ev) + _sweep_extremes(setup, ev, np.min))


def highest_frequency(design: Design, setup: Setup, ev: Evaluator) -> float:
    return max(adaptive_frequencies(setup, ev) + _sweep_extremes(setup, ev, np.max))


# --------------------------------------------------------------------------------------------
# Main runner
# --------------------------------------------------------------------------------------------
@dataclass
class Bridge:
    project: Project
    design: Design
    setup: Setup
    out: Path
    ev: Evaluator = None  # type: ignore[assignment]
    tess: dict = field(default_factory=dict)
    geos: dict = field(default_factory=dict)        # object name -> EMerge GeoObject
    voided: set = field(default_factory=set)        # PEC solids made voids: behind a wave port, or with an impedance
    region_geo: object = None
    open_faces: object = None                       # FaceSelection of open boundary (far field)
    samples: dict = field(default_factory=dict)
    store: ResultStore = None  # type: ignore[assignment]
    t0: float = field(default_factory=time.time)
    profile: list = field(default_factory=list)
    touchstone_elements: list = field(default_factory=list)     # (boundary name, ComponentImpedance)
    cell: object = None                             # EMerge periodic cell of the Primary / Secondary pairs
    scan: tuple = (0.0, 0.0)                        # scan angles theta, phi of the periodic cell (degrees)
    sparta: bool = False                            # the matrix solver is SPARTA (set_sparta)
    sweep_solver: str = ""                          # SPARTA choice for the sweeps only (set_solver)
    own_factor: bool = False                        # fast_sweep._Factor has the setup's solver (set_solver)
    solver: object = None                           # fast_sweep.ModelSolver of the passes and sweeps (model_solver)
    gap_fills: list = field(default_factory=list)   # hairline gaps between conductors to close (cad_repair.py)
    rebuilds: list = field(default_factory=list)    # objects whose faces are rebuilt (cad_repair.rebuild_bodies)

    def __post_init__(self):
        self.ev = self.design.evaluator(self.project)
        # an optical model is solved enlarged (scaling.py); the results are stored as those of the real one
        self.real_ev, s = self.ev, 1.0
        if type(self) is Bridge:
            try:
                s = scaling.choose(self.design, lowest_frequency(self.design, self.setup, self.ev))
            except Exception:  # noqa: BLE001 - a wrong frequency is reported by the run itself
                pass
        scaling.activate(s, plane_wave=self.plane_wave() is not None)
        self.ev = scaling.evaluator(self.ev, s)
        self.store = scaling.open_store(self.out)
        _ACTIVE[:] = [self]                          # explain_failure names the objects of a gmsh error by its tag

    def _face_owners(self) -> dict:
        """gmsh face tag -> name of the object the face belongs to, for the geometry before commit_geometry (merging and
        splitting changes the tags: a failure then names a tag that only this map can still tell)."""
        out: dict = {}
        try:
            import gmsh
            for name, g in self.geos.items():
                tags = [int(t) for t in getattr(g, "tags", [])]
                dim = getattr(g, "dim", None)
                if dim == 2 or isinstance(g, GeoSurface):
                    for t in tags:
                        out.setdefault(t, name)
                else:
                    for d_, t in gmsh.model.getBoundary([(3, t) for t in tags], combined=False, oriented=False):
                        out.setdefault(abs(int(t)), name)
        except Exception:  # noqa: BLE001
            pass
        return out

    def step(self, name: str, t_start: float) -> None:
        self.profile.append({"task": name, "elapsed": time.time() - t_start, "total": time.time() - self.t0,
                             "memory": peak_memory()})
        self.store.write_json("profile.json", self.profile)

    # ----------------------------------------------------------------------------------------
    def run(self) -> None:
        try:
            import psutil
            info(f"Solver start: Python process running for {time.time() - psutil.Process().create_time():.1f} s")
        except Exception:  # noqa: BLE001
            pass
        t = time.time()
        import emerge as em  # heavy import, keep inside the worker
        info(f"Solver start: EMerge loaded in {time.time() - t:.1f} s")
        t = time.time()
        from .emerge_patches import apply as _patch_emerge
        _patch_emerge()
        info(f"Solver start: patches applied in {time.time() - t:.1f} s")
        # fingerprints before anything (auto open etc.) touches the design in memory
        self.keys = {"model_key": model_key(self.project, self.design, self.setup),
                     "setup_key": setup_key(self.setup, self.design)}
        try:
            (self.out / "ABORT").unlink(missing_ok=True)     # left over from an aborted earlier run
        except OSError:
            pass
        tune = os.environ.get("HERTZON_TUNING")
        if not tune:    # a tuning run leaves the solution of the setup as it is
            self.store.write_json("status.json", running_status())
        else:
            from . import tuning as _tuning
            _tuning.write_tuning_status(self.out, json.loads(tune).get("sweep", ""), "running", pid=os.getpid())
        if _first_run():
            note = "First start detected: compiling the solver kernels (once, a few minutes)"
            info(note)
            emit("progress", value=1, text=note)
        else:
            emit("progress", value=1, text="Starting EMerge")
        t = time.time()
        with em.Simulation(f"hertzon_{os.getpid()}", save_file=False) as m:
            info(f"Solver start: EMerge simulation ready in {time.time() - t:.1f} s")
            try:
                self._run_in(m)
            except MeshRetry:
                raise
            except Exception as e:  # noqa: BLE001
                # the surface numbers of the mesher's message mean something only in this model: named before the
                # sheet check, which builds the whole model once more in a scratch model
                surfaces = self.surface_hints(e)
                if isinstance(e, KeyError) and len(e.args) == 1 and isinstance(e.args[0], tuple) and len(e.args[0]) == 3:
                    surfaces = self.loose_triangle_hints(m, e.args[0]) + surfaces
                # the sheet check builds the whole model once more: only after a failure, not before every run
                if not hasattr(self, "sheet_hints"):
                    self.check_sheets()
                hints = surfaces + self.sheet_hints
                if hints:
                    raise RuntimeError(f"{type(e).__name__}: {e}\nPossible cause in the model:\n- "
                                       + "\n- ".join(hints)) from e
                raise

    def _run_in(self, m) -> None:
        self.prepare(m)
        tune = os.environ.get("HERTZON_TUNING", "")
        if tune:
            self.run_tuning(json.loads(tune))
            return
        only = os.environ.get("HERTZON_ONLY_SWEEP", "")
        if only:
            self.solve_one_sweep(only)
            return
        if os.environ.get("HERTZON_MESH_ONLY") == "1":
            self.save_mesh()
            self.store.write_json("status.json", {"state": "meshed", "finished": time.time()})
            emit("progress", value=100, text="Initial mesh generated")
            emit("done", elapsed=time.time() - self.t0)
            hard_exit()
            return
        self.solve()

    def prepare(self, m) -> None:
        """Build geometry, materials, boundaries, excitations and the initial mesh on ``m``."""
        import emerge as em
        from .emerge_patches import apply as _patch_emerge
        _patch_emerge()
        self.em = em
        self.m = m
        t = time.time()
        _install_log_sink()
        threads = solver_threads(self.setup)
        global SOLVER_THREADS
        SOLVER_THREADS = threads
        import gmsh
        # gmsh meshes differently on every run when it uses several threads (the order in which
        # surfaces/volumes finish changes); one thread gives reproducible meshes and pass times
        gmsh.option.setNumber("General.NumThreads", 1)
        # gmsh 5 made its new parallel Delaunay ("pdel3d", 11) the default 3D algorithm; on thin substrates
        # and plain waveguides it leaves tetrahedra without volume that reseeding and optimising don't
        # remove (NaN in the error estimate). The classic Delaunay (1) is the default of gmsh 4.
        gmsh.option.setNumber("Mesh.Algorithm3D", 1)
        try:
            import numba
            numba.set_num_threads(min(threads, numba.config.NUMBA_NUM_THREADS))
        except Exception:  # noqa: BLE001
            pass
        # SPARTA's thread pool (rayon) reads this when the first solve starts it
        os.environ["RAYON_NUM_THREADS"] = str(threads)
        info(f"Using {threads} core(s)")
        if scaling.scale() != 1:
            info(f"Optical model: solved {scaling.scale():g} times enlarged at 1/{scaling.scale():g} of the frequency, "
                 "which has the same S-parameters and indices (the messages of the mesher show the enlarged model, the "
                 "results the real one)")
        self.probe()
        self.check_port_backing()
        self.build_model()
        try:
            from ..model.validate import broken_body_notes
            for _, note in broken_body_notes(self.design, self.tess):      # named before the mesher fails on them
                warn(note)
        except Exception:  # noqa: BLE001 - a hint must never stop a run
            pass
        self.step("Geometry", t)
        t = time.time()
        self.face_owner = self._face_owners()        # before the objects are merged and split: tag -> object, for explain_failure
        # EMerge assigns its conductor boundaries inside commit_geometry, right after the volumes got their tags
        autogenerate = m.mw._autogenerate_bcs
        m.mw._autogenerate_bcs = lambda: (self.trim_conductors(), autogenerate())
        m.commit_geometry()
        del m.mw._autogenerate_bcs
        self.check_overlaps()
        emit("progress", value=8, text="Mapping boundaries to the solver model")
        self.samples = facematch.final_face_samples()
        self.assign_mesh_ops()
        self.resolve_thin_curved(self.conductor_sheet_faces())
        layers = self.thin_layers()
        self.set_frequencies_for_mesh()
        self.assign_boundaries()
        self.assign_excitations()
        self.set_solver()
        self.set_matrix_cache()
        self.set_basis()
        self.step("Boundary setup", t)
        t = time.time()
        emit("progress", value=10, text="Initial mesh (lambda refinement)")
        keep_global_max_size(m)
        try:
            m.generate_mesh()
        except Exception as e:  # noqa: BLE001
            self.raise_mesh_retry(e)
            raise
        if layers and self.limit_thin_layers(layers, m.mesh.n_tets):
            m._reset_mesh()
            keep_global_max_size(m)
            m.generate_mesh()
        remesh_degenerate(m)
        info(f"Initial mesh: {m.mesh.n_tets} tetrahedra")
        bad = mesh_defects(m)
        if bad:
            warn(f"The initial mesh has defects ({bad}); the first solve may fail or give NaN")
        from .port_lines import spread_lumped_port_lines
        spread_lumped_port_lines(m)       # port voltage averaged over the width, not taken at a corner
        self.step("Initial meshing", t)

    def raise_mesh_retry(self, exc: Exception) -> None:
        """After the initial mesh failed: raise MeshRetry when another build can avoid the failure.

        - An imported body whose volume got no tetrahedra (its CAD faces and edges disagree by micrometres) is
          rebuilt (cad_repair.rebuild_bodies).
        - Two overlapping faces that bound a hairline air gap between two conductors: the gap is closed
          (cad_repair.find_gap).

        At most MAX_MESH_RETRIES builds more; a failure no workaround applies to stays as it is."""
        msg = f"{type(exc).__name__}: {exc}"
        if len(self.rebuilds) + len(self.gap_fills) >= MAX_MESH_RETRIES:
            return
        owner, conductor = {}, set()
        for obj in self.design.live_objects():
            g = self.geos.get(obj.name)
            if g is None or getattr(g, "dim", 0) != 3 or obj.history[0].kind == "CreateRegion":
                continue
            owner.update({int(t): obj.name for t in g.tags})
            try:
                if is_conductor(self.project.material(obj.material)):
                    conductor.add(obj.name)
            except Exception:  # noqa: BLE001
                pass
        try:
            lost = {owner[v] for v in cad_repair.empty_volumes() if v in owner} - set(self.rebuilds)
            lost = [n for n in lost if self.imported(n)]
            if lost:
                raise MeshRetry(msg, rebuild=self.rebuilds + sorted(lost), fills=self.gap_fills) from exc
            pair = cad_repair.failing_surfaces(str(exc))
            fill = None
            if pair is not None:
                fill = cad_repair.find_gap(*pair, {v: n for v, n in owner.items() if n in conductor})
        except MeshRetry:
            raise
        except Exception as e:  # noqa: BLE001
            info(f"Mesh failure check skipped: {e}")
            return
        if fill is not None:
            raise MeshRetry(msg, rebuild=self.rebuilds, fills=self.gap_fills + [fill]) from exc

    def imported(self, name: str) -> bool:
        """The object is a body imported from a CAD file (STEP, IGES, BREP)."""
        o = self.design.obj(name)
        return o is not None and o.history[0].kind == "Import" \
            and not str(o.history[0].props.get("File", "")).lower().endswith(".stl")

    def solve(self) -> None:
        try:
            self._solve()
        except Exception as exc:
            # a port message only replaces the error when the port's own mode analysis confirms it; any other
            # failure (mesh refinement, solver, memory) keeps its own message
            missing = self.missing_port_modes() or self.ports_below_cutoff()
            if missing:
                raise RuntimeError("; ".join(missing) + f" (the solver reported: {type(exc).__name__}: "
                                   f"{str(exc)[:300]})") from exc
            raise

    def missing_port_modes(self) -> list[str]:
        """Wave ports that ask for more modes than their face carries: the mode analysis finds fewer, and
        the S-parameters fail (zero power of the missing modes). One message per such port."""
        out = []
        try:
            from emerge._emerge.physics.microwave.bcs.port_bcs import ModalPort
            bcs = self.m.mw.bc.oftype(ModalPort)
        except Exception:  # noqa: BLE001
            return out
        names = {m["number"]: m["name"] for m in self.port_map}
        for bc in bcs:
            want = int(getattr(bc, "_desired_number_of_modes", 0) or 0)
            have = len(getattr(bc, "available_modes", None) or [])
            if want > 1 and 0 < have < want:
                name = names.get(getattr(bc, "port_number", None), f"port {getattr(bc, 'port_number', '?')}")
                out.append(f"Wave port '{name}': {want} modes requested, the port face carries only {have} "
                           f"(the others are below cutoff or excluded by the mode type); set Number of modes "
                           f"to {have} or widen the port")
        return out

    def note_decaying_modes(self, freqs) -> None:
        """Warn about wave port modes that are below cutoff at the adaptive frequency: they decay at the port
        (S = exp(-alpha L)) and carry no power, which is rarely what asking for them meant."""
        try:
            cols, k = [], 0
            for q in sorted(self.port_map, key=lambda q: q["number"]):
                for mode in range(1, int(q.get("modes") or 1) + 1):
                    if q.get("kind") == "Wave Port":
                        cols.append((k, q["name"], mode))
                    k += 1
            for f in np.atleast_1d(np.asarray(freqs, float)):
                gamma = PORT_RECORDS.get(float(f), (None, None))[0]
                if gamma is None:
                    continue
                gamma = np.asarray(gamma, complex).ravel()
                for i, name, mode in cols:
                    if i < len(gamma) and abs(gamma[i].real) > abs(gamma[i].imag):
                        warn(f"Wave port '{name}': mode {mode} is below cutoff at the adaptive frequency "
                             f"{scaling.freq_text(f, digits=4)} and decays at the port (no power); reduce Number of modes "
                             f"or widen the port if it should propagate")
        except Exception:  # noqa: BLE001
            pass

    def ports_below_cutoff(self) -> list[str]:
        """Wave ports without a single mode at the adaptive frequency: the frequency lies below the cutoff of
        the port's first mode, and the mode analysis keeps propagating modes only. One message per such port,
        with the cutoff frequency found by solving the port modes at higher frequencies."""
        out = []
        try:
            ports = [(q, bc) for q, bc in self.wave_ports() if not getattr(bc, "available_modes", None)]
            fa = adaptive_frequencies(self.setup, self.ev)
        except Exception:  # noqa: BLE001
            return out
        for q, bc in ports:
            has = self.port_has_modes(bc, min(fa))
            if has:
                # the port does have a mode at the adaptive frequency: its modes were only cleared when the
                # failure happened (e.g. a crash of the mesh refinement), so the original error is reported
                continue
            fc = self.probe_cutoff(bc, min(fa))
            if has is None and not fc:
                # its mode analysis fails at every frequency: no sign of a cutoff, the original error stands
                continue
            where = (f"its first mode propagates above {scaling.freq_text(fc, digits=4)}" if fc
                     else "the port face carries no propagating mode below "
                          f"{scaling.freq_text(min(fa) * CUTOFF_PROBE_STEP ** CUTOFF_PROBES, digits=4)}")
            out.append(f"Wave port '{q['name']}': no mode propagates at the adaptive frequency "
                       f"{scaling.freq_text(min(fa), digits=4)}, {where}. Set the solution frequency above the cutoff; a sweep "
                       f"may still start below it (the port mode then decays)")
        return out

    def port_has_modes(self, bc, f: float) -> bool | None:
        """Does wave port bc carry a propagating mode at f on the current mesh? None when its mode analysis
        fails (then nothing can be said about the cutoff)."""
        TEM = getattr(bc, "forced_modetype", None) == "TEM"
        n = max(1, int(getattr(bc, "_desired_number_of_modes", 1) or 1))
        try:
            bc.clear_modes()
            self.m.mw.modal_analysis(bc, n, direct=False, freq=f, TEM=TEM)
            return bool(bc.available_modes)
        except Exception:  # noqa: BLE001
            return None
        finally:
            try:
                bc.clear_modes()
            except Exception:  # noqa: BLE001
                pass

    def probe_cutoff(self, bc, f: float) -> float | None:
        """Cutoff frequency of the first mode of wave port bc, from mode analyses at frequencies above f
        (beta^2 = a k0^2 - kc^2 through two of them: exact for a uniformly filled guide)."""
        mw = self.m.mw
        TEM = getattr(bc, "forced_modetype", None) == "TEM"
        n = max(1, int(getattr(bc, "_desired_number_of_modes", 1) or 1))
        pts = []
        try:
            for _ in range(CUTOFF_PROBES):
                f *= CUTOFF_PROBE_STEP
                bc.clear_modes()
                mw.modal_analysis(bc, n, direct=False, freq=f, TEM=TEM)
                if bc.available_modes:
                    k0 = 2 * np.pi * f / C0
                    pts.append((k0 ** 2, float(np.real(bc.get_modes(k0)[0].beta)) ** 2))
                    if len(pts) == 2:
                        break
        except Exception:  # noqa: BLE001
            return None
        finally:
            bc.clear_modes()
        if len(pts) < 2:
            return None
        (x1, y1), (x2, y2) = pts
        a = (y2 - y1) / (x2 - x1)
        kc2 = a * x1 - y1
        if a <= 0 or kc2 <= 0:
            return None
        return float(np.sqrt(kc2 / a) * C0 / (2 * np.pi))

    def _solve(self) -> None:
        if self.setup.eigen or self.design.settings.get("SolutionType") == "Eigenmode":
            self.run_eigen()
        elif self.plane_wave() is not None:
            self.run_plane_wave()
        elif self.setup.props.get("PortsOnly") == "True":
            self.run_ports_only()
        else:
            self.run_adaptive()
            self.run_sweeps()
        self.compute_fields()
        self.store.write_json("status.json", {"state": "done", "finished": time.time(),
                                              "elapsed": time.time() - self.t0,
                                              **getattr(self, "keys", {})})
        _mark_compiled()
        emit("progress", value=100, text="Solution complete")
        emit("done", elapsed=time.time() - self.t0)
        hard_exit()

    # ----------------------------------------------------------------------------------------
    def probe(self) -> None:
        """Tessellate the un-fragmented model in a scratch gmsh model for face matching."""
        import gmsh
        emit("progress", value=3, text="Building geometry")
        sim_model = gmsh.model.getCurrent()
        gmsh.model.add("hertzon_probe")
        # only the model objects: an object with Model off must not change the mesh (its size entered the
        # global maximum element size) or the face matching
        ctx = K.build_design(self.design, self.ev, names=K.model_names(self.design))
        if ctx.errors:
            for n, e in ctx.errors.items():
                warn(f"Object '{n}': {e}")
        for n, w in ctx.warnings.items():
            warn(f"Object '{n}': {w}")
        self.tess = K.tessellate(ctx, quality="normal")
        self.probe_bbox = K.model_bbox(ctx.built, self.design)
        # the far field surface of a scattering problem encloses the scatterers only: air or vacuum objects
        # (e.g. a mesh refinement box) are background, and a larger surface raises the far field noise floor
        dts = [dt for o in self.design.live_objects() if o.model and o.history[0].kind != "CreateRegion"
               and not self.free_space(o.material) for dt in ctx.built.get(o.name, [])]
        self.scatter_bbox = K._bbox(dts) if dts else self.probe_bbox
        gmsh.model.remove()
        gmsh.model.setCurrent(sim_model)

    def check_port_backing(self) -> None:
        """A wave port with the solved region on both sides (no metal behind it, e.g. a port sheet in the air
        that Auto Open adds all around the model) solves a wrong port mode and never converges (#723)."""
        from ..model.portcap import interior_message, interior_wave_ports
        if os.environ.get("HERTZON_MESH_ONLY") == "1" or self.setup.props.get("PortsOnly") == "True":
            return          # the mesh and the 2D port modes are still worth a look
        try:
            bad = interior_wave_ports(self.project, self.design, self.tess)
        except Exception:  # noqa: BLE001 - the geometry test must never stop a valid run
            return
        if bad:
            raise RuntimeError(interior_message(bad[0], self.design))

    def free_space(self, name: str) -> bool:
        """Material indistinguishable from the air background (vacuum, air)."""
        try:
            mat = self.project.material(name)
            ev = self.ev
            return not mat.pec and abs(ev.value(mat.permittivity) - 1) < 1e-3 and ev.value(mat.permeability) == 1 \
                and ev.value(mat.conductivity) == 0 and ev.value(mat.loss_tangent) == 0
        except Exception:  # noqa: BLE001
            return False

    def em_material(self, name: str):
        em = self.em
        mat = self.project.material(name)
        if mat.pec:
            return em.lib.PEC
        ev = self.ev
        er = ev.value(mat.permittivity)
        ur = ev.value(mat.permeability)
        cond = ev.value(mat.conductivity) / scaling.scale()
        tand = ev.value(mat.loss_tangent)
        mtand = ev.value(getattr(mat, "magnetic_loss_tangent", "0") or "0")
        if mtand:
            ur = complex(ur) * complex(1, -mtand)
        disp = getattr(mat, "dispersion", "None") or "None"
        if disp == EMERGE_DISPERSION and scaling.scale() != 1:
            warn(f"Material '{mat.name}': the data of EMerge's library end below the optical range; using the values "
                 "shown")
            disp = "None"
        if disp == EMERGE_DISPERSION:
            # frequency dependent material of EMerge's library: its own property functions
            from ..model.materials import emerge_object
            src = emerge_object(getattr(mat, "emsutil_key", ""))
            if src is not None:
                info(f"Material '{mat.name}': frequency dependent data of EMerge's material library")
                return em.Material(er=src.er, ur=src.ur, tand=src.tand, cond=src.cond, color=mat.color, name=mat.name)
            warn(f"Material '{mat.name}': EMerge library data not found; using the values shown")
            disp = "None"
        if getattr(mat, "anisotropic", False):
            # anisotropic material: diagonal tensors, loss tangent per axis
            def diag(text, default):
                vals = [ev.value(x) for x in (text or "").split(",") if x.strip()]
                return vals if len(vals) == 3 else [default] * 3
            e3 = diag(mat.permittivity_tensor, er)
            u3 = diag(mat.permeability_tensor, ur)
            t3 = diag(mat.loss_tangent_tensor, tand)
            E = np.diag([complex(e) * complex(1, -t) for e, t in zip(e3, t3)])
            U = np.diag([complex(u) for u in u3])
            info(f"Material '{mat.name}': anisotropic er = {e3}, tan d = {t3}, ur = {u3}")
            neff = float(np.sqrt(max(abs(x) for x in e3) * max(abs(complex(x)) for x in u3)))
            return em.Material(er=E, ur=U, cond=cond, color=mat.color, name=mat.name, _neff=neff)
        if disp in OPTICAL_MODELS:
            # n and k take the place of permittivity and loss tangent; conductivity and permeability stay
            optical = dispersive_eps(mat, self.real_ev)

            def fn(f):
                return optical(scaling.hz(f))
            f0 = adaptive_frequencies(self.setup, ev)[0]
            e0 = complex(fn(f0))
            nk = np.sqrt(e0)
            info(f"Material '{mat.name}': {disp}, n = {nk.real:.5g}, k = {abs(nk.imag):.3g} at {fmt_optical(scaling.hz(f0))}")
            if disp == "Sellmeier":
                from emsutil.material import FreqDependent
                e0 = FreqDependent(scalar=lambda f, fn=fn: fn(float(f)))
            return em.Material(er=e0, ur=ur, cond=cond, color=mat.color, name=mat.name)
        if disp in ("Djordjevic-Sarkar", "Debye"):
            fn = dispersive_eps(mat, ev)
            from emsutil.material import FreqDependent
            prop = FreqDependent(scalar=lambda f, fn=fn: fn(float(f)))
            f0 = ev.freq(mat.measured_frequency) if disp != "Debye" else ev.freq(mat.relaxation_frequency)
            e0 = fn(f0)
            info(f"Material '{mat.name}': {disp} model, er({scaling.hz(f0) / 1e9:.4g} GHz) = {e0.real:.4g}, "
                 f"tan d = {-e0.imag / e0.real:.4g}")
            return em.Material(er=prop, ur=ur, cond=cond, color=mat.color, name=mat.name)
        return em.Material(er=er, ur=ur, tand=tand, cond=cond, color=mat.color, name=mat.name)

    def build_model(self) -> None:
        from emerge._emerge.geometry import GeoVolume, GeoSurface
        em = self.em
        ctx = K.build_design(self.design, self.ev, names=K.model_names(self.design))
        for n, e in ctx.errors.items():
            raise RuntimeError(f"Geometry error in '{n}': {e}")
        if self.rebuilds:
            cad_repair.rebuild_bodies(ctx.built, self.rebuilds)
        if self.gap_fills:
            cad_repair.apply_fills(ctx.built, self.gap_fills)
        vols = []
        for obj in self.design.live_objects():
            dt = ctx.built.get(obj.name)
            if not dt or not obj.model:
                if dt and not obj.model:
                    K._occ().remove(dt, recursive=True)
                continue
            dim = max(d for d, _ in dt)
            if dim == 3:
                g = GeoVolume([t for d, t in dt if d == 3], name=obj.name)
                mat = self.project.material(obj.material)
                g.set_material(self.em_material(obj.material))
                if obj.history[0].kind == "CreateRegion":
                    g.background()
                vols.append((g, obj, sum(K._occ().getMass(3, t) for d, t in dt if d == 3), is_conductor(mat)))
                if not obj.solve_inside and not is_conductor(mat):
                    warn(f"'{obj.name}': solve inside is off but material is not a conductor; solving inside.")
                self.geos[obj.name] = g
            elif dim == 2:
                g = GeoSurface([t for d, t in dt if d == 2], name=obj.name)
                self.geos[obj.name] = g
            else:
                K._occ().remove(dt, recursive=True)
        # where solids overlap the smaller (inner) volume wins, with material override (as the reference
        # tool) conductors first win over dielectrics; background regions lose
        override = schema.material_override(self.design)
        vols.sort(key=lambda v: (v[3] and override, -v[2]))
        for prio, (g, obj, _, _) in enumerate(vols):
            if obj.history[0].kind != "CreateRegion":
                g.prio_set(10 + prio)
        self.overlap_vols = [(obj, g, cond) for g, obj, _, cond in vols if obj.history[0].kind != "CreateRegion"]
        self.build_auto_open()
        K._occ().synchronize()

    def surface_hints(self, exc) -> list[str]:
        """The gmsh surfaces named in an error message ("... on surface 264 surface 264") in words: kind of face, size,
        place and the objects it bounds."""
        import re
        tags = sorted({int(t) for t in re.findall(r"surface (\d+)", str(exc))})[:4]
        if not tags:
            return []
        owner: dict[int, list[str]] = {}
        for name, g in self.geos.items():
            try:
                for d, t in g.dimtags:
                    if d == 3:
                        owner.setdefault(int(t), []).append(name)
            except Exception:  # noqa: BLE001
                continue
        out = []
        for t in tags:
            try:
                out.append(K.describe_surface(t, owner))
            except Exception:  # noqa: BLE001
                continue
        return out

    def loose_triangle_hints(self, m, ids) -> list[str]:
        """EMerge's mesh update fails with KeyError (n1, n2, n3), the mesh nodes of a surface triangle that no tetrahedron has: a
        sheet or face that is not part of a solid (outside every solid, or an import that holds a surface). Says where it
        is and which objects lie there (the nodes are read while the simulation is still open)."""
        try:
            import numpy as np
            c = np.asarray(m.mesh.nodes, float)[:, [int(i) for i in ids]].mean(axis=1)
        except Exception:  # noqa: BLE001 - an explanation must never hide the real error
            return []
        out = [f"A surface of the mesh at {scaling.size_text(*c)} has no solid behind it: a "
               "sheet or face that sticks out of the simulation domain (EMerge can only mesh volumes)"]
        # the objects whose SURFACE passes through that point (a bounding box says little: bodies lie inside each other)
        ranked, sheets = [], []
        for name, t in (getattr(self, "tess", None) or {}).items():
            d = surface_distance(c, getattr(t, "points", None), getattr(t, "tris", None))
            bb = getattr(t, "bbox", None)
            diag = max(((bb[3] - bb[0]) ** 2 + (bb[4] - bb[1]) ** 2 + (bb[5] - bb[2]) ** 2) ** 0.5, 1e-9) if bb and len(bb) == 6 else 1e-3
            if d is not None and d <= 0.01 * diag + 1e-6:           # the display mesh of a curved face is a little off
                ranked.append((d, name))
            if getattr(t, "dim", 3) == 2:
                sheets.append(name)
        ranked.sort()
        if ranked:
            out.append("The surface of " + ", ".join(f"'{n}' ({scaling.size_text(d, digits=3)} away)" for d, n in ranked[:4])
                       + (" ..." if len(ranked) > 4 else "") + " passes through that place: the first is the body that holds "
                       "the loose surface (a sheet, a shell that is not closed, or a face left over by an import). Hide it "
                       "(Ctrl+H) and run again, or repair / delete it")
        elif sheets:
            out.append(f"No object surface passes there; the sheets of the model are: {', '.join(sorted(sheets)[:8])}")
        else:
            out.append("No object surface of the model passes there: look for a sheet or a surface body of an import (the "
                       "model tree lists them under Sheets / Non Model)")
        return out

    def check_sheets(self) -> None:
        """Sheets through conductors or ending inside solids, named in the error message when meshing or solving
        fails (they are the usual cause of an inconsistent mesh). Run only then: it builds the whole model again
        in a scratch model and intersects every sheet with every solid, which made every start slower. The
        Validation Check shows the same warnings before a run."""
        from ..model.validate import contact_notes, sheet_messages
        try:
            cond = lambda n: is_conductor(self.project.material(self.design.obj(n).material))  # noqa: E731
            pl = K.sheet_placement(self.design, self.ev, cond)
            notes = contact_notes(pl) + [("warning", m) for m in sheet_messages(self.design, pl)]
        except Exception as e:  # noqa: BLE001
            notes = []
            info(f"Sheet placement check skipped: {e}")
        self.sheet_hints = [m for _, m in notes]
        for lv, h in notes:
            (info if lv == "info" else warn)(h)

    def trim_conductors(self) -> None:
        """A dielectric completely inside a conductor that wins there (material override off) takes its volumes out
        of the conductor. EMerge puts the surface impedance on the boundary of all volumes of a metal (terminals and
        voids follow them too), which closed an air opening in a copper wall (#851). Partial overlaps stay:
        check_overlaps rejects them."""
        import gmsh
        vols = [(g, c, set(g.tags)) for _, g, c in self.overlap_vols]
        for g, cond, tags in vols:
            lost = set().union(*(t for h, c, t in vols if not c and t < tags and h._priority > g._priority))
            if not cond or not lost or lost == tags:
                continue
            g.remove_tags(lost)
            # commit_geometry has cached the boundary of the object (GeoVolume._cache_gmsh): renew it
            faces = gmsh.model.get_boundary(g.dimtags, True, False)
            g._get_boundary_cache = faces
            g._normals_cache = [gmsh.model.get_normal(t, [0, 0]) for _, t in faces]
            g._origins_cache = [gmsh.model.occ.get_center_of_mass(d, t) for d, t in faces]

    def check_overlaps(self) -> None:
        """Partial overlaps the reference tool rejects are errors: two dielectrics or two conductors of
        different materials, and without material override any two materials. One object inside the other,
        or with material override a conductor in a dielectric, is fine."""
        override = schema.material_override(self.design)
        vols = [(o, set(g.tags), c) for o, g, c in getattr(self, "overlap_vols", [])]
        bad = []
        for i, (a, ta, ca) in enumerate(vols):
            for b, tb, cb in vols[i + 1:]:
                if a.material == b.material or not ta & tb or ta <= tb or tb <= ta or (override and ca != cb):
                    continue
                bad.append(f"'{a.name}' ({a.material}) and '{b.name}' ({b.material})")
        if bad:
            raise RuntimeError("Objects of different materials partially overlap: " + "; ".join(bad) +
                               ". Resolve the overlaps in Validation Check (or subtract one object from the "
                               "other)" + ("" if override else ", or turn on Material override in the design "
                                           "settings to let metals override dielectrics"))

    # ----------------------------------------------------------------------------------------
    def plane_wave(self):
        """an Incident Plane Wave without ports makes the design a scattering problem."""
        if any(e.enabled for e in self.design.ports()):
            return None
        return next((e for e in self.design.excitations if e.kind == "Incident Plane Wave" and e.enabled), None)

    def build_auto_open(self) -> None:
        mode = self.design.settings.get("AutoOpen", "Off")
        pml_on_region = [b for b in self.design.boundaries if b.kind == "PML" and b.enabled]
        if mode == "Off" and not pml_on_region:
            return
        em = self.em
        f_low = lowest_frequency(self.design, self.setup, self.ev)
        lam = C0 / f_low
        xmin, ymin, zmin, xmax, ymax, zmax = self.probe_bbox
        if mode == "Off":
            # PML assigned manually on the faces of a region object: rebuild that region with PML layers
            self.manual_pml(pml_on_region, lam)
            return
        settings = self.design.settings
        if mode == "Auto Open - Filter":
            margin = self.ev.length(settings.get("FilterAirMargin", "12mm") or "12mm")
            kind = "Radiation"
        else:
            kind = settings.get("AutoOpenBoundary", "Auto")
            if kind == "Auto":
                # "Create Open Region" uses a radiation boundary at lambda/4 also for antennas;
                # an automatic PML put ~90% of all tetrahedra into the absorbing layers (slow solves)
                kind = "Radiation"
            if self.plane_wave() is not None:
                kind = "Radiation"   # the incident field enters through the scattered-field ABC
            pad = settings.get("AutoOpenPadding", "")
            margin = self.ev.length(pad) if pad.strip() else (lam / 4 if kind == "PML" else lam / 3)  # guidance
            if self.plane_wave() is not None and not pad.strip():
                # scattering problem: the first-order scattered-field ABC reflects less the farther out it is
                margin = lam
        W = xmax - xmin + 2 * margin
        D = ymax - ymin + 2 * margin
        H = zmax - zmin + 2 * margin
        pos = (xmin - margin, ymin - margin, zmin - margin)
        info(f"Auto open: {kind} boundary, padding {scaling.size_text(margin, digits=3)} (lambda_low = "
             f"{scaling.size_text(lam)})")
        if kind == "PML":
            # local lean PML: ~lambda/6 thick, discretized like the air (lambda/12 elements); the former
            # lambda/4 with 5 mesh layers held ~90% of all tetrahedra
            thick = float(os.environ.get("HZN_PML_THICK", "0") or 0) * lam or lam / 6
            nl = int(os.environ.get("HZN_PML_LAYERS", "0") or 0) or 2
            boxes = em.geo.pmlbox(W, D, H, position=pos, material=em.lib.AIR, thickness=thick, Nlayers=1,
                                  N_mesh_layers=nl, exponent=2.0, deltamax=8.0, sides="TBLRFA")
            for b in boxes:
                b.background()
            self.pml_geos = list(boxes[1:])      # absorbing layers: not a material loss (power balance)
            self.region_geo = boxes[0]
            self.open_kind = "PML"
        else:
            box = em.geo.Box(W, D, H, position=pos).set_material(em.lib.AIR).background()
            self.region_geo = box
            self.open_kind = "Radiation"
        # far-field and radiated-power integration surface: a box close around the model, integrated
        # with Gauss points (not over the mesh faces of the absorbing boundary), where the mesh is fine
        # and the ABC reflection is weak; on the ABC faces themselves the radiated power came out up to
        # ~10 % above the accepted power of lossless antennas (#231). A scattering problem encloses the
        # scatterers only, an antenna all model objects (ports and feeds included). The same with a PML: on
        # the faces of the air box under the PML the radiated power came out with the wrong sign and ~10 %
        # low (lossless antenna of meta benchmark run G).
        sb = np.asarray(self.scatter_bbox if self.plane_wave() is not None else self.probe_bbox, np.float64)
        gap = min(min(sb[i] - pos[i], pos[i] + (W, D, H)[i] - sb[i + 3]) for i in range(3))
        if gap > 0:
            d = min(FF_OFFSET * lam, gap / 2)
            self.ff_bounds = np.r_[sb[:3] - d, sb[3:] + d]
            self.ff_region = np.r_[pos, pos[0] + W, pos[1] + D, pos[2] + H]
            # Gauss panels of a quarter wavelength at the highest solved frequency
            self.ff_panel = C0 / max(highest_frequency(self.design, self.setup, self.ev), f_low) / 4
        self.store.write_json("auto_open.json", {"kind": kind, "padding": margin, "lambda_low": lam,
                                                 "box": [*pos, W, D, H]})

    def pml_materials(self, name: str) -> tuple:
        """The materials of an object with PML layers and of its layers: both its own. EMerge's layers take constant
        values, those at the solution frequency. An object of air keeps EMerge's air."""
        em = self.em
        material = self.design.obj(name).material
        if self.free_space(material):
            return em.lib.AIR, em.lib.AIR
        inside = self.em_material(material)
        if not inside.frequency_dependent:
            return inside, inside
        f0 = adaptive_frequencies(self.setup, self.ev)[0]
        layers = em.Material(er=complex(inside.er.scalar(f0)), ur=complex(inside.ur.scalar(f0)), name=f"{inside.name}_PML")
        return inside, layers

    def manual_pml(self, pmls: list[Assignment], lam: float) -> None:
        em = self.em
        for b in pmls:
            regions = {f.obj for f in b.faces} | set(b.objects)
            for rname in regions:
                if rname not in self.geos:
                    continue
                t = self.tess.get(rname)
                if t is None:
                    continue
                sides = ""
                for f in [f for f in b.faces if f.obj == rname] or [FaceRef(rname, i) for i in range(len(t.face_normal))]:
                    n = np.asarray(t.face_normal[f.face]) if f.face >= 0 else None
                    if n is None:
                        continue
                    c = np.asarray(t.face_center[f.face])
                    mid = (np.asarray(t.bbox[:3]) + np.asarray(t.bbox[3:])) / 2
                    if (c - mid) @ n < 0:
                        n = -n
                    ax = int(np.argmax(np.abs(n)))
                    sides += {(0, 1): "R", (0, -1): "L", (1, 1): "A", (1, -1): "F", (2, 1): "T", (2, -1): "B"}[
                        (ax, int(np.sign(n[ax])))]
                x0, y0, z0, x1, y1, z1 = t.bbox
                thick_raw = b.props.get("Thickness", "")
                thick = self.ev.length(thick_raw) if thick_raw.strip() else lam / 4
                g = self.geos.pop(rname)
                g.remove() if hasattr(g, "remove") else None
                inside, layers = self.pml_materials(rname)
                boxes = em.geo.pmlbox(x1 - x0, y1 - y0, z1 - z0, position=(x0, y0, z0), material=layers,
                                      thickness=thick, Nlayers=1,
                                      N_mesh_layers=int(self.ev.integer(b.props.get("Layers", "5") or "5")),
                                      exponent=self.ev.value(b.props.get("Exponent", "2") or "2"),
                                      deltamax=self.ev.value(b.props.get("MaxAttenuation", "8") or "8"),
                                      sides="".join(sorted(set(sides))))
                boxes[0].set_material(inside)
                for bx in boxes:
                    bx.background()
                self.pml_geos = [*getattr(self, "pml_geos", []), *boxes[1:]]
                self.geos[rname] = boxes[0]
                # far fields: the faces of the air box under the PML (not the ones left closed, e.g. a ground)
                names = {"T": "top", "B": "bottom", "L": "left", "R": "right", "F": "front", "A": "back"}
                for s in sorted(set(sides)):
                    sel = boxes[0].face(names[s])
                    self.open_faces = sel if self.open_faces is None else self.open_faces + sel
                info(f"PML on '{rname}' sides {''.join(sorted(set(sides)))}, thickness {scaling.size_text(thick, digits=3)}")

    # ----------------------------------------------------------------------------------------
    def exterior_face_tags(self) -> set[int]:
        """Face tags on the outer boundary of the meshed domain (one side only)."""
        if getattr(self, "_exterior_tags", None) is None:
            try:
                self._exterior_tags = set(self.m.mesher.domain_boundary_face_tags)
            except Exception:  # noqa: BLE001
                self._exterior_tags = set()
        return self._exterior_tags

    def metal_solids(self) -> dict:
        """The solids without a field inside, name -> (EMerge object, its faces): perfect conductors and metals with a
        surface impedance. Found once, before open_perfect_solids takes the material from some of them."""
        if not hasattr(self, "_metal_solids"):
            limit = self.m.mw.assembler.settings.mw_3d_surfimplim
            self._metal_solids = {n: (g, {int(t) for t in g.boundary().tags}) for n, g in self.geos.items()
                                  if g.dim == 3 and g.material.cond.value > limit}
        return self._metal_solids

    def solid_metal_faces(self) -> set[int]:
        """Faces of the solids without a field inside."""
        return set().union(*(faces for _, faces in self.metal_solids().values()))

    def perfect(self, g) -> bool:
        """EMerge keeps every unknown on the surface of such a solid at zero, whatever boundary lies on it."""
        return g.material.cond.value > self.m.mw.assembler.settings.mw_3d_peclim

    def one_sided_faces(self) -> set[int]:
        """Faces with a field on one side only, where a boundary carries the current of that side: the outer boundary of
        the model and the faces of solid metal with a surface impedance. A sheet that touches a perfect conductor is not
        among them, the conductor itself ends the field on its side."""
        return self.exterior_face_tags().union(*(faces for g, faces in self.metal_solids().values()
                                                 if not self.perfect(g)))

    def open_perfect_solids(self, b: Assignment, by_object: dict) -> None:
        """An impedance that was given to a perfect conductor, or to a face on one, would do nothing (see perfect): the
        solid becomes a void, its faces stay perfect where no other boundary lies on them."""
        tags = {t for n, q in by_object.items() if self.geos[n].dim == 3 for t in q}
        for n, (g, faces) in self.metal_solids().items():
            if self.perfect(g) and faces & tags:
                self.make_void(g)
                self.voided.add(n)
                info(f"Boundary '{b.name}' takes the place of the perfect conductor on the faces of '{n}'")

    def tags_by_object(self, a: Assignment) -> dict[str, list[int]]:
        """The faces of an assignment in the solver model, by the object they were selected on."""
        tags: dict[str, list[int]] = {}
        for f in a.faces:
            g = self.geos.get(f.obj)
            t = self.tess.get(f.obj)
            if g is None or t is None:
                warn(f"{a.name}: object '{f.obj}' is not part of the solve")
                continue
            own = tags.setdefault(f.obj, [])
            if f.face < 0:
                own += list(g.selection.tags) if t.dim == 2 else list(g.boundary().tags)
                continue
            if t.dim == 2 and len(t.face_area) == 1:
                own += list(g.selection.tags)
                continue
            mask = t.tri_face == f.face
            tris = t.points[t.tris[mask]]
            if len(tris) == 0:
                warn(f"{a.name}: face {f.face} of '{f.obj}' not found")
                continue
            found = facematch.match_faces(facematch.FaceSignature(tris, t.face_normal[f.face]), self.samples)
            if not found:
                warn(f"{a.name}: face {f.face} of '{f.obj}' could not be located in the solver model")
            own += found
        for oname in a.objects:
            g = self.geos.get(oname)
            if g is None:
                warn(f"{a.name}: object '{oname}' is not part of the solve")
                continue
            t = self.tess.get(oname)
            tags.setdefault(oname, []).extend(g.selection.tags if (t and t.dim == 2) else g.boundary().tags)
        return {n: [int(x) for x in q] for n, q in tags.items()}

    def selection_for(self, a: Assignment, by_object: dict | None = None):
        """FaceSelection for an assignment (faces of objects or whole sheet objects)."""
        by_object = self.tags_by_object(a) if by_object is None else by_object
        tags = sorted({t for q in by_object.values() for t in q})
        return self.em.FaceSelection(tags), tags

    def assign_boundaries(self) -> None:
        from .edge_loss import SheetConductor, SheetImpedance
        em, m = self.em, self.m
        mw = m.mw
        # Auto open region outer faces
        if self.region_geo is not None:
            if getattr(self, "open_kind", "") == "Radiation":
                sel = self.region_geo.boundary()
                self.open_bc(sel, 1)
                self.open_faces = sel
            else:
                self.open_faces = self.region_geo.boundary()
        self.sym_faces, self.sym_mult = [], {}
        periodic = []
        for b in self.design.boundaries:
            if not b.enabled:
                continue
            if b.kind in schema.UNSUPPORTED_BOUNDARIES:
                warn(f"{b.name}: {schema.UNSUPPORTED_BOUNDARIES[b.kind]} Skipped.")
                continue
            if b.kind == "PML":
                continue  # handled while building the region
            by_object = self.tags_by_object(b)
            sel, tags = self.selection_for(b, by_object)
            if not tags:
                warn(f"{b.name}: empty selection, skipped")
                continue
            p, ev = b.props, self.ev
            if b.kind in ("Finite Conductivity", "Impedance"):
                self.open_perfect_solids(b, by_object)
            if b.kind == "Symmetry":
                self.sym_faces.append(("E" if p.get("Type", "Perfect E") == "Perfect E" else "H", b.name, tags))
                self.sym_mult[b.name] = impedance_multiplier(ev, b)
            if b.kind == "Perfect E" or (b.kind == "Symmetry" and p.get("Type") == "Perfect E"):
                mw.bc.PEC(sel)
            elif b.kind == "Perfect H" or (b.kind == "Symmetry" and p.get("Type") == "Perfect H"):
                mw.bc.PMC(sel)
            elif b.kind == "Finite Conductivity":
                if p.get("UseMaterial", "True") == "True":
                    mat = self.em_material(p.get("Material", "copper"))
                else:
                    mat = em.Material(cond=ev.value(p["Conductivity"]) / scaling.scale(), ur=ev.value(p.get("Permeability", "1")),
                                      name=b.name)
                huray = schema.huray(p, ev)          # (nodule radius, surface ratio), None: Hammerstad-Jensen
                rough = ev.length(p.get("Roughness", "0") or "0") if huray is None else 0.0
                thick = ev.length(p["Thickness"]) if p.get("UseThickness") == "True" else None
                # two-sided (the default for a sheet inside the model): current and loss on both sides
                # of the sheet, each with the surface impedance. A face on the outer boundary of the model or of solid
                # metal has a field on one side only and gets the one-sided impedance: with the two-sided one a part
                # of the current flowed inside the metal (a solid trace lost 35 % too little).
                one_side = self.one_sided_faces()
                inner = [t for t in tags if t not in one_side] if p.get("TwoSided", "True") == "True" else []
                outer = sorted(set(tags) - set(inner))
                # EMerge's boundaries with the loss of the free edges of thin sheets corrected (edge_loss)
                kw = {"material": mat, "thickness": thick, "surface_roughness": rough}
                sheets = []
                if inner:
                    sheets.append(SheetConductor(em.FaceSelection(inner) if outer else sel, **kw))
                if outer:
                    sheets.append(SheetImpedance(em.FaceSelection(outer) if inner else sel, **kw))
                    if not set(outer) <= one_side:
                        sheets[-1].sides = 2          # one impedance for the current of both sides
                for bc in sheets:
                    bc.huray = huray
                    mw.bc.assign(bc)
                    bc.attach(mw, self.solid_metal_faces())
            elif b.kind == "Impedance":
                Zs = complex(ev.value(p["Resistance"]), ev.value(p["Reactance"]))
                mw.bc.SurfaceImpedance(sel, impedance_function=lambda f, Zs=Zs: Zs)
            elif b.kind == "Lumped RLC":
                w, h, _ = self.port_geometry(b, tags)
                zfun = self.lumped_impedance(b)
                mw.bc.LumpedElement(sel, impedance_function=zfun, width=w, height=h)
            elif b.kind == "Radiation":
                order = 2 if p.get("Order") == "Second order" else 1
                self.open_bc(sel, order)
                if p.get("FarFieldReference", "True") == "True":
                    self.open_faces = sel if self.open_faces is None else self.open_faces + sel
            elif b.kind in ("Primary", "Secondary"):
                periodic.append((b, tags))
            info(f"Boundary '{b.name}' ({b.kind}) on {len(tags)} face(s)")
        self.build_periodic_cell(periodic)

    def build_periodic_cell(self, assigned: list) -> None:
        """Primary / Secondary boundaries as an EMerge periodic cell: one face pair per Secondary face, the
        Floquet phase from the scan angles or the phase delays of the Secondary boundaries."""
        import gmsh
        from . import periodic as PER
        self.cell = None
        if not assigned:
            return
        primaries = {b.name: tags for b, tags in assigned if b.kind == "Primary"}
        secondaries = [(b, tags) for b, tags in assigned if b.kind == "Secondary"]

        def faces(tags):
            return [(t, np.asarray(gmsh.model.occ.getCenterOfMass(2, t)), gmsh.model.occ.getMass(2, t)) for t in tags]

        ev = self.ev
        pairs, lattice, delays, scans, linked = [], [], [], [], set()
        for b, tags in secondaries:
            p = b.props
            pname = p.get("Primary", "").strip()
            if pname not in primaries:
                raise RuntimeError(f"{b.name}: its Primary boundary '{pname}' does not exist or is disabled")
            linked.add(pname)
            f1, f2 = faces(primaries[pname]), faces(tags)
            dv = PER.lattice_vector(f1, f2)
            pairs += [([t1], [t2], dv) for t1, t2 in PER.pair_faces(f1, f2, dv, b.name)]
            lattice.append(dv)
            if p.get("PhaseMode", "Scan Angles") == "Scan Angles":
                scans.append((math.degrees(ev.angle(p.get("ScanTheta", "0deg") or "0")),
                              math.degrees(ev.angle(p.get("ScanPhi", "0deg") or "0")), b.name))
            else:
                delays.append(math.degrees(ev.angle(p.get("PhaseDelay", "0deg") or "0")))
            info(f"Periodic pair '{pname}' -> '{b.name}': {len(tags)} face(s), lattice vector "
                 f"{scaling.size_text(*dv[:3])}")
        for name in sorted(set(primaries) - linked):
            warn(f"{name}: no Secondary boundary is linked to this Primary boundary; its faces stay Perfect E")
        if not pairs:
            return
        if scans and delays:
            warn("Some Secondary boundaries use scan angles, others phase delays: the scan angles are used")
        if scans:
            theta, phi, first = scans[0]
            if any(abs(t - theta) > 1e-9 or abs(f - phi) > 1e-9 for t, f, _ in scans[1:]):
                warn(f"The Secondary boundaries have different scan angles; the angles of '{first}' are used")
            u = PER.scan_direction(theta, phi)
        else:
            f0 = adaptive_frequencies(self.setup, ev)[0]
            u, theta, phi = PER.scan_from_phases(lattice, delays, f0)
            info(f"Phase delays at {scaling.freq_text(f0)} = scan angles theta {theta:.4g} deg, phi {phi:.4g} deg "
                 "(kept for all frequencies)")
        cell = PER.make_cell(pairs)
        # the cell applies its scan angles again to its boundaries and Floquet ports whenever a port is added
        cell.scan_theta, cell.scan_phi = math.radians(theta), math.radians(phi)
        self.m.set_periodic_cell(cell)
        for bc in cell.generate_bcs():
            bc.ux, bc.uy, bc.uz = (float(x) for x in u)
            self.m.mw.bc.assign(bc)
        self.cell, self.scan = cell, (theta, phi)
        self.store.write_json("periodic.json", {"scan_theta": theta, "scan_phi": phi,
                                                "lattice": [list(map(float, d)) for d in lattice]})
        info(f"Periodic cell: {len(pairs)} face pair(s), scan angles theta {theta:.4g} deg, phi {phi:.4g} deg")

    def volume_owners(self) -> dict[int, tuple]:
        """Volume of the model -> (name, solid) whose material it has: where solids overlap (a core drawn inside its
        cladding) the one with the highest priority, in whatever order they were drawn. "": the region of Auto Open."""
        owner: dict[int, tuple] = {}
        for name, g in [*self.geos.items(), ("", self.region_geo)]:
            if getattr(g, "dim", 0) != 3:
                continue
            for t in g.tags:
                if int(t) not in owner or g._priority > owner[int(t)][1]._priority:
                    owner[int(t)] = (name, g)
        return owner

    def materials_behind(self, tags) -> list[tuple]:
        """The faces TAGS grouped by the material of the solid they bound: [(material, tags)]."""
        import gmsh
        owner = self.volume_owners()
        groups: dict[int, tuple] = {}
        for t in tags:
            behind = [owner[int(v)][1] for v in gmsh.model.getAdjacencies(2, int(t))[0] if int(v) in owner]
            mat = behind[0].material if behind else self.em.lib.AIR
            groups.setdefault(id(mat), (mat, []))[1].append(int(t))
        return list(groups.values())

    def open_bc(self, sel, order: int) -> None:
        """Radiation boundary; with an incident plane wave it is the scattered-field ABC that injects it."""
        mw, pw = self.m.mw, self.plane_wave()
        if pw is None:
            if scaling.scale() == 1:
                mw.bc.AbsorbingBoundary(sel, order=order)
                return
            # a photonic chip ends in its cladding, not in vacuum: each face absorbs with the index of its own material
            for mat, tags in self.materials_behind(sel.tags):
                bc = mw.bc.AbsorbingBoundary(self.em.FaceSelection(tags), order=order)
                bc.material, bc.material_correction = mat, True
            return
        from ..model import planewave
        ev, p = self.ev, pw.props
        k, e, origin = planewave.vectors(p, ev)
        th, ph, psi = planewave.incidence_angles(k, e)
        cs = self.em.CoordinateSystem((1, 0, 0), (0, 1, 0), (0, 0, 1), np.asarray(origin, float))
        kw = {}
        from emerge._emerge.physics.microwave.bcs.boundary_conditions import ScatteredField
        if "definition" in inspect.signature(ScatteredField).parameters:
            kw["definition"] = "EA"                     # EMerge 3 defaults to 'SPH'; the angles below are EA
        bc = mw.bc.ScatteredField(sel, cs=cs, **kw)          # cs origin = zero phase position
        bc.E0 = float(abs(ev.value(p.get("EMagnitude", "1") or "1")))
        # k = -r(theta, phi), E = cos(psi) theta^ + sin(psi) phi^  ->  EMerge elevation/azimuth angles
        bc.set_excitations(90.0 - th, ph + 180.0, psi + 180.0)
        info(f"Incident plane wave k = ({k[0]:.3g}, {k[1]:.3g}, {k[2]:.3g}), "
             f"E0 = ({e[0]:.3g}, {e[1]:.3g}, {e[2]:.3g}), zero phase at {scaling.size_text(*origin[:3])}")
        self.pw_bcs = getattr(self, "pw_bcs", []) + [bc]

    def lumped_impedance(self, b: Assignment):
        """Z(f) of a lumped RLC boundary: parallel or series R, L, C, or a Touchstone component."""
        p, ev = b.props, self.ev
        model = p.get("Model", "Parallel RLC") or "Parallel RLC"
        if model == "Touchstone":
            from ..model.touchstone import ComponentImpedance
            path = Path(p.get("TouchstoneFile", "").strip())
            if not str(path) or str(path) == ".":
                raise ValueError(f"{b.name}: no Touchstone file given")
            if not path.is_absolute() and self.project.path:
                path = Path(self.project.path).parent / path
            z = ComponentImpedance(path, p.get("TouchstoneMount", "Series"))
            info(f"{b.name}: Touchstone {path.name}, {z.f[0] / 1e9:g} to {z.f[-1] / 1e9:g} GHz")
            try:
                f0 = ev.freq(self.setup.props.get("Frequency", ""))
                if not z.f[0] <= f0 <= z.f[-1]:
                    warn(f"{b.name}: the solution frequency {f0 / 1e9:g} GHz is outside the Touchstone data")
            except Exception:  # noqa: BLE001
                pass
            self.touchstone_elements.append((b.name, z))
            return z
        R = ev.value(p["Resistance"]) if p.get("UseResistance") == "True" else None
        L = ev.value(p["Inductance"]) if p.get("UseInductance") == "True" else None
        C = ev.value(p["Capacitance"]) if p.get("UseCapacitance") == "True" else None
        if model == "Series RLC":
            def zfun(f, R=R, L=L, C=C):
                w_ = 2 * np.pi * f
                z = 0j
                if R:
                    z += R
                if L:
                    z += 1j * w_ * L
                if C:
                    z += 1 / (1j * w_ * C)
                return z if z != 0 else 1e-6
            return zfun

        def zfun(f, R=R, L=L, C=C):
            # parallel RLC as in the reference tool
            w_ = 2 * np.pi * f
            y = 0j
            if R:
                y += 1 / R
            if L:
                y += 1 / (1j * w_ * L)
            if C:
                y += 1j * w_ * C
            return 1 / y if y != 0 else 1e12
        return zfun

    def port_geometry(self, a: Assignment, tags: list[int]):
        """width, height, direction of a lumped port/element from its integration line or bounding box."""
        import gmsh
        ev = self.ev
        line = a.props.get("IntegrationLine", "").strip()
        lo = np.full(3, np.inf)
        hi = np.full(3, -np.inf)
        area = 0.0
        for t in tags:
            b = gmsh.model.getBoundingBox(2, t)
            lo = np.minimum(lo, b[:3])
            hi = np.maximum(hi, b[3:])
            area += gmsh.model.occ.getMass(2, t)
        if line:
            from ..model.objframe import global_points
            pts = global_points(self.design, a, "IntegrationLine", ev)    # follows its moved object
            v = np.asarray(pts[1]) - np.asarray(pts[0])
            h = float(np.linalg.norm(v))
            d = v / h
            w = area / h if h > 0 else 0
            return w, h, tuple(d)
        ext = hi - lo
        order = np.argsort(ext)          # smallest extent = normal of a planar sheet
        # gmsh pads the bounding box of a flat face by its tolerance (about 1e-7 m), so the normal of a sheet
        # has a tiny but nonzero extent: count anything below 0.1 % of the sheet size as flat
        dims = [i for i in order if ext[i] > 1e-3 * max(ext.max(), 1e-30)]
        if len(dims) < 2:
            raise RuntimeError(f"{a.name}: cannot derive port size; please define an integration line")
        hdir, wdir = dims[0], dims[1]
        d = np.zeros(3)
        d[hdir] = 1.0
        h = float(ext[hdir])
        return area / h, h, tuple(d)

    def port_multiplier(self, e: Assignment, tags: list[int]) -> float:
        """Impedance of the port e (faces tags) in the full structure over that of its part in the model: the product of
        the impedance multipliers of the symmetry planes that cut it, 1 without one."""
        mult, p = 1.0, e.props
        # line models (xsection.py) count the half themselves; a wave impedance is that of the full structure already
        own = p.get("CurrentLoop") or (e.kind == "Wave Port" and p.get("Renormalize") != "True" and
                                       (p.get("ImpedanceDefinition") == "Zwave" or scaling.scale() != 1))
        for kind, name, _ in cutting_planes(tags, getattr(self, "sym_faces", [])):
            m = self.sym_mult.get(name, 1.0)
            mult *= m
            usual = 2.0 if kind == "E" else 0.5
            if m == 1.0 and not own:
                warn(f"Port '{e.name}' is cut by the symmetry plane '{name}' with the impedance multiplier 1: its "
                     f"impedance is that of the part in the model. Set the multiplier to {usual:g} (Perfect {kind}) to "
                     "give all port impedances for the full structure")
            elif (m > 1.0) != (usual > 1.0) and m != 1.0:
                warn(f"Symmetry plane '{name}': the impedance multiplier {m:g} is unusual for Perfect {kind} "
                     f"(one plane: {usual:g})")
        if mult != 1.0:
            info(f"Port '{e.name}': cut by a symmetry plane, impedance of the full structure = {mult:g} x that of the "
                 "part in the model")
        return mult

    def lumped_port_parasitics(self, a: Assignment, w: float, h: float, tags: list[int], d=(0, 0, 1),
                               mult: float = 1.0) -> dict:
        """{"port_l": H, "port_c": F} removed from the S-parameters of a lumped port (De-embed port parasitics:
        Port simulation of the line it feeds, or Manual values), {} with None. With the port simulation and a
        de-embed distance also {"line": {"d": m, "freq", "zo", "eeff", ...}}: that length of the line goes too."""
        p, ev = a.props, self.ev
        mode = p.get("PortParasitics", "None")
        if mode == "Manual":
            # given for the whole port; removed from the part of it a symmetry plane leaves in the model
            out = {"port_l": float(ev.value(p.get("PortInductance") or "0")) / mult,
                   "port_c": float(ev.value(p.get("PortCapacitance") or "0")) * mult}
        elif mode == "Port simulation":
            out = self.simulate_port(a, w, h, tags, d)
            if out and mult != 1.0:         # of the whole port, as the manual values
                line = out["line"]
                out = {"port_l": out["port_l"] / mult, "port_c": out["port_c"] * mult,
                       "line": {**line, **{k: [z / mult for z in line[k]] for k in ("zo", "zo_im") if k in line}}}
            if not out:
                return {}
        else:
            return {}
        info(f"{a.name}: de-embedding the port, series L = {out['port_l'] * 1e9:.4g} nH, "
             f"shunt C = {out['port_c'] * 1e12:.4g} pF removed from the S-parameters")
        line = out.pop("line", None)
        dist = float(ev.length(p.get("DeembedDistance") or "0")) if mode == "Port simulation" else 0.0
        if dist and line:
            out["line"] = dict(line, d=dist)
            info(f"{a.name}: {dist * 1e3:.4g} mm of the line also removed (reference plane moved "
                 f"{'into' if dist > 0 else 'out of'} the line, Zo {np.mean(line['zo']):.4g} ohm, "
                 f"eps_eff {np.mean(line['eeff']):.4g})")
        return out

    def simulate_port(self, a: Assignment, w: float, h: float, tags: list[int], d=(0, 0, 1)) -> dict:
        """Port simulation (port_parasitics): series L and shunt C of the lumped port a from two short solves of
        the line it feeds. {} with a warning when the port does not feed a line."""
        import gmsh
        from . import port_parasitics as PP
        if a.faces or not a.objects:
            warn(f"{a.name}: the port simulation needs the port as a sheet object; the port is not de-embedded")
            return {}
        boxes = np.array([gmsh.model.getBoundingBox(2, t) for t in tags], float)
        pbox = np.r_[boxes[:, :3].min(axis=0), boxes[:, 3:].max(axis=0)]
        c = np.mean([gmsh.model.occ.getCenterOfMass(2, t) for t in tags], axis=0)
        lo, hi = gmsh.model.getParametrizationBounds(2, tags[0])
        nrm = np.asarray(gmsh.model.getNormal(tags[0], [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2]), float)[:3]
        nrm = nrm / (np.linalg.norm(nrm) or 1.0)
        # the line of a port cut by symmetry planes is cut by them, too; its size is that of the whole port
        planes = [(kind, n, c0, self.sym_mult.get(name, 1.0))
                  for kind, name, (n, c0) in cutting_planes(tags, getattr(self, "sym_faces", []))]
        if any(np.abs(n).max() < 0.999 for _, n, _, _ in planes) or planes and np.abs(nrm).max() < 0.999:
            warn(f"{a.name}: the port simulation of a port cut by a symmetry plane needs a plane and a line parallel to "
                 "the axes; the port is not de-embedded")
            return {}
        up = np.asarray(d, float) / (np.linalg.norm(d) or 1.0)
        along = [abs(float(n @ up)) > 0.7 for _, n, _, _ in planes]
        size = max(w * 2 ** along.count(False), h * 2 ** along.count(True))
        tol = 1e-4 * size
        names = {o.name: o for o in self.design.live_objects() if o.model}
        objects = {nm: t.bbox for nm, t in self.tess.items() if nm in names and t is not None
                   and names[nm].history[0].kind != "CreateRegion"}
        conductors = set()
        for nm, o in names.items():
            try:
                if self.project.material(o.material).pec:
                    conductors.add(nm)
            except Exception:  # noqa: BLE001
                pass
        for b in self.design.boundaries:
            if b.enabled and b.kind in PP.CONDUCTOR_BOUNDARIES:
                conductors |= set(b.objects)
        side = PP.line_side(pbox, nrm, objects, conductors - set(a.objects), tol)
        if not side:
            warn(f"{a.name}: the port simulation needs a port at the end of a line (the conductors at the port go "
                 "on to one side); the port is not de-embedded")
            return {}
        nrm = side * nrm
        l1, l2 = PP.line_lengths(size)
        keep = PP.line_objects(c, nrm, size, l2, objects, set(a.objects))
        f_lo, f_hi = lowest_frequency(self.design, self.setup, self.ev), highest_frequency(self.design, self.setup,
                                                                                            self.ev)
        sig = PP.signal_objects(pbox, d, objects, conductors - set(a.objects), tol)
        across = np.cross(nrm, np.asarray(d, float))
        lines = [PP.aux_project(self.project, self.design, a, c, nrm, size, objects, keep, L, f_lo, f_hi,
                                signal=tuple(sig), across=(across, w / 2), planes=planes) for L in (l1, l2)]
        emit("progress", value=4, text=f"Port simulation of {a.name}")
        info(f"{a.name}: port simulation, lines of {l1 * 1e3:.4g} and {l2 * 1e3:.4g} mm with "
             f"{', '.join(keep) or 'no objects'}")
        try:
            # equal ports elsewhere or turned the other way (both ends of a line) share one port simulation
            key = "\n".join(PP.signature(q, c, nrm, d, size) for q in lines)
            r = PP.simulate(lines[0], lines[1], l1, l2, Path(self.out) / "port_simulation", key)
        except Exception as ex:  # noqa: BLE001
            warn(f"{a.name}: {ex}; the port is not de-embedded")
            return {}
        info(f"{a.name}: port simulation{' (from the cache)' if r.get('cached') else ''}: fit rms {r['rms']:.3g}, "
             f"line Zo {np.mean(r['zo']):.4g} ohm, eps_eff {np.mean(r['eeff']):.4g}")
        if r["rms"] > 0.05:
            warn(f"{a.name}: the port simulation fits poorly (rms {r['rms']:.2g}); check the de-embedded "
                 "S-parameters")
        return {"port_l": r["port_l"], "port_c": r["port_c"],
                "line": {k: r[k] for k in ("freq", "zo", "eeff", "zo_im", "eeff_im") if k in r}}

    def check_lumped_port_inside(self, a: Assignment, tags: list[int]) -> None:
        """A lumped port is a sheet inside the solved region, with field on both sides: on the outer boundary of
        the model it feeds only one side and its S-parameters are wrong, so the solve stops before meshing."""
        on = sorted({int(t) for t in tags} & self.exterior_face_tags())
        if on:
            raise RuntimeError(f"Lumped port '{a.name}' lies on the outer boundary of the solved region. A lumped "
                               "port must be inside the model, with the solved region on both sides of its sheet: "
                               "extend the air region (or the padding of the region) beyond the port, or use a "
                               "wave port on the outer boundary")

    def lumped_voltage_line(self, a: Assignment, tags: list[int]):
        """The voltage line of a lumped port: its Integration Line. Without one (or with one away from the sheet)
        None, and EMerge takes a line from the sheet's lowest node, along the edge of the sheet."""
        import gmsh
        from emerge._emerge.coord import Line
        from ..model.objframe import global_points
        if not a.props.get("IntegrationLine", "").strip():
            return None
        pts = global_points(self.design, a, "IntegrationLine", self.ev)
        boxes = np.array([gmsh.model.getBoundingBox(2, t) for t in tags])
        if not line_on_sheet(pts[0], pts[1], boxes[:, :3].min(axis=0), boxes[:, 3:].max(axis=0)):
            warn(f"{a.name}: the Integration Line does not cross the port sheet; the port voltage is taken along "
                 "the edge of the sheet")
            return None
        return Line.from_points(np.asarray(pts[0], float), np.asarray(pts[1], float), 21)

    def wave_voltage_line(self, e: Assignment, tags: list[int], nmodes: int = 1):
        """The voltage line of a wave port in a modal solution: its Integration Line, else, with more than two
        conductors on the port face, the shortest line from the narrowest conductor (the signal) to the largest
        one (the reference, as in a terminal solution). With two conductors None: EMerge takes the shortest line
        between them."""
        from emerge._emerge.coord import Line
        from ..model.objframe import global_points
        from .terminals import port_conductors, voltage_line
        manual = bool(e.props.get("IntegrationLine", "").strip())
        if self._cond_faces is None:
            self._cond_faces = self.terminal_conductor_faces()
        groups = port_conductors(list(tags), self._cond_faces - {int(t) for t in tags})
        if len(groups) > 2 and nmodes == 1:
            # e.g. the top grounds of a grounded coplanar line, connected to the ground plane by vias only away
            # from the port: in the 2D mode of the port face they are separate conductors at their own potential
            warn(f"Wave port '{e.name}': {len(groups)} separate conductors on the port face. Grounds that are "
                 "connected only away from the port (vias) float in the port mode, so the mode is not that of the "
                 "line and its impedance depends on the voltage line. Connect them at the port: let the port face "
                 "end on the side walls (perfect conductor) that join the top grounds to the ground plane")
        if manual:
            pts = global_points(self.design, e, "IntegrationLine", self.ev)    # follows its moved object
            a, b = np.asarray(pts[0], float), np.asarray(pts[1], float)
            info(f"Wave port '{e.name}': voltage line {self._fmt_line(a, b)} (Integration Line)")
            return Line.from_points(a, b, 101)
        if len(groups) < 3:
            return None
        sig = int(np.argmin([g["length"] for g in groups]))
        ref = int(np.argmax([g["length"] for g in groups]))
        a, b = voltage_line(groups[sig]["points"], groups[ref]["points"])
        info(f"Wave port '{e.name}': {len(groups)} conductors on the port face, voltage line from the narrowest to "
             f"the largest one {self._fmt_line(a, b)}; set the Integration Line of the port to choose another")
        return Line.from_points(a, b, 101)

    def port_dielectrics(self, tags: list[int]) -> set[str]:
        """The materials on a port face that are no conductors. With two or more, the modes have both E_z and H_z."""
        import gmsh
        owner = {t: self.design.obj(n).material for t, (n, _) in self.volume_owners().items() if self.design.has_obj(n)}
        filling = set()
        for t in tags:
            for v in gmsh.model.getAdjacencies(2, int(t))[0]:
                name = owner.get(int(v), "")        # "": the region of Auto Open (vacuum)
                try:
                    mat = self.project.material(name) if name else None
                    if mat is not None and is_conductor(mat):
                        continue
                    filling.add("free space" if mat is None or mat.name in ("vacuum", "air") else mat.name)
                except Exception:  # noqa: BLE001
                    filling.add(name)
        return filling

    def mode_lines(self, e: Assignment, num: int, nmodes: int, zdef: str) -> None:
        """The Integration Lines of modes 2, 3, ... of a wave port (MODE_LINES): EMerge integrates every mode
        along the line of mode 1, so the line impedance of these modes is taken here along their own line
        (_mode_z0)."""
        from ..model.objframe import global_points, mode_line_key
        for k in range(2, nmodes + 1):
            if not e.props.get(mode_line_key(k), "").strip():
                continue
            pts = global_points(self.design, e, mode_line_key(k), self.ev)
            a, b = np.asarray(pts[0], float), np.asarray(pts[1], float)
            MODE_LINES[(int(num), k)] = (a, b)
            info(f"Wave port '{e.name}': voltage line of mode {k} {self._fmt_line(a, b)} (Integration Line)")
            if zdef != "PV":
                warn(f"Wave port '{e.name}': the Integration Line of mode {k} sets Zo with the impedance "
                     "definition Zpv only; with Zpi or Zvi the mode keeps the impedance of the solver")

    @staticmethod
    def _fmt_line(a, b) -> str:
        return "(" + ", ".join(f"{v * 1e3:.4g}" for v in a) + ") -> (" + ", ".join(f"{v * 1e3:.4g}" for v in b) + ") mm"

    def assign_excitations(self) -> None:
        em, mw = self.em, self.m.mw
        ev = self.ev
        self.port_map = []
        self._cond_faces = None
        global TERMINALS, DEEMBED, MULTI_TERMINAL_PORTS
        TERMINALS, DEEMBED, MULTI_TERMINAL_PORTS = None, {}, False
        BETA.clear()            # records of an earlier solve in the same process (tests, tuning)
        PORT_RECORDS.clear()
        PORT_MEDIUM.clear()
        ZWAVE_PORTS.clear()
        HYBRID_PORTS.clear()
        MODE_LINES.clear()
        PORT_MULT.clear()
        term = None
        if self.design.settings.get("SolutionType") == "Terminal" and self.plane_wave() is None:
            from .terminals import Terminals
            term = Terminals()
            cond_faces = self.terminal_conductor_faces()
        for e in self.design.ports():
            sel, tags = self.selection_for(e)
            if not tags:
                raise RuntimeError(f"Port '{e.name}' has no faces in the solver model")
            p = e.props
            num = ev.integer(p["PortNumber"])
            zmult = self.port_multiplier(e, tags) if e.kind in ("Wave Port", "Lumped Port") else 1.0
            if zmult != 1.0:
                PORT_MULT[int(num)] = zmult
            cut = {"zmult": zmult} if zmult != 1.0 else {}
            if e.kind == "Wave Port":
                self.back_port_with_void(e.name, tags)
                mt = p.get("ModeType", "Auto")
                nmodes = max(1, ev.integer(p.get("NumberOfModes", "1")))
                if term is not None:
                    tp = self.wave_port_terminals(e, tags, cond_faces)
                    if nmodes != len(tp["terminals"]):
                        info(f"Port '{e.name}': {len(tp['terminals'])} terminal(s), solving "
                             f"{len(tp['terminals'])} mode(s)")
                    nmodes = len(tp["terminals"])
                zname = p.get("ImpedanceDefinition", "Zpv")
                if zname == "Zwave" and term is not None:
                    warn(f"Wave port '{e.name}': Zwave is no terminal impedance; the terminals use Zpi")
                elif zname == "Zwave":
                    ZWAVE_PORTS.add(int(num))       # Zo = wave impedance of the mode (wave_impedance)
                # the solver does not know Zwave: it computes Zpi (no line needed), replaced in the records
                zdef = {"Zpv": "PV", "Zpi": "PI", "Zvi": "VI", "Zwave": "PI"}[zname]
                if term is None and scaling.scale() != 1 and len(self.port_dielectrics(tags)) > 1:
                    # also with metal on the face (a heater above the core): the light is not the wave between two metals
                    HYBRID_PORTS.add(int(num))
                    if zname == "Zpv" and not p.get("IntegrationLine", "").strip():
                        ZWAVE_PORTS.add(int(num))       # no voltage: Zo = E_t / H_t
                    info(f"Wave port '{e.name}': dielectric waveguide, its modes and all other light are absorbed")
                if nmodes > 1:
                    # several modes: every mode is absorbed with its own propagation constant (TE10 and TE01
                    # of a waveguide, even and odd mode of coupled lines), modes solved at every frequency
                    if term is not None:
                        # without the end faces of the conductors: the port block couples all port unknowns,
                        # and those of a face inside metal would have nothing else (singular matrix)
                        sel = em.FaceSelection(self.faces_off_metal(tags))
                        MULTI_TERMINAL_PORTS = True
                    port = mw.bc.WavePort(sel, num, number_of_modes=nmodes,
                                          modetype=None if mt == "Auto" else mt,
                                          impedance_definition=zdef, absorb_rest=int(num) in HYBRID_PORTS)
                elif int(num) in HYBRID_PORTS:
                    # an optical waveguide: E_z and H_z of its modes are not small, so one coefficient for the whole
                    # face (ModalPort) reflects and loses a part of the power (20 % for a silicon strip). The port
                    # with the full mode profile absorbs the mode exactly, and all other light (from a bend or a
                    # splitter) like an open wall
                    port = mw.bc.WavePort(sel, num, number_of_modes=1, modetype=None if mt == "Auto" else mt,
                                          impedance_definition=zdef, absorb_rest=True)
                else:
                    port = mw.bc.ModalPort(sel, num, modetype=None if mt == "Auto" else mt,
                                           number_of_modes=nmodes,
                                           impedance_definition=zdef)
                if term is None:
                    line = self.wave_voltage_line(e, tags, nmodes)
                    if line is not None:
                        port.voltage_integration_line.append(line)
                    if p.get("CurrentLoop"):        # line models (xsection.py): the path of the current integral of Zpi
                        port.current_integration_line.append(current_path(ev.points(p["CurrentLoop"])))
                    if p.get("EffectiveIndex"):     # ... and the effective index beta/k0 to look for
                        port.target_neff = float(p["EffectiveIndex"])
                    self.mode_lines(e, num, nmodes, zdef)
                    if zdef == "PV":     # the converged port impedance of these modes along their own lines
                        port.zo_mode_lines = {k: ab for (n_, k), ab in MODE_LINES.items() if n_ == int(num)}
                else:
                    # the converged voltages of the modes along the terminal lines (terminals.Terminals._blocks)
                    port.zo_terminal_lines = [(np.asarray(a, float), np.asarray(b, float)) for a, b in tp["lines"]]
            elif e.kind == "Lumped Port":
                self.check_lumped_port_inside(e, tags)
                w, h, d = self.port_geometry(e, tags)
                zl = lumped_impedance(ev, p)
                # the sheet of the FEM model is resistive (Re Z); a complex Z is the reference the S-parameters
                # are referred to afterwards (power waves), like the renormalization of a wave port
                # (of a port cut by a symmetry plane, the part in the model has its part of the impedance)
                port = mw.bc.LumpedPort(sel, num, width=w, height=h, direction=d, Z0=float(np.real(zl)) / zmult)
                line = self.lumped_voltage_line(e, tags)
                if line is not None:
                    port.voltage_integration_line.append(line)
                info(f"Lumped port {num}: width {w * 1e3:.4g} mm, height {h * 1e3:.4g} mm, direction {d}")
                parasitics = self.lumped_port_parasitics(e, w, h, tags, d, zmult)
            else:  # Floquet
                port = self.floquet_port(e, sel, tags, num)
            if term is not None:
                if e.kind == "Wave Port":
                    tp["bc"] = port
                    term.ports.append(dict(tp, **cut))
                elif e.kind == "Lumped Port":
                    z = lumped_impedance(ev, p)
                    term.ports.append({"name": e.name, "number": num, "kind": "lumped", "z0": float(np.real(z)),
                                       "terminals": [e.name], "zref": [z], **parasitics, **cut})
                else:
                    raise RuntimeError(f"Port '{e.name}': {e.kind}s are not available in a terminal solution")
                if e.kind == "Wave Port" and p.get("Deembed") == "True":
                    DEEMBED[num] = ev.length(p["DeembedDistance"])
            modes = nmodes if e.kind == "Wave Port" else len(getattr(port, "port_modes", None) or [1])
            renorm, renorm_ohm = None, None
            if p.get("Renormalize") == "True" and e.kind == "Wave Port":
                renorm, renorm_ohm = p.get("RenormImpedance"), ohm_json(reference_impedance(ev, p["RenormImpedance"]))
            elif e.kind == "Lumped Port" and np.imag(lumped_impedance(ev, p)):
                renorm, renorm_ohm = p.get("Impedance"), ohm_json(lumped_impedance(ev, p))
            self.port_map.append({"name": e.name, "number": num, "kind": e.kind, "modes": modes,
                                  "mode_names": (FLOQUET_MODES + [f"Mode{i}" for i in range(3, modes + 1)])[:modes]
                                  if e.kind == "Floquet Port" else None,
                                  "renorm": renorm, "renorm_ohm": renorm_ohm,
                                  "deembed": ev.length(p["DeembedDistance"]) if p.get("Deembed") == "True" else 0.0,
                                  **(parasitics if e.kind == "Lumped Port" else {}), **cut})
            info(f"Excitation '{e.name}' ({e.kind}) port {num} on {len(tags)} face(s)")
        pw = self.plane_wave()
        if pw is not None:
            self.port_map = [{"name": pw.name, "number": 1, "kind": pw.kind, "renorm": None,
                              "renorm_ohm": None, "deembed": 0.0}]
            if not getattr(self, "pw_bcs", None):
                raise RuntimeError(f"{pw.name}: an incident plane wave needs an open region "
                                   "(Auto Open or a Radiation boundary)")
            others = [e.name for e in self.design.excitations if e.kind == "Incident Plane Wave" and e.enabled][1:]
            if others:
                warn(f"Only the first incident plane wave is solved; ignored: {', '.join(others)}")
            info(f"Excitation '{pw.name}' (incident plane wave, scattered-field formulation)")
        elif any(e.kind == "Incident Plane Wave" and e.enabled for e in self.design.excitations):
            warn("Incident plane waves are ignored while ports are present")
        if term is not None and term.ports:
            term.ports.sort(key=lambda q: q["number"])
            TERMINALS = term
            names = ", ".join(f"{i + 1}: {n}" for i, n in enumerate(term.names))
            info(f"Terminal solution: {len(term.names)} terminal(s) ({names})")
            self.store.write_json("terminals.json", term.info())
        else:
            (self.store.folder / "terminals.json").unlink(missing_ok=True)
        self.write_port_map()

    def write_port_map(self) -> None:
        self.store.write_json("ports.json", self.port_map)
        # a port with several terminals: the fields are stored per terminal (1 W incident on the terminal, the
        # other terminals terminated in their reference impedances), so Edit Sources can drive a differential
        # pair; otherwise per port
        self.field_map = self.port_map
        if TERMINALS is not None and any(len(q["terminals"]) > 1 for q in TERMINALS.ports):
            self.field_map = [{"name": n, "number": i + 1, "kind": "Terminal"} for i, n in enumerate(TERMINALS.names)]
            self.store.write_json("field_sources.json", self.field_map)
        elif any(int(q.get("modes") or 1) > 1 for q in self.port_map):
            self.field_map = mode_field_map(self.port_map)
            self.store.write_json("field_sources.json", self.field_map)
        else:
            (self.store.folder / "field_sources.json").unlink(missing_ok=True)

    def terminal_conductor_faces(self) -> set[int]:
        """Faces of the solver model that are conductors for the terminals: Perfect E and finite
        conductivity boundaries, the surface of conductor solids, and outer faces without another boundary
        (the default outer boundary is a perfect conductor)."""
        import gmsh
        mw = self.m.mw
        cond = {int(t) for b in mw.bc.get_conductors() for t in b.tags}
        other = {int(t) for b in mw.bc.boundary_conditions for t in b.tags} - cond
        for obj in self.design.live_objects():
            g = self.geos.get(obj.name)
            if g is None or not obj.model:
                continue
            try:
                mat = self.project.material(obj.material)
            except Exception:  # noqa: BLE001
                continue
            if getattr(g, "dim", 0) == 3 and is_conductor(mat):
                cond |= {int(t) for t in g.boundary().tags}
        for _, f in gmsh.model.getEntities(2):
            up, _ = gmsh.model.getAdjacencies(2, f)
            if len(up) == 1 and f not in other:
                cond.add(int(f))
        return cond

    def conductor_name(self, curves: list[int], cond_faces: set[int]) -> str:
        """Name of a conductor touching the port face: a conductor object, else a Perfect E / finite
        conductivity boundary, else the outer boundary."""
        import gmsh
        faces = set()
        for c in curves:
            up, _ = gmsh.model.getAdjacencies(1, c)
            faces |= {int(s) for s in up} & cond_faces
        objs, bnds = [], []
        for obj in self.design.live_objects():
            g = self.geos.get(obj.name)
            if g is None or not obj.model or obj.history[0].kind == "CreateRegion":
                continue
            try:
                ftags = set(g.boundary().tags) if getattr(g, "dim", 0) == 3 else set(g.tags)
            except Exception:  # noqa: BLE001
                continue
            mat = self.project.material(obj.material) if getattr(g, "dim", 0) == 3 else None
            if ftags & faces and (mat is None or is_conductor(mat)):
                objs.append(obj.name)
        for b in self.design.boundaries:
            if b.enabled and b.kind in ("Perfect E", "Finite Conductivity"):
                try:
                    _, tags = self.selection_for(b)
                except Exception:  # noqa: BLE001
                    continue
                if set(int(t) for t in tags) & faces:
                    bnds.append(b.name)
        return (objs or bnds or ["Outer"])[0]

    def wave_port_terminals(self, e: Assignment, tags: list[int], cond_faces: set[int]) -> dict:
        """Terminals of a wave port: one per signal conductor on its face, the reference conductor is the
        one named in ReferenceConductor or else the largest one."""
        from .terminals import port_conductors, voltage_line
        cond_faces = cond_faces - {int(t) for t in tags}
        groups = port_conductors(list(tags), cond_faces)
        if len(groups) < 2:
            raise RuntimeError(f"Port '{e.name}': a terminal solution needs at least two conductors on the port "
                               f"face (found {len(groups)}); check the conductors and boundaries touching it")
        for g in groups:
            g["name"] = self.conductor_name(g["curves"], cond_faces)
        want = e.props.get("ReferenceConductor", "").strip()
        named = [i for i, g in enumerate(groups) if want and g["name"] == want]
        if want and not named:
            warn(f"Port '{e.name}': reference conductor '{want}' does not touch the port face; using the largest")
        ref = named[0] if named else int(np.argmax([g["length"] for g in groups]))
        sig = [g for i, g in enumerate(groups) if i != ref]
        seen: dict[str, int] = {}
        names = []
        for g in sig:
            seen[g["name"]] = seen.get(g["name"], 0) + 1
            names.append(f"{e.name}_{g['name']}" + (f"_{seen[g['name']]}" if seen[g["name"]] > 1 else ""))
        p = e.props
        zr = reference_impedance(self.ev, p.get("RenormImpedance", "50ohm") or "50ohm") \
            if p.get("Renormalize") == "True" else 50.0
        lines = [voltage_line(g["points"], groups[ref]["points"]) for g in sig]
        info(f"Port '{e.name}': reference conductor '{groups[ref]['name']}', terminals " + ", ".join(names))
        return {"name": e.name, "number": self.ev.integer(p["PortNumber"]), "kind": "wave", "terminals": names,
                "lines": lines, "reference": groups[ref]["name"], "zref": [zr] * len(sig)}

    def faces_off_metal(self, tags: list[int]) -> list[int]:
        """The faces of tags without those that only touch PEC solids (the end face of a conductor that ends
        on a port face)."""
        import gmsh
        metal = set()
        for name, g in self.geos.items():
            if g.dim == 3 and self.design.has_obj(name) and self.project.material(self.design.obj(name).material).pec:
                metal |= {int(v) for v in g.tags}
        keep = []
        for t in tags:
            vols = {int(v) for v in gmsh.model.getAdjacencies(2, t)[0]}
            if not vols or not vols <= metal:
                keep.append(t)
        return keep or list(tags)

    def floquet_port(self, e: Assignment, sel, tags: list[int], num: int):
        """Floquet port of the periodic cell: the plane waves TE00 (s polarization) and, with two modes, TM00
        (p polarization) in the scan direction of the cell; more modes add the grating modes (m, n), TE and TM,
        ordered by their cutoff at the highest frequency. Every mode is absorbed with its own propagation
        constant, also at oblique incidence. The port face has to be normal to z."""
        import gmsh
        from . import periodic as PER
        if self.cell is None:
            raise RuntimeError(f"Floquet port '{e.name}' needs a periodic cell: assign Primary / Secondary "
                               "boundary pairs to the side faces")
        normals = [np.asarray(gmsh.model.getNormal(t, [0.5, 0.5])) for t in tags]
        if any(abs(n[2]) < 1 - 1e-6 for n in normals):
            raise RuntimeError(f"Floquet port '{e.name}': the port face has to be normal to the z axis (the scan "
                               "angles are measured from z)")
        p, ev = e.props, self.ev
        n = max(1, ev.integer(p.get("NumberOfModes", "2") or "2"))
        behind = float(np.real(self.materials_behind(tags)[0][0].er.scalar(adaptive_frequencies(self.setup, ev)[0])))
        er = ev.value(p["Permittivity"]) if p.get("Permittivity", "").strip() else behind
        if abs(er - behind) > 0.02 * behind:
            warn(f"Floquet port '{e.name}': the material behind it has the permittivity {behind:.4g}, its Medium permittivity is "
                 f"{er:.4g}. The port reflects a part of the waves. Leave the field empty to use that of the material")
        port = self.m.mw.bc.floquet_port(sel, num, number_of_modes=n, er=er)
        port.lattice = PER.lattice(self.cell)
        if port.lattice is None:
            if n > 2:
                raise RuntimeError(f"Floquet port '{e.name}': the grating modes (more than two) need a cell that repeats in two "
                                   "directions, a Primary / Secondary pair for each")
            return port
        f, r = highest_frequency(self.design, self.setup, ev), range(-9, 10)
        orders = [(a, b) for a in r for b in r if port.order_direction(f, a, b) is not None]
        if 2 * len(orders) > max(n, 2):
            warn(f"Floquet port '{e.name}': waves leave the cell in {len(orders)} directions at {scaling.freq_text(f)}, the orders "
                 f"{', '.join(map(str, orders[:9]))}. Set Number of modes to {2 * len(orders)} (two per order); the port "
                 "reflects a part of the orders that it does not have")
        return port

    def back_port_with_void(self, port: str, tags: list[int]) -> None:
        """A wave port on a face of a PEC solid (e.g. the bottom of a coax bore in a metal body) has the
        metal on one side. EMerge zeroes every field DoF of a PEC volume, the port face included, and its
        mode solver takes the port material from the metal side: no modes ("k=-2 must be greater than
        0"). Such a solid is made a void instead (EMerge's VoidAttribute: no field inside, PEC on its
        boundary), which is the same metal for the solve and backs the port as in the reference tool."""
        import gmsh
        for name, g in self.geos.items():
            if g.dim != 3 or name in self.voided or not self.design.has_obj(name) \
                    or not self.project.material(self.design.obj(name).material).pec:
                continue
            vt = set(g.tags)
            if any(vt & {int(v) for v in gmsh.model.getAdjacencies(2, t)[0]} for t in tags):
                self.make_void(g)
                self.voided.add(name)
                info(f"Port '{port}' lies on the metal of '{name}': '{name}' is a void backing the port")

    def make_void(self, g) -> None:
        """A perfect conductor as a void: the same metal for the solve, but a port or a boundary may lie on it."""
        g.set_material(self.em.lib.AIR)
        g.properties += self.em.VoidAttribute()
        # EMerge turns the attribute into these conditions when the geometry is committed; that has happened already,
        # the faces of ports and boundaries are only known in the committed model
        self.m.mw.bc.no_overwrite().Void(g)
        self.m.mw.bc.no_overwrite().PEC(g.boundary())

    def assign_mesh_ops(self) -> None:
        mesher = self.m.mesher
        for op in self.design.mesh_ops:
            if not op.enabled:
                continue
            p = op.props
            size = self.ev.length(p.get("MaxLength") or p.get("SurfaceTriangleLength", "1"))
            restrict = p.get("RestrictElements") == "True"
            nmax = max(1, int(float(p.get("MaxElements", "1000") or 1000)))
            if op.kind == "Length Based Inside Selection":
                applied = 0
                for o in op.objects + [f.obj for f in op.faces]:
                    g = self.geos.get(o)
                    t = self.tess.get(o)
                    if g is None:
                        warn(f"{op.name}: object '{o}' is not part of the solve")
                        continue
                    applied += 1
                    s_o = size
                    if restrict and t is not None:
                        # regular tetrahedron volume ~ s^3/8.5: enlarge s so that at most nmax elements fit
                        vol = float(np.prod(np.ptp(np.asarray(t.points), axis=0)))
                        s_o = max(size, (8.5 * vol / nmax) ** (1 / 3))
                    mesher.set_domain_size(g, s_o)
                if not applied:
                    warn(f"{op.name}: none of its objects is part of the solve; mesh operation not applied")
                    continue
            elif op.kind == "Length Based On Edges":
                if not op.edges:
                    # objects or faces assigned to an edge operation select no edge: say so instead of
                    # reporting edges that could not be located
                    warn(f"{op.name}: Length Based On Edges has no edges assigned"
                         + (" (only objects or faces)" if op.objects or op.faces else "")
                         + "; mesh operation not applied. Assign edges, or use Length Based On Selection.")
                    continue
                curves = self._match_edges(op)
                if not curves:
                    warn(f"{op.name}: no edges could be located in the solver model; mesh operation not applied")
                    continue
                if restrict:
                    total = sum(L for _, L in curves)
                    size = max(size, total / nmax)
                mesher._set_size_on_edge([c for c, _ in curves], size)
            else:
                sel, tags = self.selection_for(op)
                if tags and restrict:
                    import gmsh
                    area = sum(gmsh.model.occ.getMass(2, t) for t in tags)
                    size = max(size, (4 * area / (np.sqrt(3) * nmax)) ** 0.5)
                if not tags:
                    warn(f"{op.name}: empty selection; mesh operation not applied")
                    continue
                mesher.set_face_size(sel, size)
            info(f"Mesh operation '{op.name}' applied")

    def conductor_sheet_faces(self) -> set[int]:
        """Faces of the sheet objects with a Perfect E or Finite Conductivity boundary (printed copper)."""
        tags: set[int] = set()
        for b in self.design.boundaries:
            if not b.enabled or b.kind not in ("Perfect E", "Finite Conductivity"):
                continue
            for name in {*b.objects, *(f.obj for f in b.faces)}:
                g, t = self.geos.get(name), self.tess.get(name)
                if g is not None and t is not None and t.dim == 2:
                    tags |= {int(x) for x in g.selection.tags}
        return tags

    def resolve_thin_curved(self, sheets=()) -> None:
        """Thin curved walls and narrow flat rings get elements short enough for the curved geometry
        (thin_curved.sizes): no crossing facets of a thin round wall, no flattened rim edges, and enough
        segments along the narrow curved tracks of the conducting ``sheets`` (face tags)."""
        try:
            from . import curvilinear as CV
            if not CV.enabled():
                return
            from . import thin_curved
            mesher = self.m.mesher
            faces, curves = thin_curved.sizes(float(getattr(mesher, "curved_boundary_segments", 10) or 10), sheets)
            thin_curved.apply(mesher, faces, curves)
            if faces or curves:
                info(f"Thin curved walls and narrow rings: shorter elements on {len(faces)} face(s) and "
                     f"{len(curves)} edge(s) for the curved geometry")
        except Exception as ex:  # noqa: BLE001
            warn(f"Thin curved walls: element sizes for the curved geometry not set ({ex})")

    def thin_layers(self) -> list[tuple[str, object, float, float]]:
        """The thin dielectric layers (substrates): (name, geometry, thickness, area of the two larger extents)."""
        import gmsh
        layers = []
        for obj in self.design.objects:
            g = self.geos.get(obj.name)
            if g is None or getattr(g, "dim", 0) != 3:
                continue
            if obj.history and obj.history[0].kind == "CreateRegion":
                continue
            try:
                if is_conductor(self.project.material(obj.material)):
                    continue
                boxes = [gmsh.model.occ.getBoundingBox(3, t) for t in g.tags]
            except Exception:  # noqa: BLE001, S112
                continue
            if not boxes:
                continue
            lo = np.min([b[:3] for b in boxes], axis=0)
            hi = np.max([b[3:] for b in boxes], axis=0)
            t, a, b = sorted(hi - lo)
            if t <= 0 or t > THIN_LAYER_RATIO * a:
                continue
            layers.append((obj.name, g, float(t), float(a * b)))
        return layers

    def limit_thin_layers(self, layers, n_tets: int) -> bool:
        """Element size in a thin dielectric layer (a substrate) at most THIN_LAYER_SIZE times its thickness.
        The wavelength rule alone gives elements many times wider than a 0.5 mm board is thick: the tetrahedra
        through it are flat (a third of them had a quality below 0.01 on a microstrip filter), and among them
        gmsh now and then leaves slivers of no volume whose matrix entries are NaN. With the limit the flat
        ones are gone and the mesh grows only a little (+7 % on that filter).

        The limit adds at most THIN_LAYER_GROWTH times the elements of the wavelength mesh (``n_tets``), shared
        by the layers in proportion to their area: the layer is one element thick, so its count grows with its
        area over the element size squared (about THIN_LAYER_DENSITY a b / size^2 with the transition into the
        air on both sides). Without that bound a large or very thin board multiplied the initial mesh (24 times
        on a user's model, out of memory on a 0.1 mm patch substrate) and every adaptive pass after it.
        Returns whether a limit was set (then the model is meshed again; meshing takes seconds, the passes minutes)."""
        total = sum(ab for _, _, _, ab in layers)
        budget = THIN_LAYER_GROWTH * max(n_tets, 1)
        changed = False
        for name, g, t, ab in layers:
            size = max(THIN_LAYER_SIZE * t, (THIN_LAYER_DENSITY * total / budget) ** 0.5)
            self.m.mesher.set_domain_size(g, size)
            changed = True
            info(f"Thin layer '{name}' ({scaling.size_text(t)}): elements at most {scaling.size_text(size)}")
        return changed

    def _match_edges(self, op) -> list[tuple[int, float]]:
        """gmsh curve tags (with lengths) whose end points and midpoint lie on the selected tess edges."""
        import gmsh
        curves = []
        for c in gmsh.model.getEntities(1):
            tag = c[1]
            try:
                lo, hi = gmsh.model.getParametrizationBounds(1, tag)
                pts = np.asarray(gmsh.model.getValue(1, tag, [lo[0], 0.5 * (lo[0] + hi[0]), hi[0]])).reshape(3, 3)
                L = gmsh.model.occ.getMass(1, tag)
            except Exception:  # noqa: BLE001
                continue
            curves.append((tag, pts, L))
        found = []
        for e in op.edges:
            t = self.tess.get(e.obj)
            if t is None or e.face < 0 or e.face >= len(t.edges):
                warn(f"{op.name}: edge {e.face} of '{e.obj}' not found")
                continue
            E = np.asarray(t.edges[e.face], float)
            seg = np.linalg.norm(np.diff(E, axis=0), axis=1)
            tol = 1e-3 * max(seg.sum(), 1e-12)
            a, b = E[:-1], E[1:]
            for tag, pts, L in curves:
                ab = b - a
                ok = True
                for q in pts:
                    u = np.clip(np.einsum("ij,ij->i", q - a, ab) / np.maximum(np.einsum("ij,ij->i", ab, ab), 1e-30), 0, 1)
                    if np.min(np.linalg.norm(a + u[:, None] * ab - q, axis=1)) > tol:
                        ok = False
                        break
                if ok:
                    found.append((tag, L))
        return list({t: (t, L) for t, L in found}.values())

    def set_frequencies_for_mesh(self) -> None:
        mw = self.m.mw
        fa = adaptive_frequencies(self.setup, self.ev)
        mw.set_frequency(fa if len(fa) > 1 else fa[0])
        target = float(self.setup.props.get("LambdaTarget", "0.3333") or 0.3333)
        if self.setup.props.get("LambdaRefinement", "True") != "True":
            # without lambda refinement: the initial mesh only resolves the geometry (curvature,
            # small features, mesh operations); the adaptive passes add the rest
            mw.resolution = 1e3
            return
        mw.set_resolution(min(1.0, max(0.02, target)))

    def set_basis(self) -> None:
        name = self.setup.props.get("BasisOrder", "First Order") or "First Order"
        # names -> EMerge element spaces. Older Hertzon files: "Second Order" meant 20 functions,
        # "First Order Complete" / "Second Order Complete" the complete quadratic space.
        order, complete = {"Zero Order": (1, False), "First Order": (2, False), "Second Order": (2, True),
                           "First Order Complete": (2, True), "Second Order Complete": (2, True)}.get(name, (2, False))
        try:
            self.m.mw.set_basis_space(element_order=order, complete=complete)
            info(f"Order of basis functions: {name}")
        except Exception as ex:  # noqa: BLE001
            warn(f"Basis order '{name}' not available ({ex}); using second order")
        # Wave ports: Zo of TEM modes converged on a refined 2D copy of the port face (EMerge hertzon branch,
        # settings.mw_port_zo_refine); the 3D mesh and the port-normalized S-parameters stay the same
        if hasattr(self.m.settings, "mw_port_zo_refine"):
            self.m.settings.mw_port_zo_refine = self.setup.props.get("ConvergePortZo", "True") == "True" and not HYBRID_PORTS
            try:
                tol = float(self.setup.props.get("PortZoTolerance", "0.3"))
            except (TypeError, ValueError):
                tol = 0.3
            self.m.settings.mw_port_zo_tol = min(max(tol, 0.05), 5.0) / 100
            if hasattr(self.m.settings, "mw_port_zo_cache_dir"):     # converged port faces kept over runs
                self.m.settings.mw_port_zo_cache_dir = str(Path(self.out) / "port_zo")
            if hasattr(self.m.settings, "mw_port_zo_band"):
                # the whole band of the setup: the groups of a parallel sweep interpolate between the same points
                try:
                    fs = [float(v) for v in adaptive_frequencies(self.setup, self.ev)]
                    for sw in self.setup.sweeps:
                        if sw.props.get("Enabled", "True") == "True":
                            fs += [float(v) for v in sweep_frequencies(sw.props, self.ev)]
                    fs = [f for f in fs if f > 0]
                    self.m.settings.mw_port_zo_band = (min(fs), max(fs)) if fs else None
                except Exception:  # noqa: BLE001
                    self.m.settings.mw_port_zo_band = None
        try:      # EMerge's curved elements at curved surfaces (setting "CurvedElements", default on)
            from . import curvilinear
            curvilinear.CTX["enabled"] = self.setup.props.get("CurvedElements", "True") == "True"
            self.m.settings.higher_order_elements = curvilinear.enabled()
        except Exception:  # noqa: BLE001
            pass

    def set_matrix_cache(self) -> None:
        """EMerge keeps the volume matrices of a mesh for the next frequency on it: 32 bytes per entry, and a wave port is a
        full block. Where a material changes with the frequency (dispersion, or a conductivity below that of a metal)
        they are of no use there, and a silicon waveguide needed 13 % more memory for them."""
        metal = self.m.mw.assembler.settings.mw_3d_surfimplim
        mats = [g.material for g in self.geos.values() if g.dim == 3 and g.material is not None]
        self.m.mw.cache_matrices = not any(x.frequency_dependent or 0 < abs(x.cond.value) <= metal for x in mats)

    def set_solver(self) -> None:
        # HERTZON_SOLVER: the benchmark's solver comparison on one mesh (the setup's key stays the same)
        name = os.environ.get("HERTZON_SOLVER") or self.setup.props.get("Solver", "Auto")
        em = self.em
        if name in sparta_setup.SWEEP_ONLY:
            # PARDISO for the adaptive passes (a new mesh every pass, where SPARTA's analysis is slow),
            # SPARTA for the sweeps on the final mesh (run_sweeps)
            self.sweep_solver = sparta_setup.SWEEP_ONLY[name]
            name = "PARDISO"
        if name == "Auto":
            name = self.auto_solver()
        if self.cell is not None and name in ("Auto", "PARDISO"):
            from .periodic import pardiso_transposes
            if pardiso_transposes():
                # the periodic system matrix is not symmetric and this EMerge's PARDISO interface solves the
                # transposed system: SuperLU (exact, slower on large cells) until EMerge is fixed
                info("Periodic cell: solving with SuperLU (PARDISO of this EMerge version solves the "
                     "transposed system)")
                name = "SuperLU"
        from .solver_choice import ACCELERATE, impossible, unavailable
        self.own_factor = name in ("PARDISO", ACCELERATE, "SPARTA (CPU)") and not self.sweep_solver
        if name == "Auto":
            return
        if impossible(name):     # e.g. PARDISO of a project from a Windows PC opened on a Mac
            warn(f"Solver {name}: {unavailable(name)}; using automatic choice")
            return
        if sparta_setup.is_sparta(name):
            self.set_sparta(name)
            return
        try:
            self.m.set_solver({"PARDISO": em.solvers.Pardiso, "MUMPS": em.solvers.MUMPS,
                               "UMFPACK": em.solvers.UMFPACK, "SuperLU": em.solvers.SuperLU,
                               "Apple Accelerate": em.solvers.AASDS}[name])
        except Exception as ex:  # noqa: BLE001
            warn(f"Solver {name} not available ({ex}); using automatic choice")

    def auto_solver(self) -> str:
        """What "Auto" solves with: the platform's fastest direct solver for every matrix size (solver_choice),
        when EMerge can load it; otherwise EMerge's own automatic choice ("Auto")."""
        from .solver_choice import ACCELERATE, auto_solver
        pick = auto_solver()
        if pick is None:
            return "Auto"
        em = self.em
        cls = em.solvers.Sparta if sparta_setup.is_sparta(pick) else \
            {"PARDISO": em.solvers.Pardiso, ACCELERATE: em.solvers.AASDS}.get(pick)
        if cls is None or not getattr(cls, "available", False):
            return "Auto"
        info(f"Matrix solver (Auto): {pick}")
        return pick

    def set_sparta(self, name: str) -> None:
        """SPARTA on the GPU or the CPU (sparta_setup). Not installed: EMerge's automatic choice."""
        em = self.em
        if not em.solvers.Sparta.available:
            warn(f"Solver {name}: SPARTA is not installed (Tools > Options > Install SPARTA); "
                 "using automatic choice")
            return
        try:
            solver = self.m.set_solver(em.solvers.Sparta)
            # a periodic cell's matrix is not symmetric: LU instead of LDL^T
            mode = sparta_setup.configure(solver, sparta_setup.MODES[name], symmetric=self.cell is None)
        except Exception as ex:  # noqa: BLE001
            warn(f"Solver {name} not available ({ex}); using automatic choice")
            return
        self.sparta = True
        info(f"Matrix solver: {sparta_setup.describe()}; factorization on the {mode}")
        if mode != sparta_setup.MODES[name]:
            warn(f"Solver {name}: no GPU usable by SPARTA in this process; factorizing on the CPU")
        elif mode == "GPU":
            try:
                info(f"SPARTA: GPU started in {sparta_setup.warm_up(mode, self.cell is None):.1f} s")
            except Exception as ex:  # noqa: BLE001
                info(f"SPARTA: GPU warm-up failed ({ex})")

    # ----------------------------------------------------------------------------------------
    def run_adaptive(self, resume: bool = True) -> None:
        """Adaptive passes; resume: continue from the stored adaptive mesh when it fits the model."""
        m, p = self.m, self.setup.props
        fa = adaptive_frequencies(self.setup, self.ev)
        t = time.time()
        save_flds = p.get("SaveFields", "True") == "True"

        def on_pass(fields, step):
            self.store.compress = False
            try:
                self.save_mesh()
                if save_flds:
                    self.save_fields(fields, "LastAdaptive", progress=False)
                self.save_farfields(fields, "LastAdaptive")
                self.antenna_pass(step)
            finally:
                self.store.compress = True
            emit("passdata", step=step)

        key = self.keys["model_key"] if hasattr(self, "keys") else model_key(self.project, self.design, self.setup)
        state = load_amr_state(self.out, key, fa) if resume else None
        solver = self.model_solver()
        conv = adaptive_loop(m, fa, p, self.out, on_pass, key=key, resume=state, power=self.pass_power,
                             ds_limits=adaptive_delta_s(self.setup, self.ev),
                             sweep_load=self.sweep_load() if self._plane_wave_sweeps() else None, solver=solver)
        if solver is not None and not any(s.props.get("Enabled", "True") == "True" and self.sweep_basis(s.props)
                                          for s in self.setup.sweeps):
            solver.reset()          # no sweep continues from the factorization of the last pass
        last = conv.pop("_last", None)
        conv["final_tets"] = int(m.mesh.n_tets)
        conv["frequencies"] = fa
        self.store.write_json("convergence.json", conv)
        self.step("Adaptive meshing", t)
        status = "converged" if conv.get("converged") else "not converged"
        why = "" if conv.get("converged") else STOP_REASONS.get(conv.get("stop_reason", ""), "")
        info(f"Adaptive meshing {status}: {conv['final_tets']} tetrahedra after {len(conv['passes'])} passes"
             + (f" (stopped: {why})" if why else ""))
        emit("convergence", **conv)
        # Solve once on the final mesh at the adaptive frequencies: S-matrix + fields ("LastAdaptive")
        t = time.time()
        if last is not None:
            # the last pass already solved the final mesh (keeps it as LastAdaptive)
            f = np.array(last[0], float)
            order = np.argsort(f)
            f, S, z0 = f[order], np.array(last[1])[order], last[2]
            flds = [last[3][i] for i in order]
        else:
            emit("progress", value=55, text="Solving last adaptive mesh")
            f, S, z0, data = solve_at(m, fa)
            flds = list(data.field)[-len(f):]
        self.save_s("LastAdaptive", f, S, z0)
        self.note_decaying_modes(f)
        self.save_port_fields("LastAdaptive", f[:1])
        self.save_mesh()
        if p.get("SaveFields", "True") == "True":
            self.save_fields(flds, "LastAdaptive")
        self.save_farfields(flds, "LastAdaptive")
        if conv.get("passes"):
            self.antenna_pass(int(conv["passes"][-1]["pass"]))
        self.step("Last adaptive solution", t)

    def run_plane_wave(self) -> None:
        """Scattering solution for the incident plane wave: total fields, and far fields of the
        scattered field (bistatic RCS). Without S-parameters the adaptive loop has no convergence
        quantity; the passes converge on the change of the scattered field energy."""
        m, p = self.m, self.setup.props
        t = time.time()
        fa = adaptive_frequencies(self.setup, self.ev)
        conv = self.plane_wave_adaptive(fa)
        fields = self._pw_fields if self._pw_fields is not None else self.solve_scattered(fa)
        self.save_mesh()
        if p.get("SaveFields", "True") == "True":
            self.save_fields(fields, "LastAdaptive")
        self.save_farfields(fields, "LastAdaptive")
        conv.update(final_tets=int(m.mesh.n_tets), frequencies=fa, plane_wave=True)
        self.store.write_json("convergence.json", conv)
        emit("convergence", **conv)
        self.step("Plane wave solution", t)
        for sw in [s for s in self.setup.sweeps if s.props.get("Enabled", "True") == "True"]:
            t = time.time()
            fr = sweep_frequencies(sw.props, self.ev)
            emit("progress", value=70, text=f"Plane wave sweep '{sw.name}' ({len(fr)} points)")
            fields = self.solve_scattered(fr)
            if sw.props.get("SaveFields") == "True":
                self.save_fields(fields, sw.name)
            self.save_farfields(fields, sw.name)
            self.step(f"Sweep {sw.name}", t)

    def _plane_wave_sweeps(self) -> bool:
        """An enabled sweep follows the adaptive passes (the memory guard then leaves room for it)."""
        return any(s.props.get("Enabled", "True") == "True" for s in self.setup.sweeps)

    def sweep_load(self) -> tuple[int, bool, bool]:
        """(frequencies, fast, fields) of the enabled Discrete or Fast sweep that keeps the most solutions, for
        the memory guard of the adaptive passes (next_pass_too_large); fields: it keeps its fields (Save fields
        or Save far fields, sweep_keeps_fields). An interpolating sweep stays within SWEEP_MEMORY_FACTOR.
        (0, False, False) without one."""
        points, fast, fields = 0, False, False
        for sw in self.setup.sweeps:
            p = sw.props
            if p.get("Enabled", "True") != "True" or p.get("SweepType", "Interpolating") not in ("Fast", "Discrete"):
                continue
            try:
                n = len(sweep_frequencies(p, self.ev))
            except Exception:  # noqa: BLE001
                continue
            if n > points or (n == points and p.get("SweepType") == "Fast"):
                points, fast = n, p.get("SweepType") == "Fast" and n > 1
            fields = fields or sweep_keeps_fields(p)
        return points, fast, fields

    def plane_wave_adaptive(self, fa: list[float]) -> dict:
        """Adaptive passes for the incident plane wave (Maximum Delta Energy). The refinement
        uses the same element error estimate as the port driven passes."""
        from .emerge_compat import select_refinement_indices, tet_to_node
        m, p = self.m, self.setup.props
        maxp = max(1, int(p.get("MaximumPasses", "15")))
        PASS_PEAKS.clear()
        max_de = float(p.get("MaximumDeltaEnergy", "0.001") or 0.001)
        min_passes = max(2, int(p.get("MinimumPasses", "2")))
        min_conv = max(1, int(p.get("MinimumConvergedPasses", "1")))
        max_tets = int(float(p.get("MaximumRefinement", "1000000")))
        goal = float(p.get("PercentRefinement", "30"))
        incl = float(p.get("ErrorInclusion", "50")) / 100.0
        ratio = float(p.get("RefinementRatio", "0.6"))
        growth = float(p.get("GrowthRate", "1.6"))
        passes, prev, passed, converged = [], None, 0, False
        stop = None
        LAST_GUARD.clear()
        self._pw_fields = None
        _amr(m).reset()
        for step in range(1, maxp + 1):
            if (self.out / "ABORT").exists():
                warn("Adaptive meshing aborted by user")
                stop = "aborted"
                break
            emit("progress", value=12 + 40 * (step - 1) / maxp, text=f"Adaptive pass {step} of max {maxp}")
            warn_memory_before_solve(f"Pass {step}", m.mesh.n_tets, passes[-1]["tets"] if passes else 0)
            t0 = time.time()
            fields = self.solve_scattered(fa)
            WT = np.array([scattered_energy(fl, m) for fl in fields])
            W, Wtot = WT[:, 0], WT[:, 1]
            row = {"pass": step, "tets": int(m.mesh.n_tets), "time": time.time() - t0}
            if passes:
                row["delta_tets"] = 100.0 * (m.mesh.n_tets / max(1, passes[-1]["tets"]) - 1)
            if prev is not None:
                # Delta Energy: change of the scattered energy relative to the total field energy
                row["delta_s"] = float(np.max(np.abs(W - prev) / np.maximum(np.abs(Wtot), 1e-300)))
                row["passed"] = row["delta_s"] <= max_de
                passed = passed + 1 if row["passed"] else 0
            prev = W
            passes.append(row)
            try:    # Solution Data (convergence) follows the passes while solving, like the port driven passes
                self.store.write_json("convergence.json", {
                    "passes": passes, "converged": False, "max_delta_s": max_de, "quantity": "Delta Energy",
                    "plane_wave": True, "frequencies": list(fa), "running": True})
            except Exception as e:  # noqa: BLE001
                warn(f"Could not store intermediate pass results: {e}")
            emit("pass", **row, energy=True)
            info(f"Pass {step}: {m.mesh.n_tets} tetrahedra" +
                 (f", Delta Energy = {row['delta_s']:.4g}" if "delta_s" in row else ""))
            self._pw_fields = fields
            # like the port driven passes: every pass leaves a plottable "LastAdaptive" solution
            self.save_mesh()
            if p.get("SaveFields", "True") == "True":
                self.save_fields(fields, "LastAdaptive", progress=False)
            self.save_farfields(fields, "LastAdaptive")
            if self.design.spheres:
                try:        # monostatic RCS over the passes (report solution "AdaptivePasses")
                    from .ffquant import record_rcs_pass
                    record_rcs_pass(ResultStore(self.out), self.design, step)
                except Exception as ex:  # noqa: BLE001
                    warn(f"Monostatic RCS of pass {step} not stored: {ex}")
            emit("passdata", step=step)
            if passed >= min_conv and step >= min_passes:
                converged = True
                stop = "converged"
                break
            if step == maxp:
                stop = "max_passes"
                break
            if m.mesh.n_tets >= max_tets:
                warn(f"Maximum number of tetrahedra reached ({m.mesh.n_tets} >= {max_tets})")
                stop = "tetrahedra_limit"
                break
            # like the port driven passes: stop on the last mesh that fits rather than run out of memory
            points, fast, keep = self.sweep_load()
            metal, pct = inside_metal(m, goal)
            if next_pass_too_large(m.mesh.n_tets, pct, sweep=self._plane_wave_sweeps(), n_exc=len(fields),
                                   points=points, fast=fast, fields=keep):
                stop = "memory_guard"
                break
            self._pw_fields = None
            errors, lengths = [], None
            for fl in fields:
                fl.set_field_vector()
                err, lengths = fl._solution_quality(scattering_faces(m, fl))
                errors.append(err)
            errors = np.asarray(errors, float).T
            errors[metal] = 0.0
            error = finite_error(combine_frequency_errors(errors), fields[0] if fields else None, step)
            if error is None:
                stop = "error_estimate"
                break
            last_n = m.mesh.n_tets
            ids = select_refinement_indices(error, incl)[::-1]
            included = np.zeros(m.mesh.n_tets, dtype=np.bool_)
            included[ids] = True
            coords, sizes = tet_to_node(m.mesh.nodes, m.mesh.tets, lengths, included)
            method = str(p.get("RefinementMethod", ""))
            snap = (np.asarray(m.mesh.nodes), np.asarray(m.mesh.tets), m.mesh.n_tets)
            g = _refine_delaunay(m, error, lengths, pct, growth, step, self.out) if method.startswith("Local") else None
            if g is None and method.startswith(AURA_METHODS):
                g = _refine_aura(m, error, pct, step)
            if g is not None:
                grow = g
            elif method.startswith("Local") or method.startswith(AURA_METHODS):  # failed local pass: keep the refinement so far
                grow = _refine_stable(m, error, lengths, pct, growth, step, snap)
            elif _refine_local(m, p, coords, sizes, ratio, growth, pct, error, lengths):
                grow = (m.mesh.n_tets / last_n - 1) * 100
            else:
                for _ in range(5):
                    _amr(m).add_refinement_points(coords, sizes, ratio * np.ones_like(sizes)) if _ == 0 \
                        else _amr(m).set_ratio(ratio)
                    m._reset_mesh()
                    _amr(m).set_refinement_function(growth, 2.0)
                    m.generate_mesh(True)
                    grow = (m.mesh.n_tets / last_n - 1) * 100
                    if pct * 0.5 <= grow <= pct * 2.0:
                        break
                    ratio = ratio * (1.25 if grow > pct * 2.0 else 0.8)
            info(f"Pass {step + 1}: mesh refined to {m.mesh.n_tets} tetrahedra (+{grow:.1f}%)")
        res = {"passes": passes, "converged": converged, "max_delta_s": max_de, "quantity": "Delta Energy",
               "plane_wave": True}
        stop_info(res, stop, passes, maxp)
        return res

    def solve_scattered(self, freqs) -> list:
        m = self.m
        freqs = [float(f) for f in np.atleast_1d(freqs)]
        try:
            n0 = len(list(m.mw.data.field))
        except Exception:  # noqa: BLE001
            n0 = 0
        m.mw.set_frequency(freqs if len(freqs) > 1 else freqs[0])
        try:
            data = m.mw.run_scattered()
        except IndexError as ex:
            raise RuntimeError("Nothing to solve: every field unknown is fixed by a conductor. Check that the "
                               "radiation region is air/vacuum and not a metal") from ex
        fields = list(data.field)[n0:]
        fields.sort(key=lambda f: float(np.real(f.freq)))
        return fields

    def solve_one_sweep(self, name: str) -> None:
        """Analyze a single sweep. Rebuilds the converged adaptive mesh and solves only this sweep;
        the adaptive solution and the other sweeps stay as they are. Without a stored adaptive mesh that fits
        the model (none of the current design, or one that grew from another initial mesh) the setup is
        analyzed instead: the adaptive passes, then this sweep and the switched-on ones (their stored
        results belong to the old mesh)."""
        sweeps = [s for s in self.setup.sweeps if s.name == name]
        if not sweeps:
            raise RuntimeError(f"Sweep '{name}' not found")
        fa = adaptive_frequencies(self.setup, self.ev)
        resume = load_amr_state(self.out, self.keys["model_key"], fa)
        why = "" if has_amr_mesh(resume) else "there is no adaptive mesh of the current design"
        if not why:
            try:
                restore_amr_mesh(self.m, resume, float(self.setup.props.get("GrowthRate", "1.6")))
            except StaleMesh:
                why = "the stored adaptive mesh does not fit the model any more (its initial mesh changed)"
        if why:
            warn(f"Sweep '{name}': {why}; analyzing the setup (adaptive passes, then the sweeps)")
            self.run_adaptive(resume=False)
            sweeps = [s for s in self.setup.sweeps if s.name == name or s.props.get("Enabled", "True") == "True"]
        else:
            info(f"Reusing the adaptive mesh: {self.m.mesh.n_tets} tetrahedra")
            self.port_map = self.store.read_json("ports.json", self.port_map) or self.port_map
        keep = self.setup.sweeps
        self.setup.sweeps = sweeps
        try:
            for sw in sweeps:
                sw.props["Enabled"] = "True"
            self.run_sweeps()
        finally:
            self.setup.sweeps = keep
        self.compute_fields()
        self.store.write_json("status.json", {"state": "done", "finished": time.time(),
                                              "elapsed": time.time() - self.t0, **getattr(self, "keys", {})})
        emit("progress", value=100, text=f"Sweep '{name}' complete")
        emit("done", elapsed=time.time() - self.t0)
        hard_exit()

    def run_tuning(self, spec: dict) -> None:
        """Derivative tuning model of a sweep (hertzon.solver.tuning) on the converged adaptive mesh.
        spec: {"sweep": name, "variables": [names], "points": count}."""
        if scaling.scale() != 1:
            raise RuntimeError("Derivative tuning is not available for optical models (above 10 THz) yet; use a "
                               "parametric sweep")
        from . import tuning
        fa = adaptive_frequencies(self.setup, self.ev)
        resume = load_amr_state(self.out, self.keys["model_key"], fa)
        if not has_amr_mesh(resume):
            raise RuntimeError("No adaptive solution to reuse; analyze the setup first")
        try:
            restore_amr_mesh(self.m, resume, float(self.setup.props.get("GrowthRate", "1.6")))
        except StaleMesh as ex:
            raise RuntimeError(f"{ex}; analyze the setup again (it starts the adaptive passes anew)") from None
        info(f"Reusing the adaptive mesh: {self.m.mesh.n_tets} tetrahedra")
        self.port_map = self.store.read_json("ports.json", self.port_map) or self.port_map
        name = spec.get("sweep", "")
        variables = list(spec.get("variables", []))
        grid = None
        if name == tuning.ADAPTIVE:
            freqs = np.unique(np.asarray(fa, float))
            info(f"Derivative tuning of {', '.join(variables)} at the solution frequency")
        else:
            sw = next((s for s in self.setup.sweeps if s.name == name), None)
            if sw is None:
                raise RuntimeError(f"Sweep '{name}' not found")
            freqs = tuning.tuning_frequencies(sw.props, self.ev, int(spec.get("points", 51)))
            if sw.props.get("SweepType", "Interpolating") == "Interpolating" and len(freqs) > 1:
                # the frequencies the interpolating sweep solved and some between them; the tuned curve has all
                # sweep frequencies
                saved = self.store.sparams(name) or {}
                solved = np.unique(np.asarray(saved.get("solved", []), float))
                if 3 <= len(solved) <= tuning.MAX_POINTS and len(saved.get("freq", [])) > len(solved):
                    grid = np.asarray(saved["freq"], float)
                    freqs = tuning.model_frequencies(solved, grid)
            info(f"Derivative tuning of {', '.join(variables)} at {len(freqs)} frequencies of '{name}'"
                 + (f" (interpolated over {len(grid)})" if grid is not None else ""))

        def progress(k, n):
            emit("progress", value=15 + 83 * k / n, text=f"Tuning '{name}': {k} of {n} frequencies")

        tmp = tuning.tuning_path(self.out, name).with_suffix(".tmp.npz")
        meta = tuning.build(self, variables, freqs, tmp, log=info, progress=progress, grid=grid)
        os.replace(tmp, tuning.tuning_path(self.out, name))
        tuning.write_tuning_status(self.out, name, "done")
        for v, (lo, hi), u in zip(meta["variables"], meta["ranges"], meta["units"]):
            info(f"Tuning range of {v}: {lo:+.4g} to {hi:+.4g} {u}")
        emit("progress", value=100, text=f"Tuning '{name}' complete")
        emit("done", elapsed=time.time() - self.t0)
        hard_exit()

    def name_grating_modes(self) -> None:
        """Floquet ports with more than TE00 and TM00: the solver chooses their grating modes at the highest frequency of a
        run. TEm10 is the order -1 along the first period (a name for report expressions has no minus sign)."""
        from emerge._emerge.physics.microwave.bcs.port_bcs import FloquetPort
        names = {}
        for bc in self.m.mw.bc.oftype(FloquetPort):
            if len(bc.port_modes) > 2:
                names[bc.port_number] = [f"{pol}{a}{b}".replace("-", "m") for _, a, b, pol in bc.floquet_modes()]
        if any(names.get(q["number"], q["mode_names"]) != q["mode_names"] for q in self.port_map if "mode_names" in q):
            for q in self.port_map:
                q["mode_names"] = names.get(q["number"], q["mode_names"])
            self.write_port_map()

    def save_s(self, name: str, f, S, z0, solved=None, ports_only: bool = False) -> None:
        self.name_grating_modes()
        gamma, zo = port_data(f)
        if MODE_LINES and TERMINALS is None and zo is not None and len(zo):
            # the renormalization refers a mode with its own Integration Line to its Zo along that line
            z0 = np.array(z0, complex).ravel()
            try:
                for i, (port, _, mode_nr) in enumerate(self.m.mw.bc.iter_port_modes()):
                    if (int(port.port_number), int(mode_nr)) in MODE_LINES and i < len(z0) and i < zo.shape[1]:
                        z0[i] = zo[0, i] / record_multiplier(port)     # of the model, as z0
            except Exception:  # noqa: BLE001
                pass
        z_solver = solver_reference(z0, self.port_map)
        try:
            S, z0 = postprocess_ports(f, S, z0, self.port_map)
        except Exception as e:  # noqa: BLE001
            warn(f"Port de-embedding/renormalization skipped: {e}")
            z_solver = None
        self.store.save_sparams(name, f, S, z0, self.port_map, solved=solved, gamma=gamma, zo=zo,
                                zwave=wave_impedance(f, gamma) if TERMINALS is None else None,
                                terminals=TERMINALS.info() if TERMINALS is not None else None,
                                ports_only=ports_only, z0_solver=z_solver,
                                power=power_wave_rows(self.port_map, np.shape(S)[-1]),
                                gamma_solved=None if solved is None or np.array_equal(solved, f) else
                                port_data(solved)[0])

    def wave_ports(self) -> list[tuple[dict, object]]:
        """(port_map entry, EMerge port) of every wave port."""
        from emerge._emerge.physics.microwave.bcs.port_bcs import ModalPort
        bcs = {bc.port_number: bc for bc in self.m.mw.bc.oftype(ModalPort)}
        return [(q, bcs[q["number"]]) for q in self.port_map if q.get("kind") == "Wave Port" and q["number"] in bcs]

    def save_port_fields(self, label: str, freqs, solved: dict | None = None) -> None:
        """Mode fields of the wave ports on the port faces (Port Field Display): E and H at the nodes of the
        port triangles for every mode at the frequencies freqs (the modes solved nearest to them). solved: the modes
        and their impedances per (port number, frequency), for ports that no longer hold them (run_ports_only)."""
        def port_modes(n, bc, f):
            if solved and (n, float(f)) in solved:
                return solved[n, float(f)]
            k0 = 2 * np.pi * float(f) / C0
            modes = bc.get_modes(k0)[:len(bc.port_modes)]
            return [(md, self.port_mode_impedance(bc, k0, i + 1, md)) for i, md in enumerate(modes)]

        try:
            mesh = self.m.mesh
            out, meta = {"freq": np.asarray(freqs, float)}, []
            for q, bc in self.wave_ports():
                tris = mesh.tris[:, mesh.get_triangles(bc.tags)]
                ids, inv = np.unique(tris.ravel(), return_inverse=True)
                xyz = mesh.nodes[:, ids]
                n = q["number"]
                out[f"nodes_{n}"] = xyz.T.astype(np.float64)
                out[f"tris_{n}"] = inv.reshape(tris.shape).T.astype(np.int32)
                rows = []
                fr = PM.face_frame(mesh.nodes, tris)
                for k, f in enumerate(np.atleast_1d(freqs)):
                    k0 = 2 * np.pi * float(f) / C0
                    for i, (md, zo) in enumerate(port_modes(n, bc, f)):
                        out[f"E_{n}_{i + 1}_{k}"] = np.asarray(md.E_function(*xyz), complex).T.astype(np.complex64)
                        out[f"H_{n}_{i + 1}_{k}"] = np.asarray(md.H_function(*xyz), complex).T.astype(np.complex64)
                        row = {"freq_index": k, "mode": i + 1,
                               "type": "hybrid" if n in HYBRID_PORTS else str(md.modetype),
                               "gamma": [float(np.real(1j * md.beta)), float(np.imag(1j * md.beta))],
                               "zo": float(np.real(zo))}
                        try:
                            kind = "hybrid" if n in HYBRID_PORTS else str(md.modetype)
                            d = PM.describe_mode(md.E_function, fr, kind, scaling.hz(md.beta))
                            if scaling.scale() != 1:            # light: the effective index names a mode, not its beta
                                d["n_eff"] = row["n_eff"] = float(np.real(md.beta)) / k0
                            row.update(short=d["short"], symmetry=d["symmetry"], rect_match=d["rect_match"],
                                       label=PM.excitation_label(n, i + 1, d))
                        except Exception as e:  # noqa: BLE001
                            row["label"] = PM.excitation_label(n, i + 1, None)
                            info(f"Port {n} mode {i + 1}: no mode label ({e})")
                        rows.append(row)
                meta.append({"name": q["name"], "number": n, "modes": rows,
                             "axes": {"u": PM.axis_name(fr["u"]), "v": PM.axis_name(fr["v"]),
                                      "normal": PM.axis_name(fr["normal"])}})
            out["meta"] = np.array(json.dumps(meta))
            if meta:
                self.store.save_npz(f"portfields_{label}.npz", **out)
                if label == "LastAdaptive":
                    self.label_field_sources(meta)
        except Exception as e:  # noqa: BLE001
            warn(f"Port fields not saved: {e}")

    @staticmethod
    def port_mode_impedance(bc, k0: float, nr: int, md) -> complex:
        """Zo of port mode nr (md, solved at k0) in the impedance definition of the port, for the full structure."""
        return mode_zwave_at(bc, k0, nr) if int(bc.port_number) in ZWAVE_PORTS else \
            _mode_z0(bc, nr, md) * record_multiplier(bc)

    def label_field_sources(self, meta: list) -> None:
        """Mode labels (mode type, "TE10-like", beta) of the stored excitations in field_sources.json and
        ports.json: field plots, Edit Sources and the MCP show "P1 M2 (TE10-like, beta 72.3 rad/m)", light with the
        effective index."""
        first = {(q["number"], r["mode"]): r for q in meta for r in q["modes"] if r.get("freq_index", 0) == 0}
        for fname in ("field_sources.json", "ports.json"):
            rows = self.store.read_json(fname, None)
            if not rows:
                continue
            changed = False
            for q in rows:
                if "port" in q and "mode" in q:            # field_sources.json: one row per port mode
                    r = first.get((int(q["port"]), int(q["mode"])))
                    if r and r.get("label"):
                        q["label"] = r["label"]
                        changed = True
                elif q.get("kind") == "Wave Port":          # ports.json: the labels of all modes of the port
                    labels = [first[(int(q["number"]), k)].get("label", "")
                              for k in range(1, int(q.get("modes") or 1) + 1) if (int(q["number"]), k) in first]
                    if labels:
                        q["mode_labels"] = labels
                        changed = True
            if changed:
                self.store.write_json(fname, rows)

    def run_ports_only(self) -> None:
        """Solve only the port modes: propagation constant, port impedance and port fields at the adaptive
        frequencies and at the frequencies of every sweep, no 3D solution (Solve Ports Only)."""
        from emerge._emerge.physics.microwave.bcs.port_bcs import ModalPort
        mw = self.m.mw
        if not self.wave_ports():
            raise RuntimeError("Solve ports only needs at least one wave port")
        sols = [("LastAdaptive", np.array(adaptive_frequencies(self.setup, self.ev), float))]
        sols += [(sw.name, sweep_frequencies(sw.props, self.ev)) for sw in self.setup.sweeps
                 if sw.props.get("Enabled", "True") == "True"]
        lumped = [q for q in self.port_map if q.get("kind") != "Wave Port"]
        if lumped:
            warn("Solve ports only: lumped ports have no port modes; only the wave ports are solved")
        for i, (label, fr) in enumerate(sols):
            emit("progress", value=15 + 80 * i / len(sols), text=f"Port modes: {label}")
            S, labels = [], []
            solved = {}                     # a port holds the modes of one frequency at a time
            for f in fr:
                portnumbers = []
                for q, bc in self.wave_ports():
                    bc.clear_modes()
                    mt = bc.forced_modetype
                    mw.modal_analysis(bc, len(bc.port_modes), direct=False, freq=float(f), TEM=mt == "TEM")
                    nm = len(bc.port_modes)
                    portnumbers += [q["number"]] if nm == 1 else [float(f"{q['number']}.{k + 1}") for k in range(nm)]
                k0 = 2 * np.pi * float(f) / C0
                for q, bc in self.wave_ports():
                    solved[q["number"], float(f)] = [(md, self.port_mode_impedance(bc, k0, k + 1, md))
                                                     for k, md in enumerate(bc.get_modes(k0)[:len(bc.port_modes)])]
                if TERMINALS is not None:
                    TERMINALS.transform([f], np.zeros((1, len(portnumbers), len(portnumbers))), portnumbers)
                else:
                    g, z, media = [], [], []
                    for q, bc in self.wave_ports():
                        for md, zo in solved[q["number"], float(f)]:
                            g.append(1j * md.beta)
                            z.append(zo)
                            media.append((getattr(md, "modetype", None), complex(getattr(bc, "_ermur", 1.0) or 1.0)))
                    PORT_RECORDS[float(f)] = (np.array(g, complex), np.array(z, complex), [m_[0] for m_ in media])
                    PORT_MEDIUM[:] = media
                labels = portnumbers
            n = len(TERMINALS.names) if TERMINALS is not None else len(labels)
            nan = np.full((len(fr), n, n), np.nan, complex)
            z0 = TERMINALS.zref if TERMINALS is not None else 50.0 / impedance_multipliers(port_entries(self.port_map), n)
            self.save_s(label, fr, nan, z0, solved=fr, ports_only=True)
            self.save_port_fields(label, fr, solved)
            info(f"Port modes of '{label}' at {len(fr)} frequenc{'y' if len(fr) == 1 else 'ies'}")
        self.save_mesh()

    def save_mesh(self) -> None:
        m = self.m
        try:
            nodes = np.asarray(m.mesh.nodes).T
            tets = np.asarray(m.mesh.tets).T
            info(f"Mesh statistics: {tets.shape[0]} tetrahedra, {nodes.shape[0]} nodes")
            stats = []
            groups = {}
            if self.region_geo is not None and "Region" not in self.geos:
                groups[f"Region ({getattr(self, 'open_kind', 'open')})"] = self.region_geo
            groups.update(self.geos)
            # owning object of every tetrahedron (field plots are drawn per object like the reference tool)
            # where volumes overlap, the tetrahedron belongs to the object EMerge takes the material from:
            # highest _priority, the later one on ties (build_model: smaller volume wins, regions lose)
            tet_obj = np.full(len(tets), -1, np.int32)
            tet_prio = np.full(len(tets), -np.inf)
            members = []        # all tetrahedra inside each object's geometry, overlaps included
            names = []
            for name, g in groups.items():
                try:
                    if getattr(g, "dim", 3) != 3:
                        continue
                    ids = np.asarray(m.mesh.get_tetrahedra(list(g.tags)), int)
                    if len(ids) == 0:
                        continue
                    prio = float(getattr(g, "_priority", 0))
                    own = ids[tet_prio[ids] <= prio]
                    tet_obj[own] = len(names)
                    tet_prio[own] = prio
                    names.append(name.split(" (")[0] if name.startswith("Region (") else name)
                    members.append(ids)
                    stats.append({"object": name})
                except Exception:  # noqa: BLE001
                    pass
            # statistics over the tetrahedra each object finally owns (overlapped ones counted once)
            for i, st in enumerate(stats):
                own = tets[tet_obj == i]
                st.update(tet_statistics(nodes, own) if len(own) else {"tets": 0})
            self.store.save_npz("mesh.npz", nodes=nodes.astype(np.float64), tets=tets.astype(np.int32),
                                tet_obj=tet_obj, obj_names=np.array(names or [""], dtype=str),
                                obj_ptr=np.cumsum([0] + [len(i) for i in members]).astype(np.int64),
                                obj_tets=np.concatenate(members or [np.zeros(0, int)]).astype(np.int32),
                                **self.curved_mesh(), **self._conductor_tets())
            stats.append({"object": "Total", **tet_statistics(nodes, tets)})
            self.store.write_json("mesh_stats.json", {"tets": int(tets.shape[0]), "nodes": int(nodes.shape[0]),
                                                      "objects": stats})
        except Exception as ex:  # noqa: BLE001
            warn(f"Could not save mesh: {ex}")

    def _conductor_tets(self) -> dict:
        """The tetrahedra the solve leaves out as conductors (PEC, metals above the surface impedance limit), saved
        with the mesh so that cut planes leave them blank (#695)."""
        try:
            from .emerge_patches import conductor_tets
            return {"cond_tets": np.asarray(conductor_tets(self.m.mw)[0], np.int32)}
        except Exception:  # noqa: BLE001
            return {}

    def curved_mesh(self) -> dict:
        """Curved tetrahedra (ids, edge midpoint displacements (nc, 6, 3) in curvilinear.PAIRS order), saved
        with the mesh so that the plots draw them curved; empty when nothing is curved."""
        try:
            from . import curvilinear as CV
            cd = CV.curved_elements(self.m.mw) if CV.enabled() else None
            return {} if cd is None else {"curv_tets": cd[0].astype(np.int32), "curv_disp": cd[1]}
        except Exception as ex:  # noqa: BLE001
            warn(f"Curved elements not saved for the plots: {ex}")
            return {}

    def compute_fields(self) -> None:
        """Field data of the final solutions, computed once at the end of the analysis: the passes and
        sweep points only save the solution (lazy_fields), so the first plot does not have to wait."""
        from .lazy_fields import fields_from_solution, _stamp
        todo = []
        for sp in sorted(self.store.folder.glob("solution_*.npz")):
            label = sp.name[len("solution_"):-len(".npz")]
            fp = self.store.folder / f"fields_{label}.npz"
            s = _stamp(sp)
            if not (fp.exists() and s is not None and _stamp(fp) == s):
                todo.append((label, sp))
        for i, (label, sp) in enumerate(todo):
            t = time.time()
            base, span = 96 + 3 * i / len(todo), 3 / len(todo)
            emit("progress", value=base, text=f"Computing field data ({label})")
            try:
                with np.load(sp, allow_pickle=False) as d:
                    sol = {k: d[k] for k in d.files}

                def prog(frac, label=label, base=base, span=span):
                    emit("progress", value=base + span * frac,
                         text=f"Computing field data ({label}): {100 * frac:.0f}%")
                ResultStore(self.out).save_npz(f"fields_{label}.npz", **fields_from_solution(sol, prog))
                info(f"Field data '{label}' computed in {time.time() - t:.1f} s")
            except Exception as e:  # noqa: BLE001
                warn(f"Field data '{label}' not computed ({e}); it is computed when plotted")

    def fields_of(self) -> list[dict]:
        """The excitations whose fields are stored: the ports, or the terminals (see build)."""
        return getattr(self, "field_map", None) or self.port_map

    def save_fields(self, fields: list, label: str, progress: bool = True) -> None:
        """E and H on the mesh nodes for each port excitation."""
        if progress:
            emit("progress", value=60, text="Saving fields")
        m = self.m
        # values at the 4 corners of every tetrahedron, taken from that tetrahedron: the field stays
        # discontinuous across material interfaces (normal E jumps by eps_r) like in the reference tool
        # With few enough tets also the edge midpoints are stored (10-node quadratic tets, VTK order),
        # so the plots show the 2nd order field inside an element and not only a linear interpolation.
        quad = int(m.mesh.n_tets) * max(1, len(self.fields_of())) * max(1, len(fields)) <= 600_000
        from .lazy_fields import fields_from_solution, solution_arrays
        at_once = os.environ.get("HERTZON_EAGER_FIELDS") == "1" or \
            any(p.get("kind") == "Incident Plane Wave" for p in self.port_map)
        sol = solution_arrays(m, fields, self.fields_of(), excite, quad, self.curved_mesh(),
                              np.complex128 if at_once else np.complex64)
        if not at_once:   # only the solution: fields are computed when a plot needs them (hertzon.solver.lazy_fields)
            self.store.save_npz(f"solution_{label}.npz", **sol)
            info("Solution saved (field data is computed at the end of the analysis)")
            return
        # the same computation: it knows the place of every point in its curved tetrahedron, EMerge's interpolate has
        # to search for it (6 s per frequency in a model with many round bodies)
        try:
            self.store.save_npz(f"fields_{label}.npz", **fields_from_solution(sol))
        except Exception as ex:  # noqa: BLE001
            warn(f"Field export failed: {ex}")
            return
        try:     # an older on-demand solution of this label must not win over these fields
            (self.store.folder / f"solution_{label}.npz").unlink(missing_ok=True)
        except OSError:
            pass
        info("Fields saved")

    def huygens_surface(self) -> dict | None:
        """The surface of the far field integral: points vis (3, N), weighted normals wns (3, N) and the
        symmetry planes the far field is mirrored at; None without an open boundary."""
        if self.open_faces is None:
            return None
        m = self.m
        if getattr(self, "ff_bounds", None) is not None:
            b = np.array(self.ff_bounds, np.float64)
            skip = set()
            for _, ax, p in self.symmetry_planes():
                # only the solved half lies in the mesh; the face on the mirror plane is left out
                if b[ax] < p < b[ax + 3] or abs(p - b[ax]) < 1e-9 or abs(p - b[ax + 3]) < 1e-9:
                    lower = (self.ff_region[ax] + self.ff_region[ax + 3]) / 2 < p
                    b[ax + 3 if lower else ax] = p
                    skip.add((ax, 1 if lower else 0))
            vis, wns = box_quadrature(b, self.ff_panel, skip)
        else:
            try:
                surf = m.mesh.boundary_surface(self.open_faces.tags, inward_normal=False)
                vis = np.asarray(surf.edge_centers, np.float64)
                wns = np.zeros_like(vis)
                nrm, ar, t2e = surf.normals, surf.areas, surf.tri_to_edge
                for j in range(3):
                    np.add.at(wns.T, t2e[j], (nrm * ar / 3).T)
            except Exception as ex:  # noqa: BLE001
                warn(f"Far field surface not available: {ex}")
                return None
        out = {"vis": vis, "wns": wns}
        planes = self.symmetry_planes()
        if planes:
            out["sym_kind"] = np.array([p[0] for p in planes])
            out["sym_axis"] = np.array([p[1] for p in planes], np.int64)
            out["sym_pos"] = np.array([p[2] for p in planes], np.float64)
        if getattr(self, "ff_bounds", None) is None:
            gnd = self.ground_plane(vis, wns, planes)
            if gnd is not None:
                out["gnd_kind"], out["gnd_axis"] = np.array([gnd[0]]), np.array([gnd[1]], np.int64)
                out["gnd_pos"], out["gnd_dir"] = np.array([gnd[2]], np.float64), np.array([gnd[3]], np.int64)
        return out

    def ground_plane(self, vis: np.ndarray, wns: np.ndarray, planes: list) -> tuple | None:
        """An infinite ground plane under an open far-field surface: the open faces (PML or radiation) cover all
        sides of their bounding box but one, and that side is a flat outer boundary of the model (a Perfect E
        floor, or the default conducting boundary, e.g. a monopole on a ground with a PML on the other five
        sides). The far field then mirrors the surface fields at that plane (image theory) and is zero behind
        it: (E or H, axis, position, +1/-1 for the side the model is on). None if no side or more than one
        side is open, or the open side is a symmetry plane (mirrored as such) or not flat."""
        try:
            nodes = np.asarray(self.m.mesh.nodes, float)
        except Exception:  # noqa: BLE001
            return None
        lo, hi = vis.min(axis=1), vis.max(axis=1)
        size = float(np.max(hi - lo)) or 1.0
        tol = 1e-6 * size
        nrm = wns / np.maximum(np.linalg.norm(wns, axis=0), 1e-300)
        missing = []
        for ax in range(3):
            for side, pos in ((-1, lo[ax]), (1, hi[ax])):
                on = (np.abs(vis[ax] - pos) < tol) & (np.abs(nrm[ax]) > 0.99)
                if not on.any():
                    missing.append((ax, side, float(pos)))
        sym = {(ax, round(p / tol)) for _, ax, p in planes}
        missing = [m for m in missing if (m[0], round(m[2] / tol)) not in sym]
        if len(missing) != 1:
            return None
        ax, side, pos = missing[0]
        # the meshed domain ends at that plane: the open surface stops at an outer boundary, not in the air
        dom = nodes[ax].min() if side < 0 else nodes[ax].max()
        if abs(dom - pos) > tol:
            return None
        kind = "E"
        for b in self.design.boundaries:
            if b.enabled and (b.kind == "Perfect H" or (b.kind == "Symmetry" and b.props.get("Type") == "Perfect H")):
                try:
                    _, tags = self.selection_for(b)
                    tri = np.asarray(self.m.mesh.get_triangles(tags), np.int64)
                    pts = nodes[:, np.unique(np.asarray(self.m.mesh.tris)[:, tri])]
                    if pts.size and np.all(np.abs(pts[ax] - pos) < tol):
                        kind = "H"
                except Exception:  # noqa: BLE001
                    continue
        info(f"Far field: infinite {'conducting' if kind == 'E' else 'magnetic'} ground plane at "
             f"{'xyz'[ax]} = {scaling.size_text(pos)} (the far-field surface is mirrored there, no field behind it)")
        return kind, ax, pos, -side

    def save_huygens(self, fields: list, label: str) -> bool:
        """E/H on the open boundary for post-processed far fields (infinite spheres can be
        added or edited after the solve without analyzing again)."""
        surf = self.huygens_surface()
        if surf is None:
            return False
        vis, wns = surf["vis"], surf["wns"]
        out = dict(surf, stamp=np.array([time.time_ns()]))
        pw = self.plane_wave()
        if pw is not None:
            out["E0"] = np.array([abs(self.ev.value(pw.props.get("EMagnitude", "1") or "1"))])
            from ..model import planewave
            kv, _, _ = planewave.vectors(pw.props, self.ev)
            out["mono_dir"] = np.array([float(np.arccos(np.clip(-kv[2], -1, 1))), float(np.arctan2(-kv[1], -kv[0]))])
        mapping = None
        for k, fld in enumerate(fields):
            out[f"freq_{k}"] = np.array([float(fld.freq)])
            for port in self.fields_of():
                try:
                    excite(fld, port)
                    f2 = fld.relative if port.get("kind") == "Incident Plane Wave" else fld
                    if mapping is None:   # the point location (tet search) once, not once per port
                        mapping = np.asarray(fld.basis.interpolate_index(*vis), np.int64)
                    if (mapping >= 0).all():
                        _interp_known_tets(f2, *vis, mapping)
                        eh = f2
                    else:
                        eh = f2.interpolate(*vis)
                    E, H = (np.array([eh.Ex, eh.Ey, eh.Ez]), np.array([eh.Hx, eh.Hy, eh.Hz])) if eh is f2 else \
                        (np.asarray(eh.E), np.asarray(eh.H))
                    n = port["number"]
                    out[f"E_{k}_{n}"], out[f"H_{k}_{n}"] = E.astype(np.complex128), H.astype(np.complex128)
                    S = 0.5 * np.cross(E.T, np.conj(H).T).T
                    out[f"Prad_{k}_{n}"] = np.array([float(np.real(np.sum(S * wns)))])
                    if port.get("kind") == "Incident Plane Wave":
                        out[f"pw_{n}"] = np.array([1])
                except Exception as ex:  # noqa: BLE001
                    warn(f"Far field surface fields for port {port['number']} failed: {ex}")
        self.store.save_npz(f"huygens_{label}.npz", **out)
        self.save_losses(fields, label)
        return True

    def loss_model(self, fld):
        """The quadrature points of the lossy parts of the current mesh (power.LossModel), found once per mesh."""
        from .power import LossModel
        key = (id(self.m.mesh), np.shape(self.m.mesh.tets))
        if getattr(self, "_loss_key", None) != key:
            self._loss_model, self._loss_key = LossModel(self.m, fld, self.pml_tets()), key
        return self._loss_model

    def pml_tets(self) -> np.ndarray | None:
        """Tetrahedra of the PML layers (their complex material absorbs the outgoing wave: that power is
        radiated, not lost in the model), None without a PML."""
        tags = [int(t) for g in getattr(self, "pml_geos", []) or [] for t in g.tags]
        if not tags:
            return None
        return np.unique(np.asarray(self.m.mesh.get_tetrahedra(tags), np.int64))

    def pass_power(self, fields: list, Ss: list) -> dict | None:
        """Power balance of an adaptive pass: the largest |Prad + Ploss - Pacc| / Pin over the adaptive
        frequencies and ports (1 W incident at one port, Pacc = 1 - sum |S_mn|^2 over the column of n) and the
        radiation efficiencies Prad / (Prad + Ploss). None without a far field surface or ports."""
        from .power import loss_matrix
        surf = self.huygens_surface()
        ports = [p for p in self.fields_of() if p.get("kind") != "Incident Plane Wave"]
        if surf is None or not ports or not fields:
            return None
        vis, wns = surf["vis"], surf["wns"]
        model = self.loss_model(fields[0])
        mapping = np.asarray(fields[0].basis.interpolate_index(*vis), np.int64)
        bal, eff = 0.0, []
        for fld, S in zip(fields, Ss):
            S = np.atleast_2d(np.asarray(S))
            if S.shape[1] != len(ports):      # ports with several modes: the S columns are not the ports
                raise RuntimeError("the power balance needs one S-parameter column per port (one mode each)")
            L = loss_matrix(model, fld, ports, excite)
            for i, port in enumerate(ports):
                excite(fld, port)
                if (mapping >= 0).all():
                    _interp_known_tets(fld, *vis, mapping)
                    E, H = np.array([fld.Ex, fld.Ey, fld.Ez]), np.array([fld.Hx, fld.Hy, fld.Hz])
                else:
                    eh = fld.interpolate(*vis)
                    E, H = np.asarray(eh.E), np.asarray(eh.H)
                prad = float(np.real(np.sum(0.5 * np.cross(E.T, np.conj(H).T).T * wns)))
                ploss = max(0.0, float(np.real(L[i, i])))
                pacc = 1.0 - float(np.sum(np.abs(S[:, i]) ** 2))
                bal = max(bal, abs(prad + ploss - pacc))
                eff.append(prad / max(prad + ploss, 1e-300))
        return {"balance": bal, "eff": eff}

    def save_losses(self, fields: list, label: str) -> None:
        """losses_<label>.npz: the loss matrices L_k of the port excitations (Ploss = a^H L a, power.loss_matrix)
        for the efficiency Prad / (Prad + Ploss) and the power balance. A lossless model stores zero matrices
        (Ploss = 0, so readers outside Hertzon find every key); ok = 0 when the losses could not be computed (efficiency from Prad / Pacc then)."""
        ports = [p for p in self.fields_of() if p.get("kind") != "Incident Plane Wave"]
        out = {"ports": np.array([int(p["number"]) for p in ports], np.int64), "ok": np.array([0])}
        if ports and fields:
            try:
                from .power import loss_matrix
                model = self.loss_model(fields[0])
                for k, fld in enumerate(fields):
                    out[f"freq_{k}"] = np.array([float(fld.freq)])
                    out[f"Ploss_{k}"] = (np.zeros((len(ports), len(ports)), complex) if model.empty
                                         else loss_matrix(model, fld, ports, excite))
                out["ok"] = np.array([1])
            except Exception as ex:  # noqa: BLE001
                warn(f"Loss power not computed: {ex}")
                out = {"ports": out["ports"], "ok": np.array([0])}
        self.store.save_npz(f"losses_{label}.npz", **out)

    def symmetry_planes(self) -> list[tuple[str, int, float]]:
        """Symmetry boundaries as mirror planes of the far field: (E or H, axis 0/1/2, position in m). Only a
        plane parallel to a coordinate plane can be mirrored, and only one plane per axis."""
        planes: list[tuple[str, int, float]] = []
        m = self.m
        for kind, name, tags in getattr(self, "sym_faces", []):
            try:
                tris = np.asarray(m.mesh.get_triangles(tags), np.int64)
                pts = np.asarray(m.mesh.nodes)[:, np.unique(np.asarray(m.mesh.tris)[:, tris])]
            except Exception as ex:  # noqa: BLE001
                warn(f"{name}: symmetry plane not found in the mesh ({ex}); the far field is not mirrored there")
                continue
            span = np.ptp(pts, axis=1)
            ax = int(np.argmin(span))
            if span[ax] > 1e-6 * max(float(span.max()), 1e-12):
                warn(f"{name}: the symmetry faces are not one plane parallel to XY, YZ or ZX; "
                     "the far field is not mirrored there")
                continue
            pos = float(np.mean(pts[ax]))
            same = [p for p in planes if p[1] == ax]
            if same:
                if abs(same[0][2] - pos) > 1e-9 + 1e-6 * float(span.max()) or same[0][0] != kind:
                    warn(f"{name}: a second symmetry plane normal to {'XYZ'[ax]}; "
                         "the far field is mirrored only at the first one")
                continue
            planes.append((kind, ax, pos))
        return planes

    def antenna_pass(self, step: int) -> None:
        """Antenna parameters of an adaptive pass (Antenna Parameters report over the passes)."""
        if not self.design.spheres or not self.design.ports():
            return
        try:
            from .ffquant import record_antenna_pass
            record_antenna_pass(ResultStore(self.out), self.design, self.real_ev, step)
        except Exception as ex:  # noqa: BLE001
            warn(f"Antenna parameters of pass {step} not stored: {ex}")

    def save_farfields(self, fields: list, label: str) -> None:
        if not self.save_huygens(fields, label):
            if self.design.spheres:
                warn("Far field requested but no radiation/PML boundary present")
            return
        from .farfield_post import farfield
        for sph in self.design.spheres:
            try:
                farfield(ResultStore(self.out), self.design, sph.name, label, self.real_ev)
                info(f"Far field '{sph.name}' computed")
            except Exception as ex:  # noqa: BLE001
                warn(f"Far field '{sph.name}' failed: {ex}")

    def run_sweeps(self) -> None:
        """All enabled sweeps on the final mesh. SPARTA keeps its symbolic analysis from one batch of
        frequencies to the next (an interpolating sweep solves in batches, and the analysis costs two to three
        factorizations); EMerge's own adaptive sweep does the same with _reset_solvers=False."""
        global KEEP_SOLVER
        if self.sweep_solver and not self.sparta:
            self.set_sparta(self.sweep_solver)
        KEEP_SOLVER = self.sparta
        try:
            self._run_sweeps()
        finally:
            KEEP_SOLVER = False
            keep_fields(self.m, True)
            if self.solver is not None:
                self.solver.reset()
            if self.sparta:
                try:
                    self.m.mw.solveroutine.reset()
                except Exception:  # noqa: BLE001
                    pass

    def _run_sweeps(self) -> None:
        m, ev = self.m, self.ev
        sweeps = [s for s in self.setup.sweeps if s.props.get("Enabled", "True") == "True"]
        goal = os.environ.get("HERTZON_GOAL_SWEEP", "")
        if goal:
            # an optimization evaluation: the design keeps its sweeps (and with them its open region), only the
            # sweep the goals are on is solved ("LastAdaptive": none)
            sweeps = [s for s in self.setup.sweeps if s.name == goal]
        self.factor_memory()
        for i, sw in enumerate(sweeps):
            t = time.time()
            try:
                from . import mt_pardiso
                mt_pardiso.TIMES.update(assembly=0.0, solve=0.0)
            except Exception:  # noqa: BLE001
                mt_pardiso = None
            p = sw.props
            fr = sweep_frequencies(p, ev)
            one = single_point_warning(p, scaling.hz(fr))
            if one:
                warn(f"Sweep '{sw.name}' {one}")
            for nm, z in self.touchstone_elements:
                if len(fr) and (fr.min() < z.f[0] * (1 - 1e-9) or fr.max() > z.f[-1] * (1 + 1e-9)):
                    warn(f"{nm}: sweep '{sw.name}' goes beyond the Touchstone data ({z.f[0] / 1e9:g} to "
                         f"{z.f[-1] / 1e9:g} GHz); outside it the nearest data point is used")
            par = p.get("Parallel") == "True"
            if par and self.sparta:
                # EMerge's sweep worker threads only take solvers that release the GIL, so they would not
                # use SPARTA; SPARTA itself uses all cores (CPU) or the GPU on one frequency at a time
                info(f"Sweep '{sw.name}': SPARTA solves the frequencies one after another")
                par = False
            nw = max(1, int(os.environ.get("HERTZON_SWEEP_WORKERS", "2") or 2))
            prog = SweepProgress(sw.name, 65 + 30 * i / max(1, len(sweeps)), 30 / max(1, len(sweeps)))
            kind = p.get("SweepType", "Interpolating")
            if kind in ("Fast", "Discrete") or len(fr) <= 1:
                prog.planned = len(fr)
            prog.show()
            keep_fields(m, sweep_keeps_fields(p))
            basis = self.sweep_basis(p) if len(fr) > 1 else None
            if par and kind == "Interpolating" and len(fr) > 1 and self.model_solver() is not None:
                info(f"Sweep '{sw.name}': every frequency is factorized, as the sweep solves several in parallel. "
                     "Without 'Solve frequencies in parallel' most interpolating sweeps need one factorization and "
                     "finish sooner")
            if self.solver is not None and basis is None:
                self.solver.reset()         # EMerge factorizes every frequency: never two factorizations in memory
            if p.get("SweepType") == "Fast" and len(fr) > 1:
                from .fast_sweep import fast_sweep
                tol = max(1e-6, float(p.get("ErrorTolerance", "0.5")) / 100.0 * 0.02)
                f, S, z0, data = fast_sweep(m, fr, tol=tol, log=lambda s, n=sw.name: info(f"Fast sweep '{n}': {s}"),
                                            on_solved=prog.solved, solver=basis)
                self.save_s(sw.name, f, S, z0, solved=f)
                self.save_sweep_fields(sw, list(data.field)[-len(f):])
            elif p.get("SweepType", "Interpolating") == "Discrete":
                f, S, z0, data = solve_at(m, fr, parallel=par, n_workers=nw, on_solved=prog.solved)
                self.save_s(sw.name, f, S, z0, solved=f)
                self.save_sweep_fields(sw, list(data.field)[-len(f):])
            else:
                with basis.sweep(**self.sweep_accuracy(p)) if basis is not None else nullcontext():
                    self.interpolating_sweep(sw.name, fr, p, par, nw, prog, basis)
                if self.design.spheres:
                    info(f"Sweep '{sw.name}': an interpolating sweep stores S-parameters only; far fields over "
                         "frequency need a Discrete or Fast sweep with 'Save far fields'")
            if prog.done:
                with prog._lock:
                    prog.planned, prog.estimate = prog.done, False
                prog.show()
            self.step(f"Sweep {sw.name}", t)
            info(f"Sweep '{sw.name}' finished in {time.time() - t:.1f} s")
            if mt_pardiso is not None and mt_pardiso.TIMES["solve"] > 0:
                info(f"Sweep '{sw.name}': matrix assembly {mt_pardiso.TIMES['assembly']:.1f} s, PARDISO "
                     f"{mt_pardiso.TIMES['solve']:.1f} s (summed over the parallel frequencies)")

    def save_sweep_fields(self, sw, fields: list) -> None:
        """Volume fields (Save fields) and far field data (Save fields or Save far fields) of a Discrete or
        Fast sweep: the far field data alone are the fields on the radiation boundary, small next to the
        volume fields."""
        p = sw.props
        if p.get("SaveFields") == "True":
            self.save_fields(fields, sw.name)
        if schema.sweep_saves_far_fields(p):
            self.save_farfields(fields, sw.name)     # antenna parameters over f
        elif self.design.spheres:
            info(f"Sweep '{sw.name}': no far field data stored (turn on 'Save far fields' in the sweep for "
                 "patterns and antenna parameters over frequency)")

    def factor_memory(self) -> None:
        """PARDISO factor size of the final mesh: saved after the adaptive passes, read back by a run that
        only solves a sweep, so that the memory check of a parallel sweep knows it before the first solve."""
        try:
            from .fast_assembly import FACTOR
            if FACTOR.get("bytes"):
                self.store.write_json("solver_memory.json", dict(FACTOR))
                info(f"Matrix solve: {FACTOR['unknowns']} unknowns, {FACTOR['kind']}, "
                     f"factorization {FACTOR['bytes'] / 2 ** 30:.2f} GB")
            else:
                FACTOR.update(self.store.read_json("solver_memory.json", {}) or {})
        except Exception:  # noqa: BLE001
            pass

    def model_solver(self):
        """The solver of the adaptive passes and the sweeps of this setup (fast_sweep.ModelSolver), or None where the
        matrix solver of the setup has to solve every frequency itself: a GPU, or a solver that the fast sweep has no
        factorization of. HERTZON_HYBRID_SWEEP=0 switches it off."""
        if not self.own_factor or os.environ.get("HERTZON_HYBRID_SWEEP", "1") == "0":
            return None
        if self.solver is None:
            from .fast_sweep import ModelSolver
            self.solver = ModelSolver(self.m)
        return self.solver

    def sweep_basis(self, p: dict):
        """model_solver for a sweep with the properties p, None for one that factorizes every frequency: a Discrete
        sweep, or an interpolating one that solves several frequencies in parallel (which SPARTA never does)."""
        kind = p.get("SweepType", "Interpolating")
        if kind == "Discrete" or kind != "Fast" and p.get("Parallel") == "True" and not self.sparta:
            return None
        return self.model_solver()

    def sweep_accuracy(self, p: dict) -> dict:
        """What an interpolating sweep asks of a solution in the reduced basis (fast_sweep.ModelSolver.sweep): an
        estimated error of S of 1/500 of the error tolerance of the fit between the solved frequencies (1e-5 for
        0.5 %), and a relative residual that the estimate holds for. With wave ports that is a smaller one: in a
        waveguide with two modes, 1 % below the cutoff of the next, a residual of 3e-3 left an error of 6e-4 that the
        estimate did not see."""
        tol = float(p.get("ErrorTolerance", "0.5")) / 100.0
        rel = min(0.02, 4 * tol)
        if any(q.get("kind") == "Wave Port" for q in self.port_map):
            rel /= 20
        return {"tol": max(1e-6, rel), "s_error": tol / 500}

    def interpolating_sweep(self, name: str, fr: np.ndarray, p: dict, par: bool, nw: int,
                            prog: "SweepProgress | None" = None, basis=None) -> None:
        """Rational (vector fitting) interpolation with independent validation points. basis: the reduced solver
        that solves the frequencies (sweep_basis)."""
        m = self.m
        tol = float(p.get("ErrorTolerance", "0.5")) / 100.0
        nmax = int(p.get("MaxSolutions", "250"))
        f1, f2 = float(fr.min()), float(fr.max())
        # validation points from the reduced basis of the direct solutions (hybrid_sweep): 5 direct start
        # points are enough then, every check point that the basis cannot reach is solved directly
        from . import hybrid_sweep
        hyb = None
        if basis is None and os.environ.get("HERTZON_HYBRID_SWEEP", "1") != "0":
            hybrid_sweep.apply()
            hyb = hybrid_sweep.Hybrid(tol=max(1e-6, tol / 10))     # see hybrid_sweep for the measured errors
        # with k frequencies at a time, start and validation batches are multiples of k (no half
        # empty round: 6 instead of 5 start points with 2, validation points in rounds of k)
        k = _parallel_workers(m, 64, nw) if par else 1
        n_start, n_check = -(-(5 if hyb or basis else 7) // k) * k, -(-4 // k) * k
        # S has a branch point (square root) at the cutoff of a wave port mode inside the band, which no
        # rational function follows: each side of a cutoff is fitted on its own
        cuts = wave_port_cutoffs(m, f1, f2)
        for fc, labels in cuts:
            info(f"Sweep '{name}': {', '.join(labels)} {'is' if len(labels) == 1 else 'are'} cut off at "
                 f"{scaling.freq_text(fc, digits=5)}; the frequencies below and above it are interpolated separately")
        bands = split_at(fr, [fc for fc, _ in cuts])
        S_all: dict[float, np.ndarray] = {}
        errs: list[float] = []
        prog = prog or SweepProgress(name, 65, 30)
        prog.plan(sum(min(len(b), n_start) for b in bands), errs, tol, 1 if basis else 0, nmax)
        dense = []
        z0 = None
        hybrid_sweep.ACTIVE = hyb
        try:
            for band in bands:
                if len(band) <= n_start:
                    # as many frequencies as start points: solved directly
                    gf, Sm, z0, _ = solve_at(m, list(band), parallel=par, n_workers=nw, on_solved=prog.solved,
                                             announce=(name,))
                    for f in band:
                        S_all[float(f)] = Sm[int(np.argmin(np.abs(gf - f)))]
                    dense.append(np.array([S_all[float(f)] for f in band]))
                    continue
                part: dict[float, np.ndarray] = {}
                lo, hi = clear_of_cutoffs(band, [fc for fc, _ in cuts])
                fs: list[float] = list(np.linspace(lo, hi, n_start))
                edges = band_cutoffs(band, [(fc, cutoff_rows(labels, self.port_map) if TERMINALS is None
                                                 else frozenset()) for fc, labels in cuts])
                z0, Sd = self._interpolate(name, band, nmax, tol, fs, part, errs, n_check, par, nw, prog, hyb,
                                           known=S_all, cutoffs=edges, basis=basis)
                # the sweep frequencies between the last solution and a cutoff (start points keep clear of
                # it) are solved: a rational fit extrapolated towards the branch point at the cutoff swings
                # (R48 at 3.15 GHz, 0.2 % below its cutoff: S21 0.60 or 0.65 from run to run)
                gap = band_gap(band, part, [fc for fc, _ in cuts])
                if gap:
                    gf, Sm, z0g, _ = solve_at(m, gap, parallel=par, n_workers=nw, on_solved=prog.solved,
                                              announce=(name,))
                    z0 = z0 if z0 is not None else z0g
                    for f in gap:
                        part[float(f)] = Sm[int(np.argmin(np.abs(gf - f)))]
                if Sd is None:
                    ff = np.array(sorted(part))
                    Sd = _fit(_sparam_model(), ff, np.array([part[f] for f in ff]), edges)(band)
                for k_, f in enumerate(band):
                    # the solved frequencies keep their solution (the fit meets them only to its tolerance)
                    if float(f) in part:
                        Sd[k_] = part[float(f)]
                dense.append(Sd)
                S_all.update(part)
        finally:
            hybrid_sweep.ACTIVE = None
        if hyb or basis:
            info(f"Sweep '{name}': {(hyb or basis).summary()}")
        info(solved_frequencies_text(name, sorted(S_all)))
        self.save_s(name, fr, np.concatenate(dense), z0, solved=np.array(sorted(S_all)))

    def _interpolate(self, name, fr, nmax, tol, fs, S_all, errs, n_check, par, nw, prog, hyb, known=None,
                     cutoffs=(), basis=None):
        """Solves start and check frequencies into S_all until the curve between them meets tol. Returns the port
        impedances and S at the frequencies fr, None when the caller has to fit S_all.

        With a basis the curve is that of the reduced system (ReducedSolver.curve). It is checked where the field is
        largest between two solved frequencies, at a resonance, and done when three errors are within tol: at the last
        check frequencies, the change of the whole curve with them, and that of each solved frequency from the others.
        Otherwise, or when that curve does not get there, it is a rational fit of S_all, which is checked in the middle
        of the largest gaps and has to pass two checks in a row.
        known: solutions of other bands of the same sweep (they count towards MaxSolutions).
        cutoffs: those at the edges of the band (fitted in sqrt(f^2 - fc^2) where better, see results._cutoff_fit)."""
        SparamModel = _sparam_model()
        m = self.m
        known = known or {}
        z0 = None
        passes_ok = 0
        probe = fr[::len(fr) // 400 + 1]
        curve, error, missed = None, np.inf, 0          # of the reduced system: S at probe, its error at the last check
        turns = None
        while True:
            todo = [f for f in fs if f not in S_all]
            if basis is not None and todo:
                todo = basis.outwards(todo)
            if todo:
                if hyb is not None:
                    hyb.reduced = False             # start points: direct (in parallel when switched on)
                gf, Sm, z0, _ = solve_at(m, todo, parallel=par, n_workers=nw, on_solved=prog.solved,
                                         announce=(name,))
                for f in todo:
                    k = int(np.argmin(np.abs(gf - f)))
                    S_all[f] = Sm[k]
            ff = np.array(sorted(S_all))
            SS = np.array([S_all[f] for f in ff])
            full = len(ff) + len(known) >= nmax
            # validation: check the largest gaps
            # (next to a cutoff the gaps are measured in sqrt(f^2 - fc^2), which opens up where S turns fastest)
            x, f_of = cutoff_variable(ff, cutoffs)
            gaps = np.diff(x)
            checks = f_of((x[:-1] + x[1:]) / 2)
            order = np.argsort(gaps)[::-1]
            at = np.r_[probe, checks]
            if basis is not None and turns is None:
                turns = near_cutoffs(m, fr)
            found = basis.curve(at, S_all, turns) if basis is not None else None
            last, curve = curve, None
            if found is not None:
                curve, far = found[0][:len(probe)], found[2]
                # of each gap the frequency with the largest field, the middle where it changes little
                gap = np.r_[np.searchsorted(ff, probe) - 1, np.arange(len(gaps))].clip(0, len(gaps) - 1)
                u = (cutoff_variable(np.r_[ff[0], at], cutoffs)[0][1:] - x[gap]) / gaps[gap]
                field = np.where((u > 0.1) & (u < 0.9), found[1] * u * (1 - u), 0.0)
                here = np.array([np.flatnonzero(gap == i)[np.argmax(field[gap == i])] for i in range(len(gaps))])
                checks, at_checks = at[here], found[0][here]
                doubt = np.maximum(far[:-1], far[1:])
                if last is not None:
                    change = np.abs(curve - last).reshape(len(probe), -1).max(axis=1)
                    np.maximum.at(doubt, gap[:len(probe)], change)
                    error = max(error, float(doubt.max()))
                    missed = 0 if error <= tol else missed + 1
                if error <= tol or full:
                    if error > tol:
                        warn(f"Sweep '{name}': maximum number of solutions ({nmax}) reached")
                    return z0, basis.curve(fr, S_all, turns)[0]
                # first the gaps where the curve is not settled
                order = order[np.argsort(-np.where(doubt > tol, doubt, 0.0)[order], kind="stable")]
            if full:
                warn(f"Sweep '{name}': maximum number of solutions ({nmax}) reached")
                break
            pick = sorted(order[:n_check])
            cand = [float(checks[i]) for i in pick]
            fit = _fit(SparamModel, ff, SS, cutoffs) if curve is None or missed > 2 else None
            if hyb is not None and hyb.V is not None:
                gf, Sm = self._check_points(m, cand, {**known, **S_all}, par, nw, prog, hyb, name)
            else:
                gf, Sm, _, _ = solve_at(m, cand, parallel=par, n_workers=nw, on_solved=prog.solved,
                                        announce=(name,))
            err = error = 0.0
            for i, f in zip(pick, cand):
                k = int(np.argmin(np.abs(gf - f)))
                S_all[f] = Sm[k]
                if fit is not None:
                    err = max(err, float(np.max(np.abs(fit(np.array([f]))[0] - Sm[k]))))
                if curve is not None:
                    error = max(error, float(np.max(np.abs(at_checks[i] - Sm[k]))))
            if curve is None:
                error = np.inf
            emit("log", level="info", msg=f"Sweep '{name}': {len(S_all) + len(known)} solutions, max interpolation "
                                          f"error {err if curve is None else error:.2e}")
            passes_ok = passes_ok + 1 if fit is not None and err <= tol else 0
            if passes_ok >= 2:
                break
            errs.append(err if curve is None else error)
            prog.plan(len(S_all) + len(known), errs, tol, passes_ok if curve is None else 1, nmax)
            fs = sorted(S_all)
        return z0, None

    @staticmethod
    def _check_points(m, cand, S_all, par, nw, prog, hyb, name="Sweep"):
        """Check frequencies of the interpolating sweep: first all from the reduced basis (main thread,
        no factorization), then those the basis cannot reach directly (in parallel when switched on);
        their solutions join the basis."""
        info(f"Sweep '{name}': evaluating {scaling.freq_text(*cand)} from the reduced basis")
        hyb.reduced = hyb.probe = True
        hyb.missed = []
        try:
            gf, Sm, _, _ = solve_at(m, cand)
        finally:
            hyb.reduced = hyb.probe = False
        bad = np.array([any(np.isclose(f, g, rtol=1e-12, atol=0) for g in hyb.missed) for f in gf], bool)
        for _ in range(int((~bad).sum())):
            prog.solved()
        gf, Sm = gf[~bad], Sm[~bad]
        if bad.any():
            miss = [f for f in cand if not np.any(np.isclose(gf, f, rtol=1e-12, atol=0))]
            g2, S2, _, _ = solve_at(m, miss, parallel=par, n_workers=nw, on_solved=prog.solved,
                                    announce=(name, " (not reached by the reduced basis)"))
            gf, Sm = np.r_[gf, g2], np.concatenate([Sm, S2]) if len(Sm) else S2
            o = np.argsort(gf)
            gf, Sm = gf[o], Sm[o]
        return gf, Sm

    def run_eigen(self) -> None:
        """The lowest NumberOfModes eigenmodes at or above MinimumFrequency. The eigen solver returns the
        modes closest to its search frequency; below the first mode those are the static null space modes
        of the curl operator (f = 0), which EMerge drops. So the search frequency climbs from the minimum
        frequency until the modes found cover NumberOfModes modes below it."""
        p = self.setup.props
        fmin = self.ev.freq(p.get("MinimumFrequency", "1GHz"))
        n = max(1, int(p.get("NumberOfModes", "3")))
        t = time.time()
        found: list[complex] = []
        fields = {}         # eigenfrequency -> its field data (the mode's FEM solution)
        fs = fmin
        for k in range(EIGEN_SEARCHES):
            emit("progress", value=30 + 60 * k / EIGEN_SEARCHES,
                 text=f"Eigenmode solve, search at {scaling.freq_text(fs, digits=4)}")
            data = self.m.mw.eigenmode(search_frequency=fs, nmodes=n)
            for fld in data.field:      # the data set collects the modes of every search
                f = complex(getattr(fld, "freq", 0))
                if f.real >= fmin * (1 - 1e-6) and all(abs(f - g) > 1e-6 * abs(f) for g in found):
                    found.append(f)
                    fields[f] = fld
            found.sort(key=lambda f: f.real)
            if len(found) >= n and found[n - 1].real <= fs:
                break
            # not enough modes yet, or the highest wanted one lies above the search frequency (modes between
            # may be missing): search higher, at least just above the modes found so far
            fs = max(fs * EIGEN_STEP, found[min(n, len(found)) - 1].real * 1.01 if found else 0.0)
        else:
            if len(found) < n:
                warn(f"Eigenmode: {len(found)} of {n} modes found above {scaling.freq_text(fmin, digits=4)} "
                     f"(searched up to {scaling.freq_text(fs, digits=4)})")
        # lossless: the imaginary part is round-off (of either sign), Q is infinite
        modes = [{"freq": f.real, "Q": f.real / (2 * f.imag) if abs(f.imag) > 1e-12 * f.real else float("inf")}
                 for f in found[:n]]
        self.store.write_json("eigenmodes.json", modes)
        self.save_mesh()
        if modes:
            self.save_eigen_fields([fields[f] for f in found[:n]])
        self.step("Eigenmode", t)
        info("Eigenmodes: " + ", ".join(scaling.freq_text(x["freq"], digits=5) for x in modes))

    def save_eigen_fields(self, flds: list) -> None:
        """The field of every eigenmode as solution 'LastAdaptive': mode k is frequency index k (its
        eigenfrequency), with one excitation (number 1), so field plots, the fields calculator and animations
        show it like a driven solution. An eigenvector has no amplitude of its own: each mode is scaled to
        unit norm and turned in phase so that its largest coefficient is real (phase 0 shows the mode's
        strongest E field)."""
        from .lazy_fields import solution_arrays

        class _Mode:            # the eigenmode as the solution of one excitation, at its real frequency
            def __init__(self, fld):
                v = np.asarray(fld._field, np.complex128)
                i = int(np.argmax(np.abs(v)))
                nrm = np.linalg.norm(v)
                self._field = v * (np.exp(-1j * np.angle(v[i])) / nrm if nrm else 1.0)
                self.freq = float(np.real(fld.freq))
                self._dur = fld._dur
                self.basis = fld.basis

        try:
            modes = [_Mode(f) for f in flds]
            quad = np.asarray(self.m.mesh.tets).shape[1] * len(modes) <= 600_000
            self.store.save_npz("solution_LastAdaptive.npz",
                                **solution_arrays(self.m, modes, [{"number": 1, "kind": "Eigenmode"}],
                                                  lambda fld, port: None, quad, self.curved_mesh()))
            (self.store.folder / "fields_LastAdaptive.npz").unlink(missing_ok=True)   # an older solve's fields
            info("Eigenmode fields saved (solution 'LastAdaptive', one frequency per mode)")
        except Exception as ex:  # noqa: BLE001
            warn(f"Eigenmode fields not saved, field plots are not available: {ex}")


def _solver_stats(row: dict, step: int) -> None:
    """Unknowns, factorization (PARDISO iparm 15-17) and peak memory of the last solve: into the pass row
    (convergence.json) and the log."""
    try:
        from .fast_assembly import FACTOR
    except Exception:  # noqa: BLE001
        FACTOR = {}
    mem = peak_memory()
    if mem > 0:
        row["memory_mb"] = round(mem, 1)
    if FACTOR.get("bytes"):
        row["unknowns"] = int(FACTOR["unknowns"])
        row["factor_mb"] = round(FACTOR["bytes"] / 2 ** 20, 1)
        row["matrix"] = FACTOR["kind"]
        info(f"Pass {step}: {row['unknowns']} unknowns, {FACTOR['kind']}, factorization "
             f"{FACTOR['bytes'] / 2 ** 30:.2f} GB, peak memory {mem / 1024:.2f} GB")


def aligned_delta(S_old: np.ndarray, S_new: np.ndarray, track=None) -> tuple[float, float, float]:
    """Max |dS|, max d|S| and max dphase between passes, insensitive to the sign (phase) and order of port
    modes: S_new is compared in the gauge closest to S_old (port_modes.gauge_aligned; track = the match of the
    port mode fields with the previous pass)."""
    from .port_modes import gauge_aligned
    S_old, S_new = np.asarray(S_old, complex), np.asarray(S_new, complex)
    if S_old.shape != S_new.shape:
        return float("inf"), float("inf"), 180.0
    S_al = gauge_aligned(S_old, S_new, track)
    d = float(np.max(np.abs(S_al - S_old)))
    dm = float(np.max(np.abs(np.abs(S_al) - np.abs(S_old))))
    with np.errstate(all="ignore"):
        ph = np.angle(S_al / np.where(np.abs(S_old) > 1e-12, S_old, 1)) * 180 / np.pi
    ph[(np.abs(S_al) < 1e-6) | (np.abs(S_old) < 1e-6)] = 0
    return d, dm, float(np.max(np.abs(ph)))


def adaptive_loop(m, fa: list[float], p: dict, out: Path, on_pass=None, key: str = "", resume: dict | None = None,
                  power=None, ds_limits: list[float] | None = None,
                  sweep_load: tuple | None = (0, False, False), solver=None) -> dict:
    """Adaptive mesh refinement with the reference tool's semantics.

    Pass 1 solves the initial mesh; from pass 2 on Delta S is the maximum change of any S-parameter
    between consecutive passes. With several adaptive frequencies every pass solves all of them on one mesh:
    each frequency's error estimate is scaled to its own maximum and the largest per tetrahedron is refined
    (combine_frequency_errors); Multi-Frequencies converges when every frequency is below its own Max Delta S
    (ds_limits), Broadband when the mean Delta S of its frequencies is below Max Delta S. The loop stops after `MinimumConvergedPasses` consecutive converged
    passes (but not before `MinimumPasses`), at `MaximumPasses`, or when the tetrahedra limit is hit.
    With UsePowerBalance a pass also needs |Prad + Ploss - Pacc| / Pin <= MaxPowerBalance and an efficiency
    change <= MaxDeltaEfficiency; power(fields, Ss) computes them (Bridge.pass_power).
    sweep_load: (frequencies, fast) of the Discrete or Fast sweep on the final mesh (Bridge.sweep_load), so
    that the memory guard leaves room for the solutions it keeps; None: no sweep follows, the guard reserves
    only the next pass (#628: a 4x4 array without sweeps stopped a pass early on the reserve of a sweep).
    solver: fast_sweep.ModelSolver; it keeps the factorization and the solution of the last pass for the sweeps.
    """
    sweep = sweep_load is not None
    sweep_load = sweep_load or (0, False, False)
    from .emerge_compat import select_refinement_indices, tet_to_node
    maxp = max(1, int(p.get("MaximumPasses", "15")))
    PASS_PEAKS.clear()
    max_ds = float(p.get("MaximumDeltaS", "0.02"))
    # Max Delta S per adaptive frequency (Multi-Frequencies entries may carry their own)
    lims = list(ds_limits) if ds_limits is not None and len(ds_limits) == len(fa) else [max_ds] * len(fa)
    # Broadband converges on the mean Delta S of its frequencies, Multi-Frequencies when every frequency has
    # reached its own Max Delta S
    broadband = p.get("SolutionFrequencyMode") == "Broadband" and len(fa) > 1
    use_mat = p.get("UseMatrixConvergence") == "True"
    # Delta S of the complex S-parameters (default) or of their magnitudes only
    on_mag = p.get("DeltaSQuantity", "Complex S") == "Magnitude |S|"
    max_dm = float(p.get("MaxDeltaMag", "0.02")) if use_mat else float("inf")
    max_dp = float(p.get("MaxDeltaPhase", "2")) if use_mat else float("inf")
    use_pow = power is not None and p.get("UsePowerBalance") == "True"
    max_pb = float(p.get("MaxPowerBalance", "0.01") or "0.01") if use_pow else float("inf")
    max_de = float(p.get("MaxDeltaEfficiency", "0.01") or "0.01") if use_pow else float("inf")
    min_passes = max(2, int(p.get("MinimumPasses", "2")))
    min_conv = max(1, int(p.get("MinimumConvergedPasses", "1")))
    max_tets = int(float(p.get("MaximumRefinement", "1000000")))
    goal = float(p.get("PercentRefinement", "30"))
    incl = float(p.get("ErrorInclusion", "50")) / 100.0
    ratio0 = float(p.get("RefinementRatio", "0.6"))
    growth = float(p.get("GrowthRate", "1.6"))
    enforce = p.get("EnforceRefinementPercent", "True") == "True"

    passes: list[dict] = []
    S_prev = None
    passed = 0
    converged = False
    ratio = ratio0
    last_n = m.mesh.n_tets
    m.state.stash()
    _amr(m).reset()
    m._local_mesh = None
    m._aura_mesh = None
    m._aura_initial = np.asarray(m.mesh.nodes).T.copy()      # hzAURA state: checked when it is restored
    first = 1
    if resume and resume["passes"] and has_amr_mesh(resume) and len(resume["passes"]) <= maxp:
        # continue from the last adaptive mesh: rebuild it, re-solve its pass and go on refining
        try:
            restore_amr_mesh(m, resume, growth)
        except StaleMesh:
            resume = None
            warn("The stored adaptive mesh does not fit the model any more (its initial mesh changed, for "
                 "example the open region); the adaptive passes start again from the initial mesh")
    if resume:
        ratio = resume["ratio"]
        passes = resume["passes"][:-1]
        first = len(resume["passes"])
        if passes:
            S_prev = []
            for S in passes[-1]["S"]:
                v = np.array([complex(*x) for x in np.asarray(S, float).reshape(-1, 2)])
                n = int(round(math.sqrt(len(v))))
                S_prev.append(v.reshape(n, n) if n * n == len(v) else v)
            for r in reversed(passes):
                if not r.get("passed"):
                    break
                passed += 1
        last_n = m.mesh.n_tets
        seed_pass_peaks(passes)
        info(f"Continuing the adaptive analysis from pass {first} ({m.mesh.n_tets} tetrahedra)")
    t_pass = time.time()
    last = None
    stop = None              # why the passes ended (stop_reason in convergence.json)
    LAST_GUARD.clear()
    from .port_modes import ModeTracker
    tracker = ModeTracker()       # the port modes of every pass, matched to those of the previous pass
    for step in range(first, maxp + 1):
        if (out / "ABORT").exists():
            warn("Adaptive meshing aborted by user")
            stop = "aborted"
            break
        emit("progress", value=12 + 40 * (step - 1) / maxp, text=f"Adaptive pass {step} of max {maxp}")
        warn_memory_before_solve(f"Pass {step}", m.mesh.n_tets, passes[-1]["tets"] if passes else 0)
        m.data.sim.new(iter_step=step)
        fields, Ss = [], []
        samples = None
        faces = []                    # per frequency: what the solve imposes on the mesh faces (error estimate)
        z0 = np.array([50.0])
        for sf in fa:
            fresh_port_modes(m)
            with solver.adaptive_pass(sf == fa[0]) if solver is not None else nullcontext():
                data, conditions = m.mw._run_adaptive_mesh(step, sf)
            faces.append(conditions)
            fields.append(data.field[-1])
            Ss.append(np.array(data.scalar[-1].Sp))
            try:
                if data.scalar[-1].Z0 is not None:
                    z0 = np.asarray(data.scalar[-1].Z0)
            except Exception:  # noqa: BLE001
                pass
            _record_port_data(data.scalar[-1], sf, m)
            if sf == fa[0] and TERMINALS is None:
                try:
                    samples = tracker.sample(m, sf)
                except Exception:  # noqa: BLE001
                    samples = None
            if TERMINALS is not None:
                # convergence and results on the terminal S-parameters (unique for degenerate port modes)
                Ss[-1] = TERMINALS.transform([sf], Ss[-1][None], list(data.scalar[-1]._portnumbers), DEEMBED)[0]
                z0 = TERMINALS.zref
        last = (list(fa), list(Ss), z0, list(fields), m.mesh.n_tets)
        row = {"pass": step, "tets": int(m.mesh.n_tets), "time": time.time() - t_pass,
               "S": [[[float(v.real), float(v.imag)] for v in S.ravel()] for S in Ss]}
        _pass_port_data(row, fa)
        if passes:
            row["delta_tets"] = 100.0 * (m.mesh.n_tets / max(1, passes[-1]["tets"]) - 1)
        _solver_stats(row, step)
        if use_pow:
            exc = [dict(getattr(fl, "excitation", {}) or {}) for fl in fields]
            try:
                emit("progress", value=12 + 40 * (step - 0.8) / maxp, text=f"Pass {step}: power balance")
                pw = power(fields, Ss)
            except Exception as e:  # noqa: BLE001
                warn(f"Pass {step}: power balance not computed ({e}); the pass is judged on Delta S only")
                pw = None
            for fl, ex in zip(fields, exc):
                fl.excitation = ex
            if pw is not None:
                row["power_balance"] = pw["balance"]
                row["eff"] = pw["eff"]
                prev = passes[-1].get("eff") if passes else None
                if prev is not None and len(prev) == len(pw["eff"]):
                    row["delta_eff"] = max(abs(a - b) for a, b in zip(prev, pw["eff"]))
        track = tracker.match(samples) if samples is not None else None
        if track is not None and track[1]:
            info(f"Pass {step}, port modes matched by their fields: " + "; ".join(track[1]))
        if S_prev is not None:
            ds = [aligned_delta(a, b, track if len(fa) == 1 or k == 0 else None) for k, (a, b) in enumerate(zip(S_prev, Ss))]
            if on_mag:
                ds = [(d[1], d[1], d[2]) for d in ds]
            row["delta_s"] = max(d[0] for d in ds)
            row["delta_mag"] = max(d[1] for d in ds)
            row["delta_phase"] = max(d[2] for d in ds)
            if len(fa) > 1:
                row["delta_s_freq"] = [float(d[0]) for d in ds]
            if broadband:
                row["delta_s"] = float(np.mean([d[0] for d in ds]))
                ok_s = row["delta_s"] <= max_ds
            else:
                ok_s = all(d[0] <= lim for d, lim in zip(ds, lims))
            ok = ok_s and row["delta_mag"] <= max_dm and row["delta_phase"] <= max_dp
            if "power_balance" in row:
                ok = ok and row["power_balance"] <= max_pb and row.get("delta_eff", float("inf")) <= max_de
            passed = passed + 1 if ok else 0
            row["passed"] = ok
        S_prev = Ss
        passes.append(row)
        _save_pass_results(out, fa, Ss, z0, passes, max_ds)
        if key:
            _save_amr_state(out, key, _amr(m), ratio, passes, fa, m)
        emit("pass", **{k: v for k, v in row.items() if k not in ("S", "S_ports")})
        t_pass = time.time()
        if passed >= min_conv and step >= min_passes:
            converged = True
            stop = "converged"
            info(f"Pass {step}: converged (Delta S = {row['delta_s']:.4g})")
            break
        if step == maxp:
            stop = "max_passes"
            break
        if m.mesh.n_tets >= max_tets:
            warn(f"Maximum number of tetrahedra reached ({m.mesh.n_tets} >= {max_tets})")
            stop = "tetrahedra_limit"
            break
        metal, pct = inside_metal(m, goal)
        if next_pass_too_large(m.mesh.n_tets, pct, sweep=sweep, n_exc=_excitations(fields[-1], Ss[-1]),
                               points=sweep_load[0], fast=sweep_load[1],
                               fields=sweep_load[2] if len(sweep_load) > 2 else True):
            stop = "memory_guard"
            break
        if solver is not None:
            solver.reset()          # another pass follows: this factorization is not used again
        if on_pass is not None:
            # current mesh + fields as "LastAdaptive" so they can be plotted while the solve continues
            exc = [dict(getattr(fl, "excitation", {}) or {}) for fl in fields]
            try:
                emit("progress", value=12 + 40 * (step - 0.7) / maxp, text=f"Pass {step}: saving mesh and fields")
                on_pass(fields, step)
            except Exception as e:  # noqa: BLE001
                warn(f"Could not store intermediate mesh/fields: {e}")
            for fl, ex in zip(fields, exc):
                fl.excitation = ex
        # ---- refine ----------------------------------------------------------------------------
        emit("progress", value=12 + 40 * (step - 0.5) / maxp,
             text=f"Pass {step}: estimating solution error" + (" (first run compiles solver kernels, "
                                                                 "this can take a few minutes)" if _first_run() else ""))
        info(f"Pass {step}: estimating solution error and refining the mesh")
        t_err = time.time()
        errors = np.empty((m.mesh.n_tets, len(fa)))
        lengths = None
        for i in range(len(fa)):
            err, lengths = fields[i]._solution_quality(faces[i])
            errors[:, i] = err
        errors[metal] = 0.0
        error = finite_error(combine_frequency_errors(errors), fields[0] if fields else None, step)
        info(f"Pass {step}: error estimate {time.time() - t_err:.2f} s ({m.mesh.n_tets} tetrahedra)")
        if error is None:
            stop = "error_estimate"
            break
        emit("progress", value=12 + 40 * (step - 0.4) / maxp, text=f"Pass {step}: refining the mesh")
        t_ref = time.time()
        ids = select_refinement_indices(error, incl)[::-1]
        included = np.zeros(m.mesh.n_tets, dtype=np.bool_)
        included[ids] = True
        coords, sizes = tet_to_node(m.mesh.nodes, m.mesh.tets, lengths, included)
        method = str(p.get("RefinementMethod", ""))
        # the current mesh, kept for the stable fallback: a failed local pass may already have reset the model
        snap = (np.asarray(m.mesh.nodes), np.asarray(m.mesh.tets), m.mesh.n_tets)
        grow = _refine_delaunay(m, error, lengths, pct, growth, step, out) if method.startswith("Local") else None
        if grow is None and method.startswith(AURA_METHODS):
            grow = _refine_aura(m, error, pct, step)
        if grow is not None:
            bad = mesh_defects(m)
            if bad:
                # a local refinement that left a mesh the solver cannot use (thin slots, folded channels):
                # this pass is re-meshed instead, the following ones refine locally again
                warn(f"Pass {step}: the locally refined mesh is not usable ({bad}); re-meshing the model "
                     "with the current element sizes instead")
                m._local_mesh = None
                m._aura_mesh = None
                grow = None
        if grow is not None:
            pass
        elif method.startswith("Remesh (stable") or method.startswith("Local") or method.startswith(AURA_METHODS):
            grow = _refine_stable(m, error, lengths, pct, growth, step, snap)
        else:
            # keep the ratio that hit the target in the previous pass (good first guess)
            _amr(m).add_refinement_points(coords, sizes, ratio * np.ones_like(sizes))
            m._reset_mesh()
            _amr(m).set_refinement_function(growth, 2.0)
            m.generate_mesh(True)
            grow = (m.mesh.n_tets / last_n - 1) * 100
            # enforce the requested refinement percentage: bisect the size ratio (smaller ratio = finer)
            lo_r, hi_r, tries = 0.02, 0.98, 0
            info(f"Pass {step}: refined mesh has {m.mesh.n_tets} tetrahedra (+{grow:.1f}%, target {pct:g}%)")
            while enforce and tries < 4 and (grow < pct * 0.5 or grow > pct * 2.0):
                tries += 1
                emit("progress", value=12 + 40 * (step - 0.3) / maxp,
                     text=f"Pass {step}: adjusting refinement to reach {pct:g}% (attempt {tries})")
                if grow < pct * 0.5:
                    hi_r = ratio
                else:
                    lo_r = ratio
                # added elements scale roughly with size^-3: aim straight at the target, stay inside
                # the bracket (plain bisection from 0.02..0.98 overshot and needed several re-meshes)
                guess = ratio * (max(grow, 1.0) / pct) ** (1 / 3)
                ratio = float(guess if lo_r < guess < hi_r else np.sqrt(lo_r * hi_r))
                _amr(m).set_ratio(ratio)
                m._reset_mesh()
                _amr(m).set_refinement_function(growth, 2.0)
                m.generate_mesh(True)
                grow = (m.mesh.n_tets / last_n - 1) * 100
        info(f"Pass {step + 1}: mesh refined to {m.mesh.n_tets} tetrahedra (+{grow:.1f}%) "
             f"in {time.time() - t_ref:.2f} s")
        bad = mesh_defects(m)
        if bad:
            warn(f"Pass {step + 1}: the refined mesh has defects ({bad}); its solve may fail or give NaN")
        last_n = m.mesh.n_tets
    if not converged and passes and passes[-1].get("power_balance", 0) > max_pb:
        warn(f"Power balance {100 * passes[-1]['power_balance']:.2g} % of the incident power after the last pass "
             f"(target {100 * max_pb:.2g} %): Prad + Ploss differs from the accepted power. More passes, a finer "
             "initial mesh, or more space to the open boundary (padding) or a PML usually help")
    m.state.reload()
    m.state.store_geometry_data()
    res = {"passes": passes, "converged": converged, "max_delta_s": max_ds}
    stop_info(res, stop, passes, maxp)
    if use_pow:
        res["max_power_balance"], res["max_delta_eff"] = max_pb, max_de
    if last is not None and last[4] == m.mesh.n_tets:
        res["_last"] = last          # solution of the final mesh: no need to solve it again
    return res


from .keys import CONVERGENCE_KEYS, model_key, setup_key  # noqa: E402
AMR_STATE = "amr_state.npz"


def _save_amr_state(out: Path, key: str, amr, ratio: float, passes: list, fa, m=None) -> None:
    try:
        arr = {k: (np.asarray(getattr(amr, k)) if getattr(amr, k) is not None else np.zeros(0))
               for k in ("_amr_coords", "_amr_sizes", "_amr_ratios", "_amr_new")}
        tmp = out / (AMR_STATE + ".tmp.npz")
        mesh = getattr(m, "_local_mesh", None) if m is not None else None
        if mesh:
            arr.update({"_mesh_" + k: v for k, v in mesh.items()})
        elif m is not None and getattr(m, "_aura_mesh", None) is not None and m._aura_mesh is m.mesh:
            # hzAURA changes EMerge's mesh directly (gmsh never sees it): store its nodes, tets and tags
            from emerge._emerge.aura.emerge_tools import mesh_to_aura_inputs
            arr.update({"_aura_" + k: v for k, v in mesh_to_aura_inputs(m.mesh).items() if k != "periodic_pairs"})
            arr["_aura_initial_nodes"] = m._aura_initial
        np.savez(tmp, key=np.array(key), ratio=np.array(ratio), passes=np.array(json.dumps(passes)),
                 fa=np.asarray(fa, float), **{k.strip("_"): v for k, v in arr.items()})
        os.replace(tmp, out / AMR_STATE)
    except Exception as e:  # noqa: BLE001
        warn(f"Could not store the adaptive mesh state: {e}")


def current_path(points, segments: int = 500):
    """An integration line of EMerge through the points (m), every side in that many pieces, for the current of a
    conductor that it passes at a distance. The field is smooth there, so it keeps its pieces: EMerge cuts the lines on a
    refined port face down to its smallest edge, which took half of the time of a line model."""
    from emerge._emerge.coord import Line

    class Path(Line):
        def subsample(self, n: int):
            return self
    pts = np.asarray(points, float)
    u = np.arange(1, segments + 1)[:, None] / segments
    return Path(*np.vstack([pts[:1]] + [a + (b - a) * u for a, b in zip(pts, pts[1:])]).T)


def line_on_sheet(start, end, lo, hi) -> bool:
    """Does the middle of the line start-end lie inside the bounding box lo-hi of a sheet? A tenth of the line
    length is allowed as margin (a sheet parallel to an axis has a flat box)."""
    start, end = np.asarray(start, float), np.asarray(end, float)
    mid, pad = (start + end) / 2, 0.1 * float(np.linalg.norm(end - start))
    return bool(np.all(mid >= np.asarray(lo, float) - pad) and np.all(mid <= np.asarray(hi, float) + pad))


def _material_of_tet(field, t: int) -> str:
    """'er = ..., ur = ...' of tetrahedron t: one value when the material is isotropic, else the diagonal."""
    def one(a):
        if a is None:
            return "?"
        a = np.asarray(a)
        M = a[:, :, t] if a.ndim == 3 else np.eye(3) * a[t]
        d = np.diag(M)
        if np.allclose(M, np.diag(d)) and np.allclose(d, d[0]):
            return f"{complex(d[0]):.4g}"
        return "[" + ", ".join(f"{complex(x):.4g}" for x in d) + "]"
    return f"er = {one(getattr(field, '_der', None))}, ur = {one(getattr(field, '_dur', None))}"


def combine_frequency_errors(errors: np.ndarray) -> np.ndarray:
    """One error per tetrahedron from the errors at several adaptive frequencies (columns of errors).

    Each frequency's error is scaled to its own largest finite value before the maximum is taken, so every
    frequency refines its own worst tetrahedra. Without the scaling the highest frequency (largest error
    everywhere when the field has the same shape, as in a plain waveguide) chose every tetrahedron and
    Broadband / Multi-Frequencies gave the mesh of a single solution at the highest frequency. The result
    keeps the scale of the largest error. A single frequency is returned unchanged."""
    errors = np.asarray(errors, float)
    if errors.ndim == 1:
        return errors
    if errors.shape[1] == 1:
        return errors[:, 0]
    scaled = errors.copy()
    top = 0.0
    for i in range(errors.shape[1]):
        col = errors[:, i]
        fin = col[np.isfinite(col)]
        mx = float(fin.max()) if fin.size else 0.0
        if mx > 0:
            scaled[:, i] = col / mx
            top = max(top, mx)
    return scaled.max(axis=1) * (top if top > 0 else 1.0)


def inside_metal(m, percent: float) -> tuple[np.ndarray, float]:
    """(tets, percent): the tetrahedra inside conductors, where the error of the refinement has to be 0, and the growth
    of the mesh when those in copper and other metals with a surface impedance do not count.

    The solve leaves the inside of a conductor out, but EMerge estimates an error there as well: the field on the
    surface of copper goes on into the tetrahedra behind it, where the conductivity makes it the largest error of the
    model. The passes refined the metal along its edges, the field outside converged late or stopped short of its
    solution, and the loss of a solid trace came out 17 % too high. Without those tetrahedra a pass would put its whole
    percentage outside and need more memory than before, so it counts only the tetrahedra there. A perfect conductor
    has no field on its surface and no such error: its tetrahedra count."""
    from .emerge_patches import conductor_tets
    tets, metal = conductor_tets(m.mw)
    return tets, round(percent * (1 - len(metal) / m.mesh.n_tets), 1) if len(metal) else percent


def scattering_faces(m, fld):
    """What a plane wave solve imposes on the mesh faces, for EMerge's error estimate (a driven solve returns it)."""
    from emerge._emerge.physics.microwave.adaptive_mesh import FaceResidualData
    mw, asm, bcs = m.mw, m.mw.assembler, m.mw.bc.boundary_conditions
    er, ur, cond = asm._assemble_materials(mw.mat_assy, fld.basis, fld.freq)
    tets = asm._find_conductor_tets(fld.basis, bcs, cond)
    pec = np.flatnonzero(asm._collect_pec_dofs(asm._system, m.mesh, bcs, tets, cond))
    return FaceResidualData(fld, bcs, pec, tets, er, ur)


def finite_error(error: np.ndarray, field=None, step: int = 0) -> np.ndarray | None:
    """The error estimate with NaN/inf entries set to 0, so those tetrahedra are left out of the
    refinement instead of ending the analysis. Says which tetrahedra (and their materials) were affected;
    None when no tetrahedron has a finite error: then the refinement cannot go on."""
    error = np.asarray(error, float)
    bad = ~np.isfinite(error)
    if not bad.any():
        return error
    ids = np.flatnonzero(bad)
    if bad.all():
        warn(f"Pass {step}: the error estimate is not finite (NaN) in all {len(error)} tetrahedra "
             f"(tet 0: {_material_of_tet(field, 0) if field is not None else '?'}); the mesh cannot be refined, "
             "the adaptive analysis stops with this pass.")
        return None
    shown = []
    for t in ids[:3]:
        try:
            shown.append(f"tet {int(t)} ({_material_of_tet(field, int(t))})" if field is not None else f"tet {int(t)}")
        except Exception:  # noqa: BLE001
            shown.append(f"tet {int(t)}")
    warn(f"Pass {step}: the error estimate is not finite (NaN) in {len(ids)} of {len(error)} tetrahedra: "
         + ", ".join(shown) + (", ..." if len(ids) > 3 else "")
         + ". These tetrahedra are left out of this refinement.")
    out = error.copy()
    out[bad] = 0.0
    return out


def _refine_local(m, props, coords, sizes, ratio: float, growth: float, pct: float, error=None,
                  lengths=None) -> bool:
    """refinement: change the mesh locally instead of re-meshing the whole model.

    Mmg: the tetrahedra with the largest error are halved in size (
    graded with the growth rate); how many of them are refined is chosen so that the mesh grows by
    the refinement percentage. Local: bisection towards EMerge's AMR size field.
    Returns False when the model needs the classic re-mesh (setting, periodic cells or an error)."""
    method = props.get("RefinementMethod", "Remesh")
    if method != "Mmg":              # the former "Local" bisection was removed: old setups re-mesh
        return False
    from . import local_refine as LR
    from .emerge_patches import amr_size_at
    if not LR.supported(m):
        return False
    if method == "Mmg":
        from . import mmg_refine
        if not mmg_refine.available():
            warn("Mmg is not installed (pip install pymmg); re-meshing the model instead")
            return False
    try:
        if method == "Mmg" and error is not None and lengths is not None:
            from types import SimpleNamespace
            from .emerge_compat import tet_to_node
            order = np.argsort(-np.asarray(error))
            nodes, tets = m.mesh.nodes, m.mesh.tets

            def size_for(frac: float):
                k = int(np.clip(round(frac * len(order)), 1, len(order)))
                inc = np.zeros(len(order), dtype=np.bool_)
                inc[order[:k]] = True
                c, sz = tet_to_node(nodes, tets, lengths, inc)
                pts = SimpleNamespace(_amr_coords=c, _amr_sizes=sz, _amr_ratios=MMG_SHRINK * np.ones_like(sz))
                return lambda P: amr_size_at(pts, growth, 2.0, P)
            m._local_mesh = mmg_refine.refine_with_mmg(m, size_for, pct, growth)
            return True
        amr = _amr(m)
        amr.add_refinement_points(coords, sizes, ratio * np.ones_like(sizes))
        size_at = lambda pts: amr_size_at(amr, growth, 2.0, pts)  # noqa: E731
        m._local_mesh = LR.refine_to_size(m, size_at, pct)
        return True
    except Exception as e:  # noqa: BLE001
        warn(f"Local mesh refinement failed ({e}); re-meshing the model instead")
        m._local_mesh = None
        return False


def _refine_bisect(m, error, lengths, pct: float, growth: float, step: int) -> bool:
    """Hybrid (local): the worst tets are bisected in place (nested meshes) and bad tets are
    repaired locally. When the element quality has dropped too far below the first mesh's, the model is
    re-meshed once with the current element sizes (clean elements, same resolution) and refined there."""
    from . import bisect, local_refine as LR
    if not LR.supported(m):
        return False
    try:
        q = bisect.mesh_quality(m)
        q1 = float(np.percentile(q, 1))
        if not getattr(m, "_q1_ref", None):
            m._q1_ref = q1
        if q1 < HYBRID_REMESH_QUALITY * m._q1_ref:
            info(f"Pass {step}: element quality dropped ({q1:.3f} vs {m._q1_ref:.3f} at start); re-meshing "
                 "with the current element sizes")
            _refine_stable(m, error, lengths, pct, growth, step)
            m._local_mesh = None
            return True
        grow, m._bis_frac = bisect.refine_emerge(
            m, error, pct, float(getattr(m, "_bis_frac", 0.0)) or pct / 100.0 / 6.0,
            log=lambda s: info(f"Pass {step}: {s}"))
        m._local_mesh = LR.LocalMesh().to_arrays()        # stored for resuming
        return True
    except Exception as e:  # noqa: BLE001
        warn(f"Hybrid refinement failed ({e}); re-meshing the model instead")
        return False


def _refine_zone(m, error, pct: float, step: int) -> bool:
    """Zone (local): re-mesh only a zone around the worst tets with Mmg, all else frozen."""
    from . import mmg_refine, local_refine as LR
    if not LR.supported(m) or not mmg_refine.available():
        return False
    try:
        mmg_refine.zone_refine(m, error, pct, log=lambda s: info(f"Pass {step}: {s}"))
        m._local_mesh = LR.LocalMesh().to_arrays()        # stored for resuming
        return True
    except Exception as e:  # noqa: BLE001
        warn(f"Zone re-mesh failed ({e}); re-meshing the model instead")
        return False


def _hybrid_local(p: dict, step: int) -> bool:
    """Hybrid: is the refinement after pass ``step`` local (else a full re-mesh)?"""
    n0 = int(float(p.get("HybridRemeshPasses", "4") or 4))
    if step <= n0:
        return False
    if "alternating" in str(p.get("RefinementMethod", "")):
        # after the first re-mesh passes: blocks of local and re-mesh passes take turns
        block = max(1, int(float(p.get("HybridBlockPasses", "2") or 2)))
        return ((step - n0 - 1) // block) % 2 == 0
    return True


HYBRID_REMESH_QUALITY = 0.5     # Hybrid: re-mesh once the 1 % quality falls below half of the first mesh's


def _refine_stable(m, error, lengths, pct: float, growth: float, step: int, snap=None) -> float:
    """Remesh (stable): the whole model is re-meshed, but the size field holds every current node's
    element size (ratio 1) and only halves it at the nodes of the worst elements. Regions that are not
    refined keep their mesh size, so consecutive meshes are nearly nested (local) and Delta S is
    not polluted by re-meshing noise. The number of refined elements is chosen to grow the mesh by
    the refinement percentage."""
    nodes, tets, n0 = snap if snap is not None else (np.asarray(m.mesh.nodes), np.asarray(m.mesh.tets), m.mesh.n_tets)
    nn = nodes.shape[1]
    lengths = np.asarray(lengths, float)
    acc = np.zeros(nn)
    cnt = np.zeros(nn)
    for k in range(4):
        np.add.at(acc, tets[k], lengths)
        np.add.at(cnt, tets[k], 1)
    hnode = acc / np.maximum(cnt, 1)
    order = np.argsort(-np.asarray(error))
    frac = float(getattr(m, "_stable_frac", 0.0)) or pct / 100.0 / 5.0
    amr = _amr(m)
    grow = 0.0
    for attempt in range(5):
        k = int(np.clip(round(frac * len(order)), 1, len(order)))
        ratio = np.ones(nn)
        ratio[np.unique(tets[:, order[:k]])] = 0.5
        amr._amr_coords = nodes.astype(float)
        amr._amr_sizes = hnode.copy()
        amr._amr_ratios = ratio
        amr._amr_new = (ratio < 1).astype(float)
        m._reset_mesh()
        amr.set_refinement_function(growth, 2.0)
        m.generate_mesh(True)
        grow = (m.mesh.n_tets / n0 - 1) * 100
        info(f"Pass {step}: stable re-mesh, {k} elements halved -> {m.mesh.n_tets} tetrahedra (+{grow:.1f}%)")
        if pct * 0.6 <= grow <= pct * 1.6 or attempt == 4:
            break
        emit("progress", value=50, text=f"Pass {step}: adjusting refinement to reach {pct:g}% (attempt {attempt + 1})")
        frac = float(np.clip(frac * pct / max(grow, 1.0), 1e-4, 0.9))
    m._stable_frac = frac
    _stable_without_slivers(m, amr, growth, step)
    return (m.mesh.n_tets / n0 - 1) * 100


def _stable_without_slivers(m, amr, growth: float, step: int, tries: int = 3) -> None:
    """The stable re-mesh with the same size field again, when gmsh left tetrahedra without volume (slivers
    between nearly touching or tangent faces): their element matrices hold NaN and the pass failed or gave NaN
    S-parameters (#694). As remesh_degenerate for the initial mesh: another random seed of the mesher first, then
    gmsh's own optimizer (swaps and smoothing, boundaries kept). Not gmsh's Netgen optimizer: it crashed the
    process on a patch with a copper ground solid. A pass without slivers keeps its mesh and its time."""
    from .bisect import mesh_quality
    try:
        import gmsh
        bad = int((mesh_quality(m) < DEGENERATE_QUALITY).sum())
    except Exception:  # noqa: BLE001
        return
    if not bad:
        return
    seed = gmsh.option.getNumber("Mesh.RandomSeed")

    def remesh() -> int:
        m._reset_mesh()
        amr.set_refinement_function(growth, 2.0)
        m.generate_mesh(True)
        return int((mesh_quality(m) < DEGENERATE_QUALITY).sum())
    try:
        for k in range(1, tries + 1):
            warn(f"Pass {step}: the stable re-mesh has {bad} tetrahedra without volume; meshing again with "
                 f"another seed ({k} of {tries})")
            gmsh.option.setNumber("Mesh.RandomSeed", seed + 7 * k)
            bad = remesh()
            if not bad:
                info(f"Pass {step}: re-meshed without slivers, {m.mesh.n_tets} tetrahedra")
                return
        warn(f"Pass {step}: still {bad} tetrahedra without volume; optimizing the mesh with gmsh")
        generate = gmsh.model.mesh.generate

        def generate_and_optimize(dim=3):
            generate(dim)
            gmsh.model.mesh.optimize("")
        gmsh.model.mesh.generate = generate_and_optimize
        try:
            bad = remesh()
        finally:
            gmsh.model.mesh.generate = generate
        if not bad:
            info(f"Pass {step}: optimized mesh without slivers, {m.mesh.n_tets} tetrahedra")
    except Exception as ex:  # noqa: BLE001
        warn(f"Pass {step}: meshing again failed ({ex})")
    finally:
        gmsh.option.setNumber("Mesh.RandomSeed", seed)


def _refine_delaunay(m, error, lengths, pct: float, growth: float, step: int, out=None):
    """Local (Delaunay): local local refinement with hzmesh. Every node and every element outside
    the refinement zone stays exactly as it is; inside, new nodes are inserted by constrained Delaunay
    refinement (curved CAD surfaces are followed). Returns the growth in percent, None when the model
    has to be re-meshed instead (library missing, periodic cells, error)."""
    try:
        from . import local_refine as LR
        from ..mesher import adapt
        if out is not None:            # a failed refinement saves its input there (mesher/replay.py)
            adapt.FAIL_DIR = str(out)
        if not LR.supported(m) or not adapt.available():
            warn("Local (Delaunay) refinement is not available here; re-meshing the model instead")
            return None
        grow, m._dm_frac, m._local_mesh, st = adapt.refine_model(
            m, error, lengths, pct, growth, float(getattr(m, "_dm_frac", 0.0) or 0.0),
            log=lambda s: info(f"Pass {step}: {s}"), first=getattr(m, "_local_mesh", None) is None)
        info(f"Pass {step}: local Delaunay refinement -> {m.mesh.n_tets} tetrahedra (+{grow:.1f}%), "
             f"min. quality {st['qmin']:.3f}, {st['t_total']:.2f} s (EMerge import {st['t_load']:.2f} s)")
        return grow
    except Exception as e:  # noqa: BLE001
        warn(f"Local (Delaunay) refinement failed ({e}); re-meshing the model instead")
        m._local_mesh = None
        return None


AURA_METHODS = ("hzAURA", "AURA")   # "AURA (EMerge)" is the former name of "hzAURA (EMerge)" (scripts, AI clients)


def _refine_aura(m, error, pct: float, step: int):
    """hzAURA (EMerge): EMerge's own local refinement, longest-edge bisection of the worst tets followed by
    flips and smoothing. Every old node stays. Returns the growth in percent, None when it failed (the
    caller then re-meshes with the stable size field)."""
    try:
        from emerge._emerge.aura import BrepSnapshot
        from emerge._emerge.aura.brep import snapshot_gmsh
        from emerge._emerge.aura.emerge_tools import refine_mesh_step
        if getattr(m, "_aura_brep", None) is None:
            try:
                m._aura_brep = snapshot_gmsh(scale=1 / m._geo_scale_factor)
            except Exception as e:  # noqa: BLE001
                warn(f"AURA: no geometry snapshot ({e}); new boundary nodes stay on the facets")
                m._aura_brep = BrepSnapshot.empty()
        periodic = [(bc.face1.tags, bc.face2.tags, np.asarray(bc.dv)) for bc in m.mesher._get_periodic_bcs()]
        t0 = time.time()
        # cavity: hzAURA, new boundary nodes that bisection cannot project are put on the CAD surface and
        # their neighbourhood is re-meshed (constrained Delaunay cavity), so the refined surface has no dents
        new, rep = refine_mesh_step(m.mesh, np.asarray(error, float), brep=m._aura_brep, growth=pct / 100.0,
                                    periodic=periodic, cavity=True)
        n0 = m.mesh.n_tets
        m._install_refined_mesh(new)
        m._local_mesh = None
        m._aura_mesh = m.mesh               # stored for resuming (_save_amr_state)
        grow = (m.mesh.n_tets / n0 - 1) * 100
        info(f"Pass {step}: hzAURA refinement -> {m.mesh.n_tets} tetrahedra (+{grow:.1f}%), "
             f"min. quality {rep['q_min']:.3f}, {time.time() - t0:.2f} s")
        return grow
    except Exception as e:  # noqa: BLE001
        warn(f"hzAURA refinement failed ({e}); re-meshing the model instead")
        return None


MMG_SHRINK = 0.5           # Mmg: refined elements are halved (a quarter made the passes slower overall)


def restore_amr_mesh(m, resume: dict, growth: float) -> None:
    """Rebuild the last adaptive mesh from the saved refinement state."""
    if resume.get("mesh") is not None:
        from . import local_refine as LR
        m.data.sim.new(iter_step=0)
        m._local_mesh = resume["mesh"]
        LR.load_mesh(m, resume["mesh"], what="stored adaptive mesh")
        return
    if resume.get("aura") is not None:
        restore_aura_mesh(m, resume["aura"])
        return
    amr = _amr(m)
    amr._amr_coords = np.asarray(resume["amr_coords"], float)
    amr._amr_sizes = np.asarray(resume["amr_sizes"], float)
    amr._amr_ratios = np.asarray(resume["amr_ratios"], float)
    amr._amr_new = np.asarray(resume["amr_new"], float)
    m.data.sim.new(iter_step=0)
    m._reset_mesh()
    amr.set_refinement_function(growth, 2.0)
    m.generate_mesh(True)


class StaleMesh(RuntimeError):
    """The stored adaptive mesh was refined from another initial mesh than the model has now."""


def restore_aura_mesh(m, a: dict) -> None:
    """Rebuild a stored hzAURA mesh on the initial mesh ``m`` has now. hzAURA keeps the numbering of every old
    node and appends the new ones, so the initial mesh supplies the tags and the geometry data of EMerge's mesh.
    Raises StaleMesh (and leaves ``m`` as it is) when the stored mesh grew from another initial mesh."""
    from emerge._emerge.aura import RefineResult
    from emerge._emerge.aura.emerge_tools import refine_mesh3d
    # the smoothing moves old nodes, so the initial mesh is compared with the one stored with the state
    n0, init = np.asarray(m.mesh.nodes).T, np.asarray(a.get("initial_nodes", np.zeros((0, 3))), float)
    if n0.shape != init.shape or not np.allclose(n0, init, rtol=0, atol=1e-9 * max(1.0, float(np.abs(n0).max()))):
        raise StaleMesh("The stored adaptive mesh does not fit the initial mesh of the model")
    m.data.sim.new(iter_step=0)
    nodes = np.asarray(a["nodes"], float)
    tets = np.asarray(a["tets"], np.int64)
    res = RefineResult(nodes=nodes, tets=tets, tet_root=np.zeros(len(tets), np.int64),
                       tet_region=np.asarray(a["tet_region"]), tet_new=np.zeros(len(tets), bool),
                       face_tris=np.asarray(a["face_tris"], np.int64), face_tri_tags=np.asarray(a["face_tri_tags"]),
                       curve_edges=np.asarray(a["curve_edges"], np.int64),
                       curve_edge_tags=np.asarray(a["curve_edge_tags"]))
    m._install_refined_mesh(refine_mesh3d(m.mesh, res))
    m._local_mesh = None
    m._aura_mesh = m.mesh


def peak_memory() -> float:
    """Peak resident memory of this process in MB (0 when unknown)."""
    rss = 0.0
    try:
        import psutil
        mi = psutil.Process().memory_info()
        if getattr(mi, "peak_wset", 0):             # Windows
            return float(mi.peak_wset) / 2 ** 20
        rss = float(mi.rss) / 2 ** 20
    except Exception:  # noqa: BLE001
        pass
    try:
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return float(r) / (2 ** 20 if sys.platform == "darwin" else 2 ** 10)
    except Exception:  # noqa: BLE001
        return rss


def has_amr_mesh(resume: dict | None) -> bool:
    """The stored refinement state holds an adaptive mesh (or the sizes to rebuild it)."""
    return bool(resume) and bool(len(resume["amr_sizes"]) or resume.get("mesh") or resume.get("aura"))


def load_amr_state(out: Path, key: str, fa) -> dict | None:
    f = out / AMR_STATE
    if not f.exists():
        return None
    try:
        d = np.load(f, allow_pickle=False)
        if str(d["key"]) != key or not np.allclose(d["fa"], np.asarray(fa, float)):
            return None
        mesh = {k[len("mesh_"):]: d[k] for k in d.files if k.startswith("mesh_")} or None
        aura = {k[len("aura_"):]: d[k] for k in d.files if k.startswith("aura_")} or None
        return {"ratio": float(d["ratio"]), "passes": json.loads(str(d["passes"])), "mesh": mesh, "aura": aura,
                **{k: d[k] for k in ("amr_coords", "amr_sizes", "amr_ratios", "amr_new")}}
    except Exception:  # noqa: BLE001
        return None


def scattered_energy(fld, m) -> tuple[float, float]:
    """Electric energy of the scattered and of the total field, sampled at the tetrahedron centroids."""
    fld.set_field_vector()
    nodes, tets = np.asarray(m.mesh.nodes), np.asarray(m.mesh.tets)
    c = nodes[:, tets].mean(axis=1)
    a, b, d = (nodes[:, tets[i]] - nodes[:, tets[0]] for i in (1, 2, 3))
    vol = np.abs(np.einsum("ij,ij->j", a, np.cross(b, d, axis=0))) / 6
    _interp_known_tets(fld, c[0], c[1], c[2], np.arange(tets.shape[1], dtype=np.int64))
    total = np.array([fld.Ex, fld.Ey, fld.Ez])
    scattered = total - fld.backE(c[0], c[1], c[2], np.ones(tets.shape[1], bool))
    w = np.real(fld.er) * vol
    ws, wt = (float(np.nansum(w * np.sum(np.abs(e) ** 2, axis=0))) for e in (scattered, total))
    return ws, wt


THIN_LAYER_RATIO = 0.25       # a dielectric whose smallest extent is below this share of the next one is a layer
THIN_LAYER_SIZE = 6.0         # element size in a layer at most this many times its thickness
THIN_LAYER_GROWTH = 1.0       # but the limits add no more elements than the wavelength mesh has (at most double)
THIN_LAYER_DENSITY = 24.0     # elements per (element size)^2 of layer area, air next to it included (measured)
DEGENERATE_QUALITY = 1e-6      # a tet below this quality has no volume: its matrix entries overflow to NaN


def remesh_degenerate(m, tries: int = 5) -> None:
    """Mesh again when the mesh has tetrahedra without volume. gmsh now and then leaves a few slivers, mostly in
    a thin substrate whose elements the wavelength rule makes many times wider than the layer is thick (an
    edge-coupled filter on 0.508 mm: up to 109 tets of about 1e-25 m3); their element matrices hold NaN, the
    solution is void (S11 = -1) and the error estimate stops the analysis. A different random seed of the
    mesher gives a sound mesh of the same density (two tries on that filter). Should all seeds leave slivers,
    gmsh's own optimizer (edge/face swaps and node smoothing, boundaries kept) removes them; it takes longer
    (about 20 s on that filter) and so only comes last. gmsh's Netgen optimizer is not used: it crashed the
    process on a patch with a copper ground solid.

    Since thin layers are limited (Bridge.limit_thin_layers) slivers are rare."""
    from .bisect import mesh_quality
    try:
        import gmsh
    except Exception:  # noqa: BLE001
        return
    for k in range(1, tries + 1):
        try:
            bad = int((mesh_quality(m) < DEGENERATE_QUALITY).sum())
        except Exception:  # noqa: BLE001
            return
        if not bad:
            return
        warn(f"The mesh has {bad} tetrahedra without volume; meshing again with another seed ({k} of {tries})")
        try:
            gmsh.option.setNumber("Mesh.RandomSeed", 1 + 7 * k)
            m._reset_mesh()
            keep_global_max_size(m)
            m.generate_mesh()
        except Exception as ex:  # noqa: BLE001
            warn(f"Meshing again failed ({ex})")
            return
    try:
        bad = int((mesh_quality(m) < DEGENERATE_QUALITY).sum())
    except Exception:  # noqa: BLE001
        return
    if not bad:
        return
    warn(f"The mesh still has {bad} tetrahedra without volume; optimizing it with gmsh")
    generate = gmsh.model.mesh.generate

    def generate_and_optimize(dim=3):
        generate(dim)
        gmsh.model.mesh.optimize("")
    gmsh.model.mesh.generate = generate_and_optimize
    try:
        m._reset_mesh()
        keep_global_max_size(m)
        m.generate_mesh()
        bad = int((mesh_quality(m) < DEGENERATE_QUALITY).sum())
        if bad:
            warn(f"The mesh still has {bad} tetrahedra without volume; the solution may fail")
    except Exception as ex:  # noqa: BLE001
        warn(f"Optimizing the mesh failed ({ex})")
    finally:
        gmsh.model.mesh.generate = generate


def mesh_defects(m) -> str:
    """What is wrong with the current mesh of m for a solve, "" when nothing: tetrahedra without volume (their
    element matrices hold NaN, the solve is void and the error estimate fails) and wave port faces whose nodes
    left the port plane or whose triangles are missing (the port mode is solved on that face mesh)."""
    from .bisect import mesh_quality
    out = []
    try:
        q = mesh_quality(m)
        bad = np.flatnonzero(~(q >= DEGENERATE_QUALITY))
        if len(bad):
            out.append(f"{len(bad)} tetrahedra without volume (e.g. tet {int(bad[0])}, quality {float(q[bad[0]]):.1e})")
    except Exception:  # noqa: BLE001
        pass
    try:
        from emerge._emerge.physics.microwave.bcs.port_bcs import ModalPort
        X = np.asarray(m.mesh.nodes)
        scale = float(np.ptp(X, axis=1).max()) or 1.0
        for bc in m.mw.bc.oftype(ModalPort):
            tags = list(bc.selection.tags)
            ids = [i for t in tags for i in m.mesh.ftag_to_tri.get(t, [])]
            if not ids or any(i is None for i in ids):
                out.append(f"wave port {bc.port_number}: face triangles missing")
                continue
            P = X[:, np.unique(m.mesh.get_nodes(tags))].T
            c = P.mean(axis=0)
            nrm = np.linalg.svd(P - c, full_matrices=False)[2][-1]
            off = float(np.abs((P - c) @ nrm).max())
            if off > 1e-6 * scale:
                out.append(f"wave port {bc.port_number}: face nodes up to {scaling.size_text(off, digits=3)} off the port plane")
    except Exception:  # noqa: BLE001
        pass
    return "; ".join(out)


def keep_global_max_size(m) -> None:
    """Keep gmsh's global maximum element size (Mesh.MeshSizeMax, a quarter of the model diagonal from the
    geometry build) for the solver mesh. EMerge 2.8.9 left the option alone, so it limited the initial mesh
    and every re-mesh; EMerge 3 resets it to "no limit" unless Mesher.set_global_max_size is given, which
    made the initial mesh about three times coarser and the adaptive passes many more."""
    mesher = getattr(m, "mesher", None)
    if mesher is None or not hasattr(mesher, "set_global_max_size"):
        return
    try:
        import gmsh
        h = float(gmsh.option.getNumber("Mesh.MeshSizeMax"))
    except Exception:  # noqa: BLE001
        return
    if 0 < h < 1e20:
        mesher.set_global_max_size(h / float(getattr(mesher, "_scale", 1.0) or 1.0))


def mode_field_map(port_map: list) -> list[dict]:
    """With wave ports of several modes the fields are stored per port mode (#437): one entry per row of S, in
    the same order, numbered 1, 2, ...; "port" and "mode" say which port and which of its modes. The names are
    those of the S rows (WP1_M1, WP1_M2, a port with one mode keeps its name), so Edit Sources lists every mode."""
    from .results import port_entries, row_names
    rows = port_entries(port_map)
    names = row_names(port_map)
    out = []
    for i, (q, name) in enumerate(zip(rows, names)):
        e = dict(q, name=name if not name.isdigit() else f"{q.get('name', '')}_M{q['mode']}", number=i + 1,
                 port=int(q["number"]), mode=int(q["mode"]))
        e.pop("label", None)
        out.append(e)
    return out


def mode_key(fld, port: int, mode: int):
    """S-matrix index (the key excite_port takes) of mode `mode` (1, 2, ...) of port `port` in the solution fld."""
    pms = sorted((pm for pm in getattr(fld, "port_modes", []) if pm.port_number == port),
                 key=lambda pm: (pm.mode_number, pm.smat_index))
    if not pms:
        return port
    seen, keys = set(), []
    for pm in pms:                       # port_modes may list a mode once per frequency
        if pm.smat_index not in seen:
            seen.add(pm.smat_index)
            keys.append(pm.smat_index)
    if mode > len(keys):
        raise KeyError(f"port {port} has no mode {mode} in this solution")
    return keys[mode - 1]


def excite(fld, port: dict) -> None:
    if port.get("kind") == "Terminal":
        fld.excitation = terminal_excitation(fld, port["number"] - 1)
    elif port.get("kind") == "Incident Plane Wave":
        fld.set_field_vector()
    elif "mode" in port and "port" in port:          # one mode of a port (mode_field_map)
        fld.excite_port(mode_key(fld, int(port["port"]), int(port["mode"])))
    else:
        # a port with several modes has the S indices n.1, n.2, ...: its field is that of the first mode
        n = port["number"]
        keys = list(getattr(fld, "_fields", None) or [])
        fld.excite_port(n if n in keys or not keys else min((k for k in keys if int(k) == n), default=n))


def terminal_excitation(fld, t: int) -> dict:
    """Mode amplitudes of the solution fld for 1 W incident on terminal t, all terminals terminated in their
    reference impedances: with V = D (a + S a), I = D^-T (a - S a) the incident terminal waves are
    (V + Zr I) / (2 sqrt(Re Zr)) (power waves, terminals.py)."""
    keys = [pm.smat_index for pm in fld.port_modes]
    D, _, _ = TERMINALS._blocks(2 * np.pi * float(fld.freq) / C0, keys)
    S = np.asarray(fld._Sp, complex)
    zr = TERMINALS.zref
    I = np.eye(len(keys))
    A = D @ (I + S) + np.diag(zr) @ np.linalg.solve(D.T, I - S)
    rhs = np.zeros(len(zr), complex)
    rhs[t] = 2 * np.sqrt(zr[t].real) if zr[t].imag else 2 * np.sqrt(zr[t])
    return dict(zip(keys, np.linalg.solve(A, rhs)))


def _interp_known_tets(fld, x, y, z, mapping) -> None:
    """fld.interpolate at points whose containing tetrahedron is known (skips the point location search)."""
    fld.interpolate(x, y, z, usenan=False, mapping=mapping)


def _peak_rss() -> float:
    """Peak resident memory of this process (bytes), 0 if unknown (psutil, resource, or the Windows API:
    Windows has no resource module, without psutil the forecast did not learn there)."""
    mb = peak_memory()
    return mb * 2 ** 20 if mb > 0 else _win_memory()[1]


def _win_memory() -> tuple[float, float]:
    """(working set, peak working set) of this process on Windows in bytes, zeros elsewhere."""
    try:
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + \
                [(n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                                "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                                                "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
        c = PMC()
        c.cb = ctypes.sizeof(PMC)
        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi = ctypes.windll.psapi  # type: ignore[attr-defined]
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
            return float(c.WorkingSetSize), float(c.PeakWorkingSetSize)
    except Exception:  # noqa: BLE001
        pass
    return 0.0, 0.0


def available_memory() -> float:
    """Physical memory usable by this process (respects container limits)."""
    total = 0.0
    try:
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        try:
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("avail", ctypes.c_ulonglong), ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong),
                            ("c", ctypes.c_ulonglong), ("d", ctypes.c_ulonglong), ("e", ctypes.c_ulonglong)]
            ms = MS()
            ms.l = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))  # type: ignore[attr-defined]
            total = float(ms.total)
        except Exception:  # noqa: BLE001
            return 0.0
    limit, _used = cgroup_memory()
    if limit > 0:
        total = min(total, limit) if total > 0 else limit
    return total


CGROUP_ROOT = Path("/sys/fs/cgroup")
PROC_CGROUP = Path("/proc/self/cgroup")


def _own_cgroup_dirs() -> list[Path]:
    """The memory cgroup directories of this process, its own first, then its parents up to the root: cgroup
    v2 ("0::/path" in /proc/self/cgroup, mounted at /sys/fs/cgroup or /sys/fs/cgroup/unified) and v1 (the
    memory controller at /sys/fs/cgroup/memory). A limit can sit on the process's own group, not on the
    root: in a cloud container the solver ran in a group limited to 14.0 GB while the root said unlimited,
    the guard planned with 15.3 GB and the operating system ended the solver."""
    try:
        lines = PROC_CGROUP.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    out: list[Path] = []
    for line in lines:
        parts = line.split(":", 2)
        if len(parts) != 3:
            continue
        hid, ctrl, path = parts
        if hid == "0" and ctrl == "":
            mounts = [CGROUP_ROOT, CGROUP_ROOT / "unified"]
        elif "memory" in ctrl.split(","):
            mounts = [CGROUP_ROOT / "memory"]
        else:
            continue
        for mnt in mounts:
            d = mnt / path.lstrip("/")
            if not d.is_dir():
                continue
            while True:
                out.append(d)
                if d == mnt or mnt not in d.parents:
                    break
                d = d.parent
    for d in (CGROUP_ROOT, CGROUP_ROOT / "memory"):     # no /proc/self/cgroup: the root files, as before
        if d not in out:
            out.append(d)
    return out


def _cgroup_number(path: Path) -> float:
    try:
        v = path.read_text(encoding="utf-8").strip()
    except OSError:
        return 0.0
    return float(v) if v.isdigit() and float(v) < 2 ** 60 else 0.0     # "max" or the v1 "unlimited" value


def cgroup_memory() -> tuple[float, float]:
    """(memory limit, anonymous memory in use) in bytes of the tightest memory cgroup this process is in,
    zeros when there is none (or not Linux). The page cache counts against the limit too but is given back
    on demand, so only the anonymous memory (v2 "anon", v1 "total_rss") is taken as used."""
    best, used = 0.0, 0.0
    for d in _own_cgroup_dirs():
        lim = _cgroup_number(d / "memory.max") or _cgroup_number(d / "memory.limit_in_bytes")
        if lim <= 0 or (best and lim >= best):
            continue
        best, used = lim, 0.0
        try:
            for line in (d / "memory.stat").read_text(encoding="utf-8").splitlines():
                key, _, val = line.partition(" ")
                if key in ("anon", "total_rss") and val.strip().isdigit():
                    used = float(val)
                    break
        except OSError:
            pass
    return best, used


def usable_memory() -> float:
    """Memory this process can grow into (bytes): its own resident memory plus what the system has free, at
    most the physical memory (or the container limit). Other programs, another Hertzon window or a second
    analysis on the same machine or cloud server take their share; available_memory() alone counted the
    whole memory for every process, so two analyses on one 32 GB server both planned with 32 GB and the
    operating system killed one. 0 when unknown."""
    total = available_memory()
    own = _current_rss()
    free = _system_free_memory()
    if free <= 0:
        return total
    # in a container the system figure is the host's: what the processes of the container hold
    # (anonymous memory; the page cache is given back on demand) counts against its limit
    limit, used = cgroup_memory()
    if limit > 0 and used > 0:
        free = min(free, max(0.0, min(limit, total or limit) - used))
    usable = own + free
    return min(total, usable) if total > 0 else usable


def _system_free_memory() -> float:
    """Memory the system can hand out now (bytes; sysmem.free_memory), 0 if unknown."""
    from .sysmem import free_memory
    free = free_memory()
    if free > 0:
        return free
    try:
        with open("/proc/meminfo", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    return float(line.split()[1]) * 1024
    except OSError:
        pass
    try:
        import ctypes

        class MS(ctypes.Structure):
            _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                        ("avail", ctypes.c_ulonglong), ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong),
                        ("c", ctypes.c_ulonglong), ("d", ctypes.c_ulonglong), ("e", ctypes.c_ulonglong)]
        ms = MS()
        ms.l = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))  # type: ignore[attr-defined]
        return float(ms.avail)
    except Exception:  # noqa: BLE001
        return 0.0


# peak memory of the whole solve (sweep on the final mesh) relative to the peak of the last adaptive pass,
# measured with 0.4.8 on a cloud machine: Patch 245 MHz 1.10 / 1.13 (0.25 / 0.1 mm), edge-coupled filter
# 1.13, hairpin filter 1.10 (interpolating sweeps); 1.25 (from an older 1.23) stopped models with room left.
# Discrete and Fast sweeps add the solutions they keep (sweep_memory).
SWEEP_MEMORY_FACTOR = 1.15
# share of the usable memory (own process + free) the next adaptive pass and the sweep may plan with
GUARD_FRACTION = 0.95
# basis vectors per excitation a fast sweep needs at least to solve one frequency from the factorization at hand
# (fast_sweep.ReducedSolver: the solution plus 8 enrichments, and the residual, the next enrichment and the solution
# in work); a basis that grows beyond the memory starts again from the current solution. A factorization takes the
# place of the one before, so none is planned on top of that of the adaptive pass.
FAST_SWEEP_MIN_VECTORS = 8 + 1 + 3
# what a stored sweep frequency holds per tetrahedron besides the solution (material tensors and more)
SWEEP_BYTES_PER_TET = 900.0
# what EMerge keeps per tetrahedron and frequency with the fields of a sweep (the averaged εr, μr, σ)
SWEEP_FIELD_BYTES_PER_TET = 48.0


def emerge_releases_sweeps() -> bool:
    """EMerge post-processes each frequency group of a sweep when it is solved and releases its right hand
    sides and material tensors, and settings.mw_sweep_fields can drop the fields (EMerge hertzon branch of
    27 November 2026). Older EMerge kept all of them until the end of the sweep."""
    try:
        from emerge._emerge.physics.microwave.simjob import SimJob
        return hasattr(SimJob, "release_inputs")
    except Exception:  # noqa: BLE001
        return False


def sweep_kept_bytes(n: float, n_exc: int, tets: float, points: int, fields: bool = True) -> float:
    """Memory (bytes) a sweep of `points` frequencies holds besides its solver, for n unknowns and n_exc
    excitations: the frequency being solved and post-processed (its solutions and right hand sides, 2 x n_exc
    vectors, and its material tensors) and, of every frequency solved, the fields when they are kept (fields:
    Save fields or Save far fields). EMerge before emerge_releases_sweeps kept all of it for every frequency
    (measured: Rotman lens 0.13 GB per frequency for 11 excitations on 323k unknowns, 37k tetrahedra; Patch with
    a 101-point Fast sweep about 23 MB for one excitation on 24k tetrahedra)."""
    current = 16.0 * n * 2 * n_exc + SWEEP_BYTES_PER_TET * tets
    if not emerge_releases_sweeps():
        return current * (points + 1)
    kept = 16.0 * n * n_exc + SWEEP_FIELD_BYTES_PER_TET * tets if fields else 0.0
    return kept * points + current


def sweep_memory(next_tets: float, cur_tets: int, n_exc: int, points: int, fast: bool, fields: bool = True) -> float:
    """Memory (bytes) a Discrete or Fast sweep needs on top of its adaptive pass that scales with the ports:
    it keeps the solution of every excitation at every frequency (n_exc x points vectors of the unknowns,
    and as much again for what EMerge stores with them) and a fast sweep its reduced basis. 1.25 x the pass (SWEEP_MEMORY_FACTOR) covered one or two ports;
    the Rotman lens with 11 ports and 17 points needed far more and was ended by the operating system.
    The fast sweep fits its basis into what is left (fast_sweep.ReducedSolver), so only a minimum is planned.
    The unknowns per tetrahedron are learned from the last factorization (0 when unknown)."""
    try:
        from .fast_assembly import FACTOR
        unknowns = float(FACTOR.get("unknowns", 0) or 0)
    except Exception:  # noqa: BLE001
        unknowns = 0.0
    if unknowns <= 0 or cur_tets <= 0 or n_exc <= 0 or points <= 0:
        return 0.0
    n = unknowns / cur_tets * next_tets
    basis = 16.0 * n * n_exc * FAST_SWEEP_MIN_VECTORS if fast else 0.0
    return sweep_kept_bytes(n, n_exc, next_tets, points, fields) + basis


def next_pass_too_large(n_tets: int, pct: float, sweep: bool, n_exc: int = 0, points: int = 0,
                        fast: bool = False, fields: bool = True) -> bool:
    """Memory guard between two adaptive passes: True (with a warning) when the next pass, refined by pct %,
    would not fit, so that the refinement stops on the last mesh that did instead of the operating system
    ending the solver. sweep: a frequency sweep follows on the final mesh and needs more than its pass
    (SWEEP_MEMORY_FACTOR, measured 1.10 to 1.13) plus the solutions it keeps
    (sweep_memory: n_exc excitations at `points` frequencies of a Discrete or Fast sweep, fast: its reduced
    basis). The forecast itself errs on the safe side (memory_exponent + 0.05), and the usable memory leaves out
    what other programs hold, hence 95 % of it (90 % of it stopped the hairpin filter on a 16 GB machine a
    pass before 0.3.30, whose pass fitted with room to spare: forecast 13.9 GB, peak 12.0 GB of 15.7 GB)."""
    if not PASS_PEAKS or PASS_PEAKS[-1][0] != n_tets:
        PASS_PEAKS.append((int(n_tets), _peak_rss()))
    next_tets = n_tets * (1 + pct / 100.0)
    need, avail = memory_forecast(next_tets, n_tets)
    if sweep:
        need = need * SWEEP_MEMORY_FACTOR + sweep_memory(next_tets, n_tets, n_exc, points, fast, fields)
    if not avail or need <= GUARD_FRACTION * avail:
        return False
    LAST_GUARD.clear()
    LAST_GUARD.update(need_gb=round(need / 2**30, 2), available_gb=round(avail / 2**30, 2),
                      usable_fraction=GUARD_FRACTION, tets=int(n_tets), next_tets=int(next_tets), sweep=bool(sweep))
    warn(f"Stopping refinement: the next pass{' and the frequency sweep on its mesh' if sweep else ''} would need "
         f"about {need / 2**30:.1f} GB of memory, {avail / 2**30:.1f} GB available. The results are those of the "
         f"last pass that fitted ({int(n_tets)} tetrahedra). More passes need more memory (a larger computer or "
         f"a cloud server), a coarser initial mesh, fewer sweep points kept in memory or a smaller model, for "
         f"example an array solved as its elements with the feed network as a circuit.")
    return True


# why the memory guard stopped the last refinement (next_pass_too_large): written to convergence.json
LAST_GUARD: dict = {}

def stop_info(res: dict, stop: str | None, passes: list, maxp: int) -> None:
    """Add stop_reason (a key of STOP_REASONS) and, for the memory guard, its forecast to the result of the
    adaptive passes. A resumed run that already had MaximumPasses passes runs none and stops on max_passes."""
    if stop is None and passes and len(passes) >= maxp:
        stop = "max_passes"
    if stop is None:
        return
    res["stop_reason"] = stop
    if stop == "memory_guard" and LAST_GUARD:
        res["memory_guard"] = dict(LAST_GUARD)


def _excitations(field, S) -> int:
    """Solution vectors of one solved frequency: one per port mode (the S-matrix size)."""
    n = len(getattr(field, "_fields", None) or {})
    if not n and np.ndim(S):
        n = int(np.asarray(S).shape[0])
    return n


# (tetrahedra, peak memory) after each adaptive pass of the current refinement (next_pass_too_large)
PASS_PEAKS: list[tuple[int, float]] = []


def seed_pass_peaks(passes: list) -> None:
    """A resumed refinement re-solves only its last pass, so the memory growth (memory_exponent) had a single
    point and fell back to the cautious 4/3: raising MaximumPasses and running again stopped on the memory
    guard at once (#628). The pass before it, as stored in the passes (memory_mb, the peak of its process),
    gives the second point."""
    PASS_PEAKS.clear()
    if passes and passes[-1].get("tets") and passes[-1].get("memory_mb"):
        PASS_PEAKS.append((int(passes[-1]["tets"]), float(passes[-1]["memory_mb"]) * 2 ** 20))


def memory_exponent(cur_tets: int) -> float:
    """Exponent of the memory growth with the mesh, learned from the last two passes (cur_tets the last one):
    the measured one plus 0.05, between 1 and 4/3. Measured: the peak of a pass grows about linearly with
    the tetrahedra (hairpin filter, passes 6 to 8: 1.01; Rotman lens array: 1.04 to 1.05; the factorization
    alone about 1.1), the 4/3 of nested dissection overestimated the next pass by about 10 % per pass and
    stopped the hairpin filter a pass early. 4/3 without two passes (or when the peak did not grow, e.g.
    after a larger model in the same process)."""
    if len(PASS_PEAKS) >= 2 and PASS_PEAKS[-1][0] == cur_tets:
        (t1, p1), (t2, p2) = PASS_PEAKS[-2], PASS_PEAKS[-1]
        if t2 > t1 * 1.05 and p2 > p1 > 0:
            e = math.log(p2 / p1) / math.log(t2 / t1) + 0.05
            return min(4.0 / 3.0, max(1.0, e))
    return 4.0 / 3.0


def memory_forecast(next_tets: float, cur_tets: int) -> tuple[float, float]:
    """(estimated bytes for a solve with next_tets, available bytes). Learns bytes/tet from the peak so far.

    The fill-in of a direct factorization of a 3D mesh grows faster than the mesh (nested dissection:
    about n^(4/3) entries); the exponent is learned from the last two passes (memory_exponent)."""
    per_tet = 140e3   # 2nd-order Nedelec + direct solver, measured
    peak = _peak_rss()
    if peak > 0 and cur_tets > 0:
        per_tet = max(per_tet * 0.5, peak / cur_tets)
        if next_tets > cur_tets:
            per_tet *= (next_tets / cur_tets) ** (memory_exponent(cur_tets) - 1.0)
    return next_tets * per_tet, usable_memory()


def warn_memory_before_solve(what: str, n_tets: int, solved_tets: int = 0) -> bool:
    """Warn before a solve whose memory forecast exceeds the free memory (the operating system would end the
    solver without a message). solved_tets: the mesh of the last solve, whose peak the forecast learns from.
    True when it warned."""
    try:
        need, avail = memory_forecast(n_tets, solved_tets or n_tets)
    except Exception:  # noqa: BLE001
        return False
    if not avail or need <= 0.95 * avail:
        return False
    warn(f"{what}: solving {n_tets} tetrahedra needs about {need / 2 ** 30:.1f} GB of memory, "
         f"{avail / 2 ** 30:.1f} GB are free. The operating system may end the solver for lack of memory; "
         f"lower 'Maximum Refinement', use a coarser initial mesh or close other programs.")
    return True


def tet_statistics(nodes: np.ndarray, tets: np.ndarray) -> dict:
    """Mesh statistics like the reference tool: element count, edge lengths and volumes."""
    P = nodes[tets]                                     # (N, 4, 3)
    edges = [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)]
    L = np.stack([np.linalg.norm(P[:, i] - P[:, j], axis=1) for i, j in edges], axis=1)
    V = np.abs(np.einsum("ij,ij->i", P[:, 1] - P[:, 0], np.cross(P[:, 2] - P[:, 0], P[:, 3] - P[:, 0]))) / 6
    return {"tets": int(len(tets)), "min_edge": float(L.min()), "max_edge": float(L.max()),
            "rms_edge": float(np.sqrt((L ** 2).mean())), "min_vol": float(V.min()), "max_vol": float(V.max()),
            "mean_vol": float(V.mean()), "std_vol": float(V.std()), "total_vol": float(V.sum())}


def _save_pass_results(out: Path, fa: list[float], Ss: list, z0, passes: list, max_ds: float) -> None:
    """After every pass: current LastAdaptive S-parameters and convergence, so reports update during the solve."""
    try:
        store = scaling.open_store(out)
        ports = store.read_json("ports.json", []) or []
        S = np.array(Ss)
        z_solver = solver_reference(z0, ports)
        S, z = postprocess_ports(np.asarray(fa, float), S, z0, ports)
        if passes:
            # the pass as LastAdaptive shows it (port post-processing), for the AdaptivePasses solution (#778);
            # "S" stays the solver's S-parameters, on which Delta S is judged
            passes[-1]["S_ports"] = [[[float(v.real), float(v.imag)] for v in Sk.ravel()] for Sk in S]
        gamma, zo = port_data(fa)
        store.save_sparams("LastAdaptive", np.asarray(fa, float), S, z, ports, gamma=gamma, zo=zo,
                           zwave=wave_impedance(fa, gamma) if TERMINALS is None else None,
                           terminals=TERMINALS.info() if TERMINALS is not None else None, z0_solver=z_solver,
                           power=power_wave_rows(ports, S.shape[-1]))
        store.write_json("convergence.json", {"passes": passes, "converged": False, "max_delta_s": max_ds,
                                              "frequencies": list(fa), "running": True})
    except Exception as e:  # noqa: BLE001
        warn(f"Could not store intermediate pass results: {e}")


def kernel_tag() -> str:
    """Versions the compiled numba kernels depend on: a new EMerge (version and the wheel or commit it was
    installed from), numba, Python or Hertzon kernels (kernels_version.txt) compiles them again. The Hertzon
    version is not part of it: an update that changes none of these keeps EMerge's kernels, which take
    minutes to compile. Hertzon's own few kernels are compiled again quickly on the first solve (the
    update replaces their files and numba's cache next to them), which needs neither warm-up nor a note."""
    from importlib.metadata import version
    from ..pkgmeta import distribution
    try:
        em = distribution("emerge")
        return (f"emerge {em.version}{_emerge_source(em)}, numba {version('numba')}, "
                f"python {sys.version.split()[0]}, hertzon kernels {KERNELS_VERSION}")
    except Exception:  # noqa: BLE001
        return "1"


def _emerge_source(dist) -> str:
    """Where pip installed EMerge from (direct_url.json: git commit or wheel URL), empty for an editable or
    plain installation: EMerge built from another commit can keep its version number, its source changes."""
    try:
        d = json.loads(dist.read_text("direct_url.json") or "{}")
    except (OSError, ValueError):
        return ""
    src = (d.get("vcs_info") or {}).get("commit_id") or d.get("url", "")
    return f" from {src}" if src and not d.get("dir_info", {}).get("editable") else ""


def _kernels_version() -> str:
    """hertzon/solver/kernels_version.txt: raised when Hertzon's own numba kernels change; Hertzon.exe then
    compiles them again before the next start (warm-up), like after the installation."""
    try:
        return (Path(__file__).with_name("kernels_version.txt")).read_text(encoding="utf-8").split()[0]
    except (OSError, IndexError):
        return "0"


KERNELS_VERSION = _kernels_version()


def _first_run() -> bool:
    """True until the numba kernels have been compiled on this machine for the installed versions
    (marker in the user cache, written after a finished solve or by python -m hertzon.solver.warmup)."""
    marker = Path.home() / ".hertzon" / "kernels_compiled"
    try:
        return marker.read_text(encoding="utf-8").strip() != kernel_tag()
    except OSError:
        return True


HARD_EXIT = False      # set by the solver process (run.py)


def hard_exit() -> None:
    """End the solver process right after the results are written. On Windows the teardown of gmsh,
    MKL/Pardiso and numba threads at interpreter exit can crash with an access violation (exit code
    0xC0000005), which reported a finished solution as failed. os._exit still runs the DLL detach code
    there (ExitProcess) and crashed the same way now and then, so Windows ends with TerminateProcess."""
    if not HARD_EXIT:
        return
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:  # noqa: BLE001
            pass
    if os.name == "nt":
        try:
            import ctypes
            terminate_self(ctypes.WinDLL("kernel32", use_last_error=True))
        except Exception:  # noqa: BLE001
            pass
    os._exit(0)


def terminate_self(k32) -> bool:
    """TerminateProcess on this process with exit code 0; False if Windows refused it.

    The functions need their HANDLE types: untyped, ctypes passes the pseudo handle of GetCurrentProcess
    as a 32 bit int (an invalid handle on 64 bit Windows), and once _win_memory has set restype on the
    shared windll.kernel32 the 64 bit value no longer converts at all (ArgumentError). Either way
    TerminateProcess never ran and os._exit crashed as before; a private WinDLL keeps other callers apart."""
    from ctypes import wintypes
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.GetCurrentProcess.argtypes = []
    k32.TerminateProcess.restype = wintypes.BOOL
    k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    return bool(k32.TerminateProcess(k32.GetCurrentProcess(), 0))


def _mark_compiled() -> None:
    try:
        marker = Path.home() / ".hertzon" / "kernels_compiled"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(kernel_tag(), encoding="utf-8")
    except OSError:
        pass


def solver_threads(setup) -> int:
    """Setup 'Solver threads' if set, else the application option (all cores by default)."""
    n = int(setup.props.get("Threads", "0") or 0)
    if n <= 0:
        n = int(os.environ.get("HERTZON_CORES", "0") or 0)
    return max(1, n or (os.cpu_count() or 1))


SOLVER_THREADS = 0      # cores of this solve (solver_threads), set when the model is built
KEEP_SOLVER = False     # sweeps with SPARTA: run_sweep keeps the solver state between batches (run_sweeps)
_PAR_NOTE: list = []


def _parallel_workers(m, nfreq: int, want: int) -> int:
    """Frequencies solved at once in a parallel sweep: the requested number, at most one per frequency,
    at least 2 cores each, and as many factorizations as fit into the memory.

    Every parallel frequency needs its own factorization. Its size is what PARDISO reported for the
    last solve (iparm 15-17), so a batch that ran in parallel does not make the next one look twice
    as large; before the first solve the process forecast is used."""
    cores = SOLVER_THREADS or int(os.environ.get("HERTZON_CORES", "0") or 0) or (os.cpu_count() or 1)
    nw = max(1, min(int(want), nfreq, cores // 2 or 1))
    if nw <= 1:
        return nw
    nt = int(getattr(m.mesh, "n_tets", 0) or 0)
    total = available_memory()
    try:
        from .fast_assembly import FACTOR
        per = 1.3 * float(FACTOR.get("bytes", 0.0))     # factor + matrix, right-hand sides, solutions
    except Exception:  # noqa: BLE001
        per = 0.0
    if per > 0 and total > 0:
        free = 0.85 * total - _current_rss()
        fit = max(1, int(free // per))
        if fit < nw:
            note = f"Parallel sweep: memory for {fit} of {nw} frequencies at a time " \
                   f"({per / 2 ** 30:.1f} GB each, {max(free, 0) / 2 ** 30:.1f} GB free)"
            if note not in _PAR_NOTE:
                _PAR_NOTE.append(note)
                info(note)
        nw = min(nw, fit)
    else:
        need, _ = memory_forecast(nt, nt)
        if need > 0 and total:
            nw = min(nw, max(1, int(0.8 * total // need)))
    return nw


def _current_rss() -> float:
    """Resident memory of this process now (bytes), 0 if unknown. macOS has neither /proc nor the Windows API:
    without psutil it was 0 there, usable_memory() took the solver's own memory for that of other programs and
    the memory guard stopped the refinement with up to half of the memory unused."""
    try:
        with open("/proc/self/statm", encoding="ascii") as fh:
            return float(fh.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except Exception:  # noqa: BLE001
        pass
    from .sysmem import process_rss
    return process_rss() or _win_memory()[0]


class SweepProgress:
    """Progress of one frequency sweep: solved frequencies of the planned ones. An interpolating sweep
    does not know in advance how many it needs; it plans from the error of the last validations, so the
    bar can go back when it adds points."""
    BATCH = 4                    # validation frequencies per round of the interpolating sweep

    def __init__(self, name: str, base: float, span: float):
        self.name, self.base, self.span = name, base, span
        self.done = 0            # frequencies solved in this sweep
        self.planned = 0         # frequencies expected in total (estimate for an interpolating sweep)
        self.estimate = False
        self._lock = threading.Lock()

    def plan(self, n: int, errs: list, tol: float, passes_ok: int, nmax: int) -> None:
        """Interpolating sweep. n: frequencies solved so far, before the first validation the initial
        points about to be solved. Each further round adds BATCH frequencies; the sweep is converged
        after two rounds in a row within the tolerance (passes_ok: how many it has; the curve of a reduced basis needs
        one, so it starts with 1). The rounds still needed come from how fast the interpolation error fell in the last
        rounds."""
        if not errs or errs[-1] <= tol:
            rounds = 2 - passes_ok
        else:
            rates = [math.log(a / b) for a, b in zip(errs[-3:-1], errs[-2:]) if b > 0 and a > b]
            need = math.ceil(math.log(errs[-1] / tol) / (sum(rates) / len(rates))) if rates else 2
            rounds = min(10, max(1, need)) + 1 - passes_ok          # until within the tolerance, then once more
        with self._lock:
            if errs:
                self.done = max(self.done, n)
            self.planned = max(self.done + 1, min(n + self.BATCH * rounds, nmax))
            self.estimate = True
        self.show()

    def solved(self) -> None:
        with self._lock:
            self.done += 1
            if self.planned and self.done >= self.planned:
                self.planned = self.done + (self.BATCH if self.estimate else 0)
        self.show()

    def show(self) -> None:
        with self._lock:
            done, planned = self.done, self.planned
        if planned <= 0:
            emit("progress", value=self.base, text=f"Frequency sweep '{self.name}'")
            return
        frac = min(1.0, done / planned)
        about = "~" if self.estimate else ""
        emit("progress", value=self.base + self.span * frac,
             text=f"Sweep '{self.name}': {done} of {about}{planned} frequencies")


_SOLVED_CB: list = []            # callbacks of the solve_at calls running now (one per solved frequency)


def _hook_solved() -> None:
    """Every frequency EMerge solves ends in SimJob.submit_solution (also in the worker threads)."""
    from emerge._emerge.physics.microwave.simjob import SimJob
    if getattr(SimJob.submit_solution, "_hertzon", False):
        return
    orig = SimJob.submit_solution

    def submit_solution(self, *a, **k):
        out = orig(self, *a, **k)
        for cb in list(_SOLVED_CB):
            try:
                cb()
            except Exception:  # noqa: BLE001
                pass
        return out
    submit_solution._hertzon = True
    SimJob.submit_solution = submit_solution


class SolveOrder:
    """Message Manager lines of an interpolating sweep in real time: each group of frequencies EMerge solves at
    the same time (one at a time without Parallel), in the order it solves them, when it starts on them. EMerge
    solves the frequency list in groups of `size`, one group after the other; a group starts when every
    frequency of the one before is solved."""

    def __init__(self, name: str, freqs, size: int, note: str = ""):
        size = max(1, int(size))
        self.name, self.note = name, note
        self.groups = [list(freqs[i:i + size]) for i in range(0, len(freqs), size)]
        self.i, self.left = 0, len(self.groups[0]) if self.groups else 0
        self._lock = threading.Lock()
        if self.groups:
            info(self.line(self.groups[0]))

    def line(self, group) -> str:
        both = " (at the same time)" if len(group) > 1 else ""
        return f"Sweep '{self.name}': solving {scaling.freq_text(*group)}{both}{self.note}"

    def solved(self) -> None:
        with self._lock:
            self.left -= 1
            if self.left > 0 or self.i + 1 >= len(self.groups):
                return
            self.i += 1
            self.left = len(self.groups[self.i])
            msg = self.line(self.groups[self.i])
        info(msg)


def sweep_keeps_fields(props: dict) -> bool:
    """A sweep whose fields are needed after it: Save fields or Save far fields of a Discrete or Fast sweep
    (an interpolating sweep stores S-parameters only)."""
    return schema.sweep_saves_far_fields(props)


def keep_fields(m, keep: bool) -> None:
    """Whether EMerge keeps the field solution of every sweep frequency (settings.mw_sweep_fields, see
    emerge_releases_sweeps). Without them a sweep holds only the frequency it is solving: the edge-coupled
    filter with a 201-point Fast sweep kept 201 solutions and stopped its adaptive passes early for it."""
    settings = getattr(m, "settings", None)
    if settings is not None and hasattr(settings, "mw_sweep_fields"):
        settings.mw_sweep_fields = bool(keep)


def solve_at(m, freqs, on_solved=None, announce=None, **kw):
    """Run a frequency sweep and return only the new results: (freq, S, z0, data).
    on_solved: called after every solved frequency (progress). announce: (sweep name, note) to list the
    frequencies in the Message Manager as they are solved (SolveOrder)."""
    from . import mt_pardiso
    freqs = [float(f) for f in np.atleast_1d(freqs)]
    if on_solved is not None:
        try:
            _hook_solved()
            _SOLVED_CB.append(on_solved)
        except Exception:  # noqa: BLE001
            on_solved = None
    try:
        return _solve_at(m, freqs, announce=announce, **kw)
    finally:
        if on_solved is not None:
            _SOLVED_CB.remove(on_solved)


def fresh_port_modes(m) -> None:
    """Ports with several modes: their modes are solved once for each solve (at the mean frequency of a
    sweep, at the frequency of an adaptive pass), so all frequencies of a solve use the same mode basis.
    (EMerge before the hertzon branch of 26 October 2026 also added the modes of a repeated modal analysis at
    a frequency to the ones it already had; one analysis per solve avoided that as well.)"""
    try:
        from emerge._emerge.physics.microwave.bcs.port_bcs import ModalPort
        for bc in m.mw.bc.oftype(ModalPort):
            if len(bc.port_modes) > 1:
                bc.clear_modes()
    except Exception:  # noqa: BLE001
        pass


def _run_sweep(m, kw: dict):
    """EMerge's frequency sweep with Hertzon's options: parallel / n_workers (several frequencies at a time,
    run_sweep_distributed), frequency_groups and _reset_solvers (keep the factorization between calls). EMerge 3
    splits run_sweep (one frequency at a time) and run_sweep_distributed and only takes _reset_solvers in the
    driver behind both; older versions take everything in run_sweep."""
    drv = getattr(m.mw, "_run_sweep", None)
    if drv is None:
        return m.mw.run_sweep(**kw)
    kw = dict(kw)
    par = bool(kw.pop("parallel", False))
    nw = int(kw.pop("n_workers", 2) or 2)
    return drv(parallel=par, n_workers=nw, **kw)


def _announced(m, freqs, kw, announce):
    """A SolveOrder for `announce` (sweep name, note) with the groups EMerge solves; registered for the solved
    frequencies, or None."""
    if not announce:
        return None
    try:
        _hook_solved()
    except Exception:  # noqa: BLE001
        return None
    order = SolveOrder(announce[0], freqs, kw.get("frequency_groups", 1) if kw.get("parallel") else 1,
                       announce[1] if len(announce) > 1 else "")
    _SOLVED_CB.append(order.solved)
    return order


def _unannounce(order) -> None:
    if order is not None and order.solved in _SOLVED_CB:
        _SOLVED_CB.remove(order.solved)


def _solve_at(m, freqs, announce=None, **kw):
    from . import mt_pardiso
    fresh_port_modes(m)
    try:
        n0 = int(m.mw.data.scalar.n)
    except Exception:  # noqa: BLE001
        n0 = 0
    m.mw.set_frequency(freqs if len(freqs) > 1 else freqs[0])
    if KEEP_SOLVER:
        kw = dict(kw, _reset_solvers=False)
    if kw.get("parallel"):
        # several frequencies at once, each with PARDISO on its share of the cores (mt_pardiso);
        # without it EMerge would use SuperLU in the worker threads
        nw = _parallel_workers(m, len(freqs), kw.get("n_workers", 2))
        if nw <= 1:
            kw = dict(kw, parallel=False)
        else:
            cores = SOLVER_THREADS or (os.cpu_count() or 1)
            mt_pardiso.WORKER_THREADS = max(1, cores // nw)
            kw = dict(kw, n_workers=nw)
            note = (nw, mt_pardiso.WORKER_THREADS)
            if note not in _PAR_NOTE:          # once per setting (an interpolating sweep solves in batches)
                _PAR_NOTE.append(note)
                info(f"Parallel sweep: {nw} frequencies at a time, PARDISO with {note[1]} cores each")
    # EMerge assembles the system matrices of a whole frequency group before it solves the first one, and its
    # default group is every frequency: a 71-point discrete sweep of a 250k-unknown antenna held all 71
    # matrices at once (14 GB, killed for lack of memory). Groups of as many frequencies as are solved at a
    # time keep one batch in memory; the worker pool spans the groups, so nothing is rebuilt between them.
    if "frequency_groups" not in kw:
        kw = dict(kw, frequency_groups=max(1, int(kw.get("n_workers", 1))) if kw.get("parallel") else 1)
    # EMerge refuses a solver chosen with set_solver() in its worker threads unless it is marked
    # thread-safe, and warns for every frequency; the automatic choice (mt_pardiso) gives PARDISO there
    routine = getattr(m.mw, "solveroutine", None)
    forced = None
    if kw.get("parallel") and routine is not None and getattr(routine, "forced_solver", None):
        forced, routine.forced_solver = routine.forced_solver, []
    order = _announced(m, freqs, kw, announce)
    try:
        data = _run_sweep(m, kw)
    except Exception as e:  # noqa: BLE001
        if not kw.get("parallel"):
            raise
        warn(f"Parallel sweep failed ({e}); solving the frequencies one after another")
        try:
            n0 = int(m.mw.data.scalar.n)
        except Exception:  # noqa: BLE001
            pass
        _unannounce(order)
        order = _announced(m, freqs, dict(kw, parallel=False), announce)
        data = _run_sweep(m, dict(kw, parallel=False))
    finally:
        _unannounce(order)
        mt_pardiso.WORKER_THREADS = 0
        if forced is not None:
            routine.forced_solver = forced
    entries = [data.scalar[i] for i in range(n0, data.scalar.n)]
    entries.sort(key=lambda e: float(np.real(e.freq)))
    f = np.array([float(np.real(e.freq)) for e in entries])
    S = np.array([np.asarray(e.Sp) for e in entries])
    z0 = np.asarray(entries[0].Z0) if entries and entries[0].Z0 is not None else np.array([50.0])
    for e, fk in zip(entries, f):
        _record_port_data(e, fk, m)
    if TERMINALS is not None and len(entries):
        S, z0 = TERMINALS.transform(f, S, list(entries[0]._portnumbers), DEEMBED), TERMINALS.zref
    return f, S, z0, data


BETA: dict[float, np.ndarray] = {}     # solved frequency -> propagation constant per port
PORT_RECORDS: dict[float, tuple] = {}  # solved frequency -> (gamma, Zo, mode types or None) per port mode
PORT_MEDIUM: list = []                 # (mode type, er ur of the port face) per port mode, for Zwave
ZWAVE_PORTS: set = set()               # wave ports with the impedance definition Zwave (Zo = wave impedance)
PORT_MULT: dict[int, float] = {}       # port number -> impedance multiplier of a port cut by a symmetry plane
MODE_LINES: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]] = {}   # (port, mode >= 2) -> its voltage line
TERMINALS = None                       # terminals.Terminals of a Terminal design (set by the Bridge)
HYBRID_PORTS: set = set()              # wave ports of dielectric (optical) waveguides, without a pair of conductors
MULTI_TERMINAL_PORTS = False           # a port with several signal conductors is in the model (set by the Bridge)
DEEMBED: dict[int, float] = {}         # port number -> de-embedding distance (terminal designs)


def _record_port_data(entry, freq: float, m=None) -> None:
    """Propagation constant and port impedance of every port mode of one solved frequency."""
    try:
        if entry.beta is not None:
            beta = np.asarray(entry.beta, complex).ravel()
            z = np.asarray(entry.Z0, complex).ravel() if entry.Z0 is not None else np.full(len(beta), np.nan)
            kinds = None
            if m is not None:
                beta, z = _mode_constants(m, freq, beta.copy(), z.copy())
                z = _full_impedances(m, z)
                kinds = _mode_kinds(m, freq, len(beta))
                PORT_MEDIUM[:] = _mode_media(m, len(beta), kinds)
            BETA[float(freq)] = beta
            PORT_RECORDS[float(freq)] = (1j * beta, z, kinds)
    except Exception:  # noqa: BLE001
        pass


def record_multiplier(port) -> float:
    """Impedance multiplier of the recorded Zo of a port (PORT_MULT). The wave impedance (Zwave) is a ratio of the
    fields, which a symmetry plane does not change."""
    n = int(port.port_number)
    return 1.0 if n in ZWAVE_PORTS else PORT_MULT.get(n, 1.0)


def _full_impedances(m, z: np.ndarray) -> np.ndarray:
    """The impedances z of the S-matrix rows of the model as those of the full structure (record_multiplier)."""
    if PORT_MULT:
        for i, (port, _, _) in enumerate(m.mw.bc.iter_port_modes()):
            if i < len(z):
                z[i] *= record_multiplier(port)
    return z


def _mode_constants(m, freq: float, beta: np.ndarray, z: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """EMerge records the propagation constant and impedance of a port's first mode for all its S-matrix
    rows; a wave port with several modes (each absorbed with its own propagation constant) gets those of
    each mode here, in the order of the S-matrix rows."""
    from emerge._emerge.physics.microwave.bcs.port_bcs import ModalPort, WavePort
    k0 = 2 * np.pi * float(freq) / C0
    for i, (port, _, mode_nr) in enumerate(m.mw.bc.iter_port_modes()):
        if i >= len(beta) or not isinstance(port, ModalPort):
            continue
        try:
            if isinstance(port, WavePort):
                beta[i] = port.mode_beta(k0, mode_nr)
            if int(port.port_number) in ZWAVE_PORTS:
                z[i] = mode_zwave_at(port, k0, mode_nr)
                continue
            zm = mode_z0_at(port, k0, mode_nr)
            if zm is not None and np.isfinite(zm):
                z[i] = zm
        except Exception:  # noqa: BLE001
            pass
    return beta, z


def _mode_kinds(m, freq: float, n: int) -> list | None:
    """The type (TE, TM, TEM or None) of every port mode, in the order of the S-matrix rows."""
    k0 = 2 * np.pi * float(freq) / C0
    kinds: list = [None] * n
    try:
        for i, (port, _, mode_nr) in enumerate(m.mw.bc.iter_port_modes()):
            if i < n and getattr(port, "available_modes", None):
                modes = port.get_modes(k0)
                if len(modes) >= int(mode_nr):
                    kinds[i] = getattr(modes[int(mode_nr) - 1], "modetype", None)
    except Exception:  # noqa: BLE001
        return None
    return kinds


def _mode_media(m, n: int, kinds) -> list:
    """(mode type, er ur of the port face) of every port mode, in the order of the S-matrix rows."""
    out = []
    try:
        for i, (port, _, _) in enumerate(m.mw.bc.iter_port_modes()):
            if i < n:
                out.append((kinds[i] if kinds is not None and i < len(kinds) else None,
                            complex(getattr(port, "_ermur", 1.0) or 1.0)))
    except Exception:  # noqa: BLE001
        return []
    return out


def wave_impedance(freq, gamma, media=None) -> np.ndarray | None:
    """Wave impedance Zwave = E_t / H_t of every port mode at the frequencies freq from its propagation constant
    gamma = j beta: eta0 k0 / beta for TE and TEM modes (eta0 / sqrt(er) for TEM, eta0 k0 / beta_eff for a
    quasi-TEM mode of a port face of several materials) and eta0 beta / (k0 er) for TM modes (mu_r = 1). It needs
    no voltage line or current: an output next to Zo, not a reference impedance. Below cutoff it is reactive."""
    if gamma is None:
        return None
    G = np.atleast_2d(np.asarray(gamma, complex))
    media = PORT_MEDIUM if media is None else media
    k0 = 2 * np.pi * np.asarray(freq, float).ravel()[:, None] / C0
    beta = G / 1j
    with np.errstate(divide="ignore", invalid="ignore"):
        zw = ETA0 * k0 / beta
        for i in range(G.shape[1]):
            if i < len(media) and media[i][0] == "TM":
                zw[:, i] = ETA0 * beta[:, i] / (k0[:, 0] * media[i][1])
    return zw


def mode_zwave_at(port, k0: float, mode_nr: int = 1) -> complex:
    """Wave impedance of port mode mode_nr at k0 (wave_impedance), from its propagation constant at k0."""
    modes = port.get_modes(k0)
    md = modes[min(max(int(mode_nr), 1), len(modes)) - 1]
    b = mode_beta_at(port, k0, mode_nr)
    media = [(getattr(md, "modetype", None), complex(getattr(port, "_ermur", 1.0) or 1.0))]
    return complex(wave_impedance([k0 * C0 / (2 * np.pi)], [[1j * b]], media)[0, 0])


def mode_z0_at(port, k0: float, mode_nr: int = 1):
    """Impedance of port mode mode_nr at k0 (Zpi, Zpv or Zvi as the port defines it, _mode_z0).

    A port face of one material has its modes solved at one frequency only (k0_ref) and scaled to the others
    with the same field shape; the solver keeps the impedance of k0_ref for all of them. For a fixed transverse
    field shape all three definitions scale with the wave impedance of the mode, Z_TE = omega mu / beta and
    Z_TM = beta / (omega eps), so Zo(k0) = Zo(k0_ref) k0 beta_ref / (k0_ref beta) for TE modes and
    Zo(k0_ref) beta k0_ref / (beta_ref k0) for TM modes. Below cutoff (beta = -j alpha) this is the reactive
    impedance of the decaying mode (inductive for TE, capacitive for TM). TEM modes keep their impedance."""
    modes = port.get_modes(k0)
    md = modes[min(max(int(mode_nr), 1), len(modes)) - 1]
    ref = md
    k_ref = getattr(port, "_k0_ref", None)
    if getattr(port, "_scalable", False) and k_ref in getattr(port, "available_modes", {}):
        ref_modes = port.available_modes[k_ref]
        if len(ref_modes) >= int(mode_nr):
            ref = ref_modes[int(mode_nr) - 1]
    z = _mode_z0(port, mode_nr, ref)
    mt = getattr(ref, "modetype", None)
    if z is None or mt not in ("TE", "TM") or not np.isfinite(z):
        return z
    b_ref, kr = complex(ref.beta), float(getattr(ref, "k0", 0.0) or 0.0)
    if kr <= 0 or abs(b_ref) == 0:
        return z
    b = mode_beta_at(port, k0, mode_nr)
    if abs(b) == 0:
        return z
    if mt == "TE":
        return complex(z * (k0 / kr) * (b_ref / b))
    return complex(z * (b / b_ref) * (kr / k0))



def _mode_z0(port, mode_nr: int, md):
    """Line impedance of port mode mode_nr: along its own Integration Line (MODE_LINES, Zpv = |V|^2 / 2P of the
    mode normalized to 1 W) when it has one, else the one of EMerge."""
    line = MODE_LINES.get((int(port.port_number), int(mode_nr)))
    if line is None or getattr(port, "impedance_definition", "PV") != "PV" or hasattr(md, "Z0_mesh"):
        return md.Z0          # also when the solver converged it on the refined port face along this line
    from emerge._emerge.coord import Line
    try:
        # the same quadrature as EMerge's line of mode 1
        return abs(Line.from_points(line[0], line[1], 101).line_integral(md.E_function)) ** 2 / 2.0
    except Exception:  # noqa: BLE001
        return md.Z0


def solved_frequencies_text(name: str, freqs) -> str:
    """Message Manager line with the frequencies an interpolating sweep chose and solved (the support points of
    its interpolation), in GHz (light in THz, with the wavelengths), ascending."""
    fs = sorted(float(f) for f in freqs)
    head = f"Sweep '{name}': {len(fs)} adaptively sampled frequenc{'y' if len(fs) == 1 else 'ies'}"
    if scaling.scale() != 1:
        return f"{head}: {scaling.freq_text(*fs)}"
    return f"{head} (GHz): " + ", ".join(f"{f / 1e9:.6g}" for f in fs)


def _pass_port_data(row: dict, fa) -> None:
    """Propagation constant and port impedance of every port mode (terminal) of one adaptive pass at the
    adaptive frequencies, for the Solution Data window: how the port modes settle from pass to pass."""
    try:
        gamma, zo = port_data(fa)
    except Exception:  # noqa: BLE001
        return
    zwave = wave_impedance(fa, gamma) if TERMINALS is None else None
    for key, A in (("gamma", gamma), ("zo", zo), ("zwave", zwave)):
        if A is not None and np.size(A):
            row[key] = [[[float(v.real), float(v.imag)] for v in r] for r in np.atleast_2d(A)]


def port_data(freq) -> tuple[np.ndarray | None, np.ndarray | None]:
    """Propagation constant gamma (per port mode) and characteristic impedance Zo (per port, or per terminal
    in a terminal design) at the frequencies freq, interpolated between the solved frequencies."""
    from .terminals import interp_records
    if TERMINALS is not None:
        return interp_records(TERMINALS.records, freq)
    return interp_records(PORT_RECORDS, freq)


def decaying_root(beta2):
    """Propagation constant beta from beta^2 on the branch of a wave travelling away from the port, exp(-j beta z):
    Re(beta) >= 0 and Im(beta) <= 0, so that below cutoff gamma = j beta = alpha > 0 (decaying), not growing."""
    b = np.emath.sqrt(np.asarray(beta2, complex))
    return np.abs(b.real) - 1j * np.abs(b.imag)


def _sparam_model():
    from emerge._emerge.physics.microwave.adaptive_freq import SparamModel
    return SparamModel


def mode_beta_at(bc, k0: float, nr: int = 1) -> complex:
    """Propagation constant of port mode nr at k0, extrapolated from the nearest frequency where the port modes
    were solved: beta^2 = beta0^2 + er ur (k0^2 - k00^2) (exact for a uniformly filled port, the mean filling of
    the port face otherwise), beta proportional to k0 for TEM modes, beta = -j alpha below cutoff. EMerge's
    WavePort returns the beta of the nearest solved frequency unchanged, which hides a cutoff between solved
    frequencies."""
    modes = bc.get_modes(k0)
    md = modes[min(max(int(nr), 1), len(modes)) - 1]
    if getattr(md, "modetype", None) == "TEM":
        return complex(md.beta / md.k0 * k0)
    n2 = getattr(bc, "_ermur", None) or getattr(md, "fill_n2", None) or 1.0
    return complex(decaying_root(md.beta ** 2 + n2 * (k0 ** 2 - md.k0 ** 2)))


def wave_port_cutoffs(m, f1: float, f2: float) -> list[tuple[float, list[str]]]:
    """Cutoff frequencies strictly between f1 and f2 of the modes of the wave ports, from the propagation
    constant the solver uses for each (bisection on propagating |Re beta| > |Im beta| against decaying),
    with the port modes cut off there; sorted, cutoffs closer than 1 ppm merged."""
    try:
        from emerge._emerge.physics.microwave.bcs.port_bcs import ModalPort
        ports = [bc for bc in m.mw.bc.oftype(ModalPort) if getattr(bc, "available_modes", None)]
    except Exception:  # noqa: BLE001
        return []
    out = []
    for bc in sorted(ports, key=lambda b: b.port_number):
        nrs = sorted(getattr(bc, "port_modes", None) or [1])
        for nr in nrs:
            def beta(f, bc=bc, nr=nr):
                return mode_beta_at(bc, 2 * np.pi * f / C0, nr)

            def propagates(f):
                b = beta(f)
                return abs(b.real) > abs(b.imag)
            try:
                lo, hi = float(f1), float(f2)
                p_lo, p_hi = propagates(lo), propagates(hi)
                if p_lo == p_hi:
                    continue
                for _ in range(60):
                    mid = 0.5 * (lo + hi)
                    if propagates(mid) == p_lo:
                        lo = mid
                    else:
                        hi = mid
                    if hi - lo <= 1e-9 * hi:
                        break
            except Exception:  # noqa: BLE001
                continue
            label = f"wave port {bc.port_number}" + (f" mode {nr}" if len(nrs) > 1 else "")
            out.append((0.5 * (lo + hi), len(out), label))
    out.sort()
    merged: list[tuple[float, list]] = []
    for fc, i, label in out:
        if merged and fc - merged[-1][0] <= 1e-6 * fc:
            merged[-1][1].append((i, label))
        else:
            merged.append((fc, [(i, label)]))
    return [(fc, [label for _, label in sorted(labels)]) for fc, labels in merged]


def near_cutoffs(m, band) -> list[float]:
    """The cutoffs of wave port modes around a band, up to three times as far as its ends (Hz): a mode and its
    impedance follow sqrt(f^2 - fc^2) inside the band also when their cutoff fc is that far outside of it."""
    lo, hi = float(np.min(band)), float(np.max(band))
    out: list[float] = []
    for fc, _ in wave_port_cutoffs(m, lo / 3, lo) + wave_port_cutoffs(m, hi, 3 * hi):
        if not out or fc > out[-1] * 1.001:         # one for the same mode of several ports
            out.append(fc)
    return out


CUTOFF_CLEARANCE = 0.01     # solved frequencies keep 1 % from a cutoff: there beta -> 0 and the mode is singular


def clear_of_cutoffs(band, cuts, rel: float = CUTOFF_CLEARANCE) -> tuple[float, float]:
    """First and last start frequency of a band between cutoffs: the band edges, moved inside the band to at
    least rel * fc from a cutoff fc. At a cutoff the propagation constant of the mode is zero (infinite wave
    impedance, no power): a solution there is ill-conditioned and spoils the rational fit of the band; the
    band edge itself is interpolated."""
    lo, hi = float(np.min(band)), float(np.max(band))
    a, b = lo, hi
    for fc in cuts:
        if fc <= lo and lo < fc * (1 + rel):
            a = max(a, fc * (1 + rel))
        if fc >= hi and hi > fc * (1 - rel):
            b = min(b, fc * (1 - rel))
    return (a, b) if a < b else (lo, hi)


CUTOFF_SOLVE_LIMIT = 1e-3     # sweep frequencies closer than this (relative) to a cutoff are not solved


def band_gap(band, solved, cuts, rel: float = CUTOFF_SOLVE_LIMIT) -> list[float]:
    """The frequencies of a band outside the range of its solved frequencies (between the last solution and
    a cutoff next to the band), not closer than rel * fc to a cutoff fc."""
    if not solved:
        return []
    lo, hi = min(solved), max(solved)
    return [float(f) for f in band if (f < lo or f > hi) and float(f) not in solved
            and all(abs(f / fc - 1) >= rel for fc in cuts)]


def cutoff_variable(ff, cutoffs):
    """x(ff) and its inverse for the check points of a band: sqrt(f^2 - fc^2) above a cutoff fc next to the
    band (the propagation constant of the mode cut off there), else f."""
    ff = np.asarray(ff, float)
    for fc, _ in cutoffs:
        if fc <= ff.min():
            return np.sqrt(np.maximum(ff ** 2 - fc ** 2, 0.0)), lambda x, fc=fc: np.sqrt(x ** 2 + fc ** 2)
    return ff, lambda x: x


def band_cutoffs(band, cuts, rel: float = 0.01) -> tuple:
    """The cutoffs (fc, rows) next to a band between cutoffs: the highest one below it and the lowest one above
    it, each with those within rel of it (the same mode at two ports, solved apart)."""
    lo, hi = float(np.min(band)), float(np.max(band))
    below = [c for c in cuts if c[0] <= lo]
    above = [c for c in cuts if c[0] >= hi]
    out = []
    if below:
        top = max(fc for fc, _ in below)
        out += [c for c in below if c[0] >= top * (1 - rel)]
    if above:
        bottom = min(fc for fc, _ in above)
        out += [c for c in above if c[0] <= bottom * (1 + rel)]
    return tuple(out)


def cutoff_rows(labels, port_map) -> frozenset:
    """The rows of S of the wave port modes named in labels ("wave port 2 mode 2", "wave port 1")."""
    import re
    rows = {(int(q.get("number", 0)), int(q.get("mode", 1))): i for i, q in enumerate(port_entries(port_map))}
    out = set()
    for label in labels:
        mt = re.fullmatch(r"wave port (\d+)(?: mode (\d+))?", label)
        if mt:
            key = (int(mt.group(1)), int(mt.group(2) or 1))
            if key in rows:
                out.add(rows[key])
    return frozenset(out)


def split_at(fr, cuts) -> list[np.ndarray]:
    """The frequencies fr (ascending) in bands between the cutoffs; empty bands are left out."""
    fr = np.asarray(fr, float)
    edges = [-np.inf, *sorted(cuts), np.inf]
    bands = [fr[(fr >= lo) & (fr < hi)] for lo, hi in zip(edges[:-1], edges[1:])]
    return [b for b in bands if len(b)]


def port_beta(freq: np.ndarray, nports: int) -> np.ndarray:
    """Propagation constant per port at arbitrary frequencies (beta^2 linear in f^2, exact for uniform ports)."""
    fs = np.array(sorted(BETA))
    if len(fs) == 0:
        return np.zeros((len(freq), nports), complex)
    B = np.array([np.resize(BETA[f], nports) for f in fs])
    out = np.zeros((len(freq), nports), complex)
    for i in range(nports):
        if len(fs) == 1:
            out[:, i] = B[0, i]
            continue
        # in GHz: with f^2 in Hz^2 next to a column of ones, lstsq drops the constant (cutoff) term
        A = np.c_[(fs / 1e9) ** 2, np.ones_like(fs)]
        coef, *_ = np.linalg.lstsq(A, B[:, i] ** 2, rcond=None)
        out[:, i] = decaying_root(coef[0] * (np.asarray(freq, float) / 1e9) ** 2 + coef[1])
    return out


def impedance_multiplier(ev, b: Assignment) -> float:
    """The impedance multiplier of a symmetry boundary: 2 for a Perfect E plane through a port (the model has half of
    its voltage), 0.5 for a Perfect H plane (half of its current)."""
    text = b.props.get("ImpedanceMultiplier", "1") or "1"
    m = float(ev.value(text))
    if not (np.isfinite(m) and m > 0):
        raise RuntimeError(f"{b.name}: the impedance multiplier '{text}' must be positive")
    return m


def cutting_plane(port_tags: list[int], plane_tags: list[int]) -> tuple[np.ndarray, float] | None:
    """(unit normal, offset) of the plane of the faces plane_tags when it cuts the port faces port_tags: an edge of
    the port lies on one of these faces, the port itself does not. None otherwise."""
    import gmsh
    from .terminals import _curve_points
    box = np.array([gmsh.model.getBoundingBox(2, t) for t in port_tags], float)
    size = float(np.linalg.norm(box[:, 3:].max(axis=0) - box[:, :3].min(axis=0)))
    tol = 1e-5 * size
    curves = {abs(t) for f in port_tags for d, t in gmsh.model.getBoundary([(2, f)], combined=False, oriented=False)}
    edges = [_curve_points(c, 9) for c in sorted(curves)]
    centres = np.array([gmsh.model.occ.getCenterOfMass(2, t) for t in port_tags], float)
    for s in plane_tags:
        lo, hi = gmsh.model.getParametrizationBounds(2, s)
        n = np.asarray(gmsh.model.getNormal(s, [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2]), float)[:3]
        n = n / (np.linalg.norm(n) or 1.0)
        c = float(n @ np.asarray(gmsh.model.occ.getCenterOfMass(2, s), float))
        if np.all(np.abs(centres @ n - c) <= tol):
            continue                        # the port lies in the plane
        b = np.asarray(gmsh.model.getBoundingBox(2, s), float)
        for p in edges:
            if np.all(np.abs(n @ p - c) <= tol) and np.all(p >= b[:3, None] - tol) and np.all(p <= b[3:, None] + tol):
                return n, c
    return None


def cutting_planes(port_tags: list[int], sym_faces: list) -> list[tuple[str, str, tuple[np.ndarray, float]]]:
    """(E or H, boundary name, (normal, offset)) of the symmetry planes sym_faces [(E or H, name, face tags)] that cut the
    port faces port_tags. A plane in two boundaries counts once."""
    out = []
    for kind, name, faces in sym_faces:
        plane = cutting_plane(port_tags, faces)
        if plane is not None and not any(abs(plane[0] @ n) > 1 - 1e-6 and abs(plane[1] - c * np.sign(plane[0] @ n)) < 1e-9
                                         for _, _, (n, c) in out):
            out.append((kind, name, plane))
    return out


def reference_impedance(ev, text: str) -> complex | float:
    """A reference impedance (ohm) that may be complex, e.g. ``12-150j ohm``; its real part must be positive."""
    z = ev.complex_value(text)
    if not np.real(z) > 0:
        raise RuntimeError(f"Reference impedance '{text}': the real part must be positive")
    return z


def lumped_impedance(ev, props: dict) -> complex | float:
    """Full port impedance of a lumped port (complex allowed: the S-parameters refer to it as power waves)."""
    return reference_impedance(ev, props["Impedance"])


def ohm_json(z) -> float | str:
    """An impedance for ports.json: a float when it is real (as before), else its complex text."""
    return float(np.real(z)) if not np.imag(z) else str(complex(z))


def power_wave_rows(port_map: list, n: int) -> np.ndarray:
    """Rows of S referred to complex impedances as power waves: the terminals with a complex reference, else
    the port rows with a complex renormalization impedance (results.power_rows)."""
    from .results import power_rows
    if TERMINALS is not None:
        z = TERMINALS.zref
        return np.resize(z.imag != 0, n) if len(z) else np.zeros(n, bool)
    return power_rows(port_entries(port_map), n)


def solver_reference(z0, port_map: list):
    """The solver's port impedances z0, for the full structure, when the port post-processing renormalizes S (stored
    with the S-parameters for Edit Sources, results.fem_waves), else None."""
    if TERMINALS is not None or not any(q.get("renorm_ohm") is not None for q in port_map):
        return None
    z = np.array(z0, complex)
    return z * impedance_multipliers(port_entries(port_map), z.shape[-1]) if z.ndim else z


def postprocess_ports(freq, S, z0, port_map: list) -> tuple[np.ndarray, np.ndarray]:
    """Wave-port de-embedding and renormalization (port post-processing). Terminal S-parameters are
    de-embedded and referred to the terminal impedances when they are made (terminals.Terminals)."""
    S = np.array(S, complex)
    if TERMINALS is not None:
        rows = [q if q.get("kind") == "lumped" else {} for q in TERMINALS.ports for _ in q["terminals"]]
        if any(lumped_deembeds(q) for q in rows):
            S = deembed_lumped_terminals(S, freq, TERMINALS.zref, rows)
        return S, np.asarray(z0, complex).ravel()
    n = S.shape[1]
    ports = port_entries(port_map)[:n]
    beta = port_beta(np.asarray(freq, float), n) if any(q.get("deembed") for q in ports) else None
    return deembed_renormalize(S, z0, ports, beta, freq=freq)


def _z0(grid) -> np.ndarray:
    try:
        return np.asarray(grid.Z0)
    except Exception:  # noqa: BLE001
        return np.array([50.0])


def _fit(SparamModel, ff: np.ndarray, SS: np.ndarray, cutoffs: tuple = ()):
    from .results import fit_sparams
    return fit_sparams(ff, SS, cutoffs)


# --------------------------------------------------------------------------------------------
# EMerge log forwarding
# --------------------------------------------------------------------------------------------
NO_LINE_ZPI = ("Wave port on a hollow waveguide without an Integration Line: Zpv and Zvi need the voltage along a "
               "line across the guide, so its Zo is Zpi (from the wall current). Draw an Integration Line on the "
               "port (right click, Draw Integration Line) for Zpv or Zvi")


def _install_log_sink() -> None:
    from loguru import logger
    logger.remove()

    from . import local_refine as LR
    # while a finished mesh is handed to EMerge, its mesh-generation messages are not true: gmsh only
    # carries the arrays, nothing is meshed
    loading = {"Starting mesh generation phase.": None,
               "Calling GMSH mesher": "Loading the {} into EMerge (no gmsh meshing)",
               "GMSH Meshing complete!": None}
    # a port with several signal conductors has no single conductor pair, so EMerge finds no voltage line for
    # its modes; the terminal impedances come from the line voltages of every conductor (terminals.py)
    no_pair = ("PEC islands without a terminal definition", "Skipping characteristic impedance calculation.")

    told: set = set()

    def sink(message):
        rec = message.record
        msg = rec["message"]
        lvl = rec["level"].name.lower()
        if LR.LOADING and msg in loading:
            if loading[msg] is None:
                return
            msg = loading[msg].format(LR.LOADING[-1])
        if (MULTI_TERMINAL_PORTS or HYBRID_PORTS) and any(x in msg for x in no_pair):
            return
        if HYBRID_PORTS and "no wall current found" in msg:      # a mode of a dielectric waveguide has no metal wall
            return
        if "needs a voltage integration line" in msg and not told:
            # the impedance definition of the port (Zpv, Zvi) is not what the reports show: tell it once
            told.add(msg)
            emit("log", level="warning", msg=NO_LINE_ZPI)
        if lvl in ("warning", "error", "critical"):
            emit("log", level="warning" if lvl == "warning" else "error", msg=msg)
        elif lvl == "info":
            emit("emerge", msg=msg)
    logger.add(sink, level="INFO")


def run(project_path: str, design: str, setup: str, out_dir: str) -> int:
    try:
        proj = Project.load(project_path)
        des = proj.design(design)
        st = des.setup(setup)
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        _PROGRESS.update(file=Path(out_dir) / "progress.json", phase=None)
        _PROGRESS["file"].unlink(missing_ok=True)          # not the phase of an earlier run
        rebuild: list = []
        fills: list = []
        if schema.is_planar(des):
            from .planar import PlanarRun     # layered board: 2.5D method of moments (hertzon-mom)
            PlanarRun(proj, des, st, Path(out_dir)).run()
            return 0
        (Path(out_dir) / "planar.json").unlink(missing_ok=True)      # of an earlier run as a planar design
        while True:
            try:
                cls = Bridge
                if schema.is_magnetostatic(des):
                    from .magnetostatic import MagnetostaticBridge as cls     # coils, magnets, inductances
                elif schema.is_static(des):
                    from .static import StaticBridge as cls     # electrostatic design: its own solve
                cls(proj, des, st, Path(out_dir), gap_fills=fills, rebuilds=rebuild).run()
                break
            except MeshRetry as retry:
                # a fresh model (the failed one holds the fragmented geometry) built with the workaround
                for name in retry.rebuild[len(rebuild):]:
                    warn(f"The initial mesh failed: imported body '{name}' got no elements (its CAD faces and "
                         f"edges disagree); its faces were rebuilt and the model meshed again")
                for f in retry.fills[len(fills):]:
                    warn(f"The initial mesh failed at {cad_repair.describe(f)}; the gap was filled with the metal of "
                         f"'{f['object']}' and the model meshed again")
                rebuild, fills = retry.rebuild, retry.fills
        return 0
    except KeyboardInterrupt:
        # Ctrl+C in a console (while Python code runs): not a failure, but not running any more
        emit("log", level="warning", msg="Analysis interrupted")
        if not os.environ.get("HERTZON_TUNING"):
            try:
                ResultStore(Path(out_dir)).write_json("status.json", {"state": "aborted", "finished": time.time()})
            except Exception:  # noqa: BLE001
                pass
        return 130
    except Exception as ex:  # noqa: BLE001
        msg, tb = failure_message(ex), traceback.format_exc()
        emit("log", level="error", msg=f"{type(ex).__name__}: {msg}")
        why = explain_failure(ex)
        for line in why:                                    # which objects: the tag of gmsh means nothing to the user
            emit("log", level="error", msg=line)
        if why:
            msg = f"{msg} - {why[0]}"
        emit("traceback", text=tb)
        tune = os.environ.get("HERTZON_TUNING")
        if not tune:
            try:
                ResultStore(Path(out_dir)).write_json("status.json", {
                    "state": "failed", "error": msg, "step": _PROGRESS.get("text") or "",
                    "traceback": tb[-6000:]})
            except Exception:  # noqa: BLE001
                pass
        else:
            # the setup keeps its solution; the failure goes to the state of the tuning model (MCP get_tuning)
            try:
                from . import tuning as _tuning
                _tuning.write_tuning_status(Path(out_dir), json.loads(tune).get("sweep", ""), "failed", error=msg,
                                            step=_PROGRESS.get("text") or "", traceback=tb[-3000:])
            except Exception:  # noqa: BLE001
                pass
        emit("failed", error=msg)
        return 1


def surface_distance(p, points, tris):
    """Smallest distance (m) from the point p to the triangles (tris indexes points), or None without a mesh: the distance to the
    plane where the point projects into the triangle, else to the nearest edge, for all triangles at once."""
    import numpy as np
    if points is None or tris is None or len(tris) == 0:
        return None
    P = np.asarray(points, float)
    T = np.asarray(tris, int)
    a, b, c = P[T[:, 0]], P[T[:, 1]], P[T[:, 2]]
    p = np.asarray(p, float)

    def edge(u, w):
        e = w - u
        t = np.clip(((p - u) * e).sum(1) / np.maximum((e * e).sum(1), 1e-300), 0.0, 1.0)
        return np.sqrt(((u + e * t[:, None] - p) ** 2).sum(1))
    d_edge = np.minimum(np.minimum(edge(a, b), edge(b, c)), edge(c, a))
    ab, ac, ap = b - a, c - a, p - a
    n = np.cross(ab, ac)
    nn2 = np.maximum((n * n).sum(1), 1e-300)
    # barycentric coordinates of the projection of p
    v = (np.cross(ap, ac) * n).sum(1) / nn2
    w = (np.cross(ab, ap) * n).sum(1) / nn2
    inside = (v >= 0) & (w >= 0) & (v + w <= 1)
    d_plane = np.abs((ap * n).sum(1)) / np.sqrt(nn2)
    return float(np.where(inside, d_plane, d_edge).min())


_ACTIVE: list = []          # the Bridge of this process (explain_failure looks at its objects)

_GMSH_KINDS = {"face": 2, "surface": 2, "edge": 1, "curve": 1, "region": 3, "volume": 3, "point": 0, "vertex": 0}


def explain_failure(ex: BaseException) -> list[str]:
    """What the failure of the geometry or the mesher says about WHERE it is: gmsh reports "Unknown model face with tag 392" and
    the like for a face, edge or volume it cannot find or process. The tag means nothing to the user: this names the objects
    that have that face (its volume neighbours) or lie at its place, and the usual cause - two objects that overlap, touch
    tangentially or leave a sliver of a gap there - so that the Validation Check / the object can be looked at."""
    import re
    m = re.search(r"(?:model )?(face|surface|edge|curve|region|volume|point|vertex)\s+(?:with tag\s+|tag\s+|#)?(\d+)", str(ex),
                  re.I)
    if m is None or not _ACTIVE:
        return []
    dim, tag = _GMSH_KINDS[m.group(1).lower()], int(m.group(2))
    b = _ACTIVE[-1]
    out: list[str] = []
    if dim == 3:
        # The objects keep the volume tags of the merged and split geometry, also when gmsh is shut down already (the
        # error of commit_geometry comes after that): the piece that is missing belongs to these objects.
        holders = sorted(n for n, g in (b.geos or {}).items()
                         if tag in {int(t) for t in (getattr(g, "tags", None) or [])})
        if holders:
            return [f"Volume {tag} is a piece of {', '.join(holders)}, and the mesher does not find it after the objects were "
                    "merged and split: usually a sliver of that object between two others that overlap or touch (a hidden "
                    "or leftover copy of a tool body, a body of an import that lies in another one). Run the Validation "
                    f"Check (Modeler) and look at the pairs with {holders[0]}; hide or delete the object you do not need"]
    try:
        import gmsh
        exists = (dim, tag) in gmsh.model.getEntities(dim)
        if not exists:
            was = (getattr(b, "face_owner", None) or {}).get(tag) if dim == 2 else None
            return [f"{m.group(1).capitalize()} {tag}" + (f" was a face of '{was}' before the objects were merged and split"
                                                       if was else " does not exist any more in the geometry the mesher worked on")
                    + ": objects that overlap or touch each other by a sliver are the usual cause - run the Validation Check "
                    "(Modeler) and look at the pairs it names" + (f"; start with '{was}'" if was else "")]
        x0, y0, z0, x1, y1, z1 = gmsh.model.getBoundingBox(dim, tag)
        c = ((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2)
        diag = max(((x1 - x0) ** 2 + (y1 - y0) ** 2 + (z1 - z0) ** 2) ** 0.5, 1e-9)
        owners: list[str] = []
        if dim == 2:
            vols = {int(t) for t in gmsh.model.getAdjacencies(2, tag)[0]}
            for name, g in (b.geos or {}).items():
                try:
                    if vols & {int(t) for t in g.tags}:
                        owners.append(name)
                except Exception:  # noqa: BLE001
                    continue
        near = []
        tol = 1e-3 * diag + 1e-7
        for name, t in (b.tess or {}).items():
            bb = getattr(t, "bbox", None)
            if bb is None or len(bb) != 6 or name in owners:
                continue
            if all(bb[i] - tol <= c[i] <= bb[i + 3] + tol for i in range(3)):
                near.append(name)
        where = f"at {scaling.size_text(*c)}, about {scaling.size_text(diag, digits=3)} across"
        if owners:
            out.append(f"{m.group(1).capitalize()} {tag} {where} belongs to: {', '.join(sorted(owners))}")
        else:
            out.append(f"{m.group(1).capitalize()} {tag} {where}")
        if near:
            out.append(f"Objects whose extent contains that place: {', '.join(sorted(near)[:8])}"
                       + (" ..." if len(near) > 8 else ""))
        out.append("A mesher failure at one face is usually two objects that overlap, touch tangentially or leave a sliver "
                   "of a gap there: the Validation Check (Modeler) names such pairs; select the objects named above")
    except Exception:  # noqa: BLE001 - an explanation must never hide the real error
        return out
    return out


def failure_message(ex: BaseException) -> str:
    """The message of a failed analysis: the error itself and the step it happened in (the last progress
    text, e.g. "Pass 3: refining the mesh"), so a crash of the mesh refinement does not read like a problem
    of the ports or the solver."""
    msg = str(ex) or type(ex).__name__
    step = (_PROGRESS.get("text") or "").strip()
    if step and step not in msg:
        msg = f"{msg} (in step '{step}')"
    from .results import long_path_hint
    hint = long_path_hint(ex)
    return f"{msg}. {hint}" if hint else msg
