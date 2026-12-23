"""Colours of the 3D view (#757): selection and background chosen in Tools > Options."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture()
def view():
    from hertzon.gui.doc import Document
    from hertzon.gui.viewer import ModelerView
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    v = ModelerView(Document())
    yield v
    app.processEvents()
    v.close()


def test_defaults_unchanged(view):
    from hertzon.gui.viewer import APPEARANCE, HIGHLIGHT
    assert view.colors == APPEARANCE
    assert view._highlight_color("nothing") == HIGHLIGHT


def test_chosen_colours_are_used(view):
    from hertzon.gui.viewer import APPEARANCE
    view.set_appearance({"selection": "#00ff00", "bg_bottom": "#101010", "bg_top": "#303030", "outline": ""})
    assert view._highlight_color("nothing") == "#00ff00"
    assert view.colors["outline"] == APPEARANCE["outline"]           # empty: the default
    assert view.plotter.background_color.hex_rgb == "#101010"
    assert view.scale_bar.labels[0].GetTextProperty().GetColor() == (1.0, 1.0, 1.0)
    view.set_appearance({})
    assert view.colors == APPEARANCE
    assert view.scale_bar.labels[0].GetTextProperty().GetColor() == (0.0, 0.0, 0.0)


def test_options_dialog_stores_and_resets(view, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from hertzon.gui import dialogs
    from hertzon.gui.main_window import MainWindow
    from hertzon.gui.viewer import APPEARANCE
    w = MainWindow()
    try:
        w.settings = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
        dlg = dialogs.OptionsDialog(w, w)
        dlg._set_colors(dlg.colors | {"selection": "#ff00ff"})
        dlg.apply()
        assert w.settings.value("appearance/selection") == "#ff00ff" and w.view.colors["selection"] == "#ff00ff"
        dlg = dialogs.OptionsDialog(w, w)
        dlg._set_colors(dict(APPEARANCE))
        dlg.apply()
        assert not w.settings.contains("appearance/selection") and w.view.colors == APPEARANCE
    finally:
        monkeypatch.setattr(w, "maybe_save", lambda *a, **k: True)
        w.close()
        w.deleteLater()
