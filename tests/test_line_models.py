"""Coplanar waveguide closed form and the FEM solve of a line cross-section (solver/xsection.py): the full-wave line
model of the circuit simulator and the simulation of the transmission line calculator."""
import threading
import time

import numpy as np
import pytest
from line_field import line as field

from hertzon.model import circuit as CK
from hertzon.model import line_calc as LC
from hertzon.model.circuit import TYPES, Wire
from hertzon.model.circuit import Component as C
from hertzon.model.design import Design, Project, circuit_setup
from hertzon.solver import tlines as TL
from hertzon.solver import xsection as XS
from hertzon.solver.circuit import CircuitError, analyze, cross_sections, element_y


def test_coplanar_closed_form():
    z_air, ee_air = TL.cpw_static(1e-3, 0.2e-3, 0.508e-3, 0.0, 3.66, False)
    z_gnd, ee_gnd = TL.cpw_static(1e-3, 0.2e-3, 0.508e-3, 0.0, 3.66, True)
    z_t, _ = TL.cpw_static(1e-3, 0.2e-3, 0.508e-3, 35e-6, 3.66, False)
    assert 1 < ee_air < (3.66 + 1) / 2 < ee_gnd < 3.66      # a ground under the substrate pulls the field in
    assert z_gnd < z_air and z_t < z_air                   # ... and lowers the impedance, like thick metal
    z1, g1 = TL.cpw(1e9, 1e-3, 0.2e-3, 0.508e-3, 35e-6, 3.66, 0.0037, 5.8e7)
    z2, g2 = TL.cpw(20e9, 1e-3, 0.2e-3, 0.508e-3, 35e-6, 3.66, 0.0037, 5.8e7)
    assert (g2.imag / 20) ** 2 > (g1.imag / 1) ** 2         # dispersion: eeff rises with frequency
    assert 0 < g1.real < g2.real


def test_grid_and_interpolation():
    assert XS.grid_fmax(6e9) == 1e10 and XS.grid_fmax(10e9) == 1e10 and XS.grid_fmax(1.1e9) == 2e9
    xs = XS.XSec("MS", 1.1e-3, 0.0, 0.508e-3, 35e-6, 3.66, 0.0037)
    fr = XS.grid(1e10)
    beta = 2 * np.pi * fr * np.sqrt(np.linspace(2.80, 2.90, len(fr))) / TL.C0
    tb = XS.Table(xs, fr, 1e-11 * fr + 1j * beta, np.full(len(fr), 50.0))
    z0, g = tb.at(fr[3], 0.0)
    assert z0 == 50 and g == pytest.approx(complex(1e-11 * fr[3], beta[3]))
    z0, g = tb.at(0.0, 5.8e7)                               # below the grid: held, no loss at DC
    assert g == 0 and z0 == 50
    z0, g = tb.at(1e8, 0.0)                                 # ... but the permittivity falls to that of zero frequency
    ee = (g.imag * TL.C0 / (2 * np.pi * 1e8)) ** 2
    assert 2.785 < ee < 2.80 and g.real == pytest.approx(1e-3)
    assert xs.key(fr) != XS.XSec("MS", 1.2e-3, 0.0, 0.508e-3, 35e-6, 3.66, 0.0037).key(fr)
    assert xs.key(fr) != XS.XSec("MS", 1.1e-3, 0.0, 0.508e-3, 35e-6, 3.66, 0.0037, 25e-6, 3.5, 0.025).key(fr)


def test_tiny_lines_are_solved_at_a_higher_frequency():
    """Where a line is tiny against the wavelength, its mode problem is ill conditioned."""
    xs = XS.XSec("MS", 1.1e-3, 0.0, 0.508e-3, 35e-6, 3.66, 0.0037)
    assert XS.usable(xs, [1e6, 1e8]) == pytest.approx([2e6 / 3.66 ** 0.5 / 0.508e-3])
    assert XS.usable(xs, XS.grid(2e10)) == pytest.approx(XS.grid(2e10))
    narrow = XS.usable(XS.XSec("CMSO", 0.1e-3, 0.02e-3, 0.5e-3, 35e-6, 4.0, 0.0), [1e9])
    assert narrow == pytest.approx([5e9])


def _through(tmp_path, line):
    p = Project()
    p.path = str(tmp_path / "lines.hzn")
    d = Design(name="Net", kind="circuit")
    d.components = [C("Sub1", "SUBST", -200, 200, props=dict(TYPES["SUBST"].props)),
                    C("Port1", "PORT", 0, 40, 0, {"Z0": "50ohm"}), line, C("Port2", "PORT", 160, 40, 0, {"Z0": "50ohm"})]
    d.wires = [Wire([[0, 0], [40, 0]]), Wire([[120, 0], [160, 0]])]
    st = circuit_setup()
    st.sweeps[0].props.update(Distribution="Linear Count", Start="1GHz", Stop="10GHz", Count="10")
    d.setups = [st]
    p.designs.append(d)
    return p, d


def test_full_wave_line_model_against_the_closed_form(tmp_path):
    line = C("MS1", "MLIN", 80, 0, 0, {"Subst": "Sub1", "W": "1.1mm", "L": "20mm"})
    p, d = _through(tmp_path, line)
    f = np.linspace(1e9, 10e9, 10)
    cf = analyze(p, d, f).S
    d.settings[CK.LINE_MODEL] = "Full wave"
    t = time.time()
    fw = analyze(p, d, f).S
    first = time.time() - t
    assert len(list(XS.cache_dir(p.path).glob("*.npz"))) == 1
    # the same line: phase within 0.5 percent, matched near 50 ohm, only the line loss
    ph_cf, ph_fw = np.unwrap(np.angle(cf[:, 1, 0])), np.unwrap(np.angle(fw[:, 1, 0]))
    assert np.allclose(ph_fw, ph_cf, rtol=0.005)
    assert np.all(np.abs(fw[:, 0, 0]) < 0.1) and np.all(np.abs(fw[:, 1, 0]) > 0.97)
    # the length is applied in the circuit: a longer line needs no new solve
    line.props["L"] = "30mm"
    t = time.time()
    analyze(p, d, f)
    assert time.time() - t < first / 3 and len(list(XS.cache_dir(p.path).glob("*.npz"))) == 1


K_ROUGH = pytest.approx(1.939, abs=1e-3)           # copper with 1.8 um RMS at 10 GHz


def _loss(p, d, f=10e9):
    """Attenuation (Np) of the through line: that of the matched line, whatever its impedance."""
    s = analyze(p, d, np.array([f])).S[0]
    return float(np.arccosh((1 - s[0, 0] ** 2 + s[1, 0] ** 2) / (2 * s[1, 0])).real)


@pytest.mark.parametrize("kind,props", [("MLIN", {"W": "1.1mm"}), ("SLIN", {"W": "0.25mm"}),
                                        ("CPWLIN", {"W": "1mm", "S": "0.2mm", "Backed": "True"}),
                                        ("CPWLIN", {"W": "1mm", "S": "0.2mm", "Backed": "False"}), ("COAX", {})])
def test_surface_roughness_of_circuit_lines(tmp_path, kind, props):
    """The roughness multiplies the conductor loss of a line, and nothing else."""
    line = C("X1", kind, 80, 0, 0, {**TYPES[kind].props, "L": "20mm", **props})
    p, d = _through(tmp_path, line)
    metal = line.props if kind == "COAX" else d.components[0].props         # a coaxial line has its own conductor
    smooth = _loss(p, d)
    cond = metal["Cond"]
    metal["Cond"] = "1e30"
    no_metal_loss = _loss(p, d)
    metal.update(Cond=cond, Roughness="1.8um")
    assert (_loss(p, d) - no_metal_loss) / (smooth - no_metal_loss) == K_ROUGH
    del metal["Roughness"]                                                  # a project from before the field
    assert _loss(p, d) == smooth
    metal["Roughness"] = "-1um"
    with pytest.raises(CircuitError, match="roughness must not be negative"):
        _loss(p, d)


def test_surface_roughness_of_coupled_lines():
    """Even and odd mode, through the admittance matrix of the element."""
    c = C("MSC1", "MCLIN", 0, 0, 0, dict(TYPES["MCLIN"].props))
    q = {"W": 1e-3, "S": 0.3e-3, "L": 10e-3}
    s = dict(er=3.66, h=0.508e-3, t=35e-6, tand=0.0, cond=5.8e7, rq=1.8e-6)
    k = TL.roughness_factor(10e9, 5.8e7, 1.8e-6)
    assert k == K_ROUGH
    rough = element_y(c, 10e9, (q, s))
    assert np.allclose(rough, element_y(c, 10e9, (q, dict(s, rq=0.0, cond=5.8e7 / k ** 2))), rtol=1e-12)
    assert not np.allclose(rough.real, element_y(c, 10e9, (q, dict(s, rq=0.0))).real, rtol=1e-3)


def test_surface_roughness_of_full_wave_lines(tmp_path, monkeypatch):
    """The cross-section is that of the smooth line, so nothing is solved again; the loss added to it follows."""
    line = C("MS1", "MLIN", 80, 0, 0, {"Subst": "Sub1", "W": "1.1mm", "L": "20mm"})
    p, d = _through(tmp_path, line)
    xs = cross_sections(p, d)["MS1"]
    g = 2 * np.pi * 10e9 / TL.C0 * np.sqrt(2.9)
    table = XS.Table(xs, np.array([10e9]), np.array([complex(0.0, g)]), np.array([50.0]))
    q, s = {"W": 1.1e-3, "L": 20e-3}, dict(er=3.66, h=0.508e-3, t=35e-6, tand=0.0, cond=5.8e7)

    def gamma(rq):
        y = element_y(line, 10e9, (q, dict(s, rq=rq)), table)
        return np.arccosh(-y[0, 0] / y[0, 1]).real
    assert gamma(1.8e-6) / gamma(0.0) == K_ROUGH
    d.components[0].props["Roughness"] = "1.8um"
    assert cross_sections(p, d)["MS1"] == xs


def test_full_wave_coplanar_line(tmp_path):
    line = C("CPW1", "CPWLIN", 80, 0, 0, {"Subst": "Sub1", "W": "1mm", "S": "0.2mm", "L": "15mm", "Backed": "True"})
    p, d = _through(tmp_path, line)
    assert cross_sections(p, d)["CPW1"].kind == "GCPW"
    d.settings[CK.LINE_MODEL] = "Full wave"
    r = analyze(p, d, np.linspace(1e9, 10e9, 10))
    assert np.all(np.isfinite(r.S)) and np.allclose(r.S, r.S.transpose(0, 2, 1))
    tb = XS.load(cross_sections(p, d)["CPW1"], XS.grid(1e10), XS.cache_dir(p.path))
    zcf, gcf = TL.cpw(5e9, 1e-3, 0.2e-3, 0.508e-3, 35e-6, 3.66, 0.0037, 5.8e7, True)
    z, g = tb.at(5e9, 5.8e7)
    assert abs(g.imag / gcf.imag - 1) < 0.01 and abs(z / zcf - 1) < 0.01 and abs(g.real / gcf.real - 1) < 0.05


# ---- Simulate with FEM ------------------------------------------------------------------------------------
def test_solder_mask_covers_laminate_and_copper():
    def area(copper, end, m, t=35e-6):
        rects = XS._coat(copper, end, 0.5e-3, t, m)
        for i, (a0, a1, b0, b1) in enumerate(rects):
            assert a1 > a0 and b1 > b0
            assert all(a1 <= c0 + 1e-12 or c1 <= a0 + 1e-12 for c0, c1, *_ in rects[i + 1:])     # side by side
        return sum((a1 - a0) * (b1 - b0) for a0, a1, b0, b1 in rects)
    t, m = 35e-6, 25e-6
    # half of a strip: the coat of the flat board and that of one side wall
    assert area([(0.0, 0.5e-3)], 3e-3, m) == pytest.approx(3e-3 * m + t * m)
    # a gap of 0.2 mm has two side walls, one of 40 um (less than two coats) is full up to the top of the coat
    assert area([(0.0, 0.5e-3), (0.7e-3, 3e-3)], 3e-3, m) == pytest.approx(3e-3 * m + 2 * t * m)
    assert area([(0.0, 0.5e-3), (0.54e-3, 3e-3)], 3e-3, m) == pytest.approx(3e-3 * m + t * 40e-6)


MASK = {"Tm": 25e-6, "ErM": 3.5, "TanDM": 0.0}
SUB = {"H": 0.508e-3, "T": 35e-6, "Er": 3.66, "TanD": 0.0, "Cond": 5.8e7}


@pytest.mark.parametrize("kind,values,mask,modes", [
    ("Grounded coplanar waveguide", {"W": 1e-3, "S": 0.1e-3} | SUB, MASK, ("gcpw",)),
    ("Coupled microstrip", {"W": 0.86e-3, "S": 0.17e-3} | SUB, MASK, ("cme", "cmo")),
    ("Stripline", {"W": 0.4e-3, "B": 1e-3, "T": 17e-6, "Er": 3.66, "TanD": 0.0, "Cond": 5.8e7}, None, ("sl",)),
])
def test_simulation_against_the_field_solution(kind, values, mask, modes, tmp_path, monkeypatch):
    """The FEM and the finite volumes of tests/line_field.py are independent of each other: Z0 agrees within 0.4 %, the
    effective permittivity within 0.2 %. The solder mask lowers Z0 of these lines by 1 to 6 %."""
    monkeypatch.setattr(XS, "cache_dir", lambda project_path: tmp_path)
    solved = LC.simulate(kind, values, 1e9, mask)
    dims = values["W"], values.get("S", 0.0), values.get("H", values.get("B")), values["T"], values["Er"]
    for (z0, g), mode in zip(solved, modes, strict=True):
        z_ref, e_ref, _ = field(mode, *dims, (mask["Tm"], mask["ErM"]) if mask else (0.0, 1.0))
        assert z0 == pytest.approx(z_ref, rel=5e-3)
        assert (g.imag * TL.C0 / (2 * np.pi * 1e9)) ** 2 == pytest.approx(e_ref, rel=3e-3)
        if mask:
            assert 0.93 < z0 / field(mode, *dims)[0] < 0.99
    assert g.real == pytest.approx(LC.formulas(kind, values, 1e9)[-1][1].real, rel=0.1)    # loss of the formulas
    start = time.time()                         # the results are kept
    assert LC.simulate(kind, values, 1e9, mask) == solved and time.time() - start < 1
    assert not [f for f in tmp_path.iterdir() if f.is_dir()]


def test_simulation_can_be_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(XS, "cache_dir", lambda project_path: tmp_path)
    stop, seen = threading.Event(), []
    run = XS._process

    def watched(cmd, env, event):
        threading.Timer(1.0, event.set).start()
        try:
            return run(cmd, env, event)
        finally:
            seen.append(time.time())
    monkeypatch.setattr(XS, "_process", watched)
    start = time.time()
    with pytest.raises(XS.XSecStopped):
        LC.simulate("Microstrip", {"W": 1.1e-3} | SUB, 1e9, None, stop=stop)
    assert len(seen) == 1 and time.time() - start < 5       # no second attempt
    assert not list(tmp_path.iterdir())
