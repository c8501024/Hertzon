"""Selecting an object shows only its creation command; a subcommand shows itself."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_object_hides_subcommand_tabs():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from hertzon.gui.doc import Document
    from hertzon.gui.panels import PropertiesPanel
    from hertzon.model.design import Project, Command
    p = Project()
    d = p.designs[0]
    o = d.add_object("CreateBox", name="Box1")
    o.history.append(Command("Unite", {}))
    o.history.append(Command("Unite", {}))
    panel = PropertiesPanel(Document(p))

    def tabs():
        return [panel.tabs.tabText(i) for i in range(panel.tabs.count())]

    panel.show_object("Box1")
    assert tabs() == ["Command: CreateBox", "Attribute"]
    panel.show_object("Box1", 2)
    assert tabs() == ["Unite", "Attribute"]
    panel.show_object("Box1", 0)
    assert tabs() == ["Command: CreateBox", "Attribute"]
