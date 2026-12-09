"""python -m hertzon.remote serve | token | autostart on|off

    serve        run the remote service in this window (options: --port, --host, --cores, --sweep-workers,
                 --workdir)
    token        print the service token (creates it on first use)
    autostart    start the service with this user's login (Windows: Startup folder; Linux: a systemd user
                 service that you enable once)
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import DEFAULT_PORT
from .server import default_workdir, load_token, serve

AUTOSTART_NAME = "Hertzon Remote Service"


def _startup_file() -> Path:
    if os.name == "nt":
        return _startup_dir() / f"{AUTOSTART_NAME}.vbs"
    return Path.home() / ".config" / "systemd" / "user" / "hertzon-remote.service"


def _startup_dir() -> Path:
    return (Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "Microsoft" / "Windows" /
            "Start Menu" / "Programs" / "Startup")


def _legacy_startup_file() -> Path:
    """The start entry of Hertzon 0.4.17 and older: a .cmd that started pythonw.exe, which opens a console
    window in the uv environment of the installer (#734)."""
    return _startup_dir() / f"{AUTOSTART_NAME}.cmd"


def autostart_enabled() -> bool:
    return _startup_file().is_file() or (os.name == "nt" and _legacy_startup_file().is_file())


def windows_start_script(py: str | Path, root: str | Path, extra: str = "") -> str:
    """A VBScript for the Startup folder that starts the service with a hidden console (window style 0):
    a .cmd opens a console window itself, and pythonw.exe of the environment is a console program (#734)."""
    def q(t) -> str:                                     # a VBScript string literal
        return '"' + str(t).replace('"', '""') + '"'
    cmd = f'"{py}" -m hertzon.remote serve' + (f" {extra}" if extra else "")
    return ("Set sh = CreateObject(\"WScript.Shell\")\r\n"
            f"sh.CurrentDirectory = {q(root)}\r\n"
            f"sh.Run {q(cmd)}, 0, False\r\n")


def _legacy_args(text: str) -> str:
    """The extra serve options of a legacy .cmd start entry."""
    import re
    m = re.search(r"-m hertzon\.remote serve ?(.*)$", text, re.MULTILINE)
    return m.group(1).strip() if m else ""


def upgrade_autostart() -> bool:
    """Replace the start entry of an older Hertzon by the one without window; True when it did."""
    old = _legacy_startup_file()
    if os.name != "nt" or not old.is_file():
        return False
    try:
        args = _legacy_args(old.read_text(encoding="utf-8", errors="replace"))
        autostart(True, args.split() if args else [], quiet=True)
    except OSError:
        return False
    return True


def autostart(on: bool, args: list[str], quiet: bool = False) -> int:
    f = _startup_file()
    if os.name == "nt":
        _legacy_startup_file().unlink(missing_ok=True)
    if not on:
        f.unlink(missing_ok=True)
        if not quiet:
            print(f"Removed {f}")
        if os.name != "nt" and not quiet:
            print("Also run: systemctl --user disable --now hertzon-remote")
        return 0
    f.parent.mkdir(parents=True, exist_ok=True)
    py = sys.executable
    extra = " ".join(args)
    root = Path(__file__).resolve().parents[2]
    if os.name == "nt":
        from .local import console_python
        # UTF-16 with BOM: Windows Script Host reads it as Unicode (user names with umlauts)
        f.write_text(windows_start_script(console_python(py), root, extra), encoding="utf-16")
        if not quiet:
            print(f"The service now starts in the background at login ({f}).")
    else:
        f.write_text("[Unit]\nDescription=Hertzon remote service\nAfter=network-online.target\n\n"
                     f"[Service]\nWorkingDirectory={root}\nExecStart={py} -m hertzon.remote serve {extra}\n"
                     "Restart=on-failure\n\n[Install]\nWantedBy=default.target\n", encoding="utf-8")
        if not quiet:
            print(f"Wrote {f}. Enable it once with:\n  systemctl --user daemon-reload\n"
                  "  systemctl --user enable --now hertzon-remote\n"
                  "  sudo loginctl enable-linger $USER     # keeps it running without a login")
    return 0


def main(argv: list[str] | None = None) -> int:
    from ..net import use_os_certificates
    use_os_certificates()      # HTTPS with the certificates of the OS (cloud APIs, bench submission)
    ap = argparse.ArgumentParser(prog="hertzon-serve", description="Hertzon remote service")
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("serve", help="run the service")
    s.add_argument("--host", default="0.0.0.0", help="interface to listen on (default: all)")
    s.add_argument("--port", type=int, default=DEFAULT_PORT)
    s.add_argument("--cores", type=int, default=0,
                   help="cores per solve (default: Tools > Options > HPC of this computer, else all)")
    s.add_argument("--sweep-workers", type=int, default=0,
                   help="parallel sweep processes (default: Tools > Options > HPC of this computer, else 2)")
    s.add_argument("--workdir", type=Path, default=None, help=f"work folder (default: {default_workdir()})")
    t = sub.add_parser("token", help="print the token")
    t.add_argument("--workdir", type=Path, default=None)
    a = sub.add_parser("autostart", help="start the service at login")
    a.add_argument("state", choices=["on", "off"])
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0].startswith("-"):
        argv = ["serve"] + argv                       # hertzon-serve [options] = serve
    if argv[0] == "autostart":
        rest = argv[2:] if len(argv) > 2 else []
        ns = ap.parse_args(argv[:2])
        return autostart(ns.state == "on", rest)
    ns = ap.parse_args(argv)
    if ns.cmd == "serve":
        upgrade_autostart()                           # an older start entry opened a window (#734)
    if ns.cmd == "token":
        print(load_token(ns.workdir or default_workdir()))
        return 0
    return serve(ns.host, ns.port, ns.cores, ns.sweep_workers, ns.workdir)


if __name__ == "__main__":
    sys.exit(main())
