"""ECG runner: controlled synthetic direct-child execution only.

Orchestrates validated authorization -> initialized namespace -> atomic
reservation -> single-use launch ownership -> direct argv execution
(shell=False, explicit cwd/env) -> bounded output collection -> monotonic
timeout -> bounded terminate/kill escalation -> output finalization ->
verified terminal record -> receipt.

Unsupported: detached/daemon children, multi-process trees, general
engineering command execution, production execution. ECG-PCT containment
remains a mandatory prerequisite before REHP-1E operational adoption.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
import time

from . import budget_ledger, ecg_spec, input_profile as _ip
from . import execution_custody as _custody
from . import lineage as _leng
from . import publication

_TERMINATE_GRACE = 5.0
_KILL_GRACE = 5.0
_READ_JOIN_BOUND = 5.0
_SOURCE_OBS_TIMEOUT = 10.0


class RunnerRefused(Exception):
    """Pre-launch refusal (authorization, identity, sensitivity, capacity)."""


# Independent disposition dimensions; acceptance is always NOT_EVALUATED.
def _dispositions() -> dict:
    return {
        "authorization": "REFUSED",
        "reservation": "NONE",
        "execution": "NOT_LAUNCHED",
        "exit_status": "UNAVAILABLE",
        "output_custody": "NONE",
        "cleanup": "UNCERTAIN",
        "publication": "NONE",
        "acceptance": "NOT_EVALUATED",
    }


def _json_bytes(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _publish_record(ns_dir: str, subdir: str, exec_id: str, record: dict, root_real: str) -> dict:
    dest_dir = os.path.join(ns_dir, subdir)
    dest = os.path.join(dest_dir, f"{exec_id}.json")
    body = _json_bytes(record)
    tmp = publication.create_temp(dest_dir, f"{subdir[:3]}-", body, max_bytes=65536)
    try:
        return publication.publish_final(tmp, dest, root_real)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _publish_bytes(ns_dir: str, exec_id: str, name: str, data: bytes, root_real: str) -> dict:
    outdir = os.path.join(ns_dir, "outputs", exec_id)
    os.makedirs(outdir, exist_ok=True)
    dest = os.path.join(outdir, name)
    tmp = publication.create_temp(outdir, f"{name}-", data, max_bytes=len(data) + 1)
    try:
        return publication.publish_final(tmp, dest, root_real)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _verify_source_observation(spec: dict) -> dict | None:
    """Optional bounded read-only source observation. When the spec carries
    a candidate.repo + candidate.parent, run an allowlisted bounded git
    observation: `git -C <repo> cat-file -p <commit>` to check the recorded
    parent matches actual. Returns observation dict or None. Never treated
    as continuous custody; observation-point identity only."""
    cand = spec.get("candidate") or {}
    repo = cand.get("repo")
    commit = cand.get("commit")
    parent = cand.get("parent")
    if not repo or not commit or not parent:
        return None
    out = subprocess.run(
        ["git", "-C", repo, "cat-file", "-p", commit],
        shell=False,
        capture_output=True,
        timeout=_SOURCE_OBS_TIMEOUT,
        text=True,
    )
    if out.returncode != 0:
        raise RunnerRefused(f"source observation failed for {commit}")
    observed_parents = [
        l.split(" ", 1)[1]
        for l in out.stdout.splitlines()
        if l.startswith("parent ")
    ]
    if parent not in observed_parents:
        raise RunnerRefused(
            f"candidate parent mismatch: expected {parent} in {observed_parents}"
        )
    return {"commit": commit, "observed_parents": observed_parents}


def _reader(stream, sink: dict, bound: int, start_offset: int = 0) -> None:
    """Bounded reader: appends at most `bound` bytes total, then drains
    and discards without blocking the wrapper."""
    try:
        while True:
            chunk = stream.read(4096)
            if not chunk:
                return
            if len(sink["data"]) < bound:
                keep = bound - len(sink["data"])
                sink["data"] += chunk[:keep]
                if len(chunk) > keep:
                    sink["truncated"] = True
            else:
                sink["truncated"] = True
    except (OSError, ValueError):
        return


def execute(spec: dict, lock_timeout: float | None = None) -> dict:
    """Execute one authorized synthetic direct-child run.

    Returns a result record with independent disposition dimensions and
    evidence identities. Never raises for child-level failures (those are
    observed dispositions); raises RunnerRefused only for pre-launch
    refusal before any reservation is committed, and ledger exceptions
    before launch ownership exists.
    """
    result = {
        "exec_id": None,
        "dispositions": _dispositions(),
        "exit_code": None,
        "artifacts": {"outputs": [], "terminal": None, "receipt": None},
        "observations": {},
        "errors": [],
    }
    disp = result["dispositions"]

    # 1. Validate authorization (ECG spec).
    try:
        validated = ecg_spec.validate_authorization(spec)
    except ecg_spec.SpecRejected as e:
        result["errors"].append(f"authorization refused: {e}")
        return result
    spec_n = validated["spec"]
    digest = validated["digest"]
    result["exec_id"] = spec_n["exec_id"]
    disp["authorization"] = "VALID"
    root_real = os.path.realpath(spec_n["evidence_root"])
    ns_dir = budget_ledger.namespace_dir(
        spec_n["evidence_root"], spec_n["authorization_id"], digest
    )

    # 2. Namespace must already be initialized (ECG-R13: ordinary
    #    execution never initializes).
    if not os.path.lexists(os.path.join(ns_dir, "namespace.json")):
        result["errors"].append("namespace not initialized")
        disp["authorization"] = "REFUSED"
        return result

    limits = spec_n.get("limits", {})
    out_bound = limits.get("stdout_bytes", 1048576)
    err_bound = limits.get("stderr_bytes", 1048576)
    needed = out_bound + err_bound + 16384
    lt = lock_timeout if lock_timeout is not None else float(
        limits.get("lock_timeout_seconds", 30)
    )

    # 3. Pre-launch source + executable identity checks.
    try:
        obs = _verify_source_observation(spec_n)
        if obs:
            result["observations"]["source"] = obs
        exe = spec_n["executable"]
        if not os.path.isfile(exe):
            raise RunnerRefused("executable not found")
        if not os.path.isabs(exe):
            raise RunnerRefused("executable must be absolute")
        sens = spec_n.get("sensitivity", {})
        ae = sens.get("allowed_env")
        if ae is not None and set(spec_n.get("env", {})) - set(ae):
            raise RunnerRefused("env outside allowed scope")
    except (RunnerRefused, subprocess.SubprocessError, OSError) as e:
        result["errors"].append(f"pre-launch refused: {e}")
        disp["authorization"] = "REFUSED"
        return result

    # 4. Reserve (lock + capacity inside ledger).
    try:
        ownership = budget_ledger.reserve(
            validated,
            needed_evidence_bytes=min(needed, limits.get("total_evidence_bytes", needed)),
            lock_timeout=lt,
        )
    except budget_ledger.LedgerError as e:
        result["errors"].append(f"reservation refused: {type(e).__name__}: {e}")
        disp["reservation"] = "REFUSED"
        return result
    disp["reservation"] = "COMMITTED"
    nonce = ownership.operation_nonce

    # 5. Launch authorized child (direct argv, shell=False, explicit
    #    cwd + env allowlist only — ambient environment never inherited).
    #    v2 lineage-bound specs launch inside the lineage-scoped fence:
    #    shared-state recheck + consume + creation + launch record under
    #    root->namespace lock order (ECG-R33). v1 keeps the legacy path.
    argv = [spec_n["executable"]] + list(spec_n["argv"])
    env = dict(spec_n.get("env", {}))

    def _create() -> dict:
        prof = spec_n.get("input_profile")
        if prof is not None:
            try:
                obs = _ip.verify_observation_point(
                    prof["input_path"], prof["input_sha256"]
                )
                result["observations"]["input_profile"] = obs
            except _ip.ProfileRejected as e:
                return {"proc": None, "pid": None, "error": str(e), "refused": True}
        try:
            p = subprocess.Popen(
                argv,
                shell=False,
                cwd=spec_n["cwd"],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            return {"proc": p, "pid": p.pid, "error": None}
        except (OSError, subprocess.SubprocessError) as e:
            return {"proc": None, "pid": None, "error": str(e)}

    try:
        fenced = budget_ledger.launch_fence(
            validated, ownership, _create, lock_timeout=lt
        )
    except budget_ledger.LedgerError as e:
        # Post-reservation refusal: the committed reservation is now a
        # durable unresolved obligation (ECG-R38) — scope blocks until
        # independently authorized reconciliation.
        result["errors"].append(f"launch fence refused: {type(e).__name__}: {e}")
        disp["execution"] = "REFUSED"
        return result

    created = fenced["created"]
    if fenced.get("launch") is not None:
        result["observations"]["launch_record"] = fenced["launch"]
    proc = created.get("proc")
    if created.get("refused"):
        disp["execution"] = "REFUSED"
        result["errors"].append(f"launch refused: {created['error']}")
        _finalize(result, spec_n, ns_dir, root_real, None, None, disp)
        return result
    if proc is None:
        disp["execution"] = "FAILED_TO_LAUNCH"
        result["errors"].append(f"launch failed: {created.get('error')}")
        # Reservation remains committed (consumed, no refund); publish
        # terminal recording the failure.
        _finalize(result, spec_n, ns_dir, root_real, None, None, disp)
        return result
    disp["execution"] = "LAUNCHED"

    # 6. Bounded output collection with monotonic timeout.
    timeout = spec_n["timeout_seconds"]
    sinks = {
        "stdout": {"data": b"", "truncated": False, "bound": out_bound},
        "stderr": {"data": b"", "truncated": False, "bound": err_bound},
    }
    t_out = threading.Thread(
        target=_reader, args=(proc.stdout, sinks["stdout"], out_bound), daemon=True
    )
    t_err = threading.Thread(
        target=_reader, args=(proc.stderr, sinks["stderr"], err_bound), daemon=True
    )
    t_out.start()
    t_err.start()
    deadline = time.monotonic() + timeout
    timed_out = False
    while proc.poll() is None:
        if time.monotonic() >= deadline:
            timed_out = True
            break
        time.sleep(0.02)
    if timed_out:
        disp["execution"] = "TIMEOUT"
        # Bounded terminate -> kill escalation.
        try:
            proc.terminate()
            proc.wait(timeout=_TERMINATE_GRACE)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.wait(timeout=_KILL_GRACE)
            except (subprocess.TimeoutExpired, OSError):
                disp["cleanup"] = "UNCERTAIN_ORPHAN_RISK"
        except OSError:
            pass
        if proc.poll() is None:
            disp["cleanup"] = "UNCERTAIN_ORPHAN_RISK"
        else:
            disp["cleanup"] = "CLEAN"
    else:
        disp["execution"] = "OBSERVED_EXIT"
        disp["cleanup"] = "CLEAN"

    if proc.returncode is not None:
        result["exit_code"] = proc.returncode
        disp["exit_status"] = "OBSERVED"
        if timed_out:
            disp["execution"] = "TIMEOUT"
    # Bounded join on readers — inherited handles can keep pipes open
    # after child exit; never join unboundedly.
    join_deadline = min(
        float(limits.get("cleanup_seconds", 60)), _READ_JOIN_BOUND
    )
    for t in (t_out, t_err):
        t.join(timeout=join_deadline)
    if t_out.is_alive() or t_err.is_alive():
        disp["cleanup"] = "UNCERTAIN_ORPHAN_RISK"
        result["observations"]["output_handles"] = "inherited retention; bounded wait exceeded"
        if t_out.is_alive():
            sinks["stdout"]["join_exceeded"] = True
        if t_err.is_alive():
            sinks["stderr"]["join_exceeded"] = True

    _finalize(result, spec_n, ns_dir, root_real, sinks, proc, disp)
    _maybe_engage_stop(result, spec_n, root_real, disp)
    return result


def _maybe_engage_stop(result, spec_n, root_real, disp) -> None:
    """Declared stop trigger (v2): when the spec declares a trigger whose
    condition matches the observed disposition, publish a committed stop
    record. Detection != publication: the recorded disposition is the
    detection event; the stop record is the engagement. Failure to publish
    is recorded, never silently claimed."""
    trig = spec_n.get("stop_trigger")
    lin = spec_n.get("lineage")
    if not trig or not lin:
        return
    fired = []
    if "nonzero_exit" in trig["on"] and (result["exit_code"] or 0) != 0:
        fired.append("nonzero_exit")
    if "timeout" in trig["on"] and disp["execution"] == "TIMEOUT":
        fired.append("timeout")
    if "launch_failed" in trig["on"] and disp["execution"] in (
        "FAILED_TO_LAUNCH",
        "REFUSED",
    ):
        fired.append("launch_failed")
    if not fired:
        return
    try:
        rec = _leng.engage_stop(
            root_real,
            lin["root_id"],
            stop_id=f"stop-{spec_n['exec_id']}",
            scope=trig.get("scope", "lineage"),
            reason=trig.get("reason") or ",".join(fired),
            triggering_exec=spec_n["exec_id"],
        )
        result["observations"]["stop"] = {
            "engaged": True,
            "triggers": fired,
            "path": rec.get("path"),
        }
    except _leng.LineageError as e:
        result["observations"]["stop"] = {
            "engaged": False,
            "triggers": fired,
            "error": f"stop publication failed: {e}",
        }


def _stream_custody(sink, pub, sensitivity_class: str) -> dict:
    """Orthogonal per-stream custody dimensions (ECG-R11-amend).
    Capture records carry metadata only; restricted streams never carry
    raw bytes and low-entropy digests are withheld."""
    if sink is None:
        return {
            "completeness": "not-observed",
            "termination": "never-started",
            "sensitivity": "unknown",
            "representation": "none",
            "availability": "unavailable",
            "publication": "not-attempted",
            "observed_bytes": 0,
            "retained_bytes": 0,
            "omitted_bytes": None,
            "bound_bytes": 0,
            "sha256": None,
            "error": None,
        }
    data = sink["data"]
    truncated = sink["truncated"]
    published = pub is not None
    entropy_ok = len(set(data)) >= 16
    return {
        "completeness": (
            "bounded-truncated-declared" if truncated else "complete"
        ),
        "termination": (
            "handle-retention" if sink.get("join_exceeded") else "eof-clean"
        ),
        "sensitivity": sensitivity_class,
        "representation": (
            "original-bytes" if published else "digest-only"
            if entropy_ok else "metadata-only"
        ),
        "availability": "published" if published else "unavailable",
        "publication": "committed" if published else "failed",
        "observed_bytes": len(data),
        "retained_bytes": len(data) if published else 0,
        "omitted_bytes": None,
        "bound_bytes": sink.get("bound", 0),
        "sha256": (
            hashlib.sha256(data).hexdigest()
            if (published or entropy_ok) and len(data)
            else None
        ),
        "error": None if published else "output publication failed",
    }


def _publish_terminal_custody(result, spec_n, ns_dir, root_real, sinks,
                              proc, disp, sens, artifacts) -> dict | None:
    """Custody records inside the terminal critical section (caller holds
    the namespace lock): exit observation -> output capture. Returns the
    custody reference block embedded in ecg-terminal/v2, or None when all
    custody publications failed (partial custody is recorded, never
    faked). Publication failures are recorded as errors; a conflicting
    existing record is refused, never replaced."""
    exec_id = spec_n["exec_id"]
    try:
        seq = _custody.next_sequence(ns_dir, exec_id)
    except _custody.CustodyError as e:
        result["errors"].append(f"custody sequence failed: {e}")
        return None

    # Actual process-exit observation (ECG-R45): method + value or
    # first-class UNKNOWN; never inferred from output content.
    if proc is None:
        method, value, state = "creation-failed", None, "not-applicable"
    elif proc.returncode is None:
        method, value, state = "unavailable", None, "unknown"
    elif disp["execution"] == "TIMEOUT":
        method, value, state = "terminated", proc.returncode, "observed"
    else:
        method, value, state = "proc-returncode", proc.returncode, "observed"
    exit_ref = None
    try:
        exit_pub = _custody.publish_exit_observation(
            ns_dir, exec_id, method, value, state, seq, root_real
        )
        exit_ref = exit_pub.get("path")
        seq += 1
    except (_custody.CustodyError, publication.PublicationError,
            OSError) as e:
        result["errors"].append(f"exit-observation publication failed: {e}")

    restricted = bool(sens.get("restricted_output", False))
    sens_class = "restricted" if restricted else "public"
    outputs = {o["path"].rsplit(os.sep, 1)[-1]: o for o in artifacts["outputs"]}
    streams = {}
    for name in ("stdout", "stderr"):
        sink = sinks.get(name) if sinks is not None else None
        streams[name] = _stream_custody(
            sink, outputs.get(name), sens_class
        )
    capture_ref = None
    try:
        cap_pub = _custody.publish_capture(
            ns_dir, exec_id, streams, seq, root_real
        )
        capture_ref = cap_pub.get("path")
        seq += 1
    except (_custody.CustodyError, publication.PublicationError,
            OSError) as e:
        result["errors"].append(f"output-capture publication failed: {e}")

    if exit_ref is None and capture_ref is None:
        return None
    return {
        "occurrence": os.path.join(ns_dir, "occurrences", f"{exec_id}.json"),
        "exit_observation": exit_ref,
        "capture": capture_ref,
        "sequence": seq,
        "terminal_scope": "evidence-preservation",
    }


def _finalize(result, spec_n, ns_dir, root_real, sinks, proc, disp) -> None:
    """Finalize outputs -> publish terminal -> verify -> receipt (ECG-R11).
    Preserves all successfully published artifacts; partial custody is
    recorded, never faked. No multi-file atomicity is claimed."""
    artifacts = result["artifacts"]
    custody_states = []
    is_v2 = spec_n.get("lineage") is not None

    if sinks is not None:
        for name in ("stdout", "stderr"):
            sink = sinks[name]
            try:
                pub = _publish_bytes(
                    ns_dir, spec_n["exec_id"], name, sink["data"], root_real
                )
                rec = dict(pub)
                rec["truncated"] = sink["truncated"]
                artifacts["outputs"].append(rec)
                custody_states.append("PARTIAL" if sink["truncated"] else "OK")
            except publication.PublicationError as e:
                custody_states.append("FAILED")
                result["errors"].append(f"{name} publication failed: {e}")

    if sinks is None:
        disp["output_custody"] = "NONE"
    elif all(s == "OK" for s in custody_states):
        disp["output_custody"] = "COMPLETE"
    elif all(s == "FAILED" for s in custody_states):
        disp["output_custody"] = "FAILED"
    elif any(s == "FAILED" for s in custody_states) or any(
        s == "PARTIAL" for s in custody_states
    ):
        disp["output_custody"] = "PARTIAL"

    sens = spec_n.get("sensitivity", {})
    argv_public = not sens.get("sensitive_args", False)

    # Terminal evidence coordination (ECG-R48): a single bounded
    # namespace-lock critical section covering custody records, terminal
    # and receipt for v2 executions. Namespace scope only — the root lock
    # is never acquired here and no lock spans process lifetime.
    term_lock = None
    if is_v2:
        term_lock = budget_ledger.NamespaceLock(ns_dir)
        term_lock.acquire()
    try:
        custody_refs = None
        if is_v2:
            custody_refs = _publish_terminal_custody(
                result, spec_n, ns_dir, root_real, sinks, proc, disp,
                sens, artifacts
            )

        terminal = {
            "schema": "ecg-terminal/v2" if is_v2 else "ecg-terminal/v1",
            "exec_id": spec_n["exec_id"],
            "authorization_id": spec_n["authorization_id"],
            "authorization_digest": spec_n["authorization_digest"],
            "dispositions": dict(disp),
            "exit_code": result["exit_code"],
            "argv": spec_n["argv"] if argv_public else "<redacted>",
            "argv_digest": None
            if argv_public
            else hashlib.sha256(
                _json_bytes(spec_n["argv"])
            ).hexdigest(),
            "artifacts": {
                "outputs": [
                    {"path": o["path"], "sha256": o["sha256"], "size": o["size"]}
                    for o in artifacts["outputs"]
                ],
            },
            "errors": list(result["errors"]),
            "terminal_utc": time.time(),
        }
        if custody_refs is not None:
            terminal["custody"] = custody_refs
        # A terminal record must associate verified finalized output identities;
        # it is refused structurally when custody should exist but nothing was
        # published AND execution was observed (the outputs are mandatory).
        mandatory_missing = (
            sinks is not None
            and disp["output_custody"] in ("FAILED",)
            and disp["execution"] in ("OBSERVED_EXIT", "TIMEOUT")
        )
        try:
            artifacts["terminal"] = _publish_record(
                ns_dir, "terminal", spec_n["exec_id"], terminal, root_real
            )
            # Verify the committed terminal record independently.
            with open(artifacts["terminal"]["path"], "rb") as f:
                back = json.loads(f.read().decode("utf-8"))
            if back != terminal:
                raise publication.PublicationRefused("terminal verify mismatch")
            disp["publication"] = "COMMITTED" if not mandatory_missing else "PARTIAL"
            if mandatory_missing:
                result["errors"].append(
                    "terminal published with mandatory output associations missing"
                )
        except (publication.PublicationError, OSError, json.JSONDecodeError) as e:
            disp["publication"] = "FAILED"
            result["errors"].append(f"terminal publication failed: {e}")

        # Receipt associates the verified terminal identity only.
        if artifacts["terminal"] is not None:
            receipt = {
                "schema": "ecg-receipt/v1",
                "exec_id": spec_n["exec_id"],
                "terminal": {
                    "path": artifacts["terminal"]["path"],
                    "sha256": artifacts["terminal"]["sha256"],
                    "size": artifacts["terminal"]["size"],
                },
                "reservation": os.path.join(
                    ns_dir, "reservations", f"{spec_n['exec_id']}.json"
                ),
                "dispositions": dict(disp),
            }
            try:
                artifacts["receipt"] = _publish_record(
                    ns_dir, "receipts", spec_n["exec_id"], receipt, root_real
                )
            except (publication.PublicationError, OSError) as e:
                result["errors"].append(f"receipt publication failed: {e}")
    finally:
        if term_lock is not None:
            term_lock.release()
