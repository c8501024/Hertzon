"""ODB++ import: an ODB++ job (a .tgz, .tar or .zip archive, or its unpacked folder) becomes the same files the
Gerber import works with, so the import dialog, the plan and the build are the same.

What is read (ODB++ 7 and 8; unknown records and attributes are skipped):

- ``matrix/matrix``: the layers of the board in their order (ROW). Copper layers are the board layers of type
  SIGNAL, POWER_GROUND or MIXED, numbered 1 (top) to n; DRILL layers with their span (START_NAME, END_NAME).
- ``steps/<step>/layers/<layer>/features`` (also compressed, ``features.z``): pads, lines, arcs and surfaces with
  their polarity, in the order they are drawn (a negative feature clears what was drawn before it). A layer
  of negative polarity (a plane) is the board shape minus its features. Pads use the standard symbols
  (round, square, rectangles with rounded or chamfered corners, ovals, octagons, donuts, thermals, ...) and the
  user symbols of ``symbols/``.
- ``steps/<step>/profile``: the board shape.
- drill layers: holes (pads) and slots (lines), plated or not from the ``.drill`` attribute, the ``tools`` file
  or the layer name.
- the stackup: the order of the copper and dielectric layers in the matrix, with thickness, permittivity and loss
  tangent where the layer attributes (``attrlist``) or ``matrix/stackup.xml`` give them, and the board
  thickness of ``misc/attrlist``. It is handed on as a Gerber job file would be, so every missing value is
  marked as assumed and checked in the stackup editor.

What is not simulated is not loaded (solder mask, legend, paste, documentation, components), and text on
copper is reported, not drawn.
"""
from __future__ import annotations

import math
import re
import tarfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import shapely
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.geometry.base import BaseGeometry

from . import excellon as E
from . import gerber as G

COPPER_TYPES = ("SIGNAL", "POWER_GROUND", "MIXED")
NOT_SIMULATED_TYPES = {"SOLDER_MASK": "Solder mask", "SILK_SCREEN": "Legend", "SOLDER_PASTE": "Paste"}
UNIT = {"INCH": 0.0254, "MM": 1e-3}                 # coordinates
SYMBOL_UNIT = {"INCH": 25.4e-6, "MM": 1e-6}        # standard symbol sizes: mil or micron
OZ = 34.79e-6                                       # m of copper per ounce
DRILL_OPTIONS = ("plated", "non_plated", "via")     # the options of the .drill attribute, by index
NOTES_KEY = "HertzonNotes"                          # notes of the reader in the job file data


class OdbError(ValueError):
    pass


# ------------------------------------------------------------------------------------------------
# the job: an archive or a folder
# ------------------------------------------------------------------------------------------------
def _members(path: Path) -> dict[str, bytes]:
    """All files of an archive or folder, by their path inside it (lower case, '/')."""
    out: dict[str, bytes] = {}
    if path.is_dir():
        for q in path.rglob("*"):
            if q.is_file():
                out[q.relative_to(path).as_posix().lower()] = q.read_bytes()
        return out
    low = path.name.lower()
    if low.endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                if not n.endswith("/"):
                    out[n.replace("\\", "/").lower()] = z.read(n)
        return out
    if low.endswith((".tgz", ".tar.gz", ".tar", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")):
        with tarfile.open(path) as t:
            for m in t.getmembers():
                if m.isfile():
                    f = t.extractfile(m)
                    if f is not None:
                        out[m.name.replace("\\", "/").lower()] = f.read()
        return out
    raise OdbError(f"{path.name} is not an ODB++ archive (.tgz, .tar, .zip) or folder")


def _root(members: dict[str, bytes]) -> str | None:
    """The folder of the job inside the archive (the one that holds matrix/matrix), '' for the top."""
    hits = sorted((k[: -len("matrix/matrix")] for k in members if k.endswith("matrix/matrix")
                   and (k == "matrix/matrix" or k.endswith("/matrix/matrix"))), key=len)
    return hits[0] if hits else None


def is_odb(path) -> bool:
    """The path is an ODB++ job: a folder or an archive that holds matrix/matrix."""
    p = Path(path)
    try:
        if p.is_dir():
            return any(q.is_file() for q in (p / "matrix" / "matrix", *p.glob("*/matrix/matrix")))
        low = p.name.lower()
        if low.endswith(".zip"):
            with zipfile.ZipFile(p) as z:
                return any(n.replace("\\", "/").lower().endswith("matrix/matrix") for n in z.namelist())
        if low.endswith((".tgz", ".tar.gz", ".tar", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")):
            with tarfile.open(p) as t:
                return any(n.replace("\\", "/").lower().endswith("matrix/matrix") for n in t.getnames())
    except (OSError, zipfile.BadZipFile, tarfile.TarError):
        return False
    return False


def uncompress(data: bytes) -> bytes:
    """Unix 'compress' (.Z, LZW) as ODB++ uses it for large files."""
    if len(data) < 3 or data[:2] != b"\x1f\x9d":
        raise OdbError("not a compressed (.Z) file")
    maxbits = data[2] & 0x1F
    block = bool(data[2] & 0x80)
    out = bytearray()
    table: list[bytes] = [bytes([i]) for i in range(256)]
    if block:
        table.append(b"")                         # 256: CLEAR
    bits, pos, nbits = 9, 3 * 8, len(data) * 8
    prev: bytes | None = None
    group_start = pos                             # codes come in groups of 8 of the same width
    while pos + bits <= nbits:
        byte = pos >> 3
        chunk = int.from_bytes(data[byte:byte + 4].ljust(4, b"\0"), "little")
        code = (chunk >> (pos & 7)) & ((1 << bits) - 1)
        pos += bits
        if block and code == 256:
            table = table[:257]
            # the rest of the group of 8 codes is padding
            used = (pos - group_start) // bits
            pos += ((8 - used % 8) % 8) * bits
            bits, prev, group_start = 9, None, pos
            continue
        if code < len(table):
            entry = table[code]
        elif code == len(table) and prev is not None:
            entry = prev + prev[:1]
        else:
            raise OdbError("damaged compressed file")
        out += entry
        if prev is not None and len(table) < (1 << maxbits):
            table.append(prev + entry[:1])
        prev = entry
        if len(table) >= (1 << bits) and bits < maxbits:
            used = (pos - group_start) // bits
            pos += ((8 - used % 8) % 8) * bits
            bits += 1
            group_start = pos
    return bytes(out)


class Job:
    """The files of one ODB++ job."""

    def __init__(self, path):
        self.path = Path(path)
        members = _members(self.path)
        root = _root(members)
        if root is None:
            raise OdbError(f"{self.path.name} holds no matrix/matrix: not an ODB++ job")
        self.files = {k[len(root):]: v for k, v in members.items() if k.startswith(root)}
        self.name = (PurePosixPath(root.rstrip("/")).name if root.strip("/") else
                     re.sub(r"(\.tar)?\.(tgz|gz|zip|tar|bz2|tbz2|xz|txz)$", "", self.path.name, flags=re.IGNORECASE))

    def text(self, rel: str) -> str | None:
        """A file as text; its compressed form (name.z) is read when only that exists."""
        rel = rel.lower()
        data = self.files.get(rel)
        if data is None and (rel + ".z") in self.files:
            data = uncompress(self.files[rel + ".z"])
        elif data is None and (rel + ".gz") in self.files:
            import gzip
            data = gzip.decompress(self.files[rel + ".gz"])
        return None if data is None else data.decode("utf-8", errors="replace")

    def has(self, rel: str) -> bool:
        rel = rel.lower()
        return any(k in self.files for k in (rel, rel + ".z", rel + ".gz"))

    def dirs(self, rel: str) -> list[str]:
        """The sub folders of a folder."""
        rel = rel.lower().rstrip("/") + "/"
        return sorted({k[len(rel):].split("/")[0] for k in self.files if k.startswith(rel) and "/" in k[len(rel):]})


# ------------------------------------------------------------------------------------------------
# structured text files (matrix, stephdr, attrlist, tools)
# ------------------------------------------------------------------------------------------------
def structured(text: str) -> tuple[dict[str, str], list[tuple[str, dict[str, str]]]]:
    """KEY=VALUE lines and NAME { ... } blocks: the top level values and the blocks in their order."""
    top: dict[str, str] = {}
    blocks: list[tuple[str, dict[str, str]]] = []
    cur: dict[str, str] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([A-Za-z_][\w.-]*)\s*\{$", line)
        if m:
            cur = {}
            blocks.append((m.group(1).upper(), cur))
            continue
        if line == "}":
            cur = None
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            (cur if cur is not None else top)[k.strip().upper()] = v.strip()
    return top, blocks


def attrlist(text: str | None) -> dict[str, str]:
    """An attrlist file: attribute name (lower case, with its dot) -> value; UNITS as 'units'."""
    out: dict[str, str] = {}
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        out["units" if k.upper() == "UNITS" else k.lower()] = v.strip()
    return out


@dataclass
class Layer:
    row: int
    name: str
    type: str
    context: str
    polarity: str = "POSITIVE"
    start: str = ""
    end: str = ""
    add_type: str = ""


def matrix(text: str) -> tuple[list[str], list[Layer]]:
    """The steps and the layers (in row order) of matrix/matrix."""
    _, blocks = structured(text)
    steps = [b.get("NAME", "") for n, b in sorted(((n, b) for n, b in blocks if n == "STEP"),
                                                   key=lambda nb: int(nb[1].get("COL", "0") or 0))]
    layers = []
    for n, b in blocks:
        if n != "LAYER":
            continue
        try:
            row = int(b.get("ROW", "0") or 0)
        except ValueError:
            row = 0
        layers.append(Layer(row, b.get("NAME", ""), b.get("TYPE", "").upper(), b.get("CONTEXT", "BOARD").upper(),
                            b.get("POLARITY", "POSITIVE").upper(), b.get("START_NAME", ""), b.get("END_NAME", ""),
                            b.get("ADD_TYPE", "").upper()))
    layers.sort(key=lambda L: L.row)
    return [s for s in steps if s], layers


# ------------------------------------------------------------------------------------------------
# symbols
# ------------------------------------------------------------------------------------------------
_N = r"(\d+\.?\d*|\.\d+)"


def _corners(spec: str) -> set[int]:
    """Corner numbers of a rounded or chamfered rectangle: 1 top right, 2 top left, 3 bottom left, 4 bottom
    right; none given: all."""
    got = {int(c) for c in spec if c in "1234"}
    return got or {1, 2, 3, 4}


def _rect(w: float, h: float, r: float = 0.0, kind: str = "", corners: set[int] | None = None,
          n: int = G.DEFAULT_SEGMENTS) -> Polygon:
    """A rectangle centred at the origin, with rounded ('r') or chamfered ('c') corners."""
    if r <= 0 or not kind:
        return box(-w / 2, -h / 2, w / 2, h / 2)
    r = min(r, w / 2, h / 2)
    corners = corners or {1, 2, 3, 4}
    pts: list[tuple[float, float]] = []
    # corner centres in the order 1 (top right), 2, 3, 4, counter-clockwise
    spec = [(1, (w / 2, h / 2), 0.0), (2, (-w / 2, h / 2), 90.0), (3, (-w / 2, -h / 2), 180.0),
            (4, (w / 2, -h / 2), 270.0)]
    k = max(2, n // 4)
    for num, (cx, cy), a0 in spec:
        if num not in corners:
            pts.append((cx, cy))
            continue
        sx, sy = (1 if cx > 0 else -1), (1 if cy > 0 else -1)
        if kind == "c":
            pts += [(cx, cy - sy * r), (cx - sx * r, cy)] if num in (1, 3) else [(cx - sx * r, cy), (cx, cy - sy * r)]
        else:
            ox, oy = cx - sx * r, cy - sy * r
            pts += [(ox + r * math.cos(math.radians(a0 + 90 * i / k)), oy + r * math.sin(math.radians(a0 + 90 * i / k)))
                    for i in range(k + 1)]
    return Polygon(pts)


def _oval(w: float, h: float, n: int) -> Polygon:
    if abs(w - h) < 1e-15:
        return Point(0, 0).buffer(w / 2, quad_segs=max(2, n // 4))
    if w > h:
        return LineString([(-(w - h) / 2, 0), ((w - h) / 2, 0)]).buffer(h / 2, quad_segs=max(2, n // 4))
    return LineString([(0, -(h - w) / 2), (0, (h - w) / 2)]).buffer(w / 2, quad_segs=max(2, n // 4))


def _disc(d: float, n: int) -> Polygon:
    return Point(0, 0).buffer(d / 2, quad_segs=max(2, n // 4)) if d > 0 else Polygon()


def _spokes(shape: BaseGeometry, angle: float, num: int, gap: float, reach: float) -> BaseGeometry:
    """A thermal: the ring minus NUM gaps of width GAP, the first at ANGLE (degrees, counter-clockwise)."""
    if num <= 0 or gap <= 0:
        return shape
    cuts = []
    for k in range(num):
        a = math.radians(angle + 360.0 * k / num)
        cuts.append(LineString([(0, 0), (reach * math.cos(a), reach * math.sin(a))]).buffer(gap / 2, cap_style="flat"))
    return shape.difference(shapely.union_all(cuts))


def standard_symbol(name: str, scale: float, n: int) -> BaseGeometry | None:
    """The shape of a standard symbol at the origin, in metres (SCALE: metres per symbol unit); None if the name
    is not a standard symbol. A symbol that draws nothing (null) is an empty polygon."""
    s = name.lower()

    def nums(rx):
        m = re.fullmatch(rx, s)
        return [float(v) * scale for v in m.groups() if v is not None and re.fullmatch(_N, v)] if m else None

    if re.fullmatch(r"null\d*", s):
        return Polygon()
    if (v := nums(rf"r{_N}")) is not None:
        return _disc(v[0], n)
    if (v := nums(rf"s{_N}")) is not None:
        return _rect(v[0], v[0])
    m = re.fullmatch(rf"rect{_N}x{_N}(?:x(r|c){_N}(?:x(\d+))?)?", s)
    if m:
        w, h = float(m.group(1)) * scale, float(m.group(2)) * scale
        if m.group(3):
            return _rect(w, h, float(m.group(4)) * scale, m.group(3), _corners(m.group(5) or ""), n)
        return _rect(w, h)
    if (v := nums(rf"oval{_N}x{_N}")) is not None:
        return _oval(v[0], v[1], n)
    if (v := nums(rf"di{_N}x{_N}")) is not None:
        w, h = v
        return Polygon([(0, h / 2), (-w / 2, 0), (0, -h / 2), (w / 2, 0)])
    if (v := nums(rf"oct{_N}x{_N}x{_N}")) is not None:
        return _rect(v[0], v[1], v[2], "c")
    if (v := nums(rf"donut_r{_N}x{_N}")) is not None:
        return _disc(v[0], n).difference(_disc(v[1], n))
    if (v := nums(rf"donut_s{_N}x{_N}")) is not None:
        return _rect(v[0], v[0]).difference(_rect(v[1], v[1]))
    if (v := nums(rf"donut_sr{_N}x{_N}")) is not None:
        return _rect(v[0], v[0]).difference(_disc(v[1], n))
    if (v := nums(rf"donut_rc{_N}x{_N}x{_N}")) is not None:
        w, h, lw = v
        return _rect(w, h).difference(_rect(w - 2 * lw, h - 2 * lw))
    if (v := nums(rf"donut_o{_N}x{_N}x{_N}")) is not None:
        w, h, lw = v
        return _oval(w, h, n).difference(_oval(w - 2 * lw, h - 2 * lw, n))
    if (v := nums(rf"hex_l{_N}x{_N}x{_N}")) is not None:
        w, h, r = v
        return Polygon([(-w / 2, 0), (-w / 2 + r, -h / 2), (w / 2 - r, -h / 2), (w / 2, 0), (w / 2 - r, h / 2),
                        (-w / 2 + r, h / 2)])
    if (v := nums(rf"hex_s{_N}x{_N}x{_N}")) is not None:
        w, h, r = v
        return Polygon([(0, -h / 2), (w / 2, -h / 2 + r), (w / 2, h / 2 - r), (0, h / 2), (-w / 2, h / 2 - r),
                        (-w / 2, -h / 2 + r)])
    if (v := nums(rf"tri{_N}x{_N}")) is not None:
        b, h = v
        return Polygon([(-b / 2, -h / 2), (b / 2, -h / 2), (0, h / 2)])
    if (v := nums(rf"oval_h{_N}x{_N}")) is not None:
        w, h = v                                  # straight on the left, round on the right
        r = min(h / 2, w)
        return box(-w / 2, -h / 2, w / 2 - r, h / 2).union(
            Point(w / 2 - r, 0).buffer(r, quad_segs=max(2, n // 4)).intersection(box(w / 2 - r, -h / 2, w / 2, h / 2)))
    if (v := nums(rf"el{_N}x{_N}")) is not None:
        return affinity.scale(_disc(1.0, n), v[0], v[1], origin=(0, 0))
    if (v := nums(rf"bfr{_N}")) is not None:
        d = v[0]
        return _disc(d, n).intersection(box(0, 0, d, d).union(box(-d, -d, 0, 0)))
    if (v := nums(rf"bfs{_N}")) is not None:
        d = v[0]
        return box(0, 0, d / 2, d / 2).union(box(-d / 2, -d / 2, 0, 0))
    # thermals: outer x inner x angle x spokes x gap (the angle and the count are not scaled)
    m = re.fullmatch(rf"(thr|ths|s_ths|s_tho|s_thr|sr_ths){_N}x{_N}x{_N}x(\d+)x{_N}", s)
    if m:
        kind = m.group(1)
        od, idd, gap = float(m.group(2)) * scale, float(m.group(3)) * scale, float(m.group(6)) * scale
        ang, num = float(m.group(4)), int(m.group(5))
        outer = _rect(od, od) if kind.startswith("s") else _disc(od, n)
        inner = _disc(idd, n) if kind in ("thr", "ths", "sr_ths", "s_thr") else _rect(idd, idd)
        return _spokes(outer.difference(inner), ang, num, gap, od)
    m = re.fullmatch(rf"(rc_ths|rc_tho){_N}x{_N}x{_N}x(\d+)x{_N}x{_N}", s)
    if m:
        w, h = float(m.group(2)) * scale, float(m.group(3)) * scale
        ang, num = float(m.group(4)), int(m.group(5))
        gap, air = float(m.group(6)) * scale, float(m.group(7)) * scale
        return _spokes(_rect(w, h).difference(_rect(w - 2 * air, h - 2 * air)), ang, num, gap, max(w, h))
    return None


def symbol_width(name: str, scale: float) -> tuple[float, str] | None:
    """Width of a line drawn with a symbol and its end style: round (r), square (s) or None."""
    s = name.lower()
    m = re.fullmatch(rf"(r|s){_N}", s)
    if m:
        return float(m.group(2)) * scale, m.group(1)
    return None


# ------------------------------------------------------------------------------------------------
# features files
# ------------------------------------------------------------------------------------------------
@dataclass
class Features:
    geometry: BaseGeometry
    unit: str
    pads: list[tuple[float, float, str, dict]] = field(default_factory=list)   # x, y (m), symbol, attributes
    lines: list[tuple[float, float, float, float, str, dict]] = field(default_factory=list)
    messages: list[G.Msg] = field(default_factory=list)
    texts: int = 0
    line_width: float = 0.0


def _attrs(tail: str, names: dict[int, str], strings: dict[int, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in tail.split(","):
        part = part.strip()
        if not part:
            continue
        k, _, v = part.partition("=")
        try:
            name = names.get(int(k), k)
        except ValueError:
            name = k
        if v and name and v.isdigit() and name.lower() in (".string", ".net_name") and int(v) in strings:
            v = strings[int(v)]
        out[name.lower()] = v
    return out


class _Reader:
    def __init__(self, job: Job | None, segments: int, symbol_cache: dict):
        self.job = job
        self.n = segments
        self.cache = symbol_cache

    def symbol(self, name: str, unit: str, msgs: list[G.Msg]) -> BaseGeometry | None:
        """A symbol at the origin in metres."""
        key = (name.lower(), unit)
        if key in self.cache:
            return self.cache[key]
        shape = standard_symbol(name, SYMBOL_UNIT[unit], self.n)
        if shape is None and self.job is not None:
            text = self.job.text(f"symbols/{name}/features")
            if text is not None:
                shape = self.features(text).geometry
        if shape is None:
            msgs.append(G.Msg("warning", f"Symbol '{name}' is unknown: its features are left out."))
        self.cache[key] = shape
        return shape

    def features(self, text: str) -> Features:
        """Read a features file: the copper it draws (metres) and its pads and lines with their attributes."""
        unit = "INCH"
        msgs: list[G.Msg] = []
        syms: dict[int, tuple[str, str]] = {}
        names: dict[int, str] = {}
        strings: dict[int, str] = {}
        out = Features(shapely.geometry.Polygon(), unit)
        drawn: BaseGeometry = Polygon()
        batch: list[BaseGeometry] = []
        batch_pol = "P"
        widths: dict[float, int] = {}
        surface: list[tuple[str, list[tuple[float, float]]]] | None = None
        surf_pol = "P"
        contour: list[tuple[float, float]] | None = None
        kind = "I"

        def flush():
            nonlocal drawn, batch
            if batch:
                g = shapely.union_all([b for b in batch if not b.is_empty]) if len(batch) > 1 else batch[0]
                g = G._clean(g) if not g.is_valid else g
                drawn = drawn.union(g) if batch_pol == "P" else drawn.difference(g)
                batch = []

        def add(g: BaseGeometry, pol: str):
            nonlocal batch_pol
            if g is None or g.is_empty:
                return
            if pol != batch_pol:
                flush()
                batch_pol = pol
            batch.append(g)

        def u() -> float:
            return UNIT[unit]

        def sym(num: int) -> tuple[str, str]:
            name, su = syms.get(num, ("", ""))
            return name, su or unit

        def surface_geometry(contours):
            polys: list[Polygon] = []
            for k, pts in contours:
                if len(pts) < 3:
                    continue
                ring = Polygon(pts)
                if not ring.is_valid:
                    ring = shapely.make_valid(ring)
                if k == "I":
                    polys.append(ring)
                elif polys:
                    polys[-1] = polys[-1].difference(ring)
            return shapely.union_all(polys) if polys else Polygon()

        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            head, _, tail = line.partition(";")
            tok = head.split()
            t0 = tok[0].upper()
            try:
                if t0.startswith("UNITS=") or (t0 == "U" and len(tok) > 1):
                    v = (t0.split("=", 1)[1] if "=" in t0 else tok[1]).upper()
                    unit = "MM" if v.startswith("MM") else "INCH"
                    out.unit = unit
                elif t0.startswith("$") and t0[1:].isdigit():
                    su = tok[2].upper() if len(tok) > 2 and tok[2].upper() in ("I", "M") else ""
                    syms[int(t0[1:])] = (tok[1], {"I": "INCH", "M": "MM"}.get(su, ""))
                elif t0.startswith("@") and t0[1:].isdigit():
                    names[int(t0[1:])] = tok[1]
                elif t0.startswith("&") and t0[1:].isdigit():
                    strings[int(t0[1:])] = head.split(None, 1)[1] if len(tok) > 1 else ""
                elif t0 == "P":
                    x, y = float(tok[1]) * u(), float(tok[2]) * u()
                    if tok[3] == "-1":                     # special pad: symbol, resize factor
                        num, resize, rest = int(tok[4]), float(tok[5]), tok[6:]
                    else:
                        num, resize, rest = int(tok[3]), 1.0, tok[4:]
                    pol = rest[0].upper()
                    orient = int(rest[2]) if len(rest) > 2 else 0
                    rot, mirror = 0.0, False
                    if orient >= 8:
                        rot, mirror = float(rest[3]) if len(rest) > 3 else 0.0, orient == 9
                    else:
                        rot, mirror = 90.0 * (orient % 4), orient >= 4
                    name, su = sym(num)
                    shape = self.symbol(name, su, msgs)
                    if shape is not None and not shape.is_empty:
                        g = shape
                        if resize != 1.0:
                            g = affinity.scale(g, resize, resize, origin=(0, 0))
                        if mirror:
                            g = affinity.scale(g, -1, 1, origin=(0, 0))
                        if rot:
                            g = affinity.rotate(g, -rot, origin=(0, 0))      # ODB++ turns clockwise
                        add(affinity.translate(g, x, y), pol)
                    out.pads.append((x, y, name, _attrs(tail, names, strings)))
                elif t0 == "L":
                    xs, ys, xe, ye = (float(v) * u() for v in tok[1:5])
                    name, su = sym(int(tok[5]))
                    pol = tok[6].upper()
                    out.lines.append((xs, ys, xe, ye, name, _attrs(tail, names, strings)))
                    add(self._stroke([(xs, ys), (xe, ye)], name, su, msgs, widths), pol)
                elif t0 == "A":
                    xs, ys, xe, ye, xc, yc = (float(v) * u() for v in tok[1:7])
                    name, su = sym(int(tok[7]))
                    pol = tok[8].upper()
                    cw = tok[10].upper() == "Y" if len(tok) > 10 else False
                    pts = [(xs, ys)] + G._arc_points((xs, ys), (xe, ye), (xc, yc), not cw, self.n)
                    add(self._stroke(pts, name, su, msgs, widths), pol)
                elif t0 == "S":
                    surface, surf_pol, contour = [], tok[1].upper(), None
                elif t0 == "OB" and surface is not None:
                    contour = [(float(tok[1]) * u(), float(tok[2]) * u())]
                    kind = tok[3].upper() if len(tok) > 3 else "I"
                elif t0 == "OS" and contour is not None:
                    contour.append((float(tok[1]) * u(), float(tok[2]) * u()))
                elif t0 == "OC" and contour is not None:
                    xe, ye, xc, yc = (float(v) * u() for v in tok[1:5])
                    cw = tok[5].upper() == "Y" if len(tok) > 5 else False
                    contour += G._arc_points(contour[-1], (xe, ye), (xc, yc), not cw, self.n)
                elif t0 == "OE" and contour is not None and surface is not None:
                    surface.append((kind, contour))
                    contour = None
                elif t0 == "SE" and surface is not None:
                    add(surface_geometry(surface), surf_pol)
                    surface = None
                elif t0 in ("T", "B"):
                    out.texts += 1
            except (IndexError, ValueError) as e:
                msgs.append(G.Msg("warning", f"Line not understood ({e}): {line[:80]}"))
        flush()
        out.geometry = G._clean(drawn) if not drawn.is_empty else drawn
        out.messages = msgs
        if widths:
            out.line_width = max(widths, key=widths.get)
        return out

    def _stroke(self, pts, name: str, unit: str, msgs: list[G.Msg], widths: dict) -> BaseGeometry:
        w = symbol_width(name, SYMBOL_UNIT[unit])
        if w is None:
            shape = self.symbol(name, unit, msgs)
            if shape is None or shape.is_empty:
                return Polygon()
            # another symbol drawn along a line: the area it sweeps, approximated by its width across
            x0, y0, x1, y1 = shape.bounds
            w = (max(x1 - x0, y1 - y0), "r")
            msgs.append(G.Msg("info", f"Line drawn with symbol '{name}': taken as a round line of its size."))
        width, end = w
        widths[round(width, 12)] = widths.get(round(width, 12), 0) + 1
        if width <= 0:
            return Polygon()
        ls = LineString(pts) if len(pts) > 1 and any(p != pts[0] for p in pts[1:]) else None
        if ls is None:
            return _disc(width, self.n) if end == "r" else _rect(width, width)
        g = ls.buffer(width / 2, quad_segs=max(2, self.n // 4), cap_style="round" if end == "r" else "square",
                      join_style="round" if end == "r" else "mitre")
        return g


# ------------------------------------------------------------------------------------------------
# stackup
# ------------------------------------------------------------------------------------------------
def _length(v: str, unit: str) -> float | None:
    """A length of an attribute in mm: a number with a unit (mm, mil, um, in), else in the file's UNITS."""
    m = re.fullmatch(r"\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-zA-Z]*)\s*", v or "")
    if not m:
        return None
    x, u = float(m.group(1)), m.group(2).lower()
    f = {"mm": 1.0, "um": 1e-3, "mil": 0.0254, "mils": 0.0254, "in": 25.4, "inch": 25.4, "cm": 10.0}.get(u)
    if f is None:
        f = 25.4 if unit.upper().startswith("INCH") else 1.0
    return x * f


def _find(a: dict[str, str], *keys: str) -> str | None:
    for k in keys:
        for name, v in a.items():
            if name.lstrip(".") == k:
                return v
    return None


def _xml_stackup(text: str) -> list[dict]:
    """The layers of matrix/stackup.xml as job file entries (Type, Name, Thickness mm, DielectricConstant,
    LossTangent), in their order; an empty list when the file is not understood."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return []
    out = []
    for el in root.iter():
        a = {k.lower(): v for k, v in el.attrib.items()}
        if not a:
            continue
        typ = (a.get("type") or a.get("layertype") or a.get("layerorgroupname") or el.tag).lower()
        t = next((a[k] for k in ("thickness", "dielectricthickness", "copperthickness") if k in a), None)
        if t is None:
            continue
        kind = ("Copper" if any(w in typ for w in ("signal", "copper", "plane", "mixed", "conductor")) else
                "Dielectric" if any(w in typ for w in ("dielectric", "core", "prepreg", "laminate")) else "")
        if not kind:
            continue
        unit = a.get("units", a.get("unit", "MM"))
        e = {"Type": kind, "Name": a.get("name", a.get("layername", "")), "Thickness": _length(t, unit)}
        for src, dst in (("dielectricconstant", "DielectricConstant"), ("dk", "DielectricConstant"),
                         ("er", "DielectricConstant"), ("losstangent", "LossTangent"), ("df", "LossTangent")):
            if src in a:
                try:
                    e[dst] = float(a[src])
                except ValueError:
                    pass
        out.append(e)
    return out


def stackup_job(job: Job, step: str, layers: list[Layer], copper: list[Layer]) -> tuple[dict, list[str]]:
    """The stackup of the job as the data of a Gerber job file (thicknesses in mm)."""
    notes: list[str] = []
    misc = attrlist(job.text("misc/attrlist"))
    info_top, _ = structured(job.text("misc/info") or "")
    unit = misc.get("units") or info_top.get("UNITS", "INCH")
    board_t = _length(_find(misc, "board_thickness") or "", unit)
    entries: list[dict] = []
    xml = job.text("matrix/stackup.xml")
    if xml:
        entries = _xml_stackup(xml)
        if entries and sum(e["Type"] == "Copper" for e in entries) != len(copper):
            notes.append("matrix/stackup.xml does not list the copper layers of the matrix; the matrix is used.")
            entries = []
    if not entries:
        first = min((L.row for L in copper), default=0)
        last = max((L.row for L in copper), default=0)
        for L in layers:
            if L.context != "BOARD" or not first <= L.row <= last:
                continue
            if L.type not in COPPER_TYPES and L.type != "DIELECTRIC":
                continue
            a = attrlist(job.text(f"steps/{step}/layers/{L.name}/attrlist"))
            lu = a.get("units", unit)
            e: dict = {"Type": "Copper" if L.type in COPPER_TYPES else "Dielectric", "Name": L.name}
            t = _length(_find(a, "layer_thickness", "thickness", "dielectric_thickness", "copper_thickness") or "", lu)
            if t is None and e["Type"] == "Copper":
                w = _find(a, "copper_weight")
                try:
                    t = float(w) * OZ * 1e3 if w else None
                except ValueError:
                    t = None
            if t:
                e["Thickness"] = t
            for keys, dst in ((("dielectric_constant", "dk", "er"), "DielectricConstant"),
                              (("loss_tangent", "df", "dissipation_factor"), "LossTangent")):
                v = _find(a, *keys)
                try:
                    if v is not None:
                        e[dst] = float(v)
                except ValueError:
                    pass
            entries.append(e)
        # copper layers next to each other: no dielectric layer in the matrix between them
        fixed: list[dict] = []
        for e in entries:
            if fixed and fixed[-1]["Type"] == "Copper" and e["Type"] == "Copper":
                fixed.append({"Type": "Dielectric", "Name": f"Dielectric {len(fixed)}"})
            fixed.append(e)
        entries = fixed
        if not any(e["Type"] == "Dielectric" and e.get("Thickness") for e in entries):
            entries = []                         # nothing about the dielectrics: a usual stack is assumed
            notes.append("The ODB++ job states no layer thicknesses: a usual stack is assumed. Check it in the "
                         "stackup editor.")
    data = {"Header": {"GenerationSoftware": {"Vendor": "ODB++", "Application": job.name}},
            "GeneralSpecs": {"LayerNumber": len(copper), **({"BoardThickness": board_t} if board_t else {})},
            "FilesAttributes": []}
    if entries:
        data["MaterialStackup"] = entries
    return data, notes


# ------------------------------------------------------------------------------------------------
# the job as import files
# ------------------------------------------------------------------------------------------------
def _step(job: Job, steps: list[str]) -> str:
    """The board step: 'pcb' or a step without step-repeat (a panel repeats the board), else the first."""
    have = [s for s in steps if job.has(f"steps/{s}/stephdr") or job.dirs(f"steps/{s}")] or job.dirs("steps")
    if not have:
        raise OdbError("The ODB++ job has no step")
    for s in have:
        if s.lower() in ("pcb", "board", "pcb1"):
            return s
    for s in have:
        _, blocks = structured(job.text(f"steps/{s}/stephdr") or "")
        if not any(n == "STEP-REPEAT" for n, _ in blocks):
            return s
    return have[0]


def _plated(attrs: dict, tools: dict[str, str], layer: Layer) -> bool:
    v = attrs.get(".drill")
    if v is not None:
        if v.isdigit():
            v = DRILL_OPTIONS[int(v)] if int(v) < len(DRILL_OPTIONS) else "plated"
        return v.lower() != "non_plated"
    if tools:
        kinds = set(tools.values())
        if kinds == {"NON_PLATED"}:
            return False
        if "NON_PLATED" not in kinds:
            return True
    return not re.search(r"npth|non[_-]?plated|unplated", layer.name, re.IGNORECASE)


def load(path, segments: int = G.DEFAULT_SEGMENTS):
    """The import files of an ODB++ job: (files, job file data, name), as :func:`board.load` returns them."""
    from . import board as B
    job = Job(path)
    text = job.text("matrix/matrix")
    steps, layers = matrix(text or "")
    step = _step(job, steps)
    board_layers = [L for L in layers if L.context == "BOARD"]
    copper = [L for L in board_layers if L.type in COPPER_TYPES]
    number = {L.name.lower(): k + 1 for k, L in enumerate(copper)}
    reader = _Reader(job, segments, {})
    files: list[B.SourceFile] = []

    prof_text = job.text(f"steps/{step}/profile")
    profile: BaseGeometry | None = None
    if prof_text:
        fe = reader.features(prof_text)
        img = G.Image(fe.geometry, {".FileFunction": ["Profile"]}, messages=fe.messages, unit=fe.unit)
        img.filled_outline = True
        profile = fe.geometry
        files.append(B.SourceFile(f"{job.name}/profile", "", B.PROFILE, how="ODB++ step profile", image=img))

    for L in board_layers:
        rel = f"steps/{step}/layers/{L.name}/features"
        label = f"{job.name}/{L.name}"
        if L.type in COPPER_TYPES or L.type in ("DRILL", "ROUT"):
            t = job.text(rel)
            if t is None:
                if L.type in COPPER_TYPES:
                    files.append(B.SourceFile(label, "", B.OTHER, error="the layer has no features file"))
                continue
            fe = reader.features(t)
        if L.type in COPPER_TYPES:
            k = number[L.name.lower()]
            side = "Top" if k == 1 else ("Bot" if k == len(copper) else "Inr")
            geo = fe.geometry
            msgs = list(fe.messages)
            if L.polarity == "NEGATIVE":
                if profile is not None and not profile.is_empty:
                    geo = G._clean(profile.difference(geo))
                    msgs.append(G.Msg("info", "Negative layer (plane): the board shape minus its features."))
                else:
                    msgs.append(G.Msg("warning", "Negative layer without a board profile: its features are taken "
                                                 "as copper."))
            if fe.texts:
                msgs.append(G.Msg("warning", f"{fe.texts} text or barcode features on this copper layer are not "
                                             "loaded."))
            img = G.Image(geo, {".FileFunction": ["Copper", f"L{k}", side]}, messages=msgs, unit=fe.unit,
                          line_width=fe.line_width)
            files.append(B.SourceFile(label, "", B.COPPER, k, side, f"ODB++ layer {L.type.lower()}", image=img))
        elif L.type in ("DRILL", "ROUT"):
            _, tblocks = structured(job.text(f"steps/{step}/layers/{L.name}/tools") or "")
            tools = {b.get("NUM", str(i)): b.get("TYPE", "").upper() for i, (n, b) in enumerate(tblocks) if n == "TOOLS"}
            holes: list[E.Hole] = []
            unit_scale = SYMBOL_UNIT[fe.unit]
            for x, y, name, a in fe.pads:
                d = symbol_width(name, unit_scale)
                if d is None or d[1] != "r":
                    continue
                holes.append(E.Hole(x, y, d[0], _plated(a, tools, L), tool=name))
            for xs, ys, xe, ye, name, a in fe.lines:
                d = symbol_width(name, unit_scale)
                if d is None:
                    continue
                holes.append(E.Hole(xs, ys, d[0], _plated(a, tools, L), xe, ye, tool=name))
            if L.type == "ROUT" and not holes:
                continue
            span = None
            if L.start.lower() in number and L.end.lower() in number:
                a, b = sorted((number[L.start.lower()], number[L.end.lower()]))
                span = (a, b)
            dr = E.Drill(holes, span, ["Plated" if all(h.plated for h in holes) else "Mixed"], fe.messages,
                         plated_known=True)
            files.append(B.SourceFile(label, "", B.DRILL, how=f"ODB++ {L.type.lower()} layer"
                                      + (f" L{span[0]}-L{span[1]}" if span else ""), drill=dr))
        else:
            kind = NOT_SIMULATED_TYPES.get(L.type, B.OTHER)
            if L.type == "DIELECTRIC":
                continue
            files.append(B.SourceFile(label, "", kind, how=f"ODB++ layer {L.type.lower() or '?'} (not simulated)"))
    data, notes = stackup_job(job, step, layers, copper)
    if notes:
        data[NOTES_KEY] = notes
    return files, data, f"{job.name} (ODB++)"
