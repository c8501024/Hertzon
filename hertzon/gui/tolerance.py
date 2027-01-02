"""Optimization > Tolerance: the setup dialog and the results window (hertzon.solver.tolerance)."""
from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QLineEdit, QComboBox, QTabWidget, QWidget,
                               QTableWidget, QTableWidgetItem, QPushButton, QDialogButtonBox, QLabel, QHeaderView,
                               QMessageBox, QAbstractItemView)

from . import theme
from .optimization import ParametricResults, goal_solutions
from .props import TabbedPropertyGrid
from ..model import schema
from ..model.design import ParametricSetup
from ..model.expr import freq_text
from ..solver import tolerance as T

COLUMNS = ["Variable", "Nominal", "Lower", "Upper", "Group", "Moves with group", "Combine", "Kind", "Source",
           "Std. deviation"]
KEYS = ["variable", None, "lower", "upper", "group", "direction", "combine", "kind", "source"]
COMBINE, DEVIATION = 6, 9               # shown for the limits / for Monte Carlo
CALC_COLUMNS = ["Function", "Calculation", "Solution", "Start", "Stop"]
CALC_KEYS = ["func", "calc", "solution", "start", "stop"]
DIRECTIONS = {"+": "Same way", "-": "Opposite way"}


def new_tolerance(doc) -> ParametricSetup:
    des = doc.design
    names = {o.name for o in des.optimizations} | {o.name for o in des.parametrics}
    i = 1
    while f"Tolerance{i}" in names:
        i += 1
    ps = ParametricSetup(f"Tolerance{i}", setups=[s.name for s in des.setups if not s.eigen][:1])
    op = next((o for o in des.optimizations if o.goals), None)
    if op is not None:                          # what the design was made for: a start that can be changed
        ps.calcs = T.goal_calcs(op)
    return ps


def _table(columns: list[str], stretch: int) -> QTableWidget:
    t = QTableWidget(0, len(columns))
    t.setHorizontalHeaderLabels(columns)
    t.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.Stretch)
    t.verticalHeader().setVisible(False)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    return t


def _buttons(*pairs) -> QHBoxLayout:
    bl = QHBoxLayout()
    for text, tip, fn in pairs:
        b = QPushButton(text)
        b.setToolTip(tip)
        b.clicked.connect(lambda *_, fn=fn: fn())
        bl.addWidget(b)
    bl.addStretch(1)
    return bl


class ToleranceDialog(QDialog):
    """Tolerances of the variables, the results they are judged by, the setups and the options."""

    def __init__(self, parent, doc, ps, on_apply=None, original=None):
        super().__init__(parent)
        from ..solver.parametric import sweepable
        self.doc, self.ps, self.on_apply, self.original = doc, ps, on_apply, original
        des = doc.design
        self.variables = sweepable(doc.project, des)
        self.setWindowTitle(f"Tolerance: {ps.name}")
        lay = QVBoxLayout(self)
        top = QFormLayout()
        self.name = QLineEdit(ps.name)
        top.addRow("Name:", self.name)
        self.values = {**schema.defaults(schema.TOLERANCE), **schema.defaults(schema.PARAMETRIC), **ps.props}
        method = next(p for p in schema.TOLERANCE if p.name == "Method")
        self.method = QComboBox()
        self.method.addItems(method.choices)
        self.method.setCurrentText(self.values["Method"])
        self.method.setToolTip(method.help)
        self.method.currentTextChanged.connect(self._method_changed)
        top.addRow("Method:", self.method)
        lay.addLayout(top)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs)

        w = QWidget()
        wl = QVBoxLayout(w)
        self.tols = _table(COLUMNS, 8)
        for c, tip in {2: "Largest change downwards: -10%, -0.5mil or 0. A number without a unit has the unit of the variable",
                       3: "Largest change upwards: 10%, 0.5mil or 0",
                       4: "Variables with the same group name change together and count as one tolerance, such as the traces "
                          "and gaps of one etching",
                       5: "Opposite way: at the upper limit of the group this variable is at its lower one (a gap becomes narrower "
                          "when the traces become wider)",
                       6: f"Include the tolerance in all combinations of the limits (at most {T.MAX_COMBINED} tolerances)",
                       7: "What the variable is (optional)",
                       8: "Where the limits are from, such as the data sheet of the manufacturer (optional)",
                       9: "Standard deviation of the random values, from the distribution chosen in Options"}.items():
            self.tols.horizontalHeaderItem(c).setToolTip(tip)
        self.tols.setColumnWidth(5, self.tols.horizontalHeader().sectionSizeHint(5) + 12)
        wl.addWidget(self.tols)
        wl.addLayout(_buttons(("Add", "Add a tolerance", self._add), ("Delete", "Delete the selected tolerances",
                                                                     lambda: self._delete(self.tols)),
                              ("Group", "Let the selected variables change together", self._group)))
        hint = QLabel("The limits are changes from the nominal value, as your manufacturer guarantees them. Hertzon "
                      "assumes none." if self.variables else
                      "The design has no variable with a value. Define variables in Design Properties and use them in the model.")
        hint.setWordWrap(True)
        wl.addWidget(hint)
        self.tabs.addTab(w, "Tolerances")

        w = QWidget()
        wl = QVBoxLayout(w)
        self.calcs = _table(CALC_COLUMNS, 1)
        wl.addWidget(self.calcs)
        ops = [o for o in des.optimizations if o.goals]
        wl.addLayout(_buttons(("Add", "Add a result", self._add_calc),
                              ("Delete", "Delete the selected results", lambda: self._delete(self.calcs)),
                              *[(f"Goals of {o.name}", "Add the goals of this optimization", lambda o=o: self._add_goals(o))
                                for o in ops[:3]]))
        hint = QLabel("The results window shows how much every tolerance changes these results, such as Max of dB(S(1,1)) from "
                      "Start to Stop. For a resonance take its frequency: Frequency of Min or Frequency of Max.")
        hint.setWordWrap(True)
        wl.addWidget(hint)
        self.tabs.addTab(w, "Results")

        w = QWidget()
        wl = QVBoxLayout(w)
        wl.addWidget(QLabel("Setups solved for every variation:"))
        self.setups = _table(["Simulate", "Setup"], 1)
        self.setups.setEditTriggers(QAbstractItemView.NoEditTriggers)
        for s in des.setups:
            r = self.setups.rowCount()
            self.setups.insertRow(r)
            self.setups.setItem(r, 0, self._check(s.name in ps.setups))
            self.setups.setItem(r, 1, QTableWidgetItem(s.name))
        wl.addWidget(self.setups)
        self.tabs.addTab(w, "General")

        circuit = getattr(des, "kind", "3d") == "circuit"       # no fields and no solver processes of its own
        self.props = [p for p in schema.TOLERANCE if p is not method] + ([] if circuit else schema.PARAMETRIC)
        self.grid = TabbedPropertyGrid(self)
        self.grid.set(self.props, self.values, doc.evaluator())
        self.grid.changed.connect(lambda *_: self._update())
        self.tabs.addTab(self.grid, "Options")

        self.status = QLabel()
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Apply | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        bb.button(QDialogButtonBox.Apply).clicked.connect(self._apply)
        bb.button(QDialogButtonBox.Apply).setEnabled(on_apply is not None)
        lay.addWidget(bb)
        for t in ps.tolerances:
            self._add(t)
        for c in ps.calcs:
            self._add_calc(c)
        self.tols.itemChanged.connect(lambda *_: self._update())
        self._method_changed(self.method.currentText())
        self.resize(980, 520)

    # ---- rows ----
    @staticmethod
    def _check(on: bool) -> QTableWidgetItem:
        it = QTableWidgetItem()
        it.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        it.setCheckState(Qt.Checked if on else Qt.Unchecked)
        return it

    def _combo(self, table, r: int, c: int, items: list[str], text: str, editable: bool = False) -> QComboBox:
        cb = QComboBox()
        cb.addItems(items)
        cb.setEditable(editable)
        if text and text not in items:
            cb.addItem(text)
        cb.setCurrentText(text)
        cb.currentTextChanged.connect(lambda *_: self._update())
        table.setCellWidget(r, c, cb)
        return cb

    def _add(self, t: dict | None = None) -> None:
        used = {x["variable"] for x in self.tolerances()}
        free = next((v for v in self.variables if v not in used), None)
        if t is None and free is None:
            QMessageBox.information(self, "Tolerance", "Every variable with a value has a tolerance already."
                                    if self.variables else "The design has no variable with a value.")
            return
        t = t or {"variable": free}
        self.tols.blockSignals(True)
        r = self.tols.rowCount()
        self.tols.insertRow(r)
        for c, k in ((2, "lower"), (3, "upper"), (4, "group"), (8, "source")):
            self.tols.setItem(r, c, QTableWidgetItem(str(t.get(k, ""))))
        for c in (1, DEVIATION):
            it = QTableWidgetItem()
            it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            self.tols.setItem(r, c, it)
        self.tols.setItem(r, 6, self._check(str(t.get("combine", "True")) != "False"))
        self._combo(self.tols, r, 0, list(self.variables), t["variable"])
        self._combo(self.tols, r, 5, list(DIRECTIONS.values()), DIRECTIONS.get(t.get("direction", "+"), "Same way"))
        self._combo(self.tols, r, 7, list(schema.TOLERANCE_KINDS), t.get("kind", ""))
        self.tols.blockSignals(False)
        self._update()

    def _add_calc(self, c: dict | None = None) -> None:
        sols = goal_solutions(self.doc.design)
        c = c or {"func": "Max", "calc": "dB(S(1,1))", "solution": sols[0] if sols else ""}
        r = self.calcs.rowCount()
        self.calcs.insertRow(r)
        for k, key in ((1, "calc"), (3, "start"), (4, "stop")):
            self.calcs.setItem(r, k, QTableWidgetItem(str(c.get(key, ""))))
        self._combo(self.calcs, r, 0, list(schema.CALC_FUNCTIONS), c.get("func", "Value"))
        self._combo(self.calcs, r, 2, sols, c.get("solution", ""))
        for k in (0, 2):
            self.calcs.resizeColumnToContents(k)

    def _add_goals(self, op) -> None:
        have = self.calculations()
        for c in T.goal_calcs(op):
            if c not in have:
                self._add_calc(c)

    def _delete(self, table) -> None:
        for r in sorted({i.row() for i in table.selectedIndexes()}, reverse=True):
            table.removeRow(r)
        self._update()

    def _group(self) -> None:
        rows = sorted({i.row() for i in self.tols.selectedIndexes()})
        if len(rows) < 2:
            QMessageBox.information(self, "Group", "Select at least two tolerances.")
            return
        used = {t.get("group", "") for t in self.tolerances()} | set(self.variables)
        i = 1
        while f"Group{i}" in used:
            i += 1
        for r in rows:
            self.tols.item(r, 4).setText(f"Group{i}")

    def _read(self, table, r: int, c: int) -> str:
        w = table.cellWidget(r, c)
        if isinstance(w, QComboBox):            # an open cell editor is a cell widget too
            return w.currentText()
        it = table.item(r, c)
        return it.text().strip() if it is not None else ""

    def tolerances(self) -> list[dict]:
        out = []
        for r in range(self.tols.rowCount()):
            t = {k: self._read(self.tols, r, c) for c, k in enumerate(KEYS) if k not in (None, "combine")}
            t["direction"] = "-" if t["direction"] == DIRECTIONS["-"] else "+"
            t["combine"] = str(self.tols.item(r, 6).checkState() == Qt.Checked)
            out.append(t)
        return out

    def calculations(self) -> list[dict]:
        rows = [{k: self._read(self.calcs, r, c) for c, k in enumerate(CALC_KEYS)} for r in range(self.calcs.rowCount())]
        return [c for c in rows if c["calc"]]

    # ---- checking and storing ----
    def _trial(self) -> ParametricSetup:
        return ParametricSetup(self.name.text().strip(), props=dict(self.values), tolerances=self.tolerances())

    def _method_changed(self, method: str) -> None:
        self.values["Method"] = method
        self.grid.set(self.props, self.values, self.doc.evaluator())        # the options of the method
        self.tols.setColumnHidden(COMBINE, method == "Monte Carlo")
        self.tols.setColumnHidden(DEVIATION, method != "Monte Carlo")
        self._update()

    def _update(self) -> None:
        if not hasattr(self, "status"):
            return                              # while the window is made
        self.tols.blockSignals(True)
        for r in range(self.tols.rowCount()):
            self.tols.item(r, 1).setText(self.variables.get(self._read(self.tols, r, 0), ""))
            self.tols.cellWidget(r, 5).setEnabled(bool(self._read(self.tols, r, 4)))
            self.tols.item(r, DEVIATION).setText(self._deviation(r))
        self.tols.blockSignals(False)
        try:
            rows, info = T.plan(self._trial(), self.variables, self.doc.evaluator())
        except ValueError as e:
            self.status.setText(theme.css(f"<span style='color:#c0392b'>{escape(str(e))}</span>"))
            return
        text = f"{len(rows)} analyses." if self.tols.rowCount() else "Add the variables that have a tolerance."
        if T.is_monte_carlo(info) and self.tols.rowCount():
            text = f"{len(rows)} analyses: the nominal design and {T.distribution_text(info)} (Options)."
        note = info.get("note")
        self.status.setText(text + (theme.css(f"  <span style='color:#b36b00'>{escape(note)}</span>") if note else ""))

    def _deviation(self, r: int) -> str:
        t = self.tolerances()[r]
        try:
            return T.deviation_text(self._trial(), t, self.variables[t["variable"]], self.doc.evaluator())
        except (ValueError, KeyError):
            return ""                           # the message is below the table

    def _ok(self) -> None:
        if self._store():
            self.accept()

    def _apply(self) -> None:
        if self._store() and self.on_apply is not None:
            self.on_apply(self.ps)

    def _store(self) -> bool:
        des = self.doc.design
        name = self.name.text().strip()
        others = [o.name for o in des.optimizations] + \
                 [o.name for o in des.parametrics if o is not self.ps and o is not self.original]
        try:
            if not name or name in others:
                raise ValueError("The name is empty or already used.")
            trial = self._trial()
            if not trial.tolerances:
                raise ValueError("Add at least one tolerance.")
            T.plan(trial, self.variables, self.doc.evaluator())
        except ValueError as e:
            QMessageBox.warning(self, "Tolerance", str(e))
            return False
        self.ps.name, self.ps.tolerances, self.ps.calcs = name, trial.tolerances, self.calculations()
        self.ps.setups = [self.setups.item(r, 1).text() for r in range(self.setups.rowCount())
                          if self.setups.item(r, 0).checkState() == Qt.Checked]
        self.ps.props = dict(self.values)
        return True


def _levels_text(levels: dict) -> str:
    names = {-1: "lower", 1: "upper", -0.5: "half lower", 0.5: "half upper"}
    return ", ".join(f"{k} {names.get(v, v)}" for k, v in levels.items() if v) or "nominal design"


def influence_rows(table: dict) -> tuple[list[str], list[list[str]]]:
    """Header and rows of the table of the influences: the range of every result, then its change by every tolerance."""
    header = ["Result", "Tolerance", "At lower limit", "At upper limit", "Change at lower", "Change at upper"]
    out = []
    for a in T.assess(table):
        freq = a["calc"].startswith("Frequency of")
        show = lambda v, f=freq: "-" if v is None else freq_text(v) if f else f"{v:.4g}"  # noqa: E731
        n = a["nominal"]

        def change(v, f=freq, n=n):
            return "-" if v is None or n is None else f"{(v - n) / 1e6:+.4g} MHz" if f else f"{v - n:+.3g}"
        for t in sorted(a["tolerances"], key=lambda t: -max([abs(v - n) for v in (t["lower"], t["upper"])
                                                            if v is not None and n is not None] or [-1])):
            out.append([a["calc"], t["name"] + " alone", show(t["lower"]), show(t["upper"]), change(t["lower"]), change(t["upper"])])
        out.append([a["calc"], "All analyses, lowest to highest", show(a["min"]), show(a["max"]), change(a["min"]), change(a["max"])])
    return header, out


def statistics_rows(table: dict) -> tuple[list[str], list[list[str]]]:
    """Header and rows of the results of a Monte Carlo analysis."""
    header = ["Result", "Nominal", "Median", "5 %", "95 %", "Lowest", "Highest", "Lowest in", "Highest in", "Samples"]
    out = []
    for s in T.statistics(table):
        out.append([s["calc"], *(_value(s["calc"], s[k]) for k in ("nominal", "median", "5 %", "95 %", "min", "max")),
                    *("-" if s[k] is None else f"sample {s[k]}" for k in ("min_sample", "max_sample")), str(s["samples"])])
    return header, out


def _value(calc: str, v: float | None) -> str:
    return "-" if v is None else freq_text(v) if calc.startswith("Frequency of") else f"{v:.4g}"


class ToleranceResults(ParametricResults):
    """Range and influences, or the statistics of a Monte Carlo analysis, above the table of the analyses."""

    def __init__(self, win, name: str, folder, since=None, variables=None):
        super().__init__(win, name, folder, since, variables)
        self.setWindowTitle(f"Tolerance Results: {name}")
        lay = self.layout()
        self.hint.setText(f"The curves with their range are in Results > Create Report: Families <b>{name}</b>.")
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.influence = QTableWidget(0, 0)
        self.influence.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.influence.verticalHeader().setVisible(False)
        self.scope = QLabel()
        self.scope.setWordWrap(True)
        self.scope.setTextInteractionFlags(Qt.TextSelectableByMouse)
        for k, x in enumerate((self.summary, self.influence, self.scope)):
            lay.insertWidget(2 + k, x, 1 if x is self.influence else 0)
        self._stamp = None
        self.refresh()

    def refresh(self) -> None:
        super().refresh()
        if not hasattr(self, "scope"):
            return                              # while the window is made
        info = self.t.get("tolerance")
        random = T.is_monte_carlo(info)
        header, rows = (statistics_rows if random else influence_rows)(self.t) if info else ([], [])
        if random:                              # the names of the curves in a report
            for r, row in enumerate(self.t["variations"]):
                self.table.item(r, 0).setText(f"sample {row['sample']}" if row.get("sample") else "nominal")
            self.table.resizeColumnToContents(0)
        self.influence.setVisible(bool(rows))
        self.influence.setColumnCount(len(header))
        self.influence.setHorizontalHeaderLabels(header)
        self.influence.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                self.influence.setItem(r, c, QTableWidgetItem(v))
        self.influence.resizeColumnsToContents()
        self.scope.setText("\n".join(T.scope_text(info, self.t["variations"])) if info else "")
        lines = [f"{a['calc']}: nominal {self._text(a, 'nominal')}, from {self._text(a, 'min')} ({_levels_text(a['worst']['min'])}) "
                 f"to {self._text(a, 'max')} ({_levels_text(a['worst']['max'])})"
                 for a in T.assess(self.t) if a["worst"]] if info and not random else []
        self.summary.setText("\n".join(lines))

    @staticmethod
    def _text(a: dict, k: str) -> str:
        return _value(a["calc"], a[k])
