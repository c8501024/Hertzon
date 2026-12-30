import json, os, subprocess, sys, tempfile, threading, time
from pathlib import Path
os.environ["HERTZON_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dataclasses, psutil
from hertzon.localai import agent, runtime as r
from hertzon.net import use_os_certificates
use_os_certificates()
T = sys.argv[1]
r.MODELS = (r.Model(T, T, 3e9, 0, 32768, "", ""),)
print("setup", r.setup(T, lambda *a: None), flush=True)
u = r.running()
for cold in (0, 1):
    r.unload(); time.sleep(3)
    if cold:
        print("purge", subprocess.run(["sudo", "purge"]).returncode)
    t0, first, told = time.time(), [], []
    p = agent.Progress(lambda e: told.append((round(time.time() - t0, 1), e["state"], round(e.get("done", 0) / 1e9, 2), round(e.get("total", 0) / 1e9, 2))), T)
    def go():
        b = {"model": T, "stream": True, "options": {"num_ctx": 32768, "num_predict": 5}, "messages": [{"role": "user", "content": "Hi " * 800}]}
        with r.request(u, "/api/chat", b, timeout=600) as f:
            for _ in f:
                first.append(round(time.time() - t0, 2)); break
    threading.Thread(target=go).start()
    n = 0
    while not first and time.time() - t0 < 120:
        t = time.time() - t0
        try:
            ps = json.load(r.request(u, "/api/ps", timeout=30))["models"]
        except Exception as e:
            ps = repr(e)
        t2 = time.time() - t0
        kids = []
        for c in psutil.Process(r._server_info()["pid"]).children(recursive=True):
            try:
                kids.append((c.name(), round(c.memory_info().rss / 1e9, 2), " ".join(c.cmdline())[:400 if n == 3 else 0]))
            except Exception as e:
                kids.append(repr(e))
        if n < 40 or n % 10 == 0:
            print(round(t, 2), "ps took", round(t2 - t, 2), json.dumps(ps)[:300], kids, flush=True)
        n += 1; time.sleep(.2)
    p.end()
    print("FIRST", first, "TOLD", told, flush=True)
print("\n".join(l[:240] for l in open(r.home() / "server.log", errors="replace") if any(k in l for k in ("load", "runner", "started", "mmap", "buffer", "waiting")))[-7000:])
r.stop()
