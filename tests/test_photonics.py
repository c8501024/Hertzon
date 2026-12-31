"""Integrated optics: wavelengths, optical materials, the enlarged model and the modes of a silicon strip."""
import json
from pathlib import Path

import numpy as np
import pytest

from hertzon.model.design import Design, Project
from hertzon.model.expr import C0, Evaluator, fmt_optical
from hertzon.model.materials import SYSTEM_BY_NAME, Material, dispersive_eps
from hertzon.solver import scaling
from hertzon.solver.results import ResultStore, effective_index, group_index
from hertzon.solver.sweeps import sweep_frequencies

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "StripWaveguide.hzn"


@pytest.fixture(autouse=True)
def _real_size():
    yield
    scaling.activate(1.0)


def index(name, nm, ev=None):
    return np.sqrt(complex(dispersive_eps(SYSTEM_BY_NAME[name], ev or Evaluator())(C0 / (nm * 1e-9)))).real


# published values at 1550 nm and 1310 nm
@pytest.mark.parametrize("name, n1550, n1310", [("silicon_optical", 3.4777, 3.5039), ("silica_optical", 1.4440, 1.4468),
                                                ("silicon_nitride_optical", 1.9963, 2.0031)])
def test_library_indices(name, n1550, n1310):
    assert index(name, 1550) == pytest.approx(n1550, abs=2e-4)
    assert index(name, 1310) == pytest.approx(n1310, abs=2e-4)


def test_constant_index_with_extinction():
    mat = Material(name="m", dispersion="Refractive index", refractive_index="n", extinction="0.01")
    assert dispersive_eps(mat, Evaluator({"n": "2"}))(2e14) == pytest.approx((2 - 0.01j) ** 2)


def test_a_wavelength_is_a_frequency():
    ev = Evaluator({"wl": "1.55um"})
    assert ev.freq("1550nm") == pytest.approx(C0 / 1.55e-6)
    assert ev.freq("wl") == pytest.approx(C0 / 1.55e-6)
    assert ev.freq("2.4") == pytest.approx(2.4e9)
    assert ev.freq("193.4THz") == pytest.approx(193.4e12)
    assert fmt_optical(C0 / 1.55e-6) == "193.414THz (1550nm)"


def test_wavelength_sweep_is_even_in_wavelength():
    p = {"Distribution": "Linear Step", "Start": "1500nm", "Stop": "1600nm", "Step": "20nm"}
    f = sweep_frequencies(p, Evaluator())
    assert np.all(np.diff(f) > 0)
    assert np.allclose(C0 / f[::-1] * 1e9, [1500, 1520, 1540, 1560, 1580, 1600])
    with pytest.raises(ValueError, match="wavelength"):
        sweep_frequencies({**p, "Step": "1THz"}, Evaluator())
    with pytest.raises(ValueError, match="wavelength"):
        sweep_frequencies({**p, "Start": "180THz", "Stop": "200THz"}, Evaluator())


def test_enlarged_evaluator():
    ev = Evaluator({"w": "500nm", "f": "1550nm", "r": "w/1um", "lam": "c0/193THz"}, "um")
    big = scaling.evaluator(ev, 1000)
    assert big.length("w") == pytest.approx(500e-6)
    assert big.length("2") == pytest.approx(2e-3)                 # a plain number in model units
    assert big.length("w/250nm") == pytest.approx(2e-3)           # a ratio too
    assert big.value("r") == pytest.approx(0.5)
    assert big.freq("f") == pytest.approx(ev.freq("f") / 1000)
    assert big.freq("200THz") == pytest.approx(200e9)
    assert big.length("lam") == pytest.approx(ev.length("lam") * 1000)
    p = {"Distribution": "Linear Count", "Start": "1500nm", "Stop": "1600nm", "Count": "5"}
    assert np.allclose(sweep_frequencies(p, big) * 1000, sweep_frequencies(p, ev))
    assert scaling.evaluator(ev, 1) is ev


def test_only_optical_models_are_enlarged():
    d = Design("D")
    assert scaling.choose(d, 10e9) == 1
    assert scaling.choose(d, 1.9e14) == scaling.FACTOR
    from hertzon.model.design import Assignment
    d.boundaries.append(Assignment("R", "Lumped RLC", {}))
    assert scaling.choose(d, 1.9e14) == 1


def test_results_are_stored_in_real_size(tmp_path):
    scaling.activate(1000)
    st = scaling.open_store(tmp_path)
    st.save_sparams("Sweep", [2e11], np.eye(2)[None], [50, 50], [{"name": "1", "deembed": 1e-3}], gamma=[[1j, 2j]])
    st.write_json("convergence.json", {"passes": [{"pass": 1, "gamma": [[[0.0, 5.0]]]}], "frequencies": [2e11]})
    st.save_npz("mesh.npz", nodes=np.ones((2, 3)), tets=np.array([[0, 1]], np.int32))
    real = ResultStore(tmp_path)
    s = real.sparams("Sweep")
    assert s["freq"][0] == pytest.approx(2e14) and s["solved"][0] == pytest.approx(2e14)
    assert np.allclose(s["gamma"], [[1e3j, 2e3j]])
    assert "2.0000000000e+14" in (tmp_path / "Sweep.s2p").read_text()
    c = real.read_json("convergence.json")
    assert c["frequencies"] == [pytest.approx(2e14)] and c["passes"][0]["pass"] == 1
    assert c["passes"][0]["gamma"] == [[[0, 5000]]]
    with np.load(tmp_path / "mesh.npz") as m:
        assert np.allclose(m["nodes"], 1e-3) and m["tets"].dtype == np.int32
    assert st.sparams("Sweep")["freq"][0] == pytest.approx(2e11)          # and enlarged for the solver itself
    assert st.read_json("convergence.json")["frequencies"] == [pytest.approx(2e11)]


def test_effective_and_group_index():
    f = np.linspace(1.8e14, 2.0e14, 5)
    n = 2.4 + 0.3 * (f / 1.9e14 - 1)
    d = {"freq": f, "gamma": (1j * 2 * np.pi * f / C0 * n)[:, None]}
    assert np.allclose(effective_index(d)[:, 0], n)
    assert np.allclose(group_index(d)[:, 0], n + 0.3 * f / 1.9e14, rtol=1e-4)      # ng = n + f dn/df


def test_material_survives_the_project_file(tmp_path):
    p = Project("P")
    p.materials.append(Material(name="glass", dispersion="Sellmeier", sellmeier_b="1.1", sellmeier_c="100nm"))
    p.save(tmp_path / "p.hzn")
    m = Project.load(tmp_path / "p.hzn").material("glass")
    assert (m.dispersion, m.sellmeier_b, m.sellmeier_c) == ("Sellmeier", "1.1", "100nm")


def test_example_file_is_current(tmp_path):
    import runpy
    mod = runpy.run_path(str(EXAMPLE.parent / "make_photonics.py"))
    mod["make"]().save(tmp_path / "StripWaveguide.hzn")
    a, b = (json.loads(x.read_text(encoding="utf-8"))["designs"] for x in (EXAMPLE, tmp_path / "StripWaveguide.hzn"))
    assert a == b


def test_example_is_valid():
    from hertzon.model.validate import validate
    p = Project.load(EXAMPLE)
    for d in p.designs:
        assert not [c for c in validate(p, d) if c.level in ("error", "warning")]


def run(tmp_path, design, edit=None):
    from hertzon.solver import bridge
    p = Project.load(EXAMPLE)
    d = p.design(design)
    st = d.setups[0]
    if edit:
        edit(d, st)
    p.save(tmp_path / "p.hzn")
    assert bridge.run(str(tmp_path / "p.hzn"), design, st.name, str(tmp_path / "out")) == 0
    return ResultStore(tmp_path / "out")


def test_strip_waveguide_carries_its_mode_without_loss(tmp_path):
    """One wave port mode at both ends: matched, no power lost, and the index of a 2D mode solver (femwell: 2.4454 with
    n = 3.476; 2.446 with the 3.4777 of the library)."""
    def short(d, st):
        d.variables["len"] = "0.8um"
        st.props["MaximumPasses"] = "1"
        st.sweeps.clear()
    st = run(tmp_path, "Strip", short)
    s = st.sparams("LastAdaptive")
    assert s["freq"][0] == pytest.approx(C0 / 1550e-9)
    S = s["S"][0]
    assert abs(S[1, 0]) == pytest.approx(1, abs=2e-3)
    assert abs(S[0, 0]) < 0.01
    assert effective_index(s)[0, 0].real == pytest.approx(2.446, abs=0.004)
    with np.load(tmp_path / "out" / "mesh.npz") as m:
        assert np.ptp(m["nodes"], axis=0) == pytest.approx([3e-6, 0.8e-6, 3e-6])
    # the stored field carries the 1 W of the port through the real cross-section (0.5 Re E x H*)
    port = np.load(tmp_path / "out" / "portfields_LastAdaptive.npz")
    x, t = port["nodes_1"], port["tris_1"]
    P = 0.5 * np.cross(port["E_1_1_0"], np.conj(port["H_1_1_0"]))[:, 1].real
    area = 0.5 * np.linalg.norm(np.cross(x[t[:, 1]] - x[t[:, 0]], x[t[:, 2]] - x[t[:, 0]]), axis=1)
    assert abs(np.sum(P[t].mean(1) * area)) == pytest.approx(1, abs=0.1)
    f = st.npz("fields_LastAdaptive.npz")
    assert 0.3 < np.abs(f["E_0_1"]).max() / np.abs(port["E_1_1_0"]).max() < 3


def test_coupler_supermodes(tmp_path):
    """Two strips with a gap of 200 nm (in metres OpenCASCADE lost the bodies): the even and the odd mode."""
    st = run(tmp_path, "Coupler_Modes", lambda d, st: st.sweeps.clear())
    n = np.sort(effective_index(st.sparams("LastAdaptive"))[0].real)
    assert n[1] - n[0] == pytest.approx(0.021, abs=0.001)
    label = st.read_json("ports.json")[0]["mode_labels"][0]
    assert "hybrid, 99 % E along x" in label and "e+06 rad/m" in label
