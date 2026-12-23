"""Import of a KiCad board (.kicad_pcb): copper with nets, holes, outline and stackup from the board file.

The board below is written by hand so that every area is known. Four copper layers with a stackup; a track, an
arc, pads of the usual shapes on a turned footprint, a filled zone with a cut-out, a zone without a fill, a
through and a blind via, a plated slot, a non-plated hole and a round cut-out in the outline."""
import math
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))

pytest.importorskip("kicad_prism_geometry")

import shapely  # noqa: E402
from test_pcb_import import _area, _bbox, _build  # noqa: E402

from hertzon.model.design import Project  # noqa: E402
from hertzon.pcbimport import board as B  # noqa: E402
from hertzon.pcbimport import kicad as K  # noqa: E402

MM2 = 1e-6
STACKUP = """(setup (stackup
  (layer "F.SilkS" (type "Top Silk Screen"))
  (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))
  (layer "F.Cu" (type "copper") (thickness 0.035))
  (layer "dielectric 1" (type "prepreg") (thickness 0.2) (material "RO4450F") (epsilon_r 3.52) (loss_tangent 0.004))
  (layer "In1.Cu" (type "copper") (thickness 0.0175))
  (layer "dielectric 2" (type "core") (thickness 1) (material "FR4") (epsilon_r 4.4) (loss_tangent 0.02))
  (layer "In2.Cu" (type "copper") (thickness 0.0175))
  (layer "dielectric 3" (type "prepreg") (thickness 0.2) (material "RO4450F") (epsilon_r 3.52) (loss_tangent 0.004))
  (layer "B.Cu" (type "copper") (thickness 0.035))
  (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01)))
  (pad_to_mask_clearance 0))"""

BOARD = """(kicad_pcb (version 20241229) (generator "pcbnew") (generator_version "9.0")
 (general (thickness 1.525))
 (paper "A4")
 (layers (0 "F.Cu" signal) (4 "In1.Cu" power) (6 "In2.Cu" signal) (2 "B.Cu" signal)
  (5 "F.SilkS" user) (1 "F.Mask" user) (3 "B.Mask" user) (25 "Edge.Cuts" user) (35 "F.Fab" user))
 %(setup)s
 (net 0 "") (net 1 "GND") (net 2 "/RF/IN") (net 3 "VCC")
 (footprint "test:part" (layer "F.Cu") (uuid "00000000-0000-0000-0000-000000000001") (at 120 110 90)
  (property "Reference" "U1" (at 0 -3 90) (layer "F.SilkS") (uuid "00000000-0000-0000-0000-000000000002")
   (effects (font (size 1 1) (thickness 0.15))))
  (pad "1" smd rect (at -4 0 90) (size 2 1) (layers "F.Cu") (net 2 "/RF/IN")
   (uuid "00000000-0000-0000-0000-000000000003"))
  (pad "2" smd roundrect (at 0 0 90) (size 2 1) (layers "F.Cu") (roundrect_rratio 0.25) (net 3 "VCC")
   (uuid "00000000-0000-0000-0000-000000000004"))
  (pad "3" thru_hole oval (at 5 0 90) (size 3 2) (drill oval 2 1) (layers "*.Cu") (net 1 "GND")
   (uuid "00000000-0000-0000-0000-000000000005"))
  (pad "" np_thru_hole circle (at 8 0 90) (size 1.5 1.5) (drill 1.5) (layers "*.Cu")
   (uuid "00000000-0000-0000-0000-000000000006")))
 (gr_rect (start 100 100) (end 140 130) (stroke (width 0.05) (type default)) (fill no) (layer "Edge.Cuts")
  (uuid "00000000-0000-0000-0000-000000000007"))
 (gr_circle (center 135 105) (end 137 105) (stroke (width 0.2) (type default)) (fill no) (layer "Edge.Cuts")
  (uuid "00000000-0000-0000-0000-000000000008"))
 (segment (start 102 125) (end 112 125) (width 0.5) (layer "F.Cu") (net 2)
  (uuid "00000000-0000-0000-0000-000000000009"))
 (arc (start 112 125) (mid 114.1213203 124.1213203) (end 115 122) (width 0.5) (layer "F.Cu") (net 2)
  (uuid "00000000-0000-0000-0000-00000000000a"))
 (via (at 104 104) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net 1)
  (uuid "00000000-0000-0000-0000-00000000000b"))
 (via blind (at 102 125) (size 0.6) (drill 0.3) (layers "F.Cu" "In1.Cu") (net 2)
  (uuid "00000000-0000-0000-0000-00000000000c"))
 (zone (net 1) (net_name "GND") (layer "B.Cu") (uuid "00000000-0000-0000-0000-00000000000d") (hatch edge 0.5)
  (connect_pads (clearance 0.2)) (min_thickness 0.2) (filled_areas_thickness no) (fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))
  (polygon (pts (xy 101 101) (xy 111 101) (xy 111 111) (xy 101 111)))
  (filled_polygon (layer "B.Cu") (pts (xy 101 101) (xy 111 101) (xy 111 111) (xy 101 111) (xy 101 109)
   (xy 107 109) (xy 109 109) (xy 109 107) (xy 107 107) (xy 107 109) (xy 101 109))))
 (zone (net 3) (net_name "VCC") (layer "In2.Cu") (uuid "00000000-0000-0000-0000-00000000000e") (hatch edge 0.5)
  (connect_pads (clearance 0.2)) (min_thickness 0.2) (fill (thermal_gap 0.5) (thermal_bridge_width 0.5))
  (polygon (pts (xy 101 101) (xy 111 101) (xy 111 111) (xy 101 111))))
)
"""


def _file(tmp_path, setup=STACKUP, text=BOARD) -> Path:
    f = tmp_path / "rf.kicad_pcb"
    f.write_text(text % {"setup": setup}, encoding="utf-8")
    return f


def _plan(f, segments=360):
    files, job, jn = B.load([f], segments=segments)
    assert not [x.error for x in files if x.error]
    return B.plan(files, job, jn, segments=segments)


def test_copper_nets_holes_and_outline(tmp_path):
    pl = _plan(_file(tmp_path))
    cu = pl.copper_files()
    assert [cu[k].name for k in (1, 2, 3, 4)] == [f"rf.kicad_pcb: {n}" for n in ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")]
    top = {n: g.area / MM2 for n, g in cu[1].nets.items()}
    track = 10 * 0.5 + 3 * math.pi / 2 * 0.5 + math.pi * 0.25 ** 2          # line, quarter circle, two half ends
    via = math.pi * 0.3 ** 2 - (math.pi * 0.25 ** 2 + _strip(0.3, 0.25)) / 2     # the blind via beside the track end
    assert top["/RF/IN"] == pytest.approx(track + via + 2 * 1, rel=2e-3)
    assert top["VCC"] == pytest.approx(2 * 1 - (4 - math.pi) * 0.25 ** 2, rel=1e-4)
    slot_pad = 1 * 2 + math.pi * 1 ** 2
    assert top["GND"] == pytest.approx(slot_pad + math.pi * 0.4 ** 2, rel=1e-4)
    # the zone comes with its hole although the file draws it as one line with a cut-in
    gnd = cu[4].nets["GND"]
    zone = next(p for p in B.G.polygons_of(gnd) if p.area > 50 * MM2)
    assert len(zone.interiors) == 1 and zone.area / MM2 == pytest.approx(100 - 4, rel=1e-6)
    # Y up, as KiCad plots: pad 1 lies 4 mm below the footprint's origin on the turned part
    pad = max(B.G.polygons_of(cu[1].nets["/RF/IN"]), key=lambda p: p.centroid.x)
    assert (pad.centroid.x * 1e3, pad.centroid.y * 1e3) == pytest.approx((120, -114), abs=1e-6)
    assert pad.bounds[2] - pad.bounds[0] == pytest.approx(1e-3, abs=1e-9)      # pad angles are absolute
    # outline: the centre of the line, the circle is a cut-out
    shape = pl.board_shape()
    assert len(shape) == 1 and shape[0].area / MM2 == pytest.approx(40 * 30 - math.pi * 4, rel=1e-4)
    assert shape[0].bounds == pytest.approx((0.1, -0.13, 0.14, -0.1), abs=1e-9)
    holes = sorted((h.plated, d.drill.span, round(h.d * 1e3, 3), h.slot, h.net) for d in pl.drills() for h in d.drill.holes)
    assert holes == [(False, (1, 4), 1.5, False, ""), (True, (1, 2), 0.3, False, "/RF/IN"),
                     (True, (1, 4), 0.4, False, "GND"), (True, (1, 4), 1.0, True, "GND")]


def _strip(r: float, h: float) -> float:
    """Area of a circle of radius r between y = -h and y = h."""
    return 2 * (h * math.sqrt(r * r - h * h) + r * r * math.asin(h / r))


def test_stackup_of_the_board(tmp_path):
    pl = _plan(_file(tmp_path))
    st = pl.stackup
    assert st.source == "KiCad board rf.kicad_pcb"
    assert [(L.name, L.kind, L.thickness) for L in st.layers] == [
        ("F.Cu", "Copper", "35um"), ("F.Cu/In1.Cu", "Dielectric", "0.2mm"), ("In1.Cu", "Copper", "17.5um"),
        ("In1.Cu/In2.Cu", "Dielectric", "1mm"), ("In2.Cu", "Copper", "17.5um"),
        ("In2.Cu/B.Cu", "Dielectric", "0.2mm"), ("B.Cu", "Copper", "35um")]
    d1, d2 = st.layers[1], st.layers[3]
    assert (d1.permittivity, d1.loss_tangent, d1.subtype, d1.file_material) == ("3.52", "0.004", "Prepreg", "RO4450F")
    assert (d2.permittivity, d2.subtype) == ("4.4", "Core")
    assert any("F.Mask" in n for n in pl.notes)
    none = _plan(_file(tmp_path, setup=""))
    assert len(none.stackup.copper()) == 4 and any("has no stackup" in n and "assumed" in n for n in none.notes)


def test_import_builds_the_model(tmp_path):
    pl = _plan(_file(tmp_path))
    p = Project()
    d = p.designs[0]
    d.units = "mm"
    rep = B.build(p, d, pl)
    assert rep.made == {"substrate": 5, "F.Cu": 5, "In1.Cu": 3, "In2.Cu": 2, "B.Cu": 2, "vias": 3, "holes": 1}
    assert any("zone VCC is not filled" in w and "MISSING" in w for w in rep.warnings)
    names = {o.name.rsplit("_", 1)[0] for o in d.objects if o.group == "PCB F.Cu"}
    assert names == {"F_Cu_RF_IN", "F_Cu_VCC", "F_Cu_GND"}
    built = _build(d, p)
    for k, f in pl.copper_files().items():
        layer = pl.stackup.layers[pl.stackup.copper()[k - 1]].name
        made = sum(_area(built[o.name]) for o in d.objects if o.group == f"PCB {layer}")
        assert made == pytest.approx(f.image.geometry.area, rel=1e-3), layer
    ev = d.evaluator(p)
    vias = [_bbox(built[o.name]) for o in d.objects if o.group == B.VIA_GROUP]
    blind = next(v for v in vias if v[3] - v[0] < 0.35e-3)
    assert blind[2] == pytest.approx(ev.length("stk_In1_Cu_zs"), abs=1e-6)


def test_true_arcs(tmp_path):
    """Pads, vias and tracks of a KiCad board become arcs as the Gerber files do (#812)."""
    files, job, jn = B.load([_file(tmp_path)], arcs=True)
    pl = B.plan(files, job, jn, arcs=True)
    pr = Project()
    rep = B.build(pr, pr.designs[0], pl)
    [track] = [k for o in pr.designs[0].objects if o.name.startswith("F_Cu_RF_IN")
               for k in [o.history[0].props.get("SegmentTypes", "")] if "Line" in k and "Arc" in k]
    # via (0.6 mm, round) - straight track - arc track of 3 mm radius with a round end: no short segments are left
    kinds = track.split(",")
    assert kinds.count("Line") <= 4 and 5 <= kinds.count("Arc") <= 8
    assert rep.made["arcs"] >= 10
    built = _build(pr.designs[0], pr)
    fine = _plan(_file(tmp_path)).copper_files()[1].image.geometry.area
    made = sum(_area(built[o.name]) for o in pr.designs[0].objects if o.group == "PCB F.Cu")
    assert made == pytest.approx(fine, rel=1e-4)            # 360 segments: 5e-5 less than the circle


def test_only_some_nets(tmp_path):
    pl = _plan(_file(tmp_path))
    assert pl.net_names() == ["/RF/IN", "GND", "VCC"]
    pl.nets = ["/RF/*"]
    p = Project()
    d = p.designs[0]
    rep = B.build(p, d, pl)
    assert rep.made["F.Cu"] == 2 and rep.made["B.Cu"] == 0
    assert rep.made["vias"] == 1 and rep.made["holes"] == 1        # the blind via; the hole of no net stays
    assert any("2 other nets" in x for x in rep.not_loaded) and any("2 plated holes" in x for x in rep.not_loaded)
    pl.nets = ["NOPE"]
    with pytest.raises(ValueError, match="No net"):
        B.build(p, d, pl)


def test_copper_without_a_net_follows_the_net_it_touches(tmp_path):
    """A printed antenna is copper of the footprint without a net, joined to its pad."""
    antenna = """ (footprint "t:ant" (layer "F.Cu") (uuid "00000000-0000-0000-0000-0000000000e0") (at 128 115)
  (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 2 "/RF/IN")
   (uuid "00000000-0000-0000-0000-0000000000e1"))
  (fp_poly (pts (xy 0.4 -0.25) (xy 8 -0.25) (xy 8 0.25) (xy 0.4 0.25)) (stroke (width 0) (type solid)) (fill yes)
   (layer "F.Cu") (uuid "00000000-0000-0000-0000-0000000000e2"))))
"""
    pl = _plan(_file(tmp_path, text=BOARD.rstrip()[:-1] + antenna))
    end = shapely.Point(0.1355, -0.115)
    for nets, there in ((None, True), (["/RF/IN"], True), (["GND"], False)):
        pl.nets = nets
        assert any(p.contains(end) for p in pl.copper(pl.copper_files()[1])) == there, nets
    pl.nets = ["/RF/IN"]
    p = Project()
    rep = B.build(p, p.designs[0], pl)
    assert not any("one piece" in w for w in rep.warnings)
    assert {o.name.rsplit("_", 1)[0] for o in p.designs[0].objects if o.group == "PCB F.Cu"} == {"F_Cu_RF_IN"}


def test_folder_with_the_plotted_files_of_the_board(tmp_path):
    """The board is used once: no second set of holes from its drill file, and not KiCad's autosave copy."""
    alone = B.build(p := Project(), p.designs[0], _plan(_file(tmp_path))).made
    (tmp_path / "rf-PTH.drl").write_text("M48\n;TYPE=PLATED\nMETRIC\nT1C0.400\n%\nT1\nX104.0Y-104.0\nM30\n")
    (tmp_path / "_autosave-rf.kicad_pcb").write_text("(kicad_pcb (version", encoding="utf-8")
    pl = _plan(tmp_path)
    assert B.build(p := Project(), p.designs[0], pl).made == alone
    assert [(f.kind, f.how) for f in pl.files if f.name == "rf-PTH.drl"] == [(B.OTHER, "in the KiCad board")]


def test_nets_that_touch_are_named(tmp_path):
    """A track of another net through the filled zone (moved after the fill): one object and a warning."""
    track = """ (segment (start 105 105) (end 108 105) (width 0.3) (layer "B.Cu") (net 3)
  (uuid "00000000-0000-0000-0000-0000000000ff"))
)
"""
    p = Project()
    rep = B.build(p, p.designs[0], _plan(_file(tmp_path, text=BOARD.rstrip()[:-1] + track)))
    assert any("the nets GND, VCC are one piece" in w and "out of date" in w for w in rep.warnings)


def test_wildcards_take_brackets_as_they_are():
    pl = B.Plan([], None, nets=["D[0]", "USB_?", "GND"])
    assert pl.net_wanted("D[0]") and not pl.net_wanted("D0") and pl.net_wanted("USB_P") and not pl.net_wanted("AGND")


def test_text_unlocked_in_kicad_7_files(tmp_path):
    """KiCad 7 writes (at X Y unlocked): one such text must not lose the copper text of the board."""
    extra = """ (footprint "test:t" (layer "F.Cu") (at 130 120)
  (fp_text user "${REFERENCE}" (at 0 0.9 unlocked) (layer "F.Fab") (effects (font (size 0.5 0.5) (thickness 0.1)))
   (tstamp 1f263493-ae69-4cd1-9f84-e0b56e219447)))
 (gr_text "1" (at 125 125) (layer "In2.Cu") (tstamp 00000000-0000-0000-0000-00005fe16781)
  (effects (font (size 1 1) (thickness 0.15))))
)
"""
    pl = _plan(_file(tmp_path, text=BOARD.replace("20241229", "20221018").rstrip()[:-1] + extra))
    f = pl.copper_files()[3]
    assert not [m for m in f.image.messages if "text" in m.text]
    assert any(shapely.box(0.124, -0.126, 0.126, -0.124).contains(q) for q in f.image.polygons())


def test_unreadable_and_second_board_are_reported(tmp_path, monkeypatch):
    bad = tmp_path / "bad.kicad_pcb"
    bad.write_text("(kicad_pcb (version", encoding="utf-8")
    files, _, _ = B.load([bad])
    assert files[0].kind == B.OTHER and "cannot be read" in files[0].error
    one = _file(tmp_path)
    two = tmp_path / "second.kicad_pcb"
    two.write_text(one.read_text(encoding="utf-8"), encoding="utf-8")
    files, _, jn = B.load([one, two])
    assert jn == "rf.kicad_pcb" and any("only one KiCad board" in f.error for f in files)
    with monkeypatch.context() as m:
        m.setattr(K, "_material", lambda *a: {}["changed"])            # a document this reader does not expect
        files, _, _ = B.load([one])
        assert "cannot be read: KeyError" in files[0].error
    monkeypatch.setitem(sys.modules, "kicad_prism_geometry", None)
    assert not K.available()
    files, _, _ = B.load([one])
    assert "not installed" in files[0].error


def test_dialog(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from hertzon.gui.pcb_import_dialog import PcbImportDialog
    app = QApplication.instance() or QApplication([])  # noqa: F841

    class Doc:
        def __init__(self, p):
            self.project, self.design = p, p.designs[0]

    dlg = PcbImportDialog(None, Doc(Project()), [str(_file(tmp_path))])
    text = dlg.report.toPlainText()
    assert "F.Cu (L1): rf.kicad_pcb: F.Cu, 5 shapes" in text and "zone VCC is not filled" in text
    assert dlg.job_label.text().startswith("KiCad board: rf.kicad_pcb") and dlg.nets.isEnabled()
    assert dlg.arcs.isChecked() and dlg.plan.arcs            # true arcs are the default
    dlg.nets.setText("GND, /RF/*")
    dlg._update()
    dlg.nets.setText("GND, NET 1")
    dlg._update()
    assert dlg.plan.nets == ["GND", "NET 1"]
    dlg.nets.setText("GND /RF/*")
    dlg._update()
    assert dlg.plan.nets == ["GND", "/RF/*"] and "Nets: 2 of 3" in dlg.report.toPlainText()
    dlg.resize(1250, 820)
    dlg.show()
    app.processEvents()
    dlg.grab().save(str(tmp_path / "kicad_import.png"))
    dlg.close()


def test_mcp_import_with_nets(tmp_path, monkeypatch):
    from test_mcp_more import call, error

    from hertzon.mcp import tools
    from hertzon.mcp.protocol import Server
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))      # no live Hertzon window
    monkeypatch.setenv("HERTZON_MCP_MODE", "file")
    tools.S.default_path = None
    tools.S.designs.clear()
    srv = Server("hertzon", "test", tools.INSTRUCTIONS, tools.TOOLS)
    call(srv, "create_project", path=str(tmp_path / "b.hzn"))
    board = str(_file(tmp_path))
    assert "No net" in error(srv, "import_pcb", files=[board], nets=["NOPE"])
    r = call(srv, "import_pcb", files=[board], nets=["GND"])
    assert "geometry_errors" not in r and any("2 other nets" in x for x in r["not_loaded"])
    assert any("true arcs" in x for x in r["report"])       # the default
    names = [o["name"] for o in call(srv, "get_project")["objects"]]
    assert "F_Cu_GND_1" in names and not any("VCC" in n or "RF_IN" in n for n in names)
