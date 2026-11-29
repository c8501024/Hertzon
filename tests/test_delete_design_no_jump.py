"""Deleting a design does not jump to the first design and open it."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # an xcb QApplication breaks the focus of later tests
from PySide6.QtWidgets import QApplication, QMessageBox


def _window(monkeypatch, n=4):
    QApplication.instance() or QApplication([])
    import hertzon.gui.main_window as MW
    monkeypatch.setattr(MW.QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    w = MW.MainWindow()
    w.msgs.add = lambda *a, **k: None
    while len(w.doc.project.designs) < n:
        w.copy_design()
    return w, [d.name for d in w.doc.project.designs]


def test_deleting_another_design_keeps_the_open_design(monkeypatch):
    w, names = _window(monkeypatch)
    w._open_design(names[2])
    closed = []
    monkeypatch.setattr(w, "_close_reports", lambda: closed.append(1))
    w.delete_design(names[1])
    assert [d.name for d in w.doc.project.designs] == [names[0], names[2], names[3]]
    assert w.doc.design_name == names[2]
    assert not closed                                           # its reports stay open
    w.doc.undo()
    assert [d.name for d in w.doc.project.designs] == names


def test_deleting_the_open_design_shows_its_neighbour_not_the_first(monkeypatch):
    w, names = _window(monkeypatch)
    w._open_design(names[2])
    w.view._first_fit = False
    w.delete_design()
    assert w.doc.design_name == names[3]                        # the next one, not names[0]
    assert w.view._first_fit is False                           # the camera stays
    w.delete_design()                                           # the last one: its previous neighbour
    assert w.doc.design_name == names[1]


def test_right_click_on_another_design_does_not_open_it(monkeypatch):
    w, names = _window(monkeypatch, 3)
    w._open_design(names[0])
    tree = w.project_tree
    seen = []
    monkeypatch.setattr(tree, "contextRequested", type("S", (), {"emit": lambda self, d, p: seen.append(d)})())
    from hertzon.gui.trees import ROLE
    root = tree.topLevelItem(0)
    it = next(root.child(i) for i in range(root.childCount()) if root.child(i).data(0, ROLE) == ("design", names[2]))
    tree.scrollToItem(it)
    tree._ctx(tree.visualItemRect(it).center())
    assert seen and seen[0] == ("design", names[2])
    assert w.doc.design_name == names[0]
