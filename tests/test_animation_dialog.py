"""Animation: frequencies are listed by frequency; no variables."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # an xcb QApplication breaks the focus of later tests
from PySide6.QtWidgets import QApplication


def test_animation_frequencies_are_listed_by_frequency_and_keep_their_field_index():
    """The solver stores frequencies in the order it solved them (fast / parallel sweeps: not ascending); the lists of
    the field plot and animation dialogs show them by frequency, each entry keeps the index of its stored field."""
    from types import SimpleNamespace as NS
    QApplication.instance() or QApplication([])
    from hertzon.gui.animation import AnimationSetupDialog
    fp = NS(name="p", props={"phase": 0, "freq": 0})
    dlg = AnimationSetupDialog(None, fp, [3e9, 1e9, 2e9, 5e9, 4e9], [1])
    assert [dlg.f0.itemText(i) for i in range(5)] == ["1 GHz", "2 GHz", "3 GHz", "4 GHz", "5 GHz"]
    dlg.var.setCurrentText("Frequency")
    dlg.f0.setCurrentIndex(1)
    dlg.f1.setCurrentIndex(3)
    frames = dlg.frames(fp)
    assert [(lbl, o["freq"]) for lbl, o in frames] == [("Freq = 2 GHz", 2), ("Freq = 3 GHz", 0), ("Freq = 4 GHz", 4)]


def test_animation_dialog_survives_an_empty_variable_list():
    """A complex magnitude does not change with phase: the caller removes "Phase"; with one frequency and one port nothing
    is left and the combo box reports an empty text, which raised ValueError in the stack switch."""
    from types import SimpleNamespace as NS
    QApplication.instance() or QApplication([])
    from hertzon.gui.animation import AnimationSetupDialog
    dlg = AnimationSetupDialog(None, NS(name="p", props={"phase": 0, "freq": 0}), [1e9], [1])
    while dlg.var.count():
        dlg.var.removeItem(0)                  # used to raise ValueError: tuple.index(x): x not in tuple
    assert dlg.var.count() == 0
