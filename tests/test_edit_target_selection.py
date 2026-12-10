"""Editing a body acts on that body (#729): a right click or a double click in the model view selects the body under
the cursor first, and a command picked in the model tree makes its object the selection."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # an xcb QApplication breaks the focus of later tests
from PySide6.QtWidgets import QApplication


def _window(monkeypatch):
    app = QApplication.instance() or QApplication([])
    from hertzon.gui.main_window import MainWindow
    w = MainWindow()
    monkeypatch.setattr(w, "maybe_save", lambda *a, **k: True)
    w.show()
    d = w.doc.design
    d.add_object("CreateBox", "BodyA", Position="0,0,0", XSize="1", YSize="1", ZSize="1")
    d.add_object("CreateBox", "BodyB", Position="2,0,0", XSize="1", YSize="1", ZSize="1")
    w.doc.commit("model")
    app.processEvents()
    return app, w


def _under_cursor(monkeypatch, w, name):
    from hertzon.gui.doc import Pick
    seen = []

    def pick(pos, cycle=True):
        seen.append(cycle)
        return [Pick(name)] if name else []
    monkeypatch.setattr(w.view, "pick", pick)
    monkeypatch.setattr(w.view, "_event_pos", lambda: (40, 40))
    return seen


def test_a_right_click_selects_the_body_under_the_cursor_before_the_menu(monkeypatch):
    app, w = _window(monkeypatch)
    from hertzon.gui.doc import Pick
    try:
        menus = []
        monkeypatch.setattr(w, "_view_context", lambda pos: menus.append(list(w.doc.selected_objects())))
        w.view.contextMenuRequested.disconnect()
        w.view.contextMenuRequested.connect(w._view_context)
        w.doc.select([Pick("BodyA")])
        seen = _under_cursor(monkeypatch, w, "BodyB")
        w.view._rpress_pos = (40, 40)
        w.view._on_right_release(None, None)
        assert menus == [["BodyB"]]
        assert w.props.target == ("object", "BodyB")
        assert seen == [False]                       # a right click does not step to the body behind
        assert w.doc.selected_objects() == ["BodyB"]
        # a right click on a body of the selection keeps the whole selection (several bodies)
        w.doc.select([Pick("BodyA"), Pick("BodyB")])
        w.view._rpress_pos = (40, 40)
        w.view._on_right_release(None, None)
        assert sorted(menus[-1]) == ["BodyA", "BodyB"]
        # a right click into empty space keeps the selection
        _under_cursor(monkeypatch, w, None)
        w.doc.select([Pick("BodyA")])
        w.view._rpress_pos = (40, 40)
        w.view._on_right_release(None, None)
        assert menus[-1] == ["BodyA"]
    finally:
        w.close()


def test_a_double_click_edits_the_body_under_the_cursor(monkeypatch):
    app, w = _window(monkeypatch)
    from hertzon.gui.doc import Pick
    try:
        edited = []
        monkeypatch.setattr(w, "edit_object_dialog", lambda name: edited.append(name))
        w.doc.select([Pick("BodyA")])
        seen = _under_cursor(monkeypatch, w, "BodyB")
        for _ in range(2):
            w.view._press_pos = (40, 40)
            w.view._on_left_release(None, None)
        assert edited == ["BodyB"]
        assert w.doc.selected_objects() == ["BodyB"]
        assert seen == [True, False]                 # the second click does not step to the body behind
    finally:
        w.close()


def test_a_command_picked_in_the_tree_makes_its_object_the_selection(monkeypatch):
    app, w = _window(monkeypatch)
    from hertzon.gui.doc import Pick
    from hertzon.gui.trees import ROLE
    from PySide6.QtWidgets import QTreeWidgetItemIterator
    try:
        w.doc.select([Pick("BodyA")])

        def command_item(obj):
            it = QTreeWidgetItemIterator(w.model_tree)
            while it.value():
                d = it.value().data(0, ROLE)
                if d and d[0] == "command" and d[1] == obj:
                    return it.value()
                it += 1
        w.model_tree.clearSelection()
        command_item("BodyB").setSelected(True)
        app.processEvents()
        assert w.doc.selected_objects() == ["BodyB"]
        assert w.props.target == ("object", "BodyB")
        assert command_item("BodyB").isSelected()   # the command stays highlighted in the tree
        # an edit of the command in the Properties panel stays on BodyB
        grid = w.props.tabs.widget(0)
        grid.changed.emit("XSize", "1.5")
        app.processEvents()
        assert w.des.obj("BodyB").history[0].props["XSize"] == "1.5"
        assert w.des.obj("BodyA").history[0].props["XSize"] == "1"
        assert w.doc.selected_objects() == ["BodyB"]
        sel = [it.data(0, ROLE) for it in w.model_tree.selectedItems()]
        assert ("object", "BodyA") not in sel
    finally:
        w.close()
