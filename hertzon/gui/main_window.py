"""Main window: menus, toolbars, docks and all user actions."""
from __future__ import annotations

import copy
import json
import math
import os
import sys
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QTimer, QSettings, QEventLoop
from PySide6.QtGui import QAction, QKeySequence, QActionGroup
from PySide6.QtWidgets import (QMainWindow, QDockWidget, QTabWidget, QSplitter, QMenu, QFileDialog, QMessageBox,
                               QLabel, QLineEdit, QComboBox, QInputDialog, QDialog, QFormLayout, QDialogButtonBox,
                               QListWidget, QAbstractItemView, QVBoxLayout,
                               QSpinBox, QDoubleSpinBox, QApplication, QWidget, QTableWidget,
                               QTableWidgetItem, QHeaderView)

from . import restart, theme
from .. import __version__
from ..model import groups as G
from ..model.duplicate import duplicate as duplicate_objects
from ..model import schema
from ..model.design import (Project, Design, Command, Assignment, FaceRef, Setup, Sweep, EmissionSetup, InfiniteSphere, Report,
                            FieldPlot, circuit_setup, design_from_dict)
from ..model.expr import LENGTH_UNITS, clean_length, clean_point
from ..model.materials import is_conductor, normalize_color
from ..solver.results import results_dir
from .doc import Document, Pick, material_targets, result_dir
from .viewer import ModelerView, PLANE_NORMAL, SNAP_MODES, appearance_defaults, appearance_group
from .viewcube import DEFAULTS as NAVCUBE
from .trees import ProjectTree, ModelTree, ROLE as TREE_ROLE, solution_state
from .panels import PropertiesPanel, MessageManager, ProgressPanel, SolutionDataDialog, rename_object
from .dialogs import (edit_assignment, edit_setup, edit_sweep, edit_sphere, ObjectPropertiesDialog, VariablesDialog,
                      MaterialsDialog, MaterialList, LIBRARY_ENTRY, SolutionTypeDialog, ValidationDialog, GridDialog, NamedPropsDialog,
                      SnapModeDialog, SubtractDialog)
from .solve import SolveManager, Job
from .reports import ReportWindow, solution_list
from . import fields as F

def _point_triangle_dist(P, A, B, C):
    """Distance of point P to each triangle (A, B, C arrays of shape (n,3))."""
    ab, ac, ap = B - A, C - A, P - A
    n = np.cross(ab, ac)
    nn = np.einsum("ij,ij->i", n, n)
    nn = np.where(nn > 0, nn, 1e-300)
    d_plane = np.einsum("ij,ij->i", ap, n) / np.sqrt(nn)
    Q = P - (np.einsum("ij,ij->i", ap, n) / nn)[:, None] * n
    # barycentric inside test
    v0, v1, v2 = ac, ab, Q - A
    d00, d01, d11 = (np.einsum("ij,ij->i", v0, v0), np.einsum("ij,ij->i", v0, v1), np.einsum("ij,ij->i", v1, v1))
    d20, d21 = np.einsum("ij,ij->i", v2, v0), np.einsum("ij,ij->i", v2, v1)
    den = np.where(np.abs(d00 * d11 - d01 * d01) > 0, d00 * d11 - d01 * d01, 1e-300)
    u = (d11 * d20 - d01 * d21) / den
    w = (d00 * d21 - d01 * d20) / den
    inside = (u >= -1e-9) & (w >= -1e-9) & (u + w <= 1 + 1e-9)
    out = np.where(inside, np.abs(d_plane), np.inf)
    # outside: distance to the edges
    for S, E in ((A, B), (B, C), (C, A)):
        d = E - S
        L2 = np.einsum("ij,ij->i", d, d)
        t = np.clip(np.einsum("ij,ij->i", P - S, d) / np.where(L2 > 0, L2, 1), 0, 1)
        out = np.minimum(out, np.linalg.norm(S + d * t[:, None] - P, axis=1))
    return out


AXIS_OF_PLANE = {"XY": "Z", "YZ": "X", "XZ": "Y", "ZX": "Y"}
FILE_FILTER = "Hertzon project (*.hzn)"
EQ_FILTER = "Hertzon equations (*.json)"
# why a planar design greys out these entries
NO_PLANAR_MESH = ("Not available for Planar MoM: there is no volume mesh (Flat Shaded in a Mag_Jsurf plot shows the "
                  "cells)")
NO_PLANAR_EIGEN = "Not possible with Planar MoM: eigenmodes need 3D FEM (solution type Eigenmode)"
NO_PLANAR_CALC = "Not possible with Planar MoM: the Fields Calculator needs the volume mesh of a 3D FEM solution"
NO_PLANAR_PARTS = "Not supported by Planar MoM yet: lumped elements need 3D FEM"
EXAMPLES_DIR = Path(__file__).resolve().parents[2] / "examples"   # next to the package in the repo and installs


def example_projects(folder: Path = EXAMPLES_DIR) -> list[Path]:
    """The shipped example projects for File > Open Example, sorted by name."""
    return sorted(folder.glob("*.hzn"), key=lambda p: p.stem.lower()) if folder.is_dir() else []


class MainWindow(QMainWindow):
    def __init__(self, project: Project | None = None):
        super().__init__()
        theme.style_plots()          # before the first figure is made
        self._shown = False
        self.settings = QSettings("Hertzon", "Hertzon")
        from ..remote import keystore
        try:        # secrets of older versions: from the settings (registry) into the key store of the OS
            self._moved_secrets = keystore.migrate(self.settings)
        except Exception:  # noqa: BLE001
            self._moved_secrets = []
        from .dialogs import apply_kicad_dirs
        apply_kicad_dirs(self.settings)
        self.doc = Document(project)
        from .busy import BusyRunner
        self.doc.live_runner = BusyRunner(lambda t: self.statusBar().showMessage(t) if t else self.statusBar().clearMessage())
        self.solver = SolveManager(self)
        self.edit_new_primitives = self.settings.value("edit_new_primitives", True, type=bool)
        self.new_objects_model = self.settings.value("modeler/new_objects_model", True, type=bool)
        self.new_material = "vacuum"
        self.ask_non_model = self.settings.value("modeler/ask_non_model", True, type=bool)
        self.clipboard: list[dict] = []
        self.report_tabs: dict[str, ReportWindow] = {}
        self.anim_timer = QTimer(self)
        self.anim_plot: str | None = None
        self._drawn_plots: dict[str, str] = {}      # plot name -> the settings it was drawn with
        self._hidden_plots: set[str] = set()      # field plots hidden with Hide / Clear Overlays
        self._overlay_info: dict[str, str] = {}   # status bar text per drawn field plot
        self._plot_geom: dict[str, tuple] = {}    # non-model objects a drawn field plot lies on

        # central area: modeler (history tree + 3D view) and report tabs
        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.tabCloseRequested.connect(self._close_tab)
        self.tabs.currentChanged.connect(self._sync_equation_page)
        self.calc_window = None                  # the Equations tab (Fields Calculator), made when first opened
        self._eq_page: int | None = None         # its page of the ribbon, shown while the tab is open
        self.view = ModelerView(self.doc)
        self.view.legend_box = self.settings.value("modeler/legend_box", True, type=bool)
        self.view.set_cube(**{k: self.settings.value(f"navcube/{k}", v, type=type(v)) for k, v in NAVCUBE.items()})
        self.view.set_appearance({k: self.settings.value(f"{appearance_group()}/{k}", v)
                                  for k, v in appearance_defaults().items()})
        self.model_tree = ModelTree(self.doc)
        split = QSplitter()
        split.addWidget(self.model_tree)
        from .animation import AnimationBar
        vbox = QWidget()
        vl = QVBoxLayout(vbox)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(0)
        vl.addWidget(self.view, 1)
        self.anim_bar = AnimationBar(self)
        vl.addWidget(self.anim_bar)
        split.addWidget(vbox)
        split.setSizes([230, 1000])
        from PySide6.QtWidgets import QStackedWidget
        from .circuit_editor import CircuitEditor
        self.circuit = CircuitEditor(self.doc)
        self.circuit.analyzeRequested.connect(self.analyze_all)
        self.circuit.componentsSelected.connect(
            lambda names: self.props.show_component(names[0]) if len(names) == 1 else self.props.clear())
        self.circuit.reportRequested.connect(lambda: self.create_report("Rectangular"))
        self.main_stack = QStackedWidget()
        self.main_stack.addWidget(split)
        self.main_stack.addWidget(self.circuit)
        from .board_editor import BoardEditor
        self.board_editor = BoardEditor(self.doc)
        self.board_editor.schematicRequested.connect(lambda: self.show_board(False))
        self.board_editor.layoutRequested.connect(self.circuit_to_layout)
        self.board_editor.componentsSelected.connect(
            lambda names: self.props.show_component(names[0]) if len(names) == 1 else self.props.clear())
        self.board_editor.editRequested.connect(self.circuit.edit_component)
        self._board_page = False
        self.main_stack.addWidget(self.board_editor)
        self.tabs.addTab(self.main_stack, "3D Modeler")
        self.tabs.tabBar().setTabButton(0, self.tabs.tabBar().ButtonPosition.RightSide, None)
        self.setCentralWidget(self.tabs)

        # docks
        self.project_tree = ProjectTree(self.doc)
        self.props = PropertiesPanel(self.doc)
        self.msgs = MessageManager()
        self.progress = ProgressPanel()
        dp = self._dock("Project Manager", self.project_tree, Qt.LeftDockWidgetArea)
        dpr = self._dock("Properties", self.props, Qt.LeftDockWidgetArea)
        dm = self._dock("Message Manager", self.msgs, Qt.BottomDockWidgetArea)
        dg = self._dock("Progress", self.progress, Qt.BottomDockWidgetArea)
        self.setCorner(Qt.BottomLeftCorner, Qt.LeftDockWidgetArea)
        self.resizeDocks([dp, dpr], [480, 360], Qt.Vertical)
        self.resizeDocks([dp], [300], Qt.Horizontal)
        self.resizeDocks([dm], [170], Qt.Vertical)
        self.resizeDocks([dm, dg], [700, 450], Qt.Horizontal)

        self._status_bar()
        self._actions()
        self._menus()
        self._apply_shortcuts()
        self._toolbars()
        self._connect()
        self.resize(1500, 950)
        self._ai_chat_dock = None
        from .ai_chat import chat_enabled
        chat_on = chat_enabled(self.settings)
        if chat_on:
            self._make_ai_chat()            # before the window state is restored, so the dock keeps its place
        self._restore_settings()
        self._update_title()
        self.doc.rebuild()
        self.msgs.add("info", f"Hertzon {__version__} - Electromagnetic AI Design Suite")
        if self._moved_secrets:
            self.msgs.add("info", f"{len(self._moved_secrets)} secret(s) of Tools > Options (API tokens, keys) moved "
                                  f"from the settings into {keystore.where()}")
        self._start_update_check()
        from .ai_link import AiLink
        self.ai_link = AiLink(self)
        if self.settings.value("ai/live_link", False, type=bool):
            self.ai_link.start()

    # ==========================================================================================
    # construction
    # ==========================================================================================
    def _dock(self, title, widget, area) -> QDockWidget:
        d = QDockWidget(title, self)
        d.setObjectName(title)
        d.setWidget(widget)
        self.addDockWidget(area, d)
        return d

    def _status_bar(self) -> None:
        sb = self.statusBar()
        self.hint = QLabel("Ready")
        sb.addWidget(self.hint, 1)
        self.solve_on = QComboBox()
        self.solve_on.setToolTip("Where analyses run: this computer, a remote computer in the network\n"
                                 "(Tools > Options > Remote) or a cloud server (Tools > Options > Cloud)")
        self.solve_on.activated.connect(self._solve_on_chosen)
        sb.addPermanentWidget(QLabel("Solve on:"))
        sb.addPermanentWidget(self.solve_on)
        self.cloud_cost = QLabel()             # the cloud server: price per hour and costs so far
        self.cloud_cost.setVisible(False)
        sb.addPermanentWidget(self.cloud_cost)
        self._cloud_timer = QTimer(self)
        self._cloud_timer.setInterval(60_000)
        self._cloud_timer.timeout.connect(self._cloud_tick)
        self._cloud_timer.start()
        self.coord_mode = QComboBox()
        self.coord_mode.addItems(["Absolute", "Relative"])
        self.coord_sys = QComboBox()
        self.coord_sys.addItems(["Cartesian", "Cylindrical", "Spherical"])
        self.coord_sys.setToolTip("Coordinate entry: Cartesian (X, Y, Z), Cylindrical (R, Phi, Z) or "
                                  "Spherical (Rho, Theta, Phi); angles in degrees")
        self.cx, self.cy, self.cz = QLineEdit("0"), QLineEdit("0"), QLineEdit("0")
        self.coord_labels = []
        for lab, w in (("X:", self.cx), ("Y:", self.cy), ("Z:", self.cz)):
            lb = QLabel(lab)
            self.coord_labels.append(lb)
            sb.addPermanentWidget(lb)
            w.setFixedWidth(80)
            w.returnPressed.connect(self._coord_entered)
            sb.addPermanentWidget(w)
        sb.addPermanentWidget(self.coord_mode)
        sb.addPermanentWidget(self.coord_sys)
        self.coord_sys.currentTextChanged.connect(self._coord_sys_changed)
        self.unit_label = QLabel()
        sb.addPermanentWidget(self.unit_label)
        self.mode_label = QLabel()
        sb.addPermanentWidget(self.mode_label)
        self.plane_label = QLabel()
        self.plane_label.setToolTip("Drawing plane (change in the Draw ribbon or with Ctrl+Alt+1/2/3)")
        sb.addPermanentWidget(self.plane_label)

    def _act(self, text, slot=None, shortcut=None, tip=None, checkable=False) -> QAction:
        a = QAction(text, self)
        if slot:
            a.triggered.connect(slot)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
            a.setShortcutContext(Qt.WindowShortcut)
        if tip:
            a.setStatusTip(tip)
        a.setCheckable(checkable)
        self.addAction(a)
        return a

    def _actions(self) -> None:
        A = self._act
        self.a_new = A("&New", self.file_new, "Ctrl+N")
        self.a_open = A("&Open...", self.file_open, "Ctrl+O")
        self.a_save = A("&Save", self.file_save, "Ctrl+S")
        self.a_saveas = A("Save &As...", self.file_save_as, "Ctrl+Shift+S")
        self.a_close = A("&Close", self.file_close, "Ctrl+W",
                         tip="Close the project (asks to save changes); an empty untitled project remains")
        self.a_import = A("&Import Geometry (STEP/IGES/BREP)...", self.import_geometry)
        self.a_exit = A("E&xit", self.close)
        self.a_undo = A("&Undo", self.doc.undo, "Ctrl+Z")
        self.a_redo = A("&Redo", self.doc.redo, "Ctrl+Y")
        self.a_copy = A("&Copy", self.copy_objects, "Ctrl+C")
        self.a_paste = A("&Paste", self.paste_objects, "Ctrl+V")
        self.a_delete = A("&Delete", self.delete_selection, "Delete")
        self.a_rename = A("Re&name...", self.rename_selection, "F2",
                          tip="Rename the selected object, group, design, project, report or equation")
        self.a_selall = A("Select &All", self.select_all, "Ctrl+A")
        self.a_selname = A("Select by &Name...", self.select_by_name, "Ctrl+Shift+N")
        self.a_group = A("&Group", self.group_selection, "Ctrl+G",
                         tip="Group the selected objects: they are selected, moved and transformed as one unit")
        self.a_ungroup = A("U&ngroup", lambda: self.ungroup_selection(), "Ctrl+Shift+G",
                           tip="Dissolve the groups of the selected objects so single objects can be edited")
        self.a_props = A("P&roperties...", self.edit_selected_properties)
        self.a_fit = A("Fit &All", self.view.fit_all, "Ctrl+D")
        self.a_fitsel = A("Fit &Selection", self.view.fit_selection, "Ctrl+E")
        self.a_ortho = A("&Orthographic Projection", lambda on=False: self.view.set_orthographic(bool(on)),
                         tip="Orthographic projection when checked, perspective projection when not",
                         checkable=True)
        self.a_ortho.setChecked(self.view.is_orthographic())
        self.view.on_projection = self.a_ortho.setChecked
        self.sel_group = QActionGroup(self)
        self.a_mode = {}
        for mode, key in (("object", "O"), ("face", "F"), ("edge", "E"), ("vertex", "V")):
            a = A(f"Select {mode.capitalize()}s", lambda _=False, m=mode: self.set_mode(m), key, checkable=True)
            self.sel_group.addAction(a)
            self.a_mode[mode] = a
        self.a_mode["object"].setChecked(True)
        self.a_unite = A("&Unite", lambda: self.boolean("Unite"), "Ctrl+U")
        self.a_subtract = A("&Subtract...", lambda: self.boolean("Subtract"))
        self.a_intersect = A("&Intersect", lambda: self.boolean("Intersect"))
        self.a_material = A("Assign Material...", self.assign_material)
        self.a_validate = A("&Validation Check...", self.validation_check)
        self.a_analyze = A("Analyze &All", self.analyze_all, "F5")
        self.a_escape = A("Cancel", self._escape, "Escape")
        self.a_help = A("Property Help", self.show_help, "F1")
        for i, pl in enumerate(("XY", "YZ", "XZ"), 1):
            A(f"Drawing Plane {pl}", lambda _=False, pl=pl: self.set_drawing_plane(pl), f"Ctrl+Alt+{i}")
        self.a_enter = A("Finish", self._enter, "Return")
        self.a_enter.setShortcutContext(Qt.WidgetWithChildrenShortcut)
        # only armed while a polyline is drawn: otherwise this window-wide Return shortcut took the key from
        # every field of the docked panels, so Return in the Properties panel did not commit the value (and a
        # new name typed there never reached the Add Variable dialog)
        self.a_enter.setEnabled(False)

    def _menus(self) -> None:
        mb = self.menuBar()
        from .theme import brand
        brand(self)
        m = mb.addMenu("&File")
        for a in (self.a_new, self.a_open, self.a_save, self.a_saveas, self.a_close):
            m.addAction(a)
        self.example_menu = m.addMenu("Open Example")
        self._fill_examples()
        self.recent_menu = m.addMenu("Recent Projects")
        self._fill_recent()
        m.addAction("Save As Archive...", self.save_archive)
        m.addAction("Restore Archive...", self.restore_archive)
        m.addSeparator()
        m.addAction("New Window", self.new_window)
        m.addSeparator()
        m.addAction(self.a_import)
        m.addAction("Import PCB (KiCad, ODB++, Gerber, Excellon)...", self.import_pcb)
        m.addAction("Import GDS (Photonic Chip: GDSII, OASIS)...", lambda: self.import_gds())
        ex = m.addMenu("Export")
        ex.addAction("3D View (PNG, PDF, SVG, EPS)...", self.export_3d_view)
        ex.addAction("Geometry (STEP)...", self.export_step)
        ex.addAction("Touchstone...", self.export_touchstone)
        ex.addAction("EMerge Python Script...", self.export_script)
        ex.addSeparator()
        ex.addAction("Gerber...", self.export_gerber)
        ex.addAction("GDS (GDSII, OASIS)...", self.export_gds)
        m.addSeparator()
        m.addAction(self.a_exit)

        m = mb.addMenu("&Edit")
        for a in (self.a_undo, self.a_redo):
            m.addAction(a)
        m.addSeparator()
        for a in (self.a_copy, self.a_paste, self.a_delete, self.a_rename):
            m.addAction(a)
        m.addSeparator()
        m.addAction(self.a_selall)
        m.addAction(self.a_selname)
        m.addSeparator()
        m.addAction(self.a_group)
        m.addAction(self.a_ungroup)
        fs = m.addMenu("Select Faces")
        fs.addAction("All Object Faces", self.select_object_faces)
        fs.addAction("Face by Position...", self.select_face_by_position)
        fs.addAction("Faces by Plane...", self.select_faces_by_plane)
        m.addSeparator()
        arr = m.addMenu("Arrange")
        self._arrange_menu(arr, self._dup_menu(m))
        m.addAction("Scale...", lambda: self.transform("Scale"))
        m.addSeparator()
        m.addAction(self.a_props)

        m = mb.addMenu("&View")
        m.addAction(self.a_fit)
        m.addAction(self.a_fitsel)
        o = m.addMenu("Orientation")
        for w in ("iso", "top", "bottom", "front", "back", "right", "left"):
            o.addAction(w.capitalize(), lambda _=False, w=w: self.view.view(w))
        m.addAction(self.a_ortho)
        m.addSeparator()
        m.addAction("Grid Settings...", self.grid_settings)
        m.addAction("Hide Selection", lambda: self.set_visible(False))
        m.addAction("Show Selection", lambda: self.set_visible(True))
        m.addAction("Show All", self.show_all)
        m.addAction("Toggle Wireframe of Selection", self.toggle_wireframe)
        q = m.addMenu("Display Quality")
        for lvl in ("coarse", "normal", "fine"):
            q.addAction(lvl.capitalize(), lambda _=False, l=lvl: self.set_quality(l))
        m.addSeparator()
        m.addAction("Clear Field Overlays", self.clear_overlays)
        m.addAction("Screenshot...", self.screenshot)
        self.a_ai_chat = m.addAction("AI Chat (experimental)")
        self.a_ai_chat.setCheckable(True)
        self.a_ai_chat.setToolTip("Show or hide the AI Chat; the first time it asks whether to switch it on")
        self.a_ai_chat.triggered.connect(self.toggle_ai_chat)

        m = mb.addMenu("&Project")
        m.addAction("Insert Design", self.insert_design)
        m.addAction("Copy Design", self.copy_design)
        m.addAction("Rename Design...", self.rename_design)
        m.addAction("Delete Design", lambda: self.delete_design())
        m.addSeparator()
        m.addAction("Project Variables...", lambda: self.edit_variables(True))
        m.addAction("Design Properties...", lambda: self.edit_variables(False))

        m = mb.addMenu("&Draw")
        for label, kind in (("Line", "CreatePolyline:line"), ("Polyline", "CreatePolyline"), (None, None),
                            ("Box", "CreateBox"), ("Cylinder", "CreateCylinder"),
                            ("Regular Polyhedron", "CreateRegularPolyhedron"), ("Cone", "CreateCone"),
                            ("Sphere", "CreateSphere"), ("Torus", "CreateTorus"), (None, None),
                            ("Rectangle", "CreateRectangle"), ("Circle", "CreateCircle"), ("Ellipse", "CreateEllipse"),
                            ("Regular Polygon", "CreateRegularPolygon")):
            if label is None:
                m.addSeparator()
                continue
            m.addAction(label, lambda _=False, k=kind: self.start_draw(k))
            if kind == "CreatePolyline":
                arc = m.addMenu("Arc")      # Draw > Arc: polylines of one arc segment
                arc.addAction("3 Point", lambda: self.start_draw("CreatePolyline:arc3"))
                arc.addAction("Center Point", lambda: self.start_draw("CreatePolyline:arccenter"))
        m.addAction("Helix...", lambda: self.create_by_dialog("CreateHelix"))
        m.addAction("Spiral...", lambda: self.create_by_dialog("CreateSpiral"))
        m.addAction("Equation Based Curve...", lambda: self.create_by_dialog("CreateEquationCurve"))
        m.addSeparator()
        m.addAction("Create Primitive by Dialog...", lambda: self.create_by_dialog())
        sw = m.addMenu("Sweep")
        sw.addAction("Along Vector...", lambda: self.transform("SweepAlongVector"))
        sw.addAction("Around Axis...", lambda: self.transform("SweepAroundAxis"))
        sw.addAction("Along Path", lambda: self.two_object_op("SweepAlongPath"))
        m.addAction("Thicken Sheet...", lambda: self.transform("ThickenSheet"))
        m.addAction("Bondwire...", lambda: self.create_by_dialog("CreateBondwire"))
        m.addSeparator()
        m.addAction("Region...", self.create_region)

        m = mb.addMenu("&Modeler")
        m.addAction("Import...", self.import_geometry)
        m.addAction("PCB Stackup...", self.edit_stackup)
        m.addAction("Import PCB (KiCad, ODB++, Gerber, Excellon)...", self.import_pcb)
        m.addAction("Import GDS (Photonic Chip: GDSII, OASIS)...", lambda: self.import_gds())
        ex = m.addMenu("Export")
        ex.addAction("3D View (PNG, PDF, SVG, EPS)...", self.export_3d_view)
        ex.addAction("Geometry (STEP)...", self.export_step)
        ex.addAction("Gerber...", self.export_gerber)
        ex.addAction("GDS (GDSII, OASIS)...", self.export_gds)
        b = m.addMenu("Boolean")
        for a in (self.a_unite, self.a_subtract, self.a_intersect):
            b.addAction(a)
        b.addAction("Split...", lambda: self.transform("Split"))
        b.addAction("Separate Bodies", self.separate_bodies)
        b.addAction("Imprint", lambda: self.two_object_op("Imprint"))
        s = m.addMenu("Surface")
        s.addAction("Cover Lines", lambda: self.add_command_to_selection("Cover", {}))
        s.addAction("Uncover Faces", lambda: self.face_op("UncoverFaces"))
        s.addAction("Detach Faces", self.detach_faces)
        s.addAction("Create Object From Face", self.object_from_faces)
        s.addAction("Sweep Faces Along Normal...", lambda: self.face_op("SweepFacesAlongNormal"))
        s.addAction("Section...", self.section)
        s.addAction("Connect", lambda: self.two_object_op("Connect"))
        ed = m.addMenu("Edge")
        ed.addAction("Create Object From Edge", self.object_from_edges)
        m.addAction("Fillet...", self.fillet)
        m.addAction("Chamfer...", self.chamfer)
        m.addSeparator()
        m.addAction(self.a_material)
        m.setToolTipsVisible(True)
        m.addSeparator()
        sel = m.addMenu("Selection Mode")
        for a in self.a_mode.values():
            sel.addAction(a)
        m.addSeparator()
        m.addAction("Units...", self.set_units)
        m.addAction("Grid Settings...", self.grid_settings)
        m.addAction("Snap Mode...", self.snap_mode)
        mm = m.addMenu("New Objects")
        self.a_model = mm.addAction("Model")
        self.a_nonmodel = mm.addAction("Non Model")
        for a, flag in ((self.a_model, True), (self.a_nonmodel, False)):
            a.setCheckable(True)
            a.setChecked(self.new_objects_model == flag)
            a.triggered.connect(lambda _=False, f=flag: self.set_new_objects_model(f))
        mm = m.addMenu("Measure")
        for lab, fn in self._measure_items():
            mm.addAction(lab, fn)
        self.a_editnew = m.addAction("Edit Properties of New Primitives")
        self.a_editnew.setCheckable(True)
        self.a_editnew.setChecked(self.edit_new_primitives)
        self.a_editnew.toggled.connect(self._toggle_edit_new)

        m = mb.addMenu("&Simulation")
        hf = self._hf_only = []           # shown for high-frequency designs only (_sync_static_ui)
        m.addAction("Solution Type...", self.solution_type)
        m.addSeparator()

        def refill(menu, family):
            """Assign menus list the boundaries / excitations of the open design's solution type."""
            menu.clear()
            table = schema.boundary_table(self.des) if family == "boundary" else schema.excitation_table(self.des)
            for k in table:
                self._assign_action(menu, family, k)
        bm = m.addMenu("Boundaries")
        ba = bm.addMenu("Assign")
        ba.aboutToShow.connect(lambda ba=ba: refill(ba, "boundary"))
        refill(ba, "boundary")
        bm.addAction("Delete All", lambda: self.delete_all("boundary"))
        em = m.addMenu("Excitations")
        ea = em.addMenu("Assign")
        ea.aboutToShow.connect(lambda ea=ea: refill(ea, "excitation"))
        refill(ea, "excitation")
        hf.append(em.addAction("Edit Sources...", self.edit_sources))
        em.addAction("Delete All", lambda: self.delete_all("excitation"))
        mm = m.addMenu("Mesh")
        ma = mm.addMenu("Assign Mesh Operation")
        def refill_mesh():
            ma.clear()
            for k in schema.MESH_OPS:
                self._assign_action(ma, "mesh", k)
        ma.aboutToShow.connect(refill_mesh)
        refill_mesh()
        no_planar = self._no_planar = []       # (action or ribbon button, why it is greyed out in a planar design)
        no_planar.append((mm.addAction("Plot Mesh on Selection", self.plot_mesh), NO_PLANAR_MESH))
        no_planar.append((mm.addAction("Plot Mesh on Auto Open Region", self.plot_mesh_auto_open), NO_PLANAR_MESH))
        an = m.addMenu("Analysis Setup")
        an.addAction("Add Solution Setup...", self.add_setup)
        hf.append(an.addAction("Add Eigenmode Setup...", lambda: self.add_setup(eigen=True)))
        no_planar.append((hf[-1], NO_PLANAR_EIGEN))
        an.setToolTipsVisible(True)
        mm.setToolTipsVisible(True)
        hf.append(an.addAction("Add Frequency Sweep...", self.add_sweep))
        rad = m.addMenu("Radiation")
        rad.addAction("Insert Far Field Setup > Infinite Sphere...", self.add_sphere)
        rad.addAction("Insert Emission Setup...", self.add_emission)
        hf.append(rad.menuAction())
        m.addSeparator()
        m.addAction(self.a_validate)
        m.addAction(self.a_analyze)
        m.addSeparator()
        rs = m.addMenu("Results")
        rs.aboutToShow.connect(lambda rs=rs: self._fill_results_menu(rs))
        hf.append(rs.addAction("Overlay 3D Pattern on Model", lambda: self.overlay_pattern()))
        rs.addAction("Solution Data...", self.solution_data)
        hf.append(rs.addAction("Export Touchstone...", self.export_touchstone))
        fm = m.addMenu("Fields")
        pf = fm.addMenu("Plot Fields")
        pf.aboutToShow.connect(lambda pf=pf: self._fill_plot_fields(pf))
        fm.addAction("Fields Calculator...", lambda: self.fields_calculator())
        hf.append(fm.addAction("Animate Last Field Plot", self.toggle_animation))
        hf.append(fm.addAction("Export Animation as GIF...", self.export_animation_gif))
        fm.addAction("Clear Field Overlays", self.clear_overlays)
        om = m.addMenu("Optimization")
        om.addAction("Add Parametric...", self.add_parametric)
        om.addAction("Add Tolerance...", self.add_tolerance)
        om.addAction("Add Optimization...", self.add_optimization)
        om.addAction("Derivative Tuning...", lambda: self.derivative_tuning())
        hf.append(om.menuAction())
        m.addSeparator()
        m.addAction("Design Properties...", lambda: self.edit_variables(False))

        m = mb.addMenu("&Tools")
        m.addAction("Edit Materials...", self.edit_materials)
        m.addAction("Options...", self.options)
        m.addAction("Solver Benchmark...", self.solver_benchmark)
        m.addAction("Keyboard Shortcuts...", self.edit_shortcuts)
        m.addSeparator()
        m.addAction("Design Wizard...", self.design_wizard)
        m.addAction("Phased Array Calculator...", self.phased_array)
        m.addAction("Transmission Line Calculator...", self.line_calculator)
        m.addSeparator()
        m.addAction("Python Console", self.show_console)
        m.addAction("Run Script...", self.run_script)
        m.addAction("AI Assistants (MCP)...", self.ai_assistants)
        self.a_record = m.addAction("Record Script", self.toggle_record)
        self.a_record.setCheckable(True)
        m.addSeparator()
        self.a_emlog = m.addAction("Show EMerge Solver Log")
        self.a_emlog.setCheckable(True)
        self.a_emlog.toggled.connect(self._toggle_emlog)

        m = mb.addMenu("&Help")
        m.addAction(self.a_help)
        m.addAction("About Hertzon", self.about)
        m.addAction("Feature Overview", self.show_feature_matrix)
        m.addSeparator()
        m.addAction("Check for Updates...", self.check_for_updates)

    def _toolbars(self) -> None:
        """Ribbon like the reference tool: Desktop / View / Draw / Model / Simulation / Results."""
        from .ribbon import Ribbon
        rb = self.ribbon = Ribbon(self)
        t = self.addToolBar("Ribbon")
        t.setObjectName("RibbonTB")
        t.setMovable(False)
        t.setFloatable(False)
        t.setContextMenuPolicy(Qt.PreventContextMenu)
        t.setStyleSheet(theme.css("QToolBar#RibbonTB { border: none; padding: 0px; spacing: 0px; }"))
        self._ribbon_3d_action = t.addWidget(rb)
        self._circuit_ribbon(t)
        draw = lambda k: (lambda: self.start_draw(k))          # noqa: E731
        view = lambda w: (lambda: self.view.view(w))           # noqa: E731
        bnd = lambda k: (lambda: self.assign("boundary", k))   # noqa: E731
        exc = lambda k: (lambda: self.assign("excitation", k))  # noqa: E731

        # ---- Desktop -----------------------------------------------------------------------
        self._desktop_page(rb, circuit=False)

        # ---- View --------------------------------------------------------------------------
        pg = rb.page("View")
        g = pg.group("Zoom")
        g.large("Fit All", "fit", self.a_fit)
        g.large("Fit Selected", "fitsel", self.a_fitsel)
        g = pg.group("Orient")
        g.large("Iso", "iso", view("iso"))
        g.small("Top", "top", view("top"))
        g.small("Front", "front", view("front"))
        g.small("Right", "right", view("right"))
        g.small("Bottom", "orient", view("bottom"))
        g.small("Back", "orient", view("back"))
        g.small("Left", "orient", view("left"))
        g.large("Orthographic", "projection", self.a_ortho,
                tip="Orthographic projection when pressed, perspective projection when not pressed")
        g = pg.group("Visibility")
        g.small("Hide Selection", "hide", lambda: self.set_visible(False))
        g.small("Show Selection", "show", lambda: self.set_visible(True))
        g.small("Show All", "show", self.show_all)
        g.small("Wireframe", "wire", self.toggle_wireframe)
        g = pg.group("Display")
        g.large("Grid", "grid", self.grid_settings)
        g.small("Quality", "options", menu=[(l.capitalize(), (lambda l=l: self.set_quality(l)))
                                             for l in ("coarse", "normal", "fine")])
        g.small("Clear Overlays", "clear", self.clear_overlays)
        g.small("Screenshot", "screenshot", self.screenshot)

        # ---- Draw --------------------------------------------------------------------------
        pg = rb.page("Draw")
        # Draw ribbon order: Save | Edit | Select | Show/Hide | Zoom/Pan/Rotate/Orient | Fit |
        # 3D | 2D | 1D | Region/Point/Plane | Operations | Boolean | Sweep | Fillet | Measure | Grid | CS | Material
        g = pg.group("File")
        g.large("Save", "save", self.a_save)
        g = pg.group("Edit")
        g.icon_only = True
        g.small("Cut", "cut", self.cut_selection)
        g.small("Copy", "copy", self.a_copy)
        g.small("Paste", "paste", self.a_paste)
        g.small("Undo", "undo", self.a_undo)
        g.small("Redo", "redo", self.a_redo)
        g.small("Delete", "delete", self.a_delete)
        g = pg.group("Select")
        self.sel_combo = QComboBox()
        self.sel_combo.addItems(["Object", "Face", "Edge", "Vertex"])
        self.sel_combo.setMinimumWidth(90)
        self.sel_combo.currentTextChanged.connect(lambda t: self.set_mode(t.lower()))
        for mode, a in self.a_mode.items():
            a.toggled.connect(lambda on, m=mode: on and self.sel_combo.setCurrentText(m.capitalize()))
        g.widget(self.sel_combo)
        g.small("Select by Name", "byname", self.a_selname)
        g.small("Select All", "selall", self.a_selall)
        g = pg.group("Group")
        g.icon_only = True
        self._sel_buttons = [g.small("Group", "group", self.a_group), g.small("Ungroup", "ungroup", self.a_ungroup)]
        g = pg.group("Show")
        g.icon_only = True
        # layout: Show All / Show Selected / Show Only Selected | Overlays on/off / Hide Selected
        g.small("Show All", "show_all", self.show_all)
        g.small("Show Selected", "show_sel", lambda: self.set_visible(True))
        g.small("Show Only Selected", "show_only", self.show_only_selected)
        g.end_column()
        g.small("Hide/Show Overlaid Visualization", "overlay_vis", self.toggle_overlays)
        g.small("Hide Selected", "hide_sel", lambda: self.set_visible(False))
        g.end_column()
        g = pg.group("View")
        g.large("Zoom", "zoom", lambda: self._cam_zoom(1.25),
                menu=[("Zoom In", lambda: self._cam_zoom(1.25)), ("Zoom Out", lambda: self._cam_zoom(0.8))])
        self._nav_btns = {}
        self._nav_btns["pan"] = g.small("Pan", "pan", lambda: self.view.set_nav_mode("pan"), checkable=True,
                tip="Pan with the left mouse (Escape or Pan again ends it)", menu=[("Left", lambda: self._cam_pan(-1, 0)), ("Right", lambda: self._cam_pan(1, 0)),
                                    ("Up", lambda: self._cam_pan(0, 1)), ("Down", lambda: self._cam_pan(0, -1))])
        self._nav_btns["rotate"] = g.small("Rotate", "orbit", lambda: self.view.set_nav_mode("rotate"),
                checkable=True, tip="Rotate with the left mouse (Escape or Rotate again ends it)", menu=[("Left 15°", lambda: self._cam_rot(-15, 0)),
                                          ("Right 15°", lambda: self._cam_rot(15, 0)),
                                          ("Up 15°", lambda: self._cam_rot(0, 15)),
                                          ("Down 15°", lambda: self._cam_rot(0, -15))])
        g.small("Orient", "orient", menu=[(v.capitalize(), view(v)) for v in
                                          ("iso", "top", "bottom", "front", "back", "left", "right")])
        g.end_column()
        g.small("Fit All", "fit", self.a_fit)
        g.small("Fit Selected", "fitsel", self.a_fitsel)
        g = pg.group("3D")
        g.icon_only = True
        for txt, ic, k in (("Box", "box", "CreateBox"), ("Cylinder", "cylinder", "CreateCylinder"),
                           ("Polyhedron", "polyhedron", "CreateRegularPolyhedron"), ("Cone", "cone", "CreateCone"),
                           ("Sphere", "sphere", "CreateSphere"), ("Torus", "torus", "CreateTorus")):
            g.small(txt, ic, draw(k))
        g.small("Helix", "helix", lambda: self.create_by_dialog("CreateHelix"))
        g.small("Spiral", "spiral", lambda: self.create_by_dialog("CreateSpiral"))
        g.small("Bondwire", "bondwire", lambda: self.create_by_dialog("CreateBondwire"))
        g = pg.group("2D")
        g.icon_only = True
        for txt, ic, k in (("Rectangle", "rectangle", "CreateRectangle"), ("Circle", "circle", "CreateCircle"),
                           ("Polygon", "polygon", "CreateRegularPolygon"), ("Ellipse", "ellipse", "CreateEllipse")):
            g.small(txt, ic, draw(k))
        g = pg.group("1D")
        g.icon_only = True
        g.small("Line", "line", draw("CreatePolyline:line"))
        g.small("Polyline", "polyline", draw("CreatePolyline"))
        g.small("3 Point Arc", "arc3", draw("CreatePolyline:arc3"))
        g.small("Center Point Arc", "arc_center", draw("CreatePolyline:arccenter"))
        g.small("Equation Based Curve", "eqcurve", lambda: self.create_by_dialog("CreateEquationCurve"))
        g.small("By Dialog", "polyline_dlg", lambda: self.create_by_dialog())
        g = pg.group("Region")
        g.icon_only = True
        g.small("Region", "region", self.create_region)
        g.small("Section", "section", self.section)
        g = pg.group("Operations")
        g.icon_only = True
        for txt, ic, fn in (("Move", "move", lambda: self.start_op("OpMove")),
                            ("Rotate", "rotate", lambda: self.transform("Rotate")),
                            ("Mirror", "mirror", lambda: self.start_op("OpMirror")),
                            ("Along Line", "dup_line", lambda: self.start_op("OpDupLine")),
                            ("Around Axis", "dup_axis", self.duplicate_axis),
                            ("Thru Mirror", "dup_mirror", lambda: self.start_op("OpDupMirror"))):
            self._sel_buttons.append(g.small(txt, ic, fn))
        g = pg.group("Boolean")
        g.icon_only = True
        for txt, ic, fn in (("Unite", "unite", self.a_unite), ("Subtract", "subtract", self.a_subtract),
                            ("Intersect", "intersect", self.a_intersect),
                            ("Split", "split", lambda: self.transform("Split"))):
            self._sel_buttons.append(g.small(txt, ic, fn))
        g = pg.group("Sweep")
        g.icon_only = True
        for txt, ic, fn in (("Along Vector", "sweep", lambda: self.transform("SweepAlongVector")),
                            ("Around Axis", "sweep_axis", lambda: self.transform("SweepAroundAxis")),
                            ("Along Path", "sweep_path", lambda: self.two_object_op("SweepAlongPath")),
                            ("Thicken", "thicken", lambda: self.transform("ThickenSheet"))):
            self._sel_buttons.append(g.small(txt, ic, fn))
        g = pg.group("Edges")
        g.icon_only = True
        self._sel_buttons.append(g.small("Fillet", "fillet", self.fillet))
        self._sel_buttons.append(g.small("Chamfer", "chamfer", self.chamfer))
        g = pg.group("Measure")
        g.small("Measure", "measure", menu=self._measure_items())
        g.small("Ruler", "ruler", lambda: self.start_draw("Measure"))
        g.small("Units", "units", self.set_units)
        g = pg.group("Grid")
        g.small("Grid", "grid", self.grid_settings)
        self.plane_combo = QComboBox()
        self.plane_combo.addItems(["XY", "YZ", "XZ"])
        self.plane_combo.setToolTip("Drawing plane: new rectangles, circles, cylinders ... lie in / stand on "
                                    "this plane (Ctrl+Alt+1/2/3)")
        self.plane_combo.currentTextChanged.connect(self.set_drawing_plane)
        g.widget(self.plane_combo)
        self.move_combo = QComboBox()
        self.move_combo.addItems(["3D", "In Plane", "Out of Plane"])
        self.move_combo.setToolTip("Movement mode while drawing: 3D follows object surfaces under the cursor, "
                                   "In Plane stays in the drawing plane, Out of Plane moves along its normal")
        self.move_combo.currentTextChanged.connect(self.set_movement_mode)
        g.widget(self.move_combo)
        g.small("Snap", "snap", self.snap_mode, tip="Snap Mode: grid, vertex, edge center, face center, quadrant, arc center")
        g = pg.group("Coordinate System")
        g.icon_only = True
        # Relative CS / Face CS / Object CS, each with a drop-down
        # Offset / Rotated / Both are drawn by clicking points in the 3D Modeler (Tab: type them)
        rel = [("Offset", lambda: self.start_draw("CSOffset")),
               ("Rotated", lambda: self.start_draw("CSRotated")),
               ("Both", lambda: self.start_draw("CSBoth")),
               ("By Values...", lambda: self.create_relative_cs("Both"))]
        g.small("Relative CS", "cs_rel", lambda: self.start_draw("CSBoth"), menu=rel,
                tip="Create a relative coordinate system (offset and/or rotated); it becomes the working CS")
        g.small("Face CS", "cs_face", self.create_face_cs, menu=[("Face CS", self.create_face_cs)],
                tip="Create a coordinate system on the selected face (origin at the face center, Z = normal)")
        g.small("Object CS", "cs_obj", self.create_object_cs, menu=[("Object CS", self.create_object_cs)],
                tip="Create a coordinate system at the center of the selected object")
        g.end_column()
        self.cs_combo = QComboBox()
        self.cs_combo.setToolTip("Working coordinate system: new objects are drawn and defined in it")
        self.cs_combo.setMinimumWidth(90)
        self.cs_combo.addItem("Global")
        self.cs_combo.textActivated.connect(self.set_working_cs)
        g.widget(self.cs_combo)
        g = pg.group("Material")
        self.model_combo = QComboBox()
        self.model_combo.addItems(["Model", "Non Model"])
        self.model_combo.setToolTip("New objects are part of the simulation model (Model) or only drawn "
                                    "for reference, e.g. for field plots (Non Model)")
        self.model_combo.setCurrentIndex(0 if self.new_objects_model else 1)
        self.model_combo.currentIndexChanged.connect(lambda i: self.set_new_objects_model(i == 0))
        g.widget(self.model_combo)
        self.mat_combo = QComboBox()
        self.mat_combo.setToolTip("Material of new 3D objects")
        self.mat_combo.setMinimumWidth(110)
        self.mat_combo.showPopup = self._mat_popup(self.mat_combo.showPopup)
        self.mat_combo.addItem(self.new_material)
        self.mat_combo.currentTextChanged.connect(self._mat_chosen)
        g.widget(self.mat_combo)
        self._mat_buttons = [g.small("Material", "material", self.assign_material)]
        self._update_sel_buttons()

        # ---- Model -------------------------------------------------------------------------
        pg = rb.page("Model")
        g = pg.group("Geometry")
        g.large("Import", "import", self.import_geometry)
        g.large("Region", "region", self.create_region)
        g.small("Fillet", "fillet", self.fillet)
        g.small("Chamfer", "fillet", self.chamfer)
        g.small("Cover Lines", "cover", lambda: self.add_command_to_selection("Cover", {}))
        g.small("Section", "split", self.section)
        g.small("Separate", "split", self.separate_bodies)
        g.small("Bondwire", "line", lambda: self.create_by_dialog("CreateBondwire"))
        g.small("Scale", "move", lambda: self.transform("Scale"))
        g = pg.group("Material")
        self._mat_buttons.append(g.large("Assign Material", "material", self.assign_material))
        g.large("Edit Materials", "material", self.edit_materials)
        g = pg.group("Measure")
        g.large("Measure", "measure", lambda: self.start_draw("Measure"), menu=self._measure_items())
        g.large("Units", "units", self.set_units)
        g = pg.group("Export")
        g.large("Export 3D View", "screenshot", self.export_3d_view,
                tip="The 3D view as PNG, PDF, SVG or EPS, for example in the column width of an IEEE paper")
        g.small("Export STEP", "export", self.export_step)

        # ---- Simulation --------------------------------------------------------------------
        pg = rb.page("Simulation")
        g = pg.group("Solution")
        g.large("Solution Type", "solution_type", self.solution_type)
        g = pg.group("Setup")
        g.large("Setup", "setup", self.add_setup, menu=[("Add Solution Setup...", self.add_setup),
                                                       ("Add Eigenmode Setup...", lambda: self.add_setup(eigen=True))])
        hf_rb = self._hf_ribbon = []           # high-frequency only (_sync_static_ui)
        st_rb = self._static_ribbon = []       # electrostatic and DC conduction
        es_only = self._es_only = []           # electrostatic only
        dc_only = self._dc_only = []           # DC conduction only
        ms_rb = self._ms_ribbon = []           # magnetostatic only
        no_pl = self._no_planar                # greyed out in a planar design, with the reason
        pl_rb = self._planar_ribbon = []       # planar designs only
        no_ms = self._no_ms = []               # every solution type but magnetostatic (E field plots)
        hf_rb.append(g.large("Sweep", "freq_sweep", self.add_sweep))
        g = pg.group("Boundaries")
        hf_rb.append(g)
        open_space = schema.PLANAR_OPEN
        no_pl.append((g.small("Radiation", "radiation", bnd("Radiation")), open_space))
        no_pl.append((g.small("PML", "pml", bnd("PML")), open_space))
        g.small("Perfect E", "perfe", bnd("Perfect E"))
        g.small("Finite Cond.", "boundary", bnd("Finite Conductivity"))
        no_pl.append((g.small("Auto Open", "auto_open", self.solution_type,
                              tip="Auto Open (Radiation / PML / Filter)"), open_space))
        more = self._more_menus = []           # (menu of a More button, its family): kinds greyed out per design
        more.append((g.small("More", "boundary", menu=[(k, bnd(k)) for k in schema.BOUNDARIES]).menu(), "boundary"))
        g = pg.group("Boundaries")
        st_rb.append(g)
        g.large("Ground", "perfe", bnd("Ground"), tip="Ground: 0 V on the selected faces or objects (the "
                                                    "reference of the capacitance or resistance matrix)")
        g = pg.group("Excitations")
        st_rb.append(g)
        g.large("Voltage", "lumpedport", exc("Voltage"),
                tip="Voltage: the potential of the selected conductors (objects) or faces; each one is a terminal "
                    "of the capacitance (or conductance) matrix")
        es_only.append(g.large("Charge", "lumpedport", exc("Charge"),
                               tip="Charge: a total charge on the selected objects or faces; a conductor with a "
                                   "charge floats"))
        dc_only.append(g.large("Current", "lumpedport", exc("Current"),
                               tip="Current: a total current into the model through the selected faces (or "
                                   "injected into the selected objects)"))
        g = pg.group("Boundaries")
        ms_rb.append(g)
        g.large("Symmetry", "boundary", bnd("Magnetic Symmetry"),
                tip="Magnetic Symmetry: the flux crosses the selected faces at right angles (tangential H = 0), "
                    "as on the mid plane of a magnet or between two equal coils with the same current")
        g.large("Insulation", "perfe", bnd("Magnetic Insulation"),
                tip="Magnetic Insulation: the flux runs along the selected faces (normal B = 0); the outer faces of "
                    "the model are insulating anyway")
        g = pg.group("Excitations")
        ms_rb.append(g)
        g.large("Coil", "lumpedport", exc("Coil"),
                tip="Coil: the selected object carries a DC current (current per turn times the number of turns), "
                    "around an axis or between two terminal faces; each Coil is a terminal of the inductance matrix")
        g.large("Magnet", "waveport", exc("Permanent Magnet"),
                tip="Permanent Magnet: the selected object is magnetised with the remanence Br in the given direction")
        g = pg.group("Excitations")
        hf_rb.append(g)
        g.large("Wave Port", "waveport", exc("Wave Port"))
        g.small("Lumped Port", "lumpedport", exc("Lumped Port"))
        more.append((g.small("More", "waveport", menu=[(k, exc(k)) for k in schema.EXCITATIONS]).menu(),
                     "excitation"))
        g.small("Diff. Pairs", "lumpedport", self.differential_pairs,
                tip="Differential pairs of the terminals (Diff/Comm report quantities)")
        g = pg.group("Mesh")
        no_pl.append((g.large("Mesh Ops", "mesh", menu=[(k, (lambda k=k: self.assign("mesh", k)))
                                                        for k in schema.MESH_OPS]), schema.PLANAR_OWN_MESH))
        no_pl.append((g.large("Plot Mesh", "plot_mesh", lambda: self.plot_mesh()), NO_PLANAR_MESH))
        g = pg.group("Radiation")
        hf_rb.append(g)
        g.large("Far Field", "farfield", self.add_sphere, tip="Insert Far Field Setup > Infinite Sphere")
        g.small("Emission", "farfield", self.add_emission,
                tip="Insert Emission Setup (experimental): radiated emission of a board in operation at 3 m or 10 m against a limit "
                    "line. The signals of the ports are in Edit Sources")
        g.small("EMC Test", "farfield", self.emc_test,
                tip="EMC Test (experimental): the standard, 3 m or 10 m and how the board lies on the table, with a picture of the "
                    "test site; makes the emission setup and its reports")
        g = pg.group("Circuit")
        hf_rb.append(g)
        g.large("Create Circuit", "design", self.circuit_from_3d,
                tip="A new circuit design recognized from this planar microstrip design: lines, stubs, coupled "
                    "lines, tees, corners, steps, gaps, vias, lumped parts and ports, every dimension the 3D "
                    "variable where one fits. Copper without a circuit model becomes a 3D design block (analyze "
                    "it before the circuit); everything else that was approximated is listed in the messages")
        g.small("Sync Circuit", "layout_back", self.circuit_sync_3d,
                tip="Compare the newest circuit made by Create Circuit with this 3D design and take each difference "
                    "(variables, dimensions, elements) in the direction you choose")
        g = pg.group("Analyze")
        g.large("Validate", "validate", self.a_validate)
        g.large("Analyze All", "analyze", self.a_analyze)
        self._variation_group(pg)

        # ---- Lumped Elements ---------------------------------------------------------------
        self._hf_pages = [rb.count()]          # ribbon tabs of high-frequency designs only
        pg = rb.page("Lumped Elements")
        g = pg.group("Components")

        def pkg_menu(kind):
            from ..model.lumped import GENERIC, SERIES
            items = [(p.name, (lambda p=p.name: self.insert_component(kind, p))) for p in GENERIC]
            items += [(p.name, (lambda p=p.name: self.insert_component(kind, p))) for p in SERIES
                      if kind in ("S", p.kind)]
            return items
        tip = (" with its pads: click the package, then the position on the board. With two traces selected it "
               "is placed in the gap between them.")
        parts = []
        parts.append(g.large("Resistor", "resistor", lambda: self.insert_component("R"), menu=pkg_menu("R"),
                             tip="Chip resistor" + tip))
        parts.append(g.large("Inductor", "inductor", lambda: self.insert_component("L"), menu=pkg_menu("L"),
                             tip="Chip inductor" + tip))
        parts.append(g.large("Capacitor", "capacitor", lambda: self.insert_component("C"), menu=pkg_menu("C"),
                             tip="Chip capacitor" + tip))
        parts.append(g.large("Touchstone", "chip", lambda: self.insert_component("S"), menu=pkg_menu("S"),
                             tip="Component measured by a Touchstone file (.s1p/.s2p)" + tip))
        g = pg.group("Boundary")
        parts.append(g.large("Lumped RLC", "boundary", bnd("Lumped RLC"),
                             tip="Lumped RLC boundary on the selected sheet"))
        no_pl += [(b, NO_PLANAR_PARTS) for b in parts]

        # ---- Connectors ---------------------------------------------------------------------
        from ..model import connectors as CN
        self._hf_pages.append(rb.count())
        pg = rb.page("Connectors")
        g = pg.group("Edge Launch")
        g.large("Real Connector", "waveport", lambda: self.connector_at_port(),
                menu=[(f"{it} ...", (lambda it=it: self.connector_at_port(it))) for it in CN.INTERFACES],
                tip="Simulate with Real Connector: put an edge-launch connector of the library (SMA, 2.92 mm, "
                    "2.4 mm) with its footprint at the selected lumped port at a board edge")
        g = pg.group("Simulate As")
        g.large("Ideal Port", "nonmodel", lambda: self.connector_mode("Ideal"),
                tip="Solve the lumped ports; the connectors are hidden, outside the model (selected connectors, "
                    "or all)")
        g.large("Transition", "chip", lambda: self.connector_mode("Transition"),
                tip="Keep the lumped ports in 3D and cascade a solved 3D model of the connector-to-board "
                    "transition in a circuit design (selected connectors, or all)")
        no_pl.append((g.large("Full 3D", "cylinder", lambda: self.connector_mode("3D"),
                              tip="Solve the connectors and their footprints with the board, fed by a wave port on "
                                  "the coax with a PEC cap behind it (selected connectors, or all)"),
                      "Not possible with Planar MoM: a connector is a 3D body. Use Ideal Port or Transition"))
        g.large("Flatten", "group", lambda: self.connector_flatten(),
                tip="Make the selected connectors plain geometry of the design and delete their lumped ports")
        g = pg.group("Transition")
        g.large("Optimize Launch", "wizard", lambda: self.connector_optimize(),
                tip="Optimization of pad, gap and taper for return loss in the small transition design")
        g.small("Apply Optimized Footprint", None, lambda: self.connector_pull(),
                tip="Take the footprint of the transition design (after its optimization) into the connector")
        g.small("Open Transition Design", None, lambda: self.connector_open_transition())
        g.small("Open Cascade", None, lambda: self.connector_open_cascade(),
                tip="The circuit design with the transition models in front of the lumped ports")

        # ---- Results -----------------------------------------------------------------------
        pg = rb.page("Results")
        self._variation_group(pg)
        g = pg.group("Reports")
        hf_rb.append(g)
        b = g.large("Create Report", "rect_plot", None, menu=[])
        rm = b.menu() or QMenu(b)
        b.setMenu(rm)
        b.setPopupMode(b.ToolButtonPopupMode.InstantPopup)
        rm.aboutToShow.connect(lambda rm=rm: self._fill_report_menu(rm))
        g = pg.group("Solution Data")
        g.large("Solution Data", "soldata", lambda: self.solution_data())
        hf_rb.append(g.large("Tuning", "variables", lambda: self.derivative_tuning(),
                             tip="Derivative Tuning: move design variables with sliders and see the S-parameters "
                                 "follow live"))
        hf_rb.append(g.large("Touchstone", "export", lambda: self.export_touchstone()))
        g = pg.group("Fields")
        st_rb.append(g.large("Voltage", "field", lambda: self.plot_fields("Voltage"),
                             tip="Plot the electric potential V"))
        pl_rb.append(g.large("Mag Jsurf", "field", lambda: self.plot_fields("Mag_Jsurf"),
                             tip="Plot the surface current on the metal"))
        no_ms.append(g.large("Mag E", "field", lambda: self.plot_fields("Mag_E")))
        no_ms.append(g.small("Vector E", "field_vec", lambda: self.plot_fields("Vector_E")))
        self._volume_buttons = no_ms[-2:]      # greyed out in a planar design without E and H
        ms_rb.append(g.large("Mag B", "field", lambda: self.plot_fields("Mag_B"), tip="Plot the flux density |B|"))
        ms_rb.append(g.small("Vector B", "field_vec", lambda: self.plot_fields("Vector_B")))
        ms_rb.append(g.small("Mag H", "field_h", lambda: self.plot_fields("Mag_H")))
        hf_rb.append(g.small("Mag H", "field_h", lambda: self.plot_fields("Mag_H")))
        self._volume_buttons.append(hf_rb[-1])
        st_rb.append(g.small("Mag D", "field_h", lambda: self.plot_fields("Mag_D")))
        es_only.append(st_rb[-1])
        st_rb.append(g.small("Mag J", "field_h", lambda: self.plot_fields("Mag_J")))
        dc_only.append(st_rb[-1])
        b = g.small("More", "field", menu=[])
        b.menu().aboutToShow.connect(lambda mm=b.menu(): self._fill_plot_fields(mm))
        hf_rb.append(g.small("Animate", "animate", self.toggle_animation))
        g.small("Modify Plot", "variables", lambda: self._on_current_plot(self.modify_field_plot))
        g.small("Attributes", "options", lambda: self._on_current_plot(self.field_plot_attributes))
        g.small("Clear", "clear", self.clear_overlays)
        no_pl.append((g.small("Plot Mesh", "plot_mesh", lambda: self.plot_mesh()), NO_PLANAR_MESH))
        g.large("Calculator", "calculator", lambda: self.fields_calculator(),
                tip="Fields Calculator: equations of E, H and J in the Equations tab")
        rb.setCurrentIndex(2)
        self._sync_static_ui()

    def _desktop_page(self, rb, circuit: bool) -> None:
        """The Desktop page of the 3D and the circuit ribbon: project, edit, design, import/export and the tools
        (Options, Materials, Design Wizard, Help). Only the import/export group and the selection properties differ
        with the kind of design."""
        pg = rb.page("Desktop")
        g = pg.group("Project")
        g.large("Save", "save", self.a_save)
        g.small("New", "new", self.a_new)
        g.small("Open", "open", self.a_open)
        g.small("Save As", "saveas", self.a_saveas)
        g = pg.group("Edit")
        g.small("Undo", "undo", self.a_undo)
        g.small("Redo", "redo", self.a_redo)
        if circuit:
            g.small("Delete", "delete", self.circuit.delete_selected, tip="Delete the selected parts and wires (Del)")
        else:
            g.small("Delete", "delete", self.a_delete)
        g.small("Copy", "copy", self.a_copy)
        g.small("Paste", "paste", self.a_paste)
        if not circuit:                 # the parts of a schematic are edited in the Properties dock
            g.small("Properties", "variables", self.a_props)
        g = pg.group("Design")
        g.large("Insert Design", "design", self.insert_design)
        g.small("Copy Design", "copy", self.copy_design)
        g.small("Project Variables", "variables", lambda: self.edit_variables(True))
        g.small("Design Properties", "variables", lambda: self.edit_variables(False))
        g = pg.group("Import / Export")
        if circuit:
            g.small("Import 3D Designs", "import", self._circuit_import_designs,
                    tip="The 3D designs of another project file (.hzn) as blocks of the schematic")
            g.small("Export Touchstone", "export", lambda: self.export_touchstone(),
                    tip="S-parameters of a solved sweep as a Touchstone file (.sNp)")
        else:
            g.small("Import Geometry", "import", self.import_geometry)
            g.small("Import PCB", "import", self.import_pcb)
            g.small("Import GDS", "import", lambda: self.import_gds(),
                    tip="A cell of the layout of a photonic chip (GDSII, OASIS) as a design with ports")
            g.small("Export 3D View", "screenshot", self.export_3d_view,
                    tip="The 3D view as PNG, PDF, SVG or EPS, for example in the column width of an IEEE paper")
            g.small("Export STEP", "export", self.export_step)
            g.small("Export Script", "export", self.export_script)
            g.small("Export Gerber", "export", self.export_gerber)
            g.small("Export GDS", "export", self.export_gds, tip="The bodies from above as the layers of a chip layout (GDSII, OASIS)")
        g = pg.group("Tools")
        g.large("Options", "options", self.options)
        g.large("Materials", "material", self.edit_materials)
        g.large("Design Wizard", "wizard", self.design_wizard,
                tip="Couplers, dividers, matching networks, filters and antennas from a specification: circuit, 3D "
                    "design and a multi-fidelity optimization")
        g.large("AI Chat", "ai_chat", self.toggle_ai_chat,
                tip="Chat with an AI agent about this project (experimental). Off until you switch it on here; the "
                    "first click asks once")
        g.large("Help", "help", self.show_help, menu=[("Property Help (F1)", self.show_help),
                                                      ("Feature Overview", self.show_feature_matrix)])

    def _circuit_ribbon(self, t) -> None:
        """The ribbon of circuit designs: schematic editing, the parts by category, analysis and results. It
        replaces the 3D ribbon while a circuit design is active."""
        from .circuit_editor import component_icon
        from .ribbon import Ribbon
        from ..model import circuit as CK
        rb = self.circuit_ribbon = Ribbon(self)
        self._ribbon_circuit_action = t.addWidget(rb)
        self._ribbon_circuit_action.setVisible(False)
        ed = self.circuit

        def place(k):
            return lambda: (ed.set_mode("place", k), ed.view.setFocus())

        def part(g, k, large=False):
            info = CK.TYPES[k]
            fn = g.large if large else g.small
            return fn(info.label, component_icon(k), place(k), tip=f"{info.label}: {info.help}")

        # ---- Desktop
        self._desktop_page(rb, circuit=True)

        # ---- Schematic
        pg = rb.page("Schematic")
        self._editor_switch(pg)
        g = pg.group("Edit")
        g.large("Select", "sel_object", lambda: ed.set_mode("select"), tip="Select and move parts (Esc)")
        g.large("Wire", "polyline", lambda: (ed.set_mode("wire"), ed.view.setFocus()),
                tip="Draw a wire: click the corners, a click on a pin or wire ends it (W)")
        g.small("Rotate", "rotate", ed.rotate_selected, tip="Rotate the selected parts by 90 degrees (R)")
        g.small("Mirror", "mirror", ed.mirror_selected, tip="Mirror the selected parts top-bottom (M)")
        g.small("Delete", "delete", ed.delete_selected, tip="Delete the selected parts and wires (Del)")
        g = pg.group("Connect")
        part(g, "GND", True)
        part(g, "PORT", True)
        part(g, "LABEL", True)
        g = pg.group("View")
        g.large("Fit All", "fit", ed.fit_all, tip="Show the whole schematic (F)")
        g.small("Zoom In", "zoom", lambda: ed.zoom(1.25))
        g.small("Zoom Out", "zoom", lambda: ed.zoom(0.8))

        # ---- Lumped Elements
        pg = rb.page("Lumped Elements")
        g = pg.group("Components")
        for k in ("R", "L", "C"):
            part(g, k, True)
        g = pg.group("Networks")
        for k in ("SRLC", "PRLC"):
            part(g, k, True)
        part(g, "ATTEN", True)
        g = pg.group("Bias")
        part(g, "DCBLOCK", True)
        part(g, "DCFEED", True)
        g = pg.group("Measured")
        g.large("Touchstone", component_icon("SNP"), place("SNP"), tip="N-port from a Touchstone file (.sNp)")

        # ---- Transmission Lines
        pg = rb.page("Transmission Lines")
        g = pg.group("Microstrip")
        part(g, "SUBST", True)
        part(g, "MLIN", True)
        part(g, "MCLIN", True)
        part(g, "MLOC")
        part(g, "MLSC")
        g = pg.group("Line Model")
        self._full_wave = g.small("Full Wave", "validate", self._toggle_full_wave, checkable=True,
                                  tip="Microstrip and coplanar lines from a full-wave solve of their cross-section "
                                      "(port mode solver) with the substrate and widths of the schematic, at a few "
                                      "frequencies up to the highest sweep frequency; the length is applied in the "
                                      "circuit. Solved once per cross-section and cached. Off: closed-form models")
        g = pg.group("Discontinuities")
        self._auto_junctions = g.small("Automatic", "validate", self._toggle_auto_junctions, checkable=True,
                                       tip="Find corners, steps, tees and crosses where microstrip lines meet and "
                                           "model them (marked with a diamond). Off: the lines meet at an ideal "
                                           "node unless a junction part is placed")
        part(g, "MTEE", True)
        part(g, "MCROSS", True)
        part(g, "MCORN")
        part(g, "MMBEND")
        part(g, "MCURVE")
        part(g, "MSTEP")
        part(g, "MGAP")
        g = pg.group("Other")
        part(g, "CPWLIN", True)
        part(g, "MVIA", True)
        part(g, "SLIN", True)
        part(g, "COAX", True)
        # no substrate: impedance and electrical length only (first designs, textbook circuits)
        g = pg.group("Ideal (TEM)")
        part(g, "TLIN", True)
        part(g, "TLOC")
        part(g, "TLSC")

        # ---- Photonics: guided light (hertzon/solver/photonics.py)
        pg = rb.page("Photonics")
        g = pg.group("Waveguides")
        part(g, "WGUIDE", True)
        part(g, "PHASE", True)
        g = pg.group("Splitters")
        part(g, "DCOUPLER", True)
        part(g, "YSPLIT", True)
        g = pg.group("Fibre")
        part(g, "GCOUPLER", True)

        # ---- Nonlinear: Hertzon's schematic and linear network; ngspice gives the bias point and the device
        # small-signal admittances, circuitRF the harmonic balance (see hertzon/solver/nonlinear.py)
        pg = rb.page("Nonlinear")
        g = pg.group("Devices")
        part(g, "DEVICE", True)
        part(g, "SPICELIB", True)
        g = pg.group("Bias")
        part(g, "VDC", True)
        part(g, "IDC", True)

        # ---- Data
        pg = rb.page("Data")
        g = pg.group("S-Parameters")
        g.large("Touchstone", component_icon("SNP"), place("SNP"), tip="N-port from a Touchstone file (.sNp)")
        b = g.large("3D Design", component_icon("EM"), None, menu=[],
                    tip="S-parameters of a 3D design of this project as a block (or drag the design from the "
                        "Project Manager into the schematic). From Project File copies the 3D designs of another "
                        "Hertzon project (also by dragging the .hzn file into the schematic)")
        m3 = b.menu()

        def fill3d(m=m3):
            m.clear()
            for d in self.doc.project.designs:
                if getattr(d, "kind", "3d") == "3d":
                    m.addAction(d.name, lambda n=d.name: ed.add_em_block(n, *[int(v) for v in self._schem_center()]))
            if m.isEmpty():
                m.addAction("(no 3D design in the project)").setEnabled(False)
            m.addSeparator()
            m.addAction("From Project File...", self._circuit_import_designs)
        m3.aboutToShow.connect(fill3d)

        # ---- Simulation
        pg = rb.page("Simulation")
        g = pg.group("Analysis")
        g.large("Sweep", "freq_sweep", self._edit_circuit_sweep, tip="Frequency sweep of the S-parameter analysis")
        g.small("Add Sweep", "freq_sweep", lambda: self.des.setups and self.add_sweep(self.des.setups[0].name))
        g = pg.group("Variables")
        g.large("Design Variables", "variables", lambda: self.edit_variables(False))
        g.large("Optimization", "variables", self.add_optimization,
                tip="Optimize design variables on goals (e.g. a filter mask): every evaluation is a circuit "
                    "analysis of milliseconds, so thousands of designs take seconds. Then Create 3D Layout")
        g.large("Tuning", "variables", lambda: self.derivative_tuning(),
                tip="Tune variables and part values with sliders: the circuit is solved again on every move and "
                    "the reports follow live (#728)")
        g = pg.group("Analyze")
        g.large("Analyze", "analyze", self.analyze_all)
        self._editor_switch(pg)
        g = pg.group("3D Layout")
        g.large("Create 3D Layout", "design", self.circuit_to_layout,
                tip="A new 3D design with the physical layout of the schematic: substrate, traces, vias, lumped "
                    "parts and ports, every dimension a design variable. 3D design blocks are built in with their "
                    "geometry, turned and moved so that the lines attach at their ports")

        def layout_button(label, icon, fn, tip, item):
            b = g.large(label, icon, lambda: fn(None), menu=[], tip=tip)
            m = b.menu()

            def fill(m=m):
                m.clear()
                for n in self._layouts():
                    m.addAction(item.format(n), lambda n=n: fn(n))
                if m.isEmpty():
                    m.addAction("(no 3D layout of this schematic)").setEnabled(False)
            m.aboutToShow.connect(fill)
        layout_button("Update 3D Layout", "layout_fwd", self.circuit_to_existing_layout,
                      "Schematic → 3D: rebuild the 3D layout from the schematic as it is now (parts added, "
                      "removed or exchanged, new values); its setups and reports stay. A click takes the newest "
                      "layout, the arrow chooses one", "Rebuild {} from the Schematic")
        layout_button("Update Schematic", "layout_back", self.layout_to_circuit,
                      "3D → schematic: copy the dimensions changed in the 3D layout (design variables, and sizes "
                      "edited on the objects) back into the schematic. A click takes the newest layout, the "
                      "arrow chooses one", "Copy Dimensions of {}")
        layout_button("Board Circuit", "design", self.layout_board_circuit,
                      "3D → schematic with the devices: a new circuit design with the solved 3D layout as a block "
                      "(one port per pad of every transistor or IC) and the devices, DC sources and power ports "
                      "connected pin by pin to their ports, with the setups of this schematic (ngspice, harmonic "
                      "balance). A click takes the newest layout, the arrow chooses one", "Board Circuit of {}")
        g = pg.group("3D Design")
        g.small("Sync with 3D", "layout_back", self.circuit_sync_3d,
                tip="For a circuit made by Create Circuit: what differs from its 3D design (variables, dimensions, "
                    "elements), each taken in the direction you choose; a changed topology recognizes the circuit "
                    "again, its variables and corrections stay")
        g.small("Calibrate to 3D", "validate", self.circuit_calibrate_3d,
                tip="For a circuit made by Create Circuit: fit correction factors (Cal_L on the line lengths, Cal_W "
                    "on the widths, optionally Cal_Er on the permittivity) to the solved S-parameters of its 3D "
                    "design. The dimension variables stay the physical sizes, so tuning keeps the correction")

        # ---- Results
        pg = rb.page("Results")
        g = pg.group("Reports")
        g.large("Rectangular Plot", "rect_plot", lambda: self.create_report("Rectangular"))
        g.large("Smith Chart", "rect_plot", lambda: self.create_report("Smith Chart"))
        g.small("Data Table", "soldata", lambda: self.create_report("Data Table"))
        g = pg.group("Data")
        g.large("Solution Data", "soldata", lambda: self.solution_data())
        g.large("Touchstone", "export", lambda: self.export_touchstone())
        rb.setCurrentIndex(1)

    def _toggle_full_wave(self) -> None:
        from ..model.circuit import LINE_MODEL
        self.doc.checkpoint()
        self.des.settings[LINE_MODEL] = "Full wave" if self._full_wave.isChecked() else "Closed form"
        self.doc.commit("circuit", geometry=False)

    def _toggle_auto_junctions(self) -> None:
        from ..model.circuit import AUTO
        on = self._auto_junctions.isChecked()
        self.doc.checkpoint()
        self.des.settings[AUTO] = "True" if on else "False"
        self.doc.commit("circuit", geometry=False)

    def _schem_center(self) -> tuple[float, float]:
        from .circuit_editor import snap
        v = self.circuit.view
        r = v.mapToScene(v.viewport().rect().center())
        return snap(r.x()), snap(r.y())

    def _edit_circuit_sweep(self) -> None:
        if not self.des.setups:
            self._add_circuit_setup()
        s = self.des.setups[0]
        if not s.sweeps:
            self.add_sweep(s.name)
            return
        self._project_activated(("sweep", s.name, s.sweeps[0].name))

    def _connect(self) -> None:
        d = self.doc
        d.message.connect(self.msgs.add)
        d.titleChanged.connect(self._update_title)
        d.changed.connect(self._on_doc_changed)
        self._note_open_region(False)            # the air box of the opened design: a later change is reported
        d.changed.connect(lambda *_: self._autosave_tick() if self.doc.dirty else None)
        d.selectionChanged.connect(self._on_selection)
        self.view.picked.connect(self._view_picked)
        self.view.contextMenuRequested.connect(self._view_context)
        self.view.doubleClicked.connect(self._view_double)
        self.view.drawFinished.connect(self._draw_finished)
        self.view.drawPhaseChanged.connect(lambda t: self.hint.setText(t or "Ready"))
        self.view.drawPhaseChanged.connect(lambda _t: self.a_enter.setEnabled(
            self.view.draw is not None and self.view.draw.kind == "CreatePolyline"))
        self.view.navModeChanged.connect(self._on_nav_mode)
        self.view.cursorMoved.connect(self._cursor_moved)
        self.view.tabPressed.connect(self._coord_tab)
        self.msgs.messageActivated.connect(self.goto_message)
        self.view.hoverInfo.connect(lambda t: self.view.draw is None and self.hint.setText(t or "Ready"))
        self.model_tree.objectSelected.connect(self._tree_objects)
        self.model_tree.commandSelected.connect(lambda o, i: self.props.show_object(o, i))
        self.model_tree.commandActivated.connect(self.edit_command)
        self.model_tree.contextRequested.connect(self._model_tree_context)
        self.model_tree.csActivated.connect(self.set_working_cs)   # double click: work in this CS (edit: right click)
        from . import props as _props
        _props.ADD_VARIABLE_HOOK = self._add_variable_from_field
        _props.DYNAMIC_CHOICES.update({"Orientation": lambda: self.des.cs_names(),
                                       "CoordinateSystem": lambda: self.des.cs_names(),
                                       "Reference": lambda: self.des.cs_names()})
        self.doc.geometryChanged.connect(self._sync_cs_combo)
        self.props.plotEdited.connect(self._plot_edited)
        self.props.sphereEdited.connect(self._redraw_patterns)
        self.props.emissionEdited.connect(self._emission_edited)
        self.props.patternRequested.connect(self._pattern_requested)
        self.project_tree.itemSelectedData.connect(self._project_selected)
        self.project_tree.itemActivatedData.connect(self._project_activated)
        self.project_tree.contextRequested.connect(self._project_context)
        self.solver.message.connect(self.msgs.add)
        self.solver.progress.connect(self.progress.update_progress)
        self.solver.finished.connect(self._solve_finished)
        self.solver.filesArrived.connect(lambda k: (self._pass_data(k, {}), self._refresh_reports()))
        self.solver.passUpdate.connect(self._pass_finished)
        self.solver.passData.connect(self._pass_data)
        self.solver.started.connect(lambda k: self.project_tree.rebuild())
        self.solver.queueChanged.connect(self._cloud_tick)
        self.progress.abortRequested.connect(self.solver.abort)
        self.progress.set_manager(self.solver)
        from ..solver import farfield_post
        farfield_post.RUN = self.run_post
        from ..solver import lazy_fields
        import threading

        def run_fields(text, fn):    # fields computed on demand: progress window unless already inside one
            if threading.current_thread() is not threading.main_thread():
                return fn(getattr(self, "_post_prog", None))     # inside a post-processing worker already
            if getattr(self, "_post_busy", False):
                # a redraw (adaptive pass, timer) while another computation runs in the worker: the field
                # kernels must not run in two threads at once (numba aborts the whole program)
                raise RuntimeError("Field data is still being computed; show the plot again when it is done")
            import time
            t = time.time()
            res = self.run_post(f"{text} for the plot", fn)
            self.msgs.add("info", f"{text}: {time.time() - t:.1f} s")
            return res
        lazy_fields.RUN = run_fields

    # ==========================================================================================
    # helpers
    # ==========================================================================================
    @property
    def des(self) -> Design:
        return self.doc.design

    def _update_title(self) -> None:
        p = self.doc.project
        name = Path(p.path).name if p.path else p.name
        page = "Schematic" if self._is_circuit() else "3D Modeler"
        self.setWindowTitle(f"Hertzon - {name}{'*' if self.doc.dirty else ''} - {self.doc.design_name} - {page}")
        self.unit_label.setText(f"  {self.des.units}  ")
        self.view.length_unit = (self.des.units, LENGTH_UNITS.get(self.des.units, 1e-3))

    def _is_circuit(self) -> bool:
        return getattr(self.des, "kind", "3d") == "circuit"

    def _sync_design_page(self) -> None:
        """Tab 0 shows the schematic of a circuit design and the 3D modeler of a 3D design."""
        circ = self._is_circuit()
        board = circ and self._board_page
        page = (self.board_editor if board else self.circuit) if circ else self.main_stack.widget(0)
        if self.main_stack.currentWidget() is not page:
            self.main_stack.setCurrentWidget(page)
        self.tabs.setTabText(0, ("Board" if board else "Schematic") if circ else "3D Modeler")
        self._sync_editor_switch(board)
        if self._ribbon_circuit_action.isVisible() != circ:
            self._ribbon_circuit_action.setVisible(circ)
            self._ribbon_3d_action.setVisible(not circ)
        self._sync_static_ui()
        if circ:
            from ..model.circuit import AUTO
            self._auto_junctions.setChecked(self.des.settings.get(AUTO, "True") != "False")
            from ..model.circuit import LINE_MODEL
            self._full_wave.setChecked(self.des.settings.get(LINE_MODEL, "Closed form") == "Full wave")
            if board:
                self.board_editor.rebuild()
            else:
                self.circuit.rebuild()

    def _sync_static_ui(self) -> None:
        """An electrostatic design shows its own boundaries, excitations and field quantities in the ribbon and
        the Simulation menu, without the high-frequency ones (ports, sweeps, far field, S-parameter results)."""
        static = schema.is_static(self.des)
        dc = schema.is_dc(self.des)
        ms = schema.is_magnetostatic(self.des)
        planar = schema.is_planar(self.des)
        no_volume = F.quantity_reason(self.des, "Mag_E")
        shown = (static, dc, ms, planar, no_volume)
        if getattr(self, "_static_shown", None) == shown:
            return
        self._static_shown = shown
        for w in getattr(self, "_hf_ribbon", []):
            (w.show_group if hasattr(w, "show_group") else w.setVisible)(not static)
        for w in getattr(self, "_static_ribbon", []):
            (w.show_group if hasattr(w, "show_group") else w.setVisible)(static and not ms)
        for w in getattr(self, "_ms_ribbon", []):
            (w.show_group if hasattr(w, "show_group") else w.setVisible)(ms)
        for w in getattr(self, "_no_ms", []):
            w.setVisible(not ms)
        for w in getattr(self, "_es_only", []):
            w.setVisible(static and not dc and not ms)
        for w in getattr(self, "_dc_only", []):
            w.setVisible(dc)
        for a in getattr(self, "_hf_only", []):
            a.setVisible(not static)
        for w in getattr(self, "_planar_ribbon", []):
            w.setVisible(planar)
        for item, reason in [(i, r if planar else "") for i, r in getattr(self, "_no_planar", [])] + \
                [(b, no_volume) for b in getattr(self, "_volume_buttons", [])]:
            tip = item.property("own_tip")
            if tip is None:
                tip = item.toolTip()
                item.setProperty("own_tip", tip)
            item.setEnabled(not reason)
            item.setToolTip(reason or tip)
        for m, family in getattr(self, "_more_menus", []):
            for a in m.actions():
                why = schema.planar_reason(self.des, family, a.text())
                a.setEnabled(not why)
                a.setToolTip(why or a.text())
            m.setToolTipsVisible(planar)
        for i in getattr(self, "_hf_pages", []):
            try:
                self.ribbon.setTabVisible(i, not static)
            except Exception:  # noqa: BLE001
                pass

    def _editor_switch(self, pg) -> None:
        """Circuit ribbon: the group that switches tab 0 between the schematic and its board (both checkable,
        the one shown is checked)."""
        if not hasattr(self, "_editor_buttons"):
            self._editor_buttons = []
        g = pg.group("Editor")
        sch = g.large("Schematic", "resistor", lambda: self.show_board(False), tip="Show the schematic of this circuit")
        brd = g.large("Board Layout", "chip", lambda: self.show_board(True),
                      tip="The board of this schematic in 2D: the parts on their footprints, drag them and turn them "
                          "(R), lock them (L), type their position, see the open connections (ratsnest), draw "
                          "tracks. Create 3D Layout then builds the board as it is placed here")
        for b in (sch, brd):
            b.setCheckable(True)
        self._editor_buttons.append((sch, brd))

    def _sync_editor_switch(self, board: bool) -> None:
        for sch, brd in getattr(self, "_editor_buttons", []):
            sch.setChecked(not board)
            brd.setChecked(board)

    def show_board(self, on: bool) -> None:
        """Circuit > Simulation > Board Layout: switch tab 0 between the schematic and its board."""
        if on and not self._is_circuit():
            return
        self._board_page = on
        self.tabs.setCurrentIndex(0)
        self._sync_design_page()
        if on:
            self.board_editor.fit_all()

    def _on_doc_changed(self, what: str) -> None:
        self._sync_design_page()
        self._props_follow_doc()
        self._update_title()
        self._update_sel_buttons()                 # a sheet may have become a solid (Thicken, Sweep)
        self._sync_overlays()
        self._follow_helper_plots()
        self.props.follow_plots()
        if what == "all":
            QTimer.singleShot(0, self._redraw_changed_plots)
        if what in ("variables", "all", "model", "results"):
            self._follow_variation()
        if what in ("analysis", "all"):            # parametric setups added, removed or renamed (#701)
            for w in list(getattr(self, "report_tabs", {}).values()):
                try:
                    w.update_families()
                except Exception:  # noqa: BLE001
                    pass
        self._note_open_region(what in ("analysis", "settings", "boundaries", "excitations"))
        if what in ("attributes",):
            self.view.restyle_all()
            self.model_tree.rebuild()
        tgt = getattr(self.props, "target", None)
        if what == "excitations" and tgt and tgt[0] == "excitation":
            try:                                   # live k / Eo arrows while editing the plane wave
                self.view.show_assignments([self.des.assignment(tgt[1])])
            except KeyError:
                pass

    def _note_open_region(self, say: bool = True) -> None:
        """Say when a sweep change resized the automatic open region (switched on, or a lower start): the
        model changed, the setup is shown outdated and the next analysis adapts the mesh again."""
        from ..solver.keys import open_region_frequency
        seen = self.__dict__.setdefault("_open_region_f", {})
        for st in self.des.setups:
            try:
                f = open_region_frequency(self.doc.project, self.des, st)
            except Exception:  # noqa: BLE001
                continue
            key = (id(self.doc.project), self.des.name, st.name)
            if say and key in seen and seen[key] != f:
                where = (f"the lowest sweep frequency, {f / 1e9:.4g} GHz" if f is not None
                         else "the solution frequency")
                self.msgs.add("warning", f"{st.name}: the air box (automatic open region) was adapted to {where}; "
                                         f"analyze {st.name} again (the adaptive mesh is computed anew)")
            seen[key] = f

    def _update_sel_buttons(self) -> None:
        on = bool(self.doc.selection)
        for b in getattr(self, "_sel_buttons", []):
            b.setEnabled(on)
        # only solids take a material: sheets get a boundary (Finite Conductivity, Impedance, ...)
        solids, others = material_targets(self.doc, self.doc.selected_objects())
        tip = "Assign a material to the selected solids"
        if others and not solids:
            tip = "Sheets and lines have no material: assign a boundary (Finite Conductivity, Impedance, ...)"
        elif others:
            tip += " (selected sheets and lines are skipped)"
        a = getattr(self, "a_material", None)
        if a is not None:
            a.setEnabled(bool(solids))
            a.setToolTip(tip)
        for b in getattr(self, "_mat_buttons", []):
            b.setEnabled(bool(solids))
            b.setToolTip(tip)

    def _mat_popup(self, orig):
        def show():
            self._fill_mat_combo()
            orig()
        return show

    def _mat_chosen(self, text: str) -> None:
        if text != LIBRARY_ENTRY:
            self.new_material = text or "vacuum"
            return
        cur = self.new_material
        name = MaterialList(self.doc, self).pick(cur)
        self.new_material = name or cur
        self.mat_combo.blockSignals(True)
        if self.mat_combo.findText(self.new_material) < 0:
            self.mat_combo.insertItem(0, self.new_material)
        self.mat_combo.setCurrentText(self.new_material)
        self.mat_combo.blockSignals(False)

    def _fill_mat_combo(self) -> None:
        """Material list of the ribbon: the materials of the project and "Material Library..." for all others,
        the material for new objects selected (it stays even if the list cannot be read)."""
        cb = self.mat_combo
        cur = cb.currentText() or self.new_material
        try:
            names = self.doc.project.used_material_names()
        except Exception:  # noqa: BLE001
            names = []
        if cur not in names:
            names.insert(0, cur)
        cb.blockSignals(True)
        try:
            cb.clear()
            cb.addItems(names)
            cb.insertSeparator(cb.count())
            cb.addItem(LIBRARY_ENTRY)
            cb.setCurrentIndex(max(0, cb.findText(cur)))
        finally:
            cb.blockSignals(False)

    def _apply_new_material(self, o) -> None:
        if o.dim == 3 and self.new_material != "vacuum":
            from model.materials import default_color
            o.material = self.new_material
            o.color = default_color(self.new_material)

    # ---- coordinate systems (Modeler > Coordinate System) ----------------------------------
    def _sync_cs_combo(self) -> None:
        c = getattr(self, "cs_combo", None)
        if c is None:
            return
        c.blockSignals(True)
        c.clear()
        c.addItems(self.des.cs_names())
        c.setCurrentText(self.des.working_cs)
        c.blockSignals(False)

    def _cs_changed(self) -> None:
        self.view.refresh_cs()
        self.view.request_render()
        self.model_tree.rebuild()
        self._sync_cs_combo()

    def _add_variable_from_field(self, name: str, value: str) -> None:
        """a name typed into a value field becomes a design variable (Add Variable dialog)."""
        self.doc.checkpoint()
        self.des.variables[name] = value
        self.msgs.add("info", f"Added design variable {name} = {value}")
        self.doc.commit("variables")

    def set_working_cs(self, name: str) -> None:
        if name not in self.des.cs_names():
            return
        self.des.working_cs = name
        self.doc.dirty = True
        self._cs_changed()
        from PySide6.QtWidgets import QTreeWidgetItemIterator
        from .trees import ROLE
        it = QTreeWidgetItemIterator(self.model_tree)
        while it.value():                         # the new working CS is the selected item in the tree
            if it.value().data(0, ROLE) == ("cs", name):
                self.model_tree.blockSignals(True)
                self.model_tree.setCurrentItem(it.value())
                self.model_tree.blockSignals(False)
                break
            it += 1
        self.msgs.add("info", f"Working coordinate system: {name}")

    def _cs_dialog(self, title: str, name: str, reference: str, values: dict, kind: str = "Relative"):
        from .props import PropertyGrid
        from PySide6.QtWidgets import QLineEdit, QFormLayout
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        lay = QVBoxLayout(dlg)
        form = QFormLayout()
        ed = QLineEdit(name)
        ref = QComboBox()
        ref.addItems([n for n in self.des.cs_names() if n != name])
        ref.setCurrentText(reference)
        form.addRow("Name", ed)
        form.addRow("Reference CS", ref)
        lay.addLayout(form)
        grid = PropertyGrid()
        vals = dict(values)
        grid.set(schema.COORDINATE_SYSTEM, vals, self.doc.evaluator())
        lay.addWidget(grid)
        lay.addWidget(QLabel(f"Lengths in {self.des.units}. {kind} coordinate system: origin and axes are "
                             "given in the reference CS."))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        dlg.resize(460, 380)
        if dlg.exec() != QDialog.Accepted:
            return None
        return ed.text().strip(), ref.currentText(), vals

    def _check_cs(self, cs) -> bool:
        from ..model import coordsys
        try:
            coordsys.frame(self.des, cs.name, self.doc.evaluator())
            return True
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Coordinate System", f"Invalid coordinate system: {e}")
            return False

    def create_object_cs(self) -> None:
        from ..model.design import CoordSys
        objs = self.doc.selected_objects()
        if len(objs) != 1 or objs[0] not in self.doc.tess:
            QMessageBox.information(self, "Object CS", "Select exactly one object first.")
            return
        c = np.asarray(self.doc.tess[objs[0]].points, float)
        c = clean_point((c.min(axis=0) + c.max(axis=0)) / 2, self.des.units) / LENGTH_UNITS[self.des.units]
        k = 1
        while f"ObjectCS{k}" in self.des.cs_names():
            k += 1
        self.doc.checkpoint()
        cs = CoordSys(f"ObjectCS{k}", "Object", "Global")
        cs.props.update(Origin=",".join(f"{a:.6g}" for a in c), Object=objs[0])
        self.des.coord_systems.append(cs)
        self.des.working_cs = cs.name
        self.doc.dirty = True
        self._cs_changed()
        self.msgs.add("info", f"Created {cs.name} at the center of {objs[0]} (working coordinate system)")

    def create_relative_cs(self, kind: str = "Both") -> None:
        from ..model.design import CoordSys
        k = 1
        while f"RelativeCS{k}" in self.des.cs_names():
            k += 1
        name = f"RelativeCS{k}"
        r = self._cs_dialog(f"Create Relative Coordinate System ({kind})", name, self.des.working_cs,
                            schema.defaults(schema.COORDINATE_SYSTEM))
        if r is None:
            return
        nm, ref, vals = r
        if not nm or nm in self.des.cs_names():
            QMessageBox.warning(self, "Coordinate System", f"Name '{nm}' is empty or already used")
            return
        self.doc.checkpoint()
        cs = CoordSys(nm, "Relative", ref)
        cs.props.update(vals)
        self.des.coord_systems.append(cs)
        if not self._check_cs(cs):
            self.des.coord_systems.remove(cs)
            return
        self.des.working_cs = nm          # a new coordinate system becomes the working CS
        self.doc.dirty = True
        self._cs_changed()
        self.msgs.add("info", f"Created {nm} (working coordinate system)")

    def _cs_drawn(self, kind: str, P: list) -> None:
        """Relative CS from clicked points; the points are in the working CS, which is the reference."""
        from ..model.design import CoordSys
        z = np.zeros(3)
        if kind == "CSOffset":
            o, x, y = P[0], np.array([1.0, 0, 0]), np.array([0, 1.0, 0])
        elif kind == "CSRotated":
            o, x, y = z, P[0], P[1]
        else:
            o, x, y = P[0], P[1] - P[0], P[2] - P[0]
        if kind != "CSOffset":
            if np.linalg.norm(x) < 1e-15 or np.linalg.norm(np.cross(x, y)) < 1e-12 * max(np.linalg.norm(x) ** 2, 1e-30):
                self.msgs.add("error", "Coordinate system: the X axis point and the XY plane point must not be "
                              "collinear with the origin")
                return
        k = 1
        while f"RelativeCS{k}" in self.des.cs_names():
            k += 1
        self.doc.checkpoint()
        cs = CoordSys(f"RelativeCS{k}", "Relative", self.des.working_cs)
        cs.props.update(schema.defaults(schema.COORDINATE_SYSTEM))
        if kind == "CSOffset":
            cs.props.update(Origin=self._pt(o))
        else:
            cs.props.update(Origin=self._pt(o), XAxis=self._pt(x), YPoint=self._pt(y))
        self.des.coord_systems.append(cs)
        if not self._check_cs(cs):
            self.des.coord_systems.remove(cs)
            return
        self.des.working_cs = cs.name
        self.doc.dirty = True
        self._cs_changed()
        self.msgs.add("info", f"Created {cs.name} (working coordinate system)")

    def create_face_cs(self) -> None:
        from ..model.design import CoordSys
        sel = self.doc.selection
        if self.doc.selection_mode != "face" or len(sel) != 1 or sel[0].index < 0:
            QMessageBox.information(self, "Face CS", "Select exactly one face first (face selection mode, F).")
            self.set_mode("face")
            return
        t = self.doc.tess.get(sel[0].obj)
        fi = sel[0].index
        if t is None or fi >= len(t.face_center):
            return
        c = np.asarray(t.face_center[fi], float)
        nrm = np.asarray(t.face_normal[fi], float)
        nrm = nrm / (np.linalg.norm(nrm) or 1.0)
        x = np.array([1.0, 0, 0]) if abs(nrm[0]) < 0.9 else np.array([0, 1.0, 0])
        x = x - (x @ nrm) * nrm
        x /= np.linalg.norm(x)
        y = np.cross(nrm, x)
        s = LENGTH_UNITS[self.des.units]
        name = "FaceCS1"
        k = 1
        while name in self.des.cs_names():
            k += 1
            name = f"FaceCS{k}"
        f = lambda v: ",".join(f"{a:.6g}" for a in v)  # noqa: E731
        self.doc.checkpoint()
        cs = CoordSys(name, "Face", "Global")
        cs.props.update(Mode="Axis/Position", Origin=f(clean_point(c, self.des.units) / s), XAxis=f(x), YPoint=f(y))
        cs.props["Face"] = f"{sel[0].obj}:{fi}"
        self.des.coord_systems.append(cs)
        self.des.working_cs = name
        self.doc.dirty = True
        self._cs_changed()
        self.msgs.add("info", f"Created {name} on {sel[0].obj} face {fi} (working coordinate system)")

    def edit_cs(self, name: str) -> None:
        if name == "Global":
            return
        cs = self.des.cs(name)
        r = self._cs_dialog(f"Coordinate System: {name}", name, cs.reference, cs.props, cs.kind)
        if r is None:
            return
        nm, ref, vals = r
        if nm != name and (not nm or nm in self.des.cs_names()):
            QMessageBox.warning(self, "Coordinate System", f"Name '{nm}' is empty or already used")
            return
        self.doc.checkpoint()
        old = (cs.name, cs.reference, dict(cs.props))
        cs.reference, cs.props = ref, vals
        if nm != name:
            cs.name = nm
            for o in self.des.objects:
                if o.orientation == name:
                    o.orientation = nm
            for c in self.des.coord_systems:
                if c.reference == name:
                    c.reference = nm
            for sp in self.des.spheres:
                if sp.props.get("CoordinateSystem") == name:
                    sp.props["CoordinateSystem"] = nm
            for o in self.des.objects:
                for c in o.history:
                    if c.props.get("CoordinateSystem") == name:
                        c.props["CoordinateSystem"] = nm
            if self.des.working_cs == name:
                self.des.working_cs = nm
        if not self._check_cs(cs):
            cs.name, cs.reference, cs.props = old
            return
        self.doc.commit("model")
        self._cs_changed()

    def delete_cs(self, name: str) -> None:
        users = [o.name for o in self.des.objects if o.orientation == name] + \
                [c.name for c in self.des.coord_systems if c.reference == name] + \
                [sp.name for sp in self.des.spheres if sp.props.get("CoordinateSystem") == name] + \
                [o.name for o in self.des.objects if any(c.props.get("CoordinateSystem") == name for c in o.history)]
        if users:
            QMessageBox.warning(self, "Delete Coordinate System",
                                f"{name} is used by: {', '.join(users[:8])}. Change those first.")
            return
        self.doc.checkpoint()
        self.des.coord_systems = [c for c in self.des.coord_systems if c.name != name]
        if self.des.working_cs == name:
            self.des.working_cs = "Global"
        self.doc.dirty = True
        self._cs_changed()

    def cut_selection(self) -> None:
        self.a_copy.trigger()
        self.a_delete.trigger()

    def show_only_selected(self) -> None:
        sel = set(self.doc.selected_objects())
        if not sel:
            return
        for o in self.des.objects:
            o.visible = o.name in sel
        self.doc.dirty = True
        self.view.restyle_all()
        self.model_tree.rebuild()

    def toggle_overlays(self) -> None:
        acts = [a for L in self.view.overlay_actors.values() for a in L]
        if not acts:
            return
        on = not acts[0].GetVisibility()
        for a in acts:
            a.SetVisibility(on)
        self.view.request_render()

    def hide_all(self) -> None:
        for o in self.des.objects:
            o.visible = False
        self.view.restyle_all()
        self.model_tree.rebuild()

    def _cam(self):
        return self.view.plotter.renderer.GetActiveCamera()

    def _cam_zoom(self, f: float) -> None:
        w, h = self.view.plotter.renderer.GetSize()
        self.view.zoom_at_cursor(f, (w // 2, h // 2))
        self.view.request_render()

    def _cam_pan(self, dx: int, dy: int) -> None:
        import numpy as _np
        cam = self._cam()
        fp, pos = _np.array(cam.GetFocalPoint()), _np.array(cam.GetPosition())
        up = _np.array(cam.GetViewUp())
        right = _np.cross(fp - pos, up)
        right /= _np.linalg.norm(right) or 1.0
        d = (cam.GetParallelScale() if cam.GetParallelProjection() else _np.linalg.norm(fp - pos) * 0.4) * 0.2
        sh = (dx * right + dy * up) * d
        cam.SetFocalPoint(*(fp + sh))
        cam.SetPosition(*(pos + sh))
        self.view.request_render()

    def _cam_rot(self, az: float, el: float) -> None:
        cam = self._cam()
        cam.Azimuth(az)
        cam.Elevation(el)
        cam.OrthogonalizeViewUp()
        self.view.plotter.renderer.ResetCameraClippingRange()
        self.view.request_render()

    def _on_selection(self) -> None:
        self._update_sel_buttons()
        sel = self.doc.selection
        mode = self.doc.selection_mode
        self.mode_label.setText(f"  {mode.capitalize()} mode  ")
        if mode == "object" and len(sel) == 1:
            self.props.show_object(sel[0].obj)
        elif sel or self._props_shows_model():
            # Properties shows only what is selected: several objects, faces or edges have no properties
            # there, and a deselected object goes out of the panel
            self.props.clear()
        if not sel:
            self.hint.setText("Ready")
            return
        txt = ", ".join(f"{s.obj}" + ("" if s.index < 0 else f" {mode} {s.index}") for s in sel[:6])
        if len(sel) > 6:
            txt += f" ... ({len(sel)} items)"
        if mode == "face" and len(sel) == 1:
            t = self.doc.tess.get(sel[0].obj)
            if t is not None and sel[0].index < len(t.face_area):
                s = LENGTH_UNITS[self.des.units]
                c = clean_point(t.face_center[sel[0].index], self.des.units)
                txt += (f"   area {t.face_area[sel[0].index] / s ** 2:.6g} {self.des.units}²,"
                        f" center ({c[0] / s:.4g}, {c[1] / s:.4g}, {c[2] / s:.4g})")
        self.hint.setText("Selected: " + txt)

    def _props_shows_model(self) -> bool:
        """Properties shows an object of the model (not a project item: setup, boundary, design...)."""
        tgt = self.props.target
        return tgt is None or tgt[0] in ("object", "component")

    def _props_follow_doc(self) -> None:
        """Properties empty when what it shows no longer exists (deleted, renamed, another design)."""
        tgt = self.props.target
        if not tgt:
            return
        des = self.des
        try:
            if tgt[0] == "object":
                gone = not des.has_obj(tgt[1])
            elif tgt[0] in ("boundary", "excitation", "meshop", "mesh"):
                gone = tgt[1] not in {a.name for a in des.boundaries + des.excitations + des.mesh_ops}
            elif tgt[0] == "setup":
                gone = tgt[1] not in {x.name for x in des.setups}
            elif tgt[0] == "sweep":
                gone = not any(x.name == tgt[1] and any(w.name == tgt[2] for w in x.sweeps) for x in des.setups)
            elif tgt[0] == "design":
                gone = tgt[1] != des.name
            elif tgt[0] == "component":
                gone = not any(c.name == tgt[1] for c in des.components)
            elif tgt[0] == "fieldplot":
                gone = not any(p.name == tgt[1] for p in des.field_plots)
            elif tgt[0] == "sphere":
                gone = not any(s.name == tgt[1] for s in des.spheres)
            elif tgt[0] == "emission":
                gone = not any(e.name == tgt[1] for e in des.emissions)
            else:
                gone = False
        except Exception:  # noqa: BLE001
            gone = False
        if gone:
            self.props.clear()

    def _tree_objects(self, names: list, add: bool) -> None:
        self.set_mode("object")
        # the tree lists the members of a group: a member picked there is selected on its own
        self.doc.select([Pick(n) for n in names], add, whole_groups=False)

    def set_mode(self, mode: str) -> None:
        self.a_mode[mode].setChecked(True)
        self.doc.set_selection_mode(mode)
        self.mode_label.setText(f"  {mode.capitalize()} mode  ")

    def _fmt(self, v: float) -> str:
        return f"{clean_length(v, self.des.units) / LENGTH_UNITS[self.des.units]:.6g}"

    def _pt(self, p) -> str:
        return ",".join(self._fmt(x) for x in p)

    def _materials(self) -> list[str]:
        return MaterialList(self.doc, self)

    def _on_nav_mode(self, mode: str) -> None:
        for k, b in getattr(self, "_nav_btns", {}).items():
            b.setChecked(k == mode)
        self.hint.setText({"rotate": "Rotate: drag with the left mouse, Escape ends",
                           "pan": "Pan: drag with the left mouse, Escape ends"}.get(mode, "Ready"))

    def _escape(self) -> None:
        if self._is_circuit():                     # schematic: Escape always ends drawing and placing
            self.circuit.cancel()
            return
        if self.view.nav_mode:
            self.view.set_nav_mode("")
            return
        self.view.reset_interaction()
        if self.view.draw is not None:
            self.view.cancel_draw()
        else:
            self.doc.select([])

    def _view_picked(self, picks: list, add: bool) -> None:
        """A click (or a drag rectangle) in the model view. A boundary, excitation or mesh operation selected in
        the Project Manager is deselected first, so its highlighted faces go away (a click into an empty part
        of the view only does that)."""
        tree = self.project_tree
        items = [it for it in tree.selectedItems()
                 if isinstance(it.data(0, TREE_ROLE), tuple)
                 and it.data(0, TREE_ROLE)[0] in ("boundary", "excitation", "meshop")]
        if items:
            tree.clearSelection()           # emits None: the highlight of the assignment goes
        elif not add and tree.selectedItems():
            tree.clearSelection()           # a setup, sweep or design picked before is no longer the selection
        if not picks and not add:
            self.props.clear()              # nothing selected: Properties is empty
        self.doc.select(picks, add)

    def _view_double(self, picks: list) -> None:
        """A double click on a body in the model view opens its properties, like a double click in the model tree."""
        if self.doc.selection_mode == "object" and len(picks) == 1 and self.des.has_obj(picks[0].obj):
            self.edit_object_dialog(picks[0].obj)

    def _enter(self) -> None:
        if QApplication.focusWidget() in (self.cx, self.cy, self.cz):
            # Return in a coordinate field of the status bar enters the typed point, also while a polyline is
            # drawn (the window-wide Return shortcut "Finish" took the key there and ended the line instead)
            self._coord_entered()
            return
        if self.view.draw is not None and self.view.draw.kind == "CreatePolyline":
            self.view.finish_polyline()

    def _toggle_edit_new(self, v: bool) -> None:
        self.edit_new_primitives = v
        self.settings.setValue("edit_new_primitives", v)

    def _fill_solve_on(self) -> None:
        """Status bar: This computer / the remote computer / the cloud / Set up ..."""
        box = getattr(self, "solve_on", None)
        if box is None:
            return
        s = self.settings
        addr = self._remote_label()
        box.blockSignals(True)
        box.clear()
        box.addItem("This computer", "local")
        if addr:
            box.addItem(addr, "remote")
        from ..remote import keystore
        from ..remote.cloud import providers
        get = keystore.getter(s)
        if providers.configured(get):
            prov = providers.current(get)
            stype = getattr(self, "cloud_type", "") or providers.placement(get, prov)[0]
            box.addItem(f"{providers.SHORT[prov]} ({stype}{', own server' if getattr(self, 'cloud_slot', '') else ''})",
                        "cloud")
        box.addItem("Remote computer ..." if not addr else "Other remote computer ...", "setup-remote")
        box.addItem("Cloud ...", "setup-cloud")
        r = self.solver.remote
        from ..remote.cloud import CloudHost
        now = "local" if r is None else ("cloud" if isinstance(r, CloudHost) else "remote")
        box.setCurrentIndex(max(0, box.findData(now)))
        box.blockSignals(False)

    def _solve_on_chosen(self, i: int) -> None:
        what = self.solve_on.itemData(i)
        if what in ("setup-remote", "setup-cloud"):
            self.options(tab="Remote" if what == "setup-remote" else "Cloud")
            self._fill_solve_on()
            return
        self.settings.setValue("remote/enabled", what == "remote")
        self.settings.setValue("cloud/enabled", what == "cloud")
        self.solve_target = None            # the user's choice replaces one an AI assistant made for this window
        self.apply_hpc_settings()
        r = self.solver.remote
        from ..remote.cloud import CloudHost
        self.msgs.add("info", "Analyses run on this computer" if r is None else f"Analyses run on {r.address}"
                      + (" (the server is created with the first analysis and deleted when idle)"
                         if isinstance(r, CloudHost) else ""))

    def _remote_label(self) -> str:
        """The remote computer of Tools > Options > Remote ('' if none): its address, or user@host for SSH."""
        s = self.settings
        if str(s.value("remote/mode", "service") or "service") == "ssh":
            return str(s.value("remote/ssh_target", "") or "").strip()
        return str(s.value("remote/address", "") or "").strip()

    def ssh_session(self):
        """The SSH session of Tools > Options > Remote (kept while its settings do not change, so the tunnel
        is reused)."""
        from ..remote.ssh import DEFAULT_COMMAND, SSHSession
        s = self.settings
        key = (str(s.value("remote/ssh_target", "") or "").strip(), str(s.value("remote/ssh_key", "") or "").strip(),
               str(s.value("remote/ssh_start", "python") or "python"),
               str(s.value("remote/ssh_command", DEFAULT_COMMAND) or DEFAULT_COMMAND).strip())
        old = getattr(self, "_ssh", None)
        if old is not None and old[0] == key:
            return old[1]
        if old is not None:
            old[1].close()
        session = SSHSession(*key)
        self._ssh = (key, session)
        return session

    def options(self, tab: str = "") -> None:
        from .dialogs import OptionsDialog
        dlg = OptionsDialog(self, self)
        if tab:
            from PySide6.QtWidgets import QTabWidget
            tabs = dlg.findChild(QTabWidget)
            for k in range(tabs.count()):
                if tabs.tabText(k) == tab:
                    tabs.setCurrentIndex(k)
        if dlg.exec() == QDialog.Accepted:
            dlg.apply()
            self.msgs.add("info", "Options saved")
            if dlg.restart_for_theme:
                self.offer_restart(dlg.restart_for_theme)

    # ---- restart (a new theme is applied at the start) ------------------------------------------------
    def _busy_with(self) -> str:
        """What closing Hertzon now would stop, as a sentence; "" when nothing runs."""
        if self.solver.busy or self.solver.queue:
            return "An analysis is running"
        bench = getattr(self, "_benchmark", None)
        if bench is not None and bench.proc is not None:
            return "The Solver Benchmark is running"
        if getattr(self, "_sparta_proc", None) is not None:
            return "SPARTA is being installed"
        chat = self._ai_chat_dock.widget() if self._ai_chat_dock is not None else None
        if chat is not None and any(c.busy for c in chat.chats):
            return "The AI chat is answering"
        return ""

    def offer_restart(self, name: str) -> None:
        """Say that the theme is applied at the next start, and offer to restart now."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Information)
        box.setWindowTitle("Theme")
        box.setText(f"The theme '{name}' takes effect after a restart of Hertzon.")
        busy = self._busy_with()
        if busy:
            box.setInformativeText(f"{busy}, so restart Hertzon yourself when it has finished.")
            box.addButton(QMessageBox.Ok)
            box.exec()
            return
        now = box.addButton("Restart Now", QMessageBox.AcceptRole)
        later = box.addButton("Later", QMessageBox.RejectRole)
        box.setDefaultButton(later)
        box.setEscapeButton(later)
        box.exec()
        if box.clickedButton() is now:
            self.restart_hertzon()

    def restart_hertzon(self) -> None:
        """Close Hertzon as the user would (with the question to save) and start it again with its project."""
        if not self.close():            # cancelled in the question to save or about the cloud server
            return
        path = self.doc.project.path
        args = [str(Path(path).resolve())] if path else []
        if "--ai-link" in sys.argv:
            args.append("--ai-link")
        try:
            restart.start(args)
        except OSError as e:
            QMessageBox.warning(None, "Hertzon", f"Hertzon could not be started again: {e}\nPlease start it yourself.")
        QApplication.quit()

    # ---- design variations (solved parametric variations shown without solving again) --------------
    def _variation_group(self, page) -> None:
        """Ribbon group with the design variation: Nominal or a solved parametric variation."""
        from PySide6.QtWidgets import QComboBox, QLabel as _QLabel

        win = self

        class VariationCombo(QComboBox):
            def showPopup(self):            # the list follows the solved variations when it opens
                win._fill_variation_combos()
                super().showPopup()

        g = page.group("Design Variation")
        c = VariationCombo()
        c.setMinimumWidth(240)
        c.setToolTip("Show a solved variation of a parametric setup: the design variables are set to its values, "
                     "geometry, field overlays and reports follow without solving again. Fields need "
                     "'Save fields and mesh' in the parametric setup.")
        c.activated.connect(lambda i, c=c: self._variation_chosen(c.itemData(i)))
        g.widget(_QLabel("Variation:"))
        g.widget(c)
        self.__dict__.setdefault("variation_combos", []).append(c)
        self._fill_variation_combos()

    def _fill_variation_combos(self) -> None:
        from ..solver.parametric import design_variations, variation_label, current_values
        try:
            vs = design_variations(self.doc.project, self.des) if self.doc.project.path else []
        except Exception:  # noqa: BLE001
            vs = []
        cur = current_values(self.doc.project, self.des)
        sel = 0
        items = [("Nominal", None)]
        for ps, texts, _ in vs:
            items.append((f"{ps}: {variation_label(texts)}", (ps, texts)))
            if sel == 0 and all(cur.get(k) == v for k, v in texts.items()):
                sel = len(items) - 1
        for c in getattr(self, "variation_combos", []):
            c.blockSignals(True)
            c.clear()
            for label, data in items:
                c.addItem(label, data)
            c.setCurrentIndex(sel)
            c.setEnabled(len(items) > 1)
            c.blockSignals(False)

    def _variation_chosen(self, data) -> None:
        if data is None:
            self.show_nominal()
        else:
            self.show_variation(*data)

    def show_variation(self, ps: str, texts: dict) -> None:
        """set the design to a solved variation; its solution is shown without solving again."""
        from ..solver.parametric import current_values, variation_label
        cur = current_values(self.doc.project, self.des)
        nominal = getattr(self, "_nominal_vars", None)
        if nominal is None:
            nominal = self._nominal_vars = {}
        for k in texts:
            nominal.setdefault(k, cur.get(k))
        self.apply_variables(texts, f"variation {variation_label(texts)} of {ps}")
        folders = [result_dir(self.doc, s.name) for s in self.des.setups]
        if not self._is_circuit() and not any(          # a circuit has no fields
                list(f.glob("solution_*.npz")) or list(f.glob("fields_*.npz")) for f in folders if f.exists()):
            self.msgs.add("info", f"{ps}: the fields of this variation were not saved; reports work, field "
                                  "overlays need 'Save fields and mesh' (Options tab of the parametric setup)")
        self._fill_variation_combos()

    def _variation_shown(self) -> bool:
        """Is the design set to a solved variation that differs from the nominal values kept for 'Back to Nominal'?"""
        from ..solver.parametric import current_values, design_variations
        nominal, cur = getattr(self, "_nominal_vars", None) or {}, current_values(self.doc.project, self.des)
        return any(cur.get(k) != v for k, v in nominal.items()) and any(
            all(cur.get(k) == v for k, v in texts.items()) for _, texts, _ in design_variations(self.doc.project, self.des))

    def show_nominal(self) -> None:
        nominal = getattr(self, "_nominal_vars", None)
        if nominal:
            self._nominal_vars = None
            self.apply_variables({k: v for k, v in nominal.items() if v is not None}, "the nominal values")
        self._nominal_vars = None
        self._fill_variation_combos()

    def _follow_variation(self) -> None:
        """Field overlays and reports follow when the results of the current design come from another folder
        (a variation was chosen, or the variables were set back)."""
        if not self.doc.project.path:
            return
        try:
            dirs = {s.name: result_dir(self.doc, s.name) for s in self.des.setups}
        except Exception:  # noqa: BLE001
            return
        last = getattr(self, "_shown_dirs", None)
        self._shown_dirs = dirs
        if last is None or last == dirs:
            self._fill_variation_combos()
            return
        for name in [n for n in self.view.overlay_actors if any(p.name == n for p in self.des.field_plots)]:
            self.show_field_plot(name, focus=False)
        self._refresh_reports()
        self.project_tree.rebuild()
        self._fill_variation_combos()

    def solver_benchmark(self) -> None:
        """Tools > Solver Benchmark: scaling of the solve time with the cores on this computer."""
        from .benchmark import BenchmarkDialog
        dlg = getattr(self, "_benchmark", None)
        if dlg is None:
            dlg = self._benchmark = BenchmarkDialog(self)
            dlg.setModal(False)
        dlg.show()
        dlg.raise_()

    def apply_hpc_settings(self) -> None:
        self.solver.cores = int(self.settings.value("hpc/cores", 0))
        self.solver.sweep_workers = int(self.settings.value("hpc/sweep_workers", 2))
        try:                    # the remote service of this computer uses the same HPC settings
            from ..remote import local
            local.write_hpc(self.solver.cores, self.solver.sweep_workers)
        except Exception:  # noqa: BLE001
            pass
        was_cloud = self._cloud_in_use()
        self.solver.remote = None
        s = self.settings
        addr = self._remote_label()
        from ..remote import keystore
        from ..remote.cloud import providers
        get = keystore.getter(s)
        configured = providers.configured(get)
        self.solver.requeue_lost = s.value("cloud/requeue_lost", False, type=bool)
        self.solver.cloud_off_hint = ("A cloud server is set up but switched off: choose it in the status bar "
                                      "(Solve on) to solve there." if configured else "")
        # where this window solves: its own choice (set by an AI assistant, see ai_link "cloud"), else the setting
        target = getattr(self, "solve_target", None) or (
            "cloud" if s.value("cloud/enabled", False, type=bool) else
            "remote" if s.value("remote/enabled", False, type=bool) else "local")
        if target == "cloud" and configured:
            from ..remote.cloud import CloudHost
            self.solver.remote = CloudHost(self.cloud_session())
        elif target == "remote" and addr:
            from ..remote.client import RemoteError, RemoteHost
            if str(s.value("remote/mode", "service") or "service") == "ssh":
                from ..remote.ssh import SSHHost
                try:
                    self.solver.remote = SSHHost(self.ssh_session())
                except RemoteError as ex:           # an invalid user@host
                    self.msgs.add("error", str(ex))
            else:
                self.solver.remote = RemoteHost(addr, keystore.get(s, "remote/token"))
        self._fill_solve_on()
        if was_cloud and not self._cloud_in_use():
            self.msgs.add("warning", "Cloud solving is off: analyses run " + (
                f"on {self.solver.remote.address}" if self.solver.remote is not None else "on this computer"))
        self._cloud_tick()

    def cloud_session(self):
        """The cloud session of the settings in Tools > Options > Cloud (kept while they do not change, so
        its server and SSH tunnel are reused)."""
        from ..remote import keystore
        from ..remote.cloud import CloudSession, providers
        s = self.settings
        get = keystore.getter(s)
        prov = providers.current(get)
        stype, loc = providers.placement(get, prov)
        stype = getattr(self, "cloud_type", "") or stype          # this window's own server type (ai_link "cloud")
        slot = getattr(self, "cloud_slot", "")                    # its own server (ai_link "cloud"), "" shared
        key = (prov, providers.credentials(get, prov), stype, loc,
               float(s.value("cloud/idle_min", 30)), float(s.value("cloud/contact_h", 48)),
               float(s.value("cloud/quiet_h", 2)), slot)
        old = getattr(self, "_cloud", None)
        if old is not None and old[0] == key:
            return old[1]
        if old is not None:
            old[1].tunnel.close()
            old[1].leases.drop(self._cloud_owner())
        session = CloudSession(providers.make(prov, key[1], key[3]), key[2], key[3], idle_min=key[4],
                               contact_h=key[5], quiet_h=key[6], slot=slot)
        self._cloud = (key, session)
        return session

    def _restore_settings(self) -> None:
        s = self.settings
        self.apply_hpc_settings()
        geo, state = s.value("window/geometry"), s.value("window/state")
        if geo is not None:
            self.restoreGeometry(geo)
        if state is not None:
            self.restoreState(state)
        q = s.value("modeler/display_quality", "normal")
        if q in ("coarse", "normal", "fine"):
            self.doc.display_quality = q
        v = self.view
        v.grid_plane = {"ZX": "XZ"}.get(s.value("grid/plane", v.grid_plane), s.value("grid/plane", v.grid_plane))
        sp = float(s.value("grid/spacing", 0) or 0)
        v.grid_spacing = sp if sp > 0 else None
        v.show_grid = s.value("grid/show", v.show_grid, type=bool)
        from .viewer import SNAP_MODES, SNAP_MODES_V1
        modes = s.value("snap/modes", None)
        if modes is not None:
            if isinstance(modes, str):
                modes = [m for m in modes.split(",") if m]
            v.snap_modes = {m for m in modes if m in SNAP_MODES}
            # modes added since the settings were saved start on (On Edge, #702)
            known = s.value("snap/known", None)
            known = [m for m in known.split(",") if m] if isinstance(known, str) else \
                (list(known) if known is not None else list(SNAP_MODES_V1))
            v.snap_modes |= {m for m in SNAP_MODES if m not in known}
        elif not s.value("grid/snap_vertices", True, type=bool):
            v.snap_modes = {"grid"}
        v.snap_tolerance = int(s.value("snap/tolerance", v.snap_tolerance))
        self.set_drawing_plane(v.grid_plane)
        self.set_movement_mode(s.value("modeler/movement_mode", "3D"))
        self.a_emlog.setChecked(s.value("general/emerge_log", False, type=bool))

    def _save_window_settings(self) -> None:
        s = self.settings
        s.setValue("window/geometry", self.saveGeometry())
        s.setValue("window/state", self.saveState())
        v = self.view
        s.setValue("grid/plane", v.grid_plane)
        s.setValue("grid/spacing", v.grid_spacing or 0.0)
        s.setValue("grid/show", v.show_grid)
        s.setValue("snap/modes", ",".join(sorted(v.snap_modes)))
        s.setValue("snap/known", ",".join(SNAP_MODES))
        s.setValue("snap/tolerance", int(v.snap_tolerance))
        s.sync()

    def _toggle_emlog(self, v: bool) -> None:
        self.settings.setValue("general/emerge_log", v)
        self.solver.show_emerge_log = v
        self.msgs.show_debug = v

    # ==========================================================================================
    # file
    # ==========================================================================================
    def maybe_save(self) -> bool:
        if not self.doc.dirty:
            return True
        r = QMessageBox.question(self, "Hertzon", "Save changes to the project?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Cancel:
            return False
        if r == QMessageBox.Save:
            return self.file_save()
        return True

    # the design open in each project file when it was last closed (#703), for projects closed without saving
    OPEN_DESIGNS_KEY = "projects/open_designs"
    OPEN_DESIGNS_MAX = 50

    def _open_designs(self) -> dict:
        try:
            d = json.loads(self.settings.value(self.OPEN_DESIGNS_KEY, "{}") or "{}")
            return d if isinstance(d, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    def _remember_open_design(self) -> None:
        """Keep the open design of the current project file in the settings (newest last, at most 50 files)."""
        import time
        p = self.doc.project
        if not p.path or len(p.designs) < 2:
            return
        d = self._open_designs()
        key = str(Path(p.path).resolve())
        d.pop(key, None)
        d[key] = [self.doc.design_name, time.time()]
        while len(d) > self.OPEN_DESIGNS_MAX:
            d.pop(next(iter(d)))
        self.settings.setValue(self.OPEN_DESIGNS_KEY, json.dumps(d))

    def _design_to_open(self, proj: Project, path: str) -> str:
        """The design to show when the project file is opened: the one open when it was last closed here, unless
        the file was saved after that (also elsewhere), then the one saved with it; the first one if it's gone."""
        names = [x.name for x in proj.designs]
        name = proj.open_design
        try:
            seen = self._open_designs().get(str(Path(path).resolve()))
            if seen and seen[0] in names and float(seen[1]) >= Path(path).stat().st_mtime - 1.0:
                name = seen[0]
        except Exception:  # noqa: BLE001
            pass
        return name if name in names else names[0]

    def _save_project(self, path) -> None:
        self.doc.project.open_design = self.doc.design_name
        self.doc.project.save(path)

    def set_project(self, project: Project) -> None:
        self._remember_open_design()
        self.doc.project = project
        names = [d.name for d in project.designs]
        self.doc.design_name = project.open_design if project.open_design in names else names[0]
        self.doc.undo_stack.clear()
        self.doc.redo_stack.clear()
        self.doc.selection = []
        self.doc.cache.clear()
        self.doc.design_caches.clear()
        self.doc.dirty = False
        self._close_reports()
        self.view.clear_overlays()
        self.view._first_fit = True
        self.doc.rebuild()
        self.doc.changed.emit("all")
        self._update_title()
        if self._ai_chat_dock is not None:          # the chats of the new project (Project.hzai next to it)
            self._ai_chat_dock.widget().load_project()

    def file_new(self) -> None:
        """File > New: the start page asks what to simulate (3D FEM or Circuit, solution type)."""
        if self.maybe_save():
            self.start_page()

    def file_close(self) -> bool:
        """File > Close: asks to save changes, then an empty untitled project in the units of the options."""
        if not self.maybe_save():
            return False
        self._drop_autosave()
        self.set_project(self._empty_project())
        self.project_tree.rebuild()
        return True

    def _empty_project(self, units: str | None = None, name: str = "") -> Project:
        p = Project()
        if name:
            p.name = name
        for d in p.designs:
            d.units = units or self.settings.value("modeler/default_units", d.units)
        return p

    def start_page(self) -> None:
        """The start page of File > New and of the program start. Cancel keeps the current project; at the
        start that is the empty project Hertzon opens with."""
        from .start_page import StartPageDialog
        dlg = StartPageDialog(self, "new", self.settings, recent=self.settings.value("recent", [], type=list),
                              examples=example_projects(),
                              default_units=self.settings.value("modeler/default_units", "mm"))
        if dlg.exec() != QDialog.Accepted or dlg.choice is None:
            return
        c = dlg.choice
        if c.action in ("open", "example"):
            self.file_open(c.path, as_copy=c.action == "example")
            return
        p = self._empty_project(c.units, c.name)
        if c.action == "create":
            p.designs[0].kind = c.kind
            p.designs[0].settings["SolutionType"] = c.solution_type
            if c.kind == "circuit":
                p.designs[0].setups.append(circuit_setup())
            elif schema.is_static(p.designs[0]):
                p.designs[0].setups.append(Setup("Setup1", props=schema.defaults(schema.static_setup(p.designs[0]))))
        self.set_project(p)
        if c.action == "template":
            before = list(p.designs)
            {"patch": self.antenna_patch, "wizard": self.design_wizard}.get(c.template, self.filter_hairpin)()
            if len(p.designs) > 1 and not before[0].objects:
                # the template replaces the empty first design of the new project
                p.designs.remove(before[0])
                self.doc.undo_stack.clear()
                self.doc.commit("all", geometry=False)
                self.doc.dirty = False
                self._update_title()

    def file_open(self, path: str | None = None, as_copy: bool = False) -> None:
        """Open a project; as_copy opens it untitled (examples), so saving asks for a new file."""
        if not self.maybe_save():
            return
        if not path:
            from . import file_folders
            path, _ = QFileDialog.getOpenFileName(self, "Open Project", file_folders.open_dir(self.settings),
                                                  FILE_FILTER)
        if not path:
            return
        auto = Path(path + ".auto")
        load_from = path
        if not as_copy and auto.exists() and auto.stat().st_mtime > Path(path).stat().st_mtime:
            r = QMessageBox.question(self, "Autosave",
                                     f"An autosave of {Path(path).name} is newer than the project file "
                                     "(Hertzon was not closed normally).\n\nOpen the autosaved version?",
                                     QMessageBox.Yes | QMessageBox.No)
            if r == QMessageBox.Yes:
                load_from = str(auto)
        from PySide6.QtWidgets import QApplication, QProgressDialog
        from ..kernel import occ as K
        prog = QProgressDialog(f"Opening {Path(path).name} ...", "", 0, 0, self)
        prog.setWindowTitle("Open Project")
        prog.setCancelButton(None)
        prog.setWindowModality(Qt.WindowModal)
        prog.setMinimumDuration(400)

        import threading
        state = {"text": None}

        def on_prog(frac: float, text: str) -> None:
            if threading.current_thread() is not threading.main_thread():
                state["text"] = text       # Qt only from the GUI thread
                return
            prog.setLabelText(f"Opening {Path(path).name} ...\n{text}")
            QApplication.processEvents()

        def run_heavy(fn) -> None:
            # build/tessellate in a worker thread, the window keeps handling events (no "not responding")
            err = []

            def work():
                try:
                    fn()
                except BaseException as e:  # noqa: BLE001
                    err.append(e)
            def tick():
                if state["text"] is not None:
                    prog.setLabelText(f"Opening {Path(path).name} ...\n{state['text']}")
                    state["text"] = None
            from .busy import wait
            th = threading.Thread(target=work, daemon=True)
            th.start()
            wait(th, tick=tick)             # the window stays alive, the Hertzon symbol pulses at the pointer
            if err:
                raise err[0]
        K.PROGRESS = on_prog
        self.doc.run_heavy = run_heavy
        QApplication.processEvents()
        try:
            try:
                proj = Project.load(load_from)
                proj.path = None if as_copy else path
                if not as_copy:
                    proj.open_design = self._design_to_open(proj, path)
                if not as_copy:              # examples live in the install folder: not remembered
                    from . import file_folders
                    file_folders.remember_project(path, self.settings)
            except Exception as e:  # noqa: BLE001
                QMessageBox.critical(self, "Open", f"Cannot open {path}:\n{e}")
                return
            on_prog(0.0, "Building the geometry ...")
            self.set_project(proj)
        finally:
            K.PROGRESS = None
            self.doc.__dict__.pop("run_heavy", None)
            prog.close()
        if load_from != path:
            self.doc.dirty = True
            self._update_title()
            self.msgs.add("warning", f"Recovered from autosave; save to keep it ({path})")
        if as_copy:
            self.msgs.add("info", f"Opened example {Path(path).stem} as a copy; save it to a folder of your own")
            return
        self._add_recent(path)
        self.msgs.add("info", f"Opened {path}")

    def file_save(self) -> bool:
        if not self.doc.project.path:
            return self.file_save_as()
        self._save_project(self.doc.project.path)
        self._ai_chats_saved()
        self.doc.dirty = False
        self._drop_autosave()
        self._update_title()
        self.project_tree.rebuild()
        self.msgs.add("info", f"Saved {self.doc.project.path}")
        return True

    # ---- autosave, archives (Auto-save after N edits, Save As Archive) ---------------------------
    def _autosave_path(self) -> Path:
        if self.doc.project.path:
            return Path(self.doc.project.path + ".auto")
        from PySide6.QtCore import QStandardPaths
        d = Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation) or Path.home() / ".hertzon")
        d.mkdir(parents=True, exist_ok=True)
        return d / "Untitled.hzn.auto"

    def _autosave_tick(self, *_):
        if not self.settings.value("autosave/enabled", True, type=bool):
            return
        self._edits = getattr(self, "_edits", 0) + 1
        if self._edits < max(1, int(self.settings.value("autosave/edits", 10))):
            return
        self._edits = 0
        try:
            keep = self.doc.project.path           # an autosave copy must not become the project file
            try:
                self._save_project(self._autosave_path())
            finally:
                self.doc.project.path = keep
        except Exception as e:  # noqa: BLE001
            self.msgs.add("warning", f"Autosave failed: {e}")

    def _drop_autosave(self) -> None:
        try:
            self._autosave_path().unlink(missing_ok=True)
        except OSError:
            pass
        self._edits = 0

    def save_archive(self) -> None:
        """Save As Archive: project plus results in one zip file."""
        import zipfile
        if not self.doc.project.path or self.doc.dirty:
            if not self.file_save():
                return
        src = Path(self.doc.project.path)
        path, _ = QFileDialog.getSaveFileName(self, "Save As Archive", str(src.with_suffix(".hznz")),
                                              "Hertzon archive (*.hznz)")
        if not path:
            return
        r = QMessageBox.question(self, "Save As Archive", "Include the solution data (results)?",
                                 QMessageBox.Yes | QMessageBox.No)
        res = src.parent / (src.name + "results")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(src, src.name)
            if r == QMessageBox.Yes and res.exists():
                for f in res.rglob("*"):
                    if f.is_file():
                        z.write(f, str(f.relative_to(src.parent)))
        self.msgs.add("info", f"Archive written: {path}")

    def restore_archive(self) -> None:
        import zipfile
        path, _ = QFileDialog.getOpenFileName(self, "Restore Archive", "", "Hertzon archive (*.hznz)")
        if not path:
            return
        target = QFileDialog.getExistingDirectory(self, "Restore into folder", str(Path(path).parent))
        if not target:
            return
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            bad = [n for n in names if n.startswith("/") or ".." in Path(n).parts]
            if bad:
                QMessageBox.critical(self, "Restore Archive", "The archive contains unsafe paths; not restored.")
                return
            z.extractall(target)
        proj = next((n for n in names if n.endswith(".hzn") and "/" not in n), None)
        if proj:
            self.file_open(str(Path(target) / proj))

    def new_window(self) -> None:
        """A second main window for another project (several projects open)."""
        w = MainWindow()
        w.show()
        self._windows = [x for x in getattr(self, "_windows", []) if x.isVisible()] + [w]

    # ---- keyboard shortcuts ----------------------------------------------------------------------
    def _apply_shortcuts(self) -> None:
        import json as _json
        try:
            custom = _json.loads(self.settings.value("shortcuts", "{}") or "{}")
        except ValueError:
            custom = {}
        for a in self.findChildren(QAction):
            t = a.text().replace("&", "").strip()
            if t in custom:
                a.setShortcut(QKeySequence(custom[t]))

    def edit_shortcuts(self) -> None:
        import json as _json
        from .shortcut_edit import ShortcutEdit
        acts = {}
        for a in self.findChildren(QAction):
            t = a.text().replace("&", "").strip()
            if t and not a.isSeparator() and a.menu() is None and t not in acts:
                acts[t] = a
        dlg = QDialog(self)
        dlg.setWindowTitle("Keyboard Shortcuts")
        lay = QVBoxLayout(dlg)
        flt = QLineEdit()
        flt.setPlaceholderText("Filter commands")
        lay.addWidget(flt)
        tbl = QTableWidget(len(acts), 2)
        tbl.setHorizontalHeaderLabels(["Command", "Shortcut"])
        tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        tbl.setEditTriggers(QTableWidget.NoEditTriggers)   # command names are labels; Enter/Esc go to the dialog
        edits = {}
        for r, (t, a) in enumerate(sorted(acts.items())):
            tbl.setItem(r, 0, QTableWidgetItem(t))
            e = ShortcutEdit(a.shortcut())   # bare Enter = OK, Esc = Cancel
            tbl.setCellWidget(r, 1, e)
            edits[t] = e
        flt.textChanged.connect(lambda q: [tbl.setRowHidden(r, q.lower() not in tbl.item(r, 0).text().lower())
                                           for r in range(tbl.rowCount())])
        lay.addWidget(tbl)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        bb.button(QDialogButtonBox.Ok).setDefault(True)   # Enter in the filter field or table also confirms
        lay.addWidget(bb)
        dlg.resize(560, 600)
        if dlg.exec() != QDialog.Accepted:
            return
        custom = {}
        for t, e in edits.items():
            seq = e.keySequence().toString()
            if seq != acts[t].shortcut().toString():
                acts[t].setShortcut(QKeySequence(seq))
            if seq:
                custom[t] = seq
        self.settings.setValue("shortcuts", _json.dumps(custom))

    # ---- scripting (Tools > Run Script / Record Script, Python console) ---------------------------
    def script_namespace(self) -> dict:
        from ..model import schema as _schema
        from ..model.design import Command as _Command, Assignment as _Assignment, FaceRef as _FaceRef
        return {"app": self, "doc": self.doc, "project": self.doc.project, "des": self.des, "schema": _schema,
                "Command": _Command, "Assignment": _Assignment, "FaceRef": _FaceRef, "np": np,
                "commit": lambda what="model": self.doc.commit(what)}

    def run_script(self, path: str | None = None) -> None:
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Run Script", "", "Python (*.py)")
        if not path:
            return
        self.doc.checkpoint()
        ns = self.script_namespace()
        try:
            exec(compile(Path(path).read_text(encoding="utf-8"), path, "exec"), ns)  # noqa: S102
        except Exception as e:  # noqa: BLE001
            self.msgs.add("error", f"Script {Path(path).name}: {type(e).__name__}: {e}")
        self.doc.commit("all")
        self.msgs.add("info", f"Script {Path(path).name} finished")

    def _make_ai_chat(self):
        """The AI Chat dock (Tools > AI Assistants switches it on; off by default). Docked right, can float."""
        if self._ai_chat_dock is None:
            from .ai_chat import ChatPanel
            panel = ChatPanel(self)
            d = self._dock("AI Chat", panel, Qt.RightDockWidgetArea)
            d.setMinimumWidth(360)
            d.hide()
            d.visibilityChanged.connect(lambda on: (self.a_ai_chat.setChecked(on), on and panel.seen()))
            self._ai_chat_dock = d
            # Project Manager: AI > Claude > the chats of the project, with their status colours
            self.project_tree.ai_chats = panel.tree_data
            panel.chatsChanged.connect(self.project_tree.rebuild)
            self.project_tree.rebuild()
        return self._ai_chat_dock

    def _ai_chats_saved(self) -> None:
        if self._ai_chat_dock is not None:
            self._ai_chat_dock.widget().project_saved()

    def _ai_chat_action(self, what: str, cid: str | None = None) -> None:
        """AI entries of the Project Manager: open, rename, delete a chat, start a new one."""
        self.show_ai_chat(True)
        panel = self._ai_chat_dock.widget()
        if what == "open" and cid:
            panel.open_chat(cid)
        elif what == "new":
            panel.new_chat(cid)
        elif what == "rename" and cid:
            panel.rename_chat(cid)
        elif what == "delete" and cid:
            panel.delete_chat(cid)

    def show_ai_chat(self, on: bool = True) -> None:
        d = self._make_ai_chat()
        d.setVisible(bool(on))
        self.a_ai_chat.setChecked(bool(on))
        if on:
            d.raise_()
            d.widget().input.setFocus()

    def set_ai_chat_enabled(self, on: bool) -> None:
        """Tools > AI Assistants > Show the AI chat: the user's choice, kept from now on."""
        self.settings.setValue("ai/chat_enabled", bool(on))
        self.apply_ai_chat(on)

    def toggle_ai_chat(self, *_):
        """View > AI Chat and the AI Chat button: off by default; the first click asks (highly experimental) and
        switches it on, later clicks show or hide the dock."""
        from .ai_chat import chat_enabled, warned
        if not chat_enabled(self.settings):
            if warned(self.settings, self):
                self.set_ai_chat_enabled(True)
            else:
                self.a_ai_chat.setChecked(False)
            return
        d = self._make_ai_chat()
        self.show_ai_chat(d.isHidden())

    def apply_ai_chat(self, on: bool) -> None:
        if on:
            self.show_ai_chat(True)
        elif self._ai_chat_dock is not None:
            self._ai_chat_dock.widget().shutdown()
            self._ai_chat_dock.hide()
        if self._ai_chat_dock is not None:          # the AI node of the Project Manager only while the chat is on
            self.project_tree.ai_chats = self._ai_chat_dock.widget().tree_data if on else None
            self.project_tree.rebuild()

    def ai_assistants(self) -> None:
        """Tools > AI Assistants: live link for the MCP server and registration with Claude Code, Codex, VS Code."""
        from .ai_link import AiAssistantsDialog
        AiAssistantsDialog(self).exec()

    def show_console(self) -> None:
        from .console import ConsoleDock
        if getattr(self, "console", None) is None:
            self.console = ConsoleDock(self)
            self.addDockWidget(Qt.BottomDockWidgetArea, self.console)
        self.console.show()
        self.console.raise_()

    def toggle_record(self, on: bool) -> None:
        from .console import ScriptRecorder
        if on:
            self.recorder = ScriptRecorder(self.doc)
            self.msgs.add("info", "Recording script: model changes are written as Python")
            return
        rec = getattr(self, "recorder", None)
        self.recorder = None
        if rec is None:
            return
        rec.stop()
        path, _ = QFileDialog.getSaveFileName(self, "Save Recorded Script", "recorded.py", "Python (*.py)")
        if path:
            Path(path).write_text(rec.text(), encoding="utf-8")
            self.msgs.add("info", f"Script saved: {path}")

    def file_save_as(self) -> bool:
        from . import file_folders
        # the folder of the project, else the folder last saved to; never the working (install) folder
        start = file_folders.in_dir(file_folders.save_dir(self.doc.project.path, self.settings),
                                    f"{self.doc.project.name}.hzn")
        path, _ = QFileDialog.getSaveFileName(self, "Save Project As", start, "Hertzon project (*.hzn)")
        if not path:
            return False
        if not path.endswith(".hzn"):
            path += ".hzn"
        self.save_as(path)
        return True

    def save_as(self, path: str) -> None:
        """Save the project as this file (Save As without the dialog)."""
        from . import file_folders
        before, self.doc.project.name = self.doc.project.name, Path(path).stem
        try:
            self._save_project(path)
        except OSError:
            self.doc.project.name = before
            raise
        self._ai_chats_saved()
        file_folders.remember_project(path, self.settings, saved=True)
        self.doc.dirty = False
        self._add_recent(path)
        self._update_title()
        self.project_tree.rebuild()

    def save_untitled(self) -> str:
        """Give a project without a file one, without asking: a free name in the folder Save As would start in."""
        from . import file_folders
        path = file_folders.free_project_path(file_folders.save_dir(None, self.settings), self.doc.project.name)
        self.save_as(path)
        self.msgs.add("info", f"Saved the new project as {path} (File > Save As for another place)")
        return path

    def _fill_examples(self) -> None:
        self.example_menu.clear()
        for p in example_projects():
            self.example_menu.addAction(p.stem, lambda _=False, p=p: self.file_open(str(p), as_copy=True))
        self.example_menu.addSeparator()
        for p in sorted(EXAMPLES_DIR.glob("*.kicad_pcb")):
            self.example_menu.addAction(f"{p.stem} (KiCad board, to import)...", lambda _=False, p=p: self.import_example(p))
        for p in sorted(EXAMPLES_DIR.glob("*.gds")):
            self.example_menu.addAction(f"{p.stem} (GDS layout, to import)...", lambda _=False, p=p: self.import_example(p))
        if self.example_menu.isEmpty():
            self.example_menu.addAction("(no examples installed)").setEnabled(False)

    def import_example(self, path: Path) -> None:
        """A shipped board or chip layout: the import with this file, in a new project of its name."""
        if self.file_close():
            self.doc.project.name = path.stem
            self._update_title()
            self.project_tree.rebuild()
            if path.suffix == ".gds":
                self.import_gds(str(path))
            else:
                self.import_pcb([str(path)])

    def _fill_recent(self) -> None:
        self.recent_menu.clear()
        for p in self.settings.value("recent", [], type=list)[:10]:
            self.recent_menu.addAction(p, lambda _=False, p=p: self.file_open(p))

    def _add_recent(self, path: str) -> None:
        rec = [p for p in self.settings.value("recent", [], type=list) if p != path]
        self.settings.setValue("recent", [path] + rec[:9])
        self._fill_recent()

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        if not self._shown:                   # the status bar only hides its text for a message once it is visible
            self._shown = True
            self._first_start_note()

    def closeEvent(self, ev) -> None:
        if self.doc.busy:                     # the model is being built (gui.busy): close when it is done
            ev.ignore()
            return
        if self.maybe_save():
            cloud = self._cloud_close_decision()
            if cloud is None:
                ev.ignore()
                return
            self._save_window_settings()
            self._remember_open_design()
            self._cloud_timer.stop()
            if self.solver.busy:
                self.solver.abort()
            self._release_cloud(cloud)
            if getattr(self, "_ssh", None) is not None:
                self._ssh[1].close()            # the SSH tunnel; the service there keeps running
            self._drop_autosave()
            if self._ai_chat_dock is not None:
                self._ai_chat_dock.widget().shutdown()
            from .local_ai import shutdown as local_ai_shutdown
            local_ai_shutdown(self)
            self.ai_link.stop()
            ev.accept()
        else:
            ev.ignore()

    # ---- the cloud server: lease of this window, costs, closing ---------------------------------------
    def _cloud_owner(self) -> str:
        return f"{os.getpid()}-{id(self):x}"

    def _cloud_in_use(self) -> bool:
        from ..remote.cloud import CloudHost
        return isinstance(getattr(getattr(self, "solver", None), "remote", None), CloudHost)

    def _cloud_jobs(self) -> int:
        """Analyses of this window that run or wait for the cloud server."""
        if not self._cloud_in_use():
            return 0
        from PySide6.QtCore import QProcess
        sv = self.solver
        running = 1 if (sv.proc is not None and not isinstance(sv.proc, QProcess)) or sv._downloading else 0
        return running + len(sv.queue)

    def _cloud_tick(self) -> None:
        """Every minute and when analyses start or end: this window's lease on the cloud server (so another
        window that closes does not delete it) and the costs in the status bar."""
        cloud = getattr(self, "_cloud", None)
        label = getattr(self, "cloud_cost", None)
        if not self._cloud_in_use() or cloud is None:
            if cloud is not None:
                cloud[1].leases.drop(self._cloud_owner())
            if label is not None:
                label.setVisible(False)
            return
        session = cloud[1]
        try:
            session.leases.hold(self._cloud_owner(), self._cloud_jobs(), self.windowTitle()[:80])
        except OSError:
            pass
        if label is None:
            return
        st = session.state()
        if not st:
            p = session._price if session._price and session._price.get("hourly") else None
            label.setText("No cloud server running" + (f" ({p['hourly']:.3f} {p.get('currency', 'EUR')}/h when "
                                                        "created)" if p else ""))
            label.setToolTip("The first analysis creates the server")
            label.setVisible(True)
            if session._price is None:
                import threading
                threading.Thread(target=session.price, daemon=True).start()      # shown at the next tick
            return
        c = session.cost(st)
        hours = c.get("hours", 0.0)
        text = f"{st.get('name')} ({st.get('type')})"
        if c.get("hourly"):
            cur = c.get("currency", "EUR")
            text += f": {c['hourly']:.3f} {cur}/h, so far {c['cost']:.2f} {cur}"
        else:
            text += f": running {hours:.1f} h (price: see the provider)"
        label.setText(text)
        label.setToolTip(f"Cloud server {st.get('name')}, {st.get('type')} in {st.get('location')}, running for "
                         f"{hours:.1f} h. Prices from the provider's API at creation (incl. VAT at Hetzner);\n"
                         "Hetzner bills every started hour, the others by the second or minute. The server is "
                         "deleted when the last Hertzon window that uses it closes, or when it is idle.")
        label.setVisible(True)

    def _cloud_close_decision(self):
        """Before this window closes: what happens to the cloud server. None: do not close; False: nothing to
        do; "keep": leave it (other windows use it, or the user keeps it); "delete": delete it."""
        cloud = getattr(self, "_cloud", None)
        if cloud is None:
            return False
        session = cloud[1]
        st = session.state()
        if not st:
            return False
        try:
            others = session.leases.others(self._cloud_owner())
        except OSError:
            others = []
        if others:
            return "keep"                       # another window (also of another Hertzon process) uses it
        mine = self._cloud_jobs()
        theirs = 0
        if session.tunnel.alive():
            try:
                from ..remote.client import RemoteHost
                info = RemoteHost(f"127.0.0.1:{session.tunnel.port}", st["token"], timeout=5).info()
                theirs = max(0, (1 if info.get("busy") else 0) + int(info.get("queued", 0) or 0) - mine)
            except Exception:  # noqa: BLE001
                theirs = 0
        if not mine and not theirs:
            return "delete"
        idle = float(self.settings.value("cloud/idle_min", 30))
        parts = []
        if mine:
            parts.append(f"{mine} analysis(es) of this window (closing the window aborts them)")
        if theirs:
            parts.append(f"{theirs} other analysis(es)")
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Cloud Server")
        box.setText(f"The cloud server {st.get('name')} still has " + " and ".join(parts) + ".")
        box.setInformativeText("Delete the server now (analyses running there are lost), or keep it: it then "
                               f"deletes itself after {idle:.0f} minutes without work, and costs until then.")
        delete = box.addButton("Delete Server", QMessageBox.DestructiveRole)
        keep = box.addButton("Keep Server", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(keep)
        box.exec()
        if box.clickedButton() is delete:
            return "delete"
        if box.clickedButton() is keep:
            return "keep"
        return None

    def _release_cloud(self, decision) -> None:
        """The window closes: give up its lease; delete the server when DECISION says so (the last user)."""
        cloud = getattr(self, "_cloud", None)
        if cloud is None:
            return
        session = cloud[1]
        session.leases.drop(self._cloud_owner())
        if decision != "delete":
            if decision == "keep" and session.state():
                session.tunnel.close()
                session.log.add("kept", id=session.state().get("id"), name=session.state().get("name"),
                                reason="a Hertzon window closed; the server stays (used by another window, or "
                                       "kept by the user)")
            return
        import threading
        done = threading.Event()

        def run():
            try:
                session.delete(reason="the last Hertzon window that used it closed")
            except Exception:  # noqa: BLE001
                pass                    # the server's watchdog deletes it when idle
            done.set()
        threading.Thread(target=run, daemon=True).start()
        done.wait(15)

    def import_geometry(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import", "", "CAD (*.step *.stp *.iges *.igs *.brep *.stl);;STL (*.stl)")
        if not path:
            return
        import gmsh
        from ..kernel import occ as K
        simp = 0
        if path.lower().endswith(".stl"):
            simp = self._ask_stl_simplify(path)
            if simp is None:
                return
        from ..solver import scaling
        ev = scaling.enlarged(self.des, self.doc.evaluator())
        K.ensure_gmsh("hertzon_import_probe")
        gmsh.model.remove()
        gmsh.model.add("hertzon_import_probe")
        try:
            if path.lower().endswith(".stl"):
                # STL: faceted solids, one per connected shell; coordinates in model units
                # only count the shells here; the solids are built once by the model rebuild below
                bodies = K.import_stl(path, ev.unit_scale, count_only=True, simplify=simp)
            else:
                # through the CAD cache (#697): a STEP/IGES file is translated once here, and the build below reads
                # the BREP it leaves (it translated the file a second time before)
                bodies = K.import_cad(path, ev.unit_scale, ev.enlarged)
            gmsh.model.occ.synchronize()
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Import", f"Import failed:\n{e}")
            return
        self.doc.checkpoint()
        base = Path(path).stem
        from PySide6.QtWidgets import QApplication, QProgressDialog
        self.statusBar().showMessage(f"Importing {Path(path).name} ({len(bodies)} bodies) ...")
        prog = QProgressDialog(f"Importing {Path(path).name} ...", "", 0, 100 * max(1, len(bodies)) + 1, self)
        prog.setWindowTitle("Import")
        prog.setCancelButton(None)
        prog.setWindowModality(Qt.WindowModal)
        prog.setMinimumDuration(0)
        prog.setValue(0)
        body = [0]

        import threading
        state = {"frac": 0.0, "text": ""}

        def show() -> None:
            prog.setValue(min(prog.maximum() - 1, 100 * body[0] + int(99 * state["frac"])))
            prog.setLabelText(f"{Path(path).name}: body {min(body[0] + 1, len(bodies))}/{len(bodies)}\n{state['text']}")

        def on_prog(frac: float, text: str) -> None:
            if frac == 0 and state["frac"] > 0:
                body[0] += 1
            state["frac"], state["text"] = frac, text
            # the build runs in the rebuild's worker thread (gui.busy): Qt only from the window's thread, where the
            # runner keeps the events going and the timer below shows the progress
            if threading.current_thread() is threading.main_thread():
                show()
                QApplication.processEvents()
        from PySide6.QtCore import QTimer as _QTimer
        ticker = _QTimer(prog)
        ticker.timeout.connect(show)
        ticker.start(150)
        K.PROGRESS = on_prog
        QApplication.processEvents()
        for i, (dim, tag) in enumerate(bodies):
            o = self.des.add_object("Import", name=self.des.unique_name(f"{base}_{i + 1}"), File=path, Body=str(i))
            o.history[0].props["Dim"] = str(dim)
            if simp:
                o.history[0].props["Simplify"] = str(simp)
            o.color = "#a0a0c0"
        try:
            self.doc.commit("model")
        finally:
            K.PROGRESS = None
            ticker.stop()
            self.doc.__dict__.pop("run_heavy", None)
            prog.close()
            self.statusBar().clearMessage()
        self.msgs.add("info", f"Imported {len(bodies)} bodies from {path} in {self.doc.last_build_time:.2f} s")
        self.view.fit_all()

    STL_WARN_TRIANGLES = 5000

    def _ask_stl_simplify(self, path: str):
        """Large STL: warn and offer a shape-preserving simplification. Returns the target triangle
        count (0 = keep the original) or None when the import is cancelled."""
        from ..kernel import occ as K
        try:
            V, T = K.read_stl(path)
        except Exception:  # noqa: BLE001
            return 0                               # the import itself reports the error
        n = len(T)
        if n <= self.STL_WARN_TRIANGLES:
            return 0
        try:
            import fast_simplification  # noqa: F401
            have = True
        except Exception:  # noqa: BLE001
            have = False
        from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QSpinBox, QDialogButtonBox, QHBoxLayout
        dlg = QDialog(self)
        dlg.setWindowTitle("Large STL file")
        lay = QVBoxLayout(dlg)
        size = float(np.ptp(V, axis=0).max()) or 1.0
        msg = QLabel(f"<b>{Path(path).name}</b> has <b>{n:,}</b> triangles. Every triangle becomes a CAD face, "
                     "which makes building, opening the project and meshing slow"
                     + (" (more than 40,000 cannot be imported)." if n > 40000 else ".")
                     + "<br><br>Simplify the surface first? Flat and nearly flat regions are merged, edges and "
                     "corners are kept (quadric decimation, fast-simplification).")
        msg.setWordWrap(True)
        lay.addWidget(msg)
        row = QHBoxLayout()
        row.addWidget(QLabel("Target triangles:"))
        spin = QSpinBox()
        spin.setRange(100, max(100, n - 1))
        spin.setSingleStep(500)
        spin.setValue(max(100, min(n - 1, max(2000, n // 4))))
        row.addWidget(spin)
        lay.addLayout(row)
        dev = QLabel("")
        lay.addWidget(dev)
        if not have:
            dev.setText(theme.css("<span style='color:#b35c00'>fast-simplification is not installed "
                        "(.venv\\Scripts\\python -m pip install fast-simplification).</span>"))
            spin.setEnabled(False)

        def update_dev():
            if not have:
                return
            try:
                V2, T2 = K.simplify_stl(V, T, spin.value())
                d = K.stl_deviation(V, T, V2, T2)
                dev.setText(f"Largest shape deviation: {d:.4g} {self.des.units} "
                            f"({100 * d / size:.3g} % of the part size)")
            except Exception as e:  # noqa: BLE001
                dev.setText(f"Preview failed: {e}")
        spin.editingFinished.connect(update_dev)
        update_dev()
        bb = QDialogButtonBox()
        b_simp = bb.addButton("Simplify", QDialogButtonBox.AcceptRole)
        b_keep = bb.addButton("Keep original", QDialogButtonBox.AcceptRole)
        bb.addButton(QDialogButtonBox.Cancel)
        b_simp.setEnabled(have)
        b_keep.setEnabled(n <= 40000)
        choice = {"v": None}
        b_simp.clicked.connect(lambda: (choice.update(v=spin.value()), dlg.accept()))
        b_keep.clicked.connect(lambda: (choice.update(v=0), dlg.accept()))
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        if dlg.exec() != QDialog.Accepted:
            return None
        return choice["v"]

    def export_step(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export STEP", f"{self.des.name}.step", "STEP (*.step)")
        if not path:
            return
        import gmsh
        from ..kernel import occ as K
        from ..solver import scaling
        K.ensure_gmsh("hertzon_export")
        gmsh.model.remove()
        gmsh.model.add("hertzon_export")
        ev = scaling.enlarged(self.des, self.doc.evaluator())
        K.build_design(self.des, ev)
        K.write_step(path, ev.enlarged)
        self.msgs.add("info", f"Exported {path}")

    def edit_stackup(self) -> None:
        """Modeler > PCB Stackup: layers, thicknesses and materials of the board of this design."""
        from .stackup_dialog import StackupDialog
        dlg = StackupDialog(self, self.doc)
        if dlg.exec() != QDialog.Accepted:
            return
        st, mats = dlg.result()
        if st == self.des.stackup and not mats and dlg.substrate is None:
            return
        from ..model import stackup as S
        self.doc.checkpoint()
        self.doc.project.materials.extend(mats)
        # stk_ variables, board coordinate systems and (when asked for or made before) the substrate
        S.apply_to_design(self.doc.project, self.des, st, dlg.substrate)
        self.doc.commit("stackup")

    def import_pcb(self, paths=None) -> None:
        """File > Import PCB: copper, vias, holes and substrate from a KiCad board, an ODB++ job or Gerber files."""
        from .pcb_import_dialog import PcbImportDialog
        dlg = PcbImportDialog(self, self.doc, paths)
        if dlg.exec() != QDialog.Accepted:
            return
        pl, mats = dlg.result()
        from ..pcbimport import board as B
        self.doc.checkpoint()
        self.doc.project.materials.extend(mats)
        try:
            rep = B.build(self.doc.project, self.des, pl)
        except Exception as e:  # noqa: BLE001
            self.doc.discard_last()
            QMessageBox.critical(self, "Import PCB", f"The board cannot be made:\n{e}")
            return
        self.doc.commit("pcb import")
        rep.check_built(dict(getattr(self.doc, "errors", {}) or {}))
        self.msgs.add("info", "PCB import: " + "; ".join(rep.lines[:3]))
        for w in rep.warnings:
            self.msgs.add("warning", f"PCB import: {w}")
        if rep.not_loaded:
            self.msgs.add("warning", "PCB import, not loaded (not simulated): " + "; ".join(rep.not_loaded))
        QMessageBox.information(self, "Import PCB", rep.text())

    def import_gds(self, path=None) -> None:
        """File > Import GDS: a cell of a photonic chip (GDSII, OASIS) as a new design with ports, mesh, setup and reports."""
        from ..gds import model as M
        from .gds_import_dialog import GdsImportDialog
        if not self._layouts("Import GDS"):
            return
        dlg = GdsImportDialog(self, self.doc, path, self.settings)
        if dlg.exec() != QDialog.Accepted:
            return
        self.doc.checkpoint()
        try:
            des, rep = M.insert(self.doc.project, dlg.result(), self.des)
        except Exception as e:  # noqa: BLE001
            self.doc.discard_last()
            QMessageBox.critical(self, "Import GDS", f"The design cannot be made:\n{e}")
            return
        if self.doc.design_name == des.name:
            self.doc.commit("all")
            self.view.fit_all()
        else:
            self._open_design(des.name)
            self.doc.commit("all", geometry=False)
        self.msgs.add("info", f"GDS import, design {des.name}: " + " ".join(rep.lines[:3]))
        for w in rep.warnings:
            self.msgs.add("warning", f"GDS import: {w}")
        if rep.not_loaded:
            self.msgs.add("warning", "GDS import, not loaded (not simulated): " + "; ".join(rep.not_loaded))
        QMessageBox.information(self, "Import GDS", rep.text())

    def _layouts(self, title: str) -> bool:
        """Layout files can be read and written here. The processes of the user are known from now on."""
        from ..gds import layout, process
        if not layout.available():
            QMessageBox.information(self, title, "Layout files need the Python package gdstk, which this installation does not have.\n\n"
                                    "Install it with: pip install gdstk")
            return False
        process.OWN.update(process.read(self.settings.value("gds/processes", "") or ""))
        return True

    def export_gds(self) -> None:
        """File > Export > GDS: the bodies from above as the layers of a layout (GDSII, OASIS)."""
        from .gds_export_dialog import GdsExportDialog
        if not self._layouts("Export GDS"):
            return
        dlg = GdsExportDialog(self, self.doc.project, self.des, self.settings)
        if dlg.exec() == QDialog.Accepted:
            self.msgs.add("info", f"Exported {dlg.path}: " + "; ".join(dlg.written))

    def export_gerber(self) -> None:
        """File > Export > Gerber: copper layers (Gerber X2), board outline and Excellon drill files."""
        from .gerber_dialog import GerberExportDialog
        GerberExportDialog(self, self.doc).exec()

    def export_touchstone(self, sol: str | None = None) -> None:
        sols = [x for x in solution_list(self.doc) if "AdaptivePasses" not in x]
        if not sols:
            QMessageBox.information(self, "Export", "No solution data available. Analyze a setup first.")
            return
        if sol is None:
            pref = [x for x in sols if not x.endswith("LastAdaptive")] + [x for x in sols if x.endswith("LastAdaptive")]
            sol, ok = QInputDialog.getItem(self, "Export S-Parameters", "Solution:", pref, 0, False)
            if not ok:
                return
        from .reports import load_solution
        st, s, data = load_solution(self.doc, sol)
        if data is None or data.get("ports_only"):
            self.msgs.add("warning", f"{sol}: only the ports were solved, there are no S-parameters to export")
            return
        n = data["S"].shape[1]
        from . import file_folders
        start = file_folders.in_dir(file_folders.touchstone_dir(self.doc.project.path, self.settings),
                                    f"{self.des.name}_{s}.s{n}p")
        path, _ = QFileDialog.getSaveFileName(self, "Export Touchstone", start, f"Touchstone (*.s{n}p)")
        if path:
            file_folders.remember_touchstone(path, self.settings)
            st.write_touchstone(s, data["freq"], data["S"], data["z0"], path, power=data.get("power_waves"))
            self.msgs.add("info", f"Exported {path}")
            from ..solver.results import touchstone_note
            note = touchstone_note(data["z0"], n, data.get("power_waves"))
            if note:
                self.msgs.add("warning", note)

    def export_script(self) -> None:
        from ..solver.script import design_to_script
        path, _ = QFileDialog.getSaveFileName(self, "Export EMerge Script", f"{self.des.name}.py", "Python (*.py)")
        if path:
            Path(path).write_text(design_to_script(self.doc.project, self.des.name), encoding="utf-8")
            self.msgs.add("info", f"Wrote {path}")

    # ==========================================================================================
    # drawing / modeling
    # ==========================================================================================
    def _arrange_menu(self, arr, _dup=None):
        arr.addAction("Move", lambda: self.start_op("OpMove"))
        arr.addAction("Rotate...", lambda: self.transform("Rotate"))
        arr.addAction("Mirror", lambda: self.start_op("OpMirror"))
        arr.addSeparator()
        arr.addAction("Move by Vector...", lambda: self.transform("Move"))
        arr.addAction("Mirror by Dialog...", lambda: self.transform("Mirror"))
        return arr

    def _dup_menu(self, parent):
        dup = parent.addMenu("Duplicate")
        dup.addAction("Along Line", lambda: self.start_op("OpDupLine"))
        dup.addAction("Around Axis...", self.duplicate_axis)
        dup.addAction("Mirror", lambda: self.start_op("OpDupMirror"))
        dup.addSeparator()
        dup.addAction("Along Line by Vector...", self.duplicate_line)
        dup.addAction("Mirror by Dialog...", self.duplicate_mirror)
        return dup

    def start_op(self, kind: str) -> None:
        """interactive Move / Duplicate Along Line / Mirror: click two points (snaps, Tab work)."""
        objs = self.selected_objects(1)
        if not objs:
            return
        self._op_objs = list(objs)
        self.view.start_draw(kind)
        self.view.draw.ghost = list(objs)
        self.tabs.setCurrentIndex(0)
        self.view.plotter.interactor.setFocus()

    def _op_finished(self, kind: str, P: list) -> None:
        objs = getattr(self, "_op_objs", [])
        if not objs:
            return
        a, b = P[0], P[1]
        v = b - a
        if np.linalg.norm(v) < 1e-15:
            self.msgs.add("warning", "The two points coincide; nothing done")
            return
        vec = ",".join(self._fmt(x) for x in v)
        if kind == "OpMove":
            self.add_command_to_selection("Move", {"Vector": vec}, objs)
        elif kind == "OpMirror":
            self.add_command_to_selection("Mirror", {"Base": self._pt(a), "Normal": vec}, objs)
        elif kind == "OpDupMirror":
            self._duplicate(objs, [[Command("Mirror", {"Base": self._pt(a), "Normal": vec})]])
        else:
            n, ok = QInputDialog.getInt(self, "Duplicate Along Line", "Total number:", 2, 2, 10000)
            if not ok:
                return
            parts = vec.split(",")
            self._duplicate(objs, [[Command("Move", {"Vector": ",".join(f"({p})*{i}" for p in parts)})]
                                   for i in range(1, n)])

    def start_draw(self, kind: str) -> None:
        self.set_mode("object")
        self._line_only = kind == "CreatePolyline:line"
        k = "CreatePolyline" if kind.startswith("CreatePolyline") else kind
        self.view.start_draw(k)
        if self._line_only:
            self.view.draw.phases = 2
        elif kind in ("CreatePolyline:arc3", "CreatePolyline:arccenter"):
            # one arc: start, then middle and end (3 point) or center and end angle (center point)
            self.view.draw.seg_mode = "Arc" if kind.endswith("arc3") else "CenterArc"
            self.view.draw.phases = 3
            self.view.drawPhaseChanged.emit(self.view._phase_hint())
        self.tabs.setCurrentIndex(0)
        self.view.plotter.interactor.setFocus()

    def _coord_sys_changed(self, cs: str) -> None:
        labels = {"Cartesian": ("X:", "Y:", "Z:"), "Cylindrical": ("R:", "Phi:", "Z:"),
                  "Spherical": ("Rho:", "Theta:", "Phi:")}[cs]
        for lb, t in zip(self.coord_labels, labels):
            lb.setText(t)

    def _cursor_moved(self, p) -> None:
        if p is None:
            return
        s = LENGTH_UNITS[self.des.units]
        last = self.view.draw.points[-1] if self.view.draw and self.view.draw.points else None
        if self.coord_mode.currentText() == "Relative" and last is not None:
            p = np.asarray(p) - last
        x, y, z = (float(c) for c in clean_point(p, self.des.units))       # no float noise in the coordinate boxes (#688)
        cs = self.coord_sys.currentText()
        if cs == "Cylindrical":
            vals = (f"{math.hypot(x, y) / s:.6g}", f"{math.degrees(math.atan2(y, x)):.6g}deg", f"{z / s:.6g}")
        elif cs == "Spherical":
            r = math.sqrt(x * x + y * y + z * z)
            th = math.degrees(math.acos(z / r)) if r > 0 else 0.0
            vals = (f"{r / s:.6g}", f"{th:.6g}deg", f"{math.degrees(math.atan2(y, x)):.6g}deg")
        else:
            vals = (f"{x / s:.6g}", f"{y / s:.6g}", f"{z / s:.6g}")
        for w, v in zip((self.cx, self.cy, self.cz), vals):
            if not w.hasFocus():
                w.setText(v)

    def _coord_tab(self) -> None:
        """Tab while drawing: type the next point."""
        self.cx.setFocus()
        self.cx.selectAll()

    def _coord_entered(self) -> None:
        if self.view.draw is None:
            return
        try:
            ev = self.doc.evaluator()
            a, b, c = (w.text() for w in (self.cx, self.cy, self.cz))
            cs = self.coord_sys.currentText()
            if cs == "Cylindrical":
                r, ph, z = ev.length(a), ev.angle(b), ev.length(c)
                p = np.array([r * math.cos(ph), r * math.sin(ph), z])
            elif cs == "Spherical":
                r, th, ph = ev.length(a), ev.angle(b), ev.angle(c)
                p = np.array([r * math.sin(th) * math.cos(ph), r * math.sin(th) * math.sin(ph), r * math.cos(th)])
            else:
                p = np.array([ev.length(a), ev.length(b), ev.length(c)])
        except Exception as e:  # noqa: BLE001
            self.msgs.add("error", f"Invalid coordinate: {e}")
            return
        if self.coord_mode.currentText() == "Relative" and self.view.draw.points:
            p = self.view.draw.points[-1] + p
        self.view.add_draw_point(p)
        self.view.plotter.interactor.setFocus()

    def _draw_finished(self, kind: str, pts: list) -> None:
        # picked points without float noise (#688): a corner snapped to the origin is 0,0,0, not 2.8e-14
        P = [clean_point(np.asarray(p, float), self.des.units) for p in pts]
        if kind == "IntegrationLine":
            self._line_drawn(P)
            return
        if kind == "PlaceComponent":
            self._component_placed(P[0])
            return
        if kind.startswith("Op"):
            self._op_finished(kind, P)
            return
        if kind.startswith("CS"):
            self._cs_drawn(kind, P)
            return
        plane = self.view.grid_plane
        n = PLANE_NORMAL[plane]
        axis = AXIS_OF_PLANE[plane]
        if kind.startswith("Measure"):
            s = LENGTH_UNITS[self.des.units]
            u = self.des.units
            f = lambda x: f"{x / s:.6g}"  # noqa: E731
            if kind == "MeasurePosition":
                rows = [("Position", f"({f(P[0][0])}, {f(P[0][1])}, {f(P[0][2])}) {u}")]
            elif kind == "MeasureAngle":
                a, b = P[0] - P[1], P[2] - P[1]
                na, nb = np.linalg.norm(a), np.linalg.norm(b)
                ang = math.degrees(math.acos(max(-1.0, min(1.0, float(a @ b) / (na * nb))))) if na * nb > 0 else 0.0
                rows = [("Angle", f"{ang:.6g} deg"), ("Vertex", f"({f(P[1][0])}, {f(P[1][1])}, {f(P[1][2])}) {u}")]
            else:
                d = P[1] - P[0]
                rows = [("Distance", f"{f(np.linalg.norm(d))} {u}"), ("dX", f"{f(d[0])} {u}"),
                        ("dY", f"{f(d[1])} {u}"), ("dZ", f"{f(d[2])} {u}"),
                        ("Point 1", f"({f(P[0][0])}, {f(P[0][1])}, {f(P[0][2])})"),
                        ("Point 2", f"({f(P[1][0])}, {f(P[1][1])}, {f(P[1][2])})")]
            self.show_measure(kind.replace("Measure", "") or "Distance", rows)
            return
        r = lambda a, b: float(np.linalg.norm(b - a))  # noqa: E731
        props: dict[str, str] = {}
        closed = kind.endswith(":closed")
        kind = kind.split(":")[0]
        try:
            if kind == "CreateBox":
                d = P[1] - P[0]
                h = (P[2] - P[1])[n]
                sizes = [d[0], d[1], d[2]]
                sizes[n] = h
                if min(abs(x) for x in sizes) < 1e-15:
                    raise ValueError("box with zero size")
                props = dict(Position=self._pt(P[0]), XSize=self._fmt(sizes[0]), YSize=self._fmt(sizes[1]),
                             ZSize=self._fmt(sizes[2]))
            elif kind == "CreateCylinder":
                props = dict(CenterPosition=self._pt(P[0]), Axis=axis, Radius=self._fmt(r(P[0], P[1])),
                             Height=self._fmt((P[2] - P[1])[n]))
            elif kind == "CreateCone":
                props = dict(CenterPosition=self._pt(P[0]), Axis=axis, LowerRadius=self._fmt(r(P[0], P[1])),
                             UpperRadius=self._fmt(r(P[0], P[2])), Height=self._fmt((P[3] - P[2])[n]))
            elif kind == "CreateSphere":
                props = dict(CenterPosition=self._pt(P[0]), Radius=self._fmt(r(P[0], P[1])))
            elif kind == "CreateTorus":
                props = dict(CenterPosition=self._pt(P[0]), Axis=axis, MajorRadius=self._fmt(r(P[0], P[1])),
                             MinorRadius=self._fmt(r(P[1], P[2])))
            elif kind == "CreateRegularPolyhedron":
                props = dict(CenterPosition=self._pt(P[0]), StartPosition=self._pt(P[1]), Axis=axis,
                             Height=self._fmt((P[2] - P[1])[n]), NumberOfSides="6")
            elif kind == "CreateRectangle":
                from ..kernel.occ import AXIS_UV
                u, v = (np.asarray(a, float) for a in AXIS_UV[axis])
                d = P[1] - P[0]
                if abs(d @ u) < 1e-15 or abs(d @ v) < 1e-15:
                    raise ValueError("rectangle with zero size")
                sa, sb = schema.RECT_SIZES[axis]
                props = {"Position": self._pt(P[0]), "Axis": axis, sa: self._fmt(d @ u), sb: self._fmt(d @ v)}
            elif kind == "CreateCircle":
                props = dict(CenterPosition=self._pt(P[0]), Axis=axis, Radius=self._fmt(r(P[0], P[1])))
            elif kind == "CreateEllipse":
                a = r(P[0], P[1])
                props = dict(CenterPosition=self._pt(P[0]), Axis=axis, MajorRadius=self._fmt(a),
                             Ratio=f"{r(P[0], P[2]) / max(a, 1e-30):.6g}")
            elif kind == "CreateRegularPolygon":
                props = dict(CenterPosition=self._pt(P[0]), StartPosition=self._pt(P[1]), Axis=axis,
                             NumberOfSides="6")
            elif kind == "CreatePolyline":
                props = dict(Points=";".join(self._pt(p) for p in P), Closed=str(closed), Covered=str(closed))
                seg = getattr(self.view, "last_segment_types", "")
                if seg:
                    props["SegmentTypes"] = seg
            if any(v in ("0", "-0") for k, v in props.items() if k in ("Radius", "Height", "MajorRadius")):
                raise ValueError("zero size")
        except Exception as e:  # noqa: BLE001
            self.msgs.add("warning", f"Primitive not created: {e}")
            return
        model = self._model_flag_for_new()
        if model is None:
            return
        self.doc.checkpoint()
        o = self.des.add_object(kind, **props)
        self._apply_new_material(o)
        o.orientation = self.des.working_cs
        o.model = model
        o.solve_inside = o.solve_inside and model
        self.doc.commit("model")
        self.doc.select([Pick(o.name)])
        self.msgs.add("info", f"Created {o.name}" + ("" if model else " (Non Model)"))
        if self.edit_new_primitives:
            self.edit_object_dialog(o.name, created=True)

    def create_by_dialog(self, kind: str | None = None) -> None:
        if not kind:
            kinds = [k for k in schema.CREATE_COMMANDS if k not in ("Import", "CreateRegion")]
            kind, ok = QInputDialog.getItem(self, "Create Primitive", "Primitive:", kinds, 0, False)
            if not ok:
                return
        model = self._model_flag_for_new()
        if model is None:
            return
        self.doc.checkpoint()
        o = self.des.add_object(kind)
        self._apply_new_material(o)
        o.orientation = self.des.working_cs
        o.model = model
        o.solve_inside = o.solve_inside and model
        self.doc.commit("model")
        self.doc.select([Pick(o.name)])
        self.edit_object_dialog(o.name, created=True)

    def edit_object_dialog(self, name: str, created: bool = False) -> None:
        o = self.des.obj(name)
        if o.history[0].kind == "CreateEquationCurve":
            from .dialogs import EquationCurveDialog
            dlg = EquationCurveDialog(self.doc, o, self)
        else:
            dlg = ObjectPropertiesDialog(self.doc, o, self)
        current, done, applied = name, (dict(dlg.cmd_values), dict(dlg.attr_values)), False

        def apply(final: bool = False) -> None:
            nonlocal current, done, applied
            values = (dict(dlg.cmd_values), dict(dlg.attr_values))
            if values == done and (applied or not final):
                return                       # OK after Apply, or Apply without a change: no empty undo step
            if applied or not (created and final):       # a new object: OK belongs to its creation
                self.doc.checkpoint()
            current = self._set_object_values(current, *values)
            done, applied = values, True

        dlg.applied.connect(apply)
        if dlg.exec() == QDialog.Accepted:
            apply(final=True)

    def _set_object_values(self, name: str, cmd_values: dict, a: dict) -> str:
        """Take over the values of the object dialog; the name of the object afterwards."""
        o = self.des.obj(name)
        o.history[0].props.update(cmd_values)
        new = a.get("Name", o.name).strip()
        if new and new != o.name and new not in self.des.all_names():
            rename_object(self.des, o.name, new)
        o.material = a.get("Material", o.material)
        o.model = a.get("Model") == "True"
        try:
            metal = is_conductor(self.doc.project.material(o.material))
        except KeyError:
            metal = False
        o.solve_inside = a.get("SolveInside") == "True" and o.model and not metal
        o.color = normalize_color(a.get("Color", o.color), o.color)
        try:
            o.transparency = float(a.get("Transparency", "0"))
        except ValueError:
            pass
        o.wireframe = a.get("DisplayWireframe") == "True"
        o.orientation = a.get("Orientation", o.orientation) or "Global"
        self.doc.commit("model")
        return o.name

    def edit_command(self, obj: str, index: int) -> None:
        if index < 0:
            self.edit_object_dialog(obj)
            return
        c = self.des.obj(obj).history[index]
        dlg = NamedPropsDialog(f"Properties: {obj} - {c.kind}", c.kind, schema.GEOMETRY.get(c.kind, []), c.props,
                               self.doc.evaluator(), self._materials(), self)
        dlg.name_edit.setEnabled(False)

        def apply() -> None:
            command = self.des.obj(obj).history[index]
            if dlg.values != command.props:      # OK after Apply: no empty undo step
                self.doc.checkpoint()
                command.props = dict(dlg.values)
                self.doc.commit("model")

        dlg.add_apply_button(apply)
        if dlg.exec() == QDialog.Accepted:
            apply()

    def create_region(self) -> None:
        p = schema.defaults(schema.GEOMETRY["CreateRegion"])
        dlg = NamedPropsDialog("Region", "Region", schema.GEOMETRY["CreateRegion"], p, self.doc.evaluator(),
                               parent=self, info="Air region around all model objects (padding per direction).")
        if dlg.exec() != QDialog.Accepted:
            return
        self.doc.checkpoint()
        o = self.des.add_object("CreateRegion", name=self.des.unique_name(dlg.name or "Region"), **dlg.values)
        self.doc.commit("model")
        self.msgs.add("info", f"Created {o.name}. Assign a Radiation or PML boundary to its faces, or use Auto Open.")

    def selected_objects(self, need: int = 1) -> list[str]:
        objs = self.doc.selected_objects()
        if len(objs) < need:
            QMessageBox.information(self, "Selection", f"Please select at least {need} object(s) first.")
            return []
        return objs

    def boolean(self, op: str) -> None:
        objs = self.selected_objects(2)
        if not objs:
            return
        blanks, tools, keep = objs[:1], objs[1:], False
        if op == "Subtract":
            dlg = SubtractDialog(blanks, tools, self)
            if dlg.exec() != QDialog.Accepted:
                return
            blanks, tools, keep = dlg.blanks(), dlg.tools(), dlg.clone.isChecked()
        self.doc.checkpoint()
        consumed = []
        for i, blank in enumerate(blanks):
            b = self.des.obj(blank)
            if keep or i < len(blanks) - 1:
                # every blank part is cut by all tools: clones for all but the last (or for all with "Clone")
                use = []
                for t in tools:
                    c = copy.deepcopy(self.des.obj(t))
                    c.name = self.des.unique_name(t + "_tool")
                    c.consumed_by = blank
                    self.des.objects.append(c)
                    use.append(c.name)
            else:
                use = tools
                for t in tools:
                    self.des.obj(t).consumed_by = blank
                consumed = tools
            b.history.append(Command.new(op, Tools=",".join(use), KeepOriginals=str(keep)))
        self._drop_refs(consumed)
        self.doc.commit("model")
        self.doc.select([Pick(n) for n in blanks])

    def _drop_refs(self, objs: list[str]) -> None:
        """Remove boundary/excitation references to objects that no longer exist on their own."""
        objs = set(objs)
        for lst in (self.des.boundaries, self.des.excitations, self.des.mesh_ops):
            for a in list(lst):
                a.objects = [o for o in a.objects if o not in objs]
                a.faces = [f for f in a.faces if f.obj not in objs]
                if not a.objects and not a.faces and a.kind != "Incident Plane Wave":
                    lst.remove(a)
                    self.msgs.add("warning", f"'{a.name}' removed (its geometry was deleted)")
        for p in list(self.des.field_plots):
            if p.plane or p.quantity in ("RadiationField", "EmissionPattern", "NearMagneticField") or not (p.objects or p.faces):
                continue
            p.objects = [o for o in p.objects if o not in objs]
            p.faces = [f for f in p.faces if f.obj not in objs]
            if not p.objects and not p.faces:
                # a plot on deleted surfaces or objects goes with them (undo brings both back)
                self.des.field_plots.remove(p)
                self.msgs.add("warning", f"Field overlay '{p.name}' removed (its geometry was deleted)")

    def transform(self, kind: str) -> None:
        objs = self.selected_objects(1)
        if not objs:
            return
        props = schema.GEOMETRY[kind]
        vals = schema.defaults(props)
        if "CoordinateSystem" in vals:      # Split, Rotate, Around Axis: given in the working coordinate system
            vals["CoordinateSystem"] = self.des.working_cs
        dlg = NamedPropsDialog(kind, kind, props, vals, self.doc.evaluator(), parent=self,
                               info=f"Apply to: {', '.join(objs)}")
        dlg.name_edit.setEnabled(False)
        if kind == "ThickenSheet":          # arrows in the 3D view show where the sheets grow
            def arrows(*_):
                self.view.show_thicken_arrows(objs, dlg.values.get("ReverseDirection") == "True",
                                              dlg.values.get("BothSides") == "True")
            dlg.grid.changed.connect(arrows)
            arrows()
        try:
            accepted = dlg.exec() == QDialog.Accepted
        finally:
            if kind == "ThickenSheet":
                self.view.clear_thicken_arrows()
        if not accepted:
            return
        self.add_command_to_selection(kind, dlg.values, objs)

    def add_command_to_selection(self, kind: str, values: dict, objs: list[str] | None = None) -> None:
        objs = objs or self.selected_objects(1)
        if not objs:
            return
        self.doc.checkpoint()
        for o in objs:
            self.des.obj(o).history.append(Command(kind, dict(values)))
        self.doc.commit("model")         # integration lines follow by themselves (model.objframe)

    def chamfer(self) -> None:
        """Solids: chamfer along the selected edges. Sheets: a chamfer at each selected vertex (corner)."""
        sel = self._edge_or_vertex_selection("Chamfer", "chamfered")
        if sel:
            obj, key, ids = sel
            r, ok = QInputDialog.getText(self, "Chamfer", "Distance:", text="0.5")
            if ok:
                self._edge_op("Chamfer", {"Distance": r, key: ids}, obj)

    def _edge_op(self, kind: str, values: dict, obj: str) -> None:
        """Fillet/Chamfer: if the object can not be built with the new operation, it stays unchanged."""
        self.add_command_to_selection(kind, values, [obj])
        err = self.doc.errors.get(obj)
        if err:
            self.doc.discard_last()
            QMessageBox.warning(self, kind, f"{kind} could not be applied, '{obj}' is unchanged.\n\n{err}")

    def two_object_op(self, kind: str) -> None:
        """Sweep Along Path (profile, then path), Connect (two sheets or lines), Imprint (blank, tool).
        The second object is consumed. Connect with faces selected makes a new solid (connect_faces)."""
        if kind == "Connect" and self.doc.selection_mode == "face":
            self.connect_faces()
            return
        objs = self.selected_objects(2)
        if not objs:
            return
        if len(objs) != 2:
            QMessageBox.information(self, kind, "Select exactly two objects (first the profile/blank).")
            return
        a, b = objs
        if kind == "SweepAlongPath" and self.des.obj(b).dim != 1 and self.des.obj(a).dim == 1:
            a, b = b, a
        self.doc.checkpoint()
        self.des.obj(b).consumed_by = a
        self.des.obj(a).history.append(Command.new(kind, Tools=b))
        self._drop_refs([b])
        self.doc.commit("model")
        if a in self.doc.errors:
            self.msgs.add("error", f"{kind}: {self.doc.errors[a]}")
        self.doc.select([Pick(a)])

    def _selected_faces(self):
        if self.doc.selection_mode != "face" or not self.doc.selection:
            QMessageBox.information(self, "Faces", "Select faces (press F) of one object first.")
            return None, ""
        obj = self.doc.selection[0].obj
        return obj, ",".join(str(s.index) for s in self.doc.selection if s.obj == obj and s.index >= 0)

    def face_op(self, kind: str) -> None:
        obj, faces = self._selected_faces()
        if not obj:
            return
        vals = {"Faces": faces}
        if kind == "SweepFacesAlongNormal":
            d, ok = QInputDialog.getText(self, "Sweep Faces Along Normal", "Length of sweep:", text="1")
            if not ok:
                return
            vals["Distance"] = d
        self.add_command_to_selection(kind, vals, [obj])

    def detach_faces(self) -> None:
        """Detach Faces: the faces become new sheet objects, the object keeps the rest."""
        obj, faces = self._selected_faces()
        if not obj:
            return
        self.doc.checkpoint()
        src = self.des.obj(obj)
        new = []
        for f in faces.split(","):
            c = copy.deepcopy(src)
            c.name = self.des.unique_name(f"{obj}_ObjectFromFace")
            c.history.append(Command("KeepFaces", {"Faces": f}))
            self.des.objects.append(c)
            new.append(c.name)
        src.history.append(Command("UncoverFaces", {"Faces": faces}))
        self.doc.commit("model")
        self.msgs.add("info", f"Detached {', '.join(new)}")

    def object_from_faces(self) -> None:
        """Create Object From Face: the selected faces become new sheet objects, the object is unchanged."""
        obj, faces = self._selected_faces()
        if not obj:
            return
        from ..model import faces as F
        self.doc.checkpoint()
        new = F.object_from_faces(self.des, obj, [int(f) for f in faces.split(",") if f])
        self.doc.commit("model")
        self.msgs.add("info", f"Created {', '.join(new)}")
        self.set_mode("object")
        self.doc.select([Pick(n) for n in new])

    def object_from_edges(self) -> None:
        """Create Object From Edge: the selected edges become new line objects, the objects are unchanged."""
        if self.doc.selection_mode != "edge" or not self.doc.selection:
            QMessageBox.information(self, "Edges", "Select edges (press E) first.")
            return
        from ..model import faces as F
        by_obj: dict[str, list[int]] = {}
        for s in self.doc.selection:
            if s.index >= 0 and s.index not in by_obj.setdefault(s.obj, []):
                by_obj[s.obj].append(s.index)
        self.doc.checkpoint()
        new = [n for obj, edges in by_obj.items() for n in F.object_from_edges(self.des, obj, edges)]
        self.doc.commit("model")
        self.msgs.add("info", f"Created {', '.join(new)}")
        self.set_mode("object")
        self.doc.select([Pick(n) for n in new])

    def connect_faces(self) -> None:
        """Connect on faces: a new solid lofted between the selected faces of two objects (or two faces of one
        object); the objects stay as they are."""
        from ..model import faces as F
        picks = [(p.obj, p.index) for p in self.doc.selection] if self.doc.selection_mode == "face" else []
        try:
            F.face_profiles(picks)
        except ValueError as e:
            QMessageBox.information(self, "Connect", str(e))
            return
        self.doc.checkpoint()
        name = F.connect_faces(self.des, picks)
        self.doc.commit("model")
        if name in self.doc.errors:
            self.msgs.add("error", f"Connect: {self.doc.errors[name]}")
        else:
            self.msgs.add("info", f"Connected the faces into {name}")
        self.set_mode("object")
        self.doc.select([Pick(name)])

    def separate_bodies(self) -> None:
        """Separate Bodies: one object per disjoint body."""
        objs = self.selected_objects(1)
        if not objs:
            return
        self.doc.checkpoint()
        made = []
        for name in objs:
            n = self._body_count(name)
            if n < 2:
                continue
            src = self.des.obj(name)
            for i in range(1, n):
                c = copy.deepcopy(src)
                c.name = self.des.unique_name(f"{name}_Separate{i}")
                c.history.append(Command("KeepBody", {"Body": str(i)}))
                self.des.objects.append(c)
                made.append(c.name)
            src.history.append(Command("KeepBody", {"Body": "0"}))
        self.doc.commit("model")
        self.msgs.add("info", f"Separated into {', '.join(made)}" if made else "Nothing to separate: one body each")

    def _body_count(self, name: str) -> int:
        from ..kernel import occ as K
        from ..solver import scaling
        import gmsh
        K.ensure_gmsh("hertzon_bodies")
        gmsh.model.remove()
        gmsh.model.add("hertzon_bodies")
        ctx = K.build_design(self.des, scaling.enlarged(self.des, self.doc.evaluator()), names=[name])
        dt = ctx.built.get(name, [])
        top = max((d for d, _ in dt), default=0)
        n = len([d for d in dt if d[0] == top])
        gmsh.model.remove()
        K.ensure_gmsh("hertzon_gui")
        return n

    def section(self) -> None:
        """Section: cross section sheets of the selected objects with a plane (originals stay)."""
        objs = self.selected_objects(1)
        if not objs:
            return
        props = schema.GEOMETRY["Section"]
        dlg = NamedPropsDialog("Section", "Section", props, schema.defaults(props), self.doc.evaluator(), parent=self)
        dlg.name_edit.setEnabled(False)
        if dlg.exec() != QDialog.Accepted:
            return
        self.doc.checkpoint()
        for name in objs:
            c = copy.deepcopy(self.des.obj(name))
            c.name = self.des.unique_name(f"{name}_Section1")
            c.history.append(Command("Section", dict(dlg.values)))
            self.des.objects.append(c)
        self.doc.commit("model")

    def fillet(self) -> None:
        """Solids: fillet along the selected edges. Sheets: a fillet at each selected vertex (corner)."""
        sel = self._edge_or_vertex_selection("Fillet", "filleted")
        if sel:
            obj, key, ids = sel
            r, ok = QInputDialog.getText(self, "Fillet", "Radius:", text="0.5")
            if ok:
                self._edge_op("Fillet", {"Radius": r, key: ids}, obj)

    def _edge_or_vertex_selection(self, title: str, done: str):
        """Fillet/Chamfer: (object, "Edges" or "Vertices", indices) of the selection, edges of a solid or
        vertices of a sheet; None (with a hint) otherwise."""
        mode = self.doc.selection_mode
        if mode not in ("edge", "vertex") or not self.doc.selection:
            QMessageBox.information(self, title, "Select edges (press E) of a solid or vertices (press V) "
                                                 "of a sheet first.")
            return None
        obj = self.doc.selection[0].obj
        t = self.doc.tess.get(obj)
        sheet = t is not None and t.dim == 2
        if mode == "edge" and sheet:
            QMessageBox.information(self, title, f"A sheet is {done} at its corners: select the vertices "
                                                 "(press V).")
            return None
        if mode == "vertex" and not sheet:
            QMessageBox.information(self, title, f"Vertices can be {done} on sheets. For a solid select "
                                                 "the edges (press E).")
            return None
        key = "Edges" if mode == "edge" else "Vertices"
        return obj, key, ",".join(str(s.index) for s in self.doc.selection if s.obj == obj)

    def _duplicate(self, objs: list[str], cmds_for_copy) -> None:
        self.doc.checkpoint()
        new = duplicate_objects(self.des, objs, cmds_for_copy)
        self.doc.commit("model")
        self.msgs.add("info", f"Created {', '.join(new)}")

    def duplicate_line(self) -> None:
        objs = self.selected_objects(1)
        if not objs:
            return
        dlg = NamedPropsDialog("Duplicate Along Line", "Duplicate", [schema.P("Vector", "vector", "1,0,0"),
                                                                     schema.P("TotalNumber", "int", "2")],
                               {"Vector": "1,0,0", "TotalNumber": "2"}, self.doc.evaluator(), parent=self)
        dlg.name_edit.setEnabled(False)
        if dlg.exec() != QDialog.Accepted:
            return
        n = max(2, int(self.doc.evaluator().integer(dlg.values["TotalNumber"])))
        vec = dlg.values["Vector"]
        parts = [p.strip() for p in vec.split(",")]
        cmds = [[Command("Move", {"Vector": ",".join(f"({p})*{i}" for p in parts)})] for i in range(1, n)]
        self._duplicate(objs, cmds)

    def duplicate_axis(self) -> None:
        objs = self.selected_objects(1)
        if not objs:
            return
        vals = {"Axis": "Z", "Angle": "90deg", "TotalNumber": "2", "CoordinateSystem": self.des.working_cs}
        dlg = NamedPropsDialog("Duplicate Around Axis", "Duplicate",
                               [schema.P("Axis", "choice", "Z", choices=schema.AXES), schema.P("Angle", "angle", "90deg"),
                                schema.P("TotalNumber", "int", "2"), schema.AXIS_CS], vals, self.doc.evaluator(),
                               parent=self)
        dlg.name_edit.setEnabled(False)
        if dlg.exec() != QDialog.Accepted:
            return
        n = max(2, int(self.doc.evaluator().integer(dlg.values["TotalNumber"])))
        cmds = [[Command("Rotate", {"Axis": dlg.values["Axis"], "Angle": f"({dlg.values['Angle']})*{i}",
                                    "Center": "0,0,0", "CoordinateSystem": dlg.values["CoordinateSystem"]})]
                for i in range(1, n)]
        self._duplicate(objs, cmds)

    def duplicate_mirror(self) -> None:
        objs = self.selected_objects(1)
        if not objs:
            return
        props = schema.GEOMETRY["Mirror"]
        dlg = NamedPropsDialog("Duplicate Mirror", "Mirror", props, schema.defaults(props), self.doc.evaluator(),
                               parent=self)
        dlg.name_edit.setEnabled(False)
        if dlg.exec() == QDialog.Accepted:
            self._duplicate(objs, [[Command("Mirror", dict(dlg.values))]])

    def copy_objects(self) -> None:
        if self._is_circuit():
            self.circuit.copy_selected()
            return
        objs = self.doc.selected_objects()
        self.clipboard = []
        for n in objs:
            o = self.des.obj(n)
            pack = {"obj": copy.deepcopy(o), "tools": []}
            for c in o.history:
                for t in [x.strip() for x in c.props.get("Tools", "").split(",") if x.strip()]:
                    if self.des.has_obj(t):
                        pack["tools"].append(copy.deepcopy(self.des.obj(t)))
            self.clipboard.append(pack)
        if objs:
            self.msgs.add("info", f"Copied {', '.join(objs)}")

    def paste_objects(self) -> None:
        if self._is_circuit():
            self.circuit.paste()
            return
        if not self.clipboard:
            return
        self.doc.checkpoint()
        new = []
        copies = {}
        for pack in self.clipboard:
            o = copy.deepcopy(pack["obj"])
            o.name = self.des.unique_name(o.name)
            copies[pack["obj"].name] = o.name
            mapping = {}
            for t in pack["tools"]:
                tc = copy.deepcopy(t)
                tc.name = self.des.unique_name(t.name)
                tc.consumed_by = o.name
                mapping[t.name] = tc.name
                self.des.objects.append(tc)
            for c in o.history:
                if "Tools" in c.props:
                    c.props["Tools"] = ",".join(mapping.get(x.strip(), x.strip()) for x in c.props["Tools"].split(",")
                                                if x.strip())
            self.des.objects.append(o)
            new.append(o.name)
        G.copy_groups(self.des, copies)
        self.doc.commit("model")
        self.doc.select([Pick(n) for n in new])

    def delete_selection(self) -> None:
        focus = QApplication.focusWidget()
        # a list in a tab that deletes its own entries (the traces of a report, #784): Delete there removes those
        own = getattr(focus, "hz_delete", None)
        if callable(own):
            own()
            return
        if focus is self.project_tree or (focus and self.project_tree.isAncestorOf(focus)):
            self._delete_project_items()
            return
        if self._is_circuit():
            if not isinstance(focus, QLineEdit):
                self.circuit.delete_selected()
            return
        if self.view.draw is not None:
            return
        objs = self.doc.selected_objects()
        if not objs:
            return
        self.doc.checkpoint()
        dead = set(objs)
        # tools consumed by deleted objects go too
        changed = True
        while changed:
            changed = False
            for o in self.des.objects:
                if o.consumed_by in dead and o.name not in dead:
                    dead.add(o.name)
                    changed = True
        self.des.objects = [o for o in self.des.objects if o.name not in dead]
        self._drop_refs(list(dead))
        self.doc.selection = []
        self.doc.commit("model")
        self.doc.selectionChanged.emit()
        self.msgs.add("info", f"Deleted {', '.join(objs)}")

    def group_selection(self) -> None:
        """Edit > Group: the selected objects (also of different kinds) become one group."""
        objs = self.doc.selected_objects() if self.doc.selection_mode == "object" else []
        if len(G.expand(self.des, objs)) < 2:
            QMessageBox.information(self, "Group", "Please select at least two objects to group.")
            return
        self.doc.checkpoint()
        name = G.make_group(self.des, objs)
        self.doc.commit("model", geometry=False)
        self.doc.select([Pick(n) for n in G.members(self.des, name)])
        self.msgs.add("info", f"Grouped {', '.join(G.members(self.des, name))} as '{name}'")

    def ungroup_selection(self, names: list[str] | None = None) -> None:
        """Edit > Ungroup: dissolves the groups of the selected objects; the objects stay selected."""
        objs = names or self.doc.selected_objects()
        if not any(self.des.has_obj(n) and self.des.obj(n).group or n in G.groups(self.des) for n in objs):
            QMessageBox.information(self, "Ungroup", "The selection contains no group.")
            return
        sel = G.expand(self.des, [n for n in objs if self.des.has_obj(n)]) or \
            [m for n in objs for m in G.members(self.des, n)]
        self.doc.checkpoint()
        gone = G.ungroup(self.des, objs)
        self.doc.commit("model", geometry=False)
        self.doc.select([Pick(n) for n in sel])
        self.msgs.add("info", f"Ungrouped {', '.join(gone)}")

    def rename_selection(self) -> None:
        """F2: rename the selected item of the tree with the focus (object, group, design, project, report,
        equation), elsewhere the one selected object. Text fields keep F2."""
        from PySide6.QtWidgets import QAbstractSpinBox, QPlainTextEdit, QTextEdit
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox)):
            return

        def single(tree):
            items = tree.selectedItems()
            if len(items) == 1:
                return items[0].data(0, TREE_ROLE)
            it = tree.currentItem()
            return it.data(0, TREE_ROLE) if it is not None and not items else None
        if focus is self.project_tree or (focus and self.project_tree.isAncestorOf(focus)):
            d = single(self.project_tree)
            kind = d[0] if isinstance(d, tuple) and d else None
            if kind == "project":
                self.rename_project()
            elif kind == "design":
                self.rename_design(d[1])
            elif kind == "report":
                self.rename_report(d[1])
            elif kind == "equation":
                self.rename_equation(d[1])
            return
        if self._is_circuit() or self.view.draw is not None:
            return
        if focus is self.model_tree or (focus and self.model_tree.isAncestorOf(focus)):
            d = single(self.model_tree)
            if isinstance(d, tuple) and d and d[0] == "objgroup":
                self.rename_group(d[1])
                return
            if isinstance(d, tuple) and d and d[0] == "object":
                self.rename_object(d[1])
                return
        objs = self.doc.selected_objects()
        if len(objs) == 1:
            self.rename_object(objs[0])

    def rename_object(self, name: str) -> None:
        new, ok = QInputDialog.getText(self, "Rename Object", "Name:", text=name)
        new = new.strip()
        if not ok or not new or new == name:
            return
        if new in self.des.all_names():
            QMessageBox.warning(self, "Rename Object", f"The name '{new}' is already used.")
            return
        self.doc.checkpoint()
        rename_object(self.des, name, new)
        self.doc.commit("model", geometry=True)

    def rename_group(self, name: str) -> None:
        new, ok = QInputDialog.getText(self, "Rename Group", "Name:", text=name)
        if not ok or new.strip() == name:
            return
        self.doc.checkpoint()
        try:
            G.rename_group(self.des, name, new)
        except ValueError as e:
            self.doc.undo_stack.pop()
            QMessageBox.warning(self, "Rename Group", str(e))
            return
        self.doc.commit("model", geometry=False)

    def select_all(self) -> None:
        self.set_mode("object")
        self.doc.select([Pick(o.name) for o in self.des.live_objects() if o.visible])

    def select_object_faces(self) -> None:
        """Edit > Select > All Object Faces: every face of the selected objects (or of all objects)."""
        objs = self.doc.selected_objects() or [o.name for o in self.des.live_objects() if o.visible]
        picks = [Pick(n, i) for n in objs if n in self.doc.tess for i in range(len(self.doc.tess[n].face_area))]
        self.set_mode("face")
        self.doc.select(picks)
        self.msgs.add("info", f"Selected {len(picks)} face(s) of {len(objs)} object(s)")

    def _faces_where(self, test) -> list:
        out = []
        for o in self.des.live_objects():
            t = self.doc.tess.get(o.name)
            if t is None or not o.visible:
                continue
            for i in range(len(t.face_area)):
                X = t.points[np.unique(t.tris[t.tri_face == i])]
                if len(X) and test(X, i, t):
                    out.append(Pick(o.name, i))
        return out

    def select_face_by_position(self) -> None:
        """Select the face(s) passing through a point (Face by Position)."""
        txt, ok = QInputDialog.getText(self, "Face by Position", f"Point (x, y, z in {self.des.units}):", text="0, 0, 0")
        if not ok:
            return
        try:
            P = np.array(self.doc.evaluator().point(txt))
        except Exception as e:  # noqa: BLE001
            self.msgs.add("error", f"Invalid point: {e}")
            return
        b = np.array(self.doc.model_bbox()).reshape(2, 3)
        diag = float(np.linalg.norm(b[1] - b[0])) or 1.0
        tol = 1e-6 * diag

        def on_face(X, i, t):
            tri = t.tris[t.tri_face == i]
            A, B, C = t.points[tri[:, 0]], t.points[tri[:, 1]], t.points[tri[:, 2]]
            return _point_triangle_dist(P, A, B, C).min() <= max(tol, 1e-9)
        picks = self._faces_where(on_face)
        self.set_mode("face")
        self.doc.select(picks)
        self.msgs.add("info" if picks else "warning", f"Face by Position: {len(picks)} face(s) found")

    def select_faces_by_plane(self) -> None:
        """Select all planar faces lying in a plane x=, y= or z= value (Faces by Plane)."""
        txt, ok = QInputDialog.getText(self, "Faces by Plane", f"Plane, e.g. z=1.6 or x=0 ({self.des.units}):",
                                       text="z=0")
        if not ok:
            return
        try:
            ax, _, val = txt.replace(" ", "").partition("=")
            i = "xyz".index(ax.lower())
            v = self.doc.evaluator().length(val)
        except Exception as e:  # noqa: BLE001
            self.msgs.add("error", f"Invalid plane '{txt}': {e}")
            return
        b = np.array(self.doc.model_bbox()).reshape(2, 3)
        tol = 1e-6 * (float(np.linalg.norm(b[1] - b[0])) or 1.0)
        picks = self._faces_where(lambda X, k, t: np.all(np.abs(X[:, i] - v) <= tol))
        self.set_mode("face")
        self.doc.select(picks)
        self.msgs.add("info" if picks else "warning", f"Faces by Plane {txt}: {len(picks)} face(s) found")

    def select_by_name(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Select Object")
        lay = QVBoxLayout(dlg)
        lw = QListWidget()
        lw.setSelectionMode(QAbstractItemView.ExtendedSelection)
        lw.addItems([o.name for o in self.des.live_objects()])
        lay.addWidget(lw)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        if dlg.exec() == QDialog.Accepted:
            self.set_mode("object")
            self.doc.select([Pick(i.text()) for i in lw.selectedItems()])

    def set_visible(self, vis: bool) -> None:
        names = self.doc.selected_objects()
        for n in names:
            self.des.obj(n).visible = vis
        self.doc.dirty = True
        if not vis and names:
            # a hidden object leaves the selection (#687): no highlight of it stays in the view, and Delete or
            # the Properties panel do not act on what the user no longer sees
            self.doc.select([s for s in self.doc.selection if s.obj not in names])
        self.view.restyle_all()
        self.model_tree.rebuild()

    def show_all(self) -> None:
        for o in self.des.objects:
            o.visible = True
        self.view.restyle_all()
        self.model_tree.rebuild()

    def toggle_wireframe(self) -> None:
        for n in self.doc.selected_objects():
            o = self.des.obj(n)
            o.wireframe = not o.wireframe
        self.view.restyle_all()

    def set_quality(self, q: str) -> None:
        self.doc.display_quality = q
        self.settings.setValue("modeler/display_quality", q)
        self.doc.cache.clear()
        self.doc.design_caches.clear()
        self.doc.rebuild()

    def _measure_items(self) -> list:
        return [("Position", lambda: self.start_draw("MeasurePosition")),
                ("Distance", lambda: self.start_draw("Measure")),
                ("Length (selected edges)", self.measure_length),
                ("Angle", lambda: self.start_draw("MeasureAngle")),
                ("Area (selected faces / objects)", self.measure_area),
                ("Volume (selected objects)", self.measure_volume)]

    def show_measure(self, what: str, rows: list) -> None:
        """Non-modal Measure Data window (Modeler > Measure)."""
        from PySide6.QtWidgets import QTableWidget, QTableWidgetItem, QHeaderView
        dlg = getattr(self, "_measure_dlg", None)
        if dlg is None:
            dlg = QDialog(self)
            dlg.setWindowTitle("Measure Data")
            dlg.setModal(False)
            lay = QVBoxLayout(dlg)
            dlg.table = QTableWidget(0, 2)
            dlg.table.setHorizontalHeaderLabels(["Quantity", "Value"])
            dlg.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
            dlg.table.verticalHeader().setVisible(False)
            lay.addWidget(dlg.table)
            dlg.resize(420, 260)
            self._measure_dlg = dlg
        t = dlg.table
        t.setRowCount(len(rows))
        for r, (k, v) in enumerate(rows):
            t.setItem(r, 0, QTableWidgetItem(k))
            t.setItem(r, 1, QTableWidgetItem(v))
        dlg.setWindowTitle(f"Measure Data: {what}")
        dlg.show()
        dlg.raise_()
        self.msgs.add("info", f"{what}: " + ", ".join(f"{k} {v}" for k, v in rows[:1]))

    def measure_length(self) -> None:
        s = LENGTH_UNITS[self.des.units]
        edges = [p for p in self.doc.selection if p.index >= 0 and self.doc.selection_mode == "edge"]
        if not edges:
            self.msgs.add("warning", "Select one or more edges (edge selection mode, E) to measure their length")
            return
        rows, tot = [], 0.0
        for p in edges:
            E = np.asarray(self.doc.tess[p.obj].edges[p.index], float)
            L = float(np.linalg.norm(np.diff(E, axis=0), axis=1).sum())
            tot += L
            rows.append((f"{p.obj} edge {p.index}", f"{L / s:.6g} {self.des.units}"))
        self.show_measure("Length", [("Total length", f"{tot / s:.6g} {self.des.units}")] + rows)

    def measure_area(self) -> None:
        s = LENGTH_UNITS[self.des.units]
        rows, tot = [], 0.0
        for p in self.doc.selection:
            t = self.doc.tess.get(p.obj)
            if t is None:
                continue
            if p.index >= 0 and self.doc.selection_mode == "face":
                a = float(t.face_area[p.index])
                rows.append((f"{p.obj} face {p.index}", f"{a / s ** 2:.6g} {self.des.units}^2"))
            elif p.index < 0:
                a = float(sum(t.face_area))
                rows.append((f"{p.obj} (surface)", f"{a / s ** 2:.6g} {self.des.units}^2"))
            else:
                continue
            tot += a
        if not rows:
            self.msgs.add("warning", "Select faces or objects to measure their area")
            return
        self.show_measure("Area", [("Total area", f"{tot / s ** 2:.6g} {self.des.units}^2")] + rows)

    def measure_volume(self) -> None:
        s = LENGTH_UNITS[self.des.units]
        rows, tot = [], 0.0
        for n in self.doc.selected_objects():
            t = self.doc.tess.get(n)
            if t is None or t.dim < 3:
                continue
            tot += t.volume
            rows.append((n, f"{t.volume / s ** 3:.6g} {self.des.units}^3"))
        if not rows:
            self.msgs.add("warning", "Select one or more solid objects to measure their volume")
            return
        self.show_measure("Volume", [("Total volume", f"{tot / s ** 3:.6g} {self.des.units}^3")] + rows)

    def set_movement_mode(self, mode: str) -> None:
        self.view.movement_mode = mode
        self.settings.setValue("modeler/movement_mode", mode)
        if self.move_combo.currentText() != mode:
            self.move_combo.setCurrentText(mode)

    def set_drawing_plane(self, plane: str) -> None:
        """Working plane for drawing (XY / YZ / XZ in the Draw ribbon)."""
        plane = {"ZX": "XZ"}.get(plane, plane)
        if plane not in ("XY", "YZ", "XZ"):
            return
        v = self.view
        v.grid_plane = plane
        v.update_grid()
        if v.draw is not None:
            v._update_preview()
        v.request_render()
        if hasattr(self, "plane_combo") and self.plane_combo.currentText() != plane:
            self.plane_combo.blockSignals(True)
            self.plane_combo.setCurrentText(plane)
            self.plane_combo.blockSignals(False)
        if hasattr(self, "plane_label"):
            self.plane_label.setText(f"Plane: {plane}")
        self.settings.setValue("grid/plane", plane)

    def snap_mode(self) -> None:
        dlg = SnapModeDialog(self.view, self)
        if dlg.exec() == QDialog.Accepted:
            dlg.apply()
            self._save_window_settings()

    def set_new_objects_model(self, model: bool) -> None:
        """Model / Non Model for newly drawn objects (non-model objects are not simulated)."""
        self.new_objects_model = bool(model)
        self.settings.setValue("modeler/new_objects_model", self.new_objects_model)
        for w, on in ((self.a_model, model), (self.a_nonmodel, not model)):
            w.blockSignals(True)
            w.setChecked(on)
            w.blockSignals(False)
        if hasattr(self, "model_combo") and self.model_combo.currentIndex() != (0 if model else 1):
            self.model_combo.blockSignals(True)
            self.model_combo.setCurrentIndex(0 if model else 1)
            self.model_combo.blockSignals(False)

    def solved_setups(self) -> list[str]:
        """Setups of the active design with a finished solution on disk."""
        if not self.doc.project.path:
            return []
        out = []
        from ..solver.results import ResultStore
        for st in self.des.setups:
            try:
                d = ResultStore(result_dir(self.doc, st.name)).read_json("status.json", {}) or {}
            except Exception:  # noqa: BLE001
                d = {}
            if d.get("state") == "done":
                out.append(st.name)
        return out

    def _model_flag_for_new(self) -> bool | None:
        """Model flag of a new object. With solutions present ask whether to create it as a
        non-model object so the solutions stay valid. None = cancelled."""
        if not self.new_objects_model:
            return False
        solved = self.solved_setups()
        if not solved or not self.ask_non_model:
            return True
        from PySide6.QtWidgets import QCheckBox
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Create Object")
        box.setText("The design has solutions (" + ", ".join(solved) + ").\n\n"
                    "Create the new object as a Non Model object? Non Model objects are not part of the "
                    "simulation, so the existing solutions stay valid; use them for field plots and markers.\n\n"
                    "A Model object changes the geometry and the design has to be solved again.")
        nm = box.addButton("Non Model", QMessageBox.YesRole)
        box.addButton("Model", QMessageBox.NoRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(nm)
        cb = QCheckBox("Don't ask again")
        box.setCheckBox(cb)
        box.exec()
        if cb.isChecked():
            self.ask_non_model = False
            self.settings.setValue("modeler/ask_non_model", False)
        if box.clickedButton() is nm:
            if cb.isChecked():          # don't ask again means: keep drawing Non Model objects
                self.set_new_objects_model(False)
            return False
        if box.buttonRole(box.clickedButton()) == QMessageBox.NoRole:
            return True
        return None

    def grid_settings(self) -> None:
        dlg = GridDialog(self.view, self)
        if dlg.exec() == QDialog.Accepted:
            dlg.apply()
            self.set_drawing_plane(self.view.grid_plane)
            self._save_window_settings()

    def set_units(self) -> None:
        units = ["nm", "um", "mm", "cm", "meter", "mil", "in"]
        u, ok = QInputDialog.getItem(self, "Set Model Units", "Select units:", units,
                                     units.index(self.des.units) if self.des.units in units else 2, False)
        if not ok or u == self.des.units:
            return
        rescale = QMessageBox.question(self, "Units", "Rescale the model to the new units?\n"
                                                      "(No keeps the numbers and changes the dimensions)",
                                       QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes
        self.doc.checkpoint()
        old = self.des.units
        self.des.units = u
        if rescale:
            # unitless numbers are in model units: add explicit units to keep the geometry
            for o in self.des.objects:
                for c in o.history:
                    for p in schema.GEOMETRY.get(c.kind, []):
                        if p.type in ("length", "point", "vector", "points") and c.kind != "CreateRegion":
                            c.props[p.name] = _attach_unit(c.props.get(p.name, ""), old)
        self.doc.commit("model")

    def assign_material(self) -> None:
        objs = self.selected_objects(1)
        if not objs:
            return
        objs, others = material_targets(self.doc, objs)
        if not objs:
            QMessageBox.information(self, "Assign Material",
                                    "Sheets and lines have no material. Assign a boundary such as Finite "
                                    "Conductivity or Impedance instead.")
            return
        if others:
            self.msgs.add("info", f"Assign Material: skipped sheets/lines {', '.join(others)}")
        if getattr(self, "_materials_open", False):       # repeated clicks while it opens: one dialog only
            return
        self._materials_open = True
        try:
            dlg = MaterialsDialog(self.doc, self, self.des.obj(objs[0]).material)
            ok = dlg.exec() == QDialog.Accepted and dlg.selected()
        finally:
            self._materials_open = False
        if not ok:
            return
        self.doc.checkpoint()
        mat = self.doc.project.material(dlg.selected())
        for n in objs:
            o = self.des.obj(n)
            o.material = mat.name
            o.color = mat.color
            o.solve_inside = not is_conductor(mat)
        self.doc.commit("model")

    def edit_materials(self) -> None:
        if getattr(self, "_materials_open", False):       # repeated clicks while it opens: one dialog only
            return
        self._materials_open = True
        try:
            MaterialsDialog(self.doc, self).exec()
        finally:
            self._materials_open = False
        self.project_tree.rebuild()

    def export_3d_view(self) -> None:
        """Modeler > Export > 3D View: a picture or shapes for a document (gui/view_export.py)."""
        from . import busy
        from .view_export import export_view
        from .view_export_dialog import ViewExportDialog, with_extension
        dlg = ViewExportDialog(self.view, self.settings, self)
        if dlg.exec() != QDialog.Accepted:
            return
        opt, ext = dlg.options(), dlg.extension()
        path, _ = QFileDialog.getSaveFileName(self, "Export 3D View", f"{self.des.name}.{ext}",
                                              f"{ext.upper()} (*.{ext})")
        if not path:
            return
        path = with_extension(path, ext)
        try:
            with busy.blocking():
                r = export_view(self.view, path, opt)
        except (OSError, ValueError, RuntimeError) as e:
            QMessageBox.warning(self, "Export 3D View", f"The view could not be exported: {e}")
            return
        what = f"{r.width} x {r.height} pixels" if ext == "png" else f"{r.width_mm:.1f} mm wide"
        also = f" and {os.path.basename(r.tex_path)} (in the paper: \\input{{{os.path.basename(r.tex_path)}}})" \
            if r.tex_path else ""
        self.msgs.add("info", f"Exported {path}{also}, {what}" + (f"; {r.note}" if r.note else ""))

    def screenshot(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Screenshot", "model.png", "PNG (*.png)")
        if path:
            self.view.screenshot(path)

    # ==========================================================================================
    # simulation definitions
    # ==========================================================================================
    def solution_type(self) -> None:
        dlg = SolutionTypeDialog(self.doc, self)
        if dlg.exec() == QDialog.Accepted:
            self.doc.checkpoint()
            self.des.settings.update(dlg.result())
            if schema.is_planar(self.des):
                from ..solver.planar import add_boards
                from . import busy
                with busy.blocking():
                    infinite = {s: why for s, why in add_boards(self.doc.project, self.des).items() if why}
                for s, why in infinite.items():
                    self.msgs.add("info", f"{s}: Board is 'Infinite', {why}")
            self.doc.commit("settings", geometry=False)
            self._check_port_backing()

    def _check_port_backing(self) -> None:
        """Wave ports left with the solved region on both sides (e.g. after switching Auto Open on): an error
        right away, with the way to fix it (#723)."""
        from ..model.portcap import interior_message, interior_wave_ports
        try:
            bad = interior_wave_ports(self.doc.project, self.des, self.doc.tess)
        except Exception:  # noqa: BLE001
            return
        if not bad:
            return
        for name in bad:
            self.msgs.add("error", interior_message(name, self.des))
        QMessageBox.warning(self, "Wave port needs a PEC backing",
                            interior_message(bad[0], self.des)
                            + ("" if len(bad) == 1 else f"\n\nThe same holds for: {', '.join(bad[1:])}.")
                            + "\n\nRight-click the port in the project tree > PEC Backing... adds the box, with a "
                              "preview of its side, or ends the air at the port plane (closed model).")

    def differential_pairs(self) -> None:
        """Simulation > Differential Pairs: pairs of terminals for the Diff/Comm report quantities."""
        import json
        from .terminal_dialogs import DiffPairsDialog
        dlg = DiffPairsDialog(self.doc, self)
        if dlg.exec() == QDialog.Accepted:
            self.doc.checkpoint()
            pairs = dlg.pairs()
            self.des.settings["DifferentialPairs"] = json.dumps(pairs) if pairs else ""
            self.doc.commit("settings", geometry=False)
            self.msgs.add("info", f"{len(pairs)} differential pair(s): report quantities "
                          + ", ".join(f"Diff{k + 1}/Comm{k + 1}" for k in range(len(pairs))) if pairs
                          else "Differential pairs removed")

    def port_field_display(self, port: str, mode: int = 1) -> None:
        """The mode field of a wave port on its face (from the newest solution with port fields)."""
        from .terminal_dialogs import port_field_meshes
        try:
            meshes, info = port_field_meshes(self.doc, port, mode=mode)
        except Exception as e:  # noqa: BLE001
            self.msgs.add("error", f"Port field display: {e}")
            return
        name = f"Port field {port}"
        self.view.set_overlay(name, meshes)
        self._overlay_info[name] = info
        self.tabs.setCurrentIndex(0)
        self.hint.setText(info)
        self.msgs.add("info", info)

    def _selection_refs(self) -> tuple[list[FaceRef], list[str]]:
        mode = self.doc.selection_mode
        if mode == "face":
            return [FaceRef(s.obj, s.index) for s in self.doc.selection], []
        if mode == "object":
            return [], self.doc.selected_objects()
        return [], []

    def _plot_selection(self) -> tuple[list[FaceRef], list[str]]:
        """Field plot targets: faces, objects, and polylines picked by one of their edges (E mode)."""
        faces, objs = self._selection_refs()
        if not faces and not objs and self.doc.selection_mode == "edge":
            for s in self.doc.selection:
                t = self.doc.tess.get(s.obj)
                if t is not None and t.dim <= 1 and s.obj not in objs:
                    objs.append(s.obj)
        return faces, objs

    def assign(self, family: str, kind: str) -> None:
        faces, objs = self._selection_refs()
        edges: list[FaceRef] = []
        if kind == "Length Based On Edges":
            edges = [FaceRef(s.obj, s.index) for s in self.doc.selection
                     if self.doc.selection_mode == "edge" and s.index >= 0]
            if not edges:
                QMessageBox.information(self, "Assign", "Select one or more edges first (press E).")
                return
            faces, objs = [], []
        if kind not in ("Incident Plane Wave", "Length Based On Edges") and not faces and not objs:
            QMessageBox.information(self, "Assign", "Select faces (F) or objects/sheets (O) first.")
            return
        if family == "mesh" and kind == "Length Based Inside Selection" and faces:
            QMessageBox.information(self, "Assign", "Inside selection needs objects (press O).")
            return
        lists = {"boundary": self.des.boundaries, "excitation": self.des.excitations, "mesh": self.des.mesh_ops}
        props = schema.defaults(schema.assignment_props(family, kind))
        if family == "excitation" and "PortNumber" in props:
            num = self.des.next_port_number()
            props["PortNumber"] = str(num)
            base = str(num)
        else:
            base = {"Perfect E": "PerfE1", "Perfect H": "PerfH1", "Finite Conductivity": "FiniteCond1",
                    "Impedance": "Imped1", "Lumped RLC": "LumpRLC1", "Radiation": "Rad1", "PML": "PML1",
                    "Symmetry": "Sym1", "Primary": "Primary1", "Secondary": "Secondary1",
                    "Layered Impedance": "LayeredImp1", "Incident Plane Wave": "IncPWave1"}.get(
                kind, kind.split()[0] + "1")
        a = Assignment(self.des.unique_name(base), kind, props, faces=faces, objects=objs, edges=edges)
        if kind == "Lumped Port" or kind == "Lumped RLC":
            line = self._auto_integration_line(faces, objs)
            if line:
                a.props["IntegrationLine"] = self._line_on_object(a, line)
        backing: list = []
        if not edit_assignment(self, self.doc, family, a, backing=backing):
            return
        self.doc.checkpoint()
        lists[family].append(a)
        if backing:
            self._add_backing(backing)
        else:
            self.doc.commit({"boundary": "boundaries", "excitation": "excitations", "mesh": "mesh"}[family],
                            geometry=False)
        self.view.show_assignments([a])
        self.msgs.add("info", f"Assigned {kind} '{a.name}'")

    def _add_backing(self, plans: list) -> None:
        """PEC boxes behind wave ports, or the air region ended at the port plane (PEC Backing tab of the port),
        part of the change that is being committed."""
        from ..model.portcap import Closing, add_backing, close_at_port
        for plan in plans:
            if isinstance(plan, Closing):
                self.msgs.add("info", close_at_port(self.doc.project, self.des, plan))
                continue
            o = add_backing(self.des, plan)
            self.msgs.add("info", f"PEC backing '{o.name}' behind port '{plan.port}' ({plan.side_label}, "
                                  f"{plan.thickness})")
        self.doc.commit("all")

    def _face_triangles(self, obj: str, face: int = -1):
        """points and triangles of one face (face < 0: the whole object) of the display tessellation."""
        t = self.doc.tess.get(obj)
        if t is None:
            return None
        tris = t.tris if face < 0 else t.tris[t.tri_face == face]
        return np.asarray(t.points, float), tris

    def _conductor_surfaces(self, skip: set[str]) -> dict[str, np.ndarray]:
        """surface triangles of every conductor: objects of a conducting material and faces/objects with a
        Perfect E or Finite Conductivity boundary."""
        out: dict[str, list] = {}

        def add(obj, face=-1):
            if obj in skip:
                return
            ft = self._face_triangles(obj, face)
            if ft is not None and len(ft[1]):
                out.setdefault(obj, []).append(ft[0][ft[1]])
        for o in self.des.live_objects():
            try:
                if o.model and is_conductor(self.doc.project.material(o.material)):
                    add(o.name)
            except KeyError:
                pass
        for b in self.des.boundaries:
            if b.enabled and b.kind in ("Perfect E", "Finite Conductivity"):
                for f in b.faces:
                    add(f.obj, f.face)
                for o in b.objects:
                    add(o)
        return {k: np.concatenate(v) for k, v in out.items()}

    def _auto_integration_line(self, faces, objs) -> str:
        """Integration line of a lumped port/RLC sheet: from the centre of its contact with one conductor to
        the centre of its contact with the other; without two touching conductors across the shorter side of
        the sheet (centre to centre)."""
        from ..model.portline import between_conductors
        parts = [self._face_triangles(f.obj, f.face) for f in faces] + [self._face_triangles(o) for o in objs]
        parts = [p for p in parts if p is not None and len(p[1])]
        if parts:
            pts, tris, n = [], [], 0
            for P, T in parts:
                pts.append(P)
                tris.append(T + n)
                n += len(P)
            try:
                line = between_conductors(np.concatenate(pts), np.concatenate(tris),
                                          self._conductor_surfaces({f.obj for f in faces} | set(objs)))
            except Exception:  # noqa: BLE001
                line = None
            if line is not None:
                return f"{self._pt(line[0])};{self._pt(line[1])}"
        boxes = []
        for f in faces:
            t = self.doc.tess.get(f.obj)
            if t is not None and f.face >= 0:
                pts = t.points[np.unique(t.tris[t.tri_face == f.face])]
                boxes.append(np.r_[pts.min(0), pts.max(0)])
        for o in objs:
            t = self.doc.tess.get(o)
            if t is not None:
                boxes.append(np.array(t.bbox))
        if not boxes:
            return ""
        b = np.array(boxes)
        lo, hi = b[:, :3].min(0), b[:, 3:].max(0)
        ext = hi - lo
        nz = [i for i in np.argsort(ext) if ext[i] > 1e-12 * max(ext.max(), 1e-30)]
        if len(nz) < 2:
            return ""
        h = nz[0]
        c = (lo + hi) / 2
        p0, p1 = c.copy(), c.copy()
        p0[h], p1[h] = lo[h], hi[h]
        return f"{self._pt(p0)};{self._pt(p1)}"

    def delete_all(self, family: str) -> None:
        self.doc.checkpoint()
        if family == "boundary":
            self.des.boundaries = []
        else:
            self.des.excitations = []
        self.doc.commit("boundaries", geometry=False)

    def add_setup(self, eigen: bool = False) -> None:
        static = schema.is_static(self.des)
        eigen = eigen and not static and not schema.is_planar(self.des)
        s, note = Setup(self.des.unique_name("Setup1"), eigen=eigen), ""
        if static:
            s.props = schema.defaults(schema.static_setup(self.des))
            s.props["Solver"] = self.settings.value("hpc/default_solver", "Auto")
        elif schema.is_planar(self.des):
            s.props = schema.defaults(schema.PLANAR_SETUP)
            s.props["Board"], note = self._new_board()
        elif eigen:
            s.props = schema.defaults(schema.EIGEN_SETUP)
        else:
            s.props["Solver"] = self.settings.value("hpc/default_solver", "Auto")
        if edit_setup(self, self.doc, s, note):
            if schema.is_planar(self.des) and s.props["Board"] == "As drawn":
                self._check_board(s)
            self.doc.checkpoint()
            self.des.setups.append(s)
            if eigen:
                self.des.settings["SolutionType"] = "Eigenmode"
            self.doc.commit("analysis", geometry=False)

    def _new_board(self, frequency: float | None = None) -> tuple[str, str]:
        """The option Board that suits a new planar setup and, for 'Infinite', why (planar.new_board)."""
        from ..solver.planar import new_board
        from . import busy
        with busy.blocking():
            return new_board(self.doc.project, self.des, frequency)

    def _check_board(self, s: Setup) -> None:
        """Asks for the infinite board, or the coarse mesh, where a new setup cannot be solved as drawn, e.g. a large array
        at the frequency just entered."""
        from ..solver.planar import TOO_LARGE
        if s.props.get("MeshLevel") == "Coarse":
            return
        try:
            board, why = self._new_board(self.doc.evaluator().freq(s.props["Frequency"]))
        except Exception:  # noqa: BLE001 - the frequency is checked with the setup
            return
        answer = self._ask_board(why, why.startswith(TOO_LARGE)) if board == "Infinite" else ""
        if answer == "Infinite Board":
            s.props["Board"] = board
        elif answer == "Coarse Mesh":
            s.props["MeshLevel"] = "Coarse"

    def _ask_board(self, why: str, coarse: bool) -> str:
        """The button chosen for a board that does not suit 'As drawn': 'Infinite Board', 'Coarse Mesh' or 'Keep'."""
        box = QMessageBox(QMessageBox.Question, "Planar Solution Setup", f"'As drawn' does not suit this board: {why}.", parent=self)
        box.addButton("Infinite Board", QMessageBox.AcceptRole)
        if coarse:
            box.addButton("Coarse Mesh", QMessageBox.AcceptRole)
            box.setInformativeText("Infinite Board: for the S-parameters of a board with a ground under all of it.\n"
                                   "Coarse Mesh: for the emission, the currents and the inductances of the board as drawn.")
        box.addButton("Keep", QMessageBox.RejectRole)
        box.exec()
        return box.clickedButton().text() if box.clickedButton() is not None else "Keep"

    def add_sweep(self, setup_name: str | None = None) -> None:
        if not self.des.setups:
            QMessageBox.information(self, "Sweep", "Add a solution setup first.")
            return
        st = self.des.setup(setup_name) if setup_name else self.des.setups[0]
        sw = Sweep("Sweep" if not st.sweeps else f"Sweep{len(st.sweeps) + 1}")
        sw.props["Start"] = "1GHz"
        try:
            text = st.props.get("Frequency", "5GHz")
            f, w = self.doc.evaluator().freq(text), self.doc.evaluator().wavelength(text)
            sw.props["Start"] = f"{f * 0.5 / 1e9:g}GHz"
            sw.props["Stop"] = f"{f * 1.5 / 1e9:g}GHz"
            sw.props["Step"] = f"{f / 100 / 1e9:g}GHz"
            if w is not None:           # a setup at a wavelength: 50 nm to both sides of 1550 nm
                side = 10 ** math.floor(math.log10(w / 20)) * 5
                sw.props.update(Start=f"{(w - side) * 1e9:g}nm", Stop=f"{(w + side) * 1e9:g}nm",
                                Step=f"{side / 5 * 1e9:g}nm")
        except Exception:  # noqa: BLE001
            pass
        if edit_sweep(self, self.doc, sw):
            self.doc.checkpoint()
            st.sweeps.append(sw)
            self.doc.commit("analysis", geometry=False)

    def _farfield(self, sphere: str | None = None):
        """Far field quantities of the last adaptive pass at its (first) frequency, sphere name, setup name."""
        from ..solver.ffquant import excited_quantities
        from .radiation import load
        st, ff, label, sph, setup = load(self.doc, "LastAdaptive", sphere)
        return excited_quantities(st, self.des, ff, label, 0, ev=self.doc.evaluator()), sph, setup

    def antenna_parameters(self, sphere: str | None = None) -> None:
        """Radiation > Compute Antenna Parameters."""
        from .reports import antenna_parameters
        try:
            q, sph, setup = self._farfield(sphere)
        except Exception as e:  # noqa: BLE001
            self.msgs.add("error", str(e))
            return
        self.show_measure(f"Antenna Parameters: {sph} ({setup} : LastAdaptive)", antenna_parameters(q))

    def radiation_menu(self, menu) -> None:
        """right click > Plot Radiation Field: overlay one of the 3D polar plot reports on the model."""
        polar = [r for r in self.des.reports if r.kind == "3D Polar Plot"]
        pw = not self.des.ports() and any(e.kind == "Incident Plane Wave" and e.enabled for e in self.des.excitations)
        rm = menu.addMenu("Plot Radiation Field")
        rm.setEnabled(bool(self.des.spheres))
        for r in polar:
            tr = r.traces[0] if r.traces else ("dBsm(BistaticRCSTotal)" if pw else "dB(GainTotal)")
            rm.addAction(f"{r.name}: {tr}", lambda _=False, r=r, tr=tr: self.overlay_pattern(r.props.get("sphere") or None, tr))
        if polar:
            rm.addSeparator()
        default = "dBsm(BistaticRCSTotal)" if pw else "dB(GainTotal)"
        for sp in self.des.spheres:
            rm.addAction(f"{sp.name}: {default}", lambda _=False, n=sp.name: self.overlay_pattern(n, default))
        rm.addSeparator()
        rads = [p.name for p in self.des.field_plots if p.quantity == "RadiationField"]
        if rads:
            rm.addAction("Delete Radiation Fields", lambda: self._delete_radiation(rads))

    def _delete_radiation(self, names: list[str]) -> None:
        self.doc.checkpoint()
        self.des.field_plots = [p for p in self.des.field_plots if p.name not in names]
        for n in names:
            self.view.remove_overlay(n)
        self.doc.commit("all", geometry=False)

    def overlay_pattern(self, sphere: str | None = None, quantity: str | None = None, ask: bool = True) -> None:
        """Plot Radiation Field: a 3D pattern on the model, listed under Field Overlays. ask False: with the
        default settings (Properties of the far field setup)."""
        from . import radiation
        fp = self._new_pattern(sphere, quantity)
        if ask and not radiation.edit_dialog(self, self.doc, fp, "Plot Radiation Field"):
            return
        self.doc.checkpoint()
        self.des.field_plots.append(fp)
        self.doc.commit("fields", geometry=False)
        self.show_field_plot(fp.name)

    def _new_pattern(self, sphere: str | None, quantity: str | None):
        from . import radiation
        sphere = sphere or (self.des.spheres[0].name if self.des.spheres else "")
        names = {p.name for p in self.des.field_plots}
        i = 1
        while f"RadiationField{i}" in names:
            i += 1
        return FieldPlot(f"RadiationField{i}", "RadiationField", radiation.resolve(self.doc, "LastAdaptive", sphere),
                         props={"sphere": sphere, "trace": quantity or radiation.default_trace(self.des),
                                **radiation.DEFAULTS})

    def plot_site_field(self, kind: str, solution: str = "", ask: bool = True, **props) -> None:
        """A plot of a board in operation on the model: the emission in all directions, or the magnetic field over the board."""
        from . import site_fields as SF
        why = SF.reason(self.doc, kind)
        if why:
            QMessageBox.information(self, "Plot", why)
            return
        names = {p.name for p in self.des.field_plots}
        sols = SF.solutions(self.doc, kind)
        fp = FieldPlot(next(f"{kind}{i}" for i in range(1, 999) if f"{kind}{i}" not in names), kind,
                       solution or next((s for s in sols if not s.endswith("LastAdaptive")), sols[0] if sols else ""),
                       props={**SF.default(self.doc, kind), **props})
        if ask and not SF.edit_dialog(self, self.doc, fp, "Plot the Emission in 3D" if kind == SF.EMISSION else "Plot the Magnetic Field over the Board"):
            return
        self.doc.checkpoint()
        self.des.field_plots.append(fp)
        self.doc.commit("fields", geometry=False)
        self.show_field_plot(fp.name)

    def _modify_site_field(self, name: str) -> bool:
        """The settings of such a plot; False: the plot is another one."""
        from . import site_fields as SF
        fp = next((p for p in self.des.field_plots if p.name == name and p.quantity in SF.KINDS), None)
        if fp is None:
            return False
        new = copy.deepcopy(fp)
        if SF.edit_dialog(self, self.doc, new, f"Modify {fp.name}"):
            self.doc.checkpoint()
            self.view.remove_overlay(fp.name)
            if new.name in {p.name for p in self.des.field_plots if p is not fp}:
                new.name = fp.name
            fp.name, fp.solution, fp.props = new.name, new.solution, new.props
            self.doc.commit("fields", geometry=False)
            self.show_field_plot(fp.name)
        return True

    def _pattern_requested(self, sphere: str) -> None:
        """Properties of a far field setup > Show on the model."""
        from . import radiation
        if radiation.solutions(self.doc, sphere):
            self.overlay_pattern(sphere, ask=False)
        else:
            self.msgs.add("info", f"No far field data for '{sphere}' yet: analyze the design first")
        self.props.follow_plots(force=True)

    def _modify_radiation(self, fp) -> None:
        from . import radiation
        new = copy.deepcopy(fp)
        if radiation.edit_dialog(self, self.doc, new, f"Modify {fp.name}"):
            self.doc.checkpoint()
            fp.solution, fp.props = new.solution, new.props
            self.doc.commit("fields", geometry=False)
            self.show_field_plot(fp.name)

    def _plot_edited(self, old: str, new: str) -> None:
        """Settings of a plot changed in Properties: the view follows. Deferred, because the change comes from an
        editor of the panel; several changes in a row are drawn once."""
        if self.anim_plot == old:
            self.anim_plot = new
        todo = self.__dict__.setdefault("_plots_edited", {})
        todo.pop(new, None)
        todo[new] = True
        QTimer.singleShot(0, self._draw_edited_plots)

    def _draw_edited_plots(self) -> None:
        todo, self._plots_edited = self.__dict__.get("_plots_edited", {}), {}
        for n in todo:
            self.show_field_plot(n)

    def _redraw_patterns(self, sphere: str) -> None:
        """The angles of a far field setup changed: its patterns on screen are computed again."""
        def draw():
            for p in list(self.des.field_plots):
                if p.quantity == "RadiationField" and p.props.get("sphere") == sphere \
                        and p.name in self.view.overlay_actors:
                    self.show_field_plot(p.name, focus=False)
        QTimer.singleShot(0, draw)

    @staticmethod
    def _plot_settings(fp) -> str:
        return repr((fp.quantity, fp.solution, fp.faces, fp.objects, fp.plane, sorted(fp.props.items())))

    def _redraw_changed_plots(self) -> None:
        """After undo, redo or a change from outside: the plots on screen whose settings are others now."""
        for p in list(self.des.field_plots):
            if p.name in self.view.overlay_actors and self._drawn_plots.get(p.name) not in (None, self._plot_settings(p)):
                if p.name in self.anim_bar.names:
                    self.anim_bar.close_player()
                self._draw_field_plot(p.name, loud=False)

    def add_sphere(self) -> None:
        sp = InfiniteSphere(f"Infinite Sphere{len(self.des.spheres) + 1}")
        if edit_sphere(self, self.doc, sp):
            self.doc.checkpoint()
            self.des.spheres.append(sp)
            self.doc.commit("radiation", geometry=False)

    def add_emission(self) -> None:
        """Insert Emission Setup: the test site of an emission report."""
        from .dialogs import edit_emission
        if not schema.has_signals(self.des):
            QMessageBox.information(self, "Emission Setup", "The emission needs a Modal or Planar MoM design with ports.")
            return
        names = {e.name for e in self.des.emissions}
        es = EmissionSetup(next(f"Emission{i}" for i in range(1, 999) if f"Emission{i}" not in names))
        snapshot = self.doc.project.to_dict()
        if edit_emission(self, self.doc, es, new=True):
            self.des.emissions.append(es)
            self.doc.undo_stack.append(snapshot)
            self.doc.commit("all", geometry=False)

    def emc_test(self, name: str | None = None) -> None:
        """Results > EMC Test: the standard, the distance and the board on the table; makes the emission setup and its reports, or
        changes the setup of that name."""
        from ..model.emission_sweep import prepare
        from .dialogs import default_solver
        from .emc_test import EmcTestDialog, setup_name
        if not schema.has_signals(self.des) or not self.des.ports():
            QMessageBox.information(self, "EMC Test", "The emission needs a Modal or Planar MoM design with ports.")
            return
        es = next((e for e in self.des.emissions if e.name == name), None)
        dlg = EmcTestDialog(self, self.doc, es.props if es is not None else None, new=es is None)
        if dlg.exec() != QDialog.Accepted:
            return
        self.doc.checkpoint()
        if es is None:
            es = EmissionSetup(setup_name(dlg.props, {e.name for e in self.des.emissions}))
            self.des.emissions.append(es)
        es.props = dict(dlg.props)
        added = prepare(self.doc.project, self.des, default_solver())[0] if dlg.sweep is not None and dlg.sweep.isChecked() else None
        self.doc.commit("all", geometry=False)
        made = []
        for kind, angles in dlg.reports():
            self.create_report(kind, quiet=True, props={"emission": es.name, **({"angles": angles} if angles else {})})
            made.append(self.des.reports[-1].name)
        self._emission_edited()
        if made:
            self.open_report(made[0])
        self._emc_steps(added)
        self._emission_edited()

    def _emc_steps(self, added: Setup | None) -> None:
        """What is still to do for an EMC test, one after the other: the signals of the ports, then the analysis."""
        from ..model import emission_sweep, signals as SG
        from .reports import emission_solution_list
        if SG.check(self.des, self.doc.evaluator()):         # no signals yet, or the levels and edges of the switches of an imported board
            self.edit_sources(signals=True)
        for wrong in (SG.check(self.des, self.doc.evaluator()), emission_sweep.closed(self.des)):
            if wrong:
                self.msgs.add("warning", f"EMC Test: {wrong}")
        st = added or emission_sweep.setup(self.des, self.doc.evaluator())
        if st is None or (added is None and emission_solution_list(self.doc)):
            return
        if QMessageBox.question(self, "EMC Test", f"The reports show the emission once '{st.name}' is solved. Analyze it now?\n\n"
                                "The signals can still be changed afterwards, without another solution.") == QMessageBox.Yes:
            self.analyze([st.name])
        else:
            self.msgs.add("info", f"EMC Test: analyze '{st.name}', then the reports show the emission")

    def _emission_edited(self) -> None:
        for r in self.des.reports:
            if r.kind.startswith("Emission") and r.name in self.report_tabs:
                self.report_tabs[r.name].refresh()

    def _plot_at(self, what: str, solution: str, f: float) -> None:
        """At a frequency of an emission report: its 3D pattern on the model, or make it the solution frequency."""
        from . import radiation
        if what == "near":
            self.plot_site_field("NearMagneticField", solution, ask=False, freq=f"{f / 1e6:.7g}MHz")
            return
        if what in ("angle", "cuts", "emission3d"):
            tab = self.sender()
            name = tab.report.props.get("emission", "") if getattr(tab, "report", None) is not None else ""
            if what == "emission3d":
                self.plot_site_field("EmissionPattern", solution, ask=False, freq=f"{f / 1e6:.7g}MHz", **({"emission": name} if name else {}))
                return
            self.create_report("Emission Angle" if what == "angle" else "Emission Pattern", props={"freq": f"{f / 1e6:.7g}MHz", **({"emission": name} if name else {})})
            return
        if what == "pattern":
            fp = self._new_pattern(None, None)
            fp.solution = solution
            k = radiation.frequencies(self.doc, solution, fp.props["sphere"])
            fp.props["freq"] = repr(min((x for _, x in k), key=lambda x: abs(x - f)))
            fp.props["trace"] = "dB(rETotal)"
            self.doc.checkpoint()
            self.des.field_plots.append(fp)
            self.doc.commit("fields", geometry=False)
            self.show_field_plot(fp.name)
            return
        st = self.des.setup(solution.partition(":")[0].strip())
        text = f"{round(f / 1e6, 3):g}MHz"
        if QMessageBox.question(self, "Solution Frequency", f"Set the solution frequency of '{st.name}' to {text}? Currents and "
                                "fields are stored at this frequency. The setup has to be analyzed again.") != QMessageBox.Yes:
            return
        self.doc.checkpoint()
        st.props["Frequency"] = text
        self.doc.commit("analysis", geometry=False)

    def solid_overlaps(self):
        """Exact check of overlapping model solids (model.validate.Overlap), None if it failed."""
        from ..kernel import occ as K
        from ..model.validate import classify_overlaps, overlap_candidates
        from ..solver import scaling
        names = overlap_candidates(self.doc.project, self.des, self.doc.tess)
        from . import busy
        try:
            boxes = {n: self.doc.tess[n].bbox for n in names}
            ev = scaling.enlarged(self.des, self.doc.evaluator())
            return busy.run(lambda: classify_overlaps(self.doc.project, self.des,
                                                      K.solid_overlaps(self.des, ev, names, boxes=boxes)),
                            "Checking for overlapping solids ...", self._status_text)
        except Exception as e:  # noqa: BLE001
            self.msgs.add("warning", f"Overlap check failed: {e}")
            return None

    def resolve_overlaps(self, ovs) -> None:
        """Subtract the winner of each overlap from the loser (as Subtract with Clone tool objects), so the
        model shows the material the solver uses there. Objects that win elsewhere are cut first, so their
        clones carry their own cuts."""
        todo, order = list(ovs), []
        while todo:
            ready = [o for o in todo if not any(p.loser == o.winner for p in todo)] or todo[:1]
            order += ready
            todo = [o for o in todo if o not in ready]
        self.doc.checkpoint()
        for ov in order:
            c = copy.deepcopy(self.des.obj(ov.winner))
            c.name = self.des.unique_name(ov.winner + "_tool")
            c.consumed_by = ov.loser
            self.des.objects.append(c)
            self.des.obj(ov.loser).history.append(Command.new("Subtract", Tools=c.name, KeepOriginals="True"))
            self.msgs.add("info", f"Overlap resolved: '{ov.winner}' subtracted from '{ov.loser}'")
        self.doc.commit("model")
        self.doc.select([Pick(n) for n in dict.fromkeys(o.loser for o in order)])
        self.validation_check()

    def preflight(self) -> bool:
        """Validation before a solve, with the exact overlap check; on errors (e.g. overlapping objects of
        different materials) the Validation Check dialog opens and nothing is solved."""
        from ..model.validate import validate
        ovs = self.solid_overlaps()
        checks = validate(self.doc.project, self.des, self.doc.tess, self.doc.errors, ovs)
        if not any(c.level == "error" for c in checks):
            return True
        self.msgs.add("error", "Validation check failed; see the Validation Check dialog")
        dlg = ValidationDialog(self.doc, self, ovs, self.resolve_overlaps)
        dlg.messageActivated.connect(self.goto_message)
        dlg.exec()
        return False

    def sheet_placement(self):
        """Sheets through conductors or ending inside solids (kernel.occ.sheet_placement), None if it failed or if there is no
        tetrahedral mesh that they would matter for."""
        if schema.is_planar(self.des):
            return None
        from ..kernel import occ as K
        from ..model.materials import is_conductor
        from ..solver import scaling
        from . import busy
        try:
            ev = scaling.enlarged(self.des, self.doc.evaluator())
            return busy.run(lambda: K.sheet_placement(
                self.des, ev, lambda n: is_conductor(self.doc.project.material(self.des.obj(n).material))),
                "Checking sheets ...", self._status_text)
        except Exception as e:  # noqa: BLE001
            self.msgs.add("warning", f"Sheet check failed: {e}")
            return None

    def validation_check(self) -> bool:
        dlg = ValidationDialog(self.doc, self, self.solid_overlaps(), self.resolve_overlaps, self.sheet_placement())
        dlg.messageActivated.connect(self.goto_message)
        dlg.setModal(False)
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.show()
        dlg.raise_()
        return dlg.ok

    def _first_start_note(self) -> None:
        """Solver kernels not compiled yet on this machine (Hertzon started without the setup's warm-up,
        e.g. from a pip installation or after an update): say so before the first solve takes longer."""
        try:
            from ..solver.bridge import _first_run
            first = _first_run()
        except Exception:  # noqa: BLE001
            return
        if first:
            self.msgs.add("warning", "First start detected: the solver kernels are compiled during the first "
                          "solve, once. It takes a few minutes longer than usual.")
            self.statusBar().showMessage("First start detected: the first solve compiles the solver kernels "
                                         "(once, a few minutes)", 30000)

    def _start_update_check(self) -> None:
        """Ask GitHub for a newer release in the background (Tools > Options > General can switch it off)."""
        from .update_check import SETTING, UpdateChecker, disabled_by_env
        if disabled_by_env() or not self.settings.value(SETTING, True, type=bool):
            return
        self._update_checker = UpdateChecker(__version__, self)
        self._update_checker.available.connect(self._update_available)
        QTimer.singleShot(2000, self._update_checker.start)

    def _update_available(self, release: dict) -> None:
        """Hint in the Message Manager and the status bar; the dialog unless this version was skipped or it
        came up less than PAUSE_DAYS days ago (the status bar link opens it any time)."""
        from datetime import date
        from .update_check import SHOWN_SETTING, SKIP_SETTING, dialog_due, is_skipped
        version, url = release["version"], release["url"]
        if getattr(self, "_update_label", None) is None:
            self.msgs.add("info", f"Hertzon {version} is available (this is {__version__}). To update, click "
                          f"\"Update to {version}\" in the status bar or use Help > Check for Updates. "
                          f"Release page: {url}")
            lab = self._update_label = QLabel(f"Hertzon {version} is available: <a href='#'>Update to {version}...</a>")
            lab.setToolTip("Shows the release notes; Install there downloads and starts the installer.\n"
                           "The check at start can be switched off in Tools > Options > General.")
            lab.linkActivated.connect(lambda _=None, r=release: self._show_update_dialog(r))
            self.statusBar().addPermanentWidget(lab)
        if is_skipped(version, self.settings.value(SKIP_SETTING, "", type=str)):
            return
        if dialog_due(self.settings.value(SHOWN_SETTING, "", type=str), date.today()):
            self.settings.setValue(SHOWN_SETTING, date.today().isoformat())
            self._show_update_dialog(release)

    def check_for_updates(self) -> None:
        """Help > Check for Updates: the same check on request, with an answer also when there is nothing new."""
        from .update_check import UpdateChecker, disabled_by_env
        if disabled_by_env():
            QMessageBox.information(self, "Check for Updates", "Update checks are switched off on this computer "
                                    "(environment variable HERTZON_NO_UPDATE_CHECK).")
            return
        self.statusBar().showMessage("Checking for a new Hertzon version ...", 10000)
        c = self._manual_update_checker = UpdateChecker(__version__, self)
        c.available.connect(self._show_update_dialog)
        c.up_to_date.connect(lambda: QMessageBox.information(
            self, "Check for Updates", f"Hertzon {__version__} is the newest version."))
        c.failed.connect(lambda why: QMessageBox.warning(
            self, "Check for Updates", f"GitHub could not be reached, so no update check was possible.\n\n{why}"))
        c.start()

    def _show_update_dialog(self, release: dict) -> None:
        from .update_check import SKIP_SETTING, UpdateDialog, installed_copy, installer_asset
        old = getattr(self, "_update_dialog", None)
        if old is not None:
            try:
                old.raise_()
                return
            except RuntimeError:  # closed and deleted
                pass
        can_install = installed_copy() is not None and installer_asset(release) is not None
        dlg = self._update_dialog = UpdateDialog(release, __version__, can_install, self)
        dlg.destroyed.connect(lambda *_: setattr(self, "_update_dialog", None))

        def chosen(c: str) -> None:
            if c == "skip":
                self.settings.setValue(SKIP_SETTING, release["version"])
            elif c == "install" and can_install:
                QTimer.singleShot(0, lambda: self._install_update(release))
            elif c == "install":
                from PySide6.QtGui import QDesktopServices
                from PySide6.QtCore import QUrl
                QDesktopServices.openUrl(QUrl(release["url"]))
        dlg.chosen.connect(chosen)
        dlg.show()
        dlg.raise_()

    def _install_update(self, release: dict) -> None:
        """Download the installer (with progress, cancelable, checksum checked), ask to save open changes,
        start the installer and close Hertzon. The installer waits until this process has exited before it
        opens, so that no file of the program or of .venv is still in use when it replaces them; when it
        cannot be started, Hertzon stays open and says so. On macOS and Linux the package with install.sh is
        downloaded instead; a script of its own waits for Hertzon to exit, runs install.sh (an update in place)
        and starts Hertzon again (#546)."""
        import sys
        import threading
        from PySide6.QtCore import QObject, Signal
        from PySide6.QtWidgets import QApplication, QProgressDialog
        from .update_check import (download, download_dir, installed_copy, installer_asset,
                                   start_installer_after_exit, start_package_update_after_exit, still_there)
        a = installer_asset(release)
        windows = sys.platform == "win32"       # macOS, Linux: the package with install.sh
        if self.solver.busy and QMessageBox.question(
                self, "Install Update", "A solve is running. Installing the update stops it. Continue?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return

        class Relay(QObject):
            progress = Signal(int, int)
            done = Signal(object, str)

        relay = Relay(self)
        pd = QProgressDialog(f"Downloading {a['name']} ...", "Cancel", 0, 0, self)
        pd.setWindowTitle("Install Update")
        pd.setWindowModality(Qt.WindowModal)
        pd.setMinimumDuration(0)

        def progress(done: int, total: int) -> None:
            if total:  # without a size the bar stays a busy indicator
                pd.setMaximum(total)
                pd.setValue(done)
        relay.progress.connect(progress)
        cancel = threading.Event()
        pd.canceled.connect(cancel.set)
        loop = QEventLoop()
        result: list = [None, ""]
        gone = [False]

        def finished(path, err) -> None:
            result[:] = [path, err]
            loop.quit()
        relay.done.connect(finished)

        def run() -> None:
            try:
                path = download(a["browser_download_url"], download_dir() / a["name"], a.get("digest") or "",
                                progress=relay.progress.emit, cancelled=cancel.is_set)
                # virus protection may remove the new program right after it was written
                gone[0] = path is not None and not still_there(path, int(a.get("size") or 0))
                relay.done.emit(path, "")
            except Exception as e:  # noqa: BLE001
                relay.done.emit(None, str(e) or type(e).__name__)
        threading.Thread(target=run, name="hertzon-update-download", daemon=True).start()
        loop.exec()
        pd.close()
        path, err = result
        if err:
            QMessageBox.warning(self, "Install Update", f"The update could not be downloaded:\n{err}\n\n"
                                f"It is also on the release page:\n{release['url']}")
            return
        if path is None:  # cancelled
            return
        if gone[0]:
            self._update_installer_gone(path, release)
            return
        if not self.maybe_save():
            return
        if not path.is_file():  # removed while the save question was open
            self._update_installer_gone(path, release)
            return
        try:
            if windows:
                start_installer_after_exit(path)
            else:
                start_package_update_after_exit(path, installed_copy())
        except OSError as e:
            what = "installer" if windows else "update"
            self.msgs.add("error", f"Update: the {what} {path} could not be started: {e}")
            how = ("Start the installer from that folder yourself" if windows else
                   "Unpack it and run install.sh in a terminal")
            if QMessageBox.warning(
                    self, "Install Update",
                    f"The {what} could not be started:\n{e}\n\n{path}\n\nHertzon stays open. {how}, or "
                    f"download it from the release page.\n\nOpen the release page?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) == QMessageBox.Yes:
                from PySide6.QtCore import QUrl
                from PySide6.QtGui import QDesktopServices
                QDesktopServices.openUrl(QUrl(release["url"]))
            return
        # the installer waits (without a window) until this process has ended, then opens
        self.doc.dirty = False  # answered above; closing must not ask again
        self.msgs.add("info", f"Installing Hertzon {release['version']}: Hertzon closes, then the installer opens."
                      if windows else f"Updating to Hertzon {release['version']}: Hertzon closes, updates and starts "
                      f"again (about a minute).")
        self.close()
        QApplication.quit()

    def _update_installer_gone(self, path, release: dict) -> None:
        """The downloaded installer vanished right after the download (virus protection): Hertzon stays open
        and says where to get the installer instead of closing for nothing."""
        self.msgs.add("error", f"Update: the downloaded installer {path} was removed right after the download.")
        if QMessageBox.warning(
                self, "Install Update",
                f"The downloaded installer was removed right after the download, probably by the virus "
                f"protection:\n{path}\n\nHertzon stays open. Download the installer from the release page and "
                f"start it there (Windows may ask whether to run it).\n\nOpen the release page?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) == QMessageBox.Yes:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl(release["url"]))

    def goto_message(self, text: str) -> None:
        """Select what a message is about: object, boundary/excitation/mesh operation, setup, report, optimization."""
        import re
        if not text:
            return
        des = self.des
        objs = {o.name for o in des.live_objects()}
        ass = {a.name: kind for kind, lst in (("boundary", des.boundaries), ("excitation", des.excitations),
                                              ("meshop", des.mesh_ops)) for a in lst}
        setups = {st.name for st in des.setups}
        reports = {r.name for r in des.reports}
        optims = {o.name for o in des.optimizations}
        body = text.split(": ", 1)[1] if re.match(r"^[^:]+ - [^:]+ - [^:]+: ", text) else text
        cands = re.findall(r"'([^']+)'", body)
        names = sorted(objs | set(ass) | setups | reports, key=len, reverse=True)
        for src in (body, text):
            for n in names:
                if re.search(r"(?<![\w.])" + re.escape(n) + r"(?![\w.])", src):
                    cands.append(n)
        for n in cands:
            if n in optims:                       # only quoted names, as in the message at the end of a run
                self.project_tree.select_data(("optim", n))
                return
            if n in objs:
                self.set_mode("object")
                self.doc.select([Pick(n)])
                self.props.show_object(n)
                return
            if n in ass:
                self.project_tree.select_data((ass[n], n)) if hasattr(self.project_tree, "select_data") else None
                self._project_selected((ass[n], n))
                return
            if n in setups:
                self.project_tree.select_data(("setup", n)) if hasattr(self.project_tree, "select_data") else None
                self._project_selected(("setup", n))
                return
            if n in reports:
                self.open_report(n)
                return

    def analyze_all(self) -> None:
        self.analyze([s.name for s in self.des.setups if s.props.get("Enabled", "True") == "True"])

    def analyze_sweep(self, setup: str, sweep: str) -> None:
        """right click on a sweep > Analyze (reuses the adaptive solution)."""
        if self._is_circuit():
            self.analyze([setup])
            return
        from .trees import solution_state
        if solution_state(self.doc, setup) not in ("done", "outdated") and not schema.is_planar(self.des):
            QMessageBox.information(self, "Analyze Sweep", "Analyze the setup first; the sweep reuses its adaptive mesh.")
            return
        if not self.doc.project.path or self.doc.dirty:
            if not self.file_save():
                return
        self.solver.submit(Job(self.doc.project.path, self.des.name, setup, sweep=sweep))
        self.project_tree.rebuild()

    def derivative_tuning(self, setup: str | None = None, sweep: str | None = None) -> None:
        """Optimization > Derivative Tuning: a dock with sliders for design variables; the reports on the
        tuned solution draw the tuned curves live."""
        from .tuning import TuningPanel, tuning_state
        if self._is_circuit():
            self.circuit_tuning(setup, sweep)
            return
        if not self.doc.project.path:
            QMessageBox.information(self, "Derivative Tuning", "Save and analyze the project first.")
            return
        dock = getattr(self, "_tuning_dock", None)
        if dock is None:
            panel = TuningPanel(self, setup, sweep)
            dock = self._tuning_dock = self._dock("Derivative Tuning", panel, Qt.RightDockWidgetArea)

            def shown(visible: bool) -> None:
                if not visible and dock.isHidden():          # closed: the reports show the solved design
                    tuning_state(self.doc).set_model(None, "")
                elif visible and tuning_state(self.doc).model is None:
                    panel.load()
            dock.visibilityChanged.connect(shown)
        else:
            dock.widget().select(setup, sweep)
        dock.show()
        dock.raise_()

    def circuit_tuning(self, setup: str | None = None, sweep: str | None = None) -> None:
        """Tuning of a circuit design: sliders for variables and part values; every move solves the circuit
        again and the reports on the tuned solution draw the tuned curves (#728)."""
        from .circuit_tuning import CircuitTuningPanel
        from .tuning import tuning_state
        if not self.des.setups:
            QMessageBox.information(self, "Circuit Tuning", "Add a setup with a frequency sweep first.")
            return
        if not self.doc.project.path or self.doc.dirty:
            if not self.file_save():
                return
        dock = getattr(self, "_circuit_tuning_dock", None)
        new = dock is None
        if new:
            panel = CircuitTuningPanel(self, setup, sweep)
            dock = self._circuit_tuning_dock = self._dock("Circuit Tuning", panel, Qt.RightDockWidgetArea)

            def shown(visible: bool) -> None:
                if not visible and dock.isHidden():          # closed: the reports show the solved design
                    tuning_state(self.doc).set_model(None, "")
                elif visible and self._is_circuit():
                    panel.select(None, None)
            dock.visibilityChanged.connect(shown)
        else:
            dock.widget().select(setup, sweep)
        dock.show()
        dock.raise_()
        if new:                                 # as wide as it needs: the reports beside it show the tuned curves
            self.resizeDocks([dock], [dock.sizeHint().width()], Qt.Horizontal)

    def compute_tuning(self, setup: str, sweep: str, variables: list[str], points: int) -> str:
        """Queue the tuning model of a sweep (reuses the adaptive mesh); returns the job key, '' if not."""
        from .trees import solution_state
        if solution_state(self.doc, setup) != "done":
            QMessageBox.information(self, "Derivative Tuning",
                                    "Analyze the setup first (with the current design); the derivatives are "
                                    "computed on its adaptive mesh.")
            return ""
        if not self.doc.project.path or self.doc.dirty:
            if not self.file_save():
                return ""
        from .tuning import memory_check
        env = memory_check(self, setup, len(variables), sweep != "LastAdaptive" and int(points) > 1)
        if env is None:
            return ""
        job = Job(self.doc.project.path, self.des.name, setup, env=env,
                  tuning=json.dumps({"sweep": sweep, "variables": variables, "points": int(points)}))
        self.solver.submit(job)
        return job.key

    def analyze(self, setups: list[str], mesh_only: bool = False) -> None:
        if not setups:
            QMessageBox.information(self, "Analyze", "No enabled solution setup.")
            return
        if self._is_circuit():
            self.analyze_circuit(setups)
            return
        if not self.preflight():
            return
        if not self.doc.project.path or self.doc.dirty:
            if not self.file_save():
                return
        for s in setups:
            self.solver.submit(Job(self.doc.project.path, self.des.name, s, mesh_only=mesh_only))
        self.project_tree.rebuild()

    def _solve_cross_sections(self) -> bool:
        """Full-wave line model: the cross-sections not in the cache are solved first, with a progress dialog
        (each one a short port mode solve in its own solver process). False: failed or cancelled."""
        from ..solver import circuit as SC
        from ..solver import xsection as XS
        if not SC.full_wave(self.des):
            return True
        try:
            xs = list(SC.cross_sections(self.doc.project, self.des).values())
            fm = SC.max_frequency(self.doc.project, self.des)
        except SC.CircuitError as e:
            QMessageBox.warning(self, "Analyze", str(e))
            return False
        todo = XS.missing(xs, fm, self.doc.project.path) if xs and fm > 0 else []
        if not todo:
            return True
        import threading
        import time
        from PySide6.QtWidgets import QApplication, QProgressDialog
        from .solve import solver_python
        dlg = QProgressDialog(f"Full-wave line model: solving {len(todo)} cross-section(s)", "", 0, len(todo), self)
        dlg.setWindowTitle("Analyze")
        dlg.setCancelButton(None)
        dlg.setMinimumDuration(0)
        dlg.setWindowModality(Qt.WindowModal)
        state = {"done": 0, "text": "", "error": None, "end": False}

        def work():
            try:
                XS.solve(todo, fm, self.doc.project.path, python=solver_python(),
                         progress=lambda d, n, t: state.update(done=d, text=t))
            except Exception as e:  # noqa: BLE001
                state["error"] = e
            state["end"] = True
        th = threading.Thread(target=work, daemon=True)
        th.start()
        t0 = time.time()
        while not state["end"]:
            dlg.setValue(state["done"])
            if state["text"]:
                dlg.setLabelText(f"Full-wave line model: {state['done']} of {len(todo)} solved\n{state['text']}")
            QApplication.processEvents()
            th.join(0.05)
        dlg.close()
        if state["error"] is not None:
            self.msgs.add("error", f"{self.des.name}: full-wave line model: {state['error']}")
            QMessageBox.warning(self, "Analyze", f"Full-wave line model: {state['error']}")
            return False
        self.msgs.add("info", f"{self.des.name}: {len(todo)} line cross-section(s) solved in {time.time() - t0:.1f} s")
        return True

    def _add_circuit_setup(self) -> None:
        self.doc.checkpoint()
        self.des.setups.append(circuit_setup())
        self.doc.commit("analysis", geometry=False)

    def analyze_circuit(self, setups: list[str]) -> None:
        """A circuit is solved at once (a linear network): the results are written like those of a 3D design."""
        from ..solver.circuit import CircuitError, run_setup
        if not self.doc.project.path or self.doc.dirty:
            if not self.file_save():
                return
        import time
        if not self._solve_cross_sections():
            return
        for s in setups:
            t = time.time()
            try:
                folder, warns = run_setup(self.doc.project, self.des, self.des.setup(s))
            except CircuitError as e:
                self.msgs.add("error", f"{self.des.name} {s}: {e}")
                QMessageBox.warning(self, "Analyze", str(e))
                break
            except Exception as e:  # noqa: BLE001
                self.msgs.add("error", f"{self.des.name} {s}: {e}")
                QMessageBox.warning(self, "Analyze", f"{s}: {e}")
                break
            for w in warns:
                self.msgs.add("warning", f"{self.des.name}: {w}")
            self.msgs.add("info", f"{self.des.name} {s}: circuit solved in {time.time() - t:.2f} s")
            if self.des.setup(s).props.get("CircuitAnalysis") == "Harmonic Balance":
                self.msgs.add("info", f"{self.des.name} {s}: harmonic balance by circuitRF on Hertzon's circuit "
                                      f"network; results in {folder / 'harmonic_balance.csv'}")
            elif self.des.setup(s).props.get("CircuitAnalysis") == "Mixer":
                self.msgs.add("info", f"{self.des.name} {s}: two-tone harmonic balance by circuitRF on Hertzon's "
                                      f"circuit network; results in {folder / 'mixer.csv'}")
        self.project_tree.rebuild()
        self._refresh_reports()

    # ---- Optimization (Optimization > Add Optimization) ---------------------------------------
    def _optimization(self, name: str):
        return next(o for o in self.des.optimizations if o.name == name)

    def add_optimization(self) -> None:
        from .optimization import OptimizationDialog, new_optimization
        if not any(not s.eigen for s in self.des.setups):
            QMessageBox.information(self, "Optimization", "Add a driven solution setup (with a sweep) first.")
            return
        op = new_optimization(self.des)

        def store(o) -> None:
            self.doc.checkpoint()
            if not any(x is o for x in self.des.optimizations):
                self.des.optimizations.append(o)
            self.doc.commit("analysis", geometry=False)
        if OptimizationDialog(self, self.doc, op, on_apply=store).exec() == QDialog.Accepted:
            store(op)

    def edit_optimization(self, name: str) -> None:
        import copy
        from .optimization import OptimizationDialog
        op = self._optimization(name)
        work = copy.deepcopy(op)

        def store(w) -> None:
            self.doc.checkpoint()
            op.name, op.solution, op.variables, op.goals, op.props = (w.name, w.solution, copy.deepcopy(w.variables),
                                                                      copy.deepcopy(w.goals), dict(w.props))
            self.doc.commit("analysis", geometry=False)
        if OptimizationDialog(self, self.doc, work, on_apply=store, original=op).exec() == QDialog.Accepted:
            store(work)

    def copy_optimization(self, name: str) -> None:
        import copy
        op = copy.deepcopy(self._optimization(name))
        names = {o.name for o in self.des.optimizations}
        base, i = op.name + "_copy", 1
        op.name = base
        while op.name in names:
            i += 1
            op.name = f"{base}{i}"
        self.doc.checkpoint()
        self.des.optimizations.append(op)
        self.doc.commit("analysis", geometry=False)

    def analyze_optimization(self, name: str) -> None:
        """Run the optimization in the solve queue: every evaluation solves the design with new values."""
        from ..solver.optimization import Variables
        op = self._optimization(name)
        try:
            Variables(self.des, op, self.doc.evaluator())
            if not op.goals:
                raise ValueError("The optimization has no goal")
            if not op.solution:
                raise ValueError("Choose the solution of the goals")
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Optimization", f"{name}: {e}")
            return
        if self._is_circuit():
            if op.props.get("Optimizer") == "Derivative Trust Region":
                QMessageBox.warning(self, "Optimization", f"{name}: Derivative Trust Region needs the tuning model "
                                    "of a 3D mesh. Choose Conjugate Gradient or Latin Hypercube + Nelder-Mead.")
                return
            from ..model.circuit_layout import layouts_of
            if op.props.get("MultiFidelity") == "True" and not op.props.get("FineModel", "").strip() and \
                    not layouts_of(self.doc.project, self.des):
                QMessageBox.warning(self, "Optimization", f"{name}: Multi-fidelity solves the 3D layout of the "
                                    "circuit. Create it first (Simulation › 3D Layout › Create 3D Layout).")
                return
        elif not self.preflight():
            return
        if not self.doc.project.path or self.doc.dirty:
            if not self.file_save():
                return
        if self._is_circuit() and not self._solve_cross_sections():      # full-wave line model: the start widths
            return
        env: dict | None = {}
        if not self._is_circuit() and op.props.get("Optimizer") == "Derivative Trust Region":
            from .tuning import memory_check
            n = sum(1 for v in op.variables if v.get("include", True))
            setup, _, sol = op.solution.partition(":")
            env = memory_check(self, setup.strip(), n, sol.strip() != "LastAdaptive", optimization=True)
            if env is None:
                return
        import time
        started = time.time()
        self.solver.submit(Job(self.doc.project.path, self.des.name, "", optimization=name, env=env))
        self.project_tree.rebuild()
        self.optimization_results(name, since=started,
                                  variables=[v["name"] for v in op.variables if v.get("include", True)])

    def optimization_results(self, name: str, since: float | None = None, variables: list[str] | None = None) -> None:
        """The results window; since (a run just started): files of the previous run are not shown (#752)."""
        from .optimization import OptimizationResults
        from .solve import optimization_dir
        if not self.doc.project.path:
            QMessageBox.information(self, "Optimization", "Save the project and analyze the optimization first.")
            return
        if since is not None:            # a new run: one window, not the old one next to it
            for old in self.findChildren(OptimizationResults):
                if old.name == name:
                    old.close()
        dlg = OptimizationResults(self, name, optimization_dir(self.doc.project.path, self.des.name, name),
                                  since=since, variables=variables)
        dlg.setModal(False)
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.show()

    # ---- Optimization > Parametric (parametric sweep) ------------------------------------------
    def _parametric(self, name: str):
        return next(o for o in self.des.parametrics if o.name == name)

    def add_tolerance(self) -> None:
        from .tolerance import ToleranceDialog, new_tolerance
        from ..solver.tolerance import supported
        if not supported(self.des):
            QMessageBox.information(self, "Tolerance", "Tolerance works for circuits and Planar MoM designs, not yet for "
                                                       "3D designs.")
            return
        self._add_study("Tolerance", ToleranceDialog, new_tolerance)

    def add_parametric(self) -> None:
        from .optimization import ParametricDialog, new_parametric
        self._add_study("Parametric", ParametricDialog, new_parametric)

    def _add_study(self, title: str, dialog, new) -> None:
        if not self.des.setups:
            QMessageBox.information(self, title, "Add a solution setup first.")
            return
        ps = new(self.doc)

        def store(o) -> None:
            self.doc.checkpoint()
            if not any(x is o for x in self.des.parametrics):
                self.des.parametrics.append(o)
            self.doc.commit("analysis", geometry=False)
        if dialog(self, self.doc, ps, on_apply=store).exec() == QDialog.Accepted:
            store(ps)

    def edit_parametric(self, name: str) -> None:
        import copy
        from .optimization import ParametricDialog
        from .tolerance import ToleranceDialog
        ps = self._parametric(name)
        dialog = ToleranceDialog if ps.tolerances else ParametricDialog
        work = copy.deepcopy(ps)

        def store(w) -> None:
            self.doc.checkpoint()
            ps.name, ps.sweeps, ps.setups = w.name, copy.deepcopy(w.sweeps), list(w.setups)
            ps.calcs, ps.props, ps.tolerances = copy.deepcopy(w.calcs), dict(w.props), copy.deepcopy(w.tolerances)
            self.doc.commit("analysis", geometry=False)
        if dialog(self, self.doc, work, on_apply=store, original=ps).exec() == QDialog.Accepted:
            store(work)

    def copy_parametric(self, name: str) -> None:
        import copy
        ps = copy.deepcopy(self._parametric(name))
        names = {o.name for o in self.des.parametrics} | {o.name for o in self.des.optimizations}
        base, i = ps.name + "_copy", 1
        ps.name = base
        while ps.name in names:
            i += 1
            ps.name = f"{base}{i}"
        self.doc.checkpoint()
        self.des.parametrics.append(ps)
        self.doc.commit("analysis", geometry=False)

    def analyze_parametric(self, name: str, show: bool = True) -> bool:
        """Solve every variation of the parametric setup in the solve queue (still valid ones are reused)."""
        from ..solver.parametric import plan_variations
        ps = self._parametric(name)
        title = "Tolerance" if ps.tolerances else "Parametric"
        if ps.tolerances and self._variation_shown():           # its limits are changes from the nominal design
            self.show_nominal()
            self.msgs.add("info", f"{name}: the design is set back to its nominal values for the analysis")
        try:
            rows, _ = plan_variations(self.doc.project, self.des, ps)
            if not rows:
                raise ValueError("Add a sweep definition first")
            if not any(any(s.name == x for s in self.des.setups) for x in ps.setups):
                raise ValueError("Choose a setup to simulate (General tab)")
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, title, f"{name}: {e}")
            return False
        if not self._is_circuit() and not self.preflight():          # the check is for 3D models
            return False
        if not self.doc.project.path or self.doc.dirty:
            if not self.file_save():
                return False
        import time
        started = time.time()
        self.solver.submit(Job(self.doc.project.path, self.des.name, "", parametric=name))
        self.project_tree.rebuild()
        if show:
            swept = list(dict.fromkeys(sw.get("variable", "") for sw in ps.tolerances or ps.sweeps if sw.get("variable")))
            self.parametric_results(name, since=started, variables=swept)
        return True

    def analyze_all_parametrics(self) -> None:
        for ps in list(self.des.parametrics):
            if not self.analyze_parametric(ps.name, show=False):
                return

    def parametric_results(self, name: str, since: float | None = None, variables: list[str] | None = None) -> None:
        """The results window; since (a run just started): the table of the previous run is not shown (#752)."""
        from .optimization import ParametricResults
        from .tolerance import ToleranceResults
        from ..solver.parametric import parametric_dir
        if not self.doc.project.path:
            QMessageBox.information(self, "Parametric", "Save the project and analyze the parametric setup first.")
            return
        if since is not None:            # a new run: one window, not the old one next to it
            for old in self.findChildren(ParametricResults):
                if old.name == name:
                    old.close()
        window = ToleranceResults if self._parametric(name).tolerances else ParametricResults
        dlg = window(self, name, parametric_dir(self.doc.project.path, self.des.name, name),
                                since=since, variables=variables)
        dlg.setModal(False)
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.show()

    def apply_best_variables(self, name: str) -> None:
        from .optimization import read_history
        from .solve import optimization_dir
        if not self.doc.project.path:
            return
        _, ev, _ = read_history(optimization_dir(self.doc.project.path, self.des.name, name))
        ok = [e for e in ev if e.get("cost") is not None]
        if not ok:
            QMessageBox.information(self, "Optimization", f"{name} has no evaluated design yet.")
            return
        best = min(ok, key=lambda e: e["cost"])
        self.apply_evaluation(name, best, f"the best evaluation ({best['eval']}) of {name}")

    def apply_evaluation(self, name: str, row: dict, source: str) -> None:
        """Set the design variables of an optimization evaluation and take its stored solution over as the
        solution of the setup (no new solve): reports, Solution Data, field overlays and derivative tuning
        work on it as after an analysis. The best evaluation keeps mesh and fields, the others S-parameters
        and passes."""
        from ..solver.parametric import adopt_evaluation, evaluation_dir, optimization_setup
        self.apply_variables(row["variables"], source)
        op = next((o for o in self.des.optimizations if o.name == name), None)
        if op is None or not self.doc.project.path:
            return
        if self._is_circuit():                  # analyzing the circuit again takes milliseconds
            setup = optimization_setup(op)
            if any(s.name == setup for s in self.des.setups):
                self.analyze_circuit([setup])
            if op.props.get("MultiFidelity") == "True":
                self._apply_to_layout(op, row, source)
            return
        setup = optimization_setup(op)
        if not any(s.name == setup for s in self.des.setups):
            return
        folder = evaluation_dir(self.doc.project.path, self.des.name, name, row["eval"])
        if result_dir(self.doc, setup) != folder:
            from ..solver.keys import open_region_frequency
            if op.solution.partition(":")[2].strip() == "LastAdaptive" and \
                    open_region_frequency(self.doc.project, self.des, self.des.setup(setup)) is not None:
                self.msgs.add("info", f"{name} optimized {setup} alone, with the air box of the solution "
                                      f"frequency; the switched-on sweeps of {setup} need a larger air box: "
                                      f"analyze {setup} again for them (new adaptive mesh)")
            return                    # the nominal solution is current, or the evaluation's one is gone
        fields = bool(list(folder.glob("solution_*.npz")) or list(folder.glob("fields_*.npz")))
        F._cache.clear()
        try:
            adopt_evaluation(self.doc.project, self.des, setup, folder)
        except Exception as e:  # noqa: BLE001
            self.msgs.add("warning", f"The solution of {source} is shown, but could not be taken over as the "
                                     f"solution of {setup} ({e}); analyze for derivative tuning")
            return
        self.doc.changed.emit("results")
        if fields:
            self.msgs.add("info", f"The solution of {source} is now the solution of {setup} (no new solve): "
                                  "reports, fields and derivative tuning use it")
        else:
            self.msgs.add("info", f"The S-parameters and adaptive passes of {source} are now the solution of "
                                  f"{setup} (no new solve); only the best evaluation keeps its mesh and fields: "
                                  "analyze for field overlays and derivative tuning")

    def _apply_to_layout(self, op, row: dict, source: str) -> None:
        """Multi-fidelity: the evaluations solved the circuit's 3D layout; its variables take the values too,
        and the solution of the evaluation becomes the layout's solution (no new 3D solve)."""
        from ..model import circuit_layout as CL
        from ..solver.parametric import adopt_evaluation, evaluation_dir
        name = op.props.get("FineModel", "").strip()
        layouts = [d for d in self.doc.project.designs if d.name == name] if name else \
            CL.layouts_of(self.doc.project, self.des)
        if not layouts:
            return
        lay = layouts[0]
        # the optimized values and the other circuit variables, as in the 3D solves of the optimization
        values = {**self.des.variables, **row["variables"]}
        changed = {k: v for k, v in values.items() if k in lay.variables and lay.variables[k] != v}
        if changed:
            self.doc.checkpoint()
            lay.variables.update(changed)
            self.doc.commit("variables")
            self.msgs.add("info", f"Applied {source} to the 3D layout {lay.name}: "
                          + ", ".join(f"{k} = {v}" for k, v in changed.items()))
        if not self.doc.project.path:
            return
        sol = op.props.get("FineSolution", "").strip()
        setup = sol.partition(":")[0].strip() if sol else next((s.name for s in lay.setups if not s.eigen and
                                                                s.sweeps), "")
        folder = evaluation_dir(self.doc.project.path, self.des.name, op.name, row["eval"])
        if not setup or not (folder / "status.json").exists():
            return
        try:
            adopt_evaluation(self.doc.project, lay, setup, folder)
            F._cache.clear()
            self.doc.changed.emit("results")
            self.msgs.add("info", f"The 3D solution of {source} is now the solution of {lay.name} {setup}")
        except Exception as e:  # noqa: BLE001
            self.msgs.add("info", f"Analyze {lay.name} {setup} for the 3D solution of the applied values ({e})")

    def apply_variables(self, values: dict, source: str) -> None:
        """Set design variables (from an optimization result); undo restores the previous values."""
        pv = self.doc.project.variables
        changed = {k: v for k, v in values.items()
                   if (pv.get(k) if k in pv and k not in self.des.variables else self.des.variables.get(k)) != v}
        if not changed:
            self.msgs.add("info", f"The design already uses the values of {source}")
            return
        self.doc.checkpoint()
        for k, v in changed.items():
            (pv if k in pv and k not in self.des.variables else self.des.variables)[k] = v
        self.doc.commit("variables")
        self.msgs.add("info", f"Applied {source}: " + ", ".join(f"{k} = {v}" for k, v in changed.items())
                      + " (Ctrl+Z to undo)")

    def generate_mesh(self, setups: list[str] | None = None) -> None:
        """'Generate Mesh': initial mesh (with mesh operations and lambda refinement), no solve."""
        if setups is None:
            setups = [s.name for s in self.des.setups if s.props.get("Enabled", "True") == "True"][:1]
        self.analyze(setups, mesh_only=True)

    def _status_text(self, text: str) -> None:
        """Status bar text while the window waits for a worker thread (gui.busy); "" clears it."""
        bar = self.statusBar()
        bar.showMessage(text) if text else bar.clearMessage()

    def run_post(self, text: str, fn):
        """Post-processing in a worker thread (gui.busy.wait): the window repaints and runs its timers, the progress
        window shows it, and after a moment the pulsing Hertzon symbol follows the mouse pointer. Clicks and keys are
        not accepted meanwhile: a double click on a plot must not start the same computation again. Called from the
        worker of another run_post (a field plot that needs field data or far fields), fn runs in place and reports
        to that run's progress row."""
        import threading
        from .busy import wait
        if threading.current_thread() is not threading.main_thread():
            prog = getattr(self, "_post_prog", None)
            return fn(prog if prog is not None else (lambda _v: None))
        if getattr(self, "_post_busy", False):
            raise RuntimeError("Post-processing is still running")
        self._post_busy = True
        st = {"v": 0.0, "res": None, "err": None}
        self._post_prog = lambda v: st.__setitem__("v", v)

        def work():
            try:
                st["res"] = fn(self._post_prog)
            except BaseException as e:  # noqa: BLE001
                st["err"] = e
        th = threading.Thread(target=work, name="hertzon-post", daemon=True)
        th.start()
        try:
            wait(th, self._status_text, f"{text} ...",
                 tick=lambda: self.progress.post_progress(text, 100 * st["v"]))
        finally:
            self.progress.post_progress(None)
            self._post_busy = False
            self._post_prog = None
        if st["err"] is not None:
            raise st["err"]
        return st["res"]

    def _pass_data(self, key: str, msg: dict) -> None:
        """Mesh and fields of the current adaptive pass were saved: redraw what is on screen."""
        if self.anim_bar.frames:
            return                                # the animation shows its own precomputed frames
        if msg:                                   # during the analysis: deferred, see _live_refresh
            self._live_refresh(plots=True)
            return
        self._redraw_field_plots()

    def _redraw_field_plots(self) -> None:
        waiting, self._plots_waiting = getattr(self, "_plots_waiting", set()), set()
        for p in list(self.des.field_plots):
            if p.name in self.view.overlay_actors or p.name in waiting:
                self._draw_field_plot(p.name, loud=p.name in waiting)

    def _pass_finished(self, key: str, msg: dict) -> None:
        """Refresh reports after every adaptive pass (LastAdaptive is available while solving)."""
        self._live_refresh(reports=True)

    LIVE_MIN_MS = 400          # the shortest wait before a live redraw during an analysis
    LIVE_FACTOR = 5            # ... and at least this many times the time the last one took

    def _live_refresh(self, plots: bool = False, reports: bool = False) -> None:
        """Redraw the field plots on screen and refresh the reports during an analysis (#657). They read the stored
        solution in the window's thread, seconds on a large model; after every adaptive pass that kept the window busy
        while the solver ran. The redraw is deferred: passes that come in the meantime are covered by one redraw, and
        the window spends at most about 1/LIVE_FACTOR of its time on it. The end of the analysis draws at once."""
        if getattr(self, "_live_timer", None) is None:
            self._live_todo = {"plots": False, "reports": False}
            self._live_cost = 0.0
            self._live_timer = QTimer(self)
            self._live_timer.setSingleShot(True)
            self._live_timer.timeout.connect(self._live_run)
        self._live_todo["plots"] |= plots
        self._live_todo["reports"] |= reports
        if not self._live_timer.isActive():
            self._live_timer.start(int(max(self.LIVE_MIN_MS, 1000 * self.LIVE_FACTOR * self._live_cost)))

    def _live_run(self) -> None:
        import time
        todo, self._live_todo = self._live_todo, {"plots": False, "reports": False}
        t = time.perf_counter()
        if todo["plots"] and not self.anim_bar.frames:
            self._redraw_field_plots()
        if todo["reports"]:
            self._refresh_reports()
        self._live_cost = time.perf_counter() - t

    def _solve_finished(self, key: str, ok: bool) -> None:
        if getattr(self, "_live_timer", None) is not None:
            self._live_timer.stop()               # drawn below with the final solution
            self._live_todo = {"plots": False, "reports": False}
        self.project_tree.rebuild()
        self.props.follow_plots(force=True)           # other solutions and frequencies to choose from
        if ok:
            self._pass_data(key, {})                  # field plots on screen show the final solution
        self._refresh_reports()
        auto = getattr(self, "_auto_report", None)
        if ok and auto in self.report_tabs:
            # report created during the solve shows the sweep once it exists
            sw = [x for x in solution_list(self.doc) if not x.endswith("LastAdaptive") and "AdaptivePasses" not in x]
            if sw:
                self.report_tabs[auto].sol.setCurrentText(sw[0])
        self._auto_report = None

    def _refresh_reports(self) -> None:
        for w in self.report_tabs.values():
            w.update_families()                   # a parametric setup solved since the window was opened (#701)
            if w._family():
                w._fill_solutions()
                w.refresh()
                continue
            w.sol.blockSignals(True)
            cur = w.sol.currentText()
            w.sol.clear()
            from .reports import report_solution_list
            items = report_solution_list(self.doc, w.report.kind)
            w.sol.addItems(items + ([cur] if cur and cur not in items else []))
            w.sol.setCurrentText(cur)
            w.sol.blockSignals(False)
            w.refresh()

    def solution_data(self, setup: str | None = None) -> None:
        if not self.des.setups:
            return
        setup = setup or self.des.setups[0].name
        if not self.doc.project.path:
            QMessageBox.information(self, "Solution Data", "Save and analyze the project first.")
            return
        # non-modal: the model, reports and the running solve stay usable
        dlg = SolutionDataDialog(self.doc, setup, self)
        dlg.setModal(False)
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        sigs = (self.solver.passUpdate, self.solver.passData, self.solver.finished)
        for sig in sigs:
            sig.connect(dlg.reload)

        def _gone(*_):
            for sig in sigs:
                try:
                    sig.disconnect(dlg.reload)
                except Exception:  # noqa: BLE001  (already disconnected)
                    pass
        dlg.finished.connect(_gone)       # still alive here; Qt drops the connections when it is deleted
        dlg.show()
        dlg.raise_()

    # ==========================================================================================
    # results
    # ==========================================================================================
    def report_availability(self) -> dict[str, bool]:
        """Which report categories exist for this design (no modal/terminal data without ports ...)."""
        d = self.des
        stype = d.settings.get("SolutionType", "Modal")
        ports = bool(d.ports()) and stype != "Eigenmode"
        pw = not d.ports() and any(e.kind == "Incident Plane Wave" and e.enabled for e in d.excitations)
        ff = bool(d.spheres) and (ports or pw)
        planar = schema.is_planar(d)
        return {"mom": planar, "modal": ports and stype == "Modal", "terminal": ports and stype == "Terminal",
                "emission": bool(d.emissions) and ports and schema.has_signals(d), "farfield": ff, "antenna": bool(d.spheres) and ports, "rcs": bool(d.spheres) and pw,
                "near": bool(d.setups) and stype != "Eigenmode", "fields": bool(d.setups),
                "eigen": bool(d.setups) and (stype == "Eigenmode" or any(s.eigen for s in d.setups))}

    def _fill_report_menu(self, m) -> None:
        """Results > Create ... Report, only the categories this design can produce."""
        for act in [a for a in m.actions() if a.property("report_item")]:
            m.removeAction(act)
        items = []
        if self._is_circuit():          # a schematic has network data only: S, Y, Z of its ports
            for label, kind in (("Rectangular Plot", "Rectangular"), ("Smith Chart", "Smith Chart"),
                                ("Data Table", "Data Table")):
                a = QAction(f"Create {label}", m)
                a.triggered.connect(lambda _=False, k=kind: self.create_report(k))
                items.append(a)
            if not any(c.type == "PORT" for c in self.des.components):
                for a in items:
                    a.setEnabled(False)
                a = QAction("No reports available: place a port in the schematic", m)
                a.setEnabled(False)
                items.append(a)
            av = {}
        elif schema.is_static(self.des):
            # electrostatic / DC conduction: terminal matrices, charges or currents, energy or power, potentials
            # over the passes or over the variations of a parametric setup (Families)
            sm = QMenu("Create Static Parameters Report", m)
            sm.addAction("Rectangular Plot", lambda: self.create_report("Rectangular"))
            sm.addAction("Data Table", lambda: self.create_report("Data Table"))
            items.append(sm.menuAction())
            av = {}
        else:
            av = self.report_availability()

        def sub(title, entries, reason=""):
            sm = QMenu(title, m)
            for label, fn in entries:
                sm.addAction(label, fn)
            self._grey(m, sm, reason)
            items.append(sm.menuAction())
        # a planar design lists every category it knows; what is missing is greyed out with the reason
        planar = bool(av.get("mom"))
        no_port = "" if not planar or self.des.ports() else "Assign a Lumped Port or a Wave Port first"
        no_far = no_port or ("" if not planar or self.des.spheres else
                             "Insert a far field setup first (Radiation > Insert Far Field Setup)")
        plots = [("Rectangular Plot", lambda: self.create_report("Rectangular")),
                 ("Smith Chart", lambda: self.create_report("Smith Chart")),
                 ("Data Table", lambda: self.create_report("Data Table"))]
        if av.get("eigen"):
            sub("Create Eigenmode Parameters Report", [("Data Table", lambda: self.create_report("Eigenmode Table"))])
        if av.get("modal"):
            sub("Create Modal Solution Data Report", plots)
        if planar:
            sub("Create MoM Solution Data Report", plots, no_port)
        if av.get("terminal"):
            sub("Create Terminal Solution Data Report", plots)
        if (av.get("modal") or av.get("terminal")) and not planar and not self._is_circuit():
            sub("Create TDR Report", [("Rectangular Plot", lambda: self.create_report("TDR")),
                                      ("Data Table", lambda: self.create_report("TDR Table"))])
        if av.get("fields"):
            sub("Create Fields Report", [("Rectangular Plot", lambda: self.field_report()),
                                         ("Data Table", lambda: self.field_report(kind="Data Table"))],
                self._unless_planar(NO_PLANAR_CALC))
        if av.get("farfield") or planar:
            sub("Create Far Fields Report", [("Radiation Pattern", lambda: self.create_report("Radiation Pattern")),
                                             ("Rectangular Plot", lambda: self.create_report(
                                                 "Radiation Pattern", props={"plot": "Rectangular"})),
                                             ("3D Polar Plot", lambda: self.create_report("3D Polar Plot"))], no_far)
        if av.get("antenna") or planar:
            sub("Create Antenna Parameters Report", [
                ("Rectangular Plot", lambda: self.create_report("Antenna Parameters")),
                ("Data Table", lambda: self.create_report("Antenna Parameters Table"))], no_far)
        if av and self.des.ports() and schema.has_signals(self.des):
            a = QAction("EMC Test...", m)
            a.setToolTip("Choose the standard, the measuring distance and how the board lies on the table; the reports follow")
            a.triggered.connect(lambda *_: self.emc_test())
            items.insert(0, a)
        if av.get("emission"):
            sub("Create Emission Report", [("As in the Test (Plot)", lambda: self.create_report("Emission")),
                                           ("All Angles (Plot)", lambda: self.create_report("Emission", props={"angles": "all"})),
                                           ("By Source (Plot)", lambda: self.create_report("Emission", props={"angles": "sources"})),
                                           ("Over the Turntable Angle (Plot)", lambda: self.create_report("Emission Angle")),
                                           ("By Direction (Polar Plot)", lambda: self.create_report("Emission Pattern")),
                                           ("Highest Peaks (Table)", lambda: self.create_report("Emission Table"))], no_port)
            sub("Plot on the Model", [("Emission in All Directions (3D)...", lambda: self.plot_site_field("EmissionPattern")),
                                      ("Magnetic Field over the Board...", lambda: self.plot_site_field("NearMagneticField"))], no_port)
        if av.get("rcs"):
            sub("Create Monostatic RCS Report", [("Rectangular Plot", lambda: self.create_report("Monostatic RCS")),
                                                 ("Data Table", lambda: self.create_report("Monostatic RCS Table"))])
        if av.get("near"):
            sub("Create Near Fields Report", [("Line", lambda: self.create_report("Near Field Line"))],
                F.quantity_reason(self.des, "Mag_E"))
        if not items:
            a = QAction("No reports available: assign ports or an incident wave (far fields need an "
                        "infinite sphere)", m)
            a.setEnabled(False)
            items.append(a)
        first = m.actions()[0] if m.actions() else None
        for a in items:
            a.setProperty("report_item", True)
            m.insertAction(first, a)
        if first is not None:
            sep = m.insertSeparator(first)
            sep.setProperty("report_item", True)

    def _fill_results_menu(self, m) -> None:
        self._fill_report_menu(m)

    def _tdr_sweep(self, solution: str) -> bool:
        """Whether the frequencies of a solved sweep are those TDR needs."""
        from ..solver import tdr
        from .reports import load_solution
        try:
            tdr.frequency_step(load_solution(self.doc, solution)[2]["freq"])
        except Exception:  # noqa: BLE001
            return False
        return True

    def create_report(self, kind: str, quiet: bool = False, props: dict | None = None,
                      with_traces: list[str] | None = None) -> None:
        sols = solution_list(self.doc)
        sol = next((s for s in sols if not s.endswith("LastAdaptive") and "AdaptivePasses" not in s),
                   sols[0] if sols else
                   (f"{self.des.setups[0].name} : LastAdaptive" if self.des.setups else ""))
        n = len(self.des.ports()) if not self._is_circuit() else \
            sum(1 for c in self.des.components if c.type == "PORT")
        if kind in ("Monostatic RCS", "Monostatic RCS Table"):
            from .reports import rcs_solution_list
            rsols = rcs_solution_list(self.doc)
            traces = ["dBsm(MonostaticRCSTotal)"]
            # a sweep over frequency, else the adaptive passes, else LastAdaptive
            sol = next((s for s in rsols if not s.endswith("LastAdaptive") and "AdaptivePasses" not in s),
                       next((s for s in rsols if "AdaptivePasses" in s),
                            rsols[0] if rsols else (f"{self.des.setups[0].name} : LastAdaptive"
                                                    if self.des.setups else sol)))
        elif kind in ("Radiation Pattern", "3D Polar Plot"):
            pw = not self.des.ports() and any(e.kind == "Incident Plane Wave" and e.enabled
                                              for e in self.des.excitations)
            traces = ["dBsm(BistaticRCSTotal)" if pw else "dB(GainTotal)"]
            sol = next((s for s in sols if s.endswith("LastAdaptive")), sol)
        elif kind in ("Antenna Parameters", "Antenna Parameters Table"):
            from .reports import antenna_solution_list
            asols = antenna_solution_list(self.doc)
            # a sweep with far fields over frequency, else the adaptive passes, else LastAdaptive
            sol = next((s for s in asols if not s.endswith("LastAdaptive") and "AdaptivePasses" not in s),
                       next((s for s in asols if "AdaptivePasses" in s), asols[0] if asols else sol))
            traces = ["dB(PeakGain)", "dB(PeakRealizedGain)", "dB(PeakDirectivity)"] if kind == "Antenna Parameters" \
                else ["dB(PeakDirectivity)", "dB(PeakGain)", "dB(PeakRealizedGain)", "RadiationEfficiency",
                      "RadiatedPower", "AcceptedPower", "dB(FrontToBackRatio)", "dB(AxialRatioAtMax)"]
        elif kind in ("Emission", "Emission Table", "Emission Angle", "Emission Pattern"):
            from .reports import emission_report, emission_solution_list
            from ..model import emission_sweep
            esols = emission_solution_list(self.doc)
            sol = esols[0] if esols else emission_sweep.solution(self.des, self.doc.evaluator()) or sol
            props = dict(props or {})
            traces, extra = emission_report(kind, props.pop("angles", ""), self.des)
            props = {"emission": self.des.emissions[0].name if self.des.emissions else "", **extra, **(props or {})}
        elif kind == "Eigenmode Table":
            from .reports import eigen_solution_list
            esols = eigen_solution_list(self.doc)
            eig = next((s.name for s in self.des.setups if s.eigen), self.des.setups[0].name if self.des.setups else "")
            sol = esols[0] if esols else f"{eig} : LastAdaptive"
            traces = ["Freq", "Q"]
        elif kind in ("TDR", "TDR Table"):
            from .reports import tdr_solution_list
            # a sweep that TDR can use, else the first one: the report says what it lacks
            tsols = tdr_solution_list(self.doc)
            sol = next((s for s in tsols if self._tdr_sweep(s)), tsols[0] if tsols else sol)
            traces = [f"TDRZ({i})" for i in range(1, max(1, n) + 1)][:1 if kind == "TDR" else 4]
        elif kind == "Near Field Line":
            traces = ["mag(ComplexMag_E)"]
            sol = next((s for s in sols if s.endswith("LastAdaptive")), sol)
        elif schema.is_static(self.des):
            # static: the first diagonal entry of the terminal matrix, else the energy or the power
            dc = schema.is_dc(self.des)
            ms = schema.is_magnetostatic(self.des)
            terms = [e.name for e in self.des.excitations if e.enabled and e.kind == ("Coil" if ms else "Voltage")]
            if terms and ms:
                traces = [f"L({terms[0]},{terms[0]})"]
            elif ms:
                traces = ["Energy"]
            elif terms and dc:
                traces = [f"G({terms[0]},{terms[0]})"]
            elif terms:
                traces = [f"C({terms[0]},{terms[0]})"]
            else:
                traces = ["Power" if dc else "Energy"]
            sol = next((s for s in sols if s.endswith("AdaptivePasses")), sol) if kind == "Rectangular" and \
                not self.des.parametrics else next((s for s in sols if s.endswith("LastAdaptive")), sol)
        else:
            traces = [f"dB(S({i},1))" for i in range(1, max(1, n) + 1)][:4]
        prefix = {"Rectangular": "XY Plot", "Smith Chart": "Smith Chart", "Data Table": "Data Table",
                  "Radiation Pattern": "Radiation Pattern", "3D Polar Plot": "3D Polar Plot",
                  "Near Field Line": "Near Field", "Monostatic RCS": "Monostatic RCS",
                  "Monostatic RCS Table": "Monostatic RCS Table", "Antenna Parameters": "Antenna Parameters Plot", "Emission": "Emission",
                  "Emission Table": "Emission Table", "Emission Angle": "Emission over Angle", "Emission Pattern": "Emission Pattern",
                  "Antenna Parameters Table": "Antenna Parameters Table", "Eigenmode Table": "Eigenmode Table",
                  "TDR": "TDR", "TDR Table": "TDR Table"}[kind]
        if kind == "Radiation Pattern" and (props or {}).get("plot") == "Rectangular":
            prefix = "Far Field Plot"
        if "EmissionAllAngles" in traces and kind == "Emission":
            prefix = "Emission All Angles"
        elif "Emission" in traces and kind == "Emission":
            prefix = "Emission by Source"
        names = {r.name for r in self.des.reports}
        i = 1
        while f"{prefix} {i}" in names:
            i += 1
        r = Report(f"{prefix} {i}", kind, sol, with_traces if with_traces is not None else traces)
        r.props.update(props or {})
        from .reports import FAMILY_KINDS
        if kind in FAMILY_KINDS and not sols and self.doc.project.path:
            # nominal design not solved: show the variations of a solved parametric setup (families)
            from .reports import family_solution_list
            for ps in self.des.parametrics:
                fs = family_solution_list(self.doc, ps.name, kind)
                if fs:
                    r.solution = next((s for s in fs if not s.endswith("LastAdaptive") and "AdaptivePasses" not in s),
                                      fs[0])
                    r.props["families"] = ps.name
                    break
        if kind == "Near Field Line":
            b = np.asarray(self.doc.model_bbox(), float) / LENGTH_UNITS[self.des.units]
            c = (b[:3] + b[3:]) / 2
            r.props.update({"start": f"{b[0]:.6g},{c[1]:.6g},{c[2]:.6g}", "end": f"{b[3]:.6g},{c[1]:.6g},{c[2]:.6g}",
                            "points": "101"})
        self.des.reports.append(r)
        self.doc.dirty = True
        self.doc.changed.emit("results")
        self.open_report(r.name)

    def open_report(self, name: str) -> None:
        if name in self.report_tabs:
            self.tabs.setCurrentWidget(self.report_tabs[name])
            self.report_tabs[name].refresh()
            return
        r = next(x for x in self.des.reports if x.name == name)
        w = ReportWindow(self.doc, r)
        w.changed.connect(lambda: setattr(self.doc, "dirty", True))
        w.plotAt.connect(self._plot_at)
        self.report_tabs[name] = w
        self.tabs.addTab(w, name)
        self.tabs.setCurrentWidget(w)

    def rename_report(self, name: str) -> None:
        new, ok = QInputDialog.getText(self, "Rename Report", "Name:", text=name)
        new = new.strip()
        if not ok or not new or new == name:
            return
        if any(r.name == new for r in self.des.reports):
            QMessageBox.warning(self, "Rename Report", f"A report named '{new}' already exists.")
            return
        next(x for x in self.des.reports if x.name == name).name = new
        w = self.report_tabs.pop(name, None)
        if w is not None:                           # the open tab keeps its plot, with the new name
            self.report_tabs[new] = w
            self.tabs.setTabText(self.tabs.indexOf(w), new)
            w.refresh()
        if getattr(self, "_auto_report", None) == name:
            self._auto_report = new
        self.doc.dirty = True
        self.doc.changed.emit("results")

    def _close_tab(self, idx: int) -> None:
        w = self.tabs.widget(idx)
        for k, v in list(self.report_tabs.items()):
            if v is w:
                del self.report_tabs[k]
        if w is not None and w is self.calc_window:
            w.closing()
        if idx > 0:
            self.tabs.removeTab(idx)

    def _close_reports(self) -> None:
        """Close the report tabs and the Equations tab (another design is shown)."""
        if self.calc_window is not None and self.tabs.indexOf(self.calc_window) >= 0:
            self.calc_window.closing()
            self.calc_window.new()
        while self.tabs.count() > 1:
            self.tabs.removeTab(1)
        self.report_tabs.clear()

    def prepare_equations(self) -> None:
        """Before the window is shown: the window draws with the graphics card from the start. The formula
        editor of the Equations tab is a web view drawn that way like the 3D view, and a window gets its way of
        drawing when it is made, so adding the first such view later rebuilt the whole window (it flickered
        closed and open). The Equations tab itself is made when it is first opened: its web engine (a browser
        in a few processes of its own) took about 0.5 GB of memory from the start, also for users who never
        open it."""
        try:
            from PySide6.QtOpenGLWidgets import QOpenGLWidget
            self._gl_marker = QOpenGLWidget(self)        # the window draws with the graphics card from the start
            self._gl_marker.setFixedSize(0, 0)
            self._gl_marker.hide()
        except Exception:  # noqa: BLE001
            pass

    def _make_equations(self) -> None:
        if self.calc_window is None:
            from .calculator import EquationsTab
            from . import busy
            with busy.blocking():                      # the web engine starts (a second or two), in this thread
                self.calc_window = EquationsTab(self)
            self.calc_window.hide()
            self.calc_window.build_ribbon(self.ribbon.page("Equation"))
            self._eq_page = self.ribbon.count() - 1
            self.ribbon.setTabVisible(self._eq_page, False)

    def fields_calculator(self, name: str | None = None, for_plot: bool = False) -> None:
        """Results > Fields > Calculator: the Equations tab next to the 3D Modeler for equations of E, H and J,
        with the Equation page of the ribbon."""
        self._make_equations()
        w = self.calc_window
        if self.tabs.indexOf(w) < 0:
            self.tabs.insertTab(1, w, "Equations")
        w.refresh()
        self.tabs.setCurrentWidget(w)
        if for_plot:
            w.open_for_plot()
        elif name:
            w.load(name)
        w._dirty_changed()
        w.focus_editor()

    def _sync_equation_page(self, *_) -> None:
        """The Equation page of the ribbon is there while the Equations tab is the current one."""
        if self.tabs.currentIndex() != 0:
            self.view.reset_interaction()       # a drag in the 3D view does not stay pending behind another tab
        if self._eq_page is None:
            return
        rb, idx = self.ribbon, self._eq_page
        on = self.calc_window is not None and self.tabs.currentWidget() is self.calc_window
        if on == rb.isTabVisible(idx):
            return
        rb.setTabVisible(idx, on)
        if on:
            rb.setCurrentIndex(idx)
        elif rb.currentIndex() == idx or not rb.isTabVisible(rb.currentIndex()):
            rb.setCurrentIndex(next(i for i in range(rb.count()) if rb.tabText(i) == "Results"))

    def new_equation(self, library: str | None = None) -> None:
        self.fields_calculator()
        if library:
            self.calc_window._load_library(library)
        else:
            self.calc_window.new()

    def rename_equation(self, name: str) -> None:
        new, ok = QInputDialog.getText(self, "Rename Equation", "Name:", text=name)
        new = new.strip()
        if ok and new and new != name:
            self.fields_calculator(name)
            self.calc_window.set_name(new)
            self.calc_window.save()

    def export_equations(self) -> None:
        """Equations > Export Equations: the equations and functions of the design into a file, to use them in
        other designs and projects."""
        des = self.des
        if not des.field_exprs and not des.field_funcs:
            QMessageBox.information(self, "Export Equations", "This design has no equations yet.")
            return
        start = str(Path(self.doc.project.path).with_name(f"{des.name}_equations.json")) if self.doc.project.path \
            else f"{des.name}_equations.json"
        path, _ = QFileDialog.getSaveFileName(self, "Export Equations", start, EQ_FILTER)
        if not path:
            return
        data = {"format": "hertzon-equations", "version": 1,
                "equations": [{"name": e.name, "expr": e.expr, "description": e.description}
                              for e in des.field_exprs],
                "functions": list(des.field_funcs)}
        try:
            Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        except OSError as e:
            QMessageBox.warning(self, "Export Equations", f"Cannot write {path}:\n{e}")
            return
        self.msgs.add("info", f"Exported {len(data['equations'])} equations and {len(data['functions'])} "
                              f"functions to {path}")

    def import_equations(self, path: str | None = None) -> None:
        """Equations > Import Equations: equations and functions from a file of Export Equations."""
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Import Equations", "", EQ_FILTER)
            if not path:
                return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            eqs = [(str(e["name"]), str(e["expr"]), str(e.get("description", ""))) for e in data.get("equations", [])]
            funcs = [str(f) for f in data.get("functions", [])]
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            QMessageBox.warning(self, "Import Equations", f"{path} is not a file of equations:\n{e}")
            return
        self._add_equations(eqs, funcs, f"from {path}")

    def open_equation_library(self) -> None:
        """Equations > Open Library: ready-made equations and functions, one or more imported at once."""
        from .calculator import LibraryDialog
        dlg = LibraryDialog(self)
        if dlg.exec() == QDialog.Accepted:
            self._add_equations(*dlg.chosen(), "from the library")

    def _add_equations(self, eqs: list[tuple[str, str, str]], funcs: list[str], source: str) -> None:
        """Equations (name, expression, description) and functions into the design; for names it has
        already, the user chooses whether to replace them."""
        from ..model.design import FieldExpression
        des = self.des

        def fname(text):
            return text.split("(", 1)[0].strip()
        have = {e.name for e in des.field_exprs} | {fname(f) for f in des.field_funcs}
        same = [n for n, _, _ in eqs if n in have] + [fname(f) for f in funcs if fname(f) in have]
        replace = False
        if same:
            ans = QMessageBox.question(
                self, "Import Equations", f"The design has already: {', '.join(same)}.\n\nReplace them with the "
                "ones from the file? (No keeps those of the design.)",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
            if ans == QMessageBox.Cancel:
                return
            replace = ans == QMessageBox.Yes
        self.doc.checkpoint()
        n = 0
        for name, expr, desc in eqs:
            old = next((e for e in des.field_exprs if e.name == name), None)
            if old is None:
                des.field_exprs.append(FieldExpression(name, expr, desc))
            elif replace:
                old.expr, old.description = expr, desc
            else:
                continue
            n += 1
        for f in funcs:
            if fname(f) in {fname(x) for x in des.field_funcs}:
                if not replace:
                    continue
                des.field_funcs = [x for x in des.field_funcs if fname(x) != fname(f)]
            des.field_funcs.append(f)
            n += 1
        self.doc.dirty = True
        self.doc.changed.emit("fields")
        self.msgs.add("info", f"Imported {n} equations and functions {source}")
        if replace:
            self.redraw_equation_plots()

    def redraw_equation_plots(self, names: list[str] | None = None) -> None:
        """An equation or function changed: the field plots on screen that use it are drawn again with the
        new formula. names None: all plots of equations. A plot whose equation is now a value, not a field,
        is deleted."""
        from .calc_bridge import dependents, expression_kinds
        des = self.des
        eqs = {e.name for e in des.field_exprs}
        if names is None:
            used = eqs
        else:
            used, todo = set(), list(names)
            while todo:                          # the changed names and everything that uses them
                n = todo.pop()
                if n not in used:
                    used.add(n)
                    todo += [d.removesuffix("()") for d in dependents(des, n)]
        kinds = expression_kinds(self.doc)
        gone = [p.name for p in des.field_plots if p.quantity in used and kinds.get(p.quantity) in ("value", "vector")]
        if gone:
            des.field_plots = [p for p in des.field_plots if p.name not in gone]
            self._sync_overlays()
            self.project_tree.rebuild()
            self.msgs.add("info", f"Deleted the field plot{'s' if len(gone) > 1 else ''} {', '.join(gone)}: the "
                                  "equation is a value now, not a field")
        shown = [p.name for p in des.field_plots if p.quantity in used and p.quantity in eqs
                 and p.name in self.view.overlay_actors]
        if not shown:
            return
        if any(n in self.anim_bar.names for n in shown):
            self.anim_bar.close_player()         # its frames show the old formula
        for n in shown:
            self.show_field_plot(n, focus=False)

    def equation_functions(self, select: str | None = None) -> None:
        self.fields_calculator()
        self.calc_window.functions_dialog(select)

    def field_report(self, name: str | None = None, solution: str = "", port: int = 1,
                     kind: str = "Rectangular") -> None:
        """A report of a value equation over frequency: a Fields report for one computed from the fields
        (Results > Create Fields Report: name None, the first such equation), else a solution data report."""
        from .calc_bridge import uses_fields, value_names
        if name is not None and not uses_fields(self.doc, [name]):
            self.create_report(kind, with_traces=[name])
            return
        if name is None:
            name = next(iter(value_names(self.doc, fields=True)), None)
        sols = F.field_solutions(self.doc)
        # over frequency: a sweep with saved fields, else the given solution
        sol = next((s for s in sols if not s.endswith("LastAdaptive")), solution or (sols[0] if sols else ""))
        prefix = "Fields Plot" if kind == "Rectangular" else "Fields Table"
        names = {r.name for r in self.des.reports}
        i = 1
        while f"{prefix} {i}" in names:
            i += 1
        r = Report(f"{prefix} {i}", kind, sol, [name] if name else [], {"port": str(port), "fields": "1"})
        self.des.reports.append(r)
        self.doc.dirty = True
        self.doc.changed.emit("results")
        self.open_report(r.name)

    def plot_fields(self, quantity: str) -> None:
        from .fieldplot_dialogs import FieldPlotDialog, default_attributes
        sols = F.field_solutions(self.doc)
        if not sols:
            QMessageBox.information(self, "Fields", "No field solution available. " + (
                "Analyze the design first." if schema.is_planar(self.des) else "Analyze with 'Save fields' enabled."))
            return
        faces, objs = self._plot_selection()
        dlg = FieldPlotDialog(self, quantity, has_selection=bool(faces or objs))
        if dlg.exec() != QDialog.Accepted:
            return
        v = dlg.values()
        quantity, pl = v["quantity"], v["plane"]

        def create(faces, objs):
            names = {p.name for p in self.des.field_plots}
            i = 1
            while f"{quantity}{i}" in names:
                i += 1
            props = {**default_attributes(), **v["props"]}
            fp = FieldPlot(f"{quantity}{i}", quantity, v["solution"], faces=faces if not pl else [],
                           objects=objs if not pl else [], plane=pl, props=props)
            self.des.field_plots.append(fp)
            self.doc.dirty = True
            self.doc.changed.emit("fields")
            self.show_field_plot(fp.name)
        if dlg.needs_pick():
            self.pick_plot_targets("solids" if v["props"]["Volume"] == "True" else "faces", create)
        else:
            create(faces, objs)

    def pick_plot_targets(self, what: str, on_use) -> None:
        """Plot on a selection with nothing selected: the faces, objects or solids are picked in the 3D view,
        with a box that says what to pick; Plot calls on_use(faces, objects)."""
        from .fieldplot_dialogs import PickTargets
        old = getattr(self, "_pick_bar", None)
        if old is not None:
            try:
                if old.isVisible():
                    old.reject()
            except RuntimeError:            # closed and deleted
                pass
        self._pick_bar = PickTargets(self, what, on_use)
        self._pick_bar.show()

    def _on_current_plot(self, fn) -> None:
        """Ribbon buttons act on the plot selected in the project tree, else the one on screen."""
        sel = self.project_tree.currentItem()
        from .trees import ROLE
        data = sel.data(0, ROLE) if sel is not None else None
        name = data[1] if isinstance(data, tuple) and data and data[0] == "fieldplot" else self.anim_plot
        if not name and self.des.field_plots:
            name = self.des.field_plots[-1].name
        if not name:
            QMessageBox.information(self, "Field Plot", "Create a field plot first.")
            return
        fn(name)

    def modify_field_plot(self, name: str) -> None:
        """Change quantity, solution, frequency, phase, port or location of an existing plot."""
        mp = next((p for p in self.des.field_plots if p.name == name and p.quantity == "Mesh"), None)
        if mp is not None:
            if self._mesh_dialog(mp):
                self.show_field_plot(name)
            return
        rf = next((p for p in self.des.field_plots if p.name == name and p.quantity == "RadiationField"), None)
        if rf is not None:
            self._modify_radiation(rf)
            return
        if self._modify_site_field(name):
            return
        from .fieldplot_dialogs import FieldPlotDialog
        fp = next((p for p in self.des.field_plots if p.name == name), None)
        if fp is None:
            return
        faces, objs = self._plot_selection()
        dlg = FieldPlotDialog(self, fp.quantity, fp, has_selection=bool(faces or objs))
        if dlg.exec() != QDialog.Accepted:
            return
        v = dlg.values()

        def apply(faces, objs):
            new = v["name"] or fp.name
            if new != fp.name and any(p.name == new for p in self.des.field_plots):
                QMessageBox.warning(self, "Modify Field Plot", f"A plot named '{new}' already exists.")
                new = fp.name
            if self.anim_plot == fp.name:
                self.anim_plot = new
            fp.name = new
            fp.quantity, fp.solution = v["quantity"], v["solution"]
            fp.props.update(v["props"])
            if v["plane"]:
                fp.plane, fp.faces, fp.objects = v["plane"], [], []
            elif not v["keep"] and (faces or objs):
                fp.plane, fp.faces, fp.objects = "", faces, objs
            elif fp.plane and not v["keep"]:
                fp.plane = ""
            self.doc.dirty = True
            self.doc.changed.emit("fields")
            self.project_tree.rebuild()
            self.show_field_plot(fp.name)
        if dlg.needs_pick():
            v["keep"] = False
            self.pick_plot_targets("solids" if v["props"]["Volume"] == "True" else "faces", apply)
        else:
            apply(faces, objs)

    def field_plot_attributes(self, name: str) -> None:
        mp = next((p for p in self.des.field_plots if p.name == name and p.quantity == "Mesh"), None)
        if mp is not None:
            if self._mesh_dialog(mp):
                self.show_field_plot(name)
            return
        rf = next((p for p in self.des.field_plots if p.name == name and p.quantity == "RadiationField"), None)
        if rf is not None:
            self._modify_radiation(rf)
            return
        if self._modify_site_field(name):
            return
        from .fieldplot_dialogs import PlotAttributesDialog
        if not any(p.name == name for p in self.des.field_plots):
            return
        if self.anim_plot != name or name not in self.view.overlay_actors:
            self.show_field_plot(name)
        dlg = PlotAttributesDialog(self, name)
        dlg.show()
        self._attr_dlg = dlg

    def show_field_plot(self, name: str, focus: bool = True) -> None:
        """Draw (or redraw) a field overlay. focus: it becomes the selected plot and the other field plots
        are drawn half transparent; focus=False redraws it in place (Edit Sources, adaptive passes): the open
        tab, the selection and the other overlays stay."""
        if not any(p.name == name for p in self.des.field_plots):
            return
        if focus and name in self.anim_bar.names:
            self.anim_bar.close_player()          # the plot changed: its frames are stale
        self._hidden_plots.discard(name)
        if not self._draw_field_plot(name, loud=True):
            return
        if focus:
            self.tabs.setCurrentIndex(0)          # the plot is in the 3D Modeler (e.g. from the Equations tab)
            self.doc.select([])
            self.show_overlays([name])

    def _focus_field_plot(self, name: str) -> None:
        """A field plot clicked in the project tree: shown in front of the others, in the 3D Modeler tab
        (also from a report or the Equations tab, #758)."""
        self.doc.select([])
        self.show_overlays([name])
        self.tabs.setCurrentIndex(0)

    def show_overlays(self, sel: list[str] | None) -> None:
        """All field plots on screen: the ones in sel drawn full, the others half transparent; sel None
        (the Field Overlays folder): all full. Plots not drawn yet are drawn now."""
        names = [p.name for p in self.des.field_plots]
        sel = [n for n in (sel or []) if n in names]
        if sel:
            self._hidden_plots.difference_update(sel)
        else:
            self._hidden_plots.clear()
        for n in names:
            if n not in self.view.overlay_actors and n not in self._hidden_plots:
                self._draw_field_plot(n, loud=n in sel)
        self.view.set_overlay_focus(set(sel) if sel else None)
        if not self.view.overlay_actors:
            return
        self.tabs.setCurrentIndex(0)
        shown = [n for n in sel if n in self.view.overlay_actors]
        info = self._overlay_info.get(shown[-1], "") if len(shown) == 1 else \
            ", ".join(shown or [n for n in names if n in self.view.overlay_actors])
        self.hint.setText(info)
        # Animate acts on the selected plot; with none selected on a field plot rather than a radiation pattern
        kind = {p.name: p.quantity for p in self.des.field_plots}
        plots = [n for n in reversed(shown or names) if n in self.view.overlay_actors and kind[n] not in ("Mesh", "EmissionPattern", "NearMagneticField")]
        if not shown:
            plots.sort(key=lambda n: kind[n] == "RadiationField")
        if plots:
            self.anim_plot = plots[0]

    def _field_plot_setup(self, fp) -> str | None:
        """The setup whose solution a field plot shows ("Setup1 : LastAdaptive"; a radiation plot names only the
        solution, its setup is the first one with far field data, or the first setup)."""
        setup = fp.solution.split(":")[0].strip() if ":" in (fp.solution or "") else ""
        if not setup and self.des.setups:
            setup = self.des.setups[0].name
            if self.doc.project.path:
                for s in self.des.setups:
                    if solution_state(self.doc, s.name):
                        setup = s.name
                        break
        return setup or None

    def _draw_field_plot(self, name: str, loud: bool = True) -> bool:
        """Compute and draw one field overlay; loud: errors and warnings go to the message window."""
        fp = next((p for p in self.des.field_plots if p.name == name), None)
        if fp is None:
            return False
        setup = self._field_plot_setup(fp)
        if setup is None or not solution_state(self.doc, setup):
            # an example opened as a copy (not saved), a project that was never analyzed: nothing to draw, and not an
            # error ("argument should be a str ... not NoneType", "enable 'Save fields'"). The plot appears once the
            # setup has been analyzed.
            self._overlay_info[name] = "no solution yet: analyze the setup first"
            if loud:
                self.msgs.add("info", f"Field plot '{name}': no solution yet, analyze "
                                      f"{repr(setup) if setup else 'the setup'} first")
            return False
        from .busy import waiting
        if waiting():
            # the window waits for a worker thread (another plot, a computation, a rebuild) and a timer or the end
            # of an analysis asks for this plot: the field kernels must not run in two threads at once, and one
            # wait at a time keeps it simple; drawn when it is done
            self._plots_waiting = getattr(self, "_plots_waiting", set()) | {name}
            self._live_refresh(plots=True)
            return False
        self._drawn_plots[name] = self._plot_settings(fp)
        # computed in a worker thread (run_post): the window stays alive and shows the pulsing Hertzon symbol;
        # the plot reads copies of the display meshes it lies on, the view keeps drawing its own
        snap = F.ViewSnapshot(self.view, [*(fp.objects or []), *[r.obj for r in (fp.faces or [])]])
        if fp.quantity == "Mesh":
            try:
                meshes, info = self.run_post(f"Mesh plot '{name}'", lambda _p: F.mesh_overlay(
                    self.doc, snap, fp.solution, fp.objects, fp.props.get("Quality", "None")))
            except Exception as e:  # noqa: BLE001
                if loud:
                    self.msgs.add("error", f"{name}: {e}")
                return False
            self.view.set_overlay(name, meshes)
            self._overlay_info[name] = info
            return True
        if fp.quantity == "RadiationField":
            try:
                from .radiation import overlay
                meshes, info = overlay(self.doc, fp)
            except Exception as e:  # noqa: BLE001
                if loud:
                    self.msgs.add("error", f"{name}: {e}")
                return False
            self.view.set_overlay(name, meshes)
            self._overlay_info[name] = info
            return True
        if fp.quantity in ("EmissionPattern", "NearMagneticField"):
            from . import site_fields
            try:
                meshes, info = self.run_post(f"Field plot '{name}'", lambda _p: site_fields.overlay(self.doc, fp))
            except Exception as e:  # noqa: BLE001
                if loud:
                    self.msgs.add("error", f"{name}: {e}")
                return False
            self.view.set_overlay(name, meshes)
            self._overlay_info[name] = info
            return True
        try:
            meshes, info = self.run_post(f"Field plot '{name}'", lambda _p: F.make_overlay(
                self.doc, snap, fp.quantity, fp.solution, int(fp.props.get("freq", 0)), int(fp.props.get("port", 1)),
                float(fp.props.get("phase", 0)), fp.faces, fp.objects, fp.plane, attrs=fp.props, animating=False))
        except Exception as e:  # noqa: BLE001
            if loud:
                self.msgs.add("error", f"Field plot '{name}': {e}")
            return False
        if solution_state(self.doc, fp.solution.split(" : ")[0].strip()) == "outdated":
            if loud:
                self.msgs.add("warning", f"Field plot '{name}' shows an outdated solution: the model or setup "
                                         "changed after it was computed. Analyze again.")
            info = info + "   [outdated solution]"
        self.view.set_overlay(name, meshes)
        self._plot_geom[name] = self._helper_geometry(fp)
        self.field_ranges = getattr(self, "field_ranges", {})
        if meshes and meshes[0][1].get("clim") is not None:
            self.field_ranges[name] = tuple(meshes[0][1]["clim"])
        self._overlay_info[name] = info
        if loud and "  (" in info:
            self.msgs.add("info" if "(planar solution" in info else "warning",       # what it shows, not a fault
                          f"Field plot '{name}': {info.split('  (', 1)[1].rstrip(')')}")
        return True

    def _helper_geometry(self, fp) -> tuple:
        """The display shapes of the non-model objects a field plot lies on (helper sheets drawn for plots)."""
        names = dict.fromkeys([*(fp.objects or []), *[r.obj for r in (fp.faces or [])]])
        return tuple((n, id(self.doc.tess.get(n))) for n in names
                     if self.des.has_obj(n) and not self.des.obj(n).model)

    def _follow_helper_plots(self) -> None:
        """A field plot on a non-model object follows the object: moved, resized or reshaped, the plot is
        drawn again on the new shape (the solution stays valid, the object is not part of the model)."""
        geo = self._plot_geom
        for fp in self.des.field_plots:
            old = geo.get(fp.name)
            if not old or fp.name not in self.view.overlay_actors:
                continue
            new = self._helper_geometry(fp)
            if new == old or len(new) != len(old) or any(n not in self.doc.tess for n, _ in new):
                continue
            if fp.name in self.anim_bar.names:
                self.anim_bar.close_player()        # its frames show the old shape
            self._draw_field_plot(fp.name, loud=True)

    def edit_sources(self, _checked: bool = False, signals: bool = False) -> None:
        """Edit Sources: post-processing magnitudes/phases and the incident wave field type. signals: opens with that tab."""
        from .dialogs import EditSourcesDialog
        from .terminal_dialogs import field_terminal_names
        from ..model import sources as SRC
        # the terminals of a terminal solution, or the modes of wave ports with several modes (#437): the
        # excitations whose fields the newest solution stores
        names = field_terminal_names(self.doc)
        if not SRC.defaults(self.des, names):
            QMessageBox.information(self, "Edit Sources", "Assign a port or an incident wave first.")
            return
        state = {"applied": None}

        before = SRC.get(self.des, names) or SRC.defaults(self.des, names)

        def apply(sources, ftype):
            from ..model import signals as SG
            signals = dlg.signals()
            if state["applied"] == (sources, ftype, signals):
                return
            if state["applied"] is None:
                self.doc.checkpoint()      # one undo step for the whole dialog
            state["applied"] = (sources, ftype, signals)
            SG.set_(self.des, signals)
            # only the signals were edited: the powers stay as if the dialog had never been opened
            untouched = not self.des.settings.get("Sources") and signals is not None and sources == before
            self._apply_sources(None if untouched else sources, ftype)

        from .terminal_dialogs import field_source_labels
        dlg = EditSourcesDialog(self, self.des, on_apply=apply, names=names, labels=field_source_labels(self.doc),
                                project=self.doc.project)
        if signals and dlg.signals_tab is not None:
            dlg.tabs.setCurrentWidget(dlg.signals_tab)
        if dlg.exec() == QDialog.Accepted:
            apply(*dlg.values())

    def _apply_sources(self, sources: dict | None, ftype: str) -> None:
        """Store the Edit Sources values (None: back to one port) and update everything that shows the
        excitation: field and radiation plots, animations, reports."""
        from ..model import sources as SRC
        SRC.set_(self.des, sources, ftype)
        self.doc.commit("sources", geometry=False)
        self.anim_bar.close_player()
        shown = [p.name for p in self.des.field_plots if p.name in self.view.overlay_actors]
        for name in shown:
            try:
                self.show_field_plot(name, focus=False)
            except Exception as e:  # noqa: BLE001
                self.msgs.add("error", f"{name}: {e}")
        for w in list(self.report_tabs.values()):
            w.refresh()

    def toggle_animation(self) -> None:
        """Animate: set up the swept variable, precompute all frames, then play them back."""
        if self.anim_bar.is_playing():
            self.anim_bar.pause()
            return
        if not self.anim_plot:
            QMessageBox.information(self, "Animate", "Create a field plot first.")
            return
        fp = next((p for p in self.des.field_plots if p.name == self.anim_plot), None)
        if fp is None:
            return
        from .animation import AnimationSetupDialog
        try:
            c = self.animation_choices(fp)
        except Exception as e:  # noqa: BLE001
            self.msgs.add("error", f"Animate: {e}")
            return
        if not c.variables:
            QMessageBox.information(self, "Animate", c.why)
            return
        dlg = AnimationSetupDialog(self, fp, c.freqs, c.ports, phase=bool(c.plots))
        for i in reversed(range(dlg.var.count())):
            if dlg.var.itemText(i) not in c.variables:
                dlg.var.removeItem(i)
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            self.start_animation(fp, c, dlg.var.currentText(), dlg.frames(fp))
        except Exception as e:  # noqa: BLE001
            self.msgs.add("error", f"Animate '{fp.name}': {e}")

    def animation_choices(self, fp):
        """What Animate offers for the plot fp: variables (Phase, Frequency, Excitation; none: why says the reason),
        freqs (Hz) and ports of its solution, the plots animated together and the patterns that join a frequency
        sweep. Every field plot on screen is animated together (local); mesh plots stay as they are, radiation patterns
        follow a frequency sweep when their solution has several frequencies."""
        from types import SimpleNamespace
        from . import radiation
        on = [p for p in self.des.field_plots if p.name in self.view.overlay_actors or p is fp]
        patterns = [p for p in on if p.quantity == "RadiationField"
                    and len(radiation.frequencies(self.doc, p.solution, p.props.get("sphere", ""))) > 1]
        plots = [p for p in on if p.quantity not in ("Mesh", "RadiationField", "EmissionPattern", "NearMagneticField")]
        if fp.quantity == "RadiationField":
            freqs = [f for _, f in radiation.frequencies(self.doc, fp.solution, fp.props.get("sphere", ""))]
            plots = [p for p in plots if len(F.solution_frequencies(self.doc, p.solution)) > 1]
            # the phase does not change a pattern
            variables, ports = ["Frequency"] if len(freqs) > 1 else [], []
            why = (f"{fp.name} shows '{fp.solution}', which has the far field at one frequency only. To animate the "
                   "pattern over frequency choose a sweep as its Solution: a Discrete or Fast sweep with 'Save far "
                   "fields'.")
        else:
            st, sol = F.store_for(self.doc, fp.solution)
            flds = F.stored_fields(st, sol)
            freqs, ports = F.frequencies(flds), F.ports(flds)
            variables = [v for v, ok in (
                ("Phase", not all(p.quantity.startswith("ComplexMag") for p in plots)),
                ("Frequency", len(freqs) > 1), ("Excitation", len(ports) > 1)) if ok]
            why = (f"{fp.quantity} is the amplitude: it does not depend on the phase, and the solution has only one "
                   f"frequency and excitation. Plot {fp.quantity.replace('ComplexMag', 'Mag')} (the value at a phase) "
                   "to animate it.")
        return SimpleNamespace(variables=variables, why=why, freqs=freqs, ports=ports, plots=plots, patterns=patterns)

    def start_animation(self, fp, choices, variable: str, frames: list, step=None) -> list[str] | None:
        """Compute the frames of the plot fp and the plots animated with it (animation_choices) and play them.
        Returns the names of the animated plots, None when the user cancelled."""
        from .animation import precompute
        if fp.name not in self.view.overlay_actors:
            self.show_overlays([fp.name])
        plots = [*choices.plots, *(choices.patterns if variable == "Frequency" else [])]
        got = precompute(self, plots, frames, step)
        if not got:
            return None
        self.tabs.setCurrentIndex(0)
        self.anim_bar.load([p.name for p in plots], got)
        self.anim_bar.play()
        return [p.name for p in plots]

    def export_animation_gif(self) -> None:
        if not self.anim_bar.frames:
            QMessageBox.information(self, "Export GIF", "Start an animation first (Animate).")
            return
        self.anim_bar.export_gif()

    def clear_overlays(self, hide: bool = True) -> None:
        """Remove all field overlays; hide: they stay hidden until a plot or the Field Overlays folder is
        selected again."""
        self.anim_timer.stop()
        self.anim_bar.close_player()
        self.view.clear_overlays()
        if hide:
            self._hidden_plots = {p.name for p in self.des.field_plots}

    def _sync_overlays(self) -> None:
        """Overlays (and animation frames) of field plots that no longer exist are taken off the screen."""
        names = {p.name for p in self.des.field_plots}
        if any(n not in names for n in self.anim_bar.names):
            self.anim_bar.close_player()          # its frames would draw the deleted plot again
        gone = [n for n in self.view.overlay_actors if n not in names]
        for n in gone:
            self.view.remove_overlay(n, render=False)
            self._overlay_info.pop(n, None)
            self._drawn_plots.pop(n, None)
        self._hidden_plots &= names
        if self.anim_plot and self.anim_plot not in names:
            self.anim_plot = None
        if gone:
            self.hint.setText("Ready")
            self.view.request_render()

    def hide_overlay(self, name: str) -> None:
        if name in self.anim_bar.names:
            self.anim_bar.close_player()
        self._hidden_plots.add(name)
        self.view.remove_overlay(name)

    def plot_mesh(self, objs: list[str] | None = None) -> None:
        """Plot Mesh: listed under Field Overlays; Modify sets the element quality colouring."""
        objs = objs or self.doc.selected_objects()
        if not self.des.setups:
            QMessageBox.information(self, "Plot Mesh", "Analyze first.")
            return
        if not objs:
            self.pick_plot_targets("objects", lambda _faces, picked: self.plot_mesh(picked))
            return
        names = {p.name for p in self.des.field_plots}
        i = 1
        while f"Mesh{i}" in names:
            i += 1
        self.doc.checkpoint()
        self.des.field_plots.append(FieldPlot(f"Mesh{i}", "Mesh", self.des.setups[0].name, objects=list(objs),
                                              props={"Quality": "None"}))
        self.doc.commit("all", geometry=False)
        self.show_field_plot(f"Mesh{i}")

    def plot_mesh_auto_open(self) -> None:
        """Plot Mesh on the air region of Auto Open: built by the solver, it is no model object to pick."""
        if self.des.settings.get("AutoOpen", "Off") == "Off":
            QMessageBox.information(self, "Plot Mesh", "Auto Open is off in this design.")
            return
        self.plot_mesh([F.AUTO_OPEN_REGION])

    def _mesh_dialog(self, fp) -> bool:
        from PySide6.QtWidgets import QFormLayout, QDialogButtonBox
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Modify {fp.name}")
        fl = QFormLayout(dlg)
        fl.addRow("Objects:", QLabel(", ".join(fp.objects)))
        q = QComboBox()
        q.addItems(F.MESH_QUALITY)
        q.setCurrentText(fp.props.get("Quality", "None"))
        fl.addRow("Element quality:", q)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        fl.addRow(bb)
        if dlg.exec() != QDialog.Accepted:
            return False
        self.doc.checkpoint()
        fp.props = {**fp.props, "Quality": q.currentText()}
        self.doc.commit("all", geometry=False)
        return True

    # ==========================================================================================
    # project tree interaction
    # ==========================================================================================
    def _project_selected(self, data) -> None:
        # Properties follows the Project Manager: several items or an item without properties (a group, a
        # report, a field overlay, nothing) leave it empty; deselecting the item shown empties it too
        kind0 = data[0] if isinstance(data, tuple) and data else None
        if isinstance(data, list) or kind0 not in ("boundary", "excitation", "meshop", "setup", "sweep", "design",
                                                   "fieldplot", "sphere", "emission"):
            if data is not None or not self._props_shows_model():
                self.props.clear()
        if isinstance(data, list):
            ass = []
            for d in data:
                if d and d[0] in ("boundary", "excitation", "meshop"):
                    try:
                        ass.append(self.des.assignment(d[1]))
                    except KeyError:
                        pass
            self.view.show_assignments(ass)
            plots = [d[1] for d in data if d and d[0] == "fieldplot"]
            if plots:
                self.doc.select([])
                self.show_overlays(plots)
            elif any(d == ("group", "Field Overlays") for d in data):
                self.show_overlays(None)
            return
        if not data:
            self.view.show_assignments([])
            return
        kind = data[0]
        if kind in ("boundary", "excitation", "meshop"):
            try:
                self.view.show_assignments([self.des.assignment(data[1])])
            except KeyError:
                return
            self.props.show_assignment(kind, data[1])
        else:
            self.view.show_assignments([])
        if kind == "setup":
            self.props.show_setup(data[1])
        elif kind == "sweep":
            self.props.show_sweep(data[1], data[2])
        elif kind == "design":
            self._open_design(data[1])
            self.props.show_design()
        elif kind == "connector":
            from ..model import connectors as CN
            try:
                pa = CN.parts_of(CN.instance(self.des, data[1]))
            except KeyError:
                return
            self.doc.select([Pick(n) for n in pa.body + pa.footprint if self.des.has_obj(n)])
        elif kind == "fieldplot":
            self._focus_field_plot(data[1])
            self.props.show_field_plot(data[1])
        elif kind == "sphere":
            self.props.show_sphere(data[1])
        elif kind == "emission":
            self.props.show_emission(data[1])
        elif data == ("group", "Field Overlays"):
            self.show_overlays(None)

    def _project_activated(self, data, tab: str = "") -> None:
        if not data:
            return
        kind = data[0]
        if kind in ("ai_chat", "ai_agent") or data == ("group", "AI"):
            self._ai_chat_action("open", data[1] if kind == "ai_chat" else None)
            return
        if kind in ("boundary", "excitation", "meshop"):
            a = self.des.assignment(data[1])
            fam = {"boundary": "boundary", "excitation": "excitation", "meshop": "mesh"}[kind]
            snapshot = self.doc.project.to_dict()
            backing: list = []
            if edit_assignment(self, self.doc, fam, a, tab=tab, backing=backing):
                self.doc.undo_stack.append(snapshot)
                if backing:
                    self._add_backing(backing)
                else:
                    self.doc.commit("boundaries", geometry=False)
        elif kind == "setup" and not self._is_circuit():      # a circuit setup is only its sweeps
            snapshot = self.doc.project.to_dict()
            if edit_setup(self, self.doc, self.des.setup(data[1])):
                self.doc.undo_stack.append(snapshot)
                self.doc.commit("analysis", geometry=False)
        elif kind == "sweep":
            st = self.des.setup(data[1])
            sw = next(x for x in st.sweeps if x.name == data[2])
            snapshot = self.doc.project.to_dict()
            if edit_sweep(self, self.doc, sw):
                self.doc.undo_stack.append(snapshot)
                self.doc.commit("analysis", geometry=False)
        elif kind == "sphere":
            sp = next(x for x in self.des.spheres if x.name == data[1])
            if edit_sphere(self, self.doc, sp):
                self.doc.commit("radiation", geometry=False)
                self._redraw_patterns(sp.name)
                self.props.follow_plots()
        elif kind == "emission":
            from .dialogs import edit_emission
            es = next(x for x in self.des.emissions if x.name == data[1])
            snapshot, old = self.doc.project.to_dict(), es.name
            if edit_emission(self, self.doc, es):
                self.doc.undo_stack.append(snapshot)
                for r in self.des.reports:
                    if r.props.get("emission") == old:
                        r.props["emission"] = es.name
                self.doc.commit("radiation", geometry=False)
                self._emission_edited()
        elif kind == "report":
            self.open_report(data[1])
        elif kind == "fieldplot":
            self._focus_field_plot(data[1])        # Modify... is in the context menu (#758)
        elif kind == "equation":
            self.fields_calculator(data[1])
        elif kind == "eqfunc":
            self.equation_functions(data[1])
        elif kind == "optim":
            self.edit_optimization(data[1])
        elif kind == "param":
            self.edit_parametric(data[1])
        elif kind == "variation":
            self.show_variation(data[1], json.loads(data[2]))
        elif kind in ("design",):
            self.edit_variables(False)
        elif kind == "materials":
            self.edit_materials()
        elif kind == "projvars":
            self.edit_variables(True)
        elif kind == "autoopen":
            self.solution_type()
        elif kind in ("model", "schematic"):
            self.tabs.setCurrentIndex(0)

    def _open_design(self, name: str, fit: bool = True) -> None:
        """Show the design `name`; `fit` fits the view to it (off: keep the camera as it is)."""
        if name != self.doc.design_name:
            self._close_reports()
            self.view.clear_overlays()
            # set before the switch: its rebuild fits the view and clears the flag; set afterwards, the flag stayed on
            # and the first edit in the design fitted the view again (#696)
            self.view._first_fit = fit
            new = next((d for d in self.doc.project.designs if d.name == name), None)
            docks = [getattr(self, "_circuit_tuning_dock", None)]   # the circuit tuning belongs to its design
            if getattr(new, "kind", "3d") == "circuit":
                docks.append(getattr(self, "_tuning_dock", None))
            for dock in docks:
                if dock is not None and dock.isVisible():
                    dock.hide()
            self.doc.set_design(name)
            if not fit:
                self.view._first_fit = False    # the switch may pass an empty model, which asks for a fit

    def _project_context(self, data, pos) -> None:
        m = QMenu(self)
        if not data:
            return
        kind = data[0]
        if kind in ("ai_chat", "ai_agent") or data == ("group", "AI"):
            if kind == "ai_chat":
                cid = data[1]
                m.addAction("Open", lambda: self._ai_chat_action("open", cid))
                m.addAction("Rename...", lambda: self._ai_chat_action("rename", cid))
                m.addAction("Delete", lambda: self._ai_chat_action("delete", cid))
            else:
                m.addAction("Show AI Chat", lambda: self._ai_chat_action("open"))
                agent = data[1] if kind == "ai_agent" else None
                m.addAction("New Chat", lambda: self._ai_chat_action("new", agent))
            m.exec(pos)
            return
        if kind == "project":
            m.addAction("Insert Design", self.insert_design)
            m.addAction("Save", self.file_save)
            m.addAction("Rename...", self.rename_project)
            m.addAction("Project Variables...", lambda: self.edit_variables(True))
        elif kind == "design":
            name = data[1]

            def opened(fn):
                # a right click does not open another design; an action on it opens it first
                return lambda *_: (self._open_design(name), fn())
            m.addAction("Solution Type...", opened(self.solution_type))
            m.addAction("Design Properties...", opened(lambda: self.edit_variables(False)))
            m.addAction("Validation Check...", opened(self.validation_check))
            m.addAction("Analyze All", opened(self.analyze_all))
            m.addSeparator()
            m.addAction("Rename...", lambda: self.rename_design(name))
            m.addAction("Copy Design", opened(self.copy_design))
            m.addAction("Delete Design", lambda: self.delete_design(name))
        elif kind == "autoopen":
            m.addAction("Auto Open / Solution Type...", self.solution_type)
            self._grey(m, m.addAction("Plot Mesh", self.plot_mesh_auto_open), self._unless_planar(NO_PLANAR_MESH))
        elif kind == "group":
            g = data[1]
            if g == "Boundaries":
                sub = m.addMenu("Assign")
                for k in schema.boundary_table(self.des):
                    self._assign_action(sub, "boundary", k)
                m.addAction("Auto Open / Solution Type...", self.solution_type)
                m.addAction("Delete All", lambda: self.delete_all("boundary"))
            elif g == "Excitations":
                sub = m.addMenu("Assign")
                for k in schema.excitation_table(self.des):
                    self._assign_action(sub, "excitation", k)
                if not schema.is_static(self.des):
                    m.addAction("Edit Sources...", self.edit_sources)
                    m.addAction("Differential Pairs...", self.differential_pairs)
                m.addAction("Delete All", lambda: self.delete_all("excitation"))
            elif g == "Mesh":
                sub = m.addMenu("Assign Mesh Operation")
                for k in schema.MESH_OPS:
                    self._assign_action(sub, "mesh", k)
            elif g == "Analysis" and self._is_circuit():
                if not self.des.setups:
                    m.addAction("Add Analysis", self._add_circuit_setup)
                else:
                    m.addAction("Add Frequency Sweep...", lambda: self.add_sweep(self.des.setups[0].name))
                m.addAction("Analyze All", self.analyze_all)
            elif g == "Analysis":
                m.addAction("Add Solution Setup...", self.add_setup)
                if not schema.is_static(self.des):
                    self._grey(m, m.addAction("Add Eigenmode Setup...", lambda: self.add_setup(True)),
                               self._unless_planar(NO_PLANAR_EIGEN))
                m.addAction("Analyze All", self.analyze_all)
            elif g == "Results":
                self._fill_report_menu(m)
                m.addSeparator()
                if len(self.des.setups) > 1:
                    sd = m.addMenu("Solution Data")
                    for su in self.des.setups:
                        sd.addAction(su.name, lambda _=False, n=su.name: self.solution_data(n))
                elif self.des.setups:
                    m.addAction("Solution Data...", lambda: self.solution_data(self.des.setups[0].name))
                if not schema.is_static(self.des):
                    m.addAction("Export S-Parameters (Touchstone)...", self.export_touchstone)
                    m.addAction("Derivative Tuning...", lambda: self.derivative_tuning())
                m.addSeparator()
                m.addAction("Clean Up Solutions...", self.clean_up_solutions)
            elif g == "Equations":
                m.addAction("New Equation", self.new_equation)
                m.addAction("Open Library...", self.open_equation_library)
                m.addAction("Functions...", self.equation_functions)
                m.addSeparator()
                m.addAction("Import Equations...", lambda: self.import_equations())
                a = m.addAction("Export Equations...", self.export_equations)
                a.setEnabled(bool(self.des.field_exprs or self.des.field_funcs))
            elif g == "Field Overlays":
                m.addAction("Clear Overlays", self.clear_overlays)
            elif g == "Radiation":
                m.addAction("Insert Far Field Setup > Infinite Sphere...", self.add_sphere)
                m.addAction("Insert Emission Setup...", self.add_emission)
            elif g == "Optimization":
                m.addAction("Add Parametric...", self.add_parametric)
                m.addAction("Add Tolerance...", self.add_tolerance)
                m.addAction("Add Optimization...", self.add_optimization)
                if self.des.parametrics:
                    m.addSeparator()
                    m.addAction("Analyze All Parametrics", self.analyze_all_parametrics)
        elif kind in ("boundary", "excitation", "meshop"):
            m.addAction("Properties...", lambda: self._project_activated(data))
            a = self.des.assignment(data[1])
            m.addAction("Disable" if a.enabled else "Enable", lambda: self._toggle_enabled(data[1]))
            if kind != "meshop":
                m.addAction("Reassign to Selection", lambda: self._reassign(data[1]))
            if a.kind in ("Lumped Port", "Lumped RLC"):
                m.addSeparator()
                m.addAction("Draw Integration Line", lambda: self.draw_integration_line(data[1]))
                m.addAction("Auto Integration Line", lambda: self.auto_integration_line(data[1]))
                m.addSeparator()
            if a.kind == "Lumped Port" and kind == "excitation":
                self._connector_port_menu(m, data[1])
            if a.kind == "Wave Port":
                m.addSeparator()
                m.addAction("PEC Backing...", lambda: self._project_activated(data, tab="PEC Backing"))
                n = max(1, int(float(a.props.get("NumberOfModes", "1") or 1)))
                from ..model.objframe import mode_line_key
                for k in range(1, n + 1):
                    sfx = f": Mode {k}" if n > 1 else ""
                    m.addAction(f"Draw Integration Line{sfx}", lambda k=k: self.draw_integration_line(data[1], k))
                    if a.props.get(mode_line_key(k), "").strip():
                        m.addAction(f"Clear Integration Line{sfx}",
                                    lambda k=k: self.clear_integration_line(data[1], k))
                m.addSeparator()
                term = self.des.settings.get("SolutionType") == "Terminal"
                for k in range(1, (n if not term else max(n, 4)) + 1):
                    m.addAction(f"Port Field Display: Mode {k}", lambda k=k: self.port_field_display(data[1], k))
                m.addAction("Hide Port Field", lambda: self.view.remove_overlay(f"Port field {data[1]}"))
                m.addSeparator()
            if a.kind in ("Wave Port", "Lumped Port"):
                m.addAction("Differential Pairs...", self.differential_pairs)
            m.addAction("Delete", self._delete_project_items)
        elif kind == "connector":
            self._connector_menu(m, data[1])
        elif kind == "group" and data[1] == "Connectors":
            sub = m.addMenu("Simulate All As")
            for md in ("Ideal", "Transition", "3D"):
                sub.addAction(_mode_label(md), lambda _=False, md=md: self.connector_mode(md, all_=True))
        elif kind == "setup" and self._is_circuit():
            m.addAction("Add Frequency Sweep...", lambda: self.add_sweep(data[1]))
            m.addAction("Analyze", lambda: self.analyze([data[1]]))
            m.addAction("Delete", self._delete_project_items)
        elif kind == "setup":
            static = schema.is_static(self.des)
            m.addAction("Properties...", lambda: self._project_activated(data))
            if not static:
                m.addAction("Add Frequency Sweep...", lambda: self.add_sweep(data[1]))
            m.addAction("Analyze", lambda: self.analyze([data[1]]))
            self._grey(m, m.addAction("Generate Mesh", lambda: self.generate_mesh([data[1]])),
                       self._unless_planar("Not needed for Planar MoM: every analysis meshes the metal in seconds"))
            m.addAction("Solution Data...", lambda: self.solution_data(data[1]))
            if not static:
                m.addAction("Derivative Tuning...", lambda: self.derivative_tuning(data[1], "LastAdaptive"))
            m.addAction("Clean Up Solutions...", lambda: self.clean_up_solutions([data[1]]))
            m.addAction("Copy", lambda: self._copy_setup(data[1]))
            m.addAction("Delete", self._delete_project_items)
        elif kind == "sweep":
            m.addAction("Properties...", lambda: self._project_activated(data))
            m.addAction("Solution Data...", lambda: self.solution_data(data[1]))
            m.addAction("Export S-Parameters (Touchstone)...",
                        lambda: self.export_touchstone(f"{data[1]} : {data[2]}"))
            m.addAction("Analyze", lambda: self.analyze_sweep(data[1], data[2]))
            m.addAction("Analyze (setup)", lambda: self.analyze([data[1]]))
            m.addAction("Derivative Tuning...", lambda: self.derivative_tuning(data[1], data[2]))
            on = self._sweep(data[1], data[2]).props.get("Enabled", "True") == "True"
            m.addAction("Disable" if on else "Enable", lambda: self._toggle_sweep(data[1], data[2]))
            m.addAction("Delete", self._delete_project_items)
        elif kind == "report":
            m.addAction("Open", lambda: self.open_report(data[1]))
            m.addAction("Rename...", lambda: self.rename_report(data[1]))
            m.addAction("Delete", self._delete_project_items)
        elif kind == "equation":
            from .calc_bridge import expression_kinds
            k = expression_kinds(self.doc).get(data[1], "")
            m.addAction("Open", lambda: self.fields_calculator(data[1]))
            if k == "field":
                m.addAction("Plot Field...", lambda: self.plot_fields(data[1]))
            elif k == "value":
                m.addAction("Add to Report", lambda: self.field_report(data[1]))
            elif k == "vector":                    # a vector value: its magnitude, the components in the report
                m.addAction("Add to Report", lambda: self.field_report(f"mag({data[1]})"))
            m.addSeparator()
            m.addAction("Rename...", lambda: self.rename_equation(data[1]))
            m.addAction("Delete", self._delete_project_items)
        elif kind == "eqfunc":
            m.addAction("Edit...", lambda: self.equation_functions(data[1]))
            m.addAction("Delete", self._delete_project_items)
        elif kind == "optim":
            m.addAction("Properties...", lambda: self.edit_optimization(data[1]))
            m.addAction("Analyze", lambda: self.analyze_optimization(data[1]))
            m.addAction("View Results...", lambda: self.optimization_results(data[1]))
            m.addAction("Apply Best Variables", lambda: self.apply_best_variables(data[1]))
            m.addSeparator()
            m.addAction("Copy", lambda: self.copy_optimization(data[1]))
            m.addAction("Delete", self._delete_project_items)
        elif kind == "variation":
            m.addAction("Show Variation", lambda: self.show_variation(data[1], json.loads(data[2])))
            m.addAction("Back to Nominal", self.show_nominal)
        elif kind == "param":
            m.addAction("Properties...", lambda: self.edit_parametric(data[1]))
            m.addAction("Analyze", lambda: self.analyze_parametric(data[1]))
            m.addAction("View Analysis Result...", lambda: self.parametric_results(data[1]))
            m.addSeparator()
            m.addAction("Copy", lambda: self.copy_parametric(data[1]))
            m.addAction("Delete", self._delete_project_items)
        elif kind == "fieldplot":
            m.addAction("Show", lambda: self.show_field_plot(data[1]))
            m.addAction("Modify...", lambda: self.modify_field_plot(data[1]))
            m.addAction("Modify Attributes...", lambda: self.field_plot_attributes(data[1]))
            m.addSeparator()
            if not any(p.name == data[1] and p.quantity in ("Mesh", "EmissionPattern", "NearMagneticField") for p in self.des.field_plots):
                m.addAction("Animate", lambda: (setattr(self, "anim_plot", data[1]), self.toggle_animation()))
            m.addAction("Hide", lambda: self.hide_overlay(data[1]))
            m.addAction("Delete", self._delete_project_items)
        elif kind == "sphere":
            m.addAction("Properties...", lambda: self._project_activated(data))
            m.addAction("Compute Antenna Parameters...", lambda: self.antenna_parameters(data[1]))
            m.addAction("Overlay 3D Pattern on Model", lambda: self.overlay_pattern(data[1]))
            m.addAction("Create Far Fields Report > 3D Polar Plot", lambda: self.create_report("3D Polar Plot"))
            m.addSeparator()
            m.addAction("Delete", self._delete_project_items)
        elif kind == "emission":
            m.addAction("Properties...", lambda: self._project_activated(data))
            m.addAction("EMC Test (Picture)...", lambda: self.emc_test(data[1]))
            m.addAction("Create Emission Report > As in the Test (Plot)",
                        lambda: self.create_report("Emission", props={"emission": data[1]}))
            m.addAction("Create Emission Report > All Angles (Plot)",
                        lambda: self.create_report("Emission", props={"emission": data[1], "angles": "all"}))
            m.addAction("Create Emission Report > By Source (Plot)",
                        lambda: self.create_report("Emission", props={"emission": data[1], "angles": "sources"}))
            m.addAction("Create Emission Report > By Direction (Polar Plot)",
                        lambda: self.create_report("Emission Pattern", props={"emission": data[1]}))
            m.addAction("Create Emission Report > Over the Turntable Angle (Plot)",
                        lambda: self.create_report("Emission Angle", props={"emission": data[1]}))
            m.addAction("Create Emission Report > Highest Peaks (Table)",
                        lambda: self.create_report("Emission Table", props={"emission": data[1]}))
            m.addAction("Edit Sources (Signals)...", self.edit_sources)
            m.addSeparator()
            m.addAction("Delete", self._delete_project_items)
        if not m.isEmpty():
            m.exec(pos)

    def _toggle_enabled(self, name: str) -> None:
        self.doc.checkpoint()
        a = self.des.assignment(name)
        a.enabled = not a.enabled
        self.doc.commit("boundaries", geometry=False)

    # ---- lumped components (Lumped Elements tab) ---------------------------------------------
    def _trace_points_mm(self, name: str) -> np.ndarray:
        t = self.doc.tess.get(name)
        if t is None:
            raise ValueError(f"'{name}' has no geometry")
        return np.asarray(t.points, float) * 1e3

    def insert_component(self, kind: str, package: str | None = None) -> None:
        """SMD component with its pads, element sheet and Lumped RLC boundary: placed by a click on the board,
        or in the gap between the two selected traces."""
        objs = self.doc.selected_objects() if self.doc.selection_mode == "object" else []
        if len(objs) == 2 and all(self.des.has_obj(o) and self.des.obj(o).dim >= 2 for o in objs):
            self._insert_between(kind, package, objs)
            return
        self._place_target = (kind, package)
        self.start_draw("PlaceComponent")

    def _component_placed(self, p) -> None:
        from ..model import lumped as LU
        from .lumped_dialogs import ComponentDialog
        kind, package = getattr(self, "_place_target", ("C", None))
        normal = PLANE_NORMAL[self.view.grid_plane]
        dlg = ComponentDialog(self, kind, None, package, normal)
        if dlg.exec() != QDialog.Accepted:
            return
        v = dlg.result_values()
        place = LU.Placement(tuple(float(x) * 1e3 for x in p), v["axis"], normal)
        self._add_component(v, None, None, None, place)

    def _insert_between(self, kind: str, package: str | None, objs: list[str]) -> None:
        from ..model import lumped as LU
        from .lumped_dialogs import ComponentDialog
        try:
            ends = LU.trace_ends(self._trace_points_mm(objs[0]), self._trace_points_mm(objs[1]))
        except ValueError as e:
            QMessageBox.warning(self, "Insert Component", str(e))
            return
        dlg = ComponentDialog(self, kind, ends.gap, package)
        if dlg.exec() != QDialog.Accepted:
            return
        self._add_component(dlg.result_values(), objs[0], objs[1], ends, None)

    def _add_component(self, v: dict, a, b, ends, place) -> None:
        from ..model import lumped as LU
        self.doc.checkpoint()
        try:
            bnd, made, warns = LU.insert_component(
                self.doc.project, self.des, a, b, ends, v["pkg"], v["land"], v["kind"], v["value"], v["name"],
                parasitics=v["parasitics"], terminations=v["terminations"], touchstone=v["touchstone"],
                mount=v["mount"], place=place)
        except Exception as e:  # noqa: BLE001
            self.doc.undo()
            QMessageBox.warning(self, "Insert Component", str(e))
            return
        self.doc.commit("model")
        self.view.show_assignments([bnd])
        for w in warns:
            self.msgs.add("warning", f"{bnd.name}: {w}")
        where = f"between {a} and {b}" if a else "at the clicked point (move it with its variables " \
            + ", ".join(k for k in self.des.variables if k.startswith(made[-1].name + "_")) + ")"
        self.msgs.add("info", f"Inserted {v['pkg'].name} '{made[-1].name}' {where}: "
                              f"{', '.join(o.name for o in made)}")

    # ---- connectors (Connectors tab) ----------------------------------------------------------
    def _selected_lumped_port(self) -> str | None:
        """The lumped port picked in the project tree, or whose sheet is selected in 3D, or the only lumped port
        of the design without a connector."""
        from ..model import connectors as CN
        data = self.project_tree.currentItem().data(0, TREE_ROLE) if self.project_tree.currentItem() else None
        lumped = [e for e in self.des.excitations if e.kind == "Lumped Port"]
        if data and data[0] == "excitation" and any(e.name == data[1] for e in lumped):
            return data[1]
        objs = set(self.doc.selected_objects())
        for e in lumped:
            if objs & (set(e.objects) | {f.obj for f in e.faces}):
                return e.name
        free = [e.name for e in lumped if CN.connector_at(self.des, e.name) is None]
        return free[0] if len(free) == 1 else None

    def _selected_connectors(self) -> list[str]:
        """Connectors picked in the project tree or with an object selected in 3D (empty: none picked)."""
        names = []
        for it in self.project_tree.selectedItems():
            d = it.data(0, TREE_ROLE)
            if d and d[0] == "connector":
                names.append(d[1])
        groups = {self.des.obj(o).group for o in self.doc.selected_objects() if self.des.has_obj(o)}
        names += [c.name for c in self.des.connectors if c.name in groups and c.name not in names]
        return names

    def _connector_messages(self, warns) -> None:
        for w in warns:
            self.msgs.add("warning" if "missing" in w or "no " in w[:3] else "info", w)

    def connector_at_port(self, interface: str | None = None, port: str | None = None) -> None:
        """Simulate with Real Connector: a connector of the library at a lumped port at the board edge."""
        from ..model import connectors as CN
        from .connector_dialogs import ConnectorDialog
        if self._is_circuit():
            return
        port = port or self._selected_lumped_port()
        if not port:
            QMessageBox.information(self, "Real Connector", "Select the lumped port at the board edge (in the project "
                                    "tree or its sheet in 3D) that the connector replaces.")
            return
        if CN.connector_at(self.des, port) is not None:
            QMessageBox.information(self, "Real Connector", f"'{port}' has the connector "
                                    f"'{CN.connector_at(self.des, port).name}' already.")
            return
        bboxes = CN.bboxes_from_tess(self.doc.tess)
        try:
            place, warns, material = CN.port_placement(self.doc.project, self.des, port, bboxes)
        except (ValueError, KeyError) as e:
            QMessageBox.warning(self, "Real Connector", str(e))
            return
        dlg = ConnectorDialog(self, port, place, material, interface)
        if dlg.exec() != QDialog.Accepted:
            return
        v = dlg.result_values()
        self.doc.checkpoint()
        try:
            inst = CN.attach_connector(self.doc.project, self.des, port, v["part"], bboxes, v["name"])
            if v["mode"] != "Ideal":
                warns += CN.set_mode(self.doc.project, self.des, v["mode"], [inst.name])
        except Exception as e:  # noqa: BLE001
            self.doc.discard_last()
            QMessageBox.warning(self, "Real Connector", str(e))
            return
        self.doc.commit("all")
        self._connector_messages(warns + [w for w in inst.props.get("Warnings", "").split(" | ") if w])
        self.msgs.add("info", f"{inst.name}: {CN.label(CN.part(inst.part))} at {port}, simulated as "
                              f"{CN.MODE_LABELS[inst.mode]}. Switch with Connectors > Simulate As; footprint "
                              f"variables {', '.join(v for v in CN.parts_of(inst).variables if v[-2:] != '_x' and v[-2:] != '_y' and v[-2:] != '_z')}")
        self._connector_mode_notes()

    def connector_mode(self, mode: str, names: list[str] | None = None, all_: bool = False) -> None:
        from ..model import connectors as CN
        if self._is_circuit() or not self.des.connectors:
            QMessageBox.information(self, "Connectors", "This design has no connectors. Put one at a lumped port "
                                    "with Connectors > Real Connector.")
            return
        names = None if all_ else (names or self._selected_connectors() or None)
        self.doc.checkpoint()
        try:
            warns = CN.set_mode(self.doc.project, self.des, mode, names)
        except Exception as e:  # noqa: BLE001
            self.doc.discard_last()
            QMessageBox.warning(self, "Connectors", str(e))
            return
        self.doc.commit("all")
        self._connector_messages(warns)
        which = ", ".join(names) if names else "all connectors"
        self.msgs.add("info", f"{which}: {CN.MODE_LABELS[mode]}")
        self._connector_mode_notes()

    def _connector_mode_notes(self) -> None:
        """What the Transition mode still needs (solve the transition designs, then the cascade)."""
        from ..model import connectors as CN
        if not any(c.mode == "Transition" for c in self.des.connectors):
            return
        todo = CN.designs_to_solve(self.doc.project, self.des)
        self.msgs.add("info", f"Transition model: analyze {', '.join(todo)}, then the circuit design "
                              f"{CN.cascade_name(self.des)} (the S-parameters with the connectors)")

    def connector_flatten(self, names: list[str] | None = None) -> None:
        from ..model import connectors as CN
        names = names or self._selected_connectors()
        if not names:
            QMessageBox.information(self, "Flatten", "Select the connector(s) to flatten (project tree > Connectors, "
                                    "or one of their objects).")
            return
        if QMessageBox.question(self, "Flatten", f"Make {', '.join(names)} plain geometry and delete the lumped "
                                "port(s)? The connector can no longer be switched to the ideal port (Undo can).") \
                != QMessageBox.Yes:
            return
        self.doc.checkpoint()
        warns = []
        for n in names:
            warns += CN.flatten(self.doc.project, self.des, n)
        self.doc.commit("all")
        self._connector_messages(warns)

    def connector_remove(self, name: str) -> None:
        from ..model import connectors as CN
        self.doc.checkpoint()
        CN.remove_connector(self.doc.project, self.des, name)
        self.doc.commit("all")

    def _one_connector(self, title: str) -> str | None:
        names = self._selected_connectors() or [c.name for c in self.des.connectors]
        if not names:
            QMessageBox.information(self, title, "This design has no connectors.")
            return None
        if len(names) > 1:
            name, ok = QInputDialog.getItem(self, title, "Connector:", names, 0, False)
            return name if ok else None
        return names[0]

    def connector_optimize(self, name: str | None = None) -> None:
        """Adds the launch optimization to the transition design of a connector and shows that design."""
        from ..model import connectors as CN
        name = name or self._one_connector("Optimize Launch")
        if not name:
            return
        inst = CN.instance(self.des, name)
        self.doc.checkpoint()
        t = CN.ensure_transition(self.doc.project, self.des, inst)
        op = CN.add_launch_optimization(t)
        self.doc.commit("all", geometry=False)
        self.msgs.add("info", f"{t.name}: optimization '{op.name}' of {', '.join(v['name'] for v in op.variables)} "
                              f"for {op.goals[0]['calc']} <= {op.goals[0]['value']} dB up to {op.goals[0]['stop']}. "
                              f"Run it there, then Connectors > Apply Optimized Footprint in {self.des.name}.")
        self._close_reports()
        self.doc.set_design(t.name)

    def connector_pull(self, name: str | None = None) -> None:
        from ..model import connectors as CN
        name = name or self._one_connector("Apply Optimized Footprint")
        if not name:
            return
        inst = CN.instance(self.des, name)
        if not inst.props.get("Transition") or not any(d.name == inst.props["Transition"]
                                                      for d in self.doc.project.designs):
            QMessageBox.information(self, "Apply Optimized Footprint", f"{name} has no transition design yet.")
            return
        self.doc.checkpoint()
        vals = CN.pull_footprint(self.doc.project, self.des, inst)
        self.doc.commit("all")
        self.msgs.add("info", f"{name}: " + ", ".join(f"{k} = {v}" for k, v in vals.items()))

    def connector_open_transition(self, name: str | None = None) -> None:
        from ..model import connectors as CN
        name = name or self._one_connector("Open Transition Design")
        if not name:
            return
        inst = CN.instance(self.des, name)
        if CN.transition_state(self.doc.project, self.des, inst) != "current":
            self.doc.checkpoint()
            CN.ensure_transition(self.doc.project, self.des, inst)
            self.doc.commit("all", geometry=False)
        self._close_reports()
        self.doc.set_design(inst.props["Transition"])

    def connector_open_cascade(self) -> None:
        from ..model import connectors as CN
        des = self.des
        if des.kind == "circuit":
            return
        if not any(c.mode == "Transition" for c in des.connectors):
            QMessageBox.information(self, "Open Cascade", "No connector is simulated as Transition.")
            return
        self.doc.checkpoint()
        CN.build_cascade(self.doc.project, des)
        self.doc.commit("all", geometry=False)
        for p in CN.cascade_problems(self.doc.project, des):
            self.msgs.add("warning", p)
        self._close_reports()
        self.doc.set_design(CN.cascade_name(des))

    def _connector_port_menu(self, m: QMenu, port: str) -> None:
        from ..model import connectors as CN
        inst = CN.connector_at(self.des, port)
        m.addSeparator()
        if inst is None:
            sub = m.addMenu("Simulate with Real Connector")
            for it in CN.INTERFACES:
                sub.addAction(f"{it} ...", lambda _=False, it=it: self.connector_at_port(it, port))
        else:
            self._connector_menu(m.addMenu(f"Connector {inst.name}"), inst.name)
        m.addSeparator()

    def _connector_menu(self, m: QMenu, name: str) -> None:
        from ..model import connectors as CN
        inst = CN.instance(self.des, name)
        grp = QActionGroup(m)
        for md in CN.MODES:
            a = m.addAction(CN.MODE_LABELS[md], lambda _=False, md=md: self.connector_mode(md, [name]))
            a.setCheckable(True)
            a.setChecked(inst.mode == md)
            grp.addAction(a)
        m.addSeparator()
        m.addAction("Open Transition Design", lambda: self.connector_open_transition(name))
        m.addAction("Optimize Launch", lambda: self.connector_optimize(name))
        m.addAction("Apply Optimized Footprint", lambda: self.connector_pull(name))
        m.addSeparator()
        m.addAction("Flatten", lambda: self.connector_flatten([name]))
        m.addAction("Remove Connector", lambda: self.connector_remove(name))

    def draw_integration_line(self, name: str, mode: int = 1, reopen: bool = False) -> None:
        """Start and end point of the integration line (of port mode ``mode``) picked in the 3D view (two clicks,
        with snapping). ``reopen``: the port's dialog opens again when the line is drawn (Modes tab, New Line)."""
        self._line_target = (name, mode, reopen)
        self.start_draw("IntegrationLine")

    def _line_drawn(self, P: list) -> None:
        target, self._line_target = getattr(self, "_line_target", None), None
        name, mode, reopen = target if isinstance(target, tuple) else (target, 1, False)
        if not name or len(P) < 2 or name not in {a.name for a in self.des.excitations + self.des.boundaries}:
            return
        if np.linalg.norm(P[1] - P[0]) < 1e-15:
            self.msgs.add("warning", "Integration line: start and end point are the same")
            return
        self._set_integration_line(name, f"{self._pt(P[0])};{self._pt(P[1])}", mode)
        if reopen:
            from PySide6.QtCore import QTimer
            kind = "boundary" if any(b.name == name for b in self.des.boundaries) else "excitation"
            # back on the Modes tab, where New Line... was chosen (#13)
            QTimer.singleShot(0, lambda: self._project_activated((kind, name), tab="Modes"))

    def auto_integration_line(self, name: str) -> None:
        """Integration line placed again between the conductors that touch the sheet."""
        a = self.des.assignment(name)
        line = self._auto_integration_line(a.faces, a.objects)
        if not line:
            self.msgs.add("warning", f"{name}: no integration line found, draw it or enter it in the properties")
            return
        self._set_integration_line(name, line)

    def clear_integration_line(self, name: str, mode: int = 1) -> None:
        """Wave port: back to the automatic voltage line of the solver for this mode."""
        from ..model.objframe import mode_line_key
        self.doc.checkpoint()
        a = self.des.assignment(name)
        a.props[mode_line_key(mode)] = ""
        self.doc.commit("excitations", geometry=False)
        self.view.show_assignments([a])
        self.msgs.add("info", f"{name}: integration line{f' of mode {mode}' if mode > 1 else ''} set by the solver")

    def _line_on_object(self, a, line: str) -> str:
        """Integration line picked in the model (global) in the coordinates of its object and anchored to the
        sheet it lies on, so that it moves with the object and follows the sheet when a variable changes."""
        from ..model.objframe import attach_points
        try:
            return attach_points(self.des, a, line, self.doc.evaluator())
        except Exception as e:  # noqa: BLE001
            self.msgs.add("warning", f"{a.name}: integration line kept in global coordinates ({e})")
            return line

    def _set_integration_line(self, name: str, line: str, mode: int = 1) -> None:
        from ..model.objframe import mode_line_key
        self.doc.checkpoint()
        a = self.des.assignment(name)
        line = self._line_on_object(a, line)
        a.props[mode_line_key(mode)] = line
        self.doc.commit("boundaries" if any(b is a for b in self.des.boundaries) else "excitations", geometry=False)
        self.view.show_assignments([a])
        self.msgs.add("info", f"{name}: integration line{f' of mode {mode}' if mode > 1 else ''} {line}")

    def _reassign(self, name: str) -> None:
        faces, objs = self._selection_refs()
        if not faces and not objs:
            QMessageBox.information(self, "Reassign", "Select faces or objects first.")
            return
        self.doc.checkpoint()
        a = self.des.assignment(name)
        a.faces, a.objects = faces, objs
        self.doc.commit("boundaries", geometry=False)
        self.view.show_assignments([a])

    def _copy_setup(self, name: str) -> None:
        self.doc.checkpoint()
        s = copy.deepcopy(self.des.setup(name))
        s.name = self.des.unique_name(name + "_copy")
        self.des.setups.append(s)
        self.doc.commit("analysis", geometry=False)

    def _sweep(self, setup: str, name: str):
        return next(x for x in self.des.setup(setup).sweeps if x.name == name)

    def _toggle_sweep(self, setup: str, name: str) -> None:
        """a disabled sweep is skipped by Analyze (shown grey in the tree)."""
        sw = self._sweep(setup, name)
        self.doc.checkpoint()
        sw.props["Enabled"] = "False" if sw.props.get("Enabled", "True") == "True" else "True"
        self.doc.commit("analysis", geometry=False)
        self.project_tree.rebuild()
        self.msgs.add("info", f"Sweep '{setup} : {name}' {'enabled' if sw.props['Enabled'] == 'True' else 'disabled'}")

    def _delete_project_items(self) -> None:
        items = [it.data(0, Qt.UserRole + 1) for it in self.project_tree.selectedItems()]
        if not items:
            return
        self.doc.checkpoint()
        for d in items:
            if not d:
                continue
            k = d[0]
            if k == "boundary":
                self.des.boundaries = [a for a in self.des.boundaries if a.name != d[1]]
            elif k == "excitation":
                self.des.excitations = [a for a in self.des.excitations if a.name != d[1]]
            elif k == "meshop":
                self.des.mesh_ops = [a for a in self.des.mesh_ops if a.name != d[1]]
            elif k == "setup":
                self.des.setups = [s for s in self.des.setups if s.name != d[1]]
            elif k == "sweep":
                st = self.des.setup(d[1])
                st.sweeps = [s for s in st.sweeps if s.name != d[2]]
            elif k == "report":
                self.des.reports = [r for r in self.des.reports if r.name != d[1]]
                w = self.report_tabs.pop(d[1], None)
                if w is not None:
                    self.tabs.removeTab(self.tabs.indexOf(w))
            elif k == "fieldplot":
                self.des.field_plots = [p for p in self.des.field_plots if p.name != d[1]]
                self.view.remove_overlay(d[1])
            elif k == "equation":
                self.des.field_exprs = [e for e in self.des.field_exprs if e.name != d[1]]
            elif k == "eqfunc":
                self.des.field_funcs = [f for f in self.des.field_funcs if f.split("(", 1)[0].strip() != d[1]]
            elif k == "sphere":
                self.des.spheres = [s for s in self.des.spheres if s.name != d[1]]
            elif k == "emission":
                self.des.emissions = [e for e in self.des.emissions if e.name != d[1]]
            elif k == "optim":
                self.des.optimizations = [o for o in self.des.optimizations if o.name != d[1]]
            elif k == "param":
                self.des.parametrics = [o for o in self.des.parametrics if o.name != d[1]]
        self.view.show_assignments([])
        self.doc.commit("all", geometry=False)

    def insert_design(self) -> None:
        """Project > Insert Design: the same choice as the start page (3D FEM or Circuit, solution type)."""
        from .start_page import StartPageDialog
        names = {d.name for d in self.doc.project.designs}
        i = 1
        while f"Design{i}" in names:
            i += 1
        dlg = StartPageDialog(self, "insert", self.settings, default_name=f"Design{i}",
                              default_units=self.settings.value("modeler/default_units", "mm"))
        if dlg.exec() != QDialog.Accepted or dlg.choice is None:
            return
        c = dlg.choice
        name = c.name or f"Design{i}"
        if name in names:
            QMessageBox.warning(self, "Insert Design", f"A design named {name} exists already.")
            return
        d = Design(name=name, units=c.units, kind=c.kind)
        d.settings["SolutionType"] = c.solution_type
        if c.kind == "circuit":
            d.setups.append(circuit_setup())
        elif schema.is_static(d):
            d.setups.append(Setup("Setup1", props=schema.defaults(schema.static_setup(d))))
        self.doc.checkpoint()
        self.doc.project.designs.append(d)
        self.doc.commit("all", geometry=False)
        self._close_reports()
        self.doc.set_design(name)

    def filter_hairpin(self) -> None:
        """Design Wizard > Hairpin bandpass: inserts the parametrized filter as a new design."""
        from . import busy
        from .filter_tool import HairpinFilterDialog
        with busy.blocking():           # the dialog synthesizes and draws its first filter (about a second)
            dlg = HairpinFilterDialog(self, self.doc.project)
        self._insert_generated(dlg, "hairpin filter")
        # Create and Optimize: the new design is the current one; its optimization goes into the solve queue
        if dlg.result() == QDialog.Accepted and dlg.design is not None and dlg.run_optimization:
            self.analyze_optimization(dlg.run_optimization)

    def filter_diplexer(self) -> None:
        """Design Wizard > Hairpin diplexer / triplexer: two or three hairpin filters on a junction as a new design."""
        from . import busy
        from .filter_tool import DiplexerDialog
        with busy.blocking():
            dlg = DiplexerDialog(self, self.doc.project)
        self._insert_generated(dlg, "hairpin diplexer")

    def design_wizard(self) -> None:
        """Tools > Design Wizard: a structure of the catalogue as a circuit, its 3D design and a multi-fidelity
        optimization (or the structure's own designer)."""
        from . import busy
        with busy.blocking():           # loads the catalogue and the plotting library
            from .design_wizard import DesignWizard
            dlg = DesignWizard(self, self.doc.project, self.settings)
        if dlg.exec() != QDialog.Accepted:
            return
        if dlg.designer:
            getattr(self, dlg.designer)()
            return
        r = dlg.result
        if r is None:
            return
        dlg.apply_solver(r, {x.name for x in self.doc.project.designs})
        self.doc.checkpoint()
        known = {m.name for m in self.doc.project.materials}
        self.doc.project.materials.extend(m for m in r.materials if m.name not in known)
        self.doc.project.designs.extend(r.designs)
        self.doc.commit("all", geometry=False)
        self._close_reports()
        self.doc.set_design(r.main)
        names = ", ".join(d.name for d in r.designs)
        self.msgs.add("info", f"Design Wizard: created {names}"
                      + (f" with the optimization {r.optimization}" if r.optimization else ""))
        for w in r.warnings:
            self.msgs.add("warning", f"{r.main}: {w}")
        if dlg.run:
            self.analyze_optimization(dlg.run)

    def line_calculator(self) -> None:
        """Tools > Transmission Line Calculator: impedance, effective permittivity, losses and synthesis of the
        common lines and guides (SIW included). A calculator only; it stays open beside the window."""
        dlg = getattr(self, "_line_calc", None)
        if dlg is None:
            from .line_calculator import LineCalculatorDialog
            dlg = self._line_calc = LineCalculatorDialog(self)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def phased_array(self) -> None:
        """Tools > Phased Array Calculator: a large panel from the scan sweep of a unit cell (or an ideal element)."""
        from . import busy
        with busy.blocking():           # loads the plotting library and computes the first panel
            from .phased_array_dialog import PhasedArrayDialog
            dlg = PhasedArrayDialog(self, self.doc.project, str(self.doc.project.path or ""))
        dlg.exec()
        if dlg.new_designs:
            self.doc.checkpoint()
            self.doc.project.designs.extend(dlg.new_designs)
            self.doc.commit("all", geometry=False)
            self.doc.set_design(dlg.new_designs[-1].name)
            self.msgs.add("info", "Phased Array Calculator: created " + ", ".join(d.name for d in dlg.new_designs))

    def antenna_patch(self) -> None:
        """Design Wizard > Rectangular patch: inserts the parametrized patch as a new design."""
        from . import busy
        from .antenna_tool import PatchAntennaDialog
        with busy.blocking():
            dlg = PatchAntennaDialog(self, self.doc.project)
        self._insert_generated(dlg, "patch antenna")
        # Create and Optimize: the new design is the current one; its optimization goes into the solve queue
        if dlg.result() == QDialog.Accepted and dlg.design is not None and dlg.run_optimization:
            self.analyze_optimization(dlg.run_optimization)

    def _circuit_import_designs(self) -> None:
        """Data > 3D Design > From Project File: the 3D designs of another project file as blocks."""
        from . import file_folders
        paths, _ = QFileDialog.getOpenFileNames(self, "3D Designs from a Project File",
                                                file_folders.open_dir(self.settings), "Hertzon project (*.hzn)")
        if paths:
            self.circuit.import_project_files(paths, *[int(v) for v in self._schem_center()])

    def circuit_to_layout(self) -> None:
        """Circuit > Simulation > Create 3D Layout: the schematic as a new 3D design."""
        from ..model.circuit_layout import LayoutError, layout_design
        circ = self.des
        names = {x.name for x in self.doc.project.designs}
        base = f"{circ.name}_Layout"
        name, i = base, 1
        while name in names:
            i += 1
            name = f"{base}{i}"
        self.doc.checkpoint()
        try:
            d, warnings = layout_design(self.doc.project, circ, name)
        except Exception as e:  # noqa: BLE001 (LayoutError and expression errors in the part values)
            msg = str(e) if isinstance(e, LayoutError) else f"{type(e).__name__}: {e}"
            QMessageBox.warning(self, "Create 3D Layout", f"No layout could be made: {msg}")
            return
        self.doc.project.designs.append(d)
        self.doc.commit("all", geometry=False)
        self._close_reports()
        self.doc.set_design(d.name)
        self.view.fit_all()
        self.msgs.add("info", f"Created the 3D layout {d.name} of {circ.name} with Setup1 : Sweep")
        for w in warnings:
            self.msgs.add("warning", f"{d.name}: {w}")

    def circuit_from_3d(self) -> None:
        """3D > Simulation > Create Circuit: a circuit design recognized from the planar 3D design."""
        from ..model.circuit_from_3d import circuit_from_design
        d3 = self.des
        names = {x.name for x in self.doc.project.designs}
        base = f"{d3.name}_Circuit"
        name, i = base, 1
        while name in names:
            i += 1
            name = f"{base}{i}"
        self.doc.checkpoint()
        try:
            d, notes = circuit_from_design(self.doc.project, d3, name)
        except Exception as e:  # noqa: BLE001 (no substrate, geometry or expression errors)
            self.doc.undo()
            QMessageBox.warning(self, "Create Circuit", f"No circuit could be made: {type(e).__name__}: {e}")
            return
        self.doc.project.designs.append(d)
        self.doc.commit("all", geometry=False)
        self._close_reports()
        self.doc.set_design(d.name)
        self.msgs.add("info", f"Created the circuit {d.name} from {d3.name}. Compare it with the 3D results "
                              "before tuning in the circuit")
        for w in notes:
            self.msgs.add("warning", f"{d.name}: {w}")

    def _recognized_circuit(self, title: str):
        """The circuit made by Create Circuit that the command acts on: the shown one, or the newest of the shown
        3D design (None with a message if there is none)."""
        from ..model import circuit_sync as CS
        d = self.des
        if getattr(d, "kind", "3d") != "circuit":
            cs = CS.circuits_of(self.doc.project, d)
            if not cs:
                QMessageBox.information(self, title, f"{d.name} has no circuit made by Create Circuit yet.")
                return None
            return cs[-1]
        try:
            CS.source(self.doc.project, d)
        except CS.SyncError as e:
            QMessageBox.information(self, title, f"{e}. Create Circuit (Simulation tab of a 3D design) makes a "
                                                 "circuit that is linked to its 3D design.")
            return None
        return d

    def circuit_sync_3d(self) -> None:
        """Sync with 3D: the differences between a recognized circuit and its 3D design, in chosen directions."""
        from ..model import circuit_sync as CS
        from .circuit_sync_dialog import SyncDialog
        circ = self._recognized_circuit("Sync with 3D")
        if circ is None:
            return
        try:
            d3 = CS.source(self.doc.project, circ)
            diffs = CS.compare(self.doc.project, circ)
        except Exception as e:  # noqa: BLE001 (geometry and expression errors of either design)
            QMessageBox.warning(self, "Sync with 3D", f"Could not compare: {type(e).__name__}: {e}")
            return
        if not diffs:
            QMessageBox.information(self, "Sync with 3D", f"{circ.name} and {d3.name} are in step.")
            return
        dlg = SyncDialog(self, circ.name, d3.name, diffs)
        if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.choices():
            return
        self.doc.checkpoint()
        try:
            done = CS.apply(self.doc.project, circ, dlg.choices())
        except Exception as e:  # noqa: BLE001
            self.doc.undo()
            QMessageBox.warning(self, "Sync with 3D", f"Not applied: {type(e).__name__}: {e}")
            return
        self.doc.commit("all", geometry=self.des is d3)
        for t in done:
            self.msgs.add("info", f"Sync with 3D: {t}")

    def circuit_calibrate_3d(self) -> None:
        """Calibrate to 3D: correction factors of a recognized circuit fitted to its solved 3D design."""
        from PySide6.QtWidgets import QApplication

        from ..model import circuit_sync as CS
        circ = self._recognized_circuit("Calibrate to 3D")
        if circ is None:
            return
        if not self.doc.project.path:
            QMessageBox.information(self, "Calibrate to 3D", "Save the project first: the calibration reads the "
                                                             "saved solution of the 3D design.")
            return
        sets = {"Lengths and widths (Cal_L, Cal_W), recommended": ("Cal_L", "Cal_W"),
                "Lengths, widths and permittivity (Cal_L, Cal_W, Cal_Er)": ("Cal_L", "Cal_W", "Cal_Er"),
                "Lengths only (Cal_L)": ("Cal_L",)}
        item, ok = QInputDialog.getItem(self, "Calibrate to 3D", "Correction factors to fit:", list(sets), 0, False)
        if not ok:
            return
        self.doc.checkpoint()
        from . import busy
        try:
            r = busy.run(lambda: CS.calibrate(self.doc.project, circ, sets[item]), "Calibrating to 3D ...",
                         self._status_text)
        except Exception as e:  # noqa: BLE001 (no solution, port mismatch, circuit errors)
            self.doc.undo()
            QMessageBox.warning(self, "Calibrate to 3D", str(e))
            return
        self.doc.commit("all", geometry=False)
        vals = ", ".join(f"{k} = {v:.4g}" for k, v in r.values.items())
        self.msgs.add("info", f"Calibrated {circ.name} to {CS.source(self.doc.project, circ).name} "
                              f"({r.solution}, {r.points} frequencies): RMS |S_circuit - S_3D| {r.rms_before:.3g} → "
                              f"{r.rms_after:.3g}; {vals}. Analyze the circuit to see it")
        for w in r.warnings:
            self.msgs.add("warning", f"{circ.name}: {w}")

    def _layouts(self) -> list[str]:
        """The 3D layouts made from the current schematic, the newest last."""
        from ..model.circuit_layout import LINK
        return [d.name for d in self.doc.project.designs if d.kind == "3d" and d.settings.get(LINK) == self.des.name]

    def circuit_to_existing_layout(self, layout_name: str | None) -> None:
        """Rebuild a 3D layout of this schematic in place (its setups and reports stay) and show it
        (None: the newest layout of the current schematic)."""
        from ..model.circuit_layout import LayoutError, update_layout
        if layout_name is None:
            names = self._layouts()
            if not names:
                QMessageBox.information(self, "Update 3D Layout", "This schematic has no 3D layout yet. Make "
                                        "one with Create 3D Layout.")
                return
            layout_name = names[-1]
        circ = self.des.name
        self.doc.checkpoint()
        try:
            warns = update_layout(self.doc.project, self.doc.project.design(layout_name))
        except Exception as e:  # noqa: BLE001 (LayoutError and expression errors in the part values)
            msg = str(e) if isinstance(e, LayoutError) else f"{type(e).__name__}: {e}"
            QMessageBox.warning(self, "Update 3D Layout", msg)
            self.doc.discard_last()
            return
        self.doc.commit("all", geometry=False)
        self._close_reports()
        self.doc.set_design(layout_name)
        self.view.fit_all()
        for w in warns:
            self.msgs.add("warning", f"{layout_name}: {w}")
        self.msgs.add("info", f"{layout_name} rebuilt from {circ}; its solutions are out of date")

    def layout_to_circuit(self, layout_name: str | None) -> None:
        """Copies the dimensions of a 3D layout back into the schematic it was made from (None: the newest
        layout of the current schematic)."""
        from ..model.circuit_layout import LayoutError, update_schematic
        if layout_name is None:
            names = self._layouts()
            if not names:
                QMessageBox.information(self, "Update from Layout", "This schematic has no 3D layout yet. Make "
                                        "one with Create 3D Layout.")
                return
            layout_name = names[-1]
        self.doc.checkpoint()
        try:
            circ, changes = update_schematic(self.doc.project, self.doc.project.design(layout_name))
        except LayoutError as e:
            QMessageBox.warning(self, "Update from Layout", str(e))
            return
        self.doc.commit("all", geometry=False)
        if changes:
            self.msgs.add("info", f"{circ.name} updated from {layout_name}: " + ", ".join(changes))
        else:
            self.msgs.add("info", f"{circ.name} has the dimensions of {layout_name} already")
            QMessageBox.information(self, "Update from Layout",
                                    f"{circ.name} has the dimensions of {layout_name} already. Change the "
                                    f"dimensions in {layout_name} first: its design variables (named after the "
                                    "parts, e.g. MS1_L) or the sizes of the traces.")

    def layout_board_circuit(self, layout_name: str | None) -> None:
        """A new circuit design of the solved layout with its devices on the pad ports (None: the newest layout
        of the current schematic)."""
        from ..model.circuit_layout import LayoutError, board_circuit
        if layout_name is None:
            names = self._layouts()
            if not names:
                QMessageBox.information(self, "Board Circuit", "This schematic has no 3D layout yet. Make one "
                                        "with Create 3D Layout.")
                return
            layout_name = names[-1]
        self.doc.checkpoint()
        try:
            d, warnings = board_circuit(self.doc.project, self.doc.project.design(layout_name))
        except LayoutError as e:
            QMessageBox.warning(self, "Board Circuit", str(e))
            self.doc.discard_last()
            return
        self.doc.project.designs.append(d)
        self.doc.commit("all", geometry=False)
        self._close_reports()
        self.doc.set_design(d.name)
        self.msgs.add("info", f"Created {d.name}: {layout_name} as a block with the devices on its pad ports; "
                              f"solve {layout_name} first")
        for w in warnings:
            self.msgs.add("warning", f"{d.name}: {w}")

    def _insert_generated(self, dlg, what: str) -> None:
        if dlg.exec() != QDialog.Accepted or dlg.design is None:
            return
        d = dlg.design
        extra = dlg.extra_designs() if hasattr(dlg, "extra_designs") else []     # named after d as it is now
        names = {x.name for x in self.doc.project.designs}
        base, i = d.name, 1
        while d.name in names:
            i += 1
            d.name = f"{base}_{i}"
        names.add(d.name)
        for x in extra:                 # e.g. the circuit model of a filter: unique names, the optimizations follow
            old, k = x.name, 1
            x.name = old.replace(base, d.name, 1) if old.startswith(base) else old
            stem = x.name
            while x.name in names:
                k += 1
                x.name = f"{stem}_{k}"
            names.add(x.name)
            for o in d.optimizations:
                for key in ("CoarseModel", "PlanarStage"):
                    if o.props.get(key) == old:
                        o.props[key] = x.name
        self.doc.checkpoint()
        self.doc.project.designs.extend(extra)
        self.doc.project.designs.append(d)
        self.doc.commit("all", geometry=False)
        self._close_reports()
        self.doc.set_design(d.name)
        self.view.fit_all()
        opt = f" and the optimizations {', '.join(o.name for o in d.optimizations)}" if d.optimizations else ""
        more = f"; its circuit model {', '.join(x.name for x in extra)}" if extra else ""
        self.msgs.add("info", f"Created the {what} design {d.name} with Setup1 : Sweep{opt}{more}")

    def copy_design(self) -> None:
        self.doc.checkpoint()
        d = design_from_dict(json.loads(json.dumps(self.doc.project.to_dict()["designs"][
            [x.name for x in self.doc.project.designs].index(self.doc.design_name)])))
        names = {x.name for x in self.doc.project.designs}
        base = d.name + "_copy"
        n = base
        i = 1
        while n in names:
            i += 1
            n = f"{base}{i}"
        d.name = n
        self.doc.project.designs.append(d)
        self.doc.commit("all", geometry=False)

    def rename_design(self, name: str | None = None) -> None:
        name = name or self.doc.design_name
        des = next((d for d in self.doc.project.designs if d.name == name), None)
        if des is None:
            return
        new, ok = QInputDialog.getText(self, "Rename Design", "Name:", text=name)
        new = new.strip()
        if ok and new and new not in {d.name for d in self.doc.project.designs}:
            self.doc.checkpoint()
            des.name = new
            if name == self.doc.design_name:
                self.doc.design_name = new
            self.doc.commit("all", geometry=False)

    def rename_project(self) -> None:
        new, ok = QInputDialog.getText(self, "Rename Project", "Name:", text=self.doc.project.name)
        if ok and new.strip():
            self.doc.project.name = new.strip()
            self.doc.commit("all", geometry=False)

    def delete_design(self, name: str | None = None) -> None:
        """Delete the design `name` (default: the open one) without jumping to another place.

        Deleting another design keeps the open design and the view as they are. Deleting the open design
        shows its neighbour in the Project Manager (the next one, or the previous one if it was the last) and
        keeps the camera, instead of jumping to the first design."""
        name = name or self.doc.design_name
        names = [d.name for d in self.doc.project.designs]
        if name not in names:
            return
        if len(names) < 2:
            QMessageBox.information(self, "Delete Design", "A project needs at least one design.")
            return
        if QMessageBox.question(self, "Delete Design", f"Delete design '{name}'?") != QMessageBox.Yes:
            return
        self.doc.checkpoint()
        i = names.index(name)
        self.doc.project.designs = [d for d in self.doc.project.designs if d.name != name]
        self.doc.design_caches.pop(name, None)
        if name == self.doc.design_name:
            self._open_design(names[i + 1] if i + 1 < len(names) else names[i - 1], fit=False)
            self.doc.design_caches.pop(name, None)
        self.doc.commit("all", geometry=False)

    def edit_variables(self, project_level: bool) -> None:
        dlg = VariablesDialog(self.doc, self, project_level)

        def apply(vars_: dict, renames=()) -> None:
            cur = self.doc.project.variables if project_level else self.des.variables
            if cur == vars_ and not renames:
                return
            self.doc.checkpoint()
            from ..model.varrename import rename_expressions
            n = 0
            for old, new in renames:      # renamed variables: every expression that uses them follows (#727)
                n += rename_expressions(self.doc.project, self.des, old, new, project_level)
            if renames:
                self.msgs.add("info", "Renamed " + ", ".join(f"{o} to {w}" for o, w in renames)
                              + (f" in {n} expression{'s' if n != 1 else ''}" if n else ""))
            if project_level:
                self.doc.project.variables = dict(vars_)
            else:
                self.des.variables = dict(vars_)
            self.doc.commit("variables")
        dlg.on_apply = apply
        if dlg.exec() == QDialog.Accepted:
            dlg.apply()

    # ==========================================================================================
    # context menus
    # ==========================================================================================
    @staticmethod
    def _grey(m, item, reason: str):
        """Grey out a menu entry the design cannot use and say why in its tooltip (item: an action or a submenu);
        nothing with an empty reason."""
        if reason:
            a = item.menuAction() if isinstance(item, QMenu) else item
            a.setEnabled(False)
            a.setToolTip(reason)
            m.setToolTipsVisible(True)
        return item

    def _assign_action(self, m, family: str, kind: str) -> None:
        """One kind in an Assign menu, greyed out where the solver of the design does not know it."""
        a = m.addAction(kind, lambda _=False, k=kind, f=family: self.assign(f, k))
        self._grey(m, a, schema.planar_reason(self.des, family, kind))

    def _unless_planar(self, reason: str) -> str:
        return reason if schema.is_planar(self.des) else ""

    def _plot_fields_menu(self, m: QMenu) -> QMenu:
        """Plot Fields: the built-in quantities and the field equations of the Fields Calculator."""
        pf = m.addMenu("Plot Fields")
        self._fill_plot_fields(pf)
        return pf

    def _fill_plot_fields(self, pf: QMenu) -> None:
        pf.clear()
        for q in F.quantities(self.des):
            self._grey(pf, pf.addAction(q, lambda _=False, q=q: self.plot_fields(q)), F.quantity_reason(self.des, q))
        eq = pf.addMenu("Equations")
        from .calc_bridge import expression_kinds
        try:
            fields = [n for n, k in expression_kinds(self.doc).items() if k == "field"]
        except Exception:  # noqa: BLE001
            fields = []
        for n in fields:
            eq.addAction(n, lambda _=False, n=n: self.plot_fields(n))
        if fields:
            eq.addSeparator()
        eq.addAction("New Equation...", lambda: self.fields_calculator(for_plot=True))
        self._grey(pf, eq, self._unless_planar(NO_PLANAR_CALC))

    def _view_context(self, pos) -> None:
        m = QMenu(self)
        sel = self.doc.selection
        mode = self.doc.selection_mode
        if sel:
            if mode == "object":
                m.addAction(self.a_material)
                m.setToolTipsVisible(True)
            b = m.addMenu("Assign Boundary")
            for k in schema.boundary_table(self.des):
                self._assign_action(b, "boundary", k)
            e = m.addMenu("Assign Excitation")
            for k in schema.excitation_table(self.des):
                self._assign_action(e, "excitation", k)
            me = m.addMenu("Assign Mesh Operation")
            for k in schema.MESH_OPS:
                self._assign_action(me, "mesh", k)
            self._plot_fields_menu(m)
            if mode == "object":
                self._grey(m, m.addAction("Plot Mesh", self.plot_mesh), self._unless_planar(NO_PLANAR_MESH))
                m.addSeparator()
                ed = m.addMenu("Edit")
                ed.addAction(self.a_copy)
                ed.addAction(self.a_delete)
                self._arrange_menu(ed.addMenu("Arrange"), self._dup_menu(ed))
                bo = m.addMenu("Boolean")
                for a in (self.a_unite, self.a_subtract, self.a_intersect):
                    bo.addAction(a)
                self._group_actions(m)
                m.addAction("Hide Selection", lambda: self.set_visible(False))
                m.addAction("Properties...", self.edit_selected_properties)
            elif mode == "edge":
                m.addAction("Create Object From Edge", self.object_from_edges)
                m.addAction("Fillet...", self.fillet)
                m.addAction("Chamfer...", self.chamfer)
            elif mode == "vertex":
                m.addAction("Fillet...", self.fillet)
                m.addAction("Chamfer...", self.chamfer)
            elif mode == "face":
                m.addAction("Uncover Faces", lambda: self.face_op("UncoverFaces"))
                m.addAction("Detach Faces", self.detach_faces)
                m.addAction("Create Object From Face", self.object_from_faces)
                m.addAction("Connect", self.connect_faces)
                m.addAction("Sweep Faces Along Normal...", lambda: self.face_op("SweepFacesAlongNormal"))
            m.addSeparator()
        m.addAction(self.a_paste)
        sm = m.addMenu("Selection Mode")
        for a in self.a_mode.values():
            sm.addAction(a)
        v = m.addMenu("View")
        v.addAction(self.a_fit)
        v.addAction("Show All", self.show_all)
        for w in ("iso", "top", "front", "right"):
            v.addAction(w.capitalize(), lambda _=False, w=w: self.view.view(w))
        self.radiation_menu(m)
        if not sel:
            self._plot_fields_menu(m)         # on a cut plane: fields need no selected object
        m.addAction("Clear Field Overlays", self.clear_overlays)
        m.addAction("Export 3D View...", self.export_3d_view)
        m.exec(self.view.mapToGlobal(pos))

    def _model_tree_context(self, data, pos) -> None:
        m = QMenu(self)
        if data and data[0] == "object":
            name = data[1]
            if name not in self.doc.selected_objects():
                self.set_mode("object")
                self.doc.select([Pick(name)])
            m.addAction("Properties...", lambda: self.edit_object_dialog(name))
            m.addAction(self.a_material)
            m.setToolTipsVisible(True)
            m.addAction("Hide" if self.des.obj(name).visible else "Show",
                        lambda: self.set_visible(not self.des.obj(name).visible))
            m.addAction("Copy", self.copy_objects)
            m.addAction("Delete", self.delete_selection)
            self._group_actions(m)
            b = m.addMenu("Assign Boundary")
            for k in schema.boundary_table(self.des):
                self._assign_action(b, "boundary", k)
            e = m.addMenu("Assign Excitation")
            for k in schema.excitation_table(self.des):
                self._assign_action(e, "excitation", k)
        elif data and data[0] == "objgroup":
            name = data[1]
            names = G.members(self.des, name)
            if set(names) != set(self.doc.selected_objects()):
                self.set_mode("object")
                self.doc.select([Pick(n) for n in names])
            m.addAction("Ungroup", lambda: self.ungroup_selection([name]))
            m.addAction("Rename...", lambda: self.rename_group(name))
            m.addAction(self.a_material)
            m.setToolTipsVisible(True)
            m.addAction("Hide", lambda: self.set_visible(False))
            m.addAction("Show", lambda: self.set_visible(True))
            m.addAction("Copy", self.copy_objects)
            m.addAction("Delete", self.delete_selection)
        elif data and data[0] == "command":
            obj, idx = data[1], data[2]
            c = self.des.obj(obj).history[idx]
            m.addAction("Properties...", lambda: self.edit_command(obj, idx))
            if idx > 0:
                m.addAction("Unsuppress" if c.suppressed else "Suppress", lambda: self._suppress(obj, idx))
                m.addAction("Delete Command", lambda: self._delete_command(obj, idx))
        elif data and data[0] == "cs":
            n = data[1]
            m.addAction("Set Working CS", lambda: self.set_working_cs(n))
            if n != "Global":
                m.addAction("Properties...", lambda: self.edit_cs(n))
                m.addAction("Delete", lambda: self.delete_cs(n))
        elif data and data[0] == "group" and data[1] == "Coordinate Systems":
            m.addAction("Create Relative CS...", lambda: self.create_relative_cs())
            m.addAction("Create Face CS", self.create_face_cs)
            m.addAction("Create Object CS", self.create_object_cs)
        elif data and data[0] == "material":
            m.addAction("Select Objects", lambda: self.doc.select(
                [Pick(o.name) for o in self.des.live_objects() if o.material == data[1]]))
        else:
            m.addAction("Show All", self.show_all)
        m.exec(pos)

    def _group_actions(self, m) -> None:
        """Group / Ungroup entries of a context menu, as far as they apply to the selection."""
        objs = self.doc.selected_objects()
        if len(G.expand(self.des, objs)) > 1 and len({self.des.obj(n).group or n for n in objs}) > 1:
            m.addAction(self.a_group)
        if any(self.des.obj(n).group for n in objs if self.des.has_obj(n)):
            m.addAction(self.a_ungroup)

    def _suppress(self, obj: str, idx: int) -> None:
        self.doc.checkpoint()
        c = self.des.obj(obj).history[idx]
        c.suppressed = not c.suppressed
        self.doc.commit("model")

    def _delete_command(self, obj: str, idx: int) -> None:
        self.doc.checkpoint()
        o = self.des.obj(obj)
        c = o.history.pop(idx)
        copies = []
        if c.kind in ("Unite", "Subtract", "Intersect"):
            import re
            clone = c.props.get("KeepOriginals", "False") == "True"
            for t in [x.strip() for x in c.props.get("Tools", "").split(",") if x.strip()]:
                if not self.des.has_obj(t):
                    continue
                to = self.des.obj(t)
                # a <tool>_tool copy made by "Clone tool objects" (or for all but the last blank) is a helper of this
                # command: released, it stayed as a second copy overlapping the tool (#621). The tool itself is released.
                m = re.fullmatch(r"(.+)_tool\d*", t)
                if to.consumed_by == obj and (clone or (m and self.des.has_obj(m.group(1)))):
                    copies.append(t)
                else:
                    to.consumed_by = None
        if copies:
            self.des.objects = [x for x in self.des.objects if x.name not in copies]
            self._drop_refs(copies)
            self.msgs.add("info", f"Deleted the tool copies {', '.join(copies)} with the {c.kind} of {obj}")
        self.doc.commit("model")

    def edit_selected_properties(self) -> None:
        objs = self.doc.selected_objects()
        if objs:
            self.edit_object_dialog(objs[0])

    # ==========================================================================================
    def clean_up_solutions(self, preselect: list[str] | None = None) -> None:
        """Results > Clean Up Solutions: delete solution data of chosen setups, either
        everything (meshes, S-parameters, fields) or only the field data."""
        from PySide6.QtWidgets import QCheckBox, QGroupBox, QRadioButton, QDialogButtonBox
        if not self.des.setups:
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Clean Up Solutions")
        lay = QVBoxLayout(dlg)
        box = QGroupBox("Setups")
        v = QVBoxLayout(box)
        checks = {}
        for st in self.des.setups:
            d = self.solution_dir(st.name)
            size = sum(f.stat().st_size for f in d.rglob("*") if f.is_file()) if d.exists() else 0
            c = QCheckBox(f"{st.name}    ({size / 2**20:.1f} MB)" if size else f"{st.name}    (no solution)")
            c.setChecked(bool(size) and (preselect is None or st.name in preselect))
            c.setEnabled(bool(size))
            v.addWidget(c)
            checks[st.name] = c
        lay.addWidget(box)
        opt = QGroupBox("Delete")
        ov = QVBoxLayout(opt)
        r_all = QRadioButton("All solutions (meshes, convergence, S-parameters, fields)")
        r_fld = QRadioButton("Fields only (keep meshes and matrix data)")
        r_all.setChecked(True)
        ov.addWidget(r_all)
        ov.addWidget(r_fld)
        lay.addWidget(opt)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        if dlg.exec() != QDialog.Accepted:
            return
        chosen = [n for n, c in checks.items() if c.isChecked()]
        if not chosen:
            return
        busy = self.solver.job.setup if self.solver.job is not None else None
        from . import fields as F
        import shutil
        F._cache.clear()
        self.clear_overlays(hide=False)
        for n in chosen:
            if n == busy and self.solver.busy:
                self.msgs.add("warning", f"{n} is being solved; its solution was not deleted")
                continue
            d = self.solution_dir(n)
            if r_all.isChecked():
                shutil.rmtree(d, ignore_errors=True)
                self.msgs.add("info", f"Deleted all solutions of {n}")
            else:
                for f in list(d.glob("fields_*.npz")) + list(d.glob("solution_*.npz")) + list(d.glob("farfield*")):
                    try:
                        f.unlink()
                    except OSError:
                        pass
                self.msgs.add("info", f"Deleted field solutions of {n}")
        self.doc.changed.emit("results")

    def solution_dir(self, setup: str) -> Path:
        return results_dir(self.doc.project.path, self.doc.design_name, setup)

    def about(self) -> None:
        QMessageBox.about(self, "About Hertzon",
                          f"<b>Hertzon {__version__}</b><br>Electromagnetic AI Design Suite: multi-fidelity with circuits, Hertzon's own planar MoM solver and 3D full-wave FEM with adaptive meshing, PCBs, optimization and AI agents via MCP."
                          "<br>By Dominik Mair. FEM solver core: <a href='https://github.com/FennisRobert/EMerge'>EMerge</a> "
                          "by Robert Fennis (GPL v2+).<br>Geometry: gmsh/OpenCASCADE, display: VTK/PyVista.<br><br>"
                          "Licensed under the GNU GPL v2 or later. Provided without any warranty: check simulation "
                          "results yourself before relying on them.")

    def show_help(self) -> None:
        from .helpwin import HelpDialog, context_title
        dlg = getattr(self, "_help_dlg", None)
        if dlg is None:
            dlg = self._help_dlg = HelpDialog(self)
        dlg.show()
        dlg.raise_()
        dlg.goto(context_title(self))

    def show_feature_matrix(self) -> None:
        p = Path(__file__).resolve().parents[2] / "docs" / "FEATURE_MATRIX.md"
        txt = p.read_text(encoding="utf-8") if p.exists() else "docs/FEATURE_MATRIX.md not found"
        dlg = QDialog(self)
        dlg.setWindowTitle("Feature Overview")
        lay = QVBoxLayout(dlg)
        from PySide6.QtWidgets import QTextBrowser
        tb = QTextBrowser()
        tb.setMarkdown(txt)
        lay.addWidget(tb)
        dlg.resize(900, 700)
        dlg.exec()


def _mode_label(mode: str) -> str:
    from ..model.connectors import MODE_LABELS
    return MODE_LABELS[mode]


def _attach_unit(text: str, unit: str) -> str:
    """Give every bare number in a coordinate expression an explicit unit."""
    import re
    if not text.strip():
        return text
    parts = []
    for item in text.split(";"):
        comps = []
        for c in item.split(","):
            c = c.strip()
            comps.append(f"({c})*1{unit}" if c and not re.search(r"[A-Za-z_]", c) else c)
        parts.append(",".join(comps))
    return ";".join(parts)
