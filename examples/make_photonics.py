"""Creates the examples of integrated optics, examples/Photonics_*.hzn (docs/PHOTONICS.md):

* StripWaveguide: a silicon strip (500 nm x 220 nm) in SiO2 with a wave port at both ends, and the two modes of the
  cross-section of a directional coupler.
* RibWaveguide: the same strip on a slab of 90 nm, effective and group index, and the index against the width.
* NitrideWaveguide: silicon nitride, 1 um x 400 nm, with its quasi-TE and quasi-TM mode around 1550 nm and 1310 nm.
* Bend90: a bend of 90 degrees with a radius of 2 um and its loss.
* DirectionalCoupler: two strips with a gap of 100 nm and S-bends to four ports, half of the power in each output.
* RingResonator: a ring with a radius of 2.5 um between two straight strips and its resonances from 1500 to 1600 nm.
* GratingMirror: silicon bars in air every 650 nm, a mirror for light polarized across them from 1370 to 1660 nm.
* Interferometer: a circuit design of grating couplers, a splitter, two arms with a heater and a directional coupler.
* LargeRing: a ring with a radius of 10 um as a circuit of its coupling region, solved in 3D, and two waveguides.

The bend, the coupler and the rings are half models: their fields are symmetric about the middle plane of the silicon. The
grating is one cell of a periodic structure.

Run: python examples/make_photonics.py
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from hertzon.model import schema  # noqa: E402
from hertzon.model.circuit import TYPES, Component, Wire, optical_sweep, pins  # noqa: E402
from hertzon.model.design import (Assignment, Command, Design, FaceRef, FieldPlot, ParametricSetup, Project,  # noqa: E402
                                  Report, Setup, Sweep, circuit_setup)

SILICON, SILICA, NITRIDE = "silicon_optical", "silica_optical", "silicon_nitride_optical"
COLORS = {SILICON: "#7d7fa6", SILICA: "#bcd8e8", NITRIDE: "#6fa58d"}


def solid(d: Design, name: str, material: str, kind: str = "CreateBox", **props) -> None:
    o = d.add_object(kind, name=name, material=material, **props)
    o.color, o.transparency = COLORS[material], 0.85 if material == SILICA else 0.0


def port(d: Design, number: int, modes: int = 1, name: str = "", **rect) -> None:
    """A wave port on a rectangle of its own. With several modes the name of the port is in the traces: S(Out_M1,In_M1)."""
    sheet = d.add_object("CreateRectangle", name=f"PortFace{number}", **rect)
    sheet.transparency = 0.8
    q = schema.defaults(schema.EXCITATIONS["Wave Port"])
    q.update(PortNumber=str(number), NumberOfModes=str(modes))
    d.excitations.append(Assignment(name or str(number), "Wave Port", q, objects=[sheet.name]))


def mesh(d: Design, cores: list[str], core: str, cladding: str, around: str = "Cladding") -> None:
    """The longest edges in the cores and in the cladding, whose field decays within about 130 nm."""
    for name, size, objects in (("Core_Mesh", core, cores), (f"{around}_Mesh", cladding, [around])):
        q = schema.defaults(schema.MESH_OPS["Length Based Inside Selection"])
        q.update(MaxLength=size)
        d.mesh_ops.append(Assignment(name, "Length Based Inside Selection", q, objects=objects))


def face_centers(d: Design, project: Project | None = None):
    """The middle of each face of the cladding in metres."""
    from hertzon.kernel import occ as K
    from hertzon.solver import scaling
    K.ensure_gmsh("make_photonics")
    _, tess = K.draw(d, scaling.enlarged(d, d.evaluator(project)), ["Cladding"])
    return tess["Cladding"].face_center


def boundary(d: Design, name: str, kind: str, sides: str | list[int], **props) -> None:
    """A boundary on the faces of the cladding named by their outward direction ("-x +x +z") or by their number."""
    faces = sides
    if isinstance(sides, str):
        center, faces = face_centers(d), []
        for side in sides.split():
            axis, sign = "xyz".index(side[1]), 1 if side[0] == "+" else -1
            faces.append(max(range(len(center)), key=lambda i: sign * center[i][axis]))
    q = schema.defaults(schema.BOUNDARIES[kind])
    q.update(props)
    d.boundaries.append(Assignment(name, kind, q, faces=[FaceRef("Cladding", i) for i in faces]))


def setup(d: Design, wavelength: str, start: str, stop: str, step: str, **props) -> None:
    st = Setup("Setup1")
    st.props.update(Frequency=wavelength, **props)
    sw = Sweep("Sweep")
    sw.props.update(SweepType="Discrete", Distribution="Linear Step", Start=start, Stop=stop, Step=step)
    st.sweeps.append(sw)
    d.setups.append(st)


def report(d: Design, name: str, *traces: str) -> None:
    d.reports.append(Report(name=name, kind="Rectangular", solution="Setup1 : Sweep", traces=list(traces)))


def parametric(d: Design, name: str, variable: str, steps: tuple[str, str, str], title: str, trace: str) -> None:
    """A parametric sweep of a size and the report of TRACE over that size."""
    sweep = dict(zip(("start", "stop", "step"), steps), variable=variable, type="Linear step", sync="")
    calc = {"calc": trace, "solution": "Setup1 : LastAdaptive", "func": "Value", "start": "", "stop": ""}
    d.parametrics.append(ParametricSetup(name, sweeps=[sweep], setups=["Setup1"], calcs=[calc]))
    d.reports.append(Report(name=title, kind="Rectangular", solution="Setup1 : LastAdaptive", traces=[trace],
                            props={"families": name, "family_x": f"var:{variable}"}))


def field_plot(d: Design, name: str = "Mag_E_Chip", plane: str = "XY@0", excitation: str = "1") -> None:
    fp = FieldPlot(name, "Mag_E", "Setup1 : LastAdaptive", plane=plane)
    fp.props.update(port=excitation, freq="0", phase="0")
    d.field_plots.append(fp)


def waveguide(d: Design, cores: list[tuple[str, str]], modes: int, ports: int, sizes: tuple[str, str],
              material: str = SILICON, **variables) -> None:
    """A cladding of box_x by box_z, straight cores (name, x of the left side) along y and wave ports over the whole
    cross-section."""
    d.units = "um"
    d.variables.update({"w": "500nm", "h": "220nm", "len": "1um", "box_x": "3um", "box_z": "3um", **variables})
    solid(d, "Cladding", SILICA, Position="-box_x/2,0um,-box_z/2", XSize="box_x", YSize="len", ZSize="box_z")
    for name, x in cores:
        solid(d, name, material, Position=f"{x},0um,-h/2", XSize="w", YSize="len", ZSize="h")
    if "slab" in variables:
        solid(d, "Slab", material, Position="-box_x/2,0um,-h/2", XSize="box_x", YSize="len", ZSize="slab")
    for i, y in list(enumerate(("0um", "len"), 1))[:ports]:
        port(d, i, modes, Position=f"-box_x/2,{y},-box_z/2", Axis="Y", XSize="box_x", ZSize="box_z")
    mesh(d, [o.name for o in d.objects if o.material == material], *sizes)


def strip() -> Project:
    p = Project("Photonics_StripWaveguide")
    d = p.designs[0]
    d.name = "Strip"
    waveguide(d, [("Core", "-w/2")], 1, 2, ("90nm", "200nm"))
    boundary(d, "Open", "Radiation", "-x +x -z +z")
    setup(d, "1550nm", "1500nm", "1600nm", "20nm", MaximumPasses="4", MaximumDeltaS="0.02")
    report(d, "Transmission", "dB(S(2,1))", "dB(S(1,1))")
    report(d, "Effective Index", "re(Neff(1))")
    report(d, "Group Index", "Ng(1)")
    c = Design(name="Coupler_Modes")
    waveguide(c, [("Core1", "-gap/2-w"), ("Core2", "gap/2")], 2, 1, ("60nm", "150nm"), gap="200nm", len="0.3um",
              box_x="4um")
    setup(c, "1550nm", "1500nm", "1600nm", "20nm", PortsOnly="True")
    report(c, "Index Difference", "re(Neff(1))-re(Neff(2))")
    p.designs.append(c)
    return p


def rib() -> Project:
    p = Project("Photonics_RibWaveguide")
    d = p.designs[0]
    d.name = "Rib"
    waveguide(d, [("Core", "-w/2")], 1, 1, ("50nm", "120nm"), slab="90nm", len="0.3um", box_x="4um", box_z="2um")
    setup(d, "1550nm", "1500nm", "1600nm", "20nm", PortsOnly="True")
    report(d, "Effective Index", "re(Neff(1))")
    report(d, "Group Index", "Ng(1)")
    parametric(d, "Width", "w", ("350nm", "650nm", "50nm"), "Index over Width", "re(Neff(1))")
    return p


def nitride() -> Project:
    p = Project("Photonics_NitrideWaveguide")
    p.designs.clear()
    for name, band in (("C_Band", ("1550nm", "1530nm", "1570nm", "10nm")),
                       ("O_Band", ("1310nm", "1290nm", "1330nm", "10nm"))):
        d = Design(name=name)
        waveguide(d, [("Core", "-w/2")], 2, 1, ("100nm", "150nm"), NITRIDE, w="1um", h="400nm", len="0.3um",
                  box_x="5um", box_z="4um")
        setup(d, *band, PortsOnly="True")
        report(d, "Effective Index", "re(Neff(1))", "re(Neff(2))")
        report(d, "Group Index", "Ng(1)", "Ng(2)")
        p.designs.append(d)
    return p


def arc(d: Design, name: str, position: str, angle: str, center: str) -> None:
    """A bent piece of the core: the cross-section at POSITION (on a face across y) turned about a vertical axis."""
    solid(d, name, SILICON, "CreateRectangle", Position=position, Axis="Y", XSize="w", ZSize="h/2")
    d.obj(name).history.append(Command.new("SweepAroundAxis", Axis="Z", Angle=angle, Center=center))


def unite(d: Design, core: str, tools: list[str]) -> None:
    d.obj(core).history.append(Command.new("Unite", Tools=",".join(tools)))
    for name in tools:
        d.obj(name).consumed_by = core


def bend() -> Project:
    """In along +y at x = 0, out along +x. Each port has eight modes: that of the strip and the seven that the cladding
    guides behind the port face, which absorb the light the bend has radiated towards the port."""
    p = Project("Photonics_Bend90")
    d = p.designs[0]
    d.name = "Bend"
    d.units = "um"
    d.variables.update({"R": "2um", "w": "500nm", "h": "220nm", "straight": "0.4um", "side": "1.2um",
                        "height": "0.9um", "port_w": "1.6um"})
    solid(d, "Cladding", SILICA, Position="-side,0um,0um", XSize="side+R+straight", YSize="straight+R+side",
          ZSize="height")
    solid(d, "Core", SILICON, Position="-w/2,0um,0um", XSize="w", YSize="straight", ZSize="h/2")
    arc(d, "Arc", "-w/2,straight,0um", "-90deg", "R,straight,0um")
    solid(d, "Out", SILICON, Position="R,straight+R-w/2,0um", XSize="straight", YSize="w", ZSize="h/2")
    unite(d, "Core", ["Arc", "Out"])
    port(d, 1, 8, "In", Position="-port_w/2,0um,0um", Axis="Y", XSize="port_w", ZSize="port_w/2")
    port(d, 2, 8, "Out", Position="R+straight,straight+R-port_w/2,0um", Axis="X", YSize="port_w", ZSize="port_w/2")
    mesh(d, ["Core"], "90nm", "200nm")
    boundary(d, "Open", "Radiation", "-x +x -y +y +z")
    boundary(d, "Middle", "Symmetry", "-z", Type="Perfect H")
    setup(d, "1550nm", "1500nm", "1600nm", "25nm", MaximumPasses="3", MaximumDeltaS="0.02")
    report(d, "Bend Loss", "-dB(S(Out_M1,In_M1))")
    report(d, "Reflection", "dB(S(In_M1,In_M1))")
    field_plot(d)
    parametric(d, "Radius", "R", ("1um", "3um", "0.5um"), "Loss over Radius", "-dB(S(Out_M1,In_M1))")
    return p


def coupler() -> Project:
    """Ports 1 (in) and 2 (through) at the left guide, 3 (cross) and 4 (isolated) at the right one. Each guide has two
    S-bends of two arcs with the angle theta."""
    p = Project("Photonics_DirectionalCoupler")
    d = p.designs[0]
    d.name = "Coupler"
    d.units = "um"
    d.variables.update({"w": "450nm", "h": "220nm", "gap": "100nm", "Lc": "3.3um", "R": "3um", "theta": "24deg",
                        "straight": "0.2um", "side": "1um", "height": "0.8um",
                        "x_c": "gap/2+w/2", "x_p": "x_c+2*R*(1-cos(theta))",        # middle of a guide, of its ports
                        "y_p": "Lc/2+2*R*sin(theta)", "X": "x_p+w/2+side", "Y": "y_p+straight"})
    solid(d, "Cladding", SILICA, Position="-X,-Y,0um", XSize="2*X", YSize="2*Y", ZSize="height")
    for guide, s in (("Left", "-1"), ("Right", "1")):
        solid(d, guide, SILICON, Position=f"{s}*x_c-w/2,-Lc/2,0um", XSize="w", YSize="Lc", ZSize="h/2")
        tools = []
        for end, e in (("In", "-1"), ("Out", "1")):
            angle = f"{-int(s) * int(e)}*theta"
            arc(d, f"{guide}{end}1", f"{s}*x_c-w/2,{e}*Lc/2,0um", angle, f"{s}*(x_c+R),{e}*Lc/2,0um")
            arc(d, f"{guide}{end}2", f"{s}*x_p-w/2,{e}*y_p,0um", angle, f"{s}*(x_p-R),{e}*y_p,0um")
            solid(d, f"{guide}{end}3", SILICON, Position=f"{s}*x_p-w/2,{e}*y_p,0um", XSize="w",
                  YSize=f"{e}*straight", ZSize="h/2")
            tools += [f"{guide}{end}{i}" for i in (1, 2, 3)]
        unite(d, guide, tools)
    for i, (x, y) in enumerate((("-X", "-Y"), ("-X", "Y"), ("0um", "Y"), ("0um", "-Y")), 1):
        port(d, i, Position=f"{x},{y},0um", Axis="Y", XSize="X", ZSize="height")
    mesh(d, ["Left", "Right"], "80nm", "180nm")
    boundary(d, "Open", "Radiation", "-x +x +z")
    boundary(d, "Middle", "Symmetry", "-z", Type="Perfect H")
    setup(d, "1550nm", "1500nm", "1600nm", "25nm", MaximumPasses="2", MaximumDeltaS="0.02")
    report(d, "Outputs", "dB(S(2,1))", "dB(S(3,1))")
    report(d, "Coupled Part", "mag(S(3,1))^2/(mag(S(2,1))^2+mag(S(3,1))^2)")
    report(d, "Loss", "-10*log10(mag(S(2,1))^2+mag(S(3,1))^2)")
    field_plot(d)
    return p


def ring() -> Project:
    """Ports 1 (in) and 2 (through) at the left guide. At a resonance the light leaves through the ring at port 4 (drop). The
    sweep solves about 25 wavelengths and finds the narrow resonances between them."""
    p = Project("Photonics_RingResonator")
    d = p.designs[0]
    d.name = "Ring"
    d.units = "um"
    d.variables.update({"R": "2.5um", "w": "450nm", "h": "220nm", "gap": "100nm", "side": "0.9um", "height": "0.8um",
                        "x_g": "R+w+gap", "X": "x_g+w/2+side", "Y": "R+w/2+side"})
    solid(d, "Cladding", SILICA, Position="-X,-Y,0um", XSize="2*X", YSize="2*Y", ZSize="height")
    for name, radius in (("Ring", "R+w/2"), ("Hole", "R-w/2")):
        solid(d, name, SILICON, "CreateCylinder", CenterPosition="0um,0um,0um", Axis="Z", Radius=radius, Height="h/2")
    d.obj("Ring").history.append(Command.new("Subtract", Tools="Hole", KeepOriginals="False"))
    d.obj("Hole").consumed_by = "Ring"
    for guide, s in (("Left", "-1"), ("Right", "1")):
        solid(d, guide, SILICON, Position=f"{s}*x_g-w/2,-Y,0um", XSize="w", YSize="2*Y", ZSize="h/2")
    for i, (x, y) in enumerate((("-X", "-Y"), ("-X", "Y"), ("0um", "Y"), ("0um", "-Y")), 1):
        port(d, i, Position=f"{x},{y},0um", Axis="Y", XSize="X", ZSize="height")
    mesh(d, ["Ring", "Left", "Right"], "90nm", "200nm")
    boundary(d, "Open", "Radiation", "-x +x +z")
    boundary(d, "Middle", "Symmetry", "-z", Type="Perfect H")
    setup(d, "1546.3nm", "1500nm", "1600nm", "0.1nm", MaximumPasses="1")
    d.setups[0].sweeps[0].props["SweepType"] = "Interpolating"
    report(d, "Through and Drop", "dB(S(2,1))", "dB(S(4,1))")
    field_plot(d)
    return p


def grating() -> Project:
    """One period P of bars along y, and a short piece of their length. The side faces repeat the cell, and the Floquet ports
    below and above bring the light with E along the bars (TE00) and across them (TM00)."""
    p = Project("Photonics_GratingMirror")
    d = p.designs[0]
    d.name = "Grating"
    d.units = "um"
    d.variables.update({"P": "650nm", "w": "420nm", "h": "400nm", "len": "150nm", "air": "0.8um", "scan_theta": "0deg"})
    d.add_object("CreateBox", name="Cell", material="vacuum", Position="-P/2,-len/2,-air", XSize="P", YSize="len",
                 ZSize="2*air+h").transparency = 0.9
    solid(d, "Bar", SILICON, Position="-w/2,-len/2,0um", XSize="w", YSize="len", ZSize="h")

    def sheet(name: str, position: str, axis: str, **size) -> list[str]:
        o = d.add_object("CreateRectangle", name=name, Position=position, Axis=axis, **size)
        o.transparency = 0.9
        return [o.name]

    for name, corner, end, axis, size in (
            ("Primary_X", "-P/2,-len/2,-air", "-P/2,len/2,-air", "X", {"YSize": "len"}),
            ("Secondary_X", "P/2,-len/2,-air", "P/2,len/2,-air", "X", {"YSize": "len"}),
            ("Primary_Y", "-P/2,-len/2,-air", "P/2,-len/2,-air", "Y", {"XSize": "P"}),
            ("Secondary_Y", "-P/2,len/2,-air", "P/2,len/2,-air", "Y", {"XSize": "P"})):
        kind = name[:-2]
        q = schema.defaults(schema.BOUNDARIES[kind])
        q["UVector"] = f"{corner};{end}"
        if kind == "Secondary":
            q.update(Primary=f"Primary_{axis}", ScanTheta="scan_theta")
        faces = sheet(f"Side_{name}", corner, axis, ZSize="2*air+h", **size)
        d.boundaries.append(Assignment(name, kind, q, objects=faces))
    for i, (name, z) in enumerate((("Below", "-air"), ("Above", "air+h")), 1):
        q = schema.defaults(schema.EXCITATIONS["Floquet Port"])
        q.update(PortNumber=str(i), NumberOfModes="2")
        d.excitations.append(Assignment(name, "Floquet Port", q, objects=sheet(f"PortFace{i}", f"-P/2,-len/2,{z}", "Z",
                                                                              XSize="P", YSize="len")))
    mesh(d, ["Bar"], "80nm", "200nm", "Cell")
    setup(d, "1550nm", "1300nm", "1800nm", "10nm", MaximumPasses="3", MaximumDeltaS="0.01")
    report(d, "Reflected Power", "mag(S(Below_TM00,Below_TM00))^2", "mag(S(Below_TE00,Below_TE00))^2")
    report(d, "Transmission", "dB(S(Above_TM00,Below_TM00))", "dB(S(Above_TE00,Below_TE00))")
    field_plot(d, "Mag_E_Cut", "XZ@0", "2")
    return p


def part(d: Design, name: str, kind: str, x: int, y: int, rot: int = 0, **props) -> None:
    d.components.append(Component(name, kind, x, y, rot, {**TYPES[kind].props, **props}))


def join(d: Design, *pairs: str) -> None:
    """Wires between pins ("Split:2 Heater:1"), with their step in the middle, or at the second pin of an upright part."""
    of = {c.name: c for c in d.components}
    for pair in pairs:
        (a, j), (b, k) = (q.split(":") for q in pair.split())
        (x0, y0), (x1, y1) = pins(of[a])[int(j) - 1], pins(of[b])[int(k) - 1]
        x = x1 if of[b].rot % 180 else (x0 + x1) // 20 * 10
        points = [[x0, y0], [x, y0], [x, y1], [x1, y1]] if y0 != y1 else [[x0, y0], [x1, y1]]
        d.wires.append(Wire([q for i, q in enumerate(points) if q not in points[:i]]))


def circuit(name: str, step: str) -> Design:
    """A circuit design that is analyzed from 1500 to 1600 nm."""
    d = Design(name=name, kind="circuit", setups=[circuit_setup()])
    optical_sweep(d)
    d.setups[0].sweeps[0].props["Step"] = step
    return d


def interferometer() -> Project:
    """Light from a fibre goes through two arms of different length and leaves into two fibres, in turn over the wavelength.
    phi is the phase of the heater on one arm: 180 degrees swap the outputs. Index of the strip of Photonics_StripWaveguide."""
    p = Project("Photonics_Interferometer")
    d = circuit("Interferometer", "0.1nm")
    p.designs[:] = [d]
    d.variables.update({"arm": "100um", "dL": "50um", "phi": "0deg"})
    part(d, "P1", "PORT", -480, 40, Num="1")
    part(d, "Fibre_In", "GCOUPLER", -350, 0)
    part(d, "Split", "YSPLIT", -250, 0)
    part(d, "Heater", "PHASE", -130, -80, Phase="phi")
    for name, x, y, length in (("Short", 10, -80, "arm"), ("Long", 10, 80, "arm+dL")):
        part(d, name, "WGUIDE", x, y, L=length, Neff="2.4473", Ng="4.195")
    part(d, "Mix", "DCOUPLER", 150, 0)
    for i, y in ((2, -60), (3, 60)):
        part(d, f"Fibre_{i}", "GCOUPLER", 280, y, 180)
        part(d, f"P{i}", "PORT", 370, y + 40, Num=str(i))
    join(d, "P1:1 Fibre_In:1", "Fibre_In:2 Split:1", "Split:2 Heater:1", "Heater:2 Short:1", "Split:3 Long:1", "Short:2 Mix:1",
         "Long:2 Mix:3", "Mix:2 Fibre_2:2", "Mix:4 Fibre_3:2", "Fibre_2:1 P2:1", "Fibre_3:1 P3:1")
    report(d, "Outputs", "dB(S(2,1))", "dB(S(3,1))")
    return p


def large_ring() -> Project:
    """Only the part of the ring that lies beside the guide is solved in 3D, +-theta of it. In the circuit this region stands
    twice, above and below, with the rest of the ring as waveguides between them. Ports as in the small ring: in at 1, through 2,
    drop 4."""
    p = Project("Photonics_LargeRing")
    p.variables.update({"R": "10um", "theta": "32deg"})
    d = p.designs[0]
    d.name = "Coupling"
    d.units = "um"
    d.variables.update({"w": "450nm", "h": "220nm", "gap": "100nm", "side": "0.8um", "height": "0.8um",
                        "r_i": "R-w/2-side", "r_o": "R+w/2+side",         # the cladding of the ring
                        "x_p": "r_o*sin(theta)", "y_g": "R+w+gap", "Y": "y_g+w/2+side"})
    corner = [f"{s}{r}*sin(theta),{r}*cos(theta)" for s, r in (("-", "r_o"), ("-", "r_i"), ("", "r_i"), ("", "r_o"))]
    outline = ["-x_p,Y", *corner[:2], "0um,r_i", *corner[2:], "x_p,Y"]

    def slab(name: str, material: str, height: str) -> None:
        solid(d, name, material, "CreatePolyline", Points=";".join(q + ",0um" for q in outline), Closed="True", Covered="True")
        d.obj(name).history.append(Command.new("SweepAlongVector", Vector=f"0um,0um,{height}"))

    slab("Cladding", SILICA, "height")
    for name, radius in (("Arc", "R+w/2"), ("Hole", "R-w/2")):
        solid(d, name, SILICON, "CreateCylinder", CenterPosition="0um,0um,0um", Axis="Z", Radius=radius, Height="h/2")
    slab("Region", SILICON, "h/2")
    d.obj("Arc").history += [Command.new("Subtract", Tools="Hole", KeepOriginals="False"),
                             Command.new("Intersect", Tools="Region", KeepOriginals="False")]
    d.obj("Hole").consumed_by = d.obj("Region").consumed_by = "Arc"
    solid(d, "Guide", SILICON, Position="-x_p,y_g-w/2,0um", XSize="2*x_p", YSize="w", ZSize="h/2")
    center, ev = face_centers(d, p), d.evaluator(p)
    of = lambda *at: min(range(len(center)), key=lambda i: sum((c - ev.length(t)) ** 2 for c, t in zip(center[i], at)))  # noqa: E731
    ends = [of(x, y, "height/2") for x, y in (("-x_p", "y_g"), ("x_p", "y_g"), ("-R*sin(theta)", "R*cos(theta)"),
                                              ("R*sin(theta)", "R*cos(theta)"))]
    for i, face in enumerate(ends, 1):                      # the cladding ends across the guide and across the ring
        q = schema.defaults(schema.EXCITATIONS["Wave Port"])
        q["PortNumber"] = str(i)
        d.excitations.append(Assignment(str(i), "Wave Port", q, faces=[FaceRef("Cladding", face)]))
    middle = of("0um", "R", "0um")
    boundary(d, "Open", "Radiation", [i for i in range(len(center)) if i not in (*ends, middle)])
    boundary(d, "Middle", "Symmetry", [middle], Type="Perfect H")
    mesh(d, ["Arc", "Guide"], "60nm", "200nm")
    setup(d, "1550nm", "1500nm", "1600nm", "0.2nm", MaximumPasses="1")
    d.setups[0].sweeps[0].props["SweepType"] = "Interpolating"
    report(d, "Coupled Power", "mag(S(4,1))^2")
    field_plot(d)

    c = circuit("Ring", "0.01nm")
    p.designs.append(c)
    for name, y, rot in (("Upper", -140, 0), ("Lower", 140, 180)):
        part(c, name, "EM", 0, y, rot, Design="Coupling", Solution="Setup1 : Sweep", Ports="4", PortNames="1,2,3,4")
    for name, x in (("Left", -160), ("Right", 160)):
        part(c, name, "WGUIDE", x, 0, 90, L="(pi-2*theta)*R", Design="Coupling")
    for i, x, y in ((1, -260, -110), (2, 260, -110), (3, 260, 190), (4, -260, 190)):
        part(c, f"P{i}", "PORT", x, y, Num=str(i))
    join(c, "P1:1 Upper:1", "Upper:2 P2:1", "Upper:3 Left:1", "Upper:4 Right:1", "Lower:3 Right:2", "Lower:4 Left:2",
         "P4:1 Lower:2", "Lower:1 P3:1")
    report(c, "Through and Drop", "dB(S(2,1))", "dB(S(4,1))")
    return p


def make() -> list[Project]:
    return [strip(), rib(), nitride(), bend(), coupler(), ring(), grating(), interferometer(), large_ring()]


if __name__ == "__main__":
    for project in make():
        project.save(HERE / f"{project.name}.hzn")
