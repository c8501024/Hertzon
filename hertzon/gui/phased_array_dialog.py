"""Tools > Phased Array Calculator: a large flat panel (satellite user terminal, radar panel) from one element of its
lattice (hertzon.model.phased_array). The element comes from the scan sweep of a unit cell design (Design Wizard >
Phased array element, parametric setup ScanCheck) or is ideal; the panel shows its layout with the element phases,
the pattern cuts, the gain over the scan angle and the figures of the beam, and exports the element table for the
beamformer and the copper of the panel as Gerber."""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..model import phased_array as PA
from . import busy, theme


def _num(v: float, lo: float, hi: float, dec: int = 3, suffix: str = "", step: float | None = None) -> QDoubleSpinBox:
    w = QDoubleSpinBox()
    w.setRange(lo, hi)
    w.setDecimals(dec)
    w.setValue(v)
    if suffix:
        w.setSuffix(" " + suffix)
    if step:
        w.setSingleStep(step)
    w.setKeyboardTracking(False)
    return w


def unit_cells(project) -> list[tuple[str, str]]:
    """(design, parametric setup) of the project that sweep scan_theta: the unit cells with a scan sweep."""
    out = []
    for d in project.designs:
        for ps in getattr(d, "parametrics", []):
            if any(e.get("variable") == "scan_theta" for e in ps.sweeps):
                out.append((d.name, ps.name))
    return out


class PhasedArrayDialog(QDialog):
    def __init__(self, parent, project, project_path: str = ""):
        super().__init__(parent)
        self.project, self.project_path = project, project_path
        self.setWindowTitle("Phased Array Calculator")
        self.element = PA.ElementModel()
        self.element_text = "Ideal element (matched at every scan angle, cos theta)"
        d = PA.ArraySpec()
        top = QHBoxLayout(self)
        left = QVBoxLayout()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        inner.setLayout(left)
        scroll.setWidget(inner)
        scroll.setMinimumWidth(420)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        top.addWidget(scroll)

        g = QGroupBox("Aperture")
        f = QFormLayout(g)
        self.f = _num(d.f_ghz, 0.1, 300, 4, "GHz", 0.1)
        self.lattice = QComboBox()
        self.lattice.addItems(PA.LATTICES)
        self.spacing = _num(d.spacing, 0.1, 1000, 3, "mm", 0.1)
        self.scan_max = _num(60, 0, 89, 1, "deg")
        auto = QPushButton("From scan range")
        auto.setToolTip("Largest spacing without a grating lobe up to the scan angle at this frequency")
        auto.clicked.connect(self._auto_spacing)
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(self.spacing)
        rl.addWidget(self.scan_max)
        rl.addWidget(auto)
        self.outline = QComboBox()
        self.outline.addItems(PA.OUTLINES)
        self.size = _num(d.size, 1, 100000, 1, "mm", 10)
        self.height = _num(d.height, 1, 100000, 1, "mm", 10)
        self.n_label = QLabel("")
        f.addRow("Frequency", self.f)
        f.addRow("Lattice", self.lattice)
        f.addRow("Spacing / scan", row)
        f.addRow("Outline", self.outline)
        f.addRow("Size", self.size)
        self.height_label = QLabel("Height")
        f.addRow(self.height_label, self.height)
        f.addRow("Elements", self.n_label)
        left.addWidget(g)

        g = QGroupBox("Beamformer")
        f = QFormLayout(g)
        self.taper = QComboBox()
        self.taper.addItems(PA.TAPERS)
        self.sll = _num(d.sll, 13.3, 60, 1, "dB")
        self.nbar = QSpinBox()
        self.nbar.setRange(2, 12)
        self.nbar.setValue(d.nbar)
        self.bits = QSpinBox()
        self.bits.setRange(0, 10)
        self.bits.setSpecialValueText("Continuous")
        self.bits.setValue(d.bits)
        self.theta = _num(0, 0, 89, 1, "deg", 5)
        self.phi = _num(0, -360, 360, 1, "deg", 15)
        f.addRow("Taper", self.taper)
        f.addRow("Taylor side lobes", self.sll)
        f.addRow("Taylor nbar", self.nbar)
        f.addRow("Phase shifter bits", self.bits)
        f.addRow("Beam theta", self.theta)
        f.addRow("Beam phi", self.phi)
        left.addWidget(g)

        g = QGroupBox("Element")
        f = QFormLayout(g)
        self.cells = QComboBox()
        self.cells.addItem("Ideal element")
        for des, ps in unit_cells(project):
            self.cells.addItem(f"{des} : {ps}", (des, ps))
        self.pol = QComboBox()
        self.pol.addItems(("RHCP", "LHCP", "Linear (probe 1)"))
        self.load = QPushButton("Load scan results")
        self.load.setToolTip("Active reflection over the scan angle from the solved parametric setup of the unit cell")
        self.load.clicked.connect(self._load_cell)
        self.eff = _num(100, 1, 100, 1, "%")
        self.eff.setToolTip("Element efficiency (conductor and dielectric losses); loaded from the unit cell")
        self.el_info = QLabel(self.element_text)
        self.el_info.setWordWrap(True)
        f.addRow("Unit cell", self.cells)
        f.addRow("Polarization", self.pol)
        f.addRow("", self.load)
        f.addRow("Efficiency", self.eff)
        f.addRow(self.el_info)
        left.addWidget(g)

        g = QGroupBox("Link budget")
        f = QFormLayout(g)
        self.pel = _num(d.p_element_dbm, -50, 50, 1, "dBm")
        self.nf = _num(d.nf_db, 0, 20, 2, "dB")
        self.tant = _num(d.t_ant, 0, 1000, 0, "K")
        self.floss = _num(d.feed_loss_db, 0, 20, 2, "dB")
        f.addRow("Tx power per element", self.pel)
        f.addRow("Rx noise figure", self.nf)
        f.addRow("Antenna temperature", self.tant)
        f.addRow("Element to amplifier loss", self.floss)
        left.addWidget(g)

        g = QGroupBox("Export")
        f = QFormLayout(g)
        self.beams = QLineEdit("0,0; 30,0; 60,0; 60,90")
        self.beams.setToolTip("Beams of the element table: theta,phi in degrees, separated by semicolons")
        b1 = QPushButton("Element table (CSV)...")
        b1.clicked.connect(self._export_table)
        b2 = QPushButton("Panel Gerber...")
        b2.setToolTip("Copper of the panel with the element of the chosen unit cell: driven patches, ground plane "
                      "with the probe clearances, probe drills, parasitic patches and outlines (Gerber X2, "
                      "Excellon)")
        b2.clicked.connect(self._export_gerber)
        f.addRow("Beams", self.beams)
        b3 = QPushButton("Finite array check (3D)...")
        b3.setToolTip("A small finite array of the chosen unit cell (7 or 19 elements) as a new 3D design, with the "
                      "active reflection of the centre and an edge element for the current beam: compares the "
                      "infinite array of the cell with a real edge")
        b3.clicked.connect(self._finite)
        f.addRow(b1)
        f.addRow(b2)
        f.addRow(b3)
        left.addWidget(g)
        left.addStretch(1)

        right = QVBoxLayout()
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure
        self.tabs = QTabWidget()
        self.figs = {}
        for name in ("Layout", "Pattern", "Scan"):
            fig = Figure(figsize=(6.5, 5), tight_layout=True)
            canvas = FigureCanvasQTAgg(fig)
            self.figs[name] = (fig, canvas)
            self.tabs.addTab(canvas, name)
        self.tabs.currentChanged.connect(lambda _i: self._draw())
        right.addWidget(self.tabs, 1)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        right.addWidget(self.summary)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        right.addWidget(bb)
        top.addLayout(right, 1)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.refresh)
        for w in (self.f, self.spacing, self.size, self.height, self.sll, self.theta, self.phi, self.eff, self.pel,
                  self.nf, self.tant, self.floss):
            w.valueChanged.connect(self._timer.start)
        for w in (self.nbar, self.bits):
            w.valueChanged.connect(self._timer.start)
        for w in (self.lattice, self.outline, self.taper):
            w.currentIndexChanged.connect(self._timer.start)
        from .theme import fit_screen
        fit_screen(self, 1250, 820)
        self._xy = None
        self._beam = None
        self.new_designs = []                   # designs the dialog made (finite array check), added on close
        self.refresh()

    # ---- inputs
    def spec(self) -> PA.ArraySpec:
        el = PA.ElementModel(self.element.q, self.eff.value() / 100, self.element.theta, self.element.gamma_e,
                             self.element.gamma_h)
        return PA.ArraySpec(f_ghz=self.f.value(), lattice=self.lattice.currentIndex(), spacing=self.spacing.value(),
                            outline=self.outline.currentIndex(), size=self.size.value(), height=self.height.value(),
                            taper=self.taper.currentIndex(), sll=self.sll.value(), nbar=self.nbar.value(),
                            bits=self.bits.value(), element=el, p_element_dbm=self.pel.value(), nf_db=self.nf.value(),
                            t_ant=self.tant.value(), feed_loss_db=self.floss.value())

    def _auto_spacing(self) -> None:
        from ..model.structures.phased import element_spacing
        self.spacing.setValue(round(0.98 * element_spacing(self.f.value(), self.scan_max.value(),
                                                           self.lattice.currentIndex()), 3))

    def _load_cell(self) -> None:
        data = self.cells.currentData()
        if not data:
            self.element = PA.ElementModel()
            self.element_text = "Ideal element (matched at every scan angle, cos theta)"
            self.el_info.setText(self.element_text)
            self.eff.setValue(100)
            self.refresh()
            return
        if not self.project_path:
            QMessageBox.information(self, "Phased Array Calculator", "Save the project and solve the parametric "
                                    "setup of the unit cell first.")
            return
        from ..solver.parametric import parametric_dir
        des_name, ps = data
        try:
            el = busy.run(lambda: PA.scan_data(parametric_dir(self.project_path, des_name, ps), self.f.value(),
                                               self.pol.currentIndex()))
        except Exception as ex:  # noqa: BLE001
            QMessageBox.warning(self, "Phased Array Calculator", str(ex))
            return
        self.element = el
        self.eff.setValue(round(100 * el.efficiency, 1))
        worst = max(el.gamma_e + el.gamma_h)
        des = next((d for d in self.project.designs if d.name == des_name), None)
        if des is not None:
            v = des.variables.get("dx", "")
            from ..solver.optimization import split_value
            sv = split_value(v)
            if sv is not None and sv[1] in ("mm", ""):
                self.spacing.setValue(sv[0])
            lat = "triangular" if "dy" in des.variables and "sqrt(3)" in des.variables["dy"] else "square"
            self.lattice.setCurrentIndex(0 if lat == "triangular" else 1)
        self.element_text = (f"{des_name}: {len(el.theta)} scan angles up to {max(el.theta):g} deg at "
                             f"{self.f.value():g} GHz, worst active return loss "
                             f"{-20 * math.log10(max(worst, 1e-9)):.1f} dB; spacing and lattice taken from the cell")
        self.el_info.setText(self.element_text)
        self.refresh()

    # ---- results
    @busy.preview()
    def refresh(self) -> None:
        s = self.spec()
        self.height.setEnabled(s.outline == 2)
        self.sll.setEnabled(s.taper == 1)
        self.nbar.setEnabled(s.taper == 1)
        try:
            self._xy = PA.positions(s)
            n = len(self._xy)
            self.n_label.setText(f"{n}  ({s.cell_area():.1f} mm² per element, "
                                 f"{s.spacing / s.lam:.3f} lambda)")
            if n > 20000:
                self.summary.setText(f"{n} elements: too many for the calculator (at most 20000)")
                self._beam = None
                self._draw()
                return
            self._beam = PA.analyze(s, self.theta.value(), self.phi.value(), self._xy)
        except Exception as ex:  # noqa: BLE001
            self.summary.setText(f"Error: {ex}")
            self._beam = None
            return
        b = self._beam
        gl = ", ".join(f"theta {t:.0f}, phi {p:.0f}" for t, p in b.grating) or "none"
        self.summary.setText(
            f"<b>Gain {b.gain_dbi:.2f} dBi</b> (directivity {b.directivity_dbi:.2f} dBi, taper efficiency "
            f"{100 * b.taper_efficiency:.1f} %, scan loss {b.scan_loss_db:.2f} dB) &nbsp; "
            f"<b>EIRP {b.eirp_dbw:.1f} dBW</b> &nbsp; <b>G/T {b.g_over_t:.2f} dB/K</b><br>"
            f"Half-power beamwidth {b.beamwidth[0]:.2f}° in the scan plane, {b.beamwidth[1]:.2f}° across; "
            f"highest side lobe {b.sidelobe_db:.1f} dB; grating lobes: {gl}")
        self._draw()

    @busy.preview(lambda self: "draw " + self.tabs.tabText(self.tabs.currentIndex()))
    def _draw(self) -> None:
        name = self.tabs.tabText(self.tabs.currentIndex())
        fig, canvas = self.figs[name]
        fig.clear()
        s = self.spec()
        xy = self._xy
        if xy is None or self._beam is None:
            canvas.draw_idle()
            return
        if name == "Layout":
            ax = fig.add_subplot(111)
            ph = PA.steering_phases(s, xy, self.theta.value(), self.phi.value())
            a = PA.amplitudes(s, xy)
            dot = max(1.0, min(60.0, (300 / max(np.ptp(xy[:, 0]), 1)) ** 2 * s.spacing ** 2 * 0.25))
            rim = {"edgecolors": "#8b93a3", "linewidths": 0.6} if theme.dark else {}     # "twilight" is dark at 180
            sc = ax.scatter(xy[:, 0], xy[:, 1], c=ph, s=dot * (0.3 + 0.7 * a), cmap="twilight", vmin=0, vmax=360, **rim)
            cb = fig.colorbar(sc, ax=ax)
            cb.set_label("Phase (deg)", fontsize=9)
            cb.ax.tick_params(labelsize=8)
            ax.set_aspect("equal")
            ax.set_xlabel("x (mm)", fontsize=9)
            ax.set_ylabel("y (mm)", fontsize=9)
            ax.tick_params(labelsize=8)
            ax.set_title(f"{len(xy)} elements, phases for theta {self.theta.value():g}°, phi "
                         f"{self.phi.value():g}° (dot size: amplitude)", fontsize=10)
        elif name == "Pattern":
            ax = fig.add_subplot(111)
            th0, ph0 = self.theta.value(), self.phi.value()
            w = PA.weights(s, xy, th0, ph0)
            t = np.linspace(-90, 90, 1801)
            ref = None
            for across, style, label in ((False, "-", "in the scan plane"), (True, "--", "across the scan plane")):
                P = PA.cut(s, xy, w, th0, ph0, across, t)
                if ref is None:
                    ref = max(float(P[len(t) // 2]), 1e-300)
                ax.plot(t, 10 * np.log10(np.maximum(P / ref, 1e-10)) + self._beam.gain_dbi, style, label=label)
            ax.set_ylim(self._beam.gain_dbi - 50, self._beam.gain_dbi + 3)
            ax.set_xlim(-90, 90)
            ax.set_xlabel("Angle from the beam (deg)", fontsize=9)
            ax.set_ylabel("Realized gain (dBi)", fontsize=9)
            ax.tick_params(labelsize=8)
            ax.grid(True, alpha=0.3)
            ax.legend(fontsize=8)
            ax.set_title(f"Cuts through the beam at theta {th0:g}°, phi {ph0:g}°", fontsize=10)
        else:
            ax = fig.add_subplot(111)
            ths = np.arange(0, 76, 2.5)
            for phi_cut, style in ((self.phi.value(), "-"), (self.phi.value() + 90, "--")):
                g = [10 * math.log10(PA.gain(s, float(th), phi_cut, xy)[0]) for th in ths]
                ax.plot(ths, g, style, marker="o", ms=3, label=f"phi = {phi_cut % 360:g}°")
            ax.set_xlabel("Scan angle theta (deg)", fontsize=9)
            ax.set_ylabel("Realized gain (dBi)", fontsize=9)
            ax.tick_params(labelsize=8)
            ax.grid(True, alpha=0.3)
            ax.legend(fontsize=8)
            ax.set_title("Gain over the scan angle", fontsize=10)
        canvas.draw_idle()

    def _export_table(self) -> None:
        try:
            beams = [tuple(float(x) for x in b.split(",")) for b in self.beams.text().split(";") if b.strip()]
            if any(len(b) != 2 for b in beams):
                raise ValueError
        except ValueError:
            QMessageBox.warning(self, "Phased Array Calculator", "Beams: theta,phi pairs separated by semicolons")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Element table", "elements.csv", "CSV (*.csv)")
        if not path:
            return
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(PA.element_table(self.spec(), beams, self._xy))

    def _export_gerber(self) -> None:
        data = self.cells.currentData()
        des = next((d for d in self.project.designs if data and d.name == data[0]), None)
        if des is None:
            QMessageBox.information(self, "Phased Array Calculator", "Choose the unit cell whose element the panel "
                                    "is made of (Element > Unit cell).")
            return
        try:
            with busy.blocking():
                el = PA.panel_element_from_design(des, self.project)
                files = PA.panel_gerbers(self.spec(), el, des.name, self._xy)
        except Exception as ex:  # noqa: BLE001
            QMessageBox.warning(self, "Phased Array Calculator", str(ex))
            return
        folder = QFileDialog.getExistingDirectory(self, "Folder for the Gerber files")
        if not folder:
            return
        from pathlib import Path
        for name, text in files.items():
            (Path(folder) / name).write_text(text, encoding="utf-8")
        QMessageBox.information(self, "Phased Array Calculator", f"{len(files)} files written to {folder}:\n" +
                                "\n".join(files))

    def _finite(self) -> None:
        from PySide6.QtWidgets import QInputDialog

        from ..model.structures.phased import finite_array
        data = self.cells.currentData()
        des = next((d for d in self.project.designs if data and d.name == data[0]), None)
        if des is None:
            QMessageBox.information(self, "Phased Array Calculator", "Choose the unit cell of the finite array "
                                    "(Element > Unit cell).")
            return
        rings, ok = QInputDialog.getInt(self, "Finite array check", "Rings around the centre element "
                                        "(1: 7 elements, 2: 19 in a triangular lattice)", 1, 1, 3)
        if not ok:
            return
        taken = {d.name for d in self.project.designs} | {d.name for d in self.new_designs}
        from ..model.structures.base import unique
        pol = min(self.pol.currentIndex(), 2)
        d = finite_array(des, rings, self.theta.value(), self.phi.value(), pol)
        d.name = unique(d.name, taken)
        self.new_designs.append(d)
        n = len(d.excitations) // 2
        QMessageBox.information(self, "Phased Array Calculator", f"{d.name}: {n} elements, {2 * n} ports. It is "
                                "added to the project when this dialog closes; solve its setup and compare the "
                                "report of the centre element with the unit cell at the same scan angle.")
