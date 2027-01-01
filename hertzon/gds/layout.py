"""Layout files: the cells, layers and labels of a GDSII or OASIS file, read by gdstk.

The shapes of a layer come merged, as shapely polygons with corners on a grid of 1 nm, the usual grid of these files. All lengths
here are in nanometres. Pieces drawn edge to edge are one shape, and a gap of 1 nm between them, the rounding of a turned piece,
is closed.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import Polygon
from shapely.geometry.polygon import orient

SUFFIXES = (".gds", ".gds2", ".gdsii", ".oas", ".oasis")
CONTEXT = "$$$CONTEXT_INFO$$$"          # a cell some tools add to hold notes of their own
SLIT = 50.0                             # nm^2: closing gaps smaller than this changes nothing
LARGE = 300_000                         # corners: of a cell with more only an area is read


class LayoutError(ValueError):
    pass


def available() -> bool:
    try:
        import gdstk  # noqa: F401
    except ImportError:
        return False
    return True


def parse(text: str) -> list[tuple[str, int, int]]:
    """A layer as in the file ("1/0", "1" for the same) or several joined by + (both), - (without) and & (where both are)
    from left to right, such as "1/0 - 2/6": (sign, layer, datatype)."""
    rest, out = text.strip(), []
    while rest:
        m = re.match(r"([+&-])?\s*(\d+)(?:\s*/\s*(\d+))?\s*", rest)
        if not m or bool(m.group(1)) != bool(out):
            raise LayoutError(f"'{text}' is no layer. Write it as in the file, for example 1/0, or join layers: 1/0 + 3/0, 1/0 - 2/0")
        out.append((m.group(1) or "+", int(m.group(2)), int(m.group(3) or 0)))
        rest = rest[m.end():]
    if not out:
        raise LayoutError("a layer is missing, for example 1/0")
    return out


def polygons_of(g) -> list[Polygon]:
    """The polygons in a shapely geometry with an area, their outside counter-clockwise."""
    parts = getattr(g, "geoms", [g])
    return [orient(q, 1.0) for p in parts for q in (polygons_of(p) if hasattr(p, "geoms") else [p])
            if isinstance(q, Polygon) and q.area > 0]


def _closed(g):
    """g with gaps of 1 nm closed."""
    c = shapely.set_precision(g.buffer(1, join_style="mitre", mitre_limit=2).buffer(-1, join_style="mitre", mitre_limit=2), 1)
    n, m = ((len(polygons_of(q)), sum(len(p.interiors) for p in polygons_of(q))) for q in (g, c))
    return c if n != m or c.difference(g).area > SLIT else g


def _meets(box, window) -> bool:
    (a, b), (c, d) = box
    return a < window[2] and c > window[0] and b < window[3] and d > window[1]


@dataclass
class Layout:
    path: Path
    cells: dict[str, object]            # all cells of the file by name
    tops: list[str]                     # those no other cell contains, the largest first
    _counts: dict = field(default_factory=dict, repr=False)
    _shapes: dict = field(default_factory=dict, repr=False)

    def _cell(self, name: str):
        if name not in self.cells:
            raise LayoutError(f"{self.path.name} has no cell '{name}'. It has: {', '.join(list(self.cells)[:20])}")
        return self.cells[name]

    def _count(self, cell: str) -> dict[tuple[int, int], tuple[int, int]]:
        """How many polygons and corners each layer of the cell has, with the cells in it, without drawing them."""
        if cell not in self._counts:
            c, out = self._cell(cell), Counter()
            self._counts[cell] = {}             # a cell that contains itself ends here
            for p in c.polygons:
                out[p.layer, p.datatype] += complex(1, len(p.points)) * max(p.repetition.size, 1)
            for w in c.paths:
                for p in w.to_polygons():
                    out[p.layer, p.datatype] += complex(1, len(p.points)) * max(w.repetition.size, 1)
            for r in c.references:
                name = getattr(r.cell, "name", r.cell)
                for k, (n, m) in (self._count(name) if name in self.cells else {}).items():
                    out[k] += complex(n, m) * max(r.repetition.size, 1)
            self._counts[cell] = {k: (int(v.real), int(v.imag)) for k, v in out.items()}
        return self._counts[cell]

    def layers(self, cell: str) -> dict[str, int]:
        """The layers of the cell and how many polygons each one has."""
        return {f"{a}/{b}": n for (a, b), (n, _) in sorted(self._count(cell).items())}

    def large(self, cell: str) -> bool:
        """The cell has too many corners to be read as a whole."""
        return sum(m for _, m in self._count(cell).values()) > LARGE

    def size(self, cell: str) -> tuple[float, float, float, float]:
        """The rectangle around the cell."""
        b = self._cell(cell).bounding_box()
        return (0.0, 0.0, 0.0, 0.0) if b is None else (*b[0], *b[1])

    def parts(self, cell: str) -> list[tuple[str, tuple[float, float, float, float]]]:
        """The cells in the cell and the rectangle around each one."""
        boxes = ((getattr(r.cell, "name", r.cell), r.bounding_box()) for r in self._cell(cell).references)
        return [(name, (*b[0], *b[1])) for name, b in boxes if b is not None]

    def _drawn(self, cell: str, window=None) -> dict[tuple[int, int], list[np.ndarray]]:
        """The corners of all polygons and paths of the cell and the cells in it, by layer. Of a large cell only what comes near
        the window."""
        key = (cell, window if self.large(cell) else None)
        if key not in self._shapes:
            c, out = self._cell(cell), {}
            if key[1] is None:
                got = c.get_polygons(depth=None)
            else:
                got = [p for p in c.get_polygons(depth=0) if _meets(p.bounding_box(), window)]
                got += [p for r in c.references if (b := r.bounding_box()) is not None and _meets(b, window) for p in r.get_polygons(depth=None)]
            for p in got:
                out.setdefault((p.layer, p.datatype), []).append(np.round(np.asarray(p.points)))
            while len(self._shapes) > 7:
                self._shapes.pop(next(iter(self._shapes)))
            self._shapes[key] = out
        return self._shapes[key]

    def drawn(self, cell: str, layer: str, window=None) -> list[np.ndarray]:
        """The corners of the polygons of one layer as they are in the file, neither merged nor cut."""
        (_, a, b), *_ = parse(layer)
        return [] if window is None and self.large(cell) else self._drawn(cell, window).get((a, b), [])

    def labels(self, cell: str) -> list[tuple[str, float, float]]:
        """The texts of the cell and where they are."""
        return [(t.text, round(t.origin[0]), round(t.origin[1])) for t in self._cell(cell).get_labels(depth=None)]

    def shapes(self, cell: str, layer: str, window: tuple[float, float, float, float] | None = None) -> list[Polygon]:
        """The merged shapes of a layer, or of several joined as in :func:`parse`, in the window."""
        if window is None and self.large(cell):
            raise LayoutError(f"cell {cell} is too large to be read as a whole. Choose an area, or one of the cells in it")
        drawn, out = self._drawn(cell, window), None
        for sign, a, b in parse(layer):
            pts = drawn.get((a, b), [])
            if window:
                x0, y0, x1, y1 = window
                pts = [p for p in pts if p[:, 0].max() > x0 and p[:, 0].min() < x1 and p[:, 1].max() > y0 and p[:, 1].min() < y1]
            polys = shapely.make_valid(shapely.polygons([shapely.linearrings(p) for p in pts if len(p) > 2]) if pts else [])
            g = shapely.union_all(polys, grid_size=1)
            out = g if out is None else {"+": shapely.union, "-": shapely.difference, "&": shapely.intersection}[sign](out, g, grid_size=1)
        g = _closed(out) if not out.is_empty else out
        if window:
            g = shapely.set_precision(shapely.intersection(g, shapely.box(*window)), 1)
        return polygons_of(g)


def load(path) -> Layout:
    """The cells of a layout file."""
    path = Path(path)
    if not available():
        raise LayoutError("Layouts are read by the Python package gdstk, which this installation does not have")
    import gdstk
    if not path.is_file():
        raise LayoutError(f"{path} does not exist")
    try:
        read = gdstk.read_oas if path.suffix.lower() in (".oas", ".oasis") else gdstk.read_gds
        lib = read(str(path), unit=1e-9)
    except Exception as e:  # noqa: BLE001 (whatever gdstk says about a damaged file)
        raise LayoutError(f"{path.name} cannot be read as a layout: {e}") from None
    cells = {c.name: c for c in lib.cells if c.name != CONTEXT}
    if not cells:
        raise LayoutError(f"{path.name} has no cells")
    inside = Counter(getattr(r.cell, "name", r.cell) for c in cells.values() for r in c.references)
    out = Layout(path, cells, [n for n in cells if not inside[n]] or list(cells))
    area = {n: (b[2] - b[0]) * (b[3] - b[1]) for n in out.tops for b in [out.size(n)]}
    out.tops.sort(key=lambda n: -area[n])
    return out
