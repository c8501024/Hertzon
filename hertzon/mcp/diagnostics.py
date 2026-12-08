"""Physics diagnostics for the MCP results: they help a calling AI read results correctly.

- efficiency_breakdown: total efficiency = mismatch efficiency x radiation efficiency, and which one limits.
- port_impedance / impedance_rows: input impedance, Q (Yaghjian-Best) and resonances (X = 0) of a port.
- convergence_note: a warning when the adaptive mesh did not reach its Delta S target.
- band_hints: factual hints for points with strong reflection (resonance nearby or not, Q).

The hints state facts and the checks that tell causes apart; they never decide the cause.
"""
from __future__ import annotations

import math

import numpy as np

# thresholds of the hints
HIGH_Q = 20.0               # Q_Z above this: narrow band, a match holds only over ~1/Q fractional bandwidth
STRONG_REFLECTION = 0.5     # mismatch efficiency below this (|S11| above -3 dB) counts as strong reflection
LIMIT_MARGIN_DB = 1.0       # the other factor must be this much better to call one factor "limiting"
BALANCE_LIMIT = 0.10        # |Prad + Ploss - Pacc| / Pinc above this: the split is not trustworthy
DRIFT_FACTOR = 2.0          # last Delta S this many times above the best pass: the passes are not settling


def _r(x, n=4):
    x = float(x)
    return x if not math.isfinite(x) else float(f"{x:.{n}g}")


def port_z0(data: dict, i: int) -> np.ndarray:
    """Reference impedance of port i per frequency (real part; complex when the solution has a complex
    reference impedance), from a stored S-parameter solution."""
    nf = len(np.atleast_1d(data["freq"]))
    z0 = np.asarray(data.get("z0", 50.0))
    pw = data.get("power_waves")
    if pw is not None and np.size(pw) > i and bool(np.ravel(pw)[i]):     # a complex reference (power waves)
        z = z0.reshape(-1, z0.shape[-1]) if z0.ndim == 2 else np.resize(z0.ravel(), max(i + 1, z0.size))[None, :]
        col = z[:, i] if z.shape[1] > i else z[:, 0]
        return np.resize(col.astype(complex), nf)
    if z0.ndim == 0 or z0.size == 0:
        v = float(np.real(z0)) if z0.size else 50.0
        return np.full(nf, v)
    if z0.ndim == 1:
        v = z0[i] if len(z0) > i else z0[0]
        return np.full(nf, float(np.real(v)))
    col = z0[:, i] if z0.shape[1] > i else z0[:, 0]
    return np.real(col).astype(float)


def q_yaghjian(f, Z) -> np.ndarray:
    """Q_Z(w) = w / (2R) * sqrt(R'^2 + (X' + |X|/w)^2) (Yaghjian & Best 2005), derivatives by finite
    differences on the frequency grid. Valid for a single isolated resonance; NaN where R <= 0 or < 3 points."""
    f = np.asarray(f, float)
    Z = np.asarray(Z, complex)
    if len(f) < 3:
        return np.full(len(f), np.nan)
    w = 2 * np.pi * f
    R, X = Z.real, Z.imag
    dR = np.gradient(R, w)
    dX = np.gradient(X, w)
    with np.errstate(divide="ignore", invalid="ignore"):
        q = w / (2 * R) * np.sqrt(dR ** 2 + (dX + np.abs(X) / w) ** 2)
    q[R <= 0] = np.nan
    return q


def resonances(f, Z) -> list[dict]:
    """Zero crossings of X: 'series' where X rises through 0 (impedance minimum type), 'parallel' where it falls
    (antiresonance, usually high R). Linear interpolation between grid points."""
    f = np.asarray(f, float)
    Z = np.asarray(Z, complex)
    q = q_yaghjian(f, Z)
    X = Z.imag
    out = []
    for k in range(len(f) - 1):
        if X[k] == 0 or X[k] * X[k + 1] < 0:
            t = 0.0 if X[k] == 0 else X[k] / (X[k] - X[k + 1])
            fr = f[k] + t * (f[k + 1] - f[k])
            R = Z.real[k] + t * (Z.real[k + 1] - Z.real[k])
            qq = q[k] + t * (q[k + 1] - q[k])
            out.append({"freq_GHz": _r(fr / 1e9, 6), "type": "series" if X[k + 1] > X[k] else "parallel",
                        "R_ohm": _r(R), "Q": _r(qq, 3)})
    return out


def port_impedance(data: dict, i: int = 0):
    """(f, Z, Q, z0) of port i of a stored S-parameter solution."""
    f = np.asarray(data["freq"], float)
    S = np.asarray(data["S"])[:, i, i]
    z0 = port_z0(data, i)
    with np.errstate(divide="ignore", invalid="ignore"):
        if np.iscomplexobj(z0):         # power waves: S11 = (Z - z0*) / (Z + z0)
            Z = (np.conj(z0) + S * z0) / (1 - S)
        else:
            Z = z0 * (1 + S) / (1 - S)
    return f, Z, q_yaghjian(f, Z), z0


def efficiency_breakdown(Pinc: float, Pacc: float, Prad: float, Ploss: float | None = None) -> dict:
    """total = Prad/Pinc = (Pacc/Pinc) * (Prad/Pacc): mismatch (incl. port coupling) times radiation efficiency."""
    Pinc = max(float(Pinc), 1e-300)
    mis = float(Pacc) / Pinc
    rad = float(Prad) / max(float(Pacc), 1e-300)
    tot = float(Prad) / Pinc
    db = lambda v: 10 * math.log10(max(v, 1e-30))  # noqa: E731
    out = {"total_efficiency": _r(tot), "mismatch_efficiency": _r(mis), "radiation_efficiency": _r(rad),
           "total_dB": _r(db(tot)), "mismatch_dB": _r(db(mis)), "radiation_dB": _r(db(rad)),
           "definition": "total = Prad/Pinc = mismatch efficiency (Pacc/Pinc) x radiation efficiency (Prad/Pacc)"}
    dm, dr = db(mis), db(rad)
    if dm < dr - LIMIT_MARGIN_DB:
        out["limited_by"] = "reflection"
        out["note"] = ("Reflection is a symptom, not a cause: it is a mismatch only if the structure has a "
                       "radiating resonance nearby that a matching network can reach. Check Q_Z and the "
                       "resonances (get_results kind impedance) before calling it a mismatch.")
    elif dr < dm - LIMIT_MARGIN_DB:
        out["limited_by"] = "radiation efficiency"
    else:
        out["limited_by"] = "both"
    if Ploss is not None:
        out["radiation_efficiency_from_loss"] = _r(float(Prad) / max(float(Prad) + float(Ploss), 1e-300))
        bal = (float(Prad) + float(Ploss) - float(Pacc)) / Pinc
        out["power_balance"] = _r(bal, 3)
        if abs(bal) > BALANCE_LIMIT:
            out["balance_warning"] = (
                f"Prad + Ploss differs from Pacc by {100 * bal:+.0f} % of Pinc: the accepted power (from S11 at the "
                "port), the loss power or the far field is wrong. Check the port (Integration Line across the "
                "sheet, port size against the mesh) and convergence before trusting either factor.")
    if rad > 1.05:
        out["warning"] = ("Prad > Pacc: the power balance is off (unconverged mesh, far-field sphere too coarse or "
                          "too close); do not draw conclusions from the split until it is fixed.")
    return out


# stop_reason of convergence.json (solver/bridge.py STOP_REASONS) -> stopped_by of the MCP answers
STOPPED_BY = {"max_passes": "MaximumPasses", "tetrahedra_limit": "MaximumRefinement", "memory_guard": "memory guard",
              "error_estimate": "error estimate", "aborted": "aborted"}


def next_step(reason: str | None, conv: dict, max_passes: int | None, max_tets: float | None) -> str:
    """What to do about an adaptive mesh that did not converge, by why its passes stopped."""
    if reason == "memory_guard":
        g = conv.get("memory_guard") or {}
        need = (f" (the next pass would need about {g['need_gb']:.1f} GB, {g['available_gb']:.1f} GB available)"
                if g.get("need_gb") is not None and g.get("available_gb") is not None else "")
        return ("The memory guard stopped the refinement" + need + ": the results are those of the last pass that "
                "fitted. Raising MaximumPasses or MaximumRefinement does NOT help. Ways on: run it on a computer "
                "with more memory or a cloud server (tool cloud); a smaller PercentRefinement so that a smaller "
                "next pass still fits; a sweep that keeps fewer solutions (fewer points, SaveFields off); or a "
                "smaller model. An array is best solved as its elements with one lumped port each and no feed "
                "lines, with the feed network designed as a circuit and set_sources(from_circuit=...) taking its "
                "waves into the elements (tutorial section 17). Tell the user which limit stopped it.")
    if reason == "tetrahedra_limit":
        lim = f" (MaximumRefinement {max_tets:g})" if max_tets else " (MaximumRefinement)"
        return ("The mesh reached the tetrahedra limit" + lim + "; more passes cannot refine further. Check the "
                "port and small features first; if they are right, raise MaximumRefinement with set_setup and run "
                "the analysis again: it continues from the last adaptive mesh. The memory guard still stops the "
                "passes before the memory runs out.")
    if reason == "error_estimate":
        return ("The error estimate was not finite (NaN) in every tetrahedron, so the mesh could not be refined. "
                "Read the log (get_status) for the tetrahedra and materials involved; check materials, ports and "
                "very thin or touching parts before solving again.")
    if reason == "early":
        return (f"The passes stopped before MaximumPasses ({max_passes}) for a reason this older result does not "
                "record: the memory guard, an abort or a failed error estimate. Read the log (get_status) for a "
                "line starting 'Stopping refinement' (memory guard: raising MaximumPasses does not help, it needs "
                "more memory or a smaller model) before changing the setup.")
    if reason == "aborted":
        return "The analysis was aborted before it converged; run it again to continue from the last adaptive mesh."
    if max_passes:
        return (f"Raise MaximumPasses (now {max_passes}) with set_setup, for example by 5, and run the analysis "
                "again: it continues from the last adaptive mesh, so only the extra passes cost time. Do not add "
                "mesh operations, change the basis order or start a mesh study for this.")
    return ("Raise MaximumPasses with set_setup, for example by 5, and run the analysis again: it continues "
            "from the last adaptive mesh, so only the extra passes cost time.")


def convergence_note(conv: dict, target: float | None = None, max_passes: int | None = None,
                     max_tets: int | None = None) -> dict:
    """Converged flag, last Delta S, target, why the passes stopped, and a warning with the next step when the
    adaptive mesh did not converge."""
    passes = conv.get("passes") or []
    last = next((p.get("delta_s") for p in reversed(passes) if p.get("delta_s") is not None), None)
    out = {"converged": bool(conv.get("converged")), "passes": len(passes)}
    if last is not None:
        out["last_delta_s"] = _r(last)
    if target is not None:
        out["target_delta_s"] = _r(target)
    if conv.get("final_tets"):
        out["final_tets"] = conv["final_tets"]
    ds = [p.get("delta_s") for p in passes if p.get("delta_s") is not None]
    drift = len(ds) >= 3 and last is not None and last > DRIFT_FACTOR * min(ds[:-1])
    if drift:
        out["delta_s_history"] = [_r(x, 3) for x in ds]
    if not out["converged"] and not conv.get("running"):
        tets = conv.get("final_tets") or (passes[-1].get("tets") if passes else None)
        reason = conv.get("stop_reason")
        if reason is None:
            # convergence.json of a run before stop_reason was written: guess from the limits
            if max_tets and tets and tets >= 0.95 * max_tets:
                reason = "tetrahedra_limit"
            elif max_passes and len(passes) >= max_passes:
                reason = "max_passes"
            elif max_passes and passes:
                reason = "early"
        if reason in STOPPED_BY:
            out["stopped_by"] = STOPPED_BY[reason]
        if reason == "memory_guard" and conv.get("memory_guard"):
            out["memory_guard"] = conv["memory_guard"]
        step = next_step(reason, conv, max_passes, max_tets)
        out["warning"] = (
            "The adaptive mesh did NOT converge" + (f" (last Delta S {last:.3g}" if last is not None else " (")
            + (f", target {target:g})" if target is not None else ")")
            + ". S-parameters, accepted power and everything derived from them (mismatch efficiency, total "
            "efficiency, Q) are uncertain, most of all near high-Q points and deep dips. " + step)
        row = next((p for p in reversed(passes) if p.get("delta_s") is not None), None) or {}
        dm = row.get("delta_mag")
        if target is not None and last is not None and dm is not None and last > target >= dm:
            out["phase_note"] = (
                f"|S| has settled (Delta Mag {dm:.3g} below the target); Delta S comes from the phase of a very "
                "small S-parameter (a deep dip), which moves a lot while the magnitude barely changes. The "
                "magnitudes (S11 in dB, efficiencies) are already close to final.")
    if drift:
        out["drift_warning"] = (
            f"Delta S rose again from {min(ds[:-1]):.3g} to {last:.3g}: the passes are not settling. Physics rarely "
            "does that; suspect the port model (voltage line, port sheet meshed coarsely or touching other "
            "metal), very small features or a resonance next to the adaptive frequency. Check S11 of the last "
            "passes and the port before refining further.")
    return out


def band_hints(f, S11, Z, Q, res: list[dict]) -> list[str]:
    """Factual hints about strongly reflecting ranges of one port."""
    f = np.asarray(f, float)
    mis = 1 - np.abs(np.asarray(S11)) ** 2
    hints = []
    bad = mis < STRONG_REFLECTION
    if not bad.any() or len(f) < 3:
        return hints
    # contiguous ranges of strong reflection
    k = 0
    while k < len(f):
        if not bad[k]:
            k += 1
            continue
        j = k
        while j + 1 < len(f) and bad[j + 1]:
            j += 1
        seg = slice(k, j + 1)
        kk = k + int(np.argmin(mis[seg]))
        f0, f1 = f[k] / 1e9, f[j] / 1e9
        inside = [r for r in res if f0 <= r["freq_GHz"] <= f1]
        q = Q[kk]
        txt = (f"{f0:.4g}-{f1:.4g} GHz: strong reflection (mismatch efficiency down to {mis[kk]:.2f} at "
               f"{f[kk] / 1e9:.4g} GHz, Z = {Z[kk].real:.3g}{Z[kk].imag:+.3g}j ohm, Q_Z ~ "
               f"{'n/a' if not np.isfinite(q) else f'{q:.3g}'}). ")
        if not inside:
            txt += "No resonance (X = 0) of this port in the range."
            if np.isfinite(q) and q > HIGH_Q:
                txt += (f" Q_Z > {HIGH_Q:g} without a resonance means stored energy dominates: a matching network "
                        f"can only give a bandwidth of about 1/Q ({100 / q:.2g} %) and may trade radiation for "
                        "circuit loss. Check whether the structure has a radiating mode here (current distribution, "
                        "radiation efficiency) before calling it a mismatch.")
        else:
            txt += f"Resonance(s) in the range: {inside}; a matching network may help if R is far from Z0."
        hints.append(txt)
        k = j + 1
    return hints


def impedance_rows(f, S11, Z, Q, z0, idx) -> list[dict]:
    rows = []
    for k in idx:
        rows.append({"freq_GHz": _r(f[k] / 1e9, 6), "S11_dB": _r(20 * np.log10(max(abs(S11[k]), 1e-30))),
                     "R_ohm": _r(Z[k].real), "X_ohm": _r(Z[k].imag), "Q_Z": _r(Q[k], 3),
                     "mismatch_efficiency": _r(1 - abs(S11[k]) ** 2), "z0_ohm": _r(np.real(z0[k]))})
        if np.iscomplexobj(z0):
            rows[-1]["z0_imag_ohm"] = _r(np.imag(z0[k]))
    return rows


DIAGNOSIS_GUIDE = (
    "Reading: total efficiency = mismatch efficiency x radiation efficiency. Call a dip 'mismatch' only if the "
    "radiation efficiency stays high there AND a matching network (or a tuned element) actually recovers it. "
    "Strong reflection with Q_Z >> 10 and no resonance nearby usually means the structure has no radiating mode "
    "there (current circulating on parts that do not radiate); fixes are geometric (new or retuned radiating "
    "branch), not matching. Separate loss from radiation by solving once lossless (PEC, tan d = 0) and comparing.")
