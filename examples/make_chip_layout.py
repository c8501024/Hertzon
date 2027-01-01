"""Makes PhotonicChip.gds, a small layout to try File > Import GDS with: an interferometer with a heater and a ring, drawn in silicon of
220 nm with the layer numbers of gdsfactory. Run: python examples/make_chip_layout.py

    Chip        all of it, 130 x 40 um: too much for one model, its cells or an area of it are not
    Splitter    1x2 splitter by multimode interference, 2 um x 3.3 um
    Coupler     2x2 directional coupler, gap 150 nm
    Crossing    two guides cross
    Ring        ring with a radius of 3 um beside a guide
    Heater      a piece of rib waveguide with tapers from the strip and a heater above it
"""
from datetime import datetime
from pathlib import Path

import gdstk
import numpy as np

CORE, SLAB, PIN, HEATER, TEXT = (1, 0), (3, 0), (1, 10), (47, 0), (66, 0)       # layer, datatype
W = 0.5                     # width of the guides, um
PITCH = 3.0                 # between the two guides of splitter and coupler
LIB = gdstk.Library("PhotonicChip", unit=1e-6, precision=1e-9)
NEAR = dict(tolerance=2e-4)     # the corners of a curve are this close to it


def on(layer) -> dict:
    return dict(layer=layer[0], datatype=layer[1])


def cell(name: str, *parts, pins=()):
    """A cell with its port labels o1, o2, ... at the ends of its guides."""
    c = LIB.new_cell(name)
    c.add(*parts)
    c.add(*(gdstk.Label(f"o{k}", p, layer=PIN[0], texttype=PIN[1]) for k, p in enumerate(pins, 1)))
    return c


def guide(points, radius: float = 5.0, width: float = W, layer=CORE):
    """A guide with round bends."""
    return gdstk.FlexPath(points, width, bend_radius=radius, **on(layer), **NEAR)


def trapezoid(x0: float, x1: float, w0: float, w1: float, y: float = 0.0, layer=CORE):
    return gdstk.Polygon([(x0, y - w0 / 2), (x1, y - w1 / 2), (x1, y + w1 / 2), (x0, y + w0 / 2)], **on(layer))


def splitter():
    """The field of the input guide has two images after 3/8 of the beat length of the wide section."""
    width, length, out, wide, taper = 2.0, 3.3, 0.55, 0.9, 2.0
    x0, x1 = taper, taper + length
    end = x1 + taper + 6
    arms = [guide([(x1 + taper, s * out), (x1 + taper + 1, s * out), (end - 1, s * PITCH / 2), (end, s * PITCH / 2)]) for s in (1, -1)]
    return cell("Splitter", trapezoid(0, x0, W, wide), gdstk.rectangle((x0, -width / 2), (x1, width / 2), **on(CORE)),
                *(trapezoid(x1, x1 + taper, wide, W, s * out) for s in (1, -1)), *arms, pins=[(0, 0), (end, PITCH / 2), (end, -PITCH / 2)]), end


def coupler():
    half, y = 7.0, (0.15 + W) / 2
    return cell("Coupler", *(guide([(-half, s * PITCH / 2), (1 - half, s * PITCH / 2), (-1.5, s * y), (1.5, s * y), (half - 1, s * PITCH / 2), (half, s * PITCH / 2)])
                             for s in (1, -1)), pins=[(-half, -PITCH / 2), (-half, PITCH / 2), (half, PITCH / 2), (half, -PITCH / 2)]), half


def crossing():
    """The guides widen towards the middle, so that the light does not spread there."""
    half, x = 4.0, np.linspace(0, 3.0, 31)
    w = W + 0.9 * (x / 3) ** 2 * (3 - 2 * x / 3)
    right = np.r_[np.c_[-half, W / 2], np.c_[x - 3.5, w / 2], np.c_[3.5 - x[::-1], w[::-1] / 2], np.c_[half, W / 2]]
    shape = np.r_[right, right[::-1] * (1, -1)]
    return cell("Crossing", gdstk.Polygon(shape, **on(CORE)), gdstk.Polygon(shape[:, ::-1], **on(CORE)),
                pins=[(-half, 0), (0, half), (half, 0), (0, -half)]), half


def ring():
    radius, gap, half = 3.0, 0.15, 5.0
    return cell("Ring", gdstk.ellipse((0, W + gap + radius), radius + W / 2, inner_radius=radius - W / 2, **on(CORE), **NEAR),
                guide([(-half, 0), (half, 0)]), pins=[(-half, 0), (half, 0)]), half


def heater():
    half, slab, taper = 8.0, 4.0, 4.0
    return cell("Heater", guide([(-half, 0), (half, 0)]), gdstk.rectangle((taper - half, -slab / 2), (half - taper, slab / 2), **on(SLAB)),
                trapezoid(-half, taper - half, W, slab, layer=SLAB), trapezoid(half - taper, half, slab, W, layer=SLAB),
                gdstk.rectangle((taper - half, -1), (half - taper, 1), **on(HEATER)), pins=[(-half, 0), (half, 0)]), half


def chip():
    """Splitter, two arms with a difference in length of 20 um, coupler; below it a guide with the ring and the crossing."""
    (split, x0), (coup, c), (cross, k), (ring_, r), (heat, h) = splitter(), coupler(), crossing(), ring(), heater()
    y, x1, x2 = PITCH / 2, 20.0, 80.0
    a, b = x1 + x0, x2 - c                                          # the arms run from a to b
    mid = (a + b) / 2
    upper = [(a, y), (a + 6, y), (a + 6, y + 10), (b - 6, y + 10), (b - 6, y), (b, y)]
    parts = [guide([(0, 0), (x1, 0)]), gdstk.Reference(split, (x1, 0)), gdstk.Reference(coup, (x2, 0)), guide(upper),
             guide([(a, -y), (mid - h, -y)]), gdstk.Reference(heat, (mid, -y)), guide([(mid + h, -y), (b, -y)]),
             guide([(x2 + c, y), (130, y)]), guide([(x2 + c, -y), (130, -y)])]
    low = -20.0
    parts += [guide([(0, low), (40 - r, low)]), gdstk.Reference(ring_, (40, low)), guide([(40 + r, low), (80 - k, low)]), gdstk.Reference(cross, (80, low)),
              guide([(80 + k, low), (130, low)]), guide([(80, low - k), (80, low - 10)]), guide([(80, low + k), (80, low + 10), (130, low + 10)])]
    parts += [q for t, p in (("SPLITTER", (20, 4)), ("HEATER", (51, -7)), ("COUPLER", (75, 4)), ("RING", (37, -12)), ("CROSSING", (84, -25)))
              for q in gdstk.text(t, 2, p, **on(TEXT))]
    return cell("Chip", *parts, pins=[(0, low), (0, 0), (130, y), (130, -y), (130, low + 10), (130, low), (80, low - 10)])


if __name__ == "__main__":
    chip()
    out = Path(__file__).with_name("PhotonicChip.gds")
    LIB.write_gds(out, timestamp=datetime(2027, 1, 1))         # the same file every time
    print("Wrote", out)
