"""Versions of installed packages that survive a broken installation.

An update that could not remove the old version of a package completely (on Windows a file of it was open, or
the folder was locked) can leave an empty ``<name>-<old version>.dist-info`` folder next to the new one. Python
finds the folders in name order, and importlib.metadata.version() then returns None for the old, empty one
instead of the version of the installed package. Hertzon 0.4.21 crashed on that at the start of every solve
(``'NoneType' object has no attribute 'split'``). These helpers skip such leftovers.
"""
from __future__ import annotations

from importlib import metadata


def _version(dist) -> str | None:
    """The version of a distribution, None for a folder without METADATA (without importlib's warning)."""
    try:
        return dist.metadata.get("Version") or None
    except Exception:  # noqa: BLE001  (unreadable METADATA)
        return None


def distribution(name: str):
    """The installed distribution of ``name`` that has a version (an empty leftover folder of an incomplete
    uninstallation has none), or raises metadata.PackageNotFoundError."""
    for dist in metadata.distributions(name=name):
        if _version(dist):
            return dist
    raise metadata.PackageNotFoundError(name)


def version(name: str) -> str:
    """The version of the installed package ``name`` (never None), or raises metadata.PackageNotFoundError."""
    return str(_version(distribution(name)))


def broken(name: str) -> list[str]:
    """The metadata folders of ``name`` without a version: leftovers of an update that was not completed."""
    out = []
    for dist in metadata.distributions(name=name):
        if not _version(dist):
            out.append(str(getattr(dist, "_path", "") or name))
    return out
