"""Picking: the outermost body can be picked after it grew the scene (#619)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # an xcb QApplication breaks the focus of later tests
from PySide6.QtWidgets import QApplication


def _picking_window(tr_outer: float):
    """A window with a small solid and, added afterwards without touching the camera, a 200 mm body around it."""
    import numpy as np
    app = QApplication.instance() or QApplication([])
    import hertzon.gui.main_window as MW
    from hertzon.gui.viewer import world_to_display
    w = MW.MainWindow()
    w.resize(900, 700)
    w.show()
    w.msgs.add = lambda *a, **k: None
    w.des.add_object("CreateBox", name="Inner", material="copper", Position="-5mm,-5mm,-5mm", XSize="10mm", YSize="10mm", ZSize="10mm")
    w.doc.commit("model")
    app.processEvents()
    ren = w.view.plotter.renderer
    rw = w.view.plotter.render_window
    rw.SetOffScreenRendering(1)
    rw.SetSize(900, 700)
    cam = ren.GetActiveCamera()
    cam.SetFocalPoint(0, 0, 0)
    cam.SetPosition(0.03, -0.024, 0.018)
    cam.SetViewUp(0, 0, 1)
    ren.ResetCameraClippingRange()
    w.des.add_object("CreateBox", name="Outer", material="air", Position="-100mm,-100mm,-100mm", XSize="200mm", YSize="200mm", ZSize="200mm")
    w.des.obj("Outer").transparency = tr_outer
    w.doc.commit("model")
    app.processEvents()
    return w, ren, cam, lambda P: world_to_display(ren, np.array(P))


def test_the_clipping_range_covers_a_body_that_was_added_so_the_outermost_one_can_be_picked():
    """The picker of VTK sees only what lies between the clipping planes: after a big body was added the range stayed at the
    old, small one until the camera moved, and the walls of the outermost body could not be clicked."""
    w, ren, cam, to_screen = _picking_window(0.5)
    near, far = cam.GetClippingRange()
    assert far > 0.2                                   # beyond the far walls of the 200 mm body (the camera is 40 mm from it)
    x, y = to_screen((0.1, 0.1, 0.0))
    assert [p.obj for p in w.view.pick((x, y))] == ["Outer"]
