"""Deleting a boolean command deletes the tool copies it made (#621)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # an xcb QApplication breaks the focus of later tests
from PySide6.QtWidgets import QApplication


def _window(*boxes):
    QApplication.instance() or QApplication([])
    import hertzon.gui.main_window as MW
    w = MW.MainWindow()
    w.msgs.add = lambda *a, **k: None
    for n, pos in boxes:
        w.des.add_object("CreateBox", name=n, Position=pos, XSize="3mm", YSize="3mm", ZSize="12mm")
    return w


def test_deleting_a_subtract_with_cloned_tools_deletes_the_copy():
    w = _window(("Blank", "0,0,0"), ("Tool", "2mm,2mm,-1mm"))
    import copy
    from hertzon.model.design import Command
    c = copy.deepcopy(w.des.obj("Tool"))                    # what Subtract with "Clone tool objects" makes
    c.name, c.consumed_by = "Tool_tool", "Blank"
    w.des.objects.append(c)
    w.des.obj("Blank").history.append(Command.new("Subtract", Tools="Tool_tool", KeepOriginals="True"))
    w.doc.commit("model")
    idx = len(w.des.obj("Blank").history) - 1
    w._delete_command("Blank", idx)
    assert sorted(o.name for o in w.des.objects) == ["Blank", "Tool"]      # no second, overlapping copy of Tool
    w.doc.undo()
    assert w.des.has_obj("Tool_tool")


def test_deleting_a_subtract_without_clone_releases_the_tool_even_if_named_like_a_copy():
    from hertzon.model.design import Command
    w = _window(("Blank", "0,0,0"), ("via_tool", "2mm,2mm,-1mm"))
    w.des.obj("via_tool").consumed_by = "Blank"
    w.des.obj("Blank").history.append(Command.new("Subtract", Tools="via_tool", KeepOriginals="False"))
    w.doc.commit("model")
    w._delete_command("Blank", len(w.des.obj("Blank").history) - 1)
    assert sorted((o.name, o.consumed_by) for o in w.des.objects) == [("Blank", None), ("via_tool", None)]
