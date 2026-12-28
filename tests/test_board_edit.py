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


def _straight(L="20mm", W="1.1mm"):
    from test_circuit_layout import P, _circuit, _line
    p, d = _circuit(P("Port1", 60, -10), _line("MS1", 100, -10, L=L, W=W), P("Port2", 140, -10))
    b, _ = BD.auto_place(p, d)
    BD.store(d, b)
    return p, d, b


@pytest.mark.parametrize("turn", ["Left", "Right"])
def test_insert_a_rounded_bend_keeps_the_length_of_the_line(turn):
    """The two lines and the arc between them are as long as the line was: the same S-parameters, and on the board
    the chain is joined, tangent, and turns as asked."""
    import math

    import numpy as np

    from hertzon.solver.circuit import analyze
    p, d, b = _straight()
    f = np.linspace(1e9, 10e9, 7)
    before = analyze(p, d, f).S
    msg = BE.insert_bend(p, d, b, "MS1", 8.0, turn, "Round", 3.0)
    assert "rounded bend, radius 3 mm" in msg[0] and f"turning {turn.lower()}" in msg[0]
    comps = {c.name: c for c in d.components}
    assert comps["MCV1"].type == "MCURVE" and comps["MCV1"].props["Radius"] == "3mm"
    la, lb = (float(comps[n].props["L"].removesuffix("mm")) for n in ("MS1", "MS2"))
    assert la == pytest.approx(8 - 0.75 * math.pi, abs=1e-5) and la + lb + 1.5 * math.pi == pytest.approx(20, abs=1e-5)
    assert np.abs(analyze(p, d, f).S - before).max() < 1e-5
    parts, nodes, _ = BD.board_parts(p, d)
    s = 1 if turn == "Left" else -1
    end = b.placements["MS2"].world((parts["MS2"].pins[1].x, parts["MS2"].pins[1].y))
    assert end == pytest.approx((la + 3, s * (lb + 3)))
    b, _ = BD.complete(p, d, b)
    joined = [r for r in BD.ratsnest(parts, b, nodes) if not math.dist(r[1], end) < 1e-6 and
              not math.dist(r[2], end) < 1e-6]
    assert not joined and not BD.overlaps(parts, b, nodes)


def test_rounded_bend_radius_default_and_limits():
    p, d, b = _straight()
    assert BE.round_radius(1.1, 20, 8) == 3.3                                # three widths
    assert BE.round_radius(1.1, 20, 2) == pytest.approx((2 - 0.55) * 1.27324, abs=1e-3)      # less near an end
    for r in (0.5, 12.0):
        with pytest.raises(BE.EditError, match="needs a radius"):
            BE.insert_bend(p, d, b, "MS1", 8.0, "Left", "Round", r)
    assert [c.name for c in d.components if c.type != "SUBST"] == ["Port1", "MS1", "Port2"]


@pytest.mark.parametrize("board", [False, True])
@pytest.mark.parametrize("rot,mirror", [(0, False), (0, True), (90, False), (90, True), (180, True), (270, False)])
def test_rounded_bend_in_3d_has_true_arcs_and_turns_as_drawn(board, rot, mirror):
    """Schematic to 3D, directly and by way of the board: one copper sheet whose area is that of the lines and of
    the ring sector, and the lines leave the bend in the directions of the schematic."""
    import math

    from test_circuit_layout import P, _circuit, _line

    from hertzon.mcp.tools import tessellate
    from hertzon.model import circuit_layout as CL
    bend = CK.Component("MCV1", "MCURVE", 300, 300, rot, {"Subst": "Sub1", "W": "1.1mm", "Radius": "3mm"}, mirror)
    ends = CK.pins(bend)
    comps, outs = [bend], []
    for k, (x, y) in enumerate(ends):
        u = ((x > 300) - (x < 300), (y > 300) - (y < 300))
        outs.append((u[0], -u[1]))
        comps.append(_line(f"MS{k + 1}", x + 40 * u[0], y + 40 * u[1], 0 if u[0] else 90, L="5mm"))
        comps.append(CK.Component(f"Port{k + 1}", "PORT", x + 80 * u[0], y + 80 * u[1] + 40, 0, {"Z0": "50ohm"}))
    p, d = _circuit(*comps)
    if board:
        b, _ = BD.auto_place(p, d)
        parts, nodes, _ = BD.board_parts(p, d)
        assert BD.ratsnest(parts, b, nodes) == []
        BD.store(d, b)
    L, warn = CL.layout_design(p, d)
    assert not warn
    p.designs.append(L)
    arc = L.obj("MCV1").history[0].props
    assert sorted(arc["SegmentTypes"].split(",")) == ["Arc", "Arc", "Line", "Line"]
    ev = L.evaluator(p)
    at = [ev.point(e.props["IntegrationLine"].split(";")[0]) for e in L.excitations]
    dx, dy = (at[1][0] - at[0][0]) * 1e3, (at[1][1] - at[0][1]) * 1e3
    want = [8 * (outs[1][i] - outs[0][i]) for i in (0, 1)]                  # 5 mm line and 3 mm radius on each arm
    assert (dx, dy) == pytest.approx(want, abs=1e-6)
    tess, err = tessellate(p, L)
    assert not err
    area = sum(tess[L.obj("MCV1").consumed_by or "MCV1"].face_area)*1e6
    assert area == pytest.approx(2 * 5 * 1.1 + math.pi / 2 * 3 * 1.1, rel=0.01)
