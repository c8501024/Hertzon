"""MCP tools for the radiated emission of a power board (experimental): the signals of its ports, also from the file of an
oscilloscope, the EMC test after a standard with its reports, and its result with what to do next."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .protocol import Tool, ToolError, progress
from .tools import S, _out_dir, _r, _schema, load


def _signal_design(ctx):
    from ..model import schema
    if not schema.has_signals(ctx.des) or not ctx.des.ports():
        raise ToolError("Signals and emission belong to a Modal or Planar MoM design with ports")
    return ctx.des


# ------------------------------------------------------------------------------------------------
# signals
# ------------------------------------------------------------------------------------------------
def _signals_table(d, ev) -> dict:
    from ..model import schema
    from ..model import signals as SG
    s = SG.get(d) or {"active": False, "Frequency": "", "ports": {}, "data": {}}
    rows = {}
    for e in d.ports():
        p = s["ports"].get(e.name) or schema.defaults(schema.SIGNAL)
        needed = p["Drive"] in SG.DRIVEN and p["Waveform"] != "Data" and ("High", "RiseTime", "FallTime", "RingAmplitude") or ()
        calm = p.get("RingAmplitude") in (None, "", "0") and ("RingFrequency", "RingDecay") or ()
        rows[e.name] = {"Drive": "Open"} if p["Drive"] == "Open" else \
            {x.name: p.get(x.name) or "" for x in schema.SIGNAL if (p.get(x.name) or x.name in needed) and x.name not in calm
             and (p["Drive"] in SG.DRIVEN or x.name in ("Drive", "R", "L", "C")) and schema.is_visible(x, p)
             and (x.name, p.get(x.name)) != ("Spectrum", "Envelope")}
    out = {"ports": rows, "frequency": s["Frequency"], "used_for_field_plots": s["active"]}
    if s["data"]:
        out["waveform_columns"] = [f"{f}{SG.SEP}{c}" for f, x in s["data"].items() for c in x["columns"]]
    wrong = SG.check(d, ev)
    if wrong:
        out["problem"] = wrong
    else:
        out["period_s"] = _r(SG.period(s, ev))
        T = SG.period(s, ev)
        notes = SG.hints(s, list(rows), ev, T) + SG.known(s, ev, T, 1e9)
        if notes:
            out["notes"] = notes
    return out


def _waveforms(file, folder) -> tuple[str, dict]:
    """(name, content) of a waveform file; a relative path starts in the folder of the project."""
    from ..model import signals as SG
    p = Path(str(file)).expanduser()
    if not p.is_absolute() and folder:
        p = Path(folder) / p
    try:
        return p.name, SG.read_csv(p)
    except (OSError, SG.SignalError) as e:
        raise ToolError(f"{p}: {e}") from None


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
    loaded, notes = [], []
    for f in files:
        name, x = _waveforms(f, ctx.proj.path and Path(ctx.proj.path).parent)
        s["data"][name] = x
        notes += [f"{name}: {t}" for t in x["notes"]]
        loaded += [f"{name}{SG.SEP}{c}" for c in x["columns"]]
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
    if notes:
        out["notes"] = notes + out.get("notes", [])
    unused = [c for c in loaded if c not in out.get("waveform_columns", [])]
    if unused:
        out["not_stored"] = {"columns": unused, "note": "Only columns used by a port are stored: give files and ports in one call"}
    return out


def t_read_waveform(args):
    """A waveform file in numbers, and as the properties that set_signals takes."""
    from ..model import signals as SG
    from ..model.expr import Evaluator
    try:
        folder = Path(load(args).proj.path).parent
    except (ToolError, TypeError):                      # no project yet: the file alone
        folder = None
    name, x = _waveforms(args["file"], folder)
    t = SG._apart(np.asarray(x["t"], float))
    try:
        width = SG.bandwidth("waveform", {"Bandwidth": str(args.get("bandwidth") or "")}, Evaluator())
    except SG.SignalError as e:
        raise ToolError(str(e)) from None
    out = {"file": name, "points": len(t), "duration_us": _r(1e6 * (t[-1] - t[0])), "columns": {}}
    found = measured = False
    for c, v in x["columns"].items():
        unit = args.get("unit") or SG.unit_of(c)
        d = SG.describe(t, v, width)
        row = out["columns"][c] = {"unit": unit, "looks_like": SG.describe_text(d, unit)}
        if "period" not in d:
            continue
        found = True
        noise, edges = d["content_limit"] == "noise", SG.hidden(t, v, width)
        row.update(frequency_kHz=_r(1e-3 * d["frequency"], 6), good_up_to_MHz=_r(1e-6 * (edges["end"] if edges else d["content"]), 3), above_that=(
            "the upper bound of the spectrum of its edges" + (f". {SG.BEYOND}" if edges["beyond"] else "") if edges else
            "only noise of the oscilloscope" if noise else "nothing: the points are too far apart, faster edges do not show"))
        row["waveform"] = {"Drive": "Current" if unit == "A" else "Voltage", "Waveform": "Data", "Column": f"{name}{SG.SEP}{c}",
                           **({"Bandwidth": str(args["bandwidth"])} if width else {})}
        if "duty" in d:
            row["trapezoid"] = {"Drive": row["waveform"]["Drive"], **SG.trapezoid(d, unit)}
        measured = measured or noise and not width
    if x["notes"]:
        out["notes"] = x["notes"]
    out["next"] = (
        ("Ask for the bandwidth of the oscilloscope with its probe and give it as bandwidth: at it they show 3 dB too little and above it next to "
         "nothing. " if measured else "") +
        "set_signals(frequency=..., files=[file], ports={port: waveform}) uses the measured waveform: right for comparing with a limit line. "
        "trapezoid has the same levels, edges, corners and ringing in numbers: ports={port: trapezoid} is for trying what slower edges or less "
        "ringing would change. Ask the user which port each column belongs to, unless their names say so" if found else
        "No column switches between two levels. Does the file show at least one whole period, and the right channel?")
    return out


# ------------------------------------------------------------------------------------------------
# emission setups
# ------------------------------------------------------------------------------------------------
def _emission_props(ctx, new, old) -> dict:
    """The checked properties of an emission setup: old with the changes new. The limit line may be written in other words."""
    from ..model import schema
    from ..solver.emission import EmissionError, Site, limit_points
    from . import tools as T
    new = dict(new or {})
    ev = ctx.des.evaluator(ctx.proj)
    try:
        if "Limit" in new:
            new["Limit"] = schema.find_limit(new["Limit"])
        props = T._props_in("Emission Setup", schema.EMISSION, new, old)
        if props["Limit"] == "Custom":
            limit_points(props)
        for p in schema.EMISSION:
            text = str(props[p.name]).strip()
            if p.type in ("length", "angle") and (text or p.default) and schema.is_visible(p, props) and ev.check(text):
                raise ToolError(f"{p.name}: {ev.check(text)}")
        Site(props, ev)
    except (EmissionError, ValueError) as e:
        raise ToolError(str(e)) from None
    return props


def _add_analysis(ctx) -> dict:
    """Adds what an emission report needs of the analysis, where the design does not have it (emission_sweep.prepare)."""
    from ..model import emission_sweep as ES
    d = ctx.des
    why = ES.missing(d, d.evaluator(ctx.proj))
    if not why:
        return {}
    had = {s.name for s in d.setups}
    st, sw = ES.prepare(ctx.proj, d)
    return {"added_sweep": {"setup": st.name, "name": sw.name, "props": sw.props, "why": why},
            **({"added_setup": {"name": st.name, "props": st.props}} if st.name not in had else {})}


def t_set_emission_setup(args):
    from ..model import schema
    from ..model.design import EmissionSetup
    from . import tools as T
    ctx = load(args)
    d = _signal_design(ctx)
    name = args.get("name") or (d.emissions[0].name if d.emissions else "Emission1")
    es = next((x for x in d.emissions if x.name == name), None)
    props = _emission_props(ctx, args.get("props"), es.props if es else None)
    if es is None:
        es = EmissionSetup(name)
        d.emissions.append(es)
    es.props = props
    out = {"name": name, "limit": schema.limit_name(props["Limit"]), "props": props, **(_add_analysis(ctx) if args.get("add_sweep", True) else {})}
    T.commit(ctx, f"emission setup {name}")
    return out


def _outdated(ctx, st) -> str:
    """The setup of this solution when the board or the setup changed since it was analyzed, else ''."""
    from ..solver.keys import outdated
    from ..solver.results import run_status
    return next((s.name for s in ctx.des.setups if _out_dir(ctx, s.name) == st.folder and
                 outdated(run_status(st.folder), ctx.proj, ctx.des, s)), "")


def emission_result(ctx, st, ev, name, label, count: int) -> dict:
    """get_results kind=emission: the peaks closest to the limit."""
    from ..model import emc, schema
    from ..model.signals import SignalError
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
    try:
        r = EM.emission(st, d, ev, label, es.props, progress=lambda x: progress(int(100 * x), 100))
    except (EM.EmissionError, SignalError) as e:
        raise ToolError(str(e)) from None

    tenths = lambda x: round(float(x), 1) + 0.0  # noqa: E731  (+ 0.0: no -0.0)

    def level(w, more=""):
        ring = {"margin_with_ringing_dB": tenths(w["Margin" + more] - w["Ringing" + more])} if r["ringing"] else {}
        return {"level_dBuV_per_m": tenths(w["Emission" + more]),
                **({"limit_dBuV_per_m": tenths(w["Limit"]), "margin_dB": tenths(w["Margin" + more]), **ring} if np.isfinite(w["Limit"]) else {})}
    count = max(1, min(50, count))

    def parts(w):
        if not r["groups"]:
            return {}
        s = r["shares"](int(np.argmin(abs(r["freq"] - w["freq"]))))
        return {"sources_percent": {n: tenths(x) for n, x in s.items()}}
    rows = [{"freq_MHz": _r(w["freq"] / 1e6), "polarization": w["polarization"], **level(w),
             "antenna_height_m": _r(w["AntennaHeight"]), "azimuth_deg": _r(w["Azimuth"]), **parts(w)} for w in EM.worst(r, count)]
    every = [{"freq_MHz": _r(w["freq"] / 1e6), **level(w, "AllAngles"), "elevation_deg": _r(w["ElevationAllAngles"]),
              "azimuth_deg": _r(w["AzimuthAllAngles"])} for w in EM.worst(r, count, every=True)]
    old, said = _outdated(ctx, st), emc.verdict(r)
    if old:
        said = f"OUTDATED, the board before its last change was: {said[0].lower()}{said[1:]}. run_simulation(setup=\"{old}\") analyzes it as it is now"
    return {"emission_setup": es.name, "solution": label, "limit": schema.limit_name(es.props["Limit"]), "distance": es.props["Distance"],
            "verdict": said, "harmonics": r["harmonics"], "peaks": rows, "peaks_all_angles": every,
            **({"notes": r["notes"]} if r["notes"] else {}),
            "meaning": "Peak level with the bandwidth of the test receiver, highest over antenna height and azimuth; harmonics "
                       "in one bandwidth are added in phase (upper bound), and dips between them that come from the duty cycle are left out. peaks_all_angles: the same for every direction of the whole "
                       "sphere, any polarization and the floor reflection at its best; shows what the test site misses. sources_percent: what each source "
                       "(ports with the same Group in set_signals, else each driven port) adds to the peak, together 100; a negative one weakens it. "
                       + ("margin_with_ringing_dB: no ringing is entered, and this is what would be left with the RingingAllowance of the emission "
                          "setup on top of edges with sharp corners. With RingAmplitude in set_signals (0: none) the real one is computed instead. "
                          if r["ringing"] else "") + ALONE}


# ------------------------------------------------------------------------------------------------
# the EMC test in one call
# ------------------------------------------------------------------------------------------------
ALONE = ("An estimate for the board alone, no proof of compliance: cables, the enclosure and other circuits are not in the model, and below "
         "about 200 MHz the cables of a device often radiate more than its board.")
EMC_REPORTS = {("Emission", "all"): "Emission All Angles", ("Emission", "sources"): "Emission by Source"}


def _with_unit(x, unit: str) -> str:
    """3 and "3" are 3 m here, not in the unit of the design; an expression stays as it is."""
    try:
        return f"{float(x):g}{unit}"
    except ValueError:
        return str(x)


def _emc_props(args) -> dict:
    """The arguments of emc_test as properties of an emission setup."""
    out = {name: _with_unit(args[key], unit) for key, name, unit in (
        ("distance", "Distance", "m"), ("table_height", "TableHeight", "m"), ("first_angle", "AngleStart", "deg"),
        ("ringing_allowance", "RingingAllowance", "")) if args.get(key) is not None}
    if args.get("standard") is not None:
        out["Limit"] = str(args["standard"])
    if args.get("limit_points"):
        out.update(Limit="Custom", LimitPoints=str(args["limit_points"]))
    for key, name in (("up", "Up"), ("front", "Front")):
        if args.get(key) is not None:
            axis = str(args[key]).strip().upper()
            out[name] = axis if axis[:1] in ("+", "-") else "+" + axis
    if args.get("metal_floor") is not None:
        out["Site"] = "Ground plane" if args["metal_floor"] else "Free space"
    n = args.get("angles")
    if n is not None:
        text = str(n).strip().lower()
        if text in ("full", "full turn", "all"):
            out["AngleStep"] = ""
        elif text.isdigit() and 1 <= int(text) <= 360:
            out["AngleStep"] = f"{360 / int(text):.6g}deg"
        else:
            raise ToolError('angles is "full" (the board turns once around, as in the standards) or how many angles are measured, spread evenly '
                            'over a turn, such as 4')
    h = args.get("antenna_heights")
    if h is not None:
        if str(h).strip().lower() in ("scan", "full"):
            out.update(ScanStart="1m", ScanStop="4m", HeightStep="")
        else:
            try:
                h = sorted(float(str(x).lower().removesuffix("m")) for x in (h if isinstance(h, (list, tuple)) else [h]))
            except ValueError:
                h = []
            step = np.diff(h)
            if not h or len(h) > 2 and np.ptp(step) > 1e-6:
                raise ToolError('antenna_heights is "scan" (1 to 4 m, as in the standards) or the heights in m, evenly spaced: [1] or [1, 2, 3, 4]')
            out.update(ScanStart=f"{h[0]:g}m", ScanStop=f"{h[-1]:g}m", HeightStep=f"{step[0]:g}m" if len(step) else "")
    return out


def solved(ctx):
    """(setup, results, sweep) of the newest analyzed sweep with far fields, None without one."""
    from ..solver.results import ResultStore
    found = []
    for s in ctx.des.setups if ctx.proj.path else ():
        st = ResultStore(_out_dir(ctx, s.name))
        for lb in st.solutions():
            p = st.folder / f"huygens_{lb}.npz"
            if lb != "LastAdaptive" and p.exists():
                found.append((p.stat().st_mtime, s.name, st, lb))
    return max(found, key=lambda x: x[0])[1:] if found else None


def _what_next(ctx, ev, wrong, done) -> list[str]:
    from ..model import emission_sweep as ES
    from .tools import _status
    d = ctx.des
    out = [f"{ES.closed(d)} (set_design)"] if ES.closed(d) else []
    if wrong:
        out.append(f"set_signals: what the ports are connected to in operation, {', '.join(e.name for e in d.ports())}. {wrong}. Ask the user for the "
                   "voltage, the switching frequency and the rise and fall times of the switches, or for an oscilloscope file (read_waveform)")
    st = ES.setup(d, ev)
    if done is not None:
        if _outdated(ctx, done[1]):
            out.append(f"The design changed since '{done[0]}' was analyzed: run_simulation(setup=\"{done[0]}\") again, then emc_test(). The result above "
                       "is of the board before the change")
        elif not wrong:
            out.append("Tell the user the verdict and what is not in the model. show_result(what=\"report\", name=...) gives the pictures. Other signals "
                       "(slower edges, less ringing) with set_signals, then emc_test() again: no new analysis. Changes of the board need one")
    elif st is None:
        out.append(f"{ES.missing(d, ev)} emc_test with add_setup=true adds a setup")
    else:
        state = _status(ctx, st.name)["state"] if ctx.proj.path else ""
        out.append(f"'{st.name}' is {state}: get_status(setup=\"{st.name}\", wait_seconds=...), then emc_test() again" if state in ("running", "queued") else
                   f"run_simulation(setup=\"{st.name}\"), get_status until done, then emc_test() again gives the result. Signals can change afterwards "
                   "without another analysis")
    return out


def t_emc_test(args):
    """Results > EMC Test in one call, and once the sweep is analyzed its result."""
    from ..model import emc, schema
    from ..model import signals as SG
    from ..model.design import EmissionSetup
    from ..solver.emission import Site, floor_missing
    from . import tools as T
    ctx = load(args)
    d = _signal_design(ctx)
    ev = d.evaluator(ctx.proj)
    name, new = args.get("name"), _emc_props(args)
    es = next((x for x in d.emissions if x.name == name), None) if name else None
    last = S.emc_tests.get((ctx.path, d.name))
    base = es or next((x for x in d.emissions if x.name == last), d.emissions[-1] if d.emissions else None)
    if base is None and "Limit" not in new:
        raise ToolError("Which standard? It follows from the product, the class from where it is used: "
                        + "; ".join(emc.STANDARDS[k] for k in schema.LIMIT_USE) + "; None (no limit line). Ask the user when it is not clear, then "
                        "emc_test(standard=\"EN 55032 Class B\", distance=\"10m\")")
    if es is None and "Limit" in new:                   # measured as the standards say, not with the few angles of the last test
        new = {**{p.name: p.default for p in schema.EMISSION if p.name in ("ScanStart", "ScanStop", "HeightStep", "AngleStep", "AngleStart")}, **new}
    props = _emission_props(ctx, new, base.props if base else None)
    if "Front" in new and new["Front"][1] == props["Up"][1]:
        raise ToolError(f"front: {new['Front']} points up or down, as {props['Up']} points up. Choose one of the four sides around it")
    if es is None and not name:                         # the same test again, else a new one next to it
        es = base if base and base.props == props else next((x for x in d.emissions if x.props == props), None)
    created = es is None
    if created:
        es = EmissionSetup(name or emc.setup_name(props, {e.name for e in d.emissions}))
        d.emissions.append(es)
    changed = created or es.props != props
    es.props, S.emc_tests[ctx.path, d.name] = props, es.name
    added = _add_analysis(ctx) if args.get("add_setup", True) else {}
    if changed or added:
        T.commit(ctx, f"EMC test {es.name}")
    reports = [r.name for r in d.reports if r.kind.startswith("Emission") and r.props.get("emission") == es.name]
    if args.get("reports", created) and not reports:
        where = {k: args[k] for k in ("project", "design") if k in args}
        for kind, angles, _ in emc.REPORTS:
            if angles != "sources" or kind != "Emission" or len(emc.sources(d)) > 1:
                reports.append(T.t_set_report({**where, "kind": EMC_REPORTS.get((kind, angles), kind), "props": {"emission": es.name}})["name"])
        ctx = load(args)
        d = ctx.des
    site, wrong = Site(props, ev), SG.check(d, ev)
    done = solved(ctx)
    out = {"emission_setup": es.name, "standard": emc.STANDARDS.get(props["Limit"], props["Limit"]), "limit_line": emc.limit_text(props, site.distance),
           **({"limit_note": floor_missing(props)} if floor_missing(props) else {}),
           "test": emc.site_text(props, site), "reports": reports, **added}
    if done is not None and not wrong:
        setup, st, label = done
        r = emission_result(ctx, st, ev, es.name, label, int(args.get("count", 6)))
        out.update(solution=f"{setup} : {label}", **{k: r[k] for k in ("verdict", "peaks", "peaks_all_angles", "notes") if k in r})
    out["not_included"] = ALONE
    out["next"] = _what_next(ctx, ev, wrong, done)
    return out


TOOLS = [
    Tool("emc_test", "EMC test of a power board (Results > EMC Test, experimental): one call with the standard and the distance creates the test "
         "site, its reports and, where the design has none, the analysis from 30 MHz to 1 GHz; it answers with the next step. Once that "
         "analysis is done, the same call without arguments gives the verdict: the margin to the limit, the peaks with antenna height, "
         "angle and polarization, what each source adds, and the same for every direction, which a test site misses. Order: a design with "
         "ports at the switches and the capacitors (import_pcb makes them), emc_test, set_signals, run_simulation, emc_test. Another "
         "standard, distance or number of angles is a new test on the same solution. What is not given stays as in the last test; with a "
         "standard the angles and the antenna heights are those of the standards again. The standard follows from the product and its use: "
         "ask the user when it is not clear.",
         _schema({"standard": {"type": "string", "description": "e.g. \"EN 55032 Class B\", \"EN 61000-6-4\", \"CISPR 11 industrial\", \"FCC A\"; "
                               "None: no limit line"},
                  "distance": {"type": ["string", "number"], "description": "antenna to board in m, usually 3 or 10 (default 10)"},
                  "angles": {"type": ["string", "integer"], "description": "\"full\": the board turns once around, as in the standards (default); a "
                             "number: only so many angles are measured, spread evenly"},
                  "first_angle": {"type": ["string", "number"], "description": "deg, with a number of angles"},
                  "antenna_heights": {"type": ["string", "number", "array"], "description": "\"scan\": 1 to 4 m, as in the standards (default); "
                                      "or the heights in m, e.g. [1]"},
                  "up": {"type": "string", "description": "how the board lies on the table, as the axis of the model that points up: +Z (default), "
                         "-Z (turned over), +X, -X, +Y, -Y (standing)"},
                  "front": {"type": "string", "description": "side of the board that faces the antenna at 0 deg, one of the four around the axis that "
                            "points up: +X (default), -X, +Y, -Y, +Z, -Z. It matters with a number of angles and for a comparison with a measurement"},
                  "table_height": {"type": ["string", "number"], "description": "m, default 0.8"},
                  "metal_floor": {"type": "boolean", "description": "default true; false: a fully anechoic room, which has limits of its own in the EN standards"},
                  "ringing_allowance": {"type": "number", "description": "dB that a ringing may add while RingAmplitude in set_signals is empty (default 10; "
                                        "0: nothing)"},
                  "limit_points": {"type": "string", "description": "a limit line of your own instead of a standard: MHz and dBuV/m at this distance, "
                                   "e.g. \"30 40; 230 40; 230 47; 1000 47\""},
                  "name": {"type": "string", "description": "of the emission setup; an existing one is changed"},
                  "reports": {"type": "boolean", "description": "create the reports of the window (default true for a new test)"},
                  "add_setup": {"type": "boolean", "description": "add the analysis when it is missing (default true)"},
                  "count": {"type": "integer", "description": "how many peaks (default 6)"}}), t_emc_test),
    Tool("read_waveform", "Read a waveform file of an oscilloscope (CSV or text of all common makers) or a circuit simulator: levels, "
         "frequency, duty cycle, rise and fall time, corners and ringing of every column, up to which frequency it says something, and the "
         "matching properties for set_signals, as the waveform itself and as a trapezoid. Changes nothing.",
         _schema({"file": {"type": "string", "description": "absolute, or relative to the folder of the project"},
                  "bandwidth": {"type": "string", "description": "of the oscilloscope together with its probe, e.g. \"500MHz\"; not for a circuit simulation"},
                  "unit": {"type": "string", "enum": ["V", "A"], "description": "default from the name of the column, else V"}}, ["file"]),
         t_read_waveform, True),
    Tool("set_signals", "Edit Sources > Signals (experimental): what the ports of a power board are connected to in operation, for "
         "the emission and, with use_for_field_plots, for field plots and far fields; no new solve. A switch is a port: in "
         "a half bridge one with the voltage of its waveform, the other with its current. ports {\"Low_side\": {\"Drive\": "
         "\"Voltage\", \"Low\": \"0V\", \"High\": \"48V\", \"DutyCycle\": \"40\", \"RiseTime\": \"5ns\", \"FallTime\": \"8ns\"}, "
         "\"C_link\": {\"Drive\": \"Passive\", \"R\": \"5mOhm\", \"L\": \"0.8nH\", \"C\": \"1uF\"}}; get_schema section=signal lists the "
         "properties. The edges count with the envelope of their spectrum, as no real edge has the gaps of a straight one (Spectrum: Exact "
         "keeps them), and with sharp corners while CornerTime is empty, which is an upper bound. files: waveforms (time first) from a circuit simulator "
         "or oscilloscope, used with Waveform \"Data\", Column \"file.csv : V(sw)\" and Bandwidth; read_waveform shows what is in them. Without "
         "arguments the current table is returned.",
         _schema({"ports": {"type": "object", "description": "port name or number -> properties to change"},
                  "frequency": {"type": "string", "description": "switching frequency, e.g. 100kHz"},
                  "files": {"type": "array", "items": {"type": "string"}, "description": "waveform files to load"},
                  "use_for_field_plots": {"type": "boolean"}, "reset": {"type": "boolean"}}), t_set_signals),
    Tool("set_emission_setup", "Create or change an emission setup property by property (experimental), emc_test is the short way: the test site of "
         "the radiated emission (distance, metal floor, antenna heights, orientation) and the limit line; get_schema section=emission_setup "
         "lists the properties. Adds the analysis from 30 MHz to 1 GHz with far fields when the design has none (add_sweep=false: not). "
         "After run_simulation: get_results kind=emission, or set_report kind=Emission.",
         _schema({"name": {"type": "string"}, "props": {"type": "object"}, "add_sweep": {"type": "boolean"}}),
         t_set_emission_setup),
]
