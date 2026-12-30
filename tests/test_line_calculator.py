"""Tools > Transmission Line Calculator: the closed forms against textbook values, synthesis round trips and the
dialog."""
import math
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # an xcb QApplication breaks the focus of later tests

from hertzon.model import line_calc as LC

SUB = {"H": 0.508e-3, "T": 35e-6, "Er": 3.66, "TanD": 0.0037, "Cond": 5.8e7}


def test_waveguide_wr90_textbook():
    """WR-90 (22.86 x 10.16 mm, air): TE10 cutoff 6.557 GHz, copper loss about 0.11 dB/m at 10 GHz (Pozar)."""
    r = LC.analyze("Rectangular waveguide", {"A": 22.86e-3, "Bw": 10.16e-3, "Er": 1.0, "TanD": 0.0, "Cond": 5.8e7}, 10e9)
    assert r.values["fc"] == pytest.approx(6.557e9, rel=1e-3)
    assert r.values["alpha"] * LC.NP_TO_DB == pytest.approx(0.110, rel=0.05)
    lg = LC.C0 / 10e9 / math.sqrt(1 - (6.557 / 10) ** 2)
    assert r.values["lambda_g"] == pytest.approx(lg, rel=1e-3)
    assert not r.warnings
    below = LC.analyze("Rectangular waveguide", {"A": 22.86e-3, "Bw": 10.16e-3, "Er": 1.0, "TanD": 0, "Cond": 5.8e7}, 5e9)
    assert any("cutoff" in w for w in below.warnings)


def test_coax_and_microstrip_synthesis():
    v = {"Di": 1.0e-3, "Do": 3e-3, "Er": 1.0, "TanD": 0.0, "Cond": 5.8e7}
    out = LC.synthesize("Coaxial line", v, 1e9, "Do", {"Z0": 50})
    assert out["Do"] / out["Di"] == pytest.approx(math.exp(50 * 2 * math.pi / LC.ETA0), rel=1e-6)
    out = LC.synthesize("Microstrip", dict(W=0.5e-3, **SUB), 5e9, "W", {"Z0": 50})
    assert 1.0e-3 < out["W"] < 1.2e-3                       # 50 ohm on 0.508 mm RO4350B: about 1.1 mm
    assert LC.analyze("Microstrip", out, 5e9).values["Z0"] == pytest.approx(50, rel=1e-6)
    for kind, key in (("Stripline", "W"), ("Coplanar waveguide", "S"), ("Grounded coplanar waveguide", "W")):
        v = {p.key: 0 for p in LC.TYPES[kind].params} | SUB | {"W": 1e-3, "S": 0.2e-3, "B": 1e-3}
        out = LC.synthesize(kind, v, 5e9, key, {"Z0": 50})
        assert LC.analyze(kind, out, 5e9).values["Z0"] == pytest.approx(50, rel=1e-5), kind


def test_coupled_microstrip_synthesis_of_even_and_odd():
    out = LC.synthesize("Coupled microstrip", dict(W=1e-3, S=0.3e-3, **SUB), 5e9, ("W", "S"),
                        {"Z0e": 60, "Z0o": 42})
    r = LC.analyze("Coupled microstrip", out, 5e9)
    assert r.values["Z0e"] == pytest.approx(60, rel=1e-4) and r.values["Z0o"] == pytest.approx(42, rel=1e-4)
    assert r.values["Zdiff"] == pytest.approx(84, rel=1e-4)


def test_siw_effective_width_cutoff_and_rules():
    v = {"W": 11e-3, "D": 0.6e-3, "P": 1e-3, "H": 0.508e-3, "Er": 2.2, "TanD": 0.0009, "Cond": 5.8e7}
    r = LC.analyze("SIW", v, 10e9)
    a = 11e-3 - 1.08 * 0.36e-6 / 1e-3 + 0.1 * 0.36e-6 / 11e-3
    assert r.values["W_eff"] == pytest.approx(a)
    assert r.values["fc"] == pytest.approx(LC.C0 / (2 * a * math.sqrt(2.2)))
    assert not r.warnings
    out = LC.synthesize("SIW", v, 15e9, "W", {"fc": 9e9})
    assert LC.analyze("SIW", out, 15e9).values["fc"] == pytest.approx(9e9, rel=1e-6)
    leaky = LC.analyze("SIW", dict(v, P=1.5e-3), 10e9)
    assert any("p > 2d" in w for w in leaky.warnings)


def _line(kind, **values):
    from hertzon.model.expr import Evaluator
    ev = Evaluator(model_unit="mm")
    return {p.key: ev.length(p.default) if p.kind == "length" else ev.value(p.default)
            for p in LC.TYPES[kind].params} | values


def test_first_higher_mode_and_the_substrate_height_below_it():
    """The cutoffs against the port modes of the 3D FEM: a 50 ohm microstrip on 1.5 mm RO4350B loses its power to
    the substrate from 21.3 GHz on, the second mode of a grounded coplanar waveguide (W 1 mm, H 0.508 mm) starts at 62.8
    to 66.2 GHz and the substrate wave of a coplanar waveguide without ground meets the line at 112 to 115 GHz."""
    for kind, values, fem in (("Microstrip", {"W": 3.2e-3, "H": 1.5e-3}, 21.3e9),
                              ("Grounded coplanar waveguide", {}, 64.5e9)):
        assert LC.higher_mode(kind, _line(kind, **values))[0] == pytest.approx(fem, rel=0.04)
    found = LC.higher_mode("Coplanar waveguide", _line("Coplanar waveguide"))
    assert found[0] == pytest.approx(90.5e9, rel=1e-3) and found[0] < 112e9
    # 1.5 mm at 100 GHz: a warning, and the height that is thin enough (with the same W / H)
    r = LC.analyze("Microstrip", _line("Microstrip", W=3.2e-3, H=1.5e-3), 100e9)
    assert r.values["f_higher"] == pytest.approx(20.6e9, rel=2e-3)
    assert ("First higher mode", "about 20.6 GHz") in r.rows
    assert "H of about 250 um or less with the same W/H" in r.warnings[0]
    assert not LC.analyze("Microstrip", _line("Microstrip", W=0.25 / 1.5 * 3.2e-3, H=0.25e-3), 100e9).warnings
    # every line type: no warning below the mode, one above it, and none with the size it asks for
    for kind, (_, key, _) in LC.SCALE.items():
        v = _line(kind)
        fc = LC.higher_mode(kind, v)[0]
        assert not any("higher mode" in w for w in LC.analyze(kind, v, 0.99 * fc).warnings)
        text = next(w for w in LC.analyze(kind, v, 3 * fc).warnings if "higher mode" in w)
        size, unit = text.split(f"{key} of about ")[1].split()[:2]
        small = float(size) * {"um": 1e-6, "mm": 1e-3}[unit]
        scaled = {k: x * small / v[key] if k in ("W", "S", "H", "B", "Di", "Do") else x for k, x in v.items()}
        assert LC.higher_mode(kind, scaled)[0] > 3 * fc
    air = LC.analyze("Coplanar waveguide", _line("Coplanar waveguide", Er=1.0), 100e9)      # no substrate, no mode
    assert air.values["f_higher"] == math.inf and ("First higher mode", "none") in air.rows


def test_warnings_outside_the_range_of_the_formulas():
    def warned(kind, f, **values):
        return " ".join(LC.analyze(kind, _line(kind, **values), f).warnings)
    assert "tenth of the wavelength" in warned("Microstrip", 40e9, W=0.3e-3, H=1e-3, Er=2.2)
    assert "25 GHz mm" in warned("Coupled microstrip", 30e9, W=0.3e-3, H=1e-3, Er=2.2)
    assert "S/H outside" in warned("Coupled microstrip", 1e9, S=0.02e-3)
    assert "three skin depths" in warned("Microstrip", 10e6)
    assert "less than the skin depth" in warned("Stripline", 1e6)
    assert not warned("Microstrip", 10e9) and not warned("Coupled microstrip", 10e9)


def test_roughness_factor_is_that_of_the_3d_solver():
    """1 for smooth metal, 1 + 2/pi atan(1.4) at one skin depth, below 2, and the factor of EMerge's surface impedance."""
    from hertzon.solver import tlines as TL
    f, cond = 10e9, 5.8e7
    depth = 1 / math.sqrt(math.pi * f * TL.MU0 * cond)
    assert TL.roughness_factor(f, cond, 0.0) == 1.0 == TL.roughness_factor(f, 0.0, 1e-6)
    assert TL.roughness_factor(f, cond, depth) == pytest.approx(1 + 2 / math.pi * math.atan(1.4))
    assert TL.roughness_factor(f, cond, 1.8e-6) == pytest.approx(1.939, abs=1e-3)
    assert 1.999 < TL.roughness_factor(f, cond, 100e-6) < 2
    import emerge as em
    from emerge._emerge.physics.microwave.bcs.boundary_conditions import SurfaceImpedance
    copper = em.Material(cond=cond)
    k0 = 2 * math.pi * f / TL.C0
    with em.Simulation("roughness", save_file=False):
        smooth, rough = (SurfaceImpedance(em.FaceSelection([1]), copper, surface_roughness=rq).get_gamma(k0)
                         for rq in (0.0, 0.5e-6))
    assert TL.roughness_factor(f, cond, 0.5e-6) == pytest.approx(abs(smooth / rough), rel=1e-6)


def test_roughness_raises_only_the_conductor_loss():
    f, rq = 10e9, 1.8e-6
    for kind in LC.TYPES:
        v = _line(kind)
        assert v["Rq"] == 0.0
        if kind == "SIW":
            v["Er"] = 3.66
        smooth, rough = (LC.analyze(kind, dict(v, Rq=x), f) for x in (0.0, rq))
        no_metal_loss = LC.analyze(kind, dict(v, Cond=1e30), f).values["alpha"]
        k = rough.values["k_rough"]
        assert k == pytest.approx(1.939, abs=1e-3) and "k_rough" not in smooth.values
        ac = smooth.values["alpha"] - no_metal_loss
        assert ac > 0 and rough.values["alpha"] - no_metal_loss == pytest.approx(k * ac, rel=1e-6), kind
        for key in smooth.values.keys() - {"alpha"}:
            assert rough.values[key] == smooth.values[key], (kind, key)
        assert rough.warnings == smooth.warnings
        old = {key: x for key, x in v.items() if key != "Rq"}       # callers that do not know the field
        assert LC.analyze(kind, old, f).values == smooth.values


def test_roughness_raises_the_loss_of_a_simulation_too(monkeypatch):
    """The solver treats the metal as perfect: its table stays, and the conductor loss added to it follows the roughness."""
    import numpy as np

    from hertzon.solver import xsection as XS
    f, seen = 10e9, []

    def solve_at(items, f, python=None, stop=None):
        seen.append(items)
        g = 2 * math.pi * f / LC.C0 * math.sqrt(2.7)
        return {x: XS.Table(x, np.array([f]), np.array([complex(0.5, g)]), np.array([50.0])) for x in items}
    monkeypatch.setattr(XS, "solve_at", solve_at)
    for kind in (k for k, t in LC.TYPES.items() if t.simulated):
        v = _line(kind)
        smooth, rough = (LC.simulate(kind, dict(v, Rq=x), f) for x in (0.0, 1.8e-6))
        assert seen[-1] == seen[-2]                                 # the same cross-sections: nothing to solve again
        for (z0, g), (z1, h) in zip(smooth, rough):
            assert z1 == z0 and h.imag == g.imag and g.real > 0.5
            assert (h.real - 0.5) / (g.real - 0.5) == pytest.approx(1.939, abs=1e-3), kind


def test_dialog_analyzes_and_synthesizes():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.line_calculator import LineCalculatorDialog
    dlg = LineCalculatorDialog()
    for kind in LC.TYPES:
        dlg.set_kind(kind)
        assert dlg.result is not None and dlg.result.rows, kind
    dlg.set_kind("Microstrip")
    dlg.fields["W"].setText("0.3mm")
    dlg.targets["Z0"].setText("50ohm")
    dlg._synthesize()
    assert dlg.result.values["Z0"] == pytest.approx(50, rel=1e-3)
    dlg.deg.setText("90deg")
    dlg._length()
    assert dlg.result.values["phase"] == pytest.approx(90, rel=1e-3)
    width = dlg.fields["W"].text()
    dlg.set_kind("SIW")
    dlg.set_kind("Microstrip")                   # the entries of a type are kept
    assert dlg.fields["W"].text() == width != "1.1mm"


def _dialog():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.line_calculator import LineCalculatorDialog
    return LineCalculatorDialog()


def _wait(ready, seconds=10):
    import time

    from PySide6.QtWidgets import QApplication
    end = time.monotonic() + seconds
    while not ready() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    assert ready()


def _texts(dlg, name):
    from PySide6.QtWidgets import QLabel
    return [w.text() for w in dlg.findChildren(QLabel, name) if not w.isHidden()]


def _fake(monkeypatch, scale=0.95, wait=None):
    """A simulation that returns the values of the formulas with another impedance."""
    calls = []

    def simulate(kind, v, f, mask=None, python=None, stop=None):
        calls.append((kind, v, f, mask))
        if wait:
            wait(stop)
        return tuple((z * scale, g) for z, g in LC.formulas(kind, v, f))
    monkeypatch.setattr(LC, "simulate", simulate)
    return calls


def test_dialog_simulates_beside_the_formulas(monkeypatch):
    calls, dlg = _fake(monkeypatch), _dialog()
    dlg.set_kind("Microstrip")
    z0 = dlg.result.values["Z0"]
    assert dlg.simulation is None and not _texts(dlg, "TileSim")
    dlg.simulate.click()
    _wait(lambda: dlg.simulation is not None)
    assert dlg.result.values["Z0"] == z0 and dlg.simulation.values["Z0"] == pytest.approx(0.95 * z0)
    assert any("(-5.0 %)" in t for t in _texts(dlg, "TileSim"))
    assert "without solder mask" in dlg.sim_msg.text() and dlg.simulate.text() == "Simulate with FEM"
    # the values belong to the inputs: another width has none, and the first one again shows its values at once
    dlg.fields["W"].setText("1mm")
    assert dlg.simulation is None and not _texts(dlg, "TileSim")
    dlg.fields["W"].setText("1.1mm")
    assert dlg.simulation is not None and len(calls) == 1
    # another length needs no new simulation, Calculate leaves the formulas only
    dlg.length.setText("30mm")
    assert dlg.simulation.values["phase"] == pytest.approx(dlg.result.values["phase"])
    dlg.calculate.click()
    assert dlg.simulation is None and not _texts(dlg, "TileSim") and not dlg.sim_msg.text()
    dlg.close()


def test_dialog_surface_roughness(monkeypatch):
    calls, dlg = _fake(monkeypatch), _dialog()
    dlg.set_kind("Microstrip")
    smooth = dlg.result
    dlg.fields["Rq"].setText("1.8um")
    assert dlg.result.values["alpha"] > smooth.values["alpha"] and dlg.result.values["Z0"] == smooth.values["Z0"]
    dlg.simulate.click()
    _wait(lambda: dlg.simulation is not None)
    assert calls[0][1]["Rq"] == pytest.approx(1.8e-6)
    assert dlg.simulation.values["k_rough"] == dlg.result.values["k_rough"] == pytest.approx(1.939, abs=1e-3)
    rough = dlg.result
    dlg.fields["Rq"].setText("-1um")
    assert dlg.result is rough and "must not be negative" in dlg.warn.text()
    dlg.fields["Rq"].setText("0um")
    assert dlg.result.values["alpha"] == smooth.values["alpha"]
    dlg.close()


def test_dialog_solder_mask(monkeypatch):
    calls, dlg = _fake(monkeypatch), _dialog()
    dlg.set_kind("Grounded coplanar waveguide")
    dlg.mask["Tm"].setText("25um")
    assert "do not include the 25 \u00b5m solder mask" in dlg.sim_msg.text()
    dlg.simulate.click()
    _wait(lambda: dlg.simulation is not None)
    assert calls[0][3] == pytest.approx({"Tm": 25e-6, "ErM": 3.5, "TanDM": 0.025})
    assert "with 25 \u00b5m solder mask" in dlg.sim_msg.text()
    dlg.mask["ErM"].setText("0.5")
    assert "at least 1" in dlg.warn.text()
    dlg.mask["ErM"].setText("3.5")
    # the same mask for the next line, none for a line inside the laminate; no simulation where a formula is exact
    dlg.set_kind("Microstrip")
    assert dlg.mask_values()["Tm"] == pytest.approx(25e-6) and dlg.mask["Tm"].isVisibleTo(dlg)
    dlg.set_kind("Stripline")
    assert dlg.mask_values() is None and not dlg.mask["Tm"].isVisibleTo(dlg) and dlg.simulate.isEnabled()
    for kind in ("Coaxial line", "Rectangular waveguide", "SIW"):
        dlg.set_kind(kind)
        assert not dlg.simulate.isEnabled() and dlg.simulate.toolTip() == LC.TYPES[kind].exact
        with pytest.raises(ValueError):
            monkeypatch.undo()
            LC.simulate(kind, dlg.values(), 1e9)
    dlg.close()


def test_dialog_stops_a_simulation(monkeypatch):
    stopped = []

    def wait(stop):
        stopped.append(stop.wait(10))
        raise RuntimeError("stopped")
    _fake(monkeypatch, wait=wait)
    dlg = _dialog()
    dlg.set_kind("Microstrip")
    for n, end in enumerate((dlg.simulate.click, lambda: dlg.fields["W"].setText("1.3mm"), dlg.close), 1):
        dlg.simulate.click()                    # the button again, another width, or the window closed
        assert dlg.simulate.text() == "Stop" and "Simulating" in dlg.sim_msg.text()
        end()
        _wait(lambda n=n: len(stopped) == n)
        assert stopped[-1] and dlg.simulate.text() == "Simulate with FEM" and "failed" not in dlg.sim_msg.text()


def test_dialog_simulates_only_where_the_line_has_one_mode():
    dlg = _dialog()
    dlg.set_kind("Microstrip")
    dlg.fields["W"].setText("3.2mm")
    dlg.fields["H"].setText("1.5mm")
    dlg.freq.setText("100GHz")
    dlg.simulate.click()
    _wait(lambda: dlg.sim_msg.text().startswith("No simulation"))
    assert "above 1.2 times the first higher mode (about 20" in dlg.sim_msg.text() and dlg.simulation is None
    assert "H of about" in dlg.warn.text() and dlg.simulate.text() == "Simulate with FEM"
    dlg.close()


def test_dialog_shows_why_a_simulation_failed(monkeypatch):
    def fail(stop):
        raise RuntimeError("no mode")
    _fake(monkeypatch, wait=fail)
    dlg = _dialog()
    dlg.simulate.click()
    _wait(lambda: "failed" in dlg.sim_msg.text())
    assert "no mode" in dlg.sim_msg.text() and dlg.simulation is None and dlg.result is not None
    assert dlg.simulate.text() == "Simulate with FEM"
    dlg.close()
