"""Circuit designs: schematic connectivity, the linear network solver and the schematic editor."""
import os

import numpy as np
import pytest

from hertzon.model import circuit as CK
from hertzon.model.circuit import Component as C, Wire as W
from hertzon.model.design import Design, Project, circuit_setup, project_from_dict
from hertzon.solver.circuit import CircuitError, analyze, run_setup
from hertzon.solver.results import ResultStore, results_dir


def P(name, x, y, **props):
    """A power port whose pin is at (x, y)."""
    return C(name, "PORT", x, y + 40, 0, {"Z0": "50ohm", **props})


def _circuit(*comps, wires=()):
    p = Project()
    d = Design(name="C", kind="circuit")
    d.components, d.wires = list(comps), list(wires)
    p.designs.append(d)
    return p, d


def test_pins_rotate_and_nets_join_wires_and_t_junctions():
    r = C("R1", "R", 50, 30, 90)
    assert CK.pins(r) == [(50, 0), (50, 60)]
    comps = [P("P1", 20, 0), r, C("G", "GND", 50, 70), P("P2", 80, 0)]
    ids, n = CK.nets(comps, [W([[20, 0], [80, 0]])])
    assert ids[(20, 0)] == ids[(50, 0)] == ids[(80, 0)] != 0          # (50, 0) lies on the wire: T junction
    assert ids[(50, 60)] == 0 and n == 1
    assert CK.nport_pins(3) == [(-60, -10), (60, 0), (-60, 10)]


def test_circuit_round_trip():
    p, _ = _circuit(C("R1", "R", 10, 20, 90, {"R": "75ohm"}), wires=[W([[0, 0], [10, 0]])])
    q = project_from_dict(p.to_dict())
    dd = q.designs[-1]
    assert dd.kind == "circuit" and dd.components[0].props["R"] == "75ohm" and dd.components[0].rot == 90
    assert dd.wires[0].points == [[0, 0], [10, 0]]


def test_series_resistor_and_quarter_wave_line():
    p, d = _circuit(P("Port1", 20, 0), C("R1", "R", 50, 0, 0, {"R": "50ohm"}), P("Port2", 80, 0))
    r = analyze(p, d, np.array([1e9]))
    assert r.ports == ["Port1", "Port2"]
    assert np.allclose(r.S[0], [[1 / 3, 2 / 3], [2 / 3, 1 / 3]])
    d.components = [P("Port1", 20, 0), C("TL1", "TLIN", 60, 0, 0, {"Z0": "50ohm", "E": "90deg", "F": "1GHz"}),
                    P("Port2", 100, 0)]
    r = analyze(p, d, np.array([1e9, 2e9]))
    assert np.allclose(r.S[:, 1, 0], [-1j, -1], atol=1e-6) and np.allclose(abs(r.S[:, 0, 0]), 0, atol=1e-6)


def test_shunt_capacitor_against_the_formula():
    p, d = _circuit(P("Port1", 20, 0), C("C1", "C", 50, 30, 90, {"C": "1pF"}), C("G", "GND", 50, 70),
                    C("R1", "R", 110, 0, 0, {"R": "1e-9ohm"}), P("Port2", 140, 0),
                    wires=[W([[20, 0], [80, 0]])])
    r = analyze(p, d, np.array([1e9]))
    yc = 1j * 2 * np.pi * 1e9 * 1e-12
    assert abs(r.S[0, 1, 0] - 2 / (2 + 50 * yc)) < 1e-6


def test_errors_are_explained():
    p, d = _circuit(C("R1", "R", 0, 0))
    with pytest.raises(CircuitError, match="no port"):
        analyze(p, d, np.array([1e9]))
    d.components = [P("Port1", 20, 0), C("G", "GND", 20, 10)]
    with pytest.raises(CircuitError, match="ground"):
        analyze(p, d, np.array([1e9]))


def test_3d_design_block_reads_its_solved_s_parameters(tmp_path):
    p = Project()
    p.path = str(tmp_path / "p.hzn")
    em = p.designs[0]
    em.name = "Filter"
    fr = np.linspace(1e9, 3e9, 5)
    S = np.zeros((5, 2, 2), complex)
    S[:, 0, 0], S[:, 1, 0], S[:, 0, 1], S[:, 1, 1] = 0.2, 0.9j, 0.9j, 0.3
    results_dir(p.path, "Filter", "Setup1").mkdir(parents=True)
    st = ResultStore(results_dir(p.path, "Filter", "Setup1"))
    ports = [{"name": "In", "number": 1, "kind": "Lumped Port", "modes": 1},
             {"name": "Out", "number": 2, "kind": "Lumped Port", "modes": 1}]
    st.save_sparams("Sweep", fr, S, 50.0, ports)
    st.write_json("ports.json", ports)
    em.setups.append(circuit_setup())          # any setup with the same name holds the results
    d = Design(name="Match", kind="circuit")
    d.setups.append(circuit_setup())
    d.setups[0].sweeps[0].props.update({"Start": "1GHz", "Stop": "3GHz", "Count": "3"})
    blk = C("EM1", "EM", 0, 0, 0, {"Design": "Filter", "Solution": "Setup1 : Sweep", "Ports": "2"})
    a, b = CK.pins(blk)
    d.components = [blk, P("Port1", a[0], a[1]), P("Port2", b[0], b[1])]
    p.designs.append(d)
    out, warns = run_setup(p, d, d.setups[0])
    got = ResultStore(out).sparams("Sweep")
    assert np.allclose(got["S"], S[[0, 2, 4]]) and not warns
    assert ResultStore(out).read_json("status.json", {})["state"] == "done"


def test_editor_places_parts_and_drops_a_3d_design(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui import circuit_editor
    from hertzon.gui.circuit_editor import CircuitEditor, ComponentItem
    shown = []
    monkeypatch.setattr(circuit_editor.QMessageBox, "information", lambda *a: shown.append(a[2]))
    from hertzon.gui.doc import Document
    from hertzon.gui.trees import MIME_DESIGN, ProjectTree
    p = Project()
    p.designs[0].name = "Antenna"
    p.designs.append(Design(name="Net", kind="circuit"))
    doc = Document(p)
    doc.set_design("Net")
    ed = CircuitEditor(doc)
    ed.place("R", 0, 0)
    ed.place("PORT", -60, 0)
    assert [c.name for c in doc.design.components] == ["R1", "Port1"] and doc.dirty
    ed.add_em_block("Antenna", 200, 0)            # no ports in the 3D design: nothing placed
    assert len(doc.design.components) == 2 and "no ports" in shown[0]
    ed.rebuild()
    assert sum(isinstance(i, ComponentItem) for i in ed.scene.items()) == 2
    doc.undo()
    assert [c.name for c in doc.design.components] == ["R1"]
    tree = ProjectTree(doc)
    root = tree.topLevelItem(0)
    items = [root.child(i) for i in range(root.childCount())]
    ant = next(i for i in items if i.text(0).startswith("Antenna"))
    md = tree.mimeData([ant])
    assert bytes(md.data(MIME_DESIGN)).decode() == "Antenna"


def _two_port(*parts, wires=()):
    """Port1 pin at (0, 0), Port2 pin at (200, 0), the parts between."""
    return _circuit(P("Port1", 0, 0), P("Port2", 200, 0), *parts, wires=list(wires))


def test_microstrip_model_against_published_values():
    from hertzon.solver import tlines as TL
    z0, ee = TL.microstrip_static(1.56e-3, 0.508e-3, 0.0, 2.2)     # 50 ohm on 20 mil, er 2.2
    assert abs(z0 - 50) < 1.0 and abs(ee - 1.87) < 0.03
    z0, ee = TL.microstrip_static(3.0e-3, 1.6e-3, 0.0, 4.4)        # 50 ohm on 1.6 mm FR4
    assert abs(z0 - 50) < 1.5 and abs(ee - 3.32) < 0.05
    assert TL.microstrip_eeff(20e9, 1.1e-3, 0.508e-3, 3.66, 2.8) > 2.8        # dispersion raises eeff
    z0, g = TL.coax(1e9, 0.91e-3, 2.98e-3, 2.1, 0, 0)
    assert abs(z0 - 49.1) < 0.5 and g.real == 0
    (z0e, _), (z0o, _) = TL.coupled_microstrip(1e9, 1e-3, 0.3e-3, 0.508e-3, 0, 3.66, 0, 0)
    assert z0e > 55 > 45 > z0o


def test_matched_microstrip_and_quarter_wave_open_stub():
    sub = C("Sub1", "SUBST", 0, -200, 0, {"Er": "2.2", "H": "0.508mm", "T": "0", "TanD": "0", "Cond": "0"})
    p, d = _two_port(sub, C("MS1", "MLIN", 100, 0, 0, {"Subst": "Sub1", "W": "1.56mm", "L": "20mm"}),
                     wires=[W([[0, 0], [60, 0]]), W([[140, 0], [200, 0]])])
    r = analyze(p, d, np.array([1e9, 5e9]))
    assert np.all(abs(r.S[:, 0, 0]) < 0.02) and np.allclose(abs(r.S[:, 1, 0]), 1, atol=1e-3)
    # an open quarter-wave stub shorts the line at its design frequency
    p, d = _two_port(C("TS1", "TLOC", 100, 40, 0, {"Z0": "50ohm", "E": "90deg", "F": "2GHz"}),
                     C("R1", "R", 170, 0, 0, {"R": "1e-9ohm"}), wires=[W([[0, 0], [140, 0]])])
    r = analyze(p, d, np.array([1e9, 2e9]))
    assert abs(r.S[1, 1, 0]) < 1e-4 and abs(r.S[0, 1, 0]) > 0.7


def test_net_labels_attenuator_and_mirror():
    p, d = _two_port(C("A1", "ATTEN", 100, 0, 0, {"Loss": "6dB", "Z0": "50ohm"}),
                     C("N1", "LABEL", 0, 0, 0, {"Net": "a"}), C("N2", "LABEL", 70, 0, 0, {"Net": "a"}),
                     wires=[W([[130, 0], [200, 0]])])
    r = analyze(p, d, np.array([1e9]))
    assert abs(20 * np.log10(abs(r.S[0, 1, 0])) + 6) < 1e-6 and abs(r.S[0, 0, 0]) < 1e-9
    m = C("M", "MCLIN", 0, 0, 0, {}, True)
    assert CK.pins(m) == [(-40, 10), (40, 10), (-40, -10), (40, -10)]
    assert CK.port_order([P("B", 0, 0, Num="1"), P("A", 0, 0, Num="2")])[0].name == "B"


def test_coupled_lines_far_apart_do_not_couple():
    sub = C("Sub1", "SUBST", 0, -300, 0, {"Er": "3.66", "H": "0.508mm", "T": "0", "TanD": "0", "Cond": "0"})
    cl = C("CL", "MCLIN", 100, 0, 0, {"Subst": "Sub1", "W": "1.1mm", "S": "10mm", "L": "15mm"})
    a1, a2, b1, b2 = CK.pins(cl)
    p, d = _circuit(sub, cl, P("Port1", *a1), P("Port2", *a2), P("Port3", *b1), P("Port4", *b2))
    r = analyze(p, d, np.array([3e9]))
    assert abs(r.S[0, 2, 0]) < 0.02 and abs(r.S[0, 1, 0]) > 0.95


def test_part_icons_and_library():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.circuit_editor import CircuitEditor, component_icon
    from hertzon.gui.doc import Document
    for t in CK.TYPES:
        assert not component_icon(t).isNull()
    p = Project()
    p.designs.append(Design(name="Net", kind="circuit"))
    doc = Document(p)
    doc.set_design("Net")
    ed = CircuitEditor(doc)
    cats = [ed.library.tree.topLevelItem(i).text(0) for i in range(ed.library.tree.topLevelItemCount())]
    assert cats == ["Basic", "Lumped Elements", "Transmission Lines", "Photonics", "Data", "Nonlinear", "3D Designs"]
    ed.library.search.setText("microstrip")
    assert ed.library.tree.topLevelItemCount() == 1
    ed.place("MLIN", 0, 0)                     # the first line brings a substrate
    assert sorted(c.type for c in doc.design.components) == ["MLIN", "SUBST"]
    ed.set_mode("place", "PORT")
    ed.rotate_selected()
    assert ed._ghost.comp.rot == 90


def test_wires_follow_a_moved_part():
    r = C("R1", "R", 100, 0)                                   # pins (70, 0) and (130, 0)
    ws = [W([[0, 0], [70, 0]]), W([[130, 0], [200, 0]])]
    new = CK.drag_wires([r], ws, {"R1": (0, 40)})
    assert [w.points for w in new] == [[[0, 0], [70, 0], [70, 40]], [[130, 40], [130, 0], [200, 0]]]
    assert [w.points for w in CK.drag_wires([r], ws, {"R1": (30, 0)})] == [[[0, 0], [100, 0]], [[160, 0], [200, 0]]]
    # a wire between two moved parts moves along; a pin in the middle of a wire gets a new wire
    p = C("P1", "PORT", 0, 40)
    assert CK.drag_wires([r, p], ws, {"R1": (0, 20), "P1": (0, 20)})[0].points == [[0, 20], [70, 20]]
    g = C("G1", "GND", 100, 10)                                # pin (100, 0) on the segment of a long wire
    new = CK.drag_wires([g], [W([[0, 0], [300, 0]])], {"G1": (0, 40)})
    assert new[1].points == [[100, 0], [100, 40]]
    ids, _ = CK.nets([C("G1", "GND", 100, 50)], new)
    assert ids[(100, 40)] == ids[(0, 0)] == 0


def test_escape_and_delete_in_the_schematic(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.main_window import MainWindow
    w = MainWindow()
    d = Design(name="Net", kind="circuit")
    d.setups.append(circuit_setup())
    w.doc.project.designs.append(d)
    w.doc.set_design("Net")
    ed = w.circuit
    ed.place("R", 0, 0)
    ed.place("PORT", -60, 40)
    w.doc.design.wires.append(W([[-60, 0], [-30, 0]]))
    ed.rebuild()
    ed.set_mode("place", "C")
    w.a_escape.trigger()
    assert ed.mode == "select" and ed._ghost is None
    ed.set_mode("wire")
    w.a_escape.trigger()
    assert ed.mode == "select"
    # dragging the resistor keeps the wire on its pin
    it = next(i for i in ed.scene.items() if getattr(i, "comp", None) is not None and i.comp.name == "R1")
    it.setSelected(True)
    it.setPos(0, 40)
    ed.items_moved()
    assert w.doc.design.wires[0].points == [[-60, 0], [-30, 0], [-30, 40]]
    it = next(i for i in ed.scene.items() if getattr(i, "comp", None) is not None and i.comp.name == "R1")
    it.setSelected(True)
    w.a_copy.trigger()                          # Ctrl+C / Ctrl+V of the Edit menu work in the schematic
    w.a_paste.trigger()
    assert [c.name for c in w.doc.design.components] == ["R1", "Port1", "R2"]
    w.doc.undo()
    it = next(i for i in ed.scene.items() if getattr(i, "comp", None) is not None and i.comp.name == "R1")
    it.setSelected(True)
    w.a_delete.trigger()
    assert [c.name for c in w.doc.design.components] == ["Port1"]
    w.doc.dirty = False
    w.maybe_save = lambda *a: True
    w.close()


def test_microstrip_tee():
    from hertzon.solver import tlines as TL
    args = (1.1e-3, 1.1e-3, 1.1e-3, 0.508e-3, 35e-6, 3.66, 0.0037, 5.8e7)
    for f, phase in ((1e8, 0.5), (10e9, 25)):
        y = TL.tee_y(f, *args)
        s = (np.eye(3) - 50 * y) @ np.linalg.inv(np.eye(3) + 50 * y)
        assert np.allclose(y, y.T)
        assert np.allclose(abs(s[0]), [1 / 3, 2 / 3, 2 / 3], atol=0.01)          # nearly an ideal junction
        assert abs(np.angle(s[0, 1], deg=True)) < phase                          # the arms are short
    # in a circuit: three pins, the stub resonance moves up against an ideal node (the junction is shorter)
    sub = C("Sub1", "SUBST", 0, 200, props=dict(CK.TYPES["SUBST"].props))
    line = lambda n, x, y, t="MLIN", **q: C(n, t, x, y, 0, {"Subst": "Sub1", **q})  # noqa: E731
    p, d = _circuit(P("Port1", 0, 0), sub, line("MS1", 40, 0, W="1.1mm", L="9.45mm"),
                    C("MT1", "MTEE", 110, 0, 0, {"Subst": "Sub1", "W1": "1.1mm", "W2": "1.1mm", "W3": "1.1mm"}),
                    line("MSO1", 110, 70, "MLOC", W="1.1mm", L="8.45mm"), line("MS2", 180, 0, W="1.1mm", L="9.45mm"),
                    P("Port2", 220, 0))
    f = np.linspace(4.8e9, 5.6e9, 81)
    s21 = abs(analyze(p, d, f).S[:, 1, 0])
    assert 5.18e9 < f[np.argmin(s21)] < 5.28e9                                   # full wave: 5.25 GHz


def test_properties_panel_line_calculator_and_tooltip(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.circuit_editor import CircuitEditor, ComponentDialog, ComponentItem
    from hertzon.gui.doc import Document
    from hertzon.gui.panels import PropertiesPanel
    p = Project()
    d = Design(name="Net", kind="circuit")
    d.setups.append(circuit_setup())
    p.designs.append(d)
    doc = Document(p)
    doc.set_design("Net")
    ed = CircuitEditor(doc)
    panel = PropertiesPanel(doc)
    ed.componentsSelected.connect(lambda names: panel.show_component(names[0]) if names else panel.clear())
    ed.place("MLIN", 0, 0)
    line = next(c for c in d.components if c.type == "MLIN")
    it = next(i for i in ed.scene.items() if isinstance(i, ComponentItem) and i.comp is line)
    assert "Z0 = 49.26" in it.toolTip()                       # 1.1 mm on the default substrate at 5.5 GHz
    it.setSelected(True)
    assert panel.target == ("component", "MS1")
    grid = panel.tabs.widget(0)
    grid.changed.emit("W", "1.5mm")
    assert line.props["W"] == "1.5mm" and doc.dirty
    grid.changed.emit("Name", "Feed")
    assert line.name == "Feed" and panel.target == ("component", "Feed")
    dlg = ComponentDialog(doc, line)
    dlg.calc_z0.setText("35ohm")
    dlg._synthesize()
    _, vals = dlg.values()
    assert vals["W"] == "1.856mm" and "Z0 = 35.0" in dlg.info.text() and "E = 90.0" in dlg.info.text()


def test_properties_panel_of_a_part_from_an_older_project():
    """A property that the saved part does not have shows its default, not an error."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.doc import Document
    from hertzon.gui.panels import PropertiesPanel
    old = {k: v for k, v in CK.TYPES["SUBST"].props.items() if k != "Roughness"}
    p = Project()
    d = Design(name="Net", kind="circuit", components=[C("Sub1", "SUBST", 0, 0, 0, old)])
    p.designs.append(d)
    doc = Document(p)
    doc.set_design("Net")
    panel = PropertiesPanel(doc)
    panel.show_component("Sub1")
    grid = panel.tabs.widget(0)
    row = next(r for r in range(grid.table.rowCount()) if grid.table.item(r, 0).text() == "Roughness")
    assert grid.table.item(row, 2).text() == "0mm"
    assert "Roughness" not in d.components[0].props and not doc.dirty
    grid.changed.emit("Roughness", "1.8um")
    assert d.components[0].props["Roughness"] == "1.8um"


def test_automatic_junctions():
    s = {"Subst": "Sub1", "W": "1.1mm", "L": "5mm"}
    line = lambda n, x, y, rot=0, t="MLIN", **q: C(n, t, x, y, rot, {**s, **q})  # noqa: E731
    found = lambda *cs: [(j.type, j.props) for j in CK.find_junctions(list(cs), [])]  # noqa: E731
    assert found(line("A", 40, 0), line("B", 120, 0, W="2mm"), line("S", 80, 40, t="MLOC")) == \
        [("MTEE", {"Subst": "Sub1", "W1": "1.1mm", "W2": "2mm", "W3": "1.1mm"})]
    assert found(line("A", 40, 0), line("B", 80, 40, 90))[0][0] == "MCORN"
    assert found(line("A", 40, 0), line("B", 120, 0, W="2mm"))[0][0] == "MSTEP"
    assert found(line("A", 40, 0), line("B", 120, 0)) == []                       # same width in line: nothing
    assert found(line("A", 40, 0), line("B", 120, 0), line("S", 80, 40, t="MLOC"),
                 line("T", 80, -40, 180, t="MLOC"))[0][0] == "MCROSS"
    assert found(line("A", 40, 0), C("R1", "R", 110, 0)) == []                    # another part: no model
    # the tee's pins point along its lines whatever the drawing
    j = CK.find_junctions([line("A", 40, 0), line("B", 120, 0), line("S", 80, -40, 180, t="MLOC")], [])[0]
    cc = j.component()
    assert sorted(CK.pins(cc)) == sorted([(50, 0), (110, 0), (80, -30)])
    # in the analysis: the automatic tee is the same as the explicit one, and switching it off differs
    sub = C("Sub1", "SUBST", 0, 200, props=dict(CK.TYPES["SUBST"].props))
    p, d = _circuit(P("Port1", 0, 0), sub, line("MS1", 40, 0, L="9.45mm"), line("MSO1", 80, 40, t="MLOC", L="8.45mm"),
                    line("MS2", 120, 0, L="9.45mm"), P("Port2", 160, 0))
    f = np.array([4e9, 5.23e9, 6e9])
    auto = analyze(p, d, f).S
    d.settings[CK.AUTO] = "False"
    off = analyze(p, d, f).S
    assert abs(auto[1, 1, 0]) < 0.03 < abs(off[1, 1, 0])                         # the notch moves with the tee


def test_shorted_ends_include_the_via_inductance():
    import numpy as np
    from hertzon.solver import tlines as TL
    lv = TL.via_inductance(1.1e-3, 0.508e-3)
    assert 0.1e-9 < lv < 0.2e-9
    z0, g = TL.microstrip(5e9, 1.1e-3, 0.508e-3, 35e-6, 3.66, 0.0037, 5.8e7)
    ideal = TL.stub_y(z0, g * 5e-3, False)
    with_via = TL.shorted_line_y(z0, g * 5e-3, 1j * 2 * np.pi * 5e9 * lv)
    assert abs(with_via) < abs(ideal)                    # the via makes the shorted stub electrically longer
    assert TL.shorted_line_y(z0, g * 5e-3, 0) == pytest.approx(ideal)


def test_via_array_inductance():
    from hertzon.solver import tlines as TL
    l1, r1 = TL.via_array(0.4e-3, 0.508e-3, f=5e9)
    assert 0.1e-9 < l1 < 0.2e-9 and r1 > 0
    l2, _ = TL.via_array(0.4e-3, 0.508e-3, 2, 0.7e-3)
    l2far, _ = TL.via_array(0.4e-3, 0.508e-3, 2, 50e-3)
    assert l1 / 2 < l2 < l1                              # coupled vias in parallel: less than one, more than half
    assert l2far == pytest.approx(l1 / 2, rel=0.05)
    assert TL.via_array(0.4e-3, 1.6e-3)[0] > 2 * l1      # a thicker board: more inductance


def test_copy_paste_parts_renames_renumbers_and_keeps_the_substrate():
    sub = C("Sub1", "SUBST", 0, -120)
    tl = C("MS1", "MLIN", 0, 0, 0, {"Subst": "Sub1", "W": "w1", "L": "10mm"})
    port = P("Port1", -60, 0, Num="1")
    a, b = CK.pins(port)[0], CK.pins(tl)[0]
    wire = W([list(a), [a[0], b[1]], list(b)])
    other = W([[500, 500], [600, 500]])
    comps, wires = [sub, tl, port], [wire, other]
    data = CK.copy_parts(comps, wires, ["MS1", "Port1"])
    assert [c["name"] for c in data["components"]] == ["MS1", "Port1"]
    assert len(data["wires"]) == 1 and [s["name"] for s in data["substrates"]] == ["Sub1"]
    new, nw = CK.paste_parts(comps, data, 40, 40)
    t2, p2 = new
    assert (t2.name, t2.x, t2.y, t2.props["Subst"], t2.props["W"]) == ("MS2", 40, 40, "Sub1", "w1")
    assert (p2.name, p2.props["Num"]) == ("Port2", "2")
    assert nw[0].points[0] == [a[0] + 40, a[1] + 40] and tl.x == 0          # the originals stay
    # into an empty circuit: the substrate comes along, names stay
    new, _ = CK.paste_parts([], data, 0, 0)
    assert [c.name for c in new] == ["MS1", "Port1", "Sub1"] and new[1].props["Num"] == "1"
    # a copied substrate is renamed and its copied lines follow it
    data = CK.copy_parts(comps, wires, ["Sub1", "MS1"])
    new, _ = CK.paste_parts(comps, data, 0, 200)
    assert [(c.name, c.props.get("Subst")) for c in new] == [("Sub2", None), ("MS2", "Sub2")]


def test_editor_copy_and_paste_with_the_clipboard():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.circuit_editor import CircuitEditor, ComponentItem
    from hertzon.gui.doc import Document
    p = Project()
    p.designs.append(Design(name="Net", kind="circuit"))
    doc = Document(p)
    doc.set_design("Net")
    ed = CircuitEditor(doc)
    ed.place("R", 0, 0, {"R": "47ohm"})
    ed.place("C", 200, 0)
    assert not ed.copy_selected()                       # nothing selected
    for it in ed.scene.items():
        if isinstance(it, ComponentItem) and it.comp.name == "R1":
            it.setSelected(True)
    assert ed.copy_selected() and ed.can_paste()
    assert ed.paste() and ed.paste()
    names = [(c.name, c.props.get("R"), c.x, c.y) for c in doc.design.components]
    assert names[2][:2] == ("R2", "47ohm") and names[3][:2] == ("R3", "47ohm")
    assert len({(n[2], n[3]) for n in names}) == 4      # no copy lies on another part
    assert [it.comp.name for it in ed.selected_components()] == ["R3"]
    doc.undo()
    assert [c.name for c in doc.design.components] == ["R1", "C1", "R2"]


# ---- model of a block: full-wave data or circuit model --------------------------------------------------------
def _em_project(tmp_path, f_stop=3e9, port_names=("In", "Out")):
    """A project with a solved 3D design 'Filter' (data 1 GHz to f_stop: a line of 90 degrees at 2 GHz, as the circuit
    'Line' gives it) and an empty circuit 'Top'."""
    p = Project()
    p.path = str(tmp_path / "p.hzn")
    em = p.designs[0]
    em.name = "Filter"
    fr = np.linspace(1e9, f_stop, 5)
    S = np.zeros((5, 2, 2), complex)
    S[:, 1, 0] = S[:, 0, 1] = np.exp(-1j * np.pi / 2 * fr / 2e9)
    results_dir(p.path, "Filter", "Setup1").mkdir(parents=True)
    st = ResultStore(results_dir(p.path, "Filter", "Setup1"))
    ports = [{"name": n, "number": i + 1, "kind": "Lumped Port", "modes": 1} for i, n in enumerate(port_names)]
    st.save_sparams("Sweep", fr, S, 50.0, ports)
    st.write_json("ports.json", ports)
    em.setups.append(circuit_setup())
    line = Design(name="Line", kind="circuit")
    line.components = [P("P1", 20, 0, Num="1"), C("TL1", "TLIN", 60, 0, 0, {"Z0": "50ohm", "E": "90deg", "F": "2GHz"}),
                       P("P2", 100, 0, Num="2")]
    top = Design(name="Top", kind="circuit")
    blk = C("EM1", "EM", 0, 0, 0, {"Design": "Filter", "Solution": "Setup1 : Sweep", "Ports": "2",
                                   "PortNames": ",".join(port_names)})
    a, b = CK.pins(blk)
    top.components = [blk, P("Port1", a[0], a[1]), P("Port2", b[0], b[1])]
    p.designs += [line, top]
    return p, top, blk


def test_block_uses_its_circuit_model_when_chosen(tmp_path):
    p, top, blk = _em_project(tmp_path)
    blk.props.update({CK.MODEL: CK.MODEL_CIRCUIT, CK.CIRCUIT_MODEL: "Line"})
    fr = np.array([0.5e9, 2e9, 6e9])                # beyond the data: no matter, the data are not used
    r = analyze(p, top, fr)
    ref = analyze(p, p.design("Line"), fr)
    assert np.allclose(r.S, ref.S, atol=1e-9) and not r.warnings
    blk.props[CK.CIRCUIT_MODEL] = ""
    with pytest.raises(CircuitError, match="no circuit model chosen"):
        analyze(p, top, fr)


def test_data_inside_their_range_are_used_as_before(tmp_path):
    p, top, blk = _em_project(tmp_path)
    blk.props[CK.CIRCUIT_MODEL] = "Line"
    r = analyze(p, top, np.array([1e9, 2e9, 3e9]))
    assert np.allclose(r.S[:, 1, 0], np.exp(-1j * np.pi / 2 * np.array([0.5, 1, 1.5])), atol=1e-9)
    assert not r.warnings


def test_beyond_the_data_the_block_switches_to_its_circuit_model_or_stops(tmp_path):
    p, top, blk = _em_project(tmp_path)
    blk.props[CK.CIRCUIT_MODEL] = "Line"
    fr = np.array([1e9, 2e9, 4e9])
    r = analyze(p, top, fr)
    assert np.allclose(r.S, analyze(p, p.design("Line"), fr).S, atol=1e-9)
    assert len(r.warnings) == 1 and "1 to 4 GHz" in r.warnings[0] and "cover 1 to 3 GHz" in r.warnings[0] \
        and "circuit model 'Line'" in r.warnings[0]
    blk.props[CK.CIRCUIT_MODEL] = ""                 # no circuit model: never extrapolated
    with pytest.raises(CircuitError, match="no circuit model to switch to"):
        analyze(p, top, fr)
    with pytest.raises(CircuitError, match="needs 0.5 to 2 GHz"):     # below the data as well
        analyze(p, top, np.array([0.5e9, 2e9]))


def test_a_generated_layout_takes_its_circuit_as_the_circuit_model(tmp_path):
    from hertzon.model.circuit_layout import LINK
    from hertzon.solver.circuit import circuit_model_name
    p, top, blk = _em_project(tmp_path)
    assert circuit_model_name(p, blk) == ""
    p.design("Filter").settings[LINK] = "Line"
    assert circuit_model_name(p, blk) == "Line"
    r = analyze(p, top, np.array([2e9, 5e9]))
    assert "circuit model 'Line'" in r.warnings[0]
    blk.props[CK.CIRCUIT_MODEL] = ""                 # chosen "none" wins over the link
    assert circuit_model_name(p, blk) == ""


def test_circuit_model_ports_match_by_name_else_by_number(tmp_path):
    p, top, blk = _em_project(tmp_path, port_names=("P2", "P1"))
    line = p.design("Line")
    line.components[1] = C("R1", "R", 60, 0, 0, {"R": "50ohm"})
    line.components.append(C("R2", "R", 20, 30, 90, {"R": "50ohm"}))      # shunt R at P1 only: asymmetric
    line.components.append(C("G", "GND", 20, 70))
    blk.props.update({CK.MODEL: CK.MODEL_CIRCUIT, CK.CIRCUIT_MODEL: "Line"})
    ref = analyze(p, line, np.array([1e9])).S[0]
    got = analyze(p, top, np.array([1e9])).S[0]
    assert np.allclose(got, ref[::-1, ::-1])          # block pin 1 is the circuit's P2
    blk.props["PortNames"] = "1,2"
    assert np.allclose(analyze(p, top, np.array([1e9])).S[0], ref)


def test_circuit_model_errors(tmp_path):
    p, top, blk = _em_project(tmp_path)
    blk.props.update({CK.MODEL: CK.MODEL_CIRCUIT, CK.CIRCUIT_MODEL: "Top"})
    with pytest.raises(CircuitError, match="contains itself"):
        analyze(p, top, np.array([1e9]))
    blk.props[CK.CIRCUIT_MODEL] = "Filter"
    with pytest.raises(CircuitError, match="not a circuit design"):
        analyze(p, top, np.array([1e9]))
    blk.props[CK.CIRCUIT_MODEL] = "Line"
    p.design("Line").components.pop()                 # one port left
    with pytest.raises(CircuitError, match="2 ports, its circuit model 'Line' 1"):
        analyze(p, top, np.array([1e9]))


def test_bias_and_harmonics_check_the_range_without_dc(tmp_path):
    """A bias analysis needs DC below the data: from the circuit model when there is one; the harmonics of a harmonic
    balance must lie inside the data or the block switches."""
    from hertzon.solver.circuit import CircuitModel, NPortData, linear_network
    p, top, blk = _em_project(tmp_path)
    net = linear_network(p, top, np.array([0.0, 1e9, 2e9, 3e9]), dc_point=True)
    nd = net.blocks["EM1"]
    assert isinstance(nd, NPortData) and nd.dc is None and not net.warnings
    blk.props[CK.CIRCUIT_MODEL] = "Line"
    net = linear_network(p, top, np.array([0.0, 1e9, 2e9, 3e9]), dc_point=True)
    nd = net.blocks["EM1"]
    assert isinstance(nd.dc, CircuitModel) and "DC point" in net.warnings[0]
    ydc = net.block_y("EM1", 0.0)
    assert np.allclose(ydc, net.blocks["EM1"].dc.y_at(0.0))
    with pytest.raises(CircuitError, match=r"harmonics up to 4"):
        blk.props[CK.CIRCUIT_MODEL] = ""
        linear_network(p, top, 1e9 * np.arange(5.0), dc_point=True, span=" (harmonics up to 4 x 1 GHz)")


def test_editor_switches_the_model_and_colours_the_block(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.circuit_editor import CircuitEditor, ComponentDialog, ComponentItem
    from hertzon.gui.doc import Document
    from hertzon.model.circuit_layout import LINK
    p, top, blk = _em_project(tmp_path)
    top.setups.append(circuit_setup())
    top.setups[0].sweeps[0].props.update({"Start": "1GHz", "Stop": "3GHz", "Count": "3"})
    p.design("Filter").settings[LINK] = "Line"
    doc = Document(p)
    doc.set_design("Top")
    ed = CircuitEditor(doc)
    ed.rebuild()

    def state():
        return next(i for i in ed.scene.items() if isinstance(i, ComponentItem) and i.comp.name == "EM1").state
    assert state() == "data"
    ed.set_block_model("EM1", CK.MODEL_CIRCUIT)
    ed.rebuild()
    assert blk.props[CK.MODEL] == CK.MODEL_CIRCUIT and state() == "circuit"
    doc.undo()
    ed.rebuild()
    blk = doc.design.components[0]
    assert blk.props.get(CK.MODEL, CK.MODEL_DATA) == CK.MODEL_DATA
    top = doc.design
    top.setups[0].sweeps[0].props["Stop"] = "4GHz"             # beyond the data: switched, or no model
    ed.rebuild()
    assert state() == "auto"
    blk.props[CK.CIRCUIT_MODEL] = ""
    ed.rebuild()
    assert state() == "error"
    dlg = ComponentDialog(doc, blk)                             # the dialog offers the other circuit designs
    names = [dlg.circuit_model.itemData(i) for i in range(dlg.circuit_model.count())]
    assert names == ["", "Line"]
    dlg.model.setCurrentIndex(1)
    dlg.circuit_model.setCurrentIndex(1)
    assert dlg.values()[1][CK.MODEL] == CK.MODEL_CIRCUIT and dlg.values()[1][CK.CIRCUIT_MODEL] == "Line"
    ed.add_em_block("Filter", 300, 0)                           # a generated layout brings its circuit along
    assert doc.design.components[-1].props[CK.CIRCUIT_MODEL] == "Line"


def _line_block(p, name, fr, gamma, z0, kind="Wave Port", renorm=None, length=0.05):
    """A matched two-port line of the given propagation constant, stored as the solution of 3D design name."""
    em = Design(name=name)
    em.setups.append(circuit_setup())
    p.designs.append(em)
    t = np.exp(-gamma * length)
    S = np.zeros((fr.size, 2, 2), complex)
    S[:, 1, 0] = S[:, 0, 1] = t
    results_dir(p.path, name, "Setup1").mkdir(parents=True)
    st = ResultStore(results_dir(p.path, name, "Setup1"))
    ports = [{"name": n, "number": i + 1, "kind": kind, "modes": 1, "renorm": renorm} for i, n in enumerate("AB")]
    st.save_sparams("Sweep", fr, S, z0, ports, gamma=np.column_stack([gamma, gamma]))
    st.write_json("ports.json", ports)
    return t


def _two_halves(p, block, z0="50ohm"):
    d = Design(name=f"C{len(p.designs)}", kind="circuit")
    d.setups.append(circuit_setup())
    d.setups[0].sweeps[0].props.update({"Start": "2GHz", "Stop": "5GHz", "Count": "13"})
    b1 = C("EM1", "EM", 0, 0, 0, {"Design": block, "Solution": "Setup1 : Sweep", "Ports": "2"})
    b2 = C("EM2", "EM", 400, 0, 0, {"Design": block, "Solution": "Setup1 : Sweep", "Ports": "2"})
    a1, c1 = CK.pins(b1)
    a2, c2 = CK.pins(b2)
    d.components = [b1, b2, P("Port1", a1[0], a1[1], Z0=z0), P("Port2", c2[0], c2[1], Z0=z0)]
    d.wires = [W([list(c1), list(a2)])]
    p.designs.append(d)
    return analyze(p, d, np.linspace(2e9, 5e9, 13))


def test_circuit_ports_on_waveguide_blocks_take_the_block_reference(tmp_path):
    """Two halves of a waveguide (TE10, cutoff 3.16 GHz, reference 309.5 ohm) between 50 ohm circuit ports give the
    whole waveguide: the ports take the reference of the waveguide mode, with a warning."""
    p = Project()
    p.path = str(tmp_path / "p.hzn")
    fr = np.linspace(2e9, 5e9, 13)
    k0, kc = 2 * np.pi * fr / 299792458.0, np.pi / 47.5e-3
    gamma = np.sqrt((kc ** 2 - k0 ** 2).astype(complex))
    gamma = np.where(gamma.imag < 0, -gamma, gamma)
    t = _line_block(p, "Half", fr, gamma, 309.47)
    res = _two_halves(p, "Half")
    assert np.allclose(res.S[:, 1, 0], t ** 2, atol=1e-9) and np.abs(res.S[:, 0, 0]).max() < 1e-9
    assert np.allclose(res.z0, 309.47)
    assert len(res.warnings) == 2 and "waveguide port 'A' of EM1" in res.warnings[0]
    same = _two_halves(p, "Half", "309.47ohm")                  # already the block's reference: no warning
    assert np.allclose(same.S, res.S) and not same.warnings
    # renormalized to 50 ohm in the 3D design: the 50 ohm ports stay as they are
    _line_block(p, "Renorm", fr, gamma, 50.0, renorm="50ohm")
    ren = _two_halves(p, "Renorm")
    assert np.allclose(ren.z0, 50.0) and not ren.warnings


def test_circuit_ports_on_lines_keep_their_z0(tmp_path):
    """A quasi-TEM line (eps_eff rising with frequency) is no waveguide: a 50 ohm port on its 48 ohm wave port
    stays 50 ohm (the circuit renormalizes, as before)."""
    from hertzon.solver.circuit import waveguide_rows
    p = Project()
    p.path = str(tmp_path / "p.hzn")
    fr = np.linspace(2e9, 5e9, 13)
    k0 = 2 * np.pi * fr / 299792458.0
    gamma = 1e-3 + 1j * k0 * np.sqrt(np.linspace(2.80, 2.95, fr.size))
    _line_block(p, "Line", fr, gamma, 48.0)
    res = _two_halves(p, "Line")
    assert np.allclose(res.z0, 50.0) and not res.warnings and np.abs(res.S[:, 0, 0]).max() > 1e-3
    ports = [{"name": "A", "number": 1, "kind": "Wave Port", "modes": 1, "mode_labels": ["P1 M1 (TE10-like, beta 7)"]},
             {"name": "B", "number": 2, "kind": "Wave Port", "modes": 1, "mode_labels": ["P2 M1 (TEM, beta 7)"]}]
    one = {"freq": np.array([4e9]), "gamma": np.array([[70j, 90j]]), "ports": ports}
    assert waveguide_rows(one, 2).tolist() == [True, False]  # one frequency: the mode label tells
