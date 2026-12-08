"""Line impedance of a TEM or quasi-TEM wave port from the cross-section (#723).

The port mode is solved on the triangles that the 3D mesh leaves on the port face. Its propagation constant is
right on a coarse face, but its impedance converges slowly: near the edges of a strip the field is singular,
and the adaptive refinement watches the S-parameters, which are normalized to the port mode and hardly see Zo.
A 100 ohm microstrip came out at 85-88 ohm.

Here the same cross-section is solved as a 2D electrostatic problem: the potential between the signal conductor
(1 V) and all other conductors (0 V) on the port triangles, refined adaptively (conforming longest-edge
bisection where the recovered field error is largest) until the capacitance per length has converged, once
with the materials of the port face and once in vacuum. That gives the quasi-static line impedance and
effective permittivity

    Zo = 1 / (c0 sqrt(C Cvac)),   eps_eff0 = C / Cvac.

The full-wave port solve keeps its propagation constant. In frequency the impedance follows the port mode's own
impedance (its definition: Zpv, Zpi or Zvi) relative to the same mode near DC on the same mesh (a second modal
analysis at f / 20): the coarse face makes it too low by about the same factor at every frequency. Without that
analysis it follows the power-voltage impedance of a quasi-TEM line,

    Zo(f) = Zo sqrt(eps_eff0 / eps_eff(f)) (eps_eff(f) - 1) / (eps_eff0 - 1)

(1 for a uniformly filled line: coax, stripline). The 3D mesh and the S-parameters are not touched;
the impedance enters the port impedance, its reports and the renormalization.
"""
from __future__ import annotations

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spl

EPS0 = 8.8541878128e-12
C0 = 299792458.0
TOL = 5e-4          # relative change of Zo between refinements at which the extrapolated value is taken
MAX_TRIS = 60000    # refinement stops here (extrapolated from the last steps)
THETA = 0.5         # Doerfler marking: the triangles that carry this share of the estimated error are refined
LOW = 20.0          # the modal analysis of the port mesh near DC is at f / LOW


def _grads(xy: np.ndarray, T: np.ndarray):
    x, y = xy
    i, j, k = T
    b = np.array([y[j] - y[k], y[k] - y[i], y[i] - y[j]])
    c = np.array([x[k] - x[j], x[i] - x[k], x[j] - x[i]])
    a2 = b[0] * c[1] - b[1] * c[0]
    return b / a2, c / a2, np.abs(a2) / 2


def _solve(xy, T, er, fixed, val):
    """Potential with the conductor nodes fixed, and the energy 2 W / V^2 = C (F/m)."""
    n = xy.shape[1]
    bx, cy, A = _grads(xy, T)
    rows, cols, vals = [], [], []
    for p in range(3):
        for q in range(3):
            rows.append(T[p])
            cols.append(T[q])
            vals.append(er * A * (bx[p] * bx[q] + cy[p] * cy[q]))
    K = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(n, n))
    used = np.zeros(n, bool)
    used[T.ravel()] = True
    phi = np.where(fixed, val, 0.0)
    free = used & ~fixed
    if np.any(free):
        phi[free] = spl.spsolve(K[free][:, free].tocsc(), -(K[free][:, fixed] @ phi[fixed]))
    return phi, float(phi @ (K @ phi)) * EPS0, (bx, cy, A)


def _indicator(T, er, phi, g, n):
    """Zienkiewicz-Zhu estimate of the field error per triangle (energy norm, squared)."""
    bx, cy, A = g
    gx, gy = (bx * phi[T]).sum(0), (cy * phi[T]).sum(0)
    w, sx, sy = np.zeros(n), np.zeros(n), np.zeros(n)
    for p in range(3):
        np.add.at(w, T[p], A)
        np.add.at(sx, T[p], A * gx)
        np.add.at(sy, T[p], A * gy)
    w[w == 0] = 1.0
    ex, ey = (sx / w)[T].mean(0) - gx, (sy / w)[T].mean(0) - gy
    return er * A * (ex * ex + ey * ey)


class _Mesh:
    """Triangles with conforming longest-edge bisection (Rivara); conductor edges stay conductor edges. The new
    node of a curved conductor edge (curve: edge key -> curve) goes onto that curve: project(2D point, curve)."""

    def __init__(self, xy, T, er, cond: dict, project=None, curve: dict | None = None):
        self.x = [float(v) for v in xy[0]]
        self.y = [float(v) for v in xy[1]]
        self.T = [tuple(int(v) for v in t) for t in T.T]
        self.er = list(er)
        self.alive = [True] * len(self.T)
        self.cond = dict(cond)            # (a, b) sorted -> conductor index
        self.curve = dict(curve or {})    # (a, b) sorted -> curve of a curved conductor edge
        self.project = project
        self.e2t: dict = {}
        self.lng = []                     # per triangle: its nodes ordered with the longest edge first
        for t, tri in enumerate(self.T):
            self._link(t, tri)

    def _link(self, t, tri):
        a, b, c = tri
        e2t = self.e2t
        for p, q in ((a, b), (b, c), (c, a)):
            key = (p, q) if p < q else (q, p)
            s = e2t.get(key)
            if s is None:
                e2t[key] = {t}
            else:
                s.add(t)
        x, y = self.x, self.y
        lab = (x[a] - x[b]) ** 2 + (y[a] - y[b]) ** 2
        lbc = (x[b] - x[c]) ** 2 + (y[b] - y[c]) ** 2
        lca = (x[c] - x[a]) ** 2 + (y[c] - y[a]) ** 2
        if lab >= lbc and lab >= lca:
            o = (a, b, c)
        elif lbc >= lca:
            o = (b, c, a)
        else:
            o = (c, a, b)
        if t == len(self.lng):
            self.lng.append(o)
        else:
            self.lng[t] = o

    def _halve(self, t, key, m):
        a, b, c = self.T[t]
        for p, q, r in ((a, b, c), (b, c, a), (c, a, b)):
            if (p, q) == key or (q, p) == key:
                break
        self.alive[t] = False
        for u, v in ((a, b), (b, c), (c, a)):
            self.e2t[(u, v) if u < v else (v, u)].discard(t)
        for tri in ((p, m, r), (m, q, r)):
            self.T.append(tri)
            self.er.append(self.er[t])
            self.alive.append(True)
            self._link(len(self.T) - 1, tri)

    def split(self, t, depth=0):
        if not self.alive[t] or depth > 60:
            return
        a, b, c = self.lng[t]
        key = (a, b) if a < b else (b, a)
        # the neighbour across the longest edge is bisected on that same edge: first make it its longest one
        for _ in range(60):
            others = [o for o in self.e2t.get(key, ()) if o != t and self.alive[o]]
            if not others:
                break
            o = others[0]
            oa, ob, _ = self.lng[o]
            if ((oa, ob) if oa < ob else (ob, oa)) == key:
                break
            self.split(o, depth + 1)
        m = len(self.x)
        mid = ((self.x[a] + self.x[b]) / 2, (self.y[a] + self.y[b]) / 2)
        if key in self.cond:
            k = self.cond[key]
            self.cond[(min(a, m), max(a, m))] = k
            self.cond[(min(b, m), max(b, m))] = k
            c = self.curve.get(key)
            if c is not None:
                if self.project is not None:
                    mid = tuple(float(v) for v in self.project(np.array(mid), c))
                self.curve[(min(a, m), max(a, m))] = c
                self.curve[(min(b, m), max(b, m))] = c
        self.x.append(mid[0])
        self.y.append(mid[1])
        for o in [q for q in self.e2t.get(key, ()) if self.alive[q]]:
            self._halve(o, key, m)

    def arrays(self):
        keep = [i for i in range(len(self.T)) if self.alive[i]]
        return (np.array([self.x, self.y]), np.array([self.T[i] for i in keep]).T,
                np.array([self.er[i] for i in keep]))


def _extrapolate(h: list) -> float:
    """Converged value from the last three refinements (geometric convergence, Aitken)."""
    z0, z1, z2 = h[-3], h[-2], h[-1]
    d1, d2 = z1 - z0, z2 - z1
    if d1 == 0 or d2 == 0 or d2 / d1 <= 0 or d2 / d1 >= 0.9:
        return z2
    r = d2 / d1
    return z2 + d2 * r / (1 - r)


def line_impedance(xy: np.ndarray, tris: np.ndarray, er: np.ndarray, cond_edges: np.ndarray, conductor: np.ndarray,
                   signal: int, project=None, curves=None, max_tris: int = MAX_TRIS, tol: float = TOL) -> dict:
    """Quasi-static line impedance of a cross-section.

    xy: 2 x N node coordinates in the plane of the port; tris: 3 x M triangles (the field region, without the
    inside of conductors); er: relative permittivity per triangle (real part); cond_edges: 2 x K node pairs on
    conductors with conductor[k] the conductor index of edge k; signal: the index of the signal conductor (1 V,
    all others 0 V). curves: per conductor edge the curve it lies on when that is curved (else None), with
    project(2D point, curve) -> the point on the curve. Returns {"zo", "eeff", "triangles", "history"}."""
    cond, curve = {}, {}
    curves = curves if curves is not None else [None] * np.shape(cond_edges)[1]
    for (a, b), k, c in zip(np.asarray(cond_edges, int).T, np.asarray(conductor, int), curves):
        cond[(min(a, b), max(a, b))] = int(k)
        if c is not None:
            curve[(min(a, b), max(a, b))] = c
    mesh = _Mesh(np.asarray(xy, float), np.asarray(tris, int), np.real(np.asarray(er, complex)), cond, project,
                 curve)
    hist, ee = [], []
    while True:
        P, T, E = mesh.arrays()
        n = P.shape[1]
        fixed, val = np.zeros(n, bool), np.zeros(n)
        for (a, b), k in mesh.cond.items():
            fixed[a] = fixed[b] = True
            if k == signal:
                val[a] = val[b] = 1.0
        phi, C, g = _solve(P, T, E, fixed, val)
        phiv, Cv, gv = _solve(P, T, np.ones_like(E), fixed, val)
        if not (C > 0 and Cv > 0):
            raise ValueError("the cross-section has no capacitance between the conductors")
        hist.append(1.0 / (C0 * np.sqrt(C * Cv)))
        ee.append(C / Cv)
        # converged: two changes in a row below tol (curved conductors move with the refinement, so one small
        # change can be a coincidence: a coax stopped 2.5 % low)
        if len(hist) >= 4 and all(abs(hist[-i] - hist[-i - 1]) < tol * hist[-1] for i in (1, 2)):
            break
        if T.shape[1] >= max_tris:
            break
        eta = _indicator(T, E, phi, g, n) / C + _indicator(T, np.ones_like(E), phiv, gv, n) / Cv
        order = np.argsort(-eta)
        cum = np.cumsum(eta[order])
        marked = order[:int(np.searchsorted(cum, THETA * cum[-1])) + 1]
        # the triangle numbers of arrays() are those of the living triangles
        alive = [i for i in range(len(mesh.T)) if mesh.alive[i]]
        for t in marked:
            mesh.split(alive[int(t)])
    z = _extrapolate(hist) if len(hist) >= 3 else hist[-1]
    return {"zo": float(z), "eeff": float(_extrapolate(ee) if len(ee) >= 3 else ee[-1]),
            "triangles": int(T.shape[1]), "history": [float(v) for v in hist]}


def dispersion(eeff0: float, eeff: complex) -> float:
    """Zo(f) / Zo(0) of a quasi-TEM line in the power-voltage definition, from its effective permittivity at
    f and at DC; 1 for a uniformly filled line."""
    e = float(np.real(eeff))
    if not np.isfinite(e) or eeff0 <= 1.0 + 1e-6 or abs(e - eeff0) < 1e-9 * eeff0 or e <= 1.0:
        return 1.0
    return float(np.sqrt(eeff0 / e) * (e - 1.0) / (eeff0 - 1.0))


# ---- the wave ports of EMerge ---------------------------------------------------------------------------------
def _islands(edges: np.ndarray) -> np.ndarray:
    """Conductor index of every edge (2 x K node pairs): edges that share nodes are one conductor."""
    parent: dict = {}

    def find(a):
        parent.setdefault(a, a)
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    for a, b in edges.T:
        ra, rb = find(int(a)), find(int(b))
        if ra != rb:
            parent[ra] = rb
    return np.array([find(int(a)) for a in edges[0]], int)


def cross_section(sim, port, freq: float) -> dict | None:
    """The cross-section of an EMerge wave port for line_impedance: nodes in the plane of the port, the field
    triangles, their permittivity, the conductor edges with their conductor and the signal conductor; None when
    it is no two-conductor TEM port (not exactly two conductors, magnetic materials)."""
    mesh = sim.mesh
    er, ur, cond, _ = sim._tri_materials(freq)
    itri = np.asarray(mesh.get_triangles(port.tags))
    field = np.asarray(sim._port_field_triangles(itri, cond))
    if np.any(np.abs(ur[0, 0, field] - 1.0) > 1e-3):          # magnetic: Zo also needs the inductance
        return None
    pec = set()
    for b in sim.bc.get_conductors():
        pec |= set(mesh.tri_to_edge[:, mesh.get_triangles(b.tags)].ravel().tolist())
    limit = min(sim._settings.mw_3d_peclim, sim._settings.mw_3d_surfimplim)
    for t in itri:
        if abs(cond[t]) > limit:
            pec |= set(mesh.tri_to_edge[:, t].ravel().tolist())
    port_edges = set(mesh.tri_to_edge[:, field].ravel().tolist())
    eids = np.array(sorted(pec & port_edges), int)
    if len(eids) < 2:
        return None
    edges = mesh.edges[:, eids]
    island = _islands(edges)
    if len(set(island.tolist())) != 2:      # more conductors: the mode is not "signal against all others"
        return None
    tris = mesh.tris[:, field]
    used = np.unique(np.concatenate([tris.ravel(), edges.ravel()]))
    P = mesh.nodes[:, used]
    origin = P.mean(axis=1, keepdims=True)
    u, _, _ = np.linalg.svd(P - origin, full_matrices=False)
    axes = u[:, :2].T                                    # 2 x 3
    remap = -np.ones(mesh.nodes.shape[1], int)
    remap[used] = np.arange(len(used))
    # the signal conductor: at the start of the voltage line, else the positive island of EMerge
    lines = getattr(port, "voltage_integration_line", None) or []
    if lines:
        start = np.asarray(lines[0].cmid, float)[:, 0]
    else:
        g1, _, _ = sim._port_islands(port, cond)
        if not g1:
            return None
        start = mesh.nodes[:, int(g1[0])]
    d = np.linalg.norm(mesh.nodes[:, edges.ravel()] - start[:, None], axis=0).reshape(2, -1).min(axis=0)
    signal = int(island[int(np.argmin(d))])
    # curved conductor edges: new nodes go onto the curve (gmsh), so that a coax converges to its circles
    curve_of = {}
    for tag, el in getattr(mesh, "etag_to_edge", {}).items():
        for e in el:
            curve_of[int(e)] = int(tag)
    return {"xy": axes @ (P - origin), "tris": remap[tris], "er": np.real(er[0, 0, field]),
            "edges": remap[edges], "island": island, "signal": signal, "origin": origin[:, 0], "axes": axes,
            "curves": [curve_of.get(int(e)) for e in eids], "mesh_nodes": P}


def _projector(xs: dict):
    """(project, curves): puts the new node of a curved conductor edge onto its gmsh curve; (None, None) when
    all conductor edges are straight or gmsh has no model."""
    try:
        import gmsh
        kinds = {c: gmsh.model.getType(1, c) for c in set(xs["curves"]) if c is not None}
    except Exception:  # noqa: BLE001
        return None, None
    curved = {c for c, k in kinds.items() if k != "Line"}
    if not curved:
        return None, None
    # mesh coordinates are gmsh coordinates times a scale (EMerge's model units)
    scale = 1.0
    try:
        c0 = next(iter(curved))
        bb = np.array(gmsh.model.getBoundingBox(1, c0), float)
        on = [k for k, c in enumerate(xs["curves"]) if c == c0]
        pts = xs["mesh_nodes"][:, np.unique(xs["edges"][:, on].ravel())]
        ext_g, ext_m = float(np.max(bb[3:] - bb[:3])), float(np.max(np.ptp(pts, axis=1)))
        if ext_g > 0 and ext_m > 0:
            scale = ext_m / ext_g
    except Exception:  # noqa: BLE001
        pass
    origin, axes = xs["origin"], xs["axes"]

    def project(mid, c):
        try:
            q, _ = gmsh.model.getClosestPoint(1, int(c), list((origin + axes.T @ mid) / scale))
            return axes @ (np.asarray(q, float) * scale - origin)
        except Exception:  # noqa: BLE001
            return mid
    return project, [c if c in curved else None for c in xs["curves"]]


def _geometry_key(sim, port) -> tuple:
    """The port face as meshed now: tuning morphs the mesh in place, and the port modes are solved again."""
    mesh = sim.mesh
    itri = np.asarray(mesh.get_triangles(port.tags))
    nodes = np.unique(np.asarray(mesh.tris)[:, itri])
    return id(mesh), len(itri), hash(np.round(np.asarray(mesh.nodes)[:, nodes], 12).tobytes())


def _cached(port, name: str, key: tuple):
    return (getattr(port, name, None) or {}).get(key, _MISSING)


def _store(port, name: str, key: tuple, value) -> None:
    cache = getattr(port, name, None)
    if cache is None:
        cache = {}
        setattr(port, name, cache)
    if len(cache) >= 16:                     # tuning states: keep the last ones
        cache.pop(next(iter(cache)))
    cache[key] = value


_MISSING = object()


def static_line(sim, port, freq: float) -> dict | None:
    """line_impedance of an EMerge wave port, once per run: the adaptive passes refine the mesh but keep the
    geometry of the port face; tuning moves the nodes (tuning.set_nodes marks the mesh)."""
    key = (tuple(int(t) for t in port.tags), getattr(sim.mesh, "_hzn_morph", None))
    hit = _cached(port, "_hzn_static_line", key)
    if hit is not _MISSING:
        return hit
    out = None
    try:
        xs = cross_section(sim, port, freq)
        if xs is not None:
            project, curves = _projector(xs)
            r = line_impedance(xs["xy"], xs["tris"], xs["er"], xs["edges"], xs["island"], xs["signal"],
                               project=project, curves=curves)
            out = dict(r, conductors=len(set(xs["island"].tolist())))
    except Exception as ex:  # noqa: BLE001
        from loguru import logger
        logger.warning(f"Port {getattr(port, 'port_number', '?')}: line impedance from the cross-section not "
                       f"available ({ex})")
    _store(port, "_hzn_static_line", key, out)
    return out


_BUSY: set = set()


def _fem_dc(sim, port, plain, args, kwargs, k0: float) -> float | None:
    """The impedance of the port mode on the 3D mesh near DC: a second modal analysis at k0 / LOW (same port,
    same mesh, same impedance definition), cached per port mesh. The port is left as it was."""
    key = _geometry_key(sim, port)
    hit = _cached(port, "_hzn_fem_dc", key)
    if hit is not _MISSING:
        return hit
    from loguru import logger
    saved = {n: (dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v)
             for n, v in port.__dict__.items()}
    freq = float(k0) * C0 / (2 * np.pi)
    out = None
    logger.disable("emerge")
    _BUSY.add(id(port))
    try:
        plain(sim, port, *args, **dict(kwargs, freq=freq / LOW))
        kl = next((k for k in port.available_modes if abs(k - k0 / LOW) < 1e-9 * k0), None)
        modes = port.available_modes.get(kl) if kl is not None else None
        if modes and getattr(modes[0], "modetype", None) == "TEM" and modes[0].Z0 is not None:
            z = float(abs(modes[0].Z0))
            if np.isfinite(z) and z > 0:
                out = z
    except Exception as ex:  # noqa: BLE001
        logger.debug(f"Port {getattr(port, 'port_number', '?')}: low-frequency mode not solved ({ex})")
    finally:
        _BUSY.discard(id(port))
        logger.enable("emerge")
        port.__dict__.clear()
        port.__dict__.update(saved)
    _store(port, "_hzn_fem_dc", key, out)
    return out


def correct_modes(sim, port, plain=None, args=(), kwargs=None) -> None:
    """Replaces the impedance of the single TEM mode of a wave port (every solved frequency) with the one of
    its cross-section, times the change of the port mode's own impedance (in the port's definition: Zpv, Zpi
    or Zvi) from DC to the frequency on the same mesh (_fem_dc). The coarse face makes the port mode's
    impedance too low by about the same factor at every frequency, so the ratio is right where its value is
    not. Without _fem_dc the quasi-TEM dispersion of the solved propagation constant is used."""
    nmodes = len(getattr(port, "port_modes", None) or [1])
    if nmodes != 1:
        return
    for k0, modes in list(getattr(port, "available_modes", {}).items()):
        if not modes:
            continue
        md = modes[0]
        if getattr(md, "_hzn_zo", False) or getattr(md, "modetype", None) != "TEM" or md.Z0 is None:
            continue
        freq = float(k0) * C0 / (2 * np.pi)
        st = static_line(sim, port, freq)
        if st is None:
            return
        fem = md.Z0
        eeff = float(np.real(complex(md.beta / k0) ** 2)) if k0 else st["eeff"]
        dc = _fem_dc(sim, port, plain, args, kwargs or {}, k0) if plain is not None and k0 else None
        if dc and 1 / 3 < float(abs(fem)) / dc < 3:
            md.Z0 = st["zo"] * float(abs(fem)) / dc
        else:
            md.Z0 = st["zo"] * dispersion(st["eeff"], eeff)
        md._hzn_zo = True
        if not getattr(port, "_hzn_zo_told", False):
            port._hzn_zo_told = True
            try:
                from .bridge import info
                info(f"Wave port {port.port_number}: line impedance {st['zo']:.4g} ohm from its cross-section "
                     f"(2D field solution, {st['triangles']} triangles, eps_eff {st['eeff']:.4g} at DC); the port "
                     f"mode on the 3D mesh gives {abs(fem):.4g} ohm")
            except Exception:  # noqa: BLE001
                pass


def apply() -> None:
    """Wraps EMerge's modal analysis: TEM wave ports get the impedance of their cross-section."""
    import emerge._emerge.physics.microwave.microwave_3d as MW
    plain = MW.Microwave3D.modal_analysis
    if getattr(plain, "_hzn_static", False):
        return

    def modal_analysis(self, port, *a, **k):
        out = plain(self, port, *a, **k)
        if id(port) in _BUSY:            # the low-frequency analysis of _fem_eeff_dc
            return out
        try:
            correct_modes(self, port, plain, a, k)
        except Exception as ex:  # noqa: BLE001
            from loguru import logger
            logger.warning(f"Port impedance from the cross-section skipped ({ex})")
        return out
    modal_analysis._hzn_static = True
    MW.Microwave3D.modal_analysis = modal_analysis
