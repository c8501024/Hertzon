"""The cross-section of a line, solved full-wave with the port mode solver: a 2D eigenmode problem on the port face
of a thin slab of the line in a shielded box.

Two users. The full-wave line model of the circuit simulator (solve) needs the lines of a schematic at a few
frequencies up to the highest analysis frequency; the line length is applied to the result in the circuit
analysis, so changing a length needs no new solve. "Simulate with FEM" of the transmission line calculator
(solve_at) needs one line at one frequency, and there also the stripline, the two modes of coupled microstrip and
a solder mask. The results are cached per cross-section.

The mode solver gives the dispersion, the line impedance and the dielectric loss; the conductor loss is added from
the closed-form surface-resistance model, because the mode solver treats the metal as a perfect conductor."""
from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from . import tlines as TL

VERSION = 3                 # part of the cache key: raise it when the cross-section model changes
POINTS = 8                  # solved frequencies of a circuit, from fmax / POINTS to fmax
KINDS = ("MS", "CPW", "GCPW")                   # the lines of the circuit simulator
NAMES = {"MS": "Microstrip", "CPW": "Coplanar", "GCPW": "Grounded coplanar", "SL": "Stripline",
         "CMSE": "Coupled microstrip, even mode,", "CMSO": "Coupled microstrip, odd mode,"}
FAR = 40.0                  # distance of the box walls in substrate heights: they change Z0 by about 0.1 %
LOWEST = 2e6                # frequency times root of the permittivity times height ...
LOWEST_EDGE = 2e5           # ... or times strip or gap width (Hz m), from which the mode problem is well conditioned


class XSecError(RuntimeError):
    pass


class XSecStopped(XSecError):
    """The solve was stopped by the user."""


@dataclass(frozen=True)
class XSec:
    """A line cross-section. kind: MS (microstrip), CPW (coplanar, no metal under the substrate), GCPW
    (coplanar with a ground plane under the substrate and vias beside the gaps), SL (centred stripline, h the
    distance of the ground planes), CMSE and CMSO (even and odd mode of a pair of microstrips). w: strip width,
    s: gap of the coplanar lines or of the pair (m). mask: thickness of a solder mask on the laminate and on the
    copper (0: none), with its permittivity and loss tangent."""
    kind: str
    w: float
    s: float
    h: float
    t: float
    er: float
    tand: float
    mask: float = 0.0
    mask_er: float = 1.0
    mask_tand: float = 0.0

    def key(self, freqs) -> str:
        d = {k: (round(v, 12) if isinstance(v, float) else v) for k, v in asdict(self).items()}
        d.update(version=VERSION, freqs=[round(f) for f in freqs])
        return hashlib.sha1(json.dumps(d, sort_keys=True).encode()).hexdigest()[:16]

    def label(self) -> str:
        g = f", gap {self.s * 1e3:.4g} mm" if self.kind not in ("MS", "SL") else ""
        m = f", solder mask {self.mask * 1e6:.4g} um" if self.mask > 0 else ""
        return f"{NAMES[self.kind]} W {self.w * 1e3:.4g} mm{g}{m}"


def grid_fmax(f: float) -> float:
    """The highest solved frequency: f rounded up to 1, 2 or 5 times a power of ten (GHz steps), so small
    changes of the sweep reuse the cached solution."""
    f = max(float(f), 1e8)
    e = 10 ** math.floor(math.log10(f))
    for m in (1, 2, 5, 10):
        if m * e >= f * (1 - 1e-9):
            return m * e
    return 10 * e


def grid(fmax: float) -> np.ndarray:
    return np.linspace(fmax / POINTS, fmax, POINTS)


def usable(xs: XSec, freqs, factor: float = 1.0) -> np.ndarray:
    """The frequencies to solve for the wanted ones. Where the line is tiny against the wavelength the mode problem is
    ill conditioned: such a frequency is solved at the lowest one where it is not (times factor), at which Z0 is still
    that of zero frequency within 0.1 % and the effective permittivity up to 0.5 % higher (see Table.at)."""
    small = min(xs.w, xs.s or xs.w)
    size = min(xs.h, xs.w + 2 * xs.s) if xs.kind in ("CPW", "GCPW") else xs.h
    low = max(LOWEST / size, min(LOWEST_EDGE / small, 5 * LOWEST / size)) / math.sqrt(xs.er)
    return np.unique(np.maximum(np.asarray(freqs, float), factor * low))


def closed_form_eeff(xs: XSec, f: float) -> float:
    """The effective permittivity of the line at f after the formulas, without a solder mask."""
    f, sub = max(f, 1e3), (xs.er, xs.tand, 5.8e7)
    if xs.kind == "SL":
        return xs.er
    if xs.kind == "MS":
        g = TL.microstrip(f, xs.w, xs.h, xs.t, *sub)[1]
    elif xs.kind in ("CMSE", "CMSO"):
        g = TL.coupled_microstrip(f, xs.w, xs.s, xs.h, xs.t, *sub)[xs.kind == "CMSO"][1]
    else:
        g = TL.cpw(f, xs.w, xs.s, xs.h, xs.t, *sub, xs.kind == "GCPW")[1]
    return (g.imag * TL.C0 / (2 * math.pi * f)) ** 2


def index_range(xs: XSec, f: float) -> tuple[float, float]:
    """The effective index beta / k0 of the line at f after the formulas: without a solder mask, and with the material
    of the mask in place of all air. The mode of the line is looked for between the two."""
    full = ee = closed_form_eeff(xs, f)
    if xs.mask > 0 and xs.er > 1:
        q = min(max((ee - 1) / (xs.er - 1), 0.0), 1.0)          # the share of the field in the substrate
        full = max(q * xs.er + (1 - q) * xs.mask_er, ee)
    return math.sqrt(ee), math.sqrt(full)


@dataclass
class Table:
    """Solved propagation constant and impedance of one cross-section over frequency."""
    xs: XSec
    freq: np.ndarray
    gamma: np.ndarray           # complex, without conductor loss
    zo: np.ndarray              # real

    def eeff(self) -> np.ndarray:
        return (self.gamma.imag * TL.C0 / (2 * np.pi * self.freq)) ** 2

    def at(self, f: float, cond: float) -> tuple[float, complex]:
        """(Z0, gamma) at f: effective permittivity, dielectric loss per hertz and impedance interpolated linearly,
        conductor loss added. Below the lowest solved frequency they are held, the effective permittivity with the
        dispersion of the formula."""
        fr, x = self.freq, self.xs
        ee = float(np.interp(f, fr, self.eeff()))
        if f < fr[0]:
            ee *= closed_form_eeff(x, f) / closed_form_eeff(x, float(fr[0]))
        z0 = float(np.interp(f, fr, self.zo))
        ad = float(np.interp(f, fr, self.gamma.real / fr)) * f
        beta = 2 * np.pi * f * math.sqrt(max(ee, 1e-9)) / TL.C0
        rs = TL.surface_resistance(f, cond)
        if x.kind == "MS":
            ac = TL.microstrip_loss(rs, z0, x.w, x.h, x.t)
        elif x.kind == "SL":
            ac = TL.stripline_loss(rs, z0, x.w, x.h, x.t)
        elif x.kind in ("CMSE", "CMSO"):
            ac = TL.coupled_microstrip_loss(rs, z0, x.w, x.s, x.h, x.t, x.kind == "CMSO")
        else:
            ac = TL.cpw_loss(rs, z0, x.w, x.s, x.h, x.t, x.kind == "GCPW")
        return z0, complex(ad + ac, beta)


# ---- the cross-section model ----------------------------------------------------------------------------
def _mm(v: float) -> str:
    return f"{v * 1e3:.8g}mm"


def _coat(copper: list[tuple[float, float]], end: float, z: float, t: float, m: float) -> list[tuple]:
    """The solder mask from x = 0 to end as rectangles (x0, x1, z0, z1) that do not overlap: m thick on the
    laminate at the height z, on the copper (intervals of x, t thick) and on its side walls. A gap between two
    strips narrower than 2 m is full."""
    cuts = sorted({0.0, end, *(x for a, b in copper for x in (a - m, a, b, b + m) if 0 < x < end)})
    out = []
    for a, b in zip(cuts, cuts[1:]):
        if b - a < 1e-3 * m:
            continue
        x = (a + b) / 2
        if any(c0 < x < c1 for c0, c1 in copper):
            out.append((a, b, z + t, z + t + m))
        elif any(c0 - m < x < c1 + m for c0, c1 in copper):
            out.append((a, b, z, z + t + m))
        else:
            out.append((a, b, z, z + m))
    return out


def build(xs: XSec, freqs, mesh: float = 1.0):
    """A project with one 3D design: a thin slab of one half of the symmetric line in a box with perfectly
    conducting walls, a wave port over the whole cross-section and a setup that solves only the port mode at the
    frequencies. mesh scales the element sizes of the start mesh.

    In the middle is a magnetic wall, for the odd mode of a pair an electric wall, so no other mode of the line can
    be taken for the wanted one (the slot mode of a coplanar line, for example). The box is so large that its walls
    do not matter. The substrate of the grounded coplanar line ends at a via fence beside the gaps: under wide top
    grounds it is a waveguide of its own, kept in cutoff here, while the top ground goes on above. The start mesh is
    coarse; the solver refines a copy of the port face until the impedance has converged to 0.3 %."""
    from ..model import schema
    from ..model.design import Assignment, Project, Setup, Sweep
    from ..model.materials import Material
    w, s, h, t, m, kind = xs.w, xs.s, xs.h, max(xs.t, 0.0), max(xs.mask, 0.0), xs.kind
    pair, coplanar, line = kind in ("CMSE", "CMSO"), kind in ("CPW", "GCPW"), kind == "SL"
    freqs = np.atleast_1d(np.asarray(freqs, float))
    p = Project("LineModel")
    d = p.designs[0]
    d.name = "CrossSection"
    p.materials.append(Material("LineSubstrate", permittivity=f"{xs.er:g}", loss_tangent=f"{xs.tand:g}"))
    if m:
        p.materials.append(Material("LineMask", permittivity=f"{xs.mask_er:g}", loss_tangent=f"{xs.mask_tand:g}"))

    # the half cross-section: strip from xa to xb, coplanar ground from edge on, box up to half and from lo to top
    xa, xb = (s / 2, s / 2 + w) if pair else (0.0, w / 2)
    edge = xb + (s if coplanar else 0.0)
    if line:
        half, lo, top, zs = xb + 4 * h, 0.0, h, (h - t) / 2
        slab, coarse = h / 6, h / 6
    else:
        far = FAR * (edge / 3 if coplanar else h)
        half, lo, top, zs = edge + far, -max(far - h, h) if kind == "CPW" else 0.0, h + far, h
        slab = far / 115
        coarse = 6 * slab
    fence = half
    if kind == "GCPW":          # far enough for the static field, near enough for a cutoff 30 % above fmax
        fence = max(min(edge + h, TL.C0 / (4 * 1.3 * freqs.max() * math.sqrt(xs.er))), edge + max(s, w / 4))
        half = max(half, fence + h)
    mm = _mm

    def box(name: str, material: str, x0: float, x1: float, z0: float, z1: float) -> None:
        d.add_object("CreateBox", name=name, material=material, Position=f"{mm(x0)},0,{mm(z0)}",
                     XSize=mm(x1 - x0), YSize=mm(slab), ZSize=mm(z1 - z0))

    def boundary(name: str, kind_: str, objects: list[str]) -> None:
        d.boundaries.append(Assignment(name, kind_, schema.defaults(schema.BOUNDARIES[kind_]), objects=objects))

    def metal(name: str, x0: float, x1: float) -> None:
        if t > 0:
            box(name, "pec", x0, x1, zs, zs + t)
            return
        d.add_object("CreateRectangle", name=name, Position=f"{mm(x0)},0,{mm(zs)}", Axis="Z",
                     XSize=mm(x1 - x0), YSize=mm(slab))
        boundary(f"PEC_{name}", "Perfect E", [name])

    box("Substrate", "LineSubstrate", 0.0, fence, 0.0, h)
    if not line:
        box("Air", "air", 0.0, half, h, top)
    if lo < 0:
        box("AirBelow", "air", 0.0, half, lo, 0.0)
    if fence < half:
        box("Fence", "pec", fence, half, 0.0, h + t)

    # the metal, with pieces of their own at the edges of strip and gap, where the mesh is fine
    gap = s if pair or coplanar else h
    rim = min(w if pair else w / 2, max(gap, h) / 2)
    parts = [("StripEdge", xb - rim, xb)]
    if pair and xa + rim < xb - rim:
        parts += [("StripEdge2", xa, xa + rim), ("Strip", xa + rim, xb - rim)]
    elif xa < (xb - rim) * (1 - 1e-9):
        parts.append(("StripEdge2" if pair else "Strip", xa, xb - rim))
    if coplanar:
        band = min(max(s, h) / 2, fence - edge)
        parts.append(("GroundEdge", edge, edge + band))
        if edge + band < fence * (1 - 1e-9):
            parts.append(("Ground", edge + band, fence))
    for part in parts:
        metal(*part)
    if m and not line:
        copper = [(xa, xb)] + ([(edge, half)] if coplanar else [])
        for i, r in enumerate(_coat(copper, min(edge + max(6 * h, 3 * gap), fence), h, t, m), 1):
            box(f"Mask{i}", "LineMask", *r)
    if kind != "CMSO":
        d.add_object("CreateRectangle", name="Middle", Position=f"0mm,0,{mm(lo)}", Axis="X", YSize=mm(slab),
                     ZSize=mm(top - lo))
        boundary("Symmetry", "Perfect H", ["Middle"])
    d.add_object("CreateRectangle", name="PortFace", Position=f"0mm,0,{mm(lo)}", Axis="Y", XSize=mm(half),
                 ZSize=mm(top - lo))

    # power and current: the current on the strip is unambiguous where a voltage path between the strip and
    # several grounds is not. The path runs around the strip (around half of it, from wall to wall, for one strip). A
    # wide path needs fewer triangles, but it also takes in the displacement current along the line, about 0.2 (k d)^2
    # at the distance d: 0.2 % here, up to 8 % at half of the height
    q = schema.defaults(schema.EXCITATIONS["Wave Port"])
    k = 2 * math.pi * freqs.max() * math.sqrt(xs.er) / TL.C0
    near = math.inf if line else max(0.1 / k, 0.1 * min(w / 2, h, gap))
    dz = min(near, (h - t) / 4 if line else min(h, max(s, w / 2)) / 2 if coplanar else h / 2)
    side = min(near, s / 2 if coplanar else h / 4 if line else h / 2 if pair else min(w, h) / 2)
    x0 = max(xa - min(s / 4, h / 2, near), 0.0) if pair else 0.0
    path = [(x0, zs - dz), (xb + side, zs - dz), (xb + side, zs + t + dz), (x0, zs + t + dz)]
    if pair:
        path.append(path[0])
    q.update(PortNumber="1", ModeType="TEM", ImpedanceDefinition="Zpi",
             EffectiveIndex=f"{sum(index_range(xs, float(np.median(freqs)))) / 2:.4f}",
             CurrentLoop=";".join(f"{mm(x)},0mm,{mm(z)}" for x, z in path))
    d.excitations.append(Assignment("1", "Wave Port", q, objects=["PortFace"]))
    fine = max(min(w, h, gap) / 4, slab / 12)
    for name, objs, size in (("Fine", [a for a, *_ in parts if "Edge" in a], fine), ("Face", ["PortFace"], coarse)):
        q = schema.defaults(schema.MESH_OPS["Length Based On Selection"])
        q.update(MaxLength=mm(size * mesh))
        d.mesh_ops.append(Assignment(name, "Length Based On Selection", q, objects=objs))
    st = Setup("Setup1")
    st.props.update(Frequency=f"{freqs.max():.9g}Hz", PortsOnly="True", ConvergePortZo="True", PortZoTolerance="0.3")
    if len(freqs) > 1:
        sw = Sweep("Sweep")
        sw.props.update(SweepType="Discrete", Distribution="Single Points",
                        Points=";".join(f"{f:.9g}Hz" for f in freqs))
        st.sweeps.append(sw)
    d.setups.append(st)
    return p


# ---- solving and the cache ------------------------------------------------------------------------------
def cache_dir(project_path: str | None) -> Path:
    """Next to the project's results (they move with the project), else in the temporary folder."""
    if project_path:
        p = Path(project_path)
        return p.with_suffix((p.suffix or ".hzn") + "results") / "_LineModels"
    user = f"_{os.getuid()}" if hasattr(os, "getuid") else ""       # all users of a Linux computer share this folder
    return Path(tempfile.gettempdir()) / f"hertzon_line_models{user}"


def load(xs: XSec, freqs, folder: Path) -> Table | None:
    f = folder / f"{xs.key(freqs)}.npz"
    if not f.exists():
        return None
    try:
        with np.load(f) as z:
            return Table(xs, np.asarray(z["freq"], float), np.asarray(z["gamma"], complex),
                         np.asarray(z["zo"], float))
    except Exception:  # noqa: BLE001
        return None


def _converged(folder: Path) -> dict[float, complex]:
    """The propagation constant on the refined port face, which EMerge keeps beside the results, by frequency (a
    few of the band). Empty where the impedance did not converge."""
    for path in sorted(folder.glob("*.npz")):
        try:
            with np.load(path) as z:
                return {float(k) * TL.C0 / (2 * np.pi): 1j * complex(*recs[0]["beta"])
                        for k, recs in json.loads(str(z["fine"])).items()}
        except (OSError, KeyError, ValueError, IndexError):
            continue
    return {}


def _to_converged(freq: np.ndarray, gamma: np.ndarray, fine: dict[float, complex]) -> np.ndarray:
    """gamma of the start mesh, corrected to the refined face: the ratio changes little over frequency."""
    f = np.array(sorted(fine))
    g = np.array([fine[x] for x in f])
    out = []
    for new, old in ((g.real, gamma.real), (g.imag, gamma.imag)):
        at = np.interp(f, freq, old / freq) * f
        out.append(old * np.interp(freq, f, np.divide(new, at, out=np.ones_like(new), where=at != 0)))
    return out[0] + 1j * out[1]


def _process(cmd: list[str], env: dict, stop) -> tuple[int, str]:
    """Runs the solver process; stop (a threading.Event) ends it early."""
    flags = 0x08000000 if sys.platform == "win32" else 0      # CREATE_NO_WINDOW
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=env, creationflags=flags)
        try:
            while proc.poll() is None:
                if stop is not None and stop.is_set():
                    raise XSecStopped("stopped")
                time.sleep(0.05)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        log.seek(0)
        return proc.returncode, log.read().decode("utf-8", "replace")


def _failure(text: str) -> str:
    """What the output of a solver process says about its end."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    for ln in reversed(lines):
        if '"failed"' in ln:
            try:
                return str(json.loads(ln[ln.index("{"):])["error"])
            except (ValueError, KeyError):
                return ln
    return lines[-1] if lines else ""


def _run(xs: XSec, freqs, folder: Path, python: str, cores: int, stop=None) -> Table:
    from .results import ResultStore
    env = dict(os.environ, PYTHONUTF8="1", HERTZON_CORES=str(cores), HERTZON_MESH_ONLY="0",
               HERTZON_ONLY_SWEEP="", HERTZON_TUNING="")
    for v in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMBA_NUM_THREADS"):
        env[v] = str(cores)
    root = str(Path(__file__).resolve().parents[2])
    env["PYTHONPATH"] = root + os.pathsep + env.get("PYTHONPATH", "") if env.get("PYTHONPATH") else root
    msg, mesh, factor = "no result", 1.0, 1.0
    for _ in range(4):
        fr = usable(xs, freqs, factor)
        with tempfile.TemporaryDirectory(prefix="xsec_", dir=folder, ignore_cleanup_errors=True) as tmp:
            work = Path(tmp)
            build(xs, fr, mesh).save(work / "line.hzn")
            code, text = _process([python, "-m", "hertzon.solver.run", str(work / "line.hzn"), "CrossSection",
                                   "Setup1", str(work / "out")], env, stop)
            data = ResultStore(work / "out").sparams("Sweep" if len(fr) > 1 else "LastAdaptive")
            fine = _converged(work / "out" / "port_zo")
            if code != 0 or data is None or "gamma" not in data:
                msg = _failure(text) or msg
                mesh *= 0.6                 # a start mesh too coarse for the solver
                continue
            f = np.asarray(data["freq"], float)
            g = np.asarray(data["gamma"], complex)[:, 0]
            z = np.real(np.asarray(data["zo"], complex)[:, 0])
            if not fine or not (np.isfinite(g) & np.isfinite(z) & (g.imag > 0) & (z > 0)).all():
                msg = "the mode of the line was not found, or its impedance did not converge"
                factor *= 2.5               # ill conditioned: a higher frequency, or if that is none a finer mesh
                if np.array_equal(usable(xs, freqs, factor), fr):
                    mesh *= 0.6
                continue
            g = _to_converged(f, g, fine)
            if xs.kind not in ("CMSE", "CMSO"):         # half of the line carries half of the current
                z = z / 2
        np.savez(folder / f"{xs.key(freqs)}.npz", freq=f, gamma=g, zo=z, xsec=json.dumps(asdict(xs)))
        return Table(xs, f, g, z)
    raise XSecError(f"{xs.label()}: the cross-section solve failed ({msg[:300]})")


def _solve(items: list[XSec], freqs, folder: Path, python: str | None, progress=None, stop=None) -> dict[XSec, Table]:
    folder.mkdir(parents=True, exist_ok=True)
    out: dict[XSec, Table] = {}
    todo = []
    for xs in dict.fromkeys(items):
        tb = load(xs, freqs, folder)
        if tb is None:
            todo.append(xs)
        else:
            out[xs] = tb
    if not todo:
        return out
    if python is None:
        from ..mcp.clients import python_exe
        python = python_exe()
    # few threads: more hardly speed up problems of this size, and slow them down tenfold beside a busy 3D solve
    cpu = os.cpu_count() or 2
    workers = max(1, min(len(todo), cpu // 2, 4))
    cores = max(1, min(cpu // (2 * workers), 2))
    done = [0]
    if progress:
        progress(0, len(todo), f"Solving {len(todo)} line cross-section(s)")

    def one(xs: XSec) -> Table:
        tb = _run(xs, freqs, folder, python, cores, stop)
        done[0] += 1
        if progress:
            progress(done[0], len(todo), xs.label())
        return tb
    with ThreadPoolExecutor(workers) as pool:
        for xs, tb in zip(todo, pool.map(one, todo)):
            out[xs] = tb
    return out


def solve(items: list[XSec], fmax: float, project_path: str | None = None, python: str | None = None,
          progress=None) -> dict[XSec, Table]:
    """Tables of all cross-sections up to fmax (grid_fmax rounds it up): the cached ones are read, the others
    solved in parallel solver processes. progress(done, total, text) is called from worker threads."""
    return _solve(items, grid(grid_fmax(fmax)), cache_dir(project_path), python, progress)


def solve_at(items: list[XSec], f: float, python: str | None = None, stop=None) -> dict[XSec, Table]:
    """Tables of the cross-sections at the one frequency f, for the calculator. stop: a threading.Event that ends the
    solver processes (XSecStopped)."""
    return _solve(items, [float(f)], cache_dir(None), python, stop=stop)


def missing(items: list[XSec], fmax: float, project_path: str | None) -> list[XSec]:
    freqs = grid(grid_fmax(fmax))
    folder = cache_dir(project_path)
    return [xs for xs in dict.fromkeys(items) if load(xs, freqs, folder) is None]
