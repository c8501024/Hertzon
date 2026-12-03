"""Create the example PatchArray4x4_10G.hzn: a 4x4 patch array at 10 GHz solved as elements plus feed network.

python examples/make_patch_array.py  ->  examples/PatchArray4x4_10G.hzn

- "Elements4x4" (3D): sixteen probe-fed patches on 0.787 mm RT/duroid 5880 at 0.6 lambda pitch, each with its own
  lumped port between ground and patch (the probe). No feed lines: the model is small, and the coupling between
  the elements is all in its 16-port solution.
- Two 1:4 corporate feeds of the Design Wizard (3D design and circuit each), uniform and with a Taylor taper for
  25 dB side lobes; the array feed is one of them for the rows and four of them for the elements of each row, so
  the taper of the Taylor feed is the product of two 1:4 tapers.
- "Array_Uniform" and "Array_Taylor25" (circuits): the feed blocks (circuit models) in front of the EM block of
  Elements4x4, one power port at the input. Edit Sources > From Circuit in Elements4x4 (MCP: set_sources with
  from_circuit) takes the waves of either network into the elements: field plots, far field and gain of the
  array with that feed, without solving the 3D design again.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hertzon.model import circuit as CK  # noqa: E402
from hertzon.model import schema  # noqa: E402
from hertzon.model import structures as ST  # noqa: E402
from hertzon.model.antennas import PatchSpec, nominal  # noqa: E402
from hertzon.model.circuit import Component  # noqa: E402
from hertzon.model.structures.feeds import OUTPUTS, TAPERS  # noqa: E402
from hertzon.model.design import Assignment, Design, InfiniteSphere, Project, Report, Setup, Sweep, circuit_setup  # noqa: E402,E501

NAME = "PatchArray4x4_10G"
F0 = 10.0                    # GHz
N = 4                        # elements per row and column
PITCH = 0.6                  # free-space wavelengths
SUB = "Rogers RT/duroid 5880 (tm)"
H = 0.787                    # mm
LP, YF = 9.3, 2.7            # mm: patch length and probe distance from its edge, tuned on one element


def _mm(v: float) -> str:
    return f"{v:.4g}mm"


def elements() -> Design:
    """Sixteen probe-fed patches with one lumped port each, numbered row by row from (x-, y-)."""
    nom = nominal(PatchSpec(f0=F0, material=SUB, er=2.2, tand=0.0009, h=H, z_feed=50.0))
    lam = 299.792458 / F0
    d = Design(name="Elements4x4", units="mm")
    # Lp and yf retuned from the nominal (inset-fed) values on one element of this model: the probe adds about
    # +j30 ohm, so the 50 ohm point lies nearer the edge and the patch a little shorter (S11 -22 dB at 10 GHz)
    d.variables.update({"h": _mm(H), "Wp": _mm(nom["Wp"]), "Lp": _mm(LP), "yf": _mm(YF),
                        "wp": "0.6mm", "pitch": _mm(PITCH * lam), "margin": _mm(lam / 4)})
    d.settings["AutoOpen"] = "Auto Open"
    d.settings["AutoOpenBoundary"] = "Auto"
    d.settings["AutoOpenPadding"] = _mm(lam / 4)
    size = f"{N}*pitch+2*margin"
    half = f"({N}*pitch/2+margin)"
    d.add_object("CreateBox", name="Substrate", material=SUB, Position=f"-{half},-{half},0", XSize=size, YSize=size,
                 ZSize="h")
    gnd = d.add_object("CreateRectangle", name="Ground", Position=f"-{half},-{half},0", Axis="Z", XSize=size,
                       YSize=size)

    def assign(lst, table, kind, name, objects, **props):
        p = schema.defaults(table[kind])
        p.update({k: str(v) for k, v in props.items()})
        lst.append(Assignment(name, kind, p, objects=list(objects)))

    patches = []
    for r in range(N):
        for c in range(N):
            k = r * N + 1 + c
            x, y = f"({c}-{(N - 1) / 2:g})*pitch", f"({r}-{(N - 1) / 2:g})*pitch"
            pt = d.add_object("CreateRectangle", name=f"Patch{k}", Position=f"{x}-Wp/2,{y}-Lp/2,h", Axis="Z",
                              XSize="Wp", YSize="Lp")
            patches.append(pt.name)
            # the probe: a lumped port sheet from the ground to the patch, yf from its edge (the 50 ohm point)
            yp = f"{y}-Lp/2+yf"
            sh = d.add_object("CreateRectangle", name=f"Probe{k}", Position=f"{x}-wp/2,{yp},0", Axis="Y", ZSize="h",
                              XSize="wp")
            assign(d.excitations, schema.EXCITATIONS, "Lumped Port", f"E{k}", [sh.name], PortNumber=k,
                   Impedance="50ohm", IntegrationLine=f"{x},{yp},0;{x},{yp},h")
    assign(d.boundaries, schema.BOUNDARIES, "Perfect E", "PerfE_Ground", [gnd.name])
    assign(d.boundaries, schema.BOUNDARIES, "Perfect E", "PerfE_Patches", patches)
    st = Setup("Setup1")
    st.props.update(Frequency=f"{F0:g}GHz", MaximumPasses="12", MaximumDeltaS="0.04", MinimumConvergedPasses="1")
    sw = Sweep("Sweep")
    sw.props.update(SweepType="Interpolating", Distribution="Linear Count", Start="9GHz", Stop="11GHz", Count="201")
    st.sweeps.append(sw)
    d.setups.append(st)
    sph = InfiniteSphere("Infinite Sphere1")
    sph.props.update(ThetaStep="1deg", PhiStep="5deg")      # the main beam is about 25 deg wide
    d.spheres.append(sph)
    d.reports = [Report("Element match", "Rectangular", "Setup1 : Sweep",
                        [f"dB(S({k},{k}))" for k in (1, 2, 6, 7)]),
                 Report("Coupling to element 6", "Rectangular", "Setup1 : Sweep",
                        ["dB(S(7,6))", "dB(S(10,6))", "dB(S(11,6))", "dB(S(8,6))"]),
                 # the far field of the excitation in Edit Sources (ideal, or From Circuit with a feed network)
                 Report("Gain E-Plane", "Radiation Pattern", "Setup1 : LastAdaptive", ["dB(RealizedGainTotal)"],
                        {"cut": "Phi", "cut_value": "90", "plot": "Rectangular", "sphere": "Infinite Sphere1"}),
                 Report("Gain H-Plane", "Radiation Pattern", "Setup1 : LastAdaptive", ["dB(RealizedGainTotal)"],
                        {"cut": "Phi", "cut_value": "0", "plot": "Rectangular", "sphere": "Infinite Sphere1"})]
    return d


def feed(p: Project, taper: str) -> tuple[Design, Design]:
    """A 1:4 corporate feed of the Design Wizard (3D design and its circuit) at the array pitch."""
    vals = {"f0": F0, "n": OUTPUTS.index("4"), "d": PITCH, "taper": TAPERS.index(taper), "sll": 25.0}
    r = ST.create_structure("corporate", vals)
    p.materials += [m for m in r.materials if m.name not in {x.name for x in p.materials}]
    p.designs += r.designs
    d3 = next(d for d in r.designs if getattr(d, "kind", "3d") == "3d")
    dc = next(d for d in r.designs if getattr(d, "kind", "3d") == "circuit")
    return d3, dc


def array_circuit(name: str, ant: Design, fd: tuple[Design, Design]) -> Design:
    """The feed (one 1:4 for the rows, four 1:4 for the elements of each row) in front of the EM block."""
    d3, dc = fd
    c = Design(name=name, kind="circuit")
    st = circuit_setup()
    st.sweeps[0].props.update({"Start": "9GHz", "Stop": "11GHz", "Count": "201"})
    c.setups.append(st)
    comps = []

    def block(bname, x, y):
        b = Component(bname, "EM", x, y, 0, {"Design": d3.name, "Ports": str(len(d3.ports())), "Model": CK.MODEL_CIRCUIT,
                                             "CircuitModel": dc.name})
        comps.append(b)
        return b

    def net(comp, k, label):
        x, y = CK.pins(comp)[k]
        comps.append(Component(f"N{len(comps)}", "LABEL", x, y, 0, {"Net": label}))

    port = Component("In", "PORT", -400, 40, 0, {"Num": "1", "Z0": "50ohm"})
    comps.append(port)
    rows = block("ROWS", -200, 0)
    ant_blk = Component("ANT", "EM", 500, 0, 0, {"Design": ant.name, "Solution": "Setup1 : Sweep",
                                                 "Ports": str(N * N)})
    comps.append(ant_blk)
    net(port, 0, "in"), net(rows, 0, "in")
    for r in range(N):
        row = block(f"ROW{r + 1}", 150, -240 + 160 * r)
        net(rows, r + 1, f"r{r + 1}"), net(row, 0, f"r{r + 1}")
        for col in range(N):
            k = r * N + col           # element E(k+1): row r, column col
            net(row, col + 1, f"e{k + 1}"), net(ant_blk, k, f"e{k + 1}")
    c.components = comps
    c.reports = [Report("Input match", "Rectangular", "Setup1 : Sweep", ["dB(S(1,1))"])]
    return c


def patch_array() -> Project:
    p = Project(name=NAME, designs=[])
    ant = elements()
    p.designs.append(ant)
    uni = feed(p, "Uniform")
    tay = feed(p, "Taylor")
    p.designs.append(array_circuit("Array_Uniform", ant, uni))
    p.designs.append(array_circuit("Array_Taylor25", ant, tay))
    return p


if __name__ == "__main__":
    out = Path(__file__).resolve().parent / f"{NAME}.hzn"
    patch_array().save(str(out))
    print(out)
