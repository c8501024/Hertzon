"""Conductor loss of thin metal sheets along their free edges.

Traces, patches and ground planes are sheets without thickness. Towards a free edge of such a sheet the current
density grows like 1/sqrt(distance), and its square, the loss, would grow without limit. In real metal the thickness
ends the growth close to the edge. In the finite elements the tetrahedra along the edge end it, and they get the
current right but not the loss: the row of triangles along the edge of 35 um copper dissipated up to three times as
much as the real edge, more on a coarse mesh and still too much on a fine one.

The surface impedance of the triangles along a free edge is therefore scaled by a factor s, so that the row
dissipates what the real edge dissipates for the same current. Both sides as the loss relative to that of the same
current spread evenly over the row:

    s G(s) = kappa        G  loss in the finite elements        kappa  loss of the real edge

    row of a wider sheet          kappa = ln(h / d) / 4             G = (G0 + G1 x) z^-Z / (1 + B (s l / h)^P)
    strip of one row, both        kappa = 2 / pi^2 ln(2 h / d)      G = 1 + S0 / (1 + (z / S1)^2) / (1 + B (s l / h)^P)
    of its edges free

    h    height of the row (half the width of a strip of one row)
    d    distance from the edge at which the metal ends the growth: thickness / 110 (copper resolved inside a 35 um
         strip of 0.2 to 1 mm width); for metal thinner than the skin depth the length l decides
    l    |Zs| / (w mu0), the length that belongs to the surface impedance
    x    mean radius of the tetrahedra around the edge in units of h
    z    length of the mesh edges along the edge in units of h

The triangles of a strip of one row are often much longer than the strip is wide. The finite elements then spread the
current evenly over the width, which misses loss instead of adding it: s may be larger than 1 there.

The constants of G are fitted to strips, dipoles and microstrip lines whose exact current is known, on uniform meshes
and on the meshes of the adaptive passes. With the factor the loss of 53 meshes from the second pass on is 0.87 to
1.10 times the exact one (rms error 6 %), without it 0.8 to 1.9 times. The first pass is coarser: 0.92 to 1.34 times,
without the factor 0.8 to 3.1 times.

Nothing else changes: not the mesh, not the size of the matrix, and the loss of a face without free edges stays as it
was. Solid conductors have no free edges either; their corners are right without a correction.
"""
from __future__ import annotations

import numpy as np
from emerge._emerge.const import C0, MU0
from emerge._emerge.physics.microwave.bcs import PMC, LumpedElement, PEC, SurfaceImpedance, ThinConductor
from emerge._emerge.physics.microwave.bcs.port_bcs import PortBC

G0, G1, Z, B, P = 0.4, 2.5, 0.45, 9.7, 0.9  # loss of the outermost row in the finite elements
S0, S1 = 0.8, 19.0                          # the same of a strip with a single row of triangles
EDGE = 110.0                                # thickness / distance at which real metal ends the growth of the current
THIN = 0.034                                # the same distance in units of |Zs| / (w mu0) for thin metal
THICKNESS = 35e-6                           # assumed when a boundary has no thickness (1 oz copper)


def huray_factor(f: float, cond: float, radius: float, ratio: float, mur: float = 1.0) -> complex:
    """Causal Huray factor Hc of rough metal at f (Hz), time convention e^{+jwt}: Z_rough = Hc Z_smooth.

        Hc = 1 + 1.5 SR / (1 + (j 2 w / w0)^(-1/2))        w0 = 2 / (a^2 mu sigma)

    radius: a (m) of the spherical nodules on the metal; ratio: SR = 4 pi a^2 N / A, the surface of the N nodules on
    a flat area A relative to it (Hall-Huray surface ratio). J. E. Bracken, "A Causal Huray Model for Surface
    Roughness", DesignCon 2012. The loss, Re(Hc (1 + j)), is that of the real Huray factor
    1 + 1.5 SR / (1 + delta / a + delta^2 / (2 a^2)), and the reactance is the one that belongs to it."""
    if radius <= 0 or ratio <= 0:
        return 1 + 0j
    x = 2 * np.pi * f * radius ** 2 * MU0 * mur * cond             # 2 w / w0 = 2 (a / delta)^2
    return complex(1 + 1.5 * ratio / (1 + (1j * x) ** -0.5))


def factor(h, x, z, single, ell: float, thickness: float, sides: int = 1) -> np.ndarray:
    """The factor s for rows of height h (m) with the shape x, z of their elements (see above); single: True where the
    row is the whole strip. ell = l in m; sides: 2 for one impedance that carries the current of both sides."""
    h, single = np.asarray(h, float), np.asarray(single, bool)
    d = max(thickness / EDGE, THIN * ell)
    row = np.log(np.maximum(h / d, 1.2)) / 4
    strip = np.maximum(2 / np.pi ** 2 * np.log(np.maximum(2 * h / d, 1.2)), 1.0)
    g = (G0 + G1 * np.clip(x, 0.4, 2.5)) * np.clip(z, 0.3, 3.0) ** -Z
    more = S0 / (1 + (np.asarray(z) / S1) ** 2)
    s = np.where(single, strip / (1 + more), np.minimum(row / g, 1.0))
    for _ in range(30):                    # grows monotonically to the smallest solution
        q = 1 + B * (s * sides * ell / h) ** P
        s = np.where(single, strip / (1 + more / q), np.minimum(row / g * q, 1.0))
    return s


class EdgeRow:
    """The triangles of a sheet that touch one of its free edges, on one mesh. The connections are found once; the
    lengths and areas follow the nodes (derivative tuning moves them)."""

    def __init__(self, mesh, tags, metal_tags=()):
        """tags: faces of the sheet. metal_tags: the faces that carry its current on (other metal, the surfaces of
        solid conductors, ports, lumped elements)."""
        self.mesh, self.tags = mesh, tuple(tags)
        tri = self.tri = np.asarray(mesh.get_triangles(list(tags)), np.int64)
        t2e, t2t = np.asarray(mesh.tri_to_edge), np.asarray(mesh.tri_to_tet)
        n_edges = np.asarray(mesh.edges).shape[1]
        te = t2e[:, tri]
        free = np.bincount(te.ravel(), minlength=n_edges)[te] == 1
        stop = np.zeros(n_edges, bool)
        own = np.zeros(t2e.shape[1], bool)
        own[tri] = True
        metal = np.zeros(t2e.shape[1], bool)
        if len(metal_tags):
            metal[np.asarray(mesh.get_triangles(list(metal_tags)), np.int64)] = True
            metal &= ~own
            stop[t2e[:, metal]] = True
        outer = t2t.min(0) < 0                                   # triangles with one tetrahedron: the model ends
        rim = np.zeros(n_edges, bool)
        rim[t2e[:, outer]] = True
        inside = ~outer[tri]
        # a sheet inside the model ends at the outer boundary only because the model ends there
        free &= ~stop[te] & ~(inside & rim[te])
        if (~inside & free.any(0)).any():
            free &= inside | self._flat_neighbour(np.flatnonzero(outer & ~own), te)
        self.free = free
        self.nodes_of = np.asarray(mesh.tris)[:, tri]            # (3, F)
        self.edges = te[free]
        on = np.zeros(np.asarray(mesh.nodes).shape[1], bool)
        ends = self.ends = np.asarray(mesh.edges)[:, self.edges]
        on[ends] = True
        self.on = on[self.nodes_of]                              # (3, F) corner on a free edge
        self.count = self.on.sum(0)
        # the tetrahedra around the free edges: their nodes, the two of the edge first
        number = np.full(n_edges, -1)
        number[self.edges] = np.arange(len(self.edges))
        k, tets = np.nonzero(number[np.asarray(mesh.tet_to_edge)] >= 0)
        self.owner = number[np.asarray(mesh.tet_to_edge)[k, tets]]
        e, t = ends[:, self.owner], np.asarray(mesh.tets)[:, tets]
        other = np.sort(np.where((t == e[0]) | (t == e[1]), -1, t), axis=0)[2:]
        self.around = np.vstack([e, other])

    def _flat_neighbour(self, other, te) -> np.ndarray:
        """(3, F) True where the outer boundary goes on in the plane of the sheet behind the edge (a strip that
        lies in a symmetry plane or on an open boundary); at a corner of the model the sheet just ends with it."""
        X = np.asarray(self.mesh.nodes, float)

        def normal(t):
            a, b, c = (X[:, np.asarray(self.mesh.tris)[i, t]] for i in range(3))
            n = np.cross(b - a, c - a, axis=0)
            return n / np.maximum(np.linalg.norm(n, axis=0), 1e-300)
        e = np.asarray(self.mesh.tri_to_edge)[:, other]
        nb = np.full(np.asarray(self.mesh.edges).shape[1], -1, np.int64)
        nb[e] = np.broadcast_to(np.arange(len(other)), e.shape)
        k = nb[te]
        if not len(other):
            return np.zeros(te.shape, bool)
        no, ns = normal(other), normal(self.tri)
        return (k >= 0) & (np.abs(np.einsum("ift,it->ft", no[:, k], ns)) > 0.99)

    def __bool__(self) -> bool:
        return bool(self.free.any())

    def shape(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """(rows, h, x, z): index into tri of the triangles of the row, and at each of them the height h of the row and
        its shape (see the top of the module). h is the area of the row per length of the edge around the corners of
        the triangle that lie on the edge; in a strip with one row of triangles both edges share the area, so h is
        half its width."""
        X = np.asarray(self.mesh.nodes, float)
        n = X.shape[1]
        rows = np.flatnonzero(self.count)
        T, on, cnt = self.nodes_of[:, rows], self.on[:, rows], self.count[rows]
        a, b, c = (X[:, T[i]] for i in range(3))
        part = np.linalg.norm(np.cross(b - a, c - a, axis=0), axis=0) / 2 / cnt      # area per corner on the edge
        length = np.linalg.norm(X[:, self.ends[0]] - X[:, self.ends[1]], axis=0)
        to_nodes = lambda q: np.bincount(self.ends.ravel(), np.tile(q * length / 2, 2), n)
        L = np.maximum(to_nodes(np.ones(len(length))), 1e-300)
        h = np.bincount(T.ravel(), np.where(on, part, 0.0).ravel(), n) / L
        size = np.maximum(h, 1e-300)
        x = to_nodes(self._radius(X)) / L / size
        z = to_nodes(length) / L / size
        mean = lambda q: np.where(on, q[T], 0.0).sum(0) / cnt
        return rows, mean(h), mean(x), mean(z)

    def _radius(self, X) -> np.ndarray:
        """Mean radius of the ring that the tetrahedra around every free edge fill, from their areas and angles."""
        a, u = X[:, self.around[0]], X[:, self.around[1]] - X[:, self.around[0]]
        u = u / np.linalg.norm(u, axis=0)
        across = lambda p: p - u * np.einsum("ik,ik->k", u, p)
        p, q = across(X[:, self.around[2]] - a), across(X[:, self.around[3]] - a)
        area = np.linalg.norm(np.cross(p, q, axis=0), axis=0) / 2
        angle = np.arctan2(2 * area, np.einsum("ik,ik->k", p, q))
        n = len(self.edges)
        return np.sqrt(2 * np.bincount(self.owner, area, n) / np.maximum(np.bincount(self.owner, angle, n), 1e-300))


class _FreeEdges:
    """Adds the scale of the edge rows to the impedance term of an EMerge boundary. The boundary is a natural one
    (PMC) with the admittance of the sheet on it: EMerge keeps the rim of a metal sheet and of a PMC round, and
    the sides of all other impedance boundaries straight."""
    skip_fields = ("_Zf", "_mw", "_row")
    sides = 1
    huray = None                   # (nodule radius in m, surface ratio) of rough metal; None: EMerge's roughness

    def attach(self, mw, solid_faces=()) -> None:
        """mw: the physics object with the mesh and the other boundaries; solid_faces: faces of solid conductors."""
        self._mw, self._solid, self._row = mw, tuple(solid_faces), None

    def edge_row(self) -> EdgeRow:
        mesh, row = self._mw.basis.mesh, self._row
        if row is None or row.mesh is not mesh or row.tags != tuple(self.tags):
            metal = {t for bc in self._mw.bc.boundary_conditions if bc is not self
                     and isinstance(bc, (PEC, SurfaceImpedance, ThinConductor, LumpedElement, PortBC)) for t in bc.tags}
            row = EdgeRow(mesh, self.tags, sorted((metal | set(self._solid)) - set(self.tags)))
            self._row = row
        return row

    def get_gamma(self, k0: float):
        """gamma of EMerge, with the roughness of the Huray model if chosen; one value per triangle (in the order of
        mesh.get_triangles) when the sheet has a free edge. The rows at the edge see the impedance of the rough metal,
        as they do with the roughness of EMerge."""
        gamma = super().get_gamma(k0)                              # j k0 Z0 / Zs
        if self.huray is not None:
            f = k0 * C0 / (2 * np.pi)
            gamma = gamma / huray_factor(f, self.sigma, *self.huray, mur=np.real(self._material.ur.scalar(f)))
        row = self.edge_row()
        if not row:
            return gamma
        rows, h, x, z = row.shape()
        out = np.full(len(row.tri), gamma, complex)
        out[rows] /= factor(h, x, z, row.count[rows] == 3, 1 / abs(gamma), self.thickness or THICKNESS, self.sides)
        return out


class SheetConductor(_FreeEdges, ThinConductor, PMC):
    """Two-sided sheet inside the model."""


class SheetImpedance(_FreeEdges, SurfaceImpedance, PMC):
    """One surface impedance: a face on the outer boundary, or both sides of a sheet inside the model (sides = 2)."""
