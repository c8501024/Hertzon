# Hertzon feature overview

What Hertzon covers of a typical 3D frequency-domain FEM workflow (no asymptotic, integral-equation or
transient solvers), and how each step is done with the EMerge FEM engine underneath.

Legend: **✔** implemented and tested · **◐** implemented with limitations · **✖** not yet

## Project and design

| Function | In Hertzon | Status | Notes |
|---|---|---|---|
| Start page | File > New, at program start | ✔ | 3D FEM (Modal / Terminal / Eigenmode / Electrostatic / DC Conduction / Magnetostatic) or Circuit (Linear Network), units, project name; recent projects, examples, templates; *Show at startup*. Eddy currents, transient and harmonic balance shown greyed out (not yet) |
| Electrostatic design | Start page > 3D FEM > Low frequency > Electrostatic; Simulation > Solution Type | ✔ | Same modeler, project tree and menus as the high-frequency designs, without ports, sweeps, far fields and S-parameter results. Boundary *Ground* (0 V), excitations *Voltage* (a terminal of the capacitance matrix) and *Charge* (a floating conductor with a total charge); conductors are metals (PEC, σ ≥ 1 S/m), the rest is dielectric with its static permittivity. Adaptive passes until the stored energy and the capacitances change less than *Percent error*. Results: capacitance matrix, terminal charges, conductor potentials and energy in Solution Data > Capacitance; field plots of Voltage, Mag_E/Vector_E and Mag_D/Vector_D, for the excitations as set and for 1 V on each terminal |
| DC conduction design | Start page > 3D FEM > Low frequency > DC Conduction; Simulation > Solution Type | ✔ | Excitations *Voltage* and *Current*, boundary *Ground*; PEC bodies are electrodes, materials with a conductivity carry the current, insulators none. Solution Data > Resistance: conductance and resistance matrix, currents, potentials, dissipated power; field plots of Voltage, E and J |
| Magnetostatic design | Start page > 3D FEM > Low frequency > Magnetostatic; Simulation > Solution Type | ✔ | Excitations *Coil* (current per turn and turns; on an object: a winding around an axis, on two faces of one object: current from the first face to the second) and *Permanent Magnet* (remanence and direction), boundaries *Magnetic Symmetry* and *Magnetic Insulation* (outer faces: flux parallel); iron is a material with its permeability (linear). Adaptive passes until the energy and the inductances change less than *Percent error*. Solution Data > Inductance: inductance matrix, coupling coefficients, flux linkage, DC resistance of the coils, energy; reports L(i,j), Coupling(i,j), Psi(i), Rdc(i), Energy; field plots of B, H, A and J for the excitations as set and 1 A per turn in each coil |
| Planar MoM design | Start page > 3D FEM > High frequency > Planar MoM; Simulation > Solution Type | ◐ | Hertzon's own 2.5D method of moments ([hertzon-mom](https://github.com/c8501024/hertzon-mom)), experimental: a board with traces, ground, vias and ports. S-parameters, surface current, far field, tuning by solving again, all optimizers. The board and its ground end where they are drawn (one or more layers, lumped ports), or have no edge (setup option *Board: Infinite*; lumped or wave ports, optional E and H fields) ([PLANAR_MOM.md](PLANAR_MOM.md)) |
| Integrated optics | Frequencies as wavelengths (`1550nm`), model units nm and um, wave ports on dielectric waveguides | ◐ | Mode solver (effective and group index, fields, **Solve Ports Only**), bends, directional couplers and small rings up to some ten µm in 3D, gratings as periodic cells, reports over wavelength or THz, circuits of waveguides, couplers, splitters, gratings and 3D designs with tuning, import and export of chip layouts (GDSII, OASIS) ([PHOTONICS.md](PHOTONICS.md)). Bend modes and leakage loss ✖ |
| Multi-fidelity | Optimizer tab of a circuit optimization; solver *MoM then FEM* in the Design Wizard | ✔ | Circuit corrected with its 3D layout (space mapping); Planar MoM first, then 3D FEM, for the printed antennas and the patch-array element |
| Static reports and parametric sweeps | Results > Create Static Parameters Report | ✔ | C(i,j), Q(i), Energy / G(i,j), R(i,j), I(i), Power and V(conductor) over the passes or, with Families, over the variables of a parametric setup; also in the Calculations of a parametric setup |
| Project with several designs | Project Manager: Project > Design | ✔ | Insert / copy / rename / delete design; 3D and circuit designs mixed |
| Project and design variables (`$var`, `var`) | Project Variables, Design Properties | ✔ | Expressions with units (`2*w+1mm`, `c0/f`), functions `sin cos sqrt …`; *Constants & Functions...* lists and inserts constants, functions, units and variables; rename (expressions follow), sort, copy / paste, names complete as you type |
| Solution Type Modal / Terminal / Eigenmode | Simulation > Solution Type | ◐ | Terminal: terminals of lumped ports and of wave ports (one per signal conductor, reference conductor automatic or named), terminal S-parameters at 50 ohm or the renormalization impedance, differential pairs, Zo and Gamma, port field display, solve ports only, wave ports with several signal conductors (each mode absorbed with its own propagation constant) |
| Auto Open region | Solution Type dialog: Auto Open | ✔ | Radiation or PML picked automatically (PML when the design radiates: far-field sphere, plane wave or "Radiating structure") |
| — | **Auto Open - Filter** | ✔ | Air box with a fixed margin and radiation boundary on all outer faces (filter workflow) |
| Undo / Redo, copy / paste | Edit menu, Ctrl+Z / Ctrl+Y / Ctrl+C / Ctrl+V | ✔ | |
| Validation Check | Simulation > Validation Check | ✔ | Design, 3D model, boundaries/excitations, mesh, setups |
| Overlapping objects (material override) | Design setting Material override; Validation Check > Resolve Overlap / Resolve All Overlaps | ✔ | Contained objects allowed (inner wins); partial overlaps of different materials are errors that block the analysis, except metal over dielectric with Material override (default on); Resolve subtracts the winner (clone) |
| Message Manager, Progress window with Abort | Docks at the bottom | ✔ | |
| Save / Save As / Recent | File menu (`.hzn` JSON file, results in `.hznresults/`) | ✔ | |

## 3D modeler

| Function | In Hertzon | Status | Notes |
|---|---|---|---|
| Box, Cylinder, Sphere, Cone, Torus, Regular Polyhedron | Draw menu, interactive (click-click-height) or by dialog | ✔ | Snaps to grid and vertices, X/Y/Z entry in the status bar |
| Rectangle, Circle, Ellipse, Regular Polygon | Draw menu | ✔ | Working plane XY / YZ / ZX |
| Polyline (lines, closed and covered) | Draw > Polyline | ✔ | Straight, 3 point arc, center point arc (AngularArc), spline segments |
| Arc (3 point, center point) | Draw > Arc | ✔ | A polyline of one arc segment |
| Region (padding % or absolute) | Draw > Region | ✔ | |
| Unite, Subtract (blank/tool, clone), Intersect, Split | Modeler > Boolean | ✔ | |
| Move, Rotate, Mirror, Scale, Duplicate along line / around axis / mirror | Edit > Arrange / Duplicate | ✔ | |
| Object groups (also of solids, sheets and lines together), ungroup, rename | Edit > Group (Ctrl+G) / Ungroup (Ctrl+Shift+G), model tree > Groups | ✔ | A group is selected and transformed as one unit; SMD components are groups; saved in the project |
| Thicken sheet, Sweep along vector / around axis / along path, Cover lines | Draw / Modeler | ✔ | |
| Connect (loft) two sheets or lines, or faces of solids into a new solid; Create Object From Face, Detach / Uncover Faces; Create Object From Edge | Modeler > Surface, Modeler > Edge, right click on faces or edges | ✔ | |
| Fillet, Chamfer | Modeler > Fillet / Chamfer | ◐ | Edges of solids; on flat sheets fillet and chamfer work on the selected vertices |
| Import STEP / IGES / BREP, Export STEP | File / Modeler | ✔ | |
| PCB stackup: layers, thicknesses, materials, checks with suggestions, Gerber job file (.gbrjob) | Modeler > PCB Stackup | ✔ | Editor with cross-section and top view with rulers; stk_ variables, board coordinate systems and substrate from the stackup |
| Import PCB: KiCad board (.kicad_pcb), ODB++ job, Gerber (X2 and older RS-274X), Excellon, job file, zip | File > Import PCB ([details](PCB_IMPORT.md)) | ◐ | Copper on the stackup layers (sheet or solid), vias incl. blind/buried, holes, slots, board outline, import area; from a KiCad board or an ODB++ job also nets (names, net filter), the full stackup, lumped ports on pads and between two pads, and *Find Power Stage*: half bridges with their switches, supply capacitors and shunts as ports |
| History tree with editable commands, suppress | Model tree + Properties | ✔ | Every command parameter accepts expressions |
| Object attributes: material, solve inside, model, color, transparency, wireframe | Properties > Attribute | ✔ | |
| Selection modes Object (O), Face (F), Edge (E), Vertex (V), select by name, Ctrl+A | ✔ | ✔ | |
| Box selection (left drag, Ctrl + drag adds) | 3D view | ✔ | Selects what lies completely inside; a group only when all members are inside |
| Units, grid, measure, fit all / fit selection, views, ortho/perspective | View / Modeler | ✔ | Grid and axis triad stay at the origin of the working CS |
| Material library (Edit Materials, add/clone) | Tools > Edit Materials | ✔ | εr, μr, σ, tan δ, magnetic tan δ (all as columns of Select Definition, tensors for anisotropic materials); frequency dependence after Djordjevic-Sarkar or Debye, for light as refractive index or after Sellmeier; tables of measured values ✖ |
| User coordinate systems (Relative CS, Face CS, Object CS) | Modeler > Coordinate System | ✔ | Working CS for drawing, grid and Split |

## Boundaries

| Function | In Hertzon | EMerge | Status |
|---|---|---|---|
| Perfect E | Perfect E | `PEC` | ✔ |
| Perfect H | Perfect H | `PMC` | ✔ |
| Finite Conductivity (material / σ, roughness after Hammerstad-Jensen or causal Huray, thickness, loss at the free edges of thin sheets) | Finite Conductivity | `SurfaceImpedance` / `ThinConductor`, edges and Huray roughness in `hertzon/solver/edge_loss.py` | ✔ (Huray also in circuits and the line calculator, not in Planar MoM) |
| Impedance (R + jX) | Impedance | `SurfaceImpedance` | ✔ |
| Lumped RLC (parallel or series RLC, Touchstone component) | Lumped RLC | `LumpedElement` with Z(f) | ✔ |
| SMD components between two traces (0201 to 1206, vendor series, pads, optional 3D terminations, Touchstone parts) | Lumped Elements tab | `LumpedElement` | ✔ |
| Radiation (first order) | Radiation | `AbsorbingBoundary` | ✔ (second order ◐) |
| PML | PML (on region faces) and Auto Open | `pmlbox` | ✔ (far field also with a PML on region faces); the layers continue the material of the object |
| Symmetry (Perfect E / Perfect H) | Symmetry | `PEC` / `PMC` | ✔ far field with mirror images at planes parallel to XY, YZ or ZX; impedance multiplier for the ports a plane cuts (2 for Perfect E, 0.5 for Perfect H), S-parameters to ports beside the plane are those of the part in the model |
| Periodic (Primary / Secondary) | Primary / Secondary | `Periodic` (periodic cell) | ✔ translated face pairs, scan angles or a phase delay (converted to scan angles at the solution frequency); rotated periodicity ✖ |
| Layered Impedance | — | — | ✖ |

## Excitations

| Function | In Hertzon | Status | Notes |
|---|---|---|---|
| Wave Port (modes, Zpi/Zpv/Zvi, renormalize, de-embed) | Wave Port | ✔ | De-embedding uses the solved port propagation constant; with several modes every mode is absorbed with its own propagation constant (Gamma and Zo per mode); more modes than the port face carries stop with a message naming the port; an Integration Line per mode (Modes tab of the port dialog, New Line... in the 3D view) sets the voltage line and Zo of that mode (with more than two conductors on the port face and no line, Hertzon takes the narrowest to the largest one); Zo and terminal voltages converged on a refined 2D mesh of the port face (setup options Converge wave port Zo, default on, and Wave port Zo tolerance, default 0.3 %; kept with the results) |
| Lumped Port (impedance, integration line, de-embed parasitics) | Lumped Port | ✔ | Sheet inside the solved region (a port on the outer boundary stops the solve with a message). Integration line placed automatically between the touching conductors, or drawn in the 3D view; it moves, rotates, mirrors and scales with its sheet and follows it when a variable changes its position or size. Post Processing > De-embed port parasitics removes the shunt C and series L of the port sheet from the S-parameters (Port simulation: two short solves of the line the port feeds, a line-line calibration; or entered by hand); mesh and solution are unchanged |
| Floquet Port | Floquet Port | ◐ | TE00 and TM00 of the periodic cell and the grating modes of higher orders, each absorbed with its own propagation constant also at oblique incidence, in any lossless medium. Port normal to z |
| Wave port PEC backing | Wave Port > PEC Backing tab, right-click > PEC Backing... | ✔ | A wave port with the solved region on both sides (a sheet in the Auto Open air) is an error in the Validation Check and at solver start; the tab proposes a PEC box behind the port (thickness, preview in the 3D view, Flip Side) or ends the air at the port plane (closed model) |
| Port mode labels | Wave Port | ✔ | Every mode named after its type, the rectangular guide mode it resembles and beta, e.g. "P1 M2 (TE10-like, beta 72.3 rad/m)", light after its polarization and effective index, in field plots, Edit Sources and the plot titles |
| Edge-launch connectors (SMA, 2.92 mm, 2.4 mm; 131 parts) | Connectors > Real Connector at a lumped port | ✔ | Ideal, Transition (connector solved once and cascaded) or Full 3D (wave port with a PEC cap at the mating plane) ([CONNECTORS.md](CONNECTORS.md)) |
| Incident Plane Wave | Incident Plane Wave | ✔ | Scattered-field formulation with a radiation boundary, RCS (monostatic and bistatic); one plane wave per design, ignored while ports are present |

## Mesh operations

| Function | In Hertzon | Status |
|---|---|---|
| Length Based (on selection / inside selection) | ✔ |
| Length Based on edges | ✔ |
| Skin Depth Based | ◐ (mapped to a surface length of skin depth × layers) |
| Initial mesh: Lambda refinement, lambda target, free-space lambda | ✔ (Setup > Options; default target follows the basis order: 0.1 / 0.3333 / 0.6667) |
| Plot Mesh | ✔ |

## Analysis setup (driven)

| Setting | In Hertzon | Status |
|---|---|---|
| Solution frequency: Single / Multi-Frequencies / Broadband | ✔ |
| Maximum Number of Passes | ✔ |
| Maximum Delta S | ✔ of the complex S-parameters (default) or of |S| only (*Delta S of*); port modes matched between passes by their field overlap |
| Memory guard | ✔ the adaptive meshing stops before a pass that would not fit into 95 % of the usable memory (incl. the frequency sweep); a warning before an analysis whose last run needed more memory than is free |
| Use Matrix Convergence (ΔMag, ΔPhase) | ✔ |
| Minimum Number of Passes, Minimum Converged Passes | ✔ |
| Percent Refinement per pass | ✔ (enforced, adaptive error-driven refinement) |
| Mesh refinement method | ✔ hzAURA (EMerge, default), Local (Delaunay, hzmesh), Remesh (slow), Remesh (stable, experimental); see [MESHER.md](MESHER.md) |
| Curved elements on curved surfaces | ✔ (EMerge, default on; also next to radiation boundaries and lumped ports, and wave ports themselves) |
| Maximum Refinement (tets) | ✔ |
| Basis function order | ✔ Zero Order (6), First Order (20, default), Second Order (complete quadratic, 30); no Mixed Order |
| Solver: Auto / Direct (PARDISO, MUMPS, UMFPACK, SuperLU) | ✔ (Auto: PARDISO for large problems) |
| Solver: SPARTA (GPU / CPU), PARDISO + SPARTA sweep | ✔ optional, offered by the installers or Tools > Options > Install SPARTA; sweeps with SPARTA solve one frequency at a time |
| Solver benchmark: core scaling and solver comparison on the same mesh | ✔ Tools > Solver Benchmark |
| Hertzon Bench: fixed suite with one score, submitted to a public comparison site | ✔ Tools > Solver Benchmark > Hertzon Bench |
| Transmission line calculator: analysis and synthesis of microstrip, coupled microstrip, stripline, coplanar waveguide (with and without ground), coax, rectangular waveguide and SIW, with the first higher mode and a warning above it; *Simulate with FEM* solves the cross-section of the planar lines, with a solder mask | ✔ Tools > Transmission Line Calculator (a calculator only, nothing is written into the project), [formulas and simulation, sources and accuracy](LINE_FORMULAS.md) |
| Save fields | ✔ |
| Eigenmode setup (min frequency, number of modes) | ✔ (the search climbs from the minimum frequency until the wanted number of modes is found; eigenfrequencies and Q in Solution Data and as Results > Create Eigenmode Parameters Report > Data Table; field plots per mode, values relative) |

## Frequency sweeps

| Function | In Hertzon | Status |
|---|---|---|
| Discrete | ✔ |
| Interpolating (error tolerance, max solutions) | ✔ (the curve between the solved frequencies from the reduced system of their field solutions, checked at the resonances; a rational fit where dispersive materials fill most of the mesh and for parallel solves) |
| Fast (ALPS) | ✔ (the factorization of the last adaptive pass, LDLᵀ, reduced basis with residual control per point, more factorizations only in a very wide band) |
| Linear Step / Linear Count / Log Scale / Single Points | ✔ |
| Save fields (all frequencies) | ✔ Discrete and Fast: field plots, far fields, gain patterns and antenna parameters at every sweep frequency; Interpolating stores S-parameters only |
| Save far fields (all frequencies) | ✔ Discrete and Fast: only the far field data at every sweep frequency (radiation patterns, gain, antenna parameters), without the volume fields; included in Save fields |

## Circuit designs

Details in [CIRCUIT.md](CIRCUIT.md).

| Function | In Hertzon | Status | Notes |
|---|---|---|---|
| Schematic editor | Circuit design: ribbon, part library with search, Properties panel | ✔ | Drag or click to place, R / M rotate and mirror, wires follow moved parts, net labels, Ctrl+C / Ctrl+V across circuit designs, undo |
| Lumped parts | Lumped Elements tab | ✔ | R, L, C, series / parallel RLC, attenuator, DC block, DC feed |
| Transmission lines | Transmission Lines tab | ✔ | Microstrip line and stubs (open, shorted with via), coupled microstrip, coplanar (optionally backed), stripline, coax, ideal TEM lines and stubs, all with expressions |
| Microstrip junctions | Transmission Lines > Discontinuities | ✔ | Tee, cross, corner, mitered bend, step, gap; *Automatic* finds them where lines meet (default on) |
| Via to Ground | Transmission Lines > Other | ✔ | N vias at pitch P, partial and mutual inductance, skin-effect resistance |
| Full-wave line model | Transmission Lines > Line Model > Full Wave | ✔ | Cross-section mode solve at 8 frequencies, cached; microstrip and coplanar lines |
| Line calculator | Dialog of a line | ✔ | Z0 and electrical length → W and L, live Z0 / εeff / E |
| Touchstone blocks | Data > Touchstone | ✔ | N-port against ground |
| 3D designs as blocks | Drag from the Project Manager, Data > 3D Design | ✔ | Solved S-parameters with a picture; *From Project File* or a dragged `.hzn` copies 3D designs with results from another project |
| Linear analysis | Simulation > Analyze | ✔ | S-parameters over the sweep, reports, Smith chart, data table, Touchstone export |
| Schematic → 3D layout and back | Simulation > 3D Layout | ◐ | Create / Update 3D Layout, Update Schematic; 3D blocks built in with their geometry (vertical edge ports, same substrate height); coplanar lines as centre strip only; Touchstone, attenuator, coax, DC feed have no layout |
| Push excitations to 3D | Edit Sources > From Circuit (MCP `set_sources` with `from_circuit`) | ✔ | The waves a feed network sends into the ports of a 3D design's EM block become its Edit Sources: fields, far field and gain of an array fed by the circuit, element coupling and network mismatch included; one set of powers and phases for all frequencies |
| Transient, harmonic balance | | ✖ | [ROADMAP.md](ROADMAP.md#step-3-circuit-design) |

## Results and post-processing

| Function | In Hertzon | Status |
|---|---|---|
| Solution Data: Profile, Convergence (table + plot), Matrix Data S/Y/Z (mag/phase, dB, re/im), Mesh Statistics | ✔ also of every solved parametric variation and optimization evaluation (*Design Variation* list) |
| Rectangular plot, Smith chart, Data table, markers | ✔ (rename a report from the project tree) |
| TDR: impedance along a line, connector or launch over the round-trip time, from the S-parameters of a sweep | ✔ Results > Create TDR Report (Rectangular Plot, Data Table), quantity `TDRZ(1)`; single-ended ports of 3D designs, all ports referred to one real impedance (50 ohm), *Families* of a parametric setup. A sweep that starts above its step size, or whose step is too coarse for the length, is refused with the sweep that is needed. No differential pairs, circuits, Planar MoM or TDT yet ([tutorial](TUTORIAL.md#23-tdr-of-a-coax-to-microstrip-launch)) |
| Expressions `dB(S(1,1))`, `VSWR`, `GroupDelay`, `Z`, `Y`, `Zo`, `Zwave`, `Gamma`, mixed-mode `S(Diff1,Comm1)`, `ang_deg`, `re`, `im` | ✔ (also as named equations, e.g. `RL = -dB(S(1,1))`, category Equations) |
| Units on report axes, data tables, CSV export and colour bars | ✔ |
| Radiation: Infinite Sphere, 2D pattern cuts, 3D polar plot, Gain / Directivity / Realized gain, Eθ/Eφ, markers, beamwidth and side lobes | ✔ (half and quarter models with Symmetry boundaries are mirrored); *Families* of a parametric setup in pattern, antenna parameter and 3D polar reports |
| Far field over an infinite ground plane | ✔ a far-field surface open at one flat outer face with a conducting floor is mirrored there (image theory); zero field behind it |
| Loss power, radiation efficiency Prad / (Prad + Ploss), power balance | ✔ Antenna Parameters, report quantities `LossPower`, `PowerBalance`; optional power balance convergence in the setup |
| Field overlays on faces, objects and cut planes: Mag, Complex Mag and Vector of E, H, Jsurf and J (volume current sigma E), phase animation | ✔ (with nothing selected, the faces or objects are picked in the 3D view) |
| Near Field Line: E and H along a line (`Mag_E`, `ComplexMag_E`, `E_X` ... `H_Z`; mag, dB, re, im, ang) | ✔ Results > Create Near Fields Report > Line; field names as in Plot Fields, phase slider and animation for the components, markers, right-click > *Skin Depth* (exponential fit of the decay) |
| Volume field plots (scalar field inside a solid as see-through iso surfaces or coloured dots, vectors as arrows) | ✔ Plot on "(selection: inside solids, volume plot)" |
| Export Touchstone, CSV, images | ✔ (CSV and Copy Data hold the curves as drawn, in the units of the axes) |
| Export Gerber X2 (copper layers, profile) and Excellon (PTH / NPTH), File > Export > Gerber ([details](GERBER_EXPORT.md)) | ✔ |
| Optimization: conjugate gradient (projected Polak-Ribiere+), goals on report expressions, error-area or worst-case cost, filter mask, parallel gradient evaluations | ✔ |
| Optimization: Latin hypercube sample + parallel Nelder-Mead chains from the best sample points (global, no gradient) | ✔ |
| Optimization: derivative trust region (goals minimized on the derivative tuning model, each step checked with a solve; up to 6 variables) | ✔ [TUNING.md](TUNING.md#optimize-with-the-tuning-model) |
| Optimization > Apply to Design | ✔ takes the applied evaluation over as the setup's solution without solving again (S-parameters, reports, passes, Derivative Tuning); the best evaluation also keeps mesh and fields at the adaptive frequency |
| Parametric sweep | ✔ Optimization > Add Parametric; solved variations can be shown again without solving; also of circuit designs ([CIRCUIT.md](CIRCUIT.md#parametric-sweep)) |
| Tolerance: the limits of the tolerances, every one alone and all combinations | ◐ circuits and Planar MoM designs; range in the reports, influence of every tolerance ([CIRCUIT.md](CIRCUIT.md#tolerance)) |
| Tolerance, Monte Carlo: random samples between the limits (normal or uniform distribution, stored seed) | ◐ circuits and Planar MoM designs; median, 5 to 95 % and all samples in the reports, no yield ([CIRCUIT.md](CIRCUIT.md#monte-carlo)) |
| Derivative tuning: sliders for design variables, S-parameters follow live (morphed mesh, matrix derivatives, reduced model) | ✔ Results > Tuning; plane faces may change shape, curved faces may move, ports stay ([TUNING.md](TUNING.md)) |
| Circuit tuning: sliders for design variables and part values of a circuit, the circuit is solved again on every move | ✔ Simulation > Tuning in a circuit design; tuned curves over the solved ones, plot against a parameter ([CIRCUIT.md](CIRCUIT.md#tuning)) |
| Tuned radiation patterns (2D, 3D) and antenna parameters in the reports | ✔ needs fields on the far field surface (Save fields or Save far fields over a sweep) |
| Plot against a tuned variable (X axis) in rectangular plots, tables and antenna parameter reports | ✔ |
| Design Wizard: Tools > Design Wizard (catalogue of structures as cards; specification with live synthesis; circuit, 3D design with the same variables and a multi-fidelity optimization; quarter-wave transformer, stub matching, branchline and coupled-line coupler, Wilkinson and T-junction divider, stepped-impedance lowpass, shorted-stub and edge-coupled bandpass open-stub bandstop, dipole, monopole and printed IFA so far) | ✔ |
| Filter design toolkit: Tools > Design Wizard > Hairpin bandpass (N = 2 to 9 resonators, design frequency, hfsynpy microstrip synthesis, parametrized geometry, setup, sweep and conjugate gradient optimization on the filter mask; the filter as a circuit and a space mapping optimization with it as the fast model) | ✔ |
| Diplexer design: Tools > Design Wizard > Hairpin diplexer / triplexer (two hairpin filters on a T-junction, per-channel masks and isolation, the diplexer as a circuit and a space mapping optimization with it as the fast model) | ✔ |
| Antenna design toolkit: Tools > Design Wizard > Rectangular patch (frequency and substrate in; transmission line model, inset feed, setup, sweep, far-field sphere and optimization of length and inset on the return loss at the design frequency, on the adaptive solution, with the Derivative Trust Region) | ✔ |
| Fields calculator: named equations of E, H, J, Js, S and the network data (S, Y, Z, VSWR), typeset formula editor, units | ✔ Results > Calculator (Equations tab); integrals over lines, faces, volumes and cut planes, flux, circulation, max/min/avg, point values, curl, div, grad, cylindrical and spherical components, on the solver's elements; library of loss, energy, Q, voltage, current and power; import/export ([tutorial](TUTORIAL.md#8-your-own-quantities-with-equations)) |
| Radiated emission of power boards | ◐ experimental: Results > EMC Test (standard, distance and board on the table with a picture; makes the setup and the reports), Results > Edit Sources > Signals (voltages, currents, R-L-C at the ports, waveforms of oscilloscopes and circuit simulators), Results > Create Emission Report (3 m, 10 m or any distance over a metal floor or in an anechoic room, limit lines EN 55032, EN 55011, EN IEC 61000-6-3/-6-4, FCC Part 15 or own; as in the test, in all directions, by source, over the turntable angle and as polar cuts), 3D emission and magnetic field over the board on the model; from a board file with Find Power Stage, also through MCP (`read_board`, `emc_test`, `read_waveform`); the board alone, no cables ([EMISSION.md](EMISSION.md)) |
| Fields report (values computed from the fields over frequency) | ✔ Results > Create Fields Report (Rectangular Plot, Data Table); frequencies with saved fields |
| Solve with HPC / distributed | ◐ (threads per solve, parallel sweep points) |
| Solve on another computer / in the cloud | ◐ experimental: computer in the local network (remote service, pairing code) or a cloud server created per session (Hetzner Cloud; Amazon Web Services, Google Cloud, Microsoft Azure untested); **Solve on** in the status bar ([REMOTE.md](REMOTE.md)) |

## Extras

* **AI assistants (MCP):** an MCP server with 74 tools for Claude Code, the Claude desktop app, Codex, VS Code and Antigravity
  (modelling, solving, results, Fields Calculator values, power budget, optimizers, tuning, circuits, board, cloud
  targets), plus a **Claude plugin** with five skills, two commands and a results pane ([MCP.md](MCP.md)).
* **AI Chat in the window (experimental):** Claude Code, Gemini CLI, Antigravity or Codex, or **Local AI**, an open language
  model on your own computer without an account, set up with one button
  ([AI_CHAT.md](AI_CHAT.md#local-ai-a-model-on-your-own-computer)).

* **File > Export > EMerge Python Script**: writes a stand-alone script that rebuilds the same EMerge model
  and runs the setup (or stops after meshing for custom scripting).
* Plain-text project files (JSON), easy to diff and generate.
