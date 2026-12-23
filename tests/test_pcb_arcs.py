"""PCB import with true arcs (#812): what the segments of the readers become, on the model the kernel builds."""
import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))

import shapely  # noqa: E402
from shapely.geometry import LineString, Point, Polygon, box  # noqa: E402

from hertzon.model.design import Project  # noqa: E402
from hertzon.pcbimport import arcs as A  # noqa: E402
from hertzon.pcbimport import board as B  # noqa: E402
from hertzon.pcbimport import gerber as R  # noqa: E402

MM = 1e-3
HEAD = "%FSLAX46Y46*%\n%MOMM*%\n"


def _curves(*polys, edge=None):
    return A.curves([shapely.geometry.polygon.orient(p) for p in polys], B._ring, B.pinches, B.TOUCH, edge)


def _circle(x, y, d, n=48):
    return R._circle(x * MM, y * MM, d * MM, n)


def _import(tmp_path, text, arcs=True, crop=None, extra=None):
    d = tmp_path / ("arcs" if arcs else "segments")
    d.mkdir(exist_ok=True)
    (d / "b-F_Cu.gbr").write_text(text)
    for n, t in (extra or {}).items():
        (d / n).write_text(t)
    files, job, jn = B.load([d], arcs=arcs)
    pl = B.plan(files, job, jn, arcs=arcs)
    pl.crop = crop
    p = Project()
    des = p.designs[0]
    des.units = "mm"
    return p, des, B.build(p, des, pl)


def _copper(p, des):
    """Size (mm² of sheets, mm³ of solids) and curve types of every copper object, as built."""
    import gmsh

    from test_pcb_import import _area, _build
    built = _build(des, p)
    out = {}
    for o in des.objects:
        if (o.group or "").startswith("PCB "):
            t = built[o.name]
            c = gmsh.model.getBoundary(t, combined=False, oriented=False)
            out[o.name] = (_area(t) / MM ** t[0][0], [gmsh.model.getType(*x) for x in c])
    return out


def test_full_circle_and_hole():
    (s,), failed = _curves(_circle(3, 4, 2).difference(_circle(3, 4, 1)))
    assert not failed and s.n_arcs == 2 and len(s.outer.points) == 1
    a = s.outer.arcs[0]
    assert a.center == pytest.approx((3 * MM, 4 * MM), abs=1e-9) and a.radius == pytest.approx(1 * MM, abs=1e-9)
    pts, kinds = s.outer.path()
    assert kinds == "Arc,Arc" and len(pts) == 5 and pts[-1] == pts[0]


def test_track_end_is_a_half_circle():
    t = LineString([(0, 0), (10 * MM, 3 * MM)]).buffer(0.5 * MM, quad_segs=12)
    (s,), _ = _curves(t)
    assert [round(math.degrees(abs(a.sweep))) for a in s.outer.arcs if a] == [180, 180]
    assert len(s.outer.points) == 4
    assert s.polygon().area == pytest.approx(math.hypot(10, 3) * MM * MM + math.pi * 0.25 * MM ** 2, rel=1e-4)


def test_cut_segments_end_on_the_circle():
    """A pad with a track, and two crossing pads: the corners of the merge move from the chord onto the circle."""
    pad, track = _circle(0, 0, 2), box(0, -0.21 * MM, 5 * MM, 0.21 * MM)
    (s,), _ = _curves(pad.union(track))
    assert s.n_arcs == 1 and len(s.outer.points) == 4
    x = math.sqrt(1 - 0.21 ** 2) * MM
    assert min(math.hypot(p[0] - x, p[1] - 0.21 * MM) for p in s.outer.points) < 1e-10
    (s,), _ = _curves(_circle(0, 0, 2).union(_circle(1.3, 0.2, 2)))
    assert s.n_arcs == 2 and len(s.outer.points) == 2
    for p in s.outer.points:
        assert math.hypot(*p) == pytest.approx(1 * MM, abs=1e-9)
        assert math.hypot(p[0] - 1.3 * MM, p[1] - 0.2 * MM) == pytest.approx(1 * MM, abs=1e-9)


def test_polygons_stay_polygons():
    for n in (3, 8, 12, 32):
        (s,), failed = _curves(_circle(0, 0, 5, n))
        assert s.n_arcs == 0 and not failed and len(s.outer.points) == n
    rng = np.random.default_rng(1)
    t = np.sort(rng.uniform(0, 2 * np.pi, 60))
    r = 5 * MM * (1 + 0.002 * rng.uniform(-1, 1, 60))
    (s,), _ = _curves(Polygon(np.c_[r * np.cos(t), r * np.sin(t)]))
    assert s.n_arcs == 0


def test_bent_track_of_single_lines():
    """Tracks are drawn line by line: the round joint of two lines at any angle is one arc."""
    text = HEAD + "%ADD10C,1*%\nD10*\nX0Y0D02*\nX10000000Y0D01*\nX17000000Y3300000D01*\nX18000000Y12000000D01*\nM02*\n"
    (s,), _ = _curves(*R.read(text, 48, arcs=True).polygons())
    turn = [math.degrees(math.atan2(3.3, 7)), math.degrees(math.atan2(8.7, 1) - math.atan2(3.3, 7))]
    assert sorted(math.degrees(abs(a.sweep)) for a in s.outer.arcs if a) == pytest.approx(sorted([*turn, 180, 180]), abs=1e-3)


@pytest.mark.parametrize("sweep, w", [(340, 1.1), (350, 1.1), (100, 9), (30, 13)])
def test_arc_track_whose_ends_meet(sweep, w, monkeypatch):
    """An arc line whose round ends overlap each other or the inside of the turn, against 2880 segments."""
    a = math.radians(95)
    p0 = (6 * MM * math.cos(a), 6 * MM * math.sin(a))
    s, failed = _curves(*R.polygons_of(R._arc_track(p0, (0, 0), math.radians(sweep), w * MM, 48)))
    fine = R._arc_track(p0, (0, 0), math.radians(sweep), w * MM, 2880)
    assert not failed and len(s) == 1
    monkeypatch.setattr(A, "CHECK_STEP", 2 * math.pi / 2880)
    assert s[0].polygon().symmetric_difference(fine).area < 5e-5 * fine.area
    lines = [math.dist(p, q) for v in (s[0].outer, *s[0].holes)
             for p, q, arc in zip(v.points, v.points[1:] + v.points[:1], v.arcs) if arc is None]
    assert not lines


def test_arc_that_would_touch_its_neighbour_stays_straight():
    """A pad in a clearance hole 3 µm from a flat side of the neighbour's segments: the bulge would close the gap."""
    a = _circle(0, 0, 10)
    side = 5 * MM * math.cos(math.pi / 48)                # middle of a segment, 10.7 µm inside the circle
    t = math.pi / 48
    wall = shapely.affinity.rotate(box(side + 3e-6, -1e-5, side + 1 * MM, 1e-5), math.degrees(t), origin=(0, 0))
    out, failed = _curves(a, wall)
    assert failed == 2 and out[0].n_arcs == 0
    out, failed = _curves(a, shapely.affinity.translate(wall, 0.1 * MM, 0))
    assert not failed and out[0].n_arcs == 1


def test_arc_along_the_board_edge_stays_straight():
    board = _circle(0, 0, 20)
    s, _ = _curves(board, edge=board.boundary)
    assert s[0].n_arcs == 0
    s, _ = _curves(_circle(0, 0, 19), edge=board.boundary)
    assert s[0].n_arcs == 1


@pytest.mark.parametrize("seed", range(6))
def test_random_copper_against_a_fine_polygon(seed):
    """Pads, tracks and clearances merged at 48 segments and made round are the shape made of 1440 segments."""
    def shape(n):
        r = np.random.default_rng(seed)
        g = box(-6 * MM, -6 * MM, 6 * MM, 6 * MM) if seed % 2 else Polygon()
        for _ in range(12):
            x, y, d, w = r.uniform(-5, 5, 2).tolist() + r.uniform(0.4, 2.5, 2).tolist()
            x1, y1 = r.uniform(-5, 5, 2)
            line = LineString([(x * MM, y * MM), (x1 * MM, y1 * MM)])
            if seed % 2:
                g = g.difference(_circle(x, y, d, n))
            else:
                g = g.union(_circle(x, y, d, n)).union(line.buffer(w * MM / 8, quad_segs=n // 4))
        return R.polygons_of(g)
    s, _ = _curves(*shape(48))
    assert sum(v.n_arcs for v in s) >= 10
    fine, seg = shapely.union_all(shape(1440)), shapely.union_all(shape(48))
    got = shapely.union_all([v.polygon() for v in s])
    assert got.symmetric_difference(fine).area < 0.25 * seg.symmetric_difference(fine).area


def test_import_builds_exact_areas(tmp_path):
    text = HEAD + ("%ADD10C,3*%\n%ADD11C,0.5*%\nD10*\nX0Y0D03*\nX10000000Y0D03*\nD11*\nX0Y0D02*\nX10000000Y0D01*\n"
                   # ring of a 2 mm wide line, an arc track
                   "%ADD12C,2*%\nD12*\nG75*\nX20000000Y10000000D02*\nG03X20000000Y10000000I-5000000J0D01*\n"
                   "G01*\nX30000000Y0D02*\nG03X34000000Y4000000I0J4000000D01*\nM02*\n")
    p, d, rep = _import(tmp_path, text)
    got = _copper(p, d)
    a = 2 * math.pi * 1.5 ** 2 + 0.5 * 10 - 2 * (0.25 * math.sqrt(1.5 ** 2 - 0.25 ** 2) + 1.5 ** 2 * math.asin(0.25 / 1.5))
    ring = math.pi * (6 ** 2 - 4 ** 2)
    track = math.pi / 4 * (5 ** 2 - 3 ** 2) + math.pi
    assert sorted(v[0] for v in got.values()) == pytest.approx(sorted([a, ring, track]), rel=1e-7)
    assert rep.made["arcs"] == 2 + 2 + 4
    assert sorted(v[1].count("Line") for v in got.values()) == [0, 0, 2]      # only the sides of the straight track
    assert any("true arcs" in x for x in rep.lines)
    p, d, rep = _import(tmp_path, text, arcs=False)
    assert "arcs" not in rep.made
    assert all(set(v[1]) == {"Line"} for v in _copper(p, d).values())


def test_antipads_solid_copper_and_crop(tmp_path):
    """A plane with round clearances, cropped through one of them, as solid copper."""
    from hertzon.model import stackup as S
    text = HEAD + ("G36*\nX0Y0D02*\nX20000000Y0D01*\nX20000000Y10000000D01*\nX0Y10000000D01*\nX0Y0D01*\nG37*\n"
                   "%LPC*%\n%ADD10C,2*%\nD10*\nX5000000Y5000000D03*\nX10000000Y5000000D03*\nM02*\n")
    d0 = tmp_path / "x"
    d0.mkdir()
    (d0 / "b-F_Cu.gbr").write_text(text)
    files, job, jn = B.load([d0], arcs=True)
    pl = B.plan(files, job, jn, arcs=True)
    pl.crop = (0, 0, 10.3 * MM, 10 * MM)
    st = pl.stackup
    st.layers[st.copper()[0]].representation = S.SOLID
    p = Project()
    des = p.designs[0]
    des.units = "mm"
    B.build(p, des, pl)
    t = des.evaluator(p).length(st.layers[st.copper()[0]].thickness)
    (v, _), = _copper(p, des).values()
    r, c = 1.0, 0.3
    cut = math.pi - (r * r * math.acos(c / r) - c * math.sqrt(r * r - c * c))     # part of the hole left of the crop
    assert v * MM / t == pytest.approx(103 - math.pi - cut, rel=1e-6)


def test_hole_types_run_backwards():
    from hertzon.kernel import occ as K
    assert K._reversed_types("Line,Arc", 5) == "Line,Arc,Line"
    assert K._reversed_types("AngularArc:90:XY,Spline:4", 6) == "Spline:4,AngularArc:-(90):XY"
