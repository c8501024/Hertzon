"""Collects everything an offline installation needs for one platform: the wheels of uv.lock (for Python 3.13),
pip and setuptools (uv venv --seed, building Hertzon itself), Python 3.13 from python-build-standalone in the
layout of a uv download mirror, and SPARTA's wheels (optional solver, AGPL-3.0, with its source code).

    uv run --no-project --with packaging python packaging/offline_wheels.py {win,linux,macos} DEST [--extra test]

Runs on any system (the CI builds all three platforms on Linux): it only downloads files and checks them
against their SHA-256 (uv.lock or PyPI). The install scripts use DEST as

    DEST/wheels/   uv pip install --offline --no-index --find-links DEST/wheels -r DEST/requirements.txt
                   (uv sync --frozen only installs from the URLs in uv.lock, it does not look at --find-links)
    DEST/python/   UV_PYTHON_INSTALL_MIRROR=file:///DEST/python
    DEST/sparta/   pip install --no-index --find-links DEST/sparta sparta-solver
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import urllib.parse
import urllib.request
from pathlib import Path

from packaging.markers import Marker
from packaging.tags import compatible_tags, cpython_tags, mac_platforms
from packaging.utils import canonicalize_name, parse_wheel_filename

ROOT = Path(__file__).resolve().parent.parent
PY = (3, 13)

# environment markers and wheel platforms of each target, the most compatible first: of the wheels of a package
# the one for the oldest glibc or macOS is taken. Qt (PySide6) sets the limits: glibc 2.34 (Ubuntu 22.04,
# Debian 12, RHEL 9) and macOS 14 (Apple Silicon: macOS 11 and newer).
TARGETS = {
    "win": dict(sys_platform="win32", platform_machine="AMD64", os_name="nt", platform_system="Windows",
                platforms=["win_amd64"], python="windows-x86_64-none"),
    "linux": dict(sys_platform="linux", platform_machine="x86_64", os_name="posix", platform_system="Linux",
                  platforms=["manylinux1_x86_64", "manylinux2010_x86_64", "manylinux2014_x86_64"]
                  + [f"manylinux_2_{m}_x86_64" for m in range(5, 40)],
                  python="linux-x86_64-gnu"),
    "macos": dict(sys_platform="darwin", platform_machine="arm64", os_name="posix", platform_system="Darwin",
                  # the native arm64 wheel before a universal2 one (half the size)
                  platforms=sorted(reversed(list(mac_platforms((15, 0), "arm64"))), key=lambda p: "universal2" in p),
                  python="macos-aarch64-none"),
}
EXTRA_WHEELS = ["pip", "setuptools"]     # uv venv --seed; build backend of Hertzon (pyproject.toml)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fetch(url: str, dest: Path, digest: str | None) -> None:
    """Downloads url to dest (kept when it is there with the right SHA-256)."""
    if dest.exists() and (digest is None or sha256(dest) == digest):
        return
    tmp = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(5):
        try:
            with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
                while block := r.read(1 << 20):
                    f.write(block)
            break
        except OSError:
            if attempt == 4:
                raise
    if digest is not None and sha256(tmp) != digest:
        tmp.unlink()
        raise SystemExit(f"SHA-256 of {url} does not match")
    tmp.replace(dest)


def marker_env(t: dict) -> dict:
    return dict(sys_platform=t["sys_platform"], platform_machine=t["platform_machine"], os_name=t["os_name"],
                platform_system=t["platform_system"], python_version="%d.%d" % PY,
                python_full_version="%d.%d.0" % PY, implementation_name="cpython",
                platform_python_implementation="CPython", platform_release="", platform_version="",
                implementation_version="%d.%d.0" % PY, extra="")


def requirements(target: dict, extras: list[str]) -> list[tuple[str, str]]:
    """(name, version or wheel URL) of every package `uv sync --frozen` installs on the target."""
    cmd = ["uv", "export", "--frozen", "--no-hashes", "--no-emit-project", "--format", "requirements-txt",
           "--directory", str(ROOT)] + [a for e in extras for a in ("--extra", e)]
    out = subprocess.run(cmd, check=True, capture_output=True, text=True).stdout
    env = marker_env(target)
    reqs = []
    for line in out.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        spec, _, marker = line.partition(" ; ")
        if marker and not Marker(marker).evaluate(env):
            continue
        if " @ " in spec:
            name, url = spec.split(" @ ", 1)
            reqs.append((canonicalize_name(name), url.strip()))
        else:
            name, version = spec.split("==")
            reqs.append((canonicalize_name(name), version.strip()))
    return reqs


def supported_tags(target: dict) -> list:
    return list(cpython_tags(PY, abis=["cp%d%d" % PY], platforms=target["platforms"])) + \
        list(compatible_tags(PY, "cp%d%d" % PY, platforms=target["platforms"]))


def best_wheel(wheels: list[dict], tags: list) -> dict | None:
    """The wheel uv would pick on the target: the one with the most preferred tag."""
    rank = {t: i for i, t in enumerate(tags)}
    best, best_rank = None, None
    for w in wheels:
        fname = w["url"].rsplit("/", 1)[-1]
        r = min((rank[t] for t in parse_wheel_filename(fname)[3] if t in rank), default=None)
        if r is not None and (best_rank is None or r < best_rank):
            best, best_rank = w, r
    return best


def collect_lock_wheels(target: dict, extras: list[str], dest: Path) -> list[str]:
    """Downloads the wheels and returns the pins name==version for requirements.txt."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    by_version: dict[tuple[str, str], dict] = {}
    by_url: dict[str, dict] = {}
    for p in lock["package"]:
        by_version[(canonicalize_name(p["name"]), p["version"])] = p
        for w in p.get("wheels", []):
            by_url[w["url"]] = w
        if "url" in p.get("source", {}) and "sdist" in p:
            by_url[p["source"]["url"]] = {"url": p["source"]["url"], "hash": p["sdist"].get("hash", ""), "sdist": True}
    tags = supported_tags(target)
    pins = []
    for name, ver in requirements(target, extras):
        if ver.startswith(("http://", "https://")) and by_url.get(ver, {}).get("sdist"):
            pins.append(f"{name}=={build_wheel(by_url[ver], dest)}")   # pure-Python source archive (hertzon-mom)
            continue
        if ver.startswith(("http://", "https://")):
            w = by_url.get(ver)
            if w is None:
                raise SystemExit(f"{name}: {ver} is not in uv.lock")
        else:
            p = by_version.get((name, ver))
            if p is None:
                raise SystemExit(f"{name} {ver} is not in uv.lock")
            w = best_wheel(p.get("wheels", []), tags)
            if w is None:
                raise SystemExit(f"{name} {ver} has no wheel for this platform in uv.lock")
        digest = w.get("hash", "").removeprefix("sha256:") or None
        fname = w["url"].rsplit("/", 1)[-1]
        fetch(w["url"], dest / fname, digest)
        pins.append(f"{name}=={parse_wheel_filename(fname)[1]}")
    return pins


def build_wheel(src: dict, dest: Path) -> str:
    """Builds the wheel of a pinned source archive of uv.lock into dest and returns its version.

    Only for pure-Python packages (one py3-none-any wheel serves every platform)."""
    with tempfile.TemporaryDirectory() as tmp:
        arc = Path(tmp) / "source.zip"
        fetch(src["url"], arc, src.get("hash", "").removeprefix("sha256:") or None)
        out = Path(tmp) / "dist"
        subprocess.run(["uv", "build", "--wheel", "--out-dir", str(out), str(arc)], check=True)
        wheels = list(out.glob("*.whl"))
        if len(wheels) != 1 or not wheels[0].name.endswith("-py3-none-any.whl"):
            raise SystemExit(f"{src['url']} did not build one pure-Python wheel: {[w.name for w in wheels]}")
        shutil.copy2(wheels[0], dest / wheels[0].name)
        return parse_wheel_filename(wheels[0].name)[1]


def pypi_wheel(name: str, tags: list, version: str | None = None) -> dict:
    """The newest (or the given) release of a PyPI package with a wheel for the target."""
    url = f"https://pypi.org/pypi/{name}/json" if version is None else f"https://pypi.org/pypi/{name}/{version}/json"
    with urllib.request.urlopen(url, timeout=60) as r:
        info = json.load(r)
    files = [f for f in info["urls"] if f["packagetype"] == "bdist_wheel" and not f.get("yanked")]
    w = best_wheel([{"url": f["url"], "hash": f["digests"]["sha256"]} for f in files], tags)
    if w is None:
        raise SystemExit(f"{name} {info['info']['version']} has no wheel for this platform")
    return w


def collect_python(target: dict, dest: Path) -> str:
    """Python 3.13 (the version uv installs online) as a uv download mirror: DEST/<release tag>/<file>."""
    key = f"cpython-{PY[0]}.{PY[1]}-{target['python']}"
    out = subprocess.run(["uv", "python", "list", key, "--all-platforms", "--only-downloads", "--output-format",
                          "json", "--no-config"], check=True, capture_output=True, text=True).stdout
    entries = [e for e in json.loads(out) if e.get("url") and e.get("variant", "default") in ("default", None)]
    if not entries:
        raise SystemExit(f"uv knows no download for {key}")
    # uv's default mirror (releases.astral.sh/github/...) has the files of the GitHub releases
    url = re.sub(r"^https://[^/]+/github/python-build-standalone/", "https://github.com/astral-sh/python-build-standalone/",
                 entries[0]["url"])
    m = re.search(r"/releases/download/([^/]+)/([^/]+)$", url)
    if not m:
        raise SystemExit(f"unexpected Python download URL {url}")
    tag, fname = m.group(1), urllib.parse.unquote(m.group(2))
    (dest / tag).mkdir(parents=True, exist_ok=True)
    # the SHA-256 that uv checks on installing (it knows it for every download)
    fetch(url, dest / tag / fname, entries[0].get("sha256"))
    return entries[0]["version"]


def collect_sparta(target: dict, dest: Path) -> str:
    """SPARTA's release wheel (the version hertzon.solver.sparta_setup installs online), its BLAS, its source
    code and licence (AGPL-3.0: whoever passes on the program also passes on its source)."""
    sys.path.insert(0, str(ROOT))
    from hertzon.solver import sparta_setup     # noqa: E402  (only constants, no GUI or solver)
    url = sparta_setup.requirement(target["sys_platform"], target["platform_machine"])
    if not url.endswith(".whl"):
        raise SystemExit(f"SPARTA has no wheel for this platform ({url})")
    fetch(url, dest / url.rsplit("/", 1)[-1], None)
    if target["sys_platform"] != "darwin":     # SPARTA's CPU solver loads its BLAS from scipy-openblas32
        w = pypi_wheel("scipy-openblas32", supported_tags(target))
        fetch(w["url"], dest / w["url"].rsplit("/", 1)[-1], w["hash"])
    v = sparta_setup.VERSION
    fetch(f"https://github.com/FennisRobert/SPARTA/archive/refs/tags/v{v}.tar.gz",
          dest / f"SPARTA-{v}-source.tar.gz", None)
    fetch(f"https://raw.githubusercontent.com/FennisRobert/SPARTA/v{v}/LICENSE", dest / "LICENSE-SPARTA.txt", None)
    return v


def write_licenses(dest: Path) -> list[str]:
    """THIRD_PARTY_LICENSES.txt: name, version, licence and project page of every wheel in the package, from
    the wheels' own metadata, and where to get the source code of each (GPL/LGPL/AGPL ask for that when a
    program is passed on). Returns the packages under a copyleft licence."""
    import zipfile
    from email import policy
    from email.parser import BytesParser
    rows, copyleft = [], []
    for w in sorted([*dest.glob("wheels/*.whl"), *dest.glob("sparta/*.whl")], key=lambda f: f.name.lower()):
        with zipfile.ZipFile(w) as z:
            meta = next(n for n in z.namelist() if n.endswith(".dist-info/METADATA"))
            msg = BytesParser(policy=policy.compat32).parsebytes(z.read(meta))
        lic = str(msg.get("License-Expression") or "").strip() or str(msg.get("License") or "").strip().split("\n")[0]
        classifiers = [str(c).split("::")[-1].strip() for c in msg.get_all("Classifier") or []
                       if str(c).startswith("License")]
        if len(lic) > 80 or not lic:
            lic = ", ".join(classifiers) or lic[:80] or "see the package"
        urls = [str(u).split(",", 1)[-1].strip() for u in msg.get_all("Project-URL") or []]
        home = str(msg.get("Home-page") or "").strip() or (urls[0] if urls else "")
        name = str(msg["Name"])
        if not home:
            home = f"https://pypi.org/project/{name}/"
        rows.append(f"{name} {msg['Version']}\n    licence: {lic}\n    source:  {home}")
        if "GPL" in lic.upper() or "GENERAL PUBLIC" in lic.upper():
            copyleft.append(name)
    head = (
        "Third-party software in this offline package\n"
        "============================================\n\n"
        "The folders wheels/ and sparta/ hold unchanged Python packages (wheels) as published by their authors\n"
        "on PyPI or GitHub, and python/ holds Python " + "%d.%d" % PY + " from python-build-standalone\n"
        "(https://github.com/astral-sh/python-build-standalone, Python Software Foundation License). Each package\n"
        "keeps its licence text in its .dist-info folder. The source code of every package is available from the\n"
        "project page below and from PyPI (https://pypi.org/project/<name>/). SPARTA's source code is included\n"
        "in sparta/. For the packages under the GPL, LGPL or AGPL the source code of the version shipped here is\n"
        "also available on request from the Hertzon project (https://github.com/c8501024/Hertzon/issues) for\n"
        "at least three years after this release.\n\n")
    (dest / "THIRD_PARTY_LICENSES.txt").write_text(head + "\n".join(rows) + "\n", encoding="utf-8")
    return copyleft


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("platform", choices=sorted(TARGETS))
    ap.add_argument("dest", type=Path)
    ap.add_argument("--extra", action="append", default=[], help="extra of pyproject.toml the setup installs")
    a = ap.parse_args()
    t = TARGETS[a.platform]
    for d in ("wheels", "python", "sparta"):
        (a.dest / d).mkdir(parents=True, exist_ok=True)
    pins = collect_lock_wheels(t, a.extra, a.dest / "wheels")
    (a.dest / "requirements.txt").write_text(
        "# the packages of uv.lock for this platform (packaging/offline_wheels.py)\n" + "\n".join(pins) + "\n",
        encoding="utf-8")
    for name in EXTRA_WHEELS:
        w = pypi_wheel(name, supported_tags(t))
        fetch(w["url"], a.dest / "wheels" / w["url"].rsplit("/", 1)[-1], w["hash"])
    py = collect_python(t, a.dest / "python")
    sp = collect_sparta(t, a.dest / "sparta")
    copyleft = write_licenses(a.dest)
    size = sum(f.stat().st_size for f in a.dest.rglob("*") if f.is_file())
    print(f"{a.platform}: {len(pins)} wheels from uv.lock + {', '.join(EXTRA_WHEELS)}, Python {py}, SPARTA {sp}, "
          f"{size / 1e6:.0f} MB in {a.dest}; copyleft: {', '.join(copyleft)}")


if __name__ == "__main__":
    main()
