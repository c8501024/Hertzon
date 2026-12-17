"""A lumped port must lie inside the solved region: on the outer boundary its sheet has field on one side only and
the S-parameters are wrong, so the solve stops with a clear message before meshing."""
import pytest

from hertzon.model.design import Assignment, Project, Setup


def _board(neg_y: str):
    """Microstrip on FR4 that starts at y = 0 with its port there; the region ends at y = -neg_y."""
    p = Project()
    d = p.designs[0]
    d.units = "mm"
    A = d.add_object
    A("CreateBox", "Sub", Position="0,0,0", XSize="40", YSize="28", ZSize="1.6").material = "FR4_epoxy"
    A("CreateRectangle", "Gnd", Position="0,0,0", Axis="Z", XSize="40", YSize="28")
    A("CreateRectangle", "Trace", Position="19.5,0,1.6", Axis="Z", XSize="1", YSize="16")
    A("CreateRectangle", "PortSheet", Position="19.5,0,0", Axis="Y", XSize="1", ZSize="1.6")
    A("CreateRegion", "Region", **{"PaddingType": "Absolute Offset", "+X": "20mm", "-X": "20mm", "+Y": "20mm",
                                   "-Y": neg_y, "+Z": "20mm", "-Z": "20mm"})
    d.boundaries.append(Assignment("PEC", "Perfect E", {}, objects=["Gnd", "Trace"]))
    d.boundaries.append(Assignment("Rad", "Radiation", {}, objects=["Region"]))
    d.excitations.append(Assignment("1", "Lumped Port", {"PortNumber": "1", "Impedance": "50ohm",
                                                         "IntegrationLine": "20,0,0;20,0,1.6"},
                                    objects=["PortSheet"]))
    st = Setup("Setup1")
    st.props.update(Frequency="0.9GHz", MaximumPasses="1", CurvedElements="False")
    d.setups.append(st)
    return p, d, st


def _prepare(tmp_path, neg_y, monkeypatch):
    em = pytest.importorskip("emerge")
    from hertzon.solver import bridge as B
    p, d, st = _board(neg_y)
    b = B.Bridge(p, d, st, tmp_path / "out")
    # stop right after the ports are set up: only the check is tested here
    monkeypatch.setattr(B.Bridge, "set_solver", lambda self: (_ for _ in ()).throw(StopIteration("ports done")))
    with em.Simulation(f"edge_{tmp_path.name}", save_file=False) as m:
        b._run_in(m)


def test_lumped_port_on_the_outer_boundary_stops_the_solve(tmp_path, monkeypatch):
    with pytest.raises(Exception) as e:
        _prepare(tmp_path, "0mm", monkeypatch)
    assert "Lumped port '1' lies on the outer boundary of the solved region" in str(e.value)


def test_lumped_port_inside_the_region_passes(tmp_path, monkeypatch):
    with pytest.raises(Exception) as e:
        _prepare(tmp_path, "5mm", monkeypatch)
    assert "ports done" in str(e.value) and "outer boundary" not in str(e.value)
