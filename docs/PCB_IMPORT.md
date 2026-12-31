# PCB import (KiCad, ODB++, Gerber, Excellon)

**File > Import PCB (KiCad, ODB++, Gerber, Excellon)...** (also in the Modeler menu and as *Import PCB* in the ribbon)
turns a KiCad board, an ODB++ job or the manufacturing files of a board into a simulation model: the stackup with its `stk_` variables,
the substrate in the board shape, the copper of every layer, the vias and the holes.

The rule of the import: **what is loaded is simulated**. Solder mask, legend (silkscreen), paste and files
that are not matched to a copper layer are not loaded, and the import report names each of them. Nothing
is folded silently into other values.

## Files

Which file to take, best first:

1. **The KiCad board** (`.kicad_pcb`), if the board was drawn in KiCad: nets, pads for ports and the stackup, without
   an export in between.
2. **An ODB++ job** from Altium Designer and other layout tools: also nets and pads, and the stackup when the job has it.
3. **Gerber and drill files**, if there is neither: copper and holes only, no nets and no pads. The stackup needs a job
   file (`.gbrjob`).

Add single files, a folder or a zip archive. Read are:

| File | What is read |
|---|---|
| KiCad board (.kicad_pcb), see [below](#kicad-boards) | copper of every layer with its nets (pads, tracks, arcs, vias, filled zones, copper text and graphics), holes and slots incl. blind/buried, outline with cut-outs, stackup (thicknesses, εr, tan δ, core/prepreg) |
| ODB++ job (.tgz, .tar.gz, .tar, .zip or its folder), see [below](#odb-jobs) | copper of every layer with its nets (lines, arcs, pads, surfaces, standard symbols and those of the job, positive and negative), the pads of the parts, holes and slots incl. blind/buried, board profile with cut-outs, stackup when the job has thicknesses |
| Gerber X2 and RS-274X | apertures C, R, O, P (with holes), aperture macros (primitives 1, 2/20, 21, 22, 4, 5, 6, 7, variables and arithmetic), block apertures (AB), flashes, lines, arcs (G75 and single quadrant G74), regions with several contours and cut-ins, clear polarity, LM/LR/LS, step and repeat; deprecated: G70/G71, G90/G91, G54/G55, MI/OF/SF, trailing zero omission, coordinates without an operation code |
| Excellon | METRIC/INCH, LZ/TZ, `FILE_FORMAT`, tool table, hits, G85 slots, routed slots (G00/M15/G01/M16), plated/non-plated per tool (KiCad `;TYPE=`), the layer span of the X2 comment (`Plated,1,2,Blind`) |
| Gerber job file (.gbrjob) | stackup (thicknesses, εr, tan δ, materials), board thickness, which file is which layer |

What each file is comes from, in this order: its X2 attribute (`%TF.FileFunction%`), the job file, the usual
file names (KiCad `-F_Cu`, `-In1_Cu`, `-B_Cu`, `-Edge_Cuts`; Altium/Protel `.GTL`, `.GBL`, `.G1`, `.GKO`;
Eagle `.cmp`, `.sol`). The column *Found by* says which; every entry can be changed. One file per copper
layer: giving a layer to a file takes it from the file that had it.

## KiCad boards

The board file (KiCad 7 to 10) needs no plotting and says more than its Gerber files:

* **Nets**: copper objects carry the net in their name (`F_Cu_GND_3`). *Only these nets* imports the copper and
  the plated holes of the named nets (`GND, /RF/*`); `*` and `?` stand for any characters. Nothing of the other
  nets is in the model, also not their holes in the substrate, so name the reference planes too. Copper drawn
  without a net (a printed antenna, a solder jumper) comes along where it touches a named net.
* **Stackup**: from *Board Setup > Physical Stackup*, always with εr and tan δ. (KiCad writes them into the Gerber
  job file only for boards marked as impedance controlled.) Without a stackup a usual stack is assumed.
* **Zones** are taken as they are filled in the file. Fill them (key **B**) and save before the import; a zone
  without a fill is reported, its copper is missing.
* Copper of different nets that touches (net ties, shorts, a zone filled before the last changes) is one object, and
  the report names the nets.
* Back-drills, counterbores, countersinks and castellated edges are made as plain holes, with a warning.
* A board saved by KiCad 5 or older is refused, since copper would be missing: open it in a newer KiCad, save it and import that file.

Gerber and drill files in the same folder are not used, the board has everything they say.

### Ports on pads

*Ports on pads* in the import dialog lists the pads on the imported nets by part, pad number and net, with a filter. Every
checked pad gets a **Lumped Port** of 50 Ω, already in place: a vertical sheet from the pad to the nearest copper
layer below it (above it for a pad on the bottom) that has the *Reference net* there, with the integration line from the
plane to the pad. The reference net is one for all ports, `GND` when the board has it. The preview shows the ports as
orange lines on the pads, and the report names the edge and the layer of each. In MCP `import_pcb` they are
`ports` (`["J1.1", "U3.12"]`) and `reference_net`. Where a part has several pads of one number, they are called
`J1.2#1`, `J1.2#2` ..., counted from the top left.

* **Edge**: the port sits on the inner edge of the pad, towards the middle of the part, as in the board view of a
  circuit. At the end of a long row of pins two edges face the middle; the port takes the short edge, across the lead
  (on a pad about as long as wide the one with more room before the next pin). On a connector the middle of the part does not tell the edge (a single pad, or a signal pad with
  ground pads around it): there it is the edge opposite to the one the track leaves the pad at, so the port sits at
  the end of the line. Without tracks, the copper that goes on from the pad counts.
* **Width**: the straight part of the pad edge, so the whole edge of a rectangular pad. On round and oval pads the
  port is half as wide as the pad and sits just inside its edge, where the copper is wide enough (*Planar MoM* does
  not take such a port, it needs a straight edge).
* **No port** is made, and the report says so, for: through-hole pads, pads outside the import area or on a net that is not
  imported, no copper of the reference net under the whole pad edge, other copper between the pad and the plane, a
  plated hole through the place of the port, pads of a shape with no edge to sit on, and connector pads where nothing tells the edge.

**Between two pads.** Select two pads of a part in the list (Ctrl + click) and press *Port between the two selected
pads*, e.g. where a series capacitor sits. In MCP a pair of pads is such a port: `["J1.1", ["C1.1", "C1.2"]]`. The port is a
flat sheet in the gap between the two pads, on the face of the copper towards the board, with the integration line from the
second pad to the first. It needs no reference net.

* **Width**: the straight part of the two edges that face each other, as far as both have it. On round and oval pads
  the port is half as wide as the narrower pad and follows the round copper.
* **Other copper in the gap**: where a track or a zone reaches into the gap beside the port, the port gets narrower
  and keeps away from it. Where the zone around one of the pads comes closer than the pad, the port ends at the zone.
  The report says both.
* **Copper under the part**, such as a ground area that fills the space between the pads of a capacitor: the port goes to the place at the
  pads or right beside them where the copper of the two nets comes closest. The report gives its length and width.
* **Copper of another net that runs through between the pads**, such as a strip of ground under a transistor: the part bridges it, a flat
  port cannot. The import leaves the copper out under the part and the report says how much. It does so only where this copper stays in one
  piece. Where a track would be cut in two or a pad or a via lies there, the port is not made.
* **Pins through the board**, such as those of a TO-247 transistor or a film capacitor: the port lies between the two pins on the outer layer that
  has the wider place for it, and on an inner one when the copper on both outer layers is in the way. The round copper is cut to a straight
  edge there. The leads and the body above the board are not in the model. The loop that they form adds to the inductance and to the emission,
  so the report names these parts.
* **No port** is made, and the report says so, for: pads of different parts or on different layers, two pads on
  one net, pads that do not face each other or are turned against each other, copper that joins the two pads, a plated
  hole in the gap, and a gap with less than half of its width free.
* *Planar MoM* takes these ports with the setup option *Board: As drawn* and the copper as sheets. With *Board: Infinite* it
  needs a ground plane below the port.

The import makes no air region: add one before the solve, so that the ports lie inside the model.

### Find Power Stage

For the [radiated emission](EMISSION.md) of a switching converter, *Find Power Stage* in the import dialog chooses the nets and the ports of a
KiCad or ODB++ board. It looks for half bridges: a net that one part joins to a supply (a net with capacitors to ground) and another part to
the return of this supply. Then

* **Only these nets** has the nets that carry the power: the supplies, the switching nodes, the returns with their shunts, and ground. Nothing of
  the other nets comes into the model;
* there is a **port** across every switch, every shunt and the capacitors of the supply, up to the twelve nearest to the switches;
* after the import the ports have their **signals**: the high sides as currents, the low sides as voltages, all named after their half bridge.
  Their levels and edges stay empty, only you know them, and Hertzon asks for them. Capacitors and shunts have their value from the board, with usual
  parasitics where it says nothing: 5 mΩ and 0.8 nH for a capacitor, 1 mΩ and 0.5 nH for a shunt. With leads through the board it is 1 nH for each
  millimetre between the pins, and 20 mΩ for a capacitor;
* an empty design becomes a *Planar MoM* design.

The dialog says what it found, and what it left out and why. **Read this list, it is a proposal.** Everything can still be changed in the lists of nets
and pads. What to look for:

* The names of the parts tell what they are, as usual in circuit diagrams: Q1 a transistor, U3 an integrated circuit, D2 a diode, C5, R12, L1. On a board
  with other names nothing is found, and a level shifter with wide copper can look like a half bridge.
* A small converter beside the half bridges gets ports without signals, because it switches at another frequency. Look at it in a run of its own.
* A part whose pads lie on both sides of the board gets no port, and one where other copper leaves no place for it. The list names them and says why. A
  switch without a port is missing in the emission: choose two of its pads yourself and press *Port between the two selected pads*.
* An inductor gets no port: at the frequencies of the emission it is nearly open.

In MCP `read_board` shows the parts, the nets and the power stage of a board file, and `import_pcb` takes `power_stage=true`.

KiCad boards are read by the package `kicad-prism-geometry`, which is installed with Hertzon on Windows (x64), Linux
(x86_64) and macOS (Apple silicon). Elsewhere the dialog says that it is missing, and the Gerber files of the board
can be imported instead.

## ODB++ jobs

An ODB++ job holds the whole board in one archive. Altium Designer and most other layout tools write it, KiCad since
version 9. It is read as it is, without unpacking, and gives the same as a KiCad board: copper with its nets, the net
filter, and [ports on pads](#ports-on-pads). The reader is part of Hertzon and runs on every platform.

* **Layers** come from the matrix of the job: signal, power/ground and mixed layers of the board are copper, from top to
  bottom. Drill layers say which copper layers they connect. Solder mask, silkscreen, paste and documentation layers
  are not read.
* **Nets and pads** come from `eda/data` and the component files. A job without them is read like Gerber files,
  without nets and pads.
* **Stackup**: thickness, εr and tan δ from the attributes of the layers (KiCad 10 writes them, KiCad 9 does not) and,
  where they say nothing, from `matrix/stackup.xml`.
  Without thicknesses a usual stack is assumed; check it in the stackup editor.
* **Negative layers** are the board shape without the shapes of the file, up to the edge of the board. Their net is not
  known.
* **Holes** are plated or not as the job says it for each hole, its tool table or its layer name. Paths on a rout layer
  inside the board are slots; those along its edge are left out, the profile has the board shape.
* A job with several boards or a panel: the first single board is read, and the report names the others.
* Reported as missing: text drawn with an ODB++ font, bar codes, unknown symbols, holes that are not round or oval, and
  back-drills.

The reader is checked against jobs of KiCad 9 and 10, which give the same model as the KiCad boards they come from. Jobs
of other tools have not been tested yet: compare the preview with your layout, and please report what differs.

## Stackup

The stackup comes from the job file; without one the design's stackup is used when it has the same number
of copper layers, else a usual stack of 1.6 mm is assumed (and marked as assumed). *Edit stackup...* opens
the stackup editor on it before the import. Each copper layer is made as the stackup's *Model* column
says: a sheet with a *Finite Conductivity* boundary (thickness `stk_<layer>_t`, thin conductor) or solid
copper of the layer thickness.

## Geometry

* **Board shape**: the outline (Profile / Edge.Cuts) with its cut-outs, the centre of the drawn line is the
  board edge. Without an outline file, the extent of the copper. The substrate is one slab per dielectric
  layer in this shape (and a fill slab over each inner copper layer), group *Stackup*.
* **Origin**: the lower left corner of the board (or of the import area) becomes the board origin, or the
  origin of the files (option). The report gives the file point used.
* **Copper**: one covered polyline per copper island, its holes in the *Holes* property, on the coordinate
  system `stk_<layer>` of its layer (group *PCB &lt;layer&gt;*). Without true arcs, arcs and circles are
  made of straight segments (*Segments per circle*, 48 by default).
* **True arcs** (option *True arcs in the copper*, on by default): round pads, track ends, arc tracks,
  clearances and curved edges of the copper become arcs. Shapes are still merged and cut as polygons; then
  corners that lie on one circle in small equal steps become an arc again, everything else stays straight. A
  curve that the CAD tool itself wrote as many short lines becomes an arc too. A shape whose arcs would touch
  themselves or the copper next to it keeps its segments (the report counts them). The board outline stays in
  segments. The model has far fewer edges and its mesh is 10 to 20 % smaller at the same accuracy as
  with 48 segments.
* **Plated holes**: copper cylinders of the finished hole size between the copper layers they connect,
  filled (group *PCB Vias*); plated slots as swept stadiums. They are cut out of the substrate slabs.
* **Non-plated holes**: cut out of the substrate (the hole objects in *PCB Holes* are not in the model).
* **Import area**: Shift + drag in the preview, or the four values. Copper is cut at its edges, holes that
  are not fully inside are left out (and counted in the report).

Importing again replaces the objects of the earlier PCB import, with the ports it made on pads. Changing the stackup later moves and
resizes everything through the `stk_` variables.

## Not yet

True arcs in the board outline (now segments), back-drilled holes, ports from a through-hole pad down to the reference net (between two of
them there are ports, see above).
