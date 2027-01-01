"""Field overlays of a board in operation: the radiated emission in all directions around the model (EmissionPattern, µV/m)
and the magnetic field just above or below the board as a relief (NearMagneticField, dBµA/m).

Settings of a plot (FieldPlot.props) as in PROPS; the frequency is in Hz or with its unit, empty: the emission closest to the
limit, or the solution frequency."""
from __future__ import annotations

import numpy as np

from ..model import signals as SG
from ..model.schema import P
from . import emission_view as EV
from . import fields as F

EMISSION, MAGNETIC = "EmissionPattern", "NearMagneticField"
KINDS = (EMISSION, MAGNETIC)
ALL = "All"
_LOOK = P("transparency", "text", "0.3", label="Transparency", help="0 (opaque) to 1 (invisible)")
_FREQ = P("freq", "text", "", label="Frequency", help="Such as 147.6MHz; with signals the next harmonic is taken. Empty: the emission "
          "closest to the limit, or the solution frequency")
_SOURCE = P("source", "choice", ALL, label="Source", help="All sources together, or one alone (Belongs to in Edit Sources > Signals)")
PROPS = {
    EMISSION: [P("emission", "choice", "", label="Emission setup"), _SOURCE, _FREQ,
               P("scale", "text", "0.8", label="Size [x model size]", help="Radius of the highest value over the diagonal of the model"), _LOOK],
    MAGNETIC: [_SOURCE, _FREQ, P("height", "text", "5mm", label="Distance from the board",
                                 help="From the upper or lower face of the board. Not closer than about half the size of the triangles of the mesh"),
               P("side", "choice", "Above", label="Side", choices=("Above", "Below")),
               P("low", "text", "", label="Lowest value [dBµA/m]", help="Empty: 40 dB below the highest"),
               P("high", "text", "", label="Highest value [dBµA/m]", help="Empty: the highest value of the plot"),
               P("relief", "text", "0.4", label="Relief [x board size]", help="Height of the relief at the highest value; 0: flat"),
               P("transparency", "text", "0", label="Transparency", help="0 (opaque) to 1 (invisible)")]}
RANGE = {"transparency": (0.0, 1.0), "scale": (0.05, 10.0), "relief": (0.0, 5.0), "low": (-300.0, 300.0), "high": (-300.0, 300.0)}


def reason(doc, kind: str) -> str:
    """Why a plot cannot be made for this design; '' when it can."""
    from ..model import schema
    from .reports import emission_solution_list
    des = doc.design
    if kind == EMISSION:
        return "" if des.emissions else "Insert an emission setup first"
    if not schema.is_planar(des):
        return "Needs a Planar MoM design solved with the board as drawn. In a 3D FEM design plot Mag_H on a cut plane above the board"
    return "" if emission_solution_list(doc) else "Analyze a sweep with far fields first"


def default(doc, kind: str) -> dict[str, str]:
    out = {p.name: p.default for p in PROPS[kind]}
    if kind == EMISSION and doc.design.emissions:
        out["emission"] = doc.design.emissions[0].name
    return out


def solutions(doc, kind: str) -> list[str]:
    from .reports import emission_solution_list, ff_solution_list
    return emission_solution_list(doc) if kind == EMISSION else ff_solution_list(doc)


def fields_of(doc, fp) -> list:
    """The settings of a plot with the choices of this design."""
    out = []
    for p in PROPS[fp.quantity]:
        now = fp.props.get(p.name, p.default)
        items = p.choices
        if p.name == "source":
            items = (ALL, *EV.sources(doc.design))
        elif p.name == "emission":
            items = tuple(e.name for e in doc.design.emissions)
        out.append(P(p.name, p.type, p.default, label=p.label, help=p.help,
                     choices=tuple(dict.fromkeys([*items, now])) if p.type == "choice" else ()))
    return out


def check(doc, key: str, text: str) -> str:
    """The text of a setting as it is stored; ValueError when it cannot be read."""
    text = text.strip()
    if not text and key in ("freq", "low", "high"):
        return ""
    try:
        if key == "freq":
            doc.evaluator().freq(text)
        elif key == "height":
            if not doc.evaluator().length(text) > 0:
                raise ValueError("it must be positive")
        elif key in RANGE:
            lo, hi = RANGE[key]
            return f"{min(hi, max(lo, float(text))):g}"
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"'{text}': {e}") from None
    return text


def edit_dialog(parent, doc, fp, title: str) -> bool:
    """The settings of a plot, changed on OK."""
    from PySide6.QtWidgets import QDialog, QMessageBox
    from .dialogs import NamedPropsDialog
    sols = tuple(dict.fromkeys([*solutions(doc, fp.quantity), fp.solution]))
    props = [P("solution", "choice", sols[0], label="Solution", choices=sols), *fields_of(doc, fp)]
    dlg = NamedPropsDialog(title, fp.name, props, {"solution": fp.solution, **fp.props}, doc.evaluator(), parent=parent)
    while dlg.exec() == QDialog.Accepted:
        try:
            new = {p.name: check(doc, p.name, dlg.values[p.name]) for p in PROPS[fp.quantity]}
        except ValueError as e:
            QMessageBox.warning(parent, title, str(e))
            continue
        fp.name, fp.solution = dlg.name or fp.name, dlg.values["solution"]
        fp.props.update(new)
        return True
    return False


def _freq(doc, fp) -> float | None:
    t = fp.props.get("freq", "")
    return doc.evaluator().freq(t) if t else None


def _mark(kind: str, source: str) -> str:
    return "" if source == ALL else f", {source} alone"


def overlay(doc, fp) -> tuple[list, str]:
    """(meshes, info text) of a plot."""
    return (_emission if fp.quantity == EMISSION else _magnetic)(doc, fp)


def _emission(doc, fp) -> tuple[list, str]:
    import pyvista as pv
    from ..solver import emission as EM
    from .reports import load_emission
    name = fp.props.get("emission", "")
    r = load_emission(doc, fp.solution, name, raw=True)
    f = _freq(doc, fp) or max(EM.worst(r, 1) + EM.worst(r, 1, every=True), key=lambda w: w["EmissionAllAngles"] - w["Limit"])["freq"]
    p = r["pattern"](f)
    source = fp.props.get("source", ALL)
    v = 1e6 * (p["all"] if source == ALL or source not in p["parts"] else p["parts"][source])[::3, ::3]
    top, limit = float(v.max()), 1e6 * p["limit"]
    T, Q = np.meshgrid(np.radians(np.arange(0, 181, 3)), np.radians(np.arange(0, 361, 3)), indexing="ij")
    u = np.einsum("ij,jkl->ikl", np.asarray(p["R"], float), [np.sin(T) * np.cos(Q), np.sin(T) * np.sin(Q), np.cos(T)])
    b = np.asarray(doc.model_bbox(), float)
    c = (b[:3] + b[3:]) / 2
    size = float(fp.props.get("scale") or 0.8) * float(np.linalg.norm(b[3:] - b[:3])) / (top or 1.0)
    grid = pv.StructuredGrid(*(c[i] + size * v * u[i] for i in range(3)))
    grid.point_data["E [µV/m]"] = v.ravel(order="F")
    bar = F._bar("E", "µV/m")
    bar.update(title=f"{bar['title']}{p['freq'] / 1e6:.6g} MHz\n")
    es = next(e for e in doc.design.emissions if e.name == name)
    over = f"limit {limit:.4g} µV/m, {'above' if top > limit else 'below'} it by {abs(20 * np.log10(top / limit)):.1f} dB" \
        if np.isfinite(limit) and top > 0 else "no limit"
    return [(grid, dict(scalars="E [µV/m]", cmap="jet", opacity=1 - float(fp.props.get("transparency") or 0), clim=[0, top or 1.0],
                        show_scalar_bar=True, scalar_bar_args=bar, smooth_shading=True))], (
        f"Emission in all directions at {p['freq'] / 1e6:.6g} MHz, {es.props['Distance']}, {es.props['Site'].lower()}"
        f"{_mark(EMISSION, source)}: highest {top:.4g} µV/m ({over})")


_cache: dict = {}                       # the field of the ports at the heights last used: a new scale or source is drawn at once


def _magnetic(doc, fp) -> tuple[list, str]:
    import pyvista as pv
    from ..solver import emission as EM
    from ..solver import planar_board
    st, label = F.store_for(doc, fp.solution)
    huy = st.npz(f"huygens_{label}.npz")
    if huy is None or "board" not in huy:
        raise RuntimeError("Needs the solution of a Planar MoM design with the board as drawn, with far fields")
    have = np.sort([float(huy[k][0]) for k in huy if k.startswith("freq_")])
    ev, source = doc.evaluator(), fp.props.get("source", ALL)
    f = _freq(doc, fp) or float(have[len(have) // 2] if label != "LastAdaptive" else have[0])
    what = "the excitation of Edit Sources"
    if SG.active(doc.design):
        only = source if source != ALL else None
        w, n = EM.port_waves(st, doc.design, ev, label, f, only)
        f = float(np.clip(n / SG.period(SG.get(doc.design), ev), have[0], have[-1]))
        what = EM.harmonic_text(doc.design, ev, n) + _mark(MAGNETIC, source)
        near = have[np.argsort(abs(have - f))[:1]] if f in have else have[[max(0, np.searchsorted(have, f) - 1), np.searchsorted(have, f)]]
    else:
        from ..model import sources as SRC
        near = have[[int(np.argmin(abs(have - f)))]]
        f = float(near[0])
        s = SRC.get(doc.design, SRC.field_names(st))
        names = {int(p["number"]): p.get("name") for p in st.read_json("ports.json", []) or []}
        w = {int(k): (complex(i == 0) if s is None else np.sqrt(s.get(names.get(int(k)), {"mag": 0})["mag"]) *
                      np.exp(1j * np.radians(s.get(names.get(int(k)), {"phase": 0})["phase"]))) for i, k in enumerate(huy["numbers"])}
    x0, y0, x1, y1 = (float(v) for v in huy["outline"])
    thick, base = planar_board.board_thickness(huy), float(huy["board"][0])
    up = fp.props.get("side", "Above") != "Below"
    away = ev.length(fp.props.get("height") or "5mm")
    size = max(x1 - x0, y1 - y0)
    edge = 0.1 * size
    step = max(np.sqrt((x1 - x0 + 2 * edge) * (y1 - y0 + 2 * edge) / 5000), size / 200)
    X, Y = np.meshgrid(np.linspace(x0 - edge, x1 + edge, int((x1 - x0 + 2 * edge) / step) + 2),
                       np.linspace(y0 - edge, y1 + edge, int((y1 - y0 + 2 * edge) / step) + 2), indexing="ij")
    pts = np.c_[X.ravel(), Y.ravel(), np.full(X.size, thick + away if up else -away)]
    path = st.folder / f"huygens_{label}.npz"
    H = 0.0
    for g in near:
        key = (str(path), path.stat().st_mtime_ns, float(g), up, away)
        if key not in _cache:
            while len(_cache) >= 8:
                _cache.pop(next(iter(_cache)))
            _cache[key] = planar_board.near_magnetic_field(huy, float(g), pts)
        t = 1.0 if len(near) == 1 else 1 - abs(f - g) / (near[1] - near[0])
        H = H + t * _cache[key]
    H = H @ np.array([w.get(int(k), 0) for k in huy["numbers"]])
    v = 20 * np.log10(np.maximum(np.linalg.norm(H, axis=1) / np.sqrt(2), 1e-15) * 1e6)
    high = float(fp.props.get("high") or v.max())
    low = float(fp.props.get("low") or high - 40)
    if not high > low:
        raise RuntimeError("The highest value of the plot must be above the lowest")
    rise = float(fp.props.get("relief") or 0) * size * np.clip((v - low) / (high - low), 0, 1)
    Z = base + pts[:, 2] + (rise if up else -rise)
    grid = pv.StructuredGrid(X, Y, Z.reshape(X.shape))
    grid.point_data["H [dBµA/m]"] = v.reshape(X.shape).ravel(order="F")
    bar = F._bar("H", "dBµA/m")
    bar.update(fmt="%.0f", title=f"{bar['title']}{f / 1e6:.6g} MHz\n")
    k = int(np.argmax(v))
    u = doc.design.units
    from ..model.expr import LENGTH_UNITS
    a = LENGTH_UNITS[u]
    return [(grid, dict(scalars="H [dBµA/m]", cmap="jet", opacity=1 - float(fp.props.get("transparency") or 0), clim=[low, high],
                        show_scalar_bar=True, scalar_bar_args=bar, smooth_shading=False, lighting=False))], (
        f"Magnetic field {fp.props.get('height') or '5mm'} {'above' if up else 'below'} the board at {f / 1e6:.6g} MHz, {what}: "
        f"highest {v[k]:.1f} dBµA/m (effective value) at x = {pts[k, 0] / a:.4g}, y = {pts[k, 1] / a:.4g} {u}")
