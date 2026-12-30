"""The text of a chat message. It always fits the width of the chat: long words, links, code and tables wrap instead
of making the chat wider (a QLabel is never narrower than its longest word), and every web address is a link."""
from __future__ import annotations

import re

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import (QColor, QDesktopServices, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextDocument,
                           QTextFormat, QTextFrameFormat, QTextLength, QTextOption, QTextTable)
from PySide6.QtWidgets import QFrame, QSizePolicy, QTextBrowser

from . import theme

URL = re.compile(r"https?://[^\s<>\"“”„`]+")
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
LONG_URL = 90                 # characters of an address that are shown; the link always has all of it


def urls(text: str) -> list[tuple[int, int]]:
    """Start and end of the web addresses in a text, without the punctuation of the sentence around them."""
    out = []
    for m in URL.finditer(text):
        a, b = m.span()
        while b > a:
            c = text[b - 1]
            if c in ".,;:!?'*_’" or (c in ")]}" and text.count(c, a, b) > text.count("([{"[")]}".index(c)], a, b)):
                b -= 1
            else:
                break
        if b - a > len("https://"):
            out.append((a, b))
    return out


def _rule(line: str) -> bool:
    """Is it the line below the header of a table, such as |---|:--:|?"""
    cells = [c.strip() for c in line.strip().removeprefix("|").removesuffix("|").split("|")]
    return "|" in line and all(c.strip(":") and not c.strip(":").strip("-") for c in cells)


def separate_tables(text: str) -> str:
    """Markdown with an empty line before every table. Models often write a table right below a sentence, and Qt then
    shows it as text with | characters."""
    out: list[str] = []
    lines = text.split("\n")
    fence = ""                                       # the ``` or ~~~ of the code block around the line
    table = False
    for i, line in enumerate(lines):
        m = FENCE.match(line)
        if fence:
            if m and m[1][0] == fence[0] and len(m[1]) >= len(fence) and not line[m.end():].strip():
                fence = ""
        elif m:
            fence, table = m[1], False
        elif "|" not in line:
            table = False
        elif not table and i + 1 < len(lines) and _rule(lines[i + 1]):
            table = True
            if out and out[-1].strip():
                out.append("")
        out.append(line)
    return "\n".join(out)


class ChatText(QTextBrowser):
    def __init__(self, text: str = "", css: str = "", markdown: bool = False, margin: float = 0,
                 shorten: bool = True):
        super().__init__()
        self._markdown = markdown
        self._shorten = shorten                      # long addresses, as text
        self._source = ""
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.ClickFocus)
        self.setOpenLinks(False)
        self.anchorClicked.connect(self._open)
        self.setStyleSheet(theme.css(f"QTextBrowser{{background:transparent;border:none;{css}}}"))
        self.document().setDocumentMargin(margin)
        self.document().setIndentWidth(20)
        self.setText(text)

    # ---- content ------------------------------------------------------------------------------------------------
    def text(self) -> str:
        return self._source

    def setText(self, text: str) -> None:  # noqa: N802  (as QLabel)
        self._source = text
        self.ensurePolished()                        # the font of the style sheet, before the text takes its sizes
        doc = self.document()
        if self._markdown:
            doc.setMarkdown(separate_tables(text), QTextDocument.MarkdownFeatures(
                QTextDocument.MarkdownDialectGitHub | QTextDocument.MarkdownNoHTML))
            self._format()
        else:
            self.setPlainText(text)
        self._links()
        self._fit()

    def _format(self) -> None:
        """Paragraphs with a little space, code that wraps and tables as wide as the message."""
        doc = self.document()
        c = QTextCursor(doc)
        b = doc.begin()
        while b.isValid():
            f = QTextBlockFormat(b.blockFormat())
            f.setNonBreakableLines(False)
            code = f.hasProperty(QTextFormat.BlockCodeLanguage) or f.hasProperty(QTextFormat.BlockCodeFence)
            f.setTopMargin(0)
            n = b.next()
            if not n.isValid():
                gap = 0
            elif code and n.blockFormat().hasProperty(QTextFormat.BlockCodeFence):
                gap = 0
            else:
                gap = 2 if b.textList() is not None and n.textList() is not None else 6
            f.setBottomMargin(gap)
            c.setPosition(b.position())
            c.setBlockFormat(f)
            b = b.next()
        for t in doc.rootFrame().childFrames():
            if isinstance(t, QTextTable):
                f = t.format()
                f.setWidth(QTextLength(QTextLength.PercentageLength, 100))
                f.setBorder(1)
                f.setBorderStyle(QTextFrameFormat.BorderStyle_Solid)
                f.setBorderBrush(QColor(theme.MUTED))
                f.setBorderCollapse(True)
                f.setCellPadding(3)
                f.setCellSpacing(0)
                t.setFormat(f)

    def _links(self) -> None:
        doc = self.document()
        c = QTextCursor(doc)
        b = doc.begin()
        while b.isValid():
            for start, end in reversed(urls(b.text())):          # from the back: the text gets shorter
                url = b.text()[start:end]
                c.setPosition(b.position() + start)
                c.setPosition(b.position() + end, QTextCursor.KeepAnchor)
                f = QTextCharFormat()
                f.setAnchor(True)
                f.setAnchorHref(url)
                f.setToolTip(url if len(url) <= 200 else url[:200] + "…")
                f.setFontUnderline(True)
                f.setForeground(self.palette().link())
                c.mergeCharFormat(f)
                if self._shorten and len(url) > LONG_URL:
                    c.setPosition(b.position() + start + LONG_URL - 1)
                    c.setPosition(b.position() + end, QTextCursor.KeepAnchor)
                    c.insertText("…", c.charFormat())
            b = b.next()

    def loadResource(self, kind, name):  # noqa: N802
        return None                                  # a message loads nothing, neither files nor pictures

    @staticmethod
    def _open(url: QUrl) -> None:
        if url.scheme() in ("http", "https", "mailto"):
            QDesktopServices.openUrl(url)

    # ---- size ---------------------------------------------------------------------------------------------------
    def _fit(self) -> None:
        self.document().setTextWidth(self.viewport().width())
        h = int(self.document().size().height() + 0.999) + self.height() - self.viewport().height()
        if h != self.height():
            self.setFixedHeight(h)

    def natural_width(self) -> int:
        """The width at which no line wraps."""
        doc = self.document().clone()
        doc.setTextWidth(-1)
        return int(doc.idealWidth() + 1.999)

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._fit()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(100, self.height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(40, 0)

    def wheelEvent(self, e) -> None:  # noqa: N802
        e.ignore()                                   # the chat scrolls, not the message
