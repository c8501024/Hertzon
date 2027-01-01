---
name: emc-board
description: "Radiated emission of a power board (converter, motor controller, half bridge) against the limit line of an EMC standard: what to ask the user, the board file with its switches and capacitors, signals from numbers or oscilloscope files, reading the verdict, what to change, and what the result does not cover. Use for EMC, EMI, emission, pre-compliance, EN 55032 / CISPR 32, EN 55011 / CISPR 11, EN 61000-6-3 / -6-4 or FCC Part 15."
---

# Emission of a power board

Hertzon solves the copper of the board once. The switches and capacitors are ports, and what they do in operation is set
afterwards: `read_board()` shows what is on the board, `import_pcb()` with `power_stage=true` makes the ports,
`emc_test()` the test of a standard, `set_signals()` the waveforms, `run_simulation()` solves, and `emc_test()` again gives
the verdict. Its answer always names the next step. Another edge, voltage or standard needs no new solve.

## What only the user knows

Ask in one message, and do not make values up. Where the user has none, propose one and call it an assumption.

- **The board file**: `.kicad_pcb` (saved by KiCad 6 or later) or an ODB++ job. Gerber files have no parts and no nets, so
  every port has to be placed by hand.
- **The product and where it is used**: this decides the standard. Residential means Class B or EN 61000-6-3, industrial
  Class A or EN 61000-6-4, and the industrial limits are about 10 dB higher. Multimedia equipment is EN 55032, scientific,
  medical and industrial equipment EN 55011, digital devices in the USA FCC Part 15.
- **How the lab measures**, if the result is to be compared: 3 or 10 m, a full turn or only some angles, how the board lies
  and which side of it faces the antenna at 0°.
- **The switching**: supply voltage, current, switching frequency, duty cycle, rise and fall time at the switching node, or
  a file of the oscilloscope, which is better, with the bandwidth of the oscilloscope and its probe together. For several half
  bridges also the delay between them.

## The board

- `read_board()` lists the half bridges it found with their capacitors and shunts. It goes by nets and part names, so read
  the list to the user: is this the converter you mean, are capacitors missing? Its `notes` say what is left out.
- A small converter beside it (the supply of the driver) gets ports without a signal. It switches at another frequency, and
  all signals of a run share one: copy the design or change the signals for a run of its own.
- Emission needs *Board: As drawn*, which `emc_test()` sets, with `MeshLevel` Coarse for the copper of a real board.
- Memory grows with the square of the copper: 38 x 65 mm with four full layers takes about 12 GB and 5 minutes on four
  cores, twice the area four times as much. Import only the nets of the power stage (the default of `power_stage`) or a part
  of the board (`crop_mm`), but keep the capacitors of the supply and the ground around the switches.
- Without a stackup in the file a usual one is assumed. The distance from the switches to the ground layer matters: ask.

## The signals

- In a half bridge the low side is a voltage and the high side a current, with the same duty cycle and delay. Both count
  from plus to minus of the port, as in a data sheet from drain to source. In a boost converter the current flows back
  through the high side: enter it negative (`"High": "-10A"`).
- Capacitors and shunts are Passive with their series resistance and inductance. The import takes 5 mOhm and 0.8 nH for a
  capacitor; the data sheet of a large one is better.
- The edges decide most: above 1/(pi x rise time) the spectrum falls by 40 dB per decade, so an edge twice as slow gives up
  to 6 dB less there. A typical value from a data sheet is a guess, the measured edge at the switching node is not.
- The spectrum of an edge counts with its upper bound (`Spectrum` Envelope). The exact spectrum of a straight edge has gaps, and a
  resonance in such a gap looks harmless until the next edge is 10 % faster. Do not switch to Exact for a better verdict.
- The corners of an entered edge are sharp while `CornerTime` is empty, which is an upper bound: above 1/(pi x corner time) real
  edges have less. When the verdict says so at the closest peak, tell the user that a measured edge can show a lower level there.
  Without a measurement a quarter of the shorter edge is a careful value; try it as an assumption and give both numbers.
- `read_waveform()` measures levels, edges, corners and ringing in a file of an oscilloscope. Give it the `bandwidth`, and use what
  it returns as `waveform` for the comparison with the limit. Where the noise hides the harmonics, the spectrum of the edges alone
  counts, and above `good_up_to_MHz` an upper bound, often 10 to 30 dB too high: a peak there that is over the limit is not a
  failure yet, a file with less noise (12 bits, averaging) tells more. Pass on the note that a faster ringing may be missing.
- Its `trapezoid` has the same values as numbers. Use it to try slower edges (corner time with them) or less ringing, and compare
  these rows with the trapezoid as it is. If `looks_like` says that a trapezoid would miss some dB, say so with the result.
- Take several points on an edge and a probe with a short ground lead. Voltage and current of a half bridge come from one
  measurement; for several equal half bridges the same two columns can be used again, each with its own `Delay`. If the current is
  in volts, ask for the ratio of the current probe, since the level depends on it.
- Ringing raises the emission around its frequency, typically by 10 dB and up to 25 dB when little damps it, and it does not come
  out of the solution, since the signals are fixed voltages and currents. Ask for its size, frequency and decay: a measured edge
  or a circuit simulation. `RingAmplitude` empty means not known, 0 that a measurement shows none; never enter 0 for a better
  verdict. While it is empty, the reports have a light red area of 10 dB (`ringing_allowance`), each peak has
  `margin_with_ringing_dB`, and the verdict names the ringing frequencies that would go over the limit. Half bridges with silicon
  MOSFETs ring at about 50 to 120 MHz, those with GaN at 270 to 540 MHz: say if the named frequencies are in reach.
- The ringing of a trapezoid is an upper bound too: from about twice its frequency on it is often 10 dB and more too high, most of
  all with sharp corners. If only such a peak is over the limit, say so, and compare with the `waveform` or a corner time.
- From a switching frequency of 1 MHz up, try three to five duty cycles and frequencies within 5 percent of the given ones and report the
  worst: the harmonics lie far apart and can miss a narrow resonance by some dB.

## The verdict

- `margin_dB` is the distance to the limit at the closest peak, for the angles that are measured. `peaks_all_angles` has
  every direction. When it is higher, tell the user: a lab that measures a few angles can miss it.
- Compare the margin with the uncertainties: a lab has 6.3 dB (CISPR 16-4-2), and the model a few dB more, mostly from
  edges and capacitors that are not known exactly. Below about 10 dB it is not safe.
- `sources_percent` says which half bridge makes a peak. A negative share weakens it.
- `show_result()` with what `report` shows the pictures: against the limit, all angles, by source, over the turntable angle.
- `set_field_plot()` shows the surface current and the magnetic field above the board at the frequency of a peak, which is
  where to look for the loop that radiates.

## What helps

Try what is free first, with `set_signals()` and `emc_test()`: slower edges (gate resistor), less ringing (snubber), a delay
between half bridges. Then change the board and solve again: a capacitor right at the half bridge, the ground layer closer
and without a slot under the loop of capacitor and switches, less copper at the switching node. Compare the same peak before
and after, and give the difference in dB.

## What the result does not cover

Say this with every verdict; it is an estimate for the board alone and no proof of compliance.

- Cables and the enclosure are missing. Below about 200 MHz the cables of a device often radiate more than its board, so a
  good margin there says little about the device.
- Conducted emission on the mains lines is another test. The limits of vehicles (CISPR 25) and of EN 55011 above 20 kVA are not
  in the list; a line of your own is possible (`limit_points`).
- Parts are series circuits of R, L and C, and the die, the package and the heat sink of a switch are not in the model.
- What is compared best are variants of the same board: which layout, edge or capacitor radiates less, and by how much.
