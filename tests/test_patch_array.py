"""Patch array of the design wizard (model/structures/arrays.py): the element, the elements with one port each,
the feeds, and the whole array as a circuit whose 3D layout puts the patches on the grid with the H-tree in the
gaps. No FEM solve."""
import itertools
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hertzon.model import structures as ST
from hertzon.model.design import Project

RT5880 = ST.Substrate(material="Rogers RT/duroid 5880 (tm)", er=2.2, tand=0.0009, h=0.787)


def _made(values=None, sub=None):
    p = Project("t")
    r = ST.create_structure("array", values or {}, sub, project=p)
    p.designs += r.designs
    p.materials += r.materials
    return p, r


def _design(r, suffix):
    return next(d for d in r.designs if d.name.endswith(suffix))


def test_designs_of_a_4x4_array():
    _, r = _made({"rows": "4", "cols": "4"})
    kinds = {d.name: d.kind for d in r.designs}
    el, ant, feed, whole = (_design(r, s) for s in ("_Element", "_Elements", "_Feed", "_Array"))
    assert r.main == el.name and r.preview == ant.name
    assert set(r.notes) == set(kinds)
    # the element holds the optimization of its length and feed point
    op = el.optimizations[0]
    assert op.name == r.optimization
    assert {v["name"] for v in op.variables if v["include"]} == {"Lp", "yf"}
    assert [e.name for e in el.excitations] == ["1"]
    # sixteen ports, the right patch of every column pair fed from its left side
    assert [e.props["PortNumber"] for e in ant.excitations] == [str(k) for k in range(1, 17)]
    assert ant.obj("Feed2").history[0].props["Position"].startswith("(1-1.5)*pitch-Wp/2-le")
    # one 1:4 corporate feed serves the rows and the columns
    assert sum(1 for k in kinds.values() if k == "circuit") == 3
    blocks = [c for c in feed.components if c.type == "EM"]
    assert {b.name for b in blocks} == {"COLS", "ROW1", "ROW2", "ROW3", "ROW4", "ANT"}
    # the whole array: a block of the element at every leaf, mirrored in every second column
    em = sorted((c for c in whole.components if c.type == "EM"), key=lambda c: int(c.name[1:]))
    assert [c.name for c in em] == [f"E{k}" for k in range(1, 17)]
    assert all(c.props["Design"] == el.name for c in em)
    assert [c.props.get("Mirror") == "True" for c in em] == [k % 2 == 1 for k in range(16)]
    assert sum(1 for c in whole.components if c.type == "MTEE") == 15
    assert next(c for c in whole.components if c.type == "PORT").props["Num"] == "1"


def test_tapered_array_has_no_whole_array_circuit():
    _, r = _made({"rows": "2", "cols": "4", "taper": "Taylor"})
    assert not [d for d in r.designs if d.name.endswith("_Array")]
    assert any("uniform feed only" in w for w in r.warnings)


def test_a_single_element_is_refused():
    with pytest.raises(ValueError, match="at least two elements"):
        _made({"rows": "1", "cols": "1"})


@pytest.mark.parametrize("rows,cols", [(1, 2), (2, 1), (2, 2), (4, 4), (1, 4), (4, 1), (2, 8), (8, 2), (16, 16)])
def test_levels_alternate_inside_the_array(rows, cols):
    lv = ST.arrays.PatchArray.levels(rows, cols)
    assert sum(1 for a, _ in lv if a == "x") == int(np.log2(cols))
    assert sum(1 for a, _ in lv if a == "y") == int(np.log2(rows))
    inside = [a for a, i in lv if i]
    assert all(a != b for a, b in itertools.pairwise(inside))       # x, y, x, ... inside
    assert lv == sorted(lv, key=lambda t: not t[1])               # then the outside levels


def _uniform_feed(p, whole, f0):
    """S-parameters of the whole-array circuit with a 50 ohm port in place of every element block."""
    from hertzon.solver.circuit import analyze
    return analyze(p, ST.arrays.ports_for_blocks(whole), np.array([f0]) * 1e9).S[0]


@pytest.mark.parametrize("rows,cols", [(2, 2), (4, 4), (2, 8), (4, 1)])
def test_whole_array_feed_splits_equally_in_phase(rows, cols):
    p, r = _made({"rows": str(rows), "cols": str(cols)})
    s = _uniform_feed(p, _design(r, "_Array"), 10.0)
    assert 20 * np.log10(abs(s[0, 0])) < -20
    out = s[1:, 0]
    assert np.allclose(np.abs(out), np.abs(out[0]), rtol=1e-3)     # equal split
    assert (np.abs(out) ** 2).sum() > 0.75                          # line and substrate losses only
    ph = np.degrees(np.angle(out / out[0]))
    assert np.abs(ph).max() < 1.0


def _built_layout(p, whole):
    import gmsh

    from hertzon.kernel import occ as K
    from hertzon.model import circuit_embed as CE
    from hertzon.model.circuit_layout import layout_design
    d3, warnings = layout_design(p, whole)
    p.designs.append(d3)
    K.ensure_gmsh("array_test")
    gmsh.model.add("array_test")
    try:
        ctx = K.build_design(d3, d3.evaluator(p))
        gmsh.model.occ.synchronize()
        assert not ctx.errors
        patches = []
        for name, lst in ctx.built.items():
            if name.endswith("_Patch1"):
                x0, y0, _, x1, y1, _ = gmsh.model.occ.getBoundingBox(*lst[0])
                patches.append(((x0 + x1) / 2 * 1e3, (y0 + y1) / 2 * 1e3, (x0 - x1) * 1e3, (y1 - y0) * 1e3))
        trace = CE._top_rings(ctx, [n for n in ctx.built if n == "Feed1"], 0.0)
        return d3, warnings, patches, trace
    finally:
        gmsh.model.remove()


@pytest.mark.parametrize("rows,cols,sub", [(2, 2, None), (2, 4, RT5880), (1, 4, None), (4, 1, None)])
def test_whole_array_layout_puts_the_patches_on_the_grid(rows, cols, sub):
    from shapely.geometry import Polygon, box
    p, r = _made({"rows": str(rows), "cols": str(cols)}, sub)
    pitch = float(_design(r, "_Element").variables["pitch"].removesuffix("mm"))
    d3, warnings, patches, trace = _built_layout(p, _design(r, "_Array"))
    assert warnings == []
    assert len(patches) == rows * cols
    xs = np.unique(np.round([q[0] for q in patches], 3))
    ys = np.unique(np.round([q[1] for q in patches], 3))
    assert len(xs) == cols and len(ys) == rows
    assert np.allclose(np.diff(xs), pitch, atol=1e-3) and np.allclose(np.diff(ys), pitch, atol=1e-3)
    # one connected trace, apart from the patches; one port left: the input
    assert len(trace) == 1
    feed = Polygon(*trace[0])
    for x, y, w, h in patches:
        b = box(x - abs(w) / 2, y - h / 2, x + abs(w) / 2, y + h / 2)
        assert feed.distance(box(*(1e-3 * np.array(b.bounds)))) > 0.2e-3
    assert [e.props["PortNumber"] for e in d3.excitations if e.kind == "Lumped Port"] == ["1"]
    # the blocks of the right column of a pair are mirrored
    assert sum(1 for o in d3.objects if o.name.endswith("_Patch1")
               and any(c.kind == "Mirror" for c in o.history)) == (rows * cols // 2 if cols > 1 else 0)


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


def test_mcp_create_structure_adds_every_design(server, tmp_path):
    import json
    _call(server, "create_project", path=str(tmp_path / "a.hzn"))
    err, text = _call(server, "create_structure", key="array", spec={"rows": "2", "cols": "2"})
    assert not err, text
    out = json.loads(text)
    names = [d["name"] for d in out["designs"]]
    assert out["design_3d"] == names[0] == "PatchArray2x2_10GHz_Element"
    assert out["optimization"] == "Optimization1" and "PatchArray2x2_10GHz_Array" in names
    err, text = _call(server, "get_project")
    assert set(names) <= set(json.loads(text)["designs"])


def test_wizard_dialog_shows_the_designs_of_an_array():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.design_wizard import DesignWizard
    dlg = DesignWizard(None, Project("t"), None, start="array")
    dlg._next()
    text = dlg.creates.text()
    assert "PatchArray4x4_10GHz_Elements" in text and "whole array" in text and "Optimization1" in text
    assert dlg.name.placeholderText() == "PatchArray4x4_10GHz"
    dlg._create(False)
    assert dlg.result is not None and dlg.result.main == "PatchArray4x4_10GHz_Element"


# ---- another element (any 3D design of the project) and the feed network alone ------------------------------
def _inset(margin=0.6):
    """A project with the inset-fed patch of the Design Wizard at 10 GHz (RO4350B 0.508 mm), its port on the board
    edge below the patch (margin: its board beyond the patch, mm)."""
    from hertzon.model.antennas import PatchSpec, patch_project
    sub = ST.Substrate()
    return patch_project(PatchSpec(f0=10, material=sub.material, er=sub.er, tand=sub.tand, h=sub.h, name="Inset",
                                   margin=margin)), sub


def _other(p, sub, **values):
    r = ST.create_structure("array", {"element": "3D design", "design": "Inset"} | values, sub, project=p)
    p.designs += r.designs
    p.materials += [m for m in r.materials if m.name not in {x.name for x in p.materials}]
    return r


def _cu_centres(p, d3, suffix):
    """Centres (mm) of the built objects whose name ends with suffix."""
    import gmsh

    from hertzon.kernel import occ as K
    K.ensure_gmsh("array_test")
    gmsh.model.add("array_test")
    try:
        ctx = K.build_design(d3, d3.evaluator(p))
        gmsh.model.occ.synchronize()
        assert not ctx.errors
        out = []
        for name, lst in ctx.built.items():
            if name.endswith(suffix):
                x0, y0, _, x1, y1, _ = gmsh.model.occ.getBoundingBox(*lst[0])
                out.append(((x0 + x1) / 2 * 1e3, (y0 + y1) / 2 * 1e3))
        return out, set(ctx.built)
    finally:
        gmsh.model.remove()


@pytest.mark.parametrize("rows,cols,pitch", [(1, 4, 0.6), (2, 2, 0.75), (4, 4, 0.75)])
def test_any_3d_design_is_the_element(rows, cols, pitch):
    from hertzon.model.circuit_layout import layout_design
    p, sub = _inset()
    r = _other(p, sub, rows=str(rows), cols=str(cols), pitch=pitch)
    assert r.optimization == "" and not any("whole-array" in w for w in r.warnings)
    ant = _design(r, "_Elements")
    assert r.main == ant.name
    assert [e.props["PortNumber"] for e in ant.excitations] == [str(k) for k in range(1, rows * cols + 1)]
    # the copies share one set of the element's variables and leave its board out
    assert "El_Lp" in ant.variables and not any(v.startswith("E1_") for v in ant.variables)
    assert not [o.name for o in ant.objects if o.name.endswith(("_Substrate", "_Ground"))]
    pitch_mm = float(ant.variables["pitch"].removesuffix("mm"))
    centres, _ = _cu_centres(p, ant, "_Patch")
    xs = np.unique(np.round([c[0] for c in centres], 3))
    ys = np.unique(np.round([c[1] for c in centres], 3))
    assert len(centres) == rows * cols and len(xs) == cols and len(ys) == rows
    assert np.allclose(np.diff(xs), pitch_mm, atol=1e-3) and (rows == 1 or np.allclose(np.diff(ys), pitch_mm, atol=1e-3))
    # fed from below, the elements keep their orientation; the whole array splits equally and in phase
    whole = _design(r, "_Array")
    em = [c for c in whole.components if c.type == "EM"]
    assert len(em) == rows * cols and all(c.props["Design"] == "Inset" and c.props["OwnBoard"] == "False"
                                          and "Mirror" not in c.props for c in em)
    s = _uniform_feed(p, whole, 10.0)
    assert 20 * np.log10(abs(s[0, 0])) < -20
    out = s[1:, 0]
    assert np.allclose(np.abs(out), np.abs(out[0]), rtol=1e-3)
    assert np.abs(np.degrees(np.angle(out / out[0]))).max() < 1.0
    # one 3D model: the patches on the grid on the layout's own board
    d3, warnings = layout_design(p, whole)
    p.designs.append(d3)
    assert warnings == []
    centres, built = _cu_centres(p, d3, "_Patch")
    assert len(centres) == rows * cols
    assert not [n for n in built if n.endswith("_Substrate")]


def test_a_tree_that_does_not_fit_between_the_elements_is_left_out():
    p, sub = _inset(margin=0.0)                     # the port a lambda/10 below the patch
    r = _other(p, sub, rows="2", cols="2", pitch=0.6)
    assert not [d for d in r.designs if d.name.endswith("_Array")]
    assert any("does not fit between the elements" in w for w in r.warnings)
    assert _design(r, "_Elements") and _design(r, "_Feed")       # the feed in front of the elements works


def test_the_element_needs_one_port_on_its_edge():
    p, sub = _inset()
    with pytest.raises(ValueError, match="Choose the 3D design"):
        ST.create_structure("array", {"element": "3D design"}, sub, project=p)
    with pytest.raises(ValueError, match="no design 'Nope'"):
        ST.create_structure("array", {"element": "3D design", "design": "Nope"}, sub, project=p)
    p.designs[0].excitations.append(p.designs[0].excitations[0].__class__("2", "Lumped Port", {}, objects=[]))
    with pytest.raises(ValueError, match="2 ports"):
        ST.create_structure("array", {"element": "3D design", "design": "Inset"}, sub, project=p)


def test_an_element_fed_from_the_side_is_mirrored_in_every_second_column():
    p, r0 = _made({"rows": "2", "cols": "2"})
    el = _design(r0, "_Element").name
    r = ST.create_structure("array", {"rows": "2", "cols": "4", "element": "3D design", "design": el},
                            project=p)
    whole = _design(r, "_Array")
    em = sorted((c for c in whole.components if c.type == "EM"), key=lambda c: int(c.name[1:]))
    assert [c.props.get("Mirror") == "True" for c in em] == [k % 2 == 1 for k in range(8)]
    assert any("mirrored in every second column" in w for w in r.warnings)


def test_the_feed_network_alone_has_a_port_at_every_feed_point():
    from hertzon.model.design import Project
    p = Project("t")
    sub = ST.Substrate()
    r = ST.create_structure("array", {"rows": "2", "cols": "4", "element": "None", "pitch": 0.75, "fy": -4,
                                      "ew": 9.8, "el": 7.6}, sub, project=p)
    p.designs += r.designs
    p.materials += r.materials
    circ, d3 = r.designs
    assert circ.kind == "circuit" and r.main == circ.name and r.preview == d3.name and r.optimization == ""
    ports = sorted(int(c.props["Num"]) for c in circ.components if c.type == "PORT")
    assert ports == list(range(1, 10))
    s = _uniform_feed(p, circ, 10.0)
    out = s[1:, 0]
    assert np.allclose(np.abs(out), np.abs(out[0]), rtol=1e-3)
    assert np.abs(np.degrees(np.angle(out / out[0]))).max() < 1.0
    assert sorted(int(e.props["PortNumber"]) for e in d3.excitations) == list(range(1, 10))
    _, built = _cu_centres(p, d3, "_none")
    assert built
    # the feed points: one pitch apart, 4 mm below the centre of each cell
    pitch = 0.75 * 299.792458 / 10
    pts = []
    for e in d3.excitations:
        if e.props["PortNumber"] != "1":
            a, b = e.props["IntegrationLine"].split(";")
            pts.append(tuple(d3.evaluator(p).point(a)[:2]))
    xs = np.unique(np.round([q[0] * 1e3 for q in pts], 3))
    ys = np.unique(np.round([q[1] * 1e3 for q in pts], 3))
    assert len(xs) == 4 and len(ys) == 2
    assert np.allclose(np.diff(xs), pitch, atol=1e-3) and np.allclose(np.diff(ys), pitch, atol=1e-3)


def test_a_feed_network_alone_too_close_to_its_elements_is_refused():
    with pytest.raises(ValueError, match="does not fit between the elements"):
        ST.create_structure("array", {"rows": "2", "cols": "2", "element": "None", "pitch": 0.6, "fy": -4,
                                      "ew": 12, "el": 12}, ST.Substrate(), project=Project("t"))


def test_preview_draws_copied_blocks_where_they_are():
    p, sub = _inset()
    r = _other(p, sub, rows="1", cols="2", pitch=0.6)
    board, copper = ST.base.top_view(_design(r, "_Elements"), p)
    cx = sorted(np.mean([q[0] for q in c]) for c in copper if len(c) > 4)
    assert len(cx) == 2 and abs(cx[1] - cx[0] - 0.6 * 299.792458 / 10) < 0.5


def test_mcp_lists_and_creates_an_array_of_another_element(server, tmp_path):
    import json
    _call(server, "create_project", path=str(tmp_path / "a.hzn"))
    err, text = _call(server, "list_structures")
    row = next(s for s in json.loads(text)["structures"] if s["key"] == "array")
    fld = next(f for f in row["fields"] if f["key"] == "design")
    assert fld["type"] == "name of a 3D design of the project" and fld["only_if"] == {"element": 1}
    err, text = _call(server, "create_structure", key="array", spec={"rows": "1", "cols": "2", "element": "None",
                                                                       "fy": -4})
    assert not err, text
    out = json.loads(text)
    assert out["circuit"] == "ArrayFeed1x2_10GHz_Circuit" and "EM block" in out["next"]


def test_wizard_offers_the_3d_designs_of_the_project_as_the_element():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.design_wizard import DesignWizard
    p, _ = _inset()
    dlg = DesignWizard(None, p, None, start="array")
    dlg._next()
    dlg.fields["rows"].setValue(0)                   # 1 x 4
    dlg.fields["element"].setValue(1)
    assert dlg.fields["design"].value() == "Inset"
    dlg._show_rows()
    assert not dlg.spec_form.isRowVisible(dlg.fields["fx"]) and dlg.spec_form.isRowVisible(dlg.fields["design"])
    dlg.refresh()
    assert "Array1x4_Inset_Elements" in dlg.creates.text() and not dlg.go_btn.isEnabled()
    dlg._create(False)
    assert dlg.result is not None and dlg.result.main == "Array1x4_Inset_Elements"
