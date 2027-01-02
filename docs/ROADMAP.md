# Hertzon roadmap

Hertzon today is a frequency-domain 3D FEM simulator (FEM solver core: [EMerge](https://github.com/FennisRobert/EMerge)),
with adaptive meshing (hzAURA by default, Hertzon's local Delaunay mesher hzmesh, re-mesh),
curved elements, fast and interpolating sweeps, far field and RCS, optimization, parametric sweeps, Hertzon's own 2.5D
method of moments for boards, circuits, static fields, integrated optics, and an AI chat and an
MCP server with a Claude plugin for designing with an AI assistant. This roadmap describes how it
grows into an open simulation suite: time domain, low frequency, circuits, photonics, EMC and large metal structures,
built from open solvers under one user interface.

Suggestions and discussion are welcome in the [issues](https://github.com/c8501024/Hertzon/issues).

## In work

What is being worked on (January 2027). *In Hertzon* means: on the `dev` branch, and with the next release in the installers.

| Topic | State | Step |
|---|---|---|
| 3D method of moments for metal bodies of any shape: RCS of large structures, antennas on them | A first prototype runs, not part of Hertzon yet | [9](#step-9-3d-method-of-moments) |
| EMC of power boards: radiated emission against the limit lines | In Hertzon, experimental | [8.1](#step-8-emc-and-shielding) |
| Shielding of enclosures, cabinets and board-level shields | Concept | [8.2](#step-8-emc-and-shielding) |
| Topology optimization | Prototypes, not part of Hertzon yet | [1.6](#step-1-complete-the-rf-fem-workflow) |
| Tolerances: worst case and Monte Carlo | In Hertzon for circuits and Planar MoM | [1.7](#step-1-complete-the-rf-fem-workflow) |
| Frequency sweeps with one factorization for a whole band, sharper error estimates for the mesh | In Hertzon | [1.8](#step-1-complete-the-rf-fem-workflow) |
| openEMS (FDTD) as a further solver | Its packages for Windows, Linux and macOS are built, not part of Hertzon yet | [2](#step-2-openems-as-a-second-solver-ec-fdtd) |
| Photonics: components in 3D, chip layouts, circuits of components | In Hertzon | [6](#step-6-photonics) |
| Method of moments for photonic components | The solver works, not part of Hertzon yet | [6.7](#step-6-photonics) |

**Size** of a work package: **S** small, **M** medium, **L** large, **XL** several large packages.

## Overview

| Step | Topic | Solver / building block | Size |
|---|---|---|---|
| [0](#step-0-foundation-one-model-several-solvers) | Foundation: one model, several solvers | Hertzon | L |
| [1](#step-1-complete-the-rf-fem-workflow) | Complete the RF FEM workflow | EMerge | L |
| [2](#step-2-openems-as-a-second-solver-ec-fdtd) | openEMS as a second solver (EC-FDTD) | openEMS, CSXCAD | L |
| [3](#step-3-circuit-design) | Circuit design | Hertzon, ngspice, circuitRF | XL |
| [4](#step-4-electrostatics-magnetostatics-and-dc-conduction) | Electrostatics, magnetostatics and DC conduction | EMerge | L |
| [5](#step-5-low-frequency-dynamics-and-thermal-coupling) | Low-frequency dynamics and thermal coupling | Elmer FEM | XL |
| [6](#step-6-photonics) | Photonics | EMerge, gdstk, hertzon-mom, openEMS / MEEP | XL |
| [7](#step-7-platform) | Platform (runs alongside from step 2 on) | Hertzon | L |
| [8](#step-8-emc-and-shielding) | EMC and shielding | hertzon-mom, EMerge | L |
| [9](#step-9-3d-method-of-moments) | 3D method of moments for large metal structures | own solver | XL |

Frequency coverage once all steps are done:

| Range | Typical use | Step |
|---|---|---|
| DC to ~100 MHz | capacitance and inductance matrices, forces, coils, motors | 4, 5 |
| DC to ~100 GHz | circuits, S-parameter networks, SPICE | 3 |
| ~100 MHz to ~300 GHz | RF FEM (today) | 1 |
| ~10 MHz to ~THz | broadband time domain, TDR | 2 |
| 30 MHz to 1 GHz | radiated emission of boards | 8 |
| ~10 MHz to ~100 GHz | large metal structures: RCS, antennas on them | 9 |
| ~30 THz to ~1 PHz (1550 nm = 193 THz) | integrated optics | 6 |

The limits are not sharp: what matters is the size of the structure compared to the wavelength.

## Dependencies

```mermaid
flowchart LR
  S0["0 Foundation"] --> S1["1 RF FEM complete"]
  S0 --> S2["2 openEMS"]
  S0 --> S3["3 Circuit design"]
  S0 --> S4["4 Statics"]
  S1 -- "dispersive materials" --> S2
  S1 -- "terminal solution" --> S3
  S4 -- "RLGC extraction" --> S3
  S4 --> S5["5 LF dynamics, thermal"]
  S3 -- "winding circuits" --> S5
  S1 -- "periodicity, materials" --> S6["6 Photonics"]
  S2 -- "optical FDTD" --> S6
  S3 -- "device S-matrices" --> S6
  S2 --> S7["7 Platform"]
  S5 --> S7
  S1 -- "planar MoM, plane waves" --> S8["8 EMC and shielding"]
  S0 --> S9["9 3D MoM"]
  S1 -- "FEM inside, boundary elements outside" --> S9
```

Step 0 is on the critical path of every further solver. Steps 1 to 4 run largely in parallel. Photonics has started with the 3D
FEM and the circuits; its larger devices wait for the FDTD of step 2.

## Step 0: Foundation, one model, several solvers

Today EMerge is wired into the solve flow (`hertzon/solver/run.py`, `bridge.py`), and the Planar MoM has a bridge of its
own (`planar.py`). Before openEMS and the 3D method of moments arrive, Hertzon needs a layer that says what a solver can do, and
a result format that reports read regardless of the solver.

- [ ] **0.1 Solver interface (M).** A backend class reports its solution types, boundaries,
  excitations and mesh type. The Validation Check and the dialogs only offer what the selected backend
  supports. EMerge becomes the first backend.
- [ ] **0.2 Common result format (M).** Network data over frequency, time signals, fields on
  tetrahedral or rectilinear grids, scalar values (C, L, R, force, n<sub>eff</sub>). Reports and field
  plots read only this format. *Needs 0.1.*
- [ ] **0.3 Stable face assignment and coordinate systems (L).** Ports and boundaries stay on the
  right face when the geometry changes or the solver is switched. Relative, face and object coordinate
  systems exist already.
- [ ] **0.4 Solution management for all solvers (M).** Mark results as out of date after a change,
  parametric sweeps for every solver, job queue. *Needs 0.2.* Done so far: results of a changed design are marked, and
  parametric sweeps run with the 3D FEM, Planar MoM, circuits and the static solvers. Open: the job queue.
- [ ] **0.5 Cross-solver benchmark suite (S–M).** The same models with several solvers, against
  analytic results, the Mie series and measurements. It grows with every step. *Needs 0.2.* Done so far: Hertzon Bench with
  its references ([BENCHMARKS.md](BENCHMARKS.md)), and Planar MoM against the 3D FEM
  ([PLANAR_MOM.md](PLANAR_MOM.md#compared-with-3d-fem)).

## Step 1: Complete the RF FEM workflow

The FEM core stays the centrepiece. These packages close the remaining gaps of a typical FEM workflow
(see [FEATURE_MATRIX.md](FEATURE_MATRIX.md)) and provide building blocks for later steps. Changes that
touch the EMerge core should go upstream to EMerge, so that Hertzon does not depend on a fork.

- [ ] **1.1 Terminal solution (M–L).** Terminal transformation, port field display, Z<sub>0</sub> and
  γ as report quantities, ports-only solve. *Used by step 3.* Done so far: all of it in Hertzon, with
  differential pairs, and wave ports with several signal conductors (orthogonal port modes, each absorbed
  with its own propagation constant, see [EMERGE_CHANGES.md](EMERGE_CHANGES.md)).
- [ ] **1.2 Periodic boundaries (L).** Primary/secondary boundaries, Floquet ports, impedance
  multiplier for symmetry. Done so far: periodic cells from Primary / Secondary pairs with scan angles or
  phase delays, Floquet ports with TE00, TM00 and grating modes, the impedance multiplier. Open: rotated
  periodicity. *Used by arrays, metamaterials and step 6 (grating couplers).*
- [ ] **1.3 Dispersive and anisotropic materials (M).** Debye, Djordjevic-Sarkar, Drude/Lorentz,
  tensors. *Used by steps 2 and 6.* Done so far: Debye and Djordjevic-Sarkar, refractive index and Sellmeier for light, tensors.
  Open: Drude and Lorentz models, tables of measured values.
- [ ] **1.4 Field post-processing (M–L).** Fields calculator, losses, quality factor Q, field export,
  antenna parameter table, near field. Done so far: the Fields Calculator with equations of the fields and
  S-parameters, Fields reports, losses, energies and Q from its library, the antenna parameter table and
  near-field lines. *Used by step 5 (thermal).*
- [ ] **1.5 Modeler and usability (M).** Interactive move/rotate, measure tools, clickable messages,
  report axes, more modeler operations. Done so far: arcs and splines in polylines, report markers,
  object groups, box selection.
- [ ] **1.6 Topology and free-form optimization (L–XL).** Let the solver find the shape instead of
  only tuning given dimensions. Topology: a design region (e.g. a metal layer of a filter or an
  antenna) as a density field, filtered and projected towards metal or no metal.
  Free form: the boundary of an object described by control points or splines that move along the
  surface normal. Both are driven by adjoint sensitivities from the solution: one extra solve per
  objective gives the gradient for all design variables, so thousands of variables stay affordable.
  Without gradients, genetic algorithms and surrogate models (kriging) remain as fallback. Results are
  exported as geometry (STEP, Gerber). In work with prototypes, not part of Hertzon yet. *Needs adjoint and
  gradient support in EMerge (system matrix and its derivative with respect to the material per
  element, to be agreed upstream), parametric geometry with stable face assignment (0.3), the
  existing optimizer (`hertzon/solver/optimize.py`) and a fixed or morphing mesh so that
  sensitivities stay continuous between iterations.*
- [ ] **1.7 Tolerances (M).** What a design does when its dimensions and materials are off by their tolerances. Done so far, for
  circuits and Planar MoM designs: the limits of every tolerance alone and in all combinations, and Monte Carlo with random
  samples between them ([docs](CIRCUIT.md#tolerance)). Open: 3D FEM designs, and a library of manufacturing processes with their
  tolerances, like the one of the materials.
- [ ] **1.8 Speed and accuracy of the 3D FEM (L).** Done so far: error estimates that refine the mesh where the S-parameters need
  it, and frequency sweeps that mostly need one factorization for the whole band ([docs](EMERGE_INTEGRATION.md)). Open: models
  that do not fit into the memory of one computer (7.1).

## Step 2: openEMS as a second solver (EC-FDTD)

[openEMS](https://openems.de) solves Maxwell's equations with EC-FDTD on a rectilinear grid in the
time domain. One run with a Gaussian pulse gives the whole band, plus time signals that FEM does not
provide. The same model from the Hertzon modeler is solved by selecting another solver.

- [ ] **2.1 Geometry export to CSXCAD (M).** Primitives directly, everything else from OpenCASCADE as
  polyhedra, conductors as sheets, materials from the library. *Needs 0.1.*
- [ ] **2.2 Automatic rectilinear grid (M–L).** The counterpart of adaptive meshing: grid lines on
  edges, third rule at metal edges, at most λ/20 in dielectrics, cell growth ≤ 1.5; convergence check
  by refining and comparing. *Needs 2.1.*
- [ ] **2.3 Excitations (M).** Lumped port, microstrip port, waveguide port, plane wave; pulse width
  from the sweep band, stop at −40 to −50 dB remaining energy; PML and Mur boundaries. *Needs 2.1.*
- [ ] **2.4 Results (M).** S-parameters by FFT, a new report type for time signals and TDR, NF2FF
  far field, field dumps in the format of 0.2. *Needs 0.2.* For linear structures there is a TDR report from
  the S-parameters of a sweep already (Results > Create TDR Report).
- [ ] **2.5 Packaging (S–M).** The installers fetch openEMS, the same way they fetch EMerge today. Done so far: packages of
  openEMS and CSXCAD for Windows, Linux and macOS, built and tested with the tests of openEMS. Open: the installers.
- [ ] **2.6 Cross-validation (S).** FEM against FDTD on the microstrip, patch and hairpin filter
  examples, as part of the suite in 0.5. *Needs 2.4.*

## Step 3: Circuit design

A circuit design type in the project, next to the 3D designs, with its own schematic editor. 3D
designs are placed on the schematic as linked blocks with pins and stay linked: when the 3D design is
solved again, the circuit follows.

**Status:** the linear part is in Hertzon: circuit designs with a schematic editor, the part
library with microstrip, coplanar, stripline and coaxial lines, junctions and vias, 3D designs and Touchstone
files as blocks, the linear S-parameter analysis with its own network solver, tuning, parametric sweeps and optimization, the
schematic to 3D layout and back, and MCP tools for circuits ([CIRCUIT.md](CIRCUIT.md)). Diodes and transistors work with ngspice
and circuitRF, two programs that are installed separately. Ticked items below are done; the notes say what is still open.

- [x] **3.1 Circuit design and schematic editor (L).** New design type in the project tree; schematic
  with wires, pins, ports, ground and variables; undo and redo; the same properties panel as in the 3D
  designs. *Needs 0.1.*
- [x] **3.2 Component library (M).** R, L, C, ideal and lossy transmission lines, microstrip,
  stripline and coax models, S-parameter blocks from Touchstone files, sources and probes.
  *Needs 3.1.* Done without sources and probes; microstrip junctions, coplanar lines, vias and a full-wave
  line model came on top.
- [ ] **3.3 Dynamic link (M).** A 3D design placed as a block with one pin per port or terminal. It
  follows the 3D solution and its variables, so parametric sweeps and optimization run across both.
  *Needs 3.1, 0.4; terminal pins need 1.1.* Partly done: a 3D design is a block with its solved
  S-parameters (also from another project file) and is built into the 3D layout with its geometry; its
  variables do not reach the circuit yet.
- [x] **3.4 Linear frequency-domain analysis (M).** S, Y and Z of the whole schematic over
  frequency, sweeps, tuning with sliders, reports as in the 3D designs. Network algebra with
  scikit-rf. *Needs 3.1, 0.2.* Done with Hertzon's own nodal solver.
- [x] **3.5 Push excitations (M).** Port voltages and currents from the schematic go back to the 3D
  design, which then shows fields and far field of the loaded structure. Edit Sources (magnitude and
  phase per port) in the 3D design as the simple form. *Needs 3.3, 3.4.* Done as that form: Edit Sources >
  From Circuit (MCP `set_sources` `from_circuit`) takes the waves a feed network sends into the ports of the
  3D design's EM block, coupling and mismatch included; one set of powers and phases for all frequencies.
- [ ] **3.6 Transient analysis (L).** S-parameter blocks as passive macromodels (vector fitting with
  passivity enforcement), ngspice as the transient engine, eye diagrams and TDR. *Needs 3.4.*
- [ ] **3.7 Harmonic balance (L).** Nonlinear components such as diodes and transistor models, for amplifiers and mixers.
  *Needs 3.4.* Done so far: the bias point and the S-parameters about it with ngspice, harmonic balance with one tone and mixers
  with circuitRF ([docs](CIRCUIT.md#nonlinear-devices)). Open: two tones with the model cards of transistors, and noise.
- [ ] **3.8 Netlist exchange (S–M).** SPICE netlist and Touchstone import and export, MCP tools for
  circuit designs. *Needs 3.1.* Touchstone import and export and the MCP tools are done; SPICE netlists are
  open.

## Step 4: Electrostatics, magnetostatics and DC conduction

Quasi-static fields: capacitances, inductances, forces, current paths. They are solved with EMerge and refined with hzAURA,
like the 3D designs at high frequency. For what EMerge does not cover, [GetDP](https://getdp.info) remains an option: it works
directly with gmsh, which Hertzon already uses, and is licensed like Hertzon.

- [ ] **4.1 Electrostatics and DC conduction (M–L).** Capacitance matrix, field strength and breakdown
  margin, resistance and current density in traces. *Needs 0.1, 0.2.* Electrostatics is in (solution type
  *Electrostatic*, solved with the scalar Poisson solver of EMerge, adaptive with hzAURA and a
  Zienkiewicz-Zhu estimator on D), and DC conduction (solution type *DC Conduction*: conductance and
  resistance matrix, current density, power) the same way.
- [ ] **4.2 Magnetostatics (L).** Inductance matrix, force and torque (Maxwell stress tensor, virtual
  work), permanent magnets, nonlinear B-H curves. *Needs 4.1.* Linear magnetostatics is in (solution type
  *Magnetostatic*, EMerge's vector potential module: coils around an axis or between two terminal faces,
  permanent magnets, iron as a material permeability, inductance matrix, flux linkage, DC resistance, adaptive
  with hzAURA and a Zienkiewicz-Zhu estimator on H). Still open: force and torque, nonlinear B-H curves.
- [x] **4.3 Adaptive meshing for scalar problems (M).** Based on hzmesh or AURA. *Needs 4.1.* (hzAURA with the
  energy-norm estimator, in the electrostatic solver.)
- [ ] **4.4 Extraction into circuits (M).** RLGC parameters of lines and packages from 4.1 and 4.2 as
  components in the circuit design. *Needs 4.1, 4.2, 3.2.*

## Step 5: Low-frequency dynamics and thermal coupling

[Elmer FEM](https://www.elmerfem.org) adds eddy currents, nonlinear magnetics, rotating machines and
heat transfer.

- [ ] **5.1 Eddy currents, time-harmonic (L).** Skin and proximity effect, winding and core losses,
  induction heating (A-V formulation). *Needs 4.2.*
- [ ] **5.2 Transient with motion (XL).** Motors and actuators, windings coupled to a circuit.
  *Needs 5.1, 3.6.*
- [ ] **5.3 Thermal coupling (M).** Losses from 5.1 and from the RF solution as heat sources,
  temperature field with Elmer. *Needs 5.1, 1.4.*

## Step 6: Photonics

Integrated optics at 1550 nm needs wavelengths instead of frequencies, dielectric waveguides without
metal, and clean termination of open structures. EMerge's port mode solver already solves 2D eigenvalue
problems for wave ports and is the natural starting point.

- [x] **6.1 Optical units and materials (S–M).** µm and nm, wavelength instead of frequency,
  refractive index n and k, Sellmeier models ([docs](PHOTONICS.md)). *Needs 1.3.*
- [ ] **6.2 2D mode solver (L).** n<sub>eff</sub>, group index n<sub>g</sub>, mode profiles, bend
  modes, leakage loss; robust PMLs with complex coordinate stretching at high index contrast. Extend
  EMerge's port mode solver or use femwell. *Needs 6.1.* Done with EMerge's port mode solver: n<sub>eff</sub>,
  n<sub>g</sub> and mode profiles ([docs](PHOTONICS.md)). Open: bend modes, leakage loss and PMLs on the port face.
- [x] **6.3 GDS import with layer stack (M).** Cells of GDSII and OASIS files with the layers of a process as designs with ports
  and mesh, and designs as cells, with gdstk ([docs](PHOTONICS.md#chip-layouts)). The components of gdsfactory and of foundry
  libraries come as layouts. *Needs 0.3.*
- [ ] **6.4 3D devices (L).** FEM for compact structures such as ring resonators, couplers and grating
  couplers (with periodicity from 1.2); FDTD for larger ones through openEMS or MEEP. *Needs 1.2, 2.* Started: bends,
  directional couplers and small rings up to some ten µm and gratings as periodic cells with the 3D FEM, compared with
  MEEP and RCWA ([docs](PHOTONICS.md#accuracy)), and larger rings from their coupling region and waveguides in a circuit
  (6.6). Open: grating couplers and FDTD.
- [ ] **6.5 Eigenmode expansion (L).** For long, slowly varying structures such as tapers and MMI
  couplers. *Needs 6.2.*
- [x] **6.6 Photonic circuits (M).** Device S-matrices as blocks in the circuit design from step 3
  ([docs](PHOTONICS.md#circuits-of-components)). *Needs 3.4, 6.4.*
- [ ] **6.7 Method of moments for components (L).** Only the cores of the waveguides are meshed; the cladding and its layers are
  in the Green's function. That is fast for bends, couplers, splitters and rings on one layer and takes less memory than the 3D
  FEM. Done so far: the solver in [hertzon-mom](https://github.com/c8501024/hertzon-mom), compared with the 3D FEM. Open: the
  designs in Hertzon.

## Step 7: Platform

Runs alongside the other steps once the second solver is in.

- [ ] **7.1 Cluster and remote solves (L).** MPI for large models; Palace as an option for very large
  FEM runs. Done so far (experimental): solving on another computer in the local network with the remote
  service, and on cloud servers that Hertzon creates for a session and deletes again (Hetzner Cloud tried;
  Amazon Web Services, Google Cloud and Microsoft Azure untested) ([REMOTE.md](REMOTE.md)). Open: MPI, Palace.
- [ ] **7.2 Coupled analyses (L).** Linked designs: EM, then thermal, then structural mechanics
  (CalculiX where needed).
- [ ] **7.3 Plugin interface for further solvers (M).** Builds on 0.1.
- [ ] **7.4 MCP for every solver (S–M).** Extend the existing tools (`set_setup`, `run_simulation`,
  `get_results`) with the solver choice and the new result types. It grows with every step: circuits, Planar MoM, static fields,
  EMC tests and chip layouts have their tools.

## Step 8: EMC and shielding

Does a device stay below the limits, and does its enclosure keep the fields in or out? The answers should come before the
measurement in the laboratory, from the same model as the rest of the design.

- [ ] **8.1 Radiated emission of power boards (L).** From the board file to the field at 3 m or 10 m against the limit line: the
  signals of the switches (also from an oscilloscope), all directions, the share of every source, and the currents and near fields
  at a peak. Done so far, experimental: all of this for the board alone, with the Planar MoM ([docs](EMISSION.md)). Open: cables and
  enclosures, the limits of vehicles (CISPR 25), the comparison with a measured board.
- [ ] **8.2 Shielding effectiveness (L).** Enclosures, cabinets and board-level shields with slots, seams, vents and cables.
  Plane waves from all directions and polarizations, as in a reverberation chamber, give the mean value and the spread of the
  shielding. First against known cases: a plate, and a box with a slot. Large cabinets with a power balance, or with step 9.
- [ ] **8.3 Currents in the copper (M).** Current density and losses in every layer of a power board, from direct current to the
  harmonics of the switching frequency. *Needs 8.1.*

## Step 9: 3D method of moments

For metal structures that are large compared to the wavelength: the RCS of vehicles and aircraft, antennas on them, reflectors and
wire antennas. The method of moments meshes only the surface of the metal, not the air around it. Any shape in metal and dielectric
can be solved with the 3D FEM today, as long as the model fits into the memory. Examples to test it with are welcome in
[#945](https://github.com/c8501024/Hertzon/issues/945).

- [ ] **9.1 Solver for metal bodies (L).** Surface currents on triangles, compressed for large models with characteristic basis
  functions. A first prototype runs, compared with the Mie series and the 3D FEM. Open: closed bodies at their inner resonances
  (combined field equation), losses, frequency sweeps.
- [ ] **9.2 3D MoM designs in Hertzon (L).** The same modeler, ports, plane waves, far field and RCS reports as in the 3D FEM.
  *Needs 9.1, 0.1.*
- [ ] **9.3 FEM and MoM together (XL).** An idea so far: the 3D FEM for the parts with fine details and dielectrics, and
  boundary elements on their surface in place of the air around them, which couple them to each other and to large metal.
  *Needs 9.1.*

## Outside these steps

Already in: Hertzon's own 2.5D method of moments for layered boards, since 0.5 also for small boards
with their real edge (solution type *Planar MoM*, experimental, [PLANAR_MOM.md](PLANAR_MOM.md)).

Not planned for now: asymptotic methods (SBR), board analysis for SI/PI and fluid dynamics. They can be added later as
backends through 7.3.

## Licences of the building blocks

Hertzon is GPL-2.0-or-later. All building blocks below can be used with it. When Hertzon is
distributed together with GPL-3.0 or Apache-2.0 components, the combined package is under GPL-3.0,
which the "or later" clause allows. Contributions to Hertzon should therefore keep the "or later"
wording. As with EMerge today, the installers fetch external solvers separately and Hertzon runs them
as separate processes.

| Building block | Used for | Licence | Use with Hertzon | Integration |
|---|---|---|---|---|
| EMerge, gmsh | FEM core, geometry | GPL-2.0-or-later | yes | as today |
| openEMS | EC-FDTD | GPL-3.0 | yes, package under GPL-3 | process, Python bindings |
| CSXCAD | geometry for openEMS | LGPL-3.0 | yes | Python bindings |
| GetDP | statics, eddy currents | GPL-2.0-or-later | yes | process, `.pro` files |
| Elmer FEM | LF dynamics, motion, thermal | GPL-2.0-or-later, library LGPL-2.1 | yes | process, `.sif` files |
| Palace | very large FEM runs | Apache-2.0 | yes, package under GPL-3 | process |
| ngspice | bias point and S-parameters of nonlinear devices, SPICE transients | BSD-3-Clause (modified BSD) | yes | process |
| circuitRF | harmonic balance | MIT | yes | process |
| Xyce | large SPICE runs (optional) | GPL-3.0 | yes, package under GPL-3 | process |
| scikit-rf | network algebra, vector fitting | BSD-3-Clause | yes | Python package |
| femwell | optical mode solver | GPL-3.0 | yes, package under GPL-3 | Python package |
| scikit-fem | FEM basis of femwell | BSD-3-Clause | yes | Python package |
| MEEP, MPB | optical FDTD, band diagrams | GPL-2.0-or-later | yes | process, Linux only |
| gdstk, gdsfactory | GDS import, PDKs | BSL-1.0, MIT | yes | Python package |
| KLayout | layout viewer (optional) | GPL-3.0-or-later | yes, package under GPL-3 | optional |
| CalculiX | structural mechanics | GPL-2.0-or-later | yes | process |
| hertzon-mom | planar boards, emission, photonic components | GPL-2.0-or-later | yes | as today |
| OpenMoM, OpenCBFM | 3D method of moments (the prototype follows them) | MIT | yes, with their notices | Python code |

Open points:

* **emsutil**, a dependency of EMerge, has no licence stated in its package (see
  [THIRD_PARTY.md](THIRD_PARTY.md)). This should be clarified with the EMerge author.
* **Intel MKL** (PARDISO, through EMerge) is free to redistribute but not open source. It is not part
  of the Hertzon installers.
* Licences must be checked again in each project's repository before it is integrated. This table is
  a technical overview, not legal advice.

## Risks

* **EMerge core.** Periodicity, the terminal solution and dispersive materials touch the EMerge core.
  What can go upstream should be agreed with the EMerge author early.
* **Windows packaging.** openEMS, Elmer, GetDP and ngspice are available for Windows; MEEP and Palace
  practically only for Linux. Optical FDTD is therefore planned through openEMS first.
* **Adjoint sensitivities.** Topology and free-form optimization (1.6) are only practical with
  gradients from the EMerge core. Without them, they stay limited to a few hundred variables.
* **Validation.** Every solver needs reference cases. The benchmark suite from 0.5 is part of every
  step, not an appendix at the end.
* **One application.** Several solvers must not mean several user interfaces. Step 0 decides whether
  Hertzon still feels like one program.

## Next steps

1. Design the solver interface and the result format (0.1, 0.2) and move EMerge to it as the first
   backend.
2. openEMS spike: export the microstrip example to CSXCAD, solve it with openEMS and compare
   S<sub>21</sub> with EMerge. This shows how large 2.1 and 2.2 really are.
3. 3D method of moments: closed bodies and frequency sweeps (9.1), then the designs in Hertzon (9.2).
4. Shielding: a plate and a box with a slot against known results (8.2).
5. Circuit design (step 3): the dynamic link of the design variables (3.3).
