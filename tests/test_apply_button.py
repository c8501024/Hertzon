"""The Apply button of the object and command dialogs (#750): the model follows, the dialog stays open."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture()
def window(monkeypatch):
    from hertzon.gui.main_window import MainWindow
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    w = MainWindow()
    w.doc.checkpoint()
    w.des.add_object("CreateBox", "Box1", Position="0mm,0mm,0mm", XSize="10mm", YSize="10mm", ZSize="1mm")
    w.doc.commit("model")
    yield w
    app.processEvents()
    monkeypatch.setattr(w, "maybe_save", lambda *a, **k: True)
    w.close()


def _type(grid, name, text):
    """Type text into the value cell of a property and leave the cell open, as before a click on a button."""
    from PySide6.QtWidgets import QApplication, QLineEdit, QTableWidget
    table = grid.findChild(QTableWidget)
    row = next(r for r in range(table.rowCount()) if table.item(r, 0).text() == name)
    table.setCurrentCell(row, 1)
    table.editItem(table.item(row, 1))
    QApplication.processEvents()
    editor = table.findChild(QLineEdit)
    editor.setText(text)


def _click(dlg, which):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialogButtonBox
    QTest.mouseClick(dlg.findChild(QDialogButtonBox).button(which), Qt.LeftButton)
    QApplication.processEvents()


def test_apply_takes_over_the_typed_value_and_keeps_the_dialog_open(window):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QDialogButtonBox
    from hertzon.gui.dialogs import ObjectPropertiesDialog
    seen = {}

    def work():
        dlg = QApplication.activeModalWidget()
        assert isinstance(dlg, ObjectPropertiesDialog)
        size = lambda: window.des.obj("Box1").history[0].props["XSize"]    # noqa: E731
        _type(dlg.cmd, "XSize", "20mm")
        _click(dlg, QDialogButtonBox.Apply)
        seen["first"] = size(), dlg.isVisible()
        _type(dlg.cmd, "XSize", "30mm")
        _click(dlg, QDialogButtonBox.Apply)
        seen["second"] = size(), dlg.isVisible()
        _click(dlg, QDialogButtonBox.Ok)

    QTimer.singleShot(200, work)
    window.edit_object_dialog("Box1")
    assert seen == {"first": ("20mm", True), "second": ("30mm", True)}
    # one undo step per Apply, none for the OK without a further change
    window.doc.undo()
    assert window.des.obj("Box1").history[0].props["XSize"] == "20mm"
    window.doc.undo()
    assert window.des.obj("Box1").history[0].props["XSize"] == "10mm"


def test_cancel_after_apply_keeps_what_was_applied(window):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QDialogButtonBox

    def work():
        dlg = QApplication.activeModalWidget()
        _type(dlg.cmd, "XSize", "20mm")
        _click(dlg, QDialogButtonBox.Apply)
        _type(dlg.cmd, "XSize", "30mm")
        _click(dlg, QDialogButtonBox.Cancel)

    QTimer.singleShot(200, work)
    window.edit_object_dialog("Box1")
    assert window.des.obj("Box1").history[0].props["XSize"] == "20mm"


def test_apply_in_the_dialog_of_a_later_command(window):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QDialogButtonBox
    from hertzon.model.design import Command
    window.doc.checkpoint()
    window.des.obj("Box1").history.append(Command.new("Move", Vector="1mm,0mm,0mm"))
    window.doc.commit("model")
    seen = {}

    def work():
        dlg = QApplication.activeModalWidget()
        _type(dlg.grid, "Vector", "2mm,0mm,0mm")
        _click(dlg, QDialogButtonBox.Apply)
        seen["applied"] = window.des.obj("Box1").history[1].props["Vector"], dlg.isVisible()
        _click(dlg, QDialogButtonBox.Cancel)

    QTimer.singleShot(200, work)
    window.edit_command("Box1", 1)
    assert seen == {"applied": ("2mm,0mm,0mm", True)}


def test_apply_follows_a_rename(window):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QDialogButtonBox

    def work():
        dlg = QApplication.activeModalWidget()
        _type(dlg.attr, "Name", "Patch")
        _click(dlg, QDialogButtonBox.Apply)
        _type(dlg.cmd, "XSize", "20mm")
        _click(dlg, QDialogButtonBox.Ok)

    QTimer.singleShot(200, work)
    window.edit_object_dialog("Box1")
    assert window.des.obj("Patch").history[0].props["XSize"] == "20mm"
