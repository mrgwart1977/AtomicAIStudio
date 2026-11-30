"""Development-only governance verification engine.

Subcommands (stdlib only):

    python -m governance.verify manifest --manifest PATH
    python -m governance.verify policy --policy PATH
    python -m governance.verify collection --manifest PATH --collected-file PATH
    python -m governance.verify evidence --evidence PATH --manifest PATH \
        --policy PATH --mode {discovery,enforce} [--expect-* VALUE]
    python -m governance.verify change-inventory --base REF [--head REF]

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
}


def manifest_scope_paths(manifest):
    """Node-ID path prefix set derived from a manifest's protected_files."""
    return {p.split("/", 1)[1] for p in manifest["protected_files"] if "/" in p}


def in_manifest_scope(manifest, nodeid):
    return S.nodeid_path(nodeid) in manifest_scope_paths(manifest)


def validate_manifest(obj, report, expected_files=None, expected_total=None):
    """Validate a manifest. ``expected_files``/``expected_total`` pin the
    production inventory (defaults: the accepted 19-file / 1770 baseline);
    tests pass synthetic expectations."""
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
    if obj["status"] != "candidate" or obj["ratified"] is not False:
        _fail_report(report, "NOT_CANDIDATE", "manifest must be unratified candidate")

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


def validate_policy(obj, report, in_scope=None):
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
    if obj["status"] != "candidate" or obj["ratified"] is not False:
        _fail_report(report, "UNRATIFIED_POLICY_REQUIRED", "policy must be unratified candidate at this stage")
    if obj["default_disposition"] != "pass":
        _fail_report(report, "BAD_DEFAULT", "default_disposition must be 'pass'")
    for i, exc in enumerate(obj["approved_exceptions"]):
        if not isinstance(exc, dict) or set(exc) != EXCEPTION_KEYS:
            _fail_report(report, "BAD_EXCEPTION", f"approved_exceptions[{i}] bad keys")
            continue
        if not S.valid_nodeid(exc["nodeid"]) or not in_scope(exc["nodeid"]):
            _fail_report(report, "BAD_EXCEPTION", f"approved_exceptions[{i}] nodeid invalid/out of scope")
        if not isinstance(exc["environments"], list) or not exc["environments"] or not all(S.ENV_KEY_RE.match(str(e)) for e in exc["environments"]):
            _fail_report(report, "BAD_EXCEPTION", f"approved_exceptions[{i}] bad environments")
        if exc["disposition"] not in S.DISPOSITIONS:
            _fail_report(report, "BAD_EXCEPTION", f"approved_exceptions[{i}] bad disposition")
        if exc["ratified"] is not True or not isinstance(exc["authorization"], str) or not exc["authorization"]:
            _fail_report(report, "UNRATIFIED_EXCEPTION", f"approved_exceptions[{i}] lacks ratified authorization")
    for i, p in enumerate(obj["discovery_proposals"]):
        if not isinstance(p, dict) or set(p) != PROPOSAL_KEYS:
            _fail_report(report, "BAD_PROPOSAL", f"discovery_proposals[{i}] bad keys")
            continue
        if not S.valid_nodeid(p["nodeid"]):
            _fail_report(report, "BAD_PROPOSAL", f"discovery_proposals[{i}] invalid nodeid")
        if p["status"] != "proposed":
            _fail_report(report, "BAD_PROPOSAL", f"discovery_proposals[{i}] status must be 'proposed'")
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


def verify_evidence(evidence_path, manifest, policy, mode, expect, report):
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
    if not sessions or records[-1].get("type") != "session":
        _fail_report(report, "INCOMPLETE_SESSION", "no terminal session record")
        return
    session = sessions[0]
    if session.get("status") != "complete":
        _fail_report(report, "INCOMPLETE_SESSION", "session status not complete")
    if not collections:
        _fail_report(report, "MISSING_COLLECTION_EVIDENCE", "no collection record")
        return
    collection = collections[0]
    if collection.get("status") != "complete":
        _fail_report(report, "INCOMPLETE_COLLECTION", "collection status not complete")
        return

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

    # Execution-session collection must cover the manifest exactly within
    # protected scope (manifest ⊆ session collection, equality in scope).
    collected = collection.get("nodeids") or []
    if len(collected) != len(set(collected)):
        _fail_report(report, "DUPLICATE_COLLECTED_ID", "session collection has duplicates")
    protected_collected = sorted(n for n in collected if in_manifest_scope(manifest, n))
    verify_collection(manifest, protected_collected, report)
    for nid in deselected:
        if in_manifest_scope(manifest, nid):
            _fail_report(report, "DESELECTED_PROTECTED", nid)

    # Phase records.
    seen = set()
    phases_by_case = {}
    for rec in cases:
        nid = rec.get("nodeid")
        when = rec.get("when")
        if not isinstance(nid, str) or when not in S.PHASES:
            _fail_report(report, "MALFORMED_EVIDENCE", f"bad case record: {rec!r}")
            continue
        key = (nid, when)
        if key in seen:
            _fail_report(report, "DUPLICATE_PHASE", f"repeated {when} record for {nid}")
        seen.add(key)
        phases_by_case.setdefault(nid, {})[when] = rec

    env_key = asserted.get("env_key", "")
    exceptions = {}
    if policy:
        for exc in policy["approved_exceptions"]:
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
        approved = exc is not None and env_key in exc["environments"]
        if approved:
            _note(report, "APPROVED_DISPOSITION", f"{nid}: {disp} ({reason or 'no reason'})")
        elif mode == "enforce":
            _fail_report(report, "UNAPPROVED_DISPOSITION", f"{nid}: {disp} in {env_key}")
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


def change_inventory(repo, base, head, report):
    if head == "WORKTREE":
        diff_args = ["git", "diff", "--name-status", base]
    else:
        diff_args = ["git", "diff", "--name-status", f"{base}...{head}"]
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
    report["changes"] = changes
    return changes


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

    p = sub.add_parser("policy")
    p.add_argument("--policy", required=True)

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

    p = sub.add_parser("change-inventory")
    p.add_argument("--base", required=True)
    p.add_argument("--head", default="HEAD")
    p.add_argument("--repo", default=".")

    args = ap.parse_args(argv)
    report = _new_report()

    if args.cmd == "manifest":
        obj = _load_json_file(args.manifest, report, "manifest")
        if obj is not None:
            validate_manifest(obj, report)
        return _emit(report, "manifest")

    if args.cmd == "policy":
        obj = _load_json_file(args.policy, report, "policy")
        if obj is not None:
            validate_policy(obj, report)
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
        mobj = _load_json_file(args.manifest, report, "manifest")
        pobj = _load_json_file(args.policy, report, "policy")
        manifest = validate_manifest(mobj, report) if mobj is not None else None
        scope = (lambda n: in_manifest_scope(manifest, n)) if manifest is not None else None
        policy = validate_policy(pobj, report, in_scope=scope) if pobj is not None else None
        expect = {
            "commit": args.expect_commit,
            "tree": args.expect_tree,
            "run": args.expect_run,
            "attempt": args.expect_attempt,
            "job": args.expect_job,
            "env_key": args.expect_env_key,
        }
        if manifest is not None and policy is not None:
            verify_evidence(args.evidence, manifest, policy, args.mode, expect, report)
        return _emit(report, args.mode)

    if args.cmd == "change-inventory":
        change_inventory(args.repo, args.base, args.head, report)
        return _emit(report, "change-inventory")

    return 2


if __name__ == "__main__":
    sys.exit(main())
