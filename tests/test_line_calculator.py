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
