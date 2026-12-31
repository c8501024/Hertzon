"""Import of an ODB++ job: copper with nets, pads, holes, outline and stackup.

The two jobs in tests/data/odbpp are the board of test_kicad_import.py, exported by KiCad 9 (mm) and KiCad 10 (inch,
with the stackup): they must give what the KiCad board itself gives. What KiCad does not write (user symbols, negative
features and layers, contours in contours, slots drawn as lines, panels, packed files) is in a job written by hand."""
import base64
import io
import math
import os
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))

import shapely  # noqa: E402
from test_pcb_import import _area, _build  # noqa: E402

from hertzon.model.design import Project  # noqa: E402
from hertzon.pcbimport import board as B  # noqa: E402
from hertzon.pcbimport import kicad as K  # noqa: E402
from hertzon.pcbimport import odbpp as O  # noqa: E402

MM2 = 1e-6
DATA = Path(__file__).parent / "data" / "odbpp"
JOBS = ["rf_kicad9_mm.zip", "rf_kicad10_inch.tgz"]

# written by compress(1) from _z_text()
Z = (
    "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")


def _z_text() -> str:
    return "".join(f"OS {k * 0.013:.3f} {k * k * 0.0007:.4f}\n" for k in range(200))


def _plan(path, segments=360, arcs=False):
    files, job, jn = B.load([path], segments=segments, arcs=arcs)
    assert not [x.error for x in files if x.error]
    return B.plan(files, job, jn, segments=segments, arcs=arcs)


def _texts(pl) -> list[str]:
    return [m.text for f in pl.files for x in (f.image, f.drill) if x for m in x.messages]


# ---- jobs written by KiCad -----------------------------------------------------------------------
@pytest.mark.parametrize("job", JOBS)
def test_kicad_export_is_the_kicad_board(tmp_path, job):
    pytest.importorskip("kicad_prism_geometry")
    from test_kicad_import import _file
    want, got = _plan(_file(tmp_path)), _plan(DATA / job)
    assert sorted(got.copper_files()) == [1, 2, 3, 4]
    for k, f in want.copper_files().items():
        g = got.copper_files()[k]
        assert set(g.nets) == set(f.nets)
        for net in f.nets:
            assert shapely.symmetric_difference(g.nets[net], f.nets[net]).buffer(-1e-6).is_empty, (k, net)
            assert g.nets[net].area == pytest.approx(f.nets[net].area, rel=1e-3)
    a, b = got.board_shape(), want.board_shape()
    assert len(a) == len(b) == 1 and len(a[0].interiors) == 1
    assert a[0].area == pytest.approx(b[0].area, rel=1e-4)

    def holes(pl):
        return sorted((h.plated, d.drill.span, round(h.d * 1e3, 3), h.slot, h.net, round((h.x + (h.x1 if h.slot else h.x)) * 5e2, 3),
                       round((h.y + (h.y1 if h.slot else h.y)) * 5e2, 3)) for d in pl.drills() for h in d.drill.holes)
    assert holes(got) == holes(want) and len(holes(got)) == 4

    def pads(pl):
        return [(p.id, p.net, p.layer, p.drilled, len(p.tracks), round(p.angle) % 180, *(round(v * 1e3, 3) for v in p.centre),
                 {k: round(p.on(k).shape.area * 1e6, 2) for k in p.layers}) for p in pl.pads()]
    assert pads(got) == pads(want) and [p[0] for p in pads(got)] == ["U1.1", "U1.2", "U1.3"]
    assert [p.layers for p in got.pads() if p.drilled] == [[1, 4, 2, 3]]                 # the outer ones first


def test_stackup_of_the_job(tmp_path):
    st = _plan(DATA / JOBS[1]).stackup
    assert st.source == "ODB++ job rf_kicad10_inch.tgz"
    assert [(L.name, L.kind, L.thickness) for L in st.layers] == [
        ("F.CU", "Copper", "35um"), ("F.CU/IN1.CU", "Dielectric", "0.2mm"), ("IN1.CU", "Copper", "17.5um"),
        ("IN1.CU/IN2.CU", "Dielectric", "1mm"), ("IN2.CU", "Copper", "17.5um"),
        ("IN2.CU/B.CU", "Dielectric", "0.2mm"), ("B.CU", "Copper", "35um")]
    d1, d2 = st.layers[1], st.layers[3]
    assert (d1.permittivity, d1.loss_tangent, d1.subtype) == ("3.52", "0.004", "Prepreg")
    assert (d2.permittivity, d2.loss_tangent, d2.subtype) == ("4.4", "0.02", "Core")
    none = _plan(DATA / JOBS[0])                     # KiCad 9 writes no thicknesses
    assert len(none.stackup.copper()) == 4 and any("has no stackup" in n and "assumed" in n for n in none.notes)


def test_model_and_ports_of_the_job():
    pl = _plan(DATA / JOBS[1], segments=48, arcs=True)
    pl.nets = ["GND", "/RF/*"]
    pl.ports = ["U1.1"]
    p = Project()
    d = p.designs[0]
    d.units = "mm"
    rep = B.build(p, d, pl)
    built = _build(d, p)
    names = [o.name for o in d.objects]
    assert "F_CU_RF_IN_1" in names and not any("VCC" in n for n in names)
    assert rep.made["vias"] == 3 and rep.made["holes"] == 1 and rep.made["arcs"] > 0
    zone = next(n for n in names if n.startswith("B_CU_GND") and _area(built[n]) > 50 * MM2)
    assert _area(built[zone]) / MM2 == pytest.approx(100 - 4, rel=1e-6)
    # the GND zone is on the other side of the board: the report says why there is no port
    assert [q["pad"] for q in rep.ports_not_made] == ["U1.1"]


# ---- a job written by hand -------------------------------------------------------------------------
def _layer(row, name, kind, **more):
    fields = {"ROW": row, "CONTEXT": "BOARD", "TYPE": kind, "NAME": name, "POLARITY": "POSITIVE", **more}
    return "LAYER {\n" + "".join(f"    {k}={v}\n" for k, v in fields.items()) + "}\n"


TOP = """UNITS=INCH
F 9
$0 r10
$1 flag
$2 rect100x50xr10x13
$3 s20
$4 r500 M
$5 mystery
@0 .smd
S P 0;;ID=1
OB 0.0 0.0 I
OS 0.0 1.0
OS 1.0 1.0
OS 1.0 0.0
OS 0.0 0.0
OE
OB 0.2 0.2 H
OS 0.8 0.2
OS 0.8 0.8
OS 0.2 0.8
OS 0.2 0.2
OE
OB 0.4 0.4 I
OS 0.4 0.6
OS 0.6 0.6
OS 0.6 0.4
OS 0.4 0.4
OE
SE
L 0.0 0.1 1.0 0.1 0 N 0
L 1.5 0.0 2.0 0.0 0 P 0;0;ID=7
A 2.0 0.0 2.1 0.1 2.0 0.1 0 P 0 N
P 3.0 0.5 1 P 0 1
P 3.5 0.5 1 P 0 9 90
P 4.0 0.5 2 P 0 0
L 1.5 0.5 2.0 0.5 3 P 0
P 1.75 0.8 4 P 0 0
"""
FLAG = "UNITS=INCH\nS P 0\nOB 0 0 I\nOS 0.2 0\nOS 0.2 0.05\nOS 0 0.05\nOS 0 0\nOE\nSE\n"
PROFILE = "UNITS=INCH\nS P 0\nOB -1 -1 I\nOS 5 -1\nOS 5 2\nOS -1 2\nOS -1 -1\nOE\nSE\n"
EDA = """HDR test
LYR top gnd drill
NET $NONE$
NET RF ;0=1
SNT TOP T 0 1
FID C 0 5
SNT TRC
FID C 0 2
FID C 0 3
NET GND
SNT VIA
FID H 2 0
FID C 0 8
PKG RES 0.1 0 0 0 0
FGR S
FID C 0 0
"""
PARTS = """UNITS=INCH
CMP 0 3.5 0.5 0.0 N R1 0402 ;0=1
PRP Value '50'
TOP 0 3.0 0.5 0.0 N 1 0 1
TOP 1 3.5 0.5 0.0 N 1 0 2
"""
DRILL = """UNITS=INCH
$0 r12
$1 r40
@0 .drill
P 1.75 0.8 0 P 0 0;0=2
P 1.75 0.8 0 P 0 0;0=2
L 4.0 1.0 4.2 1.0 1 P 0;0=1
"""


def _files() -> dict[str, str]:
    m = ("STEP {\n COL=1\n NAME=PANEL\n}\nSTEP {\n COL=2\n NAME=BOARD\n}\n" + _layer(1, "COMP_+_TOP", "COMPONENT")
         + _layer(2, "TOP", "SIGNAL") + _layer(4, "BOT", "SIGNAL") + _layer(3, "GND", "POWER_GROUND", POLARITY="NEGATIVE")
         + _layer(5, "DRILL", "DRILL", START_NAME="GND", END_NAME="TOP") + _layer(6, "NOTES", "DOCUMENT", CONTEXT="MISC"))
    s = "steps/board/"
    return {"matrix/matrix": m, "misc/info": "UNITS=INCH\n", "symbols/flag/features": FLAG,
            "steps/panel/stephdr": "X_DATUM=0\nSTEP-REPEAT {\n NAME=BOARD\n NX=2\n}\n", "steps/panel/layers/top/features": "",
            s + "stephdr": "UNITS=INCH\n", s + "profile": PROFILE, s + "layers/top/features": TOP,
            s + "layers/bot/features": "UNITS=INCH\n", s + "layers/drill/features": DRILL, s + "eda/data": EDA,
            s + "layers/comp_+_top/components": PARTS,
            s + "layers/gnd/features": "UNITS=INCH\n$0 r100\nP 1.75 0.8 0 P 0 0\n"}


def _tgz(tmp_path, files, name="job.tgz", root="my_job/") -> Path:
    f = tmp_path / name
    with tarfile.open(f, "w:gz") as t:
        for n, text in files.items():
            data = text if isinstance(text, bytes) else text.encode()
            i = tarfile.TarInfo(root + n)
            i.size = len(data)
            t.addfile(i, io.BytesIO(data))
    return f


IN2 = 25.4e-3 ** 2


def test_features_nets_and_pads(tmp_path):
    pl = _plan(_tgz(tmp_path, _files()))
    top = pl.copper_files()[1]
    free, rf, gnd = (top.nets[n] for n in (K.NO_NET, "RF", "GND"))
    # frame with an island in its opening, cut by the negative line drawn after it
    frame = next(p for p in B.G.polygons_of(free) if p.bounds[0] == 0 and p.bounds[1] == 0)
    assert frame.area / IN2 == pytest.approx(1 * 0.095, rel=1e-6)
    all_there = shapely.intersection(free, shapely.box(0, 0, 25.4e-3, 25.4e-3)).area / IN2
    assert all_there == pytest.approx(1 - 0.6 ** 2 + 0.2 ** 2 - 1 * 0.01, rel=1e-6)
    # line and arc (N: counter-clockwise, a quarter circle to the upper right) are one net
    track = 0.5 * 0.01 + math.pi / 2 * 0.1 * 0.01 + math.pi * 0.005 ** 2
    line = shapely.intersection(rf, shapely.box(0, -1, 2.2 * 25.4e-3, 0.2 * 25.4e-3))
    assert line.area / IN2 == pytest.approx(track, rel=1e-3)
    assert line.bounds[2] / 25.4e-3 == pytest.approx(2.105, abs=1e-5)
    # the symbol of the job lies right of and above its origin: a quarter turn clockwise puts it right of and below it
    flag = shapely.intersection(free, shapely.box(2.9 * 25.4e-3, 0, 3.2 * 25.4e-3, 1))
    assert [v / 25.4e-3 for v in flag.bounds] == pytest.approx([3.0, 0.3, 3.05, 0.5])
    # turned, then mirrored: left of and below it
    pad = pl.pads()
    assert [(p.id, p.net, p.layer, p.drilled) for p in pad] == [("R1.2", "RF", 1, False)]
    assert [v / 25.4e-3 for v in pad[0].shape.bounds] == pytest.approx([3.45, 0.3, 3.5, 0.5])
    # rounded at the corners 1 (upper right) and 3 (lower left)
    rect = next(p for p in B.G.polygons_of(free) if p.bounds[0] > 3.9 * 25.4e-3)
    assert rect.area / IN2 == pytest.approx(0.1 * 0.05 - 2 * (1 - math.pi / 4) * 0.01 ** 2, rel=1e-5)
    assert rect.contains(shapely.Point(3.951 * 25.4e-3, 0.524 * 25.4e-3))
    assert not rect.contains(shapely.Point(4.049 * 25.4e-3, 0.524 * 25.4e-3))
    # a square symbol draws a line with square ends; "M" gives a symbol in micrometres
    bar = next(p for p in B.G.polygons_of(free) if p.covers(shapely.Point(1.75 * 25.4e-3, 0.5 * 25.4e-3)))
    assert bar.area / IN2 == pytest.approx(0.52 * 0.02, rel=1e-6)
    assert gnd.area / MM2 == pytest.approx(math.pi * 0.25 ** 2, rel=1e-3)


def test_negative_layer_drill_span_and_slot(tmp_path):
    pl = _plan(_tgz(tmp_path, _files()))
    assert [f.name for f in pl.copper_files().values()] == ["job.tgz: TOP", "job.tgz: GND", "job.tgz: BOT"]
    plane = pl.copper_files()[2]
    assert plane.image.geometry.area / IN2 == pytest.approx(6 * 3 - math.pi * 0.05 ** 2, rel=1e-5)
    assert any("Negative layer" in t for t in _texts(pl))
    (d,) = pl.drills()
    assert d.drill.span == (1, 2)
    via, slot = sorted(d.drill.holes, key=lambda h: h.slot)      # the same via twice is one
    assert via.plated and via.net == "GND" and via.d == pytest.approx(12 * 25.4e-6)
    assert slot.slot and not slot.plated and not slot.net and slot.x1 - slot.x == pytest.approx(0.2 * 25.4e-3)


STACKUP = """<?xml version="1.0" encoding="UTF-8"?>
<StackupFile Version="8.1" xmlns="http://www.odbplusplus.com/schema"><EdaData CompanyName="X"><Specs><Spec SpecName="S">
<Material MaterialName="CU"><Conductor ConductorType="COPPER" CopperWeight_oz_ft2="0.5"/>
 <Default_Thickness Thickness="0.7"/></Material>
<Material MaterialName="PP"><Dielectric DielectricType="PREPREG"><Properties PropertyName="P">
 <Property FrequencyVal="1" DielectricConstant_Dk="4.0" LossTangent_Df="0.01"/>
 <Property FrequencyVal="10" DielectricConstant_Dk="3.7" LossTangent_Df="0.012"/></Properties></Dielectric>
 <Default_Thickness Thickness="0.1" Units="MM"/></Material>
<Material MaterialName="CORE"><Dielectric DielectricType="CORE"/><Default_Thickness Thickness="40"/></Material>
</Spec></Specs><Stackup StackupName="B" StackupThickness="1">
<Group GroupName="G">
<Layer LayerName="top" LayerType="SIGNAL"><SpecRef MaterialSpecName="S"><Material MaterialName="CU"/></SpecRef></Layer>
<Layer LayerName="d1" LayerType="DIELECTRIC">
 <SpecRef MaterialSpecName="S"><Material MaterialName="PP" FrequencyVal="8"/></SpecRef>
 <SpecRef MaterialSpecName="S"><Material MaterialName="PP" FrequencyVal="8"/></SpecRef></Layer>
<Layer LayerName="gnd" LayerType="POWER_GROUND"/>
<Layer LayerName="d2" LayerType="DIELECTRIC"><SpecRef MaterialSpecName="S"><Material MaterialName="CORE"/></SpecRef></Layer>
<Layer LayerName="bot" LayerType="SIGNAL"><SpecRef MaterialSpecName="S"><Material MaterialName="CU"/></SpecRef></Layer>
</Group></Stackup></EdaData></StackupFile>
"""


def test_stackup_xml_and_copper_weight(tmp_path):
    files = _files() | {"matrix/stackup.xml": STACKUP, "steps/board/layers/bot/attrlist": "UNITS=MM\n.copper_weight=12\n"}
    st = _plan(_tgz(tmp_path, files)).stackup
    top, d1, _, d2, bot = st.layers
    # in mil unless it says otherwise; two sheets of prepreg; the values at the frequency nearest to 8 GHz
    assert (top.thickness, d1.thickness, d2.thickness) == ("17.78um", "0.2mm", "1.016mm")
    assert (d1.permittivity, d1.loss_tangent, d1.subtype, d2.subtype) == ("3.7", "0.012", "Prepreg", "Core")
    assert bot.thickness == "12um"                   # the attributes of the layer go first; metric weights are µm
    inch, mm = O.UNIT["INCH"], O.UNIT["MM"]
    assert [O._copper_thickness({".copper_weight": w}, u) for w, u in ((1, inch), (35, inch), (35, mm), (0.5, mm))] == (
        pytest.approx([34.8e-6, 35e-6, 35e-6, 17.4e-6]))
    files["matrix/stackup.xml"] = "<StackupFile>"
    assert any("stackup.xml of the job is not read" in t for t in _texts(_plan(_tgz(tmp_path, files))))


def test_resized_pad(tmp_path):
    files = _files()
    files["steps/board/layers/bot/features"] = "UNITS=INCH\n$0 r100\nP 0 0 -1 0 20 P 0 0\n"      # 20 mil larger
    g = _plan(_tgz(tmp_path, files)).copper_files()[3].image.geometry
    assert g.bounds[2] - g.bounds[0] == pytest.approx(120 * 25.4e-6, rel=1e-4)


def test_what_is_not_read_is_reported(tmp_path):
    files = _files()
    files["steps/board/layers/top/features"] += "P 1 1 5 P 0 0\nT 0 0 standard P 0 0.1 0.1 1 'HI' 1\n"
    files["steps/board/layers/drill/features"] += "$2 r0.01\n$3 rect20x20\nP 0 0 2 P 0 0;0=0\nP 0.5 0 3 P 0 0;0=0\n"
    text = " ".join(_texts(_plan(_tgz(tmp_path, files))))
    assert "1 feature with the unknown symbol mystery" in text and "text of an ODB++ font" in text
    assert "1 hole with a drill smaller than 1 µm" in text and "not round or oval" in text
    del files["steps/board/eda/data"]
    pl = _plan(_tgz(tmp_path, files))
    assert not pl.net_names() and not pl.pads() and any("no eda/data" in t for t in _texts(pl))


def test_archives_folders_and_packed_files(tmp_path, monkeypatch):
    assert O.uncompress(base64.b64decode(Z)).decode() == _z_text()
    with pytest.raises(O.OdbError):
        O.uncompress(b"no")
    want = _plan(_tgz(tmp_path, _files())).copper_files()[1].image.geometry.area
    # unpacked, beside other files, names in capitals
    for n, text in _files().items():
        f = tmp_path / "all" / "job" / (n.upper() if n.startswith("steps") else n)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    assert _plan(tmp_path / "all").copper_files()[1].image.geometry.area == pytest.approx(want)
    # a folder that holds the archive and the plotted files of the same board
    d = tmp_path / "out"
    d.mkdir()
    _tgz(d, _files())
    (d / "board-F_Cu.gbr").write_text("%FSLAX46Y46*%\n%MOMM*%\nM02*\n", encoding="utf-8")
    pl = _plan(d)
    assert pl.copper_files()[1].image.geometry.area == pytest.approx(want)
    assert next(f for f in pl.files if f.name == "board-F_Cu.gbr").how == "in the ODB++ job"
    # a zip without a job stays a zip of Gerber files, two boards and other archives are refused
    with zipfile.ZipFile(tmp_path / "g.zip", "w") as z:
        z.writestr("board-F_Cu.gbr", "%FSLAX46Y46*%\n%MOMM*%\nM02*\n")
    assert B.load([tmp_path / "g.zip"])[0][0].kind == B.COPPER
    files, _, _ = B.load([tmp_path / "job.tgz", d / "job.tgz"])
    assert any("only one board" in f.error for f in files)
    other = _tgz(tmp_path, {"readme.txt": "hello"}, "other.tgz")
    assert "no ODB++ job" in B.load([other])[0][0].error
    (tmp_path / "bad.tgz").write_bytes(b"nothing")
    assert "cannot be opened" in B.load([tmp_path / "bad.tgz"])[0][0].error


@pytest.mark.parametrize("name, area", [
    ("r100", math.pi * 50 ** 2), ("s100", 100 ** 2), ("rect100x60xc10", 6000 - 4 * 50), ("rect100x60xc10x2", 6000 - 50),
    ("oval100x60", 40 * 60 + math.pi * 30 ** 2), ("di100x60", 3000), ("oct100x60x10", 6000 - 4 * 50),
    ("donut_r100x60", math.pi * (50 ** 2 - 30 ** 2)), ("donut_s100x60", 6400), ("donut_sr100x60", 1e4 - math.pi * 900),
    ("donut_rc100x60x10", 6000 - 80 * 40), ("donut_o100x60x10", 40 * 20 + math.pi * (900 - 400)), ("hex_l100x60x20", 60 * 80),
    ("hex_s60x100x20", 60 * 80), ("tri100x60", 3000), ("el100x60", math.pi * 50 * 30), ("bfr100", math.pi * 1250),
    ("bfs100", 5000), ("s_tho100x80x0x4x10", 3600 - 4 * 100), ("rc_tho100x60x0x2x10x5", 6000 - 90 * 50 - 2 * 50), ("null5", 0),
    ("s_ths100x80x45x4x1xr20", 3600 - (4 - math.pi) * (20 ** 2 - 10 ** 2) - 4 * 10),
    ("o_ths100x60x90x2x10x5", 40 * 10 + math.pi * (900 - 625) - 2 * 50)])
def test_standard_symbols(name, area):
    assert O.standard_symbol(name, 720).area == pytest.approx(area, rel=1e-4, abs=1e-9)


def test_dialog_and_mcp(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from test_mcp_more import call

    from hertzon.gui.pcb_import_dialog import PcbImportDialog
    from hertzon.mcp import tools
    from hertzon.mcp.protocol import Server
    app = QApplication.instance() or QApplication([])  # noqa: F841

    class Doc:
        project = Project()
        design = project.designs[0]
    job = str(DATA / JOBS[1])
    dlg = PcbImportDialog(None, Doc, [job])
    assert dlg.job_label.text().startswith("ODB++ job: rf_kicad10_inch.tgz") and dlg.nets.isEnabled()
    assert dlg.pads.rowCount() == 3 and dlg.reference.currentText() == "GND" and dlg.ok.isEnabled()
    dlg.close()
    monkeypatch.setenv("HERTZON_HOME", str(tmp_path / "home"))      # no live Hertzon window
    monkeypatch.setenv("HERTZON_MCP_MODE", "file")
    tools.S.default_path = None
    tools.S.designs.clear()
    srv = Server("hertzon", "test", tools.INSTRUCTIONS, tools.TOOLS)
    call(srv, "create_project", path=str(tmp_path / "b.hzn"))
    r = call(srv, "import_pcb", files=[job], nets=["GND"])
    assert "geometry_errors" not in r and r["stackup"]["source"] == "ODB++ job rf_kicad10_inch.tgz"
