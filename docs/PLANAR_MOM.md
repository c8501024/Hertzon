# 2.5D MoM solver (in development)

Hertzon is getting a second full-wave solver for planar layouts: a 2.5D method-of-moments (MoM) solver,
developed in its own repository, [hertzon-mom](https://github.com/c8501024/hertzon-mom). It fills the gap
between circuit simulation (analytic models, milliseconds) and 3D FEM (whole structures, minutes). Planar
filters, couplers, feed networks and patch antennas are computed with full electromagnetic coupling in
seconds.

**Status:** research prototype, not yet part of the Hertzon application. The solver runs as a Python
package and from the command line.

## What it computes

- One metal layer on a grounded dielectric substrate, with conductor and dielectric loss
- Edge ports with the reference plane at the board edge, S-parameters renormalised to 50 Ω
- A whole frequency sweep from a few full solutions (reduced-basis method)
- Radiation pattern, directivity, gain and radiation efficiency over the infinite ground plane
- Optional GPU acceleration (CUDA) for large layouts

The substrate and the ground plane are laterally infinite, and enclosures or dielectric bodies are outside
the model. For those, the 3D FEM solver remains the right tool.

## Compared with 3D FEM

Full sweep with 201 frequency points. The FEM reference is Hertzon's adaptive 3D FEM; times are on four CPU
cores.

| Layout | MoM time | FEM time | Agreement |
|---|---|---|---|
| Patch antenna, 0.25 mm FR4 | 7 s | 95 s | same resonance (2.548 GHz) |
| Edge-coupled filter, 0.508 mm | 6–25 s | 421 s | 3-dB band within 0.6 % |
| Hairpin filter, 0.508 mm | 6–37 s | 458 s | lower edge 0.4 %, upper edge 1.6 % |

The longer MoM times are for the `accurate` mesh level, which refines along narrow slots between conductors.

![Hairpin filter: MoM and 3D FEM](screenshots/mom_hairpin.png)

## Example: a patch antenna in 25 seconds

An inset-fed patch for 2.45 GHz on 1.6 mm FR4. The patch size comes from the transmission-line model, and
the solver then sweeps the inset depth. Each of the six designs is a full-wave sweep and takes 2–3 s. The
best inset (9 mm) reaches −20 dB at 2.450 GHz, with 6.4 dBi directivity, 2.3 dBi gain and 40 % radiation
efficiency (the FR4 loss dominates).

![Patch antenna: inset depth sweep](screenshots/mom_patch_antenna.png)

The script is
[examples/patch_antenna.py](https://github.com/c8501024/hertzon-mom/blob/main/examples/patch_antenna.py) in the
hertzon-mom repository.
