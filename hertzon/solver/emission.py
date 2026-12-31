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
An estimate for the board alone: cables, enclosure and the parts themselves radiate too and are not in the model.
"""
from __future__ import annotations

import math

import numpy as np

from ..model import signals as SG

C0 = 299792458.0
F_LOW = 30e6                   # radiated emission is measured from here on
QUANTITIES = ("Emission", "EmissionHorizontal", "EmissionVertical", "Limit", "Margin", "AntennaHeight", "Azimuth")
UNITS = {"Emission": "dBµV/m", "EmissionHorizontal": "dBµV/m", "EmissionVertical": "dBµV/m", "Limit": "dBµV/m",
         "Margin": "dB", "AntennaHeight": "m", "Azimuth": "deg"}
MOST_HARMONICS = 200_000
# dBuV/m at a distance in m: ((from, to, value) in MHz ...). Quasi-peak up to 1 GHz, average above, where the average limit is
# the stricter one
_LIMITS = {
    "EN 55032 Class A": {10: ((30, 230, 40), (230, 1000, 47)), 3: ((30, 230, 50), (230, 1000, 57), (1000, 3000, 56), (3000, 6000, 60))},
    "EN 55032 Class B": {10: ((30, 230, 30), (230, 1000, 37)), 3: ((30, 230, 40), (230, 1000, 47), (1000, 3000, 50), (3000, 6000, 54))},
}
_UP = {"X": (1, 2, 0), "Y": (2, 0, 1), "Z": (0, 1, 2)}      # model axes that become x, y and up on the site


class EmissionError(RuntimeError):
    pass


def limit_line(props: dict, distance: float, f) -> np.ndarray:
    """The limit (dBuV/m) at the frequencies f (Hz), nan where there is none. Between the distances of the standard and the
    one of the setup it changes with 20 dB per decade."""
    f = np.atleast_1d(np.asarray(f, float))
    out = np.full(len(f), np.nan)
    kind = props.get("Limit", "None")
    if kind == "Custom":
        x, y = limit_points(props)
        inside = (f >= x[0]) & (f <= x[-1])
        # two points at one frequency are a step: the lower value counts there
        out[inside] = np.minimum(np.interp(f[inside] * (1 - 1e-9), x, y), np.interp(f[inside] * (1 + 1e-9), x, y))
        return out
    table = _LIMITS.get(kind)
    if table is None:
        return out
    near = 3 if distance < 5.5 else 10                  # nearer to 3 m on a logarithmic scale
    bands = [(near, *b) for b in table[near]]
    if near == 10:                                      # above 1 GHz the limits are given at 3 m only
        bands += [(3, *b) for b in table[3] if b[0] >= 1000]
    for d, lo, hi, v in reversed(bands):                # reversed: at 230 MHz and 1 GHz the lower limit counts
        out[(f >= lo * 1e6 * (1 - 1e-9)) & (f <= hi * 1e6 * (1 + 1e-9))] = v + 20 * math.log10(d / distance)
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


# ---- the ports ------------------------------------------------------------------------------------------------------
class Ports:
    """The network of a solution and what its ports are connected to."""

    def __init__(self, st, design, ev, label: str):
        from .results import port_entries
        self.signals = SG.get(design)
        if self.signals is None or not SG._driven(self.signals):
            raise EmissionError("No port has a signal: enter the signals in Edit Sources > Signals")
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
        with p V + q I = s."""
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
            a = np.linalg.solve(M / size, (s / size[..., 0])[..., None])[..., 0]
        except np.linalg.LinAlgError:
            raise EmissionError("The signals contradict each other: with the voltages and currents of the ports there is no "
                                "solution, for example a current into a port that nothing is connected to") from None
        V, I = (np.einsum("fij,fj->fi", X, a) for X in (toV, toI))
        z = self.sp.get("z0_solver")
        if z is None:
            return a, a, V, I
        r = np.sqrt(_interpolate(self.f, rows(z), f))
        return a, (V / r + r * I) / 2, V, I

    def harmonic(self, n) -> tuple:
        """What the ports are connected to at the harmonics n."""
        return SG.conditions(self.signals, self.names, self.ev, n, self.T, self.notes)


def port_waves(st, design, ev, label: str, f: float) -> tuple[dict[int, complex], int]:
    """({port number: wave in sqrt(W)}, harmonic number) of the signals at the frequency f of a solution, with the amplitudes of
    the harmonic next to f: what field plots and far fields are drawn with."""
    P = Ports(st, design, ev, label)
    n = max(1, round(f * P.T))
    a = P.waves([f], P.harmonic([n]))[0][0]
    return {m: complex(x) for m, x in zip(P.numbers, a)}, n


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
        raise EmissionError(f"{len(n)} harmonics of {1e-3 / P.T:.4g} kHz up to {hi / 1e6:.4g} MHz are too many")
    return n


# ---- the test site --------------------------------------------------------------------------------------------------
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
            self.scan = np.linspace(lo, hi, max(2, math.ceil((hi - lo) / 0.1) + 1)) if hi > lo else np.array([lo])
        else:
            self.height, self.scan = 0.0, np.array([0.0])
        up = props.get("Up", "+Z")
        x, y, z = _UP[up[1]]
        R = np.zeros((3, 3))
        R[x, 0], R[y, 1], R[z, 2] = 1.0, 1.0, 1.0
        if up[0] == "-":
            R[:, 1:] *= -1
        self.R = R
        # the board is turned in steps that follow its pattern
        step = min(15.0, math.degrees(C0 / f_max / 4 / size) if size > 0 else 15.0)
        self.azimuth = np.radians(np.linspace(0, 360, max(24, min(360, math.ceil(360 / step))), endpoint=False))
        dz = self.scan - self.height
        self.r1, self.r2 = np.hypot(self.distance, dz), np.hypot(self.distance, self.scan + self.height)
        th = [np.arccos(dz / self.r1)]
        if self.ground:
            th.append(np.arccos(-(self.scan + self.height) / self.r2))
        self.theta = np.concatenate(th)
        self.center = R.T @ np.asarray(center, float)

    def rays(self, E: np.ndarray, f: float) -> np.ndarray:
        """(ray, component, height, azimuth) from the far field E (3, theta, azimuth): horizontal and vertical field that
        the direct and the reflected ray bring to the antenna, 1/r included, the phase of their paths left out."""
        cp, sp = np.cos(self.azimuth), np.sin(self.azimuth)
        st, ct = np.sin(self.theta)[:, None], np.cos(self.theta)[:, None]
        shift = np.exp(-2j * np.pi * f / C0 * (st * (cp * self.center[0] + sp * self.center[1]) + ct * self.center[2]))
        out = np.stack([(E[1] * cp - E[0] * sp) * shift, E[2] * shift])            # (component, theta, azimuth)
        n = len(self.scan)
        rays = [out[:, :n] / self.r1[:, None]]
        if self.ground:
            rays.append(out[:, n:] / self.r2[:, None] * np.array([-1.0, 1.0])[:, None, None])
        return np.stack(rays)

    def field(self, rays: np.ndarray, f: np.ndarray) -> np.ndarray:
        """|E| (V/m, effective value) at the antenna: (frequency, component, height, azimuth)."""
        E = rays[:, 0]
        if self.ground:
            path = np.exp(-2j * np.pi * f[:, None] / C0 * (self.r2 - self.r1))
            path[f > 1e9 * (1 + 1e-9)] = 0              # absorbers on the floor
            E = E + rays[:, 1] * path[:, None, :, None]
        return np.abs(E) / math.sqrt(2)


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


def emission(st, design, ev, label: str, props: dict, progress=None) -> dict:
    """The emission of a solution with far fields at the harmonics of the signals: {"freq": Hz, the QUANTITIES, "notes"}."""
    P = Ports(st, design, ev, label)
    huy = st.npz(f"huygens_{label}.npz")
    if huy is None:
        raise EmissionError(f"'{label}' has no far fields: turn on 'Save far fields (all frequencies)' in the sweep and analyze")
    if ("planar" in huy and "board" not in huy) or "gnd_axis" in huy:
        raise EmissionError("The model has an infinite ground plane, so there is no field all around it. Set 'Board' to 'As "
                            "drawn' in the solution setup, or draw the ground as large as it is")
    from .farfield_post import far_field_grid, stored_frequencies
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
    f = n / P.T
    ff = far_field_grid(huy, site.theta, site.azimuth, site.R,
                        progress=None if progress is None else lambda x: progress(0.6 * x))
    rays = np.array([[site.rays(ff[f"E_{k}_{m}"], x) for m in P.numbers] for k, x in ks])    # (freq, port, ray, comp, h, az)
    _check_steps(P, rays, fs)
    p, q, s = P.harmonic(n)
    wide = np.where(f <= 1e9 * (1 + 1e-9), 60e3, 500e3)             # half of the bandwidth, where the filter is 6 dB down
    reach = [int(w * 1.75 * P.T) for w in (60e3, 500e3)]
    reach = max(reach) if f[-1] > 1e9 * (1 + 1e-9) else reach[0]
    best = np.zeros((len(f), 2))
    where = np.zeros((len(f), 2), int)
    step = max(32, int(4e6 / (rays[0].size + 1)))
    for a in range(0, len(f), step):
        b = min(len(f), a + step)
        i0, i1 = max(0, a - reach), min(len(f), b + reach)
        g = f[i0:i1]
        w = P.waves(g, (p[i0:i1], q[i0:i1], s[i0:i1]))[1]
        E = site.field(np.einsum("fp...,fp->f...", _interpolate(fs, rays, g), w), g)
        tot = np.zeros((b - a,) + E.shape[1:])
        for d in range(-reach, reach + 1):
            j = np.arange(a, b) + d
            ok = (j >= i0) & (j < i1)
            weight = np.where(abs(d) / P.T <= 1.75 * wide[a:b], 2.0 ** -((d / P.T / wide[a:b]) ** 2), 0.0)
            tot[ok] += weight[ok][:, None, None, None] * E[j[ok] - i0]
        flat = tot.reshape(b - a, 2, -1)
        where[a:b], best[a:b] = flat.argmax(-1), flat.max(-1)
        if progress is not None:
            progress(0.6 + 0.4 * b / len(f))
    level = 20 * np.log10(np.maximum(best, 1e-15) * 1e6)
    pol = level.argmax(1)
    row = np.arange(len(f))
    h, az = np.divmod(where[row, pol], len(site.azimuth))
    limit = limit_line(props, site.distance, f)
    if fs[-1] < 1e9 * (1 - 1e-6) or fs[0] > F_LOW * (1 + 1e-6):
        P.notes.append(f"The sweep covers {fs[0] / 1e6:.4g} to {fs[-1] / 1e6:.4g} MHz, not all of 30 MHz to 1 GHz")
    # reactive near field of a small source, 1/(kr)^2 against 1: about 1 dB at 3 m and 30 MHz
    kr = 2 * np.pi * f[0] / C0 * site.distance
    if kr < 3:
        P.notes.append(f"The antenna is in the transition to the near field below {3 * C0 / (2 * np.pi * site.distance) / 1e6:.0f} "
                       f"MHz; the far field used here is up to {20 * math.log10(1 + 0.5 / kr ** 2):.1f} dB off there")
    return {"freq": f, "Emission": level.max(1), "EmissionHorizontal": level[:, 0], "EmissionVertical": level[:, 1],
            "Limit": limit, "Margin": limit - level.max(1), "AntennaHeight": site.scan[h], "Azimuth": np.degrees(site.azimuth[az]),
            "Vertical": pol == 1, "period": P.T, "solved": fs, "notes": P.notes}


def _check_steps(P: Ports, rays: np.ndarray, fs: np.ndarray) -> None:
    """A note when the sweep is too coarse to interpolate: the solved points between every other one, from those."""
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
                       "sweep: use more points there")


def worst(res: dict, count: int = 6) -> list[dict]:
    """The highest peaks against the limit (without a limit: the highest ones): each is the highest within 10 % of its
    frequency to both sides."""
    m = res["Margin"] if np.any(np.isfinite(res["Margin"])) else -res["Emission"]
    m, f = np.where(np.isfinite(m), m, np.inf), res["freq"]
    out: list[int] = []
    for i in np.argsort(m, kind="stable"):
        if not np.isfinite(m[i]) or len(out) == count:
            break
        near = slice(np.searchsorted(f, f[i] / 1.1), np.searchsorted(f, f[i] * 1.1, side="right"))
        if m[i] <= m[near].min() and all(not f[i] / 1.1 <= f[j] <= f[i] * 1.1 for j in out):
            out.append(int(i))
    return [{"freq": float(res["freq"][i]), "polarization": "vertical" if res["Vertical"][i] else "horizontal",
             **{k: float(res[k][i]) for k in ("Emission", "Limit", "Margin", "AntennaHeight", "Azimuth")}} for i in out]
