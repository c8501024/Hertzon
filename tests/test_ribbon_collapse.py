"""The ribbon collapses its groups into popup buttons (option)."""
from PySide6.QtWidgets import QApplication


def test_ribbon_groups_collapse_into_popup_buttons_when_the_window_is_narrow(monkeypatch):
    """Office style: too wide for the window, the groups that give back the most room collapse into one button each (a
    popup holds their buttons) instead of the page getting a scroll bar; they expand again when there is room."""
    app = QApplication.instance() or QApplication([])
    from hertzon.gui import view_options
    from hertzon.gui.ribbon import Ribbon
    monkeypatch.setattr(view_options, "enabled", lambda key, default=None: True)     # the option is on
    r = Ribbon()
    pg = r.page("Draw")
    for gi in range(6):
        g = pg.group(f"Group{gi}")
        for bi in range(6):
            g.small(f"Button number {bi}", None, lambda: None)
    r.resize(2000, 118)
    r.show()
    app.processEvents()
    r.refit()
    assert not any(g.collapsed for g in pg.groups)
    r.resize(700, 118)
    app.processEvents()
    r.refit()
    assert any(g.collapsed for g in pg.groups)
    g = next(g for g in pg.groups if g.collapsed)
    assert g.collapse_btn.isVisible() and not g.body.isVisible()
    r.resize(2000, 118)
    app.processEvents()
    r.refit()
    assert not any(g.collapsed for g in pg.groups)


def test_ribbon_groups_do_not_collapse_unless_the_option_is_on(monkeypatch):
    app = QApplication.instance() or QApplication([])
    from hertzon.gui import view_options
    from hertzon.gui.ribbon import Ribbon
    monkeypatch.setattr(view_options, "enabled", lambda key, default=None: False)
    r = Ribbon()
    pg = r.page("Draw")
    for gi in range(6):
        g = pg.group(f"Group{gi}")
        for bi in range(6):
            g.small(f"Button number {bi}", None, lambda: None)
    r.resize(700, 118)
    r.show()
    app.processEvents()
    r.refit()
    assert not any(g.collapsed for g in pg.groups)
