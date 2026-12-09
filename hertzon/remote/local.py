"""This computer as a remote computer for others: start, stop and query the remote service in the
background (Tools > Options > Remote), without a terminal."""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from . import DEFAULT_PORT
from .client import RemoteError, RemoteHost
from .server import ROOT, addresses, default_workdir, load_token


def token() -> str:
    return load_token(default_workdir())


def write_hpc(cores: int, sweep_workers: int) -> None:
    """Tools > Options > HPC of this computer, for the analyses other computers send here."""
    import json
    workdir = default_workdir()
    try:
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / "hpc.json").write_text(json.dumps({"cores": cores, "sweep_workers": sweep_workers}),
                                          encoding="utf-8")
    except OSError:
        pass


def pairing_code() -> str:
    """The pairing code of the running service (it changes with each start of the service)."""
    try:
        return (default_workdir() / "pairing").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def local_host(timeout: float = 1.5) -> RemoteHost:
    return RemoteHost(f"127.0.0.1:{DEFAULT_PORT}", token(), timeout=timeout)


def hosted_jobs() -> list[dict] | None:
    """Analyses other computers sent to the service on this computer (queued or running); None when no
    service runs here. Never creates a token: without one no service has run on this computer yet."""
    if not (default_workdir() / "token").is_file():
        return None
    try:
        jobs = RemoteHost(f"127.0.0.1:{DEFAULT_PORT}", token(), timeout=2).jobs()
    except RemoteError:
        return None
    return [j for j in jobs if j.get("state") in ("queued", "running")]


def abort_hosted(jid: str) -> None:
    local_host(timeout=5).abort(jid)


def status() -> dict | None:
    """The info of the service running on this computer, None when none answers."""
    try:
        return local_host().info()
    except RemoteError:
        return None


def share_addresses() -> list[str]:
    """What other computers enter as 'Computer' to reach this one."""
    return [f"{n}:{DEFAULT_PORT}" for n in [socket.gethostname()] + addresses()]


# Windows: CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW, with python.exe. Neither pythonw.exe nor
# DETACHED_PROCESS: in the uv environment of the installer, .venv\Scripts\pythonw.exe is a console redirector
# (the same file as python.exe) that starts the base python.exe, and a console program started without any
# console gets a new, visible one, which ends the service when it is closed (#734). CREATE_NO_WINDOW gives it a
# console without a window instead, and the service still keeps running when Hertzon is closed.
NO_WINDOW = 0x00000200 | 0x08000000


def console_python(exe: str | Path | None = None) -> Path:
    """The interpreter of this environment with a console: python.exe, also when Hertzon runs on pythonw.exe."""
    exe = Path(exe or sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").exists():
        exe = exe.with_name("python.exe")
    return exe


def service_command(exe: str | Path | None = None, windows: bool = os.name == "nt") -> tuple[list[str], dict]:
    """Command line and Popen options that start the service in the background, without a window."""
    kw: dict = {"creationflags": NO_WINDOW} if windows else {"start_new_session": True}
    return [str(console_python(exe) if windows else Path(exe or sys.executable)),
            "-m", "hertzon.remote", "serve"], kw


def start(wait: float = 10.0) -> dict | None:
    """Start the service as a background process that keeps running when Hertzon is closed; returns its
    info once it answers (None if it did not come up within WAIT seconds; see service.log)."""
    workdir = default_workdir()
    workdir.mkdir(parents=True, exist_ok=True)
    token()                                             # created before the service starts
    cmd, kw = service_command()
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    log = open(workdir / "service.log", "ab")           # noqa: SIM115 (handed to the child process)
    kw.update(stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, cwd=str(ROOT), env=env)
    try:
        subprocess.Popen(cmd, **kw)
    finally:
        log.close()
    end = time.monotonic() + wait
    while time.monotonic() < end:
        info = status()
        if info is not None:
            return info
        time.sleep(0.3)
    return None


def stop(wait: float = 10.0) -> bool:
    """Stop the service on this computer (running analyses are aborted); True once it no longer answers."""
    try:
        local_host().shutdown()
    except RemoteError:
        return status() is None
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if status() is None:
            return True
        time.sleep(0.3)
    return False
