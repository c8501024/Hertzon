"""Magnetostatic solutions of a 3D design (SolutionType "Magnetostatic").

EMerge's magnetostatic module (Simulation.ms) solves curl(nu curl A) = J + curl(nu Br) for the vector potential A
with second order edge elements; nu = 1 / (mu0 mur) of the materials, so iron is a material with a large
permeability. Hertzon gives it the model, the coils and magnets and runs the adaptive passes:

- Coil on an object: a closed winding around an axis (current per turn times the number of turns).
- Coil on two faces of one object: the current enters at the first face and leaves at the second (DC conduction
  between them in the object).
- Permanent Magnet on an object: remanence Br in a direction; its recoil permeability is that of the material.
- Magnetic Symmetry faces: the flux crosses them at right angles (n x H = 0). Magnetic Insulation faces and the
  outer faces of the model: the flux runs along them (n x A = 0, B.n = 0).

One solve per pass gives the field of each coil at 1 A per turn and of the magnets (one factorisation), the
inductance matrix in the energy form and the flux linkage of every coil. The passes refine the tetrahedra with the
largest error of H (the difference to its average at the mesh nodes, Zienkiewicz-Zhu) until the magnetic energy and
every inductance change less than the percent error between two passes.
"""
from __future__ import annotations

import time

import numpy as np

from ..model import schema
from .bridge import emit, info, warn
from .lazy_fields import TET10_EDGES, field_layout
from .static import GAUSS4, StaticBridge, flux_error, tet_geometry

MU0 = 4e-7 * np.pi
PEC_CONDUCTIVITY = 1e12     # S/m: a PEC coil has (almost) no DC resistance


class MagnetostaticBridge(StaticBridge):
    """The magnetostatic solve of a design: geometry, mesh operations and mesh refinement as for the electrostatic
    solve, coils, magnets, the inductance matrix and the fields B, H, A and J."""

    @property
    def dc(self) -> bool:
        return False

    @property
    def kind_name(self) -> str:
        return "magnetostatic"

    def electrode(self, mat) -> bool:
        return False            # no equipotential bodies

    def activate_physics(self, m) -> None:
        m.set_physics(False, False, True)

    def set_contrast(self) -> None:
        self.k_conductor = np.inf
        self.k_insulator = 0.0

    def air_material(self):
        return self.em.Material(name="air")

    def permeability(self, mat) -> float:
        try:
            return float(np.real(self.ev.value(mat.permeability or "1")))
        except Exception:  # noqa: BLE001
            return 1.0

    def em_material(self, name: str):
        em = self.em
        mat = self.project.material(name)
        cond = PEC_CONDUCTIVITY if getattr(mat, "pec", False) else self.conductivity(mat)
        ur = self.permeability(mat)
        if getattr(mat, "anisotropic", False):
            vals = [float(np.real(self.ev.value(x))) for x in (mat.permeability_tensor or "").split(",") if x.strip()]
            if len(vals) == 3:
                ur = np.diag(vals)
        return em.Material(ur=ur, cond=cond, color=mat.color, name=mat.name)

    # ---- assignments ------------------------------------------------------------------------
    def assign_static(self) -> None:
        """EMerge coils, permanent magnets and boundaries of the Magnetostatic assignments."""
        em, ms, ev = self.em, self.m.ms, self.ev
        self.terminals: list[dict] = []     # coils, in the order of the inductance matrix
        self.magnets: list[dict] = []
        self.charges: list[dict] = []
        self.grounds: list[str] = []
        for e in self.design.excitations:
            if not e.enabled:
                continue
            if e.kind not in schema.MS_EXCITATIONS:
                warn(f"{e.name}: a {e.kind} has no meaning in a magnetostatic solution; skipped")
                continue
            props = e.props
            if e.kind == "Permanent Magnet":
                vols = [g for g in (self.geos.get(o) for o in e.objects) if g is not None and getattr(g, "dim", 0) == 3]
                if not vols:
                    warn(f"{e.name}: a Permanent Magnet needs a solid object; skipped")
                    continue
                br = float(np.real(ev.value(props.get("Remanence", "1.2") or "0")))
                d = np.array(ev.vector(props.get("Direction", "0,0,1") or "0,0,1"), float)
                if np.linalg.norm(d) == 0:
                    warn(f"{e.name}: the magnetization direction is zero; skipped")
                    continue
                rem = br * d / np.linalg.norm(d)
                tags = [int(t) for g in vols for t in g.tags]
                ms.bc.PermanentMagnet(em.DomainSelection(tags), remanence=tuple(rem))
                self.magnets.append({"name": e.name, "remanence": rem.tolist()})
                info(f"Permanent Magnet '{e.name}': Br {br:.6g} T along ({', '.join(f'{x:.3g}' for x in d)})")
                continue
            current = float(np.real(ev.value(props.get("Current", "1A") or "0")))
            turns = max(1, ev.integer(props.get("Turns", "1") or "1"))
            if e.faces:
                owners = list(dict.fromkeys(f.obj for f in e.faces))
                g = self.geos.get(owners[0])
                if len(e.faces) != 2 or len(owners) != 1 or g is None or getattr(g, "dim", 0) != 3:
                    warn(f"{e.name}: a Coil on faces needs exactly two faces of one solid object (the terminals); "
                         "skipped")
                    continue
                ends = []
                for f in e.faces:
                    _, tags = self.selection_for(type(e)(e.name, e.kind, e.props, faces=[f]))
                    ends.append(em.FaceSelection(tags))
                if not all(len(x.tags) for x in ends):
                    warn(f"{e.name}: a terminal face was not found in the solver model; skipped")
                    continue
                ms.bc.Coil(em.DomainSelection([int(t) for t in g.tags]), current=current, turns=turns,
                           terminal_in=ends[0], terminal_out=ends[1], name=e.name)
                how = f"between two faces of '{owners[0]}'"
            else:
                vols = [g for g in (self.geos.get(o) for o in e.objects) if g is not None and getattr(g, "dim", 0) == 3]
                if not vols:
                    warn(f"{e.name}: a Coil needs a solid object (or two of its faces); skipped")
                    continue
                origin = ev.point(props.get("AxisOrigin", "0,0,0") or "0,0,0")
                axis = ev.vector(props.get("AxisDirection", "0,0,1") or "0,0,1")
                if np.linalg.norm(axis) == 0:
                    warn(f"{e.name}: the axis direction is zero; skipped")
                    continue
                ms.bc.Coil(em.DomainSelection([int(t) for g in vols for t in g.tags]), current=current, turns=turns,
                           axis_origin=origin, axis_direction=axis, name=e.name)
                how = "around its axis"
            self.terminals.append({"name": e.name, "value": current, "turns": turns, "vol_tags": []})
            info(f"Coil '{e.name}': {current:.6g} A x {turns} turn(s) {how}")
        for b in self.design.boundaries:
            if not b.enabled:
                continue
            if b.kind not in schema.MS_BOUNDARIES:
                warn(f"{b.name}: a {b.kind} boundary has no meaning in a magnetostatic solution; skipped")
                continue
            _, tags = self.selection_for(b)
            if not tags:
                warn(f"{b.name}: empty selection, skipped")
                continue
            cls = ms.bc.MagneticSymmetry if b.kind == "Magnetic Symmetry" else ms.bc.MagneticInsulation
            cls(em.FaceSelection(tags))
            info(f"{b.kind} '{b.name}' on {len(tags)} face(s)")
        if not self.terminals and not self.magnets:
            raise RuntimeError("A magnetostatic solution needs a Coil or a Permanent Magnet: there is no source of "
                               "the field")

    def set_sources(self, volts, with_charges) -> None:      # the coils carry their currents in every solve
        return

    # ---- solve ------------------------------------------------------------------------------
    def new_mesh(self) -> None:
        self.m.ms.reset()

    def conductor_mask(self) -> np.ndarray:
        return np.zeros(self.m.mesh.n_tets, bool)

    def solve_pass(self, step: int) -> dict:
        """One solve on the current mesh: the inductance matrix, the flux linkages, the energy and the error."""
        from emerge._emerge.physics.magnetostatic.magnetostatic_data import MSData
        from . import bridge as B
        m = self.m
        self.new_mesh()
        emit("progress", value=self._pv(step, 0.2), text=f"Pass {step}: solving the coils and magnets")
        t0 = time.time()
        m.state.data.ms = MSData()          # no solution of an earlier mesh is kept
        fd = m.ms.run_static(nthreads=B.SOLVER_THREADS or None).field[-1]
        t_solve = time.time() - t0
        self.fd = fd
        nodes, tets = np.asarray(m.mesh.nodes), np.asarray(m.mesh.tets)
        P, vol, lengths = tet_geometry(nodes, tets)
        gauss = np.einsum("qk,dkn->dqn", GAUSS4, P)
        pts = np.concatenate([gauss, P], axis=1)                # Gauss points, then the corners
        B_ = self.curl(fd.A, pts)                                # (3, N, 8)
        nu = 1.0 / np.maximum(np.asarray(fd._ur)[0, 0, :], 1e-12)
        br = np.asarray(fd._br)
        Bg = B_[:, :, :4]
        energy = 0.5 / MU0 * float((((Bg ** 2).sum(0) * nu[:, None]).mean(1) * vol).sum())
        res = {"tets": int(m.mesh.n_tets), "time": t_solve, "energy": energy}
        if len(fd.coil_names):
            res["C"] = np.asarray(fd.L, float)
            res["Q"] = np.asarray(fd.flux_linkage, float)
        res["potentials"], res["source_potentials"] = {}, {}
        err = flux_error(B_[:, :, 4:] - br[:, :, None], nu, vol, tets, nodes.shape[1], np.ones(len(vol), bool))
        res["error"] = err / err.max() if err.max() > 0 else err
        res["lengths"] = lengths
        res["field"], res["units"] = fd.A, []
        return res

    def curl(self, a: np.ndarray, pts: np.ndarray) -> np.ndarray:
        """B = curl A (3, N, K) at K points per tetrahedron, pts (3, K, N), each point in its own tetrahedron."""
        n, k = pts.shape[2], pts.shape[1]
        mapping = np.repeat(np.arange(n, dtype=np.int64), k)
        xs, ys, zs = (pts[i].T.ravel() for i in range(3))
        ones = np.ones(self.m.mesh.n_tets, dtype=np.complex128)
        b = self.fd.basis.interpolate_curl(np.asarray(a, np.complex128), xs, ys, zs, ones, mapping, usenan=False)
        return np.real(np.array(b)).reshape(3, n, k)

    def vector_potential(self, a: np.ndarray, pts: np.ndarray) -> np.ndarray:
        n, k = pts.shape[2], pts.shape[1]
        mapping = np.repeat(np.arange(n, dtype=np.int64), k)
        xs, ys, zs = (pts[i].T.ravel() for i in range(3))
        v = self.fd.basis.interpolate(np.asarray(a, np.complex128), xs, ys, zs, mapping, usenan=False)
        return np.real(np.array(v)).reshape(3, n, k)

    def _convergence(self, passes, converged, tol, names) -> dict:
        out = super()._convergence(passes, converged, tol, names)
        out["magnetostatic"] = True
        return out

    # ---- results ----------------------------------------------------------------------------
    def save_static(self, res: dict, names: list[str]) -> None:
        """static.json: the inductance matrix, the flux linkages, the DC resistances and the energy."""
        fd = self.fd
        rdc = [None if not np.isfinite(r) else float(r) for r in np.asarray(fd.R_dc, float)]
        out = {"kind": "Magnetostatic", "terminals": names, "coils": names,
               "currents": [t["value"] for t in self.terminals], "turns": [t["turns"] for t in self.terminals],
               "energy": res["energy"], "magnets": self.magnets, "grounds": [],
               "inductance": np.asarray(fd.L, float).tolist(),
               "flux_linkage": np.asarray(fd.flux_linkage, float).tolist(),
               "flux_magnets": np.asarray(fd.psi_magnets, float).tolist(), "resistance_dc": rdc}
        self.store.write_json("static.json", out)
        if names:
            info("Inductance matrix (nH): " + "; ".join(
                f"{a}: " + ", ".join(f"{1e9 * x:.6g}" for x in row) for a, row in zip(names, fd.L)))
            info("Flux linkage (Wb): " + ", ".join(f"{a}: {x:.6g}" for a, x in zip(names, fd.flux_linkage)))
        info(f"Magnetic energy {res['energy']:.6g} J")

    def coil_density(self) -> list[np.ndarray]:
        """The current density (3, N_tets) of each coil at 1 A per turn, constant per tetrahedron."""
        ms = self.m.ms
        out = []
        try:
            dirichlet = ms._dirichlet_tris()
            for coil in ms.bc.coils:
                tets, J = ms._coil_density(coil)
                J = ms._divergence_free(tets, J, dirichlet)
                d = np.zeros((3, self.m.mesh.n_tets))
                d[:, tets] = J.mean(axis=1)
                out.append(d)
        except Exception as ex:  # noqa: BLE001 - the J plot is an extra, the solution stands without it
            warn(f"The current density of the coils could not be evaluated for the field plots ({ex})")
            return []
        return out

    def save_static_fields(self, res: dict, names: list[str]) -> None:
        """B, H, A and J of the field as set (excitation 1: every coil at its current and the magnets) and of each
        coil alone at 1 A per turn (excitation 2, 3 ...) as solution 'LastAdaptive', at the corners (and edge
        midpoints) of every tetrahedron, in the layout of the high-frequency fields (lazy_fields.field_layout)."""
        m, fd = self.m, self.fd
        nodes, tets = np.asarray(m.mesh.nodes), np.asarray(m.mesh.tets)
        nt = tets.shape[1]
        ncoil = len(names)
        sols = [fd.A] + [fd.A_coils[:, k] for k in range(ncoil)]
        quad = nt * len(sols) <= 600_000
        P = nodes[:, tets]
        if quad:
            P = np.concatenate([P, np.stack([(P[:, i] + P[:, j]) / 2 for i, j in TET10_EDGES], axis=1)], axis=1)
        npt = P.shape[1]
        ur = np.asarray(fd._ur, float)
        uinv = np.linalg.inv(np.moveaxis(ur, 2, 0))              # (N, 3, 3)
        br = np.asarray(fd._br, float)                           # (3, N)
        dens = self.coil_density()
        out = {"tet4" if npt == 4 else "tet10": np.array([1]), "layout": field_layout(npt), "freq_0": np.array([0.0])}
        for k, a in enumerate(sols):
            Bv = np.transpose(self.curl(a, P), (1, 2, 0))       # (N, npt, 3)
            Av = np.transpose(self.vector_potential(a, P), (1, 2, 0))
            rem = br.T[:, None, :] if k == 0 else 0.0            # the unit solutions have no magnets
            Hv = np.einsum("nij,nkj->nki", uinv, Bv - rem) / MU0
            if k == 0:
                J = sum((c * d for c, d in zip(fd.currents, dens)), np.zeros((3, nt)))
            else:
                J = dens[k - 1] if dens else np.zeros((3, nt))
            Jv = np.repeat(J.T[:, None, :], npt, axis=1)
            num = k + 1
            out[f"B_0_{num}"] = Bv.reshape(-1, 3).astype(np.complex64)
            out[f"H_0_{num}"] = Hv.reshape(-1, 3).astype(np.complex64)
            out[f"A_0_{num}"] = Av.reshape(-1, 3).astype(np.complex64)
            out[f"J_0_{num}"] = Jv.reshape(-1, 3).astype(np.complex64)
        self.store.save_npz("fields_LastAdaptive.npz", **out)
        (self.store.folder / "solution_LastAdaptive.npz").unlink(missing_ok=True)
        rows = [{"number": 1, "name": "Excitations", "label": "Excitations as set", "kind": "Static"}]
        rows += [{"number": k + 2, "name": n, "label": f"1 A per turn in {n}", "kind": "Static"}
                 for k, n in enumerate(names)]
        self.store.write_json("field_sources.json", rows)
        info("Fields saved (B, H, A and J)")
