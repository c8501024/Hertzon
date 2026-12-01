"""A field plot of a project without a solution (an imported AEDT project, not saved yet) is not an error."""
import types

import pytest

pytest.importorskip("hertzon.gui.main_window", exc_type=ImportError)   # Qt needs its system libraries


def test_a_plot_without_a_solution_is_skipped_quietly():
    from hertzon.gui.main_window import MainWindow
    msgs = []
    fp = types.SimpleNamespace(name="ComplexMag_E1", quantity="ComplexMag_E", solution="Setup1 : LastAdaptive")
    win = types.SimpleNamespace(
        des=types.SimpleNamespace(field_plots=[fp]), doc=types.SimpleNamespace(project=types.SimpleNamespace(path=None)),
        msgs=types.SimpleNamespace(add=lambda level, text: msgs.append((level, text))), _overlay_info={})
    assert MainWindow._draw_field_plot(win, "ComplexMag_E1", loud=True) is False
    assert [m[0] for m in msgs] == ["info"] and "no solution yet" in msgs[0][1]
