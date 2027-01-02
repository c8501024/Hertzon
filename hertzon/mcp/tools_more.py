"""MCP tools for the design assistants, the optimizers, derivative tuning and circuit designs.

- list_structures / create_structure: Tools > Design Wizard, the one way to every structure the wizard builds
  (antennas, matching, couplers, dividers, filters, feed networks), each with its synthesis, setup, sweep and
  optimization. The rectangular patch, the hairpin filter and the hairpin diplexer have their own designers in
  the GUI; over MCP they are keys of create_structure too (create_patch_antenna, create_hairpin_filter and
  create_hairpin_diplexer remain callable for older prompts but are no longer listed)
- apply_optimization: the best (or a chosen) evaluation of an optimization into the design variables, its
  solution taken over as the setup's solution (as 'Apply to Design')
- compute_tuning / get_tuning: the derivative tuning model of a solved setup and the S-parameters at other
  variable values from it (as the Derivative Tuning sliders)
- create_circuit / get_circuit / edit_circuit / circuit_layout / import_3d_designs: schematics (parts, wires,
  3D design blocks), their analysis (run_simulation) and the way to the 3D layout and back
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import numpy as np

from ..model.design import Design
from . import live
from .protocol import Image, ToolError, max_wait, pause
from .tools import (ROOT, S, Ctx, _abspath, _r, _s, _schema, commit, load, sp_table)


def _is_empty_design(d: Design) -> bool:
    """Nothing defined yet: the design create_project (or File > New) starts with."""
    return not (d.variables or d.objects or d.boundaries or d.excitations or d.mesh_ops or d.setups or d.spheres
                or d.reports or d.field_plots or d.coord_systems or d.field_exprs or d.field_funcs or d.optimizations
                or d.parametrics or d.components or d.wires or d.connectors or d.stackup is not None
                or d.notes.strip())


def _new_design_ctx(ctx: Ctx, d: Design, label: str, solver: str = "FEM") -> dict:
    """Add design d to the project (renamed if the name is taken), make it the shown design and commit. An
    empty current design (the one of create_project) is replaced by d instead of being left behind next to it.
    solver (planar_stage.SOLVERS): "MoM" makes d a Planar MoM design, "MoM then FEM" adds its planar copy as the
    first stage of its optimizations."""
    from ..model.planar_stage import apply_solver
    replace = next((i for i, x in enumerate(ctx.proj.designs) if x is ctx.des), None) \
        if ctx.des is not None and _is_empty_design(ctx.des) else None
    taken = {x.name for k, x in enumerate(ctx.proj.designs) if k != replace}
    base, i = d.name, 1
    while d.name in taken:              # as Insert Design: Name, Name_2, Name_3 ...
        i += 1
        d.name = f"{base}_{i}"
    taken.add(d.name)
    for x in apply_solver(d, solver):
        stem, k = x.name, 1
        while x.name in taken:
            k += 1
            x.name = f"{stem}_{k}"
        taken.add(x.name)
        for o in d.optimizations:
            o.props["PlanarStage"] = x.name
        ctx.proj.designs.append(x)
    if replace is not None:
        ctx.proj.designs[replace] = d
    else:
        ctx.proj.designs.append(d)
    errors = commit(Ctx(ctx.proj, d, ctx.gui), label)
    if ctx.proj.path:
        S.designs[_abspath(ctx.proj.path)] = d.name       # the new design is shown, and used next by default
    return errors


def _substrate(ctx: Ctx, name: str | None, default: str) -> tuple[str, float, float]:
    from ..model.materials import is_conductor
    mats = {m.name: m for m in ctx.proj.all_materials()}
    name = name or default
    m = mats.get(name)
    if m is None:
        close = [k for k in mats if name.lower() in k.lower()][:10]
        raise ToolError(f"Unknown material '{name}'" + (f"; similar: {close}" if close else "; see list_materials"))
    try:
        er, tand = float(m.permittivity), float(m.loss_tangent)
    except ValueError:
        raise ToolError(f"Material '{name}': permittivity and loss tangent must be numbers") from None
    if m.pec or is_conductor(m) or er <= 1:
        raise ToolError(f"'{name}' is not a substrate (dielectric with eps_r > 1)")
    return name, er, tand


def _pair(v, what: str) -> tuple[float, float]:
    try:
        a, b = (float(x) for x in v)
    except (TypeError, ValueError):
        raise ToolError(f"{what}: give [min, max]") from None
    return a, b


# ------------------------------------------------------------------------------------------------
# design assistants
# ------------------------------------------------------------------------------------------------
def t_create_patch_antenna(args):
    from ..model.antennas import PatchSpec, patch_design
    ctx = load(args, design_required=False)
    mat, er, tand = _substrate(ctx, args.get("material"), PatchSpec.material)
    spec = PatchSpec(f0=float(args["frequency_ghz"]), match_f0=float(args.get("return_loss_db", 20.0)),
                     material=mat, er=er, tand=tand, h=float(args.get("height_mm", PatchSpec.h)),
                     t=float(args.get("copper_um", PatchSpec.t)), z_feed=float(args.get("feed_impedance", 50.0)),
                     margin=float(args.get("margin_mm", 0.0)), optimization=bool(args.get("optimization", True)),
                     name=args.get("name") or "")
    solver = _solver(args)
    try:
        d, nom = patch_design(spec)
    except ValueError as e:
        raise ToolError(str(e)) from None
    errors = _new_design_ctx(ctx, d, f"patch antenna {d.name}", solver)
    more = _solver_result(d, solver) if solver != "FEM" else {}
    return {"design": d.name, "variables": d.variables,
            "synthesis": {k: _r(v, 5) for k, v in nom.items() if isinstance(v, float)},
            "warnings": nom["warnings"], **({"geometry_errors": errors} if errors else {}),
            "optimization": ({"name": d.optimizations[0].name, "optimizer": "Derivative Trust Region",
                              "variables": d.optimizations[0].variables, "goals": d.optimizations[0].goals}
                             if d.optimizations else None),
            "next": "run_simulation(design=...) for the start design, then run_simulation(optimization='PatchOpt') "
                    "and apply_optimization; switch the sweep on (set_sweep props Enabled=True) to see the "
                    "resonance afterwards", **more}


def t_create_hairpin_filter(args):
    from ..model.filters import HairpinSpec, hairpin_design
    ctx = load(args, design_required=False)
    mat, er, tand = _substrate(ctx, args.get("material"), HairpinSpec.material)
    kw = dict(n=int(args.get("resonators", 3)), passband=_pair(args["passband_ghz"], "passband_ghz"),
              insertion_loss=float(args.get("insertion_loss_db", 2.0)),
              return_loss=float(args.get("return_loss_db", 10.0)), ripple=float(args.get("ripple_db", 1.0)),
              rejection=float(args.get("rejection_db", 20.0)), material=mat, er=er, tand=tand,
              optimization=bool(args.get("optimization", True)), name=args.get("name") or "",
              f_design=float(args.get("design_frequency_ghz", 0.0)))
    if args.get("stopbands_ghz") is not None:
        kw["stopbands"] = [_pair(b, "stopbands_ghz") for b in args["stopbands_ghz"]]
    for key, attr in (("height_mm", "h"), ("copper_um", "t"), ("board_mm", "board"), ("region_mm", "region"),
                      ("resonator_impedance", "z_res"), ("feed_impedance", "z_feed"), ("inner_width_mm", "inner"),
                      ("min_feature_mm", "min_feature")):
        if args.get(key) is not None:
            kw[attr] = float(args[key])
    if args.get("gap_mm") is not None:
        kw["gap"] = _pair(args["gap_mm"], "gap_mm")
    if args.get("miter") is not None:
        kw["miter"] = _pair(args["miter"], "miter")
    if args.get("length_pct") is not None:
        lp = [float(x) for x in args["length_pct"]]
        if len(lp) != 3 or not lp[0] <= lp[1] <= lp[2]:
            raise ToolError("length_pct: [min, start, max] in % of the guided wavelength")
        kw["length_pct"] = tuple(lp)
    if args.get("sweep_ghz") is not None:
        sw = [float(x) for x in args["sweep_ghz"]]
        if len(sw) != 3 or not sw[1] > sw[0] or sw[2] <= 0:
            raise ToolError("sweep_ghz: [start, stop, step] with start < stop")
        kw["sweep"] = tuple(sw)
    try:
        spec = HairpinSpec(**kw)
        if spec.sweep[0] > min([spec.passband[0]] + [a for a, _ in spec.stopbands]) + 1e-9 or \
                spec.sweep[1] < max([spec.passband[1]] + [b for _, b in spec.stopbands]) - 1e-9:
            raise ValueError("The sweep must cover the passband and the stopbands (the goals are evaluated on it)")
        d, nom = hairpin_design(spec)
    except ValueError as e:
        raise ToolError(str(e)) from None
    circ = None
    if spec.optimization:
        # the circuit model of the filter, the coarse model of the space mapping optimization HairpinSM; it is
        # added first, so that the 3D design stays the shown one
        from ..model.filters import circuit_name, hairpin_circuit
        taken = {x.name for x in ctx.proj.designs}
        base, i = d.name, 1
        while d.name in taken:
            i += 1
            d.name = f"{base}_{i}"
        circ = hairpin_circuit(spec, circuit_name(d.name))
        k, stem = 1, circ.name
        while circ.name in taken:
            k += 1
            circ.name = f"{stem}_{k}"
        for o in d.optimizations:
            if o.props.get("CoarseModel"):
                o.props["CoarseModel"] = circ.name
        ctx.proj.designs.append(circ)
    errors = _new_design_ctx(ctx, d, f"hairpin filter {d.name}")
    return {"design": d.name, **({"circuit_model": circ.name} if circ else {}), "variables": d.variables, "stopbands_ghz": spec.stopbands, "sweep_ghz": spec.sweep,
            "ranges_mm": nom["ranges"], "warnings": nom["warnings"],
            **({"geometry_errors": errors} if errors else {}),
            "optimizations": [{"name": o.name, "optimizer": o.props.get("Optimizer", "Conjugate Gradient"),
                               "variables": [v["name"] for v in o.variables if v.get("include")],
                               "goals": len(o.goals)} for o in d.optimizations],
            "next": "run_simulation for the start design; run_simulation(optimization=...) and apply_optimization. "
                    "Fastest: HairpinSM (space mapping: the circuit model is optimized in seconds, then a few 3D "
                    "solves correct it). Near the goal, the Derivative Trust Region on 3 to 4 variables needs far "
                    "fewer solves than the conjugate gradient on all six"}


def t_create_hairpin_diplexer(args):
    from ..model.diplexer import ChannelSpec, DiplexerSpec, circuit_name, diplexer_circuit, diplexer_design
    ctx = load(args, design_required=False)
    mat, er, tand = _substrate(ctx, args.get("material"), DiplexerSpec.material)
    chans = []
    for key in ("channel_a", "channel_b", "channel_c"):
        c = args.get(key) or {}
        if key == "channel_c" and not c:
            continue
        if "passband_ghz" not in c:
            raise ToolError(f"{key}: give passband_ghz [start, stop]")
        chans.append(ChannelSpec(n=int(c.get("resonators", 3)), passband=_pair(c["passband_ghz"], "passband_ghz"),
                                 insertion_loss=float(c.get("insertion_loss_db", 2.0)),
                                 return_loss=float(c.get("return_loss_db", 12.0)),
                                 ripple=float(c.get("ripple_db", 1.0)), rejection=float(c.get("rejection_db", 15.0))))
    junction = args.get("junction", "tee")
    if junction not in ("tee", "resonator"):
        raise ToolError("junction must be 'tee' or 'resonator'")
    kw = dict(channels=chans, isolation=float(args.get("isolation_db", 25.0)), material=mat, er=er, tand=tand,
              optimization=bool(args.get("optimization", True)), name=args.get("name") or "", junction=junction)
    for key, attr in (("height_mm", "h"), ("copper_um", "t"), ("resonator_impedance", "z_res"),
                      ("feed_impedance", "z_feed"), ("inner_width_mm", "inner"), ("feed_mm", "feed"),
                      ("margin_mm", "margin"), ("min_feature_mm", "min_feature")):
        if args.get(key) is not None:
            kw[attr] = float(args[key])
    if args.get("gap_mm") is not None:
        kw["gap"] = _pair(args["gap_mm"], "gap_mm")
    if args.get("sweep_ghz") is not None:
        sw = [float(x) for x in args["sweep_ghz"]]
        if len(sw) != 3 or not sw[1] > sw[0] or sw[2] <= 0:
            raise ToolError("sweep_ghz: [start, stop, step] with start < stop")
        kw["sweep"] = tuple(sw)
    try:
        spec = DiplexerSpec(**kw)
        d, nom = diplexer_design(spec)
    except ValueError as e:
        raise ToolError(str(e)) from None
    circ = None
    if spec.optimization:
        # the diplexer as a circuit, the coarse model of DiplexerSM; added first, so that the 3D design is shown
        taken = {x.name for x in ctx.proj.designs}
        base, i = d.name, 1
        while d.name in taken:
            i += 1
            d.name = f"{base}_{i}"
        circ = diplexer_circuit(spec, circuit_name(d.name))
        k, stem = 1, circ.name
        while circ.name in taken:
            k += 1
            circ.name = f"{stem}_{k}"
        for o in d.optimizations:
            if o.props.get("CoarseModel"):
                o.props["CoarseModel"] = circ.name
        ctx.proj.designs.append(circ)
    errors = _new_design_ctx(ctx, d, f"hairpin {'triplexer' if len(chans) == 3 else 'diplexer'} {d.name}")
    return {"design": d.name, **({"circuit_model": circ.name} if circ else {}), "variables": d.variables,
            "sweep_ghz": spec.sweep, **({"junction_lines_mm": nom["j"]} if "j" in nom else {}),
            "ranges_mm": nom["ranges"],
            "warnings": [w for n in nom["channels"] for w in n["warnings"]],
            **({"geometry_errors": errors} if errors else {}),
            "optimizations": [{"name": o.name, "optimizer": o.props.get("Optimizer", "Conjugate Gradient"),
                               "variables": [v["name"] for v in o.variables if v.get("include")],
                               "goals": len(o.goals)} for o in d.optimizations],
            "next": "run_simulation for the start design; run_simulation(optimization='DiplexerSM') (space mapping: "
                    "the circuit is optimized first, then a few 3D solves correct it) and apply_optimization"}


# ------------------------------------------------------------------------------------------------
# design wizard (model/structures)
# ------------------------------------------------------------------------------------------------
# the structures with their own designer dialog (Designer in the catalogue): the fields of their specification,
# as create_structure(spec=...) takes them, what they build and how they are optimized
_COMMON = ("material", "height_mm", "copper_um", "min_feature_mm", "name")


def _designer(st) -> dict:
    return DESIGNERS[st.designer]


def _optimization_text(st) -> str:
    if st.designer:
        return _designer(st)["optimization"]
    if st.kind == "3d":
        how = ("a few 3D solves with the derivative tuning model" if st.optimizer == "Derivative Trust Region"
               else "3D solves")
        on = "the sweep of the band" if st.solution.endswith("Sweep") else "the adaptive solution at the frequency"
        return f"{st.optimizer} on the 3D design ({on}; {how})"
    return (f"{st.optimizer} on the circuit, multi-fidelity: the circuit is the coarse model, a few 3D solves of "
            "the 3D design correct it (multi_fidelity=false: circuit only)")


def _builds_text(st) -> str:
    if st.designer:
        return _designer(st)["builds"]
    if st.key == "array":
        return ("3D designs of the elements and the array, the feed network as a circuit; the element is the "
                "side-fed patch, any 3D design of the project with one port on its edge (spec element "
                "'3D design', design '<name>'), or none: the feed network alone with a port at every feed point "
                "(element 'None')")
    return "3D design" if st.kind == "3d" else "circuit and its 3D layout with the same variables"


def _solver(args, key: str = "patch") -> str:
    """The solver choice of create_structure (planar_stage.SOLVERS), checked against the structure."""
    from ..model.planar_stage import NOT_PLANAR, PLANAR_STRUCTURES, solver_choice, why_fem_only
    try:
        s = solver_choice(args.get("solver"))
    except ValueError as e:
        raise ToolError(str(e)) from None
    if s != "FEM" and key not in PLANAR_STRUCTURES:
        raise ToolError(f"solver '{s}': {why_fem_only(key)}. Use solver 'FEM' here"
                        + ("" if key in NOT_PLANAR else ", then set_design(solution_type='Planar MoM') on the 3D design")
                        + f"; the solver choice is for {', '.join(PLANAR_STRUCTURES)}")
    return s


def _solver_result(d: Design, solver: str) -> dict:
    """What create_structure says about the solver choice: the designs, the optimization and what MoM leaves out."""
    from ..model.planar_stage import LIMITS
    opt = d.optimizations[0].name if d.optimizations else ""
    if solver == "MoM":
        return {"solver": solver,
                "planar_limits": f"Planar MoM: {LIMITS}",
                "next": f"run_simulation(design='{d.name}', optimization='{opt}') tunes the design with planar solves "
                        "(seconds each; the trust region samples its model with a few solves per round); then "
                        "apply_optimization. Verify in 3D (set_design SolutionType Modal) before building"}
    planar = d.optimizations[0].props.get("PlanarStage", "") if d.optimizations else ""
    return {"solver": solver, "planar_design": planar,
            "planar_limits": f"Planar MoM (first stage): {LIMITS}",
            "next": f"run_simulation(design='{d.name}', optimization='{opt}') optimizes the planar copy {planar} "
                    "first (planar solves, seconds each), then continues on the 3D design from its optimum (FEM "
                    "solves with the derivative tuning model); then apply_optimization. "
                    f"run_simulation(design='{planar}', optimization='{opt}') runs the planar stage alone"}


def t_list_structures(args):
    from ..model import structures as ST
    from ..model.planar_stage import LIMITS, PLANAR_STRUCTURES, SOLVERS
    key = args.get("key")
    if key and key not in {st.key for st in ST.CATALOG}:
        raise ToolError(f"No structure '{key}'; keys: {', '.join(st.key for st in ST.CATALOG)}")
    if args.get("brief") and not key:
        return {"structures": [f"{st.key}: {st.title}. {st.use}" for st in ST.CATALOG if st.status == ST.AVAILABLE],
                "planned": [st.title for st in ST.CATALOG if st.status != ST.AVAILABLE],
                "next": "list_structures(key=...) for the fields of one, then create_structure(key=..., spec=...)"}
    out = []
    for st in ST.CATALOG:
        if key and st.key != key:
            continue
        row = {"key": st.key, "title": st.title, "category": st.category, "status": st.status,
               "description": st.description, "use": st.use, "ports": st.ports}
        if st.status == ST.AVAILABLE:
            row["builds"] = _builds_text(st)
            row["optimization"] = _optimization_text(st)
            if st.designer:
                dz = _designer(st)
                row["fields"] = [{"key": k, "required": k in dz["required"]} | v for k, v in dz["spec"].items()]
                row["substrate_default"] = dz["material"]
            else:
                row["fields"] = [({"key": f.key, "label": f.label, "type": "name of a 3D design of the project",
                                   "default": f.default} if f.design else
                                  {"key": f.key, "label": f.label, "default": f.default, "unit": f.unit,
                                   "min": f.lo, "max": f.hi})
                                 | ({"choices": list(f.choices)} if f.choices else {})
                                 | ({"help": f.help} if f.design and f.help else {})
                                 | ({"only_if": {f.only[0]: list(f.only[1]) if isinstance(f.only[1], tuple)
                                                 else f.only[1]}} if f.only else {})
                                 for f in st.fields]
                row["substrate_default"] = ST.Substrate.material
        if st.needs:
            row["needs"] = st.needs
        if st.key in PLANAR_STRUCTURES and st.status == ST.AVAILABLE:
            row["solvers"] = list(SOLVERS)
            row["planar"] = PLANAR_STRUCTURES[st.key]
        out.append(row)
    return {"categories": dict(ST.CATEGORIES), "structures": out,
            "next": "create_structure(key=..., spec={field: value}) for any available structure (antennas, filters "
                    "and the rest alike); fields left out keep their defaults; material, height_mm, copper_um "
                    "set the substrate",
            "solvers": "structures with 'solvers' also fit the planar solver: create_structure(solver='MoM') "
                       "optimizes and solves with the method of moments (seconds per solve), solver='MoM then FEM' "
                       "optimizes a planar copy first and fine-tunes the 3D design from its optimum. Planar MoM: "
                       + LIMITS}


def _create_designer(ctx: Ctx, st, args) -> dict:
    """A structure with its own designer (patch, hairpin, diplexer) from create_structure: its spec as the
    arguments of the designer."""
    dz = _designer(st)
    spec = dict(args.get("spec") or {})
    for a, b in dz.get("aliases", {}).items():
        if a in spec and b not in spec:
            spec[b] = spec.pop(a)
    unknown = sorted(set(spec) - set(dz["spec"]) - set(_COMMON))
    if unknown:
        raise ToolError(f"{st.title}: unknown field(s) {unknown}; fields: {', '.join(dz['spec'])}")
    missing = [k for k in dz["required"] if k not in spec]
    if missing:
        raise ToolError(f"{st.title}: give spec {missing} (see list_structures)")
    a = {k: v for k, v in args.items() if k not in ("key", "spec", "range_pct", "multi_fidelity")} | spec
    r = dz["handler"](a)
    opts = r.pop("optimizations", None)
    if opts is None and isinstance(r.get("optimization"), dict):
        opts = [r["optimization"]]
    first = next((o["name"] for o in opts or [] if o["name"].endswith("SM")), (opts or [{}])[0].get("name"))
    return {"structure": st.key, "design_3d": r.pop("design"), "optimization": first,
            **{k: v for k, v in r.items() if k != "optimization"}, "optimizations": opts or []}


def t_create_structure(args):
    from ..model import structures as ST
    ctx = load(args, design_required=False)
    try:
        st = ST.structure(str(args["key"]).strip().lower())
    except KeyError as e:
        raise ToolError(str(e)) from None
    if isinstance(args.get("spec"), dict) and "solver" in args["spec"]:
        args = {**args, "spec": {k: v for k, v in args["spec"].items() if k != "solver"},
                "solver": args.get("solver") or args["spec"]["solver"]}
    solver = _solver(args, st.key)
    if st.designer:
        return _create_designer(ctx, st, args)
    sub = ST.Substrate()
    mat, er, tand = _substrate(ctx, args.get("material"), sub.material)
    sub = ST.Substrate(material=mat, er=er, tand=tand, h=float(args.get("height_mm", sub.h)),
                       t=float(args.get("copper_um", sub.t)), min_feature=float(args.get("min_feature_mm",
                                                                                           sub.min_feature)))
    try:
        r = st.create(args.get("spec") or {}, sub, name=args.get("name") or "",
                      range_pct=float(args.get("range_pct", 20.0)),
                      multi_fidelity=bool(args.get("multi_fidelity", True)), project=ctx.proj)
    except ValueError as e:
        raise ToolError(str(e)) from None
    known = {m.name for m in ctx.proj.materials}
    ctx.proj.materials.extend(m for m in r.materials if m.name not in known)
    if len(r.designs) == 1:                    # an antenna: the 3D design holds the optimization
        d3 = r.designs[0]
        errors = _new_design_ctx(ctx, d3, f"{st.title} {d3.name}", solver)
        return {"structure": st.key, "design_3d": d3.name, "optimization": r.optimization,
                "variables": [{"name": v.name, "start": v.text(), "min": v.text(v.lo), "max": v.text(v.hi),
                               "meaning": v.meaning, "optimized": v.include} for v in r.synthesis.variables],
                "synthesis": r.synthesis.note, "goals": d3.optimizations[0].goals, "warnings": r.warnings,
                **({"geometry_errors": errors} if errors else {}),
                "next": f"run_simulation(design='{d3.name}', optimization='{r.optimization}') tunes the design on the "
                        "adaptive solution at the frequency (a few 3D solves); then apply_optimization",
                **(_solver_result(d3, solver) if solver != "FEM" else {})}
    if solver != "FEM" and not r.optimization:
        raise ToolError(f"solver '{solver}' applies to the side-fed patch element (its optimization); this "
                        f"{st.title} has none. Use solver 'FEM' or element 'Side-fed patch'")
    if r.notes and not r.optimization:         # an array of another element, or its feed network alone
        main = next(d for d in r.designs if d.name == r.main)
        ctx.proj.designs.extend(d for d in r.designs if d is not main)
        errors = _new_design_ctx(ctx, main, f"{st.title} {main.name}")
        feed_only = getattr(main, "kind", "3d") == "circuit"
        return {"structure": st.key, ("circuit" if feed_only else "design_3d"): main.name,
                "designs": [{"name": d.name, "kind": getattr(d, "kind", "3d"), "about": r.notes.get(d.name, "")}
                            for d in r.designs],
                "synthesis": r.synthesis.note, "warnings": r.warnings,
                **({"geometry_errors": errors} if errors else {}),
                "next": ("put the elements on the feed network: edit_circuit on the circuit, an EM block "
                         "(Design = the element's 3D design, OwnBoard False) in place of each port 2 ... N+1 at "
                         "the same spot, then circuit_layout(action='create'); or draw the elements in the 3D design"
                         if feed_only else
                         "run_simulation on the elements' design, then set_sources(from_circuit) with the feed "
                         "circuit for the far field of the array with its network; the whole-array circuit "
                         "(when made) becomes one 3D model with circuit_layout(action='create')")}
    if r.notes:                                # several designs (a patch array): the main one holds the optimization
        main = next(d for d in r.designs if d.name == r.main)
        ctx.proj.designs.extend(d for d in r.designs if d is not main)
        errors = _new_design_ctx(ctx, main, f"{st.title} {main.name}", solver)
        more = _solver_result(main, solver) if solver != "FEM" else {}
        return {"structure": st.key, "design_3d": main.name, "optimization": r.optimization,
                "designs": [{"name": d.name, "kind": getattr(d, "kind", "3d"), "about": r.notes.get(d.name, "")}
                            for d in r.designs],
                "variables": [{"name": v.name, "start": v.text(), "min": v.text(v.lo), "max": v.text(v.hi),
                               "meaning": v.meaning, "optimized": v.include} for v in r.synthesis.variables],
                "synthesis": r.synthesis.note, "goals": main.optimizations[0].goals, "warnings": r.warnings,
                **({"geometry_errors": errors} if errors else {}),
                "next": f"run_simulation(design='{main.name}', optimization='{r.optimization}') tunes the element; "
                        "apply_optimization, then set the tuned variables in the other 3D designs that share them; "
                        "the whole-array circuit becomes one 3D model with circuit_layout(action='create')",
                **({"solver": solver, "planar_limits": more["planar_limits"],
                    "element_optimization": more["next"]} if more else {})}
    circ, d3 = r.designs
    ctx.proj.designs.append(d3)                # the circuit is added last: it holds the optimization, shown next
    errors = _new_design_ctx(ctx, circ, f"{st.title} {circ.name}")
    return {"structure": st.key, "circuit": circ.name, "design_3d": d3.name, "optimization": r.optimization,
            "variables": [{"name": v.name, "start": v.text(), "min": v.text(v.lo), "max": v.text(v.hi),
                           "meaning": v.meaning, "optimized": v.include} for v in r.synthesis.variables],
            "synthesis": r.synthesis.note, "goals": circ.optimizations[0].goals, "warnings": r.warnings,
            **({"geometry_errors": errors} if errors else {}),
            "next": f"run_simulation(design='{circ.name}') for the circuit start values; "
                    f"run_simulation(design='{circ.name}', optimization='{r.optimization}') optimizes on the "
                    "circuit and corrects with a few 3D solves of the 3D design (multi-fidelity); then "
                    "apply_optimization"}


# ------------------------------------------------------------------------------------------------
# optimization result into the design
# ------------------------------------------------------------------------------------------------
def t_apply_optimization(args):
    from ..solver.parametric import adopt_evaluation, evaluation_dir, optimization_setup
    from ..solver.results import _safe, studies_dir
    ctx = load(args)
    d = ctx.des
    name = args["optimization"]
    op = next((o for o in d.optimizations if o.name == name), None)
    if op is None:
        raise ToolError(f"No optimization named '{name}'; optimizations: {[o.name for o in d.optimizations]}")
    if not ctx.proj.path:
        raise ToolError("The project is not saved yet")
    hist = studies_dir(ctx.proj.path, d.name) / _safe(name) / "history.json"
    try:
        rows = json.loads(hist.read_text(encoding="utf-8")).get("evaluations", [])
    except (OSError, ValueError):
        rows = []
    ok = [r for r in rows if r.get("cost") is not None]
    if not ok:
        raise ToolError(f"{name} has no evaluated design yet (run_simulation(optimization=...))")
    if args.get("evaluation") is not None:
        row = next((r for r in rows if r.get("eval") == int(args["evaluation"])), None)
        if row is None or row.get("cost") is None:
            raise ToolError(f"Evaluation {args['evaluation']} of {name} has no result")
    else:
        row = min(ok, key=lambda r: r["cost"])
    if ctx.gui is not None:
        ctx.gui.call("apply_evaluation", design=d.name, optimization=name, row=row)
        return {"applied": row["variables"], "evaluation": row["eval"], "cost": row["cost"], "in_window": True}
    pv = ctx.proj.variables
    for k, v in row["variables"].items():
        if k in pv and k not in d.variables:
            pv[k] = v
        else:
            d.variables[k] = v
    commit(ctx, f"apply {name}")
    res = {"applied": row["variables"], "evaluation": row["eval"], "cost": row["cost"]}
    setup = optimization_setup(op)
    if d.kind == "circuit":                     # analyzing the circuit again takes milliseconds
        from ..solver.circuit import CircuitError, run_setup
        if any(s.name == setup for s in d.setups):
            try:
                run_setup(ctx.proj, d, d.setup(setup))
                res["solution"] = f"{setup} analyzed with the applied values"
            except CircuitError as e:
                res["solution"] = f"{setup} could not be analyzed: {e}"
        return res
    folder = evaluation_dir(ctx.proj.path, d.name, name, row["eval"])
    if any(s.name == setup for s in d.setups) and folder.exists():
        try:
            adopt_evaluation(ctx.proj, d, setup, folder)
            res["solution"] = f"the solution of evaluation {row['eval']} is now the solution of {setup}"
        except Exception as e:  # noqa: BLE001
            res["solution"] = f"not taken over ({e}); analyze {setup} again"
    return res


# ------------------------------------------------------------------------------------------------
# derivative tuning
# ------------------------------------------------------------------------------------------------
def _tuning_target(ctx: Ctx, args) -> tuple[str, str, Path]:
    from ..solver.results import results_dir
    from ..solver.tuning import ADAPTIVE, tuning_path
    d = ctx.des
    if not d.setups:
        raise ToolError("The design has no analysis setup")
    if not ctx.proj.path:
        raise ToolError("The project is not saved yet")
    setup = args.get("setup") or d.setups[0].name
    st = next((s for s in d.setups if s.name == setup), None)
    if st is None:
        raise ToolError(f"Setup '{setup}' not found")
    sweep = args.get("sweep") or ADAPTIVE
    if sweep != ADAPTIVE and not any(w.name == sweep for w in st.sweeps):
        raise ToolError(f"Sweep '{sweep}' not found; sweeps: {[w.name for w in st.sweeps]} or {ADAPTIVE}")
    out = results_dir(ctx.proj.path, d.name, setup)
    return setup, sweep, tuning_path(out, sweep)


def t_compute_tuning(args):
    from ..solver.optimization import split_value
    from ..solver.results import results_dir, run_status
    ctx = load(args)
    d = ctx.des
    setup, sweep, path = _tuning_target(ctx, args)
    variables = list(args.get("variables") or [])
    if not 1 <= len(variables) <= 6:
        raise ToolError("Give 1 to 6 design variables")
    for v in variables:
        if v not in d.variables or split_value(d.variables[v]) is None:
            ok = [k for k, x in d.variables.items() if split_value(x) is not None]
            raise ToolError(f"'{v}' is not a design variable with a plain value; tunable: {ok}")
    points = int(args.get("points") or 51)
    if run_status(results_dir(ctx.proj.path, d.name, setup)).get("state") != "done":
        raise ToolError(f"Analyze {setup} first (with the current design): the derivatives are computed on its "
                        "adaptive mesh")
    tune = json.dumps({"sweep": sweep, "variables": variables, "points": points})
    from ..solver.tuning import write_tuning_status
    if ctx.gui is not None:
        p = path.parent
        try:
            path.unlink(missing_ok=True)    # an older model would read as the new one while this one is computed
        except OSError:
            pass
        write_tuning_status(p, sweep, "queued", variables=variables)
        try:
            r = ctx.gui.call("tuning", design=d.name, setup=setup, tuning=tune)
        except Exception:
            write_tuning_status(p, sweep, "not computed")
            raise
        return {"started": True, "in_window": True, **(r or {}),
                "next": "get_tuning with wait_seconds until the model is there, then get_tuning(values=...)"}
    p = S.procs.get(str(path))
    if p is not None and p.poll() is None:
        raise ToolError("This tuning model is being computed already")
    path.unlink(missing_ok=True)
    out = path.parent
    write_tuning_status(out, sweep, "queued", variables=variables)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env.update(PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", PYTHONUTF8="1", HERTZON_TUNING=tune,
               HERTZON_MESH_ONLY="0", HERTZON_ONLY_SWEEP="")
    n = int(args.get("cores") or 0) or (os.cpu_count() or 1)
    env["HERTZON_CORES"] = str(n)
    from .clients import python_exe
    log = open(out / "tuning.log", "wb")
    kw = {"creationflags": 0x08000000} if os.name == "nt" else {"start_new_session": True}
    S.procs[str(path)] = subprocess.Popen([python_exe(), "-m", "hertzon.solver.run", ctx.proj.path, d.name, setup,
                                           str(out)], stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                          env=env, cwd=str(Path(ctx.proj.path).parent), **kw)
    log.close()
    return {"started": True, "in_window": False, "setup": setup, "sweep": sweep, "variables": variables,
            "next": "get_tuning with wait_seconds until the model is there, then get_tuning(values=...)"}


def _alive(pid) -> bool:
    try:
        import psutil
        pr = psutil.Process(int(pid))
        return pr.status() != "zombie" and "hertzon.solver.run" in " ".join(pr.cmdline())
    except Exception:  # noqa: BLE001
        return False


def _tuning_state(ctx: Ctx, setup: str, sweep: str, path: Path) -> tuple[str, dict]:
    """(state, details) of the tuning model of a sweep: running, queued, done, failed or not computed.
    A job of the window that ended without a model is "failed" (with its error when the solver wrote one),
    not "not computed": that reads as if the model had never been asked for."""
    from ..solver.tuning import read_tuning_status
    st = read_tuning_status(path.parent, sweep)
    p = S.procs.get(str(path))
    if p is not None and p.poll() is None:
        return "running", {}
    if ctx.gui is not None:
        try:
            q = ctx.gui.call("queue", timeout=10)
        except live.LinkError:
            q = None
        if q is None:
            # the window does not answer (busy): a requested model is still on its way
            if st.get("state") in ("queued", "running") and not path.exists():
                return "running", {"note": "the Hertzon window did not answer; the model is still being computed"}
            q = {}
        key = f"{Path(ctx.proj.path).stem} - {ctx.des.name} - {setup} : tuning {sweep}"
        if q.get("running") == key:
            return "running", {}
        if key in (q.get("queued") or []):
            return "queued", {}
    if st.get("state") == "failed":
        det = {"error": st.get("error") or "the tuning model failed"}
        if st.get("step"):
            det["failed_in"] = st["step"]
        if st.get("traceback"):
            det["traceback_tail"] = st["traceback"][-1500:]
        return "failed", det
    if path.exists():
        return "done", {}
    if st.get("state") == "running" and _alive(st.get("pid")):
        return "running", {}        # e.g. started by an earlier MCP server
    if p is not None or st.get("state") in ("queued", "running"):
        return "failed", {"error": "the tuning job ended without a model (aborted, or the solver stopped); see the "
                                   "Message Manager of the Hertzon window or tuning.log"}
    return "not computed", {}


def t_get_tuning(args):
    from ..solver.optimization import in_unit
    from ..solver.tuning import TuningModel
    ctx = load(args)
    d = ctx.des
    setup, sweep, path = _tuning_target(ctx, args)
    wait = max_wait(args.get("wait_seconds"))
    t0 = time.time()
    while True:
        state, details = _tuning_state(ctx, setup, sweep, path)
        if state not in ("running", "queued") or time.time() - t0 >= wait:
            break
        if not pause(min(3.0, max(0.2, wait - (time.time() - t0)))):
            break
    if state != "done":
        res = {"setup": setup, "sweep": sweep, "state": state, **details}
        logf = path.parent / "tuning.log"
        if state == "failed" and logf.exists():
            res["log"] = logf.read_text(encoding="utf-8", errors="replace").splitlines()[-12:]
        return res
    try:
        m = TuningModel(path)
    except Exception as e:  # noqa: BLE001
        raise ToolError(f"The tuning model could not be read ({e}); compute it again") from None
    ev = d.evaluator(ctx.proj)
    dp = np.zeros(len(m.variables))
    notes = []
    vals = dict(args.get("values") or {})
    for k, v in vals.items():
        if k not in m.variables:
            raise ToolError(f"'{k}' is not in the tuning model; its variables: {m.variables}")
        i = m.variables.index(k)
        try:
            x = in_unit(_s(v), m.units[i], ev)
        except Exception as e:  # noqa: BLE001
            raise ToolError(f"{k}: {e}") from None
        dp[i] = x - m.values[i]
        lo, hi = m.ranges[i]
        if not lo - 1e-12 <= dp[i] <= hi + 1e-12:
            notes.append(f"{k} = {_s(v)} is outside the tuning range: the result is an extrapolation")
    Sm, _ = m.sparams(dp)
    out = {"setup": setup, "sweep": sweep, "state": "done",
           "variables": [{"name": n, "solved": f"{m.values[i]:.6g}{m.units[i]}",
                          "range": f"{m.values[i] + m.ranges[i][0]:.6g} .. {m.values[i] + m.ranges[i][1]:.6g} "
                                   f"{m.units[i]}",
                          "value": f"{m.values[i] + dp[i]:.6g}{m.units[i]}"} for i, n in enumerate(m.variables)],
           "rows": sp_table(m.freq_out, np.asarray(Sm), args, ev)}
    cur = [n for n in m.variables if d.variables.get(n) != f"{m.values[m.variables.index(n)]:g}{m.units[m.variables.index(n)]}"]
    if cur and not vals:
        out["note"] = "the design variables differ from the solved values of the model"
    if notes:
        out["warnings"] = notes
    out["hint"] = "set_design(variables=...) applies values; analyze again to confirm them"
    return out


# ------------------------------------------------------------------------------------------------
# circuits
# ------------------------------------------------------------------------------------------------
def _circuit(ctx: Ctx) -> Design:
    if getattr(ctx.des, "kind", "3d") != "circuit":
        circs = [x.name for x in ctx.proj.designs if getattr(x, "kind", "3d") == "circuit"]
        raise ToolError(f"'{ctx.des.name}' is not a circuit design; circuit designs: {circs} (create_circuit)")
    return ctx.des


def _pin_ref(d: Design, ref: str) -> tuple[int, int]:
    from ..model import circuit as CK
    name, _, k = str(ref).partition(":")
    c = next((x for x in d.components if x.name == name), None)
    if c is None:
        raise ToolError(f"No part '{name}' (pin references are 'Part:pin', e.g. 'MS1:2')")
    ps = CK.pins(c)
    try:
        i = int(k or 1) - 1
    except ValueError:
        raise ToolError(f"'{ref}': the pin is a number from 1") from None
    if not 0 <= i < len(ps):
        raise ToolError(f"{name} has {len(ps)} pin(s)")
    return ps[i]


def _snap(v) -> int:
    from ..model.circuit import GRID
    return int(round(float(v) / GRID)) * GRID


def circuit_summary(proj, d: Design, library: bool = False) -> dict:
    from ..model import circuit as CK
    from ..model.circuit_layout import LINK
    ids, _ = CK.nets(d.components, d.wires)
    nets: dict[int, list[str]] = {}
    parts = []
    for c in d.components:
        ps = CK.pins(c)
        pn = []
        for k, q in enumerate(ps):
            node = ids.get(q)
            pn.append(node)
            if node is not None:
                nets.setdefault(node, []).append(f"{c.name}:{k + 1}")
        parts.append({"name": c.name, "type": c.type, "x": c.x, "y": c.y, "rot": c.rot,
                      **({"mirror": True} if c.mirror else {}), "props": c.props, "pins": [list(q) for q in ps],
                      "pin_nets": pn})
    open_pins = [p for p in sum((v for v in nets.values() if len(v) == 1), [])
                 if not p.split(":")[0].startswith(("GND",))]
    out = {"design": d.name, "kind": "circuit", "settings": d.settings, "variables": d.variables,
           "parts": parts, "wires": [{"index": i, "points": w.points} for i, w in enumerate(d.wires)],
           "nets": {("ground" if k == 0 else f"n{k}"): v for k, v in sorted(nets.items())},
           "unconnected_pins": open_pins,
           "ports": [c.name for c in CK.port_order(d.components)],
           "setups": [{"name": s.name, "sweeps": [{"name": w.name, "props": w.props} for w in s.sweeps]}
                      for s in d.setups],
           "layouts": [x.name for x in proj.designs if x.settings.get(LINK) == d.name],
           "em_designs": [x.name for x in proj.designs if getattr(x, "kind", "3d") == "3d" and x.excitations]}
    if library:
        out["library"] = circuit_library()
    return out


def circuit_library() -> dict:
    from ..model import circuit as CK
    return {k: {"label": t.label, "category": t.category, "props": t.props,
                "pins": [list(p) for p in t.pins] or "one per port (N-port block)", "help": t.help}
            for k, t in CK.TYPES.items()}


def t_create_circuit(args):
    from ..model import circuit as CK
    from ..model.design import circuit_setup
    ctx = load(args, design_required=False)
    d = Design(name=args.get("name") or "Circuit1", kind="circuit")
    d.setups = [circuit_setup()]
    if args.get("substrate", True):
        d.components.append(CK.Component("Sub1", "SUBST", -200, -150, 0, dict(CK.TYPES["SUBST"].props)))
    _new_design_ctx(ctx, d, f"circuit {d.name}")
    return {**circuit_summary(ctx.proj, d, library=bool(args.get("include_library", True))),
            "next": "edit_circuit to place parts and connect pins; run_simulation; get_results kind=sparameters"}


def t_get_circuit(args):
    ctx = load(args)
    return circuit_summary(ctx.proj, _circuit(ctx), bool(args.get("include_library")))


def _part_props(ctype: str, props: dict | None, base: dict) -> dict:
    from ..model import circuit as CK
    out = dict(base)
    allowed = set(CK.TYPES[ctype].props) | ({"Ports"} if ctype in CK.NPORT_TYPES else set())
    if ctype in ("R", "L", "C", "SRLC", "PRLC"):
        # in the 3D layout: Footprint puts the part on the pads of a package (for example "R_0402"), Gap is pad to
        # pad without one (a part that closes a loop takes the gap it finds there)
        allowed |= {"Footprint", "Gap"}
    for k, v in (props or {}).items():
        if k not in allowed:
            raise ToolError(f"{ctype} has no property '{k}'. Properties: {sorted(allowed)}")
        out[k] = _s(v)
        if k == "RoughnessModel":
            from ..model import schema
            models = next(p.choices for p in schema.BOUNDARIES["Finite Conductivity"] if p.name == k)
            if out[k] not in models:
                raise ToolError(f"RoughnessModel is one of {', '.join(models)}")
    return out


def _em_ports(ctx: Ctx, c) -> None:
    """A 3D design block gets one pin per port of its design."""
    if c.type != "EM":
        return
    name = c.props.get("Design", "")
    src = next((x for x in ctx.proj.designs if x.name == name and getattr(x, "kind", "3d") == "3d"), None)
    if src is None:
        raise ToolError(f"{c.name}: Design must name a 3D design of the project; 3D designs: "
                        f"{[x.name for x in ctx.proj.designs if getattr(x, 'kind', '3d') == '3d']}")
    n = len(src.ports())
    if not n:
        raise ToolError(f"{c.name}: {name} has no ports")
    c.props["Ports"] = str(n)


def _place(d: Design, c, spec: dict) -> None:
    """Position of a part: x/y, or 'attach' = 'Part:pin' puts its pin 'pin' (default 1) on that pin."""
    from ..model import circuit as CK
    if spec.get("attach"):
        tx, ty = _pin_ref(d, spec["attach"])
        offs = [(dx, -dy if c.mirror else dy) for dx, dy in CK.pin_offsets(c)]
        k = int(spec.get("pin", 1)) - 1
        if not 0 <= k < len(offs):
            raise ToolError(f"{c.name} has {len(offs)} pin(s)")
        rx, ry = CK.rotate(*offs[k], c.rot)
        c.x, c.y = tx - rx, ty - ry
    else:
        if "x" in spec:
            c.x = _snap(spec["x"])
        if "y" in spec:
            c.y = _snap(spec["y"])


def _route(a: tuple[int, int], b: tuple[int, int], via: list | None = None) -> list[list[int]]:
    pts = [list(a)]
    for q in via or []:
        pts.append([_snap(q[0]), _snap(q[1])])
    last = pts[-1]
    if last[0] != b[0] and last[1] != b[1]:
        pts.append([b[0], last[1]])
    pts.append(list(b))
    out = []
    for p in pts:
        if not out or out[-1] != p:
            out.append(p)
    return out


def t_edit_circuit(args):
    from ..model import circuit as CK
    ctx = load(args)
    d = _circuit(ctx)
    changed = []
    for name in args.get("remove") or []:
        c = next((x for x in d.components if x.name == name), None)
        if c is None:
            raise ToolError(f"No part '{name}'")
        d.components.remove(c)
        changed.append(f"removed {name}")
    if args.get("remove_wires"):
        idx = sorted({int(i) for i in args["remove_wires"]}, reverse=True)
        for i in idx:
            if not 0 <= i < len(d.wires):
                raise ToolError(f"No wire {i}; wires 0..{len(d.wires) - 1}")
            del d.wires[i]
        changed.append(f"removed wire(s) {sorted(idx)}")
    for spec in args.get("add") or []:
        ctype = spec.get("type")
        if ctype not in CK.TYPES:
            raise ToolError(f"Unknown part type '{ctype}'; types: {list(CK.TYPES)} (get_circuit include_library)")
        name = spec.get("name") or CK.next_name(d.components, ctype)
        if any(x.name == name for x in d.components):
            raise ToolError(f"A part named '{name}' exists")
        c = CK.Component(name, ctype, 0, 0, int(spec.get("rot", 0)) % 360, {}, bool(spec.get("mirror", False)))
        if c.rot % 90:
            raise ToolError("rot is 0, 90, 180 or 270")
        c.props = _part_props(ctype, spec.get("props"), dict(CK.TYPES[ctype].props))
        _em_ports(ctx, c)
        if ctype == "SNP":
            f = c.props.get("File", "")
            if f:
                c.props["File"] = _abspath(f)
                import re
                m = re.search(r"\.s(\d+)p$", f.lower())
                if m:
                    c.props["Ports"] = m.group(1)
        _place(d, c, spec)
        d.components.append(c)
        changed.append(f"added {name}")
        if ctype in CK.PHOTONIC_TYPES and CK.optical_sweep(d):
            changed.append("the sweep now runs from 1500 to 1600 nm (set_setup changes it)")
    for spec in args.get("modify") or []:
        c = next((x for x in d.components if x.name == spec.get("name")), None)
        if c is None:
            raise ToolError(f"No part '{spec.get('name')}'")
        if "rot" in spec:
            c.rot = int(spec["rot"]) % 360
        if "mirror" in spec:
            c.mirror = bool(spec["mirror"])
        if spec.get("props"):
            c.props = _part_props(c.type, spec["props"], c.props)
            _em_ports(ctx, c)
        _place(d, c, spec)
        if spec.get("new_name"):
            if any(x.name == spec["new_name"] for x in d.components):
                raise ToolError(f"A part named '{spec['new_name']}' exists")
            c.name = spec["new_name"]
        changed.append(f"changed {c.name}")
    for w in args.get("connect") or []:
        a, b = _pin_ref(d, w["from"]), _pin_ref(d, w["to"])
        if a != b:
            d.wires.append(CK.Wire(_route(a, b, w.get("via"))))
        changed.append(f"connected {w['from']} - {w['to']}")
    for w in args.get("wires") or []:
        pts = [[_snap(p[0]), _snap(p[1])] for p in w]
        if len(pts) < 2:
            raise ToolError("A wire needs at least two points")
        d.wires.append(CK.Wire(pts))
        changed.append("added a wire")
    for k, v in (args.get("settings") or {}).items():
        if k == CK.AUTO:
            d.settings[k] = "False" if str(v).lower() in ("false", "0", "no") else "True"
        elif k == CK.LINE_MODEL:
            if v not in ("Closed form", "Full wave"):
                raise ToolError("LineModel is 'Closed form' or 'Full wave'")
            d.settings[k] = v
        else:
            raise ToolError(f"Circuit settings: {CK.AUTO}, {CK.LINE_MODEL}")
        changed.append(f"{k} = {d.settings[k]}")
    for k, v in (args.get("variables") or {}).items():
        if v is None:
            d.variables.pop(k, None)
        else:
            d.variables[k] = _s(v)
    commit(ctx, "circuit edit")
    res = circuit_summary(ctx.proj, d)
    res["changed"] = changed
    return res


def analyze_circuit_file(ctx: Ctx, setups: list[str]) -> dict:
    """Solve a circuit design in this process (a linear network is solved at once) and write its results."""
    from ..solver import circuit as SC
    from ..solver import xsection as XS
    d = ctx.des
    if not ctx.proj.path:
        raise ToolError("Save the project first")
    ctx.proj.save(ctx.proj.path)
    if SC.full_wave(d):
        try:
            xs = list(SC.cross_sections(ctx.proj, d).values())
            fm = SC.max_frequency(ctx.proj, d)
        except SC.CircuitError as e:
            raise ToolError(str(e)) from None
        todo = XS.missing(xs, fm, ctx.proj.path) if xs and fm > 0 else []
        if todo:
            from .clients import python_exe
            XS.solve(todo, fm, ctx.proj.path, python=python_exe())
    out = {}
    for s in setups:
        t = time.time()
        try:
            _, warns = SC.run_setup(ctx.proj, d, d.setup(s))
        except SC.CircuitError as e:
            raise ToolError(f"{s}: {e}") from None
        out[s] = {"state": "done", "seconds": round(time.time() - t, 2), **({"warnings": warns} if warns else {})}
    return out


def t_circuit_layout(args):
    from ..model import circuit_layout as CL
    ctx = load(args)
    action = args.get("action", "create")
    proj = ctx.proj
    if action == "create":
        circ = _circuit(ctx)
        try:
            d, warns = CL.layout_design(proj, circ, args.get("name") or None)
        except Exception as e:  # noqa: BLE001
            raise ToolError(f"No layout could be made: {e}") from None
        errors = _new_design_ctx(ctx, d, f"3D layout of {circ.name}")
        return {"layout": d.name, "of": circ.name, "warnings": warns, "variables": d.variables,
                **({"geometry_errors": errors} if errors else {}),
                "next": "get_project(design=layout) / render_image; run_simulation(design=layout); after changing "
                        "the layout variables circuit_layout(action='to_schematic') copies them back"}
    if action == "from_3d":
        from ..model.circuit_from_3d import circuit_from_design
        try:
            d3 = proj.design(args["layout"]) if args.get("layout") else ctx.des
        except KeyError:
            raise ToolError(f"No design '{args['layout']}'") from None
        from ..model.circuit_from_3d import EM_OF
        before = {x.name for x in proj.designs}
        try:
            d, notes = circuit_from_design(proj, d3, args.get("name") or None, bool(args.get("blocks", True)))
        except Exception as e:  # noqa: BLE001
            raise ToolError(f"No circuit could be made: {type(e).__name__}: {e}") from None
        blocks = [x.name for x in proj.designs if x.name not in before and x.settings.get(EM_OF)]
        _new_design_ctx(ctx, d, f"circuit from {d3.name}")
        return {"circuit": d.name, "from": d3.name, "notes": notes, "em_blocks": blocks,
                "components": sum(1 for c in d.components if c.type not in ("LABEL", "GND")),
                "next": ("run_simulation on each em_blocks design first; " if blocks else "")
                + "run_simulation(design=circuit) and compare it with the 3D results; circuit_layout("
                  "action='calibrate') fits correction factors once the 3D design is solved"}
    if action in ("sync", "calibrate"):
        from ..model import circuit_sync as CSY
        circ = ctx.des
        if getattr(circ, "kind", "3d") != "circuit":
            cs = CSY.circuits_of(proj, circ)
            if not cs:
                raise ToolError(f"{circ.name} has no circuit made by circuit_layout(action='from_3d')")
            circ = cs[-1]
        try:
            if action == "calibrate":
                r = CSY.calibrate(proj, circ, tuple(args.get("factors") or CSY.DEFAULT_CAL))
                commit(Ctx(proj, circ, ctx.gui), f"calibrate {circ.name}")
                return {"circuit": circ.name, "solution": r.solution, "factors": r.values,
                        "rms_before": r.rms_before, "rms_after": r.rms_after, "warnings": r.warnings}
            diffs = CSY.compare(proj, circ)
            direction = args.get("direction")
            rows = [{"kind": x.kind, "name": x.name, "circuit": x.circuit, "3d": x.model,
                     "directions": list(x.directions), **({"note": x.note} if x.note else {})} for x in diffs]
            if not direction:
                return {"circuit": circ.name, "differences": rows,
                        "next": "circuit_layout(action='sync', direction='to_circuit' or 'to_3d') takes them"}
            if direction not in (CSY.TO_CIRCUIT, CSY.TO_3D):
                raise ToolError("direction is 'to_circuit' or 'to_3d'")
            done = CSY.apply(proj, circ, [(x, direction) for x in diffs if direction in x.directions])
        except CSY.SyncError as e:
            raise ToolError(str(e)) from None
        commit(Ctx(proj, circ, ctx.gui), f"sync {circ.name} {direction}")
        return {"circuit": circ.name, "done": done,
                "skipped": [r for r in rows if direction not in r["directions"]]}
    if ctx.des.kind == "circuit":
        circ = ctx.des
        names = [x.name for x in proj.designs if x.settings.get(CL.LINK) == circ.name]
        lname = args.get("layout") or (names[-1] if names else None)
        if lname is None:
            raise ToolError(f"{circ.name} has no 3D layout yet (action='create')")
    else:
        lname = args.get("layout") or ctx.des.name
    try:
        lay = proj.design(lname)
    except KeyError:
        raise ToolError(f"No design '{lname}'") from None
    if action == "update":
        try:
            warns = CL.update_layout(proj, lay)
        except Exception as e:  # noqa: BLE001
            raise ToolError(str(e)) from None
        errors = commit(Ctx(proj, lay, ctx.gui), f"rebuild {lname}")
        return {"layout": lname, "rebuilt": True, "warnings": warns, "note": "its solutions are out of date",
                **({"geometry_errors": errors} if errors else {})}
    if action == "to_schematic":
        try:
            circ, changes = CL.update_schematic(proj, lay)
        except CL.LayoutError as e:
            raise ToolError(str(e)) from None
        commit(Ctx(proj, circ, ctx.gui), f"update {circ.name} from {lname}")
        S.designs[_abspath(proj.path)] = circ.name if proj.path else None
        return {"circuit": circ.name, "from": lname, "changes": changes}
    raise ToolError("action is 'create', 'update', 'to_schematic', 'from_3d', 'sync' or 'calibrate'")


def t_import_3d_designs(args):
    from ..model.circuit_embed import import_3d_designs
    ctx = load(args, design_required=False)
    path = _abspath(args["file"])
    if not Path(path).exists():
        raise ToolError(f"File not found: {path}")
    try:
        names, warns = import_3d_designs(ctx.proj, path)
    except Exception as e:  # noqa: BLE001
        raise ToolError(f"{type(e).__name__}: {e}") from None
    if not names:
        raise ToolError("The file has no 3D design with ports")
    commit(ctx, f"3D designs from {Path(path).name}")
    return {"imported": names, "warnings": warns,
            "next": "edit_circuit add [{type: 'EM', props: {Design: name}}] places one as a block"}


# ------------------------------------------------------------------------------------------------
# edge-launch connectors at lumped ports
def _connector_summary(ctx: Ctx) -> dict:
    from ..model import connectors as CN
    out = []
    for c in ctx.des.connectors:
        row = {"name": c.name, "part": c.part, "label": CN.label(CN.part(c.part)), "port": c.port, "mode": c.mode,
               "variables": {v: ctx.des.variables.get(v) for v in CN.parts_of(c).variables},
               "wave_port": c.props.get("WavePort")}
        if c.mode == "Transition":
            row["transition_design"] = c.props.get("Transition")
            row["transition_state"] = CN.transition_state(ctx.proj, ctx.des, c)
        out.append(row)
    res = {"design": ctx.des.name, "connectors": out, "modes": CN.MODE_LABELS}
    if any(c.mode == "Transition" for c in ctx.des.connectors):
        res["cascade_design"] = CN.cascade_name(ctx.des)
        res["solve_first"] = CN.designs_to_solve(ctx.proj, ctx.des)
        res["cascade_problems"] = CN.cascade_problems(ctx.proj, ctx.des)
    return res


def t_list_edge_connectors(args):
    from ..model import connectors as CN
    it = args.get("interface")
    if it and it not in CN.INTERFACES:
        raise ToolError(f"interface: one of {list(CN.INTERFACES)}")
    q = str(args.get("search") or "").lower()
    h = args.get("board_mm")
    rows = []
    for p in CN.parts(it):
        text = " ".join(str(p.get(k, "")) for k in ("manufacturer", "part_number", "mounting", "notes")).lower()
        if q and q not in text:
            continue
        rng = [x for x in (p.get("pcb_thickness_mm") or []) if x is not None]
        if h is not None and len(rng) >= 2 and not rng[0] - 0.05 <= float(h) <= rng[1] + 0.05:
            continue
        rows.append({"id": p["id"], "label": CN.label(p), "mounting": p.get("mounting"), "f_max_GHz": CN.f_max(p),
                     "board_mm": rng or None, "launch_pin_mm": p.get("launch_pin_od_mm"),
                     "datasheet": p.get("datasheet_url")})
    return {"count": len(rows), "parts": rows[:int(args.get("limit") or 60)],
            "next": "attach_edge_connector port=<lumped port> part=<id>"}


def t_attach_edge_connector(args):
    from ..model import connectors as CN
    from .tools import tessellate
    ctx = load(args)
    if ctx.des.kind != "3d":
        raise ToolError("Connectors go into a 3D design")
    tess, errors = tessellate(ctx.proj, ctx.des)
    try:
        inst = CN.attach_connector(ctx.proj, ctx.des, args["port"], args["part"], CN.bboxes_from_tess(tess),
                                   args.get("name") or "J1")
        warns = [w for w in inst.props.get("Warnings", "").split(" | ") if w]
        mode = args.get("mode") or "Ideal"
        if mode != "Ideal":
            warns += CN.set_mode(ctx.proj, ctx.des, mode, [inst.name])
    except (KeyError, ValueError) as e:
        raise ToolError(str(e)) from None
    errs = commit(ctx, f"connector {inst.name} at {args['port']}")
    return {**_connector_summary(ctx), "warnings": warns, "geometry_errors": errs,
            "next": "set_connector_mode to switch between Ideal, Transition and 3D"}


def t_set_connector_mode(args):
    from ..model import connectors as CN
    ctx = load(args)
    names = args.get("connectors") or None
    action = args.get("action") or "mode"
    try:
        warns = []
        if action == "mode":
            warns = CN.set_mode(ctx.proj, ctx.des, args.get("mode") or "Ideal", names)
        elif action == "flatten":
            for n in names or [c.name for c in ctx.des.connectors]:
                warns += CN.flatten(ctx.proj, ctx.des, n)
        elif action == "remove":
            for n in names or []:
                CN.remove_connector(ctx.proj, ctx.des, n)
        elif action == "optimize_launch":
            for n in names or [c.name for c in ctx.des.connectors]:
                t = CN.ensure_transition(ctx.proj, ctx.des, CN.instance(ctx.des, n))
                op = CN.add_launch_optimization(t, rl_db=float(args.get("return_loss_db") or 20))
                warns.append(f"{n}: optimization '{op.name}' in {t.name}; run it there, then action "
                             "apply_footprint")
        elif action == "apply_footprint":
            for n in names or [c.name for c in ctx.des.connectors]:
                vals = CN.pull_footprint(ctx.proj, ctx.des, CN.instance(ctx.des, n))
                warns.append(f"{n}: {vals}")
        else:
            raise ToolError("action: mode, flatten, remove, optimize_launch or apply_footprint")
    except (KeyError, ValueError) as e:
        raise ToolError(str(e)) from None
    errs = commit(ctx, f"connectors: {action}")
    return {**_connector_summary(ctx), "warnings": warns, "geometry_errors": errs}


def t_get_connectors(args):
    return _connector_summary(load(args))


def render_schematic(proj, d: Design, w: int, h: int) -> list:
    """Picture of a schematic: parts as labelled boxes with their pins, wires, nets of the pins."""
    import io

    import matplotlib
    matplotlib.use("Agg")
    from matplotlib.figure import Figure
    from ..model import circuit as CK
    from ..gui import theme
    with theme.light_plots():        # the assistant's picture stays on white, also with the dark theme
        fig = Figure(figsize=(w / 100, h / 100), dpi=100)
        ax = fig.add_subplot(111)
        for wi, wr in enumerate(d.wires):
            xs, ys = zip(*wr.points)
            ax.plot(xs, [-y for y in ys], color="#2c7a2c", lw=1.4, zorder=1)
        for c in d.components:
            ps = CK.pins(c)
            if ps:
                xs = [p[0] for p in ps] + [c.x]
                ys = [p[1] for p in ps] + [c.y]
                x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
            else:
                x0, x1, y0, y1 = c.x - 30, c.x + 30, c.y - 15, c.y + 15
            pad = 8
            col = {"PORT": "#c0392b", "GND": "#555555", "SUBST": "#7f8c5a", "EM": "#2e6da4", "SNP": "#2e6da4"}.get(
                c.type, "#b9770e")
            ax.add_patch(matplotlib.patches.Rectangle((x0 - pad, -(y1 + pad)), x1 - x0 + 2 * pad, y1 - y0 + 2 * pad,
                                                      fill=False, ec=col, lw=1.2, zorder=2))
            ax.text((x0 + x1) / 2, -(y0 - pad - 4), f"{c.name} ({c.type})", ha="center", va="bottom", fontsize=7,
                    color=col)
            for k, q in enumerate(ps):
                ax.plot([q[0]], [-q[1]], "o", ms=3.5, color=col, zorder=3)
                ax.annotate(str(k + 1), (q[0], -q[1]), xytext=(3, 3), textcoords="offset points", fontsize=6, color=col)
        ax.set_aspect("equal")
        ax.autoscale()
        ax.margins(0.08)
        ax.set_title(f"{d.name} (schematic, y up = -y of the grid)", fontsize=9)
        ax.tick_params(labelsize=7)
        buf = io.BytesIO()
        fig.savefig(buf, format="png")
    from .tools import keep_picture
    saved = keep_picture(buf.getvalue(), f"{d.name} schematic")
    return [Image(buf.getvalue(), f"schematic of {d.name}: {len(d.components)} parts, {len(d.wires)} wires"
                  + (f". Saved: {saved}" if saved else ""))]


# ------------------------------------------------------------------------------------------------
# report_issue: a prefilled issue on the Hertzon repository (nothing is sent)
# ------------------------------------------------------------------------------------------------
ISSUES_URL = "https://github.com/c8501024/Hertzon/issues"
ISSUE_KINDS = {"missing_tool": "Missing tool", "bug": "Bug", "wrong_result": "Wrong result", "other": "Other"}
ISSUE_BODY_MAX = 6000      # characters of the body in the link; browsers and GitHub reject much longer URLs


def _versions() -> str:
    import platform
    from importlib import metadata

    from .. import __version__, pkgmeta
    try:
        emerge = pkgmeta.version("emerge")
    except metadata.PackageNotFoundError:
        emerge = "not installed"
    if pkgmeta.broken("emerge"):
        emerge += " (plus an empty leftover of an earlier version in .venv)"
    return f"Hertzon {__version__}, EMerge {emerge}, Python {platform.python_version()}, {platform.platform()}"


# ---- Tools > Transmission Line Calculator ---------------------------------------------------------------
_LC_UNITS = {"Z0": "ohm", "Z0e": "ohm", "Z0o": "ohm", "Zdiff": "ohm", "Z0_static": "ohm", "Z_PV": "ohm",
             "fc": "Hz", "fc20": "Hz", "fc_te11": "Hz", "beta": "rad/m", "alpha": "Np/m",
             "alpha_d": "Np/m", "alpha_c": "Np/m", "loss_db_per_m": "dB/m", "lambda_g": "m", "W_eff": "m",
             "phase": "deg", "loss_db": "dB"}


def _lc_val(ev, p, x) -> float:
    txt = str(x)
    if p.kind == "length":
        v = ev.length(txt)
        if not (v > 0 or p.zero and v == 0):
            raise ToolError(f"{p.key} ({p.label}) must {'not be negative' if p.zero else 'be positive'}")
        return v
    if p.kind == "choice":
        if txt not in p.choices:
            raise ToolError(f"{p.key} is one of {', '.join(p.choices)}")
        return txt
    return ev.value(txt)


def _lc_results(r, ln: float) -> dict:
    import math

    from ..model import line_calc as LC
    out = {k: {"value": (x if math.isfinite(x) else None), "unit": _LC_UNITS.get(k, "")}
           for k, x in r.values.items() if isinstance(x, (int, float))}
    a = r.values.get("alpha")
    if isinstance(a, (int, float)) and math.isfinite(a):
        out["loss_db_per_m"] = {"value": a * LC.NP_TO_DB, "unit": "dB/m"}
        if ln > 0:
            out["loss_db"] = {"value": a * LC.NP_TO_DB * ln, "unit": "dB"}
    return out


def t_line_calc(args):
    """Tools > Transmission Line Calculator without the window: analysis, simulation, synthesis, length for a phase."""
    import math

    from ..model import line_calc as LC
    from ..model.expr import Evaluator
    kind = args.get("kind") or "Microstrip"
    if kind not in LC.TYPES:
        raise ToolError(f"unknown line type {kind!r}; one of: " + ", ".join(LC.TYPES))
    t = LC.TYPES[kind]
    ev = Evaluator(model_unit="mm")
    given = dict(args.get("values") or {})
    unknown = sorted(set(given) - {p.key for p in t.params})
    if unknown:
        raise ToolError(f"{kind} has no value {', '.join(unknown)}; its values: "
                        + ", ".join(f"{p.key} ({p.label})" for p in t.params))
    try:
        v = {p.key: _lc_val(ev, p, given.get(p.key, p.default)) for p in t.params}
        other = sorted(set(given) - {p.key for p in LC.used(kind, v)})
        if other:
            raise ToolError(f"{', '.join(other)} is not used by the RoughnessModel {v['RoughnessModel']}; set "
                            "RoughnessModel, or leave it out")
        if v.get("Er", 1) < 1:
            raise ToolError("the permittivity Er must be at least 1")
        f = ev.freq(str(args.get("frequency", "1GHz")))
        if not f > 0:
            raise ToolError("the frequency must be positive")
        ln = ev.length(str(args["length"])) if args.get("length") not in (None, "") else 0.0
        mask = None
        if args.get("solder_mask"):
            if "H" not in v or not t.simulated:
                raise ToolError(f"{kind} has no solder mask")
            given = {"Tm": args["solder_mask"].get("thickness"), "ErM": args["solder_mask"].get("er"),
                     "TanDM": args["solder_mask"].get("tand")}
            mask = {p.key: _lc_val(ev, p, p.default if given[p.key] is None else given[p.key]) for p in LC.MASK}
            if mask["ErM"] < 1:
                raise ToolError("the permittivity of the solder mask must be at least 1")
    except ToolError:
        raise
    except Exception as e:  # noqa: BLE001 (bad expression)
        raise ToolError(f"cannot read the values: {e}") from e
    out: dict = {"kind": kind, "frequency_hz": f}
    target = args.get("target") or {}
    if target:
        solve = args.get("solve")
        if kind == "Coupled microstrip":
            solve = ("W", "S")
            if set(target) != {"Z0e", "Z0o"}:
                raise ToolError("Coupled microstrip: target needs Z0e and Z0o (ohm), it sets W and S")
        else:
            if len(target) != 1 or next(iter(target)) not in t.targets:
                raise ToolError(f"{kind}: target is one of {', '.join(t.targets)}")
            solve = solve or t.solvable[0]
            if solve not in t.solvable:
                raise ToolError(f"{kind}: solve is one of {', '.join(t.solvable)}")
        try:
            tg = {k: (ev.freq(str(x)) if k == "fc" else ev.value(str(x))) for k, x in target.items()}
            v = LC.synthesize(kind, v, f, solve, tg)
        except ValueError as e:
            raise ToolError(str(e)) from e
        keys = solve if isinstance(solve, tuple) else (solve,)
        out["synthesized"] = {k: f"{v[k] * 1e3:.6g} mm" for k in keys}
    if args.get("degrees") not in (None, ""):
        try:
            deg = math.degrees(ev.angle(str(args["degrees"])))
            ln = LC.length_for(kind, v, f, deg)
        except ValueError as e:
            raise ToolError(str(e)) from e
        out["length_for_degrees"] = {"degrees": deg, "length": f"{ln * 1e3:.6g} mm"}
    try:
        r = LC.analyze(kind, v, f, max(ln, 0.0))
    except (ValueError, ZeroDivisionError) as e:
        raise ToolError(str(e)) from e
    out["values"] = {p.key: (v[p.key] if p.kind == "choice" else f"{v[p.key] * 1e3:.6g} mm" if p.kind == "length"
                             else f"{v[p.key]:.6g}") for p in LC.used(kind, v)}
    if ln > 0:
        out["values"]["length"] = f"{ln * 1e3:.6g} mm"
    out["results"] = _lc_results(r, ln)
    out["rows"] = [{"name": a, "value": b} for a, b in r.rows]
    out["warnings"] = r.warnings
    out["model"] = t.note
    if args.get("simulate") or mask:
        from ..solver.xsection import XSecError
        start = time.time()
        try:
            solved = LC.simulate(kind, v, f, mask)
        except (ValueError, XSecError) as e:
            raise ToolError(f"No simulation: {e}") from e
        out["simulated"] = {"results": _lc_results(LC.analyze(kind, v, f, max(ln, 0.0), solved), ln),
                            "seconds": round(time.time() - start, 1),
                            "model": "FEM mode solver on the cross-section at the frequency, with the metal thickness"
                                     + (f" and {mask['Tm'] * 1e6:.4g} um solder mask" if mask and mask["Tm"] > 0 else "")
                                     + "; conductor loss from the formulas"}
    return out


def t_report_issue(args):
    from urllib.parse import quote

    title = (args.get("title") or "").strip()
    if not title:
        raise ToolError("title is required")
    kind = args.get("kind") or "missing_tool"
    if kind not in ISSUE_KINDS:
        raise ToolError(f"Unknown kind '{kind}'; use one of {sorted(ISSUE_KINDS)}")
    parts = [("What happened", args.get("problem")), ("Example", args.get("example")),
             ("Proposal", args.get("proposal")), ("Workaround used", args.get("workaround"))]
    body = f"**Kind:** {ISSUE_KINDS[kind]}\n\n" + "".join(f"## {h}\n\n{t.strip()}\n\n" for h, t in parts
                                                          if t and t.strip())
    body += f"## Environment\n\n{_versions()}\n\n_Reported through the Hertzon MCP tool report_issue._\n"
    truncated = len(body) > ISSUE_BODY_MAX
    link_body = body[:ISSUE_BODY_MAX - 60] + "\n\n_(cut: the full text is in the tool result)_" if truncated else body
    full_title = f"[{ISSUE_KINDS[kind]}] {title}"
    url = f"{ISSUES_URL}/new?title={quote(full_title)}&body={quote(link_body)}"
    return {"url": url, "title": full_title, "body": body, "truncated": truncated, "issues_page": ISSUES_URL,
            "next": "Nothing was sent. Show the user the text and the link; the issue is posted when the user opens "
                    "the link and presses Submit on GitHub. Ask before posting it any other way: it is public."}


# ------------------------------------------------------------------------------------------------
# registry
# ------------------------------------------------------------------------------------------------
# ------------------------------------------------------------------------------------------------
# board of a circuit: placement, automatic connections, equal phase (the 2D board editor)
# ------------------------------------------------------------------------------------------------
def _board_summary(proj, circ, board, f0: float | None = None) -> dict:
    from ..model import board as BD
    from ..model import routing as RT
    parts, nodes, notes = BD.board_parts(proj, circ)
    f0 = f0 or float(board.opts.get("f0") or 0) or RT.analysis_frequency(proj, circ)
    try:
        _, sub = RT.substrate(proj, circ)
    except Exception:  # noqa: BLE001
        sub = None
    out_parts = []
    for name, bp in parts.items():
        pl = board.placements.get(name, BD.Placement())
        x0, y0, x1, y1 = bp.outline()
        out_parts.append({"part": name, "type": bp.type, "x_mm": _r(pl.x), "y_mm": _r(pl.y), "rot": pl.rot,
                          "size_mm": [_r(x1 - x0), _r(y1 - y0)], **({"design": bp.design} if bp.design else {}),
                          **({"locked": True} if pl.locked else {}), **({"mirror": True} if pl.mirror else {})})
    routes = []
    for i, r in enumerate(board.routes):
        row = {"route": i + 1, "from": f"{r.a[0]}:{r.a[1] + 1}", "to": f"{r.b[0]}:{r.b[1] + 1}",
               "length_mm": _r(RT.length(r)), "width_mm": _r(r.w), "z0": _r(r.z0),
               "ok": BD.route_ok(parts, board, r)}
        if sub is not None:
            try:
                row["phase_deg"] = _r(RT.phase(r, sub, f0))
            except Exception:  # noqa: BLE001
                pass
        if r.group:
            row["group"], row["offset_deg"] = r.group, _r(r.offset)
        routes.append(row)
    missing = [{"from": f"{a[0]}:{a[1] + 1}", "to": f"{b[0]}:{b[1] + 1}"}
               for _n, a, b in BD.connections(parts, board, nodes)]
    return {"circuit": circ.name, "f0_ghz": _r(f0 / 1e9), "parts": out_parts, "routes": routes,
            "unrouted": missing, "overlaps": [list(p) for p in BD.overlaps(parts, board, nodes)],
            "notes": list(dict.fromkeys(notes))}


PLACE = ("x_mm", "y_mm", "rot", "mirror")          # what moves a part on the board


def t_board(args):
    from ..model import board as BD
    from ..model import board_edit as BE
    from ..model import routing as RT
    ctx = load(args)
    circ = _circuit(ctx)
    proj = ctx.proj
    action = args.get("action", "get")
    f0 = float(args["f0_ghz"]) * 1e9 if args.get("f0_ghz") else None
    saved = BD.load(circ)
    if saved is None or action == "auto_place":
        board, warnings = BD.auto_place(proj, circ)
        if saved is not None:
            board.routes = []
            board.placements.update({n: pl for n, pl in saved.placements.items()       # locked parts stay
                                     if pl.locked and n in board.placements})
    else:
        board, warnings = BD.complete(proj, circ, saved)
    warnings = list(warnings)
    if action == "place":
        parts, _nodes, _ = BD.board_parts(proj, circ)
        for p in args.get("parts") or []:
            name = p.get("part")
            if name not in parts:
                raise ToolError(f"No part '{name}' on the board; parts: {sorted(parts)}")
            pl = board.placements.get(name, BD.Placement())
            rot = float(p.get("rot", pl.rot))
            if rot % 90:
                raise ToolError("rot is a multiple of 90 degrees")
            locked = bool(p.get("locked", pl.locked))
            mirror = bool(p.get("mirror", pl.mirror))
            if mirror and parts[name].type not in BE.MIRRORED:
                raise ToolError(f"'{name}' ({parts[name].type}) cannot be mirrored on the board; types that can: "
                                f"{', '.join(BE.MIRRORED)}")
            moves = any(k in p for k in PLACE)
            if pl.locked and locked and moves:
                raise ToolError(f"'{name}' is locked on the board; pass locked: false with the new position to "
                                "move it")
            board.placements[name] = BD.Placement(float(p.get("x_mm", pl.x)), float(p.get("y_mm", pl.y)), rot % 360,
                                                  locked, mirror)
        moved = {p.get("part") for p in args.get("parts") or [] if any(k in p for k in PLACE)}
        n0 = len(board.routes)
        board.routes = [r for r in board.routes if r.a[0] not in moved and r.b[0] not in moved]
        if len(board.routes) < n0:
            warnings.append(f"{n0 - len(board.routes)} route(s) at the moved parts removed: connect again")
    elif action == "connect":
        only = set(args.get("only") or []) or None
        style = args.get("style", "Arc")
        if style not in RT.STYLES:
            raise ToolError(f"style is one of {list(RT.STYLES)}")
        try:
            board, ws = RT.connect(proj, circ, board, float(args.get("z0", 50.0)), style, only, f=f0)
        except RT.RouteError as e:
            raise ToolError(f"connect: {e}") from None
        warnings += ws
    elif action == "match_phase":
        idx = [int(i) - 1 for i in args.get("routes") or []]
        if len(idx) < 2 or any(not 0 <= i < len(board.routes) for i in idx):
            raise ToolError(f"routes: two or more route numbers (1 to {len(board.routes)}), see board(action='get')")
        offs = {int(k) - 1: float(v) for k, v in (args.get("offsets_deg") or {}).items()}
        try:
            board, ws, _ph = RT.match_phase(proj, circ, board, idx, f0 or RT.analysis_frequency(proj, circ), offs)
        except RT.RouteError as e:
            raise ToolError(f"match_phase: {e}") from None
        warnings += ws
    elif action == "remove_routes":
        idx = sorted({int(i) - 1 for i in args.get("routes") or []}, reverse=True)
        for i in idx:
            if 0 <= i < len(board.routes):
                del board.routes[i]
    elif action == "bend":
        i = int(args.get("route", 0)) - 1
        if not 0 <= i < len(board.routes):
            raise ToolError("route: a route number, see board(action='get')")
        r = board.routes[i]
        warnings += RT.set_bend(r, list(range(len(r.pts) - 2)), 0.0 if args.get("miter") else
                                float(args.get("radius_mm", RT.RADIUS_W * r.w)))
    elif action not in ("get", "auto_place"):
        raise ToolError("action is get, auto_place, place, connect, match_phase, remove_routes or bend")
    if action != "get" or saved is None:
        BD.store(circ, board)
        commit(ctx, f"board {action}")
    res = _board_summary(proj, circ, board, f0)
    if warnings:
        res["warnings"] = list(dict.fromkeys(warnings))
    if action != "get":
        res["next"] = ("the routes are part of the circuit: run_simulation(design=circuit) simulates them; "
                       "circuit_layout(action='create' or 'update') builds the board in 3D")
    return res


# ------------------------------------------------------------------------------------------------
# where analyses run: this computer, a remote computer, a cloud server (one per window for parallel work)
# ------------------------------------------------------------------------------------------------
def t_cloud(args):
    ctx = load(args, design_required=False)
    if ctx.gui is None:
        raise ToolError("cloud needs the Hertzon window of the project (window mode); the cloud and remote "
                        "settings are those of Tools > Options > Cloud / Remote")
    a = {k: v for k, v in args.items() if k in ("action", "target", "own_server", "server_type")}
    try:
        res = ctx.gui.call("cloud", timeout=120, **a)
    except live.LinkError as e:
        raise ToolError(str(e)) from None
    if a.get("action") == "offers":
        res["note"] = ("price_per_hour is the provider's list price of one server; the cost of a run is about "
                       "hours (including ~3 min start and the idle time before the server deletes itself) x price")
    return res


from .protocol import Tool  # noqa: E402

NUM = {"type": "number"}
RANGE = {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}
VALUES = {"type": "object", "description": "variable -> value ('1.2mm' or a number in the variable's unit)",
          "additionalProperties": {"type": ["string", "number"]}}
PART = {"type": "object", "properties": {
    "type": {"type": "string", "description": "part type (get_circuit include_library): PORT, GND, R, L, C, MLIN, "
                                              "MLOC, MTEE, SUBST, TLIN, EM (3D design), SNP (Touchstone), guided light: WGUIDE, "
                                              "PHASE, DCOUPLER, YSPLIT, GCOUPLER ..."},
    "name": {"type": "string"}, "x": NUM, "y": NUM, "rot": {"type": "integer", "enum": [0, 90, 180, 270]},
    "mirror": {"type": "boolean"}, "props": {"type": "object"},
    "attach": {"type": "string", "description": "'Part:pin': place the part so that its pin 'pin' sits on this "
                                               "pin (connected without a wire)"},
    "pin": {"type": "integer", "description": "pin of this part for attach (default 1)"},
    "new_name": {"type": "string"}}}

_STR = {"type": "string"}
_BOOL = {"type": "boolean"}
PATCH_SPEC = {
    "frequency_ghz": dict(NUM, description="resonance frequency in GHz (also as 'f0')"),
    "return_loss_db": {"type": "number", "description": "goal at the frequency (default 20)"},
    "feed_impedance": dict(NUM, description="ohm (default 50)"),
    "margin_mm": {"type": "number", "description": "ground beyond the patch; 0 automatic"},
    "optimization": dict(_BOOL, description="add the optimization PatchOpt (default true)")}
HAIRPIN_SPEC = {
    "passband_ghz": dict(RANGE, description="[start, stop] in GHz"),
    "resonators": {"type": "integer", "description": "2 to 9 (default 3)"},
    "stopbands_ghz": {"type": "array", "items": RANGE, "description": "default: from the passband"},
    "insertion_loss_db": NUM, "return_loss_db": NUM, "ripple_db": NUM, "rejection_db": NUM,
    "board_mm": NUM, "region_mm": NUM, "resonator_impedance": NUM, "feed_impedance": NUM, "inner_width_mm": NUM,
    "gap_mm": RANGE, "miter": RANGE,
    "length_pct": {"type": "array", "items": NUM, "description": "[min, start, max] % of the guided wavelength"},
    "sweep_ghz": {"type": "array", "items": NUM, "description": "[start, stop, step]; default from the passband"},
    "design_frequency_ghz": NUM,
    "optimization": dict(_BOOL, description="add the optimizations and the circuit model (default true)")}
DIPLEXER_SPEC = {
    "channel_a": {"type": "object", "description": "passband_ghz [start, stop] (required), resonators, "
                                                   "insertion_loss_db, return_loss_db, ripple_db, rejection_db"},
    "channel_b": {"type": "object", "description": "as channel_a"},
    "channel_c": {"type": "object", "description": "as channel_a; makes a triplexer (star junction, channel C to "
                                                   "Port 4)"},
    "isolation_db": NUM,
    "junction": {"type": "string", "enum": ["tee", "resonator"],
                 "description": "tee (default): T-junction and lines; resonator: a common hairpin between the "
                                "channels, tapped by Port 1 (smaller)"},
    "resonator_impedance": NUM, "feed_impedance": NUM, "inner_width_mm": NUM, "gap_mm": RANGE, "feed_mm": NUM,
    "margin_mm": NUM,
    "sweep_ghz": {"type": "array", "items": NUM, "description": "[start, stop, step]; default from the passbands"},
    "optimization": dict(_BOOL, description="add the optimizations and the circuit model (default true)")}
_SUBSTRATE = {"material": {"type": "string", "description": "substrate material (see list_materials)"},
              "height_mm": NUM, "copper_um": NUM, "min_feature_mm": NUM, "name": _STR}

DESIGNERS = {
    "antenna_patch": dict(
        handler=t_create_patch_antenna, spec=PATCH_SPEC, required=["frequency_ghz"], aliases={"f0": "frequency_ghz"},
        material="FR4_epoxy",
        builds="3D design: inset-fed patch from the transmission line model (variables Wp, Lp, inset, wf ...), "
               "setup, far-field sphere, a switched-off sweep",
        optimization="PatchOpt: Derivative Trust Region on Lp and inset for the return loss at the frequency (a "
                     "few 3D solves with the derivative tuning model)"),
    "filter_hairpin": dict(
        handler=t_create_hairpin_filter, spec=HAIRPIN_SPEC, required=["passband_ghz"], material="Rogers RO4350B (tm)",
        builds="3D design of a tapped hairpin bandpass of N resonators (variables L, w, b, g, yP, M) with setup "
               "and sweep, and its circuit model",
        optimization="on the filter mask (insertion loss, ripple, return loss, rejection): HairpinSM space "
                     "mapping (the circuit model is optimized in seconds, a few 3D solves correct it; fastest), "
                     "HairpinDTR derivative trust region (few solves near the goal), HairpinCG conjugate gradient"),
    "filter_diplexer": dict(
        handler=t_create_hairpin_diplexer, spec=DIPLEXER_SPEC, required=["channel_a", "channel_b"],
        material="Rogers RO4350B (tm)",
        builds="3D design of two hairpin filters on a T-junction or a common resonator (with channel_c a "
               "triplexer on a star junction; Port 1 common, channel A to Port 2, B to 3, C to 4), and the same "
               "design as a circuit",
        optimization="on the channel masks and the isolation: DiplexerSM space mapping with the circuit (a few "
                     "3D solves), DiplexerCG conjugate gradient"),
}


def _available_keys() -> str:
    from ..model import structures as ST
    out = []
    for cat, label in ST.CATEGORIES:
        keys = [f"{s.key} ({s.title})" for s in ST.CATALOG if s.category == cat and s.status == ST.AVAILABLE]
        if keys:
            out.append(f"{label}: {', '.join(keys)}")
    return "; ".join(out)


# the designers as tools of their own, from before the wizard took them in: callable for older prompts and
# scripts, not listed (one way to every structure: list_structures and create_structure)
_LEGACY = dict(available=lambda: False)

def _lc_meta() -> tuple[list[str], str]:
    from ..model import line_calc as LC
    keys = "; ".join(f"{n}: " + ", ".join(p.key for p in t.params) for n, t in LC.TYPES.items())
    return list(LC.TYPES), keys


_LC_TYPES, _LC_KEYS = _lc_meta()


TOOLS = [
    Tool("create_patch_antenna", "Same as create_structure(key='patch', spec=...); kept for older prompts.",
         _schema(PATCH_SPEC | _SUBSTRATE, ["frequency_ghz"]), t_create_patch_antenna, **_LEGACY),
    Tool("create_hairpin_filter", "Same as create_structure(key='hairpin', spec=...); kept for older prompts.",
         _schema(HAIRPIN_SPEC | _SUBSTRATE, ["passband_ghz"]), t_create_hairpin_filter, **_LEGACY),
    Tool("create_hairpin_diplexer", "Same as create_structure(key='diplexer', spec=...); kept for older prompts.",
         _schema(DIPLEXER_SPEC | _SUBSTRATE, ["channel_a", "channel_b"]), t_create_hairpin_diplexer, **_LEGACY),
    Tool("list_structures", "Tools > Design Wizard: every structure Hertzon synthesizes and builds as a "
         "ready-to-solve, parametrized design (antennas incl. patch, IFA, dipole, monopole, UWB, arrays; matching; "
         "couplers; dividers; filters incl. hairpin, edge-coupled, diplexer; feed networks). Per structure: status, "
         "the fields of its specification with defaults, what it builds and how it is optimized. Start here for "
         "any standard antenna or circuit structure.",
         _schema({"key": {"type": "string", "description": "only this structure"},
                  "brief": {"type": "boolean", "description": "only keys, names and uses"}}), t_list_structures, read_only=True),
    Tool("create_structure", "Tools > Design Wizard: build a structure of list_structures from its specification "
         "as new design(s) of the project, with synthesized start values, named variables, setup, sweep and a "
         "ready optimization (run_simulation(optimization=...), then apply_optimization). Available keys: "
         + _available_keys() + ".",
         _schema({"key": {"type": "string", "description": "structure key from list_structures, e.g. 'ifa', "
                                                          "'patch', 'hairpin', 'branchline'"},
                  "spec": {"type": "object", "description": "field: value (fields from list_structures), e.g. "
                                                            "{'f0': 2.45} or {'passband_ghz': [2.3, 2.6]}; missing "
                                                            "fields keep their defaults; a field with choices "
                                                            "takes the index or the text, e.g. {'feed': 'coplanar'}"},
                  "material": {"type": "string", "description": "substrate (default per structure, see "
                                                                "list_structures substrate_default)"},
                  "height_mm": NUM, "copper_um": NUM, "min_feature_mm": NUM,
                  "range_pct": {"type": "number", "description": "variable ranges +- % (default 20)"},
                  "multi_fidelity": {"type": "boolean", "description": "default true"},
                  "solver": {"type": "string", "enum": ["FEM", "MoM", "MoM then FEM"],
                             "description": "for structures with 'solvers' in list_structures (the "
                                            "printed antennas and the side-fed patch element of array): FEM (default, the 3D design); MoM "
                                            "(Planar MoM: solved and optimized with the method of moments, "
                                            "seconds per solve, the board as drawn); MoM then FEM "
                                            "(multi-fidelity: a planar copy is optimized first, the 3D design is "
                                            "fine-tuned from its optimum)"},
                  "name": {"type": "string"}}, ["key"]), t_create_structure),
    Tool("apply_optimization", "Set the design variables to the best evaluation of an optimization (or the "
         "evaluation given) and take its stored solution over as the solution of the setup (no new solve), as "
         "'Apply to Design'.",
         _schema({"optimization": {"type": "string"}, "evaluation": {"type": "integer"}}, ["optimization"]),
         t_apply_optimization),
    Tool("compute_tuning", "Derivative tuning: compute the tuning model of up to 6 design variables on the adaptive "
         "mesh of a solved setup (the mesh is morphed, no new mesh). Afterwards get_tuning gives the S-parameters "
         "at other variable values in milliseconds. sweep: a sweep of the setup or 'LastAdaptive' (the solution "
         "frequency).",
         _schema({"setup": {"type": "string"}, "sweep": {"type": "string"},
                  "variables": {"type": "array", "items": {"type": "string"}},
                  "points": {"type": "integer", "description": "frequencies of the model for a fast or "
                                                               "interpolating sweep (default 51)"},
                  "cores": {"type": "integer"}}, ["variables"]), t_compute_tuning),
    Tool("get_tuning", "State of a tuning model and, when it is there, the S-parameters at the variable values "
         "given (default: the solved values), with the tuning range of every variable. wait_seconds waits (up to 25 min in Claude Code, 2 min in Claude Desktop, 9 min otherwise) while "
         "it is computed.",
         _schema({"setup": {"type": "string"}, "sweep": {"type": "string"}, "values": VALUES,
                  "params": {"type": "array", "items": {"type": "string"}},
                  "frequencies": {"type": "array", "items": {"type": ["string", "number"]}},
                  "max_points": {"type": "integer"}, "wait_seconds": NUM}), t_get_tuning, True),
    Tool("create_circuit", "Create a circuit design (schematic: linear network of lumped parts, ideal and "
         "microstrip/stripline/coplanar lines, Touchstone and 3D design blocks) with a substrate Sub1 and a "
         "1-10 GHz S-parameter setup. Returns the part library (types, props, pin offsets).",
         _schema({"name": {"type": "string"}, "substrate": {"type": "boolean", "description": "add Sub1 (default "
                                                                                              "true)"},
                  "include_library": {"type": "boolean"}}), t_create_circuit),
    Tool("get_circuit", "A circuit design: parts with position, rotation, props and pin coordinates, wires, the "
         "nets (which pins are connected), unconnected pins, ports, setups and its 3D layouts.",
         _schema({"include_library": {"type": "boolean"}}), t_get_circuit, True),
    Tool("edit_circuit", "Edit a schematic: add parts (at x/y on the 10-unit grid, or attach='MS1:2' to put a pin "
         "on another part's pin), modify (move, rotate, props, rename), remove parts, connect pins with wires "
         "(connect [{from: 'Port1:1', to: 'MS1:1'}]), draw wires by points, remove wires by index, settings "
         "AutoJunctions (True/False) and LineModel ('Closed form' or 'Full wave'), design variables. Pins on the "
         "same grid point are connected; part values may use variables. A 3D design block is type EM with "
         "props {Design: name} (one pin per port); a Touchstone block SNP with props {File: path}. A lumped R, L or C "
         "that goes on the board takes props Footprint (a package such as 'R_0402', ask the user which): the 3D "
         "layout puts it on its pads.",
         _schema({"add": {"type": "array", "items": PART}, "modify": {"type": "array", "items": PART},
                  "remove": {"type": "array", "items": {"type": "string"}},
                  "connect": {"type": "array", "items": {"type": "object", "properties": {
                      "from": {"type": "string"}, "to": {"type": "string"},
                      "via": {"type": "array", "items": {"type": "array", "items": NUM}}},
                      "required": ["from", "to"]}},
                  "wires": {"type": "array", "items": {"type": "array", "items": {"type": "array", "items": NUM}}},
                  "remove_wires": {"type": "array", "items": {"type": "integer"}},
                  "settings": {"type": "object"}, "variables": {"type": "object"}}), t_edit_circuit),
    Tool("circuit_layout", "Circuit and 3D: action 'create' turns the schematic into a new 3D design (substrate, "
         "ground, traces end to end, lumped parts, ports, 3D design blocks with their geometry; every dimension a "
         "variable like MS1_L); 'update' rebuilds an existing layout from the schematic; 'to_schematic' copies the "
         "layout's dimensions back into the schematic; 'from_3d' recognizes a new circuit design (MLIN, MTEE, MCLIN, "
         "... with the 3D variables) from a planar microstrip 3D design, copper without a circuit model as 3D design "
         "blocks; 'sync' lists (or with direction takes) the differences between such a circuit and its 3D design; "
         "'calibrate' fits correction factors (Cal_L, Cal_W, Cal_Er) to the solved 3D design.",
         _schema({"action": {"type": "string", "enum": ["create", "update", "to_schematic", "from_3d", "sync",
                                                         "calibrate"]},
                  "blocks": {"type": "boolean", "description": "from_3d: copper without a circuit model as 3D "
                                                                "design blocks (default true)"},
                  "direction": {"type": "string", "enum": ["to_circuit", "to_3d"]},
                  "factors": {"type": "array", "items": {"type": "string", "enum": ["Cal_L", "Cal_W", "Cal_Er"]}},
                  "layout": {"type": "string", "description": "layout design (default: the newest of the "
                                                              "circuit; from_3d: the shown 3D design)"},
                  "name": {"type": "string", "description": "name of a new layout or circuit"}}), t_circuit_layout),
    Tool("board", "Circuit board (the 2D board editor of a circuit): 'get' shows parts with position, routes "
         "with length, width, impedance and insertion phase at f0, and the connections not yet routed; "
         "'auto_place' places all parts anew (locked parts stay); 'place' moves/rotates parts [{part, x_mm, y_mm, "
         "rot, mirror, locked}] (mirror: the mirror image of a bend, tee, cross or coupled pair; locked: fixed, not moved by auto_place; a locked part moves only with locked false); "
         "'connect' "
         "routes the missing connections (only: parts) with microstrip of impedance z0 (width from the substrate), "
         "tapers and Arc or Miter bends; 'match_phase' gives routes [numbers] the same insertion phase at f0_ghz "
         "with meanders, offsets_deg {route: degrees} for a set phase difference; 'remove_routes'; 'bend' sets "
         "the bend radius (or miter) of a route. The routes are simulated as part of the circuit and built by "
         "circuit_layout.",
         _schema({"action": {"type": "string", "enum": ["get", "auto_place", "place", "connect", "match_phase",
                                                         "remove_routes", "bend"]},
                  "parts": {"type": "array", "items": {"type": "object", "properties": {
                      "part": {"type": "string"}, "x_mm": NUM, "y_mm": NUM, "rot": NUM, "mirror": {"type": "boolean"},
                      "locked": {"type": "boolean"}}, "required": ["part"]}},
                  "only": {"type": "array", "items": {"type": "string"}},
                  "z0": NUM, "style": {"type": "string", "enum": ["Arc", "Miter"]}, "f0_ghz": NUM,
                  "routes": {"type": "array", "items": {"type": "integer"}},
                  "offsets_deg": {"type": "object"}, "route": {"type": "integer"}, "radius_mm": NUM,
                  "miter": {"type": "boolean"}}), t_board),
    Tool("cloud", "Where this window's analyses run and what a cloud server costs: 'status' (target, provider, "
         "server type, a running server); 'offers' (the provider's server types with cores, memory and price per "
         "hour); 'use' sets this window's target (local, remote, cloud, or settings = Tools > Options), "
         "own_server true gives the window a cloud server of its own so several windows (projects) solve in "
         "parallel, server_type picks another type for it; 'stop' deletes this window's server. Servers cost "
         "money: ask the user before 'use' with cloud. The provider and its key are set up by the user in "
         "Tools > Options > Cloud.",
         _schema({"action": {"type": "string", "enum": ["status", "offers", "use", "stop"]},
                  "target": {"type": "string", "enum": ["local", "remote", "cloud", "settings"]},
                  "own_server": {"type": "boolean"}, "server_type": {"type": "string"}}), t_cloud),
    Tool("import_3d_designs", "Copy the 3D designs with ports (and their results) of another .hzn file into the "
         "project, to use them as blocks in a circuit.",
         _schema({"file": {"type": "string"}}, ["file"]), t_import_3d_designs),
    Tool("list_edge_connectors", "The library of PCB edge-launch connectors (SMA, 2.92 mm, 2.4 mm; 131 parts of "
         "Southwest Microwave, Cinch, Amphenol, HUBER+SUHNER, Rosenberger, Samtec, Molex): id, interface, mounting, maximum "
         "frequency, board thickness range, launch pin, data sheet. Filter by interface, text, board thickness.",
         _schema({"interface": {"type": "string", "enum": ["SMA", "2.92mm", "2.4mm"]}, "search": {"type": "string"},
                  "board_mm": NUM, "limit": {"type": "integer"}}), t_list_edge_connectors, True),
    Tool("attach_edge_connector", "Simulate with Real Connector: put a connector of the library at a lumped port "
         "at a board edge (the port sheet from ground to trace gives edge, direction, board thickness and trace "
         "width). It brings its launch footprint (pad, taper, grounded coplanar gap, via fence; variables "
         "<name>_wp, _lp, _gl, _lt). Nothing is deleted: mode Ideal (default) solves the lumped port and shows the "
         "connector transparent; Transition cascades a solved 3D model of the connector-to-board transition in a "
         "circuit design; 3D solves the connector with a wave port on the coax.",
         _schema({"port": {"type": "string"}, "part": {"type": "string", "description": "id or part number"},
                  "name": {"type": "string"}, "mode": {"type": "string", "enum": ["Ideal", "Transition", "3D"]}},
                 ["port", "part"]), t_attach_edge_connector),
    Tool("set_connector_mode", "Switch connectors (all, or the given names) between Ideal, Transition and 3D "
         "without losing anything; or action flatten (plain geometry, lumped port deleted), remove, "
         "optimize_launch (optimization of the footprint in the transition design) or apply_footprint (take the "
         "optimized footprint of the transition design).",
         _schema({"mode": {"type": "string", "enum": ["Ideal", "Transition", "3D"]},
                  "connectors": {"type": "array", "items": {"type": "string"}},
                  "action": {"type": "string", "enum": ["mode", "flatten", "remove", "optimize_launch",
                                                        "apply_footprint"]},
                  "return_loss_db": NUM}), t_set_connector_mode),
    Tool("get_connectors", "The connectors of a 3D design: part, lumped port, mode, footprint variables, transition "
         "design and its state, the cascade circuit design and what it still needs.",
         _schema({}), t_get_connectors, True),
    Tool("line_calc", "Tools > Transmission Line Calculator: closed-form analysis and synthesis of a line "
         "cross-section (nothing is written to a project). Types: " + ", ".join(_LC_TYPES) + ". Returns Z0 "
         "(coupled: Z0e, Z0o, Zdiff), effective permittivity, beta, loss in dB/m, guided wavelength, cutoffs and, "
         "with a length, phase and loss, plus the warnings of the dialog. With target it first sets the "
         "dimension that gives it (e.g. the microstrip width for 50 ohm); with degrees it gives the physical "
         "length of that electrical length. The formulas know no solder mask; simulate=true also solves the "
         "cross-section with the FEM mode solver (microstrip, coupled microstrip, stripline, coplanar; about 5 to 30 s, "
         "within about 0.5 %), with solder_mask if given: use it to check a formula or for coated lines.",
         _schema({"kind": {"type": "string", "enum": list(_LC_TYPES), "description": "default Microstrip"},
                  "values": {"type": "object", "description": "the cross-section; numbers or expressions "
                             "with units, bare lengths in mm. Missing keys keep the defaults of the dialog. "
                             "Keys: " + _LC_KEYS + ". RoughnessModel: Hammerstad-Jensen (default, uses Rq) or "
                             "Huray (uses NoduleRadius and SurfaceRatio)"},
                  "frequency": {"type": ["string", "number"], "description": "e.g. '2.45GHz'; bare number "
                                                                             "in GHz (default 1)"},
                  "length": {"type": ["string", "number"], "description": "line length for phase and loss "
                                                                          "(bare: mm)"},
                  "simulate": {"type": "boolean", "description": "also simulate the cross-section with FEM; the values "
                                                                 "are in 'simulated' beside those of the formulas"},
                  "solder_mask": {"type": "object", "description": "solder mask of the simulation: {'thickness': '25um', "
                                  "'er': 3.5, 'tand': 0.025}, as thick on the laminate as on the copper"},
                  "target": {"type": "object", "description": "synthesis: {'Z0': 50} (ohm), {'fc': '6GHz'} "
                             "for waveguide/SIW, or {'Z0e': 70, 'Z0o': 36} for coupled microstrip (sets W "
                             "and S)"},
                  "solve": {"type": "string", "description": "dimension the synthesis changes (default the "
                                                             "first: W, A for waveguide)"},
                  "degrees": {"type": ["string", "number"], "description": "electrical length wanted, e.g. "
                                                                           "90: returns its physical length"}},
                 project=False), t_line_calc, True),
    Tool("report_issue", "Prepare an issue for the Hertzon developers when a tool is missing (e.g. a structure the "
         "Design Wizard does not have), a tool fails or a result looks wrong: returns the text and a link to the "
         "prefilled 'New issue' page on GitHub. Nothing is sent; the user posts it from the link. Use it instead of "
         "keeping a workaround for later.",
         _schema({"title": {"type": "string", "description": "short, e.g. 'Multi-section Wilkinson divider'"},
                  "kind": {"type": "string", "enum": list(ISSUE_KINDS), "description": "default missing_tool"},
                  "problem": {"type": "string", "description": "what was needed or what went wrong"},
                  "example": {"type": "string", "description": "the task, inputs and tool calls that show it"},
                  "proposal": {"type": "string", "description": "the tool or behaviour that would solve it"},
                  "workaround": {"type": "string", "description": "what was done instead, if anything"}},
                 ["title"], project=False), t_report_issue, True),
]
