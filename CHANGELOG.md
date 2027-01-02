# Changelog

All notable changes of each release. The release workflow copies the section of the released version into
the GitHub release notes.

## Unreleased

### Added
- **Tolerance** (#950): **Optimization > Add Tolerance...** solves a circuit or a Planar MoM design at the limits of its tolerances, every
  one alone and all combinations. Reports show the nominal curve with the range of all analyses, and a table shows how much every
  tolerance changes the chosen results. Variables such as traces and gaps can change together
  ([docs](docs/CIRCUIT.md#tolerance)). The AI assistants have the tool `set_tolerance`.
- **Tolerance, method Monte Carlo** (#950): analyzes random samples between the limits, for many tolerances at once. The distribution
  (normal or uniform), its standard deviation, the number of samples and the seed are settings. Reports show the nominal curve, the
  median, the range from 5 to 95 % and the lowest and highest value, or every sample ([docs](docs/CIRCUIT.md#monte-carlo)).
- **Goals in reports:** a rectangular plot can draw the goals of an optimization as limit lines (**Goals**).
- **Calculations of a parametric setup:** the functions Frequency of Max and Frequency of Min.
- **Integrated optics, first step:** dielectric waveguides and small components at optical wavelengths, solved with the 3D FEM
  and compared with a 2D mode solver, FDTD, coupled wave analysis and the Mie series ([docs](docs/PHOTONICS.md)). Seven examples
  under File > Open Example: `Photonics_StripWaveguide`, `Photonics_RibWaveguide`, `Photonics_NitrideWaveguide`,
  `Photonics_Bend90`, `Photonics_DirectionalCoupler`, `Photonics_RingResonator` and `Photonics_GratingMirror`.
  - A frequency can be given as a wavelength in vacuum (`1550nm`), also as Start, Stop and Step of a sweep. The model unit can
    be nm. Reports of light are drawn over the wavelength or over the frequency in THz (**X axis**), with markers and export.
  - Materials have two optical models: refractive index with extinction, and the Sellmeier equation. The library has silicon,
    silica and silicon nitride for integrated optics.
  - The effective index `Neff(1)` and the group index `Ng(1)` of the port modes are quantities of the reports and Output
    Variables, and goals of an optimization. With **Solve Ports Only** a setup is a mode solver for waveguide cross-sections.
  - Models from 10 THz up are built and solved 1000 times enlarged at 1/1000 of the frequency, because the CAD kernel takes points
    closer than 0.1 µm for one. The window, the results and STEP files have the real size, so a layer of 90 nm can be drawn,
    exported and imported. Models below 10 THz are solved as before.
  - Radiation and PML end a model in its own material, such as the glass around a silicon core, and a port absorbs all light that
    reaches it, not only its modes. Validate warns when light that a bend or a splitter radiates cannot leave the model.
  - The AI assistants know how such a model is built, and read the effective and group index of the modes over the wavelength.
- **Circuits of guided light:** the tab **Photonics** of a circuit design has a waveguide, a phase shifter, a directional coupler, a
  1x2 splitter and a grating coupler. A solved cross-section gives a waveguide its index over the wavelength, and a solved 3D
  component is a block between them. Interferometers and filters are solved in about a second and tuned with sliders, and a ring too
  large for 3D is made of its coupling region and waveguides ([docs](docs/PHOTONICS.md#circuits-of-components)). Two more
  examples: `Photonics_Interferometer` and `Photonics_LargeRing`.
- **Chip layouts:** **File > Import GDS** makes a design from a cell of a photonic chip (GDSII, OASIS), ready to solve: bodies with the heights and
  materials of a process, cladding, ports with the numbers of their labels, mesh, setup and reports. Four open processes are built in (gdsfactory,
  SiEPIC EBeam, CORNERSTONE silicon and nitride), and your own can be saved. Of a whole chip an area is enough. The hundreds of corners of a bend
  become a few arcs, and the cladding goes along with the guides where that saves memory; the dialog says how much the model will need.
  **File > Export > GDS** writes a design as a cell with labels at its ports. AI assistants have `read_gds` and `import_gds`. Example: `PhotonicChip.gds`
  ([docs](docs/PHOTONICS.md#chip-layouts)).
- **TDR report:** the impedance along a line, connector or launch over the round-trip time, computed from the S-parameters of a sweep
  without another solve: **Results > Create TDR Report** as a plot or a data table, with markers, CSV export and the variations of a
  parametric setup. All ports are referred to one real impedance first (50 ohm, or the *Reference* of the report), also wave ports
  that are not renormalized. The sweep has to start at its step size. One that starts higher, or whose step is too coarse for the length of
  the structure, is refused with the sweep that is needed. For the single-ended ports of 3D designs; differential pairs, circuits and
  Planar MoM are not covered yet. Example `TDR_Launch` with a line of known impedances and a coax-to-microstrip launch to tune,
  [chapter 23](docs/TUTORIAL.md#23-tdr-of-a-coax-to-microstrip-launch) of the tutorial (#937).
- **Radiated emission of power boards (experimental):** the field of a switching converter at 10 m, 3 m or any other distance against
  the limit line of EN 55032, EN 55011, EN IEC 61000-6-3 and -6-4, FCC Part 15 or your own, each with its use, such as
  *(industrial)*. Right-click **Results > EMC Test...**, choose the standard, the distance, how the board lies on the table and which side
  faces the antenna (a picture shows your board at the test site), and Hertzon makes the setup and the reports: every harmonic as at the
  test site and in all directions, the level over the angle of the turntable, polar cuts, how much each source such as a half bridge
  radiates, and the highest peaks. The emission can be drawn in 3D around the model, and with Planar MoM the magnetic field some
  millimetres over the board. It is an estimate for the board alone, without cables and enclosure, and no proof of compliance. Four
  example projects from a drawn half bridge to a real motor controller, tutorial chapters 20 to 22, [docs/EMISSION.md](docs/EMISSION.md).
- **Ringing that is not known:** most half bridges ring after an edge, which typically adds 10 dB around the frequency of the ringing. As long as
  nobody has entered it, the reports show this as a light red area above the emission, and the verdict names the ringing frequencies that would
  take the board over the limit. With a measured waveform the area is gone.
- **Signals of the ports:** **Edit Sources > Signals** says what the ports are connected to in operation: voltages and currents
  of the switches as trapezoids with ringing, or capacitors with R, L and C. Edges and duty cycle count with the upper bound of their spectrum,
  since a gap in it can hide a resonance. A **Corner time** makes the edges round as those of real switches, which radiate much less at high
  frequencies than edges with sharp corners. Another signal needs no new solve. Field plots and patterns can show the board with these signals.
- **Waveforms from an oscilloscope:** **Load Waveforms...** reads the files of the common oscilloscopes and circuit simulators and measures levels,
  edges, corners, ringing and noise. Enter the bandwidth of the oscilloscope, and the emission follows the measured spectrum instead of the noise:
  for 94 simulated half bridges on two boards, seen with 500 MHz and 8 bits, it was at most 1.8 dB too low and up to 200 MHz 4 dB too high in the
  median. **Trapezoid from Waveform** gives the same signal in numbers, to try slower edges or less ringing.
- **PCB import, Find Power Stage:** finds the half bridges of a KiCad board or an ODB++ job with their supply capacitors and
  shunts, chooses the nets that carry the power and makes the ports with their signals. Example boards
  `examples/BuckConverter.kicad_pcb` and `examples/MotorController.kicad_pcb` (**File > Open Example**).
- **PCB import, ports between two pads:** more parts get one: with ground between their pads, right beside them, and with
  pins through the board. The report names what is simplified.
- **MCP, emission:** `read_board` looks into a board file, `import_pcb` takes `power_stage`, `emc_test` makes the test of a
  standard and gives the verdict, `read_waveform` measures an oscilloscope file, `set_signals` and `set_emission_setup` for the
  details. The skill *emc-board* of the plugin tells the assistant what to ask and how to read the result, and
  [chapter 22](docs/TUTORIAL.md#22-the-emc-check-with-an-ai-assistant) of the tutorial shows a whole conversation.
- **Planar MoM, whole boards:** the mesh level *Coarse* for boards with all their copper; the setup option **Thin out vias closer than** solves only
  one of the vias that connect the same copper areas within a distance; the sweep option **More frequencies at narrow resonances** adds
  frequencies where the sweep would miss a resonance. All are off by default; *EMC Test...* sets them. hertzon-mom 0.3.8.
- **3D FEM, Huray surface roughness:** the *Finite Conductivity* boundary has a choice *Roughness model*. *Huray* describes rough
  copper foil by the radius of the nodules on it and their surface relative to the flat area (*Hall-Huray surface ratio*), as
  other field solvers do. Its loss can grow to more than twice that of smooth metal, the limit of the Hammerstad-Jensen model, which
  matters for rough foil at high frequencies. It is the causal form (J. E. Bracken, DesignCon 2012), so the inductance of the
  surface grows with the loss and a resonance moves down a little. Hammerstad-Jensen stays the default, and existing results
  stay valid. Planar MoM does not have the model; Validate says so where a design uses it.
- **Circuits and Transmission Line Calculator, Huray surface roughness:** the Substrate part, the Coaxial Line and the calculator (also
  the MCP tool `line_calc`) have the same choice *Roughness model*, with the formula of the 3D solver. It raises the conductor
  loss of all lines, closed-form and simulated, and adds the inductance that belongs to it: on 0.1 mm at 10 GHz a 50 ohm
  microstrip line has about 1 % more phase and 0.5 ohm more impedance ([details](docs/LINE_FORMULAS.md#surface-roughness)). A 3D
  layout takes the model over, and a circuit made from a 3D design takes that of the traces. Hammerstad-Jensen stays the
  default; existing circuits and their results do not change.

### Changed
- **3D FEM, adaptive passes:** the error estimate that chooses the tetrahedra to refine only saw the charge on the metal and not
  the current, since Hertzon moved to EMerge 3. Every solution was right for its mesh, but narrow lines got too few tetrahedra,
  and filters ended too high in frequency. The new estimate counts both and refines the larger part first
  ([how it works](docs/MESHER.md#error-estimate)). Against the planar method of moments with the same sheets a hairpin filter ends
  4 MHz too high instead of 35 MHz, after 4 passes instead of 8 and with a third of the memory, and a stepped low-pass 31 MHz
  instead of 44 MHz in less than a third of the time. An edge-coupled 5 GHz filter of copper 35 µm thick ends 3 MHz too low
  instead of 33 MHz, compared with an independent finite element solver (NGSolve). Some models need one or two passes more. With
  the faster sweeps (below) only small ones without a sweep take longer for that, by 3 to 4 s. Meshes and S-parameters differ a
  little from those of 0.5.7.
- **Frequency sweeps take a quarter of the time.** An interpolating or a fast sweep continues from the last adaptive pass, where it
  factorized the matrix at 5 to 22 frequencies again before. The S-parameters between the solved frequencies now come from the field
  solutions instead of a curve fitted to them, so nine solved frequencies are enough for most models (13 to 65 before), and a
  narrow resonance between them is found. In the worst model, a printed balun from 0.05 to 26 GHz, the curve was 0.07 off, now it is
  0.00002. *Solve frequencies in parallel* only helps a Discrete sweep now.
- **Design wizard, hairpin filter:** the adaptive passes go on until S changes by less than 0.02 (0.05 before). Against the planar
  method of moments the middle of the pass band is 4 MHz too high, with 0.5.7 it was 46 MHz, and the analysis takes a quarter of
  the time.
- **EMerge 3.1.0:** the curved elements are now those of EMerge itself and also cover thin conductors, impedance boundaries and the
  faces of wave ports, and the matrices are set up faster.
- **Hertzon Bench:** the reference results of the hairpin filter, the two patches and the medium drone are computed with the new error
  estimate. The RCS of the drone is 0.9 dB higher, where both versions end with more passes. Models and reference times stay, so
  scores compare with earlier ones.
- **Planar MoM, surface roughness:** Validate and the notes of the solution now say that the planar solver takes the metal as
  smooth when a boundary has a surface roughness (RMS or Huray). It was left out without a message.
- **Validate and the check before Analyze** are faster for planar boards with many vias, and no longer warn about every via.
- **Planar MoM, as drawn:** a sweep with many ports and more than a thousand frequencies needs several GB less memory, and its far
  fields take less time.
- **MCP:** a call without a required argument says which one is missing, and an argument that a tool does not know is named
  instead of ignored.
- **Project files:** the optimizations of a design are stored as `optimizations` (before: `optimetrics`), and a script finds them as
  `design.optimizations`. Older projects open as before. Hertzon 0.5.7 and older do not find the optimizations of a project that
  was saved with this version.

### Fixed
- **3D FEM, conductor loss of metal drawn as a body:** a *Finite Conductivity* boundary on a body of copper or of a perfect
  conductor (a trace with its real thickness, the pin of a coaxial line) was solved like a sheet with two sides. A part of the
  current flowed inside the metal, and the loss came out up to 45 % too small. The faces of a body now have one side, and the
  loss is that of the same body made of real copper. An *Impedance* boundary on a perfect conductor did nothing at all and now
  takes its place. Such solutions are marked as outdated; sheets, and bodies of copper without a boundary, are not affected by
  this.
- **3D FEM, adaptive passes of models with bodies of copper or other metals:** the passes refined the inside of the metal along
  its edges, where there is no field to solve, instead of the field around it. The S-parameters converged late or stopped short
  of their solution, and the loss of a solid trace was about 17 % too high. Now only the field is refined, and the *Maximum
  refinement per pass* counts the tetrahedra outside the metal. A patch antenna of solid copper on 0.25 mm converges after 4
  passes with 1.6 GB instead of 8 passes with 3.0 GB. An analysis that had stopped too early takes more passes now.
- **Wave ports in wide sweeps:** in a sweep over more than about a decade a wave port on a microstrip line could keep the mode of a
  higher frequency at the lowest ones. S21 of a 50 ohm line came out as 0.89 at 0.1 GHz instead of 0.99. Each port now follows
  its modes down to the lowest frequency ([#949](https://github.com/c8501024/Hertzon/issues/949)).
- **Planar MoM, far fields of wide sweeps:** up to 0.3 dB wrong at the lowest frequencies of a sweep such as 30 MHz to 1 GHz, up to 1.6 dB
  with frequencies that are not evenly spaced. S-parameters were right.
- The first result of a planar, electrostatic, magnetostatic or eigenmode setup is no longer marked as outdated.
- **Field plots on a symmetry plane:** a plot on a plane that lies exactly in an outer face of the model, such as XY at the
  symmetry plane of a half model, showed only a few spots of the field or nothing. It covers the whole plane now.
- **PML on a dielectric object:** the object and its layers became air. Both keep the material of the object.
- **Floquet ports:** grating modes, a **Number of modes** above two, stopped the solution with an error. A port in a material such
  as a substrate takes its permittivity from there; it counted as air and reflected a part of the waves. The log names the
  diffraction orders that a port does not have.
- **Validate through the MCP server:** two overlapping bodies of the same material no longer count as a possible conflict.
- **Port Field Display:** a port with the impedance definition Zwave shows that impedance, like Solution Data. After a sweep with
  **Solve Ports Only** every frequency has its own mode fields; those of the last frequency were shown for all.
- **Solutions from the command line or the MCP server:** a solution of a design with ports or boundaries on faces no longer counts
  as outdated as soon as the window has drawn the design.
- **Parametric sweep of a circuit design** (#951): every variation went to the 3D mesher and failed. The variations are now
  analyzed as circuits, appear in the Project Manager and can be drawn as **Families** in the reports of the circuit
  ([docs](docs/CIRCUIT.md#parametric-sweep)).
- **Parametric sweep in which every variation fails**, also of a 3D design: the run ends as failed and shows the first error. It
  ended as done.
- **Ports cut by a symmetry plane:** the **Impedance multiplier** of a Symmetry boundary is applied. Port impedances,
  S-parameters and Zo of a half or quarter model are those of the full structure: enter 2 for a Perfect E plane (half of the
  voltage) and 0.5 for a Perfect H plane (half of the current), and leave the port impedance as in the full model. It applies to
  the lumped and wave ports the plane cuts, two planes multiply. The half dipole of the examples gives 72.4 ohm and S11 0.01 as
  the full one. A cut port with the multiplier 1, the default, keeps its impedance as before and is named in a warning.
  Up to now the multiplier had no effect, and the help named 2 for every plane. Projects of older versions keep their results:
  their multiplier becomes 1 when they are opened, and the warning names the right value. The project file has version 3 for this.
- **De-embedding of a lumped port cut by a symmetry plane:** the port simulation took the line behind the port as if it ended in
  air at the plane. It is cut by the plane as well now, and gives the inductance and capacitance of the whole port, which are
  also what *Manual* values stand for.

## 0.5.7 (2026-12-30)

Planar MoM no longer stops now and then on a Mac with Apple Silicon. Circuits take the surface roughness of the metal into
account, and the AI Chat shows all tables as tables. Meshing and the 3D FEM solver are those of 0.5.6.

### Added
- **Circuits, surface roughness:** the Substrate part and the Coaxial Line have a field for the RMS roughness of the metal. It
  increases the conductor loss of all lines on the substrate, closed-form and full-wave, by the same factor as in the
  Transmission Line Calculator and the 3D solver. A 3D layout made from the circuit takes it over, and a circuit made from a 3D
  design takes that of the traces.

### Fixed
- **AI Chat, tables:** a table that the assistant writes right below a sentence is shown as a table, no longer as text with
  `|` characters.
- **Planar MoM on a Mac with Apple Silicon:** an analysis with **As drawn** no longer stops now and then right after its start
  ("OMP: Error #13" in `solver.log`; an optimization then said "The starting design could not be evaluated"). The OpenMP library
  inside gmsh has a fault on ARM processors when it meshes with several threads; the mesh of the board is now made with one
  there. Results are the same. hertzon-mom 0.3.5.

## 0.5.6 (2026-12-30)

Trackpad and mouse on a Mac work as expected again: a pinch zooms to the point under the mouse and a Magic Mouse zooms instead of
moving the drawing. The Transmission Line Calculator knows the surface roughness of the metal, and the AI Chat shows how far a
local model is loaded. The 3D FEM and its results are those of 0.5.5.

### Added
- **Transmission Line Calculator, surface roughness:** a field for the RMS roughness of the metal, also in the MCP tool
  `line_calc`. It increases the conductor loss of every line type, of the formulas and of the simulation, by the same factor
  (Hammerstad and Jensen) as in the 3D solver. The default 0 is smooth metal, as before.
- **AI Chat with Local AI, loading bar:** the chat shows when the model is loaded into memory, with the first message, after an
  analysis and after a pause, and then when it reads the conversation. The bar has a value in GB where the progress can be
  measured; where it cannot (memory of a graphics card), it only moves.

### Fixed
- **3D view, pinch on a trackpad:** it zooms to the point under the mouse again. Since 0.5.4 it zoomed to a point farther right
  and down, by the width of the panels on the left and the height of the ribbon. The mouse wheel was not affected.
- **Magic Mouse on a Mac:** a swipe on it zooms again in the 3D view, the schematic and the board layout. Since 0.5.4 it moved
  the drawing, like a swipe on a trackpad, which still does.

## 0.5.5 (2026-12-30)

The formulas for transmission lines are corrected: impedance with thick metal, conductor loss and the behavior at high
frequencies. The Transmission Line Calculator can check them with a simulation of the cross-section, also with a solder mask, and
warns above the first higher mode. Full-wave lines of circuits are solved two to seven times faster. The 3D FEM and its results
are those of 0.5.4.

### Added
- **Transmission Line Calculator, Simulate with FEM:** a button solves the cross-section of the line with the mode solver of the
  3D FEM, in 5 to 30 seconds, and shows Z0, effective permittivity and loss beside those of the formulas, with the difference in
  percent. It includes a **solder mask**, which no formula knows: 25 µm of it lower Z0 of a grounded coplanar line with a gap
  of 0.1 mm by 6 %. For microstrip, coupled microstrip, stripline and coplanar lines. Compared with a field solution of 37
  lines, Z0 and ε_eff are right within 0.4 %. **Calculate** shows the formulas alone. AI assistants have both in `line_calc`
  (`simulate`, `solder_mask`).
- **Transmission Line Calculator, first higher mode:** the calculator shows the frequency from which on a line carries more
  than one mode. Above it, it warns and says how thin the substrate has to be: for a 50 Ω microstrip on 1.5 mm at 100 GHz about
  0.25 mm or less. It also warns outside the range of the formulas and for metal thinner than three skin depths.
- **Documentation of the lines:** formulas and simulation, sources, accuracy, frequency limits and what is not included, in
  [docs/LINE_FORMULAS.md](docs/LINE_FORMULAS.md).

### Changed
- **Circuits, full-wave line model:** faster, with less memory and more accurate. A 50 Ω microstrip on 0.508 mm takes 15
  instead of 33 s, one on 0.254 mm alumina 21 instead of 154 s and 0.7 instead of 2.0 GB. Z0 differs by less than 0.2 instead of
  0.6 % from a field solution. Lines that a project has already solved are solved again once.
- **Design Wizard:** with the corrected line formulas the dimensions of coupled-line couplers, hairpin and edge-coupled filters,
  series feeds and coplanar feed lines change. A 15 dB coupler on 0.508 mm RO4350B gets a gap of 0.346 instead of 0.315 mm, a
  10 dB coupler 0.119 instead of 0.074 mm. Existing designs keep their dimensions.
- **Design Wizard, edge-coupled bandpass:** gaps and lengths include the feed lines and the different velocities of the even and
  odd mode. The circuit starts with the return loss of the prototype (16 instead of 8 to 10 dB) before any optimization.
- **Microstrip over frequency:** impedance and permittivity of single and coupled microstrip follow Kirschning and Jansen, within
  about 1 % of the FEM below the first higher mode. Z0 of a single line was up to 3 % off, that of coupled lines up to 9 %, their
  permittivity up to 11 %.

### Fixed
- **Transmission line formulas:** the impedance and the conductor loss of lines with thick metal were wrong, in the Transmission
  Line Calculator, in the closed-form lines of circuits and in the Design Wizard: Z0 of coplanar lines with narrow gaps and of
  striplines by up to 25 %, the loss of microstrip up to three times too high, that of grounded coplanar lines up to half too
  low. Compared with a field solution of 40 common lines, Z0 is now within 2 % and the loss within 4 %. Full-wave lines of
  circuits get their conductor loss from the same formulas. Reported and checked by mikecat119 (#913).

## 0.5.4 (2026-12-30)

The planar MoM solves boards as drawn up to six times faster and with less memory, and its S-parameters are right from 1 kHz on,
for printed coils as well. The window for AI assistants is tidied up, and the schematic no longer freezes when it is zoomed far
out. The 3D FEM and its results are those of 0.5.3.

### Added
- **Local AI, Mistral 5 Nano:** a further model to choose for computers with 64 GB of memory or more, next to Qwen4: 95
  billion parameters, compressed to 3 bits (41 GB). Qwen4 stays the recommendation until both are compared in Hertzon.
  The setup window shows all of its text again.

### Changed
- **AI Assistants window:** tidied up. The AI chat with its agents and the AI apps outside Hertzon are two separate sections,
  each row shows its state and only the buttons that apply, and an app that is not on this computer is marked as such. The
  manual configuration is folded away and shows, and copies, one app at a time. *Let AI assistants work in this window* is now
  *Also let them work in this open window*, marked as optional: registering an app is enough, it then opens a window of its own.
- **AI assistants:** a finished optimization says that its best values are not in the design until `apply_optimization`
  writes them into it (a small local model reported a patch as tuned without that step). When an assistant asks for the
  S-parameters of a setup that is not solved, the answer says how to solve it.
- **Planar MoM, board as drawn:** faster, and with less memory (hertzon-mom 0.3.4). An inverted-F antenna on four copper layers
  takes 4 s and 1.0 GB instead of 21 s and 2.9 GB, the 1×4 patch array 15 s instead of 45 s, a feed network with four outputs on
  thick FR4 18 s instead of 105 s, filters and couplers about half the time. A small antenna on one layer takes one second as
  before.
- **Planar MoM, boards with many vias:** a row of vias along the edge of a ground no longer fills the memory. With 34 instead of 8
  vias the antenna on four layers takes about 20 s and 4 GB, with 65 vias three quarters of a minute and 10 GB. Both stopped for
  lack of memory on a computer with 16 GB.

### Fixed
- **Planar MoM, ground planes up to the board edge:** as drawn, resonances of the space between two planes that both end at the
  board edge came out 1 to 3 % too low, now less than 1 %, with the usual 0.2 mm between copper and edge 0.2 % instead of 0.4 to
  1.2 %.
- **Planar MoM, antennas beside their ground:** as drawn, the resonance of an inverted-F antenna is closer to a fine 3D FEM: on one
  layer 2.444 instead of 2.439 GHz (FEM 2.450), on four layers 2.398 instead of 2.394 GHz (FEM 2.405).
- **Planar MoM, low frequencies:** as drawn, the S-parameters are right from 1 kHz on. Before, they were wrong below about 100 MHz
  on boards of 30 to 45 mm without a word: in a sweep from 10 to 100 MHz, S11 of an antenna on four layers was off by up to 1 and
  larger than 1. Frequencies below 1 MHz were refused. Printed coils can be computed now, too, such as NFC antennas at 13.56 MHz:
  one with four turns has 1.157 µH, 1.143 µH by formula.
- **Planar MoM, thin boards:** as drawn, the copper loss is right at all frequencies. On boards of 0.1 mm and thinner it came out
  up to 30 times too high below the resonance, and the loss in the substrate negative. At the resonance both were right.
- **Planar MoM, accuracy:** every sweep estimates the error of its solution, and a warning says where S may be off by more than
  0.005.
- **Design Wizard and AI assistants, solver *MoM* and *MoM then FEM*:** also offered for the inverted-F antenna, the circular
  and the circularly polarized patch and both UWB monopoles. They were refused with "the planar solver does not compute this
  structure", although the planar solver computes them since it solves boards as they are drawn. Where the choice does not
  apply, the message now says why.
- **Schematic:** the window froze and took gigabytes of memory when the schematic was zoomed far out, again at every
  progress step of a running analysis or optimization (seen during a multi-fidelity optimization on a Mac). The grid
  dots become coarser when zoomed out, and zooming out stops while the drawing is still easy to see.
- **Trackpad:** a two-finger swipe moves the schematic, the board layout and the 3D view, a pinch zooms them. Before, a
  swipe in any direction zoomed, much too fast in the schematic. Cmd (Ctrl) with a swipe zooms too; a mouse wheel zooms
  as before. On Windows a swipe still zooms: there it looks like a mouse wheel.
- **AI Chat, width:** long links, file names, code and tables wrap at the width of the chat. Before, one long link made the
  whole chat wider than its window, and every message had to be scrolled sideways.
- **AI Chat, links:** every web address can be clicked, also a long one and one written as code; long addresses are shown
  short. With Local AI a prepared GitHub issue appears as a link of its own.
- **Light theme:** fields, buttons, tabs, table rows and menu entries that cannot be used at the moment are grey
  and no longer look like the others; a locked field has the colour of the window around it.
- **Both themes:** the locked **Next** and **Create** buttons of the Design Wizard and the start page and the names of
  locked ribbon buttons are grey too. The lines between the groups of the ribbon are as faint on the dark theme as on the
  light one.

## 0.5.3 (2026-12-29)

The AI Chat can now work with an open language model that runs on your own computer: no account, no cost per message, and
what you write stays there. The solvers and their results are those of 0.5.2.

### Added
- **AI Chat, Local AI (experimental):** an open language model on your own computer works in the chat with the Hertzon
  tools, after the setup also without internet. Choose **Local AI** at the bottom of the chat and click **Set up local
  AI…**: Hertzon recommends a model for the memory of the computer (48 GB or more: Qwen4 35B-A3B, 32 GB: Muse Glimmer 1.5,
  16 GB: Qwen3.5 9B, for simple tasks only), downloads it (7 to 37 GB) and the program Ollama, starts and tests them.
  During an analysis the model gives its memory to the solver. It is made for Macs with Apple Silicon; on Windows and
  Linux it needs a graphics card for quick answers. On a MacBook Pro (M5 Pro, 64 GB) the model built a patch antenna from
  one sentence in 18 s and solved it and read the result in 66 s. These models are much smaller than those of the cloud
  services: check what they built ([how it works](docs/MCP.md#local-ai-a-model-on-your-own-computer)).

### Changed
- **AI assistants:** `list_structures` shows one structure (`key`) or only the names (`brief`); `get_results` reads
  "Setup1 : Sweep" as the window writes it and gives the exact minimum of the reflection next to the table.

## 0.5.2 (2026-12-29)

The experimental solution type *Planar MoM* now solves the board as it is drawn unless you choose otherwise, also with several
layers. On an infinite board it is 3 to 10 times faster than before. It reads layouts of the Design Wizard that it refused
before, and a wrong S21 between ports of different impedances is corrected. The 3D FEM and its results are those of 0.5.1.

### Added
- **Planar MoM, boards of several layers as drawn:** *Board: As drawn* reads any number of dielectric layers with metal on every
  face of a layer: inner ground planes, also with slots, vias from any layer to any other, and Lumped Ports to a ground above
  or below the line. So antennas on four-layer boards, patches fed through a slot and lines that change the layer can be
  solved with the real board edge; before, only *Infinite* had several layers, with a solid ground under all of the board.
  The whole analysis of an inverted-F antenna on four copper layers takes 27 s (3D FEM: 2 min 18 s), that of a patch over a
  slot 4 s (40 s). S11 is within 0.09 of a fine 3D FEM mesh, the best match lies at 2.395 (2.405) and 4.585 (4.585) GHz. The
  layers must have the same outline. Where two planes both end exactly at the board edge, resonances between them come out
  1 to 3 % too low (hertzon-mom 0.3.0).

### Changed
- **Planar MoM, board as drawn by default:** a new setup starts with *Board: As drawn* wherever the design can be solved that
  way, also in the Design Wizard, for a 3D FEM design that becomes planar, and through the AI assistants. Designs with
  Wave Ports or layers of different outlines and very large layouts start with *Infinite*, and Hertzon says why. Projects saved
  before keep *Infinite*. On six patch antennas of the Design Wizard from 2.45 to 24 GHz the whole analysis takes 2 to 5 s
  instead of 5 to 17 s (3D FEM: 23 s to 2 min 42 s), and S11 is closer to 3D FEM on all six. Couplers, dividers and filters
  are 2 to 28 times faster. Boards of several wavelengths take longer as drawn (the 1×4 array of the examples 39 s, on an
  infinite board 4 s); choose *Infinite* for arrays and large feed networks when the time matters.
- **Planar MoM, infinite boards 3 to 10 times faster:** a sweep now needs one factorised matrix, where before it solved the full
  problem at many frequencies. The whole analysis takes 4 s instead of 13 to 15 s for the edge-coupled filter, the hairpin
  filter, a patch antenna and the 1×4 array, 29 s instead of 4 min 48 s for a low-pass filter from 0.1 to 5.4 GHz, and 21 s
  instead of 2 min 30 s for a feed network with four outputs. It needs a fifth to a half of the memory. S agrees with a
  separate solution at each frequency to 0.0001 (before 0.0014). A slider of the tuning window answers after 3 s instead of
  8 s for the array (hertzon-mom 0.3.1).
- **Planar MoM, help:** the setup dialog, the documentation and the skills of the Claude plugin describe both boards; the
  documentation compares them with 3D FEM and has a new tutorial chapter, an antenna at the board edge.

### Fixed
- **Planar MoM, ports with different impedances:** on an infinite board (the only kind before 0.5.0) S21 was wrong by the
  square root of the ratio of the impedances: 0.49 instead of 0.99 for a transformer from 50 to 12.5 Ω. Please analyze such
  designs again. Boards as drawn and designs whose ports all have the same impedance were right. The correction is in
  hertzon-mom 0.2.1.
- **Planar MoM, metal not found:** metal with edges exactly halfway between two steps of the 10-nm reading grid was lost. On
  some substrates the couplers, dividers and feed networks of the Design Wizard stopped with "No metal", or a piece of
  copper was missing without a message. Turned sheets that touch are one conductor again.
- **Planar MoM, very thin boards:** as drawn, the resonance of a patch antenna on 0.1 mm FR4 came out 1.6 % too low, on
  0.05 mm the result was of no use. Boards thinner than 1/330 of the wavelength (0.2 mm at 2.4 GHz) now have one mesh for
  both faces. It gives the resonance of a much finer mesh within 0.2 %, in the same time (hertzon-mom 0.2.2).
- **Planar MoM, slots and lines on the underside:** as drawn, the mesh was too coarse at slots in a ground, above all where a line
  crosses them: S11 of a line over a slot was up to 0.15 away from 3D FEM, now 0.08, with 30 % more unknowns. A line on the
  underside of the board with the ground on top was taken for a ground. It has a third of the unknowns now and gives the
  same result as the board turned over (hertzon-mom 0.3.0).
- **Planar MoM:** a solution frequency without a unit is in GHz, as in the sweeps and in 3D FEM.
- **Dark theme:** empty check boxes, also in tables and lists, have an outline that can be seen, and the empty Properties
  panel has the colour of the other panels.
- **First start:** the note about compiling the solver kernels no longer stands on top of "Ready" in the status bar.
- **AI assistants:** the instructions of the MCP server name the Design Wizard and the design guides first. Claude Code
  shows a model only the first 4096 characters, and the wizard came after them, so small models built a patch antenna by
  hand. The tool `design_guide` is now also there for Claude Code with the Hertzon plugin.

## 0.5.1 (2026-12-29)

Small corrections after 0.5.0, above all for field plots in the dark theme and for the benchmark. The solvers and their
results are those of 0.5.0.

### Changed
- **Dark theme, field plots:** on a dark background the colour bars have a dark box with light text; before, a white box with
  black text stood in the dark view. The box is as wide as its title needs, so long plot names no longer stick out, and
  several colour bars stand side by side without overlapping. Figures on a white background keep the light box.
- **AI assistants:** the efficiency over a sweep (`get_results` with `kind=efficiency`) reads the far fields once instead of
  once per frequency: under a second instead of a minute for 201 frequencies. It lists 41 frequencies at most, or those
  asked for with `frequencies` or `max_points`.

### Fixed
- **AI Chat:** the list of actions shows what each call was about (setup, kind of result) instead of `{`.
- **Hertzon Bench:** the reference S-parameters of the two tests with copper are computed with the corrected conductor loss
  of 0.5.0. Against the old ones the hairpin filter used up 0.045 of the 0.05 allowed, so that a slightly different mesh
  could have failed the check. Models, times and scores are unchanged.

## 0.5.0 (2026-12-29)

Hertzon 0.5 brings Hertzon's own method of moments to boards that end. The experimental solution type *Planar MoM* now
solves antennas on small boards and at the board edge with the substrate and the ground as they are drawn, in about a
second for a whole sweep with gain and efficiency, and agrees well with the 3D FEM on the boards tested. The 3D FEM
itself used to overestimate the conductor loss along the edges of traces. This is corrected, so efficiencies are higher
and insertion losses lower than in earlier versions. Also new: the import of ODB++ jobs, rounded microstrip bends and
tools to arrange parts on the board.

### Added
- **Import of ODB++ jobs** (Discussion #640): File > Import PCB reads the `.tgz` or `.zip` archive of a layout tool, or its
  folder, with the copper of all layers, nets, pads, blind and buried vias, slots, the board shape and, when the job has
  it, the stackup. The net filter and the ports on pads work as for a KiCad board. Checked with jobs of KiCad 9 and 10;
  jobs of other tools are not tested yet.
- The PCB import, its documentation and the AI skills say which file to take: the KiCad board, then an ODB++ job, then
  Gerber files.
- **Rounded bend for microstrip lines** (*Rounded Bend*, MCURVE, with W and the radius of the centre line) in the
  schematic, on the board and with true arcs in the 3D layout. In Board Layout, right-click a line > Insert Bend >
  *Rounded bend* asks for the radius and splits the line without changing its whole length. *Create Circuit*
  recognizes rounded bends in a 3D design, true arcs as well as polygons.
- **Board Layout, arranging parts:** *Align* with *Maintain Spacing* (parts stop before the ones in their way), the
  Align menu on the key **A**, *Move* by X and Y (**M**), *Flip* left to right (**X**) and top to bottom (**Y**), and
  grips at the ends of a selected microstrip line to drag it longer or shorter.
- The project file format (`.hzn`) is described in `docs/FILE_FORMAT.md`: layout, modelling history, how assignments
  refer to faces, units and expressions, the format version (discussion #406).
- **Planar MoM on boards that end where they are drawn** (setup option *Board: As drawn*, experimental): the substrate ends
  at its outline and the ground is as large as it is drawn, with any shape or none. Antennas on small boards or at the
  board edge, such as inverted-F antennas, are solved in about a second per sweep, with S-parameters, surface currents,
  the far field in all directions, and gain and efficiency over frequency. Against 3D FEM the resonances are within
  0.5 % and the radiation efficiency within about 2 points on the boards tested. One dielectric layer with metal on both
  faces, vias, lumped ports from the ground to the line or across a gap ([docs/PLANAR_MOM.md](docs/PLANAR_MOM.md)).
  Example: File > Open Example > PlanarInvertedF_2G4.
- **Planar MoM, large boards:** arrays with more than 16,000 unknowns, or whose matrix does not fit into the memory, are
  solved with a compressed matrix and characteristic basis functions (CBFM, after OpenCBFM by Rob Maaskant): 32
  patches with 39,819 unknowns in 38 s and 3 GB per frequency. Smaller models are solved as before.
- Design guide *results-check*: passive multiports are also checked with all ports driven together (largest singular
  value of the S matrix), by Jiachen Li.

### Fixed
- **Conductor loss of traces, patches and ground planes** (Finite Conductivity on sheets) was mostly too high, up to
  1.9 times the exact loss of strips and microstrip lines and 3 times on a coarse first pass, because the finite
  elements overestimate the loss along the free edges of a sheet. From the second adaptive pass on it is now within
  about 10 %, so antennas show a higher efficiency and filters a lower insertion loss: 1.8 instead of 2.1 dB for an
  edge-coupled filter at 5 GHz. Passes, time and memory stay the same. Solutions with Finite Conductivity from earlier
  versions are marked as outdated.
- A CAD design of many imported parts opens and solves much faster: building it removed temporary copies of the
  bodies read from the files, which took time that grew with the square of the number of parts (400 STEP parts:
  first opening 285 s before, about a minute now).
- *Create 3D Layout* of a circuit made with *Create Circuit* stopped with a circular variable reference where the parts
  use the variables of a generated layout (`MS1_L`).
- Planar MoM: the coupling of distant parts of a board of many wavelengths was wrong (an array 33 cm wide at 10 GHz:
  S11 off by 0.007, now below 0.0001). Smaller boards are not affected.

### Changed
- Several parts dragged together on the board keep their places to each other and snap as one group.

## 0.4.30 (2026-12-27)

### Added
- **Export of the 3D view for papers**: Modeler > Export > *3D View* (also in File > Export, on the Model and Desktop
  ribbons and in the context menu of the view) saves the view as PNG, PDF, SVG or EPS. The templates
  IEEE_TAP_SingleColumn (3.5 in) and IEEE_TAP_DoubleColumn (7.16 in) set width, lettering, resolution and a white
  background; coordinate system, scale bar, grid and navigation cube can be switched on and off. PDF, SVG and EPS hold
  the model as shapes and the lettering as text; field plots are embedded as a picture in the chosen resolution, with a
  slim colour bar and round numbers.
- **PDF + LaTeX**: a PDF without lettering and a `.pdf_tex` file that sets the lettering in the font of the paper
  (`\input{model.pdf_tex}`).
- Saving a report plot (the save button of the plot or right-click > **Save Plot...**) offers PNG, PDF, EPS, SVG and
  TIFF, the templates **IEEE_TAP_SingleColumn** and **IEEE_TAP_DoubleColumn** (3.5 and 7.16 in wide, 9 pt lettering,
  white background, 600 dpi), and **PDF + LaTeX**: a PDF without lettering and a `.pdf_tex` file that sets it in the
  font of the paper (`\input{plot.pdf_tex}`).
  The dialog shows a preview of the file and can leave out the title, legend, markers, bandwidth and the circles of
  the solved frequencies; the plot on screen keeps them.
- **MCP tool `animate_field_plot`.** An AI assistant animates a field plot in the 3D view over the phase, the stored
  frequencies or the excitations, as with *Animate*, sets the speed, pauses at a frame, and saves the animation as a GIF
  exactly as the view shows it. It can also save an animation the user started.
- Every AI assistant now gets Hertzon's design guides, not only Claude Code with its plugin: the MCP tool
  `design_guide` returns the guides (design loop, antennas, circuit first, checking results), and a short version comes
  by itself with the answer of the first tool call. Claude Code with the plugin has them as skills and gets no second
  copy. The agents of the AI chat are pointed to the same tool.

### Changed
- Dark theme: report and preview plots are dark too, with lighter curve colours. Saved and copied plots look as on
  the screen; for reports and papers, **Save Plot** and the right-click menu offer a **white background**.
- The first start no longer draws plots in another style than later ones (loading the material library had changed
  matplotlib's settings).
- Choosing another theme in Tools > Options says that it takes effect after a restart and offers **Restart Now**
  (with the usual question to save; the open project is opened again) or **Later**. Nothing is restarted while an
  analysis runs.
- The window stays responsive while the GIF of an animation is written, and it answers AI assistants while it computes
  a plot, so they no longer take it for closed.
- At the end of an optimization the Message Manager says which evaluation is the best, whether it meets the goals and how
  to apply it to the design. The design itself keeps its values, so optimizations that run one after the other are not
  disturbed. A click on the message selects the optimization in the Project Manager.

### Fixed
- AI assistants: `run_simulation` saves the project itself. In a new project without a file it stopped with "save the
  project first"; now the project is saved under a free name in the folder where Save As starts, and the assistant and
  the Message Manager say where. Nothing that exists is overwritten.
- AI assistants: after `save_project` with a new path the next steps go on with the new file, not the one before.
- Fields Calculator: dragging the border of a panel beside it (AI Chat, Project Manager) makes the Equations tab
  narrower, as with the 3D Modeler. Before, the tab kept its width and was pushed aside.

## 0.4.29 (2026-12-27)

### Added
- A dark theme (#757): Tools > Options > General > *Theme* is Light (the default), Dark or Same as system, which
  follows the light or dark setting of the operating system. It takes effect at the next start. Report and preview
  plots stay on white, so they look in a document as on the screen.
- An **Apply** button in the dialogs that open by double-click on an object or one of its commands: the model follows
  and the dialog stays open, to try dimensions one after the other (#750). Each Apply is one undo step.
- Privacy policy (docs/PRIVACY_POLICY.md, linked from README and website): when Hertzon connects to other computers and
  what it sends.
- Every installer and package of a release gets a build attestation by GitHub, so anyone can check that a download was
  built from this repository (`gh attestation verify <file> -R c8501024/Hertzon`).
- SECURITY.md says how to report a security problem. CodeQL checks the code of every pull request, and Dependabot keeps
  the GitHub Actions of the build up to date.

### Changed
- Windows: `Hertzon.exe` and `hzmesh.dll` in the installer are compiled from their sources on GitHub Actions in the same
  run that builds the installer. `Hertzon.exe` stays the same file from release to release, so virus scanners do not meet
  a new unknown program each time (#858).

## 0.4.28 (2026-12-26)

### Fixed
- United cylinders of the same radius that end one radius past each other's axis are meshed in every direction; one
  direction still failed in some runs (#850).

## 0.4.27 (2026-12-26)

### Changed
- README, website and tour video put multi-fidelity (circuit, Planar MoM, 3D FEM) and Hertzon's own planar MoM solver
  first, with one filter solved on all three levels.
- README and website name KiCad Prism, which reads the KiCad boards of the PCB import, and the contributors list is
  up to date.

### Fixed
- With "Material override" off, an air or dielectric object completely inside a copper body is open as intended; its
  faces no longer get the copper surface, which solved the opening as a closed wall (#851).
- Two united cylinders of the same radius that end one radius past each other's axis are meshed, and a cone with
  equal radii is built as a cylinder (#850).

## 0.4.26 (2026-12-25)

### Changed
- SPARTA 0.3.9 instead of 0.3.2 (the optional matrix solver, "Auto" on a Mac where it is installed): 5 to 34 % less
  memory with the same results, so the memory guard lets larger models take more passes.
  The update of Hertzon on macOS and Linux updates an installed SPARTA.

## 0.4.25 (2026-12-24)

### Added
- A step-by-step guide for the installation on a Mac, for users who have never used Terminal, with updates, removal and
  common problems: docs/INSTALL_MACOS.md, linked from the README, the website and the release notes.
- **3D patterns on the model at any frequency.** A radiation pattern under Field Overlays has its own quantity,
  solution and frequency: every solution with far field data, such as a Discrete or Fast sweep with *Save far fields*.
  The legend shows the frequency.
- **Animate** runs a 3D pattern over frequency, with the player and the GIF export of the field plots. Colour scale and
  size reference are the same in all frames. Field plots on screen with several frequencies run along.
- **Plot settings in Properties.** Select a field plot, a radiation pattern or a mesh plot under Field Overlays: its
  settings (quantity, solution, frequency, phase, excitation, cut position ...) are in the Properties panel and the
  view follows every change, with undo. An infinite sphere under Radiation shows its angles and the settings of its
  pattern there, or puts the pattern on the model.

### Changed
- Close in the animation player draws the plots with their own settings again instead of leaving the last frame.
- AI chat: *Default model* names the model it stands for. The sign-in window only signs in, closes by itself when that
  worked, and the chat confirms the sign-in (#835).

### Fixed
- The 3D pattern on the model is turned with the coordinate system of its infinite sphere; it was always drawn along the
  global axes.
- The ranking of the benchmark site fits the window of a laptop: the score follows the system instead of
  sitting in the last columns, which were cut off, and the page is wider. The runs of a system show their total
  scores first.
- macOS: the memory guard stopped adaptive refinements, and with them Hertzon Bench tests, with memory left. The
  solver's own memory was unknown there and counted as that of other programs, and the file cache as used. Fast
  sweeps, parallel sweeps, Derivative Tuning and the check for the workstation tests use the corrected figures too.

## 0.4.24 (2026-12-24)

### Added
- The navigation cube of the 3D view has clickable edges and corners, can be dragged to rotate the view and has
  buttons to zoom, fit and pan. Size, corner and buttons are set in Tools > Options > Modeler (#756).
- Legends of field plots sit on a light box with a frame, so they stay readable over dark fields and models,
  and can be dragged with the mouse to another place (#771). The box can be switched off in Tools > Options.
- MCP tool `line_calc`: Tools > Transmission Line Calculator for AI agents, analysis and synthesis of all its
  line types (e.g. the microstrip width for 50 ohm) with the same values and warnings as the window (#809).
- The colour of the selection, its outline and the background of the 3D view can be chosen in Tools > Options >
  Modeler, with a button for the default colours (#757).
- **PCB import: true arcs** (#812). Round pads, track ends, arc tracks, clearances and curved edges become arcs
  instead of 48 segments per circle: fewer edges and a mesh that is 10 to 20 % smaller at the same accuracy. Clear
  *True arcs in the copper* in the import dialog (`true_arcs` in the MCP tool `import_pcb`) for segments. Holes of a
  covered polyline can have arcs too (*Hole segment types*).
- **KiCad boards are imported directly.** File > Import PCB (and MCP `import_pcb`) reads a `.kicad_pcb`: copper of
  every layer with its nets, vias, slots and holes, the outline and the stackup with εr and tan δ, without plotting
  Gerber files first. *Only these nets* (`GND, /RF/*`) imports a part of the board. See docs/PCB_IMPORT.md.
- **PCB import: lumped ports on the pads of a KiCad board** (#824). Check pads in the import dialog (`ports` and
  `reference_net` in the MCP tool `import_pcb`): each gets a 50 Ω port down to the nearest copper of the reference net.
- **PCB import: lumped ports between two pads of a part** (#824), e.g. where a series capacitor sits: a flat sheet in the
  gap between the pads.

### Changed
- **Round copper sheets are solved round.** The rim of a disc, ring or curved track that is a sheet with a Finite
  Conductivity boundary was solved as the polygon of its mesh edges, up to 0.14 mm beside the circle for a ring of 6 mm
  radius. It is now curved like every other round face (EMerge 4924479). Narrow curved tracks of conducting sheets also
  start with shorter mesh edges along both rims. A ring drawn with circles now resonates where the same ring made of
  48 segments does (#812).
- Material choices (ribbon, Properties, object and assignment dialogs) list the materials of the project first:
  those defined or used in it, with vacuum, pec and copper. "Material Library..." opens the full library (#755).

### Fixed
- **Board view and 3D layout: pins of long packages point outwards.** On a package that is longer than wide (SO-16,
  TSSOP-28) the pins near the ends of the rows were turned by 90°: their lines left across the next pin, and their pad
  ports sat on the long edge. The side now follows the lead and not only the position of the pad (#829).
  In saved boards with such packages the lines of these pins have to be connected again; Hertzon warns about them.
- **PCB import: outlines drawn with several line widths.** Every contour of the outline is now measured from the centre
  of its own line. The most used width of the file was taken for all of them, so a cut-out drawn with a wider line than
  the board edge came out too small, or the board itself was too small or too large (#808).
- **"The outline crosses itself" for an outline that does not.** Two edges of a covered polyline that lie almost, but not
  exactly, on one line were taken for crossing edges even when they are far apart (#810).
- **Interpolating sweep: "not enough arguments for format string".** Fitting the sweep could fail with this error
  when two pole pairs of the fit had exactly the same real part, for example next to a waveguide cutoff.

## 0.4.23 (2026-12-22)

### Added
- **Optimizations of Planar MoM designs, and "MoM then FEM" in the Design Wizard.** The Derivative Trust Region
  now runs on planar designs: each round samples its model with a few planar solves around the design (two per
  variable, in parallel) instead of the tuning model of a 3D mesh, which a planar design does not have (the
  wizard patch at 2.45 GHz reaches -20 dB in about half a minute). The patch designer, the Design Wizard (array
  element) and the MCP `create_structure` offer the solver *FEM*, *MoM* or *MoM then FEM*: the last adds a
  planar copy of the 3D design whose optimization runs first (new optimization property *Planar MoM design
  (first stage)*), and the 3D optimization continues from its optimum. The AI skills antenna-design and
  hf-design-loop describe the choice and what the planar solver leaves out.
- **Example and tutorial for Planar MoM.** File > Open Example > PlanarPatchArray_10G: a 1×4 patch array with its
  feed network at 10 GHz, solved in about 11 s, and the same model for 3D FEM. Tutorial chapter 18 goes through the
  board, the results, tuning and the comparison.
- **Results menu of Planar MoM designs.** *Create MoM Solution Data Report* (Rectangular Plot, Smith Chart, Data
  Table) plots the S-parameters like the Modal and Terminal reports do. What a planar design cannot show or use
  (Fields Calculator, E and H without the setup option, far fields without an infinite sphere, eigenmode setup,
  mesh operations, radiation boundaries, lumped elements ...) is greyed out in the menus and the ribbon, and the
  tooltip says why. Solution Data shows the layers and the size of the planar mesh instead of adaptive passes.

### Fixed
- Planar MoM: *Animate* works on the surface current (it stopped with "No field data saved for this solution").
- Planar MoM: a field plot of E or H on XY without a cut position lies just above the metal; it floated far above
  the board.
- Planar MoM: Near Field Line reports work with the setup option *E and H fields*.
- Planar MoM: *Analyze* on a sweep and every evaluation of an optimization solve only that sweep.
- Planar MoM: Validate no longer asks for a radiation boundary for a far field setup; Touchstone files name the
  method of moments as their solver.
- Planar MoM: some metal sheets with many edges were read as empty ("No metal on the layers") although the model was
  right.
- Radiation patterns of planar designs start at a useful value; the directions below the infinite ground plane
  stretched the axis to -300 dB.
- Validate no longer says that the planar solver does not compute far fields.

## 0.4.22 (2026-12-22)

### Added
- **Planar MoM designs (experimental).** A third full-wave option for layered boards: Start page > 3D FEM >
  High frequency > Planar MoM, or Simulation > Solution Type. The 3D model of a board (dielectric layers, metal faces, ground planes,
  vias, lumped or wave ports) is read as a layered stack and solved with the 2.5D method of moments of
  [hertzon-mom](https://github.com/c8501024/hertzon-mom): a filter sweep takes seconds instead of minutes.
  Validate lists what the planar solver does not use (air box, board outline) and what stops it (half planes,
  lumped elements, dielectric bodies). Results are S-parameters and Touchstone files, surface-current field
  plots (Mag_Jsurf, ComplexMag_Jsurf, Vector_Jsurf) and far fields on an infinite sphere (pattern,
  directivity, gain, efficiency). Ports may point in any horizontal direction (for example the ports around a
  lens). Tuning solves the design again for every slider position. With the setup option *E and H fields*
  Plot Fields also shows E and H in and above the board. The solver uses the symmetry of the matrix for fill
  and solve. See docs/PLANAR_MOM.md.
- **AI chat: choose the Claude model version.** The model list of a new chat now offers fixed versions (Fable 5.2, Opus 5.6, Opus 5.5, Opus 5, Sonnet 5.6, Sonnet 5.5, Haiku 5.5) besides Opus, Sonnet and Haiku (newest). *Other model …* takes any name Claude Code accepts (for example a newer model or `opus[1m]`) and keeps it in the list.

### Fixed
- **Every solve stopped at the start after the update to 0.4.21 on some Windows installations** ("AttributeError:
  'NoneType' object has no attribute 'split'", exit 1). The update had left an empty metadata folder of the
  previous EMerge version next to the new one, and Python then read no EMerge version. The solver now reads past
  such leftovers, the installer and the update remove them, and Validate warns when one is there.
- A failure while the solver loads (before the analysis starts) is now recorded like any other failure: the
  message manager and the MCP get_status show the error with its full traceback (file and line), not only the
  exit code.

## 0.4.21 (2026-12-21)

### Added
- **Experimental marking of the low-frequency solution types.** Electrostatic, DC Conduction and Magnetostatic
  carry an orange exclamation mark and "Experimental" on the start page (New Project, Insert Design) and in
  Simulation > Solution Type; the tooltip explains that their results are not yet validated as broadly as the
  high-frequency solution types.
- **Magnetostatic designs.** Start page > 3D FEM > Low frequency > Magnetostatic, or Simulation > Solution Type.
  Excitations *Coil* (current per turn and number of turns; assigned to an object it is a winding around an axis,
  assigned to two faces of one object the current enters at the first and leaves at the second) and *Permanent
  Magnet* (remanence Br and direction; the recoil permeability is the material's), boundaries *Magnetic Symmetry*
  (flux normal to the faces) and *Magnetic Insulation* (flux along the faces, as on the outer faces). Iron is a
  material with a permeability (linear). Adaptive passes (hzAURA) until the energy and the inductances change less
  than *Percent error*. Results in Solution Data > Inductance: inductance matrix, coupling coefficients, flux
  linkage and DC resistance of every coil, magnetic energy; reports of L(i,j), Coupling(i,j), Psi(i), Rdc(i) and
  Energy over the passes or a parametric sweep; field plots of B, H, A and J for the excitations as set and for
  1 A per turn in each coil. Needs EMerge with its magnetostatic module (the pin moves to it).
- **DC conduction designs.** Start page > 3D FEM > Low frequency > DC Conduction, or Simulation > Solution Type.
  Excitations *Voltage* (a terminal) and *Current* (a current into the model through faces or into an object),
  boundary *Ground*. PEC bodies are electrodes, the current flows in the materials with a conductivity, insulators
  carry none. Results in Solution Data > Resistance: conductance and resistance matrix (to Ground, else to the
  first terminal), terminal currents, electrode potentials, the potential where a Current excitation enters, and
  the dissipated power; field plots of Voltage, E and the current density J.
- **Reports and parametric sweeps of static quantities.** Results > Create Static Parameters Report (Rectangular
  Plot, Data Table) with C(i,j), Q(i), Energy (electrostatic) or G(i,j), R(i,j), I(i), Power (DC conduction) and
  V(conductor), over the adaptive passes or, with Families, over the variables of a parametric setup. The
  Calculations of a parametric setup take the same expressions.
- **Electrostatic designs (low frequency, first stage).** Start page > 3D FEM > Low frequency > Electrostatic, or
  Simulation > Solution Type. The same modeler, project tree and menus as the high-frequency designs, without
  ports, sweeps, far fields and S-parameter results. Boundary *Ground* (0 V), excitations *Voltage* (a terminal of
  the capacitance matrix) and *Charge* (a floating conductor with a total charge); metals are equipotential
  conductors, the rest is dielectric with its static permittivity. Adaptive passes (hzAURA) until the stored energy
  and the capacitances change less than *Percent error*. Results: capacitance matrix, charges, conductor potentials
  and energy in Solution Data > Capacitance, and field plots of Voltage, E and D for the excitations as set and for
  1 V on each terminal.

### Fixed
- **gmsh below 5 for now.** gmsh 5.0.0 (December 2026) gives a degenerate initial mesh on macOS for a plain
  rectangular waveguide (one tetrahedron without volume, the solve then gives NaN). Installs stay on gmsh 4.15 until
  gmsh 5 is checked.
- **Classic 3D Delaunay also under gmsh 5.** gmsh 5 meshes volumes with a new parallel Delaunay by default, which
  leaves tetrahedra without volume on thin substrates and plain waveguides (the patch antennas on 0.1 and 0.25 mm
  stopped with NaN in the first pass). Hertzon now always meshes volumes with the classic Delaunay of gmsh 4.
- **AdaptivePasses with the port post-processing (#778).** The AdaptivePasses solution showed the S-parameters
  of every pass as the solver gave them, before the port post-processing that LastAdaptive and the sweeps get
  (de-embedded lumped port parasitics and line, wave-port de-embedding, renormalization), so the last pass did
  not match LastAdaptive (e.g. the reactance of Z11 with de-embedded lumped ports). Every pass now keeps its
  post-processed S-parameters as well, and results of older versions get the post-processing when they are
  shown. Delta S, the mesh and the solved S-parameters are unchanged.
- **PEC backing behind the port (#781).** A backing box on the negative side of a port got the position
  `number-thickness` (e.g. `-10-0.4mm`), and a value without a unit next to one with a unit is read in metres, so
  the box landed metres away. The value now gets the design unit (`-10mm-0.4mm`). A box behind a port sheet drawn
  in a relative coordinate system is created in that coordinate system (it was made in the global one).
- **Matrix Data names every row (#784).** The matrix named a row by its port and the remaining rows by number
  (several modes, terminals); every row and column now has the name of the list of ports below it.
- The Delete key removes the selected traces of a report (#784).
- The pulsing busy symbol next to the mouse pointer no longer shows over other programs: it is drawn only while
  Hertzon is the active application and the pointer is over one of its windows.
- A Subtract of sheets that cuts nothing because a tool lies parallel to the sheet but off its plane (for example
  in another coordinate system) says so in the messages, with the distance (#782).

## 0.4.20 (2026-12-17)

### Added
- **Patch array with any element.** The Design Wizard's patch array takes any 3D design of the project with one
  port on its edge as the element (an inset-fed patch, a circular patch, an own design), next to its own side-fed
  patch. It makes the elements (copies on the array's board, the element's own substrate and ground left out,
  one shared set of its variables), the corporate feeds for Edit Sources > From Circuit, and the whole array as
  one circuit when the H-tree fits between the elements: elements fed from below or above keep their orientation
  and get a tee beyond their feed points, a check against the elements' copper leaves the whole array out with
  the reason when a line comes too close.
- **Feed network alone.** Element *None* makes only the whole-array feed, with a port at the feed point of every
  element (given by its position, direction and the element's size), as a circuit and its 3D layout. Elements of
  any wizard or tool go on it as EM blocks in place of the ports. EM blocks have the properties `Mirror` and
  `OwnBoard` (False: the block sits on the layout's board without its own substrate and ground).
- The wizard preview draws copied blocks where they are (moved, turned, mirrored).
- **Transmission Line Calculator (Tools menu).** Impedance, effective permittivity, guided wavelength, loss,
  electrical length and delay of microstrip, coupled microstrip (even/odd, differential, coupling), stripline,
  coplanar waveguide with and without ground plane, coaxial line, rectangular waveguide (TE10, cutoffs, Z_TE and
  Z_PV) and substrate integrated waveguide (effective width, cutoffs, via rules p ≤ 2d and p < λc/4). Synthesis of
  the chosen dimension for a wanted impedance (W and S for wanted Z0e/Z0o, the width for a wanted cutoff of the
  guides) and of the length for a wanted electrical length. Substrates from the material library. A calculator
  only: nothing is written into the project. Until now the line calculator was only in the component dialog of
  circuit lines.

### Fixed
- **Integration lines follow their port sheet when a variable changes.** A line drawn in the 3D view or placed
  automatically on a lumped port (or a wave port, any mode) was stored as plain numbers, so it stayed behind when
  the sheet moved or changed size with a variable (the length of a microstrip feeding the port, the substrate
  height), also in parametric sweeps, optimization and tuning. It is now written relative to the rectangle or box
  the sheet is made from (Position + fraction of its size, e.g. `-w/2 + 0.5*w,L,0;-w/2 + 0.5*w,L,h`) and stays on
  the same spot of the sheet. Lines in numbers in older projects and from the AI interface are converted the same
  way when they lie on their sheet; lines typed as expressions are kept as they are. Lines that already lie away
  from their sheet are left unchanged: draw them again once.
- **Lumped ports on the outer boundary are refused.** A lumped port must lie inside the solved region, with field
  on both sides of its sheet. On the outer boundary of the model (an air region ending at the port, a port on the
  face of a substrate without air beyond it) it fed one side only and gave wrong S-parameters, with just a warning
  in the log. The solve now stops before meshing and names the port: extend the air region beyond it, or use a
  wave port there. With Auto Open the air reaches past every port, so those models are not affected.
- **Memory guard less cautious where it had no reason to be (#628).** Without an enabled sweep the guard no
  longer keeps the 15 % reserve of a sweep on the final mesh: a 4×4 patch array with all sweeps off stopped a pass
  early on it. And a refinement that continues from the stored mesh (MaximumPasses raised, Analyze again) learns
  the memory growth from the stored pass before its re-solved last pass, instead of assuming the cautious n^(4/3)
  and stopping again at once. Models with an enabled sweep run exactly as before (patch on 0.25 and 0.1 mm,
  edge-coupled filter, hairpin filter: same meshes, passes, S-parameters and memory). Hairpin filter without a
  sweep and without a pass limit on 15 GB: 10 passes instead of 9 (87k tetrahedra, peak 12.6 GB, Delta S
  0.068 → 0.055, 172 s instead of 135 s).
- **AI chat finds Claude Code in more places on Windows.** Besides the PATH of the Hertzon process it now reads
  the current PATH from the registry (a Hertzon started before the install missed the new folder), the WinGet and
  Scoop folders, npm next to an unpacked Node.js and the Claude Code that comes with the Claude desktop app. A
  clearer message when nothing is found.

## 0.4.19 (2026-12-11)

### Added
- **Impedance definition Zwave** for wave ports, next to Zpi, Zpv and Zvi: Zo of the port is then the wave
  impedance of the mode, E_t / H_t (eta0 k0 / beta for TE and TEM modes, eta0 beta / (k0 er) for TM modes,
  reactive below cutoff). It needs no Integration Line. For TE10 of a WR-187 type guide it matches
  eta0 / sqrt(1 - (fc/f)^2) to 1e-4. The S-parameters do not change; terminal solutions keep Zpi. The wave
  impedance of every mode is also kept with the results (expression Zwave(i)).

### Fixed
- **Interpolating sweep next to a waveguide cutoff** is reproducible. The sweep keeps its solution points 1 % clear
  of a cutoff, so the frequencies between the last solution and the cutoff were extrapolated by the rational fit,
  which then varied from run to run with the last digits of the solver (a 100 mm waveguide at 3.15 GHz: S21 0.60
  to 0.65, S12 and S21 up to 0.05 apart). Those frequencies are now solved, and solved frequencies keep their
  solved values instead of the fit's (spread between runs below 1e-4, S12 = S21).
- **Circuit ports on waveguide blocks.** A circuit port on the wave port of a 3D design block whose mode is a
  waveguide mode (TE or TM, with a cutoff, not renormalized) takes the reference impedance of that mode from the
  block, with a warning when its own Z0 differs. A waveguide mode has no voltage; with 50 ohm two halves of a
  waveguide did not give the whole one (|S11| up to 0.95 instead of 0.001). Ports on lines (TEM, quasi-TEM) keep
  their Z0.
- **Project tree: clicking the selected item again** shows it again. Clicking the design after a body was shown
  in the Properties panel kept the body, because the design item was still selected and nothing changed (#751).
- **Results window of a new parametric or optimization run** no longer shows the results of the previous run
  until the new run writes its own. It opens empty, names the swept variables, and replaces a results window of
  the same setup that is still open (#752).
- **Report category Gamma** lists the propagation constant of the port modes, Gamma(i) = alpha + j beta in 1/m,
  next to Port Zo. It listed the reflection coefficient S(i,i), which stays under S Parameter; the separate
  category Propagation Constant is gone.
- **Zo of a waveguide port over frequency.** A port face of one material has its modes solved at one frequency
  and scaled to the others, and every frequency showed the impedance of that one frequency (a WR-187 type guide
  from 2 to 5 GHz: 309.5 ohm everywhere). Zo now follows the wave impedance of the mode: for TE10 Zpi =
  pi^2 b/(8a) Z_TE, within 0.2 % of the formula from 5 GHz down to the cutoff, and the reactive (inductive) Zo
  of the decaying mode below it. Between the solved frequencies of an interpolating sweep, gamma^2 is interpolated
  in f^2 and Zo with the wave impedance (Gamma near cutoff 0.5 % off before, now 1e-6). S-parameters unchanged.
- **Zpv or Zvi on a hollow waveguide without an Integration Line** shows Zpi, as before, and now says so in the
  Message Manager with how to get Zpv or Zvi (draw an Integration Line across the guide).

### Changed
- **EMerge 3.0.10.** The FEM solver core moves from 3.0.6 to 3.0.10, merged into Hertzon's EMerge branch with
  its curved elements, hzAURA and converged port Zo (#760). It needs less memory (peak RAM 3 to 21 % lower on
  the benchmark models) at the same meshes, passes and S-parameters, and finds degenerate port modes more
  reliably. Two fixes on top: the per-frequency port mode tracking of a sweep solved more than twice the number
  of modes it needed (a fast sweep with wave ports took up to 29 % longer than before), and it no longer logs
  errors for evanescent candidate modes. SPARTA stays an optional install.
- **AI Chat button on the Desktop page of the ribbon.** The chat stays off by default; the button (or View > AI
  Chat) switches it on with one click after asking once whether you want to try it, and then shows or hides it.
- **Double-click on a field plot** in the project tree shows it in the 3D Modeler tab, in front of the other
  field plots, also from a report or the Equations tab. Modify... is in its context menu (#758).
- **Parametric setup shows the nominal value** of each variable: in the Sweep Definitions table (column Nominal)
  and in Add/Edit Sweep, to choose the sweep range (#759).

## 0.4.18 (2026-12-10)

### Added
- **Converged wave port Zo.** The characteristic impedance of TEM wave ports was taken from the coarse port face
  of the 3D mesh and came out 4 to 25 % too low on thin or narrow lines (a 100 ohm microstrip on 0.508 mm showed
  about 88 ohm, #723), although the S-parameters had converged. Zo is now converged on a separate, adaptively
  refined 2D mesh of the port face (100 ohm line: 98.6 ohm, 50 ohm line: 50.0 ohm), checked across the setup band,
  and in a terminal solution the terminal voltages as well (a coupled pair: Zdiff 95 to 103.5 ohm, uniform fine
  reference 103.2). The 3D mesh, the passes and the S-parameters normalized to the port mode are unchanged;
  renormalized and terminal S-parameters, Touchstone files and tuning goals now refer to the accurate Zo. New
  setup options (tab Options, also through MCP `set_setup`): **Converge wave port Zo** (default on; off gives the
  earlier behaviour) and **Wave port Zo tolerance** (default 0.3 %). The converged port face is kept in the
  results and reused by later runs; the first run of a new port takes about 2 to 5 s longer.
- **Zo of waveguide and dispersive port modes.** Wave ports on hollow waveguides showed the placeholder 50 ohm as
  Zo; they now show the impedance of the mode (WR90 TE10 at 10 GHz: 274 ohm, from the wall current, or along an
  Integration Line). Quasi-TEM modes of a line at high frequency get their Zo from the integration lines too. The
  automatic voltage line of a two-conductor port starts in the middle of the conductor instead of at the closest
  mesh node (often the edge of the trace). S-parameters normalized to the port mode are unchanged.
- **PEC backing for wave ports.** A wave port needs the field on one side only: on an outer face of the model or
  with metal behind it. With Auto Open the air goes all around the model, so a port sheet at the end of a line had
  air on both sides; the port mode was then not the mode of the line and the S-parameters did not converge
  (#723). Such a port is now found when it is assigned: its dialog opens on the new PEC Backing tab, which
  proposes a PEC box behind the port with a suggested thickness (a tenth of the port, an expression in design
  units), shows it in the 3D view on the side away from the model and puts it on the other side with Flip Side;
  the box takes the expressions of the port rectangle, so it follows its variables. Right-click a wave port >
  PEC Backing... adds it later. Switching to Auto Open warns about every wave port that needs one, and the
  Validation Check and the solver start stop with an error that names the port and the fix.
- **Closed model as the other fix for a wave port in the air.** The PEC Backing tab of a wave port also offers
  "End the air at the port plane instead (closed model)": the air region gets no padding on that side and its
  open boundary leaves that face, so the port lies on an outer face of the model. With Auto Open an explicit
  region of the same size with the same open boundary takes its place (Auto Open off, the padding fixed from then
  on); a second port takes the padding off that region on its side too. Offered when nothing of the model lies
  beyond the port plane. MCP: new tool close_model_at_port, and the warning of assign names both ways.
- **AI Chat inside Hertzon (experimental, off by default).** Tools > AI Assistants > "Show the AI chat in Hertzon"
  adds a dock on the right (View > AI Chat) that runs the Claude Code you installed and signed in to, with
  Hertzon's MCP tools bound to this window and the skills of the Hertzon plugin. Answers and tool calls stream in,
  a coloured dot shows whether the agent works, waits for an analysis, has finished or stopped; "Hertzon tools
  only" (default) leaves it no shell and no file writing. Hertzon never handles your credentials
  ([MCP.md](docs/MCP.md#ai-chat-inside-hertzon-experimental)). Each project keeps its chats in `Project.hzai`
  next to the `.hzn` (saved after every answer, with a copy of the conversation so a chat goes on after the
  project moved); several chats run side by side and appear in the Project Manager under AI > Claude with their
  status colours. Switching the chat on asks first: it is highly experimental.
- **Board layout: align, extend, insert a bend, properties.** In the board view of a circuit, Arrange > Align lines
  the selected parts up on an edge or centre, or spaces them evenly (Distribute; three parts: the middle one is
  centred between the others); locked parts stay and are the reference the others align to. Extend Line makes the
  selected microstrip line longer until its open end reaches the pin of its net straight ahead (its L in the
  schematic changes, nothing is added). Right-click a line > Insert Bend splits it at that point into two lines
  with a mitered bend or a corner, turning left or right; the schematic gets the second line and the bend, wired
  in. Properties (or a double-click on a part) opens the part's values as in the schematic, and the Properties
  panel follows the selection (#566).
- **Field plots inside volumes as iso surfaces.** A scalar field plot inside selected solids (Plot on
  "(selection: inside solids, volume plot)") now shows nested see-through iso surfaces of the field in the
  solid's tetrahedra by default: the weak values faint, the strong ones more opaque, so the strong field inside
  shows through. Modify Attributes > Plots chooses the style (Iso Surfaces or the dot Cloud as before) and the
  number of iso surfaces; the iso values follow the colour scale (limits, log, dB), the phase slider and the
  phase animation. Vectors keep their arrows. Also in the MCP tool `set_field_plot` (`volume_type`, `iso_surfaces`).
- **Board layout: position, lock and a clear switch.** In the board view of a circuit (Board Layout), the
  Position fields show the X, Y and rotation of the selected part, and a typed value places it exactly (no grid,
  no snapping). Lock (L, also on right-click) fixes the selected parts: they cannot be dragged or turned and Auto
  Place keeps them; a padlock marks them. The mouse position on the board is shown next to the status line.
- **De-embedding of lumped ports** (Post Processing tab of a Lumped Port, *De-embed port parasitics*): removes the
  shunt capacitance across the port sheet and the series inductance of the current along its height from the
  S-parameters, so the reference plane moves from the sheet to the conductors, useful on thick substrates (#717).
  *Port simulation* solves two short pieces of the line the port feeds (the model's cross-section just behind the
  port, with the port at both ends) and fits L and C, like a line-line calibration; *Manual* takes given values.
  The mesh and the solution of the design are unchanged; the port simulations are cached with the results.
  Microstrip on 3.175 mm RO4003C: L = 0.41 nH, C = 0.064 pF, and the phase of S21 of a 40 mm line agrees with
  wave ports within 1.1° up to 4 GHz (without de-embedding up to 15.6° off).
- **De-embed distance for lumped ports** (Post Processing tab, with *Port simulation*): moves the reference plane
  along the line the port feeds, with the line's impedance and propagation constant from the port simulation, like
  the de-embedding of a wave port. Microstrip on 1.524 mm RO4003C: a 40 mm line with 10 mm removed at both ends
  matches a 20 mm line within 0.6° in the phase of S21 up to 6 GHz.
- **Section** also cuts sheets: the cut of a sheet with the plane is a line.
- **Variables as a table editor** (#727). A variable can be renamed (double-click its name or F2, in Design
  Properties, Project Variables and the Properties panel of a design), and every expression that uses it follows:
  geometry, boundaries, ports, setups, sweeps, reports, field expressions, stackup, optimization and parametric
  setups; only whole words, never names of objects or choices. A click on a column header sorts (again: the
  other way), the right-click menu offers Add, Rename, Copy, Paste, Duplicate and Delete, and Ctrl+C / Ctrl+V /
  Del work on the selected rows (pasting a taken name with another value gives it a free name, nothing is
  overwritten). A double click on the evaluated value edits the value. Value fields offer the names of the
  variables as you type.
- **Circuit tuning** (#728). Simulation › Tuning in a circuit design docks a panel with sliders for design
  variables and part values (any plain value with a unit); every move solves the circuit again (about 0.1 s for a
  56-part hairpin filter at 91 frequencies), and the reports draw the tuned curves over the solved ones and can
  plot against a tuned parameter, as with Derivative Tuning in 3D. Apply to Design writes the values and analyzes.
- **Panning the schematic** with a middle drag or Space + drag (#728); the wheel zooms about the pointer, F fits.

### Changed
- **Board layout tools in groups.** The circuit ribbon has an Editor group with Schematic and Board Layout (on the
  Schematic and Simulation pages; the one shown is highlighted), in place of the Schematic button in the board's
  tool row. The tool row of the board is grouped (Edit, Position, Board, Draw, Route) and wraps onto a second line
  when the window is narrow instead of hiding tools. Auto Place asks before it replaces the placement. Create 3D
  Layout is in the ribbon (Simulation > 3D Layout) (#566).
- **Circuit from 3D matches the 3D design more closely.** Parallel lines up to 10 substrate heights apart (before:
  2) are taken as coupled lines in Create Circuit: at 4 heights the even mode of a pair is still 2.7 % slower than
  a single line (2D field solution), which put the phase of a Wilkinson divider several degrees off. The sheet of a
  lumped part across a gap is a line of its size on each side of the part, so its inductance and capacitance are
  included (isolation of the divider at high frequency). A junction where both strips of a coupled line leave one
  side becomes an EM block, both strips keep the same piece of line in it, and a resistor across the ends of
  coupled arms is no longer left out. Wilkinson on 0.508 mm at 2.45 GHz against a fine 3D reference, RMS error of
  all S-parameters: 0.049 before, 0.013 now; at 10 GHz 0.078 before, 0.045 now (port parasitics de-embedded).
- **Why the adaptive meshing stopped.** The results now record whether the passes ended at Maximum Passes, at the
  tetrahedra limit (Maximum Refinement), on the memory guard (with the memory the next pass would have needed and
  the memory available) or on an abort. Solution Data shows the reason next to "Not converged", and the MCP
  convergence warning gives the step that helps for it: after the memory guard it no longer advises to raise
  Maximum Passes, but points to more memory, a cloud server or a smaller model, such as an array solved as its
  elements with the feed network as a circuit (#628).
- **The pulsing Hertzon symbol whenever Hertzon is busy.** Field plots, mesh plots and animation frames are now
  computed in the background, also while an analysis runs: the window keeps drawing and the Hertzon symbol pulses
  at the mouse pointer instead of the system's wait cursor (field data and far fields already were, but showed
  only the system cursor). The same goes for the overlap and sheet checks, opening and importing, the Gerber
  export analysis, Remote and Cloud checks in Tools > Options, the benchmark submission, registering AI
  assistants and Calibrate to 3D. Clicks and keys are not taken meanwhile, as before.

### Fixed
- **Busy symbol in the design tools.** Opening the Design Wizard, the Phased Array Calculator, the hairpin filter,
  diplexer and patch designers, choosing a structure in the wizard, and slow previews (a Butler matrix, a large
  panel) left the window frozen for a moment without a sign. The pulsing Hertzon symbol now shows meanwhile, as
  for the field plots; a quick preview stays quiet. Loading the scan results of a unit cell and the panel Gerber
  export show it as well. The Phased Array Calculator also opens no larger than the screen (its results and the
  Close button were cut off on 1920 × 1080 at 150 %).
- **Design Wizard on small screens.** Step 2 of the wizard could be taller than the screen (a phased array
  element on 1920 × 1080 at 125 or 150 % scaling, or a 1366 × 768 laptop): the specification, the description and
  the buttons were cut off. The dialog now opens no larger than the available screen area, the specification
  column and the description scroll, and the buttons always stay visible. The phased array element hides the
  stripline layer entries while the feed is Probes, "Will be created" counts the optimized variables and names
  every port (2 lumped ports, 1 Floquet port), multi-fidelity shows off for structures without a circuit, and the
  read-only variable table no longer marks a selected cell.
- **Remote service without a console window on Windows.** Start Service (Tools > Options > Remote) opened a
  terminal window since the installer sets up its own Python with uv, and closing it ended the service while the
  page still showed Stop Service. The service now starts without any window, also at login (the start entry is
  now a small script in the Startup folder; an entry of an older version is replaced when the service starts
  next), and the Remote page notices within a few seconds when the service stops. A Hertzon window that the AI
  link starts no longer opens a terminal next to it either (#734).
- **Submitting a bench result failed on some Windows computers** with "CERTIFICATE_VERIFY_FAILED: unable to get
  local issuer certificate". Python checked the site against its own copy of the root certificates, and Windows adds
  most of them only when a program asks the system, so a fresh or just updated Windows (or a network that inspects
  HTTPS with its own root) lacked the one the site needs. Hertzon now checks HTTPS with the certificate store of the
  operating system (truststore), as a browser does: bench submission, update check and cloud APIs.
- **Editing a body after another one was selected** (#729). A right click in the model view opened the menu of
  the old selection, so Properties and the other entries acted on that body; it now selects the body under the
  cursor first, as the model tree does. A double click on a body opens its properties (before, the second click
  stepped to the body behind it). A command picked in the model tree makes its object the selection, so the
  view, the tree and the Properties panel stay on it while it is edited.

### Removed
- **The MCP tool `run_python` is gone, with its "Allow Python scripts" checkbox.** No Hertzon tool runs code an
  assistant writes any more, also not in the AI Chat; many edits at once go through `apply_history` and
  `duplicate`, which Hertzon checks before applying them.
  The documentation (MCP.md, section "Security: no tool runs code", the tutorial, the plugin README) and the
  website now explain why this matters (prompt injection through project files, issues or web pages from others)
  and what to watch for with AI integrations that run scripts.

## 0.4.17 (2026-12-07)

### Added
- **Create Object From Edge** (Modeler > Edge, or right click on edges): each selected edge becomes a new line
  object, a copy of the edge; the source object is unchanged. The line keeps the history of its source and follows
  it when its dimensions change, like Create Object From Face (#689).

### Changed
- **MCP: one way to every Design Wizard structure.** `create_structure` now also builds the rectangular patch
  (`key="patch"`), the hairpin filter (`"hairpin"`) and the hairpin diplexer (`"diplexer"`) with their
  optimizations (PatchOpt, HairpinSM/DTR/CG, DiplexerSM/CG); `list_structures` gives for every structure the
  fields, what it builds, how it is optimized and the default substrate, and the `create_structure` description
  lists all keys. `create_patch_antenna`, `create_hairpin_filter` and `create_hairpin_diplexer` are no longer
  listed but still work. The plugin skills and the documentation use the wizard way.
- **Properties panel**: selecting an object shows only its creation command and its attributes. Later commands
  such as Unite or Move are no longer listed as tabs; select them under the object in the model tree to edit them.

## 0.4.16 (2026-12-06)

### Added
- **Antigravity in Tools > AI Assistants (MCP)**: *Register* writes the Hertzon server into Antigravity's
  `~/.gemini/config/mcp_config.json` (and the older `~/.gemini/antigravity/mcp_config.json` when that folder
  exists), like for Claude Code, the Claude desktop app, Codex and VS Code; it is also registered automatically
  with the live link, and `python -m hertzon.mcp --install antigravity` works without the GUI (#683).
- **Snap mode "On Edge"** (×, Modeler > Snap Mode): with no corner or centre near the cursor, a drawn point snaps
  onto the nearest visible edge, exactly on its line or arc. On for new installations and for settings saved
  before it existed (#702).
- **A project opens with the design that was open last**: the open design is saved with the project and, for a
  project closed without saving, remembered for its file; a design that no longer exists falls back to the first
  one. The model of the other designs is not built at opening (#703).

### Fixed
- **An imported body subtracted from several objects cuts all of them**: every use of an imported body now works
  on its own copy of the body read from the file; before, the first Subtract consumed it and the second object
  failed with "Subtract produced an empty object" (#685).
- **Up / Down in the Properties panel no longer scrolls sideways** when a value is wider than the panel: the Name
  column stays in view; a row below the panel still comes into view (#686).
- **Hidden objects leave the selection**: Hide Selection no longer leaves the highlight of a transparent body or a
  selected face in the 3D view, and Delete or the Properties panel no longer act on what is hidden (#687).
- **Picked coordinates without float noise**: a corner snapped to the origin gives `Position = 0,0,0` instead of
  `2.77556e-14,-2.77556e-14,0`. Values below 0.1 µm (the resolution of the geometry) are set to 0 in drawn
  points, the coordinate boxes, Measure, Object CS / Face CS and points in the coordinates of a moved object;
  typed values are not changed (#688).
- **Touching solids are drawn without stripes**: where two solids share a face, the smaller one (the inner body,
  the patch on its substrate) is drawn there, as the solver gives it that face; and the near plane follows the
  model, so faces a few hundredths of a millimetre apart no longer flicker when zoomed in (#693).
- **The camera stays after opening another design**: the first edit in a design opened from the project tree no
  longer fits the view again (#696).
- **Drawing no longer snaps to corners hidden behind a body**: only points that can be seen snap; transparent
  bodies such as the air box hide nothing (#699).
- **Faces of see-through bodies can be picked in face mode**: the end face of an air or vacuum body drawn with
  Transparency 0.95 or more (the annulus of a coax) can be selected for a port; in object mode clicks still go
  through such a body (#700).
- **Cut planes are blank inside conductors**: a cut plane or a drawn sheet through a PEC body (or a metal above
  the surface impedance limit) no longer shows values inside it, where the solver has no field; the solve saves its
  list of conductor tetrahedra with the mesh, older results use the conductor objects (#695).
- **A parametric setup added while a report is open appears in its Families list**, and so does a second one; a
  removed one goes back to Nominal. Before, the report had to be closed and opened again (#701).
- **Importing a STEP or IGES file translates it once**: the body count at import now reads the file through the
  CAD cache, so the build that follows reads the cached BREP instead of translating the file a second time (#697).
- **Faster Validation Check on models with many solids**: pairs of the same material are not intersected (an
  overlap of one material changes nothing for the solve), solids whose display boxes meet no solid of another
  material are not built, and the overlap of every unchanged pair is reused, so a second check without changes
  builds nothing (#698).
- **Remesh (stable) no longer solves a mesh with tetrahedra without volume**: when gmsh leaves slivers between
  nearly touching or tangent faces, the pass is meshed again with the same element sizes and another random seed,
  then with gmsh's optimizer; before, the solve failed or gave NaN S-parameters. Passes without slivers are
  unchanged (#694).

## 0.4.15 (2026-12-04)

### Changed
- **Hertzon is now the "Electromagnetic AI Design Suite"**: new subtitle on the splash screen, the website, the
  README, the About dialog, the package description and the Linux menu entry, in line with the design by
  engineer and AI agent that Hertzon is built for. The website and the README now open with the idea behind
  it: fast design of demanding structures, with optimization, multi-fidelity and AI in every step.
- **Call for skill contributions**: experts can contribute design know-how from their field to the skills of
  the Claude plugin, as a Markdown file of their own; contributors are credited and invited as co-authors when
  the skills are published ([Contributing to the skills](docs/CONTRIBUTING_SKILLS.md)).

### Added
- **Offline packages for computers without internet (#569).** Each release also has
  `Hertzon-<version>-windows-offline.zip`, `Hertzon-<version>-linux-offline.tar.gz` and
  `Hertzon-<version>-macos-arm64-offline.tar.gz` (about 1 GB each): the normal installer plus Python 3.13, every
  package of `uv.lock` and the optional SPARTA, so the installation downloads nothing. Copy it to the computer,
  unpack it and run `Hertzon-Setup-<version>.exe` or `./install.sh` as usual. It installs to the same place as the
  normal installer, updates an existing installation and is removed by the normal uninstaller; SPARTA can also be
  added later offline (Tools > Options > Install SPARTA). The release builds them in jobs of their own next to
  the normal installers and adds them a few minutes later, so the normal installers are not delayed.
- **Phased array element** in the Design Wizard: the element of a large, electronically steered flat panel (a
  satellite user terminal in the Ku band, a radar panel) as a periodic unit cell with stacked circular patches,
  two orthogonal probes and a Floquet port; triangular or square lattice with the largest spacing free of grating
  lobes up to the scan angle, RHCP, LHCP or dual linear, goals on the active reflection over the band and a
  parametric scan check over `scan_theta` and `scan_phi`. The goals hold at broadside and at a scan angle in both
  planes. Fed by probes or aperture coupled: a crossed slot under the driven patch, two striplines on two layers
  inside a via fence (Gerber export as a five layer board).
- **Optimization over several variations.** *Variations per evaluation* on the Optimizer tab (Conjugate Gradient,
  Latin Hypercube + Nelder-Mead) solves every design for each listed set of fixed variables, for example
  `scan_theta=0deg; scan_theta=45deg, scan_phi=90deg`, and sums the cost of the goals over them: a design that has
  to work at several scan angles, temperatures or states of a switch.
- **Tools > Phased Array Calculator**: the panel from the element (positions, Taylor taper, phase shifter bits,
  pattern cuts, gain over the scan angle, beamwidths, side and grating lobes, EIRP, G/T), with the scan data of a
  solved unit cell, an element table for the beamformer (CSV), the panel copper as Gerber X2 and Excellon, and a
  finite array check (7 or 19 elements as one 3D design).

- **Patch arrays N×M in the Design Wizard.** Rows and columns from 1 to 16 (powers of two), element spacing,
  uniform or tapered feed (Taylor, Chebyshev). The wizard makes the element with its optimization, all elements
  with one port each, the corporate feeds of a row and of the columns and the circuit that puts them in front of
  the elements' block (Edit Sources > From Circuit), and, for a uniform feed, the whole array as one circuit: an
  H-tree of tees in the gaps between the side-fed patches with the element as a 3D design block at every leaf.
  Create 3D Layout makes one 3D model of patches and feed from it.
- **Mirrored 3D design blocks.** A block in a circuit with the property `Mirror = True` is laid out as the mirror
  image of its 3D design, so one design serves elements fed from the left and from the right.

### Fixed
- Derivative Tuning and the Derivative Trust Region optimizer say that periodic unit cells are not supported yet
  instead of failing with "the morphed mesh changes the unknowns of the solve".

## 0.4.14 (2026-12-03)

### Changed
- **This update sets up Hertzon's Python environment once again (about 1 GB download, a few minutes).** The
  installers now bring their own Python 3.13 (set up with [uv](https://github.com/astral-sh/uv)) and install
  exactly the package versions Hertzon was tested with (`uv.lock`). A Python installed on the computer is no
  longer used (no winget on Windows, no python.org or Homebrew Python on macOS, no system Python on Linux), and a
  new release of some package can no longer break an installation. This one time the environment is made anew;
  SPARTA is installed again if it was there. Later updates only download the packages whose version changed and
  take seconds instead of minutes.

### Added
- **Complex reference impedances for ports.** The full port impedance of a lumped port and the Renormalize
  impedance of a wave port may be complex (`12-150j ohm`), for an antenna or a circuit that feeds a chip. The
  S-parameters are power waves, a = (V + Zr I) / (2 sqrt(Re Zr)), b = (V − Zr* I) / (2 sqrt(Re Zr)): S11 = 0 when
  the load is the conjugate impedance, and 1 − |S11|², accepted power and realized gain count the power the
  source with Zr delivers. Real reference impedances give the same numbers as before to the last bit. Z and Y
  parameters, mixed-mode references, terminal solutions, Derivative Tuning, EM blocks in circuits, the MCP
  impedance diagnostics and From Circuit follow the complex references. A design variable may hold a complex
  impedance (`zchip = 12-150j ohm`) for these fields. The solver itself is unchanged (the sheet
  of a lumped port is the real part), so meshes and run times stay the same.
- **Touchstone export with complex references** writes the data as shown, with the references in a comment that
  Hertzon reads back, and warns that other programs read the data as referred to the file's real R.
- **Edit Sources from a feed network** (Edit Sources > From Circuit, MCP `set_sources` with `from_circuit`). Put
  the 3D design of an array (one port per element) as an EM block behind its feed network in a circuit design:
  Hertzon solves the circuit at one frequency and writes the waves it sends into the elements as the powers and
  phases of Edit Sources, with the coupling between the elements, their active reflection and the mismatch of
  the network included. Field plots, far fields and gain of the array then follow the feed without a new 3D
  solve, so a large array can be solved as elements plus circuit instead of one model with the feed lines. The
  result lists per element the power, phase and active reflection, and the power lost in the network.
- **Edit Sources for AI assistants (`set_sources`).** The MCP tool reads and sets the power and phase of every
  port (or terminal and port mode) by name or port number, switches the other ports off or goes back to the first
  port alone. Field plots, Fields Calculator values, far fields, gain and reports then show the superposition of
  the port solutions without a new solve, so an assistant can steer or taper an array with one port per element.
  With a Hertzon window it applies them like the Edit Sources dialog (one undo step, shown plots follow).
- **Example and tutorial: a 4×4 patch array as elements plus feed network** (`examples/PatchArray4x4_10G.hzn`,
  tutorial section 17). Sixteen probe-fed patches at 10 GHz with one port each, uniform and Taylor corporate feeds
  of the Design Wizard as circuits in front of them, and the far field of either feed from the one 16-port solve
  via From Circuit. The tutorial also shows the memory the elements alone need. The Claude plugin's antenna skill
  splits large arrays the same way.

### Fixed
- **Create 3D Layout with part names that are no variable names** (#670). A hyphen in a part name
  (`MS3_q100-50`) gave the layout variable `MS3_q100-50_L`, read as a subtraction, and the layout failed with
  "Invalid expression". Such characters now become underscores in the variable names (`MS3_q100_50_L`), on the
  automatic layout, the placed board and the EM blocks; Update Schematic copies them back to the right part.
- The goals in the Design Wizard ("Will be created") were one line per goal, and the upper bound of each band
  was lost (the "<=" was read as markup). A 1:64 corporate feed listed 253 goals, stretched the dialog beyond
  the screen and left the preview and the variable table out of view. Goals that differ only in a port number
  are now one line with n running over the ports ("-0.5 ≤ dB(S(n,1)/S(2,1)) ≤ 0.5, n = 3…65"), a >= and <=
  pair is one band, and the list scrolls. The created optimization keeps every goal as before.
- The 3D layout of a circuit evaluated all design variables again for every part it placed. It now evaluates
  only the variables that were added: the same layouts in a fraction of the time (1:64 corporate feed 3.9 to
  0.4 s, so the wizard follows a change of the outputs without delay).
- **Board Layout: a part on a larger part can be selected** (#667). Overlapping parts are stacked by size, so a
  port placed on an antenna block lies on top and is selected by a click. Clicking again at the same place
  selects the part below (and then the next one), so a covered part can be picked and dragged.
- **Parametric runs below long project paths on Windows** (#663). A variation could fail at the end with
  "No such file or directory" when its results path reached the 260 characters Windows allows without long
  paths. Variation folders are now short (`v-<hash>`, the values are in the table; folders of earlier runs are
  still reused), the results folder handles longer paths on Windows itself, and a path that is still too long is
  named as such in the error, with what to do.
- The window no longer hangs while the model is rebuilt after an edit: the geometry is built in a worker thread,
  the window keeps repainting, clicks and keys are not accepted meanwhile, and a rebuild longer than 0.3 s shows a
  pulsing Hertzon symbol next to the mouse pointer (#664).
- Field plots of an example opened as a copy, or of a project that was not analyzed yet, no longer show an error
  ("... not 'NoneType'", "enable 'Save fields'"); the message window says that the setup has to be analyzed first
  (#652).
- The view keeps its camera when a variable value makes every body fail to build for a moment; it is fitted only
  for the first body and for a model without objects (#653).
- Closing the window while the analysis queue polls the solver service or the update check runs no longer prints
  "Signal source has been deleted" (#654).
- The window no longer freezes at the start of a repeated analysis: the old results are moved aside and deleted in
  the background, and the adaptive mesh state is moved instead of read and written again (#656).
- During an analysis the field plots on screen and the reports are refreshed deferred and grouped instead of after
  every adaptive pass in the window's thread; the window spends at most about a fifth of its time on it, and the
  end of the analysis draws the final solution at once (#657).
- A busy solver log ("Show EMerge solver log") no longer makes the window stop responding: debug lines are added in
  batches every 100 ms; the list keeps its newest 3000 lines as before (#658).
- Changing a variable rebuilds only the objects that use it (directly, through other variables, their tool objects
  or the coordinate systems) instead of the whole model; the air region only when its definition or the box of the
  model changes (#655). A sweep along a path, Connect and Imprint are now also rebuilt when the objects they use
  change.
- **Edit Sources, field plots and far fields with renormalized ports.** The port fields of the solver refer to
  the solver's port impedances, the S-parameters to the renormalized ones. Powers and phases of Edit Sources (and
  From Circuit) now refer to the renormalized impedances and are converted to the solver's waves, with the other
  ports terminated in their reference impedances. Before, a renormalized multi-port design superposed the fields
  with the waves of the wrong reference, so its accepted power, efficiency and realized gain were slightly off.
  Designs without renormalization are unchanged.
- **Edit Sources with an excitation list out of port-number order.** The accepted power (and with it efficiency
  and realized gain) paired the powers of the list with the S-parameter rows of other ports when the excitations
  were not listed in port number order; they are now matched by port number.

## 0.4.13 (2026-12-02)

### Added
- **Butler matrix 4x4 in the Design Wizard** (Feed networks). Four branchline hybrids, two three-branch
  crossovers and phase-shifter detours whose height is solved at f0: each input gives four equal outputs with a
  phase step of −45°, +135°, −135° or +45°. The circuit meets the goals over 8 % within seconds of optimizing; circuit,
  3D layout and multi-fidelity optimization share the variables of the hybrids, the crossovers and the detours.
- **Series feed 1:N in the Design Wizard** (Feed networks). One line with taps a guided wavelength apart for
  2 to 8 outputs, uniform or with a Taylor or Dolph-Chebyshev taper: each tap is a T-junction with quarter-wave
  transformers, the shares include the line loss, and the circuit is pre-tuned at f0 so the outputs start within a
  fraction of a dB and a few degrees. The goals hold the match and amplitudes over the band and the phases at f0.
- **Wilkinson corporate feed.** The corporate feed of the Design Wizard can split with Wilkinson dividers instead
  of T-junctions: matched outputs, isolated from each other by a resistor of 2 Z0 per divider. The goals add the
  output match and the isolation of neighbouring outputs.
- **Amplitude taper for the corporate feed.** Taylor or Dolph-Chebyshev for a chosen side lobe level: the tees
  split unequally with quarter-wave transformers at the start of their arms, mirror-image tees share their
  variables, and each tee moves off the middle so that all paths stay electrically equal (1:16 Taylor 30 dB: the
  outputs within 0.1 dB of the taper and 5 degrees of each other in the circuit before optimizing). The goals
  follow the taper. A uniform feed is built exactly as before.
- **Connect on faces of solids.** Select one face on each of two objects (or two faces of one object) with face
  selection (F) and choose Connect (Modeler > Surface, or right click): a new solid is lofted between the faces,
  for example a taper between two blocks, and both objects stay as they are. Before, Connect needed two separate
  sheets drawn exactly on the faces. The new solid takes the material of the first object and follows design
  variables like its sources.
- **Create Object From Face** (Modeler > Surface, or right click on faces): each selected face becomes a new sheet,
  the object keeps the face. Detach Faces still takes the faces out of the object.
- **Corporate feed 1:N in the Design Wizard** (Feed networks). An equal-phase tree of T-junctions for 2, 4, 8,
  16, 32 or 64 elements (from 32 on, the circuit alone: the 3D tree is too large for a full-wave solve) at a chosen element spacing: each tee has a quarter-wave transformer of Z0/sqrt(2) in its stem, the
  arms turn up at mitered bends, the outputs lie in a row pointing up and the input sits below the middle. The
  circuit, its 3D layout and the multi-fidelity optimization share one transformer width and length per level of
  tees; goals are the match at the input and the amplitude and phase balance of the outputs.
- **Coupled-line coupler variants in the Design Wizard.** 3 or 5 symmetric quarter-wave sections with a maximally
  flat coupling for a wider band (at 20 dB: S31 within 0.2 dB from 1.5 to 3.4 GHz in the circuit, against 1.5 dB
  with one section); the ports up and down, along a straight through line with the coupled and isolated port
  down, or to the left and right at 45 degrees; mitered (new default) or square corners. The 3D design is drawn
  from polygons with the circuit's variables; where the gap changes between sections a 45 degree jog joins the
  strips. The Mitered Bend (MMBEND) takes the second width W2 too.

### Changed
- **Contributing: issue first.** Larger changes start with an issue so the approach can be agreed before a
  pull request; small fixes such as typos can go straight to a pull request. New pull request and issue
  templates, and the contributing guide explains the rule.
- The README and the website link to the Hertzon Bench results.

### Fixed
- The multi-fidelity optimization (space mapping) optimized its circuit from the lower bounds of all variables
  instead of from the design. With many variables the circuit stage took very long and could end worse than the
  design (series feed 1:4 from the wizard, 21 variables: cost 0.77 after 10 minutes, the design itself meets every
  goal). It now starts from the design, keeps a design that meets the goals in the circuit already, and stops at
  the first circuit that meets them (Butler matrix 4x4 at 8 %: cost 0 after 67 circuit evaluations, 23 s).
- Connect between two plane sheets whose normals point opposite ways along the loft (for example sheets on
  facing faces of two solids) gave a twisted solid with too little volume (a 2 x 2 to 1 x 1 mm taper over 3 mm:
  3 instead of 7 mm³). The second boundary now runs the same way as the first. Sheets facing the same way, as in
  the examples, give the same solid as before.
- Connect from a polygon (for example a square) to a circle pinched into a broken solid (a 2 x 2 mm square to a
  circle of 0.5 mm radius over 3 mm: -2 instead of 6.6 mm³). The circle is now split into arcs at the polygon's
  corners and the loft starts at matching points.
- The DOI badge in the README shows the concept DOI on Zenodo (all versions) instead of the per-repository badge,
  which Zenodo no longer serves. `CITATION.cff` carries that DOI and no stale version number.
- **Coupled-line coupler: the feeds join the coupled lines without a step.** The coupled strip is narrower than
  the 50 ohm feed (W 1.021 against Wf 1.081 mm at 15 dB on 0.508 mm), so the corner of strip width left the feed
  standing 0.03 mm over each side. The microstrip corner (MCORN) takes a second width W2 for its pin 2 (empty:
  W): with two widths it is a W2 by W rectangle, flush with both lines, and the circuit model gives each arm the
  inductance of its own width. The wizard's coupler uses it; the gap between the coupled lines stays S. Corners
  without W2 and all other examples lay out and solve exactly as before.
- Deleting a design no longer jumps to the first design and opens it. Deleting another design keeps the open
  design, its view and its reports; deleting the open design shows its neighbour in the Project Manager and keeps
  the camera. A right click on a design no longer opens it; the actions of its menu open it when needed.
- **Imported CAD models whose initial mesh failed now mesh.** Two defects of exported CAD stopped the analysis
  at the initial mesh: two metal bodies meeting at a fraction of a degree (an air wedge of 0 to some 10 um,
  "Invalid boundary mesh (overlapping facets)"), and a body whose faces and edges disagree by micrometres (a
  hole wall standing out of a flex board), whose volume got no elements. After such a failure the solver builds
  the model once more: the air wedge between the two conductors is filled with the metal of one of them, and the
  body without elements is rebuilt with its faces approximated anew. The log names the bodies and the gap. A
  model that meshes at once is not touched, so its geometry and mesh stay exactly as before.
- **Mesher and solver failures name the objects.** A gmsh surface or volume number, a surface without a solid
  behind it ("KeyError (n, n, n)") and a lost region are traced to the bodies and the place in mm. The
  Validation Check and the solver flag imports that came out as a surface or a curve, solids without volume and
  sheets outside every solid. A solver that crashes in native code reports its Python stack, its last lines and
  where its log is (solver.log, solver_crash.log in the results folder) (#617).
- The field plot and animation dialogs list the frequencies of a solution in ascending order (a fast or
  parallel sweep stores them in solve order); the animation dialog opens for a design without variables (#618).
- The outermost body can be picked again after a larger body was added: the camera clipping range follows the
  model, so the picker no longer misses what lies beyond the old far plane (#619).
- Deleting a Unite, Subtract or Intersect command deletes the `<tool>_tool` copies that "Clone tool objects"
  made for it; they stayed as a second copy overlapping the tool (#621).
- Panning moves the model with the mouse also after a wheel zoom (the pan starts with the focal plane through the
  surface under the cursor), and the orthographic view no longer comes up empty after a wheel zoom (#620).
- **The overlap check finds every overlapping pair.** A solid lying completely inside another one was taken out of
  the check after its first pair, so later pairs with it were missed (72 of 273 pairs in a model of 24 solids).
  The Validation Check may now report overlaps it missed before (#615).
- **Cut thin cylinders and tubes are round in the 3D view.** A thin cylinder with a hole or a notch (any body
  with booleans) was drawn with 8 or 9 segments per turn (an octagon), a waist or a zigzag outline. Only the
  display mesh changes; the solver geometry and mesh stay exactly as before (#622).
- The solver loads the MKL (PARDISO) of Hertzon's own Python environment. EMerge also searched PATH and other
  Python installations and loaded every MKL it found there, whose second copy of the Intel OpenMP runtime aborts
  the solver with "OMP: Error #15" (exit code 3). If that error still occurs, the message lists the OpenMP and MKL
  runtime libraries found on the computer and marks the ones outside Hertzon (#616).

## 0.4.12 (2026-11-29)

### Added
- **Unequal Wilkinson divider in the Design Wizard.** The Wilkinson divider takes a power ratio P3/P2 (1 for the
  equal split as before): arms of their own impedance, the isolation resistor Z0 (K + 1/K) and quarter-wave
  transformers to the port impedance, with its 3D layout and the multi-fidelity optimization as for the others.
  The resistor sits on the pads of a chip package (Auto picks 0603, 0402 or 0201 by frequency; any size from 0201
  to 1206 or a plain sheet can be chosen). Its bends are mitered.
- `edit_circuit` (MCP): a lumped R, L or C takes a `Footprint`, so a hand-drawn circuit gets its pads in the 3D
  layout as well.
- Assistant skill *circuit-first*: asks once for the package of lumped parts on the board (frequency default
  otherwise), draws bends mitered and junctions as built, and closes loops in line.

### Added
- **apply_history (MCP): many model edits in one call.** An assistant sends a list of steps (add_object,
  add_operation, duplicate, assign, set_design ...) with the same arguments as the single tools. Hertzon checks
  every step and builds the new objects before it writes anything: when a step fails or an object does not build,
  nothing is changed and the error names the step. One write, one undo step in the window.
- **duplicate (MCP)** makes copies as Duplicate in the modeler: along a line, around an axis or mirrored, with
  the source's history and tool objects.

### Changed
- **run_python (MCP) is off by default.** It runs any Python code with the user's rights. It is offered to the
  assistant only after *Allow Python scripts* is turned on under Tools > AI Assistants (or with
  `HERTZON_MCP_PYTHON=1`), and it is marked as a tool with side effects. apply_history and duplicate cover the
  layouts it was used for.

### Fixed
- **3D layout of a schematic with a loop.** A resistor (or other lumped part) that closes a loop, such as the
  resistor of a Wilkinson divider, now bridges the two ends as the layout places them. Before, it took a fixed
  gap, so with arms of different widths it lay on a line and a thin extra trace closed the loop. If the two ends
  are not in line, the warning says by how much and how to fix it in the schematic. A part with a footprint sits
  centred between the two ends, joined to them by short leads; a plain sheet is as wide as the narrower end.
  `edit_circuit` accepts the Gap of lumped parts.
- The benchmark site accepts results whose tests solved their fixed number of passes without meeting the
  convergence criterion; it rejected them ("did not converge but counts") although Hertzon counts them.

## 0.4.11 (2026-11-28)

### Changed
- The benchmark window and the site show the suite only as *Hertzon Bench*, without a version number. The site
  keeps only results of the current models; those of the first suite version are removed.

## 0.4.10 (2026-11-28)

### Fixed
- **Hertzon Bench 2: the same work on every computer.** Every test now solves a fixed number of adaptive passes
  (that of its reference run). On Windows the initial mesh differs slightly from Linux, so with a convergence
  criterion tests stopped a pass earlier or later than the reference: the hairpin filter after 3 instead of 5
  passes (a third of the mesh, so an unfairly high score and an S-parameter check that failed), the patch and the
  waveguide post one pass earlier. The medium drone solves 3 passes (about 6.5 GB instead of 8.5 GB), so it runs
  on a computer with 16 GB next to Windows and Hertzon. Because the models changed, the suite is now
  *Hertzon Bench 2*; results of Hertzon Bench 1 stay on the site, separately.
- "No score: No score: ..." under the scores of a run without a score.
- Hertzon Bench 2: the RCS of the spheres may be up to 1 dB from the exact Mie solution (was 0.5 dB). At the
  fixed number of passes their RCS still moves by about ±0.5 dB from pass to pass, and Windows refines a slightly
  different mesh than Linux: on Windows both spheres ended at −0.5 dB, right at the old limit.
- Hertzon Bench 2: the waveguide post refines with hzAURA like the other tests instead of remeshing every pass.
  A remesh runs gmsh again each pass, and its small differences between Windows and Linux added up: with the same
  11 passes Windows ended with 22 % fewer tetrahedra. New reference: 16.5k tetrahedra, 61 s on the reference
  computer.

## 0.4.9 (2026-11-28)

### Added
- **Hertzon Bench in two parts, RF and RCS, with workstation tests and a scaling benchmark.** The suite of
  Tools > Solver Benchmark now has an **RF** part (microstrip, hairpin filter, patch antenna, patch on 0.1 mm,
  waveguide post) and an **RCS** part (PEC sphere, a new dielectric sphere, both checked against the exact Mie
  solution, and a medium drone model at 0.5 GHz, about 8.5 GB), each with its own score; the overall score is the
  geometric mean of the parts. The parts can be run on their own, and a failed test takes the score of its part
  only. Every scored test runs on a computer with 16 GB. Optional workstation tests for high-memory machines (RF:
  Rotman lens array with its patch array, 11 ports, second order, about 26 GB; RCS: drone at 1 GHz, about 37 GB)
  run only with enough memory and have their own score. A separate scaling benchmark solves the hairpin filter and
  the PEC sphere with 1, 2, 4, ... cores and gives single-core scores, speedup and parallel efficiency; the site
  ranks multi-core and single-core results separately.
- **New Hertzon Bench tab.** One Run button, the options as switches, the scores at a glance and a shorter test
  table; after a finished run Hertzon asks whether to submit the result and compare it on the site.

### Changed
- **Matrix solver "Auto" takes the fastest direct solver for every matrix size.** PARDISO on Windows and Linux;
  on a Mac SPARTA on the CPU when it is installed, otherwise Apple Accelerate. Before, small matrices (below
  10,000 unknowns) always went to SuperLU. Measured on Apple silicon, SPARTA solves two to three times faster than Accelerate,
  so the Mac installer recommends it ("Install SPARTA? [Y/n]"). Windows and Linux run as fast as before.
- **Fast sweep and tuning on a Mac many times faster.** Without PARDISO (Apple Silicon) the centre factorization of
  a Fast sweep and of tuning now uses SPARTA on the CPU where it is installed, else Apple Accelerate, instead of
  SuperLU, and solves all right-hand sides in one call. Measured on GitHub's Mac runners with the same S-parameters:
  the half-wave dipole with its Fast sweep 1475–2018 s → 14–26 s (SPARTA) or 32–48 s (Accelerate); the patch on
  0.25 mm with a 100-point Fast sweep did not finish in 40 min and now takes 2.5–3 min (SPARTA) or 3.5–5.5 min
  (Accelerate); the fast sweep and tuning tests 54–97 min → under 2.5 min.

### Faster
- **Fast sweep with many ports two to three times faster.** The product of the system matrix with the reduced
  basis now runs on all cores and only for the new basis vectors of a frequency, only ports that do not yet meet
  the tolerance are enriched, and the basis is orthonormalized block by block. Rotman lens array (11 ports, 17
  frequencies): sweep 1606 s to 561 s; patch antenna (one port, 101 frequencies): 515 s to 270 s, with the same
  S-parameters and memory.

### Fixed
- **Fast and Discrete sweeps no longer hold every frequency in memory.** EMerge kept the solutions, right hand
  sides and material tensors of all frequencies of a sweep until its end; it now evaluates each frequency
  right after its solve, and the fields are kept only when the sweep saves fields or far fields. The memory
  guard plans for that, and for the direct solves a Fast sweep falls back to. The edge-coupled filter with a
  201-point Fast sweep now refines four passes instead of stopping after the first on a 14 GB machine; the
  Rotman lens array needs 10.9 instead of 12.0 GB and a patch antenna with a 101-point Fast sweep 5.9 instead
  of 7.2 GB, with the same S-parameters and run times.
- **Add/Edit Sweep with Single value shows one Value field** (#577). The parametric sweep dialog kept showing
  Start, Stop and "Points per octave" (greyed out) for a single value; it now shows only Value. The swept value
  was already right.
- **Memory guard for sweeps with many ports and in Linux containers.** A Fast or Discrete sweep keeps the
  solution of every port at every frequency, and the guard of the adaptive passes now plans for that instead
  of a flat 25 % (a lens beamformer with 11 ports ran out of memory in its sweep). The basis of a Fast sweep
  stays within the free memory: it no longer copies itself while it grows, starts again from the current
  solution when it is full, and a direct solve inside the sweep frees its factorization afterwards. On Linux
  the memory limit of the solver's own cgroup is read (before only the top level), so containers and cloud
  sessions with a limit are planned with the memory they really have. The forecast of the next pass learns how
  fast the memory grows from the last two passes (it assumed a steeper growth than measured) and plans 15 %
  instead of 25 % for an interpolating sweep, so models that still fit are no longer stopped a pass early.
- **Remote and cloud solves of designs with imported CAD files** (#584). The job sent to the remote computer
  now carries every file the project reads from elsewhere: imported STEP/IGES/STL files, Touchstone files of
  lumped components and the model files of circuit parts (Touchstone, Verilog-A, SPICE). A file the solved
  design needs but that is missing is reported before the upload. Absolute Windows paths stay absolute when a
  project is opened on Linux or macOS, and Touchstone files of lumped components given relative to the project
  are found from copies saved elsewhere, as imported files already were.

## 0.4.8 (2026-11-26)

### Changed
- **Families against a swept variable or another trace, right in the report.** A Rectangular Plot or Data Table
  with Families has an **X axis** choice: Frequency (as before), any swept variable of the parametric setup, or
  any trace of the report, at a frequency chosen under **At**. The other swept variables make a family of curves.
  Example: Families `Sweep_ratio` (ratio and epsr swept), traces `re(Zo(1))` and `-ln(mag(S(2,1)))/0.1`,
  X axis `ratio` gives Zo and the attenuation over ratio, one curve per epsr; X axis `re(Zo(1))` gives the
  attenuation over the impedance. Copy Data and Export write the curves as drawn.
- **No Calculations tab in the parametric setup any more.** Quantities over the variations are plotted in
  Results > Create Report with Families (above), and expressions belong in the report or in Output Variables.
  The Optimization Results window of a parametric setup shows the variations and their state, and Show Selected
  Variation as before. Calculations stored in older projects or set through MCP are kept and still computed for
  the results table of MCP; the 0.4.7 plot of a calculation over another calculation is gone.

## 0.4.7 (2026-11-26)

### Added
- **Hertzon Bench: one score for your computer, and a public site to compare it** (Diupth, #564). Tools > Solver
  Benchmark has a new first tab that solves a fixed suite of six models (microstrip, hairpin filter, patch antenna,
  patch on 0.1 mm, waveguide post, sphere RCS) with all cores, checks every result against a reference (the
  S-parameters, the exact Mie solution for the sphere) and gives a score per test and an overall score (geometric
  mean; 1000 = the reference computer). **Submit Results** shows exactly what would be sent, asks for consent and
  sends it with one click to the comparison site, which ranks results by system, operating system, architecture,
  solver and Hertzon version and shows per version how the same hardware changed. Sent are the times, checks and
  scores and a description of the computer on Windows, macOS and Linux (device model, CPU, cores, clock, memory
  size, type and speed, GPU, operating system, library versions, power source, a measured memory bandwidth); no
  user or computer name, paths or projects. The site's code is in `bench-site/` (Cloudflare Pages with a D1
  database). `python -m hertzon.solver.suite OUTDIR` runs the suite without the window.
  A test stopped by the memory guard, ended for lack of memory, solved by another solver than chosen (e.g. no
  usable GPU) or not converged does not count: it is marked with the reason and the run is marked incomplete.
  An optional large test (Drone RCS) runs only with enough memory and has its own score. The core scaling of the
  hairpin filter (1, 2, 4, ... cores) gives a separate single-core score. SuperLU is not offered in the suite.

### Changed
- **Parametric results: plot a calculation over another calculation.** The "over" list of the Optimization
  Results of a parametric setup also offers the calculations, e.g. the attenuation of a coaxial line over its
  simulated port impedance `re(Zo(1))`. The swept variable runs along the curve, other swept variables give the
  families.

### Fixed
- **RCS (incident plane wave): the memory guard now stops the refinement before memory runs out.** The adaptive
  passes of a plane wave had no memory guard, so a large scatterer could grow its mesh until the operating system
  ended the solver without a result (drone RCS on 16 GB in pass 2). Like the port driven passes, the refinement
  now stops on the last mesh that fits, with the message "Stopping refinement: ...", and that pass is the solution.

## 0.4.6 (2026-11-25)

### Added
- **Sweep option "Save far fields"** for Discrete and Fast sweeps. A sweep can store only the far field data (the
  fields on the radiation boundary and the losses) at every frequency, without the volume fields of "Save fields",
  so radiation patterns, gain and antenna parameters over frequency need far less disk space. The window and the
  command line run (`SaveFarFields`, also over MCP) use the same code. The solver log says when a sweep of a design
  with a far field setup stores no far field data and which option turns it on. Off by default; stored solutions
  stay valid.

### Changed
- **Solved frequencies of an interpolating sweep marked in the plot.** A rectangular report over frequency marks
  the frequencies the sweep solved directly (its support points) as open circles on each curve, in the trace
  colour; the rest of the curve is interpolated. Axis Properties > "Mark the solved frequencies of interpolating
  sweeps" switches them off. Discrete sweeps, where every point is solved, get no extra marks.
- **The Message Manager lists the frequencies of an interpolating sweep as they are solved** (#5).
  When the sweep chooses its next frequencies it writes one line per solve, in the order they are solved, not
  ascending: one frequency per line, or the frequencies solved at the same time (Parallel) together on one line.
  Check frequencies taken from the reduced basis are listed on one line, the ones it cannot reach again as they
  are solved directly. The line with every sampled frequency in ascending order at the end of the sweep stays.

### Fixed
- **The material list of the ribbon opens again** (#15). The list under Model / Non Model showed
  "vacuum", but opening it listed nothing and left the field blank: it read the materials from the design instead
  of the project. It now lists every project and library material with the current one selected.
- **Solution Data keeps the chosen view during a solve** (#16). Every new adaptive pass rebuilt the
  window and set Matrix Data back to LastAdaptive and S. The chosen Solution (e.g. Adaptive Passes), Frequency /
  Pass, Matrix (e.g. Zo), Format and the choices of the other tabs now stay; choosing another simulation setup
  still opens on its defaults.
- **Every column edge in the Properties and Progress panels can be dragged** (#545). The Value column of the
  Properties panel (and State in the Progress panel) filled the spare width in a mode Qt does not let the user
  resize, so the edges of Value and Evaluated Value showed no resize cursor. Now every inner edge can be dragged
  and the last column takes the rest of the width.

## 0.4.5 (2026-11-24)

### Changed
- **Faster and explained first start after an installation or update** (#474). The first start loaded the Qt and
  VTK libraries of the main window for the first time, and the virus scanner (Windows) or the system's code check
  (macOS) read each of them behind a loading screen that seemed to hang (up to 20 minutes on some machines). Hertzon
  now loads only the VTK modules it uses (about 110 instead of 370 libraries, at every start), the setup loads the
  user interface libraries once at every installation and update, and the loading screen names the current step,
  the seconds it has taken and, after 20 s, why a first start can take a few minutes. `Hertzon_crash.log` gets one
  line per start with the times.

### Fixed
- **macOS: the Fields Calculator no longer crashes Hertzon** (#547). Hertzon watched for .hzn files opened in
  Finder with an event filter on the whole application; written in Python, it was called for every object, also
  for one that Qt WebEngine was still constructing when the formula editor loaded its page, and PySide crashed
  (segmentation fault). The open-file events are now taken by the application object itself.

## 0.4.4 (2026-11-24)

### Added
- **Install updates from Hertzon on macOS and Linux** (#546). Install in the update dialog (or Help > Check for
  Updates) downloads the new package (checksum checked), asks to save open changes, closes Hertzon, runs the new
  package's `install.sh` and starts Hertzon again, as the Windows setup already did. It is an update in place:
  nothing is uninstalled, the Python environment, an installed SPARTA, the settings and the projects are kept.
  The steps are written to `update.log` next to the downloaded package; a failed update says so in a message.
  On a Mac, an update without an administrator password keeps Hertzon.app in /Applications (it only starts the
  updated program) instead of making a second one in ~/Applications.

### Changed
- **Table columns can be resized** (#545). The columns of the Properties, the Progress window, Solution Data and
  the data and marker tables of reports fit their content when the table is filled and can then be dragged wider
  or narrower in the header; a dragged column keeps its width while the table is refreshed. The Analysis column of
  the Progress window fits the name up to 200 pixels (the full name is in its tooltip), so a long project name no
  longer pushes the progress bar aside.

### Fixed
- **macOS: the menu bar says "Hertzon"** instead of "Python" ("About Hertzon", "Quit Hertzon"; #543).
- **Scale bar on a Retina display** (#544): its numbers were drawn twice too large and ran into the bar. They now
  have the same size on every display.
- **Zoom into details behind a transparent air box** (#542). The mouse-wheel zoom closed in on the first surface under
  the cursor, which was often the face of the transparent air box or region above the board; the board then
  stopped growing once the camera reached that face, and small details (antenna traces, vias) stayed out of reach.
  The zoom now looks through transparent surfaces to the first opaque one under the cursor and takes a transparent
  surface only where nothing opaque lies behind it.

## 0.4.3 (2026-11-24)

### Changed
- **The installers offer SPARTA** (#536). SPARTA is AGPL-3.0 and so stays optional, but it no longer has to be
  installed afterwards: the Windows setup has it as an unchecked component, `install.sh` asks once (on macOS with
  "yes" preselected, since it is the only solver there that factorizes on the GPU; on Linux with "no").
  `HERTZON_SPARTA=1` or `0` answers without asking. An update updates SPARTA when it is installed.
- **Website: macOS download and install section.** The download button names Windows, macOS and Linux, and a new
  install section on the start page explains the three packages.

### Fixed
- **No restart after Tools > Options > Install SPARTA** (#536). The Solver Benchmark, when it had been open before,
  kept SPARTA greyed out until Hertzon was restarted; it now asks again each time it is shown and right after the
  installation.

## 0.4.2 (2026-11-23)

### Added
- **Apple Accelerate as a matrix solver on the Mac.** EMerge's sparse direct solver on Apple's Accelerate
  framework (installed with Hertzon on macOS) can be selected as "Apple Accelerate" in a setup's Options and compared
  in the Solver Benchmark, where it replaces PARDISO in the default selection on a Mac.

### Changed
- **macOS: Hertzon.app goes to /Applications**, so it shows up in Finder's Applications folder and not only in
  Launchpad (suggested in #527). On an administrator account no password is needed; otherwise `install.sh` asks
  whether to use administrator rights and falls back to `~/Applications` if not. Running `install.sh` over a 0.4.1
  installation moves the app from `~/Applications` instead of keeping two, and `uninstall.sh` removes it from either
  folder. The Python environment stays in `~/Library/Application Support/Hertzon`.

### Fixed
- **Only the solvers that can run are offered.** PARDISO needs Intel MKL, which exists for x86-64 only, so it and
  "PARDISO + SPARTA sweep" are no longer offered on Apple silicon, nor Apple Accelerate outside macOS. In the Solver
  Benchmark a solver that needs a package that is not installed (SPARTA, MUMPS, UMFPACK) is greyed out with the
  reason; before, such a run fell back to the automatic choice and was listed under the name of the solver it did
  not use (#527). A project that names a solver this computer cannot run uses the automatic choice, with a warning.

## 0.4.1 (2026-11-23)

### Added
- **macOS package for Apple Silicon.** Releases now include `Hertzon-<version>-macos-arm64.tar.gz`. Its
  `install.sh` sets up Hertzon's own Python environment, creates `Hertzon.app` in `~/Applications` with the Hertzon
  icon, the command `hertzon` and the `.hzn` file type (projects open from Finder), and adds `uninstall.sh`. The app
  is created on the Mac by the script, so Gatekeeper does not block it. Every build installs the package on an Apple
  Silicon runner and solves a small model with it. Intel Macs keep the manual route.
- The Linux package now installs the Claude plugin as well, so **Tools > AI Assistants (MCP)... > Register** finds it.

### Changed
- The Claude plugin is marked as **experimental** in its README, the README, the MCP guide, the tutorial and on the
  website: results depend on the assistant, its model and the task, and research into better results is ongoing.

### Fixed
- **A sweep's Count is no longer ignored.** An assistant that set `SweepType` Discrete, Start, Stop and `Count` 9
  without `Distribution` kept the default "Linear Step" with Step 0.1GHz: over 2.4 to 2.485 GHz that solved one
  frequency, silently. `set_sweep`/`set_setup` now pick the distribution that uses Count, Step, SamplesPerDecade or
  Points, refuse a property the given distribution does not use, show only the properties that apply and report
  the number of frequencies. A sweep over a range that solves one frequency is warned about in Validate, by the
  MCP tools and in the Message Manager when it runs.
- **`get_tuning` no longer says "not computed" for a tuning model that failed.** With Hertzon open, a model asked
  for by `compute_tuning` that ended without a result (for example a variable the mesh cannot follow) was reported
  as "not computed", without the error, and `wait_seconds` did not wait; an assistant took that as "the tuning does
  not work" and switched to a parametric sweep. The solver now writes the state of each tuning model next to it;
  `get_tuning` reports "failed" with the error and the step, keeps waiting while the window is busy, and an older
  model no longer reads as the new one while it is being computed.

## 0.4.0 (2026-11-21)

Hertzon 0.4 marks the step to designing with an AI assistant. Its MCP server lets an assistant such as Claude Code
build, mesh, solve and evaluate models in Hertzon, and the Claude plugin that ships with Hertzon adds the know-how on
top: the skills `hf-design-loop`, `circuit-first`, `antenna-design` and `results-check`, the commands
`/hertzon:design` and `/hertzon:verify`, a pane with every picture Hertzon draws for the assistant and the state of a
running analysis above the prompt. **Tools > AI Assistants (MCP)... > Register** next to Claude Code installs both; the
plugin loads from the Hertzon folder and is updated with Hertzon. See the plugin's README and [What is MCP?](docs/MCP.md).

In principle this lets the assistant set up and run large projects on its own and use the computing resources
efficiently, for example by running several variants side by side. **Keep an eye on it:** the MCP server can also
start analyses on cloud servers (Hetzner or other providers) when such an account is set up in Hertzon. The skills
tell the assistant to estimate the cost first and to start servers only when you agree, but it is possible that it
starts them anyway, so the servers, their cost and their running time should always be watched.

### Changed
- **Plugin skills: keep several concepts alive, and extend a design that meets one band.** `hf-design-loop`
  splits the batches after the first one between the leading concept family and other families, and moves effort
  to another family or mechanism when the weakest band stops improving over a few batches. `antenna-design` has a
  section *One band good, the other not*: read which part of the good design carries which resonance, name the
  resonance the weak band lacks, borrow the mechanism of another concept that does well in that band, and add it
  without moving the resonances that already work.

## 0.3.33 (2026-11-21)

### Fixed
- **Objects with Model off no longer change the solve.** The solver built them along with the model: their extent
  entered the global maximum element size of the initial mesh, and their faces took part in the mesh morphing
  of Derivative Tuning, which could then fail ("Factor is exactly singular", or a tuning range of 0) although
  the tuned variable did not touch them. The solver now builds only the model objects.
- **The port dialog opens on the Modes tab again** after an Integration Line was drawn with New Line.
- **Shift + left drag pans while an object or sheet is drawn**, as Alt + left drag rotates and the wheel zooms.
- **The Properties panel shows only what is selected.** It is empty when nothing is selected, when several objects,
  faces or edges are selected, when a Project Manager item without properties (a group, a report, a field overlay) is
  selected, and when the object or item it showed was deleted or renamed. A click into empty space empties it.
- **The material list shows the magnetic loss tangent.** "Select Definition" has a column *Magnetic Loss
  Tangent*; before, a magnetic loss set in View/Edit Material (e.g. an absorber with complex μr) was used in the
  solve but not shown in the list. For anisotropic materials the permeability and loss tangent columns show the
  xx,yy,zz tensors, as the permittivity column already did.

## 0.3.32 (2026-11-20)

### Changed
- **Full 3D connectors are fed by a wave port with a PEC cap behind it.** The cap closes the coax at the mating
  plane, so the port lies inside the air region. Full 3D no longer removes the padding of the air region toward
  the connector and no longer replaces Auto Open by an explicit `ConnectorRegion` that enclosed the whole board.
  The air region, its boundaries and Auto Open stay as set; projects changed by older versions get them back at
  the next mode change.
- **Ideal hides the connector.** In Ideal the connector and its footprint are no longer drawn; Transition still
  shows them as a transparent preview.

## 0.3.31 (2026-11-20)

### Added
- **Far field over an infinite ground plane.** A far-field surface that is open at one flat outer face of the model
  (PML or radiation boundary on the other five sides, the floor a conductor, e.g. a monopole on a ground) is
  mirrored at that face (image theory), and the far field behind it is zero. Before, the image was missing and the
  pattern was that of the open surface alone. Symmetry planes and the PML far-field box of Auto Open work as before.
- **Post-processing for AI assistants.** New tools `evaluate_fields` (Fields Calculator values on the saved fields:
  Poynting flux through any sheet, face, cut plane or the closed boundary of a solid, volume and surface integrals,
  maxima, point values) and `get_power_budget` (per port: accepted, reflected, transmitted, radiated and lost
  power, the balance, and the volume losses per object and material split into dielectric/conduction and
  magnetic). The Fields Calculator knows the magnetic loss tangent `tandm`; `add_material` takes `tan_delta_m`.
- **AI assistants can lay out a board and pick where analyses run.** New MCP tool `board`: the board of a circuit
  as the 2D board editor shows it (parts, routes with length, width, impedance and insertion phase, connections not
  yet routed), and its actions Auto Place, moving parts, Connect (lines of one impedance with tapers and bends),
  Match Phase (equal phase or a set phase offset per route, with meanders) and the bend of a route. New MCP tool
  `cloud`: where the analyses of a window run, the server types of the cloud provider with cores, memory and price
  per hour, a choice of target per window, and deleting the window's server. With `own_server` a window gets a
  cloud server of its own, so the parts of a larger design, each in its own project and window, are solved in
  parallel on several servers.
- **Claude plugin skills** for system design: split a system (for example a VNA test set) into parts, design
  them separately, assemble them on the board with Connect and Match Phase, and estimate time and cost serially
  and in parallel on cloud servers; every unconverged solve is reported to the user.
- **MCP tool `report_issue`.** When a tool is missing (a structure the Design Wizard does not have), fails or gives
  a result that looks wrong, the assistant prepares an issue for the Hertzon developers: title, what happened, an
  example, a proposal and the versions of Hertzon, EMerge and the system, with a link to the prefilled "New issue"
  page of the repository. Nothing is sent; the user reads the text and posts it from the link.
- **Port mode labels.** Every mode of a wave port is named after its type, the mode of a rectangular guide it
  resembles and its propagation constant, for example "P1 M2 (TE10-like, beta 72.3 rad/m)"; a mode that resembles
  none gives its symmetry instead ("TE, odd in x"). The field plot dialog lists the excitations of the solution
  with these labels (before it offered 1 ... number of ports, so the second mode of port 1 appeared as "2" and the
  modes of the last ports could not be chosen), the plot title and Edit Sources show them.
- **Setup: Delta S of complex S or of |S|.** "Delta S of" (Convergence) chooses whether the passes converge on
  the change of the complex S-parameters (default, as before) or of their magnitudes only.
- **MCP: port modes.** `get_results(kind="ports")` lists the modes of every wave port with label, type, beta,
  alpha, Zo, propagating or not, the symmetry about the two principal axes of the port face (even = magnetic
  wall, odd = electric wall) and the closest rectangular guide mode, plus the excitations whose fields are stored;
  `image=true` adds a picture of the transverse E of every mode. `set_field_plot` takes `port` and `mode`.

### Changed
- **Real connectors: where the trace ends is stated.** Putting a connector at a lumped port now says how far the
  trace is cut back from the board edge in Full 3D (the footprint length `J1_lf`; the contact then rests on the pad
  only) and that in Ideal the trace still runs to the edge under the connector, which the Transition model
  de-embeds. The help of the modes says the same.
- **Single Points sweeps take ';' or ',' between the frequencies** (`2.4GHz;2.45GHz` or `2.4GHz,2.45GHz`). The schema
  help of the sweep's Points was the one of polyline points.
- **Unknown choice values are refused.** A sweep distribution such as "SinglePoints" fell back silently to Linear
  Step 1-10 GHz; the solver now stops with the valid names, and the AI tools refuse an unknown value of any choice
  property (any upper or lower case is accepted).
- **"Touch tangentially" is information, not a warning,** in the Validation Check and the solver log, and coaxial
  cylinders of the same radius (a coax whose dielectric is the outer cylinder minus the pin) are no longer reported.
- **Cloud server shared by all windows.** Closing a Hertzon window no longer deletes the cloud server that other
  windows (also of other Hertzon processes) use: each window holds a lease, and the server is deleted when the
  last window that uses it closes. If analyses still run or wait there, Hertzon asks first (delete, keep until
  idle, or cancel).
- **A lost cloud server is reported, never replaced silently.** An analysis whose server disappears ends as
  "aborted because the cloud server was lost" with the reason (another window, Delete Cloud Servers, the server's
  watchdog, which now announces why it deletes a busy server, or outside Hertzon) instead of exit -999999;
  optionally it is queued again on a new server. `cloud/events.log` in the work folder records what happened to
  each server.
- **Costs of the cloud server** in the status bar: price per hour from the provider's API and the costs so far;
  Check Account lists running time and costs of every server.
- **Secrets in the key store of the operating system.** API tokens, secret keys and the token of a paired remote
  computer are kept in Windows Credential Manager, the macOS Keychain or the Secret Service of Linux (new
  dependency `keyring`), no longer in the registry or settings file; existing values are moved at the next start.
- Analyses on this computer say so when a cloud is set up but switched off, and warn before they start when their
  last run needed more memory than is free.

### Fixed
- **The memory guard of the adaptive meshing stopped a pass too early on small machines.** Since it plans with
  the memory this analysis can use (its own plus the free memory, so other programs and analyses are counted), the
  old 10 % reserve on top was twice the margin: the hairpin filter on a 16 GB machine stopped a pass before 0.3.30
  did, although that pass fitted (forecast 13.9 GB, peak 12.0 GB). The guard now plans with 95 % of the usable
  memory; the hairpin solves as in 0.3.30 again (same mesh and S-parameters).
- **Real connectors, mode Transition: S21 had the wrong sign.** The line port of the transition design had no
  voltage line, and its mode came out with the opposite polarity to the coax mode, so the transmission phase through
  a connector was off by 180 degrees (with connectors at both ends of a board the two errors cancelled). The line port
  now has a voltage line from the ground to the trace and mode type TEM (the polarity of the dispersive microstrip
  mode is then also aligned at the top of the band). Measured on a 20 mm microstrip with a 2.92 mm connector,
  1–20 GHz: the cascade against Full 3D from max |ΔS21| 1.99 to 0.038, same mesh, time and memory. Existing
  transition designs are marked stale; set the mode again and solve them once.
- **Wave ports with several modes: Delta S no longer jumps on a sign flip of a mode.** Between adaptive passes the
  sign of every port mode was matched on the S-parameters of port 1 only. A mode that does not couple to port 1
  (the second mode of a symmetric guide, an odd slot mode) was flipped on numerical noise, and Delta S jumped to
  about 2 with every |S| and phase unchanged (a two-mode guide: pass 6 Delta S 1.99 instead of 0.02), so the
  complex Delta S could not be used and the passes ran on. Now the modes of every pass are sampled at fixed
  points of the port face and matched to the modes of the previous pass by their field overlap (order and
  sign), and the sign of a mode is otherwise fixed on its strongest couplings, not on noise. A change of the
  mode order between passes is reported in the Message Manager.

## 0.3.30 (2026-11-20)

### Changed
- **Near Field Line: the quantities have the names of the field plots.** `Mag_E` is |Re(E e^(jφ))|, the length of
  the field vector at the phase φ of the slider (instantaneous), the same as `Mag_E` in Plot Fields; `ComplexMag_E`
  is sqrt(|Ex|²+|Ey|²+|Ez|²), independent of the phase, the same as `ComplexMag_E` in Plot Fields; the components
  are `E_X`, `E_Y`, `E_Z` (likewise for H). Before, `mag(NearETotal)` was the complex magnitude, while `Mag_E` in the
  field plots is the instantaneous one. The old names (NearETotal, NearEX ... NearHZ) are still accepted and
  renamed when a project is loaded, with the same values: `mag(NearETotal)` becomes `mag(ComplexMag_E)`.

## 0.3.29 (2026-11-19)

### Fixed
- **3D connectors look round again.** With many flat faces in a model (every 3D connector with its via fence), the
  display mesh drew the end faces of the barrel bore, the coax and the pin as heptagons inside the round wall, with
  dark wedges between them. Circles that a flat face shares with a curved face now get the same number of segments
  as the curved face, so both meet node for node; all 131 library connectors give closed display meshes. Only the
  display mesh changes, the solver mesh is the same.

## 0.3.28 (2026-11-19)

### Changed
- **Near Field Line: the functions are mag, dB, re, im and ang.** `envelope` (equal to `mag` for a component) and
  `inst` (equal to `re` at the phase) are gone; `re` and `im` of a field component now take the phase φ of the
  slider, re(X e^(jφ)) and im(X e^(jφ)), so `re` is the instantaneous value. `mag` and `ang` do not depend on φ.
  E Total and H Total are magnitudes and offer `mag` and `dB` only. Old reports load without error: `envelope`
  becomes `mag`, `inst` becomes `re` (`mag` for E/H Total), with a warning in the report.
- **The phase slider is shown only for quantities with a phase reference** (the field components NearEX ... NearHZ),
  decided by the metadata of the quantity (`hertzon/post/quantities.py`), and hidden for magnitudes such as
  E Total; in a mixed report it acts only on the curves with a phase reference. S, Z, Y and VSWR have no slider,
  their re/im are taken at φ = 0.

### Fixed
- **Scale bar of the 3D view.** It measures in the plane of the model centre (about which the view turns) instead of
  at the focal point, which in a perspective view could lie far from the model and made the bar up to about twice
  too long. The same label in orthographic and perspective views, without "ca."; the numbers 0, half and full
  length sit centred on their ticks, the unit follows the end number. Lengths on a 1-2-5 grid, recomputed on zoom,
  rotation, window size and display scaling (bar and labels scale with the device pixel ratio); µm is shown as µm.

## 0.3.27 (2026-11-19)

### Added
- **F2 renames the selected item** (#475), as in a file manager: an object, an object group, a design, the project,
  a report or an equation, in the tree that has the focus; in the 3D view the one selected object. Edit > Rename shows
  the shortcut. Enter confirms, Escape cancels, and names already in use are refused as before.
- **Near Field Line: phase, envelope, markers and skin depth.** New functions `inst` (the field at a phase,
  Re{E e^(jφ)}, with a phase slider and a ▶ phase animation in the report) and `envelope` (the largest value over all
  phases; for E Total the semi-major axis of the polarisation ellipse). `mag` stays the magnitude of the complex
  phasor, which is the envelope only for linear polarisation. The line plot now has markers like the other
  rectangular plots (double-click, right-click > Marker, delta markers, marker table), axis and trace properties,
  and right-click > *Skin Depth* fits an exponential to the decay (from the clicked point or in the visible range)
  and shows the 1/e distance and the attenuation in dB per length unit; the fit is part of Copy Data and Export.
  The line follows the excitation of Edit Sources like the field overlays.
- **Claude plugin.** `claude-plugin/` holds a plugin for Claude Code with four skills (a design workflow from
  the specification to a verified design and a report, multi-fidelity for circuits: circuit first, then full
  wave, antenna know-how, a checklist for reading results) and
  the commands `/hertzon:design` and `/hertzon:verify`. It works on top of the MCP server and is installed with it:
  *Register* next to Claude Code in **Tools > AI Assistants (MCP)** also installs the plugin from the Hertzon folder
  (it ships with the installers and is updated with Hertzon); without the `claude` command Hertzon shows the line
  `/plugin install hertzon --marketplace c8501024/hertzon` instead (README, tutorial 5.4). A test keeps the tool names in
  the skills in step with the MCP server. Its **Hertzon pane** beside the chat shows every picture Hertzon draws
  for the assistant, and the line above the prompt the adaptive pass of a running analysis.
- **MCP tool `show_result`.** A picture of a report, a field plot, the 3D view or a tab of the Solutions window
  (convergence, profile, matrix data, mesh statistics), drawn by Hertzon's own widgets: an open report tab and the
  3D view are taken as shown in the window. Without a window, reports and Solutions tabs are drawn off screen by
  the same code. Pictures of `show_result` and `render_image` are kept in `~/.hertzon/shown`.

### Changed
- **AI assistants are told clearly when the adaptive mesh did not converge.** `get_status` now reports a
  `convergence_warning` with the reason the passes stopped (`stopped_by`: MaximumPasses or the tetrahedra limit),
  as `get_results` already did, and parametric studies list the variations that did not converge. The warning
  names the next step: raise MaximumPasses and run again, which continues from the last adaptive mesh, instead of
  adding mesh operations or a mesh study. When |S| has settled and only the phase of a deep dip keeps Delta S above
  the target, a `phase_note` says so.
- **New analysis setups allow 15 adaptive passes** instead of 6, so that ordinary models converge without a
  manual change. A converging model stops at its Delta S target as before; existing projects keep their value.

### Fixed
- **Thin round walls stay round.** A balun sleeve with a 1 mm wall on a 12 mm radius got curvature sizing only
  (7.5 mm edges): the 1 mm rim between its two circles was cut into triangles 7 mm long and 1 mm wide, and with the
  edges bent onto the circles they folded over, so the curved elements straightened the rim to facets 0.4 mm deep
  (visible in the mesh plot, and solved that way). The straight facets of the inner and the outer wall could also
  cross, and gmsh stopped with "PLC Error: A segment and a facet intersect" when the nodes of the two walls did not
  happen to line up. A round face closer than t to another face now gets elements of at most sqrt(8 R t / 3), and a
  round edge of a narrow flat face (width w) segments of at most sqrt(R w). Thick walls, wide faces and flat
  models keep their mesh: the initial meshes of all examples are unchanged.
- **Solve Inside follows the solver for conductors.** The solver never used Solve Inside: PEC and every
  conductivity above 1e4 S/m are solved by their surface (PEC or surface impedance) and their inside is removed.
  The Jsurf plot and the field calculator went by the flag instead, took the faces from the inside of a
  conductor with Solve Inside on (made by a script) and showed 0 A/m everywhere. They now use the solver's rule.
  For conductors Solve Inside is off and greyed out in the properties panel and dialogs, and AI tools leave it
  off. "Good conductor" in Hertzon now means the solver's limit (above 1e4 S/m instead of 1e5 S/m), so graphite
  and carbon count as conductors, as they did in the solver already.
- **Derivative tuning of a substrate width or length moved the patch with it.** A face that changes its shape
  (the top of a substrate that gets wider) was stretched as a whole, so the patch and the lumped port lying on
  it moved and grew with the substrate: tuning Ws also widened the patch by 0.31 mm per mm, and the tuned S11
  was off a full solve by 0.66 already at −14 %. Now only the outline of such a face is carried; inside, the
  nodes slide in the plane, so sheets on the face stay where they are. Patch antenna against full solves:
  Ws −14 % 0.66 to 0.014, Ws +29 % 1.16 to 0.039, Ls +3 % 0.35 to 0.012 (|ΔS11|, linear).
- **Curved elements stay curved on thin metal walls.** The curved elements were straightened until every curved
  tetrahedron stayed valid, and the check included the flat tetrahedra inside a PEC wall that the solve leaves
  out. On the 1 mm balun sleeve of a coax-fed dipole only 28 of 370 edges stayed curved, so the sleeve was solved
  and drawn as a polygon. The tetrahedra inside conductors now leave that check: 370 of 373 edges stay curved, with
  the same mesh.
- **Curved wave ports.** The port mode was solved on the flat triangles of the port face, and every curved face
  connected to a wave port stayed straight: on a coax line the whole inner conductor and outer wall, on a
  coax-fed antenna also the parts behind it. Now the port face is curved like the walls behind it: the 2D mode is
  solved with the materials of the curved triangles, and the power, the excitation, the port term and the
  S-parameters are integrated over the curved face. Coax50 after two passes: port Z0 49.94/50.05 Ohm instead of
  50.54/50.62 Ohm (line 50.05 Ohm), S11 -61.5 dB instead of -46.8 dB. Semicircular waveguide: port beta within
  0.02 % of the analytic one instead of -0.65 %, S11 -66.6 dB instead of -36 dB after three passes.
  Ports on flat faces (microstrip, rectangular waveguide) are unchanged.
- **Generate Mesh draws thin metal walls round.** The mesh of *Generate Mesh* was saved before the conductor
  tetrahedra were known, so the check of the curved elements straightened the thin metal walls again: the mesh
  plot of the initial mesh showed the faces of a balun sleeve or a coax conductor as polygons beside the round
  model (0-4 % of their edges curved). They are found first now, as in the solve (97-98 %). Solver results do
  not change.
- **Faster validity check of curved elements.** The check of every curved tetrahedron (det D at 79 points per
  shrink round) is written out instead of 79 calls of a general determinant: 3-6x faster, same result
  (Coax50: 0.6 s less per adaptive pass).
- **A thin cylinder cut by a Unite is drawn round again (#476).** The inner conductor of a coax united with a
  tilted dipole arm was drawn as an octagon: the cut at its end made the face no plain cylinder, and it got the
  coarse display sizing of swept pipes. A cylinder face whose two ends each go once round it is now drawn as one
  band of triangles between their curves, with the full number of segments per turn and still few triangles.
  Helices, swept pipes and faces with holes keep the coarse sizing. Display only; the solver mesh is not touched.
- **Lumped port on a sheet whose edges are not square to its integration line.** A port sheet between a pad
  and a board edge a fraction of a degree off the axis (a parallelogram with its sides along the integration
  line) found a single low corner node, and the port voltage was taken along that corner only: in a lossless
  antenna the accepted power differed from the radiated power by 1.6 to 2.8 % (several percent in other
  models), independent of the mesh. The voltage lines now cover the whole width of any sheet, each from one
  side of the sheet to the other along the field; the power balance of such a port is the same as that of a
  rotated rectangle (0.1 %). Rectangular ports are unchanged.
- **A covered polyline whose outline crosses itself is an error.** Such an outline was accepted, and the
  solver then hung for an hour and more while mapping the boundaries (the window too when the points were
  set). The geometry now reports which two edges cross, at once, in the window, the validation and the solver.
- **Auto Open with PML: loss power and radiation efficiency.** The absorption in the PML layers was counted as
  a loss in the model (up to 6 W per 1 W incident), and the radiated power was integrated over the faces under
  the PML with the wrong sign. The PML layers are now left out of the loss power, and the far field and the
  radiated power are taken on the same Gauss box close around the model as with a radiation boundary: a
  lossless antenna has the same power balance with a PML (0.05 %) as with a radiation boundary.
- **losses_<solution>.npz of a lossless model** holds zero loss matrices instead of no `Ploss` entries.

### Changed
- **get_status (MCP) names the phase of a running solve** (geometry, boundaries, mesh, pass, sweep), how long it
  has been in that phase and the seconds since the last progress update, so a hung run shows at once.
- **run_python (MCP) refuses misspelt property names.** An unknown name (e.g. `Center` for `CenterPosition`)
  was stored as an extra entry and the object built with the default; now nothing is written and the error
  lists the properties of the command.

## 0.3.26 (2026-11-14)

### Added
- **Memory warning before a tuning model.** Derivative Tuning and the optimizer Derivative Trust Region estimate
  the memory of the tuning model from the unknowns of the setup's last solve (at one frequency about the memory
  of the solve, over a sweep 1.15 times for two variables and 1.8 times for four) and ask before the start when it
  exceeds the free memory: solve on a remote or cloud computer, optimize this run with Conjugate Gradient, or
  run anyway. Without a solved setup the tuning run checks the memory itself and stops with a message instead
  of being killed by the operating system; a Derivative Trust Region optimization then continues with Conjugate
  Gradient from the best design so far. Measurements and rule of thumb in docs/TUNING.md (Memory).

### Changed
- **Derivative tuning needs far less memory.** The tuning model of one frequency (the solution frequency of the
  setup, as Derivative Trust Region uses it) no longer keeps the matrices of every mesh state: they are combined
  into their differences and dropped, the differences are kept in single precision as in the band model, and
  states are no longer cached when there is only one frequency. Peak memory against 0.3.25: patch (72k
  tetrahedra) 8.4 to 6.3 GB, UWB monopole with 4 variables 10.5 to 2.6 GB, hairpin filter with 3 variables
  11.4 GB where 0.3.25 ran out of memory (15 GB machine). The tuned S-parameters are the same.
- **Derivative tuning over a sweep needs less memory and time.** The tuning model over the frequencies of a
  sweep no longer assembles the matrix derivatives of every expansion frequency as full double precision
  matrices next to the factorization (they act as operators on the vectors), the matrices of all mesh states
  share one sparsity pattern, and the curl-curl matrix is stored real. Peak memory against the previous
  version: 15 % less for one variable, 27 to 29 % for two, 40 % for four and 45 % for six (patch, 231k and
  522k unknowns; 4 variables 11.4 to 6.8 GB and 25.1 to 14.8 GB), and 6 to 26 % faster. The products stay in
  double precision, so the model is closer to a double precision reference than before.

## 0.3.25 (2026-11-14)

### Added
- **Derivative tuning with wave ports.** A variable may now change the cross-section of a wave port (the trace
  width or substrate height of a grounded CPW at its port) or move a wave port with the end of its line (the
  line length): the port modes of every morphed mesh state are solved on its own port face, and the tuned Zo
  and propagation constant follow the sliders. Before, such a variable stopped with "moves 'Trace' at a wave
  port ... (only lumped ports can stretch)". The air box may also grow with a substrate whose height is tuned.
- **Port Zo and Gamma in Solution Data.** Matrix Data lists *Gamma* (alpha + j beta, 1/m) and *Zo* (ohm) of every
  wave port mode (terminal) next to S, Y and Z: for the last adaptive pass, for each sweep and, under *Adaptive
  Passes*, for every pass, so you can see whether the port impedance has settled and whether the port is sized
  right. Reports over the passes can plot `Zo(1)` and `Gamma(1)` too. Passes solved before this version have
  no per-pass values.
- **Sampled frequencies of an interpolating sweep** in the Message Manager: when the sweep finishes, one line
  lists all frequencies it solved for its interpolation (GHz, ascending).

### Changed
- **Integration lines in a Modes tab.** The dialog of a wave or lumped port has a **Modes** tab with one row per
  mode: Integration Line *None* (the solver's line) or *New Line...*, which closes the dialog to pick start and
  end point in the 3D view and opens it again; the coordinates can also be typed. A wave port with several
  modes takes a line per mode: Zo of modes 2, 3, ... is taken along their own line (Zpv), before every mode was
  integrated along the line of mode 1. Projects keep their line as the line of mode 1; right click › Draw
  Integration Line stays as the short way.

### Fixed
- **Derivative tuning took the wrong face motion when gmsh ordered a face boundary differently** in the
  perturbed builds: the side face of the GCPW substrate gave its bottom corners the motion of the top ones.
  The perturbed face boundaries are now matched point by point to the nominal ones.
- **Return in the coordinate fields.** Points typed into the X, Y, Z fields of the status bar are entered with
  Return also while a line or polyline is drawn; before, Return finished the line there and the typed point was
  lost.
- **A click in the model view deselects a boundary or excitation** (or mesh operation) selected in the Project
  Manager, so its highlighted faces go away.

## 0.3.24 (2026-11-14)

### Added
- **Tutorials for the circuit features** (docs/TUTORIAL.md, sections 13 to 16, with screenshots): a 2.4 GHz LNA
  from the schematic to the placed board, its 3D layout and Board Circuit; a broadband diode mixer with the
  two-tone mixer analysis and the choice of full-wave block or circuit model; Design Wizard blocks connected on
  one board with Connect and Match Phase (with a phase offset); a circuit recognized from a 3D design, calibrated
  to it and kept in step with Sync with 3D.

- **Integration Line for wave ports.** A wave port of a modal solution takes a voltage line (right click the
  port › Draw Integration Line, or the Integration Line property): it sets the line impedance Zo (Zpv, Zvi) and
  the sign of the mode, the S-parameters of the port modes stay the same. New example `GroundedCPW.hzn`: a 50 Ω
  grounded coplanar waveguide with wave ports.

### Fixed
- **Wave ports with more than two conductors on the port face get a line impedance.** A grounded coplanar line
  whose top grounds are not joined to the ground plane in the port plane has four conductors on the port face;
  the solver found no conductor pair, reported "PEC islands without a terminal definition" in every pass and
  skipped Zo. Without an Integration Line the voltage line now runs from the narrowest conductor to the largest
  one, and a warning explains that grounds joined only away from the port (by vias) float in the port mode and
  how to join them at the port.
- **Create Circuit analyzes the band of the 3D design.** The recognized circuit took the default sweep of 1 to
  10 GHz, so with a 3D design block (solved on the band of the 3D design) its first analysis stopped because the
  block data do not cover it. It now takes the first sweep of the 3D design.

## 0.3.23 (2026-11-13)

### Added
- **Create Circuit: 3D design blocks, Calibrate to 3D, Sync with 3D.** Copper without a circuit model (a
  patch, a junction with two lines on one side) becomes a small 3D design with Lumped Ports at the lines, used
  as a block in the circuit. *Calibrate to 3D* fits correction factors (Cal_L, Cal_W, optionally Cal_Er) of the
  circuit to the solved 3D design; *Sync with 3D* lists the differences between the circuit and its 3D design
  and takes each in the chosen direction. Also `circuit_layout(action='sync' / 'calibrate')`.
- **Create Circuit from a 3D design.** Simulation › Circuit › Create Circuit recognizes a circuit design from
  planar microstrip: lines, stubs, coupled lines, tees, crosses, corners, mitered bends, steps, gaps, vias,
  rat-race rings, Lumped RLC parts and ports, every dimension linked to the 3D variable of the same value. A
  layout made with Create 3D Layout comes back as its schematic (Design Wizard structures tested as a round
  trip). Copper without a circuit model is listed in the messages, not guessed. Also as
  `circuit_layout(action='from_3d')` for assistants.
- **Edit Sources for every mode of a wave port.** With wave or Floquet ports of several modes the fields and far
  fields are stored per port mode, and Edit Sources lists each mode (e.g. WP1_M1, WP1_M2) with its own power and
  phase; field plots, animations and far-field results superpose them like ports. Before, only the first mode
  of each port had fields (#437).
- **Realized gain per polarization:** RealizedGainTheta, RealizedGainPhi, RealizedGainLHCP and RealizedGainRHCP
  in far-field reports, 3D polar plots and equations (the component gains times accepted / incident power) (#439).
- **Edge-launch connectors at lumped ports.** A library of 131 PCB edge-launch connectors (SMA, 2.92 mm,
  2.4 mm) and **Connectors › Real Connector** (or right-click a lumped port › *Simulate with Real Connector*):
  the connector stands at a lumped port at the board edge, found from the port sheet (edge, direction, board
  thickness, trace width, substrate), and brings a grounded coplanar launch footprint after Southwest Microwave's
  50 GHz design rules (narrowed pad and taper, via fence, all dimensions variables). Three modes, switched at any
  time without losing anything: **Ideal port** (the lumped port is solved, the connector is a transparent
  preview), **Transition** (a small 3D design of the connector-to-board transition, cascaded with the lumped-port
  solution in a generated circuit design) and **Full 3D** (connector and footprint solved, wave port on the coax,
  air region and Auto Open adjusted and restored). **Flatten** makes it plain geometry; **Optimize Launch** tunes
  the footprint in the small transition design. MCP tools `list_edge_connectors`, `attach_edge_connector`,
  `set_connector_mode`, `get_connectors`. See [docs/CONNECTORS.md](docs/CONNECTORS.md).
- Materials Ultem 1000 (support beads of precision connectors) and Kel-F (PCTFE).
- A Microstrip Line of a circuit may have a negative length: a de-embedding line.
- **Footprints of circuit parts and the board in 3D.** Parts carry a KiCad footprint and symbol (`.kicad_mod`,
  `.kicad_sym`, also the downloads of SamacSys, SnapEDA, Ultra Librarian) and the assignment of pads to the
  terminals of their model, shown to scale in the Component dialog. Create 3D Layout puts R, L and C on their
  pads and transistors and ICs on their footprints with one port per pad; **Board Circuit** puts the solved
  layout back into a schematic with every device pin on its pad port. KiCad library folders in Tools › Options.
  **Board Layout** places the parts in 2D before the 3D layout: drag, turn, ratsnest, overlap check, tracks.
  The LNA_2G4 example comes with its board placed (0402 parts, the transistor in SC-82FL); Board Circuit adds a
  circuit model of the layout so that the bias point has the DC paths of the board.
- **Subdesigns connected automatically on the board.** 3D design blocks (Wilkinson, rat-race, filters of the
  Design Wizard, any 3D design with edge ports, slanted ports too) are parts of the Board Layout. **Connect** lays
  the missing connections as lines of one impedance round the other copper, with circular or mitered bends and a
  taper where a pin width differs; **Match Phase** gives selected routes the same insertion phase at f0, or a
  set phase difference per route, with meanders. Double-click a bend for its radius or a miter. The routes are
  simulated with the circuit and copied into the 3D layout with the blocks. Example **VNA_TestSet_2G4**: the
  test set of a network analyzer from wizard blocks, connected and phase matched on the board.
- **Nonlinear devices in circuit designs.** Transistors and diodes from SPICE libraries of process design kits
  (subcircuits), model cards or Verilog-A models, DC voltage and current sources, a SPICE Library part. Hertzon
  solves the schematic and reduces all linear parts (lines, junctions, 3D blocks) to one network at the device
  pins, ports and sources. With devices, the S-parameter analysis takes the bias point and the small-signal device
  admittances from ngspice; a new **Harmonic Balance** analysis (single tone, swept drive power) runs circuitRF on
  Hertzon's network. Both programs are optional and installed separately. Checked against ngspice alone
  (IHP SG13G2 NMOS and HBT to 30 GHz, within 1e-5) and an ngspice transient (harmonics within 0.25 %).
- **Full-wave FEM or circuit model per block.** A 3D design block (or Touchstone block) in a circuit uses its
  full-wave data or a circuit model, a circuit design of the project with the same ports (Properties or
  right-click). Where the data do not cover the analysis (harmonics of a harmonic balance included), the block
  switches to its circuit model with a warning; without one the analysis stops with an error instead of using the
  nearest data point. The block's colour shows the model: blue full-wave FEM, red circuit, red dashed switched,
  grey no usable model. A block of a generated 3D layout takes its circuit as the circuit model.
- **Mixer analysis in circuit designs.** A two-tone harmonic balance (LO and RF) by circuitRF on Hertzon's
  network: conversion loss, LO-RF, LO-IF and RF-IF isolation over an RF band and a list of LO powers, results in
  `mixer.csv`. Diode model cards of SPICE libraries now run in harmonic balance. New example
  `examples/make_mixer.py`: a broadband double-balanced diode mixer (about 1.25 to 4 GHz) with two stripline
  Marchand baluns as a 3D design and the HSMS-2829 ring quad; checked against an ngspice transient analysis.
- Units V, mV, A, mA, uA, kohm in expressions.
- **Example LNA_2G4**: a 2.4 GHz amplifier that can be built (onsemi NSVF4009SG4 on RO4350B, 0402 parts, 5 V):
  13 dB gain, S11 and S22 below −14 dB, unconditionally stable, output P1dB 6 dBm. Bias and S-parameters by
  ngspice, compression by circuitRF, both on a Verilog-A Gummel-Poon model with onsemi's data-sheet parameters
  (`examples/models/`); a second design uses onsemi's measured transistor S-parameters on the same board.
- Model files of circuit parts (Verilog-A, SPICE libraries, Touchstone) given relative to the project are found
  when an example is opened as an untitled copy; a Verilog-A model in a read-only folder is compiled into the
  temporary folder.
- **macOS:** the mesher library `libhzmesh.dylib` (universal, arm64 and x86_64) is included; `build.sh` builds
  it on macOS and a CI workflow on a macOS runner keeps it up to date. EMerge comes as a prebuilt wheel on
  Apple Silicon, so the install no longer needs Rust there. README section on macOS (#405).

### Changed
- **Filter Design and Antenna Design are gone from the ribbon and the Tools menu.** Everything they offered is in
  **Tools › Design Wizard**: the cards *Rectangular patch*, *Hairpin bandpass* and the new card
  *Hairpin diplexer / triplexer* open the same designers as before.
- **The Desktop tab of a circuit design has the tools of the 3D Desktop tab:** Options, Materials, Design Wizard,
  Help with Feature Overview, Copy/Paste, and an Import / Export group (3D designs from a project file,
  Touchstone). Both tabs are built by one function, so they stay alike.
- **Sweep warnings.** Analysis Setup checks, `set_sweep` and `run_simulation` warn when a switched-on sweep
  reaches more than 1.5x the highest adaptive frequency (the sweep never refines the mesh; adapt at the upper end
  with Broadband or Multi-Frequencies) and when a fixed AutoOpenPadding is below a quarter wavelength at the
  lowest frequency of the setup.
- **The patch assistant keeps its mesh for the sweep.** `create_patch_antenna` sets a fixed air box padding
  (lambda/3 at f0, the same as the automatic one), so switching the sweep on reuses the adaptive mesh instead of
  adapting a new one; `set_sweep` and `run_simulation` say when a mesh cannot be reused.
- **Trust region optimization starts from the analyzed design.** When the start design was just solved with the
  same model and setup, its solution is taken over as the first evaluation instead of being solved again.
- Design assistants replace the empty design that `create_project` makes instead of adding theirs next to it.

### Fixed
- **render_image shows round faces as the modeler does.** The picture of the model used the coarse display mesh
  (18 segments per turn) and flat shading, so small cylinders such as coax conductors, pins and vias looked
  angular, unlike the viewer. It now uses the modeler's display quality (normal, 36 segments; `quality` to
  choose) and the viewer's normals, smooth inside a curved face and sharp at its edges. Checks and face lists
  keep the cheap coarse mesh. Display only: the FEM mesh is not touched.
- Circuit designs: a part with two pins on the same net (for example both cold ends of a balun block on one IF
  node, or a 3D block with two ports tied together) lost one of the two in the network; now both count.
- Harmonic balance with 3D blocks or Touchstone data that start above 0 Hz: DC takes the real part of the lowest
  point (an imaginary part at DC is not physical and kept the balance from converging).
- Properties panel: changing a design variable now updates the Evaluated Value of the variables that use it
  right away, not only after selecting the design again (#430).
- Interpolating sweep on macOS: no more spurious "divide by zero / overflow in matmul" warnings from Apple's
  Accelerate in the reduced-basis step; a reduced solution that is really not finite is rejected and solved
  directly (#405).

## 0.3.22 (2026-11-13)

### Fixed
- **Much smaller initial mesh on large or very thin boards.** Since 0.3.12 the element size in a thin substrate was
  limited to six times its thickness, and the bound meant to keep that in check almost never applied: a user's
  model started with 23,134 instead of 964 tetrahedra and each pass took up to 77 s instead of 4 s; a patch on a
  0.1 mm substrate ran out of memory. The limit now adds at most as many elements as the mesh has without it.
  Patch antenna on 0.5 / 0.25 / 0.1 mm: 24 / 15 / 25 s instead of 26 / 27 s / out of memory, S11 unchanged
  against a fine reference.
  The limit stays because without it a hairpin filter on 0.508 mm stopped after four passes with S21 0.6 dB off.
- A mesh in which other random seeds still leave tetrahedra without volume is repaired with gmsh's optimizer.

## 0.3.21 (2026-11-12)

### Changed
- **EMerge updated to 3.0.6** (`hertzon` branch at `deb5c94`). Brings EMerge's fixes since the last update, among
  them thin conductors (factor 2), the PEC threshold for volumes and wave ports through copper. Wave ports with
  several modes now use EMerge's own `WavePort(number_of_modes=N)`. PARDISO solves symmetric systems as LDL^T
  without scaling and weighted matching (13 to 20 % faster, same S-parameters). Results of 10 reference models
  are unchanged.
- **Ports with Perfect H walls (TM modes) and magnetic materials** are now treated correctly at wave ports (#407).
- **Port modes are computed with the basis functions of the volume** (EMerge 3.0.6). With "Second Order" modal and
  wave ports no longer lose power (on a lossless line |S11|² + |S21|² was about 0.88 at a modal port, and a wave port
  reflected nearly everything); with "Zero Order" the port modes are first order like the volume. The mode solver
  factorizes the port matrix in SuperLU's symmetric mode, which keeps it fast with the new basis.

### Fixed
- **Adaptive meshing no longer runs out of memory in the frequency sweep after the last pass.** The memory check
  before a further pass now also reserves the memory of the sweep on that mesh (about 1.25 times the pass).
- **Message Manager and Progress stay resizable while Derivative Tuning is open.** The tuning panel scrolls instead
  of reserving about 430 px of height, so on short windows it no longer pins the docks below it.

## 0.3.20 (2026-11-12)

### Added
- **Monostatic RCS report: Families.** With Families set to a parametric setup, the Monostatic RCS report (plot and
  table) draws the RCS over the swept variable when every variation is solved at one frequency, for example the
  RCS over the radius of a sphere; other swept variables give one curve each. With several frequencies or over the
  adaptive passes it draws one curve per variation. Export, markers and the Values... filter work as in the other
  family reports.

## 0.3.19 (2026-11-11)

### Added
- **Plane wave: warning for material on the radiation boundary.** The validation warns when a dielectric or lossy
  object touches the radiation boundary of an incident plane wave with a side face: the boundary injects the
  free-space wave on every face it covers, so the wave would also enter from the sides. Use an air region, or
  periodic / Perfect E / Perfect H side walls for an infinite wall. Entry and exit faces (normal along k) are fine.

### Fixed
- **Materials: storing or editing a material no longer hangs for about 22 s.** The material list fitted its column
  widths on every cell while it was refilled; it now fits them once (milliseconds). EMerge's material library is
  cached in `~/.hertzon/cache`, and repeated clicks no longer open further materials dialogs.
- **Keyboard Shortcuts dialog: Enter confirms, Esc cancels**, also while a capture field has focus; with a
  modifier (e.g. Ctrl+Return) they are still recorded as shortcuts.
- **`hertzon-cli solve` stops with a clear message for incident plane wave designs** (no ports, no S-parameters)
  instead of solving and then reporting a missing solution.
- **3D view: coordinate system and plane wave arrows line up with their labels again.** With a solid at the
  origin of the working coordinate system the axis triad and the k / Eo arrows were cut or hidden by the solid,
  while the X/Y/Z, k and Eo labels (always drawn) floated on its faces. Triad and plane wave arrows are now
  drawn over the model, so each label sits at the tip of its visible axis.

## 0.3.18 (2026-11-11)

### Added
- **Design Wizard: UWB monopoles.** A printed **disc monopole** and a **rectangular monopole** with bevelled
  lower corners, each fed either by a **microstrip with a partial ground** on the bottom layer or by a
  **coplanar line** with the ground on the same layer (a new choice field *Feed*). Start values from the lowest
  frequency of a planar monopole; the optimization tunes the radiator, the gap and the ground length on the sweep
  of the whole band (S11 ≤ −10 dB from 3.1 to 10.6 GHz by default). Also over MCP (`create_structure` with
  `{"feed": "coplanar"}`). See [Design Wizard](docs/WIZARD.md).
- **Command line without the window** (`hertzon-cli`, also `python -m hertzon solve ...`): `describe` prints the
  designs, ports (number, kind, reference impedance), variables (expression and SI value) and setups/sweeps of a
  project as JSON; `solve` solves a design and writes its S-parameters as Touchstone (the same file as Export
  Touchstone in the window), with `--set VAR=VALUE` for variables, `--freq START:STOP:COUNT` or `--points` for
  the frequencies (Hz unless a unit is given), progress as text or JSON lines on stderr, a JSON summary and
  stable exit codes. The project file is not changed: other values are solved on a copy in
  `<project>.hznresults/<design>/CLI/`, and a call whose model and setup match an existing solution (of the
  window or of an earlier call) is answered from it without solving. See [docs/CLI.md](docs/CLI.md).

### Changed
- **Less reserved memory on PCs with many cores:** numpy, scipy and gmsh each bring their own OpenBLAS, which
  reserves a work buffer for every CPU thread when it is loaded. The window and the MCP processes now load them
  with two threads (the solver processes keep all cores). On a laptop with 16 logical CPUs an empty project
  had 1.8 GB committed memory (Task Manager, Details, "Commit size"), about 1.2 GB of it these buffers.
  `HERTZON_BLAS_THREADS=0` switches it off; an `OPENBLAS_NUM_THREADS` set by the user is kept.

## 0.3.17 (2026-11-11)

### Changed
- **Less space in the user profile on Windows** (#377): the setup keeps pip's download cache next to `.venv`
  in the installation folder instead of `%LOCALAPPDATA%\pip\Cache` (several GB with Qt, VTK and the solver
  packages) and deletes it when it is done. The installer's folder page now says that the Python environment
  is installed into the chosen folder, so a folder on another drive keeps the profile small.
- **Wave port mode below cutoff at the solution frequency:** since EMerge `767fb7b` such a mode decays at the
  port instead of stopping the solve with "the port face carries only N modes". The log now warns about it
  ("mode 2 is below cutoff at the adaptive frequency ... and decays at the port"), and the test checks the new
  behaviour (WR-90 at 10 GHz: TE20 with alpha = sqrt(kc² − k0²), no coupling, TE10 passes).

## 0.3.16 (2026-11-10)

### Fixed
- **Wave ports with several modes** (EMerge `767fb7b`, FennisRobert/EMerge#97): in an overmoded guide the mode
  analysis returned high order modes instead of the dominant ones (WR-90 at 40 GHz with 2 modes: two modes with
  kc 550 and 618 rad/m instead of TE10 and TE20), whose sign then flipped between adaptive passes (Delta S 2).
  A sweep below the cutoff of the second mode stopped with "float division by zero"; that mode now decays at the
  port (S = exp(-alpha L)). A repeated mode analysis no longer searches exactly on the first mode, which left the
  other modes unconverged.
- **Interpolating sweep of wave ports with several modes:** a sweep did not converge when a port had two modes
  (WR-90, 100 mm, TE10 + TE20, 8–40 GHz: interpolation error about 1 after 120 solutions). Before every batch of
  solutions the sweep flipped port signs to match the nearest solved frequency, judged by the coupling to port 1:
  for the second mode that coupling is mesh noise, and on a long line the phase also turns by more than 90°
  between solutions, so modes were flipped at random. The solver's own sign rule for port modes is kept instead.
  The entries of a mode cut off at the lower band edge are fitted in sqrt(f² − fc²), where their phase is a plain
  delay (the TE20 phase just above its cutoff was off by up to 0.09 with 60 solutions), and start frequencies keep
  1 % from a cutoff, where the propagation constant is zero. The example converges with 74 solutions, |S| within
  0.005 of 1.

## 0.3.15 (2026-11-10)

### Fixed
- **Broadband / Multi-Frequencies adaptive meshing:** every adaptive frequency now refines its own worst
  tetrahedra. The error of each frequency is scaled to its own maximum before the largest per tetrahedron is
  refined. Before, the frequency with the larger error everywhere (in a plain WR-90 the highest one) chose all
  tetrahedra, and Broadband 8–12 GHz gave exactly the mesh of a single solution at 12 GHz. Single-frequency setups
  are unchanged.

### Added
- **Broadband adapts inside the band:** at low, middle and high frequency by default (setting "Adaptive frequencies
  in the band", evenly spaced, at least 2) instead of only at the two edges. It converges when the mean Delta S of
  these frequencies is below Max Delta S.
- **Multi-Frequencies with their own Max Delta S:** an entry may carry its own limit after ':'
  (`8GHz:0.001, 12GHz:0.0001`); entries without one use Max Delta S. The analysis converges when every frequency
  has reached its limit. The convergence data stores Delta S per frequency.

### Changed
- **Example 2 of the Meta benchmark:** Run 4 in `examples/meta_glasses_ex2/run4`, a refinement of Run 3 with a
  grounded parasitic next to the feed stem that adds a resonance near 7.2 GHz. Reference solver on Meta's STEP:
  68.7 % at 2.4 GHz, 71.7 % in 5.17–7.125 GHz, 70.2 % with equal weight (Run 3: 68.6 %), 61.8 % instead of 44.3 %
  at 7.125 GHz. The overview now opens with Run 4 and shows how Runs 1 to 4 got there.

## 0.3.14 (2026-11-09)

### Fixed
- **Antenna goals on a frequency sweep:** an optimization with goals on antenna parameters (e.g. total efficiency
  `RadiatedPower/IncidentPower`, `RadiationEfficiency`) over a discrete sweep with Save fields failed in every
  evaluation ("antenna parameters need the fields of 'Sweep'"): the evaluation copy switched Save fields off in
  all sweeps, the goal sweep included. The goal sweep now keeps its fields; they are removed after the cost is
  known, except for the best evaluation. Before, antenna goals only worked on LastAdaptive.
- **Wave ports below the cutoff of their mode:** an interpolating sweep across the cutoff frequency of a wave port
  mode is now fitted separately below and above it (S has a square-root branch point there that no rational fit
  follows; across the WR-90 cutoff the sweep was up to 3 dB off below it and +0.05 dB above unity just above it,
  now within 0.01 dB of the solved points). The log names the cutoff. An adaptive frequency below the cutoff of a
  wave port stops with a message that gives the cutoff frequency (instead of "no modes"). De-embedding below
  cutoff uses the decaying port mode (exp(alpha d)), and the fit of the propagation constant over frequency keeps
  its cutoff term.
- **Wave ports below cutoff give the decaying mode** (EMerge `a92bf13`, FennisRobert/EMerge#96): below the cutoff
  of its mode a wave port sometimes absorbed a growing instead of a decaying mode (WR-90, 40 mm, 5 GHz: S21
  −105.7 dB instead of −30.9 dB); now S21 = exp(−αL), also in filled guides. An adaptive frequency below the
  cutoff no longer stops with "no modes": the port takes its mode shape from a higher frequency and warns.

### Changed
- **Hairpin diplexer layout**: the two filters are stacked as in most published hairpin diplexers: the common port
  at the left edge, the T-junction right behind it, channel A above and channel B below, Ports 2 and 3 at the right
  edge. Each junction line goes up or down to its row and turns towards it (both bends mitered; the circuit has the
  same line, mitered bend and line); the rows keep a fixed distance and hang towards the middle when the lines are
  long enough. The board of the default diplexer is about 40 % smaller (35 x 46 mm instead of 70 x 38 mm). In the
  triplexer, the filters of A and B hang below the line of the ports, so the empty half above it is gone.
- **Design Wizard rat-race coupler looks like a real board:** the four feeds leave the ring radially, 60 degrees
  apart (port 2 left, ports 1 and 3 below, port 4 right, the three-quarter-wave arc over the top), and each ends
  on a board edge square to it, where the connector goes. The board is cut to fit the feeds (chamfers at ports 1
  and 3). With the default specification (2.45 GHz) the 3D model before any optimization gives S11 −30 dB, isolation −35 dB and −3.2 dB to ports 2 and 3, in phase within 2 degrees.

### Fixed
- **Update from a Hertzon window that does not close:** when the Hertzon window from which Install was clicked
  was still open after two minutes (for example because a second window asked to save and the save was
  cancelled), the setup did not notice that window, since it had started the installer, and updated the
  Python packages under it. The setup now lists that window and closes it after asking, like any other open
  Hertzon window.
- **Update of an installation in `%LOCALAPPDATA%\Hertzon`:** Install downloads the update into the Updates folder,
  which then lies inside the installation, and the installer stopped itself together with the background
  processes that use the installation, so the update ended without replacing anything. The installer now
  leaves itself out (also when it is started from inside the installation folder by hand).

## 0.3.13 (2026-11-09)

### Added
- **Hairpin diplexer and triplexer**: Tools › Filter Design › Hairpin Diplexer (and MCP
  `create_hairpin_diplexer`) builds hairpin filters for two or three channel specifications: the 3D design, the
  same diplexer as a circuit and the space mapping optimization *DiplexerSM* on all channel masks and the
  isolation of every pair of ports. Junctions: a T-junction (the lines start where each filter looks open in the
  band of the other channel), a common resonator shared by both filters (about half the board), or for three
  channels a star junction with the third filter turned downwards.
- **MCP: port and power-balance checks in the result hints.** The efficiency split reports the power balance
  (Prad + Ploss − Pacc) and warns above 10 % of the incident power; the convergence block warns when Delta S rises
  again instead of settling (as with the lumped-port voltage samples fixed in 0.3.11). The server instructions
  say to check the port model first when S11 jumps between passes or the power balance is off.

### Changed
- **Less memory after start:** the formula editor of the Fields Calculator (a web view, which runs a browser in
  processes of its own) starts when the Equations tab is first opened, not with Hertzon. An empty 3D project
  now takes about 0.9 GB instead of about 1.4 GB (measured on Linux, all Hertzon processes together); opening
  the Equations tab the first time takes a moment longer.
- **Design Wizard pictures:** the structure pictures on the cards are redrawn from common building blocks, so
  lines join cleanly. The rat-race ports sit on the ring, and the branchline, coupled-line, Lange, T-junction,
  edge-coupled and other pictures follow the real layout.
- **Mesh of thin substrates:** the elements in a thin dielectric layer are at most six times as wide as the
  layer is thick. The wavelength rule alone made them up to twenty times wider than a 0.5 mm board: a third of
  the tetrahedra were flat, and a few had no volume at all, which stopped the analysis with "NaN detected in the
  a-posteriori error estimate". The initial mesh grows by about 7 % on a microstrip filter; a patch antenna now
  converges instead of running out of passes.
- A mesh that still has tetrahedra without volume (now rare, e.g. at the faces of the air box) is meshed again
  with other seeds, as before.
- **Example 2 of the Meta benchmark:** examples/meta_glasses_ex2 now opens with the full report of Run 3 (with
  S11 and a layout plot in mm). The faulty Run 2 moved to `run2/` and is summed up in a short note: it was made with
  Hertzon versions that still had bugs in the solver and in the MCP interface.

### Fixed
- **Install Update on Windows did nothing:** Hertzon closed and the installer never came up. The hidden
  PowerShell that was to start the installer once Hertzon had closed was started without a console, and on some
  Windows versions Windows PowerShell then ends at once, without running anything and without an error. Hertzon
  now starts the installer itself; the installer waits until Hertzon has closed and then opens. Each step is
  written to `update.log` in `%LOCALAPPDATA%\Hertzon\Updates`, and when the installer cannot be started or ends
  right away, Hertzon stays open and says so. The installer also starts PowerShell (for the Python environment)
  by its full path. Computers on which Install did nothing install this version once from the release page.
- **Linux: Hertzon did not start from the application menu** when system libraries for Qt's X11 platform plugin
  (e.g. `libxcb-cursor0`) were missing: Qt stopped with "no Qt platform plugin could be initialized" and the menu
  entry showed nothing. The installer now checks the libraries Qt and gmsh are linked against, prints the install
  command for apt, dnf, pacman or zypper and offers to run it; the menu entry shows a message with that command
  instead of failing silently and writes the output to `~/.local/share/hertzon/hertzon.log`. The Linux
  installer is in English.

## 0.3.12 (2026-11-09)

### Fixed
- **Installer: temporary GitHub server errors**: when a package download failed with a server error (such as
  504 Gateway Time-out for the EMerge wheel), the setup stopped at once. It now tries the installation again up
  to three times with a pause. pip downloaded the EMerge wheel on every update even when exactly that wheel was
  installed; an update now downloads EMerge only when it is missing or a different one is required, and
  otherwise installs only Hertzon.

## 0.3.11 (2026-11-09)

### Added
- **Design Wizard** (Tools › Design Wizard, the ribbon and the start page): one window for couplers, dividers,
  matching networks, filters and antennas. Choose a structure from cards by category, enter the specification
  and the substrate, and see the synthesized start values while typing. It creates the circuit, its 3D design
  with the same variables and an optimization on the circuit with multi-fidelity switched on. First structures:
  the **quarter-wave transformer** (1 to 4 binomial sections), the **branchline coupler** (3 dB or unequal), the **rat-race coupler**, the
  **coupled-line coupler**, the **Wilkinson divider**, the **T-junction divider** (equal or unequal), **stub matching** of a complex load, the **stepped-impedance
  lowpass** (Chebyshev), the **shorted-stub bandpass** (wideband, quarter-wave stubs with vias), the
  **edge-coupled bandpass** (parallel coupled half-wave resonators), the **open-stub bandstop** and the first
  antennas, the **dipole**, the **monopole**, the printed **inverted-F antenna**, the probe-fed **circular patch**
  and the **circularly polarized patch** with truncated corners (a 3D design tuned on its adaptive solution, no
  circuit).
  The patch and hairpin designers open from their cards; the planned structures are shown greyed out. MCP:
  `list_structures`, `create_structure`. See [Design Wizard](docs/WIZARD.md).
- **MCP: diagnostics that keep an AI from wrong conclusions.** `get_results` now splits total efficiency into
  mismatch efficiency (Pacc/Pinc) and radiation efficiency (Prad/Pacc) and names the limiting factor (new
  `kind="efficiency"`: the split at every far-field frequency, with Q_Z). New `kind="impedance"`: R, X, Q_Z
  (Yaghjian–Best) and the resonances (X = 0) of a port over a sweep. The summary lists the port resonances, hints
  for strongly reflecting ranges (e.g. high Q without a resonance: likely no radiating mode, matching cannot fix
  it) and a clear warning when the adaptive mesh did not reach its Delta S target. The server instructions gain
  an *Interpreting results* section: when a dip may be called a mismatch, how to separate loss from radiation
  (lossless counter test), check convergence first, and call a cause confirmed only after a test that could have
  refuted it.

### Changed
- A mesh with flat (zero-volume) tetrahedra is meshed again with another seed of the mesher: such slivers made
  the solution void and stopped the analysis with "NaN detected in the a-posteriori error estimate".
- Circuit: a free end of a coupled microstrip line (a pin on no other part) now carries the open end capacitance,
  as its layout does; coupled-line filters agree with the 3D design within about 1 %.

### Fixed
- **Lumped ports: S-parameters jumped from pass to pass and the accepted power was too high.** Samples of the
  port voltage line that fell outside the tetrahedra next to the port counted as zero field, so the port voltage
  dropped by their share (about 5 to 15 %) in some passes. The radiated power stayed right, the power balance got
  worse and Delta S did not settle at high Q. Those samples are now looked up in the whole mesh. The voltage is
  now integrated along the port's Integration Line; before, only its direction and length were used and the line
  ran along the edge of the sheet.

## 0.3.10 (2026-11-08)

### Added
- **Multi-fidelity optimization of circuits**: the optimization of a circuit design can correct itself with
  the circuit's 3D layout (Optimizer tab: *Multi-fidelity: correct with the 3D layout*). The circuit is the
  fast model, the layout the exact one: the goals are optimized on the circuit, then each round solves the
  layout once in 3D and corrects the variables by space mapping, as for the hairpin filter. The layout uses the
  circuit's variables under their names, so nothing has to be mapped; Apply Best Variables sets the circuit and
  the layout. See [Circuit designs](docs/CIRCUIT.md#multi-fidelity-optimize-a-circuit-and-correct-it-with-its-3d-layout).
- **Hairpin filter assistant: what the specification allows** (Tools › Filter Design › Tapped Hairpin): a
  *Response* tab shows, live while the values change, the ideal Chebyshev filter of N resonators with the loss of
  the board (unloaded Q of the resonator line), the same for N − 1 and N + 1, the circuit of the start design and
  the filter mask. A table lists for every N the rejection in the stopbands, the insertion loss in the passband
  and where S21 falls below the rejection goal; **Suggest N** picks the smallest N that meets the goals (or says
  which goal the board cannot meet) and enlarges the region and board where the hairpins need room.
- **Create and Optimize**: creates the filter with its circuit model and starts the space mapping optimization
  *HairpinSM* right away (the circuit is optimized in seconds, a few 3D solves correct it).
- **Patch antenna assistant: Create and Optimize** (Tools › Antenna Design › Rectangular Patch): creates the patch
  and starts its optimization of patch length and inset (*PatchOpt*) right away, instead of only setting it up.

### Changed
- **Space Mapping** fits the circuit to all S-parameters (any number of ports) instead of S11 and S21, and goes
  back with half the step when a 3D solve is worse than the best one.
- **The circuit of the hairpin filter looks like the filter**: the U of every hairpin, the coupled arms side by
  side, the feeds at the taps, joined by wires instead of net labels; short lines get named lengths (`lv`, `lxi`,
  `lo1` ...). The netlist and the S-parameters are unchanged.
- Schematic: the text of an upright, mirrored part is drawn on its left side.

### Fixed
- **Install Update on Windows**: on some computers the update stopped with "The installer could not be started:
  [WinError 2]". PowerShell, which starts the installer once Hertzon has closed, is now started by its full
  path instead of through PATH; without PowerShell the installer is started directly. Computers on 0.3.5 or
  older install 0.3.10 once from the release page.

## 0.3.9 (2026-11-08)

### Added
- **Optimization of circuit designs**: the optimizers (Conjugate Gradient, Latin Hypercube + Nelder-Mead) now
  work on a schematic too (**Simulation › Optimization**, or the *Optimization* group of the Project Manager).
  Every evaluation is a circuit analysis in the optimizer process, so thousands of designs take seconds; Apply
  Best Variables analyzes the circuit again. A circuit optimized this way is a fast start design for its 3D
  layout. See [Circuit designs](docs/CIRCUIT.md#optimization).
- **Space Mapping optimizer**: a 3D design is optimized with a circuit design of the same variables as its fast
  coarse model. The goals are optimized on the circuit, then each round solves the 3D design once, fits the
  circuit to the solved response and corrects the 3D variables (aggressive space mapping, Broyden update).
- **Hairpin filter as a circuit**: Tools › Filter Design › Tapped Hairpin (and MCP `create_hairpin_filter`)
  also creates the filter as a circuit (coupled lines, taps, bends; within about 1 % of the 3D response) and the
  optimization *HairpinSM*. On the third-order example it reached the circuit optimum in three 3D solves, about
  13 minutes on 4 cores, instead of 4.5 hours with the Derivative Trust Region.
- **Hairpin filter: one gap per pair of neighbours** (g in the middle, g2, g3 ... outwards, symmetric), each
  from its own coupling of the Chebyshev prototype and included in the optimizations. With one common gap,
  four or more resonators could not reach a Chebyshev response; the fifth-order circuit now reaches a return
  loss of 18 dB in the passband.

### Changed
- **Faster circuit analysis**: expressions are parsed once and the line and junction models are cached; the
  hairpin circuit takes 30 ms instead of 95 ms per analysis.
- **Hertzon is now the "Electromagnetic Design Suite"**: new subtitle on the splash screen, the website, the
  README, the About dialog and the package description. It names what Hertzon has grown into besides the 3D
  full-wave FEM solver: circuits with their 3D layout, PCB import, optimization and AI agents through MCP.
- **Co-design with AI**: the website and the README now lead with the vision of co-design by engineer and AI
  agent; the new page [What is MCP?](docs/MCP.md) explains MCP and how Hertzon offers its methods as tools.

### Fixed
- **S-parameters of wide lumped ports** (#231): the port voltage was integrated on a single line at a corner
  of the port sheet (EMerge starts its lines at the edge nodes with exactly the lowest coordinate, which with
  rounding is often one node). The voltage is now averaged over lines spread evenly across the width of the
  port. On the UWB dipole of #231 (a 12.8 x 3 mm port) S11 changes by up to 2 dB and the radiated power now
  matches the accepted power within 0.5 % over the whole sweep (it was up to 1.7 % above).
- **Discrete sweeps ran out of memory on large meshes**: the system matrices of every frequency of the sweep
  were assembled before the first was solved. A 71-point sweep of a UWB dipole with 250,000 unknowns needed
  14 GB and was killed; it is now assembled in batches of the frequencies solved at a time (6 GB peak, same
  results).

## 0.3.8 (2026-11-08)

### Fixed
- **Loss power and power balance of antennas with copper solids**: the tetrahedra of conductor solids
  (conductivity above 1e4 S/m) were counted as lossy volume. EMerge solves no field inside them (it puts a
  surface impedance on their faces), so sigma |E|^2 of the interpolated surface field gave a loss power of up
  to hundreds of times the input power (Meta benchmark Example 2: Power Balance +150 to +1200 %; the FR4 patch
  with a copper ground: Ploss = 171 W for 1 W incident, now 0.46 W with a balance of -1.3 %). Their loss is
  that of the surface impedance on their faces, which was already counted.
- **Multi-Frequencies setups accept ';'**: the help said the frequencies are separated by ';', but only ','
  worked ("Invalid expression '2.45GHz;6.1GHz'"). Both work now, and the Validation Check names a bad entry.
- **Conductor loss of sheets, radiation efficiency and gain**: Finite Conductivity sheets were one-sided by
  default: one surface impedance carried the current of both sides of the sheet, about twice the conductor loss
  of a strip in air. They are two-sided now by default (like a sheet inside the model in common FEM solvers), also without
  "Use thickness"; a face on the outer boundary stays one-sided. The loss power of a two-sided sheet counted one
  side only (half its loss), so the radiation efficiency, GainTotal and the power balance were too optimistic;
  both sides count now. Lossy strip dipole (2e4 S/m, 1 GHz): one-sided efficiency 86.0 %, two-sided 91.9 %, a
  0.2 mm conductor solid 92.2 %; the balance of the two-sided sheet went from -4.3 % to -0.3 %. Projects
  saved with "Two-sided" off keep it, and the Validation Check warns about it; solutions of sheets with
  "Two-sided" on and no thickness are outdated (they were solved one-sided).
- **STEP export was 1000x too small**: coordinates were written in metres into a file that states millimetres
  (a 147 mm model ended at 0.147 mm). GUI and MCP export write millimetres now.

### Added
- **Validation Check: objects that almost touch**: parallel faces of two objects a few micrometres apart (a gap
  or an overlap smaller than 20 um, or 0.1 % of the model size) and a straight edge or plane face that touches a
  cylinder tangentially (a via exactly as wide as the trace that ends on it) are named as warnings, with the
  distance. gmsh can fail on the first ("Unknown model face with tag N", "Invalid boundary mesh"), the second
  can give "NaN detected in the a-posteriori error estimate". When a solve fails, the error message names
  them as the possible cause. Thin solids (copper foil on a substrate) are not reported.

## 0.3.7 (2026-11-08)

### Fixed
- **Meshing no longer fails with "index N is out of bounds"** on imported STEP bodies with slots or pockets:
  after a boolean the geometry kernel keeps edges and points inside a face, gmsh meshes them as embedded
  entities, and their nodes were missing from the per-face node list. The face matching before each mesh and
  the display tessellation now look the nodes up in the node table of the whole mesh.

### Added
- **Example: Meta AI-glasses benchmark, Example 2** (dual-branch IFA) in examples/meta_glasses_ex2, set up and
  solved via MCP, with project, results and report.

## 0.3.6 (2026-11-08)

### Fixed
- **Install Update closed Hertzon and then nothing happened**: the installer is started by a small script
  without a window after Hertzon has closed. When the downloaded installer was gone by then (virus protection
  may remove a freshly downloaded program, cleaning tools empty the temporary folder) or could not be
  started, nothing was shown. Hertzon now downloads to %LOCALAPPDATA%\Hertzon\Updates instead of the
  temporary folder, checks after the download that the installer is still there (if not, Hertzon stays open
  and offers the release page), and the script checks the file again, writes update.log next to the
  installer and shows a message with the path and the release page when the installer cannot be started.

## 0.3.5 (2026-11-08)

### Fixed
- **MCP calls no longer hang until the client gives up**: in the Meta benchmark (Example 2) three calls got no
  answer for 30 min each, until Claude Code aborted them, and the server answered the next call at once.
  Everything the server and its children print (gmsh, EMerge, progress lines, tracebacks) used to go into the
  client's stderr pipe; a client that does not read that pipe lets it fill up, and the next write blocks the
  server. It now goes to a log file, ~/.hertzon/logs/mcp-<date>-<pid>.log (the last 20 are kept,
  HERTZON_MCP_LOG sets another path, '-' the old behaviour). The standard input of the server is the null
  device, so a child started by a tool can no longer read or wait on the protocol stream, and on Windows the
  pipe is read only when data is there (PeekNamedPipe): a waiting read held every DLL load (gmsh, scipy,
  EMerge) and child start in the server until the client wrote again. Answers with NaN or
  infinite values (written as NaN/Infinity, which is not JSON, so the client dropped them) carry null instead.
- **MCP log**: each request is logged with its duration, and a request that runs longer than 5 min writes the
  stacks of all threads to the log (again every 5 min; HERTZON_MCP_WATCHDOG sets the time), so a call that
  does not come back shows where it waits.
- **MCP project tools are 12 s faster per call** on a machine with stale link files: link files of Hertzon
  windows that are gone (left by a crash) are removed, and the remaining windows are asked at the same time
  instead of one after another with 2 s each.
- **Simulations start as fast as before 0.3.4**: the check for sheets that run through conductors no longer
  runs before every simulation. It built the whole model a second time and cut every sheet with every solid
  (on a board with 85 vias 26 s against 2 s for the model itself), before each run and each optimization
  step. It now runs only when meshing or solving fails, to name the sheets in the error message; the
  Validation Check shows the same warnings as before.
- **MCP**: the geometry process for render_image, validate, get_geometry and run_simulation starts with the
  server and loads gmsh and Hertzon right away, so the first call no longer waits for it
  (HERTZON_NO_PRELOAD=1 turns it off).
- **MCP import_geometry** reads the STEP, IGES, BREP or STL file in the geometry process, with a time limit
  (timeout_s), progress and cancel like render_image. A large file no longer holds the whole server without
  an answer.
- **STEP and IGES imports are read from a cache**: the file is translated once and kept as BREP
  (~/.hertzon/cad_cache). Every later build reads the cache, whether in the window, over MCP, or for each
  simulation and optimization step. On an assembly with 800 bodies that took 0.4 s instead of 13 s. A changed
  file is translated again.

## 0.3.4 (2026-11-07)

### Added
- **Equation Based Curve** (Draw > Equation Based Curve..., and in the 1D group of the Draw ribbon): a curve
  from X(t), Y(t), Z(t) with t running from a start to an end value in a given number of points. The
  functions may use design variables and units (plain numbers are model units), so the curve follows
  parametric sweeps and optimizations. A smooth spline or straight lines through the points; a closed curve
  can be covered into a sheet (e.g. spiral or exponentially tapered outlines).
- **Equation Based Curve dialog**: its own window with presets (circle, arc, ellipse, helix, Archimedean
  spiral, exponential taper, sine meander), Cartesian, Cylindrical (r, phi, z) and Y = f(X) coordinates, and a
  live preview with start, end, length and number of points while typing. An error names the value of t where
  it happens and marks the field. The parameter is t; _t (as in other tools) works too.
- The Equation Based Curve dialog has the same **Constants & Functions...** button as Design Properties: a
  double-click inserts a constant, function, unit or variable at the cursor of the last edited field.
- **Hairpin filter with the Derivative Trust Region**: Tools > Filter Design (tapped hairpin) and the hairpin
  example add a second optimization, *HairpinDTR*, with the same goals as the conjugate gradient one. It
  varies L, g and yP (centre frequency, coupling, match); w, b and M can be included. All six variables
  morph without remeshing. On the initial mesh the tuned S-parameters stay within 3e-4 of exact solves for
  L ±1 mm, within 2e-3 for w, b, yP and the gap ±0.05 mm, and within 0.05 (about 0.5 dB) for the gap
  ±0.15 mm. A run of HairpinDTR from the example's start values on a 32-core machine lowered the cost from 6.83
  to 0.64 in 10 rounds (5 h 36 min, about 33 min per round, up to 37 GB of memory). The solves confirmed the
  model in rounds 1 to 8 (actual / predicted improvement 0.44 to 1.14). After that, the change of the cost
  from one adaptive mesh to the next (about 5 % for the same design) was as large as the improvement still
  left, so the last two steps were rejected. The mask was not met with these three variables.
- **Hairpin start values from the filter synthesis**: Filter Design starts the gap and the tap height from the
  Chebyshev prototype (couplings k and external Q for the return loss goal + 3 dB) instead of the middle of
  their ranges. The gap follows from the even and odd mode impedances of the coupled arms (new coupled
  microstrip formulas), the tap from the external Q of a tapped half-wave resonator. For the 2.3 to 2.6 GHz
  example this gives g = 0.38 mm and yP = −5.56 mm; the optimization from the middle of the ranges had ended
  at g = 0.37 mm and yP = −5.37 mm. An option keeps the middle of the ranges (the filterbench start).
- **File dialogs remember their folders**: File > Open no longer starts in the install folder. After the start
  it opens the *Default project folder* (new in Tools > Options > General), later the folder of the project
  opened or saved last. Save As starts in the folder of the current project, an untitled project in the
  folder saved to last. The Touchstone export starts in the folder of the open project file, without one in
  the folder of the last Touchstone export.
- **File > Close** (Ctrl+W): closes the project after asking to save changes; an empty untitled project
  remains.

### Changed
- **Derivative tuning needs much less memory**: every morphed mesh state keeps only what its boundary terms
  need, and the matrix differences are kept in single precision. Hairpin filter, 2 variables: 2.6 GB → 0.16 GB
  with the same tuned response; 6 variables: 5.3 GB (before: more than 14 GB, the process was killed).
- **Derivative Trust Region: a rejected step is not solved twice.** After a rejection the region shrinks to at
  most half of that step, so the next round cannot return the same step. Before, a halved region could still
  contain it, and the same design was solved again (seen on the hairpin filter).
- **A tuning model that does not fit into memory stops at once** with the memory it needs and the number of
  variables that would fit, instead of the solver process being killed half way.

### Fixed
- **Sheets that split conductors are named**: a sheet that runs along the inside of a conductor solid (for
  example a via fence of Perfect E sheets that splits the pec cylinders on it) is now a warning of the
  Validation Check and of MCP `validate`, and the solver log lists it before meshing. Sheets across a conductor
  (an inner copper plane through a via) are normal and not reported. When meshing or solving fails (singular
  matrix, inconsistent mesh, an index error), the error message names these sheets as the probable cause.
- **CPU load while idle (again)**: 0.3.2 and 0.3.3 still redrew the empty 3D view five times a second. The scale bar and
  the axes triad adjust themselves at the start of every redraw, and that counted as a change of the scene for
  the next check. The check now compares with the scene as it was drawn, so an idle view is no longer redrawn
  (measured: 0 redraws in 20 s instead of about 100).
- **PCB import dropped a valid copper shape ("Curve loop is not closed")**: a copper area whose outline came
  closer to itself than the geometry kernel's tolerance (a net tie joining antenna and ground plane in one
  shape, a hole on the outline, holes that touch) could not be built, and the whole shape, for example the top
  ground plane, was missing with only a geometry error. Every copper shape is now cleaned on import (repeated
  and collinear points, ring orientation), made valid where needed, and touching rings are repaired with a
  copper bridge of a few µm, so parts that meet in a point stay one conductor. A shape that still cannot be
  built is a warning of the import with its layer and area.
- **MCP: render_image, get_geometry and validate could block the server**: the geometry is now built in a
  separate process with a time limit (`timeout_s`, default 300 s or `HERTZON_MCP_BUILD_TIMEOUT`), progress
  notifications and cancellation. When the limit is reached the build is stopped with a clear message, and
  the server stays usable; pings are answered during a build. `render_image(detail="fast")` leaves out the
  drill holes of a board (the via cylinders fill them), and `import_pcb` takes `arc_segments`.
- **Ratios of lengths in Design Properties**: a variable such as `c = a/b` with two lengths showed a unit
  when the result was below 1 (a = 2mm, b = 6mm gave "333.333mm"). The units of an expression are now
  followed through the calculation: a ratio of lengths is a plain number (0.333333) and, used as a length,
  counts in model units like any plain number; lengths show in mm (areas in mm^2), frequencies with their
  unit, and `c0/f` is a length.

## 0.3.3 (2026-11-07)

### Fixed
- **Update stayed on an empty setup window**: at the start of an update the setup waited silently for Hertzon
  processes to end, with slow process queries without a time limit. It now says at once what it checks, lists
  the Hertzon processes from the installation folder, announces that they will be closed (with a note on
  unsaved work if a Hertzon window is open) and closes them after Enter.

### Added
- **Documentation for circuits and PCB import**: [docs/CIRCUIT.md](docs/CIRCUIT.md) describes circuit designs
  (parts, junctions, line calculator, full-wave line model, 3D designs as blocks, 3D layout and back). The
  tutorial has two new sections: a stub filter as a circuit with its 3D layout, solved, tuned in 3D and copied
  back (new example `examples/StubFilter.hzn`), and a board imported from Gerber files. README, feature
  overview, roadmap and website describe the start page, circuits, PCB import, the Constants & Functions list
  and the newer MCP tools; the tutorial screenshots show the current user interface.
- **AI demos on the website**: the landing page replays three real MCP sessions: Meta's AI-glasses antenna
  benchmark (from `examples/meta_glasses_ex1`), a patch antenna made with the design tool and its optimizer,
  and a dipole drawn from scratch (screen recordings of the Hertzon window), each ending with the time it took
  and the result. A short outlook describes the plan for optimizers on any structure.
- **MCP `set_report(open=true)`** opens the report as a tab in the Hertzon window, so the assistant can show
  the S-parameters or the 3D pattern it has just set up.

## 0.3.2 (2026-11-07)

### Fixed
- **CPU load while idle**: the 3D view (and 3D polar reports) redrew an unchanged scene five times a second,
  which kept the CPU at a few percent with an empty project. It now redraws only when something changed.
- **Project Manager, part library and schematic could not be widened**: the long hint line of the circuit
  editor set a minimum width of about 1250 px for the whole central area, so the docks on the left (and the
  part library next to the schematic) stopped at a limit. The hint now wraps and the panels move freely again.

## 0.3.1 (2026-11-07)

### Fixed
- **Cover Lines after uniting lines with several arcs**: united lines whose curves did not come out of the
  boolean in outline order (for example two arcs and two straight lines) failed with "Curve loop is not
  closed"; the curves are now chained end to end before the sheet is built. Lines that really do not close
  say so. A second closed loop inside the outline becomes a hole, whichever way it was drawn.

## 0.3.0 (2026-11-07)

The new user interface: a start page that asks what to simulate, circuit designs (linear networks) next to the
3D designs with a schematic editor, 3D layouts built from a schematic (3D designs included as blocks), PCB import
from Gerber and Excellon files with the stackup driving the geometry, and AI assistants (MCP) that reach all of it.

### Added
- **AI assistants (MCP) reach the newer features**: the patch antenna and hairpin filter assistants
  (`create_patch_antenna`, `create_hairpin_filter`), the choice of optimizer in `set_optimization` (Conjugate
  Gradient, Latin Hypercube + Nelder-Mead, Derivative Trust Region) and `apply_optimization` (as *Apply to
  Design*), derivative tuning (`compute_tuning`, `get_tuning`), circuit designs (`create_circuit`, `get_circuit`,
  `edit_circuit` with parts, wires, 3D design and Touchstone blocks, `run_simulation` and `get_results` on
  schematics, `render_image` draws the schematic, `circuit_layout` to the 3D layout and back,
  `import_3d_designs`), exports (`export`: Touchstone, STEP, Gerber, EMerge script), `import_pcb`, `set_stackup`,
  `manage_design` (copy, delete) and the examples (`list_examples`, `open_example`). Without a window, the
  tools keep working on the design used last.
- **3D designs in the 3D layout of a schematic**: *Create 3D Layout* and *Update 3D Layout* now build 3D design
  blocks in with their geometry instead of leaving them out. Each block is turned in steps of 90 degrees and
  moved so that the lines of the schematic attach exactly at its ports; the ports a line connects to are
  removed, a port that only a Power Port connects to stays a port of the layout (numbered and terminated like
  that Power Port). Objects, boundaries, mesh operations and design variables come along with the block name as
  prefix (EM1_W), the air region and open boundaries of the block are left out, the board and ground plane reach
  over the block. Works for blocks whose ports are vertical lumped or wave ports on the edge of the design.
- **3D designs from another project file** (circuit, Data › 3D Design › From Project File, or drag a `.hzn`
  file into the schematic): the 3D designs with ports of that project are copied into this one, with their
  project variables, materials and solved results, and placed as blocks.
- **Copy and paste in the schematic**: Ctrl+C / Ctrl+V (Edit menu, ribbon and right-click menu) copy the
  selected parts with their values, the wires between them and the selected wires. The copies land at the mouse
  pointer (else shifted), pasting again steps on, names and port numbers stay unique, and copied lines keep their
  substrate (it comes along into another circuit design). The clipboard works across circuit designs.
- **Loss power, efficiency and power balance of antennas** (#231): the power dissipated in lossy dielectrics,
  magnetic materials, conductors and on finite conductivity, impedance and lumped RLC boundaries (Ploss) is
  computed with the far field data, only for the lossy parts of the mesh. The radiation efficiency is now
  Prad / (Prad + Ploss): it does not depend on 1 − |S11|², which is inaccurate where the antenna is badly
  matched, and is exactly 1 for a lossless antenna. The Antenna Parameters show the Loss Power and the Power
  Balance (Prad + Ploss − Pacc) / Pin, with a warning above 2 %; both are also report quantities
  (`LossPower`, `PowerBalance`). Results solved before keep the efficiency Prad / Pacc.
- **Power balance convergence** (setup, off by default): *Use power balance convergence* with *Max power
  balance* and *Max delta efficiency* makes a pass converge only when the power is conserved and the
  efficiency stable, next to Delta S. The Convergence tab lists and plots both per pass.
- **3D Layout buttons** (circuit, Simulation › 3D Layout): *Create 3D Layout* makes a new layout. *Update 3D
  Layout* (schematic → 3D) rebuilds the layout from the schematic as it is now, with parts added, removed or
  exchanged, and shows it; its setups and reports stay, the variables of removed parts go. *Update Schematic*
  (3D → schematic) copies dimensions changed in the layout back, also trace sizes edited on the objects. A click
  takes the newest layout of the schematic, the drop-down chooses one.
- **Via to Ground** (circuit, Transmission Lines › Other): N round vias of diameter D in a row at the pitch P
  through the substrate to the ground plane. Inductance from the partial inductances of the vias and their images
  in the ground plane, mutual coupling between the vias included; skin-effect resistance of the barrels. The 3D
  layout draws the vias as cylinders just inside the end of the line. Against full-wave solves of a shorted
  18 mm microstrip line with one and with two 0.4 mm vias, the S11 phase agrees within 3 degrees rms
  (1 to 10 GHz).
- **Full-wave line model** (circuit, Transmission Lines › Line Model › *Full Wave*): microstrip lines and stubs
  and coplanar lines take their propagation constant and impedance from a full-wave solve of their cross-section
  (the port mode solver on the substrate and widths of the schematic, metal thickness included, in a shielded
  box) at eight frequencies up to the highest sweep frequency. The length is applied in the circuit, so changing
  a length needs no new solve; each cross-section is solved once (about 10 s) and cached next to the project
  results. The mode solver gives dispersion, impedance (power and current) and the dielectric loss; the conductor
  loss is added from the surface resistance. Junctions, coupled lines and open-end corrections keep their
  closed-form models.
- **Coplanar Line** (Transmission Lines › Other): coplanar waveguide with centre strip W and gaps S, optionally
  with a ground plane under the substrate (*Backed*). Closed form by conformal mapping with the thickness
  correction after Gupta and the dispersion after Frankel, or the full-wave line model. A 3D layout draws only
  its centre strip for now.
- **Import PCB (Gerber, Excellon)**: File > Import PCB (also Modeler, and *Import PCB* in the ribbon) reads
  the manufacturing files of a board: Gerber X2 and older RS-274X (apertures and aperture macros, arcs,
  regions with cut-ins, clear polarity, step and repeat, block apertures, deprecated parts), Excellon drill
  files (tool tables, zero formats, slots), the job file (.gbrjob) for the stackup, and zip archives or whole
  folders. Each file is recognised from its X2 attributes, the job file or the usual KiCad, Altium and Eagle
  file names, and can be changed in the dialog. The copper becomes sheets with finite conductivity (or solid
  copper, as the stackup says) on the copper layer coordinate systems, plated holes become copper cylinders
  between the layers they connect (also blind and buried), non-plated holes and the board outline with its
  cut-outs shape the substrate. A part of the board can be imported (Shift + drag in the preview).
  Everything follows the stackup variables. What is not simulated (solder mask, legend, paste) is not
  loaded and the import report names it. Covered polylines can now have holes (*Holes* property).
- **PCB stackup drives the geometry**: the stackup writes design variables per layer (`stk_<layer>_t`
  thickness, `stk_<layer>_z` bottom, `stk_<layer>_zs` copper sheet height, `stk_total`), a board coordinate
  system `stk_Board` and one coordinate system per copper layer to draw on. *Substrate...* in the stackup
  editor makes one box per dielectric layer and a fill box over each inner copper layer, so no air gap is
  left where the copper is; they live in the group "Stackup" and follow every later change of the stackup.
  Layers with their own εr / tan δ get a project material `stk_<layer>`. The `stk_` variables are shown
  read-only in Design Properties: they are changed in the stackup.
- **Constants & Functions in Design Properties**: a button in the variables dialog opens the list of what a
  value may use: constants (pi, c0, e0, u0), functions (sin, sqrt, if, ...), units and the other variables,
  with value and description and a search field. Double-click (or Insert) puts the entry at the cursor of
  the selected value; a function goes around selected text. The list stays open for further inserts.
- **Eigenmode Parameters report**: Results > Create Eigenmode Parameters Report > Data Table lists the
  eigenfrequencies and Q of an eigenmode solution, one row per mode (exportable as CSV, copy to clipboard).
- **Solve on a computer reached over SSH**: Tools > Options > Remote > Connection *SSH login* with `user@host`
  (or a host of `~/.ssh/config`) and an optional key file. Hertzon logs in, starts its remote service there if
  it does not run yet (installed Hertzon, or the solver image with Docker) and solves through an SSH tunnel:
  no pairing and no open port besides SSH. Pairing in the local network stays as it is. See docs/REMOTE.md.
- **Start page** (File > New and at program start): choose what to simulate, **3D FEM** or **Circuit**, with a
  symbol for each, then the solution type (Modal, Terminal, Eigenmode), the units and the project name. On the
  right: recent projects, the examples and the patch and hairpin templates. **Empty Project** keeps the old
  behaviour; **Show at startup** switches the page off at program start. Project > Insert Design shows the same
  choice, because a project can hold several designs, 3D and circuit designs mixed. The low-frequency solution
  types (electrostatic, DC conduction, magnetostatic, eddy current) and the transient and harmonic balance
  circuit analyses are shown greyed out as "not implemented yet".
- **Microstrip Tee** (Transmission Lines): the T junction of microstrip lines as a part of its own, with widths
  W1 and W2 of the main line and W3 of the branch, after Hammerstad's equivalent circuit (reference plane
  shifts, transformers and the junction susceptance). The lines attach at its edges. A 3D layout draws it as the
  junction area with the lines at its edges. Against a full-wave solve of a stub notch filter the circuit with
  the tee is within 0.4 % (an ideal node: 2 %).
- **Microstrip discontinuities**: Corner, Mitered Bend (50 %), Cross, Step and Gap besides the Tee, on the
  Transmission Lines tab (group Discontinuities), each with its 3D layout. **Automatic** (on by default) finds them
  where microstrip lines meet: two lines at a right angle get a corner, two in line with different widths a step,
  three a tee and four a cross, with the widths of the lines. A diamond marks each one, its tooltip names the model.
  A junction part placed by hand, or Automatic off, overrides it. The 3D layout uses the same junctions.
- **Line calculator** in the dialog of a microstrip line or stripline: Z0 and electrical length at a frequency give
  W and L (an open stub's end extension is subtracted), and the current Z0, effective permittivity and electrical
  length are shown while typing. The tooltip of a line shows the same at the middle of the sweep, and a selected
  part is edited in the Properties panel.
- **Schematic editing**: wires stay attached to a part that is dragged (with an elbow where a wire would become
  slanted; a pin that sat on a wire or on another pin gets a new wire), Escape always ends wire drawing and part
  placing and returns to Select, and Delete removes the selected parts and wires also when the focus is not on
  the schematic.
- **Schematic to 3D layout**: Simulation > *Create 3D Layout* in a circuit design builds a new 3D design from the
  schematic: the substrate with its ground plane, the microstrip traces end to end in the direction they have in
  the schematic (open and shorted stubs, coupled lines, corners and T junctions), R, L and C as Lumped RLC
  sheets in a gap of the trace or from the trace to ground, and the power ports as Lumped Ports on the board
  edge. Every dimension is a design variable named after its part (`MS1_W`, `MS1_L`, `Sub1_H`), with the sweep
  of the circuit. Ideal lines become microstrip of the same impedance and electrical length; parts without a
  layout (Touchstone and 3D blocks, attenuators, coaxial lines) are listed in the Message Manager.
  *Update from Layout* copies the tuned dimensions of such a 3D design back into the schematic.
- **Circuit designs** (linear network): a schematic editor in place of the 3D modeler, with its own ribbon
  (Desktop, Schematic, Lumped Elements, Transmission Lines, Data, Simulation, Results) instead of the 3D ribbon
  and a part library with search next to the schematic (drag a part in, or double-click and click to place; the
  part follows the mouse, R rotates, M mirrors). Parts: power ports (source with internal resistance, port
  number and impedance), ground, net labels; resistor, inductor, capacitor, series and parallel RLC, DC block,
  DC feed, attenuator; ideal lines and open or shorted stubs; microstrip lines and stubs (Hammerstad-Jensen,
  dispersion after Kirschning-Jansen, conductor and dielectric loss, open-end extension), coupled microstrip
  (even and odd mode), stripline and coaxial line, all on a substrate part; Touchstone files. A wire ends on a
  pin or another wire. Values are shown at each part and accept expressions with variables.
  **Drag a 3D design from the Project Manager into the schematic**: it becomes a block with one pin per port and
  a picture of the structure, and its solved S-parameters are used in the circuit (right-click > Update ports
  and picture after a change). Analyze solves the network at once over the sweep of the circuit (1 to 10 GHz by
  default) and writes the results like a 3D design, so the S-parameter reports, Touchstone export and Solution
  Data work the same way.
- **Design type in the project file**: every design stores its type (`"kind": "3d"` or `"circuit"`); files
  without it open as 3D designs.
- **Plot Mesh on the Auto Open region** (Mesh menu, or right-click *Auto Open* in the project tree): the
  mesh on the open boundary of the air box Auto Open builds, drawn see-through. That box is no model object,
  so it could not be picked for Plot Mesh before (#231).
- **Families for far field reports** (#221): Radiation Pattern, Antenna Parameters (plot and table) and the 3D
  Polar Plot offer *Families* like the S-parameter reports: one curve per variation of a parametric setup
  (Values... chooses the variable values shown), exported as drawn. The 3D Polar Plot shows one variation at
  a time, chosen under *Variation*. A new far field report of an unsolved nominal design opens on the
  families of a solved parametric setup.

### Changed
- **Circuit reports**: right-click on *Results* of a schematic offers only what a circuit produces: rectangular
  plot, Smith chart and data table of the port parameters. No field or near-field reports any more.
- **Ideal lines** (circuit, Transmission Lines): TLIN, TLOC and TLSC are in a group *Ideal (TEM)* of their own at
  the end of the page and are named *Ideal Open Stub* / *Ideal Short Stub*: no substrate, no via.
- The remote service no longer answers network discovery when it listens only on the loopback address.
- Solution Data of an eigenmode setup opens on the *Eigenmode Data* tab (eigenfrequencies and Q; a lossless
  mode shows Q as infinite instead of a huge number of either sign).

### Fixed
- **Mesh error after an optimization** ("The stored adaptive mesh does not fit the initial mesh"): the
  optimizer solved its evaluations with other sweeps switched on than the design, so the air box of Auto Open
  had another size and the mesh taken over by *Apply to Design* no longer fit. Evaluations now keep the sweeps
  of the design, and a stored mesh that does not fit restarts the adaptive passes with a warning instead of
  stopping the run. Switching on or lowering a sweep that enlarges the air box marks the setup outdated and
  says so. The patch antenna tool creates its sweep switched off.
- **Seam in the translucent 3D radiation pattern**: with anti-aliasing (SSAA) on, a sharp meridian line showed
  where front and back of the pattern swap order. Translucent surfaces are now blended order-independently.
- **First analysis after a restart or an update no longer waits about a minute at "Starting solver"**: on
  Windows the first solver process read EMerge and its libraries from disk while the virus scanner checked
  them ("import emerge" took about 50 s on a laptop, about 1 s afterwards). Since 0.2.6 the setup no longer
  runs the warm-up after every update, which had loaded them before. Hertzon now loads them once in a
  background process at low priority right after its window opens, so they are ready before the first
  Analyze. `HERTZON_NO_PRELOAD=1` switches it off.
- **RHCP and LHCP were swapped** (#220): the right-hand circular part of the far field (IEEE: the field turns
  from θ to φ with the thumb along the outgoing direction; (θ − jφ)/√2 with the time convention e^{jωt}) was
  shown as LHCP and the left-hand part as RHCP, in the gains, directivities, rE and the Antenna Parameters. The
  axial ratio and the total quantities did not change. The GPS L1 example was mirrored at the XZ plane so that
  it is right-hand circular as its name says (same S11).
- **Circuit and 3D layout agree at shorted ends**: a short stub or a microstrip line to ground now includes
  the inductance of the via that shorts it in the 3D layout (a wall of the line width through the substrate,
  about 0.14 nH for 1.1 mm on 0.508 mm). An ideal short stub is laid out shorter by the length the via adds.
  Against a full-wave solve of a circuit with two shorted stubs, the S11 phase error drops from about 25 to
  9 degrees rms (1 to 10 GHz).
- **Schematic to 3D layout: a line ending at ground was left open**: a microstrip line whose far end is
  connected to ground is now shorted there by a via, like a short stub. Before, the 3D layout had an open end
  where the circuit had a short, so the two results differed completely.
- The marker of an automatic junction is drawn where the wires of the lines meet, not at the pin of one line.
- **Update from within Hertzon no longer hangs on Windows**: the installer now starts only after Hertzon has
  exited, and it stops the Hertzon processes without a window that still use the installation (the MCP
  server of an AI app, the remote service, solver processes) before it replaces the files. A Python started
  through `.venv\Scripts\python.exe` runs as a second process outside the installation folder; it was not
  found and kept files of `.venv` in use, so the setup could not finish until the computer was restarted.
  The setup waits for a closing Hertzon instead of asking at once, stops background processes and repeats
  the package installation only when it fails, and keeps the previous log as `setup.prev.log`.
- **Radiated power above the accepted power** (#231): with Auto Open, the radiated power and the far field of
  an antenna were integrated on the mesh faces of the absorbing boundary, where the mesh is coarsest and the
  boundary reflects a little; lossless antennas showed a radiated power up to ~10 % above the accepted
  power. They are now integrated on a box of Gauss points close around the model (as for incident plane
  waves already). A lossless half-wave dipole: radiated / accepted power 1.016 before, 0.999 now. A Region
  object with a Radiation boundary still integrates on its faces.
- **Field plots of eigenmode solutions were empty**: the eigenmode solve saved no fields. Each mode is now
  stored as solution *LastAdaptive*, one frequency per mode; the field plot dialog lists them as
  "Mode 1: 4.576 GHz", ... and the plot text names the mode. An eigenmode has no amplitude of its own, so its
  values are relative (each mode is scaled to unit norm, phase 0 shows its strongest E field).

## 0.2.13 (2026-11-04)

### Added
- **Optimizer "Latin Hypercube + Nelder-Mead"** (Optimization > Add Optimization > Optimizer): solves a Latin
  hypercube sample of the variable ranges and the start design in parallel, then runs Nelder-Mead chains from
  the best distinct sample points side by side, each with its own evaluation budget. Needs no gradient and finds
  good designs far from the start values (antennas with several resonances, rough costs). Settings on the
  Nelder-Mead tab: sample designs, chains, evaluations per chain, initial simplex step, tolerance, random seed.

### Changed
- **Solver comparison shows the solver start separately**: the time before the first phase (starting the
  solver process) is its own segment in the chart and its own column in the table, and the fastest solver,
  the "Others" times and the comparison with the first solver leave it out. The first run of a benchmark loads
  the libraries from disk (18.3 s against 1.4 s for the second run in a test), which made the first solver
  look 46 % slower instead of 19 %.

### Fixed
- **Interpolating sweep**: the rational model of the solved frequencies now uses the fewest pole pairs that
  reproduce them, instead of a pole count from the number of samples. Smooth responses (waveguides, lines)
  no longer get surplus poles far off the band, which made the fit singular ("Ill Conditioned Matrix" warning)
  and let the model follow solver noise between the samples. Same number of solutions on the examples, equal or
  lower interpolation error.
- **Showcase H_TwoModeWaveguide**: the band is now 10.3 to 11.8 GHz. Above 11.95 GHz TE11 and TM11 propagate
  in the 22.86 x 15 mm guide as well, which the two-mode ports do not absorb.

## 0.2.12 (2026-11-03)

### Added
- **PCB stackup** (Modeler > PCB Stackup): the layer stack of a board, with copper and dielectric layers, thicknesses as expressions (also `1oz`), materials from the library or new ones, and for copper the
  choice between sheet and solid (with the material that fills the gaps between the traces). The editor shows
  the cross-section (schematic or true scale, with a z ruler) and the top view of the selected layer with
  rulers, the detected board size and a two-click measurement. Every value shows where it came from (file,
  assumed, template, suggestion, user). Suspicious values are marked in the table and the cross-section, with
  the reason as a tooltip and a suggestion on right-click: missing values, unit mix-ups (mm/µm, mil, ounces,
  loss tangent in percent), implausible values, layers in a wrong order. There is no list of problems and
  nothing is blocked; the sum of the layers is shown next to the stated board thickness. Matching materials are suggested by name or by εr and tan δ. Gerber job files (.gbrjob) are read
  with their stackup; what a job file lacks is filled with marked assumptions, legend and paste layers are not
  loaded (and the notes say so). Solder mask layers of a job file are shown in the cross-section, marked as
  not implemented yet, and are not simulated. Stackups can be saved and opened as `.hzstack` files.
- **Automatic tests**: the test suite runs on Linux for every pull request and every push to `dev` and `main`
  (`.github/workflows/tests.yml`).
- **CONTRIBUTING.md**: how to report problems, ask questions, set up a development environment, run the tests
  and open a pull request.

### Fixed
- Windows setup: works when the user name contains non-ASCII characters such as `ä` (the path of Python was
  read with the wrong code page and no `.venv` was created) (#195).

## 0.2.11 (2026-11-02)

### Fixed
- **Export Data with units like Ω** (e.g. re/im of Z(1,1)) failed on Windows with a "charmap" error and left an
  empty file. Report and matrix data are now written as UTF-8 (with a byte order mark, so spreadsheet programs
  show Ω and ° correctly), and a failed export leaves no empty or half-written file behind.
- **Export Data header**: every column name is quoted the same way, so `S(1,1)` no longer looks different from
  the others. Export Matrix Data quotes its names too; before, names like `re(S(1,1))` were split at the comma.
- **Thin straight cylinders look round again** in the 3D view: dipole arms, monopoles and coax inner conductors were
  drawn as octagons since 0.2.10. Only the display is affected; the solver mesh never was. Helices and swept
  pipes are unchanged.
- **Function *<none>* for complex quantities** (S, Y, Z, Gamma, Port Zo, propagation constant) drew the
  magnitude under the bare name, so it was not clear what was plotted. It is no longer offered for them; traces
  such as `S(1,1)` in existing projects are shown as `mag(S(1,1))`. The Smith chart is unchanged.
- **Windows update with Hertzon still running in the background**: the installer only checked the Hertzon
  window, so an MCP server started by an AI app or the remote server (`hertzon.remote serve`) could keep files
  of the Python environment open, and the installer then reported "The Python environment could not be set
  up". The setup now lists such processes and waits until they are closed (or stops them on request).
- The Windows setup writes its output to `setup.log` in the installation folder, and the installer's error
  message names that file, so a failed setup can be diagnosed after its window is closed.

## 0.2.10 (2026-11-01)

### Highlights
- **Tune with sliders, live**: compute the derivatives once, then move design variables with sliders and every
  open report (S-parameters, Smith chart, radiation pattern, antenna parameters) follows in real time. It works
  with Hertzon's own mesh deformation instead of remeshing, which suits optimization very well; more built on it is coming.
  (Introduced in 0.2.9.)
- **New optimizer, Derivative Trust Region**: minimizes the goals on the derivative tuning model and checks each
  step with one solve. The patch antenna wizard (Tools > Antenna Design > Rectangular Patch) starts from the
  textbook design formulas and is optimized after only 2-3 simulations.
- **Solving in the cloud**: Hertzon starts a cloud server, solves there and deletes it again. Tested with Hetzner
  Cloud; Amazon Web Services, Google Cloud and Microsoft Azure are implemented but untested, feedback welcome.
  Large servers and HPC clusters for studies are in progress.
- **Apply to Design keeps the solution**, and Solution Data lists every variation and optimization evaluation.
- **Wave ports with several modes** and **eigenmode setups** fixed.

### Added
- **Showcase project** brought up to date: Derivative Trust Region optimizations (goals on S-parameters, antenna parameters and output variables), output variables with S, Y, Z and VSWR, reports against a design variable, report axis settings, bandwidth and delta markers, SPARTA matrix solvers, ports-only setups, Edit Sources, Rotate / Sweep Around Axis in a coordinate system, and two new designs: a terminal differential pair (reference conductor, mixed-mode S-parameters) and a waveguide with two-mode wave ports (TE10 and TE01). The iris filter's first port has one mode again (the half model has no second mode, the solve failed) and the geometry zoo solves again (loft to an ellipse, a gap around the kept Subtract tool).
- **Tools > Antenna Design > Rectangular Patch** optimizes patch length and inset at the design frequency
  only, on the adaptive solution (no sweep is solved per evaluation), with the Derivative Trust Region
  instead of Conjugate Gradient (named PatchOpt). The dialog no longer asks for a bandwidth, a return loss
  over the band and the sweep span: they only served the band goal; the ±15 % sweep stays for looking at
  the resonance.
- **Solver image for cloud computers**: `ghcr.io/c8501024/hertzon-solver` (`:<version>`, `:dev`) holds the
  headless solver with the remote service and precompiled kernels; a Linux computer with Docker solves for
  the GUI without a Hertzon installation (`docker run ... -e HERTZON_TOKEN=...`, see docs/REMOTE.md). Built
  by `.github/workflows/solver-image.yml`.
- **Solving in the cloud (Hetzner Cloud)**: Tools > Options > Cloud with the project's API token; the first
  analysis creates a server (location and type with prices from the account), further ones use it, Hertzon
  deletes it when it closes and the server deletes itself when idle, hung or without a GUI (watchdog). The
  connection is an SSH tunnel with a host key known in advance. **Solve on** offers the cloud next to this
  computer and a remote computer. See docs/REMOTE.md.
- **Amazon Web Services, Google Cloud and Microsoft Azure are marked *(untested)***: only Hetzner Cloud has
  been tried with a real account; the Cloud tab warns to use the others at your own risk.
- **Solving in the cloud on Amazon Web Services**: Tools > Options > Cloud > Provider *Amazon Web Services*
  with the access key of an IAM user (policy in docs/REMOTE.md), region and instance type with vCPUs,
  physical cores, memory and on-demand price. Hertzon starts an Ubuntu instance in the default VPC that
  installs Docker and the solver image; the access key stays on this computer, the instance deletes itself
  by shutting down (terminate on shutdown). A sold-out zone is retried in the other zones of the region; the
  vCPU limit of new accounts gets a clear message.
- **Solving in the cloud on Google Cloud**: Provider *Google Cloud* with the JSON key of a service account
  (roles in docs/REMOTE.md), or, where the organisation forbids service account keys, with the gcloud login
  (`gcloud auth application-default login`; Hertzon finds its file and asks for the project ID); zone and machine type with vCPUs, cores and memory. Hertzon signs in with the key
  itself (no extra package), starts an Ubuntu instance that installs Docker and the solver image, reads its SSH
  host key through the API and tries the other zones of the region when a zone is full. The key (or the gcloud
  login) stays on this computer; the instance deletes itself with its own service account.
- **Solving in the cloud on Microsoft Azure**: Provider *Microsoft Azure* with a service principal (the JSON of
  `az ad sp create-for-rbac`, Contributor on the resource group `hertzon`) and the subscription ID; region and
  size with vCPUs, cores, memory and the pay-as-you-go price in EUR. Hertzon creates the network once per
  region and per server an address, a network card and an Ubuntu machine that installs Docker and the solver
  image; deleting the machine deletes the rest. The server deletes itself with the service principal.
- **S Parameter menu on the Equation page** (Fields Calculator, new Network group): lists S(i, j) for every
  port pair, with Y, Z and VSWR in submenus, from the solved data or the design's ports; a click inserts the
  term into the equation.
- **Optimizer "Derivative Trust Region"**: every round solves the design, computes its derivative tuning
  model and minimizes the goals on the model (milliseconds per evaluation) within a part of the tuning
  range; the step is checked with a solve, and the region grows or shrinks with the agreement. On the patch
  antenna (Lp, inset) from Lp = 31 mm, inset = 4 mm (dip at 2.275 GHz) to S11 ≤ −15 dB from 2.43 to 2.47 GHz:
  six solves and five tuning models, dip at 2.45 GHz with −34.9 dB. At most 6 variables. A tuning model that
  fails (for example out of memory) ends the run with the best design so far. See
  [docs/TUNING.md](docs/TUNING.md#optimize-with-the-tuning-model).

### Fixed
- **Wave ports with several modes** (modal solution) absorb every mode with its own propagation constant, as terminal ports already did. Before, all modes used the first mode's constant: in an empty 22.86 x 15 mm guide at 12 GHz, TE01 was reflected with |S22| = 0.34. Gamma and Zo of every mode row are now the mode's own (they showed the first mode's for all rows), which also corrects their de-embedding.
- **Eigenmode** setups solve again: the mesh is sized at the minimum frequency (the solve stopped with 'Frequency'), and the eigen search climbs from the minimum frequency until the wanted number of modes is found. A search below the first resonance returned only the static null space, so no modes were listed.
- A **wave port with more modes than its face carries** (for example two TE modes on a WR-90 port at 10 GHz) now stops with a message naming the port and the number of modes it has, instead of a division by zero in the S-parameters.
- **Optimization > Apply to Design** takes the solution of the applied evaluation over as the solution of
  the setup, without solving again: reports, Solution Data, field overlays and **Derivative Tuning** (on the
  evaluation's adaptive mesh) work on it as after an analysis. The best evaluation keeps its mesh and the
  fields at the adaptive frequency; the other evaluations keep S-parameters, passes and log. Before, the
  design had to be analyzed again.
- **Results > Solution Data** has a *Design Variation* list: next to the current design it shows every
  solved parametric variation and every optimization evaluation, with its passes (Convergence), Matrix
  Data, Profile and Mesh Statistics, without changing the design. While an optimization runs and the design
  has no solution of its own, it shows the evaluation being solved and follows its passes.
- **Tools > Options** opens at once. It used to wait for the check whether this computer's remote service
  runs (on Windows a refused connection to this computer alone takes about two seconds), for the host name
  lookup of the share addresses and for the scan of the installed SPARTA version. These now run in the
  background; their fields show "Checking ..." for a moment and the buttons that depend on them wait.
- A parallel frequency sweep with the matrix solver set to PARDISO warned for every frequency that
  the solver "cannot be used in MultiThreading as it does not release the GIL". The worker threads use
  PARDISO through the automatic choice anyway; the warning is gone and the results are unchanged.

## 0.2.9 (2026-10-31)

### Added
- **Solving on another computer (experimental).** For now only with another computer in the local
  network; a full solution, also for servers and cloud machines, is in progress. A computer in the local network with Hertzon installed runs the remote
  service, started in Tools > Options > Remote > Share this computer (optionally at every login) or with
  `hertzon-serve`. On the laptop, *Find in Network* in the same tab lists the shared computers and connects
  with the six-digit pairing code shown on them; *Solve on* in the status bar switches between this
  computer and the remote one. The solving computer's Progress window lists the analyses sent to it. *Analyze* then uploads the project and the
  setup's results folder, shows progress, adaptive passes and the log live, can abort, and mirrors the
  results folder back, so reports and field plots work as after a local solve. S-parameters and
  convergence are there as soon as the solver ends; large sweep field files follow in the background. Also
  for parametric and optimization runs. Several users can share one service; jobs run one after the other.
  See docs/REMOTE.md.
- **Derivative tuning with sliders.** Results > Tuning (also Optimization > Derivative Tuning and the right
  click on a sweep) computes, once, how the S-parameters of a sweep depend on chosen design variables, on
  the converged adaptive mesh of the setup. Then sliders in a dock panel move the variables and every open
  report on that solution follows live (rectangular plots, Smith charts, data tables and radiation
  patterns, with all their quantities, markers and exports): the tuned curve solid, labelled with the
  slider values, over the solved one dashed. *Apply to Design* sets the variables to the slider values. The
  mesh is morphed instead of remeshed (the nodes follow the faces that move), the derivatives of the FEM
  matrix come from assemblies on slightly morphed meshes, and one factorization per frequency gives the
  solution and its derivatives, which span a small reduced model. Resonances therefore shift with the
  sliders instead of being smeared. At the solved values the response is exactly the solved one; on a
  microstrip stub the notch moved 0.3 GHz per millimetre of stub length, within 0.01 of exact solves on
  the morphed mesh over +-2 mm. Each slider is limited to the range in which no tetrahedron shrinks below
  30 % of its volume. Plane faces may change shape, curved faces may move. Not yet for terminal designs.
  - A setup without a sweep is tuned at its solution frequency.
  - Disabled sweeps are greyed out in the tuning panel, and Compute Derivatives asks to analyze first when
    the chosen sweep has no solution yet (its tuned curves could not be shown in any report).
  - An open report offers the variables of a new tuning model on its X axis at once (no new report needed).
  - Documentation: [docs/TUNING.md](docs/TUNING.md) explains the workflow, the method, the accuracy and the
    limits; tutorial section 10 tunes the patch length and inset of the patch antenna.
  - Faces may slide along plane parts of the outer boundary, and lumped ports and lumped RLC elements
    stretch with the mesh (width, height, integration lines and excitation follow), so a substrate height
    can be tuned with a lumped port across it. Wave ports stay in place.
  - An analyzed interpolating sweep is tuned at the frequencies it solved, and the tuned curve is
    interpolated over the sweep frequencies the same way, instead of at a fixed number of points.
  - Computing the derivatives of a band is faster: one reduced basis serves all frequencies, the volume
    matrices are assembled once, and only a few frequencies are factorized (chosen where the residual is
    largest); every other frequency is solved in that basis. Patch antenna, two variables, 51
    frequencies: 85 s instead of 204 s, the same response within 3e-6.
  - The sliders move smoothly: a band model is evaluated directly at the sweep frequencies (the volume
    part exactly, only the boundary terms interpolated) instead of fitting the tuned curve at every
    move, and all frequencies are solved in one batch.
  - Radiation patterns follow the sliders (gain, realized gain, directivity ... at the report frequency):
    the model keeps the fields of its basis on the far field surface, so a slider move only sums their
    far fields; at the solved design it reproduces the solved far field exactly.
  - Antenna Parameters reports and tables follow the sliders too (peak realized gain, radiation
    efficiency ... over the sweep frequencies of a sweep with saved fields). The far fields of the basis are
    computed once per frequency, with progress; after that a slider move takes a fraction of a second.
  - Patterns and antenna parameters also follow the sliders for a setup without a sweep (or a sweep
    without a band model): every frequency keeps the far field basis of its own reduced model. Earlier
    such tuning models had no far field, so these reports did not change. A pattern or antenna report on
    another solution of the tuned setup (e.g. LastAdaptive while a sweep is tuned) follows too, and the
    3D polar plot shows the tuned pattern. When a report cannot show a tuned curve, its info line says why
    (no far field in the model, or a frequency the model does not have).
  - Plot against a design variable: Rectangular plots and data tables of a solution with a tuning model
    have an *X axis* choice, Frequency or one of the tuned variables over its tuning range at one frequency
    (*At*), with the other variables at their slider values. Dashed line: the solved value, solid line: the
    slider value, shaded: the outer part of the range with lower accuracy. Works without the slider panel
    open, from the stored tuning model.
    Antenna Parameters reports and tables have it too (e.g. peak realized gain over the patch length).
- **Goal preview in Setup Optimization.** The Goals tab draws every goal as a mask over the current
  solution (each calculation as a curve, each goal as a line over its range in the colour of its
  calculation, the forbidden side shaded) and shows its margin in a new Margin column: positive = reserve
  (green), negative = violated (red). It follows the table while you edit.
- **Antenna parameters as optimization goals.** A goal can use PeakRealizedGain, PeakGain,
  RadiationEfficiency, FrontToBackRatio and the other antenna parameters (dB() is 10 log10 for gains),
  directly or through an output variable. They are evaluated over the frequencies with saved fields:
  LastAdaptive, or a sweep with Save fields on; the first far field setup gives the directions. Without
  saved fields the goal says what to turn on, and an optimization with antenna goals checks this before
  it starts.
- **Result files described**: [docs/RESULT_FILES.md](docs/RESULT_FILES.md) explains the per-tetrahedron
  layout of `fields_*.npz`, the far field files and their sampling, the states in `status.json`, and that
  gain, directivity and realized gain are linear ratios (`dB(...)` gives dBi). The files carry this too:
  `fields_*.npz` has a `layout` entry, `farfield_*.npz` a `sampling` entry with the angular grid.

- **Solver Comparison with parallel frequencies.** Tools > Solver Benchmark > Solver Comparison can also
  solve the sweeps with 2, 4, ... frequencies at a time, for every checked solver, on the reference's final
  mesh (as the Core Scaling tab does for one solver). The table and the chart show each run, and the advice
  names the fastest combination of solver and parallel frequencies. A run that solved fewer frequencies at
  a time than asked (SPARTA solves them one after another for now, or the memory allowed fewer) says so in
  the Note column.

### Fixed
- **Solver Comparison on the same mesh was unfair to the other solvers**: the reference solver's sweep time
  came from its full run, the others' from a fresh process that only solved the sweep and paid the solver
  start (for SPARTA on the GPU the device start and its analysis) inside the sweep. Now every solver,
  the reference too, solves the sweeps there in a fresh process. SPARTA on the GPU starts the GPU while the
  boundaries are set up, with the time in the log and in the Note column; it is still part of every
  analysis and of the times. New columns show the direct and reduced solutions of each sweep: an
  interpolating sweep solves directly only where its reduced basis is not accurate enough, so single
  precision can make it solve more frequencies, which the advice now points out.
- **Mesh operations that miss their target** now say so: Length Based On Edges with only objects or faces
  assigned (no edges) warns in the solver log and in Validation Check instead of "no edges could be
  located"; an operation whose objects are not part of the solve, or whose selection is empty, is reported
  as not applied (it was logged as applied). Objects of a boundary or excitation that are not part of the
  solve warn like missing faces.
- **NaN in the error estimate** no longer ends the analysis after a pass: the tetrahedra concerned are named
  with their material and left out of that refinement; if no tetrahedron has a finite error, the adaptive
  analysis stops with the pass it has.
- **A killed or crashed solve no longer stays "running"**: `status.json` records the solver process, and a
  run whose process is gone shows as aborted (in the project tree, the solution data and over MCP).

## 0.2.8 (2026-10-30)

### Fixed
- **Far field with a PML drawn by hand**: PML assigned on the faces of an air box gave no far field ("Far
  field requested but no radiation/PML boundary present"). The faces under the PML are now the far-field
  surface, as with Auto Open.
- **Slow display of thin wires**: the display mesh of a thin wire, a bondwire or the inner conductor of a
  coax followed its small radius along the whole length (a monopole wire had 53 000 triangles, opening such
  a design took seconds). Thin tubes now get the coarser display sizing of swept pipes; other cylinders keep
  their round outline.
- **Showcase project**: the coax-fed monopole has its inner conductor, 50 ohm, an annular port and a far
  field with its PML.

## 0.2.7 (2026-10-30)

### Added
- **SPARTA as matrix solver.** A setup's *Matrix solver* (and the default in Tools > Options) now offers
  *SPARTA (GPU)* and *SPARTA (CPU)*: the sparse direct solver of EMerge's author, which factors the matrix on
  the graphics card (Metal on Apple silicon, Vulkan on AMD and NVIDIA under Windows and Linux, single
  precision) or on the processor (double precision). SPARTA is optional (AGPL-3.0): *Install SPARTA* in
  Tools > Options > HPC and Analysis installs its release wheel into Hertzon's Python environment. Without a
  usable GPU, SPARTA (GPU) factorizes on the CPU and says so in the log; periodic cells use its LU, as their
  matrix is not symmetric. SPARTA's CPU solver uses MKL (installed with PARDISO) instead of its OpenBLAS,
  which crashed the solver with 64 threads, and keeps its symbolic analysis for all frequencies of the sweeps
  on the final mesh (it was repeated for every batch of an interpolating sweep). With SPARTA the frequencies of a sweep are solved one after another, and the Fast
  sweep keeps PARDISO. *PARDISO + SPARTA sweep (CPU/GPU)* solves the adaptive passes with PARDISO (every pass
  is a new mesh, where SPARTA's analysis is slow) and the sweeps on the final mesh with SPARTA.
- **Solver comparison in the benchmark**: `python -m hertzon.solver.benchmark ... --solvers "PARDISO,SPARTA (CPU)"`
  solves the setup with each solver and then the sweeps of every further solver on the first solver's final
  mesh, with the sweep time and the largest S-parameter difference to the first solver. In Tools > Solver
  Benchmark this is the *Solver Comparison* tab: check the solvers (PARDISO, SPARTA (CPU) and SPARTA (GPU)
  by default), solve with all cores, and compare the time per phase, the sweeps on the same mesh, the peak
  memory and the S-parameter difference; a run that could not use its solver (SPARTA not installed, no
  usable GPU) is marked. *Make Fastest the Default Solver* sets the default for new setups.
- **Rename a report** (#130): right click a report in the project tree > Rename... gives the report and its
  open tab a new name; a name that another report already has is refused.

### Fixed
- **First click on an object no longer hangs for seconds.** The Properties of the clicked object list every
  material, and the first time this read the EMerge material library, whose import (with scipy) took several
  seconds on a cold start. The library is now read in the background as soon as the window is open.
- **3D polar plot** (#129) no longer shows the *Constant* and *Value (deg)* fields of the 2D radiation
  pattern cut; the 3D plot shows the whole sphere, and the fields had no effect on it.
- **Port Zo over a sweep** (#125): the Zo of a TEM port is the same at every frequency up to rounding
  (1e-12 ohm), and a report of it alone autoscaled onto those last digits, so the flat line looked like
  random data. A curve that is constant up to rounding is now drawn in a range of +-1 % around its value,
  without an axis offset; set Y min/max in the report to choose another range.
- **Export Data and Copy Data of a report** (#136) write the curves as the report draws them: the x values
  in the units of the axis (GHz, the angle of a far-field cut in deg, the distance of a near-field line), one
  x column per curve when the curves have different x values, and quoted column names. Far-field cuts and
  sweeps with fields gave an empty file or none; a failed export now says why in the report's info line. A
  complex trace without a function (`S(1,1)`, `Zo(1)`) is drawn and exported as its magnitude, not its real
  part.
- **Curved elements next to a radiation boundary or lumped port.** A curved surface that touched a radiation
  boundary, a lumped port or an impedance face was meshed flat, and so was every curved surface connected to
  it: a cone or post standing on the air box lost all its curved elements (the mesh plot showed the facets).
  Now only the edges on such a face stay straight; only a wave port still keeps the curved surfaces connected
  to it flat. (EMerge `78a7003`, FennisRobert/EMerge#91.)

## 0.2.6 (2026-10-28)

### Fixed
- **Update without "Set up the Python environment"**: when that component of the installer was switched off
  for an update (or failed), the new program ran on the packages of the old version (for example the previous EMerge)
  and showed "First start detected" until its first solve, because the setup never compiled the kernels.
  The installer now marks the Python environment as outdated, so Hertzon.exe updates it and compiles the
  kernels at the next start, as the installer's message already promised.
- **Solver kernels are compiled again only when they change**: a new EMerge (also another build with the same
  version number), numba, Python or a change of Hertzon's own kernels. An update that keeps all of them no
  longer runs the warm-up in the setup and shows no "First start detected" note; Hertzon's own few kernels
  are compiled quickly during the first solve.
- **Vector values in reports**: an equation that is a vector value, e.g. the integral `int_surf(Patch, E × H)`,
  was offered nowhere. Fields reports now list its magnitude and components (`mag(Spp)`, `x(Spp)`, ...),
  and Add to Report on the equation makes a Fields report of its magnitude. The calculator says that an
  integral is a value, not a field plot, and that the integrand without the integral is the field to plot.

## 0.2.5 (2026-10-27)

### Added
- **Periodic unit cells and Floquet ports** are now solved. Primary / Secondary boundaries tie every
  Secondary face to the Primary face it is a translated copy of (one lattice vector away) and make the model
  a unit cell of an infinite array. The phase between them comes from the new *Scan angle theta / phi* of the
  Secondary boundary, or from the phase delay (*Phase delay: Input Phase Delay*), which is converted to the
  scan angles at the solution frequency. Floquet ports on faces normal to z excite and absorb the plane
  waves TE00 and, with two modes, TM00 in the scan direction; S-parameters have one row per mode
  (Matrix Data lists them as `FP1:TE00`, `FP1:TM00`, ...). Checked against the exact transmission through a
  dielectric slab at normal and oblique incidence. Limits: higher Floquet modes, a Floquet port in a
  dielectric, and TM00 at oblique incidence (absorbed with the TE00 propagation constant) are not available.
  Periodic models are solved with PARDISO (EMerge `9ef0053` solves the non-symmetric system of a periodic
  cell correctly); with an EMerge whose PARDISO interface solves the transposed system Hertzon falls back to
  SuperLU.
- **Example `examples/FSS_UnitCell.hzn`** (File > Open Example): a cross dipole frequency selective surface
  as a periodic unit cell with Floquet ports below and above. The showcase's unit cell design is solved now.
- **Terminal solution**: a design of solution type Terminal is now solved as terminals instead of modes.
  Each lumped port is one terminal; a wave port gets one terminal per signal conductor touching its face,
  with the largest conductor (or the one named in the port's new *Reference conductor*, Terminals tab) as
  reference. The terminal S-parameters refer to 50 ohm, or to the renormalization impedance when
  Renormalize is on. The solver log names the terminals of every port. A wave port with one signal
  conductor gives exactly the renormalized result of the modal port. A wave port with several signal
  conductors absorbs each of its modes with the mode's own propagation constant, so the even and odd mode of
  coupled lines (differential microstrip pairs) leave the model without spurious reflection.
- **Differential pairs** (Simulation > Excitations > Diff. Pairs, or right click Excitations): pairs of
  terminals with the reference impedances of the differential and common mode (default twice and half the
  terminal reference). Reports offer the mixed-mode quantities `S(Diff1,Diff1)`, `S(Diff2,Diff1)`,
  `S(Comm1,Diff1)`, `Z(...)`, `Y(...)` and `VSWR(Diff1)` next to the single-ended ones, also in output
  variables, optimization goals and parametric calculations. Changing the pairs needs no new solve.
- **Port impedance and propagation constant as report quantities**: `Zo(i)` (ohm, per port or terminal) and
  `Gamma(i)` (1/m, per port mode; `re(Gamma(1))` is the attenuation, `im(Gamma(1))` the phase constant),
  categories *Port Zo* and *Propagation Constant*. Stored over frequency for every new solution.
- **Port Field Display**: right click a wave port > Port Field Display: Mode k shows the mode field on the
  port face (magnitude and arrows) with its Zo and Gamma; Hide Port Field removes it.
- **Example `examples/DifferentialPair.hzn`** (File > Open Example): a 100 ohm edge-coupled microstrip pair
  with the terminal solution, differential pairs and reports of the mixed-mode S-parameters, the line
  impedances and the propagation constants; tutorial section 9 walks through it.
- **Named rows of S**: with terminals or ports of several modes, the report quantities name the rows,
  `S(P1_TraceP,P1_TraceN)` for terminals and `S(P1_M1,P1_M2)` for port modes (Floquet ports
  `S(FP1_TE00,FP1_TM00)`); the numbers keep working. The report dialog and the data table list which
  terminal, port or mode each number is.
- **Edit Sources per terminal**: a terminal design with a port of several terminals stores its fields per
  terminal (1 W incident on the terminal, the others terminated in their reference impedance), and Edit
  Sources lists the terminals. A differential pair is driven with 0.5 W at 0° and 180° on its two terminals,
  so field plots, animations and far fields show the differential or the common mode.
- **Solve ports only** (setup option): solves only the port modes of the wave ports at the solution and
  sweep frequencies (Zo, Gamma, port fields) without the 3D solution, to check ports quickly.

### Fixed
- Hertzon now requires gmsh 4.15 or newer. With gmsh 4.13 or 4.14 one failed mesh generation (for example
  on faces of an imported CAD model) left every later display and solver mesh of the session empty, so
  ports and boundaries of the next model had no faces.
- **Field plots of the Poynting vector** no longer turn with the plot phase. `S = 1/2 E x H*` is a time
  average; the plot showed `Re{S e^(j phase)}`, so at other phases and in phase animations the arrows showed
  the reactive power, and a real expression such as `re(S)` reversed its direction every half period. Real
  expressions and expressions with `S` now show the same picture at every phase: the real part of `S`, the
  active power flow.
- **First click in the 3D view no longer hangs.** Right after the start, the first hover or click in the 3D
  view stalled while the graphics driver built the shaders of the highlight styles (half transparent faces,
  wide lines, vertex spheres). They are now drawn once, unseen, when the window opens.
- **Rotate, Sweep Around Axis and Duplicate Around Axis** now use the working coordinate system (for example
  an object or face coordinate system) instead of always the global one. The dialogs have a *Coordinate
  system* field, preset to the working CS; Axis and Center are given in it.
- Terminal solution, wave port with several signal conductors and mode type Auto: the port only accepted
  TEM modes, and on coupled microstrip the odd quasi-TEM mode (a small axial field at high frequency) was
  rejected, so the solve stopped with a division by zero. Auto now accepts every mode type; the log no
  longer reports the missing conductor pair of such ports, whose impedances come from the terminals.
- Wave ports with several modes: EMerge added the modes of a repeated modal analysis at one frequency to the
  modes it already had (a sweep analyses its mean frequency and then every frequency), so a port with
  several modes could mix the modes of two analyses. Hertzon now solves the modes of such ports once per
  solve, and EMerge replaces the modes of a repeated analysis (EMerge `debe7ba`).
- Wave ports with several modes of the same propagation constant (several conductors in one homogeneous
  dielectric): EMerge returned these modes in any basis, often two almost equal modes, so the port could not
  represent all fields and the S-parameters of a lossless model were not lossless (|S^H S − I| up to 0.54 on
  two wires in a box). EMerge `debe7ba` makes them real and orthogonal; the same model now gives 1e-6.

## 0.2.4 (2026-10-26)

### Added
- **Showcase project** `examples/Showcase_AllFeatures.hzn` (built by `examples/make_showcase.py`): one
  project with six designs that uses nearly every modelling, setup and post-processing feature, for testing
  the GUI, scripts and the MCP server against a single rich file.
- **Update dialog**: when a new Hertzon version is out, a small dialog after the start shows its version and
  the release notes of every version since the installed one, with **Install**, **Skip this version** and
  **Later**. Install downloads the installer from the release (checksum checked), asks to save open changes,
  closes Hertzon and starts the installer; settings and the Python environment are kept. Because new
  versions come out often, the dialog comes up by itself at most once every 7 days; in between the status
  bar says "Hertzon X is available: Update to X..." and opens the dialog on a click. Skip this version asks again
  only for a newer version, Later after the 7 days. The dialog does not block the start or the
  work, and nothing is installed without a click on Install. Without the Windows installer (Linux, pip or a
  source checkout) the button is **Download** and opens the release page. **Help > Check for Updates...**
  checks on request. The check at start can still be switched off in Tools > Options > General, and the
  environment variable `HERTZON_NO_UPDATE_CHECK=1` switches off both for managed or offline computers.
- **Fields Calculator** (Calculator in the Results ribbon): an Equations tab next to the 3D Modeler for
  equations of the stored fields. An equation is typed with its name in front (`P_in = flux(Port1, re(S))`)
  and saved under that name. The tab only defines equations and shows their type (scalar or vector, field
  or value) and unit; saved equations are used in Plot Fields (fields) and in reports (values). While the
  tab is open the ribbon has an Equation page with fields, symbols, fractions, roots,
  integrals, large operators, brackets, functions and the library. The formula is typed into a typeset
  formula editor as in a desktop office program: a command after a backslash turns into its symbol with
  Space (`\times` gives ×, `\curl` gives ∇×, `\iint` a surface integral). Text shows the same formula as one
  line of text with units, which is also what is saved. An integral or another operation over a geometry
  switches to the 3D Modeler and asks for the face, object or line, then comes back with it
  below the sign. Examples:
  `flux(Port1, re(S))`, `int_line(Radial, E)`, `max(Dielectric, |E|)` or
  `int_vol(Dielectric, 0.5*omega*eps0*eps_r*tand*|E|^2)`. Each equation shows its type and unit and a typeset
  formula while you type; errors are underlined where they are. Integrals over lines,
  faces and volumes of model and non-model objects, cut planes (`cut_xy(10mm)`), points, components in
  cylindrical and spherical coordinate systems, curl, divergence and gradient. Values are computed on the
  solver's elements with their quadrature, curved elements included. Equations and user functions are saved
  with the design and listed in the project tree under Equations (open, plot, add to a report, rename,
  delete, and export to or import from a file for other designs); a library has power, loss, energy, Q, voltage and current. A named field can be
  plotted like E or H (Plot Fields > Quantity). A value computed from the fields is shown over frequency in a
  Fields report (Results > Create Fields Report). Equations can also use the network data, `S(2,1)`, `Y(1,1)`,
  `Z(1,1)` and `VSWR(1)`, for example `RL = -dB(S(1,1))`; an equation of these alone needs no fields and is
  shown in the solution data reports under the category Equations, at every frequency of the solution.
- **Volume field plots**: Plot on "(selection, inside solids)" (or "Inside the selected solids" in the plot
  attributes) shows a scalar field through a solid such as a substrate as coloured dots instead of on its
  surface; vectors keep their arrows inside solids. Works for the built-in quantities and for named
  equations of the Fields Calculator.
- **Plot Fields with equations, also without a selection**: the Plot Fields menu (right click in the 3D view,
  More in the Results ribbon) has an Equations entry with the field equations of the Fields Calculator and
  New Equation. A right click on empty space in the 3D view offers Plot Fields too; without a selected object
  the field is plotted on a cut plane.

- **AI assistants (MCP) cover the new features**: `get_geometry(include_edges=true)` lists the edges and
  vertices with the indices of Fillet and Chamfer (`render_image` can label them), so an assistant can round
  or cut single corners. New tools: `set_equation` (equations and functions of the Fields Calculator, import
  and export), `set_report` (all report kinds, also Fields reports), `set_field_plot` (on objects, faces or a
  cut plane), `set_coordinate_system` (new objects are made in the working coordinate system, as in the
  window), `set_parametric` and `set_optimization`; `run_simulation`, `get_status`, `abort_simulation` and
  `get_results` take `parametric=` or `optimization=`. `get_project` lists all of these and `delete` removes
  them. Equations are evaluated in the window, in field plots and reports.

### Changed
- **Tutorial: equations** (section 8): the return loss from the S-parameters, the power through both ports
  of the waveguide as flux integrals (checked against the S-parameters), the power flow along the guide as
  a field plot, and the library. `examples/WaveguidePost.hzn` has these equations, the reports `Return Loss`
  and `Port Powers` and the field plot `Sy_Cut`. The README, the feature overview and the tutorial basics
  also describe the Fields Calculator, Fillet and Chamfer at vertices and the update dialog.
- **Chamfer of a sheet at its vertices**: like Fillet, a sheet (for example a patch) is now chamfered by
  selecting its corner vertices (press V, also in the context menu); each selected corner is cut off by the
  distance. Solids are still chamfered along their edges.
- **Equation library**: right click on Equations → **Open Library...** opens a window with the ready-made
  equations and functions; tick one or more (or a whole group) and import them into the design at once.
  It replaces the From Library submenu.
- **Surface resistance in the ribbon**: Function → Rₛ inserts `rs(σ)`, the surface resistance of a good
  conductor (√(ωμ₀/2σ), in Ω), e.g. for conductor losses.
- **Units on the plot axes**: the y axis of reports shows the unit of the traces (`[dB]`, `[Ω]`, `[W]`, the
  unit of an equation), with the trace name when there is only one; the radial axis of a polar radiation
  pattern shows its values with the unit (`-10 dB`). Data tables, the CSV export and the colour bar of the
  3D polar plot name the unit too. A colour bar of a dimensionless field no longer shows empty brackets.
- **Field plots on a selection: pick in the 3D view**: Plot on "(selection)" or "(selection, inside solids)"
  with nothing selected no longer makes an empty plot. After OK a box over the 3D view says what to pick
  (faces or objects, or the solids), shows what is selected and plots it with Plot. The same for Modify Plot
  and for Plot Mesh without a selection. The cut position is only shown for cut planes.
- **Fillet of a sheet at its vertices**: a sheet (for example a patch) is now filleted by selecting its corner
  vertices (press V) instead of edges; each selected vertex gets one fillet with the radius. Projects that
  filleted a sheet by its edges in 0.2.3 build as before.
- **Benchmarks**: the Solver Benchmark re-run on the 32-core workstation with 0.2.3 and hzAURA, compared with
  the runs of 19 October (patch antenna 2.5 to 3.7 times faster with the same result, microstrip 1.4 to 1.6
  times), and the hairpin filter added (docs/BENCHMARKS.md). The raw results of both are in
  examples/benchmark/scaling/results.

### Fixed
- **Fillet and chamfer on an object in a relative coordinate system** failed with "Could not compute
  fillet": placing the object in its coordinate system turned its planes and cylinders into general
  surfaces. It is now rotated and moved, so the surfaces stay exact.
- Validation Check no longer reports a **Length Based On Edges** mesh operation as "has no assignment" (an
  error that blocked the analysis): its edges count as its assignment.
- **Wave port on a metal face found no modes**: a wave port on a face of a PEC solid, for example the
  bottom of a coax bore in a metal body, failed with "ModalPort could find no modes" (and "k=-2 must be
  greater than 0"), because the metal also zeroed the field on the port face. Such a solid now backs the
  port: no field inside and PEC on its surface, with the port face left free. The log says which object
  backs which port.
- **Unit dB of equations**: an equation of a level in decibels such as `RL = -dB(S(1,1))` showed the unit 1 in
  the Equations tab while the report axis said dB. The Equations tab, values, report axes, data tables and
  colour bars now show dB, also for sums and multiples of levels (`RL + 3`, `2*RL`).
- **Solutions shown as outdated**: the solutions of projects solved with 0.2.3 or earlier were shown as
  outdated (and an analysis started the adaptive passes again from the initial mesh), and saving an equation
  of the Fields Calculator did the same to a current solution. Equations are post-processing and no longer
  count as a change of the model.
- **Coarse cylinders next to a helix**: a helix wire (or another swept pipe) in the model made every
  cylinder, sphere and round hole in the 3D view coarse (8 segments per turn), also in objects not touching
  the helix. The coarser display sizing now applies only to the pipe surface itself.
- **Solve failed with a KeyError after a helix wire**: the round profile that a helix wire or a Sweep
  Along Path is swept from stayed in the model as a loose sheet, and meshing stopped with
  `KeyError: (n1, n2, n3)`. The profile is removed after the sweep.
- **Field plots of a changed equation**: saving an equation (or a function it uses) draws its field plots
  on screen again with the new formula; before, they kept the old field until cleared and plotted again.
  An equation changed from a field to a value deletes its field plots.
- **Square root in the formula editor**: `\sqrt(...)` and `sqrt(...)` typed with parentheses (or `sqrt`
  alone) become the root sign over the argument; before, `\sqrt(...)` stayed as text with parentheses.
- **Numbers with units in the formula editor**: `5.8·10⁷ S/m`, `5.8e7 S/m` or a unit as a fraction after a
  number are read as one number with its unit; before, the unit came out as unknown names and the formula
  showed an error.
- **Selection rectangle left in the 3D view**: when the mouse release of a box selection did not reach the
  3D view (for example after switching tabs), the rectangle stayed on screen. It now goes with the next move
  or click in the view.
- **Slow update with the Windows installer**: installing a new version over an existing one hung for minutes
  after copying the files, because the installer took the size for Settings > Apps by walking the whole
  folder, including the existing Python environment; it now takes the size from the installer itself.
- **Report tabs push the window off screen**: opening a report (for example an XY plot) raised the main
  window's minimum height to the full height of the trace editor, so on a 1080p screen with display scaling
  a maximized window reached below the screen and the status bar with the coordinates was cut off; after
  maximizing again the panels could be squeezed. The trace editor on the left of a report now scrolls when
  the window is low.
- **Analyze a single sweep and continue an adaptive run with hzAURA**: the adaptive mesh refined with hzAURA
  was not stored with the refinement state, so analyzing only a sweep stopped with "No adaptive solution to
  reuse", and an interrupted run started again from the initial mesh. The mesh is now stored and rebuilt
  from it; this also makes the parallel sweep runs of the Solver Benchmark work again.

## 0.2.3 (2026-10-25)

### Changed
- **Examples on the current features**: all examples use hzAURA refinement and curved elements and are
  saved in the current file format. New in the examples: field plots on cut planes (waveguide post, coax,
  dipole, sphere, patch), a half dipole with a Perfect H symmetry plane next to the full one, a microstrip
  line with a grouped 0603 chip capacitor (Lumped RLC) as a DC block, a dipole sweep with saved fields for
  animations, 3D gain plots, and reports for impedance, gain cuts, antenna parameters and bistatic and
  monostatic RCS in dBsm. Files saved by 0.2.2 and earlier still open as before.
- **Tutorial**: new steps for cut planes, field animations and GIF export, a half model with a symmetry
  plane (3.6) and a chip capacitor on a microstrip line (7); screenshots and numbers from the current
  version.
- **Solver Benchmark**: the three projects of Tools > Solver Benchmark use hzAURA; the mesher comparison
  projects have an hzAURA variant next to each Local (Delaunay) one.

### Fixed
- **Fillet on sheets**: a fillet on a sheet (for example the patch of a patch antenna) made the whole object
  disappear, because the fillet only worked on solids. On a flat sheet it now rounds the corners at both ends
  of each selected edge. When a fillet or chamfer cannot be applied (for example a radius larger than the
  adjacent edges allow), the object stays unchanged and a message says why.

## 0.2.2 (2026-10-25)

### Changed
- **AURA refinement keeps curved surfaces exact (hzAURA)**: EMerge `55ebd4d`. Where a new node on a curved
  face or edge cannot be moved onto the CAD geometry by bisection, it is put there anyway and the elements
  around it are re-meshed as a constrained Delaunay cavity, instead of leaving the node closer to the chord
  (a dent). Faces that are neither spheres, cylinders nor planes are followed by a bicubic interpolation of
  their CAD parametrisation: on a lofted free-form body new surface nodes stay within 0.14 mm of the face
  (was 1.4 mm). AURA's refinement time is unchanged. The setting is now called **hzAURA (EMerge)**; projects
  and scripts with "AURA (EMerge)" keep working and keep their solutions.
- **More accurate RCS of scattering problems**: with an incident plane wave, Auto Open now leaves one
  wavelength of air around the objects (was half a wavelength), and the far field is integrated with Gauss
  points over a box λ/8 around the scatterers instead of over mesh faces halfway to the boundary. For the
  250 mm PEC sphere at 1 GHz the error of the bistatic RCS against the exact solution drops from 0.6 dB to
  about 0.4 dB (monostatic from +1.4 dB to +0.2 dB), with fewer tetrahedra (26k instead of 38k). A padding
  set in the design is used as before.

## 0.2.1 (2026-10-25)

### Added
- **Update hint**: at start Hertzon asks GitHub in the background for the newest release. When it is newer
  than the running version, the Message Manager and the status bar say "Hertzon X is available" with a link
  to the release page. The start does not wait for it, and without network nothing is shown. Switch it off in
  Tools > Options > General (or with the environment variable `HERTZON_NO_UPDATE_CHECK=1`).
- **File > Open Example**: lists the example projects shipped with Hertzon (patch antenna, hairpin filter,
  waveguide post, RCS models, ...) and opens the chosen one as an untitled copy. The example files stay
  unchanged; Save asks for a new file name (in the Documents folder) and an analysis asks to save first.

### Changed
- **Field plots on helper sheets follow the sheet**: a field plot on a non-model object is drawn again on
  the new shape when the object is moved, resized or otherwise changed. The solution stays valid, as
  non-model objects are not part of the solve.

### Fixed
- **Clean edges for field plots on drawn planes**: the plot on a non-model sheet now ends exactly on the
  sheet's outline, also for round outlines and sheets with holes. Before, whole cut triangles stuck out over
  the edge or were missing next to it.
- **Animate no longer resizes the 3D view**: the player bar under the view asked for about 1100 pixels of
  width, so starting an animation squeezed the model tree and widened the 3D view to the same size every
  time (and it stayed so after closing the player). The bar now fits the view as it is; long texts in it
  are cut instead.
- **RCS and far fields of scattering problems with AURA refinement**: the far-field surface (the box
  between scatterer and radiation boundary) lies inside the air, and the direction of its normals was taken
  from a neighbouring element. After an AURA pass part of them pointed inwards, so the monostatic RCS
  jumped by several dB from pass to pass (NATO sphere: between -6.5 and +3.5 dB from the Mie value, and
  the scattered power through the box fell below zero). The normals now point away from the box centre.
  Local (Delaunay) and Remesh were not affected.

## 0.2.0 (2026-10-25)

### Added
- **Animations as GIF**: **Export GIF...** in the animation bar (or Fields > Export Animation as GIF...)
  saves all frames of the running animation as a looping GIF. Each frame is the view exactly as shown, in
  its pixel size, and the GIF runs at the speed you see: the bar measures the frames per second actually
  drawn during playback (shown next to the speed setting, it can be lower than the setting for heavy
  plots) and the GIF uses that rate. Without a measurement the export first plays the animation for a
  moment to measure it. All frames share one colour palette, so the colour scale and the field do not
  change colour from frame to frame.
- **Object groups**: Edit > Group (Ctrl+G) puts the selected objects, also solids, sheets and lines
  together, into one group. A click on a member in the 3D view selects the whole group, so Move, Rotate,
  Mirror, Copy, Hide or Delete act on all of it; the model tree lists the groups under **Groups** (rename,
  ungroup, single members selectable there). Edit > Ungroup (Ctrl+Shift+G) dissolves a group to edit single
  objects again. Groups are saved in the project. SMD components (C, L, R, Touchstone parts) are inserted as
  a group of pads, terminations and element sheet, and the integration line of a lumped port or element now
  moves with its objects.
- **Box selection in the 3D view**: a left drag draws a rectangle and selects every object that lies
  completely inside it (in face, edge or vertex mode: every face, edge or vertex completely inside).
  Ctrl + drag adds to the selection. A group is selected only when all its members are inside. Hidden
  objects are skipped; a click still selects one item.
- **Mesh refinement "AURA (EMerge)"**, EMerge's own local refinement, with the same error estimate,
  convergence criterion and curved elements as the other methods. A comparison script measures the time to solution against
  Local (Delaunay) on the benchmark models (`examples/benchmark/mesher`).
- **Lumped Elements tab**: inserts a chip resistor, inductor or capacitor, or a component measured by a
  Touchstone file: pick the package in the menu of the button and click the position on the board. The
  part comes with its pads (Perfect E), and its position is the design variables <name>_x/_y/_z, so it
  moves as a whole. With two traces selected it is placed in the gap between them. Packages 0201, 0402, 0603, 0805, 1206 and the RF series
  Coilcraft 0402HP/0402HPH/0402CS/0603HP/0603CS and Murata LQW15AN/LQP03TN/GJM03/GJM15 with their body
  dimensions. Hertzon adds the pads of the land pattern (made like the traces), the element sheet with its
  Lumped RLC boundary and integration line, and optionally a 3D body with metal terminations (the
  mounted inductance from the field solution). The ideal value can carry the typical ESL and ESR of the size.
- **Lumped RLC: Model** Parallel RLC (as before), Series RLC or Touchstone (.s1p, or .s2p measured in
  series or as a shunt). The Validation Check reads the Touchstone file; the solver warns when a sweep
  leaves its frequency range.
- **Draw Integration Line** (right click a Lumped Port or Lumped RLC in the project tree): start and end
  point picked with two clicks in the 3D view, with snapping to vertices and edge centers.
  **Auto Integration Line** places it between the conductors again.

### Changed
- **Field plot animations compute much faster**: a phase animation builds the plot (surfaces, cut planes,
  arrow positions) once and only turns the field for each frame, instead of building the whole plot again.
  On a patch antenna with 54 000 tetrahedra, 18 frames of Mag_E on the patch take 0.15 s instead of 21 s,
  on a cut plane 0.2 s instead of 6 s. Frequency and excitation animations no longer read the field file
  again for every frame, and the mesh faces of a plotted sheet or object are found only once per solution.
- **Phase animation default: 35 steps** (was 19) from 0 to 360 deg, for a smoother wave.
- **Documentation** brought up to the current state: the README, the website and the feature overview
  describe AURA as the default refinement, EMerge's curved elements, object groups, box selection,
  coordinate systems, parametric sweeps, plane waves and symmetry planes; docs/MESHER.md covers all
  refinement methods. Primary / Secondary boundaries are marked as not passed to the solver yet.
- **Faster 3D view with many objects**: the model shows several times faster (300 objects: 1.8 s instead
  of 7.7 s), a click to select, an attribute change and the edge pre-highlight no longer slow down with
  the number of objects (300 objects: select 0.3 s instead of 0.8 s, edge hover 2 ms instead of 0.4 s).
  Several changes in one step now redraw the view once instead of two or three times. The view looks
  and picks exactly as before.
- **Assign Material only for solids**: greyed out in the ribbon, the Modeler menu and the context menus
  when only sheets or lines are selected (they get a boundary such as Finite Conductivity or Impedance);
  with solids and sheets selected the material goes to the solids. The object properties of sheets and
  lines have no Material row. A material stored on a sheet by an
  older project is kept and, as before, not used by the solve.
- **AURA (EMerge) is the default mesh refinement for new setups** (was Local (Delaunay)). On the
  benchmark models it reached the convergence criterion in 0.35 to 0.6 times the time in three of four
  cases and was as accurate or more accurate per tetrahedron. Saved setups keep their method; Local (Delaunay) stays selectable.
- **EMerge `e03a085` (its `hertzon` branch)**, which now contains three of Hertzon's speed features: the
  far field of all ports in one pass, the curved elements on curved surfaces and the faster removal of the
  PEC unknowns before each solve. Hertzon uses EMerge's versions and drops its own (about 1200 lines).
  Results and meshes are the same on all benchmark models; far fields of many ports are computed about
  twice as fast, and the one-time compilation of the curved element kernels after an installation
  (about a minute) is gone.
- **EMerge 3.0.0b5 plus the fixes on its `hertzon` branch** (commit `2811e9a`; was 3.0.0a25, as advised in
  #25). Hertzon now installs EMerge from wheels built from a pinned commit, so solver fixes arrive without
  waiting for a release. Thin conductors with thickness (two-sided Finite Conductivity) are now solved
  with separate fields on both sides of the sheet: filters with such traces show slightly more conductor
  loss (hairpin example: S21 about 0.3 dB lower) and smooth surface currents. Parallel sweeps no longer
  keep the memory of every finished frequency batch. Hertzon's own workarounds for these points, for the
  port mode solve, for conductor sheets in the error estimate (it changed no mesh) and for the welcome
  prompt of the setup are removed. Speed and results were checked
  on the benchmark models (`examples/benchmark/tools/emerge_bench.py`, docs/EMERGE_INTEGRATION.md).
- **Integration line of Lumped Port and Lumped RLC**: placed automatically between the two conductors
  that touch the sheet, from the centre of one contact to the centre of the other (conductors: objects of a
  metal material and faces or objects with a Perfect E or Finite Conductivity boundary). A gap longer than
  the traces are wide or a sheet wider than the traces now gets the right line. Without two touching
  conductors the line runs across the shorter side of the sheet as before.

### Fixed
- **Cut planes no longer show jagged spots at material boundaries and metal sheets**: the field is stored per
  element and jumps at a substrate surface, a patch or a ground plane, but the cut plane merged the points of
  both sides and gave each one the value of just one side. Along a patch antenna this drew red sawtooth streaks
  on the patch and at the ground plane. The cut now keeps the elements apart, and the smooth plot averages
  only within one material. The peaks at metal edges and corners stay: they are real.
  A field plot on a drawn plane (a sheet that is not part of the model) is now cut from the solver mesh the
  same way and cropped to the sheet. Before, the field was interpolated onto the sheet's own triangles, which
  cross the material boundaries and drew the same sawtooth there.
- **Thicken sheet direction**: a positive thickness now always thickens to the positive side of the
  sheet's main axis (+Z for a sheet in XY), a negative one to the other side. Before, the direction followed
  the winding of the outline, so a rectangle dragged to -X or -Y, or a polyline drawn clockwise and covered,
  was thickened to -Z. While the Thicken dialog is open, an arrow on each sheet in the 3D view shows the
  direction, and the new option **Reverse direction** thickens to the other side.
  Projects saved with an earlier version keep their shape: on loading, Reverse direction is set for the
  sheets that were thickened to the negative side.
- **Far fields with symmetry planes**: the far field (gain, directivity, pattern, RCS) of a half or quarter
  model now includes the mirror images at Symmetry boundaries (Perfect E or Perfect H, planes parallel to XY,
  YZ or ZX). Before, only the simulated part radiated. Fields and radiated power refer to 1 W into the full
  structure, as in EMerge's `farfield(syms=...)`. Checked with a dipole as full and half model: peak
  directivity 1.645 and 1.650.
- **Grid and axes stay at the origin**: with the model far from the origin of the working coordinate
  system, the grid now spans from that origin to the model instead of sitting under the model only, and the
  axis triad at the origin is drawn in full. Before, only its X/Y/Z captions were left floating in space.
  The automatic grid spacing grows with a far origin so the grid keeps a bounded number of lines.
- **Integration lines follow their object**: the current or voltage line of a lumped element or lumped port
  is now given in the coordinates of its sheet as created, so it moves, rotates, mirrors and scales with the
  sheet (Move, Rotate, Mirror, Scale, Orientation), in the 3D view and in the solve. Before, it stayed where
  it was set and a moved component kept its arrow, and its port direction, at the old place. Highlighted
  boundaries and ports are drawn again when the geometry changes. Older projects are converted on loading.
- **Split in a Face CS or Object CS**: the split plane (XY, YZ, XZ or Custom Base/Normal) is now taken in
  the working coordinate system, stored with the operation as *Coordinate system*. Before, the plane always
  lay in the Global CS, and an object far from that plane was deleted instead of split. Older projects keep
  splitting in the Global CS.

## 0.1.25 (2026-10-23)

### Changed
- **Contributors** section in the README (all-contributors convention, `.all-contributorsrc`): bug reports
  and feature ideas are credited.

### Fixed
- **Radiation Pattern, polar plot**: a Phi cut is now labelled over theta -180..180 deg, as defined on the
  far field sphere and shown in the rectangular plot, instead of 0..360 deg (#18). A Theta cut keeps phi
  0..360 deg.

## 0.1.24 (2026-10-23)

### New
- **Exact overlap check of solids**: an exact geometry check in the Validation Check lists the
  solids that overlap and how much. A partial overlap of two different dielectrics or two different metals
  is now an **error** that blocks Analyze, optimization and parametric runs (also from scripts and the AI
  link, and checked again in the solver). Objects completely inside another stay allowed (the inner one
  applies); a dielectric completely inside a conductor is flagged as without effect.
- **Design setting Material override** (on by default): a metal overrides a
  dielectric where they overlap. Off: every partial overlap of different materials is an error and the
  inner object always wins, also a dielectric inside a metal.
- **Resolve Overlap** / **Resolve All Overlaps** in the Validation Check subtract the winning object from
  the other one (Subtract with clone), so the model shows what is solved and is free of overlaps.
  Described in the tutorial (basics).

### Changed
- **Maximum Delta Energy defaults to 0.001** (was 0.1) for new setups, and the examples use it. It is the
  convergence criterion of incident wave designs (RCS); 0.1 stopped the adaptive passes far too early.
  Saved projects keep their value.

### Fixed
- **Solver process crash at exit (code -1073741819 / 0xC0000005 after the solution was saved)**: the
  TerminateProcess exit of 0.1.19 never took effect. Called through ctypes without HANDLE types, the
  process handle was cut to 32 bits (or, once the memory query had typed the shared kernel32, did not convert
  at all), so the process still ended through os._exit and the crashing DLL teardown. The calls are typed
  now; the same fix makes the opt-out of Windows efficiency mode for the solver process work.

## 0.1.23 (2026-10-23)

### New
- **Draw > Arc > 3 Point / Center Point**, also in the ribbon next to Polyline: a polyline of
  one arc. Center Point: click the start point, the center, then move the cursor around the center; the arc
  follows it in both directions and past 180 degrees, the click sets the angle.
- **Center Point Arc segments in polylines** (key **C** while drawing, like L / A / S): stored as the
  segment type `AngularArc:<angle>:<plane>` in *Segment types*, so the angle can be edited (and be an
  expression, e.g. `AngularArc:ang:XY`); the end point follows the angle. Closed arcs can be covered.
- **First start note**: when the solver kernels are not compiled yet (Hertzon started without the setup's
  warm-up, e.g. a pip installation, or after an update), the Message Manager and the status bar say
  "First start detected", and the first solve shows "compiling the solver kernels (once, a few minutes)".

### Changed
- **NATO sphere example**: radiation boundary instead of PML and Max Delta E 0.001; the sphere RCS example
  and the tutorial name the radiation boundary as well (with a plane wave the radiation boundary is used
  in any case, the incident wave enters through it; the help of *Open boundary* now says so).
- **Overlapping solids** with material override: a conductor wins over a dielectric (or air) in
  the overlap whatever its size; otherwise the smaller object wins, regions stay background. Partial
  overlaps of two dielectrics or two conductors of different materials give a warning.

### Fixed
- **Tools > Keyboard Shortcuts** opens again: the dialog failed at once because its table widgets were not
  imported (NameError), so shortcuts could not be viewed or changed.
- **RCS with air or vacuum objects** (e.g. a mesh refinement box): the far-field surface enclosed them too,
  and its numerical floor grew to the level of the result (NATO sphere -15..-20 dBsm instead of -7). It now
  encloses the scatterers only.
- **Field and mesh plots of overlapping objects** cover the whole object (e.g. Jsurf over the whole sphere,
  not only the part outside an overlapping box), and the per-object mesh statistics count each
  tetrahedron once.
- **Field plots on a sheet the mesh does not follow** (a model sheet drawn after the solve) interpolate
  over the whole sheet instead of showing a few scattered element faces.
- **Create as Non Model? > Don't ask again** keeps drawing Non Model objects; later objects were silently
  created as Model objects.

## 0.1.22 (2026-10-22)

### Changed
- **Solver core EMerge 3.0.0a25** (was 2.8.9): matrix assembly in EMerge's Rust core, about 4x faster
  sweep assembly; the first solve after the installation no longer waits for numba compiles of EMerge
  (cold start of the microstrip benchmark 12 min -> 2.5 min). Python 3.10 to 3.13.
- Hertzon's own extensions (re-mesh refinement, curved elements, thin conductors, PARDISO LDLT, parallel
  sweeps) ported; the curved-element kernels are now part of Hertzon (`ned2_kernels.py`, from EMerge 2.8.9).

### New
- **EMerge material library** (emsutil): 255 more materials (dielectrics, metals, semiconductors, foams,
  solder masks, liquids) in the Materials dialog, with a "Libraries" filter; frequency dependent data is
  used by the solver.
- **Markers in the polar Radiation Pattern**: double-click or right-click > Marker (max/min, next max/min,
  delta), drag a marker around the circle, marker table under the plot.
- **Beamwidth / side lobes** (right-click > Marker): opening angle of the main lobe at a level below the
  maximum (default -3 dB, e.g. -10 dB), its edges and the side lobe level, in the polar and the rectangular
  pattern.
- **Create Far Fields Report > Rectangular Plot**: the pattern cut over the angle as its own menu entry.
- **Save fields** of a sweep also for Fast sweeps: far fields, gain patterns and antenna parameters over
  frequency. Far field and antenna reports name the solved sweeps without fields (Interpolating, or Save
  fields off) instead of leaving them out silently.

### Fixed
- The Windows setup no longer stops at EMerge 3's one-time welcome text ("Press Enter to continue"):
  the setup marks it as shown and runs its checks without console input.
- Plane wave excitation on EMerge 3 (its new default angle convention sent the wave in the wrong direction).
- Thin conductors after a re-mesh pass (EMerge 3 did not split the new mesh).
- Rare crash of parallel sweeps on EMerge 3 (the worker threads shared one solver routine).

## 0.1.21 (2026-10-22)

### New
- **Subtract** dialog: arrow buttons **→ / ←** move the selected objects between Blank Parts and
  Tool Parts; several objects are selected by dragging with the mouse, Ctrl or Shift. Several blank parts are
  each cut by all tool parts. Swap exchanges all blank and tool parts.
- **Radiation Pattern** of a sweep with saved fields: the report shows the far field of the chosen solution
  (no longer always LastAdaptive) and has a **Frequency** selector
  ([#5](https://github.com/c8501024/Hertzon/issues/5)); the 3D Polar Plot too.
- Radiation Pattern **Plot: Rectangular**: the cut over the angle with markers (max/min, delta, bandwidth),
  axis properties and the marker table.

### Fixed
- View: the projection button is now **Orthographic** and shows its state (pressed: orthographic, not
  pressed: perspective), also in View > Orthographic Projection; switching keeps the model size on screen
  ([#4](https://github.com/c8501024/Hertzon/issues/4)).

## 0.1.20 (2026-10-22)

### New
- **File > Export > Gerber...**: manufacturing data from the real CAD geometry, as in the layout tools of
  commercial simulators ([docs/GERBER_EXPORT.md](https://github.com/c8501024/Hertzon/blob/main/docs/GERBER_EXPORT.md),
  [tutorial](https://github.com/c8501024/Hertzon/blob/main/docs/TUTORIAL.md#6-gerber-export-of-a-printed-circuit-board)).
  - One Gerber X2 file per copper layer (`TF.FileFunction Copper,Ln,Top/Inr/Bot`), the board outline
    (`Profile,NP`) and Excellon drill files, split into plated (vias) and non-plated holes.
  - Board plane: XY, YZ or ZX plane of any coordinate system; one origin for all files (coordinate system
    origin, lower left corner of the board outline or a point); mm or inch; nothing is mirrored.
  - Copper layers are found from the elevations of conductor sheets and thin conductor bodies; the layer
    assignment is suggested per object and can be changed. Bodies are cut at half height, never projected.
  - Overlapping copper is merged, cut-outs are written with clear polarity and islands inside them stay;
    lines and circular arcs are exact, ellipses and splines within an adjustable tolerance.
  - Air region, ports and radiation/PML/symmetry boundaries are never exported. Ambiguous geometry is
    reported with the object names; errors block the export, nothing is written then.
  - Dialog with folder, units, plane, origin, layer table, assignment, preview and a message after the
    export ("Export finished!" with Open Folder, or the reason it failed). Ribbon: Import / Export > Export Gerber.
- `examples/GerberTestBoard.hzn`: two-layer test board with copper shapes, cut-out with island, via and holes.

### Changed
- The exports are grouped in **File > Export** (Geometry (STEP), Touchstone, EMerge Python Script, Gerber).
- `CHANGELOG.md` (this file); the GitHub release notes are taken from it.

## 0.1.19 (2026-10-22)
- The solver process ends with TerminateProcess on Windows (the exit still crashed with 0xC0000005 now and
  then); the warm-up counts a finished solve as done.

## 0.1.18 (2026-10-22)
- Setup warm-up also solves a coax with wave ports, so the first pass of a wave port model no longer
  compiles for about a minute after the installation; a hanging warm-up solve is stopped after a time limit
  and logged to `hertzon_warmup.log`.
- Roadmap: openEMS, time domain, low frequency, circuits and photonics.

## 0.1.17 (2026-10-22)
- Alt + left drag rotates the view; navigation table in the tutorial.

## 0.1.16 (2026-10-22)
- Benchmarks: workstation timings of the solver benchmark and its broadband sweeps.

## 0.1.15 (2026-10-21)
- Tutorial screenshots of every model, field plots, S-parameters, patterns, RCS and the MCP dialog.

## 0.1.14 (2026-10-21)
- Step-by-step tutorial (waveguide, coax, dipole, sphere RCS, MCP) with its example projects; the lumped
  port size of a sheet ignores gmsh's bounding box tolerance.

## 0.1.13 (2026-10-21)
- No-warranty notice in the README and the About dialog; all shipped examples listed.

## 0.1.11 / 0.1.12 (2026-10-21)
- EMerge credit and citation texts (Robert Fennis, Zenodo DOI), README badges, the window opens maximized
  without a cut-off edge.

## 0.1.9 (2026-10-21)
- First release archived on Zenodo with a DOI; `CITATION.cff`.

Earlier versions: see the git history.
