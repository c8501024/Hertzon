"""MCP tools for post-processing on the saved fields: Fields Calculator expressions (Poynting flux through any
surface, closed or open, volume integrals, maxima, point values) and the power budget of an excitation (accepted,
radiated and lost power, the losses per object and material split into dielectric/conduction and magnetic),
Edit Sources and the animation of field plots in the window.

The evaluation is the one of the Fields Calculator in the window (gui.calc_bridge): the same names, units and
geometry (a solid is its volume, or in flux() its closed boundary with the normal pointing out; a sheet is a
face, drawn sheets outside the model are cut from the solver mesh)."""
from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from . import live
from .protocol import Tool, ToolError, max_wait, pause, progress
from .tools import _abspath, _gui_for, _out_dir, _r, _schema, load, tessellate


# ------------------------------------------------------------------------------------------------
# helpers
# ------------------------------------------------------------------------------------------------
def _doc(ctx):
    """What the Fields Calculator needs of a window document: project, design, the display geometry."""
    tess, errors = tessellate(ctx.proj, ctx.des)
    return SimpleNamespace(project=ctx.proj, design=ctx.des, design_name=ctx.des.name, tess=tess,
                           evaluator=lambda: ctx.des.evaluator(ctx.proj)), errors


def _store(ctx, args):
    from ..solver.lazy_fields import frequencies
    from ..solver.results import ResultStore
    d = ctx.des
    if not ctx.proj.path:
        raise ToolError("The project is not saved yet")
    setup = args.get("setup") or (d.setups[0].name if d.setups else None)
    if setup is None:
        raise ToolError("The design has no setup")
    st = ResultStore(_out_dir(ctx, setup))
    sol = args.get("solution") or "LastAdaptive"
    fr = frequencies(st, sol)
    if not fr:
        have = sorted({p.stem.split("_", 1)[1] for pat in ("fields_*.npz", "solution_*.npz")
                       for p in st.folder.glob(pat)} - {""}) if st.folder.exists() else []
        raise ToolError(f"No saved fields for '{setup} : {sol}' (Save fields of the setup or a Discrete/Fast sweep). "
                        f"Solutions with fields: {have or 'none'}")
    return setup, sol, st, fr


def _freq_indices(args, fr: list[float], ev) -> list[int]:
    if args.get("all_frequencies"):
        return list(range(len(fr)))
    if args.get("frequency") is not None:
        f = args["frequency"]
        f = float(f) if isinstance(f, (int, float)) else ev.freq(str(f))
        return [int(np.argmin(np.abs(np.asarray(fr) - f)))]
    k = int(args.get("freq_index", 0))
    if not 0 <= k < len(fr):
        raise ToolError(f"freq_index {k} out of range: {len(fr)} frequencies with fields")
    return [k]


def _value(res) -> dict:
    from ..post.calc import units as UN
    v = res.value
    out = {"text": res.text(6), "unit": UN.label(res.unit)}
    if np.ndim(v) == 1:
        out["value"] = [{"re": _r(complex(x).real), "im": _r(complex(x).imag)} for x in v]
    else:
        c = complex(v)
        out["value"] = _r(c.real) if abs(c.imag) <= 1e-12 * max(abs(c), 1e-300) else \
            {"re": _r(c.real), "im": _r(c.imag)}
    if res.notes:
        out["notes"] = list(res.notes)
    return out


# ------------------------------------------------------------------------------------------------
# evaluate_fields
# ------------------------------------------------------------------------------------------------
def t_evaluate_fields(args):
    from ..gui import calc_bridge as CB
    from ..post.calc import lang as L
    from ..post.calc.evaluate import Evaluator
    ctx = load(args)
    exprs = args.get("expressions") or ([args["expr"]] if args.get("expr") else [])
    if not exprs:
        raise ToolError("Give expressions, e.g. ['flux(Box1, re(S))', 'int_vol(Sub, 0.5*omega*eps0*eps_r*tand*|E|^2)']")
    setup, sol, st, fr = _store(ctx, args)
    doc, _ = _doc(ctx)
    env = CB.make_env(doc)
    ev = ctx.des.evaluator(ctx.proj)
    port = int(args.get("port", 1))
    phase = float(args.get("phase_deg", 0.0))
    ks = _freq_indices(args, fr, ev)
    rows = []
    for k in ks:
        try:
            source = CB.DocFieldSource(doc, f"{setup} : {sol}", k, port, store=st)
        except L.CalcError as e:
            raise ToolError(str(e)) from None
        row = {"freq_GHz": _r(fr[k] / 1e9), "values": {}}
        evaluator = Evaluator(env, source, phase)
        for src in exprs:
            try:
                info = L.analyze(src, env)
                if info.field:
                    row["values"][src] = {"error": "a field, not a value: integrate it (int_vol, flux, int_surf), "
                                                   "take max(...) or a point value at(point(...), ...)"}
                    continue
                row["values"][src] = _value(evaluator.value(src))
            except L.CalcError as e:
                row["values"][src] = {"error": str(e)}
        rows.append(row)
    from ..model import sources as SRC
    out = {"setup": setup, "solution": sol, "port": port, "rows": rows}
    if SRC.get(ctx.des, SRC.field_names(st)) is not None:
        out["note"] = ("Edit Sources is set for this design: the fields are its superposition of the ports, as in the "
                       "field plots of the window, not port " + str(port) + " alone")
    return out


# ------------------------------------------------------------------------------------------------
# power budget
# ------------------------------------------------------------------------------------------------
def _port_source(doc, label: str, k: int, port: int, store):
    """DocFieldSource of one port alone (1 W incident), whatever Edit Sources is set to."""
    from ..gui import calc_bridge as CB
    from ..post.calc.lang import CalcError

    class PortSource(CB.DocFieldSource):
        def nodal(self, which):
            key = f"{which}_{self.fi}_{self.port}"
            if key not in self.fields:
                raise CalcError(f"No {which} field for port {self.port} at this frequency")
            return np.asarray(self.fields[key], np.complex128).reshape(len(self.tets), self.npt, 3)
    return PortSource(doc, label, k, port, store=store)


def _index_at(data, f: float):
    """Index k of freq_k in a stored npz (huygens_, losses_) at frequency f, or None."""
    if data is None:
        return None
    for key in data:
        if key.startswith("freq_") and abs(float(data[key][0]) - f) <= 1e-6 * f:
            return int(key.split("_")[1])
    return None


DIELECTRIC = "int_vol({o}, 0.5*(sigma + omega*eps0*eps_r*tand)*|E|^2)"
MAGNETIC = "int_vol({o}, 0.5*omega*mu0*mu_r*tandm*|H|^2)"


def _loss_objects(ctx):
    """Meshed objects of a lossy dielectric or magnetic material (conductors dissipate on their surface)."""
    from ..model.materials import is_conductor
    ev = ctx.des.evaluator(ctx.proj)
    out = []
    for o in ctx.des.live_objects():
        if not o.model or o.dim != 3:
            continue
        try:
            m = ctx.proj.material(o.material)
        except Exception:  # noqa: BLE001
            continue
        if is_conductor(m):
            continue

        def num(t):
            try:
                return abs(float(ev.value(t or "0")))
            except Exception:  # noqa: BLE001
                return 0.0
        if num(m.loss_tangent) or num(m.conductivity) or num(m.magnetic_loss_tangent) or \
                getattr(m, "dispersion", "") in ("Djordjevic-Sarkar", "Debye"):
            out.append((o.name, o.material))
    return out


def _surface_loss_sources(ctx) -> list[str]:
    """Parts that dissipate on a surface: finite conductors (not PEC), finite conductivity and impedance
    boundaries, lumped RLC with a resistance."""
    out = []
    for o in ctx.des.live_objects():
        if not o.model:
            continue
        try:
            m = ctx.proj.material(o.material)
        except Exception:  # noqa: BLE001
            continue
        from ..model.materials import is_conductor
        if is_conductor(m) and not m.pec:
            out.append(o.name)
    out += [b.name for b in ctx.des.boundaries
            if b.enabled and b.kind in ("Finite Conductivity", "Impedance", "Lumped RLC")]
    return out


def t_get_power_budget(args):
    from ..gui import calc_bridge as CB
    from ..post.calc import lang as L
    from ..post.calc.evaluate import Evaluator
    ctx = load(args)
    setup, sol, st, fr = _store(ctx, args)
    ev = ctx.des.evaluator(ctx.proj)
    ks = _freq_indices(args, fr, ev)
    sp = st.sparams(sol)
    pmap = st.read_json("ports.json", []) or []
    ports = [int(p["number"]) for p in pmap if p.get("kind") != "Incident Plane Wave"]
    if args.get("port") is not None:
        ports = [int(args["port"])]
    if not ports:
        raise ToolError("The solution has no port excitation (a plane wave has no accepted power)")
    huy = st.npz(f"huygens_{sol}.npz")
    loss = st.npz(f"losses_{sol}.npz")
    doc, _ = _doc(ctx)
    env = CB.make_env(doc)
    objs = _loss_objects(ctx)
    surface = _surface_loss_sources(ctx)
    rows = []
    for k in ks:
        f = fr[k]
        for port in ports:
            row = {"freq_GHz": _r(f / 1e9), "port": port, "P_incident_W": 1.0}
            if sp is not None:
                kk = int(np.argmin(np.abs(np.asarray(sp["freq"], float) - f)))
                S = np.asarray(sp["S"])[kk]
                if port - 1 < S.shape[1] and abs(float(sp["freq"][kk]) - f) <= 1e-6 * f:
                    row["P_accepted_W"] = _r(1.0 - float(np.sum(np.abs(S[:, port - 1]) ** 2)))
                    refl = float(abs(S[port - 1, port - 1]) ** 2)
                    row["P_reflected_W"] = _r(refl)
                    row["P_to_other_ports_W"] = _r(1.0 - row["P_accepted_W"] - refl)
            kh = _index_at(huy, f)
            if kh is not None and f"Prad_{kh}_{port}" in huy:
                row["P_radiated_W"] = _r(float(huy[f"Prad_{kh}_{port}"][0]))
            kl = _index_at(loss, f) if loss is not None and int(loss["ok"][0]) else None
            if kl is not None and f"Ploss_{kl}" in loss:
                pl = list(np.asarray(loss["ports"]).tolist())
                if port in pl:
                    i = pl.index(port)
                    row["P_loss_W"] = _r(max(0.0, float(np.real(loss[f"Ploss_{kl}"][i, i]))))
            # losses per object from the fields (the same field the window shows for this port alone)
            per_obj, per_mat = {}, {}
            if objs:
                try:
                    source = _port_source(doc, f"{setup} : {sol}", k, port, st)
                    E = Evaluator(env, source)
                    for name, mat in objs:
                        pd = float(np.real(E.value(DIELECTRIC.format(o=name)).value))
                        pm = float(np.real(E.value(MAGNETIC.format(o=name)).value))
                        per_obj[name] = {"material": mat, "dielectric_W": _r(pd), "magnetic_W": _r(pm)}
                        a = per_mat.setdefault(mat, {"dielectric_W": 0.0, "magnetic_W": 0.0})
                        a["dielectric_W"] += pd
                        a["magnetic_W"] += pm
                except L.CalcError as e:
                    row["volume_losses"] = f"not available: {e}"
            vol = sum(v["dielectric_W"] + v["magnetic_W"] for v in per_mat.values())
            if per_obj:
                row["volume_loss_by_object"] = per_obj
                row["volume_loss_by_material"] = {m: {k2: _r(v) for k2, v in a.items()} for m, a in per_mat.items()}
                row["P_volume_loss_W"] = _r(vol)
                if "P_loss_W" in row:
                    row["P_surface_and_lumped_loss_W"] = _r(max(0.0, row["P_loss_W"] - vol))
            if "P_loss_W" not in row and not surface and "volume_losses" not in row:
                # no far field surface, so the solver stored no total: without surface losses it is the volume sum
                row["P_loss_W"] = _r(vol)
            if {"P_accepted_W", "P_loss_W"} <= set(row) and ("P_radiated_W" in row or huy is None):
                row["balance"] = _r(row.get("P_radiated_W", 0.0) + row["P_loss_W"] - row["P_accepted_W"], 4)
            rows.append(row)
    out = {"setup": setup, "solution": sol, "rows": rows,
           "reading": "Incident 1 W at the port. P_accepted = 1 - sum |S_m,port|^2 = reflected and transmitted "
                      "power removed; P_radiated through the far field surface (radiation boundary or PML, none "
                      "for a closed model); P_loss from the solver (volume, finite conductivity, impedance and "
                      "lumped RLC). balance = P_radiated + P_loss - P_accepted (0 when converged). Volume losses "
                      "per object: dielectric/conduction 1/2 (sigma + omega eps0 eps_r tan d)|E|^2, magnetic "
                      "1/2 omega mu0 mu_r tan d_m |H|^2; the rest of P_loss is on surfaces and lumped elements."}
    if huy is None:
        out["note"] = "No far field surface in this solution: no radiated power (closed model or no open boundary)"
        if surface:
            out["note"] += ("; the solver's total loss is stored with the far field surface only, so the losses on "
                            f"surfaces and lumped elements ({', '.join(surface[:8])}) are not in this budget")
    return out


# ------------------------------------------------------------------------------------------------
# Edit Sources
# ------------------------------------------------------------------------------------------------
def _source_names(ctx) -> list[str] | None:
    """Terminals or port modes whose fields the newest solution of the design stores (Edit Sources lists those);
    None when the fields are stored per port."""
    from ..solver.results import ResultStore
    best, newest = None, -1.0
    if not ctx.proj.path:
        return None
    for s in ctx.des.setups:
        p = _out_dir(ctx, s.name) / "field_sources.json"
        if p.exists() and p.stat().st_mtime > newest:
            best, newest = ResultStore(p.parent).read_json("field_sources.json"), p.stat().st_mtime
    return [q["name"] for q in best] if best else None


def _source_key(ctx, key: str, names: list[str]) -> str:
    """A source of the table by name, or a port by its number."""
    if key in names:
        return key
    if str(key).strip().isdigit():
        for e in ctx.des.ports():
            if e.props.get("PortNumber", "").strip() == str(key).strip() and e.name in names:
                return e.name
    raise ToolError(f"No source '{key}'; sources: {names}")


def _source_value(key: str, v) -> tuple[float | None, float | None]:
    """(magnitude, phase deg) of one entry: {"power_W" | "amplitude_V_per_m" | "mag", "phase_deg" | "phase"};
    None for what the entry leaves out (it keeps its value)."""
    if not isinstance(v, dict):
        raise ToolError(f"{key}: give an object such as {{\"power_W\": 1, \"phase_deg\": 90}}")
    bad = [k for k in v if k not in ("power_W", "amplitude_V_per_m", "mag", "phase_deg", "phase")]
    if bad:
        raise ToolError(f"{key}: unknown keys {bad}; use power_W (ports) or amplitude_V_per_m (incident wave), "
                        "and phase_deg")
    try:
        mag = v.get("power_W", v.get("amplitude_V_per_m", v.get("mag")))
        ph = v.get("phase_deg", v.get("phase"))
        ph = None if ph is None else float(ph)
        mag = None if mag is None else float(mag)
    except (TypeError, ValueError):
        raise ToolError(f"{key}: magnitude and phase are numbers") from None
    if mag is not None and (not np.isfinite(mag) or mag < 0):
        raise ToolError(f"{key}: the magnitude is a number >= 0")
    if ph is not None and not np.isfinite(ph):
        raise ToolError(f"{key}: the phase is a finite number")
    return mag, ph


def _sources_table(ctx, names) -> dict:
    from ..model import sources as SRC
    d = ctx.des
    cur = SRC.get(d, names)
    shown = cur or SRC.defaults(d, names)
    kinds = {e.name: e.kind for e in d.excitations}
    rows = []
    for n, v in shown.items():
        if kinds.get(n) == "Incident Plane Wave":
            rows.append({"name": n, "type": "Incident Wave", "amplitude_V_per_m": _r(v["mag"]),
                         "phase_deg": _r(v["phase"])})
        else:
            rows.append({"name": n, "type": "Port" if not names else "Terminal or port mode",
                         "power_W": _r(v["mag"]), "phase_deg": _r(v["phase"])})
    out = {"design": d.name, "edited": cur is not None, "sources": rows}
    if any(r["type"] == "Incident Wave" for r in rows):
        out["field_type"] = SRC.field_type(d)
    out["note"] = ("Edit Sources: field plots, animations, evaluate_fields, far fields (gain, patterns, efficiency) "
                   "and reports show the superposition of the port solutions with these powers and phases, without "
                   "a new solve. Port fields are for 1 W incident, scaled by sqrt(P). One set for all frequencies."
                   if cur is not None else
                   "Edit Sources was never set: every plot and far field shows the first port alone with 1 W.")
    from ..model.signals import active
    if active(d):
        out["signals"] = ("The signals of the ports are used for field plots and far fields instead of these powers "
                          "(set_signals use_for_field_plots=false switches back)")
    return out


def _sources_from_circuit(ctx, args) -> dict:
    """set_sources from_circuit: the waves a feed network sends into the ports of the EM block of the array."""
    from ..model import sources as SRC
    from ..solver import feed_sources as FS
    from . import tools as T
    fc = args["from_circuit"]
    if not isinstance(fc, dict) or not fc.get("circuit"):
        raise ToolError('from_circuit is {"circuit": "Feed", "block": "EM1", "frequency": "10GHz", '
                        '"drive": {"Port1": {"power_W": 1, "phase_deg": 0}}}')
    bad = [k for k in fc if k not in ("circuit", "block", "frequency", "drive")]
    if bad or any(args.get(k) for k in ("sources", "others_off", "reset")):
        raise ToolError(f"from_circuit takes circuit, block, frequency and drive (unknown: {bad}), without "
                        "sources, others_off or reset")
    if not ctx.proj.path:
        raise ToolError("The project is not saved yet")
    try:
        cir = ctx.proj.design(fc["circuit"])
    except KeyError:
        raise ToolError(f"No design '{fc['circuit']}'; circuits with an EM block of this design: "
                        f"{FS.circuits_with(ctx.proj, ctx.des.name)}") from None
    f = fc.get("frequency")
    if f is not None:
        try:
            f = float(f) if isinstance(f, (int, float)) else cir.evaluator(ctx.proj).freq(str(f))
        except Exception as e:  # noqa: BLE001
            raise ToolError(f"frequency: {e}") from None
    drive = None
    if fc.get("drive") is not None:
        if not isinstance(fc["drive"], dict) or not fc["drive"]:
            raise ToolError('drive is {"Port1": {"power_W": 1, "phase_deg": 0}, ...} (circuit port names)')
        drive = {}
        for k, v in fc["drive"].items():
            mag, ph = _source_value(k, v)
            drive[k] = (1.0 if mag is None else mag, ph or 0.0)
    try:
        res = FS.feed_waves(ctx.proj, cir, fc.get("block") or "", f, drive,
                            "" if getattr(ctx.des, "kind", "3d") == "circuit" else ctx.des.name)
    except FS.FeedError as e:
        raise ToolError(str(e)) from None
    if getattr(ctx.des, "kind", "3d") != "circuit" and ctx.des.name != res.design:
        raise ToolError(f"The block {res.block} of '{cir.name}' is the 3D design '{res.design}', not '{ctx.des.name}'")
    des = ctx.proj.design(res.design)
    new, ftype = res.sources(), SRC.field_type(des)
    label = f"Edit Sources from the feed network '{cir.name}' at {res.frequency / 1e9:.6g} GHz"
    if ctx.gui is not None and T._BATCH is None:
        ctx.gui.call("set_sources", design=des.name, sources=new, field_type=ftype, label=label)
    else:
        SRC.set_(des, new, ftype)
        T.commit(ctx, label)
    SRC.set_(des, new, ftype)
    rep = res.report()
    tctx = SimpleNamespace(proj=ctx.proj, des=des)
    out = _sources_table(tctx, _source_names(tctx))
    out["feed"] = {k: (_r(v) if isinstance(v, float) else v) for k, v in rep.items() if k != "elements"}
    out["feed"]["elements"] = [{k: (_r(v) if isinstance(v, float) else v) for k, v in r.items()}
                               for r in rep["elements"]]
    out["feed"]["note"] = ("Waves of the circuit into the block's ports (network mismatch, active reflection and the "
                           "elements' coupling included). One set for all frequencies: field plots at other "
                           "frequencies use the same powers and phases. Left out: what the feed lines radiate "
                           "themselves; check once with the whole array at a coarser convergence.")
    if res.warnings:
        out["feed"]["warnings"] = res.warnings
    return out


def t_set_sources(args):
    """Edit Sources of a 3D design: read them (no sources, no reset), change some, switch the others off or
    reset to one port."""
    from ..model import sources as SRC
    from . import tools as T
    ctx = load(args)
    if args.get("from_circuit") is not None:
        return _sources_from_circuit(ctx, args)
    d = ctx.des
    if getattr(d, "kind", "3d") == "circuit":
        raise ToolError("Edit Sources belongs to a 3D design; give the 3D design (design=...), or from_circuit "
                        "with this circuit")
    names = _source_names(ctx)
    base = SRC.defaults(d, names)
    if not base:
        raise ToolError("The design has no port and no incident wave: assign one first")
    srcs, ftype = args.get("sources"), args.get("field_type")
    if ftype is not None and ftype not in SRC.FIELD_TYPES:
        raise ToolError(f"field_type is one of {list(SRC.FIELD_TYPES)}")
    if args.get("reset"):
        if srcs or ftype:
            raise ToolError("reset clears the sources; leave out sources and field_type")
        new, label = None, "Edit Sources reset (first port alone)"
    elif srcs is None and ftype is None and not args.get("others_off"):
        return _sources_table(ctx, names)
    else:
        if srcs is not None and not isinstance(srcs, dict):
            raise ToolError('sources is an object {"Port1": {"power_W": 1, "phase_deg": 0}, ...}')
        new = {k: dict(v) for k, v in (SRC.get(d, names) or base).items()}
        listed = set()
        for key, v in (srcs or {}).items():
            name = _source_key(ctx, key, list(new))
            mag, ph = _source_value(key, v)
            if mag is not None:
                new[name]["mag"] = mag
            if ph is not None:
                new[name]["phase"] = ph
            listed.add(name)
        if args.get("others_off"):
            waves = {e.name for e in d.excitations if e.kind == "Incident Plane Wave"}
            for k in new:
                if k not in listed and k not in waves:
                    new[k]["mag"] = 0.0
        if not any(v["mag"] > 0 for v in new.values()):
            raise ToolError("Every source would have 0 W: nothing is excited")
        label = "Edit Sources"
    ftype = ftype or SRC.field_type(d)
    if ctx.gui is not None and T._BATCH is None:
        ctx.gui.call("set_sources", design=d.name, sources=new, field_type=ftype, label=label)
    else:
        SRC.set_(d, new, ftype)
        T.commit(ctx, label)
    SRC.set_(d, new, ftype)              # (window: the window stored them) the table shows what is stored now
    return _sources_table(ctx, names)


# ------------------------------------------------------------------------------------------------
# signals and radiated emission
# ------------------------------------------------------------------------------------------------
def _signal_design(ctx):
    from ..model import schema
    if not schema.has_signals(ctx.des) or not ctx.des.ports():
        raise ToolError("Signals and emission belong to a Modal or Planar MoM design with ports")
    return ctx.des


def _signals_table(d, ev) -> dict:
    from ..model import schema
    from ..model import signals as SG
    s = SG.get(d) or {"active": False, "Frequency": "", "ports": {}, "data": {}}
    rows = {}
    for e in d.ports():
        p = s["ports"].get(e.name) or schema.defaults(schema.SIGNAL)
        rows[e.name] = {"Drive": "Open"} if p["Drive"] == "Open" else \
            {x.name: p[x.name] for x in schema.SIGNAL if p.get(x.name) not in (None, "")
             and (p["Drive"] in SG.DRIVEN or x.name in ("Drive", "R", "L", "C")) and schema.is_visible(x, p)}
    out = {"ports": rows, "frequency": s["Frequency"], "used_for_field_plots": s["active"]}
    if s["data"]:
        out["waveform_columns"] = [f"{f}{SG.SEP}{c}" for f, x in s["data"].items() for c in x["columns"]]
    wrong = SG.check(d, ev)
    if wrong:
        out["problem"] = wrong
    else:
        out["period_s"] = _r(SG.period(s, ev))
    return out


def t_set_signals(args):
    """Edit Sources > Signals: what the ports are connected to in operation."""
    from ..model import schema
    from ..model import signals as SG
    from . import tools as T
    ctx = load(args)
    d = _signal_design(ctx)
    ev = d.evaluator(ctx.proj)
    ports, files = args.get("ports"), args.get("files") or []
    if args.get("reset"):
        SG.set_(d, None)
        T.commit(ctx, "Signals removed")
        return _signals_table(d, ev)
    if ports is None and not files and args.get("frequency") is None and args.get("use_for_field_plots") is None:
        return _signals_table(d, ev)
    if ports is not None and not isinstance(ports, dict):
        raise ToolError('ports is an object {"Port1": {"Drive": "Voltage", "High": "48V", ...}, ...}')
    s = SG.get(d) or {"active": False, "Frequency": "100kHz", "ports": {}, "data": {}}
    loaded = []
    for f in files:
        p = Path(f).expanduser()
        if not p.is_absolute() and ctx.proj.path:
            p = Path(ctx.proj.path).parent / p
        try:
            s["data"][p.name] = SG.read_csv(p)
        except (OSError, SG.SignalError) as e:
            raise ToolError(f"{p}: {e}") from None
        loaded += [f"{p.name}{SG.SEP}{c}" for c in s["data"][p.name]["columns"]]
    have = [f"{f}{SG.SEP}{c}" for f, x in s["data"].items() for c in x["columns"]]
    names = [e.name for e in d.ports()]
    for key, v in (ports or {}).items():
        name = key if key in names else names[int(key) - 1] if str(key).isdigit() and 0 < int(key) <= len(names) else None
        if name is None:
            raise ToolError(f"No port '{key}'. Ports: {names}")
        p = T._props_in("Signal", schema.SIGNAL, v, s["ports"].get(name))
        if p["Drive"] in SG.DRIVEN and p["Waveform"] == "Data" and p["Column"] not in have:
            raise ToolError(f"{name}: Column is one of {have} (files loads waveforms)")
        s["ports"][name] = p
    if args.get("frequency") is not None:
        s["Frequency"] = str(args["frequency"])
    if args.get("use_for_field_plots") is not None:
        s["active"] = bool(args["use_for_field_plots"])
    SG.set_(d, s)
    T.commit(ctx, "Signals")
    out = _signals_table(d, ev)
    unused = [c for c in loaded if c not in out.get("waveform_columns", [])]
    if unused:
        out["not_stored"] = {"columns": unused, "note": "Only columns used by a port are stored: give files and ports in one call"}
    return out


def t_set_emission_setup(args):
    from ..model import emission_sweep as ES
    from ..model import schema
    from ..model.design import EmissionSetup
    from . import tools as T
    ctx = load(args)
    d = _signal_design(ctx)
    name = args.get("name") or (d.emissions[0].name if d.emissions else "Emission1")
    es = next((x for x in d.emissions if x.name == name), None)
    props = T._props_in("Emission Setup", schema.EMISSION, args.get("props"), es.props if es else None)
    ev = d.evaluator(ctx.proj)
    from ..solver.emission import EmissionError, limit_points
    try:
        if props["Limit"] == "Custom":
            limit_points(props)
        for p in schema.EMISSION:
            text = str(props[p.name]).strip()
            if p.type in ("length", "angle") and (text or p.default) and schema.is_visible(p, props) and ev.check(text):
                raise ToolError(f"{p.name}: {ev.check(text)}")
    except EmissionError as e:
        raise ToolError(str(e)) from None
    if es is None:
        es = EmissionSetup(name)
        d.emissions.append(es)
    es.props = props
    out = {"name": name, "props": props}
    if d.setups and args.get("add_sweep", True) and not ES.has_sweep(d, ev):
        sw = ES.add_sweep(d)
        out["added_sweep"] = {"setup": d.setups[0].name, "name": sw.name, "props": sw.props}
    elif not d.setups:
        out["note"] = "The design has no analysis setup yet (set_setup); then call this again for the sweep with far fields"
    T.commit(ctx, f"emission setup {name}")
    return out


def emission_result(ctx, st, ev, name, label, count: int) -> dict:
    """get_results kind=emission: the peaks closest to the limit."""
    from ..solver import emission as EM
    d = _signal_design(ctx)
    es = next((x for x in d.emissions if name in (None, "", x.name)), None)
    if es is None:
        raise ToolError(f"No emission setup '{name}'" if name else "No emission setup (set_emission_setup)")
    if not label:
        label = next((lb for lb in st.solutions() if lb != "LastAdaptive" and st.npz(f"huygens_{lb}.npz") is not None), None)
        if label is None:
            raise ToolError("No analyzed sweep with far fields: set_emission_setup adds one, then run_simulation")
    label = label.split(":")[-1].strip()
    from ..model.signals import SignalError
    try:
        r = EM.emission(st, d, ev, label, es.props, progress=lambda x: progress(int(100 * x), 100))
    except (EM.EmissionError, SignalError) as e:
        raise ToolError(str(e)) from None
    def level(w, more=""):
        return {"level_dBuV_per_m": _r(w["Emission" + more], 4),
                **({"limit_dBuV_per_m": _r(w["Limit"], 4), "margin_dB": _r(w["Margin" + more], 4)} if np.isfinite(w["Limit"]) else {})}
    count = max(1, min(50, count))

    def parts(w):
        if not r["groups"]:
            return {}
        s = r["shares"](int(np.argmin(abs(r["freq"] - w["freq"]))))
        return {"sources_percent": {n: _r(x, 3) for n, x in s.items()}}
    rows = [{"freq_MHz": _r(w["freq"] / 1e6), "polarization": w["polarization"], **level(w),
             "antenna_height_m": _r(w["AntennaHeight"]), "azimuth_deg": _r(w["Azimuth"]), **parts(w)} for w in EM.worst(r, count)]
    every = [{"freq_MHz": _r(w["freq"] / 1e6), **level(w, "AllAngles"), "elevation_deg": _r(w["ElevationAllAngles"]),
              "azimuth_deg": _r(w["AzimuthAllAngles"])} for w in EM.worst(r, count, every=True)]
    return {"emission_setup": es.name, "solution": label, "limit": es.props["Limit"], "distance": es.props["Distance"],
            "harmonics": len(r["freq"]), "peaks": rows, "peaks_all_angles": every, **({"notes": r["notes"]} if r["notes"] else {}),
            "meaning": "Peak level with the bandwidth of the test receiver, highest over antenna height and azimuth; harmonics "
                       "in one bandwidth are added in phase (upper bound). peaks_all_angles: the same for every direction of the whole "
                       "sphere, any polarization and the floor reflection at its best; shows what the test site misses. sources_percent: what each source "
                       "(ports with the same Group in set_signals, else each driven port) adds to the peak, together 100; a negative one weakens it. An estimate for the board alone, no proof of "
                       "compliance: cables, enclosure and other circuits are not in the model."}


# ------------------------------------------------------------------------------------------------
# animations
# ------------------------------------------------------------------------------------------------
ANIMATE_ACTIONS = ("start", "status", "play", "pause", "export", "close")
ANIMATE_VARIABLES = ("phase", "frequency", "excitation")
ANIMATE_WAIT_S = 100.0           # default wait for the frames and the GIF, then the window goes on alone
_NO_WINDOW = ("Animations run in the 3D view of a Hertzon window: open the project with the live link on "
              "(Tools > AI Assistants)")


def _gif_path(ctx, path: str) -> str:
    """Absolute path of the GIF; a relative one is next to the project file."""
    p = Path(path).expanduser()
    if not p.is_absolute():
        if not ctx.proj.path:
            raise ToolError("The project is not saved yet: give gif as an absolute path")
        p = Path(ctx.proj.path).parent / p
    if p.suffix.lower() != ".gif":
        p = p.with_name(p.name + ".gif")
    p.parent.mkdir(parents=True, exist_ok=True)
    return str(p.resolve())


def _number(args, key: str, lo: float, hi: float, whole: bool = False):
    v = args.get(key)
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ToolError(f"{key} is a number") from None
    if not lo <= x <= hi or (whole and x != int(x)):
        raise ToolError(f"{key} is a {'whole ' if whole else ''}number from {lo:g} to {hi:g}")
    return int(x) if whole else x


def _animate_job(ctx, args) -> dict:
    d = ctx.des
    plots = [p for p in d.field_plots if p.quantity != "Mesh"]
    name = args.get("name") or (plots[-1].name if plots else None)
    if name is None:
        raise ToolError("The design has no field plot (set_field_plot creates one)")
    if not any(p.name == name for p in plots):
        raise ToolError(f"No field plot {name!r}; field plots: {[p.name for p in plots]} (set_field_plot creates one)")
    var = args.get("variable")
    if var is not None and var not in ANIMATE_VARIABLES:
        raise ToolError(f"variable is one of {list(ANIMATE_VARIABLES)}")
    if var is None and any(args.get(k) is not None for k in ("start", "stop", "steps", "phase_deg")):
        raise ToolError("Give variable (phase or frequency) with start, stop, steps or phase_deg")
    if var != "phase" and args.get("steps") is not None:
        raise ToolError("steps is for variable=phase; the others show every stored frequency or excitation")
    if var != "frequency" and args.get("phase_deg") is not None:
        raise ToolError("phase_deg is for variable=frequency (the phase of every frame)")
    job = {"design": d.name, "name": name, "variable": var.capitalize() if var else None,
           "only": bool(args.get("only"))}
    if var == "excitation":
        if args.get("start") is not None or args.get("stop") is not None:
            raise ToolError("variable=excitation shows all excitations; leave out start and stop")
    elif var == "frequency":
        ev = d.evaluator(ctx.proj)
        for k in ("start", "stop"):
            v = args.get(k)
            try:
                job[k] = None if v is None else float(v) if isinstance(v, (int, float)) else float(ev.freq(str(v)))
            except Exception as e:  # noqa: BLE001
                raise ToolError(f"{k}: {e}") from None
        job["phase"] = _number(args, "phase_deg", -360, 360)
    else:
        for k in ("start", "stop"):
            v = args.get(k)
            job[k] = _number({k: v.strip().removesuffix("deg") if isinstance(v, str) else v}, k, -3600, 3600)
        job["steps"] = _number(args, "steps", 2, 721, whole=True)
    return job


def _follow_animation(gui, wait_s) -> dict:
    """The state of the window's animation; waits while it computes frames or saves the GIF."""
    end = time.monotonic() + max_wait(ANIMATE_WAIT_S if wait_s is None else wait_s)
    while True:
        try:
            r = gui.call("animation_status", timeout=60)
        except live.LinkError as e:
            raise ToolError(str(e)) from None
        if r["state"] == "failed":
            raise ToolError(f"Animation: {r['error']}")
        if r["state"] not in ("computing", "saving gif"):
            return r
        done, _, total = r.get("computed", "").partition("/")
        if total:
            progress(int(done), int(total))
        if time.monotonic() >= end or not pause(0.3):
            r["note"] = "The window goes on; ask again with action=status."
            return r


def t_animate_field_plot(args):
    action = args.get("action") or "start"
    if action not in ANIMATE_ACTIONS:
        raise ToolError(f"action is one of {list(ANIMATE_ACTIONS)}")
    if action == "status":
        # without reading the project: the window answers this also while it computes
        path = args.get("project")
        gui, _ = _gui_for(_abspath(path) if path else None)
        if gui is None:
            raise ToolError(_NO_WINDOW)
        return _follow_animation(gui, args.get("wait_seconds"))
    ctx = load(args)
    if ctx.gui is None:
        raise ToolError(_NO_WINDOW)
    fps = _number(args, "fps", 1, 60, whole=True)
    if action == "start":
        cmd, job = "animate", _animate_job(ctx, args)
    else:
        cmd, job = "animation_control", {"action": action, "frame": _number(args, "frame", 1, 1e6, whole=True)}
        if action == "export" and not args.get("gif"):
            raise ToolError("action=export needs gif, the file to write")
    job["fps"] = fps
    if args.get("gif"):
        if action not in ("start", "export"):
            raise ToolError("gif is for action=start or export")
        job["gif"] = _gif_path(ctx, args["gif"])
    try:
        ctx.gui.call(cmd, timeout=60, **job)
    except live.LinkError as e:
        raise ToolError(str(e)) from None
    return _follow_animation(ctx.gui, args.get("wait_seconds"))


TOOLS = [
    Tool("evaluate_fields", "Fields Calculator on the saved fields of a solution: value expressions such as "
         "flux(Obj, re(S)) (Poynting flux, W, through a sheet, face(Obj, k), a cut plane cut_xy(2mm) or the closed "
         "boundary of a solid, normal out; flip() reverses), int_vol(Obj, ...) (volume integrals, e.g. "
         "0.5*omega*eps0*eps_r*tand*|E|^2 or 0.5*omega*mu0*mu_r*tandm*|H|^2 for the losses), int_surf, "
         "int_line, max(Obj, |E|), at(point(x, y, z), E), or names of the design's equations. At one frequency "
         "(freq_index / frequency) or all frequencies with fields; port = the excitation (as in the field plots).",
         _schema({"setup": {"type": "string"}, "solution": {"type": "string", "description": "default LastAdaptive"},
                  "expressions": {"type": "array", "items": {"type": "string"}}, "expr": {"type": "string"},
                  "port": {"type": "integer"}, "freq_index": {"type": "integer"},
                  "frequency": {"type": ["string", "number"]}, "all_frequencies": {"type": "boolean"},
                  "phase_deg": {"type": "number"}}), t_evaluate_fields, True),
    Tool("get_power_budget", "Power budget of each port excitation (1 W incident) on the saved fields: accepted, "
         "reflected, transmitted to other ports, radiated (far field surface), lost (solver total) and the balance; "
         "volume losses per object and per material split into dielectric/conduction (eps'', sigma) and magnetic "
         "(mu''), the rest on surfaces and lumped elements.",
         _schema({"setup": {"type": "string"}, "solution": {"type": "string", "description": "default LastAdaptive"},
                  "port": {"type": "integer"}, "freq_index": {"type": "integer"},
                  "frequency": {"type": ["string", "number"]}, "all_frequencies": {"type": "boolean"}}),
         t_get_power_budget, True),
    Tool("set_sources", "Edit Sources of a 3D design: power (W) and phase (deg) of every port (or terminal / port mode "
         "of the newest solution; incident waves: amplitude V/m) for post processing. Field plots, animations, "
         "evaluate_fields, far fields (gain, patterns, efficiency, get_results farfield) and reports then show the "
         "superposition of the port solutions, without a new solve: an array with one port per element is steered "
         "or tapered here. Without sources/reset the current table is returned. sources: {\"Port1\": "
         "{\"power_W\": 1, \"phase_deg\": 0}, \"2\": {...}} by name or port number; unlisted sources keep their "
         "values, others_off=true sets them to 0 W. reset=true goes back to the first port alone. One set for all "
         "frequencies. from_circuit {circuit, block, frequency, drive}: the waves a feed network (a circuit with "
         "this 3D design as EM block behind it) sends into the elements, coupling and mismatch included; the "
         "result lists power, phase and active reflection per element and the network loss. Large arrays: solve "
         "the elements with one port each, design the feed as a circuit, then combine them here.",
         _schema({"sources": {"type": "object", "description": "name or port number -> {power_W | "
                              "amplitude_V_per_m, phase_deg}"},
                  "others_off": {"type": "boolean"}, "reset": {"type": "boolean"},
                  "from_circuit": {"type": "object", "description": "circuit (name), block (EM block, default the "
                                   "only one), frequency (default the adaptive frequency of the 3D design), drive "
                                   "(circuit port -> {power_W, phase_deg}, default the first port with 1 W)"},
                  "field_type": {"type": "string", "enum": ["Total", "Scattered", "Incident"],
                                 "description": "incident waves: which field is shown"}}), t_set_sources),
    Tool("set_signals", "Edit Sources > Signals (experimental): what the ports of a power board are connected to in operation, for "
         "the emission and, with use_for_field_plots, for field plots and far fields; no new solve. A switch is a port: in "
         "a half bridge one with the voltage of its waveform, the other with its current. ports {\"Low_side\": {\"Drive\": "
         "\"Voltage\", \"Low\": \"0V\", \"High\": \"48V\", \"DutyCycle\": \"40\", \"RiseTime\": \"5ns\", \"FallTime\": \"8ns\"}, "
         "\"C_link\": {\"Drive\": \"Passive\", \"R\": \"5mOhm\", \"L\": \"0.8nH\", \"C\": \"1uF\"}}; get_schema section=signal lists the "
         "properties. files: waveforms as CSV (time first) from a circuit simulator or oscilloscope, used with Waveform "
         "\"Data\" and Column \"file.csv : V(sw)\". Without arguments the current table is returned.",
         _schema({"ports": {"type": "object", "description": "port name or number -> properties to change"},
                  "frequency": {"type": "string", "description": "switching frequency, e.g. 100kHz"},
                  "files": {"type": "array", "items": {"type": "string"}, "description": "CSV files to load"},
                  "use_for_field_plots": {"type": "boolean"}, "reset": {"type": "boolean"}}), t_set_signals),
    Tool("set_emission_setup", "Create or change an emission setup (experimental): the test site of the radiated emission "
         "(distance, metal floor, antenna heights, orientation) and the limit line; get_schema section=emission_setup lists the "
         "properties. Adds a sweep with far fields from 30 MHz to 1 GHz when the design has none (add_sweep=false: not). "
         "After run_simulation: get_results kind=emission, or set_report kind=Emission.",
         _schema({"name": {"type": "string"}, "props": {"type": "object"}, "add_sweep": {"type": "boolean"}}),
         t_set_emission_setup),
    Tool("animate_field_plot", "Animate a field plot in the 3D view of the Hertzon window, as Animate there: over the "
         "phase (the wave travels), the stored frequencies of its solution, or the excitations (ports one after the "
         "other). The other field plots on screen run along; only=true hides them first (plots on the same plane cover "
         "each other). With gif the animation is also saved as a looping GIF, exactly as the view shows it (size, colours, measured speed). set_field_plot creates the plot; Mag_E, "
         "Vector_E, Mag_Jsurf ... change with the phase, ComplexMag_* (amplitude) do not; a radiation pattern runs over "
         "the frequencies of a sweep with saved far fields. action: start (default), status, pause (with frame: at "
         "this frame, then show_result what=view gives its picture), play, export (the animation on screen as GIF, "
         "also one the user started), close.",
         _schema({"action": {"type": "string", "enum": list(ANIMATE_ACTIONS)},
                  "name": {"type": "string", "description": "field plot (default the newest)"},
                  "only": {"type": "boolean", "description": "hide the other field plots of the view (default false)"},
                  "variable": {"type": "string", "enum": list(ANIMATE_VARIABLES),
                               "description": "default phase where the plot depends on it"},
                  "start": {"type": ["string", "number"], "description": "phase in deg (default 0) or frequency: "
                            "'2GHz', a number is Hz (default the lowest stored)"},
                  "stop": {"type": ["string", "number"], "description": "phase in deg (default 360) or frequency "
                                                                        "(default the highest stored)"},
                  "steps": {"type": "integer", "description": "phase: number of steps (default 35)"},
                  "phase_deg": {"type": "number", "description": "frequency: phase of the frames (default the "
                                                                 "plot's)"},
                  "fps": {"type": "integer", "description": "playback speed, 1 to 60 frames/s (default: as set in "
                                                            "the player, at first 8)"},
                  "frame": {"type": "integer", "description": "pause: the frame to show, from 1"},
                  "gif": {"type": "string", "description": "file to write; a relative path is next to the project "
                                                           "file, an existing file is replaced"},
                  "wait_seconds": {"type": "number", "description": "how long to wait for the frames and the GIF "
                                                                    "(default 100); the window goes on after it"}}),
         t_animate_field_plot),
]
