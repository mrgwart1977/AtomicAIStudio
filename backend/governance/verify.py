"""Development-only governance verification engine.

Subcommands (stdlib only):

    python -m governance.verify manifest --manifest PATH
    python -m governance.verify policy --policy PATH
    python -m governance.verify collection --manifest PATH --collected-file PATH
    python -m governance.verify evidence --evidence PATH --manifest PATH \
        --policy PATH --mode {discovery,enforce} [--expect-* VALUE]
    python -m governance.verify change-inventory --base REF [--head REF]
    python -m governance.verify tested-identity [--expect-checkout SHA] \
        [--expect-parent1 SHA] [--expect-parent2 SHA]

Modes:
- discovery: structural evidence failures exit 1; unapproved observed
  dispositions are reported as proposals only (exit 0).
- enforce: any violation including unapproved dispositions exits 1.

Discovery mode never reports final acceptance and never activates G3
enforcement. Exit 0 means "no detected structural failure" only.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

from . import evidence_schema as S


def _fail_report(report, code, detail):
    report["violations"].append({"code": code, "detail": detail})


def _note(report, code, detail):
    report["observations"].append({"code": code, "detail": detail})


def _load_json_file(path, report, what):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return S.strict_json_loads(fh.read())
    except FileExistsError as exc:  # pragma: no cover
        _fail_report(report, "IO_ERROR", f"{what}: {exc}")
    except (OSError, ValueError) as exc:
        _fail_report(report, "MALFORMED_JSON", f"{what}: {exc}")
    return None


# ---------------------------------------------------------------- manifest
MANIFEST_KEYS = {
    "schema",
    "status",
    "ratified",
    "source",
    "baseline",
    "pytest",
    "protected_files",
    "file_counts",
    "membership",
    "membership_sha256",
    "authorized_renames",
    "provenance",
    "qualifications",
    "ratification",
}


def manifest_scope_paths(manifest):
    """Node-ID path prefix set derived from a manifest's protected_files."""
    return {p.split("/", 1)[1] for p in manifest["protected_files"] if "/" in p}


def in_manifest_scope(manifest, nodeid):
    return S.nodeid_path(nodeid) in manifest_scope_paths(manifest)


def validate_manifest(obj, report, expected_files=None, expected_total=None,
                      require_ratified=False, expected_digest=None):
    """Validate a manifest. ``expected_files``/``expected_total`` pin the
    production inventory (defaults: the accepted 19-file / 1770 baseline);
    tests pass synthetic expectations.

    ``require_ratified``: refuse unratified candidates (enforcement gate).
    ``expected_digest``: require membership_sha256 to equal this exact
    owner-ratified digest — a self-consistent manifest that merely
    recomputes its own digest does NOT satisfy this (H1)."""
    if expected_files is None:
        expected_files = sorted(S.EXPECTED_FILE_HASHES)  # hash-keyed production inventory
        hash_expected = True
    else:
        hash_expected = False
        expected_files = sorted(expected_files)
    if expected_total is None:
        expected_total = S.BASELINE_TOTAL
    if not isinstance(obj, dict):
        _fail_report(report, "MALFORMED_MANIFEST", "manifest is not an object")
        return None
    unknown = set(obj) - MANIFEST_KEYS
    missing = MANIFEST_KEYS - set(obj)
    if unknown:
        _fail_report(report, "UNKNOWN_FIELD", f"unknown manifest keys: {sorted(unknown)}")
    if missing:
        _fail_report(report, "MISSING_FIELD", f"missing manifest keys: {sorted(missing)}")
    if report["violations"]:
        return None

    if obj["schema"] != S.MANIFEST_SCHEMA:
        _fail_report(report, "UNSUPPORTED_SCHEMA", f"schema={obj['schema']!r}")
    status = obj["status"]
    if status not in ("candidate", "ratified"):
        _fail_report(report, "BAD_STATUS", f"status={status!r}")
    elif obj["ratified"] is not (status == "ratified"):
        _fail_report(report, "STATUS_INCONSISTENT",
                     f"ratified={obj['ratified']!r} inconsistent with status={status!r}")
    elif status == "candidate":
        if obj["ratification"] is not None:
            _fail_report(report, "STATUS_INCONSISTENT",
                         "candidate manifest must carry ratification=null")
    else:
        ratif = obj["ratification"]
        if (not isinstance(ratif, dict) or not ratif.get("gate")
                or not ratif.get("authorization")):
            _fail_report(report, "BAD_RATIFICATION",
                         "ratified manifest requires ratification provenance (gate + authorization)")
        elif ratif.get("applies_to_digest") is not None and ratif["applies_to_digest"] != obj["membership_sha256"]:
            _fail_report(report, "BAD_RATIFICATION",
                         "ratification.applies_to_digest != membership_sha256")
    if require_ratified and status != "ratified":
        _fail_report(report, "UNRATIFIED_MANIFEST", "enforcement requires a ratified manifest")

    src = obj["source"]
    if not isinstance(src, dict) or not S.HEX40_RE.match(str(src.get("commit", ""))) or not S.HEX40_RE.match(str(src.get("tree", ""))):
        _fail_report(report, "BAD_SOURCE_IDENTITY", "source.commit/tree must be 40-hex")

    if not isinstance(obj["baseline"], dict) or obj["baseline"].get("total") != expected_total:
        _fail_report(report, "WRONG_BASELINE_TOTAL", f"baseline.total != {expected_total}")

    pf = obj["protected_files"]
    if not isinstance(pf, list) or len(pf) != len(set(pf)):
        _fail_report(report, "DUPLICATE_PROTECTED_FILE", "protected_files has duplicates or wrong type")
    elif sorted(pf) != pf:
        _fail_report(report, "NONCANONICAL_ORDER", "protected_files not sorted")
    elif not all(isinstance(p, str) and S.REPO_TEST_PATH_RE.match(p) for p in pf):
        _fail_report(report, "INVALID_PATH", "protected_files contains invalid repo path")
    elif hash_expected:
        pf_hashes = sorted(S.path_hash(p) for p in pf)
        if pf_hashes != expected_files:
            extra = sorted(set(pf) - {p for p in pf if S.path_hash(p) in S.EXPECTED_FILE_HASHES})
            absent = sorted(set(S.EXPECTED_FILE_HASHES) - set(pf_hashes))
            _fail_report(report, "PROTECTED_FILE_SET_MISMATCH",
                         f"extra={extra} absent_hashes={[h[:12] for h in absent]}")
    elif pf != expected_files:
        extra = sorted(set(pf) - set(expected_files))
        absent = sorted(set(expected_files) - set(pf))
        _fail_report(report, "PROTECTED_FILE_SET_MISMATCH", f"extra={extra} absent={absent}")

    membership = obj["membership"]
    if not isinstance(membership, list) or len(membership) != len(set(membership)):
        _fail_report(report, "DUPLICATE_MANIFEST_ID", "membership has duplicates or wrong type")
        membership = membership if isinstance(membership, list) else []
    if sorted(membership) != membership:
        _fail_report(report, "NONCANONICAL_ORDER", "membership not sorted")
    scope = {p.split("/", 1)[1] for p in pf} if isinstance(pf, list) else set()
    for nid in membership:
        if not S.valid_nodeid(nid):
            _fail_report(report, "INVALID_NODEID", repr(nid))
        elif S.nodeid_path(nid) not in scope:
            _fail_report(report, "OUT_OF_SCOPE", f"{nid} outside protected scope")
    if len(membership) != expected_total:
        _fail_report(report, "WRONG_BASELINE_TOTAL", f"membership size {len(membership)} != {expected_total}")
    if not S.HEX64_RE.match(str(obj["membership_sha256"])) or obj["membership_sha256"] != S.membership_digest(membership):
        _fail_report(report, "BAD_MEMBERSHIP_DIGEST", "membership_sha256 mismatch")
    if expected_digest is not None and obj["membership_sha256"] != expected_digest:
        _fail_report(report, "MEMBERSHIP_DIGEST_MISMATCH",
                     "membership_sha256 does not equal the owner-ratified digest")

    fc = obj["file_counts"]
    if not isinstance(fc, dict) or set(fc) != set(pf):
        _fail_report(report, "BAD_FILE_COUNTS", "file_counts keys != protected_files")
    else:
        actual = {}
        for nid in membership:
            rp = S.repo_path_from_nodeid(nid)
            actual[rp] = actual.get(rp, 0) + 1
        if actual != fc:
            _fail_report(report, "BAD_FILE_COUNTS", "file_counts do not match membership")
        elif hash_expected:
            by_hash = {}
            for p, n in fc.items():
                by_hash[S.path_hash(p)] = by_hash.get(S.path_hash(p), 0) + n
            if by_hash != dict(S.EXPECTED_FILE_HASHES):
                _fail_report(report, "BAD_FILE_COUNTS", "per-file counts diverge from expected inventory")

    if not isinstance(obj["authorized_renames"], list):
        _fail_report(report, "BAD_RENAMES", "authorized_renames must be a list")
    else:
        for r in obj["authorized_renames"]:
            if not isinstance(r, dict) or not all(S.valid_nodeid(str(r.get(k, ""))) for k in ("from", "to")) or not r.get("authorization"):
                _fail_report(report, "BAD_RENAMES", f"malformed rename: {r!r}")
    return obj


# ------------------------------------------------------------------ policy
POLICY_KEYS = {"schema", "status", "ratified", "default_disposition", "approved_exceptions", "discovery_proposals"}
EXCEPTION_KEYS = {"nodeid", "environments", "disposition", "reason", "authorization", "ratified"}
PROPOSAL_KEYS = {"nodeid", "environments", "observed", "reason", "status", "evidence_ref"}


def validate_policy(obj, report, in_scope=None, require_ratified=False,
                    expected_digest=None):
    """Validate a disposition policy.

    ``expected_digest``: require the deterministic enforcement-relevant
    policy fingerprint (``S.policy_digest``) to equal this exact
    owner-ratified anchor — a self-consistent candidate policy that merely
    recomputes its own digest does NOT satisfy this (F5)."""
    if in_scope is None:
        in_scope = S.nodeid_in_scope
    if not isinstance(obj, dict):
        _fail_report(report, "MALFORMED_POLICY", "policy is not an object")
        return None
    unknown = set(obj) - POLICY_KEYS
    missing = POLICY_KEYS - set(obj)
    if unknown:
        _fail_report(report, "UNKNOWN_FIELD", f"unknown policy keys: {sorted(unknown)}")
    if missing:
        _fail_report(report, "MISSING_FIELD", f"missing policy keys: {sorted(missing)}")
    if report["violations"]:
        return None
    if obj["schema"] != S.POLICY_SCHEMA:
        _fail_report(report, "UNSUPPORTED_SCHEMA", f"schema={obj['schema']!r}")
    status = obj["status"]
    if status not in ("candidate", "ratified"):
        _fail_report(report, "BAD_STATUS", f"status={status!r}")
    elif obj["ratified"] is not (status == "ratified"):
        _fail_report(report, "STATUS_INCONSISTENT",
                     f"ratified={obj['ratified']!r} inconsistent with status={status!r}")
    if require_ratified and status != "ratified":
        _fail_report(report, "UNRATIFIED_POLICY", "enforcement requires a ratified policy")
    if obj["default_disposition"] != "pass":
        _fail_report(report, "BAD_DEFAULT", "default_disposition must be 'pass'")
    seen_keys = set()
    for i, exc in enumerate(obj["approved_exceptions"]):
        if not isinstance(exc, dict) or set(exc) != EXCEPTION_KEYS:
            _fail_report(report, "BAD_EXCEPTION", f"approved_exceptions[{i}] bad keys")
            continue
        key = (exc["nodeid"], exc["disposition"])
        if key in seen_keys:
            _fail_report(report, "DUPLICATE_EXCEPTION",
                         f"duplicate approved exception for {key[0]}/{key[1]}")
        seen_keys.add(key)
        if not S.valid_nodeid(exc["nodeid"]) or not in_scope(exc["nodeid"]):
            _fail_report(report, "BAD_EXCEPTION", f"approved_exceptions[{i}] nodeid invalid/out of scope")
        if not isinstance(exc["environments"], list) or not exc["environments"] or not all(S.ENV_KEY_RE.match(str(e)) for e in exc["environments"]):
            _fail_report(report, "BAD_EXCEPTION", f"approved_exceptions[{i}] bad environments")
        # Approved exceptions may cover conditional skips ONLY — never
        # failures, xfails, xpasses or missing execution.
        if exc["disposition"] != "skipped":
            _fail_report(report, "BAD_EXCEPTION", f"approved_exceptions[{i}] disposition must be 'skipped'")
        # F2: the approved reason must be one of the reviewed reason
        # CLASSIFICATIONS — arbitrary text and "unclassified" can never
        # be an approved reason.
        if exc["reason"] not in S.APPROVED_REASON_CLASSES:
            _fail_report(report, "BAD_EXCEPTION",
                         f"approved_exceptions[{i}] reason is not a reviewed approved classification")
        if exc["ratified"] is not True or not isinstance(exc["authorization"], str) or not exc["authorization"]:
            _fail_report(report, "UNRATIFIED_EXCEPTION", f"approved_exceptions[{i}] lacks ratified authorization")
    if expected_digest is not None:
        try:
            actual_digest = S.policy_digest(obj)
        except (KeyError, TypeError, AttributeError):
            actual_digest = None
        if actual_digest != expected_digest:
            _fail_report(report, "POLICY_DIGEST_MISMATCH",
                         "enforcement-relevant policy fingerprint != owner-ratified anchor")
    for i, p in enumerate(obj["discovery_proposals"]):
        if not isinstance(p, dict) or set(p) != PROPOSAL_KEYS:
            _fail_report(report, "BAD_PROPOSAL", f"discovery_proposals[{i}] bad keys")
            continue
        if not S.valid_nodeid(p["nodeid"]):
            _fail_report(report, "BAD_PROPOSAL", f"discovery_proposals[{i}] invalid nodeid")
        if p["status"] != "proposed":
            _fail_report(report, "BAD_PROPOSAL", f"discovery_proposals[{i}] status must be 'proposed'")
        # F2: proposal reason payloads also carry classifications under
        # disposition-policy/v2 (semantically equivalent representation).
        if p.get("reason") not in S.REASON_CLASS_SET:
            _fail_report(report, "BAD_PROPOSAL",
                         f"discovery_proposals[{i}] reason is not a closed classification")
    return obj


# -------------------------------------------------------------- collection
def verify_collection(manifest, collected_nodeids, report):
    dup = len(collected_nodeids) != len(set(collected_nodeids))
    if dup:
        _fail_report(report, "DUPLICATE_COLLECTED_ID", "collected nodeids contain duplicates")
    collected = set(collected_nodeids)
    expected = set(manifest["membership"])
    missing = sorted(expected - collected)
    extra = sorted(collected - expected)
    for nid in missing:
        _fail_report(report, "MISSING_PROTECTED", nid)
    for nid in extra:
        _fail_report(report, "UNAUTHORIZED_ADDITION", nid)
    return not (missing or extra or dup)


# ---------------------------------------------------------------- evidence
def _load_evidence(path, report):
    records = []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, 1):
                line = line.rstrip("\n")
                if not line:
                    continue
                try:
                    rec = S.strict_json_loads(line)
                except ValueError as exc:
                    _fail_report(report, "MALFORMED_EVIDENCE", f"line {lineno}: {exc}")
                    continue
                if not isinstance(rec, dict) or rec.get("schema") != S.EVIDENCE_SCHEMA or rec.get("type") not in S.RECORD_TYPES:
                    _fail_report(report, "MALFORMED_EVIDENCE", f"line {lineno}: bad schema/type")
                    continue
                # F2: a case "reason" may only carry a closed reason
                # classification — raw/attacker-controlled text is not a
                # valid evidence representation.
                if rec["type"] == "case" and "reason" in rec and not S.valid_reason_field(rec["reason"]):
                    _fail_report(report, "MALFORMED_EVIDENCE",
                                 f"line {lineno}: unsupported reason representation")
                    continue
                records.append(rec)
    except OSError as exc:
        _fail_report(report, "MISSING_EVIDENCE", f"{path}: {exc}")
        return None
    return records


def _case_disposition(phases):
    """Derive per-case disposition from phase records.

    Returns (disposition, reason, error_kind). Legitimate setup skip has no
    call phase. Teardown is always expected for executed cases.
    """
    setup = phases.get("setup")
    call = phases.get("call")
    teardown = phases.get("teardown")
    if setup is None:
        return ("missing", None, "no setup record")
    if setup["outcome"] == "skipped":
        return ("skipped", setup.get("reason"), "setup")
    if setup["outcome"] == "failed":
        return ("error", None, "setup")
    if call is None:
        return ("missing", None, "missing call phase after passed setup")
    if call["outcome"] == "skipped":
        if call.get("wasxfail"):
            return ("xfailed", call.get("reason"), None)
        return ("skipped", call.get("reason"), "call")
    if call["outcome"] == "passed":
        disp = "xpassed" if call.get("wasxfail") else "passed"
    else:
        disp = "xpassed_strict" if call.get("wasxfail") else "failed"
    if teardown is None:
        return ("missing", None, "missing teardown phase")
    if teardown["outcome"] == "failed":
        return ("error", None, "teardown")
    return (disp, call.get("reason"), None)


def _reason_matches(approved, observed):
    """F2: reason comparison is exact equality on closed classifications.

    Only a reviewed approved classification may satisfy an exception;
    ``unclassified`` and any non-class value can never approve a protected
    disposition. No substring or prefix matching."""
    return approved in S.APPROVED_REASON_CLASSES and approved == observed


def verify_evidence(evidence_path, manifest, policy, mode, expect, report,
                    shard=False):
    records = _load_evidence(evidence_path, report)
    if records is None:
        return
    if not records or records[0].get("type") != "header":
        _fail_report(report, "MALFORMED_EVIDENCE", "first record is not a header")
        return

    headers = [r for r in records if r["type"] == "header"]
    sessions = [r for r in records if r["type"] == "session"]
    collections = [r for r in records if r["type"] == "collection"]
    cases = [r for r in records if r["type"] == "case"]
    deselected = []
    for r in records:
        if r["type"] == "deselected":
            deselected.extend(r.get("nodeids", []))
    if len(headers) != 1:
        _fail_report(report, "DUPLICATE_RECORD", f"{len(headers)} header records")
    if len(sessions) > 1:
        _fail_report(report, "DUPLICATE_RECORD", f"{len(sessions)} session records")
    if len(collections) > 1:
        _fail_report(report, "DUPLICATE_RECORD", f"{len(collections)} collection records")
    # Valid record order: header -> collection -> case/deselected -> session.
    # No records may follow the terminal session record.
    _RANK = {"header": 0, "collection": 1, "case": 2, "deselected": 2, "session": 3}
    prev_rank = -1
    for rec in records:
        rank = _RANK.get(rec["type"], 9)
        if rank < prev_rank:
            _fail_report(report, "BAD_RECORD_ORDER", f"record order violated at {rec['type']}")
            break
        prev_rank = rank
    if not sessions or records[-1].get("type") != "session":
        _fail_report(report, "INCOMPLETE_SESSION", "no terminal session record")
        return
    session = sessions[0]
    if session.get("status") != "complete":
        _fail_report(report, "INCOMPLETE_SESSION", "session status not complete")
    if mode == "enforce" and session.get("exitstatus") != 0:
        _fail_report(report, "NONZERO_EXIT",
                     f"enforcement requires pytest exitstatus 0, got {session.get('exitstatus')!r}")
    if not collections:
        _fail_report(report, "MISSING_COLLECTION_EVIDENCE", "no collection record")
        return
    collection = collections[0]
    if collection.get("status") != "complete":
        _fail_report(report, "INCOMPLETE_COLLECTION", "collection status not complete")
        return
    if shard:
        # CIPR shard evidence must carry its partition block and the fully
        # observed canonical collection; completeness across shards is a
        # union-level property verified by governance.partition_verify.
        part = collection.get("partition")
        if not isinstance(part, dict) or not isinstance(collection.get("canonical_nodeids"), list):
            _fail_report(report, "MISSING_PARTITION",
                         "shard evidence lacks partition block or canonical_nodeids")

    # Identity cross-check: asserted env vs expected (verified by caller).
    asserted = headers[0].get("asserted", {})
    checks = (
        ("commit", expect.get("commit")),
        ("tree", expect.get("tree")),
        ("ci_run_id", expect.get("run")),
        ("ci_attempt", expect.get("attempt")),
        ("ci_job", expect.get("job")),
        ("env_key", expect.get("env_key")),
    )
    for field, want in checks:
        if want is not None and str(asserted.get(field)) != str(want):
            _fail_report(report, "IDENTITY_MISMATCH", f"{field}: asserted={asserted.get(field)!r} expected={want!r}")
    # Environment identity (H2): enforcement requires an expected,
    # well-formed env key — unknown environments never inherit exceptions.
    env_key = str(asserted.get("env_key") or "")
    if mode == "enforce":
        if not expect.get("env_key"):
            _fail_report(report, "MISSING_EXPECTATION", "enforce mode requires --expect-env-key")
        if not S.ENV_KEY_RE.match(env_key):
            _fail_report(report, "BAD_ENV_IDENTITY", f"unsupported/ambiguous env_key {env_key!r}")

    # Execution-session collection must cover the manifest exactly within
    # protected scope (manifest ⊆ session collection, equality in scope).
    collected = collection.get("nodeids") or []
    if len(collected) != len(set(collected)):
        _fail_report(report, "DUPLICATE_COLLECTED_ID", "session collection has duplicates")
    protected_collected = sorted(n for n in collected if in_manifest_scope(manifest, n))
    if shard:
        # Shard scope: protected coverage is a union property; deselected
        # identities are the legitimate unassigned remainder, not
        # violations. Per-member execution/disposition checks below still
        # apply to everything this shard collected.
        _note(report, "PARTITION_SCOPE",
              "shard-scoped verification: manifest coverage deferred to union")
    else:
        verify_collection(manifest, protected_collected, report)
        for nid in deselected:
            if in_manifest_scope(manifest, nid):
                _fail_report(report, "DESELECTED_PROTECTED", nid)
    collected_set = set(collected)

    # Phase records.
    seen = set()
    phases_by_case = {}
    for rec in cases:
        nid = rec.get("nodeid")
        when = rec.get("when")
        if not isinstance(nid, str) or when not in S.PHASES:
            _fail_report(report, "MALFORMED_EVIDENCE", f"bad case record: {rec!r}")
            continue
        if nid not in collected_set:
            _fail_report(report, "CASE_OUTSIDE_COLLECTION", f"{nid} has case records but was not collected")
        key = (nid, when)
        if key in seen:
            _fail_report(report, "DUPLICATE_PHASE", f"repeated {when} record for {nid}")
        seen.add(key)
        phases_by_case.setdefault(nid, {})[when] = rec

    exceptions = {}
    if policy:
        for exc in policy["approved_exceptions"]:
            if isinstance(exc, dict) and "nodeid" in exc and "disposition" in exc:
                exceptions[(exc["nodeid"], exc["disposition"])] = exc

    dispositions = {"protected": {}, "unprotected": {}}
    for nid in sorted(phases_by_case):
        phases = phases_by_case[nid]
        scope = "protected" if in_manifest_scope(manifest, nid) else "unprotected"
        disp, reason, err = _case_disposition(phases)
        if disp == "missing":
            _fail_report(report, "MISSING_PHASE", f"{nid}: {err}")
            continue
        dispositions[scope][nid] = {"disposition": disp, "reason": reason}
        if scope != "protected" or disp == "passed":
            continue
        exc = exceptions.get((nid, disp))
        approved = (exc is not None and env_key in exc["environments"]
                    and _reason_matches(exc.get("reason"), reason))
        if approved:
            _note(report, "APPROVED_DISPOSITION", f"{nid}: {disp} ({reason or 'no reason'})")
        elif mode == "enforce":
            if exc is not None and env_key in exc["environments"]:
                detail = f"{nid}: {disp} in {env_key} — reason does not match the approved exception"
            else:
                detail = f"{nid}: {disp} in {env_key}"
            _fail_report(report, "UNAPPROVED_DISPOSITION", detail)
        else:
            _note(report, "OBSERVED_DISPOSITION", f"{nid}: {disp} in {env_key} ({reason or 'no reason'})")

    # Manifest members with no execution records and not deselected.
    for nid in manifest["membership"]:
        if nid in phases_by_case or nid in deselected:
            continue
        if nid in collected:
            _fail_report(report, "MISSING_EXECUTION", f"{nid} collected but has no records")
        # Absent from collection entirely -> MISSING_PROTECTED already fired.

    report["dispositions"] = dispositions
    report["session_exitstatus"] = session.get("exitstatus")


# ---------------------------------------------------------- change inventory
GOVERNANCE_PATHS = {
    "backend/governance/protected_manifest.json": "MANIFEST_CHANGE",
    "backend/governance/disposition_policy.json": "POLICY_CHANGE",
    "backend/governance/verify.py": "GOVERNANCE_INFRA_CHANGE",
    "backend/governance/reporter.py": "GOVERNANCE_INFRA_CHANGE",
    "backend/governance/evidence_schema.py": "GOVERNANCE_INFRA_CHANGE",
    "backend/tests/test_governance_verifier.py": "GOVERNANCE_TEST_CHANGE",
    "backend/tests/test_governance_reporter.py": "GOVERNANCE_TEST_CHANGE",
    "backend/governance/partition.py": "GOVERNANCE_INFRA_CHANGE",
    "backend/governance/partition_verify.py": "GOVERNANCE_INFRA_CHANGE",
    "backend/tests/test_governance_partition.py": "GOVERNANCE_TEST_CHANGE",
    "backend/tests/test_governance_partition_verify.py": "GOVERNANCE_TEST_CHANGE",
}


def _blob_hash(repo, ref, path):
    try:
        out = subprocess.run(
            ["git", "show", f"{ref}:{path}"], cwd=repo, capture_output=True,
            timeout=15, check=False,
        )
        if out.returncode != 0:
            return None
        return S.sha256_bytes(out.stdout)
    except (OSError, subprocess.SubprocessError):
        return None


def _worktree_hash(repo, path):
    full = os.path.join(repo, path)
    return S.sha256_file(full) if os.path.isfile(full) else None


def change_inventory(repo, base, head, report, enforce=False):
    """Classified change inventory vs the accepted base.

    Mechanical enforcement (``enforce``): protected-file structural
    changes (add/remove/rename = membership-structure evolution) are
    violations — ratified membership cannot evolve silently. Protected
    *source* edits and all governance-surface changes are surfaced as
    observations; owner semantic review remains the procedural gate
    (H6 — no PR self-authorizes through a matching internal digest)."""
    if head == "WORKTREE":
        diff_args = ["git", "diff", "--name-status", "-M", base]
    else:
        # Two-tree diff (base vs head trees): equivalent to the PR delta and
        # does not require merge-base history — works under shallow fetches.
        diff_args = ["git", "diff", "--name-status", "-M", base, head]
    diff = subprocess.run(
        diff_args, cwd=repo, capture_output=True, text=True, timeout=30,
        check=False,
    )
    if diff.returncode != 0:
        _fail_report(report, "DIFF_FAILED", diff.stderr.strip()[:300])
        return []
    changes = []
    for line in diff.stdout.splitlines():
        parts = line.split("\t")
        status = parts[0]
        paths = parts[1:]
        for path in paths:
            if S.is_protected_repo_path(path):
                cls = "PROTECTED_SOURCE_CHANGE"
                if status.startswith("D"):
                    cls = "PROTECTED_FILE_REMOVED"
                elif status.startswith("A"):
                    cls = "PROTECTED_FILE_ADDED"
                elif status.startswith("R"):
                    cls = "PROTECTED_FILE_RENAMED"
            elif path in GOVERNANCE_PATHS:
                cls = GOVERNANCE_PATHS[path]
            elif path.startswith(".github/workflows/"):
                cls = "WORKFLOW_CHANGE"
            elif path == "scripts/test-ci-paths.ps1":
                cls = "CLASSIFIER_CHANGE"
            else:
                cls = "OTHER"
            changes.append(
                {
                    "path": path,
                    "status": status,
                    "classification": cls,
                    "base_sha256": _blob_hash(repo, base, path),
                    "head_sha256": _worktree_hash(repo, path) if head == "WORKTREE" else _blob_hash(repo, head, path),
                }
            )
            if cls.startswith("PROTECTED"):
                _note(report, "PROTECTED_CHANGE", f"{status} {path}")
                if enforce and cls != "PROTECTED_SOURCE_CHANGE":
                    _fail_report(report, "PROTECTED_STRUCTURE_CHANGE",
                                 f"{status} {path}: protected membership structure cannot evolve without ratified-digest evolution")
    report["changes"] = changes
    return changes


# ---------------------------------------------------------- tested identity
def _head_identity(repo):
    """HEAD commit identity read from the raw commit object.

    Parent SHAs come from the object's ``parent`` header lines, so they are
    available even in shallow checkouts (actions/checkout fetch-depth:1)
    where parent objects are absent and revision machinery grafts them
    away — ``cat-file`` dumps the object itself, bypassing grafting."""
    try:
        out = subprocess.run(
            ["git", "cat-file", "commit", "HEAD"],
            cwd=repo, capture_output=True, text=True, timeout=15, check=False,
        )
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo, capture_output=True, text=True, timeout=15, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0 or head.returncode != 0:
        return None
    tree = None
    parents = []
    for line in out.stdout.splitlines():
        if line.startswith("tree "):
            tree = line.split()[1]
        elif line.startswith("parent "):
            sha = line.split()[1]
            if S.HEX40_RE.match(sha):
                parents.append(sha)
    checkout = head.stdout.strip()
    if not S.HEX40_RE.match(checkout) or tree is None:
        return None
    return {"checkout": checkout, "tree": tree, "parents": parents}


def verify_tested_identity(repo, report, expect_checkout=None,
                           expect_parent1=None, expect_parent2=None):
    """F4: verify the immutable identity of the tested checkout.

    ``expect_checkout``: HEAD must equal it — pull_request: ``github.sha``
    (the ephemeral tested-merge commit); push: the pushed commit.
    ``expect_parent1``/``expect_parent2``: for a pull_request synthetic
    merge, HEAD's first parent must equal the event's immutable
    ``pull_request.base.sha`` and the second parent ``pull_request.head.sha``.
    This anchors the tested merge to event identities — never to a mutable
    ref like ``github.base_ref``, which resolves to whatever the base branch
    currently points at. Parent expectations are mandatory when given: an
    absent or mismatching parent is a violation, not a skipped check."""
    ident = _head_identity(repo)
    head = ident["checkout"] if ident else None
    tree = ident["tree"] if ident else None
    parents = ident["parents"] if ident else []
    parent1 = parents[0] if len(parents) >= 1 else None
    parent2 = parents[1] if len(parents) >= 2 else None
    report["tested_identity"] = {
        "checkout": head, "tree": tree,
        "parent1": parent1, "parent2": parent2,
    }
    if head is None:
        _fail_report(report, "IDENTITY_UNAVAILABLE", "cannot resolve tested checkout HEAD")
        return
    if expect_checkout is not None and head != expect_checkout:
        _fail_report(report, "IDENTITY_MISMATCH",
                     f"checkout {head} != expected {expect_checkout}")
    if expect_parent1 is not None and parent1 != expect_parent1:
        _fail_report(report, "IDENTITY_MISMATCH",
                     f"first parent {parent1} != event base {expect_parent1}")
    if expect_parent2 is not None and parent2 != expect_parent2:
        _fail_report(report, "IDENTITY_MISMATCH",
                     f"second parent {parent2} != event head {expect_parent2}")


# -------------------------------------------------------------------- main
def _new_report():
    return {"violations": [], "observations": []}


def _emit(report, mode):
    report["mode"] = mode
    report["result"] = "violations" if report["violations"] else "no-structural-failures"
    print(json.dumps(report, indent=2, sort_keys=True))
    return 1 if report["violations"] else 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="governance.verify")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("manifest")
    p.add_argument("--manifest", required=True)
    p.add_argument("--require-ratified", action="store_true")

    p = sub.add_parser("policy")
    p.add_argument("--policy", required=True)
    p.add_argument("--require-ratified", action="store_true")

    p = sub.add_parser("collection")
    p.add_argument("--manifest", required=True)
    p.add_argument("--collected-file", required=True)

    p = sub.add_parser("evidence")
    p.add_argument("--evidence", required=True)
    p.add_argument("--manifest", required=True)
    p.add_argument("--policy", required=True)
    p.add_argument("--mode", choices=["discovery", "enforce"], default="discovery")
    p.add_argument("--expect-commit")
    p.add_argument("--expect-tree")
    p.add_argument("--expect-run")
    p.add_argument("--expect-attempt")
    p.add_argument("--expect-job")
    p.add_argument("--expect-env-key")
    p.add_argument("--shard", action="store_true",
                   help="verify shard-scoped evidence (union coverage is partition_verify's job)")

    p = sub.add_parser("partition-evidence")
    p.add_argument("--evidence-dir", required=True)
    p.add_argument("--manifest", required=True)
    p.add_argument("--policy", required=True)
    p.add_argument("--mode", choices=["discovery", "enforce"], default="discovery")
    p.add_argument("--expect-commit")
    p.add_argument("--expect-tree")
    p.add_argument("--expect-run")
    p.add_argument("--expect-attempt")
    p.add_argument("--expect-job-prefix")
    p.add_argument("--expect-env-key")
    p.add_argument("--expect-n", type=int)
    p.add_argument("--expect-set")
    p.add_argument("--expect-order")
    p.add_argument("--env-dir")
    p.add_argument("--designated-shard", type=int)
    p.add_argument("--expect-producer-job")

    p = sub.add_parser("change-inventory")
    p.add_argument("--base", required=True)
    p.add_argument("--head", default="HEAD")
    p.add_argument("--repo", default=".")
    p.add_argument("--enforce", action="store_true")

    p = sub.add_parser("tested-identity")
    p.add_argument("--repo", default=".")
    p.add_argument("--expect-checkout")
    p.add_argument("--expect-parent1")
    p.add_argument("--expect-parent2")

    args = ap.parse_args(argv)
    report = _new_report()

    if args.cmd == "manifest":
        obj = _load_json_file(args.manifest, report, "manifest")
        if obj is not None:
            validate_manifest(obj, report, require_ratified=args.require_ratified,
                              expected_digest=S.RATIFIED_MEMBERSHIP_DIGEST if args.require_ratified else None)
        return _emit(report, "manifest")

    if args.cmd == "policy":
        obj = _load_json_file(args.policy, report, "policy")
        if obj is not None:
            validate_policy(obj, report, require_ratified=args.require_ratified,
                            expected_digest=S.RATIFIED_POLICY_DIGEST if args.require_ratified else None)
        return _emit(report, "policy")

    if args.cmd == "collection":
        obj = _load_json_file(args.manifest, report, "manifest")
        if obj is not None:
            manifest = validate_manifest(obj, report)
            if manifest is not None:
                try:
                    with open(args.collected_file, "r", encoding="utf-8") as fh:
                        collected = [ln.strip() for ln in fh if ln.strip()]
                except OSError as exc:
                    _fail_report(report, "MISSING_COLLECTION_EVIDENCE", str(exc))
                else:
                    verify_collection(manifest, collected, report)
        return _emit(report, "collection")

    if args.cmd == "evidence":
        enforce = args.mode == "enforce"
        mobj = _load_json_file(args.manifest, report, "manifest")
        pobj = _load_json_file(args.policy, report, "policy")
        manifest = (
            validate_manifest(mobj, report, require_ratified=enforce,
                              expected_digest=S.RATIFIED_MEMBERSHIP_DIGEST if enforce else None)
            if mobj is not None else None
        )
        scope = (lambda n: in_manifest_scope(manifest, n)) if manifest is not None else None
        policy = validate_policy(pobj, report, in_scope=scope, require_ratified=enforce,
                                 expected_digest=S.RATIFIED_POLICY_DIGEST if enforce else None) if pobj is not None else None
        expect = {
            "commit": args.expect_commit,
            "tree": args.expect_tree,
            "run": args.expect_run,
            "attempt": args.expect_attempt,
            "job": args.expect_job,
            "env_key": args.expect_env_key,
        }
        if manifest is not None and policy is not None:
            verify_evidence(args.evidence, manifest, policy, args.mode, expect, report,
                            shard=args.shard)
        return _emit(report, args.mode)

    if args.cmd == "partition-evidence":
        enforce = args.mode == "enforce"
        mobj = _load_json_file(args.manifest, report, "manifest")
        pobj = _load_json_file(args.policy, report, "policy")
        manifest = (
            validate_manifest(mobj, report, require_ratified=enforce,
                              expected_digest=S.RATIFIED_MEMBERSHIP_DIGEST if enforce else None)
            if mobj is not None else None
        )
        scope = (lambda n: in_manifest_scope(manifest, n)) if manifest is not None else None
        policy = validate_policy(pobj, report, in_scope=scope, require_ratified=enforce,
                                 expected_digest=S.RATIFIED_POLICY_DIGEST if enforce else None) if pobj is not None else None
        expect = {
            "commit": args.expect_commit,
            "tree": args.expect_tree,
            "run": args.expect_run,
            "attempt": args.expect_attempt,
            "job_prefix": args.expect_job_prefix,
            "env_key": args.expect_env_key,
            "n": args.expect_n,
            "set_digest": args.expect_set,
            "order_digest": args.expect_order,
            "producer_job": args.expect_producer_job,
        }
        if manifest is not None and policy is not None:
            from . import partition_verify
            partition_verify.verify_partition(args.evidence_dir, manifest, policy,
                                              args.mode, expect, report,
                                              env_dir=args.env_dir,
                                              designated_shard=args.designated_shard)
        return _emit(report, args.mode)

    if args.cmd == "change-inventory":
        change_inventory(args.repo, args.base, args.head, report, enforce=args.enforce)
        return _emit(report, "change-inventory")

    if args.cmd == "tested-identity":
        verify_tested_identity(args.repo, report,
                               expect_checkout=args.expect_checkout,
                               expect_parent1=args.expect_parent1,
                               expect_parent2=args.expect_parent2)
        return _emit(report, "tested-identity")

    return 2


if __name__ == "__main__":
    sys.exit(main())
