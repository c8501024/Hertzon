"""Planar designs (SolutionType "Planar MoM"): the 3D model read as a layered board, the checks that stop what the
2.5D method of moments cannot model, and solves on lines with a known answer."""
import json
from pathlib import Path

import numpy as np
import pytest

from hertzon.model import schema
from hertzon.model.design import Assignment, Project, Setup, Sweep
from hertzon.model.structures import CATALOG

pytest.importorskip("hertzon_mom")
pytest.importorskip("shapely")

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def _copper(name: str, objs: list[str]) -> Assignment:
    return Assignment(name, "Finite Conductivity", schema.defaults(schema.BOUNDARIES["Finite Conductivity"]),
                      objects=objs)


def _port(name: str, num: int, obj: str, line: str) -> Assignment:
    props = schema.defaults(schema.EXCITATIONS["Lumped Port"])
    props.update(PortNumber=str(num), IntegrationLine=line)
    return Assignment(name, "Lumped Port", props, objects=[obj])


def _microstrip(w="1.1mm", h="0.508mm", er="3.66", length="30mm"):
    """A through line on one layer with lumped ports at both ends (the layout of examples/Microstrip.hzn)."""
    p = Project()
    d = p.designs[0]
    d.settings["SolutionType"] = "Planar MoM"
    d.variables.update(w=w, h=h, L=length, W="20mm")
    from hertzon.model.materials import Material
    p.materials.append(Material(name="sub", permittivity=er, loss_tangent="0"))
    d.add_object("CreateBox", "Substrate", material="sub", Position="-W/2,0,0", XSize="W", YSize="L", ZSize="h")
    d.add_object("CreateRectangle", "Ground", Position="-W/2,0,0", Axis="Z", XSize="W", YSize="L")
    d.add_object("CreateRectangle", "Trace", Position="-w/2,0,h", Axis="Z", XSize="w", YSize="L")
    d.add_object("CreateRectangle", "P1", Position="-w/2,0,0", Axis="Y", XSize="w", ZSize="h")
    d.add_object("CreateRectangle", "P2", Position="-w/2,L,0", Axis="Y", XSize="w", ZSize="h")
    d.boundaries.append(Assignment("Gnd", "Perfect E", {}, objects=["Ground"]))
    d.boundaries.append(Assignment("Cu", "Perfect E", {}, objects=["Trace"]))
    d.excitations += [_port("1", 1, "P1", "0,0,0;0,0,h"), _port("2", 2, "P2", "0,L,0;0,L,h")]
    st = Setup("Setup1", props=schema.defaults(schema.PLANAR_SETUP))
    st.props.update(Frequency="3GHz", Board="Infinite")
    sw = Sweep("Sweep")
    sw.props.update(SweepType="Interpolating", Distribution="Linear Count", Start="1GHz", Stop="5GHz", Count="21")
    st.sweeps.append(sw)
    d.setups.append(st)
    return p, d


def test_schema_helpers():
    p, d = _microstrip()
    assert schema.is_planar(d) and not schema.is_static(d)
    assert "Planar MoM" in schema.SOLUTION_TYPES and "Planar MoM" in schema.EXPERIMENTAL_TYPES
    assert schema.setup_props(d, d.setups[0]) is schema.PLANAR_SETUP
    assert schema.boundary_table(d) is schema.BOUNDARIES
    d.settings["SolutionType"] = "Modal"
    assert not schema.is_planar(d)


def test_extract_microstrip():
    from hertzon.solver.planar import extract
    p, d = _microstrip()
    m = extract(p, d, d.evaluator(p), 3e9)
    assert m.z == pytest.approx([0.0, 0.508e-3])
    assert m.planes == [0] and list(m.metal) == [1]
    assert m.metal[1].area == pytest.approx(1.1e-3 * 30e-3, rel=1e-6)
    assert m.sigma is None
    a, b = m.ports
    assert a["ref"] == pytest.approx((0.0, 0.0), abs=1e-9) and a["dir"] == pytest.approx((0.0, -1.0))
    assert b["ref"] == pytest.approx((0.0, 0.03), abs=1e-9) and b["dir"] == pytest.approx((0.0, 1.0))
    assert a["width"] == pytest.approx(1.1e-3) and a["zref"] == 50.0
    geo = m.geometry()
    assert geo["layers"][0]["interface"] == 1 and geo["ports"][1]["dir"] == pytest.approx([0.0, 1.0])


@pytest.mark.parametrize("angle", ["0deg", "30deg", "17deg"])
def test_metal_with_edges_between_two_grid_steps(angle):
    """Half the width is 1.964775 mm, between two steps of the 10-nm grid the outlines are read on: the ends of the
    curves were rounded to different sides, the outline stayed open and the face was lost. Turned sheets that touch,
    their edges a step apart on the grid, stayed separate pieces."""
    from hertzon.model.design import Command
    from hertzon.solver.planar import Extractor, _polys, extract
    p, d = _microstrip(w="3.92955mm")
    for name in ("Substrate", "Ground"):
        d.obj(name).history[0].props.update(Position="-40mm,-40mm,0", XSize="80mm", YSize="80mm")
    d.boundaries[1].objects = ["Trace", "Stub", "End"]
    d.add_object("CreateRectangle", "Stub", Position="0.5*w,L/3,h", Axis="Z", XSize="5mm", YSize="1mm")
    d.add_object("CreateRectangle", "End", Position="-w/6,L,h", Axis="Z", XSize="w/3", YSize="4mm")
    for name in d.boundaries[1].objects:
        d.obj(name).history.append(Command.new("Rotate", Axis="Z", Angle=angle))
    d.excitations.clear()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Extractor, "ports", lambda self, m: [])
        m = extract(p, d, d.evaluator(p), 3e9)
    assert len(_polys(m.metal[1])) == 1
    assert m.metal[1].area == pytest.approx((3.92955 * 30 + 5 + 4 * 3.92955 / 3) * 1e-6, rel=1e-5)


def test_frequencies_without_a_unit_are_ghz():
    from hertzon.solver.planar import planar_frequencies
    p, d = _microstrip()
    d.setups[0].props["Frequency"] = "2.45"            # as in the sweeps and in 3D FEM
    assert planar_frequencies(d.setups[0], d.evaluator(p))[0] == pytest.approx(2.45e9)


def test_unsupported_parts_stop_the_solve():
    from hertzon.solver.planar import PlanarError, check_design, extract
    # a ground that covers half the board
    p, d = _microstrip()
    d.obj("Ground").history[0].props["XSize"] = "W/2"
    d.add_object("CreateBox", "Below", material="air", Position="-W/2,0,-2mm", XSize="W", YSize="L", ZSize="2mm")
    with pytest.raises(PlanarError, match="covers only 50 %"):
        extract(p, d, d.evaluator(p), 3e9)
    # a lumped element on the line
    p, d = _microstrip()
    d.boundaries.append(Assignment("C1", "Lumped RLC", schema.defaults(schema.BOUNDARIES["Lumped RLC"]),
                                   objects=["P1"]))
    msgs = check_design(p, d)
    assert any(lv == "error" and "Lumped RLC" in m for lv, m in msgs)
    # a port in the middle of the line (metal on both sides)
    p, d = _microstrip()
    d.obj("P1").history[0].props["Position"] = "-w/2,L/2,0"
    with pytest.raises(PlanarError, match="metal on one side only"):
        extract(p, d, d.evaluator(p), 3e9)


def test_outer_boundary_under_the_board_is_the_ground():
    """Without a ground sheet the underside of the substrate is the outer boundary, Perfect E by default."""
    from hertzon.solver.planar import PlanarError, extract
    p, d = _microstrip()
    d.objects = [o for o in d.objects if o.name != "Ground"]
    d.boundaries = [b for b in d.boundaries if b.name != "Gnd"]
    m = extract(p, d, d.evaluator(p), 3e9)
    assert m.planes == [0] and any("outer boundary" in n for n in m.notes)
    # an air box below the board: the outer boundary is not under the board, no ground
    d.add_object("CreateBox", "Below", material="air", Position="-W/2,0,-2mm", XSize="W", YSize="L", ZSize="2mm")
    with pytest.raises(PlanarError, match="needs a ground plane"):
        extract(p, d, d.evaluator(p), 3e9)


def test_validation_lists_what_is_not_used():
    from hertzon.model.validate import validate
    p, d = _microstrip()
    d.settings["AutoOpen"] = "Auto Open"
    checks = validate(p, d)
    assert not [c for c in checks if c.level == "error"], [c.message for c in checks if c.level == "error"]
    assert any("Auto Open not used" in c.message for c in checks)
    assert any("infinite in x and y" in c.message for c in checks)


def test_matched_line(tmp_path):
    """A lossless 50-ohm-ish line: |S11| small, |S21| = 1, phase of S21 = -beta L with eps_eff of the line."""
    from hertzon.solver.planar import PlanarRun
    p, d = _microstrip()
    PlanarRun(p, d, d.setups[0], tmp_path).run()
    assert json.loads((tmp_path / "status.json").read_text())["state"] == "done"
    r = np.load(tmp_path / "sparams_Sweep.npz")
    f, S = r["freq"], r["S"]
    assert len(f) == 21 and S.shape == (21, 2, 2)
    assert np.all(np.abs(S[:, 0, 0]) < 0.12)
    assert np.allclose(np.abs(S[:, 0, 0]) ** 2 + np.abs(S[:, 1, 0]) ** 2, 1.0, atol=2e-3)
    assert np.allclose(S[:, 1, 0], S[:, 0, 1], atol=1e-6)
    # eps_eff of 1.1 mm on 0.508 mm, er 3.66 (Hammerstad-Jensen 2.85 static, a little more with dispersion)
    ph = np.unwrap(np.angle(S[:, 1, 0]))
    beta = -np.polyfit(2 * np.pi * f, ph, 1)[0] * 299792458.0 / 0.03
    assert beta ** 2 == pytest.approx(2.85, rel=0.02)
    last = np.load(tmp_path / "sparams_LastAdaptive.npz")
    assert last["freq"] == pytest.approx([3e9])
    conv = json.loads((tmp_path / "convergence.json").read_text())
    assert conv["planar"] and conv["converged"]
    ports = json.loads((tmp_path / "ports.json").read_text())
    assert [q["name"] for q in ports] == ["1", "2"]
    assert (tmp_path / "Sweep.s2p").exists()


def test_ports_with_different_impedances(tmp_path):
    """A lossless line from a port of 50 ohm to one of 12.5 ohm: S21 is a ratio of powers (it was half as large)."""
    from hertzon.solver.planar import PlanarRun
    p, d = _microstrip(length="10mm")
    d.excitations[1].props["Impedance"] = "12.5ohm"
    d.setups[0].sweeps.clear()
    PlanarRun(p, d, d.setups[0], tmp_path).run()
    r = np.load(tmp_path / "sparams_LastAdaptive.npz")
    S = r["S"][0]
    assert list(r["z0"]) == [50.0, 12.5]
    assert S[0, 1] == pytest.approx(S[1, 0], abs=5e-3)
    assert (abs(S) ** 2).sum(0) == pytest.approx([1.0, 1.0], abs=1e-2)


def test_hairpin_example_reads():
    """The hairpin example switched to Planar MoM reads as one copper layer with two side ports."""
    from hertzon.solver.planar import extract
    p = Project.load(EXAMPLES / "HairpinFilter.hzn")
    d = p.design("Hairpin_N3")
    d.settings["SolutionType"] = "Planar MoM"
    m = extract(p, d, d.evaluator(p), 2.45e9)
    assert len(m.layers) == 1 and m.layers[0]["er"] == pytest.approx(3.66)
    assert m.sigma == pytest.approx(5.8e7)
    assert [q["dir"] for q in m.ports] == [pytest.approx((-1.0, 0.0)), pytest.approx((1.0, 0.0))]


def _stripline():
    """Stripline (two layers, top cover) with an open stub and a stub shorted through a via to the bottom ground:
    the case the stand-alone solver was checked on against FEM with wave ports (open-stub notch -1.1 %)."""
    from hertzon.model.materials import Material
    p = Project()
    d = p.designs[0]
    d.settings["SolutionType"] = "Planar MoM"
    d.variables.update(h="0.508mm", L="40mm", ws="0.55mm", W="40mm")
    p.materials.append(Material(name="ro", permittivity="3.66", loss_tangent="0.0037"))
    d.add_object("CreateBox", "Sub1", material="ro", Position="0,-W/2,0", XSize="L", YSize="W", ZSize="h")
    d.add_object("CreateBox", "Sub2", material="ro", Position="0,-W/2,h", XSize="L", YSize="W", ZSize="h")
    d.add_object("CreateRectangle", "Ground", Position="0,-W/2,0", Axis="Z", XSize="L", YSize="W")
    d.add_object("CreateRectangle", "Cover", Position="0,-W/2,2*h", Axis="Z", XSize="L", YSize="W")
    d.add_object("CreateRectangle", "Line", Position="0,-ws/2,h", Axis="Z", XSize="L", YSize="ws")
    d.add_object("CreateRectangle", "Open", Position="L/2-ws/2,ws/2,h", Axis="Z", XSize="ws", YSize="8mm")
    d.add_object("CreateRectangle", "Short", Position="L/4-ws/2,-ws/2-10mm,h", Axis="Z", XSize="ws", YSize="10mm")
    d.add_object("CreateCircle", "Pad", CenterPosition="L/4,-ws/2-10mm,h", Axis="Z", Radius="0.6mm")
    d.add_object("CreateCylinder", "Via", material="pec", CenterPosition="L/4,-ws/2-10mm,0", Axis="Z",
                 Radius="0.2mm", Height="h")
    d.add_object("CreateRectangle", "P1", Position="0,-ws/2,0", Axis="X", YSize="ws", ZSize="h")
    d.add_object("CreateRectangle", "P2", Position="L,-ws/2,0", Axis="X", YSize="ws", ZSize="h")
    d.boundaries.append(Assignment("Gnd", "Perfect E", {}, objects=["Ground", "Cover"]))
    d.boundaries.append(Assignment("Cu", "Perfect E", {}, objects=["Line", "Open", "Short", "Pad"]))
    d.excitations += [_port("1", 1, "P1", "0,0,0;0,0,h"), _port("2", 2, "P2", "L,0,0;L,0,h")]
    st = Setup("Setup1", props=schema.defaults(schema.PLANAR_SETUP))
    st.props.update(Frequency="4.8GHz", Board="Infinite")
    sw = Sweep("Sweep")
    sw.props.update(SweepType="Interpolating", Distribution="Linear Count", Start="4.5GHz", Stop="5.1GHz", Count="61")
    st.sweeps.append(sw)
    d.setups.append(st)
    return p, d


def test_stripline_with_via(tmp_path):
    from hertzon.solver.planar import PlanarRun, extract
    p, d = _stripline()
    m = extract(p, d, d.evaluator(p), 4.8e9)
    assert m.planes == [0, 2] and list(m.metal) == [1]
    (v,) = m.vias
    assert v["from"] == 1 and v["to"] is None
    assert v["r"] == pytest.approx(0.2e-3, rel=1e-6) and (v["x"], v["y"]) == pytest.approx((0.01, -0.010275))
    PlanarRun(p, d, d.setups[0], tmp_path).run()
    r = np.load(tmp_path / "sparams_Sweep.npz")
    s21 = np.abs(r["S"][:, 1, 0])
    # open-stub notch: 4.80-4.83 GHz in the stand-alone solver (fast / fine mesh), FEM with wave ports 4.877 GHz
    assert r["freq"][np.argmin(s21)] == pytest.approx(4.81e9, rel=0.01)
    # the via radiates into the parallel-plate mode: about 15 % of the power is gone (FEM 0.83-0.89)
    P = np.abs(r["S"][:, 0, 0]) ** 2 + s21 ** 2
    assert 0.78 < P.min() and P.max() < 0.92


def test_reports_read_planar_results(tmp_path):
    """The results of a planar solve go where the window looks for them: solution list, S-parameter report."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from hertzon.gui.doc import Document, result_dir
    from hertzon.gui.reports import ReportWindow, solution_list
    from hertzon.model.design import Report
    from hertzon.solver.planar import PlanarRun
    app = QApplication.instance() or QApplication([])  # noqa: F841
    p, d = _microstrip()
    p.save(tmp_path / "p.hzn")
    doc = Document(p)
    PlanarRun(p, d, d.setups[0], result_dir(doc, "Setup1")).run()
    assert "Setup1 : Sweep" in solution_list(doc) and "Setup1 : LastAdaptive" in solution_list(doc)
    w = ReportWindow(doc, Report("S", "Rectangular Plot", "Setup1 : Sweep", ["dB(S(2,1))", "dB(S(1,1))"]))
    x, y = w._trace_xy("dB(S(2,1))")
    assert len(x) == 21 and np.all(np.asarray(y) > -0.1)


def test_surface_current_plot(tmp_path):
    """Plot Fields of a planar solution: the surface current on the metal (1 W into port 1)."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from hertzon.gui import fields as F
    from hertzon.gui.doc import Document, result_dir
    from hertzon.solver.planar import PlanarRun
    app = QApplication.instance() or QApplication([])  # noqa: F841
    p, d = _microstrip()
    d.setups[0].sweeps[0].props["Enabled"] = "False"
    p.save(tmp_path / "p.hzn")
    doc = Document(p)
    PlanarRun(p, d, d.setups[0], result_dir(doc, "Setup1")).run()
    assert F.quantities(d) == F.PLANAR_QUANTITIES
    assert "Setup1 : LastAdaptive" in F.field_solutions(doc)
    prep = F.prepare_overlay(doc, None, "ComplexMag_Jsurf", "Setup1 : LastAdaptive", 0, 1)
    s = prep["sampled"][0]
    assert s.points[:, 2] == pytest.approx(0.508e-3)          # on the trace
    meshes, info = F.overlay_at(prep)
    vals = np.concatenate([m.point_data["ComplexMag_Jsurf"] for m, _ in meshes])
    # 1 W into 50 ohm: I = 0.2 A on a 1.1 mm trace, J ~ I / w = 180 A/m on average (more at the edges)
    assert 100 < np.median(vals) < 400
    vec, _ = F.overlay_at(F.prepare_overlay(doc, None, "Vector_Jsurf", "Setup1 : LastAdaptive", 0, 1))
    assert len(vec) and vec[0][0].n_points > 0
    # Animate lists frequencies and ports without E and H fields; Touchstone files name the solver
    from hertzon.solver.results import ResultStore
    st = ResultStore(result_dir(doc, "Setup1"))
    stored = F.stored_fields(st, "LastAdaptive")
    assert F.frequencies(stored) == [3e9] and F.ports(stored) == [1, 2]
    assert "method of moments" in (st.folder / "LastAdaptive.s2p").read_text().splitlines()[0]


def test_patch_far_field(tmp_path):
    """Far field of a planar patch (examples/PatchAntenna.hzn): the infinite sphere is evaluated from the stored
    current samples; directivity and efficiency as the standalone solver gives them."""
    from hertzon.gui.doc import Document, result_dir
    from hertzon.solver.farfield_post import farfield
    from hertzon.solver.ffquant import excited_quantities
    from hertzon.solver.planar import PlanarRun
    from hertzon.solver.results import ResultStore
    p = Project.load(EXAMPLES / "PatchAntenna.hzn")
    d = p.design("Patch245")
    d.settings["SolutionType"] = "Planar MoM"
    for sw in d.setups[0].sweeps:
        sw.props["Enabled"] = "False"
    p.designs = [d]
    p.save(tmp_path / "p.hzn")
    doc = Document(p)
    out = result_dir(doc, "Setup1")
    PlanarRun(p, d, d.setups[0], out).run()
    st = ResultStore(out)
    ff = farfield(st, d, d.spheres[0].name, "LastAdaptive")
    q = excited_quantities(st, d, ff, "LastAdaptive", 0)
    D = 10 * np.log10(q["DirTotal"].max())
    assert 6.0 < D < 7.0                       # 6.4 dBi; 3D FEM with its finite board: 6.6 dBi
    assert 0.3 < q["_eff"][0] < 0.55           # FR4 and surface waves: 41 % (3D FEM 48 %)
    th = ff["theta"]
    assert np.all(np.abs(ff["E_0_1"][:, th > np.pi / 2 + 1e-6]) == 0)    # nothing below the ground plane


def test_planar_tuning_solves_each_slider_position(tmp_path):
    """Tuning of a planar design: a slider position is solved in its own process (planar_tune), the panel
    hands the solved S-parameters to the reports."""
    import os
    import sys
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QEventLoop, QObject, QTimer, Signal
    from PySide6.QtWidgets import QApplication, QWidget
    from hertzon.gui.doc import Document
    from hertzon.gui.tuning import TuningPanel
    from hertzon.solver import planar_tune as PT
    app = QApplication.instance() or QApplication([])  # noqa: F841
    p, d = _microstrip()
    p.save(tmp_path / "p.hzn")
    # the process: a wider trace has a lower impedance than 50 ohm, so it reflects more
    vals = tmp_path / "v.json"
    vals.write_text(json.dumps({"w": "3mm"}))
    assert PT.main([str(tmp_path / "p.hzn"), d.name, "Setup1", PT.ADAPTIVE, str(vals), str(tmp_path / "o.npz")]) == 0
    with np.load(tmp_path / "o.npz") as z:
        assert z["S"].shape == (1, 2, 2) and abs(z["S"][0, 0, 0]) > 0.1
        S3 = z["S"][0, 0, 0]

    class Solver(QObject):
        finished = Signal(str, bool)

    class Win(QWidget):
        pass
    win = Win()
    win.doc, win.des, win.solver, win.report_tabs = Document(p), d, Solver(), {}
    panel = TuningPanel(win, "Setup1", PT.ADAPTIVE)
    assert panel.b_compute.text() == "Start Tuning"
    panel._start_planar(["w"])
    m = panel.model
    assert m.planar and m.values[0] == pytest.approx(1.1) and m.units == ["mm"]
    row = panel.rows[0]
    row["spin"].setValue(1.6)                       # the slider range: the solved value +-50 %
    panel._publish()
    assert panel._proc is not None and sys.executable
    loop = QEventLoop()
    panel._proc.finished.connect(lambda *_: QTimer.singleShot(0, loop.quit))
    QTimer.singleShot(120000, loop.quit)
    loop.exec()
    assert m.solved(panel.offsets()), panel.info.text()
    assert panel.state.active("Setup1 : LastAdaptive")
    data = panel.state.data(None)
    assert 0.02 < abs(data["S"][0, 0, 0]) < abs(S3) and data["ports"][0]["number"] == 1
    with pytest.raises(RuntimeError):
        m.sweep_variable(0, 0, [0.0], [0.0])
    panel.close()


def test_e_and_h_fields_are_optional(tmp_path):
    """The setup option 'E and H fields': off, only the surface current is saved; on, Plot Fields shows E and H in
    and above the board. 1 W on a 50 ohm line: E under the strip is about V / h = 10 V / 0.508 mm."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from hertzon.gui import fields as F
    from hertzon.gui.doc import Document, result_dir
    from hertzon.solver.planar import PlanarRun
    app = QApplication.instance() or QApplication([])  # noqa: F841
    p, d = _microstrip()
    d.setups[0].sweeps[0].props["Enabled"] = "False"
    p.save(tmp_path / "p.hzn")
    doc = Document(p)
    PlanarRun(p, d, d.setups[0], result_dir(doc, "Setup1")).run()
    with pytest.raises(RuntimeError, match="E and H fields"):
        F.prepare_overlay(doc, None, "ComplexMag_E", "Setup1 : LastAdaptive", 0, 1, plane="XY@0.25")
    d.setups[0].props["SaveFields"] = "True"
    PlanarRun(p, d, d.setups[0], result_dir(doc, "Setup1")).run()
    assert "Mag_E" in F.quantities(d) and "Vector_H" in F.quantities(d)
    prep = F.prepare_overlay(doc, None, "ComplexMag_E", "Setup1 : LastAdaptive", 0, 1, plane="XY@0.25")
    s = prep["sampled"][0]
    assert s.points[:, 2] == pytest.approx(0.25e-3)
    mid = np.argmin(np.hypot(s.points[:, 0], s.points[:, 1] - 15e-3))
    assert 15e3 < s.point_data["cmag"][mid] < 26e3
    meshes, _ = F.overlay_at(F.prepare_overlay(doc, None, "Vector_H", "Setup1 : LastAdaptive", 0, 1,
                                               plane="ZX@15"))
    assert len(meshes) and meshes[0][0].n_points > 0
    # without a position the XY plot lies on the board, just above the trace (it floated in the air above)
    s = F.prepare_overlay(doc, None, "Mag_E", "Setup1 : LastAdaptive", 0, 1, plane="XY")["sampled"][0]
    assert np.all((s.points[:, 2] > 0.508e-3) & (s.points[:, 2] < 0.6e-3))
    from hertzon.gui.reports import near_field_line
    nf = near_field_line(doc, "Setup1 : LastAdaptive", (-5e-3, 15e-3, 0.25e-3), (5e-3, 15e-3, 0.25e-3), 21)
    assert 15e3 < nf["ComplexMag_E"][10] < 26e3


@pytest.mark.parametrize("inset", ["0.9mm", "2.6mm"])
def test_patch_array_example_is_read_completely(inset):
    """The united copper of examples/PlanarPatchArray_10G.hzn is read with the area OCC gives it. With an inset of
    2.6 mm the test point lined up with the outline, OCC called it outside, and the whole copper was dropped."""
    import gmsh

    from hertzon.kernel import occ as K
    from hertzon.solver.planar import extract, face_polygon
    p = Project.load(EXAMPLES / "PlanarPatchArray_10G.hzn")
    d = p.design("Array1x4_MoM")
    d.variables["inset"] = inset
    K.ensure_gmsh("test_planar_array")
    ctx = K.build_design(d, d.evaluator(p))
    (dt,) = ctx.built["Copper"]
    assert face_polygon(dt[1], 1e-9).area == pytest.approx(gmsh.model.occ.getMass(*dt), rel=1e-6)
    m = extract(p, d, d.evaluator(p), 10e9)
    assert m.planes == [0] and len(m.ports) == 1 and m.metal[1].geom_type == "Polygon"


def test_outline_of_a_face_with_holes(monkeypatch):
    """The copper of a whole board: a plane with round and square holes, two that touch, and an island in a hole. The kernel is asked
    whether a point is inside only if the area does not agree, since that takes most of the time on a board."""
    import gmsh

    from hertzon.kernel import occ as K
    from hertzon.model.design import Command
    from hertzon.solver import planar as S
    p = Project()
    d = p.designs[0]
    d.add_object("CreateRectangle", "Plane", Position="0,0,0", Axis="Z", XSize="20mm", YSize="12mm")
    for i, (x, y, w) in enumerate(((2, 2, 3), (5, 5, 2), (12, 3, 5))):
        d.add_object("CreateRectangle", f"Hole{i}", Position=f"{x}mm,{y}mm,0", Axis="Z", XSize=f"{w}mm", YSize=f"{w}mm")
    d.add_object("CreateCircle", "Round", CenterPosition="4mm,9mm,0", Axis="Z", Radius="1.2mm")
    d.obj("Plane").history.append(Command.new("Rotate", Axis="Z", Angle="17deg"))
    for n in ("Hole0", "Hole1", "Hole2", "Round"):
        d.obj(n).history.append(Command.new("Rotate", Axis="Z", Angle="17deg"))
        d.obj(n).consumed_by = "Plane"
    d.obj("Plane").history.append(Command.new("Subtract", Tools="Hole0,Hole1,Hole2,Round", KeepOriginals="False"))
    d.add_object("CreateRectangle", "Island", Position="13mm,4mm,0", Axis="Z", XSize="2mm", YSize="2mm").history.append(
        Command.new("Rotate", Axis="Z", Angle="17deg"))
    K.ensure_gmsh("test_planar_outline")
    ctx = K.build_design(d, d.evaluator(p))
    asked = []
    inside = gmsh.model.isInside
    monkeypatch.setattr(gmsh.model, "isInside", lambda *a: asked.append(a) or inside(*a))
    fast = {n: [S.face_polygon(t, 1e-9) for _, t in ctx.built[n]] for n in ("Plane", "Island")}
    assert not asked
    assert sum(f.area for f in fast["Plane"]) == pytest.approx((20 * 12 - 9 - 4 - 25 - np.pi * 1.2 ** 2) * 1e-6, rel=1e-4)
    assert fast["Island"][0].area == pytest.approx(4e-6, rel=1e-5)
    monkeypatch.setattr(S, "_odd", lambda parts, lines: [True] * len(parts))          # an outline that is not read this way
    slow = {n: [S.face_polygon(t, 1e-9) for _, t in ctx.built[n]] for n in fast}
    assert asked and all(a.equals(b) for n in fast for a, b in zip(fast[n], slow[n]))


def test_kinds_a_planar_design_cannot_use():
    p, d = _microstrip()
    assert schema.planar_reason(d, "boundary", "Perfect E") == ""
    assert schema.planar_reason(d, "excitation", "Wave Port") == ""
    for family, kind in (("boundary", "Radiation"), ("boundary", "Lumped RLC"), ("excitation", "Floquet Port"),
                         ("mesh", "Length Based On Selection")):
        assert "Planar MoM" in schema.planar_reason(d, family, kind)
    assert "SweepType" not in [q.name for q in schema.sweep_props(d)]
    from hertzon.gui import fields as F
    assert F.quantity_reason(d, "Mag_E") and not F.quantity_reason(d, "Mag_Jsurf")
    d.setups[0].props["SaveFields"] = "True"
    assert not F.quantity_reason(d, "Mag_E")
    d.settings["SolutionType"] = "Modal"
    assert schema.planar_reason(d, "boundary", "Radiation") == "" and schema.sweep_props(d) is schema.SWEEP
    d.setups[0].props["SaveFields"] = "False"
    assert not F.quantity_reason(d, "Mag_E")


def test_validation_asks_for_no_radiation_boundary():
    from hertzon.model.design import InfiniteSphere
    from hertzon.model.validate import validate
    p, d = _microstrip()
    d.spheres.append(InfiniteSphere("Sphere1"))
    assert [c.level for c in validate(p, d) if c.category == "Radiation"] == ["ok"]


def test_one_sweep_is_solved_alone():
    from hertzon.solver.planar import planar_frequencies
    p, d = _microstrip()
    st = d.setups[0]
    other = Sweep("Other")
    other.props.update(Distribution="Linear Count", Start="1GHz", Stop="2GHz", Count="3", Enabled="False")
    st.sweeps.append(other)
    ev = d.evaluator(p)
    assert [n for n, _ in planar_frequencies(st, ev)[1]] == ["Sweep"]
    assert [n for n, _ in planar_frequencies(st, ev, "Other")[1]] == ["Other"]
    assert planar_frequencies(st, ev, "LastAdaptive")[1] == []


def test_pattern_scale_leaves_out_directions_without_field():
    """Below the infinite ground plane the pattern is -300 dB; the automatic scale shows the pattern above it."""
    from matplotlib.figure import Figure

    from hertzon.gui.reports import hide_no_field
    ax = Figure().add_subplot(111, projection="polar")
    th = np.radians(np.arange(-180, 181))
    y = np.where(np.abs(th) < np.pi / 2, 13.0 - 30 * np.sin(th) ** 2, -300.0)
    ax.plot(th, y)
    hide_no_field(ax, [y])
    assert ax.get_ylim() == (-20.0, 20.0)
    ax = Figure().add_subplot(111)
    ax.plot(th, y + 0 * th)
    before = ax.get_ylim()
    hide_no_field(ax, [np.maximum(y, -80.0)])       # a normal pattern keeps its scale
    assert ax.get_ylim() == before


def test_menus_of_a_planar_design():
    """Results offers the S-parameter report of a planar design; what it cannot show is greyed out with a reason."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMenu
    from hertzon.gui.main_window import MainWindow
    from hertzon.model.design import InfiniteSphere
    app = QApplication.instance() or QApplication([])  # noqa: F841
    p, d = _microstrip()
    win = MainWindow()
    try:
        win.set_project(p)

        def entries(fill):
            m = QMenu()
            fill(m)
            return {a.text(): (a.isEnabled(), a.toolTip()) for a in m.actions()}
        rep = entries(win._fill_report_menu)
        assert rep["Create MoM Solution Data Report"][0]
        assert not rep["Create Far Fields Report"][0] and "far field setup" in rep["Create Far Fields Report"][1]
        assert not rep["Create Near Fields Report"][0] and "E and H fields" in rep["Create Near Fields Report"][1]
        assert not rep["Create Fields Report"][0]
        d.spheres.append(InfiniteSphere("Sphere1"))
        d.setups[0].props["SaveFields"] = "True"
        rep = entries(win._fill_report_menu)
        assert rep["Create Far Fields Report"][0] and rep["Create Antenna Parameters Report"][0]
        assert rep["Create Near Fields Report"][0]
        win._sync_static_ui()
        assert not any(i.isEnabled() for i, _ in win._no_planar) and not win._planar_ribbon[0].isHidden()
        d.settings["SolutionType"] = "Modal"
        rep = entries(win._fill_report_menu)
        assert "Create Modal Solution Data Report" in rep and "Create MoM Solution Data Report" not in rep
        win._sync_static_ui()
        assert all(i.isEnabled() for i, _ in win._no_planar) and win._planar_ribbon[0].isHidden()
    finally:
        win.doc.dirty = False
        win.close()


def test_wizard_patch_optimization_with_planar_solves(tmp_path):
    """The wizard patch as a Planar MoM design (create_structure solver 'MoM'): its PatchOpt (Derivative Trust Region)
    runs with a model sampled from planar solves (no derivative tuning model on a mesh) and improves the match."""
    from hertzon.model.antennas import PatchSpec, patch_project
    from hertzon.model.planar_stage import apply_solver
    from hertzon.solver.optimize import Optimizer
    p = patch_project(PatchSpec(f0=2.45))
    d = p.designs[0]
    assert apply_solver(d, "MoM") == [] and schema.is_planar(d)
    d.optimizations[0].props.update(MaxRounds="3", ParallelEvaluations="4")
    path = tmp_path / "patch.hzn"
    p.save(path)
    out = tmp_path / "opt"
    out.mkdir()
    assert Optimizer(str(path), d.name, "PatchOpt", out).run()
    summary = json.loads((out / "summary.json").read_text())
    hist = json.loads((out / "history.json").read_text())["evaluations"]
    assert "failed" not in summary["reason"] and summary["evaluations"] > 1
    assert any(r["phase"] == "model samples" for r in hist)
    assert summary["best"]["cost"] < 0.5 * hist[0]["cost"]


def test_planar_stage_needs_a_planar_copy_with_the_variables(tmp_path):
    from hertzon.model.antennas import PatchSpec, patch_project
    from hertzon.model.planar_stage import apply_solver
    from hertzon.solver.optimize import Optimizer
    p = patch_project(PatchSpec(f0=2.45))
    d = p.designs[0]
    extra = apply_solver(d, "MoM then FEM")
    assert [x.name for x in extra] == [d.name + "_MoM"] and schema.is_planar(extra[0])
    assert not schema.is_planar(d) and d.optimizations[0].props["PlanarStage"] == d.name + "_MoM"
    assert "PlanarStage" not in extra[0].optimizations[0].props
    assert extra[0].setups[0].props["Frequency"] == "2.45GHz" and "MaximumPasses" not in extra[0].setups[0].props
    d.optimizations[0].props["PlanarStage"] = "Nothing"
    p.save(tmp_path / "a.hzn")
    with pytest.raises(ValueError, match="no design named 'Nothing'"):
        Optimizer(str(tmp_path / "a.hzn"), d.name, "PatchOpt", tmp_path / "o")._planar_stage()


@pytest.mark.parametrize("key", [s.key for s in CATALOG
                                 if s.status == "available" and not s.designer])
def test_wizard_offers_mom_where_the_solver_reads_the_design(key):
    """The solver choice of the wizard is a list: it must agree with what the planar solver reads, else a structure is
    refused although it can be computed (the inverted-F antenna was), or offered although it cannot."""
    from hertzon.model import structures as ST
    from hertzon.model.design import Project
    from hertzon.model.planar_stage import NOT_PLANAR, PLANAR_STRUCTURES, planar_copy, why_fem_only
    from hertzon.solver import planar
    p = Project("t")
    r = ST.create_structure(key, project=p)
    p.materials += r.materials
    main = next(d for d in r.designs if d.name == r.main)
    circuit = getattr(main, "kind", "3d") == "circuit"
    d = planar_copy(r.designs[-1] if circuit else main)
    p.designs.append(d)
    ev = d.evaluator(p)
    try:
        planar.extract(p, d, ev, ev.freq(d.setups[0].props["Frequency"]), finite=True)
        read = True
    except planar.PlanarError:
        read = False
    assert read == (key not in NOT_PLANAR)
    assert (key in PLANAR_STRUCTURES) == (read and not circuit)
    assert bool(why_fem_only(key)) == (key not in PLANAR_STRUCTURES)
