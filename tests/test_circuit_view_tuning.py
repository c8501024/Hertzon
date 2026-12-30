"""Circuit view (#728): the schematic pans with a middle drag or Space + drag, and circuits are tuned live with
sliders for variables and part values (every move solves the circuit again)."""
import os

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # an xcb QApplication breaks the focus of later tests
from PySide6.QtWidgets import QApplication

from hertzon.model.circuit import Component as C
from hertzon.model.design import Design, Project, circuit_setup


def _transformer(tmp_path):
    """A quarter-wave line between a 50 ohm and a 100 ohm port: matched at 2 GHz for Z0 = sqrt(50 * 100)."""
    p = Project()
    d = Design(name="Match", kind="circuit")
    d.variables = {"zt": "50ohm"}
    d.components = [C("Port1", "PORT", 20, 40, 0, {"Z0": "50ohm"}),
                    C("TL1", "TLIN", 60, 0, 0, {"Z0": "zt", "E": "90deg", "F": "2GHz"}),
                    C("Port2", "PORT", 100, 40, 0, {"Z0": "100ohm"})]
    st = circuit_setup()
    st.sweeps[0].props.update(Start="1.9GHz", Stop="2.1GHz", Count="5")
    d.setups.append(st)
    p.designs.append(d)
    path = tmp_path / "match.hzn"
    p.save(path)
    return path


def test_tunable_parameters_and_the_tuned_response(tmp_path):
    from hertzon.gui.circuit_tuning import CircuitTuning, tunable_parameters
    p = Project.load(_transformer(tmp_path))
    d = next(x for x in p.designs if x.name == "Match")
    keys = [k for k, _, _ in tunable_parameters(d)]
    assert "var:zt" in keys and "part:TL1:E" in keys and "part:Port2:Z0" in keys
    assert "part:TL1:Z0" not in keys                             # an expression, tuned through its variable
    m = CircuitTuning(p, d, "Setup1", "Sweep", ["var:zt", "part:TL1:E"])
    assert m.variables == ["zt", "TL1.E"] and m.units == ["ohm", "deg"]
    S0, _ = m.sparams([0.0, 0.0])
    S1, _ = m.sparams([np.sqrt(5000) - 50, 0.0])
    k = int(np.argmin(np.abs(m.freq - 2e9)))
    assert abs(S1[k, 0, 0]) < 1e-3 < abs(S0[k, 0, 0])
    assert d.variables["zt"] == "50ohm"                          # the design itself is untouched
    Sx, _ = m.sweep_variable(k, 0, np.array([0.0, np.sqrt(5000) - 50]), [0.0, 0.0])
    assert Sx.shape[0] == 2 and abs(Sx[1, 0, 0]) < 1e-3


def test_the_tuning_panel_drives_the_reports_and_applies(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    from PySide6.QtCore import Qt
    from hertzon.gui.main_window import MainWindow
    from hertzon.gui.tuning import tuning_state
    from hertzon.solver.results import ResultStore, results_dir
    path = _transformer(tmp_path)
    w = MainWindow()
    monkeypatch.setattr(w, "maybe_save", lambda *a, **k: True)
    try:
        w.file_open(str(path))
        w._open_design("Match")
        w.show()
        app.processEvents()
        w.derivative_tuning()                                     # a circuit opens the circuit tuning
        panel = w._circuit_tuning_dock.widget()
        assert panel.solution() == "Setup1 : Sweep"
        it = next(panel.params.item(i) for i in range(panel.params.count())
                  if panel.params.item(i).data(Qt.UserRole) == "var:zt")
        it.setCheckState(Qt.Checked)
        app.processEvents()
        assert panel.model is not None and len(panel.rows) == 1
        ts = tuning_state(w.doc)
        panel.rows[0]["spin"].setValue(np.sqrt(5000))
        panel._publish()
        assert ts.active("Setup1 : Sweep") and "zt = 70.7107ohm" in ts.label()
        base = ResultStore(results_dir(str(path), "Match", "Setup1")).sparams("Sweep")
        tuned = ts.data(base)
        k = int(np.argmin(np.abs(tuned["freq"] - 2e9)))
        assert abs(tuned["S"][k, 0, 0]) < 1e-3 < abs(base["S"][k, 0, 0])
        # an open report draws the tuned curve over the solved one, and plots against the tuned variable
        from hertzon.gui.reports import ReportWindow
        from hertzon.model.design import Report
        rw = ReportWindow(w.doc, Report("S11", "Rectangular", "Setup1 : Sweep", ["mag(S(1,1))"]))
        rw.show()
        app.processEvents()
        lines = {ln.get_label(): ln for ln in rw.fig.axes[0].get_lines()}
        tl = lines["mag(S(1,1))  (tuned: zt = 70.7107ohm)"]
        assert np.min(tl.get_ydata()) < 1e-3 and lines["mag(S(1,1))"].get_linestyle() == "--"
        assert [rw.xvar.itemText(i) for i in range(rw.xvar.count())] == ["Frequency", "zt"]
        rw.xvar.setCurrentIndex(1)
        x = next(ln for ln in rw.fig.axes[0].get_lines() if ln.get_label() == "mag(S(1,1))").get_xdata()
        assert abs(x[0] - 25.0) < 1e-9 and abs(x[-1] - 75.0) < 1e-9
        rw.xvar.setCurrentIndex(0)
        rw.close()
        panel.apply()
        assert w.des.variables["zt"] == "70.7107ohm"
        data = ResultStore(results_dir(str(path), "Match", "Setup1")).sparams("Sweep")
        assert abs(data["S"][k, 0, 0]) < 1e-3                      # analyzed with the applied value
        assert not ts.active("Setup1 : Sweep")                     # the sliders start again at the new value
    finally:
        w.close()


def test_the_schematic_pans_with_the_middle_mouse_and_space_drag():
    app = QApplication.instance() or QApplication([])
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent, QKeyEvent
    from hertzon.gui.circuit_editor import SchematicView
    from hertzon.gui.main_window import MainWindow
    w = MainWindow()
    try:
        view: SchematicView = w.circuit.view
        view.resize(400, 300)
        view.show()
        app.processEvents()

        def drag(button, buttons):
            h0, v0 = view.horizontalScrollBar().value(), view.verticalScrollBar().value()
            vp = view.viewport()
            for typ, pos, b, bs in ((QEvent.MouseButtonPress, QPointF(200, 150), button, buttons),
                                    (QEvent.MouseMove, QPointF(150, 110), Qt.NoButton, buttons),
                                    (QEvent.MouseButtonRelease, QPointF(150, 110), button, Qt.NoButton)):
                ev = QMouseEvent(typ, pos, vp.mapToGlobal(pos.toPoint()), b, bs, Qt.NoModifier)
                QApplication.sendEvent(vp, ev)
            return view.horizontalScrollBar().value() - h0, view.verticalScrollBar().value() - v0
        assert drag(Qt.MiddleButton, Qt.MiddleButton) == (50, 40)   # the drawing moves with the mouse
        QApplication.sendEvent(view, QKeyEvent(QEvent.KeyPress, Qt.Key_Space, Qt.NoModifier))
        assert drag(Qt.LeftButton, Qt.LeftButton) == (50, 40)
        QApplication.sendEvent(view, QKeyEvent(QEvent.KeyRelease, Qt.Key_Space, Qt.NoModifier))
        assert not view._space
    finally:
        w.close()


def test_a_schematic_zoomed_far_out_draws_few_grid_dots():
    """Zoomed far out, every repaint made millions of grid dots: the window froze during an optimization."""
    app = QApplication.instance() or QApplication([])
    from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
    from PySide6.QtGui import QWheelEvent
    from hertzon.gui.main_window import MainWindow
    w = MainWindow()

    class Painter:
        dots = 0

        def __getattr__(self, name):
            return lambda *a: None

        def drawPoints(self, pts):  # noqa: N802 - Qt name
            self.dots = len(pts)

    try:
        view = w.circuit.view
        view.resize(1000, 600)
        app.processEvents()

        def wheel(dx, dy, n=1):
            for _ in range(n):
                view.wheelEvent(QWheelEvent(QPointF(200, 200), QPointF(200, 200), QPoint(), QPoint(dx, dy),
                                            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))

        def scale():
            return view.transform().m11()

        def dots():
            p, s = Painter(), scale()
            view.drawBackground(p, QRectF(-500 / s, -300 / s, 1000 / s, 600 / s))
            return p.dots
        s0 = scale()
        assert view.grid_step() == 20 and dots() > 100          # the usual zoom: the grid as before
        wheel(0, -120)
        assert abs(scale() - s0 / 1.15) < 1e-9                  # one notch of a mouse wheel
        wheel(0, 3, 40)
        assert abs(scale() - s0) < 1e-9                         # a trackpad: 40 small events are one notch
        wheel(-30, 0, 10)
        assert abs(scale() - s0) < 1e-9                         # a horizontal swipe does not zoom
        wheel(0, -120, 200)
        assert abs(scale() - 0.5) < 1e-9                        # an empty schematic
        w.circuit.scene.addRect(0, 0, 4000, 1000)
        wheel(0, -120, 200)
        fit = min(view.viewport().width() / 4000, view.viewport().height() / 1000)
        assert abs(scale() / (0.25 * fit) - 1) < 0.01           # a large one: down to a quarter of the window
        assert 100 < dots() < 10000
        view.scale(1e-4, 1e-4)                                  # below the limit (Fit All of a huge drawing)
        assert dots() < 10000
        s1 = scale()
        w.circuit.zoom(0.8)
        assert scale() == s1                                    # not further out ...
        w.circuit.zoom(1.25)
        assert scale() > s1                                     # ... but back in
        wheel(0, 120, 400)
        assert abs(scale() - view.MAX_SCALE) < 1e-6
    finally:
        w.close()


def _pinch(value, pos=(200, 150)):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QNativeGestureEvent, QPointingDevice
    p = QPointF(*pos)
    return QNativeGestureEvent(Qt.ZoomNativeGesture, QPointingDevice.primaryPointingDevice(), 2, p, p, p, value,
                               QPointF())


def test_a_trackpad_pinch_zooms_schematic_board_and_3d_view():
    QApplication.instance() or QApplication([])
    import types
    from PySide6.QtWidgets import QGraphicsScene
    from hertzon.gui.board_editor import BoardView
    from hertzon.gui.main_window import MainWindow
    from hertzon.gui.view_zoom import pinch_factor
    assert pinch_factor(_pinch(0.1)) == 1.1
    scene = QGraphicsScene()
    board = BoardView(types.SimpleNamespace(scene=scene))
    w = MainWindow()
    try:
        for view in (w.circuit.view, board):
            s = view.transform().m11()
            QApplication.sendEvent(view.viewport(), _pinch(0.1))
            assert abs(view.transform().m11() - 1.1 * s) < 1e-9
            QApplication.sendEvent(view.viewport(), _pinch(-0.1))
            assert view.transform().m11() < 1.1 * s
        seen = []
        w.view.zoom_at_cursor = lambda f, pos=None: seen.append((f, pos))
        QApplication.sendEvent(w.view.plotter.interactor, _pinch(0.2))
        assert len(seen) == 1 and seen[0][0] == 1.2 and len(seen[0][1]) == 2
    finally:
        w.close()


def test_a_pinch_in_the_3d_view_zooms_to_the_point_under_the_mouse():
    """Qt hands a gesture on from the window to the widget without converting its position: the zoom went to a point
    off by the place of the 3D view in the window."""
    app = QApplication.instance() or QApplication([])
    import numpy as np
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QNativeGestureEvent, QPointingDevice
    from hertzon.gui.main_window import MainWindow
    w = MainWindow()
    try:
        w.resize(1400, 900)
        w.show()
        app.processEvents()
        view = w.view.plotter.interactor
        assert view.mapTo(w, QPoint(0, 0)).x() > 50                 # the panels on the left
        seen = []
        w.view.zoom_at_cursor = lambda f, pos=None: seen.append(pos)
        local = QPointF(view.width() // 3, view.height() // 4)
        glob = QPointF(view.mapToGlobal(local))
        in_window = QPointF(w.mapFromGlobal(glob))
        # as it arrives there on a real screen; the offscreen platform does not hand gestures on from the window
        QApplication.sendEvent(view, QNativeGestureEvent(
            Qt.ZoomNativeGesture, QPointingDevice.primaryPointingDevice(), 2, in_window, in_window, glob, 0.1, QPointF()))
        assert len(seen) == 1 and np.allclose(seen[0], w.view._display_pos(local.x(), local.y()))
    finally:
        w.close()


def _swipe(dx, dy, phase=None, mod=None):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    p = QPointF(200, 150)
    return QWheelEvent(p, p, QPoint(dx, dy), QPoint(2 * dx, 2 * dy), Qt.NoButton, mod or Qt.NoModifier,
                       Qt.ScrollUpdate if phase is None else phase, False)


def test_a_trackpad_swipe_moves_the_drawing_and_a_mouse_wheel_zooms():
    import types
    import numpy as np
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QGraphicsScene
    from hertzon.gui.board_editor import BoardView
    from hertzon.gui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    scene = QGraphicsScene(-3000, -3000, 6000, 6000)
    board = BoardView(types.SimpleNamespace(scene=scene))
    w = MainWindow()
    try:
        for view in (w.circuit.view, board):
            view.resize(400, 300)
            view.show()
            app.processEvents()
            h, v, s = view.horizontalScrollBar(), view.verticalScrollBar(), view.transform().m11()
            h0, v0 = h.value(), v.value()
            QApplication.sendEvent(view.viewport(), _swipe(30, -20))
            QApplication.sendEvent(view.viewport(), _swipe(5, 0, Qt.ScrollMomentum))
            assert (h.value() - h0, v.value() - v0) == (-35, 20)      # the drawing follows the fingers
            assert view.transform().m11() == s
            QApplication.sendEvent(view.viewport(), _swipe(0, 60, mod=Qt.ControlModifier))
            assert view.transform().m11() > s                         # Cmd + swipe
            s = view.transform().m11()
            QApplication.sendEvent(view.viewport(), _swipe(0, 60, Qt.NoScrollPhase))
            assert abs(view.transform().m11() - 1.15 * s) < 1e-9      # a mouse wheel
        moves = []
        w.view._pan_by = lambda last, pos: moves.append((pos[0] - last[0], pos[1] - last[1]))
        w.view.zoom_at_cursor = lambda *a: moves.append("zoom")
        QApplication.sendEvent(w.view.plotter.interactor, _swipe(30, -20))
        r = w.view.plotter.interactor.devicePixelRatioF()
        assert np.allclose(moves, [(30 * r, 20 * r)])                 # VTK counts from the bottom
    finally:
        w.close()


def test_on_a_mac_a_swipe_without_fingers_on_the_trackpad_is_a_magic_mouse():
    """macOS sends the same wheel events for both; a Magic Mouse zooms as before 0.5.4."""
    QApplication.instance() or QApplication([])
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QEventPoint, QInputDevice, QPointingDevice, QTouchEvent
    from PySide6.QtWidgets import QWidget
    from hertzon.gui.view_zoom import Trackpad
    pad = QPointingDevice("pad", 77, QInputDevice.DeviceType.TouchPad, QPointingDevice.PointerType.Finger,
                          QInputDevice.Capability.Position, 5, 0)
    State = QEventPoint.State

    def touch(kind, *states):
        p = QPointF(10, 10)
        return QTouchEvent(kind, pad, Qt.NoModifier, [QEventPoint(i, s, p, p) for i, s in enumerate(states)])
    widget = QWidget()
    t = Trackpad(widget, mac=True)
    assert widget.testAttribute(Qt.WA_AcceptTouchEvents)
    for phase in (Qt.ScrollBegin, Qt.ScrollUpdate, Qt.ScrollMomentum, Qt.ScrollEnd):
        assert t.swipe(_swipe(0, 30, phase)) is None                    # Magic Mouse
    assert t.touch(touch(QEvent.TouchBegin, State.Pressed, State.Pressed))
    assert t.swipe(_swipe(0, 30, Qt.ScrollBegin)).y() == 30             # trackpad
    assert t.swipe(_swipe(0, 30, Qt.ScrollUpdate, Qt.ControlModifier)) is None
    assert t.touch(touch(QEvent.TouchEnd, State.Released, State.Released)) and t.fingers == 0
    assert t.swipe(_swipe(0, 30, Qt.ScrollMomentum)).y() == 30          # runs on after the fingers are lifted
    assert t.swipe(_swipe(0, 30, Qt.ScrollBegin)) is None               # Magic Mouse again
    assert not t.touch(_pinch(0.1))
    assert Trackpad(QWidget(), mac=False).swipe(_swipe(0, 30)).y() == 30
