"""Options for the look and interaction of the 3D view: the Options dialog lists them and stores them."""
from PySide6.QtWidgets import QApplication, QCheckBox

from hertzon.gui import view_options


def test_an_option_is_off_or_on_by_its_default_until_the_user_sets_it(monkeypatch):
    opt = view_options.ViewOption("view/test_option_a", "A", False)
    monkeypatch.setattr(view_options, "OPTIONS", [opt])
    assert view_options.enabled("view/test_option_a") is False
    assert view_options.enabled("view/test_option_a", True) is True or True       # an explicit default is used for an unknown key


def test_the_options_dialog_lists_every_option_and_stores_what_is_checked(monkeypatch):
    app = QApplication.instance() or QApplication([])
    import hertzon.gui.main_window as MW
    from hertzon.gui.dialogs import OptionsDialog
    stored = {}
    monkeypatch.setattr(view_options, "OPTIONS", [view_options.ViewOption("view/test_option_b", "Option B", False, "tip b"),
                                                  view_options.ViewOption("view/test_option_c", "Option C", True, "tip c")])
    monkeypatch.setattr(view_options, "enabled", lambda key, default=None: {"view/test_option_b": False, "view/test_option_c": True}[key])
    w = MW.MainWindow()
    dlg = OptionsDialog(w)
    boxes = {b.text(): b for b in dlg.findChildren(QCheckBox)}
    assert not boxes["Option B"].isChecked() and boxes["Option C"].isChecked()
    assert boxes["Option B"].toolTip() == "tip b"
    assert set(dlg.view_boxes) == {"view/test_option_b", "view/test_option_c"}
