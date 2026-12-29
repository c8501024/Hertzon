"""Create the example PlanarPatchArray_10G.hzn: a 1x4 patch array with its feed network, solved with Planar MoM.

python examples/make_planar_array.py  ->  examples/PlanarPatchArray_10G.hzn

- "Array1x4_MoM" (Planar MoM): four inset-fed patches and a 1:4 corporate feed on 0.787 mm RT/duroid 5880. S11, the
  surface current and the far field take seconds, so the variables can be tuned with sliders.
- "Array1x4_FEM" (Modal): the same model with Auto Open for the 3D FEM solver, to check the result.
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hertzon.model import schema  # noqa: E402
from hertzon.model.design import (Assignment, Command, Design, FieldPlot, InfiniteSphere, Project, Report, Setup,  # noqa: E402,E501
                                  Sweep)

NAME = "PlanarPatchArray_10G"
SUB = "Rogers RT/duroid 5880 (tm)"
N = 4

VARIABLES = {
    "h": "0.787mm",
    "pitch": "20mm",        # 2/3 of a free-space wavelength at 10 GHz
    "Wp": "11.9mm", "Lp": "9.74mm",
    "inset": "0.9mm", "gap": "0.5mm",
    "w50": "2.4mm", "w70": "1.6mm", "w100": "0.7mm",
    "lf": "3mm",            # patch edge to the first power divider
    "lq": "6.5mm",          # quarter-wave transformer (about 70 ohm), 50 to 100 ohm
    "ls": "8mm",            # input line
    "margin": "8mm",
}


def planar_design() -> Design:
    d = Design(name="Array1x4_MoM", units="mm")
    d.settings["SolutionType"] = "Planar MoM"
    d.variables.update(VARIABLES)
    x0, y0 = "-(1.5*pitch+Wp/2+margin)", "-(lf+lq+ls)"
    size = {"XSize": "3*pitch+Wp+2*margin", "YSize": "lf+lq+ls+Lp+margin"}
    d.add_object("CreateBox", name="Substrate", material=SUB, Position=f"{x0},{y0},0", ZSize="h", **size)
    d.add_object("CreateRectangle", name="Ground", Position=f"{x0},{y0},0", Axis="Z", **size)

    def sheet(name, x, y, dx, dy):
        return d.add_object("CreateRectangle", name=name, Position=f"{x},{y},h", Axis="Z", XSize=dx, YSize=dy)

    copper = sheet("Copper", "-w50/2", y0, "w50", "ls")            # input line, 50 ohm
    parts = [sheet("Bar", "-pitch-w70/2", "-lf-lq-w100/2", "2*pitch+w70", "w100")]
    for side, xc in (("L", "-pitch"), ("R", "pitch")):
        parts.append(sheet(f"Transformer{side}", f"{xc}-w70/2", "-lf-lq", "w70", "lq"))
        parts.append(sheet(f"Arm{side}", f"{xc}-pitch/2-w100/2", "-lf-w100/2", "pitch+w100", "w100"))
    for k in range(N):
        xc = f"{k - (N - 1) / 2:g}*pitch"
        patch = sheet(f"Patch{k + 1}", f"{xc}-Wp/2", "0mm", "Wp", "Lp")
        notch = sheet(f"Notch{k + 1}", f"{xc}-w100/2-gap", "0mm", "w100+2*gap", "inset")
        patch.history.append(Command.new("Subtract", Tools=notch.name))
        notch.consumed_by = patch.name
        parts += [patch, sheet(f"Line{k + 1}", f"{xc}-w100/2", "-lf", "w100", "lf+inset")]
    copper.history.append(Command.new("Unite", Tools=",".join(o.name for o in parts)))
    for o in parts:
        o.consumed_by = copper.name
    d.add_object("CreateRectangle", name="PortSheet", Position=f"-w50/2,{y0},0", Axis="Y", XSize="w50", ZSize="h")

    def assign(lst, table, kind, name, obj, **props):
        lst.append(Assignment(name, kind, {**schema.defaults(table[kind]), **props}, objects=[obj]))

    assign(d.boundaries, schema.BOUNDARIES, "Perfect E", "PerfE_Ground", "Ground")
    assign(d.boundaries, schema.BOUNDARIES, "Finite Conductivity", "Copper_Traces", "Copper", UseThickness="True",
           Thickness="35um", TwoSided="True")
    assign(d.excitations, schema.EXCITATIONS, "Lumped Port", "1", "PortSheet", PortNumber="1", Impedance="50ohm",
           IntegrationLine=f"0,{y0},0;0,{y0},h")
    st = Setup("Setup1", props=schema.defaults(schema.PLANAR_SETUP))
    st.props.update(Frequency="10GHz", Board="Infinite")          # three times faster for this array than as drawn
    sw = Sweep("Sweep")
    sw.props.update(SweepType="Interpolating", Distribution="Linear Count", Start="9GHz", Stop="11GHz", Count="201")
    st.sweeps.append(sw)
    d.setups.append(st)
    sph = InfiniteSphere("Infinite Sphere1")
    sph.props.update(ThetaStep="1deg", PhiStep="5deg")
    d.spheres.append(sph)
    cut = {"cut": "Phi", "sphere": "Infinite Sphere1"}
    last = "Setup1 : LastAdaptive"
    d.reports = [Report("Input match", "Rectangular", "Setup1 : Sweep", ["dB(S(1,1))"]),
                 Report("Gain H-Plane (array)", "Radiation Pattern", last, ["dB(GainTotal)"], {**cut, "cut_value": "0"}),
                 Report("Gain E-Plane", "Radiation Pattern", last, ["dB(GainTotal)"], {**cut, "cut_value": "90"}),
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
    d.name = "Array1x4_FEM"
    d.settings.update(SolutionType="Modal", AutoOpen="Auto Open", AutoOpenBoundary="Auto")
    st = Setup("Setup1")
    st.props.update(Frequency="10GHz", MaximumPasses="12", MaximumDeltaS="0.03", MinimumConvergedPasses="1")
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
