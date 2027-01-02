# Transmission lines: formulas and simulation

**Tools > Transmission Line Calculator** finds Z0, effective permittivity and loss of a line in two ways:

* **Calculate**: with formulas, at once. They also follow every change of the inputs.
* **Simulate with FEM**: solves the cross-section of the line numerically, in 5 to 30 seconds, with a solder mask if there is
  one. Its values appear beside those of the formulas, with the difference in percent. See
  [Simulation with FEM](#simulation-with-fem).

The same formulas are used by the circuit elements with the line model *Closed form*, by the line calculator of their dialogs,
by the synthesis of the Design Wizard and by the MCP tool `line_calc` (`hertzon/solver/tlines.py`), so a width from the
calculator is the width of the circuit.

* [Simulation with FEM](#simulation-with-fem)
* [Formulas and sources](#formulas-and-sources)
* [Thick metal](#thick-metal)
* [Conductor loss](#conductor-loss)
* [Accuracy](#accuracy)
* [Range and highest frequency](#range-and-highest-frequency)
* [First higher mode](#first-higher-mode)
* [What the formulas do not include](#what-the-formulas-do-not-include)
* [References](#references)

## Simulation with FEM

The formulas are fast and right within a few percent for common lines. Simulate the line

* with a **solder mask**: no formula includes it. Enter its thickness, permittivity and loss tangent in the row *Solder mask*
  (none at first; usual are 15 to 30 µm and ε_r 3.3 to 4),
* with very narrow gaps, very thick metal or anything else outside the [range of the formulas](#range-and-highest-frequency),
* whenever a formula needs a check.

What 25 µm of solder mask with ε_r 3.5 do to lines on 0.508 mm RO4350B (35 µm copper, 1 GHz), Z0 in Ω:

| Line | Formula | FEM, no mask | FEM, 25 µm mask | Change |
|---|---|---|---|---|
| Microstrip, W 1.08 mm | 49.8 | 49.7 | 48.9 | −1.6 % |
| Coplanar waveguide, W 1 mm, gap 0.2 mm | 60.5 | 59.6 | 56.5 | −5.2 % |
| Grounded coplanar waveguide, W 1 mm, gap 0.2 mm | 43.5 | 43.2 | 41.7 | −3.7 % |
| Grounded coplanar waveguide, W 1 mm, gap 0.1 mm | 37.6 | 37.4 | 35.1 | −6.4 % |
| Coupled microstrip, W 0.86 mm, gap 0.17 mm: even / odd mode | 69.5 / 39.4 | 69.4 / 39.4 | 68.5 / 37.6 | −1.2 / −4.7 % |
| Coupled microstrip, W 0.86 mm, gap 0.1 mm: even / odd mode | 71.2 / 35.1 | 71.0 / 35.0 | 70.2 / 32.7 | −1.1 / −6.5 % |

The narrower the gap, the more field is in the mask. With a loss tangent of 0.025 it raises the loss of these lines by 8 to
32 %.

**What is solved.** The port mode solver of the 3D FEM solves the fields of the cross-section at the frequency entered, in a
large box. The metal has its thickness. The mesh is refined until the impedance has converged to 0.3 %. Z0 is the
power-current impedance, 2 P/|I|², as in the formulas for microstrip; a coupled pair is solved once for the even and once for
the odd mode. The vias of the grounded coplanar waveguide are one substrate height beside the gaps, or nearer if a wave could
run between the two grounds otherwise. The mask is as thick on the laminate as on the copper and on its side walls; it fills
a gap narrower than twice its thickness.

**Accuracy.** The largest differences in % from the field solution that also checks the formulas (see
[Accuracy](#accuracy)), for 37 lines: strips from 0.02 to 10 mm, gaps from 0.02 to 5 mm, laminates from 0.1 to 1.6 mm, ε_r from
2.2 to 100, eight of the lines with 25 µm of solder mask.

| Line | Lines | Z0 | ε_eff |
|---|---|---|---|
| Microstrip | 10 | 0.4 | 0.2 |
| Coupled microstrip, even mode | 4 | 0.2 | 0.4 |
| Coupled microstrip, odd mode | 6 | 0.4 | 0.4 |
| Grounded coplanar waveguide | 7 | 0.3 | 0.4 |
| Coplanar waveguide | 5 | 0.4 | 0.3 |
| Stripline | 5 | 0.1 | 0 |

Most lines take 5 to 25 seconds, very wide coplanar lines up to a minute. A gap of 10 µm in 35 µm of copper can take several
minutes.

**What it does not do.** The metal of the simulation has no loss: the conductor loss comes from the
[formula](#conductor-loss), for the simulated impedance; the loss of the laminate and of the mask is simulated. The first
higher mode and the warnings are those of the formulas; the simulation goes up to 1.2 times that frequency, because further
up the line has no single impedance. A line that is tiny against the wavelength is solved at a higher frequency, where it
still behaves the same (f · H · √ε_r = 2 GHz·mm, with strips or gaps narrower than H/10 up to five times as high); the small
change of ε_eff from there down to your frequency is that of the formulas. A real mask is thinner on the edges of the copper
than on its top and is often thicker in the gaps, so take its thickness as an estimate. Coaxial line and rectangular waveguide
have exact formulas, and an SIW has no constant cross-section: there is no simulation for them.

A simulated line is kept in the temporary folder, so the same line is there at once the next time. Nothing is written into the
project. AI assistants simulate with `simulate` and `solder_mask` of the MCP tool `line_calc`. The full-wave line model of
circuits ([CIRCUIT.md](CIRCUIT.md#line-model-closed-form-or-full-wave)) uses the same solver, without solder mask.

## Formulas and sources

| Line | Low frequency | Over frequency |
|---|---|---|
| Microstrip | Hammerstad and Jensen [1], strip thickness included | effective permittivity: Kirschning and Jansen [2]; Z0: Jansen and Kirschning [3] |
| Coupled microstrip, even and odd mode | Kirschning and Jansen [4], strip thickness as described below | effective permittivities and impedances: Kirschning and Jansen [4] |
| Coplanar waveguide, with and without ground | conformal mapping, Ghione and Naldi [5], thickness as described below | Frankel et al. [6]; Z0 with 1/√ε_eff |
| Stripline | thick strip: Wheeler [7]; without thickness exact: Cohn [8] | none (TEM) |
| Coaxial line | exact | none (TEM) |
| Rectangular waveguide, SIW | TE10 exact; SIW as a waveguide of the effective width of Deslandes and Wu [9] | exact |

* **Conductor loss** of the planar lines: Wheeler's incremental inductance rule [10].
* **Dielectric loss**: α_d = π f/c · ε_r (ε_eff − 1) / (√ε_eff (ε_r − 1)) · tan δ, the part of the energy that is in
  the substrate [11].
* Three things are Hertzon's own, because no published formula covers them: the capacitance of the side walls of a gap
  (an exact conformal mapping, below), what the thickness adds to the coupled lines of [4], and coupled strips wider
  than 10 H, the end of the range of [4]: they add what a single strip of that width adds. A grounded coplanar
  waveguide with wide gaps becomes the microstrip of its strip.

## Thick metal

In a gap of the width S between two conductors of the thickness T, the side walls face each other like the plates of a
capacitor. The narrower the gap, the more this counts: with 35 µm copper and S = 0.1 mm it lowers Z0 of a grounded
coplanar waveguide (W = 1 mm, H = 0.508 mm, ε_r 3.66) by 8 %, with S = 0.4 mm by 3 %. The capacitance per length that the thickness adds is, with x = T/S,

C/ε0 = x + 0.04156 · (1 − (1 + 4.948 · x^0.8395)^−1.803)

The first term is the plate capacitor, the second the field at its corners. It is a fit (within 1.5 %) to the exact
conformal mapping of a gap between two thick plates. The textbook value 1.4 · x [11] is right for thin metal only.

* **Coplanar waveguide**: this capacitance on both sides of the strip, with the field at the edges of a strip that is
  narrower than its gaps.
* **Coupled microstrip**: the outer edge of a strip gains what one edge of a single microstrip gains. At the inner edge the
  odd mode adds the side walls of the gap; the even mode has hardly any field there.

## Conductor loss

Formulas like R_s/(Z0 · W) assume that the current is spread evenly over the strip and leave out the ground. In fact it
crowds at the edges and also flows in the ground plane. Wheeler's rule contains both. Every metal surface moves back by a
small distance n, and the loss follows from how much the impedance of the line without dielectric, Z_air, grows:

α_c = R_s / (2 Z0) · (1/η0) · ∂Z_air/∂n,  R_s = √(π f µ0/σ),  η0 = 376.73 Ω

The rule holds for smooth metal thicker than about three skin depths and gives the loss of all conductors, ground
included. Pucel, Massé and Hartwig used it for microstrip [12].

### Surface roughness

The field *Roughness model* chooses between two models: in the calculator, for its formulas and its simulation, and on the
*Substrate* part and the *Coaxial Line* of a circuit, for closed-form and full-wave lines. They are the models of the *Finite
Conductivity* boundary of the 3D FEM, with the same values. One roughness applies to all metal surfaces of a line.

**Hammerstad-Jensen** (the default): an RMS roughness Rq multiplies R_s, and with it the conductor loss of every line type, by
the factor of Hammerstad and Jensen [1].

K = 1 + (2/π) · atan(1.4 · (Rq/δ)²),  δ = 1/√(π f µ0 σ)

It is a fit to the calculations of Morgan [15] and never exceeds 2, so it can be too low for very rough foil at high
frequencies. Example: copper with Rq = 1.8 µm at 10 GHz (δ = 0.66 µm) has K = 1.94. It changes the loss only.

**Huray**: spherical nodules of the radius a on the metal, whose surface relative to the flat area below them is SR
(*Hall-Huray surface ratio*). The causal form [16] multiplies the whole surface impedance:

H = 1 + 1.5 · SR / (1 + (j (2a²/δ²))^−1/2),  Z_rough = H · (1 + j) R_s

K = Re(H (1 + j)) is the factor of the loss, K_X = Im(H (1 + j)) that of the reactance. Copper with a = 0.5 µm and SR = 2.9:

| Frequency | K, loss | K_X, reactance |
|---|---|---|
| 1 GHz | 1.31 | 2.62 |
| 10 GHz | 2.36 | 4.16 |
| 28 GHz | 3.07 | 4.70 |
| 77 GHz | 3.74 | 5.04 |

The reactance is an inductance in series with the line, so rough metal also delays the wave and raises Z0 a little. The
formulas (and the simulation, with its perfect metal) leave out the reactance of smooth metal, K_X = 1. Only what the roughness
adds is therefore taken, K_X − 1: smooth metal and SR = 0 are the same line, and results without the model do not change.
With the conductor loss α_c of the smooth line from Wheeler's rule, which gives the resistance 2 Z0 α_c per length, the line
becomes

s² = 1 + 2 (K_X − 1) α_c/β,  β → s β,  Z0 → s Z0,  α → K α_c/s + s α_d

For a 48 Ω microstrip line (W 0.21 mm) on 0.1 mm at 10 GHz this is 1.05 % more phase and 0.5 Ω more impedance, on 0.508 mm
0.24 % more phase. For the rectangular waveguide and the SIW the same reactance acts on β of the TE10 mode, and the wave
impedance ωµ/β falls with it. Not included: the junctions
of circuits (T, step, gap, cross) take the higher loss but not the inductance, and a *Via to Ground* is always smooth.

**Compared with the 3D FEM**, for what the default Huray values add to smooth copper at 10 GHz. The values are those of the 3D
FEM against the line model. The microstrip lines have about 50 Ω and copper of 35 µm; their ranges cover four slightly different
meshes:

| Model | Added loss | Added phase |
|---|---|---|
| Rectangular waveguide WR90 | within 3 % | within 5 % |
| Microstrip on 0.1 mm, trace as a sheet, after 2 passes | +6 to +7 % | +17 to +21 % |
| the same after 6 passes | +5 to +9 % | 0 to +10 % |
| Microstrip on 0.254 and 0.508 mm, trace as a sheet, after 2 passes | +4 to +6 % | +11 to +15 % |
| the same after 6 passes | −1 to +6 % | −3 to +4 % |
| Microstrip on 0.1 mm, trace as a solid, after 2 passes | −11 to −10 % | +12 to +18 % |
| the same after 6 passes | −5 % | +2 % |
| Microstrip on 0.254 and 0.508 mm, trace as a solid, after 2 passes | +2 to +4 % | +11 to +19 % |
| the same after 6 passes | −3 to +2 % | +1 to +5 % |

The waveguide has no free edges. At those of a sheet the 3D FEM has a correction that is fitted to the loss, so a part of the
error of the inductance stays. It gets smaller with a finer mesh, and is smaller than the usual mesh error of the phase
([#933](https://github.com/c8501024/Hertzon/issues/933)). A solid trace has no free edges and needs no such correction: nine lines
of smooth copper, with traces of 0.1 to 2 mm width and 18 µm to 1 mm thickness, have 0.90 to 1.03 times the loss of the exact
current from the third pass on, and 0.84 to 1.06 times after two passes.

## Accuracy

Compared with a numerical field solution of the cross-section (finite volumes, graded towards the metal edges,
`tests/line_field.py`), the largest errors in %:

| Line | 40 common lines: Z0 | ε_eff | conductor loss | wide range: Z0 | ε_eff | conductor loss |
|---|---|---|---|---|---|---|
| Microstrip | 0.1 | 0.5 | 0.9 | 0.4 (2.3) | 0.8 (5.4) | 3.2 (18) |
| Coupled microstrip, even mode | 0.5 | 1.4 | 3.7 | 0.5 (2.3) | 0.7 (1.9) | 3.4 (12) |
| Coupled microstrip, odd mode | 0.4 | 0.4 | 1.6 | 0.4 (1.4) | 0.4 (1.7) | 1.3 (4.6) |
| Grounded coplanar waveguide | 2.0 | 1.5 | 3.8 | 0.8 (2.5) | 0.7 (2.1) | 2.1 (7.8) |
| Coplanar waveguide | 1.1 | 1.8 | 1.7 | 1.0 (2.0) | 1.8 (3.8) | 2.4 (8.7) |
| Stripline | < 0.1 | 0 | 0.5 | 0.2 (0.4) | 0 | 0.7 (1.6) |

The 40 lines have 17 to 35 µm copper (two have 5 µm) and 32 to 101 Ω. The wide range are 676 lines with W/H from 0.1 to 8,
gaps from 0.05 H to 5 H, metal up to a strip three times as high as wide and permittivities from 2.2 to 9.8: the mean
(rms) error and in brackets the largest one, which belongs to very narrow or very thick strips.
`tests/test_line_formulas.py` checks the 40 lines in every change.

Over the frequency, compared with the [simulation](#simulation-with-fem), the largest errors of the formulas in %:

| Line | Compared | Z0 | ε_eff |
|---|---|---|---|
| Microstrip | 1 to 110 GHz on 0.254, 0.508 and 1.5 mm, up to the first higher mode | 0.5 | 0.9 |
| Coupled microstrip | 1 to 30 GHz on 0.254 to 0.8 mm | 1.0 | 1.1 |
| Coplanar waveguide | up to two thirds of the first higher mode | 3.3 | 2.0 |
| Grounded coplanar waveguide | up to half of the first higher mode | 1.9 | 4.0 |
| Grounded coplanar waveguide | just below the first higher mode | 9 | 8 |
| Stripline | 10 and 40 GHz | 0.1 | 0 |

The formulas give the grounded coplanar waveguide too little dispersion: simulate this line at high frequencies.

The coupling (Z0e − Z0o)/(Z0e + Z0o) of a coupled pair is right within about 1 % for gaps up to 2 H. Wider gaps come
out with a weaker coupling than the field solution: by 4 % at 3 H and by up to 19 % (1.8 dB) at 10 H and more.

## Range and highest frequency

| Line | Range of the published formulas | Above it |
|---|---|---|
| Microstrip | W/H 0.1 to 10 (static to 100), ε_r up to 18 to 20, H up to a tenth of the wavelength in air: **f · H ≤ 30 GHz·mm** | the calculator warns; Z0 keeps the value of the highest valid frequency |
| Coupled microstrip | W/H and S/H 0.1 to 10, ε_r up to 18, **f · H ≤ 25 GHz·mm** | the calculator warns; Z0 as above |
| Coplanar waveguide | below the TE1 cutoff of the substrate, c/(4 H √(ε_r − 1)) | first higher mode, see below |
| Stripline, coaxial line | up to the first higher mode | the calculator warns |

In numbers: H = 1.5 mm up to 20 GHz (single) or 17 GHz (coupled), 0.508 mm up to 59 or 49 GHz, 0.254 mm up to 118 or
98 GHz. On most substrates the first higher mode comes earlier. For a line outside the range, or a cross-section none
of the formulas knows, let the FEM solve it: [Simulate with FEM](#simulation-with-fem) in the calculator, **Transmission
Lines › Line Model › Full Wave** in a circuit ([CIRCUIT.md](CIRCUIT.md#line-model-closed-form-or-full-wave)), or a 3D
design with wave ports.

## First higher mode

Above the cutoff of its first higher mode a line carries two waves. Power moves from one to the other at every bend and
step, and Z0 loses its meaning. The calculator shows this frequency and warns above it. It also says how thin the substrate
has to be for the frequency you entered: all cutoffs scale with 1/H when W/H and S/H stay the same, and the
recommended height leaves 20 % of distance. Example: a 50 Ω microstrip on 1.5 mm RO4350B (W = 3.2 mm) has its first
higher mode at about 20.6 GHz. At 100 GHz the calculator asks for H of about 0.25 mm or less.

The lowest of these frequencies counts:

| Line | Mode | Cutoff |
|---|---|---|
| Microstrip, coupled microstrip, grounded coplanar waveguide | half a wavelength across the strip (transverse resonance) [13] | c / (√ε_r (2 W + 0.8 H)) |
| Microstrip, coupled microstrip, coplanar waveguide | TE1 wave of the grounded substrate | c / (4 H √(ε_r − 1)) |
| Microstrip, coupled microstrip, coplanar waveguide | TM0 wave of the substrate, as fast as the line from here on [11, 13] | c · atan(ε_r) / (√2 π H √(ε_r − 1)) |
| Grounded coplanar waveguide | half a wavelength between top and bottom ground | c / (2 H √ε_r) |
| Stripline | half a wavelength across the strip [14] | c / (√ε_r (2 W + π B/2)) |
| Stripline | half a wavelength between the grounds | c / (2 B √ε_r) |
| Coaxial line | TE11 | 2 c / (π √ε_r (Di + Do)) |
| Rectangular waveguide, SIW | TE20 (waveguide: or TE01) | exact |

Compared with the port modes of the 3D FEM, on ε_r 3.66:

| Line | Formula | FEM |
|---|---|---|
| Microstrip, W 3.2 mm, H 1.5 mm | 20.6 GHz | 21.3 GHz (the second mode reaches the speed of the substrate wave) |
| Microstrip, W 6 mm, H 0.508 mm | 12.6 GHz | 14.1 GHz (guided from there on, leaky below) |
| Grounded coplanar waveguide, W 1 mm, H 0.508 mm, S 0.2 and 0.5 mm | 65.1 GHz | 62.8 and 66.2 GHz |
| Coplanar waveguide, W 1 mm, S 0.2 mm, H 0.508 mm | 90.5 GHz (TE1), 106 GHz (TM0) | 112 to 115 GHz (TM0 as fast as the line) |

The grounded coplanar waveguide is taken with vias right beside the gaps. A via fence at the distance D from fence to fence
closes the space between top and bottom ground like a waveguide of the width D: it resonates from about c/(2 D √ε_r)
on, often far below the mode of the strip. Vias missing altogether, a parallel plate wave runs from 0 Hz on. The slot mode of a
coplanar waveguide without ground has no cutoff either; bridges between its two grounds suppress it.

## What the formulas do not include

* **Solder mask** and anything else in the gaps: the formulas take air there. [Simulate with FEM](#simulation-with-fem) includes
  the mask.
* **The inductance of the metal itself**: the field inside smooth metal, and with the Hammerstad-Jensen roughness also that of the
  rough surface, raises the effective permittivity a little, mostly on thin substrates. Neither the formulas nor the simulation
  include that; the Huray model adds the part of the roughness.
* **Thin metal**: the loss assumes metal thicker than three skin depths (35 µm copper: above 32 MHz). The calculator warns
  below. Metal of less than 1 µm is taken as 1 µm for the loss, because an infinitely thin edge has no finite one.
* **Trapezoidal strips** (etching), **radiation** and the leakage between the vias of a SIW.

## References

1. E. Hammerstad, Ø. Jensen, "Accurate models for microstrip computer-aided design," IEEE MTT-S Int. Microwave Symp.
   Digest, 1980, pp. 407–409.
2. M. Kirschning, R. H. Jansen, "Accurate model for effective dielectric constant of microstrip with validity up to
   millimetre-wave frequencies," Electronics Letters, vol. 18, no. 6, 1982, pp. 272–273.
3. R. H. Jansen, M. Kirschning, "Arguments and an accurate model for the power-current formulation of microstrip
   characteristic impedance," Archiv für Elektronik und Übertragungstechnik (AEÜ), vol. 37, 1983, pp. 108–112.
4. M. Kirschning, R. H. Jansen, "Accurate wide-range design equations for the frequency-dependent characteristic of
   parallel coupled microstrip lines," IEEE Trans. Microwave Theory Tech., vol. 32, no. 1, 1984, pp. 83–90.
5. G. Ghione, C. U. Naldi, "Coplanar waveguides for MMIC applications: effect of upper shielding, conductor backing,
   finite-extent ground planes, and line-to-line coupling," IEEE Trans. Microwave Theory Tech., vol. 35, no. 3, 1987,
   pp. 260–267.
6. M. Y. Frankel, S. Gupta, J. A. Valdmanis, G. A. Mourou, "Terahertz attenuation and dispersion characteristics of
   coplanar transmission lines," IEEE Trans. Microwave Theory Tech., vol. 39, no. 6, 1991, pp. 910–916.
7. H. A. Wheeler, "Transmission-line properties of a strip line between parallel planes," IEEE Trans. Microwave Theory
   Tech., vol. 26, no. 11, 1978, pp. 866–876.
8. S. B. Cohn, "Characteristic impedance of the shielded-strip transmission line," IRE Trans. Microwave Theory Tech.,
   vol. 2, no. 2, 1954, pp. 52–57.
9. D. Deslandes, K. Wu, "Accurate modeling, wave mechanisms, and design considerations of a substrate integrated
   waveguide," IEEE Trans. Microwave Theory Tech., vol. 54, no. 6, 2006, pp. 2516–2526.
10. H. A. Wheeler, "Formulas for the skin effect," Proceedings of the IRE, vol. 30, no. 9, 1942, pp. 412–424,
    [doi:10.1109/JRPROC.1942.232015](https://doi.org/10.1109/JRPROC.1942.232015).
11. K. C. Gupta, R. Garg, I. Bahl, P. Bhartia, Microstrip Lines and Slotlines, 2nd ed., Artech House, 1996.
12. R. A. Pucel, D. J. Massé, C. P. Hartwig, "Losses in microstrip," IEEE Trans. Microwave Theory Tech., vol. 16, no. 6,
    1968, pp. 342–350.
13. G. D. Vendelin, "Limitations on stripline Q," Microwave Journal, vol. 13, 1970, pp. 63–69.
14. D. M. Pozar, Microwave Engineering, 4th ed., Wiley, 2012.
15. S. P. Morgan, "Effect of surface roughness on eddy current losses at microwave frequencies," Journal of Applied
    Physics, vol. 20, no. 4, 1949, pp. 352–362, [doi:10.1063/1.1698368](https://doi.org/10.1063/1.1698368).
16. J. E. Bracken, "A Causal Huray Model for Surface Roughness," DesignCon 2012.
