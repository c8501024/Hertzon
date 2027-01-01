"""MCP tools for chip layouts (GDSII, OASIS): what a file holds, and a cell of it as a photonic design that is ready to solve."""
from __future__ import annotations

from .protocol import Tool, ToolError
from .tools import S, _abspath, _r, _schema, commit, load

LAYER_KEYS = ("name", "source", "material", "bottom", "thickness", "use")
OPTIONS = {"start": "start", "stop": "stop", "light": "light", "modes": "modes", "fine_mesh": "fine", "lead": "lead", "below": "below",
           "around": "around"}


def own_processes() -> None:
    """The processes the user saved in the import dialog, from the settings of the program."""
    from ..gds import process as T
    try:
        from PySide6.QtCore import QSettings
        T.OWN.update(T.read(str(QSettings("Hertzon", "Hertzon").value("gds/processes", "") or "")))
    except ImportError:
        pass


def _plan(args, project=None):
    """The import the arguments ask for."""
    from ..gds import layout as L
    from ..gds import model as M
    own_processes()
    y = L.load(_abspath(args["file"]))
    area, cell = args.get("area_um"), str(args.get("cell") or "")
    if area and not (len(area) == 4 and area[0] < area[2] and area[1] < area[3]):
        raise ToolError("area_um is [x0, y0, x1, y1] in the coordinates of the cell, the lower left corner first")
    window = tuple(round(float(v) * 1e3) for v in area) if area else None
    options = {k: args[n] for n, k in OPTIONS.items() if args.get(n) is not None}
    pl = M.plan(y, cell, str(args.get("process") or ""), window, project, **options)
    for row in args.get("layers") or []:
        _set_layer(pl, row)
    if args.get("layers") and pl.readable():
        pl.ports = M.find_ports(pl, project)
    if args.get("ports") is not None:
        wanted = {str(p) for p in args["ports"]}
        known = {k for p in pl.ports for k in (str(p.number), p.label) if k}
        if wanted - known:
            raise ToolError(f"No such port: {', '.join(sorted(wanted - known))}. Found: {', '.join(sorted(known)) or 'none'}")
        for p in pl.ports:
            p.use = bool(wanted & {str(p.number), p.label})
    return pl


def _set_layer(pl, row: dict) -> None:
    """Changes a layer of the plan (by its name or its place in the file), or adds one."""
    from ..gds.process import Layer
    if set(row) - set(LAYER_KEYS) or not (row.get("name") or row.get("source")):
        raise ToolError(f"A layer has {', '.join(LAYER_KEYS)}, with a name or a source")
    y = next((y for y in pl.layers if row.get("name") == y.name or (row.get("source") or "-").replace(" ", "") == y.source.replace(" ", "")), None)
    if y is None:
        y = Layer(str(row.get("source") or ""), str(row.get("name") or "Layer"))
        pl.layers.append(y)
    y.use = True
    for k, v in row.items():
        setattr(y, k, bool(v) if k == "use" else str(v))
    if y.use and not y.material:
        raise ToolError(f"Layer {y.name} ({y.source}) needs a material, such as silicon_optical")


def _box(b) -> list[float]:
    return [_r(v / 1e3) for v in b]


def _ports(pl, sc) -> list[dict]:
    at = {"x": 0, "y": 1}
    return [{"number": p.number, **({"label": p.label} if p.label else {}), "side": p.side, ("y_um" if at[p.side[1]] == 0 else "x_um"): _r(p.at / 1e3),
             "width_um": _r(p.width / 1e3), "layer": p.layer, "modes": sc.modes[p.number][0]} for p in pl.ports if p.use]


def _estimate(pl, sc, project=None) -> dict:
    from ..gds import model as M
    n = M.tetrahedra(pl, sc, project)
    first, refined, have = M.memory(pl, sc, n, project)
    return {"tetrahedra": n, "memory_gb_first_pass": _r(first, 2), "memory_gb": _r(refined, 2), "memory_of_this_computer_gb": _r(have, 3)}


def t_read_gds(args):
    """The cells of a layout and, for one of them, its layers and ports. Nothing is imported."""
    from ..gds import model as M
    from ..gds.layout import LayoutError
    from ..gds.process import processes
    try:
        pl = _plan(args)
        y, cell = pl.layout, pl.cell
        out = {"cell": cell, "box_um": _box(y.size(cell)), "cells": [{"name": c, "box_um": _box(y.size(c))} for c in y.tops[:40]],
               "process": pl.process, "processes": list(processes()),
               "layers": [{**{k: getattr(q, k) for k in LAYER_KEYS}, **({"note": q.note} if q.note else {})} for q in pl.layers]}
        inside: dict[str, list] = {}
        for name, b in y.parts(cell):
            inside.setdefault(name, []).append(_box(b))
        if inside:
            out["cells_inside"] = [{"name": n, "count": len(b), "boxes_um": b[:3]} for n, b in list(inside.items())[:60]]
        if not pl.readable():
            return {**out, "next": "This cell is too large for one model. Call read_gds again with cell (one of cells_inside) or area_um"}
        try:
            sc = M.scene(pl)
        except LayoutError as e:
            return {**out, "problem": str(e), "next": "Call read_gds again with another cell or area_um, or with changes to the layers"}
        return {**out, "ports": _ports(pl, sc), "estimate": _estimate(pl, sc)}
    except LayoutError as e:
        raise ToolError(f"{str(e)[:1].upper()}{str(e)[1:]}") from None


def t_import_gds(args):
    """A cell of a layout as a photonic design."""
    from ..gds import model as M
    from ..gds.layout import LayoutError
    ctx = load(args)
    try:
        pl = _plan(args, ctx.proj)
        des, rep = M.insert(ctx.proj, pl, ctx.des, str(args.get("name") or ""))
        ctx.des, sc = des, M.scene(pl, ctx.proj)
        out = {"design": des.name, "report": rep.lines, "warnings": rep.warnings, "not_loaded": rep.not_loaded, "ports": _ports(pl, sc),
               "estimate": _estimate(pl, sc, ctx.proj), "setup": des.setups[0].name if des.setups else ""}
    except LayoutError as e:
        raise ToolError(f"{str(e)[:1].upper()}{str(e)[1:]}") from None
    errors = commit(ctx, "gds import")
    if ctx.proj.path:
        S.designs[_abspath(ctx.proj.path)] = des.name
    return {**out, **({"geometry_errors": errors} if errors else {})}


_FILE = {"file": {"type": "string", "description": ".gds or .oas"}, "cell": {"type": "string", "description": "default: the largest one"},
         "area_um": {"type": "array", "items": {"type": "number"}, "description": "only this part of the cell: [x0, y0, x1, y1] in its coordinates"},
         "process": {"type": "string", "description": "what the layers mean, one of processes of read_gds; default: the one that knows most of them"},
         "layers": {"type": "array", "items": {"type": "object"},
                    "description": "changes to the layers of the process or new ones: {name, source such as 1/0 or 1/0 - 2/0, material, bottom, thickness, use}"},
         "start": {"type": "string", "description": "shortest wavelength, such as 1500nm"}, "stop": {"type": "string"},
         "light": {"type": "string", "enum": ["TE", "TM", "TE and TM"]},
         "below": {"type": "string", "description": "material under the guides"}, "around": {"type": "string", "description": "material beside and above them"}}
TOOLS = [
    Tool("read_gds", "Look into a chip layout (GDSII .gds, OASIS .oas) before importing it; changes nothing: its cells with their places, and of one "
         "cell the layers with material and height, the places where waveguides leave it (the ports), and the size of the model. For a whole "
         "chip choose a cell in it or an area.", _schema(dict(_FILE), ["file"], False), t_read_gds, True),
    Tool("import_gds", "Import a cell of a chip layout (GDSII .gds, OASIS .oas) as a photonic 3D design that is ready to solve: the waveguides with "
         "their arcs, the cladding, a wave port at each waveguide that leaves the cell, mesh, setup with a wavelength sweep, and reports. Call read_gds "
         "first and tell the user the process, ports and size it found. The result names what was not loaded. Then run_simulation.",
         _schema({**_FILE, "ports": {"type": "array", "items": {"type": ["string", "integer"]}, "description": "only these, by number or label; default: all found"},
                  "modes": {"type": "integer", "description": "of each port; default: enough for the light that was asked for, other light is absorbed. With more than "
                            "one the S-parameters are S(o2_M1,o1_M1)"},
                  "fine_mesh": {"type": "boolean", "description": "for resonance wavelengths within 0.2 nm, about three times the unknowns"},
                  "lead": {"type": "string", "description": "straight piece before each port, default 500nm"},
                  "name": {"type": "string", "description": "of the design, default: the cell"}}, ["file"]), t_import_gds),
]
