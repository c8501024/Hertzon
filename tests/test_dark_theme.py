"""The dark theme (#757): colours are those of the light theme unless the dark one is in use."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from hertzon.gui import theme  # noqa: E402


def _light(colour: str) -> float:
    return theme._hls(colour)[1]


def test_light_theme_changes_nothing():
    assert not theme.dark
    for f in (theme.ink, theme.paper, theme.line):
        assert f("#1f2633") == "#1f2633" and f("#ffffff") == "#ffffff"
    assert theme.css(theme.STYLE) == theme.STYLE


def test_dark_colours_by_property(monkeypatch):
    monkeypatch.setattr(theme, "dark", True)
    assert _light(theme.ink("#1f2633")) > 0.7 and theme.ink("#ffffff") == "#ffffff"
    assert _light(theme.paper("#ffffff")) < 0.2 and theme.paper("#14213a") == "#14213a"
    sheet = theme.css("QLabel::item:selected { color: #1f2633; background: white; border: 1px solid #e2e5ea; }")
    text, back, border = [sheet.split(f"{name}: ")[1].split(";")[0] for name in ("color", "background", "border")]
    assert _light(text) > 0.7 and _light(back) < 0.2 and 0.2 < _light(border.split()[-1]) < 0.35
    assert "QLabel::item:selected {" in sheet


@pytest.fixture()
def restore_theme():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    palette, sheet = app.palette(), app.styleSheet()
    yield app
    theme.dark = False
    scheme = getattr(app.styleHints(), "unsetColorScheme", None)
    if scheme is not None:
        scheme()
    app.setPalette(palette)
    app.setStyleSheet(sheet)


@pytest.mark.parametrize("mode, system_dark, dark", [
    ("light", True, False), ("dark", False, True), ("system", True, True), ("system", False, False)])
def test_apply_follows_the_choice(restore_theme, monkeypatch, mode, system_dark, dark):
    from PySide6.QtGui import QPalette
    app = restore_theme
    monkeypatch.setattr(theme, "system_is_dark", lambda _app: system_dark)
    theme.apply(app, mode)
    assert theme.dark is dark
    assert (app.palette().color(QPalette.Window).lightness() < 128) is dark
    assert (app.palette().color(QPalette.Text).lightness() > 128) is dark


def test_options_store_the_theme(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from hertzon.gui import dialogs
    from hertzon.gui.main_window import MainWindow
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    w = MainWindow()
    try:
        w.settings = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
        dlg = dialogs.OptionsDialog(w, w)
        assert dlg.theme.currentText() == "Light"
        dlg.theme.setCurrentText("Same as system")
        dlg.apply()
        assert w.settings.value(theme.SETTING) == "system"
        assert dialogs.OptionsDialog(w, w).theme.currentText() == "Same as system"
    finally:
        app.processEvents()
        monkeypatch.setattr(w, "maybe_save", lambda *a, **k: True)
        w.close()


def test_dark_icons_are_light_lines(monkeypatch):
    from hertzon.gui import icons
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])  # noqa: F841

    def brightest():
        icons.icon.cache_clear()
        image = icons.icon("line").pixmap(64, 64).toImage()
        return max(image.pixelColor(x, y).lightness() for x in range(image.width()) for y in range(image.height())
                   if image.pixelColor(x, y).alpha() > 200)

    light = brightest()
    monkeypatch.setattr(theme, "dark", True)
    try:
        assert brightest() > 180 > light
    finally:
        icons.icon.cache_clear()
