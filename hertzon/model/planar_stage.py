"""Solver choice of a wizard antenna that fits the planar solver: FEM (the 3D design as it is), MoM (the same
design solved with the 2.5D method of moments, SolutionType "Planar MoM") or MoM then FEM (multi-fidelity: a
planar copy of the design is optimized first, its optimum is the start design of the 3D optimization).

Both see the board as it is drawn: the planar setups of these structures have the option Board "As drawn" (the default of schema.PLANAR_SETUP). With "MoM then FEM" the 3D design's optimizations name the
planar copy in PlanarStage (hertzon.solver.optimize runs the same goals and variables on it first, then continues on
the 3D design from its optimum)."""
from __future__ import annotations

import json
from dataclasses import asdict

from . import schema

SOLVERS = ("FEM", "MoM", "MoM then FEM")
# wizard structures whose optimized 3D design is offered with the planar solver. tests/test_planar.py reads every structure
# of the wizard with the planar solver and fails when this list and the solver disagree
PLANAR_STRUCTURES = {"patch": "the inset-fed patch on its ground plane",
                     "cpatch": "the probe-fed circular patch",
                     "cppatch": "the probe-fed patch for circular polarization",
                     "ifa": "the printed inverted-F antenna at the edge of its ground",
                     "uwb": "the disc monopole with its feed line and ground",
                     "uwbrect": "the rectangular monopole with its feed line and ground",
                     "array": "the side-fed patch element (its optimization); the array and feed designs stay FEM"}
SUFFIX = "_MoM"
LIMITS = ("the metal has no thickness and nothing around the board is computed (no housing, no connector). The board "
          "and its ground end where they are drawn (setup option Board 'As drawn'); with 'Infinite' they go on without "
          "an edge")


# structures with a 3D design that the planar solver cannot read at all, and why
NOT_PLANAR = {"dipole": "it is a wire antenna without a board",
              "monopole": "it is a wire antenna without a board",
              "arraycell": "it is a unit cell with periodic boundaries",
              "stub": "its load is a lumped RLC boundary",
              "wilkinson": "its resistor is a lumped RLC boundary",
              "stubbp": "its short circuits are vertical metal walls"}


def why_fem_only(key: str) -> str:
    """Why the wizard offers no solver choice for a structure; "" when it does (PLANAR_STRUCTURES)."""
    if key in PLANAR_STRUCTURES:
        return ""
    if key in NOT_PLANAR:
        return f"the planar solver (method of moments) does not compute this structure: {NOT_PLANAR[key]}"
    return ("this structure is optimized on its circuit and corrected with its 3D design, which starts as FEM. The planar "
            "solver can compute that 3D design: set its solution type to Planar MoM after creating it")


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
    for o in d.optimizations:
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
    for o in design.optimizations:
        o.props["PlanarStage"] = planar.name
    return [planar]
