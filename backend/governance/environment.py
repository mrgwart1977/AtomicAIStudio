"""env-identity:v1 — environment identity and deterministic resolved dependency inventory (REHP-1D).

Captures the identity of the executing environment as a bounded, canonical
record: asserted execution bindings (commit/tree/run/attempt/job), observed
interpreter and platform identity, and a deterministic resolved Python
distribution inventory visible to the collecting interpreter via
``importlib.metadata`` only.

Authority separation is preserved: names and versions do not establish
package-file integrity, complete dependency provenance, binary-content
identity or full machine equivalence. Binding fields are *asserted* (caller
supplied / env vars / git); interpreter, platform and inventory are
*observed* by the executing interpreter. Nothing here is an environment
readiness gate: missing, invalid, unknown and unobservable states remain
explicit and are never silently converted into ready.
"""

from __future__ import annotations

import importlib.metadata
import os
import platform as _platform
import re
import subprocess
import sys

from . import evidence_schema as S

ENV_IDENTITY_SCHEMA = "env-identity/v1"
INVENTORY_SCHEMA = "resolved-inventory/v1"

MAX_INVENTORY_ENTRIES = 4096
MAX_NAME_LEN = 200
MAX_VERSION_LEN = 200
MAX_BOUNDED_FIELD = 128

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_HEX40 = re.compile(r"^[0-9a-f]{40}$")
_ENV_KEY = re.compile(r"^(local|ci)-[a-z0-9]+-py[0-9]+\.[0-9]+$")
_NAME_CLASS = re.compile(r"[-_.]+")

ENTRY_STATUSES = ("ok", "missing-name", "missing-version")

RECORD_LIMITATIONS = (
    (
        "Distribution names and versions do not establish package-file "
        "integrity, complete dependency provenance or supply-chain attestation."
    ),
    (
        "The installed distribution inventory of the collecting interpreter is "
        "not the dependency content of any frozen executable or installer."
    ),
    (
        "Matching inventories alone do not establish full environment "
        "equivalence; interpreter and platform identities are compared "
        "separately and equivalence is never inferred."
    ),
    (
        "Binding fields are asserted, not independently verified; interpreter, "
        "platform and inventory fields are observed by the executing "
        "interpreter."
    ),
)


class EnvironmentRecordError(Exception):
    """Invalid environment record input; refuse rather than degrade."""


def normalize_distribution_name(name) -> str:
    """Canonical distribution name: lowercase, [-_.]+ collapsed to '-'."""
    return _NAME_CLASS.sub("-", str(name).lower())


def _entry(name, version) -> dict:
    reported = "" if name is None else str(name)
    ver = "" if version is None else str(version)
    status = "ok"
    if not reported:
        status = "missing-name"
    elif not ver:
        status = "missing-version"
    return {
        "name": normalize_distribution_name(reported) if reported else "",
        "name_reported": reported,
        "version": ver,
        "status": status,
    }


def _dist_entry(dist) -> dict:
    """Extract (name, version) from an importlib.metadata Distribution."""
    meta = getattr(dist, "metadata", None) or {}
    try:
        name = meta.get("Name")
    except (KeyError, TypeError, AttributeError):
        name = None
    try:
        version = getattr(dist, "version", None)
    except (KeyError, TypeError, AttributeError):
        version = None
    return _entry(name, version)


def resolved_inventory(distributions=None) -> list:
    """Deterministic resolved distribution inventory.

    Every enumerated distribution is recorded; identical and conflicting
    duplicates are preserved, never silently removed or arbitrarily
    selected.
    """
    if distributions is None:
        distributions = list(importlib.metadata.distributions())
    entries = [_dist_entry(d) for d in distributions]
    if len(entries) > MAX_INVENTORY_ENTRIES:
        raise EnvironmentRecordError("inventory exceeds bounded entry count")
    entries.sort(key=lambda e: (e["name"], e["version"], e["name_reported"], e["status"]))
    return entries


def _duplicate_groups(entries) -> tuple:
    by_name = {}
    for e in entries:
        by_name.setdefault(e["name"], set()).add(e["version"])
    identical = set()
    seen = {}
    for e in entries:
        key = (e["name"], e["version"])
        if key in seen:
            identical.add(e["name"])
        seen[key] = True
    conflicting = [
        {"name": n, "versions": sorted(vs)}
        for n, vs in sorted(by_name.items())
        if n and len(vs) > 1
    ]
    return sorted(identical), conflicting


def _completeness(entries, conflicting) -> str:
    """Acceptance eligibility: complete only when every entry carries
    usable metadata and no normalized-name version conflicts exist.
    Structurally valid but incomplete records remain diagnostic evidence
    and are never silently upgraded."""
    if conflicting:
        return "incomplete"
    if any(e["status"] != "ok" for e in entries):
        return "incomplete"
    return "complete"


def inventory_digest(entries) -> str:
    """Digest over canonical inventory entries only — independent of any
    run, attempt, job or commit binding."""
    _validate_entries(entries)
    return S.sha256_bytes(
        S.canonical_json_bytes({"schema": INVENTORY_SCHEMA, "entries": entries})
    )


def _observed_platform() -> dict:
    u = _platform.uname()
    return {"system": u.system, "release": u.release, "machine": u.machine}


def build_record(
    *,
    env_key=None,
    commit=None,
    tree=None,
    source=None,
    ci_run_id=None,
    ci_attempt=None,
    ci_job=None,
    interpreter=None,
    distributions=None,
    shard_index=None,
    shard_count=None,
) -> dict:
    """Assemble an env-identity:v1 record. Unsupplied CI bindings remain
    null for local execution — they are never fabricated."""
    entries = resolved_inventory(distributions)
    identical, conflicting = _duplicate_groups(entries)
    if source is None:
        source = "ci" if os.environ.get("GITHUB_ACTIONS") == "true" else "local"
    binding = {
        "source": source,
        "commit": commit,
        "tree": tree,
        "ci_run_id": ci_run_id,
        "ci_attempt": ci_attempt,
        "ci_job": ci_job,
    }
    # CIPR (REHP-3-A2): explicit shard identity inside the asserted binding —
    # verifiable from record content, not inferred from artifact names.
    if shard_index is not None or shard_count is not None:
        binding["shard"] = {"index": _validate_shard_index(shard_index, shard_count),
                            "count": _validate_shard_count(shard_count)}
    record = {
        "schema": ENV_IDENTITY_SCHEMA,
        "env_key": env_key if env_key is not None else S.current_env_key(source),
        "binding": binding,
        "classes": {
            "binding": "asserted",
            "interpreter": "observed",
            "platform": "observed",
            "resolved_inventory": "observed",
        },
        "interpreter": interpreter if interpreter is not None else S.interpreter_identity(),
        "platform": _observed_platform(),
        "resolved_inventory": {
            "schema": INVENTORY_SCHEMA,
            "count": len(entries),
            "entries": entries,
            "identical_duplicates": identical,
            "conflicting_duplicates": conflicting,
            "completeness": _completeness(entries, conflicting),
            "sha256": inventory_digest(entries),
        },
        "limitations": list(RECORD_LIMITATIONS),
    }
    record["record_sha256"] = record_digest(record)
    return record


def _digest_scope(record) -> dict:
    return {k: v for k, v in record.items() if k != "record_sha256"}


def record_digest(record) -> str:
    """Digest of the complete execution-bound record (digest scope
    excludes the digest field itself — no self-reference)."""
    return S.sha256_bytes(S.canonical_json_bytes(_digest_scope(record)))


def record_bytes(record) -> bytes:
    return S.canonical_json_bytes(record) + b"\n"


def _entry_multiset(entries) -> dict:
    counts = {}
    for e in entries:
        key = (e["name"], e["version"])
        counts[key] = counts.get(key, 0) + 1
    return counts


def compare_inventories(base_entries, other_entries) -> dict:
    """Exact multiset comparison: added / removed / changed_version.
    No equivalence claim — only named differences."""
    a = _entry_multiset(base_entries)
    b = _entry_multiset(other_entries)
    added = [{"name": n, "version": v} for (n, v) in sorted(b.keys() - a.keys())]
    removed = [{"name": n, "version": v} for (n, v) in sorted(a.keys() - b.keys())]
    base_names = {n for (n, _) in a}
    other_names = {n for (n, _) in b}
    changed = []
    for name in sorted(base_names & other_names):
        bv = sorted(v for (n, v) in a if n == name)
        ov = sorted(v for (n, v) in b if n == name)
        if bv != ov:
            changed.append({"name": name, "base_versions": bv, "other_versions": ov})
    return {
        "added": added,
        "removed": removed,
        "changed_version": changed,
        "identical": not (added or removed or changed),
    }


def compare_records(base: dict, other: dict) -> dict:
    """Compare two env-identity records. Matching inventories never
    establish environment equivalence."""
    validate_record(base)
    validate_record(other)
    inv_cmp = compare_inventories(
        base["resolved_inventory"]["entries"],
        other["resolved_inventory"]["entries"],
    )
    same_version = base["interpreter"].get("version") == other["interpreter"].get("version")
    same_source = base["binding"].get("source") == other["binding"].get("source")
    return {
        "env_key_equal": base["env_key"] == other["env_key"],
        "interpreter_equal": base["interpreter"] == other["interpreter"],
        "platform_equal": base["platform"] == other["platform"],
        "inventory": inv_cmp,
        "documented_equivalence": {
            "basis": "A13: same interpreter version + same resolved dependency set + same source",
            "equal": bool(same_version and same_source and inv_cmp["identical"]),
            "claim": "documented equivalence class only - not byte-exact reproduction, package-file integrity or full machine identity",
        },
    }


MAX_SHARD_COUNT = 64


def _validate_shard_count(count) -> int:
    if isinstance(count, bool) or not isinstance(count, int):
        raise EnvironmentRecordError(f"shard count must be an integer, got {count!r}")
    if count < 1 or count > MAX_SHARD_COUNT:
        raise EnvironmentRecordError(f"shard count {count} outside [1, {MAX_SHARD_COUNT}]")
    return count


def _validate_shard_index(index, count) -> int:
    if isinstance(index, bool) or not isinstance(index, int):
        raise EnvironmentRecordError(f"shard index must be an integer, got {index!r}")
    c = int(count) if isinstance(count, int) and not isinstance(count, bool) else -1
    if index < 0 or index >= c:
        raise EnvironmentRecordError(f"shard index {index} outside [0, {count})")
    return index


def _bounded_str(v, lo=1, hi=MAX_BOUNDED_FIELD) -> bool:
    return isinstance(v, str) and lo <= len(v) <= hi


def _hex40_or_none(v) -> bool:
    return v is None or (isinstance(v, str) and bool(_HEX40.match(v)))


def _bounded_id(v) -> bool:
    return v is None or _bounded_str(v)


def _validate_entries(entries) -> None:
    if not isinstance(entries, list) or len(entries) > MAX_INVENTORY_ENTRIES:
        raise EnvironmentRecordError("invalid inventory entries")
    seen_sort = sorted(entries, key=lambda e: (e["name"], e["version"], e["name_reported"], e["status"]))
    if entries != seen_sort:
        raise EnvironmentRecordError("inventory entries not in canonical order")
    for e in entries:
        if not isinstance(e, dict) or sorted(e.keys()) != ["name", "name_reported", "status", "version"]:
            raise EnvironmentRecordError("malformed inventory entry")
        if not isinstance(e["name"], str) or len(e["name"]) > MAX_NAME_LEN:
            raise EnvironmentRecordError("invalid entry name")
        if not isinstance(e["version"], str) or len(e["version"]) > MAX_VERSION_LEN:
            raise EnvironmentRecordError("invalid entry version")
        if e["status"] not in ENTRY_STATUSES:
            raise EnvironmentRecordError("invalid entry status")
        if e["name"] and e["name"] != normalize_distribution_name(e["name_reported"]):
            raise EnvironmentRecordError("entry name does not match normalized reported name")


def validate_record(record) -> dict:
    """Strict env-identity:v1 validation. Raises EnvironmentRecordError on
    any malformed, ambiguous, contradictory or incomplete field."""
    if not isinstance(record, dict):
        raise EnvironmentRecordError("record is not an object")
    allowed = {
        "schema", "env_key", "binding", "classes", "interpreter",
        "platform", "resolved_inventory", "limitations", "record_sha256",
    }
    if set(record.keys()) != allowed:
        raise EnvironmentRecordError("record fields do not match schema allowlist")
    if record["schema"] != ENV_IDENTITY_SCHEMA:
        raise EnvironmentRecordError("unrecognized schema")
    if not isinstance(record["env_key"], str) or not _ENV_KEY.match(record["env_key"]):
        raise EnvironmentRecordError("invalid env_key")
    b = record["binding"]
    if not isinstance(b, dict) or set(b.keys()) - {"shard"} != {
        "source", "commit", "tree", "ci_run_id", "ci_attempt", "ci_job"
    }:
        raise EnvironmentRecordError("malformed binding")
    if "shard" in b:
        sh = b["shard"]
        if not isinstance(sh, dict) or set(sh.keys()) != {"index", "count"}:
            raise EnvironmentRecordError("malformed shard binding")
        _validate_shard_count(sh["count"])
        _validate_shard_index(sh["index"], sh["count"])
    if b["source"] not in ("ci", "local"):
        raise EnvironmentRecordError("invalid binding source")
    if not _hex40_or_none(b["commit"]) or not _hex40_or_none(b["tree"]):
        raise EnvironmentRecordError("invalid commit/tree binding")
    for k in ("ci_run_id", "ci_attempt", "ci_job"):
        if not _bounded_id(b[k]):
            raise EnvironmentRecordError(f"invalid binding field {k}")
    if b["source"] == "local" and any(
        b[k] is not None for k in ("ci_run_id", "ci_attempt", "ci_job")
    ):
        raise EnvironmentRecordError("local record must not fabricate CI bindings")
    if record["classes"] != {
        "binding": "asserted",
        "interpreter": "observed",
        "platform": "observed",
        "resolved_inventory": "observed",
    }:
        raise EnvironmentRecordError("invalid observation classes")
    interp = record["interpreter"]
    if not isinstance(interp, dict) or not all(
        _bounded_str(interp.get(k), 0, 200)
        for k in ("implementation", "version", "platform", "machine", "pytest")
    ):
        raise EnvironmentRecordError("malformed interpreter identity")
    plat = record["platform"]
    if not isinstance(plat, dict) or set(plat.keys()) != {"system", "release", "machine"}:
        raise EnvironmentRecordError("malformed platform identity")
    if not all(_bounded_str(v, 0, 200) for v in plat.values()):
        raise EnvironmentRecordError("invalid platform identity field")
    inv = record["resolved_inventory"]
    if not isinstance(inv, dict) or set(inv.keys()) != {
        "schema", "count", "entries", "identical_duplicates",
        "conflicting_duplicates", "completeness", "sha256",
    }:
        raise EnvironmentRecordError("malformed resolved inventory")
    if inv["schema"] != INVENTORY_SCHEMA:
        raise EnvironmentRecordError("unrecognized inventory schema")
    if inv["count"] != len(inv["entries"]):
        raise EnvironmentRecordError("inventory count mismatch")
    _validate_entries(inv["entries"])
    expected_completeness = _completeness(
        inv["entries"], inv["conflicting_duplicates"]
    )
    if inv["completeness"] != expected_completeness:
        raise EnvironmentRecordError("inventory completeness mismatch")
    if not isinstance(inv["sha256"], str) or not _HEX64.match(inv["sha256"]):
        raise EnvironmentRecordError("invalid inventory digest")
    if inv["sha256"] != inventory_digest(inv["entries"]):
        raise EnvironmentRecordError("inventory digest mismatch")
    for group in inv["identical_duplicates"]:
        if not _bounded_str(group, 0, MAX_NAME_LEN):
            raise EnvironmentRecordError("invalid identical-duplicate entry")
    for c in inv["conflicting_duplicates"]:
        if not isinstance(c, dict) or set(c.keys()) != {"name", "versions"}:
            raise EnvironmentRecordError("malformed conflicting-duplicate entry")
        if not _bounded_str(c["name"], 0, MAX_NAME_LEN) or not all(
            _bounded_str(v, 0, MAX_VERSION_LEN) for v in c["versions"]
        ):
            raise EnvironmentRecordError("invalid conflicting-duplicate entry")
    if not isinstance(record["limitations"], list) or not all(
        _bounded_str(x, 0, 512) for x in record["limitations"]
    ):
        raise EnvironmentRecordError("malformed limitations")
    if not isinstance(record["record_sha256"], str) or not _HEX64.match(
        record["record_sha256"]
    ):
        raise EnvironmentRecordError("invalid record digest")
    if record["record_sha256"] != record_digest(record):
        raise EnvironmentRecordError("record digest mismatch")
    return record


def retain_bytes(data: bytes, path: str) -> str:
    """Create-only collision-safe publication: writes to a process-owned
    sibling partial file, then hard-links to the final name (fails if it
    exists), then removes the partial. A partial artifact is never present
    at the final path, is never accepted as a complete record, and a
    leftover partial from an interrupted or foreign writer is identifiable
    rather than silently replaced."""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    partial = f"{path}.partial-{os.getpid()}"
    fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
    except BaseException:
        os.unlink(partial)
        raise
    try:
        os.link(partial, path)
    except BaseException:
        os.unlink(partial)
        raise
    os.unlink(partial)
    return path


def emit_record(path: str, *, commit=None, tree=None, ci_run_id=None,
                ci_attempt=None, ci_job=None, shard_index=None,
                shard_count=None, repo=None) -> dict:
    """Build an env-identity record and publish it create-only at path.
    Commit/tree are recovered from git when not supplied (asserted class
    preserved)."""
    if commit is None or tree is None:
        repo = repo or os.getcwd()
        if commit is None:
            commit = _git(repo, "rev-parse", "HEAD")
        if tree is None:
            tree = _git(repo, "rev-parse", "HEAD^{tree}")
    record = build_record(
        commit=commit, tree=tree, ci_run_id=ci_run_id,
        ci_attempt=ci_attempt, ci_job=ci_job,
        shard_index=shard_index, shard_count=shard_count,
    )
    retain_bytes(record_bytes(record), path)
    return record


def _git(repo, *args) -> str:
    out = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    )
    return out.stdout.strip()


def check_record(path: str, *, expect_commit=None, expect_tree=None,
                 expect_run=None, expect_attempt=None, expect_job=None,
                 expect_env_key=None, expect_shard_index=None,
                 expect_shard_count=None) -> dict:
    """Independent expected-binding validation: strict record validation
    plus equality against externally supplied expected identities."""
    with open(path, "r", encoding="utf-8") as fh:
        record = validate_record(S.strict_json_loads(fh.read()))
    b = record["binding"]
    checks = {
        "commit": (expect_commit, b["commit"]),
        "tree": (expect_tree, b["tree"]),
        "run": (expect_run, b["ci_run_id"]),
        "attempt": (expect_attempt, b["ci_attempt"]),
        "job": (expect_job, b["ci_job"]),
    }
    for name, (want, got) in checks.items():
        if want is not None and want != got:
            raise EnvironmentRecordError(
                f"binding mismatch {name}: expected {want!r} got {got!r}"
            )
    if expect_env_key is not None and expect_env_key != record["env_key"]:
        raise EnvironmentRecordError(
            f"binding mismatch env_key: expected {expect_env_key!r} got {record['env_key']!r}"
        )
    if expect_shard_index is not None or expect_shard_count is not None:
        sh = b.get("shard")
        if not isinstance(sh, dict):
            raise EnvironmentRecordError("shard binding absent in record")
        for name, want, got in (("index", expect_shard_index, sh.get("index")),
                                ("count", expect_shard_count, sh.get("count"))):
            if want is not None and want != got:
                raise EnvironmentRecordError(
                    f"binding mismatch shard.{name}: expected {want!r} got {got!r}"
                )
    return record


def main(argv=None) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="governance.environment")
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("emit")
    e.add_argument("--out", required=True)
    e.add_argument("--commit")
    e.add_argument("--tree")
    e.add_argument("--run", dest="ci_run_id")
    e.add_argument("--attempt", dest="ci_attempt")
    e.add_argument("--job", dest="ci_job")
    e.add_argument("--shard-index", type=int, default=None)
    e.add_argument("--shard-count", type=int, default=None)
    e.add_argument("--repo", default="..")
    c = sub.add_parser("check")
    c.add_argument("--record", required=True)
    c.add_argument("--expect-commit")
    c.add_argument("--expect-tree")
    c.add_argument("--expect-run")
    c.add_argument("--expect-attempt")
    c.add_argument("--expect-job")
    c.add_argument("--expect-env-key")
    c.add_argument("--expect-shard-index", type=int, default=None)
    c.add_argument("--expect-shard-count", type=int, default=None)
    v = sub.add_parser("compare")
    v.add_argument("base")
    v.add_argument("other")
    a = p.parse_args(argv)
    if a.cmd == "emit":
        rec = emit_record(
            a.out, commit=a.commit, tree=a.tree, ci_run_id=a.ci_run_id,
            ci_attempt=a.ci_attempt, ci_job=a.ci_job,
            shard_index=a.shard_index, shard_count=a.shard_count, repo=a.repo,
        )
        print(f"env-identity emitted: {a.out} inventory={rec['resolved_inventory']['sha256']}")
    elif a.cmd == "check":
        check_record(
            a.record, expect_commit=a.expect_commit, expect_tree=a.expect_tree,
            expect_run=a.expect_run, expect_attempt=a.expect_attempt,
            expect_job=a.expect_job, expect_env_key=a.expect_env_key,
            expect_shard_index=a.expect_shard_index,
            expect_shard_count=a.expect_shard_count,
        )
        print(f"env-identity check PASS: {a.record}")
    else:
        with open(a.base, encoding="utf-8") as f:
            base = S.strict_json_loads(f.read())
        with open(a.other, encoding="utf-8") as f:
            other = S.strict_json_loads(f.read())
        import json as _j

        print(_j.dumps(compare_records(base, other), indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
