"""Port simulation of a lumped port (#717): the parasitics of the port sheet, a shunt capacitance across the port
and a series inductance of the current along its height, are taken from two small solves of the line that the
port feeds.

The cross-section of the model just behind the port (conductors, substrate) is swept into a straight line of two
lengths, each with the port at both ends (a line-line calibration like the TRL "line" standards). Both lines see
the same port, so the fit of one series L and one shunt C at each end, with the line's own impedance and
propagation constant per frequency, separates the port from the line. The values are removed from the
S-parameters of the design afterwards (results.deembed_lumped); mesh and solution of the design stay the same.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

from ..model.design import Assignment, Command, Design, FaceRef, GeoObject, Project, Setup, Sweep

C0 = 299792458.0
CONDUCTOR_BOUNDARIES = ("Perfect E", "Finite Conductivity")
AUX_DESIGN = "PortSimulation"
AUX_SETUP = "PortSim"
PORT_OBJ = ("HZN_PortA", "HZN_PortB")


def _fmt(v: float) -> str:
    return f"{v:.9g}m"


def _vec(v) -> str:
    return ",".join(_fmt(float(x)) for x in v)


def line_lengths(d: float) -> tuple[float, float]:
    """Lengths of the two auxiliary lines for a port of size d = max(width, height)."""
    return 3.0 * d, 6.0 * d


def _hits(lo, hi, blo, bhi, tol) -> bool:
    return bool(np.all(lo <= bhi + tol) and np.all(blo <= hi + tol))


def line_side(port_box, normal, objects: dict, conductors: set, tol: float) -> float:
    """+1 or -1: the side of the port plane (normal) on which the line the port feeds goes on, from the
    conductors that touch the port sheet (port_box: its bounding box). A conductor that goes on to both sides (a
    ground plane under an inner port) does not decide; 0 when no conductor decides or they disagree.
    objects: name -> bbox."""
    plo, phi = np.asarray(port_box[:3], float), np.asarray(port_box[3:], float)
    n = np.asarray(normal, float)
    c = (plo + phi) / 2
    sides = set()
    for name in conductors:
        bb = objects.get(name)
        if bb is None:
            continue
        lo, hi = np.asarray(bb[:3], float), np.asarray(bb[3:], float)
        if not _hits(lo, hi, plo, phi, tol):
            continue
        corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
        t = (corners - c) @ n
        plus, minus = float(t.max()) > 10 * tol, float(-t.min()) > 10 * tol
        if plus != minus:
            sides.add(1.0 if plus else -1.0)
    return sides.pop() if len(sides) == 1 else 0.0


def signal_objects(port_box, updir, objects: dict, conductors: set, tol: float) -> set:
    """The conductors touching the port sheet at the end of its voltage line (updir: start to end)."""
    plo, phi = np.asarray(port_box[:3], float), np.asarray(port_box[3:], float)
    v = np.asarray(updir, float)
    mid = float(((plo + phi) / 2) @ v)
    out = set()
    for name in conductors:
        bb = objects.get(name)
        if bb is None:
            continue
        lo, hi = np.asarray(bb[:3], float), np.asarray(bb[3:], float)
        if _hits(lo, hi, plo, phi, tol) and float(((lo + hi) / 2) @ v) > mid:
            out.add(name)
    return out


def line_objects(center, normal, size: float, length: float, objects: dict, skip: set) -> list[str]:
    """Objects that the auxiliary line keeps: those the plane a little behind the port cuts within the window
    around the port (objects: name -> bbox)."""
    c, n = np.asarray(center, float), np.asarray(normal, float)
    p0 = c + 0.05 * size * n
    reach = 5.0 * size
    out = []
    for name, bb in objects.items():
        if name in skip:
            continue
        lo, hi = np.asarray(bb[:3], float), np.asarray(bb[3:], float)
        corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
        t = (corners - p0) @ n
        if t.max() <= 0 or t.min() >= 0:
            continue
        # laterally within reach of the port
        near = np.clip(c, lo, hi)
        lat = (near - c) - ((near - c) @ n) * n
        if np.linalg.norm(lat) <= reach:
            out.append(name)
    return out


def aux_project(project: Project, design: Design, port: Assignment, center, normal, size: float,
                objects: dict, keep: list[str], length: float, fmin: float, fmax: float,
                signal: tuple = (), across=None, planes=()) -> Project:
    """A project with the line that `port` feeds: every object in `keep` is cut by the plane a little behind the
    port, swept over `length` along `normal` (into the line) and limited to a window around the port; the port
    sheet sits at both ends. objects: name -> bbox of the model objects (m). The objects in `signal` (the
    conductor at the end of the voltage line) keep only the width of the port, across = (direction, half
    width): another line of the same copper nearby (the other arm of a junction) is not part of this line.
    planes: the symmetry planes that cut the port, (E or H, unit normal parallel to an axis, offset, impedance
    multiplier). They cut the line as well, so the port simulation gives the values for the full structure."""
    c, n = np.asarray(center, float), np.asarray(normal, float)
    delta = 0.05 * size
    reach = 5.0 * size
    p = project.clone()
    d = p.design(design.name)
    d.name = AUX_DESIGN
    p.designs = [d]
    axis = int(np.argmax(np.abs(n)))
    window = None
    if abs(n[axis]) > 0.999:
        lo, hi = c - reach, c + reach
        a, b = c[axis] + n[axis] * (-size), c[axis] + n[axis] * (length + size)
        lo[axis], hi[axis] = min(a, b), max(a, b)
        window = (lo, hi)
    # the side of the model at each plane: (axis, True for a plane at its lower end)
    cuts = [(int(np.argmax(np.abs(m))), c @ m > c0 if m[np.argmax(np.abs(m))] > 0 else c @ m < c0)
            for _, m, c0, _ in planes]
    for (k, low), (_, m, c0, _) in zip(cuts, planes):
        window[0 if low else 1][k] = c0 / m[k]
    port_objs = list(port.objects)
    for o in d.live_objects():
        if o.name in port_objs:
            continue
        if o.name not in keep:
            o.model = False
            continue
        o.history.append(Command.new("Section", Base=_vec(c + delta * n), Normal=_vec(n)))
        o.history.append(Command.new("SweepAlongVector", Vector=_vec(length * n)))
        o.history.append(Command.new("Move", Vector=_vec(-delta * n)))
        if window is not None:
            lo, hi = window[0].copy(), window[1].copy()
            if o.name in signal and across is not None:
                ua = int(np.argmax(np.abs(across[0])))
                if abs(across[0][ua]) > 0.999 and ua != axis:
                    half = float(across[1]) + 0.05 * size
                    lo[ua], hi[ua] = max(lo[ua], c[ua] - half), min(hi[ua], c[ua] + half)
            w = d.add_object("CreateBox", name=d.unique_name(f"HZN_Window_{o.name}"), material="vacuum",
                             Position=_vec(lo), XSize=_fmt(hi[0] - lo[0]), YSize=_fmt(hi[1] - lo[1]),
                             ZSize=_fmt(hi[2] - lo[2]))
            o.history.append(Command.new("Intersect", Tools=w.name))
            w.consumed_by = o.name
    # the port sheet at both ends
    sheets = [d.obj(nm) for nm in port_objs]
    ends = []
    for k, shift in enumerate((0.0, length)):
        names = []
        for s in sheets:
            hist = [Command(cmd.kind, dict(cmd.props), cmd.suppressed) for cmd in s.history]
            if shift:
                hist.append(Command.new("Move", Vector=_vec(shift * n)))
            g = GeoObject(name=d.unique_name(f"{PORT_OBJ[k]}_{s.name}"), history=hist, material=s.material,
                          orientation=s.orientation)
            d.objects.append(g)
            names.append(g.name)
        ends.append(names)
    for s in sheets:
        s.model = False
    d.excitations = []
    for k, names in enumerate(ends):
        props = dict(port.props, PortNumber=str(k + 1), PortParasitics="None")
        d.excitations.append(Assignment(name=f"P{k + 1}", kind="Lumped Port", props=props, objects=names))
    kept = set(keep)
    d.boundaries = [Assignment(name=b.name, kind=b.kind, props=dict(b.props),
                               objects=[x for x in b.objects if x in kept], enabled=b.enabled)
                    for b in d.boundaries if b.kind in CONDUCTOR_BOUNDARIES and b.enabled and not b.faces
                    and any(x in kept for x in b.objects)]
    if hasattr(d, "mesh_ops"):
        d.mesh_ops = []
    d.settings["AutoOpen"] = "Auto Open - Filter"
    d.settings["FilterAirMargin"] = _fmt(max(3.0 * size, 1e-3))
    if planes:
        # an air box of its own, which ends exactly at the planes
        d.settings["AutoOpen"] = "Off"
        ends = [np.minimum(c, c + length * n), np.maximum(c, c + length * n)]
        for bb in [objects[o] for o in keep] + [[*(c - size / 2), *(c + size / 2)]]:
            for side, edge, far in ((0, bb[:3], np.minimum), (1, bb[3:], np.maximum)):
                inside = np.clip(np.asarray(edge, float), *window)
                inside[axis] = ends[side][axis]
                ends[side] = far(ends[side], inside)
        ends = [ends[0] - max(3.0 * size, 1e-3), ends[1] + max(3.0 * size, 1e-3)]
        for (k, low), (_, m, c0, _) in zip(cuts, planes):
            ends[0 if low else 1][k] = c0 / m[k]
        air = d.add_object("CreateBox", name=d.unique_name("HZN_Air"), material="air", Position=_vec(ends[0]),
                           **{f"{a}Size": _fmt(x) for a, x in zip("XYZ", ends[1] - ends[0])})
        face = [2 * k + (not low) for k, low in cuts]           # of a box: -X, +X, -Y, +Y, -Z, +Z
        for i, (kind, _, _, mult) in zip(face, planes):
            d.boundaries.append(Assignment(name=f"HZN_Sym{i}", kind="Symmetry", faces=[FaceRef(air.name, i)],
                                           props={"Type": f"Perfect {kind}", "ImpedanceMultiplier": f"{mult:.9g}"}))
        d.boundaries.append(Assignment(name="HZN_Open", kind="Radiation", props={"Order": "First order"},
                                       faces=[FaceRef(air.name, i) for i in range(6) if i not in face]))
    d.reports = []
    for attr in ("parametrics", "optimizations"):
        if hasattr(d, attr):
            setattr(d, attr, [])
    fl = max(fmin, fmax / 20.0)
    s = Setup(AUX_SETUP)
    s.props.update(Frequency=f"{fmax:.9g}Hz", MaximumPasses="12", MaximumDeltaS="0.005")
    sw = Sweep("Sweep")
    sw.props.update(SweepType="Discrete", Distribution="Linear Count", Start=f"{fl:.9g}Hz", Stop=f"{fmax:.9g}Hz",
                    Count="6")
    s.sweeps.append(sw)
    d.setups = [s]
    return p


def project_key(p: Project) -> str:
    """Cache key of an auxiliary line: its content and the Hertzon version that solves it."""
    try:
        from .. import __version__ as ver
    except ImportError:  # pragma: no cover
        ver = ""
    text = json.dumps(p.to_dict(), sort_keys=True) + str(ver)
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def solve(p: Project, folder: Path, log=None) -> dict:
    """Solves the auxiliary project in its own solver process; returns its sparams_Sweep data."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "line.hzn"
    p.save(path)
    out = folder / "results"
    out.mkdir(exist_ok=True)
    env = dict(os.environ)
    with open(folder / "solver.log", "w", encoding="utf-8", errors="replace") as fh:
        r = subprocess.run([sys.executable, "-m", "hertzon.solver.run", str(path), AUX_DESIGN, AUX_SETUP, str(out)],
                           stdout=fh, stderr=subprocess.STDOUT, env=env)
    f = out / "sparams_Sweep.npz"
    if r.returncode != 0 or not f.exists():
        raise RuntimeError(f"port simulation failed (see {folder / 'solver.log'})")
    with np.load(f, allow_pickle=True) as z:
        data = {"freq": np.asarray(z["freq"], float), "S": np.asarray(z["S"], complex),
                "z0": np.real(np.resize(np.asarray(z["z0"], complex).ravel(), 2))}
    np.savez(folder / "sparams.npz", **data)
    shutil.rmtree(out, ignore_errors=True)        # fields and mesh of the line are not needed any more
    return data


def _abcd_s(M, r1, r2):
    A, B, C, D = M
    den = A * r2 + B + C * r1 * r2 + D * r1
    s11 = (A * r2 + B - C * r1 * r2 - D * r1) / den
    s21 = 2 * np.sqrt(r1 * r2) / den
    s22 = (-A * r2 + B - C * r1 * r2 + D * r1) / den
    return s11, s21, s22


def _model(L, C, Z, g, w, length, r1, r2):
    """S11, S21, S22 of shunt C - series L - line - series L - shunt C (ABCD)."""
    def mul(X, Y):
        return (X[0] * Y[0] + X[1] * Y[2], X[0] * Y[1] + X[1] * Y[3], X[2] * Y[0] + X[3] * Y[2],
                X[2] * Y[1] + X[3] * Y[3])
    sh = (1, 0, 1j * w * C, 1)
    se = (1, 1j * w * L, 0, 1)
    gl = g * length
    line = (np.cosh(gl), Z * np.sinh(gl), np.sinh(gl) / Z, np.cosh(gl))
    M = mul(mul(mul(mul(sh, se), line), se), sh)
    return _abcd_s(M, r1, r2)


def fit(freq, S1, S2, l1: float, l2: float, z0=(50.0, 50.0)) -> dict:
    """Series L and shunt C of the port from the S-parameters of the two lines (lengths l1 < l2) with the port at
    both ends: least squares over all frequencies, with the line impedance and the complex propagation constant
    free at every frequency. Returns port_l, port_c, the rms misfit and the line's Zo and effective permittivity."""
    from scipy.optimize import least_squares
    f = np.asarray(freq, float)
    w = 2 * np.pi * f
    r1, r2 = float(z0[0]) or 50.0, float(z0[1]) or 50.0
    k0 = w / C0
    # start: line from the phase of S21 of the longer line minus the shorter one
    ph = np.unwrap(np.angle(S2[:, 1, 0])) - np.unwrap(np.angle(S1[:, 1, 0]))
    ee0 = np.clip((-ph / (k0 * (l2 - l1))) ** 2, 1.0, 50.0)
    ee0 = np.where(np.isfinite(ee0), ee0, 2.0)
    sc_l, sc_c = 1e-9, 1e-12

    def unpack(x):
        L, C = x[0] * sc_l, x[1] * sc_c
        Z = x[2::4] + 1j * x[3::4]
        ee = x[4::4] + 1j * x[5::4]
        g = 1j * k0 * np.sqrt(ee)
        return L, C, Z, g

    def res(x):
        L, C, Z, g = unpack(x)
        out = []
        for length, S in ((l1, S1), (l2, S2)):
            s11, s21, s22 = _model(L, C, Z, g, w, length, r1, r2)
            for m, d in ((s11, S[:, 0, 0]), (s21, S[:, 1, 0]), (s22, S[:, 1, 1])):
                e = m - d
                out += [e.real, e.imag]
        return np.concatenate(out)

    x0 = [0.1, 0.01]
    for k in range(len(f)):
        x0 += [np.sqrt(r1 * r2), 0.0, float(ee0[k]), 0.0]
    sol = least_squares(res, np.array(x0, float), x_scale="jac")
    L, C, Z, g = unpack(sol.x)
    return {"port_l": float(L), "port_c": float(C), "rms": float(np.sqrt(np.mean(sol.fun ** 2))),
            "zo": [float(z.real) for z in Z], "eeff": [float(e) for e in (sol.x[4::4])], "freq": f.tolist(),
            "zo_im": [float(z.imag) for z in Z], "eeff_im": [float(e) for e in (sol.x[5::4])]}


def signature(p: Project, center, normal, updir, size: float) -> str:
    """Geometry of an auxiliary line in the frame of its port (origin at the port centre, n into the line, v along
    the voltage line, u across), so that equal ports at other places or turned the other way share one port
    simulation: per built object its role (material, conductor boundaries, port end), bounding box and size in
    that frame, mirrored across u where that sorts first."""
    import gmsh
    from ..kernel import occ as K
    d = p.designs[0]
    n = np.asarray(normal, float)
    v = np.asarray(updir, float)
    v = v - (v @ n) * n
    v = v / (np.linalg.norm(v) or 1.0)
    u = np.cross(n, v)
    c = np.asarray(center, float)
    q = max(1e-3 * size, 1e-9)        # well above the tolerance gmsh pads bounding boxes with
    roles = {}
    for b in d.boundaries:
        for o in b.objects:
            roles.setdefault(o, []).append(json.dumps([b.kind, sorted(b.props.items())]))
        if b.kind == "Symmetry":            # planes of a cut port: how they lie to the port (u, v, n)
            for f in b.faces:
                way = [round(abs(float(x[f.face // 2]))) for x in (u, v, n)]
                roles.setdefault(f.obj, []).append(json.dumps([b.kind, sorted(b.props.items()), way]))
    prev = gmsh.model.getCurrent()
    gmsh.model.add("hertzon_port_signature")
    try:
        ctx = K.build_design(d, d.evaluator(p), names=[o.name for o in d.live_objects() if o.model])
        rows = []
        for name, ents in ctx.built.items():
            o = d.obj(name)
            role = [o.material, sorted(roles.get(name, [])),
                    "A" if name.startswith(PORT_OBJ[0]) else "B" if name.startswith(PORT_OBJ[1]) else ""]
            for dim, tag in ents:
                bb = np.asarray(gmsh.model.getBoundingBox(dim, tag), float)
                corners = np.array([[x, y, z] for x in bb[[0, 3]] for y in bb[[1, 4]] for z in bb[[2, 5]]]) - c
                loc = np.stack([corners @ u, corners @ v, corners @ n], 1)
                mass = gmsh.model.occ.getMass(dim, tag) if dim > 0 else 0.0
                rows.append((role, dim, loc.min(0), loc.max(0), mass / q ** dim))
    finally:
        gmsh.model.remove()
        gmsh.model.setCurrent(prev)
    if ctx.errors:
        raise RuntimeError("the line of the port simulation could not be built: " + "; ".join(ctx.errors.values()))

    def text(mirror: bool) -> str:
        out = []
        for role, dim, lo, hi, m in rows:
            lo, hi = lo.copy(), hi.copy()
            if mirror:
                lo[0], hi[0] = -hi[0], -lo[0]
            out.append(json.dumps([role, dim, np.round(lo / q).astype(int).tolist(),
                                   np.round(hi / q).astype(int).tolist(), round(float(m), 1)]))
        return "\n".join(sorted(out))
    exc = [sorted((k, v) for k, v in e.props.items() if k not in ("IntegrationLine", "PortNumber"))
           for e in d.excitations]
    rest = json.dumps([exc, [s.props for s in d.setups], [[w.props for w in s.sweeps] for s in d.setups],
                       sorted(d.settings.items()), sorted(d.variables.items())], sort_keys=True, default=str)
    return min(text(False), text(True)) + rest


def simulate(p_short: Project, p_long: Project, l1: float, l2: float, folder: Path, key_text: str | None = None) -> dict:
    """Solves both lines and fits the port parasitics. Cached in `folder` by key_text (signature of both
    lines) or by their content."""
    try:
        from .. import __version__ as ver
    except ImportError:  # pragma: no cover
        ver = ""
    if key_text is not None:
        key = hashlib.sha1((key_text + str(ver) + f"{l1:.9g},{l2:.9g}").encode()).hexdigest()[:20]
    else:
        key = project_key(p_short) + project_key(p_long)
    cache = folder / f"{key}.json"
    if cache.exists():
        try:
            return dict(json.loads(cache.read_text(encoding="utf-8")), cached=True)
        except (OSError, ValueError):
            pass
    a = solve(p_short, folder / f"{key}_short")
    b = solve(p_long, folder / f"{key}_long")
    out = fit(a["freq"], a["S"], b["S"], l1, l2, a["z0"])
    out.update(l1=l1, l2=l2)
    cache.write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out
