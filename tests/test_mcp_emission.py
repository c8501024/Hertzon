"""MCP: signals of the ports, emission setup, emission report and the emission result."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_mcp_sources import _call, server  # noqa: E402, F401

from hertzon.mcp import tools  # noqa: E402
from hertzon.model.design import Project  # noqa: E402


@pytest.fixture
def board(tmp_path):
    p = Project.load(str(ROOT / "examples" / "HalfBridge_Emission.hzn"))
    p.designs = p.designs[:1]
    d = p.designs[0]
    d.settings.pop("Signals")
    d.emissions, d.reports = [], []
    d.setups[0].sweeps = []
    path = str(tmp_path / "board.hzn")
    p.save(path)
    return path


def test_signals_setup_and_report(server, board, tmp_path):  # noqa: F811
    out = _call(server, "set_signals", project=board)
    assert out["ports"] == {k: {"Drive": "Open"} for k in ("C_link", "High_side", "Low_side")} and "problem" in out
    out = _call(server, "set_signals", project=board, frequency="100kHz", ports={
        "C_link": {"Drive": "Passive", "C": "1uF"}, "2": {"Drive": "Current", "Low": "0A", "High": "20A"},
        "Low_side": {"Drive": "voltage", "DutyCycle": 40}})
    assert "problem" not in out and out["period_s"] == pytest.approx(1e-5)
    assert out["ports"]["C_link"] == {"Drive": "Passive", "C": "1uF"} and out["ports"]["Low_side"]["DutyCycle"] == "40"
    for ring, stored in ((0, "0"), (None, "")):                 # there is none; nobody knows it (a light red area in the reports)
        out = _call(server, "set_signals", project=board, ports={"Low_side": {"RingAmplitude": ring}})
        assert out["ports"]["Low_side"]["RingAmplitude"] == stored
    assert "No port 'Gate'" in _call(server, "set_signals", True, project=board, ports={"Gate": {}})
    # a measured waveform; only the columns in use are stored
    (tmp_path / "sw.csv").write_text("Time (us),V(sw),V(g)\n" + "".join(
        f"{t / 10},{48 if t % 100 < 40 else 0},{t % 3}\n" for t in range(301)))
    out = _call(server, "set_signals", project=board, files=["sw.csv"],
                ports={"Low_side": {"Waveform": "Data", "Column": "sw.csv : V(sw)"}})
    assert out["waveform_columns"] == ["sw.csv : V(sw)"] and out["not_stored"]["columns"] == ["sw.csv : V(g)"]
    assert "Column is one of" in _call(server, "set_signals", True, project=board, ports={"Low_side": {"Column": "sw.csv : V(g)"}})

    assert "set_emission_setup" in _call(server, "set_report", True, project=board, kind="Emission")
    assert "Limit points" in _call(server, "set_emission_setup", True, project=board, props={"Limit": "Custom", "LimitPoints": "x"})
    out = _call(server, "set_emission_setup", project=board, props={"Distance": "3m", "Limit": "EN 55032 Class A"})
    assert out["name"] == "Emission1" and out["added_sweep"]["name"] == "EMC" and out["limit"] == "EN 55032 Class A (commercial, industrial)"
    assert out["added_setup"]["name"] == "EMC" and out["added_setup"]["props"]["Board"] == "As drawn"
    assert "added_sweep" not in _call(server, "set_emission_setup", project=board, props={"TableHeight": "1m"})
    r = _call(server, "set_report", project=board, kind="Emission")
    assert r["traces"] == ["EmissionHorizontal", "EmissionVertical", "Limit"] and r["props"]["emission"] == "Emission1"
    r = _call(server, "set_report", project=board, kind="Emission All Angles")
    assert r["kind"] == "Emission" and r["traces"] == ["EmissionAllAngles", "Emission", "Limit"]
    r = _call(server, "set_report", project=board, kind="Emission Angle", props={"freq": "148MHz", "height": "2m"})
    assert r["props"]["freq"] == "148MHz" and "EmissionAllAngles" in r["traces"]

    d = Project.load(board).designs[0]
    assert d.emissions[0].props["Distance"] == "3m" and d.emissions[0].props["TableHeight"] == "1m"
    # the overview lists the setup, not the points of the waveform
    out = _call(server, "get_project", project=board)
    assert out["emission_setups"][0]["name"] == "Emission1" and len(json.dumps(out["settings"])) < 3000
    assert len(json.dumps(_call(server, "set_design", project=board, variables={"spare": "1mm"})["settings"])) < 3000
    assert "far fields" in _call(server, "get_results", True, project=board, kind="emission")
    r = _call(server, "set_report", project=board, kind="Emission Pattern")
    assert r["traces"][0] == "Emission" and r["traces"][-1] == "Limit"
    assert _call(server, "set_report", project=board, kind="Emission by Source")["kind"] == "Emission"
    out = _call(server, "set_field_plot", project=board, quantity="EmissionPattern", attributes={"freq": "148MHz", "scale": 1})
    assert out["props"]["emission"] == "Emission1" and out["props"]["scale"] == "1"
    assert "height" in _call(server, "set_field_plot", True, project=board, quantity="NearMagneticField", attributes={"height": "-1mm"})
    assert _call(server, "delete", project=board, names=["Emission1"])["deleted"] == ["Emission1"]
    assert _call(server, "set_signals", project=board, reset=True)["problem"]


def _scope_file(path, noise=0.0):
    """48 V at 100 kHz, 40 % on, edges of 20 and 30 ns, a point every 2 ns."""
    import numpy as np
    t = np.arange(12500) * 2e-9
    x = (t / 1e-5) % 1 * 1e-5
    v = 48 * np.interp(x, [0, 1e-6, 1.02e-6, 4.995e-6, 5.025e-6, 1e-5], [0, 0, 1, 1, 0, 0]) + noise * np.random.default_rng(1).normal(size=len(t))
    path.write_text("Time (s),CH1 (V),CH2 (A)\n" + "".join(f"{a:.9e},{b:.4f},{b / 4:.4f}\n" for a, b in zip(t, v)))


def test_emc_test_from_nothing_to_the_next_step(server, board, tmp_path):  # noqa: F811
    text = _call(server, "emc_test", True, project=board)
    assert "Which standard" in text and "EN IEC 61000-6-4 (industrial)" in text and "Ask the user" in text
    assert "not included" in _call(server, "emc_test", True, project=board, standard="CISPR 25")
    assert "Class" in _call(server, "emc_test", True, project=board, standard="EN 55032")
    assert not Project.load(board).designs[0].emissions         # nothing half made
    out = _call(server, "emc_test", project=board, standard="EN 61000-6-4", distance=3)
    assert out["emission_setup"] == "EN_IEC_61000_6_4_3m" and "(industrial)" in out["standard"]
    assert out["limit_line"].startswith("50.5 dBµV/m to 230 MHz, 57.5 dBµV/m to 1 GHz") and "one full turn" in out["test"]
    assert len(out["reports"]) == 5 and out["added_setup"]["props"]["MeshLevel"] == "Coarse"
    assert "verdict" not in out and "200 MHz" in out["not_included"]
    assert out["next"][0].startswith("set_signals") and "High_side" in out["next"][0] and 'run_simulation(setup="EMC")' in out["next"][1]
    d = Project.load(board).designs[0]
    assert {r.solution for r in d.reports} == {"EMC : EMC"}
    assert {r.props["emission"] for r in d.reports} == {out["emission_setup"]} and [s.name for s in d.setups] == ["Setup1", "EMC"]
    # the same test again changes nothing; another number of angles is a test next to it
    same = _call(server, "emc_test", project=board, standard="EN IEC 61000-6-4", distance="3")
    assert same["emission_setup"] == out["emission_setup"] and same["reports"] == out["reports"] and "added_sweep" not in same
    lab = _call(server, "emc_test", project=board, angles=4, antenna_heights=[1, 2, 3], first_angle=45, reports=False)
    assert lab["emission_setup"] == "EN_IEC_61000_6_4_3m_2" and lab["reports"] == []
    assert "4 angles (45, 135, 225, 315 deg)" in lab["test"] and "1 to 3 m high in steps of 1 m" in lab["test"]
    # without arguments it is the test of the last call, not the last one of the list
    for more in ({"standard": "EN 61000-6-4", "distance": 3}, {}):
        assert _call(server, "emc_test", project=board, **more)["emission_setup"] == out["emission_setup"]
    # a standard is measured as it says again, not with the few angles of the last test
    fcc = _call(server, "emc_test", project=board, standard="FCC A", reports=False)
    assert "3 m away, 1 to 4 m high, board" in fcc["test"] and "one full turn" in fcc["test"]
    assert "limit_note" not in fcc and "metal floor only" in _call(server, "emc_test", project=board, name=fcc["emission_setup"], metal_floor=False)["limit_note"]
    assert _call(server, "delete", project=board, names=[fcc["emission_setup"]])["deleted"]
    changed = _call(server, "emc_test", project=board, name=lab["emission_setup"], up="-x", front="z", angles="full", metal_floor=False)
    assert "-X axis of the model up, +Z side to the antenna" in changed["test"] and "free space" in changed["test"]
    assert changed["limit_line"].startswith("52 falling to 45 dBµV/m at 230 MHz, 52 dBµV/m to 1 GHz") and "limit_note" not in changed
    assert len(Project.load(board).designs[0].emissions) == 2
    for wrong in ({"angles": "many"}, {"antenna_heights": [1, 2, 4]}, {"distance": "0m"}, {"up": "W"}, {"front": "W"}, {"front": "-X"}, {"limit_points": "x"}):
        assert _call(server, "emc_test", True, project=board, **wrong)
    assert len(Project.load(board).designs[0].emissions) == 2
    own = _call(server, "emc_test", project=board, limit_points="30 40; 230 40; 230 47; 1000 47", distance=3)
    assert own["standard"] == "Custom" and own["limit_line"] == "40 dBµV/m to 230 MHz, 47 dBµV/m to 1 GHz"


def test_waveform_file_to_signals(server, board, tmp_path):  # noqa: F811
    _scope_file(tmp_path / "scope.csv", noise=0.2)
    assert "No such file" in _call(server, "read_waveform", True, project=board, file="missing.csv")
    out = _call(server, "read_waveform", project=board, file="scope.csv")
    v, i = out["columns"]["CH1 (V)"], out["columns"]["CH2 (A)"]
    assert v["frequency_kHz"] == pytest.approx(100, abs=0.1) and "upper bound" in v["above_that"] and 30 < v["good_up_to_MHz"] < 200
    assert v["trapezoid"]["Drive"] == "Voltage" and i["trapezoid"]["Drive"] == "Current" and "duty cycle 40 %" in v["looks_like"]
    assert out["next"].startswith("Ask for the bandwidth of the oscilloscope") and "Bandwidth" not in v["waveform"]
    out = _call(server, "set_signals", project=board, frequency="100kHz", ports={"Low_side": v["trapezoid"], "High_side": i["trapezoid"]})
    low = out["ports"]["Low_side"]
    assert low["High"].endswith("V") and float(low["High"][:-1]) == pytest.approx(48, abs=0.1)
    assert not any("noise" in x for x in out["notes"]) and any(x.startswith("No port holds a capacitor") for x in out["notes"])
    assert float(low["RiseTime"][:-2]) == pytest.approx(20, abs=1.5) and float(low["FallTime"][:-2]) == pytest.approx(30, abs=1.5)
    # the waveform itself: set_signals says from which frequency on its edges count, and that the bandwidth of the oscilloscope is not known
    out = _call(server, "set_signals", project=board, files=["scope.csv"], ports={"Low_side": v["waveform"]})
    assert any("noise" in x and "Enter the bandwidth" in x for x in out["notes"]) and "Spectrum" not in out["ports"]["Low_side"]
    assert "0.5 MHz is too low" in _call(server, "read_waveform", True, project=board, file="scope.csv", bandwidth="500kHz")
    told = _call(server, "read_waveform", project=board, file="scope.csv", bandwidth="500MHz")
    assert told["next"].startswith("set_signals") and told["columns"]["CH1 (V)"]["waveform"] == {**v["waveform"], "Bandwidth": "500MHz"}
    out = _call(server, "set_signals", project=board, ports={"Low_side": told["columns"]["CH1 (V)"]["waveform"]})
    assert out["ports"]["Low_side"]["Bandwidth"] == "500MHz" and not any("Enter the bandwidth" in x for x in out["notes"])
    # without a project the file is read as well
    tools.S.default_path = None
    assert _call(server, "read_waveform", file=str(tmp_path / "scope.csv"), unit="A")["columns"]["CH1 (V)"]["unit"] == "A"


def test_emission_result(server, tmp_path):  # noqa: F811
    """The example solved with the planar solver: the peaks the report shows."""
    import subprocess
    p = Project.load(str(ROOT / "examples" / "HalfBridge_Emission.hzn"))
    p.designs = p.designs[:1]
    path = str(tmp_path / "board.hzn")
    p.save(path)
    from hertzon.solver.results import results_dir
    subprocess.run([sys.executable, "-m", "hertzon.solver.run", path, p.designs[0].name, "Setup1",
                    str(results_dir(path, p.designs[0].name, "Setup1"))], check=True, cwd=ROOT, timeout=600)
    out = _call(server, "get_results", project=path, kind="emission", emission_setup="Emission_10m")
    top = out["peaks"][0]
    assert top["polarization"] == "vertical" and top["freq_MHz"] == pytest.approx(151.4, abs=3)
    assert top["margin_dB"] == pytest.approx(14.5, abs=1) and "no proof" in out["meaning"]
    assert sum(top["sources_percent"].values()) == pytest.approx(100, abs=1) and top["sources_percent"]["High_side"] > 60
    assert all(v == round(v, 1) for v in (top["margin_dB"], top["level_dBuV_per_m"], *top["sources_percent"].values()))
    assert out["verdict"].startswith("Below the limit: 1") and "Other directions" in out["verdict"]
    # emc_test: the test of the project, then another standard on the same solution
    test = _call(server, "emc_test", project=path)
    assert test["emission_setup"] == p.designs[0].emissions[-1].name and "added_sweep" not in test and test["verdict"]
    near = _call(server, "emc_test", project=path, standard="FCC B", distance=3, reports=False)
    assert near["solution"] == "Setup1 : Sweep" and "FCC" in near["standard"] and len(near["peaks"]) > 2
    assert near["next"][0].startswith("Tell the user") and len(near["next"]) == 1
    # a change of the board: the result is of the old one
    q = Project.load(path)
    q.designs[0].variables = {**q.designs[0].variables, "unused": "1mm"}
    q.designs[0].setups[0].props["Frequency"] = "900MHz"
    q.save(path)
    old = _call(server, "emc_test", project=path)
    assert "design changed" in old["next"][0] and len(old["next"]) == 1 and old["verdict"].startswith("OUTDATED")
    top = out["peaks_all_angles"][0]                 # straight up, where no antenna of a test site is
    assert top["elevation_deg"] == 90 and top["freq_MHz"] == pytest.approx(999, abs=10)
    assert top["margin_dB"] == pytest.approx(11.2, abs=1)


def test_sources_say_that_signals_are_used(server, board):  # noqa: F811
    assert "signals" not in _call(server, "set_sources", project=board)
    _call(server, "set_signals", project=board, ports={"Low_side": {"Drive": "Voltage"}}, use_for_field_plots=True)
    assert "set_signals" in _call(server, "set_sources", project=board)["signals"]
