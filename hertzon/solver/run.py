"""Solver process entry point: python -m hertzon.solver.run PROJECT DESIGN SETUP OUTDIR"""
import os
import sys


def full_speed() -> None:
    """Windows 11 may run a process without a window in efficiency mode (EcoQoS: low clock, efficiency
    cores), which makes the solver many times slower; opt out of that power throttling."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        class State(ctypes.Structure):
            _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]

        # PROCESS_POWER_THROTTLING_CURRENT_VERSION, PROCESS_POWER_THROTTLING_EXECUTION_SPEED, off
        st = State(1, 1, 0)
        # typed: untyped, ctypes truncates the pseudo handle of GetCurrentProcess to 32 bits (invalid handle)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.GetCurrentProcess.argtypes = []
        k32.SetProcessInformation.restype = wintypes.BOOL
        k32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.SetProcessInformation(k32.GetCurrentProcess(), 4, ctypes.byref(st), ctypes.sizeof(st))  # ProcessPowerThrottling
    except Exception:  # noqa: BLE001
        pass


def no_busy_waiting() -> None:
    """The solver alternates between libraries with threads of their own: MKL (PARDISO), OpenBLAS (numpy), numba and
    EMerge's compiled kernels. By default the threads of MKL (0.2 s) and OpenBLAS (26 ms) keep running after each call,
    waiting for the next one, and take the cores from the library that works next: the sparse products of a sweep
    took 53 ms instead of 35, an antenna with 11 passes 50 s instead of 46. Both read this when they are loaded."""
    os.environ.setdefault("KMP_BLOCKTIME", "0")
    os.environ.setdefault("OPENBLAS_THREAD_TIMEOUT", "4")


def main() -> int:
    full_speed()
    no_busy_waiting()
    # Windows consoles/pipes default to cp1252; EMerge logs Unicode symbols
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    if len(sys.argv) != 5:
        print("usage: python -m hertzon.solver.run PROJECT DESIGN SETUP OUTDIR", file=sys.stderr)
        return 2
    # A crash in native code (gmsh, MKL/Pardiso, numba, EMerge's compiled kernels: exit code 3 = abort() on Windows,
    # 0xC0000005, a segmentation fault) leaves no Python traceback. faulthandler writes the Python stack of every
    # thread at the moment of the crash to solver_crash.log in the results folder; the GUI shows it.
    try:
        import faulthandler
        from pathlib import Path
        _crash = open(Path(sys.argv[4]) / "solver_crash.log", "w", encoding="utf-8", errors="replace")
        faulthandler.enable(file=_crash, all_threads=True)
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import sparta_setup
        sparta_setup.prefer_mkl()          # before EMerge imports SPARTA
        from . import openmp
        openmp.use_own_mkl()               # EMerge loads this environment's MKL, no foreign one (#616)
        from . import bridge
    except Exception as ex:  # noqa: BLE001
        return failed_at_start(ex, sys.argv[4])
    bridge.HARD_EXIT = True
    return bridge.run(*sys.argv[1:5])


def failed_at_start(ex: BaseException, out_dir: str) -> int:
    """A failure before the analysis starts (loading the solver modules, EMerge or its libraries): the same
    record as a failure of the analysis (bridge.run), so the window, the message manager and get_status show the
    error with its full traceback (file and line) and not only the exit code."""
    import json
    import time
    import traceback
    from pathlib import Path
    tb = traceback.format_exc()
    msg = f"{type(ex).__name__}: {ex} (while loading the solver)"
    for kind, data in (("log", {"level": "error", "msg": msg}), ("traceback", {"text": tb}),
                       ("failed", {"error": msg})):
        print("@@HZN " + json.dumps({"type": kind, **data}), flush=True)
    try:
        (Path(out_dir) / "status.json").write_text(json.dumps({
            "state": "failed", "error": msg, "step": "Loading the solver", "traceback": tb[-6000:],
            "finished": time.time()}), encoding="utf-8")
    except OSError:
        pass
    return 1


if __name__ == "__main__":
    sys.exit(main())
