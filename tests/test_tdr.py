"""TDR: impedance over time from S-parameters, against lines with known answers (no FEM solve)."""
import numpy as np
import pytest

from hertzon.solver import tdr as T

PS = 1e-12


def line(f, sections, load=50.0, z0=50.0):
    """S-matrices (frequency x 2 x 2) of line sections (Z in ohm, one-way delay in s, loss in Np at 1 GHz) in a row."""
    f = np.asarray(f, float)
    A = np.tile(np.eye(2, dtype=complex), (len(f), 1, 1))
    for z, d, *loss in sections:
        g = 2j * np.pi * f * d + (loss[0] * np.sqrt(f / 1e9) if loss else 0)
        A = A @ np.moveaxis(np.array([[np.cosh(g), z * np.sinh(g)], [np.sinh(g) / z, np.cosh(g)]]), 2, 0)
    (a, b), (c, d) = (A[:, 0, 0], A[:, 0, 1]), (A[:, 1, 0], A[:, 1, 1])
    za, zb = z0, load
    den = a * zb + b + c * za * zb + d * za
    S = np.empty((len(f), 2, 2), complex)
    S[:, 0, 0] = (a * zb + b - c * za * zb - d * za) / den
    S[:, 1, 1] = (-a * zb + b - c * za * zb + d * za) / den
    S[:, 0, 1] = S[:, 1, 0] = 2 * np.sqrt(za * zb) / den
    return S


def ports(**kw):
    return [{"number": k, "name": f"P{k}", "kind": "Wave Port", "modes": 1, **kw} for k in (1, 2)]


def data(f, S, z0=(50.0, 50.0), **kw):
    return {"freq": np.asarray(f, float), "S": S, "z0": np.asarray(z0), "ports": ports(renorm_ohm=50.0), **kw}


def sweep(step, stop):
    return step * np.arange(1, int(round(stop / step)) + 1)


def at(r, t, row=0):
    return float(np.interp(t, r["time"], r["rows"][row]["z"]))


def test_sections_show_their_impedance_and_the_earlier_reflections():
    """Air, er 2.25, air between 50 ohm: the plateaus of the ideal step (lattice of reflections)."""
    za = 376.730313668 * 0.2
    zd, ta = za / 1.5, 0.04 / 299792458
    r = T.tdr(data(sweep(1e8, 1e10), line(sweep(1e8, 1e10), [(za, ta), (zd, 1.5 * ta), (za, ta)])))
    assert at(r, 130 * PS) == pytest.approx(75.35, abs=0.05)
    assert at(r, 450 * PS) == pytest.approx(51.05, abs=0.1)
    assert at(r, 800 * PS) == pytest.approx(72.92, abs=0.1)
    assert at(r, r["time"][-1]) == pytest.approx(50, abs=0.5)
    assert r["time"][0] < 0 and at(r, r["time"][0]) == pytest.approx(50, abs=0.05)
    assert r["rise"] == pytest.approx(99 * PS, rel=0.03)
    assert at(r, 130 * PS, 1) == pytest.approx(75.35, abs=0.05)            # the same from the other port


@pytest.mark.parametrize("stop, rise", [(10e9, 100), (20e9, 50), (40e9, 25)])
def test_rise_time_follows_from_the_stop_frequency(stop, rise):
    f = sweep(1e8, stop)
    assert T.tdr(data(f, line(f, [(60, 200 * PS)])))["rise"] == pytest.approx(rise * PS, rel=0.05)


def test_the_value_at_0_hz_comes_from_causality():
    """A load of 75 ohm behind 50 ohm: S at 0 Hz is 0.2, which no sweep contains. A polynomial through the lowest
    frequencies misses it behind a long line; causality does not."""
    f = sweep(1e8, 2e10)
    for load in (25.0, 75.0, 150.0):
        r = T.tdr(data(f, line(f, [(50, 1000 * PS)], load), z0=(50.0, load)))        # port 2 refers to its load
        assert at(r, 1000 * PS) == pytest.approx(50, abs=0.05)


def test_ports_are_referred_to_one_impedance():
    """The same line with S-parameters that refer to other impedances: renormalized to 75 ohm, and as a wave port that
    is not renormalized to a Zo which changes over frequency."""
    f = sweep(1e8, 2e10)
    sec = [(75, 150 * PS), (40, 150 * PS)]
    want = T.tdr(data(f, line(f, sec)))
    got = T.tdr(data(f, line(f, sec, 75.0, 75.0), z0=(75.0, 75.0), ports=ports(renorm_ohm=75.0)))
    np.testing.assert_allclose(got["rows"][0]["z"], want["rows"][0]["z"], rtol=1e-6)
    zo = 60 + 20 * f / f[-1]
    S = line(f, sec, zo, zo)
    got = T.tdr(data(f, S, z0=(60.0, 60.0), ports=ports(), zo=np.stack([zo, zo], 1).astype(complex)))
    np.testing.assert_allclose(got["rows"][0]["z"], want["rows"][0]["z"], rtol=1e-6)
    # the reference of the report: the impedance of the line stays
    assert at(T.tdr(data(f, line(f, sec)), 75.0), 150 * PS) == pytest.approx(75, abs=0.1)


def test_reference_of_a_line_half_a_wavelength_long():
    """A lossless through line has no Z matrix where it is half a wavelength long."""
    f = sweep(1e8, 2e10)
    S = line(f, [(50, 1000 * PS)])                              # half a wavelength at 0.5 GHz, 1 GHz, ...
    out = T.refer_to(S, np.full((len(f), 2), 50.0), np.array([75.0, 75.0]))
    np.testing.assert_allclose(out, line(f, [(50, 1000 * PS)], 75.0, 75.0), atol=1e-9)


@pytest.mark.parametrize("f, words", [
    (np.linspace(2e8, 2e10, 199), "from 0.1GHz to 20GHz in steps of 0.1GHz"),           # starts at two steps
    (np.linspace(2e9, 3e9, 201), "starts at its step size"),                             # a narrow band
    (np.linspace(1e7, 1.001e10, 101), "starts at 10MHz with steps of 0.1GHz"),
    (np.geomspace(1e8, 1e10, 100), "evenly spaced"),
    (np.linspace(1e9, 1e10, 10), "too few"),
    (np.array([1e10]), "sweep over frequency")])
def test_unsuitable_sweeps_are_refused_with_the_sweep_that_is_needed(f, words):
    with pytest.raises(T.TdrError, match=words):
        T.tdr(data(f, line(f, [(75, 100 * PS)])))


def test_start_a_little_off_the_step():
    """10 MHz to 10 GHz with 1001 points: steps of 9.99 MHz."""
    f = np.linspace(1e7, 1e10, 1001)
    r = T.tdr(data(f, line(f, [(75, 400 * PS), (50, 400 * PS)])))
    assert at(r, 400 * PS) == pytest.approx(75, abs=0.1)


@pytest.mark.parametrize("trip", [6e-9, 12e-9])
def test_too_long_for_the_step_is_refused_and_the_step_named_works(trip):
    """At 0.1 GHz the trace repeats after 10 ns. A round trip of 12 ns looks like one of 2 ns in S(1,1) alone: the
    transmission shows it."""
    f = sweep(1e8, 1e10)
    sec = [(75, trip / 2)]
    with pytest.raises(T.TdrError, match="too coarse: the trace repeats after 10 ns.*in steps of 20MHz") as e:
        T.tdr(data(f, line(f, sec)))
    assert "20MHz" in str(e.value)
    f = sweep(2e7, 1e10)
    assert at(T.tdr(data(f, line(f, sec))), trip / 2) == pytest.approx(75, abs=0.2)


def test_random_lines_are_right_or_refused():
    """150 random lines up to a round trip of 6 ns: within 2 ohm of a sweep with ten times finer steps, or refused.
    Those up to 1 ns are all shown."""
    rng = np.random.default_rng(7)
    f, fine = sweep(1e8, 2e10), sweep(1e7, 2e10)
    shown = worst = 0
    for k in range(150):
        trip = (1e-9, 3e-9, 6e-9)[k % 3]
        n = rng.integers(2, 6)
        sec = [(rng.uniform(30, 90), d) for d in rng.dirichlet(np.ones(n) * 3) * trip / 2]
        try:
            r = T.tdr(data(f, line(f, sec)))
            refused = "error" in r["rows"][0]
        except T.TdrError:
            refused = True
        if refused:
            assert trip > 1e-9
            continue
        shown += 1
        ref = T.step_response(fine, line(fine, sec)[:, 0, 0])
        z = np.interp(r["time"], ref["t"], T.impedance(ref["rho"], 50.0))
        worst = max(worst, np.max(np.abs(z - r["rows"][0]["z"])))
    assert worst < 2 and shown > 60


def test_open_end_is_infinite_not_negative():
    f = sweep(1e8, 2e10)
    S = np.exp(-2j * np.pi * f * 300 * PS)[:, None, None]
    r = T.tdr({"freq": f, "S": S, "z0": np.array([50.0]), "ports": [{"number": 1, "name": "1", "kind": "lumped"}]})
    z = r["rows"][0]["z"]
    assert np.all(z > 0) and z[-1] > 1e4


def test_waveguide_modes_are_refused_by_name():
    f = sweep(1e8, 2e10)
    k0, kc = 2 * np.pi * f / 299792458, np.pi / 22.86e-3
    gamma = np.emath.sqrt(kc ** 2 - k0 ** 2)
    with pytest.raises(T.TdrError, match="P1 is a waveguide mode with a cutoff"):
        T.tdr(data(f, line(f, [(75, 100 * PS)]), ports=ports(), gamma=np.stack([gamma, gamma], 1)))
