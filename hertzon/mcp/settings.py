"""Settings of the MCP server that the user changes in Tools > AI Assistants (``~/.hertzon/mcp.json``)."""
from __future__ import annotations

import json
import os
from pathlib import Path


def path() -> Path:
    return Path(os.environ.get("HERTZON_HOME") or (Path.home() / ".hertzon")) / "mcp.json"


def _read() -> dict:
    try:
        d = json.loads(path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def python_allowed() -> bool:
    """run_python runs any Python code with the user's rights, so it is off unless the user turns it on
    (Tools > AI Assistants, or HERTZON_MCP_PYTHON=1 in the server's environment; HERTZON_MCP_PYTHON=0 turns it
    off whatever the file says)."""
    env = os.environ.get("HERTZON_MCP_PYTHON", "").strip().lower()
    if env in ("1", "true", "yes", "on"):
        return True
    if env in ("0", "false", "no", "off"):
        return False
    return bool(_read().get("allow_python", False))


def set_python_allowed(on: bool) -> None:
    d = _read()
    d["allow_python"] = bool(on)
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, indent=2), encoding="utf-8")
