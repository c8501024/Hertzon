"""Hertzon display mesh: a cut thin cylinder is round (full segments per turn on its rims), not an octagon (#622)."""
import gmsh
import numpy as np
from hertzon.kernel import occ as K
from hertzon.model.design import project_from_dict


def _project(objs):
    d = {"name": "t", "units": "mm", "settings": {"SolutionType": "Modal"}, "variables": {}, "objects": objs,
         "boundaries": [], "excitations": [], "mesh_ops": [], "setups": [], "spheres": [], "reports": [],
         "coord_systems": [], "working_cs": "Global", "notes": "", "field_plots": [], "field_exprs": [],
         "field_funcs": [], "optimizations": [], "parametrics": [], "stackup": {}}
    return project_from_dict({"format": "hertzon-project", "name": "t", "materials": [], "variables": {}, "designs": [d]})


def _cmd(kind, **props):
    return {"kind": kind, "props": {k: str(v) for k, v in props.items()}, "suppressed": False}


def _obj(name, hist, consumed=None):
    return {"name": name, "history": hist, "material": "vacuum", "solve_inside": True, "model": True,
            "color": "#b87333", "transparency": 0.0, "wireframe": False, "visible": True, "consumed_by": consumed,
            "group": "", "orientation": "Global"}


def _rim_points(objs, name="c"):
    p = _project(objs)
    d = p.designs[0]
    K.ensure_gmsh("display")
    gmsh.model.remove()
    gmsh.model.add("display")
    ctx = K.build_design(d, d.evaluator(p))
    tess = K.tessellate(ctx)
    assert not ctx.errors, ctx.errors
    t = tess[name]
    return sorted(len(e) for e in t.edges if len(e) > 3 and np.linalg.norm(e[0] - e[-1]) < 1e-9), len(t.tris)


LONG_MODEL = _obj("floor", [_cmd("CreateBox", Position="-50mm,-100mm,-100mm", XSize="400mm", YSize="200mm",
                                 ZSize="200mm")])


def _cyl(r, length):
    return _cmd("CreateCylinder", CenterPosition="0,0,0", Axis="X", Radius=f"{r}mm", Height=f"{length}mm",
                NumberOfSegments="0")


def test_a_cut_thin_cylinder_in_a_long_model_is_round():
    """A thin cylinder with a hole cut across it (any body that is united or subtracted) is not a plain
    tube, and the coarse sizing for pipes gave its rims 9 or 10 points: an octagon in the 3D view, while a new plain
    cylinder of the same size was smooth."""
    hole = _obj("h", [_cmd("CreateCylinder", CenterPosition="100mm,-5mm,0", Axis="Y", Radius="1mm", Height="10mm",
                           NumberOfSegments="0")], consumed="c")
    cut = _obj("c", [_cyl(3, 200), _cmd("Subtract", Tools="h", KeepOriginals="False")])
    plain, _ = _rim_points([LONG_MODEL, _obj("c", [_cyl(3, 200)])])
    cut_objs = [LONG_MODEL, cut, hole]
    rims, tris = _rim_points(cut_objs)
    assert plain == [73, 73]                              # a new cylinder: unchanged
    assert min(rims) >= 30, rims                          # round: about 36 segments per turn like any cylinder
    assert tris < 12000, tris                             # and no explosion of triangles for it (the long chords are split)
    assert _smallest_radius(cut_objs, "c", 3.0, 200.0) > 0.92     # no waist: within 8 % of r (an octagon was 0.88)


def _smallest_radius(objs, name, r_mm, length_mm):
    """Smallest distance from the axis, in units of r, of points along every triangle edge of the lateral surface
    (away from the end caps and the hole): 1 is exactly on the cylinder, 0.88 an octagon."""
    p = _project(objs)
    d = p.designs[0]
    K.ensure_gmsh("sag")
    gmsh.model.remove()
    gmsh.model.add("sag")
    ctx = K.build_design(d, d.evaluator(p))
    t = K.tessellate(ctx)[name]
    P, T = t.points.astype(float), t.tris
    pts = [P[T[:, a]] * (1 - u) + P[T[:, b]] * u for a, b in ((0, 1), (1, 2), (0, 2)) for u in np.linspace(0.05, 0.95, 19)]
    M = np.vstack(pts)
    x = M[:, 0] * 1e3
    rad = np.hypot(M[:, 1], M[:, 2]) / (r_mm * 1e-3)
    keep = (x > 0.3) & (x < length_mm - 0.3) & (rad > 0.7) & (np.abs(x - length_mm / 2) > 4 * r_mm)
    return float(rad[keep].min())


def test_cylinder_caps_are_round_in_a_model_with_many_planes():
    """With 50 or more plane faces the planes are meshed first, without curvature sizing; a cylinder's cap then kept a
    coarse rim (a 7-gon) while the wall and the edge lines had 36 segments. The caps get the same rim as the wall."""
    import numpy as np
    from hertzon.kernel import occ as K
    from hertzon.model.design import Project
    K.ensure_gmsh("caps")
    proj = Project()
    d = proj.designs[0]
    d.add_object("CreateCylinder", "Cyl", CenterPosition="0,0,0", Axis="Z", Radius="3mm", Height="12mm")
    for i in range(12):
        d.add_object("CreateBox", f"B{i}", Position=f"{20 + i * 5}mm,0,0", XSize="3mm", YSize="3mm", ZSize="3mm")
    t = K.tessellate(K.build_design(d, d.evaluator(proj)), "normal")["Cyl"]
    for f in range(len(t.face_area)):
        if abs(abs(t.face_normal[f][2]) - 1) < 1e-6:                       # a cap
            assert len(np.unique(t.tris[t.tri_face == f])) >= 36


def test_cut_thin_tube_has_no_zigzag_outline():
    """A thin tube with a hole had few nodes along its length: long triangles connecting nodes far apart in angle cut
    up to 6 % off the radius, the outline of the tube was a zigzag. Edges inside a cylinder face that cut more than
    2 % are split, the new node on the cylinder."""
    import numpy as np
    from hertzon.kernel import occ as K
    from hertzon.model.design import Command, Project
    proj = Project()
    d = proj.designs[0]
    d.add_object("CreateCylinder", "Tube", CenterPosition="0,0,0", Axis="Z", Radius="3mm", Height="200mm")
    d.add_object("CreateCylinder", "Hole", CenterPosition="0,0,100mm", Axis="X", Radius="0.5mm", Height="10mm")
    d.obj("Hole").consumed_by = "Tube"
    d.obj("Tube").history.append(Command.new("Subtract", Tools="Hole", KeepOriginals="False"))
    K.ensure_gmsh("tube")
    t = K.tessellate(K.build_design(d, d.evaluator(proj)), "normal")["Tube"]
    f = int(np.argmax(t.face_area))
    tri = t.points[t.tris[t.tri_face == f]].astype(float) * 1e3
    mids = [(tri[:, i] + tri[:, (i + 1) % 3]) / 2 for i in range(3)]
    r = np.min([np.hypot(m[:, 0], m[:, 1]) for m in mids])
    assert r > 0.97 * 3.0, r
