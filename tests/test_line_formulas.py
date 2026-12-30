"""The closed forms of the transmission lines (hertzon.solver.tlines) against a field solution of their
cross-sections (tests/line_field.py). The forty lines are those of issue #913."""
import math

import pytest

from hertzon.solver import tlines as TL

F, COND = 10e9, 5.8e7

# W, S, H (mil), T (um), er: Z0 (ohm), effective permittivity, resistance over the surface resistance (1/mm)
LINES = {
    "gcpw": (                      # grounded coplanar waveguide
        (20, 12, 10, 35, 3.66, 48.57, 2.6296, 2.0248), (20, 12, 10, 17.4, 3.66, 49.68, 2.6775, 2.2143),
        (20, 6, 10, 35, 3.66, 44.51, 2.4906, 2.3346), (20, 30, 10, 35, 3.66, 50.54, 2.7405, 1.9578),
        (10, 5, 10, 35, 3.66, 58.86, 2.2777, 3.9154), (15, 8, 10, 35, 2.2, 65.72, 1.6664, 2.6460),
        (20, 12, 10, 17.4, 9.8, 31.83, 6.5226, 2.2143), (40, 8, 60, 35, 3.66, 54.39, 2.2606, 1.7761),
    ),
    "cpw": (                      # coplanar waveguide
        (39.4, 7.9, 20, 35, 3.66, 59.95, 1.9933, 1.9053), (60, 6, 62, 35, 4.4, 44.88, 2.4653, 1.7615),
        (20, 4, 20, 35, 3.66, 54.75, 2.0498, 3.4308), (10, 5, 10, 35, 3.66, 71.08, 1.9842, 4.4232),
        (10, 5, 25, 5, 9.8, 51.26, 5.1403, 5.9835),
    ),
    "sl": (                      # stripline, H is the distance of the ground planes
        (15.5, 0, 40, 17.4, 4.4, 52.13, 4.4000, 2.3355), (15.5, 0, 40, 35, 4.4, 50.20, 4.4000, 2.0784),
        (15.7, 0, 39.4, 17, 3.66, 56.41, 3.6600, 2.3214), (5, 0, 12, 17.4, 3.66, 50.94, 3.6600, 5.9631),
        (5, 0, 12, 35, 3.66, 46.23, 3.6600, 5.0637), (4, 0, 8, 17.4, 4, 42.50, 4.0000, 7.2123),
    ),
    "cme": (                      # coupled microstrip, even mode
        (39.4, 11.8, 20, 35, 3.66, 60.85, 2.9986, 1.2090), (20, 20, 10, 35, 3.66, 54.29, 2.9297, 2.1316),
        (8, 5, 10, 35, 3.66, 100.77, 2.7517, 4.1579), (5, 5, 5, 35, 3.66, 81.90, 2.7589, 6.1710),
        (5, 5, 5, 17.4, 4.4, 77.45, 3.2928, 7.0005), (20, 4, 10, 35, 3.66, 61.11, 2.9824, 2.2755),
        (100, 20, 62, 35, 4.4, 66.66, 3.5030, 0.5040),
    ),
    "cmo": (                      # coupled microstrip, odd mode
        (39.4, 11.8, 20, 35, 3.66, 41.10, 2.4559, 1.1218), (20, 20, 10, 35, 3.66, 47.16, 2.5788, 1.8229),
        (8, 5, 10, 35, 3.66, 54.66, 2.1803, 3.7124), (5, 5, 5, 35, 3.66, 55.76, 2.2085, 4.9246),
        (5, 5, 5, 17.4, 4.4, 55.46, 2.6770, 5.9107), (20, 4, 10, 35, 3.66, 36.28, 2.3321, 2.2546),
        (100, 20, 62, 35, 4.4, 38.72, 2.8143, 0.5626),
    ),
    "ms": (                      # microstrip
        (21.8, 0, 10, 35, 3.66, 48.34, 2.7907, 1.8487), (43.3, 0, 20, 35, 3.66, 49.28, 2.8171, 1.0074),
        (8, 0, 10, 35, 3.66, 79.58, 2.5545, 3.6169), (5, 0, 10, 35, 3.66, 94.36, 2.4695, 4.8314),
        (4, 0, 4, 17.4, 3.66, 71.69, 2.5835, 7.4943), (115, 0, 62, 35, 4.4, 50.49, 3.3001, 0.4090),
        (10, 0, 10, 5, 9.8, 48.80, 6.4933, 4.2127),
    ),
}
# the largest error in %: Z0, effective permittivity, conductor loss
LIMITS = {"gcpw": (2.2, 1.7, 4.2), "cpw": (1.3, 2, 2), "sl": (0.1, 0.01, 0.7), "cme": (0.7, 1.6, 4.1),
          "cmo": (0.6, 0.6, 1.9), "ms": (0.2, 0.7, 1.1)}


def static(kind, w, s, h, t, er):
    """(Z0, effective permittivity) at low frequency; all lengths in m."""
    if kind == "ms":
        return TL.microstrip_static(w, h, t, er)
    if kind == "sl":
        return TL.stripline_static(w, h, t, er), er
    if kind in ("cpw", "gcpw"):
        return TL.cpw_static(w, s, h, t, er, kind == "gcpw")
    return TL.coupled_microstrip_static(w, s, h, t, er)[kind == "cmo"]


def attenuation(kind, w, s, h, t, er, f=F, cond=COND):
    """Conductor loss (Np/m) of the line without dielectric loss."""
    if kind == "ms":
        g = TL.microstrip(f, w, h, t, er, 0.0, cond)[1]
    elif kind == "sl":
        g = TL.stripline(f, w, h, t, er, 0.0, cond)[1]
    elif kind in ("cpw", "gcpw"):
        g = TL.cpw(f, w, s, h, t, er, 0.0, cond, kind == "gcpw")[1]
    else:
        g = TL.coupled_microstrip(f, w, s, h, t, er, 0.0, cond)[kind == "cmo"][1]
    return g.real


def metres(row):
    w, s, h, t, er = row[:5]
    return w * 25.4e-6, s * 25.4e-6, h * 25.4e-6, t * 1e-6, er


@pytest.mark.parametrize("kind", LINES)
def test_line_formulas_against_the_field_solution(kind):
    rs = TL.surface_resistance(F, COND)
    for row in LINES[kind]:
        z0, ee, r = row[5:]
        z, e = static(kind, *metres(row))
        loss = attenuation(kind, *metres(row)) / (rs * r * 1e3 / (2 * z0))
        errors = [100 * abs(v - 1) for v in (z / z0, e / ee, loss)]
        assert all(x <= y for x, y in zip(errors, LIMITS[kind])), (row, errors)


@pytest.mark.parametrize("kind", ["gcpw", "sl", "cmo", "ms"])
def test_the_reference_values_are_those_of_the_field_solution(kind):
    from line_field import line
    row = LINES[kind][-1]
    z0, ee, r = line(kind, *metres(row))
    assert z0 == pytest.approx(row[5], rel=1e-3) and ee == pytest.approx(row[6], rel=1e-3)
    assert r / 1e3 == pytest.approx(row[7], rel=2e-3)


def test_side_walls_of_a_gap_are_the_conformal_mapping():
    """Schwarz-Christoffel mapping of a gap s between two plates of thickness t (parameter p > 1)."""
    from scipy.special import ellipe, ellipk
    for p in (1 + 1e-3, 1.01, 1.1, 1.5, 3, 10, 100):
        x = (ellipk(1 - 1 / p) - ellipe(1 - 1 / p)) / ellipe(1 / p)                  # t / s
        exact = 2 / math.pi * math.log(math.sqrt(p) * ellipe(1 / p))
        assert TL.gap_walls(x) == pytest.approx(exact, rel=0.02)
    assert TL.gap_walls(0.0) == 0


@pytest.mark.parametrize("er", [1.0, 3.66, 9.8])
def test_wide_gaps_leave_a_single_microstrip(er):
    w, h, t = 1e-3, 0.508e-3, 35e-6
    z, e = TL.microstrip_static(w, h, t, er)
    alone = attenuation("ms", w, 0, h, t, er) * TL.microstrip_static(w, h, t, er)[0]
    assert TL.cpw_static(w, 20 * h, h, t, er, True) == pytest.approx((z, e), rel=1e-9)
    for mode in ("cme", "cmo"):
        assert static(mode, w, 20 * h, h, t, er) == pytest.approx((z, e), rel=5e-3)
        assert attenuation(mode, w, 20 * h, h, t, er) * z == pytest.approx(alone, rel=0.01)
    # the grounds and the second strip only add capacitance to the line, and more of it the closer they are
    gaps = [h * 0.05 * 1.05 ** k for k in range(120)]
    for kind in ("gcpw", "cmo"):
        zs = [static(kind, w, s, h, t, er)[0] for s in gaps]
        assert all(a <= b * (1 + 1e-9) and b / a < 1.05 for a, b in zip(zs, zs[1:])) and zs[-1] <= z * 1.001


@pytest.mark.parametrize("kind", LINES)
def test_thin_metal_joins_the_line_without_thickness(kind):
    w, s, h, er = 0.4e-3, 0.2e-3, 0.8e-3, 3.66
    thin, none = static(kind, w, s, h, 1e-9, er), static(kind, w, s, h, 0.0, er)
    assert thin == pytest.approx(none, rel=2e-4)
    # thicker metal: less impedance, and never a jump
    zs = [static(kind, w, s, h, t, er)[0] for t in (0.0, 1e-6, 5e-6, 18e-6, 35e-6, 70e-6)]
    assert all(b < a for a, b in zip(zs, zs[1:])) and zs[-1] > 0.75 * zs[0]
    # the loss of metal without thickness is that of 1 um
    assert attenuation(kind, w, s, h, 0.0, er) == pytest.approx(attenuation(kind, w, s, h, 1e-6, er), rel=0.02)


@pytest.mark.parametrize("kind", LINES)
def test_conductor_loss_follows_the_surface_resistance(kind):
    line = (0.4e-3, 0.2e-3, 0.8e-3, 18e-6, 1.0)
    a = attenuation(kind, *line)
    assert attenuation(kind, *line, f=4 * F) == pytest.approx(2 * a) and attenuation(kind, *line, cond=COND / 4) == \
        pytest.approx(2 * a) and attenuation(kind, *line, cond=0.0) == 0


# Z0 (ohm) and effective permittivity at 1, 6, 11, 16, 21 and 26 GHz from the FEM solve of the cross-section
# (solver/xsection.py), up to the first higher mode; W, S, H (mm), T (um), er
FEM_F = [1e9, 6e9, 11e9, 16e9, 21e9, 26e9]
FEM = [
    ("ms", (1.08, 0, 0.508, 35, 3.66), (49.75, 49.84, 50.07, 50.46, 50.99, 51.63),
     (2.813, 2.839, 2.875, 2.916, 2.958, 2.999)),
    ("ms", (0.3, 0, 0.508, 35, 3.66), (92.04, 92.18, 92.55, 93.16, 94.02, 95.12),
     (2.549, 2.563, 2.584, 2.610, 2.638, 2.668)),
    ("ms", (0.25, 0, 0.254, 17, 9.8), (48.18, 48.17, 48.18, 48.25, 48.40, 48.64),
     (6.339, 6.383, 6.450, 6.531, 6.622, 6.717)),
    ("ms", (2.9, 0, 1.5, 35, 4.4), (49.18, 50.03, 52.16, 54.95),
     (3.324, 3.471, 3.639, 3.774)),
    ("cme", (0.86, 0.17, 0.508, 35, 3.66), (69.37, 69.52, 69.90, 70.53, 71.34, 72.28),
     (2.955, 2.991, 3.036, 3.083, 3.129, 3.171)),
    ("cmo", (0.86, 0.17, 0.508, 35, 3.66), (39.43, 39.41, 39.37, 39.33, 39.34, 39.43),
     (2.357, 2.361, 2.372, 2.388, 2.410, 2.437)),
    ("cme", (0.25, 0.1, 0.254, 17, 9.8), (60.13, 60.11, 60.12, 60.26, 60.53, 60.93),
     (6.956, 7.031, 7.132, 7.248, 7.371, 7.495)),
    ("cmo", (0.25, 0.1, 0.254, 17, 9.8), (33.51, 33.51, 33.47, 33.42, 33.37, 33.32),
     (5.221, 5.227, 5.242, 5.265, 5.296, 5.335)),
    ("cme", (1.5, 0.5, 0.762, 35, 2.2), (76.00, 76.40, 77.21, 78.29, 79.53, 80.85),
     (1.912, 1.930, 1.952, 1.973, 1.993, 2.011)),
    ("cmo", (1.5, 0.5, 0.762, 35, 2.2), (51.71, 51.70, 51.69, 51.77, 51.99, 52.40),
     (1.677, 1.680, 1.688, 1.699, 1.714, 1.731)),
    ("cme", (1.0, 1.0, 0.8, 35, 4.4), (68.99, 69.47, 70.69, 72.44, 74.51, 76.71),
     (3.405, 3.485, 3.578, 3.662, 3.734, 3.794)),
    ("cmo", (1.0, 1.0, 0.8, 35, 4.4), (54.74, 54.62, 54.55, 54.77, 55.46, 56.72),
     (2.883, 2.904, 2.953, 3.022, 3.105, 3.196)),
]


def over_frequency(kind, dims):
    """[(Z0, effective permittivity)] at the frequencies of the FEM values."""
    w, s, h, t, er = dims[0] * 1e-3, dims[1] * 1e-3, dims[2] * 1e-3, dims[3] * 1e-6, dims[4]
    out = []
    for f in FEM_F:
        z0, g = TL.microstrip(f, w, h, t, er, 0, 0) if kind == "ms" else \
            TL.coupled_microstrip(f, w, s, h, t, er, 0, 0)[kind == "cmo"]
        out.append((z0, (g.imag * TL.C0 / (2 * math.pi * f)) ** 2))
    return out


@pytest.mark.parametrize("kind,dims,z0,ee", FEM)
def test_microstrip_over_frequency_follows_the_fem(kind, dims, z0, ee):
    for f, (z, e), z_fem, e_fem in zip(FEM_F, over_frequency(kind, dims), z0, ee):
        assert z == pytest.approx(z_fem, rel=0.011) and e == pytest.approx(e_fem, rel=0.012), f


def test_strips_wider_than_the_published_range():
    """A strip wider than ten substrate heights adds the capacitance it adds to a single line."""
    from line_field import line
    w, s, h, t, er = 30e-3, 0.5e-3, 1e-3, 35e-6, 3.66
    for kind in ("cme", "cmo"):
        z0, ee, _ = line(kind, w, s, h, t, er)
        z, e = static(kind, w, s, h, t, er)
        assert z == pytest.approx(z0, rel=0.012) and e == pytest.approx(ee, rel=0.02)
        around = [static(kind, k * h, s, h, t, er)[0] for k in (9.99, 10.01)]
        assert around[0] == pytest.approx(around[1], rel=3e-3)               # no jump where the range ends


def test_impedance_has_a_value_far_outside_the_range():
    for er in (1.0, 1.01, 2.2, 9.8, 80.0):
        for f in (0.0, 1e3, 1e9, 1e11, 1e12):
            for w, s in ((1e-6, 1e-6), (1e-3, 1e-5), (0.1, 0.1)):
                z, _ = TL.microstrip(f, w, 1e-3, 1e-6, er, 0.01, COND)
                (ze, _), (zo, _) = TL.coupled_microstrip(f, w, s, 1e-3, 1e-6, er, 0.01, COND)
                low, (le, lo) = TL.microstrip_static(w, 1e-3, 1e-6, er)[0], [
                    m[0] for m in TL.coupled_microstrip_static(w, s, 1e-3, 1e-6, er)]
                assert all(0.8 < a / b < 2.2 for a, b in ((z, low), (ze, le), (zo, lo))), (er, f, w, s)
