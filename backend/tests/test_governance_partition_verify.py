"""CIPR fan-in partition verification tests (REHP-3-A).

Synthetic shard-evidence fixtures exercised through
``governance.partition_verify.verify_partition`` (and the ``--shard`` mode of
``governance.verify``) — positive union verification plus negative controls.
Development-only governance tests — NOT protected regression cases.
"""

from __future__ import annotations

import json
import pathlib

import pytest

from governance import evidence_schema as S
from governance import partition as P
from governance import partition_verify as PV
from governance import verify as V

CANONICAL = [
    "tests/test_fx_a.py::test_one",
    "tests/test_fx_a.py::test_two[p]",
    "tests/test_fx_a.py::TestC::test_m",
    "tests/test_fx_b.py::test_three",
    "tests/test_fx_b.py::test_four",
    "tests/test_fx_c.py::test_five",
    "tests/test_fx_c.py::test_six",
    "tests/test_fx_d.py::test_seven",
]
FILES = ["backend/tests/test_fx_a.py", "backend/tests/test_fx_b.py",
         "backend/tests/test_fx_c.py", "backend/tests/test_fx_d.py"]
COMMIT = "a" * 40
TREE = "b" * 40
ENV = "ci-windows-py3.12"
N = 2


def _manifest():
    fc = {}
    for n in CANONICAL:
        fc[S.repo_path_from_nodeid(n)] = fc.get(S.repo_path_from_nodeid(n), 0) + 1
    return {
        "schema": S.MANIFEST_SCHEMA,
        "status": "candidate",
        "ratified": False,
        "source": {"commit": COMMIT, "tree": TREE},
        "baseline": {"total": len(CANONICAL)},
        "pytest": {"rootdir": "backend", "nodeid_prefix": "tests"},
        "protected_files": sorted(FILES),
        "file_counts": fc,
        "membership": sorted(CANONICAL),
        "membership_sha256": S.membership_digest(CANONICAL),
        "authorized_renames": [],
        "provenance": {},
        "qualifications": [],
        "ratification": None,
    }


def _policy():
    return {"schema": S.POLICY_SCHEMA, "status": "candidate", "ratified": False,
            "default_disposition": "pass", "approved_exceptions": [],
            "discovery_proposals": []}


def rep():
    return {"violations": [], "observations": []}


def codes(report):
    return [v["code"] for v in report["violations"]]


def _case(nid, when, outcome, **extra):
    r = {"schema": S.EVIDENCE_SCHEMA, "type": "case", "nodeid": nid,
         "when": when, "outcome": outcome}
    r.update({k: v for k, v in extra.items() if v is not None})
    return r


def _phases(nid, disp="passed", duration=0.05, reason=None):
    if disp == "skipped":
        return [_case(nid, "setup", "passed", duration_s=duration),
                _case(nid, "call", "skipped", reason=reason or "unclassified"),
                _case(nid, "teardown", "passed", duration_s=duration)]
    return [_case(nid, "setup", "passed", duration_s=duration),
            _case(nid, "call", disp, duration_s=duration),
            _case(nid, "teardown", "passed", duration_s=duration)]


def write_shard(d, index, canonical=None, executed=None, n=N, name=None,
                asserted=None, cases=None, partition=None, session=True,
                exitstatus=0, deselected=None, status="complete"):
    canonical = list(canonical if canonical is not None else CANONICAL)
    canon_set = P.canonical_set_sha256(canonical)
    executed = list(executed if executed is not None else P.assign(canonical, n)[index])
    part = {"recipe": P.RECIPE, "shard_index": index, "shard_count": n,
            "canonical_set_sha256": canon_set,
            "canonical_order_sha256": P.canonical_order_sha256(canonical),
            "assigned_set_sha256": P.canonical_set_sha256(executed),
            "plan_sha256": P.plan_sha256(canon_set, n)}
    if partition:
        part.update(partition)
    base = {"commit": COMMIT, "tree": TREE, "env_key": ENV, "source": "ci",
            "ci_run_id": "111", "ci_attempt": "1",
            "ci_job": f"backend-312-shard-{index}", "ci_sha": COMMIT}
    if asserted:
        base.update(asserted)
    recs = [
        {"schema": S.EVIDENCE_SCHEMA, "type": "header", "asserted": base,
         "interpreter": {}, "rootdir": "backend", "nodeid_prefix": "tests"},
        {"schema": S.EVIDENCE_SCHEMA, "type": "collection", "status": status,
         "count": len(executed), "nodeids": executed,
         "canonical_count": len(canonical), "canonical_nodeids": canonical,
         "partition": part},
    ]
    for nid in executed:
        recs.extend(cases[nid] if cases and nid in cases else _phases(nid))
    drop = deselected if deselected is not None else [x for x in canonical if x not in set(executed)]
    if drop:
        recs.append({"schema": S.EVIDENCE_SCHEMA, "type": "deselected",
                     "count": len(drop), "nodeids": drop})
    if session:
        recs.append({"schema": S.EVIDENCE_SCHEMA, "type": "session",
                     "status": "complete", "exitstatus": exitstatus})
    p = d / (name or f"evidence-backend-312-shard-{index}.jsonl")
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs),
                 encoding="utf-8")
    return p


def run_union(tmp_path, expect=None, mode="enforce", manifest=None, policy=None):
    report = rep()
    merged = {"env_key": ENV}
    merged.update(expect or {})
    PV.verify_partition(str(tmp_path), manifest or _manifest(), policy or _policy(),
                        mode, merged, report)
    return report


def _full(tmp_path, **kw):
    for i in range(N):
        write_shard(tmp_path, i, **kw)


# ------------------------------------------------------------------ positive
def test_union_verification_passes(tmp_path):
    _full(tmp_path)
    report = run_union(tmp_path, expect={"commit": COMMIT, "tree": TREE, "run": "111",
                                         "attempt": "1", "env_key": ENV,
                                         "job_prefix": "backend-312-shard", "n": N})
    assert report["violations"] == []
    assert report["partition"]["canonical_count"] == len(CANONICAL)
    assert report["partition"]["canonical_set_sha256"] == P.canonical_set_sha256(CANONICAL)


def test_unsharded_evidence_still_verifies(tmp_path):
    # Backward compatibility: complete unsharded evidence verifies unchanged.
    recs = [{"schema": S.EVIDENCE_SCHEMA, "type": "header",
             "asserted": {"commit": COMMIT, "tree": TREE, "env_key": ENV,
                          "source": "ci", "ci_run_id": "111", "ci_attempt": "1",
                          "ci_job": "backend-312", "ci_sha": COMMIT},
             "interpreter": {}, "rootdir": "backend", "nodeid_prefix": "tests"},
            {"schema": S.EVIDENCE_SCHEMA, "type": "collection", "status": "complete",
             "count": len(CANONICAL), "nodeids": list(CANONICAL)}]
    for nid in CANONICAL:
        recs.extend(_phases(nid))
    recs.append({"schema": S.EVIDENCE_SCHEMA, "type": "session",
                 "status": "complete", "exitstatus": 0})
    p = tmp_path / "ev.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")
    report = rep()
    V.verify_evidence(str(p), _manifest(), _policy(), "enforce",
                      {"commit": COMMIT, "tree": TREE, "run": "111", "attempt": "1",
                       "job": "backend-312", "env_key": ENV}, report)
    assert report["violations"] == []


def test_shard_mode_requires_partition_block(tmp_path):
    p = write_shard(tmp_path, 0, partition=None)
    data = json.loads(p.read_text(encoding="utf-8").splitlines()[1])
    del data["partition"], data["canonical_nodeids"], data["canonical_count"]
    lines = p.read_text(encoding="utf-8").splitlines()
    lines[1] = json.dumps(data)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    report = rep()
    V.verify_evidence(str(p), _manifest(), _policy(), "enforce", {}, report, shard=True)
    assert "MISSING_PARTITION" in codes(report)


def test_shard_mode_defers_manifest_coverage(tmp_path):
    # A single shard's partial collection is legitimate in shard mode.
    p = write_shard(tmp_path, 0)
    report = rep()
    V.verify_evidence(str(p), _manifest(), _policy(), "enforce",
                      {"commit": COMMIT, "env_key": ENV}, report, shard=True)
    assert report["violations"] == []


def test_durations_are_validated_when_present(tmp_path):
    cases = {P.assign(CANONICAL, N)[0][0]: _phases(P.assign(CANONICAL, N)[0][0], duration=-1.0)}
    _full(tmp_path, cases=cases)
    report = run_union(tmp_path)
    assert "MALFORMED_EVIDENCE" in codes(report)


def test_absent_duration_is_valid(tmp_path):
    _full(tmp_path, cases={CANONICAL[0]: [_case(CANONICAL[0], "setup", "passed"),
                                          _case(CANONICAL[0], "call", "passed"),
                                          _case(CANONICAL[0], "teardown", "passed")]})
    report = run_union(tmp_path)
    assert report["violations"] == []


# ------------------------------------------------------------------ negative
def test_missing_shard_fails(tmp_path):
    write_shard(tmp_path, 0)
    report = run_union(tmp_path)
    assert "MISSING_PARTITION" in codes(report)


def test_duplicate_shard_artifact_fails(tmp_path):
    _full(tmp_path)
    write_shard(tmp_path, 0, name="dup.jsonl")
    report = run_union(tmp_path)
    assert "DUPLICATE_SHARD" in codes(report)


def test_wrong_shard_assignment_fails(tmp_path):
    # Both shards execute shard-0's subset: union incomplete + assignment wrong.
    write_shard(tmp_path, 0)
    write_shard(tmp_path, 1, executed=P.assign(CANONICAL, N)[0])
    report = run_union(tmp_path)
    assert "DUPLICATE_PARTITION_MEMBER" in codes(report) or "ASSIGNMENT_MISMATCH" in codes(report)


def test_missing_identity_fails(tmp_path):
    assigned0 = P.assign(CANONICAL, N)[0]
    write_shard(tmp_path, 0, executed=assigned0[1:],
                deselected=[x for x in CANONICAL if x not in set(assigned0[1:])])
    write_shard(tmp_path, 1)
    report = run_union(tmp_path)
    assert "MISSING_PARTITION_MEMBER" in codes(report)


def test_unexpected_identity_fails(tmp_path):
    extra = P.assign(CANONICAL, N)[0] + ["tests/test_fx_a.py::test_rogue"]
    write_shard(tmp_path, 0, executed=extra)
    write_shard(tmp_path, 1)
    report = run_union(tmp_path)
    assert "UNEXPECTED_IDENTITY" in codes(report) or "MISSING_PARTITION_MEMBER" in codes(report)


def test_stale_commit_fails(tmp_path):
    _full(tmp_path)
    report = run_union(tmp_path, expect={"commit": "f" * 40})
    assert "IDENTITY_MISMATCH" in codes(report)


def test_mixed_occurrence_fails(tmp_path):
    write_shard(tmp_path, 0, asserted={"ci_run_id": "111"})
    write_shard(tmp_path, 1, asserted={"ci_run_id": "222"})
    report = run_union(tmp_path)
    assert "MIXED_OCCURRENCE" in codes(report)


def test_wrong_interpreter_env_fails(tmp_path):
    _full(tmp_path)
    report = run_union(tmp_path, expect={"env_key": "ci-windows-py3.14"})
    assert "IDENTITY_MISMATCH" in codes(report)


def test_inconsistent_canonical_across_shards_fails(tmp_path):
    write_shard(tmp_path, 0)
    write_shard(tmp_path, 1, canonical=list(reversed(CANONICAL)))
    report = run_union(tmp_path)
    assert "CANONICAL_MISMATCH" in codes(report)


def test_missing_execution_records_fail(tmp_path):
    assigned0 = P.assign(CANONICAL, N)[0]
    write_shard(tmp_path, 0, cases={assigned0[0]: []})
    write_shard(tmp_path, 1)
    report = run_union(tmp_path)
    assert "MISSING_EXECUTION" in codes(report)


def test_failed_case_fails_enforce(tmp_path):
    write_shard(tmp_path, 0, cases={P.assign(CANONICAL, N)[0][0]:
                                    _phases(P.assign(CANONICAL, N)[0][0], disp="failed",
                                            reason="assert")})
    write_shard(tmp_path, 1)
    report = run_union(tmp_path, mode="enforce")
    assert codes(report)  # failed protected disposition cannot qualify


def test_unapproved_skip_fails_enforce(tmp_path):
    nid = P.assign(CANONICAL, N)[1][0]
    write_shard(tmp_path, 0)
    write_shard(tmp_path, 1, cases={nid: _phases(nid, disp="skipped")})
    report = run_union(tmp_path, mode="enforce")
    assert "UNAPPROVED_DISPOSITION" in codes(report)


def test_nonzero_session_exit_fails(tmp_path):
    write_shard(tmp_path, 0)
    write_shard(tmp_path, 1, exitstatus=1)
    report = run_union(tmp_path)
    assert "NONZERO_EXIT" in codes(report)


def test_empty_shard_fails(tmp_path):
    write_shard(tmp_path, 0, executed=[], deselected=[])
    write_shard(tmp_path, 1)
    report = run_union(tmp_path)
    assert "EMPTY_SHARD" in codes(report)


def test_mandatory_identity_absent_fails(tmp_path):
    # A protected member that is nowhere in the canonical union.
    write_shard(tmp_path, 0, canonical=CANONICAL[:-1])
    write_shard(tmp_path, 1, canonical=CANONICAL[:-1])
    report = run_union(tmp_path)
    assert "MISSING_PROTECTED" in codes(report)


def test_wrong_n_expectation_fails(tmp_path):
    _full(tmp_path)
    report = run_union(tmp_path, expect={"n": 3})
    assert "PARTITION_MISMATCH" in codes(report)


def test_set_digest_expectation_enforced(tmp_path):
    _full(tmp_path)
    good = run_union(tmp_path, expect={"set_digest": P.canonical_set_sha256(CANONICAL),
                                       "order_digest": P.canonical_order_sha256(CANONICAL)})
    assert good["violations"] == []
    bad = run_union(tmp_path, expect={"set_digest": "0" * 64})
    assert "DIGEST_MISMATCH" in codes(bad)


def test_no_evidence_dir_fails(tmp_path):
    empty = tmp_path / "none"
    empty.mkdir()
    report = rep()
    PV.verify_partition(str(empty), _manifest(), _policy(), "enforce", {}, report)
    assert "MISSING_EVIDENCE" in codes(report)


def test_workflow_context_names_preserved():
    wf = pathlib.Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"
    text = wf.read_text(encoding="utf-8")
    # Required contexts are emitted by the literal fan-in jobs.
    for required in ('name: "backend (3.12)"', 'name: "backend (3.14)"'):
        assert required in text, required
    for key in ("backend-312:", "backend-314:", "backend-312-union:",
                "backend-314-union:", "governance-accept:"):
        assert f"  {key}" in text, key
    # N=2 shard matrix per interpreter.
    assert text.count("shard: [0, 1]") == 2
    assert text.count('GOVERNANCE_SHARD_COUNT: "2"') == 2
    assert "continue-on-error:" not in text
    # The union fan-ins verify the shard artifacts of their interpreter.
    for key in ("backend-312", "backend-314"):
        assert f'--expect-job-prefix "{key}-shard"' in text
