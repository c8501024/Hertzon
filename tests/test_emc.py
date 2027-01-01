"""The EMC test without the window: names of the limit lines, what the analysis needs, the words for the test and its result."""
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hertzon.model import emc, emission_sweep as ES, schema  # noqa: E402
from hertzon.model.design import Project, Setup  # noqa: E402
from hertzon.solver.emission import Site  # noqa: E402


@pytest.mark.parametrize("text, limit", [
    ("EN 55032 Class B", "EN 55032 Class B"), ("cispr 32 class a", "EN 55032 Class A"), ("EN55032 B", "EN 55032 Class B"),
    ("EN 61000-6-4", "EN IEC 61000-6-4"), ("IEC 61000-6-3:2020", "EN IEC 61000-6-3"), ("61000 residential", "EN IEC 61000-6-3"),
    ("EN IEC 61000-6-4 (industrial)", "EN IEC 61000-6-4"), ("CISPR 11 industrial", "EN 55011 Group 1 Class A"),
    ("EN 55011 group 1 class B", "EN 55011 Group 1 Class B"), ("FCC part 15 b", "FCC Part 15 Class B"), ("fcc class A", "FCC Part 15 Class A"),
    ("none", "None"), ("custom", "Custom")])
def test_a_limit_line_in_other_words(text, limit):
    assert schema.find_limit(text) == limit


@pytest.mark.parametrize("text, says", [
    ("CISPR 25", "not included"), ("EN 55011 group 2 class A", "not included"), ("EN 55014-1", "not included"),
    ("EN 55032", r"EN 55032 Class A \(commercial, industrial\); EN 55032 Class B \(residential\)"),
    ("industrial", "Which limit line"), ("something", "Which limit line"), ("EN 61000-6-4 residential", "contradicts itself")])
def test_an_unclear_limit_line_is_asked_for(text, says):
    with pytest.raises(ValueError, match=says):
        schema.find_limit(text)


def test_every_standard_says_where_it_applies():
    assert set(schema.LIMIT_USE) == set(schema.LIMITS) - {"None", "Custom"} and set(emc.STANDARDS) == set(schema.LIMITS) - {"Custom"}
    assert all(f"({use})" in emc.STANDARDS[k] for k, use in schema.LIMIT_USE.items())
    assert schema.limit_name("EN IEC 61000-6-4") == "EN IEC 61000-6-4 (industrial)" and schema.limit_name("None") == "None"


def _design(solution="Planar MoM"):
    p = Project.load(str(ROOT / "examples" / "HalfBridge_Emission.hzn"))
    d = p.designs[0]
    d.settings["SolutionType"] = solution
    d.setups[:] = []
    return p, d, d.evaluator(p)


def test_the_analysis_an_emission_needs():
    p, d, ev = _design()
    assert "no solution setup" in ES.missing(d, ev) and ES.solution(d, ev) == ""
    st, sw = ES.prepare(p, d)
    assert (st.name, sw.name) == ("EMC", "EMC") and ES.missing(d, ev) == "" and ES.solution(d, ev) == "EMC : EMC"
    assert st.props["MeshLevel"] == "Coarse" and st.props["ViaSpacing"] == ""
    # a board without an edge has no emission, also with a sweep that suits
    st.props["Board"] = "Infinite"
    assert "without an edge" in ES.missing(d, ev) and ES.setup(d, ev) is None
    # the setup for S-parameters stays as it is
    st.sweeps.clear()
    st.props.update(Board="As drawn", MeshLevel="Fast")
    assert "far fields" in ES.missing(d, ev)
    again, _ = ES.prepare(p, d)
    assert again.name == "EMC1" and st.props["MeshLevel"] == "Fast" and not st.sweeps
    # many vias are thinned out
    for k in range(ES.VIAS[0] + 1):
        d.add_object("CreateCylinder", f"Via{k}", material="copper", Position=f"{k}mm,0,0", Radius="0.1mm", Height="1mm")
    assert ES.prepare(p, d)[0].props["ViaSpacing"] == ES.VIAS[1]


def test_a_fem_design_keeps_its_setup():
    p, d, ev = _design("Modal")
    d.setups.append(Setup("Setup1"))
    assert "Setup1" in ES.what(d)
    st, sw = ES.prepare(p, d)
    assert st is d.setups[0] and len(d.setups) == 1 and sw.props["SweepType"] == "Fast" and ES.missing(d, ev) == ""


def test_the_test_in_words():
    _, _, ev = _design()
    props = {x.name: x.default for x in schema.EMISSION}
    text = emc.site_text(props, Site(props, ev))
    assert text == "Antenna 10 m away, 1 to 4 m high, board 0.8 m above a metal floor, +Z axis of the model up, +X side to the antenna at 0 deg, one full turn"
    props.update(Distance="3m", AngleStep="90deg", AngleStart="45deg", ScanStop="3m", HeightStep="1m", Up="-X", Front="-Z")
    text = emc.site_text(props, Site(props, ev))
    assert "3 m away, 1 to 3 m high in steps of 1 m" in text and "-X axis of the model up, -Z side" in text and "4 angles (45, 135, 225, 315 deg)" in text
    props.update(Site="Free space", AngleStep="360deg")
    assert "in free space, no floor" in (text := emc.site_text(props, Site(props, ev))) and text.endswith("one angle (45 deg)")
    assert emc.limit_text({"Limit": "EN 55032 Class B"}, 10) == "30 dBµV/m to 230 MHz, 37 dBµV/m to 1 GHz, 39.5 dBµV/m to 3 GHz, 43.5 dBµV/m to 6 GHz"
    assert emc.limit_text({"Limit": "EN 55011 Group 1 Class B", "Site": "Free space"}, 3) == "42 falling to 35 dBµV/m at 230 MHz, 42 dBµV/m to 1 GHz"
    own = lambda points: emc.limit_text({"Limit": "Custom", "LimitPoints": points}, 3)  # noqa: E731
    assert own("30 40; 230 40; 230 47; 1000 47") == "40 dBµV/m to 230 MHz, 47 dBµV/m to 1 GHz"
    assert own("100 40; 200 40; 300 40; 400 50") == "from 100 MHz: 40 dBµV/m to 300 MHz, 40 rising to 50 dBµV/m at 400 MHz"
    assert own("; ".join(f"{30 + 10 * i} {40 + i}" for i in range(30))).endswith("48 dBµV/m at 110 MHz, ...")       # not all 29 of them
    assert emc.limit_text({"Limit": "None"}, 3) == "none"
    assert emc.setup_name({"Limit": "FCC Part 15 Class B", "Distance": "3m"}, {"FCC_Part_15_Class_B_3m"}) == "FCC_Part_15_Class_B_3m_2"


def _result(level, every):
    f = np.array([50e6, 150e6, 400e6])
    lim = np.array([30.0, 30.0, 37.0])
    return {"freq": f, "Margin": lim - level, "MarginAllAngles": lim - every, "Limit": lim, "Ringing": np.zeros(3), "ringing": 0.0, "quiet": []}


def test_the_verdict():
    say = lambda a, b=None: emc.verdict(_result(np.array(a, float), np.array(b or a, float)))  # noqa: E731
    assert say([0, 10, 5]) == "Below the limit: 20.0 dB margin, closest at 150 MHz"
    assert "4.0 dB margin, closest at 150 MHz. That is less than the uncertainty of a measurement (6.3 dB)" in say([0, 26, 5])
    assert say([31, 33, 5]) == "Over the limit: by 3.0 dB at 150 MHz. Above the line: 50 MHz and 150 MHz"
    assert say([0, 33, 5]) == "Over the limit: by 3.0 dB at 150 MHz"
    f = np.arange(30, 1001.0)
    over = lambda *bands: emc.over_limit({"freq": 1e6 * f, "Margin": np.where(np.any([(f >= a) & (f <= b) for a, b in bands], 0), -1.0, 9.0)})  # noqa: E731
    assert over((148, 152), (153, 155), (287, 287)) == "148 to 155 MHz and 287 MHz" and over((1, 2)) == ""       # 152 and 153: no gap
    assert over(*((x, x) for x in range(100, 800, 100))) == "100 MHz, 200 MHz, 300 MHz, 400 MHz, 500 MHz and 2 more places"
    assert say([0, 10, 5], [0, 10, 25]).endswith("Other directions than those measured: 12.0 dB margin at 400 MHz")
    assert say([0, 10, 5], [0, 10, 40]).endswith("Other directions than those measured are over the limit, by 3.0 dB at 400 MHz")
    r = _result(np.zeros(3), np.zeros(3))
    r["Margin"] = r["MarginAllAngles"] = np.full(3, np.nan)
    assert emc.verdict(r) == "No limit line to compare with"


def test_the_verdict_says_where_sharp_corners_decide():
    """Close to the limit at a frequency at which the corners of the entered edges count: that level is an upper bound."""
    r = {**_result(np.array([0.0, 24, 5]), np.array([0.0, 24, 5])), "sharp": 127e6}
    assert emc.verdict(r).endswith("The edges are entered with sharp corners, so the level at 150 MHz is an upper bound. Those of real edges are round: a "
                                   "corner time, or a waveform from an oscilloscope, shows how much lower it is")
    for other in ({"sharp": None}, {"sharp": 180e6}, {"Margin": r["Margin"] + 5}, {"Margin": np.full(3, np.nan)}):
        assert emc.corner_text({**r, **other}) == ""


def test_the_verdict_names_the_ringing_that_would_be_too_much():
    r = {**_result(np.array([10.0, 24, 5]), np.array([10.0, 24, 5])), "Ringing": np.array([10.0, 10, 10]), "ringing": 10.0}
    assert emc.verdict(r) == ("Below the limit: 6.0 dB margin, closest at 150 MHz. That is less than the uncertainty of a measurement (6.3 dB). No ringing is "
                              "entered. It can add about 10 dB around its frequency: over the limit if it rings at 150 MHz")
    r.update(Margin=r["Margin"] + 10, quiet=["Q1", "Q2"])
    assert emc.verdict(r).endswith("No ringing is entered for Q1, Q2. It can add about 10 dB around its frequency: even then the board stays 6.0 dB below the limit")
    assert emc.ringing_text({**r, "Margin": np.full(3, np.nan)}).endswith("around its frequency")
    assert emc.ringing_text({**r, "ringing": 0.0}) == ""
    # several half bridges in turn make a comb of peaks: places within the width of a ringing are one
    f = np.arange(30, 1001.0)
    comb = np.where((f < 200) & (f % 4 == 0), 5.0, 20.0)
    r = {**r, "freq": 1e6 * f, "Margin": np.where(abs(f - 280) < 3, 5.0, comb), "Ringing": np.full(len(f), 10.0)}
    assert emc.ringing_text(r).endswith("over the limit if it rings at 32 to 196 MHz and 278 to 282 MHz")
