"""Chip layouts (GDSII, OASIS): reading cells and layers, finding arcs and ports, the design that comes out, and the way back."""
import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import shapely
from shapely.geometry import Polygon, box

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
CHIP = ROOT / "examples" / "PhotonicChip.gds"

gdstk = pytest.importorskip("gdstk")

from hertzon.gds import curves, write  # noqa: E402
from hertzon.gds import layout as L  # noqa: E402
from hertzon.gds import model as M  # noqa: E402
from hertzon.gds import process as T  # noqa: E402
from hertzon.kernel import occ as K  # noqa: E402
from hertzon.model.design import Project  # noqa: E402
from hertzon.model.validate import validate  # noqa: E402
from hertzon.solver import scaling  # noqa: E402

pytestmark = pytest.mark.usefixtures("mesh_sizes_restored")


MEMORY = M.memory


@pytest.fixture(autouse=True)
def _any_computer(monkeypatch):
    """No processes of whoever runs the tests, and enough memory."""
    monkeypatch.setattr(T, "OWN", {})
    monkeypatch.setattr(M, "memory", lambda *a: (*MEMORY(*a)[:2], 999.0))
    yield
    scaling.activate(1.0)


def rect(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def bend(radius, width=0.5, n=100, at=(0.0, 0.0)):
    """A quarter of a ring from (0, 0) to the right and up, its corners on the grid of 1 nm as in a file."""
    a = np.linspace(-math.pi / 2, 0, n)
    arc = [(r * np.cos(t) + at[0], r * np.sin(t) + radius + at[1]) for r, s in ((radius + width / 2, a), (radius - width / 2, a[::-1])) for t in s]
    return np.round(arc, 3)


def layout(tmp_path, shapes, labels=(), name="chip.gds", cell="TOP", extra=None):
    """A file with one cell. SHAPES: (corners in um, layer, datatype)."""
    lib = gdstk.Library(unit=1e-6, precision=1e-9)
    c = lib.new_cell(cell)
    for pts, a, b in shapes:
        c.add(gdstk.Polygon(pts, a, b))
    for text, x, y in labels:
        c.add(gdstk.Label(text, (x, y), layer=1, texttype=10))
    if extra:
        extra(lib, c)
    path = tmp_path / name
    (lib.write_oas if name.endswith(".oas") else lib.write_gds)(str(path))
    return path


def coupler(tmp_path, name="coupler.gds"):
    """Two guides with a straight part 200 nm apart and S bends of three lines at each end, as the processes draw them."""
    half = [(-6, 1.75), (-4, 1.75), (-2, 0.35), (2, 0.35), (4, 1.75), (6, 1.75)]
    path = gdstk.FlexPath(half, 0.5, bend_radius=5, tolerance=1e-4, layer=1).to_polygons()[0].points
    return layout(tmp_path, [(np.round(path, 3), 1, 0), (np.round(path * (1, -1), 3), 1, 0)],
                  [("o1", -6, -1.75), ("o2", -6, 1.75), ("o3", 6, 1.75), ("o4", 6, -1.75)], name)


def built(project, des):
    """What the kernel says about the bodies of a design, and their boxes in um."""
    K.ensure_gmsh("hertzon_test_gds")
    K.gmsh.model.remove()
    K.gmsh.model.add("hertzon_test_gds")
    ev = scaling.enlarged(des, des.evaluator(project))
    ctx = K.build_design(des, ev)
    boxes = {n: [np.array(K.gmsh.model.occ.getBoundingBox(d, t)) * 1e6 / ev.enlarged for d, t in dt] for n, dt in ctx.built.items()}
    K.gmsh.model.remove()
    return dict(ctx.errors), boxes


# ------------------------------------------------------------------------------------------------
# reading
# ------------------------------------------------------------------------------------------------
def test_a_layer_may_be_several_joined():
    assert L.parse("1/0") == [("+", 1, 0)]
    assert L.parse(" 1/0 - 2/6 & 3 ") == [("+", 1, 0), ("-", 2, 6), ("&", 3, 0)]
    for bad in ("", "a", "1/0 2/0", "- 1/0", "1/0 -"):
        with pytest.raises(L.LayoutError):
            L.parse(bad)


@pytest.mark.parametrize("name", ["chip.gds", "chip.oas"])
def test_shapes_of_a_cell(tmp_path, name):
    def more(lib, c):
        tooth = lib.new_cell("TOOTH")
        tooth.add(gdstk.rectangle((0, 0), (0.3, 1), layer=2))
        c.add(gdstk.Reference(tooth, (0, 5), columns=20, rows=1, spacing=(0.6, 0)))
    y = L.load(layout(tmp_path, [(rect(0, 0, 1, 1), 1, 0), (rect(1, 0, 2, 1), 1, 0), (rect(2.001, 0, 3, 1), 1, 0), (rect(0.5, 0.25, 1.5, 0.75), 3, 1)],
                      name=name, extra=more))
    assert y.tops == ["TOP"] and y.layers("TOP") == {"1/0": 3, "2/0": 20, "3/1": 1}
    # drawn edge to edge, and with the gap of 1 nm of a turned piece: one shape
    assert [q.bounds for q in y.shapes("TOP", "1/0")] == [(0, 0, 3000, 1000)]
    assert [q.area for q in y.shapes("TOP", "1/0 - 3/1")] == [3e6 - 0.5e6]
    assert [q.bounds for q in y.shapes("TOP", "1/0 & 3/1")] == [(500, 250, 1500, 750)]
    assert len(y.shapes("TOP", "2/0")) == 20 and len(y.shapes("TOP", "1/0 + 2/0")) == 21
    assert [q.bounds for q in y.shapes("TOP", "1/0", (500, 0, 800, 2000))] == [(500, 0, 800, 1000)]
    assert y.size("TOP") == pytest.approx((0, 0, 11700, 6000)) and [n for n, _ in y.parts("TOP")] == ["TOOTH"]


def test_files_that_are_no_layout(tmp_path):
    with pytest.raises(L.LayoutError, match="does not exist"):
        L.load(tmp_path / "none.gds")
    (tmp_path / "text.gds").write_text("no layout")
    with pytest.raises(L.LayoutError, match="text.gds"):
        L.load(tmp_path / "text.gds")
    y = L.load(layout(tmp_path, [(rect(0, 0, 1, 1), 1, 0)]))
    with pytest.raises(L.LayoutError, match="no cell 'X'. It has: TOP"):
        y.shapes("X", "1/0")


def test_of_a_large_cell_only_an_area_is_read(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "LARGE", 30)
    y = L.load(layout(tmp_path, [(rect(i, -5, i + 0.5, 5), 1, 0) for i in range(0, 20, 2)]))
    assert y.large("TOP")
    with pytest.raises(L.LayoutError, match="too large"):
        y.shapes("TOP", "1/0")
    pl = M.plan(y)
    assert not pl.readable() and not pl.ports
    pl = M.plan(y, window=(3900, -2000, 4600, 2000))
    assert pl.readable() and [q.bounds for q in pl.shapes()["Core"]] == [(4000, -2000, 4500, 2000)]
    assert [(p.side, p.at, p.width) for p in pl.ports] == [("+y", 4250, 500), ("-y", 4250, 500)]


def test_the_process_is_the_one_that_knows_the_layers():
    assert T.match(["1/0", "1/10", "68/0", "2/6"]) == "gdsfactory"
    assert T.match(["1/0", "1/10", "68/0", "99/0", "10/0"]) == "SiEPIC EBeam"
    assert T.match(["3/0", "6/0", "99/0", "100/0"]) == "CORNERSTONE 220 nm silicon"
    assert T.match(["203/0", "100/0"]) == "CORNERSTONE 300 nm nitride"
    mine = T.Process((T.Layer("7/0 - 8/0", "Guide", T.NITRIDE, "0nm", "800nm"),), {"9/0": "text"}, around="air")
    T.OWN["Mine"] = mine
    assert T.match(["7/0", "9/0", "1/0"]) == "Mine"
    assert T.read(T.dump({"Mine": mine})) == {"Mine": mine}
    assert T.read("rubbish") == {} and T.read("[1]") == {} and T.read("") == {}


# ------------------------------------------------------------------------------------------------
# lines and arcs
# ------------------------------------------------------------------------------------------------
def test_corners_of_a_bend_become_two_arcs():
    ring = Polygon(bend(5) * 1000)
    shape, = curves.outlines([ring])
    assert shape.n_arcs == 2 and len(shape.outer.points) == 4 and not shape.holes
    # the arcs pass all corners of the file within the rounding
    for radius, count in ((5250, 0), (4750, 0)):
        d = [abs(math.dist(q, (0, 5000)) - radius) for q in np.asarray(ring.exterior.coords) if abs(math.dist(q, (0, 5000)) - radius) < 50]
        assert len(d) >= 100 and max(d) < 1


def test_a_ring_is_two_circles():
    t = np.linspace(0, 2 * np.pi, 181)[:-1]
    ring = Polygon(np.round(3250 * np.c_[np.cos(t), np.sin(t)]), [np.round(2750 * np.c_[np.cos(t), np.sin(t)])])
    shape, = curves.outlines([ring])
    assert len(shape.holes) == 1 and shape.n_arcs == len(shape.outer.points) + len(shape.holes[0].points) <= 8
    # an octagon stays one
    t = np.arange(8) * np.pi / 4
    shape, = curves.outlines([Polygon(np.round(3000 * np.c_[np.cos(t), np.sin(t)]))])
    assert shape.n_arcs == 0 and len(shape.outer.points) == 8


# ------------------------------------------------------------------------------------------------
# ports
# ------------------------------------------------------------------------------------------------
def test_ports_keep_the_numbers_of_their_labels(tmp_path):
    cross = [(rect(-5, -0.25, 5, 0.25), 1, 0), (rect(-0.25, -5, 0.25, 5), 1, 0)]
    ports = M.plan(L.load(layout(tmp_path, cross))).ports
    assert [(p.number, p.side, p.at, p.width) for p in ports] == [(1, "-x", 0, 500), (2, "+y", 0, 500), (3, "+x", 0, 500), (4, "-y", 0, 500)]
    ports = M.plan(L.load(layout(tmp_path, cross, [("o3", -5, 0), ("o1", 5, 0), ("in", 0, 5), ("o3", 0, -5)]))).ports
    assert {p.side: (p.number, p.label) for p in ports} == {"-x": (3, "o3"), "+x": (1, "o1"), "+y": (2, "in"), "-y": (4, "o3")}


def test_what_is_no_port(tmp_path):
    t = np.linspace(0, 2 * np.pi, 200)
    ring = np.round(np.r_[3.25 * np.c_[np.cos(t), np.sin(t)], 2.75 * np.c_[np.cos(t), np.sin(t)][::-1]], 3)
    bus = rect(-6, -3.95, 6, -3.45)
    ports = M.plan(L.load(layout(tmp_path, [(ring, 1, 0), (bus, 1, 0)]))).ports
    assert [(p.side, p.at) for p in ports] == [("-x", -3700), ("+x", -3700)]             # not where the ring touches the upper edge
    # the tip of a taper, and the teeth of a grating
    taper = [(0, -0.05), (10, -0.25), (10, 0.25), (0, 0.05)]
    assert [p.side for p in M.plan(L.load(layout(tmp_path, [(taper, 1, 0)]))).ports] == ["+x"]
    teeth = [(rect(0.63 * i, -2, 0.63 * i + 0.32, 2), 1, 0) for i in range(12)]
    assert [p.side for p in M.plan(L.load(layout(tmp_path, [*teeth, (rect(-5, -0.25, 0.1, 0.25), 1, 0)]))).ports] == ["-x"]


def test_a_rib_has_one_port_on_its_core(tmp_path):
    y = L.load(layout(tmp_path, [(rect(0, -0.25, 6, 0.25), 1, 0), (rect(0, -3, 6, 3), 3, 0)]))
    pl = M.plan(y)
    assert pl.process == "gdsfactory" and [(q.name, q.source, q.thickness) for q in pl.used()] == [("Core", "1/0", "220nm"), ("Slab90", "3/0", "90nm")]
    assert [(p.side, p.layer, p.width) for p in pl.ports] == [("-x", "Core", 500), ("+x", "Core", 500)]


# ------------------------------------------------------------------------------------------------
# the design
# ------------------------------------------------------------------------------------------------
def test_design_of_a_coupler(tmp_path):
    project = Project("P")
    pl = M.plan(L.load(coupler(tmp_path)))
    assert [(p.number, p.side, p.at, p.label) for p in pl.ports] == [(1, "-x", -1750, "o1"), (2, "-x", 1750, "o2"), (3, "+x", 1750, "o3"), (4, "+x", -1750, "o4")]
    des, rep = M.insert(project, pl, project.designs[0])
    assert project.designs == [des] and des.name == "TOP" and not rep.warnings
    assert not [i for i in validate(project, des) if i.level == "error"]
    errors, bodies = built(project, des)
    assert not errors
    # the upper half of silicon 220 nm high, longer by the lead at both ends
    for name in ("Core1", "Core2"):
        (x0, _, z0, x1, _, z1), = (b for b in bodies[name])
        assert (x0, x1, z0, z1) == pytest.approx((-6.5, 6.5, 0.11, 0.22), abs=2e-3)
    assert {e.name: (e.props["PortNumber"], e.props["NumberOfModes"], e.props["DeembedDistance"]) for e in des.excitations} \
        == {f"o{k}": (str(k), "1", "lead") for k in (1, 2, 3, 4)}
    assert {b.name: (b.kind, b.props.get("Type")) for b in des.boundaries} == {"Open": ("Radiation", None), "Middle": ("Symmetry", "Perfect H")}
    assert des.variables["Core_t"] == "220nm" and des.variables["lead"] == "500nm"
    assert {m.objects[0]: m.props["MaxLength"] for m in des.mesh_ops}["Cladding"] == "210nm"
    assert [r.name for r in des.reports] == ["Transmission", "Reflection", "Loss"]
    assert des.reports[0].traces == [f"dB(S({k},1))" for k in (2, 3, 4)]
    # a second one stands beside the first, and S counts the ports that are used
    pl = M.plan(pl.layout, light="TM")
    pl.ports[1].use = False
    other, _ = M.insert(project, pl, des)
    assert [d.name for d in project.designs] == ["TOP", "TOP_2"] and other.boundaries[1].props["Type"] == "Perfect E"
    assert {e.props["NumberOfModes"] for e in other.excitations} == {"1"} and other.reports[0].traces == ["dB(S(2,1))", "dB(S(3,1))"]


def test_a_port_has_the_modes_of_the_light_that_was_asked_for(tmp_path):
    def modes(shapes, **kw):
        pl = M.plan(L.load(layout(tmp_path, shapes)), **kw)
        return [M.scene(pl).modes[p.number] for p in pl.ports]

    # one of them is enough, the port absorbs all other light: a strip of 220 nm silicon in oxide leads two TE modes from about 450 nm
    # of width and three from about 800 nm
    strip = [[(rect(0, -w / 2, 6, w / 2), 1, 0)] for w in (0.4, 0.5, 1.0)]
    assert [modes(s)[0] for s in strip] == [(1, (1,))] * 3
    assert [modes(s, light="TM")[0] for s in strip[:2]] == [(1, (1,)), (1, (1,))]
    assert modes(strip[1], modes=5)[0] == (5, (1,))
    # in air light of both polarizations is solved, and the TM mode is the second one. All modes of the guide then, its number may be wrong
    assert modes(strip[1], around="air")[0] == (1, (1,))
    assert [modes(s, light="TM", around="air")[0] for s in strip[:2]] == [(2, (2,)), (3, (2,))]
    assert modes(strip[1], light="TM", around="air", modes=1)[0] == (2, (2,))
    assert modes(strip[1], light="TE and TM")[0] == (3, (1, 2))
    # with a slab beside the guide modes of the slab come before the TM mode, and nobody knows how many
    rib = [*strip[2], (rect(0, -3, 6, 3), 2, 0)]
    assert modes(rib)[0] == (1, (1,)) and modes(rib, light="TM")[0][0] == M.MOST_MODES
    project = Project("P")
    des, rep = M.insert(project, M.plan(L.load(layout(tmp_path, strip[1])), light="TM", around="air"), project.designs[0])
    assert des.reports[0].traces == ["dB(S(P2_M2,P1_M2))"] and des.field_plots[0].props["port"] == "2"
    assert "the TM mode is taken to be number 2 " in rep.warnings[0]
    des, rep = M.insert(project, M.plan(L.load(layout(tmp_path, strip[1])), light="TE and TM"), des)
    assert [r.traces for r in des.reports[:2]] == [["dB(S(P2_M1,P1_M1))", "dB(S(P2_M2,P1_M2))"], ["dB(S(P1_M1,P1_M1))", "dB(S(P1_M2,P1_M2))"]]
    assert len(des.reports[2].traces) == 2 and "the TM mode is taken to be number 2 " in rep.warnings[0]
    # nitride under air: TE and TM lie close together in the narrow end only. A name stands for the port with one mode too
    taper = [(0, -0.3), (1, -0.3), (5, -0.8), (6, -0.8), (6, 0.8), (5, 0.8), (1, 0.3), (0, 0.3)]
    des, rep = M.insert(project, M.plan(L.load(layout(tmp_path, [(taper, 34, 0)])), around="air"), des)
    assert [e.props["NumberOfModes"] for e in des.excitations] == ["2", "1"] and des.reports[0].traces == ["dB(S(P2,P1_M1))"]
    assert "the TE mode is taken to be number 1 " in rep.warnings[0]
    assert "Port 1: left, at y = 0 um, guide 0.6 um wide, 2 modes." in rep.lines


def test_sizes_follow_their_variables(tmp_path):
    project = Project("P")
    des, _ = M.insert(project, M.plan(L.load(layout(tmp_path, [(rect(0, -0.25, 4, 0.25), 1, 0)]))), project.designs[0])
    des.variables.update(Core_t="300nm", lead="1um", above="0.8um")
    errors, bodies = built(project, des)
    assert not errors
    (x0, _, z0, x1, _, z1), = bodies["Core"]
    assert (x0, x1, z0, z1) == pytest.approx((-1, 5, 0.15, 0.3), abs=2e-3)
    (x0, _, z0, x1, _, z1), = bodies["Cladding"]
    assert (x0, x1, z0, z1) == pytest.approx((-1, 5, 0.15, 1.1), abs=2e-3)
    (x0, _, _, x1, _, _), = bodies["PortFace1"]
    assert (x0, x1) == pytest.approx((-1, -1), abs=2e-3)


def test_layers_above_each_other_and_two_claddings(tmp_path):
    project = Project("P")
    y = L.load(layout(tmp_path, [(rect(0, -0.25, 6, 0.25), 1, 0), (rect(0, -3, 6, 3), 3, 0), (rect(1, -0.2, 2, 0.2), 41, 0)]))
    des, rep = M.insert(project, M.plan(y, around="air", light="TE and TM", modes=2), project.designs[0])
    errors, bodies = built(project, des)
    assert not errors and {"Core", "Slab90", "Cladding", "Cladding_Below"} <= set(bodies)
    assert [b.kind for b in des.boundaries] == ["Radiation"] and "below" in des.variables         # no half model
    assert rep.not_loaded == ["layer 41/0 (metal)"]
    assert des.reports[0].traces == ["dB(S(P2_M1,P1_M1))", "dB(S(P2_M3,P1_M3))"] and des.field_plots[0].props["port"] == "1"
    assert [e.props["NumberOfModes"] for e in des.excitations] == ["3", "3"] and "the TM mode is taken to be number 3 " in rep.warnings[0]
    assert M.scene(M.plan(y, light="TM")).modes[1] == (M.MOST_MODES, (3,))     # which one it is shows after the solution: modes of the slab come before it


def test_the_cladding_goes_along_with_a_bend_when_that_saves_volume(tmp_path):
    project = Project("P")
    pl = M.plan(L.load(layout(tmp_path, [(bend(10), 1, 0)])))
    sc = M.scene(pl)
    assert sc.along and sc.cladding.area < 0.75 * box(*sc.cladding.bounds).area
    des, _ = M.insert(project, pl, project.designs[0])
    assert not built(project, des)[0] and "side" not in des.variables
    assert des.obj("Core").history[0].props["SegmentTypes"].count("A") == 2


def test_an_area_of_a_chip(tmp_path):
    """The guides an area cuts go on to the wall, and the origin moves there when it is far out."""
    project = Project("P")
    y = L.load(layout(tmp_path, [(rect(0, 500, 400, 500.5), 1, 0)]))
    pl = M.plan(y, window=(100e3, 498e3, 104e3, 502e3))
    assert [(p.side, p.at) for p in pl.ports] == [("-x", 500250), ("+x", 500250)]
    des, rep = M.insert(project, pl, project.designs[0])
    assert any("The origin of the design is the point (100, 500) um of the layout" in q for q in rep.lines)
    (x0, y0, _, x1, y1, _), = built(project, des)[1]["Core"]
    assert (x0, y0, x1, y1) == pytest.approx((-0.5, 0, 4.5, 0.5), abs=2e-3)


def test_what_cannot_be_made_says_why(tmp_path):
    y = L.load(layout(tmp_path, [(rect(0, -0.25, 4, 0.25), 1, 0)]))
    with pytest.raises(L.LayoutError, match="no process 'X'"):
        M.plan(y, process="X")
    pl = M.plan(y)
    pl.layers[0].thickness = "0nm"
    with pytest.raises(L.LayoutError, match="no thickness"):
        M.build(Project("P"), Project("P").designs[0], pl)
    pl = M.plan(y)
    pl.layers[0].material = T.SILICA
    with pytest.raises(L.LayoutError, match="no layer that is used guides light"):
        M.scene(pl)
    # a plate of silicon as large as a chip
    pl = M.plan(L.load(layout(tmp_path, [(rect(0, 0, 2000, 2000), 1, 0)])))
    with pytest.raises(L.LayoutError, match="million tetrahedra"):
        M.scene(pl)


def test_closed_rings_ask_for_the_fine_mesh(tmp_path):
    t = np.linspace(0, 2 * np.pi, 200)
    ring = np.round(np.r_[3.25 * np.c_[np.cos(t), np.sin(t)], 2.75 * np.c_[np.cos(t), np.sin(t)][::-1]], 3)
    y = L.load(layout(tmp_path, [(ring, 1, 0), (rect(-6, -3.95, 6, -3.45), 1, 0)]))
    _, rep = M.insert(p := Project("P"), M.plan(y), p.designs[0])
    assert any("closed ring" in w for w in rep.warnings)
    _, rep = M.insert(p := Project("P"), M.plan(y, fine=True), p.designs[0])
    assert not any("closed ring" in w for w in rep.warnings) and p.designs[0].mesh_ops[0].props["MaxLength"] == "60nm"


# ------------------------------------------------------------------------------------------------
# writing
# ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["out.gds", "out.oas"])
def test_there_and_back(tmp_path, name):
    """A layout made into a design and written again is the same within 2 nm, with its labels."""
    source = L.load(coupler(tmp_path))
    des, _ = M.insert(p := Project("P"), M.plan(source), p.designs[0])
    s = write.sections(p, des)
    assert [(g.material, g.layer, g.use, g.bodies) for g in s.groups if g.use] == [("silicon_optical", "1/0", True, ["Core1", "Core2"])]
    lines = write.save(s, tmp_path / name)
    assert lines[0].startswith("Layer 1/0: 2 shapes of silicon_optical") and lines[1] == "Labels on layer 1/10: o1, o2, o3, o4"
    back = L.load(tmp_path / name)
    a, b = (shapely.union_all(q.shapes("TOP", "1/0")) for q in (source, back))
    assert shapely.hausdorff_distance(a.boundary, b.boundary) < 2.5
    assert sorted(back.labels("TOP")) == [("o1", -6000, -1750), ("o2", -6000, 1750), ("o3", 6000, 1750), ("o4", 6000, -1750)]
    # with the leads it is longer
    write.save(s, tmp_path / name, labels=False, leads=True, cell="Long")
    back = L.load(tmp_path / name)
    assert back.tops == ["Long"] and back.size("Long")[0] == pytest.approx(-6500) and not back.labels("Long")


def test_a_shipped_example_as_a_layout(tmp_path):
    p = Project.load(ROOT / "examples" / "Photonics_DirectionalCoupler.hzn")
    s = write.sections(p, p.designs[0])
    write.save(s, tmp_path / "coupler.gds")
    pl = M.plan(L.load(tmp_path / "coupler.gds"))
    assert [(q.name, q.source) for q in pl.used()] == [("Core", "1/0")] and len(pl.ports) == 4
    assert {p.width for p in pl.ports} == {450.0}


@pytest.mark.parametrize("cell, ports, bodies, not_loaded, hint", [
    ("Splitter", 3, 1, 0, ""), ("Coupler", 4, 2, 0, ""), ("Crossing", 4, 1, 0, ""), ("Ring", 2, 2, 0, "closed ring"), ("Heater", 2, 2, 1, "")])
def test_the_cells_of_the_shipped_chip(cell, ports, bodies, not_loaded, hint):
    des, rep = M.insert(p := Project("P"), M.plan(L.load(CHIP), cell), p.designs[0])
    assert des.name == cell and [e.name for e in des.excitations] == [f"o{k}" for k in range(1, ports + 1)]
    assert sum(o.material == T.SILICON for o in des.objects) == bodies and len(rep.not_loaded) == not_loaded
    assert hint in " ".join(rep.warnings) if hint else not rep.warnings
    assert not [i for i in validate(p, des) if i.level == "error"]


def test_mesh_and_memory_of_a_model(monkeypatch):
    """The splitter of the shipped chip had 58,579 tetrahedra at the start and took 7.9 GB. A model that is not halved needs more for each."""
    y = L.load(CHIP)
    sc = M.scene(pl := M.plan(y, "Splitter"))
    n = M.tetrahedra(pl, sc)
    first, refined, _ = MEMORY(pl, sc, n)
    assert n == pytest.approx(58579, rel=0.2) and refined == pytest.approx(7.9, rel=0.2) and 0.7 * refined < first < 0.9 * refined
    both = M.plan(y, "Splitter", light="TE and TM")
    assert MEMORY(both, M.scene(both), n)[1] > 1.3 * refined
    for have, hint in ((4.0, "Choose a smaller area"), (refined, "stops after the first one")):
        monkeypatch.setattr(M, "memory", lambda *a, have=have: (first, refined, have))
        _, rep = M.insert(p := Project("P"), pl, p.designs[0])
        assert hint in rep.warnings[0]


def test_layers_of_the_file(tmp_path):
    des, _ = M.insert(p := Project("P"), M.plan(L.load(layout(tmp_path, [(rect(0, -0.25, 4, 0.25), 1, 0)]))), p.designs[0])
    s = write.sections(p, des)
    write.assign(s, p, "CORNERSTONE 220 nm silicon", halved=True)
    assert [g.layer for g in s.groups if g.use] == ["3/0"]
    with pytest.raises(L.LayoutError, match="no process 'X'"):
        write.assign(s, p, "X")
    next(g for g in s.groups if g.use).layer = "3/0 & 6/0"
    write.save(s, tmp_path / "two.gds")
    assert L.load(tmp_path / "two.gds").layers("TOP") == {"3/0": 1, "6/0": 1}
    for g in s.groups:
        g.use = False
    with pytest.raises(L.LayoutError, match="no body"):
        write.save(s, tmp_path / "none.gds")


# ------------------------------------------------------------------------------------------------
# the window
# ------------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def app():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_import_dialog(app, tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox

    from hertzon.gui.gds_import_dialog import GdsImportDialog
    project = Project("P")
    w = GdsImportDialog(None, SimpleNamespace(project=project), coupler(tmp_path))
    assert w.name.text() == "coupler.gds" and w.process.currentText() == "gdsfactory" and w.ok.isEnabled()
    assert [w.ports.item(r, 0).text() for r in range(w.ports.rowCount())] == ["1", "2", "3", "4"]
    assert "Core: 2 shapes of layer 1/0, silicon_optical" in w.report.toPlainText() and len(w.view.numbers) == 4
    # another thickness is another process. A port that is unchecked and numbers that are changed stay when the ports are looked for again
    w.ports.item(3, 0).setCheckState(Qt.Unchecked)
    w.ports.item(0, 0).setText("2")
    w.layers.item(0, 4).setText("250nm")
    w._update()
    assert w.process.currentIndex() == -1 and [(p.number, p.use) for p in w.plan.ports] == [(2, True), (1, True), (3, True), (4, False)]
    # a layer that cannot be read keeps its old text, a layer without light says so
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a: told.append(a[-1])))
    told = []
    w.layers.item(0, 0).setText("1/0 /")
    assert len(told) == 1 and w.plan.layers[0].source == "1/0"
    w._material_chosen(0, T.SILICA)
    w._update()
    assert not w.ok.isEnabled() and w.report.toPlainText().startswith("No layer that is used guides light here")
    w._material_chosen(0, T.NITRIDE)
    w._area_drawn((-1.5e-6, -3e-6, 1.5e-6, 3e-6))
    w.accept()
    assert w.result() is w.plan
    des, _ = M.insert(project, w.plan, project.designs[0])
    assert des.variables["Core_t"] == "250nm" and des.obj("Core1").material == T.NITRIDE and len(des.excitations) == 4


def test_an_area_of_a_cell_that_is_too_large(app, tmp_path):
    """A plate as large as the chip: the report says so, and an area next to it can still be chosen."""
    from hertzon.gui.gds_import_dialog import GdsImportDialog
    path = layout(tmp_path, [(rect(0, 0, 2000, 2000), 1, 0), (rect(-10, 5, 0, 5.5), 1, 0)])
    w = GdsImportDialog(None, SimpleNamespace(project=Project("P")), path)
    assert not w.ok.isEnabled() and "million tetrahedra" in w.report.toPlainText() and w.layers.rowCount() == 1
    w._area_drawn((-8e-6, 3e-6, -4e-6, 8e-6))
    w._update()
    assert w.ok.isEnabled() and [p.side for p in w.plan.ports] == ["-x", "+x"]


def test_export_dialog(app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    from hertzon.gui.gds_export_dialog import GdsExportDialog
    des, _ = M.insert(p := Project("P"), M.plan(L.load(coupler(tmp_path))), p.designs[0])
    w = GdsExportDialog(None, p, des)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(tmp_path / "saved"), "OASIS (*.oas)")))
    w._export()
    assert Path(w.path) == tmp_path / "saved.oas" and L.load(w.path).layers("TOP") == {"1/0": 2}
    w.close()


def test_the_shipped_chip_in_the_menu_of_examples(app):
    from PySide6.QtWidgets import QMenu

    from hertzon.gui.main_window import MainWindow
    w = SimpleNamespace(example_menu=QMenu(), opened=[], doc=SimpleNamespace(project=Project("P")), project_tree=SimpleNamespace(rebuild=lambda: None),
                        file_close=lambda: True, _update_title=lambda: None, import_gds=lambda path: w.opened.append(path), import_pcb=None)
    w.import_example = lambda path: MainWindow.import_example(w, path)
    MainWindow._fill_examples(w)
    row = next(a for a in w.example_menu.actions() if a.text().startswith("PhotonicChip"))
    row.trigger()
    assert row.text() == "PhotonicChip (GDS layout, to import)..." and w.opened == [str(CHIP)] and w.doc.project.name == "PhotonicChip"


# ------------------------------------------------------------------------------------------------
# the tools of an AI assistant
# ------------------------------------------------------------------------------------------------
@pytest.fixture()
def call(tmp_path, monkeypatch):
    from hertzon.mcp import tools
    from hertzon.mcp.protocol import Server
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))      # no live Hertzon window
    monkeypatch.setenv("HERTZON_MCP_MODE", "file")
    tools.S.default_path = None
    tools.S.designs.clear()
    server = Server("hertzon", "test", tools.INSTRUCTIONS, tools.TOOLS)

    def run(tool, **args):
        r = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}})["result"]
        text = "\n".join(c["text"] for c in r["content"] if c["type"] == "text")
        return text if r["isError"] else json.loads(text)
    return run


def test_tools(call, tmp_path):
    file, project = str(coupler(tmp_path)), str(tmp_path / "chip.hzn")
    r = call("read_gds", file=file)
    assert r["cell"] == "TOP" and r["process"] == "gdsfactory" and len(r["ports"]) == 4 and r["estimate"]["tetrahedra"] > 1000
    call("create_project", path=project)
    assert "No such port" in call("import_gds", file=file, ports=["o9"])
    r = call("import_gds", file=file, ports=["o1", 4], start="1540nm", stop="1560nm", name="Two", layers=[{"name": "Core", "thickness": "250nm"}])
    assert r["design"] == "Two" and [p["number"] for p in r["ports"]] == [1, 4] and "geometry_errors" not in r
    des = Project.load(project).design("Two")
    assert des.variables["Core_t"] == "250nm" and des.setups[0].sweeps[0].props["Start"] == "1540nm" and len(des.excitations) == 2
    r = call("export", kind="gds", path=str(tmp_path / "out"), base="COUPLER")
    assert r["written"].endswith("out.gds") and L.load(r["written"]).tops == ["COUPLER"]
    assert "no process 'X'" in call("export", kind="gds", path=str(tmp_path / "out"), process="X")


def test_the_shipped_chip_by_tools(call, tmp_path):
    chip = call("list_examples")["chip_layouts"][0]
    assert chip["name"] == "PhotonicChip" and chip["file"] == str(CHIP)
    assert {c["name"] for c in call("read_gds", file=chip["file"])["cells"]} == {"Chip"}
    call("create_project", path=str(tmp_path / "chip.hzn"))
    r = call("import_gds", file=chip["file"], cell="Splitter")
    assert r["design"] == "Splitter" and [p["label"] for p in r["ports"]] == ["o1", "o2", "o3"] and not r["warnings"] and not r["not_loaded"]
