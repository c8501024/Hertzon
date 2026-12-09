"""Variable names complete as you type in value fields (#727).

A :class:`WordCompleter` on a QLineEdit offers the names that start with the word left of the cursor (not a unit
after a number such as the mm of 10mm) and puts the chosen one in place of that word; the rest of the text stays.
:class:`CompletingDelegate` gives the line editors of a table column such a completer."""
from __future__ import annotations

import re

from PySide6.QtCore import QObject, QStringListModel, Qt
from PySide6.QtWidgets import QCompleter, QLineEdit, QStyledItemDelegate

_WORD = re.compile(r"(?<![\w.$])[A-Za-z_]\w*$")


class WordCompleter(QObject):
    def __init__(self, edit: QLineEdit, words):
        super().__init__(edit)
        self.edit = edit
        self.model = QStringListModel(sorted(set(words), key=str.lower), self)
        self.completer = QCompleter(self.model, self)
        self.completer.setWidget(edit)
        self.completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.completer.setCompletionMode(QCompleter.PopupCompletion)
        self.completer.activated.connect(self.insert)
        edit.textEdited.connect(self._update)

    def prefix(self) -> str:
        m = _WORD.search(self.edit.text()[:self.edit.cursorPosition()])
        return m.group(0) if m else ""

    def _update(self, _text: str = "") -> None:
        p = self.prefix()
        popup = self.completer.popup()
        if not p:
            popup.hide()
            return
        self.completer.setCompletionPrefix(p)
        n = self.completer.completionCount()
        if n == 0 or (n == 1 and self.completer.currentCompletion() == p):
            popup.hide()
            return
        popup.setCurrentIndex(self.completer.completionModel().index(0, 0))
        r = self.edit.cursorRect()
        r.setWidth(max(160, popup.sizeHintForColumn(0) + popup.verticalScrollBar().sizeHint().width() + 12))
        self.completer.complete(r)

    def insert(self, word: str) -> None:
        t, c = self.edit.text(), self.edit.cursorPosition()
        p = self.prefix()
        self.edit.setText(t[:c - len(p)] + word + t[c:])
        self.edit.setCursorPosition(c - len(p) + len(word))


class CompletingDelegate(QStyledItemDelegate):
    """Line editors of the column complete the names words(index) returns (an empty list: no completer)."""

    def __init__(self, words, parent=None):
        super().__init__(parent)
        self.words = words

    def createEditor(self, parent, option, index):  # noqa: N802 - Qt override
        ed = super().createEditor(parent, option, index)
        if isinstance(ed, QLineEdit):
            names = self.words(index)
            if names:
                ed._hzn_words = WordCompleter(ed, names)
        return ed
