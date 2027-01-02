"""Phased array calculator: a large, electronically steered flat panel from one element of its lattice.

A panel with hundreds or thousands of elements is never solved as one 3D model. Its element is solved once as a
periodic unit cell (Design Wizard > Phased array element): that gives the active reflection over the scan angle
with the coupling to every neighbour. This module builds the panel from it:

  * the element positions of the aperture (triangular or square lattice, circular, hexagonal or rectangular
    outline),
  * the amplitude taper (uniform or circular Taylor) and the phase of every element for a beam direction,
    quantized to the bits of the phase shifters (the beamformer chips),
  * the pattern (array factor times the element pattern), its beamwidth, side lobes and grating lobes,
  * the gain from the infinite array element gain 4 pi A_cell / lambda^2 cos theta (1 - |Gamma(theta)|^2),
    EIRP (transmit) and G/T (receive),
  * the element table (position, amplitude, phase per beam) for the beamformer.

No Qt here: used by the dialog, the MCP server and scripts.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

C0 = 299792458.0
LATTICES = ("Triangular", "Square")
OUTLINES = ("Circle", "Hexagon", "Rectangle")
TAPERS = ("Uniform", "Taylor")


@dataclass
class ElementModel:
    """The element in the array: its power pattern and its active match over the scan angle.

    Without unit cell data the element is ideal (matched at every angle) with the power pattern cos^q theta;
    q = 1 is the pattern of a matched infinite-array element (the projected cell area). With data from the unit
    cell, |Gamma| over theta (one or two scan planes, interpolated in phi) adds the scan mismatch and the scan
    blindness."""
    q: float = 1.0
    efficiency: float = 1.0                 # ohmic and dielectric losses of the element (0..1)
    theta: list[float] = field(default_factory=list)        # deg, scan angles of the data
    gamma_e: list[float] = field(default_factory=list)      # |Gamma| in the phi = 0 plane
    gamma_h: list[float] = field(default_factory=list)      # |Gamma| in the phi = 90 plane (empty: as phi = 0)

    def mismatch(self, theta_deg, phi_deg=0.0) -> np.ndarray:
        """1 - |Gamma|^2 at the scan angle (1 without data)."""
        th = np.abs(np.asarray(theta_deg, float))
        if not self.theta:
            return np.ones_like(th)
        ge = np.interp(th, self.theta, self.gamma_e)
        gh = np.interp(th, self.theta, self.gamma_h) if self.gamma_h else ge
        c2 = np.cos(np.radians(phi_deg)) ** 2
        g = np.sqrt(c2 * ge ** 2 + (1 - c2) * gh ** 2)
        return 1 - np.minimum(g, 1.0) ** 2

    def power(self, theta_deg, phi_deg=0.0) -> np.ndarray:
        """Relative element power pattern (1 at broadside for a matched element), 0 below the horizon."""
        th = np.asarray(theta_deg, float)
        c = np.clip(np.cos(np.radians(th)), 0, None)
        return c ** self.q * self.mismatch(th, phi_deg)


@dataclass
class ArraySpec:
    f_ghz: float = 11.7
    lattice: int = 0                        # index in LATTICES
    spacing: float = 14.3                   # mm, nearest neighbours (triangular) or the grid step (square)
    outline: int = 0                        # index in OUTLINES
    size: float = 500.0                     # mm: diameter (circle), corner to corner (hexagon) or width
    height: float = 300.0                   # mm: height of the rectangle
    taper: int = 0                          # index in TAPERS
    sll: float = 25.0                       # dB, Taylor side lobe level
    nbar: int = 4                           # Taylor nbar
    bits: int = 0                           # phase shifter bits, 0: continuous
    element: ElementModel = field(default_factory=ElementModel)
    p_element_dbm: float = 10.0             # transmit power per element (EIRP)
    nf_db: float = 1.5                      # receive noise figure per element (G/T)
    t_ant: float = 50.0                     # K, antenna noise temperature (sky + ground seen by the beam)
    feed_loss_db: float = 0.0               # loss between the element and the amplifier

    @property
    def lam(self) -> float:
        return C0 / (self.f_ghz * 1e9) * 1e3

    def cell_area(self) -> float:
        """Area per element (mm^2)."""
        d = self.spacing
        return d * d * math.sqrt(3) / 2 if self.lattice == 0 else d * d


def positions(s: ArraySpec) -> np.ndarray:
    """Element centres (N, 2) in mm, the aperture centred on the origin."""
    d = s.spacing
    if s.lattice == 0:
        a1, a2 = np.array([d, 0.0]), np.array([d / 2, d * math.sqrt(3) / 2])
    else:
        a1, a2 = np.array([d, 0.0]), np.array([0.0, d])
    ext = max(s.size, s.height if s.outline == 2 else 0) / 2
    n = math.ceil(ext / (d * (math.sqrt(3) / 2 if s.lattice == 0 else 1))) + 2
    i, j = np.meshgrid(np.arange(-n, n + 1), np.arange(-n, n + 1), indexing="ij")
    P = i.ravel()[:, None] * a1 + j.ravel()[:, None] * a2
    x, y = P[:, 0], P[:, 1]
    tol = 1e-9 * d
    if s.outline == 0:
        keep = np.hypot(x, y) <= s.size / 2 + tol
    elif s.outline == 1:
        # regular hexagon with flat top and bottom, s.size from corner to corner (corners on the x axis)
        r = s.size / 2
        keep = (np.abs(y) <= r * math.sqrt(3) / 2 + tol) & (math.sqrt(3) * np.abs(x) + np.abs(y) <= math.sqrt(3) * r + tol)
    else:
        keep = (np.abs(x) <= s.size / 2 + tol) & (np.abs(y) <= s.height / 2 + tol)
    P = P[keep]
    order = np.lexsort((P[:, 0], -P[:, 1]))          # rows from the top, left to right
    return P[order]


def _taylor_circular(rho: np.ndarray, sll_db: float, nbar: int) -> np.ndarray:
    """Circular Taylor aperture distribution (Hansen) at the normalized radius rho (0..1), peak 1."""
    from scipy.special import j0, jn_zeros
    R = 10 ** (sll_db / 20)
    A = math.acosh(R) / math.pi
    mu = np.concatenate([[0.0], jn_zeros(1, nbar) / math.pi])       # zeros of J1(pi mu) / pi, mu_0 = 0
    sigma = mu[nbar] / math.sqrt(A * A + (nbar - 0.5) ** 2)
    zn = sigma * np.sqrt(A * A + (np.arange(1, nbar) - 0.5) ** 2)
    g = np.zeros_like(rho, dtype=float)
    for m in range(nbar):
        num = np.prod(1 - mu[m] ** 2 / zn ** 2) if nbar > 1 else 1.0
        den = np.prod([1 - mu[m] ** 2 / mu[n] ** 2 for n in range(1, nbar) if n != m]) if nbar > 1 else 1.0
        F = -j0(math.pi * mu[m]) * num / den if m > 0 else 1.0
        g += F / j0(math.pi * mu[m]) ** 2 * j0(math.pi * mu[m] * rho)
    return g / g.max()


def amplitudes(s: ArraySpec, xy: np.ndarray) -> np.ndarray:
    """Element amplitudes (linear, peak 1)."""
    if s.taper == 0 or len(xy) < 2:
        return np.ones(len(xy))
    r = np.hypot(xy[:, 0], xy[:, 1])
    rmax = r.max() + s.spacing / 2
    return np.clip(_taylor_circular(r / rmax, s.sll, max(2, s.nbar)), 1e-4, None)


def direction(theta_deg: float, phi_deg: float) -> np.ndarray:
    t, p = math.radians(theta_deg), math.radians(phi_deg)
    return np.array([math.sin(t) * math.cos(p), math.sin(t) * math.sin(p)])


def steering_phases(s: ArraySpec, xy: np.ndarray, theta_deg: float, phi_deg: float) -> np.ndarray:
    """Phase of every element (deg, 0..360) for a beam at (theta, phi): -k0 r.u, quantized to the phase shifter
    bits (rounded to the nearest state)."""
    k = 2 * math.pi / s.lam
    ph = np.degrees(-k * (xy @ direction(theta_deg, phi_deg))) % 360
    if s.bits > 0:
        q = 360 / 2 ** s.bits
        ph = (np.round(ph / q) * q) % 360
    return ph


def array_factor(s: ArraySpec, xy: np.ndarray, w: np.ndarray, theta_deg, phi_deg) -> np.ndarray:
    """|AF|^2 at the directions (broadcast arrays), the weights w complex."""
    th, ph = np.broadcast_arrays(np.radians(np.asarray(theta_deg, float)), np.radians(np.asarray(phi_deg, float)))
    k = 2 * math.pi / s.lam
    u = (np.sin(th) * np.cos(ph)).ravel()
    v = (np.sin(th) * np.sin(ph)).ravel()
    out = np.empty(u.size)
    step = max(1, 2_000_000 // max(len(xy), 1))
    for i in range(0, u.size, step):
        E = np.exp(1j * k * (np.outer(u[i:i + step], xy[:, 0]) + np.outer(v[i:i + step], xy[:, 1]))) @ w
        out[i:i + step] = np.abs(E) ** 2
    return out.reshape(th.shape)


def grating_lobes(s: ArraySpec, theta_deg: float, phi_deg: float) -> list[tuple[float, float]]:
    """Grating lobes in visible space (theta, phi in deg) for a beam at (theta, phi)."""
    d = s.spacing / s.lam
    if s.lattice == 0:
        b1 = np.array([1.0, -1 / math.sqrt(3)]) / d       # reciprocal lattice in sin-space units
        b2 = np.array([0.0, 2 / math.sqrt(3)]) / d
    else:
        b1, b2 = np.array([1.0, 0.0]) / d, np.array([0.0, 1.0]) / d
    u0 = direction(theta_deg, phi_deg)
    out = []
    for m in range(-3, 4):
        for n in range(-3, 4):
            if m == 0 and n == 0:
                continue
            u = u0 + m * b1 + n * b2
            r = float(np.hypot(*u))
            if r < 1:
                out.append((math.degrees(math.asin(r)), math.degrees(math.atan2(u[1], u[0])) % 360))
    return out


@dataclass
class Beam:
    theta: float
    phi: float
    gain_dbi: float
    directivity_dbi: float
    taper_efficiency: float
    scan_loss_db: float
    beamwidth: tuple[float, float]           # deg, half-power: in the scan plane and across it
    sidelobe_db: float                       # highest side lobe below the main beam (dB, negative)
    grating: list[tuple[float, float]]
    eirp_dbw: float
    g_over_t: float


def weights(s: ArraySpec, xy: np.ndarray, theta0: float, phi0: float) -> np.ndarray:
    """Complex excitation of every element for the beam (taper and quantized steering phase)."""
    return amplitudes(s, xy) * np.exp(1j * np.radians(steering_phases(s, xy, theta0, phi0)))


def gain(s: ArraySpec, theta0: float, phi0: float, xy: np.ndarray) -> tuple[float, float, float, float]:
    """(realized gain, directivity, taper efficiency, element power) of the beam at (theta0, phi0), linear.

    Gain of the panel = N x gain of an element in the infinite array (4 pi A_cell / lambda^2 cos theta
    (1 - |Gamma|^2) x efficiency) x taper efficiency x the share of the power the quantized phases put into the
    beam direction."""
    N = len(xy)
    a = amplitudes(s, xy)
    w = weights(s, xy, theta0, phi0)
    eta_t = float(np.abs(a.sum()) ** 2 / (N * (a ** 2).sum()))
    pe = float(s.element.power(theta0, phi0))
    g_cell = 4 * math.pi * s.cell_area() / s.lam ** 2
    q_loss = float(array_factor(s, xy, w, theta0, phi0)) / max(float(np.abs(a.sum()) ** 2), 1e-300)
    g = N * g_cell * pe * s.element.efficiency * eta_t * q_loss
    d = N * g_cell * max(math.cos(math.radians(theta0)), 1e-6) * eta_t * q_loss
    return g, d, eta_t, pe


def cut(s: ArraySpec, xy: np.ndarray, w: np.ndarray, theta0: float, phi0: float, across: bool,
        angles: np.ndarray) -> np.ndarray:
    """Power pattern (|AF|^2 times the element power) along a great circle through the beam, at the angles from
    the beam (deg): in the scan plane (through broadside) or across it."""
    t0, p0 = math.radians(theta0), math.radians(phi0)
    b = np.array([math.sin(t0) * math.cos(p0), math.sin(t0) * math.sin(p0), math.cos(t0)])
    if across:
        e = np.array([-math.sin(p0), math.cos(p0), 0.0])
    else:
        e = np.array([math.cos(t0) * math.cos(p0), math.cos(t0) * math.sin(p0), -math.sin(t0)])
    a = np.radians(np.asarray(angles, float))
    D = np.cos(a)[:, None] * b + np.sin(a)[:, None] * e
    th = np.degrees(np.arccos(np.clip(D[:, 2], -1, 1)))
    ph = np.degrees(np.arctan2(D[:, 1], D[:, 0]))
    P = array_factor(s, xy, w, th, ph) * s.element.power(th, ph)
    return np.where(D[:, 2] >= 0, P, 0.0)


def analyze(s: ArraySpec, theta0: float = 0.0, phi0: float = 0.0, xy: np.ndarray | None = None) -> Beam:
    """Gain, beamwidths, side lobes, grating lobes, EIRP and G/T of the beam at (theta0, phi0)."""
    xy = positions(s) if xy is None else xy
    N = len(xy)
    w = weights(s, xy, theta0, phi0)
    g_lin, directivity, eta_t, pe = gain(s, theta0, phi0, xy)
    scan_loss = -10 * math.log10(max(pe, 1e-30))
    # cuts through the beam: in the scan plane and across it, at the angles from the beam
    t = np.linspace(-90, 90, 3601)
    bw, sll = [], 0.0
    for across in (False, True):
        P = cut(s, xy, w, theta0, phi0, across, t)
        P = P / max(float(P[len(t) // 2]), 1e-300)
        i0 = len(t) // 2
        lo = i0
        while lo > 0 and P[lo] >= 0.5:
            lo -= 1
        hi = i0
        while hi < len(P) - 1 and P[hi] >= 0.5:
            hi += 1
        bw.append(float(t[hi] - t[lo]))
        # highest lobe outside the main beam (beyond its first nulls)
        while lo > 0 and P[lo - 1] < P[lo]:
            lo -= 1
        while hi < len(P) - 1 and P[hi + 1] < P[hi]:
            hi += 1
        side = np.concatenate([P[:lo], P[hi + 1:]])
        if side.size:
            sll = max(sll, float(side.max())) if sll else float(side.max())
    sll = 10 * math.log10(max(sll, 1e-12))
    # EIRP: the power of all elements times the gain; G/T: the loss before the amplifier counts twice (gain
    # and noise temperature, at 290 K)
    eirp = s.p_element_dbm - 30 + 10 * math.log10(N) + 10 * math.log10(g_lin) - s.feed_loss_db
    t_sys = s.t_ant + 290 * (10 ** ((s.nf_db + s.feed_loss_db) / 10) - 1)
    g_t = 10 * math.log10(g_lin) - s.feed_loss_db - 10 * math.log10(t_sys)
    return Beam(theta0, phi0, 10 * math.log10(g_lin), 10 * math.log10(directivity), eta_t, scan_loss,
                (bw[0], bw[1]), sll, grating_lobes(s, theta0, phi0), eirp, g_t)


def element_table(s: ArraySpec, beams: list[tuple[float, float]], xy: np.ndarray | None = None) -> str:
    """CSV of the elements: number, x, y (mm), amplitude (linear and dB) and the phase (deg) of every beam, with
    the phase shifter state when the phases are quantized."""
    xy = positions(s) if xy is None else xy
    a = amplitudes(s, xy)
    cols = ["element", "x_mm", "y_mm", "amplitude", "amplitude_dB"]
    data = [np.arange(1, len(xy) + 1), xy[:, 0], xy[:, 1], a, 20 * np.log10(a)]
    for th, ph in beams:
        p = steering_phases(s, xy, th, ph)
        cols.append(f"phase_deg_t{th:g}_p{ph:g}")
        data.append(p)
        if s.bits > 0:
            cols.append(f"state_t{th:g}_p{ph:g}")
            data.append(np.round(p / (360 / 2 ** s.bits)).astype(int) % 2 ** s.bits)
    lines = [",".join(cols)]
    for row in zip(*data):
        lines.append(",".join(f"{int(v)}" if i == 0 or (s.bits > 0 and cols[i].startswith("state")) else f"{v:.4f}"
                              for i, v in enumerate(row)))
    return "\n".join(lines) + "\n"


def element_from_cell(theta: list[float], gamma_e: list[float], gamma_h: list[float] | None = None,
                      efficiency: float = 1.0) -> ElementModel:
    """Element model from a scan sweep of the unit cell: |Gamma| at the scan angles in the two planes."""
    return ElementModel(q=1.0, efficiency=efficiency, theta=list(theta), gamma_e=list(gamma_e),
                        gamma_h=list(gamma_h or []))


def active_gamma(S: np.ndarray, pol: int) -> np.ndarray:
    """|Gamma| of the element driven for the polarization (0 RHCP, 1 LHCP, 2 linear: probe 1 alone) from the
    S-matrices (F, n, n) of the unit cell (ports 1 and 2 the probes)."""
    if pol == 2:
        return np.abs(S[:, 0, 0])
    s = -1 if pol == 0 else 1
    return np.abs(S[:, 0, 0] + s * 1j * S[:, 0, 1])


def scan_data(folder, f_ghz: float, pol: int = 0, setup: str = "Setup1", solution: str = "Sweep") -> ElementModel:
    """Element model from the solved variations of a parametric scan sweep of the unit cell (ScanCheck: the
    variables scan_theta and scan_phi): |Gamma| at f_ghz over theta in the planes phi = 0 and 90 degrees, and
    the element efficiency at broadside (radiated into the Floquet port / accepted power)."""
    import json
    from pathlib import Path

    from ..solver.optimization import split_value
    folder = Path(folder)
    table = json.loads((folder / "table.json").read_text(encoding="utf-8"))
    planes: dict[float, list[tuple[float, float]]] = {}
    eff = None
    for row in table.get("variations", []):
        if row.get("state", {}).get(setup) != "done":
            continue
        v = row.get("variables", {})
        th = split_value(v.get("scan_theta", "0deg"))
        ph = split_value(v.get("scan_phi", "0deg"))
        if th is None or ph is None:
            continue
        th, ph = _deg(*th), _deg(*ph)
        f = folder / "variations" / row["id"] / setup / f"sparams_{solution}.npz"
        if not f.exists():
            continue
        z = np.load(f, allow_pickle=True)
        fr, S = z["freq"] / 1e9, z["S"]
        i = int(np.argmin(np.abs(fr - f_ghz)))
        g = float(active_gamma(S[i:i + 1], pol)[0])
        planes.setdefault(round(ph % 180, 6), []).append((th, g))
        if th == 0 and S.shape[1] >= 4:
            sg = -1 if pol == 0 else 1
            if pol == 2:
                rad = abs(S[i, 2, 0]) ** 2 + abs(S[i, 3, 0]) ** 2
            else:
                rad = (abs(S[i, 2, 0] + sg * 1j * S[i, 2, 1]) ** 2 + abs(S[i, 3, 0] + sg * 1j * S[i, 3, 1]) ** 2) / 2
            acc = 1 - g * g
            eff = float(min(1.0, rad / acc)) if acc > 1e-6 else None
    if not planes:
        raise ValueError(f"No solved scan angles in {folder} (run the parametric setup of the unit cell first)")
    e = sorted(planes.get(0.0, next(iter(planes.values()))))
    h = sorted(planes.get(90.0, []))
    if h and [t for t, _ in h] != [t for t, _ in e]:
        h = [(t, float(np.interp(t, [a for a, _ in h], [b for _, b in h]))) for t, _ in e]
    return ElementModel(q=1.0, efficiency=eff if eff is not None else 1.0, theta=[t for t, _ in e],
                        gamma_e=[g for _, g in e], gamma_h=[g for _, g in h])


def _deg(value: float, unit: str) -> float:
    return math.degrees(value) if unit == "rad" else value


# ================================================================================================
# panel artwork: Gerber X2 + Excellon of the stacked patch panel
# ================================================================================================
@dataclass
class PanelElement:
    """Copper of one element (mm), from the unit cell design: the driven patch, the parasitic patch and the two
    probes (vias from the ground through the substrate to the driven patch)."""
    r1: float                               # driven patch radius
    r2: float                               # parasitic patch radius (0: none)
    xf: float                               # probe offset from the centre (x for probe 1, y for probe 2)
    via: float = 0.3                        # drill diameter of the probe
    antipad: float = 0.9                    # clearance diameter around the probe in the ground plane
    margin: float = 0.0                     # board edge beyond the outermost cell (0: half the spacing)
    # aperture coupled feed (aperture=True): a crossed slot in the ground, two striplines on two layers below, a
    # via fence, ports at the line ends (vias down to the beamformer); the variables of the unit cell
    aperture: bool = False
    ls1: float = 0.0                        # slot 1 (along y) length
    ls2: float = 0.0                        # slot 2 (along x) length
    ws: float = 0.0                         # slot width
    wf1: float = 0.0                        # line 1 width (along x)
    wf2: float = 0.0                        # line 2 width (along y)
    lst1: float = 0.0                       # open stub of line 1 beyond the slot
    lst2: float = 0.0                       # open stub of line 2
    xp: float = 0.0                         # port distance from the centre along the line
    lo: float = 0.0                         # offset of each line from the centre of its slot
    wt1: float = 0.0                        # transformer widths before the ports
    wt2: float = 0.0
    lt: float = 0.0                         # transformer length
    g: float = 0.0                          # via fence: distance from the edges of the lines and slots
    dv: float = 0.0                         # fence via drill


APERTURE_KEYS = ("ls1", "ls2", "ws", "wf1", "wf2", "lst1", "lst2", "xp", "lo", "wt1", "wt2", "lt", "g", "dv")


def panel_element_from_design(design, project=None) -> PanelElement:
    """The element of a unit cell design of the wizard (variables r1, r2, xf, wp; aperture coupled: r1, r2 and the
    slots, lines and fence). The probe is a strip of width wp in the model; a via of diameter wp / 2 has the same
    equivalent radius."""
    ev = design.evaluator(project)
    keys = ("r1", "r2", "xf", "wp") + APERTURE_KEYS
    v = {k: ev.length(design.variables[k]) * 1e3 for k in keys if k in design.variables}
    if "r1" in v and set(APERTURE_KEYS) <= set(v):
        via = round(min(v["wf1"], v["wf2"], 0.3), 3)
        return PanelElement(v["r1"], v.get("r2", 0.0), 0.0, via, round(via + 0.4, 3),
                            aperture=True, **{k: v[k] for k in APERTURE_KEYS})
    if not {"r1", "xf"} <= set(v):
        raise ValueError(f"{design.name} is not a phased array element of the Design Wizard (needs r1, r2, xf)")
    via = max(0.1, round(v.get("wp", 0.6) / 2, 3))
    return PanelElement(v["r1"], v.get("r2", 0.0), v["xf"], via, round(3 * via, 3))


def _rect(x0: float, y0: float, x1: float, y1: float) -> list[tuple[float, float]]:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def aperture_shapes(el: PanelElement) -> dict[str, list]:
    """Copper of the aperture coupled feed of one element at the origin (mm): the slots (cut out of the ground),
    the striplines (line 1 along x on L3, line 2 along y on L4), the fence vias and the port vias, as in the unit
    cell. The fence vias stand on the outline of the feed channel (lines and slots grown by g), about 2.5 drills
    apart."""
    ws, xp, g, lo, lt = el.ws, el.xp, el.g, el.lo, el.lt
    slots = [_rect(-ws / 2, -el.ls1 / 2, ws / 2, el.ls1 / 2), _rect(-el.ls2 / 2, -ws / 2, el.ls2 / 2, ws / 2)]
    # line 1 (L3) along x at y = -lo, line 2 (L4) along y at x = -lo, each with its transformer before the port
    lines = [_rect(-el.lst1, -lo - el.wf1 / 2, xp - lt, -lo + el.wf1 / 2),
             _rect(xp - lt, -lo - el.wt1 / 2, xp, -lo + el.wt1 / 2),
             _rect(-lo - el.wf2 / 2, -el.lst2, -lo + el.wf2 / 2, xp - lt),
             _rect(-lo - el.wt2 / 2, xp - lt, -lo + el.wt2 / 2, xp)]
    boxes = [(-ws / 2 - g, -el.ls1 / 2 - g, ws / 2 + g, el.ls1 / 2 + g),
             (-el.ls2 / 2 - g, -ws / 2 - g, el.ls2 / 2 + g, ws / 2 + g),
             (-el.lst1 - g, -lo - el.wt1 / 2 - g, xp + g, -lo + el.wt1 / 2 + g),
             (-lo - el.wt2 / 2 - g, -el.lst2 - g, -lo + el.wt2 / 2 + g, xp + g)]
    pitch = 2.5 * el.dv
    fence: list[tuple[float, float]] = []
    for x0, y0, x1, y1 in boxes:
        for (ax, ay), (bx, by) in zip([(x0, y0), (x1, y0), (x1, y1), (x0, y1)],
                                      [(x1, y0), (x1, y1), (x0, y1), (x0, y0)]):
            n = max(1, math.ceil(math.hypot(bx - ax, by - ay) / pitch))
            for k in range(n):
                px, py = ax + (bx - ax) * k / n, ay + (by - ay) * k / n
                inside = any(b[0] + el.dv / 2 < px < b[2] - el.dv / 2 and b[1] + el.dv / 2 < py < b[3] - el.dv / 2
                             for b in boxes)
                if not inside and all(math.hypot(px - qx, py - qy) > 0.6 * pitch for qx, qy in fence):
                    fence.append((px, py))
    # the port via sits at the line end, one drill in from it
    ports = [(xp - el.via, -lo), (-lo, xp - el.via)]
    return {"slots": slots, "lines": lines, "fence": fence, "ports": ports}


def _outline(s: ArraySpec, margin: float) -> list[tuple[float, float]]:
    """Board outline (mm, counter-clockwise): the aperture outline grown by margin."""
    if s.outline == 0:
        r = s.size / 2 + margin
        return [(r * math.cos(t), r * math.sin(t)) for t in np.linspace(0, 2 * math.pi, 361)[:-1]]
    if s.outline == 1:
        r = s.size / 2 + margin * 2 / math.sqrt(3)
        return [(r * math.cos(t), r * math.sin(t)) for t in np.radians(np.arange(0, 360, 60))]
    a, b = s.size / 2 + margin, s.height / 2 + margin
    return [(-a, -b), (a, -b), (a, b), (-a, b)]


def panel_gerbers(s: ArraySpec, el: PanelElement, name: str = "Panel", xy: np.ndarray | None = None
                  ) -> dict[str, str]:
    """Gerber X2 and Excellon files of the panel (file name -> text), all in one frame (the aperture centre at
    the origin, seen from the top, mm):

      Antenna board: L1 driven patches, L2 ground plane with the clearances around the probes, the probe
      drills (plated, L1 to L2) and the outline.
      Parasitic board: the parasitic patches (a thin laminate face down on the foam spacer) and its outline.

    The beamformer below the ground plane (the probe vias continue into it) is not part of the antenna."""
    from datetime import datetime, timezone
    xy = positions(s) if xy is None else xy
    margin = el.margin or s.spacing / 2
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    try:
        from importlib.metadata import version
        ver = version("hertzon")
    except Exception:  # noqa: BLE001
        ver = "dev"

    def c(v: float) -> str:
        return str(round(v * 1e6))                  # FSLAX46Y46, mm

    def header(func: str, polarity: str = "Positive") -> list[str]:
        return [f"G04 Hertzon phased array panel {name}*", f"%TF.GenerationSoftware,Hertzon,Hertzon,{ver}*%",
                f"%TF.CreationDate,{now}*%", f"%TF.SameCoordinates,{name}*%", f"%TF.FileFunction,{func}*%",
                f"%TF.FilePolarity,{polarity}*%", "%FSLAX46Y46*%", "%MOMM*%", "%LPD*%", "G01*", "G75*"]

    def region(pts) -> list[str]:
        out = ["G36*", f"X{c(pts[0][0])}Y{c(pts[0][1])}D02*"]
        out += [f"X{c(x)}Y{c(y)}D01*" for x, y in pts[1:]]
        out += [f"X{c(pts[0][0])}Y{c(pts[0][1])}D01*", "G37*"]
        return out

    def flashes(diam: float, pts, func: str, code: int = 10) -> list[str]:
        return [f"%TA.AperFunction,{func}*%", f"%ADD{code}C,{diam:.4f}*%", "%TD*%", f"D{code}*"] + \
            [f"X{c(x)}Y{c(y)}D03*" for x, y in pts]

    out = _outline(s, margin)
    if el.aperture:
        return _aperture_gerbers(s, el, name, xy, out, header, region, flashes, c, ver, now)
    probes = np.concatenate([xy + [el.xf, 0.0], xy + [0.0, el.xf]])
    files = {}
    l1 = header("Copper,L1,Top") + flashes(2 * el.r1, xy, "Conductor") + ["M02*"]
    files[f"{name}-Antenna-F_Cu.gbr"] = "\n".join(l1) + "\n"
    gnd = header("Copper,L2,Bot") + ["%TA.AperFunction,Conductor*%"] + region(out) + ["%LPC*%"] + \
        flashes(el.antipad, probes, "AntiPad", 11) + ["M02*"]
    files[f"{name}-Antenna-B_Cu.gbr"] = "\n".join(gnd) + "\n"
    prof = header("Profile,NP") + ["%TA.AperFunction,Profile*%", "%ADD12C,0.1000*%", "D12*",
                                   f"X{c(out[0][0])}Y{c(out[0][1])}D02*"] + \
        [f"X{c(x)}Y{c(y)}D01*" for x, y in out[1:] + out[:1]] + ["M02*"]
    files[f"{name}-Antenna-Edge_Cuts.gbr"] = "\n".join(prof) + "\n"
    drl = ["M48", f"; DRILL file of Hertzon phased array panel {name}", "; FORMAT={-:-/ absolute / metric / decimal}",
           f"; #@! TF.GenerationSoftware,Hertzon,Hertzon,{ver}", f"; #@! TF.CreationDate,{now}",
           f"; #@! TF.SameCoordinates,{name}", "; #@! TF.FileFunction,Plated,1,2,PTH", "; #@! TF.FilePolarity,Positive",
           "FMAT,2", "METRIC", "G90", ";TYPE=PLATED", "; #@! TA.AperFunction,Plated,PTH,ViaDrill",
           f"T1C{el.via:.4f}", "%", "G05", "T1"] + [f"X{x:.4f}Y{y:.4f}" for x, y in probes] + ["M30"]
    files[f"{name}-Antenna-PTH.drl"] = "\n".join(drl) + "\n"
    if el.r2 > 0:
        # the parasitic board lies face down: its copper is on its bottom side, seen from the top as drawn here
        l3 = header("Copper,L2,Bot") + flashes(2 * el.r2, xy, "Conductor") + ["M02*"]
        files[f"{name}-Parasitic-B_Cu.gbr"] = "\n".join(l3) + "\n"
        files[f"{name}-Parasitic-Edge_Cuts.gbr"] = files[f"{name}-Antenna-Edge_Cuts.gbr"]
    return files


def _aperture_gerbers(s, el, name, xy, out, header, region, flashes, c, ver, now) -> dict[str, str]:
    """Panel of the aperture coupled element: one five layer board (L1 driven patches, L2 ground with the crossed
    slots, L3 line 1, L4 line 2, L5 ground under the striplines with the clearances of the port vias), the fence
    vias L2 to L5 around the feed channels, the port vias from L3 and L4 down (through L5 to the beamformer) and
    the parasitic board as with probes."""
    sh = aperture_shapes(el)
    files = {}

    def layer(fn, func, body):
        files[f"{name}-Antenna-{fn}.gbr"] = "\n".join(header(func) + body + ["M02*"]) + "\n"

    def regions(shapes):
        body = []
        for x, y in xy:
            for r in shapes:
                body += region([(x + a, y + b) for a, b in r])
        return body

    layer("L1_Cu", "Copper,L1,Top", flashes(2 * el.r1, xy, "Conductor"))
    layer("L2_Cu", "Copper,L2,Inr", ["%TA.AperFunction,Conductor*%"] + region(out) + ["%LPC*%"] + regions(sh["slots"]))
    layer("L3_Cu", "Copper,L3,Inr", ["%TA.AperFunction,Conductor*%"] + regions(sh["lines"][:2]))
    layer("L4_Cu", "Copper,L4,Inr", ["%TA.AperFunction,Conductor*%"] + regions(sh["lines"][2:]))
    p1 = np.array([(x + sh["ports"][0][0], y + sh["ports"][0][1]) for x, y in xy])
    p2 = np.array([(x + sh["ports"][1][0], y + sh["ports"][1][1]) for x, y in xy])
    fence = np.array([(x + a, y + b) for x, y in xy for a, b in sh["fence"]])
    layer("L5_Cu", "Copper,L5,Bot", ["%TA.AperFunction,Conductor*%"] + region(out) + ["%LPC*%"] +
          flashes(el.antipad, np.concatenate([p1, p2]), "AntiPad", 11))
    prof = header("Profile,NP") + ["%TA.AperFunction,Profile*%", "%ADD12C,0.1000*%", "D12*",
                                   f"X{c(out[0][0])}Y{c(out[0][1])}D02*"] + \
        [f"X{c(x)}Y{c(y)}D01*" for x, y in out[1:] + out[:1]] + ["M02*"]
    files[f"{name}-Antenna-Edge_Cuts.gbr"] = "\n".join(prof) + "\n"

    def drill(fn, span, func, diam, pts):
        d = ["M48", f"; DRILL file of Hertzon phased array panel {name}",
             "; FORMAT={-:-/ absolute / metric / decimal}", f"; #@! TF.GenerationSoftware,Hertzon,Hertzon,{ver}",
             f"; #@! TF.CreationDate,{now}", f"; #@! TF.SameCoordinates,{name}",
             f"; #@! TF.FileFunction,Plated,{span},{func}", "; #@! TF.FilePolarity,Positive", "FMAT,2", "METRIC",
             "G90", ";TYPE=PLATED", f"; #@! TA.AperFunction,Plated,{func},ViaDrill", f"T1C{diam:.4f}", "%", "G05",
             "T1"] + [f"X{x:.4f}Y{y:.4f}" for x, y in pts] + ["M30"]
        files[f"{name}-Antenna-{fn}.drl"] = "\n".join(d) + "\n"
    drill("Fence-L2-L5", "2,5", "Blind", el.dv, fence)
    drill("Feed1-L3-L5", "3,5", "Blind", el.via, p1)
    drill("Feed2-L4-L5", "4,5", "Blind", el.via, p2)
    if el.r2 > 0:
        files[f"{name}-Parasitic-B_Cu.gbr"] = "\n".join(header("Copper,L2,Bot") + flashes(2 * el.r2, xy, "Conductor")
                                                       + ["M02*"]) + "\n"
        files[f"{name}-Parasitic-Edge_Cuts.gbr"] = files[f"{name}-Antenna-Edge_Cuts.gbr"]
    return files
