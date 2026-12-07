"""Governed CI-operation custody (REHP-1B-H3-II; ECG-R50/R51/R52).

Create-only binding / submission-marker / outcome / inherited-eligibility /
artifact-occurrence / late-association records for governed CI recovery
operations. CI records form an independent custody commitment class under

    evidence_root/ci_custody/<root_id>/<ns_id>/
        bindings/<binding_id>.json
        associations/<association_id>.json   (incl. submission markers)
        outcomes/<binding_id>.json
        artifact_occurrences/<occurrence_id>.json
        lock                                namespace-scope lock file

with inherited-eligibility grants and single-use consumption markers at
lineage root scope (lineage/<root_id>/ci_eligibility/, +2 lineage slots).

Locking: binding and submission-marker publish inside a bounded
root.lock -> ns.lock section (root.lock first; stops/revocations/expiry/
unresolved-obligation prechecks inside the section). The marker commit is
the controlling linearization for submission initiation: a committed
stop or revocation engaged before marker acquisition always wins; a
marker committed first legitimately precedes a later stop — no
retroactive prevention is claimed for an external submission already
initiated. Actual initiation is a caller-supplied action performed
outside all locks; outcome and later-association publication hold the
namespace lock only and never span an external wait.

Capacity: each governed CI operation reserves the full
CI_CUSTODY_HEADROOM class (28 bounded records) as a durable outstanding
obligation from binding commit until outcome commit. Outstanding
obligations are durable committed state; the CI physical domain is
disjoint from execution namespace accounting in both directions.

Records are evaluator inputs only: no submission, recovery, continuation
or acceptance authority; no real external dispatch; no automatic
refunds; no unbounded growth; fail closed on any doubt.
"""

from __future__ import annotations

import json
import os
import time

from . import budget_ledger, lineage, publication, temporal

BINDING_SCHEMA = "ecg-ci-recovery-binding/v1"
OUTCOME_SCHEMA = "ecg-ci-recovery-outcome/v1"
ELIGIBILITY_SCHEMA = "ecg-inherited-eligibility/v1"
ELIGIBILITY_USE_SCHEMA = "ecg-eligibility-use/v1"
ARTIFACT_SCHEMA = "ecg-artifact-occurrence/v1"
ASSOCIATION_SCHEMA = "ecg-association/v1"

RECORD_BYTES_BOUND = 65536
CI_OPS_BOUND = 4
CI_CUSTODY_HEADROOM = 28 * RECORD_BYTES_BOUND  # 1,835,008
# Domain physical cap: 4 concurrent ops x 28 bounded records + 1 slot for
# the domain lock file / live temp overhead = 113 records * 65536.
CI_DOMAIN_CAP = CI_OPS_BOUND * CI_CUSTODY_HEADROOM + RECORD_BYTES_BOUND
CI_DIR_ENTRIES_BOUND = 1024
ARTIFACT_OCCURRENCES_BOUND = 8
LATE_ASSOCIATIONS_BOUND = 16
JOBS_BOUND = 16

CI_CUSTODY_DIRS = (
    "bindings",
    "associations",
    "outcomes",
    "artifact_occurrences",
)

EVENT_KINDS = (
    "ci-submission-initiated",
    "ci-observed",
    "ci-concluded",
    "ci-artifact-retrieved",
    "ci-verified",
    "accepted",
    "promoted",
    "associated",
    "published",
)
OUTCOME_STATUSES = ("matched", "mismatched", "indeterminate", "unobserved")
AVAILABILITY = ("published", "recorded-only", "unavailable", "historical")
REPRESENTATION = (
    "original-bytes",
    "redacted-derivative",
    "digest-only",
    "metadata-only",
    "none",
)

# Deterministic local sequence allocation within the (root, ns, ci-op)
# domain. Absent record classes leave gaps; gaps are preserved evidence.
SEQ_BINDING = 1
SEQ_ELIGIBILITY_USE = 2
SEQ_SUBMISSION_MARKER = 3
SEQ_OUTCOME = 4
SEQ_ARTIFACT_FIRST = 5  # 5..12
SEQ_LATE_ASSOC_FIRST = 13  # 13..28


class CIAssociationError(Exception):
    """Base class for governed CI-association failures."""


class CIBindingConflict(CIAssociationError):
    """Create-only CI record already exists with different content."""


class CICorrupt(CIAssociationError):
    """Missing, unreadable, oversized or malformed CI state; fail closed."""


class CICapacityExhausted(CIAssociationError):
    """Bounded CI custody capacity or outstanding-op bound exceeded."""


class CIValidationRefused(CIAssociationError):
    """Form validation or authority representation refused."""


# ---------------------------------------------------------------------------
# Paths, records, enumeration
# ---------------------------------------------------------------------------


def ci_ns_dir(root_real: str, root_id: str, ns_id: str) -> str:
    return os.path.join(root_real, "ci_custody", root_id, ns_id)


def _sub(ci_ns: str, name: str) -> str:
    return os.path.join(ci_ns, name)


def _read_record(path: str) -> dict:
    try:
        st = os.stat(path)
    except OSError as e:
        raise CICorrupt(f"unreadable CI record {path}: {e}") from e
    if st.st_size > RECORD_BYTES_BOUND:
        raise CICorrupt(f"oversize CI record {path}")
    try:
        with open(path, "rb") as f:
            data = json.loads(f.read().decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise CICorrupt(f"corrupt CI record {path}: {e}") from e
    if not isinstance(data, dict):
        raise CICorrupt(f"non-object CI record {path}")
    return data


def _publish(dest: str, record: dict, root_real: str) -> dict:
    """Create-only publication with read-back verification."""
    if os.path.lexists(dest):
        raise CIBindingConflict(f"CI record already exists: {dest}")
    body = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    tmp = publication.create_temp(
        os.path.dirname(dest), "ci-", body, max_bytes=RECORD_BYTES_BOUND
    )
    try:
        ident = publication.publish_final(tmp, dest, root_real)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    back = _read_record(dest)
    if back != record:
        raise CICorrupt("CI record verification failed")
    return ident


def _enumerate(directory: str) -> list:
    """Bounded enumeration of committed record files. Missing directory
    is a valid empty state; subdirectories are name entries, skipped."""
    if not os.path.isdir(directory):
        return []
    try:
        names = sorted(os.listdir(directory))
    except OSError as e:
        raise CICorrupt(f"CI enumeration failed {directory}: {e}") from e
    if len(names) > CI_DIR_ENTRIES_BOUND:
        raise CICorrupt(f"CI dir-entries bound exceeded {directory}")
    out = []
    for name in names:
        path = os.path.join(directory, name)
        if os.path.isdir(path):
            continue
        out.append(_read_record(path))
    return out


def load_bindings(root_real: str, root_id: str, ns_id: str) -> list:
    return _enumerate(_sub(ci_ns_dir(root_real, root_id, ns_id), "bindings"))


def load_outcomes(root_real: str, root_id: str, ns_id: str) -> list:
    return _enumerate(_sub(ci_ns_dir(root_real, root_id, ns_id), "outcomes"))


def load_associations(root_real: str, root_id: str, ns_id: str) -> list:
    return _enumerate(
        _sub(ci_ns_dir(root_real, root_id, ns_id), "associations")
    )


def load_artifact_occurrences(root_real: str, root_id: str, ns_id: str) -> list:
    return _enumerate(
        _sub(ci_ns_dir(root_real, root_id, ns_id), "artifact_occurrences")
    )


def _binding_path(root_real: str, root_id: str, ns_id: str, binding_id: str) -> str:
    return os.path.join(
        _sub(ci_ns_dir(root_real, root_id, ns_id), "bindings"),
        f"{binding_id}.json",
    )


def load_binding(root_real: str, root_id: str, ns_id: str, binding_id: str) -> dict:
    """Committed binding record; absent or mismatched fails closed."""
    path = _binding_path(root_real, root_id, ns_id, binding_id)
    if not os.path.lexists(path):
        raise CICorrupt(f"binding absent: {binding_id}")
    rec = _read_record(path)
    if rec.get("schema") != BINDING_SCHEMA or rec.get("binding_id") != binding_id:
        raise CICorrupt("binding identity mismatch")
    return rec


def open_obligations(root_real: str, root_id: str, ns_id: str) -> list:
    """Committed bindings lacking a committed outcome: durable
    outstanding capacity obligations for this (root, ns) domain."""
    outcomes = {
        o.get("binding_id")
        for o in load_outcomes(root_real, root_id, ns_id)
    }
    open_ids = []
    for b in load_bindings(root_real, root_id, ns_id):
        if b.get("schema") != BINDING_SCHEMA:
            raise CICorrupt("unrecognized binding record")
        bid = b.get("binding_id")
        if bid not in outcomes:
            open_ids.append(bid)
    return open_ids


def _committed_bytes_for(root_real: str, root_id: str, ns_id: str,
                         binding_ids: set) -> int:
    """Committed bytes attributable to the given binding_ids across all
    CI record classes. Each op's committed records are part of its own
    headroom; the residual obligation is headroom minus committed."""
    if not binding_ids:
        return 0
    ci_ns = ci_ns_dir(root_real, root_id, ns_id)
    total = 0
    for name in CI_CUSTODY_DIRS:
        d = _sub(ci_ns, name)
        if not os.path.isdir(d):
            continue
        try:
            entries = sorted(os.listdir(d))
        except OSError as e:
            raise CICorrupt(f"CI accounting enumeration failed: {e}") from e
        if len(entries) > CI_DIR_ENTRIES_BOUND:
            raise CICorrupt(f"CI dir-entries bound exceeded {d}")
        for entry in entries:
            path = os.path.join(d, entry)
            if os.path.isdir(path):
                continue
            rec = _read_record(path)
            if rec.get("binding_id") in binding_ids:
                total += os.stat(path).st_size
    return total


def account_ci(root_real: str, root_id: str, ns_id: str) -> dict:
    """CI-domain accounting: committed bytes/entries plus durable
    outstanding obligations. Absent domain = zero usage."""
    ci_ns = ci_ns_dir(root_real, root_id, ns_id)
    usage = {"entries": 0, "bytes": 0}
    if os.path.isdir(ci_ns):
        usage = budget_ledger.account_namespace(ci_ns, CI_DIR_ENTRIES_BOUND)
    return {
        "entries": usage["entries"],
        "bytes": usage["bytes"],
        "open_obligations": open_obligations(root_real, root_id, ns_id),
    }


# ---------------------------------------------------------------------------
# Lineage-scope prechecks (inside root.lock)
# ---------------------------------------------------------------------------


def _scope_covers(scope: str, ns_id: str) -> bool:
    return scope == "lineage" or scope == f"namespace:{ns_id}"


def _unresolved_execs(ns_dir: str, exempt: set) -> list:
    res_dir = os.path.join(ns_dir, "reservations")
    if not os.path.isdir(res_dir):
        return []
    try:
        names = sorted(os.listdir(res_dir))
    except OSError as e:
        raise CICorrupt(f"unresolved enumeration failed: {e}") from e
    out = []
    for name in names:
        path = os.path.join(res_dir, name)
        if os.path.isdir(path):
            continue
        rec = _read_record(path)
        if rec.get("schema") != "ecg-reservation/v1":
            raise CICorrupt(f"unrecognized reservation {name}")
        rid = rec.get("exec_id")
        if rid in exempt:
            continue
        term = os.path.join(ns_dir, "terminal", f"{rid}.json")
        recon = os.path.join(ns_dir, "reconciliations", f"{rid}.json")
        if not os.path.lexists(term) and not os.path.lexists(recon):
            out.append(rid)
    return out


def _check_expiry(spec: dict) -> None:
    expiry = spec.get("expiry")
    if not expiry:
        return
    nva = expiry.get("not_valid_after")
    unc = expiry.get("uncertainty_seconds", 0)
    now = time.time()
    if now > nva:
        raise budget_ledger.AuthorityExpired(f"authority expired at {nva}")
    if now >= nva - unc:
        raise budget_ledger.AuthorityExpired(
            "expiry inside declared uncertainty window"
        )


def _capability_bypass(
    root_real: str,
    root_id: str,
    ns_id: str,
    spec: dict,
    consumed_ok: bool,
) -> dict | None:
    """Exact scoped recovery capability for this operation. When
    consumed_ok, a capability already consumed by THIS operation still
    bypasses (marker revalidation); consumption by any other operation
    refuses."""
    cap_id = (spec.get("recovery") or {}).get("recovery_capability")
    if not cap_id:
        return None
    for cap in lineage.load_recoveries(root_real, root_id):
        if cap.get("schema") != "ecg-recovery/v1":
            continue
        if cap.get("capability_id") != cap_id:
            continue
        if spec["operation_id"] not in cap.get("allowed_exec_ids", []):
            continue
        if not _scope_covers(cap.get("covers_scope", ""), ns_id):
            continue
        nva = cap.get("not_valid_after")
        if nva is not None and time.time() > nva:
            continue
        uses = lineage.recovery_consumptions(root_real, root_id, cap_id)
        if uses:
            if not consumed_ok:
                continue
            own = [
                u
                for u in uses
                if u.get("schema") == "ecg-recovery-use/v1"
                and u.get("capability_id") == cap_id
                and u.get("exec_id") == spec["operation_id"]
                and u.get("ns_id") == ns_id
            ]
            if len(uses) != 1 or len(own) != 1:
                continue
        return {"kind": "recovery", "capability": cap}
    return None


def _ci_prechecks(
    root_real: str,
    spec: dict,
    ns_id: str,
    consumed_ok: bool = False,
) -> dict:
    """Shared lineage-scope obligations. MUST be called inside root.lock.
    Returns the bypass context (empty when no stop covers scope)."""
    lin = spec.get("lineage") or {}
    root_id = lin["root_id"]
    try:
        lineage.load_root(root_real, root_id)
    except lineage.LineageError as e:
        raise budget_ledger.LineageViolation(
            f"lineage root unavailable: {e}"
        ) from e

    children = lineage.load_children(root_real, root_id)
    bound = [c for c in children if c.get("ns_id") == ns_id]
    if not bound:
        raise budget_ledger.LineageViolation(
            "namespace not bound to lineage root"
        )
    if bound[0].get("authorization_digest") != spec["authorization_digest"]:
        raise budget_ledger.LineageViolation("lineage child digest mismatch")

    for rev in lineage.load_revocations(root_real, root_id):
        target = rev.get("target")
        if target in (
            "root",
            spec["authorization_id"],
            f"namespace:{ns_id}",
        ):
            raise budget_ledger.AuthorityRevoked(f"authority revoked: {target}")

    _check_expiry(spec)

    covering = [
        s
        for s in lineage.load_stops(root_real, root_id)
        if _scope_covers(s.get("scope", ""), ns_id)
    ]
    bypass = None
    if covering:
        bypass = _capability_bypass(
            root_real, root_id, ns_id, spec, consumed_ok
        )
        if bypass is None:
            now = time.time()
            for grant in lineage.load_continuations(root_real, root_id):
                nva = grant.get("not_valid_after")
                if nva is not None and now > nva:
                    continue
                if any(
                    _scope_covers(grant.get("covers_scope", ""), ns_id)
                    or grant.get("covers_scope") == s.get("scope")
                    for s in covering
                ):
                    bypass = {"kind": "continuation", "grant": grant}
                    break
        if bypass is None:
            raise budget_ledger.StopEngaged(
                f"stop latched over scope: "
                f"{[s.get('stop_id') for s in covering]}"
            )

    exempt = set()
    if bypass and bypass["kind"] == "recovery":
        exempt.update(bypass["capability"].get("reconciles", []))
    scope_dirs = [os.path.join(root_real, "namespaces", ns_id)]
    for child in children:
        cdir = os.path.join(root_real, "namespaces", child.get("ns_id", ""))
        if cdir not in scope_dirs and os.path.isdir(cdir):
            scope_dirs.append(cdir)
    unresolved = []
    for d in scope_dirs:
        unresolved.extend(_unresolved_execs(d, exempt))
    if unresolved:
        raise budget_ledger.UnresolvedBlocked(
            f"unresolved execution obligations: {sorted(unresolved)}"
        )
    return bypass or {}


# ---------------------------------------------------------------------------
# Eligibility grants (ECG-R52)
# ---------------------------------------------------------------------------


def grant_ci_eligibility(
    root_real: str,
    root_id: str,
    eligibility_id: str,
    source: dict,
    grant_ref: dict,
    acceptance_ref: dict,
    context: dict | None = None,
    not_valid_after: float | None = None,
    issued_by: str | None = None,
    lock_timeout: float = 30.0,
) -> dict:
    """Publish an inherited-eligibility grant at lineage root scope.
    Evidence only: non-transitive, single-use, grants no execution or
    acceptance authority. Consumption is the binding section's job."""
    if not eligibility_id:
        raise CIValidationRefused("eligibility_id required")
    for name, ref in (("grant_ref", grant_ref), ("acceptance_ref", acceptance_ref)):
        if not isinstance(ref, dict) or not ref.get("id"):
            raise CIValidationRefused(f"{name} authority reference required")
    if not isinstance(source, dict) or not source.get("run_id"):
        raise CIValidationRefused("eligibility source run required")
    record = {
        "schema": ELIGIBILITY_SCHEMA,
        "eligibility_id": eligibility_id,
        "source": source,
        "grant_ref": grant_ref,
        "acceptance_ref": acceptance_ref,
        "non_transitive": True,
        "single_use": True,
        "root_id": root_id,
        "context": context,
        "not_valid_after": not_valid_after,
        "issued_by": issued_by,
        "temporal": temporal.envelope(),
    }
    dest = lineage.ci_eligibility_path(root_real, root_id, eligibility_id)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with budget_ledger.NamespaceLock(
        ci_ns_dir(root_real, root_id, "root"),
        timeout_seconds=lock_timeout,
        lock_path=lineage.root_lock_path(root_real, root_id),
    ):
        return _publish(dest, record, root_real)


def _consume_eligibility(
    root_real: str, root_id: str, ns_id: str, spec: dict
) -> None:
    """Single-use consumption inside the binding's root.lock section.
    Any existing marker refuses (interrupted consumption stays consumed;
    no refund, no retry). Caller holds root.lock."""
    eid = spec.get("eligibility_id")
    if not eid:
        return
    grants = [
        g
        for g in lineage.load_ci_eligibility(root_real, root_id)
        if g.get("schema") == ELIGIBILITY_SCHEMA
        and g.get("eligibility_id") == eid
    ]
    if not grants:
        raise budget_ledger.LineageViolation(
            f"eligibility grant absent: {eid}"
        )
    grant = grants[0]
    if grant.get("non_transitive") is not True or grant.get("single_use") is not True:
        raise budget_ledger.LineageViolation("eligibility grant flags invalid")
    nva = grant.get("not_valid_after")
    if nva is not None and time.time() > nva:
        raise budget_ledger.AuthorityExpired("eligibility grant expired")
    if lineage.ci_eligibility_consumptions(root_real, root_id, eid):
        raise budget_ledger.LineageViolation(
            f"eligibility already consumed: {eid}"
        )
    used_dir = lineage.ci_eligibility_use_dir(root_real, root_id, eid)
    os.makedirs(used_dir, exist_ok=True)
    record = {
        "schema": ELIGIBILITY_USE_SCHEMA,
        "eligibility_id": eid,
        "binding_id": spec["binding_id"],
        "ns_id": ns_id,
        "root_id": root_id,
        "sequence": SEQ_ELIGIBILITY_USE,
        "temporal": temporal.envelope(),
    }
    _publish(
        lineage.ci_eligibility_use_path(root_real, root_id, eid, spec["binding_id"]),
        record,
        root_real,
    )


# ---------------------------------------------------------------------------
# Binding (ECG-R50)
# ---------------------------------------------------------------------------

_BINDING_REQUIRED = (
    "binding_id",
    "authorization_id",
    "authorization_digest",
    "allowance_id",
    "source",
    "target",
)
_TARGET_REQUIRED = (
    "repository",
    "workflow",
    "job_name",
    "tested_commit",
    "tested_tree",
)


def _check_binding_form(spec: dict) -> None:
    for key in _BINDING_REQUIRED:
        if spec.get(key) in (None, ""):
            raise CIValidationRefused(f"binding missing {key}")
    src = spec["source"]
    if not isinstance(src, dict) or not src.get("run_id"):
        raise CIValidationRefused("binding source.run_id required")
    tgt = spec["target"]
    if not isinstance(tgt, dict):
        raise CIValidationRefused("binding target required")
    for key in _TARGET_REQUIRED:
        if tgt.get(key) in (None, ""):
            raise CIValidationRefused(f"binding target missing {key}")
    jobs = spec.get("expected_jobs")
    if jobs is not None:
        if not isinstance(jobs, list) or len(jobs) > JOBS_BOUND:
            raise CIValidationRefused("expected_jobs exceeds bound")
        if not all(isinstance(j, str) and j for j in jobs):
            raise CIValidationRefused("expected_jobs entries must be names")


def publish_binding(
    root_real: str,
    root_id: str,
    ns_id: str,
    spec: dict,
    lock_timeout: float = 30.0,
) -> dict:
    """Publish the durable recovery-binding record for one governed CI
    operation (ECG-R50).

    Critical section: root.lock -> prechecks -> eligibility consume ->
    ns.lock -> open-obligation/capacity check -> create-only publish.
    The committed binding is the operation's durable outstanding
    obligation: it holds the full CI class headroom until its outcome
    commits. A binding alone never authorizes submission — the
    submission marker must still commit under the same authority."""
    _check_binding_form(spec)
    lin = spec.get("lineage") or {}
    if lin.get("root_id") != root_id:
        raise CIValidationRefused("binding lineage root mismatch")
    spec = dict(spec)
    spec["operation_id"] = spec["binding_id"]

    ci_ns = ci_ns_dir(root_real, root_id, ns_id)
    for name in CI_CUSTODY_DIRS:
        os.makedirs(_sub(ci_ns, name), exist_ok=True)

    root_lock = budget_ledger.NamespaceLock(
        ci_ns,
        timeout_seconds=lock_timeout,
        lock_path=lineage.root_lock_path(root_real, root_id),
    )
    root_lock.acquire()
    try:
        bypass = _ci_prechecks(root_real, spec, ns_id)
        _consume_eligibility(root_real, root_id, ns_id, spec)

        ns_lock = budget_ledger.NamespaceLock(ci_ns, timeout_seconds=lock_timeout)
        ns_lock.acquire()
        try:
            open_ops = open_obligations(root_real, root_id, ns_id)
            if len(open_ops) >= CI_OPS_BOUND:
                raise CICapacityExhausted(
                    f"open CI obligations {len(open_ops)} >= {CI_OPS_BOUND}"
                )
            usage = budget_ledger.account_namespace(
                ci_ns, CI_DIR_ENTRIES_BOUND
            )
            committed_open = _committed_bytes_for(
                root_real, root_id, ns_id, set(open_ops)
            )
            open_remaining = (
                len(open_ops) * CI_CUSTODY_HEADROOM - committed_open
            )
            projected = (
                usage["bytes"] + open_remaining + CI_CUSTODY_HEADROOM
            )
            if projected > CI_DOMAIN_CAP:
                raise CICapacityExhausted(
                    f"projected {projected} > CI cap {CI_DOMAIN_CAP}"
                )
            record = {
                "schema": BINDING_SCHEMA,
                "binding_id": spec["binding_id"],
                "source": spec["source"],
                "target": spec["target"],
                "authorization_id": spec["authorization_id"],
                "authorization_digest": spec["authorization_digest"],
                "root_id": root_id,
                "ns_id": ns_id,
                "allowance_id": spec["allowance_id"],
                "expected_attempt": spec.get("expected_attempt"),
                "required_prior_state": spec.get("required_prior_state"),
                "argv_digest": spec.get("argv_digest"),
                "event_type": spec.get("event_type"),
                "operation_class": spec.get("operation_class", "ci-recovery"),
                "expected_jobs": spec.get("expected_jobs"),
                "eligibility_id": spec.get("eligibility_id"),
                "recovery_capability": (
                    bypass["capability"]["capability_id"]
                    if bypass.get("kind") == "recovery"
                    else None
                ),
                "continuation_grant": (
                    bypass["grant"]["grant_id"]
                    if bypass.get("kind") == "continuation"
                    else None
                ),
                "bound_utc": time.time(),
                "clock_domain": "system",
                "sequence": SEQ_BINDING,
                "temporal": temporal.envelope(),
            }
            ident = _publish(
                _binding_path(root_real, root_id, ns_id, spec["binding_id"]),
                record,
                root_real,
            )
            if bypass.get("kind") == "recovery":
                cap = bypass["capability"]
                lineage.consume_recovery(
                    root_real,
                    root_id,
                    cap["capability_id"],
                    spec["binding_id"],
                    ns_id,
                )
        finally:
            ns_lock.release()
    finally:
        root_lock.release()
    return {"binding": record, "published": ident, "bypass": bypass}


# ---------------------------------------------------------------------------
# Submission marker + initiation boundary (F103)
# ---------------------------------------------------------------------------


def publish_submission_marker(
    root_real: str,
    root_id: str,
    ns_id: str,
    binding_id: str,
    lock_timeout: float = 30.0,
) -> dict:
    """Commit the submission-initiation association (controlling
    linearization). MUST commit before the caller invokes any external
    initiation. A committed stop or revocation that wins the root.lock
    section refuses the marker; a marker committed first legitimately
    precedes a later stop — the subsequent external state is then
    observation-only."""
    binding = load_binding(root_real, root_id, ns_id, binding_id)
    spec = {
        "operation_id": binding_id,
        "authorization_id": binding["authorization_id"],
        "authorization_digest": binding["authorization_digest"],
        "lineage": {"root_id": root_id},
        "recovery": {
            "recovery_capability": binding.get("recovery_capability")
        },
    }
    ci_ns = ci_ns_dir(root_real, root_id, ns_id)
    root_lock = budget_ledger.NamespaceLock(
        ci_ns,
        timeout_seconds=lock_timeout,
        lock_path=lineage.root_lock_path(root_real, root_id),
    )
    root_lock.acquire()
    try:
        _ci_prechecks(root_real, spec, ns_id, consumed_ok=True)
        ns_lock = budget_ledger.NamespaceLock(ci_ns, timeout_seconds=lock_timeout)
        ns_lock.acquire()
        try:
            subject = {
                "family": BINDING_SCHEMA,
                "id": binding_id,
                "sha256": publication.sha256_file(
                    _binding_path(root_real, root_id, ns_id, binding_id)
                ),
            }
            record = {
                "schema": ASSOCIATION_SCHEMA,
                "association_id": f"sub-{binding_id}",
                "subject": subject,
                "event_kind": "ci-submission-initiated",
                "event_utc": time.time(),
                "clock_domain": "system",
                "uncertainty_s": None,
                "source": None,
                "note": None,
                "sequence": SEQ_SUBMISSION_MARKER,
                "binding_id": binding_id,
                "temporal": temporal.envelope(),
            }
            ident = _publish(
                os.path.join(
                    _sub(ci_ns, "associations"), f"sub-{binding_id}.json"
                ),
                record,
                root_real,
            )
        finally:
            ns_lock.release()
    finally:
        root_lock.release()
    return {"marker": record, "published": ident}


# ---------------------------------------------------------------------------
# Outcome (ECG-R51) — post-submission observation, ns.lock only
# ---------------------------------------------------------------------------


def classify_outcome(binding: dict, observed: dict | None) -> str:
    """Deterministic outcome classification from the committed binding
    target vs the observed external state. Never upgrades an ambiguous
    observation to matched."""
    if not observed or not observed.get("run_id"):
        return "indeterminate"
    tgt = binding.get("target") or {}
    commit = observed.get("tested_commit") or observed.get("tested_tree_observed")
    if not commit or commit != tgt.get("tested_commit"):
        return "mismatched" if commit else "indeterminate"
    exp_attempt = binding.get("expected_attempt")
    if exp_attempt is not None and observed.get("actual_attempt") != exp_attempt:
        return "mismatched"
    expected = binding.get("expected_jobs")
    if expected:
        jobs = observed.get("jobs") or []
        by_name = {j.get("job_name"): j for j in jobs if isinstance(j, dict)}
        for name in expected:
            j = by_name.get(name)
            if j is None or j.get("conclusion") != "success":
                return "mismatched"
    return "matched"


def _check_jobs(observed: dict) -> None:
    jobs = observed.get("jobs")
    if jobs is None:
        return
    if not isinstance(jobs, list) or len(jobs) > JOBS_BOUND:
        raise CIValidationRefused("observed.jobs exceeds bound")
    for j in jobs:
        if not isinstance(j, dict) or not j.get("job_name"):
            raise CIValidationRefused("observed.jobs entries malformed")


def publish_outcome(
    root_real: str,
    root_id: str,
    ns_id: str,
    binding_id: str,
    submission: dict,
    observed: dict | None,
    status: str | None = None,
    lock_timeout: float = 30.0,
) -> dict:
    """Publish the operation's outcome record (ECG-R51), ns.lock only —
    it never re-acquires the root lock and never spans an external wait.
    Committing the outcome discharges the binding's outstanding capacity
    obligation. A claimed status contradicting deterministic
    classification is refused."""
    binding = load_binding(root_real, root_id, ns_id, binding_id)
    if not isinstance(submission, dict):
        raise CIValidationRefused("submission record required")
    invoked = submission.get("invoked")
    if not isinstance(invoked, bool):
        raise CIValidationRefused("submission.invoked must be boolean")
    if observed is not None:
        if not isinstance(observed, dict):
            raise CIValidationRefused("observed must be object or null")
        _check_jobs(observed)
    computed = classify_outcome(binding, observed) if invoked else "unobserved"
    if status is None:
        status = computed
    if status not in OUTCOME_STATUSES:
        raise CIValidationRefused(f"invalid outcome status {status!r}")
    if computed in ("matched", "mismatched") and status != computed:
        raise CIValidationRefused(
            f"claimed status {status} contradicts observation {computed}"
        )
    ci_ns = ci_ns_dir(root_real, root_id, ns_id)
    ns_lock = budget_ledger.NamespaceLock(ci_ns, timeout_seconds=lock_timeout)
    ns_lock.acquire()
    try:
        record = {
            "schema": OUTCOME_SCHEMA,
            "binding_id": binding_id,
            "submission": {
                "invoked": invoked,
                "exit_status": submission.get("exit_status"),
                "error": submission.get("error"),
            },
            "observed": observed,
            "status": status,
            "classified": computed,
            "observed_utc": time.time(),
            "clock_domain": "system",
            "sequence": SEQ_OUTCOME,
            "temporal": temporal.envelope(),
        }
        ident = _publish(
            os.path.join(_sub(ci_ns, "outcomes"), f"{binding_id}.json"),
            record,
            root_real,
        )
    finally:
        ns_lock.release()
    return {"outcome": record, "published": ident}


# ---------------------------------------------------------------------------
# Artifact occurrences + later associations (bounded multiplicity)
# ---------------------------------------------------------------------------


def _count_for_binding(records: list, binding_id: str, assoc: bool = False) -> int:
    n = 0
    for r in records:
        if r.get("binding_id") == binding_id:
            if assoc and r.get("association_id") == f"sub-{binding_id}":
                continue
            n += 1
    return n


def publish_artifact_occurrence(
    root_real: str,
    root_id: str,
    ns_id: str,
    binding_id: str,
    occurrence_id: str,
    availability: str,
    representation: str,
    archive_id: str | None = None,
    extracted_id: str | None = None,
    canonical_id: str | None = None,
    retrieval_id: str | None = None,
    extra: dict | None = None,
    lock_timeout: float = 30.0,
) -> dict:
    """Bounded artifact-occurrence record (max ARTIFACT_OCCURRENCES_BOUND
    per operation). Distinct identities; absent artifacts record
    availability only — no truncation, no fabrication."""
    load_binding(root_real, root_id, ns_id, binding_id)
    if availability not in AVAILABILITY:
        raise CIValidationRefused(f"invalid availability {availability!r}")
    if representation not in REPRESENTATION:
        raise CIValidationRefused(f"invalid representation {representation!r}")
    ci_ns = ci_ns_dir(root_real, root_id, ns_id)
    ns_lock = budget_ledger.NamespaceLock(ci_ns, timeout_seconds=lock_timeout)
    ns_lock.acquire()
    try:
        count = _count_for_binding(
            load_artifact_occurrences(root_real, root_id, ns_id), binding_id
        )
        if count >= ARTIFACT_OCCURRENCES_BOUND:
            raise CICapacityExhausted(
                f"artifact occurrences {count} >= {ARTIFACT_OCCURRENCES_BOUND}"
            )
        record = {
            "schema": ARTIFACT_SCHEMA,
            "occurrence_id": occurrence_id,
            "binding_id": binding_id,
            "archive_id": archive_id,
            "extracted_id": extracted_id,
            "canonical_id": canonical_id,
            "retrieval_id": retrieval_id,
            "availability": availability,
            "representation": representation,
            "extra": extra,
            "observed_utc": time.time(),
            "clock_domain": "system",
            "sequence": SEQ_ARTIFACT_FIRST + count,
            "temporal": temporal.envelope(),
        }
        ident = _publish(
            os.path.join(
                _sub(ci_ns, "artifact_occurrences"), f"{occurrence_id}.json"
            ),
            record,
            root_real,
        )
    finally:
        ns_lock.release()
    return {"occurrence": record, "published": ident}


def publish_late_association(
    root_real: str,
    root_id: str,
    ns_id: str,
    binding_id: str,
    association_id: str,
    subject: dict,
    event_kind: str,
    source: dict | None = None,
    note: str | None = None,
    lock_timeout: float = 30.0,
) -> dict:
    """Bounded subsequent-event association (max LATE_ASSOCIATIONS_BOUND
    per operation, excluding the submission marker). 'accepted' and
    'promoted' event kinds require an independent authority reference in
    source — a custody record can never mint its own acceptance."""
    load_binding(root_real, root_id, ns_id, binding_id)
    if event_kind not in EVENT_KINDS:
        raise CIValidationRefused(f"invalid event_kind {event_kind!r}")
    if not isinstance(subject, dict) or not subject.get("sha256") or \
            not subject.get("family") or not subject.get("id"):
        raise CIValidationRefused("association subject identity incomplete")
    if event_kind in ("accepted", "promoted"):
        if (
            not isinstance(source, dict)
            or not source.get("family")
            or not source.get("id")
            or not (source.get("sha256") or source.get("digest"))
        ):
            raise CIValidationRefused(
                f"{event_kind} requires independent authority source"
            )
    ci_ns = ci_ns_dir(root_real, root_id, ns_id)
    ns_lock = budget_ledger.NamespaceLock(ci_ns, timeout_seconds=lock_timeout)
    ns_lock.acquire()
    try:
        count = _count_for_binding(
            load_associations(root_real, root_id, ns_id), binding_id, assoc=True
        )
        if count >= LATE_ASSOCIATIONS_BOUND:
            raise CICapacityExhausted(
                f"late associations {count} >= {LATE_ASSOCIATIONS_BOUND}"
            )
        record = {
            "schema": ASSOCIATION_SCHEMA,
            "association_id": association_id,
            "subject": subject,
            "event_kind": event_kind,
            "event_utc": time.time(),
            "clock_domain": "system",
            "uncertainty_s": None,
            "source": source,
            "note": note,
            "sequence": SEQ_LATE_ASSOC_FIRST + count,
            "binding_id": binding_id,
            "temporal": temporal.envelope(),
        }
        ident = _publish(
            os.path.join(_sub(ci_ns, "associations"), f"{association_id}.json"),
            record,
            root_real,
        )
    finally:
        ns_lock.release()
    return {"association": record, "published": ident}
