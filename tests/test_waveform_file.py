"""Waveforms from oscilloscopes and simulators: every format gives the same signal, what cannot be used is refused, and what a waveform
looks like is measured right."""
import numpy as np
import pytest

from hertzon.model import schema, signals as SG
from hertzon.model.expr import Evaluator
from hertzon.model.waveform_file import SignalError, content, describe, read

T = 10e-6
t = np.arange(-5e-6, 20e-6, 4e-9)


def wave(t):
    """100 kHz, 0 to 48 V, 40 %, 20 ns up, 30 ns down."""
    return np.interp(np.mod(t, T), [0, 20e-9, 4e-6, 4.03e-6, T], [0, 48, 48, 0, 0])


v = wave(t) + 0.05 * np.sin(2 * np.pi * 3.1e6 * t)
i = 0.1 * v


def rows(form, *cols):
    return "\n".join(form(*x) for x in zip(*cols)) + "\n"


def german(form, *cols):
    return rows(lambda *x: form(*x).replace(".", ","), *cols)


SETTINGS = ["Record Length,6.250000e+03,", "Sample Interval,4.000000e-09,", "Trigger Point,1.250000000000e+03,", ",,", ",,", ",,", "Source,CH1,",
            "Vertical Units,V,", "Vertical Scale,1.0e+01,", "Horizontal Units,s,", "Horizontal Scale,2.5e-06,", "Pt Fmt,Y,", "Yzero,0.0,"]
FILES = {                                       # as the instruments and programs write them: text, names of the columns, encoding
    "header block": ("Model,MSO54\nLabel,CH1,CH2\nWaveform Type,ANALOG,\nHorizontal Units,s,\nSample Interval,4e-09,\nVertical Units,V,A\n,,\n"
                     "TIME,CH1,CH2\n" + rows(lambda *x: "%.6e,%.5g,%.5g" % x, t, v, i), ["CH1", "CH2"]),
    "settings beside the numbers": (rows(lambda k, a, b: (SETTINGS[k] if k < len(SETTINGS) else ",,") + ",%016.12f,%10.5f," % (a, b),
                                         range(len(t)), t, v), ["CH1"]),
    "units in the second line": ("x-axis,1,2\nsecond,Volt,Volt\n" + rows(lambda *x: "%+.10E,%+.5E,%+.5E" % x, t, v, i),
                                 ["Channel 1 (Volt)", "Channel 2 (Volt)"]),
    "numbered points": ("X,CH1,CH2,Start,Increment,\nSequence,Volt,Volt,-5.000000e-06,4.000000e-09,\n"
                        + rows(lambda *x: "%d,%.4e,%.4e,," % x, range(len(t)), v, i), ["CH1 (Volt)", "CH2 (Volt)"]),
    "no times": ("CH1V,CH2V,t0 =-5.000000e-06, tInc = 4.000000e-09,\n" + rows(lambda *x: "%.5e,%.5e,," % x, v, i), ["CH1V", "CH2V"]),
    "no times but the step": ("Sample Interval,4e-9\nCH1 (V),CH2 (V)\n" + rows(lambda *x: "%.5e,%.5e" % x, v, i), ["CH1 (V)", "CH2 (V)"]),
    "a trigger block": ("SCOPE,12345,Waveform\nSegments,1,SegmentSize,6250\nSegment,TrigTime,TimeSinceSegment1\n#1,29-Sep-2020 10:31:05,0\n"
                        "Time,Ampl\n" + rows(lambda *x: "%.9e,%.6f" % x, t, v), ["Ampl"]),
    "in s": ("in s,CH1 in V\n" + rows(lambda *x: "%.12E,%.5E" % x, t, v), ["CH1 in V"]),
    "microseconds, comma": ("Zeit;Kanal A;Kanal B\n(us);(V);(mV)\n\n" + german(lambda a, b, c: "%.8f;%.8f;%.8f" % (a * 1e6, b, c * 1e3), t, v, i),
                            ["Kanal A (V)", "Kanal B (V)"]),
    "milliseconds": ("Time,Channel A\n(ms),(V)\n\n" + rows(lambda a, b: "%.8f,%.8f" % (a * 1e3, b), t, v), ["Channel A (V)"]),
    "simulator": ("time\tV(sw)\tI(L1)\n" + rows(lambda *x: "%.15e\t%.6e\t%.6e" % x, t, v, i), ["V(sw)", "I(L1)"]),
    "old encoding": ("Time (µs);CH1 (V)\n" + rows(lambda a, b: "%.5f;%.5f" % (a * 1e6, b), t, v), ["CH1 (V)"], "cp1252"),
    "two bytes": ("Time (µs);CH1 (V)\n" + rows(lambda a, b: "%.5f;%.5f" % (a * 1e6, b), t, v), ["CH1 (V)"], "utf-16"),
    "times with three digits": ("Time (s),CH1 (V)\n" + rows(lambda *x: "%.2e,%.5f" % x, t, v), ["CH1 (V)"]),
    "spaces": ("# time v\n" + rows(lambda *x: "  %.6e   %.6e" % x, t, v), ["v"]),
    "spreadsheet": ("Zeit [ns];U_DS [V]\n" + german(lambda a, b: "%.1f;%.3f" % (a * 1e9, b), t, v), ["U_DS [V]"]),
}


@pytest.mark.parametrize("name", FILES)
def test_formats(name, tmp_path):
    text, names, *code = FILES[name]
    p = tmp_path / "wave.csv"
    p.write_bytes(text.encode(code[0] if code else "utf-8"))
    d = read(p)
    assert list(d["columns"]) == names and d["notes"] == []
    x, y = np.array(d["t"]), np.array(d["columns"][names[0]])
    assert len(x) == len(t) and x[-1] - x[0] == pytest.approx(t[-1] - t[0], rel=1e-3)
    assert abs(y - v).max() < 0.02
    if len(names) > 1:                            # also the one in mV
        assert abs(np.array(d["columns"][names[1]]) - i).max() < 0.01
    assert SG.find_period(SG._apart(x), y) == pytest.approx(T, rel=1e-3)


@pytest.mark.parametrize("text, message", [
    ("x-axis,1\nsecond,Volt\n" + rows(lambda a, b: "%.8E,%s" % (a, "9.99999E+37" if b > 47.9 else "%.5E" % b), t, v), "outside the screen"),
    ("Time,Channel A\n(us),(V)\n\n" + rows(lambda a, b: "%.8f,%s" % (a * 1e6, "∞" if b > 47.9 else "%.8f" % b), t, v), "outside the screen"),
    ("CH1\n" + rows(lambda b: "%.5f" % b, v), "The first column must be the time"),
    ("just\nsome\ntext\nwithout\nnumbers\n", "No waveform found"),
    ("Time,A\n1,2\n2,3\n", "No waveform found"),
    ("", "No waveform found"),
], ids=["over range", "infinity", "no time", "no numbers", "two points", "empty"])
def test_files_that_cannot_be_used(text, message, tmp_path):
    p = tmp_path / "wave.csv"
    p.write_text(text, encoding="utf-8")
    with pytest.raises(SignalError, match=message):
        read(p)


def test_long_files():
    """More points than a project keeps: the last periods, and where these have too many, means."""
    x = np.arange(0, 40 * T, 2e-9)
    d = read("time,v\n" + rows(lambda *x: "%.9e,%.5g" % x, x, wave(x)))
    assert len(d["t"]) == pytest.approx(3.1 * T / 2e-9, abs=2) and d["notes"] == ["Of 200000 points the last three periods are kept"]
    x = np.arange(300000) * 0.05e-9
    d = read("time,v\n" + rows(lambda *x: "%.12e,%.5g" % x, x, wave(x)))
    assert len(d["t"]) == 100000 and "Every 3 points are one now, 0.15 ns apart" in d["notes"][0]
    assert abs(np.array(d["columns"]["v"]) - wave(np.array(d["t"]))).max() < 0.5


# ---- what a waveform looks like -------------------------------------------------------------------------------------
def measured(period=T, lo=0.0, hi=48.0, duty=0.4, rise=20e-9, fall=35e-9, ring=0.2, fr=80e6, tau=40e-9, step=1e-9, noise=0.0, bits=0, periods=3.3):
    """A switched voltage as an oscilloscope shows it."""
    x = np.arange(0, periods * period, step) - 0.3 * period
    p, off = np.mod(x, period), rise / 2 + duty * period - fall / 2
    y = np.interp(p, [0, rise, off, off + fall, period], [lo, hi, hi, lo, lo])
    for a, s in ((rise, 1), (off + fall, -1)):
        d = np.mod(p - a, period)
        y = y + s * ring * (hi - lo) * np.exp(-d / tau) * np.sin(2 * np.pi * fr * d)
    y = y + np.random.default_rng(1).normal(0, noise, len(x)) if noise else y
    return x, np.round(y / (q := 1.4 * (hi - lo) / 2 ** bits)) * q if bits else y


@pytest.mark.parametrize("kw", [{}, dict(noise=0.2), dict(bits=8), dict(bits=8, noise=0.15, ring=0.35, fr=150e6, tau=25e-9),
                                dict(period=2e-6, lo=-3.0, hi=15.0, rise=5e-9, fall=4e-9, step=0.5e-9, ring=0.1, fr=200e6, tau=15e-9),
                                dict(ring=0.6, fr=60e6, tau=120e-9), dict(ring=0.0), dict(duty=0.02, ring=0.0), dict(duty=0.95, ring=0.0)])
def test_describe(kw):
    want = dict(period=T, lo=0.0, hi=48.0, duty=0.4, rise=20e-9, fall=35e-9, ring=0.2, fr=80e6, tau=40e-9) | kw
    d = describe(*measured(**kw))
    span = want["hi"] - want["lo"]
    assert d["period"] == pytest.approx(want["period"], rel=1e-4) and d["duty"] == pytest.approx(100 * want["duty"], abs=0.1)
    assert abs(d["low"] - want["lo"]) < 0.005 * span and abs(d["high"] - want["hi"]) < 0.005 * span
    assert d["rise"] == pytest.approx(want["rise"], rel=0.03) and d["fall"] == pytest.approx(want["fall"], rel=0.03)
    assert abs((d["start"] + want["period"] / 2) % want["period"] - want["period"] / 2) < 1e-9
    assert ("ring_percent" in d) == bool(want["ring"])
    if want["ring"]:
        assert d["ring_percent"] == pytest.approx(100 * want["ring"], rel=0.08)
        assert d["ring_frequency"] == pytest.approx(want["fr"], rel=0.01) and d["ring_decay"] == pytest.approx(want["tau"], rel=0.08)


@pytest.mark.parametrize("kw", [dict(rise=54.3e-9, fall=34.4e-9, ring=0.9, fr=65e6, tau=53e-9, duty=0.104, step=0.4e-9, bits=7),
                                dict(rise=6.4e-9, fall=58.5e-9, ring=0.5, fr=70e6, tau=20e-9, duty=0.85, step=0.4e-9, bits=7),
                                dict(rise=39.8e-9, fall=36e-9, ring=0.9, fr=42.4e6, tau=55e-9, duty=0.75, step=0.4e-9, noise=0.024, bits=6)])
def test_the_steps_of_the_converter_are_no_fast_edge(kw):
    d = describe(*measured(**kw))
    assert "rise_fast" not in d and "fall_fast" not in d and "missing" not in d
    assert d["rise"] == pytest.approx(kw["rise"], rel=0.03) and d["fall"] == pytest.approx(kw["fall"], rel=0.03)


def test_without_a_period():
    d = describe(np.linspace(0, 1e-6, 500), np.linspace(0, 5, 500))
    assert "period" not in d and d["max"] == 5 and SG.trapezoid(d) == {}
    assert "no regular switching" in SG.describe_text(d)
    assert "period" not in describe(np.linspace(0, 1e-6, 500), np.ones(500))
    x = np.arange(0, 4.2 * T, 5e-9)                     # a period, but no trapezoid
    d = describe(x, 3 * np.sin(2 * np.pi * x / T))
    assert d["period"] == pytest.approx(T, rel=1e-3) and SG.trapezoid(d) == {} and "does not switch between two levels" in SG.describe_text(d)


def levels(x, y, f, period=T, props=None):
    """Mean harmonic around the frequencies f (dB)."""
    p = {**schema.defaults(schema.SIGNAL), "Drive": "Voltage", **(props or {"Waveform": "Data", "Column": "f : c"})}
    s = {"active": False, "Frequency": f"{1 / period}Hz", "ports": {"p": p}, "data": {"f": {"t": list(x), "columns": {"c": list(y)}}}}
    out = []
    for a in f:
        n = np.arange(int(0.93 * a * period), int(1.07 * a * period) + 2)
        out.append(10 * np.log10(np.mean(abs(SG.harmonics(s, "p", Evaluator(), n)) ** 2)))
    return np.array(out)


@pytest.mark.parametrize("kw, limit", [(dict(noise=0.2), (40e6, 160e6)), (dict(noise=0.05), (120e6, 320e6)), ({}, (400e6, 400e6)),
                                       (dict(step=4e-9), (100e6, 100e6))])
def test_up_to_which_frequency_a_measurement_says_something(kw, limit):
    x, y = measured(**{"ring": 0.0, **kw})
    f, why = content(x, y, T)
    assert limit[0] * 0.99 <= f <= limit[1] * 1.01 and why == ("noise" if "noise" in kw else "step")
    if "noise" in kw:                              # below it the harmonics are right, above it too high
        true = levels(*measured(ring=0.0, step=0.5e-9), [0.5 * f, 2.5 * f])
        off = levels(x, y, [0.5 * f, 2.5 * f]) - true
        assert abs(off[0]) < 1.5 and off[1] > 6
        p = SG.trapezoid(describe(x, y))           # the trapezoid with its edges has no noise, and its envelope is a little higher
        assert abs(levels(x, y, [0.5 * f, 2.5 * f], props={**p, "Spectrum": "Exact"}) - true).max() < 1.5
        above = levels(x, y, [0.5 * f, 2.5 * f], props=p) - true
        assert above.min() > -0.5 and above.max() < 4


def test_trapezoid_has_the_place_of_the_waveform():
    """Two ports of a half bridge keep their phases when one of them is replaced by its trapezoid."""
    x, y = measured(ring=0.0, step=0.5e-9)
    p = SG.trapezoid(describe(x, y), "A")
    assert p["Low"] == "0A" and p["High"] == "48A" and p["RiseTime"] == "20ns" and p["RingAmplitude"] == "0"
    base = {**schema.defaults(schema.SIGNAL), "Drive": "Voltage"}
    s = {"active": False, "Frequency": "100kHz", "ports": {"a": {**base, "Waveform": "Data", "Column": "f : c"}, "b": {**base, **p}},
         "data": {"f": {"t": list(x), "columns": {"c": list(y)}}}}
    n = np.arange(1, 400)
    a, b = (SG.harmonics(s, k, Evaluator(), n) for k in "ab")
    assert abs(a - b).max() < 0.01 * abs(a).max()


def test_edges_as_short_as_the_points():
    d = describe(*measured(rise=3e-9, fall=3e-9, ring=0.0, step=4e-9))
    assert "measure with a shorter time per division" in SG.describe_text(d)
    assert "shorter time" not in SG.describe_text(describe(*measured()))


# ---- the trapezoid covers the spectrum of what was measured ---------------------------------------------------------
def half_bridge(on, V=48.0, I=15.0, L=5e-9, loss=12.0, gate=10.0, end=600e-9):
    """(t -> voltage of the low side, current of the high side) while the high side of a half bridge turns on or off: a gate resistor, the Miller
    capacitance, output capacitances that depend on the voltage, the inductance of the loop with a resistance beside it for its losses."""
    from scipy.integrate import solve_ivp
    soft = lambda x: np.log1p(np.exp(np.clip(x, -60, 60)))  # noqa: E731
    out, miller = (lambda v: 1.5e-9 / np.sqrt(1 + max(v, 0) / 4)), (lambda v: 0.3e-9 / (1 + max(v, 0) / 2))

    def slope(t, y):
        coil, high, low, g = y
        i = coil + (V - high - low) / loss
        most = 6 * soft((g - 3) / 0.1)                                      # A, 60 A/V above 3 V
        channel = most * np.tanh(max(high, -1) / (0.005 * most + 1e-9))
        dhigh = (i - channel) / out(high)
        drive = 10 * np.clip(t / 5e-9 if on else 1 - t / 5e-9, 0, 1)
        c = miller(high)
        return [(V - high - low) / L, dhigh, (i - I + 20 * soft((-low - 0.75) / 0.02)) / out(low), ((drive - g) / gate + c * dhigh) / (2e-9 + c)]

    start = [0, V + 0.8, -0.8, 0] if on else [I, 0.005 * I, V - 0.005 * I, 10]
    s = solve_ivp(slope, (0, end), start, method="LSODA", rtol=1e-6, atol=1e-7, max_step=1e-9, dense_output=True)

    def at(t):
        coil, high, low, _ = s.sol(np.clip(t, 0, end))
        return low, coil + (V - high - low) / loss
    return at


@pytest.mark.parametrize("kw, fast", [(dict(), False), (dict(gate=100.0), True), (dict(I=1.0, gate=47.0), None)])
def test_the_trapezoid_covers_the_spectrum(kw, fast):
    """A quick half bridge that rings, a slow one whose edges have a fast part, and one with little load, whose current is one high pulse when the
    capacitances are charged: voltage and current, also upside down, as an 8-bit oscilloscope with noise shows them. The trapezoid with the measured
    values is not below the waveform, or the text says by how much."""
    x = np.arange(0, 3.2 * T, 1e-9)
    p, up, down = np.mod(x - 1e-6, T), half_bridge(True, **kw), half_bridge(False, **kw)
    true = np.where(p < 0.35 * T, up(p), down(p - 0.35 * T))
    f = np.geomspace(30e6, 300e6, 25)
    for k, y in enumerate((*true, *-true)):
        noise = np.random.default_rng(2).normal(0, 0.004 * np.ptp(y), len(y))
        d = describe(x, np.round((y + noise) / (q := 1.4 * np.ptp(y) / 256)) * q)
        assert d["period"] == pytest.approx(T, rel=1e-3) and min(d["duty"], 100 - d["duty"]) == pytest.approx(36.5, abs=1.5)
        above, text = levels(x, y, f, props=SG.trapezoid(d)) - levels(x, y, f), SG.describe_text(d)
        assert above.min() > -1 or above.min() == pytest.approx(-d["missing"], abs=1) and f"miss up to {d['missing']:.1f} dB" in text
        assert above.max() < 45 and ("missing" in d) == (k % 2 == 1 and fast is None) and (fast is None or ("counts as" in text) == fast)


def test_a_fast_part_of_an_edge_counts():
    """An edge that goes up to 70 % at once and then slowly: its length alone hides what it radiates."""
    x = np.arange(0, 3.3 * T, 0.5e-9)
    y = np.interp(np.mod(x, T), [0, 4e-9, 40e-9, 5e-6, 5.03e-6, T], [0, 33.6, 48, 48, 0, 0])
    y += np.random.default_rng(1).normal(0, 0.1, len(x))
    d = describe(x, y)
    p = SG.trapezoid(d)
    assert d["rise"] > 30e-9 > 8e-9 > d["rise_fast"] > 5e-9 and "fall_fast" not in d
    assert p["RiseTime"] == f"{1e9 * d['rise_fast']:.4g}ns" and p["FallTime"] == f"{1e9 * d['fall']:.4g}ns"
    assert float(p["Delay"][:-2]) == pytest.approx(1e9 * ((d["start"] + (d["rise"] - d["rise_fast"]) / 2) % T), abs=0.1)     # the middle stays
    assert f"rising edge has more at high frequencies than a straight one, so for the emission it counts as {1e9 * d['rise_fast']:.3g} ns" in \
        SG.describe_text(d)
    f = np.geomspace(20e6, 120e6, 15)
    assert (levels(x, y, f, props=p) - levels(x, y, f)).min() > -1
    assert (levels(x, y, f, props={**p, "RiseTime": f"{d['rise']}s"}) - levels(x, y, f)).min() < -4


@pytest.mark.parametrize("sign", [1, -1])
def test_ringing_that_passes_both_levels(sign):
    """More than 100 % of ringing after one of the two edges, with noise: still one edge, and its size is right."""
    x, y = measured(ring=0.0, noise=0.3)
    d = np.mod(x, T) - 20e-9
    y = sign * (y + np.where(d > 0, 1.3 * 48 * np.exp(-d / 50e-9) * np.sin(2 * np.pi * 70e6 * d), 0))
    d = describe(x, y)
    assert d["period"] == pytest.approx(T, rel=1e-4) and d["duty"] == pytest.approx(40 if sign > 0 else 60, abs=0.2)
    assert (d["low"], d["high"]) == pytest.approx((0, 48) if sign > 0 else (-48, 0), abs=0.5)
    assert (d["ring_percent"], d["ring_frequency"], d["ring_decay"]) == pytest.approx((130, 70e6, 50e-9), rel=0.08)


@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize("first, end", [(8.0, 12.0), (5.0, 15.0), (0.2, 15.0)])
def test_current_with_the_ramp_of_an_inductor(first, end, sign):
    """The current of a switch in every converter goes up while the switch is on: its two edges have different heights."""
    x = np.arange(0, 3.3 * T, 1e-9) - 0.3 * T
    p = np.mod(x, T)
    y = np.interp(p, [0, 12e-9, 4e-6, 4.015e-6, T], [0, first, end, 0, 0])
    for a, size in ((12e-9, 0.3 * first), (4.015e-6, -0.3 * first)):
        d = np.mod(p - a, T)
        y += size * np.exp(-d / 25e-9) * np.sin(2 * np.pi * 90e6 * d)
    y = sign * (y + np.random.default_rng(1).normal(0, 0.03, len(x)))
    d = describe(x, np.round(y / 0.08) * 0.08)
    goes = d["high_goes" if sign > 0 else "low_goes"]
    assert d["period"] == pytest.approx(T, rel=1e-3) and goes == pytest.approx((sign * first, sign * end), abs=0.3) and "missing" not in d
    assert f"the {'upper' if sign > 0 else 'lower'} level goes from " in SG.describe_text(d, "A")
    assert min(abs(d["low"]), abs(d["high"])) < 0.1 and first < max(abs(d["low"]), abs(d["high"])) < end * 1.01
    f = np.geomspace(30e6, 100e6, 12)
    above = levels(x, y, f, props=SG.trapezoid(d, "A")) - levels(x, y, f)
    assert above.min() > -1 and above.max() < (8 if first > 1 else 12)              # one edge alone has gaps, two of different length fill them


def coil_current(x, period=5e-6, duty=0.15, first=0.0, last=5.4, edge=10e-9, ring=0.35, fr=90e6, tau=15e-9, pulse=0.0):
    """Current of a switch in a converter with little load: it starts from nothing (first=0), with the charge of the capacitances and ringing, or it
    ends there (last=0)."""
    p, on, high = np.mod(x, period), duty * period, max(first, last)
    y = np.interp(p, [0, edge if first else 1e-12, on, on + (edge if last else 1e-12), period], [0, first, last, 0, 0])
    return y + high * (p < on) * (pulse * np.exp(-((p - 12e-9) / 8e-9) ** 2) + ring * np.exp(-p / tau) * np.sin(2 * np.pi * fr * p))


@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize("kw", [dict(), dict(ring=0.1), dict(ring=0.0), dict(first=5.4, last=0.0, ring=0.1, tau=30e-9),
                                dict(period=1e-6, duty=0.33, first=1.0, last=0.0, ring=0.1, fr=84e6, tau=38e-9)])
def test_a_current_that_starts_from_nothing_or_ends_there(kw, sign):
    period, high = kw.get("period", 5e-6), max(kw.get("first", 0.0), kw.get("last", 5.4))
    x = np.arange(-0.7 * period, 2.9 * period, 1e-9)
    y = sign * coil_current(x, **kw)
    z = y + np.random.default_rng(2).normal(0, 0.003 * high, len(x))
    q = 1.4 * np.ptp(z) / 256
    d = describe(x, np.round(z / q) * q)
    assert d["period"] == pytest.approx(period, rel=1e-3) and d["high"] - d["low"] == pytest.approx(high, rel=0.06) and "missing" not in d
    assert d.get("ring_frequency") == (pytest.approx(kw.get("fr", 90e6), rel=0.15) if kw.get("ring", 0.35) else None)
    f = np.geomspace(30e6, 200e6, 12)
    assert (levels(x, y, f, period, SG.trapezoid(d, "A")) - levels(x, y, f, period)).min() > -1.5


@pytest.mark.parametrize("sign", [1, -1])
def test_a_pulse_is_no_trapezoid(sign):
    """The charge of the capacitances at the start of a small current: the text says how much a trapezoid would miss."""
    x = np.arange(-3.5e-6, 14.5e-6, 1e-9)
    y = sign * coil_current(x, pulse=1.5, ring=0.0)
    d = describe(x, y + np.random.default_rng(2).normal(0, 0.01, len(x)))
    f = np.geomspace(30e6, 100e6, 9)
    assert (levels(x, y, f, 5e-6) - levels(x, y, f, 5e-6, SG.trapezoid(d, "A"))).max() == pytest.approx(d["missing"], abs=2.5) and d["missing"] > 6
    assert "keep the waveform itself" in SG.describe_text(d, "A")


@pytest.mark.filterwarnings("error")
def test_odd_records_get_an_answer():
    """Noise, a sine, a triangle, too few points, uneven points: no exception, and a trapezoid only where one fits into the period."""
    trapezoids = 0
    for k in range(240):
        r = np.random.default_rng(k)
        n, periods, duty, edge = int(10 ** r.uniform(1.2, 3.5)), r.uniform(0.3, 12), r.uniform(0.01, 0.99), 10 ** r.uniform(-4, -1.2)
        x = np.sort(r.uniform(0, periods, n)) if k % 3 else np.linspace(0, periods, n)
        p = np.mod(x + r.uniform(0, 1), 1)
        y = [np.interp(p, [0, edge, duty, min(duty + edge, 0.999), 1], [0, 1, 1, 0, 0]), np.sin(2 * np.pi * p), r.normal(0, 1, n), (p < duty) * 1.0,
             np.interp(p, [0, duty, 1], [0, 1, 0]), np.zeros(n), np.exp(-p / duty) * np.sin(40 * p)][k % 7]
        y = y + r.choice([0, 0.001, 0.02, 0.2]) * r.normal(0, 1, n)
        d = describe(SG._apart(x * 1e-5), np.round(y * 100) / 100 if k % 2 else y)
        assert all(np.isfinite(v) for v in d.values() if isinstance(v, float)) and SG.describe_text(d)
        if SG.trapezoid(d):
            trapezoids += 1
            assert min(d["duty"], 100 - d["duty"]) / 100 * d["period"] > (d["rise"] + d["fall"]) / 2 > 0 and d["high"] > d["low"]
    assert trapezoids > 40


def test_long_records_are_quick(no_collection):
    from time import perf_counter
    x, y = measured(period=1e-6, rise=10e-9, fall=12e-9, tau=20e-9, periods=100, noise=0.2)
    at = perf_counter()
    d = describe(x, y)
    assert perf_counter() - at < 1.5 and d["rise"] == pytest.approx(10e-9, rel=0.05)


def light_load(x, period=5e-6, duty=0.15, Vin=48.0, Vout=12.0, coil=10e-6, C=400e-12, Q=6.0):
    """Voltage at the switches of a converter with little load: the current stops before the end of the period, and the node rings about the output
    voltage until the next one. (waveform, voltage before the rising edge)"""
    p, on = np.mod(x, period), duty * period
    empty, w = on * Vin / Vout, 1 / np.sqrt(coil * C)
    free = lambda q: Vout * (1 - np.exp(-w * q / 2 / Q) * np.cos(w * q))  # noqa: E731
    last = free(period - empty)
    y = np.interp(p, [0, 8e-9, on, on + 10e-9, empty, period], [last, Vin, Vin, -0.4, -0.4, 0]) * (p < empty) + free(np.maximum(p - empty, 0)) * (p >= empty)
    d = np.maximum(p - 8e-9, 0)
    return y + 0.3 * (Vin - last) * np.exp(-d / 20e-9) * np.sin(2 * np.pi * 120e6 * d) * (p < on), last


@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize("kw, periods", [({}, 3.3), (dict(Q=15.0, duty=0.05), 5.0), (dict(Vout=24.0, duty=0.3, Q=10.0), 2.4), (dict(Vout=5.0, duty=0.05), 1.5),
                                         (dict(period=2e-6, coil=2e-6, Q=10.0), 8.0)])
def test_a_converter_with_little_load(kw, periods, sign):
    """The slow ringing of the switch node is no switching: the period is that of the edges, and their heights are right."""
    period = kw.get("period", 5e-6)
    x = np.arange(-0.3 * period, (periods - 0.3) * period, 1e-9)
    y, last = light_load(x, **kw)
    d = describe(x, sign * np.round((y + np.random.default_rng(4).normal(0, 0.25, len(x))) / 0.26) * 0.26)
    assert d["period"] == pytest.approx(period, rel=1e-3)
    duty = 100 * kw.get("duty", 0.15)
    assert d["duty"] == pytest.approx(duty if sign > 0 else 100 - duty, abs=0.4) and (d["ring_frequency"], d["ring_decay"]) == pytest.approx((120e6, 20e-9), rel=0.15)
    level, change = ("low_goes", "the lower level goes from -0.") if sign > 0 else ("high_goes", "the upper level goes from 0.")
    assert d[level] == pytest.approx((-0.4 * sign, last * sign), abs=3) and change in SG.describe_text(d)
    f = np.geomspace(30e6, 300e6, 15)
    clean = np.arange(-0.05 * period, 1.25 * period, 0.5e-9)
    above = levels(x, y, f, period, SG.trapezoid(d)) - levels(clean, light_load(clean, **kw)[0], f, period)
    assert above.min() > -1 and above.max() < 15


def test_a_simulator_writes_few_points_where_nothing_happens():
    x = np.concatenate([np.array([0, 20e-9, 4e-6, 4.035e-6]) + k * T for k in range(3)])
    d = describe(x, np.tile([0, 48, 48, 0], 3))
    assert (d["period"], d["rise"], d["fall"], d["edge_step"]) == pytest.approx((T, 20e-9, 35e-9, 27.5e-9), rel=0.01)
    assert SG.describe_text(d).startswith("0 to 48 V, duty cycle 40.1 %, rise 20 ns, fall 35 ns (0 to 100 %)")
