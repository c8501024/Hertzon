"""Duplicate objects: each copy is the source with its history plus one or more transform commands.

Used by the modeler (Duplicate Along Line, Around Axis, Mirror) and by the MCP tools."""
from __future__ import annotations

from . import groups as G
from .design import Command, Design
from .faces import copy_object


def duplicate(design: Design, objs: list[str], cmds_for_copy: list[list[Command]]) -> list[str]:
    """One copy of every object in objs per entry of cmds_for_copy; the entry's commands are appended to the
    copy's history. Tool objects consumed by the history (Unite, Subtract ...) are copied with it. Every copy of a
    group forms a group of its own. Returns the names of the new objects."""
    new = []
    copies: list[dict[str, str]] = [{} for _ in cmds_for_copy]
    for name in objs:
        for i, cmds in enumerate(cmds_for_copy, start=1):
            c = copy_object(design, name, design.unique_name(f"{name}_{i}"), cmds, tool_suffix=f"_{i}")
            new.append(c.name)
            copies[i - 1][name] = c.name
    for cp in copies:
        G.copy_groups(design, cp)
    return new


def along_line(vector: str, total: int) -> list[list[Command]]:
    """Commands for total - 1 copies, copy i moved by i times vector (expressions allowed)."""
    parts = [p.strip() for p in vector.split(",")]
    return [[Command("Move", {"Vector": ",".join(f"({p})*{i}" for p in parts)})] for i in range(1, total)]


def around_axis(axis: str, angle: str, total: int, cs: str = "Global", center: str = "0,0,0") -> list[list[Command]]:
    """Commands for total - 1 copies, copy i rotated by i times angle about the axis."""
    return [[Command("Rotate", {"Axis": axis, "Angle": f"({angle})*{i}", "Center": center,
                                "CoordinateSystem": cs})] for i in range(1, total)]


def mirror(base: str, normal: str) -> list[list[Command]]:
    return [[Command("Mirror", {"Base": base, "Normal": normal})]]
