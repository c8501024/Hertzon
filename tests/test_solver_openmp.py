"""One Intel OpenMP runtime in the solver process (#616): EMerge gets this environment's MKL, and an abort with
OMP: Error #15 names the runtime libraries found on the computer."""
import os
import sys

from hertzon.solver import openmp


def test_emerge_is_given_the_mkl_of_this_environment(monkeypatch):
    """EMerge searched PATH first and loaded every mkl_rt it found elsewhere: a foreign MKL brought a second OpenMP
    runtime ("OMP: Error #15", exit code 3). The solver names its own MKL to EMerge."""
    from hertzon.solver import sparta_setup
    monkeypatch.delenv(openmp.EMERGE_VAR, raising=False)
    monkeypatch.setattr(sparta_setup, "mkl_library", lambda: "/env/lib/libmkl_rt.so.2")
    assert openmp.use_own_mkl() == "/env/lib/libmkl_rt.so.2"
    assert os.environ[openmp.EMERGE_VAR] == "/env/lib/libmkl_rt.so.2"


def test_a_path_chosen_by_the_user_stays(monkeypatch):
    from hertzon.solver import sparta_setup
    monkeypatch.setenv(openmp.EMERGE_VAR, "D:/mkl/mkl_rt.2.dll")
    monkeypatch.setattr(sparta_setup, "mkl_library", lambda: "/env/lib/libmkl_rt.so.2")
    assert openmp.use_own_mkl() == "D:/mkl/mkl_rt.2.dll"


def test_no_mkl_no_setting(monkeypatch):
    from hertzon.solver import sparta_setup
    monkeypatch.delenv(openmp.EMERGE_VAR, raising=False)
    monkeypatch.setattr(sparta_setup, "mkl_library", lambda: None)
    assert openmp.use_own_mkl() is None
    assert openmp.EMERGE_VAR not in os.environ


def test_error_15_names_the_copies_inside_and_outside_hertzon(monkeypatch, tmp_path):
    """The message lists every OpenMP/MKL runtime on PATH and in the Python installations, and marks the ones
    outside Hertzon (the usual second copy)."""
    monkeypatch.setattr(sys, "platform", "win32")
    env = tmp_path / "env"
    other = tmp_path / "Anaconda" / "Library" / "bin"
    (env / "Library" / "bin").mkdir(parents=True)
    other.mkdir(parents=True)
    for f in (env / "Library" / "bin" / "libiomp5md.dll", env / "Library" / "bin" / "mkl_rt.2.dll",
              other / "libiomp5md.dll", other / "unrelated.dll"):
        f.write_bytes(b"")
    monkeypatch.setattr(sys, "prefix", str(env))
    monkeypatch.setattr(sys, "base_prefix", str(env))
    import site
    monkeypatch.setattr(site, "USER_BASE", str(tmp_path / "nouser"))
    copies = openmp.runtime_copies(path_env=str(other))
    assert sorted(os.path.basename(c) for c in copies) == ["libiomp5md.dll", "libiomp5md.dll", "mkl_rt.2.dll"]
    msg = openmp.error_15_message(copies)
    assert "OMP: Error #15" in msg
    assert f"{other / 'libiomp5md.dll'}  (outside Hertzon)" in msg
    assert "(Hertzon)" in msg
