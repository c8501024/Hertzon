"""MCP tool line_calc (#809): Tools > Transmission Line Calculator without the window."""
import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hertzon.mcp import tools  # noqa: E402
from hertzon.mcp.protocol import Server  # noqa: E402
from hertzon.model import line_calc as LC  # noqa: E402


@pytest.fixture()
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HERTZON_MCP_MODE", "file")
    return Server("hertzon", "test", tools.INSTRUCTIONS, tools.TOOLS)


def raw(srv, **args):
    return srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": "line_calc", "arguments": args}})["result"]


def call(srv, **args):
    res = raw(srv, **args)
    assert not res.get("isError"), res["content"][0]["text"]
    return json.loads(res["content"][0]["text"])


def test_listed_read_only(server):
    lst = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    t = next(t for t in lst if t["name"] == "line_calc")
    assert set(t["inputSchema"]["properties"]["kind"]["enum"]) == set(LC.TYPES)


def test_same_values_as_the_dialog_model(server):
    out = call(server, kind="Microstrip", values={"W": "1.1mm", "H": 0.508}, frequency="2.45GHz", length=20)
    v = {"W": 1.1e-3, "H": 0.508e-3, "T": 35e-6, "Er": 3.66, "TanD": 0.0037, "Cond": 5.8e7}
    r = LC.analyze("Microstrip", v, 2.45e9, 20e-3)
    assert out["results"]["Z0"]["value"] == pytest.approx(r.values["Z0"])
    assert out["results"]["phase"]["value"] == pytest.approx(r.values["phase"])
    assert out["results"]["loss_db"]["value"] == pytest.approx(r.values["alpha"] * LC.NP_TO_DB * 20e-3)
    assert out["warnings"] == r.warnings


@pytest.mark.parametrize("kind,target", [("Microstrip", {"Z0": 50}), ("Stripline", {"Z0": 50}),
                                         ("Grounded coplanar waveguide", {"Z0": 50}),
                                         ("Coaxial line", {"Z0": 75})])
def test_synthesis_hits_the_target(server, kind, target):
    out = call(server, kind=kind, frequency=5, target=target)
    assert len(out["synthesized"]) == 1
    assert out["results"]["Z0"]["value"] == pytest.approx(next(iter(target.values())), rel=1e-5)


def test_coupled_and_cutoff_and_quarter_wave(server):
    out = call(server, kind="Coupled microstrip", frequency=5, target={"Z0e": 70, "Z0o": 36})
    assert set(out["synthesized"]) == {"W", "S"}
    assert out["results"]["Z0e"]["value"] == pytest.approx(70, rel=1e-4)
    assert out["results"]["Z0o"]["value"] == pytest.approx(36, rel=1e-4)
    out = call(server, kind="SIW", frequency=10, target={"fc": "6GHz"})
    assert out["results"]["fc"]["value"] == pytest.approx(6e9, rel=1e-6)
    out = call(server, kind="Microstrip", frequency=2.45, degrees=90)
    ln = float(out["length_for_degrees"]["length"].split()[0]) * 1e-3
    assert math.degrees(out["results"]["beta"]["value"] * ln) == pytest.approx(90, rel=1e-4)


def test_surface_roughness(server):
    args = {"kind": "Grounded coplanar waveguide", "frequency": 10}
    smooth = call(server, **args)
    rough = call(server, values={"Rq": "1.8um"}, **args)
    assert smooth["values"]["Rq"] == "0 mm" and rough["values"]["Rq"] == "0.0018 mm"
    assert rough["results"]["k_rough"]["value"] == pytest.approx(1.939, abs=1e-3)
    assert rough["results"]["loss_db_per_m"]["value"] > smooth["results"]["loss_db_per_m"]["value"]
    assert rough["results"]["Z0"] == smooth["results"]["Z0"]


def test_errors_are_readable(server):
    for args, text in [({"kind": "Microstrip", "values": {"X": 1}}, "has no value X"),
                       ({"kind": "Nope"}, "unknown line type"),
                       ({"kind": "Microstrip", "target": {"fc": 1}}, "target is one of Z0"),
                       ({"kind": "Microstrip", "values": {"W": -1}}, "must be positive"),
                       ({"kind": "Microstrip", "values": {"Rq": -1}}, "must not be negative"),
                       ({"kind": "Microstrip", "target": {"Z0": 2000}}, "no dimension found")]:
        res = raw(server, **args)
        assert res.get("isError") and text in res["content"][0]["text"]


def test_simulation_with_a_solder_mask(server, monkeypatch):
    calls = []

    def simulate(kind, v, f, mask=None, python=None, stop=None):
        calls.append(mask)
        return tuple((0.9 * z, g) for z, g in LC.formulas(kind, v, f))
    monkeypatch.setattr(LC, "simulate", simulate)
    out = call(server, kind="Coupled microstrip", frequency=5, length=10)
    assert "simulated" not in out and not calls
    out = call(server, kind="Coupled microstrip", frequency=5, length=10, simulate=True)
    sim = out["simulated"]["results"]
    assert calls == [None] and "solder mask" not in out["simulated"]["model"]
    for k in ("Z0e", "Z0o"):
        assert sim[k]["value"] == pytest.approx(0.9 * out["results"][k]["value"])
    assert sim["loss_db"]["value"] == pytest.approx(out["results"]["loss_db"]["value"])
    # a solder mask is a simulation, with the values of a usual one where none are given
    out = call(server, kind="Microstrip", solder_mask={"thickness": "20um", "er": 4})
    assert calls[1] == pytest.approx({"Tm": 20e-6, "ErM": 4, "TanDM": 0.025})
    assert "20 um solder mask" in out["simulated"]["model"]
    for args, text in [({"kind": "Stripline", "solder_mask": {"thickness": "20um"}}, "has no solder mask"),
                       ({"kind": "Microstrip", "solder_mask": {"er": 0.5, "thickness": 0.02}}, "at least 1")]:
        res = raw(server, **args)
        assert res.get("isError") and text in res["content"][0]["text"]
    monkeypatch.undo()
    for args, text in [({"kind": "Coaxial line"}, "exact"),
                       ({"kind": "Microstrip", "values": {"H": 1.5}, "frequency": 100}, "no single impedance")]:
        res = raw(server, simulate=True, **args)
        assert res.get("isError") and text in res["content"][0]["text"]
