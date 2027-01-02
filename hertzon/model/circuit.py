"""Circuit designs: a schematic of components and wires (Design.kind == "circuit").

Coordinates are schematic grid units (GRID = 10 per grid step). A component has pins at fixed offsets from its
origin, mirrored (top-bottom) and then rotated by its rotation (0, 90, 180, 270 degrees). Pins and wire points
that lie on the same grid point are connected; a wire connects all of its points; net labels with the same name
are connected. Every pin of an N-port block (Touchstone file or a 3D design) is a port of that block against
ground, as in a Touchstone file.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .expr import OPTICAL_HZ

GRID = 10


@dataclass
class Component:
    name: str
    type: str                      # see TYPES
    x: int = 0
    y: int = 0
    rot: int = 0                   # degrees, multiple of 90
    props: dict[str, str] = field(default_factory=dict)
    mirror: bool = False           # flipped top-bottom before the rotation


@dataclass
class Wire:
    points: list[list[int]] = field(default_factory=list)     # [[x, y], ...] on the grid


@dataclass
class TypeInfo:
    label: str
    prefix: str
    props: dict[str, str]
    pins: list[tuple[int, int]]    # offsets at rotation 0 (N-port blocks: computed, see pins())
    help: str = ""
    category: str = ""


_SUB = {"Subst": "Sub1"}
# the roughness of the metal, with the names and defaults of the Finite Conductivity boundary (schema.huray)
_ROUGH = {"RoughnessModel": "Hammerstad-Jensen", "Roughness": "0um", "NoduleRadius": "0.5um", "SurfaceRatio": "2.9"}
ROUGH_TYPES = ("SUBST", "COAX")     # the parts that have it
TYPES: dict[str, TypeInfo] = {
    # ---- basic
    "GND": TypeInfo("Ground", "GND", {}, [(0, -10)], "Reference node", "Basic"),
    "MVIA": TypeInfo("Via to Ground", "V", {"Subst": "Sub1", "D": "0.4mm", "N": "1", "P": "1mm"}, [(0, -20)],
                     "N round vias of diameter D in a row at the pitch P through the substrate to the ground plane, "
                     "in parallel (inductance with the mutual coupling, skin-effect resistance). A 3D layout draws "
                     "them at the end of the line", "Basic"),
    "PORT": TypeInfo("Power Port", "Port", {"Num": "", "Z0": "50ohm"}, [(0, -40)],
                     "Port of the S-parameters: a source with internal resistance Z0 against ground. Num sets the "
                     "port order (empty: by name)", "Basic"),
    "LABEL": TypeInfo("Net Label", "N", {"Net": "net1"}, [(0, 0)],
                      "Connects every point that carries a label with the same net name", "Basic"),
    # ---- lumped elements
    "R": TypeInfo("Resistor", "R", {"R": "50ohm"}, [(-30, 0), (30, 0)], "Resistance", "Lumped Elements"),
    "L": TypeInfo("Inductor", "L", {"L": "1nH"}, [(-30, 0), (30, 0)], "Inductance", "Lumped Elements"),
    "C": TypeInfo("Capacitor", "C", {"C": "1pF"}, [(-30, 0), (30, 0)], "Capacitance", "Lumped Elements"),
    "SRLC": TypeInfo("Series RLC", "SRLC", {"R": "0ohm", "L": "1nH", "C": "1pF"}, [(-40, 0), (40, 0)],
                     "R, L and C in series (leave R at 0 for a lossless resonator)", "Lumped Elements"),
    "PRLC": TypeInfo("Parallel RLC", "PRLC", {"R": "1e9ohm", "L": "1nH", "C": "1pF"}, [(-40, 0), (40, 0)],
                     "R, L and C in parallel", "Lumped Elements"),
    "DCBLOCK": TypeInfo("DC Block", "DCB", {}, [(-30, 0), (30, 0)],
                        "Ideal DC block: open at DC, short at every other frequency", "Lumped Elements"),
    "DCFEED": TypeInfo("DC Feed", "DCF", {}, [(-30, 0), (30, 0)],
                       "Ideal DC feed (bias tee choke): short at DC, open at every other frequency",
                       "Lumped Elements"),
    "ATTEN": TypeInfo("Attenuator", "ATT", {"Loss": "3dB", "Z0": "50ohm"}, [(-30, 0), (30, 0)],
                      "Matched attenuator (resistive pi network)", "Lumped Elements"),
    # ---- ideal lines
    "TLIN": TypeInfo("Ideal Line", "TL", {"Z0": "50ohm", "E": "90deg", "F": "1GHz"}, [(-40, 0), (40, 0)],
                     "Lossless TEM line without a substrate: impedance Z0, electrical length E at frequency F. "
                     "For a board use the microstrip lines", "Transmission Lines"),
    "TLOC": TypeInfo("Ideal Open Stub", "TLO", {"Z0": "50ohm", "E": "90deg", "F": "1GHz"}, [(0, -40)],
                     "Lossless TEM line open at its far end, as a shunt stub, without a substrate",
                     "Transmission Lines"),
    "TLSC": TypeInfo("Ideal Short Stub", "TLS", {"Z0": "50ohm", "E": "90deg", "F": "1GHz"}, [(0, -40)],
                     "Lossless TEM line shorted at its far end (ideal short), as a shunt stub, without a substrate",
                     "Transmission Lines"),
    # ---- physical lines
    "SUBST": TypeInfo("Substrate", "Sub", {"Er": "3.66", "H": "0.508mm", "T": "35um", "TanD": "0.0037",
                                           "Cond": "5.8e7", **_ROUGH}, [],
                      "Substrate of the microstrip and stripline elements: permittivity, height (stripline: ground "
                      "plane spacing), metal thickness, loss tangent, conductivity (S/m) and surface "
                      "roughness of the metal (Hammerstad-Jensen: RMS roughness; Huray: nodule radius and surface "
                      "ratio)", "Transmission Lines"),
    "MLIN": TypeInfo("Microstrip Line", "MS", {**_SUB, "W": "1.1mm", "L": "10mm"}, [(-40, 0), (40, 0)],
                     "Microstrip line (Hammerstad-Jensen, dispersion after Kirschning-Jansen, conductor and "
                     "dielectric loss). A negative length L de-embeds that length of line", "Transmission Lines"),
    "MLOC": TypeInfo("Microstrip Open Stub", "MSO", {**_SUB, "W": "1.1mm", "L": "10mm"}, [(0, -40)],
                     "Microstrip stub open at its end, with the open-end length extension", "Transmission Lines"),
    "MLSC": TypeInfo("Microstrip Short Stub", "MSS", {**_SUB, "W": "1.1mm", "L": "10mm"}, [(0, -40)],
                     "Microstrip stub shorted to ground at its end by a via of the line width (its inductance "
                     "included)", "Transmission Lines"),
    "MCLIN": TypeInfo("Coupled Microstrip", "MSC", {**_SUB, "W": "1mm", "S": "0.3mm", "L": "10mm"},
                      [(-40, -10), (40, -10), (-40, 10), (40, 10)],
                      "Symmetric coupled microstrip lines, even and odd mode (Kirschning-Jansen)", "Transmission Lines"),
    "MTEE": TypeInfo("Microstrip Tee", "MT", {**_SUB, "W1": "1.1mm", "W2": "1.1mm", "W3": "1.1mm"},
                     [(-30, 0), (30, 0), (0, 30)],
                     "T junction of microstrip lines (Hammerstad): W1 and W2 the main line, W3 the branch. The "
                     "lines attach at its edges", "Transmission Lines"),
    "MCORN": TypeInfo("Microstrip Corner", "MCN", {**_SUB, "W": "1.1mm", "W2": ""}, [(-30, 0), (0, 30)],
                      "90 degree corner of a microstrip line, not mitered (Kirschning, Jansen, Koster). The lines "
                      "attach at the edges of the corner square. W is the width of the line at pin 1, W2 the one "
                      "at pin 2 (empty: W): with two widths the corner is a W2 by W rectangle, flush with both "
                      "lines", "Transmission Lines"),
    "MMBEND": TypeInfo("Mitered Bend", "MB", {**_SUB, "W": "1.1mm", "W2": ""}, [(-30, 0), (0, 30)],
                       "90 degree microstrip bend with a 50 % miter (Kirschning, Jansen, Koster). The lines attach "
                       "at the edges of the corner square. W is the width of the line at pin 1, W2 the one at pin "
                       "2 (empty: W)", "Transmission Lines"),
    "MCURVE": TypeInfo("Rounded Bend", "MCV", {**_SUB, "W": "1.1mm", "Radius": "3.3mm"}, [(-30, 0), (0, 30)],
                       "90 degree circular bend of a microstrip line: a line of the arc length of its centre line. "
                       "W is the line width, Radius the radius of the centre line (more than W/2; three widths or "
                       "more bend almost without reflection). The lines attach at the ends of the arc",
                       "Transmission Lines"),
    "MSTEP": TypeInfo("Microstrip Step", "MSP", {**_SUB, "W1": "2mm", "W2": "1.1mm"}, [(-30, 0), (30, 0)],
                      "Width step from W1 to W2 at one reference plane", "Transmission Lines"),
    "MGAP": TypeInfo("Microstrip Gap", "MG", {**_SUB, "W1": "1.1mm", "W2": "1.1mm", "S": "0.2mm"},
                     [(-30, 0), (30, 0)], "Gap S between the open ends of two microstrip lines (Kirschning, Jansen)",
                     "Transmission Lines"),
    "MCROSS": TypeInfo("Microstrip Cross", "MX", {**_SUB, "W1": "1.1mm", "W2": "1.1mm", "W3": "1.1mm",
                                                   "W4": "1.1mm"},
                       [(-30, 0), (0, -30), (30, 0), (0, 30)],
                       "Cross junction of microstrip lines: arms 1 and 3 opposite, 2 and 4 opposite. The lines "
                       "attach at its edges", "Transmission Lines"),
    "SLIN": TypeInfo("Stripline", "SL", {**_SUB, "W": "0.4mm", "L": "10mm"}, [(-40, 0), (40, 0)],
                     "Centred stripline between two ground planes spaced H of the substrate", "Transmission Lines"),
    "CPWLIN": TypeInfo("Coplanar Line", "CPW", {**_SUB, "W": "1mm", "S": "0.2mm", "L": "10mm", "Backed": "False"},
                       [(-40, 0), (40, 0)],
                       "Coplanar waveguide: centre strip W, gaps S to the coplanar grounds on both sides; Backed True "
                       "adds a ground plane under the substrate (conformal mapping, dispersion after Frankel)",
                       "Transmission Lines"),
    "COAX": TypeInfo("Coaxial Line", "CX", {"Di": "0.91mm", "Do": "2.98mm", "Er": "2.1", "TanD": "0.0002",
                                             "Cond": "5.8e7", **_ROUGH, "L": "100mm"}, [(-40, 0), (40, 0)],
                     "Coaxial line: inner and outer diameter, dielectric, conductor loss", "Transmission Lines"),
    # ---- photonics: guided light, matched at every pin (hertzon/solver/photonics.py)
    "WGUIDE": TypeInfo("Waveguide", "WG", {"L": "100um", "Alpha": "2", "Design": "", "Neff": "2.45", "Ng": "4.2",
                                           "Lambda": "1550nm"}, [(-40, 0), (40, 0)],
                       "Optical waveguide of the length L with the effective index Neff at the wavelength, the group index Ng "
                       "and a loss in dB/cm. With a solved 3D design of the cross-section (Solve Ports Only) the index "
                       "comes from its first mode, over all its wavelengths", "Photonics"),
    "PHASE": TypeInfo("Phase Shifter", "PH", {"Phase": "90deg", "Loss": "0dB"}, [(-30, 0), (30, 0)],
                      "A phase at every wavelength, such as that of a heater on one arm of an interferometer", "Photonics"),
    "DCOUPLER": TypeInfo("Directional Coupler", "DC", {"K": "0.5", "Loss": "0dB"},
                         [(-40, -10), (40, -10), (-40, 10), (40, 10)],
                         "Two waveguides side by side: from pin 1 the part K of the power goes to pin 4 in the other guide, "
                         "90 degrees behind, the rest to pin 2. The same K at every wavelength; a solved 3D design of the "
                         "coupler as a block has the real one", "Photonics"),
    "YSPLIT": TypeInfo("Splitter 1x2", "YS", {"Loss": "0dB"}, [(-30, 0), (30, -10), (30, 10)],
                       "Divides the light at pin 1 equally between pins 2 and 3. Backwards it combines them: two equal "
                       "waves in phase leave at pin 1, of two in opposite phase nothing does", "Photonics"),
    "GCOUPLER": TypeInfo("Grating Coupler", "GC", {"Loss": "4dB", "Lambda": "1550nm", "BW": "60nm"}, [(-30, 0), (30, 0)],
                         "Fibre to chip: the loss at the best wavelength, and 3 dB more at both ends of the bandwidth BW "
                         "(a Gaussian over the wavelength)", "Photonics"),
    # ---- data
    "SNP": TypeInfo("Touchstone", "S", {"File": "", "Model": "Data", "CircuitModel": ""}, [],
                    "N-port from a Touchstone file, ports against ground. Model: the file's data or a circuit "
                    "design of the project (circuit model), which also stands in where the data end", "Data"),
    "EM": TypeInfo("3D Design", "EM", {"Design": "", "Solution": "", "Model": "Data", "CircuitModel": "",
                                       "Mirror": "False", "OwnBoard": "True"}, [],
                   "S-parameters of a 3D design of this project, ports against ground. Model: the full-wave FEM "
                   "solution or a circuit design of the project (circuit model), which also stands in where the "
                   "full-wave data end. In the 3D layout: Mirror lays out the mirror image of the design (x to -x), "
                   "OwnBoard False leaves its own substrate and ground out (it sits on the layout's board, as the "
                   "elements of an array)", "Data"),
    # ---- nonlinear (simulated by an external circuit engine, see hertzon/solver/nonlinear.py)
    "DEVICE": TypeInfo("Nonlinear Device", "Q", {"Kind": "Subcircuit", "Model": "", "Pins": "c b e",
                                                  "Params": "", "File": ""}, [],
                       "Transistor or diode from a compact model. Kind Subcircuit: a .subckt of a SPICE Library "
                       "(PDK); Model card: a .model of a SPICE Library (D, NPN/PNP, NMOS/PMOS, NJF/PJF); "
                       "Verilog-A: File is a .va source or a compiled .osdi. Pins names the terminals in the "
                       "model's order, Params holds instance parameters such as w=1u l=0.13u",
                       "Nonlinear"),
    "SPICELIB": TypeInfo("SPICE Library", "LIB", {"File": "", "Section": "", "OSDI": ""}, [],
                         "Model library of the devices: a SPICE file read with .lib File Section (Section empty: "
                         ".include). OSDI lists compiled Verilog-A models the library needs, separated by ;",
                         "Nonlinear"),
    "VDC": TypeInfo("DC Voltage Source", "VDC", {"V": "1V"}, [(0, -30), (0, 30)],
                    "Ideal DC voltage source: the top pin is positive. A short circuit for the RF signal",
                    "Nonlinear"),
    "IDC": TypeInfo("DC Current Source", "IDC", {"I": "1mA"}, [(0, -30), (0, 30)],
                    "Ideal DC current source: I flows into the circuit at the top pin. Open for the RF signal",
                    "Nonlinear"),
}
NPORT_TYPES = ("SNP", "EM")
PHOTONIC_TYPES = ("WGUIDE", "PHASE", "DCOUPLER", "YSPLIT", "GCOUPLER")
# Model of an N-port block: its data (the full-wave FEM solution of a 3D design, or a Touchstone file) or a circuit
# model, a circuit design of the project with the same ports. A block whose data do not cover the frequencies of an
# analysis switches to its circuit model (with a warning); without a circuit model the analysis stops.
MODEL = "Model"                     # block property: MODEL_DATA or MODEL_CIRCUIT
MODEL_DATA, MODEL_CIRCUIT = "Data", "Circuit"
CIRCUIT_MODEL = "CircuitModel"      # block property: name of the circuit design that models the block ("": none)
LINE_TYPES = ("MLIN", "MLOC", "MLSC", "MCLIN", "MTEE", "MCORN", "MMBEND", "MCURVE", "MSTEP", "MGAP",
              "MCROSS", "SLIN", "CPWLIN")
LINE_MODEL = "LineModel"            # design setting: "Closed form" or "Full wave" (cross-section solve)
FULL_WAVE_TYPES = ("MLIN", "MLOC", "MLSC", "MCURVE", "CPWLIN")     # lines the full-wave line model applies to
DEVICE_TYPES = ("DEVICE",)          # drawn as a block with one pin per terminal
NONLINEAR_TYPES = ("DEVICE", "VDC", "IDC")       # parts only an external circuit engine simulates
BLOCK_TYPES = NPORT_TYPES + DEVICE_TYPES
CATEGORIES = ("Basic", "Lumped Elements", "Transmission Lines", "Photonics", "Data", "Nonlinear")
BLOCK_W = 100                       # width of an N-port block


_NOT_IN_VAR = re.compile(r"[^A-Za-z0-9_]")


def guided_light(design, project=None) -> bool:
    """A circuit of guided light: it has a photonic part or its sweep runs over wavelengths. Every pin is matched there, and
    an impedance has no meaning."""
    if any(c.type in PHOTONIC_TYPES for c in design.components):
        return True
    try:
        ev = design.evaluator(project)
        return any(ev.freq(sw.props["Start"]) >= OPTICAL_HZ for st in design.setups for sw in st.sweeps)
    except Exception:  # noqa: BLE001 (a value with an error)
        return False


def unused_values(design, c: Component, project=None) -> tuple[str, ...]:
    """Values of a part that have no effect: the impedance of a port for guided light, and the indices of a waveguide that takes
    them from a solved design."""
    if c.type == "PORT" and guided_light(design, project):
        return ("Z0",)
    if c.type == "WGUIDE" and c.props.get("Design", "").strip():
        return ("Neff", "Ng", "Lambda")
    return ()


def waveguide_designs(project) -> list[str]:
    """The 3D designs that can give a waveguide its index: those with a wave port."""
    return [d.name for d in project.designs if getattr(d, "kind", "3d") == "3d" and any(p.kind == "Wave Port" for p in d.ports())]


def optical_sweep(design, start: str = "1500nm", stop: str = "1600nm") -> bool:
    """The first photonic part of a circuit that still has the sweep of a new one (1 to 10 GHz): wavelengths instead.
    True when the sweep was changed."""
    sweeps = [sw.props for st in design.setups for sw in st.sweeps]
    if len(sweeps) != 1 or (sweeps[0].get("Start"), sweeps[0].get("Stop")) != ("1GHz", "10GHz"):
        return False
    sweeps[0].update(Distribution="Linear Step", Start=start, Stop=stop, Step="0.1nm")
    return True


def var_name(text: str) -> str:
    """A design variable named after a part ("MS1_L" for the length of MS1): characters a variable name cannot
    hold become underscores ("MS3_q100-50_L" -> "MS3_q100_50_L", the hyphen would read as a minus), and a name
    that starts with a digit gets one in front. A valid name stays as it is."""
    v = _NOT_IN_VAR.sub("_", text)
    return "_" + v if not v or v[0].isdigit() else v


def block_height(n: int) -> int:
    return max(80, 20 * ((n + 1) // 2) + 40)


def nport_pins(n: int) -> list[tuple[int, int]]:
    """Pin offsets of an N-port block: odd ports on the left, even ports on the right, top down."""
    left, right = (n + 1) // 2, n // 2
    out = []
    for k in range(n):
        side, count = (-1, left) if k % 2 == 0 else (1, right)
        out.append((side * (BLOCK_W // 2 + 10), -(count - 1) * 10 + 20 * (k // 2)))
    return out


def device_pins(c: Component) -> list[str]:
    """Terminal names of a nonlinear device, in the model's order."""
    return c.props.get("Pins", "").replace(",", " ").split()


def nport_count(c: Component) -> int:
    """Pins of a block: ports of an N-port, terminals of a device."""
    if c.type in DEVICE_TYPES:
        return max(1, len(device_pins(c)))
    try:
        return max(1, int(c.props.get("Ports", "0") or 0))
    except ValueError:
        return 1


def rotate(dx: int, dy: int, rot: int) -> tuple[int, int]:
    r = rot % 360
    if r == 90:
        return -dy, dx
    if r == 180:
        return -dx, -dy
    if r == 270:
        return dy, -dx
    return dx, dy


def pin_offsets(c: Component) -> list[tuple[int, int]]:
    """Pin offsets at rotation 0, not mirrored."""
    return nport_pins(nport_count(c)) if c.type in BLOCK_TYPES else TYPES[c.type].pins


def pins(c: Component) -> list[tuple[int, int]]:
    """Absolute pin positions of a component."""
    offs = [(dx, -dy if c.mirror else dy) for dx, dy in pin_offsets(c)]
    return [(c.x + rx, c.y + ry) for rx, ry in (rotate(dx, dy, c.rot) for dx, dy in offs)]


def next_name(components: list[Component], ctype: str) -> str:
    prefix = TYPES[ctype].prefix
    used = {c.name for c in components}
    i = 1
    while f"{prefix}{i}" in used:
        i += 1
    return f"{prefix}{i}"


def port_order(components: list[Component]) -> list[Component]:
    """The power ports in S-parameter order: by Num where given, then by name."""
    import re

    def key(c):
        num = c.props.get("Num", "").strip()
        try:
            n = float(num)
        except ValueError:
            n = float("inf")
        return n, [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", c.name)]
    return sorted((c for c in components if c.type == "PORT"), key=key)


def nets(components: list[Component], wires: list[Wire]) -> tuple[dict[tuple[int, int], int], int]:
    """Node number of every connected grid point: 0 is ground (any net touching a ground pin), 1.. the others.
    Returns (node of point, number of nodes without ground)."""
    parent: dict[tuple[int, int], tuple[int, int]] = {}

    def find(p):
        parent.setdefault(p, p)
        while parent[p] != p:
            parent[p] = parent[parent[p]]
            p = parent[p]
        return p

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for w in wires:
        pts = [tuple(p) for p in w.points]
        for p in pts:
            find(p)
        for a, b in zip(pts, pts[1:]):
            union(a, b)
    for c in components:
        for p in pins(c):
            find(p)
    all_pts = list(parent)
    # a pin or another wire's point lying on a segment joins it (T junctions)
    for w in wires:
        pts = [tuple(p) for p in w.points]
        for a, b in zip(pts, pts[1:]):
            for p in all_pts:
                if p not in (a, b) and _on_segment(p, a, b):
                    union(p, a)
    # net labels with the same name are one net; a label named GND or 0 is ground
    by_name: dict[str, tuple[int, int]] = {}
    ground_labels = []
    for c in components:
        if c.type == "LABEL":
            p = pins(c)[0]
            name = c.props.get("Net", "").strip()
            if not name:
                continue
            if name.upper() in ("GND", "0"):
                ground_labels.append(p)
            elif name in by_name:
                union(p, by_name[name])
            else:
                by_name[name] = p
    ground = {find(p) for c in components if c.type == "GND" for p in pins(c)} | {find(p) for p in ground_labels}
    ids: dict[tuple[int, int], int] = {}
    node_of_root: dict = {}
    n = 0
    for p in all_pts:
        r = find(p)
        if r in ground:
            ids[p] = 0
            continue
        if r not in node_of_root:
            n += 1
            node_of_root[r] = n
        ids[p] = node_of_root[r]
    return ids, n


def _on_segment(p, a, b) -> bool:
    (x, y), (x1, y1), (x2, y2) = p, a, b
    if (x2 - x1) * (y - y1) != (y2 - y1) * (x - x1):
        return False
    return min(x1, x2) <= x <= max(x1, x2) and min(y1, y2) <= y <= max(y1, y2)


def from_dict(d: dict) -> tuple[list[Component], list[Wire]]:
    comps = [Component(c["name"], c["type"], int(c.get("x", 0)), int(c.get("y", 0)), int(c.get("rot", 0)),
                       dict(c.get("props", {})), bool(c.get("mirror", False)))
             for c in d.get("components", []) if c.get("type") in TYPES]
    wires = [Wire([[int(a), int(b)] for a, b in w.get("points", [])]) for w in d.get("wires", [])]
    return comps, wires


def copy_parts(components: list[Component], wires: list[Wire], names, wire_indices=()) -> dict:
    """Clipboard data for the named parts: the parts, the selected wires and every wire whose two ends sit on
    pins of the copied parts, and the substrates the copied lines use (so a paste into another circuit can bring
    them along)."""
    names = set(names)
    comps = [c for c in components if c.name in names]
    pts = {q for c in comps for q in pins(c)}
    idx = set(wire_indices)
    ws = [w for i, w in enumerate(wires)
          if i in idx or (len(w.points) >= 2 and tuple(w.points[0]) in pts and tuple(w.points[-1]) in pts)]
    used = {c.props.get("Subst") for c in comps if c.type != "SUBST" and c.props.get("Subst")}
    subs = [c for c in components if c.type == "SUBST" and c.name in used and c.name not in names]

    def pack(c):
        return {"name": c.name, "type": c.type, "x": c.x, "y": c.y, "rot": c.rot, "props": dict(c.props),
                "mirror": c.mirror}
    return {"components": [pack(c) for c in comps], "wires": [{"points": [list(p) for p in w.points]} for w in ws],
            "substrates": [pack(c) for c in subs]}


def paste_parts(components: list[Component], data: dict, dx: int, dy: int
                ) -> tuple[list[Component], list[Wire]]:
    """New parts and wires from clipboard data, shifted by (dx, dy). The copies get free names and port numbers;
    copied lines use the copied substrate, else a substrate of that name in this circuit, else the substrate
    they had (added here when missing, at its old place), else the first substrate here. Values (including
    variables) are kept as they are."""
    src, wires = from_dict({"components": data.get("components", []), "wires": data.get("wires", [])})
    extra, _ = from_dict({"components": data.get("substrates", [])})
    taken = list(components)
    new: list[Component] = []
    rename: dict[str, str] = {}
    nums = {int(c.props["Num"]) for c in components if c.type == "PORT" and str(c.props.get("Num", "")).isdigit()}
    for c in src:
        n = Component(c.name, c.type, c.x + dx, c.y + dy, c.rot, dict(c.props), c.mirror)
        n.name = next_name(taken, c.type) if any(o.name == c.name for o in taken) else c.name
        rename[c.name] = n.name
        if n.type == "PORT":
            k = 1
            while k in nums:
                k += 1
            nums.add(k)
            n.props["Num"] = str(k)
        taken.append(n)
        new.append(n)
    have = {c.name for c in taken if c.type == "SUBST"}
    for c in new:
        s = c.props.get("Subst")
        if c.type == "SUBST" or not s:
            continue
        if s in rename and any(o.name == rename[s] and o.type == "SUBST" for o in new):
            c.props["Subst"] = rename[s]
        elif s in have:
            continue
        else:
            sub = next((e for e in extra if e.name == s), None)
            if sub is not None and not any(o.name == s for o in taken):
                taken.append(sub)
                new.append(sub)
                have.add(s)
            elif have:
                c.props["Subst"] = next(o.name for o in taken if o.type == "SUBST")
    out_w = [Wire([[x + dx, y + dy] for x, y in w.points]) for w in wires]
    return new, out_w


def drag_wires(components: list[Component], wires: list[Wire], moves: dict[str, tuple[int, int]]) -> list[Wire]:
    """The wires after moving the components named in moves by (dx, dy): wire points on their pins follow,
    with an elbow where a segment would become slanted, and a pin that touched a wire in the middle of a segment
    or the pin of a part that stays gets a new wire to its new place."""
    delta: dict[tuple[int, int], tuple[int, int]] = {}
    for c in components:
        if c.name in moves and moves[c.name] != (0, 0):
            for p in pins(c):
                delta[p] = moves[c.name]
    if not delta:
        return [Wire([list(p) for p in w.points]) for w in wires]

    def moved(p):
        d = delta.get(p)
        return (p[0] + d[0], p[1] + d[1]) if d else p

    out: list[Wire] = []
    at_points = set()
    for w in wires:
        pts = [tuple(p) for p in w.points]
        at_points.update(pts)
        hits = [p for p in pts if p in delta]
        if not hits:
            out.append(Wire([list(p) for p in pts]))
            continue
        if pts[0] in delta and pts[-1] in delta and delta[pts[0]] == delta[pts[-1]] and \
                all(delta.get(p, delta[pts[0]]) == delta[pts[0]] for p in pts):
            dx, dy = delta[pts[0]]                 # both ends follow the same move: the wire moves along
            out.append(Wire([[x + dx, y + dy] for x, y in pts]))
            continue
        new = [moved(pts[0])]
        for a, b in zip(pts, pts[1:]):
            a2, b2 = moved(a), moved(b)
            if a2[0] != b2[0] and a2[1] != b2[1]:
                horizontal = a[1] == b[1]
                if b not in delta:                   # keep the direction of the segment at the end that stays
                    new.append((b2[0], a2[1]) if not horizontal else (a2[0], b2[1]))
                else:
                    new.append((b2[0], a2[1]) if horizontal else (a2[0], b2[1]))
            new.append(b2)
        out.append(Wire([list(p) for p in _simplify(new)]))
    # pins that joined a segment in its middle or the pin of a part that stays: a new wire keeps the connection
    still = {p for c in components if c.name not in moves for p in pins(c)}
    for p, (dx, dy) in delta.items():
        if p in at_points:
            continue
        on_wire = any(_on_segment(p, tuple(a), tuple(b)) for w in wires for a, b in zip(w.points, w.points[1:]))
        if on_wire or p in still:
            q = (p[0] + dx, p[1] + dy)
            out.append(Wire([list(x) for x in _simplify([p, (q[0], p[1]), q])]))
    return out


def _simplify(pts: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Without repeated points and without corners that lie on a straight run."""
    out: list[tuple[int, int]] = []
    for p in pts:
        if out and out[-1] == p:
            continue
        if len(out) >= 2 and _on_segment(out[-1], out[-2], p) and \
                (out[-2][0] == p[0] or out[-2][1] == p[1]):
            out[-1] = p
            continue
        out.append(p)
    return out


# ---- discontinuities found at the nodes ----------------------------------------------------------------------
AUTO_ARMS = ("MLIN", "MLOC", "MLSC")          # lines whose meeting points get a junction model automatically
AUTO = "AutoJunctions"                         # design setting: "False" switches the automatic junctions off


@dataclass
class Junction:
    node: int
    point: tuple[int, int]
    type: str                                 # MCORN, MSTEP, MTEE or MCROSS
    props: dict[str, str]
    arms: list[tuple[str, int]]               # (component, pin) in the pin order of the junction part
    rot: int = 0
    mirror: bool = False

    @property
    def name(self) -> str:
        return f"~{self.type}@{self.point[0]},{self.point[1]}"

    def component(self) -> Component:
        return Component(self.name, self.type, self.point[0], self.point[1], self.rot, dict(self.props), self.mirror)


def _arm_dir(c: Component, k: int) -> tuple[int, int]:
    """Schematic direction from pin k of a line into the line (unit axis vector)."""
    p = pins(c)[k]
    q = pins(c)[1 - k] if c.type == "MLIN" else (c.x, c.y)
    dx, dy = q[0] - p[0], q[1] - p[1]
    if abs(dx) >= abs(dy):
        return (1 if dx > 0 else -1), 0
    return 0, (1 if dy > 0 else -1)


def _width(text: str) -> float | None:
    """A width as a comparable number (only literal values; None for expressions)."""
    import re
    m = re.fullmatch(r"\s*([0-9.eE+-]+)\s*(mm|um|mil|in|cm|m)?\s*", text or "")
    if not m:
        return None
    try:
        v = float(m.group(1))
    except ValueError:
        return None
    return v * {"mm": 1e-3, "um": 1e-6, "mil": 2.54e-5, "in": 0.0254, "cm": 1e-2, "m": 1.0, None: 1e-3}[m.group(2)]


def find_junctions(components: list[Component], wires: list[Wire]) -> list[Junction]:
    """Where only microstrip lines of one substrate meet at a point: a corner (two lines at a right angle), a
    width step (two lines in line with different widths), a tee (three) or a cross (four), with the widths of the
    lines. A point that also touches another part (an explicit junction part, a port, a lumped part) has none."""
    ids, _ = nets(components, wires)
    at: dict[int, list[tuple[Component, int]]] = {}
    for c in components:
        for k, p in enumerate(pins(c)):
            n = ids.get(p, 0)
            if n:
                at.setdefault(n, []).append((c, k))
    point = {}
    for c in components:
        for p in pins(c):
            point.setdefault(ids.get(p, 0), p)
    out = []
    for n, conns in at.items():
        if len(conns) < 2 or any(c.type not in AUTO_ARMS for c, _ in conns):
            continue
        if len({c.props.get("Subst", "") for c, _ in conns}) != 1:
            continue
        arms = [(c, k, _arm_dir(c, k)) for c, k in conns]
        dirs = [a[2] for a in arms]
        if len(set(dirs)) != len(dirs):          # two lines on the same side: no junction model
            continue
        sub = {"Subst": conns[0][0].props.get("Subst", "")}
        w = {c.name: c.props.get("W", "") for c, _ in conns}
        if len(arms) == 2:
            (c1, _, d1), (c2, _, d2) = arms
            if d1[0] * d2[0] + d1[1] * d2[1] == 0:
                jt, props, order = "MCORN", {**sub, "W": w[c1.name]}, arms
            else:
                a, b = _width(w[c1.name]), _width(w[c2.name])
                if w[c1.name].strip() == w[c2.name].strip() or (a and b and abs(a / b - 1) < 0.02):
                    continue
                jt, props, order = "MSTEP", {**sub, "W1": w[c1.name], "W2": w[c2.name]}, arms
        elif len(arms) == 3:
            main = [(x, y) for i, x in enumerate(arms) for y in arms[i + 1:]
                    if x[2][0] == -y[2][0] and x[2][1] == -y[2][1]]
            if not main:
                continue
            a, b = main[0]
            br = next(x for x in arms if x is not a and x is not b)
            jt, order = "MTEE", [a, b, br]
            props = {**sub, "W1": w[a[0].name], "W2": w[b[0].name], "W3": w[br[0].name]}
        elif len(arms) == 4:
            a = arms[0]
            opp = next(x for x in arms if x[2] == (-a[2][0], -a[2][1]))
            rest = [x for x in arms if x is not a and x is not opp]
            jt, order = "MCROSS", [a, rest[0], opp, rest[1]]
            props = {**sub, **{f"W{j + 1}": w[x[0].name] for j, x in enumerate(order)}}
        else:
            continue
        # drawn where the wires of the lines meet: the point of the net nearest to all their pins
        ends = [pins(c)[k] for c, k, _ in arms]
        here = min((q for q, m in ids.items() if m == n),
                   key=lambda q: (sum(abs(q[0] - e[0]) + abs(q[1] - e[1]) for e in ends), q != point[n]))
        j = Junction(n, here, jt, props, [(x[0].name, x[1]) for x in order])
        want = [x[2] for x in order]               # the junction's pins must point along its lines
        for mirror in (False, True):
            for rot in (0, 90, 180, 270):
                j.rot, j.mirror = rot, mirror
                cc = j.component()
                got = [(int((q[0] - cc.x) / 30), int((q[1] - cc.y) / 30)) for q in pins(cc)]
                if got == want:
                    break
            else:
                continue
            break
        else:
            continue
        out.append(j)
    return out


def netlist(components: list[Component], wires: list[Wire], auto: bool = True
            ) -> tuple[list[Component], dict[str, list[int]], int, list[Junction]]:
    """The parts with the node of each pin, the automatic junctions inserted: each line meeting at a junction
    gets a node of its own, joined to the others by the junction part. Returns (parts, nodes of the pins of
    each part, number of nodes without ground, junctions)."""
    ids, n = nets(components, wires)
    nodes_of = {c.name: [ids[q] for q in pins(c)] for c in components}
    comps = list(components)
    js = find_junctions(components, wires) if auto else []
    for j in js:
        jn = []
        for name, k in j.arms:
            n += 1
            nodes_of[name][k] = n
            jn.append(n)
        cc = j.component()
        comps.append(cc)
        nodes_of[cc.name] = jn
    return comps, nodes_of, n, js
