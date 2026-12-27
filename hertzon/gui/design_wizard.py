"""Tools > Design Wizard: one window for every structure of the catalogue (model/structures).

Step 1 shows the catalogue as cards by category, with a search field and the description of the selected card;
planned structures are shown greyed out. Step 2 takes the specification and the substrate, shows the synthesized
start values while typing, a top view of the 3D design and what will be created: the circuit, its 3D design and
the multi-fidelity optimization. Structures with their own designer (patch, hairpin filter, hairpin diplexer) open it instead.
"""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import theme
from ..model import structures as ST
from ..model.materials import is_conductor
from . import busy
from .filter_tool import _float
from .theme import GOLD, GOLD_BG, INK, LINE, MUTED, fit_screen

OFF = "#a8adb8"
OK, OK_BG = "#2f7d4f", "#e3f2e8"
PLAN_BG = "#eceef2"
SETTINGS = "wizard/"                 # QSettings prefix: substrate, last structure, show planned


def badge(s: ST.Structure) -> tuple[str, str, str]:
    """(text, colour, background) of the status badge of a card."""
    if s.status == ST.AVAILABLE:
        return "Available", OK, OK_BG
    if s.status == ST.IN_PROGRESS:
        return "In progress", "#9a6c14", GOLD_BG
    return f"Planned · {getattr(s, 'priority', 1)}", MUTED, PLAN_BG


def _svg(p: QPainter, svg: str, rect: QRectF, opacity: float = 1.0) -> None:
    p = theme.raw(p)
    try:
        from PySide6.QtSvg import QSvgRenderer
    except ImportError:      # pragma: no cover
        return
    if not svg:
        return
    r = QSvgRenderer(QByteArray(svg.encode()))
    p.setOpacity(opacity)
    r.render(p, rect)
    p.setOpacity(1.0)


class Card(QAbstractButton):
    """A checkable card: picture, title, one line, status badge."""
    doubleClicked = Signal()

    def __init__(self, s: ST.Structure, parent=None):
        super().__init__(parent)
        self.s = s
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAccessibleName(f"{s.title} ({badge(s)[0]})")
        self.setToolTip(f"{s.title}: {s.description}" + (f"\nNeeds {s.needs}" if s.needs else ""))

    def sizeHint(self) -> QSize:
        return QSize(190, 158)

    def mouseDoubleClickEvent(self, e) -> None:
        self.setChecked(True)
        self.doubleClicked.emit()

    def paintEvent(self, _e) -> None:
        p = theme.painter(QPainter(self))
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        sel = self.isChecked()
        usable = self.s.status == ST.AVAILABLE
        p.setPen(QPen(QColor(GOLD if sel else LINE), 2 if sel else 1.5))
        p.setBrush(QColor(GOLD_BG if sel else "#ffffff"))
        p.drawRoundedRect(r, 8, 8)
        if self.hasFocus():
            p.setPen(QPen(QColor(GOLD), 1, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(3, 3, -3, -3), 6, 6)
        pic_h = 74
        pic = QRectF(r.center().x() - pic_h * 0.75, r.top() + 10, pic_h * 1.5, pic_h)
        _svg(p, ST.icon(self.s), pic, 1.0 if usable else 0.45)
        f = QFont(self.font())
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(INK if usable else OFF))
        y = pic.bottom() + 6
        p.drawText(QRectF(r.left() + 10, y, r.width() - 20, 20), Qt.AlignLeft | Qt.AlignVCenter, self.s.title)
        f.setBold(False)
        f.setPointSizeF(f.pointSizeF() * 0.92)
        p.setFont(f)
        p.setPen(QColor(MUTED))
        p.drawText(QRectF(r.left() + 10, y + 20, r.width() - 20, r.bottom() - y - 22),
                   Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, self.s.description)
        text, fg, bg = badge(self.s)
        f.setPointSizeF(f.pointSizeF() * 0.9)
        f.setBold(True)
        p.setFont(f)
        w = p.fontMetrics().horizontalAdvance(text) + 12
        b = QRectF(r.right() - w - 6, r.top() + 6, w, 16)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(bg))
        p.drawRoundedRect(b, 8, 8)
        p.setPen(QColor(fg))
        p.drawText(b, Qt.AlignCenter, text)
        p.end()


class Picture(QWidget):
    """A large picture of the selected structure (step 1, detail panel)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.svg = ""
        self.setMinimumHeight(150)

    def set(self, svg: str) -> None:
        self.svg = svg
        self.update()

    def paintEvent(self, _e) -> None:
        p = theme.painter(QPainter(self))
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor("#cfe0f5"), 1))
        p.setBrush(QColor("#e9f1fb"))
        p.drawRoundedRect(r, 6, 6)
        h = min(r.height() - 12, (r.width() - 12) / 1.5)
        _svg(p, self.svg, QRectF(r.center().x() - h * 0.75, r.center().y() - h / 2, 1.5 * h, h))
        p.end()


def _num(v: float, unit: str) -> str:
    return f"{v:.4g} {unit}".strip()


def goal_text(goals: list[dict]) -> str:
    """The goals as short lines; a >= and <= pair on the same quantity and range becomes one band, and goals that
    differ only in a port number (the outputs of a feed network) become one line with n running over the ports."""
    import html
    import re
    items, i = [], 0
    while i < len(goals):
        g = goals[i]
        nxt = goals[i + 1] if i + 1 < len(goals) else None
        if nxt and nxt["calc"] == g["calc"] and nxt["start"] == g["start"] and nxt["stop"] == g["stop"] and \
                {g["cond"], nxt["cond"]} == {">=", "<="}:
            lo, hi = sorted((float(g["value"]), float(nxt["value"])))
            bound = ("band", f"{lo:g}", f"{hi:g}")
            i += 2
        else:
            bound = ("one", g["cond"], str(g["value"]))
            i += 1
        items.append((g["calc"], bound, g["start"], g["stop"]))
    port = re.compile(r"S\((\d+),(\d+)\)")

    def pattern(nums: list[tuple]) -> dict | None:
        """{position: offset from n} of the positions that vary, all in step with the first one; None when they
        do not (the members cannot be written with one n)."""
        cols = list(zip(*nums))
        vary = [k for k, c in enumerate(cols) if len(set(c)) > 1]
        if not vary:
            return None
        offs = {k: {v - f for v, f in zip(cols[k], cols[vary[0]])} for k in vary}
        return {k: o.pop() for k, o in offs.items()} if all(len(o) == 1 for o in offs.values()) else None

    groups: dict = {}
    for calc, bound, a, b in items:
        nums = tuple(int(x) for m in port.finditer(calc) for x in m.groups())
        subs = groups.setdefault((port.sub("S(#,#)", calc), len(nums), bound, a, b), [])
        for sub in subs:           # joins the first group it can be written with (same n for all)
            if nums and pattern([n for _, n in sub] + [nums]) is not None:
                sub.append((calc, nums))
                break
        else:
            subs.append([(calc, nums)])

    def ports(vals: list[int]) -> str:
        if len(vals) > 2 and vals == list(range(vals[0], vals[-1] + 1)):
            return f"{vals[0]}\u2026{vals[-1]}"
        if len(vals) > 6:
            return f"{vals[0]}, {vals[1]}, \u2026, {vals[-1]}"
        return ", ".join(str(v) for v in vals)

    lines = []
    for (tpl, _, bound, a, b), subs in groups.items():
        rng = f"{a}\u2013{b}".replace("GHz", "") if a != b else str(a).replace("GHz", "")
        for members in subs:
            calc, note = members[0][0], ""
            if len(members) > 1:
                pat = pattern([n for _, n in members])
                k0 = min(pat)
                parts = tpl.split("#")
                calc = parts[0]
                for k, chunk in enumerate(parts[1:]):
                    calc += ("n" + (f"{pat[k]:+d}" if pat[k] else "") if k in pat else str(members[0][1][k])) + chunk
                note = f", n = {ports(sorted(n[k0] for _, n in members))}"
            calc = html.escape(calc)
            if bound[0] == "band":
                text = f"{bound[1]} \u2264 <code>{calc}</code> \u2264 {bound[2]}"
            else:
                cond = {"<=": "\u2264", ">=": "\u2265"}.get(bound[1], html.escape(bound[1]))
                text = f"<code>{calc}</code> {cond} {bound[2]}"
            lines.append(theme.css(f"{text} <span style='color:{MUTED}'>({rng} GHz{note})</span>"))
    return "<br>".join(lines)


def _variables(syn) -> str:
    """'4 design variables (2 fixed)': the optimized ones, and the ones the table shows for information."""
    n = sum(1 for v in syn.variables if v.include)
    fixed = len(syn.variables) - n
    return f"{n} design variable{'s' * (n != 1)}" + (f" ({fixed} fixed)" if fixed else "")


def _ports(d) -> str:
    """The ports of a 3D design by kind: '2 lumped ports, 1 Floquet port'."""
    kinds: dict[str, int] = {}
    for e in d.excitations:
        if e.kind.endswith("Port"):
            kinds[e.kind] = kinds.get(e.kind, 0) + 1
    if not kinds:
        return "no port"
    return ", ".join(f"{n} {k.replace(' Port', '').replace('Lumped', 'lumped').replace('Wave', 'wave')} "
                     f"port{'s' * (n != 1)}" for k, n in kinds.items())


def _vscroll(w: QWidget, name: str = "") -> QScrollArea:
    """w in a frameless area that scrolls vertically and never horizontally (w wraps to the width)."""
    sa = QScrollArea()
    sa.setWidget(w)
    sa.setWidgetResizable(True)
    sa.setFrameShape(QFrame.NoFrame)
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    if name:
        sa.setStyleSheet(theme.css(f"QScrollArea {{ background: transparent; }} QWidget#{name} "
                                   f"{{ background: transparent; }}"))
    return sa


def _section(text: str) -> QLabel:
    t = QLabel(text.upper())
    t.setStyleSheet(theme.css(f"color: {MUTED}; font-weight: 600; letter-spacing: 1px;"))
    return t


def _primary(text: str) -> QPushButton:
    b = QPushButton(text)
    b.setStyleSheet(theme.css(f"QPushButton {{ background: {GOLD}; color: #ffffff; font-weight: 600; "
                    "border: 1px solid #b2822a; border-radius: 4px; padding: 5px 16px; }"
                    "QPushButton:disabled { background: #d9dce2; border-color: #d9dce2; }"))
    return b


class DesignWizard(QDialog):
    """After exec(): result (model.structures.Result) to insert, run (the optimization to start right away), or
    designer (the name of a main window method that opens a structure's own designer)."""

    def __init__(self, parent, project, settings=None, start: str = ""):
        super().__init__(parent)
        self.project = project
        self.settings = settings
        self.result: ST.Result | None = None
        self.run = ""
        self.designer = ""
        self.sel: ST.Structure | None = None
        self.cat = "all"
        self.setWindowTitle("Design Wizard")
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(150)
        self.timer.timeout.connect(self.refresh)
        self.stack = QStackedWidget()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.steps = QLabel()
        self.steps.setStyleSheet(theme.css(f"background: #ffffff; border-bottom: 1px solid {LINE}; padding: 9px 20px;"))
        root.addWidget(self.steps)
        root.addWidget(self.stack, 1)
        self.stack.addWidget(self._page_choose())
        self.stack.addWidget(self._page_spec())
        first = start or (settings.value(SETTINGS + "last", "branchline") if settings is not None else "branchline")
        self.select(next((s for s in ST.CATALOG if s.key == first), ST.CATALOG[0]))
        self._show(0)
        fit_screen(self, 1180, 720)     # both pages scroll where they are taller than the room

    # ---- step 1 -------------------------------------------------------------------------------------------
    def _page_choose(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        body = QHBoxLayout()
        body.setSpacing(0)
        side = QFrame()
        side.setObjectName("WizSide")
        side.setStyleSheet(theme.css(f"QFrame#WizSide {{ background: #ffffff; border-right: 1px solid {LINE}; }}"))
        side.setFixedWidth(210)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(10, 14, 10, 10)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search: coupler, 3 dB, filter ...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.fill)
        sl.addWidget(self.search)
        self.cats = QListWidget()
        self.cats.setFrameShape(QFrame.NoFrame)
        self.cats.setStyleSheet(theme.css(f"QListWidget::item {{ padding: 5px 6px; border-radius: 4px; }}"
                                f"QListWidget::item:selected {{ background: {GOLD_BG}; color: {INK}; }}"))
        self.cats.currentRowChanged.connect(self._cat_changed)
        sl.addWidget(self.cats, 1)
        body.addWidget(side)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.grid_host = QWidget()
        self.grid = QVBoxLayout(self.grid_host)
        self.grid.setContentsMargins(18, 14, 18, 14)
        self.grid.setSpacing(14)
        self.scroll.setWidget(self.grid_host)
        body.addWidget(self.scroll, 1)

        det = QFrame()
        det.setObjectName("WizDetail")
        det.setStyleSheet(theme.css(f"QFrame#WizDetail {{ background: #ffffff; border-left: 1px solid {LINE}; }}"))
        det.setFixedWidth(300)
        dl = QVBoxLayout(det)
        dl.setContentsMargins(16, 16, 16, 16)
        dl.setSpacing(10)
        self.pic = Picture()
        dl.addWidget(self.pic)
        self.d_title = QLabel()
        f = self.d_title.font()
        f.setPointSizeF(f.pointSizeF() * 1.25)
        f.setBold(True)
        self.d_title.setFont(f)
        self.d_title.setWordWrap(True)
        dl.addWidget(self.d_title)
        self.d_text = QLabel()
        self.d_text.setWordWrap(True)
        self.d_text.setTextFormat(Qt.RichText)
        dl.addWidget(self.d_text)
        dl.addStretch(1)
        body.addWidget(det)
        lay.addLayout(body, 1)

        bar = QHBoxLayout()
        bar.setContentsMargins(20, 10, 20, 12)
        self.show_planned = QCheckBox("Show planned structures")
        self.show_planned.setChecked(self.settings.value(SETTINGS + "planned", True, type=bool)
                                     if self.settings is not None else True)
        self.show_planned.toggled.connect(self.fill)
        bar.addWidget(self.show_planned)
        bar.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        bar.addWidget(cancel)
        self.next_btn = _primary("Next")
        self.next_btn.setDefault(True)
        self.next_btn.clicked.connect(self._next)
        bar.addWidget(self.next_btn)
        lay.addLayout(bar)
        self._fill_cats()
        return page

    def _visible(self) -> list[ST.Structure]:
        q = self.search.text().strip().lower()
        out = []
        for s in ST.CATALOG:
            if not self.show_planned.isChecked() and s.status != ST.AVAILABLE:
                continue
            if q and q not in f"{s.title} {s.description} {s.use} {s.key}".lower():
                continue
            out.append(s)
        return out

    def _fill_cats(self) -> None:
        self.cats.blockSignals(True)
        self.cats.clear()
        vis = self._visible()
        rows = [("all", "All structures", len(vis))] + \
            [(k, label, sum(s.category == k for s in vis)) for k, label in ST.CATEGORIES]
        for key, label, n in rows:
            it = QListWidgetItem(f"{label}   {n}")
            it.setData(Qt.UserRole, key)
            self.cats.addItem(it)
            if key == self.cat:
                self.cats.setCurrentItem(it)
        self.cats.blockSignals(False)

    def _cat_changed(self, row: int) -> None:
        it = self.cats.item(row)
        if it is not None:
            self.cat = it.data(Qt.UserRole)
            self.fill()

    def fill(self, *_a) -> None:
        self._fill_cats()
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        vis = self._visible()
        self.card_widgets: list[Card] = []
        for key, label in ST.CATEGORIES:
            if self.cat not in ("all", key):
                continue
            items = [s for s in vis if s.category == key]
            if not items:
                continue
            sec = QWidget()
            sl = QVBoxLayout(sec)
            sl.setContentsMargins(0, 0, 0, 0)
            sl.setSpacing(8)
            sl.addWidget(_section(label))
            g = QGridLayout()
            g.setSpacing(10)
            for i, s in enumerate(items):
                c = Card(s)
                c.setChecked(s is self.sel)
                c.clicked.connect(lambda _=False, s=s: self.select(s))
                c.doubleClicked.connect(self._next)
                g.addWidget(c, i // 3, i % 3)
                self.card_widgets.append(c)
            for col in range(3):
                g.setColumnStretch(col, 1)
            sl.addLayout(g)
            self.grid.addWidget(sec)
        if not self.card_widgets:
            self.grid.addWidget(QLabel(f"No structure matches “{self.search.text()}”."))
        self.grid.addStretch(1)

    def select(self, s: ST.Structure) -> None:
        self.sel = s
        for c in getattr(self, "card_widgets", []):
            c.setChecked(c.s is s)
        if not getattr(self, "card_widgets", None):
            self.fill()
        self.pic.set(ST.icon(s))
        self.d_title.setText(s.title)
        text, fg, _ = badge(s)
        if s.designer:
            creates = "Its own designer opens (more options)"
        elif s.category == "antenna":
            creates = "3D design with far field and an optimization"
        else:
            creates = "Circuit, 3D layout and a multi-fidelity optimization"
        status = theme.css(f"<span style='color:{fg}; font-weight:600'>{text}</span>")
        rows = [("Status", status), ("Ports", str(s.ports)),
                ("Typical use", s.use), ("Creates", creates)]
        if s.needs:
            rows.append(("Needs first", s.needs))
        self.d_text.setText(f"<p>{s.description}.</p><table cellspacing='0' cellpadding='3'>" + "".join(
            theme.css(f"<tr><td style='color:{MUTED}; padding-right:10px' valign='top'>{a}</td><td>{b}</td></tr>")
            for a, b in rows) + "</table>")
        self.next_btn.setEnabled(s.status == ST.AVAILABLE)
        self.next_btn.setText("Open Designer" if s.designer else "Next")

    def _next(self) -> None:
        s = self.sel
        if s is None or s.status != ST.AVAILABLE:
            return
        self._remember()
        if s.designer:
            self.designer = s.designer
            self.accept()
            return
        with busy.blocking():         # the first preview of a structure loads its synthesis (scipy) and draws
            self._build_spec(s)
            self._show(1)

    # ---- step 2 -------------------------------------------------------------------------------------------
    def _page_spec(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        body = QHBoxLayout()
        body.setContentsMargins(14, 12, 14, 8)
        body.setSpacing(14)

        left = QVBoxLayout()
        self.spec_box = QGroupBox("Specification")
        self.spec_form = QFormLayout(self.spec_box)
        left.addWidget(self.spec_box)
        g = self.sub_box = QGroupBox("Substrate")
        f = QFormLayout(g)
        self.mat = QComboBox()
        mats = [m for m in self.project.all_materials() if not m.pec and not is_conductor(m)
                and _float(m.permittivity) > 1]
        self.mats = {m.name: m for m in mats}
        self.mat.addItems(sorted(self.mats))
        self.mat_info = QLabel()
        self.mat_info.setStyleSheet(theme.css(f"color: {MUTED};"))
        sub = ST.Substrate()
        self.h = self._spin(sub.h, 0.01, 50, 4, " mm")
        self.t = self._spin(sub.t, 0, 500, 1, " um")
        self.dmin = self._spin(sub.min_feature, 0.001, 10, 3, " mm")
        self.dmin.setToolTip("Smallest width or gap the optimization may reach (manufacturing)")
        if self.settings is not None:
            self.mat.setCurrentText(self.settings.value(SETTINGS + "material", sub.material))
            for w, k in ((self.h, "h"), (self.t, "t"), (self.dmin, "dmin")):
                w.setValue(float(self.settings.value(SETTINGS + k, w.value())))
        elif sub.material in self.mats:
            self.mat.setCurrentText(sub.material)
        self.mat.currentTextChanged.connect(self.timer.start)
        f.addRow("Material", self.mat)
        f.addRow("", self.mat_info)
        f.addRow("Height h", self.h)
        f.addRow("Copper thickness", self.t)
        f.addRow("Smallest width or gap", self.dmin)
        left.addWidget(g)
        g = QGroupBox("Optimization")
        f = QFormLayout(g)
        self.mf = QCheckBox("Multi-fidelity: circuit coarse, 3D fine")
        self.mf.setChecked(True)
        self.mf.setToolTip("The goals are optimized on the circuit; every round solves the 3D design once, fits the "
                           "circuit to it and corrects the variables (space mapping). Typically 3 to 6 3D solves")
        self.mf.toggled.connect(self.timer.start)
        self.range = QSpinBox()
        self.range.setRange(2, 60)
        self.range.setValue(20)
        self.range.setSuffix(" %")
        self.range.setToolTip("Range of the variables without limits of their own (the table shows the ranges "
                              "that apply)")
        self.range.valueChanged.connect(self.timer.start)
        self.name = QLineEdit()
        from ..model.planar_stage import SOLVERS
        self.solver = QComboBox()
        self.solver.addItems(SOLVERS)
        self.solver.setToolTip("FEM: the 3D design with its finite board. MoM: the planar solver (method of moments) solves and "
            "optimizes it in seconds; substrate and ground are laterally infinite (no board edge). MoM then FEM: a "
            "planar copy is optimized first, the 3D optimization fine-tunes the finite board from its optimum")
        self._solver_tip = self.solver.toolTip()
        f.addRow(self.mf)
        f.addRow("Solver", self.solver)
        f.addRow("Variable range ±", self.range)
        f.addRow("Design name", self.name)
        left.addWidget(g)
        left.addStretch(1)
        left.setContentsMargins(0, 0, 4, 0)
        lw = QWidget()
        lw.setObjectName("WizLeft")
        lw.setLayout(left)
        lw.setFixedWidth(360)
        # the specification of a structure with many fields (a phased array element has 13) scrolls instead of
        # making the dialog taller than the screen
        ls = self.left_scroll = _vscroll(lw, "WizLeft")
        ls.setFixedWidth(360 + ls.verticalScrollBar().sizeHint().width() + 4)
        body.addWidget(ls)

        mid = QVBoxLayout()
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure
        self.fig = Figure(figsize=(4.6, 2.6), tight_layout=True)
        self.ax = self.fig.add_subplot(111)
        self.canvas = FigureCanvasQTAgg(self.fig)
        self.canvas.setMinimumHeight(150)
        mid.addWidget(self.canvas, 3)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Variable", "Meaning", "Start", "Min", "Max"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        # read only: no selected cell that looks like a highlighted (limiting) value
        self.table.setSelectionMode(QTableWidget.NoSelection)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.setMinimumHeight(110)
        mid.addWidget(self.table, 2)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet(theme.css(f"color: {MUTED};"))
        self.note.setTextFormat(Qt.RichText)
        self.note.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        # the description scrolls after a few lines: the buttons below stay on the screen
        ns = self.note_scroll = _vscroll(self.note)
        ns.setMaximumHeight(self.note.fontMetrics().lineSpacing() * 6 + 6)
        mid.addWidget(ns)
        body.addLayout(mid, 1)

        right = QFrame()
        right.setObjectName("WizCreates")
        right.setStyleSheet(theme.css(f"QFrame#WizCreates {{ background: #ffffff; border: 1px solid {LINE}; "
                            "border-radius: 6px; }"))
        right.setMinimumWidth(220)
        right.setMaximumWidth(270)
        rl = QVBoxLayout(right)
        rl.setContentsMargins(12, 12, 12, 12)
        rl.addWidget(_section("Will be created"))
        self.creates = QLabel()
        self.creates.setWordWrap(True)
        self.creates.setTextFormat(Qt.RichText)
        rl.addWidget(self.creates)
        rl.addSpacing(8)
        rl.addWidget(_section("Goals"))
        self.goals = QLabel()
        self.goals.setWordWrap(True)
        self.goals.setTextFormat(Qt.RichText)
        self.goals.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        # a feed network with many outputs (an amplitude taper: one band per output) scrolls instead of
        # stretching the dialog
        goals = _vscroll(self.goals)
        goals.setStyleSheet(theme.css("QScrollArea, QScrollArea > QWidget > QWidget { background: #ffffff; }"))
        rl.addWidget(goals, 1)
        body.addWidget(right)
        lay.addLayout(body, 1)

        bar = QHBoxLayout()
        bar.setContentsMargins(20, 8, 20, 12)
        hint = QLabel("Every value becomes a design variable; the optimization moves them within the ranges.")
        hint.setStyleSheet(theme.css(f"color: {MUTED};"))
        bar.addWidget(hint)
        bar.addStretch(1)
        back = QPushButton("Back")
        back.clicked.connect(lambda: self._show(0))
        bar.addWidget(back)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        bar.addWidget(cancel)
        self.create_btn = QPushButton("Create")
        self.create_btn.clicked.connect(lambda: self._create(False))
        bar.addWidget(self.create_btn)
        self.go_btn = _primary("Create and Optimize")
        self.go_btn.setDefault(True)
        self.go_btn.clicked.connect(lambda: self._create(True))
        bar.addWidget(self.go_btn)
        lay.addLayout(bar)
        return page

    def _spin(self, v: float, lo: float, hi: float, dec: int, suffix: str = "") -> QDoubleSpinBox:
        w = QDoubleSpinBox()
        w.setRange(lo, hi)
        w.setDecimals(dec)
        w.setValue(v)
        w.setSuffix(suffix)
        w.setKeyboardTracking(False)
        w.valueChanged.connect(lambda *_: self.timer.start())
        return w

    def _build_spec(self, s: ST.Structure) -> None:
        while self.spec_form.rowCount():
            self.spec_form.removeRow(0)
        self.fields: dict[str, QDoubleSpinBox | QSpinBox | QComboBox] = {}
        for fld in s.fields:
            if fld.design:
                # a 3D design of the project with ports (an element of an array)
                w = QComboBox()
                w.addItems([d.name for d in self.project.designs
                            if getattr(d, "kind", "3d") == "3d" and d.ports()])
                w.value = w.currentText
                w.setValue = w.setCurrentText
                w.currentIndexChanged.connect(lambda *_: self.timer.start())
            elif fld.choices:
                w = QComboBox()
                w.addItems(list(fld.choices))
                w.setCurrentIndex(int(fld.default))
                w.value = w.currentIndex                # read like the spin boxes
                w.setValue = w.setCurrentIndex
                w.currentIndexChanged.connect(lambda *_: self.timer.start())
            elif fld.integer:
                w = QSpinBox()
                w.setRange(int(fld.lo), int(fld.hi))
                w.setValue(int(fld.default))
                w.valueChanged.connect(lambda *_: self.timer.start())
            else:
                w = self._spin(fld.default, fld.lo, fld.hi, fld.decimals)
            if fld.unit and not fld.choices and not fld.design:
                w.setSuffix(" " + fld.unit)
            if fld.help:
                w.setToolTip(fld.help)
            self.fields[fld.key] = w
            self.spec_form.addRow(fld.label, w)
        self._only = [fld for fld in s.fields if fld.only]
        self._show_rows()
        self.spec_box.setTitle(f"Specification: {s.title}")
        self.sub_box.setVisible(s.view != "side")   # wire antennas have no substrate
        # no circuit: nothing to fit, so the box shows off (and gets the user's choice back for the next structure)
        if s.kind == "3d":
            if self.mf.isEnabled():
                self._mf_choice = self.mf.isChecked()
            self.mf.setChecked(False)
        elif not self.mf.isEnabled():
            self.mf.setChecked(getattr(self, "_mf_choice", True))
        self.mf.setEnabled(s.kind != "3d")
        from ..model.planar_stage import PLANAR_STRUCTURES
        if s.key not in PLANAR_STRUCTURES:
            self.solver.setCurrentIndex(0)
        self.solver.setEnabled(s.key in PLANAR_STRUCTURES)
        self.solver.setToolTip(("Optimized design: " + PLANAR_STRUCTURES[s.key] + ". " if s.key in PLANAR_STRUCTURES
                                else "The planar solver does not compute this structure: FEM only. ")
                               + self._solver_tip)
        self.setWindowTitle(f"Design Wizard: {s.title}")
        self.refresh()

    def _show_rows(self) -> None:
        """Hide the entries that do not matter for the current choices (the stripline layers with probe feed)."""
        vals = {k: w.value() for k, w in self.fields.items() if not isinstance(w.value(), str)}
        for fld in self._only:
            self.spec_form.setRowVisible(self.fields[fld.key], fld.shown(vals))

    def values(self) -> dict:
        return {k: w.value() for k, w in self.fields.items()}

    def substrate(self) -> ST.Substrate:
        m = self.mats.get(self.mat.currentText())
        if m is None:
            raise ValueError("Choose a substrate material")
        return ST.Substrate(material=m.name, er=_float(m.permittivity), tand=_float(m.loss_tangent),
                            h=self.h.value(), t=self.t.value(), min_feature=self.dmin.value())

    def _make(self) -> ST.Result:
        return self.sel.create(self.values(), self.substrate(), name=self.name.text().strip(),
                               range_pct=self.range.value(), multi_fidelity=self.mf.isChecked(),
                               project=self.project)

    @busy.preview(lambda self: self.sel.key if self.sel is not None else "")
    def refresh(self) -> None:
        """The preview of the specification; the Hertzon symbol shows while a slow one (a Butler matrix, a large
        array) is computed and drawn."""
        if self.sel is None or self.stack.currentIndex() != 1 and not hasattr(self, "fields"):
            return
        if getattr(self, "_only", None):
            self._show_rows()
        m = self.mats.get(self.mat.currentText())
        self.mat_info.setText(f"εr = {m.permittivity}, tan δ = {m.loss_tangent}" if m else "")
        try:
            r = self._make()
        except Exception as e:  # noqa: BLE001
            self.preview = None
            self.note.setText(theme.css(f"<span style='color:#c0392b'>{e}</span>"))
            self.create_btn.setEnabled(False)
            self.go_btn.setEnabled(False)
            return
        self.preview = r
        self.create_btn.setEnabled(True)
        self.go_btn.setEnabled(bool(r.optimization))     # an array of another element: nothing to optimize here
        syn = r.synthesis
        self.table.setRowCount(len(syn.variables))
        for i, v in enumerate(syn.variables):
            vals = [v.name, v.meaning + ("" if v.include else " (not optimized)"), _num(v.value, v.unit),
                    _num(v.lo, v.unit), _num(v.hi, v.unit)]
            for j, t in enumerate(vals):
                it = QTableWidgetItem(t)
                if j >= 2:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if not v.include:
                    it.setForeground(QColor(MUTED))
                self.table.setItem(i, j, it)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        note = syn.note
        if r.warnings:
            note += theme.css("<br><span style='color:#b9770e'>") + "<br>".join(r.warnings) + "</span>"
        self.note.setText(note)
        main = next(d for d in r.designs if d.name == r.main)
        op = next((o for o in main.optimetrics if o.name == r.optimization), None)
        mf = op is not None and op.props.get("MultiFidelity") == "True"
        if r.notes:
            # several designs (a patch array): each with what it is; the preview shows the chosen one
            d3 = next((d for d in r.designs if d.name == r.preview), main)
            circ = None
            rows = []
            for d in r.designs:
                colour = GOLD if getattr(d, "kind", "3d") == "3d" else "#1d4f91"
                rows.append(theme.css(f"<p><b style='color:{colour}'>■</b> <b>{d.name}</b><br><span "
                                      f"style='color:{MUTED}'>"
                            f"{r.notes.get(d.name, '')}</span></p>"))
            if op is not None:
                rows.append(theme.css(f"<p><b style='color:{OK}'>■</b> <b>{op.name}</b><br><span style='color:{MUTED}'>"
                            f"in {main.name}, ") + ("on the adaptive solution at the frequency"
                                                   if op.solution.endswith("LastAdaptive")
                                                   else "on the sweep of the band")
                            + f" ({op.props.get('Optimizer', '')})</span></p>")
            self.creates.setText("".join(rows))
            self.goals.setText(goal_text(op.goals) if op is not None else
                               "No optimization: tune the element in its own design")
            self.name.setPlaceholderText(r.main.rsplit("_", 1)[0])
            self._draw(d3, None)
            return
        circ = r.designs[0] if len(r.designs) > 1 else None
        d3 = r.designs[-1]
        if circ is None:
            self.creates.setText(
                theme.css(f"<p><b style='color:{GOLD}'>■</b> <b>{d3.name}</b><br><span style='color:{MUTED}'>3D "
                          f"design, "
                f"{_variables(syn)}, {_ports(d3)}</span></p>"
                f"<p><b style='color:{OK}'>■</b> <b>{op.name}</b><br><span style='color:{MUTED}'>")
                + ("on the adaptive solution at the frequency" if op.solution.endswith("LastAdaptive") else
                   "on the sweep of the band") + f" ({op.props.get('Optimizer', '')})</span></p>")
        else:
            self.creates.setText(
                theme.css(f"<p><b style='color:#1d4f91'>■</b> <b>{circ.name}</b><br><span "
                          f"style='color:{MUTED}'>circuit, "
                f"{_variables(syn)}</span></p>"
                f"<p><b style='color:{GOLD}'>■</b> <b>{d3.name}</b><br><span style='color:{MUTED}'>3D design, "
                f"same variables, {_ports(d3)}</span></p>"
                f"<p><b style='color:{OK}'>■</b> <b>{op.name}</b><br><span style='color:{MUTED}'>")
                + ("circuit coarse, 3D fine (space mapping)" if mf else "on the circuit only") + "</span></p>")
        self.goals.setText(goal_text(op.goals))
        self.name.setPlaceholderText(d3.name)
        self._draw(d3, circ)

    def _draw(self, d3, circ) -> None:
        from ..model.design import Project
        ax = self.ax
        ax.clear()
        p = Project("preview")
        p.materials = list(self.project.materials)
        p.designs = [d for d in (circ, d3) if d is not None]
        if getattr(self.sel, "view", "top") == "side":
            board, copper = ST.base.side_view(d3, p)
            view, xl, yl = "side view", "x (mm)", "z (mm)"
        else:
            board, copper, lower = ST.base.top_view(d3, p, bottom=True)
            view, xl, yl = "top view", "x (mm)", "y (mm)"
        if board:
            xs, ys = zip(*board)
            ax.fill(xs, ys, color=theme.paper("#e9f1fb"), ec="#9cc3ee", lw=0.8, zorder=0)
        for rect in lower if getattr(self.sel, "view", "top") != "side" else ():
            xs, ys = zip(*rect)        # copper on the bottom layer (a partial ground), seen through the board
            ax.fill(xs, ys, color="#9aa3b2", alpha=0.55, ec="#6b7385", lw=0.6, ls="--", zorder=1)
        for rect in copper:
            xs, ys = zip(*rect)
            ax.fill(xs, ys, color=GOLD, ec="#9a6c14", lw=0.4, zorder=2)
        # a long, flat design (a feed network with many outputs) to scale is a thin line: stretch it across to at
        # most 4:1 and say so (schematic, not to scale)
        stretch = 1.0
        if board:
            xs, ys = zip(*board)
            w, h = max(xs) - min(xs), max(ys) - min(ys)
            if h > 0 and w / h > 4:
                stretch = w / h / 4
            elif w > 0 and h / w > 4:
                stretch = 4 * w / h
        ax.set_aspect(stretch)
        ax.set_xlabel(xl, fontsize=8)
        ax.set_ylabel(yl, fontsize=8)
        ax.tick_params(labelsize=8)
        ax.locator_params(nbins=6)
        title = f"3D design, {view}"
        if stretch > 1:
            title += f" (schematic, y ×{stretch:.2g})"
        elif stretch < 1:
            title += f" (schematic, x ×{1 / stretch:.2g})"
        ax.set_title(title, fontsize=9, color=theme.ink(MUTED))
        self.canvas.draw_idle()

    def apply_solver(self, r: ST.Result, taken: set[str]) -> None:
        """The solver choice applied to the optimized design of the result (planar_stage.apply_solver); the planar
        copy of MoM then FEM is added to the designs with a name free in the project."""
        from ..model.planar_stage import apply_solver
        main = next((d for d in r.designs if d.name == r.main and d.optimetrics), None)
        if main is None or not self.solver.isEnabled():
            return
        taken = set(taken) | {d.name for d in r.designs}
        for x in apply_solver(main, self.solver.currentText()):
            stem, k = x.name, 1
            while x.name in taken:
                k += 1
                x.name = f"{stem}_{k}"
            taken.add(x.name)
            for o in main.optimetrics:
                o.props["PlanarStage"] = x.name
            r.designs.append(x)

    def _create(self, run: bool) -> None:
        try:
            self.result = self._make()
        except Exception as e:  # noqa: BLE001
            self.note.setText(theme.css(f"<span style='color:#c0392b'>{e}</span>"))
            return
        self.run = self.result.optimization if run else ""
        self._remember()
        self.accept()

    # ---- helpers ------------------------------------------------------------------------------------------
    def _show(self, i: int) -> None:
        self.stack.setCurrentIndex(i)
        names = ("Structure", "Specification")
        parts = []
        for k, n in enumerate(names):
            if k < i:
                parts.append(theme.css(f"<span style='color:{OK}'>✓ {n}</span>"))
            elif k == i:
                parts.append(theme.css(f"<b style='color:{INK}'>{k + 1}&nbsp; {n}</b>"))
            else:
                parts.append(theme.css(f"<span style='color:{MUTED}'>{k + 1}&nbsp; {n}</span>"))
        self.steps.setText("&nbsp;&nbsp;&nbsp;&nbsp;›&nbsp;&nbsp;&nbsp;&nbsp;".join(parts))
        if i == 0:
            self.setWindowTitle("Design Wizard")

    def _remember(self) -> None:
        if self.settings is None:
            return
        if self.sel is not None:
            self.settings.setValue(SETTINGS + "last", self.sel.key)
        self.settings.setValue(SETTINGS + "planned", self.show_planned.isChecked())
        if hasattr(self, "fields"):
            self.settings.setValue(SETTINGS + "material", self.mat.currentText())
            for w, k in ((self.h, "h"), (self.t, "t"), (self.dmin, "dmin")):
                self.settings.setValue(SETTINGS + k, w.value())
