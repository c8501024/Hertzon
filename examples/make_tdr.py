"""Create the example TDR_Launch.hzn: the impedance along a line over time (Results > Create TDR Report).

python examples/make_tdr.py  ->  examples/TDR_Launch.hzn

KnownStep: air, er 2.25 and air between parallel plates, 75.3 / 50.2 / 75.3 ohm, a case with a known answer.
CoaxLaunch: a coaxial line from below through the ground plane onto a microstrip. The variable r_gap, the radius of the
opening in the ground plane, tunes the launch."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from hertzon.kernel import occ as K  # noqa: E402
from hertzon.model.design import Command, Design, ParametricSetup, Project, Report  # noqa: E402
from hertzon.model.facetrack import track_faces  # noqa: E402
from hertzon.model.materials import Material  # noqa: E402
from make_examples import boundary, excitation, setup, sweep  # noqa: E402

NAME = "TDR_Launch"


def faces(p: Project, d: Design):
    """face(object, axis, side): number of the flat face of an object with the lowest (0) or highest (-1) position on an axis."""
    K.ensure_gmsh("make_tdr")
    tess = K.tessellate(K.build_design(d, d.evaluator(p)))

    def face(name: str, axis: int, side: int) -> tuple[str, int]:
        t = tess[name]
        flat = [i for i, n in enumerate(np.asarray(t.face_normal)) if abs(n[axis]) > 0.99]
        return name, sorted(flat, key=lambda i: t.face_center[i][axis])[side]
    return tess, face


def known_step(p: Project, d: Design) -> None:
    d.name = "KnownStep"
    d.variables.update({"w": "10mm", "h": "2mm", "L": "40mm"})
    p.materials.append(Material("Diel225", permittivity="2.25"))
    for name, mat, y in (("Air1", "air", "0"), ("Dielectric", "Diel225", "L"), ("Air2", "air", "2*L")):
        d.add_object("CreateBox", name=name, material=mat, Position=f"0,{y},0", XSize="w", YSize="L", ZSize="h")
    tess, face = faces(p, d)
    # top and bottom are metal (the default of the outer faces); magnetic side walls keep the field uniform, so
    # Zo = 376.73 ohm * h / w / sqrt(er)
    boundary(d, "Perfect H", "SideWalls", faces=[face(o, 0, s) for o in ("Air1", "Dielectric", "Air2") for s in (0, -1)])
    excitation(d, "Wave Port", "1", faces=[face("Air1", 1, 0)], PortNumber=1, ModeType="TEM",
               IntegrationLine="w/2,0,0;w/2,0,h")
    excitation(d, "Wave Port", "2", faces=[face("Air2", 1, -1)], PortNumber=2, ModeType="TEM",
               IntegrationLine="w/2,3*L,0;w/2,3*L,h")
    track_faces(d, tess)
    s = setup(d, Frequency="10GHz", MaximumPasses=4, MaximumDeltaS=0.01)
    sweep(s, "Sweep", SweepType="Interpolating", Distribution="Linear Count", Start="0.1GHz", Stop="10GHz", Count=100)
    d.reports += [Report("TDR 1", "TDR", "Setup1 : Sweep", ["TDRZ(1)"]),
                  Report("TDR Table 1", "TDR Table", "Setup1 : Sweep", ["TDRZ(1)", "TDRZ(2)"])]


def coax_launch(p: Project) -> None:
    d = Design("CoaxLaunch")
    p.designs.append(d)
    # 50 ohm coax in PTFE, 50 ohm microstrip on 0.508 mm RO4350B
    d.variables.update({"h": "0.508mm", "w": "1.1mm", "r_pin": "0.4mm", "r_coax": "1.34mm", "r_gap": "0.6mm",
                        "r_pad": "0.6mm", "L_coax": "6mm", "L": "12mm", "B": "8mm", "back": "4mm", "H_air": "4mm"})
    coax = d.add_object("CreateCylinder", name="Coax", material="Teflon (tm)", CenterPosition="0,0,-L_coax",
                        Radius="r_coax", Height="L_coax", Axis="Z")
    sub = d.add_object("CreateBox", name="Substrate", material="Rogers RO4350B (tm)", Position="-B/2,-back,0", XSize="B",
                       YSize="back+L", ZSize="h")
    # the air is part of the model: an air box by Auto Open would follow the lowest frequency of the sweep, 0.1 GHz,
    # and grow to a metre on every side
    air = d.add_object("CreateBox", name="Air", material="air", Position="-B/2,-back,h", XSize="B", YSize="back+L",
                       ZSize="H_air")
    air.transparency = 0.9
    pin = d.add_object("CreateCylinder", name="Pin", material="pec", CenterPosition="0,0,-L_coax", Radius="r_pin",
                       Height="L_coax+h", Axis="Z")
    for o in (coax, sub):
        o.history.append(Command.new("Subtract", Tools=pin.name, KeepOriginals="True"))
    ground = d.add_object("CreateRectangle", name="Ground", Position="-B/2,-back,0", Axis="Z", XSize="B", YSize="back+L")
    gap = d.add_object("CreateCircle", name="Opening", CenterPosition="0,0,0", Radius="r_gap", Axis="Z")
    ground.history.append(Command.new("Subtract", Tools=gap.name))
    gap.consumed_by = ground.name
    trace = d.add_object("CreateRectangle", name="Trace", Position="-w/2,0,h", Axis="Z", XSize="w", YSize="L-1mm")
    pad = d.add_object("CreateCircle", name="Pad", CenterPosition="0,0,h", Radius="r_pad", Axis="Z")
    trace.history.append(Command.new("Unite", Tools=pad.name))
    pad.consumed_by = trace.name
    # a lumped port has to lie inside the model, so the trace ends 1 mm before the wall
    p2 = d.add_object("CreateRectangle", name="Port2", Position="-w/2,L-1mm,0", Axis="Y", XSize="w", ZSize="h")
    tess, face = faces(p, d)
    boundary(d, "Perfect E", "PerfE_Ground", objects=[ground.name])
    boundary(d, "Perfect E", "PerfE_Trace", objects=[trace.name])
    boundary(d, "Radiation", "Rad_Air", faces=[face("Air", 2, -1)])
    excitation(d, "Wave Port", "Coax", faces=[face("Coax", 2, 0)], PortNumber=1, ModeType="TEM",
               IntegrationLine="r_pin,0,-L_coax;r_coax,0,-L_coax")
    excitation(d, "Lumped Port", "Microstrip", objects=[p2.name], PortNumber=2, IntegrationLine="0,L-1mm,0;0,L-1mm,h")
    track_faces(d, tess)
    s = setup(d, Frequency="20GHz", MaximumPasses=8, MaximumDeltaS=0.01)
    sweep(s, "Sweep", SweepType="Interpolating", Distribution="Linear Count", Start="0.1GHz", Stop="20GHz", Count=200)
    d.parametrics.append(ParametricSetup("Opening", setups=["Setup1"], sweeps=[
        {"variable": "r_gap", "type": "Single value", "start": v, "sync": ""} for v in ("0.6mm", "0.8mm", "1mm", "1.34mm")]))
    d.reports += [Report("TDR 1", "TDR", "Setup1 : Sweep", ["TDRZ(1)"]),
                  Report("TDR over the Opening", "TDR", "Setup1 : Sweep", ["TDRZ(1)"], {"families": "Opening"}),
                  Report("S-Parameters", "Rectangular", "Setup1 : Sweep", ["dB(S(1,1))", "dB(S(2,1))"])]


def project() -> Project:
    p = Project(NAME)
    known_step(p, p.designs[0])
    coax_launch(p)
    return p


if __name__ == "__main__":
    path = Path(__file__).resolve().parent / f"{NAME}.hzn"
    project().save(path)
    print("wrote", path)
