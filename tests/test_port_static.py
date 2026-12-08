"""Line impedance of a wave port from its cross-section (#723): the 2D electrostatic solve against closed forms."""
import numpy as np
import pytest

from hertzon.solver import port_static as ps

ETA0 = 376.730313668


def _rect(w, h, nx, ny, layers=None):
    """Structured triangles of the rectangle [0, w] x [0, h]; layers = [(y_top, er), ...] from the bottom."""
    xs, ys = np.linspace(0, w, nx + 1), np.linspace(0, h, ny + 1)
    X, Y = np.meshgrid(xs, ys, indexing="ij")
    xy = np.vstack([X.ravel(), Y.ravel()])
    idx = lambda i, j: i * (ny + 1) + j
    T, er = [], []
    for i in range(nx):
        for j in range(ny):
            a, b, c, d = idx(i, j), idx(i + 1, j), idx(i + 1, j + 1), idx(i, j + 1)
            yc = (ys[j] + ys[j + 1]) / 2
            e = next((v for top, v in (layers or [(h, 1.0)]) if yc < top), 1.0)
            T += [(a, b, c), (a, c, d)]
            er += [e, e]
    bottom = [(idx(i, 0), idx(i + 1, 0)) for i in range(nx)]
    top = [(idx(i, ny), idx(i + 1, ny)) for i in range(nx)]
    return xy, np.array(T).T, np.array(er), bottom, top


def test_parallel_plate_two_layers_is_exact():
    """Plates with open (magnetic) sides: series capacitance of the two layers, exact for linear elements."""
    w, h1, h2, e1 = 2.0, 0.3, 0.7, 4.0
    xy, T, er, bottom, top = _rect(w, h1 + h2, 4, 10, layers=[(h1, e1), (h1 + h2, 1.0)])
    edges = np.array(bottom + top).T
    island = np.array([0] * len(bottom) + [1] * len(top))
    r = ps.line_impedance(xy, T, er, edges, island, signal=1)
    c = ps.EPS0 * w / (h1 / e1 + h2)
    cv = ps.EPS0 * w / (h1 + h2)
    assert r["eeff"] == pytest.approx(c / cv, rel=1e-6)
    assert r["zo"] == pytest.approx(1 / (ps.C0 * np.sqrt(c * cv)), rel=1e-6)


def _annulus(a, b, nt=12, nr=2):
    rs, ts = np.linspace(a, b, nr + 1), np.linspace(0, 2 * np.pi, nt, endpoint=False)
    xy = np.array([[r * np.cos(t), r * np.sin(t)] for r in rs for t in ts]).T
    idx = lambda i, j: i * nt + j % nt
    T = []
    for i in range(nr):
        for j in range(nt):
            T += [(idx(i, j), idx(i + 1, j), idx(i + 1, j + 1)), (idx(i, j), idx(i + 1, j + 1), idx(i, j + 1))]
    inner = [(idx(0, j), idx(0, j + 1)) for j in range(nt)]
    outer = [(idx(nr, j), idx(nr, j + 1)) for j in range(nt)]
    return xy, np.array(T).T, inner, outer


def test_coax_converges_to_its_circles():
    """A coax on a coarse polygon mesh: new conductor nodes go onto the circles, Zo = eta0 ln(b/a) / (2 pi sqrt(er))."""
    a, b, e = 1.0, 2.3, 2.1
    xy, T, inner, outer = _annulus(a, b)
    edges = np.array(inner + outer).T
    island = np.array([0] * len(inner) + [1] * len(outer))
    radius = {1: a, 2: b}

    def project(p, c):
        return np.asarray(p, float) / np.linalg.norm(p) * radius[c]
    curves = [1] * len(inner) + [2] * len(outer)
    r = ps.line_impedance(xy, T, np.full(T.shape[1], e), edges, island, signal=0, project=project, curves=curves)
    exact = ETA0 / (2 * np.pi * np.sqrt(e)) * np.log(b / a)
    assert r["eeff"] == pytest.approx(e, rel=1e-9)
    assert r["zo"] == pytest.approx(exact, rel=1e-3)
    # the polygon alone (no projection) stays off: the curve projection is what converges
    flat = ps.line_impedance(xy, T, np.full(T.shape[1], e), edges, island, signal=0)
    assert abs(flat["zo"] - exact) > 3 * abs(r["zo"] - exact)


def test_microstrip_against_wheeler_hammerstad():
    """Thin microstrip in a large box: within 0.3 % of the Hammerstad-Jensen closed form (itself ~0.2 %)."""
    w, h, er_s = 1.0, 0.5, 3.66
    W, H = 24 * h, 24 * h
    nx, ny = 48, 48
    xy, T, er, bottom, top = _rect(W, H, nx, ny, layers=[(h, er_s), (H, 1.0)])
    # the strip: the grid edges on y = h with |x - W/2| <= w/2
    ys = np.linspace(0, H, ny + 1)
    j = int(np.argmin(abs(ys - h)))
    assert abs(ys[j] - h) < 1e-12
    xs = np.linspace(0, W, nx + 1)
    strip = [(i * (ny + 1) + j, (i + 1) * (ny + 1) + j) for i in range(nx)
             if xs[i] >= W / 2 - w / 2 - 1e-12 and xs[i + 1] <= W / 2 + w / 2 + 1e-12]
    assert len(strip) == 4
    edges = np.array(bottom + top + strip).T
    island = np.array([0] * (len(bottom) + len(top)) + [1] * len(strip))
    r = ps.line_impedance(xy, T, er, edges, island, signal=1)
    u = w / h
    f = 6 + (2 * np.pi - 6) * np.exp(-(30.666 / u) ** 0.7528)
    z1 = ETA0 / (2 * np.pi) * np.log(f / u + np.sqrt(1 + (2 / u) ** 2))
    a = 1 + np.log((u ** 4 + (u / 52) ** 2) / (u ** 4 + 0.432)) / 49 + np.log(1 + (u / 18.1) ** 3) / 18.7
    bb = 0.564 * ((er_s - 0.9) / (er_s + 3)) ** 0.053
    ee = (er_s + 1) / 2 + (er_s - 1) / 2 * (1 + 10 / u) ** (-a * bb)
    assert r["eeff"] == pytest.approx(ee, rel=3e-3)
    assert r["zo"] == pytest.approx(z1 / np.sqrt(ee), rel=3e-3)


def test_dispersion_factor():
    assert ps.dispersion(2.1, 2.1) == 1.0                    # uniformly filled
    assert ps.dispersion(1.0, 1.0) == 1.0                    # air line
    d = ps.dispersion(2.586, 2.5938)                         # power-voltage Zo of a microstrip rises with f
    assert d == pytest.approx(np.sqrt(2.586 / 2.5938) * 1.5938 / 1.586)
    assert d > 1
