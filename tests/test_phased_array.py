"""Phased arrays: the unit cell of the Design Wizard (Phased array element), the finite array check and the
phased array calculator (element positions, taper, steering, gain, grating lobes, element table, panel Gerber).
No FEM solve."""
import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hertzon.model import phased_array as PA  # noqa: E402
from hertzon.model import structures as ST  # noqa: E402
from hertzon.model.design import Project  # noqa: E402
from hertzon.model.structures.phased import (  # noqa: E402
    active_expression,
    active_reflection,
    element_spacing,
    finite_array,
    offset_stripline_z,
    stripline_width,
    lattice_positions,
)


def _cell(values=None):
    p = Project("t")
    r = ST.create_structure("arraycell", values or {}, project=p)
    p.designs += r.designs
    p.materials += r.materials
    return p, r


def test_element_spacing_has_no_grating_lobe_up_to_the_scan_angle():
    for lat in (0, 1):
        d = element_spacing(12.7, 60, lat)
        s = PA.ArraySpec(f_ghz=12.7, lattice=lat, spacing=0.999 * d, size=200)
        for phi in range(0, 360, 15):
            assert PA.grating_lobes(s, 60, phi) == [], (lat, phi)
        s.spacing = 1.05 * d
        assert any(PA.grating_lobes(s, 60, phi) for phi in range(0, 360, 15))
    # a triangular lattice allows 2 / sqrt(3) the spacing of a square one
    assert element_spacing(12.7, 60, 0) / element_spacing(12.7, 60, 1) == pytest.approx(2 / math.sqrt(3))


@pytest.mark.parametrize("lattice", [0, 1])
def test_unit_cell_design(lattice):
    p, r = _cell({"lattice": lattice})
    (d,) = r.designs
    kinds = sorted(b.kind for b in d.boundaries)
    assert kinds.count("Primary") == 2 and kinds.count("Secondary") == 2
    assert [e.kind for e in d.excitations] == ["Lumped Port", "Lumped Port", "Floquet Port"]
    sec = [b for b in d.boundaries if b.kind == "Secondary"]
    assert {b.props["ScanTheta"] for b in sec} == {"scan_theta"}
    op = d.optimizations[0]
    assert op.solution == "Setup1 : Sweep" and op.props["Optimizer"] == "Conjugate Gradient"
    assert [v["name"] for v in op.variables if v["include"]] == ["r1", "r2", "hs", "xf"]
    assert [g["calc"] for g in op.goals] == ["dB(S(1,1)-j*S(1,2))", "dB(S(2,2)+j*S(2,1))"]
    ps = d.parametrics[0]
    assert ps.name == "ScanCheck" and [e["variable"] for e in ps.sweeps] == ["scan_theta", "scan_phi"]
    # the Floquet port stays put when the foam changes (the tuning never moves a port)
    assert "hs" not in d.variables["zport"]
    # the parasitic patch fits into the cell (between opposite sides)
    ev = d.evaluator(p)
    dx, r2 = ev.length(d.variables["dx"]), ev.length(d.variables["r2"])
    inner = dx * (math.sqrt(3) / 2 if lattice == 0 else 1)
    assert 2 * r2 < inner
    board, copper = ST.base.top_view(d, p)
    assert len(copper) == 2 and len(board) == 4      # two patches, the cell outline (the port sheet is no copper)


def test_active_reflection_polarizations():
    assert active_reflection(1, 0) == "S(1,1)-j*S(1,2)"
    assert active_reflection(2, 0) == "S(2,2)+j*S(2,1)"
    assert active_reflection(1, 1) == "S(1,1)+j*S(1,2)"
    assert active_reflection(2, 2) == "S(2,2)"


def test_finite_array_check():
    p, r = _cell()
    (cell,) = r.designs
    assert len(lattice_positions(True, 10, 1)) == 7 and len(lattice_positions(True, 10, 2)) == 19
    assert len(lattice_positions(False, 10, 1)) == 9
    pts = lattice_positions(True, 10, 1)
    assert pts[0] == (0, 0) and all(math.hypot(*q) == pytest.approx(10) for q in pts[1:])
    f = finite_array(cell, 1, 30, 0, 0)
    assert len(f.excitations) == 14 and not f.parametrics and f.settings["AutoOpen"] == "Auto Open"
    assert "Floquet Port" not in {e.kind for e in f.excitations}
    expr = f.reports[0].traces[0]
    assert expr.startswith("dB((S(1,1)*1+S(1,2)*(-j)") and expr.count("S(1,") == 14
    # broadside: no phase factors; a scanned beam: the path differences of the other elements
    assert "exp" not in active_expression(pts, 1, 0, 0, 0)
    assert "exp" in active_expression(pts, 1, 30, 0, 0)
    assert active_expression(pts, 2, 0, 0, 2) == "S(2,2)"


def test_positions_and_cell_area():
    s = PA.ArraySpec(f_ghz=11.7, spacing=14.3, size=500)
    xy = PA.positions(s)
    # about the aperture area over the cell area
    assert len(xy) == pytest.approx(math.pi * 250 ** 2 / s.cell_area(), rel=0.03)
    d = np.hypot(*(xy[:, None, :] - xy[None, :, :]).transpose(2, 0, 1))
    np.fill_diagonal(d, np.inf)
    assert d.min() == pytest.approx(14.3)
    s.outline, s.size, s.height, s.lattice = 2, 100, 50, 1
    xy = PA.positions(s)
    assert np.abs(xy[:, 0]).max() <= 50 and np.abs(xy[:, 1]).max() <= 25


def test_gain_of_a_uniform_panel_is_the_aperture_gain():
    s = PA.ArraySpec(f_ghz=11.7, spacing=14.3, size=400)
    b = PA.analyze(s, 0, 0)
    n = len(PA.positions(s))
    g = 10 * math.log10(4 * math.pi * n * s.cell_area() / s.lam ** 2)
    assert b.gain_dbi == pytest.approx(g, abs=1e-6)
    assert b.sidelobe_db == pytest.approx(-17.6, abs=0.8)          # uniform circular aperture
    # scanned: cos theta of the projected aperture
    b60 = PA.analyze(s, 60, 0)
    assert b.gain_dbi - b60.gain_dbi == pytest.approx(-10 * math.log10(0.5), abs=0.05)
    assert b60.beamwidth[0] == pytest.approx(2 * b.beamwidth[0], rel=0.1)


def test_taylor_taper_and_quantized_phases():
    s = PA.ArraySpec(f_ghz=11.7, spacing=14.3, size=400, taper=1, sll=30, nbar=5)
    b = PA.analyze(s, 0, 0)
    assert b.sidelobe_db == pytest.approx(-30, abs=1.5)
    assert 0.8 < b.taper_efficiency < 0.95
    s.taper, s.bits = 0, 3
    xy = PA.positions(s)
    ph = PA.steering_phases(s, xy, 30, 45)
    assert np.allclose(ph / 45, np.round(ph / 45))
    g3 = PA.analyze(s, 30, 45, xy).gain_dbi
    s.bits = 0
    g = PA.analyze(s, 30, 45, xy).gain_dbi
    assert 0.05 < g - g3 < 0.4                    # 3 bits: about 0.23 dB quantization loss


def test_element_model_from_scan_data():
    el = PA.element_from_cell([0, 30, 60], [0.1, 0.2, 0.5], [0.1, 0.3, 0.7], efficiency=0.9)
    assert el.mismatch(60, 0) == pytest.approx(0.75)
    assert el.mismatch(60, 90) == pytest.approx(0.51)
    s = PA.ArraySpec(size=300, element=el)
    s2 = PA.ArraySpec(size=300)
    assert PA.analyze(s2, 0).gain_dbi - PA.analyze(s, 0).gain_dbi == pytest.approx(
        -10 * math.log10(0.9 * 0.99), abs=1e-6)


def test_element_table_and_gerber():
    s = PA.ArraySpec(size=100, bits=4)
    csv = PA.element_table(s, [(0, 0), (30, 90)]).splitlines()
    n = len(PA.positions(s))
    assert len(csv) == n + 1
    assert csv[0].split(",")[-2:] == ["phase_deg_t30_p90", "state_t30_p90"]
    files = PA.panel_gerbers(s, PA.PanelElement(4.1, 5.5, 1.4), "P")
    assert set(files) == {"P-Antenna-F_Cu.gbr", "P-Antenna-B_Cu.gbr", "P-Antenna-Edge_Cuts.gbr",
                          "P-Antenna-PTH.drl", "P-Parasitic-B_Cu.gbr", "P-Parasitic-Edge_Cuts.gbr"}
    assert files["P-Antenna-F_Cu.gbr"].count("D03*") == n
    assert files["P-Antenna-PTH.drl"].count("\nX") == 2 * n
    assert "%LPC*%" in files["P-Antenna-B_Cu.gbr"]
    p, r = _cell()
    el = PA.panel_element_from_design(r.designs[0], p)
    assert el.r1 > 0 and el.r2 > el.r1 and el.via == pytest.approx(0.3)


def test_optimization_over_scan_variations(tmp_path):
    from hertzon.solver.optimize import Optimizer, parse_variations
    assert parse_variations("scan_theta=0deg; scan_theta=45deg, scan_phi=90deg ;") == [
        {"scan_theta": "0deg"}, {"scan_theta": "45deg", "scan_phi": "90deg"}]
    with pytest.raises(ValueError, match="name=value"):
        parse_variations("scan_theta")
    p, r = _cell({"scan_goal": 50})
    op = r.designs[0].optimizations[0]
    assert op.props["Variations"] == ("scan_theta=0deg; scan_theta=50deg, scan_phi=0deg; "
                                      "scan_theta=50deg, scan_phi=90deg")
    assert not _cell({"scan_goal": 0})[1].designs[0].optimizations[0].props.get("Variations")
    path = tmp_path / "cell.hzn"
    p.save(path)
    o = Optimizer(str(path), r.main, op.name, tmp_path / "opt")
    assert len(o.variations) == 3
    op.props["Variations"] = "r1=4mm"
    p.save(path)
    with pytest.raises(ValueError, match="optimized"):
        Optimizer(str(path), r.main, op.name, tmp_path / "opt")
    op.props["Variations"] = "nope=1"
    p.save(path)
    with pytest.raises(ValueError, match="not a variable"):
        Optimizer(str(path), r.main, op.name, tmp_path / "opt")


def test_stripline_width():
    # 50 ohm in air: w / b = 1.44 (zero thickness, Cohn); a higher permittivity narrows the line
    assert stripline_width(50, 1.0, 1.0) == pytest.approx(1.44, abs=0.01)
    assert stripline_width(50, 0.508, 3.66) == pytest.approx(0.278, abs=0.005)
    assert stripline_width(75, 0.508, 3.66) < stripline_width(50, 0.508, 3.66)
    # offset in the middle: the symmetric stripline
    assert offset_stripline_z(0.278, 0.254, 0.254, 3.66) == pytest.approx(50, abs=0.3)


def test_aperture_coupled_element():
    p, r = _cell({"feed": "Aperture", "scan_goal": 0})
    (d,) = r.designs
    names = {o.name for o in d.objects}
    assert {"FeedChannel", "Line1", "Line2", "Slot1", "Slot2", "Port1", "Port2"} <= names
    assert "Probe1" not in names and "xf" not in d.variables
    ev = d.evaluator(p)
    v = {k: ev.length(d.variables[k]) * 1e3 for k in ("ls1", "ls2", "ws", "wf1", "wf2", "lst1", "xp", "g", "dx")}
    # the fence stays inside the cell; line 2 (deeper, further from the slot ground) is wider
    inner = v["dx"] * math.sqrt(3) / 2
    assert max(v["ls1"] / 2, v["lst1"], v["xp"]) + v["g"] < inner / 2
    assert v["wf2"] > v["wf1"]
    assert offset_stripline_z(v["wf1"], 0.1, 0.4, 3.66) == pytest.approx(50, rel=1e-3)
    ch = next(o for o in d.objects if o.name == "FeedChannel")
    assert ch.history[-1].kind == "Unite" and ch.history[-1].props["Tools"].count(",") == 2
    gnd = next(o for o in d.objects if o.name == "Ground")
    assert gnd.history[-1].kind == "Subtract" and gnd.history[-1].props["Tools"] == "Slot1,Slot2"
    ports = [e for e in d.excitations if e.kind == "Lumped Port"]
    assert [e.props["IntegrationLine"] for e in ports] == ["xp,-lo,-(h1+h12+h2);xp,-lo,-h1",
                                                            "-lo,xp,-(h1+h12+h2);-lo,xp,-(h1+h12)"]
    opt = {v["name"] for v in d.optimizations[0].variables if v["include"]}
    assert opt == {"r1", "r2", "hs", "ls1", "ls2", "lst1", "lst2", "wt1", "wt2"}
    # the panel artwork: five copper layers, fence and port vias
    el = PA.panel_element_from_design(d, p)
    assert el.aperture
    fence = PA.aperture_shapes(el)["fence"]
    nv = len(fence)
    assert nv > 20 and min(math.dist(a, b) for i, a in enumerate(fence) for b in fence[:i]) > 0.4
    s = PA.ArraySpec(size=60)
    n = len(PA.positions(s))
    files = PA.panel_gerbers(s, el, "A")
    assert {f"A-Antenna-L{k}_Cu.gbr" for k in range(1, 6)} | {"A-Antenna-Fence-L2-L5.drl", "A-Antenna-Feed1-L3-L5.drl",
                                                              "A-Antenna-Feed2-L4-L5.drl"} <= set(files)
    assert files["A-Antenna-L2_Cu.gbr"].count("G36*") == 1 + 2 * n
    assert files["A-Antenna-L3_Cu.gbr"].count("G36*") == 2 * n
    assert files["A-Antenna-Fence-L2-L5.drl"].count("\nX") == nv * n
    assert files["A-Antenna-Feed2-L4-L5.drl"].count("\nX") == n
    # the finite array check builds the same feed for every element
    f = finite_array(d, 1)
    assert len([e for e in f.excitations if e.kind == "Lumped Port"]) == 14
    assert sum(o.name.startswith("FeedChannel") for o in f.objects) == 7
    assert next(o for o in f.objects if o.name == "Ground").history[-1].props["Tools"].count("Slot") == 14
    assert "mm+(xp)" in next(e for e in f.excitations if e.name == "3").props["IntegrationLine"]
