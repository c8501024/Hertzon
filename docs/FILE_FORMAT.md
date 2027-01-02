# The project file (`.hzn`), format version 3

What a `.hzn` file contains and how Hertzon reads and writes it, for scripts and other tools. This is a description,
not a frozen specification: the format grows with Hertzon, and this page is updated with it. The code is the
reference: `hertzon/model/design.py` (layout, loading, saving, migration) and `hertzon/model/schema.py` (every property
with its type and default).

The safest way to edit a project from a script is Hertzon's own model, which applies all conversions on loading:

```python
from hertzon.model.design import Project
p = Project.load("Filter.hzn")
p.designs[0].variables["w"] = "1.2mm"
p.save("Filter.hzn")
```

## 1. Layout

A `.hzn` file is one UTF-8 JSON object. Hertzon writes it with `indent=1`, first to `<file>.tmp`, then renames it.
Results are not in the file; they live in the folder `<project>.hznresults/` next to it (see
[RESULT_FILES.md](RESULT_FILES.md)).

```text
{
  "name": "Filter",
  "format": "hertzon-project",
  "version": 3,
  "variables": {"f0": "2.45GHz"},        project variables, used by every design
  "materials": [ ... ],                  materials defined in the project
  "designs":   [ ... ],                  3D and circuit designs
  "open_design": "Filter"                design shown when the project is opened, may be empty
}
```

Almost every value is a **string**, including numbers and booleans (`"1.6mm"`, `"201"`, `"True"`). The few real
JSON numbers and booleans are structural (`version`, `suppressed`, `enabled`, `transparency`, the `face` index,
`sig`, circuit grid coordinates).

**Materials** (`materials`): `{"name", "permittivity", "permeability", "conductivity", "loss_tangent",
"magnetic_loss_tangent", "color", "pec", "library", "description", "dispersion", ...}`, see
`hertzon/model/materials.py`. With `"dispersion"` `"Refractive index"` or `"Sellmeier"` the optical values
`refractive_index`, `extinction`, `sellmeier_b` and `sellmeier_c` take the place of permittivity and loss tangent. Only project materials are stored. An object whose material is not in this list uses
the built-in library material of that name (`copper`, `FR4_epoxy`, `vacuum`, ...).

**A design** has these keys (all of them are written; a file from an older version may lack the newer ones, and
then the default applies):

| key | content |
|---|---|
| `name` | design name, unique in the project |
| `kind` | `"3d"` (default when missing) or `"circuit"` |
| `units` | model length unit: `nm`, `um`, `mm`, `cm`, `m`, `mil`, `in`, ... |
| `settings` | design settings: `SolutionType` (`Modal`, `Terminal`, `Eigenmode`, `Planar MoM`, `Electrostatic`, `DC Conduction`, `Magnetostatic`), auto open region, `MaterialOverride`, `Signals` (JSON text: signals of the ports for the emission, `{"active", "Frequency", "ports": {name: props}, "data": {file: {"t", "columns"}}}`) |
| `variables` | design variables, name → expression |
| `objects` | 3D objects with their modelling history (section 2) |
| `boundaries`, `excitations`, `mesh_ops` | assignments on faces, objects or edges (section 3) |
| `setups` | `{"name", "props", "sweeps": [{"name", "props"}], "eigen"}` |
| `spheres` | far field (infinite sphere) definitions `{"name", "props"}` |
| `emissions` | radiated emission setups (distance, test site, limit line) `{"name", "props"}` |
| `reports`, `field_plots` | `{"name", "kind", "solution", "traces", "props"}`, `{"name", "quantity", "solution", "faces", "objects", "plane", "props"}` |
| `coord_systems` | `{"name", "kind" ("Relative" or "Face"), "reference", "props"}` |
| `field_exprs`, `field_funcs` | named Fields Calculator expressions and user functions |
| `optimizations`, `parametrics` | optimization and parametric setups (the key of the optimizations was `optimetrics` up to Hertzon 0.5.7 and is still read); a parametric setup with `tolerances` is a tolerance setup, and its props `Method`, `Samples`, `Distribution`, `LimitSigmas` and `Seed` are optional (without `Method`: the limits) |
| `working_cs`, `notes` | working coordinate system, free text |
| `stackup` | PCB layer stack or `null` (`hertzon/model/stackup.py`) |
| `components`, `wires` | circuit designs only (section 5) |
| `connectors` | connectors placed at lumped ports of a 3D design |

`solution` strings look like `"Setup1 : Sweep"` or `"Setup1 : LastAdaptive"`.

## 2. Objects and the modelling history

```json
{"name": "Substrate",
 "history": [{"kind": "CreateBox",
              "props": {"Position": "-Wsub/2,0,0", "XSize": "Wsub", "YSize": "Lsub", "ZSize": "h"},
              "suppressed": false}],
 "material": "FR4_epoxy", "solve_inside": true, "model": true, "color": "#5fb3a6",
 "transparency": 0.5, "wireframe": false, "visible": true,
 "consumed_by": null, "group": "", "orientation": "Global"}
```

An object is rebuilt from scratch by running its `history` in order: the first command creates it, every later
command changes it. A command with `"suppressed": true` is skipped. `orientation` names the coordinate system the
first command is written in (`Global` or one of `coord_systems`).

**Create commands:** `CreateBox`, `CreateCylinder`, `CreateSphere`, `CreateCone`, `CreateTorus`,
`CreateRegularPolyhedron`, `CreateRectangle`, `CreateCircle`, `CreateEllipse`, `CreateRegularPolygon`,
`CreatePolyline`, `CreateHelix`, `CreateSpiral`, `CreateEquationCurve`, `CreateBondwire`, `CreateRegion`, `Import`.

**Operations:** `Move`, `Rotate`, `Mirror`, `Scale`, `ThickenSheet`, `SweepAlongVector`, `SweepAroundAxis`,
`SweepAlongPath`, `Cover`, `Unite`, `Subtract`, `Intersect`, `Split`, `Connect`, `Imprint`, `Chamfer`, `Fillet`,
`UncoverFaces`, `KeepFaces`, `KeepEdges`, `SweepFacesAlongNormal`, `KeepBody`, `Section`.

The properties of each command, with their type, default and help text, are in `GEOMETRY` in
`hertzon/model/schema.py`; the property grid in Hertzon is generated from that list, so it is always complete. A few
rules that are not obvious from the names:

- Points and vectors are `"x,y,z"` (each part an expression); lists of points are separated by `;`.
- `Rotate`, `SweepAroundAxis` and `Split` have a `CoordinateSystem` property: their axis, centre or plane are given
  in that system.
- `Unite`, `Subtract`, `Intersect`, `Connect`, `Imprint` and `SweepAlongPath` name their other objects
  in `Tools`, comma separated. A tool object stays in `objects` with `consumed_by` set to the object that used it;
  it is no longer part of the model by itself but is still built from its own history when that operation runs. With
  `KeepOriginals` Hertzon stores copies named `<tool>_tool` as the consumed tools and leaves the originals alone.
- `Chamfer`, `Fillet`, `UncoverFaces`, `KeepFaces`, `KeepEdges` and `SweepFacesAlongNormal` refer to edges, vertices or faces
  by index (`"Edges": "0,3"`), with the same numbering as in section 3.
- File paths (`File` of `Import`, `TouchstoneFile` of lumped components, the files of circuit parts) may be relative
  to the project file. Hertzon resolves them when it opens the file, so a file it saves again holds absolute paths.

## 3. Boundaries, excitations and mesh operations

```json
{"name": "Sym_PerfectH", "kind": "Symmetry",
 "props": {"Type": "Perfect H", "ImpedanceMultiplier": "1"},
 "faces": [{"obj": "AirBox", "face": 0,
            "sig": [0.0, 4.05e-18, 1.30e-18, -1.0, 0.0, 0.0, 0.123264, 1.0]}],
 "objects": [], "edges": [], "enabled": true}
```

The kinds and their properties are `BOUNDARIES`, `EXCITATIONS` and `MESH_OPS` in `schema.py`. The low-frequency
solution types have their own: `STATIC_BOUNDARIES` and `STATIC_EXCITATIONS` (Electrostatic), `STATIC_BOUNDARIES` and
`DC_EXCITATIONS` (DC Conduction), `MS_BOUNDARIES` and `MS_EXCITATIONS` (Magnetostatic). A Planar MoM design uses
`Perfect E`, `Finite Conductivity`, `Lumped Port` and `Wave Port`. The properties of a setup depend on the solution
type in the same way (`setup_props()` in `schema.py`). An assignment selects what it acts on in three lists:

- `objects`: whole objects by name. For a sheet that is the sheet itself; for a solid all of its faces (or its
  volume, for mesh operations inside a selection).
- `faces`: single faces, `{"obj", "face", "sig"}`. `face` is the index of the face in the object as built;
  `face: -1` means the whole object.
- `edges`: single edges, same structure, where `face` holds the **edge** index (the field name is shared).
  Edges are used by `Length Based On Edges` today; their `sig` is not used.

No assignment refers to vertices. Vertex indices appear only in the `Vertices` property of `Chamfer` and `Fillet`
on sheets. A `Face` coordinate system stores its origin and axes as numbers; its `Face` property (`"obj:index"`)
only records where it came from.

**How the indices are numbered.** Faces are numbered in the boundary order the geometry kernel (gmsh with
OpenCASCADE) gives for the built object. Edges are the boundary edges of those faces in that order, each counted
once; vertices follow the edges the same way. The numbering is not designed to be predictable from outside: it
depends on how the object was built and can change when a dimension or an operation changes. To get the index of a
face you need to build the geometry, for example with Hertzon itself.

**`sig`** is what keeps an assignment on its face when the numbering changes. It holds 8 numbers:
`[cx, cy, cz, nx, ny, nz, area, flatness]`: the face centre in metres (global coordinates), the mean unit normal,
the area in m², and a flatness from 1 (plane) to about 0 (closed curved face such as a cylinder side). After every
rebuild of the geometry in the Hertzon window, Hertzon compares each stored `sig` with the faces of the object: faces with a different orientation are
excluded (for curved faces the flatness is compared instead of the normal), and the rest are scored by the distance
of the centres (relative to the object size), the ratio of the areas and the normal. The stored index is kept
unless another face matches clearly better, then the reference moves to it and Hertzon reports the move in the
message window. If no face matches, the reference stays and Hertzon warns. An empty `sig: []` is allowed: Hertzon
fills it from the face at that index at the next rebuild. Code: `hertzon/model/facetrack.py`.

**Points that belong to an object.** `IntegrationLine` (and `IntegrationLine2`, `IntegrationLine3`, ... for further
port modes) and `UVector` are `"start;end"` point pairs given in the coordinates of the owning object **as created**
(in model units): the object's `orientation` and its `Move`, `Rotate`, `Mirror` and `Scale` operations are applied
to them, so the line moves with the object. The owner is the first object of the assignment's `faces`, `objects`
or `edges`. When a file is opened, integration lines given as plain numbers on a rectangle or box whose position or
size depends on variables are rewritten as expressions of that position and size, so that they follow the sheet; the
points stay where they are. Code: `hertzon/model/objframe.py`.

## 4. Units, expressions and variables

Every property is an expression string, evaluated with the variables:

- A number may carry a unit right after it: `10mm`, `0.5 mm`, `2.4GHz`, `45deg`, `50ohm`, `1pF`, `35um`, `5mil`.
  Length units: `fm pm nm um mm cm dm m meter km mil in ft`; frequency: `Hz kHz MHz GHz THz`; angle:
  `deg degree rad`; others: `ohm kOhm MOhm V mV A mA nH pH uH H fF pF nF uF ...` (`hertzon/model/expr.py`).
- A plain number means: model units (`units` of the design) for a length, GHz for a frequency, degrees for an
  angle. A ratio of two lengths (`a/b`) has no unit.
- A reference impedance (`Impedance` of a lumped port, `RenormImpedance` of a wave port) may be complex:
  `12-150j ohm`.
- Operators `+ - * / ^ ** %`, comparisons, `and`, `or`, `not`; functions `sin cos tan asin acos atan atan2 sinh cosh
  tanh sqrt exp ln log log10 pow abs sign min max floor ceil round if(cond, a, b) even odd`; constants `pi`, `c0`,
  `e0`, `u0`. Trigonometric functions take radians (`45deg` is converted).
- Variables are names in the project's or the design's `variables`; their values are expressions and may use other
  variables. If both define the same name, the design variable wins. Circular references are an error.
- Booleans are `"True"` / `"False"`; choices are written as the text shown in Hertzon (`"Perfect H"`).

## 5. Circuit designs

A circuit design has `"kind": "circuit"` and uses `components`, `wires`, `variables` and `setups`:

```json
{"name": "RF_in", "type": "PORT", "x": 0, "y": 40, "rot": 0, "mirror": false,
 "props": {"Num": "1", "Z0": "50ohm"}}
{"points": [[0, 0], [60, 0]]}
```

Coordinates are integers on the schematic grid (10 units per grid step). Each type has its pins at fixed offsets
from `x, y`, mirrored top to bottom when `mirror` is set and then rotated by `rot` (0, 90, 180, 270). Pins and wire
points on the same grid point are connected, a wire connects all of its points, and net labels (`LABEL`) with the
same `Net` are connected. Microstrip and stripline parts name their substrate (`SUBST`) in `Subst`. An `EM` block
uses a 3D design of the same project (`Design`, `Solution`), an `SNP` block a Touchstone file. The types, their
pins and properties are `TYPES` in `hertzon/model/circuit.py`.

## 6. `version`

`"format": "hertzon-project"` identifies the file; `version` is the format version, today **3** (since the version
after Hertzon 0.5.7). A file without `version` is version 1.

The number changes only when data that is already in files has to be read differently, so that an old reader
would build a different model from it. That happened twice. From 1 to 2 (Hertzon 0.3.11): integration lines and U vectors moved from
global coordinates to the coordinates of their object, and `ThickenSheet` got an explicit direction. When Hertzon
opens a version 1 file, it converts the points and sets `ReverseDirection` where the old normal pointed the other
way, so the model stays the same.

From 2 to 3: the solver applies the `ImpedanceMultiplier` of a `Symmetry` boundary to the ports the plane cuts. It had no
effect before, so Hertzon sets it to 1 when it opens an older file, and the results stay the same. The old value is kept as
`_ImpedanceMultiplier`, which only serves to recognize the stored solutions. A script that writes another multiplier than 1
has to write version 3. An older file is written as version 3 when it is saved.

Hertzon does not refuse a file with a higher version number today, so a reader should check `version` itself.

## 7. New fields without a version change

New fields without a version change are the normal case. New keys, new properties of a command or assignment, new kinds and new choice
values appear **without** a version change, together with a default that reproduces the old behaviour when they are
missing. Older files simply lack them (for example `open_design` in
the project or `connectors` in designs). A few small renames are also handled on loading without a version change, for example `Width`/`Height`
of `CreateRectangle` becoming `XSize`/`YSize`/`ZSize`, `optimetrics` of a design becoming `optimizations`, or renamed
values of `RefinementMethod`. Keys that start
with `_` (such as `_BasisNames` in a setup) are internal markers of such conversions; please keep them.

So a program that edits `.hzn` files should keep everything it does not recognise and write it back unchanged.

What Hertzon itself does with keys it does not know:

- Unknown keys **inside** `props` and `settings` are kept and saved again.
- Unknown keys at the other levels (project, design, object, command, assignment, setup, material, stackup, ...) are
  ignored when loading and are gone after Hertzon saves the file.
- An unknown key inside a face or edge reference, a report or a field plot makes loading fail.
- A circuit component of an unknown `type` is dropped.

There is no reserved place for data of other tools in the file yet.
