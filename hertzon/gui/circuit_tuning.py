"""Circuit tuning (#728): sliders for design variables and part values of a circuit, the reports follow live.

A circuit is solved in milliseconds, so the tuned response is not a derivative model as in a 3D design: every
slider move solves the circuit again with the slider values (on a copy of the design; the design itself changes
only with Apply to Design). The tuned curves go to the reports the same way as Derivative Tuning (TuningState):
the reports on the tuned solution draw them over the solved ones, and a report can plot against a tuned
parameter."""
from __future__ import annotations

import copy
import time

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QGroupBox,
                               QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
                               QScrollArea, QSlider, QSpinBox, QVBoxLayout, QWidget)

from ..model import circuit as CK
from ..solver.optimization import fmt_value, split_value
from .tuning import STEPS, tuning_state

# part properties that name things or choose a model: not tunable
_NOT_VALUES = {"Subst", "File", "Net", "Num", "Design", "Solution", "Model", "Pins", "Params", "Section", "OSDI",
               "Kind", "Backed", "PortNames", "Ports", "Thumbnail", "Name"}
MAX_PARAMS = 12


def tunable_parameters(design) -> list[tuple[str, str, str]]:
    """(key, label, value) of what can be tuned: design variables and part values with a plain number (and unit).
    key: "var:<name>" or "part:<part>:<property>"."""
    out = [(f"var:{k}", k, v) for k, v in design.variables.items() if split_value(v) is not None]
    for c in design.components:
        unused = CK.unused_values(design, c)
        for k, v in c.props.items():
            if k in _NOT_VALUES or k in unused or split_value(v) is None:
                continue
            out.append((f"part:{c.name}:{k}", f"{c.name}.{k}", v))
    return out


def set_parameter(design, key: str, value: str) -> None:
    kind, _, rest = key.partition(":")
    if kind == "var":
        design.variables[rest] = value
    else:
        part, _, prop = rest.partition(":")
        next(c for c in design.components if c.name == part).props[prop] = value


def get_parameter(design, key: str) -> str | None:
    kind, _, rest = key.partition(":")
    if kind == "var":
        return design.variables.get(rest)
    part, _, prop = rest.partition(":")
    c = next((c for c in design.components if c.name == part), None)
    return None if c is None else c.props.get(prop)


class CircuitTuning:
    """S-parameters of a circuit at offsets of its parameters, solved directly. Offers what the reports use of a
    derivative tuning model (variables, values, units, ranges, freq, sparams, sweep_variable)."""

    def __init__(self, project, design, setup: str, sweep: str, keys: list[str], span: float = 0.5):
        from ..solver.circuit import sweep_frequencies
        self.project = project
        self.design = copy.deepcopy(design)          # the analyzed design: sliders move away from it
        self.keys = list(keys)
        labels = dict((k, lab) for k, lab, _ in tunable_parameters(design))
        self.variables = [labels[k] for k in self.keys]
        vals = [split_value(get_parameter(design, k)) for k in self.keys]
        self.values = np.array([v[0] for v in vals], float)
        self.units = [v[1] for v in vals]
        turn = {"deg": 180.0, "rad": np.pi}          # a phase of 0, such as that of a heater, goes once around
        reach = [span * abs(v) if v else turn.get(u, 1.0) for v, u in zip(self.values, self.units)]
        self.ranges = np.array([(-r, r) for r in reach], float)
        self.caps = (True, True)
        self.ff = None
        self.grid = None
        st = design.setup(setup)
        sw = next(x for x in st.sweeps if x.name == sweep)
        self.freq = np.asarray(sweep_frequencies(sw.props, design.evaluator(project)), float)
        self.freq_out = self.freq
        self.meta = {"ports": [], "variables": self.variables}
        self._cache: dict = {}
        self.last_time = 0.0

    def design_at(self, dp) -> object:
        d = copy.deepcopy(self.design)
        for k, v0, u, x in zip(self.keys, self.values, self.units, np.asarray(dp, float)):
            set_parameter(d, k, fmt_value(v0 + x, u))
        return d

    def _solve(self, dp, freqs):
        from ..solver.circuit import analyze
        key = (tuple(np.round(np.asarray(dp, float), 12)), float(freqs[0]), len(freqs))
        hit = self._cache.get(key)
        if hit is None:
            t = time.perf_counter()
            res = analyze(self.project, self.design_at(dp), np.asarray(freqs, float))
            self.last_time = time.perf_counter() - t
            if not self.meta["ports"]:
                self.meta["ports"] = [{"name": n, "number": i + 1, "kind": "Circuit Port", "modes": 1}
                                      for i, n in enumerate(res.ports)]
            hit = (res.S, res.z0)
            if len(self._cache) > 64:
                self._cache.clear()
            self._cache[key] = hit
        return hit

    def sparams(self, dp) -> tuple[np.ndarray, np.ndarray]:
        return self._solve(dp, self.freq)

    def sweep_variable(self, k: int, i: int, values, dp) -> tuple[np.ndarray, np.ndarray]:
        Ss, z = [], None
        for x in np.asarray(values, float):
            d1 = np.array(dp, float)
            d1[i] = x
            S, z = self._solve(d1, self.freq[[k]])
            Ss.append(S[0])
        return np.array(Ss), z

    def has_farfield(self, *_a) -> bool:
        return False


class CircuitTuningPanel(QWidget):
    """Dock panel of a circuit design: check parameters, move their sliders, the reports follow."""

    def __init__(self, win, setup: str | None = None, sweep: str | None = None):
        super().__init__(win)
        self.win = win
        self.state = tuning_state(win.doc)
        self.model: CircuitTuning | None = None
        self.rows: list[dict] = []
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        page_scroll = QScrollArea()
        page_scroll.setWidgetResizable(True)
        page_scroll.setFrameShape(QFrame.NoFrame)
        page = QWidget()
        page_scroll.setWidget(page)
        outer.addWidget(page_scroll)
        lay = QVBoxLayout(page)
        top = QGroupBox("Circuit")
        g = QGridLayout(top)
        self.setup = QComboBox()
        self.sweep = QComboBox()
        self.span = QSpinBox()
        self.span.setRange(5, 95)
        self.span.setValue(50)
        self.span.setSuffix(" %")
        self.span.setToolTip("Slider range: the value at the start plus and minus this part of it")
        self.params = QListWidget()
        self.params.setSelectionMode(QAbstractItemView.NoSelection)
        self.params.setMinimumHeight(90)
        g.addWidget(QLabel("Setup"), 0, 0)
        g.addWidget(self.setup, 0, 1)
        g.addWidget(QLabel("Sweep"), 1, 0)
        g.addWidget(self.sweep, 1, 1)
        g.addWidget(QLabel("Range"), 2, 0)
        g.addWidget(self.span, 2, 1)
        g.addWidget(QLabel("Tune"), 3, 0, Qt.AlignTop)
        g.addWidget(self.params, 3, 1)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        g.addWidget(self.info, 4, 0, 1, 2)
        lay.addWidget(top)
        self.slider_box = QGroupBox("Values")
        self.slider_grid = QGridLayout(self.slider_box)
        lay.addWidget(self.slider_box, 1)
        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: #777;")
        lay.addWidget(self.hint)
        bl = QHBoxLayout()
        self.b_reset = QPushButton("Reset All")
        self.b_apply = QPushButton("Apply to Design")
        self.b_apply.setToolTip("Set the variables and part values to the slider values and analyze the circuit")
        bl.addWidget(self.b_reset)
        bl.addWidget(self.b_apply)
        lay.addLayout(bl)
        self._timer = QTimer(self)                      # coalesce slider moves into one solve
        self._timer.setSingleShot(True)
        self._timer.setInterval(10)
        self._timer.timeout.connect(self._publish)
        self.setup.currentTextChanged.connect(lambda *_: (self._fill_sweeps(None), self.load()))
        self.sweep.currentIndexChanged.connect(lambda *_: self.load())
        self.params.itemChanged.connect(lambda *_: self.load())
        self.span.valueChanged.connect(lambda *_: self.load())
        self.b_reset.clicked.connect(self.reset)
        self.b_apply.clicked.connect(self.apply)
        self.select(setup, sweep)
        page_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        page_scroll.setMinimumWidth(page.minimumSizeHint().width() + page_scroll.verticalScrollBar().sizeHint().width())

    # ---- choice ---------------------------------------------------------------------------------
    def select(self, setup: str | None, sweep: str | None) -> None:
        des = self.win.des
        self.setup.blockSignals(True)
        keep = self.setup.currentText()
        self.setup.clear()
        self.setup.addItems([s.name for s in des.setups])
        self.setup.setCurrentText(setup or keep)
        self.setup.blockSignals(False)
        self._fill_sweeps(sweep or self.sweep.currentText() or None)
        self._fill_params(self.checked())
        self.load()

    def _fill_sweeps(self, want: str | None) -> None:
        self.sweep.blockSignals(True)
        self.sweep.clear()
        try:
            st = self.win.des.setup(self.setup.currentText())
            self.sweep.addItems([sw.name for sw in st.sweeps if sw.props.get("Enabled", "True") == "True"])
        except Exception:  # noqa: BLE001
            pass
        if want and self.sweep.findText(want) >= 0:
            self.sweep.setCurrentText(want)
        self.sweep.blockSignals(False)

    def _fill_params(self, checked: list[str]) -> None:
        self.params.blockSignals(True)
        self.params.clear()
        for key, label, value in tunable_parameters(self.win.des):
            it = QListWidgetItem(f"{label} = {value}")
            it.setData(Qt.UserRole, key)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if key in checked else Qt.Unchecked)
            self.params.addItem(it)
        self.params.blockSignals(False)

    def checked(self) -> list[str]:
        return [self.params.item(i).data(Qt.UserRole) for i in range(self.params.count())
                if self.params.item(i).checkState() == Qt.Checked]

    def solution(self) -> str:
        return f"{self.setup.currentText()} : {self.sweep.currentText()}"

    # ---- model ----------------------------------------------------------------------------------
    def load(self) -> None:
        """A new tuning of the checked parameters, starting at their values in the design."""
        keys = self.checked()
        self.model = None
        self.info.setText("")
        if len(keys) > MAX_PARAMS:
            self.info.setText(f"Tune at most {MAX_PARAMS} parameters at a time.")
            keys = []
        if keys and self.setup.currentText() and self.sweep.currentText():
            if not self._solved():
                self.win.analyze_circuit([self.setup.currentText()])   # fast: the reports need a solution
            if self._solved():
                try:
                    self.model = CircuitTuning(self.win.doc.project, self.win.des, self.setup.currentText(),
                                               self.sweep.currentText(), keys, self.span.value() / 100)
                    self.model.sparams(np.zeros(len(keys)))
                    self.info.setText(f"Each slider move solves the circuit again ({len(self.model.freq)} "
                                      f"frequencies, {self.model.last_time * 1e3:.0f} ms).")
                except Exception as e:  # noqa: BLE001
                    self.model = None
                    self.info.setText(f"The circuit cannot be solved: {e}")
        elif not keys:
            self.info.setText("Check the variables and part values to tune.")
        self._build_sliders()
        self.state.set_model(self.model, self.solution())
        self._show_hint()

    def _solved(self) -> bool:
        from ..solver.results import ResultStore, results_dir, _safe
        doc = self.win.doc
        if not doc.project.path:
            return False
        sols = ResultStore(results_dir(doc.project.path, doc.design_name, self.setup.currentText())).solutions()
        return _safe(self.sweep.currentText()) in sols

    def _show_hint(self) -> None:
        if self.model is None:
            self.hint.setText("")
            return
        from .tuning import same_solution
        open_on = [w for w in getattr(self.win, "report_tabs", {}).values()
                   if same_solution(w.sol.currentText(), self.solution())]
        self.hint.setText("The reports on " + self.solution() + " show the tuned curves (solid) over the solved "
                          "ones (dashed)." if open_on else
                          "Open a report on " + self.solution() + " to see the tuned curves.")

    def _build_sliders(self) -> None:
        while self.slider_grid.count():
            w = self.slider_grid.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self.rows = []
        m = self.model
        if m is None:
            return
        for i, name in enumerate(m.variables):
            lo, hi = m.ranges[i]
            v0, unit = m.values[i], m.units[i]
            lab = QLabel(name)
            sl = QSlider(Qt.Horizontal)
            sl.setRange(0, STEPS)
            sp = QDoubleSpinBox()
            sp.setDecimals(4)
            sp.setRange(-1e15, 1e15)
            sp.setSingleStep((hi - lo) / 100 or 0.01)
            sp.setSuffix(f" {unit}" if unit else "")
            sp.setKeyboardTracking(False)
            row = {"slider": sl, "spin": sp, "lo": lo, "hi": hi, "v0": v0}
            self.rows.append(row)
            self._set_row(row, 0.0)
            sl.valueChanged.connect(lambda n, r=row: self._slider_moved(r, n))
            sp.valueChanged.connect(lambda v, r=row: self._spin_changed(r, v))
            self.slider_grid.addWidget(lab, i, 0)
            self.slider_grid.addWidget(sl, i, 1)
            self.slider_grid.addWidget(sp, i, 2)

    def _set_row(self, row: dict, dp: float) -> None:
        sl, sp = row["slider"], row["spin"]
        for w in (sl, sp):
            w.blockSignals(True)
        sp.setValue(row["v0"] + dp)
        frac = (dp - row["lo"]) / ((row["hi"] - row["lo"]) or 1.0)
        sl.setValue(int(round(min(max(frac, 0.0), 1.0) * STEPS)))
        for w in (sl, sp):
            w.blockSignals(False)
        row["dp"] = dp

    def _slider_moved(self, row: dict, n: int) -> None:
        dp = row["lo"] + (row["hi"] - row["lo"]) * n / STEPS
        row["dp"] = dp
        row["spin"].blockSignals(True)
        row["spin"].setValue(row["v0"] + dp)
        row["spin"].blockSignals(False)
        self._timer.start()

    def _spin_changed(self, row: dict, v: float) -> None:
        self._set_row(row, v - row["v0"])
        self._timer.start()

    def offsets(self) -> np.ndarray:
        return np.array([r.get("dp", 0.0) for r in self.rows], float)

    def _publish(self) -> None:
        if self.model is None:
            return
        m = self.model
        dp = self.offsets()
        texts = [f"{m.variables[i]} = {fmt_value(m.values[i] + dp[i], m.units[i])}"
                 for i in range(len(dp)) if dp[i] != 0]
        try:
            m.sparams(dp)                               # solved here, so an error shows in the panel
        except Exception as e:  # noqa: BLE001
            self.info.setText(f"The circuit cannot be solved with these values: {e}")
            return
        self.info.setText(f"Solved in {m.last_time * 1e3:.0f} ms ({len(m.freq)} frequencies).")
        self.state.set_offsets(dp, texts)

    def reset(self) -> None:
        for r in self.rows:
            self._set_row(r, 0.0)
        self._publish()

    def apply(self) -> None:
        """Write the slider values into the design and analyze it: the solved curves are the tuned ones."""
        m = self.model
        if m is None:
            return
        dp = self.offsets()
        if not np.any(dp != 0):
            return
        doc = self.win.doc
        doc.checkpoint()
        for k, v0, u, x in zip(m.keys, m.values, m.units, dp):
            set_parameter(doc.design, k, fmt_value(v0 + x, u))
        if any(k.startswith("var:") for k, x in zip(m.keys, dp) if x):
            doc.commit("variables")
        if any(k.startswith("part:") for k, x in zip(m.keys, dp) if x):
            doc.commit("circuit", geometry=False)
        self.win.msgs.add("info", "Tuned values set: " + ", ".join(
            f"{n} = {fmt_value(v0 + x, u)}" for n, v0, u, x in zip(m.variables, m.values, m.units, dp) if x))
        self.win.analyze_circuit([self.setup.currentText()])
        keys = self.checked()
        self._fill_params(keys)
        self.load()
