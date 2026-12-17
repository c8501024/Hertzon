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


def test_dialog_analyzes_and_synthesizes():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.line_calculator import LineCalculatorDialog
    dlg = LineCalculatorDialog()
    for kind in LC.TYPES:
        dlg.kind.setCurrentText(kind)
        assert dlg.result is not None and dlg.result.rows, kind
    dlg.kind.setCurrentText("Microstrip")
    dlg.fields["W"].setText("0.3mm")
    dlg.targets["Z0"].setText("50ohm")
    dlg._synthesize()
    assert dlg.result.values["Z0"] == pytest.approx(50, rel=1e-3)
    dlg.deg.setText("90deg")
    dlg._length()
    assert dlg.result.values["phase"] == pytest.approx(90, rel=1e-3)
    dlg.kind.setCurrentText("SIW")
    dlg.kind.setCurrentText("Microstrip")                   # the entries of a type are kept
    assert dlg.fields["W"].text().startswith("1.1")
