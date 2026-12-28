"""Create the example PlanarInvertedF_2G4.hzn: an inverted-F antenna at the edge of a small board, solved with Planar MoM.

python examples/make_planar_ifa.py  ->  examples/PlanarInvertedF_2G4.hzn

- "IFA_MoM" (Planar MoM, Board "As drawn"): the antenna lies beside its ground, 1 mm from the edge of a 30 x 45 mm FR4 board
  with copper on one face. S11, surface current, pattern, gain and efficiency over 201 frequencies take about a second.
- "IFA_FEM" (Modal): the same model with Auto Open for the 3D FEM solver, to check the result.
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hertzon.model import schema  # noqa: E402
from hertzon.model.design import (Assignment, Command, Design, FieldPlot, InfiniteSphere, Project, Report, Setup,  # noqa: E402,E501
                                  Sweep)

NAME = "PlanarInvertedF_2G4"

VARIABLES = {
    "h": "1.6mm",
    "W": "30mm", "Lg": "40mm",      # width of the board, length of the ground
    "edge": "1mm",                  # antenna to the edge of the board
    "arm": "20.5mm",                # length of the arm: sets the resonance
    "Ha": "4mm",                    # height of the antenna over the edge of the ground
    "sf": "2.8mm",                  # short to feed: sets the match
    "wt": "0.8mm", "gap": "0.5mm",  # width of the traces, gap of the port
}


def planar_design() -> Design:
    d = Design(name="IFA_MoM", units="mm")
    d.settings["SolutionType"] = "Planar MoM"
    d.variables.update(VARIABLES)
    x0, xf = "W-edge-arm", "W-edge-arm+sf"
    d.add_object("CreateBox", name="Substrate", material="FR4_epoxy", Position="0mm,0mm,0mm", XSize="W",
                 YSize="Lg+Ha+edge", ZSize="h")

    def sheet(name, x, y, dx, dy):
        return d.add_object("CreateRectangle", name=name, Position=f"{x},{y},h", Axis="Z", XSize=dx, YSize=dy)

    copper = sheet("Copper", "0mm", "0mm", "W", "Lg")
    parts = [sheet("Short", x0, "Lg", "wt", "Ha"), sheet("Arm", x0, "Lg+Ha-wt", "arm", "wt"),
             sheet("Feed", xf, "Lg+gap", "wt", "Ha-gap")]
    copper.history.append(Command.new("Unite", Tools=",".join(o.name for o in parts)))
    for o in parts:
        o.consumed_by = copper.name
    sheet("PortSheet", xf, "Lg", "wt", "gap")

    def assign(lst, table, kind, name, obj, **props):
        lst.append(Assignment(name, kind, {**schema.defaults(table[kind]), **props}, objects=[obj]))

    assign(d.boundaries, schema.BOUNDARIES, "Finite Conductivity", "Copper_Traces", "Copper", UseThickness="True",
           Thickness="35um", TwoSided="True")
    assign(d.excitations, schema.EXCITATIONS, "Lumped Port", "1", "PortSheet", PortNumber="1", Impedance="50ohm",
           IntegrationLine=f"{xf}+wt/2,Lg,h;{xf}+wt/2,Lg+gap,h")
    st = Setup("Setup1", props=schema.defaults(schema.PLANAR_SETUP))
    st.props.update(Frequency="2.45GHz", Board="As drawn")
    sw = Sweep("Sweep")
    sw.props.update(SweepType="Interpolating", Distribution="Linear Count", Start="2GHz", Stop="3GHz", Count="201",
                    SaveFarFields="True")
    st.sweeps.append(sw)
    d.setups.append(st)
    sph = InfiniteSphere("Infinite Sphere1")
    sph.props.update(ThetaStep="5deg", PhiStep="5deg")
    d.spheres.append(sph)
    last, cut = "Setup1 : LastAdaptive", {"cut": "Phi", "sphere": "Infinite Sphere1"}
    d.reports = [Report("Input match", "Rectangular", "Setup1 : Sweep", ["dB(S(1,1))"]),
                 Report("Efficiency", "Antenna Parameters", "Setup1 : Sweep", ["RadiationEfficiency"],
                        {"sphere": "Infinite Sphere1"}),
                 Report("Peak gain", "Antenna Parameters", "Setup1 : Sweep", ["dB(PeakGain)", "dB(PeakRealizedGain)"],
                        {"sphere": "Infinite Sphere1"}),
                 Report("Gain, phi 0 deg", "Radiation Pattern", last, ["dB(GainTotal)"], {**cut, "cut_value": "0"}),
                 Report("Gain, phi 90 deg", "Radiation Pattern", last, ["dB(GainTotal)"], {**cut, "cut_value": "90"}),
                 Report("3D Gain", "3D Polar Plot", last, ["dB(GainTotal)"], {})]
    d.field_plots = [FieldPlot("ComplexMag_Jsurf_Copper", "ComplexMag_Jsurf", last, objects=["Copper"],
                               props={"port": "1", "freq": "0", "phase": "0"}),
                     FieldPlot("Gain3D", "RadiationField", "LastAdaptive",
                               props={"sphere": "Infinite Sphere1", "trace": "dB(GainTotal)", "transparency": "0.3",
                                      "range": "30", "scale": "0.6"})]
    return d


def fem_design(planar: Design) -> Design:
    """The same model, variables and results for the 3D FEM solver: air around the board and adaptive passes."""
    d = copy.deepcopy(planar)
    d.name = "IFA_FEM"
    d.settings.update(SolutionType="Modal", AutoOpen="Auto Open", AutoOpenBoundary="Auto")
    st = Setup("Setup1")
    st.props.update(Frequency="2.45GHz", MaximumPasses="15", MaximumDeltaS="0.01", MinimumConvergedPasses="2")
    st.sweeps = d.setups[0].sweeps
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
