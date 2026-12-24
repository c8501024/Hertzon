"""Material choices (#755): the materials of the project first, the whole library behind "Material Library..."."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from hertzon.model.design import Command, GeoObject, Project  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def project_with(material):
    from hertzon.gui.doc import Document
    doc = Document()
    doc.project.designs[0].objects.append(GeoObject(name="Box1", history=[Command("Box", {})], material=material))
    return doc


def other_material(project):
    return next(m.name for m in project.all_materials() if m.name not in ("vacuum", "pec", "copper"))


def test_short_list_holds_what_the_project_uses():
    p = Project()
    assert p.used_material_names() == ["copper", "pec", "vacuum"]
    doc = project_with(other_material(p))
    used = doc.project.used_material_names()
    assert other_material(p) in used and len(used) == 4 < len(doc.project.all_materials())


def test_library_entry_picks_or_keeps(app, monkeypatch):
    from hertzon.gui import dialogs
    from hertzon.gui.panels import PropertyGrid
    from hertzon.model import schema
    doc = project_with("copper")
    chosen = other_material(doc.project)
    grid = PropertyGrid(show_evaluated=False)
    changes = []
    grid.changed.connect(lambda n, v: changes.append((n, v)))
    prop = schema.P("Material", "material", "vacuum")
    grid.set([prop], {"Material": "copper"}, None, materials=dialogs.MaterialList(doc))
    combo = grid.table.cellWidget(0, 1)
    items = [combo.itemText(i) for i in range(combo.count())]
    assert items[-1] == dialogs.LIBRARY_ENTRY and chosen not in items

    monkeypatch.setattr(dialogs.MaterialList, "pick", lambda self, cur, parent=None: None)
    combo.setCurrentText(dialogs.LIBRARY_ENTRY)                      # cancelled: unchanged
    assert combo.currentText() == "copper" and changes == []

    monkeypatch.setattr(dialogs.MaterialList, "pick", lambda self, cur, parent=None: chosen)
    combo = grid.table.cellWidget(0, 1)
    combo.setCurrentText(dialogs.LIBRARY_ENTRY)
    assert changes == [("Material", chosen)]
