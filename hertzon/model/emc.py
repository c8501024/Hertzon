"""The EMC test without the window: the standards and ways to test of Results > EMC Test, the reports it makes and the words for its
limit line, its test site and its result. For the dialog (gui/emc_test.py), the emission reports and the MCP tools."""
from __future__ import annotations

import json
import re

import numpy as np

from ..solver import emission as EM
from . import schema

STANDARDS = {k: (f"{name} ({schema.LIMIT_USE[k]}): {what}" if what else name) for k, name, what in (
    ("EN 55032 Class B", "EN 55032 / CISPR 32 Class B", "multimedia equipment"),
    ("EN 55032 Class A", "EN 55032 / CISPR 32 Class A", "multimedia equipment"),
    ("EN IEC 61000-6-3", "EN IEC 61000-6-3", "equipment without its own standard"),
    ("EN IEC 61000-6-4", "EN IEC 61000-6-4", "equipment without its own standard"),
    ("EN 55011 Group 1 Class B", "EN 55011 / CISPR 11 Group 1 Class B", "scientific, medical and industrial equipment"),
    ("EN 55011 Group 1 Class A", "EN 55011 / CISPR 11 Group 1 Class A", "scientific, medical and industrial equipment up to 20 kVA"),
    ("FCC Part 15 Class B", "FCC Part 15 Class B", "digital devices, USA"),
    ("FCC Part 15 Class A", "FCC Part 15 Class A", "digital devices, USA"),
    ("None", "No limit line", ""))}
REPORTS = (("Emission", "", "As in the test: horizontal and vertical against the limit"),
           ("Emission", "all", "All angles: the highest of every direction, nothing hidden"),
           ("Emission", "sources", "By source: what each of them radiates alone"),
           ("Emission Angle", "sources", "Over the turntable angle, with the measured angles marked"),
           ("Emission Pattern", "", "By direction: polar cuts with the limit"),
           ("Emission Table", "", "Table of the highest peaks, with the share of each source"))
LIMIT_STYLE = json.dumps({"color": "#c0392b", "style": "Dashed"})
CLOSE = 10.0                    # dB, below it a board is not sure to pass: the uncertainty of a laboratory, and a few dB of the model
UNCERTAINTY = 6.3               # dB, of the field strength from 30 to 1000 MHz measured in a test lab (CISPR 16-4-2)


def limit_text(props: dict, distance: float) -> str:
    """The limit line in words: '30 dBµV/m to 230 MHz, 37 dBµV/m to 1 GHz', '42 falling to 35 dBµV/m at 230 MHz'."""
    if props.get("Limit") == "Custom":
        x, y = EM.limit_points(props)
        bands = [(a / 1e6, b / 1e6, u, v) for a, b, u, v in zip(x, x[1:], y, y[1:]) if b > a]
    else:
        bands = [b[:4] for b in EM.limit_bands(props, distance)]
    at = lambda x: f"{x:.4g} MHz" if x < 1000 else f"{x / 1000:.3g} GHz"  # noqa: E731
    parts = [f"{a:.3g} dBµV/m to {at(hi)}" if abs(a - b) < 0.01 else f"{a:.3g} {'falling' if b < a else 'rising'} to {b:.3g} dBµV/m at {at(hi)}"
             for (_, hi, a, b), after in zip(bands, bands[1:] + [None])
             if after is None or not (abs(a - b) < 0.01 and abs(after[2] - a) < 0.01 and abs(after[3] - a) < 0.01)]
    start = f"from {at(bands[0][0])}: " if bands and bands[0][0] > 30.01 else ""
    return start + ", ".join(parts[:8] + ["..."] * (len(parts) > 8)) or "none"


def site_text(props: dict, site: EM.Site) -> str:
    """The test in words: distance, heights, how the board lies and turns."""
    far = f"Antenna {site.distance:g} m away"
    if site.ground:
        lo, hi = site.scan[0], site.scan[-1]
        step = f" in steps of {site.scan[1] - lo:.3g} m" if str(props.get("HeightStep") or "").strip() and hi > lo else ""
        far += (f", {lo:g} to {hi:g} m high{step}" if hi > lo else f", {lo:g} m high") + f", board {site.height:g} m above a metal floor"
    else:
        far += " in free space, no floor (fully anechoic room)"
    n = None if site.measured is None else np.degrees(site.measured)
    turn = "one full turn" if n is None else f"one angle ({n[0]:.4g} deg)" if len(n) == 1 else \
        f"{len(n)} angles" + (f" ({', '.join(f'{x:.4g}' for x in n)} deg)" if len(n) <= 8 else "")
    return f"{far}, {EM.axis_name(site.R[:, 2])} axis of the model up, {EM.axis_name(site.R[:, 0])} side to the antenna at 0 deg, {turn}"


def setup_name(props: dict, taken) -> str:
    """'EN_55032_Class_B_10m', with a number when there is one already."""
    base = re.sub(r"\W+", "_", f"{props['Limit'] if props['Limit'] != 'None' else 'EMC'} {props['Distance']}").strip("_")
    return next(n for n in [base, *(f"{base}_{i}" for i in range(2, 999))] if n not in taken)


def sources(design) -> list[str]:
    """The names of the sources of a design that radiate on their own; [] with fewer than two."""
    from . import signals as SG
    s = SG.get(design)
    names = list(EM.groups(s, list(s["ports"]))) if s else []
    return names if len(names) > 1 else []


def quantities(design, kind: str) -> list[str]:
    """The quantities of an emission report on top of the fixed ones: the level and, in the table, the share of every source."""
    names = sources(design)
    return [EM.group_quantity(n) for n in names] + ([EM.group_quantity(n, "Share") for n in names] if kind == "Emission Table" else [])


def emission_report(kind: str, angles: str = "", design=None) -> tuple[list[str], dict]:
    """(traces, properties) of a new emission report: as at the test site, with the highest field of all angles (angles "all"),
    or with the level of every source of the design ("sources")."""
    more = quantities(design, kind) if design is not None else []
    own = [q for q in more if q.startswith("Emission_")]
    limit = {"trace:Limit": LIMIT_STYLE}
    if kind == "Emission Table":
        return [q for q in EM.QUANTITIES if q not in ("Emission", "RingingAllAngles")] + more[len(own):], {}
    if kind == "Emission Pattern":
        return ["Emission", *own, "Limit"], limit
    if kind == "Emission Angle":
        return ["Emission", *own, "Limit"] if angles == "sources" else ["EmissionHorizontal", "EmissionVertical", "EmissionAllAngles", "Limit"], limit
    if angles == "sources":
        return ["Emission", *own, "Limit"], {"xlog": "True", **limit}
    return ["EmissionAllAngles", "Emission", "Limit"] if angles == "all" else ["EmissionHorizontal", "EmissionVertical", "Limit"], {
        "xlog": "True", **limit}


def over_limit(r: dict, more=0.0, digits: int = 4, near: float = 0.02) -> str:
    """The frequencies where a result (solver.emission.emission) is over the limit line, with `more` dB on top: '50 MHz and 148 to 152 MHz';
    '' for none. near: places that are closer than this part of their frequency are one."""
    f = r["freq"][r["Margin"] - more < 0] / 1e6
    parts = np.split(f, np.flatnonzero(f[1:] > (1 + near) * f[:-1]) + 1) if len(f) else []
    ends = [[f"{float(f'{y:.{digits}g}'):g}" for y in (x[0], x[-1])] for x in parts[:5]]
    words = [f"{a} MHz" if a == b else f"{a} to {b} MHz" for a, b in ends]
    words += [f"{len(parts) - 5} more places"] if len(parts) > 5 else []
    return " and ".join([", ".join(words[:-1]), words[-1]] if words[1:] else words)


def ringing_text(r: dict, where: str = "") -> str:
    """What a ringing that is not in the signals could change at a result, in words; '' when there is nothing to add. where: how the plots
    show it."""
    if not r["ringing"]:
        return ""
    text = f"No ringing is entered{' for ' + ', '.join(r['quiet']) if r['quiet'] else ''}. It can add about {r['ringing']:g} dB " \
           f"{'to the level of sharp corners ' if r.get('round') else ''}around its frequency{where}"
    left = r["Margin"] - r["Ringing"]
    if not np.any(np.isfinite(left)):
        return text
    if np.nanmin(left) >= 0:
        return f"{text}: even then the board stays {np.nanmin(left):.1f} dB below the limit"
    return f"{text}: over the limit if it rings at {over_limit(r, r['Ringing'], 3, 0.15)}"         # a ringing is about that wide


def corner_text(r: dict) -> str:
    """A note where the board is close to the limit, or over it, at a frequency at which the sharp corners of entered edges say too much; else ''."""
    m = r["Margin"]
    if not r.get("sharp") or not np.any(np.isfinite(m)):
        return ""
    i = int(np.nanargmin(m))
    if m[i] >= CLOSE or r["freq"][i] < r["sharp"]:
        return ""
    return f"The edges are entered with sharp corners, so the level at {r['freq'][i] / 1e6:.4g} MHz is an upper bound. Those of real edges are round: a " \
           "corner time, or a waveform from an oscilloscope, shows how much lower it is"


def verdict(r: dict) -> str:
    """The result of an EMC test (solver.emission.emission) in words."""
    return ". ".join(x for x in (_verdict(r), ringing_text(r), corner_text(r)) if x)


def _verdict(r: dict) -> str:
    m = r["Margin"]
    if not np.any(np.isfinite(m)):
        return "No limit line to compare with"
    at = lambda i: f"{r['freq'][i] / 1e6:.4g} MHz"  # noqa: E731
    i = int(np.nanargmin(m))
    if m[i] < 0:
        text = f"Over the limit: by {-m[i]:.1f} dB at {at(i)}" + (f". Above the line: {over_limit(r)}" if np.sum(m < 0) > 1 else "")
    else:
        text = f"Below the limit: {m[i]:.1f} dB margin, closest at {at(i)}" + (
            f". That is less than the uncertainty of a measurement ({UNCERTAINTY:g} dB)" if m[i] < UNCERTAINTY else "")
    every = r["MarginAllAngles"]
    k = int(np.nanargmin(every))
    if every[k] < m[i] - 0.5:
        text += f". Other directions than those measured: {every[k]:.1f} dB margin at {at(k)}" if every[k] >= 0 else \
            f". Other directions than those measured are over the limit, by {-every[k]:.1f} dB at {at(k)}"
    return text
