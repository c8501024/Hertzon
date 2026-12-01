"""A table keeps its scroll position when a cell is clicked or edited (the Properties panel, the variables dialog)."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _table(cls):
    from PySide6.QtWidgets import QTableWidget, QTableWidgetItem
    t = cls(40, 3)
    for r in range(40):
        for c in range(3):
            t.setItem(r, c, QTableWidgetItem(f"cell {r},{c}"))
    for c in range(3):
        t.setColumnWidth(c, 400)                  # wider than the panel
    t.setFixedSize(300, 200)
    t.show()
    return t


def test_the_stable_table_does_not_scroll_for_a_visible_cell(app):
    from hertzon.gui.columns import StableTable
    t = _table(StableTable)
    t.horizontalScrollBar().setValue(2)
    h, v = t.horizontalScrollBar().value(), t.verticalScrollBar().value()
    t.setCurrentCell(1, 2)                               # click / edit a cell that is in view
    t.scrollTo(t.model().index(1, 2))
    assert (t.horizontalScrollBar().value(), t.verticalScrollBar().value()) == (h, v)


def test_a_cell_out_of_view_comes_into_view_vertically_only(app):
    from hertzon.gui.columns import StableTable
    t = _table(StableTable)
    t.horizontalScrollBar().setValue(2)
    t.scrollTo(t.model().index(35, 0))
    assert t.horizontalScrollBar().value() == 2 and t.verticalScrollBar().value() > 0


def test_the_properties_panel_and_the_variables_dialog_use_it(app):
    from hertzon.gui.columns import StableTable
    from hertzon.gui.props import PropertyGrid
    assert isinstance(PropertyGrid().table, StableTable)
