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
Zo of such a mode is its wave impedance, because there is no pair of conductors for a voltage.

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
  with half of the elements. The bend and the coupler are made this way.
- **Mesh.** Give the longest edge in the cores and in the cladding with *Length Based Inside Selection*. 80 to 90 nm and 180
  to 200 nm are enough for the S-parameters of silicon.

Time and memory of a silicon strip (half model, 90 / 200 nm, one wavelength, two cores of a cloud server; each further
wavelength takes about as long):

| Length | Tetrahedra | Time | Memory |
|---|---|---|---|
| 1 µm | 3,000 | 9 s | 0.8 GB |
| 20 µm | 52,000 | 30 s | 3.8 GB |
| 40 µm | 103,000 | 55 s | 7.1 GB |

Components of some ten µm are practical on a desktop computer, a ring of 100 µm is not.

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
