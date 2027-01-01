"""A vacuum opening inside a copper wall, material override off: the inner object wins, so no conductor boundary
may cross the opening (#851)."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

em = pytest.importorskip("emerge")

from hertzon.model.design import Command, Project, Setup  # noqa: E402
from hertzon.solver import bridge as B  # noqa: E402


@pytest.mark.parametrize("subtract", [False, True])
@pytest.mark.parametrize("metal", ["copper", "pec"])
def test_the_opening_in_a_metal_wall_stays_open(tmp_path, metal, subtract):
    import gmsh
    p = Project()
    d = p.designs[0]
    d.settings["MaterialOverride"] = "False"
    d.add_object("CreateBox", "Air", Position="0,0,0", XSize="20mm", YSize="40mm", ZSize="10mm")
    wall = d.add_object("CreateBox", "Wall", Position="0,18mm,0", XSize="20mm", YSize="4mm", ZSize="10mm")
    wall.material = metal
    d.add_object("CreateBox", "Opening", Position="4mm,18mm,0", XSize="12mm", YSize="4mm", ZSize="10mm")
    if subtract:
        wall.history.append(Command.new("Subtract", Tools="Opening", KeepOriginals="True"))
    st = Setup("Setup1")
    st.props.update(Frequency="12GHz", LambdaRefinement="False")
    d.setups.append(st)
    b = B.Bridge(p, d, st, tmp_path)
    with em.Simulation("opening_in_metal", save_file=False) as m:
        b.prepare(m)
        m.mw._initialize_field()
        m.mw._initialize_bc_data()
        across, sides = [], []
        for bc in m.mw.bc.boundary_conditions:
            if type(bc).__name__ not in ("SurfaceImpedance", "PEC"):
                continue
            for t in bc.tags:
                x, y, z = np.array(gmsh.model.occ.getCenterOfMass(2, t)) * 1e3
                if 17.999 < y < 22.001 and 0.1 < z < 9.9:
                    if 4.1 < x < 15.9:
                        across.append((type(bc).__name__, t))
                    elif min(abs(x - 4), abs(x - 16)) < 1e-3:
                        sides.append(int(t))
    assert not across
    if metal == "copper":
        assert len(set(sides)) == 2             # the two side walls of the opening are copper surfaces
