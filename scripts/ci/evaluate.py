"""governance-accept — independent applicability evaluation + aggregate check.

Independently re-derives required-job applicability (segment-table logic —
deliberately NOT the classifier's regex engine) from the raw changed-file
inventory, cross-checks the primary classifier's outputs, then evaluates
each required job's actual result. Fail-closed in every direction.
Contract ci-accept/v2 adds mandatory run_id/run_attempt binding
(provider env GITHUB_RUN_ID/GITHUB_RUN_ATTEMPT in CI; explicit synthetic
values in local tests — never confused with provider-bound evidence).

Aggregate rules:
  changes job         -> MANDATORY prerequisite; its actual result must
                         be "success". A valid classification artifact
                         or independent reclassification can never
                         substitute for successful prerequisite
                         execution. failed/cancelled/skipped/missing/
                         malformed -> FAIL (conservative downstream
                         execution does not rescue the aggregate)
  applicable job      -> result must be "success"
  non-applicable job  -> result may be "skipped" or "success"
  missing/unknown/failed/cancelled/timed-out required result -> FAIL
  classifier failure / malformed outputs -> FAIL
  evaluator failure   -> FAIL
  classification disagreement -> FAIL
  push event          -> ALL jobs applicable; every result must be "success"

Usage (CI):
    python scripts/ci/evaluate.py --event <e> --needs-json "$NEEDS_JSON" \
        --repo . --base <sha> --head <sha> --json-out accept-result.json
"""
import json
import sys

SCHEMA = "ci-accept/v2"  # v2 adds mandatory run_id/run_attempt evidence fields
EXPECTED_JOBS = ("backend-312", "backend-314", "frontend", "tauri-check", "package")
GROUPS = ("backend", "frontend", "tauri", "package")

_GROUP_TO_JOBS = {
    "backend": ("backend-312", "backend-314"),
    "frontend": ("frontend",),
    "tauri": ("tauri-check",),
    "package": ("package",),
}

_DOC_SAFE_BASENAMES = {
    ".gitignore", ".gitattributes", ".editorconfig", ".mailmap",
    ".dockerignore", "LICENSE", "LICENSE.md", "LICENSE.txt",
    "README", "README.md", "CHANGELOG.md", "CODEOWNERS",
}


def _doc_safe(p):
    if p.startswith("docs/"):
        return True
    if p.startswith(".github/") and not p.startswith(".github/workflows/"):
        return True
    b = p.rsplit("/", 1)[-1]
    return b in _DOC_SAFE_BASENAMES or b.endswith(".md")


def _seg(p):
    return [s for s in p.replace("\\", "/").split("/") if s]


def _independent_applicable(group, path):
    """Independent rule expression — segment tables, not the regex engine."""
    s = _seg(path)
    if not s:
        return False
    wf = s[:2] == [".github", "workflows"]
    if group == "backend":
        return s[0] in ("backend", "scripts") or wf
    if group == "frontend":
        return (s[:2] == ["apps", "desktop"]) or s[0] == "scripts" or wf
    if group == "tauri":
        return (
            (s[:3] == ["apps", "desktop", "src-tauri"])
            or (s[:2] == ["apps", "desktop"] and s[2:3] and s[2] in
                ("package.json", "package-lock.json"))
            or s[0] == "scripts" or wf
        )
    if group == "package":
        return (
            (s[:2] == ["backend", "atomic-backend.spec"])
            or (s[:2] == ["backend", "sidecar_entry.py"])
            or (s[:2] == ["backend", "pyproject.toml"])
            or (s[:2] == ["backend", "ffmpeg-manifest.json"])
            or (s[:2] == ["scripts", "validate.ps1"])
            or (s[:2] == ["scripts", "build-sidecar.ps1"])
            or (s[:2] == ["scripts", "fetch-ffmpeg.ps1"])
            or s[:2] == ["scripts", "ci"]
            or s[:3] == ["apps", "desktop", "src-tauri"]
            or wf
        )
    return False


def independent_classify(files, event_name):
    """files: list of normalized relative paths (all directions applied)."""
    if event_name == "workflow_dispatch":
        return {g: True for g in GROUPS}, ["manual-dispatch"]
    if event_name not in ("pull_request", "push"):
        return {g: True for g in GROUPS}, [f"unsupported-event:{event_name}"]
    if not files:
        return {g: True for g in GROUPS}, ["empty-inventory"]
    unknown = [p for p in files if not _doc_safe(p)
               and not any(_independent_applicable(g, p) for g in GROUPS)]
    if unknown:
        return {g: True for g in GROUPS}, ["unknown-paths"] + unknown
    return {g: any(_independent_applicable(g, p) for p in files)
            for g in GROUPS}, []


def _norm_path(p):
    p = p.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def all_paths_from_records(records):
    """Return (paths, error). A malformed record — missing status, empty
    path list, wrong arity — invalidates the whole inventory contract:
    it returns an error so the caller treats it as retrieval failure,
    never a silently smaller valid inventory."""
    out = []
    for status, fields in records:
        status = status.strip()
        paths = [_norm_path(f) for f in fields if f.strip()]
        if not status:
            return None, "missing-status"
        if status.startswith(("R", "C")):
            if not status[1:].isdigit() or len(paths) != 2:
                return None, f"malformed-record:{status}"
        elif status in ("A", "M", "D", "T"):
            if len(paths) != 1:
                return None, f"malformed-record:{status}"
        else:
            return None, f"unknown-status:{status}"
        out.extend(paths)
    return sorted({p for p in out if p}), None


def _valid_identity(v):
    """Provider/supplied run and attempt identities must be explicit
    positive integers. Missing, empty, malformed or non-positive values
    are rejected — never silently defaulted."""
    try:
        return isinstance(v, (str, int)) and int(v) > 0
    except (TypeError, ValueError):
        return False


def evaluate(event_name, files, primary_outputs, needs,
             run_id=None, run_attempt=None):
    """Return (result_dict, ok: bool). Pure decision function."""
    errors = []
    result = {"schema": SCHEMA, "event": event_name,
              "run_id": str(run_id) if run_id is not None else "",
              "run_attempt": str(run_attempt) if run_attempt is not None else "",
              "disposition": "FAIL", "jobs": {}, "failures": []}

    # --- mandatory execution-identity binding (CIH-36/37) ---
    if not _valid_identity(run_id):
        errors.append("invalid-run-identity")
    if not _valid_identity(run_attempt):
        errors.append("invalid-attempt-identity")

    # --- mandatory changes-job prerequisite (F-CI13 / BR1) ---
    # needs.changes.result is the provider's actual job conclusion —
    # needs.changes.outputs (the artifact) is only meaningful once the
    # producing job itself succeeded.
    ch = needs.get("changes") if isinstance(needs, dict) else None
    if ch is None:
        errors.append("missing-changes-result")
    elif not isinstance(ch, dict):
        errors.append("malformed-changes-result")
    elif ch.get("result") != "success":
        errors.append(f"changes-not-success:{ch.get('result')}")
    result["changes"] = {"result": ch.get("result")
                         if isinstance(ch, dict) else None,
                         "required": True}

    # --- classifier contract validation (CIH-06) ---
    if not isinstance(primary_outputs, dict):
        errors.append("missing-classifier-outputs")
        primary_outputs = {}
    for g in GROUPS:
        v = primary_outputs.get(g)
        if v not in ("true", "false", True, False):
            errors.append(f"malformed-output:{g}")
    cstatus = primary_outputs.get("status")
    if cstatus not in ("ok", "fallback"):
        errors.append("malformed-status")

    # --- independent applicability (CIH-02) ---
    ind_groups, ind_notes = independent_classify(
        files if files else [], event_name)
    result["independent"] = {"groups": ind_groups, "notes": ind_notes}

    disagreement = []
    if not errors:
        for g in GROUPS:
            prim = primary_outputs.get(g) in ("true", True)
            if prim != ind_groups[g]:
                disagreement.append(g)
        if disagreement:
            errors.append("classification-disagreement:" + ",".join(disagreement))

    # --- per-job evaluation (CIH-07/08) ---
    if event_name == "push":
        applicable = {j: True for j in EXPECTED_JOBS}
    else:
        applicable = {}
        for g in GROUPS:
            for j in _GROUP_TO_JOBS[g]:
                applicable[j] = ind_groups[g]

    for j in EXPECTED_JOBS:
        info = needs.get(j, {}) if isinstance(needs, dict) else {}
        r = info.get("result")
        req = applicable.get(j, True)
        entry = {"applicable": req, "result": r}
        if req:
            ok = r == "success"
            if not ok:
                errors.append(f"applicable-not-success:{j}={r}")
        else:
            ok = r in ("skipped", "success")
            if not ok:
                errors.append(f"nonapplicable-invalid:{j}={r}")
        entry["ok"] = ok
        result["jobs"][j] = entry

    result["failures"] = errors
    if not errors:
        result["disposition"] = "PASS"
    return result, not errors


def retrieve_files(repo, base, head):
    import subprocess
    if not base or set(base) == {"0"}:
        return None, "unresolvable-base"
    out = subprocess.run(
        ["git", "-C", repo, "diff", "--name-status", f"{base}...{head or 'HEAD'}"],
        capture_output=True, text=True, timeout=120)
    if out.returncode != 0:
        return None, "diff-failed"
    recs = []
    for line in out.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        recs.append((parts[0], parts[1:]))
    return all_paths_from_records(recs)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--event", required=True)
    ap.add_argument("--base", default="")
    ap.add_argument("--head", default="")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--needs-json", required=True)
    ap.add_argument("--files", default="")
    ap.add_argument("--run-id", default="")
    ap.add_argument("--run-attempt", default="")
    ap.add_argument("--json-out", required=True)
    a = ap.parse_args(argv)

    needs = json.loads(a.needs_json)
    primary = (needs.get("changes") or {}).get("outputs") or {}

    if a.files:
        files = [l.strip() for l in open(a.files, encoding="utf-8") if l.strip()]
    elif a.event in ("pull_request", "push"):
        files, err = retrieve_files(a.repo, a.base, a.head)
        if err:
            files = None
    else:
        files = None

    retrieval_failed = files is None
    if retrieval_failed:
        # Retrieval failed inside the evaluator: do not trust the primary's
        # file-level classification; treat every job as applicable.
        primary["status"] = primary.get("status", "fallback")
        files = []

    result, ok = evaluate(a.event, files, primary, needs,
                          run_id=a.run_id, run_attempt=a.run_attempt)
    if retrieval_failed:
        result["failures"].append("evaluator-retrieval-failed")
        result["disposition"] = "FAIL"
        ok = False
    with open(a.json_out, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, sort_keys=True)
    print(json.dumps(result["disposition"]), result["failures"])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
