"""Creates examples/StripWaveguide.hzn: integrated optics at 1550 nm (docs/PHOTONICS.md).

* "Strip": a silicon strip waveguide (500 nm x 220 nm) in SiO2 with a wave port at both ends, swept from 1500 to
  1600 nm. The effective and group index of its mode are Neff(1) and Ng(1).
* "Coupler_Modes": the cross-section of a directional coupler, two of these strips with a gap of 200 nm. Solve ports
  only with two modes: the difference of their indices gives the length for a full crossover, lambda / (2 dn).

Run: python examples/make_photonics.py
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from hertzon.model import schema  # noqa: E402
from hertzon.model.design import Assignment, Design, Project, Report, Setup, Sweep  # noqa: E402


def waveguide(d: Design, cores: list[tuple[str, str]], modes: int, ports: int,
              mesh: tuple[str, str]) -> None:
    """The cladding, the cores (name, x of the left side) along y and wave ports over the whole cross-section. mesh: the
    longest edge in the cores and in the cladding, whose field decays within about 130 nm."""
    d.units = "um"
    d.variables.update({"w": "500nm", "h": "220nm", "len": "1um", "box_x": "3um", "box_z": "3um"})
    d.add_object("CreateBox", name="Cladding", material="silica_optical", color="#bcd8e8", transparency=0.8,
                 Position="-box_x/2,0um,-box_z/2", XSize="box_x", YSize="len", ZSize="box_z")
    for name, x in cores:
        d.add_object("CreateBox", name=name, material="silicon_optical", color="#7d7fa6",
                     Position=f"{x},0um,-h/2", XSize="w", YSize="len", ZSize="h")
    for i, y in list(enumerate(("0um", "len"), 1))[:ports]:
        d.add_object("CreateRectangle", name=f"PortFace{i}", Position=f"-box_x/2,{y},-box_z/2", Axis="Y",
                     XSize="box_x", ZSize="box_z")
        q = schema.defaults(schema.EXCITATIONS["Wave Port"])
        q.update(PortNumber=str(i), NumberOfModes=str(modes))
        d.excitations.append(Assignment(str(i), "Wave Port", q, objects=[f"PortFace{i}"]))
    for name, size, objects in (("Core_Mesh", mesh[0], [n for n, _ in cores]), ("Cladding_Mesh", mesh[1], ["Cladding"])):
        q = schema.defaults(schema.MESH_OPS["Length Based Inside Selection"])
        q.update(MaxLength=size)
        d.mesh_ops.append(Assignment(name, "Length Based Inside Selection", q, objects=objects))


def wavelengths(st: Setup, step: str) -> None:
    sw = Sweep("Sweep")
    sw.props.update(SweepType="Discrete", Distribution="Linear Step", Start="1500nm", Stop="1600nm", Step=step)
    st.sweeps.append(sw)


def make() -> Project:
    p = Project("StripWaveguide")
    d = p.designs[0]
    d.name = "Strip"
    waveguide(d, [("Core", "-w/2")], 1, 2, ("90nm", "200nm"))
    st = Setup("Setup1")
    st.props.update(Frequency="1550nm", MaximumPasses="4", MaximumDeltaS="0.02")
    wavelengths(st, "20nm")
    d.setups.append(st)
    for name, tr in (("Transmission", ["dB(S(2,1))", "dB(S(1,1))"]), ("Effective Index", ["re(Neff(1))"]),
                     ("Group Index", ["Ng(1)"])):
        d.reports.append(Report(name=name, kind="Rectangular", solution="Setup1 : Sweep", traces=tr))
    c = Design(name="Coupler_Modes")
    waveguide(c, [("Core1", "-gap/2-w"), ("Core2", "gap/2")], 2, 1, ("60nm", "150nm"))
    c.variables.update({"gap": "200nm", "len": "0.3um", "box_x": "4um"})
    st = Setup("Setup1")
    st.props.update(Frequency="1550nm", PortsOnly="True")
    wavelengths(st, "20nm")
    c.setups.append(st)
    c.reports.append(Report(name="Index Difference", kind="Rectangular", solution="Setup1 : Sweep",
                            traces=["re(Neff(1))-re(Neff(2))"]))
    p.designs.append(c)
    return p


if __name__ == "__main__":
    make().save(HERE / "StripWaveguide.hzn")
