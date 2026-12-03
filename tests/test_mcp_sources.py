"""MCP set_sources: Edit Sources of a 3D design (power and phase per port) read, changed by name or port number,
the other ports switched off, reset to the first port, and the far field weights that follow from them."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hertzon.mcp import tools  # noqa: E402
from hertzon.mcp.protocol import Server  # noqa: E402


def _call(srv, _tool, error=False, **args):
    res = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                      "params": {"name": _tool, "arguments": args}})["result"]
    text = "\n".join(c["text"] for c in res["content"] if c["type"] == "text")
    assert res["isError"] == error, text
    return text if error else json.loads(text)


@pytest.fixture
def server(monkeypatch, tmp_path):
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HERTZON_MCP_MODE", "file")
    tools.S.default_path = None
    tools.S.designs.clear()
    return Server("hertzon", "test", tools.INSTRUCTIONS, tools.TOOLS)


@pytest.fixture
def array(tmp_path):
    """A 3D design with four lumped ports (no geometry needed for Edit Sources)."""
    from hertzon.model import schema
    from hertzon.model.design import Assignment, Project
    p = Project()
    d = p.designs[0]
    d.name = "Array"
    for i in range(1, 5):
        props = schema.defaults(schema.EXCITATIONS["Lumped Port"])
        props.update(PortNumber=str(i))
        d.excitations.append(Assignment(f"P{i}", "Lumped Port", props, objects=[]))
    path = str(tmp_path / "array.hzn")
    p.save(path)
    return path


def _table(out):
    return {r["name"]: (r["power_W"], r["phase_deg"]) for r in out["sources"]}


def test_read_set_others_off_and_reset(server, array):
    from hertzon.model.design import Project
    out = _call(server, "set_sources", project=array)
    assert not out["edited"] and _table(out) == {"P1": (1, 0), "P2": (0, 0), "P3": (0, 0), "P4": (0, 0)}
    assert "first port alone" in out["note"]

    # by name and by port number; the ports not listed keep their values
    out = _call(server, "set_sources", project=array,
                sources={"P2": {"power_W": 0.5, "phase_deg": 90}, "3": {"power_W": 0.25, "phase_deg": -45}})
    assert out["edited"] and _table(out) == {"P1": (1, 0), "P2": (0.5, 90), "P3": (0.25, -45), "P4": (0, 0)}
    saved = json.loads(Project.load(array).design("Array").settings["Sources"])
    assert saved["P2"] == {"mag": 0.5, "phase": 90.0}

    # only the phase: the power stays; others_off switches the rest off
    out = _call(server, "set_sources", project=array, sources={"P3": {"phase_deg": 30}}, others_off=True)
    assert _table(out) == {"P1": (0, 0), "P2": (0, 90), "P3": (0.25, 30), "P4": (0, 0)}

    out = _call(server, "set_sources", project=array, reset=True)
    assert not out["edited"] and "Sources" not in Project.load(array).design("Array").settings


def test_errors_are_explained(server, array):
    assert "No source 'P9'" in _call(server, "set_sources", True, project=array, sources={"P9": {"power_W": 1}})
    assert ">= 0" in _call(server, "set_sources", True, project=array, sources={"P1": {"power_W": -1}})
    assert "unknown keys" in _call(server, "set_sources", True, project=array, sources={"P1": {"watts": 1}})
    assert "nothing is excited" in _call(server, "set_sources", True, project=array,
                                         sources={"P1": {"power_W": 0}}, others_off=True)


def test_far_field_weights_follow_the_sources(server, array):
    from hertzon.model.design import Project
    from hertzon.solver.ffquant import excitation_weights
    _call(server, "set_sources", project=array, others_off=True,
          sources={str(i): {"power_W": 0.25, "phase_deg": 90 * (i - 1)} for i in range(1, 5)})
    d = Project.load(array).design("Array")
    ports = [{"name": f"P{i}", "number": i, "kind": "Lumped Port"} for i in range(1, 5)]
    w = excitation_weights(d, ports)
    assert np.allclose([w[i] for i in range(1, 5)], [0.5 * np.exp(1j * np.pi / 2 * k) for k in range(4)])
