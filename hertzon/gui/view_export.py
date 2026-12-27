"""Export of the 3D view for documents: PNG in any resolution, and SVG, PDF and EPS.

The default is the view as on screen (docs/PRINCIPLES.md); size, background and the shown helpers are choices of
the user. SVG, PDF and EPS hold the faces and edges as shapes and the lettering as text as long as the view is a
plain model. What shapes cannot reproduce (fields, very many facets, translucent faces in EPS, ...) is embedded as a
picture in the full resolution, and the caller is told why.
"""
from __future__ import annotations
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import vtk
from vtkmodules.util.numpy_support import vtk_to_numpy

from . import view_vector
from ..paper_export import TexLabel, write_pdf_tex

FORMATS = ("png", "svg", "pdf", "eps")
SCREEN_DPI = 96.0           # a logical pixel of the screen is 1/96 in
SCREEN_FONT_PX = 12.0       # lettering of the view (scale bar) in logical pixels
MAX_SIDE = 16000            # pixels
MAX_DRAWN = 40_000_000      # pixels drawn at once for a smoothed picture (about 100 bytes each)


@dataclass
class ViewExport:
    width_mm: float | None = None           # None: as on screen
    dpi: float = 600.0                      # of the picture; without a width the pixels of the screen are kept
    font_pt: float | None = None            # None: lettering in proportion, as on screen
    background: str = "screen"              # "screen", "white", "transparent"
    grid: bool | None = None                # None: as on screen
    axes: bool | None = None
    scale_bar: bool | None = None
    cube: bool | None = None
    shapes: bool = True                     # SVG, PDF, EPS: False embeds the model as a picture in any case
    latex: bool = False                     # PDF: the lettering in a .pdf_tex file for \\input in a paper


@dataclass
class ExportResult:
    path: str
    width: int                              # pixels
    height: int
    width_mm: float
    shapes: bool                            # the model is made of shapes, not a picture
    note: str = ""                          # what differs from the screen, and why
    tex_path: str = ""                      # the lettering of "PDF + LaTeX"


def _screen_ratio(view) -> float:
    return float(view.plotter.interactor.devicePixelRatioF()) or 1.0


def geometry(view, opt: ViewExport) -> tuple[int, int, float, float]:
    """(width, height) of the picture in pixels, size of a logical pixel in it, and the picture's dpi."""
    w, h = view.plotter.render_window.GetSize()
    ratio = _screen_ratio(view)
    if opt.width_mm is None:
        return w, h, ratio, SCREEN_DPI * ratio
    W = int(round(opt.width_mm / 25.4 * opt.dpi))
    H = int(round(W * h / w))
    if W < 1 or H < 1 or max(W, H) > MAX_SIDE:
        raise ValueError(f"A picture of {W} x {H} pixels is not possible (at most {MAX_SIDE} pixels a side). "
                         f"Choose a smaller width or resolution.")
    unit = opt.font_pt / 72 * opt.dpi / SCREEN_FONT_PX if opt.font_pt else ratio * W / w
    return W, H, unit, opt.dpi


def _actors(renderer):
    props = renderer.GetViewProps()
    return [props.GetItemAsObject(i) for i in range(props.GetNumberOfItems())]


@contextmanager
def _undo_list():
    undo = []
    try:
        yield undo
    finally:
        for f in reversed(undo):
            f()


def _put(undo, obj, name, value) -> None:
    """obj.Set<name>(value), undone at the end."""
    old = getattr(obj, "Get" + name)()
    undo.append(lambda: getattr(obj, "Set" + name)(old))
    getattr(obj, "Set" + name)(value)


def _put_attr(undo, obj, name, value) -> None:
    old = getattr(obj, name)
    undo.append(lambda: setattr(obj, name, old))
    setattr(obj, name, value)


def _apply_choices(view, opt: ViewExport, undo) -> None:
    """Shown helpers and, for a light background, dark lettering and edges."""
    p = view.plotter
    if opt.grid is not None and view.grid_actor is not None:
        _put(undo, view.grid_actor, "Visibility", opt.grid)
    if opt.axes is not None:
        marker = getattr(p.renderer, "axes_widget", None)
        if marker is not None:
            _put(undo, marker.GetOrientationMarker(), "Visibility", opt.axes)
        cs = view.working_cs
        old = cs.visible
        undo.append(lambda: cs.set_visible(old))
        cs.set_visible(opt.axes)
    if opt.scale_bar is not None:
        bar, was = view.scale_bar, view.scale_bar.visible
        undo.append(lambda: bar.set_visible(was))
        bar.set_visible(opt.scale_bar)
    if opt.cube is not None:
        cube, shown = view.cube, view.cube.settings["show"]
        undo.append(lambda: cube.configure(show=shown))
        cube.configure(show=opt.cube)
    if opt.background == "screen":
        return
    ink = (0.0, 0.0, 0.0)
    texts = [t.GetTextProperty() for t in view.scale_bar.labels]
    marker = getattr(p.renderer, "axes_widget", None)
    for axes in (view.working_cs.axes, marker.GetOrientationMarker() if marker is not None else None):
        if isinstance(axes, vtk.vtkAxesActor):
            texts += [c.GetCaptionTextProperty() for c in view_vector.captions(axes)]
    for tp in texts:
        if min(tp.GetColor()) > 0.8:        # light lettering of a dark view
            _put(undo, tp, "Color", ink)
    for a in view.actors.values():
        if a.edges is not None and min(a.edges.GetProperty().GetColor()) > 0.6:
            _put(undo, a.edges.GetProperty(), "Color", (0x20 / 255,) * 3)


def _set_background(ren, color) -> None:
    ren.SetGradientBackground(False)
    ren.SetBackground(*color)


@contextmanager
def _sized(view, W: int, H: int, unit: float, lines_as_on_screen: bool = True):
    """The view drawn into an off-screen picture of W x H pixels, helpers and line widths in units of a logical
    pixel; everything is as before at the end."""
    p = view.plotter
    rw, ren = p.render_window, p.renderer
    w0, h0 = rw.GetSize()
    ratio = _screen_ratio(view)
    rel = unit / ratio                      # helpers, lettering and lines against the screen
    with _undo_list() as undo:
        undo.append(view.cube.update)
        undo.append(lambda: rw.SetSize(w0, h0))
        _put(undo, rw, "UseOffScreenBuffers", True)
        _put(undo, rw, "DPI", int(round(rw.GetDPI() * rel)))
        _put_attr(undo, view.cube, "pixel_ratio", lambda: unit)
        _put_attr(undo, view.scale_bar, "dpr_fn", lambda: unit)
        # small figures with lettering of a fixed size: helpers may not cover the model
        _put_attr(undo, view.scale_bar, "TARGET_PX", min(view.scale_bar.TARGET_PX, 0.3 * W / unit))
        _put_attr(undo, view.working_cs, "PIXELS", view.working_cs.PIXELS * W / w0)
        for r in p.render_window.GetRenderers():
            for a in _actors(r):
                props = []
                if isinstance(a, vtk.vtkAxesActor):
                    props = [getattr(a, f"Get{x}AxisShaftProperty")() for x in "XYZ"]
                elif isinstance(a, (vtk.vtkActor, vtk.vtkActor2D)) and not isinstance(a, vtk.vtkTextActor):
                    props = [a.GetProperty()]
                # SSAA draws at four times the size, which makes lines of the model a quarter as wide on screen
                thin = 1.0 if r is not ren else 0.25 if lines_as_on_screen else 0.5
                for pr in props:
                    _put(undo, pr, "LineWidth", pr.GetLineWidth() * rel * (thin if isinstance(a, vtk.vtkActor) else 1))
                    if hasattr(pr, "SetPointSize"):
                        _put(undo, pr, "PointSize", pr.GetPointSize() * rel)
        grow = rel / (W / w0)               # colour bars grow with their lettering, their right edge stays
        marker = getattr(ren, "axes_widget", None)
        if abs(grow - 1) > 0.02 and marker is not None and isinstance(marker.GetOrientationMarker(), vtk.vtkAxesActor):
            for c in view_vector.captions(marker.GetOrientationMarker()):   # letters as large as the others
                t = c.GetTextActor()
                mode = t.GetTextScaleMode()
                undo.append(lambda t=t, m=mode: t.SetTextScaleMode(m))
                t.SetTextScaleModeToNone()
                _put(undo, c.GetCaptionTextProperty(), "FontSize", 12)
        if abs(grow - 1) > 0.02:
            for bar in dict(p.scalar_bars.items()).values():
                x, y = bar.GetPosition()
                bw, bh = bar.GetWidth(), bar.GetHeight()
                undo.append(lambda b=bar, v=(x, y): b.SetPosition(*v))
                _put(undo, bar, "Width", min(0.5, bw * grow))
                _put(undo, bar, "Height", min(0.95 - y, bh * grow))
                bar.SetPosition(max(0.0, x + bw - bar.GetWidth()), y)
        rw.SetSize(W, H)
        yield


@contextmanager
def _without_ssaa(view):
    """SSAA draws sixteen times the pixels, too many for a large picture; that one is drawn larger instead."""
    p = view.plotter
    ren = p.renderer
    old = ren.GetPass()
    ren.SetPass(None)
    try:
        yield
    finally:
        ren.SetPass(old)


def _grab(rw) -> np.ndarray:
    f = vtk.vtkWindowToImageFilter()
    f.SetInput(rw)
    f.SetInputBufferTypeToRGB()
    f.ReadFrontBufferOff()
    f.ShouldRerenderOff()
    rw.Render()
    f.Update()
    img = f.GetOutput()
    w, h, _ = img.GetDimensions()
    return vtk_to_numpy(img.GetPointData().GetScalars()).reshape(h, w, 3)[::-1].copy()


def _alpha(on_white: np.ndarray, on_black: np.ndarray) -> np.ndarray:
    """RGBA of what was drawn in front of a white and of a black background."""
    w, b = on_white.astype(np.int16), on_black.astype(np.int16)
    a = 255 - np.clip((w - b).max(axis=2), 0, 255)
    rgb = np.where(a[..., None] > 0, b.astype(np.int32) * 255 // np.maximum(a, 1)[..., None], 255)
    return np.dstack([np.clip(rgb, 0, 255), a]).astype(np.uint8)


def _pictures(view, opt: ViewExport) -> np.ndarray:
    """What the render window shows now, on the chosen background."""
    p = view.plotter
    rw, ren = p.render_window, p.renderer
    if opt.background == "screen":
        return _grab(rw)
    with _undo_list() as undo:
        _put(undo, ren, "Background", ren.GetBackground())
        _put(undo, ren, "GradientBackground", ren.GetGradientBackground())
        _set_background(ren, (1, 1, 1))
        white = _grab(rw)
        if opt.background == "white":
            return white
        _set_background(ren, (0, 0, 0))
        return _alpha(white, _grab(rw))


def _max_side(view) -> int:
    n = vtk.vtkTextureObject.GetMaximumTextureSize(view.plotter.render_window)
    return min(n, 16384) if n > 0 else 8192


def render_picture(view, opt: ViewExport, helpers: bool = True) -> np.ndarray:
    """The view as an array of RGB or RGBA pixels, with or without the helpers that view_vector.helpers() draws."""
    from PIL import Image
    W, H, unit, _ = geometry(view, opt)
    p = view.plotter
    p.render()                              # pending render requests are not drawn yet
    with _undo_list() as undo:
        _apply_choices(view, opt, undo)
        if not helpers:
            for a in view_vector.helper_props(view):
                _put(undo, a, "Visibility", False)
            cube, shown = view.cube, view.cube.settings["show"]
            undo.append(lambda: cube.configure(show=shown))
            cube.configure(show=False)
        if (W, H) == tuple(p.render_window.GetSize()) and opt.font_pt is None:
            return _pictures(view, opt)     # the pixels of the screen, drawn as on screen
        limit = _max_side(view)
        if max(W, H) > limit:
            raise ValueError(f"The graphics card draws at most {limit} pixels a side, the picture has {W} x {H}. "
                             f"Choose a smaller width or resolution.")
        # drawn at twice the size for smooth edges, as far as the memory for it is reasonable
        s = 2 if 2 * max(W, H) <= limit and 4 * W * H <= MAX_DRAWN else 1
        with _sized(view, W * s, H * s, unit * s, opt.font_pt is None), _without_ssaa(view):
            img = _pictures(view, opt)
    if s > 1:
        # RGBA is averaged with its colours weighted by the opacity, or clear pixels would tint the edges
        img = np.asarray(Image.fromarray(img).resize((W, H), Image.BOX))
    return img


def _background(view, opt: ViewExport):
    """(bottom, top) colours, or None."""
    if opt.background == "transparent":
        return None
    if opt.background == "white":
        return ((1, 1, 1), (1, 1, 1))
    ren = view.plotter.renderer
    low = ren.GetBackground()
    return low, (ren.GetBackground2() if ren.GetGradientBackground() else low)


def export_view(view, path: str, opt: ViewExport | None = None) -> ExportResult:
    """Write the 3D view to path; the ending chooses the format (png, svg, pdf, eps)."""
    opt = opt or ViewExport()
    fmt = Path(path).suffix.lower().lstrip(".")
    if fmt not in FORMATS:
        raise ValueError(f"Unknown format .{fmt}: choose one of {', '.join(FORMATS)}.")
    note = []
    if fmt == "eps" and opt.background == "transparent":
        opt = ViewExport(**{**opt.__dict__, "background": "white"})
        note.append("EPS has no transparency: the background is white")
    try:
        W, H, unit, dpi = geometry(view, opt)
        size_in = (W / dpi, H / dpi)
        if fmt == "png":
            from PIL import Image
            Image.fromarray(render_picture(view, opt)).save(path, dpi=(dpi, dpi))
            return ExportResult(path, W, H, size_in[0] * 25.4, False, "; ".join(note))
        scene, helpers = None, []
        background = _background(view, opt)
        view.plotter.render()
        with _undo_list() as undo:
            _apply_choices(view, opt, undo)
            with _sized(view, W, H, unit, opt.font_pt is None), _without_ssaa(view):
                view.plotter.render_window.Render()             # the helpers take their size and place
                try:
                    helpers = view_vector.helpers(view)
                    if opt.shapes:
                        scene = view_vector.collect(view, background, opaque_only=fmt == "eps")
                except view_vector.NotPossible as e:
                    note.append(f"the model is embedded as a picture, because {e}")
        shapes = scene is not None
        if not shapes:
            pixels = render_picture(view, opt, helpers=not helpers)
            scene = view_vector.Scene(background, [view_vector.Picture(0, 0, pixels)])
        elif scene.faceted:
            note.append("curved surfaces are drawn with flat facets")
        scene.items += helpers
        if fmt == "eps":
            view_vector.flatten(scene, H)
        tex = ""
        if opt.latex and fmt == "pdf":
            labels = [i for i in scene.items if isinstance(i, view_vector.Label)]
            scene.items = [i for i in scene.items if not isinstance(i, view_vector.Label)]
        view_vector.write_scene(path, scene, size_in, (W, H), dpi)
        if opt.latex and fmt == "pdf":
            tex = write_pdf_tex(path, *size_in, [
                TexLabel(t.x / W, t.y / H, t.text, t.size * 72 / dpi, t.color, t.align, 0.0, t.bold, t.italic)
                for t in labels])
        return ExportResult(path, W, H, size_in[0] * 25.4, shapes, "; ".join(note), tex)
    finally:
        view.request_render()
