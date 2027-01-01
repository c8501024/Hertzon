"""The power stage of a board, found by the nets and the names of its parts: ports and signals for its emission."""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))

pytest.importorskip("kicad_prism_geometry")

import test_kicad_pad_ports as K  # noqa: E402
from test_kicad_pad_ports import _plan, _zone  # noqa: E402

from hertzon.model import signals as SG  # noqa: E402
from hertzon.model.design import Project  # noqa: E402
from hertzon.pcbimport import board as B  # noqa: E402
from hertzon.pcbimport import power as PW  # noqa: E402

NETS = ["", "GND", "VIN", "/half bridge/SW", "ISNS", "VOUT", "GH", "GL", "BUCK", "+5V", "FB", "OUT_A", "OUT_B", "A1", "A2", "A3"]
SW = NETS[3]


@pytest.fixture(autouse=True)
def nets(monkeypatch):
    monkeypatch.setattr(K, "NETS", NETS)


def _pad(n, x, y, w, h, net, kind="smd", more="", layers='"F.Cu"'):
    return f'(pad "{n}" {kind} rect (at {x} {y}) (size {w} {h}) (layers {layers}) {more} (net {NETS.index(net)} "{net}"))'


def _part(ref, value, x, y, *pads, old=False):
    uid = ref.encode().hex().zfill(32)
    if old:                                      # KiCad 7
        words = f'(tstamp {uid}) (fp_text reference "{ref}" (at 0 0) (layer "F.SilkS")) (fp_text value "{value}" (at 0 0) (layer "F.Fab"))'
    else:
        words = f'(uuid "{uid}") (property "Reference" "{ref}" (at 0 0) (layer "F.SilkS")) (property "Value" "{value}" (at 0 0) (layer "F.Fab"))'
    return f'(footprint "lib:package" (layer "F.Cu") {words} (at {x} {y}) {" ".join(pads)})'


def _fet(ref, x, y, drain, source, gate):
    """Its gap is 1.5 mm long and 1 mm wide."""
    return _part(ref, "FET", x, y, _pad(1, 1.5, 0.8, 1, 0.6, gate), _pad(2, 1.5, -0.4, 1, 1, source), _pad(3, -1.5, 0, 2, 2, drain))


def _two(ref, value, x, y, a, b):
    return _part(ref, value, x, y, _pad(1, -1, 0, 1, 1.2, a), _pad(2, 1, 0, 1, 1.2, b))


def _chip(ref, x, y, *names):
    """Two rows of pins, in the order of the names."""
    half = (len(names) + 1) // 2
    return _part(ref, "IC", x, y, *(_pad(k + 1, 0.8 * (k % half), 1.5 if k < half else -1.5, 0.4, 0.8, n) for k, n in enumerate(names)))


BRIDGE = (_fet("Q1", 110, 110, "VIN", SW, "GH"), _fet("Q2", 117, 110, SW, "ISNS", "GL"), _two("R1", "2mR", 123, 110, "ISNS", "GND"),
          _two("C1", "10uF/50V", 108, 114, "VIN", "GND"), _two("C2", "100n", 108, 117, "VIN", "GND"), _two("C3", "470uF", 134, 114, "VOUT", "GND"),
          _two("L1", "10uH", 124, 104, SW, "VOUT"), _chip("U1", 112, 122, "VIN", "GH", SW, "GL", "ISNS", "GND", "+5V"),
          _two("R2", "10k", 128, 118, "FB", "GND"), _two("R3", "10k", 132, 118, "VOUT", "FB"))
SMALL = (_chip("U2", 126, 124, "VIN", "BUCK", "GND", "FB", "A1", "A2"), _two("L2", "4u7", 131, 122, "BUCK", "+5V"), _two("C4", "22uF", 135, 122, "+5V", "GND"))


def _rows(st):
    return [(e.role, e.part, e.pads, e.value) for e in st.elements]


def test_half_bridge_with_its_shunt_and_capacitors(tmp_path):
    st = PW.find(_plan(tmp_path, *BRIDGE))
    assert st.ground == "GND" and st.nodes == {SW: ("VIN", "ISNS")}
    # plus first: the drain of both switches
    assert _rows(st) == [("High side", "Q1", ("Q1.3", "Q1.2"), "FET"), ("Low side", "Q2", ("Q2.3", "Q2.2"), "FET"), ("Shunt", "R1", ("R1.1", "R1.2"), "2mR"),
                         ("Capacitor", "C1", ("C1.1", "C1.2"), "10uF/50V"), ("Capacitor", "C2", ("C2.1", "C2.2"), "100n")]
    assert st.nets[0] == "GND" and set(st.nets) == {"GND", "VIN", SW, "ISNS"} and not st.apart
    assert st.text() == "1 half bridge (SW), 2 capacitors, 1 shunt"
    assert st.notes == ["Without a port: L1 at the switching nodes, an inductor is nearly open at the frequencies of the emission"]
    s = st.signals
    assert s["Q1.3", "Q1.2"] == dict(Drive="Current", Low="0A", High="", RiseTime="", FallTime="", Group="SW")
    assert s["Q2.3", "Q2.2"] == dict(Drive="Voltage", Low="0V", High="", RiseTime="", FallTime="", Group="SW")
    assert s["R1.1", "R1.2"] == dict(Drive="Passive", R="2mOhm", L="0.5nH")
    assert s["C1.1", "C1.2"] == dict(Drive="Passive", R="5mOhm", L="0.8nH", C="10uF")


def test_small_converter_beside_it_gets_ports_but_no_signals(tmp_path):
    st = PW.find(_plan(tmp_path, *BRIDGE, *SMALL))
    assert set(st.nodes) == {SW, "BUCK"} and st.apart == {"BUCK"} and st.text().startswith("1 half bridge (SW)")
    own = [e for e in st.elements if e.part == "U2"]
    assert [e.role for e in own] == ["High side", "Low side"] and not any(e.pads in st.signals for e in own)
    assert any(n.startswith("U2: a converter of its own beside the half bridges") for n in st.notes)
    # alone on a board it is the power stage
    st = PW.find(_plan(tmp_path, *SMALL, BRIDGE[3]))
    assert set(st.nodes) == {"BUCK"} and not st.apart and st.text() == "1 half bridge (BUCK), 1 capacitor"
    assert {e.part for e in st.elements} == {"U2", "C1"}                     # C4 is behind the inductor


def test_transistor_and_diode_need_an_inductor(tmp_path):
    boost = (_fet("Q1", 110, 110, SW, "GND", "GL"), _two("D1", "SS34", 117, 110, "VOUT", SW), BRIDGE[5])
    st = PW.find(_plan(tmp_path, *boost, _two("L1", "10uH", 124, 104, "VIN", SW)))
    assert [e[:3] for e in _rows(st)] == [("High side", "D1", ("D1.1", "D1.2")), ("Low side", "Q1", ("Q1.3", "Q1.2")), ("Capacitor", "C3", ("C3.1", "C3.2"))]
    st = PW.find(_plan(tmp_path, *boost))                                    # a diode that protects a line
    assert not st.elements and st.notes[0].startswith("No half bridge found") and st.text() == "No half bridge found"


def test_two_transistors_without_an_inductor_need_wide_copper(tmp_path):
    motor = BRIDGE[:4]
    assert not PW.find(_plan(tmp_path, *motor)).elements                     # gates of a level shifter look like this
    st = PW.find(_plan(tmp_path, *motor, _zone("F.Cu", SW, 111, 107, 118, 111)))
    assert set(st.nodes) == {SW} and {e.part for e in st.elements} == {"Q1", "Q2", "R1", "C1"}


def test_driver_with_two_outputs(tmp_path):
    chip = _chip("U1", 112, 112, "VIN", "OUT_A", "GND", "A1", "OUT_B", "A2", "A3")
    pours = [_zone("F.Cu", "OUT_A", 112.6, 113, 113.1, 116) + _zone("B.Cu", "OUT_A", 100, 100, 106, 104),
             _zone("B.Cu", "OUT_B", 110, 100, 116, 104)]
    st = PW.find(_plan(tmp_path, chip, BRIDGE[3], *pours))
    assert set(st.nodes) == {"OUT_A", "OUT_B"} and st.text() == "2 half bridges (OUT_A, OUT_B), 1 capacitor"
    assert not PW.find(_plan(tmp_path, chip, BRIDGE[3], pours[0])).elements   # one output with wide copper: a regulator


def test_far_capacitors_are_named(tmp_path, monkeypatch):
    monkeypatch.setattr(PW, "NEAREST", 1)
    st = PW.find(_plan(tmp_path, *BRIDGE))
    assert [e.part for e in st.elements if e.role == "Capacitor"] == ["C1"] and "Without a port: C2, capacitors farther from the switches" in st.notes


def test_no_place_for_a_port(tmp_path):
    """A shunt that is soldered on both sides of the board."""
    st = PW.find(_plan(tmp_path, *BRIDGE[:2], BRIDGE[3], _part("R1", "1m", 123, 110, _pad(1, -1, 0, 1, 1.2, "ISNS"), _pad(2, 1, 0, 1, 1.2, "GND", layers='"B.Cu"')),
                       BRIDGE[6]))
    e = next(e for e in st.elements if e.role == "Shunt")
    assert e.pads is None and e.reason == "its pads are on different sides" and len(st.ports) == 3 == len(st.signals)


def _pin(n, x, net, d=1.8):
    return _pad(n, x, 0, d, d, net, kind="thru_hole", more="(drill 1)", layers='"*.Cu"').replace("rect", "circle")


def _pins(ref, value, x, y, pitch, *nets):
    """A part with its pins in a row through the board."""
    return _part(ref, value, x, y, *(_pin(k + 1, (k - (len(nets) - 1) / 2) * pitch, n) for k, n in enumerate(nets)))


LEADS = (_pins("Q1", "TO-220", 110, 106, 2.54, "GH", "VIN", SW), _pins("Q2", "TO-220", 120, 106, 2.54, "GL", SW, "ISNS"), _pins("R1", "5mR", 130, 106, 7.5, "ISNS", "GND"),
         _pins("C1", "4u7 film", 110, 114, 15, "VIN", "GND"), BRIDGE[4], BRIDGE[6])


def test_half_bridge_of_parts_with_leads(tmp_path):
    """Pins through the board: the port lies between them on the board, and a capacitor or shunt has the inductance of its leads."""
    st = PW.find(_plan(tmp_path, *LEADS))
    assert [(e.role, e.part, e.pads) for e in st.elements] == [("High side", "Q1", ("Q1.2", "Q1.3")), ("Low side", "Q2", ("Q2.2", "Q2.3")), (
        "Shunt", "R1", ("R1.1", "R1.2")), ("Capacitor", "C1", ("C1.1", "C1.2")), ("Capacitor", "C2", ("C2.1", "C2.2"))]
    assert st.driven and st.signals["C1.1", "C1.2"] == dict(Drive="Passive", R="20mOhm", L="15nH", C="4.7uF")
    assert st.signals["R1.1", "R1.2"] == dict(Drive="Passive", R="5mOhm", L="8nH") and st.signals["C2.1", "C2.2"]["L"] == "0.8nH"
    p = Project()
    rep = _import(tmp_path, p.designs[0], p, *LEADS)
    assert len(rep.ports) == 5 and any(t.startswith("Parts with leads: Q1, Q2, R1, C1. ") for t in rep.warnings)
    assert any("with leads 20 mOhm and 1 nH for each mm between the pins" in t for t in rep.lines)


# transistors that are soldered on both sides of the board
APART = (*(_part(q, "module", x, 110, _pad(1, 0, 0, 3, 3, a), _pad(2, 0, 0, 3, 3, b, layers='"B.Cu"'), _pad(3, 2.5, 0, 1, 1, g)) for q, x, a, b, g in (
    ("Q1", 110, "VIN", SW, "GH"), ("Q2", 117, SW, "GND", "GL"))), BRIDGE[3], BRIDGE[6])


def test_no_switch_has_a_port(tmp_path):
    """The board would be silent without a word."""
    st = PW.find(_plan(tmp_path, *APART))
    assert not st.driven and st.ports == [("C1.1", "C1.2")] and any(n.startswith("No switch has a port, so nothing drives the board") for n in st.notes)
    p = Project()
    rep = _import(tmp_path, p.designs[0], p, *APART)
    assert [t for t in rep.warnings if "what it switches is missing" in t] == [
        f"{role} {q} has no port (its pads are on different sides): what it switches is missing in the emission." for role, q in (("High side", "Q1"), ("Low side", "Q2"))]
    assert not any(t.startswith("Signals: ") for t in rep.lines) and any(t.startswith("Capacitors and shunts have") for t in rep.lines)


@pytest.mark.parametrize("old", [False, True])
def test_names_and_values_of_the_parts(tmp_path, old):
    """KiCad 7 writes them as text of the footprint; the package is not the name of the part."""
    pl = _plan(tmp_path, _part("C7", "4u7 25V", 120, 115, _pad(1, -1, 0, 1, 1.2, "VIN"), _pad(2, 1, 0, 1, 1.2, "GND"), old=old))
    assert [(p.id, p.value) for p in pl.pads()] == [("C7.1", "4u7 25V"), ("C7.2", "4u7 25V")]


def test_file_of_kicad_5_is_refused(tmp_path):
    f = tmp_path / "old.kicad_pcb"
    f.write_text("(kicad_pcb (version 20171130) (host pcbnew 5.1.9) (net 0 \"\"))", encoding="utf-8")
    files, _, _ = B.load([f])
    assert "KiCad 5 or older" in files[0].error


@pytest.mark.parametrize("text, value", [
    ("10uF/50V", "10uF"), ("4u7", "4.7uF"), ("100n X7R", "100nF"), ("0.1µF", "0.1uF"), ("2,2u", "2.2uF"), ("470UF", "470uF"), ("1n5", "1.5nF"),
    ("22p", "22pF"), ("X5R 10uF", ""), ("DNP", ""), ("", ""), ("10", "")])
def test_values_of_capacitors(text, value):
    assert PW.farads(text) == value


@pytest.mark.parametrize("text, value", [
    ("0R005", "0.005Ohm"), ("R001", "0.001Ohm"), ("5mOhm", "5mOhm"), ("2m", "2mOhm"), ("0.002", "0.002Ohm"), ("1mR 1%", "1mOhm"), ("0,5 mΩ", "0.5mOhm"),
    ("10M", ""), ("shunt", ""), ("", "")])
def test_values_of_shunts(text, value):
    assert PW.ohms(text) == value


# ---- the import -----------------------------------------------------------------------------------------------------
def _import(tmp_path, d, p, *parts):
    pl = _plan(tmp_path, *(parts or BRIDGE + SMALL))
    pl.stage = PW.find(pl)
    pl.nets, pl.ports = pl.stage.nets, pl.stage.ports
    return B.build(p, d, pl)


def test_import_gives_the_ports_their_signals(tmp_path):
    p = Project()
    d = p.designs[0]
    rep = _import(tmp_path, d, p)
    assert not rep.ports_not_made and d.settings["SolutionType"] == "Planar MoM"
    s = SG.get(d)
    name = {q["pad"].split(".")[0]: q["name"] for q in rep.ports}
    assert set(name) == {"Q1", "Q2", "R1", "C1", "C2", "U2"} and set(s["ports"]) == {q["name"] for q in rep.ports if not q["pad"].startswith("U2")}
    assert s["ports"][name["Q1"]]["Drive"] == "Current" and s["ports"][name["C2"]]["C"] == "100nF" and s["ports"][name["R1"]]["R"] == "2mOhm"
    assert not s["active"]                                                   # field plots stay as they are
    assert any(x.startswith("Signals: ") and name["Q1"] in x and name["Q2"] in x and name["C1"] not in x for x in rep.lines)
    # what is missing is asked for, not taken as zero
    lacks = f"the high level, the rise time and the fall time of {name['Q1']}, {name['Q2']}"
    assert SG.check(d, d.evaluator(p)) == f"Signals: enter the switching frequency, and {lacks}"
    s["Frequency"] = "100kHz"
    SG.set_(d, s)
    assert SG.check(d, d.evaluator(p)) == f"Signals: enter {lacks}"
    with pytest.raises(SG.SignalError, match="enter the high level"):
        SG.harmonics(s, name["Q1"], d.evaluator(p), 1)
    # importing the board again keeps what was entered
    s["ports"][name["Q1"]]["High"] = "12A"
    SG.set_(d, s)
    _import(tmp_path, d, p)
    assert SG.get(d)["ports"][name["Q1"]]["High"] == "12A"


# ---- the window and the tools of an assistant -----------------------------------------------------------------------
def test_button_of_the_import(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox

    from hertzon.gui.pcb_import_dialog import PcbImportDialog
    app = QApplication.instance() or QApplication([])  # noqa: F841
    said = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: said.append(a[2]))

    class Doc:
        project = Project()
        design = project.designs[0]
    board = str(tmp_path / "p.kicad_pcb")
    _plan(tmp_path, *BRIDGE[7:9])                                            # no switches on it
    dlg = PcbImportDialog(None, Doc, [board])
    dlg.power.click()
    assert said[0].startswith("No half bridge found") and dlg.plan.stage is None and not dlg.plan.ports
    dlg._clear()
    assert not dlg.power.isEnabled()
    st = PW.find(_plan(tmp_path, *BRIDGE))
    dlg.add_paths([board])
    dlg.power.click()
    assert dlg.plan.nets == st.nets and dlg.plan.ports == st.ports and dlg.plan.stage.text() == st.text()
    text = dlg.report.toPlainText()
    assert text.startswith("Power stage: 1 half bridge (SW), 2 capacitors, 1 shunt. The ports get signals") and "Without a port: L1" in text
    # a port that the user does not want, and the button once more: nothing twice, the choice of the user stays
    row = next(k for k in range(dlg.pads.rowCount()) if dlg.pads.item(k, 0).text() == "C2.1 to C2.2")
    dlg.pads.item(row, 0).setCheckState(Qt.Unchecked)
    assert dlg.plan.ports == [q for q in st.ports if q != ("C2.1", "C2.2")]
    dlg.nets.setText("GND, VIN, *SW, ISNS, VOUT")
    dlg.power.click()
    assert sorted(dlg.plan.ports) == sorted(st.ports) and "VOUT" in dlg.plan.nets
    dlg.close()


def test_mcp(tmp_path, monkeypatch):
    from test_mcp_more import call, error

    from hertzon.mcp import tools
    from hertzon.mcp.protocol import Server
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HERTZON_MCP_MODE", "file")
    tools.S.default_path = None
    tools.S.designs.clear()
    srv = Server("hertzon", "test", tools.INSTRUCTIONS, tools.TOOLS)
    _plan(tmp_path, *BRIDGE, *SMALL)
    board = str(tmp_path / "p.kicad_pcb")
    # before there is a project
    r = call(srv, "read_board", files=[board])
    assert r["board_mm"] == [40, 30] and r["copper_layers"] == 4 and r["nets"]["ground"] == "GND" and r["nets"]["count"] == 12
    assert r["parts"] == "C1 C2 C3 C4 L1 L2 Q1 Q2 R1 R2 R3 U1 U2"
    st = r["power_stage"]
    assert st["elements"][0] == f"High side Q1 (FET): VIN to {SW}, port Q1.3 to Q1.2" and st["switching_nodes"][SW] == "supply VIN, return ISNS"
    assert "power_stage=true" in r["next"]
    r = call(srv, "read_board", files=[board], parts=["c1"])
    assert r["parts"] == {"C1": [{"value": "10uF/50V", "layer": 1, "at_mm": "8, 16", "pads": "C1.1: VIN, C1.2: GND"}]} and "power_stage" not in r
    assert set(call(srv, "read_board", files=[board], nets=["BU*"])["parts"]) == {"U2", "L2"}
    assert "Nets: " in error(srv, "read_board", files=[board], parts=["Q9"])
    # with its ports and signals into a new project
    call(srv, "create_project", path=str(tmp_path / "b.hzn"))
    r = call(srv, "import_pcb", files=[board], power_stage=True)
    assert len(r["ports"]) == 7 and not r["ports_not_made"] and "geometry_errors" not in r and "set_signals" in r["next"]
    assert any(x.startswith("U2: a converter of its own") for x in r["power_stage"]["notes"])
    high, low = (next(q["name"] for q in r["ports"] if q["pad"].startswith(x)) for x in ("Q1", "Q2"))
    s = call(srv, "set_signals")
    assert s["ports"][high] == dict(Drive="Current", Waveform="Trapezoid", Low="0A", High="", DutyCycle="50", RiseTime="", FallTime="", RingAmplitude="", Delay="0ns",
                                     Group="SW")
    assert s["problem"].endswith(f"of {high}, {low}")
    out = call(srv, "emc_test", standard="EN 55032 B", distance=10)
    assert s["problem"] in out["next"][0]
    edges = dict(RiseTime="20ns", FallTime="20ns")
    assert "problem" not in call(srv, "set_signals", frequency="100kHz", ports={high: dict(High="10A", **edges), low: dict(High="24V", **edges)})
    # no place for the ports of the switches
    _plan(tmp_path, *APART)
    call(srv, "create_project", path=str(tmp_path / "c.hzn"))
    r = call(srv, "import_pcb", files=[board], power_stage=True)
    assert r["next"].startswith("no switch has a port") and r["power_stage"]["without_port"][0] == f"High side Q1 (module): VIN to {SW}, NO port: its pads are on different sides"
    # a board without one, and files without nets
    _plan(tmp_path, *BRIDGE[7:9])
    assert "No half bridge found" in error(srv, "import_pcb", files=[board], power_stage=True)
    assert "read_board(files, parts" in call(srv, "read_board", files=[board])["next"]
    (tmp_path / "g").mkdir()
    (tmp_path / "g" / "a.gtl").write_text("%FSLAX24Y24*%\n%MOMM*%\n%ADD10C,1*%\nD10*\nX0Y0D03*\nM02*\n")
    assert "Gerber files have no parts" in call(srv, "read_board", files=[str(tmp_path / "g")])["note"]
    assert "needs a KiCad board" in error(srv, "import_pcb", files=[str(tmp_path / "g")], power_stage=True)
