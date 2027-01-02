"""A mesher failure names the object it is about."""
import numpy as np
import pytest
import types


gmsh = pytest.importorskip("gmsh")


def _scene():
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.add("t")
    a = gmsh.model.occ.addBox(0, 0, 0, 10e-3, 10e-3, 10e-3)
    b = gmsh.model.occ.addBox(5e-3, 5e-3, 0, 10e-3, 10e-3, 10e-3)
    gmsh.model.occ.synchronize()
    return a, b


class _G:
    def __init__(self, t):
        self.tags = [t]


class _T:
    def __init__(self, bb):
        self.bbox = bb


def test_the_face_of_a_gmsh_error_is_traced_to_its_object():
    from hertzon.solver import bridge as B
    try:
        a, b = _scene()
        face = [t for d, t in gmsh.model.getEntities(2)][0]
        B._ACTIVE[:] = [types.SimpleNamespace(
            geos={"Body A": _G(a), "Body B": _G(b)},
            tess={"Body A": _T((0, 0, 0, 10e-3, 10e-3, 10e-3)), "Far": _T((1, 1, 1, 2, 2, 2))})]
        lines = B.explain_failure(Exception(f"Unknown model face with tag {face}"))
        assert "belongs to: Body A" in lines[0] and "Validation Check" in lines[-1]
        # a face that is gone: the map taken before the objects were merged still knows it
        B._ACTIVE[0].face_owner = {392: "Body B"}
        gone = B.explain_failure(Exception("Unknown model face with tag 392"))
        assert "was a face of 'Body B' before" in gone[0] and "start with 'Body B'" in gone[0]
        assert B.explain_failure(Exception("something else")) == []
    finally:
        B._ACTIVE[:] = []
        gmsh.finalize()


def test_the_map_of_the_faces_has_bodies_and_sheets():
    from hertzon.solver.bridge import Bridge
    try:
        a, b = _scene()
        s = gmsh.model.occ.addRectangle(0, 0, 20e-3, 1e-3, 1e-3)
        gmsh.model.occ.synchronize()
        geos = {"Body A": (3, a), "Body B": (3, b), "Sheet": (2, s)}
        owner = Bridge._face_owners(types.SimpleNamespace(
            geos={n: types.SimpleNamespace(dim=d, tags=[t]) for n, (d, t) in geos.items()}))
        assert sorted(owner) == sorted(t for _, t in gmsh.model.getEntities(2))
        assert [list(owner.values()).count(n) for n in geos] == [6, 6, 1] and owner[s] == "Sheet"
    finally:
        gmsh.finalize()


def test_a_lost_volume_names_the_object_it_was_a_piece_of():
    """gmsh is shut down when commit_geometry raises "Unknown model region with tag N": the objects still know their tags."""
    import types
    import hertzon.solver.bridge as B
    b = types.SimpleNamespace(geos={"OuterBox": types.SimpleNamespace(tags=[5, 1, 9]), "Other": types.SimpleNamespace(tags=[2])},
                              tess={}, face_owner={})
    B._ACTIVE[:] = [b]
    try:
        msg = B.explain_failure(RuntimeError("Unknown model region with tag 5"))
    finally:
        B._ACTIVE[:] = []
    assert len(msg) == 1 and "Volume 5" in msg[0] and "OuterBox" in msg[0] and "Other" not in msg[0]
    B._ACTIVE[:] = [b]
    try:
        assert "OuterBox" not in " ".join(B.explain_failure(RuntimeError("Unknown model region with tag 77")))
    finally:
        B._ACTIVE[:] = []


def _cube_mesh(x0, x1):
    """points / triangles of the box x0..x1 on every axis (two triangles per face)."""
    import numpy as np
    P = np.array([[x, y, z] for x in (x0, x1) for y in (x0, x1) for z in (x0, x1)], float)
    idx = lambda x, y, z: x * 4 + y * 2 + z  # noqa: E731
    quads = [((0, 0, 0), (0, 1, 0), (0, 1, 1), (0, 0, 1)), ((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1)),
             ((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)), ((0, 1, 0), (1, 1, 0), (1, 1, 1), (0, 1, 1)),
             ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)), ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1))]
    T = []
    for q in quads:
        i = [idx(*v) for v in q]
        T += [[i[0], i[1], i[2]], [i[0], i[2], i[3]]]
    return P, np.array(T)


def test_the_distance_to_a_surface_mesh_is_exact():
    import numpy as np
    import hertzon.solver.bridge as B
    P, T = _cube_mesh(0.0, 1.0)
    for pt, want in (((0.5, 0.5, 0.0), 0.0), ((0.5, 0.5, 0.5), 0.5), ((2, 0.5, 0.5), 1.0), ((2, 2, 0.5), 2 ** 0.5),
                     ((2, 2, 2), 3 ** 0.5), ((0.3, 0.2, 1.0), 0.0), ((-1, -1, -1), 3 ** 0.5)):
        assert abs(B.surface_distance(pt, P, T) - want) < 1e-9, pt
    assert B.surface_distance((0, 0, 0), None, None) is None


def test_a_surface_without_a_solid_names_the_body_whose_surface_passes_through_the_place():
    """EMerge's mesh update raises KeyError (n1, n2, n3) for a surface triangle that no tetrahedron has: the body whose surface
    passes through that place holds it - a body that merely contains the place (a box around it) is not named."""
    import numpy as np
    import hertzon.solver.bridge as B
    small_p, small_t = _cube_mesh(0.0, 0.01)
    big_p, big_t = _cube_mesh(-1.0, 1.0)                                    # contains the place, its surface is far away
    tess = {"Holder": types.SimpleNamespace(points=small_p, tris=small_t, dim=3, bbox=(0, 0, 0, 0.01, 0.01, 0.01)),
            "Around": types.SimpleNamespace(points=big_p, tris=big_t, dim=3, bbox=(-1, -1, -1, 1, 1, 1))}
    nodes = np.array([[0.002, 0.004, 0.003], [0.002, 0.002, 0.005], [0.01, 0.01, 0.01]])      # 3 x N: the triangle lies on z = 0.01
    b = B.Bridge.__new__(B.Bridge)
    b.tess = tess
    m = types.SimpleNamespace(mesh=types.SimpleNamespace(nodes=nodes))
    lines = B.Bridge.loose_triangle_hints(b, m, (0, 1, 2))
    assert "no solid behind it" in lines[0] and "mm" in lines[0]
    assert "'Holder'" in lines[1] and "Around" not in lines[1]
    assert B.Bridge.loose_triangle_hints(b, types.SimpleNamespace(mesh=None), (0, 1, 2)) == []     # never hides the real error
