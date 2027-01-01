"""KiCad board reader (.kicad_pcb): copper with its nets, holes, board shape and stackup from the board itself.

The file is parsed by the package ``kicad-prism-geometry`` (Rust), which gives closed shapes (discs, rounded
rectangles, tracks, zone fills ...) in nanometres with their layer and net. This module makes polygons of them
with the arc resolution of the import and hands them to :mod:`.board` as if every layer were a file, so the
dialog, the import area and the model are the same as for Gerber files.

File coordinates are those KiCad plots with: X to the right, Y up (the Y of the board file is turned round),
metres. A board and its Gerber files therefore lie on top of each other.

Zones are read as they are filled in the file. A zone that was never filled has no copper: it is reported.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from pathlib import Path

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, Polygon
from shapely.geometry.base import BaseGeometry

from . import excellon as E
from . import gerber as G
from . import ports as P

SUFFIX = ".kicad_pcb"
NM = 1e-9
NO_NET = "(no net)"
OLDEST = 20211014                # board format of KiCad 6: older ones name layers, parts and nets in another way


class KicadError(ValueError):
    pass


def available() -> bool:
    try:
        import kicad_prism_geometry  # noqa: F401
    except ImportError:
        return False
    return True


# ------------------------------------------------------------------------------------------------
# shapes of the document -> polygons (nm, Y down, before the affine)
# ------------------------------------------------------------------------------------------------
def _arc_center(a, m, b) -> tuple[float, float] | None:
    """Centre of the circle through three points, None when they lie on a line."""
    ax, ay, bx, by = a[0] - m[0], a[1] - m[1], b[0] - m[0], b[1] - m[1]
    d = 2 * (ax * by - ay * bx)
    if abs(d) < 1e-3:
        return None
    a2, b2 = ax * ax + ay * ay, bx * bx + by * by
    return m[0] + (by * a2 - ay * b2) / d, m[1] + (ax * b2 - bx * a2) / d


def _arc(a, m, b, n: int) -> list[tuple[float, float]]:
    """Points of the arc from a through m to b, a left out. Equal ends are a full circle (m opposite to a)."""
    if a[0] == b[0] and a[1] == b[1]:
        c = ((a[0] + m[0]) / 2, (a[1] + m[1]) / 2)
        return G._arc_points(a, b, c, True, n)
    c = _arc_center(a, m, b)
    if c is None:
        return [tuple(b)]
    ccw = (m[0] - a[0]) * (b[1] - a[1]) - (m[1] - a[1]) * (b[0] - a[0]) > 0
    return G._arc_points(a, b, c, ccw, n)


def _cubic(a, c1, c2, b, n: int) -> list[tuple[float, float]]:
    k = max(4, n // 4)
    t = np.linspace(0, 1, k + 1)[1:, None]
    p = ((1 - t) ** 3 * np.array(a) + 3 * (1 - t) ** 2 * t * np.array(c1) + 3 * (1 - t) * t ** 2 * np.array(c2)
         + t ** 3 * np.array(b))
    return [tuple(q) for q in p]


def _points(start, segments, n: int) -> list[tuple[float, float]]:
    out = [tuple(start)]
    for s in segments:
        k = s["kind"]
        if k == "line":
            out.append(tuple(s["end_nm"]))
        elif k == "arc":
            out += _arc(out[-1], s["mid_nm"], s["end_nm"], n)
        elif k == "cubic":
            out += _cubic(out[-1], s["control1_nm"], s["control2_nm"], s["end_nm"], n)
        else:
            raise KicadError(f"unknown path segment '{k}'")
    return out


def _quad(n: int) -> int:
    return max(2, math.ceil(n / 4))


def _corners(s: dict, corner, n: int) -> Polygon:
    """Rectangle with worked corners; corner(name) is ("round", radius) or ("cut", chamfer)."""
    (cx, cy), w, h = s["center_nm"], s["width_nm"] / 2, s["height_nm"] / 2
    pts: list[tuple[float, float]] = []
    # once round the rectangle; Y points down, so "top" is the smaller y
    for name, sx, sy, a0 in (("top_right", 1, -1, -90), ("bottom_right", 1, 1, 0), ("bottom_left", -1, 1, 90),
                             ("top_left", -1, -1, 180)):
        kind, r = corner(name)
        x, y = cx + sx * w, cy + sy * h
        if r <= 0:
            pts.append((x, y))
        elif kind == "cut":
            ends = [(x - sx * r, y), (x, y - sy * r)]
            pts += ends if sx != sy else ends[::-1]
        else:
            ox, oy, k = x - sx * r, y - sy * r, _quad(n)
            a = np.radians(a0 + 90 * np.arange(k + 1) / k)
            pts += [(ox + r * math.cos(q), oy + r * math.sin(q)) for q in a]
    return Polygon(pts)


def shape_polygon(s: dict, n: int = G.DEFAULT_SEGMENTS) -> BaseGeometry:
    """Polygon of one shape in its own coordinates (nm), circles with n segments."""
    k = s["kind"]
    if k == "disk_2d":
        return G._circle(*s["center_nm"], 2 * s["radius_nm"], n)
    if k == "rect_2d":
        (cx, cy), w, h = s["center_nm"], s["width_nm"] / 2, s["height_nm"] / 2
        return shapely.box(cx - w, cy - h, cx + w, cy + h)
    if k == "rounded_rect_2d":
        r = min(s["radius_nm"], s["width_nm"] / 2, s["height_nm"] / 2)
        return _corners(s, lambda _: ("round", r), n)
    if k == "chamfered_rect_2d":
        cut = set(s["chamfered_corners"])
        return _corners(s, lambda c: ("cut", s["chamfer_nm"]) if c in cut else ("round", s["radius_nm"]), n)
    if k == "trapezoid_2d":
        (cx, cy), w, h = s["center_nm"], s["width_nm"] / 2, s["height_nm"] / 2
        dx, dy = s["delta_x_nm"] / 2, s["delta_y_nm"] / 2
        return Polygon([(cx - w - dy, cy + h + dx), (cx + w + dy, cy + h - dx), (cx + w - dy, cy - h + dx),
                        (cx - w + dy, cy - h - dx)])
    if k == "capsule_2d":
        return _stadium(s["start_nm"], s["end_nm"], s["radius_nm"], n)
    if k == "annulus_2d":
        return G._circle(*s["center_nm"], 2 * s["outer_radius_nm"], n).difference(
            G._circle(*s["center_nm"], 2 * s["inner_radius_nm"], n))
    if k == "swept_path_2d":
        if s["width_nm"] <= 0:
            return Polygon()
        if s["cap"] == s["join"] == "round" and all(p["kind"] in ("line", "arc") for p in s["segments"]):
            return _round_track(s["start_nm"], s["segments"], s["width_nm"], n)
        pts = _points(s["start_nm"], s["segments"], n)
        return LineString(pts).buffer(s["width_nm"] / 2, quad_segs=_quad(n),
                                      cap_style="round" if s["cap"] == "round" else "flat",
                                      join_style="round" if s["join"] == "round" else "mitre")
    if k == "planar_region_2d":
        outer = _points(s["outer"]["start_nm"], s["outer"]["segments"], n)
        if len(outer) < 3:
            return Polygon()
        g = G._clean(Polygon(outer))
        for h in s["holes"]:
            q = _points(h["start_nm"], h["segments"], n)
            if len(q) >= 3:
                g = g.difference(G._clean(Polygon(q)))
        return g
    raise KicadError(f"unknown shape '{k}'")


def _stadium(a, b, r: float, n: int) -> BaseGeometry:
    if tuple(a) == tuple(b):
        return G._circle(*a, 2 * r, n)
    return G._line_track(a, b, 2 * r, n)


def _round_track(start, segments, w: float, n: int) -> BaseGeometry:
    """A track with round ends and joins, all corners of its round parts on the true circles (arcs.py finds them)."""
    out, a = [], start
    for s in segments:
        b = s["end_nm"]
        c = _arc_center(a, s["mid_nm"], b) if s["kind"] == "arc" and tuple(a) != tuple(b) else None
        if c is not None:
            m = s["mid_nm"]
            ccw = (m[0] - a[0]) * (b[1] - a[1]) - (m[1] - a[1]) * (b[0] - a[0]) > 0
            out.append(G._arc_track(a, c, G._sweep(a, b, c, ccw), w, n))
        elif s["kind"] == "arc" and tuple(a) == tuple(b):      # full circle, mid is opposite to the start
            c = ((a[0] + s["mid_nm"][0]) / 2, (a[1] + s["mid_nm"][1]) / 2)
            out.append(G._arc_track(a, c, 2 * math.pi, w, n))
        else:
            out.append(_stadium(a, b, w / 2, n))
        a = b
    return out[0] if len(out) == 1 else shapely.union_all(out)


def _to_file(g: BaseGeometry, t: dict) -> BaseGeometry:
    """Shape coordinates to file coordinates: the affine of the operation, nm to m, Y up."""
    return affinity.affine_transform(g, [t["m11"] * NM, t["m12"] * NM, -t["m21"] * NM, -t["m22"] * NM,
                                         t["tx_nm"] * NM, -t["ty_nm"] * NM])


def _polygon(op: dict, n: int) -> BaseGeometry:
    g = shape_polygon(op["shape"], n)
    off = op.get("offset_nm")
    if off:
        g = g.buffer(off, quad_segs=_quad(n))
    return _to_file(g, op["affine"])


def _material(ops: list[dict], n: int) -> BaseGeometry:
    """The union of the added shapes minus the removed ones; the removals of a group stay in the group."""
    groups: dict[str | None, tuple[list, list]] = defaultdict(lambda: ([], []))
    for op in ops:
        groups[op.get("group_key")][op["action"] == "subtract"].append(_polygon(op, n))
    out = list(groups[None][0])
    for key, (add, sub) in groups.items():
        if key is not None:
            g = shapely.union_all(add)
            out.append(g.difference(shapely.union_all(sub)) if sub else g)
    g = shapely.union_all(out)
    return g.difference(shapely.union_all(groups[None][1])) if groups[None][1] else g


# ------------------------------------------------------------------------------------------------
# the board
# ------------------------------------------------------------------------------------------------
def _document(text: str) -> dict:
    try:
        from kicad_prism_geometry import materialize
    except ImportError:
        raise KicadError("KiCad boards need the package 'kicad-prism-geometry', which is not installed. "
                         "The Gerber and drill files of the board can be imported instead") from None
    m = re.match(r"\s*\(kicad_pcb\s+\(version\s+(\d+)\)", text)
    if m and int(m[1]) < OLDEST:
        raise KicadError("the board was saved by KiCad 5 or older. Open it in KiCad 7 or later, save it there and import that file: "
                         "from the old format copper would be missing")
    try:
        return materialize(text)
    except ValueError as e:
        raise KicadError(f"the board cannot be read: {e}") from None


def _hole(op: dict) -> E.Hole:
    s, t, plated = op["shape"], op["affine"], op["plating"] == "plated"

    def at(p):
        return ((t["m11"] * p[0] + t["m12"] * p[1] + t["tx_nm"]) * NM,
                -(t["m21"] * p[0] + t["m22"] * p[1] + t["ty_nm"]) * NM)
    net = op.get("net_key", "")
    if s["kind"] == "disk_2d":
        return E.Hole(*at(s["center_nm"]), 2 * s["radius_nm"] * NM, plated, net=net)
    if s["kind"] == "capsule_2d":
        (x, y), (x1, y1) = at(s["start_nm"]), at(s["end_nm"])
        d = 2 * s["radius_nm"] * NM
        if math.hypot(x1 - x, y1 - y) < 1e-9:
            return E.Hole(x, y, d, plated, net=net)
        return E.Hole(x, y, d, plated, x1, y1, net=net)
    raise KicadError(f"hole of the shape '{s['kind']}' is not supported")


def _plural(n: int, what: str) -> str:
    return f"{n} {what}" + ("" if n == 1 else "s")


def _drills(doc: dict, order: dict[str, int], name: str) -> list[tuple[str, E.Drill]]:
    """One drill table per pair of copper layers and plating."""
    by: dict[tuple[bool, int, int], list[dict]] = defaultdict(list)
    for op in doc["operations"]:
        if op["kind"] == "hole":
            a, b = sorted((order[op["start_slice_key"]], order[op["end_slice_key"]]))
            by[(op["plating"] != "plated", a, b)].append(op)
    out = []
    for (npth, a, b), ops in sorted(by.items()):
        d = E.Drill([_hole(o) for o in ops], span=(a, b), plated_known=True)
        for n, what in ((sum(1 for o in ops if o["backdrills"]), "back-drilled hole"),
                        (sum(1 for o in ops if o["post_machining"]), "counterbored or countersunk hole"),
                        (sum(1 for o in ops if o.get("castellated")), "castellated hole")):
            if n:
                d.messages.append(G.Msg("warning", f"{_plural(n, what)}: made as plain "
                                        + ("round holes" if n > 1 else "round hole") + " of the drill size"))
        out.append((f"{name}: {'non-plated' if npth else 'plated'} holes L{a}-L{b}", d))
    return out


def _unfilled(doc: dict, source: dict[int, dict]) -> dict[str, list[str]]:
    """Zones with a fill rule but no filled copper in the file: names by their first layer."""
    filled = {b["source_uid"] for b in source.values() if b["source_kind"] == "zone_fill"}
    out: dict[str, list[str]] = defaultdict(list)
    for z in (doc.get("design_facts") or {}).get("zones", []):
        if z.get("fill") and z["source_uid"] not in filled:
            out[z["slice_keys"][0]].append(z.get("net_key") or z.get("name") or NO_NET)
    return out


def _pads(doc: dict, source: dict[int, dict], order: dict[str, int], net_name: dict[str, str], n: int,
          parts: dict[str, tuple[str, str]]) -> list[P.Pad]:
    """The numbered copper pads with the tracks of their net that reach them, for ports."""
    footprint = {p["source_uid"]: f["source_uid"] for f in (doc.get("design_facts") or {}).get("footprint_pads", [])
                 for p in f["pads"]}
    shapes: dict[tuple[str, int], list[dict]] = defaultdict(list)
    first: dict[tuple[str, int], dict] = {}
    drilled, lines, line_of = set(), [], []
    for i, op in enumerate(doc["operations"]):
        b = source.get(i, {})
        kind = b.get("source_kind")
        if op["kind"] == "hole" and kind == "pad":
            drilled.add(b["source_uid"])
        if op["kind"] != "surface" or op["material"] != "copper":
            continue
        k = order[op["slice_key"]]
        if kind == "pad" and b.get("pad_number"):
            shapes[(b["source_uid"], k)].append(op)
            first.setdefault((b["source_uid"], k), b)
        elif kind in ("track", "track_arc") and op["shape"]["kind"] == "swept_path_2d":
            s = op["shape"]
            lines.append(_to_file(LineString(_points(s["start_nm"], s["segments"], n)), op["affine"]))
            line_of.append((k, op.get("net_key", "")))
    tree = shapely.STRtree(lines)
    out, through = [], {}
    for (uid, k), ops in sorted(shapes.items(), key=lambda q: q[0][1]):
        g = _material(ops, n)
        if g.is_empty:
            continue
        if uid in through:                              # a through-hole pad is one pad, not one per layer
            through[uid].stack[k] = g
            continue
        t, key = ops[0]["affine"], ops[0].get("net_key", "")
        near = [lines[i] for i in tree.query(g, predicate="intersects") if line_of[i] == (k, key)]
        ref, value = parts.get(footprint.get(uid, ""), ("", ""))
        out.append(P.Pad(ref or first[uid, k].get("refdes") or "?", first[uid, k]["pad_number"],
                         net_name.get(key, key) if key else "", k, g, math.degrees(math.atan2(-t["m21"], t["m11"])),
                         footprint.get(uid, ""), {k: g} if uid in drilled else {}, near, value=value))
        if uid in drilled:
            through[uid] = out[-1]
    return P.name_pads(out)


def _parts(text: str) -> dict[str, tuple[str, str]]:
    """Reference and value (C5, 10uF/50V) of the parts by the identity of their footprint. KiCad 7 writes them as text of the
    footprint, later versions as its properties."""
    out: dict[str, tuple[str, str]] = {}
    for block in re.split(r"\(footprint\s", text)[1:]:
        uid = re.search(r"\((?:uuid|tstamp)\s+\"?([0-9a-fA-F-]+)\"?\)", block)
        ref, value = (re.search(rf'\((?:property\s+"{a}"|fp_text\s+{a.lower()})\s+"((?:[^"\\]|\\.)*)"', block) for a in ("Reference", "Value"))
        if uid and ref:
            out[uid[1]] = ref[1], value[1] if value and value[1] not in ("~", ref[1]) else ""
    return out


def _job(doc: dict, name: str, copper: list[dict]) -> dict:
    """The stack of the board in the form of a Gerber job file (what the stackup reader understands)."""
    stack = doc["stack"]
    mm = {k: v * 1e-6 for k, v in (("BoardThickness", stack.get("board_thickness_nm")),) if v}
    job = {"KicadBoard": name, "GeneralSpecs": {"LayerNumber": len(copper), **mm}}
    sl = [s for s in sorted(stack["slices"], key=lambda s: s["order"]) if s["role"] in ("conductor", "dielectric",
                                                                                      "solder_mask")]
    if not any(s.get("thickness_nm") for s in sl if s["role"] != "solder_mask"):
        return job                                  # the board has no stackup
    cu = [s["kicad_layer"] for s in copper]
    k, out = 0, []
    for s in sl:
        e: dict = {"Type": {"conductor": "Copper", "dielectric": "Dielectric", "solder_mask": "SolderMask"}[s["role"]]}
        if s["role"] == "conductor":
            k += 1
        e["Name"] = f"{cu[k - 1]}/{cu[k]}" if s["role"] == "dielectric" and 0 < k < len(cu) else s.get("kicad_layer", "")
        for key, src, f in (("Thickness", "thickness_nm", 1e-6), ("DielectricConstant", "relative_permittivity", 1),
                            ("LossTangent", "loss_tangent", 1)):
            if s.get(src) is not None:
                e[key] = s[src] * f
        if s.get("material_name"):
            e["Material"] = s["material_name"]
        if s.get("dielectric_kind"):
            e["Notes"] = s["dielectric_kind"]
        out.append(e)
    job["MaterialStackup"] = out
    return job


def read(text: str, name: str, segments: int = G.DEFAULT_SEGMENTS) -> tuple[list, dict]:
    """The board as source files (one per copper layer, the outline, one per drill span) and its stack in the
    form of a job file."""
    from .board import COPPER, DRILL, PROFILE, SourceFile
    doc = _document(text)
    source = {b["operation_index"]: b for b in doc["binding"]}
    copper = [s for s in sorted(doc["stack"]["slices"], key=lambda s: s["order"]) if s["role"] == "conductor"]
    order = {s["key"]: k for k, s in enumerate(copper, 1)}
    net_name = {n["key"]: n["name"] or NO_NET for n in doc["nets"]}

    by_net: dict[tuple[str, str], list[dict]] = defaultdict(list)
    outline: dict[str, list[dict]] = defaultdict(list)
    for i, op in enumerate(doc["operations"]):
        if op["kind"] != "surface":
            continue
        if op["material"] == "copper":
            by_net[(op["slice_key"], op.get("net_key", ""))].append(op)
        elif op["material"] == "dielectric" and source.get(i, {}).get("source_kind") == "profile":
            outline[op["slice_key"]].append(op)

    how = "KiCad board"
    unfilled = _unfilled(doc, source)
    files = []
    for s in copper:
        k = order[s["key"]]
        nets = {net_name.get(net, net): g for (key, net), ops in by_net.items() if key == s["key"]
                for g in [_material(ops, segments)] if not g.is_empty}
        msgs = [G.Msg("warning", f"The zone {z} is not filled in the board file, its copper is MISSING. Fill all "
                      "zones in KiCad (key B), save the board and import it again") for z in unfilled.get(s["key"], [])]
        img = G.Image(G._clean(shapely.union_all(list(nets.values()))), messages=msgs)
        files.append(SourceFile(f"{name}: {s.get('kicad_layer') or s['key']}", "", COPPER, k,
                                {1: "Top", len(copper): "Bot"}.get(k, "Inr"), how, img, nets=nets))
    for p in _pads(doc, source, order, net_name, segments, _parts(text)):
        files[p.layer - 1].pads.append(p)
    for d in doc["diagnostics"]:
        if d["severity"] != "info" and d["code"] != "stackup_absent" and files:
            files[0].image.messages.append(G.Msg("warning", d["message"]))
    if outline:
        polys = G.polygons_of(G._clean(_material(next(iter(outline.values())), segments)))
        files.append(SourceFile(f"{name}: Edge.Cuts", "", PROFILE, how=how, image=G.Image(shapely.MultiPolygon(polys)),
                                outline=polys))
    for label, d in _drills(doc, order, name):
        for h in d.holes:
            h.net = net_name.get(h.net, h.net) if h.plated else ""
        files.append(SourceFile(label, "", DRILL, how=how, drill=d))
    return files, _job(doc, name, copper)
