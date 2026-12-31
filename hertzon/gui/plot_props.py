"""The settings of a plot under Field Overlays as rows of the Properties panel: field plots, radiation patterns
and mesh plots. rows() lists them with their values, apply() writes a changed one into the plot."""
from __future__ import annotations

import re

from ..model import schema
from ..model.schema import P
from . import fields as F
from . import radiation as R
from . import site_fields as SF

PLANES = ("XY", "YZ", "XZ")


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """text -> value for a drop-down list; equal texts get their number."""
    out: dict[str, object] = {}
    for text, v in pairs:
        t, i = text, 2
        while t in out:
            t, i = f"{text} ({i})", i + 1
        out[t] = v
    return out


def _text_of(choices: dict, value, default: str = "") -> str:
    return next((t for t, v in choices.items() if v == value), default)


def _with(items, cur: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys([*items, cur]))


def _int(v, default: int) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def rows(doc, fp) -> tuple[list, dict[str, str], dict[str, dict]]:
    """(properties, values as text, choices of the drop-down lists whose text stands for another value)."""
    props, vals, maps = [P("PlotName", "text", label="Name")], {"PlotName": fp.name}, {}

    def add(key, type_, label, value, choices=(), help=""):
        props.append(P(key, type_, label=label, choices=choices, help=help))
        vals[key] = value
    if fp.quantity == "RadiationField":
        sphere = fp.props.get("sphere", "")
        trace = fp.props.get("trace") or R.default_trace(doc.design)
        sol = R.resolve(doc, fp.solution, sphere)
        add("Sphere", "choice", "Far field", sphere, _with([s.name for s in doc.design.spheres], sphere),
            "The far field setup (infinite sphere) whose pattern is shown")
        add("PlotQuantity", "choice", "Quantity", trace, _with(R.traces(doc.design), trace))
        add("PlotSolution", "choice", "Solution", sol, _with(R.solutions(doc, sphere), sol),
            "Every solution with far field data. A Discrete or Fast sweep stores it with 'Save far fields'")
        fs = R.frequencies(doc, sol, sphere)
        maps["PlotFrequency"] = _unique([(R.freq_text(f), f) for _, f in fs])
        k = R.pick(fs, fp.props.get("freq"), sol.rpartition(":")[2].strip()) if fs else None
        add("PlotFrequency", "choice", "Frequency", _text_of(maps["PlotFrequency"], dict(fs).get(k), "(no far field data)"),
            tuple(maps["PlotFrequency"]))
        for key, label, tip in (
                ("transparency", "Transparency", "0 (opaque) to 1 (invisible)"),
                ("range", "Dynamic range [dB]", "The pattern is drawn down to this many dB below its maximum"),
                ("scale", "Size [x model size]", "Radius of the maximum over the diagonal of the model")):
            add(key, "text", label, fp.props.get(key) or R.DEFAULTS[key], help=tip)
        return props, vals, maps
    if fp.quantity in SF.KINDS:
        add("PlotSolution", "choice", "Solution", fp.solution, _with(SF.solutions(doc, fp.quantity), fp.solution))
        for p in SF.fields_of(doc, fp):
            props.append(p)
            vals[p.name] = fp.props.get(p.name, p.default)
        return props, vals, maps
    if fp.quantity == "Mesh":
        add("Quality", "choice", "Element quality", fp.props.get("Quality", "None"), tuple(F.MESH_QUALITY))
        add("Targets", "text", "Plot on", ", ".join(fp.objects))
        return props, vals, maps
    qs = [q for q in F.quantities(doc.design) if not F.quantity_reason(doc.design, q)]
    add("PlotQuantity", "choice", "Quantity", fp.quantity, _with([*qs, *[e.name for e in doc.design.field_exprs]], fp.quantity))
    add("PlotSolution", "choice", "Solution", fp.solution, _with(F.field_solutions(doc), fp.solution))
    if not schema.is_static(doc.design):
        fs, eigen = F.frequency_choices(doc, fp.solution)
        maps["PlotFrequency"] = _unique(fs)
        i = _int(fp.props.get("freq"), 0)
        add("PlotFrequency", "choice", "Eigenmode" if eigen else "Frequency",
            _text_of(maps["PlotFrequency"], i, f"(index {i}: no field data)"), tuple(maps["PlotFrequency"]))
        add("phase", "text", "Phase [deg]", fp.props.get("phase", "0"))
    else:
        eigen = False
    if not eigen:
        maps["Excitation"] = _excitations(doc, fp.solution)
        n = _int(fp.props.get("port"), 1)
        add("Excitation", "choice", "Excitation", _text_of(maps["Excitation"], n, str(n)), tuple(maps["Excitation"]),
            "The excitation whose field is plotted (a port, or one mode of a wave port with several modes). "
            "Edit Sources overrides it with a superposition")
    if fp.plane:
        ax, _, pos = fp.plane.partition("@")
        add("CutPlane", "choice", "Plot on", ax, _with(PLANES, ax))
        add("CutPosition", "text", "Cut position", pos, help="Empty: the model centre (a planar design: XY just above "
                                                            "the metal)")
    else:
        add("Targets", "text", "Plot on", ", ".join([*fp.objects, *[f"{r.obj}:face{r.face}" for r in fp.faces]]),
            help="Right click the plot > Modify... puts it on other faces, objects or a cut plane")
    return props, vals, maps


READONLY = ("Targets",)


def _excitations(doc, solution: str) -> dict[str, int]:
    try:
        st, _ = F.store_for(doc, solution)
    except Exception:  # noqa: BLE001
        st = None
    return _unique([(t, n) for n, t in F.excitation_choices(st, max(1, len(doc.design.ports())))])


def _number(text: str, lo: float, hi: float) -> str:
    m = re.fullmatch(r"\s*([-+]?[0-9.]+(?:[eE][-+]?\d+)?)\s*(?:deg|°|dB)?\s*", text)
    try:
        return f"{min(hi, max(lo, float(m.group(1)))):g}"
    except (AttributeError, ValueError):
        raise ValueError(f"'{text}' is not a number") from None


def apply(doc, fp, key: str, text: str, maps: dict[str, dict]) -> None:
    """Write the changed row key into the plot fp; ValueError with a message when the text is not usable."""
    if key == "PlotName":
        name = text.strip()
        if not name or any(p.name == name for p in doc.design.field_plots if p.name != fp.name):
            raise ValueError(f"A plot named '{name}' already exists" if name else "The plot needs a name")
        fp.name = name
    elif fp.quantity in SF.KINDS and key != "PlotSolution":
        fp.props[key] = SF.check(doc, key, text)
    elif key == "PlotQuantity":
        if fp.quantity == "RadiationField":
            fp.props["trace"] = text
        else:
            fp.quantity = text
    elif key == "PlotSolution":
        _set_solution(doc, fp, text)
    elif key == "PlotFrequency":
        v = maps[key].get(text)
        if v is None:
            return
        fp.props["freq"] = f"{v:.12g}" if fp.quantity == "RadiationField" else str(v)
    elif key == "Excitation":
        if text in maps[key]:
            fp.props["port"] = str(maps[key][text])
    elif key == "phase":
        fp.props["phase"] = _number(text, -36000, 36000)
    elif key in R.LIMITS:
        fp.props[key] = _number(text, *R.LIMITS[key])
    elif key == "Sphere":
        fp.props["sphere"] = text
    elif key == "Quality":
        fp.props["Quality"] = text
    elif key == "CutPlane":
        fp.plane = f"{text}@{fp.plane.partition('@')[2]}"
    elif key == "CutPosition":
        pos = text.strip()
        if pos:
            try:
                doc.evaluator().length(pos)
            except Exception as e:  # noqa: BLE001
                raise ValueError(str(e)) from None
        fp.plane = f"{fp.plane.partition('@')[0]}@{pos}"


def _set_solution(doc, fp, solution: str) -> None:
    """Another solution: the plot stays at the nearest frequency it has, and at its excitation if it has that."""
    if fp.quantity in SF.KINDS:
        fp.solution = solution
        return
    if fp.quantity == "RadiationField":
        sphere = fp.props.get("sphere", "")
        old, new = R.frequencies(doc, fp.solution, sphere), R.frequencies(doc, solution, sphere)
        if new:
            want = fp.props.get("freq") or (dict(old)[R.pick(old, None, "LastAdaptive")] if old else None)
            fp.props["freq"] = f"{dict(new)[R.pick(new, want)]:.12g}"
        fp.solution = solution
        return
    old, new = F.solution_frequencies(doc, fp.solution), F.solution_frequencies(doc, solution)
    i = _int(fp.props.get("freq"), 0)
    if new:
        fp.props["freq"] = str(min(range(len(new)), key=lambda j: abs(new[j] - old[i])) if i < len(old) else 0)
    ex = list(_excitations(doc, solution).values())
    if ex and _int(fp.props.get("port"), 1) not in ex:
        fp.props["port"] = str(ex[0])
    fp.solution = solution
