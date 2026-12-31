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


def test_without_a_period():
    d = describe(np.linspace(0, 1e-6, 500), np.linspace(0, 5, 500))
    assert "period" not in d and d["max"] == 5 and SG.trapezoid(d) == {}
    assert "no switching" in SG.describe_text(d)
    assert "period" not in describe(np.linspace(0, 1e-6, 500), np.ones(500))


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
