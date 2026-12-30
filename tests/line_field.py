"""Field solution of the cross-section of a line, the reference of tests/test_line_formulas.py (#913).

The Laplace equation of half of the symmetric cross-section is solved by finite volumes on a rectangular grid that is
graded towards the edges of the metal, where the field is strongest. The capacitances with and without the dielectric
give the impedance and the effective permittivity at low frequency. The charge on the metal of the air filled line is
its surface current, and the squared current gives the resistance: with the surface resistance Rs, the attenuation is
Rs r / (2 Z0). The box around the open lines is 30 times their size. A solder mask of the same thickness on laminate
and copper can be added. The formulas are not used here."""
import math

import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import splu

C0 = 299792458.0
EPS0 = 1 / (4e-7 * math.pi * C0 ** 2)
FAR = 30.0


def _axis(edges, lo, hi, fine, ratio, lines=()):
    """Grid lines from lo to hi: cells of the size fine at every edge of the metal, growing by ratio away from it.
    The grid also has the lines."""
    marks = sorted({lo, hi, *(p for p in edges if lo < p < hi)})
    out = [lo]
    for a, b in zip(marks, marks[1:]):
        steps = [fine if p in edges else None for p in (a, b)]
        if steps == [None, None]:
            steps = [(b - a) / 40] * 2
        sides = [[0.0], [0.0]]                       # distances from a and from b
        while sides[0][-1] + sides[1][-1] < b - a:
            k = 1 if steps[0] is None or (steps[1] is not None and sides[1][-1] < sides[0][-1]) else 0
            sides[k].append(sides[k][-1] + steps[k])
            steps[k] *= ratio
        scale = (b - a) / (sides[0][-1] + sides[1][-1])
        out += [a + v * scale for v in sides[0][1:]] + [b - v * scale for v in sides[1][-2::-1]]
    out += [p for p in lines if lo < p < hi and min(abs(p - q) for q in out) > 1e-3 * fine]
    return np.array(sorted(out))


def _solve(kind, w, s, h, t, er, ratio, mask):
    fine, (tm, em) = t / 1500, mask
    if kind == "sl":                                 # h: distance of the two ground planes
        x, y = (0.0, w / 2), ((h - t) / 2, (h + t) / 2)
        xs, ys = _axis([x[1]], 0.0, w / 2 + FAR / 4 * h, fine, ratio), _axis(y, 0.0, h, fine, ratio)
    else:
        far, y = FAR * max(w + 2 * s, h), (h, h + t)
        x = (s / 2, s / 2 + w) if kind in ("cme", "cmo") else (0.0, w / 2)
        edges = [*x, w / 2 + s] if kind in ("cpw", "gcpw") else list(x)
        xs = _axis(edges, 0.0, x[1] + (s if kind in ("cpw", "gcpw") else 0.0) + far, fine, ratio,
                   [p + q for p in edges for q in (-tm, tm)] if tm else ())
        ys = _axis([*y, 0.0] if kind == "cpw" else y, -far if kind == "cpw" else 0.0, h + t + far, fine, ratio,
                   (h + tm, h + t + tm) if tm else ())
    nx, ny, dx, dy, tol = len(xs), len(ys), np.diff(xs), np.diff(ys), 1e-13
    X, Y = np.meshgrid(xs, ys, indexing="ij")
    layer = (Y >= y[0] - tol) & (Y <= y[1] + tol)
    strip = layer & (X >= x[0] - tol) & (X <= x[1] + tol)
    ground = np.zeros_like(strip) if kind == "cpw" else Y <= tol
    if kind == "sl":
        ground = ground | (Y >= h - tol)
    if kind in ("cpw", "gcpw"):
        ground = ground | (layer & (X >= w / 2 + s - tol))
    metal = strip | ground
    fixed = metal | ((X <= tol) & (kind == "cmo"))   # odd mode: electric wall in the middle of the gap, not metal
    xm, ym = (xs[:-1] + xs[1:]) / 2, (ys[:-1] + ys[1:]) / 2                        # the cells
    near = (xm > x[0] - tm) & (xm < x[1] + tm)                                     # next to or on the copper
    if kind in ("cpw", "gcpw"):
        near |= xm > w / 2 + s - tm
    node, free = np.arange(nx * ny).reshape(nx, ny), ~fixed.ravel()
    i, j = np.r_[node[:-1].ravel(), node[:, :-1].ravel()], np.r_[node[1:].ravel(), node[:, 1:].ravel()]
    charge = []
    for e, e_mask in ((er, em), (1.0, 1.0)):
        eps = np.where((ym > 0) & (ym < h), e, 1.0) * np.ones((nx - 1, 1))
        if tm:
            eps[(ym > h) & (ym < h + tm + t * near[:, None])] = e_mask
        across, along = np.pad(eps * dy, ((0, 0), (1, 1))) / 2, np.pad(eps * dx[:, None], ((1, 1), (0, 0))) / 2
        g = np.r_[((across[:, 1:] + across[:, :-1]) / dx[:, None]).ravel(), ((along[1:] + along[:-1]) / dy).ravel()]
        a = sp.csr_matrix((np.r_[g, g, -g, -g], (np.r_[i, j, i, j], np.r_[i, j, j, i])), shape=(nx * ny,) * 2)
        v = strip.ravel().astype(float)
        v[free] = splu(a[free][:, free].tocsc(), permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.0,
                       options={"SymmetricMode": True}).solve(-(a[free][:, ~free] @ v[~free]))
        charge.append(EPS0 * (a @ v).reshape(nx, ny))
    whole = 1 if kind in ("cme", "cmo") else 2       # the half of the cross-section has half of a single strip
    c, c_air = (whole * q[strip].sum() for q in charge)
    # metal surface of every node: its half cells along the metal that have field on one side
    field, m = np.pad(~fixed, 1), np.pad(metal, 1)
    px, py = np.r_[0, dx, 0], np.r_[0, dy, 0]
    surface = (field[1:-1, 2:] | field[1:-1, :-2]) * (px[:-1, None] * m[:-2, 1:-1] + px[1:, None] * m[2:, 1:-1]) / 2
    surface = surface + (field[2:, 1:-1] | field[:-2, 1:-1]) * (py[:-1] * m[1:-1, :-2] + py[1:] * m[1:-1, 2:]) / 2
    on = metal & (surface > 0)
    r = whole * float((charge[1][on] ** 2 / surface[on]).sum()) / c_air ** 2
    return np.array([1 / (C0 * math.sqrt(c * c_air)), c / c_air, r])


def line(kind, w, s, h, t, er, mask=(0.0, 1.0)):
    """(Z0 in ohm, effective permittivity, r in 1/m) of a line, all lengths in m, t > 0. kind: ms, cpw, gcpw, sl
    (h is the distance of the ground planes), cme and cmo (even and odd mode of coupled microstrip). mask: thickness
    and permittivity of a solder mask. From two grids, extrapolated to a perfect one."""
    a, b = (_solve(kind, w, s, h, t, er, q, mask) for q in (1.15, 1.1))
    p, q = math.log(1.15) ** 2, math.log(1.1) ** 2
    return tuple(b + (b - a) * q / (p - q))
