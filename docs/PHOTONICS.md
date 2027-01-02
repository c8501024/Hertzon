# Integrated optics

Hertzon solves dielectric waveguides and small components of integrated optics, such as a silicon strip, a bend or a
directional coupler at 1550 nm, with the same 3D FEM as a microwave model. A wave port on the cross-section is the mode
solver: it gives the modes with their effective index, group index and fields, and it feeds the 3D model with them. A
[circuit](#circuits-of-components) joins such components with waveguides to an interferometer, a filter or a larger ring, and a cell
of a [chip layout](#chip-layouts) becomes such a component with its ports and mesh.

| Example | Content |
|---|---|
| `examples/Photonics_StripWaveguide.hzn` | Silicon strip, 500 nm x 220 nm in SiO2, as a 3D model with two ports; second design: the two modes of a coupler with a gap of 200 nm |
| `examples/Photonics_RibWaveguide.hzn` | The same core on a slab of 90 nm; the index against the width (Parametric *Width*) |
| `examples/Photonics_NitrideWaveguide.hzn` | Silicon nitride, 1 µm x 400 nm, quasi-TE and quasi-TM mode around 1550 nm and 1310 nm |
| `examples/Photonics_Bend90.hzn` | Bend of 90 degrees with a radius of 2 µm and its loss; the loss against the radius (Parametric *Radius*) |
| `examples/Photonics_DirectionalCoupler.hzn` | Two strips with a gap of 100 nm and S-bends to four ports; half of the power in each output at 1550 nm |
| `examples/Photonics_RingResonator.hzn` | A ring with a radius of 2.5 µm between two straight strips; through and drop port with the resonances from 1500 to 1600 nm |
| `examples/Photonics_GratingMirror.hzn` | One cell of a grating: silicon bars in air reflect more than 99 % of the light polarized across them from 1370 to 1660 nm |
| `examples/Photonics_Interferometer.hzn` | Circuit: fibres, a splitter, two arms of different length with a heater and a directional coupler |
| `examples/Photonics_LargeRing.hzn` | Circuit: a ring with a radius of 10 µm from its coupling region, solved in 3D, and waveguides |
| `examples/PhotonicChip.gds` | Layout, to import: a small chip with a splitter, a coupler, a crossing, a ring and a heater, each also as a cell |

`python examples/make_photonics.py` makes the projects and `make_chip_layout.py` the layout. All sizes of the projects are variables of the design.

## Wavelengths

Wherever a frequency is expected, a length with a unit is taken as the wavelength in vacuum: `1550nm` or `1.55um` as the
solution frequency, or as **Start** and **Stop** of a sweep. A sweep from wavelength to wavelength has even steps in
wavelength (its **Step** is a wavelength too, such as `10nm`).

The results are stored over frequency. Reports of light have the choice **X axis**: *Wavelength* in nm or *Frequency* in THz.
Without a choice a report shows what the sweep is given in. Export, markers and tables follow it. Solution Data, field plots
and messages show both.

## Materials

The dialog of a material has two optical models under **Frequency dependence**:

| Model | Values |
|---|---|
| Refractive index | n and the extinction k, the same at all wavelengths: ε<sub>r</sub> = (n − jk)² |
| Sellmeier | n² = 1 + Σ B<sub>i</sub> λ² / (λ² − C<sub>i</sub>²) with the B<sub>i</sub> as numbers and the C<sub>i</sub> as lengths (`68.4043nm,116.2414nm,9896.161nm`), and a constant k |

They take the place of the permittivity and the loss tangent. The power loss of a plane wave in the material is
α = 4πk/λ. The library has three materials at room temperature without loss:

| Material | n at 1550 nm | n at 1310 nm | Valid for | Source |
|---|---|---|---|---|
| `silicon_optical` | 3.4777 | 3.5039 | 1.36 to 11 µm (1310 nm lies just outside) | Salzberg and Villa 1957 |
| `silica_optical` | 1.4440 | 1.4468 | 0.21 to 6.7 µm | Malitson 1965 |
| `silicon_nitride_optical` | 1.9963 | 2.0031 | 0.31 to 5.5 µm | Luke et al. 2015 |

A deposited film differs from these values; use those of your process where you have them.

## Modes of a waveguide

1. Set the units to nm or um. Draw the cladding as a box and the cores in it, and a rectangle over the whole cross-section at
   each end. Bodies may be thinner than 100 nm.
2. Assign a **Wave Port** to each rectangle. **Number of modes** is how many of its modes are solved and shown in the results.
3. Give the setup the wavelength. With **Solve Ports Only** it is a 2D mode solver: no 3D solution, a few seconds.

Results per port mode, in reports, Output Variables and Solution Data:

| Quantity | Meaning |
|---|---|
| `Neff(1)` | effective index γ / (j k<sub>0</sub>), complex; the imaginary part is the loss |
| `Ng(1)` | group index n<sub>eff</sub> + f dn<sub>eff</sub>/df over the solved frequencies of a sweep (at least two), with the dispersion of the material |
| `Gamma(1)` | propagation constant in 1/m |

**Port Field Display** shows the fields of the modes. Their names say how they are polarized and give the index, for example
"P1 M1 (hybrid, 99 % E along x, even in x, even in z, n_eff 2.4587)" for the quasi-TE mode of a chip in the xy plane. *Even*
and *odd* describe the main component of E: in the mode of a coupler that is even in x both guides are in phase. The impedance
Zo of such a mode is its wave impedance, unless the port has an Integration Line for a voltage. Metal may end on the port
face as well, for example a heater above the core.

The coupling length of a directional coupler follows from the ports alone: with two modes on the cross-section of both
strips, L = λ / (2 (n<sub>1</sub> − n<sub>2</sub>)).

A **Parametric** setup shows the index over a size, as in the example of the rib. An **Optimization** finds the size for an
index, for instance the width for `re(Neff(1))` = 2.5: *Conjugate Gradient* comes close within about ten designs, *Latin
Hypercube + Nelder-Mead* meets the value to 0.0002 within about fifty. A design takes a few seconds with Solve Ports Only.

## Components in 3D

![Field in the directional coupler at 1550 nm: light enters one strip and leaves through both, half of the power each](screenshots/photonics_coupler.png)

- **Open walls.** The outer walls of the model are perfect conductors unless they have another boundary. Light radiated by a
  bend or a splitter then stays in the model and its loss comes out far too small; Validate says so. Assign **Radiation** to
  the outer faces of the cladding. It absorbs light with the index of the material at each face, and the ports may lie on the
  same faces. A **PML** on the cladding gives the same result; its layers continue the cladding (a thickness of `0.3um` and 2
  layers are enough here).
- **Stray light at the ports.** A port shows the light of its modes in the S-parameters and absorbs all other light that
  reaches its face, as an open wall does: what a bend or a splitter radiates, and modes of the guide that the port has not.
  One mode per port is therefore enough. Take two to see how much light goes into the second mode: a silicon strip of 500 nm
  has two for TE light at 1550 nm, and a splitter or a tight bend sends a few percent into the second one. The S-parameters of
  a port with several modes carry its name: `S(Out_M1,In_M1)`. Leave a few hundred nanometres of straight guide before a port,
  because the field close to a bend or a gap is not yet that of the guide.
- **Half models.** Where the cross-section is symmetric about the middle plane of the core, draw the upper half and put
  **Symmetry** on that plane: *Perfect H* for quasi-TE modes, *Perfect E* for quasi-TM. S-parameters and indices are the same
  with half of the elements. The bend, the coupler and the ring are made this way.
- **Mesh.** Give the longest edge in the cores and in the cladding with *Length Based Inside Selection*. 80 to 90 nm and 180
  to 200 nm are enough for the magnitudes of the S-parameters of silicon. For the wavelength of a resonance take 60 nm in
  the core, see [Accuracy](#accuracy).

Time and memory of a silicon strip (half model, 90 / 200 nm, one wavelength, two cores of a cloud server; each further
wavelength takes about as long):

| Length | Tetrahedra | Time | Memory |
|---|---|---|---|
| 1 µm | 3,000 | 9 s | 0.8 GB |
| 20 µm | 52,000 | 30 s | 3.8 GB |
| 40 µm | 103,000 | 55 s | 7.1 GB |

Components of some ten µm are practical on a desktop computer. The ring of the example with a radius of 5 µm instead of 2.5 µm
has 136,000 tetrahedra; a sweep takes more than 14 GB and about a minute per wavelength. Larger rings are solved
[from their parts](#a-ring-from-its-parts).

**Resonators** need an *Interpolating* sweep with fine steps. It solves as many wavelengths as it takes to find the resonances, in
the example of the ring (60,000 tetrahedra, 5 minutes and 8 GB) 25 for 1500 to 1600 nm in steps of 0.1 nm.

![Field in the ring at its resonance of 1546.3 nm: the light goes round the ring and leaves through the other waveguide](screenshots/photonics_ring.png)

## Circuits of components

![Interferometer as a circuit design and its two outputs over the wavelength](screenshots/photonics_circuit.png)

A [circuit design](CIRCUIT.md) joins waveguides, couplers and solved 3D components. The tab **Photonics** and the part library have
these parts:

| Part | Values | Model |
|---|---|---|
| Waveguide | length, loss in dB/cm, index | delay and loss of the length, from the effective index at a wavelength and the group index or from a solved design (**Index from**) |
| Phase Shifter | phase, loss | the same phase at every wavelength, such as that of a heater |
| Directional Coupler | K, loss | the part K of the power goes to the other guide, 90 degrees behind, at every wavelength |
| Splitter 1x2 | loss | half of the light to each output; backwards it combines two waves |
| Grating Coupler | loss, best wavelength, 3 dB bandwidth | fibre to chip, a Gaussian over the wavelength |

- **Wavelengths.** The first photonic part sets the sweep of a new circuit to 1500 to 1600 nm. A thousand wavelengths take about a
  second.
- **Connections.** Power Ports send and receive the light. All pins are matched: a port has no impedance here, and light that reaches
  a free pin leaves the circuit. Two pins meet at a point; the analysis refuses a third, because light is divided by a splitter or
  a coupler.
- **Index from a cross-section.** Solve the cross-section of the waveguide as a 3D design with **Solve Ports Only** over the
  wavelengths and drag it from the Project Manager into the schematic. It becomes a waveguide with this index and its dispersion.
  **Index from** lists all 3D designs with wave ports; the first mode of the first port counts.
- **3D components.** A 3D design with a solved sweep becomes a block with one pin per port, or per mode of a port with several. So the
  coupling of a real coupler over the wavelength replaces the constant K. The sweep of the block has to cover that of the circuit.
- **Tuning.** **Simulation > Tuning** has a slider for every variable and value ([docs](CIRCUIT.md#tuning)). In the example `phi`
  is the phase of the heater: 180 degrees swap the outputs.

### A ring from its parts

![A ring with a radius of 10 µm: the schematic, the field in the coupling region and the through and drop port over the wavelength](screenshots/photonics_large_ring.png)

Only where the ring runs beside the guide does it need 3D. In `Photonics_LargeRing` the design *Coupling* has the guide and ±32
degrees of a ring with a radius of 10 µm, with a port across each of the four ends. The circuit has it twice, above and below, and two
waveguides of 20 µm close the ring. The 3D sweep takes 4 minutes and 7 GB (74,000 tetrahedra, four cores), the circuit 4 s for
10,001 wavelengths. The resonances are 8.4 to 9.3 nm apart, as the group index says to 0.2 %. `R` and `theta` are project
variables, so that both designs follow them.

Cut the ring where the middle of the guide and that of the ring are 2 µm apart or more, so that each port sees only one of them. A
ring with a radius of 5 µm, solved in three ways with elements of 90 nm in the core:

| Ring with a radius of 5 µm | Tetrahedra | Memory | Resonance |
|---|---|---|---|
| In one piece | 136,000 | more than 14 GB | 1544.7 nm |
| Two halves in a circuit | 68,000 | 8.7 GB | 1544.7 nm |
| Coupling region and waveguides | 29,000 | 3.3 GB | 1545.0 nm |

The dropped power there is 0.91 to 0.95 in all three. The last resonance is the better one: in 3D a mesh of 90 nm gives the arcs an index
that is slightly too small ([Accuracy](#accuracy)), while the waveguides have that of the port. What they miss is the bend: its index
is higher than that of the straight guide, for this strip by 0.0007 at a radius of 5 µm, which moves the resonance by 0.1 nm. The
difference falls with the square of the radius.

## Chip layouts

![Import of a cell: the layers of the process, the guides with the numbers of their ports, and what will be made](screenshots/photonics_gds_import.png)

**File > Import GDS...** makes a design from a cell of a chip layout (GDSII or OASIS): bodies with heights and materials, the
cladding, ports, mesh, setup and reports, ready to solve. **File > Open Example > PhotonicChip** opens the dialog with a small
layout to try it with.

1. **Cell.** Components of gdsfactory and of the libraries of foundries are cells of their own. Of a whole chip import one
   component: choose its cell, or draw an area around it with **Shift + drag**. An area cuts the guides at its edge, best where
   they are straight.
2. **Process.** It says which layers guide light, between which heights and in which material. Hertzon chooses the one that
   knows most layers of the cell. Four are built in: gdsfactory (generic), SiEPIC EBeam, and CORNERSTONE in 220 nm silicon and in
   300 nm nitride. Every row of the table can be changed. A layer is written as in the file, `1/0`, or joined from several:
   `1/0 + 3/0` is both, `1/0 - 3/0` the first without the second, `1/0 & 3/0` where they overlap. **Save Process...** keeps the
   table under a name for later imports.
3. **Ports.** A guide that meets the edge of the cell or of the area at a right angle gets a wave port, with the number of its
   label (`o1`, `opt1`) if it has one. Uncheck ends that are none. Before each port the guide goes on for a straight **lead** of
   500 nm; the S-parameters are those of the component without it.
4. **Light.** The band and the polarization. With TE or TM alone only the upper half is solved where the layers allow it. A port
   has the one mode of this light and [absorbs](#components-in-3d) all other light. TM light in a model that is not halved needs
   more, because TE modes come before it, and in a rib modes of the film beside it too. The S-parameters then read
   `S(o2_M2,o1_M2)`, and the report says how to check the number. **Modes of each port** adds modes to the S-parameters, and
   **Fine mesh** is for the wavelengths of resonances ([Accuracy](#accuracy)).

The box *What will be made* counts the tetrahedra and names the memory before anything is made, and the report lists the layers
that are not loaded, such as heaters, metal and doping.

- **Curves.** A layout has corners only, every few nanometres in a bend. Hertzon draws them as arcs and lines at most 1.5 nm
  away: 16 pieces instead of 118 corners for an Euler bend. The mesh then follows the light and not the corners.
- **Cladding.** It reaches 7 decay lengths of the field beside the guides and 5.5 above and below them. Where that saves a
  quarter of the volume, as at a bend or a splitter, it goes along with the guides instead of filling the box around them.
- **Heights are variables** of the design, such as `Core_t`, as are `lead`, `side`, `above` and `below`, for a parametric sweep
  over the tolerance of a film. The outlines are fixed; what should change in them is changed in the layout.

**File > Export > GDS...** writes a design as a cell: each material and height on a layer of a process, its curves as corners
half a nanometre off at most, and a label at each port. Without the leads it is the component that the S-parameters describe,
and **Import GDS** reads it back with the same ports.

![The splitter of the example, imported and solved: the light enters on the left and leaves through both guides. Right its loss over the wavelength](screenshots/photonics_gds_splitter.png)

This is the cell `Splitter` of the example, imported without a change: 76,000 tetrahedra, 8 GB and 5 minutes on four cores for
the sweep over 100 nm. The light that does not arrive is radiated or in the second mode of the guides; the ports and the open
walls absorb it. In a [circuit](#circuits-of-components) a solved cell is a block with a pin for each port.

## Periodic structures

Films, gratings and photonic crystal slabs are solved as one cell: **Primary** and **Secondary** on its sides and a **Floquet
Port** above and below. With two modes a port has both polarizations, in the example `S(Below_TM00,Below_TM00)` with E across
the bars and `S(Below_TE00,Below_TE00)` with E along them. The scan angles of the Secondary boundaries tilt the incident light,
in the example with the variable `scan_theta`. The example solves 51 wavelengths in 14 s.

- **Substrate.** Leave **Medium permittivity** of the port empty: the port has that of the material behind it, such as the glass
  under a grating. The scan angle is the angle in air; in a material with the index n the light runs at sin θ / n.
- **Diffraction orders.** A period longer than the wavelength in the material (1073 nm in glass at 1550 nm), or a shorter one with
  tilted light, sends waves into other directions too. The log then names the orders and the **Number of modes** to set, two
  per order. `S(Below_TE10,Above_TE00)` is the order 1 and `S(Below_TEm10,Above_TE00)` the order −1 along the first period;
  |S|² is the power of an order that leaves the cell.

## How it is solved

- **Size.** The CAD kernel takes points closer than 0.1 µm for one point. From 10 THz up Hertzon therefore builds and solves the
  model 1000 times enlarged at 1/1000 of the frequency. Maxwell's equations give the same S-parameters and indices, and the
  window, the results and STEP files have the real size; only the lines of the mesher in the log show the enlarged one.
- **Ports.** Both E<sub>z</sub> and H<sub>z</sub> of an optical mode are large, so a port with one coefficient for the whole
  face loses about 20 % of the power of a silicon strip. Hertzon absorbs the mode with its full profile: in the example S11
  is below −55 dB and |S21| is 1.000. All other light meets the condition of an open wall (**Radiation**, first order): it
  passes at right angles to the port, and at 45 degrees 3 % of its power comes back.

## Accuracy

Silicon strips of 500 nm x 220 nm in SiO2 at 1550 nm (n = 3.4777 and 1.4440) against the 2D mode solver femwell:

| Mesh, core / cladding | n<sub>eff</sub> of one strip | n<sub>1</sub> − n<sub>2</sub> of two strips, gap 200 nm |
|---|---|---|
| 90 nm / not set | 2.4459 | 0.0210 |
| 90 nm / 200 nm | 2.4466 | 0.0209 |
| 60 nm / 150 nm | 2.4470 | 0.0207 |
| 60 nm / 100 nm | 2.4473 | 0.0205 |
| femwell | 2.4473 | 0.0205 |

The field outside the core decays within about 130 nm, so the cladding needs a mesh operation too. With Solve Ports
Only nothing refines the mesh; the adaptive passes of a 3D solution do. Other cross-sections, with the meshes of the examples
or finer:

| Cross-section | Hertzon | femwell |
|---|---|---|
| Strip at 1310 nm, first and second mode | 2.5619, 2.0768 | 2.5621, 2.0766 |
| Rib, slab of 90 nm, 1550 nm | 2.5694 | 2.5693 |
| Silicon nitride 1 µm x 400 nm, 1550 nm, quasi-TE and quasi-TM | 1.6380, 1.5672 | 1.6380, 1.5671 |

3D components of 220 nm silicon in SiO2 against MEEP (FDTD, 40 cells per µm, 30 for the splitters), at 1550 nm and the splitters over
the band:

| Component | Quantity | Hertzon | MEEP |
|---|---|---|---|
| Bend, 500 nm wide, radius 1 µm | loss | 0.44 dB | 0.42 dB |
| Bend, 500 nm wide, radius 2 µm | loss | 0.073 dB | 0.067 dB |
| Coupler, 450 nm wide, gap 100 nm, 3 µm long with S-bends | through / cross | −2.74 / −3.59 dB | −2.65 / −3.70 dB |
| Splitter of the example [chip layout](#chip-layouts) | loss at 1500 / 1550 / 1600 nm | 0.27 / 0.21 / 0.17 dB | 0.28 / 0.21 / 0.17 dB |
| Y splitter of gdsfactory (`mmi1x2_with_sbend`) | loss at 1500 / 1550 / 1600 nm | 0.25 / 0.15 / 0.16 dB | 0.25 / 0.15 / 0.17 dB |

The ring of the example has resonances at 1511.3, 1546.3 and 1583.0 nm. Their distances of 35.0 and 36.7 nm are within 1 % of
λ<sub>1</sub>λ<sub>2</sub> / (n<sub>g</sub> 2πR) with the group index of the straight guide. At the resonance the interpolating
sweep gives the transmitted and the dropped power to 0.005, compared with a direct solution.

The mesh changes the phase of the light a little, and with it the wavelength of a resonance. The silicon strip of the ring (450 nm x
220 nm) has the index 2.3551. In a 3D model it acts as if it were smaller:

| Longest edge in the core | Index in 3D | Shift of a resonance |
|---|---|---|
| 90 nm | 2.3517 | −1.2 nm |
| 70 nm | 2.3533 | −0.7 nm |
| 60 nm | 2.3546 to 2.3550 | −0.2 to 0 nm |

With 60 nm the second resonance of the example is at 1547.5 instead of 1546.3 nm. That model has 102,000 instead of 60,000
tetrahedra and needs 7.7 instead of 4.8 GB at one wavelength.

Periodic structures at 1550 nm, a silicon film against the exact solution and the grating of the example against rigorous coupled
wave analysis (grcwa). TE is the polarization with E along the bars:

| Structure | Quantity | Hertzon | Reference |
|---|---|---|---|
| Film of 220 nm | \|S11\| | 0.0645 | 0.0639 |
| Film of 220 nm, 30 degrees, TE and TM | \|S11\| | 0.1338, 0.0980 | 0.1334, 0.0977 |
| Grating, TE and TM | reflected power | 0.5501, 0.9975 | 0.5491, 0.9975 |
| Grating, 10 degrees, TE and TM | reflected power | 0.5969, 0.9891 | 0.5960, 0.9902 |
| Bars of 600 nm x 220 nm every 1.2 µm on glass, light from the air, TE and TM | transmitted power, order 0 | 0.745, 0.513 | 0.747, 0.512 |
| | transmitted power, orders 1 and −1 each | 0.105, 0.193 | 0.104, 0.193 |

Scattering works as in the tutorial of the [radar cross section](TUTORIAL.md#4-radar-cross-section-of-a-sphere), with an
incident plane wave and a far field setup. Spheres with one wavelength of air around them, or 300 nm for the small one, against
the Mie series:

| Sphere | Forward | Backward | Scattered power |
|---|---|---|---|
| n = 2, diameter 300 nm, 600 nm | 0.02 dB | 0.14 dB | 0.3 % |
| Gold (n = 0.42, k = 2.35), diameter 100 nm, 550 nm | 0.04 dB | 0.05 dB | 0.7 % |

## Limits

- Leave about 1 µm of cladding around a silicon core, more for silicon nitride.
- Bends are solved as 3D components. Modes of a bend and the leakage loss into a substrate are not solved yet
  ([roadmap](ROADMAP.md#step-6-photonics)). A photonic circuit has no layout yet.
- The side walls of imported guides are vertical. Layers without light, such as metal, heaters and doping, are not imported.
- The sources are port modes, Floquet ports and a plane wave. There is no Gaussian beam yet, so the coupling of a fibre to a
  grating coupler cannot be solved.
- Derivative tuning is not available; use a parametric sweep or an optimization.
- With lumped elements or lumped ports the model is solved in its real size.
- A metal is described by its n and k at the wavelength, not by its conductivity. There is no Drude model and no table of
  values, so a sweep over wavelengths keeps the same n and k.
