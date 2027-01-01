"""Radiated emission of a design in operation: the field strength at the antenna of a test site against a limit line.

The ports carry the signals of Edit Sources (model/signals.py): a voltage or a current that repeats with the switching frequency,
or passive parts. For every harmonic the S-parameters give the waves into the ports, these the far field, and the far field
the field at the antenna: directly and reflected at the metal floor, for all antenna heights and with the board turned around
its vertical axis. The largest value counts, as in a measurement.

- E_antenna = E(direct) + E(image): the floor is a perfect conductor, the image of the board has the opposite horizontal
  and the same vertical field.
- The receiver has a bandwidth of 120 kHz up to 1 GHz and 1 MHz above. The amplitudes of the harmonics inside are added, which is
  the reading of a peak detector; quasi-peak and average readings are the same or lower.
- dBuV/m of the effective value.
- All angles: the highest field in any direction of the whole sphere, up and down included, for the worst orientation of the
  antenna, and doubled where the floor reflects. No angle, height or position of the board on the test site gives more.
- Ringing: how much a ringing could add that is not in the signals, see `ringing`.
An estimate for the board alone: cables, enclosure and the parts themselves radiate too and are not in the model.
"""
from __future__ import annotations

import math
import re

import numpy as np

from ..model import signals as SG

C0 = 299792458.0
F_LOW = 30e6                   # radiated emission is measured from here on
QUANTITIES = ("Emission", "EmissionHorizontal", "EmissionVertical", "Limit", "Margin", "AntennaHeight", "Azimuth", "EmissionAllAngles",
              "MarginAllAngles", "ElevationAllAngles", "AzimuthAllAngles", "EmissionFullTurn", "Ringing", "RingingAllAngles")
UNITS = {"Emission": "dBµV/m", "EmissionHorizontal": "dBµV/m", "EmissionVertical": "dBµV/m", "Limit": "dBµV/m",
         "Margin": "dB", "AntennaHeight": "m", "Azimuth": "deg", "EmissionAllAngles": "dBµV/m", "MarginAllAngles": "dB",
         "ElevationAllAngles": "deg", "AzimuthAllAngles": "deg", "EmissionFullTurn": "dBµV/m", "Ringing": "dB", "RingingAllAngles": "dB"}
MOST_HARMONICS = 1_000_000
READ_STEP = 10e3               # Hz between two readings of the receiver, a twelfth of its bandwidth
RINGING_TO = 500e6             # the highest frequency of a ringing: a loop of half a nanohenry; most half bridges ring at 30 to 300 MHz
# dBuV/m: {(from, to) in MHz: {distance in m: value}}, on a test site with a metal floor. Quasi-peak up to 1 GHz, average above, where
# the average limit is the stricter one
_ABOVE = {"A": {(1000, 3000): {3: 56}, (3000, 6000): {3: 60}}, "B": {(1000, 3000): {3: 50}, (3000, 6000): {3: 54}}}
_LIMITS = {
    "EN 55032 Class A": {(30, 230): {10: 40, 3: 50}, (230, 1000): {10: 47, 3: 57}, **_ABOVE["A"]},
    "EN 55032 Class B": {(30, 230): {10: 30, 3: 40}, (230, 1000): {10: 37, 3: 47}, **_ABOVE["B"]},
    # industrial equipment up to 20 kVA
    "EN 55011 Group 1 Class A": {(30, 230): {10: 40, 3: 50}, (230, 1000): {10: 47, 3: 57}},
    "EN 55011 Group 1 Class B": {(30, 230): {10: 30, 3: 40}, (230, 1000): {10: 37, 3: 47}},
    # given at 10 m; for another distance the standard has the formula of limit_line
    "EN IEC 61000-6-4": {(30, 230): {10: 40}, (230, 1000): {10: 47}, **_ABOVE["A"]},
    "EN IEC 61000-6-3": {(30, 230): {10: 30}, (230, 1000): {10: 37}, **_ABOVE["B"]},
    # 47 CFR 15.109 (a) and (b) in uV/m, each at the distance of the rule
    "FCC Part 15 Class A": {b: {10: 20 * math.log10(v)} for b, v in {(30, 88): 90, (88, 216): 150, (216, 960): 210, (960, 40000): 300}.items()},
    "FCC Part 15 Class B": {b: {3: 20 * math.log10(v)} for b, v in {(30, 88): 100, (88, 216): 150, (216, 960): 200, (960, 40000): 500}.items()},
}
# In a fully anechoic room, without a floor. A pair falls with the logarithm of the frequency from the first to the second value
_ROOM = {
    "EN 55032 Class A": {(30, 230): {3: (52, 45), 10: (42, 35)}, (230, 1000): {3: 52, 10: 42}, **_ABOVE["A"]},
    "EN 55032 Class B": {(30, 230): {3: (42, 35), 10: (32, 25)}, (230, 1000): {3: 42, 10: 32}, **_ABOVE["B"]},
    "EN 55011 Group 1 Class A": {(30, 230): {3: (52, 45)}, (230, 1000): {3: 52}},
    "EN 55011 Group 1 Class B": {(30, 230): {3: (42, 35)}, (230, 1000): {3: 42}},
    "EN IEC 61000-6-4": {(30, 230): {3: (52, 45)}, (230, 1000): {3: 52}, **_ABOVE["A"]},
    "EN IEC 61000-6-3": {(30, 230): {3: (42, 35)}, (230, 1000): {3: 42}, **_ABOVE["B"]},
}


class EmissionError(RuntimeError):
    pass


def limit_bands(props: dict, distance: float) -> list[tuple[float, float, float, float, float]]:
    """(from MHz, to MHz, dBuV/m at the start, at the end, the distance in m it is given at) of the limit line of a standard. Between
    its distances and the one of the setup the limit changes with 20 dB per decade."""
    kind = props.get("Limit", "None")
    table = (_ROOM.get(kind) if props.get("Site") == "Free space" else None) or _LIMITS.get(kind, {})
    out = []
    for (lo, hi), at in table.items():
        d = min(at, key=lambda x: abs(math.log(x / distance)))
        a, b = at[d] if isinstance(at[d], tuple) else (at[d], at[d])
        far = 20 * math.log10(d / distance)
        out.append((lo, hi, a + far, b + far, d))
    return out


def floor_missing(props: dict) -> str:
    """What to say when the test site has no floor and the standard no limits for such a site; '' otherwise."""
    kind = props.get("Limit", "None")
    if props.get("Site") != "Free space" or kind in _ROOM or kind not in _LIMITS:
        return ""
    return f"{kind} has limits for a test site with a metal floor only. Its reflection adds up to 6 dB to the level, which is missing in free space"


def limit_line(props: dict, distance: float, f) -> np.ndarray:
    """The limit (dBuV/m) at the frequencies f (Hz), nan where there is none."""
    f = np.atleast_1d(np.asarray(f, float))
    out = np.full(len(f), np.nan)
    if props.get("Limit", "None") == "Custom":
        x, y = limit_points(props)
        inside = (f >= x[0]) & (f <= x[-1])
        # two points at one frequency are a step: the lower value counts there
        out[inside] = np.minimum(np.interp(f[inside] * (1 - 1e-9), x, y), np.interp(f[inside] * (1 + 1e-9), x, y))
        return out
    for lo, hi, a, b, _ in reversed(limit_bands(props, distance)):       # reversed: 230 MHz and 1 GHz belong to the band below
        on = (f >= lo * 1e6 * (1 - 1e-9)) & (f <= hi * 1e6 * (1 + 1e-9))
        out[on] = a + (b - a) * np.log(f[on] / (lo * 1e6)) / math.log(hi / lo)
    return out


def limit_points(props: dict) -> tuple[np.ndarray, np.ndarray]:
    """(Hz, dBuV/m) of a custom limit line."""
    pts = []
    for part in str(props.get("LimitPoints", "")).replace("\n", ";").split(";"):
        v = part.replace(",", " ").split()
        if not v:
            continue
        try:
            pts.append((float(v[0]) * 1e6, float(v[1])))
        except (ValueError, IndexError):
            raise EmissionError(f"Limit points: '{part.strip()}' is not a frequency in MHz and a field in dBuV/m") from None
    if len(pts) < 2 or any(b[0] < a[0] for a, b in zip(pts, pts[1:])):
        raise EmissionError("Limit points: two or more points with rising frequencies are needed, for example '30 40; 230 40; "
                            "230 47; 1000 47'")
    a = np.array(pts)
    return a[:, 0], a[:, 1]


def _interpolate(x: np.ndarray, y: np.ndarray, at) -> np.ndarray:
    """Complex values y (first axis x) at other places: a cubic spline."""
    from scipy.interpolate import CubicSpline, make_interp_spline
    if len(x) == 1:
        return np.broadcast_to(y, (len(at),) + y.shape[1:])
    return (CubicSpline(x, y) if len(x) > 3 else make_interp_spline(x, y, k=1))(at)


def _slopes(x: np.ndarray) -> np.ndarray:
    """The matrix that makes of values at x their derivatives there, for the same spline as in _interpolate."""
    from scipy.interpolate import CubicSpline
    n = len(x)
    return (CubicSpline(x, np.eye(n))(x, 1) if n > 3 else np.zeros((n, n))).astype(np.float32)


def _hermite(x: np.ndarray, at: np.ndarray) -> tuple[slice, np.ndarray]:
    """(which x count, weights): the spline of _interpolate at the places `at` is weights @ [values, derivatives] at those x."""
    i = np.clip(np.searchsorted(x, at, side="right") - 1, 0, len(x) - 2)
    rows = slice(int(i.min()), int(i.max()) + 2)
    n, row, i0 = rows.stop - rows.start, np.arange(len(at)), i - rows.start
    h = x[i + 1] - x[i]
    t = (at - x[i]) / h
    W = np.zeros((len(at), 2 * n))
    if len(x) > 3:
        W[row, i0], W[row, i0 + 1] = (1 + 2 * t) * (1 - t) ** 2, t * t * (3 - 2 * t)
        W[row, n + i0], W[row, n + i0 + 1] = h * t * (1 - t) ** 2, h * t * t * (t - 1)
    else:                                               # straight lines, as in _interpolate
        W[row, i0], W[row, i0 + 1] = 1 - t, t
    return rows, W


# ---- the ports ------------------------------------------------------------------------------------------------------
class Ports:
    """The network of a solution and what its ports are connected to."""

    def __init__(self, st, design, ev, label: str):
        from .results import port_entries
        self.signals = SG.get(design)
        if self.signals is None or not SG._driven(self.signals):
            raise EmissionError("No port has a signal: enter the signals in Edit Sources > Signals")
        wrong = SG.check(design, ev)
        if wrong:                                       # everything that is missing, not one thing after the other
            raise EmissionError(f"Edit Sources > {wrong}" if wrong.startswith("Signals") else wrong)
        self.sp = st.sparams(label)
        if self.sp is None:
            raise EmissionError(f"No S-parameters for '{label}': analyze first")
        rows = port_entries(self.sp.get("ports") or [])
        if self.sp.get("terminals") or len(rows) != self.sp["S"].shape[1] or any(q.get("mode", 1) != 1 for q in rows):
            raise EmissionError("Signals need ports with one mode each and a Modal or Planar MoM solution")
        self.numbers = [int(q["number"]) for q in rows]
        name = {int(e.props.get("PortNumber", 0) or 0): e.name for e in design.ports()}
        self.names = [q.get("name") or name.get(n, str(n)) for q, n in zip(rows, self.numbers)]
        unknown = [n for n in self.signals["ports"] if n not in self.names]
        self.notes = [f"Signals of ports that the solution does not have: {', '.join(unknown)}"] if unknown else []
        self.ev, self.f = ev, np.asarray(self.sp["freq"], float)
        self.T = SG.period(self.signals, ev)

    def waves(self, f, conditions, S=None) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """(a, w, V, I) at the frequencies f, each (frequency, port): the waves into the ports for their reference impedances,
        those of the stored port fields (1 = 1 W), the voltages and the currents into the design. conditions: p, q, s
        with p V + q I = s; s with a third axis for several cases, the results have it, too."""
        from .terminals import wave_rows
        p, q, s = conditions
        f = np.atleast_1d(np.asarray(f, float))
        S = _interpolate(self.f, np.asarray(self.sp["S"], complex), f) if S is None else S
        n = S.shape[-1]

        def rows(z):
            z = np.asarray(z, complex)
            return z if z.ndim == 2 else np.tile(np.resize(z.ravel(), n), (len(self.f), 1))
        pw = self.sp.get("power_waves")
        z0 = _interpolate(self.f, rows(self.sp["z0"]), f)
        zr, k, zc = (np.array(x) for x in zip(*(wave_rows(z, np.zeros(n, bool) if pw is None else pw) for z in z0)))
        one = np.eye(n)
        toV = (one * zc[:, None, :] + zr[:, :, None] * S) / k[:, :, None]
        toI = (one - S) / k[:, :, None]
        M = p[:, :, None] * toV + q[:, :, None] * toI
        size = np.abs(M).max(-1, keepdims=True)
        try:
            if not np.all(size > 0):
                raise np.linalg.LinAlgError
            a = np.linalg.solve(M / size, (s if s.ndim == 3 else s[..., None]) / size)
        except np.linalg.LinAlgError:
            raise EmissionError("The signals contradict each other: with the voltages and currents of the ports there is no "
                                "solution, for example a current into a port that nothing is connected to") from None
        V, I = toV @ a, toI @ a
        z = self.sp.get("z0_solver")
        w = a
        if z is not None:
            r = np.sqrt(_interpolate(self.f, rows(z), f))[..., None]
            w = (V / r + r * I) / 2
        return tuple(x if s.ndim == 3 else x[..., 0] for x in (a, w, V, I))

    def harmonic(self, n) -> tuple:
        """What the ports are connected to at the harmonics n."""
        return SG.conditions(self.signals, self.names, self.ev, n, self.T, self.notes)


def _beside(P: Ports) -> float:
    """The range (Hz) in which a harmonic that is weak because of the duty cycle has strong ones at both sides: at 25 % every fourth one is
    zero, at 10 % every tenth. Dips up to this width are filled in the reports, see _upper."""
    return max(1e6, min(25, max(5, P.T / SG.shortest_pulse(P.signals, P.names, P.ev, P.T) + 1)) / P.T)


def _upper(levels: np.ndarray, width: int) -> np.ndarray:
    """The upper edge of levels (dB) over the frequency (first axis): over a dip narrower than width values a straight line from one side to the
    other. Peaks and slopes stay as they are."""
    from scipy.ndimage import grey_closing
    if width < 3 or len(levels) < 3:
        return levels
    if levels.ndim > 1:
        return np.stack([_upper(x, width) for x in levels.T], -1)

    def beyond(x: np.ndarray) -> np.ndarray:
        """What goes on beyond an end, x: the levels from there on. The level of the first top, which fills a dip at the end as well."""
        top = np.flatnonzero((x[:-1] >= x[1:]) & (np.r_[-np.inf, x[:-2]] <= x[:-1]))
        return np.full(width, x[top[0]] if top.size else -1e3)
    x = np.r_[beyond(levels[:width + 1]), levels, beyond(levels[:-width - 2:-1])]
    row, good = np.arange(len(levels)), grey_closing(x, width)[width:-width] - levels < 1e-6
    return np.maximum(levels, np.interp(row, row[good], levels[good]))


def port_waves(st, design, ev, label: str, f: float, only: str | None = None) -> tuple[dict[int, complex], int]:
    """({port number: wave in sqrt(W)}, harmonic number) of the signals at the frequency f of a solution, with the amplitudes of
    the harmonic next to f, or of a strong one beside it if this one is nearly zero: what field plots and far fields are drawn with. only: the
    signals of one of the groups, the other ports stay connected."""
    P = Ports(st, design, ev, label)
    n, far = max(1, round(f * P.T)), math.ceil(_beside(P) * P.T / 2)
    n = np.arange(max(1, n - far), n + far + 1)
    p, q, s = P.harmonic(n)
    if only is not None:
        s = s * groups(P.signals, P.names).get(only, np.zeros(len(P.names), bool))
    size = n[:, None] * np.abs(s)                           # times n: without the general fall of the spectrum
    size = (size / np.maximum(size.max(0), 1e-300)).sum(1)
    k = np.argsort(abs(n - f * P.T), kind="stable")         # the next one first
    k = k[0] if size[k[0]] >= 0.3 * size.max() else k[size[k] >= 0.9 * size.max()][0]
    a = P.waves([f], (p[k:k + 1], q[k:k + 1], s[k:k + 1]))[0][0]
    return {m: complex(x) for m, x in zip(P.numbers, a)}, int(n[k])


def harmonic_text(design, ev, n: int) -> str:
    """How a plot names its excitation: 'the signals, harmonic 3 (300 kHz)'."""
    f = n / SG.period(SG.get(design), ev)
    return f"the signals, harmonic {n} ({f / 1e6:.6g} MHz)"


def port_spectrum(st, design, ev, label: str, f_max: float | None = None) -> dict:
    """Voltage and current (effective values) of every port at the harmonics within the solved band."""
    P = Ports(st, design, ev, label)
    n = _numbers(P, 0.0, f_max)
    _, _, V, I = P.waves(n / P.T, P.harmonic(n))
    return {"freq": n / P.T, "names": P.names, "V": V, "I": I, "notes": P.notes}


def _numbers(P: Ports, low: float = 0.0, high: float | None = None) -> np.ndarray:
    lo, hi = max(P.f[0], low), min(P.f[-1], high or np.inf)
    n = np.arange(max(1, math.ceil(lo * P.T * (1 - 1e-9))), math.floor(hi * P.T * (1 + 1e-9)) + 1)
    if len(n) == 0:
        raise EmissionError(f"No harmonic of {1e-3 / P.T:.4g} kHz lies between {lo / 1e6:.4g} and {hi / 1e6:.4g} MHz, the solved "
                            "band: analyze a sweep, for example from 30 MHz to 1 GHz")
    if len(n) > MOST_HARMONICS:
        raise EmissionError(f"{len(n)} harmonics of {1e-3 / P.T:.4g} kHz up to {hi / 1e6:.4g} MHz are too many. Enter 1kHz as the switching "
                            "frequency: below about 20 kHz the reading depends on the edges, not on how often they come")
    return n


def ringing(f, size: float, corner=0.0) -> np.ndarray:
    """What a ringing can add (dB) at the frequencies f (Hz) to the emission of edges without any. The inductance of a loop and the capacitance
    of its switch are a resonant circuit. At its own frequency it raises the spectrum of an edge by its quality factor, `size` in dB, and above
    it lets less and less through. Which frequency that is the signals do not say: any up to RINGING_TO. corner: the corner time (s) of the edges.
    `size` counts from sharp corners: that an edge is round says nothing about a ringing that nobody has measured."""
    f = np.asarray(f, float)
    q, r = 10 ** (size / 20), np.maximum(f / RINGING_TO, 1.0)
    return np.maximum(20 * np.log10(np.maximum(np.pi * f * corner, 1.0)) - 20 * np.log10(np.hypot(1 - r * r, r / q)), 0.0)


# ---- the test site --------------------------------------------------------------------------------------------------
def axes(up: str, front: str) -> np.ndarray:
    """How the board lies, as the axes of the test site in the model (columns): the side that faces the antenna with the turntable at
    0 deg, the one at 90 deg, and up. A front that points up or down gives way to +X, or to +Y where X points up or down."""
    x, z = (np.eye(3)["XYZ".index(a[1])] * (1.0 if a[0] == "+" else -1.0) for a in (front, up))
    if x @ z:
        return axes(up, "+Y" if up[1] == "X" else "+X")
    return np.stack([x, np.cross(z, x), z], 1)


def axis_name(v) -> str:
    """'+X' of a direction along an axis of the model."""
    k = int(np.argmax(np.abs(v)))
    return ("+" if v[k] > 0 else "-") + "XYZ"[k]


class Site:
    """Distances, heights and directions of an emission setup."""

    def __init__(self, props: dict, ev, center=(0.0, 0.0, 0.0), size: float = 0.0, f_max: float = 1e9):
        self.distance = ev.length(props["Distance"])
        if not self.distance > 0:
            raise EmissionError("The distance must be positive")
        self.ground = props.get("Site") != "Free space"
        if self.ground:
            self.height = ev.length(props["TableHeight"])
            lo, hi = ev.length(props["ScanStart"]), ev.length(props["ScanStop"])
            if not (self.height > 0 and 0 < lo <= hi):
                raise EmissionError("The heights of the board and the antenna must be positive, from the lower to the higher one")
            text = str(props.get("HeightStep", "") or "").strip()
            rise = ev.length(text) if text else 0.1
            if not rise > 0:
                raise EmissionError("The height step must be positive")
            if text and hi > lo:                        # the heights of the measurement: from the lowest one up, and the highest
                self.scan = np.unique(np.r_[np.arange(lo, hi - 1e-6, rise), hi])
            else:
                self.scan = np.linspace(lo, hi, max(2, math.ceil((hi - lo) / rise) + 1)) if hi > lo else np.array([lo])
        else:
            self.height, self.scan = 0.0, np.array([0.0])
        self.R = R = axes(props.get("Up", "+Z"), props.get("Front", "+X"))
        # the board is turned in steps that follow its pattern
        step = min(10.0, math.degrees(C0 / f_max / 8 / size) if size > 0 else 10.0)
        fine = max(36, min(360, 2 * math.ceil(180 / step)))
        self.around = np.radians(np.linspace(0, 360, fine, endpoint=False))
        self.sphere = np.radians(np.linspace(0, 180, fine // 2 + 1))
        self.measured = None                            # the angles of the measurement, None: the whole turn
        text = str(props.get("AngleStep", "") or "").strip()
        if text:                                        # the angles of the measurement only
            turn = math.degrees(ev.angle(text))
            if not 0.5 <= turn <= 360:
                raise EmissionError("The turntable step must be between 0.5 and 360 degrees")
            first = math.degrees(ev.angle(str(props.get("AngleStart", "") or "0deg"))) % 360
            self.measured = np.radians(np.sort((first + np.arange(0, 360 - 1e-6, turn)) % 360))
        dz = self.scan - self.height
        self.r1, self.r2 = np.hypot(self.distance, dz), np.hypot(self.distance, self.scan + self.height)
        th = [np.arccos(dz / self.r1)]
        if self.ground:
            th.append(np.arccos(-(self.scan + self.height) / self.r2))
        self.theta = np.concatenate(th)
        self.center = R.T @ np.asarray(center, float)
        text = str(props.get("RingingAllowance", "10")).strip() or "0"
        try:
            self.ringing = float(ev.value(text[:-2] if text.lower().endswith("db") else text))
        except Exception as e:  # noqa: BLE001  (not an expression)
            raise EmissionError(f"Allowance for ringing: {e}") from e
        if not 0 <= self.ringing <= 60:
            raise EmissionError("The allowance for ringing must be between 0 and 60 dB")

    def waves(self, E: np.ndarray, f: float) -> np.ndarray:
        """(component, theta, phi) of the far field E (3, theta, phi) on the whole sphere, with the phases relative to the middle of
        the board; theta component first."""
        st, ct = np.sin(self.sphere)[:, None], np.cos(self.sphere)[:, None]
        cp, sp = np.cos(self.around), np.sin(self.around)
        shift = np.exp(-2j * np.pi * f / C0 * (st * (cp * self.center[0] + sp * self.center[1]) + ct * self.center[2]))
        return np.stack([ct * (E[0] * cp + E[1] * sp) - st * E[2], E[1] * cp - E[0] * sp]) * shift

    def rays(self, waves: np.ndarray) -> np.ndarray:
        """(..., ray, component, height, azimuth) from the waves (..., component, theta, phi): horizontal and vertical field that
        the direct and the reflected ray bring to the antenna, 1/r included, the phase of their paths left out."""
        E = _between(waves, self.theta)
        out = np.stack([E[..., 1, :, :], -np.sin(self.theta)[:, None] * E[..., 0, :, :]], -3)
        n = len(self.scan)
        rays = [out[..., :n, :] / self.r1[:, None]]
        if self.ground:
            rays.append(out[..., n:, :] / self.r2[:, None] * np.array([-1.0, 1.0])[:, None, None])
        return np.stack(rays, -4)

    def any_field(self, waves: np.ndarray, f: np.ndarray) -> np.ndarray:
        """|E| (V/m, effective value) in every direction with the antenna turned for the highest field: (frequency, theta, phi)."""
        a, b = waves[:, 0], waves[:, 1]
        E = np.sqrt((np.abs(a) ** 2 + np.abs(b) ** 2 + np.abs(a * a + b * b)) / 4)          # major axis of the ellipse / sqrt(2)
        if self.ground:                                 # the reflected ray at its best
            E[f <= 1e9 * (1 + 1e-9)] *= 2
        return E

    def field(self, rays: np.ndarray, f: np.ndarray) -> np.ndarray:
        """|E| (V/m, effective value) at the antenna: (frequency, component, height, azimuth)."""
        return np.abs(self.signal(rays, f)) / math.sqrt(2)

    def signal(self, rays: np.ndarray, f: np.ndarray) -> np.ndarray:
        """The complex field at the antenna (peak value), both rays together."""
        E = rays[:, 0]
        if self.ground:
            path = np.exp(-2j * np.pi * f[:, None] / C0 * (self.r2 - self.r1)).astype(rays.dtype)
            path[f > 1e9 * (1 + 1e-9)] = 0              # absorbers on the floor
            E = E + rays[:, 1] * path[:, None, :, None]
        return E


DEGREES = np.radians(np.arange(361.0))


def _turned(x: np.ndarray, angles=DEGREES) -> np.ndarray:
    """Fields at equal steps around the full circle (last axis), at other angles (rad): their Fourier series."""
    n = x.shape[-1]
    c = np.fft.fft(x, axis=-1) / n
    return c @ np.exp(1j * np.outer(np.fft.fftfreq(n, 1 / n), angles))


def _between(waves: np.ndarray, theta: np.ndarray) -> np.ndarray:
    """The waves (..., component, theta, phi) of Site.waves at other angles theta (rad): the steps of the sphere follow the pattern."""
    half = waves.shape[-1] // 2
    # over the pole theta goes on at the other side, where both unit vectors point the other way
    circle = np.concatenate([waves, -np.roll(waves, half, -1)[..., -2:0:-1, :]], -2)
    return _turned(circle.swapaxes(-1, -2), theta).swapaxes(-1, -2)


def _sphere(waves: np.ndarray) -> np.ndarray:
    """The waves (..., component, theta, phi) of Site.waves at every degree of theta (0 to 180) and phi (0 to 360)."""
    return _turned(_between(waves, DEGREES[:181]))


def groups(signals: dict, names: list[str]) -> dict[str, np.ndarray]:
    """What radiates on its own: {name: which of the ports `names`}, the driven ports with the same Group together."""
    out: dict[str, np.ndarray] = {}
    for k, n in enumerate(names):
        p = signals["ports"].get(n)
        if p and p.get("Drive") in SG.DRIVEN:
            out.setdefault(str(p.get("Group") or "").strip() or n, np.zeros(len(names), bool))[k] = True
    seen: dict[str, np.ndarray] = {}
    for n, m in out.items():                            # "SW+" and "SW-" have the same name in a report
        i, new = 2, n
        while group_quantity(new) in map(group_quantity, seen):
            new, i = f"{n} {i}", i + 1
        seen[new] = m
    return seen


def group_quantity(group: str, what: str = "Emission") -> str:
    """The name of a group in a report: Emission_A (its level alone) and Share_A (its part of the level of all)."""
    return f"{what}_{re.sub(r'[^0-9A-Za-z]+', '_', group)}"


def _extent(huy: dict) -> tuple[np.ndarray, float]:
    """Middle of the radiating body (model coordinates, m) and its largest dimension."""
    if "vis" in huy:
        from .farfield_post import symmetry_planes
        lo, hi = huy["vis"].min(1), huy["vis"].max(1)
        for _, ax, pos in symmetry_planes(huy):
            lo[ax], hi[ax] = min(lo[ax], 2 * pos - hi[ax]), max(hi[ax], 2 * pos - lo[ax])
    elif "outline" in huy:
        x0, y0, x1, y1 = huy["outline"]
        z = float(huy["board"][0])
        lo, hi = np.array([x0, y0, z]), np.array([x1, y1, z])
    else:                                               # solved before the outline was stored
        return np.zeros(3), 0.0
    return (lo + hi) / 2, float(np.max(hi - lo))


_last: tuple = (None, None)                             # the waves of the last solution: other signals and distances need the same ones


def _site_fields(st, label: str, huy: dict, site: Site, numbers: list[int], ks: list, progress=None) -> tuple[np.ndarray, np.ndarray]:
    """What every port radiates with 1 W, at the solved frequencies: at the antenna (freq, port, ray, component, height, azimuth), see
    Site.rays, and on the whole sphere (freq, port, component, theta, phi) at the distance of the site, see Site.waves."""
    global _last
    from .farfield_post import far_field_grid
    file = st.folder / f"huygens_{label}.npz"
    key = (str(file), file.stat().st_mtime_ns, tuple(numbers), *(np.asarray(x, float).tobytes() for x in (site.around, site.R, site.center)))
    if _last[0] != key:
        _last = (None, None)
        ff = far_field_grid(huy, site.sphere, site.around, site.R, progress=None if progress is None else lambda x: progress(0.6 * x))
        _last = key, np.array([[site.waves(ff[f"E_{k}_{m}"], x) for m in numbers] for k, x in ks], np.complex64)
    return site.rays(_last[1]).astype(np.complex64, order="C"), _last[1] / np.float32(site.distance)


def emission(st, design, ev, label: str, props: dict, progress=None) -> dict:
    """The emission of a solution with far fields at the harmonics of the signals: {"freq": Hz, the QUANTITIES, "notes"}."""
    P = Ports(st, design, ev, label)
    huy = st.npz(f"huygens_{label}.npz")
    if huy is None:
        raise EmissionError(f"'{label}' has no far fields: turn on 'Save far fields (all frequencies)' in the sweep and analyze")
    if ("planar" in huy and "board" not in huy) or "gnd_axis" in huy:
        raise EmissionError("The model has an infinite ground plane, so there is no field all around it. Set 'Board' to 'As "
                            "drawn' in the solution setup, or draw the ground as large as it is")
    from .farfield_post import stored_frequencies
    ks = stored_frequencies(huy)
    fs = np.array([f for _, f in ks])
    at = [int(np.argmin(abs(P.f - f))) for f in fs]
    if len(fs) < 2 or np.any(abs(P.f[at] - fs) > 1e-6 * fs):
        raise EmissionError("The emission needs far fields over a band: analyze a sweep, for example from 30 MHz to 1 GHz, with "
                            "'Save far fields (all frequencies)'")
    P.f = fs
    P.sp = {**P.sp, **{k: np.asarray(P.sp[k])[at] for k in ("S", "z0", "z0_solver") if P.sp.get(k) is not None
                       and np.ndim(P.sp[k]) > 1}}
    center, size = _extent(huy)
    site = Site(props, ev, center, size, fs[-1])
    n = _numbers(P, F_LOW)
    top = n[-1] / P.T
    reach = int((60e3 if top <= 1e9 * (1 + 1e-9) else 500e3) * 1.75 * P.T)
    # at the ends of the band the receiver hears the harmonics beside it as well: they count with the field at the end
    first, n = min(reach, int(n[0]) - 1), np.arange(max(1, n[0] - reach), n[-1] + reach + 1)
    last, f = len(n) - 1 - reach, np.clip(n / P.T, fs[0], fs[-1])
    read = np.arange(first, last + 1, max(1, int(READ_STEP * P.T)))  # the harmonics around which the receiver is read
    rays, ball = _site_fields(st, label, huy, site, P.numbers, ks, progress)
    if "closer" not in huy:                                         # else the solver has added frequencies where it matters
        _check_steps(P, rays, fs, "board" in huy)
    p, q, s = P.harmonic(n)
    wide = np.where(f <= 1e9 * (1 + 1e-9), 60e3, 500e3)             # half of the bandwidth, where the filter is 6 dB down

    parts = groups(P.signals, P.names)
    if len(parts) < 2:
        parts = {}
    # the allowance for ringing: for the edges whose ringing is open. Where all are, with the same corners, it is added to the result, else computed as
    # one more choice below
    quiet = SG.ringing_open(P.signals, P.names) if site.ringing else []
    rest = [x for x in P.names if x not in quiet and P.signals["ports"].get(x, {}).get("Drive") in SG.DRIVEN]
    corner = np.array([SG.corner_time(x, P.signals["ports"][x], ev) if x in quiet else 0.0 for x in P.names])
    round_, louder = corner.max(), np.isin(P.names, quiet)
    if not quiet or not rest and np.all(corner[louder] == round_):
        louder = None
    slope = _slopes(fs)

    def bound(a: int, b: int) -> tuple[int, int]:
        """The harmonics whose fields reach into the readings at a to b."""
        return max(0, a - reach), min(len(f), b + reach)

    # the waves at the ports: of all signals, then of every group alone, while the others stay connected with nothing from them
    choices = [None, *parts.values(), *([louder] if louder is not None else [])]

    def sent(part: slice) -> np.ndarray:
        """The signals (harmonic, port, choice) at a part of the harmonics."""
        up = None if louder is None else 10 ** (ringing(f[part][:, None], site.ringing, corner) / 20)
        return np.stack([s[part] if m is None else s[part] * (np.where(m, up, 1) if m is louder else m) for m in choices], -1)
    waves = np.concatenate([P.waves(f[x], (p[x], q[x], sent(x)))[1].astype(np.complex64) for x in (slice(i, i + 2000) for i in range(0, len(f), 2000))])

    def fields(a: int, b: int, r: np.ndarray, which) -> list[np.ndarray]:
        """The fields r (rays: at the antenna, ball: on the sphere) of the harmonics a to b, for each of the numbers `which` of the choices."""
        rows, W = _hermite(fs, f[a:b])                  # the spline between the solved frequencies: from the values and slopes at both ends
        near = slice(max(0, rows.start - 16), rows.stop + 16)
        x = np.concatenate([r[rows], (slope[rows, near] @ r[near].reshape(len(r[near]), -1)).reshape(
            (-1,) + r.shape[1:])])
        x = x.reshape(len(x) * len(P.names), -1)
        return [((W[:, :, None] * waves[a:b, None, :, k]).reshape(b - a, -1).astype(np.complex64) @ x).reshape((b - a,) + r.shape[2:])
                for k in which]

    def heard(rows: np.ndarray) -> np.ndarray:
        """The filter of the receiver around the harmonics rows: how much of every harmonic in bound(...) it lets through."""
        apart = abs(rows[:, None] - np.arange(*bound(rows[0], rows[-1] + 1))) / P.T
        return np.where(apart <= 1.75 * wide[rows, None], 2.0 ** -((apart / wide[rows, None]) ** 2), 0.0).astype(np.float32)

    def received(E: np.ndarray, size, rows: np.ndarray, change=None) -> np.ndarray:
        """What the receiver shows at the harmonics rows, from the fields of those that reach into its filter: all of them added up in
        phase. change: applied to the fields before their size is taken."""
        x = size(E if change is None else change(E).astype(np.complex64), f[slice(*bound(rows[0], rows[-1] + 1))])
        return (heard(rows) @ x.reshape(len(x), -1)).reshape((len(rows),) + x.shape[1:])

    def nearest(at: float) -> int:
        """The harmonic next to a frequency (Hz) that is not in a dip."""
        return int(read[strong[np.argmin(abs(f[read] - at))]])

    def reading(k: int, r: np.ndarray, which: int = 0, change=None) -> np.ndarray:
        """What the receiver shows (V/m) at the harmonic k: (component, height, azimuth) at the test site, (theta, phi) for all directions."""
        return received(fields(*bound(k, k + 1), r, [which])[0], site.any_field if r is ball else site.field, np.array([k]), change)[0]

    at_steps = None if site.measured is None else lambda x: _turned(x, site.measured)
    turns = site.around if site.measured is None else site.measured
    best, every, whole = np.zeros((len(read), 2)), np.zeros(len(read)), np.zeros(len(read))
    alone = {n: np.zeros(len(read)) for n in parts}
    rung, rung_every = np.zeros(len(read)), np.zeros(len(read))
    where, place = np.zeros((len(read), 2), int), np.zeros(len(read), int)
    step = max(32, 4 * reach // (read[1] if read[1:].size else 1), min(120, int(4e6 / rays[0, 0].size)))
    for a in range(0, len(read), step):
        rows = read[a:a + step]
        b, ends = a + len(rows), bound(rows[0], rows[-1] + 1)
        around = fields(*ends, ball, [0] if louder is None else [0, len(choices) - 1])
        if louder is not None:
            rung_every[a:b] = received(around[1], site.any_field, rows).reshape(b - a, -1).max(-1)
        around = received(around[0], site.any_field, rows)
        E = fields(*ends, rays, range(len(choices)))
        if louder is not None:
            rung[a:b] = received(E[-1], site.field, rows, at_steps).reshape(b - a, -1).max(-1)
        tot = received(E[0], site.field, rows)
        whole[a:b] = tot.reshape(b - a, -1).max(-1)
        if at_steps is not None:
            tot = received(E[0], site.field, rows, at_steps)
        for n, x in zip(parts, E[1:]):
            alone[n][a:b] = received(x, site.field, rows, at_steps).reshape(b - a, -1).max(-1)
        flat = tot.reshape(b - a, 2, -1)
        where[a:b], best[a:b] = flat.argmax(-1), flat.max(-1)
        flat = around.reshape(b - a, -1)
        place[a:b], every[a:b] = flat.argmax(-1), flat.max(-1)
        if progress is not None:
            progress(0.6 + 0.4 * b / len(read))
    db = lambda x: 20 * np.log10(np.maximum(x, 1e-15) * 1e6)  # noqa: E731
    row, fill = np.arange(len(read)), math.ceil(_beside(P) * P.T / (read[1] - read[0] if len(read) > 1 else 1)) | 1
    if any(p["Waveform"] != "Data" and p["Spectrum"] == "Exact" for p in SG._driven(P.signals).values()):
        fill = 1

    def outside(depth: np.ndarray) -> np.ndarray:
        """For every reading the next one that is not in a dip."""
        good = np.flatnonzero(depth < 1)
        return good[np.minimum(np.searchsorted(good, row), len(good) - 1)]
    # every fourth harmonic is zero at 25 %, but no converter keeps its duty cycle that exactly: the upper edge counts, as with the edges
    raw, raw_every = db(best), db(every)
    level, every, whole = _upper(raw, fill), _upper(raw_every, fill), _upper(db(whole), fill)
    alone = {n: _upper(db(x), fill) for n, x in alone.items()}
    dip, dip_every, pol = level.max(1) - raw.max(1), every - raw_every, level.argmax(1)
    strong = outside(np.minimum(dip, dip_every))
    if louder is None and not round_:
        rung = rung_every = ringing(f[read], site.ringing) if quiet else np.zeros(len(read))
    else:
        add = ringing(f[read], site.ringing, round_)
        up, up_every = (raw.max(1) + add, raw_every + add) if louder is None else (db(rung), db(rung_every))
        rung, rung_every = (np.maximum(_upper(x, fill) - y, 0) for x, y in ((up, level.max(1)), (up_every, every)))
    h, az = np.divmod(where[outside(dip), pol], len(turns))
    th, ph = np.divmod(place[outside(dip_every)], len(site.around))

    def over_azimuth(at: float, height: float | None = None) -> dict:
        """The level at every degree of the turntable, at the harmonic next to a frequency (Hz): the highest over the antenna
        heights or at one of them (m); for all directions the highest over the elevation. measured: the angles of the
        measurement (deg), None for the whole turn."""
        k = nearest(at)
        x, y = (reading(k, r, 0, _turned) for r in (rays, ball))
        rows = slice(None) if height is None else [int(np.argmin(abs(site.scan - height)))]
        x, used = x[:, rows], site.scan[rows]
        lim = float(limit_line(props, site.distance, f[k])[0])
        hv, up = db(x.max(1)), x.argmax(1)
        out = {"freq": float(f[k]), "Azimuth": np.arange(361.0), "EmissionHorizontal": hv[0], "EmissionVertical": hv[1],
               "Emission": hv.max(0), "EmissionFullTurn": hv.max(0), "EmissionAllAngles": db(y.max(0)), "Limit": np.full(361, lim),
               "Margin": lim - hv.max(0), "AntennaHeight": used[np.where(hv[1] >= hv[0], up[1], up[0])],
               "measured": None if site.measured is None else np.round(np.degrees(site.measured), 9)}
        for i, n in enumerate(parts, 1):
            out[group_quantity(n)] = db(reading(k, rays, i, _turned)[:, rows].max((0, 1)))
        out["Ringing"] = out["RingingAllAngles"] = np.full(361, float(ringing(f[k], site.ringing, round_)) if quiet else 0.0)
        if louder is not None:
            last = len(choices) - 1
            out["Ringing"] = np.maximum(db(reading(k, rays, last, _turned)[:, rows].max((0, 1))) - out["Emission"], 0)
            out["RingingAllAngles"] = np.maximum(db(reading(k, ball, last, _turned).max(0)) - out["EmissionAllAngles"], 0)
        return out

    def pattern(at: float) -> dict:
        """The field (V/m, effective value) in every direction at the harmonic next to a frequency (Hz), at the distance and with
        the floor of the setup: theta 0 to 180 deg (0: up) and phi 0 to 360 deg (0: where the antenna is at azimuth 0) in steps
        of a degree. all: of all signals together, parts: of every group alone. R: the axes of the site in the model."""
        k = nearest(at)
        return {"freq": float(f[k]), "all": reading(k, ball, 0, _sphere), "parts": {n: reading(k, ball, i, _sphere) for i, n in enumerate(parts, 1)}, "R": site.R,
                "limit": 1e-6 * 10 ** (float(limit_line(props, site.distance, f[k])[0]) / 20)}

    def shares(k: int) -> dict[str, float]:
        """What every group adds to the highest level at the number k of the result, in percent of it. Together 100; a negative one
        weakens the field of the others. Of every harmonic that the receiver hears there the part in phase with the whole field."""
        k = strong[k]
        h, a = np.unravel_index(where[k, pol[k]], (len(site.scan), len(turns)))
        ends = bound(read[k], read[k] + 1)
        E = [site.signal(x if at_steps is None else at_steps(x), f[slice(*ends)])[:, pol[k], h, a] for x in fields(*ends, rays, range(len(choices)))]
        size = np.maximum(np.abs(E[0]), 1e-30)
        w = heard(read[k:k + 1])[0]
        return {n: float(100 * np.sum(w * (x * np.conj(E[0])).real / size) / max(np.sum(w * size), 1e-30)) for n, x in zip(parts, E[1:])}

    limit = limit_line(props, site.distance, f[read])
    if fs[-1] < 1e9 * (1 - 1e-6) or fs[0] > F_LOW * (1 + 1e-6):
        P.notes.append(f"The sweep covers {fs[0] / 1e6:.4g} to {fs[-1] / 1e6:.4g} MHz, not all of 30 MHz to 1 GHz")
    P.notes += SG.hints(P.signals, P.names, ev, P.T, ringing=False) + SG.known(P.signals, ev, P.T, top)
    if floor_missing(props):
        P.notes.append(floor_missing(props))
    # reactive near field of a small source, 1/(kr)^2 against 1: about 1 dB at 3 m and 30 MHz
    kr = 2 * np.pi * f[first] / C0 * site.distance
    if kr < 3:
        P.notes.append(f"The antenna is in the transition to the near field below {3 * C0 / (2 * np.pi * site.distance) / 1e6:.0f} "
                       f"MHz; the far field used here is up to {20 * math.log10(1 + 0.5 / kr ** 2):.1f} dB off there")
    return {"freq": f[read], "harmonics": last + 1 - first, "Emission": level.max(1), "EmissionHorizontal": level[:, 0], "EmissionVertical": level[:, 1],
            "Limit": limit, "Margin": limit - level.max(1), "AntennaHeight": site.scan[h], "Azimuth": np.degrees(turns[az]),
            "EmissionAllAngles": every, "MarginAllAngles": limit - every, "ElevationAllAngles": 90 - np.degrees(site.sphere[th]),
            "AzimuthAllAngles": np.where((th == 0) | (th == len(site.sphere) - 1), 0.0, np.degrees(site.around[ph])), "over_azimuth": over_azimuth,
            "EmissionFullTurn": whole, **{group_quantity(n): x for n, x in alone.items()}, "groups": list(parts), "shares": shares,
            "Ringing": rung, "RingingAllAngles": rung_every, "ringing": site.ringing if quiet else 0.0, "quiet": quiet if rest else [], "round": bool(round_),
            "sharp": SG.sharp_from(P.signals, P.names, ev), "pattern": pattern, "angles": None if site.measured is None else np.degrees(site.measured),
            "bytes": rays.nbytes + ball.nbytes, "Vertical": pol == 1, "period": P.T, "solved": fs, "notes": P.notes}


def _check_steps(P: Ports, rays: np.ndarray, fs: np.ndarray, board: bool = False) -> None:
    """A note when the sweep is too coarse to interpolate: the solved points between every other one, from those. board: solved by the
    planar solver as drawn, which can add frequencies itself."""
    if len(fs) < 7:
        P.notes.append("The sweep has few frequencies; between them the emission is interpolated")
        return
    half, mid = np.arange(0, len(fs), 2), np.arange(1, len(fs) - 1, 2)
    p = np.array([[P.signals["ports"].get(n, {}).get("Drive", "Open") not in ("Open", "Current") for n in P.names]] * len(mid), complex)
    q = np.zeros_like(p)
    for k, n in enumerate(P.names):
        d = P.signals["ports"].get(n, {}).get("Drive", "Open")
        q[:, k] = 1 if d in ("Open", "Current") else 0 if d == "Voltage" else SG.impedance(P.signals["ports"][n], P.ev, fs[mid])
    s = np.tile([P.signals["ports"].get(n, {}).get("Drive") in SG.DRIVEN for n in P.names], (len(mid), 1)).astype(complex)
    S = np.asarray(P.sp["S"], complex)
    size = lambda R, w: np.sqrt((np.abs(np.einsum("fp...,fp->f...", R, w)) ** 2).reshape(len(mid), -1).sum(1))  # noqa: E731
    a = size(rays[mid], P.waves(fs[mid], (p, q, s), S[mid])[1])
    b = size(_interpolate(fs[half], rays[half], fs[mid]), P.waves(fs[mid], (p, q, s), _interpolate(fs[half], S[half], fs[mid]))[1])
    off = np.abs(20 * np.log10(np.maximum(b, 1e-300) / np.maximum(a, 1e-300)))
    if off.max() > 3:                                   # with every other point; with all of them the error is far smaller
        P.notes.append(f"Around {fs[mid][off.argmax()] / 1e6:.4g} MHz the emission changes quickly between the frequencies of the "
                       "sweep: " + ("turn on 'More frequencies at narrow resonances' in the sweep and analyze again" if board else "use more points there"))


def worst(res: dict, count: int = 6, every: bool = False) -> list[dict]:
    """The highest peaks against the limit (without a limit: the highest ones): each is the highest within 10 % of its
    frequency to both sides. every: of all angles instead of the test site."""
    more = "AllAngles" if every else ""
    m = res["Margin" + more] if np.any(np.isfinite(res["Margin"])) else -res["Emission" + more]
    m, f = np.where(np.isfinite(m), m, np.inf), res["freq"]
    out: list[int] = []
    for i in np.argsort(m, kind="stable"):
        if not np.isfinite(m[i]) or len(out) == count:
            break
        near = slice(np.searchsorted(f, f[i] / 1.1), np.searchsorted(f, f[i] * 1.1, side="right"))
        if m[i] <= m[near].min() and all(not f[i] / 1.1 <= f[j] <= f[i] * 1.1 for j in out):
            out.append(int(i))
    return [{"freq": float(res["freq"][i]), "polarization": "vertical" if res["Vertical"][i] else "horizontal",
             **{k: float(res[k][i]) for k in QUANTITIES}} for i in out]
