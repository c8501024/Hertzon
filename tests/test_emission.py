"""Signals at the ports and the radiated emission: Fourier series, networks, test site, limits, and a loop against its formula."""
import json
import math
import os
import warnings
from pathlib import Path

import numpy as np
import pytest

from hertzon.model import emc, schema, signals as SG
from hertzon.model.design import Assignment, Design, EmissionSetup, Project, Setup, Sweep, project_from_dict
from hertzon.model.expr import Evaluator
from hertzon.solver import emission as EM
from hertzon.solver.results import ResultStore

EV = Evaluator()
C0 = 299792458.0
ROOT = Path(__file__).resolve().parents[1]


def _signals(ports, frequency="100kHz", data=None):
    return {"active": True, "Frequency": frequency, "data": data or {},
            "ports": {n: {**schema.defaults(schema.SIGNAL), **p} for n, p in ports.items()}}


def _site(**props):
    return {**schema.defaults(schema.EMISSION), **props}


# ---- waveforms ------------------------------------------------------------------------------------------------------
def test_trapezoid_has_the_harmonics_of_the_formula():
    s = _signals({"SW": dict(Drive="Voltage", High="48V", DutyCycle="30", RiseTime="20ns", FallTime="20ns", Spectrum="Exact")})
    n = np.array([1, 2, 7, 50, 333, 2000, 9999])
    T, tau, tr, A = 1e-5, 0.3e-5, 20e-9, 48
    want = 2 * A * tau / T * np.abs(np.sinc(n * tau / T) * np.sinc(n * tr / T)) / math.sqrt(2)
    assert np.abs(SG.harmonics(s, "SW", EV, n)) == pytest.approx(want, rel=1e-6, abs=1e-9)
    s["ports"]["SW"]["Spectrum"] = "Envelope"              # as in the textbooks: 1 / (pi f tr) instead of the sine above 1 / (pi tr)
    want = 2 * A * tau / T * np.abs(np.sinc(n * tau / T)) * np.minimum(1, T / (np.pi * n * tr)) / math.sqrt(2)
    assert np.abs(SG.harmonics(s, "SW", EV, n)) == pytest.approx(want, rel=1e-6, abs=1e-9)


@pytest.mark.parametrize("props", [dict(RiseTime="25ns", FallTime="25ns"), dict(RiseTime="20ns", FallTime="45ns"),
                                   dict(RiseTime="25ns", FallTime="25ns", RingAmplitude="30", RingFrequency="120MHz", RingDecay="30ns"),
                                   dict(RiseTime="8ns", FallTime="15ns", RingAmplitude="50", RingFrequency="60MHz", RingDecay="80ns"),
                                   dict(RiseTime="20ns", FallTime="45ns", CornerTime="6ns"),
                                   dict(RiseTime="8ns", FallTime="15ns", RingAmplitude="50", RingFrequency="60MHz", RingDecay="80ns", CornerTime="3ns"),
                                   dict(RiseTime="4ns", FallTime="4ns", RingAmplitude="90", RingFrequency="250MHz", RingDecay="10ns", CornerTime="5ns")])
def test_envelope_is_the_upper_bound_of_the_spectrum_and_has_no_gaps(props):
    s = _signals({"SW": dict(Drive="Voltage", High="48V", DutyCycle="45", Delay="3us", **props)}, "20kHz")
    n = np.arange(1, 50001)
    tops = lambda x: np.max(np.abs(x).reshape(-1, 20), axis=1)  # noqa: E731   (45 %: every 20th harmonic is zero)
    envelope = SG.harmonics(s, "SW", EV, n)
    assert SG.known(s, EV, 5e-5, 1e9) == []
    s["ports"]["SW"]["Spectrum"] = "Exact"
    exact = SG.harmonics(s, "SW", EV, n)
    assert np.all(tops(exact) < 1.003 * tops(envelope)) and np.max(tops(envelope) / tops(exact)) > 3
    a = 20 * np.log10(tops(envelope)[50:])                 # above 20 MHz: from one MHz to the next no step, in the exact one there is
    assert np.max(np.abs(np.diff(a))) < 1 and "SW: exact spectrum" in SG.known(s, EV, 5e-5, 1e9)[0]


def test_fast_switching_is_told_to_try_several_values():
    s = _signals({"SW": dict(Drive="Voltage"), "C": dict(Drive="Passive", C="1uF")}, "2.2MHz")
    note, = SG.known(s, EV, SG.period(s, EV), 1e9)
    assert "harmonics lie 2.2 MHz apart" in note and "try several" in note
    assert SG.known(s, EV, 1 / 900e3, 1e9) == [] == SG.known({**s, "ports": {"C": s["ports"]["C"]}}, EV, SG.period(s, EV), 1e9)


def test_voltage_and_current_of_a_half_bridge_keep_their_phase_in_the_envelope():
    """Edges of other lengths around the same moments: the two weaken each other nowhere, as the exact spectra do in every second lobe."""
    s = _signals({"V": dict(Drive="Voltage", High="48V", DutyCycle="40", RiseTime="15ns", FallTime="15ns", Delay="0.9975us"),
                  "I": dict(Drive="Current", High="12A", DutyCycle="40", RiseTime="10ns", FallTime="10ns", Delay="1us")})
    n = np.arange(1, 9000)
    n = n[n % 5 > 0]                                       # every fifth harmonic is zero
    assert np.allclose(np.angle(SG.harmonics(s, "V", EV, n) / SG.harmonics(s, "I", EV, n)), 0, atol=1e-6)


@pytest.mark.parametrize("corner", ["", "60ns", "150ns"])
def test_harmonics_rebuild_the_waveform_with_ringing_and_delay(corner):
    s = _signals({"SW": dict(Drive="Voltage", Low="-5V", High="400V", DutyCycle="40", RiseTime="100ns", FallTime="300ns", Delay="1.3us",
                             RingAmplitude="20", RingFrequency="5MHz", RingDecay="400ns", CornerTime=corner, Spectrum="Exact")})
    n = np.arange(1, 4000)
    c = SG.harmonics(s, "SW", EV, n)
    t, v = SG.waveform(s, "SW", EV, 5001)
    back = math.sqrt(2) * np.real(np.exp(2j * np.pi * np.outer(t, n) / 1e-5) @ c)
    assert np.max(np.abs(back - (v - np.trapezoid(v, t) / 1e-5))) < 1.0       # of a step of 405 V


def test_round_corners_lower_only_the_high_frequencies():
    """1 / (pi x 2 ns) = 159 MHz: nothing changes below, and above the spectrum falls by 60 instead of 40 dB per decade. The ringing keeps its size."""
    edges = dict(Drive="Voltage", High="48V", DutyCycle="40", RiseTime="10ns", FallTime="10ns", RingFrequency="90MHz", RingDecay="30ns")
    db = lambda ring, corner, f: 20 * np.log10(np.abs(SG.harmonics(_signals({"SW": dict(  # noqa: E731
        RingAmplitude=ring, CornerTime=corner, **edges)}), "SW", EV, np.round(np.array(f) / 1e5))))
    less = db("0", "", [30e6, 150.1e6, 250.1e6, 500.1e6, 1000.1e6]) - db("0", "2ns", [30e6, 150.1e6, 250.1e6, 500.1e6, 1000.1e6])
    assert less == pytest.approx([0, 0, 20 * math.log10(250 / 159.2), 20 * math.log10(500 / 159.2), 20 * math.log10(1000 / 159.2)], abs=0.02)
    assert np.array_equal(db("0", "0", [30e6, 1e9]), db("0", "", [30e6, 1e9]))
    f = np.r_[90.1e6, np.geomspace(91e6, 1e9, 50)]                      # at the frequency of the ringing nothing changes, above it is never more
    assert db("30", "2ns", f[:1]) == pytest.approx(db("30", "", f[:1]), abs=1e-6) and db("30", "", [1000.1e6]) - db("30", "2ns", [1000.1e6]) > 12
    assert all((db("30", x, f) - db("30", "", f)).max() < 1e-6 for x in ("0.5ns", "2ns", "4ns", "8ns"))
    sharp, soft = (SG.waveform(_signals({"SW": dict(RingAmplitude="30", CornerTime=c, **edges)}), "SW", EV, 100001)[1] for c in ("", "2ns"))
    assert np.abs(sharp - soft)[150:39000].max() < 0.1 and np.abs(sharp - soft)[:110].max() > 0.5         # 0.1 ns per point: the same from 15 ns on


def test_only_entered_edges_with_sharp_corners_are_an_upper_bound_at_high_frequencies():
    s = _signals({"SW": dict(Drive="Voltage", RiseTime="10ns", FallTime="40ns"), "C": dict(Drive="Passive", C="1uF"),
                  "I": dict(Drive="Current", RiseTime="20ns", FallTime="20ns")})
    assert SG.sharp_from(s, ["SW", "C", "I"], EV) == pytest.approx(180e6, rel=0.01) and SG.sharp_from(s, ["I"], EV) == pytest.approx(90e6, rel=0.01)
    s["ports"]["SW"]["CornerTime"], s["ports"]["I"]["Spectrum"] = "3ns", "Exact"
    assert SG.sharp_from(s, ["SW", "C", "I"], EV) is None


def test_what_the_oscilloscope_takes_away_is_added_again():
    t = np.arange(0, 2.5e-5, 1e-9)
    data = {"f": {"t": t, "columns": {"v": 24 * np.clip(5 * np.cos(2e5 * np.pi * t), -1, 1)}}}
    s = _signals({"P": dict(Drive="Voltage", Waveform="Data", Column="f : v", Spectrum="Exact")}, data=data)
    n = np.array([1, 501, 2001, 4001])
    plain = SG.harmonics(s, "P", EV, n)
    s["ports"]["P"]["Bandwidth"] = "200MHz"
    assert np.abs(SG.harmonics(s, "P", EV, n) / plain) == pytest.approx([1, math.sqrt(1 + 0.2505 ** 2), math.sqrt(2), math.sqrt(2)], rel=1e-4)
    for text, answer in (("200kHz", "0.2 MHz is too low. Enter it with its unit"), ("fast", "P, Bandwidth: Unknown"), ("-1GHz", "too low")):
        s["ports"]["P"]["Bandwidth"] = text
        with pytest.raises(SG.SignalError, match=answer):
            SG.harmonics(s, "P", EV, n)


@pytest.mark.parametrize("spectrum", ["Envelope", "Exact"])
@pytest.mark.parametrize("delay", ["0ns", "3.3us"])
def test_a_file_that_ends_with_the_period(spectrum, delay):
    """A point of the example lies one rounding error beside the start of its last period: it is one point, not an edge without duration, which it
    became with some delays. Then there was no result at all."""
    data = {"f": SG.read_csv(ROOT / "examples" / "BuckConverter_Waveforms.csv")}
    s = _signals({"P": dict(Drive="Voltage", Waveform="Data", Column="f : Switch node (V)", Spectrum=spectrum, Delay=delay)}, "200kHz", data)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        c = np.abs(SG.harmonics(s, "P", EV, np.arange(1, 5001)))
    assert np.all(np.isfinite(c)) and c[0] == pytest.approx(math.sqrt(2) / math.pi * 49.1 * math.sin(math.pi * 0.262), rel=0.02)


def test_csv_of_a_simulator_and_an_oscilloscope(tmp_path):
    t = np.arange(0, 5.05e-6, 5e-9)
    v = np.where(np.mod(t, 1e-6) < 0.3e-6, 12.0, 0.0)
    a = tmp_path / "sim.csv"
    a.write_text("time\tV(sw)\tI(L1)\n" + "".join(f"{x:.9e}\t{y}\t{-y / 4}\n" for x, y in zip(t, v)))
    b = tmp_path / "scope.csv"
    b.write_text("Model;ABC\nDate;1.1.2026\nTime (us);CH1\n" + "".join(f"{x * 1e6:.6f};{y}\n".replace(".", ",") for x, y in zip(t, v)))
    x, y = SG.read_csv(a), SG.read_csv(b)
    assert list(x["columns"]) == ["V(sw)", "I(L1)"] and list(y["columns"]) == ["CH1"]
    assert np.allclose(x["t"], y["t"]) and x["columns"]["V(sw)"] == y["columns"]["CH1"]
    assert SG.find_period(np.array(x["t"]), v) == pytest.approx(1e-6, rel=1e-3)
    s = _signals({"SW": dict(Drive="Voltage", Waveform="Data", Column="sim.csv : V(sw)", Spectrum="Exact")}, "", {"sim.csv": x})
    assert SG.period(s, EV) == pytest.approx(1e-6, rel=1e-3)
    ideal = _signals({"SW": dict(Drive="Voltage", High="12V", DutyCycle="30", RiseTime="5ns", FallTime="5ns", Spectrum="Exact")}, "1MHz")
    n = np.arange(1, 60)
    assert np.abs(SG.harmonics(s, "SW", EV, n)) == pytest.approx(np.abs(SG.harmonics(ideal, "SW", EV, n)), abs=0.02)
    with pytest.raises(SG.SignalError, match="time"):
        SG.read_csv("t,v\n1,1\n0,2\n3,3\n4,4\n5,5\n")
    with pytest.raises(SG.SignalError):
        SG.read_csv("no numbers\nat all\n")


def test_step_in_the_data_is_an_edge_and_an_open_end_is_named():
    d = {"t": [0, 1e-6, 1e-6, 2e-6, 2e-6], "columns": {"v": [0, 0, 1, 1, 0]}}
    s = _signals({"P": dict(Drive="Voltage", Waveform="Data", Column="f : v")}, "500kHz", {"f": d})
    assert abs(SG.harmonics(s, "P", EV, 1)[0]) == pytest.approx(2 / math.pi / math.sqrt(2), rel=1e-5)
    notes = []
    d["columns"]["v"] = [0, 0, 1, 1, 0.5]
    SG.harmonics(s, "P", EV, 1, notes=notes)
    assert "does not end its period" in notes[0]


@pytest.mark.parametrize("props, text", [
    (dict(DutyCycle="99.99", RiseTime="100ns"), "do not fit"), (dict(Waveform="Data"), "choose a waveform"),
    (dict(RingAmplitude="10", RingDecay="0"), "ringing"), (dict(RiseTime="0"), "rise time must be positive"),
    (dict(FallTime="-5ns"), "fall time must be positive"), (dict(RiseTime="0,5us"), r"P, Rise time.*decimals with a point"),
    (dict(High="48Volt"), "P, High: Invalid"), (dict(RingAmplitude="much"), "P, Ringing .*much"), (dict(CornerTime="-1ns"), "corner time is negative"),
    (dict(DutyCycle="1", CornerTime="0.1us"), "do not fit"), (dict(CornerTime="round"), "P, Corner time")])
def test_wrong_signals_are_named(props, text):
    d = Design()
    SG.set_(d, _signals({"P": dict(Drive="Voltage", **props)}))
    with pytest.raises(SG.SignalError, match=text):
        SG.harmonics(SG.get(d), "P", EV, 1)


@pytest.mark.parametrize("text, answer", [("100", "100 GHz. Enter it with its unit"), ("fast", "switching frequency: Unknown"), ("-1kHz", "positive"),
                                          ("", "enter the switching frequency")])
def test_wrong_switching_frequencies_are_named(text, answer):
    with pytest.raises(SG.SignalError, match=answer):
        SG.period(_signals({"P": dict(Drive="Voltage")}, text), EV)


def test_percent_may_carry_its_sign():
    a, b = (_signals({"P": dict(Drive="Voltage", DutyCycle=x, RingAmplitude=y)}) for x, y in (("40", "15"), ("40 %", "15%")))
    assert np.array_equal(SG.harmonics(a, "P", EV, [1, 700]), SG.harmonics(b, "P", EV, [1, 700]))


def _of_two(high="Current", low="Voltage", link="Passive", group="", ring="15", **more):
    return _signals({"High": dict(Drive=high, Group=group, **{"RingAmplitude": ring, **more}), "Low": dict(Drive=low, Group=group, RingAmplitude=ring),
                     "C": dict(Drive=link)})


@pytest.mark.parametrize("signals, texts", [
    (_of_two(), []), (_of_two(high="Source", low="Source", link="Open"), ["Nothing is connected to C"]),
    (_of_two(high="Voltage"), ["No port has a current"]), (_of_two(high="Voltage", group="A"), ["High, Low: only voltages, which short"]),
    (_of_two(low="Current"), ["No port has a voltage"]), (_of_two(link="Open"), ["No port holds a capacitor", "Nothing is connected to C"]),
    (_of_two(DutyCycle="0.4"), ["High: a duty cycle of 0.4 %, 40 ns"]), (_of_two(ring=""), ["No ringing is entered. Most"]),
    (_of_two(RingAmplitude=" "), ["No ringing is entered for High. Most"]), (_of_two(ring="0"), []),
    (_of_two(high="Source", low="Source", ring=""), [])])        # it can ring by itself, with its impedance and the loop
def test_what_looks_like_a_mistake_is_said(signals, texts):
    said = SG.hints(signals, ["High", "Low", "C"], EV, 1e-5)
    assert len(said) == len(texts) and all(x.startswith(t) for x, t in zip(said, texts))


@pytest.mark.parametrize("frequency, named", [("200kHz", False), ("193kHz", False), ("100kHz", False), ("", False), ("130kHz", True), ("400kHz", True)])
def test_a_waveform_with_another_switching_frequency_is_named(frequency, named):
    t = np.arange(0, 21e-6, 5e-9)
    v = np.interp(np.mod(t, 5e-6), [0, 1e-8, 2e-6, 2.01e-6, 5e-6], [0, 12, 12, 0, 0])
    s = _signals({"High": dict(Drive="Current", Waveform="Data", Column="f : i"), "Low": dict(Drive="Voltage"), "C": dict(Drive="Passive")},
                 frequency, {"f": {"t": t.tolist(), "columns": {"i": v.tolist()}}})
    assert sum("High: the waveform switches at 200 kHz" in x for x in SG.hints(s, ["High", "Low", "C"], EV, SG.period(s, EV))) == named


def test_signals_that_do_not_switch_are_no_low_emission():
    d = _design(["High", "Low", "C"], _signals({"High": dict(Drive="Current", High="0A"), "Low": dict(Drive="Voltage", Low="5V", High="5V")}))
    assert "nothing switches" in SG.check(d, EV)


def test_only_used_waveforms_are_stored_and_the_project_keeps_them(tmp_path):
    p = Project()
    d = p.designs[0]
    data = {"a.csv": {"t": [0, 1], "columns": {"x": [0, 1], "y": [1, 2]}}, "b.csv": {"t": [0, 1], "columns": {"z": [0, 1]}}}
    SG.set_(d, _signals({"P": dict(Drive="Current", Waveform="Data", Column="a.csv : y")}, data=data))
    d.emissions.append(EmissionSetup("Emission1"))
    d.emissions[0].props["Distance"] = "3m"
    q = project_from_dict(json.loads(json.dumps(p.to_dict()))).designs[0]
    assert SG.get(q)["data"] == {"a.csv": {"t": [0, 1], "columns": {"y": [1, 2]}}}
    assert SG.active(q) and q.emissions[0].props["Distance"] == "3m"
    SG.set_(q, None)
    assert SG.get(q) is None and "Signals" not in q.settings


def test_signals_and_emission_setups_leave_solutions_valid_and_follow_variables():
    from hertzon.model.varrename import rename_in_design
    from hertzon.solver.keys import model_key
    p = Project()
    d = p.designs[0]
    d.setups.append(Setup("Setup1"))
    key = model_key(p, d, d.setups[0])
    SG.set_(d, _signals({"P": dict(Drive="Voltage", High="Vbus/2")}, "fsw"))
    d.emissions.append(EmissionSetup("Emission1"))
    assert model_key(p, d, d.setups[0]) == key
    rename_in_design(d, lambda x: x.replace("Vbus", "Vdc").replace("fsw", "f0"), "Vbus", "Vdc")
    assert SG.get(d)["ports"]["P"]["High"] == "Vdc/2" and SG.get(d)["Frequency"] == "f0"


def test_a_closed_model_has_no_emission():
    """A 3D FEM design without an open region is said to radiate nothing, before it is analyzed for that."""
    from hertzon.model import emission_sweep as ES
    from hertzon.model.validate import validate
    p = Project()
    d = p.designs[0]
    d.settings["AutoOpen"] = "Off"
    assert "Auto Open" in ES.closed(d) and "Planar MoM" in ES.closed(d)
    d.emissions.append(EmissionSetup("Emission1"))
    assert any("closed all around" in c.message for c in validate(p, d))
    air = Assignment("Rad1", "Radiation", schema.defaults(schema.BOUNDARIES["Radiation"]))
    d.boundaries.append(air)
    assert not ES.closed(d)
    air.enabled = False
    assert ES.closed(d)
    d.settings["AutoOpen"] = "Auto Open"
    assert not ES.closed(d) and not any("closed all around" in c.message for c in validate(p, d))
    d.settings.update(AutoOpen="Off", SolutionType="Planar MoM")
    assert not ES.closed(d)


# ---- the network ----------------------------------------------------------------------------------------------------
def _store(tmp_path, f, S, names, z0=50.0, **more):
    st = ResultStore(tmp_path / "Setup1")
    st.folder.mkdir(parents=True, exist_ok=True)
    ports = [{"name": n, "number": i + 1, "kind": "Lumped Port"} for i, n in enumerate(names)]
    np.savez(st.folder / "sparams_Sweep.npz", freq=f, S=S, z0=np.full((len(f), len(names)), z0, complex), solved=f,
             ports=json.dumps(ports), **more)
    st.write_json("ports.json", ports)
    return st


def _design(names, signals):
    d = Design()
    for i, n in enumerate(names):
        d.excitations.append(Assignment(n, "Lumped Port", {**schema.defaults(schema.EXCITATIONS["Lumped Port"]),
                                                           "PortNumber": str(i + 1)}))
    SG.set_(d, signals)
    return d


def _s_of_z(Z, z0):
    n = Z.shape[-1]
    return np.array([(z / z0 - np.eye(n)) @ np.linalg.inv(z / z0 + np.eye(n)) for z in Z])


def test_port_voltages_and_currents_are_those_of_the_network(tmp_path):
    # three ports on coupled inductors: a voltage, a current and a capacitor with its resistance and inductance
    f = np.linspace(1e6, 100e6, 100)
    L = np.array([[20, 6, 3], [6, 15, 4], [3, 4, 12]]) * 1e-9
    Z = 2j * np.pi * f[:, None, None] * L + 0.01 * np.eye(3)
    s = _signals({"V": dict(Drive="Voltage", High="48V"), "I": dict(Drive="Current", High="10A", DutyCycle="20"),
                  "C": dict(Drive="Passive", R="5mOhm", L="1nH", C="100nF")}, "1MHz")
    names = ["V", "I", "C"]
    st, d = _store(tmp_path, f, _s_of_z(Z, 50.0), names), _design(names, s)
    got = EM.port_spectrum(st, d, EV, "Sweep")
    n = np.arange(1, 101)
    assert np.allclose(got["freq"], n * 1e6)
    v1, i2 = SG.harmonics(s, "V", EV, n), SG.harmonics(s, "I", EV, n)
    for k, w in enumerate(2 * np.pi * n * 1e6):
        z = 1j * w * L + 0.01 * np.eye(3)
        zc = 5e-3 + 1j * w * 1e-9 + 1 / (1j * w * 100e-9)
        # the current of a source flows through the part from plus to minus, so it comes out of the board at plus
        into = -i2[k]
        # unknown: I1, I3 with V1 = v1 and V3 = -zc I3
        i1, i3 = np.linalg.solve([[z[0, 0], z[0, 2]], [z[2, 0], z[2, 2] + zc]], [v1[k] - z[0, 1] * into, -z[2, 1] * into])
        assert np.allclose(got["I"][k], [i1, into, i3], rtol=1e-6)
        assert np.allclose(got["V"][k], z @ [i1, into, i3], rtol=1e-6)


def test_renormalized_ports_give_the_waves_of_the_solver(tmp_path):
    f = np.linspace(1e6, 10e6, 10)
    Z = np.array([[30 + 5j, 10], [10, 80 - 20j]]) * np.ones((10, 1, 1))
    s = _signals({"A": dict(Drive="Source", High="10V", R="20ohm"), "B": dict(Drive="Passive", R="75ohm")}, "1MHz")
    a = EM.Ports(_store(tmp_path / "a", f, _s_of_z(Z, 50.0), "AB"), _design("AB", s), EV, "Sweep")
    b = EM.Ports(_store(tmp_path / "b", f, _s_of_z(Z, 10.0), "AB", 10.0, z0_solver=np.full((10, 2), 50.0)), _design("AB", s), EV, "Sweep")
    wa, wb = (P.waves(f, P.harmonic(np.arange(1, 11))) for P in (a, b))
    assert np.allclose(wa[1], wb[1]) and np.allclose(wa[2], wb[2]) and not np.allclose(wa[0], wb[0])


def test_a_sweep_too_coarse_for_a_resonance_is_named(tmp_path):
    f = np.linspace(30e6, 1e9, 98)
    d = _design("A", _signals({"A": dict(Drive="Voltage")}, "1MHz"))
    P = EM.Ports(_store(tmp_path, f, np.full((98, 1, 1), 0.2 + 0j), "A"), d, EV, "Sweep")
    for q, board, text in ((5, True, ""), (100, True, "Around 300 MHz the emission changes quickly between the frequencies of the sweep: turn on 'More "
                                                     "frequencies at narrow resonances' in the sweep and analyze again"), (100, False, "use more points there")):
        rays = (1 / (1 + 2j * q * (f / 302e6 - 1)))[:, None, None] * np.ones((98, 1, 3))
        P.notes = []
        EM._check_steps(P, rays, f, board)
        assert P.notes == [] if not text else len(P.notes) == 1 and text in P.notes[0], P.notes
    EM._check_steps(P, rays[:6], f[:6])
    assert "few frequencies" in P.notes[-1]


def test_a_current_into_an_open_port_is_refused(tmp_path):
    f = np.linspace(1e6, 10e6, 10)
    s = _signals({"A": dict(Drive="Current")}, "1MHz")
    P = EM.Ports(_store(tmp_path, f, np.ones((10, 1, 1), complex), "A"), _design("A", s), EV, "Sweep")
    with pytest.raises(EM.EmissionError, match="contradict"):
        P.waves(f, P.harmonic(np.arange(1, 11)))


# ---- the test site --------------------------------------------------------------------------------------------------
def _dipole(p, r, k):
    """E (peak) of a short current element p (A m) at the origin, at r, all terms (near field included)."""
    R = np.linalg.norm(r)
    n = r / R
    x = 1j * k * R
    far = np.cross(np.cross(n, p), n) * -1j * k * 376.730313668 / (4 * np.pi * R)
    near = (3 * n * (n @ p) - p) * 376.730313668 / (4 * np.pi * R ** 2) * (1 + 1 / x)
    return (far + near) * np.exp(-x)


@pytest.mark.parametrize("p", [(1.0, 0, 0), (0, 0, 1.0), (0.4, -0.3, 0.8)])
@pytest.mark.parametrize("f", [30e6, 100e6, 400e6, 1e9])
def test_dipole_over_the_metal_floor(p, f):
    p, k = np.array(p), 2 * np.pi * f / C0
    site = EM.Site(_site(), EV)
    T, F = np.meshgrid(site.sphere, site.around, indexing="ij")
    n = np.stack([np.sin(T) * np.cos(F), np.sin(T) * np.sin(F), np.cos(T)])
    E = -1j * k * 376.730313668 / (4 * np.pi) * (p[:, None, None] - n * np.einsum("i,iab->ab", p, n))
    got = site.field(site.rays(site.waves(E, f))[None], np.array([f]))[0].max((1, 2))
    best = np.zeros(2)
    image = p * [-1, -1, 1]
    for h in site.scan:
        for az in site.around:
            d = np.array([10 * np.cos(az), 10 * np.sin(az), h])
            e = _dipole(p, d - [0, 0, 0.8], k) + _dipole(image, d + [0, 0, 0.8], k)
            best = np.maximum(best, [abs(e[1] * np.cos(az) - e[0] * np.sin(az)), abs(e[2])])
    for a, b in zip(got * math.sqrt(2), best):
        if b > 0.05 * best.max():
            assert abs(20 * np.log10(a / b)) < 0.5


def test_how_the_board_lies():
    """One axis points up, one side to the antenna. A side that points up or down gives way to the next one."""
    ways = ("+Z", "-Z", "+X", "-X", "+Y", "-Y")
    for up in ways:
        for front in ways:
            R = EM.Site(_site(Up=up, Front=front), EV).R
            assert np.linalg.det(R) == pytest.approx(1) and np.allclose(R.T @ R, np.eye(3))         # turned, not mirrored
            assert EM.axis_name(R[:, 2]) == up
            assert EM.axis_name(R[:, 0]) == (front if front[1] != up[1] else "+Y" if up[1] == "X" else "+X")
    old = _site()
    del old["Front"]                                        # a setup of an older file
    assert np.array_equal(EM.Site(old, EV).R, np.eye(3))


def test_limits():
    f = np.array([29e6, 30e6, 230e6, 231e6, 1e9, 1.1e9])
    line = lambda kind, d: EM.limit_line({"Limit": kind}, d, f)  # noqa: E731
    assert line("EN 55032 Class B", 10)[:5] == pytest.approx([np.nan, 30, 30, 37, 37], nan_ok=True)
    assert line("EN 55032 Class A", 3) == pytest.approx([np.nan, 50, 50, 57, 57, 56], nan_ok=True)
    assert line("EN 55032 Class A", 10)[5] == pytest.approx(56 + 20 * math.log10(0.3))
    assert line("EN 55032 Class A", 30)[1] == pytest.approx(40 - 20 * math.log10(3))
    assert np.all(np.isnan(line("None", 10)))
    c = {"Limit": "Custom", "LimitPoints": "30 40; 230 40; 230 47; 1000 47"}
    assert EM.limit_line(c, 7, f)[:5] == pytest.approx([np.nan, 40, 40, 47, 47], nan_ok=True)
    with pytest.raises(EM.EmissionError, match="Limit points"):
        EM.limit_line({**c, "LimitPoints": "30"}, 10, f)


# ---- a solved design ------------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def loop(tmp_path_factory):
    """A square copper loop, 20 mm wide, on a thin board, solved with Planar MoM."""
    pytest.importorskip("hertzon_mom")
    from hertzon.model.design import Command
    from hertzon.solver.planar import PlanarRun
    from hertzon.solver.results import results_dir
    p = Project()
    d = p.designs[0]
    d.settings["SolutionType"] = "Planar MoM"
    from hertzon.model.materials import Material
    p.materials.append(Material(name="foam", permittivity="1.05", loss_tangent="0"))
    d.add_object("CreateBox", "Board", material="foam", Position="-15mm,-15mm,0", XSize="30mm", YSize="30mm", ZSize="0.5mm")
    for n, x, y, w, h in (("Loop", -10.5, -10.5, 21, 21), ("Hole", -9.5, -9.5, 19, 19), ("Slot", 9.5, -0.5, 1, 1), ("Port", 9.5, -0.5, 1, 1)):
        d.add_object("CreateRectangle", n, Position=f"{x}mm,{y}mm,0.5mm", Axis="Z", XSize=f"{w}mm", YSize=f"{h}mm")
    d.obj("Loop").history.append(Command.new("Subtract", Tools="Hole,Slot", KeepOriginals="False"))
    d.obj("Hole").consumed_by = d.obj("Slot").consumed_by = "Loop"
    d.boundaries.append(Assignment("Cu", "Finite Conductivity", {**schema.defaults(schema.BOUNDARIES["Finite Conductivity"]),
                                   "UseThickness": "True", "Thickness": "35um", "TwoSided": "True"}, objects=["Loop"]))
    d.excitations.append(Assignment("Gate", "Lumped Port", {**schema.defaults(schema.EXCITATIONS["Lumped Port"]), "PortNumber": "1",
                                    "IntegrationLine": "10mm,-0.5mm,0.5mm;10mm,0.5mm,0.5mm"}, objects=["Port"]))
    st = Setup("Setup1", props=schema.defaults(schema.PLANAR_SETUP))
    st.props.update(Frequency="100MHz", Board="As drawn")
    sw = Sweep("Sweep")
    sw.props.update(Distribution="Linear Count", Start="30MHz", Stop="300MHz", Count="28", SaveFarFields="True")
    st.sweeps.append(sw)
    d.setups.append(st)
    path = tmp_path_factory.mktemp("loop") / "loop.hzn"
    p.save(path)
    out = results_dir(path, d.name, "Setup1")
    out.mkdir(parents=True)
    PlanarRun(p, d, st, out).run()
    return p, d, ResultStore(out)


@pytest.mark.parametrize("up", ["+Z", "+X"])
def test_current_loop_against_its_formula(loop, up):
    p, d, st = loop
    SG.set_(d, _signals({"Gate": dict(Drive="Current", High="1A", RiseTime="2ns", FallTime="2ns")}, "10MHz"))
    r = EM.emission(st, d, d.evaluator(p), "Sweep", _site(Up=up))
    assert not [n for n in r["notes"] if "points there" in n]
    n = np.round(r["freq"] / 10e6).astype(int)
    assert list(n) == list(range(3, 31))
    amp = np.abs(SG.harmonics(SG.get(d), "Gate", EV, n))
    odd = n % 2 == 1                     # the even harmonics of a 50 % duty cycle are zero
    site = EM.Site(_site(), EV)
    k = 2 * np.pi * r["freq"] / C0
    want = np.zeros(len(n))
    for h in site.scan:                  # magnetic dipole m = I A: E = eta k^2 m sin(angle) / (4 pi r) at right angles to m
        r1, r2 = math.hypot(10, h - 0.8), math.hypot(10, h + 0.8)
        path = [np.exp(-1j * k * x) / x for x in (r1, r2)]
        if up == "+Z":                   # flat on the table: horizontal field
            e = 10 / r1 * path[0] - 10 / r2 * path[1]
        else:                            # standing: vertical field in the plane of the loop
            e = 10 / r1 * path[0] + 10 / r2 * path[1]
        want = np.maximum(want, np.abs(e))
    want = 20 * np.log10(376.73 * k ** 2 * 0.02 ** 2 / (4 * np.pi) * want * np.maximum(amp, 1e-12) * 1e6)
    got = r["EmissionHorizontal" if up == "+Z" else "EmissionVertical"]
    assert np.max(np.abs((got - want)[odd])) < 0.6
    assert np.all(r["Margin"] == pytest.approx(r["Limit"] - r["Emission"]))
    w = EM.worst(r)
    assert w[0]["Margin"] == pytest.approx(np.nanmin(r["Margin"]))


def test_all_angles_find_what_the_test_site_misses(loop):
    p, d, st = loop
    ev = d.evaluator(p)
    SG.set_(d, _signals({"Gate": dict(Drive="Current", High="1A", RiseTime="2ns", FallTime="2ns", DutyCycle="37", Spectrum="Exact")}, "10MHz"))
    every = []
    for up in ("+Z", "+X", "-Y"):
        r = EM.emission(st, d, ev, "Sweep", _site(Up=up))
        assert np.all(r["EmissionAllAngles"] >= r["Emission"] - 0.01)         # an upper bound for every way to place the board
        assert r["MarginAllAngles"] == pytest.approx(r["Limit"] - r["EmissionAllAngles"], nan_ok=True)
        every.append(r["EmissionAllAngles"])
    assert np.ptp(every, axis=0).max() < 0.1                                  # and the same for all of them
    # the maximum of a small loop, eta k^2 I A / (4 pi r), twice for the reflection on the floor
    n = np.round(r["freq"] / 10e6).astype(int)
    amp = np.abs(SG.harmonics(SG.get(d), "Gate", EV, n))
    k = 2 * np.pi * r["freq"] / C0
    want = 20 * np.log10(2 * 376.73 * k ** 2 * 0.02 ** 2 / (4 * np.pi * 10) * amp * 1e6)
    assert np.max(np.abs(every[0] - want)) < 0.6
    r = EM.emission(st, d, ev, "Sweep", _site(Site="Free space"))
    assert np.max(np.abs(every[0] - r["EmissionAllAngles"] - 20 * math.log10(2))) < 0.01


def test_upper_edge_fills_dips_only():
    x = np.array([5, 1, 6, 7, 0, 0, 8, 20, 9, 8, 7, 6, 5, 4, 3, 2.0])
    want = np.array([5, 5.5, 6, 7, 22 / 3, 23 / 3, 8, 20, 9, 8, 7, 6, 5, 4, 3, 2.0])      # a line over a dip; peaks and slopes stay
    assert np.allclose(EM._upper(x, 5), want) and np.allclose(EM._upper(x[::-1], 5), want[::-1])
    assert np.allclose(EM._upper(np.stack([x, -x], 1), 5)[:, 0], want) and np.array_equal(EM._upper(x, 1), x)
    ramp = np.arange(20.0)
    assert np.array_equal(EM._upper(ramp, 7), ramp) and np.array_equal(EM._upper(ramp[::-1], 7), ramp[::-1])
    ramp[::4] = -180
    assert np.allclose(EM._upper(ramp, 7), [3, 3, 3, *range(3, 20)])              # at the end up to the first top


@pytest.mark.parametrize("duty, step", [("25", 0.6), ("40", 0.6), ("10", 2)])
def test_harmonics_that_the_duty_cycle_suppresses_leave_no_dips(loop, monkeypatch, duty, step):
    """At 25 % every fourth harmonic is zero: the reports show the upper edge, plots at one of them take a strong one beside it."""
    p, d, st = loop
    ev = d.evaluator(p)
    gate = dict(Drive="Current", High="1A", RiseTime="2ns", FallTime="2ns", DutyCycle=duty)
    SG.set_(d, _signals({"Gate": gate}, "1MHz"))
    up = EM.emission(st, d, ev, "Sweep", _site())
    with monkeypatch.context() as m:
        m.setattr(EM, "_upper", lambda levels, width: levels)
        low = EM.emission(st, d, ev, "Sweep", _site())
    n = np.arange(30, 301)
    own = np.abs(np.sin(np.pi * n * float(duty) / 100))                        # how strong the duty cycle makes every harmonic
    for k in ("Emission", "EmissionHorizontal", "EmissionAllAngles", "EmissionFullTurn"):
        assert low[k].min() < -100 and np.max(np.abs(np.diff(up[k]))) < step   # the lines without the dips
        assert np.all(up[k] >= low[k] - 1e-9) and up[k].max() == low[k].max() and up[k][own > 0.999] == pytest.approx(low[k][own > 0.999], abs=0.05)
    assert np.array_equal(up["Margin"], up["Limit"] - up["Emission"]) and np.ptp(up["AntennaHeight"]) < 1.1
    assert set(up["Azimuth"]) <= set(low["Azimuth"][own > 0.3])                # the angles of strong harmonics
    a, b = low["over_azimuth"](100e6), up["over_azimuth"](100e6)
    assert a["freq"] == 100e6 and a["Emission"].max() < -100
    assert 0 < abs(b["freq"] - 100e6) < 6e6 and b["Emission"].max() == pytest.approx(up["Emission"][up["freq"] == b["freq"]][0], abs=0.1)
    assert up["pattern"](100e6)["freq"] == b["freq"]
    w, k = EM.port_waves(st, d, ev, "Sweep", 100e6)
    assert 0 < abs(k - 100) < 6 and own[k - 30] > 0.8 and abs(w[1]) > 1e-4
    k = int(n[(own > 0.5) & (n > 100)][0])
    assert EM.port_waves(st, d, ev, "Sweep", k * 1e6)[1] == k                  # a harmonic that is strong enough itself
    SG.set_(d, _signals({"Gate": dict(gate, Spectrum="Exact")}, "1MHz"))
    assert EM.emission(st, d, ev, "Sweep", _site())["Emission"].min() < -100   # exact: every harmonic as it is


def test_far_fields_are_calculated_once_for_a_solution(loop, monkeypatch):
    """Another distance or another signal needs no new far fields, another way to place the board and another solution do."""
    from hertzon.solver import farfield_post
    p, d, st = loop
    ev, calls, real = d.evaluator(p), [], farfield_post.far_field_grid
    monkeypatch.setattr(farfield_post, "far_field_grid", lambda *a, **k: calls.append(1) or real(*a, **k))
    monkeypatch.setattr(EM, "_last", (None, None))

    def level(high="1A", **more):
        SG.set_(d, _signals({"Gate": dict(Drive="Current", High=high, RiseTime="2ns", FallTime="2ns", DutyCycle="37")}, "10MHz"))
        return EM.emission(st, d, ev, "Sweep", _site(**more))["Emission"]
    first = level()
    assert np.allclose(level("2A") - first, 20 * math.log10(2), atol=1e-3)
    near, count = level(Distance="3m"), len(calls)
    assert count == 1 and np.min(near - first) > 3
    level(Up="+X")
    assert len(calls) == 2
    file = st.folder / "huygens_Sweep.npz"
    os.utime(file, ns=(0, file.stat().st_mtime_ns + 10 ** 9))                  # solved again
    again = level(Up="+X", Distance="3m")
    assert len(calls) == 3
    monkeypatch.setattr(EM, "_last", (None, None))
    assert np.array_equal(again, level(Up="+X", Distance="3m")) and np.array_equal(near, level(Distance="3m"))


def test_level_over_the_angle_and_the_steps_of_a_measurement(loop):
    p, d, st = loop
    ev = d.evaluator(p)
    SG.set_(d, _signals({"Gate": dict(Drive="Current", High="1A", RiseTime="2ns", FallTime="2ns")}, "10MHz"))
    r = EM.emission(st, d, ev, "Sweep", _site(Up="+X"))
    k = int(np.argmin(abs(r["freq"] - 110e6)))
    a = r["over_azimuth"](112e6)                                               # the harmonic next to it
    assert a["freq"] == pytest.approx(110e6) and a["Azimuth"][[0, -1]] == pytest.approx([0, 360])
    assert a["Emission"].max() == pytest.approx(r["Emission"][k], abs=0.02)
    assert a["EmissionAllAngles"].max() == pytest.approx(r["EmissionAllAngles"][k], abs=0.02)
    assert np.all(a["EmissionAllAngles"] >= a["Emission"] - 0.01)
    # the loop stands: the vertical field follows |cos| of the angle to its plane
    top = a["Azimuth"][np.argmax(a["EmissionVertical"])]
    want = a["EmissionVertical"].max() + 20 * np.log10(np.maximum(abs(np.cos(np.radians(a["Azimuth"] - top))), 1e-9))
    use = want > want.max() - 15
    assert np.max(np.abs(a["EmissionVertical"] - want)[use]) < 0.4
    # one antenna height; the highest of all of them is that of the frequency plot
    levels = [r["over_azimuth"](110e6, h)["Emission"] for h in np.arange(1, 4.01, 0.1)]
    assert np.max(levels, axis=0) == pytest.approx(a["Emission"], abs=1e-6)
    # fixed angles and heights of a laboratory: the same values there, nothing in between
    lab = EM.emission(st, d, ev, "Sweep", _site(Up="+X", AngleStep="45deg", HeightStep="1m"))
    b = lab["over_azimuth"](110e6, 2.0)
    assert b["measured"] == pytest.approx(np.arange(0, 360, 45)) and a["measured"] is None
    assert b["EmissionVertical"] == pytest.approx(r["over_azimuth"](110e6, 2.0)["EmissionVertical"], abs=0.01, rel=0.005)
    assert lab["EmissionFullTurn"] == pytest.approx(r["Emission"], abs=0.1)             # 1 m steps of the antenna, the whole turn
    assert set(np.round(lab["AntennaHeight"], 6)) <= {1, 2, 3, 4} and np.all(lab["Emission"] <= r["Emission"] + 0.01)
    assert lab["EmissionAllAngles"] == pytest.approx(r["EmissionAllAngles"], abs=1e-3)      # nothing hidden by the steps
    four = EM.emission(st, d, ev, "Sweep", _site(Up="+X", AngleStep="90deg", AngleStart="300deg"))
    assert four["angles"] == pytest.approx([30, 120, 210, 300])
    one = EM.emission(st, d, ev, "Sweep", _site(Up="+X", AngleStep="360deg", AngleStart="30deg"))
    assert np.unique(np.round(one["Azimuth"], 6)) == pytest.approx([30]) and np.all(one["Emission"] <= four["Emission"] + 1e-3)
    assert one["EmissionVertical"][k] == pytest.approx(a["EmissionVertical"][30], abs=0.01)
    with pytest.raises(EM.EmissionError, match="turntable step"):
        EM.emission(st, d, ev, "Sweep", _site(AngleStep="0.1deg"))
    # the solver of an older project: a setup without the two steps
    old = {k: v for k, v in _site(Up="+X").items() if k not in ("AngleStep", "HeightStep")}
    assert EM.emission(st, d, ev, "Sweep", old)["Emission"] == pytest.approx(r["Emission"])



def test_limits_of_the_other_standards():
    f = np.array([50e6, 150e6, 500e6, 970e6, 2e9])
    line = lambda name, d: EM.limit_line({"Limit": name}, d, f)  # noqa: E731
    assert line("FCC Part 15 Class B", 3) == pytest.approx([40, 43.52, 46.02, 53.98, 53.98], abs=0.01)
    assert line("FCC Part 15 Class A", 10) == pytest.approx([39.08, 43.52, 46.44, 49.54, 49.54], abs=0.01)
    assert line("FCC Part 15 Class B", 10) == pytest.approx(line("FCC Part 15 Class B", 3) - 20 * math.log10(10 / 3))
    assert line("EN IEC 61000-6-3", 10)[:4] == pytest.approx([30, 30, 37, 37]) and line("EN 55011 Group 1 Class A", 3)[2] == 57
    # the generic standards give 10 m and a formula for the other distances, 20 dB per decade; the others a table with 3 m
    assert line("EN IEC 61000-6-4", 3) == pytest.approx([50.46, 50.46, 57.46, 57.46, 56], abs=0.01)
    assert set(schema.LIMITS) == set(EM._LIMITS) | {"Custom", "None"}


def test_a_site_without_a_floor_has_its_own_limits():
    """The European standards have lower limits for a fully anechoic room, as the reflection of the floor is missing there."""
    f = np.array([30e6, math.sqrt(30 * 230) * 1e6, 229.9e6, 230e6, 231e6, 1e9, 2e9])
    line = lambda name, d, site="Free space": EM.limit_line({"Limit": name, "Site": site}, d, f)  # noqa: E731
    assert line("EN 55032 Class B", 3) == pytest.approx([42, 38.5, 35, 35, 42, 42, 50], abs=0.01)
    assert line("EN 55032 Class A", 10)[:6] == pytest.approx([42, 38.5, 35, 35, 42, 42], abs=0.01)
    assert line("EN IEC 61000-6-4", 3) == pytest.approx([52, 48.5, 45, 45, 52, 52, 56], abs=0.01)
    assert line("EN 55011 Group 1 Class B", 10)[0] == pytest.approx(42 + 20 * math.log10(0.3))
    for name in EM._LIMITS:
        assert bool(EM.floor_missing({"Limit": name, "Site": "Free space"})) == name.startswith("FCC")
        assert not EM.floor_missing({"Limit": name, "Site": "Ground plane"})
    assert np.array_equal(line("FCC Part 15 Class A", 3), line("FCC Part 15 Class A", 3, "Ground plane"), equal_nan=True)


@pytest.fixture(scope="module")
def two(tmp_path_factory):
    """Two square copper loops next to each other, solved with Planar MoM."""
    pytest.importorskip("hertzon_mom")
    from hertzon.model.design import Command
    from hertzon.solver.planar import PlanarRun
    from hertzon.solver.results import results_dir
    p = Project()
    d = p.designs[0]
    d.settings["SolutionType"] = "Planar MoM"
    d.add_object("CreateBox", "Board", material="FR4_epoxy", Position="-15mm,-30mm,1mm", XSize="30mm", YSize="60mm", ZSize="0.5mm")
    for i, y in ((1, -15), (2, 15)):
        for n, x, dy, w, h in (("Loop", -10.5, -10.5, 21, 21), ("Hole", -9.5, -9.5, 19, 19), ("Slot", 9.5, -0.5, 1, 1), ("Port", 9.5, -0.5, 1, 1)):
            d.add_object("CreateRectangle", f"{n}{i}", Position=f"{x}mm,{y + dy}mm,1.5mm", Axis="Z", XSize=f"{w}mm", YSize=f"{h}mm")
        d.obj(f"Loop{i}").history.append(Command.new("Subtract", Tools=f"Hole{i},Slot{i}", KeepOriginals="False"))
        d.obj(f"Hole{i}").consumed_by = d.obj(f"Slot{i}").consumed_by = f"Loop{i}"
        d.excitations.append(Assignment(f"P{i}", "Lumped Port", {**schema.defaults(schema.EXCITATIONS["Lumped Port"]), "PortNumber": str(i),
                                        "IntegrationLine": f"10mm,{y - 0.5}mm,1.5mm;10mm,{y + 0.5}mm,1.5mm"}, objects=[f"Port{i}"]))
    d.boundaries.append(Assignment("Cu", "Finite Conductivity", {**schema.defaults(schema.BOUNDARIES["Finite Conductivity"]),
                                   "UseThickness": "True", "Thickness": "35um", "TwoSided": "True"}, objects=["Loop1", "Loop2"]))
    st = Setup("Setup1", props=schema.defaults(schema.PLANAR_SETUP))
    st.props.update(Frequency="100MHz", Board="As drawn")
    sw = Sweep("Sweep")
    sw.props.update(Distribution="Linear Count", Start="30MHz", Stop="300MHz", Count="28", SaveFarFields="True")
    st.sweeps.append(sw)
    d.setups.append(st)
    path = tmp_path_factory.mktemp("two") / "two.hzn"
    p.save(path)
    out = results_dir(path, d.name, "Setup1")
    out.mkdir(parents=True)
    PlanarRun(p, d, st, out).run()
    return p, d, ResultStore(out)


def _drive(d, a, b, **groups):
    gate = dict(Drive="Current", RiseTime="2ns", FallTime="2ns", DutyCycle="37", Spectrum="Exact")
    SG.set_(d, _signals({"P1": dict(gate, High=a, Group=groups.get("P1", "")), "P2": dict(gate, High=b, Group=groups.get("P2", ""))}, "10MHz"))


def test_the_parts_of_two_sources_add_up(two):
    p, d, st = two
    ev = d.evaluator(p)
    _drive(d, "2A", "1A", P1="Bridge A", P2="Bridge B")
    r = EM.emission(st, d, ev, "Sweep", _site(Up="+X"))
    assert r["groups"] == ["Bridge A", "Bridge B"]
    a, b = (r[EM.group_quantity(n)] for n in r["groups"])
    assert a - b == pytest.approx(np.full(len(a), 20 * math.log10(2)), abs=0.35)            # the same loop with twice the current
    for k in (3, 10, 20):
        s = r["shares"](k)
        assert sum(s.values()) == pytest.approx(100, abs=0.1) and s["Bridge A"] == pytest.approx(66.7, abs=2)
    # one source against the other: its part is negative
    _drive(d, "2A", "-1A")
    q = EM.emission(st, d, ev, "Sweep", _site(Up="+X"))
    s = q["shares"](3)
    assert q["groups"] == ["P1", "P2"] and s["P2"] < -80 and sum(s.values()) == pytest.approx(100, abs=0.1)
    # both ports in one group: nothing to tell apart
    _drive(d, "2A", "1A", P1="A", P2="A")
    assert EM.emission(st, d, ev, "Sweep", _site(Up="+X"))["groups"] == []
    # one source alone: the other port stays connected
    _drive(d, "2A", "1A")
    w, n = EM.port_waves(st, d, ev, "Sweep", 120e6)
    w1, w2 = (EM.port_waves(st, d, ev, "Sweep", 120e6, x)[0] for x in ("P1", "P2"))
    assert n == 12 and all(w1[m] + w2[m] == pytest.approx(w[m]) for m in w)


def test_what_a_ringing_can_add():
    """The allowance: the quality factor of a resonant circuit, for a ringing at any frequency up to 500 MHz."""
    f = np.array([30e6, 100e6, 300e6, 500e6, 600e6, 700e6, 1e9])
    for size in (10.0, 20.0, 6.0):
        add, q = EM.ringing(f, size), 10 ** (size / 20)
        assert np.allclose(add[:4], size) and np.all(np.diff(add) <= 0) and add[5] < 0.5 and add[6] == 0
        assert add[4] == pytest.approx(-20 * math.log10(abs(1 - 1.2 ** 2 + 1.2j / q)))
    assert np.all(EM.ringing(f, 0.0) == 0)
    # round corners: their level is lower from 1 / (pi x corner time) on, and the one with a ringing is that of sharp ones with the same ringing
    add, soft = (EM.ringing(f, 10.0, x) for x in (0.0, 2e-9))
    assert np.allclose(soft[:2], add[:2]) and np.allclose(soft[2:4] - add[2:4], 20 * np.log10(np.pi * f[2:4] * 2e-9))
    assert EM.ringing(f[:, None], 10.0, np.array([0.0, 2e-9])) == pytest.approx(np.stack([add, soft], 1)) and 0 < soft[6] < 10
    for text in ("-1", "70", "much"):
        with pytest.raises(EM.EmissionError, match="llowance for ringing"):
            EM.Site(_site(RingingAllowance=text), EV)
    assert EM.Site(_site(RingingAllowance="6 dB"), EV).ringing == 6 and EM.Site(_site(RingingAllowance=""), EV).ringing == 0
    assert EM.Site({k: v for k, v in _site().items() if k != "RingingAllowance"}, EV).ringing == 10       # a setup of an older file


def test_ringing_that_is_not_in_the_signals_is_named_and_sized(two):
    p, d, st = two
    ev, edges = d.evaluator(p), dict(Drive="Current", RiseTime="2ns", FallTime="2ns", DutyCycle="37", Spectrum="Exact")
    both = lambda a="", b="", more="1A", **k: SG.set_(d, _signals({"P1": dict(edges, High="2A", RingAmplitude=a),  # noqa: E731
                                                                     "P2": dict(edges, High=more, RingAmplitude=b, **k)}, "10MHz"))
    both()
    r = EM.emission(st, d, ev, "Sweep", _site(Up="+X"))
    assert np.all(r["Ringing"] == 10) and np.all(r["RingingAllAngles"] == 10) and (r["ringing"], r["quiet"]) == (10, [])
    assert np.all(r["over_azimuth"](120e6)["Ringing"] == 10) and EM.worst(r, 1)[0]["Ringing"] == 10
    assert not any("inging" in x for x in r["notes"])                                       # the verdict says it, with what it means
    assert not EM.emission(st, d, ev, "Sweep", _site(Up="+X", RingingAllowance="0"))["Ringing"].any()
    # one of two has a ringing: the allowance is for the other one alone, as if its current were that much higher
    both("20")
    r = EM.emission(st, d, ev, "Sweep", _site(Up="+X"))
    both("20", more=f"{10 ** 0.5}A")
    q = EM.emission(st, d, ev, "Sweep", _site(Up="+X"))
    assert r["quiet"] == ["P2"] and r["ringing"] == 10 and 0 < r["Ringing"].min() and r["Ringing"].max() < 10
    assert np.allclose(r["Emission"] + r["Ringing"], q["Emission"], atol=0.01)
    assert np.allclose(r["EmissionAllAngles"] + r["RingingAllAngles"], q["EmissionAllAngles"], atol=0.01)
    a, b = (x["over_azimuth"](120e6) for x in (r, q))
    assert np.allclose(a["Emission"] + a["Ringing"], b["Emission"], atol=0.01)
    assert np.allclose(a["EmissionAllAngles"] + a["RingingAllAngles"], b["EmissionAllAngles"], atol=0.01)
    # a corner time lowers the level, not the edge of the light red area: how round an edge is says nothing about a ringing that nobody entered
    edges["Spectrum"] = "Envelope"
    both()
    sharp = EM.emission(st, d, ev, "Sweep", _site(Up="+X"))
    assert sharp["round"] is False and "sharp corners around" not in emc.ringing_text(sharp)
    for a, b in (("4ns", "4ns"), ("4ns", ""), ("", "3ns")):     # the same corners at all ports, or not
        edges["CornerTime"] = a
        both(CornerTime=b)
        r = EM.emission(st, d, ev, "Sweep", _site(Up="+X"))
        high = r["freq"] > 150e6
        assert r["Ringing"][high].min() > 10.1 and r["round"] and "10 dB to the level of sharp corners around its frequency" in emc.ringing_text(r)
        assert np.allclose(r["Emission"] + r["Ringing"], sharp["Emission"] + 10, atol=0.02) and np.all(r["Emission"][high] < sharp["Emission"][high] - 0.1)
        assert np.allclose(r["EmissionAllAngles"] + r["RingingAllAngles"], sharp["EmissionAllAngles"] + 10, atol=0.02)
        a, b = (x["over_azimuth"](240e6) for x in (r, sharp))
        assert np.allclose(a["Emission"] + a["Ringing"], b["Emission"] + 10, atol=0.02)
    edges.update(CornerTime="", Spectrum="Exact")
    for a, b in (("20", "10"), ("20", "0"), ("0", "0")):    # both are known, 0: none was measured
        both(a, b)
        r = EM.emission(st, d, ev, "Sweep", _site(Up="+X"))
        assert not r["Ringing"].any() and not r["RingingAllAngles"].any() and r["ringing"] == 0


def test_slow_switching_is_read_like_its_single_edges(two):
    """An inverter with 4 kHz: 30 harmonics in the bandwidth of the receiver. Below 20 kHz the reading depends on the edges, not on how often
    they come, and the shares are those of all harmonics in it, not of the one in the middle."""
    p, d, st = two
    ev = d.evaluator(p)
    gate = dict(Drive="Current", RiseTime="50ns", FallTime="50ns")
    r = {}
    for f in (16e3, 4e3):
        SG.set_(d, _signals({"P1": dict(gate, High="2A", DutyCycle="37"), "P2": dict(gate, High="1A", DutyCycle="37", Delay=f"{0.41 / f}")}, f"{f}Hz"))
        r[f] = EM.emission(st, d, ev, "Sweep", _site(Up="+X"))
    a, b = r[16e3], r[4e3]
    assert b["harmonics"] == 67501 and np.all(np.diff(b["freq"]) == pytest.approx(8e3)) and a["harmonics"] == len(a["freq"])
    assert np.max(np.abs(np.interp(a["freq"], b["freq"], b["Emission"]) - a["Emission"])) < 1.6
    # the reading at 30 and 300 MHz has the harmonics to both sides, too
    assert b["freq"][0] == 30e6 and b["freq"][-1] == 300e6 and np.max(np.abs(np.diff(b["Emission"]))) < 0.1
    parts = np.array([[b["shares"](k)[n] for n in ("P1", "P2")] for k in np.linspace(500, len(b["freq"]) - 500, 12).astype(int)])
    assert np.allclose(parts.sum(1), 100, atol=0.1) and np.allclose(parts[:, 0], 88, atol=1.5)       # twice the field at other times


def test_names_of_sources_stay_apart():
    s = _signals({n: dict(Drive="Voltage") for n in ("SW+", "SW-", "X")} | {"C": dict(Drive="Passive")})
    g = EM.groups(s, ["SW+", "SW-", "X", "C"])
    assert len({EM.group_quantity(n) for n in g}) == 3 and not any(m[3] for m in g.values())


@pytest.mark.parametrize("up", ["+Z", "+X", "-Y"])
def test_pattern_in_every_direction(two, up):
    """The pattern has the levels of the test site and of all angles, and turns with the board."""
    pytest.importorskip("PySide6")
    from hertzon.gui import emission_view as EV_
    p, d, st = two
    _drive(d, "2A", "1A")
    r = EM.emission(st, d, d.evaluator(p), "Sweep", _site(Up=up, Site="Free space"))
    q = r["pattern"](110e6)
    k = int(np.argmin(abs(r["freq"] - 110e6)))
    db = lambda x: 20 * np.log10(x * 1e6)  # noqa: E731
    assert q["all"].shape == (181, 361) and db(q["all"].max()) == pytest.approx(r["EmissionAllAngles"][k], abs=0.02)
    assert np.ptp(q["all"][0]) < 1e-3 * q["all"].max() and q["all"][:, 0] == pytest.approx(q["all"][:, 360])        # one value at the pole
    # free space: the antenna is at the height of the board, so the horizontal cut is what it sees
    a = r["over_azimuth"](110e6)
    both = 10 * np.log10(10 ** (a["EmissionHorizontal"] / 10) + 10 ** (a["EmissionVertical"] / 10))
    use = both > both.max() - 20
    assert np.all(db(EV_.cut_values(q["all"], EV_.HORIZONTAL))[use] <= both[use] + 0.05)
    assert np.all(db(EV_.cut_values(q["all"], EV_.HORIZONTAL))[use] >= a["Emission"][use] - 0.05)
    for cut in (EV_.FRONT, EV_.SIDE):
        v = EV_.cut_values(q["all"], cut)
        assert len(v) == 361 and v[0] == pytest.approx(v[360]) and np.max(np.abs(np.diff(v))) < 0.05 * v.max()
    assert EV_.axis_name(q["R"], 0, 0) == up


def test_measured_angles_are_marked_and_the_whole_turn_stays(two):
    p, d, st = two
    _drive(d, "2A", "1A")
    ev = d.evaluator(p)
    whole, lab = (EM.emission(st, d, ev, "Sweep", _site(Up="+X", **x)) for x in ({}, dict(AngleStep="180deg", AngleStart="90deg")))
    assert lab["EmissionFullTurn"] == pytest.approx(whole["Emission"], abs=0.01) == whole["EmissionFullTurn"]
    assert np.all(lab["Emission"] <= lab["EmissionFullTurn"] + 0.01) and set(lab["Azimuth"]) <= {90, 270}
    a, b = whole["over_azimuth"](110e6), lab["over_azimuth"](110e6)
    assert b["measured"] == pytest.approx([90, 270]) and a["Emission"] == pytest.approx(b["Emission"], abs=0.01)
    k = int(np.argmin(abs(lab["freq"] - 110e6)))
    assert np.interp(b["measured"], b["Azimuth"], b["Emission"]).max() == pytest.approx(lab["Emission"][k], abs=0.02)
    assert sum(lab["shares"](k).values()) == pytest.approx(100, abs=0.1)


def test_side_that_faces_the_antenna(two):
    """Another side in front moves the scale of the angles by 90 deg. What the whole turn shows stays the same."""
    p, d, st = two
    _drive(d, "2A", "1A")
    at = lambda **x: EM.emission(st, d, d.evaluator(p), "Sweep", _site(Up="+X", **x))  # noqa: E731
    y, z = at(Front="+Y"), at(Front="+Z")                   # with X up the order is Y, Z, -Y, -Z
    assert y["Emission"] == pytest.approx(z["Emission"], abs=0.02) and np.ptp(y["over_azimuth"](110e6)["Emission"]) > 3
    a, b = y["over_azimuth"](110e6), z["over_azimuth"](110e6)
    for k in ("EmissionHorizontal", "EmissionVertical", "EmissionAllAngles", "Emission_P1"):
        assert b[k][:271] == pytest.approx(a[k][90:], abs=0.02) and b[k][270:] == pytest.approx(a[k][:91], abs=0.02)
    # one angle: the side in front, or the other one and a quarter turn
    one, turned, other = at(Front="+Z", AngleStep="360deg"), at(Front="+Y", AngleStep="360deg", AngleStart="90deg"), at(Front="+Y", AngleStep="360deg")
    assert one["Emission"] == pytest.approx(turned["Emission"], abs=0.02) and np.max(np.abs(one["Emission"] - other["Emission"])) > 1


def test_harmonics_within_the_bandwidth_add_up(loop):
    p, d, st = loop
    ev = d.evaluator(p)
    # the same edges ten times as often: with 20 kHz seven or more harmonics are in 120 kHz
    level = {}
    for f in ("20kHz", "400kHz"):
        SG.set_(d, _signals({"Gate": dict(Drive="Current", High="1A", DutyCycle="31", RiseTime="5ns", FallTime="5ns")}, f))
        r = EM.emission(st, d, ev, "Sweep", _site())
        level[f] = np.max(r["Emission"][r["freq"] < 60e6])
    # amplitude of a line ~ 1/T, their number in the bandwidth ~ T: filter weight sum_n 2^-(n 20/60)^2 = 6.4
    # lines, |sin(pi n 0.31)| of the two edges on average 2 / pi
    assert level["20kHz"] - level["400kHz"] == pytest.approx(20 * math.log10(6.39 * 2 / math.pi * 20 / 400), abs=1.0)


def test_what_is_missing_is_named(loop, tmp_path):
    p, d, st = loop
    ev = d.evaluator(p)
    SG.set_(d, None)
    with pytest.raises(EM.EmissionError, match="No port has a signal"):
        EM.emission(st, d, ev, "Sweep", _site())
    SG.set_(d, _signals({"Gate": dict(Drive="Voltage", RiseTime="0.1ns", FallTime="0.1ns")}, "1GHz"))
    with pytest.raises(EM.EmissionError, match="No harmonic"):
        EM.emission(st, d, ev, "Sweep", _site())
    SG.set_(d, _signals({"Gate": dict(Drive="Voltage")}, "50Hz"))
    with pytest.raises(EM.EmissionError, match="Enter 1kHz"):
        EM.emission(st, d, ev, "Sweep", _site())
    SG.set_(d, _signals({"Gate": dict(Drive="Voltage", High="")}, "50kHz"))
    with pytest.raises(EM.EmissionError, match="^Edit Sources > Signals: enter the high level of Gate"):
        EM.emission(st, d, ev, "Sweep", _site())
    SG.set_(d, _signals({"Gate": dict(Drive="Voltage")}, "1MHz"))
    with pytest.raises(EM.EmissionError, match="over a band"):
        EM.emission(st, d, ev, "LastAdaptive", _site())


def test_magnetic_field_over_the_board(two, monkeypatch):
    """The plot over the board: the field of the loops on their axis (Biot-Savart), one source alone, below the board, the range."""
    pytest.importorskip("pyvista")
    from types import SimpleNamespace
    from hertzon.gui import site_fields as SF
    from hertzon.model.design import FieldPlot
    p, d, st = two
    _drive(d, "2A", "0A")
    doc = SimpleNamespace(project=p, design=d, evaluator=lambda: d.evaluator(p))
    monkeypatch.setattr(SF.F, "store_for", lambda doc, sol: (st, "Sweep"))
    monkeypatch.setattr(SF, "_cache", {})
    fp = FieldPlot("H", SF.MAGNETIC, "Setup1 : Sweep", props={**{x.name: x.default for x in SF.PROPS[SF.MAGNETIC]}, "freq": "40MHz", "height": "10mm"})
    (grid, look), = SF.overlay(doc, fp)[0]
    v, xyz = np.asarray(grid.point_data["H [dBµA/m]"]), np.asarray(grid.points)
    I = abs(SG.harmonics(SG.get(d), "P1", EV, [4])[0])                                      # effective value
    a, z = 0.01, 0.01
    axis = 1e6 * 2 * I * a * a / (math.pi * (a * a + z * z) * math.sqrt(2 * a * a + z * z))  # square loop, side 2a
    k = int(np.argmin(np.hypot(xyz[:, 0], xyz[:, 1] + 0.015)))
    assert v[k] == pytest.approx(20 * math.log10(axis), abs=0.5)
    assert look["clim"][1] == pytest.approx(v.max()) and look["clim"][1] - look["clim"][0] == pytest.approx(40)
    assert xyz[:, 2].min() >= 0.0115 - 1e-9 and np.argmax(xyz[:, 2]) == np.argmax(v)          # 10 mm over the upper face, the relief on top
    fp.props.update(side="Below", relief="0")
    (low, _), = SF.overlay(doc, fp)[0]
    assert np.asarray(low.points)[:, 2] == pytest.approx(np.full(low.n_points, 0.001 - 0.01))
    # the second source alone: nothing drives it
    _drive(d, "2A", "1A")
    fp.props.update(source="P2", side="Above")
    text = SF.overlay(doc, fp)[1]
    (alone, _), = SF.overlay(doc, fp)[0]
    assert "P2 alone" in text and np.asarray(alone.points)[np.argmax(np.asarray(alone.point_data["H [dBµA/m]"])), 1] > 0
    with pytest.raises(ValueError):
        SF.check(doc, "height", "-1mm")
    assert SF.check(doc, "relief", "9") == "5" and SF.check(doc, "low", "") == ""
