# 2.5D MoM solver (Planar MoM, experimental)

Hertzon has its own second full-wave solver for planar layouts: a 2.5D method-of-moments (MoM) solver,
developed for Hertzon in its own repository, [hertzon-mom](https://github.com/c8501024/hertzon-mom). It fills the gap
between circuit simulation (analytic models, milliseconds) and 3D FEM (whole structures, minutes). Filters, couplers,
feed networks and printed antennas are computed with full electromagnetic coupling in seconds.

The setup option **Board** decides how the edge of the board is treated:

| Board | Substrate and ground | Good for | Whole analysis, examples below |
|---|---|---|---|
| **As drawn** (default) | end where they are drawn, with a ground of any shape or none | boards with one or more layers: antennas, also at the board edge, slotted grounds, vias, filters | 1 to 4 s, also with four copper layers, the 1×4 array 15 s |
| **Infinite** | have no edge | large arrays and feed networks, Wave Ports, E and H fields in the layers | 4 s, the 1×4 array too |

A new setup starts with *As drawn* wherever the design can be solved that way. For Wave Ports, for layers with different outlines and
for layouts of more than about 12,000 unknowns, such as arrays of 16 patches, it starts with *Infinite*, and the setup dialog
says why. Setups of projects saved before version 0.5.2 keep *Infinite* until you change them.

![Patch and inverted-F antenna on small boards, Planar MoM and 3D FEM](screenshots/planar_board.png)
*Two antennas on small boards, solved as drawn, with 3D FEM for comparison. The infinite board puts the resonance of the
patch 40 MHz too high and cannot represent the inverted-F antenna at the edge at all.*

It is the middle level of Hertzon's multi-fidelity design:

![The same filter as a circuit, with Planar MoM and with 3D FEM](screenshots/multi_fidelity.png)
*A 5 GHz edge-coupled filter on all three levels, four CPU cores. 3 dB band: circuit 4.780 to 5.201 GHz, Planar MoM
(board as drawn) 4.787 to 5.140 GHz, 3D FEM (6 passes) 4.783 to 5.145 GHz.*

**Status:** experimental, in Hertzon since 0.4.22 as the solution type *Planar MoM*, with boards as drawn since 0.5.0 and as the
default since 0.5.2, which also reads several layers. It also runs as a Python package and from the command line.

## Compared with 3D FEM

All times are for the whole analysis with its frequency sweep, from the start of the solver to the saved results, on four cores of a
cloud computer. Both solvers have the same model, frequencies and interpolating sweep. The time of the 3D FEM includes the
adaptive meshing.

### Small boards, as drawn

| Antenna on 1.6 mm FR4 | Planar MoM | 3D FEM (ΔS 0.02) | Resonance in GHz: MoM / FEM / fine FEM | Radiation efficiency at 2.45 GHz in %: MoM / FEM / fine FEM |
|---|---|---|---|---|
| Patch, board 40 × 40 mm | 1.3 s | 46 s | 2.439 / 2.432 / 2.435 | 54.1 / 52.4 / 52.4 |
| Patch, board 60 × 60 mm | 1.2 s | 45 s | 2.473 / 2.466 / 2.469 | 47.1 / 46.8 / 47.0 |
| Patch, substrate 40 × 40 mm on a ground of 60 × 60 mm | 1.4 s | 54 s | 2.475 / 2.467 / 2.470 | 48.4 / 47.8 / 48.2 |
| Inverted-F antenna 1 mm from the edge (example `PlanarInvertedF_2G4`) | 1.0 s | 22 s | 2.444 / 2.454 / 2.450 | 89.2 / 90.3 / 90.3 |

*Fine FEM* is a mesh refined far beyond the usual convergence, 87,000 to 126,000 tetrahedra. Against it, |S11| of the MoM
is within 0.06 over the whole band. The far field lies within 2 % of its peak from that of the 3D FEM in every direction, also
below the board and along it. The solver itself needs only 0.2 to 0.5 s of the MoM times, the rest is the start of the
program and the fields. On an Apple M5 Pro the first patch takes 1.4 s with the MoM, 0.15 s of it in the solver, and 12 s with the
FEM.

### Boards of several layers, as drawn

A patch fed through a slot: a line on the underside of 0.508 mm, a ground with a slot above it, the patch 1.6 mm above the ground,
board 50 × 50 mm. And an inverted-F antenna on a board of four copper layers, 30 × 45 mm and 1.5 mm thick, with the ground on all
four layers joined by vias.

| Antenna | Planar MoM | 3D FEM (ΔS 0.09 and 0.03) | Best match in GHz: MoM / FEM / fine FEM | Radiation efficiency in %: MoM / fine FEM |
|---|---|---|---|---|
| Patch over a slot, 4.2 to 5.6 GHz | 2 s | 40 s | 4.585 / 4.501 / 4.585 | 90 / 90 |
| Inverted-F antenna, four copper layers, 2 to 3 GHz | 4 s | 2 min 18 s | 2.398 / 2.405 / 2.405 | 88 / 89 |

S11 is within 0.09 of the fine FEM (58,000 and 124,000 tetrahedra) over the whole band. A via that takes a line from the top through
two grounds to the underside agrees within 0.05 from 3 to 3.75 GHz. The number of unknowns grows with the area of all copper
layers together and with the number of vias, the memory with the square of the unknowns. The antenna on four layers has 5,200 unknowns
with its 8 vias. With 65 vias along the edges of the ground it has 17,700 and takes 10 GB and three quarters of a minute.

### Filters, feed networks and arrays

| Layout | Planar MoM, as drawn | Planar MoM, infinite board | 3D FEM | Result: as drawn / infinite / 3D FEM |
|---|---|---|---|---|
| Edge-coupled filter, 0.508 mm | 4 s | 4 s | 7 min 15 s | 3 dB band 4.787 to 5.140 / 4.772 to 5.107 / 4.783 to 5.145 GHz |
| Hairpin filter, 0.508 mm | 1.4 s | 4 s | 6 min 32 s | 3 dB band 2.351 to 2.632 / 2.362 to 2.616 / 2.393 to 2.700 GHz |
| Patch antenna, 0.25 mm FR4 | 3 s | 4 s | 1 min 51 s | resonance 2.548 / 2.547 / 2.546 GHz |
| Patch antenna, 0.1 mm FR4 | 2 s | 10 min 28 s | 2 min 36 s | resonance 2.434 / 2.443 / 2.425 GHz |
| 1×4 patch array with feed network (example `PlanarPatchArray_10G`) | 15 s | 4 s | 4 min 16 s | resonance 9.98 / 9.99 / 9.98 GHz, gain 13.2 / 13.5 / 13.2 dBi |

On one dielectric layer *As drawn* is the closer model. On small boards it is as fast as the infinite board or faster, on boards of
several wavelengths it takes longer. The insertion loss of the edge-coupled filter is 1.8 / 1.9 / 1.8 dB, that of the
hairpin filter 1.3 / 1.4 / 1.1 dB, in the same order. More layouts of the Design Wizard, each with its own sweep:

| Layout | Planar MoM, as drawn | Planar MoM, infinite board |
|---|---|---|
| Six patch antennas, 2.45 to 24 GHz | 1 s | 2 to 5 s |
| Branch-line and coupled-line coupler, tee divider, quarter-wave transformer | 1 to 2 s | 2 to 4 s |
| Stub bandstop filter, 0.3 to 5.7 GHz | 4 s | 10 s |
| Stepped low-pass filter, 0.1 to 5.4 GHz | 6 s | 29 s |
| Series feed with four outputs, 2.2 to 2.7 GHz | 6 s | 13 s |
| Corporate feed with four outputs, 0.508 mm, 2 to 2.9 GHz | 21 s | 21 s |
| Corporate feed with four outputs, 1.6 mm FR4, 8 to 12 GHz | 18 s | 8 s |

The six patches were also solved with 3D FEM, in 23 s to 2 min 42 s: S11 of the board as drawn is closer to it on all six. A board
of several wavelengths has much substrate to mesh, so the infinite board is the faster one for the array above and for the
last feed. This feed radiates from its thick board: as drawn all S-parameters are within 0.11 of the 3D FEM, which needs
1 min 47 s, on the infinite board within 0.32.

The 3D FEM of both filters ended at the memory limit of the computer (15 GB), at ΔS 0.03 and 0.06. A finer 3D FEM mesh
puts the band of the hairpin filter at 2.374 to 2.676 GHz, closer to the MoM (dots below). The mesh level *Accurate* refines
along narrow slots between conductors. It moves the band edges of the two filters as drawn by 0.1 to 0.2 % and takes two
to three times as long.

![Hairpin filter: Planar MoM and 3D FEM](screenshots/mom_hairpin.png)

## In Hertzon: the Planar MoM solution type

Start page > 3D FEM > High frequency > Planar MoM, or Simulation > Solution Type > Planar MoM on an existing
3D design.
The 3D model stays as it is; at the start of an analysis Hertzon reads it as a layered board:

- **Layers**: the dielectric boxes stacked in z (one material per layer, no gaps). An air box, Radiation and
  PML boundaries are not used.
- **Metal**: horizontal faces with a Perfect E or Finite Conductivity boundary (traces, patches, grounds, inner
  planes). The metal is smooth: a surface roughness of the boundary is not used, and Validate says so.
- **Vias**: conductor cylinders between two metal levels, to a trace or to a ground plane.
- **Ports**: a Lumped Port on a vertical face from a trace down to the plane below; the line must leave the port on
  one side, in any horizontal direction. The reference impedance is the port impedance.

What more a board can have depends on the setup option *Board*, see [boards as drawn](#boards-as-drawn) and
[infinite boards](#infinite-boards). What the planar solver cannot represent (lumped elements, dielectric bodies that are not
layers, anisotropic materials, de-embedding) stops the analysis with a list; Simulation > Validate shows the
same list before the solve. The setup has the solution frequency, the option *Board*, the mesh level and the sweeps; results are
S-parameters, port impedances and Touchstone files as for the 3D designs.

- **Mesh level**: *Fast*, the default, suits most designs. *Accurate* refines between coupled lines. *Coarse* is for whole boards with all
  their copper and *Board: As drawn*, where the outlines of pads, tracks and zones need more unknowns than the fields: it simplifies the
  outlines by up to a third of a triangle, but nets never touch and slots stay open. Use it for the [emission](EMISSION.md) of power boards, where
  it changed the level by 0.2 to 2 dB on the boards tested, and not for the S-parameters of filters and antennas. On a half bridge of 60 × 40 mm it has 2,399
  unknowns instead of 9,328.

- **Field plots**: Plot Fields offers the surface current on the metal (*Mag_Jsurf*, *ComplexMag_Jsurf*,
  *Vector_Jsurf*) at the solution frequency, with the port excitations of Edit Sources (1 W incident into
  each driven port, the other ports matched).
- **Reports**: Results > Create MoM Solution Data Report for S-parameters; far field and antenna parameter reports
  with an infinite sphere. Entries that need 3D FEM are greyed out, the tooltip says why.
- **E and H fields** (setup option *E and H fields*, off by default, for infinite boards): Plot Fields also shows Mag_E,
  ComplexMag_E, Vector_E and the same for H on cut planes, faces and objects, in the layers and above the board,
  at the solution frequency. They are computed from the currents and charges on the metal with the Green's
  functions of the layered board (on a matched microstrip the power through a cross-section is 1 W within
  4 %). They take a few seconds per port; close to metal edges the grid limits the detail, and via currents
  are not included.
- **Far field**: an infinite sphere gives the radiation pattern, directivity, gain and radiation efficiency, for a board as drawn in
  all directions. An infinite board radiates only upwards (its ground plane shields the lower half space), and not at all when a
  top ground plane covers it.
- **Tuning**: Derivative Tuning on a planar design is *Start Tuning*: every slider position solves the
  design again (seconds), and the reports on the tuned solution draw the result over the solved curves.
- **Optimization**: all optimizers run on planar designs. The *Derivative Trust Region* has no tuning model
  on a mesh here; each round samples its model with a few planar solves around the design (two per variable,
  in parallel, plus one per pair for up to three variables), so the wizard patch is matched in about half a
  minute.
- **MoM then FEM**: the Design Wizard offers the solver *FEM*, *MoM* or *MoM then FEM* for the printed
  antennas (rectangular, circular and circularly polarized patch, inverted-F antenna, UWB monopoles) and the side-fed patch
  element of an array (MCP `create_structure(solver=...)`). *MoM then FEM* adds a
  planar copy of the 3D design (`<name>_MoM`); its optimization (property *Planar MoM design (first stage)*)
  optimizes the goals on the copy first and then continues in 3D from that optimum, so the 3D optimization has
  little left to do.

### Boards as drawn

With the setup option **Board: As drawn**, the default, the board ends at its outline and the ground is as large as it is drawn,
with any shape or none at all.

Start with the example `examples/PlanarInvertedF_2G4.hzn`, an inverted-F antenna 1 mm from the edge of a 30 × 45 mm board with its
gain and efficiency over 201 frequencies, and the same model for 3D FEM
([tutorial](TUTORIAL.md#19-an-antenna-at-the-board-edge-with-planar-mom)).

- **Board**: one or more dielectric layers stacked without gaps, with the same outline of any shape, holes included, and metal
  on any of their faces. The dielectric needs vertical sides. The filling beside inner copper that the PCB stackup draws is
  read as a layer, too.
- **Ground**: the metal as it is drawn, on any face, also with slots, or none. The space around the board is open on all sides, with or
  without Auto Open, so a ground on the bottom must be drawn.
- **Vias**: conductor cylinders from one face of a layer to another. A via connects all metal it touches on its way; draw a
  hole around it where it shall pass through a plane. For boards with very many vias the setup option *Thin out vias closer than*
  solves only one of the vias that connect the same two copper areas within this distance (empty, the default: every via).
- **Ports**: Lumped Ports with a real impedance, either a vertical sheet from a ground to a line above or below it, or a flat
  sheet across a gap in the metal of one face, as inverted-F antennas on one face need it. No feed line is added outside the port.
- **Results**: S-parameters, surface currents of all faces, and the far field in all directions, also below the board.
  With *Save far fields (all frequencies)* in a sweep, gain and efficiency over frequency. With *More frequencies at narrow resonances* the
  solver looks at twenty times as many frequencies, which costs next to no time, and keeps those that a resonance between two frequencies of the
  sweep needs. The log says where the power goes: radiated, lost in the metal, lost in the substrate, reflected. With switching signals at the ports, the radiated
  emission against a limit line and the magnetic field over or under the board ([EMISSION.md](EMISSION.md)). E and H fields
  inside the board are not available.
- **Accuracy**: compared with fine 3D FEM meshes, resonances within about 0.3 % and the radiation efficiency within 2 points
  on the [boards tested](#small-boards-as-drawn). The conductor loss of microstrip lines is within about 10 % of the exact value.
  Where two ground planes both end at the edge of the board, the resonances of the space between them come out up to 0.8 %
  too low, with the planes 0.2 mm inside the edge 0.2 %.
- **Low frequencies**: from 1 kHz on. A ring of copper, 1 mm wide with a diameter of 20 mm, has 49.2 nH and 31.5 mΩ at 1 kHz
  (48.8 nH and 31.0 mΩ by formula), a printed coil with four turns on 40 × 40 mm 1.157 µH at 13.56 MHz (1.143 µH). The resistance
  of a line over a ground is within about 10 % of a calculation with the current resolved over the cross-section, from 1 kHz to
  30 MHz. For a trace far from all other metal it is up to 18 % too low between 10 and 30 MHz.
- **Error of the solution**: every sweep estimates it. A warning says where S may be off by more than 0.005, apart from the error
  of the mesh.

### Infinite boards

With **Board: Infinite** the layers and the ground plane go on without an edge.

- **Board**: any number of dielectric layers.
- **Ground**: a metal face that covers the whole board is a ground plane; the bottom one is required, or the outer boundary
  under the board. Half planes and slotted grounds are not possible.
- **Vias**: also from and to inner layers and planes.
- **Ports**: Lumped Ports from a line down to the plane below, and Wave Ports crossing one line, referred to the
  renormalisation impedance.
- **Results**: also E and H fields in the layers and above the board (setup option *E and H fields*).

## What it computes

- Metal on one or more layers of a grounded dielectric stack, with vias, conductor and dielectric loss
- Edge ports with the reference plane at the board edge, S-parameters renormalised to 50 Ω
- A whole frequency sweep from one factorised matrix and a small basis of solutions, on very large boards from a few of them;
  S agrees with a direct solution at each frequency to about 1e-4
- Large boards such as patch arrays: from 16,000 unknowns, or when the full matrix does not fit into the memory, the
  coupling of distant parts is compressed and solved iteratively with characteristic basis functions (CBFM). An
  array of 32 patches (39,819 unknowns) takes 38 s and 3 GB per frequency on four cores; its full matrix alone
  would need 25 GB. The method follows [OpenCBFM](https://github.com/RobMaaskant/CAESAR-OpenCBFM) by Rob Maaskant
- Radiation pattern, directivity, gain and radiation efficiency over the infinite ground plane
- Boards of finite size: one or more layers with metal on any face, ground of any shape, vias, lumped ports
- Optional GPU acceleration (CUDA) for large layouts

The substrate and the ground end at the board outline, or are laterally infinite with *Board: Infinite*.
Enclosures and dielectric bodies are outside the model. For those, the 3D FEM solver remains the right tool.

## Example of the Python package: a patch antenna in 11 seconds

An inset-fed patch for 2.45 GHz on 1.6 mm FR4. The patch size comes from the transmission-line model, and
the solver then sweeps the inset depth. Each of the six designs is a full-wave sweep and takes just over a second. The
best inset (9 mm) reaches −20 dB at 2.450 GHz, with 6.4 dBi directivity, 2.3 dBi gain and 40 % radiation
efficiency (the FR4 loss dominates).

![Patch antenna: inset depth sweep](screenshots/mom_patch_antenna.png)

The script is
[examples/patch_antenna.py](https://github.com/c8501024/hertzon-mom/blob/main/examples/patch_antenna.py) in the
hertzon-mom repository.
