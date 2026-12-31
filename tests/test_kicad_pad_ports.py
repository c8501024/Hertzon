"""Lumped ports on the pads of a KiCad board (#824): which edge, down to which layer, and why there is none."""
import math
import os
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))

pytest.importorskip("kicad_prism_geometry")

from test_kicad_import import STACKUP  # noqa: E402
from test_pcb_import import _bbox, _build  # noqa: E402

from hertzon.model import stackup as S  # noqa: E402
from hertzon.model.design import Project  # noqa: E402
from hertzon.model.objframe import global_points  # noqa: E402
from hertzon.pcbimport import board as B  # noqa: E402
from hertzon.pcbimport import ports as P  # noqa: E402

NETS = ["", "GND", "RF", "SIG", "VCC"]


def _pad(n, x, y, w, h, net, shape="rect", kind="smd", more="", layers='"F.Cu"', angle=0):
    return (f'(pad "{n}" {kind} {shape} (at {x} {y} {angle}) (size {w} {h}) (layers {layers}) {more} '
            f'(net {NETS.index(net)} "{net}"))')


def _part(ref, x, y, *pads, angle=0, layer="F.Cu"):
    return (f'(footprint "t:{ref}" (layer "{layer}") (at {x} {y} {angle}) (property "Reference" "{ref}" (at 0 0) '
            f'(layer "F.SilkS")) {" ".join(pads)})')


def _track(x0, y0, x1, y1, net, w=0.3, layer="F.Cu"):
    return f'(segment (start {x0} {y0}) (end {x1} {y1}) (width {w}) (layer "{layer}") (net {NETS.index(net)}))'


def _zone(layer, net, x0, y0, x1, y1):
    pts = f"(xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1})"
    return (f'(zone (net {NETS.index(net)}) (net_name "{net}") (layer "{layer}") (hatch edge 0.5) (min_thickness 0.2) '
            f'(fill yes) (polygon (pts {pts})) (filled_polygon (layer "{layer}") (pts {pts})))')


def _plan(tmp_path, *items, planes=(("In1.Cu", "GND"),), arcs=False, **kw):
    """A board of 40 x 30 mm from (100, 100) with whole planes; KiCad's Y points down."""
    f = tmp_path / "p.kicad_pcb"
    f.write_text('(kicad_pcb (version 20241229) (generator "pcbnew") (general (thickness 1.525)) (paper "A4") '
                 '(layers (0 "F.Cu" signal) (4 "In1.Cu" power) (6 "In2.Cu" signal) (2 "B.Cu" signal) '
                 '(5 "F.SilkS" user) (1 "F.Mask" user) (3 "B.Mask" user) (25 "Edge.Cuts" user)) ' + STACKUP
                 + " ".join(f'(net {k} "{n}")' for k, n in enumerate(NETS))
                 + '(gr_rect (start 100 100) (end 140 130) (stroke (width 0.05) (type default)) (fill no) '
                   '(layer "Edge.Cuts"))' + " ".join(_zone(lay, n, 100, 100, 140, 130) for lay, n in planes)
                 + " ".join(items) + ")", encoding="utf-8")
    files, job, jn = B.load([f], arcs=arcs)
    assert not [x.error for x in files if x.error]
    pl = B.plan(files, job, jn, arcs=arcs)
    for k, v in kw.items():
        setattr(pl, k, v)
    return pl


def _one(pl, pad):
    pl.ports = [pad]
    return P.place(pl)[0]


def _mm(line):
    """The ends of a port edge in the coordinates of the KiCad file, sorted."""
    return sorted((round(x * 1e3, 6), round(-y * 1e3, 6)) for x, y in line)


R1 = _part("R1", 120, 115, _pad(1, -1, 0, 1, 1.2, "RF"), _pad(2, 1, 0, 1, 1.2, "SIG"))


def test_port_sits_on_the_inner_edge_and_reaches_the_plane(tmp_path):
    pl = _plan(tmp_path, R1, ports=["R1.1", "R1.2"])
    p = Project()
    d = p.designs[0]
    d.units = "mm"
    rep = B.build(p, d, pl)
    assert not rep.ports_not_made and rep.made["ports"] == 2
    assert [(q["number"], q["pad"], q["edge"], q["reference_layer"], q["width_mm"]) for q in rep.ports] == [
        (1, "R1.1", "right edge", "In1.Cu", 1.2), (2, "R1.2", "left edge", "In1.Cu", 1.2)]
    assert any("R1.1 (RF): from F.Cu to GND on In1.Cu, right edge of the pad" in x for x in rep.lines)
    built, ev = _build(d, p), d.evaluator(p)
    top, plane = ev.length("stk_F_Cu_zs"), ev.length("stk_In1_Cu_zs")
    assert top - plane == pytest.approx(0.2175e-3)
    for q, x in zip(rep.ports, (19.5, 20.5)):
        assert _bbox(built[q["object"]]) == pytest.approx((x * 1e-3, 14.4e-3, plane, x * 1e-3, 15.6e-3, top), abs=2e-7)
    e = d.assignment(rep.ports[0]["name"])
    assert (e.kind, e.props["Impedance"], e.props["PortNumber"]) == ("Lumped Port", "50ohm", "1")
    a, b = global_points(d, e, "IntegrationLine", ev)                   # from the plane to the pad
    assert tuple(a) == pytest.approx((19.5e-3, 15e-3, plane)) and tuple(b) == pytest.approx((19.5e-3, 15e-3, top))


def test_importing_again_replaces_the_ports(tmp_path):
    p = Project()
    d = p.designs[0]
    pl = _plan(tmp_path, R1, ports=["R1.1", "R1.2"])
    B.build(p, d, pl)
    pl.ports = ["R1.2"]
    rep = B.build(p, d, pl)
    assert [(e.name, e.props["PortNumber"]) for e in d.excitations] == [("R1_pad2", "1")]
    assert [o.name for o in d.objects if o.group == P.GROUP] == ["R1_P2"]
    assert [w for w in rep.warnings if "earlier import" in w and w.endswith("removed: R1_pad1.")]
    pl.ports = ["R1.2", "R9.1"]                               # a wrong name changes nothing in the design
    before = [o.name for o in d.objects]
    with pytest.raises(ValueError, match="no part R9"):
        B.build(p, d, pl)
    assert [o.name for o in d.objects] == before and len(d.excitations) == 1


def test_copper_without_a_net_counts_as_the_import_loads_it(tmp_path):
    """With a net filter, copper without a net is imported where it touches a wanted net: no port through it."""
    drawn = ('(gr_poly (pts (xy 118 114) (xy 122 114) (xy 122 116) (xy 118 116)) (stroke (width 0) (type solid)) '
             '(fill yes) (layer "In1.Cu"))')
    items = (R1, drawn, _track(121, 115, 130, 115, "SIG", layer="In1.Cu"))
    for nets, reason in ((None, "(no net) on In1.Cu"), (["RF", "GND", "SIG"], "(no net) on In1.Cu"), (["RF", "GND"], "")):
        r = _one(_plan(tmp_path, *items, planes=(("In2.Cu", "GND"),), nets=nets), "R1.1")
        assert reason in r.reason and bool(r.line) == (not reason)


def test_ports_on_solid_copper_end_on_its_faces(tmp_path):
    pl = _plan(tmp_path, R1, ports=["R1.1"])
    for L in pl.stackup.layers:
        if L.kind == S.COPPER:
            L.representation = S.SOLID
    p = Project()
    d = p.designs[0]
    rep = B.build(p, d, pl)
    b = _bbox(_build(d, p)[rep.ports[0]["object"]])
    assert b[5] - b[2] == pytest.approx(0.2e-3, abs=3e-7)               # the dielectric between them


def test_pad_on_the_bottom_goes_up(tmp_path):
    part = _part("R1", 120, 115, _pad(1, -1, 0, 1, 1.2, "RF", layers='"B.Cu"'),
                 _pad(2, 1, 0, 1, 1.2, "SIG", layers='"B.Cu"'), layer="B.Cu")
    pl = _plan(tmp_path, part, planes=(("In2.Cu", "GND"), ("F.Cu", "GND")), ports=["R1.1"])
    p = Project()
    d = p.designs[0]
    rep = B.build(p, d, pl)
    assert (rep.ports[0]["layer"], rep.ports[0]["reference_layer"]) == ("B.Cu", "In2.Cu")
    ev, b = d.evaluator(p), _bbox(_build(d, p)[rep.ports[0]["object"]])
    assert (b[2], b[5]) == pytest.approx((ev.length("stk_B_Cu_zs"), ev.length("stk_In2_Cu_zs")), abs=2e-7)


def test_turned_part(tmp_path):
    """At 30 degrees: the pad edge, not its bounding box."""
    part = _part("R1", 120, 115, _pad(1, -1, 0, 1, 1.2, "RF", angle=30), _pad(2, 1, 0, 1, 1.2, "SIG", angle=30), angle=30)
    r = _one(_plan(tmp_path, part), "R1.1")
    assert r.edge == "edge facing 30° (0° = right, counter-clockwise)" and r.width == pytest.approx(1.2e-3)
    c, s = math.cos(math.radians(30)), math.sin(math.radians(30))
    want = sorted((round(120 - 0.5 * c + q * s, 5), round(115 + 0.5 * s + q * c, 5)) for q in (-0.6, 0.6))
    assert [tuple(round(v, 5) for v in q) for q in _mm(r.line)] == want


@pytest.mark.parametrize("n, pitch", [(8, 1.27), (28, 0.65)])
def test_pins_at_the_end_of_a_long_row_do_not_face_their_neighbour(tmp_path, n, pitch):
    k = n // 2
    y0 = -(k - 1) / 2 * pitch
    pads = [_pad(i + 1, -2.8, y0 + i * pitch, 1.5, 0.4, "SIG") for i in range(k)]
    pads += [_pad(k + i + 1, 2.8, -y0 - i * pitch, 1.5, 0.4, "SIG") for i in range(k)]
    pl = _plan(tmp_path, _part("U1", 120, 115, *pads))
    pl.ports = [f"U1.{i + 1}" for i in range(n)]
    assert [r.edge for r in P.place(pl)] == ["right edge"] * k + ["left edge"] * k


def test_pins_beside_an_exposed_pad_face_it(tmp_path):
    """The exposed pad of a QFN is nearer than the next pin, but the port still belongs on the inner, short edge."""
    pads, want = [_pad(25, 0, 0, 2.6, 2.6, "GND")], []
    for side, (dx, dy) in {"right": (-1, 0), "upper": (0, 1), "left": (1, 0), "lower": (0, -1)}.items():       # y down
        for i in range(6):
            t = (i - 2.5) * 0.5
            w, h = (.825, .25) if dx else (.25, .825)
            pads.append(_pad(len(pads), dx * 1.9375 + dy * t, dy * 1.9375 - dx * t, w, h, "SIG"))
            want.append((f"{side} edge", pytest.approx(0.25e-3)))
    pl = _plan(tmp_path, _part("U1", 120, 115, *pads))
    pl.ports = [f"U1.{i + 1}" for i in range(24)]
    assert [(r.edge, r.width) for r in P.place(pl)] == want


def _connector(*extra):
    """Signal pad between two longer ground pads, as of an SMA connector at the left board edge."""
    return _part("J1", 102, 115, _pad(1, 0, 0, 3, 1, "RF"), _pad(2, 0, -3, 4, 1.5, "GND"), _pad(2, 0, 3, 4, 1.5, "GND"),
                 *extra)


@pytest.mark.parametrize("track, edge, line", [
    (_track(102, 115, 110, 115, "RF"), "left edge", [(100.5, 114.5), (100.5, 115.5)]),
    (_track(102, 115, 102, 113.5, "RF") + _track(102, 113.5, 110, 113.5, "RF"), "lower edge",
     [(100.5, 115.5), (103.5, 115.5)]),
    ("(arc (start 103.4 115) (mid 104.5 115.5) (end 105 116.6) (width 0.3) (layer \"F.Cu\") (net 2))", "left edge",
     [(100.5, 114.5), (100.5, 115.5)]),
    (_zone("F.Cu", "RF", 103.5, 114.8, 110, 115.2), "left edge", [(100.5, 114.5), (100.5, 115.5)])],
    ids=["straight", "bent", "arc", "filled zone"])
def test_connector_port_is_opposite_to_its_line(tmp_path, track, edge, line):
    r = _one(_plan(tmp_path, _connector(), track), "J1.1")
    assert (r.reason, r.edge) == ("", edge) and _mm(r.line) == line
    assert r.why == ("opposite to its copper" if "zone" in track else "opposite to its track")


def test_ground_pads_beside_an_off_centre_signal_pad(tmp_path):
    """The middle of this connector lies left of the signal pad, but the track leaves there too."""
    con = _part("J1", 110, 115, _pad(1, 1.5, 0, 1, 1, "RF"), _pad(2, 0, -2, 2.2, 1, "GND"), _pad(3, 0, 2, 2.2, 1, "GND"))
    pl = _plan(tmp_path, con, _track(111.5, 115, 104, 115, "RF"))
    assert _one(pl, "J1.1").edge == "right edge"
    pl = _plan(tmp_path, con, _track(111.5, 115, 118, 115, "RF"))
    assert _one(pl, "J1.1").edge == "left edge"


def test_single_pad(tmp_path):
    tp = _part("TP1", 120, 115, _pad(1, 0, 0, 1, 1, "RF"))
    assert _one(_plan(tmp_path, tp, _track(120, 115, 120, 110, "RF")), "TP1.1").edge == "lower edge"
    r = _one(_plan(tmp_path, tp), "TP1.1")
    assert r.line is None and "no track leaves the pad" in r.reason
    both = _track(115, 115, 125, 115, "RF")
    assert "do not leave it at one side only" in _one(_plan(tmp_path, tp, both), "TP1.1").reason


def test_track_over_the_edge_of_the_port_is_reported(tmp_path):
    r = _one(_plan(tmp_path, R1, _track(119, 115, 119.8, 115, "RF")), "R1.1")
    assert r.edge == "right edge" and "not at the end of the line" in r.note


@pytest.mark.parametrize("arcs", [False, True])
@pytest.mark.parametrize("shape, more, width, at", [
    ("roundrect", "(roundrect_rratio 0.25)", 0.7, 119.5), ("circle", "", 0.5, None), ("oval", "", 0.6, None)])
def test_rounded_pads(tmp_path, shape, more, width, at, arcs):
    """The straight part of a rounded pad; round ends: half the pad, a little inside, both ends on copper."""
    w, h = (1, 1) if shape == "circle" else (1, 1.2) if shape == "roundrect" else (2, 1.2)
    x = -1 if w == 1 else -1.5
    part = _part("R1", 120, 115, _pad(1, x, 0, w, h, "RF", shape, more=more), _pad(2, -x, 0, w, h, "SIG", shape, more=more))
    pl = _plan(tmp_path, part, arcs=arcs)
    r = _one(pl, "R1.1")
    assert r.width * 1e3 == pytest.approx(width, abs=1e-6)
    (x0, _), (x1, _) = _mm(r.line)
    assert x0 == x1 and (x0 == at if at else 119.5 > x0 > 119.5 - 0.12 * h)
    assert r.pad.shape.buffer(1e-10).covers(B.shapely.LineString(r.line))
    p = Project()
    rep = B.build(p, p.designs[0], pl)
    assert rep.made["ports"] == 1
    _build(p.designs[0], p)


CROSS = ("(options (clearance outline) (anchor circle)) (primitives (gr_poly (pts (xy -1 -0.1) (xy 1 -0.1) (xy 1 0.1) "
         "(xy -1 0.1)) (width 0) (fill yes)) (gr_poly (pts (xy -0.1 -1) (xy 0.1 -1) (xy 0.1 1) (xy -0.1 1)) (width 0) "
         "(fill yes)))")
NO_PORT = {
    "thin cross": ([_part("R1", 120, 115, _pad(1, -2, 0, 0.2, 0.2, "RF", "custom", more=CROSS),
                          _pad(2, 2, 0, 1, 1, "SIG"))], {}, "R1.1", "no copper wide enough for a port at its right edge"),
    "through-hole": ([_part("J2", 120, 115, _pad(1, 0, 0, 2, 2, "RF", "circle", "thru_hole", "(drill 1)", '"*.Cu"'))], {},
                     "J2.1", "through-hole"),
    "no plane": ([R1], {"planes": ()}, "R1.1", "the board has no copper of the reference net"),
    "plane ends": ([R1, _zone("In1.Cu", "GND", 100, 100, 110, 130)], {"planes": ()}, "R1.1",
                   "no copper of GND under the pad edge"),
    "part of the edge": ([R1, _zone("In1.Cu", "GND", 100, 100, 140, 115)], {"planes": ()}, "R1.1",
                         "GND on In1.Cu is only under a part of the pad edge"),
    "copper between": ([R1, _track(110, 115, 130, 115, "SIG", layer="In1.Cu")], {"planes": (("In2.Cu", "GND"),)}, "R1.1",
                       "copper of SIG on In1.Cu lies between the pad and GND"),
    "area": ([R1], {"crop": (0.1, -0.13, 0.119, -0.1)}, "R1.1", "not fully inside the import area"),
    "net": ([R1], {"nets": ["GND", "SIG"]}, "R1.1", "its net RF is not imported"),
    "reference not imported": ([R1], {"nets": ["RF"]}, "R1.1", "the reference net GND is not imported"),
    "unknown reference": ([R1], {"reference": "AGND"}, "R1.1", "no copper of the reference net AGND"),
    "on the reference": ([_connector()], {}, "J1.2#1", "it is on the reference net GND"),
    "via": ([R1, '(via (at 119.6 115) (size 0.5) (drill 0.3) (layers "F.Cu" "B.Cu") (net 2))'], {}, "R1.1",
            "a plated hole goes through the place of the port"),
}


@pytest.mark.parametrize("case", list(NO_PORT))
def test_no_port_is_made_and_the_report_says_why(tmp_path, case):
    items, kw, pad, why = NO_PORT[case]
    if case == "no plane":
        kw = {**kw, "reference": "GND"}
    pl = _plan(tmp_path, *items, **kw)
    pl.ports = [pad]
    p = Project()
    d = p.designs[0]
    rep = B.build(p, d, pl)
    assert not d.excitations and not [o for o in d.objects if o.group == P.GROUP] and not rep.ports
    [no] = rep.ports_not_made
    assert no["pad"] == pad and why in no["reason"]
    assert any(w.startswith(pad) and why in w for w in rep.warnings)


def test_reference_net(tmp_path):
    pl = _plan(tmp_path, R1, planes=(("In1.Cu", "GND"), ("In2.Cu", "VCC")), reference="VCC")
    assert "copper of GND on In1.Cu lies between" in _one(pl, "R1.1").reason
    pl = _plan(tmp_path, R1, planes=(("In2.Cu", "VCC"),), reference="VCC")
    r = _one(pl, "R1.1")
    assert r.plane == 3 and not r.reason                     # nothing on In1 below the pad: down to In2
    pl.reference = ""
    assert "the board has no net GND" in _one(pl, "R1.1").reason


def test_pad_names(tmp_path):
    pl = _plan(tmp_path, _connector(), R1, _part("R1", 130, 115, _pad(1, 0, 0, 1, 1, "SIG")))
    assert [q.id for q in pl.pads()] == ["J1.1", "J1.2#1", "J1.2#2", "R1.1#1", "R1.1#2", "R1.2"]
    for name, why in (("J1.2", "J1 has J1.2#1, J1.2#2"), ("J1.9", "J1 has J1.1, J1.2#1, J1.2#2"), ("U7.1", "no part U7")):
        pl.ports = [name]
        with pytest.raises(ValueError, match=why):
            P.place(pl)
    dots = _plan(tmp_path, _part("A.1", 110, 115, _pad(2, 0, 0, 1, 1, "RF")),
                 _part("A", 120, 115, _pad("1.2", 0, 0, 1, 1, "RF")))
    assert [q.id for q in dots.pads()] == ["A.1.2#1", "A.1.2#2"]
    # two parts of one name are two parts: the middle of the first one is between its own pads
    pl.ports = ["R1.1#1"]
    assert P.place(pl)[0].edge == "right edge"


def test_layers_changed_in_the_dialog(tmp_path):
    """A copper layer taken out of the stackup or a file taken out of the list: no port, no error."""
    bottom = _part("R2", 120, 105, _pad(1, 0, 0, 1, 1, "RF", layers='"B.Cu"'), layer="B.Cu")
    pl = _plan(tmp_path, R1, bottom, _track(120, 105, 125, 105, "RF", layer="B.Cu"), planes=(("In2.Cu", "GND"),))
    assert _one(pl, "R2.1").edge == "left edge"
    pl.stackup.layers = pl.stackup.layers[:-2]
    assert "its copper layer is not loaded" in _one(pl, "R2.1").reason
    pl = _plan(tmp_path, R1, bottom)
    pl.files = [f for f in pl.files if f.layer != 1]
    assert [q.id for q in pl.pads()] == ["R2.1"]


def test_static_designs_get_no_ports(tmp_path):
    p = Project()
    d = p.designs[0]
    d.settings["SolutionType"] = "Electrostatic"
    rep = B.build(p, d, _plan(tmp_path, R1, ports=["R1.1"]))
    assert not d.excitations and "no Lumped Ports" in rep.ports_not_made[0]["reason"]


def test_dialog(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from hertzon.gui.pcb_import_dialog import PcbImportDialog
    app = QApplication.instance() or QApplication([])  # noqa: F841
    through = _part("J2", 130, 105, _pad(1, 0, 0, 2, 2, "RF", "circle", "thru_hole", "(drill 1)", '"*.Cu"'))
    pl = _plan(tmp_path, R1, _connector(), through,
               _track(102, 115, 119, 115, "RF"))
    assert pl.pads()

    class Doc:
        project = Project()
        design = project.designs[0]

    dlg = PcbImportDialog(None, Doc, [str(tmp_path / "p.kicad_pcb")])
    rows = {dlg.pads.item(k, 0).text(): dlg.pads.item(k, 0) for k in range(dlg.pads.rowCount())}
    assert list(rows) == ["J1.1", "J1.2#1", "J1.2#2", "J2.1", "R1.1", "R1.2"]
    assert dlg.plan.ports == [] and dlg.reference.currentText() == "GND"
    assert not rows["J2.1"].flags() & Qt.ItemIsUserCheckable and "for a port between the two" in rows["J2.1"].toolTip()
    rows["R1.2"].setCheckState(Qt.Checked)
    rows["J1.1"].setCheckState(Qt.Checked)
    text = dlg.report.toPlainText()
    assert dlg.plan.ports == ["R1.2", "J1.1"] and len(dlg.view.ports) == 2
    assert "R1.2 (SIG): from F.Cu to GND on In1.Cu, left edge" in text and "opposite to its track" in text
    dlg.port_filter.setText("sig")
    assert [t for t, it in rows.items() if not dlg.pads.isRowHidden(it.row())] == ["R1.2"]
    dlg.resize(1400, 850)
    dlg.show()
    app.processEvents()
    dlg.grab().save(os.environ.get("HZ_SHOT") or str(tmp_path / "ports.png"))
    closed = []
    dlg.finished.connect(closed.append)
    for w in (dlg.port_filter, dlg.nets):                     # Enter in a field does not start the import
        w.setFocus()
        QTest.keyClick(w, Qt.Key_Return)
    assert not closed and dlg.isVisible()
    dlg.reference.setCurrentText("SIG")
    assert "CHECK R1.2 (SIG): no port, it is on the reference net SIG" in dlg.report.toPlainText()
    dlg.nets.setText("GND, RF")                       # R1.2 is not imported any more: out of the list
    dlg._update()
    assert dlg.plan.ports == ["J1.1"] and dlg.pads.rowCount() == 5
    dlg.nets.setText("")                              # and back with its check mark
    dlg._update()
    assert dlg.plan.ports == ["R1.2", "J1.1"]
    dlg._clear()
    assert dlg.pads.rowCount() == 0 and not dlg.pads.isEnabled()
    dlg.close()


# ---- ports between two pads --------------------------------------------------------------------------------------
PAIR = ("R1.1", "R1.2")


def _two(shape="rect", w=1, h=1.2, angle=0, more="", layer="F.Cu"):
    k = {"more": more, "layers": f'"{layer}"', "angle": angle}
    return _part("R1", 120, 115, _pad(1, -1, 0, w, h, "RF", shape, **k), _pad(2, 1, 0, w, h, "SIG", shape, **k),
                 angle=angle, layer=layer)


def _sig_zone(*pts):
    """A filled zone of SIG on the top."""
    pts = " ".join(f"(xy {x} {y})" for x, y in pts)
    return (f'(zone (net 3) (net_name "SIG") (layer "F.Cu") (hatch edge 0.5) (min_thickness 0.2) (fill yes) '
            f'(polygon (pts {pts})) (filled_polygon (layer "F.Cu") (pts {pts})))')


@pytest.mark.parametrize("solid", [False, True])
@pytest.mark.parametrize("layer, shape, w, angle, length, width, area", [
    ("F.Cu", "rect", 1, 0, 1, 1.2, 1.2), ("F.Cu", "rect", 1, 37, 1, 1.2, 1.2), ("B.Cu", "oval", 1.4, 0, 0.6, 0.6, None),
    ("F.Cu", "circle", 1.2, 37, 0.8, 0.6, None)])
def test_port_between_two_pads(tmp_path, solid, layer, shape, w, angle, length, width, area):
    """A flat sheet that fills the gap between the pads, also where they are round, and touches both."""
    p = Project()
    d = p.designs[0]
    pl = _plan(tmp_path, _two(shape, w, 1.2, angle, layer=layer), arcs=True, ports=[PAIR])
    if solid:
        for i in pl.stackup.copper():
            pl.stackup.layers[i].representation = S.SOLID
    rep = B.build(p, d, pl)
    assert rep.made["ports"] == 1 and not [t for t in rep.warnings if "R1" in t]
    q = rep.ports[0]
    assert (q["pad"], q["to_pad"], q["net"], q["to_net"], q["layer"]) == ("R1.1", "R1.2", "RF", "SIG", layer)
    assert q["length_mm"] == pytest.approx(length, abs=2e-5) and q["width_mm"] == pytest.approx(width, abs=2e-5)
    r = P.place(pl)[0]
    a, b = global_points(d, d.excitations[0], "IntegrationLine", d.evaluator(p))
    assert math.dist(a, b) * 1e3 == pytest.approx(length, abs=2e-5) and a[2] == b[2]
    from shapely.geometry import Point
    assert r.to.shape.distance(Point(r.line[0])) < 1e-9 and r.pad.shape.distance(Point(r.line[1])) < 1e-9    # to pad 1
    import gmsh
    made = _build(d, p)
    face = made[q["object"]]
    assert [t[0] for t in face] == [2]                      # one face, on the side of the pads towards the board
    x0, y0, z0, x1, y1, z1 = gmsh.model.occ.getBoundingBox(*face[0])
    top = {o: _bbox(made[o]) for o in made if o.startswith("F_Cu_" if layer == "F.Cu" else "B_Cu_")}
    zs = [z for bb in top.values() for z in (bb[2], bb[5])]
    assert (z0 + z1) / 2 == pytest.approx(min(zs) if layer == "F.Cu" else max(zs), abs=2e-7)       # the box is 1e-7 larger
    from shapely import union_all
    from shapely.geometry import Polygon
    want = Polygon(r.sheet).difference(union_all([r.pad.shape, r.to.shape])).area
    assert gmsh.model.occ.getMass(*face[0]) == pytest.approx(area * 1e-6 if area else want, rel=5e-3)


def test_copper_beside_and_around_the_gap(tmp_path):
    """The port takes the free part of the gap and keeps away from other copper."""
    r = _one(_plan(tmp_path, _two(), _track(119.8, 114.5, 120.2, 114.5, "VCC", 0.1)), PAIR)  # at the side of the gap
    assert r.width == pytest.approx(0.93e-3) and "narrower" in r.note                        # 1.05 less a margin of 0.12
    assert max(y for _, y in r.sheet) == pytest.approx(-0.11467)
    r = _one(_plan(tmp_path, _two(), _track(119, 114.45, 120, 114.45, "RF", 0.1)), PAIR)     # a track of pad 1 beside it
    assert "narrower" in r.note and not r.reason
    r = _one(_plan(tmp_path, _two(), _sig_zone((119.8, 110), (125, 110), (125, 120), (119.8, 120))), PAIR)
    assert math.dist(*r.line) == pytest.approx(0.2e-3) and r.width == pytest.approx(1.2e-3)   # at the zone
    assert "0.2 of 1 mm" in r.note
    # copper that only touches the side of the gap would short the port, too
    r = _one(_plan(tmp_path, _two(), _track(120, 114.3, 120, 114.35, "VCC", 0.1)), PAIR)
    assert r.width == pytest.approx(1.08e-3) and "narrower" in r.note
    # a zone of the net of pad 2 that does not reach the pad is other copper
    r = _one(_plan(tmp_path, _two(), _sig_zone((119.8, 114), (120.2, 114), (120.2, 114.6), (119.8, 114.6))), PAIR)
    assert math.dist(*r.line) == pytest.approx(1e-3) and "narrower" in r.note
    # a net filter that leaves the track out of the import leaves it out of the gap
    pl = _plan(tmp_path, _two(), _track(120, 110, 120, 120, "VCC"))
    assert "copper of VCC in the gap" in _one(pl, PAIR).reason
    pl.nets = ["RF", "SIG"]
    assert not _one(pl, PAIR).reason


def _leads(ref, pitch, d=1.0, shape="circle", nets=("RF", "SIG"), y=115):
    """A part with two pins through the board."""
    return _part(ref, 120, y, *(_pad(k + 1, (k - 0.5) * pitch, 0, d, d, n, shape, "thru_hole", "(drill 0.5)", '"*.Cu"') for k, n in enumerate(nets)))


@pytest.mark.parametrize("items, pair, why", [
    ((_part("R1", 120, 115, _pad(1, -1, 0, 1, 1, "RF"), _pad(2, 1, 0, 1, 1, "RF")),), PAIR, "both pads are on the net RF"),
    ((_part("R1", 120, 115, _pad(1, -1, -1.5, 1, 1, "RF"), _pad(2, 1, 1.5, 1, 1, "SIG")),), PAIR, "do not face each other"),
    ((_part("R1", 120, 115, _pad(1, -1, -.4, 1, 1, "RF"), _pad(2, 1, .4, 1, 1, "SIG")),), PAIR, "less than half"),
    ((_part("R1", 120, 115, _pad(1, -1, 0, 1, 1, "RF"), _pad(2, 1, 0, 1, 1, "SIG", layers='"B.Cu"')),), PAIR,
     "on different layers"),
    ((_part("R1", 118, 115, _pad(1, 0, 0, 1, 1, "RF")), _part("R2", 121, 115, _pad(1, 0, 0, 1, 1, "SIG"))),
     ("R1.1", "R2.1"), "different parts"),
    # pins through the board, copper between them on every layer
    ((_leads("R1", 2), *(_track(120, 112, 120, 118, "VCC", layer=k) for k in ("F.Cu", "In2.Cu", "B.Cu"))), PAIR, "copper of VCC in the gap"),
    ((_two(), _track(118, 114.5, 122, 114.5, "VCC", 0.1)), PAIR, "copper of VCC joins the two pads"),
    ((_two(), _track(120, 114.5, 120, 115.5, "RF")), PAIR, "copper of RF in the gap"),  # its net, but not on the pad
    ((_two(), '(via (at 120 115) (size 1.2) (drill 0.9) (layers "F.Cu" "B.Cu") (remove_unused_layers yes) '
              '(keep_end_layers no) (net 1))'), PAIR, "a plated hole goes through the gap"),
    # copper of pad 2 around a track that joins it to pad 1
    ((_two(), _sig_zone((119.6, 114.3), (122, 114.3), (122, 115.8), (119.6, 115.8)), _track(119, 115, 120, 115, "RF", 0.2)), PAIR,
     "joins the two pads"),
])
def test_no_port_between_pads(tmp_path, items, pair, why):
    p = Project()
    d = p.designs[0]
    rep = B.build(p, d, _plan(tmp_path, *items, ports=[pair]))
    assert why in rep.ports_not_made[0]["reason"] and rep.ports_not_made[0]["to_pad"] == pair[1]
    assert not d.excitations and any(f"{pair[0]} to {pair[1]}" in t for t in rep.warnings)


def _via_pads(*at):
    """Pads of vias of another net on the top."""
    return "".join(f'(via (at {x} {y}) (size 0.5) (drill 0.2) (layers "F.Cu" "B.Cu") (net 4))' for x, y in at)


@pytest.mark.parametrize("items, length, width, where, trimmed", [
    # a pour of the net of pad 2 up to the clearance around one half of pad 1
    ((_part("R1", 120, 115, _pad(1, 0, -1.5, 3, 1, "RF"), _pad(2, 0, 1.5, 3, 1, "SIG")),
      _sig_zone((120.3, 114.25), (122, 114.25), (122, 117), (118, 117), (118, 116.2), (119, 116.2))), 0.15, 1.05, (120.9, 114.07), False),
    # vias of other nets between the pads of a wide shunt
    ((_part("R1", 120, 115, _pad(1, -2.5, 0, 2, 5, "RF"), _pad(2, 2.5, 0, 2, 5, "SIG")), _via_pads((119, 113.4), (120.6, 113.2), (
        120, 116.6))), 3.0, 2.15, (120, 115), False),
    # a pad on its corner, a track with a round end in the middle, a pad of free form: copper is cut back
    ((_part("R1", 120, 115, _pad(1, -1, 0, 1, 1, "RF"), _pad(2, 1, 0, 1, 1, "SIG", angle=45)),), 1.05, 0.45, (120, 115), True),
    ((_two(), _track(119, 115, 120, 115, "RF", 0.2)), 1.0, 0.4, (120, 115.35), False),
    ((_part("R1", 120, 115, _pad(1, -1.43, -.39, .43, .43, "RF", "custom", "smd", "(options (clearance outline) (anchor "
            "rect)) (primitives (gr_poly (pts (xy 0.12 0.28) (xy 0.33 -0.18) (xy -0.73 0.55)) (width 0.1) (fill yes)))"),
            _pad(2, 1.43, -.3, 1.27, 1.05, "SIG", "oval")),), 2.45, 0.5, (119.7, 114.7), True),
    # copper of pad 2 in front of other copper
    ((_two(), _sig_zone((119.8, 113.8), (121.5, 113.8), (121.5, 114.6), (121.2, 114.6), (121.2, 114.1), (119.9, 114.1),
                        (119.9, 116), (119.8, 116)), _track(120.25, 114.5, 120.25, 115.5, "VCC", 0.1)), 0.2, 0.95, (119.6, 115), False),
    # a via of pad 2 between the pads; a track that leaves pad 1 into the gap and turns there
    ((_two(), '(via (at 120.2 115.05) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 3))'), 1.0, 0.273, (120, 114.57), False),
    ((_part("R1", 120, 115, _pad(1, -1.55, 0, 1.3, 1.75, "RF"), _pad(2, 1.55, 0, 1.3, 1.75, "SIG")), _track(118.45, 115.02, 119.6, 115.02, "RF", 0.25),
      _track(119.6, 115.02, 119.72, 115.14, "RF", 0.25), _track(119.72, 115.14, 119.72, 118, "RF", 0.25)), 1.14, 0.767, (120.33, 115.39), True),
    # a part turned by 45° over the clearance between two areas that is not turned
    ((_part("R1", 120, 115, _pad(1, -1, 0, 1, 1.2, "RF", angle=45), _pad(2, 1, 0, 1, 1.2, "SIG", angle=45), angle=45), _sig_zone(
        (120.2, 110), (125, 110), (125, 120), (120.2, 120)), _track(119.3, 113.5, 119.3, 117.5, "RF", 0.8)), 0.4, 0.9, (119.9, 114.9), False),
])
def test_port_beside_the_straight_way(tmp_path, items, length, width, where, trimmed):
    """Copper that leaves less than half of the straight gap free: the port goes where the copper of the two pads comes close,
    as a rectangle that touches both over its whole width, so that the planar solver takes it."""
    from shapely.geometry import Polygon
    p = Project()
    d = p.designs[0]
    d.settings["SolutionType"] = "Planar MoM"
    pl = _plan(tmp_path, *items, ports=[PAIR])
    rep = B.build(p, d, pl)
    assert rep.made["ports"] == 1, rep.warnings
    q, r = rep.ports[0], P.place(pl)[0]
    assert q["length_mm"] == pytest.approx(length, rel=0.12) and q["width_mm"] == pytest.approx(width, rel=0.12)
    middle = Polygon(r.sheet).centroid
    assert math.dist((middle.x * 1e3, -middle.y * 1e3), where) < 0.25
    assert any("beside the straight way" in t and ("left out" in t) is trimmed for t in rep.warnings)
    _joined(p, d, q)


def _joined(p, d, q, layer=-1):
    """The planar solver takes the port q: a rectangle on an interface (from the lowest one) whose two ends lie on different copper."""
    from shapely.geometry import LineString, Polygon
    from hertzon.solver.planar import extract
    m = extract(p, d, d.evaluator(p), 1e9, finite=True)
    k = sorted(m.metal)[layer]
    metal, port = m.metal[k], m.ports[0]
    assert port["gap"] * 1e3 == pytest.approx(q["length_mm"], abs=1e-4) and port["interface"] == k
    a, n = (np.array(port[k]) for k in ("ref", "dir"))
    t = np.array([-n[1], n[0]]) * port["width"] / 2
    ends = [LineString([a + s * n - t, a + s * n + t]) for s in (0, port["gap"])]
    gap = Polygon([*ends[0].coords, *list(ends[1].coords)[::-1]])
    touched = [[g for g in metal.geoms if g.buffer(2e-7).covers(e)] for e in ends]
    assert all(len(g) == 1 for g in touched) and touched[0][0] is not touched[1][0]
    assert metal.intersection(gap).area < 1e-3 * gap.area


@pytest.mark.parametrize("items, layer, k, length, width, trimmed", [
    ((_leads("R1", 5, d=2),), "F.Cu", -1, 3.42, 1.0, True),                                                 # round pads
    ((_leads("R1", 5, d=2, shape="rect"),), "F.Cu", -1, 3.0, 2.0, False),
    ((_leads("R1", 5, d=2), _track(120, 110, 120, 120, "VCC")), "B.Cu", 0, 3.42, 1.0, True),          # a track between them on the top
    ((_leads("R1", 5, d=2), _track(120, 114.5, 120, 110, "VCC")), "B.Cu", 0, 3.42, 1.0, True),        # the wider place
    ((_leads("R1", 5, d=2), _track(120, 110, 120, 120, "VCC"), _track(120, 110, 120, 120, "VCC", layer="B.Cu")), "In2.Cu", 1, 3.42, 1.0, True),
    # one pin through the board and a pad on the top or below
    ((_part("R1", 120, 115, _pad(1, -1.5, 0, 1, 1, "RF"), _pad(2, 1.5, 0, 2, 2, "SIG", "circle", "thru_hole", "(drill 1)", '"*.Cu"')),), "F.Cu", -1, 1.6, 1.0, True),
    ((_part("R1", 120, 115, _pad(1, -1.5, 0, 1, 1, "RF", layers='"B.Cu"'), _pad(2, 1.5, 0, 2, 2, "SIG", "circle", "thru_hole", "(drill 1)", '"*.Cu"')),), "B.Cu", 0,
     1.6, 1.0, True),
])
def test_port_between_pins_through_the_board(tmp_path, items, layer, k, length, width, trimmed):
    """A part with leads gets its port on the outer layer that has the wider place, else on an inner one. The report names it: its leads
    are not in the model."""
    p = Project()
    d = p.designs[0]
    d.settings["SolutionType"] = "Planar MoM"
    rep = B.build(p, d, _plan(tmp_path, *items, ports=[PAIR]))
    assert rep.made["ports"] == 1, rep.warnings
    q = rep.ports[0]
    assert q["layer"] == layer and (q["length_mm"], q["width_mm"]) == (pytest.approx(length, rel=0.12), pytest.approx(width, rel=0.12))
    assert any("left out" in t for t in rep.warnings) is trimmed
    assert any(t.startswith("Parts with leads: R1. ") for t in rep.warnings) is (items[0].count("thru_hole") == 2)
    _joined(p, d, q, k)


def _ring(net, *more, w=0.4):
    """Copper of another net that runs through between the pads and round the part."""
    at = [(120, 112), (120, 118), (125, 118), (125, 112), (120, 112)]
    return (*(_track(*a, *b, net, w) for a, b in zip(at, at[1:])), *more)


@pytest.mark.parametrize("solid", [False, True])
def test_port_over_an_area_between_the_pads(tmp_path, solid):
    """A ground area that runs through under the part: it is left out there, says the report, and stays in one piece."""
    from shapely import union_all
    from shapely.geometry import Polygon
    p = Project()
    d = p.designs[0]
    pl = _plan(tmp_path, _two(), *_ring("GND"), ports=[PAIR])
    if solid:
        for i in pl.stackup.copper():
            pl.stackup.layers[i].representation = S.SOLID
    rep = B.build(p, d, pl)
    q, r = rep.ports[0], P.place(pl)[0]
    assert (q["length_mm"], q["width_mm"]) == (pytest.approx(1.0), pytest.approx(1.2))
    assert sum("copper of GND runs through between the pads and is left out under the part (0.58 mm²)" in t for t in rep.warnings) == 1
    made = _build(d, p)
    import gmsh
    occ = gmsh.model.occ
    copper = [t for o in made if o.startswith("F_Cu_") for t in made[o]]
    assert len(copper) == 3 and not rep.ports_not_made                                      # two pads and one piece of ground
    port = occ.copy(made[q["object"]])
    left, _ = occ.fragment(port, occ.copy(copper))                                          # it touches the pads only
    whole = union_all([g for g in pl.copper(pl.copper_files()[1])]).difference(Polygon(r.clear)).area
    assert sum(occ.getMass(*t) for t in copper) == pytest.approx(whole * (35e-6 if solid else 1), rel=1e-3)
    assert occ.getMass(*made[q["object"]][0]) == pytest.approx(1.2e-6, rel=1e-3) and left
    assert Polygon(r.clear).bounds[3] - Polygon(r.clear).bounds[1] == pytest.approx(1.44e-3)     # free beside the port, too


@pytest.mark.parametrize("items, why", [
    ((_two(), _track(120, 112, 120, 118, "VCC")), "copper of VCC in the gap"),                       # a track, it would be cut in two
    ((_two(), *_ring("GND", _via_pads((120, 115)))), "in the gap"),                                      # a via in it
    ((_part("R1", 120, 115, _pad(1, -1, 0, 1, 1.2, "RF"), _pad(2, 1, 0, 1, 1.2, "SIG"), _pad(3, 0, 0, 0.5, 1, "GND")), *_ring("GND")),
     "copper of GND in the gap"),                                                                       # a pad of the part
])
def test_copper_between_the_pads_that_has_to_stay(tmp_path, items, why):
    r = _one(_plan(tmp_path, *items), PAIR)
    assert why in r.reason and not r.sheet and not r.clear


def test_names_of_a_pair(tmp_path):
    pl = _plan(tmp_path, _two(), planes=(), ports=[PAIR, PAIR, ("R1.2", "R1.1")])      # no plane, no reference net
    first, again = P.place(pl)
    assert not first.reason and "have a port already" in again.reason
    pl = _plan(tmp_path, _two(), _track(120, 110, 120, 120, "VCC"), ports=[PAIR, ("R1.2", "R1.1")])
    assert all("copper of VCC" in r.reason for r in P.place(pl))                   # there is no port yet
    two = "two different pads"
    for bad, why in ((("R1.1", "R1.1"), two), (("R1.1",), two), (("R1.1", "R1.3"), "R1 has")):
        pl.ports = [bad]
        with pytest.raises(ValueError, match=why):
            P.place(pl)


def test_dialog_port_between_pads(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QItemSelectionModel, Qt
    from PySide6.QtWidgets import QApplication

    from hertzon.gui.pcb_import_dialog import PcbImportDialog
    app = QApplication.instance() or QApplication([])  # noqa: F841
    _plan(tmp_path, _two(), _connector(), _leads("C1", 5, d=2, nets=("GND", "VCC"), y=108))

    class Doc:
        project = Project()
        design = project.designs[0]

    def select(*names):
        t = dlg.pads
        t.clearSelection()
        for k in range(t.rowCount()):
            if t.item(k, 0).text() in names:
                t.selectionModel().select(t.model().index(k, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)

    dlg = PcbImportDialog(None, Doc, [str(tmp_path / "p.kicad_pcb")])
    n = dlg.pads.rowCount()
    assert not dlg.between.isEnabled()
    select("R1.1")
    assert not dlg.between.isEnabled()
    select("R1.1", "R1.2")
    assert dlg.between.isEnabled()
    dlg.between.click()
    assert dlg.plan.ports == [PAIR] and dlg.pads.rowCount() == n + 1 and len(dlg.view.ports) == 1
    row = dlg.pads.item(0, 0)
    assert row.text() == "R1.1 to R1.2" and row.checkState() == Qt.Checked and dlg.pads.item(0, 1).text() == "RF, SIG"
    assert "R1.1 to R1.2 (RF to SIG): on F.Cu across the gap" in dlg.report.toPlainText()
    row.setCheckState(Qt.Unchecked)
    assert dlg.plan.ports == [] and not dlg.view.ports
    select("R1.1", "R1.2")
    dlg.between.click()                                       # again: checked, not a second row
    assert dlg.plan.ports == [PAIR] and dlg.pads.rowCount() == n + 1 and dlg.pads.item(0, 0).checkState() == Qt.Checked
    select("C1.1", "C1.2")                                    # pins through the board
    dlg.between.click()
    assert dlg.plan.ports == [PAIR, ("C1.1", "C1.2")] and "C1.1 to C1.2 (GND to VCC): on F.Cu across the gap" in dlg.report.toPlainText()
    row = dlg.pads.item(1, 0)
    assert row.text() == "C1.1 to C1.2" and row.checkState() == Qt.Checked and dlg.pads.item(1, 2).text() == "through"
    row.setCheckState(Qt.Unchecked)
    dlg.pairs.pop()
    dlg.nets.setText("GND, RF")                               # a pad that is not imported takes the pair along
    dlg._update()
    assert dlg.plan.ports == [] and dlg.pads.item(0, 0).text() != "R1.1 to R1.2"
    dlg.nets.setText("")
    dlg._update()
    assert dlg.plan.ports == [PAIR]
    dlg.resize(1400, 850)
    dlg.show()
    app.processEvents()
    dlg.grab().save(os.environ.get("HZ_SHOT2") or str(tmp_path / "pair.png"))
    dlg._clear()                                              # another board can have pads of the same names
    dlg.add_paths([str(tmp_path / "p.kicad_pcb")])
    assert dlg.plan.ports == [] and dlg.pads.rowCount() == n
    dlg.close()


def test_mcp(tmp_path, monkeypatch):
    from test_mcp_more import call, error

    from hertzon.mcp import tools
    from hertzon.mcp.protocol import Server
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HERTZON_MCP_MODE", "file")
    tools.S.default_path = None
    tools.S.designs.clear()
    srv = Server("hertzon", "test", tools.INSTRUCTIONS, tools.TOOLS)
    call(srv, "create_project", path=str(tmp_path / "b.hzn"))
    _plan(tmp_path, R1, _connector())
    board = str(tmp_path / "p.kicad_pcb")
    assert "R1 has R1.1, R1.2" in error(srv, "import_pcb", files=[board], ports=["R1.3"])
    r = call(srv, "import_pcb", files=[board], ports=["R1.1", "J1.1"], reference_net="GND")
    assert [(q["pad"], q["edge"], q["number"]) for q in r["ports"]] == [("R1.1", "right edge", 1)]
    assert r["ports_not_made"][0]["pad"] == "J1.1" and "geometry_errors" not in r
    r = call(srv, "import_pcb", files=[board], ports=["R1.1", ["R1.1", "R1.2"]])
    assert [(q["pad"], q.get("to_pad"), q["number"]) for q in r["ports"]] == [("R1.1", None, 1), ("R1.1", "R1.2", 2)]
    assert "geometry_errors" not in r
    (tmp_path / "g").mkdir()
    (tmp_path / "g" / "a.gtl").write_text("%FSLAX24Y24*%\n%MOMM*%\n%ADD10C,1*%\nD10*\nX0Y0D03*\nM02*\n")
    assert "needs a KiCad board" in error(srv, "import_pcb", files=[str(tmp_path / "g")], ports=["R1.1"])
