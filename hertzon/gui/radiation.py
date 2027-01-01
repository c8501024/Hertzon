"""3D radiation patterns on the model (Field Overlays > RadiationField...): the solutions and frequencies with
far field data, the surface that is drawn, the frames of an animation over frequency and the plot dialog.

Settings of a plot (FieldPlot): solution "Setup1 : Sweep" ("LastAdaptive" alone in older projects: the first
setup with far field data) and the props sphere, trace ("dB(GainTotal)"), freq (Hz, empty: the first one),
transparency, range (dB below the maximum that are drawn) and scale (radius over the size of the model)."""
from __future__ import annotations

import json

import numpy as np

from ..solver.farfield_post import stored_frequencies
from ..solver.results import ResultStore
from . import fields as F
from .doc import result_dir
from .reports import FF_CATEGORIES, ff_categories, ff_db, ff_solution_list, ff_trace

DEFAULTS = {"transparency": "0.3", "range": "30", "scale": "0.6"}
LIMITS = {"transparency": (0.0, 1.0), "range": (3.0, 120.0), "scale": (0.05, 10.0)}


def freq_text(f: float) -> str:
    return f"{f / 1e9:.6g} GHz"


def default_trace(design) -> str:
    return "dBsm(BistaticRCSTotal)" if ff_categories(design)[0] == "Bistatic RCS" else "dB(GainTotal)"


def traces(design) -> list[str]:
    """The quantities a pattern can show: gain and the like, or the RCS with an incident wave."""
    return [f"{FF_CATEGORIES[c][1][0]}({q})" for c in ff_categories(design) for q in FF_CATEGORIES[c][0]]


def resolve(doc, solution: str, sphere: str) -> str:
    """'Setup : Solution' of a plot; a solution without its setup is that of the first setup with far field data."""
    if ":" in solution or not doc.project.path:
        return solution
    label = solution or "LastAdaptive"
    for s in doc.design.setups:
        folder = result_dir(doc, s.name)
        if any((folder / n).exists() for n in (f"huygens_{label}.npz", f"farfield_{sphere}_{label}.npz")):
            return f"{s.name} : {label}"
    return solution


def solutions(doc, sphere: str = "") -> list[str]:
    """Every solution with far field data: the last adaptive pass and the sweeps that saved far fields."""
    out = ff_solution_list(doc)
    old = resolve(doc, "LastAdaptive", sphere)       # results of older versions: the far field of the sphere only
    return out if ":" not in old or old in out else [old, *out]


def frequencies(doc, solution: str, sphere: str) -> list[tuple[int, float]]:
    """(index k, frequency in Hz) of the far fields of a solution, sorted by frequency; [] without data."""
    setup, _, label = [x.strip() for x in resolve(doc, solution, sphere).partition(":")]
    if not label or not doc.project.path:
        return []
    return stored_frequencies(ResultStore(result_dir(doc, setup)), label, sphere)


def pick(freqs: list[tuple[int, float]], want, label: str = "") -> int:
    """Index k of the frequency nearest to want (Hz). Without one: the adaptive frequency, or the lowest of a sweep."""
    try:
        want = float(want)
    except (TypeError, ValueError):
        want = float("nan")
    if np.isfinite(want):
        return min(freqs, key=lambda x: abs(x[1] - want))[0]
    return min(freqs)[0] if label == "LastAdaptive" else freqs[0][0]


_cache: dict = {}         # the far fields read last: changing a setting must not read all frequencies again


def load(doc, solution: str, sphere: str | None) -> tuple:
    """(result store, far field data of all frequencies, solution label, sphere name, setup name)."""
    from ..solver.farfield_post import farfield
    des = doc.design
    if not des.spheres:
        raise RuntimeError("Insert a far field setup (Infinite Sphere) and analyze first")
    sph = sphere or des.spheres[0].name
    setup, _, label = [x.strip() for x in resolve(doc, solution, sph).partition(":")]
    missing = f"No far field data for '{sph}'" + (f" in '{solution}'" if ":" in solution else "") + \
        ": the solution has no radiation/PML boundary, its sweep did not save far fields, or it was solved with an " \
        "older version"
    if not label or not doc.project.path:
        raise RuntimeError(missing)
    st = ResultStore(result_dir(doc, setup))
    sp = next((s for s in des.spheres if s.name == sph), None)

    def key():
        out = [str(st.folder), label, sph, json.dumps(sp.props if sp else {}, sort_keys=True)]
        for n in (f"huygens_{label}.npz", f"farfield_{sph}_{label}.npz"):
            p = st.folder / n
            out.append((p.stat().st_mtime_ns, p.stat().st_size) if p.exists() else None)
        return tuple(out)
    ff = _cache.get(key())
    if ff is None:
        ff = farfield(st, des, sph, label, doc.evaluator())
        if ff is None:
            raise RuntimeError(missing)
        _cache.clear()
        _cache[key()] = ff                           # its file may just have been written
    return st, ff, label, sph, setup


def _values(doc, st, ff: dict, label: str, trace: str, k: int) -> dict:
    """The pattern at one frequency: angles, dB values and what the legend says."""
    from ..solver.ffquant import excited_quantities
    q = excited_quantities(st, doc.design, ff, label, k, ev=doc.evaluator())
    func, quantity = ff_trace(trace or "dB(GainTotal)")
    if quantity not in q or quantity.startswith("_"):
        raise RuntimeError(f"Unknown far field quantity {quantity}")
    func = func if func in ("dB", "dB10", "dBsm") else "dB"
    return {"theta": q["_theta"], "phi": q["_phi"], "v": ff_db(func, quantity, q[quantity]), "quantity": quantity,
            "unit": "dBsm" if quantity.startswith("BistaticRCS") else "dB", "R": ff.get("cs_R"),
            "freq": float(ff[f"freq_{k}"][0]), "signals": q.get("_signals", "")}


def _meshes(bbox, props: dict, d: dict, vmax: float) -> list:
    """The pattern surface around the model centre. vmax (dB) is the end of the colour scale and has the full
    radius: the maximum of this pattern, or the one of all frames of an animation."""
    import pyvista as pv
    rng = float(props.get("range") or DEFAULTS["range"])
    r = np.clip(d["v"] - (vmax - rng), 0, None) / rng
    b = np.asarray(bbox, float)
    c = (b[:3] + b[3:]) / 2
    T, P = np.meshgrid(d["theta"], d["phi"], indexing="ij")
    u = np.stack([np.sin(T) * np.cos(P), np.sin(T) * np.sin(P), np.cos(T)])
    if d["R"] is not None:                           # theta and phi are measured in the sphere's coordinate system
        u = np.einsum("ij,jkl->ikl", np.asarray(d["R"], float), u)
    r = r * float(props.get("scale") or DEFAULTS["scale"]) * float(np.linalg.norm(b[3:] - b[:3]))
    grid = pv.StructuredGrid(*(c[i] + r * u[i] for i in range(3)))
    name = f"{d['unit']}({d['quantity']})"
    grid.point_data[name] = d["v"].ravel(order="F")
    bar = F._bar(d["quantity"], d["unit"])
    bar.update(fmt="%.1f", title=f"{bar['title']}{freq_text(d['freq'])}\n")
    op = 1.0 - float(props.get("transparency") or DEFAULTS["transparency"])
    return [(grid, dict(scalars=name, cmap="jet", opacity=op, clim=[vmax - rng, vmax], show_scalar_bar=True,
                        scalar_bar_args=bar))]


def overlay(doc, fp) -> tuple[list, str]:
    """(meshes, info text) of a radiation pattern plot at its frequency."""
    st, ff, label, sph, setup = load(doc, fp.solution, fp.props.get("sphere") or None)
    freqs = stored_frequencies(ff)
    d = _values(doc, st, ff, label, fp.props.get("trace", ""), pick(freqs, fp.props.get("freq"), label))
    vmax = float(d["v"].max())
    rng = float(fp.props.get("range") or DEFAULTS["range"])
    return _meshes(doc.model_bbox(), fp.props, d, vmax), (
        f"3D pattern of {sph} at {freq_text(d['freq'])} ({setup} : {label}): max {d['unit']}({d['quantity']}) = "
        f"{vmax:.2f} {d['unit']} ({rng:g} dB range shown)" + (f", {d['signals']}" if d["signals"] else ""))


def frames(doc, fp, freqs: list[float], step=None) -> list[list] | None:
    """The meshes of a pattern plot at each of freqs (Hz; the nearest stored one), all with the same colour scale
    and size reference: the maximum over the frames. step(i) before frame i; False from it cancels (None)."""
    st, ff, label, _, _ = load(doc, fp.solution, fp.props.get("sphere") or None)
    have = stored_frequencies(ff)
    ks, data = [pick(have, f, label) for f in freqs], {}
    for i, k in enumerate(ks):
        if step is not None and step(i) is False:
            return None
        if k not in data:
            data[k] = _values(doc, st, ff, label, fp.props.get("trace", ""), k)
    vmax = max(float(d["v"].max()) for d in data.values())
    bbox = doc.model_bbox()
    made = {k: _meshes(bbox, fp.props, d, vmax) for k, d in data.items()}
    return [made[k] for k in ks]


def edit_dialog(parent, doc, fp, title: str) -> bool:
    """Plot Radiation Field / Modify: the settings of the plot fp, changed on OK. The same ones are in Properties
    while the plot is selected in the project tree."""
    from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QLabel
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    fl = QFormLayout(dlg)
    sphere = fp.props.get("sphere", "")
    fl.addRow("Far field:", QLabel(sphere))
    qty, sol, freq = QComboBox(), QComboBox(), QComboBox()
    cur = fp.props.get("trace") or default_trace(doc.design)
    qty.addItems(list(dict.fromkeys([*traces(doc.design), cur])))
    qty.setCurrentText(cur)
    cur = resolve(doc, fp.solution, sphere)
    sol.addItems(list(dict.fromkeys([*solutions(doc, sphere), cur])))
    sol.setCurrentText(cur)

    def fill(*_):
        want = freq.currentData() if freq.count() else fp.props.get("freq")
        fs = frequencies(doc, sol.currentText(), sphere)
        freq.clear()
        for _k, f in fs:
            freq.addItem(freq_text(f), f)
        if fs:
            k = pick(fs, want, sol.currentText().rpartition(":")[2].strip())
            freq.setCurrentIndex(next(i for i, x in enumerate(fs) if x[0] == k))
    fill()
    sol.currentTextChanged.connect(fill)
    fl.addRow("Quantity:", qty)
    fl.addRow("Solution:", sol)
    fl.addRow("Frequency:", freq)
    spins = {}
    for key, label, step, suffix in (("transparency", "Transparency:", 0.1, ""), ("range", "Dynamic range:", 5, " dB"),
                                     ("scale", "Size:", 0.1, " x model size")):
        sb = spins[key] = QDoubleSpinBox()
        sb.setRange(*LIMITS[key])
        sb.setSingleStep(step)
        sb.setValue(float(fp.props.get(key) or DEFAULTS[key]))
        sb.setSuffix(suffix)
        fl.addRow(label, sb)
    bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    fl.addRow(bb)
    if dlg.exec() != QDialog.Accepted:
        return False
    fp.solution = sol.currentText()
    fp.props = {**fp.props, "trace": qty.currentText(), **{k: f"{sb.value():g}" for k, sb in spins.items()}}
    if freq.currentData() is not None:
        fp.props["freq"] = f"{freq.currentData():.12g}"
    return True
