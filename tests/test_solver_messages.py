"""A gmsh surface number in words; a crashed solver reports its stack."""
import gmsh
from hertzon.kernel import occ as K


mm = 1e-3


def _fresh():
    K.ensure_gmsh("contacts")
    gmsh.model.remove()
    gmsh.model.add("contacts")
    return gmsh.model.occ


def test_a_gmsh_surface_number_is_described_in_words():
    """The mesher's errors say 'surface 264'. describe_surface names the kind of face, where it is and which objects it
    bounds, so it can be found in the model."""
    o = _fresh()
    rod = o.addCylinder(0, 0, 0, 0, 0, 10 * mm, 2 * mm)
    box = o.addBox(-10 * mm, -10 * mm, 0, 20 * mm, 20 * mm, 10 * mm)
    air, _ = o.cut([(3, box)], [(3, rod)], removeObject=True, removeTool=False)
    o.synchronize()
    side = next(t for d, t in gmsh.model.getBoundary([(3, rod)], oriented=False) if gmsh.model.getType(2, abs(t)) == "Cylinder")
    owner = {rod: ["conductor"], air[0][1]: ["air"]}
    text = K.describe_surface(abs(side), owner)
    assert f"gmsh surface {abs(side)} is a Cylinder face" in text
    assert "radius 2 mm, axis along z" in text
    assert "x -2..2," in text and "z 0..10 mm" in text
    assert "it bounds 'air' and 'conductor'" in text, text


def test_a_solver_that_dies_without_a_traceback_leaves_its_stack_and_last_lines(tmp_path):
    """Exit code 3 (abort in native code) printed nothing but the code. The solver process now writes the Python stack at
    the crash (faulthandler) to solver_crash.log and every line to solver.log; the message list shows both."""
    import subprocess
    import sys
    from types import SimpleNamespace as NS
    from hertzon.gui.solve import SolveManager
    code = ("import faulthandler,os;f=open(r'%s','w');faulthandler.enable(file=f,all_threads=True)\n"
            "def inner(): os.abort()\ndef outer(): inner()\nouter()" % (tmp_path / "solver_crash.log"))
    subprocess.run([sys.executable, "-c", code])
    msgs = []
    stub = NS(job=NS(out=tmp_path), message=NS(emit=lambda level, text: msgs.append((level, text))),
              _tail=["[info] Initial mesh: 11835 tetrahedra", "[info] Wave port mode analysis"])
    SolveManager._explain_crash(stub, "Setup1", 3)
    text = "\n".join(t for _, t in msgs)
    assert "crashed in native code" in text and "inner" in text and "Wave port mode analysis" in text
    assert "solver.log" in text
