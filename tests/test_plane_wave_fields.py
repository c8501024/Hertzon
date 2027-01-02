"""Stored fields of an incident plane wave at curved surfaces. Hertzon knows the place of every stored point in its
curved tetrahedron and computes the field there. EMerge's interpolate gets the points in space and searches for them:
both have to give the same field, and the search took most of the time in a model with many round bodies."""
import json
from pathlib import Path

import numpy as np

from hertzon.solver import bridge, curvilinear
from hertzon.solver.lazy_fields import TET10_EDGES

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_stored_fields_are_those_at_the_curved_points(tmp_path, monkeypatch):
    d = json.loads((EXAMPLES / "SphereRCS.hzn").read_text(encoding="utf-8"))
    design = d["designs"][0]
    setup = design["setups"][0]
    setup["props"].update(MaximumPasses="1", MinimumPasses="1", SaveFields="True")
    (tmp_path / "sphere.hzn").write_text(json.dumps(d), encoding="utf-8")
    save, seen, curved = bridge.Bridge.save_fields, [], []

    def compare(self, fields, label, **kw):
        save(self, fields, label, **kw)
        fld, mesh, cm = fields[0], self.m.mesh, self.curved_mesh()
        stored, conductor = (np.load(self.store.folder / f) for f in (f"fields_{label}.npz", "mesh.npz"))
        tets = np.setdiff1d(cm["curv_tets"], conductor["cond_tets"])      # no field is solved inside a conductor
        X = np.transpose(np.asarray(mesh.nodes)[:, np.asarray(mesh.tets)[:, tets]], (2, 1, 0))
        lam = np.vstack([np.eye(4)] + [(np.eye(4)[i] + np.eye(4)[j]) / 2 for i, j in TET10_EDGES])
        P, _ = curvilinear.curved_map(X, cm["curv_disp"][np.searchsorted(cm["curv_tets"], tets)], lam)
        fld.set_field_vector()
        f = fld.interpolate(*P.reshape(-1, 3).T, usenan=False, mapping=np.repeat(tets, 10).astype(np.int64))
        for name, values in (("E", f.E), ("H", f.H)):
            own = stored[f"{name}_0_1"].reshape(-1, 10, 3)[tets].reshape(-1, 3).T
            seen.append(np.abs(own - values).max() / np.abs(values).max())
        # the scattered and the total energy, as the sum over EMerge's scattered and total field
        nodes, t = np.asarray(mesh.nodes), np.asarray(mesh.tets)
        vol = np.abs(np.linalg.det((nodes[:, t[1:]] - nodes[:, t[:1]]).transpose(2, 0, 1))) / 6
        centre, every = nodes[:, t].mean(axis=1), np.arange(t.shape[1])
        for scattered, energy in zip((True, False), bridge.scattered_energy(fld, self.m)):
            g = (fld.relative if scattered else fld).interpolate(*centre, usenan=False, mapping=every)
            seen.append(abs(energy / np.sum(np.real(g.er) * np.sum(np.abs(g.E) ** 2, axis=0) * vol) - 1))
        curved.append(len(tets))

    monkeypatch.setattr(bridge.Bridge, "save_fields", compare)
    assert bridge.run(str(tmp_path / "sphere.hzn"), design["name"], setup["name"], str(tmp_path / "out")) == 0
    assert min(curved) > 100, curved
    assert max(seen) < 1e-5, seen
