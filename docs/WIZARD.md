# Design Wizard

**Tools › Design Wizard** turns a specification into a ready design: couplers, dividers, matching networks,
filters and antennas. For a planar structure it creates

* a **circuit design** with named design variables (`Ws`, `Ls`, `Wp` ...), start values from closed-form
  synthesis,
* the **3D design** with the same variables (the 3D layout of the circuit, linked to it, so *Update 3D Layout*
  and *Update Schematic* work),
* an **optimization** on the circuit with **multi-fidelity** switched on: the goals are optimized on the circuit
  in seconds, then every round solves the 3D design once, fits the circuit to it and corrects the variables
  (space mapping). Typically 3 to 6 3D solves. See
  [Circuit designs](CIRCUIT.md#multi-fidelity-optimize-a-circuit-and-correct-it-with-its-3d-layout).

The wizard is also on the start page (*Start from a template › Design Wizard*) and on the ribbon (*Tools*).

## Step 1: choose a structure

The structures are shown as cards by category (antennas, matching, couplers and hybrids, power dividers,
filters, feed networks, bias). A search field filters them. Cards marked *Available* can be built; cards marked
*Planned* show what comes next and what each one still needs (switch them off with *Show planned structures*).
The rectangular patch, the hairpin filter and the hairpin diplexer / triplexer open their own designers, which have
more options.

## Step 2: specification

Enter what the structure has to do (frequency, coupling, impedances, bandwidth, return loss) and the substrate.
The table shows the synthesized start values and the ranges of the optimization while you type, the picture the
3D design from above, and the right column what will be created and the goals. The substrate is remembered for
the next structure.

* **Smallest width or gap**: no variable range goes below it (manufacturing).
* **Variable range ±**: the range of each optimized variable around its start value.
* **Multi-fidelity**: off, the optimization runs on the circuit only.

**Create** adds the designs; **Create and Optimize** also starts the optimization.

## Structures

| Structure | Specification | Variables | Goals |
|---|---|---|---|
| Dipole | f, wire radius, port impedance, return loss | arm length `Larm` | S11 at the frequency |
| Monopole | f, wire radius, ground plane side, port impedance, return loss | wire length `L` | S11 at the frequency |
| Inverted-F (IFA) | f, board width, ground length, arm height, trace width, port impedance, return loss | radiating arm `L`, feed position `s` | S11 at the frequency |
| Circular patch | f, port impedance, return loss | radius `a`, probe distance `rho` | S11 at the frequency |
| UWB disc monopole | feed (microstrip with partial ground or coplanar), lowest and highest frequency, port impedance, return loss | disc radius `a`, gap `p`, ground length `Lg` | S11 over the band |
| UWB rectangular monopole | feed, lowest and highest frequency, port impedance, return loss, width / height | plate `W`, `L`, corner bevel `c`, gap `p`, ground length `Lg` | S11 over the band |
| Circularly polarized patch | f, port impedance, return loss, axial ratio | side `L`, corner cut `c`, probe distance `xf` | S11 and the axial ratio at the frequency |
| Phased array element | lowest and highest frequency, maximum scan angle, lattice (triangular or square), polarization (RHCP, LHCP, dual linear), feed (probes or aperture coupled with striplines), port impedance, active return loss, scan angle of the goals | driven patch radius `r1`, parasitic patch radius `r2`, foam `hs`; probe distance `xf` or slot lengths `ls1`, `ls2`, stubs `lst1`, `lst2` and transformers `wt1`, `wt2` | active S11 of both probes (driven for the polarization) over the band, at broadside and at the scan angle of the goals in both planes |
| Quarter-wave transformer | f0, port and load impedance, 1 to 4 sections, bandwidth, return loss | width `W1..WN` and length `L1..LN` of each section | S11 in the band |
| Wilkinson divider | f0, port impedance, bandwidth, return loss, isolation, split tolerance | arm width `Wa` and run `Lb` | S11, S22, S33 and S32 (isolation), S21 and S31 within the tolerance |
| T-junction divider | f0, power ratio P3/P2, port impedance, bandwidth, return loss, split tolerance | quarter-wave transformers `Wt2`, `Lt2`, `Wt3`, `Lt3` | S11, S21 and S31 within the tolerance of the split |
| Stub matching | f, port impedance, load R + jX, bandwidth, return loss | distance `d` from the load and length `l` of the open stub | S11 in the band |
| Stepped-impedance lowpass | cutoff, order, ripple, high and low impedance, stopband start and rejection | section lengths `L1..LN` (the widths stay) | S11 below the cutoff, S21 in the stopband |
| Shorted-stub bandpass | f0, bandwidth (30 to 80 %), stubs, ripple, rejection and distance of the stopbands | stub widths `Ws1..` and lengths `Ls1..`, line lengths `Lc1..` (symmetric) | S11 in the band, S21 in both stopbands |
| Edge-coupled bandpass | f0, bandwidth (2 to 30 %), resonators, ripple, rejection and distance of the stopbands | width `W` of all resonators, gap `S1..` and length `L1..` of each coupled section (symmetric) | S11 in the band, S21 in both stopbands |
| Open-stub bandstop | f0, width of the stopband with the rejection, stubs, ripple, rejection | stub widths `Ws1..` and lengths `Ls1..`, line lengths `Lc1..`, line width `Wu` | S21 in the stopband, S11 in both passbands |
| Coupled-line coupler | f0, coupling, port impedance, bandwidth, return loss, isolation, coupling tolerance, sections (1, 3, 5), port arrangement, corners | width `W`, gap `S`, length `L` (3 or 5 sections: `W1..`, `S1..`, `L1..` from the outside to the centre) | S11, S41 (isolation), S31 within the tolerance |
| Branchline coupler | f0, coupling (3 dB or unequal), port impedance, bandwidth, return loss and isolation, amplitude and phase tolerance | series arms `Ws`, `Ls`, shunt arms `Wp`, `Lp` | S11 and S41 (isolation), S21 and S31 within the tolerance, S31/S21 at −90° |
| Rat-race coupler | f0, port impedance, bandwidth, return loss and isolation, amplitude tolerance | ring width `Wr`, mean radius `Rm` | S11, S44 and S41 (isolation), S21 and S31 at −3.01 dB within the tolerance |
| Corporate feed 1:N | f0, outputs (2 to 64, powers of two), element spacing in wavelengths, junction (T-junction or Wilkinson), amplitude taper (uniform, Taylor, Chebyshev) and side lobe level, port impedance, bandwidth, return loss, amplitude and phase balance | width `Wq1..` and length `Lq1..` of the transformer of each level of tees; with a taper also the arm transformers `Wo..`, `Lo..` (outer) and `Wi..`, `Li..` (inner); with Wilkinson junctions the arm width `Wa1..` and run `Lb1..` of each level | S11, every output against output 1 within the amplitude (of the taper) and phase balance; Wilkinson: also the output match and the isolation of neighbouring outputs |
| Series feed 1:N | f0, outputs (2 to 8), amplitude taper (uniform, Taylor, Chebyshev) and side lobe level, port impedance, bandwidth, return loss, amplitude and phase balance | per tap the line transformer `Wq1..`, `Lq1..`, the tap transformer `Wa1..`, `La1..`, the transformer on along the line `Wb1..`, `Lb1..` and the line to the next tap `Lc1..` | S11 and every output against output 1 within the amplitude (of the taper) over the band; the phases against output 1 at f0 |
| Butler matrix 4x4 | f0, port impedance, bandwidth, return loss and isolation, insertion loss, amplitude balance, phase tolerance | hybrids `Ws`, `Ls`, `Wp`, `Lp`; crossovers `Wsx`, `Lsx`, `Wpx`, `Wpm`, `Lpx`; heights of the phase-shifter detours `Lv1` and of the outer outputs `Lv2` | inputs 1 and 2 (3 and 4 are their mirror images): match, isolation from the other inputs, every output above −6.02 dB less the insertion loss and within the balance of output 5 over the band; the phase steps (−45°, +135°, −135°, +45° for inputs 1 to 4) at f0 |
| Patch array N×M | f0, rows and columns (1 to 16, powers of two), element spacing in wavelengths, element (side-fed patch, any 3D design of the project, or none: the feed network alone), arrangement, amplitude taper (uniform, Taylor, Chebyshev) and side lobe level, port impedance, return loss of the element | patch length `Lp` and side feed height `yf` of the element (side-fed patch only) | S11 of the element at f0 |

The Wilkinson divider has arms of Z0·√2 and a resistor of 2 Z0. The arms rise from the input tee by `La`, turn and
run in parallel to the resistor; in the 3D design the resistor is a lumped RLC sheet of length 2 La + Wa between
the two arm ends, so the layout closes.

The T-junction divider splits the input admittance in the power ratio K = P3/P2 and brings each half back to the
port impedance with a quarter-wave transformer of sqrt(Z_in Z0); it has no isolation between the outputs. The
stepped-impedance lowpass is a Chebyshev prototype of shunt capacitors (low impedance) and series inductors (high
impedance), beta l = g Z_low/Z0 or g Z0/Z_high at the cutoff.

Stub matching uses a shunt open stub at a distance d from the load (first of the two solutions); the load is a
series RLC to ground with the reactance at the frequency, a lumped RLC sheet in the 3D design. The shorted-stub
bandpass has quarter-wave stubs pi Z0 FBW/(4 g) shorted by vias, joined by quarter-wave lines of the port
impedance; the stubs are synthesized for a 1.4 times wider band because the connecting lines narrow it, and the
symmetric stubs share their variables.

The edge-coupled bandpass has N+1 coupled sections with J Z0 from the Chebyshev prototype and
Z0e,o = Z0 (1 ± J Z0 + (J Z0)²). All resonators have one width (from the outer section): with different widths the
corner of a wide resonator would touch the end of the narrower line before it, and the feed lines have that width
too (a wider feed would touch the open end of the first resonator). Gaps and lengths do not come from these
equations, which assume two modes of the same velocity and matched feed lines, but from the two-port of a coupled
section with its two open ends: an impedance inverter K = (Z0e − Z0o)/2 between series reactances
−(Z0e cot θe + Z0o cot θo)/2 that vanish at f0. The slope of two neighbours, π/8 Σ(Z0e + Z0o), and the Chebyshev
prototype give K, and the port is seen through its feed line. The circuit starts with the return loss of the
prototype. Wide bands need gaps below the smallest feature (the wizard warns): on 0.508 mm RO4350B above about 7 %
for three resonators. The optimization starts from a Latin hypercube sample with Nelder-Mead chains.

The open-stub bandstop has quarter-wave open stubs 4 Z0/(π g FBW) joined by quarter-wave lines. FBW is the
bandwidth between the ripple edges; the rejection holds over FBW/Ω_s of it (Ω_s where the Chebyshev response
reaches the rejection), so the stopband you enter is narrower than FBW and the passbands start a little outside
the ripple edges. The width of the connecting lines is a variable too, and the optimization starts from a Latin
hypercube sample with Nelder-Mead chains because the passband match has local minima.

The coupled-line coupler is a quarter-wave section with Z0e,o = Z0·√((1 ± c)/(1 ∓ c)), c = 10^(−C/20); width
and gap come from the coupled-line model of the circuit. It couples backwards: port 1 in, 2 through, 3 coupled
(beside the input), 4 isolated. In microstrip the even and odd modes travel at different speeds, which limits the
isolation to roughly 15 to 25 dB; coupling stronger than about 11 dB needs gaps below 0.15 mm on 0.508 mm boards.

Three or five symmetric sections give a maximally flat coupling over a wider band (Pozar 7.6): the section
couplings are c0/8, 10 c0/8 (3 sections) and 3 c0/128, 28 c0/128, 178 c0/128 (5 sections) from the outside to the
centre. Where the gap changes, a 45° jog joins the strips. The ports leave up and down (1 and 2 up), along a straight
through line with 3 and 4 down, or to the left and right at 45°. The strip is narrower than the 50 Ω feed: the
corners (mitered or square) have the strip width at the coupled lines and the feed width at the feed, so both join
flush (the Microstrip Corner and Mitered Bend take a second width W2 for their pin 2).

Antennas have no circuit (nothing in a schematic radiates): the wizard creates the 3D design and an optimization
on its adaptive solution at the frequency (the UWB monopoles: on the sweep of the band) with the Derivative Trust
Region, like the patch designer; multi-fidelity
and the substrate do not apply to the wire antennas. The dipole is two PEC cylinders with a lumped port in the gap,
its resonant length 0.5 − 0.12/ln(L/d) wavelengths (about 0.475 λ for L/d = 100), its input resistance about
70 Ω. The monopole is half of it over a square PEC plane, fed by a lumped port between the plane and the wire,
about 36 Ω. The printed IFA sits at the edge of a board with the ground and the antenna on the top layer: a short
arm to the ground, the radiating arm parallel to the ground edge and the feed arm at a distance s from the short,
fed by a lumped port across a gap at the ground edge. L + H starts at a quarter wavelength with an effective
permittivity of 1 + 0.15 (εr − 1) (the field runs mostly in air); s sets the input resistance. The ground length
is part of the antenna and a specification, not a variable.

The two patches stand on the wizard's substrate and are fed by a probe: a lumped port on a vertical sheet through
the substrate, 1 mm wide, from the ground to the patch. The circular patch works in the TM11 mode of the cavity
model: its radius comes from the resonance of the effective radius (with the fringing field), the input
resistance at the edge from the conductance of radiation, copper and dielectric, and the probe sits where
R_edge·J1²(kρ)/J1²(ka) is the port impedance. The circularly polarized patch is a square (W = L, transmission line
model) with two corners on one diagonal cut off: the cut area over the patch area is 1/(2Q), with Q from the
radiation (the bandwidth formula of Jackson and Alexopoulos), the dielectric and the copper; the two orthogonal
modes then split around the frequency and are 90° apart there. Its optimization has a second goal on the axial
ratio in the direction of the maximum (`dB(AxialRatioAtMax)`). Its probe on the x axis drives both diagonal modes
with half the power each; at the frequency they are 45° off resonance on either side and the input resistance is
half the one of a linearly polarized patch at the same point, so the probe sits where that one would have 2 Z0.
In 3D the start designs (RO4350B 0.508 mm, 2.45 GHz) come out close: the circular patch at −22 dB at 2.45 GHz, the
CP patch matched at 2.444 GHz; its optimization met S11 ≤ −15 dB and an axial ratio ≤ 3 dB at 2.45 GHz after
4 solves (about 4 minutes on 4 cores).

The two UWB monopoles are printed on the wizard's substrate: a circular disc, or a rectangular plate with its two
lower corners bevelled. The **Feed** choice sets where the ground is:

* **Microstrip, partial ground**: the strip runs on the top layer, the ground is on the bottom layer
  and ends a gap `p` below the radiator (the ground length `Lg` is part of the antenna). The port is a lumped port
  on a vertical sheet at the board edge, from the ground to the strip.
* **Coplanar, ground on top** (CPW): the strip runs between two grounds on the top layer, with gaps of
  the coplanar line of the port impedance (the strip about 3.5 h, 1 to 3 mm, the gap from it, never below the
  smallest feature). At the board edge a short bar joins the two grounds, as the shell of an edge connector does,
  and the lumped port sits across a gap between the bar and the strip.

The start values come from the lowest frequency of a planar monopole, the cylindrical monopole of the same height
and area: f_L = 7.2 / ((l + r + p) k) GHz with l, r, p in cm (Ray 2008). The disc is l = 2a high with r = a/4, the
plate l = L with r = W/(2π); k = √(1 + 0.095 (εr − 1)), 1.15 on FR4. The ground starts at 0.15 λ at f_L and the
gap at 0.5 mm. The setup refines the mesh at the highest frequency and sweeps 0.8 f_L to 1.1 f_H (interpolating);
the optimization runs on that sweep with the Derivative Trust Region (the band model of the tuning), with the goal
S11 ≤ −RL from f_L to f_H.

The quarter-wave transformer is binomial (maximally flat): ln(Z[k+1]/Z[k]) = 2^−N C(N,k) ln(ZL/Z0); port 2 has
the load impedance. The branchline coupler has series arms Z0·√(1−k²) and shunt arms Z_series/k with
k = 10^(−C/20); port 1 is the input, 2 through, 3 coupled, 4 isolated. The line lengths are a quarter guided
wavelength between the tee centres.

The rat-race is a ring of Z0·√2, 1.5 guided wavelengths around (mean radius 3λg/4π). Going round: port 2,
port 1, port 3 and port 4 a quarter wave apart, three quarters from 4 back to 2; port 1 splits in phase to 2 and 3,
port 4 is isolated. In the circuit the ring is four lines with the arc lengths between the tees (no curved part is
needed: a line does not know it is bent); the 3D design draws the ring as an annulus with vertical feeds to the
top and bottom board edges and shares the variables `Wr` and `Rm`.

The corporate feed is a binary tree of T-junctions for N = 2, 4, 8, 16, 32 or 64 elements. Each tee splits into two arms of
the port impedance (Z0/2 in parallel); a quarter-wave transformer of Z0/√2 in its stem brings that back to Z0. The
arms run sideways to mitered bends and up to the next level, so all paths are equally long and the outputs are in
phase; the outputs lie in a row at the element spacing, all pointing up, the input below the middle. All tees of
one level share their transformer (`Wq1`, `Lq1` for the root tee, `Wq2`, `Lq2` for the next level, ...): the tree
stays symmetric while it is optimized, so the balance goals hold in the circuit by themselves and the 3D solves show
what the coupling of the lines does to them. The outputs are not isolated (no resistors). From 32
outputs the 3D design of the whole tree spans some 20 wavelengths or more, too large for a full-wave solve on a
usual computer; the wizard warns, and the circuit is optimized alone (multi-fidelity off).

With a Taylor or Dolph-Chebyshev taper the outputs fall off towards the edges for side lobes the given level below
the main beam (Taylor: n̄ from the side lobe level, at least 2, sampled at the element positions; with few elements
it cannot reach the level, Chebyshev does). Each tee splits the power of the two halves of the outputs below it:
the stem still brings Z0/2 to Z0, and each arm starts with a quarter-wave transformer from Z0/2 · P/P_arm to Z0.
Mirror-image tees share their variables, so the taper stays symmetric. The transformers of the two arms have
different lengths (their widths differ), so a tee moves off the middle of its two children until both paths are
electrically equal (design variables `X<level>_<k>` for the position, `E<level>_<k>` for the excess length of a
subtree); a tee is as high as its wider arm, and the output lines make up the difference so that all outputs end
in a row (`Ho1..`). What is left of the phase error comes from the junctions (a few degrees in the circuit); the
optimization takes it out.

With Wilkinson junctions each split is a Wilkinson divider standing upright: from the junction its arms of Z0·√2
go sideways by `La`, turn up and run `Lb` to the output tees (a quarter guided wave from the junction), which the
resistor of 2 Z0 bridges (a lumped sheet in 3D, its length where the layout puts the arm ends). Above, each output
goes up by `Lr`, turns outward at a mitered bend and runs to the next divider or output. The outputs are matched
and isolated from each other. The taper is built with T-junctions only.

The series feed is one line with a tap for each output but the last, a guided wavelength apart, so the outputs are in
phase at broadside (at f0: off the centre frequency the beam squints, so the phase goals hold at f0 only). Each tap is
a T-junction: a quarter-wave transformer of Z0/√2 on the line before it brings the junction to Z0/2, and from there the
tap and the line on take their shares through quarter-wave transformers back to Z0. The last output ends the line
after a mitered bend. The shares include the loss of the line (an output further on needs more) and, from the closed
formulas, a few rounds on the circuit correct what the narrow transformers of a strong taper lose and the phase step
the junctions leave; so the circuit starts within a fraction of a dB and a few degrees. The outputs end in a row
(`Ho1..`), and the line between two taps is shorter by what the next output line is longer. The series feed is
narrower than a corporate feed of the same N; with 8 outputs the amplitudes over a 5 % band are close to the
tolerance (3 % meets them).

The Butler matrix 4x4 has four 3 dB branchline hybrids in two columns, a crossover between the columns and a
second one that puts the outputs in order. The crossovers are three-branch 0 dB couplers (series arms Z0/√2, outer
shunt arms Z0, a middle one of Z0/2), exactly as high as the gap between the two hybrids of a column, so the layout
closes by itself. The phase shifters run over (under) the first crossover and the two outer outputs over (under)
the second: their horizontal run is fixed by the layout, the height of the detour (`Lv1`, `Lv2`) sets the phase and
is solved at f0 for equal phase steps. The quarter-wave lengths are scaled by what the tees add (a square of quarter
waves between tee centres isolates best a few per cent above f0). Inputs 1 to 4 on the left, outputs 5 to 8 on the
right, top to bottom; input 1 gives a phase step of −45° between neighbouring outputs, input 2 +135°, input 3 −135°,
input 4 +45° (four beams of a four-element array). The lines and junctions lose some 0.5 to 1 dB.

The patch array has N × M rectangular patches (powers of two, at least two) at one spacing in both planes: rows
along y (the E-plane), columns along x (the H-plane). Each patch is fed from its side by a short line `le` long,
`yf` above its lower radiating edge; the dominant mode has the same field on both sides, so a patch fed from its
right side and its mirror image fed from its left side radiate in phase. The two patches of a column pair face
each other, and their lines end in the gap between them. The wizard makes:

* `<name>_Element`: one patch on its cell (spacing × spacing, cut at the port on the right) with a lumped port at
  the end of its line and the optimization of `Lp` and `yf` (the transmission line model starts them; the side
  feed shifts the resonance by a few per cent, so optimize the element first).
* `<name>_Elements`: all patches with a lumped port each (E1 to E(N·M), row by row from the lower left), for the
  coupling between the elements and the far field of the array with any feed: Edit Sources > From Circuit.
* the corporate feeds 1:M for a row and 1:N for the columns (circuit and 3D design each, one when N = M), uniform
  or with the taper; the array taper is the product of the two.
* `<name>_Feed`: a circuit with the column feed, a row feed per row and the elements as one EM block, for From
  Circuit (as in tutorial 17).
* `<name>_Array` (uniform feed): the whole array as one circuit. An H-tree of T-junctions runs in the gaps between
  the patches: the tee of a column pair in the column gap at the height of the feed lines, the tee of two rows in
  the row gap, then again across and up, so every tee lies in a gap and all paths to the patches are equally
  long. Levels left over when one direction is done (for example 2 × 8) leave the array downwards (or to the right)
  as a corporate feed. Each tee stem starts with a quarter-wave transformer of Z0/√2 (`Wq`, `Lq`; `Lq` is tuned
  on the circuit for the best match at f0, the tees take part of the quarter wave); the input line leaves the array
  at the left or bottom edge. At every leaf the element is a 3D design block, mirrored (block property
  `Mirror = True`) where the patch is fed from its left side. Circuit > Create 3D Layout turns it into one 3D
  model of all patches and the feed, with the element's current variables (copy the tuned `Lp` and `yf` into the
  element design before). The wizard leaves it out when the lines do not fit between the patches (a spacing too
  small for the substrate) and warns from 64 elements.

**Any element.** With Element = *3D design of the project*, the element is a 3D design you made before (an
inset-fed patch from the Design Wizard, a circular patch, an own design) with one port: a vertical port sheet on
its edge where the feed line attaches. Tune it alone first. The wizard then makes:

* `<name>_Elements`: N × M copies of it on the array's board (its own substrate and ground are left out) with a
  lumped port each; the copies share one set of its variables (`El_Lp`, ...), so a tuned value is set once.
* the corporate feeds and `<name>_Feed` as above (Edit Sources > From Circuit works with any element).
* `<name>_Array` when the tree fits: the H-tree with the design as an EM block at every leaf (block property
  `OwnBoard = False`). An element fed from the side is mirrored in every second column (Arrangement: Automatic);
  that is in phase only when its current runs along y. An element fed from below or above keeps its orientation:
  each row pair gets a tee beyond the feed points, and the tree needs room in the gaps (an inset-fed patch on
  RO4350B at 10 GHz with a short feed line fits from a spacing of about 0.75 wavelengths; a single row fits
  at 0.6). Rows fed from facing edges would radiate in opposite phase and are not made. When the lines come
  closer to an element than the clearance, the wizard says so and makes only the elements and the feeds.

**The feed network alone.** With Element = *None*, give the feed point (x, y from the centre of an element), the
direction the line leaves it in and, optionally, the element's width and length (the lines keep clear of it). The
wizard makes `<name>_Circuit`, the whole-array feed with port 1 at the input and ports 2 to N·M + 1 at the feed
points (row by row), and its 3D layout `<name>` (the board reaches one spacing beyond the lines). Any element
goes on it afterwards: in the circuit, an EM block of the element's 3D design in place of each port, at the same
spot (`OwnBoard = False`, `Mirror = True` in the mirrored columns), then Create 3D Layout; or draw the elements in
the 3D design. Elements from other wizards or tools combine with it this way.

### Phased array element

The element of a large, electronically steered flat panel (a satellite user terminal, a radar panel) is designed in
its lattice, never as a full model of the panel: the 3D design is a periodic unit cell (Primary / Secondary
boundaries, a Floquet port above the cell) with stacked circular patches, a driven patch on the substrate fed by two
orthogonal probes (ports 1 and 2) and a parasitic patch on a foam spacer (εr 1.07) for the bandwidth. The cell is
the infinite array: every element is driven alike with the phase of the scan direction, so the probes see the
active impedance with the coupling to all neighbours. The spacing is the largest without a grating lobe up to the
maximum scan angle at the highest frequency, d = λ/(1 + sin θ) for a square lattice and 2/√3 of that for a
triangular one (15 % fewer elements for the same aperture). Circular polarization drives the two probes 90° apart,
as the beamformer chip of every element does: the goals are the active reflections S11 ∓ jS12 and S22 ± jS21. The
scan angles are the variables `scan_theta` and `scan_phi`; the parametric setup `ScanCheck` solves the scan range
in the planes φ = 0° and 90°. The Floquet port stays at a fixed height above the tallest foam, and the optimization
is a conjugate gradient one (the derivative tuning model does not handle periodic cells yet). With *Scan angle of
the goals* above 0° the optimization solves every design at broadside and at that angle in both planes
(*Variations per evaluation* on the Optimizer tab) and sums the cost, so the element keeps its match over the scan
range instead of only at broadside; it takes three solves per design.

*Feed* chooses how the chip reaches the element. **Probes** are two vias from below into the driven patch.
**Aperture coupled (stripline)** feeds the driven patch through a crossed slot in the ground under its centre,
where the magnetic field of the patch mode is strongest: slot 1 (along y) couples the x polarization, slot 2 (along
x) the y polarization. Two striplines on two layers under the ground (line 1 along x, *h1* under the ground; line 2
along y, *h12* deeper; *h2* to the ground below) run from their ports across their slot into an open stub
`lst1`, `lst2`. Each line crosses its slot `lo` off the centre, so it never runs along under the other slot, where
it would shield that slot from the deeper line; the last quarter wave before each port is a transformer (`wt1`,
`wt2`). A via fence follows the slots and lines at a distance `g`: the striplines lie in narrow channels whose own
resonances are far above the band (a fence around the whole element makes a cavity that resonates in it, and two
offset slots side by side instead of a crossed slot couple too weakly). Nothing passes through the antenna layers,
the feed does not radiate, and the chip side is shielded by the ground under the striplines. In the model the
channel is the substrate inside the fence with ideal conducting walls; the ports are the vias from the line ends
down to the beamformer. The optimization tunes the slots `ls1`, `ls2`, the stubs and the transformers with the
patches and the foam. The Gerber export of the calculator then gives a five layer antenna board (L1 driven
patches, L2 ground with the slots, L3 line 1, L4 line 2, L5 ground with the clearances of the port vias), the fence
vias L2 to L5 and the port vias L3 and L4 to L5.

**Tools > Phased Array Calculator** makes the panel from the element: element positions (triangular or square
lattice, circular, hexagonal or rectangular outline), amplitude taper (uniform or circular Taylor), the phase of
every element for a beam (continuous or quantized to the bits of the phase shifters), the pattern cuts through the
beam, the gain over the scan angle, beamwidths, side lobes and grating lobes, EIRP and G/T. The gain is N times the
gain of an element in the infinite array, 4π A_cell/λ² cos θ (1 − |Γ(θ)|²) η, times the taper efficiency and the
loss of the quantized phases. *Load scan results* takes |Γ(θ)| in both planes and the efficiency η from the solved
`ScanCheck` of a unit cell (and its spacing and lattice); without it the element is ideal. The dialog exports the
element table (position, amplitude and the phase and phase shifter state of every beam, CSV) for the beamformer,
the copper of the panel as Gerber X2 and Excellon (antenna board: driven patches, ground plane with the probe
clearances, the plated probe drills; parasitic board; outlines) and makes a finite array check: 7 or 19 elements
of the cell as one 3D design with two ports per element and reports of the active reflection of the centre and an
edge element for the current beam, to compare with the unit cell at the same scan angle.

## AI assistants (MCP)

`list_structures` returns the catalogue: for every available structure the fields of its specification, what it
builds, how it is optimized and the default substrate. `create_structure(key, spec, material, height_mm, ...)`
does what the wizard does, for every structure, the ones with a designer of their own (rectangular patch,
hairpin, diplexer) included: for these the spec holds the fields of their designer, e.g.
`create_structure(key="hairpin", spec={"passband_ghz": [2.3, 2.6], "resonators": 3})`. The result names the
optimization to run: `run_simulation(design=..., optimization=...)` and `apply_optimization`.

## What comes next

The plan follows the order of the cards: the hairpin and interdigital filters, the matching networks with lumped
parts and the others.
