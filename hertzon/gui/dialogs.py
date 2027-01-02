"""Dialogs: boundaries/excitations/mesh operations, setups, sweeps, variables, materials,
solution type, validation check, far field setup, object properties and Subtract."""
from __future__ import annotations

import copy

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QBrush
from PySide6.QtWidgets import (QColorDialog, QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QLineEdit, QDialogButtonBox, QLabel,
                               QTableWidget, QTableWidgetItem, QHeaderView, QPushButton, QComboBox, QCheckBox,
                               QTabWidget, QWidget, QMessageBox, QTreeWidget, QTreeWidgetItem, QGroupBox,
                               QRadioButton, QAbstractItemView, QDoubleSpinBox, QListWidget, QStyledItemDelegate,
                               QApplication)

from ..model import schema
from ..model.design import Assignment, EmissionSetup, Setup, Sweep, InfiniteSphere, GeoObject
from ..model.expr import freq_text
from ..model.materials import (DISPERSIONS, EMERGE_DISPERSION, EMERGE_LIBRARY, OPTICAL_MODELS, Material,
                               normalize_color)
from ..model.validate import validate, CATEGORIES, worst
from . import theme
from .doc import object_attributes
from .expr_reference import CursorDelegate, ExpressionReferenceDialog, insert_into
from .props import PropertyGrid, TabbedPropertyGrid



def _conductor(doc, obj) -> bool:
    """The object's material is a conductor the solver treats by its surface: Solve Inside is off and locked."""
    from ..model.materials import is_conductor
    try:
        return is_conductor(doc.project.material(obj.material))
    except KeyError:
        return False

class NamedPropsDialog(QDialog):
    """Name field + tabbed property grid."""

    def __init__(self, title: str, name: str, props: list[schema.Prop], values: dict, ev=None, materials=None,
                 parent=None, info: str = "", extra_widget: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.values = dict(values)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name_edit = QLineEdit(name)
        form.addRow("Name:", self.name_edit)
        lay.addLayout(form)
        if info:
            lab = QLabel(info)
            lab.setWordWrap(True)
            lay.addWidget(lab)
        self.grid = TabbedPropertyGrid(self)
        self.grid.set(props, self.values, ev, materials=materials or [])
        lay.addWidget(self.grid)
        if extra_widget is not None:
            lay.addWidget(extra_widget)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.RestoreDefaults)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        bb.button(QDialogButtonBox.RestoreDefaults).setText("Use Defaults")
        bb.button(QDialogButtonBox.RestoreDefaults).clicked.connect(lambda: self._defaults(props, ev, materials))
        lay.addWidget(bb)
        self.extra_tabs: list[tuple[QWidget, str]] = []
        self.resize(560, 460)

    def add_apply_button(self, slot) -> None:
        """An Apply button: slot takes over the values and the dialog stays open (#750)."""
        self.findChild(QDialogButtonBox).addButton(QDialogButtonBox.Apply).clicked.connect(lambda _=False: slot())

    def add_tab(self, widget: QWidget, title: str) -> None:
        """A tab of its own right after General (kept when the defaults are restored)."""
        self.extra_tabs.append((widget, title))
        self.grid.insertTab(1, widget, title)

    def _defaults(self, props, ev, materials) -> None:
        self.values.clear()
        self.values.update(schema.defaults(props))
        self.grid.set(props, self.values, ev, materials=materials or [])
        for w, title in self.extra_tabs:
            self.grid.insertTab(1, w, title)
            if hasattr(w, "refresh"):
                w.refresh()

    @property
    def name(self) -> str:
        return self.name_edit.text().strip()


class ModesTab(QWidget):
    """Modes tab of a wave or lumped port: one row per port mode with its integration line. None lets the
    solver choose the line; New Line... closes the dialog to pick start and end point in the 3D view, and the
    dialog opens again afterwards; the coordinates can also be typed (start;end)."""

    NONE, DEFINED, NEW = "None (automatic)", "Defined", "New Line..."

    def __init__(self, dlg: "NamedPropsDialog", a: Assignment, terminal: bool = False):
        super().__init__(dlg)
        self.dlg, self.kind = dlg, a.kind
        self._building = False
        lay = QVBoxLayout(self)
        note = ("The integration line goes from the signal conductor to its ground. It sets the line "
                "impedance Zo of its mode (Zpv, Zvi), the line of mode 1 also the sign of the port mode; the "
                "S-parameters of the modes do not depend on it." if a.kind == "Wave Port" else
                "The integration line goes across the port sheet from one conductor to the other: the "
                "direction of the port voltage.")
        if terminal and a.kind == "Wave Port":
            note += " In a terminal solution the lines are not used: each terminal has its own voltage line."
        lab = QLabel(note)
        lab.setWordWrap(True)
        lay.addWidget(lab)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Mode", "Integration Line", "Start;End"])
        self.table.verticalHeader().setVisible(False)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.Stretch)
        lay.addWidget(self.table)
        self.refresh()

    def n_modes(self) -> int:
        if self.kind != "Wave Port":
            return 1
        try:
            return max(1, int(float(self.dlg.values.get("NumberOfModes", "1") or 1)))
        except ValueError:
            return 1

    def refresh(self, *_) -> None:
        from ..model.objframe import mode_line_key
        self._building = True
        n = self.n_modes()
        self.table.setRowCount(n)
        for r in range(n):
            mode = r + 1
            item = QTableWidgetItem(str(mode))
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(r, 0, item)
            text = self.dlg.values.get(mode_line_key(mode), "")
            combo = QComboBox()
            combo.addItems([self.NONE, self.DEFINED, self.NEW] if text.strip() else [self.NONE, self.NEW])
            combo.setCurrentText(self.DEFINED if text.strip() else self.NONE)
            combo.activated.connect(lambda _i, m=mode, c=combo: self._choice(m, c.currentText()))
            self.table.setCellWidget(r, 1, combo)
            edit = QLineEdit(text)
            edit.setPlaceholderText("x1,y1,z1;x2,y2,z2")
            edit.editingFinished.connect(lambda m=mode, e=edit: self._typed(m, e.text()))
            self.table.setCellWidget(r, 2, edit)
        self._building = False

    def _set(self, mode: int, text: str) -> None:
        from ..model.objframe import mode_line_key
        self.dlg.values[mode_line_key(mode)] = text
        self.dlg.grid.changed.emit(mode_line_key(mode), text)       # preview of the line in the 3D view

    def _choice(self, mode: int, choice: str) -> None:
        if self._building:
            return
        if choice == self.NONE:
            self._set(mode, "")
            self.refresh()
        elif choice == self.NEW:
            self.dlg.draw_mode = mode
            self.dlg.accept()

    def _typed(self, mode: int, text: str) -> None:
        from ..model.objframe import mode_line_key
        if not self._building and text.strip() != self.dlg.values.get(mode_line_key(mode), "").strip():
            self._set(mode, text.strip())
            self.refresh()


class BackingTab(QWidget):
    """PEC Backing tab of a wave port: a PEC box behind the port, with a suggested thickness, a preview in the
    3D view and a button that puts it on the other side, or instead the end of the air region at the port plane
    (closed model). A wave port needs metal behind it unless it lies on an outer face of the model; with Auto
    Open the air is all around the model, so a port sheet there has air on both sides (#723)."""

    TITLE = "PEC Backing"
    PREVIEW = "PEC backing preview"

    def __init__(self, dlg: "NamedPropsDialog", doc, a: Assignment, view=None):
        super().__init__(dlg)
        from ..model import portcap as PC
        self.PC, self.doc, self.a, self.view = PC, doc, a, view
        self.side = 0
        self.plan = None
        des, tess = doc.design, doc.tess
        self.backed = PC.backed_by(doc.project, des, tess, a)
        pf = PC.port_face(tess, a)
        self.interior = False
        if pf is not None and not self.backed:
            self.interior = not (PC.side_closed(doc.project, des, tess, pf, 1)
                                 or PC.side_closed(doc.project, des, tess, pf, -1))
        lay = QVBoxLayout(self)
        self.status = QLabel()
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.check = QCheckBox("Add a PEC box behind the port")
        lay.addWidget(self.check)
        form = QFormLayout()
        self.thick = QLineEdit()
        self.thick.setToolTip("Thickness of the box normal to the port, an expression in design units "
                              "(e.g. 1mm or a variable)")
        form.addRow("Thickness:", self.thick)
        row = QHBoxLayout()
        self.side_label = QLabel()
        self.flip = QPushButton("Flip Side")
        self.flip.setToolTip("Put the box on the other side of the port")
        row.addWidget(self.side_label, 1)
        row.addWidget(self.flip)
        form.addRow("Side:", row)
        lay.addLayout(form)
        self.close = QCheckBox("End the air at the port plane instead (closed model)")
        self.close.setToolTip("The air region gets no padding on this side and its open boundary leaves that "
                              "face, so the port lies on an outer face of the model. With Auto Open an explicit "
                              "region with the same padding and open boundary takes its place.")
        lay.addWidget(self.close)
        self.close_info = QLabel()
        self.close_info.setWordWrap(True)
        lay.addWidget(self.close_info)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setStyleSheet(theme.css("color:#c0392b"))
        lay.addWidget(self.error)
        lay.addStretch(1)
        if self.backed:
            self.status.setText(f"The port is backed by {', '.join(repr(n) for n in self.backed)}.")
        elif self.interior:
            where = ("Auto Open adds air on all sides of the model, so this port has air on both sides"
                     if PC._auto_open(des) else "This port has the solved region on both sides")
            self.status.setText(theme.css(f"<span style='color:#b35c00'>{where}. A wave port needs metal behind it, "
                                "otherwise the port mode is wrong and the S-parameters do not converge. Add a "
                                "PEC box on the side away from the line (shown in red in the 3D view), or end "
                                "the air at the port plane.</span>"))
        else:
            self.status.setText("The port lies on an outer face of the solved region: no backing needed.")
        try:
            self.plan = PC.backing_plan(doc.project, des, tess, a)
            self.thick.setText(self.plan.thickness)
        except Exception as e:  # noqa: BLE001
            self.error.setText(str(e))
        self.closing = None
        close_why = ""
        if self.interior:
            try:
                self.closing = PC.closing_plan(doc.project, des, tess, a)
            except Exception as e:  # noqa: BLE001
                close_why = str(e)
        if self.closing is not None:
            c = self.closing
            self.close_info.setText(
                f"The air ends at the port plane ({c.key})." + (
                    f" Auto Open becomes the region object of the same size (padding {c.padding} on the other "
                    f"sides, fixed from now on) with a {c.boundary} boundary." if c.region is None else
                    f" Region '{c.region}' gets no padding on {c.key}; its open boundary leaves that face."))
        else:
            self.close_info.setText(close_why)
        self.close.setEnabled(self.closing is not None)
        self.check.setChecked(self.interior and self.plan is not None)
        self.check.setEnabled(self.plan is not None and not self.backed)
        self.check.toggled.connect(lambda on: on and self.close.setChecked(False))
        self.close.toggled.connect(lambda on: on and self.check.setChecked(False))
        self.check.toggled.connect(self._refresh)
        self.close.toggled.connect(self._refresh)
        self.thick.editingFinished.connect(self._refresh)
        self.flip.clicked.connect(self._flip)
        self._refresh()

    def _flip(self) -> None:
        if self.plan is not None:
            self.side = -self.plan.side
        self._refresh()

    def _refresh(self, *_) -> None:
        on = self.check.isChecked()
        self.thick.setEnabled(on)
        self.flip.setEnabled(on)
        try:
            self.plan = self.PC.backing_plan(self.doc.project, self.doc.design, self.doc.tess, self.a,
                                             self.thick.text(), self.side)
            self.error.setText("")
        except Exception as e:  # noqa: BLE001
            if self.check.isEnabled():
                self.error.setText(str(e))
            self.plan = None
        if self.plan is not None:
            away = self.plan.side == self.plan.default_side
            self.side_label.setText(f"{self.plan.side_label} ({'away from' if away else 'towards'} the model)")
        self.preview()

    def preview(self) -> None:
        if self.view is None:
            return
        try:
            if self.check.isChecked() and self.plan is not None:
                import pyvista as pv
                lo, hi = self.plan.lo, self.plan.hi
                box = pv.Box(bounds=(lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]))
                self.view.set_overlay(self.PREVIEW, [(box, {"color": "#d62728", "opacity": 0.5,
                                                            "show_edges": True, "edge_color": "#7f1010"})])
            else:
                self.view.remove_overlay(self.PREVIEW)
        except Exception:  # noqa: BLE001 - the preview is only a help
            pass

    def close_preview(self) -> None:
        if self.view is not None:
            try:
                self.view.remove_overlay(self.PREVIEW)
            except Exception:  # noqa: BLE001
                pass

    def result(self):
        """The backing to create (portcap.Backing), the closing of the air region (portcap.Closing), or None."""
        if self.close.isChecked() and self.close.isEnabled():
            return self.closing
        return self.plan if self.check.isChecked() and self.check.isEnabled() else None


def edit_assignment(parent, doc, family: str, a: Assignment, tab: str = "", backing: list | None = None) -> bool:
    """Properties dialog of a boundary, excitation or mesh operation; tab: the tab it opens on (the Modes
    tab when it opens again after New Line...). A wave port's PEC Backing tab appends the box to create or the
    closing of the air region to ``backing`` (the caller applies it with MainWindow._add_backing)."""
    props = schema.assignment_props(family, a.kind)
    sel = ", ".join([f"{f.obj}{'' if f.face < 0 else f' face {f.face}'}" for f in a.faces] + a.objects)
    info = f"<b>{a.kind}</b> on: {sel or '(nothing)'}"
    if family == "boundary" and a.kind in schema.UNSUPPORTED_BOUNDARIES:
        info += theme.css(f"<br><span style='color:#b35c00'>{schema.UNSUPPORTED_BOUNDARIES[a.kind]}</span>")
    ports = family == "excitation" and a.kind in ("Wave Port", "Lumped Port")
    if ports:
        props = [p for p in props if p.name != "IntegrationLine"]          # in the Modes tab
    dlg = NamedPropsDialog(f"{a.kind} {'Boundary' if family == 'boundary' else ''}".strip(), a.name, props, a.props,
                           doc.evaluator(), MaterialList(doc), parent, info)
    dlg.draw_mode = 0
    if ports:
        modes = ModesTab(dlg, a, terminal=doc.design.settings.get("SolutionType") == "Terminal")
        dlg.add_tab(modes, "Modes")
        dlg.grid.changed.connect(lambda name, _v: name == "NumberOfModes" and modes.refresh())
    back = None
    if family == "excitation" and a.kind == "Wave Port" and backing is not None and getattr(doc, "tess", None):
        try:
            back = BackingTab(dlg, doc, a, getattr(parent, "view", None))
        except Exception:  # noqa: BLE001 - the port dialog opens without it
            back = None
        if back is not None:
            dlg.add_tab(back, BackingTab.TITLE)
            if not tab and back.interior:
                tab = BackingTab.TITLE          # the port needs it: shown first
    if tab:
        for i in range(dlg.grid.count()):
            if dlg.grid.tabText(i) == tab:
                dlg.grid.setCurrentIndex(i)
                break
    view = getattr(parent, "view", None)
    if view is not None and family == "excitation":
        import copy

        def preview(*_):
            # updates the k/E vectors and port lines while the dialog is open
            tmp = copy.copy(a)
            tmp.props = dict(dlg.values)
            try:
                view.show_assignments([tmp])
            except Exception:  # noqa: BLE001
                pass
        dlg.grid.changed.connect(preview)
    ok = False
    try:
        ok = dlg.exec() == QDialog.Accepted
    finally:
        if back is not None:
            back.close_preview()
        if view is not None and family == "excitation" and not ok:
            try:
                view.show_assignments([a])          # cancelled: back to the stored excitation
            except Exception:  # noqa: BLE001
                pass
    if not ok:
        return False
    new_name = dlg.name or a.name
    if new_name != a.name and new_name in doc.design.all_names():
        QMessageBox.warning(parent, "Name in use", f"'{new_name}' is already used.")
        return False
    a.name = new_name
    a.props = dlg.values
    if back is not None and back.result() is not None:
        plan = back.result()
        plan.port = a.name
        backing.append(plan)
    if view is not None and family == "excitation":
        try:
            view.show_assignments([a])
        except Exception:  # noqa: BLE001
            pass
    if dlg.draw_mode and hasattr(parent, "draw_integration_line"):
        # Modes tab > New Line...: pick the line in the 3D view once the assignment is stored, then this
        # dialog opens again
        from PySide6.QtCore import QTimer
        name, mode = a.name, dlg.draw_mode
        QTimer.singleShot(0, lambda: parent.draw_integration_line(name, mode, reopen=True))
    return True


def edit_setup(parent, doc, s: Setup, note: str = "") -> bool:
    """note: why a new planar setup does not start with the board as drawn."""
    des = doc.design
    if schema.is_planar(des):
        dlg = NamedPropsDialog("Planar Solution Setup", s.name, schema.PLANAR_SETUP, s.props, doc.evaluator(),
                               parent=parent,
                               info="The planar solver (2.5D method of moments) meshes the metal of the layers once "
                                    "and solves the solution frequency and the sweeps on that mesh. There are no "
                                    "adaptive passes; 'Accurate' refines the mesh along narrow gaps. Board 'As drawn' "
                                    "ends the board at its outline and takes the ground as it is drawn; 'Infinite' "
                                    "goes on without an edge."
                                    + (f"\n\nThis design starts with 'Infinite': {note}." if note else ""))
        if dlg.exec() != QDialog.Accepted:
            return False
        s.name = dlg.name or s.name
        s.props = {**s.props, **dlg.values}
        return True
    if schema.is_static(des):
        dlg = NamedPropsDialog(f"{doc.design.settings.get('SolutionType')} Solution Setup", s.name, schema.static_setup(des), s.props, doc.evaluator(),
                               parent=parent,
                               info=("Adaptive mesh refinement: the mesh is refined where the error of the field H "
                                     "is largest until the magnetic energy and every inductance change less than "
                                     "the percent error between two passes.") if schema.is_magnetostatic(des) else
                               ("Adaptive mesh refinement: the mesh is refined where the error of the flux "
                                "density D (DC conduction: the current density J) is largest until the stored "
                                "energy (the power) and every capacitance (conductance) change less than the "
                                "percent error between two passes."))
        if dlg.exec() != QDialog.Accepted:
            return False
        s.name = dlg.name or s.name
        s.props = {**s.props, **dlg.values}
        return True
    props = schema.EIGEN_SETUP if s.eigen else schema.SETUP
    pw = not des.ports() and any(e.kind == "Incident Plane Wave" and e.enabled for e in des.excitations)
    drop = ({"MaximumDeltaS", "DeltaSQuantity", "UseMatrixConvergence", "MaxDeltaMag", "MaxDeltaPhase", "UsePowerBalance",
                 "MaxPowerBalance", "MaxDeltaEfficiency"} if pw
            else {"MaximumDeltaEnergy"})
    props = [p for p in props if p.name not in drop]
    dlg = NamedPropsDialog("Driven Solution Setup" if not s.eigen else "Eigenmode Solution Setup", s.name, props,
                           s.props, doc.evaluator(), parent=parent,
                           info="Adaptive mesh refinement: the mesh is refined at the solution frequency until "
                                + ("the change of the scattered field energy between two passes (Delta Energy) "
                                   "is below the limit." if pw else
                                   "the maximum change of the S-parameters between two passes (Delta S) is below "
                                   "the limit."))
    def order_changed(name, value):
        #: a lambda target at the default of the previous order follows the new order
        if name != "BasisOrder":
            return
        old = order_changed.order
        order_changed.order = value
        cur = dlg.values.get("LambdaTarget", "")
        new = schema.LAMBDA_TARGETS.get(value)
        try:
            at_default = old in schema.LAMBDA_TARGETS and abs(float(cur) - float(schema.LAMBDA_TARGETS[old])) < 1e-6
        except ValueError:
            at_default = False
        if new and at_default and cur != new:
            dlg.values["LambdaTarget"] = new
            from PySide6.QtCore import QTimer
            import shiboken6

            def refresh():
                for g in dlg.grid.grids.values():
                    if shiboken6.isValid(g):
                        g.rebuild()
            QTimer.singleShot(0, refresh)
    order_changed.order = s.props.get("BasisOrder", "First Order")
    if not s.eigen:
        dlg.grid.changed.connect(order_changed)
    if dlg.exec() != QDialog.Accepted:
        return False
    s.name = dlg.name or s.name
    s.props = {**s.props, **dlg.values}
    return True


def edit_sweep(parent, doc, sw: Sweep) -> bool:
    preview = QLabel()
    preview.setWordWrap(True)

    def upd(*_):
        try:
            from ..solver.bridge import sweep_frequencies
            f = sweep_frequencies(dlg.values, doc.evaluator())
            preview.setText(f"{len(f)} frequency points from {freq_text(f.min())} to {freq_text(f.max())}")
        except Exception as e:  # noqa: BLE001
            preview.setText(theme.css(f"<span style='color:#c0392b'>{e}</span>"))
    dlg = NamedPropsDialog("Edit Frequency Sweep", sw.name, schema.sweep_props(doc.design), sw.props, doc.evaluator(),
                           parent=parent, extra_widget=preview,
                           info="The planar solver solves a few points and gets the others from them. Fields and "
                                "far fields are computed at the solution frequency of the setup, far fields also at "
                                "every frequency of the sweep where the setup has Board 'As drawn'."
                           if schema.is_planar(doc.design) else
                                "Discrete solves every point. Interpolating solves a few points and computes "
                                "the others from them until the error tolerance is met.")
    dlg.grid.changed.connect(upd)
    upd()
    if dlg.exec() != QDialog.Accepted:
        return False
    sw.name = dlg.name or sw.name
    sw.props = dlg.values
    return True


def edit_sphere(parent, doc, sp: InfiniteSphere) -> bool:
    dlg = NamedPropsDialog("Far Field Radiation Sphere Setup", sp.name, schema.INFINITE_SPHERE, sp.props,
                           doc.evaluator(), parent=parent,
                           info="Infinite sphere for far field calculation (theta measured from +Z).")
    if dlg.exec() != QDialog.Accepted:
        return False
    sp.name = dlg.name or sp.name
    sp.props = dlg.values
    return True


def edit_emission(parent, doc, es: EmissionSetup, new: bool = False) -> bool:
    """The Emission Setup dialog. Without a sweep that has the far fields of the band it offers to add what is needed."""
    from ..model.emission_sweep import prepare
    box = emission_box(doc) if new else None
    dlg = NamedPropsDialog("Emission Setup", es.name, schema.EMISSION, es.props, doc.evaluator(), parent=parent, extra_widget=box,
                           info="Where the radiated emission is evaluated. The signals of the ports are in Excitations > Edit Sources.")
    if dlg.exec() != QDialog.Accepted:
        return False
    es.name = dlg.name or es.name
    es.props = dlg.values
    if box is not None and box.isChecked():
        prepare(doc.project, doc.design, default_solver())
    return True


def emission_box(doc):
    """The box, checked, that offers what an emission needs of the analysis; None where the design has it."""
    from PySide6.QtWidgets import QCheckBox
    from ..model import emission_sweep as ES
    why = ES.missing(doc.design, doc.evaluator())
    if not why:
        return None
    box = QCheckBox(ES.what(doc.design))
    box.setChecked(True)
    box.setToolTip(f"{why} The emission is computed from the far fields of a sweep. The other setups stay as they are.")
    return box


def default_solver() -> str:
    """The matrix solver for new setups in Tools > Options."""
    from PySide6.QtCore import QSettings
    return str(QSettings("Hertzon", "Hertzon").value("hpc/default_solver", "Auto"))


class SubtractDialog(QDialog):
    """Modeler > Boolean > Subtract: Blank Parts and Tool Parts. The arrow buttons move the selected
    objects from one list to the other; several objects are selected by dragging, Ctrl or Shift."""

    def __init__(self, blanks: list[str], tools: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Subtract")
        lay = QHBoxLayout(self)
        self.blank_list, self.tool_list = QListWidget(), QListWidget()
        for w, names in ((self.blank_list, blanks), (self.tool_list, tools)):
            w.setSelectionMode(QAbstractItemView.ExtendedSelection)
            w.addItems(names)
            w.itemSelectionChanged.connect(self._update)
        self.to_tool, self.to_blank = QPushButton("\u2192"), QPushButton("\u2190")
        self.to_tool.setToolTip("Move the selected blank parts to the tool parts")
        self.to_blank.setToolTip("Move the selected tool parts to the blank parts")
        self.to_tool.clicked.connect(lambda: self._move(self.blank_list, self.tool_list))
        self.to_blank.clicked.connect(lambda: self._move(self.tool_list, self.blank_list))
        arrows = QVBoxLayout()
        arrows.addStretch(1)
        for b in (self.to_tool, self.to_blank):
            b.setFixedWidth(36)
            arrows.addWidget(b)
        arrows.addStretch(1)
        for title, w in (("Blank Parts", self.blank_list), ("Tool Parts", self.tool_list)):
            box = QVBoxLayout()
            box.addWidget(QLabel(title))
            box.addWidget(w)
            lay.addLayout(box)
            if w is self.blank_list:
                lay.addLayout(arrows)
        side = QVBoxLayout()
        swap = QPushButton("Swap")
        swap.setToolTip("Exchange all blank parts with all tool parts")
        swap.clicked.connect(self.swap)
        self.clone = QCheckBox("Clone tool objects before operation")
        side.addWidget(swap)
        side.addWidget(self.clone)
        side.addStretch(1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        side.addWidget(self.buttons)
        lay.addLayout(side)
        self._update()

    @staticmethod
    def _names(w: QListWidget) -> list[str]:
        return [w.item(i).text() for i in range(w.count())]

    def blanks(self) -> list[str]:
        return self._names(self.blank_list)

    def tools(self) -> list[str]:
        return self._names(self.tool_list)

    def _move(self, src: QListWidget, dst: QListWidget) -> None:
        rows = sorted((src.row(it) for it in src.selectedItems()), reverse=True)
        moved = [src.takeItem(r).text() for r in rows][::-1]
        dst.clearSelection()
        for name in moved:
            dst.addItem(name)
            dst.item(dst.count() - 1).setSelected(True)
        self._update()

    def swap(self) -> None:
        b, t = self.blanks(), self.tools()
        self.blank_list.clear()
        self.tool_list.clear()
        self.blank_list.addItems(t)
        self.tool_list.addItems(b)
        self._update()

    def _update(self) -> None:
        self.to_tool.setEnabled(bool(self.blank_list.selectedItems()))
        self.to_blank.setEnabled(bool(self.tool_list.selectedItems()))
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(bool(self.blanks()) and bool(self.tools()))


class ObjectPropertiesDialog(QDialog):
    """Command and Attribute tabs of an object. Apply (the signal applied) takes over the values and keeps the
    dialog open, to try dimensions one after the other (#750)."""
    applied = Signal()

    def __init__(self, doc, obj: GeoObject, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Properties: {doc.project.name} - {doc.design.name} - Modeler")
        self.obj = obj
        lay = QVBoxLayout(self)
        tabs = QTabWidget()
        self.cmd_values = dict(obj.history[0].props)
        self.cmd = PropertyGrid()
        self.cmd.set(schema.GEOMETRY[obj.history[0].kind], self.cmd_values, doc.evaluator())
        tabs.addTab(self.cmd, "Command")
        metal = _conductor(doc, obj)
        self.attr_values = {"Name": obj.name, "Material": obj.material,
                            "SolveInside": str(obj.solve_inside and not metal),
                            "Model": str(obj.model), "Color": obj.color, "Transparency": str(obj.transparency),
                            "DisplayWireframe": str(obj.wireframe), "Orientation": obj.orientation}
        self.attr = PropertyGrid(show_evaluated=False)
        self.attr.set(object_attributes(doc, obj.name), self.attr_values, None,
                      materials=MaterialList(doc, self),
                      readonly=("SolveInside",) if metal else ())
        tabs.addTab(self.attr, "Attribute")
        lay.addWidget(tabs)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Apply | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        bb.button(QDialogButtonBox.Apply).clicked.connect(lambda _=False: self.applied.emit())
        lay.addWidget(bb)
        self.resize(520, 420)


class VariablesDialog(QDialog):
    """Design properties: the design variables, or the project variables. A table editor (#727): names and values
    are edited in place (a renamed variable is renamed in every expression that uses it on Apply / OK), a click on
    a column header sorts, the context menu and Ctrl+C / Ctrl+V / Del / F2 copy, paste, duplicate, delete and
    rename, and value fields complete variable names as you type."""

    def __init__(self, doc, parent=None, project_level: bool = False):
        super().__init__(parent)
        self.doc = doc
        self.project_level = project_level
        self.vars = dict(doc.project.variables if project_level else doc.design.variables)
        self.renames: list[tuple[str, str]] = []      # applied to the expressions of the model on Apply / OK
        self.sort: tuple[int, bool] | None = None     # (column, ascending); None: the order of the variables
        self.setWindowTitle("Project Variables" if project_level else f"Design Properties: {doc.design.name}")
        lay = QVBoxLayout(self)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Name", "Value", "Evaluated Value"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.horizontalHeader().sectionClicked.connect(self._sort_by)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                   | QAbstractItemView.AnyKeyPressed)
        self.table.itemChanged.connect(self._changed)
        self.table.cellDoubleClicked.connect(self._double_clicked)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.delegate = CursorDelegate(self.table, words=lambda _i: list(self._visible_vars()))
        self.table.setItemDelegateForColumn(1, self.delegate)
        from PySide6.QtGui import QKeySequence, QShortcut
        for key, fn in ((QKeySequence.Copy, self.copy), (QKeySequence.Paste, self.paste),
                        (QKeySequence.Delete, self._remove), (QKeySequence("F2"), self.rename_current)):
            sc = QShortcut(key, self.table)
            sc.setContext(Qt.WidgetShortcut)
            sc.activated.connect(fn)
        lay.addWidget(self.table)
        row = QHBoxLayout()
        add = QPushButton("Add...")
        add.clicked.connect(self._add)
        rem = QPushButton("Remove")
        rem.clicked.connect(self._remove)
        row.addWidget(add)
        row.addWidget(rem)
        row.addStretch()
        self.ref_btn = QPushButton("Constants && Functions...")
        self.ref_btn.setToolTip("Constants, functions, units and variables you can use in a value.\n"
                                "Double-click one to insert it at the cursor of the selected value.")
        self.ref_btn.clicked.connect(self._show_reference)
        row.addWidget(self.ref_btn)
        self.ref_dlg = None
        lay.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.Apply)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        # Apply updates the model with the current values and keeps the dialog open
        bb.button(QDialogButtonBox.Apply).clicked.connect(self.apply)
        lay.addWidget(bb)
        self.on_apply = None
        self._loading = False
        self._fill()
        self.resize(560, 380)

    def apply(self) -> None:
        """Hand the table and the renames to on_apply(vars, renames); the renames are done after that."""
        if self.on_apply:
            self.on_apply(dict(self.vars), list(self.renames))
        self.renames = []

    def _ev(self):
        from ..model.expr import Evaluator
        v = dict(self.doc.project.variables)
        if not self.project_level:
            v.update(self.vars)
        else:
            v = dict(self.vars)
        return Evaluator(v, self.doc.design.units)

    def _owned(self, k: str) -> bool:
        """Owned by the PCB stackup, which overwrites it: edit it there."""
        return (k.startswith("stk_") and not self.project_level
                and getattr(self.doc.design, "stackup", None) is not None)

    def _order(self) -> list[str]:
        names = list(self.vars)
        if self.sort is None:
            return names
        col, asc = self.sort
        ev = self._ev()
        if col == 0:
            key = str.lower
        elif col == 1:
            def key(k):
                return self.vars[k].lower()
        else:
            def key(k):
                try:
                    return (0, ev.value(k), "")
                except Exception:  # noqa: BLE001
                    return (1, 0.0, self.vars[k].lower())
        return sorted(names, key=key, reverse=not asc)

    def _fill(self) -> None:
        self._loading = True
        cur = self.table.currentItem()
        cur_name = self.table.item(cur.row(), 0).data(Qt.UserRole) if cur is not None and self.table.item(cur.row(), 0) else None
        cur_col = cur.column() if cur is not None else 1
        self.table.setRowCount(len(self.vars))
        ev = self._ev()
        for r, k in enumerate(self._order()):
            v = self.vars[k]
            a = QTableWidgetItem(k)
            a.setData(Qt.UserRole, k)
            b = QTableWidgetItem(v)
            if self._owned(k):
                a.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                b.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                b.setForeground(QBrush(QColor(theme.ink("#808080"))))
                b.setToolTip("Set by Modeler > PCB Stackup; change the layer there")
            else:
                a.setToolTip("Double-click or F2 to rename: every expression that uses it follows")
            self.table.setItem(r, 0, a)
            self.table.setItem(r, 1, b)
            try:
                c = QTableWidgetItem(ev.display(k))
            except Exception as e:  # noqa: BLE001
                c = QTableWidgetItem(str(e))
                c.setForeground(QBrush(QColor(theme.ink("#c0392b"))))
            c.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            self.table.setItem(r, 2, c)
            if k == cur_name:
                self.table.setCurrentCell(r, cur_col)
        self._loading = False

    def _row_of(self, name: str) -> int:
        return next((r for r in range(self.table.rowCount()) if self.table.item(r, 0).data(Qt.UserRole) == name), -1)

    def _changed(self, item) -> None:
        if self._loading:
            return
        k = self.table.item(item.row(), 0).data(Qt.UserRole)
        if item.column() == 1:
            self.vars[k] = item.text()
            self._fill()
        elif item.column() == 0:
            self.rename(k, item.text())

    def rename(self, old: str, new: str) -> bool:
        """Rename in the table (the values that use it follow at once, the model's expressions on Apply / OK)."""
        from ..model.varrename import rename_in_vars
        new = new.strip()
        err = None
        if not new or new == old:
            err = ""
        elif not new.isidentifier():
            err = f"'{new}' is not a valid variable name (letters, digits and _, not starting with a digit)."
        elif new in self.vars:
            err = f"A variable '{new}' exists already."
        elif self._owned(old) or self._owned(new):
            err = "The stk_ variables belong to the PCB stackup."
        if err is not None:
            self._fill()
            if err:
                QMessageBox.warning(self, "Rename Variable", err)
            return False
        self.vars = rename_in_vars(self.vars, old, new)
        self.renames.append((old, new))
        self._fill()
        return True

    def rename_current(self) -> None:
        r = self.table.currentRow()
        if r >= 0 and self.table.item(r, 0).flags() & Qt.ItemIsEditable:
            self.table.setCurrentCell(r, 0)
            self.table.editItem(self.table.item(r, 0))

    def _double_clicked(self, row: int, col: int) -> None:
        """A double click on the evaluated value opens the editor of the value."""
        if col == 2 and self.table.item(row, 1).flags() & Qt.ItemIsEditable:
            self.table.setCurrentCell(row, 1)
            self.table.editItem(self.table.item(row, 1))

    def _sort_by(self, col: int) -> None:
        asc = not (self.sort is not None and self.sort[0] == col and self.sort[1])
        self.sort = (col, asc)
        h = self.table.horizontalHeader()
        h.setSortIndicatorShown(True)
        h.setSortIndicator(col, Qt.AscendingOrder if asc else Qt.DescendingOrder)
        self._fill()

    def selected(self) -> list[str]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if not rows and self.table.currentRow() >= 0:
            rows = [self.table.currentRow()]
        return [self.table.item(r, 0).data(Qt.UserRole) for r in rows]

    def _menu(self, pos) -> None:
        from PySide6.QtWidgets import QMenu
        from . import var_ops
        r = self.table.rowAt(pos.y())
        if r >= 0 and r not in {i.row() for i in self.table.selectedIndexes()}:
            self.table.selectRow(r)
        names = self.selected() if r >= 0 else []
        m = QMenu(self)
        m.addAction("Add...", self._add)
        m.addSeparator()
        a = m.addAction("Rename", self.rename_current)
        a.setEnabled(len(names) == 1 and not self._owned(names[0]))
        m.addAction("Copy", self.copy).setEnabled(bool(names))
        m.addAction("Paste", self.paste).setEnabled(bool(var_ops.from_text(QApplication.clipboard().text())))
        m.addAction("Duplicate", self.duplicate).setEnabled(bool(names))
        m.addAction("Delete", self._remove).setEnabled(bool(names))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def copy(self) -> None:
        from . import var_ops
        names = self.selected()
        if names:
            QApplication.clipboard().setText(var_ops.to_text((k, self.vars[k]) for k in names))

    def paste(self) -> None:
        """Variables on the clipboard are added (a name taken with another value gets a free name); plain text
        goes into the value of the current row."""
        from . import var_ops
        text = QApplication.clipboard().text()
        items = var_ops.from_text(text)
        if items:
            added = var_ops.merge(self.vars, items)
            self._fill()
            for k, _ in added[-1:]:
                self.table.setCurrentCell(self._row_of(k), 0)
            return
        r = self.table.currentRow()
        if text.strip() and "\n" not in text.strip() and r >= 0 and self.table.item(r, 1).flags() & Qt.ItemIsEditable:
            self.vars[self.table.item(r, 0).data(Qt.UserRole)] = text.strip()
            self._fill()

    def duplicate(self) -> None:
        from . import var_ops
        last = None
        for k in self.selected():
            last = var_ops.unique(k, self.vars)
            self.vars[last] = self.vars[k]
        self._fill()
        if last:
            self.table.setCurrentCell(self._row_of(last), 0)

    def _visible_vars(self) -> dict[str, str]:
        v = {} if self.project_level else dict(self.doc.project.variables)
        v.update(self.vars)
        return v

    def _show_reference(self) -> None:
        if self.ref_dlg is not None:
            self.ref_dlg.close()
        self.ref_dlg = ExpressionReferenceDialog(self._visible_vars(), self.doc.design.units, self)
        self.ref_dlg.inserted.connect(self._insert_text)
        self.ref_dlg.show()

    def _insert_text(self, snippet: str) -> None:
        """Insert a constant / function / unit / variable into the selected value, at the cursor."""
        r = self.table.currentRow()
        ed = self.delegate.editor
        if self.table.state() == QAbstractItemView.EditingState and ed is not None:
            self.delegate.commitData.emit(ed)          # an editor still open: take its text and cursor first
            self.delegate.closeEditor.emit(ed, QStyledItemDelegate.NoHint)
            r = self.table.currentRow()
        if r < 0 or self.table.item(r, 0) is None:
            QApplication.clipboard().setText(snippet)
            if self.ref_dlg is not None:
                self.ref_dlg.set_status(f"No value selected: '{snippet}' was copied to the clipboard. "
                                        "Select a value in the table to insert directly.")
            return
        k = self.table.item(r, 0).data(Qt.UserRole)
        text = self.vars.get(k, "")
        last = self.delegate.last
        start, length = (last[1], last[2]) if last is not None and last[0] == r else (len(text), 0)
        new, cursor = insert_into(text, start, length, snippet)
        self.vars[k] = new
        self._fill()
        r = self._row_of(k)
        self.delegate.last = (r, cursor, 0)
        if self.ref_dlg is not None:
            self.ref_dlg.set_status(f"Inserted '{snippet}' into {k}.")
        self.table.setCurrentCell(r, 1)
        self.activateWindow()
        self.table.setFocus()
        self.table.editItem(self.table.item(r, 1))
        if self.delegate.editor is not None:
            self.delegate.editor.deselect()
            self.delegate.editor.setCursorPosition(cursor)

    def _add(self) -> None:
        from . import var_ops
        dlg = QDialog(self)
        dlg.setWindowTitle("Add Property")
        f = QFormLayout(dlg)
        n = QLineEdit(var_ops.unique("var1", self.vars))
        v = QLineEdit("1mm")
        f.addRow("Name", n)
        f.addRow("Value", v)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        f.addRow(bb)
        if dlg.exec() == QDialog.Accepted and n.text().strip():
            name = n.text().strip().lstrip("$")
            if not name.isidentifier():
                QMessageBox.warning(self, "Invalid name", "Variable names must be identifiers.")
                return
            if name in self.vars:
                QMessageBox.warning(self, "Add Property", f"A variable '{name}' exists already.")
                return
            self.vars[name] = v.text()
            self._fill()

    def _remove(self) -> None:
        names = [k for k in self.selected() if not self._owned(k)]
        if not names:
            return
        used = [k for k in names if any(k in _words(v) for n, v in self.vars.items() if n not in names)]
        if used and QMessageBox.question(
                self, "Remove", f"Other variables use {', '.join(used)}; their values will be invalid. "
                                "Remove anyway?") != QMessageBox.Yes:
            return
        for k in names:
            self.vars.pop(k, None)
        self._fill()


def _words(text: str) -> set[str]:
    import re as _re
    return set(_re.findall(r"(?<![\w$.])[A-Za-z_]\w*", str(text)))


class MaterialEditDialog(QDialog):
    """View / Edit Material: simple, anisotropic and frequency dependent definitions."""

    def __init__(self, mat: Material, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"View / Edit Material: {mat.name}")
        self.mat = copy.deepcopy(mat)
        f = QFormLayout(self)
        self.name = QLineEdit(mat.name)
        self.er = QLineEdit(mat.permittivity)
        self.ur = QLineEdit(mat.permeability)
        self.sig = QLineEdit(mat.conductivity)
        self.tand = QLineEdit(mat.loss_tangent)
        self.mtand = QLineEdit(mat.magnetic_loss_tangent)
        self.pec = QCheckBox("Perfect conductor")
        self.pec.setChecked(mat.pec)
        self.color = QLineEdit(mat.color)
        for lab, w in (("Material name", self.name), ("Relative permittivity", self.er),
                       ("Relative permeability", self.ur), ("Bulk conductivity (S/m)", self.sig),
                       ("Dielectric loss tangent", self.tand), ("Magnetic loss tangent", self.mtand),
                       ("", self.pec), ("Color", self.color)):
            f.addRow(lab, w)
        # anisotropy (Relative Permittivity type "Anisotropic", T(1,1) T(2,2) T(3,3))
        self.aniso = QCheckBox("Anisotropic (diagonal tensor)")
        self.aniso.setChecked(mat.anisotropic)
        f.addRow("", self.aniso)
        self.et = QLineEdit(mat.permittivity_tensor or f"{mat.permittivity},{mat.permittivity},{mat.permittivity}")
        self.ut = QLineEdit(mat.permeability_tensor or f"{mat.permeability},{mat.permeability},{mat.permeability}")
        self.tt = QLineEdit(mat.loss_tangent_tensor or f"{mat.loss_tangent},{mat.loss_tangent},{mat.loss_tangent}")
        self._aniso_rows = []
        for lab, w in (("Permittivity xx,yy,zz", self.et), ("Permeability xx,yy,zz", self.ut),
                       ("Loss tangent xx,yy,zz", self.tt)):
            f.addRow(lab, w)
            self._aniso_rows.append(w)
        # frequency dependence
        self.disp = QComboBox()
        self.disp.addItems(DISPERSIONS)
        if mat.dispersion == EMERGE_DISPERSION and mat.emsutil_key:
            self.disp.addItem(EMERGE_DISPERSION)      # the frequency dependent data of EMerge's library
        self.disp.setCurrentText(mat.dispersion or "None")
        f.addRow("Frequency dependence", self.disp)
        self.fm = QLineEdit(mat.measured_frequency)
        self.es = QLineEdit(mat.eps_static)
        self.einf = QLineEdit(mat.eps_infinity)
        self.frel = QLineEdit(mat.relaxation_frequency)
        self.n_opt = QLineEdit(mat.refractive_index)
        self.k_opt = QLineEdit(mat.extinction)
        self.sb = QLineEdit(mat.sellmeier_b)
        self.sc = QLineEdit(mat.sellmeier_c)
        self.sb.setToolTip("n² = 1 + Σ B·λ² / (λ² − C²), λ in vacuum. As many values as C, separated by commas")
        self.sc.setToolTip("Resonance wavelengths with their unit, e.g. 68.4043nm, 116.2414nm, 9896.161nm")
        self.k_opt.setToolTip("k of n − jk; the loss along a plane wave is α = 4πk/λ (power)")
        self._disp_rows = {"Djordjevic-Sarkar": [self.fm], "Debye": [self.es, self.einf, self.frel],
                           "Refractive index": [self.n_opt, self.k_opt], "Sellmeier": [self.sb, self.sc, self.k_opt]}
        for lab, w in (("Measurement frequency (er, tan d given there)", self.fm), ("Static permittivity", self.es),
                       ("Optical permittivity (eps inf)", self.einf), ("Relaxation frequency", self.frel),
                       ("Refractive index n", self.n_opt), ("Sellmeier B", self.sb), ("Sellmeier C", self.sc),
                       ("Extinction k", self.k_opt)):
            f.addRow(lab, w)
        self.aniso.toggled.connect(self._update)
        self.disp.currentTextChanged.connect(self._update)
        if mat.library in ("System", EMERGE_LIBRARY):
            f.addRow(QLabel("Library materials are read only; the edit is stored as a project material."))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)
        self._form = f
        self._update()

    def _set_row_visible(self, w, on: bool) -> None:
        w.setVisible(on)
        lab = self._form.labelForField(w)
        if lab is not None:
            lab.setVisible(on)

    def _update(self, *_) -> None:
        for w in self._aniso_rows:
            self._set_row_visible(w, self.aniso.isChecked())
        shown = self._disp_rows.get(self.disp.currentText(), [])
        for w in {id(w): w for ws in self._disp_rows.values() for w in ws}.values():
            self._set_row_visible(w, any(w is s for s in shown))
        for w in (self.er, self.tand):              # n and k take their place
            w.setEnabled(self.disp.currentText() not in OPTICAL_MODELS)
        self.disp.setEnabled(not self.aniso.isChecked())

    def result_material(self) -> Material:
        return Material(name=self.name.text().strip(), permittivity=self.er.text(), permeability=self.ur.text(),
                        conductivity=self.sig.text(), loss_tangent=self.tand.text(),
                        magnetic_loss_tangent=self.mtand.text() or "0", pec=self.pec.isChecked(),
                        color=normalize_color(self.color.text(), self.mat.color), library="Project", description=self.mat.description,
                        dispersion=self.disp.currentText(), measured_frequency=self.fm.text(),
                        eps_static=self.es.text(), eps_infinity=self.einf.text(),
                        relaxation_frequency=self.frel.text(), refractive_index=self.n_opt.text(),
                        extinction=self.k_opt.text() or "0", sellmeier_b=self.sb.text(), sellmeier_c=self.sc.text(),
                        anisotropic=self.aniso.isChecked(),
                        permittivity_tensor=self.et.text() if self.aniso.isChecked() else "",
                        permeability_tensor=self.ut.text() if self.aniso.isChecked() else "",
                        loss_tangent_tensor=self.tt.text() if self.aniso.isChecked() else "",
                        emsutil_key=self.mat.emsutil_key)


LIBRARY_ENTRY = "Material Library..."


class MaterialList(list):
    """The entries of a material choice (#755): the materials of the project, then "Material Library...", which
    opens the full library; pick(current) returns the material chosen there, None if cancelled."""

    def __init__(self, doc, parent=None):
        super().__init__(doc.project.used_material_names() + [LIBRARY_ENTRY])
        self.doc = doc
        self.parent = parent

    def pick(self, current: str, parent=None) -> str | None:
        dlg = MaterialsDialog(self.doc, parent or self.parent, current)
        return dlg.selected() if dlg.exec() == QDialog.Accepted else None


class MaterialsDialog(QDialog):
    """Select / define materials."""

    def __init__(self, doc, parent=None, current: str = ""):
        super().__init__(parent)
        self.doc = doc
        self.setWindowTitle("Select Definition")
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Search by Name:"))
        self.search = QLineEdit()
        self.search.textChanged.connect(self._fill)
        top.addWidget(self.search)
        top.addWidget(QLabel("Libraries:"))
        self.libs = QComboBox()
        self.libs.addItems(["All", "Project", "SysLibrary", "EMerge Library"])
        self.libs.currentTextChanged.connect(self._fill)
        top.addWidget(self.libs)
        lay.addLayout(top)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Name", "Location", "Rel. Permittivity", "Rel. Permeability",
                                              "Bulk Conductivity", "Dielectric Loss Tangent",
                                              "Magnetic Loss Tangent"])
        # widths are fitted once per fill: ResizeToContents measured all rows again after every cell set
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.doubleClicked.connect(self.accept)
        self._busy = False             # a sub dialog is open: further clicks on the buttons are ignored
        lay.addWidget(self.table)
        row = QHBoxLayout()
        for text, fn in (("Add Material...", self._add), ("Clone Material", self._clone), ("View/Edit Material...", self._edit),
                         ("Remove Material", self._remove), ("Import Library...", self._import),
                         ("Export Library...", self._export)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.current = current
        self._fill()
        self.resize(820, 520)

    def _fill(self) -> None:
        q = self.search.text().lower()
        lib = self.libs.currentText()
        want = {"Project": ("Project",), "SysLibrary": ("System",), "EMerge Library": (EMERGE_LIBRARY,)}.get(lib)
        mats = [m for m in self.doc.project.all_materials() if q in m.name.lower() and (want is None or m.library in want)]
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(mats))
        for r, m in enumerate(mats):
            er = m.permittivity_tensor if m.anisotropic and m.permittivity_tensor else m.permittivity
            if m.dispersion and m.dispersion != "None":
                er = f"{er} ({m.dispersion})"
            ur = m.permeability_tensor if m.anisotropic and m.permeability_tensor else m.permeability
            tand = m.loss_tangent_tensor if m.anisotropic and m.loss_tangent_tensor else m.loss_tangent
            loc = {"Project": "Project", EMERGE_LIBRARY: "EMerge Library"}.get(m.library, "SysLibrary")
            for c, v in enumerate([m.name, loc, er, ur, "PEC" if m.pec else m.conductivity, tand,
                                   m.magnetic_loss_tangent or "0"]):
                self.table.setItem(r, c, QTableWidgetItem(str(v)))
            if m.name == self.current:
                self.table.selectRow(r)
        self.table.resizeColumnsToContents()
        self.table.setUpdatesEnabled(True)

    def selected(self) -> str | None:
        r = self.table.currentRow()
        return self.table.item(r, 0).text() if r >= 0 else None

    def _store(self, mat: Material) -> None:
        mats = self.doc.project.materials
        for i, m in enumerate(mats):
            if m.name == mat.name:
                mats[i] = mat
                break
        else:
            mats.append(mat)
        self.doc.dirty = True
        self._fill()

    def _edit_dialog(self, mat: Material) -> None:
        """Opens View / Edit Material once: a second click while it is open (or while a slow click is still
        being handled) does not stack another dialog."""
        if self._busy:
            return
        self._busy = True
        try:
            dlg = MaterialEditDialog(mat, self)
            if dlg.exec() == QDialog.Accepted:
                self._store(dlg.result_material())
        finally:
            self._busy = False

    def _add(self) -> None:
        self._edit_dialog(Material(name="Material1"))

    def _clone(self) -> None:
        n = self.selected()
        if n:
            m = copy.deepcopy(self.doc.project.material(n))
            m.name = n + "_clone"
            m.library = "Project"
            self._edit_dialog(m)

    def _edit(self) -> None:
        n = self.selected()
        if n:
            self._edit_dialog(self.doc.project.material(n))

    def _import(self) -> None:
        """Import materials from a Hertzon library (.json) or an third-party material library (.amat)."""
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        from ..model.materials import import_library
        path, _ = QFileDialog.getOpenFileName(self, "Import Material Library", "",
                                              "Material libraries (*.json *.amat);;All files (*)")
        if not path:
            return
        try:
            mats = import_library(path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Import Library", f"Cannot read {path}: {e}")
            return
        for m in mats:
            self._store(m)
        QMessageBox.information(self, "Import Library", f"{len(mats)} material(s) imported as project materials")

    def _export(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        from ..model.materials import export_library
        path, _ = QFileDialog.getSaveFileName(self, "Export Material Library", "materials.json", "JSON (*.json)")
        if path:
            export_library(path, self.doc.project.materials)

    def _remove(self) -> None:
        n = self.selected()
        mats = self.doc.project.materials
        if n and any(m.name == n for m in mats):
            self.doc.project.materials = [m for m in mats if m.name != n]
            self._fill()


class SolutionTypeDialog(QDialog):
    def __init__(self, doc, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Solution Type")
        self.values = dict(doc.design.settings)
        lay = QVBoxLayout(self)
        grp = QGroupBox("Driven")
        g = QVBoxLayout(grp)
        self.radios = {}
        for t in ("Modal", "Terminal"):
            rb = QRadioButton(t)
            self.radios[t] = rb
            g.addWidget(rb)
        lay.addWidget(grp)
        rb = QRadioButton("Eigenmode")
        self.radios["Eigenmode"] = rb
        lay.addWidget(rb)
        from .start_page import experimental_row
        for t in schema.PLANAR_TYPES:
            rb = QRadioButton(t)
            rb.setToolTip(dict((n, d) for n, d, _ in schema.HIGH_FREQUENCY_TYPES).get(t, ""))
            self.radios[t] = rb
            lay.addWidget(experimental_row(rb) if t in schema.EXPERIMENTAL_TYPES else rb)
        grp = QGroupBox("Low frequency")
        g = QVBoxLayout(grp)
        for t in schema.STATIC_TYPES:
            rb = QRadioButton(t)
            rb.setToolTip(dict((n, d) for n, d, _ in schema.LOW_FREQUENCY_TYPES).get(t, ""))
            self.radios[t] = rb
            g.addWidget(experimental_row(rb) if t in schema.EXPERIMENTAL_TYPES else rb)
        lay.addWidget(grp)
        # one choice: the badged radios sit in rows of their own, where Qt's auto-exclusivity does not reach
        from PySide6.QtWidgets import QButtonGroup
        self.group = QButtonGroup(self)
        for rb in self.radios.values():
            self.group.addButton(rb)
        self.radios.get(self.values.get("SolutionType", "Modal"), self.radios["Modal"]).setChecked(True)
        box = QGroupBox("Auto Open")
        bl = QVBoxLayout(box)
        self.grid = PropertyGrid(self)
        self.grid.set([p for p in schema.DESIGN_SETTINGS if p.name != "SolutionType"], self.values, doc.evaluator())
        bl.addWidget(QLabel("Auto Open surrounds the model with an air region and an absorbing outer boundary.\n"
                            "Auto uses a first order radiation boundary lambda/3 away ('Create Open Region');\n"
                            "choose PML explicitly if needed. 'Auto Open - Filter' uses a fixed air margin with a\n"
                            "radiation boundary, as in filterbench."))
        bl.addWidget(self.grid)
        lay.addWidget(box)

        def sync(*_):
            planar = any(self.radios[t].isChecked() for t in schema.PLANAR_TYPES)
            box.setEnabled(not planar)
            box.setToolTip(schema.PLANAR_OPEN if planar else "")
        self.group.buttonToggled.connect(sync)
        sync()
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(560, 460)

    def result(self) -> dict:
        for t, rb in self.radios.items():
            if rb.isChecked():
                self.values["SolutionType"] = t
        return self.values


class ValidationDialog(QDialog):
    """Validation check; clicking a problem selects the object or assignment it is about."""
    from PySide6.QtCore import Signal as _Signal
    messageActivated = _Signal(str)
    ICON = {"ok": "✔", "info": "ℹ", "warning": "⚠", "error": "✖"}
    COLOR = {"ok": "#1e8449", "info": "#2471a3", "warning": "#b9770e", "error": "#c0392b"}

    def __init__(self, doc, parent=None, overlaps=None, resolve=None, sheets=None):
        """overlaps: classified overlapping solids (model.validate.Overlap) from the exact geometry check;
        resolve(list of Overlap) subtracts the winner of each from the loser; sheets: where the sheets lie in
        the solids (kernel.occ.sheet_placement)."""
        super().__init__(parent)
        self.setWindowTitle(f"Validation Check: {doc.project.name} - {doc.design.name}")
        checks = validate(doc.project, doc.design, doc.tess, doc.errors, overlaps, sheets)
        fixable = {ov.message: ov for ov in overlaps or [] if not ov.contained}
        self.ok = not any(c.level == "error" for c in checks)
        lay = QHBoxLayout(self)
        tree = QTreeWidget()
        tree.setHeaderHidden(True)
        for cat in CATEGORIES:
            lv = worst(checks, cat)
            top = QTreeWidgetItem([f"{self.ICON[lv]}  {cat}"])
            top.setForeground(0, QBrush(QColor(theme.ink(self.COLOR[lv]))))
            for c in checks:
                if c.category == cat:
                    it = QTreeWidgetItem([f"{self.ICON[c.level]}  {c.message}"])
                    it.setData(0, Qt.UserRole, c.message)
                    it.setForeground(0, QBrush(QColor(theme.ink(self.COLOR[c.level]))))
                    top.addChild(it)
            tree.addTopLevelItem(top)
            top.setExpanded(lv not in ("ok", "info"))
        tree.itemClicked.connect(lambda it, _c: self.messageActivated.emit(it.data(0, Qt.UserRole) or ""))
        lay.addWidget(tree, 1)
        side = QVBoxLayout()
        side.addWidget(QLabel("Validation check completed." if self.ok else
                              "Validation check found errors.\nPlease fix them before analyzing."))
        side.addStretch()
        if fixable and resolve is not None:
            # resolve overlaps the way the solver treats them: subtract the winning object from the other one
            one = QPushButton("Resolve Overlap")
            one.setToolTip("Subtract the object whose material applies in the selected overlap from the other "
                           "object (Subtract with Clone tool objects), so the model shows what is solved")
            one.setEnabled(False)
            tree.currentItemChanged.connect(lambda it, _p: one.setEnabled(
                it is not None and (it.data(0, Qt.UserRole) or "") in fixable))

            def run(ovs):
                self.accept()
                resolve(ovs)
            one.clicked.connect(lambda: run([fixable[tree.currentItem().data(0, Qt.UserRole)]]))
            every = QPushButton(f"Resolve All Overlaps ({len(fixable)})")
            every.clicked.connect(lambda: run(list(fixable.values())))
            side.addWidget(one)
            side.addWidget(every)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        side.addWidget(close)
        lay.addLayout(side)
        self.resize(760, 420)


class GridDialog(QDialog):
    def __init__(self, view, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Grid Settings")
        self.view = view
        f = QFormLayout(self)
        self.plane = QComboBox()
        self.plane.addItems(["XY", "YZ", "XZ"])
        self.plane.setCurrentText(view.grid_plane)
        self.auto = QCheckBox("Automatic spacing")
        self.auto.setChecked(view.grid_spacing is None)
        self.spacing = QDoubleSpinBox()
        self.spacing.setDecimals(4)
        self.spacing.setRange(1e-4, 1e5)
        self.spacing.setSuffix(" mm")
        self.spacing.setValue((view.grid_spacing or view.auto_spacing()) * 1e3)
        self.show = QCheckBox("Show grid")
        self.show.setChecked(view.show_grid)
        for lab, w in (("Working plane", self.plane), ("", self.auto), ("Spacing", self.spacing), ("", self.show)):
            f.addRow(lab, w)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def apply(self) -> None:
        v = self.view
        v.grid_plane = self.plane.currentText()
        v.grid_spacing = None if self.auto.isChecked() else self.spacing.value() * 1e-3
        v.show_grid = self.show.isChecked()
        v.update_grid()
        v.plotter.render()


class SnapModeDialog(QDialog):
    """Modeler > Snap Mode: which object snaps are active while drawing."""

    def __init__(self, view, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QGroupBox, QSpinBox
        from .viewer import SNAP_LABELS, SNAP_MODES
        self.setWindowTitle("Snap Mode")
        self.view = view
        lay = QVBoxLayout(self)
        box = QGroupBox("Snap to")
        v = QVBoxLayout(box)
        self.checks = {}
        for m in SNAP_MODES:
            c = QCheckBox(SNAP_LABELS[m])
            c.setChecked(m in view.snap_modes)
            v.addWidget(c)
            self.checks[m] = c
        lay.addWidget(box)
        f = QFormLayout()
        self.tol = QSpinBox()
        self.tol.setRange(2, 60)
        self.tol.setSuffix(" pixels")
        self.tol.setValue(int(view.snap_tolerance))
        f.addRow("Snap tolerance", self.tol)
        lay.addLayout(f)
        info = QLabel("Symbols: + grid, \u25a1 vertex, \u25b3 edge center, \u25cb face center, "
                      "\u25c7 quadrant, \u2295 arc center, \u00d7 on edge")
        info.setWordWrap(True)
        info.setStyleSheet(theme.css("color: #606060;"))
        lay.addWidget(info)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def apply(self) -> None:
        self.view.snap_modes = {m for m, c in self.checks.items() if c.isChecked()}
        self.view.snap_tolerance = self.tol.value()


SHARE_POLL_MS = 3000          # how often Options > Remote asks whether the local service still runs


class OptionsDialog(QDialog):
    """Tools > Options: HPC and analysis, modeler and general settings (stored per user)."""
    from PySide6.QtCore import Signal as _Signal
    remoteInfo = _Signal(object)          # info dict of the remote computer, or the error text
    _bgDone = _Signal(object, object)     # (callback, result) of work done in a background thread

    def __init__(self, win, parent=None):
        super().__init__(parent)
        import os
        from PySide6.QtWidgets import QSpinBox
        self.setWindowTitle("Options")
        self.win = win
        # Everything that may wait for the network or the disk (the local remote service, the network
        # addresses, the installed SPARTA version) runs in background threads: the dialog opens at once.
        self._bgDone.connect(self._bg_done)
        s = win.settings
        ncpu = os.cpu_count() or 1
        tabs = QTabWidget()
        lay = QVBoxLayout(self)
        lay.addWidget(tabs)

        hpc = QWidget()
        f = QFormLayout(hpc)
        self.all_cores = QCheckBox(f"Use all cores ({ncpu})")
        self.cores = QSpinBox()
        self.cores.setRange(1, ncpu)
        n = int(s.value("hpc/cores", 0))
        self.all_cores.setChecked(n <= 0)
        self.cores.setValue(n if n > 0 else ncpu)
        self.cores.setEnabled(n > 0)
        self.all_cores.toggled.connect(lambda v: self.cores.setEnabled(not v))
        self.workers = QSpinBox()
        self.workers.setRange(1, max(1, ncpu))
        self.workers.setValue(int(s.value("hpc/sweep_workers", 2)))
        self.solver = QComboBox()
        from ..solver import solver_choice
        self.solver.addItems(solver_choice.offered())     # without the solvers this platform cannot run
        self.solver.setCurrentText(s.value("hpc/default_solver", "Auto"))
        self.hpc_remote = QLabel()
        self.hpc_remote.setWordWrap(True)
        self.hpc_remote.setStyleSheet(theme.css("QLabel { background: palette(alternate-base); padding: 6px; "
                                      "border: 1px solid palette(mid); border-radius: 3px; }"))
        f.addRow(self.hpc_remote)
        f.addRow("Number of cores", self.all_cores)
        f.addRow("", self.cores)
        f.addRow("Parallel sweep processes", self.workers)
        f.addRow("Default matrix solver (new setups)", self.solver)
        self.sparta_state = QLabel()
        self.sparta_install = QPushButton()
        self.sparta_install.setToolTip("Installs the GPU/CPU sparse direct solver SPARTA (AGPL-3.0) of EMerge's\n"
                                       "author from its GitHub release into Hertzon's Python environment.\n"
                                       "Select it as 'SPARTA (GPU)' or 'SPARTA (CPU)' in a setup's Options.")
        self.sparta_install.clicked.connect(self._install_sparta)
        self._sparta_proc = None
        row = QHBoxLayout()
        row.addWidget(self.sparta_state, 1)
        row.addWidget(self.sparta_install)
        f.addRow("SPARTA solver", row)
        self._sparta_status()
        f.addRow(QLabel("Cores are used by the matrix solver, meshing and field post-processing.\n"
                        "A value in a setup's 'Solver threads' overrides this for that setup.\n"
                        "Analyses other computers send here (Remote) use these settings of this computer."))
        tabs.addTab(hpc, "HPC and Analysis")

        rem = QWidget()
        f = QFormLayout(rem)
        self.remote_on = QCheckBox("Solve on a remote computer")
        self.remote_on.setToolTip("Analyses go to the Hertzon remote service on another computer; results come\n"
                                  "back into this project's results folder. Off: solve on this computer.")
        self.remote_on.setChecked(s.value("remote/enabled", False, type=bool))
        self.remote_addr = QLineEdit(s.value("remote/address", ""))
        self.remote_addr.setPlaceholderText("simstation02 or 192.168.1.20:47820")
        from ..remote import keystore
        self.remote_token = QLineEdit(keystore.get(s, "remote/token"))
        self.remote_token.setEchoMode(QLineEdit.Password)
        self.remote_find = QPushButton("Find in Network ...")
        self.remote_find.setToolTip("Looks for computers in the local network that share themselves "
                                    "(Share this computer below)\nand connects with the pairing code shown there")
        self.remote_find.clicked.connect(self._find_remote)
        self.remote_test = QPushButton("Test Connection")
        self.remote_state = QLabel()
        self.remote_state.setWordWrap(True)
        self.remote_test.clicked.connect(self._test_remote)
        self._remote_info = None
        self.remoteInfo.connect(self._hpc_remote_state)
        self.remote_on.toggled.connect(lambda on: self._hpc_remote_state() if not on else self._ask_remote())
        f.addRow("", self.remote_on)
        from ..remote.ssh import DEFAULT_COMMAND
        self.remote_mode = QComboBox()
        self.remote_mode.addItem("Pairing (Hertzon service in the network)", "service")
        self.remote_mode.addItem("SSH login", "ssh")
        self.remote_mode.setCurrentIndex(max(0, self.remote_mode.findData(s.value("remote/mode", "service"))))
        f.addRow("Connection", self.remote_mode)
        crow = QHBoxLayout()
        crow.addWidget(self.remote_addr, 1)
        crow.addWidget(self.remote_find)
        f.addRow("Computer", crow)
        f.addRow("Token", self.remote_token)
        self.ssh_target = QLineEdit(s.value("remote/ssh_target", ""))
        self.ssh_target.setPlaceholderText("user@host, user@host:2222 or a host of ~/.ssh/config")
        self.ssh_key = QLineEdit(s.value("remote/ssh_key", ""))
        self.ssh_key.setPlaceholderText("empty: the SSH agent and the keys of ~/.ssh")
        browse = QPushButton("Browse ...")
        browse.clicked.connect(self._ssh_browse_key)
        krow = QHBoxLayout()
        krow.addWidget(self.ssh_key, 1)
        krow.addWidget(browse)
        self.ssh_start = QComboBox()
        self.ssh_start.addItem("Hertzon installed there: start it with the command", "python")
        self.ssh_start.addItem("Docker there: run the solver image of this version", "docker")
        self.ssh_start.setCurrentIndex(max(0, self.ssh_start.findData(s.value("remote/ssh_start", "python"))))
        self.ssh_command = QLineEdit(s.value("remote/ssh_command", DEFAULT_COMMAND) or DEFAULT_COMMAND)
        self.ssh_command.setToolTip("Runs Hertzon's remote module on that computer, default: where the\n"
                                    "Linux installer puts it; after pip install: python3 -m hertzon.remote")
        f.addRow("SSH login", self.ssh_target)
        f.addRow("Key file", krow)
        f.addRow("Hertzon there", self.ssh_start)
        f.addRow("Command", self.ssh_command)
        row = QHBoxLayout()
        row.addWidget(self.remote_test)
        row.addWidget(self.remote_state, 1)
        f.addRow("", row)
        hint = QLabel("<i>Find in Network</i> lists the computers that share themselves (<i>Share this "
                      "computer</i> below, on the other computer) and connects with the six-digit pairing code "
                      "shown there. Address and token can also be entered by hand.")
        hint.setWordWrap(True)
        f.addRow(hint)
        self.ssh_hint = QLabel(
            "For computers you can log in to with SSH (Linux or macOS: a workstation, a rented server). "
            "Hertzon logs in, starts its remote service there if it does not run yet and connects through an "
            "SSH tunnel, so nothing but SSH is reachable from the network. The login must work without a "
            "password prompt (SSH agent, a key without passphrase, or the key file above); test it once with "
            "<tt>ssh user@host</tt> in a terminal. The service keeps running there when Hertzon closes.")
        self.ssh_hint.setWordWrap(True)
        f.addRow(self.ssh_hint)
        self._remote_form = f
        self._remote_rows = {"service": [crow, self.remote_token, hint],
                             "ssh": [self.ssh_target, krow, self.ssh_start, self.ssh_command, self.ssh_hint]}
        self.remote_mode.currentIndexChanged.connect(lambda _i: self._remote_mode_changed())
        self.ssh_start.currentIndexChanged.connect(lambda _i: self._remote_mode_changed())

        from PySide6.QtWidgets import QApplication
        share = QGroupBox("Share this computer: let other Hertzon installations solve here")
        g = QFormLayout(share)
        self.share_state = QLabel()
        self.share_state.setWordWrap(True)
        self.share_state.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.share_btn = QPushButton()
        self.share_btn.clicked.connect(self._toggle_share)
        row = QHBoxLayout()
        row.addWidget(self.share_state, 1)
        row.addWidget(self.share_btn)
        g.addRow(row)
        self.share_addr = QLabel()
        self.share_addr.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.share_token = QLineEdit()
        self.share_token.setReadOnly(True)
        copy = QPushButton("Copy")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(self.share_token.text()))
        trow = QHBoxLayout()
        trow.addWidget(self.share_token, 1)
        trow.addWidget(copy)
        self.share_code = QLabel()
        self.share_code.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.share_code.setToolTip("Enter this code on the other computer after Find in Network; it changes "
                                   "with each start of the service")
        g.addRow("Computer", self.share_addr)
        g.addRow("Pairing code", self.share_code)
        g.addRow("Token", trow)
        self.share_auto = QCheckBox("Start the service at login (also without Hertzon open)")
        g.addRow("", self.share_auto)
        note = QLabel("The service keeps running when Hertzon is closed. The connection is meant for the "
                      "local network; the token is sent unencrypted. Windows may ask once whether Python "
                      "may accept connections: allow it for private networks.")
        note.setWordWrap(True)
        g.addRow(note)
        f.addRow(share)
        self._share_status()
        # the service may also stop outside this page (a crash, or the console window that the start of
        # Hertzon 0.4.17 and older opened was closed, #734): the state and the button follow it
        from PySide6.QtCore import QTimer
        self._share_gen, self._share_polling = 0, False   # start/stop count, a check is under way
        self._share_timer = QTimer(self)
        self._share_timer.setInterval(SHARE_POLL_MS)
        self._share_timer.timeout.connect(self._share_poll)
        self._share_timer.start()
        self._remote_mode_changed()
        tabs.addTab(rem, "Remote")
        tabs.addTab(self._cloud_tab(s), "Cloud")
        self._ask_remote() if self.remote_on.isChecked() else self._hpc_remote_state()

        mod = QWidget()
        f = QFormLayout(mod)
        self.units = QComboBox()
        self.units.addItems(["nm", "um", "mm", "cm", "meter", "mil", "in"])
        self.units.setCurrentText(s.value("modeler/default_units", "mm"))
        self.edit_new = QCheckBox("Edit properties of new primitives")
        self.edit_new.setChecked(win.edit_new_primitives)
        self.quality = QComboBox()
        self.quality.addItems(["coarse", "normal", "fine"])
        self.quality.setCurrentText(win.doc.display_quality)
        f.addRow("Default units of new designs", self.units)
        f.addRow("Display quality", self.quality)
        f.addRow("", self.edit_new)
        self.legend_box = QCheckBox("Box behind the legends of field plots")
        self.legend_box.setToolTip("Keeps the colour legend readable over fields and models.\n"
                                   "Drag a legend with the mouse to move it.")
        self.legend_box.setChecked(s.value("modeler/legend_box", True, type=bool))
        f.addRow("", self.legend_box)
        from .viewcube import DEFAULTS as NAVCUBE, POSITIONS, SIZES
        self.cube = {k: s.value(f"navcube/{k}", v, type=type(v)) for k, v in NAVCUBE.items()}
        self.cube_size = QComboBox()
        self.cube_size.addItems(["Off", *SIZES])
        self.cube_size.setCurrentText(self.cube["size"] if self.cube["show"] else "Off")
        self.cube_position = QComboBox()
        self.cube_position.addItems(list(POSITIONS))
        self.cube_position.setCurrentText(self.cube["position"])
        self.cube_buttons = QCheckBox("Zoom, fit and pan buttons under the navigation cube")
        self.cube_buttons.setChecked(self.cube["buttons"])
        f.addRow("Navigation cube", self.cube_size)
        f.addRow("Navigation cube position", self.cube_position)
        f.addRow("", self.cube_buttons)
        from .viewer import appearance_defaults, appearance_group
        self.colors = {k: s.value(f"{appearance_group()}/{k}", v) for k, v in appearance_defaults().items()}
        self.color_buttons = {}
        for key, label in (("selection", "Selection colour"), ("outline", "Selection outline"),
                           ("bg_top", "Background, top"), ("bg_bottom", "Background, bottom")):
            b = QPushButton()
            b.clicked.connect(lambda _=False, k=key: self._pick_appearance(k))
            self.color_buttons[key] = b
            f.addRow(label, b)
        reset = QPushButton("Default Colours")
        reset.clicked.connect(lambda: self._set_colors(appearance_defaults()))
        f.addRow("", reset)
        self._set_colors(self.colors)
        tabs.addTab(mod, "Modeler")

        gen = QWidget()
        f = QFormLayout(gen)
        self.theme = QComboBox()
        self.theme.addItems(list(theme.CHOICES))
        now = s.value(theme.SETTING, theme.DEFAULT)
        self.theme.setCurrentText(next((k for k, v in theme.CHOICES.items() if v == now), "Light"))
        self.theme.setToolTip("Colours of Hertzon. Same as system follows the light or dark setting of the\n"
                              "operating system. A change takes effect at the next start of Hertzon.")
        f.addRow("Theme", self.theme)
        self.emlog = QCheckBox("Show EMerge solver log in the Message Manager")
        self.emlog.setChecked(win.solver.show_emerge_log)
        f.addRow("", self.emlog)
        from .update_check import SETTING as UPDATE_SETTING
        self.update_check = QCheckBox("Check for a new Hertzon version at start")
        self.update_check.setToolTip("Asks GitHub for the newest release and, when one is available, shows its\n"
                                     "release notes with Install, Skip this version and Later. Nothing is installed\n"
                                     "without a click on Install, nothing is sent but the request itself, and\n"
                                     "without network nothing happens. Help > Check for Updates checks on request.")
        self.update_check.setChecked(s.value(UPDATE_SETTING, True, type=bool))
        f.addRow("", self.update_check)
        from .file_folders import DEFAULT_DIR
        self.project_dir = QLineEdit(s.value(DEFAULT_DIR, "") or "")
        self.project_dir.setPlaceholderText("empty: the folder of the last project")
        self.project_dir.setToolTip("File > Open starts in this folder after Hertzon is started. Later it starts\n"
                                    "in the folder of the project opened or saved last.")
        browse = QPushButton("Browse ...")
        browse.clicked.connect(self._browse_project_dir)
        row = QHBoxLayout()
        row.addWidget(self.project_dir, 1)
        row.addWidget(browse)
        f.addRow("Default project folder", row)
        self.kicad_dirs = QLineEdit(s.value("kicad/library_dirs", "") or "")
        self.kicad_dirs.setPlaceholderText("empty: KiCad's own library folders")
        self.kicad_dirs.setToolTip("Folders with KiCad footprint libraries (Name.pretty) and symbol libraries\n"
                                   "(Name.kicad_sym, Name.kicad_symdir), separated by ;. Downloads of SamacSys,\n"
                                   "SnapEDA or Ultra Librarian can go here. Searched before the folders of a KiCad\n"
                                   "installation; the project folder is always searched first.")
        f.addRow("KiCad library folders", self.kicad_dirs)
        tabs.addTab(gen, "General")

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _sparta_status(self, note: str = "") -> None:
        """The installed SPARTA version, looked up in the background (it scans the installed packages)."""
        from ..solver import sparta_setup
        self.sparta_state.setText(note or "Checking ...")
        self.sparta_install.setText("Install SPARTA")
        self.sparta_install.setEnabled(False)
        self._background(sparta_setup.installed_version, lambda v: self._sparta_show(v, note))

    def _sparta_show(self, v: str | None, note: str = "") -> None:
        from ..solver import sparta_setup
        if self._sparta_proc is None:
            self.sparta_install.setEnabled(True)
        self.sparta_state.setText(note or (f"SPARTA {v} installed" if v else "Not installed"))
        self.sparta_install.setText("Update SPARTA" if v and v != sparta_setup.VERSION else
                                    "Reinstall SPARTA" if v else "Install SPARTA")

    def _install_sparta(self) -> None:
        """pip installs the SPARTA release wheel in a QProcess; the next solve uses it."""
        from PySide6.QtCore import QProcess
        from ..solver import sparta_setup
        args = sparta_setup.install_args()
        p = QProcess(self.win)        # keeps running when the dialog is closed
        p.setProcessChannelMode(QProcess.MergedChannels)
        out: list[bytes] = []
        p.readyReadStandardOutput.connect(lambda: out.append(bytes(p.readAllStandardOutput())))

        def done(code, _status):
            text = b"".join(out).decode("utf-8", "replace").strip()
            if code == 0:
                # no restart: the solver processes are new for every run, and the open windows that list
                # the solvers (Solver Benchmark) ask again which of them can run now
                import importlib
                importlib.invalidate_caches()
                bench = getattr(self.win, "_benchmark", None)
                if bench is not None:
                    try:
                        bench.refresh_solvers()
                    except RuntimeError:      # its window is gone
                        pass
                self.win.msgs.add("info", f"SPARTA {sparta_setup.installed_version() or ''} installed; "
                                          "select it as the matrix solver of a setup (no restart needed)")
            else:
                self.win.msgs.add("error", f"Installing SPARTA failed: {text[-2000:]}")
            try:
                self._sparta_proc = self.win._sparta_proc = None
                self.sparta_install.setEnabled(True)
                self._sparta_status("" if code == 0 else "Installation failed (see Message Manager)")
            except RuntimeError:      # the dialog is gone
                pass
        p.finished.connect(done)
        self.sparta_install.setEnabled(False)
        self.sparta_state.setText("Installing ...")
        self._sparta_proc = self.win._sparta_proc = p
        p.start(args[0], args[1:])

    def _share_status(self, info: dict | None = None, checked: bool = False) -> None:
        from ..remote import local
        from ..remote.__main__ import autostart_enabled
        if not hasattr(self, "_share_auto0"):
            self._share_auto0 = autostart_enabled()
            self.share_auto.setChecked(self._share_auto0)
            self.share_token.setText(local.token())
        if not checked:
            # asking the service can take seconds (on Windows a refused connection to this computer
            # alone takes about two), and so can the host name lookup of the addresses
            self.share_state.setText("Checking ...")
            self.share_btn.setEnabled(False)
            if not getattr(self, "_share_addrs", None):
                self.share_addr.setText("...")
            self._background(lambda: (local.status(), local.share_addresses()),
                             lambda r: self._share_show(*r))
            return
        self._share_show(info)

    def _share_poll(self) -> None:
        """Ask the local service in the background whether it still runs (or runs again); only a change of
        that redraws the page."""
        from ..remote import local
        if self._share_polling or not self.isVisible() or not self.share_btn.isEnabled():
            return
        self._share_polling = True
        gen = self._share_gen

        def done(info):
            self._share_polling = False
            if gen != self._share_gen or not self.share_btn.isEnabled():
                return                                  # started or stopped meanwhile: that answer is old
            if (info is not None) != bool(getattr(self, "_share_running", False)):
                self._share_show(info)

        def work():
            try:
                return local.status()
            finally:
                self._share_polling = False
        self._background(work, done)

    def _share_show(self, info: dict | None, addrs: list[str] | None = None) -> None:
        from ..remote import local
        if addrs is not None:
            self._share_addrs = addrs
        self._share_running = info is not None
        self.share_btn.setEnabled(True)
        self.share_state.setText(f"Running: Hertzon {info.get('hertzon')}, {info.get('cores')} cores"
                                 + (", solving" if info.get("busy") else "") if info else "Not running")
        self.share_btn.setText("Stop Service" if info else "Start Service")
        self.share_addr.setText("  or  ".join(getattr(self, "_share_addrs", None) or local.share_addresses()))
        code = local.pairing_code() if info else ""
        self.share_code.setText(f"<b style='font-size:14pt; letter-spacing:3px'>{code[:3]} {code[3:]}</b>"
                                if code else "(shown while the service runs)")

    def _background(self, work, done) -> None:
        """Run WORK() in a thread and DONE(result) in the GUI thread afterwards (not when the dialog is gone)."""
        import threading

        def run():
            try:
                res = work()
            except Exception:  # noqa: BLE001  (the field keeps "Checking ..."; never from this thread to the GUI)
                return
            try:
                self._bgDone.emit(done, res)
            except RuntimeError:                       # the dialog is closed meanwhile
                pass
        threading.Thread(target=run, daemon=True).start()

    def _bg_done(self, done, res) -> None:
        try:
            done(res)
        except RuntimeError:                           # a widget of the closed dialog is gone
            pass

    def _toggle_share(self) -> None:
        from . import busy
        from ..remote import local
        running = self._share_running
        self._share_gen += 1
        info = busy.run(lambda: (local.stop(), local.status())[1] if running else local.start())
        if info is None and not running:
            self.share_state.setText("The service did not start; see service.log in "
                                     f"{local.default_workdir()}")
            return
        self._share_status(info, checked=True)

    def _find_remote(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        from . import busy
        from ..remote.client import RemoteError, discover, pair
        found = busy.run(discover)
        try:
            from ..remote import local
            own = local.status()
        except Exception:  # noqa: BLE001
            own = None
        if own:                                       # this computer itself is no remote computer for us
            found = [f for f in found if f.get("host") != own.get("host")]
        if not found:
            self.remote_state.setText("No computer in the network shares itself. On the other computer: "
                                      "Tools > Options > Remote > Start Service.")
            return
        names = [f"{f.get('host')}  ({f['address']}, Hertzon {f.get('hertzon')}, {f.get('cores')} cores"
                 + (", busy)" if f.get("busy") else ")") for f in found]
        name, ok = QInputDialog.getItem(self, "Find in Network", "Computer:", names, 0, False)
        if not ok:
            return
        sel = found[names.index(name)]
        code, ok = QInputDialog.getText(self, "Pairing Code",
                                        f"Pairing code shown on {sel.get('host')}\n(Tools > Options > Remote):")
        if not ok or not code.strip():
            return
        try:
            tok = pair(sel["address"], code.replace(" ", ""))
        except RemoteError as ex:
            self.remote_state.setText(str(ex))
            return
        self.remote_addr.setText(f"{sel.get('host')}:{sel['address'].rsplit(':', 1)[1]}")
        self.remote_token.setText(tok)
        self.remote_on.setChecked(True)
        self._test_remote()
        if self.remote_state.text().startswith("Connected"):
            return
        self.remote_addr.setText(sel["address"])          # the name does not resolve here: use the address
        self._test_remote()

    # ---- Cloud tab ----------------------------------------------------------------------------------
    def _cloud_tab(self, s) -> QWidget:
        from PySide6.QtWidgets import QDoubleSpinBox
        from ..remote.cloud import providers
        w = QWidget()
        f = QFormLayout(w)
        self.cloud_on = QCheckBox("Solve in the cloud")
        self.cloud_on.setToolTip("The first analysis creates a server at the cloud provider (one to three "
                                 "minutes);\nfurther analyses use it at once. It is deleted when the last Hertzon "
                                 "window that uses it closes, or when it is idle.")
        self.cloud_on.setChecked(s.value("cloud/enabled", False, type=bool))
        self.cloud_on.toggled.connect(lambda on: on and self.remote_on.setChecked(False))
        self.remote_on.toggled.connect(lambda on: on and self.cloud_on.setChecked(False))
        self.cloud_on.toggled.connect(lambda _on: self._hpc_remote_state())
        f.addRow("", self.cloud_on)
        from ..remote import keystore
        get = keystore.getter(s)
        self._cloud_vals = {}                  # provider -> the fields, kept while another provider is shown
        for key in providers.NAMES:
            creds = providers.credentials(get, key)
            stype, loc = providers.placement(get, key)
            self._cloud_vals[key] = {"token": creds[0], "secret": creds[1] if len(creds) > 1 else "",
                                     "location": loc, "type": stype}
        self.cloud_provider = QComboBox()
        for key, name in providers.NAMES.items():
            self.cloud_provider.addItem(f"{name} (untested)" if key in providers.UNTESTED else name, key)
        f.addRow("Provider", self.cloud_provider)
        self.cloud_token = QLineEdit()
        self.cloud_secret = QLineEdit()
        self.cloud_secret.setEchoMode(QLineEdit.Password)
        self.cloud_secret.setPlaceholderText("Secret access key")
        self.cloud_browse = QPushButton("Browse ...")
        self.cloud_browse.clicked.connect(self._cloud_browse_key)
        check = QPushButton("Check Account")
        check.clicked.connect(self._cloud_check)
        row = QHBoxLayout()
        row.addWidget(self.cloud_token, 1)
        row.addWidget(self.cloud_secret, 1)
        row.addWidget(self.cloud_browse)
        row.addWidget(check)
        self.cloud_token_label = QLabel("API token")
        f.addRow(self.cloud_token_label, row)
        self.cloud_how = QLabel()
        self.cloud_how.setOpenExternalLinks(True)
        self.cloud_how.setWordWrap(True)
        f.addRow(self.cloud_how)
        self.cloud_location = QComboBox()
        self.cloud_location.setEditable(True)
        self.cloud_type = QComboBox()
        self.cloud_type.setEditable(True)
        self._cloud_types: list[dict] = []
        self.cloud_location.currentIndexChanged.connect(lambda _i: self._cloud_fill_types())
        self.cloud_location_label = QLabel("Location")
        f.addRow(self.cloud_location_label, self.cloud_location)
        f.addRow("Server type", self.cloud_type)
        self._cloud_shown = ""
        self.cloud_provider.setCurrentIndex(max(0, self.cloud_provider.findData(providers.current(get))))
        self.cloud_provider.currentIndexChanged.connect(lambda _i: self._cloud_show())
        self._cloud_show()

        def spin(value, lo, hi, suffix, decimals=0):
            sp = QDoubleSpinBox()
            sp.setRange(lo, hi)
            sp.setDecimals(decimals)
            sp.setSuffix(suffix)
            sp.setValue(float(value))
            return sp
        self.cloud_idle = spin(s.value("cloud/idle_min", 30), 5, 1440, " min")
        self.cloud_quiet = spin(s.value("cloud/quiet_h", 2), 0.5, 48, " h", 1)
        self.cloud_contact = spin(s.value("cloud/contact_h", 48), 1, 720, " h")
        f.addRow("Delete the server when idle for", self.cloud_idle)
        f.addRow("... when the solver shows no progress for", self.cloud_quiet)
        f.addRow("... when no Hertzon is connected for", self.cloud_contact)
        self.cloud_requeue = QCheckBox("Queue an analysis again when its server is lost")
        self.cloud_requeue.setToolTip("When the cloud server disappears while an analysis runs on it (deleted "
                                      "outside Hertzon, crashed),\nthe analysis is queued once more and a new "
                                      "server is created for it. Off: it is reported as aborted.")
        self.cloud_requeue.setChecked(s.value("cloud/requeue_lost", False, type=bool))
        f.addRow("", self.cloud_requeue)
        self.cloud_state = QLabel("Check Account lists them")
        self.cloud_state.setWordWrap(True)
        self.cloud_state.setTextInteractionFlags(Qt.TextSelectableByMouse)
        delete = QPushButton("Delete Cloud Servers")
        delete.setToolTip("Deletes every server Hertzon created in this project or region (also those of other "
                          "computers)")
        delete.clicked.connect(self._cloud_delete_all)
        f.addRow("Servers", self.cloud_state)
        f.addRow("", delete)
        note = QLabel("Billing is for the time the server exists (Hetzner per started hour, the others per "
                      "second or minute); the status bar shows the price and the costs so far. All Hertzon windows "
                      "of this computer share the server; it is deleted when the last window that uses it "
                      "closes (with a question if analyses still run there). The server also deletes itself in "
                      "the cases above, so a crashed or disconnected Hertzon leaves nothing running; why a server "
                      "went is shown in the Message Manager and recorded in cloud/events.log of the Hertzon work "
                      "folder. The connection is an SSH tunnel (encrypted, the server's key is known in advance). "
                      "Cores and sweep processes: all of the server and 2. API tokens and keys are kept in "
                      f"{keystore.where()}.")
        note.setWordWrap(True)
        f.addRow(note)
        return w

    HOW = {
        "hetzner": ('<a href="https://console.hetzner.cloud/">console.hetzner.cloud</a>: create a project only '
                    "for Hertzon, then Security &gt; API tokens &gt; Generate (Read &amp; Write). The servers get "
                    "the token to delete themselves; it can do nothing outside this project."),
        "aws": ('<a href="https://console.aws.amazon.com/iam/">AWS console &gt; IAM</a>: create a user only for '
                "Hertzon with the policy in the Hertzon documentation (Remote computers &gt; AWS), then Security "
                "credentials &gt; Create access key. The key stays on this computer; the servers delete "
                "themselves by shutting down. New accounts may start only a few vCPUs: Service Quotas &gt; "
                "Amazon EC2 &gt; Running On-Demand Standard instances."),
        "gcp": ('<a href="https://console.cloud.google.com/">console.cloud.google.com</a>: create a project only '
                "for Hertzon and enable the Compute Engine API; IAM &amp; Admin &gt; Service accounts &gt; Create, "
                "with the roles Compute Instance Admin (v1) and Service Account User; then Keys &gt; Add key &gt; "
                "JSON. If the project forbids keys: install the gcloud CLI, run <tt>gcloud auth "
                "application-default login</tt> once (its file is found by itself) and enter the project ID. "
                "The key stays on this computer; the servers delete themselves with their own account."),
        "azure": ('<a href="https://portal.azure.com/">portal.azure.com</a>: create the resource group '
                  "<b>hertzon</b>, then a service principal with the role Contributor on it only (Cloud Shell: "
                  "<tt>az ad sp create-for-rbac --role Contributor --scopes /subscriptions/&lt;ID&gt;/"
                  "resourceGroups/hertzon</tt>). Paste what it prints (or choose a file with it) and the "
                  "subscription ID. The servers get it to delete themselves; it can do nothing outside the "
                  "resource group."),
    }

    def _cloud_browse_key(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, "Credentials", self.cloud_token.text(),
                                              "Key file (*.json);;All files (*)")
        if path:
            self.cloud_token.setText(path)

    def _cloud_key(self) -> str:
        return self.cloud_provider.currentData() or "hetzner"

    def _cloud_field(self, box) -> str:
        return box.currentData() or (box.currentText().split() or [""])[0]

    def _cloud_store(self) -> None:
        """Keep the fields of the provider shown now."""
        if self._cloud_shown:
            self._cloud_vals[self._cloud_shown] = {
                "token": self.cloud_token.text().strip(), "secret": self.cloud_secret.text().strip(),
                "location": self._cloud_field(self.cloud_location), "type": self._cloud_field(self.cloud_type)}

    def _cloud_show(self) -> None:
        """Show the fields of the chosen provider."""
        self._cloud_store()
        key = self._cloud_key()
        v = self._cloud_vals[key]
        aws, gcp, azure = key == "aws", key == "gcp", key == "azure"
        self.cloud_token.setText(v["token"])
        self.cloud_token.setEchoMode(QLineEdit.Normal if aws or gcp else QLineEdit.Password)
        self.cloud_token.setPlaceholderText({
            "aws": "Access key ID (AKIA...)", "gcp": "Service account key (JSON) or the gcloud login's file",
            "azure": '{"appId": ..., "password": ..., "tenant": ...} or its file'}.get(key, "API token (Read & Write)"))
        self.cloud_secret.setText(v["secret"])
        self.cloud_secret.setVisible(aws or gcp or azure)
        self.cloud_secret.setEchoMode(QLineEdit.Normal if azure or gcp else QLineEdit.Password)
        self.cloud_secret.setPlaceholderText({"azure": "Subscription ID", "gcp": "Project ID (only for the gcloud login)"}
                                             .get(key, "Secret access key"))
        self.cloud_browse.setVisible(gcp or azure)
        self.cloud_token_label.setText({"aws": "Access key", "gcp": "Key file",
                                        "azure": "Service principal"}.get(key, "API token"))
        self.cloud_location_label.setText({"aws": "Region", "gcp": "Zone", "azure": "Region"}.get(key, "Location"))
        from ..remote.cloud import providers
        warn = theme.css(f'<p style="color:#c0392b">{providers.WARNING}</p>') if key in providers.UNTESTED else ""
        self.cloud_how.setText(warn + self.HOW[key])
        self._cloud_types = []
        for box, val in ((self.cloud_location, v["location"]), (self.cloud_type, v["type"])):
            box.blockSignals(True)
            box.clear()
            box.addItem(val, val)
            box.blockSignals(False)
        self._cloud_shown = key
        if hasattr(self, "cloud_state"):
            self.cloud_state.setText("Check Account lists them")

    def _cloud_provider(self, location: str = ""):
        from ..remote.cloud import providers
        return providers.make(self._cloud_key(), (self.cloud_token.text(), self.cloud_secret.text()),
                              location or self._cloud_field(self.cloud_location))

    def _cloud_check(self) -> None:
        """Check the token, load locations and server types with prices, list Hertzon's servers."""
        from . import busy
        from ..remote.client import RemoteError
        prov = self._cloud_provider()
        at = self._cloud_field(self.cloud_location)
        try:
            locs, types, servers = busy.run(lambda: (prov.locations(), prov.server_types(), prov.servers()))
        except RemoteError as ex:
            self.cloud_state.setText(str(ex))
            return
        self._cloud_types, self._cloud_types_at = types, at
        cur = self.cloud_location.currentText().split()[0] if self.cloud_location.currentText() else ""
        self.cloud_location.blockSignals(True)
        self.cloud_location.clear()
        for loc in locs:
            where = ", ".join(x for x in (loc["city"], loc["country"]) if x)
            self.cloud_location.addItem(f"{loc['name']}  ({where})" if where else loc["name"], loc["name"])
        i = self.cloud_location.findData(cur)
        self.cloud_location.setCurrentIndex(max(0, i))
        self.cloud_location.blockSignals(False)
        self._cloud_fill_types()
        self._cloud_servers(servers)

    def _cloud_fill_types(self) -> None:
        if not self._cloud_types:
            return
        loc = self._cloud_field(self.cloud_location)
        key = self._cloud_key()
        aws = key in ("aws", "gcp", "azure")
        if aws and loc != getattr(self, "_cloud_types_at", loc):      # the types (and prices) of the region or zone
            from . import busy
            from ..remote.client import RemoteError
            prov = self._cloud_provider(loc)
            try:
                self._cloud_types = busy.run(prov.server_types)
                self._cloud_types_at = loc
            except RemoteError as ex:
                self.cloud_state.setText(str(ex))
                return
        cur = self._cloud_field(self.cloud_type)
        self.cloud_type.clear()
        for t in self._cloud_types:
            if loc not in t["prices"]:
                continue
            price = t["prices"].get(loc)
            if aws:
                cores = f"{t['cores']} vCPU" + (f" = {t['physical']} cores" if t.get("physical") != t["cores"]
                                                else ", one core each")
                cost = (f", {price:.3f} {t.get('currency', 'USD')}/h" if price else
                        (", price: see AWS" if key == "aws" else ""))
            else:
                cores = f"{t['cores']} {'dedicated' if t['dedicated'] else 'shared'} vCPU"
                cost = f", {price:.3f} EUR/h"
            self.cloud_type.addItem(f"{t['name']}  ({cores}, {t['memory']:g} GB{cost})", t["name"])
        i = self.cloud_type.findData(cur)
        self.cloud_type.setCurrentIndex(max(0, i))

    def _cloud_servers(self, servers: list[dict]) -> None:
        if not servers:
            self.cloud_state.setText("Connected; no Hertzon server is running.")
            return
        self.cloud_state.setText("Running: " + ", ".join(
            f"{x['name']} ({x['type']}, {x['status']}, from {x['client'] or '?'}{self._cloud_cost_text(x)})"
            for x in servers))

    def _cloud_cost_text(self, srv: dict) -> str:
        """', 2.3 h, about 0.36 EUR' for a server of the list (running time from its creation time, price of
        its type from Check Account); '' when unknown."""
        from datetime import datetime, timezone
        created = str(srv.get("created") or "")
        try:
            t0 = datetime.fromisoformat(created.replace("Z", "+00:00"))
            if t0.tzinfo is None:
                t0 = t0.replace(tzinfo=timezone.utc)
        except ValueError:
            return ""
        hours = max(0.0, (datetime.now(timezone.utc) - t0).total_seconds() / 3600)
        loc = self._cloud_field(self.cloud_location)
        t = next((t for t in self._cloud_types if t["name"] == srv.get("type")), None)
        price = (t or {}).get("prices", {}).get(loc) or (t or {}).get("price")
        text = f", {hours:.1f} h"
        if price:
            import math
            billed = math.ceil(hours) if self._cloud_key() == "hetzner" else hours
            text += f", about {billed * float(price):.2f} {(t or {}).get('currency', 'EUR')}"
        return text

    def _cloud_delete_all(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        from ..remote.client import RemoteError
        try:
            prov = self._cloud_provider()
            servers = prov.servers()
            if not servers:
                self._cloud_servers([])
                return
            names = ", ".join(x["name"] for x in servers)
            if QMessageBox.question(self, "Delete Cloud Servers",
                                    f"Delete {names}? Analyses running there are lost.") != QMessageBox.Yes:
                return
            for x in servers:
                prov.delete(x["id"])
            session = getattr(self.win, "cloud_session", None)
            if session is not None:         # the state shared by all windows: their analyses learn why
                session().forget("deleted with Delete Cloud Servers in Tools > Options")
            self._cloud_servers(prov.servers())
        except RemoteError as ex:
            self.cloud_state.setText(str(ex))

    def _ssh_mode(self) -> bool:
        return self.remote_mode.currentData() == "ssh"

    def _remote_where(self) -> str:
        return (self.ssh_target if self._ssh_mode() else self.remote_addr).text().strip()

    def _remote_mode_changed(self) -> None:
        mode = self.remote_mode.currentData()
        for key, items in self._remote_rows.items():
            for it in items:
                self._remote_form.setRowVisible(it, key == mode)
        if mode == "ssh":
            self._remote_form.setRowVisible(self.ssh_command, self.ssh_start.currentData() == "python")
        self.remote_state.setText("")
        self._remote_info = None
        self._hpc_remote_state()

    def _store_project_dir(self, s) -> None:
        from .file_folders import DEFAULT_DIR
        s.setValue(DEFAULT_DIR, self.project_dir.text().strip())

    def _browse_project_dir(self) -> None:
        from pathlib import Path
        from PySide6.QtWidgets import QFileDialog
        start = self.project_dir.text().strip() or str(Path.home())
        d = QFileDialog.getExistingDirectory(self, "Default project folder", start)
        if d:
            self.project_dir.setText(d)

    def _ssh_browse_key(self) -> None:
        from pathlib import Path
        from PySide6.QtWidgets import QFileDialog
        start = self.ssh_key.text() or str(Path.home() / ".ssh")
        path, _ = QFileDialog.getOpenFileName(self, "SSH key", start, "All files (*)")
        if path:
            self.ssh_key.setText(path)

    def _ssh_host(self):
        from ..remote.ssh import SSHHost, SSHSession
        return SSHHost(SSHSession(self.ssh_target.text(), self.ssh_key.text(), self.ssh_start.currentData(),
                                  self.ssh_command.text()))

    def _ask_remote(self) -> None:
        """Fetch the HPC settings of the remote computer in the background (shown on the HPC tab)."""
        import threading
        from ..remote.client import RemoteError, RemoteHost
        self._hpc_remote_state()
        addr, tok = self.remote_addr.text(), self.remote_token.text()
        if not addr.strip() or self._ssh_mode():        # SSH: Test Connection asks (it may start the service)
            return

        def ask():
            try:
                info = RemoteHost(addr, tok, timeout=5).info()
            except RemoteError as ex:
                info = str(ex)
            try:
                self.remoteInfo.emit(info)
            except RuntimeError:                       # the dialog is closed meanwhile
                pass
        threading.Thread(target=ask, daemon=True).start()

    def _hpc_remote_state(self, info=None) -> None:
        """HPC tab: when analyses run on a remote computer, its own Options decide cores and sweep processes;
        the fields here are greyed out and the note shows the remote computer's values."""
        if info is not None:
            self._remote_info = info
        cloud = getattr(self, "cloud_on", None) is not None and self.cloud_on.isChecked()
        on = cloud or (self.remote_on.isChecked() and bool(self._remote_where()))
        for w in (self.all_cores, self.workers):
            w.setEnabled(not on)
        self.cores.setEnabled(not on and not self.all_cores.isChecked())
        self.hpc_remote.setVisible(on)
        if not on:
            return
        if cloud:
            self.hpc_remote.setText(
                "\u24d8 Analyses run on a cloud server (Cloud tab). They use all of its cores and 2 parallel "
                "sweep processes. A setup's <i>Solver threads</i> and matrix solver travel with the project and "
                "still apply.<br>The fields below are for analyses on this computer.")
            return
        addr = self._remote_where()
        info = self._remote_info
        if isinstance(info, dict):
            cores, cpus = info.get("cores"), info.get("cpus")
            used = f"all {cores} cores" if cores and cores == cpus else f"{cores} cores" + (f" of {cpus}" if cpus else "")
            sw = info.get("sweep_workers")
            values = f"<b>{used}</b>" + (f", <b>{sw} parallel sweep processes</b>" if sw else "")
            where = f"<b>{info.get('host') or addr}</b>"
        elif isinstance(info, str):
            where, values = f"<b>{addr}</b>", f"not reachable now ({info})"
        elif self._ssh_mode():
            where, values = f"<b>{addr}</b>", "<i>Test Connection</i> (Remote tab) shows them"
        else:
            where, values = f"<b>{addr}</b>", "asking ..."
        self.hpc_remote.setText(
            f"\u24d8 Analyses run on {where} (Remote tab). Its own Tools &gt; Options apply there: {values}. "
            "A setup's <i>Solver threads</i> and matrix solver travel with the project and still apply.<br>"
            "The fields below are for analyses on this computer; untick <i>Solve on a remote computer</i> to "
            "change them.")

    def _test_remote(self) -> None:
        from . import busy
        from .. import __version__
        from ..remote.client import RemoteError, RemoteHost
        if self._ssh_mode():
            host = self._ssh_host()

            def ask():
                host.ensure()
                info = host.info()
                host.session.close()
                return info
        else:
            addr, tok = self.remote_addr.text(), self.remote_token.text()

            def ask():
                return RemoteHost(addr, tok, timeout=10).info()
        try:
            info = busy.run(ask)
        except RemoteError as ex:
            self.remote_state.setText(str(ex))
            return
        self._hpc_remote_state(info)
        text = (f"Connected: {info.get('host')}, Hertzon {info.get('hertzon')}, {info.get('cores')} cores"
                + (", busy" if info.get("busy") else "") + (f", {info['queued']} queued" if info.get("queued") else ""))
        if info.get("hertzon") != __version__:
            text += f". This computer runs {__version__}; install the same version on both."
        self.remote_state.setText(text)

    def _set_colors(self, colors: dict) -> None:
        self.colors = colors
        for k, b in self.color_buttons.items():
            c = QColor(colors[k])
            b.setText(c.name())
            b.setStyleSheet(f"background: {c.name()}; color: {'#000000' if c.lightness() > 110 else '#ffffff'};")

    def _pick_appearance(self, key: str) -> None:
        c = QColorDialog.getColor(QColor(self.colors[key]), self)
        if c.isValid():
            self._set_colors(self.colors | {key: c.name()})

    def apply(self) -> None:
        s, w = self.win.settings, self.win
        s.setValue("hpc/cores", 0 if self.all_cores.isChecked() else self.cores.value())
        s.setValue("hpc/sweep_workers", self.workers.value())
        s.setValue("hpc/default_solver", self.solver.currentText())
        s.setValue("remote/enabled", self.remote_on.isChecked())
        s.setValue("remote/address", self.remote_addr.text().strip())
        from ..remote import keystore
        keystore.put(s, "remote/token", self.remote_token.text().strip())
        s.setValue("remote/mode", self.remote_mode.currentData())
        s.setValue("remote/ssh_target", self.ssh_target.text().strip())
        s.setValue("remote/ssh_key", self.ssh_key.text().strip())
        s.setValue("remote/ssh_start", self.ssh_start.currentData())
        s.setValue("remote/ssh_command", self.ssh_command.text().strip())
        self._cloud_store()
        h, a, g = self._cloud_vals["hetzner"], self._cloud_vals["aws"], self._cloud_vals["gcp"]
        z = self._cloud_vals["azure"]
        s.setValue("cloud/provider", self._cloud_key())
        keystore.put(s, "cloud/hetzner_token", h["token"])
        s.setValue("cloud/location", h["location"] or "fsn1")
        s.setValue("cloud/server_type", h["type"] or "ccx33")
        s.setValue("cloud/aws_key_id", a["token"])
        keystore.put(s, "cloud/aws_secret", a["secret"])
        s.setValue("cloud/aws_region", a["location"] or "eu-central-1")
        s.setValue("cloud/aws_type", a["type"] or "m7a.2xlarge")
        s.setValue("cloud/gcp_key_file", g["token"])
        s.setValue("cloud/gcp_project", g["secret"])
        s.setValue("cloud/gcp_zone", g["location"] or "europe-west3-a")
        s.setValue("cloud/gcp_type", g["type"] or "c3d-standard-8")
        keystore.put(s, "cloud/azure_credentials", z["token"])
        s.setValue("cloud/azure_subscription", z["secret"])
        s.setValue("cloud/azure_location", z["location"] or "germanywestcentral")
        s.setValue("cloud/azure_type", z["type"] or "Standard_D8as_v5")
        from ..remote.cloud import providers
        s.setValue("cloud/enabled", self.cloud_on.isChecked() and providers.configured(keystore.getter(s)))
        s.setValue("cloud/requeue_lost", self.cloud_requeue.isChecked())
        s.setValue("cloud/idle_min", self.cloud_idle.value())
        s.setValue("cloud/quiet_h", self.cloud_quiet.value())
        s.setValue("cloud/contact_h", self.cloud_contact.value())
        if self.share_auto.isChecked() != self._share_auto0:
            import contextlib
            import io
            from ..remote.__main__ import autostart
            with contextlib.redirect_stdout(io.StringIO()):
                autostart(self.share_auto.isChecked(), [])
        s.setValue("modeler/default_units", self.units.currentText())
        w._toggle_edit_new(self.edit_new.isChecked())
        s.setValue("modeler/legend_box", self.legend_box.isChecked())
        w.view.set_legend_box(self.legend_box.isChecked())
        size = self.cube_size.currentText()
        cube = {"show": size != "Off", "size": self.cube["size"] if size == "Off" else size,
                "position": self.cube_position.currentText(), "buttons": self.cube_buttons.isChecked()}
        for k, v in cube.items():
            s.setValue(f"navcube/{k}", v)
        w.view.set_cube(**cube)
        from .viewer import appearance_defaults, appearance_group
        defaults = appearance_defaults()
        for k, v in self.colors.items():
            if v == defaults[k]:
                s.remove(f"{appearance_group()}/{k}")          # keeps following the default
            else:
                s.setValue(f"{appearance_group()}/{k}", v)
        chosen = theme.CHOICES[self.theme.currentText()]
        self.restart_for_theme = ""          # the theme that needs a restart to be seen (MainWindow.options)
        if chosen != s.value(theme.SETTING, theme.DEFAULT):
            s.setValue(theme.SETTING, chosen)
            if theme.looks_dark(chosen) != theme.dark:
                self.restart_for_theme = self.theme.currentText()
                w.msgs.add("info", f"Theme '{self.restart_for_theme}': takes effect at the next start of Hertzon")
        w.view.set_appearance(self.colors)
        w.a_editnew.setChecked(self.edit_new.isChecked())
        if self.quality.currentText() != w.doc.display_quality:
            w.set_quality(self.quality.currentText())
        w.a_emlog.setChecked(self.emlog.isChecked())
        from .update_check import SETTING as UPDATE_SETTING
        s.setValue(UPDATE_SETTING, self.update_check.isChecked())
        self._store_project_dir(s)
        s.setValue("kicad/library_dirs", self.kicad_dirs.text().strip())
        apply_kicad_dirs(s)
        w.apply_hpc_settings()


def apply_kicad_dirs(settings) -> None:
    """The KiCad library folders of Tools > Options for the footprint and symbol lookup."""
    from ..model import footprints
    text = settings.value("kicad/library_dirs", "") or ""
    footprints.user_dirs[:] = [d.strip() for d in str(text).split(";") if d.strip()]


class EditSourcesDialog(QDialog):
    """Edit Sources: magnitude and phase of every excitation for post processing, and for an
    incident wave the field that is shown (Total, Scattered or Incident)."""

    def __init__(self, parent, design, on_apply=None, names: list[str] | None = None,
                 labels: dict[str, str] | None = None, project=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QTableWidget, QTableWidgetItem, QComboBox, QDoubleSpinBox, QLabel, QHBoxLayout
        from ..model import sources as SRC
        self.design, self.project = design, project
        self.setWindowTitle("Edit Sources")
        outer = QVBoxLayout(self)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs)
        page = QWidget()
        self.tabs.addTab(page, "Power and Phase")
        lay = QVBoxLayout(page)
        # names: the terminals of a solved terminal design (its fields are stored per terminal), or the modes
        # of wave ports with several modes (fields stored per port mode)
        cur = SRC.get(design, names) or SRC.defaults(design, names)
        kinds = {e.name: e.kind for e in design.excitations}
        ports = {e.name for e in design.ports()}
        self.names = list(cur)
        t = QTableWidget(len(self.names), 5)
        t.setHorizontalHeaderLabels(["Source", "Type", "Magnitude", "Unit", "Phase (deg)"])
        t.verticalHeader().setVisible(False)
        self.mag, self.ph, self._types = {}, {}, {}
        for r, n in enumerate(self.names):
            pw = kinds.get(n) == "Incident Plane Wave"
            typ = "Incident Wave" if pw else "Port" if not names or n in ports else \
                "Terminal" if design.settings.get("SolutionType") == "Terminal" else "Port Mode"
            self._types[n] = typ
            lab = (labels or {}).get(n, "")
            for c, txt in ((0, n), (1, f"{typ}: {lab}" if lab else typ),
                           (3, "V/m" if pw else "W")):
                it = QTableWidgetItem(txt)
                it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                t.setItem(r, c, it)
            m = QDoubleSpinBox()
            m.setRange(0, 1e9)
            m.setDecimals(6)
            m.setValue(cur[n]["mag"])
            p = QDoubleSpinBox()
            p.setRange(-360, 360)
            p.setDecimals(3)
            p.setValue(cur[n]["phase"])
            t.setCellWidget(r, 2, m)
            t.setCellWidget(r, 4, p)
            self.mag[n], self.ph[n] = m, p
        t.resizeColumnsToContents()
        lay.addWidget(t)
        self.ftype = QComboBox()
        self.ftype.addItems(SRC.FIELD_TYPES)
        self.ftype.setCurrentText(SRC.field_type(design))
        if any(kinds.get(n) == "Incident Plane Wave" for n in self.names):
            row = QHBoxLayout()
            row.addWidget(QLabel("Incident wave fields to plot:"))
            row.addWidget(self.ftype)
            row.addStretch(1)
            lay.addLayout(row)
        lay.addWidget(QLabel("Field plots and animations use these sources; no new solve is needed. "
                             "Port fields are for 1 W incident power, scaled by sqrt(P)."
                             + ("\nTerminals: the other terminals are terminated in their reference "
                                "impedance. Differential mode with 1 W: 0.5 W on the positive terminal "
                                "at 0 deg and 0.5 W on the negative terminal at 180 deg."
                                if names and any(t == "Terminal" for t in self._types.values()) else "")
                             + ("\nPort modes: each mode of a wave port has its own power and phase."
                                if any(t == "Port Mode" for t in self._types.values()) else "")))
        self.feed_info = QLabel("")
        self.feed_info.setWordWrap(True)
        lay.addWidget(self.feed_info)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Apply | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        if project is not None:
            # the powers and phases a feed network (circuit with this design as EM block) sends into the elements
            fb = bb.addButton("From Circuit...", QDialogButtonBox.ActionRole)
            fb.setToolTip("Powers and phases from a feed network: a circuit design with this 3D design as an EM "
                          "block behind it (coupling and mismatch of the elements included)")
            fb.clicked.connect(self._from_circuit)
        # Apply: plots and reports follow the sources at once, the dialog stays open
        if on_apply is not None:
            bb.button(QDialogButtonBox.Apply).clicked.connect(lambda: on_apply(*self.values()))
        else:
            bb.button(QDialogButtonBox.Apply).hide()
        outer.addWidget(bb)
        self.signals_tab = None
        if ports and schema.has_signals(design):
            from .signals_tab import SignalsTab
            self.signals_tab = SignalsTab(design, design.evaluator(project), self, "" if not names else
                                          "Signals need ports with one mode each and a Modal or Planar MoM solution.")
            self.tabs.addTab(self.signals_tab, "Signals")
            if self.signals_tab.value():                    # a power board: its signals count, not the powers
                self.tabs.setCurrentIndex(1)
            self.resize(940, 680)
        else:
            self.tabs.tabBar().hide()
            self.resize(560, 320)

    def signals(self) -> dict | None:
        """The entries of the Signals tab (model.signals), None without any."""
        return self.signals_tab.value() if self.signals_tab is not None else None

    def values(self) -> tuple[dict, str]:
        return ({n: {"mag": self.mag[n].value(), "phase": self.ph[n].value()} for n in self.names},
                self.ftype.currentText())

    def _from_circuit(self) -> None:
        """Fill the table with the waves of a feed network (solver.feed_sources)."""
        from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QMessageBox
        from ..solver import feed_sources as FS
        circuits = FS.circuits_with(self.project, self.design.name)
        if not circuits:
            QMessageBox.information(self, "From Circuit", f"No circuit design holds '{self.design.name}' as an EM "
                                    "block. Drag the 3D design into a circuit design behind its feed network first.")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Sources From Circuit")
        form = QFormLayout(dlg)
        cir, blk, port = QComboBox(), QComboBox(), QComboBox()
        cir.addItems(circuits)
        freq = QLineEdit()
        pw, ph = QDoubleSpinBox(), QDoubleSpinBox()
        pw.setRange(0, 1e9)
        pw.setDecimals(6)
        pw.setValue(1.0)
        ph.setRange(-360, 360)
        ph.setDecimals(3)

        def fill(*_):
            d = self.project.design(cir.currentText())
            blk.clear()
            from ..solver.circuit import uses_circuit_model
            blocks = [c for c in FS.em_blocks(self.project, d, self.design.name) if not uses_circuit_model(c)]
            blk.addItems([c.name for c in blocks])
            port.clear()
            try:
                from ..solver.circuit import circuit_ports
                port.addItems([c.name for c in circuit_ports(self.project, d)[0]])
            except Exception:  # noqa: BLE001
                pass
            if blocks and not freq.text().strip():
                f0 = FS.default_frequency(self.project, self.design.name, blocks[0].props.get("Solution", ""))
                if f0:
                    freq.setText(f"{f0 / 1e9:g}GHz")
        cir.currentTextChanged.connect(fill)
        fill()
        form.addRow("Circuit:", cir)
        form.addRow("EM block:", blk)
        form.addRow("Frequency:", freq)
        form.addRow("Driven port:", port)
        form.addRow("Power (W):", pw)
        form.addRow("Phase (deg):", ph)
        form.addRow(QLabel("The other circuit ports are terminated in their Z0. One set of powers and phases is "
                           "used at all frequencies."))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            d = self.project.design(cir.currentText())
            f = d.evaluator(self.project).freq(freq.text()) if freq.text().strip() else None
            res = FS.feed_waves(self.project, d, blk.currentText(), f,
                                {port.currentText(): (pw.value(), ph.value())} if port.currentText() else None,
                                self.design.name)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "From Circuit", str(e))
            return
        for n, v in res.sources().items():
            if n in self.mag:
                self.mag[n].setValue(v["mag"])
                self.ph[n].setValue((v["phase"] + 180.0) % 360.0 - 180.0)
        rep = res.report()
        act = [r["active_reflection_dB"] for r in rep["elements"] if "active_reflection_dB" in r]
        self.feed_info.setText(
            f"From {res.circuit} ({res.block}) at {res.frequency / 1e9:g} GHz: {rep['P_incident_on_array_W']:.4g} W "
            f"on the elements, {rep['P_accepted_by_array_W']:.4g} W accepted, {rep['P_lost_in_network_W']:.4g} W "
            f"lost in the network, {rep['P_reflected_at_drive_W']:.4g} W back at the input"
            + (f"; active reflection {min(act):.1f} to {max(act):.1f} dB" if act else "") + "."
            + ("\n" + "\n".join(res.warnings) if res.warnings else ""))


class EquationCurveDialog(QDialog):
    """Equation Based Curve: presets, coordinate system, the three functions of the parameter t, its range
    and the number of points, with a live preview of the curve and the error (with the t where it happens)
    while typing. Same interface as ObjectPropertiesDialog (cmd_values, attr_values, applied)."""
    applied = Signal()

    def __init__(self, doc, obj: GeoObject, parent=None):
        super().__init__(parent)
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QCheckBox, QComboBox, QSpinBox, QWidget
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure
        from ..model.equation_presets import EQUATION_PRESETS
        self.setWindowTitle(f"Equation Based Curve: {obj.name}")
        self.doc = doc
        self.obj = obj
        self.cmd_values = dict(obj.history[0].props)
        lay = QVBoxLayout(self)
        tabs = QTabWidget()
        page = QWidget()
        row = QHBoxLayout(page)
        form = QFormLayout()
        self.preset = QComboBox()
        self.preset.addItem("(choose a preset...)")
        for name, _ in EQUATION_PRESETS:
            self.preset.addItem(name)
        self.preset.activated.connect(self._apply_preset)
        form.addRow("Preset:", self.preset)
        self.mode = QComboBox()
        self.mode.addItems(["Cartesian", "Cylindrical", "Y = f(X)"])
        form.addRow("Coordinates:", self.mode)
        self.f_edits, self.f_labels = [], []
        for _ in range(3):
            e, lb = QLineEdit(), QLabel()
            self.f_edits.append(e)
            self.f_labels.append(lb)
            form.addRow(lb, e)
        self.t0, self.t1 = QLineEdit(), QLineEdit()
        form.addRow("t start:", self.t0)
        form.addRow("t end:", self.t1)
        self.npts = QSpinBox()
        self.npts.setRange(2, 100000)
        form.addRow("Number of points:", self.npts)
        self.ctype = QComboBox()
        self.ctype.addItems(["Spline", "Polyline"])
        form.addRow("Curve type:", self.ctype)
        self.closed, self.covered = QCheckBox("Closed"), QCheckBox("Covered (sheet)")
        cb = QHBoxLayout()
        cb.addWidget(self.closed)
        cb.addWidget(self.covered)
        form.addRow("", cb)
        self.ref_btn = QPushButton("Constants && Functions...")
        self.ref_btn.setToolTip("Constants, functions, units and variables you can use in a value.\n"
                                "Double-click one to insert it at the cursor of the last edited field.")
        self.ref_btn.clicked.connect(self._show_reference)
        self.ref_dlg = None
        self._target = self.f_edits[0]
        form.addRow("", self.ref_btn)
        hint = QLabel("t is the parameter (_t works too). Design variables and units work; plain numbers are model "
                      "units, angles in radians unless written with deg.")
        hint.setWordWrap(True)
        hint.setStyleSheet(theme.css("color: #666;"))
        form.addRow(hint)
        self.info = QLabel()
        self.info.setWordWrap(True)
        form.addRow(self.info)
        left = QWidget()
        left.setLayout(form)
        left.setMinimumWidth(330)
        row.addWidget(left)
        self.fig = Figure(figsize=(4, 4), tight_layout=True)
        self.canvas = FigureCanvasQTAgg(self.fig)
        self.canvas.setMinimumSize(320, 320)
        row.addWidget(self.canvas, 1)
        tabs.addTab(page, "Curve")
        metal = _conductor(doc, obj)
        self.attr_values = {"Name": obj.name, "Material": obj.material,
                            "SolveInside": str(obj.solve_inside and not metal),
                            "Model": str(obj.model), "Color": obj.color, "Transparency": str(obj.transparency),
                            "DisplayWireframe": str(obj.wireframe), "Orientation": obj.orientation}
        self.attr = PropertyGrid(show_evaluated=False)
        self.attr.set(object_attributes(doc, obj.name), self.attr_values, None,
                      materials=MaterialList(doc, self),
                      readonly=("SolveInside",) if metal else ())
        tabs.addTab(self.attr, "Attribute")
        lay.addWidget(tabs)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Apply | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._ok = bb.button(QDialogButtonBox.Ok)
        self._apply_button = bb.button(QDialogButtonBox.Apply)
        self._apply_button.clicked.connect(lambda _=False: self._apply())
        QApplication.instance().focusChanged.connect(self._remember_target)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._update)
        self._load(self.cmd_values)
        for w in self.f_edits + [self.t0, self.t1]:
            w.textChanged.connect(self._changed)
        self.npts.valueChanged.connect(self._changed)
        for c in (self.mode, self.ctype):
            c.currentTextChanged.connect(self._changed)
        for c in (self.closed, self.covered):
            c.toggled.connect(self._changed)
        self.resize(860, 580)
        self._update()

    # ---- values ----------------------------------------------------------------------------------------
    def _load(self, v: dict) -> None:
        self.mode.setCurrentText(v.get("CoordinateSystem", "Cartesian") or "Cartesian")
        for e, k in zip(self.f_edits, ("XtFunction", "YtFunction", "ZtFunction")):
            e.setText(v.get(k, ""))
        self.t0.setText(v.get("tStart", "0"))
        self.t1.setText(v.get("tEnd", "1"))
        try:
            self.npts.setValue(int(float(v.get("NumOfPointsOnCurve", "60") or 60)))
        except ValueError:
            self.npts.setValue(60)
        self.ctype.setCurrentText(v.get("CurveType", "Spline") or "Spline")
        self.closed.setChecked(v.get("Closed") == "True")
        self.covered.setChecked(v.get("Covered") == "True")

    def values(self) -> dict:
        v = dict(self.cmd_values)
        v.update(CoordinateSystem=self.mode.currentText(), XtFunction=self.f_edits[0].text().strip(),
                 YtFunction=self.f_edits[1].text().strip(), ZtFunction=self.f_edits[2].text().strip(),
                 tStart=self.t0.text().strip() or "0", tEnd=self.t1.text().strip() or "0",
                 NumOfPointsOnCurve=str(self.npts.value()), CurveType=self.ctype.currentText(),
                 Closed=str(self.closed.isChecked()), Covered=str(self.closed.isChecked() and self.covered.isChecked()))
        return v

    # ---- constants & functions (same window as in Design Properties) ------------------------------------
    def _remember_target(self, _old, new) -> None:
        if new in self.f_edits or new in (self.t0, self.t1):
            self._target = new

    def _show_reference(self) -> None:
        if self.ref_dlg is not None:
            self.ref_dlg.close()
        v = dict(self.doc.project.variables)
        v.update(self.doc.design.variables)
        self.ref_dlg = ExpressionReferenceDialog(v, self.doc.design.units, self)
        self.ref_dlg.inserted.connect(self._insert_text)
        self.ref_dlg.show()

    def _insert_text(self, snippet: str) -> None:
        """Insert a constant / function / unit / variable at the cursor of the last edited field."""
        e = self._target if self._target is not None and self._target.isEnabled() else self.f_edits[1]
        if e.hasSelectedText():
            start, length = e.selectionStart(), len(e.selectedText())
        else:
            start, length = e.cursorPosition(), 0
        new, cursor = insert_into(e.text(), start, length, snippet)
        e.setText(new)
        e.setCursorPosition(cursor)
        self._target = e
        if self.ref_dlg is not None:
            name = {self.t0: "t start", self.t1: "t end"}.get(e) or self.f_labels[self.f_edits.index(e)].text().rstrip(":")
            self.ref_dlg.set_status(f"Inserted '{snippet}' into {name}.")
        self.activateWindow()
        e.setFocus()

    def done(self, r: int) -> None:
        if self.ref_dlg is not None:
            self.ref_dlg.close()
        try:
            QApplication.instance().focusChanged.disconnect(self._remember_target)
        except (RuntimeError, TypeError):
            pass
        super().done(r)

    def _apply_preset(self, i: int) -> None:
        from ..model.equation_presets import EQUATION_PRESETS
        if i <= 0:
            return
        v = {"CurveType": "Spline", "Covered": "False", **EQUATION_PRESETS[i - 1][1]}
        self._load(v)
        self._update()

    def _changed(self, *_args) -> None:
        self._timer.start()

    # ---- preview ---------------------------------------------------------------------------------------
    def _update(self) -> None:
        import numpy as np
        from ..kernel.occ import GeometryError, equation_curve_points
        from ..model.equation_presets import FIELD_LABELS
        mode = self.mode.currentText()
        for (txt, on), lb, e in zip(FIELD_LABELS[mode], self.f_labels, self.f_edits):
            lb.setText(txt + ":")
            e.setEnabled(on)
        self.covered.setEnabled(self.closed.isChecked())
        for e in self.f_edits + [self.t0, self.t1]:
            e.setStyleSheet(theme.css(""))
        ev = self.doc.evaluator()
        try:
            P = equation_curve_points(self.values(), ev)
        except Exception as err:  # noqa: BLE001
            msg = str(err)
            self._mark_error(msg, ev)
            self.info.setText(theme.css(f"<span style='color:#c0392b'>{msg}</span>"))
            self._ok.setEnabled(False)
            self._apply_button.setEnabled(False)
            self.fig.clear()
            self.canvas.draw_idle()
            return
        self._ok.setEnabled(True)
        self._apply_button.setEnabled(True)
        u = ev.unit_scale
        unit = ev.model_unit
        L = float(np.linalg.norm(np.diff(P, axis=0), axis=1).sum()) / u
        a, b = P[0] / u, P[-1] / u
        tiny = 1e-9 * max(1.0, float(np.abs(P).max()) / u)
        f = lambda q: ", ".join(f"{0.0 if abs(x) < tiny else x:.4g}" for x in q)  # noqa: E731
        self.info.setText(f"Start ({f(a)}) {unit}<br>End ({f(b)}) {unit}<br>Length {L:.4g} {unit}, "
                          f"{len(P)} points")
        self._plot(P / u, unit)

    def _mark_error(self, msg: str, ev) -> None:
        """Red background on the field that fails."""
        from ..model.expr import Evaluator
        bad = "background: #f8d7da;"
        for e in (self.t0, self.t1):
            if ev.check(e.text() or "0"):
                e.setStyleSheet(theme.css(bad))
        v = {**ev.variables, "_t": "0.5", "t": ev.variables.get("t", "0.5")}
        e2 = Evaluator(v, ev.model_unit)
        for e in self.f_edits:
            if e.isEnabled() and (e2.check(e.text() or "0") or (" t = " in msg and self._fails_at(e, msg, ev))):
                e.setStyleSheet(theme.css(bad))

    @staticmethod
    def _fails_at(edit, msg: str, ev) -> bool:
        import re
        from ..model.expr import Evaluator
        m = re.search(r"\bt = ([-+0-9.eE]+)", msg)
        if not m:
            return False
        v = {**ev.variables, "_t": m.group(1)}
        v.setdefault("t", m.group(1))
        return Evaluator(v, ev.model_unit).check(edit.text() or "0") is not None

    def _plot(self, P, unit: str) -> None:
        import numpy as np
        self.fig.clear()
        flat = np.ptp(P[:, 2]) <= 1e-9 * max(1.0, float(np.abs(P).max()))
        if flat:
            ax = self.fig.add_subplot(111)
            ax.plot(P[:, 0], P[:, 1], "-", color=theme.ink("#2b5fa8"), lw=1.8)
            ax.plot(*P[0, :2], "o", color=theme.ink("#2e8b57"), ms=5)
            ax.plot(*P[-1, :2], "s", color=theme.ink("#c0392b"), ms=5)
            ax.set_aspect("equal", adjustable="datalim")
            ax.set_xlabel(f"X ({unit})")
            ax.set_ylabel(f"Y ({unit})")
            ax.grid(True, alpha=0.3)
        else:
            ax = self.fig.add_subplot(111, projection="3d")
            ax.plot(P[:, 0], P[:, 1], P[:, 2], "-", color=theme.ink("#2b5fa8"), lw=1.8)
            ax.scatter(*P[0], color=theme.ink("#2e8b57"), s=20)
            ax.scatter(*P[-1], color=theme.ink("#c0392b"), marker="s", s=20)
            ax.set_box_aspect([max(float(np.ptp(P[:, i])), 1e-9) for i in range(3)])
            ax.set_xlabel(f"X ({unit})")
            ax.set_ylabel(f"Y ({unit})")
            ax.set_zlabel(f"Z ({unit})")
        self.canvas.draw_idle()

    def _apply(self) -> None:
        self._update()                       # the fields may have changed since the delayed preview
        if self._apply_button.isEnabled():
            self.cmd_values = self.values()
            self.applied.emit()

    def accept(self) -> None:
        self.cmd_values = self.values()
        self.attr_values = dict(self.attr_values)
        super().accept()
