# wa_diag.py — PCS6C-R3-R21 Win32 API discriminant diagnostic (pcs6verify, non-elevated)
# Usage: python.exe wa_diag.py <OUTDIR>
# WA-01..WA-08. One execution each. Abort latch on first unexpected failure.
# Correct ctypes declarations throughout; last-error captured on every call.
# Discriminant outcomes (target death OR survival) are prospectively declared for
# WA-03 and WA-05..WA-08 — they are results, not failures.
import json, os, subprocess, sys, time, ctypes, ctypes.wintypes as wt

OUT = os.path.abspath(sys.argv[1])
os.makedirs(OUT, exist_ok=True)
LOG = open(os.path.join(OUT, "wa_diag.jsonl"), "w", encoding="utf-8")
PY = sys.executable
ABORT = {"on": False, "reason": ""}

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
# ---- exact declarations ----
k32.OpenProcess.restype = wt.HANDLE
k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.CloseHandle.restype = wt.BOOL
k32.CloseHandle.argtypes = [wt.HANDLE]
k32.WaitForSingleObject.restype = wt.DWORD
k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
k32.GetExitCodeProcess.restype = wt.BOOL
k32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
k32.GetProcessTimes.restype = wt.BOOL
k32.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(wt.FILETIME)] * 4
k32.IsProcessInJob.restype = wt.BOOL
k32.IsProcessInJob.argtypes = [wt.HANDLE, wt.HANDLE, ctypes.POINTER(wt.BOOL)]
k32.CreateJobObjectW.restype = wt.HANDLE
k32.CreateJobObjectW.argtypes = [wt.LPVOID, wt.LPCWSTR]
k32.AssignProcessToJobObject.restype = wt.BOOL
k32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
k32.TerminateJobObject.restype = wt.BOOL
k32.TerminateJobObject.argtypes = [wt.HANDLE, wt.UINT]
k32.SetInformationJobObject.restype = wt.BOOL
k32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.DWORD]
k32.GetCurrentProcess.restype = wt.HANDLE
k32.GetCurrentProcess.argtypes = []

QLI = 0x1000; SYNC = 0x100000; TERM = 0x1; WAIT_TIMEOUT = 0x102
KILL_ON_CLOSE = 0x2000
JobObjectExtendedLimitInformation = 9

class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wt.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wt.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wt.DWORD),
                ("SchedulingClass", wt.DWORD)]

class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in
                ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                 "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t)]

def emit(ctl, **kw):
    rec = {"control": ctl, "t": time.time(), "mono": time.monotonic()}
    rec.update(kw); LOG.write(json.dumps(rec) + "\n"); LOG.flush()

def wfs0(h):
    return k32.WaitForSingleObject(h, 0)

def alive_handle(h):
    return wfs0(h) == WAIT_TIMEOUT

def open_qli(pid):
    ctypes.set_last_error(0)
    h = k32.OpenProcess(QLI | SYNC | TERM, False, pid)
    return h, ctypes.get_last_error()

def exitcode(h):
    c = wt.DWORD(0)
    ctypes.set_last_error(0)
    ok = k32.GetExitCodeProcess(h, ctypes.byref(c))
    return c.value, ok, ctypes.get_last_error()

def spawn_sleeper(secs=30):
    p = subprocess.Popen([PY, "-c", "import time;time.sleep(%d)" % secs])
    return p

def spawn_exit(code):
    return subprocess.Popen([PY, "-c", "import os;os._exit(%d)" % code])

def in_specific_job(ph, jh):
    b = wt.BOOL(False)
    ctypes.set_last_error(0)
    ok = k32.IsProcessInJob(ph, jh, ctypes.byref(b))
    return ok, bool(b.value), ctypes.get_last_error()

def make_job(koc):
    ctypes.set_last_error(0)
    jh = k32.CreateJobObjectW(None, None)
    err = ctypes.get_last_error()
    if koc and jh:
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = KILL_ON_CLOSE
        ctypes.set_last_error(0)
        ok = k32.SetInformationJobObject(jh, JobObjectExtendedLimitInformation,
                                         ctypes.byref(info), ctypes.sizeof(info))
        err = (err, ctypes.get_last_error(), bool(ok))
    return jh, err

def assign(jh, ph):
    ctypes.set_last_error(0)
    ok = k32.AssignProcessToJobObject(jh, ph)
    return bool(ok), ctypes.get_last_error()

def term_job(jh):
    ctypes.set_last_error(0)
    ok = k32.TerminateJobObject(jh, 97)
    return bool(ok), ctypes.get_last_error()

def close_h(h):
    ctypes.set_last_error(0)
    ok = k32.CloseHandle(h)
    return bool(ok), ctypes.get_last_error()

def result(ctl, status, **kw):
    emit(ctl, result=status, **kw)
    if status == "FAIL":
        ABORT["on"] = True; ABORT["reason"] = ctl

def aborted(ctl):
    if ABORT["on"]:
        emit(ctl, result="NOT-EXECUTED", reason=ABORT["reason"]); return True
    return False

def ph(p):
    return wt.HANDLE(int(p._handle))

# ---------------- WA-01 ----------------
try:
    if not aborted("WA-01"):
        p = spawn_sleeper(); time.sleep(0.5)
        h = ph(p); wait_r = wfs0(h)
        ct = [wt.FILETIME() for _ in range(4)]
        ok = k32.GetProcessTimes(h, *[ctypes.byref(x) for x in ct])
        result("WA-01", "PASS" if (wait_r == WAIT_TIMEOUT and ok) else "FAIL",
               pid=p.pid, wait=wait_r, creation_time=ct[0].dwLowDateTime + (ct[0].dwHighDateTime << 32))
        p.terminate(); p.wait()
except Exception as e: result("WA-01", "FAIL", exc=repr(e))

# ---------------- WA-02 ----------------
try:
    if not aborted("WA-02"):
        p = spawn_exit(37); wfs0(ph(p)); p.wait(timeout=15)
        ec, ok, err = exitcode(ph(p))
        result("WA-02", "PASS" if (ec == 37 and ok) else "FAIL", pid=p.pid, exit=ec, gle=err)
except Exception as e: result("WA-02", "FAIL", exc=repr(e))

# ---------------- WA-03 ----------------
# Discriminant: os.kill(pid,0) on ONE disposable synthetic sleeper.
# Expected-either-way: killed (M9 confirmed) or alive (safe on this build).
try:
    if not aborted("WA-03"):
        p = spawn_sleeper(); time.sleep(0.5)
        before = alive_handle(ph(p))
        exc = None
        try:
            os.kill(p.pid, 0); kret = "ok"
        except Exception as e:
            kret = "raise"; exc = repr(e)
        after = alive_handle(ph(p))
        ec, ok, err = exitcode(ph(p))
        result("WA-03", "PASS",
               pid=p.pid, before=before, kill_return=kret, kill_exc=exc,
               after=after, exit_code=ec, exit_valid=bool(ok), gle=err,
               discriminant="killed" if (before and not after) else ("alive" if after else "already-dead"))
        p.terminate(); p.wait()
except Exception as e: result("WA-03", "FAIL", exc=repr(e))

# ---------------- WA-04 ----------------
try:
    if not aborted("WA-04"):
        p = spawn_sleeper(); time.sleep(0.5)
        h_obs, err_o = open_qli(p.pid)
        pid_based = bool(h_obs) and alive_handle(h_obs)
        if h_obs: close_h(h_obs)
        handle_based = alive_handle(ph(p))
        result("WA-04", "PASS" if (pid_based == handle_based == True) else "FAIL",
               pid=p.pid, pid_based=pid_based, handle_based=handle_based, open_err=err_o)
        p.terminate(); p.wait()
except Exception as e: result("WA-04", "FAIL", exc=repr(e))

def wa_job(ctl, koc, do_term):
    """WA-05..08 shared body. Returns None."""
    if aborted(ctl): return
    sent = spawn_sleeper(); tgt = spawn_sleeper(); time.sleep(0.6)
    jh, jerr = make_job(koc)
    if not jh:
        result(ctl, "FAIL", stage="create-job", gle=jerr); return
    a_ok, a_err = assign(jh, ph(tgt))
    mem_ok, mem_val, mem_err = in_specific_job(ph(tgt), jh) if a_ok else (None, None, None)
    s_mem_ok, s_in, s_err = in_specific_job(ph(sent), jh)
    sent_alive_pre = alive_handle(ph(sent))
    term_ret = term_err = None
    tgt_dead_mid = None
    if do_term:
        term_ret, term_err = term_job(jh)
        time.sleep(1.0)
        tgt_dead_mid = not alive_handle(ph(tgt))
    c_ok, c_err = close_h(jh)
    time.sleep(1.0)
    tgt_dead_final = not alive_handle(ph(tgt))
    sent_alive_post = alive_handle(ph(sent))
    rec = dict(pid_tgt=tgt.pid, pid_sent=sent.pid, koc=koc, do_term=do_term,
               create_err=jerr, assign_ok=a_ok, assign_err=a_err,
               member_specific=mem_val, member_err=mem_err,
               sentinel_in_job=s_in, sentinel_alive_pre=sent_alive_pre,
               term_ret=term_ret, term_err=term_err,
               tgt_dead_mid=tgt_dead_mid, tgt_dead_final=tgt_dead_final,
               sentinel_alive_post=sent_alive_post, close_ok=c_ok, close_err=c_err)
    # expectations: WA-05 tgt alive after close; WA-06 tgt dead after close;
    # WA-07 tgt dead mid (explicit term); WA-08 tgt dead mid.
    if ctl == "WA-05": ok = (a_ok and mem_val and not tgt_dead_final and sent_alive_post)
    elif ctl == "WA-06": ok = (a_ok and mem_val and tgt_dead_final and sent_alive_post)
    else: ok = (a_ok and mem_val and term_ret and tgt_dead_mid and sent_alive_post and sent_alive_pre)
    result(ctl, "PASS" if ok else "FAIL", **rec)
    for p in (sent, tgt):
        try: p.terminate(); p.wait(timeout=10)
        except Exception: pass

for ctl, koc, do_term in [("WA-05", False, False), ("WA-06", True, False),
                          ("WA-08", True, True), ("WA-07", False, True)]:
    try: wa_job(ctl, koc, do_term)
    except Exception as e: result(ctl, "FAIL", exc=repr(e))

# ---------------- sweep ----------------
try:
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
        "Get-CimInstance Win32_Process | Where-Object {$_.Name -match 'python' -and $_.CommandLine -match 'time.sleep\\((30|60)'} | Select-Object ProcessId | ConvertTo-Json"],
        capture_output=True, text=True, timeout=25).stdout
    emit("SWEEP", residual="ProcessId" in out, raw=out[:400])
except Exception as e:
    emit("SWEEP", residual="unknown", exc=repr(e))

emit("COMPLETE", abort=ABORT["on"], reason=ABORT["reason"])
LOG.close()
