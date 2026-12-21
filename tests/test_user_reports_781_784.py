"""A Subtract of sheets that cuts nothing because the tools lie off the sheet's plane says why (#782), and the
Delete key removes the selected traces of a report (#784)."""
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from hertzon.model.design import Command, CoordSys, Project


def _sheet_with_holes(offset: float):
    """A rectangle in a relative CS (plane x = 10.3 mm) and two circles in the global CS, `offset` mm off it."""
    import gmsh
    from hertzon.kernel import occ as K
    p = Project()
    d = p.designs[0]
    cs = CoordSys("CS1", "Relative", "Global")
    cs.props.update(Origin="10.3,3,7", XAxis="0,1,0", YPoint="0,0,1")
    d.coord_systems.append(cs)
    r = d.add_object("CreateRectangle", Position="0,0,0", Axis="Z", XSize="5", YSize="4")
    r.orientation = "CS1"
    tools = []
    for y in (5, 6):
        c = d.add_object("CreateCircle", CenterPosition=f"{10.3 + offset},{y},9", Axis="X", Radius="0.4")
        c.consumed_by = r.name
        tools.append(c.name)
    r.history.append(Command.new("Subtract", Tools=",".join(tools), KeepOriginals="False"))
    K.ensure_gmsh("test_sheet_subtract")
    gmsh.model.remove()
    gmsh.model.add("test_sheet_subtract")
    ctx = K.build_design(d, d.evaluator(p))
    assert not ctx.errors, ctx.errors
    area = sum(gmsh.model.occ.getMass(dd, t) for dd, t in ctx.built[r.name]) * 1e6
    gmsh.model.occ.synchronize()
    return ctx, area, len(gmsh.model.getEntities(2))


def test_sheet_subtract_in_the_plane_cuts_and_says_nothing():
    ctx, area, faces = _sheet_with_holes(0.0)
    assert area == pytest.approx(20 - 2 * np.pi * 0.16, abs=1e-6)
    assert ctx.warnings == {} and faces == 1        # the tools are gone with the cut


def test_sheet_subtract_off_the_plane_says_why_nothing_was_cut():
    ctx, area, faces = _sheet_with_holes(0.001)
    assert area == pytest.approx(20.0)
    note = ctx.warnings["Rectangle1"]
    assert "Subtract cut nothing" in note and "'Circle1' lies 0.001 mm off it" in note
    assert faces == 1                                 # the tools are removed all the same
    # the document shows it once in the messages, like a build error
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_delete_key_removes_the_selected_traces(monkeypatch, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from hertzon.gui import main_window as MW
    from hertzon.gui.doc import Document
    from hertzon.gui.reports import ReportWindow
    from hertzon.model.design import Report
    app = QApplication.instance() or QApplication([])  # noqa: F841
    proj = Project.load(Path(__file__).resolve().parents[1] / "examples" / "PatchAntenna.hzn")
    proj.save(tmp_path / "p.hzn")
    rep = Report("XY Plot 1", "Rectangular Plot", "Setup1 : Sweep", ["dB(S(1,1))", "ang_deg(S(1,1))"])
    w = ReportWindow(Document(proj), rep)
    w.traces.setCurrentRow(1)
    # Edit > Delete of the main window (shortcut Del) with the focus in the trace list
    monkeypatch.setattr(MW.QApplication, "focusWidget", staticmethod(lambda: w.traces))
    MW.MainWindow.delete_selection(SimpleNamespace())
    assert rep.traces == ["dB(S(1,1))"]
