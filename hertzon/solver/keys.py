"""Fingerprints of a solved problem: equal keys mean a stored solution still matches the project."""
from __future__ import annotations

import json

# setup properties that only steer convergence: changing them keeps the adaptive mesh (continues)
CONVERGENCE_KEYS = {"MaximumPasses", "MaximumDeltaS", "DeltaSQuantity", "MinimumPasses", "MinimumConvergedPasses",
                    "UseMatrixConvergence", "MaxDeltaMag", "MaxDeltaPhase", "MaximumRefinement", "SaveFields",
                    "UsePowerBalance", "MaxPowerBalance", "MaxDeltaEfficiency"}


def _legacy(c: dict) -> dict:
    """A command as it was stored before property renames, so solutions of older projects stay valid
    (CreateRectangle: the two in-plane sizes were Width/Height, the third size did not exist)."""
    if c.get("kind") != "CreateRectangle":
        return c
    from ..model.schema import RECT_SIZES
    p = dict(c.get("props", {}))
    a, b = RECT_SIZES.get(str(p.get("Axis", "Z")), RECT_SIZES["Z"])
    w, h = p.get(a), p.get(b)
    for k in ("XSize", "YSize", "ZSize"):
        p.pop(k, None)
    p["Width"], p["Height"] = w, h
    return {**c, "props": p}


def _legacy_values(props: dict) -> dict:
    """Setup values under their former names (renamed choices must not invalidate solutions). Every setup read from a file has
    _BasisNames, one that was just made in the window may not: the solver reads the file, and both must have the same key."""
    from ..model.schema import RENAMED_VALUES
    out = {"_BasisNames": "v2", **props}
    for k, ren in RENAMED_VALUES.items():
        back = {new: old for old, new in ren.items()}
        if out.get(k) in back:
            out[k] = back[out[k]]
    return out


def _chosen_roughness(p: dict) -> dict:
    """The Huray roughness was added later: only the values of the chosen model count."""
    unused = ("Roughness",) if p.get("RoughnessModel") == "Huray" else ("RoughnessModel", "NoduleRadius", "SurfaceRatio")
    return {k: v for k, v in p.items() if k not in unused}


def model_key(project, design, setup, signatures: bool = True) -> str:
    """Hash of everything that defines the solved problem and its meshing, except the convergence
    settings, sweeps and post-processing. Equal keys allow continuing the adaptive passes.
    signatures: with those of the faces that carry an assignment (model.facetrack), see same_model."""
    import hashlib
    from dataclasses import asdict

    from ..model.circuit import ROUGH_TYPES
    from ..model.materials import PERFECT_LIMIT, SURFACE_CONDUCTOR_LIMIT, solid_conductors
    from ..model.schema import is_planar
    d = asdict(design)
    for k in ("reports", "field_plots", "spheres", "emissions", "notes", "name", "setups", "optimizations", "parametrics"):
        d.pop(k, None)
    # equations of the Fields Calculator are post-processing (and left out, the keys of solutions of 0.2.3 and
    # earlier stay valid)
    d.pop("field_exprs", None)
    d.pop("field_funcs", None)
    if isinstance(d.get("settings"), dict):
        d["settings"] = {k: v for k, v in d["settings"].items() if k not in ("OutputVariables", "Sources", "Signals", "FieldType",
                                                                       "DifferentialPairs")}
    objs = []
    for o in d.get("objects", []):
        if not o.get("model", True):
            continue
        o = {k: v for k, v in o.items() if k not in ("color", "transparency", "wireframe", "visible", "group")}
        o["history"] = [_legacy(c) for c in o.get("history", [])]
        objs.append(o)
    d["objects"] = objs
    # coordinate systems only matter through the objects defined in them
    d.pop("working_cs", None)
    # the same for the metal of circuits: a part without the Huray properties and one with their defaults are equal
    for c in d.get("components", []):
        if c.get("type") in ROUGH_TYPES:
            c["props"] = _chosen_roughness(c.get("props", {}))
    # TwoSided was added later; where it equals the older meaning of UseThickness it changes nothing
    for b in d.get("boundaries", []):
        p = b.get("props", {})
        if b.get("kind") == "Finite Conductivity":
            p = b["props"] = _chosen_roughness(p)
        if b.get("kind") == "Finite Conductivity" and p.get("TwoSided") == p.get("UseThickness", "False"):
            b["props"] = {k: v for k, v in p.items() if k != "TwoSided"}
        elif b.get("kind") == "Finite Conductivity" and p.get("TwoSided") == "True":
            # two-sided without a thickness was one-sided up to 0.3.6: the solutions of then are outdated
            b["props"] = {**p, "_TwoSidedSheet": "v2"}
        if b.get("kind") == "Finite Conductivity" and not is_planar(design):
            # up to 0.4.30 the 3D FEM found too much loss along the free edges of sheets (edge_loss)
            b["props"] = {**b.get("props", {}), "_EdgeLoss": "v1"}
        # up to 0.5.7 a part of the current of solid copper flowed inside, and a perfect conductor stayed perfect
        limit = {"Finite Conductivity": SURFACE_CONDUCTOR_LIMIT, "Impedance": PERFECT_LIMIT}.get(b.get("kind"))
        on = set(b.get("objects", [])) | {f.get("obj") for f in b.get("faces", [])}
        if limit and not is_planar(design) and solid_conductors(project, design, on, limit):
            b["props"] = {**b.get("props", {}), "_SolidMetal": "v1"}
        if b.get("kind") == "Symmetry":
            # up to 0.5.7 the solver did not apply the impedance multiplier to the ports: another value than 1 is a new
            # solution, and the 1 that an older project gets on loading stands for the value it had
            p = b["props"] = dict(p)
            old = p.pop("_ImpedanceMultiplier", None)
            if str(p.get("ImpedanceMultiplier") or "1").strip() != "1":
                p["_PortMultiplier"] = "v1"
            elif old is not None:
                p["ImpedanceMultiplier"] = old
    if not signatures:
        for a in [*d.get("boundaries", []), *d.get("excitations", []), *d.get("mesh_ops", [])]:
            for f in [*a.get("faces", []), *a.get("edges", [])]:
                f["sig"] = []
    used = {o.get("orientation", "Global") for o in objs}
    if used <= {"Global"}:
        d.pop("coord_systems", None)
    sp = _legacy_values({k: v for k, v in setup.props.items() if k not in CONVERGENCE_KEYS})
    if not is_planar(design):
        sp.pop("Board", None)                  # left from the time the design was planar
    mats = [asdict(m) for m in getattr(project, "materials", [])]
    key = {"d": d, "setup": sp, "eigen": setup.eigen, "mats": mats, "pvars": getattr(project, "variables", {})}
    f_open = open_region_frequency(project, design, setup)
    if f_open is not None:
        key["open_region_f"] = f"{f_open:.9g}"
    blob = json.dumps(key, sort_keys=True, default=str)
    return hashlib.sha1(blob.encode()).hexdigest()


def same_model(key: str, project, design, setup) -> bool:
    """Does KEY stand for this model? Also when it was solved from a file without signatures of its faces, written by a
    script or through the MCP server: the window adds them as soon as it draws the model."""
    return key == model_key(project, design, setup) or key == model_key(project, design, setup, signatures=False)


def open_region_frequency(project, design, setup) -> float | None:
    """The lowest frequency of the switched-on sweeps when it sizes the automatic open region (or a PML region) below the solution
    frequency, else None. The sweeps are not part of the model key, but this frequency is: switching on or
    lowering a sweep that way enlarges the region and changes the model (the solution becomes outdated and the
    adaptive passes run again). None keeps the keys of all other designs."""
    st = design.settings if isinstance(design.settings, dict) else {}
    mode = st.get("AutoOpen", "Off")
    pml = any(b.kind == "PML" and b.enabled for b in design.boundaries)
    if (mode == "Off" and not pml) or mode == "Auto Open - Filter" or setup.eigen:
        return None
    if not pml and str(st.get("AutoOpenPadding", "")).strip() and st.get("AutoOpenBoundary", "Auto") != "PML":
        return None                          # a given padding: the region does not depend on the frequency
    try:
        from .bridge import adaptive_frequencies, lowest_frequency
        ev = design.evaluator(project)
        f_low = lowest_frequency(design, setup, ev)
        return f_low if f_low < min(adaptive_frequencies(setup, ev)) else None
    except Exception:  # noqa: BLE001
        return None


def outdated(status: dict, project, design, setup) -> bool:
    """The finished solution with this status.json was made with another model or another setup than there is now."""
    return status.get("state") == "done" and "model_key" in status and (
        status.get("setup_key", "") != setup_key(setup, design) or not same_model(status["model_key"], project, design, setup))


def setup_key(setup, design=None) -> str:
    """Hash of the setup and its sweeps (a change marks the solution outdated). design: that of the setup."""
    import hashlib
    from dataclasses import asdict

    from ..model.schema import is_planar
    d = asdict(setup)
    d.pop("name", None)
    d["props"] = _legacy_values(d.get("props", {}))
    d.get("props", {}).pop("SaveFields", None)
    if d["props"].get("ViaSpacing", "") == "":
        d["props"].pop("ViaSpacing", None)     # empty is the state of setups saved before the option existed
    if d["props"].get("Board") == "Infinite" or design is not None and not is_planar(design):
        d["props"].pop("Board", None)          # Infinite is the state of setups saved before the option existed
    for sw in d.get("sweeps", []):
        if "Enabled" in sw.get("props", {}):
            sw["props"]["Enabled"] = "True"    # enabling / disabling a sweep keeps the solution valid
        for k in ("SaveFarFields", "Resonances"):
            if sw.get("props", {}).get(k, "False") == "False":
                sw["props"].pop(k, None)       # off is the state of sweeps saved before the option existed
    return hashlib.sha1(json.dumps(d, sort_keys=True, default=str).encode()).hexdigest()
