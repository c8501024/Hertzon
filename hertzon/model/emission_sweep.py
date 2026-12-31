"""What an emission report needs of the analysis: a sweep with far fields from 30 MHz to 1 GHz, of a planar design from a board
that ends where it is drawn."""
from __future__ import annotations

from . import schema

VIAS = 40, "4mm"              # the setup for a board with more vias than this thins them out to this distance


def _on(x) -> bool:
    return x.props.get("Enabled", "True") == "True"


def _saves(design, sw) -> bool:
    return _on(sw) and (
        sw.props.get("SaveFarFields", "False") == "True" if schema.is_planar(design) else schema.sweep_saves_far_fields(sw.props))


def _sweeps(design, ev):
    """(setup, sweep) with far fields over a part of the band from 30 MHz to 1 GHz."""
    for st in design.setups:
        for sw in st.sweeps if _on(st) else ():
            try:
                if _saves(design, sw) and ev.freq(sw.props["Start"]) < 1e9 and ev.freq(sw.props["Stop"]) > 30e6:
                    yield st, sw
            except (KeyError, ValueError):
                continue


def infinite(st) -> bool:
    """The setup of a planar design solves a board without an edge: it has no emission."""
    return "Board" in st.props and st.props["Board"] != "As drawn"


def closed(design) -> str:
    """Why a 3D FEM design radiates nothing whatever is analyzed; '' for one with an open region and for a planar board."""
    if schema.is_planar(design) or design.settings.get("AutoOpen", "Off") != "Off" or any(
            b.kind in ("Radiation", "PML") and b.enabled for b in design.boundaries):
        return ""
    return "The model is closed all around, so nothing is radiated: turn on Auto Open in the Design Settings, or make it a Planar MoM design if it is a board"


def setup(design, ev):
    """The first setup with a sweep that an emission report can use, None without one."""
    return next((st for st, _ in _sweeps(design, ev) if not infinite(st)), None)


def solution(design, ev) -> str:
    """'Setup : Sweep' of this setup, for a report made before the analysis; '' without one."""
    return next((f"{st.name} : {sw.name}" for st, sw in _sweeps(design, ev) if not infinite(st)), "")


def has_sweep(design, ev) -> bool:
    """A sweep that an emission report can use."""
    return setup(design, ev) is not None


def missing(design, ev) -> str:
    """Why an emission report has nothing to show even after Analyze; '' when all is there."""
    if has_sweep(design, ev):
        return ""
    if not design.setups:
        return "The design has no solution setup yet."
    if schema.is_planar(design) and all(infinite(st) for st in design.setups):
        names = " and ".join(st.name for st in design.setups[:3])
        return f"{names} solve{'s' * (len(design.setups) == 1)} a board without an edge, which has no emission."
    return "No sweep has far fields from 30 MHz to 1 GHz yet."


def add_sweep(design, setup=None):
    """Adds the sweep to a setup (default: the first one) and returns it: every 10 MHz, on a board closer at narrow resonances, with far fields."""
    from .design import Sweep
    st = setup or design.setups[0]
    names = {s.name for s in st.sweeps}
    name = next(n for n in ["EMC"] + [f"EMC{i}" for i in range(2, 99)] if n not in names)
    sw = Sweep(name)
    # an interpolating sweep of the 3D FEM has S-parameters only
    sw.props.update(SweepType="Interpolating" if schema.is_planar(design) else "Fast", Distribution="Linear Count", Start="30MHz",
                    Stop="1GHz", Count="98", SaveFarFields="True", **({"Resonances": "True"} if schema.is_planar(design) else {}))
    st.sweeps.append(sw)
    return sw


def own_setup(design) -> bool:
    """The sweep gets a setup of its own: a planar design, whose other setups may be for S-parameters, with a finer mesh or a
    board without an edge, and any design that has no setup."""
    return schema.is_planar(design) or not design.setups


def what(design) -> str:
    """What prepare adds, in words."""
    if not own_setup(design):
        return f"Add a sweep from 30 MHz to 1 GHz with far fields to {design.setups[0].name}"
    return "Add the setup EMC: 30 MHz to 1 GHz with far fields" + (
        ", the board as drawn, the mesh for boards with all their copper" if schema.is_planar(design) else "")


def prepare(project, design, solver: str = "Auto"):
    """Adds what an emission report needs of the analysis, see own_setup, and returns (setup, sweep). The setups that are there
    stay as they are. solver: the matrix solver of a new 3D FEM setup."""
    from .design import Setup
    from .materials import is_conductor
    if not own_setup(design):
        return design.setups[0], add_sweep(design)
    st = Setup(design.unique_name("EMC"))
    if schema.is_planar(design):
        st.props = schema.defaults(schema.PLANAR_SETUP)
        vias = sum(o.history[0].kind == "CreateCylinder" and not o.consumed_by and o.model and is_conductor(project.material(o.material))
                   for o in design.objects if o.history)
        st.props.update(Board="As drawn", MeshLevel="Coarse", ViaSpacing=VIAS[1] if vias > VIAS[0] else "")
    else:
        st.props["Solver"] = solver
    st.props["Frequency"] = "1GHz"
    design.setups.append(st)
    return st, add_sweep(design, st)
