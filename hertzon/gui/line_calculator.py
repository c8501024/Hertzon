"""Tools > Transmission Line Calculator: a calculator for microstrip, coupled microstrip, stripline, coplanar
waveguide (with and without ground), coaxial line, rectangular waveguide and SIW (hertzon.model.line_calc).

Analysis is live: every change of a value updates the results. Synthesis finds the chosen dimension for a wanted
impedance (or cutoff frequency for the guides), and the length for a wanted electrical length. Nothing is
written into the project; the dialog stays open beside the main window."""
from __future__ import annotations

import math

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from ..model import line_calc as LC
from ..model.expr import Evaluator
from .theme import MUTED

WARN = "#b85c00"
TARGET_LABELS = {"Z0": ("Impedance Z0", "50ohm"), "Z0e": ("Even mode Z0e", "70ohm"),
                 "Z0o": ("Odd mode Z0o", "36ohm"), "fc": ("TE10 cutoff fc", "7GHz")}


def _substrates() -> list[tuple[str, str, str]]:
    """(name, permittivity, loss tangent) of the dielectrics of the material library."""
    from ..model import materials as M
    out = []
    for m in M.SYSTEM_BY_NAME.values():
        try:
            if float(m.conductivity) == 0 and not m.pec and float(m.permittivity) > 1.0001:
                out.append((m.name, m.permittivity, m.loss_tangent))
        except ValueError:
            continue
    return out


class LineCalculatorDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Transmission Line Calculator")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.ev = Evaluator(model_unit="mm")
        self.texts: dict[str, dict[str, str]] = {}           # the entries of each line type while the dialog lives
        self.fields: dict[str, QLineEdit] = {}
        self.targets: dict[str, QLineEdit] = {}

        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.kind = QComboBox()
        self.kind.addItems(list(LC.TYPES))
        top.addWidget(QLabel("Line type"))
        top.addWidget(self.kind, 1)
        lay.addLayout(top)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet(f"color: {MUTED};")
        lay.addWidget(self.note)

        body = QHBoxLayout()
        left = QVBoxLayout()
        self.geo_box = QGroupBox("Cross-section and material")
        self.geo = QFormLayout(self.geo_box)
        left.addWidget(self.geo_box)

        fb = QGroupBox("Frequency and length")
        ff = QFormLayout(fb)
        self.freq = QLineEdit("10GHz")
        self.length = QLineEdit("10mm")
        self.length.setToolTip("Physical length of the line: its electrical length, loss and delay are shown")
        ff.addRow("Frequency", self.freq)
        ff.addRow("Physical length", self.length)
        left.addWidget(fb)

        sb = QGroupBox("Synthesis")
        self.syn = QGridLayout(sb)
        left.addWidget(sb)
        left.addStretch(1)
        body.addLayout(left, 1)

        rb = QGroupBox("Results")
        rl = QVBoxLayout(rb)
        self.res = QFormLayout()
        rl.addLayout(self.res)
        self.warn = QLabel()
        self.warn.setWordWrap(True)
        self.warn.setStyleSheet(f"color: {WARN};")
        rl.addWidget(self.warn)
        rl.addStretch(1)
        rb.setMinimumWidth(340)
        body.addWidget(rb, 1)
        lay.addLayout(body)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        bottom.addWidget(close)
        lay.addLayout(bottom)

        self.freq.textChanged.connect(self._analyze)
        self.length.textChanged.connect(self._analyze)
        self.kind.currentTextChanged.connect(self._set_kind)
        self._current = ""
        self.result = None
        self._set_kind(self.kind.currentText())
        self.resize(820, 560)

    # ---- building the entries of a line type ------------------------------------------------------------
    def _clear(self, form) -> None:
        while form.count():
            it = form.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()                  # at once; deleteLater only runs in the next event loop turn
                w.setParent(None)
                w.deleteLater()

    def _set_kind(self, kind: str) -> None:
        if self._current:
            self.texts[self._current] = {k: e.text() for k, e in self.fields.items()} | \
                {"_t_" + k: e.text() for k, e in self.targets.items()} | {"_deg": self.deg.text()}
        self._current = kind
        t = LC.TYPES[kind]
        saved = self.texts.get(kind, {})
        self.note.setText(t.note)
        self._clear(self.geo)
        self.fields = {}
        if t.substrate:
            lib = QComboBox()
            lib.addItem("(material library)", None)
            for name, er, tand in _substrates():
                lib.addItem(name, (er, tand))
            lib.setToolTip("Fills permittivity and loss tangent from the material library")
            lib.currentIndexChanged.connect(lambda _i, c=lib: self._from_library(c))
            self.geo.addRow("Substrate", lib)
        for p in t.params:
            e = QLineEdit(saved.get(p.key, p.default))
            if p.tip:
                e.setToolTip(p.tip)
            e.textChanged.connect(self._analyze)
            self.fields[p.key] = e
            self.geo.addRow(p.label, e)

        self._clear(self.syn)
        self.targets = {}
        row = 0
        for k in t.targets:
            label, default = TARGET_LABELS[k]
            e = QLineEdit(saved.get("_t_" + k, default))
            self.targets[k] = e
            self.syn.addWidget(QLabel(label), row, 0)
            self.syn.addWidget(e, row, 1, 1, 2)
            row += 1
        self.solve = QComboBox()
        self.solve.setToolTip("The dimension the synthesis changes; all other values are kept")
        if kind == "Coupled microstrip":
            self.solve.addItem("W and S", ("W", "S"))
        else:
            for k in t.solvable:
                self.solve.addItem(next(p.label for p in t.params if p.key == k), k)
        self.go = QPushButton("Synthesize")
        self.go.clicked.connect(self._synthesize)
        self.syn.addWidget(QLabel("Solve for"), row, 0)
        self.syn.addWidget(self.solve, row, 1)
        self.syn.addWidget(self.go, row, 2)
        row += 1
        self.deg = QLineEdit(saved.get("_deg", "90deg"))
        go_len = QPushButton("Length")
        go_len.setToolTip("Sets the physical length to this electrical length at the frequency")
        go_len.clicked.connect(self._length)
        self.syn.addWidget(QLabel("Electrical length"), row, 0)
        self.syn.addWidget(self.deg, row, 1)
        self.syn.addWidget(go_len, row, 2)
        row += 1
        self.syn_msg = QLabel()
        self.syn_msg.setWordWrap(True)
        self.syn.addWidget(self.syn_msg, row, 0, 1, 3)
        self._analyze()

    def _from_library(self, combo: QComboBox) -> None:
        d = combo.currentData()
        if d and "Er" in self.fields:
            self.fields["Er"].setText(str(d[0]))
            self.fields["TanD"].setText(str(d[1]))

    # ---- values -------------------------------------------------------------------------------------------
    def values(self) -> dict[str, float]:
        out = {}
        for p in LC.TYPES[self._current].params:
            txt = self.fields[p.key].text()
            out[p.key] = self.ev.length(txt) if p.kind == "length" else self.ev.value(txt)
            if p.kind == "length" and out[p.key] <= 0:
                raise ValueError(f"{p.label} must be positive")
        if out.get("Er", 1) < 1:
            raise ValueError("the permittivity must be at least 1")
        return out

    def frequency(self) -> float:
        f = self.ev.freq(self.freq.text())
        if f <= 0:
            raise ValueError("the frequency must be positive")
        return f

    def _analyze(self) -> None:
        self._clear(self.res)
        try:
            v, f = self.values(), self.frequency()
            ln = self.ev.length(self.length.text()) if self.length.text().strip() else 0.0
            r = LC.analyze(self._current, v, f, max(ln, 0.0))
        except Exception as e:  # noqa: BLE001 (incomplete input while typing)
            self.warn.setText(str(e))
            return
        for label, text in r.rows:
            val = QLabel(text)
            val.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.res.addRow(label, val)
        self.warn.setText("\n".join(r.warnings))
        self.result = r

    def _set_length_text(self, e: QLineEdit, metres: float) -> None:
        e.setText(f"{metres * 1e3:.5g}mm")

    def _synthesize(self) -> None:
        try:
            v, f = self.values(), self.frequency()
            tg = {}
            for k, e in self.targets.items():
                tg[k] = self.ev.freq(e.text()) if k == "fc" else self.ev.value(e.text())
            solve = self.solve.currentData()
            out = LC.synthesize(self._current, v, f, solve, tg)
        except Exception as e:  # noqa: BLE001
            self.syn_msg.setStyleSheet(f"color: {WARN};")
            self.syn_msg.setText(str(e))
            return
        keys = solve if isinstance(solve, tuple) else (solve,)
        for k in keys:
            self._set_length_text(self.fields[k], out[k])
        self.syn_msg.setStyleSheet(f"color: {MUTED};")
        self.syn_msg.setText("Set " + ", ".join(f"{k} = {out[k] * 1e3:.5g} mm" for k in keys))

    def _length(self) -> None:
        try:
            deg = math.degrees(self.ev.angle(self.deg.text()))
            ln = LC.length_for(self._current, self.values(), self.frequency(), deg)
        except Exception as e:  # noqa: BLE001
            self.syn_msg.setStyleSheet(f"color: {WARN};")
            self.syn_msg.setText(str(e))
            return
        self._set_length_text(self.length, ln)
        self.syn_msg.setStyleSheet(f"color: {MUTED};")
        self.syn_msg.setText(f"Length of {deg:g} deg: {ln * 1e3:.5g} mm")
