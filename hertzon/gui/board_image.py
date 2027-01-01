"""The model of a design as a flat picture from one of its sides, in the colours of the model window."""
from __future__ import annotations

import numpy as np
from PySide6.QtGui import QImage

AIR = ("vacuum", "air")
EDGE = 3                    # pixels of the dark line around the board


class BoardImage:
    """Bodies and sheets of a design without the air around them. size: along x, y and z of the model (m)."""

    def __init__(self, doc):
        from matplotlib.colors import to_rgb
        self.parts = []
        for o in doc.design.objects:
            t = doc.tess.get(o.name)
            if t is None or t.dim < 2 or not len(t.tris) or not o.model or float(o.transparency) >= 0.7 or (t.dim == 3 and o.material in AIR):
                continue                        # lines, air and what is seen through in the model window
            self.parts.append((np.asarray(t.points, float), np.asarray(t.tris), to_rgb(o.color)))
        ends = [(x.min(0), x.max(0)) for x, _, _ in self.parts] or [(np.zeros(3), np.zeros(3))]
        self.size = np.max([b for _, b in ends], 0) - np.min([a for a, _ in ends], 0)
        self._seen: dict = {}

    def image(self, right, up, pixels: int = 600) -> QImage | None:
        """Seen with the model axes right and up in the picture; None where nothing has an area from there."""
        key = (*map(float, right), *map(float, up), pixels)
        if key not in self._seen:
            a = self._draw(np.stack([right, up, np.cross(right, up)], 1).astype(float), pixels) if self.parts else None
            self._seen[key] = None if a is None else QImage(a.data, a.shape[1], a.shape[0], 4 * a.shape[1], QImage.Format_RGBA8888).copy()
        return self._seen[key]

    def _draw(self, E: np.ndarray, pixels: int) -> np.ndarray | None:
        """The faces from far to near. The triangles of a face are one path, so there are no seams between them."""
        from matplotlib.backends.backend_agg import RendererAgg
        from matplotlib.path import Path
        from matplotlib.transforms import IdentityTransform
        seen = [(x @ E, tris, color) for x, tris, color in self.parts]
        lo = np.min([x.min(0) for x, _, _ in seen], 0)
        span = np.maximum(np.max([x.max(0) for x, _, _ in seen], 0) - lo, 1e-12)
        k = (pixels - 2 * EDGE) / span[:2].max()
        faces = {}
        for i, (x, tris, color) in enumerate(seen):
            t = x[tris]
            n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
            use = np.abs(n[:, 2]) > 0.05 * np.linalg.norm(n, axis=1)            # not edge-on, such as the walls of vias
            if not use.any():
                continue
            t, area = t[use], n[use, 2]
            t[area < 0] = t[area < 0][:, ::-1]                                  # all turn the same way
            depth = np.round((t[:, :, 2].mean(1) - lo[2]) / span[2] * 2000).astype(int)
            order = np.argsort(depth, kind="stable")
            depth, xy = depth[order], (t[order, :, :2] - lo[:2]) * k + EDGE
            at = np.r_[0, np.flatnonzero(np.diff(depth)) + 1, len(depth)]
            for a, b in zip(at[:-1], at[1:]):                                   # at the same depth: small on large, a sheet on its board
                faces[int(depth[a]), -float(np.abs(area).sum()), i] = xy[a:b], color
        if not faces:
            return None
        r = RendererAgg(*(max(1, int(np.ceil(s * k))) + 2 * EDGE for s in span[:2]), 72)
        gc = r.new_gc()
        gc.set_linewidth(0)
        gc.set_snap(False)
        for key in sorted(faces):
            xy, color = faces[key]
            path = Path(np.concatenate([xy, xy[:, :1]], 1).reshape(-1, 2),
                        np.tile(np.array([Path.MOVETO, Path.LINETO, Path.LINETO, Path.CLOSEPOLY], np.uint8), len(xy)))
            r.draw_path(gc, path, IdentityTransform(), color)
        a = np.array(r.buffer_rgba())
        on = a[:, :, 3] > 127
        near = on.copy()
        for _ in range(EDGE):
            g = near.copy()
            g[1:] |= near[:-1]
            g[:-1] |= near[1:]
            g[:, 1:] |= near[:, :-1]
            g[:, :-1] |= near[:, 1:]
            near = g
        a[near & ~on] = (20, 40, 30, 255)
        a[on, 3] = 255
        return a
