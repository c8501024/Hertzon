"""Volume field plots: a scalar inside a solid as see-through iso surfaces of the field in its tetrahedra."""
from __future__ import annotations

import types

import numpy as np
import pyvista as pv
import pytest

from hertzon.gui import fields as F
from hertzon.solver.results import ResultStore


@pytest.fixture
def plot(tmp_path, monkeypatch):
    """A 1 mm cube of tetrahedra, object "Box", with |E| = 1000 * z / mm (V/m) along z, at the four corners
    of every tetrahedron (per-element format)."""
    cube = pv.ImageData(dimensions=(7, 7, 7), spacing=(1e-3 / 6,) * 3).triangulate()
    nodes = np.asarray(cube.points, float)
    tets = np.asarray(cube.cells_dict[pv.CellType.TETRA], np.int64)
    z = nodes[tets].reshape(-1, 3)[:, 2]
    E = np.column_stack([np.zeros_like(z), np.zeros_like(z), 1e6 * z]).astype(complex)
    st = ResultStore(tmp_path)
    st.save_npz("mesh.npz", nodes=nodes, tets=tets, tet_obj=np.zeros(len(tets), np.int64), obj_names=np.array(["Box"]))
    st.save_npz("fields_LastAdaptive.npz", tet4=np.array([1]), freq_0=np.array([1e9]), E_0_1=E, H_0_1=E / 377)
    monkeypatch.setattr(F, "store_for", lambda doc, solution: (ResultStore(tmp_path), "LastAdaptive"))
    monkeypatch.setattr(F, "source_vector", lambda doc, st, fields, grid, which, fi, port, solution=None:
                        fields[f"{which}_{fi}_{port}"].astype(np.complex128))
    F._cache.clear()
    box = types.SimpleNamespace(dim=3, material="vacuum", model=True)
    design = types.SimpleNamespace(units="mm", obj=lambda n: box, has_obj=lambda n: n == "Box")
    project = types.SimpleNamespace(material=lambda m: types.SimpleNamespace(conductivity="0", permittivity="1",
                                                                           loss_tangent="0", kind="dielectric"))
    doc = types.SimpleNamespace(design=design, project=project)
    view = types.SimpleNamespace(actors={"Box": types.SimpleNamespace(mesh=cube.extract_surface().triangulate(),
                                                                     edge_mesh=None)})
    return doc, view


def test_iso_surfaces_inside_a_solid(plot):
    doc, view = plot
    meshes, info = F.make_overlay(doc, view, "Mag_E", "Setup1 : LastAdaptive", objects=["Box"],
                                  attrs={"Volume": "True", "IsoSurfaces": "4"})
    assert len(meshes) == 4                          # one see-through surface per iso value
    levels = F.iso_levels(0.0, 1000.0, 4, False)
    ops = []
    for (iso, kw), value in zip(meshes, levels):
        # |E| grows linearly with z: the iso surface of value v is the plane z = v / 1000 mm across the box
        z = np.asarray(iso.points)[:, 2]
        assert np.allclose(z, value * 1e-6, atol=1e-9)
        assert iso.bounds[1] - iso.bounds[0] == pytest.approx(1e-3)
        assert np.allclose(iso.point_data["Mag_E"], value)
        ops.append(kw["opacity"])
    assert ops == sorted(ops) and ops[-1] < 1        # the strong field more opaque, none hides the rest
    assert [kw["show_scalar_bar"] for _, kw in meshes] == [True, False, False, False]
    assert "max 1000" in info


def test_iso_surfaces_follow_the_phase_and_limits(plot):
    doc, view = plot
    prep = F.prepare_overlay(doc, view, "Mag_E", "Setup1 : LastAdaptive", objects=["Box"],
                             attrs={"Volume": "True", "IsoSurfaces": "1", "Scale": "Use Limits",
                                    "Min": "0", "Max": "400"})
    meshes, _ = F.overlay_at(prep, 0.0)
    assert np.allclose(np.asarray(meshes[0][0].points)[:, 2], 0.2e-3, atol=1e-9)     # 200 V/m: half of the limit
    meshes, _ = F.overlay_at(prep, 60.0)
    # at 60 deg the instantaneous field is half: 200 V/m now lies at z = 0.4 mm
    assert np.allclose(np.asarray(meshes[0][0].points)[:, 2], 0.4e-3, atol=1e-9)


def test_cloud_keeps_the_dots(plot):
    doc, view = plot
    meshes, _ = F.make_overlay(doc, view, "Mag_E", "Setup1 : LastAdaptive", objects=["Box"],
                               attrs={"Volume": "True", "VolumeType": "Cloud", "ArrowCount": "50"})
    assert len(meshes) == 1 and meshes[0][0].n_points > 50 * 8     # glyph spheres of many dots
