"""Voltage line of a wave port in a modal solution: the Integration Line of the port, or, with more than two
conductors on the port face (a grounded coplanar line whose top grounds are not joined to the ground plane in the
port plane), a line from the narrowest to the largest conductor instead of no line impedance at all."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_terminal import _wire_design  # noqa: E402


@pytest.fixture(autouse=True)
def _solver_process(monkeypatch):
    """The memory guard learns the memory per tetrahedron from the peak of its process: in the full suite that is
    several GB of the windows opened before, and solves that are compared stopped after different passes. Here it
    takes its default per tetrahedron, as in a solver process of its own."""
    pytest.importorskip("emerge")
    from hertzon.solver import bridge as B
    monkeypatch.setattr(B, "_peak_rss", lambda: 0.0)


def _solve(tmp_path, wires, line=None, name="s"):
    em = pytest.importorskip("emerge")
    from hertzon.solver import bridge as B
    from hertzon.solver.results import ResultStore
    p, d, st = _wire_design("Modal", wires=wires)
    for e, y in zip(d.excitations, ("0", "20mm")):
        e.props["NumberOfModes"] = "1"
        e.props["Renormalize"] = "False"
        if line is not None:
            e.props["IntegrationLine"] = line.format(y=y)
    logs = []
    emit = B.emit
    B.emit = lambda kind, **kw: logs.append((kind, kw)) or emit(kind, **kw)
    try:
        with em.Simulation(f"waveline_{name}", save_file=False) as m:
            b = B.Bridge(p, d, st, tmp_path / name)
            b.prepare(m)
            b.run_adaptive()
    finally:
        B.emit = emit
    msgs = [kw.get("msg", "") for k, kw in logs if k == "log"]
    return ResultStore(tmp_path / name).sparams("LastAdaptive"), msgs


def test_integration_line_sets_the_line_impedance(tmp_path):
    """A wire in a box (two conductors): the drawn line from the wire down to the wall gives the impedance of the
    line EMerge finds by itself (TEM: one potential per conductor), and it is reported."""
    auto, _ = _solve(tmp_path, ("1mm",), name="auto")
    drawn, msgs = _solve(tmp_path, ("1mm",), line="1mm,{y},-1mm;1mm,{y},-5mm", name="drawn")
    assert any("(Integration Line)" in m for m in msgs)
    assert np.all(np.isfinite(auto["zo"])) and np.all(auto["zo"].real > 20)
    assert np.allclose(drawn["zo"].real, auto["zo"].real, rtol=0.03)
    assert np.abs(drawn["S"] - auto["S"]).max() < 1e-9          # the line only sets Zo, not the modal S


def test_more_than_two_conductors_get_a_line_and_a_warning(tmp_path):
    """Two wires in a box with one mode: three conductors on the port face. EMerge alone finds no conductor pair
    (no Zo, 'PEC islands without a terminal definition'); Hertzon takes a line from a wire to the box and warns
    that the wires float in the port mode."""
    r, msgs = _solve(tmp_path, ("-2mm", "2mm"), name="three")
    assert any("3 separate conductors on the port face" in m for m in msgs)
    assert not any("PEC islands without a terminal definition" in m for m in msgs)
    # The two TEM modes of the wires in air are degenerate, so the one solved mode is any mix of them and the
    # voltage of one wire against the box varies from run to run (seen 9 to 117 ohm): only check that there is a
    # line impedance and that it is not the 50 ohm of a port without one.
    z = r["zo"].real
    assert np.all(np.isfinite(z)) and np.all((z > 0) & (z < 1000)) and not np.allclose(z, 50.0)


def test_line_of_mode_two(tmp_path):
    """Two wires above a dielectric in a box, two modes (even and odd, different propagation constants). EMerge integrates every mode along the line of mode 1; with the same
    line as Integration Line of mode 2 Hertzon's Zo of mode 2 (|V|^2 / 2 of the 1 W mode) is the same, and a
    line of its own (the other wire) gives mode 2 another Zo. The S-parameters do not change."""
    pytest.importorskip("emerge")
    from hertzon.solver import bridge as B
    l1 = "-1mm,{y},0.2mm;-1mm,{y},-5mm"
    # mode 2 along a line of its own: from the other wire only down to the dielectric (the pair is symmetric, so
    # the full line from the other wire gives the same |V| as l1 once the port face is converged)
    l2 = "1mm,{y},0.2mm;1mm,{y},0"

    def solve(name, lines):
        import emerge as em
        from hertzon.solver.results import ResultStore
        p, d, st = _wire_design("Modal", wires=("-1mm", "1mm"), substrate=True)
        for e, y in zip(d.excitations, ("0", "20mm")):
            e.props["Renormalize"] = "False"
            for key, text in lines.items():
                e.props[key] = text.format(y=y)
        with em.Simulation(f"waveline_{name}", save_file=False) as m:
            b = B.Bridge(p, d, st, tmp_path / name)
            b.prepare(m)
            b.run_adaptive()
        return ResultStore(tmp_path / name).sparams("LastAdaptive")

    ref = solve("one", {"IntegrationLine": l1})
    same = solve("same", {"IntegrationLine": l1, "IntegrationLine2": l1})
    own = solve("own", {"IntegrationLine": l1, "IntegrationLine2": l2})
    assert ref["zo"].shape[1] == 4                      # two ports, two modes each
    assert np.allclose(same["zo"], ref["zo"], rtol=1e-6)
    assert np.allclose(own["zo"][:, [0, 2]], ref["zo"][:, [0, 2]], rtol=1e-9)
    assert not np.allclose(own["zo"][:, [1, 3]], ref["zo"][:, [1, 3]], rtol=1e-2)
    assert np.abs(own["S"] - ref["S"]).max() < 1e-9


def test_modes_tab(monkeypatch):
    """Port dialog, Modes tab: a row per mode, None clears a line, typed coordinates are kept, New Line...
    closes the dialog with the mode to draw."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from hertzon.gui.dialogs import ModesTab, NamedPropsDialog
    from hertzon.model import schema
    from hertzon.model.design import Assignment
    QApplication.instance() or QApplication([])
    props = schema.defaults(schema.EXCITATIONS["Wave Port"])
    props.update(NumberOfModes="2", IntegrationLine="0,0,1;0,0,0")
    a = Assignment("P1", "Wave Port", props)
    dlg = NamedPropsDialog("Wave Port", a.name, [p for p in schema.EXCITATIONS["Wave Port"] if p.name != "IntegrationLine"],
                           a.props)
    dlg.draw_mode = 0
    tab = ModesTab(dlg, a)
    dlg.add_tab(tab, "Modes")
    assert tab.table.rowCount() == 2 and dlg.name == "P1"
    assert tab.table.cellWidget(0, 1).currentText() == ModesTab.DEFINED
    assert tab.table.cellWidget(1, 1).currentText() == ModesTab.NONE
    tab._typed(2, "1,0,1;1,0,0")
    assert dlg.values["IntegrationLine2"] == "1,0,1;1,0,0"
    tab._choice(1, ModesTab.NONE)
    assert dlg.values["IntegrationLine"] == ""
    dlg.values["NumberOfModes"] = "3"
    tab.refresh()
    assert tab.table.rowCount() == 3
    tab._choice(3, ModesTab.NEW)
    assert dlg.draw_mode == 3 and dlg.result() == 1
    assert any(dlg.grid.tabText(i) == "Modes" and dlg.grid.isTabVisible(i) for i in range(dlg.grid.count()))
