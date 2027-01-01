import copy

import numpy as np

from hertzon.kernel import occ as K
from hertzon.model.design import Project, Assignment, FaceRef
from hertzon.model.facetrack import track_faces


def test_assignment_follows_renumbered_face():
    p = Project()
    d = p.designs[0]
    d.add_object("CreateBox", Position="0,0,0", XSize="2mm", YSize="1mm", ZSize="1mm")
    K.ensure_gmsh("facetrack_test")
    t = K.tessellate(K.build_design(d, d.evaluator(p)))
    ix = int(np.argmax([c[0] for c in t["Box1"].face_center]))
    a = Assignment("P1", "Wave Port", {}, faces=[FaceRef("Box1", ix)])
    d.excitations.append(a)
    track_faces(d, t)
    t2 = copy.deepcopy(t)
    tb = t2["Box1"]
    perm = list(range(len(tb.face_area)))[::-1]
    inv = np.argsort(perm)
    for k in ("face_area", "face_normal", "face_center"):
        setattr(tb, k, [getattr(tb, k)[i] for i in perm])
    tb.tri_face = inv[tb.tri_face]
    track_faces(d, t2)
    assert a.faces[0].face == inv[ix]


def test_signature_stays_while_the_face_does_not_change():
    """The signature is part of the key of a solution (solver.keys.model_key). Another display quality, or another
    computer, changes its last digits, and for a curved face its mean normal and flatness: a model solved from the command
    line was outdated as soon as the window had drawn it. A change of the size still renews it."""
    from hertzon.solver.keys import model_key, same_model
    from hertzon.model.design import Setup
    p = Project()
    d = p.designs[0]
    d.variables["h"] = "3mm"
    d.add_object("CreateCylinder", name="Rod", CenterPosition="0,0,0", Radius="1mm", Height="h")
    st = Setup("Setup1")
    d.boundaries.append(Assignment("Open", "Radiation", {}, faces=[FaceRef("Rod", i) for i in range(3)]))
    K.ensure_gmsh("facetrack_test")

    def drawn(quality):
        import gmsh
        gmsh.model.remove()
        gmsh.model.add("facetrack_test")
        track_faces(d, K.tessellate(K.build_design(d, d.evaluator(p)), quality))
        return model_key(p, d, st), copy.deepcopy([f.sig for f in d.boundaries[0].faces])
    bare = model_key(p, d, st)                      # as a script or the MCP server writes the file
    first = drawn("coarse")
    assert bare != first[0] and same_model(bare, p, d, st) and same_model(first[0], p, d, st)
    assert drawn("fine") == first
    d.variables["h"] = "4mm"
    assert not same_model(bare, p, d, st) and not same_model(first[0], p, d, st)
    assert sum(a != b for a, b in zip(drawn("fine")[1], first[1])) == 2      # the side and one end, the other stays
