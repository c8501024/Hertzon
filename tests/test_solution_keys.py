"""A solution stays valid as long as the design does: the design in the window and the one in its file have the same keys."""
import pytest

from hertzon.model import schema
from hertzon.model.design import Project, Setup, Sweep
from hertzon.solver.keys import model_key, outdated, setup_key


def _status(p, d, st) -> dict:
    return {"state": "done", "model_key": model_key(p, d, st), "setup_key": setup_key(st, d)}


@pytest.mark.parametrize("kind", ["Modal", "Terminal", "Eigenmode", "Planar MoM", "Electrostatic", "Magnetostatic"])
def test_a_setup_just_made_has_the_keys_of_its_file(tmp_path, kind):
    """The solver reads the project from its file. A setup made in the window lacked a value that only a file has, so the first
    solution of a planar, static or eigenmode design was marked as outdated until the project was opened again."""
    p = Project()
    d = p.designs[0]
    d.settings["SolutionType"] = kind
    d.add_object("CreateBox", "Board", material="FR4_epoxy", Position="0,0,0", XSize="20", YSize="10", ZSize="1")
    st = Setup("Setup1", eigen=kind == "Eigenmode")
    st.props = schema.defaults(schema.setup_props(d, st))              # as MainWindow.add_setup and the EMC test make it
    st.sweeps.append(Sweep("Sweep"))
    d.setups.append(st)
    p.save(tmp_path / "new.hzn")
    q = Project.load(tmp_path / "new.hzn")
    solved = _status(q, q.designs[0], q.designs[0].setups[0])
    assert not outdated(solved, p, d, st)
    # what the solution depends on, and what it does not
    d.reports, d.notes = [], "seen"
    assert not outdated(solved, p, d, st)
    assert not outdated({**solved, "state": "running"}, p, d, Setup("Setup1"))
    d.obj("Board").history[0].props["ZSize"] = "2"
    assert outdated(solved, p, d, st)
    d.obj("Board").history[0].props["ZSize"] = "1"
    st.sweeps[0].props["Stop"] = "77GHz"
    assert outdated(solved, p, d, st)
