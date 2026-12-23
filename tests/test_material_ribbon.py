"""The material list of the ribbon (Draw > Material, under Model / Non Model): opening it lists the materials of
the project (#755) with the material for new objects selected, and "Material Library..." for all others;
picking one is used for new objects."""
import os


def _app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_material_list_opens_with_the_project_materials(monkeypatch):
    app = _app()  # noqa: F841
    from hertzon.gui.main_window import MainWindow
    from hertzon.model.materials import Material
    w = MainWindow()
    try:
        w.doc.project.materials.append(Material("my_substrate", permittivity="3.3"))
        cb = w.mat_combo
        assert cb.currentText() == "vacuum"
        cb.showPopup()
        cb.hidePopup()
        names = [cb.itemText(i) for i in range(cb.count())]
        assert {"vacuum", "copper", "my_substrate"} <= set(names), names
        assert "FR4_epoxy" not in names and names[-1] == "Material Library...", names
        assert cb.currentText() == "vacuum"            # still selected, not blank
        cb.setCurrentText("my_substrate")
        assert w.new_material == "my_substrate"
        cb.showPopup()                                  # opened again: the choice stays
        cb.hidePopup()
        assert cb.currentText() == "my_substrate" and w.new_material == "my_substrate"

        from hertzon.gui import dialogs
        monkeypatch.setattr(dialogs.MaterialList, "pick", lambda self, cur, parent=None: "FR4_epoxy")
        cb.setCurrentText("Material Library...")        # picked in the library: used for new objects
        assert cb.currentText() == "FR4_epoxy" and w.new_material == "FR4_epoxy"
        monkeypatch.setattr(dialogs.MaterialList, "pick", lambda self, cur, parent=None: None)
        cb.setCurrentText("Material Library...")        # cancelled: unchanged
        assert cb.currentText() == "FR4_epoxy" and w.new_material == "FR4_epoxy"
    finally:
        w.close()
        w.deleteLater()
