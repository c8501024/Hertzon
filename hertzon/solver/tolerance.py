"""Optimization > Tolerance: what a design does at the limits of its tolerances (worst case).

A tolerance setup is a ParametricSetup with tolerances instead of sweep definitions. Its variations are the nominal
design, every tolerance alone at both limits and all combinations of the limits; they are solved, stored and drawn
like those of a parametric sweep (solver.parametric). Variables of one group change together and count as one tolerance.
There is no yield: a manufacturer guarantees limits, not what happens between them.
"""
from __future__ import annotations

import itertools
import math
import re

from ..model import schema
from ..model.expr import ANGLE_UNITS, FREQ_UNITS, LENGTH_UNITS
from .optimetrics import split_value, in_unit

MAX_COMBINED = 6          # tolerances in all combinations of their limits: 2^6 = 64 analyses
MISSING = "rounded corners, trapezoidal traces, solder mask and layer offset of a board"


def is_tolerance(ps) -> bool:
    return bool(getattr(ps, "tolerances", None))


def supported(design) -> bool:
    """Circuits and Planar MoM designs. 3D designs later: every variation gets a mesh of its own there, whose own
    change of the result has to be told from that of a tolerance first."""
    return getattr(design, "kind", "3d") == "circuit" or schema.is_planar(design)


def _text(v: float, unit: str) -> str:
    return f"{v:.10g}{unit}"                 # a small tolerance of a large value is not rounded away


def _quantity(unit: str) -> str:
    """What a unit measures: fF and pF are the same."""
    for name, units in (("length", LENGTH_UNITS), ("frequency", FREQ_UNITS), ("angle", ANGLE_UNITS)):
        if unit in units:
            return name
    return re.sub(r"^[fpnumkM](?=.)", "", unit).lower()


def deviation(text: str, nominal: str, ev=None) -> float:
    """A limit ('-10%', '0.5mil', '0.05') as the change of the variable, in the unit of its nominal value."""
    v, unit = split_value(nominal)
    text = str(text).strip()
    if not text:
        return 0.0
    try:
        if text.endswith("%"):
            d = float(text[:-1]) / 100 * abs(v)
        else:
            sv = split_value(text)
            if sv is None or sv[1] and _quantity(sv[1]) != _quantity(unit):       # an expression, or GHz for a length
                raise ValueError
            d = in_unit(text, unit, ev)
    except (ValueError, KeyError):
        raise ValueError(f"'{text}' is no limit: give a change such as 10% or 0.05{unit}") from None
    if not math.isfinite(d):
        raise ValueError(f"'{text}' is no limit")
    return d


def limits(t: dict, nominal: str, ev=None) -> tuple[str, str]:
    """(lower, upper) value of the variable."""
    name = t.get("variable", "")
    v, unit = split_value(nominal)
    try:
        lo, hi = deviation(t.get("lower", ""), nominal, ev), deviation(t.get("upper", ""), nominal, ev)
    except ValueError as e:
        raise ValueError(f"{name}: {e}") from None
    if lo > 0 or hi < 0:
        raise ValueError(f"{name}: the limits are changes from the nominal value, so the lower one is negative or 0 "
                         "and the upper one positive or 0 (such as -10% and 10%)")
    if lo == hi:
        raise ValueError(f"{name}: both limits are 0" + (" (a percentage of a nominal value of 0)" if v == 0 else ""))
    return _text(v + lo, unit), _text(v + hi, unit)


def groups(ps) -> dict[str, list[dict]]:
    """Name of every tolerance (the group, or the variable without one) -> its entries, in order."""
    out: dict[str, list[dict]] = {}
    alone = {t.get("variable", "") for t in ps.tolerances if not str(t.get("group", "")).strip()}
    for t in ps.tolerances:
        g = str(t.get("group", "")).strip()
        if g in alone:
            raise ValueError(f"Group '{g}' has the name of a variable that is not in it: use another name")
        out.setdefault(g or t.get("variable", ""), []).append(t)
    return out


def _combined(entries: list[dict]) -> bool:
    return all(str(t.get("combine", "True")) != "False" for t in entries)


def plan(ps, nominal: dict[str, str], ev=None) -> tuple[list[dict], dict]:
    """(variations, description) of a tolerance setup. Variations: {"variables": texts, "levels": {tolerance: -1..1}},
    the nominal design first. nominal: the variables with a plain value (parametric.sweepable)."""
    seen = set()
    for t in ps.tolerances:
        name = t.get("variable", "")
        if name not in nominal:
            raise ValueError(f"'{name}' is not a variable with a plain value")
        if name in seen:
            raise ValueError(f"{name} has two tolerances")
        seen.add(name)
    gs = groups(ps)
    ends = {t["variable"]: limits(t, nominal[t["variable"]], ev) for t in ps.tolerances}
    middle = ps.props.get("MiddleValues", "False") == "True"
    combined = [g for g, e in gs.items() if _combined(e)]
    left_out = [g for g in gs if g not in combined]
    note = ""
    if len(combined) > MAX_COMBINED:
        note = (f"{len(combined)} tolerances are too many to combine (at most {MAX_COMBINED}), so every tolerance is "
                f"analyzed alone. The worst case can be missed: choose up to {MAX_COMBINED} to combine.")
        combined = []
    elif left_out and len(gs) > 1:
        note = (("Only " + ", ".join(combined) + " are combined; " if len(combined) > 1 else "No tolerances are combined; ")
                + ", ".join(left_out) + (" is" if len(left_out) == 1 else " are") + " analyzed alone. "
                "The worst case can be missed.")

    def value(t: dict, level: float) -> str:
        text = nominal[t["variable"]]
        level = -level if str(t.get("direction", "+")) == "-" else level
        lo, hi = ends[t["variable"]]
        end = hi if level > 0 else lo
        (v, unit), e = split_value(text), split_value(end)[0]
        if level == 0 or e == v:
            return text                                     # as written: the variation is the nominal design
        if abs(level) == 1:
            return end
        return _text(v + abs(level) * (e - v), unit)

    # a tolerance to one side only: its other limit is the nominal design
    sides = {g: [x for x in (-1, 1) if any(value(t, x) != nominal[t["variable"]] for t in e)] for g, e in gs.items()}

    levels = [{}] + [{g: x} for g in gs for x in ((-1, -0.5, 0.5, 1) if middle else (-1, 1))]
    levels += [dict(zip(combined, c)) for c in itertools.product((-1, 0, 1) if middle else (-1, 1), repeat=len(combined))
               if combined]
    rows, known = [], set()
    for lv in levels:
        lv = {g: x if (x := lv.get(g, 0)) and math.copysign(1, x) in sides[g] else 0 for g in gs}
        key = tuple(lv.values())
        if key in known:
            continue
        known.add(key)
        texts = {t["variable"]: value(t, lv[g]) for g, e in gs.items() for t in e}
        rows.append({"variables": texts, "levels": lv})
    info = {"tolerances": [{"name": g, "combined": g in combined, "sides": sides[g], "variables": [
        {"variable": t["variable"], "nominal": nominal[t["variable"]], "lower": ends[t["variable"]][0],
         "upper": ends[t["variable"]][1], "direction": str(t.get("direction", "+")), "kind": t.get("kind", ""),
         "source": t.get("source", "")} for t in e]} for g, e in gs.items()],
        "middle": middle, "note": note, "not_varied": [n for n in nominal if n not in seen]}
    return rows, info


def scope_text(info: dict, rows: list[dict]) -> list[str]:
    """What the result does and does not cover, as facts next to every result."""
    names = [v["variable"] for t in info.get("tolerances", []) for v in t["variables"]]
    out = [f"Only {', '.join(names)} change{'s' if len(names) == 1 else ''}, everything else is ideal. The range covers "
           "the analyzed points; values between them can be outside it, for example at a narrow resonance."]
    if info.get("note"):
        out.append(info["note"])
    failed = sum(1 for r in rows if "failed" in r.get("state", {}).values() or
                 any(v is None or not math.isfinite(v) for v in r.get("calcs", {}).values()))
    if failed:
        out.append(f"{failed} of {len(rows)} analyses failed or gave no value and are not in the range.")
    todo = sum(1 for r in rows if {"pending", "running", "aborted"} & set(r.get("state", {}).values()))
    if todo:
        out.append(f"{todo} of {len(rows)} analyses are not solved, so the range is not complete.")
    if info.get("not_varied"):
        out.append("Variables not varied: " + ", ".join(info["not_varied"]) + ".")
    out.append(f"Not in the analysis: {MISSING}.")
    return out


def assess(table: dict) -> list[dict]:
    """Of every calculation of a run: {"calc", "nominal", "min", "max", "worst": {"min": levels, "max": levels},
    "tolerances": [{"name", "lower", "upper"}]}: its range over all analyses, and its value with every tolerance alone
    at a limit (None: failed or not solved yet)."""
    rows = table.get("variations", [])
    tols = (table.get("tolerance") or {}).get("tolerances", [])
    names = [t["name"] for t in tols]
    out = []
    for c in table.get("calcs", []):
        def val(r, c=c):
            v = r.get("calcs", {}).get(c)
            return v if v is not None and math.isfinite(v) else None

        def at(want: dict):
            return next((val(r) for r in rows if all(r["levels"].get(n, 0) == want.get(n, 0) for n in names)), None)
        ok = [r for r in rows if val(r) is not None]
        lo, hi = (min(ok, key=val), max(ok, key=val)) if ok else (None, None)
        out.append({"calc": c, "nominal": at({}), "min": val(lo) if ok else None, "max": val(hi) if ok else None,
                    "worst": {"min": lo["levels"], "max": hi["levels"]} if ok else {}, "missing": len(rows) - len(ok),
                    "tolerances": [{"name": t["name"], **{k: at({t["name"]: x if x in t["sides"] else 0})
                                                             for k, x in (("lower", -1), ("upper", 1))}} for t in tols]})
    return out


def goal_calcs(op) -> list[dict]:
    """The goals of an optimization as calculations: the largest value for '<=', the smallest for '>='."""
    out = []
    for g in op.goals:
        for func in {"<=": ("Max",), ">=": ("Min",), "=": ("Min", "Max"), "Ripple <=": ("Peak to Peak",)}.get(
                g.get("cond", "<="), ()):
            if str(g.get("calc", "")).strip():
                out.append({"calc": g["calc"], "solution": op.solution, "func": func, "start": g.get("start", ""),
                            "stop": g.get("stop", "")})
    return out
