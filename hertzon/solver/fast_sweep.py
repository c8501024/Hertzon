"""Frequency sweeps from a reduced basis: one factorization for a whole band, a few for a very wide one (the idea of
ALPS and of multi-point model order reduction).

A sweep starts with the factorization and the solution of the last adaptive pass (ModelSolver). Every frequency is
assembled exactly (materials, radiation boundaries, port modes and excitations), but instead of factorizing it, its
system is solved in a small basis V of field solutions (Galerkin projection, V^T A V y = V^T b, x = V y). The residual
of the full system says how good that solution is. When it is above the tolerance the basis is enriched with A0^-1 r,
one back substitution with the factorization at hand (a Krylov step of the preconditioned system), and the frequency
is solved again, as long as this is cheaper than a factorization (worth_enriching). Otherwise the frequency is
factorized in place of the last one, and its solution and the first derivatives of it join the basis: another
expansion point. So there is never more than one factorization in memory, and every solution meets the tolerance.
The frequencies are solved from the factorized one outwards: each then lies next to solutions that the basis holds.

The Fast sweep solves every sweep point this way and keeps its S-parameters and fields. The interpolating sweep solves
its start and check points, of which it only needs S: with a symmetric matrix the error of S is quadratic in the
residual, so a much larger residual is enough there, and the sweep estimates the error of S (ReducedSolver._s_error).
S between these points comes from the same reduced system (ReducedSolver.curve)."""
from __future__ import annotations

import ctypes
import functools
import time
import warnings
from contextlib import contextmanager

import numpy as np
import scipy.sparse as sp
from scipy.linalg import qr

try:
    from numba import njit, prange
except Exception:  # noqa: BLE001
    njit = None

if njit is not None:
    @njit(cache=True, nogil=True, parallel=True)
    def _csr_matmat(indptr, indices, data, X, Y):  # pragma: no cover - compiled
        """Y = A X for a CSR matrix A and a row-major block X, rows in parallel."""
        m = X.shape[1]
        for i in prange(indptr.shape[0] - 1):
            for j in range(m):
                Y[i, j] = 0.0
            for k in range(indptr[i], indptr[i + 1]):
                c = indices[k]
                v = data[k]
                for j in range(m):
                    Y[i, j] += v * X[c, j]


    @njit(cache=True, nogil=True, parallel=True, fastmath={"contract", "reassoc", "nsz"})
    def _rest_mark(indptr, a, p, q, t, mark):  # pragma: no cover - compiled
        """Marks the entries of a - p - t q that are more than rounding, and returns how many were not marked yet. Most
        rows have none: their largest excess over the rounding, which the compiler vectorizes, comes first."""
        new = 0
        for i in prange(indptr.shape[0] - 1):
            w = 0.0
            for k in range(indptr[i], indptr[i + 1]):
                u = a[k].real - p[k].real - t * q[k].real
                v = a[k].imag - p[k].imag - t * q[k].imag
                big = p[k].real ** 2 + p[k].imag ** 2 + t * t * (q[k].real ** 2 + q[k].imag ** 2)
                w = max(w, u * u + v * v - 1e-24 * big)
            if w > 0.0:
                for k in range(indptr[i], indptr[i + 1]):
                    r = a[k] - p[k] - t * q[k]
                    big = p[k].real ** 2 + p[k].imag ** 2 + t * t * (q[k].real ** 2 + q[k].imag ** 2)
                    if r.real ** 2 + r.imag ** 2 > 1e-24 * big and not mark[k]:
                        mark[k] = True
                        new += 1
        return new

    @njit(cache=True, nogil=True, parallel=True)
    def _rest_values(ptr, ix, pos, a, p, q, t, ur, uc, d):  # pragma: no cover - compiled
        """d = a - p - t q at the entries pos, in the units ur of their rows and uc of their columns (ix); returns the
        largest |d|^2."""
        top = 0.0
        for i in prange(ptr.shape[0] - 1):
            w = 0.0
            for k in range(ptr[i], ptr[i + 1]):
                e = pos[k]
                d[k] = (a[e] - p[e] - t * q[e]) / (ur[i] * uc[ix[k]])
                w = max(w, d[k].real ** 2 + d[k].imag ** 2)
            top = max(top, w)
        return top

    @njit(cache=True, nogil=True, parallel=True)
    def _rest_left(ptr, ix, pos, p, q, t, ur, uc, low, d):  # pragma: no cover - compiled
        """Sets what does not count in d to zero (|d|^2 below low, or rounding of the entries of the whole matrix) and
        returns how many entries are left."""
        left = 0
        for i in prange(ptr.shape[0] - 1):
            for k in range(ptr[i], ptr[i + 1]):
                e, v = pos[k], d[k].real ** 2 + d[k].imag ** 2
                big = p[e].real ** 2 + p[e].imag ** 2 + t * t * (q[e].real ** 2 + q[e].imag ** 2)
                if v > low and v * (ur[i] * uc[ix[k]]) ** 2 > 1e-24 * big:
                    left += 1
                else:
                    d[k] = 0.0
        return left


class _Complex(ctypes.Structure):
    _fields_ = [("re", ctypes.c_double), ("im", ctypes.c_double)]


class _General(ctypes.Structure):
    """MKL's description of a matrix without a structure of its own."""
    _fields_ = [("type", ctypes.c_int), ("mode", ctypes.c_int), ("diag", ctypes.c_int)]


@functools.lru_cache(maxsize=1)
def _mkl():
    """The MKL that EMerge loads for PARDISO, for its sparse products; None without it (a Mac)."""
    try:
        from emerge._emerge.solvers.pardiso import load_mkl
        mkl = load_mkl()
        ptr, i = ctypes.c_void_p, ctypes.c_int
        mkl.mkl_sparse_z_create_csr.argtypes = [ptr, i, i, i, ptr, ptr, ptr, ptr]
        mkl.mkl_sparse_z_mm.argtypes = [i, _Complex, ptr, _General, i, ptr, i, i, _Complex, ptr, i]
        mkl.mkl_sparse_destroy.argtypes = [ptr]
        mkl.MKL_Set_Num_Threads_Local.argtypes = [i]
        return mkl
    except Exception:  # noqa: BLE001
        return None


def _mkl_matmat(A, X: np.ndarray, Y: np.ndarray) -> bool:
    """Y = A X with MKL for a CSR matrix and row-major blocks: three to five times as fast as _csr_matmat. False
    when MKL is not there or refuses."""
    mkl = _mkl()
    if mkl is None or A.indices.dtype != np.int32 or A.indptr.dtype != np.int32:
        return False
    from numba import get_num_threads
    at = lambda a: a.ctypes.data                            # noqa: E731
    h, m = ctypes.c_void_p(), X.shape[1]
    if mkl.mkl_sparse_z_create_csr(ctypes.byref(h), 0, *A.shape, at(A.indptr), at(A.indptr) + 4, at(A.indices),
                                   at(A.data)):
        return False
    threads = mkl.MKL_Set_Num_Threads_Local(get_num_threads())      # the cores of the setup, for this thread only
    try:
        # 10: A itself (not its transpose), 101: row major
        return mkl.mkl_sparse_z_mm(10, _Complex(1.0, 0.0), h, _General(20, 40, 50), 101, at(X), m, m,
                                   _Complex(0.0, 0.0), at(Y), m) == 0
    finally:
        mkl.MKL_Set_Num_Threads_Local(threads)
        mkl.mkl_sparse_destroy(h)


def spmm(A, X: np.ndarray, out: np.ndarray | None = None, chunk: int = 32) -> np.ndarray:
    """A @ X for a sparse CSR matrix and a dense block on all cores (MKL, without it numba; scipy's product runs on
    one core: half the time of a fast sweep with 11 ports went there), written into `out` when given. X is taken in
    chunks of columns, each copied row-major, so the copy stays small."""
    m = X.shape[1]
    if out is None:
        out = np.empty((A.shape[0], m), dtype=np.complex128, order="F")
    if njit is None or not m or A.format != "csr" or A.dtype != np.complex128:
        out[:, :] = A @ X
        return out
    for j0 in range(0, m, chunk):
        Xc = np.ascontiguousarray(X[:, j0:j0 + chunk], dtype=np.complex128)
        Yc = np.empty((A.shape[0], Xc.shape[1]), dtype=np.complex128)
        if not _mkl_matmat(A, Xc, Yc):
            _csr_matmat(A.indptr, A.indices, A.data, Xc, Yc)
        out[:, j0:j0 + Xc.shape[1]] = Yc
    return out


class _Factor:
    """Factorization of the centre matrix, reused for many right-hand sides: PARDISO; without it (a Mac) SPARTA on the
    CPU, else Apple Accelerate; SuperLU as the last resort.

    EMerge's PARDISO interface factorizes the complex symmetric FEM matrix as LDL^T on its upper triangle (as in
    the main solve, about half the factor memory of LU), a matrix that is not symmetric as LU. All right-hand
    sides of a call are solved in one call (nrhs > 1) with every solver: one call per column costs several times more.
    SPARTA and Accelerate factor a complex symmetric matrix as LDL^T as well (Accelerate on macOS 26 and newer, LU
    before)."""

    def __init__(self, A, symmetric: bool = False, ids: np.ndarray | None = None):
        """symmetric: A is known to be complex symmetric (its CSC arrays are its CSR arrays then). ids: factorize
        these rows and columns of A."""
        if ids is not None:
            from emerge._emerge.mth.csc_submatrix import csc_submatrix
            A = csc_submatrix(A, ids)
        self.A = A = _rows(A, symmetric)
        self.kind = ""
        self.times = (0.0, 0.0)             # seconds of PARDISO's symbolic and numeric factorization
        self._p = None
        self._lu = None
        U = None
        try:
            from emerge._emerge.solvers import pardiso as PI
            p = PI.PardisoInterface()
            # EMerge factorizes a complex symmetric matrix as LDL^T on its upper triangle, any other one as LU
            t0 = time.perf_counter()
            if symmetric:
                # the triangle in one parallel pass (with its own test of the symmetry): EMerge's comparison with
                # the transpose and scipy's triangle took a sixth of the factorization. PARDISO needs nothing else
                # of the matrix, so its memory goes back before the factorization takes its own.
                from .fast_assembly import upper_symmetric
                U = upper_symmetric(A)
                if U is not None and hasattr(p, "_upper_source"):
                    p._is_symmetric = lambda _A: True
                    self.A = A = p._upper = p._upper_source = U
            ok = p.symbolic(self.A) == 0
            t1 = time.perf_counter()
            if ok and p.numeric(self.A) == 0:
                self._p, self.kind = p, "LDL^T" if p.symmetric else "LU"
                self.times = (t1 - t0, time.perf_counter() - t1)
                from .fast_assembly import _record_factor
                _record_factor(p, self.A.shape[0], "complex symmetric (LDLT)" if p.symmetric else "unsymmetric (LU)")
            else:
                p.clear_memory()
        except Exception:  # noqa: BLE001
            self._p = None
        if self._p is None and U is not None:
            self.A = (U + sp.triu(U, 1).T).tocsr()      # the other solvers take the whole matrix
        self._acc = self._sp = self._sp_sym = None
        if self._p is None:
            # without PARDISO (a Mac): SPARTA on the CPU where it is installed, else Apple Accelerate
            self._sparta() or self._accelerate()
        if self._p is None and self._acc is None and self._sp is None:
            from scipy.sparse.linalg import splu
            self._lu = splu(self.A.tocsc())
            self.kind = "SuperLU"

    def _symmetric(self) -> bool:
        d = self.A - self.A.T
        return d.nnz == 0 or abs(d).max() <= 1e-12 * abs(self.A).max()

    def _accelerate(self) -> bool:
        """Apple Accelerate through EMerge's AASDS interface: LDL^T for a complex symmetric matrix where macOS
        offers it (26 and newer), else LU."""
        try:
            from emerge._emerge.solvers.aasds import AVAILABLE, AASDSInterface
            if not AVAILABLE:
                return False
            A = self.A.tocsc()
            acc = AASDSInterface()
            acc._csym = self._symmetric()
            with warnings.catch_warnings():     # macOS < 26 falls back to LU, which is what we want there
                warnings.simplefilter("ignore", RuntimeWarning)
                acc.analyse(A)
                acc.factorize(A)
            self._acc = acc
            fac = getattr(acc._solver, "_active_factor_type", None)
            self.kind = "Accelerate " + ("LDL^T" if fac is not None and fac < 40 else "LU")
            return True
        except Exception:  # noqa: BLE001
            self._acc = None
            return False

    def _sparta(self) -> bool:
        """SPARTA on the CPU (double precision), LDL^T for a complex symmetric matrix."""
        try:
            from . import sparta_setup
            if not sparta_setup.installed_version():
                return False
            import sparta
            mtype = sparta.MatrixType.COMPLEX_SYMMETRIC if self._symmetric() \
                else sparta.MatrixType.COMPLEX_STRUCTURALLY_SYMMETRIC
            kw = dict(force_cpu=True, hybrid=False, mtype=mtype, ordering=sparta.Ordering.SCALPEL,
                      refinement_steps=0)
            A = self.A.tocsc()
            self._sp_sym = sparta.analyze(A, **kw)
            self._sp = self._sp_sym.factorize(A, **kw)
            self.kind = "SPARTA (CPU)"
            return True
        except Exception:  # noqa: BLE001
            self._sp = self._sp_sym = None
            return False

    def solve(self, B: np.ndarray) -> np.ndarray:
        B = np.asarray(B, dtype=np.complex128)
        if B.ndim == 1:
            B = B[:, None]
        if self._lu is not None:
            return self._lu.solve(B)
        if self._acc is not None:           # all columns in one Accelerate solve
            x = np.asarray(self._acc.solve(np.asfortranarray(B))[0])
            return x.reshape(B.shape)
        if self._sp is not None:
            return np.asarray(self._sp.solve_many(B)).reshape(B.shape)
        try:
            return self._block(B)
        except Exception:  # noqa: BLE001
            pass
        out = np.empty_like(B)
        for i in range(B.shape[1]):
            x, err = self._p.solve(self.A, np.ascontiguousarray(B[:, i]))
            if err != 0:
                raise RuntimeError(f"PARDISO error {err}")
            out[:, i] = x
        return out

    @property
    def at_once(self) -> int:
        """Columns for one call of solve. PARDISO copies them, and more at once are not faster."""
        return COLUMNS if self._p is not None else 10 ** 6

    def _block(self, B: np.ndarray) -> np.ndarray:
        """All columns of B in one PARDISO solve (phase 33 with nrhs columns, column major)."""
        from emerge._emerge.solvers import pardiso as PI
        p = self._p
        p._configure(self.A)
        # 0: PARDISO refines (two steps) only after it had to perturb a pivot. EMerge's two steps on every
        # solve take three times as long and leave the same residual (5e-13 both, 157k unknowns).
        p.IPARM[7] = 0
        if not p.complex:
            raise TypeError("complex matrix expected")
        M = p._prepare_A(self.A)            # the upper triangle on the LDL^T path, else A itself
        Bf = np.asfortranarray(B)
        X = np.zeros_like(Bf, order="F")
        if p.IPARM[34] == 1:                # zero-based indices
            ia = np.ascontiguousarray(M.indptr, dtype=np.int32)
            ja = np.ascontiguousarray(M.indices, dtype=np.int32)
        else:
            ia = (M.indptr + 1).astype(np.int32)
            ja = (M.indices + 1).astype(np.int32)
        err = ctypes.c_int32(0)
        p._pardiso_interface(
            p.PT.ctypes.data_as(ctypes.POINTER(PI.PT_A)), PI.c_int(1), PI.c_int(1), PI.c_int(p.MATRIX_TYPE.value),
            PI.c_int(PI.PARDISOPhase.NUMERIC_SOLVE.value), PI.c_int(M.shape[0]), M.data.ctypes.data_as(PI.CPX16_P),
            ia.ctypes.data_as(PI.CINT32_P), ja.ctypes.data_as(PI.CINT32_P), p.PERM.ctypes.data_as(PI.CINT32_P),
            PI.c_int(Bf.shape[1]), p.IPARM.ctypes.data_as(PI.CINT32_P), PI.c_int(p.message_level),
            Bf.ctypes.data_as(PI.CPX16_P), X.ctypes.data_as(PI.CPX16_P), ctypes.byref(err))
        if err.value != 0:
            raise RuntimeError(f"PARDISO error {err.value}")
        return X

    def close(self) -> None:
        if self._p is not None:
            try:
                self._p.clear_memory()
            except Exception:  # noqa: BLE001
                pass
        for obj in (self._acc, self._sp, self._sp_sym):
            if obj is not None:
                try:
                    obj.destroy()
                except Exception:  # noqa: BLE001
                    pass
        self._p = self._lu = self._acc = self._sp = self._sp_sym = self.A = None


class _Columns:
    """A column-major block of vectors that grows to the right. With a capacity (the memory limit) its pages are
    only taken when columns are written; without one it doubles, so it is rarely copied."""

    def __init__(self, n: int, capacity: int | None = None):
        self.n = n
        self.k = 0
        self._a = np.empty((n, capacity or 16), dtype=np.complex128, order="F")

    @property
    def view(self) -> np.ndarray:
        return self._a[:, :self.k]

    def room_for(self, m: int) -> np.ndarray:
        """Columns for m more vectors, to be filled by the caller (they count from now on)."""
        k, self.k = self.k, self.k + m
        if self.k > self._a.shape[1]:
            a = np.empty((self._a.shape[0], max(self.k, 2 * self._a.shape[1])), dtype=np.complex128, order="F")
            a[:, :k] = self._a[:, :k]
            self._a = a
        return self._a[:, k:self.k]

    def combine(self, Q: np.ndarray) -> None:
        """The columns become their combinations Q (not more than they are), in place."""
        a, r = self._a, Q.shape[1]
        for i in range(0, self.n, 4096):
            a[i:i + 4096, :r] = a[i:i + 4096, :self.k] @ Q
        self.k = r


# Blocks of one vector for every port are the memory of a sweep next to the factorization and the basis, so nothing here
# copies a whole one: a solve with the factorization and a product for the residual take this many columns at a time,
# the products of two blocks this many rows.
COLUMNS = 8
ROWS = 65536


def _norms(X: np.ndarray) -> np.ndarray:
    """The lengths of the columns (numpy's norm of all of them at once makes two copies)."""
    return np.array([np.linalg.norm(X[:, j]) for j in range(X.shape[1])])


def _front(W: np.ndarray, X: np.ndarray) -> np.ndarray:
    """The first columns of the block W, which become X."""
    W[:, :X.shape[1]] = X
    return W[:, :X.shape[1]]


def _left(L: np.ndarray, R: np.ndarray, symmetric: bool) -> np.ndarray:
    """L^T R, the projection from the left: L^T keeps the reduced system of a complex symmetric matrix symmetric, a
    matrix that is not (periodic boundaries with a phase shift) gets L^H."""
    if symmetric:
        return L.T @ R
    G = np.zeros((R.shape[1], L.shape[1]), dtype=np.complex128)
    for i in range(0, len(L), ROWS):
        G += R[i:i + ROWS].conj().T @ L[i:i + ROWS]         # R is the narrow block: the one to conjugate
    return G.conj().T


def _grown(G: np.ndarray, M, L: np.ndarray, R: np.ndarray, symmetric: bool) -> np.ndarray:
    """L^T M R for blocks that got more columns, from the same G of the columns before (L = R = V for a matrix M of
    the whole system, its rows and columns that M uses for a compressed one). The products with the new columns are
    computed and dropped: kept for all columns (M V next to V) they took more memory than the basis."""
    k, r = G.shape[0], R.shape[1]
    if r == k:
        return G
    H = np.empty((r, r), dtype=np.complex128)
    if k:
        H[:k, :k] = G
    for j in range(k, r, COLUMNS):
        new = slice(j, min(j + COLUMNS, r))
        H[:, new] = _left(L, spmm(M, R[:, new]), symmetric)
        if k and not symmetric:
            H[new, :k] = (M.T @ L[:, new].conj()).T @ R[:, :k]
    if k and symmetric:
        H[k:, :k] = H[:k, k:].T                             # the new rows are the new columns
    return H


_NONE = np.zeros((0, 0), dtype=np.complex128)


def _same(a: np.ndarray, b: np.ndarray) -> bool:
    return a.ctypes.data == b.ctypes.data or np.array_equal(a, b)


# D(f), what the matrix A(f) of a sweep has besides P + t Q (_Projection): entries of which the parts so far leave more
# than this share go into another part. There are at most this many parts, with no more entries together than A.
PART_TOL, MAX_PARTS = 1e-7, 24


class _Part:
    """One of the matrices whose combination is D(f) (_Projection): M on the rows and columns of D; at: which entries
    of D it has, None: all of them. It is what the parts before it left of D at one frequency."""

    def __init__(self, M, at: np.ndarray | None):
        self.M, self.at = M, at
        self.tell = self.weight = None

    def take(self, d: np.ndarray) -> complex:
        """Its coefficient in D, which becomes D without it. Most of its entries have changed by one factor since the
        part was made: those of one material or one kind of boundary. With this factor as the coefficient nothing is
        left of them, and the next part is small. The entries that tell it stay the same, so the coefficient is a
        linear function of D(f), and as smooth."""
        m = self.M.data
        if self.tell is None:
            i = np.arange(0, len(m), len(m) // 20000 + 1)
            size = np.abs(m[i])
            i = i[size > 1e-3 * size.max()]
            factor = d[i if self.at is None else self.at[i]] / m[i]
            _, which, count = np.unique(np.round(factor / (1e-5 * (np.abs(factor).mean() or 1.0))),
                                        return_inverse=True, return_counts=True)
            i = i[which.reshape(-1) == np.argmax(count)]
            self.tell = i if self.at is None else self.at[i]
            self.weight = m[i].conj() / np.vdot(m[i], m[i]).real
        c = complex(self.weight @ d[self.tell])
        if self.at is None:
            for i in range(0, len(m), 65536):
                d[i:i + 65536] -= c * m[i:i + 65536]
        else:
            d[self.at] -= c * m
        return c


class _Projection:
    """V^T A(f) V for a basis V that grows, at one sweep frequency after the other.

    Inside the volumes an entry of the FEM matrix is E - k0^2 B. Where the materials do not change with frequency,
    A(f) = P + t Q, with two fixed matrices and t from the frequency; only the entries of ports, radiation
    boundaries, lossy metal and dispersive materials do not follow. Their rest D(f) is taken from the assembled
    matrix of every frequency (_rest_mark finds all that is more than rounding). Its entries are constants times a few
    functions of the frequency, such as k0 at a radiation boundary or a lumped port and about sqrt(k0) on copper, so D
    is a combination of a few matrices, the `parts`, with the coefficients c(f). Its entries on copper are 10^5 times as
    large as those of a port or a radiation boundary, and the field there as much smaller, so each row and column of D
    is measured by its own size (`unit`). The projections of P, Q and the parts are kept, and a new frequency only needs
    its coefficients. The full product with every matrix took a quarter of a sweep (coupler, 157k unknowns, 60 vectors:
    0.5 s per frequency; D has 6 % of the entries there).

    P and Q are E and B where the assembler keeps them on the pattern of A (`volume`), which takes no memory here.
    For another matrix (a dispersive material, or reduced by periodic boundaries) they are the matrix of the first
    frequency and the difference to the second one. The entries inside a dispersive substrate all follow one function,
    so one part has them and the others stay small (patch array: 11 of 24 million entries; orthogonal parts had all of
    them, 180 MB each). Where D holds more than half of the entries, or the frequency is not known, A(f) V is computed
    in full."""

    def __init__(self, n: int, volume=None):
        self.n = n
        self.volume = volume                # A (CSR) -> the data of (E, B) on its pattern, or None
        self.P = self.Q = None              # CSR matrices
        self.k2 = self.dk2 = 0.0            # t = (k0^2 - k2) / dk2
        self.whole = njit is None           # the full product at every frequency
        self.mark: np.ndarray | None = None         # which entries of A are in D
        self.pos: np.ndarray | None = None          # where they are in A.data
        self.rows = self.cols = None        # the rows and columns that have any
        self.unit: tuple = ()               # the size of D in each of them (square roots)
        self.parts: list[_Part] = []
        self.top = 0.0                      # the largest |D|^2 in these units so far
        self.clear()

    def clear(self) -> None:
        """The basis starts again; the matrices stay."""
        self.G0 = self.G1 = self.G = _NONE
        self.Gk = [_NONE] * len(self.parts)
        self._at: list = []                 # V on the rows and on the columns of D, times their units

    def combine(self, V: np.ndarray, Q: np.ndarray) -> None:
        """The basis V becomes V Q."""
        if self.P is not None:
            self.grow(V)
        L = Q.T if self.symmetric else Q.conj().T
        self.G0, self.G1, self.G, *self.Gk = (L @ G @ Q if len(G) == len(Q) else _NONE
                                              for G in (self.G0, self.G1, self.G, *self.Gk))
        for at in self._at:
            at.combine(Q)

    def scale(self, k0):
        """t(f), at any frequency."""
        return (np.real(k0) ** 2 - self.k2) / self.dk2

    def frequency(self, A, k0: float | None, symmetric: bool) -> None:
        """A (CSR, sorted indices) at the next frequency."""
        self.A, self.symmetric = A, symmetric
        self.t, self.c, self.left = None, np.zeros(0, complex), None    # t None: the full product at this frequency
        self.G = _NONE                      # V^T A(f) V, or that of what the parts leave of D(f)
        if self.whole or k0 is None:
            return
        k2 = float(np.real(k0)) ** 2
        if self.P is None:
            vol = self.volume(A) if self.volume is not None else None
            if vol is not None:
                self.P, self.Q = self._like(A, vol[0]), self._like(A, vol[1])
                self.k2, self.dk2 = 0.0, -1.0
            else:
                self.P, self.k2, self.t = self._like(A, A.data), k2, 0.0
                return
        elif not (A.nnz == self.P.nnz and _same(A.indptr, self.P.indptr) and _same(A.indices, self.P.indices)):
            self._give_up()
            return
        if self.Q is not None:
            self.t = (k2 - self.k2) / self.dk2
            self._rest()
        elif abs(k2 - self.k2) > 1e-9 * abs(self.k2):
            self.Q = self._like(A, A.data - self.P.data)
            self.dk2, self.t = k2 - self.k2, 1.0
        elif np.array_equal(A.data, self.P.data):
            self.t = 0.0                    # the first frequency again (that of the last adaptive pass)

    def solved(self) -> None:
        """The frequency is done: its matrix goes before the next one is assembled."""
        self.A = self.left = None

    @staticmethod
    def _like(A, data: np.ndarray):
        """A matrix with these values on the pattern of A (read-only, like E and B: one compiled kernel for both)."""
        data = data.view()
        data.flags.writeable = False
        return sp.csr_matrix((data, A.indices, A.indptr), shape=A.shape, copy=False)

    def _give_up(self) -> None:
        """From here on the full product: the split does not pay (or the pattern of the matrix changed)."""
        self.whole, self.t = True, None
        self.P = self.Q = self.mark = self.pos = self._ix = None
        self.parts = []
        self.clear()

    def _rest(self) -> None:
        """D = A - P - t Q as a combination of the parts; what they leave of it is the next part."""
        A, p, q = self.A, self.P.data, self.Q.data
        if self.mark is None:
            self.mark = np.zeros(A.nnz, dtype=bool)
        if _rest_mark(A.indptr, A.data, p, q, self.t, self.mark):
            self._entries()
        if self.pos is None or self.whole:
            return
        d, top = self._values()
        self.top = max(self.top, top)
        c, left = [part.take(d) for part in self.parts], len(d)
        if self.parts:
            left = _rest_left(self._ptr, self._ix, self.pos, p, q, self.t, *self.unit, PART_TOL ** 2 * self.top, d)
        if left:
            at = None if left > 0.5 * len(d) else np.flatnonzero(d)
            M = self._matrix(d if at is None else d[at], at)
            if len(self.parts) < MAX_PARTS and M.nnz + sum(part.M.nnz for part in self.parts) <= A.nnz:
                self.parts.append(_Part(M, at))
                self.Gk.append(_NONE)
                c.append(1.0)
            else:
                self.left = M
        self.c = np.array(c)

    def _entries(self) -> None:
        """The marked entries are those of D from here on. They belong to the same materials, ports and boundaries at
        every frequency; only one that came close to zero at the first frequencies may join later."""
        A, was = self.A, (self.pos, self.rows, self.cols, self.unit)
        pos = np.flatnonzero(self.mark)
        if len(pos) > 0.5 * A.nnz:
            self._give_up()
            return
        kind = A.indptr.dtype               # 32 bits where they will do
        self.pos = pos = pos.astype(kind)
        ptr, ix = np.searchsorted(pos, A.indptr).astype(kind), A.indices[pos]
        row, col = np.diff(ptr) > 0, np.zeros(self.n, dtype=bool)
        col[ix] = True
        if self.symmetric:
            row = col = row | col           # one list, and V on it once
        self.rows, self.cols = np.flatnonzero(row), np.flatnonzero(col)
        self._ix, self._ptr = (np.cumsum(col) - 1)[ix].astype(kind), np.r_[ptr[self.rows], ptr[-1]]
        self._at = []
        # the units: square roots of the largest entry; rows and columns from before keep theirs, as the parts do
        self.unit = np.ones(len(self.rows)), np.ones(len(self.cols))
        size = np.abs(self._values()[0])
        ur, uc, some = np.zeros(len(self.rows)), np.zeros(len(self.cols)), np.diff(self._ptr) > 0
        ur[some] = np.maximum.reduceat(size, self._ptr[:-1][some])
        np.maximum.at(uc, self._ix, size)
        if self.symmetric:
            ur = uc = np.maximum(ur, uc)
        self.unit = np.sqrt(ur), np.sqrt(uc)
        if was[0] is None:
            return
        for u, ix, had, uh in zip(self.unit, (self.rows, self.cols), was[1:3], was[3]):
            u[np.searchsorted(ix, had)] = uh
        before = np.zeros(A.nnz, dtype=bool)
        before[was[0]] = True
        now = np.flatnonzero(before[pos])   # where the entries from before are
        for part in self.parts:
            part.tell = None if part.tell is None else now[part.tell]
            if part.at is None:
                d = np.zeros(len(pos), dtype=np.complex128)
                d[now] = part.M.data
            else:
                part.at, d = now[part.at], part.M.data
            part.M = self._matrix(d, part.at)

    def _values(self) -> tuple[np.ndarray, float]:
        """D on its entries, in its units, and the largest |D|^2 in them."""
        d = np.empty(len(self.pos), dtype=np.complex128)
        return d, _rest_values(self._ptr, self._ix, self.pos, self.A.data, self.P.data, self.Q.data, self.t,
                               *self.unit, d)

    def _matrix(self, d: np.ndarray, at: np.ndarray | None):
        """The entries `at` of D (None: all) with these values, on the rows and columns of D."""
        ix, ptr = (self._ix, self._ptr) if at is None else (
            self._ix[at], np.searchsorted(at, self._ptr).astype(self._ptr.dtype))
        return sp.csr_matrix((d, ix, ptr), shape=(len(self.rows), len(self.cols)), copy=False)

    def grow(self, V: np.ndarray) -> None:
        """The projections of P, Q and the parts for the columns that V got since."""
        sym = self.symmetric
        self.G0 = _grown(self.G0, self.P, V, V, sym)
        if self.Q is not None:
            self.G1 = _grown(self.G1, self.Q, V, V, sym)
        if self.parts:
            L, R = self._ends(V)
            self.Gk = [_grown(g, part.M, L, R, sym) for g, part in zip(self.Gk, self.parts)]

    def matrix(self, V: np.ndarray) -> np.ndarray:
        """V^T A(f) V."""
        if self.t is None:
            self.G = _grown(self.G, self.A, V, V, self.symmetric)
            return self.G
        self.grow(V)
        G = self.G0 + self.t * self.G1 if self.t else self.G0.copy()
        for c, g in zip(self.c, self.Gk):
            G += c * g
        if self.left is not None:
            self.G = _grown(self.G, self.left, *self._ends(V), self.symmetric)
            G += self.G
        return G

    def at(self, k0: np.ndarray, c: np.ndarray) -> np.ndarray:
        """V^T A(f) V at several frequencies, for the coefficients c (frequency x part) and the V of the last `grow`."""
        G = self.G0 + np.multiply.outer(self.scale(k0), self.G1)
        for ci, g in zip(c.T, self.Gk):
            G += np.multiply.outer(ci, g)
        return G

    def _ends(self, V: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """V on the rows and on the columns of D (the same for a symmetric matrix) in their units; only the columns
        that V got since are taken."""
        sides = list(zip((self.rows, self.cols), self.unit))[:1 if self.symmetric else 2]
        self._at = self._at or [_Columns(len(ix)) for ix, _ in sides]
        for at, (ix, u) in zip(self._at, sides):
            if at.k < V.shape[1]:
                at.room_for(V.shape[1] - at.k)[:] = V[ix, at.k:] * u[:, None]
        return self._at[0].view, self._at[-1].view


# How the coefficients of a sweep may depend on the frequency (ReducedSolver.curve): powers of k0, the most important
# first. Ports and radiation boundaries go as k0, copper as sqrt(k0) and its series in the skin depth, the modes of a
# line as k0 (1 + a k0^2 + ...), and a matrix split by two of its frequencies (_Projection) has a share of k0^2.
# 0.0: polynomials of log k0; another number: of sqrt(k0^2 - kc^2), for waveguide modes with the cutoff kc.
LAWS = ((1, 0.5, 0, -1, 2, -2, 1.5), (1, 0.5, 3, 0, 5, 2, -1), (2, 1, 0, 0.5, -1, 1.5, -2), 0.0)


def _follow(k: np.ndarray, y: np.ndarray, at: np.ndarray, law, own=()) -> np.ndarray:
    """The rows of y, at the wave numbers k, for the wave numbers `at`: least squares (of the relative error, as all
    of them grow with k) with the functions of a law, one fewer than there are samples and seven at most; own: functions
    of k that come first (of lumped elements)."""
    n = min(len(k) - 1 - len(own), 7)
    if isinstance(law, tuple):
        F, G = ([(x / k.max()) ** float(e) for e in law[:max(n, 0)]] for x in (k, at))
    else:
        u, v = (np.sqrt(np.abs(x ** 2 - law ** 2)) if law else np.log(x) for x in (k, at))
        mid, half = 0.5 * (u.max() + u.min()), 0.5 * (u.max() - u.min())
        F, G = (list(np.polynomial.chebyshev.chebvander((x - mid) / half, max(n, 1) - 1).T) for x in (u, v))
    F, G = (np.stack([g(x) for g in own] + f, axis=1) for x, f in ((k, F), (at, G)))
    size = np.abs(F).max(axis=0)
    return G / size @ np.linalg.lstsq(F / size / k[:, None], y / k[:, None], rcond=1e-12)[0]


def _rows(A, symmetric: bool):
    """The CSC matrix A as CSR with sorted indices. The arrays of a symmetric one are its CSR arrays."""
    if symmetric and A.format == "csc":
        A = sp.csr_matrix((A.data, A.indices, A.indptr), shape=A.shape, copy=False)
    else:
        A = A.tocsr()
    if not A.has_sorted_indices:
        A = A.sorted_indices()
    if A.dtype != np.complex128:
        A = A.astype(np.complex128)
    return A


# What the steps of a sweep take, in solutions of one right hand side with a factorization (157k to 391k unknowns):
# a factorization, and for each right hand side an enrichment (the solution, three sparse products, orthogonalization
# and projection).
FACTOR_COST = 40
ENRICH_COST = 3
C0 = 299792458.0
# ReducedSolver.curve: S of the solved frequencies differs from b^T x by less than this (it is some 1e-4)
CURVE_REST = 0.02
# The error of S in the solutions of a reduced basis, in multiples of the sum in ReducedSolver._s_error
S_ERROR_FACTOR = 5.0
# Derivatives of the solution that join the basis with a new factorization, at most (ReducedSolver._moments). With two,
# a stub filter swept over a 19:1 band took 5 % longer.
MOMENTS = 3
# The basis of a small model may take half a gigabyte more than the adaptive passes did (bytes)
SWEEP_MEMORY = 5e8


def worth_enriching(m: int, it: int, first: float, best: float, tol: float, slow: bool = False) -> bool:
    """Whether the next enrichments (m right hand sides) are cheaper than factorizing the frequency: from the residual
    before the `it` enrichments so far and the best one since. The first three show how fast the residual falls;
    until then a third per step is assumed, or three quarters where enrichments were too slow before (slow)."""
    rate = (best / first) ** (1.0 / it) if it >= 3 else 0.75 if slow else 1.0 / 3.0
    if rate >= 1.0:
        return False
    left = max(1.0, np.log(tol / best) / np.log(rate))
    budget = FACTOR_COST + ENRICH_COST * m                  # the factorized solution joins the basis as well
    return left * ENRICH_COST * m <= budget and (it + 1) * ENRICH_COST * m <= 2 * budget


class ReducedSolver:
    """Stands in for EMerge's SolveRoutine.solve during a fast or an interpolating sweep."""

    def __init__(self, direct_solve, tol: float = 1e-4, n_freqs: int = 1,
                 room=None, n_tets: int = 0, keep_fields: bool = True):
        self.direct = direct_solve           # EMerge's own solve (A, b, solve_ids, ...) -> (x, report)
        self.tol = tol
        self.n_freqs = n_freqs               # frequencies of the sweep (their solutions are kept)
        self.room = room                     # () -> bytes this process may still grow by, None: no limit
        self.n_tets = n_tets                 # tetrahedra of the mesh (per frequency EMerge keeps data on each)
        self.keep_fields = keep_fields       # EMerge keeps the fields of every frequency (bridge.keep_fields)
        self.s_error = 0.0                   # only S of the solutions is used, with this error (interpolating sweep)
        self._scale: np.ndarray | None = None       # the unit of S in b^T x / k0 of every port (_s_error)
        self.found: list = []                       # the solutions of the sweep so far, in the basis
        self.samples: dict[float, tuple] = {}       # frequency (Hz) -> what `curve` needs of its solution
        self.elements: tuple = ()                   # the lumped elements in the matrix, as functions of k0
        self.fresh = False                   # every frequency is factorized (an adaptive pass)
        self.max_basis: int | None = None    # basis vectors that fit in memory (set after the first solve)
        self.n_restart = 0
        self._limited = False                # _set_max_basis was asked
        self._cols: _Columns | None = None   # the basis
        self.proj: _Projection | None = None
        self.ids: np.ndarray | None = None   # the unknowns; fixed: the other rows of the matrix
        self.fixed: np.ndarray | None = None
        self.fac: _Factor | None = None
        self.f0 = 0.0                        # its frequency (Hz)
        self.slow = np.inf                   # the smallest distance in k0^2 that enrichments did not bridge
        self.n_direct = 0
        self.n_reduced = 0
        self.n_enrich = 0
        self.worst = self.worst_s = 0.0
        self.t_fact = 0.0
        self.t_solve = 0.0

    # basis ---------------------------------------------------------------------------------------
    @property
    def V(self) -> np.ndarray | None:
        """Orthonormal basis on the solve dofs."""
        return self._cols.view if self._cols is not None and self._cols.k else None

    def _add(self, X: np.ndarray) -> int:
        """Orthonormalize the columns of X against the basis and each other and append the new directions:
        block Gram-Schmidt against the basis (again where a column lost most of its length: what is left of it is
        not orthogonal to rounding then), then a QR factorization of the block. Columns that are in the basis
        already, or depend on others of the block, are dropped. All of it in the place of the new columns in the basis:
        with many ports every copy of them counts."""
        X = X[:, None] if X.ndim == 1 else X
        n0 = _norms(X)
        good = n0 > 0
        if not good.any():
            return 0
        if self._cols is None:
            self._cols = _Columns(len(X), self._capacity(X.shape[1]))
        k = self._cols.k
        W = self._cols.room_for(int(good.sum()))
        W[:] = X if good.all() else X[:, good]
        V, n0 = self._cols.view[:, :k], n0[good]
        before = n0
        for _ in range(3 if k else 0):
            C = _left(V, W, False)
            for i in range(0, len(W), ROWS):
                W[i:i + ROWS] -= V[i:i + ROWS] @ C
            after = _norms(W)
            good = after > 1e-10 * n0
            settled = np.all(after[good] > 0.5 * before[good])
            W, n0, before = _front(W, W[:, good]) if not good.all() else W, n0[good], after[good]
            if settled:
                break
        while W.shape[1]:
            Q, R = qr(W, overwrite_a=True, mode="economic", check_finite=False)
            good = np.abs(np.diag(R)) > 1e-10 * n0
            if good.all():
                if Q.ctypes.data != W.ctypes.data:
                    W[:] = Q
                break
            W, n0 = _front(W, Q @ R[:, good]), n0[good]     # the good columns as they were
        self._cols.k = k + W.shape[1]
        return W.shape[1]

    def _capacity(self, nb: int) -> int | None:
        return None if self.max_basis is None else self.max_basis + nb

    def _set_max_basis(self, n: int, nb: int, nf: int, nnz: int = 0) -> None:
        """How many basis vectors fit in the memory. The solutions of all sweep frequencies are kept as far as EMerge
        keeps them (bridge.sweep_kept_bytes), _Projection may still take a matrix and a half (nnz entries each), and
        15 % of the room under the memory guard stays free. Nor does a sweep take more than the guard planned for it on
        top of the adaptive passes, or half a gigabyte with a small model: a basis of many ports would fill all of the
        room (4x4 array, 16 ports, 780k unknowns: 0.2 GB with every enrichment). The basis has that capacity from the
        start, so it does not copy itself when it grows."""
        self._limited = True
        if self.room is None:
            return
        try:
            room = float(self.room())
        except Exception:  # noqa: BLE001
            return
        if not np.isfinite(room):
            return
        from .bridge import FAST_SWEEP_MIN_VECTORS, SWEEP_MEMORY_FACTOR, _current_rss, _peak_rss, sweep_kept_bytes
        # the right hand sides, the residuals and A0^-1 times them, and what the solver takes of some columns at a time
        work = 16.0 * 3 * (nb + min(nb, COLUMNS)) * n + 30.0 * nnz
        most = 0.85 * max(0.0, room) - sweep_kept_bytes(nf, nb, self.n_tets, self.n_freqs, self.keep_fields) - work
        peak = _peak_rss()
        if peak > 0:
            most = min(most, max(max(SWEEP_MEMORY_FACTOR * peak, peak + SWEEP_MEMORY) - _current_rss() - work,
                                 16.0 * n * nb * FAST_SWEEP_MIN_VECTORS))
        self.max_basis = max(2 * nb, int(most / (16.0 * n)))
        # the vectors so far move into blocks of that capacity
        old = self.V
        if old is not None:
            self._cols = _Columns(n, self._capacity(nb))
            self._cols.room_for(old.shape[1])[:] = old

    def _full(self, extra: int) -> bool:
        """No memory for ``extra`` more basis vectors."""
        return self.max_basis is not None and self.V is not None and self._cols.k + extra > self.max_basis

    def _make_room(self, extra: int, y: np.ndarray | None = None) -> None:
        """Basis at its memory limit: keep the solutions of the sweep so far and the current one, V y, and drop what the
        enrichments and the derivatives added besides (the factorization stays). The solutions depend on each other, so
        they need fewer vectors than there are. Where they leave no room either, start again from the current one, as a
        restarted Krylov method does: later frequencies may need more enrichments, and `curve` has lost its samples."""
        self.n_restart += 1
        k = self._cols.k
        found = self.found + ([] if y is None else [y])
        X = np.zeros((k, sum(x.shape[1] for x in found)), dtype=np.complex128)
        i = 0
        for x in found:
            X[:len(x), i:i + x.shape[1]] = x / np.maximum(np.linalg.norm(x, axis=0), 1e-300)
            i += x.shape[1]
        Q, s, _ = np.linalg.svd(X, full_matrices=False) if i else (X, np.zeros(0), None)
        Q = Q[:, s > 1e-6 * s.max(initial=0.0)]
        if Q.shape[1] + 2 * extra > self.max_basis:
            Q = np.linalg.qr(y)[0] if y is not None else Q[:, :0]
            self.found, self.samples = [], {}
        self.proj.combine(self.V, Q)
        self._cols.combine(Q)
        self.found = [Q[:len(x)].conj().T @ x for x in self.found]
        self.samples = {f: (*a, Q[:len(x)].conj().T @ x) for f, (*a, x) in self.samples.items()}

    # solve -----------------------------------------------------------------------------------------
    def solve(self, A, b, solve_ids, direct=True, id=-1, matrix_type=None, k0=None, **kw):  # noqa: A002
        """EMerge's SolveRoutine.solve: A x = b on the unknowns solve_ids, zero on the others (perfect conductors).
        The basis and its products live on all rows of A: only a factorization needs the matrix of the unknowns."""
        from emerge._emerge.solvers import SolveReport
        t = time.time()
        b2 = b.reshape((b.shape[0], 1)) if b.ndim == 1 else b
        if self.ids is not None and not np.array_equal(self.ids, solve_ids):
            self.reset()                    # different unknowns (should not happen on one mesh)
        symmetric = bool(getattr(matrix_type, "symmetric", False))
        M = _rows(A, symmetric)
        B = np.zeros(b2.shape, dtype=np.complex128, order="F")
        B[solve_ids] = b2[solve_ids]
        bn = np.maximum(_norms(B), 1e-300)
        it, rel, ok = 0, np.inf, False
        # the error of S is quadratic in the residual for a symmetric matrix, linear for another one
        tol = self.tol if symmetric or not self.s_error else self.tol ** 2
        if self.fresh:
            self.proj = None                # the split of the matrices starts with the last factorized one
        elif self.V is not None:
            if not self._limited:
                # after the first solve, when the factorization and the first solution hold their memory
                split = k0 is not None and self.proj.Q is None      # the second matrix of _Projection is to come
                self._set_max_basis(B.shape[0], B.shape[1], B.shape[0], M.nnz if split else 0)
            x, rel, it, ok = self._reduced(M, B, bn, k0, symmetric, tol)
        if ok:
            self.n_reduced += 1
            self.worst = max(self.worst, rel)
            how = f"reduced basis {self._cols.k}, residual {rel:.1e}"
        else:
            how = (f"new factorization (residual {rel:.1e} after {it} enrichments)" if np.isfinite(rel) else
                   "factorization")
            x = self._factorize(A, M, B, bn, solve_ids, symmetric)
            if x is None:                   # no memory, no solver: EMerge's own solve and its messages
                return self.direct(A, b, solve_ids, direct=direct, id=id, k0=k0, **kw,
                                   **({"matrix_type": matrix_type} if matrix_type is not None else {}))
            self.f0 = 0.0 if k0 is None else float(np.real(k0)) * C0 / (2 * np.pi)
            if self._full(x.shape[1]):
                self._make_room(x.shape[1])
            self._add(x)
            if self.proj is None:
                self.proj = _Projection(B.shape[0], self._volume)
                self.proj.frequency(M, k0, symmetric)
            else:
                self._moments(x)
            self.found.append(_left(self.V, x, False))
            self.n_direct += 1
        if self.s_error and k0 is not None:
            self._keep(float(np.real(k0)), B)
        self.proj.solved()
        self.t_solve += time.time() - t
        rep = SolveReport(solver=f"PARDISO ({self.fac.kind})" if self.fresh else "Fast sweep", exit_code=0)
        rep.add(fast_sweep=how)
        rep.jobid = id
        rep.simtime = time.time() - t
        rep.nnz = rep.nnz_solve = A.nnz
        rep.ndof, rep.ndof_solve = b2.shape[0], len(solve_ids)
        return x, rep

    def outwards(self, freqs) -> list[float]:
        """The sweep frequencies in the order they are solved: from the factorized one (without one, or outside the
        band: from the middle) to the nearer end of the band, then to the other. With the ends first, the basis had to
        span the whole band at once and needed four factorizations instead of one (stub filter, 1 to 4 GHz)."""
        fs = sorted(float(f) for f in freqs)
        if not fs:
            return []
        mid = self.f0 if self.fac is not None and fs[0] <= self.f0 <= fs[-1] else 0.5 * (fs[0] + fs[-1])
        k = int(np.argmin([abs(f - mid) for f in fs]))
        below, above = fs[:k][::-1], fs[k + 1:]
        return [fs[k]] + (above + below if fs[-1] - fs[k] <= fs[k] - fs[0] else below + above)

    def _volume(self, A):
        """The data of E and B on the pattern of A (_Projection), None where nobody keeps them."""
        return None

    def _back(self, r: np.ndarray, cols: np.ndarray | None = None) -> np.ndarray:
        """A0^-1 r with the factorization, on all rows (cols: for these columns only)."""
        cols = np.arange(r.shape[1]) if cols is None else cols
        z = np.zeros((r.shape[0], len(cols)), dtype=np.complex128, order="F")
        for j in range(0, len(cols), self.fac.at_once):
            some = cols[j:j + self.fac.at_once]
            b = np.empty((len(self.ids), len(some)), dtype=np.complex128, order="F")
            for i, c in enumerate(some):
                b[:, i] = r[self.ids, c]
            z[self.ids, j:j + len(some)] = self.fac.solve(b)
        return z

    def _residual(self, M, x: np.ndarray, B: np.ndarray) -> np.ndarray:
        """B - A x, zero on the rows of perfect conductors."""
        r = spmm(M, x, chunk=COLUMNS)
        np.subtract(B, r, out=r)
        r[self.fixed] = 0.0
        return r

    def _factorize(self, A, M, B, bn, solve_ids, symmetric: bool) -> np.ndarray | None:
        """Factorizes A(f) for this and the next frequencies and solves it; None when that failed."""
        t = time.time()
        if self.fac is not None:
            self.fac.close()                # its memory goes back before the next factorization
        self.fac = None
        if self.ids is None:
            self.ids = np.asarray(solve_ids).copy()
            free = np.zeros(A.shape[0], dtype=bool)
            free[self.ids] = True
            self.fixed = np.flatnonzero(~free)
        try:
            self.fac = _Factor(A, symmetric, self.ids if len(self.fixed) else None)
            self.t_fact += time.time() - t
            t = time.perf_counter()
            x = self._back(B)
            if self.fac.times[1]:
                from loguru import logger
                logger.info(f"PARDISO {self.fac.kind}: symbolic {self.fac.times[0]:.3f}s, numeric "
                            f"{self.fac.times[1]:.3f}s, solve {time.perf_counter() - t:.3f}s")
            for j in range(0, B.shape[1], COLUMNS):
                some = slice(j, j + COLUMNS)
                r = self._residual(M, x[:, some], B[:, some])
                if np.max(_norms(r) / bn[some]) > 1e-9:
                    x[:, some] += self._back(r)     # one step of iterative refinement
            if np.isfinite(_norms(x)).all():
                return x
        except Exception as ex:  # noqa: BLE001
            from loguru import logger
            logger.warning(f"Factorization for the sweep failed ({type(ex).__name__}: {ex}); EMerge solves")
        if self.fac is not None:
            self.fac.close()
        self.fac = None
        return None

    def _reduced(self, M, B, bn, k0, symmetric: bool, tol: float):
        """The solution in the basis, its relative residual, the number of enrichments and whether it will do: the
        residual is below tol, and below what the error of S asks for."""
        self.proj.frequency(M, k0, symmetric)
        away = 0.0 if k0 is None else abs(float(np.real(k0)) ** 2 - (2 * np.pi * self.f0 / C0) ** 2)
        check_s = bool(self.s_error) and symmetric and k0 is not None
        need = np.full(B.shape[1], tol)
        diag = np.maximum(np.abs(M.diagonal()), 1e-300) if check_s else None
        it, first, best, bx = 0, 0.0, np.inf, None
        while True:
            V = self.V
            G, br = self.proj.matrix(V), _left(V, B, symmetric)
            try:
                y = np.linalg.solve(G, br)
            except np.linalg.LinAlgError:
                y = np.linalg.lstsq(G, br, rcond=None)[0]
            x = V @ y
            r = self._residual(M, x, B)
            col = _norms(r) / bn
            rel = float(np.max(col)) if np.all(np.isfinite(col)) else float("inf")
            if check_s and np.isfinite(rel):
                last, bx = bx, br.T @ y
                err = self._s_error(r, diag, bx, last, float(np.real(k0)))
                need = np.minimum(tol, col * np.sqrt(self.s_error / np.maximum(err, 1e-300)))
            open_cols = col > need              # ports that already meet the tolerance need no enrichment
            if not open_cols.any():
                if check_s:
                    self.worst_s = max(self.worst_s, float(err.max()))
                self.found.append(y)
                return x, rel, it, True
            x = None                            # not good enough: its memory is needed
            if self.fac is None or not np.isfinite(rel):
                return x, rel, it, False
            first, best = first or rel, min(best, rel)
            m = int(open_cols.sum())
            if not worth_enriching(m, it, first, best, float(need[open_cols].min()), away >= 0.9 * self.slow):
                self.slow = min(self.slow, away)
                return x, rel, it, False
            if self._full(m):
                self._make_room(m, y)
            z, r = self._back(r, np.flatnonzero(open_cols)), None
            if self._add(z) == 0:
                return x, rel, it, False
            z = None
            self.n_enrich += 1
            it += 1

    def _s_error(self, r: np.ndarray, diag: np.ndarray, bx: np.ndarray, last: np.ndarray | None, k0: float):
        """Estimated error of S for each excitation: r the residual, diag the size of the diagonal of A, bx = B^T x
        (last: before the last enrichment).

        But for a constant, B^T x is the matrix of the port voltages, and so S. Its error in a Galerkin solution with
        a symmetric matrix is r^T A^-1 r. With the diagonal in place of A this costs nothing, and S_ERROR_FACTOR times
        it was 0.3 to 3.5 times the true error wherever that was above 1e-6 (a dipole and six filters and couplers, up
        to 2e-4; smaller errors are not resolved). The squared residual alone differs by a factor of 1000 between a
        filter and the dipole. In a large radiating model (ultra-wideband antenna) the sum is ten times too high:
        there the change of S in the last enrichment tells, with a margin of 10 for slow convergence."""
        size = np.abs(np.diag(bx)) / k0         # (1 + Sii) times a constant: its largest value of the sweep so far
        self._scale = size if self._scale is None or len(self._scale) != len(size) else np.maximum(self._scale, size)
        unit = k0 * np.maximum(np.sqrt(np.outer(self._scale, self._scale)), 1e-300)
        err = S_ERROR_FACTOR * np.array([np.sum((c.real ** 2 + c.imag ** 2) / diag) for c in r.T]) / np.diag(unit)
        return err if last is None else np.minimum(err, 10 * np.max(np.abs(bx - last) / unit, axis=0))

    def _keep(self, k0: float, B: np.ndarray) -> None:
        """What `curve` needs of the frequency just solved: the coefficients of the boundary part, the excitations (not
        zero on the ports only) and the solutions in the basis."""
        if self.proj.t is None:
            return                          # A(f) is no combination of a few matrices
        on = np.flatnonzero(np.any(B != 0, axis=1))
        self.samples[k0 * C0 / (2 * np.pi)] = k0, self.proj.c, on, B[on], self.found[-1]

    def _own(self, k0: np.ndarray) -> list:
        """The coefficients of the lumped elements that are no multiples of each other or of k0 (a resistor), as
        functions for _follow. A capacitor with its inductance has a resonance, which no law describes."""
        at, own = np.linspace(k0[0], k0[-1], 201), []
        Q = np.ones((len(at), 1)) / np.sqrt(len(at))
        for g in self.elements:
            v = np.array([complex(g(x)) / x for x in at])
            r = v - Q @ (Q.conj().T @ v)
            if np.linalg.norm(r) > 1e-6 * np.linalg.norm(v):
                own.append(lambda k, g=g: np.array([complex(g(x)) for x in k]))
                Q = np.linalg.qr(np.c_[Q, r])[0]
        return own

    def curve(self, freqs, solved: dict, cutoffs=()) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
        """S at any frequencies of the sweep, from the reduced system and S of the solved ones (frequency -> S); the
        size of the field there, which peaks at a resonance; and how far S of each solved frequency is from the curve
        of the others (0 at both ends). None where it does not work: dispersive materials in most of the model, a basis
        that started again, ports whose modes change. cutoffs: of port modes around the band (Hz).

        The resonances are in the reduced system V^T A(f) V y = V^T b(f), which is solved at every frequency. The
        coefficients in it, c(f) of the boundaries and V^T b(f) of the ports, have none: they follow simple functions
        between the solved frequencies (LAWS), those that find each solved frequency best from the others. Those of
        lumped elements are known.
        S + 1 is b^T x / k0 times one constant for all ports (power waves). EMerge integrates the port voltage along
        lines instead, which differs by some 1e-4: that difference is another linear function of the field, known for
        the solved fields, and so for all their combinations.

        A rational function fitted to S of the solved frequencies, the usual way, needs two to seven times as many of
        them and can miss a narrow resonance between them (balun from 0.05 to 26 GHz: an error of 0.07 after 65
        solutions, here 2e-5 after 13), and turned errors of 1e-6 in them into 1e-3 next to a sharp resonance."""
        from .terminals import _between
        V, p = self.V, self.proj
        f = np.array(sorted(solved), dtype=float)
        known = np.array(sorted(self.samples))
        if V is None or p is None or p.whole or len(f) < 4 or not len(known):
            return None
        near = known[np.argmin(np.abs(known[None] - f[:, None]), axis=1)]
        if np.any(np.abs(near - f) > 1e-9 * f):
            return None
        k0, cs, on, Bs, xs = zip(*(self.samples[q] for q in near))
        sym, n, k0 = p.symmetric, V.shape[1], np.array(k0)
        p.grow(V)
        c = np.array([np.r_[ci, np.zeros(len(p.parts) - len(ci))] for ci in cs])
        b = np.array([_left(V[i], B, sym) for i, B in zip(on, Bs)])         # frequency x basis x excitation
        turn = np.real(np.sum(b[:-1].conj() * b[1:], axis=1))
        if np.any(turn < 0.5 * np.linalg.norm(b[:-1], axis=1) * np.linalg.norm(b[1:], axis=1)):
            return None                     # another port mode, or the same one with the other sign
        one = np.eye(b.shape[2])
        S = np.array([solved[q] for q in f])
        if S.shape[1:] != one.shape:
            return None                     # not every port is excited

        def solve(k, c, b):
            y = np.linalg.solve(p.at(k, c), b)
            return y, (b if sym else b.conj()).transpose(0, 2, 1) @ y / k[:, None, None]

        def at(k, cb):
            y, w = solve(k, cb[:, :c.shape[1]], cb[:, c.shape[1]:].reshape((len(k),) + b.shape[1:]))
            return unit * w + lines @ y - one, np.linalg.norm(y, axis=(1, 2)) / k

        cb, own = np.hstack([c, b.reshape(len(f), -1)]), self._own(k0)
        try:
            w = solve(k0, c, b)[1]
            unit = np.vdot(w, S + one) / np.vdot(w, w)
            rest = S + one - unit * w
            if not np.abs(rest).max() < CURVE_REST:
                return None                 # S of these ports is something else
            X = np.zeros((n, len(f) * b.shape[2]), dtype=np.complex128)
            for i, x in enumerate(xs):
                X[:len(x), i * x.shape[1]:(i + 1) * x.shape[1]] = x
            # the rest as a linear function of y, damped: solutions that are almost alike would amplify its noise
            H = X.conj().T @ X
            H[np.diag_indices_from(H)] += 1e-9 * np.trace(H).real
            lines = np.hstack(list(rest)) @ np.linalg.solve(H, X.conj().T)
            left = S - at(k0, cb)[0]
            if not np.all(np.isfinite(left)):
                return None
            inner, far, law = np.arange(1, len(f) - 1), None, None
            others = [np.delete(np.arange(len(f)), i) for i in inner]
            add = np.concatenate([_between(f[i:i + 1], f[o], left[o]) for i, o in zip(inner, others)])
            for test in LAWS + tuple(2 * np.pi * fc / C0 for fc in cutoffs):
                found = np.vstack([_follow(k0[o], cb[o], k0[i:i + 1], test, own) for i, o in zip(inner, others)])
                miss = np.abs(at(k0[inner], found)[0] + add - S[inner]).reshape(len(inner), -1).max(axis=1)
                if law is None or miss.max() < far.max():
                    far, law = miss, test
            freqs = np.atleast_1d(np.asarray(freqs, dtype=float))
            out, size = np.empty((len(freqs),) + one.shape, dtype=np.complex128), np.empty(len(freqs))
            step = max(1, int(3e7 / (16 * n * n)))
            for i in range(0, len(freqs), step):
                k = 2 * np.pi * freqs[i:i + step] / C0
                out[i:i + step], size[i:i + step] = at(k, _follow(k0, cb, k, law, own))
            # the curve passes through S of the solved frequencies: what it misses them by is added in between as well
            out += _between(freqs, f, S - at(k0, _follow(k0, cb, k0, law, own))[0])
        except np.linalg.LinAlgError:
            return None
        return (out, size, np.r_[0.0, far, 0.0]) if np.all(np.isfinite(out)) else None

    def _moments(self, x: np.ndarray) -> None:
        """The derivatives of the solution x at the frequency just factorized, as more basis vectors:
        (A^-1 Q)^j x with A(f) = P + t Q, each from one back substitution, as many as fit in half the time of a
        factorization (none with many ports). Only a wide sweep comes here (the basis did not reach this frequency): its
        next frequencies lie between factorized ones, and the derivatives at both reach them, long after the
        factorizations are gone (multi-point Pade approximation)."""
        n = min(MOMENTS, FACTOR_COST // (2 * ENRICH_COST * x.shape[1]))
        if self.proj.Q is None or not n:
            return
        W = np.linalg.qr(x)[0]
        chain = [W]
        for _ in range(n):
            Z = self._back(spmm(self.proj.Q, W))
            n0 = np.linalg.norm(Z, axis=0)
            for _ in range(2):
                for C in chain:
                    Z -= C @ (C.conj().T @ Z)
            Q, R = np.linalg.qr(Z)
            W = np.asfortranarray(Q[:, np.abs(np.diag(R)) > 1e-10 * n0])
            if not W.shape[1] or self._full(sum(C.shape[1] for C in chain[1:]) + W.shape[1]):
                break
            chain.append(W)
        if len(chain) > 1:
            self._add(np.hstack(chain[1:]))
            self.n_enrich += len(chain) - 1

    def reset(self) -> None:
        if self.fac is not None:
            self.fac.close()
        self.fac = None
        self._cols = None
        self.proj = None
        self.ids = self.fixed = self.max_basis = None
        self.found, self.samples = [], {}

    def summary(self) -> str:
        r = 0 if self.V is None else self.V.shape[1]
        kind = f", {self.fac.kind}" if self.fac is not None and self.fac.kind else ""
        full = f", {self.n_restart} times cut at the limit of {self.max_basis} vectors" if self.n_restart else ""
        err = f", error of S below {self.worst_s:.0e}" if self.worst_s else ""
        return (f"{self.n_direct} factorization(s) ({self.t_fact:.1f} s for the centre{kind}), {self.n_reduced} "
                f"frequencies from a basis of {r} vectors ({self.n_enrich} enrichments{full}), "
                f"worst residual {self.worst:.1e}{err}, {self.t_solve:.1f} s in the solves")


def _room() -> float:
    """Bytes this process may still grow by under the memory guard (GUARD_FRACTION of the usable memory)."""
    from .bridge import GUARD_FRACTION, _current_rss, usable_memory
    use = usable_memory()
    return GUARD_FRACTION * use - _current_rss() if use > 0 else float("inf")


class ModelSolver(ReducedSolver):
    """The ReducedSolver of an EMerge model: it solves in place of EMerge's own solver while `active` is open.

    An adaptive pass (`adaptive_pass`) factorizes its matrix, as EMerge does, and keeps the factorization and the
    solution until the next pass. The sweeps after the last pass start from them: they need no factorization of their
    own as long as the basis reaches their frequencies."""

    def __init__(self, m):
        routine = m.mw.solveroutine
        super().__init__(routine.solve, room=_room)
        self.m, self.routine = m, routine

    def _volume(self, A):
        """EMerge's matrices of the volumes: A = E - k0^2 B there. It keeps them for a sweep unless a material changes
        with frequency (mw.cache_matrices); a matrix that it reduced (periodic boundaries) has another pattern."""
        system = getattr(self.m.mw.assembler, "_system", None)
        volume = getattr(system, "_volume", {})
        if set(volume) != {"E", "B"} or A.indices.ctypes.data != system.indices.ctypes.data:
            return None
        return volume["E"][1], volume["B"][1]

    def _elements(self) -> tuple:
        """The coefficients of the lumped elements in the matrix."""
        try:
            from emerge._emerge.physics.microwave.bcs.boundary_conditions import LumpedElement
            return tuple(bc.get_gamma for bc in self.m.mw.bc.oftype(LumpedElement))
        except Exception:  # noqa: BLE001
            return ()

    @contextmanager
    def active(self):
        self.routine.solve = self.solve
        try:
            yield self
        finally:
            try:
                del self.routine.solve      # back to the class method
            except AttributeError:
                pass

    @contextmanager
    def adaptive_pass(self, first: bool = True):
        """One adaptive frequency; first: of a pass, on a new mesh (the others add their solution to the basis)."""
        if first:
            self.reset()
        self.fresh = True
        try:
            with self.active():
                yield self
        finally:
            self.fresh = False

    @contextmanager
    def sweep(self, tol: float, n_freqs: int = 1, keep_fields: bool = False, s_error: float = 0.0):
        """A sweep with the relative residual `tol`; n_freqs, keep_fields: what EMerge keeps of it in memory;
        s_error: only S of the solutions is used, with this error."""
        self.tol, self.n_freqs, self.keep_fields, self.s_error = tol, n_freqs, keep_fields, s_error
        self._scale = None
        self.found, self.samples, self.elements = [], {}, self._elements()
        self.n_tets = int(self.m.mesh.n_tets)
        self._limited = False               # the memory for the basis is looked up again
        self.slow = np.inf
        self.n_direct = self.n_reduced = self.n_enrich = self.n_restart = 0
        self.worst = self.worst_s = self.t_fact = self.t_solve = 0.0
        with self.active():
            yield self


def fast_sweep(m, freqs, tol: float = 1e-4, log=None, on_solved=None, solver: ModelSolver | None = None):
    """Solve the sweep frequencies of EMerge model m from one factorization and a reduced basis. solver: the one
    that holds the last adaptive pass. Returns what bridge.solve_at returns: (freq, S, z0, data)."""
    from .bridge import solve_at
    freqs = sorted(float(f) for f in np.atleast_1d(freqs))
    kept = bool(getattr(getattr(m, "settings", None), "mw_sweep_fields", True))
    own = solver is None
    solver = solver or ModelSolver(m)
    order = solver.outwards(freqs)
    with solver.sweep(tol, len(freqs), kept):
        try:
            return solve_at(m, order, on_solved=on_solved, frequency_groups=1)
        finally:
            if log is not None:
                log(solver.summary())
            if own:
                solver.reset()
