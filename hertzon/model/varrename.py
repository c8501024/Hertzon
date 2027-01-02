"""Renaming a variable: the variable keeps its place and value, and every expression that uses it follows (#727).

A design variable is renamed in its design; a project variable in every design of the project. Only
expressions are changed (command, boundary, setup, sweep, report ... properties, report traces, field
expressions, stackup values, optimization and parametric entries), never names of objects, materials, setups or
other items, and only whole identifiers: renaming w leaves w1, Wsub or obj.w alone."""
from __future__ import annotations

import re

# property keys whose values are names of items, not expressions
_NAME_KEYS = {"Tools", "Name", "calc", "solution", "func"}
# circuit part properties that name things (a substrate, a file, a design, a net ...)
_CIRCUIT_NAMES = {"Subst", "File", "Net", "Num", "Design", "Solution", "Model", "Pins", "Params", "Section", "OSDI",
                  "Kind", "Backed", "PortNames", "Ports", "Thumbnail"}
# property types that hold no expression (a choice like Axis = Z stays Z when a variable Z is renamed)
_PLAIN_TYPES = {"bool", "choice", "material", "text", "objects", "color"}
# text properties that are expressions all the same
_EXPR_TEXT = {"XtFunction", "YtFunction", "ZtFunction", "E0Vector", "KVector", "MultiFrequencies", "Power",
              "LOPower", "RFPower", "Points"}


def _plain_keys() -> set[str]:
    """Names of the schema properties that are never an expression in any property list of the schema."""
    from . import schema
    plain, expr = set(), set()
    for v in vars(schema).values():
        lists = v.values() if isinstance(v, dict) else [v]
        for props in lists:
            if isinstance(props, list) and props and all(isinstance(p, schema.Prop) for p in props):
                for p in props:
                    (plain if p.type in _PLAIN_TYPES else expr).add(p.name)
    return plain - expr - _EXPR_TEXT


_PLAIN = None


def renamer(old: str, new: str):
    """A function that replaces the variable old by new in an expression string (other values pass unchanged)."""
    pat = re.compile(r"(?<![\w$.])" + re.escape(old) + r"(?!\w)")
    return lambda t: pat.sub(lambda m: new, t) if isinstance(t, str) else t


def _props(d: dict, f, skip=_NAME_KEYS) -> int:
    global _PLAIN
    if _PLAIN is None:
        _PLAIN = _plain_keys()
    n = 0
    for k, v in list(d.items()):
        if k in skip or not isinstance(v, str) or (skip != () and (k in _PLAIN or k.startswith("_"))):
            continue
        w = f(v)
        if w != v:
            d[k] = w
            n += 1
    return n


def _list(xs: list, f) -> int:
    n = 0
    for i, v in enumerate(xs):
        w = f(v)
        if w != v:
            xs[i] = w
            n += 1
    return n


def _signals(des, f) -> int:
    from . import signals as SG
    s = SG.get(des)
    n = 0 if s is None else sum(_props(p, f) for p in s["ports"].values()) + _props(s, f, skip=("active", "ports", "data"))
    if n:
        SG.set_(des, s)
    return n


def rename_in_design(des, f, old: str, new: str) -> int:
    """Apply the renamer f to every expression of the design; old/new rename the entries that name the variable
    itself (optimization and parametric variables). Returns the number of changed values."""
    n = _props(des.variables, f, skip=())
    for o in des.objects:
        for c in o.history:
            n += _props(c.props, f)
    for a in des.boundaries + des.excitations + des.mesh_ops:
        n += _props(a.props, f)
    for s in des.setups:
        n += _props(s.props, f)
        for w in s.sweeps:
            n += _props(w.props, f)
    for s in des.spheres + des.emissions:
        n += _props(s.props, f)
    n += _signals(des, f)
    for cs in des.coord_systems:
        n += _props(cs.props, f)
    for r in des.reports:
        n += _props(r.props, f)
        n += _list(r.traces, f)
    for fp in des.field_plots:
        n += _props(fp.props, f)
    for e in des.field_exprs:
        w = f(e.expr)
        if w != e.expr:
            e.expr, n = w, n + 1
    for opt in des.optimizations:
        n += _props(opt.props, f)
        for v in opt.variables:
            if v.get("name") == old:
                v["name"], n = new, n + 1
            n += _props(v, f, skip=_NAME_KEYS | {"name", "include"})
        for g in opt.goals:
            n += _props(g, f, skip=_NAME_KEYS | {"cond"})
    for ps in des.parametrics:
        n += _props(ps.props, f)
        for sw in ps.sweeps:
            if sw.get("variable") == old:
                sw["variable"], n = new, n + 1
            n += _props(sw, f, skip=_NAME_KEYS | {"variable", "type", "sync"})
        for t in ps.tolerances:
            if t.get("variable") == old:
                t["variable"], n = new, n + 1
        for c in ps.calcs:
            n += _props(c, f)
    for c in des.components:
        n += _props(c.props, f, skip=_NAME_KEYS | _CIRCUIT_NAMES)
    for c in des.connectors:
        n += _props(c.props, f)
    if des.stackup is not None:
        for layer in des.stackup.layers:
            for k in ("thickness", "permittivity", "loss_tangent"):
                v = getattr(layer, k)
                w = f(v)
                if w != v:
                    setattr(layer, k, w)
                    n += 1
        v = des.stackup.nominal_thickness
        if f(v) != v:
            des.stackup.nominal_thickness, n = f(v), n + 1
    return n


def rename_variable(project, design, old: str, new: str, project_level: bool = False) -> int:
    """Rename the variable old to new. project_level: a project variable, renamed in project.variables and in
    every design that does not have a design variable of that name (which hides it there); otherwise a design
    variable of design. Raises ValueError for an invalid or taken name. Returns the number of values that changed
    (the variable's own entry not counted)."""
    new = new.strip()
    table = project.variables if project_level else design.variables
    designs = [d for d in project.designs if old not in d.variables] if project_level else [design]
    check_name(table, old, new, designs if project_level else [design], project_level)
    if new == old:
        return 0
    items = list(table.items())
    table.clear()
    for k, v in items:
        table[new if k == old else k] = v
    return rename_expressions(project, design, old, new, project_level)


def rename_expressions(project, design, old: str, new: str, project_level: bool = False) -> int:
    """Only the expressions: every use of the variable old becomes new (the variable tables keep their keys)."""
    designs = [d for d in project.designs if old not in d.variables] if project_level else [design]
    f = renamer(old, new)
    n = sum(rename_in_design(d, f, old, new) for d in designs)
    if project_level:
        n += _props(project.variables, f, skip=())
    return n


def check_name(table: dict, old: str, new: str, designs=(), project_level: bool = False) -> None:
    """ValueError when old cannot be renamed to new."""
    if old not in table:
        raise ValueError(f"No variable '{old}'")
    if not new.isidentifier():
        raise ValueError(f"'{new}' is not a valid variable name (letters, digits and _, not starting with a digit)")
    if new == old:
        return
    if new in table:
        raise ValueError(f"A variable '{new}' exists already")
    for d in designs:
        if old.startswith("stk_") and getattr(d, "stackup", None) is not None and not project_level:
            raise ValueError("The stk_ variables belong to the PCB stackup and keep their names")
        if project_level and new in d.variables:
            raise ValueError(f"The design {d.name} has a variable '{new}', which would hide the project variable")


def rename_in_vars(vars_: dict, old: str, new: str) -> dict:
    """The variable table vars_ with old renamed to new (same order) and every value that uses it updated."""
    f = renamer(old, new)
    return {(new if k == old else k): f(v) for k, v in vars_.items()}


def uses(project, design, name: str, project_level: bool = False) -> int:
    """How many expressions use the variable (other variables included)."""
    import copy
    p = copy.deepcopy(project)
    d = next((x for x in p.designs if x.name == design.name), None) if design is not None else None
    table = p.variables if project_level else (d.variables if d is not None else {})
    table.pop(name, None)
    probe = name + "__hzn_probe"
    return rename_expressions(p, d, name, probe, project_level)
