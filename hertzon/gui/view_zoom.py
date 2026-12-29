"""Zoom of the drawings with the mouse wheel, the trackpad and the zoom buttons: schematic and board layout (graphics
views); the 3D view uses pinch_factor."""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt

NOTCH = 1.15                    # zoom of one notch of a mouse wheel (120 units of angleDelta)
FARTHEST = 0.25                 # zoomed out as far as possible: the drawing still fills this part of the window ...
LO_MAX = 0.5                    # ... but a small or empty drawing can always go down to this scale


def wheel_factor(e) -> float:
    """Zoom of a wheel event in proportion to its vertical movement: a trackpad sends many small events for one swipe,
    each of which used to zoom like a whole notch. A horizontal swipe does not zoom."""
    return NOTCH ** (e.angleDelta().y() / 120)


def pinch_factor(e) -> float | None:
    """Zoom of a two-finger pinch on a trackpad (macOS sends it as native gesture); None: another event."""
    if e.type() != QEvent.NativeGesture or e.gestureType() != Qt.ZoomNativeGesture:
        return None
    return min(max(1.0 + e.value(), 0.5), 2.0)


def smallest_scale(view) -> float:
    """The scale at which the drawing fills only FARTHEST of the window (at most LO_MAX)."""
    r, vp = view.scene().itemsBoundingRect(), view.viewport().rect()
    if r.width() <= 0 or r.height() <= 0:
        return LO_MAX
    return min(LO_MAX, FARTHEST * min(vp.width() / r.width(), vp.height() / r.height()))


def zoom(view, f: float, hi: float) -> None:
    """Scale a QGraphicsView by f, not further out than smallest_scale and not closer than hi pixels per drawing
    unit. A view outside of them already stays as it is or comes back."""
    s = view.transform().m11()
    new = max(s * f, min(s, smallest_scale(view))) if f < 1 else min(s * f, max(s, hi))
    if new != s:
        view.scale(new / s, new / s)
