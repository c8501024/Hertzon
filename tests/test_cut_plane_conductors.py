"""Cut planes leave the inside of conductors blank: the solver has no field there (#695)."""
from __future__ import annotations

import types

import numpy as np
import pyvista as pv
import pytest

from hertzon.gui import fields as F
from hertzon.solver.results import ResultStore


def _plot(tmp_path, monkeypatch, cond_tets: bool):
    cube = pv.ImageData(dimensions=(5, 5, 5), spacing=(0.25e-3,) * 3).triangulate()
    nodes = np.asarray(cube.points, float)
    tets = np.asarray(cube.cells_dict[pv.CellType.TETRA], np.int64)
    upper = nodes[tets].mean(axis=1)[:, 2] > 0.5e-3                 # the conductor
    E = np.repeat(np.column_stack([np.zeros(len(tets)), np.zeros(len(tets)), np.full(len(tets), 5.0)]), 4,
                  axis=0).astype(complex)
    st = ResultStore(tmp_path)
    extra = {"cond_tets": np.flatnonzero(upper).astype(np.int32)} if cond_tets else {}
    st.save_npz("mesh.npz", nodes=nodes, tets=tets, tet_obj=upper.astype(np.int64),
                obj_names=np.array(["Diel", "Metal"]), **extra)
    st.save_npz("fields_LastAdaptive.npz", tet4=np.array([1]), freq_0=np.array([1e9]), E_0_1=E, H_0_1=E / 377)
    monkeypatch.setattr(F, "store_for", lambda doc, solution: (ResultStore(tmp_path), "LastAdaptive"))
    monkeypatch.setattr(F, "source_vector", lambda doc, st, fields, grid, which, fi, port, solution=None:
                        fields[f"{which}_{fi}_{port}"].astype(np.complex128))
    F._cache.clear()
    mats = {"Diel": types.SimpleNamespace(material="FR4"), "Metal": types.SimpleNamespace(material="pec")}
    from hertzon.model.design import Project
    proj = Project()
    des = types.SimpleNamespace(units="mm", has_obj=lambda n: n in mats, obj=lambda n: mats[n])
    doc = types.SimpleNamespace(design=des, project=proj, evaluator=lambda: proj.designs[0].evaluator(proj))
    return doc, types.SimpleNamespace(actors={})


@pytest.mark.parametrize("saved", [True, False], ids=["solver list", "old result: conductor objects"])
def test_cut_plane_is_blank_inside_conductors(tmp_path, monkeypatch, saved):
    doc, view = _plot(tmp_path, monkeypatch, saved)
    meshes, _ = F.make_overlay(doc, view, "Mag_E", "Setup1 : LastAdaptive", plane="XZ@")
    s = meshes[0][0]
    z = np.asarray(s.points)[:, 2]
    assert s.n_cells and z.max() <= 0.5e-3 + 1e-9                  # nothing above the conductor's face
    assert z.min() < 0.1e-3                                         # the dielectric is drawn


def test_drawn_sheet_through_a_conductor_is_blank_there(tmp_path, monkeypatch):
    doc, _view = _plot(tmp_path, monkeypatch, True)
    grid, fields = F.load_grid(*F.store_for(None, ""))
    work = grid.copy(deep=False)
    work.point_data["cmag"] = np.linalg.norm(np.abs(fields["E_0_1"]), axis=1)
    cut = F.without_cells(work, F.conductor_cells(doc, F._mesh_of(grid), work.n_cells))
    sheet = pv.Rectangle([[0.1e-3, 0.4e-3, 0.2e-3], [0.9e-3, 0.4e-3, 0.2e-3], [0.9e-3, 0.4e-3, 0.9e-3]])
    s = F._sheet_cut(cut, sheet.triangulate())
    assert s is not None and np.asarray(s.points)[:, 2].max() <= 0.5e-3 + 1e-9
