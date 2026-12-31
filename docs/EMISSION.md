# Radiated emission of power boards (experimental)

Does a switching converter stay below the limit line of the EMC test? This evaluation gives a first answer from the layout: the
field at 10 m or 3 m at every harmonic of the switching frequency, against the limit, and the currents on the board at the
frequency of a peak.

**It is an estimate for the board alone and no proof of compliance.** Cables, enclosure, heat sinks and everything else that is
not drawn are missing, and below about 200 MHz cables often radiate more than the board. Use it to compare layouts and to find
the loop that radiates, before the measurement.

Example: `examples/HalfBridge_Emission.hzn`, with a [tutorial](TUTORIAL.md#20-radiated-emission-of-a-half-bridge).

## How it works

The board is solved once over the frequency, with a port at every switch and at the capacitors that matter. The signals are
applied to this solution afterwards, so another edge, duty cycle or capacitor needs no new solve.

1. **Model**: the copper as drawn, with a Lumped Port across the gap under every switch and capacitor. *Planar MoM* with
   **Board: As drawn** suits boards ([PLANAR_MOM.md](PLANAR_MOM.md#boards-as-drawn)); a *Modal* design with an open region works as
   well, but its air region is large at 30 MHz.
2. **Simulation > Radiation > Insert Emission Setup...**: distance, test site and limit line. Without a sweep with far fields Hertzon offers to
   add one from 30 MHz to 1 GHz.
3. **Analyze**.
4. **Edit Sources > Signals** (menu Simulation > Excitations): what each port is connected to.
5. **Results > Create Emission Report**: the plot as in the test, the plot with all angles, the level over the angle of the
   turntable, or the table of the highest peaks.

## Signals

| Connected to | Meaning |
|---|---|
| Voltage | the waveform is the voltage over the port, whatever is around it: the switch node over the low side |
| Current | the waveform is the current into the port: the high side while it is on |
| Source | a voltage source with R, L and C in series |
| Passive | R, L and C in series, such as a capacitor with its parasitic resistance and inductance |
| Open | nothing |

A half bridge has two switches: give one the voltage of its waveform and the other its current. Voltages at both would short the
loop, currents at both would leave it open. The integration line of the port sets the sign: from minus to plus.

The waveform is a trapezoid with rise and fall time, delay and a decaying ringing after the edges, or a column of a file (**Load
Waveforms...**): CSV or text from a circuit simulator or an oscilloscope, with the time in the first column. The last whole period
of the file is used; an empty switching frequency is read from the waveform. Data with a coarse time step has no high harmonics: 1 ns is enough up
to about 300 MHz.

With **Use the signals for field plots and far fields**, these show the board in operation at the harmonic next to their
frequency, with effective values. Right-click a peak in the report for the surface current or the pattern at its frequency.

## What the report shows

- **Level**: the electric field in dBµV/m for horizontal and vertical polarization, the highest value over all azimuth angles and
  antenna heights.
- **Ground plane**: a metal floor with its reflection up to 1 GHz, the antenna between 1 and 4 m. Above 1 GHz the floor has
  absorbers and does not reflect. *Free space* has no floor at all.
- **Receiver**: a bandwidth of 120 kHz, from 1 GHz on 1 MHz. Harmonics that fall into it together are added with their amplitudes.
  This is what a peak detector shows at most; a quasi-peak or average detector shows the same or less.
- **Limit**: EN 55032 Class A or B, or your own points. Class A is also the limit of EN IEC 61000-6-4 up to 1 GHz. A limit given
  for another distance is converted with 20 dB per decade. Above 1 GHz the average limit is drawn. Check the values against the
  standard that applies to your product.
- **Margin**, **AntennaHeight** and **Azimuth** as further quantities. Azimuth 0 is the x axis of the board (with *Axis pointing
  up* +Z).

## All angles

The antenna of a test site stands beside the board, so what the board radiates upwards or downwards does not reach it, and a board
placed on another side may show more. **All Angles (Plot)** adds the trace *EmissionAllAngles* to the level of the test:

- the highest field over all directions of the sphere, up and down included, with the antenna turned for the highest reading;
- with the ground plane 6 dB more up to 1 GHz, as if the reflection always added fully.

It is therefore never below the level of the test site, however the board is placed. A peak that is close to *Emission* is seen in
the test. One that is far above is hidden from it. *MarginAllAngles*, *ElevationAllAngles* (90° is straight up) and
*AzimuthAllAngles* are further quantities, and the table lists the peaks that only another angle shows as well. Directions are
taken in steps of 10° or finer, depending on the size of the board; this leaves less than 0.2 dB.

## Comparison with a measurement

- **Over the Turntable Angle (Plot)** shows the level of one harmonic while the board turns, for all antenna heights or for the one
  you enter. Right-click a peak in the frequency plot to open it for this peak. **Export** gives the values as a table.
- At 0° the x axis of the board points to the antenna (with *Axis pointing up* +Z). The angle grows from the x to the y axis. If
  your turntable counts the other way, compare with 360° minus the angle.
- Some laboratories measure at one or four fixed angles only and take the highest value. Enter **Turntable step** 360deg for one
  angle or 90deg for four, with the **First turntable angle**, and the **Antenna height step** if the heights are fixed as well.
  *Emission* over the frequency then is the highest value of these angles only. *EmissionAllAngles* still has every direction,
  so **All Angles (Plot)** shows over the frequency what the measurement can miss.
- Use the same distance, table height and signals as in the measurement, best the waveforms of an oscilloscope. Measure with the
  peak detector and keep the cables short or filtered, since they are not in the model.

## Accuracy

- A small loop above a metal floor agrees with the formula within 0.6 dB, a loop in free space within 0.03 dB from 1 to 100 MHz
  and 0.2 dB at 200 MHz.
- *EmissionAllAngles* of a small loop agrees with the formula within 0.6 dB up to 300 MHz and does not depend on how the board is
  placed.
- The example solved with Planar MoM and with 3D FEM at 400, 700 and 1000 MHz: the highest field differs by at most 0.4 dB, the
  S-parameters by at most 0.021.
- These are the errors of the field calculation. How well the result matches a measurement depends far more on the signals, the
  parasitic values of the parts and the cables. A comparison with a measured board is still missing.
- The field is the far field. At 3 m and 30 MHz the antenna is at the edge of the near field, which changes the level by about
  1 dB; the report says so.

## Boards with many vias

Planar MoM needs about 230 unknowns per via on four layers, so a board with hundreds of vias does not fit into memory. The setup
option **Thin out vias closer than** solves only one of the vias that connect the same two copper areas closer together than the
given distance. On a test board with 138 vias, 12 mm left 34 of them; the emission differed by at most 0.22 dB from the same board
drawn with 44 vias. Try a smaller distance to see what it does to your board.

## With an AI assistant

`set_signals`, `set_emission_setup` and `get_results` with `kind="emission"` do the same through [MCP](MCP.md).
