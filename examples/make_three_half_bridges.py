"""Create the example ThreeHalfBridges_Emission.hzn: which of three half bridges on a board radiates how much.

python examples/make_three_half_bridges.py  ->  examples/ThreeHalfBridges_Emission.hzn

Three half bridges A, B and C as in make_half_bridge.py, side by side on one ground. They switch a third of the period apart. C has
slower edges, as with a larger gate resistor. Every port belongs to its half bridge (Edit Sources > Signals > Belongs to), so
the emission reports show the part of each.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hertzon.model import schema, signals  # noqa: E402
from hertzon.model.design import Assignment, Design, EmissionSetup, FieldPlot, Project, Report, Setup, Sweep  # noqa: E402

NAME = "ThreeHalfBridges_Emission"
VARIABLES = {
    "h": "1.6mm", "W": "60mm", "L": "90mm",       # board
    "edge": "1mm",                                # ground to the edge of the board
    "gap": "0.5mm", "wp": "4mm",                  # gap in the copper under a part, width of its current path
    "y0": "8mm", "H": "14mm", "pitch": "30mm",    # the rows of copper areas: lower edge, height, from one half bridge to the next
    "x1": "3mm", "x2": "11.5mm", "x3": "27.5mm", "x4": "43.5mm", "x5": "57mm",       # their left edges, the last right edge
    "rv": "0.4mm",                                # radius of the vias
}
PORTS = (("C_link", "x2"), ("High_side", "x3"), ("Low_side", "x4"))
BRIDGES = {"A": {"on": "35", "rise": "5ns", "fall": "8ns", "current": "10ns", "ringing": "15", "delay": "0us"},
           "B": {"on": "50", "rise": "5ns", "fall": "8ns", "current": "10ns", "ringing": "15", "delay": "3.333us"},
           "C": {"on": "65", "rise": "20ns", "fall": "25ns", "current": "30ns", "ringing": "4", "delay": "6.667us"}}


def signals_of(bridge: str) -> dict[str, dict]:
    """In operation: 48 V, 20 A, 100 kHz; see make_half_bridge.py."""
    b = BRIDGES[bridge]
    common = {"Group": bridge, "DutyCycle": b["on"], "Delay": b["delay"]}
    return {"C_link": {"Drive": "Passive", "R": "5mOhm", "L": "0.8nH", "C": "1uF"},
            "High_side": {"Drive": "Current", "Low": "0A", "High": "20A", "RiseTime": b["current"], "FallTime": b["current"], **common},
            "Low_side": {"Drive": "Voltage", "Low": "0V", "High": "48V", "RiseTime": b["rise"], "FallTime": b["fall"],
                         "RingAmplitude": b["ringing"], "RingFrequency": "150MHz", "RingDecay": "20ns", **common}}


def design() -> Design:
    d = Design(name="ThreeHalfBridges_MoM", units="mm")
    d.settings["SolutionType"] = "Planar MoM"
    d.variables.update(VARIABLES)
    d.add_object("CreateBox", name="Substrate", material="FR4_epoxy", Position="0mm,0mm,0mm", XSize="W", YSize="L", ZSize="h")

    def sheet(name, x, y, dx, dy, z="h"):
        return d.add_object("CreateRectangle", name=name, Position=f"{x},{y},{z}", Axis="Z", XSize=dx, YSize=dy)

    def assign(lst, table, kind, name, objects, **props):
        lst.append(Assignment(name, kind, {**schema.defaults(table[kind]), **props}, objects=objects))

    sheet("Ground", "edge", "edge", "W-2*edge", "L-2*edge", "0mm")
    copper, sources, n = ["Ground"], {}, 0
    for i, bridge in enumerate(BRIDGES):
        y = f"y0+{i}*pitch"
        for name, a, b in (("GND_Capacitor", "x1", "x2-gap"), ("Supply", "x2", "x3-gap"), ("SwitchNode", "x3", "x4-gap"),
                           ("GND_LowSide", "x4", "x5")):
            sheet(f"{name}_{bridge}", a, y, f"{b}-({a})", "H")
            copper.append(f"{name}_{bridge}")
        for x in ("x1+3mm", "x4+5mm"):
            for dy in ("2.5mm", "7mm", "11.5mm"):
                d.add_object("CreateCylinder", name=f"Via_{bridge}{(n := n + 1)}", material="copper", CenterPosition=f"{x},{y}+{dy},0mm",
                             Axis="Z", Radius="rv", Height="h")
        for k, (name, x) in enumerate(PORTS):
            port, obj = f"{name}_{bridge}", f"Part_{name}_{bridge}"
            sheet(obj, f"{x}-gap", f"{y}+H/2-wp/2", "gap", "wp")
            assign(d.excitations, schema.EXCITATIONS, "Lumped Port", port, [obj], PortNumber=str(3 * i + k + 1), Impedance="50ohm",
                   IntegrationLine=f"{x},{y}+H/2,h;{x}-gap,{y}+H/2,h")
        sources |= {f"{name}_{bridge}": {**schema.defaults(schema.SIGNAL), **p} for name, p in signals_of(bridge).items()}
    assign(d.boundaries, schema.BOUNDARIES, "Finite Conductivity", "Copper_Traces", copper, UseThickness="True",
           Thickness="35um", TwoSided="True")
    st = Setup("Setup1", props=schema.defaults(schema.PLANAR_SETUP))
    st.props.update(Frequency="996.7MHz", Board="As drawn")
    sw = Sweep("Sweep")
    sw.props.update(SweepType="Interpolating", Distribution="Linear Count", Start="30MHz", Stop="1GHz", Count="98", SaveFarFields="True",
                    Resonances="True")
    st.sweeps.append(sw)
    d.setups.append(st)
    signals.set_(d, {"active": True, "Frequency": "100kHz", "data": {}, "ports": sources})
    d.emissions = [EmissionSetup("EN_55032_Class_B_10m"), EmissionSetup("Laboratory_4_angles_3m")]
    d.emissions[1].props.update(Distance="3m", AngleStep="90deg")
    red = '{"color": "#c0392b", "style": "Dashed"}'
    own = [f"Emission_{b}" for b in BRIDGES]
    ten, lab = {"emission": "EN_55032_Class_B_10m", "trace:Limit": red}, {"emission": "Laboratory_4_angles_3m", "trace:Limit": red}
    d.reports = [Report("As in the test", "Emission", "Setup1 : Sweep", ["EmissionHorizontal", "EmissionVertical", "Limit"], {**ten, "xlog": "True"}),
                 Report("All angles", "Emission", "Setup1 : Sweep", ["EmissionAllAngles", "Emission", "Limit"], {**ten, "xlog": "True"}),
                 Report("By half bridge", "Emission", "Setup1 : Sweep", ["Emission", *own, "Limit"], {**ten, "xlog": "True"}),
                 Report("Polar cuts", "Emission Pattern", "Setup1 : Sweep", ["Emission", *own, "Limit"], {**ten, "freq": "996.7MHz"}),
                 Report("Four measured angles", "Emission Angle", "Setup1 : Sweep", ["Emission", *own, "Limit"], {**lab, "freq": "996.7MHz"}),
                 Report("Highest peaks", "Emission Table", "Setup1 : Sweep",
                        ["Emission", "Limit", "Margin", "AntennaHeight", "Azimuth", "EmissionAllAngles", *(f"Share_{b}" for b in BRIDGES)], ten)]
    d.field_plots = [FieldPlot("Magnetic_field_5mm_above", "NearMagneticField", "Setup1 : Sweep",
                               props={"source": "All", "freq": "996.7MHz", "height": "5mm", "side": "Above", "low": "", "high": "",
                                      "relief": "0.3", "transparency": "0"})]
    return d


def project() -> Project:
    p = Project(NAME)
    p.designs = [design()]
    return p


if __name__ == "__main__":
    path = Path(__file__).resolve().parent / f"{NAME}.hzn"
    project().save(path)
    print("wrote", path)
