"""Arrange tools of the board editor (model/board_edit.py, #566): align, extend a line, insert a bend."""
import pytest
from test_board import _amp

from hertzon.model import board as BD
from hertzon.model import board_edit as BE
from hertzon.model import circuit as CK


def _placed():
    p, d = _amp()
    b, _ = BD.auto_place(p, d)
    BD.store(d, b)
    return p, d, b


def test_align_to_an_edge_a_centre_and_to_locked_parts_and_distribute():
    p, d, b = _placed()
    parts, _, _ = BD.board_parts(p, d)
    names = ["Port1", "Q1", "Port2"]
    box = lambda n: BE.world_bbox(parts[n], b.placements[n])
    BE.align(parts, b, ["MS1", "MS2"], "Bottom")
    assert box("MS1")[1] == pytest.approx(box("MS2")[1])
    BE.align(parts, b, ["MS1", "MS2"], "Left")
    assert box("MS1")[0] == pytest.approx(box("MS2")[0])
    # a locked part is the reference and stays
    b.placements["Q1"].locked = True
    q1 = (b.placements["Q1"].x, b.placements["Q1"].y)
    BE.align(parts, b, ["Q1", "MS3"], "Middle")
    assert (b.placements["Q1"].x, b.placements["Q1"].y) == q1
    assert (box("MS3")[1] + box("MS3")[3]) / 2 == pytest.approx((box("Q1")[1] + box("Q1")[3]) / 2)
    # three parts spaced evenly: the middle one centred between the outer two
    b.placements["Q1"].locked = False
    b.placements["Port2"].x = 20.0
    BE.align(parts, b, names, "Distribute Horizontally")
    c = [(box(n)[0] + box(n)[2]) / 2 for n in names]
    assert c[1] - c[0] == pytest.approx(c[2] - c[1])
    with pytest.raises(BE.EditError):
        BE.align(parts, b, ["Q1", "MS1"], "Distribute Vertically")


def test_extend_line_reaches_the_pin_straight_ahead():
    """MS2 moved 1 mm away from the pad of Q1 along its axis: Extend Line makes it 1 mm longer at that end, so it
    reaches the pad again; nothing is added to the schematic."""
    p, d, b = _placed()
    b.placements["MS2"].x += 1.0
    n0 = len(d.components)
    new, msg = BE.extend_line(p, d, b, "MS2")
    assert new == pytest.approx(6.0) and next(c for c in d.components if c.name == "MS2").props["L"] == "6mm"
    assert b.placements["MS2"].x == pytest.approx(8.2) and len(d.components) == n0
    parts, nodes, _ = BD.board_parts(p, d)
    # pin 1 is on the pad again; Port2 lies on the line's copper 1 mm before its end, which connects it too
    assert BD.ratsnest(parts, b, nodes) == [] and "pin 1 to Q1" in msg[0]
    with pytest.raises(BE.EditError, match="no open end"):
        BE.extend_line(p, d, b, "MS1")              # already connected at both ends
    b.placements["MS2"].locked = True
    with pytest.raises(BE.EditError, match="locked"):
        BE.extend_line(p, d, b, "MS2")


@pytest.mark.parametrize("kind", ["Miter", "Corner"])
@pytest.mark.parametrize("turn", ["Left", "Right"])
def test_insert_bend_splits_the_line_and_keeps_the_circuit(kind, turn):
    p, d, b = _placed()
    old_nodes = CK.nets(d.components, d.wires)[1]
    msg = BE.insert_bend(p, d, b, "MS1", 2.0, turn, kind)
    assert f"turning {turn.lower()}" in msg[0]
    comps = {c.name: c for c in d.components}
    assert comps["MS1"].props["L"] == "2mm" and comps["MS4"].props["L"] == "3mm"
    assert ("MB1" in comps) == (kind == "Miter")
    # one more node between the pieces (two with an explicit bend), everything else connected as before
    assert CK.nets(d.components, d.wires)[1] == old_nodes + (2 if kind == "Miter" else 1)
    parts, nodes, _ = BD.board_parts(p, d)
    b, _ = BD.complete(p, d, b)
    assert b.placements["MS1"].x == 0 and b.placements["MS1"].rot == 0      # the first piece stays
    end = b.placements["MS4"].world((parts["MS4"].pins[1].x, parts["MS4"].pins[1].y))
    assert end == pytest.approx((2.3, 3.3 if turn == "Left" else -3.3))
    # the chain is joined on the board: only the far end, which no longer reaches Q1, is open
    assert len(BD.ratsnest(parts, b, nodes)) == 1 and not BD.overlaps(parts, b, nodes)
    with pytest.raises(BE.EditError, match="line width"):
        BE.insert_bend(p, d, b, "MS1", 0.1, turn, kind)


def test_line_with_a_bend_inserted_still_analyzes_like_the_line():
    """Port, 20 mm line, port: with a mitered bend put in at 8 mm the circuit stays a matched 50 ohm line whose
    transmission phase changes only by the bend (a few degrees at 2 GHz)."""
    import numpy as np
    from test_circuit_layout import P, _circuit, _line

    from hertzon.solver.circuit import analyze
    p, d = _circuit(P("Port1", 60, -10), _line("MS1", 100, -10, L="20mm", W="1.1mm"), P("Port2", 140, -10))
    f = np.array([2e9])
    before = analyze(p, d, f).S[0]
    b, _ = BD.auto_place(p, d)
    BE.insert_bend(p, d, b, "MS1", 8.0, "Left", "Miter")
    after = analyze(p, d, f).S[0]
    assert abs(after[1, 0]) == pytest.approx(abs(before[1, 0]), abs=0.02)
    dphi = np.degrees(np.angle(after[1, 0] / before[1, 0]))
    assert 0.0 < abs(dphi) < 15.0 and abs(after[0, 0]) < 0.2
