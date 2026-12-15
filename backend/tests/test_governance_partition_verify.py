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
    # N=3 shard matrix per interpreter.
    assert text.count("shard: [0, 1, 2]") == 2
    assert text.count('GOVERNANCE_SHARD_COUNT: "3"') == 2
    assert "continue-on-error:" not in text
    # The union fan-ins verify the shard artifacts of their interpreter.
    for key in ("backend-312", "backend-314"):
        assert f'--expect-job-prefix "{key}-shard"' in text


# ----------------- REHP-3-A2: explicit shard-identity env records + designated
# producer (F-2-591/628 correction). Env records carry their shard binding in
# the RECORD CONTENT; the verifier maps them by binding.shard.index, never by
# artifact name or enumeration order.

def _env_rec(index, count=N, job="backend-312", env_key=ENV, commit=COMMIT,
             tree=TREE, run="111", attempt="1", shard=True):
    from governance import environment as E
    entries = [{"name": "pip", "name_reported": "pip", "status": "ok",
                "version": "26.3"}]
    binding = {"source": "ci", "commit": commit, "tree": tree,
               "ci_run_id": run, "ci_attempt": attempt, "ci_job": job}
    if shard:
        binding["shard"] = {"index": index, "count": count}
    rec = {"schema": E.ENV_IDENTITY_SCHEMA, "env_key": env_key,
           "binding": binding,
           "classes": {"binding": "asserted", "interpreter": "observed",
                       "platform": "observed",
                       "resolved_inventory": "observed"},
           "interpreter": {"implementation": "synthetic", "version": "3.12.0",
                           "platform": "win", "machine": "x",
                           "pytest": "9.0.3"},
           "platform": {"system": "Windows", "release": "synthetic",
                        "machine": "x"},
           "resolved_inventory": {
               "schema": E.INVENTORY_SCHEMA, "count": len(entries),
               "entries": entries, "identical_duplicates": [],
               "conflicting_duplicates": [], "completeness": "complete",
               "sha256": E.inventory_digest(entries)},
           "limitations": []}
    rec["record_sha256"] = E.record_digest(rec)
    return rec


def _env_artifact(d, index, rec=None, name=None, run="111", attempt="1",
                  job="backend-312"):
    sub = d / (name or f"environment-identity-{job}-shard-{index}-{run}-{attempt}")
    sub.mkdir(parents=True, exist_ok=True)
    p = sub / f"env-{job}-{run}-{attempt}.json"
    p.write_text(json.dumps(rec if rec is not None else _env_rec(index)) + "\n",
                 encoding="utf-8")
    return p


def _env_dir(tmp_path, indices=(0, 1), **kw):
    d = tmp_path / "env"
    for i in indices:
        _env_artifact(d, i, **kw)
    return str(d)


_UNION_EXPECT = {"commit": COMMIT, "tree": TREE, "run": "111", "attempt": "1",
                 "env_key": ENV, "job_prefix": "backend-312-shard", "n": N,
                 "producer_job": "backend-312"}


def _run_env(tmp_path, env_dir=None, designated=None, expect=None):
    _full(tmp_path)
    report = rep()
    merged = dict(_UNION_EXPECT)
    merged.update(expect or {})
    PV.verify_partition(str(tmp_path), _manifest(), _policy(), "enforce",
                        merged, report, env_dir=env_dir,
                        designated_shard=designated)
    return report


def test_env_records_and_designated_reference_pass(tmp_path):
    env_dir = _env_dir(tmp_path)
    report = _run_env(tmp_path, env_dir=env_dir, designated=0)
    assert report["violations"] == []
    ref = report["designated_reference"]
    assert ref["shard_index"] == 0 and ref["ci_job"] == "backend-312"
    assert ref["transfer"] == "union-published job output (non-matrix authority)"
    assert len(ref["record_sha256"]) == 64


def test_env_records_validated_without_designated(tmp_path):
    env_dir = _env_dir(tmp_path)
    report = _run_env(tmp_path, env_dir=env_dir)
    assert report["violations"] == []
    assert "designated_reference" not in report


def test_missing_designated_env_record_fails(tmp_path):
    env_dir = _env_dir(tmp_path, indices=(1,))
    report = _run_env(tmp_path, env_dir=env_dir, designated=0)
    c = codes(report)
    assert "MISSING_ENV_RECORD" in c
    assert "MISSING_DESIGNATED_REFERENCE" in c


def test_duplicate_env_record_fails(tmp_path):
    env_dir = _env_dir(tmp_path)
    _env_artifact(pathlib.Path(env_dir), 0,
                  name="environment-identity-backend-312-zz-dup-111-1")
    report = _run_env(tmp_path, env_dir=env_dir, designated=0)
    assert "DUPLICATE_ENV_RECORD" in codes(report)


def test_wrong_shard_env_record_fails(tmp_path):
    # The shard-0 artifact carries a record self-identifying as shard 1:
    # provenance is validated by record content, never by filename.
    d = tmp_path / "env"
    _env_artifact(d, 0, rec=_env_rec(1))
    _env_artifact(d, 1)
    report = _run_env(tmp_path, env_dir=str(d), designated=0)
    c = codes(report)
    assert "DUPLICATE_ENV_RECORD" in c or "MISSING_ENV_RECORD" in c
    assert "MISSING_DESIGNATED_REFERENCE" in c


def test_env_record_wrong_shard_count_fails(tmp_path):
    d = tmp_path / "env"
    _env_artifact(d, 0, rec=_env_rec(0, count=3))
    _env_artifact(d, 1, rec=_env_rec(1, count=3))
    report = _run_env(tmp_path, env_dir=str(d), designated=0)
    assert "ENV_BINDING_MISMATCH" in codes(report)


def test_env_record_wrong_producer_job_fails(tmp_path):
    env_dir = _env_dir(tmp_path)
    report = _run_env(tmp_path, env_dir=env_dir, designated=0,
                      expect={"producer_job": "backend-314"})
    assert "ENV_BINDING_MISMATCH" in codes(report)


def test_env_record_wrong_commit_fails(tmp_path):
    d = tmp_path / "env"
    _env_artifact(d, 0)
    _env_artifact(d, 1, rec=_env_rec(1, commit="f" * 40))
    report = _run_env(tmp_path, env_dir=str(d), designated=0)
    assert "ENV_BINDING_MISMATCH" in codes(report)


def test_env_record_wrong_interpreter_env_fails(tmp_path):
    d = tmp_path / "env"
    _env_artifact(d, 0)
    _env_artifact(d, 1, rec=_env_rec(1, env_key="ci-windows-py3.14"))
    report = _run_env(tmp_path, env_dir=str(d), designated=0)
    assert "ENV_BINDING_MISMATCH" in codes(report)


def test_env_record_without_shard_binding_fails(tmp_path):
    # A historical unsharded record cannot satisfy explicit shard identity.
    d = tmp_path / "env"
    _env_artifact(d, 0, rec=_env_rec(0, shard=False))
    _env_artifact(d, 1)
    report = _run_env(tmp_path, env_dir=str(d), designated=0)
    assert "ENV_BINDING_MISMATCH" in codes(report)


def test_malformed_env_record_fails(tmp_path):
    d = tmp_path / "env"
    _env_artifact(d, 0, rec=_env_rec(0))
    sub = d / "environment-identity-backend-312-shard-1-111-1"
    sub.mkdir(parents=True)
    (sub / "env-backend-312-111-1.json").write_text("{not json",
                                                  encoding="utf-8")
    report = _run_env(tmp_path, env_dir=str(d), designated=0)
    assert "MALFORMED_EVIDENCE" in codes(report)


def test_empty_env_dir_fails(tmp_path):
    (tmp_path / "env").mkdir()
    report = _run_env(tmp_path, env_dir=str(tmp_path / "env"), designated=0)
    c = codes(report)
    assert "MISSING_ENV_RECORD" in c
    assert "MISSING_DESIGNATED_REFERENCE" in c


def test_designated_without_env_dir_fails(tmp_path):
    report = _run_env(tmp_path, designated=0)
    assert "MISSING_EXPECTATION" in codes(report)


def test_designated_out_of_range_fails(tmp_path):
    env_dir = _env_dir(tmp_path)
    report = _run_env(tmp_path, env_dir=env_dir, designated=2)
    assert "MISSING_DESIGNATED_REFERENCE" in codes(report)


def test_dep_enforcement_siblings_ignored(tmp_path):
    # The workflow downloads dep-enforcement artifacts into the SAME shard-env
    # dir — only environment-identity-*/env-*.json paths are env records.
    d = tmp_path / "env"
    _env_artifact(d, 0)
    _env_artifact(d, 1)
    dep = d / "dep-enforcement-backend-312-shard-0-111-1"
    dep.mkdir(parents=True)
    (dep / "drift-backend-312.json").write_text('{"not": "an env record"}',
                                              encoding="utf-8")
    stray = d / "env-stray.json"  # outside an environment-identity-* dir
    stray.write_text(json.dumps(_env_rec(0)), encoding="utf-8")
    report = _run_env(tmp_path, env_dir=str(d), designated=0)
    assert report["violations"] == []
    assert report["designated_reference"]["shard_index"] == 0


def test_reversed_artifact_order_still_designates(tmp_path):
    # Completion/arrival order is irrelevant: record-content identity alone
    # determines the designated observation (directory names sorted so the
    # shard-1 artifact is encountered first).
    d = tmp_path / "env"
    _env_artifact(d, 1, name="environment-identity-aaa-shard-1-111-1")
    _env_artifact(d, 0, name="environment-identity-zzz-shard-0-111-1")
    report = _run_env(tmp_path, env_dir=str(d), designated=0)
    assert report["violations"] == []
    assert report["designated_reference"]["shard_index"] == 0
    assert "zzz" in report["designated_reference"]["path"]

# ----------------- REHP-3-B-R4/R1: N=3 cardinality + bounded index validation
# (OD129 expanded authority). The N=2 suite above is retained verbatim; this
# section exercises the operational N=3 union and the out-of-range /
# malformed shard-index rejection paths (T31-T40).

N3 = 3


def _full3(tmp_path, **kw):
    for i in range(N3):
        write_shard(tmp_path, i, n=N3, **kw)


def _env_dir3(tmp_path, indices=(0, 1, 2), count=N3):
    d = tmp_path / "env"
    for i in indices:
        _env_artifact(d, i, rec=_env_rec(i, count=count))
    return str(d)


def _run3(tmp_path, env_dir=None, designated=None, expect=None):
    _full3(tmp_path)
    report = rep()
    merged = dict(_UNION_EXPECT, n=N3)
    merged.update(expect or {})
    PV.verify_partition(str(tmp_path), _manifest(), _policy(), "enforce",
                        merged, report, env_dir=env_dir,
                        designated_shard=designated)
    return report


def _mutate_partition(p, mutate):
    lines = p.read_text(encoding="utf-8").splitlines()
    data = json.loads(lines[1])
    mutate(data["partition"])
    lines[1] = json.dumps(data)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---- N=3 union positives and negatives ------------------------------------
def test_n3_union_verification_passes(tmp_path):
    _full3(tmp_path)
    report = run_union(tmp_path, expect={"n": N3})
    assert report["violations"] == []
    assert report["partition"]["canonical_count"] == len(CANONICAL)
    assert report["partition"]["canonical_set_sha256"] == P.canonical_set_sha256(CANONICAL)


def test_n3_missing_shard_fails(tmp_path):
    write_shard(tmp_path, 0, n=N3)
    write_shard(tmp_path, 1, n=N3)
    report = run_union(tmp_path, expect={"n": N3})
    assert "MISSING_PARTITION" in codes(report)


def test_n3_duplicate_shard_fails(tmp_path):
    _full3(tmp_path)
    write_shard(tmp_path, 2, n=N3, name="dup3.jsonl")
    report = run_union(tmp_path, expect={"n": N3})
    assert "DUPLICATE_SHARD" in codes(report)


def test_n3_wrong_shard_assignment_fails(tmp_path):
    write_shard(tmp_path, 0, n=N3)
    write_shard(tmp_path, 1, n=N3, executed=P.assign(CANONICAL, N3)[0])
    write_shard(tmp_path, 2, n=N3)
    report = run_union(tmp_path, expect={"n": N3})
    assert ("DUPLICATE_PARTITION_MEMBER" in codes(report)
            or "ASSIGNMENT_MISMATCH" in codes(report))


def test_n3_mixed_shard_count_fails(tmp_path):
    # One shard claims a different cardinality: closed-vocabulary rejection.
    write_shard(tmp_path, 0, n=N3)
    write_shard(tmp_path, 1, n=N3)
    write_shard(tmp_path, 2, n=N3, partition={"shard_count": 2})
    report = run_union(tmp_path, expect={"n": N3})
    assert "PARTITION_MISMATCH" in codes(report)


def test_n3_wrong_member_split_fails(tmp_path):
    # Shard-0 executes a member that belongs to shard-2 under N=3.
    extra = P.assign(CANONICAL, N3)[0] + [P.assign(CANONICAL, N3)[2][0]]
    write_shard(tmp_path, 0, n=N3, executed=extra)
    write_shard(tmp_path, 1, n=N3)
    write_shard(tmp_path, 2, n=N3)
    report = run_union(tmp_path, expect={"n": N3})
    c = codes(report)
    assert ("DUPLICATE_PARTITION_MEMBER" in c or "ASSIGNMENT_MISMATCH" in c
            or "UNEXPECTED_IDENTITY" in c or "MISSING_PARTITION_MEMBER" in c)


def test_n3_env_records_and_designated_reference_pass(tmp_path):
    env_dir = _env_dir3(tmp_path)
    report = _run3(tmp_path, env_dir=env_dir, designated=0)
    assert report["violations"] == []
    ref = report["designated_reference"]
    assert ref["shard_index"] == 0 and ref["ci_job"] == "backend-312"
    assert ref["transfer"] == "union-published job output (non-matrix authority)"
    assert len(ref["record_sha256"]) == 64


def test_n3_env_record_wrong_shard_count_fails(tmp_path):
    # Historical N=2 env records are rejected against N=3 union evidence.
    env_dir = _env_dir3(tmp_path, count=2)
    report = _run3(tmp_path, env_dir=env_dir, designated=0)
    assert "ENV_BINDING_MISMATCH" in codes(report)


def test_n3_shard2_env_substitution_rejected(tmp_path):
    # The shard-2 artifact carries a record self-identifying as shard 0:
    # index set {0,0,1} -> duplicate + missing, no valid union possible.
    d = tmp_path / "env"
    _env_artifact(d, 0, rec=_env_rec(0, count=N3))
    _env_artifact(d, 1, rec=_env_rec(1, count=N3))
    _env_artifact(d, 2, rec=_env_rec(0, count=N3))
    report = _run3(tmp_path, env_dir=str(d), designated=0)
    c = codes(report)
    assert "DUPLICATE_ENV_RECORD" in c
    assert "MISSING_ENV_RECORD" in c


# ---- T31-T36: malformed/out-of-range partition shard identities -----------
def test_t31_negative_partition_shard_index_fails(tmp_path):
    p = write_shard(tmp_path, 2, n=N3)
    _mutate_partition(p, lambda part: part.__setitem__("shard_index", -1))
    write_shard(tmp_path, 0, n=N3)
    write_shard(tmp_path, 1, n=N3)
    report = run_union(tmp_path, expect={"n": N3})
    assert "PARTITION_MISMATCH" in codes(report)


def test_t32_partition_shard_index_equal_count_fails(tmp_path):
    # index == shard_count must be rejected through structured verification
    # — previously this path reached expected_shards[3] -> IndexError.
    p = write_shard(tmp_path, 2, n=N3)
    _mutate_partition(p, lambda part: part.__setitem__("shard_index", 3))
    write_shard(tmp_path, 0, n=N3)
    write_shard(tmp_path, 1, n=N3)
    report = run_union(tmp_path, expect={"n": N3})
    assert "PARTITION_MISMATCH" in codes(report)


def test_t33_partition_shard_index_greater_count_fails(tmp_path):
    p = write_shard(tmp_path, 2, n=N3)
    _mutate_partition(p, lambda part: part.__setitem__("shard_index", 4))
    write_shard(tmp_path, 0, n=N3)
    write_shard(tmp_path, 1, n=N3)
    report = run_union(tmp_path, expect={"n": N3})
    assert "PARTITION_MISMATCH" in codes(report)


def test_t34_boolean_partition_shard_index_fails(tmp_path):
    p = write_shard(tmp_path, 2, n=N3)
    _mutate_partition(p, lambda part: part.__setitem__("shard_index", True))
    write_shard(tmp_path, 0, n=N3)
    write_shard(tmp_path, 1, n=N3)
    report = run_union(tmp_path, expect={"n": N3})
    c = codes(report)
    assert "MALFORMED_PARTITION" in c
    assert "MISSING_PARTITION" in c


def test_t35_noninteger_partition_shard_index_fails(tmp_path):
    p = write_shard(tmp_path, 2, n=N3)
    _mutate_partition(p, lambda part: part.__setitem__("shard_index", "2"))
    write_shard(tmp_path, 0, n=N3)
    write_shard(tmp_path, 1, n=N3)
    report = run_union(tmp_path, expect={"n": N3})
    c = codes(report)
    assert "MALFORMED_PARTITION" in c
    assert "MISSING_PARTITION" in c


def test_t36_missing_partition_shard_index_fails(tmp_path):
    p = write_shard(tmp_path, 2, n=N3)
    _mutate_partition(p, lambda part: part.pop("shard_index"))
    write_shard(tmp_path, 0, n=N3)
    write_shard(tmp_path, 1, n=N3)
    report = run_union(tmp_path, expect={"n": N3})
    c = codes(report)
    assert "MALFORMED_PARTITION" in c
    assert "MISSING_PARTITION" in c


# ---- T37-T38: environment-record shard identities rejected by the ---------
# maintained record parser (environment.validate_record already enforces
# 0 <= index < count and integer type — the existing rejection path is
# exercised here, not duplicated in the union verifier).
def _tampered_env_rec(index_field):
    from governance import environment as E
    rec = _env_rec(0, count=N3)
    rec["binding"]["shard"]["index"] = index_field
    rec["record_sha256"] = E.record_digest(rec)
    return rec


def test_t37_negative_env_record_shard_index_fails(tmp_path):
    d = tmp_path / "env"
    _env_artifact(d, 0, rec=_tampered_env_rec(-1))
    _env_artifact(d, 1, rec=_env_rec(1, count=N3))
    _env_artifact(d, 2, rec=_env_rec(2, count=N3))
    report = _run3(tmp_path, env_dir=str(d), designated=0)
    assert "MALFORMED_EVIDENCE" in codes(report)


def test_t38_out_of_range_env_record_shard_index_fails(tmp_path):
    # index 3 with count 3 fails record-level validation -> MALFORMED_EVIDENCE.
    d = tmp_path / "env"
    _env_artifact(d, 0, rec=_tampered_env_rec(3))
    _env_artifact(d, 1, rec=_env_rec(1, count=N3))
    _env_artifact(d, 2, rec=_env_rec(2, count=N3))
    report = _run3(tmp_path, env_dir=str(d), designated=0)
    assert "MALFORMED_EVIDENCE" in codes(report)


# ---- T39-T40: publication gating + historical N=2 compatibility ------------
def test_t39_invalid_shard_identity_blocks_designated_reference(tmp_path):
    # An out-of-range partition index is a violation; with any violation the
    # designated reference must not be published.
    p = write_shard(tmp_path, 2, n=N3)
    _mutate_partition(p, lambda part: part.__setitem__("shard_index", 3))
    write_shard(tmp_path, 0, n=N3)
    write_shard(tmp_path, 1, n=N3)
    env_dir = _env_dir3(tmp_path)
    report = rep()
    merged = dict(_UNION_EXPECT, n=N3)
    PV.verify_partition(str(tmp_path), _manifest(), _policy(), "enforce",
                        merged, report, env_dir=env_dir, designated_shard=0)
    assert report["violations"]
    assert "designated_reference" not in report


def test_t40_historical_n2_verification_remains_successful(tmp_path):
    _full(tmp_path)
    report = run_union(tmp_path, expect={"n": N})
    assert report["violations"] == []
    env_dir = _env_dir(tmp_path)
    report2 = _run_env(tmp_path, env_dir=env_dir, designated=0)
    assert report2["violations"] == []
    assert report2["designated_reference"]["shard_index"] == 0

