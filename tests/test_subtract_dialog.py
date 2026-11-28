"""The Subtract dialog marks the parts picked in its lists."""
from PySide6.QtWidgets import QApplication


def test_subtract_dialog_reports_the_parts_picked_in_its_lists():
    """The Subtract dialog marks one part of each list from the start and tells the 3D view which bodies are the
    picked blank / tool parts (blue / red there), also after Swap."""
    QApplication.instance() or QApplication([])
    from hertzon.gui.dialogs import SubtractDialog
    got = []
    dlg = SubtractDialog(["A", "B"], ["C"])
    dlg.focusChanged.connect(lambda b, t: got.append((b, t)))
    dlg._update()
    assert got[-1] == (["A"], ["C"])
    dlg.swap()
    assert got[-1] == (["C"], ["A"])


def test_the_subtract_dialog_starts_without_a_selection():
    """Nothing is selected at the start: the arrow buttons are disabled, and the 3D view marks the first part of each list."""
    QApplication.instance() or QApplication([])
    from hertzon.gui.dialogs import SubtractDialog
    got = []
    dlg = SubtractDialog(["A", "B"], ["C"])
    dlg.focusChanged.connect(lambda b, t: got.append((b, t)))
    dlg._update()
    assert not dlg.blank_list.selectedItems() and not dlg.to_tool.isEnabled() and got[-1] == (["A"], ["C"])
    dlg.blank_list.item(1).setSelected(True)
    assert got[-1] == (["B"], ["C"])
