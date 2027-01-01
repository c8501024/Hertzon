"""A discrete sweep assembles the matrices of one batch of frequencies at a time, not of the whole sweep: EMerge's
default frequency group is every frequency, which held all 71 matrices of a 250k-unknown antenna sweep in memory
at once (14 GB, killed for lack of memory)."""
from types import SimpleNamespace as NS

import numpy as np
import pytest


def _model(calls):
    entry = NS(freq=1e9, Sp=np.zeros((1, 1)), Z0=None, beta=None, _portnumbers=[1])

    class Scalar:
        n = 0

        def __getitem__(self, i):
            return entry

    data = NS(scalar=Scalar())

    def run_sweep(**kw):
        calls.append(kw)
        data.scalar.n = 1
        return data

    return NS(mw=NS(data=NS(scalar=Scalar()), set_frequency=lambda f: None, run_sweep=run_sweep,
                    bc=NS(oftype=lambda t: [])), mesh=NS(n_tets=1000))


def test_sweep_assembles_one_batch_of_frequencies_at_a_time(monkeypatch):
    from hertzon.solver import bridge
    calls = []
    m = _model(calls)
    freqs = list(np.linspace(0.3e9, 1e9, 71))
    bridge._solve_at(m, freqs)
    assert calls[-1]["frequency_groups"] == 1
    monkeypatch.setattr(bridge, "_parallel_workers", lambda m, n, want: 2)
    bridge._solve_at(m, freqs, parallel=True, n_workers=2)
    assert calls[-1]["parallel"] and calls[-1]["frequency_groups"] == 2
    bridge._solve_at(m, freqs, frequency_groups=7)            # an explicit choice (fast sweep) is kept
    assert calls[-1]["frequency_groups"] == 7


@pytest.mark.parametrize("material, kept", [("FR4_epoxy", True), ("silica_optical", False), ("silicon", False)])
def test_volume_matrices_are_kept_only_where_the_next_frequency_uses_them(tmp_path, material, kept):
    """EMerge keeps the volume matrices of the mesh for the next frequency. They are others at every frequency with a
    dispersive material (Sellmeier) or a volume with a conductivity. Metals are not part of the volume."""
    em = pytest.importorskip("emerge")
    from hertzon.model.design import Assignment, Project, Setup
    from hertzon.solver.bridge import Bridge
    p = Project()
    d = p.designs[0]
    d.add_object("CreateBox", "Block", Position="0,0,0", XSize="10mm", YSize="5mm", ZSize="5mm").material = material
    d.add_object("CreateBox", "Plate", Position="0,0,-1mm", XSize="10mm", YSize="5mm", ZSize="1mm").material = "copper"
    d.add_object("CreateRectangle", "Port", Position="5mm,0,0", Axis="X", YSize="5mm", ZSize="5mm")
    d.excitations.append(Assignment("1", "Lumped Port", {"PortNumber": "1", "Impedance": "50ohm"}, objects=["Port"]))
    st = Setup("Setup1")
    st.props.update(Frequency="5GHz", LambdaRefinement="False", CurvedElements="False")
    d.setups.append(st)
    with em.Simulation(f"cache_{material}", save_file=False) as m:
        Bridge(p, d, st, tmp_path).prepare(m)
        assert m.mw.cache_matrices is kept
