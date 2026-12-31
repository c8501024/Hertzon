"""ODB++ reader: copper with its nets, pads of the parts, holes, board shape and stackup from one job.

A job is a folder tree, usually packed (.tgz, .tar.gz, .tar, .zip). Read are

* ``matrix/matrix``: the layers of the board from top to bottom, what each one is and what the drills connect;
* ``steps/<step>/profile``: the board shape with its cut-outs;
* ``steps/<step>/layers/<layer>/features``: lines, arcs, pads and surfaces with the standard symbols and those of
  the job (``symbols/<name>``), positive and negative;
* ``steps/<step>/eda/data`` and ``layers/comp_+_top|bot/components``: which feature has which net and belongs to which
  pin of which part;
* the ``attrlist`` of the layers, and where it says nothing ``matrix/stackup.xml``: thickness, permittivity and loss
  tangent of the stack.

Files packed one by one with Unix compress (``features.Z``) are opened. The result is the same as for a KiCad board
(:mod:`.kicad`): source files in metres, X to the right, Y up, seen from the top. What is not read becomes a message.
"""
from __future__ import annotations

import math
import re
import tarfile
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, Polygon, box
from shapely.geometry.base import BaseGeometry

from . import excellon as E
from . import gerber as G
from . import kicad as K
from . import ports as P

HOW = "ODB++ job"
JOB_KEY = "OdbBoard"
ARCHIVES = (".tgz", ".tar.gz", ".tar", ".zip")
UNIT = {"MM": 1e-3, "INCH": 25.4e-3}              # coordinates; symbol sizes are a thousandth of it
COPPER_TYPES = ("SIGNAL", "POWER_GROUND", "MIXED")
NO_NET_NAMES = ("", "$NONE$")
MIN_HOLE = 1e-6                                   # m: a smaller drill is reported
OZ = 34.8e-6                                      # m: copper of one ounce per square foot


NO_JOB = "no ODB++ job: there is no matrix/matrix in it"


class OdbError(ValueError):
    pass


# ------------------------------------------------------------------------------------------------
# the files of a job
# ------------------------------------------------------------------------------------------------
def uncompress(data: bytes) -> bytes:
    """The content of a file packed with Unix compress (.Z, LZW with codes of up to 16 bits)."""
    if data[:2] != b"\x1f\x9d" or len(data) < 3:
        raise OdbError("not a file of Unix compress (.Z)")
    top, block = data[2] & 0x1F, bool(data[2] & 0x80)
    if not 10 <= top <= 16:
        raise OdbError(f"a .Z file with codes of {top} bits cannot be read")
    table = [bytes([k]) for k in range(256)] + ([b""] if block else [])
    first = len(table)
    out, last = [], b""
    width, pos, start, end = 9, 0, 0, (len(data) - 3) * 8
    body = data[3:]
    while pos + width <= end:
        byte, shift = divmod(pos, 8)
        code = (int.from_bytes(body[byte:byte + 4], "little") >> shift) & ((1 << width) - 1)
        pos += width
        if block and code == 256:
            del table[first:]
            last, wider = b"", 9
        else:
            if code < len(table):
                s = table[code]
            elif code == len(table) and last:
                s = last + last[:1]
            else:
                raise OdbError("a .Z file is damaged")
            out.append(s)
            if last and len(table) < 1 << top:
                table.append(last + s[:1])
            last = s
            # the writer is one entry ahead of the reader
            wider = width + 1 if len(table) >= 1 << width and width < top else width
        if wider != width or code == 256 and block:            # codes come in groups of eight, the rest is filled up
            group = 8 * width
            pos = start + -(-(pos - start) // group) * group
            width, start = wider, pos
    return b"".join(out)


class Job:
    """The files of a job by their path in it; upper and lower case are the same."""

    def __init__(self, name: str, names: list[str], read):
        self.name, self._read = name, read
        root = _root(names)
        if root is None:
            raise OdbError(NO_JOB)
        self._files = {n.replace("\\", "/")[len(root):].lower(): n for n in names if n.replace("\\", "/").startswith(root)}

    def text(self, path: str) -> str | None:
        """The text of a file, None when the job does not have it."""
        path = path.lower()
        if path in self._files:
            data = self._read(self._files[path])
        elif path + ".z" in self._files:
            data = uncompress(self._read(self._files[path + ".z"]))
        else:
            return None
        return data.decode("utf-8", errors="replace")

    def folders(self, path: str) -> list[str]:
        path = path.lower().rstrip("/") + "/"
        return sorted({n[len(path):].split("/")[0] for n in self._files if n.startswith(path) and "/" in n[len(path):]})


def _root(names: list[str]) -> str | None:
    """The folder of the job in an archive or a folder: where matrix/matrix is ("" at the top)."""
    found = [m.group(1) for n in names for m in [re.fullmatch(r"((?:.*/)?)matrix/matrix(?:\.z)?", n.replace("\\", "/"), re.I)]
             if m and "__MACOSX" not in n]
    return min(found, key=len) if found else None


def is_archive(path: Path) -> bool:
    return path.name.lower().endswith(ARCHIVES)


def open_job(path) -> Job:
    """The ODB++ job in a folder or an archive."""
    path = Path(path)
    if path.is_dir():
        root = _job_folder(path)
        if root is None:
            raise OdbError(NO_JOB)
        names = [q.relative_to(root).as_posix() for q in root.rglob("*") if q.is_file()]
        return Job(root.name, names, lambda n: (root / n).read_bytes())
    if path.name.lower().endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            data = {n: z.read(n) for n in z.namelist() if _needed(n)}
    else:
        try:
            with tarfile.open(path) as t:
                data = {m.name: t.extractfile(m).read() for m in t if m.isfile() and _needed(m.name)}
        except (tarfile.TarError, EOFError, OSError) as e:
            raise OdbError(f"the archive cannot be opened: {e}") from None
    return Job(path.name, list(data), data.__getitem__)


def is_job(path) -> bool:
    """Whether the path is an ODB++ job. A broken archive is none: reading it as a file says what is wrong."""
    path = Path(path)
    try:
        if path.is_dir():
            return _job_folder(path) is not None
        if path.name.lower().endswith(".zip"):
            with zipfile.ZipFile(path) as z:
                return _root(z.namelist()) is not None
        # the matrix can be the last file of a tar archive, and nothing else of the import comes as one
        return is_archive(path)
    except (OSError, zipfile.BadZipFile):
        return False


def _job_folder(path: Path) -> Path | None:
    """The folder of the job: the path itself or the one folder in it that the job was unpacked into."""
    def has_matrix(d: Path) -> bool:
        return any(q.is_dir() and q.name.lower() == "matrix" and _root([f"matrix/{f.name}" for f in q.iterdir()]) is not None
                   for q in d.iterdir())
    return next((d for d in [path, *sorted(q for q in path.iterdir() if q.is_dir())] if has_matrix(d)), None)


def _needed(name: str) -> bool:
    """Files the reader looks at (a job also holds netlists, reports, fonts and the input files of the CAM tool)."""
    return bool(re.search(r"(^|/)(matrix/(matrix|stackup\.xml)|misc/(info|attrlist)|profile|stephdr|attrlist|features|tools|components|"
                          r"eda/data)(\.z)?$", name.replace("\\", "/"), re.I))


# ------------------------------------------------------------------------------------------------
# structured text: KEY=VALUE lines and NAME { ... } blocks
# ------------------------------------------------------------------------------------------------
def structured(text: str) -> tuple[dict[str, str], list[tuple[str, dict[str, str]]]]:
    """The values outside of blocks and the blocks with their values; keys in upper case."""
    head: dict[str, str] = {}
    blocks: list[tuple[str, dict[str, str]]] = []
    cur, name = head, ""
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        if s.endswith("{") and "=" not in s:
            cur = {}
            blocks.append((s[:-1].strip().upper(), cur))
        elif s == "{":
            cur = {}
            blocks.append((name, cur))
        elif s == "}":
            cur = head
        elif "=" in s:
            k, v = s.split("=", 1)
            cur[k.strip().upper()] = v.strip()
        else:
            name = s.upper()
    return head, blocks


def _unit(word: str | None, default: float = UNIT["INCH"]) -> float:
    w = (word or "").strip().upper()
    return UNIT["MM"] if w.startswith("MM") else UNIT["INCH"] if w.startswith("IN") else default


def _number(s: str | None) -> float | None:
    try:
        v = float(s)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


# ------------------------------------------------------------------------------------------------
# symbols
# ------------------------------------------------------------------------------------------------
_SYMBOL = re.compile(r"([a-z_]+?)((?:\d+\.?\d*|\.\d+)(?:x(?:x?[rc]?(?:\d+\.?\d*|\.\d+)))*)", re.I)
_CORNERS = {"1": "top_right", "2": "top_left", "3": "bottom_left", "4": "bottom_right"}


def _rectangle(w: float, h: float, r: float = 0.0, corners: str = "1234", cut: bool = False, n: int = 48) -> Polygon:
    """Rectangle about the origin with rounded or cut corners (1 upper right, then counter-clockwise)."""
    r = min(r, w / 2, h / 2)
    if r <= 0:
        return box(-w / 2, -h / 2, w / 2, h / 2)
    worked = {_CORNERS[c] for c in corners if c in _CORNERS}
    g = K._corners({"center_nm": (0, 0), "width_nm": w, "height_nm": h},
                   lambda c: ("cut" if cut else "round", r if c in worked else 0.0), n)
    return affinity.scale(g, 1, -1, origin=(0, 0))                       # K counts Y down


def _stadium(w: float, h: float, n: int) -> BaseGeometry:
    d = (abs(w - h)) / 2
    a = (d, 0.0) if w >= h else (0.0, d)
    return K._stadium((-a[0], -a[1]), a, min(w, h) / 2, n)


def _spokes(g: BaseGeometry, angle: float, number: float, gap: float, size: float) -> BaseGeometry:
    """g without the gaps of a thermal: number of them, the first one at the angle (degrees)."""
    k = int(round(number))
    if k < 1 or gap <= 0:
        return g
    bar = box(0, -gap / 2, 2 * size, gap / 2)
    return g.difference(shapely.union_all([affinity.rotate(bar, angle + 360 * i / k, origin=(0, 0)) for i in range(k)]))


def standard_symbol(name: str, n: int) -> BaseGeometry | None:
    """The shape of a standard symbol about the origin in its own unit (mil or µm), None for another name."""
    m = _SYMBOL.fullmatch(name.strip())
    if not m:
        return None
    kind = m.group(1).lower()
    words = re.findall(r"([rc]?)(\d+\.?\d*|\.\d+)", m.group(2).lower())
    p = [float(v) for _, v in words]
    corner = next((k for k, (c, _) in enumerate(words) if c), None)      # position of the corner radius (xr, xc)
    if corner is not None and kind in ("rect", "donut_s", "donut_rc", "s_ths", "rc_ths"):
        worked = {"r": p[corner], "corners": words[corner + 1][1] if corner + 1 < len(words) else "1234",
                  "cut": words[corner][0] == "c", "n": n}
        p = p[:corner]
    else:
        worked = {"n": n}

    def circle(d: float) -> Polygon:
        return G._circle(0, 0, d, n)
    try:
        if kind == "r":
            return circle(p[0])
        if kind == "s":
            return _rectangle(p[0], p[0])
        if kind == "rect":
            return _rectangle(p[0], p[1], **worked)
        if kind == "oval":
            return _stadium(p[0], p[1], n)
        if kind == "di":
            return Polygon([(p[0] / 2, 0), (0, p[1] / 2), (-p[0] / 2, 0), (0, -p[1] / 2)])
        if kind == "oct":
            return _rectangle(p[0], p[1], p[2], cut=True)
        if kind == "donut_r":
            return circle(p[0]).difference(circle(p[1]))
        if kind == "donut_s":
            inner = dict(worked, r=max(0.0, worked.get("r", 0.0) - (p[0] - p[1]) / 2))
            return _rectangle(p[0], p[0], **worked).difference(_rectangle(p[1], p[1], **inner))
        if kind == "donut_sr":
            return _rectangle(p[0], p[0]).difference(circle(p[1]))
        if kind == "donut_rc":
            inner = dict(worked, r=max(0.0, worked.get("r", 0.0) - p[2]))
            return _rectangle(p[0], p[1], **worked).difference(_rectangle(p[0] - 2 * p[2], p[1] - 2 * p[2], **inner))
        if kind == "donut_o":
            return _stadium(p[0], p[1], n).difference(_stadium(p[0] - 2 * p[2], p[1] - 2 * p[2], n))
        if kind in ("hex_l", "hex_s"):
            w, h, r = p[:3] if kind == "hex_l" else (p[1], p[0], p[2])
            q = [(w / 2, 0), (w / 2 - r, h / 2), (r - w / 2, h / 2), (-w / 2, 0), (r - w / 2, -h / 2), (w / 2 - r, -h / 2)]
            return Polygon(q if kind == "hex_l" else [(y, x) for x, y in q])
        if kind == "tri":
            return Polygon([(-p[0] / 2, -p[1] / 2), (p[0] / 2, -p[1] / 2), (0, p[1] / 2)])
        if kind == "oval_h":                                             # half an oval: round on the right
            return _rectangle(p[0], p[1], p[1] / 2, "14", n=n)
        if kind == "el":
            return affinity.scale(circle(p[0]), 1, p[1] / p[0], origin=(0, 0))
        if kind in ("bfr", "bfs"):                                       # butterfly: two opposite quarters
            g = circle(p[0]) if kind == "bfr" else _rectangle(p[0], p[0])
            return g.intersection(shapely.union_all([box(0, 0, p[0], p[0]), box(-p[0], -p[0], 0, 0)]))
        if kind in ("thr", "ths"):
            return _spokes(circle(p[0]).difference(circle(p[1])), p[2], p[3], p[4], p[0])
        if kind in ("s_ths", "s_tho", "s_thr"):
            inner = dict(worked, r=max(0.0, worked.get("r", 0.0) - (p[0] - p[1]) / 2))
            ring = _rectangle(p[0], p[0], **worked).difference(_rectangle(p[1], p[1], **inner))
            return _spokes(ring, p[2], p[3], p[4], p[0])
        if kind == "sr_ths":
            return _spokes(_rectangle(p[0], p[0]).difference(circle(p[1])), p[2], p[3], p[4], p[0])
        if kind in ("rc_ths", "rc_tho"):
            inner = dict(worked, r=max(0.0, worked.get("r", 0.0) - p[5]))
            ring = _rectangle(p[0], p[1], **worked).difference(_rectangle(p[0] - 2 * p[5], p[1] - 2 * p[5], **inner))
            return _spokes(ring, p[2], p[3], p[4], max(p[0], p[1]))
        if kind == "o_ths":
            ring = _stadium(p[0], p[1], n).difference(_stadium(p[0] - 2 * p[5], p[1] - 2 * p[5], n))
            return _spokes(ring, p[2], p[3], p[4], max(p[0], p[1]))
        if kind == "null":
            return Polygon()
    except (IndexError, ZeroDivisionError):
        return None
    return None


@dataclass
class Symbol:
    shape: BaseGeometry | None                    # about the origin, m; None: not known
    diameter: float = 0.0                         # round symbols (m)
    oval: tuple[float, float] | None = None       # width and height of an oval (m)
    square: bool = False


class Symbols:
    """The symbols of a job, each made once."""

    def __init__(self, job: Job, n: int, unit: float):
        self.job, self.n, self.unit = job, n, unit
        self.made: dict[tuple[str, float], Symbol] = {}
        self.open: set[str] = set()               # symbols of the job being read (one that uses itself)

    def get(self, name: str, unit: float) -> Symbol:
        key = (name.lower(), unit)
        if key not in self.made:
            self.made[key] = self._make(name, unit * 1e-3)
        return self.made[key]

    def _make(self, name: str, u: float) -> Symbol:
        # a symbol of the job goes first: its name can look like a standard one
        text = self.job.text(f"symbols/{name}/features")
        if text is not None:
            if name.lower() in self.open:
                return Symbol(None)
            self.open.add(name.lower())
            try:
                f = Features(text, self)
            finally:
                self.open.discard(name.lower())
            return Symbol(None if any(m.level != "info" for m in f.messages) else f.union())
        g = standard_symbol(name, self.n)
        if g is None:
            return Symbol(None)
        out = Symbol(affinity.scale(G._clean(g), u, u, origin=(0, 0)))
        v = [float(q) * u for q in re.findall(r"\d+\.?\d*|\.\d+", name)]
        if re.fullmatch(r"r[\d.]+", name, re.I):
            out.diameter = v[0]
        elif re.fullmatch(r"oval[\d.]+x[\d.]+", name, re.I):
            out.oval = v[0], v[1]
        out.square = bool(re.fullmatch(r"s[\d.]+|rect[\d.]+x[\d.]+", name, re.I))
        return out


# ------------------------------------------------------------------------------------------------
# features
# ------------------------------------------------------------------------------------------------
@dataclass
class Feature:
    kind: str                                     # L line, A arc, P pad, S surface, T text, B bar code
    positive: bool
    shape: BaseGeometry | None = None             # m; None: could not be made
    symbol: Symbol | None = None
    at: tuple[float, float] = (0.0, 0.0)          # pads: position, lines and arcs: start
    to: tuple[float, float] = (0.0, 0.0)
    angle: float = 0.0                            # pads: of the symbol's own axes, counter-clockwise (degrees)
    path: list[tuple[float, float]] = field(default_factory=list)       # centre line of lines and arcs
    attributes: dict[str, str] = field(default_factory=dict)


def _attributes(text: str, names: dict[int, str], values: dict[int, str]) -> dict[str, str]:
    """The attributes at the end of a record (``0=1,3``) by name; texts are looked up, a flag is "1"."""
    out = {}
    for w in text.split(";")[0].split(","):
        k, _, v = w.strip().partition("=")
        if k.isdigit() and int(k) in names:
            out[names[int(k)].lower()] = v or "1"
    if ".geometry" in out and out[".geometry"].isdigit():
        out[".geometry"] = values.get(int(out[".geometry"]), "")
    return out


class Features:
    """A features file (or a profile): its records in their order, which is the number other files refer to."""

    def __init__(self, text: str, symbols: Symbols):
        self.n, self.symbols = symbols.n, symbols
        self.items: list[Feature] = []
        self.messages: list[G.Msg] = []
        self.unit = symbols.unit
        self.table: dict[int, tuple[str, str]] = {}
        self.names: dict[int, str] = {}
        self.values: dict[int, str] = {}
        self.missing: Counter = Counter()
        lines = iter(text.splitlines())
        for raw in lines:
            s = raw.strip()
            if not s or s[0] == "#":
                continue
            if s[0] in "$@&":
                k, _, v = s[1:].partition(" ")
                if k.isdigit():
                    if s[0] == "$":
                        w = v.split()
                        self.table[int(k)] = (w[0] if w else "", w[1].upper() if len(w) > 1 else "")
                    else:
                        (self.names if s[0] == "@" else self.values)[int(k)] = v.strip()
                continue
            m = re.fullmatch(r"(?:UNITS\s*=|U\s)\s*(\w+)", s, re.I)
            if m:
                self.unit = _unit(m.group(1), self.unit)
                continue
            body, _, attrs = s.partition(";")
            w = body.split()
            if w[0] not in ("L", "A", "P", "S", "T", "B"):
                continue                                                  # F (count), ID, ...
            try:
                item = getattr(self, f"_{w[0].lower()}")(w[1:], lines)
            except (ValueError, IndexError):
                raise OdbError(f"the record '{s[:80]}' cannot be read") from None
            item.attributes = _attributes(attrs, self.names, self.values)
            self.items.append(item)
        for what, k in self.missing.items():
            self.messages.append(G.Msg("warning", f"{K._plural(k, 'feature')} with {what}: not read, "
                                       + ("they are" if k > 1 else "it is") + " MISSING"))

    # ---- records -------------------------------------------------------------------------------
    def _xy(self, w: list[str]) -> list[tuple[float, float]]:
        v = [float(q) * self.unit for q in w]
        return list(zip(v[::2], v[1::2]))

    def _symbol(self, number: str) -> Symbol:
        name, unit = self.table.get(int(number), ("", ""))
        sym = self.symbols.get(name, {"I": UNIT["INCH"], "M": UNIT["MM"]}.get(unit, self.unit))
        if sym.shape is None:
            self.missing[f"the unknown symbol {name or '$' + number}"] += 1
        return sym

    def _l(self, w, _lines) -> Feature:
        a, b = self._xy(w[:4])
        s = self._symbol(w[4])
        f = Feature("L", w[5].upper() != "N", symbol=s, at=a, to=b, path=[a, b])
        if s.diameter > 0:
            f.shape = K._stadium(a, b, s.diameter / 2, self.n)
        elif s.square:
            f.shape = shapely.union_all([affinity.translate(s.shape, *q) for q in (a, b)]).convex_hull
        elif s.shape is not None:
            self.missing["a line drawn with a symbol that is neither round nor square"] += 1
        return f

    def _a(self, w, _lines) -> Feature:
        a, b, c = self._xy(w[:6])
        s, ccw = self._symbol(w[6]), w[9].upper() == "N"
        f = Feature("A", w[7].upper() != "N", symbol=s, at=a, to=b, path=[a, *G._arc_points(a, b, c, ccw, self.n)])
        if s.diameter > 0:
            f.shape = G._arc_track(a, c, G._sweep(a, b, c, ccw), s.diameter, self.n)
        elif s.square:
            f.shape = shapely.union_all([shapely.union_all([affinity.translate(s.shape, *q) for q in e]).convex_hull
                                         for e in zip(f.path, f.path[1:])])
        elif s.shape is not None:
            self.missing["an arc drawn with a symbol that is neither round nor square"] += 1
        return f

    def _p(self, w, _lines) -> Feature:
        (at,) = self._xy(w[:2])
        grow = 0.0
        if w[2] == "-1":                          # symbol with a new size: -1 <symbol> <growth>
            grow = float(w[4]) * self.unit * 1e-3
            w = [*w[:2], w[3], *w[5:]]
        s, positive, turn = self._symbol(w[2]), w[3].upper() != "N", int(w[5])
        clockwise = float(w[6]) if turn >= 8 else 90.0 * (turn % 4)
        mirror = turn == 9 or 4 <= turn <= 7
        f = Feature("P", positive, symbol=s, at=at, angle=(clockwise if mirror else -clockwise) % 360)
        if s.shape is not None:
            g = s.shape.buffer(grow / 2, quad_segs=K._quad(self.n)) if grow else s.shape
            if not s.diameter:                    # the corners of round pads stay on the common grid of angles
                if clockwise % 360:
                    g = affinity.rotate(g, -clockwise, origin=(0, 0))
                if mirror:                        # after the turn: left and right change places
                    g = affinity.scale(g, -1, 1, origin=(0, 0))
            f.shape = affinity.translate(g, *at)
        return f

    def _s(self, w, lines) -> Feature:
        """Contours up to SE: islands (I) add, holes (H) cut, each contour lies in the ones before it."""
        g: BaseGeometry = Polygon()
        pts: list[tuple[float, float]] = []
        parts: list[tuple[bool, BaseGeometry]] = []
        hole = False
        for raw in lines:
            q = raw.split(";")[0].split()
            if not q or q[0].startswith("#"):
                continue
            if q[0] == "OB":
                pts, hole = self._xy(q[1:3]), q[3].upper() == "H"
            elif q[0] == "OS":
                pts += self._xy(q[1:3])
            elif q[0] == "OC":
                b, c = self._xy(q[1:5])
                pts += G._arc_points(pts[-1], b, c, q[5].upper() == "N", self.n)
            elif q[0] == "OE":
                if len(pts) >= 3:
                    parts.append((hole, G._clean(Polygon(pts))))
                pts = []
            elif q[0] == "SE":
                break
        else:
            raise ValueError
        k = 0
        while k < len(parts):                     # runs of islands and of holes
            e = k
            while e < len(parts) and parts[e][0] == parts[k][0]:
                e += 1
            run = shapely.union_all([p for _, p in parts[k:e]])
            g = g.difference(run) if parts[k][0] else g.union(run) if not g.is_empty else run
            k = e
        return Feature("S", w[0].upper() != "N", G._clean(g))

    def _t(self, w, _lines) -> Feature:
        self.missing["text of an ODB++ font"] += 1
        return Feature("T", True)

    def _b(self, w, _lines) -> Feature:
        self.missing["a bar code"] += 1
        return Feature("B", True)

    # ---- result --------------------------------------------------------------------------------
    def by_net(self, nets: dict[int, str]) -> dict[str, BaseGeometry]:
        """The copper of every net: the features painted one after the other, a negative one cuts all before it."""
        cur: dict[str, BaseGeometry] = {}
        run: dict[str, list] = defaultdict(list)

        def add():
            for net, g in run.items():
                cur[net] = shapely.union_all([*g, cur[net]] if net in cur else g)
            run.clear()
        cuts: list[BaseGeometry] = []

        def cut():
            if cuts:
                c = shapely.union_all(cuts)
                for net in cur:
                    cur[net] = cur[net].difference(c)
                cuts.clear()
        for k, f in enumerate(self.items):
            if f.shape is None or f.shape.is_empty:
                continue
            if f.positive:
                cut()
                run[nets.get(k, K.NO_NET)].append(f.shape)
            else:
                add()
                cuts.append(f.shape)
        add()
        cut()
        return {net: G._clean(g) for net, g in cur.items() if not g.is_empty}

    def union(self) -> BaseGeometry:
        return self.by_net({}).get(K.NO_NET, Polygon())


# ------------------------------------------------------------------------------------------------
# nets and parts
# ------------------------------------------------------------------------------------------------
@dataclass
class Pin:
    side: str                                     # T or B
    part: int                                     # number of the part on its side
    pin: int
    net: str
    copper: list[tuple[str, int]] = field(default_factory=list)         # layer and feature number
    holes: list[tuple[str, int]] = field(default_factory=list)


@dataclass
class Eda:
    nets: dict[str, dict[int, str]] = field(default_factory=lambda: defaultdict(dict))      # layer: feature: net
    pins: list[Pin] = field(default_factory=list)


def read_eda(text: str) -> Eda:
    """eda/data: the net of the features and the features of the pins."""
    out = Eda()
    layers: list[str] = []
    net, pin = K.NO_NET, None
    for raw in text.splitlines():
        w = raw.split(";")[0].split() if raw[:3] in ("LYR", "SNT", "FID") else ()
        if raw[:4] == "NET ":
            words = re.split(r"\s*;|\s+$", raw[4:].strip() + " ")[0].split()
            net, pin = (words[0] if words else ""), None
            net = K.NO_NET if net.upper() in NO_NET_NAMES else net
        elif not w:
            if raw[:4] in ("PKG ", "FGR "):       # packages follow the nets: their records are no copper
                net = pin = None
        elif w[0] == "LYR":
            layers = [q.lower() for q in w[1:]]
        elif w[0] == "SNT":
            pin = Pin(w[2].upper(), int(w[3]), int(w[4]), net) if w[1] == "TOP" and len(w) > 4 and net is not None else None
            if pin:
                out.pins.append(pin)
        elif w[0] == "FID" and net is not None and len(w) > 3 and int(w[2]) < len(layers):
            layer, k = layers[int(w[2])], int(w[3])
            out.nets[layer][k] = net
            if pin and w[1] in ("C", "H"):
                (pin.copper if w[1] == "C" else pin.holes).append((layer, k))
    return out


@dataclass
class Part:
    name: str
    pins: dict[int, tuple[str, tuple[float, float], float]] = field(default_factory=dict)   # name, place, clockwise turn
    value: str = ""


def read_parts(text: str, unit: float) -> list[Part]:
    """A components file: the parts of one side in their order."""
    out: list[Part] = []
    for raw in text.splitlines():
        m = re.fullmatch(r"(?:UNITS\s*=|U\s)\s*(\w+)\s*", raw, re.I)
        if m:
            unit = _unit(m.group(1), unit)
            continue
        w = raw.split(";")[0].split()
        if len(w) > 6 and w[0] == "CMP":
            out.append(Part(w[6]))
        elif len(w) > 7 and w[0] == "TOP" and out:
            out[-1].pins[int(w[1])] = (w[8] if len(w) > 8 else "", (float(w[2]) * unit, float(w[3]) * unit), float(w[4]))
        elif out and (m := re.match(r"PRP\s+VALUE\s+'([^']*)'", raw, re.I)):
            out[-1].value = m[1].strip()
    return out


# ------------------------------------------------------------------------------------------------
# the board
# ------------------------------------------------------------------------------------------------
@dataclass
class Layer:
    name: str                                     # as in the matrix
    type: str
    row: int
    fields: dict[str, str]

    @property
    def key(self) -> str:
        return self.name.lower()


def _layers(job: Job) -> tuple[list[Layer], list[str]]:
    """The layers of the board from top to bottom and the names of the steps."""
    _, blocks = structured(job.text("matrix/matrix"))
    layers = [Layer(b.get("NAME", ""), b.get("TYPE", "").upper(), int(_number(b.get("ROW")) or 0), b) for n, b in blocks
              if n == "LAYER" and b.get("NAME") and b.get("CONTEXT", "BOARD").upper() == "BOARD"]
    return sorted(layers, key=lambda q: q.row), [b["NAME"] for n, b in blocks if n == "STEP" and b.get("NAME")]


def _step(job: Job, names: list[str], copper: list[Layer], notes: list[str]) -> str:
    """The step of the single board: a panel repeats other steps (STEP-REPEAT in its header)."""
    have = [s for s in names or job.folders("steps") if any(
        job.text(f"steps/{s}/layers/{q.key}/features") is not None for q in copper)]
    if not have:
        raise OdbError("the job has no step with copper layers")
    single = [s for s in have if not re.search(r"^\s*STEP-REPEAT\b", job.text(f"steps/{s}/stephdr") or "", re.I | re.M)]
    got = (single or have)[0]
    if len(single) > 1:
        notes.append(f"The job has the boards {', '.join(single)}: {got} is read.")
    elif not single:
        notes.append(f"{got} is a panel, the boards in it are not read: export the single board.")
    return got


def _plating(layer: Layer, attrs: dict[str, str], tools: str | None) -> bool | None:
    """Whether the holes of a drill layer that do not say it themselves are plated; None: not known."""
    kinds = {b.get("TYPE", "").upper() for n, b in structured(tools or "")[1] if n == "TOOLS"} - {""}
    if kinds and kinds <= {"NON_PLATED"}:
        return False
    if kinds and kinds <= {"PLATED", "VIA"}:
        return True
    if attrs.get(".drill"):
        return attrs[".drill"].lower() not in ("1", "non_plated")
    if re.search(r"npth|non[-_ ]?plated", layer.name, re.I):
        return False
    return None


def _holes(f: Features, default: bool | None, nets: dict[int, str], no_net: str, inside: BaseGeometry | None) -> E.Drill:
    """The holes of a drill layer. inside: of a rout layer only the paths fully inside of the board are slots."""
    d = E.Drill(plated_known=True)
    seen, tiny, edge, odd, doubled = set(), 0, 0, 0, 0
    for k, q in enumerate(f.items):
        if q.shape is None or not q.positive:
            continue
        s, a, b = q.symbol, q.at, None
        if q.kind == "L" and s.diameter > 0:
            size, b = s.diameter, q.to
        elif q.kind == "P" and s.diameter > 0:
            size = s.diameter
        elif q.kind == "P" and s.oval:
            (w, h), t = s.oval, math.radians(q.angle)
            size, r = min(w, h), abs(w - h) / 2
            t += 0 if w >= h else math.pi / 2
            v = (r * math.cos(t), r * math.sin(t))
            a, b = (a[0] - v[0], a[1] - v[1]), (a[0] + v[0], a[1] + v[1])
        else:
            odd += 1
            continue
        if inside is not None and not inside.contains(q.shape):
            edge += 1
            continue
        plated = q.attributes.get(".drill", "").lower()
        if plated:
            plated = plated not in ("1", "non_plated")
        else:
            plated = True if default is None else default
            d.plated_known &= default is not None
        if b is not None and math.dist(a, b) < 1e-9:
            b = None
        key = (*np.round([*a, *(b or a), size], 9), plated)
        if key in seen:
            doubled += 1
            continue
        seen.add(key)
        tiny += size < MIN_HOLE
        d.holes.append(E.Hole(*a, size, plated, *(b or (None, None)), net=nets.get(k, no_net) if plated else ""))
    warn = [(tiny, "with a drill smaller than 1 µm in the job: check the drill size in the CAD tool"),
            (odd, "of a shape that is not round or oval: not read, MISSING")]
    d.messages += [G.Msg("warning", f"{K._plural(n, 'hole')} {t}") for n, t in warn if n]
    if edge:
        d.messages.append(G.Msg("info", f"{K._plural(edge, 'path')} along the edge of the board not read: the board shape "
                                "comes from the profile"))
    if doubled:
        d.messages.append(G.Msg("info", f"{K._plural(doubled, 'hole')} given twice"))
    return d


def _span(layer: Layer, order: dict[str, int]) -> tuple[int, int] | None:
    a, b = (order.get(layer.fields.get(k, "").lower()) for k in ("START_NAME", "END_NAME"))
    return (min(a, b), max(a, b)) if a and b else None


def _copper_thickness(attrs: dict[str, float], unit: float) -> float | None:
    """Thickness of a copper layer (m): given itself, else from its weight: µm in a metric file, ounces per square foot
    in an imperial one. A number that makes no sense in its unit (0.5 µm, 35 oz) is taken in the other one."""
    if attrs.get(".layer_dielectric"):
        return attrs[".layer_dielectric"] * unit
    w = attrs.get(".copper_weight")
    if not w:
        return None
    return w * OZ if w < 4 or unit != UNIT["MM"] and w <= 12 else w * 1e-6


def _stackup_xml(text: str | None) -> list[dict]:
    """The layers of ``matrix/stackup.xml`` from top to bottom: name, type, and thickness (m), er, tand, material and
    kind (core, prepreg) where given. Of the design, else of the first supplier. It raises ValueError."""
    if not text:
        return []
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise ValueError("it has a document type")
    try:
        root = ET.fromstring(re.sub(r"^\s*<\?xml.*?\?>", "", text.lstrip("\ufeff"), flags=re.S))
    except ET.ParseError as e:
        raise ValueError(str(e)) from None
    for q in root.iter():
        q.tag = str(q.tag).rsplit("}", 1)[-1]                            # without the namespace
    size = {"MM": 1e-3, "MICRON": 1e-6, "INCH": 25.4e-3, "MIL": 25.4e-6}
    default = size.get(root.get("DefaultUnits", "").upper(), size["MIL"])

    def thickness(q, units: str) -> float:
        v = _number(q.get("Finished_Thickness")) or _number(q.get("Thickness")) or 0.0
        return v * size.get(q.get(units, "").upper(), default)

    data = next((d for t in ("EdaData", "SupplierData") for d in root.iter(t) if d.find("Stackup") is not None), None)
    if data is None:
        return []
    materials = {(s.get("SpecName"), m.get("MaterialName")): m for s in data.iter("Spec") for m in s.findall("Material")}
    out = []
    for q in data.find("Stackup").iter("Layer"):
        e: dict = {"name": q.get("LayerName", ""), "type": q.get("LayerType", "").upper(), "thickness": 0.0}
        for ref in q.findall("SpecRef"):
            use = ref.find("Material")
            m = materials.get((ref.get("MaterialSpecName"), use.get("MaterialName"))) if use is not None else None
            if m is None:
                continue
            part = m.find("Dielectric")
            if part is None:
                part = m.find("Conductor")
            sets = part.findall("Properties") if part is not None else []
            sets = [s for s in sets if s.get("PropertyName") == use.get("PropertyName")] or sets[:1]
            props = [v for s in sets for v in s.findall("Property")]
            f = _number(use.get("FrequencyVal"))
            if f is not None:                     # the values at the frequency nearest to that of the layer
                props.sort(key=lambda v: abs((_number(v.get("FrequencyVal")) or 0.0) - f))
            given = m.find("Default_Thickness")
            t = next((t for v in props for t in [thickness(v, "Units_Thickness")] if t), 0.0)
            t = t or (thickness(given, "Units") if given is not None else 0.0)
            if part is not None:
                t = t or (_number(part.get("CopperWeight_oz_ft2")) or 0.0) * OZ
            e["thickness"] += t                   # a layer of several sheets
            for key, a in (("er", "DielectricConstant_Dk"), ("tand", "LossTangent_Df")):
                v = next((n for v in props for n in [_number(v.get(a))] if n is not None), None)
                if v is not None:
                    e.setdefault(key, v)
            e.setdefault("material", m.get("MaterialName", ""))
            if part is not None and part.get("DielectricType", "") in ("CORE", "PREPREG"):
                e.setdefault("kind", part.get("DielectricType").lower())
        out.append(e)
    return out


def _attrlist(job: Job, path: str) -> tuple[dict[str, str], float]:
    head = structured(job.text(path) or "")[0]
    return {k.lower(): v for k, v in head.items()}, _unit(head.get("UNITS"), 0.0)


def _stack(job: Job, step: str, layers: list[Layer], copper: list[Layer], unit: float,
           notes: list[str]) -> dict:
    """The stack in the form of a Gerber job file (what the stackup reader understands)."""
    out: dict = {JOB_KEY: job.name, "GeneralSpecs": {"LayerNumber": len(copper)}}
    for path in (f"steps/{step}/attrlist", "misc/attrlist"):
        attrs, u = _attrlist(job, path)
        t = _number(attrs.get(".board_thickness"))
        if t:
            out["GeneralSpecs"]["BoardThickness"] = t * (u or unit) * 1e3
            break
    try:
        sheet = _stackup_xml(job.text("matrix/stackup.xml"))
    except ValueError as e:
        sheet = []
        notes.append(f"matrix/stackup.xml of the job is not read: {e}")
    place = {e["name"].lower(): i for i, e in enumerate(sheet)}
    stack, known, k = [], False, 0

    def dielectric(name: str, attrs: dict[str, str], u: float, x: dict, kind: str, material: str) -> dict:
        """One dielectric: the attributes of the layer first, then stackup.xml."""
        nonlocal known
        e: dict = {"Type": "Dielectric", "Name": name}
        t = (_number(attrs.get(".layer_dielectric")) or 0.0) * u or x.get("thickness", 0.0)
        if t:
            known, e["Thickness"] = True, round(t * 1e3, 5)              # 10 nm: a job in inches rounds
        for key, a, b in (("DielectricConstant", ".dielectric_constant", "er"), ("LossTangent", ".loss_tangent", "tand")):
            v = _number(attrs.get(a))
            v = x.get(b) if v is None else v
            if v is not None:
                e[key] = v
        mat = attrs.get(".material", "") or material or x.get("material", "")
        if mat and mat.lower() not in ("not_specified", "none"):
            e["Material"] = mat
        e["Notes"] = (kind or x.get("kind", "")).lower()
        return e

    inner = [q for q in layers if copper[0].row < q.row < copper[-1].row and q.type == "DIELECTRIC"]
    for q in layers:
        if q not in copper and q not in inner and q.type != "SOLDER_MASK":
            continue
        attrs, u = _attrlist(job, f"steps/{step}/layers/{q.key}/attrlist")
        u, x = u or unit, sheet[place[q.key]] if q.key in place else {}
        if q in inner:
            stack.append(dielectric(f"{copper[k - 1].name}/{copper[k].name}", attrs, u, x,
                                    q.fields.get("DIELECTRIC_TYPE", ""), q.fields.get("DIELECTRIC_NAME", "")))
            continue
        e: dict = {"Type": "Copper" if q in copper else "SolderMask", "Name": q.name}
        num = {a: v for a, t in attrs.items() for v in [_number(t)] if v is not None}
        if q in copper:
            if stack and stack[-1]["Type"] == "Copper":                   # the matrix has no layer between the two
                name, i, j = f"{copper[k - 1].name}/{q.name}", place.get(copper[k - 1].key), place.get(q.key)
                between = [y for y in sheet[i:j] if y["type"] == "DIELECTRIC"] if None not in (i, j) else []
                stack += [dielectric(name, {}, u, y, "", "") for y in between or [{}]]
            k += 1
            t = _copper_thickness(num, u)
        else:
            t = num.get(".layer_dielectric", 0) * u
        t = t or x.get("thickness")
        if t:
            e["Thickness"] = round(t * 1e3, 5)
        stack.append(e)
    if known:
        out["MaterialStackup"] = stack
        t = [e.get("Thickness") for e in stack if e["Type"] != "SolderMask"]
        if all(t):
            out["GeneralSpecs"].setdefault("BoardThickness", round(sum(t), 6))
    return out


def _pads(eda: Eda, parts: dict[str, list[Part]], feats: dict[str, Features], order: dict[str, int], holes: set) -> list[P.Pad]:
    """The pads of the parts with the tracks of their net that reach them, for ports."""
    lines, line_of = [], []
    for layer, k in order.items():
        for i, f in enumerate(feats[layer].items):
            if f.kind in "LA" and f.positive and f.at != f.to:
                lines.append(LineString(f.path))
                line_of.append((k, eda.nets[layer].get(i, K.NO_NET)))
    tree = shapely.STRtree(lines)
    out = []
    for pin in eda.pins:
        side = parts.get(pin.side, [])
        part = side[pin.part] if pin.part < len(side) else None
        name, at, turn = part.pins.get(pin.pin, ("", None, 0.0)) if part else ("", None, 0.0)
        by: dict[int, list[Feature]] = defaultdict(list)
        for layer, i in pin.copper:
            if layer in order and i < len(feats[layer].items):
                f = feats[layer].items[i]
                if f.shape is not None and f.positive and not f.shape.is_empty:
                    by[order[layer]].append(f)
        if not part or not name or not by:
            continue
        drilled = bool(pin.holes) or len(by) > 1 and at is not None and tuple(np.round(at, 6)) in holes
        shapes = {k: G._clean(shapely.union_all([f.shape for f in by[k]])) for k in sorted(by)}
        for k, g in shapes.items():
            pad = next((f for f in by[k] if f.kind == "P"), None)
            near = [lines[i] for i in tree.query(g, predicate="intersects") if line_of[i] == (k, pin.net)]
            out.append(P.Pad(part.name, name, "" if pin.net == K.NO_NET else pin.net, k, g, pad.angle if pad else -turn % 360,
                             f"{pin.side}{pin.part}", shapes if drilled else {}, near, value=part.value))
            if drilled:                           # a through-hole pad is one pad, not one per layer
                break
    return P.name_pads(out)


def read(job: Job, segments: int = G.DEFAULT_SEGMENTS) -> tuple[list, dict]:
    """The board as source files (one per copper layer, the outline, one per drill layer) and its stack in the form of
    a job file."""
    from .board import COPPER, DRILL, PROFILE, SourceFile
    info = structured(job.text("misc/info") or "")[0]
    unit = _unit(info.get("UNITS"))
    layers, steps = _layers(job)
    copper = [q for q in layers if q.type in COPPER_TYPES]
    if not copper:
        raise OdbError("the matrix of the job names no copper layer")
    notes: list[str] = []
    step = _step(job, steps, copper, notes)
    order = {q.key: k for k, q in enumerate(copper, 1)}
    symbols = Symbols(job, segments, unit)
    name, base = job.name, f"steps/{step}"

    def features(path: str) -> Features:
        try:
            return Features(job.text(path) or "", symbols)
        except OdbError as e:
            raise OdbError(f"{path}: {e}") from None

    text = job.text(f"{base}/profile")
    outline = G.polygons_of(features(f"{base}/profile").union()) if text else []
    text = job.text(f"{base}/eda/data")
    eda = read_eda(text) if text else None
    if eda is None:
        notes.append("The job has no eda/data: the nets and the pads of the parts are not known.")

    # copper
    feats = {q.key: features(f"{base}/layers/{q.key}/features") for q in copper}
    files = []
    for q in copper:
        k, f = order[q.key], feats[q.key]
        msgs = list(f.messages)
        if job.text(f"{base}/layers/{q.key}/features") is None:
            msgs.append(G.Msg("warning", "The job has no features of this layer: it is empty"))
        nets = f.by_net(eda.nets[q.key] if eda else {})
        if q.fields.get("POLARITY", "").upper() == "NEGATIVE":
            if outline:
                g = shapely.union_all(outline).difference(shapely.union_all(list(nets.values())))
                nets = {K.NO_NET: G._clean(g)}
                msgs.append(G.Msg("warning", "Negative layer: its copper is the board shape without the shapes of the "
                                  "file, up to the edge of the board and without a net"))
            else:
                nets = {}
                msgs.append(G.Msg("warning", "Negative layer in a job without a board profile: its copper is MISSING"))
        img = G.Image(G._clean(shapely.union_all(list(nets.values()))), messages=msgs)
        files.append(SourceFile(f"{name}: {q.name}", "", COPPER, k, {1: "Top", len(copper): "Bot"}.get(k, "Inr"), HOW, img,
                                nets=nets if eda else None))
    stack = _stack(job, step, layers, copper, unit, notes)
    files[0].image.messages += [G.Msg("warning", t) for t in notes]
    if outline:
        files.append(SourceFile(f"{name}: profile", "", PROFILE, how=HOW, image=G.Image(shapely.MultiPolygon(outline)),
                                outline=outline))
    else:
        files[0].image.messages.append(G.Msg("warning", "The job has no board profile: the board is the extent of the copper"))

    # holes
    at = set()
    for q in layers:
        if q.type not in ("DRILL", "ROUT"):
            continue
        path = f"{base}/layers/{q.key}"
        if "BACKDRILL" in q.fields.get("ADD_TYPE", "").upper():
            files[0].image.messages.append(G.Msg("warning", f"The back-drills of {q.name} are not made: these vias keep "
                                                 "their full length"))
            continue
        f = features(f"{path}/features")
        rout = q.type == "ROUT"
        default = _plating(q, _attrlist(job, f"{path}/attrlist")[0], job.text(f"{path}/tools"))
        d = _holes(f, False if rout and default is None else default, eda.nets[q.key] if eda else {},
                   K.NO_NET if eda else "", shapely.union_all(outline) if rout and outline else None)
        d.span, d.messages = _span(q, order), f.messages + d.messages
        at |= {tuple(np.round(((h.x + (h.x1 if h.slot else h.x)) / 2, (h.y + (h.y1 if h.slot else h.y)) / 2), 6))
               for h in d.holes}
        if d.holes or any(m.level != "info" for m in d.messages):
            files.append(SourceFile(f"{name}: {q.name}", "", DRILL, how=HOW, drill=d))

    if eda:
        parts = {s: read_parts(job.text(f"{base}/layers/{c}/components") or "", unit)
                 for s, c in (("T", "comp_+_top"), ("B", "comp_+_bot"))}
        for p in _pads(eda, parts, feats, order, at):
            files[p.layer - 1].pads.append(p)
    return files, stack
