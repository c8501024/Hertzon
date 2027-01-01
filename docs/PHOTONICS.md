# Integrated optics

Hertzon solves dielectric waveguides and small components of integrated optics, such as a silicon strip, a bend or a
directional coupler at 1550 nm, with the same 3D FEM as a microwave model. A wave port on the cross-section is the mode
solver: it gives the modes with their effective index, group index and fields, and it feeds the 3D model with them.

| Example | Content |
|---|---|
| `examples/Photonics_StripWaveguide.hzn` | Silicon strip, 500 nm x 220 nm in SiO2, as a 3D model with two ports; second design: the two modes of a coupler with a gap of 200 nm |
| `examples/Photonics_RibWaveguide.hzn` | The same core on a slab of 90 nm; the index against the width (Parametric *Width*) |
| `examples/Photonics_NitrideWaveguide.hzn` | Silicon nitride, 1 µm x 400 nm, quasi-TE and quasi-TM mode around 1550 nm and 1310 nm |
| `examples/Photonics_Bend90.hzn` | Bend of 90 degrees with a radius of 2 µm and its loss; the loss against the radius (Parametric *Radius*) |
| `examples/Photonics_DirectionalCoupler.hzn` | Two strips with a gap of 100 nm and S-bends to four ports; half of the power in each output at 1550 nm |
| `examples/Photonics_RingResonator.hzn` | A ring with a radius of 2.5 µm between two straight strips; through and drop port with the resonances from 1500 to 1600 nm |
| `examples/Photonics_GratingMirror.hzn` | One cell of a grating: silicon bars in air reflect more than 99 % of the light polarized across them from 1370 to 1660 nm |

`python examples/make_photonics.py` makes them. All sizes are variables of the design.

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
2. Assign a **Wave Port** to each rectangle. **Number of modes** is the number of modes solved and absorbed.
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
- **Stray light at the ports.** A port absorbs the modes it solves. Other light that reaches its face is reflected there. When
  the result changes with the distance between bend and port, give the ports more modes: in the bend example eight, that of the
  strip and seven of the cladding behind the port face. The S-parameters of a port with several modes carry its name:
  `S(Out_M1,In_M1)`.
- **Half models.** Where the cross-section is symmetric about the middle plane of the core, draw the upper half and put
  **Symmetry** on that plane: *Perfect H* for quasi-TE modes, *Perfect E* for quasi-TM. S-parameters and indices are the same
  with half of the elements. The bend, the coupler and the ring are made this way.
- **Mesh.** Give the longest edge in the cores and in the cladding with *Length Based Inside Selection*. 80 to 90 nm and 180
  to 200 nm are enough for the S-parameters of silicon.

Time and memory of a silicon strip (half model, 90 / 200 nm, one wavelength, two cores of a cloud server; each further
wavelength takes about as long):

| Length | Tetrahedra | Time | Memory |
|---|---|---|---|
| 1 µm | 3,000 | 9 s | 0.8 GB |
| 20 µm | 52,000 | 30 s | 3.8 GB |
| 40 µm | 103,000 | 55 s | 7.1 GB |

Components of some ten µm are practical on a desktop computer. The ring of the example with a radius of 5 µm instead of 2.5 µm
has 136,000 tetrahedra and takes 11.6 GB and about a minute per wavelength. A ring of 100 µm is too large.

**Resonators** need an *Interpolating* sweep with fine steps. It solves as many wavelengths as it takes to find the resonances, in
the example of the ring (60,000 tetrahedra, about 6 min) 25 for 1500 to 1600 nm in steps of 0.1 nm.

![Field in the ring at its resonance of 1546.3 nm: the light goes round the ring and leaves through the other waveguide](screenshots/photonics_ring.png)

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
  is below −55 dB and |S21| is 1.000.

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

3D components at 1550 nm against MEEP (FDTD, 40 cells per µm), silicon of 220 nm in SiO2:

| Component | Quantity | Hertzon | MEEP |
|---|---|---|---|
| Bend, 500 nm wide, radius 1 µm | loss | 0.45 dB | 0.42 dB |
| Bend, 500 nm wide, radius 2 µm | loss | 0.074 dB | 0.067 dB |
| Coupler, 450 nm wide, gap 100 nm, 3 µm long with S-bends | through / cross | −2.77 / −3.62 dB | −2.65 / −3.70 dB |

The ring of the example has resonances at 1511.3, 1546.3 and 1582.9 nm. Their distances of 35.0 and 36.6 nm are within 1 % of
λ<sub>1</sub>λ<sub>2</sub> / (n<sub>g</sub> 2πR) with the group index of the straight guide. At the resonance the interpolating
sweep gives the transmitted and the dropped power to 0.005, compared with a direct solution.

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
  ([roadmap](ROADMAP.md#step-6-photonics)), nor are GDS files and circuits of photonic components.
- The sources are port modes, Floquet ports and a plane wave. There is no Gaussian beam yet, so the coupling of a fibre to a
  grating coupler cannot be solved.
- Derivative tuning is not available; use a parametric sweep or an optimization.
- With lumped elements or lumped ports the model is solved in its real size.
- A metal is described by its n and k at the wavelength, not by its conductivity. There is no Drude model and no table of
  values, so a sweep over wavelengths keeps the same n and k.
