"""Remesh (stable) meshes again when gmsh leaves tetrahedra without volume (#694): another seed, then gmsh's
optimizer; a pass without slivers keeps its mesh."""
import types

import gmsh
import numpy as np
import pytest

from hertzon.solver import bridge as B


def _model(monkeypatch, qualities):
    """A stand-in model whose successive meshes have the given minimum qualities."""
    seq = list(qualities)
    log = []
    m = types.SimpleNamespace(mesh=types.SimpleNamespace(n_tets=100))
    m._reset_mesh = lambda: log.append("reset")
    m.generate_mesh = lambda regenerate=False: (log.append(("gen", gmsh.option.getNumber("Mesh.RandomSeed"))),
                                               seq.pop(0) if len(seq) > 1 else None)
    amr = types.SimpleNamespace(set_refinement_function=lambda g, r: log.append("sizefield"))
    import hertzon.solver.bisect as BI
    monkeypatch.setattr(BI, "mesh_quality", lambda m: np.array([0.5, seq[0]]))
    monkeypatch.setattr(B, "warn", lambda s: log.append(("warn", s)))
    monkeypatch.setattr(B, "info", lambda s: None)
    return m, amr, log


@pytest.fixture(autouse=True)
def _gmsh():
    if not gmsh.isInitialized():
        gmsh.initialize()
    gmsh.option.setNumber("Mesh.RandomSeed", 1)
    yield


def test_no_slivers_keeps_the_mesh(monkeypatch):
    m, amr, log = _model(monkeypatch, [0.3])
    B._stable_without_slivers(m, amr, 1.4, 2)
    assert log == []


def test_slivers_mesh_again_with_another_seed_and_the_size_field(monkeypatch):
    m, amr, log = _model(monkeypatch, [1e-12, 0.3])
    B._stable_without_slivers(m, amr, 1.4, 2)
    gens = [x for x in log if isinstance(x, tuple) and x[0] == "gen"]
    assert gens == [("gen", 8.0)]                          # one more mesh, another seed
    assert log.index("sizefield") < log.index(gens[0])     # with the stable size field, not the plain one
    assert gmsh.option.getNumber("Mesh.RandomSeed") == 1   # the seed of the later passes is unchanged


def test_slivers_in_every_seed_end_with_the_optimizer(monkeypatch):
    m, amr, log = _model(monkeypatch, [1e-12, 1e-12, 1e-12, 1e-12, 0.3])
    opt = []
    monkeypatch.setattr(gmsh.model.mesh, "generate", lambda dim=3: None)
    monkeypatch.setattr(gmsh.model.mesh, "optimize", lambda method="", *a, **k: opt.append(method))
    gen = m.generate_mesh
    m.generate_mesh = lambda regenerate=False: (gmsh.model.mesh.generate(3), gen(regenerate))[1]
    B._stable_without_slivers(m, amr, 1.4, 2)
    assert len([x for x in log if isinstance(x, tuple) and x[0] == "gen"]) == 4      # 3 seeds, then optimized
    assert opt == [""]                                    # gmsh's own optimizer once, not Netgen
    assert gmsh.option.getNumber("Mesh.RandomSeed") == 1
