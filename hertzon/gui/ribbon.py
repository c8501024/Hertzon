"""Office style ribbon: tabs with titled groups of large and small icon buttons."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMenu, QScrollArea, QSizePolicy, QTabWidget,
                               QToolButton, QVBoxLayout, QWidget)

from .icons import icon

STYLE = """
QTabWidget#Ribbon::pane { border: none; border-top: 1px solid #e2e5ea; border-bottom: 1px solid #e2e5ea;
    background: #ffffff; top: -1px; }
QTabWidget#Ribbon > QTabBar { background: #ffffff; }
QTabWidget#Ribbon > QTabBar::tab { padding: 6px 14px; border: none; border-bottom: 2px solid transparent;
    margin-right: 2px; background: transparent; color: #6b7385; }
QTabWidget#Ribbon > QTabBar::tab:selected { color: #1f2633; font-weight: 600; border-bottom: 2px solid #c9952f; }
QTabWidget#Ribbon > QTabBar::tab:hover:!selected { color: #1f2633; }
QWidget#RibbonPage { background: #ffffff; }
QFrame#RibbonGroup { background: transparent; }
QLabel#RibbonGroupTitle { color: #6b7385; font-size: 11px; }
QFrame#RibbonSep { color: #e2e5ea; }
QFrame#RibbonPopup { background: #ffffff; border: 1px solid #c8cdd6; border-radius: 4px; }
QToolButton#RibbonCollapsed { border: 1px solid transparent; border-radius: 5px; padding: 2px 4px; background: transparent;
    color: #1f2633; }
QToolButton#RibbonCollapsed:hover { background: #fbf3e2; border-color: #ecd7a8; }
QToolButton#RibbonCollapsed::menu-indicator { image: none; }
QToolButton#RibbonLarge, QToolButton#RibbonSmall { border: 1px solid transparent; border-radius: 5px; padding: 1px 3px;
    background: transparent; color: #1f2633; }
QToolButton#RibbonLarge:hover, QToolButton#RibbonSmall:hover { background: #fbf3e2; border-color: #ecd7a8; }
QToolButton#RibbonLarge:pressed, QToolButton#RibbonSmall:pressed,
QToolButton#RibbonLarge:checked, QToolButton#RibbonSmall:checked { background: #f6e7c8; border-color: #c9952f; }
QToolButton#RibbonPrimary { border: 1px solid #b8862a; border-radius: 5px; padding: 1px 6px; background: #c9952f;
    color: #ffffff; font-weight: 600; }
QToolButton#RibbonPrimary:hover { background: #d6a43e; }
QToolButton#RibbonPrimary:pressed { background: #b8862a; }
QToolButton#RibbonLarge::menu-indicator, QToolButton#RibbonSmall::menu-indicator { subcontrol-position: bottom right; }
QScrollArea#RibbonScroll { border: none; background: #ffffff; }
QScrollArea#RibbonScroll QScrollBar:horizontal { height: 6px; background: #ffffff; }
QScrollArea#RibbonScroll QScrollBar::handle:horizontal { background: #c8cdd6; border-radius: 3px; min-width: 30px; }
QScrollArea#RibbonScroll QScrollBar::add-line, QScrollArea#RibbonScroll QScrollBar::sub-line { width: 0px; }
"""


class Group(QFrame):
    def __init__(self, title: str, owner):
        super().__init__()
        self.setObjectName("RibbonGroup")
        self.owner = owner
        self.title = title
        v = QVBoxLayout(self)
        v.setContentsMargins(4, 2, 4, 0)
        v.setSpacing(0)
        # the buttons and the title are one body: it is shown in the page, or (collapsed, when the window is too narrow
        # for the page) in a popup that opens from the group's one button, as in Office
        self.body = QWidget()
        bv = QVBoxLayout(self.body)
        bv.setContentsMargins(0, 0, 0, 0)
        bv.setSpacing(0)
        self.row = QHBoxLayout()
        self.row.setSpacing(2)
        self.row.setContentsMargins(0, 0, 0, 0)
        bv.addLayout(self.row, 1)
        lab = QLabel(title)
        lab.setObjectName("RibbonGroupTitle")
        lab.setAlignment(Qt.AlignCenter)
        bv.addWidget(lab)
        v.addWidget(self.body, 1)
        self.collapse_btn = QToolButton()
        self.collapse_btn.setObjectName("RibbonCollapsed")
        self.collapse_btn.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        self.collapse_btn.setIconSize(QSize(32, 32))
        self.collapse_btn.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        self.collapse_btn.clicked.connect(self._open_popup)
        self.collapse_btn.hide()
        v.addWidget(self.collapse_btn)
        self.collapsed = False
        self._popup = None
        self._col: QVBoxLayout | None = None
        self._n = 0

    # ---- collapsing (Page.fit decides)
    def full_width(self) -> int:
        return self.body.sizeHint().width() + 8

    def collapsed_width(self) -> int:
        self._style_button()
        return self.collapse_btn.sizeHint().width() + 8

    def _style_button(self) -> None:
        first = next((b for b in self.body.findChildren(QToolButton) if not b.icon().isNull()), None)
        self.collapse_btn.setIcon(first.icon() if first is not None else QIcon())
        self.collapse_btn.setText(self.title + " \u25be")

    def set_collapsed(self, on: bool) -> None:
        if on == self.collapsed:
            return
        self.collapsed = on
        if on:
            self._style_button()
            self.body.hide()
            self.collapse_btn.show()
        else:
            if self._popup is not None:
                self._popup.close()
            self.collapse_btn.hide()
            self.body.show()

    def _open_popup(self) -> None:
        if not self.collapsed:
            return
        pop = QFrame(self, Qt.Popup)
        pop.setObjectName("RibbonPopup")
        lay = QHBoxLayout(pop)
        lay.setContentsMargins(6, 4, 6, 2)
        self.body.setParent(pop)
        lay.addWidget(self.body)
        self.body.show()
        for b in self.body.findChildren(QToolButton):                 # a button that did its job closes the popup
            if b.menu() is None:
                b.clicked.connect(pop.close)
        pop.hideEvent = lambda ev, pop=pop: self._popup_closed(pop, ev)
        self._popup = pop
        pop.adjustSize()
        pop.move(self.collapse_btn.mapToGlobal(self.collapse_btn.rect().bottomLeft()))
        pop.show()

    def _popup_closed(self, pop, ev) -> None:
        if self._popup is pop:
            self._popup = None
            self.body.setParent(self)                                 # back into the group, hidden while collapsed
            self.layout().insertWidget(0, self.body)
            self.body.setVisible(not self.collapsed)
        QFrame.hideEvent(pop, ev)

    def _button(self, text, ic, slot, menu, large, tip, checkable=False) -> QToolButton:
        b = QToolButton()
        b.setObjectName("RibbonLarge" if large else "RibbonSmall")
        b.setAutoRaise(True)
        if isinstance(slot, QAction):
            b.setDefaultAction(slot)
            b.setText(text)
        elif slot is not None:
            b.clicked.connect(lambda _=False, s=slot: s())
        b.setText(text)
        if isinstance(ic, QIcon):
            b.setIcon(ic)
        elif ic:
            b.setIcon(icon(ic))
        if large and ic == "analyze":            # the one main action: gold button with a white icon
            b.setObjectName("RibbonPrimary")
            b.setIcon(icon(ic, (255, 255, 255)))
        if large:
            b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            b.setIconSize(QSize(32, 32))
            b.setMinimumWidth(48)
            b.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        elif getattr(self, "icon_only", False) and ic:
            # Draw ribbon: compact icon-only buttons, the name is in the tooltip
            b.setToolButtonStyle(Qt.ToolButtonIconOnly)
            b.setIconSize(QSize(20, 20))
            b.setAutoRaise(True)
            b.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        else:
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            b.setIconSize(QSize(16, 16))
            b.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        if menu is not None:
            m = QMenu(b)
            for item in menu:
                if item is None:
                    m.addSeparator()
                else:
                    lab, fn = item
                    m.addAction(lab, fn)
            b.setMenu(m)
            b.setPopupMode(QToolButton.InstantPopup if slot is None else QToolButton.MenuButtonPopup)
        b.setToolTip(tip or text)
        b.setCheckable(checkable)
        return b

    def large(self, text: str, ic: str, slot=None, menu=None, tip: str | None = None) -> QToolButton:
        self._col = None
        b = self._button(text, ic, slot, menu, True, tip)
        self.row.addWidget(b)
        return b

    def small(self, text: str, ic: str | None, slot=None, menu=None, tip: str | None = None,
              checkable: bool = False) -> QToolButton:
        b = self._button(text, ic, slot, menu, False, tip, checkable)
        self.widget(b)
        return b

    def widget(self, w: QWidget) -> QWidget:
        """Put a widget in the current 3-row column (a new column starts every three rows)."""
        if self._col is None or self._n == 3:
            self._col = QVBoxLayout()
            self._col.setSpacing(1)
            self._col.setContentsMargins(0, 0, 0, 0)
            self.row.addLayout(self._col)
            self.row.setAlignment(self._col, Qt.AlignTop)
            self._n = 0
        self._col.addWidget(w)
        self._n += 1
        return w

    def end_column(self) -> None:
        if self._col is not None:
            while self._n < 3:
                self._col.addStretch(1)
                self._n += 1
        self._col = None


class Page(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("RibbonPage")
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(2, 2, 2, 2)
        self.lay.setSpacing(2)
        self.lay.addStretch(1)
        # the height follows the ribbon (the buttons squeeze a little as before), only the width scrolls
        self.lay.setSizeConstraint(QHBoxLayout.SetNoConstraint)
        self.groups: list[Group] = []

    def minimumSizeHint(self) -> QSize:
        return QSize(self.lay.minimumSize().width(), 0)

    def group(self, title: str) -> Group:
        if self.lay.count() > 1:
            sep = QFrame()
            sep.setObjectName("RibbonSep")
            sep.setFrameShape(QFrame.VLine)
            self.lay.insertWidget(self.lay.count() - 1, sep)
        g = Group(title, self)
        self.lay.insertWidget(self.lay.count() - 1, g)
        self.groups.append(g)
        return g

    def fit(self, avail: int) -> None:
        """Office-style: when the groups do not fit the width, collapse them from the right, each into one button with
        a popup; they expand again as soon as there is room. The page scrolls only if even that is not enough."""
        if not self.groups:
            return
        from . import view_options
        if not view_options.enabled("view/collapse_ribbon_groups"):
            for g in self.groups:
                g.set_collapsed(False)
            return
        gap = 2 * (len(self.groups) * 2) + 3 * (len(self.groups) - 1) + 8      # spacing, separators, margins
        full = [g.full_width() for g in self.groups]
        small = [g.collapsed_width() for g in self.groups]
        states = [False] * len(self.groups)
        # the group that gives back the most room goes first (on a tie the right-most): a wide group of many buttons
        # before a small one that is hardly smaller as a button
        order = sorted(range(len(self.groups)), key=lambda i: (full[i] - small[i], i), reverse=True)
        for i in order:
            if gap + sum(small[k] if states[k] else full[k] for k in range(len(full))) <= avail:
                break
            if full[i] > small[i]:
                states[i] = True
        for g, on in zip(self.groups, states):
            g.set_collapsed(on)


class Ribbon(QTabWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Ribbon")
        self.setDocumentMode(False)
        self.setStyleSheet(STYLE)
        self.setFixedHeight(118)                # room for the thin scroll bar of a page on a narrow screen
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def refit(self) -> None:
        for i in range(self.count()):
            sc = self.widget(i)
            page = sc.widget() if isinstance(sc, QScrollArea) else None
            if page is not None:
                page.fit(self.width())

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self.refit()

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        self.refit()

    def page(self, title: str) -> Page:
        p = Page()
        # in a scroll area: on a narrow screen the page scrolls sideways instead of making the main window
        # wider than the screen (a maximized window was cut off on the right)
        sc = QScrollArea()
        sc.setObjectName("RibbonScroll")
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        sc.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        sc.setWidget(p)
        self.addTab(sc, title)
        QTimer.singleShot(0, self.refit)            # once its groups are in
        return p
