"""Copy, paste and duplicate of variables, shared by Design Properties and the Properties panel (#727).

The clipboard holds one variable per line, name and value separated by a tab (as a spreadsheet copies two
cells); "name = value" lines are read as well."""
from __future__ import annotations

import re

_LINE = re.compile(r"^\s*\$?([A-Za-z_]\w*)\s*(?:\t|=)\s*(.*?)\s*$")


def to_text(items) -> str:
    return "\n".join(f"{k}\t{v}" for k, v in items)


def from_text(text: str) -> list[tuple[str, str]]:
    """The variables in the text; [] when a line is not a variable (plain text such as a value)."""
    out = []
    for line in str(text).splitlines():
        if not line.strip():
            continue
        m = _LINE.match(line)
        if not m or not m.group(2):
            return []
        out.append((m.group(1), m.group(2)))
    return out


def unique(name: str, taken) -> str:
    """name, or name_1, name_2 ... the first that is not taken."""
    if name not in taken:
        return name
    base = re.sub(r"_\d+$", "", name)
    i = 1
    while f"{base}_{i}" in taken:
        i += 1
    return f"{base}_{i}"


def merge(table: dict, items, taken=()) -> list[tuple[str, str]]:
    """Add the pasted variables to table: a name that exists with the same value is skipped, one with another
    value gets a free name (nothing is overwritten). Returns the (name, value) pairs added."""
    added = []
    for k, v in items:
        if table.get(k) == v:
            continue
        n = unique(k, set(table) | set(taken))
        table[n] = v
        added.append((n, v))
    return added
