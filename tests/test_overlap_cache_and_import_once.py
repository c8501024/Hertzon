"""The overlap check reuses the overlaps of unchanged pairs, skips pairs of one material and solids far from the
others (#698); importing a STEP file translates it once (#697)."""
import os

import gmsh
import pytest

from hertzon.kernel import occ as K


def _model():
    from hertzon.model.design import Design, Project
    des = Design(units="mm")
    proj = Project(designs=[des])
    des.add_object("CreateBox", name="Sub", material="FR4_epoxy", Position="0,0,0", XSize="10", YSize="10", ZSize="2")
    des.add_object("CreateBox", name="Cu", material="copper", Position="2,2,1", XSize="4", YSize="4", ZSize="2")
    des.add_object("CreateBox", name="Cu2", material="copper", Position="3,3,1", XSize="4", YSize="4", ZSize="2")
    des.add_object("CreateBox", name="Far", material="copper", Position="100,0,0", XSize="1", YSize="1", ZSize="1")
    return proj, des


def test_overlaps_are_kept_and_same_material_and_far_solids_are_not_built(monkeypatch):
    proj, des = _model()
    ev = des.evaluator(proj)
    names = ["Sub", "Cu", "Cu2", "Far"]
    K._OVERLAP_CACHE.clear()
    built, inter = [], []
    real_build, real_occ = K.build_design, K._occ

    def build(design, ev, names=None, **kw):
        built.append(list(names))
        return real_build(design, ev, names=names, **kw)

    class Occ:
        def __getattr__(self, k):
            o = getattr(real_occ(), k)
            if k == "intersect":
                return lambda *a, **kw: (inter.append(1), o(*a, **kw))[1]
            return o
    monkeypatch.setattr(K, "build_design", build)
    monkeypatch.setattr(K, "_occ", lambda: Occ())
    boxes = {"Sub": (0, 0, 0, 0.01, 0.01, 0.002), "Cu": (0.002, 0.002, 0.001, 0.006, 0.006, 0.003),
             "Cu2": (0.003, 0.003, 0.001, 0.007, 0.007, 0.003), "Far": (0.1, 0, 0, 0.101, 0.001, 0.001)}
    got = K.solid_overlaps(des, ev, names, boxes=boxes)
    assert sorted((a, b) for a, b, *_ in got) == [("Sub", "Cu"), ("Sub", "Cu2")]
    assert built == [["Sub", "Cu", "Cu2"]]                    # Far is never built
    assert len(inter) == 2                                     # Cu with Cu2 (both copper) is not intersected
    v = {(a, b): x for a, b, x, *_ in got}
    assert v[("Sub", "Cu")] == pytest.approx(4e-3 * 4e-3 * 1e-3, rel=1e-6)
    built.clear()
    inter.clear()
    assert K.solid_overlaps(des, ev, names, boxes=boxes) == got
    assert built == [] and inter == []                         # nothing changed: nothing built again
    des.obj("Cu").history[0].props["Position"] = "2,2,2"       # Cu changed: only its pair is checked again
    got = K.solid_overlaps(des, ev, names, boxes=boxes)
    assert built == [["Sub", "Cu"]] and len(inter) == 1
    assert sorted((a, b) for a, b, *_ in got) == [("Sub", "Cu2")]   # Cu lies on the substrate now


def test_import_translates_a_step_file_once(monkeypatch, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("HOME", str(tmp_path))                 # an empty CAD cache
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    K.ensure_gmsh("step_writer")
    gmsh.model.add("w")
    gmsh.model.occ.addBox(0, 0, 0, 1e-3, 2e-3, 3e-3)
    gmsh.model.occ.addBox(5e-3, 0, 0, 1e-3, 1e-3, 1e-3)
    gmsh.model.occ.synchronize()
    step = tmp_path / "two.step"
    K.write_step(str(step))
    gmsh.model.remove()
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    import hertzon.gui.main_window as MW
    w = MW.MainWindow()
    try:
        w.msgs.add = lambda *a, **k: None
        monkeypatch.setattr(MW.QFileDialog, "getOpenFileName", lambda *a, **k: (str(step), ""))
        calls = []
        real = gmsh.model.occ.importShapes
        monkeypatch.setattr(gmsh.model.occ, "importShapes", lambda f, *a, **k: (calls.append(f), real(f, *a, **k))[1])
        w.import_geometry()
        assert calls.count(str(step)) == 1                     # the probe translated it; the build read the BREP
        objs = [o for o in w.des.objects if o.history[0].kind == "Import"]
        assert len(objs) == 2 and all(o.name in w.doc.tess for o in objs)
        assert w.doc.tess[objs[0].name].volume == pytest.approx(6e-9, rel=1e-6)
    finally:
        w.doc.dirty = False
        w.close()
