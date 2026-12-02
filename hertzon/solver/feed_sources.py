"""Edit Sources from a feed network: the antennas and their feed solved apart.

A large array is cheaper when the elements (one port each, coupling between them included) are one 3D design and
the feed network is a circuit: the 3D design goes into the circuit as an EM block behind the network, and the
waves that the network sends into the block's ports are the powers and phases of Edit Sources of the 3D design.
Field plots, far fields and gain of the 3D design are then the superposition of its port solutions with these
waves, which is exact for the antenna part (mutual coupling, active reflection and the mismatch between network
and elements are all in it). What the split leaves out is only what the feed lines themselves radiate or couple
into the elements; one solve of the whole array at a coarser convergence checks that.

The circuit is solved at one frequency with its driven ports as sources (Thevenin, internal resistance Z0; the
other ports terminated in Z0). At each pin of the block, with V the node voltage, I = Y_block V the current into
the block and z the reference impedance of that port of the block's data:
    a = (V + z I) / (2 sqrt(z)),   b = (V - z I) / (2 sqrt(z))
a driven port with power P and phase phi sends sqrt(P) e^(j phi), so |a|^2 is the incident power in W and
arg(a) the phase in Edit Sources."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from ..model import circuit as CK
from ..model import sources as SRC
from . import circuit as C
from .results import ResultStore, results_dir


class FeedError(RuntimeError):
    pass


@dataclass
class FeedResult:
    circuit: str
    block: str
    design: str                          # the 3D design of the block
    solution: str                        # 'Setup : Sweep' of the block's data
    frequency: float                     # Hz
    names: list[str]                     # Edit Sources names of the block's ports, in pin order
    a: np.ndarray                        # incident waves into the block's ports, sqrt(W)
    b: np.ndarray                        # waves out of the block's ports, sqrt(W)
    drive: dict[str, complex]            # circuit port -> wave it sends, sqrt(W)
    drive_reflected: dict[str, complex]  # circuit port -> wave coming back to it
    warnings: list[str] = field(default_factory=list)

    def sources(self) -> dict[str, dict]:
        """Edit Sources values: {name: {"mag": W, "phase": deg}}."""
        return {n: {"mag": float(abs(x) ** 2), "phase": float(np.degrees(np.angle(x))) if abs(x) > 0 else 0.0}
                for n, x in zip(self.names, self.a)}

    def report(self) -> dict:
        """Per element power, phase and active reflection; the power of the drive, the array and the network."""
        p_drive = float(sum(abs(x) ** 2 for x in self.drive.values()))
        p_back = float(sum(abs(x) ** 2 for x in self.drive_reflected.values()))
        p_inc = float(np.sum(np.abs(self.a) ** 2))
        p_acc = float(np.sum(np.abs(self.a) ** 2 - np.abs(self.b) ** 2))
        rows = []
        for n, a, b in zip(self.names, self.a, self.b):
            row = {"name": n, "power_W": abs(a) ** 2, "phase_deg": float(np.degrees(np.angle(a))) if abs(a) else 0.0}
            if abs(a) > 1e-12:
                row["active_reflection_dB"] = float(20 * np.log10(max(abs(b / a), 1e-15)))
            rows.append(row)
        return {"circuit": self.circuit, "block": self.block, "design": self.design, "solution": self.solution,
                "frequency_GHz": self.frequency / 1e9, "elements": rows,
                "drive": {k: {"power_W": abs(v) ** 2, "phase_deg": float(np.degrees(np.angle(v)))}
                          for k, v in self.drive.items()},
                "P_drive_W": p_drive, "P_reflected_at_drive_W": p_back,
                "P_incident_on_array_W": p_inc, "P_accepted_by_array_W": p_acc,
                "P_lost_in_network_W": p_drive - p_back - p_acc}


def em_blocks(project, circuit, design: str = "") -> list[CK.Component]:
    """The EM blocks (3D designs) of the circuit, those of the 3D design `design` when given."""
    return [c for c in circuit.components if c.type == "EM" and (not design or c.props.get("Design", "") == design)]


def circuits_with(project, design: str) -> list[str]:
    """Circuit designs of the project that hold the 3D design `design` as an EM block with its full-wave data."""
    return [d.name for d in project.designs if getattr(d, "kind", "3d") == "circuit"
            and any(not C.uses_circuit_model(c) for c in em_blocks(project, d, design))]


def default_frequency(project, design_name: str, solution: str) -> float | None:
    """The adaptive frequency of the setup of the block's solution (where its fields are), None if it has several."""
    try:
        des = project.design(design_name)
        setup = des.setup(solution.split(" : ", 1)[0].strip())
    except (KeyError, AttributeError, ValueError):
        return None
    if setup is None or setup.eigen or setup.props.get("SolutionFrequencyMode", "Single") != "Single":
        return None
    try:
        return des.evaluator(project).freq(setup.props["Frequency"])
    except Exception:  # noqa: BLE001
        return None


def _source_names(project, des, solution: str, n: int) -> list[str]:
    """Edit Sources names of the n ports of the block's data, in data order."""
    setup = solution.split(" : ", 1)[0].strip()
    st = ResultStore(results_dir(project.path, des.name, setup)) if project.path else None
    stored = SRC.field_names(st) if st is not None else None
    if stored:
        if len(stored) != n:
            raise FeedError(f"The solution of '{des.name}' stores fields of {len(stored)} terminals or port modes, "
                            f"its S-parameters have {n} ports; Edit Sources needs one field per port")
        return stored
    names = C.em_port_names(project, des.name, solution)
    valid = set(SRC.defaults(des))
    if len(names) == n and all(x in valid for x in names):
        return names
    ports = [e.name for e in des.ports()]
    if len(ports) == n:
        return ports
    raise FeedError(f"'{des.name}' has {len(ports)} ports, the block's data {n}: solve the 3D design again and "
                    "update the block (right-click > Update ports)")


def _block_solution(project, c) -> str:
    sol = c.props.get("Solution", "")
    if " : " in sol:
        return sol
    sols = C.em_solutions(project, c.props.get("Design", ""))
    if not sols:
        raise FeedError(f"{c.name}: the 3D design '{c.props.get('Design', '')}' has no solved S-parameters yet")
    return sols[0]


def feed_waves(project, circuit, block: str = "", frequency: float | None = None,
               drive: dict[str, tuple[float, float]] | None = None, design: str = "") -> FeedResult:
    """Waves the feed network of `circuit` sends into the ports of its EM block `block` at `frequency` (Hz; default
    the adaptive frequency of the block's 3D design). Without a block name: the only EM block with full-wave data
    (of the 3D design `design` when given); blocks that run on their circuit model are part of the network. drive:
    circuit port -> (power W, phase deg); default the first port with 1 W at 0 deg, the other ports terminated."""
    if getattr(circuit, "kind", "3d") != "circuit":
        raise FeedError(f"'{circuit.name}' is not a circuit design")
    if not project.path:
        raise FeedError("Save the project first: EM blocks read the saved solutions")
    if any(c.type in CK.NONLINEAR_TYPES for c in circuit.components):
        raise FeedError(f"'{circuit.name}' has nonlinear parts; the feed network must be linear")
    blocks = em_blocks(project, circuit)
    if block:
        blk = next((c for c in blocks if c.name == block), None)
        if blk is None:
            raise FeedError(f"'{circuit.name}' has no EM block '{block}'; EM blocks: {[c.name for c in blocks]}")
    else:
        cand = [c for c in em_blocks(project, circuit, design) if not C.uses_circuit_model(c)]
        if len(cand) != 1:
            what = f"of '{design}' " if design else ""
            raise FeedError(f"'{circuit.name}' has {len(cand)} EM blocks {what}with full-wave data "
                            f"{[c.name for c in cand]}: name the block")
        blk = cand[0]
    if C.uses_circuit_model(blk):
        raise FeedError(f"{blk.name} is set to its circuit model; Edit Sources needs its full-wave data")
    try:
        des = project.design(blk.props.get("Design", ""))
    except KeyError:
        raise FeedError(f"{blk.name}: the 3D design '{blk.props.get('Design', '')}' is not in the project") from None
    solution = _block_solution(project, blk)
    if frequency is None:
        frequency = default_frequency(project, des.name, solution)
        if frequency is None:
            raise FeedError(f"Give the frequency: the setup of '{des.name}' {solution} has no single frequency")
    f = float(frequency)
    if not f > 0:
        raise FeedError("The frequency must be positive")

    try:
        ports, port_nodes, z_ref = C.circuit_ports(project, circuit)
        net = C.linear_network(project, circuit, np.array([f]))
    except C.CircuitError as e:
        raise FeedError(str(e)) from e
    data = net.blocks.get(blk.name)
    if not isinstance(data, C.NPortData):
        raise FeedError(f"{blk.name}: {f / 1e9:.6g} GHz is outside its full-wave data (the circuit switched to "
                        "its circuit model); Edit Sources needs the data")
    Sb, zb, outside = data.at(f)
    if outside:
        raise FeedError(f"{blk.name}: {f / 1e9:.6g} GHz is outside its data ({data.freq[0] / 1e9:.6g} to "
                        f"{data.freq[-1] / 1e9:.6g} GHz)")
    zb = np.real(np.asarray(zb, complex))
    names = _source_names(project, des, solution, Sb.shape[0])

    pnames = [p.name for p in ports]
    if drive is None:
        drive = {pnames[0]: (1.0, 0.0)}
    bad = [k for k in drive if k not in pnames]
    if bad:
        raise FeedError(f"No circuit port {bad} in '{circuit.name}'; ports: {pnames}")
    src = {k: np.sqrt(max(float(p), 0.0)) * np.exp(1j * np.radians(float(ph))) for k, (p, ph) in drive.items()}
    if not any(abs(v) > 0 for v in src.values()):
        raise FeedError("Every driven port has 0 W")

    Y = net.assemble(f).copy()
    rhs = np.zeros(net.n, complex)
    for p, node, z in zip(pnames, port_nodes, z_ref):
        Y[node - 1, node - 1] += 1.0 / z
        rhs[node - 1] += 2.0 * src.get(p, 0.0) / np.sqrt(z)
    V = np.linalg.solve(Y, rhs)
    pins = net.nodes_of[blk.name]
    Vb = np.array([V[x - 1] if x else 0.0 for x in pins], complex)
    Ib = net.block_y(blk.name, f) @ Vb
    a = (Vb + zb * Ib) / (2 * np.sqrt(zb))
    b = (Vb - zb * Ib) / (2 * np.sqrt(zb))
    if data.zshown is not None:
        # elements with complex references: power waves as their S-parameters (and Edit Sources) use them
        zs = np.resize(data.zshown, len(Vb))
        c = ~np.isnan(zs)
        a[c] = (Vb[c] + zs[c] * Ib[c]) / (2 * np.sqrt(zs[c].real))
        b[c] = (Vb[c] - np.conj(zs[c]) * Ib[c]) / (2 * np.sqrt(zs[c].real))
    back = {}
    for p, node, z in zip(pnames, port_nodes, z_ref):
        v = V[node - 1]
        i_in = (2.0 * src.get(p, 0.0) / np.sqrt(z)) - v / z      # current from the source into the network
        back[p] = complex((v - z * i_in) / (2 * np.sqrt(z)))
    warns = list(net.warnings)
    grounded = [names[k] for k, x in enumerate(pins) if x == 0]
    if grounded:
        warns.append(f"{blk.name}: pins of {grounded} are on ground, so those elements get no wave")
    return FeedResult(circuit.name, blk.name, des.name, solution, f, names, a, b,
                      {k: complex(v) for k, v in src.items()}, back, warns)


def apply(project, circuit, block: str = "", frequency: float | None = None,
          drive: dict[str, tuple[float, float]] | None = None) -> FeedResult:
    """feed_waves() written into Edit Sources of the block's 3D design (field type kept)."""
    res = feed_waves(project, circuit, block, frequency, drive)
    des = project.design(res.design)
    SRC.set_(des, res.sources(), SRC.field_type(des))
    return res
