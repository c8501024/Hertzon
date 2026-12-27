"""Export of the 3D view: PNG in any resolution, PDF, SVG and EPS as shapes, and the lettering for LaTeX."""
import re
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

pv = pytest.importorskip("pyvista")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
shapely = pytest.importorskip("shapely")

from PIL import Image                                                    # noqa: E402
from hertzon.paper_export import PRESETS, TexLabel, tex_escape, write_pdf_tex     # noqa: E402
from hertzon.gui import view_vector as V                                 # noqa: E402
from hertzon.gui.view_export import ViewExport, export_view              # noqa: E402

COLUMN = dict(width_mm=88.9, font_pt=8, background="white", cube=False, grid=False)


@pytest.fixture()
def view():
    from hertzon.gui.doc import Document
    from hertzon.gui.viewer import ModelerView
    from hertzon.model.design import Project
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    project = Project()
    d = project.designs[0]
    d.add_object("CreateBox", "Board", Position="-20mm,-20mm,0mm", XSize="40mm", YSize="40mm", ZSize="2mm")
    d.add_object("CreateRectangle", "Patch", Position="-10mm,-10mm,2mm", XSize="20mm", YSize="20mm")
    d.obj("Board").color, d.obj("Patch").color = "#2f8f6f", "#e08040"
    doc = Document(project)
    doc.rebuild()
    v = ModelerView(doc)
    v.resize(800, 600)
    v.show()
    app.processEvents()
    v.refresh_geometry()
    v.view("iso")
    v.plotter.render()
    yield v
    v.close()


def shot(v):
    v.plotter.render()
    return v.plotter.screenshot(return_img=True)


def draw(scene, size):
    """The shapes of a scene as pixels, drawn by matplotlib's own renderer."""
    import tempfile
    path = Path(tempfile.mkdtemp()) / "scene.png"
    V.write_scene(str(path), scene, (size[0] / 100, size[1] / 100), size, 100)
    return np.asarray(Image.open(path).convert("RGB")).astype(int)


def test_png_as_on_screen_is_the_screen(view, tmp_path):
    before = shot(view)
    r = export_view(view, str(tmp_path / "a.png"), ViewExport())
    assert (r.width, r.height) == (before.shape[1], before.shape[0])
    assert np.array_equal(np.asarray(Image.open(r.path)), before)


@pytest.mark.parametrize("name, width", [("IEEE_TAP_SingleColumn", 2100), ("IEEE_TAP_DoubleColumn", 4296)])
def test_templates_set_the_printed_width_and_leave_the_view_as_it_was(view, tmp_path, name, width):
    before, p = shot(view), PRESETS[name]
    r = export_view(view, str(tmp_path / "a.png"), ViewExport(width_mm=p.width_mm, dpi=p.dpi, font_pt=p.font_pt,
                                                              background=p.background, cube=False))
    img = Image.open(r.path)
    assert img.size == (width, round(width * before.shape[0] / before.shape[1]))
    assert img.info["dpi"][0] == pytest.approx(p.dpi, abs=0.1)
    assert np.asarray(img)[5, 5].tolist() == [255, 255, 255]
    assert np.array_equal(shot(view), before)


def test_transparent_background(view, tmp_path):
    r = export_view(view, str(tmp_path / "a.png"), ViewExport(**{**COLUMN, "dpi": 200, "background": "transparent"}))
    px = np.asarray(Image.open(r.path))
    h, w = px.shape[:2]
    assert px.shape[2] == 4 and px[3, 3, 3] == 0
    assert px[int(h * 0.42), w // 2 + w // 12, 3] == 255            # on the model


@pytest.mark.parametrize("ortho", [True, False])
def test_shapes_look_like_the_picture(view, tmp_path, ortho):
    from hertzon.gui import view_export as E
    view.set_orthographic(ortho)
    opt = ViewExport(**{**COLUMN, "dpi": 200, "axes": False, "scale_bar": False})
    picture = E.render_picture(view, opt).astype(int)
    W, H, unit, dpi = E.geometry(view, opt)
    with E._undo_list() as undo:
        E._apply_choices(view, opt, undo)
        with E._sized(view, W, H, unit, False), E._without_ssaa(view):
            view.plotter.render_window.Render()
            scene = V.collect(view, ((1, 1, 1), (1, 1, 1)))
    # colour by colour, but for the pixels along the edges
    differs = np.abs(draw(scene, (W, H)) - picture).max(axis=2) > 6
    assert differs.mean() < 0.03
    assert (picture.min(axis=2) < 250).mean() > 0.1


def test_vector_files_hold_shapes_and_text(view, tmp_path):
    for ext in ("svg", "pdf", "eps"):
        r = export_view(view, str(tmp_path / f"a.{ext}"), ViewExport(**COLUMN))
        assert r.shapes and not r.note, r.note
    svg = (tmp_path / "a.svg").read_text()
    assert "<image" not in svg and "(mm)" in svg
    assert re.search(r'<svg[^>]* width="252(\.0*)?pt"', svg)
    r = export_view(view, str(tmp_path / "b.svg"), ViewExport(**COLUMN, shapes=False))
    assert not r.shapes and "<image" in (tmp_path / "b.svg").read_text()
    assert "(mm)" in (tmp_path / "b.svg").read_text()


def test_fields_become_a_picture_and_the_colour_bar_stays_text(view, tmp_path):
    from hertzon.gui.fields import _bar
    s = pv.Plane(center=(0, 0, 0.01), i_size=0.02, j_size=0.02)
    s["E"] = s.points[:, 0]
    view.set_overlay("f", [(s, dict(scalars="E", cmap="jet", scalar_bar_args=_bar("Mag_E", "V/m")))])
    r = export_view(view, str(tmp_path / "a.pdf"), ViewExport(**COLUMN, latex=True))
    assert not r.shapes and "fields" in r.note
    tex = Path(r.tex_path).read_text()
    assert r"Mag\_E [V/m]" in tex and "(mm)" in tex and tex.count(r"\put(") >= 1 + 4 + 4
    assert " f}" not in tex and "0.005" in tex and "0.0099" not in tex      # round numbers, not the ends of the range


def test_ticks_of_the_colour_bar_are_round():
    assert [t for _, t in V._ticks(-0.1198, 0.1198, False)] == ["−0.10", "−0.05", "0.00", "0.05", "0.10"]
    assert [t for _, t in V._ticks(-40, 0, False)][-1] == "0"
    assert [t for _, t in V._ticks(0.1, 1000, True)] == ["0.1", "1", "10", "100", "1000"]
    assert V._ticks(2.0, 2.0, False) == [(0.5, "2")]


def test_translucent_model_in_eps_is_a_picture_and_says_so(view, tmp_path):
    view.doc.design.obj("Board").transparency = 0.6
    view.restyle_all()
    r = export_view(view, str(tmp_path / "a.eps"), ViewExport(**COLUMN))
    assert not r.shapes and "translucent" in r.note
    assert export_view(view, str(tmp_path / "a.pdf"), ViewExport(**COLUMN)).shapes


def test_helpers_can_be_left_out(view, tmp_path):
    r = export_view(view, str(tmp_path / "a.pdf"), ViewExport(**COLUMN, latex=True, axes=False))
    tex = Path(r.tex_path).read_text()
    assert "(mm)" in tex and "bfseries X" not in tex
    r = export_view(view, str(tmp_path / "a.pdf"), ViewExport(**COLUMN, latex=True, scale_bar=False))
    tex = Path(r.tex_path).read_text()
    assert "(mm)" not in tex and "bfseries X" in tex


def face(pts, z, rank=0, opacity=1.0):
    """A polygon with the depth z(x, y) = z @ (x, y, 1)."""
    return V.Face(shapely.Polygon(pts), np.array(z, float), (1, 0, 0), opacity, (0, rank))


def test_faces_are_sorted_and_cut_where_they_cross():
    square = [(0, 0), (10, 0), (10, 10), (0, 10)]
    near, far = face(square, (0, 0, 0.1)), face(square, (0, 0, 0.5))
    assert V.sort_faces([near, far]) == [far, near]
    low, high = face(square, (0, 0, 0.1), 0), face(square, (0, 0, 0.1), 1)
    assert V.sort_faces([high, low]) == [low, high]                 # one plane: the later one is seen
    out = V.sort_faces([face(square, (0.1, 0, -0.5)), face(square, (0, 0, 0))])
    assert len(out) == 3 and sum(f.shape.area for f in out) == pytest.approx(200)


def test_three_faces_in_a_circle_are_refused():
    bars = [face([(0, 0), (10, 0), (10, 1), (0, 1)], (0.1, 0, 0)),          # in front at the left, behind at the right
            face([(9, 0), (10, 0), (10, 10), (9, 10)], (0, 0.1, 0.5)),
            face([(0, 0), (1, 0), (10, 10), (9, 10)], (0, 0, 0.95 / 2 + 0.3))]
    try:
        out = V.sort_faces(bars)
    except V.NotPossible as e:
        assert "circle" in str(e)
    else:
        for i, a in enumerate(out):                                         # or a correct order was found
            for b in out[i + 1:]:
                c = a.shape.intersection(b.shape)
                if c.area > V.MIN_AREA:
                    x, y = c.representative_point().coords[0]
                    assert a.plane @ (x, y, 1) >= b.plane @ (x, y, 1) - V.TIE


def test_lines_are_hidden_behind_opaque_faces_and_drawn_before_translucent_ones():
    seg = np.array([[[-5, 5, 0.5], [15, 5, 0.5]]], float)
    square = [(0, 0), (10, 0), (10, 10), (0, 10)]
    out = V.visible_lines([face(square, (0, 0, 0.1))], [V.Edges(seg, (0, 0, 0), 1.0)])
    assert sorted(round(float(np.ptp(li.points[:, 0])), 6) for li in out[1]) == [5, 5] and not out.get(0)
    out = V.visible_lines([face(square, (0, 0, 0.1), opacity=0.5)], [V.Edges(seg, (0, 0, 0), 1.0)])
    assert [round(float(np.ptp(li.points[:, 0])), 6) for li in out[0]] == [10]
    plane = [face(square, (0, 0, 0.5))]                             # in the plane of a face: on it, the grid below
    assert len(V.visible_lines(plane, [V.Edges(seg, (0, 0, 0), 1.0)])[1]) == 1
    assert len(V.visible_lines(plane, [V.Edges(seg, (0, 0, 0), 1.0, below=True)])[1]) == 2


def test_tex_file(tmp_path):
    assert tex_escape("E_x 50% #1 µm Ω") == r"E\_x 50\% \#1 \ensuremath{\mu}m \ensuremath{\Omega}"
    path = write_pdf_tex(str(tmp_path / "my_model.pdf"), 3.5, 1.75, [TexLabel(0.5, 0.5, "dB(S_11)", align="l")])
    tex = Path(path).read_text(encoding="utf-8")
    assert path.endswith("my_model.pdf_tex") and r"\detokenize{my_model.pdf}" in tex
    assert r"\begin{picture}(1,0.500000)" in tex and r"\put(0.500000,0.250000){\makebox(0,0)[l]" in tex
    assert tex.count("{") == tex.count("}")


def test_dialog(view, tmp_path):
    from PySide6.QtCore import QSettings
    from hertzon.gui.view_export_dialog import ViewExportDialog, with_extension
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    dlg = ViewExportDialog(view, settings)
    o = dlg.options()
    assert o.width_mm is None and o.background == "screen" and (o.axes, o.scale_bar, o.cube, o.grid) == (True, True, False, False)
    dlg.size.setCurrentText("IEEE_TAP_SingleColumn")
    dlg.format.setCurrentIndex(2)
    dlg.cube.setChecked(True)
    o = dlg.options()
    assert (o.width_mm, o.font_pt, o.dpi, o.background, o.latex) == (pytest.approx(88.9), 9, 600, "white", True)
    assert o.cube and dlg.extension() == "pdf" and dlg.pixels.text().startswith("2100 x ")
    dlg.accept()
    again = ViewExportDialog(view, settings)
    assert again.options() == o
    assert with_extension("a", "pdf") == "a.pdf" and with_extension("a.PDF", "pdf") == "a.PDF"


def test_export_is_in_the_menus():
    text = (ROOT / "hertzon/gui/main_window.py").read_text(encoding="utf-8")
    assert text.count("self.export_3d_view") == 5       # File, Modeler, Model ribbon, Desktop ribbon, context menu
