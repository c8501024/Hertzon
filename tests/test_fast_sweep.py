"""Fast sweep: the reduced-basis solver matches direct solves of a parametrized sparse system."""
import sys
from pathlib import Path

import numpy as np
import pytest
import scipy.sparse as sp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hertzon.solver.fast_sweep import ReducedSolver  # noqa: E402


def _system(n=400, seed=1):
    rng = np.random.default_rng(seed)
    main = 2.0 + rng.random(n)
    K = sp.diags([main, -np.ones(n - 1), -np.ones(n - 1)], [0, -1, 1]).tocsc()   # stiffness-like
    M = sp.diags(0.5 + 0.1 * rng.random(n)).tocsc()                              # mass-like
    C = sp.diags(np.r_[np.zeros(n - 5), np.ones(5)]).tocsc()                     # absorbing boundary
    b = np.zeros((n + 2, 2), complex)
    b[3, 0] = 1.0
    b[n - 4, 1] = 1.0
    return K, M, C, b


def test_reduced_matches_direct():
    K, M, C, b = _system()
    n = K.shape[0]
    ids = np.arange(n)
    pad = lambda A: sp.block_diag([A, sp.identity(2)]).tocsc()   # two prescribed dofs, as PEC edges  # noqa: E731
    calls = []

    def direct(A, bb, solve_ids, **kw):
        from scipy.sparse.linalg import spsolve
        calls.append(1)
        x = np.zeros_like(bb)
        x[solve_ids] = spsolve(A[:, solve_ids][solve_ids, :].tocsc(), bb[solve_ids]).reshape(-1, bb.shape[1])
        from emerge._emerge.solvers import SolveReport
        return x, SolveReport()

    red = ReducedSolver(direct, tol=1e-8)
    freqs = np.linspace(0.6, 0.9, 61)
    order = sorted(freqs, key=lambda f: abs(f - 0.75))
    worst = 0.0
    for f in order:
        A = pad(K - f ** 2 * M + 1j * f * C)
        x, _ = red.solve(A, b, ids)
        xd, _ = direct(A, b, ids)
        worst = max(worst, np.abs(x - xd).max() / np.abs(xd).max())
    assert worst < 1e-6
    assert red.n_direct < 10 and red.n_reduced > 50      # far fewer factorizations than the 61 frequencies


def test_basis_stays_within_memory_and_still_matches_direct(monkeypatch):
    """A basis that would outgrow the memory is cut to the solutions so far, or starts again from the current one,
    instead of growing with ports x enrichments x frequencies (Rotman lens, 11 ports: ended by the operating system);
    the solutions still meet the tolerance. (EMerge that keeps every frequency of the sweep until its end.)"""
    from hertzon.solver import bridge
    monkeypatch.setattr(bridge, "emerge_releases_sweeps", lambda: False)
    K, M, C, b = _system()
    n = K.shape[0]
    ids = np.arange(n)
    pad = lambda A: sp.block_diag([A, sp.identity(2)]).tocsc()  # noqa: E731

    def direct(A, bb, solve_ids, **kw):
        from scipy.sparse.linalg import spsolve
        x = np.zeros_like(bb)
        x[solve_ids] = spsolve(A[:, solve_ids][solve_ids, :].tocsc(), bb[solve_ids]).reshape(-1, bb.shape[1])
        from emerge._emerge.solvers import SolveReport
        return x, SolveReport()

    freqs = np.linspace(0.6, 0.9, 61)
    # room for 12 basis vectors next to the kept solutions of all frequencies
    N = n + 2
    keep = 16.0 * 2 * (2 * N * (len(freqs) + 1) + 6 * N)
    red = ReducedSolver(direct, tol=1e-8, n_freqs=len(freqs), room=lambda: (keep + 12.1 * 16.0 * N) / 0.85)
    worst, largest = 0.0, 0
    for f in sorted(freqs, key=lambda f: abs(f - 0.75)):
        A = pad(K - f ** 2 * M + 1j * f * C)
        x, _ = red.solve(A, b, ids)
        largest = max(largest, red.V.shape[1])
        xd, _ = direct(A, b, ids)
        worst = max(worst, np.abs(x - xd).max() / np.abs(xd).max())
    assert red.max_basis == 12
    assert red.n_restart > 0 and largest <= 12
    assert worst < 1e-6


def test_basis_gets_the_memory_emerge_no_longer_keeps(monkeypatch):
    """EMerge that releases each sweep frequency after its post-processing: without the fields (no Save
    fields) only the frequency being solved is kept, with them its solutions; the basis gets the rest."""
    from hertzon.solver import bridge, fast_assembly
    monkeypatch.setattr(bridge, "emerge_releases_sweeps", lambda: True)
    monkeypatch.setitem(fast_assembly.FACTOR, "bytes", 0)        # earlier tests leave a factorization behind
    n, nb, nf, tets = 1000, 2, 1002, 100
    room = 16.0 * n * 400
    sizes = {}
    for fields in (True, False):
        red = ReducedSolver(lambda *a, **k: None, n_freqs=61, room=lambda: room, n_tets=tets, keep_fields=fields)
        red._set_max_basis(n, nb, nf)
        keep = 16.0 * 2 * nb * nf + 900.0 * tets + (61 * (16.0 * nf * nb + 48.0 * tets) if fields else 0.0)
        assert red.max_basis == int((0.85 * room - keep - 16.0 * 6 * nb * n) / (16.0 * n))
        sizes[fields] = red.max_basis
    # a frequency the basis cannot reach takes the place of the factorization: no memory for a second one is planned
    # (the matrices of the split are: one and a half with nnz entries)
    monkeypatch.setitem(fast_assembly.FACTOR, "bytes", 16.0 * n * 50)
    red = ReducedSolver(lambda *a, **k: None, n_freqs=61, room=lambda: room, n_tets=tets, keep_fields=False)
    red._set_max_basis(n, nb, nf)
    assert red.max_basis == sizes[False]
    red._set_max_basis(n, nb, nf, nnz=40 * n)
    assert red.max_basis == int((0.85 * room - 16.0 * 2 * nb * nf - 900.0 * tets - 16.0 * 6 * nb * n
                                 - 30.0 * 40 * n) / (16.0 * n))
    monkeypatch.setitem(fast_assembly.FACTOR, "bytes", 0)
    monkeypatch.setattr(bridge, "emerge_releases_sweeps", lambda: False)
    red = ReducedSolver(lambda *a, **k: None, n_freqs=61, room=lambda: room, n_tets=tets, keep_fields=False)
    red._set_max_basis(n, nb, nf)
    assert red.max_basis < sizes[True] < sizes[False]


def test_no_memory_limit_without_a_room_estimate():
    red = ReducedSolver(lambda *a, **k: None, room=lambda: float("inf"))
    red._set_max_basis(1000, 2, 1002)
    assert red.max_basis is None


def test_parallel_sparse_product_matches_scipy():
    from hertzon.solver.fast_sweep import spmm
    rng = np.random.default_rng(3)
    A = (sp.random(500, 500, density=0.02, random_state=4) + 1j * sp.random(500, 500, density=0.02,
                                                                             random_state=5)).tocsr()
    X = np.asfortranarray(rng.standard_normal((500, 70)) + 1j * rng.standard_normal((500, 70)))
    out = np.empty((500, 90), dtype=np.complex128, order="F")
    Y = spmm(A, X[:, 5:], out=out[:, 10:75])
    assert np.allclose(Y, A @ X[:, 5:]) and np.allclose(out[:, 10:75], A @ X[:, 5:])


def test_block_orthonormalization_drops_known_directions():
    red = ReducedSolver(lambda *a, **k: None)
    rng = np.random.default_rng(7)
    X = rng.standard_normal((300, 6)) + 1j * rng.standard_normal((300, 6))
    assert red._add(X) == 6
    Y = np.hstack([X[:, :2] @ np.array([[1.0], [2.0]]), rng.standard_normal((300, 3)) + 0j])
    assert red._add(Y) == 3                  # the combination of known vectors adds nothing
    V = red.V
    assert np.allclose(V.conj().T @ V, np.eye(9), atol=1e-12)


def test_new_directions_take_their_place_in_the_basis():
    """A block with a zero column, a combination of its own columns and one of the basis: what is left is orthonormal
    and spans the rest, also next to the basis that is there already."""
    red = ReducedSolver(lambda *a, **k: None)
    rng = np.random.default_rng(5)
    X = rng.standard_normal((500, 7)) + 1j * rng.standard_normal((500, 7))
    X[:, 2] = 0.0
    X[:, 5] = X[:, 1] - 2j * X[:, 3]
    kept = X.copy()
    assert red._add(X) == 5 and np.array_equal(X, kept)
    Y = np.hstack([X[:, :2], rng.standard_normal((500, 2)), np.zeros((500, 1)), X[:, :2] @ [[1.0], [1e-3j]]])
    assert red._add(Y) == 2
    assert red._add(X) == 0
    V = red.V
    assert V.shape == (500, 7) and np.allclose(V.conj().T @ V, np.eye(7), atol=1e-12)
    for Z in (X, Y):
        assert np.allclose(V @ (V.conj().T @ Z), Z, atol=1e-10)


def test_many_ports_need_few_blocks_of_memory():
    """What a sweep takes next to the factorization are blocks with one vector for every port (0.2 GB each with 16 ports
    and 780k unknowns). An adaptive pass needs its right hand sides, its solutions and the basis, a sweep frequency one
    or two more: the copies of whole blocks were another two or three."""
    import tracemalloc

    class Symmetric:
        symmetric = True

    def solved(n, nb):
        """The blocks of nb vectors that the first solve of a chain of n unknowns takes, and one in its basis."""
        rng = np.random.default_rng(2)
        K = sp.diags([2.5 + rng.random(n) + 0j, -np.ones(n - 1), -np.ones(n - 1)], [0, -1, 1]).tocsc()
        b = np.zeros((n, nb), complex)
        b[rng.choice(n - 5, nb, replace=False), np.arange(nb)] = 1.0
        red, ids, took = ReducedSolver(lambda *a, **k: None, tol=1e-6), np.arange(n - 5), []
        for shift in (0.0, 4e-6):       # so close that one enrichment is enough
            A = (K - shift * sp.identity(n)).tocsc()
            had = red._cols._a.nbytes if red._cols else 0
            tracemalloc.start()
            try:
                x, _ = red.solve(A, b, ids, matrix_type=Symmetric, k0=1.0 + shift)
                took.append((tracemalloc.get_traced_memory()[1] - (red._cols._a.nbytes - had)) / (16.0 * n * nb))
            finally:
                tracemalloc.stop()
            assert np.linalg.norm((A @ x - b)[ids], axis=0).max() < 1e-6
        assert red.n_direct == 1 and red.n_enrich == 1
        return took
    solved(200, 3)                          # compiles what is not compiled yet
    first, second = solved(20000, 32)
    assert first < 4.0 and second < 6.0


def _fem_like(n=300, seed=11, symmetric=True, everywhere=False):
    """A(k) = E - k^2 B + D(k) on one sparsity pattern like the matrices of the assembler: E and B of the volumes,
    D of ports and radiation boundaries (the last rows, or `everywhere`), which goes with sqrt(k) here."""
    rng = np.random.default_rng(seed)
    P = sp.random(n, n, density=0.03, random_state=seed, format="csr")
    P = (abs(P) + abs(P.T) + sp.identity(n)).tocsr()
    P.sort_indices()
    rows = np.repeat(np.arange(n), np.diff(P.indptr))

    def values(scale):
        v = scale * (rng.standard_normal(P.nnz) + 1j * rng.standard_normal(P.nnz))
        if not symmetric:
            return v
        V = sp.csr_matrix((v, P.indices, P.indptr), shape=P.shape)
        V = (V + V.T).tocsr()
        V.sort_indices()
        return V.data
    E, B, D = values(1.0) + 9.0 * (rows == P.indices), values(0.1), values(0.5)
    edge = np.ones(P.nnz, bool) if everywhere else (rows >= n - 12) & (P.indices >= n - 12)
    D = np.where(edge, D, 0.0)
    make = lambda v: sp.csr_matrix((v, P.indices, P.indptr), shape=P.shape)      # noqa: E731
    return (lambda k: make(E - k ** 2 * B + np.sqrt(k) * D)), E, B


@pytest.mark.parametrize("volume", [True, False])
@pytest.mark.parametrize("symmetric", [True, False])
def test_projection_follows_the_matrix_of_every_frequency(symmetric, volume):
    """V^T A(f) V from the projections of two fixed matrices (E and B of the assembler, or the matrices of two
    frequencies) and the entries that do not follow them, while the basis grows."""
    from hertzon.solver.fast_sweep import _Projection
    A, E, B = _fem_like(symmetric=symmetric)
    rng = np.random.default_rng(5)
    V = np.linalg.qr(rng.standard_normal((300, 9)) + 1j * rng.standard_normal((300, 9)))[0]
    proj = _Projection(300, (lambda _A: (E, B)) if volume else None)
    for k, sizes in ((1.0, (2,)), (1.4, (2, 3, 5)), (0.7, (5, 6)), (2.0, (9,)), (1.0, (9,)), (1.7, (9,))):
        M = A(k)
        proj.frequency(M, k, symmetric)
        for m in sizes:
            W = V[:, :m]
            full = (W.T if symmetric else W.conj().T) @ (M @ W)
            assert np.allclose(proj.matrix(W), full, rtol=1e-11, atol=1e-11)
    # only the entries of the "ports", and one matrix on them: they all go as sqrt(k)
    assert not proj.whole and len(proj.pos) < 0.02 * M.nnz and len(proj.parts) == 1
    proj.clear()                                                # a basis that starts again
    assert np.allclose(proj.matrix(V[:, :4]), (V[:, :4].T if symmetric else V[:, :4].conj().T) @ (M @ V[:, :4]))


def test_projection_of_a_dispersive_model_uses_the_whole_matrix():
    """Materials that change with frequency: the entries do not follow two fixed matrices, or another pattern."""
    from hertzon.solver.fast_sweep import _Projection
    A, _, _ = _fem_like(everywhere=True)
    V = np.linalg.qr(np.random.default_rng(6).standard_normal((300, 4)) + 0j)[0]
    proj = _Projection(300)
    for k in (1.0, 1.4, 0.7, 2.0):
        proj.frequency(A(k), k, True)
        assert np.allclose(proj.matrix(V), V.T @ (A(k) @ V), rtol=1e-11, atol=1e-11)
    assert proj.whole and proj.P is None and proj.Q is None         # their memory is free
    proj = _Projection(300)
    other = (A(1.0) + sp.diags([0.1], [150], shape=(300, 300)) + sp.diags([0.1], [-150], shape=(300, 300))).tocsr()
    for k, M in ((1.0, A(1.0)), (1.4, other)):
        proj.frequency(M, k, True)
        assert np.allclose(proj.matrix(V), V.T @ (M @ V), rtol=1e-11, atol=1e-11)
    assert proj.whole


def test_projection_keeps_a_port_next_to_copper():
    """The entries of D on copper are 10^5 times those of a port, the field there is as much smaller. Each row is
    measured by its own size: in one norm the port was lost (stub filter, S off by 2e-3 at the solved frequencies)."""
    from hertzon.solver.fast_sweep import _Projection
    n, rng = 300, np.random.default_rng(8)
    whole, E, B = _fem_like()
    M = whole(1.0)
    rows = np.repeat(np.arange(n), np.diff(M.indptr))
    copper = np.where((rows >= n - 24) & (rows < n - 12) & (rows == M.indices), 1e8, 0.0)
    port = np.where((rows >= n - 12) & (rows == M.indices), 1.0, 0.0)
    A = lambda k: sp.csr_matrix((E - k ** 2 * B + np.sqrt(k) * copper + k * port, M.indices,    # noqa: E731
                                 M.indptr), shape=M.shape)
    V = np.linalg.qr(rng.standard_normal((n, 5)) + 1j * rng.standard_normal((n, 5)))[0]
    V[n - 24:n - 12] *= 1e-6
    proj = _Projection(n, lambda _A: (E, B))
    for k in (1.0, 1.4, 0.7, 2.0):
        proj.frequency(A(k), k, True)
        assert np.allclose(proj.matrix(V), V.T @ (A(k) @ V), rtol=0, atol=1e-8)
    assert len(proj.parts) == 2


@pytest.mark.parametrize("symmetric", [True, False])
def test_a_dispersive_substrate_is_in_one_part_only(symmetric):
    """All entries inside a dispersive substrate follow one function of the frequency: the first part has them, and the
    later ones have those of the copper and the radiation boundary only (180 MB per part in a patch array)."""
    from hertzon.solver.fast_sweep import _Projection
    n, rng = 300, np.random.default_rng(9)
    whole, E, B = _fem_like(symmetric=symmetric)
    M = whole(1.0)
    rows, cols = np.repeat(np.arange(n), np.diff(M.indptr)), M.indices
    slab, diag = (rows < 180) & (cols < 180), rows == cols
    copper, open_ = np.where(diag & (rows % 30 == 0), 1e5, 0.0), np.where(diag & (rows >= n - 12), 1.0, 0.0)
    eps = lambda k: 4.0 - 0.1 * np.log(k) - 0.05j / k                    # noqa: E731
    A = lambda k: sp.csr_matrix((E - k ** 2 * np.where(slab, eps(k), 1.0) * B + np.sqrt(k) * copper      # noqa: E731
                                 + 1j * k * open_, M.indices, M.indptr), shape=M.shape)
    V = np.linalg.qr(rng.standard_normal((n, 6)) + 1j * rng.standard_normal((n, 6)))[0]
    V[::30] *= 1e-3
    proj = _Projection(n)
    for k, m in ((1.0, 2), (1.4, 3), (0.7, 3), (2.0, 5), (1.2, 6), (0.9, 6), (1.7, 6)):
        proj.frequency(A(k), k, symmetric)
        W = V[:, :m]
        assert np.allclose(proj.matrix(W), (W.T if symmetric else W.conj().T) @ (A(k) @ W), rtol=0, atol=1e-9)
        proj.solved()
        assert proj.A is None                                   # the next one is assembled without it in memory
    sizes = [part.M.nnz for part in proj.parts]
    assert not proj.whole and sizes[0] == len(proj.pos) > 0.3 * M.nnz
    assert 2 <= len(sizes) <= 3 and max(sizes[1:]) <= 22        # ten rows of copper, twelve of the boundary
    assert len(proj._at) == (1 if symmetric else 2)


def test_entries_that_join_the_boundary_part_later():
    """An entry that came close to zero at the first frequencies, in rows that D did not have: the parts move along."""
    from hertzon.solver.fast_sweep import _Projection
    n, rng = 300, np.random.default_rng(10)
    whole, E, B = _fem_like()
    M = whole(1.0)
    rows, cols = np.repeat(np.arange(n), np.diff(M.indptr)), M.indices
    port = np.where((rows >= n - 12) & (cols >= n - 12), rng.standard_normal(M.nnz), 0.0)
    port = port + sp.csr_matrix((port, M.indices, M.indptr), shape=M.shape).T.tocsr().sorted_indices().data
    metal = np.where((rows == cols) & (rows < 40), 1e3, 0.0)
    late = np.where((rows == cols) & (rows >= 100) & (rows < 120), 2.0, 0.0)
    A = lambda k: sp.csr_matrix((E - k ** 2 * B + k * port + np.sqrt(k) * metal         # noqa: E731
                                 + max(k - 1.5, 0.0) * late, M.indices, M.indptr), shape=M.shape)
    V = np.linalg.qr(rng.standard_normal((n, 7)) + 1j * rng.standard_normal((n, 7)))[0]
    proj, count = _Projection(n, lambda _A: (E, B)), []
    for k, m in ((1.0, 2), (1.4, 3), (1.2, 3), (2.0, 5), (1.7, 5), (2.3, 7), (0.8, 7)):
        proj.frequency(A(k), k, True)
        W = V[:, :m]
        assert np.allclose(proj.matrix(W), W.T @ (A(k) @ W), rtol=0, atol=1e-8)
        count.append((len(proj.pos), len(proj.parts)))
    assert count[2][0] + 20 == count[3][0] == count[-1][0] and count[-1][1] == 3 and proj.left is None


def test_enrichments_stop_where_a_factorization_is_cheaper():
    from hertzon.solver.fast_sweep import worth_enriching
    assert worth_enriching(2, 2, 1.0, 1.0, 1e-3)            # the first steps always: nothing is known yet
    assert worth_enriching(2, 3, 1.0, 1e-2, 1e-3)           # a tenth of it in two steps
    assert not worth_enriching(2, 3, 1.0, 0.5, 1e-3)        # 27 more steps
    assert not worth_enriching(2, 5, 1.0, 1.0, 1e-3)        # no progress
    assert not worth_enriching(11, 6, 1.0, 2e-3, 1e-3)      # 11 ports: two factorizations spent already


def test_sweep_goes_from_the_factorized_frequency_outwards():
    red = ReducedSolver(lambda *a, **k: None)
    assert red.outwards([4.0, 1.0, 2.0, 3.0, 5.0]) == [3.0, 4.0, 5.0, 2.0, 1.0]        # none yet: the centre
    red.fac, red.f0 = object(), 4.2
    assert red.outwards([4.0, 1.0, 2.0, 3.0, 5.0]) == [4.0, 5.0, 3.0, 2.0, 1.0]        # the nearer end first
    red.f0 = 9.0                                                                       # outside the band
    assert red.outwards([4.0, 1.0, 2.0, 3.0, 5.0]) == [3.0, 4.0, 5.0, 2.0, 1.0]
    assert red.outwards([]) == []


def test_sweeps_that_start_from_the_last_pass():
    """A Fast and an interpolating sweep do, a Discrete one does not, nor an interpolating one that solves several
    frequencies at a time (SPARTA solves one at a time)."""
    from hertzon.solver.bridge import Bridge
    b = Bridge.__new__(Bridge)
    b.own_factor, b.solver = True, "solver"

    def basis(parallel):
        return [b.sweep_basis({"SweepType": k, "Parallel": parallel}) for k in ("Interpolating", "Fast", "Discrete")]
    for b.sparta in (False, True):
        assert basis("False") == ["solver", "solver", None]
        assert basis("True") == ["solver" if b.sparta else None, "solver", None]
    b.own_factor = False                    # a GPU
    assert basis("False") == [None, None, None]


def _wide_sweep(monkeypatch):
    """A chain with many resonances over a 70:1 band; the factorizations that exist at the same time are counted."""
    from hertzon.solver import fast_sweep
    from scipy.sparse.linalg import spsolve
    open_now, most = set(), [0]

    class Counted(fast_sweep._Factor):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            open_now.add(id(self))
            most[0] = max(most[0], len(open_now))

        def close(self):
            open_now.discard(id(self))
            super().close()
    monkeypatch.setattr(fast_sweep, "_Factor", Counted)
    K, M, C, b = _system()
    n = K.shape[0]
    A = lambda f: sp.block_diag([K - f ** 2 * M + 1j * f * C, sp.identity(2)]).tocsc()    # noqa: E731
    red = ReducedSolver(None, tol=1e-3)
    worst = 0.0
    for f in red.outwards(np.linspace(0.02, 1.4, 41)):
        x, _ = red.solve(A(f), b, np.arange(n), k0=f)
        ref = np.zeros_like(b)
        ref[:n] = spsolve(A(f)[:n, :n].tocsc(), b[:n]).reshape(n, -1)
        worst = max(worst, np.abs(x - ref).max() / np.abs(ref).max())
    return red, worst, most[0]


def test_wide_sweep_replaces_its_factorization(monkeypatch):
    """A frequency that the basis does not reach gets a factorization of its own, in place of the one before: two at
    a time took the memory of a second sweep. The derivatives at each factorized frequency join the basis."""
    from hertzon.solver import fast_sweep
    red, worst, most = _wide_sweep(monkeypatch)
    assert worst < 0.05 and most == 1 and 1 < red.n_direct < 10 and red.n_reduced == 41 - red.n_direct
    monkeypatch.setattr(fast_sweep.ReducedSolver, "_moments", lambda self, x: None)
    without, worst, _ = _wide_sweep(monkeypatch)
    assert worst < 0.05 and without.n_direct > red.n_direct


def test_derivatives_only_with_few_ports():
    """A new factorization also gives the derivatives of its solution. With many ports they cost more than they save."""
    K, M, C, _ = _system()
    n = K.shape[0]
    size = {}
    for ports in (2, 8):
        b = np.zeros((n, ports), complex)
        b[np.linspace(2, n - 3, ports).astype(int), np.arange(ports)] = 1.0
        red = ReducedSolver(None, tol=1e-3)
        freqs = np.array([0.3, 1.4])
        for f in freqs:
            A = (K - f ** 2 * M + 1j * f * C).tocsc()
            x, _ = red.solve(A, b, np.arange(n), k0=f, matrix_type=_Symmetric)
            assert np.abs(x - np.linalg.solve(A.toarray(), b)).max() < 2e-3 * np.abs(x).max()
        assert red.n_direct == 2
        size[ports] = red.V.shape[1] / ports
    assert size == {2: 8.0, 8: 2.0}         # two solutions, and with few ports three derivatives of each


def test_s_of_a_matrix_that_is_not_symmetric_needs_a_smaller_residual():
    """The error of S = b^T x is quadratic in the residual for a symmetric matrix and linear for another one (periodic
    boundaries with a phase shift): the sweep that only needs S squares its tolerance there."""
    K, M, C, b = _system()
    n = K.shape[0]
    skew = sp.diags([0.05 * np.ones(n - 1), -0.05 * np.ones(n - 1)], [1, -1])

    class Kind:
        symmetric = True
    worst = {}
    for symmetric in (True, False):
        Kind.symmetric = symmetric
        A = lambda f: sp.block_diag([K - f ** 2 * M + 1j * f * C + (0 if symmetric else 1j) * skew,     # noqa: E731
                                     sp.identity(2)]).tocsc()
        red = ReducedSolver(None, tol=0.02)
        red.s_error = 1e-4
        worst[symmetric] = 0.0
        for f in red.outwards(np.linspace(0.4, 1.0, 31)):
            x, _ = red.solve(A(f), b, np.arange(n), k0=f, matrix_type=Kind)
            ref = np.linalg.solve(A(f).toarray()[:n, :n], b[:n])
            S, S0 = b[:n].T @ x[:n], b[:n].T @ ref
            worst[symmetric] = max(worst[symmetric], np.abs(S - S0).max() / np.abs(S0).max())
        assert red.n_reduced > 20 and red.worst <= (0.02 if symmetric else 4e-4)
        assert symmetric == (red.worst_s > 0) and red.worst_s < 1e-4       # its estimate holds for the symmetric one
    assert worst[True] < 3e-4 and worst[False] < 2e-3


def _resonant(copper=0.0, loss=1e-4, line=1e-3):
    """A chain with weakly coupled, so very sharp resonances between two ports: A(k), b(k), S(k, x) and the number of
    unknowns. copper: stiff entries that go as sqrt(k). S is b^T x / k and a little of the field at the ports, as the
    line voltages of EMerge."""
    K, M, _, _ = _system()
    n = K.shape[0]
    rows = np.arange(n)
    ends = sp.diags(np.where((rows < 4) | (rows >= n - 5), 0.3, 0.0))
    metal = sp.diags(np.where(rows % 40 == 20, copper * (1 + 1j), 0.0))
    b = np.zeros((n, 2), complex)
    b[3, 0] = b[n - 4, 1] = 1.0
    L = 0.3j * b.T + line * np.random.default_rng(2).standard_normal((2, n)) * (b.T != 0)
    return (lambda k: (K - k ** 2 * (1 - 1j * loss) * M + 1j * k * ends + np.sqrt(k) * metal).tocsc(),
            lambda k: k * b, lambda k, x: L @ x - np.eye(2), n)


class _Symmetric:
    symmetric = True


def _per_hz():
    from hertzon.solver.fast_sweep import C0
    return 2 * np.pi / C0


def _solve_resonant(model, freqs, red=None):
    """S at these frequencies: with the reduced basis, or directly."""
    A, b, S, n = model
    out = []
    for f in freqs:
        k = _per_hz() * f
        out.append(S(k, np.linalg.solve(A(k).toarray(), b(k)) if red is None else
                     red.solve(A(k), b(k), np.arange(n), k0=k, matrix_type=_Symmetric)[0]))
    return np.array(out)


def test_curve_between_the_solved_frequencies():
    """S of the whole band from the reduced system, with sharp resonances between the nine solved frequencies and
    copper. The rational function that the sweep fitted to them before is far off."""
    from hertzon.solver.results import fit_sparams
    model = _resonant(copper=1e5, loss=0.0)
    red = ReducedSolver(None, tol=0.02)
    red.s_error = 1e-5
    ff, band = np.linspace(0.3, 1.2, 9) / _per_hz(), np.linspace(0.3, 1.2, 301) / _per_hz()
    order = red.outwards(ff)
    solved = dict(zip(order, _solve_resonant(model, order, red)))
    ref = _solve_resonant(model, band)
    S, size, far = red.curve(band, solved)
    assert np.abs(S - ref).max() < 1e-4
    assert len(far) == 9 and far.max() < 1e-4 and far[0] == far[-1] == 0
    assert size.shape == (301,) and size.max() > 5 * np.median(size)          # the resonances
    assert np.allclose(red.curve(ff, solved)[0], [solved[f] for f in ff], atol=1e-12)
    fit = fit_sparams(ff, np.array([solved[f] for f in ff]))(band)
    assert np.abs(fit - ref).max() > 0.05


def test_a_basis_at_its_memory_limit_keeps_the_solutions():
    """The enrichments go first: the curve still has all solutions, and the next frequency is solved as before."""
    model = _resonant(copper=1e5)
    red = ReducedSolver(None, tol=0.02)
    red.s_error = 1e-5
    ff, band = np.linspace(0.6, 0.9, 5) / _per_hz(), np.linspace(0.6, 0.9, 101) / _per_hz()
    solved = dict(zip(ff, _solve_resonant(model, ff, red)))
    S, k = red.curve(band, solved)[0], red.V.shape[1]
    assert k > 15
    red.max_basis = 15                      # five solutions for two ports, and room for two and a half more
    red._make_room(2)
    V = red.V
    assert V.shape[1] <= 10 and red.n_restart == 1 and len(red.found) == 5
    assert np.abs(V.conj().T @ V - np.eye(V.shape[1])).max() < 1e-12
    assert np.abs(red.curve(band, solved)[0] - S).max() < 0.01                 # next to the sharp resonances
    f = 0.64 / _per_hz()
    solved[f] = _solve_resonant(model, [f], red)[0]
    assert np.abs(solved[f] - _solve_resonant(model, [f])[0]).max() < 1e-4
    assert red.V.shape[1] <= 15 and red.curve(band, solved) is not None
    # no room for the solutions either: only the current one stays
    red.max_basis = 6
    red._make_room(2, red.found[-1])
    assert red.V.shape[1] == 2 and not red.found and red.curve(band, solved) is None


def test_curve_is_refused_where_it_cannot_follow():
    """Then the sweep fits a rational function, as before: not every solution is in the basis (the sweep does not ask
    for S, or the basis started again at its memory limit), a port mode changed its sign, a dispersive substrate."""
    A, b, S, n = model = _resonant()
    ff = np.linspace(0.6, 0.9, 5) / _per_hz()

    def sweep(model, s_error=1e-5):
        red = ReducedSolver(None, tol=0.02)
        red.s_error = s_error
        return red, dict(zip(ff, _solve_resonant(model, ff, red)))
    red, solved = sweep(model)
    assert red.curve(ff, solved) is not None
    assert red.curve(ff, dict(list(solved.items())[:3])) is None             # too few
    assert red.curve(ff, {**solved, 1.01 * ff[0]: solved[ff[0]]}) is None    # one that it did not solve
    red.max_basis = 1
    red._make_room(1)
    assert red.curve(ff, solved) is None
    red, solved = sweep(model, s_error=0.0)
    assert red.curve(ff, solved) is None
    flip = lambda k: -1.0 if k > 0.7 else 1.0       # noqa: E731
    red, solved = sweep((A, lambda k: flip(k) * b(k), S, n))
    assert red.curve(ff, solved) is None
    drift = sp.diags(np.linspace(0.0, 0.2, n))                      # entries of the whole volume, another function of k
    red, solved = sweep((lambda k: (A(k) + np.exp(k) * drift * (abs(A(k)) > 0)).tocsc(), b, S, n))
    assert red.proj.whole and red.curve(ff, solved) is None


def test_curve_knows_the_lumped_elements():
    """A capacitor with its inductance: no law follows its admittance through the resonance (DC block: S off by 0.03),
    but it is known. Equal elements and resistors add no functions."""
    A, b, S, n = _resonant()
    cap = lambda k: 1j * k / (0.02 + 3j * (k - 0.75 ** 2 / k))                  # noqa: E731
    at = sp.diags(np.where(np.arange(n) % 50 == 7, 1.0, 0.0))
    model = (lambda k: (A(k) + cap(k) * at).tocsc(), b, S, n)
    red = ReducedSolver(None, tol=0.02)
    red.s_error = 1e-5
    ff, band = np.linspace(0.5, 1.0, 9) / _per_hz(), np.linspace(0.5, 1.0, 101) / _per_hz()
    order = red.outwards(ff)
    solved, ref = dict(zip(order, _solve_resonant(model, order, red))), _solve_resonant(model, band)
    assert np.abs(red.curve(band, solved)[0] - ref).max() > 0.05
    red.elements = (cap, lambda k: 1j * k / 50.0, lambda k: 3 * cap(k), cap)
    assert len(red._own(np.array([0.5, 0.7, 1.0]))) == 1
    S_band, _, far = red.curve(band, solved)
    assert np.abs(S_band - ref).max() < 5e-4 and far.max() < 5e-4


def test_laws_of_the_coefficients():
    """What the sweep interpolates between its solved frequencies: constants times k0 (ports, radiation), copper,
    the modes of a line with dispersion, a waveguide mode near its cutoff. One of the laws follows each."""
    from hertzon.solver.fast_sweep import LAWS, _follow
    k, at = np.linspace(1.0, 10.0, 9), np.linspace(1.0, 10.0, 91)
    for y, tol in ((lambda k: k, 1e-12), (lambda k: np.sqrt(k) * (1 + 0.1 / np.sqrt(k)), 1e-12),
                   (lambda k: k * (1 + 1e-3 * k ** 2 - 1e-6 * k ** 4), 1e-12), (lambda k: k ** 2 + 2 * k, 1e-12),
                   (lambda k: np.sqrt(k ** 2 - 0.8 ** 2), 1e-3)):
        miss = [np.abs(_follow(k, y(k)[:, None] + 0j, at, law)[:, 0] / y(at) - 1).max() for law in LAWS + (0.8,)]
        assert min(miss) < tol
    assert miss[-1] < 1e-12                                          # the cutoff is known


@pytest.mark.parametrize("loss, band", [(0.0, (0.3, 1.2)), (1e-4, (0.1, 1.4)), (0.0, (0.6, 0.9))])
def test_interpolating_sweep_checks_the_resonances(monkeypatch, loss, band):
    """The whole loop on very sharp resonances: every sweep point within the tolerance, from a fraction of the
    solutions that the rational function needed (39 and 63, and it was still off by 0.2)."""
    from types import SimpleNamespace
    from hertzon.solver import bridge as B
    model, calls = _resonant(copper=1e5 if band[0] == 0.6 else 0.0, loss=loss), []
    red = ReducedSolver(None, tol=0.02)
    red.s_error = 1e-5

    def solve_at(m, freqs, **kw):
        calls.extend(freqs)
        o = np.argsort(freqs)
        return np.array(freqs)[o], _solve_resonant(model, freqs, red)[o], None, None
    monkeypatch.setattr(B, "solve_at", solve_at)
    fr = np.linspace(*band, 301) / _per_hz()
    quiet = SimpleNamespace(plan=lambda *a: None, solved=lambda: None)
    part, errs = {}, []
    _, S = B.Bridge._interpolate(SimpleNamespace(m=None), "Sweep", fr, 250, 5e-3, list(np.linspace(fr[0], fr[-1], 5)),
                                 part, errs, 4, False, 1, quiet, None, basis=red)
    assert S is not None and np.abs(S - _solve_resonant(model, fr)).max() < 5e-3
    assert len(part) == len(calls) <= 25
    near = [np.abs(fr - f).min() / (fr[1] - fr[0]) for f in calls[5:]]
    assert np.sum(np.array(near) < 1e-6) > len(near) / 2             # checked at sweep points, where the field peaks


def test_products_of_mkl_and_numba_agree(monkeypatch):
    """Sparse products take MKL where PARDISO brings it, else the numba kernel (a Mac)."""
    from hertzon.solver import fast_sweep
    rng = np.random.default_rng(3)
    A = (sp.random(500, 320, density=0.02, random_state=3, format="csr") * (1 + 2j)).tocsr()
    X = rng.standard_normal((320, 37)) + 1j * rng.standard_normal((320, 37))
    ref = A @ X
    assert np.allclose(fast_sweep.spmm(A, X), ref, rtol=1e-13)
    monkeypatch.setattr(fast_sweep, "_mkl", lambda: None)
    assert np.allclose(fast_sweep.spmm(A, X), ref, rtol=1e-13)


def _direct_and_reduced(tmp_path, capfd, make, **sweep):
    """S of a Discrete sweep (every frequency factorized) and of this sweep, and the messages of the second."""
    import json
    from hertzon.solver import bridge as B
    sweep = dict(Distribution="Linear Count", **sweep)
    S = []
    for kind in ("Discrete", sweep.pop("SweepType")):
        p, d, st = make(dict(sweep, SweepType=kind))
        B.Bridge(p, d, st, tmp_path / kind).run()
        S.append(np.load(tmp_path / kind / "sparams_Sweep.npz")["S"])
    msgs = [json.loads(ln[len(B.TAG):]).get("msg", "") for ln in capfd.readouterr().out.splitlines()
            if ln.startswith(B.TAG)]
    return S[0], S[1], [m for m in msgs if "frequencies from a basis" in m]


@pytest.mark.parametrize("kind", ["Interpolating", "Fast"])
def test_sweep_continues_from_the_last_adaptive_pass(tmp_path, capfd, kind):
    """The sweeps start from the factorization and the solution of the last pass. For the S of an interpolating sweep
    they reach the whole band of a waveguide without another factorization; a Fast sweep, whose fields need a
    smaller residual, adds a few. S is that of a sweep that factorizes each frequency."""
    from test_waveguide_cutoff import _guide
    ref, S, msgs = _direct_and_reduced(tmp_path, capfd, lambda sw: _guide("10GHz", sw), SweepType=kind, Start="8GHz",
                                       Stop="12GHz", Count="9")
    assert np.abs(S - ref).max() < (1e-3 if kind == "Interpolating" else 1e-5)
    assert len(msgs) == 1
    assert int(msgs[0].split("': ")[1].split()[0]) <= (0 if kind == "Interpolating" else 4), msgs


def test_interpolating_sweep_needs_nine_solutions(tmp_path, capfd):
    """A waveguide, 21 sweep points: five start points and one check are enough (17 solutions before). Its cutoff far
    below the band says how the port mode changes with the frequency."""
    from test_waveguide_cutoff import _guide
    ref, S, msgs = _direct_and_reduced(tmp_path, capfd, lambda sw: _guide("10GHz", sw), SweepType="Interpolating",
                                       Start="8GHz", Stop="12GHz", Count="21")
    assert np.abs(S - ref).max() < 2e-5 and len(msgs) == 1
    assert len(np.load(tmp_path / "Interpolating" / "sparams_Sweep.npz")["solved"]) == 9


@pytest.mark.parametrize("kind", ["Interpolating", "Fast"])
def test_sweep_of_a_scanned_periodic_cell(tmp_path, capfd, kind):
    """Periodic boundaries with a phase shift: the matrix is reduced (no volume matrices of its pattern) and not
    symmetric."""
    from hertzon.model.design import Sweep
    from test_floquet import _cell_design

    def make(sw):
        p, d, st = _cell_design(theta="30deg")
        st.props.update(MaximumPasses="2", MinimumPasses="1")
        st.sweeps.append(Sweep("Sweep"))
        st.sweeps[0].props.update(sw)
        return p, d, st
    ref, S, msgs = _direct_and_reduced(tmp_path, capfd, make, SweepType=kind, Start="8GHz", Stop="12GHz", Count="9")
    assert np.abs(S - ref).max() < (1e-3 if kind == "Interpolating" else 1e-4)
    assert len(msgs) == 1
