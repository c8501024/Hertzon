"""Findings of the meta benchmark run G: the phase of a running solve in get_status."""
import json
import time

from hertzon.solver import bridge as B


def test_progress_file_names_the_phase_and_when_it_started(tmp_path, monkeypatch, capsys):
    p = tmp_path / "progress.json"
    monkeypatch.setitem(B._PROGRESS, "file", p)
    monkeypatch.setitem(B._PROGRESS, "phase", None)
    B.emit("progress", value=8, text="Mapping boundaries to the solver model")
    d = json.loads(p.read_text())
    assert d["phase"] == "Mapping boundaries to the solver model"
    t0 = d["phase_started"]
    time.sleep(0.01)
    B.emit("progress", value=97, text="Computing field data (LastAdaptive): 50%")
    d = json.loads(p.read_text())
    assert d["phase"].startswith("Computing field data") and d["phase_started"] > t0
    capsys.readouterr()
