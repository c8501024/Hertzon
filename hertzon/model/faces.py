"""New objects from faces and edges of existing objects, which stay as they are.

Create Object From Face: one sheet per selected face, a copy of the face. Create Object From Edge: one line object
per selected edge, a copy of the edge (history plus KeepEdges). Connect on faces: the selected faces of
two objects (or two faces of one object) are joined by a loft into a new solid. Each sheet is the source object
with its history plus KeepFaces, so it follows the source when its dimensions change. Used by the modeler."""
from __future__ import annotations

import copy

from .design import Command, Design, GeoObject


def copy_object(design: Design, name: str, new_name: str, cmds: list[Command] = (), tool_suffix: str = "_1"
                ) -> GeoObject:
    """A copy of the object `name` under `new_name` with `cmds` appended to its history, added to the design.
    Tool objects consumed by its history (Unite, Subtract ...) are copied with it, named with `tool_suffix`."""
    c = copy.deepcopy(design.obj(name))
    c.name = new_name
    c.history += copy.deepcopy(list(cmds))
    for cmd in c.history:
        if "Tools" in cmd.props:
            tools = []
            for t in [x.strip() for x in cmd.props["Tools"].split(",") if x.strip()]:
                tc = copy.deepcopy(design.obj(t))
                tc.name = design.unique_name(t + tool_suffix)
                tc.consumed_by = c.name
                design.objects.append(tc)
                tools.append(tc.name)
            cmd.props["Tools"] = ",".join(tools)
    design.objects.append(c)
    return c


def _face_sheet(design: Design, obj: str, faces: list[int], base: str) -> GeoObject:
    name = design.unique_name(base)
    c = copy_object(design, obj, name, [Command("KeepFaces", {"Faces": ",".join(str(f) for f in faces)})],
                    tool_suffix=f"_{name}")
    c.group, c.consumed_by, c.visible = "", None, True
    return c


def object_from_faces(design: Design, obj: str, faces: list[int]) -> list[str]:
    """Create Object From Face: one new sheet per face of `obj`; `obj` is unchanged. Returns the new names."""
    return [_face_sheet(design, obj, [f], f"{obj}_ObjectFromFace").name for f in faces]


def object_from_edges(design: Design, obj: str, edges: list[int]) -> list[str]:
    """Create Object From Edge: one new line object per edge of `obj`; `obj` is unchanged. Each line is the source
    with its history plus KeepEdges, so it follows the source when its dimensions change. Returns the new names."""
    out = []
    for e in edges:
        name = design.unique_name(f"{obj}_ObjectFromEdge")
        c = copy_object(design, obj, name, [Command("KeepEdges", {"Edges": str(e)})], tool_suffix=f"_{name}")
        c.group, c.consumed_by, c.visible = "", None, True
        out.append(c.name)
    return out


def face_profiles(picks: list[tuple[str, int]]) -> list[tuple[str, list[int]]]:
    """The two profiles of a Connect on faces: the faces of two objects, or two faces of one object."""
    by_obj: dict[str, list[int]] = {}
    for obj, idx in picks:
        if idx >= 0 and idx not in by_obj.setdefault(obj, []):
            by_obj[obj].append(idx)
    if len(by_obj) == 2:
        return list(by_obj.items())
    if len(by_obj) == 1:
        (obj, faces), = by_obj.items()
        if len(faces) == 2:
            return [(obj, [faces[0]]), (obj, [faces[1]])]
    raise ValueError("Select the faces of two objects, or two faces of one object (face selection, F)")


def connect_faces(design: Design, picks: list[tuple[str, int]], ruled: bool = False) -> str:
    """Connect on faces: a new solid lofted between the selected faces; the source objects are unchanged.
    The new object takes the material and colour of the first object. Returns its name."""
    (a, fa), (b, fb) = face_profiles(picks)
    name = design.unique_name(f"{a}_Connect" if a == b else f"{a}_{b}_Connect")
    first = _face_sheet(design, a, fa, name)
    tool = _face_sheet(design, b, fb, f"{name}_Tool")
    tool.consumed_by = first.name
    first.history.append(Command.new("Connect", Tools=tool.name, Ruled="True" if ruled else "False"))
    return first.name
