"""Create the example HalfBridge_Emission.hzn: the radiated emission of a switching half bridge on a two-layer board.

python examples/make_half_bridge.py  ->  examples/HalfBridge_Emission.hzn

Each switch and the DC link capacitor is a lumped port, all in one row: capacitor, supply copper, high side, switch node, low
side. The current returns in the ground on the other face through vias at both ends.
- "HalfBridge_MoM" (Planar MoM, Board "As drawn"): 30 MHz to 1 GHz in seconds.
- "HalfBridge_FEM" (Modal): the same model for the 3D FEM solver, to check the result.
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hertzon.model import schema, signals  # noqa: E402
from hertzon.model.design import Assignment, Design, EmissionSetup, FieldPlot, InfiniteSphere, Project, Report, Setup, Sweep  # noqa: E402

NAME = "HalfBridge_Emission"
VARIABLES = {
    "h": "1.6mm", "W": "60mm", "L": "40mm",       # board
    "edge": "1mm",                                # ground to the edge of the board
    "gap": "0.5mm", "wp": "4mm",                  # gap in the copper under a part, width of its current path
    "y0": "12mm", "H": "16mm",                    # the row of copper areas: lower edge and height
    "x1": "3mm", "x2": "11.5mm", "x3": "27.5mm", "x4": "43.5mm", "x5": "57mm",       # their left edges, the last right edge
    "rv": "0.4mm",                                # radius of the vias
}
PORTS = (("C_link", "x2", "Capacitor"), ("High_side", "x3", "HighSide"), ("Low_side", "x4", "LowSide"))
# in operation: 48 V, 20 A, 100 kHz. The low side is the voltage of the switch node, the high side the current it carries while
# it is on, the capacitor a part with its parasitic resistance and inductance
SIGNALS = {
    "C_link": {"Drive": "Passive", "R": "5mOhm", "L": "0.8nH", "C": "1uF"},
    "High_side": {"Drive": "Current", "Low": "0A", "High": "20A", "DutyCycle": "40", "RiseTime": "10ns", "FallTime": "10ns"},
    "Low_side": {"Drive": "Voltage", "Low": "0V", "High": "48V", "DutyCycle": "40", "RiseTime": "5ns", "FallTime": "8ns",
                 "RingAmplitude": "15", "RingFrequency": "150MHz", "RingDecay": "20ns"},
}


def planar_design() -> Design:
    d = Design(name="HalfBridge_MoM", units="mm")
    d.settings["SolutionType"] = "Planar MoM"
    d.variables.update(VARIABLES)
    d.add_object("CreateBox", name="Substrate", material="FR4_epoxy", Position="0mm,0mm,0mm", XSize="W", YSize="L", ZSize="h")

    def sheet(name, x, y, dx, dy, z="h"):
        return d.add_object("CreateRectangle", name=name, Position=f"{x},{y},{z}", Axis="Z", XSize=dx, YSize=dy)

    sheet("Ground", "edge", "edge", "W-2*edge", "L-2*edge", "0mm")
    copper = ["Ground"]
    for name, a, b in (("GND_Capacitor", "x1", "x2-gap"), ("Supply", "x2", "x3-gap"), ("SwitchNode", "x3", "x4-gap"),
                       ("GND_LowSide", "x4", "x5")):
        sheet(name, a, "y0", f"{b}-({a})", "H")
        copper.append(name)
    n = 0
    for x in ("x1+2mm", "x1+5mm", "x4+4mm", "x4+9mm"):
        for y in ("2mm", "6mm", "10mm", "14mm"):
            n += 1
            d.add_object("CreateCylinder", name=f"Via{n}", material="copper", CenterPosition=f"{x},y0+{y},0mm", Axis="Z",
                         Radius="rv", Height="h")

    def assign(lst, table, kind, name, objects, **props):
        lst.append(Assignment(name, kind, {**schema.defaults(table[kind]), **props}, objects=objects))

    assign(d.boundaries, schema.BOUNDARIES, "Finite Conductivity", "Copper_Traces", copper, UseThickness="True",
           Thickness="35um", TwoSided="True")
    for k, (name, x, obj) in enumerate(PORTS, 1):
        sheet(obj, f"{x}-gap", "y0+H/2-wp/2", "gap", "wp")
        assign(d.excitations, schema.EXCITATIONS, "Lumped Port", name, [obj], PortNumber=str(k), Impedance="50ohm",
               IntegrationLine=f"{x},y0+H/2,h;{x}-gap,y0+H/2,h")
    st = Setup("Setup1", props=schema.defaults(schema.PLANAR_SETUP))
    st.props.update(Frequency="151.4MHz", Board="As drawn")
    sw = Sweep("Sweep")
    sw.props.update(SweepType="Interpolating", Distribution="Linear Count", Start="30MHz", Stop="1GHz", Count="98",
                    SaveFarFields="True", Resonances="True")
    st.sweeps.append(sw)
    d.setups.append(st)
    sph = InfiniteSphere("Infinite Sphere1")
    sph.props.update(ThetaStep="5deg", PhiStep="5deg")
    d.spheres.append(sph)
    signals.set_(d, {"active": True, "Frequency": "100kHz", "data": {},
                     "ports": {n: {**schema.defaults(schema.SIGNAL), **p} for n, p in SIGNALS.items()}})
    d.emissions = [EmissionSetup("Emission_10m"), EmissionSetup("Emission_3m"), EmissionSetup("Emission_one_angle")]
    d.emissions[1].props["Distance"] = "3m"
    d.emissions[2].props.update(AngleStep="360deg", AngleStart="90deg")        # a laboratory that does not turn the board
    red = {"xlog": "True", "trace:Limit": '{"color": "#c0392b", "style": "Dashed"}'}
    curves = ["EmissionHorizontal", "EmissionVertical", "Limit"]
    d.reports = [Report("Emission at 10 m", "Emission", "Setup1 : Sweep", list(curves), {"emission": "Emission_10m", **red}),
                 Report("All angles at 10 m", "Emission", "Setup1 : Sweep", ["EmissionAllAngles", "Emission", "Limit"],
                        {"emission": "Emission_10m", **red}),
                 Report("One angle against all angles", "Emission", "Setup1 : Sweep", ["EmissionAllAngles", "Emission", "Limit"],
                        {"emission": "Emission_one_angle", **red}),
                 Report("Emission over the turntable angle", "Emission Angle", "Setup1 : Sweep",
                        ["EmissionHorizontal", "EmissionVertical", "EmissionAllAngles", "Limit"],
                        {"emission": "Emission_10m", "freq": "151.4MHz", "trace:Limit": red["trace:Limit"]}),
                 Report("Emission at 3 m", "Emission", "Setup1 : Sweep", list(curves), {"emission": "Emission_3m", **red}),
                 Report("Highest peaks at 10 m", "Emission Table", "Setup1 : Sweep",
                        ["EmissionHorizontal", "EmissionVertical", "Limit", "Margin", "AntennaHeight", "Azimuth", "EmissionAllAngles",
                         "MarginAllAngles", "ElevationAllAngles", "AzimuthAllAngles"],
                        {"emission": "Emission_10m"})]
    d.field_plots = [FieldPlot("ComplexMag_Jsurf_Top", "ComplexMag_Jsurf", "Setup1 : LastAdaptive",
                               objects=["GND_Capacitor", "Supply", "SwitchNode", "GND_LowSide"],
                               props={"port": "1", "freq": "0", "phase": "0", "Scale": "Use Limits", "Log": "True",
                                      "Min": "0.02", "Max": "2"})]
    return d


def fem_design(planar: Design) -> Design:
    """The same model for the 3D FEM solver: air around the board and adaptive passes, a few frequencies."""
    d = copy.deepcopy(planar)
    d.name = "HalfBridge_FEM"
    d.settings.update(SolutionType="Modal", AutoOpen="Auto Open", AutoOpenBoundary="Auto", AutoOpenPadding="120mm")
    st = Setup("Setup1")
    st.props.update(Frequency="1GHz", MaximumPasses="8", MaximumDeltaS="0.02")
    sw = Sweep("Sweep")
    sw.props.update(SweepType="Discrete", Distribution="Linear Count", Start="400MHz", Stop="1GHz", Count="3",
                    SaveFarFields="True")
    st.sweeps.append(sw)
    d.setups = [st]
    return d


def project() -> Project:
    p = Project(NAME)
    mom = planar_design()
    p.designs = [mom, fem_design(mom)]
    return p


if __name__ == "__main__":
    path = Path(__file__).resolve().parent / f"{NAME}.hzn"
    project().save(path)
    print("wrote", path)
