"""A changed variable (a rebuilt model) does not move the camera; the view is fitted for the first body and for an emptied model."""
import types

import pytest

pytest.importorskip("hertzon.gui.viewer", exc_type=ImportError)   # Qt needs its system libraries


class Camera:
    def __init__(self):
        self.s = {"pos": (1.0, 2.0, 3.0), "fp": (0.0, 0.0, 0.0), "up": (0.0, 0.0, 1.0), "ps": 5.0, "va": 30.0}

    def GetPosition(self): return self.s["pos"]
    def GetFocalPoint(self): return self.s["fp"]
    def GetViewUp(self): return self.s["up"]
    def GetParallelScale(self): return self.s["ps"]
    def GetViewAngle(self): return self.s["va"]
    def SetPosition(self, *v): self.s["pos"] = tuple(v)
    def SetFocalPoint(self, *v): self.s["fp"] = tuple(v)
    def SetViewUp(self, *v): self.s["up"] = tuple(v)
    def SetParallelScale(self, v): self.s["ps"] = v
    def SetViewAngle(self, v): self.s["va"] = v


def _view(first_fit, tess, bodies):
    from hertzon.gui.viewer import ModelerView as V
    cam, fits = Camera(), []
    obj = types.SimpleNamespace(model=True)
    des = types.SimpleNamespace(live_objects=lambda: [types.SimpleNamespace(name=n, model=True) for n in bodies])
    v = types.SimpleNamespace(
        doc=types.SimpleNamespace(design=des, tess=tess), actors={}, _first_fit=first_fit,
        plotter=types.SimpleNamespace(camera=cam, renderer=types.SimpleNamespace(ResetCameraClippingRange=lambda: None)),
        refresh_cs=lambda: None, _remove_obj=lambda n: None, _make_actors=lambda n, t: object(), update_grid=lambda: None,
        refresh_selection=lambda full=False: None, _refresh_assignments=lambda: None, request_render=lambda: None)
    v.fit_all = lambda: (fits.append(1), cam.SetPosition(9, 9, 9))
    for name in ("_camera_state", "_restore_camera", "refresh_geometry"):
        setattr(v, name, getattr(V, name).__get__(v))
    return v, cam, fits


def test_a_rebuild_does_not_move_the_camera():
    v, cam, fits = _view(first_fit=False, tess={"Box": object()}, bodies=["Box"])
    v.doc.design.live_objects()            # the model is there
    cam.SetPosition(4, 5, 6)               # (something moved it during the rebuild, as add_mesh used to)
    before = cam.GetPosition()
    v.refresh_geometry()
    assert cam.GetPosition() == before and fits == []


def test_bodies_that_fail_for_a_moment_do_not_refit_the_view():
    v, cam, fits = _view(first_fit=False, tess={}, bodies=["Box"])        # every body failed to build: no tessellation
    v.refresh_geometry()
    assert fits == [] and cam.GetPosition() == (1.0, 2.0, 3.0)
    v.doc.tess = {"Box": object()}                                        # the value is right again
    v.refresh_geometry()
    assert fits == [] and cam.GetPosition() == (1.0, 2.0, 3.0)


def test_the_first_body_and_an_emptied_model_fit_the_view():
    v, cam, fits = _view(first_fit=True, tess={"Box": object()}, bodies=["Box"])
    v.refresh_geometry()
    assert fits == [1] and not v._first_fit
    v.doc.tess = {}
    v.doc.design.live_objects = lambda: []                                # really emptied
    v.refresh_geometry()
    assert fits == [1, 1] and v._first_fit
