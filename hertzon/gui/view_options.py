"""Options for the look and the interaction of the 3D view (Tools > Options > Modeler > 3D view).

Every change of the look or of the mouse handling of the 3D view is an option, and its default is what Hertzon did before. A feature adds
its entry to OPTIONS; the Options dialog lists the entries and stores them per user (QSettings, key = the name of the option)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ViewOption:
    key: str                # the QSettings key, "view/..."
    label: str              # the check box of the Options dialog
    default: bool = False
    tip: str = ""


OPTIONS: list[ViewOption] = [
    # one entry per option, in the order of the Options dialog
    ViewOption("view/drag_view_cube", "Dragging the view cube rotates the view", True,
               "A click on a face of the cube turns the view to that side either way; with this option a drag rotates the view."),
    ViewOption("view/wheel_zoom_about_centre", "Mouse wheel zooms about the centre of the view", False,
               "Instead of toward the point under the cursor: the camera closes in on the model as a whole and cannot get stuck against a nearby wall."),
]


def enabled(key: str, default: bool | None = None) -> bool:
    """The value of the option ``key``: what the user set, else its default."""
    if default is None:
        default = next((o.default for o in OPTIONS if o.key == key), False)
    try:
        from PySide6.QtCore import QSettings
        return bool(QSettings("Hertzon", "Hertzon").value(key, default, type=bool))
    except Exception:  # noqa: BLE001 - an option must never stop the view
        return bool(default)
