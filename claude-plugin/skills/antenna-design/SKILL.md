---
name: antenna-design
description: "Know-how for modelling, solving and tuning antennas in Hertzon (patch, monopole, dipole, IFA/PIFA, UWB, arrays, multi-band, small antennas on boards): standard antennas from the Design Wizard (list_structures/create_structure), open region, ports, adaptive frequencies, far fields and efficiency. Use together with hf-design-loop whenever an antenna is designed or analysed."
---

# Antennas in Hertzon

Use this with the design loop (skill `hf-design-loop`). It covers what is specific to radiating structures.

## Start from the Design Wizard

Standard antennas are built by the Design Wizard over MCP, not by hand: `list_structures()` lists them
(rectangular, circular and circularly polarized patch, dipole, monopole, inverted-F (IFA), UWB disc and
rectangular monopoles, phased array element, patch array N x M) with the fields of each specification, what
gets built and how it is optimized. `create_structure(key=..., spec={...})` makes the parametrized 3D design
with port, open region, far-field sphere, setup and a ready optimization (for example
`create_structure(key="ifa", spec={"f0": 2.45})`). Model by hand only what the wizard does not offer, or start
from a wizard design and change it.

## FEM or Planar MoM

A printed antenna (the inset-fed patch, the side-fed patch element of an array, printed IFAs and monopoles, any
board whose metal lies on the layer interfaces with ports on line ends) can also be solved with the planar
solver, SolutionType "Planar MoM" (2.5D method of moments): a solve with a sweep takes seconds instead of
minutes. What it leaves out: the metal has no thickness, there are no probe feeds from below and no housing. The
setup option `Board` decides about the board edge:

- `"As drawn"` (default): the board ends at its outline and the ground is as large as drawn, with any shape or none: printed
  IFAs and monopoles beside a ground, antennas at the board edge, small boards, patches fed through a
  slot. One or more dielectric layers with the same outline, metal on any of their faces, vias between them, lumped ports
  (from a ground to a line above or below it, or across a gap in the metal of one face). Resonance and
  efficiency agree with FEM (about 0.5 % and 2 points on the boards tested). `SaveFarFields` in a sweep gives gain and
  efficiency over frequency.
- `"Infinite"`: substrate and ground have no edge, the far field is that of the currents over the infinite ground. For
  Wave Ports, and the faster way for boards of several wavelengths, such as arrays and large feed networks (a 1×4 array
  at 10 GHz: 4 s, as drawn 39 s). Set it with `set_setup(props={"Board": "Infinite"})`.

A new setup gets the one that suits the design (`set_setup` answers which and why), setups of older projects are
`"Infinite"`.

Ask the user which way they want, or take what they already said, for a structure where `list_structures()`
shows `solvers`:

- `solver="FEM"` (default): the 3D design with its finite board, as before.
- `solver="MoM"`: the design is a Planar MoM design; its optimization (trust region with a model sampled from a
  few planar solves per round) runs in well under a minute. Good for exploring.
- `solver="MoM then FEM"`: a planar copy (`<name>_MoM`) is optimized first, then the same optimization goes on
  in FEM from that optimum (property PlanarStage), so FEM has little left to correct. Best when the final numbers
  must come from FEM.

Say in the answer which solver the numbers come from. A design of your own can be switched with
`set_design(settings={"SolutionType": "Planar MoM"})`; the solve stops with a message naming what the planar
solver cannot compute.

## Model

- Open region: `set_design()` with the setting AutoOpen = "Auto Open" adds an air region with a radiation
  boundary. The automatic padding is fine for most cases; for a fixed padding keep at least lambda/4 at the
  lowest frequency.
- Far fields need a sphere: `set_far_field_sphere()`. Without it there is no gain and no efficiency.
- Thin metal (patches, traces, ground planes) as sheets with "Finite Conductivity" (copper) or "Perfect E";
  thick metal as solids of material "copper" or "pec".
- Everything that carries antenna current belongs in the model: the ground plane or board, the housing,
  nearby metal. The ground size changes resonance and bandwidth of small antennas a lot.
- Make every dimension you may tune a variable (`set_design()`), including feed and short positions.

## Feed

- A Lumped Port is a small sheet bridging the gap between two conductors (for example board edge and feed
  trace) with an IntegrationLine from one conductor to the other. Keep the port small compared with the
  wavelength and the feature it feeds, and make sure nothing else touches it.
- A Wave Port sits on the boundary of the solution region over the cross section of a line (microstrip,
  coax, grounded CPW). Use it when the feed line itself is part of the design.
- A feed through a via: model the via as a cylinder that ends on a pad, and put the port sheet between two
  straight conductor edges (pad edge and board edge). A sheet across the round end face of a via, or one that
  reaches into metal, is not a clean excitation and shows up in the power balance.
- If Delta S jumps between passes or S11 changes a lot from pass to pass, check the port before anything else.

## Frequencies and mesh

- Adapt where the answer matters: the operating frequency for one band; for several bands
  SolutionFrequencyMode "Multi-Frequencies" with the band centres, plus a band edge where that edge limits
  the design; for very wide bands "Broadband".
  A sweep never refines the mesh: it is solved on the mesh adapted at these frequencies.
- A narrow resonance (a small antenna in its lowest band) moves in frequency while the mesh refines. In a
  narrow band that position decides the result: adapt in that band and read it from the converged mesh.
- The adaptive meshing refines where it is needed. A tighter Delta S makes every solve, tuning model and
  optimizer step slower and much larger; a looser one (0.03, few passes) is a cheap way to compare concepts.
- Use an interpolating sweep over a range wider than the bands for S11, and a discrete sweep with `SaveFarFields`
  "True" at a few in-band frequencies for far fields (`SaveFields` also keeps the volume fields, much larger). Give the points as Distribution "Linear Count" with Count, or
  "Single Points" with Points; check the number of frequencies `set_sweep()` reports.

## Figure of merit

- S11 or the mismatch efficiency from `get_results()` kind `impedance` is fast and shows where the resonances
  are. It does not rank antennas: a variant can be matched and radiate little. Compare concepts by the total
  efficiency at a few frequencies per band, band edges included.
- Judge the final design with far fields: `get_results()` kind `efficiency` (total = mismatch x radiation
  efficiency, per frequency, with the limiting factor) and kind `farfield` (gain, pattern cuts). A good S11 is
  not a good antenna if the radiation efficiency is low.
- Average or worst case over a band, as the specification says, not only at the centre frequency. For a
  minimum over a band include both band edges and space the points so that no dip between them is missed.

## Typical knobs

- Aim for a radiating mode everywhere in every band. A part of a band that is carried only by the skirt of a
  neighbouring resonance, or where the structure mostly stores energy (strong reflection, high Q_Z, current
  circulating on parts that do not radiate), stays weak whatever the dimensions; it needs a resonance of its
  own. The skill `results-check` shows how to tell these cases apart.
- Patch: length sets the frequency, inset or feed position sets the match, substrate height and permittivity
  set the bandwidth. `create_structure(key="patch", spec={"frequency_ghz": f})` builds one with its optimizer
  PatchOpt; run that optimization
  directly (`run_simulation()` with optimization "PatchOpt"): it usually meets the match in one or two solves. The
  assistant's setup is tuned for that optimization.
- IFA/PIFA: total length from the short sets the frequency, the feed-to-short distance sets the resistance,
  the height above ground and the ground clearance set the bandwidth. `create_structure(key="ifa")` builds a
  printed IFA with these as variables and its optimization.
- Monopole/dipole: length sets the frequency; a wider or tapered element gives more bandwidth.
- A second band usually needs a second resonance: a second driven arm or branch of another length, a higher
  mode of a long arm (for example its 3/4-wavelength mode), a slot or a parasitic element. Matching parts
  can widen a band but cannot create radiation that is not there.
- Small antennas: bandwidth is limited by size. Check Q_Z from `get_results()` kind `impedance`: a very
  high Q_Z means the bandwidth goal may be out of reach without changing the size or the topology.
- Where the antenna is small (high Q_Z), one resonance cannot cover a wide band; several resonances placed
  side by side help: a second arm or branch of another length, a higher mode of the long arm, a feed and
  short that excite two modes, a slot, or parasitic resonators coupled to the driven element.

## One band good, the other not

When a design meets one band and misses the other, it is often better to keep it and add to it than to shift
its dimensions:

- Pause and read what the good design does: where its resonances are (S11 or impedance), which part of the
  structure carries each one (current or field plot) and which band each covers.
- Name what is missing for the weak band, for example a resonance near its upper edge, or a second one to
  widen it.
- Look at the other concepts you solved: one that does well in the weak band shows a mechanism (an arm, a
  slot, a parasitic, a feed or short position) that may carry over to the good design.
- Choose a change that creates that resonance and leaves the parts carrying the good band alone: an extra
  arm or branch, a parasitic element, a slot, a stub. Check afterwards that the good band stayed good.
- Shifting the existing dimensions moves the resonances that already work; if the weak band improves only as
  the good one degrades, the structure lacks a resonance, not the right dimensions.
- Extending the good design is one branch of the search, not the whole of it: keep the other concept
  families running in the same batches (skill `hf-design-loop`), so that a family that reaches both bands in
  another way is not missed while this one is extended.

## Matching networks

A lumped matching network can recover mismatch, not radiation efficiency. Model real parts as lossy (finite Q),
and check the efficiency with the network included, not only S11. If a reasonable network gains nothing, the
problem is not (only) the match.

## Arrays

An array with its feed network in one 3D model needs the most memory of all: many elements, long thin feed lines
and the adaptive mesh on all of them. Before solving one, split it (tutorial section 17):

- **Elements:** one 3D design with all elements and one lumped port per element (probe or a short stub), no feed
  lines. Its solution holds the coupling between the elements. Tune one element alone first (same substrate,
  ground and port, converged), then put all of them in; converge on the S-parameters of all ports. Even without
  feed lines this needs about N times the mesh of one element: if the memory guard stops it, compare each
  element's S11 and resonance with the converged single element and say how far they are off.
- **Feed network:** a circuit design, from the Design Wizard where one fits (`create_structure()` with
  "corporate", "series" or "butler"), designed and optimized as a circuit in milliseconds.
- **Together:** put the elements' 3D design as an EM block behind the feed in a circuit design, then
  `set_sources()` with `from_circuit` on the 3D design. Far fields, gain and patterns (`get_results()` kind
  `farfield`) then follow the network, coupling and mismatch included, without a new 3D solve. Check the
  returned report: the active reflection per element (worse than the element's own S11 when coupling is strong)
  and the power lost in the network.
- **Any element:** the element need not be the wizard's side-fed patch. Make and tune it first with any tool
  (`create_structure()` "patch" for an inset-fed patch, a circular patch, or your own 3D design with one lumped or
  wave port as a vertical sheet on its edge), then `create_structure("array", spec={"element": "3D design",
  "design": "<its name>", ...})`: the elements' design (copies on the array's board, one port each), the feeds,
  and the whole-array circuit when the tree fits between the elements (the warnings say why not; a larger
  spacing or a shorter feed line on the element helps). Elements fed from the side are mirrored in every second
  column: in phase only when their current runs along y; check the far field.
- **Feed network alone:** `create_structure("array", spec={"element": "None", "fx": .., "fy": .., "fdir": ..,
  "ew": .., "el": ..})` makes the whole-array feed with a port at every feed point (ports 2 ... N·M+1). Combine
  it with elements from any tool: `edit_circuit` an EM block of the element's design (props `OwnBoard` "False",
  `Mirror` "True" in mirrored columns) in place of each port, then `circuit_layout(action='create')` for one 3D
  model.
- **Steering or a taper without a network:** `set_sources()` with power and phase per element.
- Edit Sources holds one set of powers and phases: run `from_circuit` again at each frequency you evaluate.
- What the split leaves out is only what the feed lines radiate or couple into the elements. When the memory
  allows, check that once with the whole array at a looser convergence (MaximumDeltaS 0.05, DeltaSQuantity
  "Magnitude |S|"); do not tune the whole model adaptively.
- If a solve of a large array stops on the memory guard or after MaximumPasses without converging, report it
  and split the model as above instead of raising the passes.
