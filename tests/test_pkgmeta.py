"""An empty <name>-<old version>.dist-info folder left by an incomplete update (0.4.21 on Windows: every solve
stopped with "'NoneType' object has no attribute 'split'") must not hide the version of the installed package,
and a failure while the solver loads is recorded with its traceback like a failure of the analysis."""
import json
import os
import subprocess
import sys

import pytest

from hertzon import pkgmeta


@pytest.fixture()
def leftover(tmp_path, monkeypatch):
    """A folder before site-packages on sys.path with an empty emerge-0.0.1.dist-info (only empty licenses/ and
    sboms/ folders, as found on a Windows installation)."""
    d = tmp_path / "emerge-0.0.1.dist-info"
    (d / "licenses").mkdir(parents=True)
    (d / "sboms").mkdir()
    monkeypatch.syspath_prepend(str(tmp_path))
    return d


def test_leftover_hides_the_version_from_importlib(leftover):
    from importlib import metadata
    assert metadata.version("emerge") is None            # what Python does (the cause of the crash)


def test_version_skips_the_leftover(leftover):
    v = pkgmeta.version("emerge")
    assert v and v != "0.0.1"
    assert pkgmeta.distribution("emerge").metadata["Version"] == v
    assert pkgmeta.broken("emerge") == [str(leftover)]
    from hertzon.solver.emerge_compat import emerge_version
    assert emerge_version() >= (3,)


def test_missing_package():
    from importlib import metadata
    with pytest.raises(metadata.PackageNotFoundError):
        pkgmeta.version("no-such-package-hertzon")
    assert pkgmeta.broken("no-such-package-hertzon") == []


def test_failure_while_loading_the_solver(tmp_path, capsys):
    """The status of the run says failed, with the error and the traceback (file and line), not only exit 1."""
    from hertzon.solver.run import failed_at_start
    try:
        None.split(".")
    except AttributeError as ex:
        assert failed_at_start(ex, str(tmp_path)) == 1
    st = json.loads((tmp_path / "status.json").read_text(encoding="utf-8"))
    assert st["state"] == "failed"
    assert "AttributeError" in st["error"] and "loading the solver" in st["error"]
    assert "test_pkgmeta.py" in st["traceback"] and "line" in st["traceback"]
    out = [json.loads(ln[6:]) for ln in capsys.readouterr().out.splitlines() if ln.startswith("@@HZN ")]
    assert [m["type"] for m in out] == ["log", "traceback", "failed"]


def test_solver_starts_with_the_leftover(leftover, tmp_path):
    """The solver modules load with the leftover on the path (0.4.21 crashed importing them)."""
    code = "import hertzon.solver.bridge as b; print(b.kernel_tag())"
    env = {**os.environ, "PYTHONPATH": str(leftover.parent)}
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=300,
                       check=False)
    assert r.returncode == 0, r.stderr
    assert "emerge None" not in r.stdout


def test_validate_reports_the_leftover(leftover):
    from hertzon.model.design import Project
    from hertzon.model.validate import validate
    p = Project()
    checks = validate(p, p.designs[0])
    assert any(c.level == "warning" and str(leftover) in c.message for c in checks)
