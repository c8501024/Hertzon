"""One Intel OpenMP runtime in the solver process (#616).

PARDISO comes with MKL (packages mkl and intel-openmp of the Python environment), and MKL's threads run on the
Intel OpenMP runtime libiomp5md.dll. A clean Hertzon environment holds exactly one copy of it (intel-openmp). When
a second copy from elsewhere gets into the solver process, the second one to start aborts the process with
"OMP: Error #15: Initializing libiomp5md.dll, but found libiomp5md.dll already initialized" (exit code 3, at
"Calling Pardiso Solver").

EMerge looks for MKL first with ctypes.util.find_library (on Windows: the folders of PATH), then in the Python
installation the environment was made from and in the user's site folder, and it loads every mkl_rt it finds
there. A foreign MKL (Anaconda, oneAPI, the Intel runtime another program put on PATH) then brings its own OpenMP
runtime along. use_own_mkl() names the MKL of this environment to EMerge (its variable EMERGE_PARDISO_PATH), so
that EMerge loads that one and no other.

Setting KMP_DUPLICATE_LIB_OK for every run is not done on purpose: Intel calls it unsafe (two runtimes in one
process can crash or give wrong results).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

EMERGE_VAR = "EMERGE_PARDISO_PATH"
ERROR_15 = "OMP: Error #15"


def use_own_mkl() -> str | None:
    """Make EMerge load the MKL of this Python environment. A path the user set in EMERGE_PARDISO_PATH is kept.
    Returns the path EMerge will load, None when the environment has no MKL (Apple Silicon)."""
    if os.environ.get(EMERGE_VAR):
        return os.environ[EMERGE_VAR]
    from .sparta_setup import mkl_library
    lib = mkl_library()
    if lib:
        os.environ[EMERGE_VAR] = lib
    return lib


def _names() -> tuple[str, ...]:
    if sys.platform == "win32":
        return ("libiomp5md.dll",)
    if sys.platform == "darwin":
        return ("libiomp5.dylib",)
    return ("libiomp5.so",)


def _mkl_like(name: str) -> bool:
    n = name.lower()
    return n.startswith(("mkl_rt", "libmkl_rt")) and (n.endswith((".dll", ".dylib")) or ".so" in n)


def runtime_copies(path_env: str | None = None) -> list[str]:
    """Every Intel OpenMP runtime and MKL runtime library that the solver process could load: this environment,
    the folders of PATH, the Python installation the environment was made from and the user's site folder (the
    places EMerge searches). Sorted, without duplicates."""
    import site
    found: set[str] = set()
    names = {n.lower() for n in _names()}

    def scan_dir(d: Path) -> None:
        try:
            for f in d.iterdir():
                n = f.name.lower()
                if n in names or _mkl_like(n):
                    found.add(str(f))
        except OSError:
            pass

    def scan_tree(root: Path, budget: int = 200000) -> None:
        # bounded walk: a Python installation with many packages must not stall the error message
        seen = 0
        for dirpath, _dirs, files in os.walk(root):
            for n in files:
                if n.lower() in names or _mkl_like(n):
                    found.add(os.path.join(dirpath, n))
            seen += len(files)
            if seen > budget:
                return

    for d in (path_env if path_env is not None else os.environ.get("PATH", "")).split(os.pathsep):
        if d.strip():
            scan_dir(Path(d.strip().strip('"')))
    roots = {Path(sys.prefix), Path(getattr(sys, "base_prefix", sys.prefix))}
    try:
        roots.add(Path(site.USER_BASE))
    except Exception:  # noqa: BLE001
        pass
    for r in roots:
        if r.exists():
            scan_tree(r)
    return sorted(found, key=str.lower)


def error_15_message(copies: list[str] | None = None) -> str:
    """Plain words for an abort with OMP: Error #15, with the runtime libraries found on this computer."""
    copies = runtime_copies() if copies is None else copies
    own = Path(sys.prefix).resolve()
    lines = []
    for c in copies:
        try:
            mine = Path(c).resolve().is_relative_to(own)
        except (OSError, ValueError):
            mine = False
        lines.append(f"  {c}" + ("  (Hertzon)" if mine else "  (outside Hertzon)"))
    text = ("Two copies of the Intel OpenMP runtime were loaded into the solver process (OMP: Error #15). "
            "Hertzon brings one copy; the other comes from another program on this computer.")
    if lines:
        text += " OpenMP and MKL runtime libraries found:\n" + "\n".join(lines)
    text += ("\nPlease report this list in a Hertzon issue. A folder outside Hertzon in the PATH environment variable "
             "(e.g. of Anaconda or an Intel runtime) is the usual source.")
    return text
