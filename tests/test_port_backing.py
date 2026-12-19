"""PEC backing of wave ports (#723): a wave port with the solved region on both sides (port sheets inside the air
that Auto Open adds all around the model) is found by the Validation Check and at solver start; the port dialog
proposes a PEC box behind the port, on the side away from the model, which can be flipped."""
from __future__ import annotations

import json
import os
from types import SimpleNamespace

import numpy as np
import pytest

from hertzon.model import portcap as PC
from hertzon.model import schema
from hertzon.model.design import Assignment, FaceRef, Project


def _microstrip(auto_open: str = "Auto Open", air_box: bool = False):
    """The model of #723: substrate, ground and line sheets, port sheets on the end faces of the substrate."""
    p = Project()
    d = p.designs[0]
    d.variables.update({"Gx": "30mm", "Gy": "20mm", "hs": "1.524mm", "wf": "3.4mm"})
    d.settings["AutoOpen"] = auto_open
    d.add_object("CreateBox", "Substrate", material="Rogers RO4003C (tm)", Position="-Gx/2,-Gy/2,0",
                 XSize="Gx", YSize="Gy", ZSize="hs")
    d.add_object("CreateRectangle", "Ground", Position="-Gx/2,-Gy/2,0", Axis="Z", XSize="Gx", YSize="Gy")
    d.add_object("CreateRectangle", "Line", Position="-Gx/2,-wf/2,hs", Axis="Z", XSize="Gx", YSize="wf")
    for i, x in ((1, "-Gx/2"), (2, "Gx/2")):
        d.add_object("CreateRectangle", f"PortSheet{i}", Position=f"{x},-5*hs,0", Axis="X", YSize="10*hs",
                     ZSize="8*hs")
        pr = schema.defaults(schema.EXCITATIONS["Wave Port"])
        pr["PortNumber"] = str(i)
        d.excitations.append(Assignment(f"P{i}", "Wave Port", pr, objects=[f"PortSheet{i}"]))
    pe = schema.defaults(schema.BOUNDARIES["Perfect E"])
    d.boundaries.append(Assignment("PerfE1", "Perfect E", pe, objects=["Ground", "Line"]))
    if air_box:
        d.add_object("CreateBox", "Air", material="air", Position="-Gx/2,-5*hs,0", XSize="Gx", YSize="10*hs",
                     ZSize="8*hs")
        rad = schema.defaults(schema.BOUNDARIES["Radiation"])
        d.boundaries.append(Assignment("Rad1", "Radiation", rad, objects=["Air"]))
    return p, d


def _tess(p, d):
    from hertzon.kernel import occ as K
    K.ensure_gmsh("test_port_backing")
    ctx = K.build_design(d, d.evaluator(p))
    assert not ctx.errors, ctx.errors
    return K.tessellate(ctx)


def test_interior_ports_found_with_auto_open_and_backed_by_the_plan():
    p, d = _microstrip()
    tess = _tess(p, d)
    assert PC.interior_wave_ports(p, d, tess) == ["P1", "P2"]
    from hertzon.model.validate import validate
    errs = [c.message for c in validate(p, d, tess) if c.level == "error"]
    assert any("Wave port 'P1'" in m and "PEC backing" in m for m in errs), errs
    # the box goes away from the model, with the expressions of the port sheet
    b1 = PC.backing_plan(p, d, tess, d.assignment("P1"))
    b2 = PC.backing_plan(p, d, tess, d.assignment("P2"))
    assert (b1.side_label, b2.side_label) == ("-X", "+X")
    assert b1.thickness == "1mm"                      # a tenth of the 12.2 mm port height, one digit
    assert b1.props == {"Position": "-Gx/2-1mm,-5*hs,0", "XSize": "1mm", "YSize": "10*hs", "ZSize": "8*hs"}
    assert b2.props["Position"] == "Gx/2,-5*hs,0" and b2.props["XSize"] == "1mm"
    assert np.allclose(b1.lo * 1e3, [-16, -7.62, 0]) and np.allclose(b1.hi * 1e3, [-15, 7.62, 12.192])
    # flipped: into the model, the default side is still known (preview label "towards the model")
    f1 = PC.backing_plan(p, d, tess, d.assignment("P1"), "0.5mm", side=-b1.side)
    assert f1.side_label == "+X" and f1.default_side == -1 and f1.props["Position"] == "-Gx/2,-5*hs,0"
    for b in (b1, b2):
        o = PC.add_backing(d, b)
        assert o.material == "pec" and o.name == f"{b.port}_Backing"
    tess = _tess(p, d)
    assert PC.interior_wave_ports(p, d, tess) == []
    assert PC.backed_by(p, d, tess, d.assignment("P1")) == ["P1_Backing"]
    assert not [c for c in validate(p, d, tess) if c.level == "error" and c.category == "Boundaries and Excitations"]


def test_ports_on_the_outer_faces_need_no_backing():
    # no Auto Open: the region ends at the port planes (substrate only, or an air box up to the ports)
    for air in (False, True):
        p, d = _microstrip("Off", air_box=air)
        tess = _tess(p, d)
        assert PC.interior_wave_ports(p, d, tess) == [], air
    # a port inside an explicit air box with a radiation boundary is interior as well
    p, d = _microstrip("Off", air_box=True)
    d.obj("Air").history[0].props.update(Position="-Gx/2-5mm,-5*hs,0", XSize="Gx+10mm")
    assert PC.interior_wave_ports(p, d, _tess(p, d)) == ["P1", "P2"]


def test_backing_of_a_face_uses_numbers():
    """A port on a face (not a rectangle sheet): the box from the face's bounding box, in design units."""
    p, d = _microstrip("Off", air_box=True)
    tess = _tess(p, d)
    t = tess["Air"]
    f = int(np.argmin([c[0] for c in t.face_center]))           # the -x face of the air box
    a = d.assignment("P1")
    a.objects, a.faces = [], [FaceRef("Air", f)]
    b = PC.backing_plan(p, d, tess, a, "2mm")
    assert b.side_label == "-X"
    # the bare number gets the design unit: "-15-2mm" would be -15 m - 2 mm (#781)
    assert b.props["Position"].startswith("-15mm-2mm,") and b.props["XSize"] == "2mm"
    assert d.evaluator(p).point(b.props["Position"])[0] == pytest.approx(-0.017)
    assert [float(v) for v in (b.props["YSize"], b.props["ZSize"])] == pytest.approx([15.24, 12.192])


def _built_bbox(p, d, name):
    from hertzon.kernel import occ as K
    K.ensure_gmsh("test_port_backing")
    ctx = K.build_design(d, d.evaluator(p))
    assert not ctx.errors, ctx.errors
    return np.asarray(K._bbox(ctx.built[name])) * 1e3


def test_backing_of_a_round_port_lies_behind_it():
    """#781: a circular port (coax end) on the -Y side of the model, numbers from the bounding box: the box lies
    right behind the port, not metres away."""
    p = Project()
    d = p.designs[0]
    d.add_object("CreateCylinder", "Coax", material="Teflon (tm)", CenterPosition="0,-10,49", Axis="Y",
                 Radius="2.05", Height="20")
    d.add_object("CreateCircle", "PortFace", CenterPosition="0,-10,49", Axis="Y", Radius="2.05")
    pr = schema.defaults(schema.EXCITATIONS["Wave Port"])
    d.excitations.append(Assignment("P1", "Wave Port", pr, objects=["PortFace"]))
    tess = _tess(p, d)
    b = PC.backing_plan(p, d, tess, d.assignment("P1"), "0.4mm")
    assert b.side_label == "-Y"
    PC.add_backing(d, b)
    bb = _built_bbox(p, d, "P1_Backing")
    assert bb == pytest.approx([-2.05, -10.4, 46.95, 2.05, -10, 51.05], abs=5e-3)


def test_backing_of_a_port_sheet_in_a_relative_coordinate_system():
    """#781: the box follows the expressions of a port sheet drawn in a relative CS, in that CS."""
    from hertzon.model.design import CoordSys
    p, d = _microstrip()
    cs = CoordSys("PortCS", "Relative", "Global")
    cs.props.update(Origin="-Gx/2,0,0", XAxis="0,1,0", YPoint="0,0,1")     # local z = global x
    d.coord_systems.append(cs)
    o = d.obj("PortSheet1")
    o.orientation = "PortCS"
    o.history[0].props.clear()
    o.history[0].props.update(Position="-5*hs,0,0", Axis="Z", XSize="10*hs", YSize="8*hs")
    tess = _tess(p, d)
    b = PC.backing_plan(p, d, tess, d.assignment("P1"))
    assert b.side_label == "-X" and b.orientation == "PortCS"
    assert b.props == {"Position": "-5*hs,0,0mm-1mm", "XSize": "10*hs", "YSize": "8*hs", "ZSize": "1mm"}
    PC.add_backing(d, b)
    assert _built_bbox(p, d, "P1_Backing") == pytest.approx([-16, -7.62, 0, -15, 7.62, 12.192], abs=1e-3)
    # the other side: into the model, the sheet's position unchanged
    f = PC.backing_plan(p, d, tess, d.assignment("P1"), "1mm", side=1)
    assert f.props["Position"] == "-5*hs,0,0" and f.props["ZSize"] == "1mm"


def test_solver_start_stops_on_an_interior_port(monkeypatch):
    from hertzon.solver.bridge import Bridge
    p, d = _microstrip()
    me = SimpleNamespace(project=p, design=d, tess=_tess(p, d), setup=SimpleNamespace(props={}))
    with pytest.raises(RuntimeError, match="Wave port 'P1'.*PEC backing"):
        Bridge.check_port_backing(me)
    me.setup.props["PortsOnly"] = "True"            # port modes only: still allowed
    Bridge.check_port_backing(me)
    monkeypatch.setenv("HERTZON_MESH_ONLY", "1")
    me.setup.props.clear()
    Bridge.check_port_backing(me)


def test_backing_tab_proposes_previews_and_flips():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from hertzon.gui.dialogs import BackingTab, NamedPropsDialog
    app = QApplication.instance() or QApplication([])
    p, d = _microstrip()
    shown = []
    view = SimpleNamespace(set_overlay=lambda n, m: shown.append((n, m)), remove_overlay=lambda n: shown.append(n))
    doc = SimpleNamespace(project=p, design=d, tess=_tess(p, d))
    dlg = NamedPropsDialog("Wave Port", "P1", [], {})
    tab = BackingTab(dlg, doc, d.assignment("P1"), view)
    assert tab.interior and tab.check.isChecked() and tab.thick.text() == "1mm"
    assert tab.side_label.text() == "-X (away from the model)"
    name, meshes = shown[-1]
    assert name == BackingTab.PREVIEW and np.allclose(meshes[0][0].bounds[:2], [-0.016, -0.015])
    tab.flip.click()
    assert tab.side_label.text() == "+X (towards the model)" and tab.result().side == 1
    tab.thick.setText("2mm")
    tab.thick.editingFinished.emit()
    assert tab.result().props["XSize"] == "2mm"
    tab.check.setChecked(False)
    assert tab.result() is None and shown[-1] == BackingTab.PREVIEW
    # the closed model instead: the two options exclude each other
    assert tab.close.isEnabled() and not tab.close.isChecked() and "(-X)" in tab.close_info.text()
    tab.close.setChecked(True)
    assert isinstance(tab.result(), PC.Closing) and tab.result().key == "-X" and not tab.check.isChecked()
    tab.check.setChecked(True)
    assert not tab.close.isChecked() and isinstance(tab.result(), PC.Backing)
    app.processEvents()


def test_mcp_assign_warns_and_adds_the_backing(tmp_path, monkeypatch):
    from hertzon.mcp import tools
    from hertzon.mcp.protocol import Server
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HERTZON_MCP_MODE", "file")
    tools.S.default_path = None
    tools.S.designs.clear()
    srv = Server("hertzon", "test", tools.INSTRUCTIONS, tools.TOOLS)

    def call(_tool, **args):
        r = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": {"name": _tool, "arguments": args}})["result"]
        text = "\n".join(c["text"] for c in r["content"] if c["type"] == "text")
        assert not r["isError"], text
        return json.loads(text)

    p, d = _microstrip()
    path = tmp_path / "ms.hzn"
    d.excitations = [e for e in d.excitations if e.name != "P1"]
    p.save(path)
    call("open_project", path=str(path))
    r = call("assign", category="excitation", kind="Wave Port", name="P1", objects=["PortSheet1"],
             props={"PortNumber": "1"})
    assert "add_port_backing(port='P1')" in r["warning"] and "-X side" in r["warning"]
    r = call("add_port_backing", port="P1", thickness="0.5mm", flip=True)
    assert r["side"] == "+X" and not r["away_from_model"] and r["props"]["XSize"] == "0.5mm"
    call("delete", names=[r["name"]])
    r = call("add_port_backing", port="P1")
    assert (r["name"], r["side"], r["thickness"]) == ("P1_Backing", "-X", "1mm")
    assert "close_model_at_port(port='P3')" in call("assign", category="excitation", kind="Wave Port", name="P3",
                                                    objects=["PortSheet2"], props={"PortNumber": "3"})["warning"]
    r = call("close_model_at_port", port="P2")
    assert r["side"] == "+X" and r["auto_open_replaced"] and r["region"].startswith("Region")


def test_closing_the_auto_open_model_at_the_port_planes():
    """The other way: the air ends at the port plane. Auto Open becomes an explicit region with no padding on
    that side and its open boundary on the other faces; the second port only takes the padding off the region."""
    p, d = _microstrip()
    tess = _tess(p, d)
    c1 = PC.closing_plan(p, d, tess, d.assignment("P1"))
    assert (c1.key, c1.region, c1.boundary, c1.face) == ("-X", None, "Radiation", 0)
    msg = PC.close_at_port(p, d, c1)
    assert "no padding" not in msg and "Region" in msg
    assert d.settings["AutoOpen"] == "Off"
    reg = next(o for o in d.objects if o.history[0].kind == "CreateRegion")
    props = reg.history[0].props
    assert props["PaddingType"] == "Absolute Offset" and props["-X"] == "0"
    assert props["+X"] == c1.padding and props["+Z"] == c1.padding
    rad = next(b for b in d.boundaries if b.kind == "Radiation")
    assert sorted(f.face for f in rad.faces) == [1, 2, 3, 4, 5] and {f.obj for f in rad.faces} == {reg.name}
    tess = _tess(p, d)
    assert PC.interior_wave_ports(p, d, tess) == ["P2"]
    c2 = PC.closing_plan(p, d, tess, d.assignment("P2"))
    assert (c2.key, c2.region) == ("+X", reg.name)
    PC.close_at_port(p, d, c2)
    assert props["+X"] == "0"
    assert sorted(f.face for f in rad.faces) == [2, 3, 4, 5]
    tess = _tess(p, d)
    assert PC.interior_wave_ports(p, d, tess) == []
    # the region box really ends at the port planes
    bb = np.asarray(tess[reg.name].bbox) * 1e3
    assert np.allclose([bb[0], bb[3]], [-15, 15])


def test_no_closing_when_the_model_goes_on_behind_the_port():
    p, d = _microstrip()
    d.add_object("CreateBox", "Beyond", material="pec", Position="-Gx/2-5mm,-1mm,0", XSize="2mm", YSize="2mm",
                 ZSize="1mm")
    tess = _tess(p, d)
    with pytest.raises(ValueError, match="beyond the plane"):
        PC.closing_plan(p, d, tess, d.assignment("P1"))
    assert PC.closing_plan(p, d, tess, d.assignment("P2")).key == "+X"
