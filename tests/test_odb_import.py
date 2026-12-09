"""ODB++ import (Discussion #640): an ODB++ job becomes the same copper, drill and outline files as a Gerber set."""
from __future__ import annotations

import io
import math
import tarfile
import zipfile

import pytest

from hertzon.pcbimport import board as B
from hertzon.pcbimport import odb

# ------------------------------------------------------------------------------------------------
# a small job: 20 x 10 mm, two copper layers, a plane, a via and a non-plated hole
# ------------------------------------------------------------------------------------------------
MATRIX = """STEP {
   COL=1
   NAME=PCB
}
LAYER {
   ROW=1
   CONTEXT=BOARD
   TYPE=SOLDER_MASK
   NAME=SMT
   POLARITY=POSITIVE
}
LAYER {
   ROW=2
   CONTEXT=BOARD
   TYPE=SIGNAL
   NAME=TOP
   POLARITY=POSITIVE
}
LAYER {
   ROW=3
   CONTEXT=BOARD
   TYPE=DIELECTRIC
   NAME=CORE
   POLARITY=POSITIVE
}
LAYER {
   ROW=4
   CONTEXT=BOARD
   TYPE=POWER_GROUND
   NAME=GND
   POLARITY=NEGATIVE
}
LAYER {
   ROW=5
   CONTEXT=BOARD
   TYPE=DRILL
   NAME=DRILL
   POLARITY=POSITIVE
   START_NAME=TOP
   END_NAME=GND
}
LAYER {
   ROW=6
   CONTEXT=BOARD
   TYPE=DRILL
   NAME=NPTH
   POLARITY=POSITIVE
   START_NAME=TOP
   END_NAME=GND
}
LAYER {
   ROW=7
   CONTEXT=MISC
   TYPE=DOCUMENT
   NAME=NOTES
}
"""

PROFILE = """UNITS=MM
#
S P 0
OB 0 0 I
OS 20 0
OS 20 10
OS 0 10
OS 0 0
OE
OB 16 4 H
OS 18 4
OS 18 6
OS 16 6
OS 16 4
OE
SE
"""

# a 0.5 mm line from (2, 5) to (12, 5), a 1 x 2 mm pad at (14, 5), a pad turned by 90 degrees, a negative
# round pad that clears a hole in the line, a surface with a hole, a user symbol and an arc
TOP = """UNITS=MM
$0 r500
$1 rect1000x2000
$2 r300
$3 mypad
$4 oval1000x500
@0 .smd
@1 .net_name
&0 RF_IN
#
L 2 5 12 5 0 P 0;1=0
P 14 5 1 P 0 0;0
P 4 8 4 P 0 1
P 6 5 2 N 0 0
S P 0
OB 1 1 I
OS 5 1
OS 5 3
OS 1 3
OS 1 1
OE
OB 2 1.5 H
OS 3 1.5
OS 3 2.5
OS 2 2.5
OS 2 1.5
OE
SE
P 8 8 3 P 0 8 45
A 10 2 12 2 11 2 0 P 0 Y
T 1 1 standard P 0 0 1 1 2 N 'text'
"""

MYPAD = """UNITS=MM
$0 r100
S P 0
OB -0.5 -0.5 I
OS 0.5 -0.5
OS 0.5 0.5
OS -0.5 0.5
OS -0.5 -0.5
OE
SE
"""

GND = """UNITS=MM
$0 r1000
P 14 5 0 P 0 0
"""

DRILL = """UNITS=MM
$0 r300
@0 .drill
P 14 5 0 P 0 0;0=2
"""

NPTH = """UNITS=MM
$0 r3000
P 4 2 0 P 0 0
"""

TOOLS = """UNITS=MM
TOOLS {
   NUM=1
   TYPE=NON_PLATED
   DRILL_SIZE=3
}
"""

CORE_ATTR = """UNITS=MM
.layer_dielectric=CORE
.thickness=0.508
.dielectric_constant=3.66
.loss_tangent=0.0037
"""

TOP_ATTR = """.copper_weight=1
"""


def _compress(data: bytes, maxbits: int = 16) -> bytes:
    """Unix 'compress' (LZW, block mode, no CLEAR), written as compress(1) writes it."""
    out = bytearray(b"\x1f\x9d" + bytes([0x80 | maxbits]))
    acc = nacc = 0
    group: list[int] = []
    bits = 9
    table = {bytes([i]): i for i in range(256)}
    free = 257

    def flush_group(pad: bool):
        nonlocal acc, nacc, group
        for c in group:
            acc |= c << nacc
            nacc += bits
        if pad and group:
            nacc += (8 - len(group) % 8) % 8 * bits
        while nacc >= 8:
            out.append(acc & 0xFF)
            acc >>= 8
            nacc -= 8
        group = []

    def put(code: int):
        nonlocal bits
        group.append(code)
        if len(group) == 8:
            flush_group(False)
        if free > (1 << bits) - 1 and bits < maxbits:
            flush_group(True)
            bits += 1

    w = b""
    for b in data:
        c = bytes([b])
        if w + c in table:
            w += c
            continue
        put(table[w])
        if free < (1 << maxbits):
            table[w + c] = free
            free += 1
        w = c
    if w:
        put(table[w])
    flush_group(False)
    if nacc:
        out.append(acc & 0xFF)
    return bytes(out)


def _job(compressed: bool = False) -> dict[str, bytes]:
    f = {
        "brd/matrix/matrix": MATRIX,
        "brd/misc/info": "UNITS=MM\nJOB_NAME=brd\n",
        "brd/misc/attrlist": "UNITS=MM\n.board_thickness=0.6\n",
        "brd/steps/pcb/stephdr": "UNITS=MM\nX_DATUM=0\nY_DATUM=0\n",
        "brd/steps/pcb/profile": PROFILE,
        "brd/steps/pcb/layers/top/features": TOP,
        "brd/steps/pcb/layers/top/attrlist": TOP_ATTR,
        "brd/steps/pcb/layers/core/attrlist": CORE_ATTR,
        "brd/steps/pcb/layers/gnd/features": GND,
        "brd/steps/pcb/layers/drill/features": DRILL,
        "brd/steps/pcb/layers/npth/features": NPTH,
        "brd/steps/pcb/layers/npth/tools": TOOLS,
        "brd/steps/pcb/layers/smt/features": "UNITS=MM\n",
        "brd/symbols/mypad/features": MYPAD,
    }
    data = {k: v.encode() for k, v in f.items()}
    if compressed:
        data["brd/steps/pcb/layers/top/features.z"] = _compress(data.pop("brd/steps/pcb/layers/top/features"))
    return data


def _tgz(tmp_path, data: dict[str, bytes], name="brd.tgz"):
    p = tmp_path / name
    with tarfile.open(p, "w:gz") as t:
        for k, v in data.items():
            ti = tarfile.TarInfo(k)
            ti.size = len(v)
            t.addfile(ti, io.BytesIO(v))
    return p


def _by_label(files):
    return {f.name.split("/", 1)[-1]: f for f in files}


# ------------------------------------------------------------------------------------------------
def test_uncompress_round_trip():
    text = (TOP * 40).encode()
    assert odb.uncompress(_compress(text)) == text
    big = bytes((i * 7 + i // 13) % 251 for i in range(200_000))      # grows to 16-bit codes
    assert odb.uncompress(_compress(big)) == big


def test_is_odb(tmp_path):
    p = _tgz(tmp_path, _job())
    assert odb.is_odb(p)
    z = tmp_path / "brd.zip"
    with zipfile.ZipFile(z, "w") as zz:
        for k, v in _job().items():
            zz.writestr(k, v)
    assert odb.is_odb(z)
    d = tmp_path / "folder"
    for k, v in _job().items():
        q = d / k
        q.parent.mkdir(parents=True, exist_ok=True)
        q.write_bytes(v)
    assert odb.is_odb(d / "brd") and odb.is_odb(d)
    g = tmp_path / "gerbers.zip"
    with zipfile.ZipFile(g, "w") as zz:
        zz.writestr("board-F_Cu.gbr", "%FSLAX46Y46*%\n%MOMM*%\nM02*\n")
    assert not odb.is_odb(g)


@pytest.mark.parametrize("compressed", [False, True])
def test_layers_and_copper(tmp_path, compressed):
    files, _, name = B.load([_tgz(tmp_path, _job(compressed))])
    f = _by_label(files)
    assert name == "brd (ODB++)"
    assert f["TOP"].kind == B.COPPER and f["TOP"].layer == 1
    assert f["GND"].kind == B.COPPER and f["GND"].layer == 2
    assert f["SMT"].kind == B.MASK and "NOTES" not in f            # MISC context: not part of the board
    assert f["profile"].kind == B.PROFILE
    top = f["TOP"].image.geometry
    mm2 = 1e-6
    # line 10 x 0.5 mm with round ends (+ disc), minus the 0.3 mm negative pad
    line = 10 * 0.5 + math.pi * 0.25 ** 2 - math.pi * 0.15 ** 2
    pad = 1 * 2
    surface = 4 * 2 - 1
    turned = 0.5 * 0.5 + math.pi * 0.25 ** 2                          # oval 1 x 0.5 mm
    user = 1.0                                                        # 1 x 1 mm user symbol, turned 45 deg
    arc = math.pi * 1 * 0.5 + math.pi * 0.25 ** 2                     # half circle r 1 mm, 0.5 mm wide
    want = line + pad + surface + turned + user + arc
    assert top.area / mm2 == pytest.approx(want, rel=0.01)
    # the negative pad cleared the line at (6, 5)
    from shapely.geometry import Point
    assert not top.contains(Point(6e-3, 5e-3)) and top.contains(Point(5e-3, 5e-3))
    # the hole of the surface
    assert not top.contains(Point(2.5e-3, 2e-3)) and top.contains(Point(1.5e-3, 2e-3))
    # the oval at (4, 8) turned by 90 degrees (orient 1): 0.5 wide in x, 1 high in y
    x0, y0, x1, y1 = top.intersection(Point(4e-3, 8e-3).buffer(1.2e-3)).bounds
    assert (x1 - x0) * 1e3 == pytest.approx(0.5, abs=0.02) and (y1 - y0) * 1e3 == pytest.approx(1.0, abs=0.02)
    # the user symbol turned by 45 degrees: a diamond of diagonal sqrt(2) mm
    x0, y0, x1, y1 = top.intersection(Point(8e-3, 8e-3).buffer(1.2e-3)).bounds
    assert (x1 - x0) * 1e3 == pytest.approx(math.sqrt(2), abs=0.02)
    assert any("text" in m.text for m in f["TOP"].image.messages)


def test_negative_plane_and_drills(tmp_path):
    files, _, _ = B.load([_tgz(tmp_path, _job())])
    f = _by_label(files)
    gnd = f["GND"].image.geometry
    board = 20 * 10 - 2 * 2                                          # the profile with its cut-out
    assert gnd.area * 1e6 == pytest.approx(board - math.pi * 0.5 ** 2, rel=0.005)
    via = f["DRILL"].drill
    assert len(via.holes) == 1 and via.holes[0].plated and via.holes[0].d == pytest.approx(0.3e-3)
    assert via.span == (1, 2)
    npth = f["NPTH"].drill
    assert len(npth.holes) == 1 and not npth.holes[0].plated and npth.holes[0].d == pytest.approx(3e-3)


def test_stackup_from_layer_attributes(tmp_path):
    files, job, name = B.load([_tgz(tmp_path, _job())])
    pl = B.plan(files, job, name)
    st = pl.stackup
    kinds = [(L.kind, L.name) for L in st.layers]
    assert [k for k, _ in kinds] == ["Copper", "Dielectric", "Copper"]
    core = st.layers[1]
    assert core.thickness == "0.508mm" and core.origin_of("thickness") == "file"
    assert float(core.permittivity) == pytest.approx(3.66) and float(core.loss_tangent) == pytest.approx(0.0037)
    assert st.layers[0].thickness in ("0.03479mm", "0.0348mm", "34.79um")
    # board shape from the profile, with its cut-out
    shape = pl.board_shape()
    assert len(shape) == 1 and len(shape[0].interiors) == 1
    assert shape[0].area * 1e6 == pytest.approx(196, rel=1e-6)


def test_no_thickness_assumes_a_stack(tmp_path):
    data = _job()
    del data["brd/steps/pcb/layers/core/attrlist"]
    files, job, name = B.load([_tgz(tmp_path, data)])
    pl = B.plan(files, job, name)
    assert any("no layer thicknesses" in n for n in pl.notes)
    assert len(pl.stackup.copper()) == 2
    assert all(L.origin_of("thickness") == "assumed" for L in pl.stackup.layers)


def test_symbols():
    s = 1e-6
    assert odb.standard_symbol("r1000", s, 64).area == pytest.approx(math.pi * 0.25e-6, rel=0.01)
    assert odb.standard_symbol("rect2000x1000", s, 64).area == pytest.approx(2e-6)
    r = odb.standard_symbol("rect2000x1000xr250", s, 64)
    assert r.area == pytest.approx(2e-6 - 4 * (1 - math.pi / 4) * 0.25e-3 ** 2, rel=0.01)
    c = odb.standard_symbol("rect2000x1000xc250x13", s, 64)                # two corners chamfered
    assert c.area == pytest.approx(2e-6 - 2 * 0.5 * 0.25e-3 ** 2, rel=1e-6)
    assert odb.standard_symbol("oct1000x1000x293", s, 64).area == pytest.approx(1e-6 - 2 * 0.293e-3 ** 2, rel=1e-3)
    d = odb.standard_symbol("donut_r1000x600", s, 64)
    assert d.area == pytest.approx(math.pi * (0.25 - 0.09) * 1e-6, rel=0.01)
    t = odb.standard_symbol("thr1000x600x45x4x100", s, 64)
    assert t.area < d.area and len(list(t.geoms)) == 4
    assert odb.standard_symbol("null5", s, 64).is_empty
    assert odb.standard_symbol("no_such_symbol", s, 64) is None
    # imperial: mil
    assert odb.standard_symbol("r10", 25.4e-6, 64).bounds[2] == pytest.approx(0.127e-3, rel=1e-6)


def test_inch_units_and_special_pad(tmp_path):
    data = _job()
    data["brd/steps/pcb/layers/top/features"] = b"""UNITS=INCH
$0 r20
P 0.5 0.2 -1 0 2.0 P 0 0
L 0.1 0.1 0.3 0.1 0 P 0
"""
    files, _, _ = B.load([_tgz(tmp_path, data)])
    top = _by_label(files)["TOP"].image.geometry
    # pad r20 mil resized x2: 40 mil diameter; line 0.2 inch long, 20 mil wide
    d = 40 * 25.4e-6
    w = 20 * 25.4e-6
    want = math.pi * d ** 2 / 4 + 0.2 * 0.0254 * w + math.pi * w ** 2 / 4
    assert top.area == pytest.approx(want, rel=0.01)


def test_build_into_a_design(tmp_path):
    from hertzon.model.design import Project
    files, job, name = B.load([_tgz(tmp_path, _job())])
    pl = B.plan(files, job, name)
    proj = Project.new() if hasattr(Project, "new") else Project()
    des = proj.designs[0] if proj.designs else proj.add_design("D")
    rep = B.build(proj, des, pl)
    names = [o.name for o in des.objects]
    assert rep.made.get("substrate")
    assert any(o.group == f"{B.GROUP_PREFIX}TOP" for o in des.objects)
    assert any(o.group == B.VIA_GROUP for o in des.objects)
    assert any(o.group == B.HOLE_GROUP for o in des.objects) or any("hole" in t.lower() for t in rep.lines)
    assert names
