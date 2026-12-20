"""OD138 diagnostic driver — launches backend processes (source or frozen),
performs cold/warm characterization requests with diagnostic deadlines,
retains all evidence. Outside tracked tree; no production file changes."""
import json, os, socket, subprocess, sys, time, urllib.request, urllib.error, shutil, hashlib, platform

ROOT = r"C:\Projects\atomic-ai-studio\.od138-work"
SRC = os.path.join(ROOT, "src", "backend")
PY = r"C:\Projects\atomic-ai-studio\AtomicAIStudio\backend\.venv\Scripts\python.exe"
EXE = os.path.join(SRC, "dist", "atomic-backend", "atomic-backend.exe")

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]; s.close(); return p

def http(url, token, deadline):
    req = urllib.request.Request(url, headers={"X-Atomic-Token": token})
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=deadline) as r:
            body = r.read()
            return {"elapsed_s": round(time.monotonic()-t0, 3), "status": r.status,
                    "payload_len": len(body), "payload_sha": hashlib.sha256(body).hexdigest(),
                    "models_count": (json.loads(body).get("models") or [0]).__len__() if body else None,
                    "payload": body.decode("utf-8", "replace")[:4000], "exception": None}
    except Exception as e:
        return {"elapsed_s": round(time.monotonic()-t0, 3), "status": None,
                "payload": None, "models_count": None,
                "exception": f"{type(e).__name__}: {e}"}

def run_trial(tid, kind, n_warm=2, deadline=60.0):
    tdir = os.path.join(ROOT, "runs", tid); os.makedirs(tdir, exist_ok=True)
    ddir = os.path.join(tdir, "data"); port = free_port()
    if kind == "frozen":
        cmd = [EXE, "--port", str(port), "--token", "tok-" + tid, "--data-dir", ddir]
        cwd = SRC
    else:
        cmd = [PY, "-m", "app.main", "--port", str(port), "--token", "tok-" + tid, "--data-dir", ddir]
        cwd = SRC
    rec = {"trial": tid, "kind": kind, "port": port, "cmd": cmd,
           "launch_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    t0 = time.monotonic()
    out = open(os.path.join(tdir, "out.log"), "wb")
    err = open(os.path.join(tdir, "err.log"), "wb")
    proc = subprocess.Popen(cmd, cwd=cwd, stdout=out, stderr=err)
    rec["pid"] = proc.pid
    # health poll — original semantics (<=90 x 3s timeout + 1s sleep), record count
    ok = False; tries = 0; h_elapsed = None
    for i in range(90):
        if proc.poll() is not None: break
        tries += 1
        r = http(f"http://127.0.0.1:{port}/health", "tok-" + tid, 3)
        if r["status"]:
            ok = True; h_elapsed = round(time.monotonic()-t0, 3); break
        time.sleep(1)
    rec["health"] = {"ok": ok, "tries": tries, "elapsed_s": h_elapsed}
    rec["cold"], rec["warm"] = None, []
    if ok:
        r = http(f"http://127.0.0.1:{port}/api/compatibility", "tok-" + tid, deadline)
        r["within_15s"] = r["elapsed_s"] <= 15.0
        rec["cold"] = r
        for w in range(n_warm):
            rec["warm"].append(http(f"http://127.0.0.1:{port}/api/compatibility", "tok-" + tid, deadline))
    proc.terminate()
    try: proc.wait(10)
    except Exception: proc.kill()
    rec["exit"] = proc.returncode
    out.close(); err.close()
    with open(os.path.join(tdir, "record.json"), "w") as f:
        json.dump(rec, f, indent=2)
    print(tid, kind, "health", ok, tries, h_elapsed,
          "| cold", rec["cold"]["elapsed_s"] if rec["cold"] else "-",
          "15s:", rec["cold"]["within_15s"] if rec["cold"] else "-",
          "exc:", (rec["cold"]["exception"] or "-") if rec["cold"] else "-", flush=True)
    return rec
