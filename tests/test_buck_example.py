"""The boards of the EMC test: examples/BuckConverter.kicad_pcb from the board file to the verdict, as in section 20.7 of the tutorial, with
its waveform file as in chapter 22, and the motor controller of chapter 21."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_mcp_more import call, server  # noqa: E402, F401

from hertzon.model import signals as SG  # noqa: E402
from hertzon.model.design import Project  # noqa: E402

BOARD = ROOT / "examples" / "BuckConverter.kicad_pcb"


def test_from_the_board_file_to_the_verdict(server, tmp_path):  # noqa: F811
    board = call(server, "list_examples")["boards"][0]
    assert board["name"] == "BuckConverter" and Path(board["file"]) == BOARD
    found = call(server, "read_board", files=[board["file"]])
    assert found["board_mm"] == [52, 36] and found["power_stage"]["switching_nodes"] == {"SW": "supply VIN, return ISNS"}
    call(server, "create_project", path=str(tmp_path / "buck.hzn"))
    r = call(server, "import_pcb", files=[board["file"]], power_stage=True)
    assert [q["name"] for q in r["ports"]] == ["Q1_pad5_2", "Q2_pad5_2", "R1_pad1_2", "C3_pad1_2", "C2_pad1_2", "C1_pad1_2"]
    assert not r["ports_not_made"] and "geometry_errors" not in r
    first = call(server, "emc_test", standard="EN 55032 B", distance=3)
    assert first["added_setup"]["name"] == "EMC" and "verdict" not in first
    edges = dict(DutyCycle="25", RiseTime="8ns", FallTime="8ns", RingFrequency="150MHz", RingAmplitude="20", RingDecay="15ns")
    s = call(server, "set_signals", frequency="200kHz", ports={"Q1_pad5_2": dict(High="5A", **edges), "Q2_pad5_2": dict(High="48V", **edges)})
    assert "problem" not in s
    assert not [c for c in call(server, "validate")["checks"] if c["level"] == "error"]
    call(server, "run_simulation", setup="EMC")
    assert call(server, "get_status", setup="EMC", wait_seconds=300)["state"] == "done"
    out = call(server, "emc_test")
    assert out["verdict"].startswith("Below the limit: ") and "Other directions than those measured: " in out["verdict"]
    peak = out["peaks"][0]
    assert peak["margin_dB"] == pytest.approx(20.6, abs=0.7) and peak["freq_MHz"] == pytest.approx(150, abs=2) and peak["polarization"] == "vertical"
    assert out["peaks_all_angles"][0]["margin_dB"] == pytest.approx(14.8, abs=0.7)
    # the finished project is what these steps make: examples/make_board_emission.py builds it again
    made, shipped = (Project.load(str(x)).designs[0] for x in (tmp_path / "buck.hzn", ROOT / "examples" / "BuckConverter_Emission.hzn"))
    assert [o.name for o in made.objects] == [o.name for o in shipped.objects]
    assert SG.get(made)["ports"] == SG.get(shipped)["ports"] and SG.get(made)["Frequency"] == SG.get(shipped)["Frequency"]
    assert made.emissions[0].props == shipped.emissions[0].props and made.setups[0].props == shipped.setups[0].props

    # chapter 22: the waveforms in the file of an oscilloscope. Nothing is left that could be added in light red
    assert call(server, "read_waveform", file=board["waveforms"])["next"].startswith("Ask for the bandwidth of the oscilloscope")
    found = call(server, "read_waveform", file=board["waveforms"], bandwidth="500MHz")["columns"]
    voltage, current = (found[c] for c in ("Switch node (V)", "Current of Q1 (A)"))
    assert "ringing 40 % at 129 MHz" in voltage["looks_like"] and "ringing 74 % at 135 MHz" in current["looks_like"]
    assert 150 < current["good_up_to_MHz"] < voltage["good_up_to_MHz"] < 230
    for way in ("waveform", "trapezoid"):                          # the trapezoid with its edges, corners and ringing says the same
        s = call(server, "set_signals", files=[board["waveforms"]], ports={"Q1_pad5_2": current[way], "Q2_pad5_2": voltage[way]})
        assert "problem" not in s
        out = call(server, "emc_test")
        peak = out["peaks"][0]
        assert peak["margin_dB"] == pytest.approx(18.0, abs=0.7) and peak["freq_MHz"] == pytest.approx(135, abs=3)
        assert "inging" not in out["verdict"] and "margin_with_ringing_dB" not in peak and "corner" not in out["verdict"]
    # without the two small capacitors the board resonates at the end of the band
    call(server, "set_signals", ports={"C2_pad1_2": {"Drive": "Open"}, "C3_pad1_2": {"Drive": "Open"}})
    out = call(server, "emc_test")
    assert out["peaks"][0]["margin_dB"] < 5 and out["peaks"][0]["freq_MHz"] > 980 and "Other directions than those measured are over the limit" in out["verdict"]


def test_motor_controller(server):  # noqa: F811
    """A board by another author: its licence goes with it, and the signals of the finished project are complete."""
    board = call(server, "list_examples")["boards"][1]
    assert board["name"] == "MotorController" and "waveforms" not in board
    power = call(server, "read_board", files=[board["file"]])["power_stage"]
    assert power["found"] == "3 half bridges (H1_VS, H2_VS, H3_VS), 10 capacitors, 2 shunts"
    p = Project.load(str(ROOT / "examples" / "MotorController_Emission.hzn"))
    d, text = p.designs[0], (ROOT / "examples" / "MotorController_LICENSE.txt").read_text()
    s, ev = SG.get(d), d.evaluator(p)
    assert len(d.ports()) == 20 and not SG.check(d, ev)
    switches = [n for n, x in s["ports"].items() if x["Drive"] in SG.DRIVEN]
    assert len(switches) == 6 and SG.ringing_open(s, switches) == switches
    assert {s["ports"][n]["Group"] for n in switches} == {"H1_VS", "H2_VS", "H3_VS"}
    for name in ("Benjamin Vedder", "CC BY-SA 4.0"):
        assert name in d.notes and name in text
    assert all(f in text for f in ("MotorController.kicad_pcb", "MotorController_Emission.hzn", "emc_motor_*.png"))


def test_open_example_offers_the_board(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox

    from hertzon.gui.main_window import MainWindow
    from hertzon.gui.pcb_import_dialog import PcbImportDialog
    app = QApplication.instance() or QApplication([])  # noqa: F841
    seen = []

    def use(dlg):
        dlg.power.click()
        seen.extend(dlg.plan.ports)
        return PcbImportDialog.Accepted
    monkeypatch.setattr(PcbImportDialog, "exec", use)
    monkeypatch.setattr(QMessageBox, "information", lambda *a: None)
    w = MainWindow()
    try:
        entry = next(a for a in w.example_menu.actions() if a.text().startswith("BuckConverter ("))
        assert entry.text() == "BuckConverter (KiCad board, to import)..."
        entry.trigger()
        assert len(seen) == 6 and w.doc.project.name == "BuckConverter" and w.des.settings["SolutionType"] == "Planar MoM"
        assert sum(o.name.startswith("Via") for o in w.des.objects) == 21
    finally:
        w.doc.dirty = False
        w.close()
