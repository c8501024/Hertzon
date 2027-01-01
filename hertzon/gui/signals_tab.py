"""The Signals tab of Edit Sources: what every port is connected to in operation, with a preview of waveform and spectrum."""
from __future__ import annotations

import copy
import dataclasses

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from . import theme
from ..model import schema, signals as SG

SERIES = ("R", "L", "C")


def shown_props(props: dict, data: dict) -> list[schema.Prop]:
    """The properties of a port that count for what it is connected to."""
    drive = props.get("Drive", "Open")
    out = []
    for p in schema.SIGNAL:
        if p.name != "Drive" and (p.name in SERIES) != (drive == "Passive") and drive != "Source" or \
                drive == "Open" and p.name != "Drive" or p.name == "Start" and not props.get("Start", "").strip():
            continue
        if p.name == "Column":
            p = dataclasses.replace(p, type="choice", choices=tuple(f"{f}{SG.SEP}{c}" for f, d in data.items() for c in d["columns"]))
        elif p.name in ("Low", "High") and drive == "Current":
            p = dataclasses.replace(p, label=f"{p.name} (A)")
        elif p.name in ("Low", "High"):
            p = dataclasses.replace(p, label=f"{p.name} (V)")
        out.append(p)
    return out


def summary(props: dict) -> str:
    drive = props.get("Drive", "Open")
    series = ", ".join(f"{k} {props[k]}" for k in SERIES if str(props.get(k, "")).strip())
    if drive == "Open":
        return ""
    if drive == "Passive":
        return series or "short circuit"
    lacks = [t for k, t in (("High", "High"), ("RiseTime", "Rise time"), ("FallTime", "Fall time")) if not props[k].strip()]
    wave = props["Column"] or "no waveform yet" if props["Waveform"] == "Data" else \
        f"missing: {', '.join(lacks)}" if lacks else f"{props['Low']} to {props['High']}, {props['DutyCycle']} %"
    return wave + (f"; {series}" if drive == "Source" and series else "")


class SignalsTab(QWidget):
    def __init__(self, design, ev, parent=None, why_not: str = ""):
        super().__init__(parent)
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure
        from .props import PropertyGrid
        self.ev = ev
        self.ports = [e.name for e in design.ports()]
        s = copy.deepcopy(SG.get(design)) or {"active": False, "Frequency": "", "ports": {}, "data": {}}
        for n in self.ports:
            s["ports"].setdefault(n, schema.defaults(schema.SIGNAL))
        self.signals = s
        self._looks: dict = {}                  # what the loaded waveforms look like, see _found
        lay = QVBoxLayout(self)
        note = QLabel(why_not or "What the ports are connected to in operation. The switches of a half bridge are ports: one with the "
                      "voltage, the other with the current of its waveform. The emission report and, if checked, field plots and far "
                      "fields use these signals; no new solve is needed. Select several ports to change them together.")
        note.setWordWrap(True)
        lay.addWidget(note)
        row = QHBoxLayout()
        self.active = QCheckBox("Use the signals for field plots and far fields")
        self.active.setToolTip("Every plot shows the harmonic of the switching frequency next to its own frequency. Off: the powers "
                               "and phases of the other tab")
        self.active.setChecked(s["active"])
        row.addWidget(self.active)
        row.addStretch(1)
        row.addWidget(QLabel("Switching frequency:"))
        self.freq = QLineEdit(s["Frequency"])
        self.freq.setPlaceholderText("from the waveforms")
        self.freq.setMaximumWidth(150)
        self.freq.editingFinished.connect(self._freq_edited)
        row.addWidget(self.freq)
        load = QPushButton("Load Waveforms...")
        load.setToolTip("A text file (CSV) of a circuit simulation or an oscilloscope: the time in the first column, voltages and "
                        "currents in the others. The selected ports get them as their waveforms, a current that in A")
        load.clicked.connect(self.load)
        row.addWidget(load)
        self.take = QPushButton("Trapezoid from Waveform")
        self.take.setToolTip("The selected ports get a trapezoid with the levels, the edges, their corners and the ringing of their waveforms: to try "
                             "what slower edges or less ringing change. For the comparison with a limit keep the waveforms, they are closer to the truth")
        self.take.clicked.connect(self._trapezoid)
        self.take.setEnabled(False)
        row.addWidget(self.take)
        lay.addLayout(row)
        split = QSplitter(Qt.Horizontal)
        self.table = QTableWidget(len(self.ports), 4)
        self.table.setHorizontalHeaderLabels(["Port", "Connected to", "Signal", "Belongs to"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.grid = PropertyGrid(self)
        self.grid.changed.connect(self._edited)
        split.addWidget(self.table)
        split.addWidget(self.grid)
        split.setSizes([500, 400])
        lay.addWidget(split, 3)
        theme.style_plots()
        self.fig = Figure(figsize=(7, 2.2), layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.fig)
        self.canvas.setMinimumHeight(170)
        lay.addWidget(self.canvas, 2)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        self._fill()
        self.table.itemSelectionChanged.connect(self._selected)
        for w in (self.active, self.freq, load, self.table, self.grid):
            w.setEnabled(not why_not)
        if self.ports:
            self.table.selectRow(0)

    # ---- values ------------------------------------------------------------------------------------------------------
    def value(self) -> dict | None:
        """The signals as entered, None when every port is open."""
        s = {**self.signals, "active": self.active.isChecked(), "Frequency": self.freq.text().strip()}
        s["ports"] = {n: p for n, p in s["ports"].items() if p["Drive"] != "Open" and n in self.ports}
        return s if s["ports"] else None

    def port(self) -> str:
        r = self.table.currentRow()
        return self.ports[r] if 0 <= r < len(self.ports) else ""

    # ---- editing -----------------------------------------------------------------------------------------------------
    def _fill(self) -> None:
        for r, n in enumerate(self.ports):
            p = self.signals["ports"][n]
            for c, text in enumerate((n, p["Drive"], summary(p), p["Group"] if p["Drive"] in SG.DRIVEN else "")):
                self.table.setItem(r, c, QTableWidgetItem(text))
        self.table.horizontalHeader().setStretchLastSection(False)       # off and on: the last column takes the rest again
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setStretchLastSection(True)

    def _selected(self) -> None:
        n = self.port()
        if n:
            p = self.signals["ports"][n]
            self.grid.set(shown_props(p, self.signals["data"]), p, self.ev)
            self.preview()

    def selected(self) -> list[str]:
        """The selected ports from the top; the one whose values are shown is always among them."""
        rows = {i.row() for i in self.table.selectedIndexes()} | {self.table.currentRow()}
        return [self.ports[r] for r in sorted(rows) if 0 <= r < len(self.ports)]

    def _takes(self, port: str, name: str) -> bool:
        """A change of this property at the port shown applies to this selected port, too: a current gets no level of a voltage."""
        p, shown = self.signals["ports"][port], self.signals["ports"][self.port()]
        if name in ("Low", "High", "Column") and (p["Drive"] == "Current") != (shown["Drive"] == "Current"):
            return False
        return name == "Drive" or any(q.name == name for q in shown_props(p, self.signals["data"]))

    def _edited(self, name: str, value: str) -> None:
        for n in self.selected():
            if n != self.port() and self._takes(n, name):
                self.signals["ports"][n][name] = value
        self._fill()
        if name in ("Drive", "Waveform"):
            for n in self.selected():
                p = self.signals["ports"][n]
                if name == "Waveform" and value == "Data" and not p["Column"]:
                    p["Column"] = SG.column_for(self.signals, p["Drive"])
            # deferred: the change comes from a combo box of the grid that is replaced
            QTimer.singleShot(0, self._selected)
        self.preview()

    def _found(self, port: str) -> dict:
        """What the loaded waveform of a port looks like (waveform_file.describe), {} without one."""
        p = self.signals["ports"].get(port)
        if p is None:
            return {}
        name, _, col = p.get("Column", "").partition(SG.SEP)
        d = self.signals["data"].get(name)
        if p["Drive"] not in SG.DRIVEN or p["Waveform"] != "Data" or d is None or col not in d["columns"]:
            return {}
        try:
            width = SG.bandwidth(port, p, self.ev)
        except SG.SignalError:                  # the preview says so
            width = None
        key = name, col, id(d), width
        if key not in self._looks:
            self._looks[key] = SG.describe(SG._apart(np.asarray(d["t"], float)), d["columns"][col], width)
        return self._looks[key]

    def _trapezoid(self) -> None:
        found = self._found(self.port())
        for n in self.selected():
            p, looks = self.signals["ports"][n], self._found(n)
            if "duty" in looks:
                p.update(SG.trapezoid(looks, "A" if p["Drive"] == "Current" else "V"))
        own, text = 1e-3 * found["frequency"], self.freq.text().strip()
        try:
            here = 1e-3 / SG.period({**self.signals, "Frequency": text}, self.ev) if text else None
        except SG.SignalError:
            here = None
        if here is None or abs(here - own) > 0.05 * own and QMessageBox.question(
                self, "Trapezoid from Waveform", f"The waveform switches at {own:.4g} kHz, but the switching frequency is {here:.4g} kHz.\n\n"
                f"Use {own:.4g} kHz?") == QMessageBox.Yes:
            self.freq.setText(f"{own:.5g}kHz")
        self._fill()
        self._selected()

    def _freq_edited(self) -> None:
        self.signals["Frequency"] = self.freq.text().strip()
        self.preview()

    def load(self, _=False, path: str = "") -> None:
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Load Waveforms", "", "Waveforms (*.csv *.txt *.dat *.tsv);;All files (*)")
        if not path:
            return
        from pathlib import Path
        from . import busy
        try:
            d = busy.run(lambda: SG.read_csv(Path(path)))
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Load Waveforms", str(e))
            return
        name = Path(path).name
        self.signals["data"][name] = d
        ports = [self.signals["ports"][n] for n in self.selected()]
        for p in ports:
            if p["Drive"] in SG.DRIVEN and not p["Column"]:
                p.update(Waveform="Data", Column=SG.column_for(self.signals, p["Drive"], name))
        self._fill()
        self._selected()
        text = [f"{name}: {len(d['t'])} points, {', '.join(d['columns'])}.", *(x + "." for x in d["notes"])]
        if not any(p["Waveform"] == "Data" and p["Column"].partition(SG.SEP)[0] == name for p in self.signals["ports"].values()):
            text.append("No port has it yet: choose Data as the waveform of a port and then its column.")
        self.info.setText(" ".join([*text, self.info.text()]))

    # ---- preview -----------------------------------------------------------------------------------------------------
    def preview(self) -> None:
        """One period and the spectrum of the selected port."""
        self.fig.clear()
        n = self.port()
        s, text = {**self.signals, "Frequency": self.freq.text().strip()}, ""
        p = s["ports"].get(n)
        found = self._found(n)
        self.take.setEnabled("duty" in found)
        if p is not None and p["Drive"] in SG.DRIVEN:
            unit = "A" if p["Drive"] == "Current" else "V"
            try:
                notes: list = []
                T = SG.period(s, self.ev)
                t, v = SG.waveform(s, n, self.ev, T=T)
                k = np.unique(np.round(np.geomspace(1, max(2, min(1e9 * T, 2e5)), 1200)).astype(int))
                c = np.abs(SG.harmonics(s, n, self.ev, k, T, notes))
                a, b = self.fig.subplots(1, 2)
                scale, tu = next(((x, u) for x, u in ((1e3, "ms"), (1e6, "us"), (1e9, "ns")) if T * x >= 1), (1e12, "ps"))
                a.plot(t * scale, v, lw=1.2)
                a.set_xlabel(f"Time [{tu}]")
                a.set_ylabel(f"[{unit}]")
                b.plot(k / T / 1e6, 20 * np.log10(np.maximum(c, 1e-12) * 1e6), lw=0.8)
                b.set_xscale("log")
                b.set_xlabel("Freq [MHz]")
                b.set_ylabel(f"[dBµ{unit}]")
                top = float(np.max(20 * np.log10(np.maximum(c, 1e-12) * 1e6)))
                b.set_ylim(top - 140, top + 10)
                for ax in (a, b):
                    ax.grid(True, alpha=0.4)
                    ax.tick_params(labelsize=8)
                    ax.xaxis.label.set_size(8)
                    ax.yaxis.label.set_size(8)
                notes = [*([SG.describe_text(found, unit)] if found else []), *SG.known({**s, "ports": {n: p}}, self.ev, T, 1e9), *notes]
                text = " ".join([f"Period {T * scale:.6g} {tu} ({1e-3 / T:.6g} kHz).", *(x + "." for x in notes)])
            except Exception as e:  # noqa: BLE001  (shown where the preview would be)
                self.fig.clear()
                text = theme.css(f"<span style='color:#c0392b'>{str(e).rstrip('.')}.</span>")
        if len(self.selected()) > 1:
            text = f"{text} A change applies to all {len(self.selected())} selected ports.".strip()
        try:
            warn = SG.hints(s, self.ports, self.ev, SG.period(s, self.ev))
        except Exception:  # noqa: BLE001  (something is missing: shown at its port)
            warn = []
        self.info.setText(text + theme.css("".join(f"<br><span style='color:#b36b00'>{x}.</span>" for x in warn)))
        self.canvas.draw_idle()
