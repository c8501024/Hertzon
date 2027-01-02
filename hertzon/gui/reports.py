"""Result reports: rectangular, Smith, polar, radiation pattern, 3D polar and data table."""
from __future__ import annotations

import contextlib
import re
from pathlib import Path

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter
import json

from PySide6.QtCore import Signal, Qt, QSettings, QTimer
from PySide6.QtGui import QCursor, QColor
from PySide6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QComboBox, QListWidget, QPushButton, QLabel,
                               QTableWidget, QTableWidgetItem, QFileDialog, QSplitter, QFormLayout, QLineEdit,
                               QAbstractItemView, QMenu, QApplication, QDialog, QDialogButtonBox,
                               QCheckBox, QInputDialog, QColorDialog, QDoubleSpinBox, QPlainTextEdit, QMessageBox,
                               QListWidgetItem, QScrollArea, QFrame, QSlider, QToolButton)

from . import theme
from ..model.design import Report
from ..model.emc import UNCERTAINTY, corner_text, emission_report, over_limit, ringing_text  # noqa: F401
from ..model.expr import C0, OPTICAL_HZ, freq_text, split_list
from ..model.schema import limit_name
from ..post.quantities import (NF_FUNCS, MAGNITUDE_FUNCS, quantity_meta, functions_for, phasor_value,  # noqa: F401
                               migrate_near_report, NF_QUANTITIES, nf_name, QuantityMeta)
from ..solver.results import ResultStore, results_dir
from .doc import result_dir
from ..solver.ffquant import monostatic_rcs, farfield_quantities, antenna_parameters  # noqa: F401
from ..solver.ffquant import ANTENNA_QUANTITIES, ANTENNA_POWER, ANTENNA_PASSES, antenna_series, antenna_pass_series
from ..solver.ffquant import antenna_values
from ..solver.ffquant import RCS_PASSES, rcs_pass_series
from ..solver.emission import QUANTITIES as EMISSION_QUANTITIES, UNITS as EMISSION_UNITS
from ..solver import static_results as SR
from ..solver.expressions import (network, split_trace, output_variables, _FUNCS, _ast_eval,  # noqa: F401
                                  eval_expr, eval_trace, with_pairs)

ANTENNA_KINDS = ("Antenna Parameters", "Antenna Parameters Table")
EMISSION_KINDS = ("Emission", "Emission Table", "Emission Angle", "Emission Pattern")     # radiated emission at the harmonics of the signals
EIGEN_KIND = "Eigenmode Table"        # the eigenfrequencies and Q of an eigenmode solution, one row per mode
EIGEN_QUANTITIES = ["Freq", "Q"]
TDR_KINDS = ("TDR", "TDR Table")      # impedance of a port over the time of the round trip, from a sweep

ETA0 = 376.730313668
FUNCS = ["dB", "mag", "ang_deg", "ang_rad", "re", "im", "dB10"]
# Gamma is the propagation constant of the port modes (alpha + j beta, 1/m), next to their impedance Port Zo (the
# wave impedance of a mode is Zo of a port with the impedance definition Zwave); the reflection coefficient of a
# port is S(i,i) under S Parameter
CATEGORIES = ["S Parameter", "Y Parameter", "Z Parameter", "VSWR", "Group Delay", "Port Zo", "Gamma", "Effective Index",
              "Group Index"]
PORT_MODE_CATEGORIES = {"Port Zo": ("zo", "Zo"), "Gamma": ("gamma", "Gamma"), "Effective Index": ("gamma", "Neff"),
                        "Group Index": ("gamma", "Ng")}
FF_QUANTITIES = ["GainTotal", "RealizedGainTotal", "DirTotal", "GainTheta", "GainPhi", "GainLHCP", "GainRHCP",
                 "RealizedGainTheta", "RealizedGainPhi", "RealizedGainLHCP", "RealizedGainRHCP",
                 "DirLHCP", "DirRHCP", "rETotal", "rETheta", "rEPhi", "rELHCP", "rERHCP", "AxialRatioValue",
                 "BistaticRCSTotal", "BistaticRCSTheta", "BistaticRCSPhi"]
# far field categories; with only an incident wave there is no gain, only RCS and rE
FF_CATEGORIES = {
    "Gain": (["GainTotal", "GainTheta", "GainPhi", "GainLHCP", "GainRHCP"], ["dB", "mag"]),
    "Realized Gain": (["RealizedGainTotal", "RealizedGainTheta", "RealizedGainPhi", "RealizedGainLHCP",
                       "RealizedGainRHCP"], ["dB", "mag"]),
    "Directivity": (["DirTotal", "DirLHCP", "DirRHCP"], ["dB", "mag"]),
    "rE": (["rETotal", "rETheta", "rEPhi", "rELHCP", "rERHCP"], ["dB", "mag"]),
    "Axial Ratio": (["AxialRatioValue"], ["dB", "mag"]),
    "Bistatic RCS": (["BistaticRCSTotal", "BistaticRCSTheta", "BistaticRCSPhi"], ["dBsm", "m^2"]),
}


def ff_categories(design) -> list[str]:
    pw = not design.ports() and any(e.kind == "Incident Plane Wave" and e.enabled for e in design.excitations)
    return ["Bistatic RCS", "rE"] if pw else ["Gain", "Realized Gain", "Directivity", "rE", "Axial Ratio"]


def ff_trace(tr: str) -> tuple[str, str]:
    """'dB(GainTotal)' -> ('dB', 'GainTotal'); a plain quantity (RCS in m^2) -> ('', name)."""
    m = re.match(r"(\w+)\((\w+)\)", tr)
    return m.groups() if m else ("", tr.strip())




# units of the report quantities (linear); dB of them is "dB", of an area "dBsm"
_QTY_UNITS = {"S": "", "Y": "S", "Z": "Ω", "VSWR": "", "Zo": "Ω", "Zwave": "Ω", "TDRZ": "Ω", "Time": "s", "Gamma": "1/m", "Neff": "", "Ng": "", "Freq": "Hz", "F": "Hz",
              "RadiatedPower": "W", "AcceptedPower": "W", "IncidentPower": "W", "MaxU": "W/sr",
              "ThetaAtMax": "deg", "PhiAtMax": "deg", **EMISSION_UNITS, "Energy": "J", "Power": "W", "Pass": ""}
_QTY_UNITS.update({q: "V/m" if q.endswith("_E") or q.startswith("E_") else "A/m" for q in NF_QUANTITIES})
_PREFIX_UNITS = (("Emission_", "dBµV/m"), ("Share_", "%"), ("rE", "V"), ("NearE", "V/m"), ("NearH", "A/m"), ("BistaticRCS", "m²"), ("MonostaticRCS", "m²"))


def trace_unit(doc, trace: str) -> str | None:
    """Unit of what a trace plots: 'dB', 'Ω', 'W', 'V/m', '' (dimensionless), None when unknown (an output
    variable, a sum of different units)."""
    import ast
    expr = split_trace(trace)[0]
    try:
        tree = ast.parse(expr, mode="eval").body
    except SyntaxError:
        return None
    eqs = {e.name: e.expr for e in doc.design.field_exprs}

    def name_unit(n):
        if n in eqs:
            from ..post.calc import lang as L
            from .calc_bridge import make_env
            try:
                return L.unit_label(L.analyze(n, make_env(doc)))
            except L.CalcError:
                return None
        if n in _QTY_UNITS:
            return _QTY_UNITS[n]
        for pre, u in _PREFIX_UNITS:
            if n.startswith(pre):
                return u
        if n in ANTENNA_QUANTITIES or n.startswith(("Gain", "Dir", "RealizedGain", "AxialRatio", "Peak")) \
                or n in ("RadiationEfficiency", "FrontToBackRatio"):
            return ""
        return None

    def unit(node):
        if isinstance(node, ast.Constant):
            return ""
        if isinstance(node, ast.Name):
            return name_unit(node.id)
        if isinstance(node, ast.UnaryOp):
            return unit(node.operand)
        if isinstance(node, ast.BinOp):
            a, b = unit(node.left), unit(node.right)
            if isinstance(node.op, (ast.Add, ast.Sub)):
                return a if a == b else None
            if isinstance(node.op, (ast.Mult, ast.Div)):
                if b == "":
                    return a
                if a == "" and isinstance(node.op, ast.Mult):
                    return b
            return None
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            fn, args = node.func.id, node.args
            if fn in ("S", "Y", "Z", "VSWR", "Zo", "Zwave", "Gamma", "Neff", "Ng", "TDRZ"):
                return _QTY_UNITS[fn]
            if fn in SR.STATIC_UNITS and fn not in ("Energy", "Power"):
                return SR.STATIC_UNITS[fn]          # C(T1,T1) [F], R(T2,T2) [Ω], V(Inner) [V] ...
            if fn == "GroupDelay":
                return "s"
            if not args:
                return None
            inner = unit(args[0])
            if fn in ("dB", "dB10", "dB20"):
                return "dBsm" if inner == "m²" else "dB"
            if fn == "dBsm":
                return "dBsm"
            if fn in ("ang_deg", "phase_deg"):
                return "deg"
            if fn in ("ang_rad", "phase", "angle"):
                return "rad"
            if fn in ("mag", "abs", "re", "im", "real", "imag", "conj", "x", "y", "z", "rho", "phi", "r", "theta",
                      "envelope", "inst"):
                return inner
        return None
    return unit(tree)


def unit_label(units: list) -> str:
    """Axis label from the units of its traces: '[dB]', '[Ω] / [S]'; '' when unknown or dimensionless."""
    known = [u for u in dict.fromkeys(units) if u]
    return " / ".join(f"[{u}]" for u in known)


def with_unit(doc, trace: str) -> str:
    """'dB(S(1,1)) [dB]': a trace name with its unit (table headers)."""
    u = trace_unit(doc, trace)
    return f"{trace} [{u}]" if u else trace


def _static_design(doc) -> bool:
    from ..model import schema
    return schema.is_static(doc.design)


def is_fields_report(doc, report: Report) -> bool:
    """A Fields report (equations computed from the fields), also one made before reports had the flag."""
    if report.kind not in ("Rectangular", "Data Table"):
        return False
    if report.props.get("fields"):
        return True
    from .calc_bridge import field_names_in, uses_fields
    return bool(report.traces) and uses_fields(doc, field_names_in(doc.design, split_trace(report.traces[0])[0]))


def solution_list(doc) -> list[str]:
    out = []
    if not doc.project.path:
        return out
    for s in doc.design.setups:
        st = ResultStore(result_dir(doc, s.name))
        sols = st.solutions()
        for sol in sols:
            out.append(f"{s.name} : {sol}")
        if sols:
            out += [f"{s.name} : {x}" for x in adaptive_pass_solutions(st)]
        out += [f"{s.name} : {x}" for x in SR.static_solutions(st)]
    return out


def adaptive_pass_solutions(st: ResultStore) -> list[str]:
    conv = st.read_json("convergence.json", {}) or {}
    passes = [p for p in conv.get("passes", []) if p.get("S")]
    if not passes:
        return []
    fa = conv.get("frequencies") or [0.0]
    if len(fa) == 1:
        return ["AdaptivePasses"]
    return [f"AdaptivePasses @ {f / 1e9:.6g}GHz" for f in fa]


def adaptive_pass_data(st: ResultStore, sol: str) -> dict | None:
    """S-parameters of every adaptive pass, with the pass number as x axis."""
    conv = st.read_json("convergence.json", {}) or {}
    passes = [p for p in conv.get("passes", []) if p.get("S")]
    if not passes:
        return None
    fa = conv.get("frequencies") or [0.0]
    k = 0
    if "@" in sol:
        target = sol.split("@")[1].strip().lower().replace("ghz", "")
        k = min(range(len(fa)), key=lambda i: abs(fa[i] / 1e9 - float(target)))
    last = st.sparams("LastAdaptive")
    z0 = last["z0"] if last is not None else np.array([50.0])
    S = []
    for p in passes:
        # the S-parameters after the port post-processing, like LastAdaptive (#778): stored with the pass, for
        # older results applied here to the solver's S of the pass
        key = "S_ports" if p.get("S_ports") else "S"
        flat = np.asarray(p[key][min(k, len(p[key]) - 1)], float)
        v = flat[:, 0] + 1j * flat[:, 1]
        n = int(round(np.sqrt(len(v))))
        Sk = v.reshape(n, n)
        if key == "S" and last is not None:
            Sk = _pass_postprocess(st, p, last, Sk, fa, k)
        S.append(Sk)
    x = np.array([p["pass"] for p in passes], float)
    out = {"freq": x, "S": np.array(S), "z0": z0, "solved": x, "ports": last["ports"] if last is not None else [],
           "xaxis": "Pass", "adaptive_freq": fa[k]}
    if last is not None and last.get("power_waves") is not None:
        out["power_waves"] = last["power_waves"]
    for key in ("gamma", "zo", "zwave"):
        # port modes of every pass (solutions since this version), else none: Gamma and Zo stay unknown per pass
        if all(p.get(key) for p in passes):
            rows = [np.asarray(p[key][min(k, len(p[key]) - 1)], float) for p in passes]
            if len({len(r) for r in rows}) == 1:
                out[key] = np.array([r[:, 0] + 1j * r[:, 1] for r in rows])
    if last is not None and last.get("terminals"):
        out["terminals"] = last["terminals"]
    return out


def _pass_postprocess(st: ResultStore, p: dict, last: dict, Sk: np.ndarray, fa: list, k: int) -> np.ndarray:
    """Port post-processing of LastAdaptive applied to the solver S of a pass stored without it (#778)."""
    from ..solver.results import pass_postprocess
    try:
        ports = st.read_json("ports.json", None) or last.get("ports") or []
        gamma = None
        for g in (p.get("gamma"), last.get("gamma")):
            if g is None or not len(g):
                continue
            g = np.asarray(g[min(k, len(g) - 1)])
            gamma = g[:, 0] + 1j * g[:, 1] if g.ndim == 2 and g.shape[-1] == 2 and not np.iscomplexobj(g) else g
            break
        return pass_postprocess(Sk, fa[k], ports, last["z0"], terminals=last.get("terminals"), gamma=gamma,
                                z0_solver=last.get("z0_solver"))
    except Exception:  # noqa: BLE001  (a result the post-processing cannot read: the solver's S as before)
        return Sk


def _ff_solutions(st: ResultStore, setup: str) -> list[str]:
    """Solutions of one result folder with stored far field surface fields."""
    return [f"{setup} : {sol}" for sol in st.solutions() if (st.folder / f"huygens_{sol}.npz").exists()]


def _antenna_solutions(st: ResultStore, setup: str) -> list[str]:
    """Solutions of one result folder with far fields (antenna parameters over frequency) and the passes."""
    out = _ff_solutions(st, setup)
    rows = [r for v in (st.read_json(ANTENNA_PASSES, {}) or {}).values() for r in v]
    if rows:
        fa = rows[-1].get("freq") or [0.0]
        out += [f"{setup} : AdaptivePasses"] if len(fa) == 1 else \
            [f"{setup} : AdaptivePasses @ {f / 1e9:.6g}GHz" for f in fa]
    return out


def antenna_solution_list(doc) -> list[str]:
    """Solutions with far fields (antenna parameters over frequency) and the adaptive passes."""
    if not doc.project.path:
        return []
    return [x for s in doc.design.setups for x in _antenna_solutions(ResultStore(result_dir(doc, s.name)), s.name)]


def emission_solution_list(doc) -> list[str]:
    """The sweeps with far fields."""
    return [s for s in ff_solution_list(doc) if not s.endswith("LastAdaptive")]


def ff_solution_list(doc) -> list[str]:
    """Solutions with stored far field surface fields (LastAdaptive and the sweeps that saved fields)."""
    if not doc.project.path:
        return []
    return [x for s in doc.design.setups for x in _ff_solutions(ResultStore(result_dir(doc, s.name)), s.name)]


def sweeps_without_fields(doc) -> list[str]:
    """Solved sweeps without far field surface fields (Interpolating, or Save fields off)."""
    out = []
    if not doc.project.path:
        return out
    for s in doc.design.setups:
        st = ResultStore(result_dir(doc, s.name))
        out += [f"{s.name} : {sol}" for sol in st.solutions()
                if sol != "LastAdaptive" and not (st.folder / f"huygens_{sol}.npz").exists()]
    return out


def ff_frequencies(ff: dict) -> list[tuple[int, float]]:
    """(index k, frequency in Hz) of the far fields of a solution, sorted by frequency."""
    from ..solver.farfield_post import stored_frequencies
    return stored_frequencies(ff)


def _rcs_solutions(st, setup: str) -> list[str]:
    """The monostatic RCS solutions of one setup's results: far fields of an incident wave and the passes."""
    labels = sorted(p.stem[len("huygens_"):] for p in st.folder.glob("huygens_*.npz")) \
        if st.folder.exists() else []
    if "LastAdaptive" in labels:
        labels.remove("LastAdaptive")
        labels.insert(0, "LastAdaptive")
    out = [f"{setup} : {x}" for x in labels]
    rows = [r for v in (st.read_json(RCS_PASSES, {}) or {}).values() for r in v]
    if rows:
        fa = rows[-1].get("freq") or [0.0]
        out += [f"{setup} : AdaptivePasses"] if len(fa) == 1 else \
            [f"{setup} : AdaptivePasses @ {f / 1e9:.6g}GHz" for f in fa]
    return out


def rcs_solution_list(doc) -> list[str]:
    """Solutions with far fields of an incident wave (monostatic RCS over frequency) and the adaptive passes."""
    out = []
    if not doc.project.path:
        return out
    for s in doc.design.setups:
        out += _rcs_solutions(ResultStore(result_dir(doc, s.name)), s.name)
    return out


def eigen_solution_list(doc) -> list[str]:
    """The solved eigenmode setups ('Setup : LastAdaptive')."""
    if not doc.project.path:
        return []
    return [f"{s.name} : LastAdaptive" for s in doc.design.setups
            if ResultStore(result_dir(doc, s.name)).read_json("eigenmodes.json")]


def eigen_table(doc, solution: str) -> list[dict]:
    """The modes of an eigenmode solution: [{"freq": Hz, "Q": ...}], lowest first."""
    setup = solution.partition(":")[0].strip()
    modes = ResultStore(result_dir(doc, setup)).read_json("eigenmodes.json")
    if not modes:
        raise RuntimeError(f"No eigenmodes for '{setup}': analyze the eigenmode setup first")
    return modes


def report_solution_list(doc, kind: str) -> list[str]:
    """The solutions a report of this kind can show."""
    if kind == EIGEN_KIND:
        return eigen_solution_list(doc)
    if kind in ANTENNA_KINDS:
        return antenna_solution_list(doc)
    if kind in TDR_KINDS:
        return tdr_solution_list(doc)
    if kind in EMISSION_KINDS:
        return emission_solution_list(doc)
    if kind.startswith("Monostatic RCS"):
        return rcs_solution_list(doc)
    if kind in ("Radiation Pattern", "3D Polar Plot"):
        return ff_solution_list(doc)
    return solution_list(doc)


def tdr_solution_list(doc) -> list[str]:
    """The sweeps: one frequency or the adaptive passes have no time response."""
    return [s for s in solution_list(doc) if not s.endswith("LastAdaptive") and "AdaptivePasses" not in s]


def load_tdr(doc, solution: str, reference: str = "", root=None) -> dict:
    """Impedance of every port over the time of the round trip (solver.tdr), for a report. reference: the impedance
    all ports are referred to, such as 50ohm."""
    from ..solver import tdr
    from ..solver.bridge import reference_impedance
    try:
        z = complex(reference_impedance(doc.evaluator(), reference or "50ohm"))
    except Exception:  # noqa: BLE001
        z = 0j
    if z.imag or not z.real > 0:
        raise RuntimeError(f"Reference: '{reference}' is not a real, positive impedance such as 50ohm")
    _, _, data = load_solution(doc, solution, root)
    if data is None or "S" not in data:
        raise RuntimeError("TDR needs S-parameters of a sweep, for example from 0.1GHz to 20GHz in steps of 0.1GHz. "
                           "Add a sweep to the setup and analyze it")
    r = tdr.tdr(data, z.real)
    return {"freq": r["time"] * 1e12, "xaxis": "Time", "tdr": r, "points": len(data["freq"]),
            "stop": float(np.max(data["freq"])), "ports": data.get("ports") or [], "terminals": data.get("terminals")}


def _number_unit(text: str) -> tuple[float | None, str]:
    """'50mm' -> (50.0, 'mm'), '0.1' -> (0.1, ''); (None, '') for an expression."""
    m = re.fullmatch(r"\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*([A-Za-z]*)\s*", str(text))
    return (float(m.group(1)), m.group(2)) if m else (None, "")


def load_rcs(st, label: str, sphere: str, design) -> dict:
    """Monostatic RCS over frequency, or over the adaptive passes ("freq" then holds the pass numbers)."""
    if label.startswith("AdaptivePasses"):
        k = 0
        if "@" in label:
            rows = (st.read_json(RCS_PASSES, {}) or {}).get(sphere) or [{}]
            fa = rows[-1].get("freq") or [0.0]
            target = float(label.split("@")[1].strip().lower().replace("ghz", ""))
            k = min(range(len(fa)), key=lambda i: abs(fa[i] / 1e9 - target))
        d = rcs_pass_series(st, sphere, k)
        if d is None:
            raise RuntimeError(f"No monostatic RCS per pass for '{sphere}' (analyze again with this version)")
        return d
    return monostatic_rcs(st, label or "LastAdaptive", sphere, design)


def load_antenna(doc, solution: str, sphere: str, root=None) -> dict:
    """Antenna parameters of a solution: over frequency, or over the adaptive passes (root: the folder of a
    parametric variation)."""
    from ..solver.results import _safe
    setup, _, sol = [x.strip() for x in solution.partition(":")]
    st = ResultStore(result_dir(doc, setup) if root is None else root / _safe(setup))
    if not sphere:
        raise RuntimeError("Add a far field setup (Radiation > Insert Far Field Setup).")
    if sol.startswith("AdaptivePasses"):
        k = 0
        if "@" in sol:
            rows = (st.read_json(ANTENNA_PASSES, {}) or {}).get(sphere) or [{}]
            fa = rows[-1].get("freq") or [0.0]
            target = float(sol.split("@")[1].strip().lower().replace("ghz", ""))
            k = min(range(len(fa)), key=lambda i: abs(fa[i] / 1e9 - target))
        res = antenna_pass_series(st, sphere, k)
        if res is None:
            raise RuntimeError(f"No antenna parameters per pass for '{sphere}' (analyze again with this version)")
        x, vals = res
        return {"freq": x, "xaxis": "Pass", "solved": x, "antenna": vals}
    f, vals = antenna_series(st, doc.design, sphere, sol, doc.evaluator())
    return {"freq": f, "solved": f, "antenna": vals}


_emissions: dict = {}             # the last emissions computed: a new marker must not take seconds


def load_emission(doc, solution: str, name: str, table: bool = False, angle: tuple | None = None, raw: bool = False) -> dict:
    """The emission of a sweep at the place of an emission setup (table: only the highest peaks). angle: over the angle of the
    turntable instead, at (a frequency in Hz or None for the peak closest to the limit, an antenna height in m or None for all). raw: the result of
    solver.emission itself."""
    from ..model import signals as SG
    from ..solver import emission as EM, farfield_post
    setup, _, sol = [x.strip() for x in solution.partition(":")]
    es = next((e for e in doc.design.emissions if e.name == name), None)
    if es is None:
        raise RuntimeError("Insert an emission setup first (Radiation > Insert Emission Setup)")
    if not doc.project.path or not sol:
        raise RuntimeError("Analyze a sweep with 'Save far fields (all frequencies)' first, for example from 30 MHz to 1 GHz")
    st = ResultStore(result_dir(doc, setup))
    key = [str(st.folder), sol, json.dumps([es.props, SG.get(doc.design), doc.design.variables, doc.project.variables], sort_keys=True)]
    for n in (f"huygens_{sol}.npz", f"sparams_{sol}.npz"):
        p = st.folder / n
        key.append((p.stat().st_mtime_ns, p.stat().st_size) if p.exists() else None)
    key = tuple(key)
    if key not in _emissions:
        ev = doc.evaluator()
        r = farfield_post.RUN(f"Computing the emission '{name}'", lambda prog: EM.emission(st, doc.design, ev, sol, es.props, prog))
        _emissions[key] = r
        while len(_emissions) > 1 and (len(_emissions) > 8 or sum(x["bytes"] for x in _emissions.values()) > 5e8):
            _emissions.pop(next(iter(_emissions)))
    r = _emissions[key]
    if raw:
        return r
    if angle is not None:
        a = r["over_azimuth"](angle[0] or EM.worst(r, 1)[0]["freq"], angle[1])
        return {"freq": a["Azimuth"], "xaxis": "Variable", "xlabel": "Azimuth [deg]", "xunit": "deg", "emission": r, "setup": es, "angle": a,
                "antenna": {q: v for q, v in a.items() if q in EMISSION_QUANTITIES or q.startswith("Emission_")}}
    if table:                               # the peaks of the test site, then those that only another angle shows
        peaks = EM.worst(r)
        peaks += [w for w in EM.worst(r, every=True) if all(abs(np.log(w["freq"] / x["freq"])) > np.log(1.1) for x in peaks)]
        rows = [int(np.argmin(abs(r["freq"] - w["freq"]))) for w in peaks]
    else:
        rows = slice(None)
    own = [EM.group_quantity(n) for n in r["groups"]]
    q = {q: r[q][rows] for q in (*EMISSION_QUANTITIES, *own)}
    if table:
        shares = [r["shares"](k) for k in rows]
        q.update({EM.group_quantity(n, "Share"): np.array([s[n] for s in shares]) for n in r["groups"]})
        q = {k: np.round(v, 1) for k, v in q.items()}               # more digits say nothing here
    return {"freq": r["freq"][rows], "antenna": q, "emission": r, "setup": es}


FAMILY_KINDS = ("Rectangular", "Smith Chart", "Data Table", "Antenna Parameters", "Antenna Parameters Table",
                "Radiation Pattern", "3D Polar Plot", "Monostatic RCS", "Monostatic RCS Table") + TDR_KINDS
RANGE_KINDS = ("Rectangular", "Data Table")          # show a tolerance setup as nominal curve and range
SAMPLE = "  sample "                                 # legend suffix of a Monte Carlo sample, with its number
FAMILY_RANGE, FAMILY_ALL = "Nominal and range", "All curves"
FF_KINDS = ("Radiation Pattern", "3D Polar Plot")
# complex quantities: a plot needs a function (mag, dB, re, im, ...), a bare one would silently be its magnitude
COMPLEX_CATEGORIES = ("S Parameter", "Y Parameter", "Z Parameter", "Port Zo", "Gamma", "Effective Index")
_BARE_COMPLEX = re.compile(r"^(?:S|Y|Z|Zo|Zwave|Gamma|Neff)\([^()]+\)$")


def explicit_magnitude(trace: str) -> str:
    """'S(1,1)' -> 'mag(S(1,1))' (also with ' @ solution'): a complex quantity without a function was drawn as
    its magnitude; the name now says so in the legend and the exported header. Other traces stay as they are."""
    expr, sol = split_trace(trace)
    if not _BARE_COMPLEX.match(expr):
        return trace
    return f"mag({expr})" + (f" @ {sol}" if sol else "")


XVAR_POINTS = 101                 # points of a plot against a design variable (tuning model)
XVAR_POINTS_FF = 41               # ... of antenna parameters (a far field per point)


def family_solution_list(doc, name: str, kind: str = "Rectangular") -> list[str]:
    """Solutions of the solved variations of a parametric setup (those a report of this kind can show)."""
    from ..solver.parametric import solved_variations
    from ..solver.results import _safe
    out = []
    for s in doc.design.setups:
        for _, folder in solved_variations(doc.project.path, doc.design_name, name):
            st = ResultStore(folder / _safe(s.name))
            if kind in ANTENNA_KINDS:
                sols = _antenna_solutions(st, s.name)
            elif kind.startswith("Monostatic RCS"):
                sols = _rcs_solutions(st, s.name)
            elif kind in FF_KINDS:
                sols = _ff_solutions(st, s.name)
            elif kind in TDR_KINDS:
                sols = [f"{s.name} : {x}" for x in st.solutions() if x != "LastAdaptive"]
            else:
                sols = [f"{s.name} : {x}" for x in st.solutions()]
                sols += [f"{s.name} : {x}" for x in adaptive_pass_solutions(st)] if sols else []
                sols += [f"{s.name} : {x}" for x in SR.static_solutions(st)]
            if sols:
                out += sols
                break
    return out


def load_solution(doc, solution: str, root=None) -> tuple[ResultStore, str, dict | None]:
    """Solution data of the nominal design, or of a parametric variation (root: its folder)."""
    from ..solver.results import _safe
    setup, _, sol = [x.strip() for x in solution.partition(":")]
    st = ResultStore(result_dir(doc, setup) if root is None else root / _safe(setup))
    if SR.is_static_result(st):         # electrostatic / DC conduction: C, Q, G, R, I, V, Energy, Power
        return st, sol, with_pairs(SR.static_data(st, sol), doc.design)
    if sol.startswith("AdaptivePasses"):
        return st, sol, with_pairs(adaptive_pass_data(st, sol), doc.design)
    return st, sol, with_pairs(st.sparams(sol), doc.design)


WAVELENGTH, FREQUENCY = "@wavelength", "@frequency"      # X axis of a report over frequency, for light


class FreqAxis:
    """Frequencies (Hz) on the x axis of a report: in GHz; of light (from 10 THz) in THz, or as wavelengths in vacuum."""

    def __init__(self, f, wavelength: bool = False):
        light = np.size(f) > 0 and float(np.max(f)) >= OPTICAL_HZ
        self.unit = ("nm" if wavelength else "THz") if light else "GHz"
        self.label = "Wavelength [nm]" if self.unit == "nm" else f"Freq [{self.unit}]"

    def x(self, f):
        if self.unit == "nm":
            return np.round(C0 / f * 1e9, 9)            # 1550, not 1550.0000000000002
        return f / (1e12 if self.unit == "THz" else 1e9)

    def hz(self, x):
        return C0 / x * 1e9 if self.unit == "nm" else x * (1e12 if self.unit == "THz" else 1e9)


def x_axis(data: dict, wavelength: bool = False) -> tuple[np.ndarray, str, str]:
    """(x values for plotting, axis label, unit) of solution data; over the wavelength they fall."""
    if data.get("xaxis") == "Pass":
        return data["freq"], "Pass", ""
    if data.get("xaxis") == "Variable":
        return data["freq"], data["xlabel"], data["xunit"]
    if data.get("xaxis") == "Time":
        return data["freq"], "Round-trip time [ps]", "ps"
    if "emission" in data:                  # as test reports show it
        return data["freq"] / 1e6, "Freq [MHz]", "MHz"
    if "static" in data:                    # a static solution: one value, no frequency
        return data["freq"], "DC", ""
    axis = FreqAxis(data["freq"], wavelength)
    return axis.x(data["freq"]), axis.label, axis.unit


def rising(x, *ys) -> tuple:
    """x and the values y over it from left to right: wavelengths fall where the frequencies of the data rise."""
    return (x, *ys) if len(x) < 2 or x[0] <= x[-1] else (x[::-1], *(y[::-1] for y in ys))


def hide_no_field(ax, ys: list) -> None:
    """Automatic scale of a pattern with directions without any field (-300 dB, below the infinite ground plane of a
    planar design): from 60 dB under the peak or the smallest other value, not from -300 dB."""
    y = np.concatenate([np.asarray(v, float).ravel() for v in ys]) if ys else np.zeros(0)
    y = y[np.isfinite(y)]
    if not len(y) or y.min() > y.max() - 200:
        return
    hi = y.max()
    lo = max(y[y > hi - 200].min(), hi - 60)
    ax.set_ylim(10 * np.floor(lo / 10), 10 * np.floor(hi / 10) + 10)


def flat_ylim(ax, ys: list, rel: float = 1e-9) -> None:
    """y range of curves that are constant up to rounding (the Zo of a TEM port over a sweep): +-1 % around
    the value, not an autoscale onto the last digits that draws the rounding noise as a random curve."""
    v = np.concatenate([np.ravel(np.asarray(y, float)) for y in ys]) if ys else np.zeros(0)
    v = v[np.isfinite(v)]
    if not len(v):
        return
    lo, hi = float(v.min()), float(v.max())
    mid = 0.5 * (lo + hi)
    if hi - lo > rel * max(abs(lo), abs(hi)):
        return
    half = 0.01 * abs(mid) or 1.0
    ax.set_ylim(mid - half, mid + half)
    fmt = ax.yaxis.get_major_formatter()
    if hasattr(fmt, "set_useOffset"):
        fmt.set_useOffset(False)


def apply_func(func: str, v: np.ndarray) -> np.ndarray:
    if func == "dB":
        return 20 * np.log10(np.maximum(np.abs(v), 1e-300))
    if func == "dB10":
        return 10 * np.log10(np.maximum(np.abs(v), 1e-300))
    if func == "mag":
        return np.abs(v)
    if func == "ang_deg":
        return np.degrees(np.angle(v))
    if func == "ang_rad":
        return np.angle(v)
    if func == "re":
        return np.real(v)
    if func == "im":
        return np.imag(v)
    return np.real(v)


_TRACE = re.compile(r"^\s*(?:(\w+)\()?\s*([SYZ])\((\d+),(\d+)\)\s*\)?\s*$")


def peaks(y: np.ndarray, minimum: bool = False) -> np.ndarray:
    yy = -y if minimum else y
    i = np.where((yy[1:-1] >= yy[:-2]) & (yy[1:-1] > yy[2:]))[0] + 1
    return i


def bandwidth(x: np.ndarray, y: np.ndarray, level: float) -> tuple[float, float, float] | None:
    """Band around the minimum of y where y <= level (e.g. dB(S(1,1)) <= -10): (low, high, centre)."""
    k = int(np.argmin(y))
    if y[k] > level:
        return None
    lo = k
    while lo > 0 and y[lo - 1] <= level:
        lo -= 1
    hi = k
    while hi < len(y) - 1 and y[hi + 1] <= level:
        hi += 1

    def cross(a, b):
        if y[b] == y[a]:
            return x[a]
        return x[a] + (level - y[a]) * (x[b] - x[a]) / (y[b] - y[a])
    xl = cross(lo - 1, lo) if lo > 0 else x[0]
    xh = cross(hi, hi + 1) if hi < len(y) - 1 else x[-1]
    return float(xl), float(xh), float(x[k])


def _signed_deg(x: float, _pos=None) -> str:
    """Polar tick label of an angle x (rad) on -180..180 deg."""
    d = round((float(np.degrees(x)) + 180) % 360 - 180, 6)
    return "\u00b1180\u00b0" if abs(d) == 180 else f"{d:g}\u00b0"


def beamwidth(x: np.ndarray, y: np.ndarray, rel: float) -> dict | None:
    """Main lobe of a pattern cut y(x) (x in deg): the angles where y falls rel dB (e.g. -3) below the
    maximum, the width between them and the side lobe level (highest other peak relative to the maximum).
    A cut over the full circle wraps around."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = np.isfinite(y)
    x, y = x[ok], y[ok]
    if len(y) < 3:
        return None
    circ = x[-1] - x[0] >= 360 - 1e-6
    if circ:                                    # the last point repeats the first one: unroll three turns
        x, y = x[:-1], y[:-1]
        n = len(y)
        x, y, k = np.r_[x - 360, x, x + 360], np.tile(y, 3), int(np.argmax(y)) + n
    else:
        n, k = len(y), int(np.argmax(y))
    level = y[k] + rel

    def edge(step: int) -> tuple[float, bool, int]:
        """(angle where the lobe falls to level, found, last index of the lobe down to its first minimum)."""
        i, found, lobe = k, None, None
        for _ in range(n - 1):
            j = i + step
            if not 0 <= j < len(y):
                break
            if found is None and y[j] < level:
                found = x[i] + (level - y[i]) * (x[j] - x[i]) / (y[j] - y[i])
            if lobe is None and y[j] > y[i]:
                lobe = i
            if found is not None and lobe is not None:
                break
            i = j
        return (x[i] if found is None else found), found is not None, (i if lobe is None else lobe)

    lo, ok_lo, l0 = edge(-1)
    hi, ok_hi, l1 = edge(1)
    wrap = (lambda v: (v + 180) % 360 - 180) if circ and x[n] < 0 <= x[2 * n - 1] else \
        (lambda v: v % 360) if circ else (lambda v: v)
    out = {"lo": float(wrap(lo)), "hi": float(wrap(hi)), "width": float(hi - lo), "max_at": float(wrap(x[k])),
           "max": float(y[k]), "open": not (ok_lo and ok_hi)}
    # side lobes: the highest peak outside the main lobe (between its first minima)
    rng = range(k - n + 1, k + n) if circ else range(n)
    side = [i for i in rng if 0 < i < len(y) - 1 and not l0 <= i <= l1 and y[i] >= y[i - 1] and y[i] > y[i + 1]]
    if side:
        j = max(side, key=lambda i: y[i])
        out["sll"], out["sll_at"] = float(y[j] - y[k]), float(wrap(x[j]))
    return out


def _templates() -> dict:
    try:
        return json.loads(QSettings("Hertzon", "Hertzon").value("report_templates", "{}") or "{}")
    except (ValueError, TypeError):
        return {}


# ----------------------------------------------------------------------------------------------
# far field
# ----------------------------------------------------------------------------------------------
RCS_QUANTITIES = ["MonostaticRCSTotal", "MonostaticRCSTheta", "MonostaticRCSPhi"]


def near_field_line(doc, solution: str, p1, p2, n: int, freq_index: int = 0, port: int = 1) -> dict:
    """near field line: E and H sampled from the stored solution along p1 -> p2."""
    import pyvista as pv
    from . import fields as F
    st, sol = F.store_for(doc, solution)
    grid, f = F.load_grid(st, sol)
    P = np.linspace(np.asarray(p1, float), np.asarray(p2, float), max(2, int(n)))
    work = grid.copy(deep=False)
    out = {"distance": np.linalg.norm(P - P[0], axis=1)}
    for w in ("E", "H"):
        key = f"{w}_{freq_index}_{port}"
        if key not in f:
            continue
        # the excitation as set in Edit Sources (port powers and phases, plane wave total/scattered),
        # like the field overlays, so that the phase of the line plot is the phase of the overlay
        v = np.asarray(F.source_vector(doc, st, f, grid, w, freq_index, port, solution), np.complex128)
        work.point_data["re"] = np.real(v)
        work.point_data["im"] = np.imag(v)
        smp = pv.PolyData(P).sample(work)
        valid = np.asarray(smp.point_data.get("vtkValidPointMask", np.ones(len(P))), bool)
        c = smp.point_data["re"] + 1j * smp.point_data["im"]
        c[~valid] = np.nan
        out[f"{w}_X"], out[f"{w}_Y"], out[f"{w}_Z"] = c[:, 0], c[:, 1], c[:, 2]
        out[f"ComplexMag_{w}"] = np.sqrt((np.abs(c) ** 2).sum(axis=1))
    return out


def near_quantity(nf: dict, name: str, phase_deg: float = 0.0):
    """The values of a Near Field Line quantity (old names such as NearETotal accepted), None when the line
    has none. Mag_E is |Re(E e^(jφ))|, the length of the real field vector at the phase φ, as in the field
    plots."""
    name = nf_name(name)
    if name in nf:
        return nf[name]
    if name in ("Mag_E", "Mag_H") and f"{name[-1]}_X" in nf:
        c = np.stack([nf[f"{name[-1]}_{a}"] for a in "XYZ"], axis=1)
        return np.linalg.norm(np.real(c * np.exp(1j * np.radians(phase_deg))), axis=1)
    return None


def near_values(nf: dict, func: str, name: str, phase_deg: float = 0.0) -> np.ndarray:
    """Values of a Near Field Line trace func(name), with the names of the field plots.

    Mag_E: |Re(E e^(jφ))|, the instantaneous length of the field vector at the phase φ.
    ComplexMag_E: sqrt(|Ex|^2+|Ey|^2+|Ez|^2), does not depend on φ; the peak of Mag_E over a period for
    linear polarisation (circular: sqrt(2) times the peak).
    E_X, E_Y, E_Z: the complex components; re, im of X e^(jφ), re is the instantaneous value at φ; mag and
    ang_deg do not depend on φ. Mag_E and ComplexMag_E are magnitudes: mag and dB only."""
    meta = quantity_meta(name)
    if meta.is_magnitude and func not in MAGNITUDE_FUNCS:
        raise ValueError(f"{func}({name}): {name} is a magnitude, only {', '.join(MAGNITUDE_FUNCS)}")
    v = near_quantity(nf, name, phase_deg)
    if v is None:
        raise KeyError(name)
    if meta.is_magnitude:
        meta = QuantityMeta(is_magnitude=True)        # Mag_E is already taken at φ
    return phasor_value(func, v, phase_deg, meta)


def near_phase_traces(traces: list[str]) -> list[str]:
    """The traces of a Near Field Line report whose quantity has a phase reference (the phase slider
    acts on their re and im)."""
    out = []
    for tr in traces:
        m = re.match(r"(\w+)\((\w+)\)", tr)
        if m and quantity_meta(m.group(2)).has_phase_reference:
            out.append(tr)
    return out


def near_phase_dependent(traces: list[str]) -> bool:
    """Whether a trace of a Near Field Line report changes with the phase φ: re or im of a field component,
    or Mag_E / Mag_H (the instantaneous magnitude)."""
    return any(tr.startswith(("re(", "im(")) or quantity_meta(re.match(r"\w+\((\w+)\)", tr).group(1)).is_magnitude
               for tr in near_phase_traces(traces))


def skin_depth_fit(x: np.ndarray, y: np.ndarray, x0: float | None = None, x1: float | None = None) -> dict:
    """Exponential fit y = A exp(-|x - xs|/delta) of the decay in x0..x1 (the whole curve by default).

    The decay starts at the maximum of the range and runs to the side where the curve falls further, down
    to 60 dB below the maximum (the numerical floor is not fitted). Returns delta (the 1/e distance, in
    the units of x), the fitted range, the fitted curve and R^2 of the fit of ln y."""
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    lo = -np.inf if x0 is None else min(x0, x1)
    hi = np.inf if x1 is None else max(x0, x1)
    idx = np.where(np.isfinite(y) & (y > 0) & (x >= lo) & (x <= hi))[0]
    if len(idx) < 5:
        raise ValueError("Too few positive points in the range for a fit")
    i0 = idx[np.argmax(y[idx])]
    ymax = y[i0]
    floor = ymax * 1e-3
    best = None
    for side in (idx[idx >= i0], idx[idx <= i0][::-1]):
        if len(side) < 5:
            continue
        below = np.where(y[side] < floor)[0]
        seg = side[:below[0]] if len(below) else side
        if len(seg) < 5:
            seg = side[:5]
        drop = np.log(ymax / y[seg[-1]])
        if best is None or drop > best[0]:
            best = (drop, np.sort(seg))
    if best is None or best[0] <= 0:
        raise ValueError("The curve does not decay in the range")
    seg = best[1]
    xs, ly = x[seg], np.log(y[seg])
    k, b = np.polyfit(xs, ly, 1)
    if k == 0 or best[0] < 0.2:
        raise ValueError("The curve does not decay in the range")
    fit = k * xs + b
    ss = float(((ly - ly.mean()) ** 2).sum())
    r2 = 1.0 - float(((ly - fit) ** 2).sum()) / ss if ss > 0 else 1.0
    start = xs[0] if k < 0 else xs[-1]
    return {"delta": 1.0 / abs(k), "x": xs, "y": np.exp(fit), "start": float(start), "drop": float(best[0]),
            "A": float(np.exp(k * start + b)), "r2": r2, "sign": -1.0 if k < 0 else 1.0}


def ff_db(func: str, name: str, v: np.ndarray) -> np.ndarray:
    """dB of a far field quantity: 10 log10 for power-like (gain, directivity), 20 log10 for fields."""
    if func in ("dB10", "dBsm") or (func == "dB" and not name.startswith("rE") and name != "AxialRatioValue"):
        return 10 * np.log10(np.maximum(v, 1e-30))
    if func == "dB":
        return 20 * np.log10(np.maximum(v, 1e-30))
    return v


# ----------------------------------------------------------------------------------------------
# widgets
# ----------------------------------------------------------------------------------------------
class _PlotToolbar(NavigationToolbar2QT):
    """matplotlib's toolbar with Hertzon's Save Plot dialog behind its save button."""

    def __init__(self, canvas, parent, report_window):
        super().__init__(canvas, parent)
        self._report_window = report_window

    def save_figure(self, *args):
        self._report_window.save_plot()


class ReportWindow(QWidget):
    """One report (tab in the main area) with a trace editor on the left."""

    changed = Signal()
    plotAt = Signal(str, str, float)        # emission report: "pattern" or "solve", solution, frequency in Hz

    def __init__(self, doc, report: Report, parent=None):
        super().__init__(parent)
        self.doc = doc
        self.report = report
        if report.kind not in ("Smith Chart", "Radiation Pattern", "3D Polar Plot", "Near Field Line", EIGEN_KIND) \
                + ANTENNA_KINDS + EMISSION_KINDS + TDR_KINDS and not report.kind.startswith("Monostatic RCS"):
            report.traces[:] = [explicit_magnitude(t) for t in report.traces]
        self._hidden: frozenset = frozenset()     # parts left out while a picture is saved
        self._has_solved = False
        self._red = False                         # the light red area of a ringing is drawn
        self.markers: list[float] = [float(x) for x in report.props.get("markers", "").split(",") if x.strip()]
        self._migrated: list[str] = []          # removed functions of an old report changed on loading
        lay = QHBoxLayout(self)
        split = QSplitter()
        lay.addWidget(split)
        left = QWidget()
        ll = QVBoxLayout(left)
        form = QFormLayout()
        self.sol = QComboBox()
        self.sol.addItems(solution_list(doc) or [report.solution])
        self.sol.setCurrentText(report.solution)
        self.sol.currentTextChanged.connect(self._sol_changed)
        form.addRow("Solution:", self.sol)
        self.families = None
        self._fam_row = None
        if report.kind in FAMILY_KINDS:
            # Families: one curve per variation of a parametric setup. The row is there for every report of these
            # kinds, hidden while the design has no parametric setup: one added later shows up (#701)
            self._fam_row = QWidget()
            fr = QHBoxLayout(self._fam_row)
            fr.setContentsMargins(0, 0, 0, 0)
            self.families = QComboBox()
            self.families.addItems(["Nominal"] + [ps.name for ps in doc.design.parametrics])
            fam = report.props.get("families", "")
            self.families.setCurrentText(fam if fam in [ps.name for ps in doc.design.parametrics] else "Nominal")
            self.families.currentTextChanged.connect(self._families_changed)
            fv = QPushButton("Values...")
            fv.setToolTip("Choose the variable values shown (Families tab)")
            fv.clicked.connect(self.family_values)
            fr.addWidget(self.families, 1)
            fr.addWidget(fv)
            form.addRow("Families:", self._fam_row)
            form.setRowVisible(self._fam_row, bool(doc.design.parametrics))
            self._fam_values = fv
            if report.kind in RANGE_KINDS:
                self.fam_show = QComboBox()
                self.fam_show.addItems([FAMILY_RANGE, FAMILY_ALL])
                self.fam_show.setCurrentText(report.props.get("family_show", FAMILY_RANGE))
                self.fam_show.setToolTip("Of a tolerance setup: the nominal design with the lowest and the highest value of all "
                                         "analyses (Monte Carlo: also the median and the range from 5 to 95 % of the samples), "
                                         "or one curve per analysis")
                self.fam_show.currentTextChanged.connect(self._fam_show_changed)
                form.addRow("Show:", self.fam_show)
                self._form = form
                self._show_family_row()
            if self._family():
                self._fill_solutions()
        self.goals = None
        if report.kind == "Rectangular" and (doc.design.optimizations or report.props.get("goals")):
            self.goals = QComboBox()
            self.goals.addItems(["None"] + [o.name for o in doc.design.optimizations])
            self.goals.setCurrentText(report.props.get("goals", "") or "None")
            self.goals.setToolTip("Draw the goals of an optimization on the traces shown as limit lines")
            self.goals.currentTextChanged.connect(self._goals_changed)
            form.addRow("Goals:", self.goals)
        self.cat = QComboBox()
        self.qty = QComboBox()
        self.func = QComboBox()
        if report.kind in ("Radiation Pattern", "3D Polar Plot"):
            self.sol.blockSignals(True)
            self.sol.clear()
            self.sol.addItems(ff_solution_list(doc) or [report.solution])
            self.sol.setCurrentText(report.solution)
            self.sol.blockSignals(False)
            # a sweep with fields has a far field at every frequency: pick one (Families > Freq)
            self.ff_freq = QComboBox()
            self.ff_freq.currentIndexChanged.connect(self._ff_freq_changed)
            form.addRow("Frequency:", self.ff_freq)
            cats = ff_categories(doc.design)
            self.cat.addItems(cats)
            cur = ff_trace(report.traces[0])[1] if report.traces else ""
            start = next((c for c in cats if cur in FF_CATEGORIES[c][0]), cats[0])
            self.cat.setCurrentText(start)
            self._ff_cat(start)
            self.cat.currentTextChanged.connect(self._ff_cat)
            self.cut = QComboBox()
            self.cut.addItems(["Phi", "Theta"])
            self.cut.setCurrentText(report.props.get("cut", "Phi"))
            self.cut_val = QLineEdit(report.props.get("cut_value", "0"))
            self.cut.currentTextChanged.connect(lambda *_: self._save_props())
            self.cut_val.editingFinished.connect(self._save_props)
            self.ff_var = None
            if report.kind == "3D Polar Plot" and self.families is not None:
                # Families: the 3D pattern of one variation at a time
                self.ff_var = QComboBox()
                self.ff_var.setToolTip("Variation of the parametric setup shown (Families)")
                self.ff_var.currentTextChanged.connect(self._ff_var_changed)
                form.addRow("Variation:", self.ff_var)
                form.setRowVisible(self.ff_var, bool(self._family()))
            if self._family():
                self._fill_solutions()
            if report.kind == "Radiation Pattern":   # the 2D cut; the 3D polar plot shows the whole sphere
                form.addRow("Constant:", self.cut)
                form.addRow("Value (deg):", self.cut_val)
                self.ff_plot = QComboBox()
                self.ff_plot.addItems(["Polar", "Rectangular"])
                self.ff_plot.setCurrentText(report.props.get("plot", "Polar"))
                self.ff_plot.setToolTip("Rectangular: the cut over the angle, with markers")
                self.ff_plot.currentTextChanged.connect(lambda *_: self._save_props())
                form.addRow("Plot:", self.ff_plot)
        elif report.kind.startswith("Monostatic RCS"):
            self.sol.blockSignals(True)
            self.sol.clear()
            self.sol.addItems(rcs_solution_list(doc) or [report.solution])
            self.sol.setCurrentText(report.solution)
            self.sol.blockSignals(False)
            self.cat.addItems(["Monostatic RCS"])
            self.qty.addItems(RCS_QUANTITIES)
            self.func.addItems(["dBsm", "m^2"])
            if self._family():
                self._fill_solutions()
        elif report.kind in ANTENNA_KINDS:
            self.sol.blockSignals(True)
            self.sol.clear()
            self.sol.addItems(antenna_solution_list(doc) or [report.solution])
            self.sol.setCurrentText(report.solution)
            self.sol.blockSignals(False)
            self.cat.addItems(["Antenna Parameters"])
            self.qty.addItems(ANTENNA_QUANTITIES)
            self.func.addItems(["dB", "<none>"])
            self.sphere = QComboBox()
            self.sphere.addItems([sp.name for sp in doc.design.spheres])
            if report.props.get("sphere"):
                self.sphere.setCurrentText(report.props["sphere"])
            self.sphere.currentTextChanged.connect(self._sphere_changed)
            form.addRow("Far field setup:", self.sphere)
            if self._family():
                self._fill_solutions()
        elif report.kind in EMISSION_KINDS:
            self.sol.blockSignals(True)
            self.sol.clear()
            self.sol.addItems(emission_solution_list(doc) or [report.solution])
            self.sol.setCurrentText(report.solution)
            self.sol.blockSignals(False)
            self.cat.addItems(["Emission"])
            from . import emission_view as EV
            self.qty.addItems([*(("Emission", "EmissionFullTurn", "Limit") if report.kind == "Emission Pattern" else EMISSION_QUANTITIES),
                               *EV.quantities(doc.design, report.kind)])
            self.func.addItems(["<none>"])
            self.emission = QComboBox()
            self.emission.addItems([e.name for e in doc.design.emissions])
            if report.props.get("emission"):
                self.emission.setCurrentText(report.props["emission"])
            self.emission.currentTextChanged.connect(lambda t: self._set_prop("emission", t))
            form.addRow("Emission setup:", self.emission)
            if report.kind == "Emission Pattern":
                for k, name, items in (("cut", "Cut:", EV.CUTS), ("scale", "Scale:", EV.SCALES)):
                    w = QComboBox()
                    w.addItems(items)
                    w.setCurrentText(report.props.get(k, items[0]))
                    w.currentTextChanged.connect(lambda t, k=k: self._set_prop(k, t))
                    form.addRow(name, w)
            if report.kind in ("Emission Angle", "Emission Pattern"):
                self.at_freq = QLineEdit(report.props.get("freq", ""))
                self.at_freq.setPlaceholderText("closest to the limit")
                self.at_freq.setToolTip("Frequency such as 147.6MHz; the next harmonic of the signals is taken")
                self.at_height = QLineEdit(report.props.get("height", ""))
                self.at_height.setPlaceholderText("highest of all heights")
                self.at_height.setToolTip("Antenna height such as 1.5m; the next height of the emission setup is taken")
                for w, k, name in ((self.at_freq, "freq", "Frequency:"), (self.at_height, "height", "Antenna height:"))[
                        :1 if report.kind == "Emission Pattern" else 2]:
                    w.editingFinished.connect(lambda w=w, k=k: w.text().strip() == self.report.props.get(k, "")
                                              or self._set_prop(k, w.text().strip()))
                    form.addRow(name, w)
        elif report.kind in TDR_KINDS:
            self.sol.blockSignals(True)
            self.sol.clear()
            self.sol.addItems(tdr_solution_list(doc) or [report.solution])
            self.sol.setCurrentText(report.solution)
            self.sol.blockSignals(False)
            self.cat.addItems(["TDR Impedance"])
            self.func.addItems(["<none>"])
            self.zref = QLineEdit(report.props.get("reference", ""))
            self.zref.setPlaceholderText("50ohm")
            self.zref.setToolTip("All ports are referred to this real impedance first, whatever the S-parameters refer to. "
                                 "The trace starts at it, and the other ports are terminated in it")
            self.zref.editingFinished.connect(lambda: self.zref.text().strip() == self.report.props.get("reference", "")
                                              or self._set_prop("reference", self.zref.text().strip()))
            form.addRow("Reference:", self.zref)
            if self._family():
                self._fill_solutions()
        elif report.kind == EIGEN_KIND:
            self.sol.blockSignals(True)
            self.sol.clear()
            self.sol.addItems(eigen_solution_list(doc) or [report.solution])
            self.sol.setCurrentText(report.solution)
            self.sol.blockSignals(False)
            self.cat.addItems(["Eigenmode Parameters"])
            self.qty.addItems(EIGEN_QUANTITIES)
            self.func.addItems(["<none>"])
        elif report.kind == "Near Field Line":
            self.cat.addItems(["Near Fields"])
            # old reports: envelope -> mag, inst -> re (when loaded, or set through the MCP tools)
            for w in getattr(report, "migration_warnings", []) + migrate_near_report(report):
                self._migrated.append(w)
            report.migration_warnings = []
            self.qty.addItems(NF_QUANTITIES)
            # the names of the field plots (Plot Fields), with the same meaning
            qtips = {"Mag": "|Re({w} e^(jφ))|: the length of the field vector at the phase φ of the slider "
                            "(instantaneous), as Mag_{w} of the field plots",
                     "ComplexMag": "sqrt(|{w}x|²+|{w}y|²+|{w}z|²), independent of the phase, as ComplexMag_{w} of "
                                   "the field plots; the peak of Mag_{w} over a period for linear polarisation",
                     "comp": "Complex {a} component of {w}; re/im at the phase φ of the slider"}
            for i, q in enumerate(NF_QUANTITIES):
                head, _, tail = q.partition("_")
                tip = qtips[head] if head in qtips else qtips["comp"]
                w, a = (tail, "") if head in qtips else (head, tail.lower())
                self.qty.setItemData(i, tip.format(w=w, a=a), Qt.ToolTipRole)
            self._nf_fill_funcs()
            self.qty.currentTextChanged.connect(self._nf_qty_changed)
            self.nf = {}
            for key, label, default in (("start", "Start (x,y,z):", "0,0,0"), ("end", "End (x,y,z):", "10,0,0"),
                                        ("points", "Points:", "101")):
                e = QLineEdit(report.props.get(key, default))
                e.editingFinished.connect(self._save_nf)
                form.addRow(label, e)
                self.nf[key] = e
            # phase φ of re/im of the field components (re is the instantaneous value): slider, value and a
            # phase animation; shown only while a quantity with a phase reference is in the report
            self.nf_phase_row = QWidget()
            ph = QHBoxLayout(self.nf_phase_row)
            ph.setContentsMargins(0, 0, 0, 0)
            self.nf_phase = QSlider(Qt.Horizontal)
            self.nf_phase.setRange(0, 360)
            self.nf_phase_val = QDoubleSpinBox()
            self.nf_phase_val.setRange(0, 360)
            self.nf_phase_val.setDecimals(1)
            self.nf_phase_val.setSuffix(" deg")
            self.nf_phase_val.setWrapping(True)
            ph0 = float(report.props.get("phase", "0") or 0) % 360
            self.nf_phase.setValue(round(ph0))
            self.nf_phase_val.setValue(ph0)
            self.nf_phase.valueChanged.connect(lambda v: self.nf_phase_val.setValue(float(v)))
            self.nf_phase_val.valueChanged.connect(self._nf_phase_changed)
            self.nf_play = QToolButton()
            self.nf_play.setText("▶")
            self.nf_play.setCheckable(True)
            self.nf_play.setToolTip("Animate the phase (re and im of the field components)")
            self.nf_play.toggled.connect(self._nf_animate)
            self._nf_timer = QTimer(self)
            self._nf_timer.setInterval(60)
            self._nf_timer.timeout.connect(lambda: self.nf_phase_val.setValue((self.nf_phase_val.value() + 5) % 360))
            ph.addWidget(self.nf_phase, 1)
            ph.addWidget(self.nf_phase_val)
            ph.addWidget(self.nf_play)
            for w in (self.nf_phase, self.nf_phase_val):
                w.setToolTip("Phase φ of re(E e^(jφ)) (the instantaneous value) and im(E e^(jφ)) of the field "
                             "components; mag and ang do not depend on it")
            self.nf_phase_label = QLabel("Phase:")
            form.addRow(self.nf_phase_label, self.nf_phase_row)
        elif is_fields_report(doc, report):
            # Fields report: the equations computed from the fields, over the frequencies with saved fields
            from .fields import field_solutions
            sols = field_solutions(doc)
            if sols:
                self.sol.blockSignals(True)
                self.sol.clear()
                self.sol.addItems(sols)
                self.sol.setCurrentText(report.solution if report.solution in sols else sols[0])
                self.sol.blockSignals(False)
                report.solution = self.sol.currentText()
            self.cat.addItem("Equations")
            self.func.addItems(FUNCS + ["<none>"])
        elif _static_design(doc):
            # electrostatic / DC conduction: terminal matrices, charges or currents, energy or power, potentials
            from ..model import schema
            self.cat.addItems(list(SR.DC_CATEGORIES if schema.is_dc(doc.design) else SR.MS_CATEGORIES
                                   if schema.is_magnetostatic(doc.design) else SR.ES_CATEGORIES))
            self.func.addItems(["<none>", "mag"])
            self.cat.currentTextChanged.connect(self._fill_qty)
        else:
            self.cat.addItems(CATEGORIES)
            if report.kind in ("Rectangular", "Data Table"):
                self.cat.addItem("Equations")       # equations of S parameters (Fields Calculator)
                from .calc_bridge import field_names_in
                if report.traces and field_names_in(doc.design, report.traces[0]):
                    self.cat.setCurrentText("Equations")
            self.func.addItems(FUNCS + ["<none>"])
            self.cat.currentTextChanged.connect(self._fill_qty)
        form.addRow("Category:", self.cat)
        form.addRow("Quantity:", self.qty)
        form.addRow("Function:", self.func)
        self._form = form
        self.xvar = self.xfreq = None
        if report.kind in self.XVAR_KINDS and not is_fields_report(doc, report):
            # light: over frequency or wavelength; with a tuning model (Compute Derivatives): against a design
            # variable at one frequency
            self.xvar = QComboBox()
            self.xvar.setToolTip("Plot against frequency (light also against the wavelength), or against a design "
                                 "variable over its tuning range at one frequency (from the tuning model of the "
                                 "solution: Derivative Tuning)")
            self.xfreq = QComboBox()
            self.xfreq.setToolTip("Frequency of the plot against a variable")
            form.addRow("X axis:", self.xvar)
            form.addRow("At:", self.xfreq)
            self._fill_xaxis()
            self.xvar.currentIndexChanged.connect(lambda *_: self._xaxis_changed())
            self.xfreq.currentIndexChanged.connect(lambda *_: self._xaxis_changed())
        ll.addLayout(form)
        # what the numbers in S(i,j), Zo(i) ... are: the ports, or the terminals of a terminal solution
        self.numbering = QLabel()
        self.numbering.setWordWrap(True)
        self.numbering.setVisible(False)
        ll.addWidget(self.numbering)
        if report.kind not in ("Radiation Pattern", "3D Polar Plot", EIGEN_KIND):
            er = QHBoxLayout()
            self.expr = QLineEdit()
            self.expr.setPlaceholderText("Expression, e.g. TDRZ(1)-50" if report.kind in TDR_KINDS else
                                         "Expression, e.g. mag(S(2,1))^2 or an output variable")
            self.expr.returnPressed.connect(self._add_expr)
            eb = QPushButton("Add")
            eb.clicked.connect(self._add_expr)
            er.addWidget(self.expr)
            er.addWidget(eb)
            ll.addWidget(QLabel("Expression:"))
            ll.addLayout(er)
            ov = QPushButton("Output Variables...")
            ov.clicked.connect(self.edit_output_variables)
            ll.addWidget(ov)
        row = QHBoxLayout()
        add = QPushButton("New Trace")
        add.clicked.connect(self._add)
        app = QPushButton("Apply Trace")
        app.setToolTip("Apply Trace: replace the selected trace with the current quantity")
        app.clicked.connect(self._apply)
        rem = QPushButton("Remove")
        rem.clicked.connect(self._remove)
        row.addWidget(add)
        row.addWidget(app)
        row.addWidget(rem)
        ll.addLayout(row)
        ll.addWidget(QLabel("Traces:"))
        self.traces = QListWidget()
        self.traces.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.traces.setContextMenuPolicy(Qt.CustomContextMenu)
        self.traces.customContextMenuRequested.connect(self._trace_menu)
        self.traces.itemDoubleClicked.connect(lambda *_: self.trace_properties())
        # Delete (Edit > Delete of the main window) removes the selected traces while the list has the focus
        self.traces.hz_delete = self._remove
        ll.addWidget(self.traces)
        exp = QPushButton("Export Data...")
        exp.clicked.connect(self.export)
        ll.addWidget(exp)
        clr = QPushButton("Clear Markers")
        clr.clicked.connect(self._clear_markers)
        ll.addWidget(clr)
        self.info = QLabel()
        self.info.setWordWrap(True)
        ll.addWidget(self.info)
        if report.kind in ("Radiation Pattern", "3D Polar Plot") + ANTENNA_KINDS:
            miss = sweeps_without_fields(doc)
            if miss:
                from ..model import schema
                hint = QLabel(f"Not in the list (no fields saved): {', '.join(miss)}. " + (
                    "Planar MoM computes the far field at the solution frequency of the setup."
                    if schema.is_planar(doc.design) else "Far fields over frequency "
                    "need a Discrete or Fast sweep with 'Save far fields (all frequencies)'."))
                hint.setWordWrap(True)
                hint.setStyleSheet(theme.css("color:#7a6a00"))
                ll.addWidget(hint)
        # the trace editor scrolls instead of setting a minimum height: its ~430 px (more with display
        # scaling) would otherwise become the main window's minimum and push a maximized window off screen
        scroll = QScrollArea()
        scroll.setWidget(left)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(left.minimumSizeHint().width() + scroll.verticalScrollBar().sizeHint().width())
        split.addWidget(scroll)
        right = QWidget()
        rl = QVBoxLayout(right)
        if report.kind in ("Data Table", "Monostatic RCS Table", "Antenna Parameters Table", "Emission Table", "TDR Table", EIGEN_KIND):
            self.table = QTableWidget()
            from .columns import FitColumns
            self._columns = FitColumns(self.table)          # fitted to the values, the user can drag them
            rl.addWidget(self.table)
            self.fig = None
        elif report.kind == "3D Polar Plot":
            from pyvistaqt import QtInteractor
            self.p3 = QtInteractor(right)
            from .viewer import render_on_change
            render_on_change(self.p3)
            self.p3.set_background(theme.PLOT_DARK_BG if theme.dark else "white")
            rl.addWidget(self.p3.interactor)
            self.fig = None
        else:
            self.fig = Figure(figsize=(6, 4), tight_layout=True)
            self.canvas = FigureCanvasQTAgg(self.fig)
            rl.addWidget(_PlotToolbar(self.canvas, right, self))
            rl.addWidget(self.canvas, 1)
            self.canvas.mpl_connect("button_press_event", self._click)
            self.canvas.mpl_connect("motion_notify_event", self._drag_move)
            self.canvas.mpl_connect("button_release_event", self._drag_end)
            self.canvas.mpl_connect("key_press_event", self._key)
            self.canvas.setFocusPolicy(Qt.ClickFocus)
            # marker table under the plot
            self.mtable = QTableWidget()
            from .columns import FitColumns
            self._mcolumns = FitColumns(self.mtable)
            self.mtable.setMaximumHeight(150)
            self.mtable.setVisible(False)
            rl.addWidget(self.mtable)
        split.addWidget(right)
        split.setSizes([260, 800])
        split.setCollapsible(0, False)
        self._fill_qty()
        from .tuning import tuning_state
        self._tuned_shown = False
        tuning_state(doc).changed.connect(self._tuning_changed)
        self.refresh()

    # ---- derivative tuning -----------------------------------------------------------------------
    TUNED_KINDS = ("Rectangular", "Smith Chart", "Data Table", "Radiation Pattern", "3D Polar Plot") + ANTENNA_KINDS
    FF_KINDS = ("Radiation Pattern", "3D Polar Plot")

    def _tuned(self) -> bool:
        """Draw the tuned curves: the slider panel tunes this report's solution, a slider is off its value."""
        from .tuning import tuning_state
        sol = self.sol.currentText()
        if self.report.kind not in self.TUNED_KINDS or self._family() or "AdaptivePasses" in sol or self._xvar():
            return False
        ts = tuning_state(self.doc)
        if self.report.kind in self.FF_KINDS + ANTENNA_KINDS:
            # a pattern of the same setup (LastAdaptive or a sweep with fields): the tuned design has a far
            # field wherever the tuning model has the pattern frequency (_ff_tuned says when it has not)
            return ts.active(ts.solution) and sol.split(":")[0].strip() == ts.solution.split(":")[0].strip()
        return ts.active(sol)

    # ---- plot against a design variable (tuning model) ---------------------------------------------
    XVAR_KINDS = ("Rectangular", "Data Table") + ANTENNA_KINDS

    def _tuning_model(self):
        """Tuning model of the report solution: the one of the slider panel, else read from the results."""
        from .tuning import tuning_state, same_solution
        from ..solver.tuning import TuningModel, tuning_path
        sol = self.sol.currentText()
        ts = tuning_state(self.doc)
        if ts.model is not None and same_solution(sol, ts.solution):
            return ts.model
        setup, _, sw = [x.strip() for x in sol.partition(":")]
        if not self.doc.project.path or not setup or not sw or "AdaptivePasses" in sw:
            return None
        path = tuning_path(result_dir(self.doc, setup), sw)
        try:
            key = (str(path), path.stat().st_mtime)
        except OSError:
            return None
        cached = getattr(self, "_tmodel", None)
        if cached is None or cached[0] != key:
            try:
                cached = (key, TuningModel(path))
            except Exception:  # noqa: BLE001
                cached = (key, None)
            self._tmodel = cached
        return cached[1]

    def _fill_xaxis(self) -> None:
        if self._family():
            self._fill_family_xaxis()
            return
        m = self._tuning_model()
        self._xmodel = m
        p = self.report.props
        for w in (self.xvar, self.xfreq):
            w.blockSignals(True)
            w.clear()
        light = self._add_frequency_axes()
        if m is not None:
            for name in m.variables:
                self.xvar.addItem(name, name)
            for f in m.freq:
                self.xfreq.addItem(freq_text(f), float(f))
        self.xvar.setCurrentIndex(max(self.xvar.findData(self._axis_choice(p.get("x_var", ""))), 0))
        want = float(p.get("x_freq", "") or "nan")
        if self.xfreq.count() and np.isfinite(want):
            self.xfreq.setCurrentIndex(min(range(self.xfreq.count()),
                                           key=lambda i: abs(self.xfreq.itemData(i) - want)))
        for w in (self.xvar, self.xfreq):
            w.blockSignals(False)
        self._form.setRowVisible(self.xvar, m is not None or light)
        self._form.setRowVisible(self.xfreq, m is not None and self._over_variable())

    def _light_setup(self) -> tuple[bool, bool]:
        """(the setup of the solution is at optical frequencies, they are given as wavelengths)."""
        setup, _, sol = [x.strip() for x in self.sol.currentText().partition(":")]
        st = next((s for s in self.doc.design.setups if s.name == setup), None)
        if st is None or self.report.kind not in ("Rectangular", "Data Table") or sol.startswith("AdaptivePasses"):
            return False, False
        sw = next((w for w in st.sweeps if w.name == sol), None)
        text = sw.props.get("Start", "") if sw is not None else split_list(st.props.get("Frequency", "") or " ")[0]
        try:
            ev = self.doc.evaluator()
            return ev.freq(text) >= OPTICAL_HZ, ev.wavelength(text) is not None
        except Exception:  # noqa: BLE001  (a setup with a mistake: GHz)
            return False, False

    def _at(self, f: float) -> str:
        """A frequency in a title: light as a wavelength where its setup is given in wavelengths."""
        axis = FreqAxis([f], self._light_setup()[1])
        return f"{axis.x(f):.6g} {axis.unit}"

    def _add_frequency_axes(self) -> bool:
        """The entries of the X axis list for a plot over frequency; True with the wavelength as a choice (light)."""
        light = self._light_setup()[0]
        if light:
            self.xvar.addItem("Wavelength", WAVELENGTH)
        self.xvar.addItem("Frequency", FREQUENCY if light else "")
        return light

    def _axis_choice(self, x: str) -> str:
        """The stored X axis; light without a choice yet is drawn over what its setup is given in."""
        light, wavelengths = self._light_setup()
        if light:
            return x or (WAVELENGTH if wavelengths else FREQUENCY)
        return "" if x in (WAVELENGTH, FREQUENCY) else x

    def _over_variable(self) -> bool:
        """The X axis list stands at a variable or a trace, not at frequency or wavelength."""
        return bool(self.xvar.currentData()) and self.xvar.currentData() not in (WAVELENGTH, FREQUENCY)

    def _wavelength(self) -> bool:
        """The report is drawn over the wavelength."""
        return self._axis_choice(self.report.props.get("family_x" if self._family() else "x_var", "")) == WAVELENGTH

    def _x_axis(self, data: dict) -> tuple[np.ndarray, str, str]:
        """(x values, label, unit) of solution data on the x axis of this report."""
        return x_axis(data, self._wavelength())

    def _xaxis_changed(self) -> None:
        was = self._wavelength()
        family = bool(self._family())
        self.report.props["family_x" if family else "x_var"] = self.xvar.currentData() or ""
        if self.xfreq.count():
            self.report.props["family_freq" if family else "x_freq"] = repr(self.xfreq.currentData())
        self._form.setRowVisible(self.xfreq, self._over_variable() and (self.xfreq.count() > 1 or not family))
        if was != self._wavelength():
            self._convert_axis_values(was)
        self._show_family_row()
        self.changed.emit()
        self.refresh()

    def _convert_axis_values(self, was: bool) -> None:
        """Markers and the x range after a change between frequency (was False) and wavelength (was True)."""
        p = self.report.props
        old, new = FreqAxis([OPTICAL_HZ], was), FreqAxis([OPTICAL_HZ], not was)
        self.markers = [float(new.x(old.hz(m))) for m in self.markers if m > 0]
        self._store_markers()
        lo, hi = ((f"{new.x(old.hz(float(p[k]))):.6g}" if p.get(k) and float(p[k]) > 0 else "") for k in ("xmin", "xmax"))
        for k, v in (("xmin", hi), ("xmax", lo), ("xdiv", "")):
            if p.get(k) not in (None, ""):
                p.pop(k)
            if v:
                p[k] = v

    def _xvar(self):
        """(model, variable index, frequency index) of a plot against a variable, None for frequency."""
        name = self.report.props.get("x_var", "")
        if not name or self.report.kind not in self.XVAR_KINDS or self._family():
            return None
        m = self._tuning_model()
        if m is None or name not in m.variables:
            return None
        want = float(self.report.props.get("x_freq", "") or "nan")
        k = int(np.argmin(np.abs(m.freq - want))) if np.isfinite(want) else 0
        return m, m.variables.index(name), k

    def _xvar_data(self, key: str) -> dict:
        """Solution data over the tuning range of the x variable at one frequency, the other variables at
        their slider values (the solved values while the slider panel is closed)."""
        from .tuning import WARN_FRACTION, slider_range, tuning_state, same_solution
        m, i, k = self._xvar()
        ts = tuning_state(self.doc)
        antenna = self.report.kind in ANTENNA_KINDS
        same = same_solution(key, ts.solution) or (antenna and key.split(":")[0].strip() ==
                                                   ts.solution.split(":")[0].strip())
        dp = np.array(ts.dp, float) if (ts.model is m and ts.dp is not None and same) else np.zeros(len(m.variables))
        lo, hi = slider_range(m, i)
        if antenna:
            # antenna parameters at every value: a far field per point, so fewer points
            x = m.values[i] + np.linspace(lo, hi, XVAR_POINTS_FF)
            th, ph = self._sphere_grid(key)

            def run(prog):
                rows = []
                for n, v in enumerate(x - m.values[i]):
                    d1 = np.array(dp, float)
                    d1[i] = v
                    rows.append(antenna_values(m.antenna(k, 0, d1, th, ph)))
                    if prog is not None:
                        prog((n + 1) / len(x))
                return {q: np.array([r[q] for r in rows], float) for q in ANTENNA_QUANTITIES}
            if m.ff is None:
                raise RuntimeError("the tuning model has no far field (computed without a radiation boundary or by "
                                   "an older version): click Compute Derivatives again")
            from ..solver import farfield_post
            vals = run(None) if m.has_farfield(k, th, ph) else farfield_post.RUN("Far fields of the tuning model", run)
            d = {"antenna": vals}
        else:
            x = m.values[i] + np.linspace(lo, hi, XVAR_POINTS)
            S, z = m.sweep_variable(k, i, x - m.values[i], dp)
            _, _, base = load_solution(self.doc, key, None)
            d = {kk: v for kk, v in (base or {}).items() if kk not in
                 ("freq", "S", "z0", "solved", "gamma", "gamma_solved", "zo", "zwave")}
            d.update(S=S, z0=z)
        unit = m.units[i]
        d.update(freq=x, xaxis="Variable", xlabel=f"{m.variables[i]}" + (f" [{unit}]" if unit else ""),
                 xunit=unit, x0=float(m.values[i]), warn=[(m.values[i] + a, m.values[i] + WARN_FRACTION * a)
                                                          for a in (lo, hi) if a], xnow=float(m.values[i] + dp[i]), at=float(m.freq[k]),
                 others=[t for t in ts.texts if not t.startswith(m.variables[i] + " ")] if np.any(dp) else [])
        if antenna:
            d["solved"] = np.array([float(m.values[i])])
            return d
        if "ports" not in d:
            d["ports"] = m.meta.get("ports") or []
        return with_pairs(d, self.doc.design)

    def _sphere_grid(self, key: str) -> tuple[np.ndarray, np.ndarray]:
        """(theta, phi) of the far field setup of the report, as stored with the far field of solution `key`."""
        from ..solver import farfield_post
        setup, _, sol = [x.strip() for x in key.partition(":")]
        st = ResultStore(result_dir(self.doc, setup))
        ff = farfield_post.farfield(st, self.doc.design, self._sphere_name(), sol or "LastAdaptive", self.doc.evaluator())
        if ff is None:
            raise RuntimeError("no far field data")
        return np.asarray(ff["theta"], float), np.asarray(ff["phi"], float)

    def _tuning_changed(self) -> None:
        if getattr(self, "xvar", None) is not None and self._tuning_model() is not self._xmodel:
            self._fill_xaxis()          # a new tuning model (other variables): offer its variables
            if self.report.props.get("x_var") and not self._xvar():
                self.refresh(keep_cache=True)       # the variable of the x axis is gone: back to frequency
                return
        if self._tuned() or self._tuned_shown or self._xvar():
            if self.isVisible():
                self.refresh(keep_cache=True)
            else:
                self._tuning_pending = True     # a tab in the background: drawn when it is shown

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        if getattr(self, "_tuning_pending", False):
            self._tuning_pending = False
            self.refresh(keep_cache=True)

    # ---- trace editing ---------------------------------------------------------------------------
    def _ports(self) -> int:
        try:
            _, _, data = load_solution(self.doc, self.sol.currentText())
            return data["S"].shape[1] if data else len(self.doc.design.ports())
        except Exception:  # noqa: BLE001
            return max(1, len(self.doc.design.ports()))

    def _save_nf(self) -> None:
        for k, e in self.nf.items():
            self.report.props[k] = e.text()
        self.changed.emit()
        self.refresh()

    def _nf_phase_changed(self, v: float) -> None:
        self.nf_phase.blockSignals(True)
        self.nf_phase.setValue(round(v))
        self.nf_phase.blockSignals(False)
        self.report.props["phase"] = f"{v:g}"
        if not self.nf_play.isChecked():
            self.changed.emit()
        if not near_phase_dependent(self.report.traces):
            return          # nothing on the plot depends on the phase
        self._nf_reuse = True            # same line and solution: only the phase turns
        try:
            self.refresh()
        finally:
            self._nf_reuse = False

    def _nf_fill_funcs(self) -> None:
        """The functions of the selected quantity: mag and dB for a magnitude (Mag_E, ComplexMag_E), else mag,
        dB, re, im and ang (in degrees)."""
        want = functions_for(self.qty.currentText())
        have = [self.func.itemText(i) for i in range(self.func.count())]
        if have == want:
            return
        cur = self.func.currentText()
        self.func.blockSignals(True)
        self.func.clear()
        self.func.addItems(want)
        tips = {"mag": "Magnitude of the quantity; |X| of a complex component (independent of the phase)",
                "dB": "20 log10 of the magnitude",
                "re": "re(X e^(jφ)): the instantaneous value at the phase φ of the slider",
                "im": "im(X e^(jφ)) at the phase φ of the slider",
                "ang_deg": "Angle of X in degrees (independent of the phase)"}
        for i, f in enumerate(want):
            self.func.setItemData(i, tips.get(f, ""), Qt.ToolTipRole)
        self.func.setCurrentText(cur if cur in want else want[0])
        self.func.blockSignals(False)

    def _nf_qty_changed(self, *_) -> None:
        self._nf_fill_funcs()
        self._nf_update_phase_row()

    def _nf_phase_visible(self) -> bool:
        """The phase slider is shown while a trace, or the selected quantity, has a phase reference."""
        return bool(near_phase_traces(self.report.traces))             or quantity_meta(self.qty.currentText()).has_phase_reference

    def _nf_update_phase_row(self) -> None:
        if getattr(self, "nf_phase_row", None) is None:
            return
        on = self._nf_phase_visible()
        self.nf_phase_row.setVisible(on)
        self.nf_phase_label.setVisible(on)
        if not on and self.nf_play.isChecked():
            self.nf_play.setChecked(False)

    def _nf_animate(self, on: bool) -> None:
        self.nf_play.setText("■" if on else "▶")
        if on:
            self._nf_timer.start()
        else:
            self._nf_timer.stop()
            self.changed.emit()

    def _ff_cat(self, cat: str) -> None:
        qs, fs = FF_CATEGORIES.get(cat, ([], []))
        self.qty.clear()
        self.qty.addItems(qs)
        self.func.clear()
        self.func.addItems(fs)

    def _sphere_changed(self, name: str) -> None:
        self.report.props["sphere"] = name
        self.changed.emit()
        self.refresh()

    def _s_labels(self) -> list[tuple[str, str]]:
        try:
            from ..solver.results import s_labels
            st, _, _ = load_solution(self.doc, self.sol.currentText())
            return s_labels(st)
        except Exception:  # noqa: BLE001
            return []

    def _show_numbering(self, cat: str) -> None:
        """The names behind the numbers (Terminals: 1 = P1_TraceP, ...) under the quantity, and as tool tips of
        the quantities."""
        rows = [] if cat in ("Equations", "Gamma", "Effective Index", "Group Index") or cat in SR.ES_CATEGORIES or cat in SR.DC_CATEGORIES \
            or cat in SR.MS_CATEGORIES \
            else self._s_labels()
        names = {str(i + 1): n for i, (n, _) in enumerate(rows)}
        term = bool(rows) and rows[0][1] == "Terminal"
        self.numbering.setVisible(len(rows) > 1)
        self.numbering.setText(("Terminals: " if term else "Ports: ")
                               + ", ".join(f"{i} = {n}" for i, n in names.items()))
        for k in range(self.qty.count()):
            idx = re.findall(r"[(,]\s*(\w+)", self.qty.itemText(k))
            tip = ", ".join(f"{i} = {names[i]}" for i in dict.fromkeys(idx) if i in names)
            if tip:
                self.qty.setItemData(k, tip, Qt.ToolTipRole)

    def _fill_qty(self, *_):
        if self.report.kind in ("Radiation Pattern", "3D Polar Plot", "Near Field Line", EIGEN_KIND) + ANTENNA_KINDS \
                + EMISSION_KINDS or self.report.kind.startswith("Monostatic RCS"):
            return
        self.qty.clear()
        try:
            self._fill_qty_items()
        finally:
            if getattr(self, "numbering", None) is not None:
                self._show_numbering(self.cat.currentText())

    def _fill_func_items(self, cat: str) -> None:
        """No '<none>' for complex quantities (it would draw the magnitude under the bare name); the Smith
        chart draws the complex values whatever the function says."""
        want = FUNCS if cat in COMPLEX_CATEGORIES and self.report.kind != "Smith Chart" else FUNCS + ["<none>"]
        have = [self.func.itemText(i) for i in range(self.func.count())]
        if have == want:
            return
        cur = self.func.currentText()
        self.func.blockSignals(True)
        self.func.clear()
        self.func.addItems(want)
        self.func.setCurrentText(cur if cur in want else "mag")
        self.func.blockSignals(False)

    def _fill_qty_items(self) -> None:
        cat = self.cat.currentText()
        if cat in SR.ES_CATEGORIES or cat in SR.DC_CATEGORIES or cat in SR.MS_CATEGORIES:
            try:
                _, _, data = load_solution(self.doc, self.sol.currentText())
            except Exception:  # noqa: BLE001
                data = None
            self.qty.addItems(SR.static_quantities(data or {}, cat))
            return
        n = self._ports()
        if self.cat.findText("S Parameter") >= 0:       # the network categories (not antenna, fields, ...)
            self._fill_func_items(cat)
        if cat == "TDR Impedance":
            self.qty.addItems([f"TDRZ({i})" for i in range(1, n + 1)])
            return
        if cat == "Equations":
            from .calc_bridge import value_names
            self.qty.addItems(value_names(self.doc, fields=is_fields_report(self.doc, self.report)))
            self.func.setCurrentText("<none>")       # values in their own unit (W, V, J, ...)
            return
        if cat in PORT_MODE_CATEGORIES:
            key, fn = PORT_MODE_CATEGORIES[cat]
            k = self._port_quantity_count(key)
            self.qty.addItems([f"{fn}({i})" for i in range(1, k + 1)])
            return
        # with differential pairs: first the mixed-mode quantities, then the single-ended ones
        rows = self._row_names(n)
        for mm in ([self._mixed_ports(n)] if self._mixed_ports(n) else []) + [rows]:
            if cat == "VSWR":
                self.qty.addItems([f"VSWR({i})" for i in mm])
            elif cat == "Group Delay":
                self.qty.addItems([f"GroupDelay(S({i},{j}))" for i in mm for j in mm])
            else:
                letter = cat[0]
                self.qty.addItems([f"{letter}({i},{j})" for i in mm for j in mm])

    def _mixed_ports(self, n: int) -> list:
        """With differential pairs, the port indices of the mixed-mode quantities: the Diff/Comm modes and the
        terminals that are in no pair; without pairs an empty list."""
        from ..solver.expressions import diff_pairs
        pairs = diff_pairs(self.doc.design)
        if not pairs:
            return []
        used = {int(q["pos"]) for q in pairs} | {int(q["neg"]) for q in pairs}
        return ([f"Diff{k + 1}" for k in range(len(pairs))] + [f"Comm{k + 1}" for k in range(len(pairs))]
                + [r for i, r in enumerate(self._row_names(n), 1) if i not in used])

    def _row_names(self, n: int) -> list:
        """The rows of S as the quantities name them: terminal or port-mode names (S(P1_M1,P1_M2)), or the
        numbers when no port has several modes or terminals."""
        try:
            from ..solver.results import row_names
            _, _, data = load_solution(self.doc, self.sol.currentText())
            if data is not None:
                names = row_names(data.get("ports") or [], data.get("terminals"))
                if len(names) == n:
                    return names
        except Exception:  # noqa: BLE001
            pass
        return [str(i) for i in range(1, n + 1)]

    def _port_quantity_count(self, key: str) -> int:
        """Number of port impedances (one per port or terminal) or propagation constants (one per mode)."""
        try:
            _, _, data = load_solution(self.doc, self.sol.currentText())
            if data is not None and key in data:
                return int(np.asarray(data[key]).shape[1])
        except Exception:  # noqa: BLE001
            pass
        return self._ports()

    def _apply(self) -> None:
        expr = self._expr()
        sel = [it.text() for it in self.traces.selectedItems() if it.text() in self.report.traces]
        if not sel and self.report.traces:
            sel = [self.report.traces[-1]]
        if not sel:
            return self._add()
        i = self.report.traces.index(sel[0])
        self.report.traces[i] = expr
        for t in sel[1:]:
            self.report.traces.remove(t)
        self.report.traces = list(dict.fromkeys(self.report.traces))
        self.changed.emit()
        self.refresh()

    def _expr(self) -> str:
        q = self.qty.currentText()
        if self.func.currentText() == "m^2":      # RCS in square metres: the plain quantity
            return q
        if self.report.kind in ("Radiation Pattern", "3D Polar Plot", "Near Field Line") \
                or self.report.kind.startswith("Monostatic RCS"):
            return f"{self.func.currentText()}({q})"
        if self.cat.currentText() in ("VSWR", "Group Delay") or self.func.currentText() == "<none>":
            return q
        return f"{self.func.currentText()}({q})"

    def _add(self) -> None:
        expr = self._expr()
        if expr not in self.report.traces:
            self.report.traces.append(expr)
            self.changed.emit()
        self.refresh()

    def _remove(self) -> None:
        for it in self.traces.selectedItems():
            if it.text() in self.report.traces:
                self.report.traces.remove(it.text())
        self.changed.emit()
        self.refresh()

    # ---- families (parametric variations) ----------------------------------------------------------
    def _family(self) -> str:
        if self.families is None or self.families.currentText() == "Nominal":
            return ""
        return self.families.currentText()

    def _fill_solutions(self) -> None:
        fam = self._family()
        kind = self.report.kind
        if fam:
            sols = family_solution_list(self.doc, fam, kind)
        else:
            sols = report_solution_list(self.doc, kind) if kind in ANTENNA_KINDS + FF_KINDS + TDR_KINDS \
                or kind.startswith("Monostatic RCS") else solution_list(self.doc)
        cur = self.report.solution
        self.sol.blockSignals(True)
        self.sol.clear()
        self.sol.addItems(sols or [cur])
        self.sol.setCurrentText(cur)
        self.sol.blockSignals(False)

    def _ff_var_changed(self, label: str) -> None:
        if getattr(self, "_filling_var", False) or not label:
            return
        self.report.props["variation"] = label
        self.changed.emit()
        self.refresh()

    def _ff_variations(self) -> list[tuple[str, object]]:
        """(legend suffix, folder) of the far fields shown: the nominal design, or the chosen variations of
        the families; a 3D polar plot shows one of them (Variation)."""
        if not self._family():
            return [("", None)]
        vs = self._variations()
        if self.report.kind != "3D Polar Plot":
            return vs
        want = self.report.props.get("variation", "")
        pick = next((v for v in vs if v[0].strip() == want), vs[0])
        if getattr(self, "ff_var", None) is not None:
            self._filling_var = True
            self.ff_var.clear()
            self.ff_var.addItems([v[0].strip() for v in vs])
            self.ff_var.setCurrentText(pick[0].strip())
            self._filling_var = False
        return [pick]

    def update_families(self) -> None:
        """Fill the Families list again with the parametric setups of the design (one added, removed or renamed
        while the window is open), keeping the chosen one; Nominal when it is gone."""
        if self.families is None:
            return
        names = [ps.name for ps in self.doc.design.parametrics]
        cur = self.families.currentText()
        if [self.families.itemText(i) for i in range(self.families.count())] != ["Nominal"] + names:
            self.families.blockSignals(True)
            self.families.clear()
            self.families.addItems(["Nominal"] + names)
            self.families.setCurrentText(cur if cur in names else "Nominal")
            self.families.blockSignals(False)
        self._form.setRowVisible(self._fam_row, bool(names))
        self._show_family_row()
        if self.families.currentText() != cur:
            self._families_changed(self.families.currentText())

    def _families_changed(self, name: str) -> None:
        self.report.props["families"] = self._family()
        if getattr(self, "ff_var", None) is not None:
            self._form.setRowVisible(self.ff_var, bool(self._family()))
        self._show_family_row()
        self._fill_solutions()
        if getattr(self, "xvar", None) is not None:
            self._fill_xaxis()
        self.changed.emit()
        self.refresh()

    # ---- tolerance setup: nominal curve and range --------------------------------------------------
    def _is_tolerance(self) -> bool:
        return bool(self._family_table().get("tolerance"))

    def _family_table(self) -> dict:
        """The stored table of the parametric or tolerance setup shown."""
        from ..solver.parametric import parametric_dir, read_table
        if not self._family() or not self.doc.project.path:
            return {}
        return read_table(parametric_dir(self.doc.project.path, self.doc.design_name, self._family()))

    def _random(self) -> bool:
        """Are the variations shown the samples of a Monte Carlo analysis?"""
        from ..solver.tolerance import is_monte_carlo
        return is_monte_carlo(self._family_table().get("tolerance"))

    def _title_note(self) -> None:
        """The samples and their distribution under the title, so that a saved picture names them too."""
        fig = getattr(self, "fig", None)
        if fig is not None and fig.axes and self._random():
            from ..solver.tolerance import distribution_text
            ax = fig.axes[0]
            ax.set_title(f"{ax.get_title()}\n{distribution_text(self._family_table()['tolerance'])}", fontsize=9,
                         wrap=True)          # a narrow window or a column of a paper: on more lines instead of cut off

    def _sample_style(self, tr: str, suffix: str, variations: list, colors: dict, ax) -> dict:
        """Line style of one sample of a Monte Carlo analysis, {} for any other curve: all samples of a trace are thin lines
        in a light tone of its colour with one entry in the legend, so that hundreds of them leave the plot readable."""
        if not suffix.startswith(SAMPLE) or not self._random():
            return {}
        names = [s for s, _ in variations if s.startswith(SAMPLE)]
        kw = {"linewidth": 0.7, "zorder": 1.5,
              "label": f"{self.shown_trace(tr)}  {len(names)} samples" if suffix == names[0] else "_nolegend_"}
        if tr in colors:
            from matplotlib.colors import to_rgb
            kw["color"] = tuple(0.45 * c + 0.55 * b for c, b in zip(to_rgb(colors[tr]), ax.get_facecolor()))
        return kw

    def _show_family_row(self) -> None:
        if getattr(self, "fam_show", None) is not None:
            on = self._is_tolerance() and not self._family_x()      # over a variable: always curves
            self._form.setRowVisible(self.fam_show, on)
            self._fam_values.setEnabled(not on or self.fam_show.currentText() == FAMILY_ALL)

    def _fam_show_changed(self, text: str) -> None:
        self.report.props["family_show"] = text
        self._show_family_row()
        self.changed.emit()
        self.refresh()

    def _range_folders(self) -> list | None:
        """Folders of all solved analyses of the tolerance setup shown, the nominal design first; None when the report
        draws one curve per variation (or no tolerance setup)."""
        if self.report.kind not in RANGE_KINDS or self.report.props.get("family_show", FAMILY_RANGE) != FAMILY_RANGE \
                or self._family_x() or "AdaptivePasses" in self.sol.currentText() or not self._is_tolerance():
            return None
        from ..solver.parametric import parametric_dir
        from ..solver.tolerance import is_nominal
        out = parametric_dir(self.doc.project.path, self.doc.design_name, self._family())
        setup = self.sol.currentText().partition(":")[0].strip()
        rows = [r for r in self._family_table()["variations"] if r.get("state", {}).get(setup) == "done"]
        nominal = [r for r in rows if is_nominal(r)]
        if not nominal:
            raise RuntimeError(f"{self._family()}: the nominal design is not solved; choose Show: {FAMILY_ALL}")
        return [out / "variations" / r["id"] for r in nominal + [r for r in rows if not is_nominal(r)]]

    def _range(self, tr: str) -> tuple[np.ndarray, dict[str, np.ndarray]] | None:
        """(x, {name: values}) of a trace, at the x values of the nominal curve: the lowest and the highest value of all
        analyses. Of a Monte Carlo analysis those of the samples, and before them their median, 5 % and 95 %."""
        folders = self._range_folders()
        if folders is None:
            return None
        from ..solver.tolerance import shares
        x0, y0 = self._trace_xy(tr, folders[0])
        ys = [np.array(y0, float)]
        for folder in folders[1:]:
            x, y = self._trace_xy(tr, folder)
            if len(x) != len(x0) or not np.allclose(x, x0):
                y = np.interp(x0, x, y, left=np.nan, right=np.nan)
            ys.append(y)
        out = {}
        if self._random():                      # the nominal design is no sample
            ys = ys[1:]
            out = shares(ys) or {}
            if not ys:
                return x0, {}
        return x0, {**out, "lowest": np.fmin.reduce(ys), "highest": np.fmax.reduce(ys)}

    def _draw_range(self, tr: str, ax, color: str, x, y, edges: dict) -> None:
        """The range of a trace around its nominal curve y."""
        n = len(self._range_folders())
        name, lo, hi = self.shown_trace(tr), edges["lowest"], edges["highest"]
        if not self._random():
            label = f"{name}  range of {n} analyses"
            if len(x) > 2:
                ax.fill_between(x, lo, hi, color=color, alpha=0.22, lw=0, zorder=1, label=label)
            else:                               # one frequency: the range as a bar
                ax.errorbar(x, y, [y - lo, hi - y], fmt="none", ecolor=color, capsize=5, label=label)
            return
        bands = [("lowest to highest", lo, hi, 0.13, 1.5)]
        if "median" in edges:
            bands.append(("5 to 95 %", edges["5 %"], edges["95 %"], 0.28, 5))
            ax.plot(x, edges["median"], color=color, lw=1.2, ls=":", marker="_" if len(x) < 3 else None, markersize=14,
                    zorder=1.9, label=f"{name}  median of {n - 1} samples")
        for text, a, b, alpha, width in reversed(bands):
            label = f"{name}  {text} of {n - 1} samples"
            if len(x) > 2:
                ax.fill_between(x, a, b, color=color, alpha=alpha, lw=0, zorder=1, label=label)
            else:
                ax.vlines(x, a, b, color=color, alpha=3 * alpha, lw=width, zorder=1, label=label)

    def _range_text(self) -> str:
        from ..solver import tolerance as T
        t = self._family_table()
        return " ".join(T.scope_text(t["tolerance"], t["variations"]))

    # ---- goals of an optimization as limit lines ---------------------------------------------------
    def _goals_changed(self, name: str) -> None:
        self.report.props["goals"] = "" if name == "None" else name
        self.changed.emit()
        self.refresh()

    def _goal_lines(self) -> list[tuple[str, str, np.ndarray, np.ndarray]]:
        """(trace, label, x, y) of the goals of the chosen optimization on the traces over frequency."""
        op = next((o for o in self.doc.design.optimizations if o.name == self.report.props.get("goals")), None)
        if op is None:
            return []
        ev, out = self.doc.evaluator(), []
        flat = lambda s: re.sub(r"\s", "", s)  # noqa: E731
        for tr in self.report.traces:
            expr, sol = split_trace(tr)
            data = self._sol_data(sol, self._variations()[0][1])
            if data.get("xaxis") in ("Pass", "Variable"):
                continue
            for g in op.goals:
                if flat(str(g.get("calc", ""))) != flat(expr) or g.get("cond") not in ("<=", ">=", "="):
                    continue
                ends = [float(ev.freq(g[k])) if str(g.get(k, "")).strip() else float(fn(data["freq"]))
                        for k, fn in (("start", np.min), ("stop", np.max))]
                v = float(ev.value(str(g["value"])))
                x = np.sort(self._x_axis({**data, "freq": np.array(ends)})[0])
                out.append((tr, f"Goal {expr} {g['cond']} {v:g}", x, np.array([v, v])))
        return out

    def _variations(self) -> list[tuple[str, object]]:
        """(legend suffix, folder) of the curves: the nominal design, or the chosen variations."""
        fam = self._family()
        if not fam:
            if self._tuned():
                from .tuning import TUNED, tuning_state
                return [("", None), (tuning_state(self.doc).label(), TUNED)]
            return [("", None)]
        folders = self._range_folders()
        if folders is not None:
            return [("  nominal", folders[0])]
        from ..solver.parametric import variation_label
        if self._random():                      # named as in the results window
            number = {r["id"]: r.get("sample") for r in self._family_table()["variations"]}
            return [(f"{SAMPLE}{k}" if (k := number.get(folder.name)) else "  nominal", folder)
                    for _, folder in self._family_rows()]
        return [("  " + variation_label(texts), folder) for texts, folder in self._family_rows()]

    def _family_rows(self) -> list[tuple[dict, object]]:
        """(variable texts, folder) of the solved variations of the families shown (Values... filter applied)."""
        from ..solver.parametric import solved_variations
        fam = self._family()
        try:
            keep = json.loads(self.report.props.get("family_values", "") or "{}")
        except ValueError:
            keep = {}
        out = []
        for texts, folder in solved_variations(self.doc.project.path, self.doc.design_name, fam):
            if all(texts.get(k) in v for k, v in keep.items() if k in texts and v):
                out.append((texts, folder))
        if not out:
            raise RuntimeError(f"{fam}: no solved variation" + (" with the chosen values" if keep else
                                                                 " yet (analyze the parametric setup)"))
        return out

    # ---- families against a swept variable or another trace -------------------------------------------
    FAMILY_X_KINDS = ("Rectangular", "Data Table")

    def _fill_family_xaxis(self) -> None:
        """X axis of a families report: frequency, a swept variable of the parametric setup or another trace
        (e.g. alpha over re(Zo(1))), at one frequency of the solution."""
        p = self.report.props
        for w in (self.xvar, self.xfreq):
            w.blockSignals(True)
            w.clear()
        self._add_frequency_axes()
        freqs = []
        try:
            rows = self._family_rows()
        except Exception:  # noqa: BLE001
            rows = []
        if rows and self.report.kind in self.FAMILY_X_KINDS:
            for k in self._swept(rows):
                self.xvar.addItem(k, "var:" + k)
            for tr in self.report.traces:
                self.xvar.addItem(tr, "expr:" + tr)
            try:
                data = self._sol_data(None, rows[0][1])
                if data.get("xaxis") not in ("Pass", "Variable"):
                    freqs = sorted({float(f) for f in data["freq"]})
            except Exception:  # noqa: BLE001
                freqs = []
        for f in freqs:
            self.xfreq.addItem(freq_text(f), float(f))
        self.xvar.setCurrentIndex(max(self.xvar.findData(self._axis_choice(p.get("family_x", ""))), 0))
        want = float(p.get("family_freq", "") or "nan")
        if self.xfreq.count() and np.isfinite(want):
            self.xfreq.setCurrentIndex(min(range(self.xfreq.count()),
                                           key=lambda i: abs(self.xfreq.itemData(i) - want)))
        for w in (self.xvar, self.xfreq):
            w.blockSignals(False)
        self._form.setRowVisible(self.xvar, self.report.kind in self.FAMILY_X_KINDS)
        self._form.setRowVisible(self.xfreq, self._over_variable() and self.xfreq.count() > 1)

    @staticmethod
    def _swept(rows) -> list[str]:
        """The variables of the families that take more than one value."""
        return [k for k in rows[0][0] if len({t.get(k) for t, _ in rows}) > 1] if rows else []

    def _family_x(self) -> tuple[str, str] | None:
        """('var', name) or ('expr', trace) of a families report against a swept variable or a trace, None
        for frequency."""
        if not self._family() or self.report.kind not in self.FAMILY_X_KINDS:
            return None
        x = self.report.props.get("family_x", "")
        if x.startswith("var:"):
            return "var", x[4:]
        if x.startswith("expr:") and x[5:] in self.report.traces:
            return "expr", x[5:]
        return None

    def _family_x_curves(self) -> tuple[str, list[tuple[str, str, np.ndarray, np.ndarray]], float]:
        """(x label, [(trace, family label, x, y)], frequency in Hz): every trace at one frequency for each
        variation, against the swept variable or another trace. The other swept variables make the families
        (a curve each); against a trace, the variable with the most values runs along the curves."""
        kind, name = self._family_x()
        rows = self._family_rows()
        swept = self._swept(rows)
        want = float(self.report.props.get("family_freq", "") or "nan")
        used = []

        def at(tr, folder) -> float:
            data = self._sol_data(split_trace(tr)[1], folder)
            if data.get("xaxis") == "Pass":
                raise RuntimeError("A plot against a variable needs a frequency solution (LastAdaptive or a "
                                   "sweep), not the adaptive passes")
            xs, y = self._trace_xy(tr, folder)          # over the variable or the trace: xs in GHz, light in THz
            xs, y = np.asarray(xs, float), np.asarray(y, float)
            o = np.argsort(xs)
            xs, y = xs[o], y[o]
            axis = FreqAxis(data["freq"])
            f = axis.x(want) if np.isfinite(want) else xs[0]
            if len(xs) == 1:
                used.append(axis.hz(xs[0]))
                return float(y[0])
            if f < xs[0] * (1 - 1e-9) or f > xs[-1] * (1 + 1e-9):
                return float("nan")
            used.append(axis.hz(f))
            return float(np.interp(f, xs, y))

        if kind == "var":
            if name not in swept and name not in rows[0][0]:
                raise RuntimeError(f"{name} is not a variable of {self._family()}")
            nums = [_number_unit(t.get(name, "")) for t, _ in rows]
            units = {u for _, u in nums}
            if None in [n for n, _ in nums] or len(units) > 1:
                ev = self.doc.evaluator()
                nums = [(ev.value(t[name]), "") for t, _ in rows]
                units = {""}
            unit = units.pop()
            xvals = [n for n, _ in nums]
            others = [k for k in swept if k != name]
            xlabel = f"{name} [{unit}]" if unit else name
            ytr = list(self.report.traces)
        else:
            xvals = [at(name, folder) for _, folder in rows]
            run = max(swept, key=lambda k: len({t.get(k) for t, _ in rows})) if swept else None
            others = [k for k in swept if k != run]
            xlabel = with_unit(self.doc, name)
            ytr = [t for t in self.report.traces if t != name]
        from ..solver.parametric import variation_label
        if self._random():                      # every sample has other values of all variables: one cloud of points
            others = []
        groups: dict[str, list] = {}
        for (texts, folder), x in zip(rows, xvals):
            groups.setdefault(variation_label({k: texts.get(k, "") for k in others}), []).append((x, folder))
        curves = []
        for tr in ytr:
            for g, pts in groups.items():
                pts = sorted(pts, key=lambda q: q[0])
                curves.append((tr, g, np.array([q[0] for q in pts], float),
                               np.array([at(tr, folder) for _, folder in pts], float)))
        return xlabel, curves, used[0] if used else float("nan")

    def _draw_family_x(self) -> None:
        xlabel, curves, f = self._family_x_curves()
        p = self.report.props
        self.fig.clear()
        ax = self.fig.add_subplot(111)
        ax2 = None
        LS = {"Solid": "-", "Dashed": "--", "Dotted": ":", "Dash-Dot": "-."}
        SYM = {"None": None, "Circle": "o", "Square": "s", "Triangle": "^", "Cross": "x"}
        drawn = []
        for tr, g, xs, y in curves:
            stl = self._style(tr)
            if len(curves) > 1:
                stl = {k: v for k, v in stl.items() if k != "color"}     # one colour per curve
            target = ax
            if stl.get("y2"):
                if ax2 is None:
                    ax2 = ax.twinx()
                target = ax2
            label = tr + ("  " + g if g else "")
            kw = dict(label=label + ("  [Y2]" if stl.get("y2") else ""),
                      linestyle=LS.get(stl.get("style", "Solid"), "-"), linewidth=float(stl.get("width", 1.5)))
            if stl.get("color"):
                kw["color"] = stl["color"]
            if self._random():
                kw["linestyle"] = "none"
            line, = target.plot(xs, y, marker=SYM.get(stl.get("symbol", "None")) or "o", **kw)
            drawn.append((label, xs, y, target, line.get_color()))
        unit = re.search(r"\[(.*)\]$", xlabel)
        self._draw_markers(ax, drawn, f" {unit.group(1)}" if unit else "", xlabel)
        if p.get("ylog") != "True":
            for a in (ax, ax2):
                if a is not None:
                    flat_ylim(a, [c[2] for c in drawn if c[3] is a])
        self._apply_axes(ax, ax2)
        ax.set_xlabel(p.get("xlabel") or xlabel)
        ytr = [t for t in self.report.traces if t in {c[0] for c in curves}]
        ax.set_ylabel(p.get("ylabel") or self._units_label([t for t in ytr if not self._style(t).get("y2")]))
        if ax2 is not None:
            ax2.set_ylabel(p.get("y2label") or self._units_label([t for t in ytr if self._style(t).get("y2")]))
        ax.grid(True, alpha=0.4)
        if p.get("legend", "True") == "True":
            hs, ls = ax.get_legend_handles_labels()
            if ax2 is not None:
                h2, l2 = ax2.get_legend_handles_labels()
                hs, ls = hs + h2, ls + l2
            ax.legend(hs, ls, loc="best", fontsize=8)
        at = f"   at {self._at(f)}" if np.isfinite(f) else ""
        ax.set_title(f"{self.report.name}   ({self.sol.currentText()}){at}", fontsize=10)
        self.canvas.draw_idle()
        n = len(self._family_rows())
        self.info.setText(f"{n} variations of {self._family()}{at}. "
                          "Double-click: marker. Right-click: markers, axes, traces, copy, templates.")

    def family_values(self) -> None:
        """Families tab: the values of every swept variable that are shown."""
        fam = self._family()
        if not fam:
            QMessageBox.information(self, "Families", "Choose a parametric setup under Families first.")
            return
        from ..solver.parametric import solved_variations
        vals: dict[str, list[str]] = {}
        for texts, _ in solved_variations(self.doc.project.path, self.doc.design_name, fam):
            for k, v in texts.items():
                if v not in vals.setdefault(k, []):
                    vals[k].append(v)
        try:
            keep = json.loads(self.report.props.get("family_values", "") or "{}")
        except ValueError:
            keep = {}
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Families: {fam}")
        lay = QHBoxLayout(dlg)
        lists = {}
        for k, vs in vals.items():
            col = QVBoxLayout()
            col.addWidget(QLabel(k))
            lw = QListWidget()
            for v in vs:
                it = QListWidgetItem(v)
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Checked if not keep.get(k) or v in keep[k] else Qt.Unchecked)
                lw.addItem(it)
            col.addWidget(lw)
            lay.addLayout(col)
            lists[k] = lw
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, Qt.Vertical)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        if dlg.exec() != QDialog.Accepted:
            return
        sel = {}
        for k, lw in lists.items():
            on = [lw.item(i).text() for i in range(lw.count()) if lw.item(i).checkState() == Qt.Checked]
            if len(on) < lw.count():
                sel[k] = on
        self.report.props["family_values"] = json.dumps(sel) if sel else ""
        self.changed.emit()
        self.refresh()

    def _sol_changed(self, s: str) -> None:
        self.report.solution = s
        self.changed.emit()
        self._fill_qty()
        if getattr(self, "xvar", None) is not None:
            self._fill_xaxis()
        self.refresh()

    def _save_props(self) -> None:
        self.report.props["cut"] = self.cut.currentText()
        self.report.props["cut_value"] = self.cut_val.text()
        if getattr(self, "ff_plot", None) is not None:
            self.report.props["plot"] = self.ff_plot.currentText()
        self.changed.emit()
        self.refresh()

    def _ff_freq_changed(self, i: int) -> None:
        f = self.ff_freq.itemData(i)
        if f is None or getattr(self, "_filling_freq", False):
            return
        self.report.props["freq"] = f"{f:.12g}"
        self.changed.emit()
        self.refresh()

    def _fill_ff_freq(self, freqs: list[tuple[int, float]], k: int) -> None:
        self._filling_freq = True
        self.ff_freq.clear()
        for kk, f in freqs:
            self.ff_freq.addItem(freq_text(f), f)
        self.ff_freq.setCurrentIndex(next((i for i, (kk, _) in enumerate(freqs) if kk == k), 0))
        self.ff_freq.setEnabled(len(freqs) > 1)
        self._filling_freq = False

    def _marker_near(self, ev, px: float = 8.0):
        """Index of the marker line within px pixels of the mouse, or None."""
        if ev.inaxes is None or not self.markers or not self._xy_plot():
            return None
        best, bd = None, px
        for i, mk in enumerate(self.markers):
            if self._polar():               # angle on the polar axes, compared in deg (3 deg ~ a few pixels)
                if ev.xdata is None:
                    return None
                d = abs((self._from_ax(ev.xdata) - mk + 180) % 360 - 180) * px / 3
            else:
                d = abs(ev.inaxes.transData.transform((mk, 0.0))[0] - ev.x)
            if d <= bd:
                best, bd = i, d
        return best

    def _store_markers(self) -> None:
        self.report.props["markers"] = ",".join(f"{m:.10g}" for m in self.markers)
        self.changed.emit()
        self.refresh()

    def delete_marker(self, i: int) -> None:
        if 0 <= i < len(self.markers):
            self.markers.pop(i)
            self._sel_marker = None
            self._store_markers()

    def _drag_move(self, ev) -> None:
        i = getattr(self, "_drag", None)
        if i is None:
            if self._marker_near(ev) is not None:
                self.canvas.setCursor(Qt.SizeHorCursor)
            else:
                self.canvas.unsetCursor()
            return
        if ev.inaxes is None or ev.xdata is None:
            return
        self.markers[i] = self._from_ax(ev.xdata)
        ln = getattr(self, "_drag_line", None)
        if ln is not None:
            ln.set_xdata([ev.xdata, ev.xdata])
            self.canvas.draw_idle()

    def _drag_end(self, ev) -> None:
        if getattr(self, "_drag", None) is None:
            return
        self._drag = None
        self._drag_line = None
        self._store_markers()

    def _key(self, ev) -> None:
        if ev.key in ("delete", "backspace") and getattr(self, "_sel_marker", None) is not None:
            self.delete_marker(self._sel_marker)

    def _click(self, ev) -> None:
        near = self._marker_near(ev)
        if ev.button == 3 and near is not None:
            m = QMenu(self)
            m.addAction(f"Delete Marker m{near + 1}", lambda i=near: self.delete_marker(i))
            m.addAction("Clear All Markers", self._clear_markers)
            m.exec(QCursor.pos())
            return
        if ev.button == 3 and self.fig is not None and self.report.kind != "3D Polar Plot":
            self._plot_menu(ev)
            return
        if ev.button == 1 and near is not None and not ev.dblclick:
            # drag marker m(n) along the x axis; Del removes the selected marker
            self._drag = self._sel_marker = near
            self._drag_line = ev.inaxes.axvline(self._to_ax(self.markers[near]), color=theme.ink("#c0392b"), lw=1.2)
            self.canvas.draw_idle()
            return
        if ev.inaxes is None or not self._xy_plot() or ev.button != 1 or ev.dblclick is False:
            return
        self.markers.append(self._from_ax(ev.xdata))
        self.report.props["markers"] = ",".join(f"{m:g}" for m in self.markers)
        self.changed.emit()
        self.refresh()

    def _clear_markers(self) -> None:
        self.markers = []
        self.report.props["markers"] = ""
        self.report.props.pop("bandwidth", None)
        self.changed.emit()
        self.refresh()

    # ---- expressions, trace and axis properties (report editing) --------------------------------
    def _outvars(self) -> dict[str, str]:
        return output_variables(self.doc.design)

    def _add_expr(self) -> None:
        e = self.expr.text().strip()
        if not e:
            return
        try:
            _, _, data = self._data()
            eval_expr(data, e, self._outvars())
        except Exception as ex:  # noqa: BLE001
            self.info.setText(theme.css(f"<span style='color:#c0392b'>{ex}</span>"))
            return
        if e not in self.report.traces:
            self.report.traces.append(e)
            self.changed.emit()
        self.refresh()

    def edit_output_variables(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Output Variables")
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel("One variable per line: name = expression, e.g.  IL = -dB(S(2,1))"))
        ed = QPlainTextEdit(self.doc.design.settings.get("OutputVariables", ""))
        lay.addWidget(ed)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        dlg.resize(460, 300)
        if dlg.exec() == QDialog.Accepted:
            self.doc.design.settings["OutputVariables"] = ed.toPlainText().strip()
            self.changed.emit()
            self.refresh()

    def _style(self, tr: str) -> dict:
        try:
            return json.loads(self.report.props.get(f"trace:{tr}", "{}"))
        except ValueError:
            return {}

    def _selected_trace(self) -> str | None:
        it = self.traces.currentItem()
        if it is not None:
            return it.text()
        return self.report.traces[0] if self.report.traces else None

    def _trace_menu(self, pos) -> None:
        m = QMenu(self)
        m.addAction("Trace Properties...", self.trace_properties)
        m.addAction("Edit Expression...", self.edit_trace)
        m.addAction("Change Solution...", self.trace_solution)
        m.addSeparator()
        m.addAction("Delete\tDel", self._remove)
        m.exec(self.traces.mapToGlobal(pos))

    def edit_trace(self) -> None:
        tr = self._selected_trace()
        if tr is None:
            return
        txt, ok = QInputDialog.getText(self, "Edit Trace", "Expression:", text=tr)
        if ok and txt.strip() and txt.strip() != tr:
            i = self.report.traces.index(tr)
            self.report.traces[i] = txt.strip()
            st = self.report.props.pop(f"trace:{tr}", None)
            if st:
                self.report.props[f"trace:{txt.strip()}"] = st
            self.changed.emit()
            self.refresh()

    def trace_solution(self) -> None:
        """several solutions in one report; each trace may name its own solution."""
        tr = self._selected_trace()
        if tr is None:
            return
        expr, cur = split_trace(tr)
        items = ["<report solution>"] + report_solution_list(self.doc, self.report.kind)
        sol, ok = QInputDialog.getItem(self, "Trace Solution", "Solution:", items,
                                       items.index(cur) if cur in items else 0, False)
        if not ok:
            return
        new = expr if sol == "<report solution>" else f"{expr} @ {sol}"
        i = self.report.traces.index(tr)
        self.report.traces[i] = new
        st = self.report.props.pop(f"trace:{tr}", None)
        if st:
            self.report.props[f"trace:{new}"] = st
        self.changed.emit()
        self.refresh()

    def trace_properties(self) -> None:
        tr = self._selected_trace()
        if tr is None:
            return
        st = self._style(tr)
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Trace Properties: {tr}")
        form = QFormLayout(dlg)
        color = [st.get("color", "")]
        cb = QPushButton(color[0] or "Automatic")

        def pick():
            c = QColorDialog.getColor(QColor(color[0] or "#1f77b4"), dlg)
            if c.isValid():
                color[0] = c.name()
                cb.setText(color[0])
        cb.clicked.connect(pick)
        form.addRow("Color:", cb)
        ls = QComboBox()
        ls.addItems(["Solid", "Dashed", "Dotted", "Dash-Dot"])
        ls.setCurrentText(st.get("style", "Solid"))
        form.addRow("Line style:", ls)
        lw = QDoubleSpinBox()
        lw.setRange(0.5, 8)
        lw.setSingleStep(0.5)
        lw.setValue(float(st.get("width", 1.5)))
        form.addRow("Line width:", lw)
        sym = QComboBox()
        sym.addItems(["None", "Circle", "Square", "Triangle", "Cross"])
        sym.setCurrentText(st.get("symbol", "None"))
        form.addRow("Symbol:", sym)
        y2 = QCheckBox("Plot on Y2 axis (right)")
        y2.setChecked(bool(st.get("y2", False)))
        form.addRow(y2)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if dlg.exec() != QDialog.Accepted:
            return
        self.report.props[f"trace:{tr}"] = json.dumps({"color": color[0], "style": ls.currentText(),
                                                       "width": lw.value(), "symbol": sym.currentText(),
                                                       "y2": y2.isChecked()})
        self.changed.emit()
        self.refresh()

    def axis_properties(self) -> None:
        p = self.report.props
        dlg = QDialog(self)
        dlg.setWindowTitle("Axis Properties")
        form = QFormLayout(dlg)
        edits = {}
        for key, label in (("xmin", "X min"), ("xmax", "X max"), ("xdiv", "X division"), ("ymin", "Y min"),
                           ("ymax", "Y max"), ("ydiv", "Y division"), ("y2min", "Y2 min"), ("y2max", "Y2 max"),
                           ("xlabel", "X label"), ("ylabel", "Y label"), ("y2label", "Y2 label")):
            e = QLineEdit(p.get(key, ""))
            e.setPlaceholderText("auto")
            form.addRow(label + ":", e)
            edits[key] = e
        checks = {}
        for key, label in (("xlog", "Logarithmic X"), ("ylog", "Logarithmic Y"), ("legend", "Show legend"),
                           ("solved_points", "Mark the solved frequencies of interpolating sweeps")):
            c = QCheckBox(label)
            c.setChecked(p.get(key, "True" if key in ("legend", "solved_points") else "False") == "True")
            form.addRow(c)
            checks[key] = c
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if dlg.exec() != QDialog.Accepted:
            return
        for k, e in edits.items():
            v = e.text().strip()
            if k not in ("xlabel", "ylabel", "y2label") and v:
                try:
                    float(v)
                except ValueError:
                    QMessageBox.warning(self, "Axis Properties", f"{k}: '{v}' is not a number")
                    return
            if v:
                p[k] = v
            else:
                p.pop(k, None)
        for k, c in checks.items():
            p[k] = str(c.isChecked())
        self.changed.emit()
        self.refresh()

    def _xy_plot(self) -> bool:
        """Line plot over frequency, passes or angle: markers, axis and trace properties."""
        return self.report.kind in ("Rectangular", "Monostatic RCS", "Antenna Parameters", "Emission", "Emission Angle", "TDR",
                                    "Radiation Pattern", "Near Field Line")

    def _polar(self) -> bool:
        """Radiation Pattern on polar axes: markers are angles in deg, the axes work in rad."""
        return self.report.kind == "Radiation Pattern" and not self._ff_rect()

    def _to_ax(self, v):
        return np.radians(v) if self._polar() else v

    def _from_ax(self, x: float) -> float:
        """Marker position (deg on the cut's angle range) of an axes x value."""
        if not self._polar():
            return float(x)
        d = float(np.degrees(x)) % 360
        if self.report.props.get("cut", "Phi") == "Phi" and d > 180:   # the Phi cut runs over -180..180
            d -= 360
        return d

    def _ff_rect(self) -> bool:
        return self.report.kind == "Radiation Pattern" and self.report.props.get("plot") == "Rectangular"

    def _plot_menu(self, ev) -> None:
        m = QMenu(self)
        if self._xy_plot():
            mk = m.addMenu("Marker")
            mk.addAction("Add Marker at Max", lambda: self.marker_at("max"))
            mk.addAction("Add Marker at Min", lambda: self.marker_at("min"))
            mk.addAction("Next Max", lambda: self.marker_at("next_max"))
            mk.addAction("Next Min", lambda: self.marker_at("next_min"))
            if ev.xdata is not None:
                mk.addAction("Add Marker Here", lambda x=self._from_ax(ev.xdata): self._add_marker(x))
            a = mk.addAction("Delta Markers (relative to m1)")
            a.setCheckable(True)
            a.setChecked(self.report.props.get("delta", "False") == "True")
            a.toggled.connect(lambda on: self._set_prop("delta", str(on)))
            if self.report.kind == "Radiation Pattern":
                mk.addAction("Beamwidth / Side Lobes...", self.bandwidth_marker)
            elif self.report.kind in ("Near Field Line", "Emission", "Emission Angle", "TDR"):
                pass                        # no bandwidth over a distance, of a spectrum or over time
            else:
                mk.addAction("Bandwidth...", self.bandwidth_marker)
            mk.addSeparator()
            mk.addAction("Clear All Markers", self._clear_markers)
        if self.report.kind == "Emission" and ev.xdata is not None and ev.xdata > 0:
            f = self.harmonic_at(float(ev.xdata) * 1e6)
            am = m.addMenu(f"At {f / 1e6:.4g} MHz")
            a = am.addAction("3D Radiation Pattern on the Model", lambda: self.plotAt.emit("pattern", self.sol.currentText(), f))
            a.setEnabled(bool(self.doc.design.spheres))
            if not self.doc.design.spheres:
                a.setText("3D Radiation Pattern on the Model (insert a far field setup first)")
            am.addAction("Emission over the Angle of the Turntable", lambda: self.plotAt.emit("angle", self.sol.currentText(), f))
            am.addAction("Emission by Direction (Polar Cuts)", lambda: self.plotAt.emit("cuts", self.sol.currentText(), f))
            am.addAction("Emission in 3D around the Model", lambda: self.plotAt.emit("emission3d", self.sol.currentText(), f))
            a = am.addAction("Magnetic Field over the Board", lambda: self.plotAt.emit("near", self.sol.currentText(), f))
            from . import site_fields
            why = site_fields.reason(self.doc, site_fields.MAGNETIC)
            a.setEnabled(not why)
            a.setToolTip(why)
            am.setToolTipsVisible(True)
            am.addAction("Set as Solution Frequency (for Current and Field Plots)...",
                         lambda: self.plotAt.emit("solve", self.sol.currentText(), f))
        if self.report.kind == "Near Field Line":
            if ev.xdata is not None:
                m.addAction("Skin Depth from Here (Exponential Fit)", lambda x=float(ev.xdata): self.skin_depth(x))
            m.addAction("Skin Depth (Exponential Fit in View)", self.skin_depth)
            if self.report.props.get("skin"):
                m.addAction("Clear Skin Depth", self.clear_skin_depth)
        if self._xy_plot() and not self._polar():
            m.addAction("Axis Properties...", self.axis_properties)
            m.addAction("Trace Properties...", self.trace_properties)
        m.addSeparator()
        m.addAction("Copy Image", self.copy_image)
        if theme.dark:
            m.addAction("Copy Image (White Background)", lambda: self.copy_image(white=True))
        m.addAction("Copy Data", self.copy_data)
        if self.fig is not None:
            m.addAction("Save Plot...", self.save_plot)
        m.addAction("Export...", self.export)
        m.addSeparator()
        m.addAction("Save As Template...", self.save_template)
        tm = m.addMenu("Apply Template")
        for name in sorted(_templates()):
            tm.addAction(name, lambda _=False, n=name: self.apply_template(n))
        if not _templates():
            tm.setEnabled(False)
        m.exec(QCursor.pos())

    def harmonic_at(self, f: float) -> float:
        """The strongest harmonic within 1 % of a frequency (Hz): neighbours on the screen differ by up to 40 dB."""
        try:
            r = self._data()[2]["emission"]
        except Exception:  # noqa: BLE001 - nothing solved: the frequency as it is
            return f
        k = np.flatnonzero(abs(r["freq"] / f - 1) <= 0.01)
        return float(r["freq"][k[np.argmax(r["Emission"][k])]]) if len(k) else f

    def _set_prop(self, k: str, v: str) -> None:
        self.report.props[k] = v
        self.changed.emit()
        self.refresh()

    def _add_marker(self, x: float) -> None:
        self.markers.append(float(x))
        self.report.props["markers"] = ",".join(f"{m:.10g}" for m in self.markers)
        self.changed.emit()
        self.refresh()

    def marker_at(self, what: str) -> None:
        """Add Marker > Max / Min / Next Max / Next Min on the selected trace."""
        tr = self._selected_trace()
        if tr is None:
            return
        if self._family_x():
            hit = next(((c[2], c[3]) for c in self._family_x_curves()[1] if c[0] == tr), None)
            if hit is None:
                return
            xs, y = hit
        else:
            xs, y = self._trace_xy(tr)
        if what in ("max", "min"):
            k = int(np.argmax(y) if what == "max" else np.argmin(y))
        else:
            cand = peaks(y, minimum=(what == "next_min"))
            last = self.markers[-1] if self.markers else -np.inf
            cand = [i for i in cand if xs[i] > last + 1e-12 * max(1.0, abs(last) if np.isfinite(last) else 1.0)]
            if not cand:
                self.info.setText("No further peak to the right of the last marker")
                return
            k = int(cand[0])
        self._add_marker(float(xs[k]))

    def bandwidth_marker(self) -> None:
        tr = self._selected_trace()
        if tr is None:
            return
        if self.report.kind == "Radiation Pattern":
            # beamwidth (opening angle) of the main lobe: the level below the maximum, -3 dB = half power
            lvl, ok = QInputDialog.getDouble(self, "Beamwidth", f"Level below the maximum of {tr} (dB):",
                                             float(self.report.props.get("bw_level", "-3")), -1e3, 0, 2)
        else:
            lvl, ok = QInputDialog.getDouble(self, "Bandwidth", f"Level for {split_trace(tr)[0]}:",
                                             float(self.report.props.get("bw_level", "-10")), -1e9, 1e9, 3)
        if not ok:
            return
        self.report.props["bandwidth"] = tr
        self.report.props["bw_level"] = f"{lvl:g}"
        self.changed.emit()
        self.refresh()

    def copy_image(self, white: bool = False) -> None:
        if self.fig is None:
            return
        with self._export_drawing(white=white):
            QApplication.clipboard().setImage(self.canvas.grab().toImage())
        self.info.setText("Plot copied to the clipboard" + (" with a white background" if white else ""))

    def _export_curves(self) -> tuple[str, list[tuple[str, np.ndarray, np.ndarray]]]:
        """(x label, [(column name, x, y)]): exactly the curves of the report as drawn, in the units of
        its axes (GHz, deg, ...), for Copy Data and Export."""
        p = self.report.props
        kind = self.report.kind
        if kind == "3D Polar Plot":
            raise RuntimeError("A 3D polar plot has no curves to export; export a Radiation Pattern cut "
                               "or the plot as PNG")
        if kind == "Emission Pattern":
            from . import emission_view as EV
            many = len(EV.cuts_of(self.report)) > 1
            return "Angle [deg]", [(f"{tr} [{EV.rep_unit(self.report)}]" + (f"  {cut}" if many else ""), x, y)
                                   for cut in EV.cuts_of(self.report) for tr, x, y in self.cut_curves(cut)]
        if kind == "Radiation Pattern":
            variations = self._ff_variations()
            q = self._ff(variations[0][1])
            other = "Theta" if p.get("cut", "Phi") == "Phi" else "Phi"
            curves = []
            qt = self._ff_tuned(q) if self._tuned() and len(variations) == 1 else None  # the tuned cut, as drawn
            for tr in self.report.traces:
                for suffix, root in variations:
                    qv = self._ff(root)
                    if ff_trace(tr)[1] in qv:
                        ang, y = self._ff_cut(qv, tr)
                        curves.append((with_unit(self.doc, tr) + suffix, np.degrees(ang), y))
                if qt is not None and ff_trace(tr)[1] in qt:
                    from .tuning import tuning_state
                    ang, y = self._ff_cut(qt, tr)
                    curves.append((with_unit(self.doc, tr) + tuning_state(self.doc).label(), np.degrees(ang), y))
            return (p.get("xlabel") if self._ff_rect() else None) or f"{other} [deg]", curves
        if kind.startswith("Monostatic RCS"):
            xl, _, cols, _ = self._rcs_curves()
            return ((p.get("xlabel") if kind != "Monostatic RCS Table" else None) or xl,
                    [(tr + (" [dBsm]" if tr.startswith(("dB10", "dBsm")) else " [m²]"), f, y) for tr, f, y in cols])
        if kind == EIGEN_KIND:
            n, cols = self._eigen_series()
            return "Mode", [(h, n.astype(float), y) for h, y in cols]
        if kind == "Near Field Line":
            x, xl, cols, _ = self._near_series()
            out = [(with_unit(self.doc, self._near_label(tr)), x, y) for tr, y in cols]
            skin = self._near_skin(x, cols)
            if skin is not None and not isinstance(skin[1], str):
                out.append((f"fit {skin[0]} delta={skin[1]['delta']:.6g} {self.doc.design.units}",
                            skin[1]["x"], skin[1]["y"]))
            return xl, out
        if self._family_x():
            xl, cs, _ = self._family_x_curves()
            return ((p.get("xlabel") if kind != "Data Table" else None) or xl,
                    [(with_unit(self.doc, tr) + ("  " + g if g else ""), xs, y) for tr, g, xs, y in cs])
        _, _, data = self._data()
        xlabel = self._x_axis(data)[1]
        variations = self._variations()
        curves = []
        if kind == "Smith Chart":
            for tr, suffix, root in [(t, s, r) for t in self.report.traces for s, r in variations]:
                m = re.match(r"^\s*(?:\w+\()?S\((\d+),(\d+)\)\)?\s*$", tr)
                if not m:
                    continue
                d = data if root is None else self._sol_data(None, root)
                g = d["S"][:, int(m.group(1)) - 1, int(m.group(2)) - 1]
                xs = x_axis(d)[0]
                name = f"S({m.group(1)},{m.group(2)})" + suffix
                curves += [(f"re({name})", xs, g.real), (f"im({name})", xs, g.imag)]
            return xlabel, curves
        from .tuning import TUNED
        plain = []
        for tr in self.report.traces:
            for suffix, root in variations:
                try:
                    xs, y = self._trace_xy(tr, root)
                except Exception:  # noqa: BLE001
                    if root != TUNED:
                        raise
                    continue
                curves.append((with_unit(self.doc, tr) + suffix, xs, y))
                plain.append((tr + suffix, xs, y))
            edges = self._range(tr)
            if edges is not None:
                curves += [(f"{with_unit(self.doc, tr)}  {s}", edges[0], e) for s, e in edges[1].items()]
        if kind == "Rectangular":
            curves += [(label, x, y) for _, label, x, y in self._goal_lines()]
        band = self._ringing_band(plain, data)
        if band is not None:                    # the outer edge of the light red area
            every = "AllAngles" if any(c[0].endswith("AllAngles") for c in plain) else ""
            under = band[0].startswith("Margin")
            curves.append((f"Margin{every}-Ringing{every} [dB]" if under else f"Emission{every}+Ringing{every} [dBµV/m]", band[1], band[2 if under else 3]))
        if kind not in ("Data Table", "Antenna Parameters Table", "Emission Table", "TDR Table"):
            xlabel = p.get("xlabel") or xlabel
        return xlabel, curves

    def _export_rows(self) -> tuple[list[str], list[list[float]]]:
        """Header and rows of the exported data: one x column when all curves share their x values,
        an x column per curve otherwise (each curve is written with the points it is drawn with)."""
        xlabel, curves = self._export_curves()
        if not curves:
            raise RuntimeError("The report has no traces with data to export")
        x0 = curves[0][1]
        if all(len(c[1]) == len(x0) and np.allclose(c[1], x0, equal_nan=True) for c in curves):
            cols = [x0] + [c[2] for c in curves]
            header = [xlabel] + [c[0] for c in curves]
        else:
            cols = [a for c in curves for a in (c[1], c[2])]
            header = [h for c in curves for h in (f"{xlabel} ({c[0]})", c[0])]
        n = max(len(c) for c in cols)
        rows = [[float(np.real(c[r])) if r < len(c) else np.nan for c in cols] for r in range(n)]
        return header, rows

    def copy_data(self) -> None:
        try:
            header, rows = self._export_rows()
        except Exception as e:  # noqa: BLE001
            self.info.setText(theme.css(f"<span style='color:#c0392b'>Copy Data: {e}</span>"))
            return
        lines = ["\t".join(header)]
        lines += ["\t".join("" if np.isnan(v) else f"{v:.10g}" for v in r) for r in rows]
        QApplication.clipboard().setText("\n".join(lines))
        self.info.setText(f"{len(rows)} rows of {len(header)} columns copied to the clipboard")
        self.info.setText("Data copied to the clipboard (tab separated)")

    def save_template(self) -> None:
        name, ok = QInputDialog.getText(self, "Report Template", "Template name:", text=self.report.name)
        if not ok or not name.strip():
            return
        t = _templates()
        t[name.strip()] = {"kind": self.report.kind, "traces": [split_trace(x)[0] for x in self.report.traces],
                           "props": {k: v for k, v in self.report.props.items() if k not in ("markers",)}}
        QSettings("Hertzon", "Hertzon").setValue("report_templates", json.dumps(t))
        self.info.setText(f"Template '{name.strip()}' saved")

    def apply_template(self, name: str) -> None:
        t = _templates().get(name)
        if not t:
            return
        self.report.traces = list(t.get("traces", []))
        self.report.props.update(t.get("props", {}))
        self.changed.emit()
        self.refresh()

    def setup_of_emission(self) -> dict:
        """The settings of the emission setup of the report."""
        name = self.report.props.get("emission") or (self.doc.design.emissions[0].name if self.doc.design.emissions else "")
        return next((e.props for e in self.doc.design.emissions if e.name == name), {})

    def shown_trace(self, tr: str) -> str:
        """The name of a trace in the legend: the limit line with its standard and where it applies."""
        limit = self.setup_of_emission().get("Limit", "None") if tr == "Limit" and self.report.kind.startswith("Emission") else "None"
        return tr if limit in ("None", "Custom") else f"Limit: {limit_name(limit)}"

    def emission_cut(self, cut: str) -> dict:
        """The data of a cut of an emission pattern report."""
        from . import emission_view as EV
        cache, key = self.__dict__.setdefault("_cache", {}), ("cut", self.sol.currentText(), cut)
        if key not in cache:
            name = self.report.props.get("emission") or (self.doc.design.emissions[0].name if self.doc.design.emissions else "")
            t = self.report.props.get("freq")
            r = load_emission(self.doc, self.sol.currentText(), name, raw=True)
            cache[key] = EV.cut_data(r, self.doc.evaluator().freq(t) if t else None, cut)
        return cache[key]

    def cut_curves(self, cut: str) -> list[tuple[str, np.ndarray, np.ndarray]]:
        """(trace, angle in deg, value in the unit of the scale) of a cut as drawn; "Measured": the fixed angles of a measurement."""
        from . import emission_view as EV
        data = self.emission_cut(cut)
        size = (lambda v: 10 ** (v / 20)) if EV.rep_unit(self.report) == EV.SCALES[0] else (lambda v: v)
        out = [(tr, data["freq"], size(np.asarray(eval_expr(data, split_trace(tr)[0], self._outvars()), float))) for tr in self.report.traces]
        out = [c for c in out if np.any(np.isfinite(c[2]))]
        if data["measured"] is not None:
            out.append(("Measured", data["measured"][0], size(data["measured"][1])))
        return out

    def _trace_xy(self, tr: str, root=None):
        if self.report.kind == "Near Field Line":
            x, _, cols, _ = self._near_series()
            y = next((v for t, v in cols if t == tr), None)
            if y is None:
                raise RuntimeError(f"No near field trace {tr}")
            return x, y
        if self.report.kind == "Radiation Pattern":
            ang, y = self._ff_cut(self._ff(root), tr)
            return np.degrees(ang), y
        if self.report.kind.startswith("Monostatic RCS"):
            _, _, cols, _ = self._rcs_curves()
            hit = next(((f, y) for name, f, y in cols if name == tr or name.startswith(tr + "  ")), None)
            if hit is None:
                raise RuntimeError(f"No data for '{tr}'")
            return hit
        expr, sol = split_trace(tr)
        from .calc_bridge import field_names_in
        if field_names_in(self.doc.design, expr):
            from .tuning import TUNED
            if root == TUNED or self._xvar():
                raise RuntimeError("the tuning model has no field values")
            return self._field_trace(expr, sol, root)
        data = self._sol_data(sol, root)
        if self.report.kind == "Emission" and expr == "Limit":       # with its steps, not only at the harmonics
            from ..solver import emission as EM
            xs = x_axis(data)[0]
            f = np.unique(np.r_[np.geomspace(xs[0] * 1e6, xs[-1] * 1e6, 1001), 230e6, 230.001e6, 1e9, 1.000001e9])
            f = f[(f >= xs[0] * 1e6) & (f <= xs[-1] * 1e6)]
            es = data["setup"]
            return f / 1e6, EM.limit_line(es.props, self.doc.evaluator().length(es.props["Distance"]), f)
        v = eval_expr(data, expr, self._outvars())
        return rising(self._x_axis(data)[0], np.abs(v) if np.iscomplexobj(v) else v.astype(float))

    def _solved_x(self, tr: str, root=None):
        """x values of the frequencies an interpolating sweep solved directly (its support points), when the
        trace is drawn over frequency from such a sweep; else None."""
        from .tuning import TUNED
        if root == TUNED or self.report.kind in ("Near Field Line", "Radiation Pattern") \
                or self.report.kind.startswith("Monostatic RCS"):
            return None
        try:
            expr, sol = split_trace(tr)
            from .calc_bridge import field_names_in
            if field_names_in(self.doc.design, expr):
                return None
            data = self._sol_data(sol, root)
        except Exception:  # noqa: BLE001
            return None
        if data.get("xaxis") in ("Pass", "Variable", "Time") or data.get("solved") is None:
            return None
        f, sf = np.asarray(data["freq"], float), np.asarray(data["solved"], float)
        if len(sf) == 0 or len(sf) >= len(f):
            return None                     # every point solved (discrete sweep, single frequency)
        return np.sort(self._x_axis({**data, "freq": sf})[0])

    def _field_trace(self, expr: str, sol: str | None, root=None):
        """A trace with values of the Fields Calculator: each named value at every frequency with saved
        fields (S, Y, Z of the trace are taken at those frequencies)."""
        from .calc_bridge import field_names_in, over_frequency, vector_parts
        cache = self.__dict__.setdefault("_cache", {})
        key = sol or self.sol.currentText()
        st, _, data = load_solution(self.doc, key, root)
        port = int(self.report.props.get("port", "1") or 1)
        names = dict(_FUNCS)
        f = None
        expr, parts = vector_parts(self.doc, expr)          # mag(Spp), x(Spp): computed by the calculator
        for n, src in [(n, n) for n in field_names_in(self.doc.design, expr)] + list(parts.items()):
            ck = ("field", src, key, root, port)
            if ck not in cache:
                cache[ck] = over_frequency(self.doc, src, key, port, store=st if root is not None else None)
            f, names[n] = cache[ck]
        names.update({"Freq": f, "pi": np.pi, "j": 1j})
        if data is not None and re.search(r"\b(S|Y|Z|VSWR)\s*\(", expr):
            idx = [int(np.argmin(np.abs(data["freq"] - x))) for x in f]
            sub = {**data, "freq": data["freq"][idx], **{k: v[idx] for k, v in data.items()
                                                       if isinstance(v, np.ndarray) and v.shape[:1] == data["freq"].shape}}
            for k in ("S", "Y", "Z", "VSWR"):
                names[k] = (lambda k=k: lambda *a: eval_expr(sub, f"{k}({','.join(map(str, a))})"))()
        v = np.asarray(_ast_eval(expr, names)) * np.ones(len(f))
        return rising(FreqAxis(f, self._wavelength()).x(f), np.abs(v) if np.iscomplexobj(v) else v.astype(float))

    def _sol_data(self, sol: str | None, root=None):
        cache = self.__dict__.setdefault("_cache", {})
        key = sol or self.sol.currentText()
        from .tuning import TUNED, tuning_state
        if root is None and self._xvar():
            if (key, TUNED, "x") not in cache:          # follows the sliders: dropped on a tuning refresh
                cache[key, TUNED, "x"] = self._xvar_data(key)
            return cache[key, TUNED, "x"]
        if root == TUNED:
            if (key, TUNED) not in cache:
                if self.report.kind in ANTENNA_KINDS:
                    cache[key, TUNED] = self._antenna_tuned(key, self._sol_data(sol))
                else:
                    cache[key, TUNED] = with_pairs(tuning_state(self.doc).data(self._sol_data(sol)), self.doc.design)
            return cache[key, TUNED]
        if (key, root) not in cache:
            if self.report.kind in ANTENNA_KINDS:
                cache[key, root] = load_antenna(self.doc, key, self._sphere_name(), root)
                return cache[key, root]
            if self.report.kind in EMISSION_KINDS:
                from . import emission_view as EV
                name = self.report.props.get("emission") or (self.doc.design.emissions[0].name if self.doc.design.emissions else "")
                at = None
                if self.report.kind == "Emission Pattern":
                    return self.emission_cut(EV.cuts_of(self.report)[0])
                if self.report.kind == "Emission Angle":
                    ev, t, h = self.doc.evaluator(), self.report.props.get("freq"), self.report.props.get("height")
                    at = (ev.freq(t) if t else None, ev.length(h) if h else None)
                cache[key, root] = load_emission(self.doc, key, name, self.report.kind == "Emission Table", at)
                return cache[key, root]
            if self.report.kind in TDR_KINDS:
                cache[key, root] = load_tdr(self.doc, key, self.report.props.get("reference", ""), root)
                return cache[key, root]
            _, _, data = load_solution(self.doc, key, root)
            if data is None:
                raise RuntimeError(f"No solution data for '{key}'")
            cache[key, root] = data
        return cache[key, root]

    def _update_marker_table(self, rows: list[list[str]], header: list[str]) -> None:
        self.mtable.setVisible(bool(rows))
        self.mtable.clear()
        self.mtable.setColumnCount(len(header))
        self.mtable.setHorizontalHeaderLabels(header)
        self.mtable.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                self.mtable.setItem(r, c, QTableWidgetItem(v))

    # ---- drawing ------------------------------------------------------------------------------------
    def refresh(self, keep_cache: bool = False) -> None:
        """Draw the report again; keep_cache: only the tuned curves changed (the stored data are kept)."""
        from .tuning import TUNED
        cache = getattr(self, "_cache", {}) if keep_cache else {}
        self._cache = {k: v for k, v in cache.items() if not (isinstance(k, tuple) and TUNED in k)}
        self._tuned_shown = self._tuned()
        self._tuned_err = ""
        self.traces.clear()
        self.traces.addItems(self.report.traces)
        if getattr(self, "xvar", None) is not None and self._family():
            self._fill_family_xaxis()       # the traces (x axis choices) or the variations may have changed
        if self.report.kind == "Near Field Line":
            self._nf_update_phase_row()
        try:
            self._draw()
        except Exception as e:  # noqa: BLE001
            self.info.setText(theme.css(f"<span style='color:#c0392b'>{e}</span>"))
            if self.report.kind in TDR_KINDS:
                self._no_tdr(str(e))
            self._show_migrated()
            return
        if self._tuned_err:
            self.info.setText(self.info.text() + theme.css(f"  <span style='color:#b36b00'>No tuned curve: "
                                                           f"{self._tuned_err}"
                              "</span>"))
        self._show_migrated()
        self._mark_outdated()

    def _no_tdr(self, why: str) -> None:
        """A sweep that gives no TDR: no curve of an earlier solution stays, and the reason stands in its place."""
        if self.fig is None:
            self.table.setRowCount(0)
            self.table.setColumnCount(0)
            return
        import textwrap
        self.fig.clear()
        self.fig.text(0.5, 0.5, textwrap.fill(why, 70), ha="center", va="center", fontsize=10, color=theme.ink("#c0392b"))
        self._update_marker_table([], [])
        self.canvas.draw_idle()

    def _tdr_text(self, data: dict) -> str:
        """What the trace resolves, in words."""
        r = data["tdr"]
        rise = r["rise"] * 1e12
        ends = [t for t in self.report.traces if np.any(np.isinf(self._trace_xy(t, self._variations()[0][1])[1]))]
        return (f"{data['points']} frequencies up to {data['stop'] / 1e9:.6g} GHz: rise time {rise:.3g} ps (10 to 90 %). What "
                f"is shorter than about {rise / 2:.3g} ps one way shows less than its full step; a higher stop frequency resolves "
                f"more. The time is there and back. All ports refer to {r['zref']:.6g} ohm. Later sections also show the "
                "reflections of the ones before them."
                + (f" {', '.join(ends)}: an open end, infinite." if ends else ""))

    def _draw(self) -> None:
        """Draw the report into its figure, table or 3D view."""
        theme.style_plots()          # a library imported since the last drawing may have set other colours
        self._has_solved = self._red = False
        if self.report.kind in ("Radiation Pattern", "3D Polar Plot"):
            self._draw_ff()
        elif self.report.kind.startswith("Monostatic RCS"):
            self._draw_rcs()
        elif self.report.kind == "Near Field Line":
            self._draw_near()
        elif self.report.kind == EIGEN_KIND:
            self._draw_eigen()
        elif self.report.kind in ("Data Table", "Antenna Parameters Table", "Emission Table", "TDR Table"):
            self._draw_table()
        elif self.report.kind == "Smith Chart":
            self._draw_smith()
        elif self.report.kind == "Emission Pattern":
            from . import emission_view
            emission_view.draw(self)
        else:
            self._draw_rect()
        self._title_note()

    @contextlib.contextmanager
    def _export_drawing(self, white: bool = False, preset=None, change: bool = False, hide=()):
        """The figure drawn for a saved or copied picture, with the axis ranges it has on screen: in the light
        colours for a white background (an explicit choice on the dark theme) or a template for a paper.
        change: the caller alters the figure; hide: parts left out of the picture ("title", "legend", "markers",
        "bandwidth", "solved_points"). The plot on screen is drawn again afterwards."""
        from .figure_export import fit_to_preset, paper_settings
        light = theme.dark and (white or preset is not None)
        with paper_settings(preset):
            if not (light or preset is not None or change or hide):
                yield
                return
        view = [(a.get_xlim(), a.get_ylim()) for a in self.fig.axes]
        info, face, size = self.info.text(), self.fig.get_facecolor(), self.fig.get_size_inches().copy()

        def draw() -> None:
            self._draw()
            self._mark_outdated()
            for a, (x, y) in zip(self.fig.axes, view):
                a.set_xlim(x)
                a.set_ylim(y)
                if "title" in self._hidden:
                    a.set_title("")
                if "legend" in self._hidden and a.get_legend() is not None:
                    a.get_legend().remove()

        try:
            with theme.light_plots() if light else contextlib.nullcontext(), paper_settings(preset):
                if light or preset is not None:
                    self.fig.set_facecolor("white")
                self._hidden = frozenset(hide)
                draw()
                if preset is not None:
                    fit_to_preset(self.fig, preset)
                else:
                    self.canvas.draw()
                yield
        finally:
            self._hidden = frozenset()
            self.fig.set_size_inches(size, forward=False)
            self.fig.set_facecolor(face)
            draw()
            self.canvas.draw()
            self.info.setText(info)

    def _show_migrated(self) -> None:
        """The traces of an old report changed on loading (envelope -> mag, inst -> re)."""
        if self._migrated:
            self.info.setText(self.info.text() + theme.css("  <span style='color:#b36b00'>") + "; ".join(self._migrated)
                              + "</span>")

    def _mark_outdated(self) -> None:
        from .trees import solution_state
        setup = self.sol.currentText().split(" : ")[0].strip()
        if setup and not self._family() and solution_state(self.doc, setup) == "outdated":
            self.info.setText(theme.css("<span style='color:#b36b00'><b>Outdated:</b> the model or setup changed "
                                        "after this "
                              "solution was computed. Analyze again.</span>  ") + self.info.text())
            try:
                for ax in self.fig.axes[:1]:
                    ax.set_title(ax.get_title() + "  [outdated]", color=theme.ink("#b36b00"), fontsize=10)
                self.canvas.draw_idle()
            except Exception:  # noqa: BLE001
                pass

    def _sphere_name(self) -> str:
        sph = getattr(self, "sphere", None)
        return (sph.currentText() if sph is not None else "") or self.report.props.get("sphere") or \
            (self.doc.design.spheres[0].name if self.doc.design.spheres else "")

    def _data(self):
        if not self.doc.project.path:
            raise RuntimeError("Save and analyze the project first")
        if self.report.kind in ANTENNA_KINDS + EMISSION_KINDS + TDR_KINDS:
            from ..solver.results import _safe
            setup, _, sol = [x.strip() for x in self.sol.currentText().partition(":")]
            root = self._variations()[0][1] if self._family() else None
            st = ResultStore(result_dir(self.doc, setup) if root is None else root / _safe(setup))
            return st, sol, self._sol_data(None, root)
        if self._xvar():
            st, sol, _ = load_solution(self.doc, self.sol.currentText(), None)
            return st, sol, self._sol_data(None)
        st, sol, data = load_solution(self.doc, self.sol.currentText(), self._variations()[0][1])
        if data is None:
            raise RuntimeError(f"No solution data for '{self.sol.currentText()}'")
        return st, sol, data

    def _units_label(self, traces: list[str]) -> str:
        """y axis label: the unit of the traces ('[dB]'), the trace itself when it is the only one."""
        units = [trace_unit(self.doc, t) for t in traces]
        if len(traces) == 1 and units[0]:
            return f"{traces[0]} [{units[0]}]"
        return unit_label(units)

    def _draw_markers(self, ax, curves: list, unit: str, xlabel: str) -> None:
        """markers m1, m2, ... (delta markers relative to m1, bandwidth) on the curves
        (trace, x, y, axes, colour), with the marker table."""
        p = self.report.props
        delta = p.get("delta", "False") == "True"
        A = self._to_ax
        rows = []
        hidden = self._hidden                     # left out of a saved picture (Save Plot)
        markers = [] if "markers" in hidden else self.markers
        for n, mk in enumerate(markers, start=1):
            row = [f"m{n}", f"{mk:.6g}{unit}"]
            for tr, xs, y, target, col in curves:
                if len(xs) == 0:
                    row.append("")
                    continue
                yi = float(np.interp(mk, xs, y))
                target.plot([A(mk)], [yi], "v", color=col, ms=7)
                row.append(f"{yi:.5g}")
                if tr == curves[0][0]:
                    target.annotate(f"m{n}", (A(mk), yi), textcoords="offset points", xytext=(4, 6), fontsize=8,
                                    bbox=dict(boxstyle="round", fc=theme.paper("#ffffe0"), ec=theme.line("#999999")))
            ax.axvline(A(mk), color=theme.ink("#888"), lw=0.6, ls=":")
            rows.append(row)
        if delta and len(rows) > 1:
            base = markers[0]
            for n, mk in enumerate(markers[1:], start=2):
                row = [f"d(m{n},m1)", f"{mk - base:.6g}{unit}"]
                for tr, xs, y, target, col in curves:
                    row.append(f"{np.interp(mk, xs, y) - np.interp(base, xs, y):.5g}" if len(xs) else "")
                rows.append(row)
        bw = None if "bandwidth" in hidden else p.get("bandwidth")
        if bw and self.report.kind == "Radiation Pattern":
            for tr, xs, y, target, col in curves:
                if tr == bw:
                    rows += self._beam_rows(tr, xs, y, target, float(p.get("bw_level", "-3")))
        elif bw:
            for tr, xs, y, target, col in curves:
                if tr != bw:
                    continue
                lvl = float(p.get("bw_level", "-10"))
                res = bandwidth(xs, y, lvl)
                target.axhline(lvl, color=theme.ink("#c0392b"), lw=0.8, ls="--")
                if res:
                    lo, hi, c = res
                    target.axvspan(lo, hi, color=theme.ink("#c0392b"), alpha=0.08)
                    rel = (hi - lo) / c * 100 if c else 0.0
                    rows.append([f"BW @ {lvl:g}", f"{lo:.6g} .. {hi:.6g}{unit}",
                                 f"BW {hi - lo:.5g}{unit}  ({rel:.3g} %)", f"centre {c:.6g}{unit}"])
                else:
                    rows.append([f"BW @ {lvl:g}", "level not reached"])
        hdr = ["Name", xlabel] + [c[0] for c in curves]
        if rows and len(rows[-1]) != len(hdr):
            hdr = hdr + [""] * max(0, max(len(r) for r in rows) - len(hdr))
        self._update_marker_table(rows, hdr)

    def _beam_rows(self, tr: str, xs, y, ax, rel: float) -> list[list[str]]:
        """Beamwidth (opening angle) and side lobe level of one pattern trace, drawn and as table rows."""
        b = beamwidth(xs, y, rel)
        if b is None:
            return []
        A = self._to_ax
        lvl = b["max"] + rel
        if self._polar():
            ax.plot(np.linspace(0, 2 * np.pi, 361), np.full(361, lvl), color=theme.ink("#c0392b"), lw=0.8, ls="--")
        else:
            ax.axhline(lvl, color=theme.ink("#c0392b"), lw=0.8, ls="--")
        for a in (b["lo"], b["hi"]):
            ax.axvline(A(a), color=theme.ink("#c0392b"), lw=0.9)
        rows = [[f"BW @ {rel:g} dB", f"{b['width']:.4g} deg" + ("  (lobe reaches the end of the cut)"
                                                               if b["open"] else ""),
                 f"{b['lo']:.4g} .. {b['hi']:.4g} deg", f"max {b['max']:.4g} at {b['max_at']:.4g} deg"]]
        if "sll" in b:
            rows.append(["Side lobe", f"{b['sll']:.4g} dB", f"at {b['sll_at']:.4g} deg", tr])
        return rows

    def _draw_rect(self) -> None:
        if self._family_x():
            self._draw_family_x()
            return
        st, sol, data = self._data()
        p = self.report.props
        self.fig.clear()
        ax = self.fig.add_subplot(111)
        ax2 = None
        _, xlabel, unit = self._x_axis(data)
        unit = f" {unit}" if unit else ""
        passes = data.get("xaxis") == "Pass"
        var = data.get("xaxis") == "Variable"
        LS = {"Solid": "-", "Dashed": "--", "Dotted": ":", "Dash-Dot": "-."}
        SYM = {"None": None, "Circle": "o", "Square": "s", "Triangle": "^", "Cross": "x"}
        curves = []
        variations = self._variations()
        from .tuning import TUNED
        tuned = any(r == TUNED for _, r in variations)
        colors: dict[str, str] = {}
        extra = []                              # (values, axes) of ranges and goals
        for tr, suffix, root in [(t, s, r) for t in self.report.traces for s, r in variations]:
            if root == TUNED:
                try:
                    xs, y = self._trace_xy(tr, root)
                except Exception as e:  # noqa: BLE001
                    self._tuned_err = str(e)    # a quantity the tuning model does not have (fields)
                    continue
            else:
                xs, y = self._trace_xy(tr, root)
            stl = self._style(tr)
            if tuned:                           # the solved curve dashed, the tuned one solid in its colour
                stl = dict(stl, style="Dashed" if root is None else "Solid")
                if root == TUNED and tr in colors:
                    stl["color"] = colors[tr]
            elif len(variations) > 1 and not self._random():
                stl = {k: v for k, v in stl.items() if k != "color"}     # one colour per variation
            target = ax
            if stl.get("y2"):
                if ax2 is None:
                    ax2 = ax.twinx()
                target = ax2
            kw = dict(label=self.shown_trace(tr) + suffix + ("  [Y2]" if stl.get("y2") else ""), linestyle=LS.get(stl.get("style", "Solid"), "-"),
                      linewidth=float(stl.get("width", 1.5)))
            if stl.get("color"):
                kw["color"] = stl["color"]
            mk = SYM.get(stl.get("symbol", "None"))
            if mk is None and (len(xs) < 3 or passes):
                mk = "o"
            if tuned and root is None:
                kw["alpha"] = 0.55
            sample = self._sample_style(tr, suffix, variations, colors, target)
            line, = target.plot(xs, y, marker=mk, **{**kw, **sample})
            sx = self._solved_x(tr, root) if p.get("solved_points", "True") == "True" and not sample else None
            self._has_solved = self._has_solved or sx is not None
            if "solved_points" in self._hidden:
                sx = None
            if sx is not None:      # the frequencies an interpolating sweep solved: open circles on its curve
                target.plot(sx, np.interp(sx, xs, y), linestyle="none", marker="o", markersize=4,
                            markerfacecolor="none", markeredgewidth=1.0, color=line.get_color(),
                            alpha=kw.get("alpha", 1.0), label="_nolegend_")
            colors.setdefault(tr, line.get_color())
            curves.append((tr + suffix, xs, y, target, line.get_color()))
            edges = self._range(tr) if root is not None and root != TUNED else None
            if edges is not None and edges[1]:
                extra += [(e, target) for e in edges[1].values()]
                self._draw_range(tr, target, line.get_color(), edges[0], y, edges[1])
        for tr, label, x, y in self._goal_lines():
            target = ax2 if self._style(tr).get("y2") and ax2 is not None else ax
            target.plot(x, y, color=theme.ink("#c0392b"), lw=1.6, ls="--", label=label)
            extra.append((y, target))
        band = self._ringing_band([c[:3] for c in curves], data)
        self._red = band is not None
        if self._red:                           # under the curves, in the light red of a warning
            name, xs, lo, hi = band
            r, most = data["emission"], (hi - lo).max()
            # at the frequency of the report, or at any; more than the allowance where a corner time lowers the edges
            most = f"{most:.3g}" if "angle" in data else f"up to {most:.3g}" if r["round"] else f"{r['ringing']:.3g}"
            next(c[3] for c in curves if c[0] == name).fill_between(xs, lo, hi, color=theme.ink("#c0392b"), alpha=0.14, lw=0, zorder=1,
                                                                    label=f"Ringing can add {most} dB")
        self._draw_markers(ax, curves, unit, xlabel)
        if passes:
            from matplotlib.ticker import MaxNLocator
            ax.xaxis.set_major_locator(MaxNLocator(integer=True))
        if self.report.props.get("ylog") != "True":
            for a in (ax, ax2):
                if a is not None:
                    flat_ylim(a, [c[2] for c in curves if c[3] is a] + [y for y, t in extra if t is a])
        if self.report.kind == "Emission":              # the zeros between the harmonics are not the subject
            top = max(np.nanmax(c[2]) for c in curves if np.any(np.isfinite(c[2]))) if curves else 60.0
            high = top if band is None else max(top, np.nanmax(band[3]))
            ax.set_ylim(max(ax.get_ylim()[0], top - 80), high + 6)
        if self.report.kind == "TDR":                   # an open end runs to infinity: the line stays readable
            top = 4 * data["tdr"]["zref"]
            if any(np.nanmax(c[2]) > 2.5 * top for c in curves if c[3] is ax and len(c[2])):
                ax.set_ylim(0, top)
        if self.report.kind == "Emission Angle":
            from matplotlib.ticker import MultipleLocator
            top = max(np.nanmax(c[2]) for c in curves if np.any(np.isfinite(c[2]))) if curves else 60.0
            ax.set_ylim(max(ax.get_ylim()[0], top - 50), ax.get_ylim()[1])
            ax.set_xlim(0, 360)
            ax.xaxis.set_major_locator(MultipleLocator(45))
            at = data["angle"]["measured"]
            if at is not None:                          # what the measurement sees of the curves
                for n, c in enumerate(c for c in curves if c[0].startswith("Emission") and c[0] != "EmissionAllAngles"):
                    c[3].plot(at, np.interp(at, c[1], c[2]), "o", color=c[4], ms=6, label="Measured angles" if n == 0 else "_nolegend_")
                for x in at if len(at) <= 24 else ():
                    ax.axvline(x, color=theme.ink("#c0392b"), lw=0.8, ls=":")
        self._apply_axes(ax, ax2)
        if self.report.kind == "Emission" and p.get("xlog") == "True" and not p.get("xdiv"):      # 30, 50, 100 ... MHz
            from matplotlib.ticker import FixedLocator, FuncFormatter, NullFormatter
            ax.xaxis.set_major_locator(FixedLocator([30, 50, 100, 200, 300, 500, 1000, 2000, 3000, 6000]))
            ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
            ax.xaxis.set_minor_formatter(NullFormatter())
        ax.set_xlabel(p.get("xlabel") or xlabel)
        y1 = [t for t in self.report.traces if not self._style(t).get("y2")]
        y2 = [t for t in self.report.traces if self._style(t).get("y2")]
        ax.set_ylabel(p.get("ylabel") or self._units_label(y1))
        if ax2 is not None:
            ax2.set_ylabel(p.get("y2label") or self._units_label(y2))
        ax.grid(True, alpha=0.4)
        if p.get("legend", "True") == "True":
            hs, ls = ax.get_legend_handles_labels()
            if ax2 is not None:
                h2, l2 = ax2.get_legend_handles_labels()
                hs, ls = hs + h2, ls + l2
            ax.legend(hs, ls, loc="best", fontsize=8)
        title = f"{self.report.name}   ({self.sol.currentText()})"
        if "angle" in data:
            title += f"   at {data['angle']['freq'] / 1e6:.6g} MHz"
        elif var:      # the solved value (dashed) and the slider value (solid) of the variable
            for a, b in data["warn"]:     # the outer part of the range: lower accuracy (as on the slider)
                ax.axvspan(min(a, b), max(a, b), color=theme.ink("#b36b00"), alpha=0.07, lw=0)
            ax.axvline(data["x0"], color=theme.ink("#777"), lw=1.0, ls="--", alpha=0.7)
            if data["xnow"] != data["x0"]:
                ax.axvline(data["xnow"], color=theme.ink("#777"), lw=1.0, alpha=0.7)
            title += f"   at {freq_text(data['at'])}" + (f"   ({', '.join(data['others'])})" if data["others"] else "")
        ax.set_title(title, fontsize=10)
        self.canvas.draw_idle()
        solved = data.get("solved")
        what = ("tuning model; dashed line: solved value, solid line: slider value, shaded: lower accuracy. "
                if var else
                f"{len(solved) if solved is not None else 0} solved. ")
        if "emission" in data:
            self.info.setText(self._emission_text(data))
            return
        if "tdr" in data:
            self.info.setText(self._tdr_text(data) + " Double-click: marker. Right-click: markers, axes, traces, copy, templates.")
            return
        if self._range_folders() is not None:
            shaded = "dotted: median, shaded: 5 to 95 % and lowest to highest" if self._random() else \
                f"shaded: range of {len(self._range_folders())} analyses"
            what = f"line: nominal design, {shaded}. {self._range_text()} "
        elif self._random():
            what = self._range_text() + " "
        self.info.setText(f"{len(data['freq'])} points, {what}"
                          "Double-click: marker. Right-click: markers, axes, traces, copy, templates.")

    def _ringing_band(self, curves: list, data: dict) -> tuple | None:
        """(trace, x, lower, upper edge) of the light red area of an emission report: what a ringing could add that is not in the signals. It
        lies on the highest of the levels shown, or under the lowest margin. curves: [(trace, x, y)]."""
        if self.report.kind not in ("Emission", "Emission Angle") or not data.get("emission", {}).get("ringing"):
            return None
        for names, sign in ((("Emission", "EmissionHorizontal", "EmissionVertical", "EmissionFullTurn", "EmissionAllAngles"), 1),
                            (("Margin", "MarginAllAngles"), -1)):
            shown = [c for c in curves if c[0] in names]
            if shown:
                y = np.array([c[2] for c in shown])
                edge = y.max(0) if sign > 0 else y.min(0)
                more = data["antenna"]["RingingAllAngles" if any(c[0].endswith("AllAngles") for c in shown) else "Ringing"]
                if not np.any(more > 0):                    # above the frequencies that can ring
                    return None
                return (shown[int(np.argmax(sign * y.max(1)))][0], shown[0][1], *((edge, edge + more) if sign > 0 else (edge - more, edge)))
        return None

    def _emission_text(self, data: dict) -> str:
        """Conditions and result of an emission report in words."""
        from ..solver import emission as EM
        r, p = data["emission"], data["setup"].props
        if "angle" in data:
            a, h = data["angle"], self.report.props.get("height")
            k, at, R = int(np.argmax(a["Emission"])), a["measured"], EM.axes(p["Up"], p["Front"])
            text = f"{a['freq'] / 1e6:.6g} MHz, {p['Distance']}, {p['Site'].lower()}, " + (
                f"antenna at {a['AntennaHeight'][0]:.4g} m. " if h else "the highest of all antenna heights. ") + \
                f"Highest: {a['Emission'][k]:.1f} dBµV/m at {a['Azimuth'][k]:.4g} deg. At 0 deg the {EM.axis_name(R[:, 0])} side of the board " \
                f"faces the antenna, {EM.axis_name(R[:, 2])} points up. EmissionAllAngles: the highest over all elevations."
            if at is not None:
                text += f" At the {len(at)} measured angle{'s' * (len(at) > 1)} (dots): {np.interp(at, a['Azimuth'], a['Emission']).max():.1f} dBµV/m."
            if a["Ringing"].max() > 0:
                text += f" {'Light red: no' if self._red else 'No'} ringing is entered, which can add about {a['Ringing'].max():.3g} dB at this frequency."
            return theme.css(text)
        w = EM.worst(r, 1)
        out = f"{p['Distance']}, {p['Site'].lower()}, {r.get('harmonics', len(r['freq']))} harmonics of {1e-3 / r['period']:.5g} kHz. "
        at = r.get("angles")
        if at is not None:
            out += f"Measured at {', '.join(f'{x:.4g}' for x in at)} deg only. " if len(at) <= 8 else f"Measured at {len(at)} angles only. "
        if w and np.isfinite(w[0]["Margin"]):
            w, line = w[0], limit_name(p["Limit"]) if p["Limit"] != "Custom" else "the limit"
            m, red = w["Margin"], "<span style='color:#c0392b'>{} by {:.1f} dB</span>"
            out += (red.format(f"Over {line}", -m) if m < 0 else f"Smallest margin to {line}: {m:.1f} dB") + \
                f" at {w['freq'] / 1e6:.5g} MHz, {w['polarization']}, antenna at {w['AntennaHeight']:.1f} m" + \
                (f". Above the line: {over_limit(r)}. " if m < 0 else f". This is less than the uncertainty of a measurement ({UNCERTAINTY:g} dB). "
                 if m < UNCERTAINTY else ". ")
            w = EM.worst(r, 1, True)[0]
            m = w["MarginAllAngles"]
            out += f"All angles: {red.format('over', -m) if m < 0 else f'{m:.1f} dB'} at {w['freq'] / 1e6:.5g} MHz, elevation " \
                   f"{w['ElevationAllAngles']:.0f} deg, azimuth {w['AzimuthAllAngles']:.0f} deg. "
        ring = ringing_text(r, " (light red)" if self._red else "")
        warn = "".join(f"<br><span style='color:#b36b00'>{n}</span>" for n in [x for x in (ring, corner_text(r)) if x] + r["notes"])
        return theme.css(out + "Estimate for the board alone, no proof of compliance: cables and enclosure are not included." + warn)

    def _apply_axes(self, ax, ax2) -> None:
        p = self.report.props
        f = lambda k: float(p[k]) if p.get(k) not in (None, "") else None  # noqa: E731
        if p.get("xlog") == "True":
            ax.set_xscale("log")
        if p.get("ylog") == "True":
            ax.set_yscale("log")
        lo, hi = f("xmin"), f("xmax")
        if lo is not None or hi is not None:
            ax.set_xlim(left=lo, right=hi)
        lo, hi = f("ymin"), f("ymax")
        if lo is not None or hi is not None:
            ax.set_ylim(bottom=lo, top=hi)
        if ax2 is not None:
            lo, hi = f("y2min"), f("y2max")
            if lo is not None or hi is not None:
                ax2.set_ylim(bottom=lo, top=hi)
        from matplotlib.ticker import MultipleLocator
        if f("xdiv"):
            ax.xaxis.set_major_locator(MultipleLocator(f("xdiv")))
        if f("ydiv"):
            ax.yaxis.set_major_locator(MultipleLocator(f("ydiv")))

    def _rcs_series(self):
        """(x, x label, over passes, [(trace, values)], data) of the monostatic RCS traces."""
        cache = self.__dict__.setdefault("_cache", {})
        key = ("rcs", self.sol.currentText())
        if key not in cache:
            setup, _, label = [x.strip() for x in self.sol.currentText().partition(":")]
            st = ResultStore(result_dir(self.doc, setup))
            cache[key] = load_rcs(st, label, self._sphere_name(), self.doc.design)
        d = cache[key]
        passes = d.get("xaxis") == "Pass"
        f, xl = (d["freq"], "Pass") if passes else (FreqAxis(d["freq"]).x(d["freq"]), FreqAxis(d["freq"]).label)
        cols = []
        for tr in self.report.traces:
            m = re.match(r"(\w+)\((\w+)\)", tr)
            func, name = m.groups() if m else ("", tr)
            if name not in d:
                continue
            v = d[name]
            cols.append((tr, 10 * np.log10(np.maximum(v, 1e-300)) if func in ("dB10", "dBsm") else v))
        return f, xl, passes, cols, d

    def _rcs_curves(self):
        """(x label, over passes, [(label, x, y)], note) of the monostatic RCS report. Nominal: the traces over
        frequency (or the passes). Families: with one frequency per variation the traces over the swept
        variable (one curve per value of the other swept variables), else one curve per variation."""
        if not self._family():
            f, xl, passes, cols, d = self._rcs_series()
            note = (f"{len(f)} adaptive passes at {freq_text(d['adaptive_freq'])}" if passes
                    else f"{len(f)} frequencies")
            return xl, passes, [(tr, f, y) for tr, y in cols], note
        from ..solver.parametric import variation_label
        from ..solver.results import _safe
        cache = self.__dict__.setdefault("_cache", {})
        setup, _, label = [x.strip() for x in self.sol.currentText().partition(":")]
        rows = []
        for texts, folder in self._family_rows():
            key = ("rcs", str(folder), self.sol.currentText())
            if key not in cache:
                try:
                    cache[key] = load_rcs(ResultStore(folder / _safe(setup)), label, self._sphere_name(),
                                          self.doc.design)
                except Exception:  # noqa: BLE001  (variation without this solution)
                    cache[key] = None
            if cache[key] is not None:
                rows.append((texts, cache[key]))
        if not rows:
            raise RuntimeError(f"No monostatic RCS for '{self.sol.currentText()}' in the variations of "
                               f"'{self._family()}'")
        passes = rows[0][1].get("xaxis") == "Pass"

        def values(d):
            out = []
            for tr in self.report.traces:
                m = re.match(r"(\w+)\((\w+)\)", tr)
                func, name = m.groups() if m else ("", tr)
                if name in d:
                    v = np.asarray(d[name], float)
                    out.append((tr, 10 * np.log10(np.maximum(v, 1e-300)) if func in ("dB10", "dBsm") else v))
            return out

        swept = [k for k in rows[0][0] if len({r[0].get(k) for r in rows}) > 1]
        if not passes and swept and all(len(d["freq"]) == 1 for _, d in rows):
            # one value per variation: plot over the (first) swept variable
            var = swept[0]
            nums = [_number_unit(r[0][var]) for r in rows]
            units = {u for _, u in nums}
            if None in [n for n, _ in nums] or len(units) > 1:
                ev = self.doc.evaluator()
                nums = [(ev.value(r[0][var]), "") for r in rows]
                units = {""}
            unit = units.pop()
            groups: dict[str, list] = {}
            for (texts, d), (x, _) in zip(rows, nums):
                rest = variation_label({k: v for k, v in texts.items() if k != var and k in swept})
                groups.setdefault(rest, []).append((x, d))
            curves = []
            for tr in self.report.traces:
                for rest, pts in groups.items():
                    pts = sorted(pts, key=lambda p: p[0])
                    ys = [dict(values(d)).get(tr) for _, d in pts]
                    if any(y is None for y in ys):
                        continue
                    curves.append((tr + ("  " + rest if rest else ""), np.array([p[0] for p in pts]),
                                   np.array([float(y[0]) for y in ys])))
            f0 = float(rows[0][1]["freq"][0])
            return (f"{var} [{unit}]" if unit else var), False, curves, \
                f"{len(rows)} variations of {self._family()} at {freq_text(f0)}"
        curves = []
        for tr in self.report.traces:
            for texts, d in rows:
                y = dict(values(d)).get(tr)
                if y is not None:
                    x = d["freq"] if passes else FreqAxis(d["freq"]).x(d["freq"])
                    curves.append((tr + "  " + variation_label(texts), np.asarray(x, float), y))
        return ("Pass" if passes else FreqAxis(rows[0][1]["freq"]).label), passes, curves, \
            f"{len(rows)} variations of {self._family()}"

    def _eigen_series(self) -> tuple[np.ndarray, list[tuple[str, np.ndarray]]]:
        """Mode numbers and the columns of the traces (Freq in GHz, light in THz, Q; a lossless mode has Q = inf)."""
        modes = eigen_table(self.doc, self.sol.currentText())
        f = np.array([m["freq"] for m in modes], float)
        axis = FreqAxis(f)
        vals = {"Freq": axis.x(f), "Q": np.array([float(m["Q"]) for m in modes])}
        heads = {"Freq": axis.label, "Q": "Q"}
        return np.arange(1, len(modes) + 1), [(heads[t], vals[t]) for t in self.report.traces if t in vals]

    def _draw_eigen(self) -> None:
        n, cols = self._eigen_series()
        self.table.setColumnCount(len(cols) + 1)
        self.table.setHorizontalHeaderLabels(["Mode"] + [c[0] for c in cols])
        self.table.setRowCount(len(n))
        for r in range(len(n)):
            self.table.setItem(r, 0, QTableWidgetItem(str(int(n[r]))))
            for c, (h, y) in enumerate(cols):
                txt = "infinite (lossless)" if np.isinf(y[r]) else f"{y[r]:.6g}"
                self.table.setItem(r, c + 1, QTableWidgetItem(txt))
        self.info.setText(f"{len(n)} eigenmodes of {self.sol.currentText()}")

    def _draw_rcs(self) -> None:
        xl, passes, cols, note = self._rcs_curves()
        over_var = bool(self._family()) and not passes and not xl.startswith("Freq")
        if self.report.kind == "Monostatic RCS Table":
            xs = sorted({float(x) for _, f, _ in cols for x in f})
            self.table.setColumnCount(len(cols) + 1)
            self.table.setHorizontalHeaderLabels([xl] + [c[0] for c in cols])
            self.table.setRowCount(len(xs))
            for r, x in enumerate(xs):
                self.table.setItem(r, 0, QTableWidgetItem(f"{int(x)}" if passes else f"{x:.6g}"))
                for c, (_, f, y) in enumerate(cols):
                    k = np.flatnonzero(np.isclose(f, x))
                    self.table.setItem(r, c + 1, QTableWidgetItem(f"{y[k[0]]:.6g}" if k.size else ""))
            self.info.setText(f"Monostatic RCS: {note}")
            return
        self.fig.clear()
        ax = self.fig.add_subplot(111)
        curves = []
        for tr, f, y in cols:
            line, = ax.plot(f, y, marker="o" if len(f) < 3 or passes or over_var else None, label=tr)
            curves.append((tr, f, y, ax, line.get_color()))
        self._draw_markers(ax, curves, "" if passes or over_var else " THz" if "THz" in xl else " GHz", xl)
        ax.set_xlabel(xl)
        if passes:
            from matplotlib.ticker import MaxNLocator
            ax.xaxis.set_major_locator(MaxNLocator(integer=True))
        db = [c[0].startswith(("dB10", "dBsm")) for c in cols]
        ax.set_ylabel(self.report.props.get("ylabel") or
                      ("RCS [dBsm]" if db and all(db) else ("RCS [m²]" if not any(db) else "RCS [dBsm] / [m²]")))
        self._apply_axes(ax, None)
        if self.report.props.get("xlabel"):
            ax.set_xlabel(self.report.props["xlabel"])
        ax.grid(True, alpha=0.4)
        ax.legend(loc="best", fontsize=8)
        ax.set_title(f"{self.report.name}   ({self.sol.currentText()})", fontsize=10)
        self.canvas.draw_idle()
        self.info.setText(f"Monostatic RCS: backscatter towards the incident wave source, {note}. "
                          "Double-click: marker. Right-click: markers, axes.")

    def _near_series(self):
        """(distance, x label, [(trace, values)], near field) of the Near Field Line traces."""
        ev = self.doc.evaluator()
        p = self.report.props
        p1 = ev.point(p.get("start", "0,0,0"))
        p2 = ev.point(p.get("end", "10,0,0"))
        n = int(float(p.get("points", "101") or 101))
        key = (self.sol.currentText(), tuple(np.ravel(p1)), tuple(np.ravel(p2)), n)
        cached = getattr(self, "_nf_cache", None)
        if getattr(self, "_nf_reuse", False) and cached is not None and cached[0] == key:
            nf = cached[1]
        else:
            nf = near_field_line(self.doc, self.sol.currentText(), p1, p2, n)
            self._nf_cache = (key, nf)
        from ..model.expr import LENGTH_UNITS
        s = LENGTH_UNITS.get(self.doc.design.units, 1e-3)
        phase = float(p.get("phase", "0") or 0)
        cols = []
        for tr in self.report.traces:
            m = re.match(r"(\w+)\((\w+)\)", tr)
            if not m or near_quantity(nf, m.group(2), phase) is None:
                continue
            func, name = m.groups()
            cols.append((tr, near_values(nf, func, name, phase)))
        return nf["distance"] / s, f"Distance along line [{self.doc.design.units}]", cols, nf

    def _near_label(self, tr: str) -> str:
        """Legend and column name: re/im of a field component with its phase."""
        if near_phase_dependent([tr]):
            return f"{tr} @ {float(self.report.props.get('phase', '0') or 0):g}°"
        return tr

    def _near_skin(self, x: np.ndarray, cols: list):
        """(trace, fit) of the stored skin depth fit (right-click > Skin Depth), None when there is none."""
        spec = self.report.props.get("skin", "")
        if not spec:
            return None
        tr, _, rng = spec.partition("|")
        y = next((v for t, v in cols if t == tr), None)
        if y is None:
            return None
        a, _, b = rng.partition(",")
        try:
            x0, x1 = (float(a), float(b)) if a and b else (None, None)
            return tr, skin_depth_fit(x, y, x0, x1)
        except ValueError as e:
            return tr, str(e)

    def skin_depth(self, at: float | None = None) -> None:
        """Skin depth from an exponential fit of the decay of a trace within the visible x range; from the
        position at (right-click) to the end of the view on the side where the curve decays."""
        x, _, cols, _ = self._near_series()
        cand = [t for t, _ in cols if not t.startswith(("dB(", "ang_deg(", "re(", "im("))]
        if not cand:
            QMessageBox.information(self, "Skin Depth", "Add a mag trace first.")
            return
        it = self.traces.currentItem()
        tr = it.text() if it is not None else None
        if tr not in cand:
            tr = cand[0]
        ax = self.fig.axes[0] if self.fig is not None and self.fig.axes else None
        x0, x1 = ax.get_xlim() if ax is not None else (None, None)
        if at is not None and x0 is not None:
            # the side of the click where the curve is lower (the field decays into the material)
            y = dict(cols)[tr]
            ok = np.isfinite(y) & (y > 0)
            lo, hi = min(x0, x1), max(x0, x1)
            right, left = ok & (x >= at) & (x <= hi), ok & (x <= at) & (x >= lo)
            mean = lambda m: float(np.mean(np.log(y[m]))) if m.sum() >= 5 else np.inf
            x0, x1 = (at, hi) if mean(right) <= mean(left) else (lo, at)
        self.report.props["skin"] = f"{tr}|{x0:.9g},{x1:.9g}" if x0 is not None else f"{tr}|"
        self.changed.emit()
        self.refresh()

    def clear_skin_depth(self) -> None:
        self.report.props.pop("skin", None)
        self.changed.emit()
        self.refresh()

    def _draw_near(self) -> None:
        p = self.report.props
        x, xl, cols, nf = self._near_series()
        n = len(x)
        self.fig.clear()
        ax = self.fig.add_subplot(111)
        LS = {"Solid": "-", "Dashed": "--", "Dotted": ":", "Dash-Dot": "-."}
        SYM = {"None": None, "Circle": "o", "Square": "s", "Triangle": "^", "Cross": "x"}
        curves = []
        for tr, y in cols:
            stl = self._style(tr)
            kw = dict(label=self._near_label(tr), linestyle=LS.get(stl.get("style", "Solid"), "-"),
                      linewidth=float(stl.get("width", 1.5)), marker=SYM.get(stl.get("symbol", "None")))
            if stl.get("color"):
                kw["color"] = stl["color"]
            line, = ax.plot(x, y, **kw)
            curves.append((tr, x, y, ax, line.get_color()))
        if near_phase_dependent([t for t, _ in cols]):
            # the scale of the whole period, so that the phase animation does not rescale the axis
            lo, hi = 0.0, 0.0
            for tr, y in cols:
                m = re.match(r"(\w+)\((\w+)\)", tr)
                if m and m.group(1) in ("re", "im", "mag"):
                    q = nf_name(m.group(2))
                    pk = near_values(nf, "mag", "ComplexMag_" + q[-1] if q.startswith("Mag_") else q)
                    pk = pk[np.isfinite(pk)]
                    if len(pk):
                        hi = max(hi, float(pk.max()))
                        if m.group(1) in ("re", "im"):
                            lo = min(lo, -float(pk.max()))
            if hi > 0 and "ymin" not in self.report.props and "ymax" not in self.report.props:
                ax.set_ylim(lo * 1.05, hi * 1.05)
        skin = self._near_skin(x, cols)
        note = ""
        if skin is not None:
            tr, fit = skin
            if isinstance(fit, str):
                note = f";  skin depth of {tr}: {fit}"
            else:
                u = self.doc.design.units
                d = fit["delta"]
                ax.plot(fit["x"], fit["y"], "--", color=theme.ink("#c0392b"), lw=1.4,
                        label=f"fit: δ = {d:.4g} {u}")
                xd = fit["start"] - fit["sign"] * d
                xlim = ax.get_xlim()
                ax.axvline(fit["start"], color=theme.ink("#c0392b"), lw=0.6, ls=":")
                inside = min(xlim) <= xd <= max(xlim)
                if inside:                      # the 1/e point; a delta longer than the line is only written
                    ax.axvline(xd, color=theme.ink("#c0392b"), lw=0.6, ls=":")
                ax.set_xlim(xlim)
                at = (xd, fit["A"] / np.e) if inside else (fit["x"][len(fit["x"]) // 2], fit["y"][len(fit["y"]) // 2])
                ax.annotate(f"δ = {d:.4g} {u}  (1/e)\n{8.685889638 / d:.4g} dB/{u}", at,
                            textcoords="offset points", xytext=(6, 10), fontsize=8, color=theme.ink("#c0392b"),
                            bbox=dict(boxstyle="round", fc=theme.paper("#ffffff"), ec=theme.ink("#c0392b")))
                note = (f";  skin depth of {tr}: δ = {d:.4g} {u} from {fit['x'][0]:.4g} to {fit['x'][-1]:.4g} {u}"
                        f", R² = {fit['r2']:.3f}")
        self._draw_markers(ax, curves, f" {self.doc.design.units}", xl)
        self._apply_axes(ax, None)
        ax.set_xlabel(self.report.props.get("xlabel") or xl)
        ax.set_ylabel(self.report.props.get("ylabel") or self._units_label(self.report.traces))
        ax.grid(True, alpha=0.4)
        ax.legend(loc="best", fontsize=8)
        ax.set_title(f"{self.report.name}   ({self.sol.currentText()})", fontsize=10)
        self.canvas.draw_idle()
        bad = int(np.isnan(nf.get("ComplexMag_E", np.zeros(1))).sum())
        self.info.setText(f"{n} points from ({p.get('start')}) to ({p.get('end')})" +
                          (f"; {bad} points outside the solution volume" if bad else "") + note +
                          ".  Double-click: marker. Right-click: markers, skin depth, axes, traces.")

    def _draw_smith(self) -> None:
        st, sol, data = self._data()
        self.fig.clear()
        ax = self.fig.add_subplot(111)
        ax.set_aspect("equal")
        ax.axis("off")
        th = np.linspace(0, 2 * np.pi, 400)
        ax.plot(np.cos(th), np.sin(th), color=theme.ink("#555"), lw=1)
        for r in (0.2, 0.5, 1, 2, 5):
            c, rad = r / (1 + r), 1 / (1 + r)
            ax.plot(c + rad * np.cos(th), rad * np.sin(th), color=theme.line("#bbbbbb"), lw=0.6)
            ax.text(c - rad, 0.02, f"{r:g}", fontsize=7, color=theme.ink("#777"))
        for x in (0.2, 0.5, 1, 2, 5):
            for s in (1, -1):
                xx = s * x
                zz = 1j * xx + np.linspace(0, 50, 2000)
                g = (zz - 1) / (zz + 1)
                ax.plot(g.real, g.imag, color=theme.line("#bbbbbb"), lw=0.6)
        ax.plot([-1, 1], [0, 0], color=theme.line("#bbbbbb"), lw=0.6)
        variations = self._variations()
        from .tuning import TUNED
        tuned = any(r == TUNED for _, r in variations)
        colors: dict[str, str] = {}
        for tr, suffix, root in [(t, s, r) for t in self.report.traces for s, r in variations]:
            m = re.match(r"^\s*(?:\w+\()?S\((\d+),(\d+)\)\)?\s*$", tr)
            if not m:
                continue
            i, j = int(m.group(1)) - 1, int(m.group(2)) - 1
            g = (data if root is None else self._sol_data(None, root))["S"][:, i, j]
            if tuned:
                kw = dict(linestyle="--", alpha=0.55) if root is None else dict(color=colors.get(tr))
            else:
                kw = {}
            sample = self._sample_style(tr, suffix, variations, colors, ax)
            line, = ax.plot(g.real, g.imag, **{"label": f"S({i + 1},{j + 1})" + suffix, **kw, **sample})
            colors.setdefault(tr, line.get_color())
            if not sample:
                ax.plot(g.real[:1], g.imag[:1], "o", ms=3, color=theme.ink("black"))
        ax.legend(loc="upper right", fontsize=8)
        ax.set_title(f"{self.report.name}   ({self.sol.currentText()})", fontsize=10)
        self.canvas.draw_idle()

    def _family_columns(self) -> list[tuple[str, np.ndarray]]:
        """(name, values) of every trace, for each variation of the families (interpolated onto the first)."""
        variations = self._variations()
        xs0 = self._trace_xy(self.report.traces[0], variations[0][1])[0] if self.report.traces else None
        cols = []
        from .tuning import TUNED
        for tr in self.report.traces:
            for suffix, root in variations:
                try:
                    xs, y = self._trace_xy(tr, root)
                except Exception as e:  # noqa: BLE001
                    if root != TUNED:
                        raise
                    self._tuned_err = str(e)
                    continue
                if xs0 is not None and (len(xs) != len(xs0) or not np.allclose(xs, xs0)):
                    y = np.interp(xs0, xs, y, left=np.nan, right=np.nan)
                cols.append((tr + suffix, y))
            edges = self._range(tr)
            if edges is not None:
                cols += [(f"{tr}  {s}", e if len(edges[0]) == len(xs0) and np.allclose(edges[0], xs0) else
                          np.interp(xs0, edges[0], e, left=np.nan, right=np.nan)) for s, e in edges[1].items()]
        return cols

    def _draw_table(self) -> None:
        if self._family_x() or self.report.kind == "TDR Table" and self._family():     # the times of the variations differ
            header, rows = self._export_rows()
            self.table.setColumnCount(len(header))
            self.table.setHorizontalHeaderLabels(header)
            self.table.setRowCount(len(rows))
            for r, row in enumerate(rows):
                for c, v in enumerate(row):
                    self.table.setItem(r, c, QTableWidgetItem("" if np.isnan(v) else f"{v:.6g}"))
            if not self._family_x():
                self.info.setText(self._tdr_text(self._data()[2]))
                return
            f = self._family_x_curves()[2]
            self.info.setText(f"{len(self._family_rows())} variations of {self._family()}"
                              + (f" at {self._at(f)}" if np.isfinite(f) else ""))
            return
        st, sol, data = self._data()
        cols = self._family_columns()
        f, xlabel, _ = self._x_axis(data)
        f, = rising(f)
        if self.report.traces and len(cols) and len(cols[0][1]) != len(f):
            f = self._trace_xy(self.report.traces[0], self._variations()[0][1])[0]   # field values: their freqs
        self.table.setColumnCount(1 + len(cols))
        self.table.setHorizontalHeaderLabels([xlabel] + [with_unit(self.doc, c[0]) for c in cols])
        self.table.setRowCount(len(f))
        for r in range(len(f)):
            self.table.setItem(r, 0, QTableWidgetItem(f"{f[r]:.6g}"))
            for c, (_, y) in enumerate(cols):
                self.table.setItem(r, c + 1, QTableWidgetItem(f"{y[r]:.6g}"))
        if "emission" in data:
            self.info.setText(self._emission_text(data))
        if "tdr" in data:
            self.info.setText(self._tdr_text(data))
        elif self._is_tolerance() and (self._range_folders() is not None or self._random()):
            self.info.setText(self._range_text())

    def _ff(self, root=None):
        """Far field quantities of the report solution at the chosen frequency (cached until refresh); root:
        the folder of a parametric variation (Families)."""
        cache = self.__dict__.setdefault("_cache", {})
        if ("ff", root) in cache:
            return cache["ff", root]
        from ..solver.results import _safe
        setup, _, sol = [x.strip() for x in self.sol.currentText().partition(":")]
        label = sol or "LastAdaptive"
        st = ResultStore(result_dir(self.doc, setup) if root is None else root / _safe(setup))
        sph = self.report.props.get("sphere") or (self.doc.design.spheres[0].name if self.doc.design.spheres else "")
        from ..solver.farfield_post import farfield
        if not sph:
            raise RuntimeError("Add a far field setup (Radiation > Insert Far Field Setup).")
        ff = farfield(st, self.doc.design, sph, label, self.doc.evaluator())
        if ff is None:
            raise RuntimeError(f"No far field data for '{label}': the solution has no radiation/PML boundary, no "
                               "fields were saved for it, or it was solved with an older version (analyze once more).")
        freqs = ff_frequencies(ff)
        want = float(self.report.props.get("freq", "") or "nan")
        k = min(freqs, key=lambda x: abs(x[1] - want))[0] if freqs and np.isfinite(want) else \
            (freqs[0][0] if freqs else 0)
        self._fill_ff_freq(freqs, k)
        from ..solver.ffquant import excited_quantities
        q = excited_quantities(st, self.doc.design, ff, label, k, ev=self.doc.evaluator())
        q["_freq"] = float(ff[f"freq_{k}"][0])
        cache["ff", root] = q
        return q

    def _antenna_tuned(self, key: str, base: dict) -> dict:
        """Antenna parameters of the tuned design at the frequencies of the solved ones (`base`), on the grid
        of the far field setup; the far fields of the basis are computed once per frequency (with progress)."""
        from ..solver import farfield_post
        from .tuning import tuning_state
        ts = tuning_state(self.doc)
        m = ts.model
        if getattr(m, "planar", False):
            raise RuntimeError("tuning of a planar design gives the S-parameters only: Apply to Design and analyze "
                               "for the antenna parameters of the tuned design")
        if m is None or m.ff is None:
            raise RuntimeError("the tuning model has no far field (computed without a radiation boundary or by an "
                               "older version): click Compute Derivatives again")
        th, ph = self._sphere_grid(key)
        f = base["freq"]
        run = lambda prog: m.antenna_series(f, 0, ts.dp, th, ph, prog)  # noqa: E731
        ks = [int(np.argmin(np.abs(m.freq - x))) for x in f]
        if all(m.has_farfield(k, th, ph) for k in ks):
            f, vals = run(None)
        else:
            f, vals = farfield_post.RUN("Far fields of the tuning model", run)
        return {"freq": f, "solved": f, "antenna": vals}

    def _ff_tuned(self, q: dict) -> dict | None:
        """Far field quantities of the tuned design on the grid of q (the tuning model at the far field
        frequency, port 1 with 1 W); None when the model has no far field there."""
        from .tuning import TUNED, tuning_state
        cache = self.__dict__.setdefault("_cache", {})
        if ("ff", TUNED) in cache:
            return cache["ff", TUNED]
        ts = tuning_state(self.doc)
        m = ts.model
        out = None
        self._ff_tuned_note = ""
        if m is None:
            pass
        elif getattr(m, "planar", False):
            self._ff_tuned_note = ("Tuning of a planar design gives the S-parameters only: the pattern is the one of "
                                   "the solved design (Apply to Design and analyze for the tuned one).")
        elif m.ff is None:
            self._ff_tuned_note = ("The tuning model has no far field (it was computed without a radiation boundary "
                                   "or by an older version): click Compute Derivatives again.")
        else:
            k = int(np.argmin(np.abs(m.freq - q["_freq"])))
            if abs(m.freq[k] - q["_freq"]) <= 1e-6 * q["_freq"]:
                out = m.antenna(k, 0, ts.dp, q["_theta"], q["_phi"])
            else:
                fs = ", ".join(f"{f / 1e9:.6g}" for f in m.freq[:8]) + (" ..." if len(m.freq) > 8 else "")
                self._ff_tuned_note = (f"No tuned pattern at {q['_freq'] / 1e9:.6g} GHz: the tuning model has the "
                                       f"far fields at {fs} GHz (choose one of them as Frequency).")
        cache["ff", TUNED] = out
        return out

    def _ff_cut(self, q: dict, tr: str):
        """(angle in rad, values) of one trace on the cut of the report (Phi or Theta constant)."""
        th, ph = q["_theta"], q["_phi"]
        func, name = ff_trace(tr)
        if name not in q:
            raise RuntimeError(f"No data for '{tr}'")
        v = q[name]
        cut = self.report.props.get("cut", "Phi")
        val = np.radians(float(self.report.props.get("cut_value", "0") or 0))
        if cut == "Phi":
            k = int(np.argmin(np.abs(((ph - val + np.pi) % (2 * np.pi)) - np.pi)))
            # include the opposite half plane (phi + 180) as negative theta
            k2 = int(np.argmin(np.abs(((ph - val - np.pi + np.pi) % (2 * np.pi)) - np.pi)))
            ang = np.r_[-th[::-1], th]
            y = np.r_[v[::-1, k2], v[:, k]]
        else:
            k = int(np.argmin(np.abs(th - val)))
            ang, y = ph, v[k, :]
        return ang, ff_db(func, name, y)

    def _draw_ff(self) -> None:
        variations = self._ff_variations()
        q = self._ff(variations[0][1])
        th, ph = q["_theta"], q["_phi"]
        ftxt = freq_text(q["_freq"])
        if self.report.kind == "3D Polar Plot":
            import pyvista as pv
            tr = self.report.traces[0] if self.report.traces else "dB(GainTotal)"
            func, name = ff_trace(tr)
            qt = self._ff_tuned(q) if self._tuned() else None
            solved = ff_db(func, name, q[name])
            v = (qt if qt is not None and name in qt else q)[name]   # the tuned pattern, while a slider is off
            vv = ff_db(func, name, v)
            vmin = vv.max() - 40 if func in ("dB", "dB10", "dBsm") else 0
            r = np.clip(vv - vmin, 0, None)
            r = r / (r.max() or 1)
            T, P = np.meshgrid(th, ph, indexing="ij")
            X = r * np.sin(T) * np.cos(P)
            Y = r * np.sin(T) * np.sin(P)
            Z = r * np.cos(T)
            grid = pv.StructuredGrid(X, Y, Z)
            grid.point_data[tr] = vv.ravel(order="F")
            cam = self.p3.camera_position if getattr(self, "_p3_drawn", False) else None
            self.p3.clear()
            u = trace_unit(self.doc, tr)
            bar = {"title": f"{tr} [{u}]" if u else tr}
            text = {"color": theme.ink("black")} if theme.dark else {}
            self.p3.add_mesh(grid, scalars=tr, cmap="jet", show_edges=False, scalar_bar_args=bar | text)
            self.p3.add_axes(**text)
            if cam is None:                 # first draw; a redraw (Edit Sources, new solution) keeps the view
                self.p3.reset_camera()
                self._p3_drawn = True
            else:
                self.p3.camera_position = cam
            vtxt = f" ({variations[0][0].strip()})" if variations[0][0] else ""
            if v is not q[name]:
                from .tuning import tuning_state
                self.info.setText(f"Max {tr} = {vv.max():.3f} at {ftxt},{tuning_state(self.doc).label()}  "
                                  f"(solved: {solved.max():.3f})")
            else:
                self.info.setText(f"Max {tr} = {vv.max():.3f} at {ftxt}{vtxt}" + self._tuned_note_html())
            return
        cut = self.report.props.get("cut", "Phi")
        val = float(self.report.props.get("cut_value", "0") or 0)
        rect = self._ff_rect()
        self.fig.clear()
        if rect:
            ax = self.fig.add_subplot(111)
        else:
            ax = self.fig.add_subplot(111, projection="polar")
            ax.set_theta_zero_location("N")
            ax.set_theta_direction(-1)
            if cut == "Phi":                # the Phi cut runs over theta -180..180, as in the rectangular plot
                ax.xaxis.set_major_formatter(FuncFormatter(_signed_deg))
        curves = []
        colors: dict[str, str] = {}
        qt = self._ff_tuned(q) if self._tuned() and len(variations) == 1 else None
        for tr, suffix, root in [(t, sx, r) for t in self.report.traces for sx, r in variations]:
            qv = self._ff(root)
            func, name = ff_trace(tr)
            if name not in qv:
                continue
            ang, yy = self._ff_cut(qv, tr)
            x = np.degrees(ang)
            kw = dict(linestyle="--", alpha=0.55) if qt is not None else {}
            line, = ax.plot(x if rect else ang, yy, **{"label": tr + suffix, **kw, **self._sample_style(tr, suffix, variations, colors, ax)})
            colors.setdefault(tr, line.get_color())
            curves.append((tr + suffix, x, yy, ax, line.get_color()))
            if qt is not None and name in qt:
                from .tuning import tuning_state
                ang, yt = self._ff_cut(qt, tr)
                xt = np.degrees(ang)
                label = tr + tuning_state(self.doc).label()
                ax.plot(xt if rect else ang, yt, "-", color=line.get_color(), label=label)
                curves.append((label, xt, yt, ax, line.get_color()))
        hide_no_field(ax, [c[2] for c in curves])
        other = "Theta" if cut == "Phi" else "Phi"
        self._draw_markers(ax, curves, " deg", f"{other} [deg]")
        if rect:
            ax.set_xlabel(f"{other} [deg]")
            self._apply_axes(ax, None)
            if self.report.props.get("xlabel"):
                ax.set_xlabel(self.report.props["xlabel"])
            ax.set_ylabel(self.report.props.get("ylabel") or self._units_label(self.report.traces))
            ax.grid(True, alpha=0.4)
        else:
            units = [trace_unit(self.doc, t) for t in self.report.traces]
            if units and units[0] and all(u == units[0] for u in units):
                u = units[0]                    # the radial axis: values with their unit, e.g. -10 dB
                ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _p: f"{v:g} {u}"))
        ax.legend(loc="best" if rect else "lower right", fontsize=8)
        ax.set_title(f"{self.report.name}: {cut} = {val:g} deg, {ftxt}", fontsize=10)
        self.canvas.draw_idle()
        self.info.setText(f"{ftxt}: radiated power {q['_Prad'][0]:.4g} W ({q.get('_Pinc', [1.0])[0]:.4g} W "
                          "incident, Edit Sources). Double-click: marker. Right-click: markers, beamwidth" +
                          (", axes." if rect else ".") + (self._tuned_note_html() if qt is None else ""))

    def _tuned_note_html(self) -> str:
        """Why a tuned pattern is missing while the sliders are off their values ('' otherwise)."""
        note = getattr(self, "_ff_tuned_note", "") if self._tuned() else ""
        return theme.css(f"  <span style='color:#b36b00'>{note}</span>") if note else ""

    def export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export Data", f"{self.report.name}.csv",
                                              "CSV (*.csv);;Touchstone (*.s*p);;PNG image (*.png)")
        if not path:
            return
        try:
            self.export_to(path)
        except Exception as e:  # noqa: BLE001
            self.info.setText(theme.css(f"<span style='color:#c0392b'>Export failed: {e}</span>"))

    def save_plot(self) -> None:
        """The save button of the plot: format, size (as on screen or a template for a paper) and background."""
        from .figure_export import SavePlotDialog
        dlg = SavePlotDialog(self, theme.dark, self._removable_parts(), self.preview_picture)
        if dlg.exec() != QDialog.Accepted:
            return
        choice = dlg.choice()
        suffix = f".{choice.suffix}"
        path, _ = QFileDialog.getSaveFileName(self, "Save Plot", f"{self.report.name}{suffix}",
                                              f"{choice.format} (*{suffix})")
        if not path:
            return
        if not path.lower().endswith(suffix):
            path += suffix
        try:
            files = self.save_picture(path, choice)
        except Exception as e:  # noqa: BLE001
            self.info.setText(theme.css(f"<span style='color:#c0392b'>Export failed: {e}</span>"))
            return
        self.info.setText("Saved " + " and ".join(Path(f).name for f in files)
                          + (". EPS has no transparency: shaded areas are drawn in mixed colours."
                             if choice.suffix == "eps" else ""))

    def _removable_parts(self) -> list[str]:
        """What the plot shows that a saved picture can leave out."""
        axes = self.fig.axes
        parts = ["title"] if any(a.get_title() for a in axes) else []
        if any(a.get_legend() is not None for a in axes):
            parts.append("legend")
        if self._xy_plot() and self.markers:
            parts.append("markers")
        if self._xy_plot() and self.report.props.get("bandwidth"):
            parts.append("bandwidth")
        if self._has_solved:
            parts.append("solved_points")
        return parts

    def save_picture(self, path: str, choice) -> list[str]:
        """Save the plot as chosen in the Save Plot dialog (figure_export.Choice); returns the files written."""
        from .figure_export import save
        with self._export_drawing(choice.white, choice.preset, change=choice.suffix == "eps", hide=choice.hide):
            return save(self.fig, path, choice)

    def preview_picture(self, choice, width: int, height: int) -> bytes:
        """The picture the choice would save, as PNG that fits width x height pixels."""
        from .figure_export import preview
        with self._export_drawing(choice.white, choice.preset, change=choice.suffix == "eps", hide=choice.hide):
            return preview(self.fig, choice, width, height)

    def export_to(self, path: str) -> None:
        if path.endswith(".png") and self.fig is not None:
            self.fig.savefig(path, dpi=150)
            return
        if ".s" in path[-5:]:
            st, sol, data = self._data()
            if "S" not in data:
                self.info.setText("Touchstone needs S-parameters; export the antenna parameters as CSV")
                return
            if data.get("xaxis") in ("Pass", "Variable"):
                raise_msg = "Touchstone needs a frequency solution, not adaptive passes or a variable axis"
                self.info.setText(raise_msg)
                return
            st.write_touchstone(sol, data["freq"], data["S"], data["z0"], path, power=data.get("power_waves"))
            from ..solver.results import touchstone_note
            note = touchstone_note(data["z0"], np.asarray(data["S"]).shape[1], data.get("power_waves"))
            if note:
                self.info.setText(note)
            return
        header, rows = self._export_rows()
        from ..export.table import write_csv
        write_csv(path, header, rows)
        self.info.setText(f"Exported {len(rows)} rows to {path}")
