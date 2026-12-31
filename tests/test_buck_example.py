"""examples/BuckConverter.kicad_pcb from the board file to the verdict of the EMC test, as in section 20.7 of the tutorial."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_mcp_more import call, server  # noqa: E402, F401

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
        entry = next(a for a in w.example_menu.actions() if a.text().startswith("BuckConverter"))
        assert entry.text() == "BuckConverter (KiCad board, to import)..."
        entry.trigger()
        assert len(seen) == 6 and w.doc.project.name == "BuckConverter" and w.des.settings["SolutionType"] == "Planar MoM"
        assert sum(o.name.startswith("Via") for o in w.des.objects) == 21
    finally:
        w.doc.dirty = False
        w.close()
