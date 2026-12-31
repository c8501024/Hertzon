"""Causal Huray surface roughness of the Finite Conductivity boundary (3D FEM)."""
import copy
import json
import math
from pathlib import Path

import numpy as np
import pytest

from hertzon.model import schema
from hertzon.model.design import Project

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
C0, MU0, SIGMA, RADIUS, RATIO = 299792458.0, 4e-7 * math.pi, 5.8e7, 0.5e-6, 2.9
HURAY = {"RoughnessModel": "Huray", "NoduleRadius": "0.5um", "SurfaceRatio": "2.9"}
NEW = ("RoughnessModel", "NoduleRadius", "SurfaceRatio")


def _loss_factor(f, radius=RADIUS, ratio=RATIO, sigma=SIGMA):
    """The real Huray factor."""
    q = 1 / math.sqrt(math.pi * f * MU0 * sigma) / radius
    return 1 + 1.5 * ratio / (1 + q + q * q / 2)


# ---- formula --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("f, loss", [(1e9, 1.31), (10e9, 2.36), (28e9, 3.07), (77e9, 3.74)])
def test_the_causal_factor_has_the_loss_of_the_real_one(f, loss):
    from hertzon.solver.edge_loss import huray_factor
    k = huray_factor(f, SIGMA, RADIUS, RATIO)
    assert (k * (1 + 1j)).real == pytest.approx(_loss_factor(f), rel=1e-6)
    assert (k * (1 + 1j)).real == pytest.approx(loss, abs=0.006)
    assert (k * (1 + 1j)).imag > (k * (1 + 1j)).real                      # more inductance than loss


def test_limits_of_the_factor():
    from hertzon.solver.edge_loss import huray_factor
    assert huray_factor(1e3, SIGMA, RADIUS, RATIO) == pytest.approx(1, abs=0.01)
    assert huray_factor(1e18, SIGMA, RADIUS, RATIO) == pytest.approx(1 + 1.5 * RATIO, abs=0.01)
    assert huray_factor(10e9, SIGMA, RADIUS, 0) == 1
    # only the product of conductivity and permeability counts
    assert huray_factor(10e9, 1e6, RADIUS, RATIO, mur=58) == pytest.approx(huray_factor(10e9, SIGMA, RADIUS, RATIO))


def test_the_factor_is_causal():
    """The reactance follows from the loss (Kramers-Kronig): Hc is analytic in the lower half plane of w (e^{+jwt}),
    so its real part minus the limit is the Hilbert transform of its imaginary part."""
    from hertzon.solver.edge_loss import huray_factor
    f0 = 10e9
    # singular at f = f0: a grid symmetric about it in log f, without the point itself
    u = (np.arange(-40000, 40000) + 0.5) * 5e-4
    f = f0 * np.exp(u)
    im = np.array([huray_factor(x, SIGMA, RADIUS, RATIO).imag for x in f])
    k0 = huray_factor(f0, SIGMA, RADIUS, RATIO)
    real = 1 + 1.5 * RATIO - 2 / np.pi * np.sum(f * im / (f ** 2 - f0 ** 2) * f) * 5e-4
    assert real == pytest.approx(k0.real, rel=0.01)


# ---- boundary -------------------------------------------------------------------------------------------------
class _NoEdges:
    def __bool__(self):
        return False


@pytest.mark.parametrize("thickness", [None, 35e-6, 0.4e-6])
@pytest.mark.parametrize("two_sided", [True, False])
@pytest.mark.parametrize("mur", [1.0, 5.0])
def test_sheet_impedance(monkeypatch, thickness, two_sided, mur):
    """Zs of rough metal is Hc times that of smooth metal, with one or two sides and with any thickness."""
    em = pytest.importorskip("emerge")
    from hertzon.solver import edge_loss as EL
    cls = EL.SheetConductor if two_sided else EL.SheetImpedance
    monkeypatch.setattr(cls, "edge_row", lambda self: _NoEdges())
    metal = em.Material(cond=SIGMA, ur=mur)
    with em.Simulation("huray", save_file=False):
        smooth, rough = (cls(em.FaceSelection([1]), material=metal, thickness=thickness, surface_roughness=0)
                         for _ in range(2))
        assert smooth.huray is None
        rough.huray = (RADIUS, RATIO)
        for f in (1e9, 28e9):
            k0 = 2 * math.pi * f / C0
            assert smooth.get_gamma(k0) / rough.get_gamma(k0) == pytest.approx(
                EL.huray_factor(f, SIGMA, RADIUS, RATIO, mur), rel=1e-9)


def _bcs(monkeypatch, tmp_path, props, face_only=False):
    """The sheets that the bridge makes from the copper of the microstrip example with these properties."""
    pytest.importorskip("emerge")
    from hertzon.solver import bridge, edge_loss as EL
    p = json.loads((EXAMPLES / "Microstrip.hzn").read_text(encoding="utf-8"))
    d = p["designs"][0]
    next(b for b in d["boundaries"] if b["name"] == "Copper_Trace")["props"].update(props)
    path = tmp_path / "line.hzn"
    path.write_text(json.dumps(p), encoding="utf-8")
    found = []
    attach = EL._FreeEdges.attach
    monkeypatch.setattr(EL._FreeEdges, "attach", lambda self, *a: (found.append(self), attach(self, *a))[1])
    monkeypatch.setenv("HERTZON_MESH_ONLY", "1")
    bridge.run(str(path), d["name"], d["setups"][0]["name"], str(tmp_path / "out"))
    return found


def test_the_default_stays_hammerstad_jensen(monkeypatch, tmp_path):
    """A project without the new properties, also with values of the other model left in it."""
    bc, = _bcs(monkeypatch, tmp_path, {"Roughness": "1um", "NoduleRadius": "0.5um", "SurfaceRatio": "2.9"})
    assert bc.huray is None and bc._sr == pytest.approx(1e-6) and bc._sr_model == "Hammerstad-Jensen"


def test_huray_replaces_the_rms_roughness(monkeypatch, tmp_path):
    bc, = _bcs(monkeypatch, tmp_path, {**HURAY, "Roughness": "1um", "TwoSided": "False"})
    assert bc.huray == pytest.approx((RADIUS, RATIO)) and bc._sr == 0 and bc.sides == 2


# ---- solves ---------------------------------------------------------------------------------------------------
def _run(tmp_path, name, p):
    from hertzon.solver import bridge
    d = p["designs"][0]
    path = tmp_path / f"{name}.hzn"
    path.write_text(json.dumps(p), encoding="utf-8")
    out = tmp_path / name
    assert bridge.run(str(path), d["name"], d["setups"][0]["name"], str(out)) == 0
    return np.load(out / "sparams_LastAdaptive.npz")["S"].reshape(2, 2), out


def test_attenuation_of_a_rough_waveguide(tmp_path):
    """WR90 at 10 GHz with walls of Zs: the wave decays with Zs times the known factor of the TE10 mode, whose real part
    is the attenuation and whose imaginary part the added phase. Conductivity 1/100 and nodules 10 times larger than for
    copper: the same Hc, and a loss that stands out from the error of the mesh."""
    pytest.importorskip("emerge")
    from hertzon.solver.edge_loss import huray_factor
    sigma, radius, f, a, b, length = SIGMA / 100, 10 * RADIUS, 10e9, 22.86e-3, 10.16e-3, 50e-3
    res = {}
    for name, extra in (("smooth", {}), ("rough", {**HURAY, "NoduleRadius": "5um"})):
        p = json.loads((EXAMPLES / "WaveguidePost.hzn").read_text(encoding="utf-8"))
        d = p["designs"][0]
        d["objects"] = [o for o in d["objects"] if o["name"] != "Post"]
        d["objects"][0]["history"] = d["objects"][0]["history"][:1]
        d["boundaries"] = [{"name": "Walls", "kind": "Finite Conductivity", "objects": [], "edges": [], "enabled": True,
                            "faces": [{"obj": "Waveguide", "face": i} for i in (0, 1, 4, 5)],      # not the ends in y
                            "props": {"UseMaterial": "False", "Conductivity": str(sigma), **extra}}]
        st = d["setups"][0]
        st["props"].update(MaximumPasses="1", MinimumPasses="1")
        st["sweeps"] = []
        res[name] = _run(tmp_path, name, p)
    k = 2 * math.pi * f / C0
    beta = math.sqrt(k ** 2 - (math.pi / a) ** 2)
    form = (2 * b * math.pi ** 2 + a ** 3 * k ** 2) / (a ** 3 * b * beta * k * MU0 * C0)
    zs = (1 + 1j) * math.sqrt(math.pi * f * MU0 / sigma)
    hc = huray_factor(f, sigma, radius, RATIO)
    assert hc == pytest.approx(huray_factor(f, SIGMA, RADIUS, RATIO))
    for name, z in (("smooth", zs), ("rough", hc * zs)):
        S = res[name][0]
        alpha = -math.log(abs(S[1, 0]) ** 2 / (1 - abs(S[0, 0]) ** 2)) / 2 / length
        assert alpha == pytest.approx((form * z).real, rel=0.03), name
    phase = np.angle(res["smooth"][0][1, 0] / res["rough"][0][1, 0]) / length
    assert phase == pytest.approx((form * (hc - 1) * zs).imag, rel=0.05)


def test_loss_of_a_rough_microstrip_line(tmp_path):
    """The line of test_edge_loss with rough copper at 20 GHz, where the loss is 2.8 times that of smooth copper: also
    with the larger, more inductive impedance the rows at the free edges have the loss of the known current."""
    pytest.importorskip("emerge")
    p = json.loads((EXAMPLES / "Microstrip.hzn").read_text(encoding="utf-8"))
    d = p["designs"][0]
    d["variables"].update(h="0.508mm", w="1.1mm", Lsub="6mm", Wsub="8mm")
    p["materials"] = [{"name": "Lossless", "permittivity": "3.66", "loss_tangent": "0"}]
    next(o for o in d["objects"] if o["name"] == "Substrate")["material"] = "Lossless"
    next(b for b in d["boundaries"] if b["name"] == "Copper_Trace")["props"].update(HURAY)
    st = d["setups"][0]
    st["props"].update(MaximumPasses="2", MinimumPasses="2", MaximumDeltaS="1e-6", Frequency="20GHz")
    st["sweeps"] = []
    _, out = _run(tmp_path, "line", p)
    loss = float(np.real(np.load(out / "losses_LastAdaptive.npz")["Ploss_0"][0, 0]))
    rs = math.sqrt(math.pi * 20e9 * MU0 / SIGMA)
    assert loss == pytest.approx(rs * _loss_factor(20e9) * 721 * 6e-3 / 50, rel=0.15)


# ---- project --------------------------------------------------------------------------------------------------
def _project():
    p = Project.load(EXAMPLES / "Microstrip.hzn")
    d = p.designs[0]
    return p, d, next(b for b in d.boundaries if b.kind == "Finite Conductivity")


def test_solutions_stay_valid():
    """The new properties with the default model, as the dialog writes them, are no change of the model."""
    from hertzon.solver.keys import model_key
    p, d, cu = _project()
    st = d.setups[0]
    for k in NEW:
        cu.props.pop(k, None)                                             # as solved before the model existed
    k0 = model_key(p, d, st)
    cu.props.update({**{k: v for k, v in schema.defaults(schema.BOUNDARIES[cu.kind]).items() if k in NEW}})
    assert cu.props["RoughnessModel"] == "Hammerstad-Jensen" and model_key(p, d, st) == k0
    cu.props["NoduleRadius"] = "1um"                                      # not used by this model
    assert model_key(p, d, st) == k0
    cu.props["RoughnessModel"] = "Huray"
    k1 = model_key(p, d, st)
    cu.props["Roughness"] = "3um"                                         # nor this one by Huray
    assert k1 != k0 and model_key(p, d, st) == k1
    cu.props["SurfaceRatio"] = "2"
    assert model_key(p, d, st) not in (k0, k1)


def test_older_projects_get_the_default_model():
    """A boundary saved before the model existed is Hammerstad-Jensen once loaded: its RMS field stays, and so do its
    solutions. A saved choice is kept."""
    from hertzon.model.design import design_from_dict
    from hertzon.solver.keys import model_key
    saved = json.loads((EXAMPLES / "Microstrip.hzn").read_text(encoding="utf-8"))["designs"][0]
    old = next(b for b in saved["boundaries"] if b["kind"] == "Finite Conductivity")["props"]
    assert "RoughnessModel" not in old
    old["Roughness"] = "1um"
    p, _, _ = _project()

    def load():
        d = design_from_dict(copy.deepcopy(saved))
        return d, next(b for b in d.boundaries if b.kind == "Finite Conductivity").props
    d, props = load()
    assert props["RoughnessModel"] == "Hammerstad-Jensen" and props["Roughness"] == "1um"
    field = next(x for x in schema.BOUNDARIES["Finite Conductivity"] if x.name == "Roughness")
    assert schema.is_visible(field, props)
    key = model_key(p, d, d.setups[0])
    del props["RoughnessModel"]
    assert model_key(p, d, d.setups[0]) == key
    old.update(HURAY)
    assert load()[1]["RoughnessModel"] == "Huray"


def test_fields_follow_the_model():
    props = schema.BOUNDARIES["Finite Conductivity"]

    def shown(values):
        return {p.name for p in props if schema.is_visible(p, values)} & {"Roughness", *NEW}
    assert shown({}) == shown({"RoughnessModel": "Hammerstad-Jensen"}) == {"RoughnessModel", "Roughness"}
    assert shown({"RoughnessModel": "Huray"}) == set(NEW)


def test_assistant_schema_and_help():
    from hertzon.mcp.tools import t_get_schema
    rows = {r["name"]: r for r in t_get_schema({"section": "boundaries", "kind": "Finite Conductivity"})
            ["Finite Conductivity"]}
    assert rows["RoughnessModel"]["choices"] == ["Hammerstad-Jensen", "Huray"]
    assert rows["NoduleRadius"]["used_if"] == "RoughnessModel == Huray" and all(rows[k]["help"] for k in NEW)


@pytest.mark.parametrize("bad, text", [({"NoduleRadius": "0um"}, "nodule radius"), ({"SurfaceRatio": "-1"}, "surface ratio"),
                                       ({"NoduleRadius": ""}, "nodule radius"), ({"SurfaceRatio": " "}, "surface ratio")])
def test_bad_values_are_reported(bad, text):
    from hertzon.model.validate import validate
    p, d, cu = _project()
    cu.props.update({**HURAY, **bad})
    assert any(c.level == "error" and text in c.message for c in validate(p, d))
    cu.props["RoughnessModel"] = "Hammerstad-Jensen"
    assert not any(text in c.message for c in validate(p, d))
    del cu.props["NoduleRadius"], cu.props["SurfaceRatio"]                # an older project: the panel shows the defaults
    cu.props["RoughnessModel"] = "Huray"
    assert schema.huray(cu.props, d.evaluator(p)) == pytest.approx((RADIUS, RATIO))
    cu.props.update(HURAY, NoduleRadius="r_n")                            # a variable
    d.variables["r_n"] = "0.4um"
    assert schema.huray(cu.props, d.evaluator(p)) == pytest.approx((0.4e-6, 2.9))


# ---- conversions know the RMS roughness only: they say so -------------------------------------------------------
def _layout():
    from hertzon.model import circuit_layout as CL
    from test_circuit_layout import P, _circuit, _line
    p, d = _circuit(P("Port1", 0, 0), _line("MS1", 40, 0, L="10mm"), P("Port2", 80, 0))
    d.components[0].props["Roughness"] = "1.8um"
    layout = CL.layout_design(p, d)[0]
    p.designs.append(layout)
    for b in layout.boundaries:
        if b.kind == "Finite Conductivity":
            b.props.update(HURAY)
    return p, layout


def test_create_circuit_warns():
    from hertzon.model import circuit_from_3d as CF
    from hertzon.model import circuit_sync as CSY
    p, layout = _layout()
    circuit, notes = CF.circuit_from_design(p, layout)
    assert next(c for c in circuit.components if c.type == "SUBST").props["Roughness"] == "0um"
    assert sum("Huray" in n for n in notes) == 1
    if circuit not in p.designs:
        p.designs.append(circuit)
    assert any("Huray" in n for n in CSY.rebuild(p, circuit))
    for b in layout.boundaries:
        b.props.pop("RoughnessModel", None)
    assert not any("Huray" in n for n in CF.circuit_from_design(p, layout)[1])


def test_update_layout_warns():
    from hertzon.model import circuit_layout as CL
    p, layout = _layout()
    assert any("Huray" in w for w in CL.update_layout(p, layout))
    assert not any("Huray" in w for w in CL.update_layout(p, layout))      # the copper now has the RMS roughness


@pytest.mark.parametrize("props, rough", [(HURAY, True), ({"Roughness": "1um"}, True), ({"Roughness": "0um"}, False),
                                          ({**HURAY, "SurfaceRatio": "0", "Roughness": "1um"}, False)])
def test_planar_solver_says_that_it_leaves_it_out(props, rough):
    """Validate and the notes of the planar solution, for both models; nothing for smooth metal and for the 3D FEM."""
    pytest.importorskip("hertzon_mom")
    from hertzon.model.validate import validate
    from hertzon.solver import planar as PL
    p = Project.load(EXAMPLES / "PlanarPatchArray_10G.hzn")
    d = next(x for x in p.designs if schema.is_planar(x))
    for b in d.boundaries:
        if b.kind == "Finite Conductivity":
            b.props["Roughness"] = "0um"
    cu = next(b for b in d.boundaries if b.kind == "Finite Conductivity")
    cu.props.update(props)
    said = [(c.level, cu.name in c.message) for c in validate(p, d) if "surface roughness not used" in c.message]
    assert said == [("warning", True)] * rough                            # once
    notes = PL.extract(p, d, d.evaluator(p), 10e9).notes
    assert sum("surface roughness not used" in n for n in notes) == rough
    fem = copy.deepcopy(d)
    fem.settings["SolutionType"] = "Modal"
    assert not any("surface roughness" in c.message for c in validate(p, fem))
