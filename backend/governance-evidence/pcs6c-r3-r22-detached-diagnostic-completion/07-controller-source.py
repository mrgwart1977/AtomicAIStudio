# controller.py — PCS6C-R3-R22 detached phase controller (driver infrastructure)
# Runs under pythonw.exe (consoleless): survives console-session teardown.
# Sequence: phase-1 WA roster (launcher lifecycle verified) -> admission gate ->
# conditional phase-2 VS-12. Imports the qualified OD158 launcher unchanged.
import json, os, sys, time
sys.path.insert(0, r"C:\Projects\atomic-ai-studio\.od158-sup")
import launcher

ROOT = r"D:\pcs6-verify\run\od161"
WA_LAUNCH = os.path.join(ROOT, "wa-launch")        # launcher-managed outdir
WA_DIAG = r"D:\pcs6-verify\run\od161-wa"           # wa_diag's own output
VS_LAUNCH = os.path.join(ROOT, "vs12-launch")
VS_DIAG = r"D:\pcs6-verify\run\od161-vs12"
os.makedirs(ROOT, exist_ok=True)
LOG = open(os.path.join(ROOT, "controller.jsonl"), "w", encoding="utf-8")

def emit(**kw):
    r = {"t": time.time(), "mono": time.monotonic()}; r.update(kw)
    LOG.write(json.dumps(r) + "\n"); LOG.flush()

def state(outd):
    p = os.path.join(outd, "launcher-state.json")
    return json.load(open(p)) if os.path.exists(p) else {}

def heartbeat_seen(outd):
    return os.path.exists(os.path.join(outd, "launcher-heartbeat.json"))

def cleanup_ok():
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process | Where-Object {$_.CommandLine -match 'wa_diag|vs12_diag|time.sleep\\(30'} | Select-Object ProcessId | ConvertTo-Json"],
            capture_output=True, text=True, timeout=25).stdout
        return "ProcessId" not in out, out[:300]
    except Exception as e:
        return False, repr(e)

import subprocess
gate = {"wa": None, "launcher_props": None, "cleanup": None,
        "vs12_admitted": False, "stop": None}

# ---------- Phase 1: WA roster via detached launcher ----------
emit(phase="wa", step="launch")
wa_status = launcher.run(r"C:\Projects\atomic-ai-studio\.od161-sup\wa_cfg.json")
st = state(WA_LAUNCH)
emit(phase="wa", status=wa_status, state=st, heartbeat=heartbeat_seen(WA_LAUNCH))

# launcher lifecycle verification (RR22-14/19 properties on this launch):
# correct EXITED terminal status, real exit code, heartbeat, lock, captured stdio
lp = (wa_status == "EXITED" and st.get("exit_code") == 0
      and heartbeat_seen(WA_LAUNCH)
      and bool(st.get("child_pid"))
      and os.path.getsize(os.path.join(WA_LAUNCH, "child-stdout.log")) >= 0
      and os.path.exists(os.path.join(WA_LAUNCH, "launcher.lock")))
gate["launcher_props"] = lp
emit(phase="wa", launcher_props=lp)

wa_pass = False
got = {}
try:
    recs = [json.loads(l) for l in open(os.path.join(WA_DIAG, "wa_diag.jsonl"))]
    got = {r["control"]: r.get("result") for r in recs if r.get("result")}
    wa_pass = (all(got.get(f"WA-0{i}") == "PASS" for i in range(1, 9))
               and not any(r.get("abort") for r in recs))
except Exception as e:
    emit(phase="wa", eval_exc=repr(e))
gate["wa"] = wa_pass
emit(phase="wa", results=got, all_pass=wa_pass)
if not wa_pass:
    gate["stop"] = "wa-not-all-pass"
if not lp:
    gate["stop"] = "launcher-lifecycle-failed"

# ---------- cleanup verification + admission gate ----------
clean, raw = cleanup_ok()
gate["cleanup"] = clean
emit(phase="gate", cleanup=clean, sweep=raw)
if not gate["stop"]:
    gate["vs12_admitted"] = clean
    gate["stop"] = None if clean else "cleanup-not-verified"

# ---------- Phase 2: conditional VS-12 ----------
if gate["vs12_admitted"]:
    emit(phase="vs12", step="launch")
    st2 = launcher.run(r"C:\Projects\atomic-ai-studio\.od161-sup\vs12_cfg.json")
    emit(phase="vs12", status=st2, state=state(VS_LAUNCH))

json.dump(gate, open(os.path.join(ROOT, "gate.json"), "w"), indent=1)
emit(phase="complete", gate=gate)
LOG.close()
