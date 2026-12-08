"""Coupled microstrip of the circuit simulator (Kirschning-Jansen): the static even and odd mode effective
permittivity against a 2D finite-difference field solution (zero-thickness strips, 0.508 mm, er 3.66), the limit
of far apart lines and the dispersion."""
import math

import pytest

from hertzon.solver import tlines as T

H, ER = 0.508e-3, 3.66
# (w, s): even, odd effective permittivity of a graded-grid finite-difference solution (h/60 at the strip edges,
# box 60 h, converged to about 0.1 %)
FIELD = {(0.571671e-3, 2.08e-3): (2.7916, 2.6505), (0.571671e-3, 1.0e-3): (2.8638, 2.5647),
         (0.571671e-3, 4.064e-3): (2.7466, 2.6968), (0.571671e-3, 2.54e-3): (2.7741, 2.6678),
         (1.08135e-3, 1.5717e-3): (2.9571, 2.7439)}


@pytest.mark.parametrize("w,s", list(FIELD))
def test_static_modes_match_the_field_solution(w, s):
    (_, ee), (_, eo) = T.coupled_microstrip_static(w, s, H, 0.0, ER)
    fe, fo = FIELD[(w, s)]
    assert abs(ee / fe - 1) < 4e-3 and abs(eo / fo - 1) < 4e-3


def test_far_apart_lines_are_single_lines():
    w = 1.08135e-3
    z0, e0 = T.microstrip_static(w, H, 0.0, ER)
    (ze, ee), (zo, eo) = T.coupled_microstrip_static(w, 30 * H, H, 0.0, ER)
    assert abs(ee / e0 - 1) < 3e-3 and abs(eo / e0 - 1) < 3e-3
    assert abs(ze / z0 - 1) < 1e-2 and abs(zo / z0 - 1) < 1e-2


def test_coupling_at_four_substrate_heights_is_not_negligible():
    """The even mode of a 70 ohm pair at a gap of 4 h is still 2.7 % slower than the single line: the circuit
    from a 3D layout takes such lines as coupled."""
    w = 0.571671e-3
    _, e0 = T.microstrip_static(w, H, 0.0, ER)
    (_, ee), _ = T.coupled_microstrip_static(w, 4 * H, H, 0.0, ER)
    assert ee / e0 - 1 > 0.02


def test_dispersion_and_thickness():
    w, s = 0.571671e-3, 1.0e-3
    (_, ge1), (_, go1) = T.coupled_microstrip(1e9, w, s, H, 0.0, ER, 0.0, 5.8e7)
    (_, ge2), (_, go2) = T.coupled_microstrip(20e9, w, s, H, 0.0, ER, 0.0, 5.8e7)

    def eeff(g, f):
        return (g.imag * T.C0 / (2 * math.pi * f)) ** 2
    assert eeff(ge2, 20e9) > eeff(ge1, 1e9) and eeff(go2, 20e9) > eeff(go1, 1e9)
    # copper thickness: more field in the air, lower effective permittivity, more so in the odd mode
    (_, e0), (_, o0) = T.coupled_microstrip_static(w, s, H, 0.0, ER)
    (_, et), (_, ot) = T.coupled_microstrip_static(w, s, H, 35e-6, ER)
    assert et < e0 and ot < o0
