"""Docked panels: Properties, Message Manager, Progress; and the Solution Data dialog."""
from __future__ import annotations

import collections
import time
from pathlib import Path

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
import shiboken6
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QBrush, QPalette
from PySide6.QtWidgets import (QFrame, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QProgressBar, QPushButton, QTabWidget, QDialog, QTableWidget, QTableWidgetItem, QComboBox,
                               QDialogButtonBox, QFormLayout, QAbstractItemView)

from . import theme
from ..model import schema
from ..model.expr import C0, OPTICAL_HZ, freq_text
from ..model.materials import normalize_color
from .props import PropertyGrid
from ..solver.results import ResultStore, results_dir, STOP_REASONS
from .doc import object_attributes, result_dir



def _conductor(doc, ob) -> bool:
    """The object's material is a conductor the solver treats by its surface: Solve Inside is off and locked."""
    from ..model.materials import is_conductor
    try:
        return is_conductor(doc.project.material(ob.material))
    except KeyError:
        return False

class _PropertyTabs(QTabWidget):
    """Tabs that give way to an empty panel while there are none: Qt fills the place of the missing page in the
    colour of a button, which stands out between the other panels on the dark theme."""

    def __init__(self, empty: QWidget, parent=None):
        super().__init__(parent)
        self.empty = empty
        self.setVisible(False)

    def tabInserted(self, index: int) -> None:
        super().tabInserted(index)
        self.empty.setVisible(False)
        self.setVisible(True)

    def tabRemoved(self, index: int) -> None:
        super().tabRemoved(index)
        if not self.count():
            self.setVisible(False)
            self.empty.setVisible(True)


class PropertiesPanel(QWidget):
    """Shows the properties of whatever is selected (object, command, boundary, setup...)."""

    edited = Signal(str)          # what changed ("model", "boundaries", ...)
    plotEdited = Signal(str, str)     # a plot under Field Overlays: its name before, its name now
    emissionEdited = Signal()
    sphereEdited = Signal(str)        # a far field setup: its patterns on the model follow
    patternRequested = Signal(str)    # show the 3D pattern of this far field setup on the model

    def __init__(self, doc, parent=None):
        super().__init__(parent)
        self.doc = doc
        empty = QFrame(self)
        empty.setFrameShape(QFrame.StyledPanel)
        empty.setBackgroundRole(QPalette.Base)
        empty.setAutoFillBackground(True)
        self.tabs = _PropertyTabs(empty, self)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel()
        self.title.setStyleSheet(theme.css("font-weight:bold; padding:2px;"))
        lay.addWidget(self.title)
        lay.addWidget(self.tabs, 1)
        lay.addWidget(empty, 1)
        self.target = None
        self._plots_shown = None          # the plot settings Properties shows, to notice a change elsewhere
        self._snap_done = False
        self._var_sort: tuple[int, bool] | None = None

    def clear(self) -> None:
        self.tabs.clear()
        self.title.setText("")
        self.target = None
        self._plots_shown = None

    def _grid(self, title: str, props, values: dict, on_change, ev=True, readonly=()) -> PropertyGrid:
        from .dialogs import MaterialList
        g = PropertyGrid(show_evaluated=ev)
        g.set(props, values, self.doc.evaluator() if ev else None,
              materials=MaterialList(self.doc, self), readonly=readonly)
        g.changed.connect(on_change)
        self.tabs.addTab(g, title)
        return g

    def show_object(self, name: str, command_index: int | None = None) -> None:
        self.clear()
        des = self.doc.design
        if not des.has_obj(name):
            return
        o = des.obj(name)
        self.target = ("object", name)
        self.title.setText(f"{name}")
        # Selecting the object shows only its creation command and attributes; later
        # commands (Unite, Move, ...) are listed under it in the model tree and show
        # their own properties when selected there.
        shown = 0 if command_index is None or command_index < 0 else command_index
        for i, c in enumerate(o.history):
            if i != shown:
                continue
            vals = dict(c.props)

            def ch(k, v, i=i, vals=vals):
                self.doc.checkpoint()
                self.doc.design.obj(name).history[i].props[k] = v
                self.doc.commit("model")
            self._grid(f"{c.kind}" if i else f"Command: {c.kind}", schema.GEOMETRY.get(c.kind, []), vals, ch)
        metal = _conductor(self.doc, o)
        attrs = {"Name": o.name, "Material": o.material, "SolveInside": str(o.solve_inside and not metal),
                 "Model": str(o.model), "Color": o.color, "Transparency": f"{o.transparency:g}",
                 "DisplayWireframe": str(o.wireframe), "Orientation": o.orientation}

        def ach(k, v):
            self.doc.checkpoint()
            ob = self.doc.design.obj(name)
            geometry = False
            if k == "Name":
                v = v.strip()
                if not v or (v != ob.name and v in self.doc.design.all_names()):
                    self.doc.message.emit("error", f"Cannot rename to '{v}'")
                    return
                rename_object(self.doc.design, ob.name, v)
                geometry = True
            elif k == "Material":
                ob.material = v
                try:
                    from ..model.materials import is_conductor
                    m = self.doc.project.material(v)
                    ob.color = m.color
                    ob.solve_inside = not is_conductor(m) and ob.model
                except KeyError:
                    pass
            elif k == "SolveInside":
                ob.solve_inside = v == "True" and not _conductor(self.doc, ob)
            elif k == "Orientation":
                ob.orientation = v      # the creation command is read in this coordinate system
                geometry = True
            elif k == "Model":
                ob.model = v == "True"
                if ob.model:
                    try:
                        from ..model.materials import is_conductor
                        ob.solve_inside = not is_conductor(self.doc.project.material(ob.material))
                    except KeyError:
                        ob.solve_inside = True
                else:
                    ob.solve_inside = False      # a non-model object is not solved at all
                geometry = True
            elif k == "Color":
                ob.color = normalize_color(v, ob.color)
            elif k == "Transparency":
                try:
                    ob.transparency = max(0.0, min(1.0, float(v)))
                except ValueError:
                    return
            elif k == "DisplayWireframe":
                ob.wireframe = v == "True"
            self.doc.commit("model" if geometry else "attributes", geometry=geometry)
        g = self._grid("Attribute", object_attributes(self.doc, name), attrs, ach, ev=False,
                       readonly=("SolveInside",) if metal else ())
        if command_index is None:
            self.tabs.setCurrentWidget(g)

    def show_component(self, name: str) -> None:
        """A part of a circuit design: its name and values, edited in place."""
        from ..model import circuit as CK
        self.clear()
        des = self.doc.design
        comp = next((c for c in des.components if c.name == name), None)
        if comp is None:
            return
        info = CK.TYPES[comp.type]
        self.target = ("component", name)
        self.title.setText(f"{name} ({info.label})")
        hidden = ("Thumbnail", "PortNames", "Ports", *CK.unused_values(des, comp, self.doc.project))
        subs = tuple(c.name for c in des.components if c.type == "SUBST")
        length = {"W", "S", "L", "H", "T", "W1", "W2", "W3", "W4", "Di", "Do", "G", "D", "P", "Radius"}
        # the roughness models as on a Finite Conductivity boundary, only the values of the chosen one
        rough = {p.name: p for p in schema.BOUNDARIES["Finite Conductivity"]
                 if p.name in ("RoughnessModel", "NoduleRadius", "SurfaceRatio")}
        props = [schema.P("Name", "text", name)]
        for k in [*info.props, *[k for k in comp.props if k not in info.props]]:
            if k in hidden:
                continue
            if k == "Subst":
                props.append(schema.P(k, "choice", "", label="Substrate", choices=subs or ("",)))
            elif k == "Design" and comp.type == "WGUIDE":
                names = CK.waveguide_designs(self.doc.project)
                props.append(schema.P(k, "choice", "", label="Index from", choices=("", *names), shown={"": "Neff and Ng"}))
            elif k == "Backed":
                props.append(schema.P(k, "choice", "False", label="Ground under the substrate",
                                      choices=("False", "True")))
            elif k == "Roughness" or k in rough:
                props.append(rough.get(k) or schema.P(k, "length", "", visible_if=("RoughnessModel", "!Huray")))
            elif k == "Kind":
                props.append(schema.P(k, "choice", "Subcircuit", choices=("Subcircuit", "Model card", "Verilog-A")))
            elif k in ("Net", "Num", "File", "Design", "Solution", "Model", "Pins", "Params", "Section", "OSDI"):
                props.append(schema.P(k, "text", ""))
            else:
                props.append(schema.P(k, "length" if k in length else "expr", ""))
        # a part saved before one of its properties existed shows the default, as in its dialog
        vals = {"Name": name, **{k: v for k, v in {**info.props, **comp.props}.items() if k not in hidden}}

        def ch(k, v):
            c = next((o for o in self.doc.design.components if o.name == self.target[1]), None)
            if c is None:
                return
            v = v.strip()
            if k == "Name":
                if not v or v == c.name:
                    return
                if any(o.name == v for o in self.doc.design.components):
                    self.doc.message.emit("error", f"A component named {v} exists already")
                    return
                self.doc.checkpoint()
                if c.type == "SUBST":                  # the lines follow a renamed substrate
                    for o in self.doc.design.components:
                        if o.props.get("Subst") == c.name:
                            o.props["Subst"] = v
                c.name = v
                self.target = ("component", v)
            else:
                if c.props.get(k) == v:
                    return
                self.doc.checkpoint()
                c.props[k] = v
            self.doc.commit("circuit", geometry=False)
        self._grid(info.label, props, vals, ch)

    def show_assignment(self, family: str, name: str) -> None:
        self.clear()
        try:
            a = self.doc.design.assignment(name)
        except KeyError:
            return
        self.target = (family, name)
        props = schema.assignment_props(family, a.kind)
        self.title.setText(f"{a.name} ({a.kind})")
        vals = dict(a.props)

        def ch(k, v):
            self.doc.checkpoint()
            self.doc.design.assignment(name).props[k] = v
            self.doc.commit({"boundary": "boundaries", "excitation": "excitations", "meshop": "mesh"}[family],
                            geometry=False)
        self._grid("General", props, vals, ch)

    def show_setup(self, name: str) -> None:
        self.clear()
        s = self.doc.design.setup(name)
        self.target = ("setup", name)
        self.title.setText(name)
        vals = dict(s.props)

        def ch(k, v):
            self.doc.checkpoint()
            self.doc.design.setup(name).props[k] = v
            self.doc.commit("analysis", geometry=False)
        des = self.doc.design
        if getattr(des, "kind", "3d") == "circuit":
            vals = {**schema.defaults(schema.CIRCUIT_SETUP), **vals}
            self._grid("General", schema.CIRCUIT_SETUP, vals, ch)
            return
        if schema.is_static(des) or schema.is_planar(des):
            sp = schema.PLANAR_SETUP if schema.is_planar(des) else schema.static_setup(des)
            vals = {**schema.defaults(sp), **vals}
            for tab in dict.fromkeys(p.tab for p in sp):
                self._grid(tab, [p for p in sp if p.tab == tab], vals, ch)
            return
        props = schema.EIGEN_SETUP if s.eigen else schema.SETUP
        pw = not des.ports() and any(e.kind == "Incident Plane Wave" and e.enabled for e in des.excitations)
        # an incident wave design converges on Delta Energy, a port design on Delta S
        drop = ({"MaximumDeltaS", "DeltaSQuantity", "UseMatrixConvergence", "MaxDeltaMag", "MaxDeltaPhase", "UsePowerBalance",
                 "MaxPowerBalance", "MaxDeltaEfficiency"} if pw
                else {"MaximumDeltaEnergy"})
        props = [p for p in props if p.name not in drop]
        for tab in dict.fromkeys(p.tab for p in props):
            self._grid(tab, [p for p in props if p.tab == tab], vals, ch)

    def show_sweep(self, setup: str, sweep: str) -> None:
        self.clear()
        s = self.doc.design.setup(setup)
        sw = next(x for x in s.sweeps if x.name == sweep)
        self.target = ("sweep", setup, sweep)
        self.title.setText(f"{setup} : {sweep}")
        vals = dict(sw.props)

        def ch(k, v):
            self.doc.checkpoint()
            next(x for x in self.doc.design.setup(setup).sweeps if x.name == sweep).props[k] = v
            self.doc.commit("analysis", geometry=False)
        self._grid("General", schema.sweep_props(self.doc.design), vals, ch)

    # ---- plots under Field Overlays, far field setups ----------------------------------------------------------
    def show_field_plot(self, name: str) -> None:
        """A field plot, radiation pattern or mesh plot: its settings, changed in place."""
        self.clear()
        fp = self._plot(name)
        if fp is None:
            return
        self.target = ("fieldplot", name)
        self._plot_grid(fp, "Plot")
        self._plots_shown = self._plot_state()

    def show_sphere(self, name: str) -> None:
        """A far field setup: its angles, and the settings of its 3D patterns on the model."""
        self.clear()
        sp = next((x for x in self.doc.design.spheres if x.name == name), None)
        if sp is None:
            return
        self.target = ("sphere", name)

        def ch(k, v):
            self.doc.checkpoint()
            next(x for x in self.doc.design.spheres if x.name == name).props[k] = v
            self.doc.commit("radiation", geometry=False)
            self.sphereEdited.emit(name)
        self._grid("General", schema.INFINITE_SPHERE, dict(sp.props), ch)
        plots = self._sphere_plots(name)
        for fp in plots:
            self._plot_grid(fp, fp.name)
        if not plots:
            self._grid("3D Pattern", [schema.P("ShowPattern", "bool", "False", label="Show on the model",
                                               help="Draws the 3D pattern on the model, listed under Field Overlays")],
                       {}, lambda k, v: v == "True" and QTimer.singleShot(0, lambda: self.patternRequested.emit(name)),
                       ev=False)
        self.tabs.setCurrentIndex(1)
        self.title.setText(name)
        self._plots_shown = self._plot_state()

    def show_emission(self, name: str) -> None:
        """An emission setup: distance, test site and limit line."""
        self.clear()
        es = next((x for x in self.doc.design.emissions if x.name == name), None)
        if es is None:
            return
        self.target = ("emission", name)

        def ch(k, v):
            self.doc.checkpoint()
            next(x for x in self.doc.design.emissions if x.name == name).props[k] = v
            self.doc.commit("radiation", geometry=False)
            self.emissionEdited.emit()
        self._grid("General", schema.EMISSION, dict(es.props), ch)
        self.tabs.setCurrentIndex(1)
        self.title.setText(name)

    def _plot(self, name: str):
        return next((p for p in self.doc.design.field_plots if p.name == name), None)

    def _sphere_plots(self, sphere: str) -> list:
        first = self.doc.design.spheres[0].name if self.doc.design.spheres else ""
        return [p for p in self.doc.design.field_plots
                if p.quantity == "RadiationField" and (p.props.get("sphere") or first) == sphere]

    def _plot_state(self):
        if not self.target or self.target[0] not in ("fieldplot", "sphere"):
            return None
        plots = [self._plot(self.target[1])] if self.target[0] == "fieldplot" else self._sphere_plots(self.target[1])
        sp = next((dict(x.props) for x in self.doc.design.spheres if x.name == self.target[1]), None) \
            if self.target[0] == "sphere" else None
        return repr((plots, sp))

    def follow_plots(self, force: bool = False) -> None:
        """Show the plot settings again when they were changed elsewhere (the Modify dialog, undo), or with force
        when there may be other solutions and frequencies to choose from (a finished analysis)."""
        if self.target and self.target[0] in ("fieldplot", "sphere") and \
                (force or self._plot_state() != self._plots_shown):
            # deferred: the change may come from a combo box of the grid that is replaced
            QTimer.singleShot(0, self._show_plots_again)

    def _show_plots_again(self) -> None:
        if self.target and self.target[0] in ("fieldplot", "sphere"):
            i = self.tabs.currentIndex()
            (self.show_field_plot if self.target[0] == "fieldplot" else self.show_sphere)(self.target[1])
            if 0 <= i < self.tabs.count():
                self.tabs.setCurrentIndex(i)

    def _plot_grid(self, fp, tab: str) -> None:
        import copy
        from . import plot_props as PP
        props, vals, maps = PP.rows(self.doc, fp)
        name = fp.name
        self.title.setText(name if fp.quantity == "RadiationField" else f"{name} ({fp.quantity})")

        def ch(k, v):
            cur = self._plot(name)
            if cur is None:
                return
            new = copy.deepcopy(cur)
            try:
                PP.apply(self.doc, new, k, v, maps)
            except ValueError as e:
                self.doc.message.emit("error", f"{name}: {e}")
                self.follow_plots(force=True)            # the old value again
                return
            if new != cur:
                self.doc.checkpoint()
                cur.__dict__.update(new.__dict__)
                if self.target == ("fieldplot", name):
                    self.target = ("fieldplot", new.name)
                if k in ("PlotQuantity", "PlotFrequency", "Excitation", "CutPlane", "Quality"):
                    self._plots_shown = self._plot_state()       # no other row depends on it: the grid stays
                    if fp.quantity != "RadiationField" and self.target[0] == "fieldplot":
                        self.title.setText(f"{name} ({new.quantity})")
                self.plotEdited.emit(name, new.name)
                self.doc.commit("fields", geometry=False)
            elif k in vals:
                self.follow_plots(force=True)                    # e.g. "30.0" typed for 30
        self._grid(tab, props, vals, ch, ev=False, readonly=PP.READONLY)

    def show_design(self) -> None:
        g = getattr(self, "_var_grid", None)
        if g is not None and shiboken6.isValid(g):
            self._var_sort = g.sort                     # the variables stay sorted as they were
        self.clear()
        des = self.doc.design
        self.target = ("design", des.name)
        self.title.setText(des.name)
        vals = dict(des.variables)
        props = [schema.Prop(k, "expr", v, help="Design variable") for k, v in des.variables.items()]

        def ch(k, v):
            self.doc.checkpoint()
            self.doc.design.variables[k] = v
            self.doc.commit("variables")
            if shiboken6.isValid(g):
                g.refresh_evaluated(self.doc.evaluator())   # variables that use this one show the new value
        g = self._grid("Variables", props, vals, ch)
        self._variables_grid(g)
        svals = dict(des.settings)

        def sch(k, v):
            self.doc.checkpoint()
            self.doc.design.settings[k] = v
            self.doc.commit("settings", geometry=False)
        self._grid("Design Settings", schema.DESIGN_SETTINGS, svals, sch)


    # ---- design variables: rename, context menu, copy / paste, sorting (#727) ----------------------------------
    def _variables_grid(self, g: PropertyGrid) -> None:
        from PySide6.QtGui import QKeySequence, QShortcut
        g.renamable = True
        g.sortable = True
        if self._var_sort is not None:
            g.sort = self._var_sort
            g.table.horizontalHeader().setSortIndicatorShown(True)
            g.table.horizontalHeader().setSortIndicator(g.sort[0], Qt.AscendingOrder if g.sort[1] else Qt.DescendingOrder)
        g.rebuild()
        self._var_grid = g
        g.renamed.connect(self.rename_variable)
        t = g.table
        t.setSelectionMode(QAbstractItemView.ExtendedSelection)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setContextMenuPolicy(Qt.CustomContextMenu)
        t.customContextMenuRequested.connect(lambda pos: self._variables_menu(g, pos))
        for key, fn in ((QKeySequence.Copy, lambda: self.copy_variables(self._picked_variables(g))),
                        (QKeySequence.Paste, self.paste_variables),
                        (QKeySequence.Delete, lambda: self.delete_variables(self._picked_variables(g))),
                        (QKeySequence("F2"), lambda: self._rename_prompt(self._picked_variables(g)))):
            sc = QShortcut(key, t)
            sc.setContext(Qt.WidgetShortcut)
            sc.activated.connect(fn)

    @staticmethod
    def _picked_variables(g: PropertyGrid, pos=None) -> list[str]:
        t = g.table
        rows = sorted({i.row() for i in t.selectedIndexes()})
        if pos is not None:
            r = t.rowAt(pos.y())
            if r >= 0 and r not in rows:
                rows = [r]
        if not rows and t.currentRow() >= 0:
            rows = [t.currentRow()]
        return [t.item(r, 0).data(Qt.UserRole) for r in rows if t.item(r, 0) is not None]

    def _variables_menu(self, g: PropertyGrid, pos) -> None:
        from PySide6.QtWidgets import QMenu, QApplication
        from . import var_ops
        names = self._picked_variables(g, pos)
        m = QMenu(self)
        m.addAction("Add Variable...", self.add_variable)
        m.addSeparator()
        a = m.addAction("Rename...", lambda: self._rename_prompt(names))
        a.setEnabled(len(names) == 1)
        m.addAction("Copy", lambda: self.copy_variables(names)).setEnabled(bool(names))
        a = m.addAction("Paste", self.paste_variables)
        a.setEnabled(bool(var_ops.from_text(QApplication.clipboard().text())))
        m.addAction("Duplicate", lambda: self.duplicate_variables(names)).setEnabled(bool(names))
        m.addAction("Delete", lambda: self.delete_variables(names)).setEnabled(bool(names))
        m.exec(g.table.viewport().mapToGlobal(pos))

    def _variables_changed(self, what: str = "variables") -> None:
        self.doc.commit(what)
        self.show_design()

    def rename_variable(self, old: str, new: str) -> bool:
        from ..model.varrename import rename_variable, check_name
        des = self.doc.design
        try:
            check_name(des.variables, old, new.strip(), [des])
        except ValueError as e:
            self.doc.message.emit("error", f"Cannot rename {old}: {e}")
            QTimer.singleShot(0, self.show_design)
            return False
        self.doc.checkpoint()
        n = rename_variable(self.doc.project, des, old, new.strip())
        self.doc.message.emit("info", f"Renamed variable {old} to {new.strip()}"
                              + (f" in {n} expression{'s' if n != 1 else ''}" if n else ""))
        # deferred: the rename came from an edit of the grid that is rebuilt now
        QTimer.singleShot(0, lambda: self._variables_changed())
        return True

    def _rename_prompt(self, names: list[str]) -> None:
        from PySide6.QtWidgets import QInputDialog
        if len(names) != 1:
            return
        new, ok = QInputDialog.getText(self, "Rename Variable",
                                       f"New name of {names[0]} (every expression that uses it follows):",
                                       text=names[0])
        if ok and new.strip() and new.strip() != names[0]:
            self.rename_variable(names[0], new)

    def copy_variables(self, names: list[str]) -> None:
        from PySide6.QtWidgets import QApplication
        from . import var_ops
        v = self.doc.design.variables
        if names:
            QApplication.clipboard().setText(var_ops.to_text((k, v[k]) for k in names if k in v))

    def paste_variables(self) -> None:
        from PySide6.QtWidgets import QApplication
        from . import var_ops
        items = var_ops.from_text(QApplication.clipboard().text())
        if not items:
            return
        self.doc.checkpoint()
        added = var_ops.merge(self.doc.design.variables, items)
        if added:
            self.doc.message.emit("info", "Pasted variables " + ", ".join(k for k, _ in added))
            self._variables_changed()

    def duplicate_variables(self, names: list[str]) -> None:
        from . import var_ops
        v = self.doc.design.variables
        if not names:
            return
        self.doc.checkpoint()
        for k in names:
            if k in v:
                v[var_ops.unique(k, v)] = v[k]
        self._variables_changed()

    def delete_variables(self, names: list[str]) -> None:
        from PySide6.QtWidgets import QMessageBox
        from ..model.varrename import uses
        des = self.doc.design
        names = [k for k in names if k in des.variables and not (k.startswith("stk_") and des.stackup is not None)]
        if not names:
            return
        used = {k: uses(self.doc.project, des, k) for k in names}
        used = {k: n for k, n in used.items() if n}
        if used and QMessageBox.question(
                self, "Delete Variable",
                "Still in use: " + ", ".join(f"{k} ({n}x)" for k, n in used.items())
                + ".\nThe expressions that use them will be invalid. Delete anyway?") != QMessageBox.Yes:
            return
        self.doc.checkpoint()
        for k in names:
            des.variables.pop(k, None)
        self._variables_changed()

    def add_variable(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        from . import var_ops
        v = self.doc.design.variables
        name, ok = QInputDialog.getText(self, "Add Variable", "Name:", text=var_ops.unique("var1", v))
        name = name.strip()
        if not ok or not name:
            return
        if not name.isidentifier() or name in v:
            self.doc.message.emit("error", f"Cannot add variable '{name}': "
                                  + ("it exists already" if name in v else "not a valid name"))
            return
        val, ok = QInputDialog.getText(self, "Add Variable", f"Value of {name}:", text="1mm")
        if not ok or not val.strip():
            return
        self.doc.checkpoint()
        v[name] = val.strip()
        self._variables_changed()


def rename_object(des, old: str, new: str) -> None:
    for o in des.objects:
        if o.name == old:
            o.name = new
        if o.consumed_by == old:
            o.consumed_by = new
        for c in o.history:
            if "Tools" in c.props:
                c.props["Tools"] = ",".join(new if t.strip() == old else t.strip() for t in c.props["Tools"].split(",")
                                            if t.strip())
    for lst in (des.boundaries, des.excitations, des.mesh_ops):
        for a in lst:
            a.objects = [new if x == old else x for x in a.objects]
            for f in a.faces:
                if f.obj == old:
                    f.obj = new
            for e in a.edges:
                if e.obj == old:
                    e.obj = new
    for fp in des.field_plots:
        fp.objects = [new if x == old else x for x in fp.objects]
        for f in fp.faces:
            if f.obj == old:
                f.obj = new


class MessageManager(QListWidget):
    """Message list; clicking a message selects the object / boundary / setup it is about."""
    COLORS = {"info": "#1b4f72", "warning": "#b9770e", "error": "#c0392b", "debug": "#7f8c8d"}
    ICONS = {"info": "ⓘ", "warning": "⚠", "error": "✖", "debug": "·"}
    messageActivated = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.itemClicked.connect(lambda it: self.messageActivated.emit(it.data(Qt.UserRole) or ""))
        self.setToolTip("Click a message to select the object, boundary or setup it refers to.\n"
                        "Right-click: copy or clear messages.")
        self.setSelectionMode(QListWidget.ExtendedSelection)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)

    def _menu(self, pos) -> None:
        from PySide6.QtWidgets import QApplication, QMenu
        m = QMenu(self)
        sel = self.selectedItems()
        a = m.addAction("Copy", lambda: QApplication.clipboard().setText("\n".join(i.text() for i in sel)))
        a.setEnabled(bool(sel))
        a = m.addAction("Clear Selected Messages", lambda: [self.takeItem(self.row(i)) for i in sel])
        a.setEnabled(bool(sel))
        m.addSeparator()
        a = m.addAction("Clear All Messages", self.clear)
        a.setEnabled(self.count() > 0)
        m.exec(self.viewport().mapToGlobal(pos))

    MAX_ITEMS = 3000
    FLUSH_MS = 100

    def add(self, level: str, text: str) -> None:
        """Debug lines (the solver log: thousands per second) are collected and added every FLUSH_MS in one go; any
        other message is added at once, after the debug lines before it. One item and one scroll per log line kept the
        window busy for minutes ("not responding", #658)."""
        if level == "debug" and not getattr(self, "show_debug", False):
            return
        row = (level, time.strftime("%H:%M:%S"), text)
        if level != "debug":
            self.flush()
            self._append([row])
            return
        pending = self.__dict__.setdefault("_pending", collections.deque(maxlen=self.MAX_ITEMS))
        pending.append(row)                     # more than the list keeps would be dropped by it anyway
        timer = self.__dict__.get("_flush_timer")
        if timer is None:
            timer = self._flush_timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self.flush)
        if not timer.isActive():
            timer.start(self.FLUSH_MS)

    def flush(self) -> None:
        """Add the collected debug lines now."""
        pending = self.__dict__.get("_pending")
        if pending:
            rows = list(pending)
            pending.clear()
            self._append(rows)

    def clear(self) -> None:
        self.__dict__.get("_pending", []).clear()
        super().clear()

    def _append(self, rows: list) -> None:
        self.setUpdatesEnabled(False)
        try:
            for level, stamp, text in rows:
                it = QListWidgetItem(f"{self.ICONS.get(level, '')} [{stamp}] {text}")
                it.setData(Qt.UserRole, text)
                it.setForeground(QBrush(QColor(theme.ink(self.COLORS.get(level, "#000000")))))
                self.addItem(it)
            extra = self.count() - self.MAX_ITEMS
            if extra > 0:
                self.model().removeRows(0, extra)
        finally:
            self.setUpdatesEnabled(True)
        self.scrollToBottom()


def job_kind(j) -> str:
    if j.optimization:
        return "Optimization"
    if getattr(j, "parametric", ""):
        return "Parametric"
    if getattr(j, "tuning", ""):
        return "Tuning"
    return "Generate Mesh" if j.mesh_only else ("Sweep only" if j.sweep else "Analyze")


class ProgressPanel(QWidget):
    """Progress window with the analysis queue: every running or queued job is a row with its own
    progress bar and state, estimate from the last run; abort, remove from queue, reorder. When this
    computer shares itself (Tools > Options > Remote), the analyses other computers sent here are rows too."""
    abortRequested = Signal()
    hostedFetched = Signal(object)          # list of the jobs of the remote service on this computer
    HOSTED_POLL_MS = 3000
    COLS = ["Analysis", "Progress", "State", "Estimate (last run)"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.solver = None
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 2)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        # every column can be dragged; Analysis fits its name up to 200 px (the full name is in its tooltip),
        # so that a long project name does not push the progress bar out of sight (#545)
        from .columns import FitColumns
        self._columns = FitColumns(self.table, fit=(0, 2), max_width={0: 200}, stretch_last=True)
        self.table.setColumnWidth(1, 220)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        lay.addWidget(self.table, 1)
        btns = QVBoxLayout()
        self.abort = QPushButton("Abort")
        self.abort.setEnabled(False)
        self.abort.clicked.connect(self.abortRequested.emit)
        btns.addWidget(self.abort)
        for text, fn in (("Remove", self._remove), ("Up", lambda: self._move(-1)), ("Down", lambda: self._move(1))):
            bt = QPushButton(text)
            bt.clicked.connect(fn)
            btns.addWidget(bt)
        btns.addStretch()
        lay.addLayout(btns)
        self._progress: dict[str, tuple[float, str]] = {}      # running job -> (percent, text)
        self._post: tuple[str, float] | None = None
        self.abort.clicked.disconnect()
        self.abort.clicked.connect(self._abort_clicked)
        self._hosted: list[dict] = []                           # analyses of other computers solving here
        self._hosted_rows: dict[int, str] = {}                  # table row -> job id on the service
        self._fetching = False
        self.hostedFetched.connect(self._set_hosted)
        from PySide6.QtCore import QTimer
        self._hosted_timer = QTimer(self)
        self._hosted_timer.timeout.connect(self._poll_hosted)
        self._hosted_timer.start(self.HOSTED_POLL_MS)

    # ---- analyses other computers sent to this one ---------------------------------------------------
    def _poll_hosted(self) -> None:
        if self._fetching:
            return
        self._fetching = True
        import threading

        def fetch():
            try:
                from ..remote import local
                jobs = local.hosted_jobs() or []
            except Exception:  # noqa: BLE001
                jobs = []
            try:
                self.hostedFetched.emit(jobs)
            except RuntimeError:                       # the window was closed meanwhile
                pass
        threading.Thread(target=fetch, daemon=True).start()

    def _set_hosted(self, jobs: list) -> None:
        self._fetching = False
        if jobs != self._hosted:
            self._hosted = jobs
            self.refresh()

    def _abort_clicked(self) -> None:
        jid = self._hosted_rows.get(self.table.currentRow())
        if jid is None:
            self.abortRequested.emit()
            return
        import threading

        def abort():
            try:
                from ..remote import local
                local.abort_hosted(jid)
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=abort, daemon=True).start()

    def _bar(self, row: int, value: float | None) -> None:
        """Progress bar in the row (None: queued, no bar)."""
        if value is None:
            self.table.removeCellWidget(row, 1)
            return
        bar = self.table.cellWidget(row, 1)
        if not isinstance(bar, QProgressBar):
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setTextVisible(True)
            self.table.setCellWidget(row, 1, bar)
        bar.setValue(int(max(0.0, min(100.0, value))))

    def _set(self, row: int, col: int, text: str) -> None:
        it = self.table.item(row, col)
        if it is None:
            self.table.setItem(row, col, QTableWidgetItem(text))
        elif it.text() != text:
            it.setText(text)

    def post_progress(self, text: str | None, value: float = 0.0) -> None:
        """A row in the queue for post-processing in the GUI (field data for a plot, far fields ...);
        text None removes it."""
        old = self._post
        self._post = (text, value) if text is not None else None
        if (old is None) != (self._post is None) or (old and self._post and old[0] != text):
            self.refresh()
        elif self._post and self.table.rowCount():
            self._bar(0, value)

    def set_manager(self, solver) -> None:
        self.solver = solver
        solver.queueChanged.connect(self.refresh)
        self.refresh()

    @staticmethod
    def estimate(job) -> str:
        """Time and memory of the last run of this setup (shows them in the profile)."""
        try:
            prof = ResultStore(job.out).read_json("profile.json", None)
        except Exception:  # noqa: BLE001
            prof = None
        if not prof:
            return "no previous run"
        tot = max((float(x.get("total", 0)) for x in prof), default=0.0)
        mem = max((float(x.get("memory", 0) or 0) for x in prof), default=0.0)
        txt = f"~{tot:.0f} s" if tot < 120 else f"~{tot / 60:.1f} min"
        if mem > 0:
            txt += f", ~{mem / 1024:.2f} GB" if mem > 1024 else f", ~{mem:.0f} MB"
        return txt

    def refresh(self) -> None:
        if self.solver is None:
            return
        jobs = ([(self.solver.job, "Running")] if self.solver.job else []) + [(j, "Queued") for j in self.solver.queue]
        off = 1 if self._post else 0
        self.table.setRowCount(len(jobs) + off + len(self._hosted))
        if self._post:
            text, value = self._post
            for c, v in ((0, "Post-processing"), (2, text), (3, "")):
                self._set(0, c, v)
            self._bar(0, value)
        running = {j.key for j, st in jobs if st == "Running"}
        self._progress = {k: v for k, v in self._progress.items() if k in running}
        for r, (j, state) in enumerate(jobs, start=off):
            kind = job_kind(j)
            value, text = self._progress.get(j.key, (0.0, "")) if state == "Running" else (None, "")
            self._set(r, 0, j.key)
            self.table.item(r, 0).setToolTip(j.key)
            self._set(r, 2, (f"{kind}: {text}" if text else f"{state} ({kind})"))
            self.table.item(r, 2).setToolTip(self.table.item(r, 2).text())
            self._set(r, 3, self.estimate(j))
            self._bar(r, value)
        self._hosted_rows = {}
        for r, h in enumerate(self._hosted, start=off + len(jobs)):
            who = h.get("client") or "another computer"
            name = h.get("label") or f"{h.get('project', '')} - {h.get('design', '')} - {h.get('name', '')}"
            self._hosted_rows[r] = h.get("id", "")
            self._set(r, 0, f"{name} (from {who})")
            self.table.item(r, 0).setToolTip(self.table.item(r, 0).text())
            if h.get("state") == "running":
                self._set(r, 2, f"Solving for {who}" + (f": {h['text']}" if h.get("text") else ""))
                self._bar(r, float(h.get("progress", 0.0)))
            else:
                self._set(r, 2, f"Queued for {who}")
                self._bar(r, None)
            self.table.item(r, 2).setToolTip("Sent by another computer to the remote service on this one; "
                                             "select it and press Abort to stop it")
            self._set(r, 3, "")
        self.abort.setEnabled(bool(running) or bool(self._hosted))

    def _sel_key(self) -> str | None:
        r = self.table.currentRow()
        it = self.table.item(r, 0) if r >= 0 else None
        return it.text() if it else None

    def _remove(self) -> None:
        k = self._sel_key()
        if k and self.solver:
            if self.solver.job and self.solver.job.key == k:
                self.abortRequested.emit()
            else:
                self.solver.remove(k)

    def _move(self, d: int) -> None:
        k = self._sel_key()
        if k and self.solver:
            self.solver.move(k, d)

    def update_progress(self, key: str, value: float, text: str) -> None:
        self._progress[key] = (value, text)
        self.abort.setEnabled(0 <= value < 100 and text not in ("Done", "Failed"))
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if it and it.text() == key and self.solver is not None and self.solver.job is not None \
                    and self.solver.job.key == key:
                j = self.solver.job
                kind = job_kind(j)
                self._set(r, 2, f"{kind}: {text}")
                self.table.item(r, 2).setToolTip(self.table.item(r, 2).text())
                self._bar(r, value)
                return


class SolutionDataDialog(QDialog):
    """Solutions window: Profile / Convergence / Matrix Data / Mesh Statistics (/ Eigenmode Data)."""

    def __init__(self, doc, setup: str, parent=None):
        super().__init__(parent)
        self.doc = doc
        self.setWindowTitle(f"Solutions: {doc.project.name} - {doc.design.name}")
        lay = QVBoxLayout(self)
        top = QFormLayout()
        self.sim = QComboBox()
        self.sim.addItems([s.name for s in doc.design.setups])
        self.sim.setCurrentText(setup)
        self.sim.currentTextChanged.connect(self._load)
        top.addRow("Simulation:", self.sim)
        # the current design, every solved parametric variation and every optimization evaluation with
        # results: their passes, matrix data and mesh statistics without changing the design
        self.var = QComboBox()
        self.var.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.var.setMinimumContentsLength(40)
        self.var.activated.connect(self._variation_chosen)
        self._chosen = False                  # the user picked an entry (else it follows a running study)
        top.addRow("Design Variation:", self.var)
        lay.addLayout(top)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        bb.button(QDialogButtonBox.Close).clicked.connect(self.accept)
        lay.addWidget(bb)
        self.resize(960, 620)
        self._sig = None
        self._load(setup)
        # an optimization or parametric run solves in its own processes, without pass signals for this window:
        # look for new evaluations and passes every two seconds and show them
        from PySide6.QtCore import QTimer
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)
        self._timer.start(2000)

    def reload(self, *_args) -> None:
        self._load(self.sim.currentText(), keep_variation=True)

    def _variation_chosen(self, *_args) -> None:
        self._chosen = True
        self._load(self.sim.currentText(), keep_variation=True)

    def _signature(self, setup: str):
        from ..solver.parametric import solution_variations
        try:
            labels = tuple(lbl for lbl, _ in solution_variations(self.doc.project, self.doc.design, setup))
        except Exception:  # noqa: BLE001
            labels = ()
        times = []
        if self.st is not None:
            for name in ("convergence.json", "status.json", "profile.json"):
                try:
                    times.append((self.st.folder / name).stat().st_mtime_ns)
                except OSError:
                    times.append(0)
        return labels, tuple(times)

    def _poll(self) -> None:
        if not self.isVisible() or not self.doc.project.path:
            return
        if self._signature(self.sim.currentText()) != self._sig:
            self.reload()

    def _variations(self, setup: str, keep: bool) -> Path | None:
        """Fill the Design Variation list for `setup`; the result folder of the chosen entry. The first entry
        is the current design (the solution the model window shows)."""
        from ..solver.parametric import solution_variations
        doc = self.doc
        if not doc.project.path:
            self.var.clear()
            self.var.setEnabled(False)
            return None
        shown = result_dir(doc, setup)
        try:
            others = solution_variations(doc.project, doc.design, setup)
        except Exception:  # noqa: BLE001  (a run is writing its table right now)
            others = []
        nominal = results_dir(doc.project.path, doc.design.name, setup)
        first = "Nominal" if shown == nominal else \
            "Current design: " + next((lbl for lbl, f in others if f == shown), str(shown))
        old = self.var.currentData() if keep and self.var.currentIndex() > 0 else None
        self.var.blockSignals(True)
        self.var.clear()
        self.var.addItem(first, None)
        self.var.setItemData(0, first, Qt.ToolTipRole)
        for lbl, f in others:
            self.var.addItem(lbl, str(f))
            self.var.setItemData(self.var.count() - 1, lbl, Qt.ToolTipRole)
        i = self.var.findData(old) if old else 0
        if not self._chosen and not (shown / "convergence.json").exists() and others:
            # nothing solved for the current design (an optimization is running, say): show the evaluation
            # being solved, else the best one, else the first variation
            solving = [k for k, (lbl, _) in enumerate(others) if lbl.endswith("(solving)")]
            best = [k for k, (lbl, _) in enumerate(others) if "(best)" in lbl]
            i = 1 + (solving[-1] if solving else best[0] if best else 0)
        self.var.setCurrentIndex(max(0, i))
        self.var.setEnabled(self.var.count() > 1)
        self.var.blockSignals(False)
        data = self.var.currentData()
        return Path(data) if data else shown

    def _load(self, setup: str, keep_variation: bool = False) -> None:
        folder = self._variations(setup, keep_variation)
        self.st = ResultStore(folder) if folder is not None else None
        self._sig = self._signature(setup)
        cur = self.tabs.currentIndex()
        # a reload (new pass, new evaluation) rebuilds the tabs: they keep what the user chose in them
        # (Solution, Frequency / Pass, Matrix, Format, View, ...)
        chosen = self._choices() if keep_variation else {}
        old = [self.tabs.widget(i) for i in range(self.tabs.count())]
        self.tabs.clear()
        for wdg in old:
            wdg.deleteLater()
        self.tabs.addTab(self._profile(), "Profile")
        planar = schema.is_planar(self.doc.design)
        if not planar:                                  # one mesh, no adaptive passes
            self.tabs.addTab(self._convergence(), "Convergence")
        static = self.st.read_json("static.json") if self.st else None
        if static and static.get("kind") == "DC Conduction":
            self.tabs.addTab(self._dc(static), "Resistance")
        elif static and static.get("kind") == "Magnetostatic":
            self.tabs.addTab(self._inductance(static), "Inductance")
        elif static:
            self.tabs.addTab(self._static(static), "Capacitance")
        elif not schema.is_static(self.doc.design):
            self.tabs.addTab(self._matrix(), "Matrix Data")
        self.tabs.addTab(self._planar_mesh() if planar else self._mesh(), "Mesh Statistics")
        eig = self.st.read_json("eigenmodes.json") if self.st else None
        if eig:
            self.tabs.addTab(self._eigen(eig), "Eigenmode Data")
        # a long line (solver error, many ports or adaptive frequencies, sweep points) must not set the
        # window's minimum width: labels wrap, combo boxes elide
        for lbl in self.tabs.findChildren(QLabel):
            lbl.setWordWrap(True)
            lbl.setMinimumWidth(80)          # also for one long word (a path): clipped, full text selectable
            lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        for cb in self.tabs.findChildren(QComboBox):
            cb.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(min(28, max(6, max((len(cb.itemText(i)) for i in range(cb.count())),
                                                           default=6))))
        self._restore_choices(chosen)
        # an eigenmode solution opens on its eigenfrequencies
        self.tabs.setCurrentIndex(self.tabs.count() - 1 if eig and cur < 0 else max(0, cur))

    def _choices(self) -> dict[str, list[str]]:
        """The entries chosen in the drop-down lists of every tab, by tab title, in the order of the lists."""
        out = {}
        for i in range(self.tabs.count()):
            out[self.tabs.tabText(i)] = [cb.currentText() for cb in self.tabs.widget(i).findChildren(QComboBox)]
        return out

    def _restore_choices(self, chosen: dict[str, list[str]]) -> None:
        """Choose the entries of _choices() again, list by list in order (a list can fill the next one, as
        Solution fills Frequency / Pass); an entry the new solution does not have keeps the default."""
        for i in range(self.tabs.count()):
            texts = chosen.get(self.tabs.tabText(i))
            if not texts:
                continue
            for cb, text in zip(self.tabs.widget(i).findChildren(QComboBox), texts):
                k = cb.findText(text)
                if k >= 0 and k != cb.currentIndex():
                    cb.setCurrentIndex(k)

    def _table(self, headers, rows) -> QTableWidget:
        t = QTableWidget(len(rows), len(headers))
        t.setHorizontalHeaderLabels(headers)
        from .columns import FitColumns
        t._columns = FitColumns(t, stretch_last=True)      # fitted to the values, the user can drag them
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                t.setItem(r, c, QTableWidgetItem(str(v)))
        return t

    def _profile(self) -> QWidget:
        prof = self.st.read_json("profile.json", []) if self.st else []
        from ..solver.results import run_status
        status = run_status(self.st.folder) if self.st else {}
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel(f"Status: {status.get('state', 'no solution')}"
                             + (f"   Error: {status['error']}" if status.get("error") else "")))
        lay.addWidget(self._table(["Task", "Real Time", "Elapsed Total", "Memory (peak)"],
                                  [[p["task"], f"{p['elapsed']:.2f} s", f"{p['total']:.2f} s",
                                    f"{p['memory']:.0f} MB" if p.get("memory") else ""] for p in prof]))
        ao = self.st.read_json("auto_open.json") if self.st else None
        if ao:
            f, unit = (1e3, "mm") if ao["lambda_low"] > C0 / OPTICAL_HZ else (1e9, "nm")
            lay.addWidget(QLabel(f"Auto Open: {ao['kind']}, padding {ao['padding'] * f:.4g} {unit} "
                                 f"(lambda at lowest frequency {ao['lambda_low'] * f:.4g} {unit})"))
        return w

    # ---- convergence ---------------------------------------------------------------------------
    CONV_QTY = {"Max Mag. Delta S": "delta_s", "Number of Tetrahedra": "tets", "% Delta Tets": "delta_tets",
                "Max Delta |S|": "delta_mag", "Max Delta Phase (deg)": "delta_phase", "Solve Time (s)": "time"}

    def _convergence(self) -> QWidget:
        conv = self.st.read_json("convergence.json", {}) if self.st else {}
        passes = conv.get("passes", []) or []
        w = QWidget()
        lay = QVBoxLayout(w)
        state = "Converged" if conv.get("converged") else ("Not converged" if passes else "No data")
        if passes and not conv.get("converged") and conv.get("stop_reason") in STOP_REASONS:
            state += f" (stopped: {STOP_REASONS[conv['stop_reason']]})"
            g = conv.get("memory_guard") or {}
            if conv["stop_reason"] == "memory_guard" and g.get("need_gb") is not None:
                state += f", next pass about {g['need_gb']:.1f} GB of {g.get('available_gb', 0):.1f} GB available"
        fa = conv.get("frequencies") or []
        pw = bool(conv.get("plane_wave") or conv.get("quantity") == "Delta Energy")
        dq = "Delta Energy" if pw else "Delta S"
        qmap = dict(self.CONV_QTY)
        if pw:  # incident wave: no S-parameters, the pass criterion is Delta Energy
            qmap = {"Delta Energy": "delta_s", "Number of Tetrahedra": "tets", "% Delta Tets": "delta_tets",
                    "Solve Time (s)": "time"}
        pb = any("power_balance" in p for p in passes)     # Use power balance convergence
        if pb:
            qmap.update({"Power Balance": "power_balance", "Delta Efficiency": "delta_eff"})
        lay.addWidget(QLabel(f"Solved Passes: {len(passes)}    {state}    Target Max {dq}: "
                             f"{conv.get('max_delta_s', '')}    Adaptive frequency: "
                             + ", ".join(freq_text(f) for f in fa)))
        row = QHBoxLayout()
        view = QComboBox()
        view.addItems(["Table", "Plot"])
        qty = QComboBox()
        qty.addItems(list(qmap))
        row.addWidget(QLabel("View:"))
        row.addWidget(view)
        row.addWidget(QLabel("Plot quantity:"))
        row.addWidget(qty)
        row.addStretch(1)
        lay.addLayout(row)
        rows = []
        for p in passes:
            r = [p["pass"], p["tets"], f"{p['delta_tets']:.1f}" if "delta_tets" in p else "N/A",
                 f"{p['delta_s']:.5f}" if "delta_s" in p else "N/A"]
            if not pw:
                r += [f"{p['delta_mag']:.5f}" if "delta_mag" in p else "N/A",
                      f"{p['delta_phase']:.3f}" if "delta_phase" in p else "N/A"]
            if pb:
                r += [f"{p['power_balance']:.5f}" if "power_balance" in p else "N/A",
                      f"{p['delta_eff']:.4f}" if "delta_eff" in p else "N/A"]
            rows.append(r + ["Yes" if p.get("passed") else ("No" if "passed" in p else "N/A"),
                             f"{p.get('time', 0):.1f} s"])
        cols = ["Pass Number", "# Tetrahedra", "% Delta Tets", "Delta Energy" if pw else "Max Mag. Delta S"]
        if not pw:
            cols += ["Max Delta |S|", "Max Delta Phase (deg)"]
        if pb:
            cols += ["Power Balance", "Delta Efficiency"]
        table = self._table(cols + ["Converged", "Solve Time"], rows)
        lay.addWidget(table)
        fig = Figure(figsize=(6, 3), tight_layout=True)
        canvas = FigureCanvasQTAgg(fig)
        lay.addWidget(canvas)
        canvas.hide()

        def draw():
            fig.clear()
            ax = fig.add_subplot(111)
            key = qmap[qty.currentText()]
            pts = [(p["pass"], p[key]) for p in passes if key in p]
            if pts:
                x, y = zip(*pts)
                if key == "delta_s":
                    ax.semilogy(x, y, "o-")
                    ax.axhline(conv.get("max_delta_s", 0.02), color="r", ls="--", label="Target")
                    ax.legend(fontsize=8)
                else:
                    ax.plot(x, y, "o-")
                    tgt = {"power_balance": "max_power_balance", "delta_eff": "max_delta_eff"}.get(key)
                    if tgt in conv:
                        ax.axhline(conv[tgt], color="r", ls="--", label="Target")
                        ax.legend(fontsize=8)
            from matplotlib.ticker import MaxNLocator
            ax.xaxis.set_major_locator(MaxNLocator(integer=True))
            ax.set_xlabel("Pass")
            ax.set_ylabel(qty.currentText())
            ax.grid(True, alpha=0.3)
            canvas.draw_idle()

        def switch():
            plot = view.currentText() == "Plot"
            table.setVisible(not plot)
            canvas.setVisible(plot)
            if plot:
                draw()
        view.currentTextChanged.connect(switch)
        qty.currentTextChanged.connect(lambda *_: draw())
        return w

    # ---- matrix data ---------------------------------------------------------------------------
    def _matrix(self) -> QWidget:
        from .reports import adaptive_pass_data, network
        w = QWidget()
        lay = QVBoxLayout(w)
        if not self.st:
            return w
        top = QFormLayout()
        sol = QComboBox()
        sols = self.st.solutions()
        sol.addItems(sols)
        conv = self.st.read_json("convergence.json", {}) or {}
        npass = len([p for p in conv.get("passes", []) if p.get("S")])
        if npass:
            sol.addItem("Adaptive Passes")
        fsel = QComboBox()
        kind = QComboBox()
        kind.addItems(["S", "Y", "Z"])
        fmt = QComboBox()
        fmt.addItems(["Mag/Phase", "dB/Phase", "Real/Imag"])
        top.addRow("Solution", sol)
        top.addRow("Frequency / Pass", fsel)
        top.addRow("Matrix", kind)
        top.addRow("Format", fmt)
        lay.addLayout(top)
        table = QTableWidget()
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        lay.addWidget(table)
        btns = QHBoxLayout()
        exp_ts = QPushButton("Export Touchstone...")
        exp_csv = QPushButton("Export Matrix Data (CSV)...")
        btns.addStretch(1)
        btns.addWidget(exp_ts)
        btns.addWidget(exp_csv)
        lay.addLayout(btns)

        def data():
            if sol.currentText() == "Adaptive Passes":
                return adaptive_pass_data(self.st, "AdaptivePasses")
            return self.st.sparams(sol.currentText())

        def port_kind() -> str | None:
            """'gamma' or 'zo' when the Matrix list shows the port modes, else None (S, Y, Z)."""
            return {"Gamma": "gamma", "Zo": "zo", "Neff": "neff", "Ng": "ng"}.get(kind.currentText())

        def optical(d) -> bool:
            """Light: effective and group index of the modes are listed, and the wavelength next to the frequency."""
            if d is None or not len(d["freq"]):
                return False
            f = d.get("adaptive_freq", 0) if d.get("xaxis") == "Pass" else np.max(d["freq"])
            return f >= OPTICAL_HZ

        def freq_header(d) -> str:
            return "Pass" if d.get("xaxis") == "Pass" else "Freq [THz] (wavelength)" if optical(d) else "Freq [GHz]"

        def freq_cell(d, f) -> str:
            if d.get("xaxis") == "Pass":
                return str(int(f))
            return f"{f / 1e12:.6g} ({C0 / f * 1e9:.6g} nm)" if optical(d) else f"{f / 1e9:.6g}"

        def load_kinds(d):
            # Gamma and Zo of the port modes: listed when the solution has them (wave ports; a ports only
            # solution has nothing else)
            old = kind.currentText()
            want = ["S", "Y", "Z"] if d is None or not d.get("ports_only") else []
            want += [k for k, key in (("Gamma", "gamma"), ("Zo", "zo")) if d is not None and key in d]
            if optical(d) and "gamma" in d:
                want += ["Neff"] + (["Ng"] if len(d["freq"]) > 1 and d.get("xaxis") != "Pass" else [])
            if [kind.itemText(i) for i in range(kind.count())] != want:
                kind.blockSignals(True)
                kind.clear()
                kind.addItems(want or ["S"])
                kind.setCurrentText(old if old in want else (want or ["S"])[0])
                kind.blockSignals(False)

        def load_freqs():
            d = data()
            load_kinds(d)
            fsel.blockSignals(True)
            fsel.clear()
            if d is not None:
                passes = d.get("xaxis") == "Pass"
                fsel.addItem("All Passes" if passes else "All Frequencies")
                if passes:
                    fsel.addItems([f"Pass {int(x)}" for x in d["freq"]])
                else:
                    fsel.addItems([freq_text(f) for f in d["freq"]])
                # a sweep opens as a table over frequency, a single point / passes as the matrix
                fsel.setCurrentIndex(0 if len(d["freq"]) > 1 else 1)
            fsel.blockSignals(False)
            exp_ts.setEnabled(d is not None and d.get("xaxis") != "Pass")
            fill()

        def fmt_val(v):
            if fmt.currentText() == "Mag/Phase":
                return f"{abs(v):.5f}, {np.degrees(np.angle(v)):.2f}°"
            if fmt.currentText() == "dB/Phase":
                return f"{20 * np.log10(max(abs(v), 1e-300)):.3f} dB, {np.degrees(np.angle(v)):.2f}°"
            return f"{v.real:.5g} {'+' if v.imag >= 0 else '-'} j{abs(v.imag):.5g}"

        def fill():
            d = data()
            if d is None or fsel.currentIndex() < 0:
                table.setRowCount(0)
                return
            if port_kind():
                fill_ports(d)
                return
            cat = {"S": "S Parameter", "Y": "Y Parameter", "Z": "Z Parameter"}[kind.currentText()]
            MM = network(d, cat)
            if fsel.currentIndex() == 0:
                # all frequencies: one row per frequency, columns S11 S21 S12 S22 ... (column-major)
                n = MM.shape[1]
                k = kind.currentText()
                pairs = [(i, j) for j in range(n) for i in range(n)]
                passes = d.get("xaxis") == "Pass"
                table.setRowCount(len(d["freq"]))
                table.setColumnCount(1 + len(pairs))
                table.setHorizontalHeaderLabels([freq_header(d)]
                                                + [f"{k}{i + 1}{j + 1}" if n < 10 else f"{k}({i + 1},{j + 1})"
                                                   for i, j in pairs])
                table.setVerticalHeaderLabels([str(r + 1) for r in range(len(d["freq"]))])
                for r, f in enumerate(d["freq"]):
                    table.setItem(r, 0, QTableWidgetItem(freq_cell(d, f)))
                    for c, (i, j) in enumerate(pairs):
                        table.setItem(r, c + 1, QTableWidgetItem(fmt_val(MM[r, i, j])))
                table.resizeColumnsToContents()
                return
            M = MM[fsel.currentIndex() - 1]
            n = M.shape[0]
            table.setRowCount(n)
            table.setColumnCount(n)
            # one name per row of S, the same as in the list of ports below and the Gamma/Zo columns: the port
            # (a port with several modes a name per mode, a terminal solution the terminals), #784
            hdr = [nm for nm, _ in s_labels(self.st)]
            if len(hdr) != n:
                hdr = [str(i + 1) for i in range(n)]
            table.setHorizontalHeaderLabels(hdr)
            table.setVerticalHeaderLabels(hdr)
            for i in range(n):
                for j in range(n):
                    table.setItem(i, j, QTableWidgetItem(fmt_val(M[i, j])))
            table.resizeColumnsToContents()

        def port_columns(d, key):
            """Gamma or Zo of the solution d (frequencies x port modes / terminals) and the column names."""
            A = effective_index(d) if key == "neff" else group_index(d).astype(complex) if key == "ng" else \
                np.atleast_2d(np.asarray(d[key], complex))
            names = [n for n, _ in s_labels(self.st)]
            if len(names) != A.shape[1]:
                names = [str(i + 1) for i in range(A.shape[1])]
            return A, names

        def port_val(v, key):
            if key == "ng":
                return f"{v.real:.6g}"
            if key == "neff":           # beta / k0; the second number is the loss, k of n - jk
                return f"{v.real:.6g}" if abs(v.imag) < 1e-9 * abs(v.real) else f"{v.real:.6g} - j{-v.imag:.4g}"
            if fmt.currentText() == "Real/Imag":
                return f"{v.real:.5g} {'+' if v.imag >= 0 else '-'} j{abs(v.imag):.5g}"
            return f"{abs(v):.5g}, {np.degrees(np.angle(v)):.2f}°"     # dB of an impedance means nothing

        def fill_ports(d):
            # one row per frequency (or pass), one column per port mode (terminal): Zo in ohm, Gamma =
            # alpha + j beta in 1/m
            key = port_kind()
            A, names = port_columns(d, key)
            passes = d.get("xaxis") == "Pass"
            rows = range(len(d["freq"])) if fsel.currentIndex() == 0 else [fsel.currentIndex() - 1]
            unit = {"gamma": " [1/m]", "zo": " [ohm]"}.get(key, "")
            table.setRowCount(len(rows))
            table.setColumnCount(1 + len(names))
            table.setHorizontalHeaderLabels([freq_header(d)]
                                            + [f"{kind.currentText()} {n}{unit}" for n in names])
            table.setVerticalHeaderLabels([str(r + 1) for r in range(len(rows))])
            for r, k in enumerate(rows):
                f = d["freq"][k]
                table.setItem(r, 0, QTableWidgetItem(freq_cell(d, f)))
                for c in range(len(names)):
                    v = A[min(k, len(A) - 1), c]
                    table.setItem(r, c + 1, QTableWidgetItem("N/A" if np.isnan(v) else port_val(v, key)))
            table.resizeColumnsToContents()

        def export_ts():
            from PySide6.QtWidgets import QFileDialog
            d = data()
            if d is None:
                return
            n = d["S"].shape[1]
            from . import file_folders
            settings = getattr(self.parent(), "settings", None)
            start = file_folders.in_dir(file_folders.touchstone_dir(self.doc.project.path, settings),
                                        f"{self.doc.design.name}_{sol.currentText()}.s{n}p")
            path, _ = QFileDialog.getSaveFileName(self, "Export Touchstone", start, f"Touchstone (*.s{n}p)")
            if path:
                file_folders.remember_touchstone(path, settings)
                self.st.write_touchstone(sol.currentText(), d["freq"], d["S"], d["z0"], path,
                                         power=d.get("power_waves"))
                from ..solver.results import touchstone_note
                note = touchstone_note(d["z0"], n, d.get("power_waves"))
                if note:
                    from PySide6.QtWidgets import QMessageBox
                    QMessageBox.information(self, "Export Touchstone", note)

        def export_csv():
            from PySide6.QtWidgets import QFileDialog
            d = data()
            if d is None:
                return
            path, _ = QFileDialog.getSaveFileName(self, "Export Matrix Data", f"{self.doc.design.name}_matrix.csv",
                                                  "CSV (*.csv)")
            if not path:
                return
            from ..export.table import write_csv
            xh = "Pass" if d.get("xaxis") == "Pass" else "Freq [Hz]"
            if port_kind():
                A, names = port_columns(d, port_kind())
                A = np.resize(A, (len(d["freq"]), A.shape[1]))
                write_csv(path, [xh] + [f"{part}({kind.currentText()}({n}))" for n in names for part in ("re", "im")],
                          np.column_stack([d["freq"]] + [c for i in range(A.shape[1])
                                                         for c in (A[:, i].real, A[:, i].imag)]))
                return
            cat = {"S": "S Parameter", "Y": "Y Parameter", "Z": "Z Parameter"}[kind.currentText()]
            M = network(d, cat)
            n = M.shape[1]
            k = kind.currentText()
            hdr = [xh] + [f"{part}({k}({i + 1},{j + 1}))" for j in range(n) for i in range(n)
                          for part in ("re", "im")]
            cols = [d["freq"]]
            for j in range(n):
                for i in range(n):
                    cols += [M[:, i, j].real, M[:, i, j].imag]
            write_csv(path, hdr, np.column_stack(cols))

        sol.currentTextChanged.connect(load_freqs)
        fsel.currentIndexChanged.connect(fill)
        kind.currentTextChanged.connect(fill)
        fmt.currentTextChanged.connect(fill)
        exp_ts.clicked.connect(export_ts)
        exp_csv.clicked.connect(export_csv)
        from ..solver.results import effective_index, group_index, s_labels
        load_freqs()
        # one entry per row of S: a port with several modes (Floquet TE00 / TM00) has a row per mode, a terminal
        # solution a row per terminal
        rows = s_labels(self.st)
        if rows:
            term = rows[0][1] == "Terminal"
            lay.addWidget(QLabel(("Terminals: " if term else "Ports: ") + ", ".join(
                f"{i + 1}: {n}" if term else f"{i + 1}: {n} ({k})" for i, (n, k) in enumerate(rows))))
        return w

    # ---- mesh statistics -----------------------------------------------------------------------
    def _planar_mesh(self) -> QWidget:
        """Planar MoM solution: the board as the solver read it and the size of its mesh."""
        d = (self.st.read_json("planar.json", {}) if self.st else {}) or {}
        w = QWidget()
        lay = QVBoxLayout(w)
        n = d.get("unknowns")
        where = "on the metal and around the board" if d.get("board") == "As drawn" else "on the metal"
        lay.addWidget(QLabel(f"{n} unknowns {where} ({d.get('mesh_level', 'Fast')} mesh). One mesh for the whole setup, "
                             "no adaptive passes." if n else "No data"))
        lay.addWidget(self._table(["Layer (bottom to top)", "Thickness (mm)", "Permittivity", "Loss tangent"], [
            [", ".join(q.get("names") or [str(k + 1)]), f"{q['h'] * 1e3:.4g}", f"{q['er']:.4g}", f"{q['tand']:.4g}"]
            for k, q in enumerate(d.get("layers") or [])]))
        for note in d.get("notes") or []:
            lay.addWidget(QLabel(note))
        return w

    def _mesh(self) -> QWidget:
        from ..model.expr import LENGTH_UNITS
        ms = self.st.read_json("mesh_stats.json", {}) if self.st else {}
        units = self.doc.design.units
        s = LENGTH_UNITS.get(units, 1e-3)
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel(f"Total: {ms.get('tets', 'N/A')} tetrahedra, {ms.get('nodes', 'N/A')} nodes. "
                             f"Lengths in {units}, volumes in {units}^3."))
        rows = []
        for o in ms.get("objects", []):
            if "min_edge" in o:
                rows.append([o["object"], o["tets"], f"{o['min_edge'] / s:.4g}", f"{o['max_edge'] / s:.4g}",
                             f"{o['rms_edge'] / s:.4g}", f"{o['min_vol'] / s ** 3:.4g}", f"{o['max_vol'] / s ** 3:.4g}",
                             f"{o['mean_vol'] / s ** 3:.4g}", f"{o['std_vol'] / s ** 3:.4g}"])
            else:
                rows.append([o["object"], o.get("tets", "")] + [""] * 7)
        lay.addWidget(self._table(["Name", "Num Tets", "Min edge length", "Max edge length", "RMS edge length",
                                   "Min tet vol", "Max tet vol", "Mean tet vol", "Std Devn (vol)"], rows))
        return w

    def _static(self, data: dict) -> QWidget:
        """Electrostatic solution: the capacitance matrix of the Voltage excitations (induction coefficients: C_ij < 0 off
        the diagonal), their charges, the potentials of the conductors and the stored energy."""
        w = QWidget()
        lay = QVBoxLayout(w)
        names = data.get("terminals") or []
        unit = QComboBox()
        unit.addItems(["pF", "fF", "nF", "F"])
        row = QHBoxLayout()
        row.addWidget(QLabel("Capacitance unit:"))
        row.addWidget(unit)
        row.addStretch(1)
        lay.addLayout(row)
        holder = QVBoxLayout()
        lay.addLayout(holder)
        energy = data.get("energy", 0.0)

        def fill():
            while holder.count():
                it = holder.takeAt(0)
                if it.widget() is not None:
                    it.widget().deleteLater()
            f = {"pF": 1e12, "fF": 1e15, "nF": 1e9, "F": 1.0}[unit.currentText()]
            C = data.get("capacitance")
            if C:
                holder.addWidget(QLabel(f"Capacitance matrix ({unit.currentText()}): row i is the "
                                        "charge on each terminal over its voltage with 1 V on terminal i and 0 V on "
                                        "the others and on Ground"))
                holder.addWidget(self._table([""] + names, [[n] + [f"{f * x:.6g}" for x in r]
                                                            for n, r in zip(names, C)]))
                Q = data.get("charges") or []
                holder.addWidget(QLabel("Terminals with the excitations as set"))
                holder.addWidget(self._table(["Terminal", "Voltage (V)", "Charge (C)"],
                                             [[n, f"{v:.6g}", f"{q:.6g}"] for n, v, q in
                                              zip(names, data.get("voltages") or [], Q)]))
            else:
                holder.addWidget(QLabel("No capacitance matrix (no Voltage excitation, or Capacitance matrix "
                                        "switched off in the setup)"))
            pots = data.get("conductor_potentials") or {}
            if pots:
                holder.addWidget(QLabel("Conductors (mean potential of the solution as set)"))
                holder.addWidget(self._table(["Conductor", "Potential (V)"], [[k, f"{v:.6g}"] for k, v in pots.items()]))
            holder.addWidget(QLabel(f"Stored energy: {energy:.6g} J"))
        unit.currentTextChanged.connect(lambda _t: fill())
        fill()
        return w

    def _dc(self, data: dict) -> QWidget:
        """DC conduction solution: the conductance and resistance matrices of the Voltage excitations, their
        currents, the potentials of the electrodes and the dissipated power."""
        w = QWidget()
        lay = QVBoxLayout(w)
        names = data.get("terminals") or []
        G = data.get("conductance")
        if G:
            lay.addWidget(QLabel("Conductance matrix (S): row i is the current into each terminal with 1 V on "
                                 "terminal i and 0 V on the others and on Ground"))
            lay.addWidget(self._table([""] + names, [[n] + [f"{x:.6g}" for x in r] for n, r in zip(names, G)]))
            R = data.get("resistance")
            if R:
                rn = data.get("resistance_terminals") or []
                ref = data.get("resistance_reference", "Ground")
                lay.addWidget(QLabel(f"Resistance matrix (Ohm), referred to {ref}: the inverse of the conductance "
                                     "matrix (row i: the voltages with 1 A into terminal i, the others open)"))
                lay.addWidget(self._table([""] + rn, [[n] + [f"{x:.6g}" for x in r] for n, r in zip(rn, R)]))
            lay.addWidget(QLabel("Terminals with the excitations as set"))
            lay.addWidget(self._table(["Terminal", "Voltage (V)", "Current (A)"],
                                      [[n, f"{v:.6g}", f"{i:.6g}"] for n, v, i in
                                       zip(names, data.get("voltages") or [], data.get("currents") or [])]))
        else:
            lay.addWidget(QLabel("No conductance matrix (no Voltage excitation, or the matrix switched off in the "
                                 "setup)"))
        pots = data.get("conductor_potentials") or {}
        if pots:
            lay.addWidget(QLabel("Electrodes (mean potential of the solution as set)"))
            lay.addWidget(self._table(["Electrode", "Potential (V)"], [[k, f"{v:.6g}"] for k, v in pots.items()]))
        src = data.get("source_potentials") or {}
        if src:
            cur = data.get("currents_assigned") or {}
            lay.addWidget(QLabel("Current excitations (mean potential where the current enters)"))
            lay.addWidget(self._table(["Excitation", "Current (A)", "Potential (V)"],
                                      [[k, f"{cur.get(k, 0.0):.6g}", f"{v:.6g}"] for k, v in src.items()]))
        lay.addWidget(QLabel(f"Dissipated power: {data.get('power', 0.0):.6g} W"))
        lay.addStretch(1)
        return w

    def _inductance(self, data: dict) -> QWidget:
        """Magnetostatic solution: the inductance matrix and the coupling coefficients of the coils, their flux
        linkages and DC resistances, the magnetic energy."""
        w = QWidget()
        lay = QVBoxLayout(w)
        names = data.get("coils") or []
        unit = QComboBox()
        unit.addItems(["nH", "uH", "mH", "H"])
        unit.setCurrentText("uH")
        row = QHBoxLayout()
        row.addWidget(QLabel("Inductance unit:"))
        row.addWidget(unit)
        row.addStretch(1)
        lay.addLayout(row)
        holder = QVBoxLayout()
        lay.addLayout(holder)

        def fill():
            while holder.count():
                it = holder.takeAt(0)
                if it.widget() is not None:
                    it.widget().deleteLater()
            f = {"nH": 1e9, "uH": 1e6, "mH": 1e3, "H": 1.0}[unit.currentText()]
            L = np.asarray(data.get("inductance") or [], float)
            if names and L.size:
                holder.addWidget(QLabel(f"Inductance matrix ({unit.currentText()}): row i is the flux linkage of "
                                        "each coil with 1 A per turn in coil i and no current in the others"))
                holder.addWidget(self._table([""] + names, [[n] + [f"{f * x:.6g}" for x in r]
                                                            for n, r in zip(names, L)]))
                if len(names) > 1:
                    d = np.sqrt(np.abs(np.outer(np.diag(L), np.diag(L)))) + 1e-300
                    holder.addWidget(QLabel("Coupling coefficients k = L(i,j) / sqrt(L(i,i) L(j,j))"))
                    holder.addWidget(self._table([""] + names, [[n] + [f"{x:.4g}" for x in r]
                                                                for n, r in zip(names, L / d)]))
                rdc = data.get("resistance_dc") or [None] * len(names)
                holder.addWidget(QLabel("Coils with the excitations as set"))
                holder.addWidget(self._table(
                    ["Coil", "Current per turn (A)", "Turns", "Flux linkage (Wb)", "DC resistance (Ohm)"],
                    [[n, f"{i:.6g}", str(t), f"{p:.6g}", "no conducting material" if r is None else f"{r:.6g}"]
                     for n, i, t, p, r in zip(names, data.get("currents") or [], data.get("turns") or [],
                                              data.get("flux_linkage") or [], rdc)]))
            else:
                holder.addWidget(QLabel("No inductance matrix (no Coil excitation)"))
            mags = data.get("magnets") or []
            if mags:
                holder.addWidget(QLabel("Permanent magnets"))
                holder.addWidget(self._table(["Magnet", "Remanence Br (T)"],
                                             [[m["name"], ", ".join(f"{x:.4g}" for x in m["remanence"])]
                                              for m in mags]))
            holder.addWidget(QLabel(f"Magnetic energy: {data.get('energy', 0.0):.6g} J"))
        unit.currentTextChanged.connect(lambda _t: fill())
        fill()
        return w

    def _eigen(self, eig) -> QWidget:
        return self._table(["Eigenmode", "Frequency (GHz)", "Q"],
                           [[f"Mode {i + 1}", f"{m['freq'] / 1e9:.6g}", "infinite (lossless)" if m["Q"] == float("inf")
                             else f"{m['Q']:.4g}"] for i, m in enumerate(eig)])
