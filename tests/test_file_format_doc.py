"""docs/FILE_FORMAT.md names what a project file holds: a new key, command or solution type has to be added there."""
import dataclasses
from pathlib import Path

import pytest

from hertzon.model import schema
from hertzon.model.design import FILE_VERSION, Design, Project, project_from_dict

DOC = (Path(__file__).parents[1] / "docs" / "FILE_FORMAT.md").read_text(encoding="utf-8")


def test_the_page_describes_the_current_version():
    assert DOC.startswith(f"# The project file (`.hzn`), format version {FILE_VERSION}\n")


def test_every_key_command_and_solution_type_is_named():
    names = [f'"{k}"' for k in Project().to_dict()]
    names += [f"`{f.name}`" for f in dataclasses.fields(Design)]
    names += [f"`{k}`" for k in schema.GEOMETRY]
    names += [f"`{k}`" for k in (*schema.SOLUTION_TYPES, *schema.STATIC_TYPES, *schema.PLANAR_TYPES)]
    assert [n for n in names if n not in DOC] == []


def test_unknown_keys_are_treated_as_described():
    base = Project().to_dict()
    base["designs"][0]["settings"]["Other"] = "1"
    base["designs"][0]["other"] = 1
    saved = project_from_dict(base).to_dict()["designs"][0]
    assert saved["settings"]["Other"] == "1"
    assert "other" not in saved
    base["designs"][0]["reports"] = [{"name": "R", "kind": "Smith", "solution": "", "other": 1}]
    with pytest.raises(TypeError):
        project_from_dict(base)
