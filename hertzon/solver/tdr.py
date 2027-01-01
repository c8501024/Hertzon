"""TDR: the impedance along a line, connector or launch over time, from the S-parameters of a sweep.

The reflection S(i,i), referred to one real impedance at every port, is windowed (Kaiser) and goes through an inverse
FFT; its running sum is the response rho(t) to a voltage step, and Z(t) = Zref (1 + rho) / (1 - rho). The time is the
round trip: there and back. Nothing of the solver is used, only its stored results.

A 3D sweep has no value at 0 Hz. With a sweep that starts at its step size this is the only one missing, and causality
gives it: nothing returns before the step is launched, so the response at t < 0 is zero. A sweep that starts higher
leaves more values open, and the impedance then drifts by many ohm; it is refused. The frequency step sets the time
after which the trace repeats (1 / step): what returns later folds back to the start, which is checked as well."""
from __future__ import annotations

import numpy as np

BETA = 6.0              # Kaiser window: side lobes of the step response below 0.1 %
OVER = 8                # points of the trace per half period of the highest frequency
MIN_POINTS = 20         # frequencies below which there is no time between the rise and the repetition
FOLDED = 0.004          # reflection left where nothing may return: about 0.4 ohm at 50 ohm
START_TOL = 0.02        # how far the start of a sweep may be off its step (10 MHz to 10 GHz with 1001 points)


class TdrError(ValueError):
    """The sweep gives no impedance over time; the message says which one is needed."""


def ghz(f: float) -> str:
    """A frequency as it is typed into a sweep: 0.1GHz, 12.5MHz."""
    return f"{f / 1e9:.4g}GHz" if f >= 0.9995e8 else f"{f / 1e6:.4g}MHz"


def round_down(f: float) -> float:
    """The next lower frequency with the digits 1, 2 or 5: a step to type into a sweep."""
    p = 10.0 ** np.floor(np.log10(f))
    return float(next(d * p for d in (5, 2, 1) if d * p <= f * (1 + 1e-9)))


def frequency_step(f) -> float:
    """The step of a sweep that TDR can use: evenly spaced and starting at its step. Else TdrError."""
    f = np.asarray(f, float).ravel()
    if len(f) < 2:
        raise TdrError("TDR needs a sweep over frequency, for example from 0.1GHz to 20GHz in steps of 0.1GHz.")
    d = np.diff(f)
    df = float((f[-1] - f[0]) / (len(f) - 1))
    if df <= 0 or np.any(np.abs(d - df) > 1e-3 * df):
        step = round_down(max(float(np.min(d)), f[-1] / 1000) if np.min(d) > 0 else f[-1] / 200)
        raise TdrError(f"TDR needs evenly spaced frequencies. Solve a linear sweep from {ghz(step)} to {ghz(f[-1])} in "
                       f"steps of {ghz(step)}.")
    if abs(f[0] / df - 1) > START_TOL:
        step = round_down(min(df, f[-1] / 50))
        raise TdrError(f"TDR needs a sweep that starts at its step size, this one starts at {ghz(f[0])} with steps of "
                       f"{ghz(df)}. The impedance follows from the low frequencies and would be wrong by many ohm. "
                       f"Solve a sweep from {ghz(step)} to {ghz(f[-1])} in steps of {ghz(step)}.")
    if len(f) < MIN_POINTS:
        step = round_down(f[-1] / 50)
        raise TdrError(f"{len(f)} frequencies are too few for TDR. Solve a sweep from {ghz(step)} to {ghz(f[-1])} in "
                       f"steps of {ghz(step)}.")
    return df


def _pulse(G: np.ndarray, W: np.ndarray, n: int) -> np.ndarray:
    return np.fft.irfft(np.r_[G * W, np.zeros(n // 2 + 1 - len(W))], n)


def step_response(f, s) -> dict:
    """Response of the reflection s (complex, over the frequencies f in Hz) to a voltage step.

    {"t": s, from a quarter of the period before the step to half a period after it, "rho", "rise": 10-90 % rise time,
    "period": time after which the response repeats, "folded": the largest reflection found where nothing may return}."""
    df = frequency_step(f)
    f, s = np.asarray(f, float).ravel(), np.asarray(s, complex).ravel()
    N = len(f)
    if np.any(np.abs(f / df - np.arange(1, N + 1)) > 1e-6):         # the start a little off the step
        from scipy.interpolate import CubicSpline
        s = CubicSpline(f, s)(np.clip(df * np.arange(1, N + 1), f[0], f[-1]))
    W = np.kaiser(2 * N + 1, BETA)[N:]
    n = 2 * N * OVER
    dt = 1 / (n * df)
    lead = n // 4                                                    # samples shown before the step
    one = np.cumsum(np.roll(_pulse(np.ones(N + 1), W, n), lead))
    rise = float((np.searchsorted(one, 0.9) - np.searchsorted(one, 0.1)) * dt)
    h = _pulse(np.r_[0.0, s], W, n)
    # S at 0 Hz adds the same value to every sample: the one that leaves nothing on average before the step
    quiet = slice(n // 2, n - int(1.6 * rise / dt))
    h = h - np.mean(h[quiet])
    before = np.cumsum(h[quiet])
    # the same from the last 30 % of the period: a tail that folds back tilts the two against each other
    last = slice(int(0.7 * n), quiet.stop)
    tilt = abs(float(np.mean(h[last]))) * n / 2
    folded = max(float(np.max(np.abs(before - before[-1]))), tilt)
    rho = np.cumsum(np.roll(h, lead))[:lead + n // 2]
    return {"t": (np.arange(len(rho)) - lead) * dt, "rho": rho, "rise": rise, "period": 1 / df, "folded": folded}


def refer_to(S: np.ndarray, z0: np.ndarray, zref: np.ndarray, power=None) -> np.ndarray:
    """S-matrices (frequency x n x n) referred to z0 (frequency x n, complex allowed), referred to the real impedances
    zref (n) instead. NaN in zref keeps a row as it is, for a mode without the impedance of a line. Unlike
    results.renormalize this needs no Z matrix, which a through line half a wavelength long does not have."""
    from .terminals import wave_rows
    nf, n = S.shape[:2]
    out = np.empty((nf, n, n), complex)
    for k in range(nf):
        zr, kz, zc = wave_rows(z0[k], np.zeros(n, bool) if power is None else power)
        q = np.sqrt(np.where(np.isnan(zref), 1.0, zref).astype(complex))
        V = (np.diag(zc) + zr[:, None] * S[k]) / kz[:, None]
        I = (np.eye(n) - S[k]) / kz[:, None]
        a, b = (V / q[:, None] + q[:, None] * I) / 2, (V / q[:, None] - q[:, None] * I) / 2
        for i in np.flatnonzero(np.isnan(zref)):
            a[i], b[i] = np.eye(n)[i], S[k][i]
        out[k] = np.linalg.solve(a.T, b.T).T
    return out


def round_trip(f, S: np.ndarray, i: int) -> float | None:
    """Time there and back (s) between port i and the port farthest from it, from the phase of the transmission; None
    without a transmission to speak of. A response longer than the period can look like a short one in S(i,i) alone."""
    f = np.asarray(f, float)
    df = float((f[-1] - f[0]) / (len(f) - 1))
    found = []
    for j in range(S.shape[1]):
        s = S[:, j, i]
        if j == i or np.mean(np.abs(s) ** 2) < 1e-2:
            continue
        turn = -np.angle(np.sum(s[1:] * np.conj(s[:-1]))) / (2 * np.pi) % 1     # part of a turn per step
        found.append((0.0 if turn > 0.95 else turn) / df)                       # just below 1: no delay, ports side by side
    return 2 * max(found) if found else None


def port_references(data: dict) -> tuple[np.ndarray, list[str]]:
    """(impedance every row of the stored S-parameters refers to, frequency x n; why a row has no TDR, "" if it has).

    A wave port that is not renormalized refers to the Zo of its line, which changes with frequency: the stored Zo
    over the frequencies is taken, not the one value of z0."""
    from .circuit import waveguide_rows
    from .results import port_entries
    S = np.asarray(data["S"])
    nf, n = S.shape[:2]
    z = np.asarray(data["z0"], complex)
    z = z.reshape(nf, n).copy() if z.ndim == 2 else np.tile(np.resize(z.ravel(), n), (nf, 1))
    why = [""] * n
    if data.get("terminals"):
        return z, why
    rows = port_entries(data.get("ports") or [])
    if len(rows) != n:
        return z, why
    guided = waveguide_rows(data, n)
    zo = np.asarray(data["zo"], complex) if data.get("zo") is not None else None
    for i, q in enumerate(rows):
        if q.get("kind") == "Floquet Port":
            why[i] = "A Floquet port has no line impedance, so there is no TDR of it."
        elif guided[i]:
            why[i] = (f"Port {q.get('label') or i + 1} is a waveguide mode with a cutoff. TDR needs a line that carries "
                      "low frequencies, such as coax or microstrip.")
        elif q.get("kind") == "Wave Port" and q.get("renorm_ohm") is None and zo is not None and zo.shape == (nf, n):
            if np.all(np.isfinite(zo[:, i])) and np.all(zo[:, i].real > 0):
                z[:, i] = zo[:, i]
    return z, why


def impedance(rho: np.ndarray, zref: float) -> np.ndarray:
    """Z = Zref (1 + rho) / (1 - rho); infinite from rho = 1 (an open end, with the ripple of the window)."""
    rho = np.asarray(rho, float)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(rho >= 1, np.inf, zref * (1 + rho) / (1 - rho))


def tdr(data: dict, zref: float = 50.0) -> dict:
    """TDR of every port of stored S-parameters (ResultStore.sparams): {"time": s (round trip), "rows": per row of S
    {"z": ohm, "rho", "rise", "round_trip"} or {"error": why there is none}, "zref"}.

    The time runs from shortly before the step to where the response has settled, at most half a period."""
    if not (np.isfinite(zref) and zref > 0):
        raise TdrError("The reference impedance of TDR is a real, positive value such as 50ohm.")
    f = np.asarray(data["freq"], float).ravel()
    df = frequency_step(f)
    S = np.asarray(data["S"], complex)
    z0, why = port_references(data)
    S = refer_to(S, z0, np.array([np.nan if w else zref for w in why]), data.get("power_waves"))
    top, rows, used, end = float(f[-1]), [], [], 0.0
    for i, w in enumerate(why):
        if w:
            rows.append({"error": w})
            continue
        r = step_response(f, S[:, i, i])
        trip = round_trip(f, S, i)
        if r["folded"] > FOLDED or (trip or 0.0) > r["period"] / 2:
            # a period of four round trips is enough, and at least twice the one that was not
            step = round_down(min(df / 2, 1 / (4 * trip)) if trip else df / 2)
            rows.append({"error": f"The frequency step of {ghz(df)} is too coarse: the trace repeats after "
                                  f"{r['period'] * 1e9:.3g} ns, and reflections that come back later fold onto its start. "
                                  f"Solve a sweep from {ghz(step)} to {ghz(top)} in steps of {ghz(step)}. If this "
                                  "message stays with finer steps, the S-parameters are not accurate enough (let the "
                                  "mesh converge further) or a port is de-embedded beyond the start of the structure."})
            continue
        t, rho = r["t"], r["rho"]
        moving = np.flatnonzero(np.abs(rho - rho[-1]) > 0.005)
        end = max(end, t[moving[-1]] if len(moving) else 0.0)
        used.append(r)
        rows.append({"z": impedance(rho, zref), "rho": rho, "rise": r["rise"], "round_trip": trip})
    if not used:
        raise TdrError(next(r["error"] for r in rows))
    t, rise, period = used[0]["t"], used[0]["rise"], used[0]["period"]
    shown = (t >= -1.5 * rise) & (t <= min(max(1.25 * end, end + 2 * rise), period / 2))
    for r in rows:
        for k in ("z", "rho"):
            if k in r:
                r[k] = r[k][shown]
    return {"time": t[shown], "rows": rows, "zref": float(zref), "rise": rise, "period": period}
