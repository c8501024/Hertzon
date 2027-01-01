"""Create the examples of the EMC test on imported boards (docs/TUTORIAL.md, sections 20.7, 21 and 22).

python examples/make_board_emission.py  ->  examples/BuckConverter_Emission.hzn     from BuckConverter.kicad_pcb (make_buck_board.py)
                                            examples/BuckConverter_Waveforms.csv     what an oscilloscope shows at its switches, simulated
                                            examples/MotorController_Emission.hzn   from MotorController.kicad_pcb (MotorController_LICENSE.txt)

The steps are those of the window, File > Import PCB > Find Power Stage, Results > EMC Test and Edit Sources > Signals, called as an AI
assistant calls them (docs/MCP.md). The projects are not solved yet.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import numpy as np

os.environ["HERTZON_MCP_MODE"] = "file"         # without a window
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hertzon.mcp import tools  # noqa: E402
from hertzon.model.design import Project  # noqa: E402

HERE = Path(__file__).resolve().parent
TOOLS = {t.name: t.handler for t in tools.TOOLS}


def project(name: str, board: str, notes: str, standard: str, frequency: str, signals) -> Project:
    """The board with a port at every switch, capacitor and shunt, its EMC test at 3 m, and signals(the ports with their properties)."""
    with tempfile.TemporaryDirectory() as folder:
        path = str(Path(folder) / f"{name}.hzn")
        run = lambda tool, **args: TOOLS[tool]({"project": path, **args})  # noqa: E731
        TOOLS["create_project"]({"path": path, "design": name.split("_")[0]})
        run("import_pcb", files=[str(HERE / board)], power_stage=True)
        run("emc_test", standard=standard, distance=3)
        out = run("set_signals", frequency=frequency, ports=signals(run("set_signals")["ports"]))
        assert "problem" not in out, out["problem"]
        p = Project.load(path)
        p.designs[0].notes = notes
        return p


def buck_signals(ports: dict) -> dict:
    """48 V to 12 V, 5 A: both switches with edges of 8 ns and a ringing of 20 % at 150 MHz, as somebody would estimate them."""
    edges = {"DutyCycle": "25", "RiseTime": "8ns", "FallTime": "8ns", "RingAmplitude": "20", "RingFrequency": "150MHz", "RingDecay": "15ns"}
    return {n: {"High": "48V" if p["Drive"] == "Voltage" else "5A", **edges} for n, p in ports.items() if p["Drive"] in ("Voltage", "Current")}


def motor_signals(ports: dict) -> dict:
    """36 V, 15 A in every phase, edges of 25 ns; the three half bridges switch a fifth of the period apart. Nobody has measured the ringing."""
    switches = {n: p for n, p in ports.items() if p["Drive"] in ("Voltage", "Current")}
    phases = sorted({p["Group"] for p in switches.values()})
    return {n: {"High": "36V" if p["Drive"] == "Voltage" else "15A", "DutyCycle": "45", "RiseTime": "25ns", "FallTime": "25ns",
                "Delay": f"{10 * phases.index(p['Group'])}us"} for n, p in switches.items()}


# ---- the waveforms of the buck converter ----------------------------------------------------------------------------
SUPPLY, LOAD, PERIOD, ON = 48.0, 5.0, 5e-6, 0.25
LOOP = 7.9e-9                                   # H: 6.9 nH of the board with its capacitors, from the solved example, and 1 nH of the packages


def half_bridge(on: bool, end: float = 600e-9):
    """(t -> voltage of the low side, current of the high side) while the high side turns on or off: two 100 V transistors with output and Miller
    capacitances that depend on the voltage, 22 ohm at the gate, the low side as a diode, and 20 ohm beside the loop for its losses."""
    from scipy.integrate import solve_ivp
    soft = lambda x: np.log1p(np.exp(np.clip(x, -60, 60)))  # noqa: E731
    output, miller = (lambda v: 0.6e-9 / np.sqrt(1 + max(v, 0) / 4)), (lambda v: 0.5e-9 / (1 + max(v, 0) / 2))
    loss, gate, threshold, slope_gm, closed, c_gs = 20.0, 22.0, 3.0, 40.0, 0.015, 2e-9

    def slopes(t, y):
        coil, high, low, g = y
        i = coil + (SUPPLY - high - low) / loss
        most = slope_gm * 0.1 * soft((g - threshold) / 0.1)
        channel = most * np.tanh(max(high, -1) / (closed * most + 1e-9))
        d_high = (i - channel) / output(high)
        drive, c = 10 * np.clip(t / 5e-9 if on else 1 - t / 5e-9, 0, 1), miller(high)
        return [(SUPPLY - high - low) / LOOP, d_high, (i - LOAD + 20 * soft((-low - 0.75) / 0.02)) / output(low),
                ((drive - g) / gate + c * d_high) / (c_gs + c)]

    start = [0, SUPPLY + 0.8, -0.8, 0] if on else [LOAD, closed * LOAD, SUPPLY - closed * LOAD, 10]
    s = solve_ivp(slopes, (0, end), start, method="LSODA", rtol=1e-7, atol=1e-8, max_step=5e-10, dense_output=True)

    def at(t):
        coil, high, low, _ = s.sol(np.clip(t, 0, end))
        return low, coil + (SUPPLY - high - low) / loss
    return at


def waveforms() -> str:
    """6.5 us as a file of an oscilloscope: 500 MHz (3 dB, gaussian), 8 bits over ten divisions of 10 V and 2 A, 1 ns per point, with its noise."""
    t, up, down = np.arange(6500) * 1e-9, half_bridge(True), half_bridge(False)

    def true(t):
        p = np.mod(t - 1e-6, PERIOD)
        return np.where(p < ON * PERIOD, up(p), down(p - ON * PERIOD))
    late = np.linspace(-1e-9, 1e-9, 41)
    weight = np.exp(-0.5 * (late * 2 * np.pi * 500e6) ** 2 / np.log(2))
    noise, rows = np.random.default_rng(3), []
    for y, division in zip(sum(w * true(t - x) for w, x in zip(weight / weight.sum(), late)), (10.0, 2.0)):
        step = 10 * division / 256
        rows.append(np.round((y + noise.normal(0, 0.04 * division, len(t))) / step) * step)
    return "\n".join(["Simulated for the example, not measured: 48 V to 12 V at 5 A and 200 kHz, as an 8-bit oscilloscope with 500 MHz shows it",
                      "Time (s),Switch node (V),Current of Q1 (A)", *(f"{1e9 * x:.0f}e-9,{v:.2f},{i:.2f}" for x, v, i in zip(t, *rows))]) + "\n"


BUCK = ("Buck converter from 48 V to 12 V, imported from BuckConverter.kicad_pcb with Find Power Stage. EMC test at 3 m. The edges and the ringing of the "
        "signals are estimated; BuckConverter_Waveforms.csv has simulated ones to load. Drawn for this example, not a tested design.")
MOTOR = ("Motor controller with three half bridges. Board: 'BLDC Driver 4.6' by Benjamin Vedder (vedder.se), CC BY-SA 4.0; this project is adapted from it and under "
         "the same licence, see MotorController_LICENSE.txt. Needs 12 GB of free memory and about 5 minutes on 4 cores.")

if __name__ == "__main__":
    made = {"BuckConverter_Emission": ("BuckConverter.kicad_pcb", BUCK, "EN 55032 B", "200kHz", buck_signals),
            "MotorController_Emission": ("MotorController.kicad_pcb", MOTOR, "EN 61000-6-3", "20kHz", motor_signals)}
    for name, args in made.items():
        project(name, *args).save(HERE / f"{name}.hzn")
        print("wrote", HERE / f"{name}.hzn")
    (HERE / "BuckConverter_Waveforms.csv").write_text(waveforms(), encoding="utf-8")
    print("wrote", HERE / "BuckConverter_Waveforms.csv")
