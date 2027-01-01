"""Causal Huray surface roughness in the line formulas, the Transmission Line Calculator and the circuits, and on the way
between circuit and 3D (the 3D FEM itself: test_huray_roughness.py)."""
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from hertzon.model import circuit as CK
from hertzon.model import line_calc as LC
from hertzon.model import schema
from hertzon.model.design import Design, Project
from hertzon.solver import circuit as SC
from hertzon.solver import tlines as TL

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
SIGMA, HURAY = 5.8e7, (0.5e-6, 2.9)
PROPS = {"RoughnessModel": "Huray", "NoduleRadius": "0.5um", "SurfaceRatio": "2.9"}
NEW = tuple(PROPS)
LINES = {
    "Microstrip": lambda f, c: TL.microstrip(f, 0.21e-3, 0.1e-3, 35e-6, 3.66, 0.0037, c),
    "Stripline": lambda f, c: TL.stripline(f, 0.25e-3, 0.6e-3, 17e-6, 3.66, 0.0037, c),
    "Coplanar": lambda f, c: TL.cpw(f, 1e-3, 0.2e-3, 0.508e-3, 35e-6, 3.66, 0.0037, c, True),
    "Coax": lambda f, c: TL.coax(f, 0.91e-3, 2.98e-3, 2.1, 0.0002, c),
}


# ---- one formula ----------------------------------------------------------------------------------------------
def test_one_formula_without_emerge():
    code = ("import sys; from hertzon.solver import tlines, circuit; from hertzon.model import line_calc, routing; "
            "tlines.huray_factor(1e9, 5.8e7, 5e-7, 2.9); sys.exit('emerge' in sys.modules)")
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0
    pytest.importorskip("emerge")
    from hertzon.solver import edge_loss
    assert edge_loss.huray_factor is TL.huray_factor


# ---- the lines ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", LINES)
@pytest.mark.parametrize("f", [1e9, 10e9, 60e9])
def test_rough_metal_is_a_series_impedance(name, f):
    """The line is that of its L and C, with (Hc (1 + j) - j) Rs r in series instead of Rs r."""
    def line(cond):
        return LINES[name](f, cond)
    (z, g), (_, g0) = line(SIGMA), line(0.0)
    rz, rg = TL.rough_line(line, f, SIGMA, huray=HURAY)
    rs = 2 * z * (g.real - g0.real)                                         # Rs r of smooth metal
    surface = TL.huray_factor(f, SIGMA, *HURAY) * (1 + 1j) - 1j
    wl, wc, gd = z * g.imag, g.imag / z, 2 * g0.real / z
    want = np.sqrt((1j * wl + surface * rs) * (1j * wc + gd))
    assert rg.imag == pytest.approx(want.imag, rel=2e-4)
    assert rg.real == pytest.approx(want.real, rel=3e-3)
    assert rz == pytest.approx(math.sqrt((wl + surface.imag * rs) / wc), rel=1e-9) and rz > z


def test_the_added_inductance_is_that_of_walls_that_move_back():
    """Exact for a coaxial line: a surface reactance X is an air gap of the depth X / (w mu0) in every wall for the
    magnetic field, and none for the electric one."""
    f, di, do = 10e9, 0.91e-3, 2.98e-3
    z, g = TL.rough_line(lambda c: TL.coax(f, di, do, 2.1, 0, c), f, SIGMA, huray=HURAY)
    z0, g0 = TL.coax(f, di, do, 2.1, 0, SIGMA)
    depth = TL.rough_surface(f, SIGMA, huray=HURAY)[1] * TL.surface_resistance(f, SIGMA) / (2 * math.pi * f * TL.MU0)
    s = math.sqrt(math.log((do + 2 * depth) / (di - 2 * depth)) / math.log(do / di))
    assert s > 1.001 and z / z0 - 1 == pytest.approx(s - 1, rel=0.01) and g.imag / g0.imag == pytest.approx(z / z0)


def test_limits_and_the_other_model():
    def line(c):
        return LINES["Microstrip"](10e9, c)
    assert TL.rough_line(line, 10e9, SIGMA) == line(SIGMA)                    # smooth metal: the same bits
    k = TL.roughness_factor(10e9, SIGMA, 1.8e-6)
    assert TL.rough_line(line, 10e9, SIGMA, 1.8e-6) == line(SIGMA / k ** 2)       # Hammerstad-Jensen: as before
    z, g = TL.rough_line(line, 10e9, SIGMA, huray=(0.5e-6, 0.0))              # no nodules
    assert z == line(SIGMA)[0] and g == pytest.approx(line(SIGMA)[1], rel=1e-12)
    for f in (0.0, 1e3):
        assert np.all(np.isfinite(TL.rough_line(lambda c: LINES["Coax"](f, c), f, SIGMA, huray=HURAY)))


def _values(kind, **extra):
    from hertzon.model.expr import Evaluator
    return LC.defaults(kind, Evaluator(model_unit="mm")) | extra


ROUGH = {"RoughnessModel": "Huray", "NoduleRadius": 0.5e-6, "SurfaceRatio": 2.9}


@pytest.mark.parametrize("kind", LC.TYPES)
def test_calculator(kind):
    f = 12e9
    smooth, rough = (LC.analyze(kind, _values(kind, **x), f, 10e-3).values for x in ({}, ROUGH))
    assert rough["k_rough"] == pytest.approx(1 + 1.5 * 2.9 / (1 + (q := 2.0898e-6 / math.sqrt(12) / 0.5e-6) + q * q / 2),
                                             rel=1e-3)
    assert "k_rough" not in smooth and rough["alpha"] > 1.05 * smooth["alpha"]
    assert 1 < rough["beta"] / smooth["beta"] < 1.02 and rough["phase"] > smooth["phase"]
    none = LC.analyze(kind, _values(kind, **ROUGH, **{}) | {"SurfaceRatio": 0.0}, f).values
    assert none["beta"] == pytest.approx(smooth["beta"], rel=1e-12) and "k_rough" not in none


def test_calculator_waveguide_against_the_perturbation_formula():
    """alpha + j beta of TE10 with walls of the impedance Zs (Pozar for the loss; the reactance has the same factor)."""
    v = _values("Rectangular waveguide", **ROUGH)
    a, b, f = v["A"], v["Bw"], 10e9
    k = 2 * math.pi * f / TL.C0
    beta = math.sqrt(k ** 2 - (math.pi / a) ** 2)
    form = (2 * b * math.pi ** 2 + a ** 3 * k ** 2) / (a ** 3 * b * beta * k * TL.ETA0)
    rs = TL.surface_resistance(f, SIGMA)
    loss, added = TL.rough_surface(f, SIGMA, huray=HURAY)
    r = LC.analyze("Rectangular waveguide", v, f).values
    assert r["alpha"] == pytest.approx(form * rs * loss, rel=1e-3)
    assert r["beta"] - beta == pytest.approx(form * rs * added, rel=1e-3)


@pytest.mark.parametrize("kind", ["Rectangular waveguide", "SIW"])
def test_wave_impedance_falls_when_beta_grows(kind):
    f = 12e9
    smooth, rough = (LC.analyze(kind, _values(kind, **x), f).values for x in ({}, ROUGH))
    assert rough["Z0"] == pytest.approx(2 * math.pi * f * TL.MU0 / rough["beta"], rel=1e-6)
    assert rough["Z0"] / smooth["Z0"] == pytest.approx(smooth["beta"] / rough["beta"], rel=1e-9) and rough["Z0"] < smooth["Z0"]


def test_calculator_synthesis_finds_the_rough_line():
    for kind, solve, target in (("Microstrip", "W", {"Z0": 50}), ("Coupled microstrip", ("W", "S"), {"Z0e": 60, "Z0o": 42})):
        v = _values(kind, **ROUGH, H=0.1e-3)
        out = LC.synthesize(kind, v, 10e9, solve, target)
        r = LC.analyze(kind, out, 10e9).values
        assert all(r[k] == pytest.approx(x, rel=1e-4) for k, x in target.items())
        smooth = LC.synthesize(kind, _values(kind, H=0.1e-3), 10e9, solve, target)
        assert out["W"] > 1.005 * smooth["W"]                               # more inductance: a wider strip


def test_calculator_simulation(monkeypatch):
    """The simulated cross-section stays; the metal is added to it."""
    from hertzon.solver import xsection as XS
    monkeypatch.setattr(XS, "solve_at", lambda items, f, *_: {
        x: XS.Table(x, np.array([f]), np.array([1j * 2 * np.pi * f / TL.C0 * 1.7]), np.array([48.0])) for x in items})
    (z, g), = LC.simulate("Microstrip", _values("Microstrip"), 10e9)
    (rz, rg), = LC.simulate("Microstrip", _values("Microstrip", **ROUGH), 10e9)
    loss, added = TL.rough_surface(10e9, SIGMA, huray=HURAY)
    s = rz / z
    assert z == 48 and s > 1.001 and rg.imag == pytest.approx(g.imag * s)
    assert rg.real * s == pytest.approx(g.real * loss) and s * s - 1 == pytest.approx(2 * g.real * added / g.imag)


# ---- circuits -------------------------------------------------------------------------------------------------
def _through(kind="MLIN", **props):
    line = CK.Component("X1", kind, 80, 0, 0, {**CK.TYPES[kind].props, "L": "20mm", **props})
    d = Design(name="Net", kind="circuit")
    port = {"Z0": "50ohm"}
    d.components = [CK.Component("Sub1", "SUBST", -200, 200, props=dict(CK.TYPES["SUBST"].props)),
                    CK.Component("Port1", "PORT", 0, 40, 0, dict(port)), line,
                    CK.Component("Port2", "PORT", 160, 40, 0, dict(port))]
    d.wires = [CK.Wire([[0, 0], [40, 0]]), CK.Wire([[120, 0], [160, 0]])]
    p = Project()
    p.designs.append(d)
    return p, d, d.components[0] if kind != "COAX" else line


def _gamma(p, d, f=10e9):
    s = SC.analyze(p, d, np.array([f])).S[0]
    gl = np.arccosh((1 - s[0, 0] ** 2 + s[1, 0] ** 2) / (2 * s[1, 0]))
    return gl.real, -np.angle(s[1, 0])


@pytest.mark.parametrize("kind, props, line", [
    ("MLIN", {"W": "1.1mm"}, lambda c: TL.microstrip(10e9, 1.1e-3, 0.508e-3, 35e-6, 3.66, 0.0037, c)),
    ("SLIN", {"W": "0.25mm"}, lambda c: TL.stripline(10e9, 0.25e-3, 0.508e-3, 35e-6, 3.66, 0.0037, c)),
    ("CPWLIN", {"W": "1mm", "S": "0.2mm", "Backed": "True"},
     lambda c: TL.cpw(10e9, 1e-3, 0.2e-3, 0.508e-3, 35e-6, 3.66, 0.0037, c, True)),
    ("COAX", {}, lambda c: TL.coax(10e9, 0.91e-3, 2.98e-3, 2.1, 0.0002, c))])
def test_circuit_lines(kind, props, line):
    p, d, metal = _through(kind, **props)
    loss, phase = _gamma(p, d)
    metal.props.update(PROPS, Roughness="5um")                              # the other model does not count
    z, g = TL.rough_line(line, 10e9, SIGMA, huray=HURAY)
    rough = _gamma(p, d)
    assert rough[0] == pytest.approx(g.real * 20e-3, rel=1e-3) and rough[0] > 1.05 * loss
    assert rough[1] > phase
    for k in NEW:
        del metal.props[k]
    metal.props["Roughness"] = "0um"                                         # a part of an older project
    assert _gamma(p, d) == (loss, phase)


def test_coupled_and_full_wave_lines_and_junctions():
    from hertzon.solver import xsection as XS
    f, s = 10e9, dict(er=3.66, h=0.508e-3, t=35e-6, tand=0.0, cond=SIGMA, rq=0.0, huray=HURAY)
    c = CK.Component("MSC1", "MCLIN", props=dict(CK.TYPES["MCLIN"].props))
    even, odd = (TL.rough_line(lambda x, m=m: TL.coupled_microstrip(f, 1e-3, 0.3e-3, 0.508e-3, 35e-6, 3.66, 0.0, x)[m],
                               f, SIGMA, huray=HURAY) for m in (0, 1))
    assert np.allclose(SC.element_y(c, f, ({"W": 1e-3, "S": 0.3e-3, "L": 1e-2}, s)), TL.coupled_y(even, odd, 1e-2),
                       rtol=1e-9)
    line = CK.Component("MS1", "MLIN", props=dict(CK.TYPES["MLIN"].props))
    xs = XS.XSec("MS", 1.1e-3, 0.0, 0.508e-3, 35e-6, 3.66, 0.0)
    table = XS.Table(xs, np.array([f]), np.array([1j * 2 * np.pi * f / TL.C0 * 1.7]), np.array([50.0]))
    z, g = TL.rough_line(lambda x: table.at(f, x), f, SIGMA, huray=HURAY)
    assert z > 50 and np.allclose(SC.element_y(line, f, ({"W": 1.1e-3, "L": 1e-2}, s), table), TL.line_y(z, g * 1e-2))
    tee = CK.Component("MT1", "MTEE", props=dict(CK.TYPES["MTEE"].props))      # junctions: the loss only
    k = TL.rough_surface(f, SIGMA, huray=HURAY)[0]
    q = {"W1": 1.1e-3, "W2": 1.1e-3, "W3": 1.1e-3}
    assert np.allclose(SC.element_y(tee, f, (q, s)), SC.element_y(tee, f, (q, dict(s, huray=None, cond=SIGMA / k ** 2))))


@pytest.mark.parametrize("bad, text", [({"NoduleRadius": "0um"}, "nodule radius"), ({"SurfaceRatio": "-1"}, "surface ratio"),
                                       ({"NoduleRadius": ""}, "nodule radius")])
def test_bad_values_stop_the_analysis(bad, text):
    for kind in ("MLIN", "COAX"):
        p, d, metal = _through(kind)
        metal.props.update({**PROPS, **bad})
        with pytest.raises(SC.CircuitError, match=f"{metal.name}: .*{text}"):
            SC.analyze(p, d, np.array([1e9]))


def test_values_can_be_variables():
    p, d, metal = _through()
    metal.props.update(PROPS)
    want = _gamma(p, d)
    d.variables.update(r_n="0.5um", ratio="2.9")
    metal.props.update(NoduleRadius="r_n", SurfaceRatio="ratio")
    assert _gamma(p, d) == pytest.approx(want, rel=1e-12)


def test_solutions_of_circuits_stay_valid():
    from hertzon.model.design import circuit_setup
    from hertzon.solver.keys import model_key
    for kind in ("MLIN", "COAX"):
        p, d, metal = _through(kind)
        st = circuit_setup()
        for c in d.components:
            for k in NEW:
                c.props.pop(k, None)                                       # as saved before the model existed
        k0 = model_key(p, d, st)
        metal.props.update(RoughnessModel="Hammerstad-Jensen", NoduleRadius="1um", SurfaceRatio="1")
        assert model_key(p, d, st) == k0
        metal.props["RoughnessModel"] = "Huray"
        k1 = model_key(p, d, st)
        metal.props["Roughness"] = "3um"
        assert k1 != k0 and model_key(p, d, st) == k1
        metal.props["NoduleRadius"] = "0.6um"
        assert model_key(p, d, st) not in (k0, k1)


def test_the_parts_have_the_defaults_of_the_boundary():
    want = {p.name: p.default for p in schema.BOUNDARIES["Finite Conductivity"] if p.name in (*NEW, "Roughness")}
    for t in CK.ROUGH_TYPES:
        assert {k: CK.TYPES[t].props[k] for k in want} == want


def test_routed_lines_have_the_impedance_of_the_simulation():
    from hertzon.model import routing as RT
    p, d, metal = _through()
    smooth = RT.width_for(50, RT.substrate(p, d)[1], 10e9)
    metal.props.update(PROPS)
    sub = RT.substrate(p, d)[1]
    w = RT.width_for(50, sub, 10e9)
    z, _ = TL.line_z0_gamma("MLIN", 10e9, w * 1e-3, 0.508e-3, 35e-6, 3.66, 0.0037, SIGMA, huray=HURAY)
    assert z == pytest.approx(50, rel=1e-6) and w > smooth
    metal.props["NoduleRadius"] = "0um"
    with pytest.raises(RT.RouteError, match="Sub1: the nodule radius"):
        RT.substrate(p, d)


# ---- between circuit and 3D -------------------------------------------------------------------------------------
def _net():
    from test_circuit_layout import P, _circuit, _line
    p, d = _circuit(P("Port1", 0, 0), _line("MS1", 40, 0, L="10mm"), P("Port2", 80, 0))
    d.components[0].props.update(PROPS, NoduleRadius="0.4um", SurfaceRatio="ratio")
    d.variables["ratio"] = "2.5"
    return p, d


def _metal(layout, p):
    ev = layout.evaluator(p)
    return [schema.huray(b.props, ev) for b in layout.boundaries if b.kind == "Finite Conductivity"]


def _substrate(circuit):
    return next(c for c in circuit.components if c.type == "SUBST").props


def test_huray_goes_to_the_layout_and_back():
    from hertzon.model import board as BD
    from hertzon.model import circuit_from_3d as CF
    from hertzon.model import circuit_layout as CL
    from hertzon.model import circuit_sync as CSY
    p, d = _net()
    for layout in (CL.layout_design(p, d)[0], BD.layout_3d(p, d, BD.Board())[0]):
        assert _metal(layout, p) == [pytest.approx((0.4e-6, 2.5))] * 2
        p.designs.append(layout)
        circuit, notes = CF.circuit_from_design(p, layout)
        sub = _substrate(circuit)
        assert schema.huray(sub, circuit.evaluator(p)) == pytest.approx((0.4e-6, 2.5))
        assert not any("roughness" in n for n in notes)
        if circuit not in p.designs:
            p.designs.append(circuit)
        for b in layout.boundaries:
            if b.kind == "Finite Conductivity":
                b.props["SurfaceRatio"] = "2"
        assert not any("Huray" in n for n in CSY.rebuild(p, circuit))
        assert _substrate(circuit)["SurfaceRatio"] == "2"


def test_update_layout_takes_the_model_of_the_schematic():
    from hertzon.model import circuit_layout as CL
    p, d = _net()
    layout = CL.layout_design(p, d)[0]
    p.designs.append(layout)
    assert not any("Huray" in w for w in CL.update_layout(p, layout)) and all(_metal(layout, p))
    d.components[0].props.update(RoughnessModel="Hammerstad-Jensen", Roughness="1um")      # set in the layout only
    assert any("Huray" in w and "Substrate part" in w for w in CL.update_layout(p, layout))
    assert _metal(layout, p) == [None, None]
    assert not any("Huray" in w for w in CL.update_layout(p, layout))
    d.components[0].props.update(PROPS, NoduleRadius="0um")
    with pytest.raises(CL.LayoutError, match="Sub1: the nodule radius"):
        CL.update_layout(p, layout)


def test_circuit_from_traces_of_different_roughness():
    """One roughness for all lines: that with the highest loss, and a note."""
    from hertzon.model import circuit_from_3d as CF
    from hertzon.model import circuit_layout as CL
    from hertzon.model.design import Assignment
    p, d = _net()
    d.components[0].props.update(RoughnessModel="Hammerstad-Jensen", Roughness="1um")
    layout = CL.layout_design(p, d)[0]
    p.designs.append(layout)
    cu = next(b for b in layout.boundaries if b.name == "Copper_Traces")
    layout.add_object("CreateRectangle", name="Patch", Position="4mm,-0.2mm,Sub1_H", Axis="Z", XSize="1mm", YSize="0.4mm")
    layout.boundaries.append(Assignment("Rough", "Finite Conductivity", {**cu.props, **PROPS}, objects=["Patch"]))
    circuit, notes = CF.circuit_from_design(p, layout)
    assert _substrate(circuit)["RoughnessModel"] == "Huray"
    assert sum("different surface roughness" in n for n in notes) == 1
    layout.boundaries[-1].props["NoduleRadius"] = "0um"
    circuit, notes = CF.circuit_from_design(p, layout)
    assert _substrate(circuit)["Roughness"] == "1um" and any("Rough: its surface roughness is not taken" in n for n in notes)


# ---- windows and assistant ------------------------------------------------------------------------------------
def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _doc(p, d):
    _app()
    from hertzon.gui.doc import Document
    doc = Document(p)
    doc.set_design(d.name)
    return doc


def test_properties_panel_shows_the_values_of_the_model():
    from hertzon.gui.panels import PropertiesPanel
    p, d, sub = _through()
    for k in NEW:
        del sub.props[k]                                                    # an older project
    doc = _doc(p, d)
    panel = PropertiesPanel(doc)

    def rows():
        panel.show_component("Sub1")
        t = panel.tabs.widget(0).table
        return {t.item(r, 0).data(0x0100) for r in range(t.rowCount())} & {"Roughness", *NEW}
    assert rows() == {"RoughnessModel", "Roughness"} and "RoughnessModel" not in sub.props and not doc.dirty
    panel.tabs.widget(0).changed.emit("RoughnessModel", "Huray")
    assert sub.props["RoughnessModel"] == "Huray" and rows() == set(NEW)


def test_part_dialog():
    from hertzon.gui.circuit_editor import ComponentDialog, line_summary
    p, d, sub = _through()
    doc = _doc(p, d)
    smooth = line_summary(doc, d.components[2])
    dlg = ComponentDialog(doc, sub)
    shown = {k for k in ("Roughness", *NEW) if not dlg.fields[k].isHidden()}
    assert shown == {"RoughnessModel", "Roughness"}
    dlg.fields["RoughnessModel"].setCurrentText("Huray")
    assert {k for k in ("Roughness", *NEW) if not dlg.fields[k].isHidden()} == set(NEW)
    dlg.fields["Roughness"].setText("not a number")                          # not used, so not checked
    dlg.fields["NoduleRadius"].setText("1um")
    dlg._ok()
    assert dlg.result() == 1
    sub.props.update(dlg.values()[1], Roughness="0um")
    assert schema.huray(sub.props, d.evaluator(p)) == pytest.approx((1e-6, 2.9))
    assert line_summary(doc, d.components[2]) != smooth
    line = ComponentDialog(doc, d.components[2])
    line._synthesize()
    assert "Z0 = 50.0" in line.info.text() and "E = 90.0" in line.info.text()


def test_calculator_dialog():
    _app()
    from hertzon.gui.line_calculator import LineCalculatorDialog
    dlg = LineCalculatorDialog()
    dlg.set_kind("Stripline")
    smooth = dlg.result.values
    hidden = lambda: {k for k in ("Rq", "NoduleRadius", "SurfaceRatio") if dlg.fields[k].isHidden()}  # noqa: E731
    assert hidden() == {"NoduleRadius", "SurfaceRatio"}
    dlg.fields["Rq"].setText("-")                                            # of the other model
    dlg.fields["RoughnessModel"].setText("Huray")
    assert hidden() == {"Rq"}
    assert dlg.result.values["Z0"] > smooth["Z0"] and dlg.result.values["k_rough"] == pytest.approx(2.361, abs=1e-3)
    dlg.fields["SurfaceRatio"].setText("-1")
    assert "surface ratio" in dlg.warn.text()
    dlg.fields["SurfaceRatio"].setText("2")
    dlg.set_kind("Microstrip")
    assert hidden() == {"NoduleRadius", "SurfaceRatio"}
    dlg.set_kind("Stripline")                                                # its entries are kept
    assert hidden() == {"Rq"} and dlg.fields["SurfaceRatio"].text() == "2"
    dlg.close()


@pytest.mark.parametrize("kind", LC.TYPES)
def test_calculator_dialog_does_not_grow(kind):
    """Model and values share the row of the RMS roughness: the window is already tall for some laptops."""
    app = _app()
    from hertzon.gui.line_calculator import LineCalculatorDialog
    dlg = LineCalculatorDialog()
    dlg.set_kind(kind)
    dlg.show()

    def size():
        for _ in range(5):
            app.processEvents()
        return dlg.minimumSizeHint()
    before = size()
    dlg.fields["RoughnessModel"].setText("Huray")
    after = size()
    rows = {dlg.inputs.getItemPosition(i)[0] for i in range(dlg.inputs.count())}
    y = {dlg.fields[k].geometry().center().y() for k in NEW}
    for k in ("NoduleRadius", "SurfaceRatio"):                               # their values can be read
        e = dlg.fields[k]
        assert e.width() - e.fontMetrics().horizontalAdvance(e.text()) >= 18, k
    width = dlg.width()
    for model in ("Hammerstad-Jensen", "Huray", "Hammerstad-Jensen"):        # nor the window when one compares them
        dlg.fields["RoughnessModel"].setText(model)
        size()
    assert dlg.width() <= width + 4
    dlg.close()
    assert after.height() <= before.height() and after.width() <= max(before.width(), 1100)      # its width
    assert max(y) - min(y) <= 2 and len(rows) == max(rows) + 1


def test_assistant():
    from hertzon.mcp.tools import ToolError
    from hertzon.mcp.tools_more import _part_props, t_line_calc
    smooth = t_line_calc({"kind": "Microstrip", "frequency": 10})
    rough = t_line_calc({"kind": "Microstrip", "frequency": 10, "values": {"RoughnessModel": "Huray", "NoduleRadius": "0.5um"}})
    assert smooth["values"]["RoughnessModel"] == "Hammerstad-Jensen" and "SurfaceRatio" not in smooth["values"]
    assert rough["values"]["SurfaceRatio"] == "2.9" and "Rq" not in rough["values"]
    assert rough["results"]["k_rough"]["value"] == pytest.approx(2.361, abs=1e-3)
    assert rough["results"]["Z0"]["value"] > smooth["results"]["Z0"]["value"]
    for values, text in (({"NoduleRadius": "1um"}, "not used by the RoughnessModel Hammerstad-Jensen"),
                         ({"RoughnessModel": "Huray", "Rq": "1um"}, "Rq is not used"), ({"RoughnessModel": "x"}, "is one of")):
        with pytest.raises(ToolError, match=text):
            t_line_calc({"kind": "Microstrip", "values": values})
    assert _part_props("SUBST", PROPS, {})["RoughnessModel"] == "Huray"
    with pytest.raises(ToolError, match="RoughnessModel is one of"):
        _part_props("SUBST", {"RoughnessModel": "huray"}, {})


# ---- the 3D solver ----------------------------------------------------------------------------------------------
def test_line_against_the_3d_solver(tmp_path):
    """What rough copper on trace and ground adds to a 50 ohm line on 0.1 mm at 10 GHz, after two passes. Slightly
    different meshes give 0.94 to 1.14 times the loss and 1.19 to 1.32 times the phase of the line model, since the
    correction for the free edges of a sheet is fitted to the loss; with more passes both come closer
    (docs/LINE_FORMULAS.md). The waveguide of test_huray_roughness has no free edges and agrees in both."""
    pytest.importorskip("emerge")
    from hertzon.solver import bridge
    length, res = 5e-3, {}
    for name, extra in (("smooth", {}), ("rough", PROPS)):
        p = json.loads((EXAMPLES / "Microstrip.hzn").read_text(encoding="utf-8"))
        d = p["designs"][0]
        d["variables"].update(h="0.1mm", w="0.21mm", Lsub="5mm", Wsub="1.4mm")
        d["settings"]["FilterAirMargin"] = "0.8mm"
        p["materials"] = [{"name": "Lossless", "permittivity": "3.66", "loss_tangent": "0"}]
        next(o for o in d["objects"] if o["name"] == "Substrate")["material"] = "Lossless"
        cu = next(b for b in d["boundaries"] if b["name"] == "Copper_Trace")
        cu["props"].update(extra)
        d["boundaries"] = [cu, {**cu, "name": "Copper_Ground", "objects": ["Ground"]}]
        st = d["setups"][0]
        st["props"].update(MaximumPasses="2", MinimumPasses="2", MaximumDeltaS="1e-6", Frequency="10GHz")
        st["sweeps"] = []
        path = tmp_path / f"{name}.hzn"
        path.write_text(json.dumps(p), encoding="utf-8")
        assert bridge.run(str(path), d["name"], st["name"], str(tmp_path / name)) == 0
        res[name] = np.load(tmp_path / name / "sparams_LastAdaptive.npz")["S"].reshape(2, 2)[1, 0]
    added = np.log(res["smooth"] / res["rough"])                             # Np + j rad

    def s21(huray):
        z, g = TL.rough_line(lambda c: TL.microstrip(10e9, 0.21e-3, 0.1e-3, 35e-6, 3.66, 0.0, c), 10e9, SIGMA, huray=huray)
        y = 50 * TL.line_y(z, g * length)
        return ((np.eye(2) - y) @ np.linalg.inv(np.eye(2) + y))[1, 0]
    line = np.log(s21(None) / s21(HURAY))
    assert 0.85 < added.real / line.real < 1.2
    assert 1.0 < added.imag / line.imag < 1.45
