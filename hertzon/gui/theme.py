"""Hertzon look: flat, with a navy menu bar and a gold accent, in a light and a dark theme. Only colours and a few
frames change; layout, menus and workflow stay as they are.

The colours in the code are those of the light theme. On the dark theme ink(), paper(), line() and css() give their
dark counterparts; on the light theme they give the colour back unchanged. The theme is chosen in
Tools > Options > General and is fixed for a run of Hertzon (apply(), at the start)."""
from __future__ import annotations

import colorsys
import contextlib
import re
import sys

NAVY = "#14213a"
GOLD = "#c9952f"
GOLD_BG = "#f6e7c8"
INK = "#1f2633"
MUTED = "#6b7385"
LINE = "#e2e5ea"
WINDOW = "#f4f5f7"
LOCKED = ("#8a909c", "#6d7482")     # text of what cannot be used now: (light, dark)
# which model a circuit block uses: full-wave FEM in cobalt blue (the complement of the gold), the circuit model in
# brick red; switched automatically (dashed, gold mark) or not usable (grey, crimson mark)
MODEL_FEM, MODEL_FEM_BG = "#2f6db5", "#e3ecf8"
MODEL_CIRCUIT, MODEL_CIRCUIT_BG = "#c4473a", "#f8e4e1"
MODEL_NONE, MODEL_NONE_BG = "#8a909c", "#eef0f3"
MODEL_ERROR = "#a3123a"

SETTING = "appearance/theme"
CHOICES = {"Light": "light", "Dark": "dark", "Same as system": "system"}
DEFAULT = "light"

dark = False        # the theme of this run
system_dark = False  # the colour scheme of the system at the start


def _hls(colour: str) -> tuple[float, float, float, float]:
    """Hue, lightness, saturation and chroma of "#rgb", "#rrggbb", "white" or "black"."""
    c = {"white": "#ffffff", "black": "#000000"}.get(colour.lower(), colour).lstrip("#")
    if len(c) == 3:
        c = "".join(2 * ch for ch in c)
    rgb = [int(c[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return (*colorsys.rgb_to_hls(*rgb), max(rgb) - min(rgb))


def _hex(h: float, lum: float, s: float) -> str:
    return "#" + "".join(f"{round(255 * v):02x}" for v in colorsys.hls_to_rgb(h, lum, s))


def ink(colour: str) -> str:
    """Text or line colour: a dark one becomes light on the dark theme (white text on a colour stays)."""
    if not dark:
        return colour
    h, lum, s, _ = _hls(colour)
    return colour if lum >= 0.65 else _hex(h, 0.9 - 0.55 * lum, s)


def paper(colour: str) -> str:
    """Surface colour: a light one becomes dark on the dark theme, a tint keeps some of its colour."""
    if not dark:
        return colour
    h, lum, s, chroma = _hls(colour)
    if lum < 0.7:
        return colour
    return _hex(h, min(0.13 + 0.9 * (1 - lum), 0.3), min(s, 0.45 if chroma > 0.08 else 0.12))


def line(colour: str) -> str:
    """Border or separator: a pale one becomes a dim one on the dark theme."""
    if not dark:
        return colour
    h, lum, s, chroma = _hls(colour)
    if lum < 0.6:
        return colour
    return _hex(h, 0.24 + 0.3 * (1 - lum), min(s, 0.45 if chroma > 0.08 else 0.12))


def locked() -> str:
    """Text colour of what cannot be used now, for style sheets that set their own text colour."""
    return LOCKED[dark]


_DECLARATION = re.compile(r"(?<![\w-])((?:selection-|alternate-)?background(?:-color)?|selection-color|color|"
                          r"gridline-color|border(?:-(?:top|bottom|left|right))?(?:-color)?)(\s*:\s*)([^;{}\"']+)")
_COLOUR = re.compile(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b|\bwhite\b|\bblack\b")


def css(sheet: str) -> str:
    """A style sheet (or rich text with style attributes) in the colours of the theme: by property, text is made
    light, backgrounds dark and borders dim."""
    if not dark:
        return sheet

    def declaration(m: re.Match) -> str:
        name = m.group(1)
        f = line if name.startswith(("border", "gridline")) else paper if "background" in name else ink
        return name + m.group(2) + _COLOUR.sub(lambda c: f(c.group()), m.group(3))

    return _DECLARATION.sub(declaration, sheet)


def primary_button() -> str:
    """Style sheet for the one main button of a window (Create, Next): gold, and grey while it is locked."""
    return css(f"QPushButton {{ background: {GOLD}; color: #ffffff; font-weight: 600; border: 1px solid #b2822a; "
               "border-radius: 4px; padding: 5px 16px; }"
               "QPushButton:disabled { background: #eef0f3; border-color: #d9dce2; }"
               ) + f"QPushButton:disabled {{ color: {locked()}; }}"


# ---- matplotlib plots ----------------------------------------------------------------------------
# matplotlib's colour cycle, lighter, so that the curves stand out on the dark background
PLOT_CYCLE = ("#55a8e2", "#ff9f4a", "#56c456", "#ff6b6b", "#b99be0", "#c9a093", "#f29bd3", "#b4b4b4",
              "#d4d54a", "#45d3e3")
PLOT_DARK_BG = "#1c1f25"            # "Base" of the dark palette
_plot_light: dict | None = None     # matplotlib's settings before the dark ones replaced them


def _plot_dark() -> dict:
    from cycler import cycler
    base, text = PLOT_DARK_BG, "#dfe3ea"         # background and "Text" of the dark palette
    style = {"figure.facecolor": base, "figure.edgecolor": base, "axes.facecolor": base,
             "axes.edgecolor": "#8b93a3", "axes.labelcolor": text, "text.color": text, "xtick.color": "#b9c0cc",
             "ytick.color": "#b9c0cc", "grid.color": "#8b93a3", "legend.facecolor": "inherit",
             "legend.edgecolor": "#4a5160", "patch.edgecolor": text, "axes.prop_cycle": cycler(color=PLOT_CYCLE)}
    for axis in "xyz":
        style[f"axes3d.{axis}axis.panecolor"] = "#262a31"
    return style


def style_plots() -> None:
    """matplotlib in the colours of the theme: dark backgrounds, light text and lighter curves on the dark one.
    Applies to figures and axes made from then on."""
    global _plot_light
    if not dark and _plot_light is None:
        return
    import matplotlib
    style = _plot_dark()
    if _plot_light is None:
        _plot_light = {k: matplotlib.rcParams[k] for k in style if k in matplotlib.rcParams}
    if dark:
        matplotlib.rcParams.update({k: v for k, v in style.items() if k in matplotlib.rcParams})
    else:
        matplotlib.rcParams.update(_plot_light)


@contextlib.contextmanager
def light_plots():
    """The light colours while something is drawn for an export with a white background."""
    global dark
    was = dark
    dark = False
    style_plots()
    try:
        yield
    finally:
        dark = was
        style_plots()


def painter(p):
    """p for code that paints with the colours of the light theme: on the dark theme a stand-in for the QPainter
    that draws its pens and brushes in the dark ones."""
    return _DarkPainter(p) if dark else p


def raw(p):
    """The QPainter itself, for Qt functions that take one."""
    return getattr(p, "_painter", p)


class _DarkPainter:
    def __init__(self, p):
        self._painter = p

    def __getattr__(self, name):
        return getattr(self._painter, name)

    @staticmethod
    def _colour(colour, stroke: bool):
        from PySide6.QtGui import QColor
        name = colour.name()
        lum = _hls(name)[1]
        if stroke:                 # white stays (text on a colour); pale borders dim, dark lines and text light
            new = name if name == "#ffffff" else line(name) if lum >= 0.75 else ink(name) if lum < 0.5 else name
        else:
            new = paper(name)
        mapped = QColor(new)
        mapped.setAlpha(colour.alpha())
        return mapped

    def setPen(self, pen):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QPen
        if isinstance(pen, Qt.PenStyle):
            self._painter.setPen(pen)
            return
        pen = QPen(pen)
        pen.setColor(self._colour(pen.color(), True))
        self._painter.setPen(pen)

    def setBrush(self, brush):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QBrush
        if not isinstance(brush, Qt.BrushStyle):
            brush = QBrush(brush)
            if brush.style() == Qt.SolidPattern:
                brush.setColor(self._colour(brush.color(), False))
        self._painter.setBrush(brush)

    def fillRect(self, rect, colour):
        from PySide6.QtGui import QColor
        self._painter.fillRect(rect, self._colour(QColor(colour), False))


STYLE = f"""
QMenuBar {{ background: {NAVY}; color: #dfe5ef; padding: 2px 4px; }}
QMenuBar::item {{ background: transparent; padding: 4px 9px; border-radius: 4px; }}
QMenuBar::item:selected, QMenuBar::item:pressed {{ background: #24345a; color: #ffffff; }}
QLabel#Brand {{ color: #ffffff; font-weight: 600; font-size: 13px; padding: 0px 10px 0px 4px; }}
QMainWindow::separator {{ background: {LINE}; width: 1px; height: 1px; }}
QDockWidget {{ titlebar-close-icon: none; }}
QDockWidget::title {{ background: {WINDOW}; color: {MUTED}; padding: 5px 8px; border-bottom: 1px solid {LINE}; }}
QStatusBar {{ background: #ffffff; border-top: 1px solid {LINE}; color: {MUTED}; }}
QProgressBar {{ border: 1px solid {LINE}; border-radius: 3px; background: #eceef2; text-align: center; color: {INK}; }}
QProgressBar::chunk {{ background: {GOLD}; border-radius: 2px; }}
QTabBar::tab:selected {{ color: {INK}; }}
QHeaderView::section {{ background: {WINDOW}; color: {MUTED}; border: none; border-right: 1px solid {LINE};
    border-bottom: 1px solid {LINE}; padding: 3px 6px; }}
"""

# only on the dark theme: what would follow the light "Window" colour of lists and tables (apply)
STYLE_DARK = """
QTableView { gridline-color: #363b45; }
QAbstractScrollArea::corner { background: #262a31; }
"""

# palette roles: (light, dark)
_PALETTE = {
    "Window": (WINDOW, "#262a31"), "Base": ("#ffffff", "#1c1f25"), "AlternateBase": ("#f7f8fa", "#22262d"),
    "Button": ("#fafbfc", "#2e333c"), "WindowText": (INK, "#dfe3ea"), "Text": (INK, "#dfe3ea"),
    "ButtonText": (INK, "#dfe3ea"), "ToolTipBase": ("#ffffff", "#2e333c"), "ToolTipText": (INK, "#dfe3ea"),
    "Link": ("#9a6c14", "#e0b155"),
}
# roles the light theme leaves to the Fusion style; set for the dark one (and for the light one on a dark system)
_FRAME_ROLES = {
    "Light": ("#ffffff", "#414754"), "Midlight": ("#e3e3e3", "#363b45"), "Mid": ("#b8b8b8", "#3b414c"),
    "Dark": ("#9f9f9f", "#15171b"), "Shadow": ("#767676", "#000000"), "BrightText": ("#ffffff", "#ff7a7a"),
    "PlaceholderText": ("#808080", "#7d8595"), "LinkVisited": ("#7a5610", "#c79a45"), "Accent": (GOLD, GOLD),
}
# what is locked (Qt: disabled): grey text, and fields in the colour of the window around them
_LOCKED = {
    "WindowText": LOCKED, "Text": LOCKED, "ButtonText": LOCKED, "PlaceholderText": LOCKED,
    "HighlightedText": LOCKED, "Highlight": ("#dfe2e8", "#414754"), "Base": (WINDOW, "#262a31"),
}


def system_is_dark(app) -> bool:
    """The colour scheme of the operating system (light where Qt cannot tell)."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPalette
    scheme = getattr(app.styleHints(), "colorScheme", None)
    if scheme is not None and scheme() != Qt.ColorScheme.Unknown:
        return scheme() == Qt.ColorScheme.Dark
    return app.palette().color(QPalette.Window).lightness() < 128


def looks_dark(mode: str) -> bool:
    """Whether the theme "light", "dark" or "system" is a dark one here."""
    return mode == "dark" or (mode == "system" and system_dark)


def apply(app, mode: str = DEFAULT) -> None:
    """The theme of this run: mode is "light", "dark" or "system". Before the first window is made."""
    global dark, system_dark
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QPalette
    system = system_dark = system_is_dark(app)          # before the scheme is set below
    dark = looks_dark(mode)
    set_scheme = getattr(app.styleHints(), "setColorScheme", None)      # Qt 6.8: title bars and native dialogs
    if set_scheme is not None and mode != "system":
        set_scheme(Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light)
    pal = app.palette()
    roles = _PALETTE | (_FRAME_ROLES if dark or system else {})
    for name, colours in roles.items():
        role = getattr(QPalette, name, None)          # Accent: Qt 6.6
        if role is not None:
            pal.setColor(role, QColor(colours[dark]))
    for group in (QPalette.Active, QPalette.Inactive):
        pal.setColor(group, QPalette.Highlight, QColor("#584a26" if dark else GOLD_BG))
        pal.setColor(group, QPalette.HighlightedText, QColor("#f3f4f7" if dark else INK))
    for name, colours in _LOCKED.items():
        pal.setColor(QPalette.Disabled, getattr(QPalette, name), QColor(colours[dark]))
    app.setPalette(pal)
    # Fusion outlines check boxes, lists and tables in a darker "Window" colour: on dark lists nobody saw the boxes
    for name, window in (("QCheckBox", "#a3abbc"), ("QRadioButton", "#a3abbc"), ("QGroupBox", "#5f6778"),
                         ("QAbstractItemView", "#7f8798"), ("QHeaderView", "#262a31")) if dark else ():
        own = QPalette(pal)
        own.setColor(QPalette.Window, QColor(window))
        app.setPalette(own, name)
    app.setStyleSheet(css(STYLE) + (STYLE_DARK if dark else ""))
    if "matplotlib" in sys.modules:       # otherwise the main window styles the plots
        style_plots()


def fit_screen(window, width: int, height: int) -> None:
    """Size a dialog to width × height, or smaller on a small screen (a laptop, 150 % scaling): never larger than
    the available area of its screen (without the taskbar) less room for the title bar. Its layout must be able to
    shrink that far (scroll areas)."""
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QWidget
    parent = window.parent()
    screen = (parent.screen() if parent is not None else None) or QGuiApplication.primaryScreen()
    if screen is None:      # pragma: no cover
        window.resize(width, height)
        return
    a = screen.availableGeometry()
    QWidget.setMaximumSize(window, a.width(), a.height() - 32)
    QWidget.resize(window, min(width, a.width() - 16), min(height, a.height() - 48))


def brand(window) -> None:
    """Logo and name at the left end of the menu bar."""
    from pathlib import Path
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget
    w = QWidget(window.menuBar())
    lay = QHBoxLayout(w)
    lay.setContentsMargins(6, 0, 0, 0)
    lay.setSpacing(6)
    png = Path(__file__).with_name("hertzon.png")
    if png.exists():
        logo = QLabel()
        logo.setPixmap(QPixmap(str(png)).scaled(20, 20, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        lay.addWidget(logo)
    name = QLabel("Hertzon")
    name.setObjectName("Brand")
    lay.addWidget(name)
    window.menuBar().setCornerWidget(w, Qt.TopLeftCorner)
    window._brand = w
