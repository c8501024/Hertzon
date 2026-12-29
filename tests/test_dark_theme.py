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


def _drawn(widget) -> set[str]:
    """The colours of a widget as it is drawn."""
    import numpy as np
    from PySide6.QtGui import QImage
    image = widget.grab().toImage().convertToFormat(QImage.Format_RGB32)
    return {f"#{c & 0xffffff:06x}" for c in np.unique(np.frombuffer(image.constBits(), np.uint32)).tolist()}


@pytest.mark.parametrize("mode, system_dark", [("light", False), ("light", True), ("dark", False), ("system", True)])
def test_what_is_locked_looks_locked(restore_theme, monkeypatch, mode, system_dark):
    """Fields, buttons, tabs, rows and menu entries that cannot be used now are grey on both themes; the light one drew
    them like all others."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPalette
    from hertzon.gui.ribbon import Ribbon
    app = restore_theme
    monkeypatch.setattr(theme, "system_is_dark", lambda _app: system_dark)
    theme.apply(app, mode)
    around = app.palette().color(QPalette.Window).name()
    grey, text = theme.locked(), {app.palette().color(QPalette.Active, QPalette.Text).name(), theme.ink(theme.INK)}

    field, combo, spin, main = (QtWidgets.QLineEdit("HH"), QtWidgets.QComboBox(), QtWidgets.QSpinBox(),
                                QtWidgets.QPushButton("HH"))
    combo.addItem("HH")
    spin.setValue(11)
    main.setStyleSheet(theme.primary_button())
    tabs, table, row = QtWidgets.QTabBar(), QtWidgets.QTableWidget(1, 1), QtWidgets.QTableWidgetItem("HH")
    tabs.addTab("HH")
    tabs.addTab("HH")
    table.setItem(0, 0, row)
    menu, ribbon = QtWidgets.QMenu(), Ribbon()
    entry = menu.addAction("HH")
    group = ribbon.page("Model").group("Material")
    plain = [field, combo, spin, QtWidgets.QCheckBox("HH"), QtWidgets.QRadioButton("HH"), QtWidgets.QPushButton("HH")]
    window = QtWidgets.QWidget()
    column = QtWidgets.QVBoxLayout(window)
    for w in (*plain, main, tabs, table, ribbon):
        column.addWidget(w)
    plain += [group.large("HH", "materials"), group.small("HH", None)]
    everything = [*plain, main, tabs, table, menu]
    font = app.font()
    font.setPixelSize(40)               # strokes wide enough to show the plain colour of the text
    font.setBold(True)
    for w in everything:
        w.setFont(font)
    window.show()
    app.processEvents()

    free = {w: _drawn(w) for w in everything}
    for w in (*plain, main):
        w.setEnabled(False)
    tabs.setTabEnabled(1, False)
    row.setFlags(Qt.NoItemFlags)
    entry.setEnabled(False)
    locked = {w: _drawn(w) for w in everything}
    for w in everything:
        assert grey in locked[w] and grey not in free[w], w
    for w in plain:
        assert text & free[w] and not text & locked[w], w
    assert around in locked[field]      # a locked field has the colour of the window around it
    assert theme.GOLD in free[main] and not {theme.GOLD, "#ffffff"} & locked[main]


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_separators_of_the_ribbon_are_faint(restore_theme, mode):
    from hertzon.gui.ribbon import Ribbon
    theme.apply(restore_theme, mode)
    ribbon = Ribbon()
    page = ribbon.page("Draw")
    page.group("File")
    separator = page.group("Edit").separator
    separator.resize(3, 60)
    shades = sorted(_light(c) for c in _drawn(separator))
    assert 0 < shades[-1] - shades[0] < 0.25


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_empty_properties_panel_looks_like_the_other_panels(restore_theme, mode):
    """With nothing selected the panel has the colour of a list; Qt's empty tab widget has that of a button."""
    from PySide6.QtGui import QPalette
    from hertzon.gui.doc import Document
    from hertzon.gui.panels import PropertiesPanel
    theme.apply(restore_theme, mode)
    doc = Document()
    d = doc.design
    d.add_object("CreateBox", "Box1", Position="0,0,0", XSize="1mm", YSize="1mm", ZSize="1mm", material="vacuum")
    panel = PropertiesPanel(doc)
    panel.resize(300, 300)
    panel.show()

    def middle():
        restore_theme.processEvents()
        return panel.grab().toImage().pixelColor(150, 200).name()
    base = restore_theme.palette().color(QPalette.Base).name()
    assert not panel.tabs.isVisible() and middle() == base
    panel.show_object("Box1")
    restore_theme.processEvents()
    assert panel.tabs.isVisible() and panel.tabs.count() and not panel.tabs.empty.isVisible()
    panel.clear()
    assert not panel.tabs.isVisible() and middle() == base


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_empty_check_boxes_can_be_seen(restore_theme, mode):
    """In dialogs, as table cells and as items of a table: the outline differs from the list behind it. The empty end
    of the header stays as it was."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPalette
    app = restore_theme
    theme.apply(app, mode)
    table = QtWidgets.QTableWidget(2, 2)
    item = QtWidgets.QTableWidgetItem("")
    item.setCheckState(Qt.Unchecked)
    table.setItem(0, 0, item)
    table.setCellWidget(0, 1, QtWidgets.QCheckBox())
    single = QtWidgets.QCheckBox()
    table.resize(420, 200)
    base = app.palette().color(QPalette.Base).lightness()
    for w in (table, single):
        w.show()
    app.processEvents()

    def contrast(widget, x, y, width, height):
        image = widget.grab().toImage()
        return max(abs(image.pixelColor(i, j).lightness() - base) for i in range(x, x + width) for j in range(y, y + height))
    view = table.viewport()
    for column in (0, 1):
        r = table.visualRect(table.model().index(0, column))
        assert contrast(view, r.x() + 2, r.y() + 2, 24, r.height() - 6) > 40
    assert contrast(single, 0, 0, single.width(), single.height()) > 40
    header = table.horizontalHeader().viewport().grab().toImage()
    end = header.pixelColor(header.width() - 5, header.height() // 2).lightness()
    assert abs(end - app.palette().color(QPalette.Window).lightness()) < 12
    for w in (table, single):
        w.close()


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


@pytest.fixture
def window(tmp_path):
    from PySide6.QtCore import QSettings
    from hertzon.gui.main_window import MainWindow
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    w = MainWindow()
    w.settings = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    yield w
    app.processEvents()
    w.maybe_save = lambda *a, **k: True
    w.close()


def test_restart_is_asked_only_when_the_look_changes(window, monkeypatch):
    from hertzon.gui import dialogs
    monkeypatch.setattr(theme, "system_dark", False)

    def choose(name):
        dlg = dialogs.OptionsDialog(window, window)
        dlg.theme.setCurrentText(name)
        dlg.apply()
        return dlg.restart_for_theme

    assert choose("Light") == ""
    assert choose("Same as system") == ""      # the system is light: nothing would change
    assert choose("Dark") == "Dark"
    assert choose("Dark") == ""                # asked once, not with every OK
    assert choose("Light") == ""               # back to what is shown


@pytest.mark.parametrize("button, busy, restarts", [("Restart Now", False, True), ("Later", False, False),
                                                    ("OK", True, False)])
def test_offer_restart(window, monkeypatch, button, busy, restarts):
    shown, done = [], []

    def exec_(box):
        shown.append([b.text().replace("&", "") for b in box.buttons()])
        next(b for b in box.buttons() if b.text().replace("&", "") == button).click()

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", exec_)
    monkeypatch.setattr(window, "restart_hertzon", lambda: done.append(True))
    if busy:
        monkeypatch.setattr(window, "_busy_with", lambda: "An analysis is running")
    window.offer_restart("Dark")
    assert bool(done) is restarts
    assert sorted(shown[0]) == (["OK"] if busy else ["Later", "Restart Now"])


def test_restart_starts_again_only_when_the_window_closed(window, monkeypatch, tmp_path):
    from hertzon.gui import restart
    started = []
    monkeypatch.setattr(restart, "start", started.append)
    monkeypatch.setattr(QtWidgets.QApplication, "quit", lambda: None)
    window.doc.project.path = str(tmp_path / "antenna.hzn")
    monkeypatch.setattr(window, "maybe_save", lambda: False)       # Cancel in the question to save
    window.restart_hertzon()
    assert started == []
    monkeypatch.setattr(window, "maybe_save", lambda: True)
    window.restart_hertzon()
    assert started == [[str((tmp_path / "antenna.hzn").resolve())]]


def test_restart_command(tmp_path):
    from hertzon.gui import restart
    own = [sys.executable, "-m", "hertzon", "a.hzn"]
    assert restart.command(["a.hzn"], "linux", tmp_path, {}) == own
    (tmp_path / "Hertzon.exe").write_bytes(b"")
    assert restart.command(["a.hzn"], "win32", tmp_path, {}) == own          # a source folder, not set up
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "hertzon_installed.txt").write_text("ok")
    assert restart.command(["a.hzn"], "win32", tmp_path, {}) == [str(tmp_path / "Hertzon.exe"), "a.hzn"]
    bundle = {"__CFBundleIdentifier": restart.MAC_BUNDLE}
    assert restart.command(["a.hzn"], "darwin", tmp_path, bundle)[:4] == ["open", "-n", "-b", restart.MAC_BUNDLE]
    assert restart.command(["a.hzn"], "darwin", tmp_path, {}) == own         # started from a terminal


@pytest.fixture
def dark_plots(monkeypatch):
    matplotlib = pytest.importorskip("matplotlib")
    before = matplotlib.rcParams.copy()
    monkeypatch.setattr(theme, "dark", True)
    theme.style_plots()
    yield matplotlib
    theme.dark = False
    theme.style_plots()
    assert matplotlib.rcParams["figure.facecolor"] == before["figure.facecolor"]
    assert matplotlib.rcParams["axes.prop_cycle"] == before["axes.prop_cycle"]


def _corner(path):
    from PySide6.QtGui import QImage
    return QImage(str(path)).pixelColor(3, 3).lightness()


def test_plots_are_dark_and_export_as_shown_or_white(dark_plots, tmp_path):
    import numpy as np
    from matplotlib.colors import to_hex
    from test_solved_points_plot import _window

    w, _, _ = _window(tmp_path, lambda f: f)
    try:
        ax = w.fig.axes[0]
        assert to_hex(w.fig.get_facecolor()) == theme.PLOT_DARK_BG == to_hex(ax.get_facecolor())
        assert to_hex(ax.get_lines()[0].get_color()) == theme.PLOT_CYCLE[0]
        ax.set_xlim(2.2, 2.6)                                   # zoomed in: the export keeps the view
        w.export_to(str(tmp_path / "shown.png"))
        assert _corner(tmp_path / "shown.png") < 60              # what you see is what you get

        drawn = []
        save = w.fig.savefig

        def savefig(*a, **k):
            drawn.append((w.fig.axes[0].get_xlim(), to_hex(w.fig.axes[0].get_lines()[0].get_color())))
            save(*a, **k)

        w.fig.savefig = savefig
        from hertzon.gui.figure_export import WHITE, Choice, SavePlotDialog
        dlg = SavePlotDialog(w, theme.dark)
        assert dlg.choice() == Choice()                          # it opens with the plot as on screen
        dlg.background.setCurrentText(WHITE)
        assert dlg.choice().white
        w.save_picture(str(tmp_path / "white.png"), dlg.choice())
        assert _corner(tmp_path / "white.png") > 240
        light = theme._plot_light["axes.prop_cycle"].by_key()["color"][0]
        assert np.allclose(drawn[0][0], (2.2, 2.6)) and to_hex(drawn[0][1]) == to_hex(light)   # as on the light theme

        ax = w.fig.axes[0]                                       # the window is dark again, as zoomed
        assert theme.dark and to_hex(w.fig.get_facecolor()) == theme.PLOT_DARK_BG == to_hex(ax.get_facecolor())
        assert np.allclose(ax.get_xlim(), (2.2, 2.6))

        w.copy_image(white=True)
        image = QtWidgets.QApplication.clipboard().image()
        assert image.pixelColor(3, 3).lightness() > 240
        w.copy_image()
        assert QtWidgets.QApplication.clipboard().image().pixelColor(3, 3).lightness() < 60
    finally:
        w.close()


def test_light_theme_keeps_matplotlib_as_it_is():
    matplotlib = pytest.importorskip("matplotlib")
    before = dict(matplotlib.rcParams)
    theme.style_plots()
    with theme.light_plots():
        pass
    assert dict(matplotlib.rcParams) == before and not theme.dark


def test_material_library_does_not_restyle_plots():
    """emsutil sets matplotlib's colours on import; in a fresh process they stay as they were."""
    import subprocess
    code = ("import matplotlib\n"
            "from hertzon.model import materials\n"
            "before = matplotlib.rcParams['axes.facecolor'], str(matplotlib.rcParams['axes.prop_cycle'])\n"
            "materials.emerge_object('FR4')\n"
            "import sys; assert 'emsutil' in sys.modules\n"
            "assert before == (matplotlib.rcParams['axes.facecolor'], str(matplotlib.rcParams['axes.prop_cycle']))\n")
    pytest.importorskip("emsutil")
    done = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-2000:]
