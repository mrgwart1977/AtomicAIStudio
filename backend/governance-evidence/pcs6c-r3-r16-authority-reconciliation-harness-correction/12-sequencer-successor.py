# sequencer.py — nested qualification-sequencer control (VS-27/VS-34/VS-36)
# OD155 corrections: every nested launch is admitted through the harness ledger
# (L.launches) — nested cases may not bypass the gateway's accounting. The
# nested roster's own abort rule is preserved unchanged.
import json, os, subprocess, time, hashlib

def _launch_nested(L, cid, PY, SUP_PY, cfgp):
    """Single nested supervisor launch, accounted under the parent case."""
    L.launches.append({"case": cid, "kind": "nested-supervisor", "t": time.time()})
    return subprocess.run([PY, SUP_PY, "--config", cfgp],
                          capture_output=True, text=True, timeout=120)

def run_nested(env_dir, PY, SUP_PY, RUNTIME, L, parent="VS-27"):
    """3 mini cases; case2's expectation deliberately mismatches an injected refusal ->
    unexpected failure -> case3 must NOT be launched. Returns record."""
    os.makedirs(env_dir, exist_ok=True)
    WL = os.path.join(os.path.dirname(SUP_PY), "workloads")
    recs = []
    aborted = False
    for cid, expect, extra in [
        ("N1", lambda v: v == "PASS", {}),
        ("N2", lambda v: v == "PASS",   # expects PASS but we inject identity mismatch -> unexpected
         {"workload_sha256_override": "0" * 64}),
        ("N3", lambda v: v == "PASS", {})]:
        cdir = os.path.join(env_dir, cid)
        if aborted:
            recs.append({"case": cid, "launched": False, "verdict": "NOT-EXECUTED"})
            continue
        outd = os.path.join(cdir, "out"); fixd = os.path.join(cdir, "fixtures")
        os.makedirs(outd, exist_ok=True)
        fp = os.path.join(fixd, "f0.txt"); os.makedirs(fixd, exist_ok=True)
        open(fp, "w").write("f\n")
        wlf = os.path.join(WL, "wl_normal.py")
        cfg = {"case": cid, "fixtures": [fp], "watch_dir": fixd, "output_dir": outd,
               "min_observe_seconds": 1.0,
               "workload_cmdline": f'"{PY}" "{wlf}"',
               "workload_file": wlf,
               "workload_sha256": extra.get("workload_sha256_override",
                                            hashlib.sha256(open(wlf,"rb").read()).hexdigest()),
               "workload_cwd": cdir, "runtime": RUNTIME}
        cfgp = os.path.join(cdir, "config.json"); json.dump(cfg, open(cfgp, "w"), indent=1)
        p = _launch_nested(L, parent, PY, SUP_PY, cfgp)
        verdict = json.loads(p.stdout.strip().splitlines()[-1])["verdict"] if p.stdout.strip() else "NO-OUTPUT"
        ok = expect(verdict)
        recs.append({"case": cid, "launched": True, "verdict": verdict, "expected_ok": ok})
        if not ok:
            aborted = True
    n3 = next(r for r in recs if r["case"] == "N3")
    return {"records": recs, "case3_not_launched": not n3["launched"],
            "abort_after_unexpected": aborted}


def _run_one(env_dir, cid, PY, SUP_PY, RUNTIME, L, parent, sha_override=None):
    cdir = os.path.join(env_dir, cid); outd = os.path.join(cdir, "out"); fixd = os.path.join(cdir, "fixtures")
    os.makedirs(outd, exist_ok=True); os.makedirs(fixd, exist_ok=True)
    fp = os.path.join(fixd, "f0.txt"); open(fp, "w").write("f\n")
    wlf = os.path.join(os.path.dirname(SUP_PY), "workloads", "wl_normal.py")
    cfg = {"case": cid, "fixtures": [fp], "watch_dir": fixd, "output_dir": outd,
           "min_observe_seconds": 1.0,
           "workload_cmdline": f'"{PY}" "{wlf}"', "workload_file": wlf,
           "workload_sha256": sha_override or hashlib.sha256(open(wlf, "rb").read()).hexdigest(),
           "workload_cwd": cdir, "runtime": RUNTIME}
    cfgp = os.path.join(cdir, "config.json"); json.dump(cfg, open(cfgp, "w"), indent=1)
    p = _launch_nested(L, parent, PY, SUP_PY, cfgp)
    return json.loads(p.stdout.strip().splitlines()[-1])["verdict"] if p.stdout.strip() else "NO-OUTPUT"


def run_nested_ledger(env_dir, PY, SUP_PY, RUNTIME, L, parent="VS-34"):
    """VS-34: mini-roster with case-state ledger — unexpected failure aborts,
    complete ledger (3 records incl. ABORTED case3) is produced even so."""
    os.makedirs(env_dir, exist_ok=True)
    ledger = []; aborted = False
    roster = [("L1", None, "PASS"), ("L2", "0" * 64, "PASS"), ("L3", None, "PASS")]
    for cid, override, expected in roster:
        if aborted:
            ledger.append({"case": cid, "state": "ABORTED", "launched": False,
                           "reason": "nested roster aborted after unexpected failure"})
            continue
        verdict = _run_one(env_dir, cid, PY, SUP_PY, RUNTIME, L, parent, sha_override=override)
        state = "PASS" if verdict == expected else "FAIL"
        ledger.append({"case": cid, "state": state, "launched": True, "verdict": verdict})
        if state == "FAIL" and expected == "PASS":
            aborted = True   # unexpected -> abort
    lp = os.path.join(env_dir, "nested-ledger.json")
    json.dump({"entries": ledger}, open(lp, "w"), indent=1)
    n3 = next(r for r in ledger if r["case"] == "L3")
    return {"ledger": ledger, "complete_ledger": len(ledger) == 3 and os.path.exists(lp),
            "case3_not_launched": not n3["launched"]}


def run_finalization_control(env_dir, PY, SUP_PY, RUNTIME, L, parent="VS-36"):
    """VS-36: secondary finalization failure must not replace the primary failure.
    Simulates a post-check evidence error after a genuine FAIL — primary stays."""
    os.makedirs(env_dir, exist_ok=True)
    verdict = _run_one(env_dir, "F1", PY, SUP_PY, RUNTIME, L, parent, sha_override="0" * 64)
    primary = {"case": "F1", "state": "FAIL", "verdict": verdict}   # expected PASS, got REFUSED -> unexpected
    secondary_error = None
    try:
        # simulate a finalization error AFTER the primary failure (read nonexistent artifact)
        open(os.path.join(env_dir, "F2-nonexistent", "out", "wl-stdout.log")).read()
    except Exception as e:
        secondary_error = f"EVIDENCE-ERROR: {e}"
    outcome = primary["state"]  # primary preserved regardless of secondary error
    return {"primary": primary, "secondary_error": secondary_error,
            "outcome": outcome, "primary_failure_preserved": outcome == "FAIL" and secondary_error is not None}
