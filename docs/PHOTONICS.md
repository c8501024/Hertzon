# Integrated optics

Hertzon solves dielectric waveguides and small components of integrated optics, such as a silicon strip at 1550 nm,
with the same 3D FEM as a microwave model. A wave port on the cross-section is the mode solver: it gives the modes with
their effective index, group index and fields, and it feeds the 3D model with them.

Example: `examples/StripWaveguide.hzn` (made by `python examples/make_photonics.py`) with a silicon strip of
500 nm x 220 nm in SiO2 and the cross-section of a directional coupler.

## Wavelengths

Wherever a frequency is expected, a length with a unit is taken as the wavelength in vacuum: `1550nm` or `1.55um` as the
solution frequency, or as **Start** and **Stop** of a sweep. A sweep from wavelength to wavelength has even steps in
wavelength (its **Step** is a wavelength too, such as `10nm`). The results are stored over frequency; the reports show
THz and Solution Data adds the wavelength. The model unit can be nm or um.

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

1. Draw the cladding as a box and the cores in it, and a rectangle over the whole cross-section at each end.
2. Assign a **Wave Port** to each rectangle. **Number of modes** is the number of modes solved and absorbed.
3. Give the setup the wavelength. With **Solve Ports Only** it is a 2D mode solver: no 3D solution, a few seconds.

Results per port mode, in reports and Output Variables:

| Quantity | Meaning |
|---|---|
| `Neff(1)` | effective index γ / (j k<sub>0</sub>), complex; the imaginary part is the loss |
| `Ng(1)` | group index n<sub>eff</sub> + f dn<sub>eff</sub>/df over the solved frequencies of a sweep (at least two), with the dispersion of the material |
| `Gamma(1)` | propagation constant in 1/m |

**Port Field Display** shows the fields of the modes. Their names say how they are polarized, for example "P1 M1 (hybrid,
99 % E along x, ...)" for the quasi-TE mode of a chip in the xy plane. The impedance Zo of such a mode is its wave
impedance, because there is no pair of conductors for a voltage.

The coupling length of a directional coupler follows from the ports alone: with two modes on the cross-section of both
strips, L = λ / (2 (n<sub>1</sub> − n<sub>2</sub>)).

## How it is solved

- **Size.** The CAD kernel takes points closer than 0.1 µm for one point. From 10 THz up Hertzon therefore solves the model
  1000 times enlarged at 1/1000 of the frequency. Maxwell's equations give the same S-parameters and indices, and all results
  are stored in the real size; only the messages of the mesher show the enlarged one.
- **Ports.** Both E<sub>z</sub> and H<sub>z</sub> of an optical mode are large, so a port with one coefficient for the whole
  face loses about 20 % of the power of a silicon strip. Hertzon absorbs the mode with its full profile: in the example S11
  is below −55 dB and |S21| is 1.000.

## Accuracy

Silicon strips of 500 nm x 220 nm in SiO2 at 1550 nm (n = 3.4777 and 1.4440) against the 2D mode solver femwell. The mesh
is given by the longest edge in the core and in the cladding (mesh operation *Length Based Inside Selection*):

| Mesh, core / cladding | n<sub>eff</sub> of one strip | n<sub>1</sub> − n<sub>2</sub> of two strips, gap 200 nm |
|---|---|---|
| 90 nm / not set | 2.4459 | 0.0210 |
| 90 nm / 200 nm | 2.4466 | 0.0209 |
| 60 nm / 150 nm | 2.4470 | 0.0207 |
| 60 nm / 100 nm | 2.4473 | 0.0205 |
| femwell | 2.4473 | 0.0205 |

The field outside the core decays within about 130 nm, so the cladding needs a mesh operation too. With Solve Ports
Only nothing refines the mesh; the adaptive passes of a 3D solution do.

## Limits

- The outer walls of the model are perfect conductors unless they have another boundary. Leave about 1 µm of cladding
  around a silicon core, more for silicon nitride.
- Bodies need more than 100 nm in every direction to be drawn (the window draws in real size).
- Derivative tuning is not available; use a parametric sweep.
- With lumped elements or lumped ports the model is solved in its real size.
- Modes of a bend and the leakage loss into a substrate are not solved yet ([roadmap](ROADMAP.md#step-6-photonics)).
- Metals at optical wavelengths are not described by their conductivity; there is no Drude model.
