"""Circuit from a planar 3D design (model/circuit_from_3d.py): round trip circuit -> 3D layout -> circuit."""
import numpy as np
import pytest

from hertzon.model import circuit_from_3d as CF
from hertzon.model import structures as S
from hertzon.model.design import Project
from hertzon.solver import circuit as SC


def _structure(key):
    res = S.create_structure(key)
    p = Project(key)
    p.materials += res.materials
    circ, d3 = res.designs[0], res.designs[1]
    p.designs += [circ, d3]
    return p, circ, d3


def _s(p, d, f):
    return SC.analyze(p, d, f).S


@pytest.mark.parametrize("key", ["qwt", "stub", "branchline", "stepped", "stubbp", "stubbs", "edge"])
def test_round_trip_gives_the_original_circuit(key):
    p, circ, d3 = _structure(key)
    rc, notes = CF.circuit_from_design(p, d3)
    p.designs.append(rc)
    assert CF.compare_netlists(circ, rc) == []
    assert rc.settings[CF.SOURCE] == d3.name
    f = np.linspace(0.3, 2.0, 25) * float(SC.max_frequency(p, circ) or 5e9)
    assert np.max(np.abs(_s(p, circ, f) - _s(p, rc, f))) < 1e-9


def test_ring_of_the_rat_race_is_recognized():
    p, circ, d3 = _structure("ratrace")
    rc, _ = CF.circuit_from_design(p, d3)
    p.designs.append(rc)
    f = np.linspace(0.3, 2.0, 25) * float(SC.max_frequency(p, circ) or 5e9)
    assert np.max(np.abs(_s(p, circ, f) - _s(p, rc, f))) < 1e-4
    types = [c.type for c in rc.components]
    assert types.count("MTEE") == 4 and types.count("PORT") == 4


def test_dimensions_are_linked_to_the_3d_variables():
    p, circ, d3 = _structure("qwt")
    rc, _ = CF.circuit_from_design(p, d3)
    lines = [c for c in rc.components if c.type == "MLIN"]
    assert lines and all(c.props["W"] in d3.variables and c.props["L"] in d3.variables for c in lines)


def test_tee_divider_finds_the_width_steps():
    p, circ, d3 = _structure("tee")
    rc, _ = CF.circuit_from_design(p, d3)
    diff = CF.compare_netlists(circ, rc)
    assert diff and all(d.startswith("only in recognized: ('MSTEP'") for d in diff)


def test_unrecognized_copper_is_reported_not_guessed():
    p, circ, d3 = _structure("wilkinson")
    rc, notes = CF.circuit_from_design(p, d3)
    assert any("no circuit model" in n for n in notes)


def test_resistor_between_coupled_arms_is_kept():
    """On a thick substrate the arms of the Wilkinson run so close that they become a coupled line: the resistor
    across their ends still connects to the two arms (it was left out as not between two line ends)."""
    from hertzon.model.structures import Substrate
    res = S.create_structure("wilkinson", substrate=Substrate(h=1.524))
    p = Project("w")
    p.materials += res.materials
    p.designs += res.designs
    d3 = next(d for d in res.designs if d.kind != "circuit" and d.objects)
    rc, notes = CF.circuit_from_design(p, d3)
    types = [c.type for c in rc.components]
    assert "MCLIN" in types and types.count("R") == 1
    assert not any("not between two line ends" in n for n in notes)


def test_parallel_arms_are_coupled_and_their_junction_is_an_em_block():
    """The arms of the Wilkinson on 0.508 mm run 4 h apart and the outputs 3 h apart: coupled lines (their even
    mode is several percent slower than a single line). The input tee, where both strips of the coupled arms
    leave one side, has no junction model: an EM block, into which both strips keep the same piece of line. The
    resistor sheet is a line of its size on each side of the part."""
    p, circ, d3 = _structure("wilkinson")
    rc, notes = CF.circuit_from_design(p, d3)
    types = [c.type for c in rc.components]
    assert types.count("MCLIN") == 2 and types.count("EM") == 1 and types.count("R") == 1
    block = p.design(f"{d3.name}_EM1")
    ev = block.evaluator(p)
    xs = sorted(round(ev.points(e.props["IntegrationLine"])[0][0] * 1e3, 4) for e in block.excitations)
    h = ev.length(d3.variables["h"]) * 1e3
    # the two arm ports at the same distance, 2 h beyond the tee
    assert xs[1] == xs[2] and xs[1] - xs[0] > 2 * h
    sheet = [c for c in rc.components if c.type == "MLIN" and c.props["W"] == "T2_W3"]
    assert len(sheet) == 2


def test_circuit_analyzes_the_band_of_the_3d_design():
    """The 3D design blocks are solved on the sweep of the 3D design and their data are never extrapolated, so
    the recognized circuit takes that band instead of the default 1 to 10 GHz (else its first analysis stops)."""
    p, circ, d3 = _structure("wilkinson")
    rc, _ = CF.circuit_from_design(p, d3)
    ev = d3.evaluator(p)
    src, dst = d3.setups[0].sweeps[0].props, rc.setups[0].sweeps[0].props
    assert abs(ev.freq(dst["Start"]) - ev.freq(src["Start"])) < 1e3
    assert abs(ev.freq(dst["Stop"]) - ev.freq(src["Stop"])) < 1e3
    block = p.design(f"{d3.name}_EM1")
    bsw = block.setups[0].sweeps[0].props
    assert ev.freq(bsw["Start"]) <= ev.freq(dst["Start"]) and ev.freq(bsw["Stop"]) >= ev.freq(dst["Stop"])


def test_circuit_design_is_refused():
    p, circ, d3 = _structure("qwt")
    with pytest.raises(ValueError):
        CF.circuit_from_design(p, circ)


def test_create_circuit_button(monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.main_window import MainWindow
    w = MainWindow()
    p, circ, d3 = _structure("stub")
    w.doc.project.materials += p.materials
    w.doc.project.designs += [circ, d3]
    w.doc.set_design(d3.name)
    before = {d.name for d in w.doc.project.designs}
    w.circuit_from_3d()
    assert w.des.kind == "circuit" and w.des.name not in before and w.des.name.startswith(f"{d3.name}_Circuit")
    assert w.des.settings[CF.SOURCE] == d3.name
    assert CF.compare_netlists(circ, w.des) == []
    first = w.des.name
    w.doc.set_design(d3.name)
    w.circuit_from_3d()
    assert w.des.name not in (first, circ.name, d3.name) and w.des.kind == "circuit"


# ---- rounded bends -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("board", [False, True])
@pytest.mark.parametrize("rot,mirror", [(0, False), (90, True), (180, False), (270, True)])
def test_rounded_bend_round_trip(board, rot, mirror):
    """Schematic to 3D, directly and by way of the board, and back: the same parts, sizes and S-parameters."""
    from test_circuit_layout import _circuit, _line

    from hertzon.model import board as BD
    from hertzon.model import circuit as CK
    from hertzon.model import circuit_layout as CL
    bend = CK.Component("MCV1", "MCURVE", 300, 300, rot, {"Subst": "Sub1", "W": "1.1mm", "Radius": "3mm"}, mirror)
    comps = [bend]
    for k, (x, y) in enumerate(CK.pins(bend)):
        u = ((x > 300) - (x < 300), (y > 300) - (y < 300))
        comps.append(_line(f"MS{k + 1}", x + 40 * u[0], y + 40 * u[1], 0 if u[0] else 90, L=f"{5 + k}mm"))
        comps.append(CK.Component(f"Port{k + 1}", "PORT", x + 80 * u[0], y + 80 * u[1] + 40, 0, {"Z0": "50ohm"}))
    p, circ = _circuit(*comps)
    if board:
        BD.store(circ, BD.auto_place(p, circ)[0])
    d3, _ = CL.layout_design(p, circ)
    p.designs.append(d3)
    rc, notes = CF.circuit_from_design(p, d3)
    p.designs.append(rc)
    assert CF.compare_netlists(circ, rc) == []
    assert not any("not recognized" in n or "left out" in n for n in notes)
    f = np.linspace(1e9, 10e9, 19)
    assert np.max(np.abs(_s(p, circ, f) - _s(p, rc, f))) < 1e-6
    if not board:                                         # named and linked as in the schematic it came from
        c = next(c for c in rc.components if c.type == "MCURVE")
        assert (c.name, c.props["W"], c.props["Radius"]) == ("MCV1", "MCV1_W", "MCV1_Radius")
    # and once more to 3D: the arc turns the same way
    again, warn = CL.layout_design(p, rc)
    assert not warn

    def ends(d):
        ev = d.evaluator(p)
        a, b = (ev.point(e.props["IntegrationLine"].split(";")[0]) for e in d.excitations)
        return [(b[i] - a[i]) * 1e3 for i in (0, 1)]
    assert ends(again) == pytest.approx(ends(d3), abs=1e-6)


def _path(*parts, seg=64, w=1.0, y0=0.0):
    """The outline of a strip from (0, y0) along +x and the ends of its centre line: a number is a straight length,
    (radius, quarter turns) a bend (left > 0) with seg chords per quarter."""
    from shapely.geometry import Polygon
    x, y, a = 0.0, y0, 0.0
    left, right = [], []

    def edge(x, y, a):
        left.append((x - w / 2 * np.sin(a), y + w / 2 * np.cos(a)))
        right.append((x + w / 2 * np.sin(a), y - w / 2 * np.cos(a)))
    edge(x, y, a)
    for q in parts:
        if not isinstance(q, tuple):
            x, y = x + q * np.cos(a), y + q * np.sin(a)
            edge(x, y, a)
            continue
        r, n = q
        s = np.sign(n)
        cx, cy = x - s * r * np.sin(a), y + s * r * np.cos(a)
        for u in np.linspace(0, n * np.pi / 2, int(abs(n) * seg) + 1)[1:]:
            x, y = cx + s * r * np.sin(a + u), cy - s * r * np.cos(a + u)
            edge(x, y, a + u)
        a += n * np.pi / 2
    return Polygon(left + right[::-1]).buffer(0), [(0.0, y0), (x, y)]


def _board(copper, points=(), vias=()):
    from shapely.geometry import Point
    b = CF.Board(h=0.508, copper=[(g, [f"T{i}"]) for i, g in enumerate(copper)], vias=list(vias))
    b.ports = [(str(i + 1), Point(q), "50ohm", []) for i, q in enumerate(points)]
    rec = CF.recognize(b)
    return rec, CF.elements(rec)


def _chain(els):
    """The elements in series from port 1 to port 2 as (type, length or radius)."""
    ports = {e.props["Num"]: e.nodes[0] for e in els if e.type == "PORT"}
    rest, n, out = [e for e in els if e.type != "PORT"], ports["1"], []
    while n != ports["2"]:
        e = next(e for e in rest if n in e.nodes)
        rest.remove(e)
        n = next(q for q in e.nodes if q != n)
        out.append((e.type, round(e.props.get("Radius", e.props.get("L", 0.0)), 2)))
        assert e.props["W"] == pytest.approx(1.0, abs=2e-3)
    assert not rest
    return out


@pytest.mark.parametrize("seg", [8, 64, 512])
def test_rounded_bends_of_chords_are_recognized(seg):
    """An S-bend, a U-turn (two quarter turns) and a line between two bends that is shorter than its width; the
    arcs as polygons of coarse and fine chords (imported boards)."""
    for parts, want in (
            ((5, (3, 1), 4, (2, -1), 6), [("MLIN", 5), ("MCURVE", 3), ("MLIN", 4), ("MCURVE", 2), ("MLIN", 6)]),
            ((5, (12, 2), 6), [("MLIN", 5), ("MCURVE", 12), ("MCURVE", 12), ("MLIN", 6)]),
            ((5, (3, 1), (3, -1), 6), [("MLIN", 5), ("MCURVE", 3), ("MCURVE", 3), ("MLIN", 6)]),
            ((5, (3, 1), 0.4, (3, 1), 6), [("MLIN", 5), ("MCURVE", 3), ("MLIN", 0.4), ("MCURVE", 3), ("MLIN", 6)]),
            (((3, 1), 6), [("MCURVE", 3), ("MLIN", 6)])):
        cu, ends = _path(*parts, seg=seg)
        rec, els = _board([cu], ends)
        got = _chain(els)
        assert [t for t, _ in got] == [t for t, _ in want]
        assert [v for _, v in got] == pytest.approx([v for _, v in want], abs=0.01)
        assert rec.unrecognized_area == 0


def test_other_arcs_are_not_taken_as_rounded_bends():
    """A 45 degree arc has no part: it stays reported. An arc of another width than its line is still one bend, with
    the step."""
    rec, els = _board([_path(5, (6, 0.5), seg=128)[0]])
    assert not any(e.type == "MCURVE" for e in els) and rec.unrecognized_area > 0
    from shapely.geometry import Point, box
    from shapely.ops import unary_union
    ring = Point(0, 0).buffer(4, 128).difference(Point(0, 0).buffer(3, 128)).intersection(box(0, 0, 9, 9))
    cu = unary_union([ring, box(-6, 2.5, 0, 4.5)])
    types = sorted(e.type for e in _board([cu], [(-6, 3.5), (3.5, 0)])[1])
    assert types == ["MCURVE", "MLIN", "MSTEP", "PORT", "PORT"]


def test_shorted_and_open_rounded_bends():
    from shapely.geometry import box
    cu, (start, (x, y)) = _path(5, (3, 1))

    def bend(vias=()):
        els = _board([cu], [start], vias)[1]
        return next(e for e in els if e.type == "MCURVE"), [e for e in els if e.type == "MVIA"]
    assert all(n > 0 for n in bend()[0].nodes)                                        # open end
    e, via = bend([(box(x - 0.5, y - 1e-4, x + 0.5, y + 1e-4), "Wall")])
    assert 0 in e.nodes and not via                                                   # a wall across the end: ground
    e, via = bend([(box(x - 0.2, y - 0.2, x + 0.2, y + 0.2), "Via")])
    assert len(via) == 1 and via[0].nodes[0] in e.nodes


def test_nested_rounded_bends_keep_their_coupled_lines():
    """Two strips side by side round a corner: coupled lines on both arms, two bends, and the coupling inside the
    bend is reported."""
    rec, _ = _board([_path(5, (3, 1), 5)[0], _path(5, (4.3, 1), 5, y0=-1.3)[0]])
    kinds = [p.kind for p in rec.pieces]
    assert kinds.count("coupled") == 2 and kinds.count("curve") == 2
    assert any("rounded bends side by side at gap 0.300 mm" in n for n in rec.notes)


def test_names_of_the_layout_come_back_also_in_another_order():
    """Lines found in another order than they are named swap names instead of keeping crossed ones (MS1 with MS2_L
    and MS2 with MS1_L made a circular reference in the next 3D layout)."""
    p, circ, d3 = _structure("qwt")
    rc, _ = CF.circuit_from_design(p, d3)
    names = {c.name for c in rc.components}
    for c in rc.components:
        pre = {v.rsplit("_", 1)[0] for k, v in c.props.items() if k in ("W", "L", "Radius")}
        if len(pre) == 1 and pre <= names:
            assert c.name in pre


@pytest.mark.parametrize("board", [False, True])
def test_recognized_circuit_gives_a_3d_layout_again(board):
    """The parts use the variables the layout names its sizes with (MS1_L = MS1_L was a circular reference), also with
    a correction factor on them; the 3D design has the same sizes again."""
    from hertzon.model import board as BD
    from hertzon.model import circuit_layout as CL
    p, circ, d3 = _structure("qwt")
    rc, _ = CF.circuit_from_design(p, d3)
    p.designs.append(rc)
    if board:
        BD.store(rc, BD.auto_place(p, rc)[0])
    line = next(c for c in rc.components if c.type == "MLIN" and c.props["L"] == f"{c.name}_L")
    L = line.props["L"]
    old = rc.evaluator(p).length(L)
    ev = CL.layout_design(p, rc)[0].evaluator(p)
    assert all(np.isfinite(ev.length(v)) for v in ev.variables if v.startswith("MS"))
    assert ev.length(L) == pytest.approx(old)
    rc.variables["Cal_L"] = "1.1"
    line.props["L"] = f"{L}*Cal_L"
    again, _ = CL.layout_design(p, rc)
    assert again.evaluator(p).length(L) == pytest.approx(1.1 * old)
    assert rc.variables[L] == d3.variables[L]
    if not board:
        # Update Schematic: nothing differs, then a size changed in the layout goes to the variable of the part
        p.designs.append(again)
        assert CL.layout_differences(p, again) == [] and CL.update_schematic(p, again)[1] == []
        w = f"{line.name}_W"
        again.variables[w] = "2.5mm"
        assert len(CL.update_schematic(p, again)[1]) == 1
        assert line.props["W"] == w and rc.variables[w] == "2.5mm"
