"""Solver choice of a wizard antenna that fits the planar solver: FEM (the 3D design as it is), MoM (the same
design solved with the 2.5D method of moments, SolutionType "Planar MoM") or MoM then FEM (multi-fidelity: a
planar copy of the design is optimized first, its optimum is the start design of the 3D optimization).

The planar solver sees laterally infinite substrate and ground here (no board edge); the 3D finite element model
has the finite board. With "MoM then FEM" the 3D design's optimizations name the planar copy in PlanarStage
(hertzon.solver.optimize runs the same goals and variables on it first, then continues on the 3D design from
its optimum)."""
from __future__ import annotations

import json
from dataclasses import asdict

from . import schema

SOLVERS = ("FEM", "MoM", "MoM then FEM")
# wizard structures whose optimized design the planar solver reads (probe-fed patches, IFA, UWB monopoles, wires
# and partial grounds do not fit it)
PLANAR_STRUCTURES = {"patch": "the inset-fed patch on its ground plane",
                     "array": "the side-fed patch element (its optimization); the array and feed designs stay FEM"}
SUFFIX = "_MoM"
LIMITS = ("the substrate and the ground are laterally infinite (no board edge, no finite ground) unless the setup "
          "option Board is 'As drawn', the metal sits on the layer interfaces (no thickness); the far field is that of "
          "the currents over the infinite ground")


def solver_choice(text) -> str:
    """'FEM', 'MoM' or 'MoM then FEM' from what a user or a tool call gives (case and spelling are free)."""
    t = " ".join(str(text or "FEM").replace("_", " ").replace("+", " then ").replace("->", " then ").lower().split())
    if t in ("", "fem", "3d", "3d fem", "finite elements"):
        return "FEM"
    if t in ("mom", "planar", "planar mom", "method of moments"):
        return "MoM"
    if t in ("mom then fem", "mom fem", "planar then fem", "planar mom then fem", "multi-fidelity",
             "multifidelity", "mom then 3d"):
        return "MoM then FEM"
    raise ValueError(f"Solver '{text}': choose one of {', '.join(SOLVERS)}")


def make_planar(design) -> None:
    """Solve the design with the method of moments: SolutionType Planar MoM, the setups with the planar settings
    (the solution frequency and the sweeps stay; the planar solver has no adaptive passes)."""
    design.settings["SolutionType"] = schema.PLANAR_TYPES[0]
    for st in design.setups:
        keep = {k: st.props[k] for k in ("Enabled", "Frequency") if k in st.props}
        st.props = {**schema.defaults(schema.PLANAR_SETUP), **keep}


def planar_copy(design, name: str = ""):
    """A planar copy of the design (same model, variables and optimizations)."""
    from .design import design_from_dict
    d = design_from_dict(json.loads(json.dumps(asdict(design))))
    d.name = name or design.name + SUFFIX
    make_planar(d)
    for o in d.optimetrics:
        o.props.pop("PlanarStage", None)
    return d


def apply_solver(design, solver) -> list:
    """Apply the solver choice to a new design; returns the designs to add next to it (the planar first stage of
    "MoM then FEM")."""
    s = solver_choice(solver)
    if s == "FEM":
        return []
    if s == "MoM":
        make_planar(design)
        return []
    planar = planar_copy(design)
    for o in design.optimetrics:
        o.props["PlanarStage"] = planar.name
    return [planar]
