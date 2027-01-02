"""Curved (second order) tetrahedra at curved CAD surfaces.

The solve uses EMerge's curved elements (``Settings.higher_order_elements``, EMerge 3.1.0): the midpoints of the
mesh edges on curved CAD faces lie on the true geometry, and the element matrices, the port modes and the surface
integrals follow it. Hertzon switches them on with the setup option "CurvedElements" and uses the same geometry
here to draw the plots and to map the stored solution of the curved tetrahedra:

    x(y) = y + sum_e d_e phi_e(y),   phi_e = 4 l_i l_j,   D = dx/dy,   E = D^-T E_s,   B = D B_s / det D
"""
from __future__ import annotations

import os

import numpy as np

# the corners of the six edges of a tetrahedron, in the order of EMerge's Mesh3D.tet_to_edge
PAIRS = np.array([[0, 1], [0, 2], [0, 3], [1, 2], [1, 3], [2, 3]], dtype=np.int64)

CTX: dict = {"enabled": True}


def enabled() -> bool:
    env = os.environ.get("HERTZON_CURVED")          # override for experiments
    return env != "0" if env is not None else bool(CTX.get("enabled", True))


def curved_elements(mw) -> tuple[np.ndarray, np.ndarray] | None:
    """The elements on the curved edges of the solve: (tets, edge midpoint displacements (nc, 6, 3) in PAIRS order),
    None when nothing is curved. Also those inside thin conductors that EMerge leaves straight, because they would fold
    over: nothing is computed in them, but the mesh plot draws their faces. Before the first solve of a mesh
    ('Generate Mesh') the edges are selected as the solve does it."""
    if mw.basis is None:
        mw._initialize_field()
        mw._initialize_bc_data()
    mesh, geometry = mw.mesh, mw.basis.curved
    if geometry is None or not len(geometry.edges):
        return None
    d = np.zeros((mesh.n_edges, 3))
    d[geometry.edges] = geometry.edge_displacements.T
    on_edge = np.any(d != 0, axis=1)
    tets = np.flatnonzero(on_edge[mesh.tet_to_edge].any(0))
    return tets, d[mesh.tet_to_edge[:, tets].T]


def _gradients(X: np.ndarray) -> np.ndarray:
    """Gradients (nt, 4, 3) of the barycentric coordinates of the straight tetrahedra X (nt, 4, 3)."""
    Ji = np.linalg.inv(X[:, 1:] - X[:, :1])
    g = np.empty((len(X), 4, 3))
    g[:, 1:] = np.transpose(Ji, (0, 2, 1))
    g[:, 0] = -g[:, 1:].sum(1)
    return g


def curved_map(X, d, lam):
    """Positions (nt, np, 3) and Jacobians D (nt, np, 3, 3) of the curved map at barycentric points
    lam (np, 4), for straight tets X (nt, 4, 3) with edge displacements d (nt, 6, 3) in PAIRS order.
    Fields of the straight element map with the covariant Piola transform: E = D^-T E_s, B = D B_s / det D."""
    g = _gradients(X)
    pos = np.einsum("pk,tkd->tpd", lam, X)
    D = np.broadcast_to(np.eye(3), (len(X), len(lam), 3, 3)).copy()
    for e, (i, j) in enumerate(PAIRS):
        pos += 4 * (lam[:, i] * lam[:, j])[None, :, None] * d[:, None, e, :]
        gp = 4 * (lam[None, :, i, None] * g[:, None, j] + lam[None, :, j, None] * g[:, None, i])   # (nt, np, 3)
        D += d[:, None, e, :, None] * gp[:, :, None, :]
    return pos, D
