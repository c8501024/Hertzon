import json,sys,time,types,pathlib
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from hertzon.localai import runtime as r
T=time.time(); say=lambda *a: print(f"[{time.time()-T:6.0f}]",*a,flush=True)
m=next(x for x in r.MODELS if x.gguf); last=[0]
def prog(t,a,b):
    if time.time()-last[0]>20: last[0]=time.time(); say(t,round(a/1e9,1),round(b/1e9,1))
r.install_program(prog,lambda:False); url=r.start()
r.load_file(url,m.tag,m.gguf,prog,lambda:False); say("created")
with r.request(url,"/api/show",{"model":m.tag}) as f: d=json.load(f)
say({k:d.get(k) for k in ("capabilities","details","parameters")}); say({k:v for k,v in d["model_info"].items() if not isinstance(v,(list,type(None)))})
def log():
    print(*[l for l in open(r.home()/"server.log",errors="replace").read().splitlines() if any(k in l for k in ("KV","kv","compute buffer","error","ERROR","WARN","buffer size","n_ctx","memory"))][-60:],sep="\n",flush=True)
def ask(body,ctx):
    b={"model":m.tag,"stream":True,"think":"low","keep_alive":"60m","options":{"num_ctx":ctx,"use_mmap":True},**body}
    out={"content":"","thinking":"","tool_calls":[]}
    t0=time.time()
    try:
        with r.request(url,"/api/chat",b,timeout=5400) as f:
            for l in f:
                x=json.loads(l); q=x.get("message",{})
                if x.get("error"): say("ERR",x); break
                out["content"]+=q.get("content") or ""; out["thinking"]+=q.get("thinking") or ""; out["tool_calls"]+=q.get("tool_calls") or []
                if x.get("done"): say({k:x.get(k) for k in ("prompt_eval_count","eval_count","done_reason")})
    except Exception as e: say("EXC",repr(e), getattr(e,"read",lambda:b"")()[:600])
    say(round(time.time()-t0),"s",json.dumps(out,ensure_ascii=False)[:1500]); return out
u={"role":"user","content":"Set the solution frequency to 2.45 GHz with the tool."}
a=ask({"tools":[r.CHECK_TOOL],"messages":[u]},32768); log()
ok=any(c["function"]["name"]=="set_frequency" for c in a["tool_calls"])
if ok:   # the round trip of the agent: call, answer of the tool, end
    b=ask({"tools":[r.CHECK_TOOL],"messages":[u,{"role":"assistant","content":"","thinking":a["thinking"],"tool_calls":a["tool_calls"]},{"role":"tool","tool_name":"set_frequency","content":"{\"ok\": true, \"GHz\": 2.45}"}]},32768)
    ok=bool(b["content"].strip())
r.stop(); say("RESULT",ok); sys.exit(not ok)
