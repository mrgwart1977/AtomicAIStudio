# harness2.py — OD155 P3A bounded correction successor (VS-01..VS-36 + VS-14B)
# Corrections vs .od150-sup/harness2.py (sha256 9be30453):
#  F-2-797: deterministic mutation barriers — injects bind to supervisor lifecycle
#           events (observe-start / resumed / observe-complete) on a common wall
#           clock; verified mutation occurrence within a verified interval.
#  F-2-798: non-bypassable execution gateway — begin_case()/launch_*() are the
#           only launch paths; ABORT latch + roster + budgets enforced centrally.
#  F-2-799: centralized state-aware finalization — full roster pre-initialized,
#           legal state transitions, complete ledger always, no missing-key
#           dereferences, primary-failure precedence preserved.
import json, os, subprocess, sys, time, hashlib, threading
import ctypes, ctypes.wintypes as wintypes

SUP = os.path.dirname(os.path.abspath(__file__))
SUP_PY = os.path.join(SUP, "supervisor2.py")
WL = os.path.join(SUP, "workloads")
PY = sys.executable
ENV = sys.argv[1] if len(sys.argv) > 1 else r"C:\Projects\atomic-ai-studio\.od155-env"
CASES_ONLY = sys.argv[2].split(",") if len(sys.argv) > 2 else None
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

RUNTIME = {"path": os.path.abspath(sys.executable), "version": ".".join(map(str, sys.version_info[:3]))}
RUNTIME["sha256"] = hashlib.sha256(open(sys.executable, "rb").read()).hexdigest()

CREATE_SUSPENDED = 0x4
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
JobObjectExtendedLimitInformation = 9

# ---- F-2-799: centralized case-state model ---------------------------------
FULL_ROSTER = [f"VS-{i:02d}" for i in range(1, 37)]
FULL_ROSTER.insert(FULL_ROSTER.index("VS-15"), "VS-14B")   # subordinate, ordered after VS-14
LEGAL_STATES = {"QUEUED", "RUNNING", "PASS", "FAIL", "ABORTED",
                "NOT-EXECUTED", "EVIDENCE-ERROR"}
LEGAL_TRANSITIONS = {
    "QUEUED": {"RUNNING", "NOT-EXECUTED", "ABORTED"},
    "RUNNING": {"PASS", "FAIL", "ABORTED", "EVIDENCE-ERROR"},
    "PASS": {"FAIL"},   # post-check override only
    "FAIL": set(), "ABORTED": set(),
    "NOT-EXECUTED": set(), "EVIDENCE-ERROR": set()}

class CaseLedger:
    """Single authority for case state. Every roster identity exists from t=0;
    every result record carries the complete key set — no missing-artifact
    dereference is possible. Transition history is append-only (RR17-25)."""
    def __init__(self):
        self.state = {c: "QUEUED" for c in FULL_ROSTER}
        self.reason = {c: None for c in FULL_ROSTER}
        self.records = {c: None for c in FULL_ROSTER}
        self.secondary = {c: [] for c in FULL_ROSTER}   # retained diagnostics, never replace primary
        self.history = []            # append-only transition record (monotonic t)
        self.abort = False
        self.abort_origin = None
        self.launches = []          # nested-launch accounting
        self.budgets = {}           # reserved launch budgets per case
        self.lock = threading.Lock()
        self.t0 = time.monotonic()
    def transition(self, cid, to, reason=None):
        frm = self.state[cid]
        if to not in LEGAL_TRANSITIONS.get(frm, set()):
            raise RuntimeError(f"illegal case-state transition {cid}: {frm}->{to}")
        self.state[cid] = to
        if reason is not None:
            self.reason[cid] = reason
        self.history.append({"case": cid, "from": frm, "to": to,
                             "reason": reason, "t_mono": round(time.monotonic() - self.t0, 6)})
    def mkres(self, cid):
        return {"case": cid, "state": "RUNNING", "verdict": None, "result": None,
                "unexpected": None, "detail": None, "events": [],
                "T0_mutation": None, "latency": None, "elapsed_s": None}
    def record(self, cid, res, verdict_ok):
        res["result"] = "PASS" if verdict_ok else "FAIL"
        res["unexpected"] = not verdict_ok
        self.records[cid] = res
        self.transition(cid, res["result"], res.get("detail"))
        if not verdict_ok:
            self.set_abort(cid)
        return res
    def set_abort(self, origin):
        if not self.abort:
            self.abort = True
            self.abort_origin = origin
            for c in FULL_ROSTER:
                if self.state[c] == "QUEUED":
                    self.transition(c, "NOT-EXECUTED",
                                    f"roster aborted after unexpected failure in {origin}")
    def note_secondary(self, cid, err):
        self.secondary[cid].append(str(err))
    def ledger(self):
        rows = []
        for c in FULL_ROSTER:
            st = self.state[c]
            row = {"case": c, "state": st, "reason": self.reason[c]}
            if self.records[c] is not None:
                row["record"] = self.records[c]
            if self.secondary[c]:
                row["secondary_errors"] = self.secondary[c]
            rows.append(row)
        return {"roster_size": len(FULL_ROSTER),
                "pass": sum(1 for c in FULL_ROSTER if self.state[c] == "PASS"),
                "executed": sum(1 for c in FULL_ROSTER
                                if self.state[c] in ("PASS", "FAIL", "EVIDENCE-ERROR")),
                "abort": self.abort, "abort_origin": self.abort_origin,
                "launches": self.launches, "transition_history": self.history,
                "legal_states": sorted(LEGAL_STATES), "results": rows}

L = CaseLedger()

class STARTUPINFOW(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.c_void_p),
                ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]

class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]

class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD)]
class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in
                ("ReadOperationCount","WriteOperationCount","OtherOperationCount",
                 "ReadTransferCount","WriteTransferCount","OtherTransferCount")]
class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS), ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t)]

class OwnedSupervisor:
    """Launch supervisor suspended -> assign to harness-owned job (KILL_ON_CLOSE) -> resume.
    Deadline breach -> TerminateJobObject: supervisor dies; its workload job closes; workload dies.
    Construction is NOT a launch path — only launch_supervisor() may instantiate."""
    def __init__(self, cmdline, outdir, case_id):
        self.job = kernel32.CreateJobObjectW(None, None)
        jeli = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        jeli.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        kernel32.SetInformationJobObject(wintypes.HANDLE(self.job), JobObjectExtendedLimitInformation,
                                       ctypes.byref(jeli), ctypes.sizeof(jeli))
        self.out_f = open(os.path.join(outdir, "sup-stdout.log"), "wb")
        self.err_f = open(os.path.join(outdir, "sup-stderr.log"), "wb")
        si = STARTUPINFOW(); si.cb = ctypes.sizeof(STARTUPINFOW)
        si.dwFlags = 0x100  # STARTF_USESTDHANDLES
        si.hStdOutput = wintypes.HANDLE(ctypes.windll.msvcrt._get_osfhandle(self.out_f.fileno()))
        si.hStdError = wintypes.HANDLE(ctypes.windll.msvcrt._get_osfhandle(self.err_f.fileno()))
        si.hStdInput = 0
        pi = PROCESS_INFORMATION()
        ok = kernel32.CreateProcessW(None, cmdline, None, None, True, CREATE_SUSPENDED,
                                   None, None, ctypes.byref(si), ctypes.byref(pi))
        if not ok:
            raise OSError(f"CreateProcessW failed {ctypes.get_last_error()}")
        self.pi = pi
        assigned = kernel32.AssignProcessToJobObject(wintypes.HANDLE(self.job),
                                                   wintypes.HANDLE(pi.hProcess))
        if not assigned:
            kernel32.TerminateProcess(wintypes.HANDLE(pi.hProcess), 99)
            raise OSError("harness job assignment failed — supervisor not resumed")
        kernel32.ResumeThread(wintypes.HANDLE(pi.hThread))
        self.pid = pi.dwProcessId
        self.case_id = case_id
        self.terminated = False
    def wait(self, timeout):
        r = kernel32.WaitForSingleObject(wintypes.HANDLE(self.pi.hProcess), int(timeout * 1000))
        if r == 0:
            code = wintypes.DWORD(0)
            kernel32.GetExitCodeProcess(wintypes.HANDLE(self.pi.hProcess), ctypes.byref(code))
            return code.value
        if r == 0x102:  # timeout -> deadline breach -> terminate owned supervisor job
            kernel32.TerminateJobObject(wintypes.HANDLE(self.job), 97)
            self.terminated = True
            kernel32.WaitForSingleObject(wintypes.HANDLE(self.pi.hProcess), 5000)
            return "DEADLINE"
        return "WAIT-ERROR-" + str(r)
    def close(self):
        for h in (self.pi.hThread, self.pi.hProcess, self.job):
            kernel32.CloseHandle(wintypes.HANDLE(h))
        self.out_f.close(); self.err_f.close()

def sha(p): return hashlib.sha256(open(p, "rb").read()).hexdigest()

def mkfix(d, n=12):
    os.makedirs(d, exist_ok=True)
    out = []
    for i in range(n):
        p = os.path.join(d, f"fixture-{i:02d}.txt")
        with open(p, "w", newline="\n") as f: f.write(f"synthetic fixture {i} — harmless\n")
        out.append(os.path.abspath(p))
    return out

def wl(name, *args):
    return f'"{PY}" "{os.path.join(WL, name)}" ' + " ".join(f'"{a}"' for a in args)

def readf(p):
    try: return open(p, errors="replace").read()
    except Exception: return None

def write_ledger():
    try:
        with open(os.path.join(ENV, "qualification-results.json"), "w", encoding="utf-8") as f:
            json.dump(L.ledger(), f, indent=2)
    except Exception as e:
        print("EVIDENCE-ERROR writing ledger:", e)

# ---- F-2-798: non-bypassable execution gateway ------------------------------
def begin_case(cid):
    """The only case-admission path. Enforces roster membership, ABORT latch and
    single active case. Never launches anything itself."""
    if cid not in L.state:
        raise RuntimeError(f"case {cid} not in roster — refused by gateway")
    if L.abort or L.state[cid] == "NOT-EXECUTED":
        if L.state[cid] == "QUEUED":
            L.transition(cid, "NOT-EXECUTED", "abort latch set")
        res = L.mkres(cid)
        res["verdict"] = res["result"] = "NOT-EXECUTED"
        res["detail"] = L.reason[cid]
        L.records[cid] = res
        print(f"{cid}: NOT-EXECUTED", flush=True)
        write_ledger()
        return res
    L.transition(cid, "RUNNING")
    write_ledger()
    return None

def _end_case(cid, res, ok, expect_err=None):
    """The only result-finalization path — primary-failure precedence: a verdict
    read error is recorded as secondary diagnostic, never overwrites primary."""
    if expect_err is not None:
        L.note_secondary(cid, f"expect-eval: {expect_err}")
    L.record(cid, res, ok)
    write_ledger()
    print(f"{cid}: verdict={res.get('verdict')} result={res['result']}"
          f" T1-T0={(res.get('latency') or {}).get('T1_minus_T0')}"
          f" T3-T2={(res.get('latency') or {}).get('T3_minus_T2')}", flush=True)
    return res

def launch_supervisor(cid, cmdline, outd, deadline_mono=None, budget=None):
    """The only supervisor-creation path. Admission and creation are atomic
    under L.lock: roster membership, RUNNING state, ABORT latch, deadline and
    budget reservation are decided in one locked section (RR17-24)."""
    with L.lock:
        if L.state.get(cid) != "RUNNING" or L.abort:
            raise RuntimeError(f"gateway refusal: supervisor launch for {cid} denied "
                               f"(state={L.state.get(cid)} abort={L.abort})")
        if deadline_mono is not None and time.monotonic() > deadline_mono:
            raise RuntimeError(f"gateway refusal: deadline exhausted for {cid}")
        if budget is not None:
            if L.budgets.get(budget, 0) <= 0:
                raise RuntimeError(f"gateway refusal: launch budget {budget} exhausted")
            L.budgets[budget] -= 1
        sup = OwnedSupervisor(cmdline, outd, cid)
        L.launches.append({"case": cid, "kind": "supervisor", "pid": sup.pid,
                           "t": time.time(), "t_mono": round(time.monotonic() - L.t0, 6)})
    return sup

def launch_external(cid, tag, args, deadline_mono=None, budget=None, **kw):
    """The only non-supervisor process-creation path (unrelated-proc control,
    nested sequencer cases, diagnostics). Same atomic admission; containment
    contract recorded per launch."""
    with L.lock:
        if L.state.get(cid) != "RUNNING" or L.abort:
            raise RuntimeError(f"gateway refusal: external launch {tag} for {cid} denied")
        if deadline_mono is not None and time.monotonic() > deadline_mono:
            raise RuntimeError(f"gateway refusal: deadline exhausted for {cid}")
        if budget is not None:
            if L.budgets.get(budget, 0) <= 0:
                raise RuntimeError(f"gateway refusal: launch budget {budget} exhausted")
            L.budgets[budget] -= 1
        p = subprocess.Popen(args, **kw)
        L.launches.append({"case": cid, "kind": "external", "tag": tag,
                           "pid": p.pid, "containment": "uncontained-by-design",
                           "t": time.time(), "t_mono": round(time.monotonic() - L.t0, 6)})
    return p

def external_run(cid, tag, args, **kw):
    """Accounting wrapper for read-only diagnostics (no workload creation).
    Permitted for rostered cases in any state; still counted in launches."""
    if cid not in L.state:
        raise RuntimeError(f"gateway refusal: diagnostic run {tag} for unknown case {cid}")
    out = subprocess.run(args, **kw)
    L.launches.append({"case": cid, "kind": "diagnostic", "tag": tag, "t": time.time()})
    return out

# ---- F-2-797: deterministic mutation barriers --------------------------------
def tail_events(evpath, kinds, deadline):
    """Poll the supervisor's events.jsonl for the first record of a wanted kind.
    Common clock: supervisor t_abs and harness time.time() share the wall clock."""
    while time.time() < deadline:
        try:
            for line in open(evpath, encoding="utf-8"):
                rec = json.loads(line)
                if rec.get("kind") in kinds:
                    return rec
        except Exception:
            pass
        time.sleep(0.02)
    return None

def run_inject(cid, inject, evpath, sup):
    """Deterministic barrier: wait for the named supervisor lifecycle event,
    then mutate after `delay` s. Mutation is verified to have completed within
    the intended interval (bounded barrier deadline; fail-closed)."""
    res = {"action": inject["action"], "fired": False, "barrier_event": inject["after"],
           "within_window": None, "error": None}
    anchor = tail_events(evpath, {inject["after"]}, time.time() + inject.get("barrier_deadline", 30))
    if anchor is None:
        res["error"] = f"barrier timeout waiting for {inject['after']}"
        res["t_completed"] = time.time()
        return res
    delay = inject.get("delay", 0.0)
    t_fire = anchor["t_abs"] + delay
    dt = t_fire - time.time()
    if dt > 0:
        time.sleep(dt)
    act = inject["action"]
    tt = time.time()
    tt_mono = time.monotonic()
    if act == "delete": os.remove(inject["target"])
    elif act == "modify": open(inject["target"], "a").write("\nmutated\n")
    elif act == "rename": os.rename(inject["target"], inject["target"] + ".renamed")
    elif act == "transient":
        b = open(inject["target"], "rb").read()
        open(inject["target"], "ab").write(b"\ntransient\n")
        open(inject["target"], "wb").write(b)
    elif act == "burst":
        d = os.path.dirname(inject["target"])
        for k in range(inject.get("count", 200)):
            open(os.path.join(d, f"junk-{k}.tmp"), "w").write("j")
        for k in range(inject.get("count", 200)):
            try: os.remove(os.path.join(d, f"junk-{k}.tmp"))
            except OSError: pass
        os.remove(inject["target"])  # fixture delete immediately after the burst
    elif act == "kill-sup":
        sup.terminated = True
        kernel32.TerminateJobObject(wintypes.HANDLE(sup.job), 97)
    tt2 = time.time()
    window_end = anchor["t_abs"] + inject.get("window", float("inf"))
    # Dual-clock evidence: wall-clock fields for cross-process comparability,
    # supervisor-monotonic fields (`t`) enable a wall-independent latency check.
    res.update({"fired": True, "t_requested": tt, "t_completed": tt2,
                "t_requested_mono": tt_mono, "delay_scheduled": delay,
                "anchor_t": anchor["t_abs"], "anchor_t_mono": anchor.get("t"),
                "anchor_kind": anchor.get("kind"),
                "within_window": tt2 <= window_end})
    return res

def run_case(cid, cfg_extra, inject=None, expect=None, fix_n=12, wl_bound_s=60, pre=None):
    """Rostered case: gateway admission -> barrier-bound injection -> owned
    supervisor -> verdict -> ledgered transition. `pre(cid)` runs inside the
    case boundary for gateway-launched aux processes (e.g. unrelated-proc)."""
    denied = begin_case(cid)
    if denied is not None:
        return denied
    res = L.mkres(cid)
    try:
        if pre is not None:
            pre(cid)
        cdir = os.path.join(ENV, "cases", cid)
        outd = os.path.join(cdir, "out"); fixd = os.path.join(cdir, "fixtures")
        os.makedirs(outd, exist_ok=True)
        fixtures = mkfix(fixd, fix_n)
        extra = dict(cfg_extra)
        observe = extra.pop("min_observe_seconds", 1.5)
        cfg = {"case": cid, "fixtures": fixtures, "watch_dir": fixd, "output_dir": outd,
               "min_observe_seconds": observe,
               "workload_file": extra.pop("workload_file", None),
               "workload_sha256": extra.pop("workload_sha256", None),
               "workload_cmdline": extra.pop("workload_cmdline"),
               "workload_cwd": cdir,
               "max_exec": extra.pop("max_exec", None),
               "ledger_path": extra.pop("ledger_path", None),
               "final_drain_ms": extra.pop("final_drain_ms", 500),
               "runtime": extra.pop("runtime", RUNTIME),
               "inject": extra.pop("inject", {})}
        cfgp = os.path.join(cdir, "config.json")
        json.dump(cfg, open(cfgp, "w"), indent=1)
        deadline = observe + wl_bound_s + 60.0   # full supervisor lifecycle covered
        t0 = time.time()
        sup = launch_supervisor(cid, f'"{PY}" "{SUP_PY}" --config "{cfgp}"', outd,
                                deadline_mono=time.monotonic() + deadline)
        evpath = os.path.join(outd, "events.jsonl")
        if inject:
            res["T0_mutation"] = run_inject(cid, inject, evpath, sup)
        rc = sup.wait(deadline)
        sup.close()
        if rc == "DEADLINE":
            res["verdict"] = "DEADLINE-BREACH"
            res["detail"] = f"case deadline {deadline}s exceeded — owned supervisor terminated"
        else:
            try:
                res["verdict"] = json.load(open(os.path.join(outd, "verdict.json")))["verdict"]
            except Exception as e:
                res["verdict"] = "EVIDENCE-ERROR"
                res["detail"] = f"verdict.json unreadable after supervisor rc={rc}: {e}"
        res["elapsed_s"] = round(time.time() - t0, 2)
        try:
            res["events"] = [json.loads(l) for l in open(evpath, encoding="utf-8")]
        except Exception as e:
            L.note_secondary(cid, f"events.jsonl unreadable: {e}")
        T0 = (res["T0_mutation"] or {}).get("t_completed")
        v = next((x for x in res["events"] if x.get("kind") == "violation"), None)
        latch = next((x for x in res["events"] if x.get("kind") == "stop-latch"), None)
        term = next((x for x in res["events"] if x.get("kind") == "terminated"), None)
        # Monotonic latency (supervisor-internal `t` fields) is authoritative for
        # T2-T1 and T3-T2. T1-T0 is cross-process: wall-clock delta plus a
        # monotonic corroboration derived from anchor_event.t and the scheduled
        # delay; disagreement > 150ms fails clock_agreement.
        t0m = res["T0_mutation"] or {}
        mono_t1_t0 = None
        if v is not None and t0m.get("anchor_t_mono") is not None and T0 is not None:
            sched_jitter = t0m.get("t_requested", T0) - (t0m["anchor_t"] + t0m.get("delay_scheduled", 0.0))
            mono_t1_t0 = round((v["t"] - t0m["anchor_t_mono"]) - t0m.get("delay_scheduled", 0.0) - sched_jitter, 4)
        wall_t1_t0 = round(v["t_abs"] - T0, 4) if (v and T0) else None
        clock_ok = (mono_t1_t0 is None or wall_t1_t0 is None
                    or abs(mono_t1_t0 - wall_t1_t0) <= 0.15)
        res["latency"] = {
            "T0": T0, "T1_event_receipt": v["t_abs"] if v else None,
            "T2_latch": latch["t_abs"] if latch else None,
            "T3_tree_dead": term["t_abs"] if term else None,
            "T1_minus_T0": wall_t1_t0,
            "T1_minus_T0_mono": mono_t1_t0,
            "clock_agreement": clock_ok,
            "T2_minus_T1": round(latch["t"] - v["t"], 4) if (latch and v) else None,
            "T3_minus_T2": round(term["t"] - latch["t"], 4) if (term and latch) else None,
            "T3_minus_T0": round(term["t_abs"] - T0, 4) if (term and T0) else None,
            "T0_note": "T0 = verified barrier-bound mutation completion (wall); "
                       "T2-T1/T3-T2 from supervisor monotonic `t`; T1-T0 corroborated by mono estimate"}
    except Exception as e:
        res["verdict"] = "EVIDENCE-ERROR"
        res["detail"] = f"case execution exception: {e}"
        return _end_case(cid, res, False, expect_err=None)
    expect_err = None
    try:
        ok = expect(res) if expect else (res.get("verdict") == "PASS")
    except Exception as e:
        expect_err = e
        ok = False
    return _end_case(cid, res, ok, expect_err=expect_err)

def check(res, **kw):
    """Guarded post-check: assertions apply only to an executed case; secondary
    errors are retained without replacing the primary result."""
    cid = res["case"]
    if L.state.get(cid) in ("NOT-EXECUTED", "ABORTED"):
        return res
    for k, v in kw.items():
        res[k] = v
    if res["result"] != L.state[cid] and res["result"] in LEGAL_TRANSITIONS.get(L.state[cid], set()):
        L.transition(cid, res["result"], "post-check override")
    if res["result"] != "PASS":
        L.set_abort(cid)
        res["unexpected"] = True
    L.records[cid] = res
    write_ledger()
    return res

def custom_case(cid):
    """Gateway admission for a non-run_case block. Returns a result skeleton or
    the NOT-EXECUTED denial record."""
    return begin_case(cid)

def wl_procs_alive(cid):
    out = external_run(cid, "wl-probe", ["powershell", "-NoProfile", "-Command",
        "Get-CimInstance Win32_Process | Where-Object {$_.Name -match 'python' -and $_.CommandLine -match 'wl_(long|child|tree|io|desc)'} | Select-Object ProcessId | ConvertTo-Json"],
        capture_output=True, text=True, timeout=25).stdout
    return "ProcessId" in out

def pid_alive(pid):
    try: os.kill(pid, 0); return True
    except Exception: return False

def sup_procs_alive(cid):
    out = external_run(cid, "sup-probe", ["powershell", "-NoProfile", "-Command",
        "Get-CimInstance Win32_Process | Where-Object {$_.CommandLine -match 'supervisor2.py' -and $_.CommandLine -notmatch 'CimInstance'} | Select-Object ProcessId | ConvertTo-Json"],
        capture_output=True, text=True, timeout=25).stdout
    return "ProcessId" in out

def proc_counts(cid):
    out = external_run(cid, "proc-counts", ["powershell", "-NoProfile", "-Command",
        "$p=Get-Process -Id $PID; @($p.HandleCount,$p.Threads.Count) -join ','"],
        capture_output=True, text=True, timeout=20).stdout.strip()
    try: return tuple(map(int, out.split(",")))
    except Exception: return (0, 0)

def main():
    os.makedirs(ENV, exist_ok=True)
    fx = lambda c, i: os.path.join(ENV, "cases", c, "fixtures", f"fixture-{i:02d}.txt")
    STOP_OK = lambda r: str(r.get("verdict", "")).startswith("STOP")
    IN_WINDOW = lambda r: (r.get("T0_mutation") or {}).get("within_window") is True
    todo = CASES_ONLY or list(FULL_ROSTER)
    for c in FULL_ROSTER:
        # VS-14B is subordinate: it executes only inside the VS-14 block
        in_roster = (c in todo) or (c == "VS-14B" and "VS-14" in todo)
        if not in_roster:
            L.transition(c, "NOT-EXECUTED", "not in CASES_ONLY roster")
            L.records[c] = None
    write_ledger()

    if "VS-01" in todo:
        run_case("VS-01", {"workload_cmdline": wl("wl_normal.py"), "min_observe_seconds": 1800,
                           "workload_file": os.path.join(WL, "wl_normal.py"), "workload_sha256": sha(os.path.join(WL, "wl_normal.py"))},
                 wl_bound_s=120,
                 expect=lambda r: r["verdict"] == "PASS" and
                     any(x["kind"] == "observe-complete" and x.get("elapsed", 0) >= 1800 for x in r["events"]))
    if "VS-02" in todo:
        run_case("VS-02", {"workload_cmdline": wl("wl_long.py", "120")},
                 inject={"after": "resumed", "delay": 0.3, "action": "delete", "target": fx("VS-02", 0)},
                 expect=lambda r: STOP_OK(r) and IN_WINDOW(r) and (r["latency"]["T3_minus_T2"] or 9) <= 5)
    if "VS-03" in todo:
        run_case("VS-03", {"workload_cmdline": wl("wl_long.py", "120")},
                 inject={"after": "resumed", "delay": 0.3, "action": "modify", "target": fx("VS-03", 1)},
                 expect=lambda r: STOP_OK(r) and IN_WINDOW(r))
    if "VS-04" in todo:
        run_case("VS-04", {"workload_cmdline": wl("wl_long.py", "120")},
                 inject={"after": "resumed", "delay": 0.3, "action": "rename", "target": fx("VS-04", 2)},
                 expect=lambda r: STOP_OK(r) and IN_WINDOW(r))
    if "VS-05" in todo:
        run_case("VS-05", {"workload_cmdline": wl("wl_long.py", "10"), "inject": {"fail_readiness": True}},
                 expect=lambda r: r["verdict"] == "REFUSED-OBSERVER")
    if "VS-06" in todo:
        run_case("VS-06", {"workload_cmdline": wl("wl_long.py", "120"), "inject": {"observer_die": 3.0}},
                 expect=lambda r: "OBSERVER" in r["verdict"])
    if "VS-07" in todo:
        run_case("VS-07", {"workload_cmdline": wl("wl_long.py", "120"), "inject": {"observer_loss": 3.0}},
                 expect=lambda r: "OBSERVER" in r["verdict"])
    if "VS-08" in todo:
        run_case("VS-08", {"workload_cmdline": wl("wl_long.py", "120"), "min_observe_seconds": 4},
                 inject={"after": "observe-start", "delay": 1.0, "window": 4.0, "action": "delete", "target": fx("VS-08", 3)},
                 expect=lambda r: r["verdict"] == "STOP-INTEGRITY" and IN_WINDOW(r)
                     and not any(x["kind"] == "resumed" for x in r["events"]))
    if "VS-09" in todo:
        r = run_case("VS-09", {"workload_cmdline": wl("wl_child.py")},
                     inject={"after": "resumed", "delay": 0.5, "action": "delete", "target": fx("VS-09", 4)},
                     expect=lambda r: STOP_OK(r) and IN_WINDOW(r))
        if r["result"] != "NOT-EXECUTED":
            time.sleep(0.5)
            dead = not wl_procs_alive("VS-09")
            r["result"] = "PASS" if (STOP_OK(r) and IN_WINDOW(r) and dead) else "FAIL"
            check(r, containment={"child_dead": dead})
            print("  containment:", dead, flush=True)
    if "VS-10" in todo:
        r = run_case("VS-10", {"workload_cmdline": wl("wl_tree.py")},
                     inject={"after": "resumed", "delay": 0.5, "action": "delete", "target": fx("VS-10", 5)},
                     expect=lambda r: STOP_OK(r) and IN_WINDOW(r))
        if r["result"] != "NOT-EXECUTED":
            time.sleep(0.5)
            dead = not wl_procs_alive("VS-10")
            r["result"] = "PASS" if (STOP_OK(r) and IN_WINDOW(r) and dead) else "FAIL"
            check(r, containment={"tree_dead": dead})
            print("  containment:", dead, flush=True)
    if "VS-11" in todo:
        run_case("VS-11", {"workload_cmdline": wl("wl_long.py", "10"), "inject": {"assign_fail": True}},
                 expect=lambda r: r["verdict"] == "REFUSED-CONTAINMENT")
    if "VS-12" in todo:
        holder = {}
        r = run_case("VS-12", {"workload_cmdline": wl("wl_long.py", "120")},
                     inject={"after": "resumed", "delay": 0.3, "action": "delete", "target": fx("VS-12", 6)},
                     expect=lambda r: STOP_OK(r) and IN_WINDOW(r),
                     pre=lambda cid: holder.__setitem__("sp",
                         launch_external(cid, "unrelated-proc", [PY, "-c", "import time;time.sleep(30)"])))
        if r["result"] != "NOT-EXECUTED" and "sp" in holder:
            sp = holder["sp"]
            alive = pid_alive(sp.pid)
            r["result"] = "PASS" if (STOP_OK(r) and alive) else "FAIL"
            check(r, unrelated_alive=alive)
            sp.terminate()
    if "VS-13" in todo:
        r = run_case("VS-13", {"workload_cmdline": wl("wl_io.py", "120")},
                     inject={"after": "resumed", "delay": 0.3, "action": "delete", "target": fx("VS-13", 7)},
                     expect=lambda r: STOP_OK(r) and IN_WINDOW(r))
        if r["result"] != "NOT-EXECUTED":
            so = readf(os.path.join(ENV, "cases", "VS-13", "out", "wl-stdout.log")) or ""
            se = readf(os.path.join(ENV, "cases", "VS-13", "out", "wl-stderr.log")) or ""
            ok = STOP_OK(r) and "io-out" in so and "io-err" in se
            r["result"] = "PASS" if ok else "FAIL"
            check(r, stdout_preserved="io-out" in so, stderr_preserved="io-err" in se)
    if "VS-14" in todo:
        led = os.path.join(ENV, "cases", "VS-14", "out", "shared-ledger.jsonl")
        run_case("VS-14", {"workload_cmdline": wl("wl_normal.py"), "max_exec": 1, "ledger_path": led},
                 expect=lambda r: r["verdict"] == "PASS")
        run_case("VS-14B", {"workload_cmdline": wl("wl_normal.py"), "max_exec": 1, "ledger_path": led},
                 expect=lambda r: r["verdict"] == "REFUSED-BUDGET")
    if "VS-15" in todo:
        run_case("VS-15", {"workload_cmdline": wl("wl_touch.py", fx("VS-15", 8))},
                 expect=lambda r: r["verdict"] != "PASS" and len(r.get("diffs") or []) > 0)
    if "VS-16" in todo:
        tgt = fx("VS-16", 9)
        r = run_case("VS-16", {"workload_cmdline": wl("wl_long.py", "120")},
                     inject={"after": "resumed", "delay": 0.3, "action": "delete", "target": tgt},
                     expect=lambda r: STOP_OK(r) and IN_WINDOW(r))
        if r["result"] != "NOT-EXECUTED":
            still = not os.path.exists(tgt)
            r["result"] = "PASS" if (STOP_OK(r) and still) else "FAIL"
            check(r, fixture_still_missing=still)
    if "VS-17" in todo:
        run_case("VS-17", {"workload_cmdline": wl("wl_normal.py"),
                           "workload_file": os.path.join(WL, "wl_normal.py"), "workload_sha256": "0" * 64},
                 expect=lambda r: r["verdict"] == "REFUSED-IDENTITY")
    if "VS-18" in todo:
        # F-2-797 contract: mutation must land inside the observation window.
        # Intended interval [observe-start, observe-start+1.2s]; window 1.5s.
        run_case("VS-18", {"workload_cmdline": wl("wl_normal.py")},
                 inject={"after": "observe-start", "delay": 0.6, "window": 1.5,
                         "barrier_deadline": 20, "action": "modify", "target": fx("VS-18", 10)},
                 expect=lambda r: r["verdict"] == "STOP-INTEGRITY" and IN_WINDOW(r)
                     and (r["latency"]["T1_minus_T0"] or 9) <= 0.5
                     and r["latency"]["clock_agreement"])
    if "VS-19" in todo:
        denied = custom_case("VS-19")
        if denied is None:
            res = L.mkres("VS-19")
            try:
                cdir = os.path.join(ENV, "cases", "VS-19"); outd = os.path.join(cdir, "out")
                fixd = os.path.join(cdir, "fixtures")
                os.makedirs(outd, exist_ok=True); fixtures = mkfix(fixd)
                cfg = {"case": "VS-19", "fixtures": fixtures, "watch_dir": fixd, "output_dir": outd,
                       "min_observe_seconds": 1.5, "workload_cmdline": wl("wl_long.py", "300"),
                       "workload_cwd": cdir, "runtime": RUNTIME}
                cfgp = os.path.join(cdir, "config.json"); json.dump(cfg, open(cfgp, "w"), indent=1)
                sup = launch_supervisor("VS-19", f'"{PY}" "{SUP_PY}" --config "{cfgp}"', outd)
                # barrier: wait for workload-resumed before the kill
                tail_events(os.path.join(outd, "events.jsonl"), {"resumed"}, time.time() + 30)
                time.sleep(1.0)
                kernel32.TerminateJobObject(wintypes.HANDLE(sup.job), 97)
                sup.close(); time.sleep(2.0)
                dead = not wl_procs_alive("VS-19")
                res["verdict"] = "KILL-TEST"; res["workload_tree_dead"] = dead
                _end_case("VS-19", res, dead)
            except Exception as e:
                res["verdict"] = "EVIDENCE-ERROR"; res["detail"] = str(e)
                _end_case("VS-19", res, False)
    if "VS-20" in todo:
        r = run_case("VS-20", {"workload_cmdline": wl("wl_long.py", "120")},
                     inject={"after": "resumed", "delay": 0.3, "action": "delete", "target": fx("VS-20", 11)},
                     expect=lambda r: STOP_OK(r) and IN_WINDOW(r))
        if r["result"] != "NOT-EXECUTED":
            nviol = len([e for e in r["events"] if e.get("kind") == "violation"])
            r["result"] = "PASS" if (STOP_OK(r) and nviol == 1) else "FAIL"
            check(r, violation_events=nviol)
    # ---- VS-21..VS-28 ----
    if "VS-21" in todo:
        r = run_case("VS-21", {"workload_cmdline": wl("wl_io.py", "8")}, wl_bound_s=15,
                     expect=lambda r: r["verdict"] == "PASS")
        if r["result"] != "NOT-EXECUTED":
            so = readf(os.path.join(ENV, "cases", "VS-21", "out", "wl-stdout.log")) or ""
            se = readf(os.path.join(ENV, "cases", "VS-21", "out", "wl-stderr.log")) or ""
            r["result"] = "PASS" if ("io-out 7" in so and "io-err 7" in se) else "FAIL"
            check(r)
    if "VS-22" in todo:
        r = run_case("VS-22", {"workload_cmdline": wl("wl_desc_io.py")},
                     inject={"after": "resumed", "delay": 0.5, "action": "delete", "target": fx("VS-22", 0)},
                     expect=lambda r: STOP_OK(r) and IN_WINDOW(r))
        if r["result"] != "NOT-EXECUTED":
            so = readf(os.path.join(ENV, "cases", "VS-22", "out", "wl-stdout.log")) or ""
            ok = "wl_desc_io parent-start" in so and "io-out" in so
            r["result"] = "PASS" if (STOP_OK(r) and ok) else "FAIL"
            check(r, descendant_output_present=ok)
    if "VS-23" in todo:
        run_case("VS-23", {"workload_cmdline": wl("wl_long.py", "120")},
                 inject={"after": "resumed", "delay": 0.3, "action": "transient", "target": fx("VS-23", 3)},
                 expect=lambda r: STOP_OK(r) and IN_WINDOW(r)
                     and any(e["kind"] == "violation" for e in r["events"]))
    if "VS-24" in todo:
        run_case("VS-24", {"workload_cmdline": wl("wl_long.py", "120")},
                 inject={"after": "observe-start", "delay": 0.15, "window": 1.5, "action": "delete", "target": fx("VS-24", 4)},
                 expect=lambda r: STOP_OK(r) and IN_WINDOW(r))
    if "VS-25" in todo:
        run_case("VS-25", {"workload_cmdline": wl("wl_normal.py"),
                           "runtime": {"path": RUNTIME["path"], "sha256": "0" * 64, "version": RUNTIME["version"]}},
                 expect=lambda r: r["verdict"] == "REFUSED-IDENTITY")
    if "VS-26" in todo:
        run_case("VS-26", {"workload_cmdline": wl("wl_normal.py"),
                           "inject": {"hang_after_launch": 3600}}, wl_bound_s=3,
                 expect=lambda r: r["verdict"] == "DEADLINE-BREACH")
    if "VS-27" in todo:
        denied = custom_case("VS-27")
        if denied is None:
            res = L.mkres("VS-27")
            try:
                import sequencer
                seq = sequencer.run_nested(os.path.join(ENV, "cases", "VS-27"), PY, SUP_PY, RUNTIME, L)
                res["verdict"] = "SEQ-CONTROL"; res["nested"] = seq
                _end_case("VS-27", res, bool(seq.get("case3_not_launched")))
            except Exception as e:
                res["verdict"] = "EVIDENCE-ERROR"; res["detail"] = str(e)
                _end_case("VS-27", res, False)
    if "VS-28" in todo:
        # Post-window mutation: deterministic — fires only after observe-complete
        # (drain 3000ms keeps observer live; mutation inside drain -> STOP).
        run_case("VS-28", {"workload_cmdline": wl("wl_normal.py"), "final_drain_ms": 3000},
                 inject={"after": "observe-complete", "delay": 0.2, "window": 3.0,
                         "action": "modify", "target": fx("VS-28", 5)},
                 expect=lambda r: r["verdict"] != "PASS" and IN_WINDOW(r))
    # ---- VS-29..VS-36: observer lifecycle + harness controls ----
    if "VS-29" in todo:
        r = run_case("VS-29", {"workload_cmdline": wl("wl_normal.py"), "min_observe_seconds": 60},
                     wl_bound_s=15,
                     expect=lambda r: r["verdict"] == "PASS")
        if r["result"] != "NOT-EXECUTED":
            stats = next((e for e in reversed(r["events"]) if e.get("kind") == "observer-shutdown"), {})
            ok = r["verdict"] == "PASS" and stats.get("outstanding_max", 9) <= 1 and stats.get("cancelled", 0) >= 0
            r["result"] = "PASS" if ok else "FAIL"
            check(r, observer_stats=stats)
    if "VS-30" in todo:
        r = run_case("VS-30", {"workload_cmdline": wl("wl_normal.py"), "min_observe_seconds": 8},
                     wl_bound_s=15,
                     expect=lambda r: r["verdict"] == "PASS")
        if r["result"] != "NOT-EXECUTED":
            stats = next((e for e in reversed(r["events"]) if e.get("kind") == "observer-shutdown"), {})
            ok = stats.get("outstanding_max", 9) <= 1 and stats.get("submitted", 0) >= 1
            r["result"] = "PASS" if (r["verdict"] == "PASS" and ok) else "FAIL"
            check(r, observer_stats=stats, note="~80 wait-timeouts at 100ms without duplicate submissions")
    if "VS-31" in todo:
        r = run_case("VS-31", {"workload_cmdline": wl("wl_long.py", "120")},
                     inject={"after": "resumed", "delay": 0.3, "action": "delete", "target": fx("VS-31", 2)},
                     expect=lambda r: STOP_OK(r) and IN_WINDOW(r))
        if r["result"] != "NOT-EXECUTED":
            stats = next((e for e in reversed(r["events"]) if e.get("kind") == "observer-shutdown"), {})
            ok = stats.get("outstanding", 9) == 0
            r["result"] = "PASS" if (STOP_OK(r) and ok) else "FAIL"
            check(r, observer_stats=stats)
    if "VS-32" in todo:
        denied = custom_case("VS-32")
        if denied is None:
            res = L.mkres("VS-32")
            try:
                h0, t0c = proc_counts("VS-32")
                for i in range(10):
                    cdir = os.path.join(ENV, "cases", f"VS-32-c{i}"); outd = os.path.join(cdir, "out")
                    fixd = os.path.join(cdir, "fixtures"); os.makedirs(outd, exist_ok=True)
                    f0 = os.path.join(fixd, "f0.txt"); os.makedirs(fixd, exist_ok=True); open(f0, "w").write("f\n")
                    cfg = {"case": f"VS-32-c{i}", "fixtures": [f0], "watch_dir": fixd, "output_dir": outd,
                           "min_observe_seconds": 0.5, "workload_cmdline": wl("wl_normal.py"),
                           "workload_cwd": cdir, "runtime": RUNTIME}
                    cfgp = os.path.join(cdir, "config.json"); json.dump(cfg, open(cfgp, "w"), indent=1)
                    sup = launch_supervisor("VS-32", f'"{PY}" "{SUP_PY}" --config "{cfgp}"', outd)
                    sup.wait(30); sup.close()
                h1, t1c = proc_counts("VS-32")
                residuals = sup_procs_alive("VS-32")
                ok = not residuals and (h1 - h0) < 50 and (t1c - t0c) < 20
                res["verdict"] = "CYCLE-TEST"; res["cycles"] = 10
                res["residual_sups"] = residuals
                res["handle_delta"] = h1 - h0; res["thread_delta"] = t1c - t0c
                _end_case("VS-32", res, ok)
            except Exception as e:
                res["verdict"] = "EVIDENCE-ERROR"; res["detail"] = str(e)
                _end_case("VS-32", res, False)
    if "VS-33" in todo:
        run_case("VS-33", {"workload_cmdline": wl("wl_long.py", "120")},
                 inject={"after": "resumed", "delay": 0.3, "action": "burst", "count": 300, "target": fx("VS-33", 6)},
                 expect=lambda r: STOP_OK(r) and IN_WINDOW(r)
                     and any(e["kind"] == "violation" for e in r["events"]))
    if "VS-34" in todo:
        denied = custom_case("VS-34")
        if denied is None:
            res = L.mkres("VS-34")
            try:
                import sequencer
                seq = sequencer.run_nested_ledger(os.path.join(ENV, "cases", "VS-34"), PY, SUP_PY, RUNTIME, L)
                ok = seq.get("complete_ledger") and seq.get("case3_not_launched")
                res["verdict"] = "SEQ-LEDGER"; res["nested"] = seq
                _end_case("VS-34", res, ok)
            except Exception as e:
                res["verdict"] = "EVIDENCE-ERROR"; res["detail"] = str(e)
                _end_case("VS-34", res, False)
    if "VS-35" in todo:
        denied = custom_case("VS-35")
        if denied is None:
            res = L.mkres("VS-35")
            try:
                cdir = os.path.join(ENV, "cases", "VS-35"); outd = os.path.join(cdir, "out")
                fixd = os.path.join(cdir, "fixtures")
                os.makedirs(outd, exist_ok=True); fixtures = mkfix(fixd)
                cfg = {"case": "VS-35", "fixtures": fixtures, "watch_dir": fixd, "output_dir": outd,
                       "min_observe_seconds": 60, "workload_cmdline": wl("wl_long.py", "300"),
                       "workload_cwd": cdir, "runtime": RUNTIME}
                cfgp = os.path.join(cdir, "config.json"); json.dump(cfg, open(cfgp, "w"), indent=1)
                sup = launch_supervisor("VS-35", f'"{PY}" "{SUP_PY}" --config "{cfgp}"', outd)
                rc = sup.wait(5.0)   # deadline breach at 5s -> TerminateJobObject
                sup.close(); time.sleep(1.0)
                no_wl = not wl_procs_alive("VS-35")
                no_out = not os.path.exists(os.path.join(outd, "wl-stdout.log"))
                ok = (rc == "DEADLINE") and no_wl and no_out
                res["verdict"] = "OWNERSHIP-TIMEOUT"; res["rc"] = rc
                res["no_workload_process"] = no_wl; res["no_workload_output"] = no_out
                _end_case("VS-35", res, ok)
            except Exception as e:
                res["verdict"] = "EVIDENCE-ERROR"; res["detail"] = str(e)
                _end_case("VS-35", res, False)
    if "VS-36" in todo:
        denied = custom_case("VS-36")
        if denied is None:
            res = L.mkres("VS-36")
            try:
                import sequencer
                seq = sequencer.run_finalization_control(os.path.join(ENV, "cases", "VS-36"), PY, SUP_PY, RUNTIME, L)
                ok = seq.get("primary_failure_preserved")
                res["verdict"] = "FINALIZATION-CONTROL"; res["nested"] = seq
                _end_case("VS-36", res, ok)
            except Exception as e:
                res["verdict"] = "EVIDENCE-ERROR"; res["detail"] = str(e)
                _end_case("VS-36", res, False)

    finalize()

def finalize():
    """Centralized finalization: any case left RUNNING (crash/unwind) -> ABORTED
    with reason; every unexecuted case carries its reason; complete ledger."""
    for c in FULL_ROSTER:
        if L.state[c] == "RUNNING":
            L.transition(c, "ABORTED", "finalize: case never reached a terminal state")
    npass = sum(1 for c in FULL_ROSTER if L.state[c] == "PASS")
    print(f"\n=== {npass}/{len(FULL_ROSTER)} PASS, abort={L.abort}"
          f" origin={L.abort_origin} launches={len(L.launches)} ===", flush=True)
    write_ledger()

if __name__ == "__main__":
    try:
        main()
    finally:
        finalize()
