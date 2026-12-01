"""A new analysis empties its results folder without the window waiting for the disk."""
import time

from hertzon.solver.results import delete_in_background, start_fresh


def test_old_results_go_aside_and_the_adaptive_state_is_moved(tmp_path):
    out = tmp_path / "Setup1"
    out.mkdir()
    (out / "amr_state.npz").write_bytes(b"state" * 1000)
    (out / "fields_Sweep.npz").write_bytes(b"x" * 5000)
    (out / "ABORT").write_text("")
    trash = start_fresh(out)
    assert sorted(p.name for p in out.iterdir()) == ["amr_state.npz"]            # the new folder: the state only
    assert (out / "amr_state.npz").read_bytes() == b"state" * 1000
    assert len(trash) == 1 and (trash[0] / "fields_Sweep.npz").exists()          # the rest waits to be deleted
    delete_in_background(trash)
    for _ in range(100):
        if not trash[0].exists():
            break
        time.sleep(0.05)
    assert not trash[0].exists()


def test_leftovers_of_a_closed_hertzon_are_deleted_too(tmp_path):
    out = tmp_path / "Setup1"
    out.mkdir()
    left = tmp_path / "Setup1.trash-1-2"
    left.mkdir()
    (left / "f.npz").write_bytes(b"x")
    trash = start_fresh(out)
    assert left in trash


def test_no_old_folder_is_fine(tmp_path):
    out = tmp_path / "Setup1"
    assert start_fresh(out) == [] and out.is_dir()
