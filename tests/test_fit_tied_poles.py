"""The rational fit of an interpolating sweep with two pole pairs of exactly the same real part."""
import numpy as np

from hertzon.solver.results import fit_sparams


def test_fit_keeps_conjugate_pairs_together(monkeypatch):
    """vectfit_step sorts its poles by real part, then imaginary part. Two pairs with exactly the same real part
    (poles next to the imaginary axis, seen next to a waveguide cutoff) then are no longer neighbours, and the
    residue fit failed with "not enough arguments for format string"."""
    from emerge._emerge.physics.microwave import adaptive_freq as vf
    step = vf.vectfit_step

    def tied(f, s, poles):
        if len(poles) != 4:
            return step(f, s, poles)
        return np.sort(np.array([-1e-15 + 1.28j, -1e-15 - 1.28j, -1e-15 + 1.05j, -1e-15 - 1.05j]))
    monkeypatch.setattr(vf, "vectfit_step", tied)
    f = np.linspace(4e9, 10e9, 25)
    S = np.exp(-1j * np.sqrt((2 * np.pi * f / 3e8) ** 2 - (np.pi / 22.86e-3) ** 2 + 0j) * 0.05).reshape(-1, 1, 1)
    fit = fit_sparams(f, S)
    assert np.all(np.isfinite(fit(f)))
