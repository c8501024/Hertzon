"""Report quantities of electrostatic and DC conduction solutions (static.json, convergence.json).

Electrostatic: C(i,j) capacitance [F], Q(i) charge of a terminal [C], Energy [J], V(x) mean potential of a
conductor or of a Charge excitation [V]. DC conduction: G(i,j) conductance [S], R(i,j) resistance [Ohm], I(i)
current into a terminal [A], Power [W], V(x). Terminals are the Voltage excitations, by name or by number (1, 2,
...); the solution "LastAdaptive" is one value, "AdaptivePasses" one value per pass (x axis Pass).
Magnetostatic: L(i,j) inductance [H], Coupling(i,j) coupling coefficient L(i,j)/sqrt(L(i,i) L(j,j)), Psi(i) flux
linkage of a coil [Wb], Rdc(i) DC resistance of a coil [Ohm] (LastAdaptive), Energy [J]; the terminals are the coils.
"""
from __future__ import annotations

import numpy as np

STATIC_SOLUTIONS = ("LastAdaptive", "AdaptivePasses")
# report functions and names of the static solutions and their units
STATIC_UNITS = {"C": "F", "Q": "C", "Energy": "J", "G": "S", "R": "Ω", "I": "A", "Power": "W", "V": "V",
                "L": "H", "Coupling": "", "Psi": "Wb", "Rdc": "Ω"}
ES_CATEGORIES = {"Capacitance": "C", "Charge": "Q", "Energy": "Energy", "Potential": "V"}
DC_CATEGORIES = {"Conductance": "G", "Resistance": "R", "Current": "I", "Power": "Power", "Potential": "V"}
MS_CATEGORIES = {"Inductance": "L", "Coupling": "Coupling", "Flux Linkage": "Psi", "DC Resistance": "Rdc",
                 "Energy": "Energy"}


class Ref:
    """A terminal, conductor or excitation named in a report expression: C(T1,T2), V(Inner)."""

    def __init__(self, name: str):
        self.name = name

    def __repr__(self) -> str:
        return self.name


def static_solutions(st) -> list[str]:
    """The solutions of a static result folder (none when it holds no static solution)."""
    return list(STATIC_SOLUTIONS) if st.read_json("static.json", None) else []


def is_static_result(st) -> bool:
    return bool(st.read_json("static.json", None))


def _index(i, names: list[str], what: str) -> int:
    if isinstance(i, Ref):
        if i.name not in names:
            raise ValueError(f"'{i.name}' is not a {what} of this solution ({', '.join(names) or 'none'})")
        return names.index(i.name)
    k = int(round(float(np.real(i)))) - 1
    if not 0 <= k < len(names):
        raise ValueError(f"{what.capitalize()} index out of range")
    return k


def _resistance(G: np.ndarray, grounded: bool, names: list[str]) -> tuple[np.ndarray, list[str]]:
    from .static import resistance_matrix
    r = resistance_matrix(G, grounded, names)
    if not r:
        raise ValueError("No resistance matrix: it needs a Ground, or at least two terminals")
    return np.asarray(r["resistance"]), r["resistance_terminals"]


def static_data(st, sol: str) -> dict | None:
    """The report data of a static solution: {"freq": x, "static": names for the expressions, ...}."""
    s = st.read_json("static.json", None)
    if not s:
        return None
    dc = s.get("kind") == "DC Conduction"
    ms = s.get("kind") == "Magnetostatic"
    names = list(s.get("terminals") or [])
    grounded = bool(s.get("grounds"))
    if sol.startswith("AdaptivePasses"):
        conv = st.read_json("convergence.json", {}) or {}
        rows = conv.get("passes") or []
        x = np.array([r["pass"] for r in rows], float)
        M = [np.asarray(r.get("C")) if r.get("C") is not None else None for r in rows]
        Q = [np.asarray(r.get("Q")) if r.get("Q") is not None else None for r in rows]
        W = np.array([r.get("energy", np.nan) for r in rows], float)
        pots = [{**(r.get("potentials") or {}), **(r.get("source_potentials") or {})} for r in rows]
        out = {"freq": x, "xaxis": "Pass"}
    else:
        key = "conductance" if dc else "inductance" if ms else "capacitance"
        qkey = "currents" if dc else "flux_linkage" if ms else "charges"
        M = [np.asarray(s[key])] if s.get(key) is not None and (not ms or names) else [None]
        Q = [np.asarray(s.get(qkey))] if s.get(qkey) is not None and (not ms or names) else [None]
        W = np.array([s.get("power" if dc else "energy", np.nan)], float)
        pots = [{**(s.get("conductor_potentials") or {}), **(s.get("source_potentials") or {})}]
        x = np.array([0.0])
        out = {"freq": x}                   # one static value (x axis 'DC' in the reports)

    def matrix(i, j):
        if any(m is None for m in M):
            raise ValueError("No coils in this solution" if ms else
                             "No terminal matrix in this solution (no Voltage excitation, or the matrix is off)")
        a, b = _index(i, names, "terminal"), _index(j, names, "terminal")
        return np.array([m[a, b] for m in M], float)

    def vector(i):
        if any(q is None for q in Q):
            raise ValueError("No coils in this solution" if ms else
                             "No terminal values in this solution (no Voltage excitation, or the matrix is off)")
        a = _index(i, names, "terminal")
        return np.array([q[a] for q in Q], float)

    def resistance(i, j):
        if any(m is None for m in M):
            raise ValueError("No conductance matrix in this solution")
        vals = []
        for m in M:
            R, rn = _resistance(m, grounded, names)
            a, b = _index(i, rn, "resistance terminal"), _index(j, rn, "resistance terminal")
            vals.append(R[a, b])
        return np.array(vals, float)

    def potential(name):
        key = name.name if isinstance(name, Ref) else str(name)
        if not all(key in p for p in pots):
            known = sorted(pots[-1]) if pots else []
            raise ValueError(f"No potential of '{key}' ({', '.join(known) or 'no conductors'})")
        return np.array([p[key] for p in pots], float)

    def coupling(i, j):
        return matrix(i, j) / np.sqrt(np.abs(matrix(i, i) * matrix(j, j)))

    def rdc(i):
        if sol.startswith("AdaptivePasses"):
            raise ValueError("Rdc is a value of the final mesh: use the solution LastAdaptive")
        a = _index(i, names, "coil")
        r = (s.get("resistance_dc") or [None] * len(names))[a]
        if r is None:
            raise ValueError(f"No DC resistance of '{names[a]}': its material does not conduct")
        return np.array([r], float)

    qty: dict = {} if ms else {"V": potential}
    if ms:
        qty.update({"L": matrix, "Coupling": coupling, "Psi": vector, "Rdc": rdc, "Energy": W})
    elif dc:
        qty.update({"G": matrix, "R": resistance, "I": vector, "Power": W})
    else:
        qty.update({"C": matrix, "Q": vector, "Energy": W})
    for n in set(names) | {k for p in pots for k in p}:
        if n.isidentifier() and n not in qty:
            qty[n] = Ref(n)
    out.update({"static": qty, "static_kind": s.get("kind") or ("DC Conduction" if dc else "Electrostatic"),
                "static_terminals": names, "static_conductors": sorted(pots[-1]) if pots else [],
                "static_resistance_terminals": _resistance(M[-1], grounded, names)[1]
                if dc and M and M[-1] is not None and (grounded or len(names) >= 2) else []})
    return out


def static_quantities(data: dict, category: str) -> list[str]:
    """The quantities of a report category ('Capacitance', 'Potential', ...) of static report data."""
    names = data.get("static_terminals") or []
    fn = {**ES_CATEGORIES, **DC_CATEGORIES, **MS_CATEGORIES}.get(category)
    if fn in ("C", "G", "L", "Coupling"):
        return [f"{fn}({a},{b})" for a in names for b in names]
    if fn == "R":
        rn = data.get("static_resistance_terminals") or []
        return [f"R({a},{b})" for a in rn for b in rn]
    if fn in ("Q", "I", "Psi", "Rdc"):
        return [f"{fn}({a})" for a in names]
    if fn == "V":
        return [f"V({c})" for c in data.get("static_conductors") or []]
    return [fn] if fn else []
