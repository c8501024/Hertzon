# Radiated emission of power boards (experimental)

Does a switching converter stay below the limit line of the EMC test? This evaluation gives a first answer from the layout: the
field at 10 m or 3 m at every harmonic of the switching frequency, against the limit, and the currents on the board at the
frequency of a peak.

**It is an estimate for the board alone and no proof of compliance.** Cables, enclosure, heat sinks and everything else that is
not drawn are missing, and below about 200 MHz cables often radiate more than the board. Use it to compare layouts and to find
the loop that radiates, before the measurement.

| Example | Shows | Memory, time |
|---|---|---|
| `HalfBridge_Emission.hzn` ([tutorial 20](TUTORIAL.md#20-radiated-emission-of-a-half-bridge)) | a drawn half bridge: signals, reports, all angles | 3 GB, 10 s |
| `ThreeHalfBridges_Emission.hzn` ([20.6](TUTORIAL.md#206-three-half-bridges-which-one-radiates)) | how much each of three half bridges radiates | 4.3 GB, 25 s |
| `BuckConverter_Emission.hzn`, `BuckConverter.kicad_pcb`, `BuckConverter_Waveforms.csv` ([20.7](TUTORIAL.md#207-from-a-board-file), [22 with an AI assistant](TUTORIAL.md#22-the-emc-check-with-an-ai-assistant)) | a small converter from its KiCad file, with curves of an oscilloscope to load (simulated) | 1.2 GB, 6 s |
| `MotorController_Emission.hzn`, `MotorController.kicad_pcb` ([21](TUTORIAL.md#21-emc-check-of-a-motor-controller)) | a real board with three half bridges and four layers | 12 GB, 5 min |

## From the board file to the result

1. **File > Import PCB...**: choose the KiCad board (`.kicad_pcb`) or an ODB++ job and press **Find Power Stage**. Hertzon finds the
   half bridges by the nets of the parts, chooses the nets that carry the power, and makes a port at every switch, at the capacitors
   of the supply and at the shunts ([PCB_IMPORT.md](PCB_IMPORT.md#find-power-stage)). Read the list before **Import**: is this the
   converter you mean, and are its capacitors there?
2. Right-click **Results > EMC Test...** and choose the standard and the distance. A board gets a setup of its own, *EMC*: 30 MHz to
   1 GHz with far fields, **Board: As drawn** and the mesh level *Coarse*, which is made for whole boards.
3. The **Signals** open. The capacitors have their values from the board. Enter the switching frequency and, for the switches, the
   level, the duty cycle and the edges, or load the waveforms of an oscilloscope. Select several ports to change them together.
4. **Analyze**, which Hertzon offers next.
5. The reports show the emission against the limit, by source and by direction.

![Find Power Stage in the import](tutorial/emc_import.png)
*`examples/BuckConverter.kicad_pcb`: one half bridge, three capacitors and a shunt were found ([tutorial](TUTORIAL.md#207-from-a-board-file)).*

The board is solved once over the frequency, with one watt at every port. The signals are applied to this solution afterwards, so another
edge, duty cycle, capacitor or standard needs no new solve.

A model drawn by hand works the same way: the copper as drawn, with a Lumped Port across the gap under every switch and capacitor.
*Planar MoM* with **Board: As drawn** suits boards ([PLANAR_MOM.md](PLANAR_MOM.md#boards-as-drawn)); a *Modal* design with an open region
works as well, but its air region is large at 30 MHz. The emission setups are under **Radiation** in the project tree, and
**Results > Create Emission Report** makes single reports.

## What the result does not cover

- **Cables and the enclosure.** Below about 200 MHz the cables of a device often radiate more than its board. A good margin there says
  little about the device.
- **Conducted emission** on the supply lines is another test. The limits of vehicles (CISPR 25) and of EN 55011 above 20 kVA are not in
  the list; a line of your own is possible.
- **The parts** are series circuits of R, L and C. The chip, the package and the heat sink of a switch are not in the model, and neither are
  the leads of parts with pins through the board: the loop that they form above the board radiates as well, so the result of such a board
  is rather too low.
- **Converters at other frequencies.** All signals of a run share one switching frequency. A small converter beside the power stage gets
  ports without a signal; look at it in a copy of the design.
- **Uncertainty.** A test laboratory has an uncertainty of 6.3 dB from 30 MHz to 1 GHz (CISPR 16-4-2). The model adds some more, most of it
  from edges and capacitors that are not known exactly. A margin below about 10 dB is not safe.

What it does well is to compare variants of one board: which layout, edge or capacitor radiates less, and by how many dB.

## The EMC test

Right-click **Results** in the project tree and choose **EMC Test...**. Choose the standard and 3 m or 10 m, and place the board:

- **Board on the table**: flat, turned over or standing on one of its sides, as the axis of the model that points up.
- **Facing the antenna**: the side of the board that points to the antenna while the turntable is at 0°. All angles count from there.
- **Turntable**: once around, as in the standard, or fixed angles only, if the laboratory measures so. Four of them are 0, 90, 180 and 270°
  unless you enter another first one.

The picture shows the test site with these choices, and your board as it lies on the table: from the side the distance, the height of the
antenna and the reflection on the floor, from above the side to the antenna and the measured angles in red. The distances are not to scale.
**OK** makes the emission setup and the checked reports. To change them later, right-click the setup under Radiation > **EMC Test
(Picture)...**.

![The EMC test](tutorial/emc_test.png)

| Limit line (use) | For | Given at |
|---|---|---|
| EN 55032 Class B (residential), Class A (commercial, industrial), as CISPR 32 | multimedia equipment | 10 m and 3 m |
| EN 55011 Group 1 Class B (residential), Class A up to 20 kVA (industrial), as CISPR 11 | industrial, scientific and medical equipment | 10 m and 3 m |
| EN IEC 61000-6-3 (residential), EN IEC 61000-6-4 (industrial) | equipment without its own standard | 10 m and 3 m |
| FCC Part 15 Class B (residential), Class A (commercial, industrial), 47 CFR 15.109 | digital devices in the USA | 3 m, 10 m |
| Custom | your own points | the distance of the setup |

The use stands in parentheses in the dialog, the plots and the tables. The industrial limits are about 10 dB higher than the residential ones.

Below 1 GHz these are quasi-peak limits. A limit at another distance is converted with 20 dB per decade; the dialog says so. EN 55011 has no
limit above 1 GHz here. **Floor: None** is a fully anechoic room: without the reflection on the floor the level is up to 6 dB lower, and the EN
standards have lower limits for such a room, which are used then. FCC Part 15 has none. Check the values against the edition of the standard
that applies to your product.

## Signals

| Connected to | Meaning |
|---|---|
| Voltage | the waveform is the voltage over the part, whatever is around it: the switch node over the low side |
| Current | the waveform is the current through the part: the high side while it is on |
| Source | a voltage source with R, L and C in series |
| Passive | R, L and C in series, such as a capacitor with its parasitic resistance and inductance |
| Open | nothing |

A half bridge has two switches: give one the voltage of its waveform and the other its current. Voltages at both would short the
loop, currents at both would leave it open.

**Sign**: voltage and current count from plus to minus of the part, as in the data sheet of a transistor from drain to source. Plus is
where the integration line of the port ends. The import sets it: the supply for a high side, the switch node for a low side. In a
boost converter the current flows back through the high side, so enter it negative. A wrong sign changes the emission by some dB, because the
fields of current and voltage then weaken each other where they should add.

**Belongs to** names the source a port is part of. Give all ports of a half bridge the same name, such as A, and the reports show what
A radiates. A port without a name is a source of its own.

The waveform is a trapezoid with rise and fall time, sharp or round corners, delay and a decaying ringing after the edges, or a column of a
file (**Load Waveforms...**). The edges decide most: above 1/(π × rise time) the spectrum falls by 40 dB per decade, so an edge twice as slow gives
up to 6 dB less there. The orange lines under the plots name what looks like a mistake, such as voltages at both switches of a bridge, a
capacitor without a value, a duty cycle of 0.4 instead of 40 percent, or edges without any ringing.

**Spectrum: Envelope**, the default, is the upper bound of the spectrum of every edge. The spectrum of a straight edge has gaps at 1, 2, 3 ... /
rise time: 40, 80, 120 MHz ... for 25 ns. If a resonance of the board falls into such a gap, it looks harmless, and the next transistor with an
edge of 22.5 ns shows it. No real edge is exactly as straight and as long as the one entered, so the result must not rely on a gap. On a motor
controller ([tutorial 21](TUTORIAL.md#21-emc-check-of-a-motor-controller)) with 25 ns the envelope has 2.9 dB to the limit at a resonance at 287 MHz. The
exact spectrum of the edge has 7.4 dB there, and with 22.5 ns only 2.0 dB.

The duty cycle leaves gaps as well: at 50 % every second harmonic is zero, at 25 % every fourth, at 10 % every tenth. No converter keeps its duty
cycle that exactly, so the plots show the upper edge of the harmonics: a line over dips that are narrower than about 1 MHz or a few harmonics.
Peaks stay as they are.

*Exact* keeps all gaps, for a comparison with another calculation. A loaded waveform has edges of its own: with *Envelope* they count as they were
measured, with *Exact* together with all the noise of the oscilloscope ([below](#waveforms-from-an-oscilloscope)).

**Corner time**: how long the bends at both ends of an edge take. Empty means sharp corners, and the result is then an upper bound. The edges of a
real switch start and end softly: above 1/(π × corner time), 318 MHz for 1 ns, their spectrum falls by 60 instead of 40 dB per decade. Below that
frequency hardly anything changes. The corner time matters where a peak at a high frequency is the one closest to the limit. The motor controller with its edges
of 25 ns has 2.9 dB to the limit with sharp corners and 17.5 dB with corners of 6 ns. As long as the corners are sharp, the report and the verdict say so
at such a peak.

Take the corner time from a measured waveform, where **Trapezoid from Waveform** reads it. Without one, a quarter of the shorter edge is a careful guess:
of 434 simulated voltages and currents of half bridges, three came out more than 1 dB too low with it, by 4 dB at most.

**Switching frequency**: from 1 kHz up. Below about 20 kHz the reading depends on the edges and hardly on how often they come. For converters from
1 MHz up the harmonics lie far apart, and only one or none may meet a narrow resonance: try duty cycles and frequencies a few percent beside yours
as well, which needs no new solution. On the board of the motor controller they raise the level by up to 2 dB at 1 MHz and 4 dB at 2 MHz, on the
example board by less than 1 dB. At 100 kHz the duty cycle changes the level by about 1 dB. A clock that varies on purpose (spread spectrum) counts
with its mean frequency; a receiver usually shows less of it.

### Ringing

Most half bridges ring after an edge, because the inductance of the loop and the capacitance of the open switch are a resonant circuit. The signals
are fixed voltages and currents, so this ringing does not come out of the solution. Take its size, frequency and decay from an oscilloscope, a
circuit simulation or a similar board, and enter them for both switches:

| Ringing | Meaning |
|---|---|
| empty, as in a new signal | not known: the reports show in light red what it can add |
| 0 | there is none, as a measurement shows |
| a value in percent of the step | it is part of the result |

A loaded waveform contains its ringing, and **Trapezoid from Waveform** enters its values, or 0. Then there is no light red area. If only some of the
switches are open, the area has only their part and is smaller.

**The light red area** in the plots is 10 dB high. A ringing adds this around its own frequency and not everywhere at once, so the area shows
every place where it could be. It counts from edges with sharp corners: a corner time lowers the traces but not the top of the area, because
round corners say nothing about a ringing that nobody has measured. The line under the plot and the verdict of the EMC test name the ringing
frequencies that would take the board over the limit. Hardly any half bridge rings above 500 MHz, so the area ends there. The picture shows a
simulated half bridge with the same area:

![Spectrum of a switch current with ringing](tutorial/emission_ringing.png)
*24 V and 10 A, a loop of 8 nH. Black: the simulated current. Blue: a trapezoid with the same edges and no ringing.*

10 dB are a typical value and not the worst case. 18 half bridges simulated in the time domain gave:

| Half bridge | Rings at | Adds there |
|---|---|---|
| 14 with silicon MOSFETs, loops of 3 to 20 nH | 47 to 122 MHz | 6 to 17 dB in most of them. Up to 22 dB for a current of only 2 A, up to 26 dB with hardly any damping, nothing with very slow edges |
| 4 with small fast transistors as of GaN, loops of 0.5 to 2 nH | 270 to 540 MHz | 8 to 23 dB |

With silicon the ringing adds more than 10 dB only in a narrow part of the range, 1 to 6 percent of it, and from about three times its frequency on
the real spectrum lies below the trapezoid without ringing. For another height change **Allowance for ringing** in the emission setup; 0 hides the area.

On the [example board](TUTORIAL.md#207-from-a-board-file) a ringing of 20 percent at 150 MHz takes 10 dB of the margin. Above its own frequency the
ringing of a trapezoid falls more slowly than a real one, most of all with sharp corners. There it is on the safe side, often by 10 dB and more. An entered
ringing therefore also raises a resonance of the board far above its frequency, which the light red area does not count. If only that takes the board over
the limit, load the waveform or enter a corner time.

### Waveforms from an oscilloscope

A measured waveform is the best signal, because it has the real edges, corners and ringing. To try it, load `examples/BuckConverter_Waveforms.csv` into
`BuckConverter_Emission.hzn`: a simulated measurement of the switch node and of the current of Q1 with an 8-bit oscilloscope of 500 MHz.

1. Select both switches and press **Load Waveforms...**. It reads the CSV and text files of oscilloscopes and circuit simulators: with or without the time
   of every point, with decimal points or commas, with the header lines of the instrument. The voltage gets the column in V and the current that in A.
   Check it under **Waveform column**.
2. Enter the **Bandwidth** of the oscilloscope together with its probe, such as 500MHz. An oscilloscope and a probe of 500 MHz each have about 350 MHz
   together, unless the maker gives one value for both. At this frequency they show 3 dB too little, which is added again, and above it next to nothing.
   Leave it empty for a circuit simulation.
3. Read the text under the plots. It says what Hertzon sees, the levels, duty cycle, edges, corners and ringing, and up to which frequency the file is good.

The last whole period of the file is used, and an empty switching frequency is read from it. If the frequency that you entered is another one than that of
the waveform, Hertzon says so.

**What counts.** The noise of an oscilloscope looks like emission. With 8 bits it hides the harmonics from somewhere between 100 and 250 MHz on, with very
fast edges from 300 MHz or more. An edge takes only a small part of the period, so the spectrum of the edges alone stands out further than the harmonics
of the whole period. Hertzon takes:

- every harmonic of the file, up to where the noise hides it;
- from there on the spectrum of the edges alone, as measured;
- an upper bound where the noise hides the edges as well, and above the bandwidth. There the spectrum falls like that of a sharp corner, or like that of the
  trapezoid with the measured corners and ringing if this is less.

![What counts of a measured waveform](tutorial/emission_oscilloscope.png)
*The current of a simulated half bridge with 24 V and 10 A, read with 500 MHz and 8 bits. Grey: what* Exact *takes.*

So the result is close to the truth up to about 200 MHz and on the safe side above. This table compares the emission of two example boards with simulated
half bridges, once with the simulated waveforms themselves and once with what an oscilloscope shows of them. The values say by how much the level from the
file is too high in the median, and the last column by how much it was too low at most, at any frequency:

| Oscilloscope with its probe | 100 MHz | 200 MHz | 300 MHz | 500 MHz | 1 GHz | Too low at most |
|---|---|---|---|---|---|---|
| 500 MHz, 8 bits | 1 dB | 4 dB | 10 dB | 22 dB | 30 dB | 1.8 dB |
| 1 GHz, 8 bits | 1 dB | 3 dB | 8 dB | 20 dB | 25 dB | 1.7 dB |
| 500 MHz, 12 bits | 0 dB | 1 dB | 3 dB | 11 dB | 22 dB | 1.2 dB |

If a peak that only this upper bound makes is too close to the limit, measure with less noise, which helps more than a higher bandwidth. An oscilloscope that
averages 16 sweeps has 12 dB less, as long as the converter keeps its frequency and duty cycle.

A ringing above the bandwidth does not show. Where a waveform reaches the bandwidth, the report says that a faster ringing may be missing: measure with twice
the bandwidth then. Fast transistors as of GaN need 1 GHz.

**Trapezoid from Waveform** turns the waveform into numbers: levels, edges, corner time and ringing. Use it to try what slower edges or less ringing would
change, and keep the waveform itself for the comparison with the limit. An edge that starts fast and ends slowly, or that has a step in it, has more at
high frequencies than a straight one of the same length: it gets the shorter time that covers it, and the text says so. Some signals are no trapezoid, such
as the current pulse of a bridge with little load, which charges the capacitances, or the current of a diode that recovers. Then the text says how many dB
a trapezoid would miss.

The current of a switch in a converter rises while the switch is on, for example from 8 to 12 A, so its two edges have different heights. The trapezoid
has one height, with which both edges together emit as much: about 10 A here. The text says from where to where the level goes.

With little load the current of a converter stops in every period, and the switch node then rings slowly until the next one, at some hundred kilohertz
to some megahertz. The switching frequency comes from the fast edges, not from this ringing. The lower level of the trapezoid then lies between the
voltages after the falling and before the rising edge. A current that starts from zero has no edge there: its rise time is that of the ramp, and only
the falling edge and the ringing count.

Voltages alone are not enough for a half bridge: the current that commutates between the switches makes the magnetic field of the
loop, and it is often the larger part. Measure both:

- the voltage of the switch node to ground, for the port of the low side (*Voltage*);
- the current of a switch, for the port of the high side (*Current*), with a coaxial shunt or a Rogowski coil that is fast enough. Enter its ratio in the
  oscilloscope, so that the file has amperes and not volts.

Measure them at the same time, over at least one whole period of the switching frequency, and save them into one file. Take several points
on every edge (1 ns per point or less) and probes with 500 MHz or more, since a slower probe hides the emission above
its own bandwidth. Use a short ground spring at the probe tip: the loop of a long ground lead adds ringing that the board does not have. The
offset between the two channels (deskew) matters as well, because the two sources add with their phases. A known offset goes into **Delay**.

Several equal half bridges, such as those of a motor controller, can share the waveforms of one. Choose the same columns for all of them and enter as
**Delay** by how much each one switches later, the same value for its voltage and its current.

Without a current measurement, use *Current* with a trapezoid: the load current as High and the edge time of the switch. The levels
above some 10 MHz then depend on this estimate.

With **Use the signals for field plots and far fields**, these show the board in operation at the harmonic next to their
frequency, with effective values. If the duty cycle suppresses this harmonic, a strong one beside it is used, and the title of the plot says
which. Right-click a peak in the report for the surface current or the pattern at its frequency.

## What the report shows

- **Level**: the electric field in dBµV/m for horizontal and vertical polarization, the highest value over all azimuth angles and
  antenna heights.
- **Light red area**: what a ringing can add that is not entered ([Ringing](#ringing)).
- **Ground plane**: a metal floor with its reflection up to 1 GHz, the antenna between 1 and 4 m. Above 1 GHz the floor has
  absorbers and does not reflect. *Free space* has no floor at all, as a fully anechoic room.
- **Receiver**: a bandwidth of 120 kHz, from 1 GHz on 1 MHz, read at every harmonic, at slow switching every 10 kHz. Harmonics that fall
  into it together are added with their amplitudes. This is what a peak detector shows at most, up to 3 dB more than it shows; a quasi-peak
  or average detector shows the same or less.
- **Limit**: the line of the standard at the distance of the setup, or your own points. Above 1 GHz the average limit is drawn.
- **Frequencies**: the sweep has a step of 10 MHz, and what lies between is interpolated. A resonance of the copper areas can be narrower. The option
  *More frequencies at narrow resonances* of the sweep, which *EMC Test...* sets for a board, adds frequencies there. On a board of 160 × 99 mm the peak
  at 302 MHz was 3.2 dB too low without them; with 25 more the level agrees with a sweep of 1,941 frequencies within 0.2 dB everywhere.
- **Margin**, **AntennaHeight** and **Azimuth** as further quantities. At azimuth 0 the side under *Facing the antenna* points to it,
  +X unless you choose another one.

## All angles

The antenna of a test site stands beside the board, so what the board radiates upwards or downwards does not reach it, and a board
placed on another side may show more. **All Angles (Plot)** adds the trace *EmissionAllAngles* to the level of the test:

- the highest field over all directions of the sphere, up and down included, with the antenna turned for the highest reading;
- with the ground plane 6 dB more up to 1 GHz, as if the reflection always added fully.

It is therefore never below the level of the test site, however the board is placed. A peak that is close to *Emission* is seen in
the test. One that is far above is hidden from it. *MarginAllAngles*, *ElevationAllAngles* (90° is straight up) and
*AzimuthAllAngles* are further quantities, and the table lists the peaks that only another angle shows as well. Directions are
taken in steps of 10° or finer, depending on the size of the board; this leaves less than 0.2 dB.

## Where the emission comes from

- **By Source (Plot)** shows over the frequency what every source radiates alone (*Emission_A*, *Emission_B* ...) and all together
  (*Emission*). For the level of one source the others stay connected with their parts but have no signal.
- The **table** has the *Share* of each source at the peaks, in percent of the field at the place where the antenna reads the
  highest value, over all harmonics in the bandwidth of the receiver. The shares add up to 100. A negative one means that this source weakens
  the others there.
- **Over the Turntable Angle** and **By Direction (Polar Plot)** show the sources over the angle: the polar plot has a horizontal
  cut and two vertical ones, in µV/m or dBµV/m, with the limit as a dashed circle. Angles of a measurement are marked with dots.
- **Results > Plot on the Model** draws the emission in 3D around the board, and the magnetic field some millimetres over or
  under it as a relief in dBµA/m, as a near-field scanner sees it. Both take all sources or one alone.

![Emission of three half bridges by direction](tutorial/emc_polar_cuts.png)

![Magnetic field 5 mm above three half bridges](tutorial/emc_near_field.png)

Fields add with their phases, not as levels: two sources with the same field at the antenna give 6 dB more than one, or cancel. So
the levels of the sources do not add up to the total, but the shares do.

The magnetic field over the board needs *Planar MoM* with **Board: As drawn**. Keep the distance above half the size of the mesh
triangles. In a 3D FEM design plot *Mag_H* on a cut plane instead.

A right-click on a peak of an emission plot opens all of these at its frequency.

## Comparing two layouts

Copy the design (**Project > Copy Design**), import the new board file into the copy and press **Find Power Stage** there. The new board replaces
the old one. The signals belong to the names of the ports, so they stay, and so do the setups and the reports. Press **Analyze** and compare the
tables of both designs.

Small changes can matter. On the [example board](TUTORIAL.md#207-from-a-board-file) a line of 20 mm on the bottom side that cuts the ground under
the half bridge makes a new resonance near 0.95 GHz, and the margin falls from 20.6 to 0.5 dB.

## Comparison with a measurement

- **Over the Turntable Angle (Plot)** shows the level of one harmonic while the board turns, for all antenna heights or for the one
  you enter. Right-click a peak in the frequency plot to open it for this peak. **Export** gives the values as a table.
- At 0° the side of the board under **Facing the antenna** points to the antenna: choose the one that did in the laboratory. The angle
  grows counterclockwise, seen from above: with +X in front and +Z up, the +Y side faces the antenna at 90°. If your turntable counts the
  other way, compare with 360° minus the angle.
- Some laboratories measure at one or four fixed angles only and take the highest value. Enter **Turntable step** 360deg for one
  angle or 90deg for four, 0, 90, 180 and 270°. If they begin elsewhere, enter the **First turntable angle**, and if the heights are
  fixed as well the **Antenna height step**.
  *Emission* over the frequency then is the highest value of these angles only. *EmissionAllAngles* still has every direction,
  so **All Angles (Plot)** shows over the frequency what the measurement can miss. *EmissionFullTurn* is the level of a full turn.
  The plots over the angle and by direction keep the whole curve and mark the measured angles.

![Four measured angles](tutorial/emc_measured_angles.png)

- Use the same distance, table height and signals as in the measurement, best the waveforms of an oscilloscope. Measure with the
  peak detector and keep the cables short or filtered, since they are not in the model.

## Accuracy

- A small loop above a metal floor with a current of 100 kHz, edges and ringing: a separate calculation from the vector potential of the wire
  and its image, a Fourier transform of the sampled waveform and a receiver in the time domain gives the same level within 0.2 dB at 10 m
  and 0.5 dB at 3 m from 30 to 250 MHz; 1 dB at 3 m and 30 MHz, where the near field begins. The receiver of the report shows 0 to 3 dB more
  than the peak detector in the time domain. A loop in free space agrees with the formula within 0.03 dB from 1 to 100 MHz and 0.2 dB at 200 MHz.
- *EmissionAllAngles* of a small loop agrees with the formula within 0.6 dB up to 300 MHz and does not depend on how the board is
  placed.
- The example solved with Planar MoM and with 3D FEM at 400, 700 and 1000 MHz: the highest field differs by at most 0.4 dB, the
  S-parameters by at most 0.021.
- The magnetic field on the axis of a loop agrees with the formula within 0.5 dB. That of the half bridge agrees with 3D FEM at 1 GHz
  within 10 % 20 mm above and below the board, and within 2 % in the mean 5 mm above it.
- **Loaded waveforms**: 252 half bridges simulated in the time domain, with 12 to 450 V, 1 to 30 A, gate resistors of 1 to 100 ohm, loops of 0.4 to
  30 nH, capacitances that depend on the voltage and in half of them a diode that recovers. Read with 500 MHz and 8 bits, their voltages and currents are at
  most 1.2 dB below the real spectrum from 30 MHz to 1 GHz, with transistors as of GaN 1.9 dB. The emission of two boards with 94 of them is at most 1.8 dB
  too low, in the test and in all directions ([table](#waveforms-from-an-oscilloscope)).
- **Trapezoid from Waveform**: for 72 of these 94 it gives a trapezoid for both switches. In 27 of them the text says what it would miss, in most because
  of the diode, and there the emission is up to 9.6 dB too low. In the others it is at most 0.4 dB too low.
- These are the errors of the calculation. How well the result matches a measurement depends far more on the signals that you enter, the
  parasitic values of the parts and the cables. A comparison with a measured board is still missing.
- The field is the far field. At 3 m and 30 MHz the antenna is at the edge of the near field, which changes the level by about
  1 dB; the report says so.

## Whole boards: memory and time

The solver keeps a full matrix, so the memory grows with the square of the copper area and with the number of layers. Measured on four
cores of a server:

| Board | Ports | Unknowns | Memory | Time |
|---|---|---|---|---|
| Buck converter of the example, 52 × 36 mm, 2 layers, nets of the power stage | 6 | 3,922 | 1.2 GB | 6 s |
| Half bridge of the example, 60 × 40 mm, 2 layers | 3 | 2,399 | below 1 GB | 2 s |
| Board with leaded parts, 160 × 99 mm, 2 layers, nets of the power stage | 3 | 7,523 | 2 GB | 20 s |
| Motor controller of the example, 38.5 × 65 mm, 4 full layers, nets of the power stage | 20 | 18,555 | 12 GB | 5 min |

The first report of a solution takes some seconds more, 16 s for the motor controller. Another signal, distance or standard then takes 10 s.

A computer with 16 GB solves up to about 19,000 unknowns, one with 32 GB 28,000 and one with 64 GB 41,000. Twice the area of the motor
controller has about 48,000 and does not fit. The message then says so. What helps:

- **Only these nets** in the import: the nets of the power stage, which *Find Power Stage* chooses, not the whole board.
- **Only this area**: the half bridges with their capacitors and the ground around them.

The mesh level **Coarse** makes this possible. It simplifies the outlines of the copper by up to a third of a triangle, more in three
steps when the board is large, and keeps what counts for the emission: nets never touch, slots stay open, and the mesh is fine at
the ports and in narrow gaps. Compared with *Fast*:

- the half bridge of the example: at most 0.2 dB at every peak;
- a loop above a ground plane with a slot of 5 mm: 0.7 to 2 dB more, so on the safe side;
- the motor controller in three meshes, 13,000 to 19,000 unknowns: 0.3 to 1.4 dB at the highest peaks.

For S-parameters use *Fast* or *Accurate*.

**Vias**: Planar MoM needs about 230 unknowns per via on four layers. The setup option **Thin out vias closer than** solves only one of the vias
that connect the same two copper areas closer together than the given distance; the EMC test sets it to 4 mm on boards with more than 40
vias. On a test board with 138 vias, 12 mm left 34 of them; the emission differed by at most 0.22 dB from the same board drawn with 44
vias.

## With an AI assistant

[Chapter 22 of the tutorial](TUTORIAL.md#22-the-emc-check-with-an-ai-assistant) shows a whole conversation. Through [MCP](MCP.md) an assistant does the
same: `read_board` shows the parts, the nets and the power stage of a board file, `import_pcb` with
`power_stage=true` imports it, `emc_test` makes the test of a standard and gives the verdict, `read_waveform` measures the file of an
oscilloscope, and `set_signals` sets the levels and edges. The skill *emc-board* of the [plugin](../claude-plugin/README.md) tells the
assistant what to ask you, since only you know the product, its use and the switching, and what to say about the limits of the result.
