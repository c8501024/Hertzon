"""Wave ports below the cutoff of their mode: the port mode decays (gamma = alpha), the adaptive frequency has to
lie above the cutoff, and an interpolating sweep across the cutoff is fitted on each side of it."""
import json
import re
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hertzon.solver import bridge as B  # noqa: E402

A_WR90, L = 22.86e-3, 40e-3
FC = B.C0 / (2 * A_WR90)                  # TE10 cutoff of WR-90: 6.557 GHz


def test_decaying_root_takes_the_branch_of_a_wave_leaving_the_port():
    """beta from beta^2: positive above cutoff, -j alpha below it (gamma = j beta = alpha > 0), whatever the sign
    of the zero imaginary part of beta^2."""
    b = B.decaying_root(np.array([complex(100.0, 0.0), complex(-100.0, 0.0), complex(-100.0, -0.0),
                                  (10.0 - 1.4j) ** 2]))
    assert b == pytest.approx([10.0, -10j, -10j, 10.0 - 1.4j])


def test_split_at_puts_the_frequencies_between_the_cutoffs():
    fr = np.linspace(4e9, 10e9, 13)
    bands = B.split_at(fr, [6.557e9])
    assert [len(b) for b in bands] == [6, 7]
    assert bands[0].max() < 6.557e9 < bands[1].min()
    assert [len(b) for b in B.split_at(fr, [3e9, 6.557e9])] == [6, 7]     # no empty band


def test_start_frequencies_keep_clear_of_a_cutoff():
    """A grid point just above a cutoff (13.12 GHz for the TE20 cutoff 13.11 GHz of WR-90 in an 8-40 GHz sweep
    of 201 points) is no start frequency: beta is almost zero there. The band edge moves 1 % into the band."""
    fc = 13.11e9
    fr = np.linspace(8e9, 40e9, 201)
    below, above = B.split_at(fr, [fc])
    assert B.clear_of_cutoffs(above, [fc]) == pytest.approx((1.01 * fc, 40e9))
    assert B.clear_of_cutoffs(below, [fc]) == (8e9, below.max())             # 12.96 GHz is 1.1 % below fc
    assert B.clear_of_cutoffs(np.array([13.12e9, 13.14e9]), [fc]) == (13.12e9, 13.14e9)   # no room: unchanged


def test_port_beta_decays_below_cutoff():
    """De-embedding moves the reference plane with exp(j beta d): below cutoff that is exp(alpha d)."""
    k = lambda f: 2 * np.pi * f / B.C0                                          # noqa: E731
    kc = np.pi / A_WR90
    saved = dict(B.BETA)
    B.BETA.clear()
    try:
        for f in (8e9, 10e9):
            B.BETA[f] = np.array([np.sqrt(k(f) ** 2 - kc ** 2)])
        beta = B.port_beta(np.array([5e9, 9e9]), 1)[:, 0]
    finally:
        B.BETA.clear()
        B.BETA.update(saved)
    alpha = np.sqrt(kc ** 2 - k(5e9) ** 2)
    assert beta[0] == pytest.approx(-1j * alpha, rel=1e-6)
    assert beta[1] == pytest.approx(np.sqrt(k(9e9) ** 2 - kc ** 2), rel=1e-6)


def test_port_records_follow_the_mode_through_cutoff():
    """Between the solved frequencies gamma^2 goes linearly with f^2 and Zo of a TE mode with omega mu / beta, so a
    sweep shows the square-root branch of gamma and the rise of Zo towards cutoff, the reactive Zo below it;
    a TM mode goes with beta / (omega eps), TEM impedances and terminal records are interpolated themselves."""
    from hertzon.solver.terminals import interp_records
    kc = np.pi / A_WR90
    k = lambda f: 2 * np.pi * np.asarray(f, float) / B.C0                     # noqa: E731
    beta = lambda f: B.decaying_root(k(f) ** 2 - kc ** 2)                     # noqa: E731
    z_te = lambda f: 200.0 * k(f) / beta(f)                                   # noqa: E731
    z_tm = lambda f: 200.0 * beta(f) / k(f)                                   # noqa: E731
    fs = (7e9, 9e9, 12e9)
    rec = {f: (np.array([1j * beta(f), 1j * beta(f), 1j * beta(f)]), np.array([z_te(f), z_tm(f), 50.0 + f / 1e9]),
               ["TE", "TM", "TEM"]) for f in fs}
    x = np.array([5e9, 6.6e9, 8e9, 10.5e9, 13e9])
    g, z = interp_records(rec, x)
    assert g[:, 0] == pytest.approx(1j * beta(x), rel=1e-9)
    assert z[:, 0] == pytest.approx(z_te(x), rel=1e-9)
    assert z[:, 1] == pytest.approx(z_tm(x), rel=1e-9)
    assert z[:, 2] == pytest.approx(50.0 + np.clip(x, 7e9, 12e9) / 1e9, rel=1e-12)
    assert np.imag(z[0, 0]) > 0 > np.imag(z[0, 1])          # below cutoff: TE inductive, TM capacitive
    g2, z2 = interp_records({f: (r[0][:1], r[1][:1]) for f, r in rec.items()}, x)      # no mode types
    assert g2[:, 0] == pytest.approx(1j * beta(x), rel=1e-9)
    zs = np.real(z_te(np.array(fs)))
    assert z2[[0, 4], 0] == pytest.approx(zs[[0, 2]], rel=1e-12)        # constant beyond the solved frequencies
    assert zs[0] > z2[2, 0].real > zs[1] > z2[3, 0].real > zs[2]


def test_port_records_of_a_dispersive_line():
    """Gamma and Zo of a microstrip line with dispersion and losses between nine solved frequencies: a fifth of the
    error of straight lines between them. A mode that changes between two solved frequencies does not ring."""
    from hertzon.solver.terminals import interp_records
    eps = lambda f: 3.66 - 0.81 / (1 + (f / 60e9) ** 1.8)                      # noqa: E731
    gamma = lambda f: 0.4 * np.sqrt(f / 1e9) + 2j * np.pi * f / B.C0 * np.sqrt(eps(f))       # noqa: E731
    zo = lambda f: 50.0 * np.sqrt(2.85 / eps(f))                              # noqa: E731
    fs, x = np.linspace(1e9, 30e9, 9), np.linspace(1e9, 30e9, 233)
    g, z = interp_records({f: (np.array([gamma(f)]), np.array([zo(f)])) for f in fs}, x)
    line = np.emath.sqrt(np.interp(x ** 2, fs ** 2, (gamma(fs) ** 2).real)
                         + 1j * np.interp(x ** 2, fs ** 2, (gamma(fs) ** 2).imag))
    off = lambda a, b: np.abs(a / b - 1).max()                                # noqa: E731
    assert off(g[:, 0].imag, gamma(x).imag) < 0.2 * off(line.imag, gamma(x).imag) < 2e-4
    assert off(g[:, 0].real, gamma(x).real) < 1e-3 < 0.1 < off(line.real, gamma(x).real)
    assert off(z[:, 0], zo(x)) < 1e-4
    jump = interp_records({f: (np.array([gamma(f)]), np.array([50.0 if f < 15e9 else 70.0])) for f in fs}, x)[1][:, 0]
    assert jump.real.min() == 50.0 and jump.real.max() == 70.0 and np.all(np.diff(jump.real) >= 0)
    gone = interp_records({f: (np.array([gamma(f)]), np.array([50.0 if f < 15e9 else np.nan])) for f in fs}, x)[1]
    assert gone[0, 0] == 50.0 and np.isnan(gone[-1, 0])


def test_scaled_te_mode_takes_its_impedance_from_the_reference_frequency():
    """A port of one material solves its modes at one frequency k0_ref and scales them; the impedance belongs to
    k0_ref and is carried to k0 with the wave impedance of the mode."""
    class Mode:
        def __init__(self, k0, beta, z0, kind="TE"):
            self.k0, self.beta, self.Z0, self.modetype = k0, beta, z0, kind

    kc = np.pi / A_WR90
    k_ref, k = 2 * np.pi * 10e9 / B.C0, 2 * np.pi * 5e9 / B.C0
    b_ref = np.sqrt(k_ref ** 2 - kc ** 2)
    ref = Mode(k_ref, b_ref, 400.0)

    class Port:
        port_number, impedance_definition, _ermur = 1, "PI", 1.0
        _scalable, _k0_ref = True, k_ref
        # the solver copies Z0 to the scaled mode (a WavePort), or keeps the reference mode below cutoff (ModalPort)
        available_modes = {k_ref: [ref], k: [Mode(k, B.decaying_root(k ** 2 - kc ** 2), 400.0)]}

        def get_modes(self, k0):
            return self.available_modes[min(self.available_modes, key=lambda q: abs(q - k0))]

    alpha = np.sqrt(kc ** 2 - k ** 2)
    assert B.mode_z0_at(Port(), k) == pytest.approx(400.0 * (k / k_ref) * b_ref / (-1j * alpha), rel=1e-9)
    assert B.mode_z0_at(Port(), k_ref) == pytest.approx(400.0)
    Port.available_modes = {k_ref: [ref], k: [ref]}
    assert B.mode_z0_at(Port(), k) == pytest.approx(400.0 * (k / k_ref) * b_ref / (-1j * alpha), rel=1e-9)
    ref.modetype = "TEM"
    assert B.mode_z0_at(Port(), k) == pytest.approx(400.0)


def test_wave_impedance_of_te_tm_and_tem_modes():
    """Zwave = eta0 k0 / beta (TE, TEM: eta0 / sqrt(er)), eta0 beta / (k0 er) (TM); reactive below cutoff."""
    f = np.array([5e9, 10e9])
    k0 = 2 * np.pi * f / B.C0
    kc = np.pi / A_WR90
    b_te = B.decaying_root(k0 ** 2 - kc ** 2)
    b_tem = k0 * np.sqrt(2.2)
    gamma = np.c_[1j * b_te, 1j * b_te, 1j * b_tem]
    zw = B.wave_impedance(f, gamma, [("TE", 1.0), ("TM", 1.0), ("TEM", 2.2)])
    assert zw[:, 0] == pytest.approx(B.ETA0 * k0 / b_te)
    assert zw[:, 1] == pytest.approx(B.ETA0 * b_te / k0)
    assert zw[:, 2] == pytest.approx(B.ETA0 / np.sqrt(2.2))
    assert np.imag(zw[0, 0]) > 0 > np.imag(zw[0, 1])       # 5 GHz is below the cutoff of WR-90


def _guide(freq, sweep=None):
    pytest.importorskip("emerge")
    from hertzon.model import schema
    from hertzon.model.design import Assignment, Project, Setup, Sweep
    p = Project()
    d = p.designs[0]
    d.add_object("CreateBox", "Guide", Position="0,0,0", XSize="22.86mm", YSize="40mm", ZSize="10.16mm",
                 material="vacuum")
    for i, y in enumerate(("0", "40mm"), 1):
        d.add_object("CreateRectangle", f"P{i}", Position=f"0,{y},0", Axis="Y", XSize="22.86mm", ZSize="10.16mm")
        props = schema.defaults(schema.EXCITATIONS["Wave Port"])
        props.update(PortNumber=str(i))
        d.excitations.append(Assignment(f"WP{i}", "Wave Port", props, objects=[f"P{i}"]))
    st = Setup("Setup1")
    st.props.update(Frequency=freq, MaximumPasses="2")
    if sweep:
        sw = Sweep("Sweep")
        sw.props.update(sweep)
        st.sweeps.append(sw)
    d.setups.append(st)
    return p, d, st


def test_adaptive_frequency_below_cutoff_is_solved_or_names_the_cutoff(tmp_path):
    """No mode propagates in WR-90 at 5 GHz. An EMerge that takes the mode shape from a higher frequency solves
    the decaying mode (S21 = exp(-alpha L)); otherwise the message names the port and the cutoff."""
    p, d, st = _guide("5GHz")
    try:
        B.Bridge(p, d, st, tmp_path).run()
    except RuntimeError as e:
        assert re.search(r"Wave port 'WP1': no mode propagates at the adaptive frequency 5 GHz, its first mode "
                         r"propagates above 6\.5[56]", str(e)), e
        return
    S = np.load(tmp_path / "sparams_LastAdaptive.npz")["S"][0]
    alpha = np.sqrt((np.pi / A_WR90) ** 2 - (2 * np.pi * 5e9 / B.C0) ** 2)
    assert 20 * np.log10(abs(S[1, 0])) == pytest.approx(-8.686 * alpha * L, abs=0.3)


def test_impedance_definition_zwave_gives_the_wave_impedance_as_zo(tmp_path):
    """With the impedance definition Zwave, Zo of the port is the wave impedance of TE10, eta0 / sqrt(1 -
    (fc/f)^2), at the adaptive frequency; the S-parameters do not depend on it."""
    p, d, st = _guide("10GHz")
    for e in d.excitations:
        e.props["ImpedanceDefinition"] = "Zwave"
    B.Bridge(p, d, st, tmp_path).run()
    z = np.load(tmp_path / "sparams_LastAdaptive.npz")
    assert z["zo"][0] == pytest.approx(B.ETA0 / np.sqrt(1 - (FC / 10e9) ** 2), rel=2e-3)
    for q in json.loads(str(np.load(tmp_path / "portfields_LastAdaptive.npz")["meta"])):    # Port Field Display
        assert q["modes"][0]["zo"] == pytest.approx(z["zo"][0][0].real, rel=1e-6)


def test_interpolating_sweep_across_the_cutoff_is_fitted_on_each_side(tmp_path, capfd):
    """S of a waveguide has a square-root branch point at the cutoff; the sweep is split there. Above the
    cutoff the empty guide passes everything, below it S21 = exp(-alpha L)."""
    p, d, st = _guide("10GHz", dict(SweepType="Interpolating", Distribution="Linear Count", Start="4GHz",
                                    Stop="10GHz", Count="25"))
    B.Bridge(p, d, st, tmp_path).run()
    log = capfd.readouterr().out
    assert "wave port 1, wave port 2 are cut off at 6.55" in log
    z = np.load(tmp_path / "sparams_Sweep.npz")
    f, S = z["freq"], z["S"]
    above = f > FC
    assert np.all(np.abs(np.abs(S[above, 1, 0]) - 1) < 0.01)
    assert np.abs(S[:, 0, 1] - S[:, 1, 0]).max() < 2e-3          # reciprocal, also next to the cutoff
    if np.all(np.real(z["gamma"][~above]) > 0):      # the solver absorbs a decaying mode at both ports
        k0 = 2 * np.pi * f[~above] / B.C0
        alpha = np.sqrt((np.pi / A_WR90) ** 2 - k0 ** 2)
        assert 20 * np.log10(np.abs(S[~above, 1, 0])) == pytest.approx(-8.686 * alpha * L, abs=0.2)
    # Zo of TE10 without an Integration Line is Zpi = pi^2 b / (8 a) Z_TE at every sweep frequency: real above
    # the cutoff, inductive below it (not the impedance of the one frequency the port mode was solved at)
    zo, gamma = z["zo"][:, 0], z["gamma"][:, 0]
    k0 = 2 * np.pi * f / B.C0
    beta = B.decaying_root(k0 ** 2 - (np.pi / A_WR90) ** 2)
    zpi = np.pi ** 2 * 10.16 / (8 * 22.86) * 376.730313 * k0 / beta
    assert gamma == pytest.approx(1j * beta, rel=2e-3)
    assert zo == pytest.approx(zpi, rel=0.03)
    assert np.all(np.imag(zo[~above]) > 0) and np.all(np.abs(np.real(zo[~above])) < 1e-6 * np.abs(zo[~above]))
    # the wave impedance of TE10, E_t / H_t = eta0 k0 / beta: no line or current needed
    assert z["zwave"][:, 0] == pytest.approx(B.ETA0 * k0 / beta, rel=2e-3)


def test_fit_next_to_a_cutoff_follows_the_square_root_branch():
    """S of a mode just above its cutoff goes with sqrt(f^2 - fc^2): WR-90 100 mm long, TE10 and TE20 from 1 %
    above the TE20 cutoff to 40 GHz, 60 samples. In f the TE20 entry is off by about 1; fitted in
    sqrt(f^2 - fc^2) it is a delay, while the TE10 entry stays in f (it extrapolates badly in that variable)."""
    from hertzon.solver.results import fit_sparams
    fc = B.C0 / A_WR90                                                          # TE20 cutoff, 13.11 GHz

    def S(f, m):
        k = 2 * np.pi * f / B.C0
        return np.exp(-1j * np.sqrt(k ** 2 - (m * np.pi / A_WR90) ** 2 + 0j) * 0.1)
    ff = np.linspace(1.01 * fc, 40e9, 60)
    fd = np.linspace(1.001 * fc, 40e9, 1500)
    SS = np.zeros((len(ff), 2, 2), complex)
    SS[:, 0, 0], SS[:, 1, 1] = S(ff, 1), S(ff, 2)
    plain = fit_sparams(ff, SS)(fd)
    model = fit_sparams(ff, SS, ((fc, frozenset({1})),))(fd)
    assert np.max(np.abs(plain[:, 1, 1] - S(fd, 2))) > 0.05
    assert np.max(np.abs(model[:, 1, 1] - S(fd, 2))) < 1e-3
    assert np.max(np.abs(model[:, 0, 0] - S(fd, 1))) < 1e-3


def test_sweep_frequencies_between_the_last_solution_and_a_cutoff_are_solved():
    """Start points keep 1 % clear of a cutoff; the sweep frequencies between them and the cutoff are solved,
    not extrapolated (the fit swings there), except those within 0.1 % of the cutoff."""
    band = np.array([2.0, 2.5, 3.0, 3.1, 3.15, 3.1555]) * 1e9
    solved = {2.0e9: 0, 2.5e9: 0, 3.0e9: 0, 3.124e9: 0}
    assert B.band_gap(band, solved, [3.1557e9]) == [3.15e9]      # 3.1 GHz lies inside, 3.1555 GHz too close
    assert B.band_gap(band, {}, [3.1557e9]) == []
    assert B.band_gap(np.array([4e9, 5e9]), {4e9: 0, 5e9: 0}, [3.1557e9]) == []


def test_band_cutoffs_are_the_neighbours_of_the_band():
    a, b, c, d = (6.5e9, "a"), (13.10e9, "b"), (13.11e9, "c"), (30e9, "d")
    assert B.band_cutoffs(np.array([14e9, 20e9]), [a, b, c, d]) == (b, c, d)     # both ports' TE20 cutoff
    assert B.band_cutoffs(np.array([8e9, 12e9]), [b]) == (b,)
    assert B.band_cutoffs(np.array([8e9, 12e9]), []) == ()


def test_cutoffs_outside_of_the_band_up_to_three_times_as_far(monkeypatch):
    """The curve of an interpolating sweep follows sqrt(f^2 - fc^2) of the modes, also where the band ends before the
    cutoff fc. The same mode of two ports counts once."""
    cuts = [2e9, FC, FC * 1.0005, 9e9, 2 * FC, 40e9]
    monkeypatch.setattr(B, "wave_port_cutoffs",
                        lambda m, f1, f2: [(fc, ["TE"]) for fc in cuts if f1 <= fc <= f2])
    assert B.near_cutoffs(None, np.linspace(8e9, 12e9, 21)) == [FC, 2 * FC]


def test_cutoff_rows_are_the_rows_of_the_modes():
    pm = [{"number": 1, "kind": "Wave Port", "modes": 2}, {"number": 2, "kind": "Wave Port", "modes": 2}]
    assert B.cutoff_rows(["wave port 1 mode 2", "wave port 2 mode 2"], pm) == {1, 3}
    assert B.cutoff_rows(["wave port 2"], [{"number": 1, "modes": 1}, {"number": 2, "modes": 1}]) == {1}


@pytest.mark.parametrize("parallel", [False, True])
def test_interpolating_sweep_lists_each_solve_when_it_starts(tmp_path, capfd, monkeypatch, parallel):
    """The Message Manager lists the frequencies of an interpolating sweep as they are solved, in the order they
    are solved (not ascending): one line per frequency, frequencies solved at the same time (Parallel) on one
    line. Every sampled frequency is in those lines."""
    import json
    monkeypatch.setenv("HERTZON_CORES", "4")
    monkeypatch.setenv("HERTZON_HYBRID_SWEEP", "0")       # every check point a direct solve
    # memory for two at a time: late in a full test run the process is large, and the sweep then solves one by one
    monkeypatch.setattr(B, "available_memory", lambda: 64.0 * 2 ** 30)
    p, d, st = _guide("10GHz", dict(SweepType="Interpolating", Distribution="Linear Count", Start="8GHz",
                                    Stop="12GHz", Count="41", Parallel=str(parallel)))
    B.Bridge(p, d, st, tmp_path).run()
    msgs = [json.loads(ln[len(B.TAG):]).get("msg", "") for ln in capfd.readouterr().out.splitlines()
            if ln.startswith(B.TAG)]
    lines = [m for m in msgs if m.startswith("Sweep 'Sweep': solving ")]
    groups = [[float(x) for x in re.match(r"Sweep 'Sweep': solving (.*) GHz", m).group(1).split(", ")]
              for m in lines]
    order = [f for g in groups for f in g]
    summary = next(m for m in msgs if "adaptively sampled" in m)
    sampled = [float(x) for x in summary.split("(GHz): ")[1].split(", ")]
    assert sorted(order) == sampled                         # each sampled frequency once, as it was solved
    assert order != sorted(order)                           # check points between the start points come later
    n = 8 if parallel else 7                                # start points (in batches of 2 with Parallel)
    assert order[:n] == pytest.approx(list(np.linspace(8, 12, n)), rel=1e-5)
    if parallel:
        assert all(len(g) == 2 for g in groups) and all("(at the same time)" in m for m in lines)
    else:
        assert all(len(g) == 1 for g in groups) and not any("same time" in m for m in lines)


def test_solve_order_announces_the_next_group_when_the_last_one_is_solved(capfd):
    order = B.SolveOrder("S", [1e9, 2e9, 3e9], 2)
    order.solved()
    assert "solving 3" not in capfd.readouterr().out          # 1 and 2 at the same time: 2 still running
    order.solved()
    out = capfd.readouterr().out
    assert "Sweep 'S': solving 3 GHz" in out and "same time" not in out
    order.solved()
    assert capfd.readouterr().out == ""


def test_initial_mesh_uses_the_classic_delaunay_and_has_no_flat_tetrahedra(tmp_path):
    """gmsh 5 made its parallel Delaunay the default 3D algorithm; it leaves tetrahedra without volume in this
    plain guide (and on thin substrates). Hertzon meshes volumes with the classic Delaunay of gmsh 4."""
    p, d, st = _guide("10GHz")
    import emerge as em
    import gmsh
    with em.Simulation("t_alg3d", save_file=False) as m:
        br = B.Bridge(p, d, st, tmp_path)
        br.prepare(m)
        assert gmsh.option.getNumber("Mesh.Algorithm3D") == 1
        assert B.mesh_defects(m) == ""
