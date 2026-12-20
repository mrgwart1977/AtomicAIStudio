"""CI path classifier — primary classification (contract ci-classify/v1).

Fail-CLOSED semantics: unknown paths, retrieval failure, empty or malformed
inventories NEVER produce an all-false applicability result. Every uncertain
state degrades to status="fallback" with ALL groups forced true plus an
explicit machine-readable reason — conservative full verification, never
silent skipping.

Usage (CI):
    python scripts/ci/classify.py --event pull_request --base <sha> \
        --head <sha> --repo . --json-out classify-result.json \
        --github-output "$GITHUB_OUTPUT"

Tests drive classify()/classify_files() directly with fixture inventories.
"""
import json
import re
import subprocess
import sys

SCHEMA = "ci-classify/v1"
GROUPS = ("backend", "frontend", "tauri", "package")

# Primary rule set — mirrors the historical `out <group> '<regex>'` contract.
RULES = {
    "backend": [
        r"^backend/",
        r"^scripts/",
        r"^\.github/workflows/",
    ],
    "frontend": [
        r"^apps/desktop/",
        r"^scripts/",
        r"^\.github/workflows/",
    ],
    "tauri": [
        r"^apps/desktop/(?:src-tauri/|package\.json|package-lock\.json)",
        r"^scripts/",
        r"^\.github/workflows/",
    ],
    "package": [
        r"^backend/(?:atomic-backend\.spec|sidecar_entry\.py|pyproject\.toml|ffmpeg-manifest\.json)",
        r"^scripts/(?:validate\.ps1|build-sidecar\.ps1|fetch-ffmpeg\.ps1|ci/)",
        r"^apps/desktop/src-tauri/",
        r"^\.github/workflows/",
    ],
}

# Paths proven not to affect any verification job. Anything matching a RULE
# is critical anyway; anything outside RULES must appear here or it is an
# UNKNOWN path -> fallback (never silently doc-only).
_DOC_SAFE_BASENAMES = {
    ".gitignore", ".gitattributes", ".editorconfig", ".mailmap",
    ".dockerignore", "LICENSE", "LICENSE.md", "LICENSE.txt",
    "README", "README.md", "CHANGELOG.md", "CODEOWNERS",
}


def _is_doc_safe(path):
    if path.startswith("docs/"):
        return True
    if path.startswith(".github/") and not path.startswith(".github/workflows/"):
        return True
    base = path.rsplit("/", 1)[-1]
    if base in _DOC_SAFE_BASENAMES:
        return True
    if base.endswith(".md"):
        return True
    return False


def normalize_path(p):
    p = p.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def expand_status(status, fields):
    """Yield every applicable path for a name-status record.

    Renames contribute BOTH old and new paths; deletions contribute the
    deleted path; unknown statuses contribute all listed paths and are
    flagged so the caller can force fallback.

    Returns (paths, error_label_or_None). A record that is malformed —
    missing status, empty path list, wrong arity for its status, or an
    unrecognized status — can never silently vanish from the inventory:
    it returns its paths PLUS an error label the caller must propagate
    to a conservative fallback.
    """
    status = status.strip()
    paths = [normalize_path(x) for x in fields if x.strip()]
    if not status:
        return paths, "missing-status"
    if status.startswith("R") or status.startswith("C"):
        # RNNN/CNNN <old> <new> — score suffix and exactly two paths required.
        if not status[1:].isdigit():
            return paths, f"bad-score:{status}"
        if len(paths) != 2:
            return paths, f"incomplete-rename:{status}"
        return paths, None
    if status in ("A", "M", "D", "T"):
        if len(paths) != 1:
            return paths, f"incomplete-record:{status}"
        return paths, None
    return paths, f"unknown-status:{status}"


def classify_files(records, event_name):
    """records: list of (status, [paths]). Returns the v1 result object."""
    paths = []
    malformed = []
    for status, fields in records:
        ps, err = expand_status(status, fields)
        paths.extend(ps)
        if err:
            malformed.append(err)
    paths = [p for p in paths if p]
    unique_paths = sorted(set(paths))
    unknown = [p for p in unique_paths
               if not _is_doc_safe(p)
               and not any(re.match(rx, p) for g in GROUPS for rx in RULES[g])]
    fallback_reasons = []
    if malformed:
        fallback_reasons.extend(sorted(set(malformed)))
    if unknown:
        fallback_reasons.append("unknown-paths")
    if not unique_paths:
        fallback_reasons.append("empty-inventory")
    status = "fallback" if fallback_reasons else "ok"
    if fallback_reasons:
        groups = {g: True for g in GROUPS}
    else:
        groups = {g: any(re.match(rx, p) for p in unique_paths for rx in RULES[g])
                  for g in GROUPS}
    return {
        "schema": SCHEMA,
        "event": event_name,
        "status": status,
        "fallback_reasons": fallback_reasons,
        "file_count": len(unique_paths),
        "files": unique_paths,
        "unknown_paths": unknown,
        "groups": groups,
    }


def retrieve_diff(repo, base, head):
    """Return (records, error). records = [(status,[paths])]."""
    if not base or set(base) == {"0"}:
        return None, "unresolvable-base"
    try:
        out = subprocess.run(
            ["git", "-C", repo, "diff", "--name-status", f"{base}...{head or 'HEAD'}"],
            capture_output=True, text=True, timeout=120)
    except Exception as e:  # noqa: BLE001 — any retrieval failure is fallback
        return None, f"retrieval-exception:{type(e).__name__}"
    if out.returncode != 0:
        return None, "diff-failed"
    records = []
    for line in out.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        records.append((parts[0], parts[1:]))
    return records, None


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--event", required=True)
    ap.add_argument("--base", default="")
    ap.add_argument("--head", default="")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--files-json", default="",
                    help="JSON array of changed paths; bypasses git retrieval")
    ap.add_argument("--json-out", required=True)
    ap.add_argument("--github-output", default="")
    a = ap.parse_args(argv)

    if a.files_json:
        paths = json.loads(open(a.files_json, encoding="utf-8").read() or "[]")
        result = classify_files([("M", [p]) for p in paths], a.event)
    elif a.event == "pull_request" or a.event == "push":
        records, err = retrieve_diff(a.repo, a.base, a.head)
        if err:
            result = {
                "schema": SCHEMA, "event": a.event, "status": "fallback",
                "fallback_reasons": [err], "file_count": 0, "files": [],
                "unknown_paths": [], "groups": {g: True for g in GROUPS},
            }
        else:
            result = classify_files(records, a.event)
    elif a.event == "workflow_dispatch":
        result = {
            "schema": SCHEMA, "event": a.event, "status": "fallback",
            "fallback_reasons": ["manual-dispatch"], "file_count": 0,
            "files": [], "unknown_paths": [],
            "groups": {g: True for g in GROUPS},
        }
    else:
        result = {
            "schema": SCHEMA, "event": a.event, "status": "fallback",
            "fallback_reasons": [f"unsupported-event:{a.event}"], "file_count": 0,
            "files": [], "unknown_paths": [],
            "groups": {g: True for g in GROUPS},
        }

    with open(a.json_out, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, sort_keys=True)
    if a.github_output:
        with open(a.github_output, "a", encoding="utf-8") as f:
            for g in GROUPS:
                f.write(f"{g}=false\n")
            f.write(f"status={result['status']}\n")
    print(json.dumps(result["groups"], sort_keys=True), "status:", result["status"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
