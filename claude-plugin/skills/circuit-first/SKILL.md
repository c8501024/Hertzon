---
name: circuit-first
description: "Multi-fidelity workflow for planar circuits in Hertzon (filters, couplers, dividers, matching and feed networks, also structures the Design Wizard does not know yet, and active circuits such as LNAs): design and optimize in the circuit first, then check and correct in full wave with a few 3D solves. Use together with hf-design-loop for anything a circuit can describe."
---

# Circuit first, full wave second

Use this with the design loop (skill `hf-design-loop`). A circuit evaluation takes milliseconds, a 3D solve
minutes. So the circuit is the cheap place to search, and full wave checks and corrects.

## 1. Known structure: the Design Wizard

`list_structures()` lists what Hertzon can synthesize (couplers, dividers, matching networks, filters,
antennas). For an available one, `create_structure()` with the specification builds the circuit, its 3D layout
with the same variables and an optimization on the circuit with multi-fidelity. Run that optimization directly
with `run_simulation()` and `optimization=...`, then `apply_optimization()`.
Read the fields of the structure: some are choices that change what gets built, such as the power ratio of a
Wilkinson divider or the package of its resistor.

Lumped parts that go on the board (the isolation resistor of a divider, chip capacitors) have a footprint in the
3D layout. Ask the user which package they will use: it sets the pads and, at higher frequencies, how much the
part detunes the circuit. Ask once, before the layout, for every lumped part the design needs. Without an
answer, take the default by frequency and say so: 0603 below 4 GHz, 0402 up to 10 GHz, 0201 above (the
structure's package Auto does the same). Above about 20 GHz a chip is too large: use a printed (thin-film) resistor
or a sheet, and say that the part is idealized.
Hairpin filters and diplexers are wizard structures too (`create_structure(key="hairpin")`, `key="diplexer"`):
they build the 3D design and its circuit model with a space mapping optimization (HairpinSM, DiplexerSM).

## 2. New structure: build the circuit yourself

When the wizard does not know the structure (a filter type, a coupler variant, a network of several parts):

1. Synthesize it: order and element values from the specification (for filters the low-pass prototype,
   impedance or coupling values, then line widths and lengths). Write the synthesis into the design log.
2. `create_circuit()`, then `edit_circuit()` with microstrip/stripline/coplanar parts (lines, tees, bends,
   coupled lines, open ends, gaps, lumped parts). Make every dimension a design variable, with names you will
   also use in 3D. `get_circuit()` shows unconnected pins; fix them first.
   Draw it as it will be built: a 90 degree turn of a trace is a mitered bend (`MMBEND`), not a sharp corner
   (`MCORN`), because the outer corner adds capacitance and the layout carries it into 3D. At a split into arms
   of different width, the arms leave the end of the feed with their outer edges in line with its edges and
   their outer corners mitered; keep the widths at the tee close, because a narrow arm off a wide tee leaves a
   stub of copper beside it. A large width step is a quarter-wave transformer or a short line, not a bare step.
   Look at the layout with `render_image()` and change the schematic where copper sticks out or corners are sharp. Give lumped parts on the board a `Footprint`.
   Set the limits of an optimization wide enough (about ±30 to 50 % for lengths and widths of a hand synthesis);
   a variable that ends on its limit means the limit was too tight.
3. Solve the circuit (`run_simulation()` works on circuit designs and returns at once, `get_results()` kind
   `sparameters`) and compare it with the synthesis. Then optimize it on the circuit with `set_optimization()`
   (goals on its S-parameter setup; Conjugate Gradient near the start, Latin Hypercube + Nelder-Mead when the
   start is far off). This is cheap: use as many evaluations as it takes.
4. Note what the circuit models cannot do: coupling between more than two lines, radiation, box modes,
   discontinuities without a model. These decide how far the 3D result will move.

## 3. Full wave: check and correct

1. `circuit_layout()` action `create` turns the schematic into a 3D design with the same variables. Look at it
   with `render_image()`: lines must meet, gaps must be open, ports at the board edges. The layout places the
   parts end to end as the schematic connects them, so a loop (a Wilkinson or rat-race resistor, a ring) closes
   only where the paths on both sides end in line. A warning of `create` or `update` names the part and the
   offset: fix it in the schematic (lengths that make the paths end in line, for example a run of
   `Lb + Wa2 - Wa3`) and update the layout again. Keep the circuit and its layout linked: a 3D model drawn by
   hand loses the multi-fidelity optimization below.
2. Set the circuit optimization to multi-fidelity (`set_optimization()` props `MultiFidelity` True; FineModel
   and FineSolution default to the layout and its first sweep) and run it: every round solves the layout once in
   3D, fits the circuit to it and moves the variables. Typically 3 to 6 3D solves.
3. If the 3D result stays off, find out why before optimizing in 3D: what the circuit leaves out decides it (a
   lumped resistor or capacitor across a gap adds series inductance, a wide junction adds length). Then
   calibrate instead of optimizing in 3D: `circuit_layout()` action `calibrate`
   (Cal_L, Cal_W, Cal_Er) or replace a part the circuit cannot model by a 3D design block, then optimize the
   circuit again.
4. Take the result with `apply_optimization()`: it sets the values in the circuit and in the layout.

## 4. Systems of several parts

Design each part (filter, coupler, divider, amplifier) on its own as above, then place them as blocks on the
board, connect them and check the whole board once in 3D. A shipped example to start from:
`open_example()` `VNA_TestSet_2G4` (Wilkinson and two couplers, equal phase on three paths).

## 5. Active circuits

Amplifiers and mixers are circuit designs with transistor models or Touchstone data (examples `LNA_2G4`,
`Mixer_DBM`). Check stability (mu >= 1 over the whole band, not only in band) before gain and match; check the
bias point, then the matching networks, then large-signal results (P1dB, harmonic balance) where they matter.
The passive parts around them (matching lines, bias feeds) go through full wave as in section 3. Say plainly
what Hertzon does not compute yet (for example the noise figure), instead of estimating it.
