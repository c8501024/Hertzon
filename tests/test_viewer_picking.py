"""Picking: every body and face on the ray can be reached."""
from PySide6.QtWidgets import QApplication


def test_small_face_of_a_transparent_body_is_not_background_when_picking_faces():
    """Picking ranks the auto region and mostly transparent bodies (an air box) behind everything else on the ray, so
    a big transparent box does not swallow every click. The ring-shaped end face (a wave port) belongs to
    such a body (air, transparency 0.7) and was ranked behind every metal face: it could not be picked. In face mode
    only the large faces of a transparent body (its walls) stay background."""
    from types import SimpleNamespace as NS
    import numpy as np
    from hertzon.gui.viewer import ModelerView

    def obj(name, transparency, kind="CreateBox"):
        return NS(name=name, transparency=transparency, history=[NS(kind=kind)])
    objs = {"air": obj("air", 0.7), "metal": obj("metal", 0.0), "region": obj("region", 0.9, "CreateRegion")}
    face_area = np.array([6000e-6, 100e-6])          # m2: a wall of the air box, the ring
    stub = NS(doc=NS(design=NS(has_obj=lambda n: n in objs, obj=lambda n: objs[n]),
                     tess={"air": NS(face_area=face_area)}),
              actors={"air": NS(mesh=NS(cell_data={"face": np.array([0, 0, 1, 1])}))},
              SMALL_FACE=ModelerView.SMALL_FACE)
    area_ref = 6000e-6
    bg = lambda hit, face_mode: ModelerView._is_background(stub, hit, face_mode, area_ref)   # noqa: E731
    assert bg((1.0, "air", 0), True)                       # a wall of the air box: still background
    assert not bg((1.0, "air", 2), True)                   # the ring: picked like any other face
    assert bg((1.0, "air", 2), False)                      # object mode: the air body as a whole stays background
    assert bg((1.0, "region", 0), True) and not bg((1.0, "metal", 0), True)


def test_the_port_face_behind_many_transparent_air_walls_can_be_picked():
    """Faces of transparent air bodies are background when picking and no longer count against the pick depth: with
    30 air walls in front of the ring (translucent bodies stacked along the view) the old cap of 12 surfaces never
    reached it. A click looks 80 surfaces deep, plain hovering 16."""
    from types import SimpleNamespace as NS
    import numpy as np
    from hertzon.gui.viewer import ModelerView
    n_walls = 30
    air = NS(name="air", transparency=0.7, history=[NS(kind="CreateBox")])
    # one actor per hit: 30 walls of the air body (large face 0), then the ring (small face 1)
    actors = [NS(vis=True) for _ in range(n_walls + 1)]
    queue = {"i": 0}
    picked_off = set()

    def pick(x, y, z, ren):
        queue["i"] = next((i for i, a in enumerate(actors) if id(a) not in picked_off), None)
    picker = NS(Pick=pick, GetActor=lambda: None if queue["i"] is None else actors[queue["i"]],
                GetPickPosition=lambda: (0.0, 0.0, 1.0 + queue["i"]), GetCellId=lambda: 0 if queue["i"] < n_walls else 1)
    for a in actors:
        a.PickableOff = (lambda a=a: picked_off.add(id(a)))
        a.PickableOn = (lambda a=a: picked_off.discard(id(a)))
    ren = NS(GetActiveCamera=lambda: NS(GetPosition=lambda: (0.0, 0.0, 0.0)),
             ComputeVisiblePropBounds=lambda: [0, 1, 0, 1, 0, 1])
    owner = {id(a): "air" for a in actors}
    stub = NS(plotter=NS(renderer=ren), picker=picker, doc=NS(selection_mode="face", design=NS(has_obj=lambda n: True, obj=lambda n: air),
              tess={"air": NS(face_area=np.array([0.9, 0.001]))}), SMALL_FACE=ModelerView.SMALL_FACE,
              actors={"air": NS(dim=3, mesh=NS(cell_data={"face": np.array([0, 1])}))},
              _actor_owner=lambda actor, part: owner[id(actor)])
    stub._is_background = lambda h, fm, ar: ModelerView._is_background(stub, h, fm, ar)
    stub._more_hits_of_body = lambda *a: []
    # cell ids: 0 -> face 0 (a wall), 1 -> face 1 (the ring)
    hover = ModelerView._surface_hits(stub, (10, 10), thorough=False)
    click = ModelerView._surface_hits(stub, (10, 10), thorough=True)
    assert len(hover) == 16 and all(h[2] == 0 for h in hover)         # hovering stops 16 walls deep: cheap
    assert click[0][2] == 1, click[:3]                                 # a click reaches the ring and ranks it first


def test_far_face_of_a_transparent_body_is_reachable_on_the_same_ray():
    """vtkCellPicker returns one cell per actor, the nearest. The far end face of a transparent tube (a port face seen
    through the near end) was never offered, however often one clicked or pressed B. Opaque bodies hide it."""
    from types import SimpleNamespace as NS
    import numpy as np
    import pyvista as pv
    import vtk
    from hertzon.gui.viewer import ModelerView
    mesh = pv.Cylinder(radius=1, height=2, direction=(0, 0, 1)).triangulate()
    act = vtk.vtkActor()
    act.GetProperty().SetOpacity(0.5)
    stub = NS(actors={"a": NS(mesh=mesh)}, picker=NS(GetPickPosition=lambda: (0.1, 0.1, 1.0)))
    more = ModelerView._more_hits_of_body(stub, act, "a", np.array([0.0, 0.0, 10.0]), (9.0, "a", 0))
    assert len(more) == 1 and abs(more[0][0] - 11.0) < 0.01         # the far cap, behind the near one
    act.GetProperty().SetOpacity(1.0)
    assert ModelerView._more_hits_of_body(stub, act, "a", np.array([0.0, 0.0, 10.0]), (9.0, "a", 0)) == []


def test_a_click_reaches_a_face_behind_many_ordinary_bodies():
    """A click stopped after 12 front surfaces (80 raw): a port face (a ring-shaped end face) behind a dozen
    or more translucent bodies, none of them background, was never in the list however often one clicked."""
    from types import SimpleNamespace as NS
    import numpy as np
    from hertzon.gui.viewer import ModelerView
    n = 30
    body = NS(name="b", transparency=0.3, history=[NS(kind="CreateBox")])
    actors = [NS() for _ in range(n + 1)]
    queue, off = {"i": 0}, set()
    picker = NS(Pick=lambda x, y, z, ren: queue.update(i=next((i for i, a in enumerate(actors) if id(a) not in off), None)),
                GetActor=lambda: None if queue["i"] is None else actors[queue["i"]],
                GetPickPosition=lambda: (0.0, 0.0, 1.0 + queue["i"]), GetCellId=lambda: 0 if queue["i"] < n else 1)
    for a in actors:
        a.PickableOff = (lambda a=a: off.add(id(a)))
        a.PickableOn = (lambda a=a: off.discard(id(a)))
    ren = NS(GetActiveCamera=lambda: NS(GetPosition=lambda: (0.0, 0.0, 0.0)),
             ComputeVisiblePropBounds=lambda: [0, 1, 0, 1, 0, 1])
    stub = NS(plotter=NS(renderer=ren), picker=picker, doc=NS(selection_mode="face", design=NS(has_obj=lambda t: True, obj=lambda t: body),
              tess={"b": NS(face_area=np.array([0.9, 0.001]))}), SMALL_FACE=ModelerView.SMALL_FACE,
              actors={"b": NS(dim=3, mesh=NS(cell_data={"face": np.array([0, 1])}))},
              _actor_owner=lambda actor, part: "b", _more_hits_of_body=lambda *a: [])
    stub._is_background = lambda h, fm, ar: ModelerView._is_background(stub, h, fm, ar)
    click = ModelerView._surface_hits(stub, (10, 10), thorough=True)
    assert len(click) == n + 1 and click[-1][2] == 1, len(click)      # the ring is the last one on the ray, and listed


def test_faces_of_an_almost_invisible_body_are_pickable_in_face_mode_only():
    """Air / vacuum bodies (transparency >= 0.95) were never pickable, so a ring-shaped end face, a face
    of such a body, could not be selected and every click took the faces around it. Not pickable as a body (object
    mode: they would catch every click), pickable in face mode."""
    from types import SimpleNamespace as NS
    from hertzon.gui.viewer import ModelerView
    pick = {}
    surface = NS(GetProperty=lambda: NS(SetColor=lambda *a: None, SetOpacity=lambda *a: None,
                                        SetRepresentationToWireframe=lambda: None, SetRepresentationToSurface=lambda: None),
                 SetVisibility=lambda v: None, SetPickable=lambda v: pick.update(v=bool(v)))
    o = NS(visible=True, color="#808080", transparency=0.97, wireframe=False, history=[NS(kind="CreateCylinder")])
    stub = NS(actors={"air": NS(surface=surface, edges=None, vertices=None)}, overlay_actors=[], doc=NS(selection_mode="object"))
    ModelerView._style_obj(stub, "air", {"air": o})
    assert pick["v"] is False
    stub.doc.selection_mode = "face"
    ModelerView._style_obj(stub, "air", {"air": o})
    assert pick["v"] is True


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


def test_an_almost_invisible_outer_body_is_selected_by_clicking_its_outline_not_empty_space():
    """Transparency >= 0.95 (an air box, a see-through shell): no click on its surface, so that it does not catch the
    clicks meant for what is inside; its drawn outline selects it."""
    w, ren, cam, to_screen = _picking_window(0.97)
    x, y = to_screen((0.1, 0.1, 0.0))                  # the middle of one of its edges
    assert [p.obj for p in w.view.pick((x, y))] == ["Outer"]
    x, y = to_screen((0.0, 0.07, 0.07))                # empty space inside it
    assert w.view.pick((x, y)) == []


def test_a_see_through_conductor_is_selected_by_its_surface_but_an_air_tube_is_not():
    """Transparency 0.95 and a tube has no drawn edge along its side: the outline cannot select it. A conductor stays pickable by
    its surface (behind everything in it: the inner conductor is still picked first); air and vacuum catch no stray clicks."""
    import numpy as np
    app = QApplication.instance() or QApplication([])
    import hertzon.gui.main_window as MW
    from hertzon.gui.viewer import world_to_display
    for material, side_selects in (("copper", True), ("air", False)):
        w = MW.MainWindow()
        w.resize(900, 700)
        w.show()
        w.msgs.add = lambda *a, **k: None
        w.des.add_object("CreateCylinder", name="Outer", material=material, CenterPosition="0,0,-30mm", Axis="Z", Radius="12mm", Height="60mm")
        w.des.obj("Outer").transparency = 0.95
        w.des.add_object("CreateCylinder", name="Inner", material="copper", CenterPosition="0,0,-30mm", Axis="Z", Radius="3mm", Height="60mm")
        w.doc.commit("model")
        app.processEvents()
        ren = w.view.plotter.renderer
        rw = w.view.plotter.render_window
        rw.SetOffScreenRendering(1)
        rw.SetSize(900, 700)
        cam = ren.GetActiveCamera()
        cam.SetFocalPoint(0, 0, 0)
        cam.SetPosition(0.09, -0.07, 0.05)
        cam.SetViewUp(0, 0, 1)
        ren.ResetCameraClippingRange()
        app.processEvents()

        def click(P):
            return [p.obj for p in w.view.pick(tuple(world_to_display(ren, np.array(P))))]
        assert click((0.0, -0.012, 0.0)) == (["Outer"] if side_selects else []), material     # the side of the tube
        assert click((0.012, 0, 0.030)) == ["Outer"], material                                 # its end circle: always
        assert click((0.0, -0.003, 0.0)) == ["Inner"], material                                # what is inside comes first
        assert click((0.05, 0.05, 0.0)) == [], material                                        # empty space
