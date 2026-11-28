"""Deleting a body deletes only that body and the copies of its tools."""
from PySide6.QtWidgets import QApplication


def _window_with(objs):
    """A real main window with boxes: objs = [(name, x_mm)]."""
    QApplication.instance() or QApplication([])
    import hertzon.gui.main_window as MW
    w = MW.MainWindow()
    for name, x in objs:
        w.des.add_object("CreateBox", name=name, Position=f"{x}mm,0,0", XSize="10mm", YSize="10mm", ZSize="10mm")
    return w, MW


def test_deleting_a_body_deletes_only_that_body():
    """Deleting a body used to delete every tool of its booleans as well. Now only the selected body goes; its tools
    are ordinary objects again (like deleting the Subtract command), and a boolean of another body that used the
    deleted one keeps the reference and skips it (the kernel no longer fails on a tool that does not exist)."""
    from hertzon.kernel import occ as K
    from hertzon.model.design import Command
    import gmsh
    w, MW = _window_with([("blank", 0), ("tool", 5), ("kept", 100), ("user", 20)])
    # 'tool' is consumed by 'blank'; 'user' subtracts the live body 'kept' and keeps it
    w.des.obj("blank").history.append(Command.new("Subtract", Tools="tool", KeepOriginals="False"))
    w.des.obj("tool").consumed_by = "blank"
    w.des.obj("user").history.append(Command.new("Subtract", Tools="kept", KeepOriginals="True"))

    w.doc.select([MW.Pick("blank")])
    w.delete_selection()
    names = {o.name for o in w.des.objects}
    assert names == {"tool", "kept", "user"}, names                     # 'tool' was deleted with 'blank' before
    assert w.des.obj("tool").consumed_by is None                       # released: an ordinary object again

    w.doc.select([MW.Pick("kept")])
    w.delete_selection()                                               # the body that 'user' has a boolean with
    assert {o.name for o in w.des.objects} == {"tool", "user"}
    assert "kept" in w.des.obj("user").history[-1].props["Tools"]      # the reference is held
    K.ensure_gmsh("deleted")
    gmsh.model.remove()
    gmsh.model.add("deleted")
    ctx = K.build_design(w.des, w.des.evaluator(w.doc.project))
    assert not ctx.errors, ctx.errors                                  # 'user' still builds: the missing tool is skipped
    w.doc.undo()                                                       # Undo brings the body back and reconnects it
    assert w.des.has_obj("kept")


def test_deleting_a_body_deletes_its_tool_copies_but_keeps_the_tools():
    """Subtract with "Clone tool objects" makes <tool>_tool, a helper copy of the tool consumed by the body: it goes with
    the body (it stayed as a second, overlapping copy of the tool). Tools that were consumed themselves are released."""
    QApplication.instance() or QApplication([])
    import hertzon.gui.main_window as MW
    w = MW.MainWindow()
    msgs = []
    w.msgs.add = lambda level, text, *a, **k: msgs.append(text)
    for n, pos in (("Blank", "0,0,0"), ("Tool", "2mm,2mm,-1mm"), ("Tool2", "6mm,6mm,-1mm")):
        w.des.add_object("CreateBox", name=n, Position=pos, XSize="3mm", YSize="3mm", ZSize="12mm")
    _subtract(w, "Blank", "Tool", True)                       # clone: Tool_tool is made
    assert {o.name: o.consumed_by for o in w.des.objects} == {"Blank": None, "Tool": None, "Tool2": None, "Tool_tool": "Blank"}
    w.doc.select([MW.Pick("Blank")])
    w.delete_selection()
    assert [o.name for o in w.des.objects] == ["Tool", "Tool2"]                    # the copy is gone, the tools stay
    assert any("tool copies Tool_tool" in m for m in msgs)
    _subtract(w, "Tool2", "Tool", False)                       # no clone: the tool itself is consumed
    w.doc.select([MW.Pick("Tool2")])
    w.delete_selection()
    assert [(o.name, o.consumed_by) for o in w.des.objects] == [("Tool", None)]    # released, an ordinary object again


def test_deleting_a_body_deletes_the_tool_copies_whose_source_is_gone():
    """A copy whose source object does not exist any more (renamed or deleted) still goes with the body."""
    QApplication.instance() or QApplication([])
    import hertzon.gui.main_window as MW
    w = MW.MainWindow()
    w.msgs.add = lambda level, text, *a, **k: None
    for n, pos in (("Body", "0,0,0"), ("Part_t6_tool", "2mm,2mm,-1mm"), ("Other", "6mm,6mm,-1mm")):
        w.des.add_object("CreateBox", name=n, Position=pos, XSize="3mm", YSize="3mm", ZSize="12mm")
    w.des.obj("Part_t6_tool").consumed_by = "Body"
    w.doc.select([MW.Pick("Body")])
    w.delete_selection()
    assert [o.name for o in w.des.objects] == ["Other"]
    w.doc.select([MW.Pick("Other")])
    w.delete_selection()
    assert w.des.objects == []


def _subtract(w, blank, tool, clone):
    """What Subtract does in the main window: with ``clone`` a copy of the tool (named <tool>_tool) that the blank consumes, else the
    tool itself is consumed."""
    import copy
    from hertzon.model.design import Command
    b = w.des.obj(blank)
    if clone:
        c = copy.deepcopy(w.des.obj(tool))
        c.name = w.des.unique_name(tool + "_tool")
        c.consumed_by = blank
        w.des.objects.append(c)
        b.history.append(Command.new("Subtract", Tools=c.name, KeepOriginals="True"))
    else:
        w.des.obj(tool).consumed_by = blank
        b.history.append(Command.new("Subtract", Tools=tool, KeepOriginals="False"))
    w.doc.commit("model")
