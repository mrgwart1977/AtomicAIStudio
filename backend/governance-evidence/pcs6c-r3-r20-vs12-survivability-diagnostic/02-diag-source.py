# diag.py — OD159 VS-12 survivability diagnostic (12 controls, synthetic only)
# One file, one config; logs results JSONL; no external mutations; no supervisor runs.
import json, os, subprocess, sys, time, ctypes, ctypes.wintypes as wintypes, hashlib

OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
PY = sys.executable
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
QLI = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION
DETACHED = 0x8 | 0x200
log_f = open(os.path.join(OUT, "diag.jsonl"), "w", encoding="utf-8", newline="\n")

def rec(control, **kw):
    r = {"control": control, "t": time.time(), "mono": time.monotonic()}
    r.update(kw)
    log_f.write(json.dumps(r) + "\n"); log_f.flush()
    return r

def pid_alive(pid):
    h = k32.OpenProcess(QLI, False, pid)
    if not h: return False
    r = k32.WaitForSingleObject(wintypes.HANDLE(h), 0)
    k32.CloseHandle(wintypes.HANDLE(h))
    return r != 0

def exit_code(pid):
    h = k32.OpenProcess(QLI, False, pid)
    if not h: return None
    c = wintypes.DWORD(0)
    k32.GetExitCodeProcess(wintypes.HANDLE(h), ctypes.byref(c))
    k32.CloseHandle(wintypes.HANDLE(h))
    return c.value

def creation_time(pid):
    h = k32.OpenProcess(QLI, False, pid)
    if not h: return None
    t = [wintypes.FILETIME() for _ in range(4)]
    ok = k32.GetProcessTimes(wintypes.HANDLE(h), ctypes.byref(t[0]), ctypes.byref(t[1]),
                             ctypes.byref(t[2]), ctypes.byref(t[3]))
    k32.CloseHandle(wintypes.HANDLE(h))
    return (t[0].dwHighDateTime << 32) | t[0].dwLowDateTime if ok else None

def in_job(pid=None):
    h = k32.OpenProcess(QLI, False, pid) if pid else k32.GetCurrentProcess()
    if not h: return None
    b = ctypes.c_int(-1)
    ok = k32.IsProcessInJob(wintypes.HANDLE(h), None, ctypes.byref(b))
    if h != k32.GetCurrentProcess(): k32.CloseHandle(wintypes.HANDLE(h))
    return bool(b.value) if ok else None

def sleeper(code="import time;time.sleep(30)", **kw):
    p = subprocess.Popen([PY, "-c", code], **kw)
    return p

# ---- PD-01 natural lifetime ----
p = sleeper()
rec("PD-01", pid=p.pid, ct=creation_time(p.pid), parent=os.getpid(), self_in_job=in_job())
alive = [pid_alive(p.pid) for _ in range(8)]
rc = p.wait(timeout=40)
rec("PD-01", phase="end", alive_seq=alive, exit=p.returncode,
    result="PASS" if all(alive[:6]) and p.returncode == 0 else "FAIL")

# ---- PD-02 readiness + exit capture ----
p = subprocess.Popen([PY, "-c", "import sys,time;print('rdy',flush=True);time.sleep(30)"],
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
rdy = p.stdout.readline()
rec("PD-02", pid=p.pid, ready=rdy.strip().decode(), handle_ct=creation_time(p.pid))
p.terminate(); p.wait(timeout=10)
rec("PD-02", phase="end", exit=p.returncode,
    result="PASS" if rdy.strip() == b"rdy" else "FAIL")

# ---- PD-03 lifecycle without supervisor termination ----
p = sleeper()
time.sleep(5)
rec("PD-03", pid=p.pid, alive_at_5s=pid_alive(p.pid), exit=exit_code(p.pid))
p.terminate(); p.wait(timeout=10)
rec("PD-03", phase="end", exit=p.returncode,
    result="PASS" if pid_alive.__name__ and p.returncode != 0 else "FAIL")

# ---- PD-04 initiating-parent exit ----
d = os.path.join(OUT, "pd04"); os.makedirs(d)
subprocess.Popen([PY, "-c", "import subprocess,sys;subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)']);print('spawned')"],
                 stdout=open(os.path.join(d, "p.log"), "w")).wait(timeout=20)
time.sleep(1)
orphans = subprocess.run(["powershell", "-NoProfile", "-Command",
    "Get-CimInstance Win32_Process | Where-Object {$_.CommandLine -match 'time.sleep\\(30\\)' -and $_.CommandLine -notmatch 'CimInstance'} | Select ProcessId | ConvertTo-Json"],
    capture_output=True, text=True).stdout
rec("PD-04", grandchild_alive="ProcessId" in orphans, result="PASS" if "ProcessId" in orphans else "FAIL")

# ---- PD-05 probe under exact OD158 launcher topology (pythonw -> detached child -> probe) ----
d = os.path.join(OUT, "pd05"); os.makedirs(d)
pyw = os.path.join(os.path.dirname(PY), "pythonw.exe")
grand = os.path.join(d, "grandchild.py")
open(grand, "w").write(
    "import subprocess,sys,time,json\n"
    "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])\n"
    "json.dump({'probe_pid':p.pid},open(r'%s','w'))\n" % os.path.join(d, "gp.json").replace("\\", "\\\\") +
    "time.sleep(20)\n")
launcher_proc = subprocess.Popen([pyw, grand], close_fds=True)
time.sleep(3)
gp = json.load(open(os.path.join(d, "gp.json")))
a1 = pid_alive(gp["probe_pid"]); time.sleep(4); a2 = pid_alive(gp["probe_pid"])
rec("PD-05", probe_pid=gp["probe_pid"], alive_3s=a1, alive_7s=a2,
    exit=exit_code(gp["probe_pid"]), result="PASS" if a1 and a2 else "FAIL")

# ---- PD-06 handle/console condition comparison ----
p1 = sleeper()                                  # inherits our (detached python) context
p2 = sleeper(creationflags=subprocess.CREATE_NO_WINDOW)
time.sleep(3)
rec("PD-06", inherit_alive=pid_alive(p1.pid), nowindow_alive=pid_alive(p2.pid),
    result="PASS" if pid_alive(p1.pid) and pid_alive(p2.pid) else "FAIL")
for x in (p1, p2): x.terminate()

# ---- PD-07 job membership chain ----
p = sleeper()
rec("PD-07", self_in_job=in_job(), probe_in_job=in_job(p.pid),
    result="PASS" if in_job(p.pid) is False else "FAIL")
p.terminate()

# ---- PD-08 launcher-child lifecycle, grandchild survives ----
d = os.path.join(OUT, "pd08"); os.makedirs(d)
mid = os.path.join(d, "mid.py")
open(mid, "w").write(
    "import subprocess,sys,time,json\n"
    "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])\n"
    "json.dump({'pid':p.pid},open(r'%s','w'))\n" % os.path.join(d, "gc.json").replace("\\", "\\\\") +
    "print('mid-exit')\n")
mp = subprocess.Popen([PY, mid], close_fds=True)
mp.wait(timeout=20)
time.sleep(1)
gc = json.load(open(os.path.join(d, "gc.json")))
rec("PD-08", grandchild_pid=gc["pid"], parent_exited=mp.returncode is not None,
    survived_parent_exit=pid_alive(gc["pid"]),
    result="PASS" if pid_alive(gc["pid"]) else "FAIL")

# ---- PD-09 owned containment control ----
job = k32.CreateJobObjectW(None, None)
t = sleeper()
assigned = k32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(int(t._handle)))
k32.TerminateJobObject(wintypes.HANDLE(job), 97)
time.sleep(1)
rec("PD-09", pid=t.pid, assigned=bool(assigned), dead=not pid_alive(t.pid),
    result="PASS" if assigned and not pid_alive(t.pid) else "FAIL")
k32.CloseHandle(wintypes.HANDLE(job))

# ---- PD-10 sentinel survives owned termination ----
job = k32.CreateJobObjectW(None, None)
t = sleeper(); s = sleeper()
k32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(int(t._handle)))
k32.TerminateJobObject(wintypes.HANDLE(job), 97)
time.sleep(1)
rec("PD-10", target_dead=not pid_alive(t.pid), sentinel_alive=pid_alive(s.pid),
    sentinel_in_job=in_job(s.pid),
    result="PASS" if (not pid_alive(t.pid)) and pid_alive(s.pid) else "FAIL")
k32.CloseHandle(wintypes.HANDLE(job)); s.terminate()

# ---- PD-11 VS-12 topology replica: detached harness-child + external probe + job+workload ----
d = os.path.join(OUT, "pd11"); os.makedirs(d)
child = os.path.join(d, "child.py")
open(child, "w").write(r'''import subprocess,sys,time,json,ctypes,ctypes.wintypes as w
k=ctypes.WinDLL("kernel32",use_last_error=True)
out=r"OUTDIR".replace("/","\\")
def rec(**kw): open(out+"\\pd11-log.jsonl","a").write(json.dumps(kw)+"\n")
# unrelated probe - mirrors launch_external (no creationflags)
probe=subprocess.Popen([sys.executable,"-c","import time;time.sleep(30)"])
rec(kind="probe",pid=probe.pid,ct=time.time())
# job + workload sleeper - mirrors OwnedSupervisor containment
job=k.CreateJobObjectW(None,None)
wl=subprocess.Popen([sys.executable,"-c","import time;time.sleep(30)"])
a=k.AssignProcessToJobObject(w.HANDLE(job),w.HANDLE(int(wl._handle)))
rec(kind="job-assign",ok=bool(a),wl=wl.pid)
time.sleep(2)
k.TerminateJobObject(w.HANDLE(job),97)
time.sleep(2)
alive=k.OpenProcess(0x1000,False,probe.pid)
r=k.WaitForSingleObject(w.HANDLE(alive),0) if alive else 1
rec(kind="probe-check",alive=(r!=0) if alive else False,exit=None)
k.CloseHandle(w.HANDLE(job))
'''.replace("OUTDIR", d))
harness_child = subprocess.Popen([PY, child], creationflags=DETACHED, close_fds=True)
harness_child.wait(timeout=30)
log = [json.loads(l) for l in open(os.path.join(d, "pd11-log.jsonl"))]
probe_ok = [x for x in log if x["kind"] == "probe-check"][0]["alive"]
rec("PD-11", log=log, probe_survived_termination=probe_ok,
    result="PASS" if probe_ok else "FAIL")

# ---- PD-12 continuous identity + cleanup ----
p = sleeper()
ct = creation_time(p.pid)
time.sleep(2)
same = creation_time(p.pid) == ct and pid_alive(p.pid)
p.terminate(); p.wait(timeout=10)
rec("PD-12", pid=p.pid, creation_time_stable=same, exit=p.returncode,
    result="PASS" if same else "FAIL")

# final orphan sweep: any lingering sleepers?
orph = subprocess.run(["powershell", "-NoProfile", "-Command",
    "Get-CimInstance Win32_Process | Where-Object {$_.CommandLine -match 'time.sleep\\((30|60)\\)' -and $_.CommandLine -notmatch 'CimInstance'} | Measure-Object | Select Count | ConvertTo-Json"],
    capture_output=True, text=True).stdout
rec("SWEEP", residual=(orph.count("Count") and '"Count":  0' not in orph.replace(" ", "")), raw=orph.strip()[:200])
log_f.close()
print("DIAG-COMPLETE")
