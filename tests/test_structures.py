"""Design wizard catalogue (model/structures): synthesis, circuit, 3D design and optimization of each structure,
the MCP tools and the dialog. No FEM solve."""
import json
import math
import os
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hertzon.model import structures as ST  # noqa: E402
from hertzon.model.design import Project  # noqa: E402
from hertzon.model.structures.couplers import Branchline  # noqa: E402
from hertzon.model.structures.matching import binomial_impedances  # noqa: E402


def _made(key, values=None, **kw):
    p = Project("t")
    r = ST.create_structure(key, values or {}, project=p, **kw)
    p.designs += r.designs
    p.materials += r.materials
    return p, r


def _s(p, circ, f_ghz):
    from hertzon.solver.circuit import analyze
    return analyze(p, circ, np.atleast_1d(f_ghz) * 1e9).S


def db(x):
    return 20 * np.log10(np.abs(x))


def test_catalogue_is_consistent():
    keys = [s.key for s in ST.CATALOG]
    assert len(keys) == len(set(keys))
    cats = dict(ST.CATEGORIES)
    for s in ST.CATALOG:
        assert s.category in cats, s.key
        assert ST.icon(s).startswith("<svg"), s.key
        assert s.title and s.description and s.use
    avail = {s.key for s in ST.CATALOG if s.status == ST.AVAILABLE}
    assert {"qwt", "branchline", "patch", "hairpin"} <= avail
    with pytest.raises(ValueError, match="not available"):
        ST.structure("slot").create()
    with pytest.raises(ValueError, match="own designer"):
        ST.create_structure("patch")


def test_binomial_transformer_impedances():
    # Pozar example 5.6: three sections from 50 to 100 ohm
    z = binomial_impedances(50, 100, 3)
    assert np.allclose(z, [54.5, 70.7, 91.7], atol=0.1)
    assert binomial_impedances(50, 12.5, 1) == pytest.approx([25.0])


def test_branchline_impedances():
    zs, zp = Branchline.impedances(50, 3.0103)
    assert zs == pytest.approx(50 / math.sqrt(2), rel=1e-4) and zp == pytest.approx(50, rel=1e-4)
    zs, zp = Branchline.impedances(50, 6.0206)                   # quarter of the power to the coupled port
    assert zs == pytest.approx(50 * math.sqrt(0.75), rel=1e-4) and zp == pytest.approx(zs * 2, rel=1e-4)


@pytest.mark.parametrize("key,values,ports", [("qwt", {}, 2), ("qwt", {"n": 4, "zl": 100}, 2),
                                              ("branchline", {}, 4), ("branchline", {"c": 6}, 4),
                                              ("tee", {}, 3), ("tee", {"k": 2}, 3), ("stepped", {}, 2),
                                              ("stepped", {"n": 3}, 2), ("stub", {}, 1),
                                              ("stub", {"xl": -30}, 1), ("stubbp", {}, 2), ("stubbp", {"n": 4}, 2),
                                              ("edge", {}, 2), ("edge", {"n": 4}, 2), ("stubbs", {}, 2),
                                              ("stubbs", {"n": 5}, 2),
                                              ("wilkinson", {}, 3), ("coupled", {}, 4),
                                              ("coupled", {"c": 20}, 4), ("corporate", {}, 5),
                                              ("corporate", {"n": "2"}, 3), ("corporate", {"n": "8"}, 9),
                                              ("corporate", {"junction": "Wilkinson"}, 5), ("series", {}, 5),
                                              ("series", {"n": 7, "taper": "Chebyshev", "sll": 20}, 8),
                                              ("butler", {}, 8)])
def test_circuit_3d_and_optimization_share_the_variables(key, values, ports):
    p, r = _made(key, values)
    circ, d3 = r.designs
    assert circ.kind == "circuit" and d3.kind == "3d"
    assert len(d3.excitations) == ports
    op = circ.optimizations[0]
    assert op.name == r.optimization == "MultiFidelity1"
    assert op.props["MultiFidelity"] == "True" and op.props["FineModel"] == d3.name
    for v in op.variables:
        assert v["name"] in circ.variables and v["name"] in d3.variables
        assert float(v["min"].removesuffix("mm")) >= 0.1 - 1e-9          # never below the smallest feature
    assert r.materials and r.materials[0].name in {m.name for m in p.materials}
    assert not [w for w in r.warnings if "does not close" in w]


def test_start_values_are_close():
    p, r = _made("qwt")
    s = _s(p, r.designs[0], [2.2, 2.45, 2.7])
    assert (db(s[:, 0, 0]) < -25).all()
    p, r = _made("branchline")
    s = _s(p, r.designs[0], 2.45)[0]
    assert abs(db(s[1, 0]) + 3.01) < 0.6 and abs(db(s[2, 0]) + 3.01) < 0.6
    assert db(s[0, 0]) < -15 and db(s[3, 0]) < -15
    assert abs(np.degrees(np.angle(s[2, 0] / s[1, 0])) + 90) < 3


def test_wilkinson_isolates_the_outputs():
    p, r = _made("wilkinson")
    s = _s(p, r.designs[0], 2.45)[0]
    assert abs(db(s[1, 0]) + 3.01) < 0.3 and abs(db(s[2, 0]) + 3.01) < 0.3
    assert db(s[0, 0]) < -25 and db(s[1, 1]) < -25 and db(s[2, 1]) < -25
    d3 = r.designs[1]
    # the resistor bridges the ends of the arms as the layout places them (here 2 La + Wa)
    ev = d3.evaluator(p)
    assert abs(ev.length(d3.variables["R1_Gap"]) - ev.length("2*La + Wa")) < 1e-12
    assert any(b.name == "R1" for b in d3.boundaries)


def test_unequal_wilkinson_splits_as_asked_and_its_layout_closes_the_loop():
    from hertzon.model.circuit_layout import update_layout
    sub = ST.Substrate(material="Rogers RO4003C (tm)", er=3.55, tand=0.0027, h=1.524)
    p, r = _made("wilkinson", {"k": 2, "f0": 2.4}, substrate=sub)
    circ, d3 = r.designs
    assert not r.warnings
    s = _s(p, circ, 2.4)[0]
    assert abs(db(s[1, 0]) - db(s[2, 0]) + 10 * math.log10(2)) < 0.25        # P3/P2 = 2
    assert db(s[0, 0]) < -20 and db(s[1, 1]) < -20 and db(s[2, 2]) < -20 and db(s[2, 1]) < -25
    syn = {v.name: v.value for v in r.synthesis.variables}
    assert abs(syn["R_iso"] - 50 * (math.sqrt(2) + 1 / math.sqrt(2))) < 1e-6
    assert syn["Wa2"] < syn["Wa3"] and syn["Wt2"] < syn["Wt3"]
    # the resistor bridges the arm ends where the layout puts them: no trace outside the schematic, no overlap
    # (a 0603 chip on its pads, centred between them, joined by leads)
    assert "Route_W" not in d3.variables
    assert {"R1_Pad1", "R1_Pad2", "R1_Lead1", "R1_Lead2"} <= {o.name for o in d3.objects}
    # a schematic whose arms end at different x: one clear warning with the offset, the resistor still in place
    run3 = next(c for c in circ.components if c.name == "MS3")
    run3.props["L"] = "Lb + Wa2 - Wa3 + 1.5mm"
    warn = update_layout(p, d3)
    assert len(warn) == 1 and "R1" in warn[0] and "1.5 mm apart across its axis" in warn[0], warn
    assert any(b.name == "R1" for b in d3.boundaries)
    # the package of the resistor: by frequency, or chosen; a large chip moves the arms apart so that it fits
    pkg = lambda r_: next(c.props.get("Footprint") for c in r_.designs[0].components if c.name == "R1")  # noqa: E731
    assert pkg(_made("wilkinson", {"k": 2, "f0": 6})[1]) == "R_0402"
    assert pkg(_made("wilkinson", {"k": 2, "f0": 12})[1]) == "R_0201"
    p2, r2 = _made("wilkinson", {"k": 2, "pkg": "1206"})
    assert pkg(r2) == "R_1206" and not [w for w in r2.warnings if "R1" in w or "Route" in w]
    p2, r2 = _made("wilkinson", {"k": 2, "pkg": "Sheet"})
    assert pkg(r2) is None and not r2.warnings
    # equal split stays as it was
    p1, r1 = _made("wilkinson", {"k": 1})
    assert {v.name for v in r1.synthesis.variables} == {"Wa", "Lb", "La", "Wf", "lf"}


def test_rat_race_splits_in_phase_and_isolates():
    p, r = _made("ratrace")
    circ, d3 = r.designs
    s = _s(p, circ, 2.45)[0]
    assert abs(db(s[1, 0]) + 3.2) < 0.3 and abs(db(s[2, 0]) + 3.2) < 0.3
    assert db(s[0, 0]) < -30 and db(s[3, 0]) < -30 and db(s[3, 3]) < -30
    assert abs(np.angle(s[2, 0] / s[1, 0], deg=True)) < 3
    assert {"Wr", "Rm"} <= set(d3.variables) and len(d3.excitations) == 4
    board, copper = ST.base.top_view(d3, p)
    assert len(copper) == 5 and len(copper[0]) == 146          # the ring (outer + inner + slit) and four feeds
    # the feeds leave the ring radially at 180, 240, 300 and 0 degrees and end on the board edge, square to it
    ev = d3.evaluator(p)
    rp = ev.length("Rp") * 1e3
    for a in d3.excitations:
        x, y = (v * 1e3 for v in ev.points(a.props["IntegrationLine"])[0][:2])
        ang = {"2": 180, "1": 240, "3": 300, "4": 0}[a.name]
        assert (x, y) == pytest.approx((rp * math.cos(math.radians(ang)), rp * math.sin(math.radians(ang))), abs=1e-6)
        assert any(_on_segment((x, y), board[i - 1], board[i]) for i in range(len(board)))


def _on_segment(q, a, b, tol=1e-6):
    (x, y), (x1, y1), (x2, y2) = q, a, b
    cross = (x2 - x1) * (y - y1) - (y2 - y1) * (x - x1)
    dot = (x - x1) * (x2 - x1) + (y - y1) * (y2 - y1)
    return abs(cross) < tol * math.hypot(x2 - x1, y2 - y1) and 0 <= dot <= (x2 - x1) ** 2 + (y2 - y1) ** 2


def test_coupled_line_coupler_couples_as_asked():
    from hertzon.model.structures.couplers import CoupledLineCoupler
    ze, zo = CoupledLineCoupler.impedances(50, 10)               # Pozar example 7.7: 69.4 and 36.0 ohm
    assert ze == pytest.approx(69.37, abs=0.05) and zo == pytest.approx(36.04, abs=0.05)
    p, r = _made("coupled")
    s = _s(p, r.designs[0], 2.45)[0]
    assert abs(db(s[2, 0]) + 15) < 0.5 and db(s[0, 0]) < -20 and db(s[3, 0]) < -20


def test_printed_ifa():
    from hertzon.model.structures.antennas import ifa_eeff
    assert ifa_eeff(4.4) == pytest.approx(1.51)
    p, r = _made("ifa")
    (d3,) = r.designs
    op = d3.optimizations[0]
    assert [v["name"] for v in op.variables if v["include"]] == ["L", "s"]
    assert r.materials[0].name == "IFA_Er3.66" and len(d3.excitations) == 1
    board, copper = ST.base.top_view(d3, p)
    assert board and len(copper) == 4
    lam = 299.792458 / 2.45
    assert float(d3.variables["L"].removesuffix("mm")) + 4 == pytest.approx(lam / 4 / math.sqrt(ifa_eeff(3.66)))


def test_circular_patch_radius_and_probe():
    from scipy.special import jv
    from hertzon.model.structures.antennas import circular_patch
    sub = ST.Substrate(er=2.2, h=1.588, tand=0.0009)
    c = circular_patch(10, sub)
    # TM11 resonance of the effective radius: f = 1.8412 c0 / (2 pi ae sqrt(er))
    assert 1.84118 * 299.792458 / (2 * math.pi * c["ae"] * math.sqrt(2.2)) == pytest.approx(10, rel=0.015)
    assert c["a"] < c["ae"] < 1.2 * c["a"] and c["efficiency"] > 0.9
    p, r = _made("cpatch")
    (d3,) = r.designs
    op = d3.optimizations[0]
    assert [v["name"] for v in op.variables if v["include"]] == ["a", "rho"]
    assert r.materials[0].name == "Patch_Er3.66" and op.props["Optimizer"] == "Derivative Trust Region"
    c = circular_patch(2.45, ST.Substrate())
    rho = float(d3.variables["rho"].removesuffix("mm"))
    assert c["r_edge"] * (jv(1, 1.84118 * rho / c["ae"]) / jv(1, 1.84118)) ** 2 == pytest.approx(50, rel=1e-3)
    board, copper = ST.base.top_view(d3, p)
    assert board and len(copper) == 1 and len(copper[0]) == 72


def test_cp_patch_cuts_two_corners():
    from hertzon.model.structures.antennas import square_patch
    p, r = _made("cppatch")
    (d3,) = r.designs
    op = d3.optimizations[0]
    assert [v["name"] for v in op.variables if v["include"]] == ["L", "c", "xf"]
    assert [g["calc"] for g in op.goals] == ["dB(S(1,1))", "dB(AxialRatioAtMax)"]
    s = square_patch(2.45, ST.Substrate())
    L, c = (float(d3.variables[k].removesuffix("mm")) for k in ("L", "c"))
    assert c * c / (L * L) == pytest.approx(1 / (2 * s["q"]), rel=1e-3)
    board, copper = ST.base.top_view(d3, p)
    (poly,) = copper
    area = 0.5 * sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]))
    assert area == pytest.approx(L * L - c * c, rel=1e-6)     # counter-clockwise, two triangles cut


@pytest.mark.parametrize("key,feed,radiator", [("uwb", 0, ["a"]), ("uwb", 1, ["a"]),
                                               ("uwbrect", "microstrip", ["W", "L", "c"]),
                                               ("uwbrect", "coplanar", ["W", "L", "c"])])
def test_uwb_monopoles(key, feed, radiator):
    from hertzon.model.structures.uwb import CPW, cpw_z0, substrate_factor
    assert substrate_factor(4.4) == pytest.approx(1.15, abs=0.002)
    p, r = _made(key, {"feed": feed})
    (d3,) = r.designs
    op = d3.optimizations[0]
    assert op.solution == "Setup1 : Sweep" and op.props["Optimizer"] == "Derivative Trust Region"
    assert [v["name"] for v in op.variables if v["include"]] == radiator + ["p", "Lg"]
    assert op.goals == [{"calc": "dB(S(1,1))", "start": "3.1GHz", "stop": "10.6GHz", "cond": "<=", "value": "-10",
                         "weight": "1"}]
    st = d3.setups[0]
    assert st.props["Frequency"] == "10.6GHz" and st.sweeps[0].props["Enabled"] != "False"
    assert st.sweeps[0].props["Start"] == "2.48GHz" and st.sweeps[0].props["Stop"] == "11.66GHz"
    v = {k: float(x.removesuffix("mm")) for k, x in d3.variables.items() if x.endswith("mm")}
    k = substrate_factor(3.66)
    height = 2 * v["a"] + v["a"] / 4 if key == "uwb" else v["L"] + v["W"] / (2 * math.pi)
    assert height + v["p"] == pytest.approx(72 / (3.1 * k), rel=1e-5)          # lowest frequency of the planar monopole
    cpw = ST.structure(key).spec({"feed": feed})["feed"] == CPW
    board, _top, bottom = ST.base.top_view(d3, p, bottom=True)
    assert board and len(d3.excitations) == 1
    if cpw:
        assert cpw_z0(v["wf"], v["s"], ST.Substrate()) == pytest.approx(50, rel=1e-3) and not bottom
        assert d3.excitations[0].props["IntegrationLine"] == "0,gb,h;0,gb + gp,h"
    else:
        assert len(bottom) == 1 and d3.excitations[0].props["IntegrationLine"] == "0,0,0;0,0,h"
        xs, ys = zip(*bottom[0])
        assert max(ys) == pytest.approx(v["Lg"]) and max(xs) - min(xs) == pytest.approx(v["Bx"])
    assert {o.name for o in d3.objects if not o.consumed_by} >= {"Substrate", "Radiator", "PortSheet"}


def test_choice_fields():
    s = ST.structure("uwb")
    assert s.spec({"feed": "Coplanar"})["feed"] == 1 and s.spec({"feed": "micro"})["feed"] == 0
    assert s.spec({"feed": 1})["feed"] == 1
    with pytest.raises(ValueError, match="choose one of"):
        s.spec({"feed": "stripline"})
    with pytest.raises(ValueError, match="between"):
        s.spec({"feed": 2})


@pytest.mark.parametrize("key,var", [("dipole", "Larm"), ("monopole", "L")])
def test_wire_antennas_are_3d_designs_with_a_tuning(key, var):
    from hertzon.model.structures.antennas import resonant_fraction
    assert resonant_fraction(100) == pytest.approx(0.474, abs=0.002)
    p, r = _made(key)
    (d3,) = r.designs
    assert d3.kind == "3d" and r.main == d3.name and len(d3.excitations) == 1
    op = d3.optimizations[0]
    assert op.solution == "Setup1 : LastAdaptive" and op.props["Optimizer"] == "Derivative Trust Region"
    assert [v["name"] for v in op.variables if v["include"]] == [var]
    assert op.goals[0]["start"] == op.goals[0]["stop"] == "1GHz"
    lam = 299.792458
    assert 0.23 * lam < float(d3.variables[var].removesuffix("mm")) < 0.245 * lam
    board, rects = ST.base.side_view(d3, p)
    assert len(rects) == 2


def test_tee_divider_splits_as_asked():
    from hertzon.model.structures.dividers import TeeDivider
    assert TeeDivider.impedances(50, 1) == pytest.approx((50 * math.sqrt(2), 50 * math.sqrt(2)))
    p, r = _made("tee", {"k": 2})
    s = _s(p, r.designs[0], 2.45)[0]
    assert db(s[0, 0]) < -25
    assert abs(db(s[1, 0]) - 10 * np.log10(1 / 3)) < 0.4 and abs(db(s[2, 0]) - 10 * np.log10(2 / 3)) < 0.4


@pytest.mark.parametrize("n", ["2", "4", "8", "16", "32", "64"])
def test_corporate_feed_splits_equally_in_phase(n):
    p, r = _made("corporate", {"n": n})
    circ, d3 = r.designs
    n = int(n)
    assert len(d3.excitations) == n + 1
    assert bool(r.warnings) == (n >= 32) and all("too large" in w for w in r.warnings)
    # one transformer per level of tees, shared by all tees of that level
    levels = int(math.log2(n))
    assert {v.name for v in r.synthesis.variables if v.include} == \
        {f"{a}{i}" for a in ("Wq", "Lq") for i in range(1, levels + 1)}
    s = _s(p, circ, 2.45)[0]
    assert db(s[0, 0]) < -20
    out = s[1:, 0]
    assert np.allclose(np.abs(out), np.abs(out[0]), rtol=1e-6) and np.allclose(out, out[0], rtol=1e-6)
    assert -10 * math.log10(n) - 0.2 * n < db(out[0]) < -10 * math.log10(n)        # the lines lose some dB
    # the outputs in a row at the element spacing, all at the top edge of the board
    board, copper = ST.base.top_view(d3, p)
    top = max(y for _, y in board)
    ends = sorted({round(x, 3) for poly in copper for x, y in poly if abs(y - top) < 1e-6})
    d = 0.7 * 299.792458 / 2.45
    centres = [(a + b) / 2 for a, b in zip(ends[::2], ends[1::2])]
    assert len(centres) == n and np.allclose(np.diff(centres), d, atol=1e-3)


@pytest.mark.parametrize("n,taper,sll", [("4", "Taylor", 25), ("8", "Chebyshev", 30), ("16", "Taylor", 30)])
def test_tapered_corporate_feed_follows_the_taper_in_phase(n, taper, sll):
    from hertzon.model.structures.feeds import amplitudes
    p, r = _made("corporate", {"n": n, "taper": taper, "sll": sll})
    circ, d3 = r.designs
    n = int(n)
    assert not r.warnings
    w = np.array(amplitudes(n, taper, sll))
    assert np.allclose(w, w[::-1]) and w.max() == 1 and w[0] < 0.6                  # symmetric, falls to the edges
    s = _s(p, circ, 2.45)[0]
    out = s[1:, 0]
    assert db(s[0, 0]) < -20
    assert np.allclose(db(out / out[0]), 20 * np.log10(w / w[0]), atol=0.25)
    # the tees sit where both paths are electrically equal: a few degrees left from the junctions
    assert np.abs(np.degrees(np.angle(out / out[0]))).max() < 6
    assert {"X1_1", "E1_1"} <= set(d3.variables)
    # the circuit is a tree whose outputs stay in a row at the element spacing
    board, copper = ST.base.top_view(d3, p)
    top = max(y for _, y in board)
    ends = sorted({round(x, 3) for poly in copper for x, y in poly if abs(y - top) < 1e-6})
    centres = [(a + b) / 2 for a, b in zip(ends[::2], ends[1::2])]
    assert len(centres) == n and np.allclose(np.diff(centres), 0.7 * 299.792458 / 2.45, atol=1e-3)


@pytest.mark.parametrize("n", ["2", "4", "8"])
def test_wilkinson_corporate_feed_isolates_the_outputs(n):
    p, r = _made("corporate", {"n": n, "junction": "Wilkinson"})
    circ, d3 = r.designs
    n = int(n)
    assert not r.warnings and "Wilkinson" in d3.name and len(d3.excitations) == n + 1
    # a resistor per divider, bridging the arm ends where the layout puts them
    assert len([b for b in d3.boundaries if b.name.startswith("R")]) == n - 1
    s = _s(p, circ, 2.45)[0]
    out = s[1:, 0]
    assert db(s[0, 0]) < -30 and (db(np.diag(s)[1:]) < -30).all()
    assert all(db(s[o + 1, o]) < -40 for o in range(1, n))
    assert np.allclose(out, out[0], rtol=1e-6)
    with pytest.raises(ValueError, match="T-junctions"):
        ST.create_structure("corporate", {"junction": "Wilkinson", "taper": "Taylor"})


@pytest.mark.parametrize("values", [{"n": 2}, {"n": 4}, {"n": 8}, {"n": 6, "taper": "Chebyshev", "sll": 20}])
def test_series_feed_taps_in_phase(values):
    from hertzon.model.structures.feeds import amplitudes
    p, r = _made("series", values)
    circ, d3 = r.designs
    n = values["n"]
    assert len(d3.excitations) == n + 1
    s = _s(p, circ, 2.45)[0]
    out = s[1:, 0]
    w = np.array(amplitudes(n, values.get("taper", "Uniform"), values.get("sll", 25)))
    assert db(s[0, 0]) < -20
    # the shares make up for the line loss, the lines between the taps for the junctions: as asked at f0
    assert np.allclose(db(out / out[0]), 20 * np.log10(w / w[0]), atol=0.3)
    assert np.abs(np.degrees(np.angle(out / out[0]))).max() < 1
    # the outputs end in a row at the top, about a guided wavelength apart
    board, copper = ST.base.top_view(d3, p)
    top = max(y for _, y in board)
    ends = sorted({round(x, 3) for poly in copper for x, y in poly if abs(y - top) < 1e-6})
    centres = np.array([(a + b) / 2 for a, b in zip(ends[::2], ends[1::2])])
    lg = float(d3.variables["lgf"].removesuffix("mm"))
    assert len(centres) == n and np.allclose(np.diff(centres), lg, rtol=0.05)


def test_butler_matrix_forms_four_beams():
    from hertzon.model.structures.feeds import BUTLER_INPUT_STEPS
    p, r = _made("butler")
    circ, d3 = r.designs
    assert len(d3.excitations) == 8 and not r.warnings
    s = _s(p, circ, 2.45)[0]
    for i, step in enumerate(BUTLER_INPUT_STEPS):
        out = s[4:, i]
        # matched and isolated inputs, four equal outputs (less the loss of the lines) with a constant phase step
        assert db(s[i, i]) < -25 and (db(np.delete(s[:4, i], i)) < -20).all()
        assert (np.abs(db(out) + 6.02) < 1.2).all() and np.ptp(db(out)) < 0.3
        assert np.allclose(np.degrees(np.angle(out[1:] / out[:-1])), step, atol=2)
    # the layout closes every loop by itself: inputs on the left, outputs in a line on the right
    board, copper = ST.base.top_view(d3, p)
    right = max(x for x, _ in board)
    ends = {round(y, 3) for poly in copper for x, y in poly if abs(x - right) < 1e-6}
    assert len(ends) == 8


def test_stepped_lowpass_prototype():
    from hertzon.model.structures.filters import ripple_return_loss
    assert ripple_return_loss(0.1) == pytest.approx(16.43, abs=0.01)
    p, r = _made("stepped", {"n": 5, "fc": 2.5})
    s = _s(p, r.designs[0], [0.5, 1.5, 5.0])
    assert (db(s[:2, 0, 0]) < -15).all() and db(s[2, 1, 0]) < -20


def test_single_stub_matches_the_load():
    from hertzon.model.structures.matching import single_stub
    for rl, xl in [(25, 15), (100, -40), (50, 30), (10, 0)]:
        d, length = single_stub(50, rl, xl)
        b2 = 2 * math.pi
        zl = complex(rl, xl)
        t = math.tan(b2 * d)
        z = 50 * (zl + 1j * 50 * t) / (50 + 1j * zl * t)        # load seen through the line d
        y = 1 / z + 1j * math.tan(b2 * length) / 50              # plus the open stub
        assert abs(y * 50 - 1) < 1e-6, (rl, xl)
    p, r = _made("stub")
    assert db(_s(p, r.designs[0], 2.45)[0, 0, 0]) < -15


def test_edge_coupled_bandpass_synthesis():
    from hertzon.model.structures.base import Substrate
    from hertzon.model.structures.filters import EdgeCoupledBandpass, coupled_lines
    from hertzon.solver.tlines import coupled_microstrip
    # Pozar example 8.8: N = 3, 0.5 dB, 10 %: J Z0 = 0.3137, 0.1187, 0.1187, 0.3137
    assert np.allclose(EdgeCoupledBandpass.inverters(3, 0.5, 0.1), [0.3137, 0.1187, 0.1187, 0.3137], atol=2e-4)
    sub = Substrate()
    w, s, _ = coupled_lines(sub, 70.0, 37.0, 5.0)
    (ze, _), (zo, _) = coupled_microstrip(5e9, w * 1e-3, s * 1e-3, sub.h * 1e-3, sub.t * 1e-6, sub.er, 0, sub.sigma)
    assert ze == pytest.approx(70, rel=1e-4) and zo == pytest.approx(37, rel=1e-4)
    p, r = _made("edge")
    s = _s(p, r.designs[0], [4.0, 5.0, 6.0])
    assert db(s[1, 0, 0]) < -12 and db(s[0, 1, 0]) < -20 and db(s[2, 1, 0]) < -20


@pytest.mark.parametrize("values,board", [({}, {}), ({"bw": 10}, {}), ({"n": 2, "bw": 4}, {}), ({"n": 5}, {}),
                                          ({"z0": 75}, {}), ({"f0": 2.4, "bw": 10}, {"h": 1.6, "er": 4.4}),
                                          ({"f0": 24}, {"h": 0.127, "er": 2.2, "t": 9})])
def test_edge_coupled_bandpass_starts_with_the_passband_it_is_asked_for(values, board):
    """The synthesis counts the feed lines, the common width and the two velocities of a coupled pair: the circuit
    has the return loss of the prototype (0.1 dB ripple: 16.4 dB) without an optimization."""
    p, r = _made("edge", values, substrate=ST.Substrate(**board))
    f0, bw = values.get("f0", 5.0), values.get("bw", 6.0) / 100
    f = f0 * (1 + bw * np.linspace(-1.5, 1.5, 301))
    s = _s(p, r.designs[0], f)
    inside = np.abs(f / f0 - 1) < 0.4 * bw
    assert db(s[inside, 0, 0]).max() < -15
    band = f[db(s[:, 1, 0]) > db(s[:, 1, 0]).max() - 3]
    assert (band[0] + band[-1]) / 2 == pytest.approx(f0, rel=0.1 * bw)


def test_open_stub_bandstop_blocks_the_band():
    from hertzon.model.structures.filters import chebyshev_edge
    assert chebyshev_edge(3, 0.1, 20) == pytest.approx(2.63, abs=0.01)
    p, r = _made("stubbs")
    assert r.designs[0].optimizations[0].props["Optimizer"] == "Latin Hypercube + Nelder-Mead"
    s = _s(p, r.designs[0], [0.9, 3.0, 5.1])
    assert db(s[1, 1, 0]) < -40 and db(s[0, 1, 0]) > -1 and db(s[2, 1, 0]) > -1


def test_shorted_stub_bandpass_passes_the_band():
    p, r = _made("stubbp")
    s = _s(p, r.designs[0], [1.0, 3.0, 5.0])
    assert db(s[1, 0, 0]) < -12 and db(s[0, 1, 0]) < -10 and db(s[2, 1, 0]) < -10


@pytest.mark.parametrize("key", ["branchline", "tee", "stepped", "stub", "stubbp", "edge", "stubbs", "wilkinson", "coupled",
                                 "corporate", "corporate-taylor",
                                 "corporate-wilkinson", "series", "butler"])
def test_circuit_optimization_meets_the_goals(tmp_path, key):
    from hertzon.solver.optimize import Optimizer
    key, values = {"corporate-taylor": ("corporate", {"n": "8", "taper": "Taylor"}),
                   "corporate-wilkinson": ("corporate", {"junction": "Wilkinson"})}.get(key, (key, {}))
    p, r = _made(key, values, multi_fidelity=False)
    path = tmp_path / "b.hzn"
    p.save(path)
    out = tmp_path / "o"
    out.mkdir()
    Optimizer(str(path), r.main, r.optimization, out).run()
    assert json.loads((out / "best.json").read_text())["cost"] == 0


def test_spec_limits_and_names():
    with pytest.raises(ValueError, match="between"):
        ST.structure("qwt").spec({"n": 7})
    with pytest.raises(ValueError, match="unknown field"):
        ST.structure("qwt").spec({"nope": 1})
    p = Project("t")
    a = ST.create_structure("qwt", project=p)
    p.designs += a.designs
    b = ST.create_structure("qwt", project=p)
    assert {d.name for d in a.designs}.isdisjoint(d.name for d in b.designs)
    assert b.designs[0].optimizations[0].props["FineModel"] == b.designs[1].name


@pytest.fixture()
def server(tmp_path, monkeypatch):
    from hertzon.mcp import tools
    from hertzon.mcp.protocol import Server
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HERTZON_MCP_MODE", "file")
    tools.S.default_path = None
    tools.S.designs.clear()
    return Server("hertzon", "test", tools.INSTRUCTIONS, tools.TOOLS)


def _call(srv, tool, **args):
    res = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                      "params": {"name": tool, "arguments": args}})["result"]
    return res["isError"], "\n".join(c["text"] for c in res["content"] if c["type"] == "text")


def test_mcp_list_and_create(server, tmp_path):
    err, text = _call(server, "list_structures")
    assert not err
    rows = {s["key"]: s for s in json.loads(text)["structures"]}
    assert rows["branchline"]["fields"] and "Conjugate Gradient" in rows["branchline"]["optimization"]
    # every available structure, the designers too, has its fields, what it builds and its optimization
    for r in rows.values():
        if r["status"] == "available":
            assert r["fields"] and r["builds"] and r["optimization"] and r["substrate_default"], r["key"]
    assert rows["patch"]["fields"][0]["key"] == "frequency_ghz" and rows["patch"]["fields"][0]["required"]
    assert "PatchOpt" in rows["patch"]["optimization"] and "HairpinSM" in rows["hairpin"]["optimization"]
    assert "Derivative Trust Region" in rows["ifa"]["optimization"]
    # the keys are in the tool description, so a client sees the IFA without calling list_structures
    desc = {t["name"]: t["description"] for t in
            server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]}
    assert "ifa (Inverted-F (IFA))" in desc["create_structure"] and "hairpin" in desc["create_structure"]
    _call(server, "create_project", path=str(tmp_path / "a.hzn"))
    err, text = _call(server, "create_structure", key="branchline", spec={"f0": 5.8, "c": 3})
    assert not err, text
    out = json.loads(text)
    assert out["circuit"] == "Branchline_5.8GHz_Circuit" and out["design_3d"] == "Branchline_5.8GHz"
    err, text = _call(server, "get_project")
    assert {"Branchline_5.8GHz_Circuit", "Branchline_5.8GHz"} <= set(json.loads(text)["designs"])
    err, text = _call(server, "create_structure", key="dipole", spec={"f0": 2.4})
    assert not err and json.loads(text)["design_3d"] == "Dipole_2.4GHz"
    err, text = _call(server, "create_structure", key="slot")
    assert err and "not available" in text
    assert rows["uwb"]["fields"][0]["choices"][1].startswith("Coplanar")
    err, text = _call(server, "create_structure", key="uwb", spec={"feed": "coplanar"})
    assert not err and json.loads(text)["design_3d"] == "UWBDisc_CPW_3.1-10.6GHz"


def test_wizard_dialog_creates_a_structure(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.design_wizard import DesignWizard, goal_text
    dlg = DesignWizard(None, Project("t"), None, start="qwt")
    assert dlg.next_btn.isEnabled()
    dlg._next()
    assert dlg.stack.currentIndex() == 1 and dlg.table.rowCount() == 7
    dlg.fields["n"].setValue(3)
    dlg.refresh()
    assert dlg.table.rowCount() == 9
    dlg._create(True)
    assert dlg.result is not None and dlg.run == "MultiFidelity1"
    dlg = DesignWizard(None, Project("t"), None, start="slot")
    assert not dlg.next_btn.isEnabled()
    dlg = DesignWizard(None, Project("t"), None, start="uwbrect")
    dlg._next()
    assert dlg.values()["feed"] == 0 and "sweep of the band" in dlg.creates.text()
    dlg.fields["feed"].setCurrentIndex(1)
    dlg.refresh()
    assert dlg.preview.designs[0].name == "UWBRect_CPW_3.1-10.6GHz"
    dlg = DesignWizard(None, Project("t"), None, start="dipole")
    dlg._next()
    assert not dlg.sub_box.isVisibleTo(dlg) and "adaptive" in dlg.creates.text()
    dlg = DesignWizard(None, Project("t"), None, start="patch")
    dlg._next()
    assert dlg.designer == "antenna_patch"
    text = goal_text(ST.structure("branchline").goals(ST.structure("branchline").spec()))
    assert "≤ <code>dB(S(2,1))</code> ≤" in text and "&lt;" not in text
    # goals that differ only in a port number become one line: a 1:64 feed shows 3 lines, not 253 goals
    feed = ST.structure("corporate")
    text = goal_text(feed.goals(feed.spec({"n": "64"})))
    assert text.count("<br>") == 2 and "<code>dB(S(n,1)/S(2,1))</code>" in text and "n = 3…65" in text
    text = goal_text(feed.goals(feed.spec({"n": "8", "junction": "Wilkinson"})))
    assert "<code>dB(S(n,n))</code> ≤ -20" in text and "<code>dB(S(n,n-1))</code>" in text
    butler = ST.structure("butler")
    text = goal_text(butler.goals(butler.spec()))
    assert "<code>ang_deg(S(n,1)/S(n-1,1))</code>" in text and text.count("<br>") == 7
    dlg = DesignWizard(None, Project("t"), None, start="corporate")
    dlg._next()
    dlg.fields["n"].setCurrentIndex(5)
    dlg.refresh()
    assert dlg.goals.text().count("<br>") == 2          # the wizard shows the short form



def test_wizard_dialog_fits_a_small_screen():
    """The phased array element (many fields) on a low screen: the dialog is no taller than the screen, the
    specification scrolls and the buttons stay inside the dialog."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from hertzon.gui.design_wizard import DesignWizard
    dlg = DesignWizard(None, Project("t"), None, start="arraycell")
    dlg._next()
    dlg.show()
    app.processEvents()
    a = app.primaryScreen().availableGeometry()
    assert dlg.height() <= a.height() and dlg.minimumSizeHint().height() < 520
    dlg.resize(dlg.width(), 520)          # 1280 × 680 (1920 × 1080 at 150 %) less the title bar and some
    app.processEvents()
    assert dlg.height() == 520 and dlg.left_scroll.verticalScrollBar().maximum() > 0    # the fields scroll
    bottom = dlg.go_btn.mapTo(dlg, dlg.go_btn.rect().bottomLeft()).y()
    assert dlg.go_btn.isVisible() and bottom <= dlg.height()
    # what will be created: the optimized variables and every port; the stripline layers only with that feed
    assert "4 design variables (2 fixed)" in dlg.creates.text() and "2 lumped ports, 1 Floquet port" in dlg.creates.text()
    assert not dlg.spec_form.isRowVisible(dlg.fields["h1"])
    dlg.fields["feed"].setCurrentIndex(1)
    dlg.refresh()
    assert dlg.spec_form.isRowVisible(dlg.fields["h1"]) and dlg.spec_form.isRowVisible(dlg.fields["h2"])
    dlg.close()


def test_main_window_inserts_the_wizard_designs(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QDialog
    QApplication.instance() or QApplication([])
    from hertzon.gui import design_wizard as DW
    from hertzon.gui.main_window import MainWindow

    def fake_exec(self):
        self.select(ST.structure("branchline"))
        self._next()
        self._create(False)
        return QDialog.Accepted
    monkeypatch.setattr(DW.DesignWizard, "exec", fake_exec)
    w = MainWindow()
    w.design_wizard()
    names = [d.name for d in w.doc.project.designs]
    assert "Branchline_2.45GHz_Circuit" in names and "Branchline_2.45GHz" in names
    assert w.doc.design_name == "Branchline_2.45GHz_Circuit"
    assert any(m.name.startswith("Sub1") for m in w.doc.project.materials)
    w.doc.dirty = False
    w.close()


def test_the_wizard_optimizes_an_ifa_with_mom_then_fem(monkeypatch):
    """The solver choice is on for the inverted-F antenna and adds its planar copy as the first stage; for a wire antenna it
    is off and the tooltip says why."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QDialog
    QApplication.instance() or QApplication([])
    from hertzon.gui import design_wizard as DW
    from hertzon.gui.main_window import MainWindow
    seen = {}

    def fake_exec(self):
        for key in ("dipole", "branchline", "ifa"):
            self.select(ST.structure(key))
            self._next()
            seen[key] = (self.solver.isEnabled(), self.solver.toolTip())
        self.solver.setCurrentText("MoM then FEM")
        self._create(False)
        return QDialog.Accepted
    monkeypatch.setattr(DW.DesignWizard, "exec", fake_exec)
    w = MainWindow()
    w.design_wizard()
    p = w.doc.project
    assert p.design("IFA_2.45GHz").optimizations[0].props["PlanarStage"] == "IFA_2.45GHz_MoM"
    assert p.design("IFA_2.45GHz_MoM").settings["SolutionType"] == "Planar MoM"
    assert [seen[k][0] for k in ("dipole", "branchline", "ifa")] == [False, False, True]
    assert "wire antenna" in seen["dipole"][1] and "optimized on its circuit" in seen["branchline"][1]
    w.doc.dirty = False
    w.close()


def test_the_wizard_reaches_every_designer_and_the_ribbon_has_no_separate_ones():
    """The patch, hairpin filter and hairpin diplexer designers are only reached through the Design Wizard."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QAbstractButton, QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.design_wizard import DesignWizard
    from hertzon.gui.main_window import MainWindow
    designers = {s.designer for s in ST.CATALOG if s.designer}
    assert designers == {"antenna_patch", "filter_hairpin", "filter_diplexer"}
    dlg = DesignWizard(None, Project("t"), None, start="diplexer")
    assert dlg.next_btn.isEnabled()
    dlg._next()
    assert dlg.designer == "filter_diplexer"
    w = MainWindow()
    assert all(callable(getattr(w, d)) for d in designers)
    texts = {b.text().replace("&", "") for b in w.findChildren(QAbstractButton)}
    texts |= {a.text().replace("&", "") for a in w.findChildren(QAction)}
    assert not {"Filter Design", "Antenna Design", "Tapped Hairpin...", "Hairpin Diplexer...",
                "Rectangular Patch..."} & texts
    assert "Design Wizard" in texts
    w.doc.dirty = False
    w.close()


def test_every_card_has_a_well_formed_picture():
    import xml.etree.ElementTree as ET
    from hertzon.model.structures import CATALOG, icon
    for s in CATALOG:
        pic = icon(s)
        assert pic, f"{s.key} has no picture"
        root = ET.fromstring(pic)
        assert root.get("viewBox") == "0 0 120 80"


def test_coupled_line_coupler_corners_join_strip_and_feed_flush():
    """The corners join the coupled strip (W) and the 50 ohm feed (Wf) without a step, the gap stays S."""
    for corner in ("Square", "Mitered"):
        p, r = _made("coupled", {"c": 10, "corner": corner})
        d3 = r.designs[1]
        ev = d3.evaluator(p)

        def box(name, d3=d3, ev=ev):
            pts = [ev.point(q) for q in d3.obj(name).history[0].props["Points"].split(";")]
            xs, ys = [q[0] for q in pts], [q[1] for q in pts]
            return min(xs), max(xs), min(ys), max(ys)

        w, s, wf = (ev.length(d3.variables[k]) for k in ("W", "S", "Wf"))
        for n, sy in ((1, 1), (2, 1), (3, -1), (4, -1)):
            c, f = box(f"C{n}"), box(f"Feed{n}")
            assert c[:2] == pytest.approx(f[:2], abs=1e-12) and c[1] - c[0] == pytest.approx(wf)
            assert sorted((sy * c[2], sy * c[3])) == pytest.approx([s / 2, s / 2 + w])


@pytest.mark.parametrize("values", [{"arr": "Through"}, {"arr": "Ports left"}, {"n": "3", "c": 20},
                                    {"n": "5", "c": 20, "arr": "Ports left", "corner": "Square"}])
def test_coupled_line_coupler_variants(values):
    p, r = _made("coupled", values)
    circ, d3 = r.designs
    assert len(d3.excitations) == 4 and len(circ.optimizations[0].variables) >= 5
    s = _s(p, circ, [2.0, 2.45, 2.9])
    c = values.get("c", 15)
    assert np.all(abs(db(s[:, 2, 0]) + c) < 0.6) and np.all(db(s[:, 0, 0]) < -25)
    board, copper = ST.base.top_view(d3, p)
    assert board and len(copper) >= 6


def test_multi_section_coupler_is_flatter():
    from hertzon.model.structures.couplers import section_couplings
    assert section_couplings(0.1, 3) == pytest.approx([0.0125, 0.125])     # Pozar example 7.8
    f = [1.4, 2.45, 3.5]
    p1, r1 = _made("coupled", {"c": 20})
    p3, r3 = _made("coupled", {"c": 20, "n": "3"})
    one, three = db(_s(p1, r1.designs[0], f)[:, 2, 0]), db(_s(p3, r3.designs[0], f)[:, 2, 0])
    assert np.ptp(three) < 0.5 * np.ptp(one)


def test_corner_of_two_widths():
    from hertzon.solver import tlines as TL
    a = TL.corner_y(2e9, 1e-3, 0.5e-3, 3.66)
    assert np.allclose(a, TL.corner_y(2e9, 1e-3, 0.5e-3, 3.66, w2=1e-3))
    b = TL.corner_y(2e9, 1e-3, 0.5e-3, 3.66, w2=1.2e-3)
    assert not np.allclose(a, b) and np.allclose(b[::-1, ::-1], TL.corner_y(2e9, 1.2e-3, 0.5e-3, 3.66, w2=1e-3))
