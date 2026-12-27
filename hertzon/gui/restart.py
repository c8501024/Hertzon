"""Starting Hertzon again from within it, for settings that are applied at the start (the theme)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]      # the folder that holds the hertzon package
MAC_BUNDLE = "org.hertzon.Hertzon"


def command(args: list[str], platform: str | None = None, root: Path | None = None, environ=None) -> list[str]:
    """How this Hertzon is started again: through its launcher where it was started by one, so that it keeps
    its name and icon (Hertzon.exe of a Windows installation, Hertzon.app on macOS)."""
    platform = sys.platform if platform is None else platform
    root = ROOT if root is None else Path(root)
    environ = os.environ if environ is None else environ
    if platform == "win32":
        exe = root / "Hertzon.exe"
        # without the marker of a finished setup Hertzon.exe would install first (a downloaded source folder)
        if exe.is_file() and (root / ".venv" / "hertzon_installed.txt").is_file():
            return [str(exe), *args]
    if platform == "darwin" and environ.get("__CFBundleIdentifier") == MAC_BUNDLE:
        return ["open", "-n", "-b", MAC_BUNDLE, "--args", *args]
    return [sys.executable, "-m", "hertzon", *args]


def start(args: list[str]) -> None:
    """Start a new Hertzon that outlives this one. Raises OSError when it cannot be started."""
    subprocess.Popen(command(args), cwd=str(ROOT), stdin=subprocess.DEVNULL, start_new_session=True)
