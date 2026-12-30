"""Hertzon's own copy of Ollama (MIT) and the open-weight models it runs.

Everything lies in ~/.hertzon/ai/local (program, models, log), apart from an Ollama the user may have installed:
"Remove" deletes that folder and nothing else is left. The program comes from Ollama's release page on GitHub in one
fixed version whose SHA-256 is checked, the model from Ollama's library (Ollama checks its parts itself) or, where the library
has no version that fits, as one file of a fixed revision on Hugging Face, whose SHA-256 is checked too. The server
listens on 127.0.0.1 on a free port, with Ollama's cloud functions off. No Qt here: the agent process uses it too.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

GB = 1e9
OLLAMA_VERSION = "0.40.26"
OLLAMA_URL = f"https://github.com/ollama/ollama/releases/download/v{OLLAMA_VERSION}/"
# (system, machine) -> file, SHA-256 (sha256sum.txt of the release), download size in bytes
OLLAMA_FILES = {
    ("darwin", "arm64"): ("ollama-darwin.tgz",
                          "9398294c675959cbe0e01aa87682dc01efd36a38d307eaa7ce1ba4bae040ab3c", 199_141_603),
    ("windows", "amd64"): ("ollama-windows-amd64.zip",
                           "29af00634c3e9122d0c48bc4973b96b5a1fd62ce359b0a25043c36c522bfc891", 1_812_044_673),
    ("linux", "amd64"): ("ollama-linux-amd64.tar.zst",
                         "af4d3fd9162092b20626fcf1c28903d45fffe4b32a58a10343121467122a802d", 1_757_318_934),
}


@dataclass(frozen=True)
class Gguf:
    """A model file outside Ollama's library, and how Ollama's own version of the model reads and writes messages."""
    url: str
    sha: str
    size: int                # bytes
    form: str                # Ollama's built-in renderer and parser of the messages (thinking, tool calls)
    parameters: dict


@dataclass(frozen=True)
class Model:
    tag: str                 # name in Ollama's library
    title: str
    download: float          # bytes
    min_ram: float           # GB of memory of a computer it is offered for
    context: int             # tokens kept in memory for the conversation
    licence: str
    note: str
    think: str | None = None      # thinking effort (a name the model knows), None = the model's default
    vision: bool = True
    gguf: Gguf | None = None      # None = from Ollama's library
    choice: bool = False          # only a further choice, never the recommendation


# best first: recommend() takes the first one that fits
MODELS = (
    Model("qwen4:35b-a3b", "Qwen4 35B-A3B", 37e9, 48, 65536, "Apache 2.0",
          "Fast, reads long inputs quickly. For computers with 48 GB of memory or more.", "low"),
    # Ollama's library has it from 53 GB up: too large for 64 GB of memory
    Model("mistral-5-nano:95b-a7b-iq3_xxs", "Mistral 5 Nano 95B-A7B (3 bit)", 41.4e9, 64, 65536,
          "modified MIT (not for companies with over $1 billion revenue)",
          "Larger than Qwen4 but strongly compressed, not yet compared in Hertzon. Fills most of 64 GB of memory.", "low", vision=False, choice=True, gguf=Gguf(
              "https://huggingface.co/unsloth/NemoChonk-Nano-95B-A7B-Preview-GGUF/resolve/"
              "230bd63684ec5070de38c6feecec8ce2767de429/NemoChonk-Nano-95B-A7B-Preview-UD-IQ3_XXS.gguf",
              "188ff74867fc4e4658269c961164232537bb8a7bc1666b6d91a780c1a5861e29", 41_400_149_536, "nemochonk",
              {"temperature": 1, "top_p": 1, "min_p": 0.005})),
    Model("muse-glimmer-1.5:30b", "Muse Glimmer 1.5 30B", 19e9, 32, 32768, "Apache 2.0",
          "Strong at working in steps with tools, but slower. For 32 GB of memory or more.", "low"),
    Model("qwen3.5:9b", "Qwen3.5 9B", 6.6e9, 16, 32768, "Apache 2.0",
          "Small: for simple tasks on computers with 16 to 24 GB of memory. Check its work closely."),
)


class LocalAiError(Exception):
    """A message for the user."""


class Cancelled(Exception):
    """The user stopped the setup."""


def model(tag: str) -> Model | None:
    return next((m for m in MODELS if m.tag == tag), None)


# ---- this computer ----------------------------------------------------------------------------------------------
def total_ram() -> float:
    """Installed memory in GB (as sold: 2^30 bytes), 0 if unknown."""
    try:
        import psutil
        return psutil.virtual_memory().total / 2 ** 30
    except Exception:  # noqa: BLE001
        return 0.0


def fits(m: Model, ram: float) -> bool:
    return ram >= 0.92 * m.min_ram          # a "32 GB" computer reports a little less


def recommend(ram: float) -> Model | None:
    return next((m for m in MODELS if fits(m, ram) and not m.choice), None)


def system() -> tuple[str, str]:
    mach = platform.machine().lower()
    return platform.system().lower(), {"x86_64": "amd64", "aarch64": "arm64"}.get(mach, mach)


def supported() -> bool:
    return system() in OLLAMA_FILES


# ---- places -----------------------------------------------------------------------------------------------------
def home() -> Path:
    return Path(os.environ.get("HERTZON_HOME") or (Path.home() / ".hertzon")) / "ai" / "local"


def program_dir() -> Path:
    return home() / f"ollama-{OLLAMA_VERSION}"


def program() -> Path | None:
    d = program_dir()
    for p in (d / "ollama.exe", d / "ollama", d / "bin" / "ollama"):
        if p.is_file():
            return p
    return None


def _state_file() -> Path:
    return home() / "ready.json"


def ready() -> list[str]:
    """Tags of the models that are downloaded and passed the check, the one set up last first."""
    if program() is None:
        return []
    try:
        tags = json.loads(_state_file().read_text(encoding="utf-8")).get("models") or []
    except (OSError, ValueError, AttributeError):
        return []
    return [t for t in tags if model(t) is not None]


def _mark_ready(tag: str) -> None:
    tags = [tag] + [t for t in ready() if t != tag]
    _write(_state_file(), {"models": tags})


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


# ---- the program ------------------------------------------------------------------------------------------------
Progress = Callable[[str, float, float], None]       # text, bytes done, bytes in all (0: unknown)


def install_program(progress: Progress, cancelled: Callable[[], bool]) -> None:
    if program() is not None:
        return
    key = system()
    if key not in OLLAMA_FILES:
        raise LocalAiError("Local AI runs on Macs with Apple Silicon and on 64-bit Windows and Linux (Intel/AMD).")
    name, sha, size = OLLAMA_FILES[key]
    if name.endswith(".zst"):
        _zstd()                                      # missing: say so before the download, not after it
    home().mkdir(parents=True, exist_ok=True)
    part = home() / (name + ".part")
    try:
        h, done = hashlib.sha256(), 0
        try:
            with urllib.request.urlopen(OLLAMA_URL + name, timeout=60) as r, open(part, "wb") as f:
                while chunk := r.read(1 << 20):
                    if cancelled():
                        raise Cancelled
                    f.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    progress("Downloading Ollama", done, size)
        except (urllib.error.URLError, OSError) as e:
            raise LocalAiError(f"Ollama could not be downloaded: {e}") from None
        if h.hexdigest() != sha:
            raise LocalAiError("The downloaded Ollama is damaged (wrong checksum). Please try again.")
        progress("Unpacking Ollama", 0, 0)
        tmp = home() / "unpack"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(exist_ok=True)
        _unpack(part, name, tmp, cancelled)
        shutil.rmtree(program_dir(), ignore_errors=True)
        _rename(tmp, program_dir())
        if program() is None:
            raise LocalAiError("The Ollama package does not have the expected content.")
        for old in home().glob("ollama-*"):          # earlier versions
            if old.is_dir() and old != program_dir():
                shutil.rmtree(old, ignore_errors=True)
    finally:
        part.unlink(missing_ok=True)


def _zstd() -> str:
    zstd = shutil.which("zstd")
    if not zstd:
        raise LocalAiError("Unpacking Ollama needs the program zstd. Install it (e.g. sudo apt install zstd) "
                           "and try again.")
    return zstd


def _rename(folder: Path, to: Path, seconds: float = 60 if os.name == "nt" else 0) -> None:
    """On Windows a virus scanner may still read the files that were just written: try for a minute."""
    end = time.monotonic() + seconds
    while True:
        try:
            os.replace(folder, to)
            return
        except PermissionError:
            if time.monotonic() >= end:
                raise
            time.sleep(0.5)


def _unpack(archive: Path, name: str, to: Path, cancelled: Callable[[], bool] = lambda: False) -> None:
    def untar(t: tarfile.TarFile) -> None:
        for member in t:
            if cancelled():
                raise Cancelled
            t.extract(member, to, filter="data")

    if name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for member in z.infolist():
                if cancelled():
                    raise Cancelled
                z.extract(member, to)
    elif name.endswith(".tgz"):
        with tarfile.open(archive, "r:gz") as t:
            untar(t)
    else:                                            # .tar.zst: Python before 3.14 cannot read it
        p = subprocess.Popen([_zstd(), "-dc", str(archive)], stdout=subprocess.PIPE)
        try:
            with tarfile.open(fileobj=p.stdout, mode="r|") as t:
                untar(t)
        finally:
            p.stdout.close()                         # a stop ends zstd as well
            code = p.wait()
        if code != 0:
            raise LocalAiError("Ollama could not be unpacked.")


# ---- the server -------------------------------------------------------------------------------------------------
def _server_file() -> Path:
    return home() / "server.json"


def _server_info() -> dict:
    try:
        d = json.loads(_server_file().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def request(url: str, path: str, body: dict | None = None, timeout: float = 10, method: str | None = None):
    """Open a request to the model server; never through a proxy, it is on this computer."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url + path, data=data, headers={"Content-Type": "application/json"}, method=method)
    return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout)


def _is_ours(pid: int) -> bool:
    """The process is a server from Hertzon's folder (a process id may belong to another program by now)."""
    try:
        import psutil
        return Path(psutil.Process(pid).exe()).resolve().is_relative_to(home().resolve())
    except Exception:  # noqa: BLE001
        return False


def running() -> str | None:
    """The address of the running model server, None if there is none."""
    d = _server_info()
    if not d.get("port") or not _is_ours(int(d.get("pid") or 0)):
        return None
    url = f"http://127.0.0.1:{int(d['port'])}"
    try:
        with request(url, "/api/version", timeout=3) as r:
            return url if json.load(r).get("version") else None
    except (OSError, ValueError):
        return None


def start(owner: int = 0) -> str:
    """The address of the model server; started if it does not run. owner: the Hertzon window that ends it."""
    url = running()
    if url:
        return url
    exe = program()
    if exe is None:
        raise LocalAiError("Local AI is not set up yet.")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith("OLLAMA_")}
    env.update(OLLAMA_HOST=f"127.0.0.1:{port}", OLLAMA_MODELS=str(home() / "models"), OLLAMA_NO_CLOUD="1",
               OLLAMA_MAX_LOADED_MODELS="1", OLLAMA_NUM_PARALLEL="1", OLLAMA_FLASH_ATTENTION="1",
               OLLAMA_KV_CACHE_TYPE="q8_0")
    log = open(home() / "server.log", "wb")
    kw = {"creationflags": 0x08000000} if os.name == "nt" else {"start_new_session": True}
    p = subprocess.Popen([str(exe), "serve"], env=env, stdin=subprocess.DEVNULL, stdout=log,
                         stderr=subprocess.STDOUT, cwd=str(home()), **kw)
    log.close()
    _write(_server_file(), {"pid": p.pid, "port": port, "owner": owner})
    end = time.monotonic() + 60
    while time.monotonic() < end:
        if p.poll() is not None:
            raise LocalAiError(f"The model server ended at once; see {home() / 'server.log'}.")
        url = running()
        if url:
            return url
        time.sleep(0.25)
    p.kill()
    raise LocalAiError(f"The model server did not start; see {home() / 'server.log'}.")


def stop(owner: int | None = None) -> None:
    """End the model server (owner: only if this window started it; another window starts it again when needed)."""
    d = _server_info()
    pid = int(d.get("pid") or 0)
    if not pid or (owner is not None and d.get("owner") != owner):
        return
    if _is_ours(pid):
        try:
            import psutil
            p = psutil.Process(pid)
            procs = [p, *p.children(recursive=True)]      # the server runs each model in a child process
            for q in procs:
                q.terminate()
            _, alive = psutil.wait_procs(procs, timeout=5)
            for q in alive:
                q.kill()
        except Exception:  # noqa: BLE001
            pass
    _server_file().unlink(missing_ok=True)


def unload() -> bool:
    """Give the memory of the loaded model back (before an analysis on this computer); it is loaded again with the
    next message. True if a model was loaded."""
    if not _server_file().exists():
        return False
    url = running()
    if not url:
        return False
    try:
        with request(url, "/api/ps", timeout=5) as r:
            loaded = [m["model"] for m in json.load(r).get("models") or []]
        for tag in loaded:
            with request(url, "/api/generate", {"model": tag, "keep_alive": 0}, timeout=10) as r:
                r.read()
        return bool(loaded)
    except (OSError, ValueError, KeyError):
        return False


def loaded(url: str, tag: str, timeout: float = 5) -> bool:
    """The model is in memory. While it is being loaded the server does not list it, or does not answer (macOS)."""
    with request(url, "/api/ps", timeout=timeout) as r:
        return any(tag in (m.get("model"), m.get("name")) for m in json.load(r).get("models") or [])


def model_size(url: str, tag: str) -> float:
    """Bytes of the files of a model, 0 if unknown."""
    with request(url, "/api/tags", timeout=5) as r:
        return next((float(m.get("size") or 0) for m in json.load(r).get("models") or []
                     if tag in (m.get("model"), m.get("name"))), 0.0)


def model_memory() -> float:
    """Bytes of main memory the process of the model holds, 0 if unknown. The server reports no progress while it
    loads a model, but this grows with what has been read. The memory of a graphics card is not in it."""
    try:
        import psutil
        return float(sum(p.memory_info().rss for p in
                         psutil.Process(int(_server_info().get("pid") or 0)).children(recursive=True)))
    except Exception:  # noqa: BLE001  (no such process (any more), no access)
        return 0.0


# ---- the model --------------------------------------------------------------------------------------------------
def adopt(tag: str) -> float:
    """Take over the files of the same model from an Ollama the user installed, as hard links: no second download, no
    more disk space, and either copy can be deleted without the other. Returns the bytes found; pull() checks them
    against the library and loads what is missing."""
    src = Path(os.environ.get("OLLAMA_MODELS") or (Path.home() / ".ollama" / "models"))
    name, _, version = tag.partition(":")
    to = home() / "models" / "blobs"
    size = 0.0
    seen = set()
    for v in (version, "latest"):
        try:
            d = json.loads((src / "manifests" / "registry.ollama.ai" / "library" / name / v).read_text("utf-8"))
            digests = [x["digest"] for x in [d["config"], *d["layers"]]]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        for digest in digests:
            blob = str(digest).replace(":", "-")
            if blob in seen or not re.fullmatch(r"sha256-[0-9a-f]{64}", blob):
                continue
            seen.add(blob)
            try:
                to.mkdir(parents=True, exist_ok=True)
                if not (to / blob).exists():
                    os.link(src / "blobs" / blob, to / blob)      # fails on another disk: then it is downloaded
                size += (to / blob).stat().st_size
            except OSError:
                continue
    return size


def _partial(g: Gguf) -> Path:
    return home() / "download" / f"{g.sha}.part"           # not under models: a server that starts tidies up there


def fetch(g: Gguf, progress: Progress, cancelled: Callable[[], bool], pause: float = 3) -> Path:
    """Download a model file; it goes on where a stopped or broken download was. The checked file."""
    part = _partial(g)
    part.parent.mkdir(parents=True, exist_ok=True)
    h, done = hashlib.sha256(), 0

    def step(text: str) -> None:
        if cancelled():
            raise Cancelled
        progress(text, done, g.size)

    with open(part, "a+b") as f:
        f.seek(0)
        while chunk := f.read(1 << 22):
            h.update(chunk)
            done += len(chunk)
            step("Checking what is already downloaded")
        failed = 0
        while done < g.size:
            before = done
            try:
                req = urllib.request.Request(g.url, headers={"Range": f"bytes={done}-", "User-Agent": "Hertzon"})
                with urllib.request.urlopen(req, timeout=60) as r:
                    if done and r.status != 206:           # the whole file again
                        f.truncate(0)
                        h, done, before = hashlib.sha256(), 0, 0
                    while chunk := r.read(1 << 20):
                        f.write(chunk)
                        h.update(chunk)
                        done += len(chunk)
                        step("Downloading the model")
                error = "the connection ended early"
            except (OSError, http.client.HTTPException) as e:
                error = str(e) or type(e).__name__
                if isinstance(e, urllib.error.HTTPError) and e.code in (401, 403, 404, 410):
                    failed = 99                            # trying again does not help
            if done >= g.size:
                break
            failed = failed + 1 if done == before else 0
            if failed > 5:
                raise LocalAiError(f"The model could not be downloaded: {error}. Try again: the download goes on where "
                                   "it stopped.")
            for _ in range(int(10 * pause)):
                step("Downloading the model")
                time.sleep(0.1)
    if done != g.size or h.hexdigest() != g.sha:
        part.unlink(missing_ok=True)
        raise LocalAiError("The downloaded model is damaged (wrong checksum). Please try again.")
    return part


def load_file(url: str, tag: str, g: Gguf, progress: Progress, cancelled: Callable[[], bool]) -> None:
    """Give Ollama a model file, with the message format of its own version of the model."""
    blob = home() / "models" / "blobs" / f"sha256-{g.sha}"
    try:
        with request(url, "/api/tags") as r:
            if tag in [m.get("model") for m in json.load(r).get("models") or []] and blob.is_file():
                return
    except (OSError, ValueError):
        pass
    if not (blob.is_file() and blob.stat().st_size == g.size):
        part = fetch(g, progress, cancelled)
        blob.parent.mkdir(parents=True, exist_ok=True)
        _rename(part, blob)
    progress("Preparing the model", 0, 0)
    try:
        with request(url, "/api/create", {"model": tag, "files": {"model.gguf": f"sha256:{g.sha}"}, "renderer": g.form,
                                          "parser": g.form, "parameters": g.parameters, "stream": False},
                     timeout=900) as r:
            d = json.load(r)
    except urllib.error.HTTPError as e:
        raise LocalAiError(f"Ollama cannot use the model: {error_text(e)}") from None
    except (OSError, ValueError) as e:
        raise LocalAiError(f"Ollama cannot use the model: {e}") from None
    if d.get("status") != "success":
        raise LocalAiError(f"Ollama cannot use the model: {d.get('error') or d.get('status')}")


def pull(url: str, tag: str, progress: Progress, cancelled: Callable[[], bool]) -> None:
    """Download a model. A stopped download goes on where it was the next time."""
    size = model(tag).download if model(tag) else 0
    parts: dict[str, tuple[float, float]] = {}
    try:
        with request(url, "/api/pull", {"model": tag, "stream": True}, timeout=600) as r:
            for line in r:
                if cancelled():
                    raise Cancelled
                d = json.loads(line)
                if d.get("error"):
                    raise LocalAiError(f"The model could not be downloaded: {d['error']}")
                if d.get("digest") and d.get("total"):
                    parts[d["digest"]] = (float(d.get("completed") or 0), float(d["total"]))
                    done = sum(a for a, _ in parts.values())
                    progress("Downloading the model", done, max(size, sum(b for _, b in parts.values())))
                elif d.get("status") == "success":
                    return
                elif d.get("status"):
                    progress("Checking the model" if "verify" in d["status"] else "Downloading the model", 0, 0)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise LocalAiError(f"The model could not be downloaded: {e}. Try again: the download goes on where it "
                           "stopped.") from None
    raise LocalAiError("The download of the model ended early. Try again: it goes on where it stopped.")


CHECK_TOOL = {"type": "function", "function": {
    "name": "set_frequency", "description": "Set the solution frequency of the setup.",
    "parameters": {"type": "object", "properties": {"GHz": {"type": "number"}}, "required": ["GHz"]}}}


def check(url: str, tag: str) -> float:
    """Load the model and let it call a tool, the one thing it must be able to do here. Tokens per second."""
    m = model(tag)
    options = {"num_ctx": m.context if m else 32768}
    think = {"think": m.think} if m and m.gguf and m.think else {}

    def ask(body: dict) -> dict:
        body = {"model": tag, "stream": False, "keep_alive": "10m", **think, **body}
        try:
            with request(url, "/api/chat", body, timeout=900) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            raise LocalAiError(f"The model does not run on this computer: {error_text(e)}") from None
        except (OSError, ValueError) as e:
            raise LocalAiError(f"The model does not run on this computer: {e}") from None

    d = ask({"tools": [CHECK_TOOL], "options": options,
             "messages": [{"role": "user", "content": "Set the solution frequency to 2.45 GHz with the tool."}]})
    calls = (d.get("message") or {}).get("tool_calls") or []
    if not any((c.get("function") or {}).get("name") == "set_frequency" for c in calls):
        raise LocalAiError("The model answered, but did not use the tool it was given. Please try the setup again.")
    # the speed from a longer answer of the warm model: the few words after loading are far too slow
    e = ask({"options": {**options, "num_predict": 120},
             "messages": [{"role": "user", "content": "Explain in ten sentences how a patch antenna works."}]})
    return float(e.get("eval_count") or 0) / max(1e-9, float(e.get("eval_duration") or 0) / 1e9)


def error_text(e: urllib.error.HTTPError) -> str:
    try:
        return str(json.loads(e.read()).get("error") or e)
    except (OSError, ValueError, AttributeError):
        return str(e)


def space_needed(m: Model) -> float:
    """Free disk space (bytes) the setup needs: the packed and the unpacked program and the model."""
    size = 0.0
    if program() is None and system() in OLLAMA_FILES:
        size = 4.0 * OLLAMA_FILES[system()][2]
    return size + 1.05 * m.download


def setup(tag: str, progress: Progress, cancelled: Callable[[], bool] = lambda: False, owner: int = 0) -> float:
    """Everything from nothing to a working model. Returns its speed in tokens per second."""
    m = model(tag)
    if m is None:
        raise LocalAiError(f"Unknown model {tag}")
    home().mkdir(parents=True, exist_ok=True)
    if tag not in ready():
        have = sum(f.stat().st_size for f in (home() / "models").rglob("*-partial") if f.is_file()) + adopt(tag)
        if m.gguf and _partial(m.gguf).is_file():
            have += _partial(m.gguf).stat().st_size
        free, need = shutil.disk_usage(home()).free + have, space_needed(m)
        if free < need:
            raise LocalAiError(f"Not enough disk space: {need / GB:.0f} GB are needed, {free / GB:.0f} GB are free.")
    install_program(progress, cancelled)
    if cancelled():
        raise Cancelled
    progress("Starting the model server", 0, 0)
    url = start(owner)
    if tag not in ready():
        adopt(tag)                       # again: a server that starts deletes files no model uses yet
    if m.gguf:
        load_file(url, tag, m.gguf, progress, cancelled)
    else:
        pull(url, tag, progress, cancelled)
    progress("Loading and testing the model", 0, 0)
    speed = check(url, tag)
    if cancelled():
        raise Cancelled
    _mark_ready(tag)
    return speed


def remove() -> None:
    """Delete the program and all models."""
    stop()
    shutil.rmtree(home(), ignore_errors=True)


def disk_used() -> float:
    return float(sum(f.stat().st_size for f in home().rglob("*") if f.is_file() and not f.is_symlink())) \
        if home().is_dir() else 0.0


if __name__ == "__main__":          # python -m hertzon.localai.runtime TAG: the setup without the window
    from ..net import use_os_certificates
    use_os_certificates()
    print(setup(sys.argv[1], lambda t, a, b: print(f"\r{t} {a / GB:.2f}/{b / GB:.2f} GB   ", end="", flush=True)),
          "tokens/s")
