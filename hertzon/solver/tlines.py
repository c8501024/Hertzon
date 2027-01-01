"""Transmission line models of the circuit elements: characteristic impedance and propagation constant.

Every function returns (Z0, gamma) at the frequency f (Hz): Z0 in ohm (complex where the line is lossy only
through gamma), gamma = alpha + j beta in 1/m. All lengths are in metres.

Microstrip: static Z0 and effective permittivity after Hammerstad and Jensen (1980) with the strip thickness
correction, over frequency after Kirschning and Jansen (1982) for the effective permittivity and after Jansen and
Kirschning (1983) for Z0. Coupled microstrip: even and odd mode after Kirschning and Jansen (1984), static and
over frequency.
Coplanar waveguide: conformal mapping (Ghione and Naldi 1987), dispersion after Frankel. Stripline: Wheeler
(1978), without thickness the exact result of Cohn. Coaxial line: exact. Thick metal adds the capacitance of the
side walls of the gaps (gap_walls). The conductor loss of the planar lines is Wheeler's incremental inductance
rule (1942) with smooth metal, the dielectric loss comes from the loss tangent. The formulas are compared with a
2D field solution in tests/test_line_formulas.py, sources and accuracy are listed in docs/LINE_FORMULAS.md.
Microstrip T junction: equivalent circuit after Hammerstad (1981): reference plane shifts on the three arms,
transformers on the main arms and a shunt susceptance at the junction. Corner and 50 % mitered bend after
Kirschning, Jansen and Koster (1983), impedance step, gap (with the open end capacitance after Kirschning and
Jansen) and cross junction from the closed forms collected in the Qucs technical documentation."""
from __future__ import annotations

import math
from functools import lru_cache

import numpy as np

C0 = 299792458.0
MU0 = 4e-7 * math.pi
EPS0 = 1.0 / (MU0 * C0 ** 2)
ETA0 = MU0 * C0
T_LOSS = 1e-6               # least metal thickness of the conductor loss (m), see loss_factor


def surface_resistance(f: float, cond: float) -> float:
    if cond <= 0 or f <= 0:
        return 0.0
    return math.sqrt(math.pi * f * MU0 / cond)


def roughness_factor(f: float, cond: float, rq: float) -> float:
    """Surface resistance of rough over smooth metal after Hammerstad and Jensen, as in the 3D solver. rq: RMS
    roughness. A fit to Morgan's calculations; it never exceeds 2."""
    if cond <= 0 or f <= 0 or rq <= 0:
        return 1.0
    return 1 + 2 / math.pi * math.atan(1.4 * rq * rq * math.pi * f * MU0 * cond)


def loss_conductivity(f: float, cond: float, rq: float) -> float:
    """Conductivity of the smooth metal with the loss of the rough one: every conductor loss is proportional to Rs, and
    Rs to 1/sqrt(cond)."""
    return cond / roughness_factor(f, cond, rq) ** 2


def huray_factor(f: float, cond: float, radius: float, ratio: float, mur: float = 1.0) -> complex:
    """Causal Huray factor Hc of rough metal at f (Hz), time convention e^{+jwt}: Z_rough = Hc Z_smooth. The 3D solver
    (edge_loss), the circuits and the line calculator use this one.

        Hc = 1 + 1.5 SR / (1 + (j 2 w / w0)^(-1/2))        w0 = 2 / (a^2 mu sigma)

    radius: a (m) of the spherical nodules on the metal; ratio: SR = 4 pi a^2 N / A, the surface of the N nodules on
    a flat area A relative to it (Hall-Huray surface ratio). J. E. Bracken, "A Causal Huray Model for Surface
    Roughness", DesignCon 2012. The loss, Re(Hc (1 + j)), is that of the real Huray factor
    1 + 1.5 SR / (1 + delta / a + delta^2 / (2 a^2)), and the reactance is the one that belongs to it."""
    if cond <= 0 or f <= 0 or radius <= 0 or ratio <= 0:
        return 1 + 0j
    x = 2 * math.pi * f * radius ** 2 * MU0 * mur * cond           # 2 w / w0 = 2 (a / delta)^2
    return complex(1 + 1.5 * ratio / (1 + (1j * x) ** -0.5))


def rough_surface(f: float, cond: float, rq: float = 0.0, huray: tuple[float, float] | None = None) \
        -> tuple[float, float]:
    """(loss, added reactance) of rough metal, both over the surface resistance Rs of smooth metal. huray: (nodule
    radius in m, surface ratio), else Hammerstad-Jensen with the RMS roughness rq, which knows the loss only. The line
    models leave out the reactance of smooth metal, also Rs; so does this."""
    if huray is None:
        return roughness_factor(f, cond, rq), 0.0
    z = huray_factor(f, cond, *huray) * (1 + 1j)
    return z.real, z.imag - 1


def rough_line(line, f: float, cond: float, rq: float = 0.0, huray: tuple[float, float] | None = None):
    """(Z0, gamma) of a line with rough metal, or a tuple of them for several modes. line(cond): the same of the line
    with smooth metal of a conductivity.

    Hammerstad-Jensen only raises the loss. The Huray model also adds the inductance that belongs to it: the current
    that meets the resistance R = loss Rs r per metre meets the reactance X = added Rs r, in series with w L = Z0 beta
    of the line. L grows by s^2 = 1 + X / (w L), so beta and Z0 grow by s, the attenuation of the metal, R / (2 Z0),
    falls by s and that of the dielectric grows by s."""
    if huray is None or cond <= 0 or f <= 0:
        return line(loss_conductivity(f, cond, rq))
    loss, added = rough_surface(f, cond, huray=huray)
    rough, lossless = line(cond / loss ** 2), line(0.0)

    def mode(z0, g, g0):
        ac = g.real - g0.real
        s = math.sqrt(1 + 2 * ac * added / loss / g.imag)          # R = 2 Z0 ac
        return z0 * s, complex(ac / s + g0.real * s, g.imag * s)
    if isinstance(rough[0], tuple):
        return tuple(mode(*a, b[1]) for a, b in zip(rough, lossless))
    return mode(*rough, lossless[1])


# ---- thick metal: conductor loss and side walls ---------------------------------------------------------
def loss_factor(z_air, t: float, w: float) -> float:
    """Resistance per metre of a line over the surface resistance (1/m), by Wheeler's incremental inductance rule:
    the derivative of the external inductance with respect to the metal surfaces. It knows how the current crowds at
    the edges and that it also flows in the ground planes, unlike Rs / W. ``z_air(n, t)``: impedance of the air
    filled line of metal thickness t with every metal surface moved n into the metal; w: width of the strip. The
    factor depends on the cross-section only. The current of an infinitely thin edge has no finite loss, so thinner
    metal is taken as 1 um thick (about the skin depth of copper at 5 GHz)."""
    t = max(t, T_LOSS)
    n = 1e-3 * min(t, w)
    return max((z_air(n, t) - z_air(0.0, t)) / (n * ETA0), 0.0)


def gap_walls(x: float) -> float:
    """Capacitance per metre, over eps0, that the metal thickness t adds to a gap s between two wide coplanar plates
    in air, x = t / s: the plate capacitor t / s of the side walls and the field at their corners. A fit to the exact
    conformal mapping (within 1.5 %); the textbook value 1.4 t / s is right for thin metal (t / s about 0.05)."""
    return x + 0.04156 * (1 - (1 + 4.948 * x ** 0.8395) ** -1.803) if x > 0 else 0.0


# ---- microstrip ---------------------------------------------------------------------------------------
def _z01(u: float) -> float:
    """Impedance of a zero-thickness strip of width ratio u in air (Hammerstad-Jensen)."""
    fu = 6 + (2 * math.pi - 6) * math.exp(-((30.666 / u) ** 0.7528))
    return ETA0 / (2 * math.pi) * math.log(fu / u + math.sqrt(1 + 4 / u ** 2))


def _eeff0(u: float, er: float) -> float:
    a = 1 + math.log((u ** 4 + (u / 52) ** 2) / (u ** 4 + 0.432)) / 49 + math.log(1 + (u / 18.1) ** 3) / 18.7
    b = 0.564 * ((er - 0.9) / (er + 3)) ** 0.053
    return (er + 1) / 2 + (er - 1) / 2 * (1 + 10 / u) ** (-a * b)


@lru_cache(maxsize=4096)
def microstrip_static(w: float, h: float, t: float, er: float) -> tuple[float, float]:
    """(Z0, effective permittivity) at low frequency, with the strip thickness t."""
    u = w / h
    if t > 0:
        tn = t / h
        du1 = tn / math.pi * math.log(1 + 4 * math.e / (tn * (1 / math.tanh(math.sqrt(6.517 * u))) ** 2))
        dur = 0.5 * (1 + 1 / math.cosh(math.sqrt(max(er - 1, 0.0)))) * du1
    else:
        du1 = dur = 0.0
    u1, ur = u + du1, u + dur
    ee = _eeff0(ur, er)
    z0 = _z01(ur) / math.sqrt(ee)
    ee = ee * (_z01(u1) / _z01(ur)) ** 2
    return z0, ee


@lru_cache(maxsize=4096)
def _microstrip_r(w: float, h: float, t: float) -> float:
    return loss_factor(lambda n, tm: microstrip_static(w - 2 * n, h + 2 * n, tm - 2 * n, 1.0)[0], t, w)


def microstrip_loss(rs: float, z0: float, w: float, h: float, t: float) -> float:
    """Conductor attenuation (Np/m) of a microstrip line of impedance z0 with the surface resistance rs."""
    return rs * _microstrip_r(w, h, t) / (2 * z0) if rs else 0.0


def microstrip_eeff(f: float, w: float, h: float, er: float, ee0: float) -> float:
    """Effective permittivity over frequency (Kirschning-Jansen)."""
    u = w / h
    fn = f * 1e-9 * h * 1e3                       # GHz * mm
    p1 = 0.27488 + (0.6315 + 0.525 / (1 + 0.0157 * fn) ** 20) * u - 0.065683 * math.exp(-8.7513 * u)
    p2 = 0.33622 * (1 - math.exp(-0.03442 * er))
    p3 = 0.0363 * math.exp(-4.6 * u) * (1 - math.exp(-((fn / 38.7) ** 4.97)))
    p4 = 1 + 2.751 * (1 - math.exp(-((er / 15.916) ** 8)))
    p = p1 * p2 * ((0.1844 + p3 * p4) * fn) ** 1.5763
    return er - (er - ee0) / (1 + p)


def _f_dispersion(f: float, h: float, er: float) -> float:
    """Frequency at which the impedance dispersion is taken: the formulas hold up to a height of 0.1 free space
    wavelengths, and above the cutoff of the first TE mode of the substrate the impedance has no meaning. From there
    on the impedance stays."""
    return min(f, 0.1 * C0 / h, C0 / (4 * h * math.sqrt(er - 1))) if er > 1 else f


def _z_dispersion(fn: float, u: float, er: float, ee0: float, ee: float) -> tuple[float, float, float]:
    """(Z0(f) / Z0(0), exponent R17, exponent R8 - 1) of microstrip after Jansen and Kirschning (1983); fn in GHz mm,
    effective permittivities at low frequency (ee0) and at f (ee). For h up to 0.1 free space wavelengths, W/h from
    0.1 to 10 and permittivities up to 18."""
    r4 = 0.016 + (0.0514 * er) ** 4.524
    r5 = (fn / 28.843) ** 12
    x6 = (er - 1) ** 6
    r7 = 1.206 - 0.3144 * math.exp(-0.03891 * er ** 1.4) * (1 - math.exp(-0.267 * u ** 7))
    r8 = 1.275 * (1 - math.exp(-0.004625 * 4.766 * math.exp(-3.228 * u ** 0.641) * er ** 1.674
                               * (fn / 18.365) ** 2.745))
    r9 = (5.086 * r4 * r5 / (0.3838 + 0.386 * r4) * math.exp(-22.2 * u ** 1.92) / (1 + 1.2992 * r5)
          * x6 / (1 + 10 * x6))
    r11 = (fn / 19.47) ** 6
    r11 /= 1 + 0.0962 * r11
    r12 = 1 / (1 + 0.00245 * u * u)
    r15 = 0.707 * (0.00044 * er ** 2.136 + 0.0184) * (fn / 12.3) ** 1.097
    r16 = 1 + 0.0503 * er * er * r11 * (1 - math.exp(-((u / 15) ** 6)))
    r17 = r7 * (1 - 1.1241 * r12 / r16 * math.exp(-0.026 * fn ** 1.15656 - r15))
    low = (0.9408 - r9) * ee0 ** (1 + r8) - 0.9603
    # a line almost in air has no dispersion, and the formula no value there
    return ((0.9408 * ee ** (1 + r8) - 0.9603) / low) ** r17 if low > 0.02 else 1.0, r17, r8


@lru_cache(maxsize=8192)     # pure: a circuit analysis asks for the same values many times
def microstrip(f: float, w: float, h: float, t: float, er: float, tand: float, cond: float):
    z0s, ee0 = microstrip_static(w, h, t, er)
    ee = microstrip_eeff(f, w, h, er, ee0)
    fz = _f_dispersion(f, h, er)
    ez = ee if fz == f else microstrip_eeff(fz, w, h, er, ee0)
    z0 = z0s * _z_dispersion(fz * h * 1e-6, w / h, er, ee0, ez)[0]
    beta = 2 * math.pi * f * math.sqrt(ee) / C0
    ad = math.pi * f / C0 * er * (ee - 1) / (math.sqrt(ee) * (er - 1)) * tand if er > 1 else 0.0
    ac = microstrip_loss(surface_resistance(f, cond), z0s, w, h, t)
    return z0, complex(ad + ac, beta)


def via_inductance(w: float, h: float) -> float:
    """Inductance of the via that shorts a line to the ground plane in a 3D layout: a wall of the line width w
    through the substrate of height h, a flat strip over the ground plane (strip of length 2h with its image,
    half of its partial self inductance)."""
    if w <= 0 or h <= 0:
        return 0.0
    return max(MU0 * h / (2 * math.pi) * (math.log(4 * h / w) + 0.5 + 0.11175 * w / h), 0.0)


def _partial(length: float, r: float) -> float:
    """Partial inductance of a straight round conductor of the given length and radius r, or the partial
    mutual inductance of two parallel ones at the distance r (Ruehli)."""
    x = length / r
    return MU0 * length / (2 * math.pi) * (math.log(x + math.sqrt(1 + x * x)) - math.sqrt(1 + 1 / (x * x)) + 1 / x)


def via_array(d: float, h: float, n: int = 1, pitch: float = 0.0, cond: float = 5.8e7,
              f: float = 0.0) -> tuple[float, float]:
    """(Inductance, resistance) of n round vias of diameter d in a row at the distance pitch, from the top of
    a substrate of height h to the ground plane, in parallel. Each via with its image in the ground plane is a
    conductor of length 2h; the via is half of it. The mutual inductance between the vias is included; the
    resistance is that of the barrel surface at frequency f (skin effect)."""
    if d <= 0 or h <= 0 or n < 1:
        return 0.0, 0.0
    r = d / 2
    m = np.zeros((n, n))
    for i in range(n):
        for j in range(n):
            m[i, j] = _partial(2 * h, r) if i == j else _partial(2 * h, max(abs(i - j) * pitch, d))
    lv = 0.5 * float(m.sum()) / (n * n)
    rv = surface_resistance(f, cond) * h / (math.pi * d) / n
    return lv, rv


def shorted_line_y(z0: complex, gl: complex, zl: complex) -> complex:
    """Input admittance of a line of propagation gamma*length gl ending in the impedance zl to ground."""
    th = np.tanh(_regular(gl))
    return (z0 + zl * th) / (z0 * (zl + z0 * th))


def open_end_extension(w: float, h: float, t: float, er: float) -> float:
    """Length extension of an open microstrip end (Hammerstad)."""
    _, ee = microstrip_static(w, h, t, er)
    u = w / h
    return 0.412 * h * (ee + 0.3) * (u + 0.264) / ((ee - 0.258) * (u + 0.8))


def _coupled_thin(w: float, s: float, h: float, er: float) -> tuple[tuple[float, float], tuple[float, float]]:
    """((Z0e, eeff_e), (Z0o, eeff_o)) of symmetric coupled strips without thickness at low frequency (Kirschning-
    Jansen 1984), for W/h and S/h from 0.1 to 10."""
    u, g = w / h, min(max(s / h, 0.01), 50.0)
    z0, e0 = microstrip_static(w, h, 0.0, er)
    # effective permittivities
    v = u * (20 + g * g) / (10 + g * g) + g * math.exp(-g)
    ee = _eeff0(v, er)
    ao = 0.7287 * (e0 - (er + 1) / 2) * (1 - math.exp(-0.179 * u))
    bo = 0.747 * er / (0.15 + er)
    co = bo - (bo - 0.207) * math.exp(-0.414 * u)
    do = 0.593 + 0.694 * math.exp(-0.562 * u)
    eo = ((er + 1) / 2 + ao - e0) * math.exp(-co * g ** do) + e0
    # impedances
    q1 = 0.8695 * u ** 0.194
    q2 = 1 + 0.7519 * g + 0.189 * g ** 2.31
    q3 = 0.1975 + (16.6 + (8.4 / g) ** 6) ** -0.387 + math.log(g ** 10 / (1 + (g / 3.4) ** 10)) / 241
    q4 = 2 * q1 / q2 / (math.exp(-g) * u ** q3 + (2 - math.exp(-g)) * u ** -q3)
    q5 = 1.794 + 1.14 * math.log(1 + 0.638 / (g + 0.517 * g ** 2.43))
    q6 = 0.2305 + math.log(g ** 10 / (1 + (g / 5.8) ** 10)) / 281.3 + math.log(1 + 0.598 * g ** 1.154) / 5.1
    q7 = (10 + 190 * g * g) / (1 + 82.3 * g ** 3)
    q8 = math.exp(-6.5 - 0.95 * math.log(g) - (g / 0.15) ** 5)
    q9 = math.log(q7) * (q8 + 1 / 16.5)
    q10 = q4 - q5 / q2 * math.exp(math.log(u) * q6 * u ** -q9)
    ze, zo = (z0 * math.sqrt(e0 / e) / (1 - z0 / ETA0 * math.sqrt(e0) * q) for e, q in ((ee, q4), (eo, q10)))
    return (ze, ee), (zo, eo)


def _capacitances(z0: float, ee: float) -> tuple[float, float]:
    """Capacitance per metre with and without the dielectric."""
    return math.sqrt(ee) / (C0 * z0), 1 / (C0 * z0 * math.sqrt(ee))


@lru_cache(maxsize=4096)
def coupled_microstrip_static(w: float, s: float, h: float, t: float, er: float):
    """((Z0e, eeff_e), (Z0o, eeff_o)) of symmetric coupled microstrip at low frequency: Kirschning-Jansen, with what
    the strip thickness t adds to the capacitances. The outer edge of a strip gains as much as one edge of the single
    strip. The inner edge gains the same for a wide gap; in a narrow one it has hardly any field in the even mode
    (the square of its share of the fringing capacitance), and the side walls of the gap in the odd mode. A strip
    wider than 10 h adds what it adds to a single line."""
    known = min(w, 10 * h)
    thin = _coupled_thin(known, s, h, er)
    if t <= 0 and w == known:
        return thin
    c0, c0_air = _capacitances(*microstrip_static(w, h, 0.0, er))
    c1, c1_air = _capacitances(*microstrip_static(w, h, t, er)) if t > 0 else (c0, c0_air)
    ck, ck_air = _capacitances(*microstrip_static(known, h, 0.0, er)) if w > known else (c0, c0_air)
    edge, edge_air = (c1 - c0) / 2, (c1_air - c0_air) / 2
    plate = EPS0 * known / h
    share = min(max((_capacitances(*thin[0])[1] - plate) / ((ck_air - plate) / 2) - 1, 0.0), 1.0)
    walls = 2 * EPS0 * gap_walls(t / s)              # to the electric wall in the middle of the gap
    out = []
    for mode, inner, inner_air in ((thin[0], share ** 2 * edge, share ** 2 * edge_air),
                                   (thin[1], math.hypot(edge, walls), math.hypot(edge_air, walls))):
        c, c_air = _capacitances(*mode)
        c, c_air = c + c0 - ck + edge + inner, c_air + c0_air - ck_air + edge_air + inner_air
        out.append((1 / (C0 * math.sqrt(c * c_air)), c / c_air))
    return out[0], out[1]


@lru_cache(maxsize=4096)
def _coupled_r(w: float, s: float, h: float, t: float) -> tuple[float, float]:
    return tuple(loss_factor(lambda n, tm: coupled_microstrip_static(
        w - 2 * n, s + 2 * n, h + 2 * n, tm - 2 * n, 1.0)[mode][0], t, w) for mode in (0, 1))


def coupled_microstrip_loss(rs: float, z0: float, w: float, s: float, h: float, t: float, odd: bool) -> float:
    """Conductor attenuation (Np/m) of the even or odd mode of impedance z0 with the surface resistance rs."""
    return rs * _coupled_r(w, s, h, t)[odd] / (2 * z0) if rs else 0.0


def coupled_microstrip_eeff(f: float, w: float, s: float, h: float, er: float, ee_e: float,
                            ee_o: float) -> tuple[float, float]:
    """Even and odd effective permittivity over frequency (Kirschning-Jansen 1984) from the static ones."""
    u, g = w / h, min(max(s / h, 0.01), 50.0)
    fn = f * 1e-9 * h * 1e3                       # GHz * mm
    p1 = 0.27488 + (0.6315 + 0.525 / (1 + 0.0157 * fn) ** 20) * u - 0.065683 * math.exp(-8.7513 * u)
    p2 = 0.33622 * (1 - math.exp(-0.03442 * er))
    p3 = 0.0363 * math.exp(-4.6 * u) * (1 - math.exp(-((fn / 38.7) ** 4.97)))
    p4 = 1 + 2.751 * (1 - math.exp(-((er / 15.916) ** 8)))
    p5 = 0.334 * math.exp(-3.3 * (er / 15) ** 3) + 0.746
    p6 = p5 * math.exp(-((fn / 18) ** 0.368))
    p7 = 1 + 4.069 * p6 * g ** 0.479 * math.exp(-1.347 * g ** 0.595 - 0.17 * g ** 2.5)
    fe = p1 * p2 * ((p3 * p4 + 0.1844 * p7) * fn) ** 1.5763
    p8 = 0.7168 * (1 + 1.076 / (1 + 0.0576 * (er - 1)))
    p9 = p8 - 0.7913 * (1 - math.exp(-((fn / 20) ** 1.424))) * math.atan(2.481 * (er / 8) ** 0.946)
    p10 = 0.242 * (er - 1) ** 0.55
    p11 = 0.6366 * (math.exp(-0.3401 * fn) - 1) * math.atan(1.263 * (u / 3) ** 1.629)
    p12 = p9 + (1 - p9) / (1 + 1.183 * u ** 1.376)
    p13 = 1.695 * p10 / (0.414 + 1.605 * p10)
    p14 = 0.8928 + 0.1072 * (1 - math.exp(-0.42 * (fn / 20) ** 3.215))
    p15 = abs(1 - 0.8928 * (1 + p11) * math.exp(-p13 * g ** 1.092) * p12 / p14)
    fo = p1 * p2 * ((p3 * p4 + 0.1844) * fn * p15) ** 1.5763
    return er - (er - ee_e) / (1 + fe), er - (er - ee_o) / (1 + fo)


def coupled_microstrip_z(f: float, w: float, s: float, h: float, t: float, er: float) -> tuple[float, float]:
    """Even and odd impedance over frequency (Kirschning-Jansen 1984) from the static ones and the dispersion of the
    single line."""
    (ze0, ee_e0), (zo0, ee_o0) = coupled_microstrip_static(w, s, h, t, er)
    if er <= 1:
        return ze0, zo0
    f = _f_dispersion(f, h, er)
    ee_o = coupled_microstrip_eeff(f, w, s, h, er, ee_e0, ee_o0)[1]
    u, g, x = w / h, min(max(s / h, 0.01), 50.0), er - 1
    fn = f * h * 1e-6                             # GHz * mm
    z1, e10 = microstrip_static(w, h, t, er)
    e1 = microstrip_eeff(f, w, h, er, e10)
    ratio, r17, r8 = _z_dispersion(fn, u, er, e10, e1)
    # even mode
    q11 = 0.893 * (1 - 0.3 / (1 + 0.7 * x))
    q12 = 2.121 * (fn / 20) ** 4.91 / (1 + q11 * (fn / 20) ** 4.91) * math.exp(-2.87 * g) * g ** 0.902
    q13 = 1 + 0.038 * (er / 8) ** 5.1
    q14 = 1 + 1.203 * (er / 15) ** 4 / (1 + (er / 15) ** 4)
    q15 = 1.887 * math.exp(-1.5 * g ** 0.84) * g ** q14 / (
        1 + 0.41 * (fn / 15) ** 3 * u ** (2 / q13) / (0.125 + u ** (1.626 / q13)))
    q16 = (1 + 9 / (1 + 0.403 * x * x)) * q15
    q17 = 0.394 * (1 - math.exp(-1.47 * (u / 7) ** 0.672)) * (1 - math.exp(-4.25 * (fn / 20) ** 1.87))
    q18 = 0.61 * (1 - math.exp(-2.13 * (u / 8) ** 1.593)) / (1 + 6.544 * g ** 4.17)
    q19 = 0.21 * g ** 4 / ((1 + 0.18 * g ** 4.9) * (1 + 0.1 * u * u) * (1 + (fn / 24) ** 3))
    q20 = (0.09 + 1 / (1 + 0.1 * x ** 2.7)) * q19
    q21 = abs(1 - 42.54 * g ** 0.133 * math.exp(-0.812 * g) * u ** 2.5 / (1 + 0.033 * u ** 2.5))
    re = (fn / 28.843) ** 12
    qe = 0.016 + (0.0514 * er * q21) ** 4.524
    de = (5.086 * qe * re / (0.3838 + 0.386 * qe) * math.exp(-22.2 * u ** 1.92) / (1 + 1.2992 * re)
          * x ** 6 / (1 + 10 * x ** 6))
    ce = 1 + r8 - q12 + q16 - q17 + q18 + q20
    low = (0.9408 - de) * e10 ** ce - 0.9603
    ze = ze0 * ((0.9408 * e1 ** ce - 0.9603) / low) ** r17 if low > 0.02 else ze0
    # odd mode
    z1 *= ratio
    x12 = (x / 13) ** 12
    q22 = 0.925 * (fn / (30 - 22.2 * x12 / (1 + 3 * x12) - 15.16 / (1 + 0.196 * x * x))) ** 1.536 / (
        1 + 0.3 * (fn / 30) ** 1.536)
    q27 = 0.4 * g ** 0.84 * (1 + 2.5 * x ** 1.5 / (5 + x ** 1.5))
    q23 = 1 + 0.005 * fn * q27 / ((1 + 0.812 * (fn / 15) ** 1.9) * (1 + 0.025 * u * u))
    q28 = 0.149 * x ** 3 / (94.5 + 0.038 * x ** 3)
    q24 = 2.506 * q28 * u ** 0.894 / (3.575 + u ** 0.894) * ((1 + 1.3 * u) * fn / 99.25) ** 4.29
    q25 = 0.3 * fn * fn / (10 + fn * fn) * (1 + 2.333 * x * x / (5 + x * x))
    zo = z1 + (zo0 * (ee_o / ee_o0) ** q22 - z1 * q23) / (1 + q24 + (0.46 * g) ** 2.2 * q25)
    return ze, zo


@lru_cache(maxsize=8192)     # pure: a circuit analysis asks for the same values many times
def coupled_microstrip(f: float, w: float, s: float, h: float, t: float, er: float, tand: float, cond: float):
    """((Z0e, gamma_e), (Z0o, gamma_o)) of symmetric coupled microstrip."""
    rs = surface_resistance(f, cond)
    static = (_, ee_e), (_, ee_o) = coupled_microstrip_static(w, s, h, t, er)
    ees = coupled_microstrip_eeff(f, w, s, h, er, ee_e, ee_o) if er > 1 else (ee_e, ee_o)
    zs = coupled_microstrip_z(f, w, s, h, t, er)
    out = []
    for (z_low, _), z0, ee, r in zip(static, zs, ees, _coupled_r(w, s, h, t) if rs else (0.0, 0.0)):
        beta = 2 * math.pi * f * math.sqrt(ee) / C0
        ad = math.pi * f / C0 * er * (ee - 1) / (math.sqrt(ee) * (er - 1)) * tand if er > 1 else 0.0
        out.append((z0, complex(ad + rs * r / (2 * z_low), beta)))
    return out[0], out[1]


# ---- coplanar waveguide ------------------------------------------------------------------------------
def _kk(k: float) -> float:
    """K(k) / K(k') of the complete elliptic integrals (modulus k)."""
    from scipy.special import ellipk
    k = min(max(k, 1e-12), 1 - 1e-12)
    return float(ellipk(k * k) / ellipk(1 - k * k))


@lru_cache(maxsize=4096)
def cpw_static(w: float, s: float, h: float, t: float, er: float, backed: bool) -> tuple[float, float]:
    """(Z0, effective permittivity) of a coplanar waveguide at low frequency: centre strip w, gaps s, on a
    substrate of height h, with a ground plane under the substrate if backed. Conformal mapping, the gaps filled
    with air. The metal thickness t adds the side walls of the gaps (gap_walls); the field at the edges of a strip
    narrower than its gaps is stronger than between wide plates, by the factor q of the charge at the edges of the
    thin line. The top grounds of a backed line can only add capacitance to the microstrip of the same strip: with
    wide gaps it is that microstrip."""
    k = w / (w + 2 * s)
    r0 = _kk(k)
    side = 0.0
    if t > 0:
        from scipy.special import ellipk
        q = (math.pi / (2 * float(ellipk(1 - k * k)))) ** 2 / k
        d = s * w / (s + w)
        side = q * d / s * gap_walls(t / d)
    x, y = math.pi * w / (4 * h), math.pi * (w + 2 * s) / (4 * h)
    if backed:
        r3 = _kk(math.tanh(x) / math.tanh(y))
        z, e = microstrip_static(w, h, t, er)
        c_ms = ETA0 * math.sqrt(e) / (2 * z)
        c, c_air = max(r0 + er * r3 + side, c_ms), max(r0 + r3 + side, c_ms / e)
    else:
        c_air = 2 * r0 + side
        c = c_air + (er - 1) * _kk(math.sinh(x) / math.sinh(y))
    return ETA0 / (2 * math.sqrt(c * c_air)), c / c_air


@lru_cache(maxsize=4096)
def _cpw_r(w: float, s: float, h: float, t: float, backed: bool) -> float:
    return loss_factor(lambda n, tm: cpw_static(w - 2 * n, s + 2 * n, h + 2 * n, tm - 2 * n, 1.0, backed)[0], t, w)


def cpw_loss(rs: float, z0: float, w: float, s: float, h: float, t: float, backed: bool) -> float:
    """Conductor attenuation (Np/m) of a coplanar waveguide of impedance z0 with the surface resistance rs: strip,
    top grounds and, if backed, the ground plane."""
    return rs * _cpw_r(w, s, h, t, backed) / (2 * z0) if rs else 0.0


def cpw(f: float, w: float, s: float, h: float, t: float, er: float, tand: float, cond: float,
        backed: bool = False):
    """(Z0, gamma) of a coplanar waveguide: dispersion after Frankel, conductor loss by Wheeler's rule."""
    zs, eq = cpw_static(w, s, h, t, er, backed)
    z0, ee = zs, eq
    if f > 0 and er > 1:
        fte = C0 / (4 * h * math.sqrt(er - 1))
        q = math.log10(w / h)
        u = 0.54 - 0.64 * q + 0.015 * q * q
        v = 0.43 - 0.86 * q + 0.54 * q * q
        a = 10 ** (u * math.log10(w / s) + v)
        ee = (math.sqrt(eq) + (math.sqrt(er) - math.sqrt(eq)) / (1 + a * (f / fte) ** -1.8)) ** 2
        z0 = zs * math.sqrt(eq / ee)
    beta = 2 * math.pi * f * math.sqrt(ee) / C0
    ad = math.pi * f / C0 * er * (ee - 1) / (math.sqrt(ee) * (er - 1)) * tand if er > 1 else 0.0
    return z0, complex(ad + cpw_loss(surface_resistance(f, cond), zs, w, s, h, t, backed), beta)


@lru_cache(maxsize=8192)     # pure: a circuit analysis asks for the same values many times
def tee_y(f: float, w1: float, w2: float, w3: float, h: float, t: float, er: float, tand: float,
          cond: float) -> np.ndarray:
    """3x3 Y matrix of a microstrip T junction, pins (main arm 1, main arm 2, branch 3) at the edges of the
    junction: main arms 0.5*w3 from its centre, the branch 0.5*max(w1, w2) (Hammerstad's equivalent circuit)."""
    f = max(f, 1.0)
    arms = []
    for w in (w1, w2, w3):
        z0, g = microstrip(f, w, h, t, er, tand, cond)
        ee = (g.imag * C0 / (2 * math.pi * f)) ** 2
        arms.append((z0, g, ee))
    (za, _, _), (zb, _, _), (z2, _, _) = arms
    d = [ETA0 / math.sqrt(e) * h / z for z, _, e in arms]           # equivalent parallel plate widths
    fp = [0.4e6 * z / h for z, _, _ in arms]                          # Hz, h in m
    lam = [C0 / math.sqrt(e) / f for _, _, e in arms]
    da = 0.055 * d[2] * za / z2 * (1 - 2 * za / z2 * (f / fp[0]) ** 2)
    db = 0.055 * d[2] * zb / z2 * (1 - 2 * zb / z2 * (f / fp[1]) ** 2)
    r = math.sqrt(za * zb) / z2
    q = f * f / (fp[0] * fp[1])
    d2 = math.sqrt(d[0] * d[1]) * (0.5 - r * (0.05 + 0.7 * math.exp(-1.6 * r) + 0.25 * r * q - 0.17 * math.log(r)))
    ta2 = max(1 - math.pi * (f / fp[0]) ** 2 * ((za / z2) ** 2 / 12 + (0.5 - d2 / d[0]) ** 2), 1e-6)
    tb2 = max(1 - math.pi * (f / fp[1]) ** 2 * ((zb / z2) ** 2 / 12 + (0.5 - d2 / d[1]) ** 2), 1e-6)
    bt = 5.5 * math.sqrt(d[0] * d[1] / lam[0] / lam[1]) * (er + 2) / er / z2 / math.sqrt(ta2 * tb2) * \
        math.sqrt(max(da * db, 0.0)) / d[2] * \
        (1 + 0.9 * math.log(r) + 4.5 * r * q - 4.4 * math.exp(-1.3 * r) - 20 * (z2 / ETA0) ** 2)
    if abs(bt) < 1e-15:
        bt = 1e-15
    # the ideal junction: all three arms on one node through the transformers, the susceptance to ground
    v = np.array([1 / math.sqrt(ta2), 1 / math.sqrt(tb2), 1.0])
    zc = np.outer(v, v) / (1j * bt)
    # arm lines (a negative length is a phase shift) between the pins and the junction
    lengths = (0.5 * w3 - da, 0.5 * w3 - db, 0.5 * max(w1, w2) - d2)
    a_, b_, c_, d_ = (np.zeros((3, 3), complex) for _ in range(4))
    for k, ((z, g, _), ln) in enumerate(zip(arms, lengths)):
        gl = _regular(g * ln)
        a_[k, k], b_[k, k] = np.cosh(gl), z * np.sinh(gl)
        c_[k, k], d_[k, k] = np.sinh(gl) / z, np.cosh(gl)
    return (c_ @ zc + d_) @ np.linalg.inv(a_ @ zc + b_)


# ---- stripline and coax -------------------------------------------------------------------------------
def _wheeler_stripline(w: float, b: float, t: float) -> float:
    """Z0 in air of a centred strip of thickness t between two ground planes b apart (Wheeler 1978)."""
    x = min(t / b, 0.9)
    dw = 0.0
    if x > 0:
        m = 2 / (1 + 2 * x / (3 * (1 - x)))
        dw = x / (math.pi * (1 - x)) * (1 - 0.5 * math.log(
            (x / (2 - x)) ** 2 + (0.0796 * x / (w / b + 1.1 * x)) ** m))
    u = 1 / (w / (b * (1 - x)) + dw)                      # (b - t) / effective width
    g = 8 / math.pi * u
    return ETA0 / (4 * math.pi) * math.log(1 + 4 / math.pi * u * (g + math.sqrt(g * g + 6.27)))


@lru_cache(maxsize=4096)
def stripline_static(w: float, b: float, t: float, er: float) -> float:
    """Z0 of a centred strip between two ground planes b apart: the exact result for a strip without thickness
    (Cohn), lowered by the thickness t as in Wheeler's formula."""
    k = math.pi * w / (2 * b)
    thin = ETA0 / (4 * _kk(math.tanh(k)))
    return thin * _wheeler_stripline(w, b, t) / _wheeler_stripline(w, b, 0.0) / math.sqrt(er)


@lru_cache(maxsize=4096)
def _stripline_r(w: float, b: float, t: float) -> float:
    return loss_factor(lambda n, tm: stripline_static(w - 2 * n, b + 2 * n, tm - 2 * n, 1.0), t, w)


def stripline_loss(rs: float, z0: float, w: float, b: float, t: float) -> float:
    """Conductor attenuation (Np/m) of a stripline of impedance z0 with the surface resistance rs."""
    return rs * _stripline_r(w, b, t) / (2 * z0) if rs else 0.0


def stripline(f: float, w: float, b: float, t: float, er: float, tand: float, cond: float):
    z0 = stripline_static(w, b, t, er)
    beta = 2 * math.pi * f * math.sqrt(er) / C0
    ad = math.pi * f * math.sqrt(er) / C0 * tand
    return z0, complex(ad + stripline_loss(surface_resistance(f, cond), z0, w, b, t), beta)


def coax(f: float, di: float, do: float, er: float, tand: float, cond: float):
    eta = ETA0 / math.sqrt(er)
    z0 = eta / (2 * math.pi) * math.log(do / di)
    beta = 2 * math.pi * f * math.sqrt(er) / C0
    ad = math.pi * f * math.sqrt(er) / C0 * tand
    ac = surface_resistance(f, cond) / (2 * eta) * (2 / di + 2 / do) / math.log(do / di)
    return z0, complex(ad + ac, beta)


# ---- microstrip discontinuities ---------------------------------------------------------------------------
def _reduce(y: np.ndarray, keep: int) -> np.ndarray:
    """Kron reduction to the first `keep` nodes."""
    a, b = y[:keep, :keep], y[:keep, keep:]
    c, d = y[keep:, :keep], y[keep:, keep:]
    return a - b @ np.linalg.solve(d, c)


def _tee_net(z1: complex, z2: complex, zs: complex) -> np.ndarray:
    """Y of a T network: z1 from pin 1 and z2 from pin 2 to a node, zs from that node to ground."""
    z = np.array([[z1 + zs, zs], [zs, z2 + zs]], complex)
    return np.linalg.inv(z)


@lru_cache(maxsize=8192)     # pure: a circuit analysis asks for the same values many times
def corner_y(f: float, w: float, h: float, er: float, mitered: bool = False, w2: float | None = None) -> np.ndarray:
    """2x2 Y of a 90 degree microstrip corner (unmitered or 50 % mitered), pins at the edges of the corner
    square: a series inductance on each arm and a shunt capacitance. A corner may join two widths
    (w at pin 1, w2 at pin 2, a w2 by w rectangle): each arm has the inductance of its own width, the
    capacitance is that of a square of the same area (the geometric mean width)."""
    om = 2 * math.pi * max(f, 1.0)

    def lc(wi: float, wc: float) -> tuple[float, float]:
        u, uc = wi / h, wc / h
        if mitered:
            c = wc * ((3.93 * er + 0.62) * uc + (7.6 * er + 3.80)) * 1e-12
            ind = 440 * h * (1 - 1.062 * math.exp(-0.177 * u ** 0.947)) * 1e-9
        else:
            c = wc * ((10.35 * er + 2.5) * uc + (2.6 * er + 5.64)) * 1e-12
            ind = 220 * h * (1 - 1.35 * math.exp(-0.18 * u ** 1.39)) * 1e-9
        return ind, c

    w2 = w if w2 is None else w2
    wc = math.sqrt(w * w2)
    l1, c = lc(w, wc)
    l2, _ = lc(w2, wc)
    # Z11 = jwL + 1/(jwC): the inductance L in each arm
    return _tee_net(1j * om * l1, 1j * om * l2, 1 / (1j * om * max(c, 1e-18)))


def step_y(f: float, w1: float, w2: float, h: float, t: float, er: float, tand: float, cond: float) -> np.ndarray:
    """2x2 Y of a microstrip width step from w1 (pin 1) to w2 (pin 2) at one reference plane."""
    om = 2 * math.pi * max(f, 1.0)
    flip = w1 < w2
    wa, wb = (w2, w1) if flip else (w1, w2)            # the wide side first
    r = wa / wb
    if r < 1 + 1e-6:
        return np.array([[1e9, -1e9], [-1e9, 1e9]], complex)
    lg = math.log10(er)
    cs = max(math.sqrt(wa * wb) * (r * (10.1 * lg + 2.33) - 12.6 * lg - 3.17), 0.0) * 1e-12
    ls = max(h * ((r - 1) * (40.5 + 0.2 * (r - 1)) - 75 * math.log10(r)), 0.0) * 1e-9
    lw = []
    for w in (wa, wb):
        z0, g = microstrip(max(f, 1.0), w, h, t, er, tand, cond)
        lw.append(z0 * g.imag / om)                    # Z0 sqrt(eeff) / c0, inductance per length
    la, lb = (ls * lw[0] / sum(lw), ls * lw[1] / sum(lw))
    za, zb = 1j * om * la + 1e-9, 1j * om * lb + 1e-9
    zs = 1 / (1j * om * cs) if cs > 0 else 1e12
    y = _tee_net(za, zb, zs)
    return y[::-1, ::-1].copy() if flip else y


def open_end_dl(f: float, w: float, h: float, t: float, er: float) -> float:
    """Length extension of an open microstrip end after Kirschning, Jansen and Koster (dispersive eeff)."""
    _, ee0 = microstrip_static(w, h, t, er)
    ee = microstrip_eeff(max(f, 1.0), w, h, er, ee0)
    u = w / h
    q6 = ee ** 0.81
    q7 = u ** 0.8544
    q1 = 0.434907 * (q6 + 0.26) / (q6 - 0.189) * (q7 + 0.236) / (q7 + 0.87)
    q2 = u ** 0.371 / (2.358 * er + 1) + 1
    q3 = math.atan(0.084 * u ** (1.9413 / q2)) * 0.5274 / ee ** 0.9236 + 1
    q4 = 0.0377 * (6 - 5 * math.exp(0.036 * (1 - er))) * math.atan(0.067 * u ** 1.456) + 1
    q5 = 1 - 0.218 * math.exp(-7.5 * u)
    return h * q1 * q3 * q5 / q4


def gap_y(f: float, w1: float, w2: float, s: float, h: float, t: float, er: float, tand: float,
          cond: float) -> np.ndarray:
    """2x2 Y of a gap s between the ends of two microstrip lines (pi network of capacitances)."""
    om = 2 * math.pi * max(f, 1.0)
    flip = w2 < w1
    wa, wb = (w2, w1) if flip else (w1, w2)            # the narrow side first (1 <= wb/wa)
    a, b, sn = wa / h, wb / h, s / h
    q5 = 1.23 / (1 + 0.12 * (b / a - 1) ** 0.9)
    q1 = 0.04598 * (0.03 + a ** q5) * (0.272 + 0.07 * er)
    q2 = 0.107 * (a + 9) * sn ** 3.23 + 2.09 * sn ** 1.05 * (1.5 + 0.3 * a) / (1 + 0.6 * a)
    q3 = math.exp(-0.5978 * (b / a) ** 1.35) - 0.55
    q4 = math.exp(-0.5978 * (a / b) ** 1.35) - 0.55
    cs = 500e-12 * h * math.exp(-1.86 * sn) * q1 * (1 + 4.19 * (1 - math.exp(-0.785 * math.sqrt(1 / a) * b / a)))
    cend = []
    for w in (wa, wb):
        z0, g = microstrip(max(f, 1.0), w, h, t, er, tand, cond)
        cend.append(g.imag / om / z0 * open_end_dl(f, w, h, t, er))    # sqrt(eeff)/(c0 Z0) * dl
    cp1 = cend[0] * (q2 + q3) / (q2 + 1)
    cp2 = cend[1] * (q2 + q4) / (q2 + 1)
    y = 1j * om * np.array([[cp1 + cs, -cs], [-cs, cp2 + cs]], complex)
    return y[::-1, ::-1].copy() if flip else y


def cross_y(f: float, w: tuple, h: float, t: float, er: float, tand: float, cond: float) -> np.ndarray:
    """4x4 Y of a microstrip cross junction, pins 1 and 3 opposite, 2 and 4 opposite, at the edges of the
    crossing (inductances of the arms, a centre inductance and a capacitance at each arm, corrected from the
    er = 9.9 data to the substrate)."""
    om = 2 * math.pi * max(f, 1.0)
    wn = [x / h for x in w]

    def cap(wa_h, wb_h, width):
        x = math.log10(wa_h) * (86.6 * wb_h - 30.9 * math.sqrt(wb_h) + 367) + wb_h ** 3 + 74 * wb_h + 130
        return 1e-12 * width * (0.25 * x * wa_h ** (-1 / 3) - 60 + 1 / (2 * wb_h) - 0.375 * wa_h * (1 - wb_h))

    def ind(wa_h, wb_h):
        yy = 165.6 * wb_h + 31.2 * math.sqrt(wb_h) - 11.8 * wb_h ** 2
        return 1e-9 * h * (yy * wa_h - 32 * wb_h + 3) * wa_h ** -1.5

    def correction(width):
        z99, g99 = microstrip(max(f, 1.0), width, h, t, 9.9, 0.0, 0.0)
        z, g = microstrip(max(f, 1.0), width, h, t, er, 0.0, 0.0)
        return z99 / z * g.imag / g99.imag                 # Z0(9.9)/Z0(er) * sqrt(eeff(er)/eeff(9.9))

    across = [(wn[1] + wn[3]) / 2, (wn[0] + wn[2]) / 2, (wn[1] + wn[3]) / 2, (wn[0] + wn[2]) / 2]
    cs = [max(cap(wn[k], across[k], w[k]) * correction(w[k]), 0.0) for k in range(4)]
    ls = [ind(wn[k], across[k]) for k in range(4)]
    w13, w24 = (wn[0] + wn[2]) / 2, (wn[1] + wn[3]) / 2
    l5 = 0.8 * 1e-9 * h * (5 * w24 * math.cos(math.pi / 2 * (1.5 - w13)) - (1 + 7 / w13) / w24 - 337.5)
    y = np.zeros((6, 6), complex)                      # pins 0..3, centre nodes 4 (arms 1, 3) and 5 (arms 2, 4)

    def stamp(a, b, yy):
        y[a, a] += yy
        y[b, b] += yy
        y[a, b] -= yy
        y[b, a] -= yy
    for k in range(4):
        y[k, k] += 1j * om * cs[k]
        stamp(k, 4 if k in (0, 2) else 5, 1 / (1j * om * ls[k]))
    stamp(4, 5, 1 / (1j * om * l5))
    return _reduce(y, 4)


def line_z0_gamma(kind: str, f: float, w: float, h: float, t: float, er: float, tand: float, cond: float,
                  rq: float = 0.0, huray: tuple[float, float] | None = None):
    """(Z0, gamma) of a microstrip ("MLIN") or stripline ("SLIN") of width w; rq, huray: see rough_line."""
    fn = stripline if kind == "SLIN" else microstrip
    return rough_line(lambda c: fn(f, w, h, t, er, tand, c), f, cond, rq, huray)


def synthesize(kind: str, z0: float, f: float, h: float, t: float, er: float, tand: float = 0.0,
               cond: float = 5.8e7, huray: tuple[float, float] | None = None) -> float:
    """Width of a microstrip ("MLIN") or stripline ("SLIN") with the impedance z0 at f (bisection)."""
    lo, hi = math.log(1e-3), math.log(1e2)
    for _ in range(80):
        mid = (lo + hi) / 2
        if line_z0_gamma(kind, f, h * math.exp(mid), h, t, er, tand, cond, huray=huray)[0].real > z0:
            lo = mid
        else:
            hi = mid
    return h * math.exp((lo + hi) / 2)


# ---- admittance matrices ------------------------------------------------------------------------------
def _regular(gl: complex) -> complex:
    """A lossless line of n half wavelengths has no Y matrix: a tiny loss keeps it finite (and well
    conditioned; the error it adds is about 1e-8)."""
    gl = complex(gl)
    return complex(1e-8, gl.imag) if abs(gl.real) < 1e-8 else gl


def line_y(z0: complex, gl: complex) -> np.ndarray:
    """Y matrix of a two-port line section of propagation gamma*length gl."""
    gl = _regular(gl)
    a = 1 / (np.tanh(gl) * z0)
    b = -1 / (np.sinh(gl) * z0)
    return np.array([[a, b], [b, a]], complex)


def stub_y(z0: complex, gl: complex, open_end: bool) -> complex:
    """Input admittance of a stub, open or shorted at its far end."""
    gl = _regular(gl)
    return np.tanh(gl) / z0 if open_end else 1 / (np.tanh(gl) * z0)


def coupled_y(even: tuple, odd: tuple, length: float) -> np.ndarray:
    """4x4 Y matrix of symmetric coupled lines, pins (line A in, A out, line B in, B out)."""
    ye = line_y(even[0], even[1] * length)
    yo = line_y(odd[0], odd[1] * length)
    s, d = (ye + yo) / 2, (ye - yo) / 2
    return np.block([[s, d], [d, s]])
