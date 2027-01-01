"""Design validation check (the "Validation Check" dialog)."""
from __future__ import annotations

from dataclasses import dataclass

from .design import Project, Design
from .expr import ExprError
from .materials import OPTICAL_MODELS, dispersive_eps
from . import schema


@dataclass
class Check:
    category: str
    level: str          # ok | info | warning | error
    message: str


CATEGORIES = ["Design Settings", "3D Model", "Boundaries and Excitations", "Mesh Operations", "Analysis Setup",
              "Radiation"]


@dataclass
class Overlap:
    a: str
    b: str
    winner: str             # the object whose material applies in the overlap
    loser: str              # resolving subtracts the winner from it
    contained: bool         # the loser lies completely inside the winner
    level: str
    message: str


def classify_overlaps(project: Project, design: Design, overlaps) -> list[Overlap]:
    """Overlapping solids (kernel.occ.solid_overlaps) checked as the reference tool does. An object completely
    inside another wins (substrate in an air box) and is not listed. With the design setting "Material
    override" (default) a metal also overrides a dielectric, so a dielectric inside a metal vanishes (warning).
    Every other partial overlap of different materials is an error: two dielectrics, two metals, and without
    material override any two materials. Overlaps of the same material change nothing."""
    from .materials import is_conductor
    override = schema.material_override(design)
    out = []
    for a, b, v, va, vb in overlaps:
        oa, ob = design.obj(a), design.obj(b)
        try:
            ca, cb = is_conductor(project.material(oa.material)), is_conductor(project.material(ob.material))
        except KeyError:
            continue
        if override:
            win = a if (ca, -va) > (cb, -vb) else b
        else:
            win = a if va < vb else b
        lose = b if win == a else a
        mw, ml = design.obj(win).material, design.obj(lose).material
        if mw == ml:
            continue
        if v >= (1 - 1e-6) * min(va, vb):              # one object completely inside the other
            if win == (a if va < vb else b):
                continue                                # the inner object wins, as everywhere
            out.append(Overlap(a, b, win, lose, True, "warning",
                               f"'{lose}' ({ml}) lies completely inside conductor '{win}' ({mw}) and has no effect: "
                               "the conductor wins in the overlap (material override)"))
            continue
        pct = 100 * v / min(va, vb)
        what = f"'{a}' ({oa.material}) and '{b}' ({ob.material}) partially overlap ({pct:.3g}% of the smaller)"
        if override and ca != cb:
            out.append(Overlap(a, b, win, lose, False, "ok",
                               f"{what}: {mw} of '{win}' applies there (material override: the metal wins)"))
        else:
            why = ("two different metals" if ca and cb else "two different dielectrics" if override
                   else "different materials without material override")
            out.append(Overlap(a, b, win, lose, False, "error",
                               f"{what}: {why} must not intersect. Resolve the overlap (subtracts '{win}' from "
                               f"'{lose}') or change the model"))
    return out


def overlap_candidates(project: Project, design: Design, tess: dict) -> list[str]:
    """The solids whose overlaps are checked. Not the metal of a planar design: its copper is put together on every layer, and
    its vias go through the layers of the board."""
    from .materials import is_conductor
    out = [o for o in design.live_objects() if o.model and o.history[0].kind != "CreateRegion" and o.name in tess and tess[o.name].dim == 3]
    if schema.is_planar(design):
        known = {m: None for m in dict.fromkeys(o.material for o in out)}
        for m in known:
            try:
                known[m] = is_conductor(project.material(m))
            except KeyError:
                pass
        out = [o for o in out if not known[o.material]]
    return [o.name for o in out]


def _harmless(project: Project, design: Design, a: str, b: str) -> bool:
    """An overlap of these solids changes nothing, or the metal applies there (material override), such as a via in a layer."""
    from .materials import is_conductor
    ma, mb = design.obj(a).material, design.obj(b).material
    try:
        return ma == mb or schema.material_override(design) and is_conductor(project.material(ma)) != is_conductor(project.material(mb))
    except KeyError:
        return False


def sheet_messages(design: Design, placement) -> list[str]:
    """Messages for sheets that run through the inside of conductors (kernel.occ.sheet_placement), one per
    sheet, naming the conductors. A sheet through a dielectric (an inner copper layer), on a face of a solid or
    ending inside a dielectric (a trace on an inner layer, a port) is normal and not reported."""
    through: dict[str, list[str]] = {}
    for s, v, how in placement or []:
        if how == "along-conductor":
            through.setdefault(s, []).append(v)

    def names(v):
        v = sorted(set(v))
        return ", ".join(f"'{x}'" for x in v[:6]) + (f" and {len(v) - 6} more" if len(v) > 6 else "")
    out = []
    for s, v in through.items():
        out.append(f"Sheet '{s}' runs along the inside of the conductor {names(v)} and splits it: the part inside the "
                   "conductor has no meaning and can break the mesh (singular matrix, inconsistent mesh). Cut "
                   "the conductor out of the sheet (Subtract with Keep originals) or move the sheet onto the "
                   "conductor's faces")
    return out


def broken_body_notes(design: Design, tess: dict) -> list[tuple[str, str]]:
    """(level, message) of bodies that cannot be meshed as they are: an import that came out as a surface or a curve (a STEP
    body that is a shell or a face, not a solid), a solid without volume (a flat or open one), and a sheet that lies outside
    every solid (EMerge can only mesh volumes: the mesh update stops with a KeyError of three node numbers). Pure Python on
    the display tessellation (dim, bbox, volume), so the Validation Check and the solver both can run it before the mesher."""
    out: list[tuple[str, str]] = []
    live = [o for o in design.live_objects() if o.model and o.name in tess]
    solids = [tess[o.name].bbox for o in live if tess[o.name].dim == 3]
    near = min(1e-6, 1e-3 * max((b[k + 3] - b[k] for b in solids if len(b) == 6 for k in range(3)), default=0.0))
    for o in live:
        t = tess[o.name]
        first = o.history[0]
        src = ""
        if first.kind == "Import":
            body = first.props.get("Body", "")
            src = f" (Body {body} of {str(first.props.get('File', '')).replace(chr(92), '/').rsplit('/', 1)[-1]})"
        bb = t.bbox
        loose = (t.dim == 2 and bool(solids) and len(bb) == 6 and not any(
            all(bb[k] <= b[k + 3] + near and b[k] <= bb[k + 3] + near for k in range(3)) for b in solids))
        if loose:                       # one message for the object, whether it is an import or not
            out.append(("warning", f"The sheet '{o.name}'{src} lies outside every solid: EMerge can only mesh volumes, so the "
                                   "mesh stops with a KeyError of three node numbers. Move it onto a solid"
                                   + (" (a STEP body that is a surface, not a solid: export a solid from the CAD program)"
                                      if first.kind == "Import" else "") + ", or delete it"))
        elif t.dim in (0, 1) and first.kind == "Import":
            out.append(("warning", f"'{o.name}'{src} was imported as a {'curve' if t.dim == 1 else 'point'}, not a solid: it has "
                                   "no volume and the mesher cannot use it. Export a solid body from the CAD program or delete it"))
        elif t.dim == 2 and first.kind == "Import":
            out.append(("warning", f"'{o.name}'{src} was imported as a surface (a shell or a face), not a solid: EMerge can only "
                                   "mesh volumes, and a surface that is not part of a solid stops the mesh with a KeyError. "
                                   "Export a solid body from the CAD program, or delete it"))
        elif t.dim == 3 and len(bb) == 6:
            box = max((bb[3] - bb[0]) * (bb[4] - bb[1]) * (bb[5] - bb[2]), 0.0)
            if t.volume <= 0 or (box > 0 and t.volume < 1e-6 * box):
                out.append(("warning", f"'{o.name}'{src} is a solid without volume (flat, open or inside out: volume "
                                       f"{t.volume:.3g} m3 in a box of {box:.3g} m3): the mesher cannot mesh it. Repair it in "
                                       "the CAD program or delete it"))
    return out


def contact_messages(placement) -> list[str]:
    """Messages for objects that almost touch (kernel.occ.near_contacts, listed by sheet_placement as
    "gap:<m>" / "tangent:<m>"): the mesher can fail there ("Unknown model face", "Invalid boundary mesh") or
    the solution get NaN error estimates."""
    return [m for _, m in contact_notes(placement)]


def contact_notes(placement) -> list[tuple[str, str]]:
    """(level, message) of contact_messages: near-coincident parallel faces are warnings; a tangential touch
    is information only, since such models usually mesh and solve and the touch is often intended."""
    out = []
    for a, b, how in placement or []:
        kind, _, d = how.partition(":")
        if kind not in ("gap", "tangent"):
            continue
        try:
            um = f"{float(d) * 1e6:.3g} µm" if float(d) >= 1e-9 else "0 µm"
        except ValueError:
            um = "?"
        if kind == "gap":
            out.append(("warning", f"'{a}' and '{b}' almost touch: parallel faces {um} apart (a gap or overlap of a few "
                       "micrometres). The mesher can fail there (\"Unknown model face\", \"Invalid boundary mesh\"). "
                       "Make the faces coincide exactly, or overlap the objects clearly (0.05 mm or more), or "
                       "leave a real gap"))
        else:
            out.append(("info", f"'{a}' and '{b}' touch tangentially: an edge or face of one runs along the round "
                       f"face of the other (off by {um}), e.g. a via exactly as wide as the trace that ends on it. "
                       "Usually fine; if the solution reports \"NaN detected in the a-posteriori error estimate\", "
                       "make the via clearly wider or narrower than the trace, or let it overlap the edge"))
    return out


def _check_touchstone(project: Project, a, add) -> None:
    from pathlib import Path
    from .touchstone import ComponentImpedance
    path = Path(a.props.get("TouchstoneFile", "").strip())
    if not str(path) or str(path) == ".":
        add("Boundaries and Excitations", "error", f"'{a.name}': no Touchstone file given")
        return
    if not path.is_absolute() and project.path:
        path = Path(project.path).parent / path
    try:
        ComponentImpedance(path, a.props.get("TouchstoneMount", "Series"))
    except Exception as e:  # noqa: BLE001
        add("Boundaries and Excitations", "error", f"'{a.name}': Touchstone file {path}: {e}")


def validate(project: Project, design: Design, tess: dict | None = None, errors: dict | None = None,
             overlaps: list[Overlap] | None = None, sheets: list | None = None) -> list[Check]:
    out: list[Check] = []
    ev = design.evaluator(project)
    add = lambda c, l, m: out.append(Check(c, l, m))  # noqa: E731

    # Design settings / variables
    bad = False
    for name, expr in {**project.variables, **design.variables}.items():
        err = ev.check(expr) and ev.check(expr, allow_complex=True)    # complex: for reference impedances
        if err:
            add("Design Settings", "error", f"Variable '{name}': {err}")
            bad = True
    if not bad:
        add("Design Settings", "ok", f"Solution type {design.settings.get('SolutionType', 'Modal')}, "
                                     f"units {design.units}")

    # 3D model
    live = [o for o in design.live_objects() if o.model]
    if not live:
        add("3D Model", "error", "The model contains no objects")
    models_checked = set()
    for o in live:
        try:
            mat = project.material(o.material)
            if o.material not in models_checked:
                models_checked.add(o.material)
                try:
                    fn = dispersive_eps(mat, ev)
                    if fn is not None and mat.dispersion in OPTICAL_MODELS and design.setups:
                        fn(ev.freq(design.setups[0].props.get("Frequency", "1550nm")))
                except Exception as e:  # noqa: BLE001
                    add("3D Model", "error", f"Material '{o.material}' ({mat.dispersion}): {e}")
        except KeyError:
            add("3D Model", "error", f"'{o.name}': unknown material '{o.material}'")
        for c in o.history:
            for k, v in c.props.items():
                p = next((p for p in schema.GEOMETRY.get(c.kind, []) if p.name == k), None)
                if p and p.type in ("length", "expr", "int", "angle", "float") and str(v).strip():
                    err = ev.check(v)
                    if err:
                        add("3D Model", "error", f"'{o.name}' {c.kind}.{k}: {err}")
    for n, e in (errors or {}).items():
        add("3D Model", "error", f"'{n}': {e}")
    if overlaps is not None:
        for ov in overlaps:
            add("3D Model", ov.level, ov.message)
    elif tess is not None:
        solids = [(n, tess[n]) for n in overlap_candidates(project, design, tess)]
        for i in range(len(solids)):
            for j in range(i + 1, len(solids)):
                a, ta = solids[i]
                b, tb = solids[j]
                if _boxes_overlap(ta.bbox, tb.bbox) and not _contains(ta.bbox, tb.bbox) and not _contains(tb.bbox, ta.bbox) \
                        and not _harmless(project, design, a, b):
                    add("3D Model", "warning", f"Objects '{a}' and '{b}' may intersect; partial overlaps of "
                                               "different materials are only allowed for a metal in a dielectric "
                                               "(material override)")
    for lv, m in broken_body_notes(design, tess or {}):
        add("3D Model", lv, m)
    for m in sheet_messages(design, sheets):
        add("3D Model", "warning", m)
    for lv, m in contact_notes(sheets):
        add("3D Model", lv, m)
    if not any(c.level == "error" for c in out if c.category == "3D Model"):
        add("3D Model", "ok", f"{len(live)} objects")

    # boundaries and excitations
    from .materials import solid_conductors
    names = {o.name for o in design.live_objects()}
    for a in design.boundaries + design.excitations:
        refs = {f.obj for f in a.faces} | set(a.objects)
        missing = refs - names
        if missing:
            add("Boundaries and Excitations", "error", f"'{a.name}' references missing object(s): {', '.join(missing)}")
        if not refs and a.kind != "Incident Plane Wave":
            add("Boundaries and Excitations", "error", f"'{a.name}' has no assignment")
        if a.kind in schema.UNSUPPORTED_BOUNDARIES:
            add("Boundaries and Excitations", "warning", f"'{a.name}': {schema.UNSUPPORTED_BOUNDARIES[a.kind]}")
        if a.kind == "Finite Conductivity" and a.enabled and a.props.get("TwoSided", "True") != "True" \
                and refs - solid_conductors(project, design, refs):
            add("Boundaries and Excitations", "warning",
                f"'{a.name}' is one-sided: one surface impedance carries the current of both sides of the sheet, "
                "which overestimates the conductor loss up to 2x for a strip or a sheet in air (a sheet in air "
                "carries current on both sides). Switch on Two-sided unless the sheet lies on a ground or thin substrate.")
        if a.kind == "Finite Conductivity" and a.enabled:
            try:
                schema.huray(a.props, ev)
            except Exception as e:  # noqa: BLE001
                add("Boundaries and Excitations", "error", f"'{a.name}': {e}")
        if a.kind == "Lumped RLC" and a.enabled and a.props.get("Model") == "Touchstone":
            _check_touchstone(project, a, add)
        for k, v in a.props.items():
            p = next((p for p in schema.BOUNDARIES.get(a.kind, []) + schema.EXCITATIONS.get(a.kind, [])
                      + schema.STATIC_BOUNDARIES.get(a.kind, []) + schema.ALL_STATIC_EXCITATIONS.get(a.kind, [])
                      + schema.MS_BOUNDARIES.get(a.kind, []) + schema.MS_EXCITATIONS.get(a.kind, [])
                      if p.name == k), None)
            if p and p.type in ("length", "expr", "angle", "float") and str(v).strip() and ev.check(v):
                add("Boundaries and Excitations", "error", f"'{a.name}'.{k}: {ev.check(v)}")
            if p and p.type == "impedance" and str(v).strip():
                err = ev.check(v, allow_complex=True)
                if not err and not ev.complex_value(v).real > 0:
                    err = "the real part of a reference impedance must be positive"
                if err:
                    add("Boundaries and Excitations", "error", f"'{a.name}'.{k}: {err}")
        if a.kind in ("Radiation", "PML"):
            for o in sorted(refs & names):
                try:
                    mat = project.material(design.obj(o).material)
                    cond = float(mat.conductivity or 0)
                except Exception:  # noqa: BLE001
                    continue
                if mat.pec or cond > 1e4:
                    add("Boundaries and Excitations", "error",
                        f"'{a.name}' is on '{o}' whose material is {mat.name}: the radiation region must be a "
                        "dielectric (air or vacuum), a conductor leaves nothing to solve")
    primaries = {b.name for b in design.boundaries if b.kind == "Primary" and b.enabled}
    secondaries = [b for b in design.boundaries if b.kind == "Secondary" and b.enabled]
    for b in secondaries:
        pname = b.props.get("Primary", "").strip()
        if pname not in primaries:
            add("Boundaries and Excitations", "error", f"'{b.name}': its Primary boundary '{pname}' does not exist "
                                                       "or is disabled")
    if not secondaries and any(e.kind == "Floquet Port" and e.enabled for e in design.excitations):
        add("Boundaries and Excitations", "error", "Floquet ports need a periodic cell: assign Primary / Secondary "
                                                   "boundary pairs to the side faces")
    if tess and not design.ports() and any(e.kind == "Incident Plane Wave" and e.enabled
                                           for e in design.excitations):
        for b in design.boundaries:
            if b.kind != "Radiation" or not b.enabled:
                continue
            for o in {f.obj for f in b.faces}:
                t = tess.get(o)
                if t is None:
                    continue
                n = len(t.face_normal)
                have = {f.face for f in b.faces if f.obj == o}
                if len(have) < n:
                    add("Boundaries and Excitations", "warning",
                        f"'{b.name}' covers {len(have)} of {n} faces of '{o}'. The incident wave enters only "
                        "through radiation faces; the other faces are Perfect E and reflect it. Assign the "
                        "radiation boundary to all outer faces (or use Auto Open).")
    pws = [e for e in design.excitations if e.kind == "Incident Plane Wave" and e.enabled]
    if pws and not design.ports():
        rads = [b for b in design.boundaries if b.kind == "Radiation" and b.enabled]
        if design.settings.get("AutoOpen", "Off") == "Off" and not rads:
            add("Boundaries and Excitations", "error", f"'{pws[0].name}' needs a radiation boundary (or Auto Open): "
                                                       "the incident wave enters through it")
        elif tess and rads:
            from . import planewave
            region = [o for b in rads for o in {f.obj for f in b.faces} | set(b.objects) if o in tess]
            for e in pws:
                try:
                    _, _, origin = planewave.vectors(e.props, ev)
                except Exception:  # noqa: BLE001
                    continue
                inside = any(all(tess[o].bbox[i] - 1e-9 <= origin[i] <= tess[o].bbox[i + 3] + 1e-9 for i in range(3))
                             for o in region)
                if region and not inside:
                    add("Boundaries and Excitations", "warning",
                        f"'{e.name}': the zero phase position lies outside the radiation boundary region "
                        f"({', '.join(sorted(set(region)))}). Place it inside the region.")
        for o in _side_radiation_objects(design, rads, pws, ev, tess or {}):
            if _is_dielectric_or_lossy(project, design.obj(o).material):
                add("Boundaries and Excitations", "warning",
                    f"'{o}' ({design.obj(o).material}) touches the radiation boundary with a side face (parallel to "
                    "the incidence direction). The incident wave is defined in free space outside the boundary, so "
                    "it enters this object and the region behind it from the sides too. Surround the objects with "
                    "an air region, or model an infinite wall with periodic (Primary / Secondary) or "
                    "Perfect E / Perfect H side walls.")
    ports = design.ports()
    nums = []
    for e in ports:
        try:
            nums.append(ev.integer(e.props["PortNumber"]))
        except ExprError:
            pass
    static = schema.is_static(design)
    magnetic = schema.is_magnetostatic(design)
    planar = schema.is_planar(design)
    if magnetic:
        live = [a for a in design.boundaries + design.excitations if a.enabled]
        if not any(a.kind in schema.MS_EXCITATIONS for a in live):
            add("Boundaries and Excitations", "error",
                "No Coil or Permanent Magnet: a magnetostatic problem needs a source of the field")
        for a in live:
            if a.kind not in schema.MS_BOUNDARIES and a.kind not in schema.MS_EXCITATIONS:
                add("Boundaries and Excitations", "warning",
                    f"'{a.name}' ({a.kind}) has no meaning in a Magnetostatic solution; the solver ignores it")
            elif a.kind in schema.MS_EXCITATIONS and a.faces:
                owners = {f.obj for f in a.faces}
                if a.kind == "Permanent Magnet":
                    add("Boundaries and Excitations", "error",
                        f"'{a.name}': a Permanent Magnet is assigned to objects, not to faces")
                elif len(a.faces) != 2 or len(owners) != 1 or a.objects:
                    add("Boundaries and Excitations", "error",
                        f"'{a.name}': a Coil on faces needs exactly two faces of one object (the terminals where "
                        "the current enters and leaves); assign it to the object for a winding around an axis")
    elif static:
        live = [a for a in design.boundaries + design.excitations if a.enabled]
        if not any(a.kind in ("Voltage", "Ground") for a in live):
            add("Boundaries and Excitations", "error",
                "No Voltage or Ground: a static problem needs at least one conductor (electrode) at a fixed potential")
        for a in live:
            if a.kind not in schema.STATIC_BOUNDARIES and a.kind not in schema.excitation_table(design):
                add("Boundaries and Excitations", "warning",
                    f"'{a.name}' ({a.kind}) has no meaning in a {design.settings.get('SolutionType')} solution; "
                    "the solver ignores it")
        if schema.is_dc(design):
            conducting = False
            for o in design.live_objects():
                try:
                    mat = project.material(o.material)
                    if not mat.pec and float(ev.value(mat.conductivity or "0")) > 0:
                        conducting = True
                        break
                except Exception:  # noqa: BLE001
                    continue
            if not conducting:
                add("Boundaries and Excitations", "error",
                    "No conducting material: DC conduction needs an object of a material with a conductivity "
                    "(PEC objects are electrodes, the current flows in the materials between them)")
    elif design.settings.get("SolutionType") != "Eigenmode":
        if not ports and not any(e.kind == "Incident Plane Wave" for e in design.excitations):
            add("Boundaries and Excitations", "error", "No excitations defined")
        if sorted(nums) != list(range(1, len(nums) + 1)):
            add("Boundaries and Excitations", "error", f"Port numbers must be 1..N without gaps, found {sorted(nums)}")
    if tess and not planar:     # a planar port sits at a line end, not on a solved boundary
        from .portcap import interior_message, interior_wave_ports
        try:
            interior = interior_wave_ports(project, design, tess)
        except Exception:  # noqa: BLE001 - a geometry test must never stop the check
            interior = []
        for name in interior:
            add("Boundaries and Excitations", "error", interior_message(name, design))
    open_bc = design.settings.get("AutoOpen", "Off") != "Off" or any(
        b.kind in ("Radiation", "PML") for b in design.boundaries)
    if magnetic:
        add("Boundaries and Excitations", "ok", "Outer faces without an assignment: the flux runs along them (B·n = 0)")
    elif static:
        if not open_bc:
            add("Boundaries and Excitations", "ok", "Outer faces without an assignment: no normal flux (D·n = 0)")
    elif planar:
        from ..solver.planar import check_design
        for level, msg in check_design(project, design):
            add("Boundaries and Excitations", level, msg)
    elif not open_bc:
        add("Boundaries and Excitations", "ok", "Outer boundary is Perfect E (closed problem)")
        from ..solver import scaling
        if any(e.kind == "Wave Port" and e.enabled for e in design.excitations) and \
                scaling.enlarged(design, ev).enlarged != 1 and any(s.props.get("PortsOnly") != "True" for s in design.setups):
            add("Boundaries and Excitations", "warning", "The outer walls are perfect conductors: light radiated by a "
                "bend, a taper or a splitter stays in the model, and its loss comes out too small. Assign Radiation or "
                "PML to the outer faces of the cladding (the ports may lie on them)")
    if not any(c.level == "error" for c in out if c.category == "Boundaries and Excitations"):
        add("Boundaries and Excitations", "ok", f"{len(design.boundaries)} boundaries, {len(design.excitations)} excitations")

    # mesh operations
    for m in design.mesh_ops:
        refs = {f.obj for f in m.faces + m.edges} | set(m.objects)     # Length Based On Edges: edges only
        if refs - names:
            add("Mesh Operations", "error", f"'{m.name}' references missing objects")
        if not refs:
            add("Mesh Operations", "error", f"'{m.name}' has no assignment")
        elif m.enabled and m.kind == "Length Based On Edges" and not m.edges:
            add("Mesh Operations", "warning", f"'{m.name}' is Length Based On Edges but has no edges assigned "
                                              "(only objects or faces), so it has no effect. Assign edges, or "
                                              "use Length Based On Selection.")
    if not any(c.category == "Mesh Operations" for c in out):
        add("Mesh Operations", "ok", f"{len(design.mesh_ops)} mesh operations")

    # analysis
    if not design.setups:
        add("Analysis Setup", "error", "No solution setup defined")
    for s in design.setups:
        props = schema.setup_props(design, s) if planar else schema.EIGEN_SETUP if s.eigen else schema.SETUP
        for p in props:
            v = s.props.get(p.name, p.default)
            if p.type in ("freq",) and schema.is_visible(p, s.props):
                err = ev.check(v)
                if err:
                    add("Analysis Setup", "error", f"{s.name}.{p.name}: {err}")
        if not s.eigen and not planar and s.props.get("SolutionFrequencyMode") == "Multi-Frequencies":
            entries = schema.frequency_entries(s.props.get("MultiFrequencies", ""))
            if not entries:
                add("Analysis Setup", "error", f"{s.name}.MultiFrequencies: no frequency given")
            for x, ds in entries:
                err = ev.check(x)
                if err:
                    add("Analysis Setup", "error", f"{s.name}.MultiFrequencies '{x}': {err}")
                if ds:
                    try:
                        ok = float(ds) > 0
                    except ValueError:
                        ok = False
                    if not ok:
                        add("Analysis Setup", "error",
                            f"{s.name}.MultiFrequencies '{x}:{ds}': Max Delta S must be a number > 0")
        for sw in s.sweeps:
            for p in schema.SWEEP:
                if p.type == "freq" and schema.is_visible(p, sw.props):
                    err = ev.check(sw.props.get(p.name, p.default))
                    if err:
                        add("Analysis Setup", "error", f"{s.name}:{sw.name}.{p.name}: {err}")
            try:
                from ..solver.sweeps import sweep_frequencies
                sweep_frequencies(sw.props, ev)
            except ValueError as e:
                if "wavelength" in str(e):
                    add("Analysis Setup", "error", f"{s.name}:{sw.name}: {e}")
            except Exception:  # noqa: BLE001  (reported above, or by the solver)
                pass
        # a planar mesh is sized for the highest frequency of the setup and its sweeps
        if not planar and not any(c.level == "error" for c in out if c.category == "Analysis Setup"):
            for msg in sweep_coverage(project, design, s):
                add("Analysis Setup", "warning", msg)
    if design.setups and not any(c.level == "error" for c in out if c.category == "Analysis Setup"):
        add("Analysis Setup", "ok", f"{len(design.setups)} setup(s)")

    # radiation
    if design.spheres and not open_bc and not planar:
        add("Radiation", "warning", "Far field setup without radiation/PML boundary or Auto Open")
    elif design.spheres:
        add("Radiation", "ok", f"{len(design.spheres)} far field setup(s)")

    if design.emissions:
        from . import emission_sweep, signals
        why = emission_sweep.missing(design, ev)
        if why:
            add("Radiation", "warning", f"Emission: {why} EMC Test (right click on Results) adds what is needed")
        for wrong in (emission_sweep.closed(design), signals.check(design, ev)):
            if wrong:
                add("Radiation", "warning", f"Emission: {wrong}")

    # the installation: an empty metadata folder of an earlier EMerge (an update that could not remove it
    # completely) stopped every solve of 0.4.21 at the start; the solver reads past it now, the setup removes it
    from .. import pkgmeta
    for path in pkgmeta.broken("emerge"):
        add("Analysis Setup", "warning", f"The Hertzon installation has an empty leftover folder of an earlier "
                                         f"EMerge version ({path}); the next update or the installer removes it, "
                                         f"or delete that folder by hand")
    return out


# a switched-on sweep may reach this far above the highest adaptive frequency before its upper end is solved on a
# mesh that is clearly too coarse: elements per wavelength fall with 1/f, the lambda/3 of the initial mesh becomes
# lambda/2 at 1.5x. Below that (patch assistant +-15 %, a band around its centre) the adapted mesh carries the sweep.
SWEEP_ABOVE_ADAPTIVE = 1.5
C0 = 299792458.0


def sweep_coverage(project: Project, design: Design, setup) -> list[str]:
    """Warnings when the switched-on sweeps of `setup` leave what its adaptive mesh and open region cover.
    Every sweep, whether solved with the setup or alone on the stored adaptive mesh, is solved on the mesh
    adapted at the setup's adaptive frequencies; it is never refined for the sweep. A wideband (e.g. UWB) sweep
    far above them needs adaptive frequencies at its upper end (Broadband or Multi-Frequencies). A fixed open
    region padding must stay at least lambda/4 at the lowest frequency (the automatic one is lambda/3 there)."""
    if getattr(setup, "eigen", False) or setup.props.get("PortsOnly") == "True" or \
            getattr(design, "kind", "3d") == "circuit":
        return []
    try:
        from ..solver.bridge import adaptive_frequencies
        from ..solver.sweeps import single_point_warning, sweep_frequencies
        ev = design.evaluator(project)
        fa = adaptive_frequencies(setup, ev)
        lows, out = list(fa), []
        for sw in setup.sweeps:
            if sw.props.get("Enabled", "True") != "True":
                continue
            f = sweep_frequencies(sw.props, ev)
            if not len(f):
                continue
            one = single_point_warning(sw.props, f)
            if one:
                out.append(f"Sweep {setup.name}:{sw.name} {one}")
            lows.append(float(min(f)))
            f_max = float(max(f))
            if f_max > SWEEP_ABOVE_ADAPTIVE * max(fa):
                at = ", ".join(f"{x / 1e9:.4g}" for x in fa)
                out.append(f"{setup.name}:{sw.name} reaches {f_max / 1e9:.4g} GHz, but the mesh is adapted at {at} GHz "
                           f"only ({f_max / max(fa):.2g}x higher). Sweeps are solved on that mesh, it is not refined "
                           f"for them, so the upper end is under-resolved. Adapt there too: SolutionFrequencyMode "
                           f"Broadband (LowFrequency/HighFrequency over the sweep) or Multi-Frequencies including "
                           f"{f_max / 1e9:.4g}GHz")
        st = design.settings
        pad = str(st.get("AutoOpenPadding", "") or "").strip()
        if st.get("AutoOpen", "Off") not in ("Off", "Auto Open - Filter") and pad:
            margin, lam = ev.length(pad), C0 / min(lows)
            if margin < lam / 4 * (1 - 1e-6):
                out.append(f"Open region padding {margin * 1e3:.4g} mm is below lambda/4 ({lam / 4 * 1e3:.4g} mm) at "
                           f"the lowest frequency of {setup.name}, {min(lows) / 1e9:.4g} GHz: the radiation boundary "
                           f"is too close there. Enlarge AutoOpenPadding or leave it empty (automatic: lambda/3 at "
                           f"the lowest frequency of the switched-on sweeps)")
        return out
    except Exception:  # noqa: BLE001
        return []


def _side_radiation_objects(design: Design, rads, pws, ev, tess: dict) -> list[str]:
    """Objects with a radiation face that the incident wave grazes (face normal not along k). Entry and exit
    faces (normal along k) are fine whatever the material: the free-space wave meets the object head-on there.
    Whole-object assignments use the tessellated face normals; without them the object counts as touching."""
    import numpy as np
    from . import planewave
    names = {o.name for o in design.live_objects()}
    ks = []
    for e in pws:
        try:
            ks.append(np.asarray(planewave.vectors(e.props, ev)[0], float))
        except Exception:  # noqa: BLE001
            pass

    def side(normal) -> bool:
        n = np.asarray(normal, float)
        if not ks or n.shape != (3,) or not np.linalg.norm(n):
            return True
        n = n / np.linalg.norm(n)
        return any(abs(n @ k) / max(np.linalg.norm(k), 1e-300) < 0.99 for k in ks)
    out = set()
    for b in rads:
        for f in b.faces:
            if f.obj not in names:
                continue
            if len(f.sig) >= 6:
                normal = f.sig[3:6]
            elif f.obj in tess and 0 <= f.face < len(tess[f.obj].face_normal):
                normal = tess[f.obj].face_normal[f.face]
            else:
                normal = None
            if side(normal) if normal is not None else True:
                out.add(f.obj)
        for o in set(b.objects) & names:
            t = tess.get(o)
            if t is None or any(side(n) for n in t.face_normal):
                out.add(o)
    return sorted(out)


def _is_dielectric_or_lossy(project: Project, name: str) -> bool:
    """True for a material that is not free space but no conductor either (conductors on a radiation
    boundary are an error of their own): permittivity or permeability clearly other than 1 (air, 1.0006,
    counts as free space), or any loss."""
    try:
        m = project.material(name)
        vals = [float(m.permittivity or 1), float(m.permeability or 1), float(m.conductivity or 0),
                float(m.loss_tangent or 0), float(m.magnetic_loss_tangent or 0)]
    except Exception:  # noqa: BLE001
        return False
    if m.pec or vals[2] > 1e4:
        return False
    return (abs(vals[0] - 1) > 0.01 or abs(vals[1] - 1) > 0.01 or any(v > 0 for v in vals[2:])
            or m.dispersion not in ("", "None") or m.anisotropic)


def _boxes_overlap(a, b) -> bool:
    return all(a[i] < b[i + 3] - 1e-12 and b[i] < a[i + 3] - 1e-12 for i in range(3))


def _contains(a, b) -> bool:
    return all(a[i] <= b[i] + 1e-12 and b[i + 3] <= a[i + 3] + 1e-12 for i in range(3))


def worst(checks: list[Check], category: str) -> str:
    lv = [c.level for c in checks if c.category == category]
    if "error" in lv:
        return "error"
    if "warning" in lv:
        return "warning"
    if "info" in lv:
        return "info"
    return "ok"
