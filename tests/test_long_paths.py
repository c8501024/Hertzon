"""Results deep below a long project path on Windows (issue #663): short variation folders, the extended-length
prefix for the result store and an explanation when a path is still too long."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hertzon.solver import parametric as PM  # noqa: E402
from hertzon.solver import results as R  # noqa: E402


def test_variation_folder_is_short_and_reuses_the_legacy_name(tmp_path):
    texts = {"dlong": "20.4964mm", "dshort": "17.431mm"}
    vid = PM.variation_id(texts)
    assert vid.startswith("v-") and len(vid) == 10
    old = PM.legacy_variation_id(texts)
    assert old.startswith("dlong20.4964mm_dshort17.431mm-") and old.endswith(vid[2:])
    assert PM.variation_folder(tmp_path, texts) == vid                 # nothing solved yet: the short name
    (tmp_path / "variations" / old).mkdir(parents=True)
    assert PM.variation_folder(tmp_path, texts) == old                 # solved by an earlier version: reused
    (tmp_path / "variations" / vid).mkdir()
    assert PM.variation_folder(tmp_path, texts) == vid


def test_os_path_prefixes_long_windows_paths(monkeypatch):
    long = "C:\\Users\\me\\" + "folder\\" * 35 + "sparams_Sweep.npz.tmp.npz"
    assert len(long) > R.WIN_MAX_PATH
    assert str(R.os_path(long)) == long                               # not Windows: unchanged
    monkeypatch.setattr(R, "_WINDOWS", True)
    assert str(R.os_path(long)) == "\\\\?\\" + long
    assert str(R.os_path("\\\\?\\" + long)) == "\\\\?\\" + long       # already prefixed
    assert str(R.os_path("C:\\short\\file.npz")) == "C:\\short\\file.npz"
    unc = "\\\\server\\share\\" + "folder\\" * 35 + "x.npz"
    assert str(R.os_path(unc)) == "\\\\?\\UNC\\server\\share\\" + "folder\\" * 35 + "x.npz"


def test_failure_message_explains_a_path_too_long_for_windows():
    from hertzon.solver.bridge import failure_message
    name = "C:\\Users\\me\\" + "x" * 280 + ".npz"
    msg = failure_message(FileNotFoundError(2, "No such file or directory", name))
    assert f"The path has {len(name)} characters" in msg and "LongPathsEnabled" in msg
    assert R.long_path_hint(FileNotFoundError(2, "No such file or directory", "C:\\short.npz")) == ""
    assert R.long_path_hint(ValueError("C:\\" + "x" * 300)) == ""


def test_result_store_round_trip_unchanged(tmp_path):
    st = R.ResultStore(tmp_path / "r")
    st.write_json("a.json", {"x": 1})
    st.save_npz("b.npz", v=[1, 2, 3])
    assert st.read_json("a.json") == {"x": 1} and list(st.npz("b.npz")["v"]) == [1, 2, 3]
