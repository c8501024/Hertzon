"""Loss along the free edges of thin metal sheets (edge_loss). The finite elements get the current of the outermost
row of triangles right but too much loss: the conductor loss of a copper line was up to 1.9 times the exact one, and up
to 3 times on a first pass."""
import json
from pathlib import Path

import numpy as np
import pytest

from hertzon.solver import edge_loss as EL

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
MM = 1e-3


def test_factor_of_a_row():
    h = np.array([0.03, 0.1, 0.3]) * MM
    ell = 0.94e-6                                                      # copper at 2.45 GHz
    s = EL.factor(h, 1.0, 1.0, False, ell, 35e-6)
    assert np.all((s > 0.3) & (s < 0.85))
    assert np.all(EL.factor(h, 1.0, 1.0, False, ell, 5e-6) > s)        # thinner metal: more current at the edge
    assert np.all(EL.factor(h, 2.0, 1.0, False, ell, 35e-6) < s)       # coarser elements: more loss to take back
    assert np.all(EL.factor(h, 1.0, 1.0, False, 6e-3, 35e-6) == 1)     # a resistive film has no crowded edges


def test_factor_of_a_strip_with_one_row_of_triangles():
    """Triangles much longer than the strip is wide carry an even current: too little loss instead of too much."""
    h, ell = 1 * MM, 0.94e-6
    z = np.array([2.0, 8.0, 30.0])
    s = EL.factor(h, 3.0, z, True, ell, 35e-6)
    assert np.all(np.diff(s) > 0) and 0.8 < s[0] < 1.2 and 1.2 < s[2] < 1.7
    # never above the loss of the real strip, whose current is that of a thin one cut off at d: 2/pi^2 ln(2 h/d)
    assert np.all(s < 2 / np.pi ** 2 * np.log(2 * h / (35e-6 / 110)))
    assert EL.factor(h, 3.0, 8.0, True, 6e-3, 35e-6) == pytest.approx(1, abs=0.1)
    both = EL.factor(np.full(2, h), 1.0, 1.0, np.array([True, False]), ell, 35e-6)
    assert both[0] > both[1]


def _row(sheets, box=(10, 10, 4), size=1.5):
    """EdgeRow of the first sheet in a box of air (mm); sheets: (x, y, z, width, length), the others are metal too."""
    em = pytest.importorskip("emerge")
    with em.Simulation("edge_row", save_file=False) as m:
        em.geo.Box(*(q * MM for q in box), position=(0, 0, 0))
        plates = [em.geo.Plate(np.array([x, y, z]) * MM, np.array([w, 0, 0]) * MM, np.array([0, l, 0]) * MM)
                  for x, y, z, w, l in sheets]
        m.commit_geometry()
        m.mw.set_frequency(10e9)
        m.mw.set_resolution(0.33)
        for p in plates:
            m.mesher.set_boundary_size(p, size * MM)
        m.generate_mesh()
        return EL.EdgeRow(m.mesh, plates[0].tags, [t for p in plates[1:] for t in p.tags])


def _length(row):
    X = np.asarray(row.mesh.nodes)
    return float(np.linalg.norm(X[:, row.ends[0]] - X[:, row.ends[1]], axis=0).sum()) / MM


def test_free_edges_of_a_line_with_a_stub():
    """A line through the box: its sides are free, its ends at the walls and the joint with other metal are not."""
    row = _row([(3, 0, 2, 2, 10), (5, 4, 2, 3, 2)])
    assert _length(row) == pytest.approx(2 * 10 - 2, rel=1e-6)
    rows, h, x, z = row.shape()
    assert len(rows) and np.all(h > 0) and np.all(h < 2.01 * MM)
    assert np.all((x > 0.2) & (x < 5)) and np.all((z > 0.2) & (z < 8))


def test_free_edges_of_a_sheet_on_the_outer_boundary():
    """A strip on the bottom of the box: the open boundary goes on beside it, so its sides are free. A bottom covered
    from wall to wall has none."""
    assert _length(_row([(3, 0, 0, 2, 10)])) == pytest.approx(2 * 10, rel=1e-6)
    assert not _row([(0, 0, 0, 10, 10)])


def test_copper_loss_of_a_microstrip_line(tmp_path):
    """50 ohm line, 1.1 mm copper on 0.508 mm: the loss of its known current. The zero-thickness strip over ground,
    cut off at 1/110 of 35 um, has the resistance 0.721 Rs per mm; without the correction the solver found 1.5 times
    that."""
    pytest.importorskip("emerge")
    from hertzon.solver import bridge
    p = json.loads((EXAMPLES / "Microstrip.hzn").read_text(encoding="utf-8"))
    d = p["designs"][0]
    d["variables"].update(h="0.508mm", w="1.1mm", Lsub="12mm", Wsub="12mm")
    p["materials"] = [{"name": "Lossless", "permittivity": "3.66", "loss_tangent": "0"}]
    next(o for o in d["objects"] if o["name"] == "Substrate")["material"] = "Lossless"
    st = d["setups"][0]
    st["props"].update(MaximumPasses="2", MinimumPasses="2", MaximumDeltaS="1e-6")
    st["sweeps"] = []
    path = tmp_path / "line.hzn"
    path.write_text(json.dumps(p), encoding="utf-8")
    assert bridge.run(str(path), d["name"], st["name"], str(tmp_path / "out")) == 0
    loss = float(np.real(np.load(tmp_path / "out" / "losses_LastAdaptive.npz")["Ploss_0"][0, 0]))
    Rs = np.sqrt(np.pi * 4e9 * 4e-7 * np.pi / 5.8e7)
    exact = Rs * 721 * 12e-3 / 50                                      # of 1 W through 12 mm of line
    assert loss == pytest.approx(exact, rel=0.15)
