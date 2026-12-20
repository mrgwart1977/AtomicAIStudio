# vs12_diag.py — PCS6C-R3-R22 conditional VS-12 lifecycle diagnostic
# Usage: python.exe vs12_diag.py <OUTDIR>
# Reproduces the original VS-12 topology: unrelated probe (exact original creation)
# + job-owned synthetic workload + TerminateJobObject, with continuous
# non-destructive retained-handle observations. One occurrence. No respawn.
import json, os, subprocess, sys, time, ctypes, ctypes.wintypes as wt

OUT = os.path.abspath(sys.argv[1])
os.makedirs(OUT, exist_ok=True)
LOG = open(os.path.join(OUT, "vs12_diag.jsonl"), "w", encoding="utf-8")
PY = sys.executable

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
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
k32.GetCurrentProcessId.restype = wt.DWORD

QLI = 0x1000; SYNC = 0x100000; TERM = 0x1
WAIT_TIMEOUT = 0x102; KILL_ON_CLOSE = 0x2000; JELI = 9

def emit(kind, **kw):
    r = {"kind": kind, "t": time.time(), "mono": time.monotonic()}; r.update(kw)
    LOG.write(json.dumps(r) + "\n"); LOG.flush()

def alive(h):
    return k32.WaitForSingleObject(h, 0) == WAIT_TIMEOUT

def ctime(h):
    ct = [wt.FILETIME() for _ in range(4)]
    ok = k32.GetProcessTimes(h, *[ctypes.byref(x) for x in ct])
    return (ct[0].dwLowDateTime + (ct[0].dwHighDateTime << 32)) if ok else None

def exitcode(h):
    c = wt.DWORD(0); ok = k32.GetExitCodeProcess(h, ctypes.byref(c))
    return c.value if ok else None

def in_job(h, jh=None):
    b = wt.BOOL(False)
    ok = k32.IsProcessInJob(h, jh, ctypes.byref(b))
    return bool(b.value) if ok else None

try:
    emit("env", pid=k32.GetCurrentProcessId(), session=os.getlogin() if True else "?")
    # --- unrelated probe: EXACT original VS-12 creation (default flags) ---
    probe = subprocess.Popen([PY, "-c", "import time;time.sleep(30)"])
    ph = wt.HANDLE(int(probe._handle))
    emit("probe-created", pid=probe.pid, creation_time=ctime(ph),
         parent_pid=os.getpid(), flags="default (Popen, console-attached to parent session)",
         in_any_job=in_job(ph))
    time.sleep(0.8)
    emit("probe-state-pre-supervisor", alive=alive(ph))
    # --- job + owned synthetic workload (supervisor-analog) ---
    jh = k32.CreateJobObjectW(None, None)
    info_ok = None
    if jh:
        buf = ctypes.create_string_buffer(112)
        ctypes.memset(buf, 0, 112)
        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION.BasicLimitInformation.LimitFlags @ offset 16
        ctypes.c_uint32.from_address(ctypes.addressof(buf) + 16).value = KILL_ON_CLOSE
        info_ok = bool(k32.SetInformationJobObject(jh, JELI, buf, 112))
    wl = subprocess.Popen([PY, "-c", "import time;time.sleep(30)"])
    wh = wt.HANDLE(int(wl._handle))
    a = k32.AssignProcessToJobObject(jh, wh)
    emit("workload-assigned", wl_pid=wl.pid, job_valid=bool(jh), koc_set=info_ok,
         assign_ok=bool(a), assign_err=ctypes.get_last_error(),
         wl_in_job=in_job(wh, jh), probe_in_same_job=in_job(ph, jh))
    # --- continuous probe observation; terminate owned workload at t>=2 ---
    t0 = time.monotonic()
    obs = []
    term_done = False
    while time.monotonic() - t0 < 12.0:
        rel = round(time.monotonic() - t0, 2)
        pa = alive(ph)
        obs.append([rel, pa])
        if not pa:
            emit("probe-dead", at_s=rel, exit_code=exitcode(ph))
            break
        if not term_done and rel >= 2.0:
            tr = bool(k32.TerminateJobObject(jh, 97)); te = ctypes.get_last_error()
            time.sleep(0.6)
            emit("owned-termination", term_ret=tr, term_err=te,
                 wl_dead=not alive(wh), wl_exit=exitcode(wh),
                 probe_alive_at_check=alive(ph))
            term_done = True
        time.sleep(0.5)
    emit("probe-observations", n=len(obs), all_alive=all(o[1] for o in obs),
         tail=obs[-6:])
    emit("final", probe_alive_end=alive(ph), probe_exit=exitcode(ph),
         workload_dead=not alive(wh))
    probe.terminate(); probe.wait()
    k32.CloseHandle(jh)
    emit("result", verdict="PASS" if all(o[1] for o in obs) and term_done else "FAIL")
except Exception as e:
    emit("exception", exc=repr(e))
    emit("result", verdict="FAIL", exc=repr(e))
LOG.close()
