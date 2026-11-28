"""Run Hertzon Bench on Hetzner Cloud servers and submit the results to the site.

Run with the Python of an installed Hertzon on a computer where Hertzon has the Hetzner API token
(Tools > Options > Remote > Cloud); the token is read from Hertzon's key store and never printed.

    python hetzner_bench.py ccx23 ccx33 ccx43 ccx53 [--version 0.4.11] [--location fsn1] [--no-submit]

Every server type gets its own server (all in parallel), with plain Ubuntu: the Linux package of the release
is installed, the benchmark runs like in the window (full benchmark, single- to multi-core, workstation tests
from 32 GB), the result is submitted under the name "Hetzner <TYPE>" and the server is deleted, also on an
error or Ctrl+C. Logs and suite.json land in hetzner-bench/<type>/.
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from PySide6.QtCore import QSettings

from hertzon.remote import keystore
from hertzon.remote.cloud import tool
from hertzon.remote.cloud.hetzner import LABEL, Hetzner

IMAGE = "ubuntu-24.04"
LIMIT_H = 4.0                      # a server is deleted after this many hours, whatever happens
OUT = Path("hetzner-bench")

REMOTE = r"""
set -e
export DEBIAN_FRONTEND=noninteractive QT_QPA_PLATFORM=offscreen
apt-get update -q >/dev/null
apt-get install -yq python3-venv curl libglu1-mesa libgl1 libegl1 libxrender1 libxcursor1 libxft2 \
    libxinerama1 libxkbcommon0 libfontconfig1 libdbus-1-3 >/dev/null
cd /root
curl -fsSL -o h.tgz "https://github.com/c8501024/Hertzon/releases/download/v{ver}/Hertzon-{ver}-linux.tar.gz"
mkdir -p pkg && tar xzf h.tgz -C pkg
cd "$(dirname "$(find /root/pkg -name install.sh | head -1)")"
HERTZON_SPARTA=0 bash ./install.sh </dev/null >/root/install.log 2>&1 || {{ tail -30 /root/install.log; exit 1; }}
PY=/root/.local/share/hertzon/.venv/bin/python
cd /root
$PY -m hertzon.solver.suite /root/out --scaling {large} || true
cat /root/out/suite.json > /root/suite.json
$PY - <<'EOF'
import json
from hertzon.solver import bench_submit, sysinfo
r = json.load(open("/root/out/suite.json"))
print("BENCH score", r.get("score"), "complete", r.get("complete"))
why = bench_submit.can_submit(r)
if why:
    print("BENCH not submitted:", why)
elif {submit}:
    try:
        print("BENCH submitted", json.dumps(bench_submit.submit(bench_submit.payload(r, sysinfo.collect(), "{name}"))))
    except Exception as ex:
        print("BENCH submit failed:", ex)
EOF
"""


def ssh_base(key: Path, ip: str) -> list[str]:
    return [tool("ssh"), "-i", str(key), "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=" + os.devnull,
            "-o", "ServerAliveInterval=30", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", f"root@{ip}"]


def run_type(api: Hetzner, stype: str, key: Path, key_id: int, ver: str, location: str, submit: bool,
             mem_gb: float) -> None:
    out = OUT / stype
    out.mkdir(parents=True, exist_ok=True)
    log = (out / "run.log").open("w", encoding="utf-8")

    def say(msg: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} [{stype}] {msg}"
        print(line, flush=True)
        log.write(line + "\n")
        log.flush()

    sid = None
    try:
        body = {"name": f"hertzon-bench-{stype}-{int(time.time())}", "server_type": stype, "location": location,
                "image": IMAGE, "ssh_keys": [key_id], "start_after_create": True,
                "labels": {LABEL: "1", "hertzon-bench": "1"},
                "public_net": {"enable_ipv4": True, "enable_ipv6": True}}
        srv = api._call("POST", "/servers", body)["server"]
        sid = srv["id"]
        say(f"server {sid} created")
        ip = ""
        for _ in range(120):
            s = api.get(sid) or {}
            if s.get("status") == "running" and s.get("ip"):
                ip = s["ip"]
                break
            time.sleep(5)
        if not ip:
            raise RuntimeError("server did not start")
        for _ in range(60):
            if subprocess.run(ssh_base(key, ip) + ["true"], capture_output=True).returncode == 0:
                break
            time.sleep(5)
        say(f"reachable at {ip}, installing Hertzon {ver} and running the benchmark")
        large = "" if mem_gb >= 32 else "--no-large"
        script = REMOTE.format(ver=ver, large=large, submit=bool(submit), name=f"Hetzner {stype.upper()}")
        p = subprocess.Popen(ssh_base(key, ip) + ["bash -s"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
        p.stdin.write(script)
        p.stdin.close()
        deadline = time.time() + LIMIT_H * 3600
        for line in p.stdout:
            line = line.rstrip()
            log.write(line + "\n")
            log.flush()
            if line.startswith("BENCH") or "error" in line.lower():
                say(line)
            if time.time() > deadline:
                say("time limit reached")
                p.kill()
                break
        p.wait()
        r = subprocess.run(ssh_base(key, ip) + ["cat /root/suite.json"], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            (out / "suite.json").write_text(r.stdout, encoding="utf-8")
            say("suite.json saved")
    except Exception as ex:  # noqa: BLE001
        say(f"ERROR {type(ex).__name__}: {ex}")
    finally:
        if sid:
            api.delete(sid)
            say(f"server {sid} deleted")
        log.close()


def main() -> int:
    args = sys.argv[1:]
    ver, location, submit = "0.4.11", "fsn1", "--no-submit" not in args
    for k in ("--version", "--location"):
        if k in args:
            i = args.index(k)
            if k == "--version":
                ver = args[i + 1]
            else:
                location = args[i + 1]
            del args[i:i + 2]
    types = [a.lower() for a in args if not a.startswith("--")]
    if not types:
        print(__doc__)
        return 2
    token = keystore.get(QSettings("Hertzon", "Hertzon"), "cloud/hetzner_token")
    if not token:
        print("No Hetzner API token in Hertzon (Tools > Options > Remote > Cloud)")
        return 1
    api = Hetzner(token)
    catalogue = {t["name"]: t for t in api._call("GET", "/server_types?per_page=50")["server_types"]}
    for t in types:
        if t not in catalogue:
            print(f"Unknown server type {t}")
            return 2
    tmp = Path(tempfile.mkdtemp(prefix="hzbench"))
    key = tmp / "id_ed25519"
    subprocess.run([tool("ssh-keygen"), "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    key_id = api.ssh_key((tmp / "id_ed25519.pub").read_text().strip(), "bench")
    threads = [threading.Thread(target=run_type, args=(api, t, key, key_id, ver, location, submit,
                                                       float(catalogue[t].get("memory", 0))))
               for t in types]
    try:
        for th in threads:
            th.start()
            time.sleep(2)
        for th in threads:
            th.join()
    finally:
        # nothing of this run may be left behind
        for s in api._call("GET", "/servers?label_selector=hertzon-bench&per_page=50").get("servers", []):
            api.delete(s["id"])
            print(f"cleanup: server {s['id']} deleted")
        try:
            api._call("DELETE", f"/ssh_keys/{key_id}")
        except Exception:  # noqa: BLE001
            pass
    for t in types:
        f = OUT / t / "suite.json"
        if f.exists():
            r = json.loads(f.read_text(encoding="utf-8"))
            parts = {k: v.get("score") for k, v in (r.get("parts") or {}).items()}
            print(f"{t}: score {r.get('score')} parts {parts} cores {r.get('cores')}")
        else:
            print(f"{t}: no result")
    return 0


if __name__ == "__main__":
    sys.exit(main())
