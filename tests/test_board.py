"""The board of a circuit design (model/board.py): placement, ratsnest, overlaps, the 3D layout of a placed board."""
import json

import pytest
from test_circuit_layout import C, P, _box, _circuit, _line

from hertzon.model import board as BD
from hertzon.model import circuit as CK
from hertzon.model import circuit_layout as CL


def _amp():
    """Port, line, a transistor on SOT-23 with its emitter line to a via, line, port."""
    return _circuit(P("Port1", 60, -10), _line("MS1", 100, -10, L="5mm", W="0.6mm"),
                    C("Q1", "DEVICE", 200, 0, 0, {"Kind": "Verilog-A", "Pins": "b c e", "Footprint": "SOT-23",
                                                  "Pads": "b=1; c=3; e=2"}),
                    _line("MS2", 300, 0, L="5mm", W="0.6mm"), P("Port2", 340, 0),
                    _line("MS3", 140, 50, rot=90, L="1mm", W="0.6mm"),
                    C("V1", "MVIA", 140, 110, 0, {"Subst": "Sub1", "D": "0.3mm", "N": "1", "P": "1mm"}))


# land patterns of the KiCad library: pins, pitch, middle of the row, pad length and width, exposed pad (mm)
PACKAGES = {
    "SOIC-8": (8, 1.27, 2.475, 1.95, 0.6, 0), "SSOP-16": (16, 0.65, 2.9, 1, 0.4, 0),
    "SOIC-16": (16, 1.27, 2.475, 1.95, 0.6, 0), "TSSOP-28": (28, 0.65, 2.8625, 1.475, 0.4, 0),
    "QFN-24": (24, 0.5, 1.9375, 0.825, 0.25, 2.6),
    "module, square pads": (16, 1.27, 4, 0.9, 0.9, 0), "QFN, square pads": (24, 0.6, 1.9, 0.35, 0.35, 2.9)}


def _package(tmp_path, n, pitch, at, length, width, ep):
    """A circuit with a device of n pins in two rows (with an exposed pad: in four), and the side at which the lead
    leaves each pad."""
    pads, out = [], {}
    sides = [(-1, 0), (0, -1), (1, 0), (0, 1)] if ep else [(-1, 0), (1, 0)]            # counter-clockwise from the left
    k = n // len(sides)
    for i in range(n):
        dx, dy = sides[i // k]
        t = (i % k - (k - 1) / 2) * pitch
        x, y = dx * at - dy * t, dy * at + dx * t
        w, h = (length, width) if dx else (width, length)
        pads.append(f'(pad "{i + 1}" smd rect (at {x:.5f} {-y:.5f}) (size {w} {h}) (layers "F.Cu"))')     # y points down
        out[str(i + 1)] = dx, dy
    if ep:
        pads.append(f'(pad "{n + 1}" smd rect (at 0 0) (size {ep} {ep}) (layers "F.Cu"))')
    f = tmp_path / "U.kicad_mod"
    f.write_text(f'(footprint "U" (layer "F.Cu") (attr smd) {" ".join(pads)})')
    names = [f"p{i + 1}" for i in range(len(pads))]
    q = C("Q1", "DEVICE", 200, 0, 0, {"Kind": "Verilog-A", "Pins": " ".join(names), "Footprint": str(f),
                                      "Pads": "; ".join(f"{t}={t[1:]}" for t in names)})
    x, y = CK.pins(q)[0]
    return _circuit(P("Port1", x - 80, y), _line("MS1", x - 40, y, L="5mm", W="0.4mm"), q), out


@pytest.mark.parametrize("package", PACKAGES)
def test_lines_leave_a_package_along_its_leads(tmp_path, package):
    """Every line leaves its pad to the outside, also near the ends of a long row, and every pad port is on the inner,
    short edge; in the board view and in the automatic layout (#829)."""
    (p, d), out = _package(tmp_path, *PACKAGES[package])
    width = PACKAGES[package][4]
    bp = BD.board_parts(p, d)[0]["Q1"]
    assert {q.pad: (-q.d[0], -q.d[1]) for q in bp.ports if q.pad in out} == out
    assert [bp.pins[int(q) - 1].d for q in out] == list(out.values())
    assert {round(q.w, 6) for q in bp.ports if q.pad in out} == {width}
    L, _ = CL.layout_design(p, d)
    ev = L.evaluator(p)
    for q in out:
        sheet = L.obj(f"Q1_P{q}").history[0].props
        assert ev.length(sheet["YSize" if sheet["Axis"] == "X" else "XSize"]) == pytest.approx(width * 1e-3)


def test_auto_place_follows_the_schematic_and_leaves_nothing_open():
    p, d = _amp()
    parts, nodes, notes = BD.board_parts(p, d)
    b, more = BD.auto_place(p, d)
    assert not notes and not more and set(b.placements) == set(parts)
    pl = b.placements
    assert (pl["Q1"].x, pl["Q1"].y) == pytest.approx((6.6, -0.95))      # pad 1 (b) at the end of MS1
    assert (pl["MS2"].x, pl["MS2"].y) == pytest.approx((8.2, -0.95))    # MS2 leaves pad 3 (c)
    assert pl["MS3"].rot == 270                                         # MS3 goes down from pad 2 (e)
    assert BD.ratsnest(parts, b, nodes) == [] and BD.overlaps(parts, b, nodes) == []
    assert BD.Board.from_json(b.to_json()).to_json() == b.to_json()
    BD.store(d, b)
    assert BD.load(d).placements["Q1"].x == pytest.approx(6.6)


def test_ratsnest_tracks_and_overlaps():
    p, d = _amp()
    parts, nodes, _ = BD.board_parts(p, d)
    b, _ = BD.auto_place(p, d)
    b.placements["MS2"].y -= 2
    b.placements["Port2"].y -= 2
    rats = BD.ratsnest(parts, b, nodes)
    assert len(rats) == 1 and rats[0][1:] == ((8.2, -0.95), (8.2, -2.95))   # pad 3 to the moved line
    b.tracks.append(BD.Track([(8.2, -0.95), (8.2, -2.95)], 0.6))
    assert BD.ratsnest(parts, b, nodes) == []                                # the track closes it
    assert BD.overlaps(parts, b, nodes) == []           # pad 1 (b) on the end of MS1: a line joins both its nets
    b.placements["Q1"].x, b.placements["Q1"].y = 2.5, 0.0
    assert ("MS1", "Q1") in BD.overlaps(parts, b, nodes)                     # pad 3 (c) on MS1


def test_complete_places_parts_added_to_the_schematic_and_drops_removed_ones():
    p, d = _amp()
    b, _ = BD.auto_place(p, d)
    b.placements["Gone"] = BD.Placement(1, 2, 0)
    del b.placements["V1"]
    c, _ = BD.complete(p, d, b)
    assert "Gone" not in c.placements and "V1" in c.placements


def test_placed_board_is_the_3d_layout_with_the_same_ports():
    """A circuit with a stored board is laid out as placed; the ports and the port map are those of the
    automatic layout, so Board Circuit works the same; the layout meshes."""
    from hertzon.mcp.tools import tessellate
    from hertzon.model.validate import validate
    p, d = _amp()
    b, _ = BD.auto_place(p, d)
    b.placements["MS2"].y -= 2
    b.placements["Port2"].y -= 2
    b.tracks.append(BD.Track([(8.2, -0.95), (8.2, -2.95)], 0.6))
    BD.store(d, b)
    L, warn = CL.layout_design(p, d, "L")
    p.designs.append(L)
    assert warn == ["1 track(s) drawn on the board are not in the schematic"]
    assert [e.name for e in L.ports()] == ["1", "2", "Q1_b_pad1", "Q1_e_pad2", "Q1_c_pad3"]
    pm = json.loads(L.settings[CL.PORT_MAP])
    assert pm["3"] == {"part": "Q1", "terminal": "b", "pad": "1"} and pm["5"]["pad"] == "3"
    assert _box(L, p, "MS2")[0] == pytest.approx(8.2)
    tess, err = tessellate(p, L)
    assert not err
    assert all(c.level == "ok" for c in validate(p, L, tess, err))
    _, warn = CL.board_circuit(p, L)
    assert not warn


def test_board_editor_moves_snaps_turns_and_draws_tracks_with_undo():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.board_editor import BoardEditor, to_scene
    from hertzon.gui.doc import Document
    p, d = _amp()
    doc = Document(p)
    doc.set_design("Net")
    ed = BoardEditor(doc)
    ed.rebuild()
    assert set(ed.items) == {"Port1", "MS1", "Q1", "MS2", "Port2", "MS3", "V1"}
    assert "All connections made" in ed.status.text()
    # MS2 dragged 2 mm down: both its ends open, stored as one undo step
    ed.items["MS2"].setPos(to_scene(8.2, -2.95))
    ed.release()
    assert BD.load(d).placements["MS2"].y == pytest.approx(-2.95)
    assert "2 connection(s) missing" in ed.status.text()          # to pad 3 and to Port2
    # dropped near its pad again it snaps onto it
    ed.items["MS2"].setPos(to_scene(8.35, -1.1))
    assert ed.items["MS2"].placement().x == pytest.approx(8.2)
    assert ed.items["MS2"].placement().y == pytest.approx(-0.95)
    ed.release()
    # a track
    ed.track_btn.setChecked(True)
    ed.toggle_track()
    ed._track_pts = [(8.2, -0.95), (8.2, -2.0)]
    ed.track_finish()
    assert BD.load(d).tracks[0].pts == [(8.2, -0.95), (8.2, -2.0)] and len(ed.board.tracks) == 1
    # turning
    ed.items["V1"].setSelected(True)
    ed.rotate_selected()
    assert BD.load(d).placements["V1"].rot == 180
    doc.undo()
    ed.rebuild()
    assert BD.load(doc.design).placements["V1"].rot == 90 and ed.items["V1"].placement().rot == 90


def test_shunt_part_on_its_footprint_gets_ground_vias_and_board_circuit_a_dc_model():
    """A capacitor to ground on a footprint gets vias in its ground pad (reported); Board Circuit makes the
    schematic without its devices the circuit model of the layout block, with a port where each layout port is,
    so that the bias point has the DC paths of the board."""
    import numpy as np
    from hertzon.model import circuit as CK
    from hertzon.solver.circuit import circuit_ports
    p, d = _amp()
    d.components.append(C("C9", "C", 140, -80, 90, {"C": "1pF", "Footprint": "C_0603"}))
    d.components.append(C("G9", "GND", 140, -40))
    d.components.append(_line("MS9", 140, -140, rot=90, L="1mm", W="0.6mm"))
    parts, nodes, notes = BD.board_parts(p, d)
    assert len(parts["C9"].vias) == 1 and any("C9: its ground pad has 1 via of 0.3 mm" in n for n in notes)
    assert nodes["C9"][1] == 0 and parts["C9"].vias[0][3] == 1                # in the pad of pin 2
    L, _ = CL.layout_design(p, d, "L")
    p.designs.append(L)
    B, _ = CL.board_circuit(p, L)
    model = p.design(B.components[0].props[CK.CIRCUIT_MODEL])
    ports, nodes_, _ = circuit_ports(p, model)
    assert [c.props["Num"] for c in ports] == [e.props["PortNumber"] for e in L.ports()]
    assert not any(c.type in CK.NONLINEAR_TYPES for c in model.components) and len(set(nodes_)) == len(nodes_)
    from hertzon.solver.circuit import linear_network
    assert linear_network(p, model, np.array([0.0])) is not None                   # it evaluates at DC


def test_small_part_on_a_larger_one_is_clickable_and_a_second_click_picks_the_one_below():
    """#667: a port placed on a larger part (an antenna block) is selected by a click; clicking again at the
    same place selects the larger part below it, and once more the port again."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.board_editor import BoardEditor, to_scene
    from hertzon.gui.doc import Document
    p, _ = _amp()
    doc = Document(p)
    doc.set_design("Net")
    ed = BoardEditor(doc)
    ed.resize(900, 700)
    ed.show()
    ed.rebuild()
    port, line = ed.items["Port1"], ed.items["MS1"]
    port.setPos(line.pos())                        # the port right on the middle of the (later added) line
    assert port.zValue() > line.zValue()           # the smaller part lies above, whatever the order of adding
    ed.view.centerOn(port)
    QApplication.processEvents()
    at = ed.view.mapFromScene(port.pos())
    assert [it.bp.name for it in ed.parts_at(port.pos())] == ["Port1", "MS1"]

    def click():
        QTest.mouseClick(ed.view.viewport(), Qt.LeftButton, Qt.NoModifier, at)
        QApplication.processEvents()
        return [it.bp.name for it in ed.scene.selectedItems()]

    assert click() == ["Port1"]
    assert click() == ["MS1"]                      # the part below
    assert line.zValue() > port.zValue()           # lifted, so it can be dragged from here
    assert click() == ["Port1"]                    # and round again
    assert line.zValue() == line.base_z            # back in its place once deselected
    assert port.pos() == line.pos()                # clicks move nothing


def test_locked_placement_round_trips_and_old_lists_still_load():
    b = BD.Board({"A": BD.Placement(1.0, 2.0, 90.0, True), "B": BD.Placement(3.0, 4.0, 0.0)})
    d = json.loads(b.to_json())
    assert d["placements"] == {"A": [1.0, 2.0, 90.0, 1], "B": [3.0, 4.0, 0.0]}   # unlocked: as before
    back = BD.Board.from_json(b.to_json())
    assert back.placements["A"].locked and not back.placements["B"].locked


def test_board_editor_position_fields_and_lock():
    """#566: the X, Y and rotation of one selected part are shown and typed in exactly (no snapping); a locked
    part is not dragged, turned or moved by Auto Place, and the lock is stored with the board (undo)."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    QApplication.instance() or QApplication([])
    from hertzon.gui.board_editor import BoardEditor
    from hertzon.gui.doc import Document
    p, d = _amp()
    doc = Document(p)
    doc.set_design("Net")
    ed = BoardEditor(doc)
    ed.rebuild()
    assert not ed.pos_x.isEnabled() and not ed.lock_btn.isEnabled()          # nothing selected
    ms2 = ed.items["MS2"]
    ms2.setSelected(True)
    assert ed.pos_x.isEnabled() and ed.pos_x.value() == pytest.approx(8.2) and ed.pos_y.value() == pytest.approx(-0.95)
    # typed in: exactly there, even within the snap distance of the pad it left
    ed.pos_x.setValue(8.333)
    ed._position_edited()
    assert BD.load(d).placements["MS2"].x == pytest.approx(8.333)
    ed.pos_rot.setCurrentIndex(2)
    ed._position_edited()
    assert BD.load(d).placements["MS2"].rot == 180
    # locked: stored, not movable, not turned, fields off
    ed.toggle_lock()
    assert BD.load(d).placements["MS2"].locked and ed.lock_btn.text() == "Unlock (L)"
    assert not ed.pos_x.isEnabled() and not (ms2.flags() & ms2.GraphicsItemFlag.ItemIsMovable)
    ed.rotate_selected()
    assert BD.load(d).placements["MS2"].rot == 180
    # Auto Place keeps it where it is
    orig = QMessageBox.question
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
    try:
        ed.auto_place()
    finally:
        QMessageBox.question = orig
    pl = BD.load(d).placements["MS2"]
    assert (pl.x, pl.rot, pl.locked) == (pytest.approx(8.333), 180, True)
    assert ed.items["MS2"].locked
    # undo takes the lock back with the rest
    doc.undo()
    doc.undo()
    ed.rebuild()
    assert not BD.load(doc.design).placements["MS2"].locked and not ed.items["MS2"].locked


def test_board_editor_arrange_tools_change_schematic_and_board_in_one_undo_step():
    """#566: Insert Bend and Extend Line change the schematic and the board together (one undo step each); the
    selected part goes to the Properties panel and a double-click asks for its dialog; Align moves parts."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.board_editor import BoardEditor
    from hertzon.gui.doc import Document
    p, d = _amp()
    doc = Document(p)
    doc.set_design("Net")
    ed = BoardEditor(doc)
    ed.rebuild()
    got = []
    ed.componentsSelected.connect(got.append)
    ed.items["MS1"].setSelected(True)
    assert got[-1] == ["MS1"] and ed.extend_btn.isEnabled() and ed.props_btn.isEnabled()
    asked = []
    ed.editRequested.connect(asked.append)
    ed.edit_selected()
    assert asked == ["MS1"]
    n0 = len(doc.design.components)
    ed.insert_bend("MS1", 2.0, "Right", "Miter")
    assert len(doc.design.components) == n0 + 2 and {"MB1", "MS4"} <= set(ed.items)
    assert "turning right" in ed.status.text()
    assert BD.load(doc.design).placements["MS4"].rot == 270
    doc.undo()
    ed.rebuild()
    assert len(doc.design.components) == n0 and "MS4" not in ed.items
    # a failing edit changes nothing and leaves no undo step
    steps = len(doc.undo_stack)
    ed.insert_bend("MS1", 0.05, "Left", "Miter")
    assert len(doc.undo_stack) == steps and "line width" in ed.status.text()
    # Extend Line on MS2 moved 1 mm off the pad
    ed.scene.clearSelection()
    ed.items["MS2"].setPos(ed.items["MS2"].pos() + __import__("PySide6.QtCore").QtCore.QPointF(100.0, 0.0))
    ed.release()
    ed.items["MS2"].setSelected(True)
    ed.extend_selected()
    assert next(c for c in doc.design.components if c.name == "MS2").props["L"] == "6mm"
    assert BD.load(doc.design).placements["MS2"].x == pytest.approx(8.2)
    # Align two parts on their bottom edge
    ed.scene.clearSelection()
    for n in ("MS1", "MS2"):
        ed.items[n].setSelected(True)
    ed.align_selected("Bottom")
    pl = BD.load(doc.design).placements
    assert pl["MS1"].y == pytest.approx(pl["MS2"].y)


def test_board_editor_drag_a_line_end_a_group_flip_move_and_the_align_menu():
    """#566: the grip at the end of a selected line changes its length and snaps to the pin of its net ahead; several
    selected parts are dragged as one group; X flips, Move shifts, A opens the Align menu."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from hertzon.gui.board_editor import BoardEditor, to_scene
    from hertzon.gui.doc import Document
    p, d = _amp()
    doc = Document(p)
    doc.set_design("Net")
    ed = BoardEditor(doc)
    ed.resize(1200, 700)
    ed.rebuild()
    ed.show()
    ed.fit_all()
    app.processEvents()
    line = lambda n: next(c for c in doc.design.components if c.name == n).props["L"]
    at = lambda x, y: ed.view.mapFromScene(to_scene(x, y))
    vp = ed.view.viewport()

    def drag(a, b):
        QTest.mousePress(vp, Qt.LeftButton, Qt.NoModifier, a)
        for t in (0.3, 0.7, 1.0):
            QTest.mouseMove(vp, a + (b - a) * t)
        QTest.mouseRelease(vp, Qt.LeftButton, Qt.NoModifier, b)
        app.processEvents()
    # the far end of MS1 (0 to 5 mm) pulled back to 3 mm, then close to the pad of Q1 again: snaps onto it
    ed.items["MS1"].setSelected(True)
    steps = len(doc.undo_stack)
    drag(at(5, 0), at(3, 0))
    short = float(line("MS1").removesuffix("mm"))
    assert short == pytest.approx(3, abs=0.1) and len(doc.undo_stack) == steps + 1
    assert ed.items["MS1"].isSelected() and BD.load(doc.design).placements["MS1"].x == 0
    drag(at(short, 0), at(4.85, 0))
    assert line("MS1") == "5mm"
    # two lines dragged: both by the same distance
    before = {n: ed.items[n].placement() for n in ("MS1", "MS2")}
    ed.items["MS2"].setSelected(True)
    drag(at(2, 0), at(3.5, 2.5))
    after = {n: ed.items[n].placement() for n in ("MS1", "MS2")}
    d1, d2 = ((after[n].x - before[n].x, after[n].y - before[n].y) for n in ("MS1", "MS2"))
    assert d1 == pytest.approx(d2) and d1[1] == pytest.approx(2.5, abs=0.15)
    ed.move_selected(-1.0, 0.5)
    assert ed.items["MS1"].placement().x == pytest.approx(after["MS1"].x - 1)
    # keys: X flips the group, A opens the menu with the entries that fit two parts
    QTest.keyClick(ed.view, Qt.Key_X)
    assert ed.items["MS1"].placement().rot == 180
    QTest.keyClick(ed.view, Qt.Key_A)
    on = {a.data(): a.isEnabled() for a in ed.align_menu.actions() if a.data()}
    assert ed.align_menu.isVisible() and on["Left (Maintain Spacing)"] and not on["Distribute Vertically"]
    QTest.keyClick(ed.align_menu, Qt.Key_L)
    boxes = [ed.items[n].sceneBoundingRect() for n in ("MS1", "MS2")]
    assert not ed.align_menu.isVisible() and len(boxes) == 2
    pl = BD.load(doc.design).placements
    lens = {n: float(line(n).removesuffix("mm")) for n in ("MS1", "MS2")}
    left = [min(pl[n].world((0, 0))[0], pl[n].world((lens[n], 0))[0]) for n in ("MS1", "MS2")]
    assert left[0] == pytest.approx(left[1])
    # a flipped bend is stored and drawn as its mirror image
    ed.scene.clearSelection()
    ed.insert_bend("MS2", 2.5, "Left", "Miter")
    ed.items["MB1"].setSelected(True)
    ed.flip_selected("Y")
    assert ed.items["MB1"].mirror and BD.load(doc.design).placements["MB1"].mirror
    ed.close()
