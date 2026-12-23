"""The offline packages (packaging/offline_wheels.py, #569) pick for each system the wheels uv would install
there, from uv.lock, so that the installation needs no internet."""
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytest.importorskip("packaging")
sys.path.insert(0, str(ROOT / "packaging"))
import offline_wheels as O  # noqa: E402


def _wheels(*names):
    return [{"url": f"https://files.example/{n}", "hash": "sha256:0"} for n in names]


def test_the_wheel_of_each_system_and_the_most_compatible_one():
    ws = _wheels("numpy-2.2.6-cp313-cp313-win_amd64.whl", "numpy-2.2.6-cp313-cp313-manylinux_2_17_x86_64.whl",
                 "numpy-2.2.6-cp313-cp313-manylinux_2_28_x86_64.whl", "numpy-2.2.6-cp313-cp313-macosx_14_0_arm64.whl",
                 "numpy-2.2.6-cp313-cp313-macosx_11_0_arm64.whl", "numpy-2.2.6-cp312-cp312-win_amd64.whl",
                 "numpy-2.2.6-cp313-cp313-musllinux_1_2_x86_64.whl")
    pick = {s: O.best_wheel(ws, O.supported_tags(O.TARGETS[s]))["url"].rsplit("/", 1)[-1] for s in O.TARGETS}
    assert pick == {"win": "numpy-2.2.6-cp313-cp313-win_amd64.whl",
                    "linux": "numpy-2.2.6-cp313-cp313-manylinux_2_17_x86_64.whl",
                    "macos": "numpy-2.2.6-cp313-cp313-macosx_11_0_arm64.whl"}
    # abi3 and pure-Python wheels count; a wheel for another system does not
    abi3 = _wheels("pyside6-6.12.1-cp310-abi3-manylinux_2_34_x86_64.whl", "pyside6-6.12.1-cp310-abi3-win_amd64.whl")
    assert O.best_wheel(abi3, O.supported_tags(O.TARGETS["linux"]))["url"].endswith("manylinux_2_34_x86_64.whl")
    assert O.best_wheel(abi3, O.supported_tags(O.TARGETS["macos"])) is None
    assert O.best_wheel(_wheels("attrs-26.1.0-py3-none-any.whl"), O.supported_tags(O.TARGETS["win"]))


@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv")
def test_every_package_of_uv_lock_has_a_wheel_for_each_system():
    """What `uv sync --frozen` installs on each system (markers evaluated for it), each with a wheel in uv.lock:
    an offline package can be built for all three."""
    import tomllib
    from packaging.utils import canonicalize_name
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    by_version = {(canonicalize_name(p["name"]), p["version"]): p for p in lock["package"]}
    urls = {w["url"] for p in lock["package"] for w in p.get("wheels", [])}
    # pinned source archives of pure-Python packages (hertzon-mom): offline_wheels.build_wheel builds their wheel
    archives = {p["source"]["url"] for p in lock["package"] if "url" in p.get("source", {}) and "sdist" in p}
    for system, extras in (("win", ["test"]), ("linux", []), ("macos", [])):
        t = O.TARGETS[system]
        reqs = O.requirements(t, extras)
        names = {n for n, _ in reqs}
        assert {"emerge", "numpy", "pyside6", "gmsh", "kicad-prism-geometry"} <= names
        assert ("pywin32" in names or "colorama" in names) == (system == "win")
        assert ("emerge-aasds" in names) == (system == "macos")
        for name, ver in reqs:
            if ver.startswith("https://"):
                assert (ver in urls and ver.endswith(".whl")) or ver in archives, name
            else:
                assert O.best_wheel(by_version[(name, ver)].get("wheels", []), O.supported_tags(t)), (system, name)
