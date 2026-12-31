"""The sweep an emission report needs: far fields from 30 MHz to 1 GHz."""
from __future__ import annotations

from . import schema


def _saves(design, sw) -> bool:
    return sw.props.get("Enabled", "True") == "True" and (
        sw.props.get("SaveFarFields", "False") == "True" if schema.is_planar(design) else schema.sweep_saves_far_fields(sw.props))


def has_sweep(design, ev) -> bool:
    """A sweep with far fields that covers a part of the band from 30 MHz to 1 GHz."""
    for st in design.setups:
        for sw in st.sweeps:
            try:
                if _saves(design, sw) and ev.freq(sw.props["Start"]) < 1e9 and ev.freq(sw.props["Stop"]) > 30e6:
                    return True
            except (KeyError, ValueError):
                continue
    return False


def add_sweep(design, setup=None):
    """Adds the sweep to a setup (default: the first one) and returns it: every 10 MHz, with far fields."""
    from .design import Sweep
    st = setup or design.setups[0]
    names = {s.name for s in st.sweeps}
    name = next(n for n in ["EMC"] + [f"EMC{i}" for i in range(2, 99)] if n not in names)
    sw = Sweep(name)
    # an interpolating sweep of the 3D FEM has S-parameters only
    sw.props.update(SweepType="Interpolating" if schema.is_planar(design) else "Fast", Distribution="Linear Count", Start="30MHz",
                    Stop="1GHz", Count="98", SaveFarFields="True")
    st.sweeps.append(sw)
    return sw
