# launcher.py — OD158 console-independent process launcher (pcs6verify, non-elevated)
# Manages ONE child process detached from any console; durable state/heartbeat/cancel
# files; bounded deadline; duplicate-launch prevention; no auto-restart; no patching.
# Self-test mode (--selftest) drives the LC-01..LC-08 qualification controls.
import json, os, subprocess, sys, time, ctypes, ctypes.wintypes as wintypes

DETACHED = 0x8 | 0x200          # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

def pid_alive(pid):
    h = kernel32.OpenProcess(0x1000, False, pid)   # SYNCHRONIZE
    if not h:
        return False
    r = kernel32.WaitForSingleObject(wintypes.HANDLE(h), 0)
    kernel32.CloseHandle(wintypes.HANDLE(h))
    return r != 0

def _j(path, obj):
    json.dump(obj, open(path, "w"), indent=1)

def run(cfgp):
    """Manage one child per config. Returns status string."""
    cfg = json.load(open(cfgp))
    outd = cfg["outdir"]
    os.makedirs(outd, exist_ok=True)
    lockp = os.path.join(outd, "launcher.lock")
    statep = os.path.join(outd, "launcher-state.json")
    heartp = os.path.join(outd, "launcher-heartbeat.json")
    cancelp = os.path.join(outd, "cancel.request")
    so = open(os.path.join(outd, "child-stdout.log"), "wb")
    se = open(os.path.join(outd, "child-stderr.log"), "wb")
    # duplicate-launch prevention: existing lock + live managed child -> refuse
    if os.path.exists(lockp):
        try:
            old = json.load(open(lockp))
            if pid_alive(old.get("child_pid", -1)):
                _j(statep, {"status": "REFUSED-DUPLICATE", "existing_pid": old["child_pid"]})
                return "REFUSED-DUPLICATE"
        except Exception:
            pass
    t0 = time.monotonic()
    try:
        p = subprocess.Popen(cfg["cmdline"], stdout=so, stderr=se,
                             stdin=subprocess.DEVNULL, cwd=cfg.get("cwd") or None,
                             creationflags=DETACHED, close_fds=True)
    except Exception as e:
        _j(statep, {"status": "LAUNCH-ERROR", "error": str(e)})
        return "LAUNCH-ERROR"
    _j(lockp, {"child_pid": p.pid, "launcher_pid": os.getpid(), "t_start": time.time()})
    _j(statep, {"status": "RUNNING", "child_pid": p.pid, "cmdline": cfg["cmdline"],
                "t_start": time.time()})
    deadline = t0 + cfg.get("deadline_s", 3600)
    status = None
    while True:
        rc = p.poll()
        if rc is not None:
            status = {"status": "EXITED", "child_pid": p.pid, "exit_code": rc,
                      "elapsed_s": round(time.monotonic() - t0, 3)}
            break
        if os.path.exists(cancelp):
            p.terminate()
            try:
                p.wait(timeout=10)
            except Exception:
                kernel32.TerminateProcess(wintypes.HANDLE(int(p._handle)), 98)
            status = {"status": "CANCELLED", "child_pid": p.pid,
                      "elapsed_s": round(time.monotonic() - t0, 3)}
            break
        if time.monotonic() > deadline:
            p.terminate()
            try:
                p.wait(timeout=10)
            except Exception:
                kernel32.TerminateProcess(wintypes.HANDLE(int(p._handle)), 98)
            status = {"status": "DEADLINE", "child_pid": p.pid,
                      "elapsed_s": round(time.monotonic() - t0, 3)}
            break
        _j(heartp, {"child_pid": p.pid, "launcher_pid": os.getpid(),
                    "elapsed_s": round(time.monotonic() - t0, 3),
                    "alive": pid_alive(p.pid)})
        time.sleep(cfg.get("heartbeat_s", 5))
    _j(statep, status)
    so.close(); se.close()
    return status["status"]

def selftest(root):
    """LC-01..LC-08 synthetic controls. Writes lc-results.json; returns list."""
    os.makedirs(root, exist_ok=True)
    PY = sys.executable
    res = {}
    me = os.path.abspath(__file__)
    # LC-01 identity
    import hashlib
    res["LC-01"] = {"exe": os.path.abspath(PY),
                    "sha256": hashlib.sha256(open(PY, "rb").read()).hexdigest(),
                    "version": ".".join(map(str, sys.version_info[:3]))}
    res["LC-01"]["pass"] = res["LC-01"]["sha256"] == \
        "246221b571e7a692a8b26818b628cac4c163e836de9897812eaebc2a8e1efa90"
    # LC-04 capture + exit status
    d = os.path.join(root, "lc04"); os.makedirs(d)
    cfg = os.path.join(d, "cfg.json")
    _j(cfg, {"cmdline": f'"{PY}" -c "import sys;print(\'out-mark\');print(\'err-mark\',file=sys.stderr);sys.exit(7)"',
             "outdir": d, "deadline_s": 20})
    st = run(cfg)
    out = open(os.path.join(d, "child-stdout.log")).read()
    err = open(os.path.join(d, "child-stderr.log")).read()
    stt = json.load(open(os.path.join(d, "launcher-state.json")))
    res["LC-04"] = {"status": st, "exit": stt.get("exit_code"),
                    "pass": st == "EXITED" and stt.get("exit_code") == 7
                            and "out-mark" in out and "err-mark" in err}
    # LC-03 initiating-parent exit -> launcher + child survive
    d = os.path.join(root, "lc03"); os.makedirs(d)
    cfg = os.path.join(d, "cfg.json")
    _j(cfg, {"cmdline": f'"{PY}" -c "import time;time.sleep(30)"', "outdir": d, "deadline_s": 60})
    parent = subprocess.Popen(
        [PY, "-c", f"import subprocess;subprocess.Popen([r'{PY}',r'{me}',r'{cfg}'],close_fds=True)"],
        close_fds=True)
    parent.wait(timeout=20)      # initiating parent exits immediately
    time.sleep(3)
    lock = json.load(open(os.path.join(d, "launcher.lock"))) if os.path.exists(
        os.path.join(d, "launcher.lock")) else {}
    ok = bool(lock.get("child_pid")) and pid_alive(lock["child_pid"])
    res["LC-03"] = {"parent_pid": parent.pid, "child_pid": lock.get("child_pid"),
                    "pass": ok}
    # LC-05 explicit cancellation + owned cleanup
    d = os.path.join(root, "lc05"); os.makedirs(d)
    cfg = os.path.join(d, "cfg.json")
    _j(cfg, {"cmdline": f'"{PY}" -c "import time;time.sleep(60)"', "outdir": d, "deadline_s": 120})
    lp = subprocess.Popen([PY, me, cfg], close_fds=True)
    time.sleep(3)
    child = json.load(open(os.path.join(d, "launcher.lock")))["child_pid"]
    open(os.path.join(d, "cancel.request"), "w").write("cancel")
    lp.wait(timeout=30)
    time.sleep(1)
    stt = json.load(open(os.path.join(d, "launcher-state.json")))
    res["LC-05"] = {"status": stt.get("status"), "child_dead": not pid_alive(child),
                    "pass": stt.get("status") == "CANCELLED" and not pid_alive(child)}
    # LC-06 deadline enforcement
    d = os.path.join(root, "lc06"); os.makedirs(d)
    cfg = os.path.join(d, "cfg.json")
    _j(cfg, {"cmdline": f'"{PY}" -c "import time;time.sleep(60)"', "outdir": d, "deadline_s": 3})
    lp = subprocess.Popen([PY, me, cfg], close_fds=True)
    lp.wait(timeout=40)
    time.sleep(1)
    stt = json.load(open(os.path.join(d, "launcher-state.json")))
    child = json.load(open(os.path.join(d, "launcher.lock")))["child_pid"]
    res["LC-06"] = {"status": stt.get("status"), "child_dead": not pid_alive(child),
                    "pass": stt.get("status") == "DEADLINE" and not pid_alive(child)}
    # LC-07 duplicate-launch prevention
    d = os.path.join(root, "lc07"); os.makedirs(d)
    cfg = os.path.join(d, "cfg.json")
    _j(cfg, {"cmdline": f'"{PY}" -c "import time;time.sleep(60)"', "outdir": d, "deadline_s": 60})
    lp1 = subprocess.Popen([PY, me, cfg], close_fds=True)
    time.sleep(3)
    lp2 = subprocess.Popen([PY, me, cfg], close_fds=True)
    lp2.wait(timeout=20)
    stt = json.load(open(os.path.join(d, "launcher-state.json")))
    dup = stt.get("status") == "REFUSED-DUPLICATE"
    open(os.path.join(d, "cancel.request"), "w").write("cancel")
    lp1.wait(timeout=30)
    res["LC-07"] = {"second_status": stt.get("status"), "pass": dup}
    # LC-02 disposable console closure -> consoleless launcher + detached child survive
    d = os.path.join(root, "lc02"); os.makedirs(d)
    cfg = os.path.join(d, "cfg.json")
    _j(cfg, {"cmdline": f'"{PY}" -c "import time;time.sleep(60)"', "outdir": d, "deadline_s": 60})
    pyw = os.path.join(os.path.dirname(PY), "pythonw.exe")
    host = subprocess.Popen(["cmd", "/c", pyw, me, cfg],
                            creationflags=subprocess.CREATE_NEW_CONSOLE)
    time.sleep(3)
    subprocess.run(["taskkill", "/F", "/PID", str(host.pid)], capture_output=True)
    time.sleep(2)
    lock = json.load(open(os.path.join(d, "launcher.lock"))) if os.path.exists(
        os.path.join(d, "launcher.lock")) else {}
    child_ok = bool(lock.get("child_pid")) and pid_alive(lock["child_pid"])
    launcher_alive = pid_alive(lock.get("launcher_pid", -1))
    res["LC-02"] = {"console_host_pid": host.pid, "child_alive": child_ok,
                    "launcher_alive": launcher_alive, "pass": child_ok and launcher_alive}
    open(os.path.join(d, "cancel.request"), "w").write("cancel")
    time.sleep(2)
    # LC-08 evidence recovery after controlled launcher interruption
    d = os.path.join(root, "lc08"); os.makedirs(d)
    cfg = os.path.join(d, "cfg.json")
    _j(cfg, {"cmdline": f'"{PY}" -c "import time;print(\'alive-mark\',flush=True);time.sleep(60)"',
             "outdir": d, "deadline_s": 90, "heartbeat_s": 1})
    lp = subprocess.Popen([PY, me, cfg], close_fds=True)
    time.sleep(4)
    lock = json.load(open(os.path.join(d, "launcher.lock")))
    kernel32.TerminateProcess(wintypes.HANDLE(int(lp._handle)), 99)   # kill launcher only
    lp.wait(timeout=10)
    time.sleep(1)
    recovered = os.path.exists(os.path.join(d, "launcher-heartbeat.json")) and \
        "alive-mark" in open(os.path.join(d, "child-stdout.log")).read()
    child_still = pid_alive(lock["child_pid"])
    res["LC-08"] = {"launcher_killed": True, "child_survived": child_still,
                    "evidence_recovered": recovered, "pass": recovered and child_still}
    _j(os.path.join(root, "lc-results.json"), res)
    return res

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        r = selftest(sys.argv[2])
        print(json.dumps({k: v.get("pass") for k, v in r.items()}))
        sys.exit(0 if all(v.get("pass") for v in r.values()) else 1)
    else:
        sys.exit(0 if run(sys.argv[1]) in ("EXITED",) else 2)
