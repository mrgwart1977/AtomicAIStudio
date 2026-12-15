"""CIPR fan-in partition evidence verification (REHP-3-A).

Fail-closed verification of the complete set of shard evidence files
emitted by one backend interpreter's fan-out execution. Each shard file is
first revalidated individually (identity, structure, phases, dispositions,
skip policy within its own scope); then the union is checked:

- exactly N distinct shard indices 0..N-1, one file each
- uniform run/attempt/commit/tree/env_key bindings across shards
- identical observed canonical collection (membership and emitted order)
  in every shard
- executed subsets pairwise disjoint, union == canonical collection
- each executed subset == independently recomputed deterministic
  assignment for that index
- deselected subset == canonical minus executed
- canonical set/order digests recompute exactly (ratified recipes)
- every protected manifest member is executed in exactly one shard and
  carries a passing or approved-skip disposition (enforced per shard)

A shard with missing evidence, zero executed identities, malformed or
conflicting records, or a non-successful result can never qualify. No
count-only acceptance; no stale, malformed, incomplete, conflicting or
mixed-occurrence evidence.
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import sys

from . import evidence_schema as S
from . import environment as E
from . import partition as P
from . import verify as V

_HEX64 = frozenset("0123456789abcdef")


def _hex64(value) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value) <= _HEX64


def _check_duration_fields(records, report, path):
    """Bounded telemetry validation: a present duration must be a finite,
    nonnegative number. Absence is always valid (never fabricated zero)."""
    for rec in records:
        if rec.get("type") != "case" or "duration_s" not in rec:
            continue
        d = rec["duration_s"]
        if (isinstance(d, bool) or not isinstance(d, (int, float))
                or not math.isfinite(d) or d < 0):
            V._fail_report(report, "MALFORMED_EVIDENCE",
                           f"{path}: invalid duration_s {d!r} on {rec.get('nodeid')!r}")


def _load_shard(path, report):
    records = V._load_evidence(path, report)
    if records is None:
        return None
    headers = [r for r in records if r["type"] == "header"]
    collections = [r for r in records if r["type"] == "collection"]
    if len(headers) != 1 or len(collections) != 1:
        V._fail_report(report, "MALFORMED_EVIDENCE", f"{path}: expected one header and one collection record")
        return None
    collection = collections[0]
    part = collection.get("partition")
    if not isinstance(part, dict):
        V._fail_report(report, "MISSING_PARTITION", f"{path}: collection record carries no partition block")
        return None
    problems = []
    if part.get("recipe") != P.RECIPE:
        problems.append(f"recipe {part.get('recipe')!r}")
    for k in ("shard_index", "shard_count"):
        if isinstance(part.get(k), bool) or not isinstance(part.get(k), int):
            problems.append(f"{k} {part.get(k)!r}")
    for k in ("canonical_set_sha256", "canonical_order_sha256",
              "assigned_set_sha256", "plan_sha256"):
        if not _hex64(part.get(k)):
            problems.append(f"{k} {part.get(k)!r}")
    if problems:
        V._fail_report(report, "MALFORMED_PARTITION", f"{path}: {problems}")
        return None
    canonical = collection.get("canonical_nodeids")
    if not isinstance(canonical, list) or not all(isinstance(n, str) for n in canonical):
        V._fail_report(report, "MISSING_PARTITION", f"{path}: no canonical_nodeids on collection record")
        return None
    return {
        "path": path, "records": records,
        "header": headers[0], "collection": collection, "partition": part,
        "asserted": headers[0].get("asserted", {}),
        "canonical": canonical,
        "executed": list(collection.get("nodeids") or []),
        "deselected": [n for r in records if r["type"] == "deselected" for n in (r.get("nodeids") or [])],
    }


def _load_env_records(env_dir, report):
    """Load env-identity records under env_dir (artifact-layout dirs).
    Only ``environment-identity-*/env-*.json`` paths are considered — sibling
    dep-enforcement artifacts sharing the download dir are never env records.
    Returns {path: record}; malformed entries report MALFORMED_EVIDENCE."""
    out = {}
    paths = sorted(
        p for p in glob.glob(os.path.join(env_dir, "**", "*.json"), recursive=True)
        if os.path.isfile(p)
        and os.path.basename(os.path.dirname(p)).startswith("environment-identity-")
        and os.path.basename(p).startswith("env-"))
    for path in paths:
        try:
            rec = E.validate_record(
                S.strict_json_loads(open(path, encoding="utf-8").read()))
        except (OSError, ValueError, E.EnvironmentRecordError) as exc:
            V._fail_report(report, "MALFORMED_EVIDENCE",
                           f"{path}: env record invalid: {exc}")
            continue
        out[path] = rec
    return out


def _verify_env_records(env_dir, n, expect, report):
    """REHP-3-A2 designated-producer validation: exactly one validated env
    record per shard index, bound to job/shard/commit/tree/run/attempt/env_key
    by record content (not artifact filenames). Returns {index: (path, rec)}."""
    recs = _load_env_records(env_dir, report)
    by_index = {}
    for path, rec in sorted(recs.items()):
        b = rec["binding"]
        sh = b.get("shard")
        if not isinstance(sh, dict):
            V._fail_report(report, "ENV_BINDING_MISMATCH",
                           f"{path}: no explicit shard binding in record")
            continue
        idx = sh["index"]
        if idx in by_index:
            V._fail_report(report, "DUPLICATE_ENV_RECORD",
                           f"shard {idx} env records: {by_index[idx][0]} and {path}")
            continue
        by_index[idx] = (path, rec)
        want = {"commit": expect.get("commit"), "tree": expect.get("tree"),
                "ci_run_id": expect.get("run"), "ci_attempt": expect.get("attempt")}
        for field, want_v in want.items():
            if want_v is not None and str(b.get(field)) != str(want_v):
                V._fail_report(report, "ENV_BINDING_MISMATCH",
                               f"{path}: {field} {b.get(field)!r} != expected {want_v!r}")
        if expect.get("env_key") is not None and rec["env_key"] != expect["env_key"]:
            V._fail_report(report, "ENV_BINDING_MISMATCH",
                           f"{path}: env_key {rec['env_key']!r} != expected {expect['env_key']!r}")
        if expect.get("producer_job") is not None and b.get("ci_job") != expect["producer_job"]:
            V._fail_report(report, "ENV_BINDING_MISMATCH",
                           f"{path}: ci_job {b.get('ci_job')!r} != producer job {expect['producer_job']!r}")
        if sh["count"] != n:
            V._fail_report(report, "ENV_BINDING_MISMATCH",
                           f"{path}: shard count {sh['count']} != evidence partition count {n}")
    for i in range(n):
        if i not in by_index:
            V._fail_report(report, "MISSING_ENV_RECORD", f"no env record for shard {i}")
    return by_index


def verify_partition(evidence_dir, manifest, policy, mode, expect, report,
                     env_dir=None, designated_shard=None):
    files = sorted(
        p for p in glob.glob(os.path.join(evidence_dir, "**", "*.jsonl"), recursive=True)
        if os.path.isfile(p))
    if not files:
        V._fail_report(report, "MISSING_EVIDENCE", f"no shard evidence under {evidence_dir}")
        return
    shards = {}
    for path in files:
        shard = _load_shard(path, report)
        if shard is None:
            continue
        idx = shard["partition"]["shard_index"]
        if idx in shards:
            V._fail_report(report, "DUPLICATE_SHARD", f"shard index {idx} in both {shards[idx]['path']} and {path}")
            continue
        shards[idx] = shard

    counts = {s["partition"]["shard_count"] for s in shards.values()}
    if len(counts) != 1:
        V._fail_report(report, "PARTITION_MISMATCH", f"inconsistent shard_count values: {sorted(counts)}")
        return
    n = counts.pop()
    want_n = expect.get("n")
    if want_n is not None and n != want_n:
        V._fail_report(report, "PARTITION_MISMATCH", f"shard_count {n} != expected {want_n}")
    missing = [i for i in range(n) if i not in shards]
    if missing:
        V._fail_report(report, "MISSING_PARTITION", f"missing shard evidence for indices {missing}")
    for i in sorted(shards):
        if not 0 <= i < n:
            V._fail_report(report, "PARTITION_MISMATCH", f"unexpected shard index {i} outside [0, {n})")
    if report["violations"]:
        return

    # Identity bindings: uniform across shards and equal to expectations.
    for field, key in (("commit", "commit"), ("tree", "tree"), ("ci_run_id", "run"),
                       ("ci_attempt", "attempt"), ("env_key", "env_key")):
        want = expect.get(key)
        observed = {s["asserted"].get(field) for s in shards.values()}
        if len(observed) != 1:
            V._fail_report(report, "MIXED_OCCURRENCE", f"{field} inconsistent across shards: {sorted(str(o) for o in observed)}")
            continue
        got = observed.pop()
        if want is not None and str(got) != str(want):
            V._fail_report(report, "IDENTITY_MISMATCH", f"{field}: {got!r} != expected {want!r}")
    prefix = expect.get("job_prefix")
    for i, shard in sorted(shards.items()):
        job = shard["asserted"].get("ci_job")
        if prefix is not None and job != f"{prefix}-{i}":
            V._fail_report(report, "IDENTITY_MISMATCH",
                           f"shard {i}: ci_job {job!r} != expected {prefix}-{i}")

    # Canonical collection must be identical (membership AND emitted order).
    canonical = None
    for i, shard in sorted(shards.items()):
        if canonical is None:
            canonical = shard["canonical"]
            continue
        if shard["canonical"] != canonical:
            V._fail_report(report, "CANONICAL_MISMATCH", f"shard {i} canonical collection differs")
    if canonical is None:
        return
    if len(canonical) != len(set(canonical)):
        V._fail_report(report, "DUPLICATE_COLLECTED_ID", "canonical collection has duplicates")
    for nid in canonical:
        if not S.valid_nodeid(nid):
            V._fail_report(report, "MALFORMED_EVIDENCE", f"canonical id malformed: {nid!r}")

    # Per-shard individual evidence verification (scoped manifest logic).
    for i, shard in sorted(shards.items()):
        sub_expect = {
            "commit": expect.get("commit"), "tree": expect.get("tree"),
            "run": expect.get("run"), "attempt": expect.get("attempt"),
            "job": shard["asserted"].get("ci_job"), "env_key": expect.get("env_key"),
        }
        V.verify_evidence(shard["path"], manifest, policy, mode, sub_expect, report, shard=True)
        _check_duration_fields(shard["records"], report, shard["path"])
        if not shard["executed"]:
            V._fail_report(report, "EMPTY_SHARD", f"shard {i} executed zero identities")

    # Union: disjoint executed subsets whose union is the canonical set.
    canon_set = set(canonical)
    union = []
    for i, shard in sorted(shards.items()):
        exe = shard["executed"]
        if len(exe) != len(set(exe)):
            V._fail_report(report, "DUPLICATE_COLLECTED_ID", f"shard {i} executed ids duplicated")
        for nid in exe:
            if nid not in canon_set:
                V._fail_report(report, "UNEXPECTED_IDENTITY", f"shard {i} executed {nid!r} outside canonical")
        union.extend(exe)
    if len(union) != len(set(union)):
        seen = set()
        for nid in union:
            if nid in seen:
                V._fail_report(report, "DUPLICATE_PARTITION_MEMBER", nid)
            seen.add(nid)
    for nid in sorted(canon_set - set(union)):
        V._fail_report(report, "MISSING_PARTITION_MEMBER", nid)

    # Exact recomputed assignment and deselected complement per shard.
    try:
        expected_shards = P.assign(canonical, n)
    except ValueError as exc:
        V._fail_report(report, "MALFORMED_EVIDENCE", f"assignment failed: {exc}")
        return
    for i, shard in sorted(shards.items()):
        if set(shard["executed"]) != set(expected_shards[i]):
            V._fail_report(report, "ASSIGNMENT_MISMATCH", f"shard {i} executed set != deterministic assignment")
        if list(shard["executed"]) != expected_shards[i]:
            V._fail_report(report, "ORDER_MISMATCH", f"shard {i} executed order != canonical subsequence")
        if sorted(shard["deselected"]) != sorted(set(canon_set) - set(shard["executed"])):
            V._fail_report(report, "PARTITION_MISMATCH", f"shard {i} deselected != canonical minus executed")
        part = shard["partition"]
        canon_set_sha = P.canonical_set_sha256(canonical)
        canon_order_sha = P.canonical_order_sha256(canonical)
        want_part = {
            "canonical_set_sha256": canon_set_sha,
            "canonical_order_sha256": canon_order_sha,
            "assigned_set_sha256": P.canonical_set_sha256(expected_shards[i]),
            "plan_sha256": P.plan_sha256(canon_set_sha, n),
        }
        for k, want in want_part.items():
            if part.get(k) != want:
                V._fail_report(report, "PARTITION_MISMATCH", f"shard {i} {k} != recomputed {want}")

    # Union-level protected coverage: every manifest member executed.
    union_set = set(union)
    for nid in manifest["membership"]:
        if nid not in union_set:
            V._fail_report(report, "MISSING_PROTECTED", nid)

    # REHP-3-A2: explicit shard-identity env records + deterministic
    # designated-producer validation (F-2-591/628 correction).
    if env_dir is not None or designated_shard is not None:
        if env_dir is None:
            V._fail_report(report, "MISSING_EXPECTATION",
                           "designated shard given without --env-dir")
        else:
            by_index = _verify_env_records(env_dir, n, expect, report)
            if designated_shard is not None:
                if designated_shard not in by_index:
                    V._fail_report(report, "MISSING_DESIGNATED_REFERENCE",
                                   f"no validated env record for designated shard {designated_shard}")
                elif report["violations"]:
                    pass  # no reference publication after rejection
                else:
                    path, rec = by_index[designated_shard]
                    report["designated_reference"] = {
                        "path": path, "shard_index": designated_shard,
                        "ci_job": rec["binding"]["ci_job"],
                        "env_key": rec["env_key"],
                        "record_sha256": rec["record_sha256"],
                        "inventory_sha256": rec["resolved_inventory"]["sha256"],
                        "transfer": "union-published job output (non-matrix authority)"}

    report["partition"] = {
        "recipe": P.RECIPE,
        "n": n,
        "shards": {str(i): {"path": shards[i]["path"], "executed": len(shards[i]["executed"]),
                            "plan_sha256": shards[i]["partition"]["plan_sha256"]}
                   for i in sorted(shards)},
        "canonical_count": len(canonical),
        "canonical_set_sha256": P.canonical_set_sha256(canonical),
        "canonical_order_sha256": P.canonical_order_sha256(canonical),
    }
    want_set = expect.get("set_digest")
    if want_set and report["partition"]["canonical_set_sha256"] != want_set:
        V._fail_report(report, "DIGEST_MISMATCH", f"canonical set digest != expected {want_set}")
    want_order = expect.get("order_digest")
    if want_order and report["partition"]["canonical_order_sha256"] != want_order:
        V._fail_report(report, "DIGEST_MISMATCH", f"canonical order digest != expected {want_order}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="governance.partition_verify")
    ap.add_argument("--evidence-dir", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--policy", required=True)
    ap.add_argument("--mode", choices=["discovery", "enforce"], default="discovery")
    ap.add_argument("--expect-commit")
    ap.add_argument("--expect-tree")
    ap.add_argument("--expect-run")
    ap.add_argument("--expect-attempt")
    ap.add_argument("--expect-job-prefix")
    ap.add_argument("--expect-env-key")
    ap.add_argument("--expect-n", type=int)
    ap.add_argument("--expect-set")
    ap.add_argument("--expect-order")
    ap.add_argument("--env-dir")
    ap.add_argument("--designated-shard", type=int)
    ap.add_argument("--expect-producer-job")
    args = ap.parse_args(argv)

    report = {"violations": [], "observations": []}
    mobj = V._load_json_file(args.manifest, report, "manifest")
    pobj = V._load_json_file(args.policy, report, "policy")
    enforce = args.mode == "enforce"
    manifest = (V.validate_manifest(mobj, report, require_ratified=enforce,
                                    expected_digest=S.RATIFIED_MEMBERSHIP_DIGEST if enforce else None)
                if mobj is not None else None)
    scope = (lambda n: V.in_manifest_scope(manifest, n)) if manifest is not None else None
    policy = V.validate_policy(pobj, report, in_scope=scope, require_ratified=enforce,
                               expected_digest=S.RATIFIED_POLICY_DIGEST if enforce else None) if pobj is not None else None
    expect = {"commit": args.expect_commit, "tree": args.expect_tree,
              "run": args.expect_run, "attempt": args.expect_attempt,
              "job_prefix": args.expect_job_prefix, "env_key": args.expect_env_key,
              "n": args.expect_n, "set_digest": args.expect_set, "order_digest": args.expect_order,
              "producer_job": args.expect_producer_job}
    if manifest is not None and policy is not None:
        verify_partition(args.evidence_dir, manifest, policy, args.mode, expect, report,
                         env_dir=args.env_dir, designated_shard=args.designated_shard)
    report["mode"] = args.mode
    report["result"] = "violations" if report["violations"] else "no-structural-failures"
    print(json.dumps(report, indent=2, sort_keys=True))
    return 1 if report["violations"] else 0


if __name__ == "__main__":
    sys.exit(main())
