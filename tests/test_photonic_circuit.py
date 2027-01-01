"""Circuits of guided light: waveguides, couplers, splitters and optical blocks (hertzon/solver/photonics.py)."""
import os
from pathlib import Path

import numpy as np
import pytest

from hertzon.model import circuit as CK
from hertzon.model.design import Assignment, Design, Project, Setup, Sweep, circuit_setup
from hertzon.solver import circuit as SC
from hertzon.solver.results import ResultStore, results_dir

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
C0 = 299792458.0
NM = np.linspace(1500, 1600, 1001)
F = C0 / NM * 1e9
GUIDE = {"Neff": "2.35", "Ng": "4.3", "Alpha": "3"}
GAMMA = 2j * np.pi / C0 * (2.35 * C0 / 1550e-9 + 4.3 * (F - C0 / 1550e-9)) + 300 * np.log(10) / 20


def circuit(parts: dict, nets: dict, project=None) -> Design:
    """parts: name -> (type, properties); nets: name -> pins as "Part:pin"."""
    d = Design(name="C", kind="circuit", setups=[circuit_setup()])
    for i, (name, (kind, props)) in enumerate(parts.items()):
        d.components.append(CK.Component(name, kind, 300 * i, 0, 0, {**CK.TYPES[kind].props, **props}))
    part = {c.name: c for c in d.components}
    for net, pins in nets.items():
        for q in pins.split():
            name, k = q.split(":")
            x, y = CK.pins(part[name])[int(k) - 1]
            d.components.append(CK.Component(f"N{len(d.components)}", "LABEL", x, y, 0, {"Net": net}))
    if project is not None:
        project.designs.append(d)
    return d


def ports(n: int) -> dict:
    return {f"P{i}": ("PORT", {"Num": str(i)}) for i in range(1, n + 1)}


def solve(d: Design, f=F, project=None) -> np.ndarray:
    return SC.analyze(project or Project(), d, np.atleast_1d(f)).S


def test_waveguide_delays_and_loses_light():
    S = solve(circuit({**ports(2), "W": ("WGUIDE", {"L": "1mm", **GUIDE})}, {"a": "P1:1 W:1", "b": "W:2 P2:1"}))
    assert np.allclose(S[:, 1, 0], np.exp(-GAMMA * 1e-3), atol=1e-7) and np.abs(S[:, 0, 0]).max() < 1e-7
    assert np.allclose(20 * np.log10(np.abs(S[:, 1, 0])), -0.3)


def test_interferometer_with_unequal_arms():
    d = circuit({**ports(3), "A": ("DCOUPLER", {}), "B": ("DCOUPLER", {}), "U": ("WGUIDE", {"L": "100um", **GUIDE}),
                 "L": ("WGUIDE", {"L": "200um", **GUIDE})},
                {"in": "P1:1 A:1", "u": "A:2 U:1", "l": "A:4 L:1", "v": "U:2 B:1", "m": "L:2 B:3", "x": "B:2 P2:1", "y": "B:4 P3:1"})
    S = solve(d)
    a, b = np.exp(-GAMMA * 1e-4), np.exp(-GAMMA * 2e-4)
    assert np.allclose(S[:, 1, 0], (a - b) / 2, atol=1e-7) and np.allclose(S[:, 2, 0], -0.5j * (a + b), atol=1e-7)
    dark = NM[1:-1][(np.diff(np.abs(S[:, 1, 0]))[:-1] < 0) & (np.diff(np.abs(S[:, 1, 0]))[1:] > 0)]
    assert np.diff(dark) == pytest.approx(dark[:-1] * dark[1:] / (4.3 * 1e5), abs=0.15)       # by the group index


def test_ring_of_a_coupler_and_a_waveguide():
    """A radius of 10 um, coupled by 10 %: the formula of the all-pass ring."""
    d = circuit({**ports(2), "A": ("DCOUPLER", {"K": "0.1"}), "W": ("WGUIDE", {"L": "2*pi*10um", **GUIDE})},
                {"in": "P1:1 A:1", "out": "A:2 P2:1", "r": "A:4 W:1", "s": "W:2 A:3"})
    t, x = np.sqrt(0.9), np.exp(-GAMMA * 2 * np.pi * 1e-5)
    assert np.allclose(solve(d)[:, 1, 0], (t - x) / (1 - t * x), atol=1e-5)


@pytest.mark.parametrize("phase, power", [("0deg", 1), ("90deg", 0.5), ("180deg", 0)])
def test_phase_shifter_between_two_splitters(phase, power):
    d = circuit({**ports(2), "A": ("YSPLIT", {}), "B": ("YSPLIT", {"Loss": "1dB"}), "H": ("PHASE", {"Phase": phase})},
                {"in": "P1:1 A:1", "u": "A:2 H:1", "v": "H:2 B:2", "l": "A:3 B:3", "out": "B:1 P2:1"})
    assert np.abs(solve(d, F[0])[0, 1, 0]) ** 2 == pytest.approx(power * 10 ** -0.1, abs=1e-6)


def test_grating_coupler_over_wavelength():
    d = circuit({**ports(2), "G": ("GCOUPLER", {"Loss": "4dB", "BW": "60nm"})}, {"a": "P1:1 G:1", "b": "G:2 P2:1"})
    assert 20 * np.log10(np.abs(solve(d, C0 / np.array([1550e-9, 1520e-9, 1580e-9]))[:, 1, 0])) == pytest.approx([-4, -7.01, -7.01], abs=0.01)


def test_light_leaves_at_a_free_pin_and_z0_has_no_meaning():
    """A free pin is no open end: without the other guide the coupler passes its half. The reference impedance of a port is
    that of a voltage; with 75 ohm light would be reflected."""
    parts = {"P1": ("PORT", {"Num": "1", "Z0": "75ohm"}), "P2": ("PORT", {"Num": "2"}), "A": ("DCOUPLER", {})}
    S = solve(circuit(parts, {"a": "P1:1 A:1", "b": "A:2 P2:1", "free": "A:4"}), F[0])[0]
    assert np.allclose(np.abs(S) ** 2, [[0, 0.5], [0.5, 0]], atol=1e-7)


def test_waveguides_meet_in_pairs():
    """Three matched pins at one point would reflect a ninth of the light, which no waveguide does."""
    nets = {"a": "P1:1 W:1", "b": "W:2 P2:1 V:1"}
    with pytest.raises(SC.CircuitError, match=r"3 pins of guided light meet at one point \(P2 pin 1, W pin 2, V pin 1\)"):
        solve(circuit({**ports(2), "W": ("WGUIDE", {}), "V": ("WGUIDE", {})}, nets))


def solved(project: Project, name: str, f, S, gamma=None, ports_only="False", kind="Wave Port") -> Design:
    """A 3D design of the project with the stored S-parameters or port modes of a solver run."""
    n = np.shape(S)[1]
    d = Design(name=name, setups=[Setup("Setup1", {"Frequency": "1550nm", "PortsOnly": ports_only}, [Sweep("Sweep")])])
    d.excitations = [Assignment(str(i + 1), kind, {"PortNumber": str(i + 1)}) for i in range(n)]
    project.designs.append(d)
    out = results_dir(project.path, name, "Setup1")
    out.mkdir(parents=True)
    ResultStore(out).save_sparams("Sweep", f, S, [50] * n, [{"name": str(i + 1), "number": i + 1, "kind": kind} for i in range(n)],
                                  gamma=gamma, ports_only=ports_only == "True")
    return d


@pytest.fixture()
def project(tmp_path):
    p = Project("P", designs=[])
    p.save(tmp_path / "p.hzn")
    return p


@pytest.mark.parametrize("points, error", [(5, 1e-6), (3, 0.03)])
def test_waveguide_with_the_index_of_a_solved_design(project, points, error):
    f = np.linspace(F[-1], F[0], points)
    index = lambda f: 2.35 - 0.0021 * (f - 1.934e14) / 1e12 * 5 + 2e-5 * ((f - 1.934e14) / 1e12) ** 2       # noqa: E731
    solved(project, "Strip", f, np.zeros((points, 1, 1)), (2j * np.pi * f / C0 * index(f))[:, None], "True")
    d = circuit({**ports(2), "W": ("WGUIDE", {"L": "100um", "Alpha": "0", "Design": "Strip"})},
                {"a": "P1:1 W:1", "b": "W:2 P2:1"}, project)
    r = SC.analyze(project, d, F)
    assert np.allclose(r.S[:, 1, 0], np.exp(-2j * np.pi * F / C0 * index(F) * 1e-4), atol=error) and not r.warnings
    beside = SC.analyze(project, d, C0 / np.array([1620e-9]))
    assert "'Strip' is solved from 1500 to 1600 nm" in beside.warnings[0]
    assert np.allclose(beside.S[0, 1, 0], np.exp(-2j * np.pi * C0 / 1620e-9 / C0 * index(C0 / 1620e-9) * 1e-4), atol=0.1)


def test_waveguide_from_one_wavelength_says_so(project):
    f = np.array([C0 / 1550e-9])
    solved(project, "Strip", f, np.zeros((1, 1, 1)), (2j * np.pi * f / C0 * 2.35)[:, None], "True")
    nets = {"a": "P1:1 W:1", "b": "W:2 P2:1"}
    r = SC.analyze(project, circuit({**ports(2), "W": ("WGUIDE", {"L": "1mm", "Design": "Strip", **GUIDE})}, nets), F)
    assert np.allclose(r.S[:, 1, 0], np.exp(-GAMMA * 1e-3), atol=1e-4) and "does not give its group index" in r.warnings[0]
    project.designs.append(Design(name="New"))
    for name, text in (("New", "'New' has no solved waveguide mode yet"), ("Other", "the project has no design 'Other'")):
        with pytest.raises(SC.CircuitError, match=f"^W: .*{text}"):
            SC.analyze(project, circuit({**ports(2), "W": ("WGUIDE", {"Design": name})}, nets), F)


def test_two_solved_halves_make_a_ring(project):
    """Each half couples 10 % into a guide and carries the light along half the ring. Joined at two pins they are the add-drop
    ring of the formula, with a loss of 1 % per half; unused pins of a block absorb."""
    half = np.exp(-2j * np.pi * (F - 1.9e14) / 9e12) * np.sqrt(0.99)
    t, k = np.sqrt(0.9), -1j * np.sqrt(0.1)
    S = np.zeros((F.size, 4, 4), complex)               # 1, 2: the guide, 3, 4: the ring; light from 1 leaves at 2 and 3
    for (i, j), v in {(1, 0): t, (2, 0): k * np.sqrt(half), (1, 3): k * np.sqrt(half), (2, 3): t * half}.items():
        S[:, i, j] = S[:, j, i] = v
    solved(project, "Half", F, S)
    block = ("EM", {"Design": "Half", "Solution": "Setup1 : Sweep", "Ports": "4"})
    d = circuit({**ports(3), "A": block, "B": block}, {"in": "P1:1 A:1", "out": "P2:1 A:2", "drop": "P3:1 B:2", "r": "A:3 B:4", "s": "B:3 A:4"},
                project)
    S = SC.analyze(project, d, F[::10]).S
    x = half[::10] ** 2
    assert np.allclose(S[:, 2, 0], k * k * half[::10] / (1 - t * t * x), atol=1e-6)
    assert np.allclose(np.abs(S[:, 1, 0]), np.abs(t * (1 - x) / (1 - t * t * x)), atol=1e-6)


def test_example_interferometer():
    """The outputs take turns over the wavelength at the distance that the group index and the 50 um between the arms give."""
    p = Project.load(EXAMPLES / "Photonics_Interferometer.hzn")
    d = p.designs[0]
    S = solve(d, project=p)
    up, down = (20 * np.log10(np.abs(S[:, i, 0])) for i in (1, 2))
    assert -8.2 < max(up.max(), down.max()) < -8.02         # two fibres, 2 dB/cm and a maximum close to 1550 nm
    dark = NM[1:-1][(np.diff(up)[:-1] < 0) & (np.diff(up)[1:] > 0)]
    assert np.diff(dark) == pytest.approx(dark[:-1] * dark[1:] / (4.195 * 5e4), abs=0.15)
    assert up[np.argmin(down)] > -30 and np.abs(S[:, 0, 0]).max() < 1e-6


def test_example_large_ring(tmp_path):
    """The circuit of the example with a coupling region whose numbers are known: the add-drop ring of the formula."""
    p = Project.load(EXAMPLES / "Photonics_LargeRing.hzn")
    p.save(tmp_path / "ring.hzn")
    d = p.design("Ring")
    beta = 2 * np.pi / C0 * (2.35 * C0 / 1550e-9 + 4.3 * (F - C0 / 1550e-9))
    R, theta = 10e-6, np.deg2rad(32)
    arc, guide = np.exp(-1j * beta * 2 * theta * R), np.exp(-1j * beta * 12e-6)
    t, k = np.sqrt(0.9), -1j * np.sqrt(0.1)
    S = np.zeros((F.size, 4, 4), complex)               # 1, 2: the guide; 3, 4: the ring, from 1 the light leaves at 2 and 4
    for (i, j), v in {(1, 0): t * guide, (3, 0): k * np.sqrt(arc * guide), (1, 2): k * np.sqrt(arc * guide), (3, 2): t * arc}.items():
        S[:, i, j] = S[:, j, i] = v
    out = results_dir(p.path, "Coupling", "Setup1")
    out.mkdir(parents=True)
    ResultStore(out).save_sparams("Sweep", F[::-1], S[::-1], [50] * 4, [{"name": str(i), "number": i, "kind": "Wave Port"} for i in range(1, 5)],
                                  gamma=np.tile(1j * beta[::-1, None], 4))
    for c in d.components:
        if c.type == "WGUIDE":
            c.props["Alpha"] = "0"
    got = SC.analyze(p, d, F[::10]).S
    once = (arc * np.exp(-1j * beta * (np.pi - 2 * theta) * R))[::10]       # half a turn
    drop = k * k * once / (1 - t * t * once ** 2)
    assert np.allclose(np.abs(got[:, 3, 0]), np.abs(drop), atol=1e-4) and np.abs(got[:, [0, 2], 0]).max() < 1e-4
    assert np.allclose(np.abs(got[:, 1, 0]) ** 2, 1 - np.abs(drop) ** 2, atol=1e-4)


def test_sweep_in_wavelengths():
    """Photonic parts at 1 to 10 GHz, the sweep of a new circuit, are refused. Placing the first one changes that sweep."""
    d = circuit({**ports(2), "W": ("WGUIDE", {})}, {"a": "P1:1 W:1", "b": "W:2 P2:1"})
    with pytest.raises(SC.CircuitError, match=r"photonic parts \(W\), its sweep starts at 1 GHz. Enter the sweep in wavelengths"):
        solve(d, [1e9, 1e10])
    assert CK.optical_sweep(d) and not CK.optical_sweep(d)
    assert d.setups[0].sweeps[0].props["Start"] == "1500nm"
    d.components[2].props["Lambda"] = "2GHz"
    with pytest.raises(SC.CircuitError, match="W: 2GHz is no wavelength of light"):
        solve(d)


def test_heater_is_tuned_over_a_full_turn(project):
    """The phase of a heater starts at 0, of which 50 % are nothing. Half a turn swaps the outputs of the interferometer."""
    from hertzon.gui.circuit_tuning import CircuitTuning
    d = circuit({**ports(3), "A": ("YSPLIT", {}), "H": ("PHASE", {"Phase": "phi"}), "B": ("DCOUPLER", {})},
                {"in": "P1:1 A:1", "u": "A:2 H:1", "v": "H:2 B:1", "l": "A:3 B:3", "x": "B:2 P2:1", "y": "B:4 P3:1"}, project)
    d.variables["phi"] = "0deg"
    CK.optical_sweep(d)
    tuning = CircuitTuning(project, d, "Setup1", "Sweep", ["var:phi"])
    assert tuning.ranges.tolist() == [[-180, 180]]
    power = lambda deg: (np.abs(tuning.sparams([deg])[0][0, 1:, 0]) ** 2).tolist()                 # noqa: E731
    assert power(0) == pytest.approx([0.5, 0.5], abs=1e-6)
    assert power(90) == pytest.approx([1, 0], abs=1e-6)         # both arms reach pin 2 of the coupler 90 degrees late
    assert power(-90) == pytest.approx([0, 1], abs=1e-6)


def test_parts_in_the_schematic(project):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.circuit_editor import CircuitEditor, ComponentDialog, component_icon, value_lines
    from hertzon.gui.circuit_tuning import tunable_parameters
    from hertzon.gui.doc import Document
    from hertzon.gui.panels import PropertiesPanel
    f = np.linspace(F[-1], F[0], 5)
    solved(project, "Strip", f, np.zeros((5, 1, 1)), (2j * np.pi * f / C0 * 2.35)[:, None], "True")
    solved(project, "Coupler", C0 / np.linspace(1570e-9, 1530e-9, 3), np.zeros((3, 4, 4)))
    d = circuit({}, {}, project)
    doc = Document(project)
    doc.set_design("C")
    ed = CircuitEditor(doc)
    ed.add_em_block("Coupler", 0, 0)
    sweep = d.setups[0].sweeps[0].props
    assert d.components[0].type == "EM" and (sweep["Start"], sweep["Stop"]) == ("1530nm", "1570nm")
    ed.add_em_block("Strip", 300, 0)                            # only its modes are solved: a length of waveguide
    guide = d.components[1]
    assert guide.type == "WGUIDE" and value_lines(guide) == ["L=100um  2 dB/cm", "Strip"]
    for t in CK.PHOTONIC_TYPES:
        assert ed.place(t, 0, 200) and not component_icon(t).isNull() and value_lines(d.components[-1])[0]
    port = ed.place("PORT", 0, 400)
    assert ed.light and value_lines(port, ed.light) == [f"Num={port.props['Num']}"]                 # no impedance
    assert not ComponentDialog(doc, port)._form.isRowVisible(1 + list(port.props).index("Z0"))
    # the values of a waveguide with the index of a design: in the dialog, in the Properties panel and for tuning
    dlg, panel = ComponentDialog(doc, guide), PropertiesPanel(doc)
    shown = lambda: [k for k, e in dlg.fields.items() if dlg._form.isRowVisible(e)]                # noqa: E731

    def rows(name: str) -> list[str]:
        panel.show_component(name)
        table = panel.tabs.widget(0).table
        return [table.item(r, 0).text() for r in range(table.rowCount())]
    tuned = lambda name: [k.split(":")[2] for k, _, _ in tunable_parameters(d) if k.startswith(f"part:{name}:")]    # noqa: E731
    assert shown() == ["L", "Alpha", "Design"] and rows(guide.name) == ["Name", "L", "Alpha", "Index from"]
    assert tuned(guide.name) == ["L", "Alpha"] and tuned(port.name) == [] and rows(port.name) == ["Name", "Num"]
    dlg.fields["Design"].setCurrentIndex(0)
    assert shown() == ["L", "Alpha", "Design", "Neff", "Ng", "Lambda"] and dlg.values()[1]["Design"] == ""
    guide.props["Design"] = ""
    assert rows(guide.name)[3:] == ["Index from", "Neff", "Ng", "Lambda"]
    assert tuned(guide.name) == ["L", "Alpha", "Neff", "Ng", "Lambda"]
    # project files with three cross-sections dropped on the schematic: a waveguide for each, one below the other
    made = ed.import_project_files([str(EXAMPLES / f"Photonics_{n}Waveguide.hzn") for n in ("Rib", "Nitride")], 0, 600)
    new = [c for c in d.components if c.name in made]
    assert [(c.type, c.y) for c in new] == [("WGUIDE", y) for y in (600, 720, 840)] and all(c.props["Design"] for c in new)
