"""Integrated optics: wavelengths, optical materials, the enlarged model, open boundaries in glass and the modes of silicon
waveguides."""
import json
import re
import runpy
from pathlib import Path

import numpy as np
import pytest

from hertzon.kernel import occ as K
from hertzon.model import schema
from hertzon.model.design import Assignment, Design, Project
from hertzon.model.expr import C0, Evaluator, clean_length, clean_point, fmt_optical, freq_text
from hertzon.model.materials import SYSTEM_BY_NAME, Material, dispersive_eps
from hertzon.model.validate import broken_body_notes, validate
from hertzon.solver import bridge, scaling
from hertzon.solver.results import ResultStore, effective_index, group_index, row_names
from hertzon.solver.sweeps import sweep_frequencies

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
pytestmark = pytest.mark.usefixtures("mesh_sizes_restored")
STRIP = EXAMPLES / "Photonics_StripWaveguide.hzn"


@pytest.fixture(scope="module")
def maker():
    """The functions of examples/make_photonics.py."""
    return runpy.run_path(str(EXAMPLES / "make_photonics.py"))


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
    d.boundaries.append(Assignment("R", "Lumped RLC", {}))
    assert scaling.choose(d, 1.9e14) == 1


def test_messages_name_real_sizes_and_wavelengths():
    """The solver sees the enlarged model; its messages speak of the real one, below 10 THz as ever."""
    assert scaling.size_text(0.25e-3) == "0.25 mm" and scaling.size_text(1e-3, 0, 2.5e-3) == "(1, 0, 2.5) mm"
    assert scaling.freq_text(2.45e9) == "2.45 GHz" and scaling.freq_text(1e9, 2e9) == "1, 2 GHz"
    assert bridge.solved_frequencies_text("S", [2e9, 1e9]) == "Sweep 'S': 2 adaptively sampled frequencies (GHz): 1, 2"
    scaling.activate(1000)
    assert scaling.size_text(0.22e-3) == "220 nm" and scaling.size_text(1e-3, 0, 5e-4) == "(1000, 0, 500) nm"
    assert scaling.freq_text(C0 / 1.55e-3) == "193.414 THz (1550 nm)"
    assert bridge.solved_frequencies_text("S", [C0 / 1.5e-3, C0 / 1.6e-3]) == \
        "Sweep 'S': 2 adaptively sampled frequencies: 187.37, 199.862 THz (1600, 1500 nm)"
    assert freq_text(C0 / 1.31e-6) == "228.849 THz (1310 nm)" and freq_text(5.8e9) == "5.8 GHz"


def test_picked_lengths_keep_nanometres():
    """A picked or typed length under 100 nm was float noise of the view for a model in mm, in nm it is a slab."""
    assert clean_length(90e-9, "nm") == 90e-9 and clean_length(-20e-9, "um") == -20e-9
    assert clean_length(90e-9) == 0 and clean_length(1e-16, "nm") == 0
    assert np.array_equal(clean_point([90e-9, 1e-17, -5e-9], "nm"), [90e-9, 0, -5e-9])


def test_results_are_stored_in_real_size(tmp_path):
    scaling.activate(1000)
    st = scaling.open_store(tmp_path)
    st.save_sparams("Sweep", [2e11], np.eye(2)[None], [50, 50], [{"name": "1", "deembed": 1e-3}], gamma=[[1j, 2j]])
    st.write_json("convergence.json", {"passes": [{"pass": 1, "gamma": [[[0.0, 5.0]]]}], "frequencies": [2e11]})
    st.save_npz("mesh.npz", nodes=np.ones((2, 3)), tets=np.array([[0, 1]], np.int32))
    st.write_json("mesh_stats.json", {"tets": 1, "nodes": 2000, "objects": [{"min_edge": 1e-3, "max_vol": 1e-9}]})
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
    stats = real.read_json("mesh_stats.json")
    assert stats["nodes"] == 2000                                          # a number, not coordinates
    assert stats["objects"] == [{"min_edge": pytest.approx(1e-6), "max_vol": pytest.approx(1e-18)}]
    assert st.sparams("Sweep")["freq"][0] == pytest.approx(2e11)          # and enlarged for the solver itself
    assert st.read_json("convergence.json")["frequencies"] == [pytest.approx(2e11)]


def test_effective_and_group_index():
    f = np.linspace(1.8e14, 2.0e14, 5)
    n = 2.4 + 0.3 * (f / 1.9e14 - 1)
    d = {"freq": f, "gamma": (1j * 2 * np.pi * f / C0 * n)[:, None]}
    assert np.allclose(effective_index(d)[:, 0], n)
    assert np.allclose(group_index(d)[:, 0], n + 0.3 * f / 1.9e14, rtol=1e-4)      # ng = n + f dn/df


def test_group_index_of_an_interpolating_sweep(tmp_path):
    """Between the solved frequencies gamma is interpolated, its slope has steps there: the group index comes from the
    solved ones. With the two ends of the sweep alone it was the same at every wavelength."""
    def gamma(f):
        return (1j * 2 * np.pi * f / C0 * (2.4 + 0.3 * (f / 1.9e14 - 1) + 2 * (f / 1.9e14 - 1) ** 2))[:, None]
    solved, f = np.linspace(1.8e14, 2.0e14, 9), C0 / np.linspace(C0 / 2.0e14, C0 / 1.8e14, 6)[::-1]
    st = ResultStore(tmp_path)
    interpolated = 1j * np.interp(f, solved, gamma(solved)[:, 0].imag)[:, None]
    st.save_sparams("Sweep", f, np.zeros((6, 1, 1)), [50], [{"name": "1"}], solved=solved, gamma=interpolated,
                    gamma_solved=gamma(solved))
    x = f / 1.9e14
    exact = 2.4 + 0.3 * (x - 1) + 2 * (x - 1) ** 2 + x * (0.3 + 4 * (x - 1))
    assert np.allclose(group_index(st.sparams("Sweep"))[:, 0], exact, rtol=1e-6)


def test_material_survives_the_project_file(tmp_path):
    p = Project("P")
    p.materials.append(Material(name="glass", dispersion="Sellmeier", sellmeier_b="1.1", sellmeier_c="100nm"))
    p.save(tmp_path / "p.hzn")
    m = Project.load(tmp_path / "p.hzn").material("glass")
    assert (m.dispersion, m.sellmeier_b, m.sellmeier_c) == ("Sellmeier", "1.1", "100nm")


def test_example_files_are_current(tmp_path, maker):
    projects = maker["make"]()
    assert {p.name for p in projects} == {f.stem for f in EXAMPLES.glob("Photonics_*.hzn")}
    for p in projects:
        p.save(tmp_path / f"{p.name}.hzn")
        stored, made = (json.loads((folder / f"{p.name}.hzn").read_text(encoding="utf-8"))["designs"]
                        for folder in (EXAMPLES, tmp_path))
        assert stored == made, p.name


def drawn(d: Design, *names: str, project: Project | None = None) -> tuple[Evaluator, dict]:
    K.ensure_gmsh("hertzon_test")
    ev = scaling.enlarged(d, d.evaluator(project))
    ctx, tess = K.draw(d, ev, list(names) or K.model_names(d))
    assert not ctx.errors
    return ev, tess


@pytest.mark.parametrize("file", sorted(f.name for f in EXAMPLES.glob("Photonics_*.hzn")))
def test_examples_are_valid(file):
    p = Project.load(EXAMPLES / file)
    for d in p.designs:
        if d.kind == "3d":
            _, tess = drawn(d, project=p)
            assert not [c for c in validate(p, d, tess) if c.level in ("error", "warning")]
        assert d.reports and all(t for r in d.reports for t in r.traces)


def test_bodies_under_100_nm_have_their_real_size(tmp_path, maker, monkeypatch):
    """OpenCASCADE takes points closer than 0.1 um for one. The window, the checks, the STEP export and import build the
    enlarged model like the solver and bring it back to its size."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")            # the cache of translated STEP files
    d = maker["rib"]().designs[0]
    ev, tess = drawn(d)
    assert ev.enlarged == 1000
    slab = tess["Slab"]
    assert slab.bbox == pytest.approx((-2e-6, 0, -110e-9, 2e-6, 0.3e-6, -20e-9), abs=1e-15)
    assert slab.volume == pytest.approx(4e-6 * 0.3e-6 * 90e-9, rel=1e-6)
    assert max(slab.face_area) == pytest.approx(4e-6 * 0.3e-6, rel=1e-6)
    # the core stands in the slab: both are silicon, the cladding around them is another material
    over = {frozenset(x[:2]): x[2:] for x in K.solid_overlaps(d, ev, ["Cladding", "Core"])}
    assert over[frozenset(("Cladding", "Core"))][0] == pytest.approx(500e-9 * 220e-9 * 0.3e-6, rel=1e-6)
    step = export(tmp_path / "slab.step", d, ev, "Slab")
    assert np.ptp(points(step), axis=0) == pytest.approx([4, 0.3, 0.09], abs=1e-6)       # um
    back = Design("Back")
    back.units = "nm"
    back.add_object("Import", name="Slab", material="silicon_optical", File=str(step), Body="0")
    again = drawn(back)[1]["Slab"]
    assert again.bbox == pytest.approx(slab.bbox, abs=1e-15) and again.volume == pytest.approx(slab.volume, rel=1e-6)


def export(path, d: Design, ev: Evaluator, *names: str):
    import gmsh
    gmsh.model.remove()
    gmsh.model.add("export")
    K.build_design(d, ev, names=list(names))
    K.write_step(str(path), ev.enlarged)
    gmsh.model.remove()
    return path


def points(step) -> np.ndarray:
    """The corners of the bodies of a STEP file in um (its coordinates are millimetres)."""
    import re
    text = "".join(step.read_text().split())
    assert "SI_UNIT(.MILLI.,.METRE.)" in text
    at = dict(re.findall(r"#(\d+)=CARTESIAN_POINT\('[^']*',\(([^)]*)\)\)", text))
    return 1e3 * np.array([[float(x) for x in at[n].split(",")] for n in
                           re.findall(r"=VERTEX_POINT\('[^']*',#(\d+)\)", text)])


def test_a_sheet_a_few_100_nm_away_lies_outside():
    """The check allowed 1 um, more than the gaps of a photonic model."""
    def note(gap, units):
        d = Design("D")
        d.units = units
        d.add_object("CreateBox", name="Glass", material="silica_optical", Position="0,0,0", XSize="2", YSize="2",
                     ZSize="2")
        d.add_object("CreateRectangle", name="Sheet", Position=f"0,0,2+{gap}", Axis="Z", XSize="1", YSize="1")
        return [m for _, m in broken_body_notes(d, drawn(d)[1]) if "outside every solid" in m]
    assert not note("0", "um") and note("0.3um", "um")
    assert not note("0", "mm") and not note("0.5um", "mm") and note("10um", "mm")


def test_closed_walls_are_named():
    """Perfect conductors around a bend or a splitter keep the light it radiates in the model."""
    def notes(p, d):
        return [c.message for c in validate(p, d) if c.level == "warning" and "outer walls are perfect conductors" in
                c.message]
    p = Project.load(STRIP)
    d = p.design("Strip")
    assert not notes(p, d)
    d.boundaries.clear()
    assert notes(p, d)
    d.setups[0].props["PortsOnly"] = "True"             # the modes alone need no open boundary
    assert not notes(p, d)
    cell = Project.load(EXAMPLES / "Photonics_GratingMirror.hzn")       # the sides repeat, the Floquet ports absorb
    assert not notes(cell, cell.designs[0])


def solve(tmp_path, p: Project, design: str) -> ResultStore:
    p.save(tmp_path / "p.hzn")
    assert bridge.run(str(tmp_path / "p.hzn"), design, "Setup1", str(tmp_path / "out")) == 0
    return ResultStore(tmp_path / "out")


def glass_line(maker, kind: str, **props) -> Project:
    """A plane wave in glass (perfect conductors above and below, perfect magnetic walls at the sides) that runs into an
    open boundary after 1 um."""
    p = Project("P")
    d = p.designs[0]
    d.name, d.units = "D", "um"
    maker["solid"](d, "Cladding", "silica_optical", Position="0um,0um,0um", XSize="0.5um", YSize="1um", ZSize="0.5um")
    maker["port"](d, 1, Position="0um,0um,0um", Axis="Y", XSize="0.5um", ZSize="0.5um")
    maker["boundary"](d, "Open", kind, "+y", **props)
    maker["boundary"](d, "Sides", "Perfect H", "-x +x")
    q = schema.defaults(schema.MESH_OPS["Length Based Inside Selection"])
    q.update(MaxLength="0.15um")
    d.mesh_ops.append(Assignment("M", "Length Based Inside Selection", q, objects=["Cladding"]))
    maker["setup"](d, "1550nm", "1500nm", "1600nm", "50nm", MaximumPasses="1")
    d.setups[0].sweeps.clear()
    return p


def reflection_db(st: ResultStore) -> float:
    return 20 * np.log10(abs(st.sparams("LastAdaptive")["S"][0, 0, 0]))


def test_radiation_boundary_in_glass(tmp_path, maker):
    """It absorbed a wave in vacuum: light in glass came back with (n - 1)/(n + 1), -14.8 dB."""
    assert reflection_db(solve(tmp_path, glass_line(maker, "Radiation"), "D")) < -45


def test_pml_continues_the_glass(tmp_path, maker):
    """The object with the PML became air, and so were its layers."""
    p = glass_line(maker, "PML", Thickness="0.4um", Layers="4")
    d = p.designs[0]
    d.boundaries[:] = [b for b in d.boundaries if b.kind == "PML"]          # TE10 of a guide of 0.8 um in glass: above
    d.obj("Cladding").history[0].props["XSize"] = "0.8um"                   # its cutoff there, far below it in air
    d.obj("PortFace1").history[0].props["XSize"] = "0.8um"
    d.obj("Cladding").history[0].props["ZSize"] = d.obj("PortFace1").history[0].props["ZSize"] = "0.4um"
    st = solve(tmp_path, p, "D")
    assert effective_index(st.sparams("LastAdaptive"))[0, 0].real == pytest.approx(
        np.sqrt(1.444 ** 2 - (1.55 / 1.6) ** 2), abs=0.003)
    assert reflection_db(st) < -30


def run(tmp_path, design, edit=None):
    p = Project.load(STRIP)
    d = p.design(design)
    if edit:
        edit(d, d.setups[0])
    return solve(tmp_path, p, design)


def test_strip_waveguide_carries_its_mode_without_loss(tmp_path):
    """One wave port mode at both ends: matched, no power lost, and the index of a 2D mode solver (femwell: 2.4454 with
    n = 3.476; 2.446 with the 3.4777 of the library). Here the core is drawn before its cladding: the port took the
    material of the last solid drawn over its face and lost 19 % of the power."""
    def short(d, st):
        d.variables["len"] = "0.8um"
        d.objects.insert(0, d.objects.pop([o.name for o in d.objects].index("Core")))
        assert d.objects.index(d.obj("Core")) < d.objects.index(d.obj("Cladding"))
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
        assert st.read_json("mesh_stats.json")["nodes"] == len(m["nodes"])
    # the stored field carries the 1 W of the port through the real cross-section (0.5 Re E x H*)
    port = np.load(tmp_path / "out" / "portfields_LastAdaptive.npz")
    x, t = port["nodes_1"], port["tris_1"]
    P = 0.5 * np.cross(port["E_1_1_0"], np.conj(port["H_1_1_0"]))[:, 1].real
    area = 0.5 * np.linalg.norm(np.cross(x[t[:, 1]] - x[t[:, 0]], x[t[:, 2]] - x[t[:, 0]]), axis=1)
    assert abs(np.sum(P[t].mean(1) * area)) == pytest.approx(1, abs=0.1)
    f = st.npz("fields_LastAdaptive.npz")
    assert 0.3 < np.abs(f["E_0_1"]).max() / np.abs(port["E_1_1_0"]).max() < 3


def test_heater_above_the_waveguide(tmp_path):
    """Two metals on the port face, as a heater and a plane below, are not the two conductors of a line: the port absorbed the
    light with one impedance for its whole face, and the search for the impedance between the metals did not end."""
    def heated(d, st):
        d.variables["len"] = "0.4um"
        for name, z in (("Heater", "1.1um"), ("Plane", "-1.25um")):
            d.add_object("CreateBox", name=name, material="copper", Position=f"-0.5um,0um,{z}", XSize="1um", YSize="len",
                         ZSize="0.1um")
        st.props["MaximumPasses"] = "1"
        st.sweeps.clear()
    s = run(tmp_path, "Strip", heated).sparams("LastAdaptive")
    assert abs(s["S"][0, 1, 0]) == pytest.approx(1, abs=2e-3) and abs(s["S"][0, 0, 0]) < 0.01
    assert effective_index(s)[0, 0].real == pytest.approx(2.446, abs=0.004)


def test_ports_side_by_side(tmp_path, maker, capsys):
    """Each port of a crossing touches two other ports. They counted as the two conductors of a line as well."""
    p = Project("P")
    d = p.designs[0]
    d.name, d.units = "D", "um"
    maker["solid"](d, "Cladding", "silica_optical", Position="-1um,-1um,0um", XSize="2um", YSize="2um", ZSize="0.7um")
    for name, x, y in (("Along_X", "1um", "0.225um"), ("Along_Y", "0.225um", "1um")):
        maker["solid"](d, name, "silicon_optical", Position=f"-{x},-{y},0um", XSize=f"2*{x}", YSize=f"2*{y}", ZSize="0.11um")
    for i, (x, axis, size) in enumerate((("-1um", "X", "YSize"), ("1um", "X", "YSize"), ("-1um", "Y", "XSize"),
                                         ("1um", "Y", "XSize")), 1):
        position = f"{x},-1um,0um" if axis == "X" else f"-1um,{x},0um"
        maker["port"](d, i, Position=position, Axis=axis, ZSize="0.7um", **{size: "2um"})
    maker["boundary"](d, "Open", "Radiation", "+z")
    maker["boundary"](d, "Middle", "Symmetry", "-z", Type="Perfect H")
    maker["setup"](d, "1550nm", "1500nm", "1600nm", "50nm", PortsOnly="True")
    d.setups[0].sweeps.clear()
    n = effective_index(solve(tmp_path, p, "D").sparams("LastAdaptive"))[0].real
    assert np.ptp(n) < 0.01 and n.mean() == pytest.approx(2.35, abs=0.1)
    assert capsys.readouterr().out.count("its modes and all other light are absorbed") == 4


def test_a_port_absorbs_all_light_and_not_only_its_mode(tmp_path, maker):
    """What a gap in a strip radiates forward arrives at the port beside the mode. It was reflected there: with one mode per port S21 was
    0.646, and with 24 modes 0.697."""
    p = Project("P")
    d = p.designs[0]
    d.name, d.units = "D", "um"
    maker["solid"](d, "Cladding", "silica_optical", Position="-0.95um,0um,0um", XSize="1.9um", YSize="2.4um", ZSize="0.81um")
    for name, y in (("In", "0um"), ("Out", "1.3um")):
        maker["solid"](d, name, "silicon_optical", Position=f"-0.25um,{y},0um", XSize="0.5um", YSize="1.1um", ZSize="0.11um")
    for i, y in enumerate(("0um", "2.4um"), 1):
        maker["port"](d, i, Position=f"-0.95um,{y},0um", Axis="Y", XSize="1.9um", ZSize="0.81um")
    maker["mesh"](d, ["In", "Out"], "100nm", "220nm")
    maker["boundary"](d, "Open", "Radiation", "-x +x +z")
    maker["boundary"](d, "Middle", "Symmetry", "-z", Type="Perfect H")
    maker["setup"](d, "1550nm", "1500nm", "1600nm", "50nm", MaximumPasses="1")
    d.setups[0].sweeps.clear()
    S = np.abs(solve(tmp_path, p, "D").sparams("LastAdaptive")["S"][0])
    assert S[1, 0] == pytest.approx(0.70, abs=0.015) and S[0, 0] == pytest.approx(0.36, abs=0.02)


def test_coupler_supermodes(tmp_path):
    """Two strips with a gap of 200 nm (in metres OpenCASCADE lost the bodies): the even mode, both guides in phase, has
    the higher index, the odd mode the lower one."""
    st = run(tmp_path, "Coupler_Modes", lambda d, st: st.sweeps.clear())
    n = effective_index(st.sparams("LastAdaptive"))[0].real
    assert n[0] - n[1] == pytest.approx(0.021, abs=0.001)
    for k, label in enumerate(st.read_json("ports.json")[0]["mode_labels"]):
        assert re.fullmatch(rf"P1 M{k + 1} \(hybrid, 9\d % E along x, {('even', 'odd')[k]} in x, even in z, n_eff {n[k]:.5g}\)", label)
    from hertzon.solver.port_modes import mode_picture, port_mode_table
    modes = port_mode_table(st, "LastAdaptive")[0]["modes"]
    assert [m["n_eff"] for m in modes] == pytest.approx(n, rel=1e-5) and modes[0]["wavelength_nm"] == 1550
    assert mode_picture(st, "LastAdaptive", 1, 1)[:4] == b"\x89PNG"


def test_scattering_of_a_sphere_follows_mie(tmp_path):
    """Light of 600 nm on a sphere of 300 nm with n = 2. Mie series: 9.755e-13 m2 forward (4 pi r2 |E|2 / |Ei|2), 2.983e-13 m2
    over all directions."""
    from hertzon.solver.farfield_post import farfield
    p = Project.load(EXAMPLES / "SphereRCS.hzn")
    d = p.designs[0]
    d.units, d.variables["R"] = "nm", "150nm"
    p.materials.append(Material(name="n2", dispersion="Refractive index", refractive_index="2", extinction="0"))
    d.objects[0].material = "n2"
    d.settings["AutoOpenPadding"] = "300nm"
    d.setups[0].props.update(Frequency="600nm", MaximumPasses="1")
    ff = farfield(solve(tmp_path, p, d.name), d, d.spheres[0].name, "LastAdaptive")
    assert ff["freq_0"][0] == pytest.approx(C0 / 600e-9)
    th, ph, U = np.ravel(ff["theta"]), np.ravel(ff["phi"]), np.sum(np.abs(ff["E_0_1"]) ** 2, axis=0)
    assert 4 * np.pi * U[0, 0] == pytest.approx(9.755e-13, rel=0.05)
    assert np.trapezoid(np.trapezoid(U, ph, axis=1) * np.sin(th), th) == pytest.approx(2.983e-13, rel=0.06)
    # the same power from the fields on the far field surface (Ei = 1 V/m)
    assert ff["Prad_0_1"][0] * 2 * 376.73 == pytest.approx(2.983e-13, rel=0.06)


def test_rib_index(tmp_path):
    """The slab of 90 nm is solved as drawn (femwell: 2.5694)."""
    p = Project.load(EXAMPLES / "Photonics_RibWaveguide.hzn")
    p.design("Rib").setups[0].sweeps.clear()
    n = effective_index(solve(tmp_path, p, "Rib").sparams("LastAdaptive"))[0, 0].real
    assert n == pytest.approx(2.5694, abs=0.002)


def test_grating_at_an_angle(tmp_path):
    """One cell with Floquet ports, light at 10 degrees to the normal. RCWA (grcwa, 61 orders): 99.0 % of the power comes back
    with E across the bars, 59.6 % with E along them."""
    p = Project.load(EXAMPLES / "Photonics_GratingMirror.hzn")
    d = p.designs[0]
    d.variables["scan_theta"] = "10deg"
    d.setups[0].sweeps.clear()
    power = np.abs(solve(tmp_path, p, d.name).sparams("LastAdaptive")["S"][0]) ** 2
    assert [power[1, 1], power[0, 0]] == pytest.approx([0.990, 0.596], abs=0.006)
    assert power.sum(axis=0) == pytest.approx(np.ones(4), abs=1e-3)


def test_grating_on_glass_with_its_orders(tmp_path, capsys):
    """Bars every 1.2 um on glass, where the wavelength is 1073 nm: light from above also leaves in the orders -1 and 1. RCWA
    (grcwa, 101 orders): 74.7 % straight on and 10.4 % in each order with E along the bars, 51.2 % and 19.3 % across them."""
    em = pytest.importorskip("emerge")
    p = Project.load(EXAMPLES / "Photonics_GratingMirror.hzn")
    d = p.designs[0]
    d.variables.update(P="1200nm", w="600nm", h="220nm", air="1um", len="200nm")
    d.obj("Cell").history[0].props.update(Position="-P/2,-len/2,0um", ZSize="air+h")
    d.add_object("CreateBox", name="Glass", material="silica_optical", Position="-P/2,-len/2,-air", XSize="P", YSize="len",
                 ZSize="air")
    d.mesh_ops[1].objects.append("Glass")
    d.setups[0].sweeps.clear()
    for e in d.excitations:
        e.props["NumberOfModes"] = "6"
    sp = solve(tmp_path, p, d.name).sparams("LastAdaptive")
    assert "Floquet port '" not in capsys.readouterr().out          # no warning about the ports
    assert row_names(sp["ports"])[:6] == [f"Below_{m}" for m in ("TE00", "TM00", "TEm10", "TMm10", "TE10", "TM10")]
    power = np.abs(sp["S"][0, :6, 6:8]) ** 2
    assert power[::2, 0] == pytest.approx([0.747, 0.104, 0.104], abs=0.004)
    assert power[1::2, 1] == pytest.approx([0.512, 0.193, 0.193], abs=0.004)

    def warnings(**props):
        d.excitations[0].props.update(props)
        with em.Simulation("warnings", save_file=False) as m:
            bridge.Bridge(p, d, d.setups[0], tmp_path / "w").prepare(m)
        return capsys.readouterr().out
    assert "orders (-1, 0), (0, 0), (1, 0). Set Number of modes to 6" in warnings(NumberOfModes="2")
    assert "has the permittivity 2.085, its Medium permittivity is 1" in warnings(Permittivity="1")
