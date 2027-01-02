"""Electrostatic and DC conduction solutions of a 3D design (SolutionType "Electrostatic", "DC Conduction").

The potential V solves div(eps grad V) = -rho. EMerge's heat conduction module solves the same equation,
div(k grad T) = -q, with second order Lagrange elements: the thermal conductivity k is the relative permittivity
er of each material, a temperature is a potential in volts and a heat source is a charge density over e0.

- Voltage excitation: the potential of a conductor (its volume) or of faces (fixed temperature).
- Ground boundary: 0 V on faces or objects.
- Charge excitation: a charge spread over a volume or a face (heat source). On a conductor the charge floats.
- A conductor without an excitation floats: its permittivity is COND_CONTRAST times the largest one of the
  model, so its inside is an equipotential and it carries no net charge.
- The outer faces without an assignment are insulating (zero normal D, the natural boundary).

The capacitance matrix comes from one solve per Voltage excitation (1 V on it, 0 V on the others and on Ground):
C_ij = e0 * integral of er grad(V_i) . grad(V_j) over the dielectrics (the Galerkin energy form, symmetric).
Adaptive passes refine the tetrahedra with the largest error of the flux density D (the difference to its
average at the mesh nodes, Zienkiewicz-Zhu) until the energy and the capacitances change less than the percent
error between two passes.

DC conduction solves div(sigma grad V) = 0 the same way: k is the conductivity, PEC bodies are electrodes
(equipotential, k = COND_CONTRAST times the largest conductivity), insulators get k = INSULATOR_RATIO times it
(no current to speak of). A Current excitation injects a current (heat source = current density). The conductance
matrix G_ij = integral of sigma grad(V_i) . grad(V_j) over the conducting materials, the power the integral of
sigma |grad V|^2; the resistance matrix is the inverse of G (with a Ground; else referred to the first terminal).
"""
from __future__ import annotations

import os
import time

import numpy as np

from ..model.materials import is_conductor
from ..model import schema
from . import facematch
from .bridge import (Bridge, MeshRetry, emit, info, warn, keep_global_max_size, remesh_degenerate, mesh_defects,
                     solver_threads, _install_log_sink, _refine_stable, _refine_aura, _amr, hard_exit, _mark_compiled,
                     _first_run)
from .lazy_fields import TET10_EDGES, field_layout

EPS0 = 8.8541878128e-12
COND_CONTRAST = 1e6            # permittivity of a floating conductor over the largest one of the model
STATIC_CONDUCTOR_LIMIT = 1.0   # S/m: a material conducting more is a conductor (equipotential) in electrostatics
INSULATOR_RATIO = 1e-9      # DC conduction: conductivity of an insulator over the largest one of the model
AURA = "hzAURA (EMerge)"
INITIAL_DIVISIONS = 20         # initial mesh: elements of the model objects at most their largest extent / 20
MESH_FREQUENCY = 1e6           # EMerge asks for a frequency before it meshes; the static solve does not use it
# 4-point Gauss rule of a tetrahedron (exact for quadratic integrands: products of the linear gradients of
# second order elements)
_GA, _GB = 0.5854101966249685, 0.1381966011250105
GAUSS4 = np.full((4, 4), _GB)
np.fill_diagonal(GAUSS4, _GA)
_EDGES = ((0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3))


def static_conductor(mat) -> bool:
    """A conductor of an electrostatic solution: PEC or any material conducting more than 1 S/m."""
    return is_conductor(mat, STATIC_CONDUCTOR_LIMIT)


def tet_geometry(nodes: np.ndarray, tets: np.ndarray):
    """Corner coordinates (3, 4, N), volumes (N) and longest edges (N) of the tetrahedra."""
    P = nodes[:, tets]
    v1, v2, v3 = P[:, 1] - P[:, 0], P[:, 2] - P[:, 0], P[:, 3] - P[:, 0]
    vol = np.abs(np.einsum("ij,ij->j", v1, np.cross(v2, v3, axis=0))) / 6
    lengths = np.max([np.linalg.norm(P[:, i] - P[:, j], axis=0) for i, j in _EDGES], axis=0)
    return P, vol, lengths


def gradients(basis, T: np.ndarray, pts: np.ndarray) -> np.ndarray:
    """grad T (3, N, K) at K points per tetrahedron, pts (3, K, N), each point taken in its own tetrahedron."""
    n, k = pts.shape[2], pts.shape[1]
    mapping = np.repeat(np.arange(n, dtype=np.int64), k)
    xs, ys, zs = (pts[i].T.ravel() for i in range(3))
    g = basis.interpolate_grad(T, xs, ys, zs, None, mapping, usenan=False)
    return np.real(np.array(g)).reshape(3, n, k)


def values(basis, T: np.ndarray, pts: np.ndarray) -> np.ndarray:
    """T (N, K) at K points per tetrahedron, pts (3, K, N)."""
    n, k = pts.shape[2], pts.shape[1]
    mapping = np.repeat(np.arange(n, dtype=np.int64), k)
    xs, ys, zs = (pts[i].T.ravel() for i in range(3))
    return np.real(np.asarray(basis.interpolate(T, xs, ys, zs, mapping, usenan=False))).reshape(n, k)


def energy_matrix(grads: list[np.ndarray], k: np.ndarray, vol: np.ndarray, inside: np.ndarray) -> np.ndarray:
    """M_ij = integral of k grad(V_i) . grad(V_j) over the tetrahedra `inside`, from the gradients (3, N, 4) of
    each solution at the Gauss points."""
    w = (k * vol * inside)[:, None] / 4.0
    n = len(grads)
    M = np.zeros((n, n))
    for i in range(n):
        for j in range(i, n):
            M[i, j] = M[j, i] = float(((grads[i] * grads[j]).sum(0) * w).sum())
    return M


def flux_error(grad_corners: np.ndarray, k: np.ndarray, vol: np.ndarray, tets: np.ndarray, nn: int,
               active: np.ndarray) -> np.ndarray:
    """Zienkiewicz-Zhu error of the flux density D = k grad V per tetrahedron: the flux at its corners against the
    volume weighted average of the fluxes of all tetrahedra at that node, in the energy norm. Tetrahedra that are
    not `active` (conductors) neither count nor get an error."""
    D = grad_corners * k[None, :, None]                   # (3, N, 4)
    acc = np.zeros((3, nn))
    cnt = np.zeros(nn)
    a = np.where(active)[0]
    for j in range(4):
        for d in range(3):
            np.add.at(acc[d], tets[j, a], D[d, a, j] * vol[a])
        np.add.at(cnt, tets[j, a], vol[a])
    Dr = acc / np.maximum(cnt, 1e-300)
    err = np.zeros(len(vol))
    for j in range(4):
        e = Dr[:, tets[j]] - D[:, :, j]
        err += (e ** 2).sum(0) / np.maximum(k, 1e-300)
    err *= vol / 4
    err[~active] = 0.0
    return err


class StaticBridge(Bridge):
    """The electrostatic solve of a design: geometry, mesh operations and mesh refinement as for the
    high-frequency solve, its own excitations, passes and results."""

    k_conductor: float = 1e6

    # ---- model ------------------------------------------------------------------------------
    @property
    def dc(self) -> bool:
        return schema.is_dc(self.design)

    def electrode(self, mat) -> bool:
        """An equipotential body: a conductor in electrostatics, a PEC body in DC conduction."""
        return bool(getattr(mat, "pec", False)) if self.dc else static_conductor(mat)

    def conductivity(self, mat) -> float:
        try:
            return max(0.0, float(np.real(self.ev.value(mat.conductivity or "0"))))
        except Exception:  # noqa: BLE001
            return 0.0

    def largest_conductivity(self) -> float:
        best = 0.0
        for o in self.design.live_objects():
            if not o.model:
                continue
            try:
                mat = self.project.material(o.material)
            except Exception:  # noqa: BLE001
                continue
            if not getattr(mat, "pec", False):
                best = max(best, self.conductivity(mat))
        return best

    def em_material(self, name: str):
        em = self.em
        mat = self.project.material(name)
        if self.dc:
            if self.electrode(mat):
                k = self.k_conductor
            else:
                k = max(self.conductivity(mat), self.k_insulator)
            return em.Material(er=1.0, cond_thermal=k, color=mat.color, name=mat.name)
        if static_conductor(mat):
            return em.Material(er=1.0, cond_thermal=self.k_conductor, color=mat.color, name=mat.name)
        er = self.static_permittivity(mat)
        if getattr(mat, "anisotropic", False):
            vals = [float(np.real(self.ev.value(x))) for x in (mat.permittivity_tensor or "").split(",") if x.strip()]
            if len(vals) == 3:
                return em.Material(er=er, cond_thermal=np.diag(vals), color=mat.color, name=mat.name)
        return em.Material(er=er, cond_thermal=er, color=mat.color, name=mat.name)

    def static_permittivity(self, mat) -> float:
        """The relative permittivity at DC: the static one of a Debye material, else the permittivity."""
        ev = self.ev
        try:
            if (getattr(mat, "dispersion", "None") or "None") == "Debye":
                return float(np.real(ev.value(mat.eps_static)))
            return float(np.real(ev.value(mat.permittivity)))
        except Exception:  # noqa: BLE001
            return 1.0

    def largest_permittivity(self) -> float:
        best = 1.0
        for o in self.design.live_objects():
            if not o.model:
                continue
            try:
                mat = self.project.material(o.material)
            except Exception:  # noqa: BLE001
                continue
            if not static_conductor(mat):
                best = max(best, abs(self.static_permittivity(mat)))
        return best

    def build_auto_open(self) -> None:
        """Auto Open of an electrostatic design: an air box around the model, padded by its largest extent (or by
        the padding of the design settings). Its outer faces are insulating unless a Ground is assigned there."""
        settings = self.design.settings
        if settings.get("AutoOpen", "Off") == "Off":
            return
        em = self.em
        xmin, ymin, zmin, xmax, ymax, zmax = self.probe_bbox
        pad = settings.get("AutoOpenPadding", "")
        margin = self.ev.length(pad) if pad.strip() else max(xmax - xmin, ymax - ymin, zmax - zmin)
        W, D, H = xmax - xmin + 2 * margin, ymax - ymin + 2 * margin, zmax - zmin + 2 * margin
        box = em.geo.Box(W, D, H, position=(xmin - margin, ymin - margin, zmin - margin))
        box.set_material(self.air_material()).background()
        self.region_geo = box
        self.open_kind = "Open"
        info(f"Auto open: air box padded by {margin * 1e3:.4g} mm")

    def curved_mesh(self) -> dict:
        return {}

    def _conductor_tets(self) -> dict:
        c = getattr(self, "cond_tets", None)
        return {} if c is None else {"cond_tets": np.asarray(c, np.int32)}

    # ---- preparation ------------------------------------------------------------------------
    def prepare(self, m) -> None:
        import emerge as em
        import gmsh
        from . import bridge as B
        self.em = em
        self.m = m
        t = time.time()
        _install_log_sink()
        threads = solver_threads(self.setup)
        B.SOLVER_THREADS = threads
        gmsh.option.setNumber("General.NumThreads", 1)
        try:
            import numba
            numba.set_num_threads(min(threads, numba.config.NUMBA_NUM_THREADS))
        except Exception:  # noqa: BLE001
            pass
        os.environ["RAYON_NUM_THREADS"] = str(threads)
        info(f"Using {threads} core(s)")
        self.activate_physics(m)
        m.settings.higher_order_elements = False        # the static solvers use straight elements
        self.probe()
        self.set_contrast()
        self.build_model()
        self.step("Geometry", t)
        t = time.time()
        self.face_owner = self._face_owners()
        m.commit_geometry()
        self.check_overlaps()
        emit("progress", value=8, text="Mapping excitations to the solver model")
        self.samples = facematch.final_face_samples()
        self.initial_sizes()
        self.assign_mesh_ops()
        self.resolve_thin_curved()
        layers = self.thin_layers()
        m.mw.set_frequency(MESH_FREQUENCY)
        self.assign_static()
        self.set_solver()
        self.step("Excitation setup", t)
        t = time.time()
        emit("progress", value=10, text="Initial mesh")
        keep_global_max_size(m)
        try:
            m.generate_mesh()
        except Exception as e:  # noqa: BLE001
            self.raise_mesh_retry(e)
            raise
        if layers and self.limit_thin_layers(layers, m.mesh.n_tets):
            m._reset_mesh()
            keep_global_max_size(m)
            m.generate_mesh()
        remesh_degenerate(m)
        info(f"Initial mesh: {m.mesh.n_tets} tetrahedra")
        bad = mesh_defects(m)
        if bad:
            warn(f"The initial mesh has defects ({bad}); the first solve may fail")
        self.step("Initial meshing", t)

    def activate_physics(self, m) -> None:
        """EMerge's heat conduction module solves the potential."""
        m.set_physics(False, True)

    def set_contrast(self) -> None:
        """The coefficient of the equipotential bodies (and of the insulators in DC conduction)."""
        if self.dc:
            sig = self.largest_conductivity()
            if sig <= 0:
                raise RuntimeError("A DC conduction solution needs a conducting material (conductivity > 0) that is "
                                   "not PEC: no current can flow")
            self.k_conductor = COND_CONTRAST * sig
            self.k_insulator = INSULATOR_RATIO * sig
        else:
            self.k_conductor = COND_CONTRAST * self.largest_permittivity()
            self.k_insulator = 0.0

    def air_material(self):
        """The material of the Auto Open air box."""
        k_air = self.k_insulator if self.dc else 1.0
        return self.em.Material(er=1.0, cond_thermal=k_air, name="air")

    def initial_sizes(self) -> None:
        """Elements of the model objects (not of the region around them) at most 1/INITIAL_DIVISIONS of the model's
        largest extent: the static solve has no wavelength to size its first mesh by, and the passes start from
        a mesh that resolves the shapes."""
        xmin, ymin, zmin, xmax, ymax, zmax = self.probe_bbox
        h = max(xmax - xmin, ymax - ymin, zmax - zmin) / INITIAL_DIVISIONS
        if h <= 0:
            return
        for o in self.design.live_objects():
            g = self.geos.get(o.name)
            if g is None or getattr(g, "dim", 0) != 3 or o.history[0].kind == "CreateRegion":
                continue
            try:
                mat = self.project.material(o.material)
                if self.electrode(mat) or (self.dc and self.conductivity(mat) <= 0):
                    continue        # no field (no current) inside: its faces are sized by the regions around it
            except Exception:  # noqa: BLE001
                pass
            self.m.mesher.set_domain_size(g, h)

    def _volumes_and_faces(self, a):
        """The solids (GeoVolume) and the face selection of an assignment: an object that is a solid is its volume,
        a sheet object or a face its faces."""
        vols = []
        for o in a.objects:
            g = self.geos.get(o)
            if g is not None and getattr(g, "dim", 0) == 3:
                vols.append(g)
        rest = type(a)(a.name, a.kind, a.props, faces=a.faces,
                       objects=[o for o in a.objects if o not in {getattr(v, "name", None) for v in vols}])
        tags = []
        if rest.faces or rest.objects:
            _, tags = self.selection_for(rest)
        return vols, tags

    def assign_static(self) -> None:
        """EMerge boundary conditions of the Voltage and Charge excitations and the Ground boundaries."""
        import gmsh
        em, hc, ev = self.em, self.m.hc, self.ev
        self.terminals: list[dict] = []     # Voltage excitations: name, value, bcs
        self.charges: list[dict] = []       # Charge excitations: name, value, bcs, volume tags, face tags, measure
        self.grounds: list[str] = []
        for e in self.design.excitations:
            table = schema.excitation_table(self.design)
            if not e.enabled or e.kind not in table:
                if e.enabled and e.kind not in table:
                    warn(f"{e.name}: a {e.kind} has no meaning in a{'' if self.dc else 'n'} {self.kind_name} "
                         "solution; skipped")
                continue
            vols, tags = self._volumes_and_faces(e)
            if not vols and not tags:
                warn(f"{e.name}: empty selection, skipped")
                continue
            if e.kind == "Voltage":
                v = float(np.real(ev.value(e.props.get("Voltage", "1V") or "0")))
                bcs = [hc.bc.FixedTemperatureVolume(g, v) for g in vols]
                if tags:
                    bcs.append(hc.bc.FixedTemperatureBoundary(em.FaceSelection(tags), v))
                self.terminals.append({"name": e.name, "value": v, "bcs": bcs,
                                       "vol_tags": [int(t) for g in vols for t in g.tags]})
                info(f"Voltage '{e.name}': {v:.6g} V on {len(vols)} solid(s) and {len(tags)} face(s)")
            else:
                q = float(np.real(ev.value(e.props.get(self.source_prop, "0") or "0")))
                vtags = [int(t) for g in vols for t in g.tags]
                volume = sum(gmsh.model.occ.getMass(3, t) for t in vtags)
                area = sum(gmsh.model.occ.getMass(2, t) for t in tags)
                bcs = []
                if vtags:
                    bcs.append(("vol", hc.bc.HeatFluxVolume(em.DomainSelection(vtags), 0.0), volume))
                if tags:
                    bcs.append(("face", hc.bc.HeatFluxBoundary(em.FaceSelection(tags), 0.0), area))
                self.charges.append({"name": e.name, "value": q, "bcs": bcs, "vol_tags": vtags, "face_tags": tags,
                                     "volume": volume, "area": area})
                info(f"{e.kind} '{e.name}': {q:.6g} {'A' if self.dc else 'C'} over {volume * 1e9:.4g} mm^3 and "
                     f"{area * 1e6:.4g} mm^2")
        for b in self.design.boundaries:
            if not b.enabled:
                continue
            if b.kind not in schema.STATIC_BOUNDARIES:
                warn(f"{b.name}: a {b.kind} boundary has no meaning in a{'' if self.dc else 'n'} {self.kind_name} "
                     "solution; skipped")
                continue
            vols, tags = self._volumes_and_faces(b)
            for g in vols:
                hc.bc.FixedTemperatureVolume(g, 0.0)
            if tags:
                hc.bc.FixedTemperatureBoundary(em.FaceSelection(tags), 0.0)
            if vols or tags:
                self.grounds.append(b.name)
                info(f"Ground '{b.name}': 0 V on {len(vols)} solid(s) and {len(tags)} face(s)")
        if not self.terminals and not self.grounds:
            raise RuntimeError(f"A{'' if self.dc else 'n'} {self.kind_name} solution needs at least one Voltage "
                               "excitation or Ground boundary: "
                               "without a fixed potential the potential is not defined")

    def set_sources(self, volts: list[float], with_charges: bool) -> None:
        """Potentials of the Voltage excitations and the charges (on or off) of the next solve."""
        for t, v in zip(self.terminals, volts):
            for bc in t["bcs"]:
                bc.T = float(v)
        for c in self.charges:
            for kind, bc, meas in c["bcs"]:
                # charge density over e0 (the permittivities of the solve are relative); an excitation on solids
                # and on faces gives each part an equal share of its charge
                share = c["value"] / len(c["bcs"]) if with_charges else 0.0
                dens = share / (self.scale * meas) if meas > 0 else 0.0
                bc.qm = dens

    # ---- solve ------------------------------------------------------------------------------
    def solve_once(self) -> np.ndarray:
        """One solve on the current mesh with the sources as set: the coefficient vector of V."""
        from emerge._emerge.physics.heatconduction.heatconduction_data import HCData
        from . import bridge as B
        m = self.m
        hc = m.hc
        m.state.data.hc = HCData()          # no solution of an earlier mesh is kept
        data = hc.run_steady_state(nthreads=B.SOLVER_THREADS or None)
        fld = data.field[-1]
        self.basis = fld.basis
        self.k = np.real(np.asarray(fld._dcond_thermal)[0, 0, :]).copy()
        return np.real(np.asarray(fld.T)).copy()

    def new_mesh(self) -> None:
        """EMerge keeps the basis and the material assignment of the heat conduction module from the first mesh:
        after a refinement both are made again for the new mesh."""
        hc = self.m.hc
        hc.basis = None
        hc.mat_assy = None

    def solve_pass(self, step: int) -> dict:
        """All solves of one pass on the current mesh and their results."""
        m = self.m
        self.new_mesh()
        p = self.setup.props
        matrix = p.get("SolveMatrix", "True") == "True" and bool(self.terminals)
        n = len(self.terminals)
        units = []
        t0 = time.time()
        if matrix:
            for i in range(n):
                emit("progress", value=self._pv(step, 0.1 + 0.5 * i / max(n, 1)),
                     text=f"Pass {step}: solving with 1 V on '{self.terminals[i]['name']}'")
                self.set_sources([1.0 if j == i else 0.0 for j in range(n)], False)
                units.append(self.solve_once())
        volts = [t["value"] for t in self.terminals]
        if matrix and not self.charges:
            field = sum((v * u for v, u in zip(volts, units)), np.zeros_like(units[0]))
        else:
            emit("progress", value=self._pv(step, 0.6), text=f"Pass {step}: solving the excitations")
            self.set_sources(volts, True)
            field = self.solve_once()
        t_solve = time.time() - t0
        nodes, tets = np.asarray(m.mesh.nodes), np.asarray(m.mesh.tets)
        P, vol, lengths = tet_geometry(nodes, tets)
        cond = self.conductor_mask()
        self.cond_tets = np.where(cond)[0]
        gauss = np.einsum("qk,dkn->dqn", GAUSS4, P)
        pts = np.concatenate([gauss, P], axis=1)                # Gauss points, then the corners
        sols = units + [field]
        grads = [gradients(self.basis, s, pts) for s in sols]
        diel = self.active_mask(cond)
        E = energy_matrix([g[:, :, :4] for g in grads], self.k, vol, diel)
        # electrostatics: stored energy 1/2 integral of D.E; DC conduction: dissipated power integral of J.E
        res = {"tets": int(m.mesh.n_tets), "time": t_solve,
               "energy": (1.0 if self.dc else 0.5) * self.scale * float(E[-1, -1])}
        if matrix:
            C = self.scale * E[:n, :n]
            res["C"] = C
            res["Q"] = C @ np.asarray(volts) - self.induced(units, P)
        res["potentials"] = self.conductor_potentials(field, P)
        res["source_potentials"] = {c["name"]: self.source_means(c, [field], P)[0] for c in self.charges}
        errs = [flux_error(g[:, :, 4:], self.k, vol, tets, nodes.shape[1], diel) for g in grads]
        errs = [e / e.max() for e in errs if e.max() > 0]
        res["error"] = np.max(errs, axis=0) if errs else np.zeros(len(vol))
        res["lengths"] = lengths
        res["field"], res["units"] = field, units
        return res

    def _pv(self, step: int, frac: float) -> float:
        maxp = max(1, int(self.setup.props.get("MaximumPasses", "10") or 10))
        return 12 + 80 * (step - 1 + frac) / maxp

    @property
    def scale(self) -> float:
        """k of the solve times this is the material coefficient: e0 (relative permittivities) or 1 (S/m)."""
        return 1.0 if self.dc else EPS0

    @property
    def kind_name(self) -> str:
        return "DC conduction" if self.dc else "electrostatic"

    @property
    def source_prop(self) -> str:
        return "Current" if self.dc else "Charge"

    def active_mask(self, cond: np.ndarray) -> np.ndarray:
        """The tetrahedra with a field that counts: the dielectrics (electrostatics) or the conducting materials
        (DC conduction; the insulators carry no current)."""
        act = ~cond
        if self.dc:
            act &= self.k > 10 * self.k_insulator
        return act

    def conductor_mask(self) -> np.ndarray:
        """The tetrahedra of conductors (fixed potential or floating): no field inside."""
        m = self.m
        mask = np.zeros(m.mesh.n_tets, bool)
        mask[self.k >= 0.5 * self.k_conductor] = True
        for t in self.terminals:
            if t["vol_tags"]:
                mask[np.asarray(m.mesh.get_tetrahedra(t["vol_tags"]), int)] = True
        return mask

    def source_means(self, c: dict, sols: list, P: np.ndarray) -> list[float]:
        """The mean of each solution over the volume and faces of a Charge (Current) excitation, each part weighted
        by its share of the source."""
        m = self.m
        out = np.zeros(len(sols))
        parts = [(kind, meas) for kind, _bc, meas in c["bcs"] if meas > 0]
        for kind, meas in parts:
            if kind == "vol":
                ids = np.asarray(m.mesh.get_tetrahedra(c["vol_tags"]), int)
                pts = np.einsum("qk,dkn->dqn", GAUSS4, P[:, :, ids])
                _, vol, _ = tet_geometry(np.asarray(m.mesh.nodes), np.asarray(m.mesh.tets)[:, ids])
                for i, u in enumerate(sols):
                    out[i] += float((values_in(self.basis, u, pts, ids).mean(1) * vol).sum()) / meas / len(parts)
            else:
                tri_ids = np.asarray(m.mesh.get_triangles(c["face_tags"]), int)
                tris = np.asarray(m.mesh.tris)[:, tri_ids]
                X = np.asarray(m.mesh.nodes)[:, tris]                       # (3, 3, M)
                area = 0.5 * np.linalg.norm(np.cross(X[:, 1] - X[:, 0], X[:, 2] - X[:, 0], axis=0), axis=0)
                mid = np.stack([(X[:, 0] + X[:, 1]) / 2, (X[:, 1] + X[:, 2]) / 2, (X[:, 0] + X[:, 2]) / 2], 1)
                xs, ys, zs = (mid[i].T.ravel() for i in range(3))
                t2t = np.asarray(m.mesh.tri_to_tet)[:, tri_ids]
                owner = np.where(t2t[0] >= 0, t2t[0], t2t[1])           # a tetrahedron on either side of the face
                mapping = np.repeat(owner.astype(np.int64), 3)
                for i, u in enumerate(sols):
                    v = np.real(np.asarray(self.basis.interpolate(u, xs, ys, zs, mapping, usenan=False)))
                    out[i] += float((v.reshape(-1, 3).mean(1) * area).sum()) / meas / len(parts)
        return out.tolist()

    def induced(self, units: list, P: np.ndarray) -> np.ndarray:
        """The charge (current) the Charge (Current) excitations induce on each grounded terminal (Green's
        reciprocity): minus the integral of the source density times the unit potential of the terminal."""
        out = np.zeros(len(units))
        for c in self.charges:
            out += c["value"] * np.asarray(self.source_means(c, units, P))
        return out

    def conductor_potentials(self, field: np.ndarray, P: np.ndarray) -> dict:
        """Mean potential of every conductor object of the field solution (floating ones included)."""
        out = {}
        m = self.m
        for o in self.design.live_objects():
            g = self.geos.get(o.name)
            if g is None or getattr(g, "dim", 0) != 3 or not o.model:
                continue
            try:
                if not self.electrode(self.project.material(o.material)):
                    continue
                ids = np.asarray(m.mesh.get_tetrahedra(list(g.tags)), int)
            except Exception:  # noqa: BLE001
                continue
            if not len(ids):
                continue
            out[o.name] = float(values_in(self.basis, field, P[:, :, ids], ids).mean())
        return out

    def _solve(self) -> None:
        p = self.setup.props
        maxp = max(1, int(p.get("MaximumPasses", "10") or 10))
        minp = max(1, int(p.get("MinimumPasses", "2") or 2))
        min_conv = max(1, int(p.get("MinimumConvergedPasses", "1") or 1))
        tol = float(p.get("PercentError", "1") or 1) / 100.0
        pct = float(p.get("PercentRefinement", "30") or 30)
        max_tets = int(float(p.get("MaximumRefinement", "1000000") or 1e6))
        growth = float(p.get("GrowthRate", "1.6") or 1.6)
        names = [t["name"] for t in self.terminals]
        _amr(self.m).reset()
        passes: list[dict] = []
        prev = None
        passed = 0
        converged = False
        stop = None
        res = None
        for step in range(1, maxp + 1):
            t = time.time()
            res = self.solve_pass(step)
            row = {"pass": step, "tets": res["tets"], "energy": res["energy"], "time": time.time() - t}
            if prev is not None:
                row["delta_tets"] = 100.0 * (res["tets"] / prev["tets"] - 1)
                dW = abs(res["energy"] - prev["energy"]) / max(abs(res["energy"]), 1e-300)
                dC = 0.0
                if "C" in res and "C" in prev:
                    d = np.sqrt(np.abs(np.outer(np.diag(res["C"]), np.diag(res["C"])))) + 1e-300
                    dC = float(np.max(np.abs(res["C"] - prev["C"]) / d))
                    row["delta_c"] = dC
                row["delta_energy"] = dW
                row["delta_s"] = max(dW, dC)
                row["passed"] = row["delta_s"] <= tol
                passed = passed + 1 if row["passed"] else 0
            if "C" in res:
                row["C"] = res["C"].tolist()
                row["Q"] = np.asarray(res["Q"]).tolist()
            row["potentials"] = res.get("potentials", {})
            row["source_potentials"] = res.get("source_potentials", {})
            passes.append(row)
            msg = f"Pass {step}: {res['tets']} tetrahedra, energy {res['energy']:.6g} J"
            if "delta_s" in row:
                msg += f", change {100 * row['delta_s']:.3g} %"
            info(msg)
            self.store.write_json("convergence.json", self._convergence(passes, False, tol, names))
            emit("pass", **{k: v for k, v in row.items() if k not in ("C", "Q", "potentials", "source_potentials")})
            prev = res
            if passed >= min_conv and step >= max(2, minp):
                converged = True
                stop = "converged"
                info(f"Pass {step}: converged (change {100 * row['delta_s']:.3g} % <= {100 * tol:.3g} %)")
                break
            if step == maxp:
                stop = "max_passes"
                break
            if res["tets"] >= max_tets:
                warn(f"Maximum number of tetrahedra reached ({res['tets']} >= {max_tets})")
                stop = "tetrahedra_limit"
                break
            emit("progress", value=self._pv(step, 0.9), text=f"Pass {step}: refining the mesh")
            grow = None
            snap = (np.asarray(self.m.mesh.nodes), np.asarray(self.m.mesh.tets), self.m.mesh.n_tets)
            if not str(p.get("RefinementMethod", AURA)).startswith("Remesh"):
                grow = _refine_aura(self.m, res["error"], pct, step)
                if grow is not None and mesh_defects(self.m):
                    warn(f"Pass {step}: the locally refined mesh is not usable; re-meshing the model instead")
                    self.m._aura_mesh = None
                    grow = None
            if grow is None:
                _refine_stable(self.m, res["error"], res["lengths"], pct, growth, step, snap)
        conv = self._convergence(passes, converged, tol, names)
        if stop:
            conv["stop_reason"] = stop
        if not converged:
            warn(f"Not converged after {len(passes)} passes (target {100 * tol:.3g} %)")
        self.store.write_json("convergence.json", conv)
        self.save_static(res, names)
        self.save_mesh()
        if p.get("SaveFields", "True") == "True":
            self.save_static_fields(res, names)
        self.store.write_json("status.json", {"state": "done", "finished": time.time(),
                                              "elapsed": time.time() - self.t0, **getattr(self, "keys", {})})
        _mark_compiled()
        emit("progress", value=100, text="Solution complete")
        emit("done", elapsed=time.time() - self.t0)
        hard_exit()

    def _convergence(self, passes, converged, tol, names) -> dict:
        return {"passes": passes, "converged": converged, "max_delta_s": tol, "quantity": "Delta Energy",
                "static": True, "frequencies": [], "terminals": names, "running": not converged}

    # ---- results ----------------------------------------------------------------------------
    def save_static(self, res: dict, names: list[str]) -> None:
        """static.json: the capacitance matrix, the charges and potentials of the terminals, the energy."""
        out = {"terminals": names, "voltages": [t["value"] for t in self.terminals],
               "grounds": self.grounds, "conductor_potentials": res.get("potentials", {})}
        if self.dc:
            out.update({"kind": "DC Conduction", "power": res["energy"],
                        "currents_assigned": {c["name"]: c["value"] for c in self.charges},
                        "source_potentials": res.get("source_potentials", {})})
            if "C" in res:
                G = np.asarray(res["C"])
                out["conductance"] = G.tolist()
                out["currents"] = np.asarray(res["Q"]).tolist()
                out.update(resistance_matrix(G, bool(self.grounds), names))
            self.store.write_json("static.json", out)
            if "C" in res:
                info("Conductance matrix (S): " + "; ".join(
                    f"{a}: " + ", ".join(f"{x:.6g}" for x in row) for a, row in zip(names, G)))
                if "resistance" in out:
                    info("Resistance matrix (Ohm): " + "; ".join(
                        f"{a}: " + ", ".join(f"{x:.6g}" for x in row)
                        for a, row in zip(out["resistance_terminals"], out["resistance"])))
            info(f"Dissipated power {res['energy']:.6g} W")
            return
        out.update({"kind": "Electrostatic", "energy": res["energy"],
                    "charges_assigned": {c["name"]: c["value"] for c in self.charges},
                    "source_potentials": res.get("source_potentials", {})})
        if "C" in res:
            out["capacitance"] = np.asarray(res["C"]).tolist()
            out["charges"] = np.asarray(res["Q"]).tolist()
        self.store.write_json("static.json", out)
        if "C" in res:
            info("Capacitance matrix (pF): " + "; ".join(
                f"{a}: " + ", ".join(f"{1e12 * x:.6g}" for x in row) for a, row in zip(names, res["C"])))
        info(f"Stored energy {res['energy']:.6g} J")

    def save_static_fields(self, res: dict, names: list[str]) -> None:
        """Potential, E and D of the field solution (excitation 1) and of each unit solution (excitation 2, 3 ...,
        1 V on one Voltage excitation) as solution 'LastAdaptive', at the corners (and edge midpoints) of every
        tetrahedron, in the layout of the high-frequency fields (lazy_fields.field_layout)."""
        m = self.m
        nodes, tets = np.asarray(m.mesh.nodes), np.asarray(m.mesh.tets)
        nt = tets.shape[1]
        sols = [res["field"]] + list(res.get("units") or [])
        quad = nt * len(sols) <= 600_000
        P = nodes[:, tets]
        if quad:
            P = np.concatenate([P, np.stack([(P[:, i] + P[:, j]) / 2 for i, j in TET10_EDGES], axis=1)], axis=1)
        npt = P.shape[1]
        cond = self.conductor_mask()
        eps = (self.scale * self.k * self.active_mask(cond))[:, None, None]
        flux = "J" if self.dc else "D"
        out = {"tet4" if npt == 4 else "tet10": np.array([1]), "layout": field_layout(npt), "freq_0": np.array([0.0])}
        for k, s in enumerate(sols):
            g = gradients(self.basis, s, P)                        # (3, N, npt)
            v = values(self.basis, s, P)                           # (N, npt)
            Ev = -np.transpose(g, (1, 2, 0))                       # (N, npt, 3)
            Ev[cond] = 0.0
            Dv = Ev * eps
            num = k + 1
            out[f"E_0_{num}"] = Ev.reshape(-1, 3).astype(np.complex64)
            out[f"{flux}_0_{num}"] = Dv.reshape(-1, 3).astype(np.complex64)
            out[f"V_0_{num}"] = v.reshape(-1).astype(np.float32)
        self.store.save_npz("fields_LastAdaptive.npz", **out)
        (self.store.folder / "solution_LastAdaptive.npz").unlink(missing_ok=True)
        rows = [{"number": 1, "name": "Excitations", "label": "Excitations as set", "kind": "Static"}]
        rows += [{"number": k + 2, "name": n, "label": f"1 V on {n}", "kind": "Static"}
                 for k, n in enumerate(names) if res.get("units")]
        self.store.write_json("field_sources.json", rows)
        info(f"Fields saved (potential, E and {flux})")


def resistance_matrix(G: np.ndarray, grounded: bool, names: list[str]) -> dict:
    """The resistance matrix of the terminals: the inverse of the conductance matrix when a Ground is the reference,
    else (G singular: the currents add up to zero) referred to the first terminal (its row and column removed)."""
    n = len(names)
    if n == 0:
        return {}
    if grounded:
        idx = list(range(n))
    elif n >= 2:
        idx = list(range(1, n))
    else:
        return {}
    try:
        R = np.linalg.inv(G[np.ix_(idx, idx)])
    except np.linalg.LinAlgError:
        return {}
    out = {"resistance": R.tolist(), "resistance_terminals": [names[i] for i in idx],
           "resistance_reference": "Ground" if grounded else names[0]}
    return out


def values_in(basis, T: np.ndarray, pts: np.ndarray, ids: np.ndarray) -> np.ndarray:
    """T (len(ids), K) at K points per tetrahedron of the tetrahedra ids, pts (3, K, len(ids))."""
    k = pts.shape[1]
    mapping = np.repeat(np.asarray(ids, np.int64), k)
    xs, ys, zs = (pts[i].T.ravel() for i in range(3))
    return np.real(np.asarray(basis.interpolate(T, xs, ys, zs, mapping, usenan=False))).reshape(len(ids), k)
