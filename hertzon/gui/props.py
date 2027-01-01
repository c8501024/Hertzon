"""Schema driven property grid (Name | Value | Evaluated Value), used by the docked
Properties window and by every assignment/setup dialog."""
from __future__ import annotations


import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QBrush
from PySide6.QtWidgets import (QWidget, QTableWidget, QTableWidgetItem, QComboBox, QCheckBox,
                               QVBoxLayout, QTabWidget, QLineEdit, QColorDialog, QPushButton, QHBoxLayout,
                               QAbstractItemView)

from . import theme
from ..model.schema import Prop, is_visible
from ..model.expr import Evaluator, fmt_optical


def evaluate_display(prop: Prop, text: str, ev: Evaluator | None) -> tuple[str, bool]:
    """Evaluated value as shown in the third column and whether it is valid."""
    if ev is None or prop.type in ("bool", "choice", "material", "text", "objects", "color"):
        return "", True
    if prop.empty and not str(text).strip():
        return prop.empty, True
    try:
        if prop.type == "length":
            if not str(text).strip():
                return "auto", True
            return f"{ev.length(text) / ev.unit_scale:.6g}{ev.model_unit}", True
        if prop.type in ("point", "vector"):
            pts = ev.point(text)
            return ", ".join(f"{p / ev.unit_scale:.6g}" for p in pts) + ev.model_unit, True
        if prop.type == "points":
            if not str(text).strip():
                return "", True
            pts = ev.points(text)
            return f"{len(pts)} points", True
        if prop.type == "freq":
            return fmt_optical(ev.freq(text)), True
        if prop.type == "angle":
            import math
            return f"{math.degrees(ev.angle(text)):.6g}deg", True
        if prop.type in ("int",):
            return str(ev.integer(text)), True
        if prop.type in ("expr", "float"):
            try:
                return f"{ev.value(text):.6g}", True
            except Exception:  # noqa: BLE001
                if prop.type != "expr":
                    raise
                z = ev.complex_value(text)      # a complex design variable (for reference impedances)
                if not isinstance(z, complex):
                    raise
                return f"{z.real:.6g}{z.imag:+.6g}j", True
        if prop.type == "impedance":
            z = ev.complex_value(text)
            if not z.real > 0:
                return "the real part must be positive", False
            return (f"{z.real:.6g}{z.imag:+.6g}j" if isinstance(z, complex) else f"{z:.6g}"), True
    except Exception as e:  # noqa: BLE001
        return str(e), False
    return "", True


# typing an unknown name into a value field offers to create that variable.
# Set by the main window: callable(name, value) that stores a new design variable.
ADD_VARIABLE_HOOK = None
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _unknown_names(text: str, ev: Evaluator) -> list[str]:
    from ..model.expr import ExprError
    out = []
    for _ in range(10):
        try:
            for part in str(text).split(";"):
                for c in part.split(","):
                    if c.strip():
                        ev.value(c)
            return out
        except ExprError as e:
            m = re.search(r"Unknown variable '([^']+)'", str(e))
            if not m or m.group(1) in out:
                return out
            out.append(m.group(1))
            ev.variables[m.group(1)] = "0"      # probe further names; removed by the caller
            ev._cache.clear()
        except Exception:  # noqa: BLE001
            return out
    return out


def _old_component(old: str, new: str, name: str) -> str:
    """Previous value that the new name replaces: the whole field, or the same component of a point."""
    o_parts, n_parts = str(old or "").split(","), str(new).split(",")
    if len(n_parts) > 1 and len(o_parts) == len(n_parts):
        for o, n in zip(o_parts, n_parts):
            if name in _IDENT.findall(n):
                return o.strip()
    return str(old or "").strip()


# prop name -> callable giving the current choices (e.g. coordinate system names)
def _solvers() -> list[str]:
    from ..solver import solver_choice      # the matrix solvers this platform can run (no PARDISO on a Mac)
    return solver_choice.offered()


DYNAMIC_CHOICES: dict = {"Solver": _solvers}


def _swatch(colour: str) -> str:
    """Style of a button that shows a colour; on the dark theme its text is dark on a light colour."""
    text = " color:#000000;" if theme.dark and QColor(colour).lightness() > 140 else ""
    return f"background:{colour};{text}"


class _PropTable(QTableWidget):
    """The table of the Properties panel. Qt scrolls to the current cell, and a cell wider than the view (a long
    value, a dragged-wide Value column) is "made visible" by making its column the first one, so Up / Down in the
    Value column pushed the Name column out of view (#686). A cell whose column is at least partly in view is
    only scrolled to vertically; a cell whose column is out of view (Tab to Evaluated Value) as before."""

    def scrollTo(self, index, hint=QAbstractItemView.EnsureVisible) -> None:  # noqa: N802 - Qt override
        if not index.isValid() or hint != QAbstractItemView.EnsureVisible:
            super().scrollTo(index, hint)
            return
        x = self.columnViewportPosition(index.column())
        w = self.columnWidth(index.column())
        bar = self.horizontalScrollBar()
        keep = x < self.viewport().width() and x + w > 0
        h = bar.value()
        super().scrollTo(index, hint)
        if keep:
            bar.setValue(h)


class PropertyGrid(QWidget):
    """Edits a ``dict[str, str]`` according to a list of :class:`Prop`."""

    changed = Signal(str, str)        # name, new value
    renamed = Signal(str, str)        # old name, new name (renamable grids: the name cells can be edited)

    def __init__(self, parent=None, show_evaluated: bool = True):
        super().__init__(parent)
        self.table = _PropTable(0, 3 if show_evaluated else 2, self)
        self.table.setHorizontalHeaderLabels(["Name", "Value", "Evaluated Value"][: self.table.columnCount()])
        self.table.verticalHeader().setVisible(False)
        # every column edge can be dragged (#545); Name and Value fit their content (Value at least 120 px to
        # type in), the last column takes the rest of the width
        from .columns import FitColumns
        self._columns = FitColumns(self.table, stretch_last=True, min_width={1: 120})
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.AllEditTriggers)
        self.table.itemChanged.connect(self._item_changed)
        # value fields complete the names of the variables as you type (#727)
        from .word_complete import CompletingDelegate
        self._delegate = CompletingDelegate(self._words, self.table)
        self.table.setItemDelegateForColumn(1, self._delegate)
        self.table.cellDoubleClicked.connect(self._double_clicked)
        self.table.horizontalHeader().sectionClicked.connect(self._sort_by)
        self.renamable = False            # the names are those of variables: they can be renamed in place
        self.sortable = False             # a click on a column header sorts the rows (again: the other way)
        self.sort: tuple[int, bool] | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.table)
        self.props: list[Prop] = []
        self.values: dict[str, str] = {}
        self.ev: Evaluator | None = None
        self.materials: list[str] = []
        self.objects: list[str] = []
        self.readonly: set[str] = set()
        self._loading = False

    def set(self, props: list[Prop], values: dict[str, str], ev: Evaluator | None = None,
            materials: list[str] | None = None, objects: list[str] | None = None, readonly=()) -> None:
        self.props = list(props)
        self.values = values
        self.ev = ev
        self.materials = materials or []
        self.objects = objects or []
        self.readonly = set(readonly)
        self.rebuild()

    def rebuild(self) -> None:
        self._loading = True
        t = self.table
        # Retire the old editors safely: a combo box may still be closing its popup or emitting the signal that
        # triggered this rebuild. Deleting it right away (clearContents) crashed Qt on Windows with an access
        # violation (Auto Open dialog). Detach, hide and let Qt delete them once the event is done.
        old = []
        for r in range(t.rowCount()):
            w = t.cellWidget(r, 1)
            if w is not None:
                w.hide()
                w.blockSignals(True)
                w.setParent(None)
                w.deleteLater()
                old.append(w)
        self._retired = old              # keep the Python wrappers alive until deleteLater runs
        t.clearContents()
        visible = [p for p in self.props if is_visible(p, self.values)]
        if self.sortable and self.sort is not None:
            visible.sort(key=self._sort_key(self.sort[0]), reverse=not self.sort[1])
        t.setRowCount(len(visible))
        for r, p in enumerate(visible):
            name = QTableWidgetItem(p.title)
            name.setFlags(Qt.ItemIsEnabled | Qt.ItemIsEditable if self.renamable else Qt.ItemIsEnabled)
            from ..model.help import help_for
            tip = help_for(p, getattr(self, "group", "")) or p.name
            name.setToolTip(f"<b>{p.title}</b><br>{tip}")
            name.setData(Qt.UserRole, p.name)
            t.setItem(r, 0, name)
            val = self.values.get(p.name, p.default)
            ro = p.name in self.readonly
            off = p.enabled_if is not None and str(self.values.get(p.enabled_if[0], "")) != p.enabled_if[1]
            ro = ro or off
            if off:
                name.setForeground(QBrush(QColor(theme.ink("#9a9a9a"))))
            if p.type == "bool":
                cb = QCheckBox()
                cb.setChecked(str(val) == "True" and not off)
                cb.setEnabled(not ro)
                cb.toggled.connect(lambda v, n=p.name: self._set(n, "True" if v else "False", rebuild=True))
                t.setCellWidget(r, 1, _wrap(cb))
            elif p.type in ("choice", "material"):
                combo = QComboBox()
                opts = list(p.choices) if p.type == "choice" else self.materials
                if p.type == "choice" and p.name in DYNAMIC_CHOICES:
                    try:
                        opts = list(DYNAMIC_CHOICES[p.name]())
                    except Exception:  # noqa: BLE001
                        pass
                text = lambda v, s=(p.shown or {}): s.get(v, v)  # noqa: E731
                combo.addItems([text(v) for v in opts])
                if val not in opts:
                    combo.insertItem(0, val)
                combo.setCurrentText(text(val))
                combo.setEnabled(not ro)
                if hasattr(opts, "pick"):              # material choice: its last entry opens the library
                    combo.insertSeparator(combo.count() - 1)
                    combo.currentTextChanged.connect(
                        lambda v, n=p.name, c=combo, old=val, m=opts: self._set_material(n, v, c, old, m))
                else:
                    stored = {text(v): v for v in opts}
                    combo.currentTextChanged.connect(lambda v, n=p.name, s=stored: self._set(n, s.get(v, v), rebuild=True))
                t.setCellWidget(r, 1, combo)
            elif p.type == "color":
                btn = QPushButton(val)
                btn.setStyleSheet(_swatch(val))
                btn.clicked.connect(lambda _=False, n=p.name, b=btn: self._pick_color(n, b))
                t.setCellWidget(r, 1, btn)
            else:
                it = QTableWidgetItem(str(val))
                if ro:
                    it.setFlags(Qt.ItemIsEnabled)
                it.setData(Qt.UserRole, p.name)
                t.setItem(r, 1, it)
            cw = t.cellWidget(r, 1)
            (cw.setToolTip if cw is not None else (t.item(r, 1).setToolTip if t.item(r, 1) else (lambda _x: None)))(
                f"<b>{p.title}</b><br>{tip}")
            if t.columnCount() > 2:
                txt, ok = evaluate_display(p, val, self.ev)
                ev_it = QTableWidgetItem(txt)
                ev_it.setFlags(Qt.ItemIsEnabled)
                if not ok:
                    ev_it.setForeground(QBrush(QColor(theme.ink("#c0392b"))))
                t.setItem(r, 2, ev_it)
        self._loading = False

    def _set_material(self, name: str, value: str, combo: QComboBox, old: str, materials) -> None:
        if value != materials[-1]:                     # the last entry: "Material Library..."
            self._set(name, value, rebuild=True)
            return
        chosen = materials.pick(old, self.window())
        combo.blockSignals(True)
        if chosen and combo.findText(chosen) < 0:
            combo.insertItem(0, chosen)
        combo.setCurrentText(chosen or old)
        combo.blockSignals(False)
        if chosen and chosen != old:
            self._set(name, chosen, rebuild=True)

    def _pick_color(self, name: str, btn: QPushButton) -> None:
        c = QColorDialog.getColor(QColor(self.values.get(name, "#808080")), self)
        if c.isValid():
            btn.setText(c.name())
            btn.setStyleSheet(_swatch(c.name()))
            self._set(name, c.name())

    _EXPR_TYPES = ("length", "point", "vector", "points", "freq", "angle", "int", "expr", "float", "impedance")

    def _words(self, index) -> list[str]:
        """Names that complete in the value field at index: the variables, for a field that takes an expression."""
        it = self.table.item(index.row(), 1)
        p = next((p for p in self.props if it is not None and p.name == it.data(Qt.UserRole)), None)
        if p is None or self.ev is None or p.type not in self._EXPR_TYPES:
            return []
        return [k for k in self.ev.variables if k != p.name or not self.renamable]

    def _double_clicked(self, row: int, col: int) -> None:
        """A double click on the name or the evaluated value of a row opens the editor of its value (#727)."""
        if col == 1 or (col == 0 and self.renamable):
            return
        it = self.table.item(row, 1)
        if it is not None and it.flags() & Qt.ItemIsEditable:
            self.table.setCurrentItem(it)
            self.table.editItem(it)

    def _sort_key(self, col: int):
        if col == 0:
            return lambda p: p.title.lower()
        if col == 1:
            return lambda p: str(self.values.get(p.name, p.default)).lower()

        def evaluated(p):
            txt, ok = evaluate_display(p, self.values.get(p.name, p.default), self.ev)
            try:
                return (0, float(txt.split()[0]), "") if ok else (2, 0.0, txt)
            except (ValueError, IndexError):
                return (1, 0.0, txt.lower())
        return evaluated

    def _sort_by(self, col: int) -> None:
        if not self.sortable:
            return
        asc = not (self.sort is not None and self.sort[0] == col and self.sort[1])
        self.sort = (col, asc)
        h = self.table.horizontalHeader()
        h.setSortIndicatorShown(True)
        h.setSortIndicator(col, Qt.AscendingOrder if asc else Qt.DescendingOrder)
        self.rebuild()

    def _item_changed(self, item: QTableWidgetItem) -> None:
        if not self._loading and item.column() == 0 and self.renamable:
            old = item.data(Qt.UserRole)
            new = item.text().strip()
            self._loading = True
            item.setText(old)             # the owner renames and shows the grid again
            self._loading = False
            if old and new and new != old:
                self.renamed.emit(old, new)
            return
        if self._loading or item.column() != 1:
            return
        name = item.data(Qt.UserRole)
        if name:
            if not self._offer_variables(name, item):
                return
            self._set(name, item.text(), rebuild=False)
            # refresh evaluated column
            r = item.row()
            p = next(p for p in self.props if p.name == name)
            if self.table.columnCount() > 2:
                txt, ok = evaluate_display(p, item.text(), self.ev)
                self._loading = True
                ev_it = QTableWidgetItem(txt)
                ev_it.setFlags(Qt.ItemIsEnabled)
                if not ok:
                    ev_it.setForeground(QBrush(QColor(theme.ink("#c0392b"))))
                self.table.setItem(r, 2, ev_it)
                self._loading = False

    def refresh_evaluated(self, ev: Evaluator | None = None) -> None:
        """Recompute the Evaluated Value column of every row (with a new evaluator if given), e.g. after a
        design variable changed that other values refer to."""
        if ev is not None:
            self.ev = ev
        if self.table.columnCount() <= 2:
            return
        self._loading = True
        try:
            for r in range(self.table.rowCount()):
                it = self.table.item(r, 1)
                name = it.data(Qt.UserRole) if it is not None else None
                p = next((p for p in self.props if p.name == name), None)
                if p is None:
                    continue
                txt, ok = evaluate_display(p, self.values.get(p.name, ""), self.ev)
                ev_it = QTableWidgetItem(txt)
                ev_it.setFlags(Qt.ItemIsEnabled)
                if not ok:
                    ev_it.setForeground(QBrush(QColor(theme.ink("#c0392b"))))
                self.table.setItem(r, 2, ev_it)
        finally:
            self._loading = False

    def _offer_variables(self, name: str, item: QTableWidgetItem) -> bool:
        """Add Variable: a new name typed into a value field is created as a variable whose value is
        the field's previous value (empty if there was none). Cancel restores the old text."""
        p = next((p for p in self.props if p.name == name), None)
        if (p is None or self.ev is None or ADD_VARIABLE_HOOK is None
                or p.type not in ("length", "point", "vector", "points", "freq", "angle", "int", "expr", "float",
                                       "impedance")):
            return True
        from PySide6.QtWidgets import QInputDialog
        probe = Evaluator(dict(self.ev.variables), self.ev.model_unit)
        old = self.values.get(name, "")
        for var in _unknown_names(item.text(), probe):
            default = _old_component(old, item.text(), var)
            if _IDENT.fullmatch(default or "") and default not in self.ev.variables:
                default = ""
            val, ok = QInputDialog.getText(self, "Add Variable",
                                           f"'{var}' is not defined.\nCreate design variable {var} with value:",
                                           text=default)
            if not ok or not val.strip():
                self._loading = True
                item.setText(old)
                self._loading = False
                return False
            ADD_VARIABLE_HOOK(var, val.strip())
            self.ev.variables[var] = val.strip()
            self.ev._cache.clear()
        return True

    def _set(self, name: str, value: str, rebuild: bool = False) -> None:
        if self.values.get(name) == value:
            return
        self.values[name] = value
        self.changed.emit(name, value)
        if rebuild and any((p.visible_if and p.visible_if[0] == name) or (p.enabled_if and p.enabled_if[0] == name)
                           for p in self.props):
            # deferred: rebuilding now would delete the combo box / check box whose signal is still running,
            # which crashes Qt on Windows (e.g. switching Auto Open in the Solution Type dialog)
            from PySide6.QtCore import QTimer
            import shiboken6
            QTimer.singleShot(0, lambda: shiboken6.isValid(self.table) and self.rebuild())


def _wrap(w: QWidget) -> QWidget:
    box = QWidget()
    lay = QHBoxLayout(box)
    lay.setContentsMargins(4, 0, 0, 0)
    lay.addWidget(w)
    lay.addStretch()
    return box


class TabbedPropertyGrid(QTabWidget):
    """Splits props into tabs by ``Prop.tab`` (General / Options / Advanced ...). A tab none of whose props is
    visible is hidden (e.g. the settings of the optimizers that are not chosen)."""

    changed = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.grids: dict[str, PropertyGrid] = {}

    def set(self, props: list[Prop], values: dict[str, str], ev: Evaluator | None = None, **kw) -> None:
        self.clear()
        self.grids = {}
        tabs: list[str] = []
        for p in props:
            if p.tab not in tabs:
                tabs.append(p.tab)
        for tab in tabs:
            g = PropertyGrid(self)
            g.set([p for p in props if p.tab == tab], values, ev, **kw)
            g.changed.connect(self._on_changed)
            self.grids[tab] = g
            self.addTab(g, tab)
        self.update_tabs()

    def update_tabs(self) -> None:
        """Show only the tabs with at least one visible prop; the current tab stays when it is still shown."""
        for i in range(self.count()):
            g = self.widget(i)
            if not hasattr(g, "props"):
                continue                    # a tab of its own (the Modes tab of a port): always shown
            self.setTabVisible(i, any(is_visible(p, g.values) for p in g.props))
        if self.count() and not self.isTabVisible(self.currentIndex()):
            shown = [i for i in range(self.count()) if self.isTabVisible(i)]
            if shown:
                self.setCurrentIndex(shown[0])

    def _on_changed(self, name: str, value: str) -> None:
        # other tabs may depend on this value (visibility)
        for g in self.grids.values():
            if g is not self.sender() and any(p.visible_if and p.visible_if[0] == name for p in g.props):
                g.rebuild()
        if any(p.visible_if and p.visible_if[0] == name for g in self.grids.values() for p in g.props):
            # deferred like PropertyGrid.rebuild: the combo box that changed the value is still emitting
            from PySide6.QtCore import QTimer
            import shiboken6
            QTimer.singleShot(0, lambda: shiboken6.isValid(self) and self.update_tabs())
        self.changed.emit(name, value)
