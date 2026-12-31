"""MCP: signals of the ports, emission setup, emission report and the emission result."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_mcp_sources import _call, server  # noqa: E402, F401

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
    assert out["name"] == "Emission1" and out["added_sweep"]["name"] == "EMC"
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
    assert "far fields" in _call(server, "get_results", True, project=board, kind="emission")
    r = _call(server, "set_report", project=board, kind="Emission Pattern")
    assert r["traces"][0] == "Emission" and r["traces"][-1] == "Limit"
    assert _call(server, "set_report", project=board, kind="Emission by Source")["kind"] == "Emission"
    out = _call(server, "set_field_plot", project=board, quantity="EmissionPattern", attributes={"freq": "148MHz", "scale": 1})
    assert out["props"]["emission"] == "Emission1" and out["props"]["scale"] == "1"
    assert "height" in _call(server, "set_field_plot", True, project=board, quantity="NearMagneticField", attributes={"height": "-1mm"})
    assert _call(server, "delete", project=board, names=["Emission1"])["deleted"] == ["Emission1"]
    assert _call(server, "set_signals", project=board, reset=True)["problem"]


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
    assert top["polarization"] == "vertical" and top["freq_MHz"] == pytest.approx(147.6, abs=3)
    assert top["margin_dB"] == pytest.approx(15.1, abs=1) and "no proof" in out["meaning"]
    assert sum(top["sources_percent"].values()) == pytest.approx(100, abs=1) and top["sources_percent"]["High_side"] > 60
    top = out["peaks_all_angles"][0]                 # straight up, where no antenna of a test site is
    assert top["elevation_deg"] == 90 and top["freq_MHz"] == pytest.approx(953.6, abs=10)
    assert top["margin_dB"] == pytest.approx(12.9, abs=1)


def test_sources_say_that_signals_are_used(server, board):  # noqa: F811
    assert "signals" not in _call(server, "set_sources", project=board)
    _call(server, "set_signals", project=board, ports={"Low_side": {"Drive": "Voltage"}}, use_for_field_plots=True)
    assert "set_signals" in _call(server, "set_sources", project=board)["signals"]
