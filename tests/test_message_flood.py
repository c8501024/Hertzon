"""A flood of debug lines (EMerge's log in a solve) does not stall the window; the order of the messages stays."""
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_a_flood_of_debug_lines_is_cheap_and_keeps_the_newest(app):
    from hertzon.gui.panels import MessageManager
    m = MessageManager()
    m.show_debug = True
    t = time.perf_counter()
    for i in range(50_000):
        m.add("debug", f"line {i}")
    m.flush()
    assert time.perf_counter() - t < 2.0
    assert m.count() <= m.MAX_ITEMS
    texts = [m.item(i).text() for i in range(m.count())]
    assert texts[-1].endswith("line 49999") and "debug lines skipped" in " ".join(texts)


def test_other_messages_keep_their_place_after_the_debug_lines_before_them(app):
    from hertzon.gui.panels import MessageManager
    m = MessageManager()
    m.show_debug = True
    m.add("debug", "d1")
    m.add("debug", "d2")
    m.add("error", "boom")
    m.add("debug", "d3")
    m.flush()
    assert [m.item(i).data(0x0100) for i in range(m.count())] == ["d1", "d2", "boom", "d3"]


def test_debug_lines_are_dropped_when_debug_is_off(app):
    from hertzon.gui.panels import MessageManager
    m = MessageManager()
    m.add("debug", "x")
    m.flush()
    assert m.count() == 0
