"""Focused verifier tests: synthetic manifest/policy/evidence fixtures.

These are development-only governance tests. They are NOT protected
regression cases and are not part of the 1770 baseline.
"""

from __future__ import annotations

import json
import pathlib
import re
import subprocess
import tempfile

import pytest

from governance import evidence_schema as S
from governance import verify as V

FILES = ["backend/tests/test_fx_a.py", "backend/tests/test_fx_b.py"]
N_A = ["tests/test_fx_a.py::test_one", "tests/test_fx_a.py::test_two[p]", "tests/test_fx_a.py::TestC::test_m"]
N_B = ["tests/test_fx_b.py::test_three"]
MEMBERSHIP = sorted(N_A + N_B)
TOTAL = len(MEMBERSHIP)
ENV = "local-windows-py3.14"


def make_manifest(**over):
    fc = {}
    for n in MEMBERSHIP:
        fc[S.repo_path_from_nodeid(n)] = fc.get(S.repo_path_from_nodeid(n), 0) + 1
    m = {
        "schema": S.MANIFEST_SCHEMA,
        "status": "candidate",
        "ratified": False,
        "source": {"commit": "a" * 40, "tree": "b" * 40},
        "baseline": {"total": TOTAL},
        "pytest": {"rootdir": "backend", "nodeid_prefix": "tests"},
        "protected_files": sorted(FILES),
        "file_counts": fc,
        "membership": sorted(MEMBERSHIP),
        "membership_sha256": S.membership_digest(MEMBERSHIP),
        "authorized_renames": [],
        "provenance": {},
        "qualifications": [],
        "ratification": None,
    }
    m.update(over)
    return m


def ratified_manifest(**over):
    ratif = {
        "gate": "test-gate",
        "authorization": "test-owner",
        "applies_to_digest": S.membership_digest(MEMBERSHIP),
    }
    m = make_manifest(status="ratified", ratified=True, ratification=ratif)
    m.update(over)
    return m


def make_policy(**over):
    p = {
        "schema": S.POLICY_SCHEMA,
        "status": "candidate",
        "ratified": False,
        "default_disposition": "pass",
        "approved_exceptions": [],
        "discovery_proposals": [],
    }
    p.update(over)
    return p


def rep():
    return {"violations": [], "observations": []}


def codes(report):
    return {v["code"] for v in report["violations"]}


def obs(report):
    return {o["code"] for o in report["observations"]}


def ev_line(rec):
    return json.dumps(rec, ensure_ascii=False) + "\n"


def case_rec(nid, when, outcome, wasxfail=False, reason=None):
    r = {"schema": S.EVIDENCE_SCHEMA, "type": "case", "nodeid": nid, "when": when, "outcome": outcome}
    if wasxfail:
        r["wasxfail"] = True
    if reason is not None:
        r["reason"] = reason
    return r


def phase_set(nid, disp="passed", reason=None):
    """Build the phase records for one executed case."""
    recs = []
    if disp == "skipped_setup":
        return [case_rec(nid, "setup", "skipped", reason=reason), case_rec(nid, "teardown", "passed")]
    if disp == "error_setup":
        return [case_rec(nid, "setup", "failed"), case_rec(nid, "teardown", "passed")]
    recs.append(case_rec(nid, "setup", "passed"))
    if disp == "skipped":
        recs.append(case_rec(nid, "call", "skipped", reason=reason))
    elif disp == "xfailed":
        recs.append(case_rec(nid, "call", "skipped", wasxfail=True, reason=reason))
    elif disp == "xpassed":
        recs.append(case_rec(nid, "call", "passed", wasxfail=True))
    elif disp == "xpassed_strict":
        recs.append(case_rec(nid, "call", "failed", wasxfail=True))
    else:
        recs.append(case_rec(nid, "call", disp))
    if disp == "error_teardown":
        recs.append(case_rec(nid, "teardown", "failed"))
    else:
        recs.append(case_rec(nid, "teardown", "passed"))
    return recs


def write_ev(tmp_path, cases=None, collected=None, session=True, header=True,
             collection=True, collection_status="complete", deselected=None,
             asserted=None, exitstatus=0, extra_lines=""):
    recs = []
    if header:
        recs.append({
            "schema": S.EVIDENCE_SCHEMA, "type": "header",
            "asserted": asserted or {"commit": "a" * 40, "tree": "b" * 40, "env_key": ENV,
                                     "source": "local", "ci_run_id": None, "ci_attempt": None,
                                     "ci_job": None, "ci_sha": None},
            "interpreter": {}, "rootdir": "backend", "nodeid_prefix": "tests",
        })
    if collection:
        ids = collected if collected is not None else list(MEMBERSHIP)
        recs.append({"schema": S.EVIDENCE_SCHEMA, "type": "collection",
                     "status": collection_status, "count": len(ids), "nodeids": ids})
    for nid, disp, reason in (cases or []):
        recs.extend(phase_set(nid, disp, reason))
    if deselected:
        recs.append({"schema": S.EVIDENCE_SCHEMA, "type": "deselected",
                     "count": len(deselected), "nodeids": deselected})
    if session:
        recs.append({"schema": S.EVIDENCE_SCHEMA, "type": "session",
                     "status": "complete", "exitstatus": exitstatus})
    p = tmp_path / "ev.jsonl"
    p.write_text("".join(ev_line(r) for r in recs) + extra_lines, encoding="utf-8")
    return p


def run_ev(tmp_path, manifest=None, policy=None, mode="discovery", expect=None, **kw):
    manifest = manifest or make_manifest()
    policy = policy or make_policy()
    report = rep()
    ev = write_ev(tmp_path, **kw)
    V.verify_evidence(str(ev), manifest, policy, mode, expect or {}, report)
    return report


# ----------------------------------------------------------- manifest/schema
def test_manifest_valid():
    report = rep()
    m = V.validate_manifest(make_manifest(), report, expected_files=sorted(FILES), expected_total=TOTAL)
    assert m is not None and report["violations"] == []


def test_manifest_missing_protected_node():
    m = make_manifest(membership=sorted(MEMBERSHIP[:-1]),
                      baseline={"total": TOTAL},
                      file_counts={S.repo_path_from_nodeid(n): sum(1 for x in MEMBERSHIP[:-1] if S.repo_path_from_nodeid(x) == S.repo_path_from_nodeid(n)) for n in MEMBERSHIP[:-1]})
    report = rep()
    V.validate_manifest(m, report, expected_files=sorted(FILES), expected_total=TOTAL)
    assert "WRONG_BASELINE_TOTAL" in codes(report)


def test_manifest_unauthorized_additional_node():
    extra = MEMBERSHIP + ["tests/test_fx_a.py::test_added"]
    m = make_manifest(membership=sorted(extra),
                      baseline={"total": len(extra)},
                      membership_sha256=S.membership_digest(extra))
    report = rep()
    V.validate_manifest(m, report, expected_files=sorted(FILES), expected_total=len(extra))
    assert report["violations"] == [] or "OUT_OF_SCOPE" not in codes(report)
    # wrong digest path already covered; here ensure valid extra inside scope passes schema
    m2 = make_manifest(membership=sorted(extra + ["tests/test_fx_c.py::test_x"]),
                       baseline={"total": len(extra) + 1},
                       membership_sha256=S.membership_digest(extra + ["tests/test_fx_c.py::test_x"]))
    report = rep()
    V.validate_manifest(m2, report, expected_files=sorted(FILES), expected_total=len(extra) + 1)
    assert "OUT_OF_SCOPE" in codes(report)


def test_manifest_duplicate_node_detected_in_json():
    m = make_manifest()
    text = json.dumps(m).replace('"ratified": false', '"ratified": false, "ratified": false')
    with pytest.raises(ValueError, match="duplicate"):
        S.strict_json_loads(text)


def test_manifest_duplicate_membership_id():
    m = make_manifest(membership=MEMBERSHIP + [MEMBERSHIP[0]])
    report = rep()
    V.validate_manifest(m, report, expected_files=sorted(FILES), expected_total=TOTAL)
    assert "DUPLICATE_MANIFEST_ID" in codes(report)


def test_manifest_duplicate_protected_file():
    m = make_manifest(protected_files=FILES + [FILES[0]])
    report = rep()
    V.validate_manifest(m, report, expected_files=sorted(FILES), expected_total=TOTAL)
    assert "DUPLICATE_PROTECTED_FILE" in codes(report)


def test_manifest_unsorted_membership():
    unsorted_m = sorted(MEMBERSHIP, reverse=True)
    m = make_manifest(membership=unsorted_m)
    report = rep()
    V.validate_manifest(m, report, expected_files=sorted(FILES), expected_total=TOTAL)
    assert "NONCANONICAL_ORDER" in codes(report)


def test_manifest_rename_vs_replacement_distinction():
    # A rename is expressed only via authorized_renames, never by silently
    # dropping one node and adding another.
    new_id = "tests/test_fx_a.py::test_one_v2"
    m = make_manifest(membership=sorted([x for x in MEMBERSHIP if x != MEMBERSHIP[0]] + [new_id]),
                      membership_sha256=S.membership_digest(
                          sorted([x for x in MEMBERSHIP if x != MEMBERSHIP[0]] + [new_id])))
    report = rep()
    V.validate_manifest(m, report, expected_files=sorted(FILES), expected_total=TOTAL)
    assert report["violations"] == []  # schema-wise valid; rename is a review event
    bad = {"from": "not a nodeid", "to": new_id, "authorization": "x"}
    m2 = make_manifest(authorized_renames=[bad])
    report = rep()
    V.validate_manifest(m2, report, expected_files=sorted(FILES), expected_total=TOTAL)
    assert "BAD_RENAMES" in codes(report)


def test_manifest_parameter_identity_verbatim():
    assert "tests/test_fx_a.py::test_two[p]" in MEMBERSHIP
    m = make_manifest(membership=sorted([n.replace("[p]", "[P]") for n in MEMBERSHIP]),
                      membership_sha256=S.membership_digest(
                          sorted(n.replace("[p]", "[P]") for n in MEMBERSHIP)))
    report = rep()
    V.validate_manifest(m, report, expected_files=sorted(FILES), expected_total=TOTAL)
    # case-folded param is a DIFFERENT identity — file_counts still reconcile
    # but the digest/membership differ from the original. Both are schema-valid;
    # identity drift is caught by collection/change comparison, not case-folding.
    assert m["membership"] != MEMBERSHIP


def test_manifest_invalid_path_and_scope():
    m = make_manifest(protected_files=["backend/tests/evil.py", "backend/tests/test_fx_b.py"],
                      membership=["tests/evil.py::t"] + N_B,
                      baseline={"total": 2},
                      file_counts={"backend/tests/evil.py": 1, "backend/tests/test_fx_b.py": 1},
                      membership_sha256=S.membership_digest(["tests/evil.py::t"] + N_B))
    report = rep()
    V.validate_manifest(m, report, expected_files=sorted(FILES), expected_total=2)
    assert "PROTECTED_FILE_SET_MISMATCH" in codes(report)


def test_manifest_wrong_total():
    m = make_manifest(baseline={"total": TOTAL + 1})
    report = rep()
    V.validate_manifest(m, report, expected_files=sorted(FILES), expected_total=TOTAL)
    assert "WRONG_BASELINE_TOTAL" in codes(report)


def test_manifest_unsupported_schema_and_unknown_field():
    report = rep()
    V.validate_manifest(make_manifest(schema="other/v9"), report,
                        expected_files=sorted(FILES), expected_total=TOTAL)
    assert "UNSUPPORTED_SCHEMA" in codes(report)
    report = rep()
    V.validate_manifest(make_manifest(extra_field=1), report,
                        expected_files=sorted(FILES), expected_total=TOTAL)
    assert "UNKNOWN_FIELD" in codes(report)


def test_manifest_malformed_and_missing_fields():
    report = rep()
    assert V.validate_manifest([1, 2], report, expected_files=[], expected_total=0) is None
    assert "MALFORMED_MANIFEST" in codes(report)
    report = rep()
    V.validate_manifest({"schema": S.MANIFEST_SCHEMA}, report,
                        expected_files=sorted(FILES), expected_total=TOTAL)
    assert "MISSING_FIELD" in codes(report)


def test_nodeid_ambiguity_and_boundaries():
    assert S.valid_nodeid("tests/test_x.py::Cls::m[a::b]")
    assert not S.valid_nodeid("tests/x.py")          # no ::
    assert not S.valid_nodeid("app/t.py::x")          # outside tests/
    assert not S.valid_nodeid("tests/sub dir/x.py::t")
    digest1 = S.membership_digest(["a::b", "c"])
    digest2 = S.membership_digest(["a::b\nc"])
    assert digest1 != digest2  # unambiguous JSON-array digest


# --------------------------------------------------------------- collection
def test_collection_exact_match():
    report = rep()
    assert V.verify_collection(make_manifest(), list(MEMBERSHIP), report)
    assert report["violations"] == []


def test_collection_missing_and_extra():
    report = rep()
    V.verify_collection(make_manifest(), MEMBERSHIP[1:] + ["tests/test_fx_a.py::new"], report)
    assert {"MISSING_PROTECTED", "UNAUTHORIZED_ADDITION"} <= codes(report)


def test_collection_duplicate_collected():
    report = rep()
    V.verify_collection(make_manifest(), list(MEMBERSHIP) + [MEMBERSHIP[0]], report)
    assert "DUPLICATE_COLLECTED_ID" in codes(report)


# ------------------------------------------------------------- evidence core
def test_evidence_valid_complete_pass():
    report = run_ev(_path(), cases=[(n, "passed", None) for n in MEMBERSHIP])
    assert report["violations"] == []
    assert report["dispositions"]["protected"] == {n: {"disposition": "passed", "reason": None} for n in MEMBERSHIP}


def test_evidence_setup_skip_without_call_is_legitimate():
    cases = [(MEMBERSHIP[0], "skipped_setup", S.UNCLASSIFIED_REASON)] + [(n, "passed", None) for n in MEMBERSHIP[1:]]
    report = run_ev(_path(), cases=cases)
    assert "MISSING_PHASE" not in codes(report)
    assert report["dispositions"]["protected"][MEMBERSHIP[0]]["disposition"] == "skipped"


def test_evidence_unexplained_missing_phase():
    ev = pathlib.Path(tempfile.mkdtemp()) / "ev.jsonl"
    recs = []
    recs.append({"schema": S.EVIDENCE_SCHEMA, "type": "header",
                 "asserted": {"env_key": ENV}, "interpreter": {}, "rootdir": "backend", "nodeid_prefix": "tests"})
    recs.append({"schema": S.EVIDENCE_SCHEMA, "type": "collection", "status": "complete",
                 "count": len(MEMBERSHIP), "nodeids": list(MEMBERSHIP)})
    recs.append(case_rec(MEMBERSHIP[0], "setup", "passed"))  # passed setup, NO call, NO teardown
    for n in MEMBERSHIP[1:]:
        recs.extend(phase_set(n, "passed"))
    recs.append({"schema": S.EVIDENCE_SCHEMA, "type": "session", "status": "complete", "exitstatus": 0})
    ev.write_text("".join(ev_line(r) for r in recs), encoding="utf-8")
    report = rep()
    V.verify_evidence(str(ev), make_manifest(), make_policy(), "discovery", {}, report)
    assert "MISSING_PHASE" in codes(report)


def test_evidence_setup_and_teardown_errors():
    cases = [(MEMBERSHIP[0], "error_setup", None), (MEMBERSHIP[1], "error_teardown", None)] + \
            [(n, "passed", None) for n in MEMBERSHIP[2:]]
    report = run_ev(_path(), cases=cases)
    ds = report["dispositions"]["protected"]
    assert ds[MEMBERSHIP[0]]["disposition"] == "error"
    assert ds[MEMBERSHIP[1]]["disposition"] == "error"
    assert "MISSING_PHASE" not in codes(report)


def test_evidence_call_failure():
    report = run_ev(_path(), cases=[(MEMBERSHIP[0], "failed", None)] + [(n, "passed", None) for n in MEMBERSHIP[1:]])
    assert report["dispositions"]["protected"][MEMBERSHIP[0]]["disposition"] == "failed"


def test_evidence_duplicate_phase_and_repeated_execution():
    ev = pathlib.Path(tempfile.mkdtemp()) / "ev.jsonl"
    recs = [{"schema": S.EVIDENCE_SCHEMA, "type": "header", "asserted": {"env_key": ENV}, "interpreter": {}, "rootdir": "b", "nodeid_prefix": "tests"},
            {"schema": S.EVIDENCE_SCHEMA, "type": "collection", "status": "complete", "count": len(MEMBERSHIP), "nodeids": list(MEMBERSHIP)}]
    recs.extend(phase_set(MEMBERSHIP[0], "passed"))
    recs.append(case_rec(MEMBERSHIP[0], "call", "passed"))  # duplicate call = retry evidence
    for n in MEMBERSHIP[1:]:
        recs.extend(phase_set(n, "passed"))
    recs.append({"schema": S.EVIDENCE_SCHEMA, "type": "session", "status": "complete", "exitstatus": 0})
    ev.write_text("".join(ev_line(r) for r in recs), encoding="utf-8")
    report = rep()
    V.verify_evidence(str(ev), make_manifest(), make_policy(), "discovery", {}, report)
    assert "DUPLICATE_PHASE" in codes(report)


def test_evidence_deselected_and_missing_execution():
    # protected node deselected -> explicit violation
    report = run_ev(_path(), collected=MEMBERSHIP[1:], deselected=[MEMBERSHIP[0]],
                    cases=[(n, "passed", None) for n in MEMBERSHIP[1:]])
    assert "DESELECTED_PROTECTED" in codes(report) or "MISSING_PROTECTED" in codes(report)
    # collected but never executed -> missing execution
    report = run_ev(_path(), cases=[(n, "passed", None) for n in MEMBERSHIP[1:]])
    assert "MISSING_EXECUTION" in codes(report)


def test_evidence_missing_and_malformed_and_truncated():
    d = pathlib.Path(tempfile.mkdtemp())
    report = rep()
    V.verify_evidence(str(d / "nope.jsonl"), make_manifest(), make_policy(), "discovery", {}, report)
    assert "MISSING_EVIDENCE" in codes(report)
    bad = d / "bad.jsonl"
    bad.write_text('{"schema": "governance-evidence/v1", "type": "header", "asserted": {}, "interpreter": {}, "rootdir": "b", "nodeid_prefix": "t"}\n{"schema": "governance-evidence/v1", "type": "case", "nodeid": "x", "when', encoding="utf-8")
    report = rep()
    V.verify_evidence(str(bad), make_manifest(), make_policy(), "discovery", {}, report)
    assert "MALFORMED_EVIDENCE" in codes(report)


def test_evidence_interrupted_and_incomplete_session():
    # no session record at all
    report = run_ev(_path(), session=False, cases=[(n, "passed", None) for n in MEMBERSHIP])
    assert "INCOMPLETE_SESSION" in codes(report)
    # collection never completed
    report = run_ev(_path(), collection_status="incomplete", collected=[],
                    cases=[])
    assert "INCOMPLETE_COLLECTION" in codes(report)


def test_evidence_collection_mismatch_between_sessions():
    collected = MEMBERSHIP + ["tests/test_fx_a.py::extra_node"]
    report = run_ev(_path(), collected=collected,
                    cases=[(n, "passed", None) for n in MEMBERSHIP] + [("tests/test_fx_a.py::extra_node", "passed", None)])
    assert "UNAUTHORIZED_ADDITION" in codes(report)


def test_evidence_skip_discovery_vs_enforce():
    cases = [(MEMBERSHIP[0], "skipped", S.UNCLASSIFIED_REASON)] + [(n, "passed", None) for n in MEMBERSHIP[1:]]
    d = run_ev(_path(), mode="discovery", cases=cases)
    assert "UNAPPROVED_DISPOSITION" not in codes(d)
    assert "OBSERVED_DISPOSITION" in obs(d)
    e = run_ev(_path(), mode="enforce", cases=cases, expect={"env_key": ENV})
    assert "UNAPPROVED_DISPOSITION" in codes(e)


def test_evidence_authorized_skip_enforce():
    exc = {"nodeid": MEMBERSHIP[0], "environments": [ENV], "disposition": "skipped",
           "reason": S.REASON_CLASS_SYMLINKS_NOT_PERMITTED, "authorization": "owner-gate-2", "ratified": True}
    pol = make_policy(approved_exceptions=[exc])
    cases = [(MEMBERSHIP[0], "skipped", S.REASON_CLASS_SYMLINKS_NOT_PERMITTED)] + [(n, "passed", None) for n in MEMBERSHIP[1:]]
    report = run_ev(_path(), mode="enforce", policy=pol, cases=cases, expect={"env_key": ENV})
    assert "UNAPPROVED_DISPOSITION" not in codes(report)
    assert "APPROVED_DISPOSITION" in obs(report)


def test_evidence_exception_wrong_environment():
    exc = {"nodeid": MEMBERSHIP[0], "environments": ["ci-windows-py3.12"], "disposition": "skipped",
           "reason": S.REASON_CLASS_SYMLINKS_NOT_PERMITTED, "authorization": "x", "ratified": True}
    pol = make_policy(approved_exceptions=[exc])
    cases = [(MEMBERSHIP[0], "skipped", S.REASON_CLASS_SYMLINKS_NOT_PERMITTED)] + [(n, "passed", None) for n in MEMBERSHIP[1:]]
    report = run_ev(_path(), mode="enforce", policy=pol, cases=cases, expect={"env_key": ENV})
    assert "UNAPPROVED_DISPOSITION" in codes(report)  # other env's approval never inherits


def test_evidence_xfail_xpass_dispositions():
    cases = [(MEMBERSHIP[0], "xfailed", S.UNCLASSIFIED_REASON), (MEMBERSHIP[1], "xpassed", None)] + \
            [(n, "passed", None) for n in MEMBERSHIP[2:]]
    report = run_ev(_path(), mode="enforce", cases=cases, expect={"env_key": ENV})
    ds = report["dispositions"]["protected"]
    assert ds[MEMBERSHIP[0]]["disposition"] == "xfailed"
    assert ds[MEMBERSHIP[1]]["disposition"] == "xpassed"
    assert "UNAPPROVED_DISPOSITION" in codes(report)  # neither ratified


def test_evidence_identity_mismatches():
    kw = {"cases": [(n, "passed", None) for n in MEMBERSHIP]}
    for field, expect in (("commit", "c" * 40), ("tree", "d" * 40),
                          ("env_key", "ci-windows-py3.12"), ("run", "999"),
                          ("attempt", "7"), ("job", "backend-314")):
        report = run_ev(_path(), expect={field: expect}, **kw)
        assert "IDENTITY_MISMATCH" in codes(report), field
    report = run_ev(_path(), expect={"commit": "a" * 40, "tree": "b" * 40, "env_key": ENV}, **kw)
    assert "IDENTITY_MISMATCH" not in codes(report)


def test_policy_validation():
    report = rep()
    assert V.validate_policy(make_policy(), report) is not None
    bad_exc = {"nodeid": MEMBERSHIP[0], "environments": [], "disposition": "skipped",
               "reason": S.REASON_CLASS_SYMLINKS_NOT_PERMITTED, "authorization": "a", "ratified": True}
    report = rep()
    V.validate_policy(make_policy(approved_exceptions=[bad_exc]), report)
    assert "BAD_EXCEPTION" in codes(report)
    unrat = {"nodeid": MEMBERSHIP[0], "environments": [ENV], "disposition": "skipped",
             "reason": S.REASON_CLASS_SYMLINKS_NOT_PERMITTED, "authorization": "a", "ratified": False}
    report = rep()
    V.validate_policy(make_policy(approved_exceptions=[unrat]), report)
    assert "UNRATIFIED_EXCEPTION" in codes(report)
    report = rep()
    V.validate_policy(make_policy(default_disposition="skip"), report)
    assert "BAD_DEFAULT" in codes(report)


def _path():
    return pathlib.Path(tempfile.mkdtemp())


# ---------------------------------------------------------- change inventory
def _git_repo(tmp_path, files):
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=repo, check=True, env=env)
    return repo


def _inv(repo):
    report = rep()
    V.change_inventory(str(repo), "HEAD", "WORKTREE", report)
    return report


def test_change_inventory_protected_source_same_membership():
    repo = _git_repo(pathlib.Path(tempfile.mkdtemp()),
                     {"backend/tests/test_a7_scheduling.py": "def test_x():\n    pass\n",
                      "backend/app/x.py": "x = 1\n"})
    (repo / "backend/tests/test_a7_scheduling.py").write_text(
        "def test_x():\n    pass  # source changed, membership unchanged\n", encoding="utf-8")
    report = _inv(repo)
    cls = {c["path"]: c["classification"] for c in report["changes"]}
    assert cls["backend/tests/test_a7_scheduling.py"] == "PROTECTED_SOURCE_CHANGE"
    assert cls.get("backend/app/x.py") is None  # unchanged -> not in inventory
    changed = next(c for c in report["changes"] if c["path"].endswith("test_a7_scheduling.py"))
    assert changed["base_sha256"] != changed["head_sha256"]


def test_change_inventory_manifest_and_source_together():
    repo = _git_repo(pathlib.Path(tempfile.mkdtemp()),
                     {"backend/tests/test_a7_scheduling.py": "x\n",
                      "backend/governance/protected_manifest.json": "{}\n"})
    (repo / "backend/tests/test_a7_scheduling.py").write_text("y\n", encoding="utf-8")
    (repo / "backend/governance/protected_manifest.json").write_text('{"v":2}\n', encoding="utf-8")
    report = _inv(repo)
    cls = {c["path"]: c["classification"] for c in report["changes"]}
    assert cls["backend/tests/test_a7_scheduling.py"] == "PROTECTED_SOURCE_CHANGE"
    assert cls["backend/governance/protected_manifest.json"] == "MANIFEST_CHANGE"
    # co-change must surface BOTH entries — never self-approving
    assert sum(1 for c in report["changes"] if c["classification"] in
               ("PROTECTED_SOURCE_CHANGE", "MANIFEST_CHANGE")) == 2


def test_change_inventory_infra_workflow_classifier():
    repo = _git_repo(pathlib.Path(tempfile.mkdtemp()),
                     {"backend/governance/reporter.py": "r\n",
                      ".github/workflows/ci.yml": "w\n",
                      "scripts/test-ci-paths.ps1": "c\n",
                      "backend/governance/disposition_policy.json": "{}\n"})
    for rel in ("backend/governance/reporter.py", ".github/workflows/ci.yml",
                "scripts/test-ci-paths.ps1", "backend/governance/disposition_policy.json"):
        (repo / rel).write_text("changed\n", encoding="utf-8")
    report = _inv(repo)
    cls = {c["path"]: c["classification"] for c in report["changes"]}
    assert cls["backend/governance/reporter.py"] == "GOVERNANCE_INFRA_CHANGE"
    assert cls[".github/workflows/ci.yml"] == "WORKFLOW_CHANGE"
    assert cls["scripts/test-ci-paths.ps1"] == "CLASSIFIER_CHANGE"
    assert cls["backend/governance/disposition_policy.json"] == "POLICY_CHANGE"


def test_change_inventory_protected_file_removed():
    repo = _git_repo(pathlib.Path(tempfile.mkdtemp()),
                     {"backend/tests/test_a7_scheduling.py": "x\n"})
    (repo / "backend/tests/test_a7_scheduling.py").unlink()
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    report = _inv(repo)
    cls = {c["path"]: c["classification"] for c in report["changes"]}
    assert cls["backend/tests/test_a7_scheduling.py"] == "PROTECTED_FILE_REMOVED"


# ---------------------------------------------------- G3-1C: ratification (H1/H2)
def test_manifest_ratified_stage():
    report = rep()
    m = ratified_manifest()
    assert V.validate_manifest(m, report, expected_files=sorted(FILES),
                               expected_total=TOTAL, require_ratified=True)
    assert report["violations"] == []


def test_h2_unratified_manifest_refused_enforce():
    report = rep()
    V.validate_manifest(make_manifest(), report, expected_files=sorted(FILES),
                        expected_total=TOTAL, require_ratified=True)
    assert "UNRATIFIED_MANIFEST" in codes(report)


def test_h2_bad_and_inconsistent_ratification():
    report = rep()
    V.validate_manifest(ratified_manifest(ratification={}), report,
                        expected_files=sorted(FILES), expected_total=TOTAL,
                        require_ratified=True)
    assert "BAD_RATIFICATION" in codes(report)
    report = rep()
    m = ratified_manifest(ratification={"gate": "g", "authorization": "a",
                                        "applies_to_digest": "0" * 64})
    V.validate_manifest(m, report, expected_files=sorted(FILES), expected_total=TOTAL)
    assert "BAD_RATIFICATION" in codes(report)  # applies_to_digest mismatch
    report = rep()
    m = make_manifest(status="ratified", ratified=False)
    V.validate_manifest(m, report, expected_files=sorted(FILES), expected_total=TOTAL)
    assert "STATUS_INCONSISTENT" in codes(report)
    report = rep()
    m = make_manifest(ratification={"gate": "g", "authorization": "a"})
    V.validate_manifest(m, report, expected_files=sorted(FILES), expected_total=TOTAL)
    assert "STATUS_INCONSISTENT" in codes(report)  # candidate + provenance


def test_h1_same_count_replacement_fails_digest_gate():
    # An unauthorized same-count replacement is schema-valid and carries a
    # self-consistent recomputed digest — it still fails the ratified
    # digest gate (H1: self-consistent membership is not authorization).
    repl = sorted(n + "_replaced" for n in MEMBERSHIP)
    m = ratified_manifest(
        membership=repl,
        membership_sha256=S.membership_digest(repl),
        ratification={"gate": "g", "authorization": "a",
                      "applies_to_digest": S.membership_digest(repl)})
    report = rep()
    V.validate_manifest(m, report, expected_files=sorted(FILES),
                        expected_total=TOTAL, require_ratified=True,
                        expected_digest=S.membership_digest(MEMBERSHIP))
    assert "MEMBERSHIP_DIGEST_MISMATCH" in codes(report)
    assert "BAD_MEMBERSHIP_DIGEST" not in codes(report)  # it IS self-consistent
    # and without the digest gate it would pass — the gate is what stops it
    report = rep()
    V.validate_manifest(m, report, expected_files=sorted(FILES),
                        expected_total=TOTAL, require_ratified=True)
    assert "MEMBERSHIP_DIGEST_MISMATCH" not in codes(report)


def test_h2_policy_enforce_requirements():
    report = rep()
    V.validate_policy(make_policy(), report, require_ratified=True)
    assert "UNRATIFIED_POLICY" in codes(report)
    report = rep()
    p = make_policy(status="ratified", ratified=True)
    assert V.validate_policy(p, report, require_ratified=True)
    assert report["violations"] == []
    # discovery proposal masquerading as an approved exception -> bad keys
    report = rep()
    proposal = {"nodeid": MEMBERSHIP[0], "environments": [ENV], "observed": "skipped",
                "reason": "r", "status": "proposed", "evidence_ref": "e"}
    V.validate_policy(make_policy(status="ratified", ratified=True,
                                  approved_exceptions=[proposal]), report,
                      require_ratified=True)
    assert "BAD_EXCEPTION" in codes(report)
    # exceptions may only cover conditional skips — never xfail/xpass/fail
    report = rep()
    xf = {"nodeid": MEMBERSHIP[0], "environments": [ENV], "disposition": "xfailed",
          "reason": S.REASON_CLASS_SYMLINKS_NOT_PERMITTED, "authorization": "a", "ratified": True}
    V.validate_policy(make_policy(status="ratified", ratified=True,
                                  approved_exceptions=[xf]), report, require_ratified=True)
    assert "BAD_EXCEPTION" in codes(report)
    # wildcard / malformed environment refused
    report = rep()
    wild = {"nodeid": MEMBERSHIP[0], "environments": ["*"], "disposition": "skipped",
            "reason": S.REASON_CLASS_SYMLINKS_NOT_PERMITTED, "authorization": "a", "ratified": True}
    V.validate_policy(make_policy(status="ratified", ratified=True,
                                  approved_exceptions=[wild]), report, require_ratified=True)
    assert "BAD_EXCEPTION" in codes(report)
    # missing/empty/non-classification approved reason refused (F2:
    # only reviewed classifications may back an exception)
    report = rep()
    nor = {"nodeid": MEMBERSHIP[0], "environments": [ENV], "disposition": "skipped",
           "reason": "", "authorization": "a", "ratified": True}
    V.validate_policy(make_policy(status="ratified", ratified=True,
                                  approved_exceptions=[nor]), report, require_ratified=True)
    assert "BAD_EXCEPTION" in codes(report)
    report = rep()
    raw = {"nodeid": MEMBERSHIP[0], "environments": [ENV], "disposition": "skipped",
           "reason": "arbitrary free text", "authorization": "a", "ratified": True}
    V.validate_policy(make_policy(status="ratified", ratified=True,
                                  approved_exceptions=[raw]), report, require_ratified=True)
    assert "BAD_EXCEPTION" in codes(report)
    report = rep()
    unc = {"nodeid": MEMBERSHIP[0], "environments": [ENV], "disposition": "skipped",
           "reason": S.UNCLASSIFIED_REASON, "authorization": "a", "ratified": True}
    V.validate_policy(make_policy(status="ratified", ratified=True,
                                  approved_exceptions=[unc]), report, require_ratified=True)
    assert "BAD_EXCEPTION" in codes(report)  # "unclassified" can never approve
    report = rep()
    V.validate_policy(make_policy(schema="other/v9"), report)
    assert "UNSUPPORTED_SCHEMA" in codes(report)


# --------------------------------------------- G3-1C: conditional skips (H3)
def _exc_policy(**over):
    exc = {"nodeid": MEMBERSHIP[0], "environments": [ENV], "disposition": "skipped",
           "reason": S.REASON_CLASS_SYMLINKS_NOT_PERMITTED, "authorization": "owner-x", "ratified": True}
    exc.update(over)
    return make_policy(status="ratified", ratified=True, approved_exceptions=[exc])


def _passing_rest():
    return [(n, "passed", None) for n in MEMBERSHIP[1:]]


def test_h3_conditional_skip_matrix():
    pol = _exc_policy()
    skip = ("skipped", S.REASON_CLASS_SYMLINKS_NOT_PERMITTED)
    # positive: exact identity + environment + reason
    r = run_ev(_path(), mode="enforce", policy=pol,
               cases=[(MEMBERSHIP[0], *skip)] + _passing_rest(),
               expect={"env_key": ENV})
    assert "UNAPPROVED_DISPOSITION" not in codes(r)
    assert "APPROVED_DISPOSITION" in obs(r)
    # pass is always acceptable even where an exception exists
    r = run_ev(_path(), mode="enforce", policy=pol,
               cases=[(n, "passed", None) for n in MEMBERSHIP],
               expect={"env_key": ENV})
    assert not codes(r)
    # negative: same node, different (reviewed but unapproved) reason class
    r = run_ev(_path(), mode="enforce", policy=pol,
               cases=[(MEMBERSHIP[0], "skipped", S.REASON_CLASS_SYMLINK_PRIVILEGE)] + _passing_rest(),
               expect={"env_key": ENV})
    assert "UNAPPROVED_DISPOSITION" in codes(r)
    # negative: same node skipped in either CI environment
    for ci_env in ("ci-windows-py3.12", "ci-windows-py3.14"):
        r = run_ev(_path(), mode="enforce", policy=pol,
                   asserted={"env_key": ci_env},
                   cases=[(MEMBERSHIP[0], *skip)] + _passing_rest(),
                   expect={"env_key": ci_env})
        assert "UNAPPROVED_DISPOSITION" in codes(r), ci_env
    # negative: unsupported / ambiguous environment identity
    r = run_ev(_path(), mode="enforce", policy=pol,
               asserted={"env_key": "not-an-env"},
               cases=[(MEMBERSHIP[0], *skip)] + _passing_rest(),
               expect={"env_key": "not-an-env"})
    assert "BAD_ENV_IDENTITY" in codes(r)
    assert "UNAPPROVED_DISPOSITION" in codes(r)
    # negative: wrong node with matching reason — no exception for it
    r = run_ev(_path(), mode="enforce", policy=pol,
               cases=[(MEMBERSHIP[0], "passed", None),
                      (MEMBERSHIP[1], *skip)] + _passing_rest()[1:],
               expect={"env_key": ENV})
    assert "UNAPPROVED_DISPOSITION" in codes(r)
    # negative: failure/xfail/xpass/missing are never exception-able
    for disp, reason in (("failed", None), ("xfailed", S.UNCLASSIFIED_REASON),
                         ("xpassed", None), ("xpassed_strict", S.UNCLASSIFIED_REASON)):
        r = run_ev(_path(), mode="enforce", policy=pol,
                   cases=[(MEMBERSHIP[0], disp, reason)] + _passing_rest(),
                   expect={"env_key": ENV})
        assert "UNAPPROVED_DISPOSITION" in codes(r), disp
    # missing execution despite an existing exception
    r = run_ev(_path(), mode="enforce", policy=pol,
               cases=_passing_rest(), expect={"env_key": ENV})
    assert "MISSING_EXECUTION" in codes(r)


# ------------------------------------------------- G3-1C: completeness (H5)
def test_h5_records_after_terminal_session():
    extra = ev_line({"schema": S.EVIDENCE_SCHEMA, "type": "case",
                     "nodeid": MEMBERSHIP[0], "when": "call", "outcome": "passed"})
    r = run_ev(_path(), cases=[(n, "passed", None) for n in MEMBERSHIP],
               extra_lines=extra)
    assert "INCOMPLETE_SESSION" in codes(r)
    assert "BAD_RECORD_ORDER" in codes(r)


def test_h5_record_order_violation():
    ev = pathlib.Path(tempfile.mkdtemp()) / "ev.jsonl"
    recs = [{"schema": S.EVIDENCE_SCHEMA, "type": "header",
             "asserted": {"env_key": ENV}, "interpreter": {}, "rootdir": "b",
             "nodeid_prefix": "tests"}]
    recs.extend(phase_set(MEMBERSHIP[0], "passed"))
    recs.append({"schema": S.EVIDENCE_SCHEMA, "type": "collection",
                 "status": "complete", "count": len(MEMBERSHIP),
                 "nodeids": list(MEMBERSHIP)})
    recs.append({"schema": S.EVIDENCE_SCHEMA, "type": "session",
                 "status": "complete", "exitstatus": 0})
    ev.write_text("".join(ev_line(r) for r in recs), encoding="utf-8")
    report = rep()
    V.verify_evidence(str(ev), make_manifest(), make_policy(), "discovery", {}, report)
    assert "BAD_RECORD_ORDER" in codes(report)


def test_h5_case_outside_collection():
    phantom = "tests/test_fx_a.py::test_phantom"
    r = run_ev(_path(),
               cases=[(n, "passed", None) for n in MEMBERSHIP] + [(phantom, "passed", None)])
    assert "CASE_OUTSIDE_COLLECTION" in codes(r)


def test_h5_enforce_requires_zero_exit_and_env_expectation():
    kw = {"cases": [(n, "passed", None) for n in MEMBERSHIP]}
    r = run_ev(_path(), mode="enforce", exitstatus=1, expect={"env_key": ENV}, **kw)
    assert "NONZERO_EXIT" in codes(r)
    r = run_ev(_path(), mode="enforce", **kw)  # no env expectation
    assert "MISSING_EXPECTATION" in codes(r)
    # discovery stays informational: nonzero exit is not a violation there
    d = run_ev(_path(), mode="discovery", exitstatus=1, **kw)
    assert "NONZERO_EXIT" not in codes(d)


# --------------------------------- G3-1C: protected-structure enforce (H6)
def test_change_inventory_enforce_structural_changes():
    repo = _git_repo(pathlib.Path(tempfile.mkdtemp()),
                     {"backend/tests/test_a7_scheduling.py": "x\n"})
    (repo / "backend/tests/test_a7_scheduling.py").unlink()
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    report = rep()
    V.change_inventory(str(repo), "HEAD", "WORKTREE", report, enforce=True)
    assert "PROTECTED_STRUCTURE_CHANGE" in codes(report)
    # default (observational) mode: same diff is an observation, no violation
    report2 = _inv(repo)
    assert "PROTECTED_STRUCTURE_CHANGE" not in codes(report2)
    assert "PROTECTED_CHANGE" in obs(report2)


def test_change_inventory_enforce_source_edit_observation_only():
    repo = _git_repo(pathlib.Path(tempfile.mkdtemp()),
                     {"backend/tests/test_a7_scheduling.py": "def t():\n    pass\n"})
    (repo / "backend/tests/test_a7_scheduling.py").write_text(
        "def t():\n    pass  # membership-preserving edit\n", encoding="utf-8")
    report = rep()
    V.change_inventory(str(repo), "HEAD", "WORKTREE", report, enforce=True)
    assert "PROTECTED_STRUCTURE_CHANGE" not in codes(report)
    assert "PROTECTED_CHANGE" in obs(report)  # surfaced for owner review


# ------------------------------------------------- G3-1C: production files
GOV = pathlib.Path(__file__).resolve().parents[1] / "governance"
CI_YML = pathlib.Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"


def test_ratified_production_manifest_and_policy_validate():
    m = S.strict_json_loads((GOV / "protected_manifest.json").read_text(encoding="utf-8"))
    report = rep()
    assert V.validate_manifest(m, report, require_ratified=True,
                               expected_digest=S.RATIFIED_MEMBERSHIP_DIGEST)
    assert report["violations"] == []
    p = S.strict_json_loads((GOV / "disposition_policy.json").read_text(encoding="utf-8"))
    report = rep()
    assert V.validate_policy(p, report, require_ratified=True,
                             expected_digest=S.RATIFIED_POLICY_DIGEST)
    assert report["violations"] == []
    assert S.policy_digest(p) == S.RATIFIED_POLICY_DIGEST
    # exactly the six owner-authorized local-only conditional skips
    excs = p["approved_exceptions"]
    assert len(excs) == 6
    for e in excs:
        assert e["environments"] == ["local-windows-py3.14"]
        assert e["disposition"] == "skipped" and e["ratified"] is True
        assert e["nodeid"].startswith("tests/")
    # the three β3-B4-III enrollment exceptions carry their ratified
    # identities — node-exact, no wildcard or file-wide exception
    enr = {e["nodeid"]: e for e in excs if "_u5d0b4.py" in e["nodeid"]}
    assert len(enr) == 3
    assert set(enr) <= set(m["membership"])
    for e in enr.values():
        assert e["reason"] == "env.symlink-privilege-unavailable"
        assert "β3-B4-III" in e["authorization"]


def test_h9_manifest_files_map_to_expected_hashes():
    # Every literal protected path in the manifest maps onto the hash-keyed
    # expected inventory — the a87-compat design is reviewable, not hidden.
    m = S.strict_json_loads((GOV / "protected_manifest.json").read_text(encoding="utf-8"))
    hashes = {S.path_hash(p) for p in m["protected_files"]}
    assert hashes == set(S.EXPECTED_FILE_HASHES)
    for path, count in m["file_counts"].items():
        assert S.EXPECTED_FILE_HASHES[S.path_hash(path)] == count
    # governance .py sources carry NO protected-path literal (a87 scan-safe)
    for src in GOV.glob("*.py"):
        text = src.read_text(encoding="utf-8")
        for p in m["protected_files"]:
            assert p not in text and p.split("/", 1)[1] not in text


def test_h7_workflow_enforcement_statics():
    text = CI_YML.read_text(encoding="utf-8")
    assert text.count("--mode enforce") == 2  # both required backend legs
    assert '--expect-env-key "ci-windows-py3.12"' in text
    assert '--expect-env-key "ci-windows-py3.14"' in text
    # 2 governance-evidence uploads + 3 required env-identity uploads (OD-1D-02)
    # + 3 required dependency-enforcement uploads (REHP-2 dep-run evidence)
    # + 2 union-verification uploads (REHP-3-A2 retained union evidence)
    assert text.count("if-no-files-found: error") == 10
    assert "--junitxml" not in text  # raw JUnit is never a public artifact
    # the enforce verify step must not be informational
    enforce_blocks = [b for b in text.split("- name: ") if "--mode enforce" in b]
    assert enforce_blocks and all("continue-on-error" not in b for b in enforce_blocks)
    # the upload step must be required (no continue-on-error masking)
    upload_blocks = [b for b in text.split("- name: ") if "upload-artifact@" in b
                     and "governance-evidence" in b]
    assert len(upload_blocks) == 2
    assert all("continue-on-error" not in b for b in upload_blocks)
    # env-identity:v1 required artifacts (REHP-1D): exactly three emit+check
    # steps (both backend legs + package) and three required uploads that
    # fail closed on a missing artifact and are retained on failure paths.
    env_emit_blocks = [b for b in text.split("- name: ")
                       if "governance.environment emit" in b]
    assert len(env_emit_blocks) == 3
    assert all("governance.environment check" in b for b in env_emit_blocks)
    env_upload_blocks = [b for b in text.split("- name: ")
                         if "upload-artifact@" in b and "environment-identity-" in b]
    assert len(env_upload_blocks) == 3
    assert all("if-no-files-found: error" in b for b in env_upload_blocks)
    assert all("if: always() && !cancelled()" in b for b in env_upload_blocks)
    assert all("continue-on-error" not in b for b in env_upload_blocks)
    # REHP-2 dependency enforcement (dep-lock/v1): each backend leg +
    # packaging leg acquires the qualified resolver artifact, verifies its
    # expected digest before execution, bootstraps pip from that exact
    # wheel, verifies resolver identity, acquires a verified wheelhouse,
    # installs offline with --require-hashes, performs a controlled
    # editable build, evaluates drift and D4 smoke; dep-run evidence
    # uploads are required and fail closed.
    for lock in ("ci-windows-py3.12", "ci-windows-py3.14",
                 "ci-windows-package-py3.12"):
        assert f"dep-locks/{lock}.json" in text
    assert text.count("dep_lock acquire-resolver") == 3
    assert text.count("dep_lock verify-resolver-artifact") == 3
    assert text.count("python -m pip install --no-index --no-deps "
                      "dep-resolver/pip-26.3-py3-none-any.whl") == 3
    assert text.count("dep_lock verify-resolver --expect-name pip "
                      "--expect-version 26.3") == 3
    assert text.count("dep_lock acquire-wheelhouse") == 3
    assert text.count("dep_lock verify-wheelhouse") == 3
    assert text.count("--no-index --find-links dep-wheelhouse "
                      "--require-hashes") == 3
    assert text.count("--no-index --no-deps --no-build-isolation -e .") == 3
    assert text.count("dep_lock evaluate-drift") == 3
    assert text.count("dep_lock d4-smoke") == 2
    # OD89 actual provider reference transfer (F-2-96/97 correction), as
    # corrected by REHP-3-A2 (F-2-591/627): the packaging leg depends on
    # backend-312 AND its union fan-in, enforces producer + union outcomes,
    # materializes the designated shard-0 env-identity record republished by
    # the union transfer authority (no matrix output consumption), and
    # compares the actual installed inventory; the expected-lock comparison
    # remains as an additional diagnostic. A skipped producer/union pair
    # (inapplicable occurrence) is recorded explicitly, never a silent
    # expected-lock fallback.
    assert "needs: [changes, backend-312]" in text  # union fan-in depends on matrix
    assert "needs: [changes, backend-312, backend-312-union]" in text
    assert "reference_env_identity_b64" in text
    assert "dep-ref-producer/v1" in text
    assert "dep-ref-transfer/v1" in text
    assert "needs.backend-312.result" in text
    assert "needs.backend-312-union.result" in text
    assert text.count("dep_lock compare-packaging") == 2
    assert text.count("--reference-inventory") == 1
    assert text.count("--reference-lock") == 1
    assert text.count("--producer-job backend-312") == 1
    assert text.count(
        "--producer-job backend-312 --expect-shard-index 0 "
        "--expect-shard-count 2") == 1
    dep_upload_blocks = [b for b in text.split("- name: ")
                         if "upload-artifact@" in b and "dep-enforcement-" in b]
    assert len(dep_upload_blocks) == 3
    assert all("if-no-files-found: error" in b for b in dep_upload_blocks)
    assert all("if: always() && !cancelled()" in b for b in dep_upload_blocks)
    assert all("continue-on-error" not in b for b in dep_upload_blocks)
    # OD91 D-PUB-1 correction: a dedicated workspace-initialization step
    # creates every generated evidence destination before first use on all
    # three dependency-enforced legs.
    assert text.count(
        "Initialize dependency evidence workspace (enforce)") == 3
    assert text.count(
        "dep-run, env-identity, dep-resolver, dep-wheelhouse") == 3


def test_r2_od91_workflow_lifecycle_prerequisites():
    """D-PUB-1/D-PUB-2 lifecycle ordering (OD90 provider failure): on every
    dependency-enforced leg, checkout precedes any repository-dependent
    step, workspace initialization precedes the first dep_lock evidence
    write, and the package-leg producer-outcome gate runs after both -
    no working-directory step may precede checkout."""
    text = CI_YML.read_text(encoding="utf-8")
    legs = {}
    for jname in ("backend-312", "backend-314", "package"):
        m = re.search(rf"\n  {jname}:\n(.*?)(?=\n  [a-z][a-z0-9_-]*:\n|\Z)",
                      text, re.DOTALL)
        assert m, jname
        legs[jname] = m.group(1)
    for jname, body in legs.items():
        chk = body.index("uses: actions/checkout@")
        init = body.index(
            "Initialize dependency evidence workspace (enforce)")
        acq = body.index("dep_lock acquire-resolver")
        assert chk < init < acq, jname
        assert "working-directory:" not in body[:chk], jname
    pkg = legs["package"]
    assert (pkg.index("Initialize dependency evidence workspace (enforce)")
            < pkg.index("Reference producer outcome (enforce)")
            < pkg.index("uses: actions/setup-python@"))
    assert "ref-env-identity" in pkg.split(
        "Initialize dependency evidence workspace")[1].split("run:")[1]


# ----------------------------------- REHP-2-H3: timeout and diagnostics
def _ci_job_bodies(text):
    legs = {}
    for jname in ("backend-312", "backend-314", "package"):
        m = re.search(rf"\n  {jname}:\n(.*?)(?=\n  [a-z][a-z0-9_-]*:\n|\Z)",
                      text, re.DOTALL)
        assert m, jname
        legs[jname] = m.group(1)
    return legs


def _h3_backend_statics_ok(text):
    legs = _ci_job_bodies(text)
    for jname in ("backend-312", "backend-314"):
        body = legs[jname]
        if body.count("timeout-minutes: 90") != 1:
            return False
        if "timeout-minutes: 75" in body:
            return False
        if ("python -m pytest tests -q -rs --durations=25 "
                "-p governance.reporter") not in body:
            return False
    if legs["package"].count("timeout-minutes: 30") != 1:
        return False
    return True


def test_rehp2h3_backend_timeout_and_diagnostics():
    """REHP-2-H3: both required backend legs carry the 90-minute ceiling
    and bounded pytest diagnostics; every other job timeout is
    unchanged; negative controls prove the assertion mechanism rejects
    an incorrect timeout or missing diagnostic flag."""
    text = CI_YML.read_text(encoding="utf-8")
    assert _h3_backend_statics_ok(text)
    # exactly two backend pytest invocations carry the diagnostics; no
    # other pytest invocation gained or lost flags
    assert text.count("python -m pytest tests -q -rs --durations=25 "
                      "-p governance.reporter") == 2
    assert text.count("-p governance.reporter") == 2
    assert "continue-on-error:" not in text
    assert "timeout-minutes: 75" not in text
    # every other job timeout remains at its established value
    assert text.count("timeout-minutes: 5") == 2
    assert text.count("timeout-minutes: 10") == 1
    assert text.count("timeout-minutes: 15") == 1
    assert text.count("timeout-minutes: 30") == 1
    assert text.count("timeout-minutes: 90") == 2


def test_rehp2h3_negative_controls_reject_wrong_values():
    """The same statics check must reject an incorrect timeout or a
    missing diagnostic argument (mechanism is not vacuous)."""
    text = CI_YML.read_text(encoding="utf-8")
    assert not _h3_backend_statics_ok(
        text.replace("timeout-minutes: 90", "timeout-minutes: 75"))
    assert not _h3_backend_statics_ok(
        text.replace("timeout-minutes: 90", "timeout-minutes: 105"))
    assert not _h3_backend_statics_ok(
        text.replace("-q -rs --durations=25 -p governance.reporter",
                     "-q -p governance.reporter"))
    assert not _h3_backend_statics_ok(
        text.replace("timeout-minutes: 30", "timeout-minutes: 90"))


# ------------------------------------------- G3-1C F2/F4/F5 corrections
def test_f2_reason_classification_closed_set():
    # Exact match after documented normalization only.
    assert S.classify_reason("symlinks not permitted in this environment") == \
        S.REASON_CLASS_SYMLINKS_NOT_PERMITTED
    assert S.classify_reason("Skipped: symlinks not permitted in this environment") == \
        S.REASON_CLASS_SYMLINKS_NOT_PERMITTED
    assert S.classify_reason("symlink privilege unavailable") == \
        S.REASON_CLASS_SYMLINK_PRIVILEGE
    # Lookalikes, substrings, suffix/prefix variants, case variants -> unclassified.
    for text in ("symlinks not permitted", "symlinks not permitted in this environment!",
                 "symlinks not permitted in this environment extra",
                 "SYMLINKS NOT PERMITTED IN THIS ENVIRONMENT",
                 "a symlink privilege unavailable", "symlink privilege", ""):
        assert S.classify_reason(text) == S.UNCLASSIFIED_REASON, text
    # Unclassified output carries no fragment of attacker text.
    sentinel = "SENTINEL-9f3a-do-not-publish"
    assert S.classify_reason(sentinel) == S.UNCLASSIFIED_REASON
    assert sentinel not in S.UNCLASSIFIED_REASON
    assert S.classify_reason(None) == S.UNCLASSIFIED_REASON
    assert S.classify_reason(12345) == S.UNCLASSIFIED_REASON


def test_f2_reason_field_rejects_arbitrary_text():
    # A v2 case record carrying a raw reason payload is malformed evidence.
    cases = [(MEMBERSHIP[0], "skipped", "SENTINEL-RAW-PAYLOAD")] + \
            [(n, "passed", None) for n in MEMBERSHIP[1:]]
    report = run_ev(_path(), cases=cases)
    assert "MALFORMED_EVIDENCE" in codes(report)
    # Closed classes (incl. the fixed fallback) are accepted.
    for cls in sorted(S.REASON_CLASS_SET):
        report = run_ev(_path(), cases=[(MEMBERSHIP[0], "skipped", cls)] + _passing_rest())
        assert "MALFORMED_EVIDENCE" not in codes(report), cls


def test_f2_unclassified_protected_skip_never_approved():
    # Unknown protected skip reason -> "unclassified" class -> enforcement
    # failure even where an exception for another class exists.
    pol = _exc_policy()
    r = run_ev(_path(), mode="enforce", policy=pol,
               cases=[(MEMBERSHIP[0], "skipped", S.UNCLASSIFIED_REASON)] + _passing_rest(),
               expect={"env_key": ENV})
    assert "UNAPPROVED_DISPOSITION" in codes(r)


def test_f2_unprotected_unclassified_skip_observable():
    # Unprotected unclassified skips stay observable in discovery mode and
    # are never subject to protected-disposition enforcement.
    phantom = "tests/test_fx_c.py::test_unprot"
    r = run_ev(_path(), mode="discovery",
               collected=list(MEMBERSHIP) + [phantom],
               cases=[(n, "passed", None) for n in MEMBERSHIP] + [(phantom, "skipped", S.UNCLASSIFIED_REASON)])
    assert "MALFORMED_EVIDENCE" not in codes(r)
    assert r["dispositions"]["unprotected"][phantom] == \
        {"disposition": "skipped", "reason": "unclassified"}


def test_f2_legacy_v1_evidence_and_policy_rejected():
    # v1 raw-reason evidence is NOT silently reinterpreted as v2 — it fails
    # as malformed/unsupported under the current schemas.
    ev = pathlib.Path(tempfile.mkdtemp()) / "ev.jsonl"
    rec = {"schema": "governance-evidence/v1", "type": "header",
           "asserted": {"env_key": ENV}, "interpreter": {}, "rootdir": "b", "nodeid_prefix": "t"}
    ev.write_text(ev_line(rec), encoding="utf-8")
    report = rep()
    V.verify_evidence(str(ev), make_manifest(), make_policy(), "discovery", {}, report)
    assert "MALFORMED_EVIDENCE" in codes(report)
    # v1 policy schema likewise rejected, not reinterpreted.
    p = S.strict_json_loads((GOV / "disposition_policy.json").read_text(encoding="utf-8"))
    p["schema"] = "disposition-policy/v1"
    report = rep()
    V.validate_policy(p, report)
    assert "UNSUPPORTED_SCHEMA" in codes(report)


# ------------------------------------------------------------------- F5
def test_f5_policy_digest_deterministic():
    p = S.strict_json_loads((GOV / "disposition_policy.json").read_text(encoding="utf-8"))
    import copy
    # Environment ordering inside an exception and exception ordering must
    # not change the fingerprint (canonical representation sorts both).
    p2 = copy.deepcopy(p)
    p2["approved_exceptions"] = list(reversed(p2["approved_exceptions"]))
    assert S.policy_digest(p) == S.policy_digest(p2)


def test_f5_ratified_anchor_rejects_policy_evolution():
    p = S.strict_json_loads((GOV / "disposition_policy.json").read_text(encoding="utf-8"))
    import copy
    variants = []
    # +1 arbitrary self-declared exception (the F5 probe case)
    v = copy.deepcopy(p)
    v["approved_exceptions"].append({
        "nodeid": "tests/test_execbind_u5d0.py::test_injected",
        "environments": ["local-windows-py3.14"], "disposition": "skipped",
        "reason": "env.symlinks-not-permitted",
        "authorization": "self-declared", "ratified": True})
    variants.append(v)
    # removed exception, changed reason class, changed env, changed default
    v = copy.deepcopy(p); v["approved_exceptions"].pop(0); variants.append(v)
    v = copy.deepcopy(p); v["approved_exceptions"][0]["reason"] = "env.symlink-privilege-unavailable"; variants.append(v)
    v = copy.deepcopy(p); v["approved_exceptions"][0]["environments"] = ["ci-windows-py3.12"]; variants.append(v)
    v = copy.deepcopy(p); v["default_disposition"] = "skip"; variants.append(v)
    for v in variants:
        report = rep()
        V.validate_policy(v, report, require_ratified=True,
                          expected_digest=S.RATIFIED_POLICY_DIGEST)
        assert "POLICY_DIGEST_MISMATCH" in codes(report)
    # the anchor check is absent without expected_digest (mechanical only)
    report = rep()
    V.validate_policy(variants[0], report, require_ratified=True)
    assert "POLICY_DIGEST_MISMATCH" not in codes(report)


def test_f5_duplicate_exception_rejected():
    exc = {"nodeid": MEMBERSHIP[0], "environments": [ENV], "disposition": "skipped",
           "reason": S.REASON_CLASS_SYMLINKS_NOT_PERMITTED,
           "authorization": "a", "ratified": True}
    report = rep()
    V.validate_policy(make_policy(status="ratified", ratified=True,
                                  approved_exceptions=[exc, dict(exc)]),
                      report, require_ratified=True)
    assert "DUPLICATE_EXCEPTION" in codes(report)


# ------------------------------------------------------------------- F4
def _git_merge_repo(tmp_path):
    """Repo with a synthetic merge: base -> feature -> merge commit HEAD."""
    repo = _git_repo(tmp_path, {"f.txt": "base\n"})
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}

    def sh(*a):
        out = subprocess.run(["git", *a], cwd=repo, env=env,
                             capture_output=True, text=True, check=True)
        return out.stdout.strip()

    base = sh("rev-parse", "HEAD")
    sh("checkout", "-qb", "feature")
    (repo / "f.txt").write_text("feature\n", encoding="utf-8")
    sh("add", "-A")
    sh("commit", "-qm", "feature")
    head = sh("rev-parse", "HEAD")
    sh("checkout", "-q", "-")
    sh("merge", "--no-ff", "-qm", "merge", "feature")
    merge = sh("rev-parse", "HEAD")
    return repo, base, head, merge


def test_f4_tested_identity_positive_and_negative():
    repo, base, head, merge = _git_merge_repo(pathlib.Path(tempfile.mkdtemp()))
    report = rep()
    V.verify_tested_identity(str(repo), report, expect_checkout=merge,
                             expect_parent1=base, expect_parent2=head)
    assert report["violations"] == []
    assert report["tested_identity"]["parent1"] == base
    assert report["tested_identity"]["parent2"] == head
    # checkout mismatch
    report = rep()
    V.verify_tested_identity(str(repo), report, expect_checkout="0" * 40,
                             expect_parent1=base, expect_parent2=head)
    assert "IDENTITY_MISMATCH" in codes(report)
    # wrong parent identities (e.g. drifted base ref vs event base.sha)
    report = rep()
    V.verify_tested_identity(str(repo), report, expect_checkout=merge,
                             expect_parent1=head, expect_parent2=base)
    assert "IDENTITY_MISMATCH" in codes(report)
    # push-style: checkout-only expectation passes
    report = rep()
    V.verify_tested_identity(str(repo), report, expect_checkout=merge)
    assert report["violations"] == []


def test_f4_shallow_checkout_parent_resolution():
    """Parent identity is read from the commit header, so it works in a
    depth-1 shallow checkout where the parent objects are absent — the
    exact CI environment (actions/checkout fetch-depth:1)."""
    src = _git_merge_repo(pathlib.Path(tempfile.mkdtemp()))
    repo, base, head, merge = src
    shallow = pathlib.Path(tempfile.mkdtemp()) / "shallow"
    subprocess.run(["git", "clone", "--depth", "1", f"file:///{repo.as_posix()}",
                    str(shallow)], check=True, capture_output=True)
    report = rep()
    V.verify_tested_identity(str(shallow), report, expect_checkout=merge,
                             expect_parent1=base, expect_parent2=head)
    assert report["violations"] == []
    assert report["tested_identity"]["parent1"] == base
    assert report["tested_identity"]["parent2"] == head


def test_f4_workflow_anchors_to_event_shas():
    text = CI_YML.read_text(encoding="utf-8")
    # immutable event-SHA anchors in both required backend legs
    assert text.count("tested-identity --repo ..") == 4  # PR + push steps × 2 legs
    assert text.count('--expect-parent1 "${{ github.event.pull_request.base.sha }}"') == 2
    assert text.count('--expect-parent2 "${{ github.event.pull_request.head.sha }}"') == 2
    assert text.count('--base "${{ github.event.pull_request.base.sha }}"') == 2
    assert text.count('git fetch --depth=1 origin "${{ github.event.pull_request.base.sha }}"') == 2
    # FETCH_HEAD-as-tested-base and base_ref-as-inventory-anchor are gone
    assert "FETCH_HEAD" not in text
    # the tested-identity check is a dedicated single-command step so its
    # verifier exit status cannot be masked by later commands in a block
    id_blocks = [b for b in text.split("- name: ") if "tested-identity" in b]
    assert len(id_blocks) == 4
    for b in id_blocks:
        assert "git fetch" not in b and "change-inventory" not in b
    inv_blocks = [b for b in text.split("- name: ") if "verify change-inventory" in b]
    assert len(inv_blocks) == 2
    for b in inv_blocks:
        assert "base_ref" not in b and "--enforce" in b


# ------------------------------------------------------------- G3-1C: H7a/H7b
def _real_manifest():
    return S.strict_json_loads((GOV / "protected_manifest.json").read_text(encoding="utf-8"))


def _file_counts(nodes):
    fc = {}
    for n in nodes:
        fc[S.repo_path_from_nodeid(n)] = fc.get(S.repo_path_from_nodeid(n), 0) + 1
    return fc


def _altered_real_manifest(kind):
    """Production-shaped, fully ratified, self-consistent manifest whose
    membership differs from the ratified set. Derived from the real
    manifest so the ratified-digest anchor is the distinguishing gate."""
    m = _real_manifest()
    nodes = list(m["membership"])
    if kind == "removed":
        nodes = nodes[:-1]
    elif kind == "added":
        nodes = sorted(nodes + ["tests/test_compat_u4.py::test_injected_extra"])
    elif kind == "renamed":
        last = nodes[-1]
        nodes = sorted(nodes[:-1] + [last.split("::")[0] + "::" + last.split("::")[1] + "_renamed"])
    else:  # same-count substitution inside an existing protected file
        last = nodes[-1]
        nodes = sorted(nodes[:-1] + [last.split("::")[0] + "::test_substituted_node"])
    m["membership"] = nodes
    m["file_counts"] = _file_counts(nodes)
    m["baseline"]["total"] = len(nodes)
    m["membership_sha256"] = S.membership_digest(nodes)
    m["ratification"] = {"gate": "self-declared-gate", "authorization": "self-declared",
                         "applies_to_digest": m["membership_sha256"]}
    return m


def _write(tmp_path, name, obj):
    d = tmp_path / name
    d.mkdir()
    p = d / "manifest.json"
    p.write_text(json.dumps(obj, indent=2), encoding="utf-8")
    return str(p)


def test_h7a_dedicated_manifest_policy_steps():
    """H7a: manifest and policy enforcement run as dedicated single-command
    steps in both backend legs — neither verifier's exit status can be
    masked by a later command in the same run block."""
    text = CI_YML.read_text(encoding="utf-8")
    for line in text.splitlines():
        if not line.lstrip().startswith("#"):
            assert "continue-on-error" not in line
    m_blocks = [b for b in text.split("- name: ") if "verify manifest" in b]
    p_blocks = [b for b in text.split("- name: ") if "verify policy" in b]
    assert len(m_blocks) == 2 and len(p_blocks) == 2
    for b in m_blocks:
        assert "verify policy" not in b          # no composite step
        assert b.count("run:") == 1
        assert b.count("python -m governance.verify") == 1
        assert "--require-ratified" in b
    for b in p_blocks:
        assert "verify manifest" not in b
        assert b.count("run:") == 1
        assert b.count("python -m governance.verify") == 1
        assert "--require-ratified" in b
    # the original composite step name is gone
    assert "Governance manifest/policy verification" not in text


def test_h7b_manifest_enforce_digest_anchor(tmp_path):
    """H7b: the standalone manifest command in enforce mode requires the
    exact ratified membership digest — a self-consistent candidate with a
    recomputed digest and self-declared ratification is not sufficient."""
    real = GOV / "protected_manifest.json"
    assert V.main(["manifest", "--manifest", str(real), "--require-ratified"]) == 0
    # self-consistent, fully ratified, but membership != ratified membership
    alt = _write(tmp_path, "alt", _altered_real_manifest("replaced"))
    assert V.main(["manifest", "--manifest", alt, "--require-ratified"]) == 1
    report = rep()
    V.validate_manifest(_altered_real_manifest("replaced"), report,
                        require_ratified=True,
                        expected_digest=S.RATIFIED_MEMBERSHIP_DIGEST)
    assert "MEMBERSHIP_DIGEST_MISMATCH" in codes(report)
    assert "BAD_MEMBERSHIP_DIGEST" not in codes(report)  # self-consistent


def test_h7b_altered_membership_variants_rejected(tmp_path):
    for kind in ("removed", "added", "renamed", "replaced"):
        alt = _write(tmp_path, kind, _altered_real_manifest(kind))
        assert V.main(["manifest", "--manifest", alt, "--require-ratified"]) == 1, kind


def test_h7b_discovery_mode_open_to_candidate(tmp_path):
    """Discovery must not silently become enforcement: a structurally valid
    self-consistent candidate remains discoverable without matching the
    ratified anchor (the anchor applies only with --require-ratified)."""
    cand = _altered_real_manifest("replaced")
    cand["status"] = "candidate"
    cand["ratified"] = False
    cand["ratification"] = None
    assert V.main(["manifest", "--manifest", _write(tmp_path, "c1", cand)]) == 0
    # the ratified production manifest is discoverable too
    real = GOV / "protected_manifest.json"
    assert V.main(["manifest", "--manifest", str(real)]) == 0


def test_h7b_enforce_rejects_altered_manifest_in_evidence_path():
    """Existing evidence enforcement still rejects altered membership: the
    manifest is revalidated with the same ratified anchor downstream."""
    report = rep()
    V.validate_manifest(_altered_real_manifest("replaced"), report,
                        require_ratified=True,
                        expected_digest=S.RATIFIED_MEMBERSHIP_DIGEST)
    assert report["violations"]
    assert "MEMBERSHIP_DIGEST_MISMATCH" in codes(report)


# --------------------------------------------- β3-B4-III: enrollment admission
# Enrollment node identities are derived from the governed .json artifacts —
# the designated literal review surface — so this .py file carries no
# protected-path literal and the enrollment x10 consumer registry (closed,
# in a file outside the III-B boundary) stays untouched.
def _real_policy():
    return S.strict_json_loads((GOV / "disposition_policy.json").read_text(encoding="utf-8"))


_PROD_MANIFEST = S.strict_json_loads(
    (GOV / "protected_manifest.json").read_text(encoding="utf-8"))
ENROLL_PATH = next(p for p in _PROD_MANIFEST["protected_files"] if "_u5d0b4.py" in p)
ENROLL_EXC = sorted(
    e["nodeid"] for e in _real_policy()["approved_exceptions"]
    if S.repo_path_from_nodeid(e["nodeid"]) == ENROLL_PATH)
ENROLL_OTHER = next(
    n for n in _PROD_MANIFEST["membership"]
    if S.repo_path_from_nodeid(n) == ENROLL_PATH and n not in ENROLL_EXC)
ENROLL_NODES = sorted(ENROLL_EXC + [ENROLL_OTHER])


def _enroll_manifest():
    return make_manifest(
        protected_files=[ENROLL_PATH],
        file_counts={ENROLL_PATH: len(ENROLL_NODES)},
        membership=ENROLL_NODES,
        baseline={"total": len(ENROLL_NODES)},
        membership_sha256=S.membership_digest(ENROLL_NODES))


def test_b4iii_enrollment_exceptions_enforced(tmp_path):
    """The three ratified enrollment exceptions approve their exact
    local-only conditional skips — and nothing else."""
    pol = _real_policy()
    skip = ("skipped", S.REASON_CLASS_SYMLINK_PRIVILEGE)
    kw = {"manifest": _enroll_manifest(), "collected": ENROLL_NODES}
    # positive: each ratified node skipping locally with the approved reason
    for exc_node in ENROLL_EXC:
        cases = [(n, skip[0], skip[1]) if n == exc_node else (n, "passed", None)
                 for n in ENROLL_NODES]
        r = run_ev(tmp_path, mode="enforce", policy=pol, expect={"env_key": ENV},
                   cases=cases, **kw)
        assert "UNAPPROVED_DISPOSITION" not in codes(r), exc_node
        assert "APPROVED_DISPOSITION" in obs(r)
    # negative: same reason on an enrollment node with no exception
    cases = [(n, "passed", None) for n in ENROLL_NODES]
    cases[ENROLL_NODES.index(ENROLL_OTHER)] = (ENROLL_OTHER, *skip)
    r = run_ev(tmp_path, mode="enforce", policy=pol, expect={"env_key": ENV},
               cases=cases, **kw)
    assert "UNAPPROVED_DISPOSITION" in codes(r)
    # negative: ratified node skipping in either CI environment
    for ci_env in ("ci-windows-py3.12", "ci-windows-py3.14"):
        cases = [(n, "passed", None) for n in ENROLL_NODES]
        cases[ENROLL_NODES.index(ENROLL_EXC[0])] = (ENROLL_EXC[0], *skip)
        r = run_ev(tmp_path, mode="enforce", policy=pol,
                   asserted={"env_key": ci_env}, expect={"env_key": ci_env},
                   cases=cases, **kw)
        assert "UNAPPROVED_DISPOSITION" in codes(r), ci_env
    # negative: correct node, wrong (reviewed but unapproved) reason class
    cases = [(n, "passed", None) for n in ENROLL_NODES]
    cases[ENROLL_NODES.index(ENROLL_EXC[0])] = (
        ENROLL_EXC[0], "skipped", S.REASON_CLASS_SYMLINKS_NOT_PERMITTED)
    r = run_ev(tmp_path, mode="enforce", policy=pol, expect={"env_key": ENV},
               cases=cases, **kw)
    assert "UNAPPROVED_DISPOSITION" in codes(r)
    # negative: unclassified reason can never approve
    cases = [(n, "passed", None) for n in ENROLL_NODES]
    cases[ENROLL_NODES.index(ENROLL_EXC[0])] = (ENROLL_EXC[0], "skipped", S.UNCLASSIFIED_REASON)
    r = run_ev(tmp_path, mode="enforce", policy=pol, expect={"env_key": ENV},
               cases=cases, **kw)
    assert "UNAPPROVED_DISPOSITION" in codes(r)
    # failure/xfail/xpass are never exception-able on these nodes either
    for disp, reason in (("failed", None), ("xfailed", S.UNCLASSIFIED_REASON),
                         ("xpassed", None), ("xpassed_strict", S.UNCLASSIFIED_REASON)):
        cases = [(n, "passed", None) for n in ENROLL_NODES]
        cases[ENROLL_NODES.index(ENROLL_EXC[0])] = (ENROLL_EXC[0], disp, reason)
        r = run_ev(tmp_path, mode="enforce", policy=pol, expect={"env_key": ENV},
                   cases=cases, **kw)
        assert "UNAPPROVED_DISPOSITION" in codes(r), disp
    # missing execution is not excused by an existing exception
    r = run_ev(tmp_path, mode="enforce", policy=pol, expect={"env_key": ENV},
               cases=[(n, "passed", None) for n in ENROLL_NODES if n != ENROLL_EXC[0]],
               **kw)
    assert "MISSING_EXECUTION" in codes(r)


def test_b4iii_enrollment_change_inventory(tmp_path):
    """The newly protected enrollment path is classified by the existing
    protected-path machinery: source edits are reviewable observations,
    structural operations are enforce violations."""
    assert S.is_protected_repo_path(ENROLL_PATH)
    # ordinary source modification -> PROTECTED_SOURCE_CHANGE (observation only)
    repo = _git_repo(tmp_path, {ENROLL_PATH: "def t():\n    pass\n"})
    (repo / ENROLL_PATH).write_text("def t():\n    pass  # edited\n", encoding="utf-8")
    report = rep()
    V.change_inventory(str(repo), "HEAD", "WORKTREE", report, enforce=True)
    cls = {c["path"]: c["classification"] for c in report["changes"]}
    assert cls[ENROLL_PATH] == "PROTECTED_SOURCE_CHANGE"
    assert "PROTECTED_STRUCTURE_CHANGE" not in codes(report)
    assert "PROTECTED_CHANGE" in obs(report)
    # unauthorized structural removal -> enforce violation
    repo2 = _git_repo(pathlib.Path(tempfile.mkdtemp()), {ENROLL_PATH: "x\n"})
    (repo2 / ENROLL_PATH).unlink()
    subprocess.run(["git", "add", "-A"], cwd=repo2, check=True)
    report = rep()
    V.change_inventory(str(repo2), "HEAD", "WORKTREE", report, enforce=True)
    assert "PROTECTED_STRUCTURE_CHANGE" in codes(report)
    cls = {c["path"]: c["classification"] for c in report["changes"]}
    assert cls[ENROLL_PATH] == "PROTECTED_FILE_REMOVED"
    # existing protected path classification unchanged
    assert S.is_protected_repo_path("backend/tests/test_a7_scheduling.py")


# ------------------------------------------- beta3-C-IV-B: qualification admission
QUAL_PATHS = {
    "tests/test_qualification_c1.py": 43,
    "tests/test_qualification_c2.py": 54,
    "tests/test_qualification_c3.py": 96,
}


def _real_manifest():
    return S.strict_json_loads(
        (GOV / "protected_manifest.json").read_text(encoding="utf-8"))


def _qual_members(manifest):
    return [n for n in manifest["membership"]
            if S.nodeid_path(n) in QUAL_PATHS]


def test_gq1_qualification_membership_admission():
    m = _real_manifest()
    # Each qualification file is a protected file with the ratified count.
    for path, count in QUAL_PATHS.items():
        repo_path = "backend/" + path
        assert repo_path in m["protected_files"]
        assert m["file_counts"][repo_path] == count
    # Hash-keyed inventory agrees independently of manifest literals.
    for path, count in QUAL_PATHS.items():
        assert S.EXPECTED_FILE_HASHES[S.path_hash("backend/" + path)] == count
    # The admitted qualification subset is exactly 193 identities.
    qual = _qual_members(m)
    assert len(qual) == 193
    per_file = {p: sum(1 for n in qual if n.startswith(p + "::"))
                for p in QUAL_PATHS}
    assert per_file == QUAL_PATHS
    # Every pre-admission member is still present: 2190 total, no dupes.
    assert len(m["membership"]) == 2190
    assert len(set(m["membership"])) == 2190
    # Ratified digest pins the exact admitted set, not self-consistency.
    assert m["membership_sha256"] == S.membership_digest(m["membership"])
    assert m["membership_sha256"] == S.RATIFIED_MEMBERSHIP_DIGEST
    # A manifest that silently drops one admitted node fails the anchor.
    tampered = dict(m, membership=[n for n in m["membership"] if n != qual[0]])
    report = rep()
    V.validate_manifest(tampered, report, require_ratified=True,
                        expected_digest=S.RATIFIED_MEMBERSHIP_DIGEST)
    assert "BAD_MEMBERSHIP_DIGEST" in codes(report)
    assert "WRONG_BASELINE_TOTAL" in codes(report)


def test_gq2_qualification_negative_enforcement(tmp_path):
    real = _real_manifest()
    reps = {}
    for path in QUAL_PATHS:
        reps[path] = next(n for n in real["membership"]
                          if S.nodeid_path(n) == path)
    # A qual-scoped manifest: scope paths come from protected_files while
    # membership drives MISSING_PROTECTED — enforcement treats the real
    # qualification nodeids as protected without fx-fixture stand-ins.
    qual_manifest = make_manifest(
        protected_files=sorted("backend/" + p for p in QUAL_PATHS),
        membership=sorted(reps.values()))
    # a) missing C-I member -> MISSING_PROTECTED.
    report = rep()
    V.verify_collection(
        qual_manifest,
        [n for n in qual_manifest["membership"]
         if n != reps["tests/test_qualification_c1.py"]],
        report)
    assert "MISSING_PROTECTED" in codes(report)
    assert any(reps["tests/test_qualification_c1.py"] in v["detail"]
               for v in report["violations"])
    # b) renamed C-II member -> missing original + unauthorized addition.
    report = rep()
    renamed = "tests/test_qualification_c2.py::test_renamed_unauthorized"
    V.verify_collection(
        qual_manifest,
        [n if n != reps["tests/test_qualification_c2.py"] else renamed
         for n in qual_manifest["membership"]],
        report)
    assert {"MISSING_PROTECTED", "UNAUTHORIZED_ADDITION"} <= codes(report)
    # c) unapproved skip/xfail/xpass on one node per family -> violations.
    cases = [(reps["tests/test_qualification_c1.py"], "skipped",
              S.UNCLASSIFIED_REASON),
             (reps["tests/test_qualification_c2.py"], "xfailed",
              S.UNCLASSIFIED_REASON),
             (reps["tests/test_qualification_c3.py"], "xpassed", None)]
    report = run_ev(tmp_path, manifest=qual_manifest, mode="enforce",
                    collected=list(qual_manifest["membership"]),
                    cases=cases, expect={"env_key": ENV})
    unapproved = [v["detail"] for v in report["violations"]
                  if v["code"] == "UNAPPROVED_DISPOSITION"]
    assert len(unapproved) == 3
    for nid in reps.values():
        assert any(nid in d for d in unapproved), nid


# ---------------- OD93: D-PUB-4 workflow expression + contract verification
# Run 49051317057: 26 single-brace '${ github.<ctx> }' occurrences rendered
# empty under pwsh (generic evidence filenames; broken drift --inventory
# path). R2-S136..S141.

_GH_CONTEXTS = {
    "github", "needs", "steps", "runner", "env", "matrix", "secrets",
    "inputs", "vars", "job", "strategy",
}
_GH_FUNCTIONS = {
    "always", "cancelled", "success", "failure", "contains", "format",
    "fromJSON", "hashFiles", "join", "startsWith", "endsWith", "toJSON",
}
_SINGLE_BRACE_CONTEXT = re.compile(
    r"\$\{ (github|env|needs|steps|matrix|runner|secrets|inputs|vars|job|"
    r"strategy)\.")
_EXPR = re.compile(r"\$\{\{\s*([a-zA-Z_]+)")


def test_r2_s136_workflow_expression_syntax():
    """Every GitHub context reference uses ${{ }} interpolation; no
    single-brace context expression may appear anywhere in the workflow
    (pwsh renders '${ github.job }' as an undefined variable = empty)."""
    text = CI_YML.read_text(encoding="utf-8")
    hits = _SINGLE_BRACE_CONTEXT.findall(text)
    assert hits == [], f"malformed single-brace expressions: {hits}"
    # every interpolated expression names a recognized context or function
    for m in _EXPR.finditer(text):
        root = m.group(1)
        assert root in _GH_CONTEXTS or root in _GH_FUNCTIONS, root


def _job_body(text, jname):
    m = re.search(rf"\n  {jname}:\n(.*?)(?=\n  [a-z][a-z0-9_-]*:\n|\Z)",
                  text, re.DOTALL)
    assert m, jname
    return m.group(1)


def _render(s, job_id):
    return (s.replace("${{ github.job }}", job_id)
             .replace("${{ github.run_id }}", "<RUN>")
             .replace("${{ github.run_attempt }}", "<ATTEMPT>"))


def test_r2_s137_rendered_producer_consumer_path_equality():
    """Producer and consumer of every occurrence-bound evidence path must
    interpolate to the SAME filename - emit/write vs read paths paired."""
    text = CI_YML.read_text(encoding="utf-8")
    for jname, job_id in (("backend-312", "backend-312"),
                          ("backend-314", "backend-314")):
        body = _job_body(text, jname)
        emit = re.search(
            r'governance\.environment emit .*--out "([^"]+)"', body).group(1)
        drift = re.search(
            r'evaluate-drift .*--inventory "([^"]+)"', body).group(1)
        assert _render(emit, job_id) == _render(drift, job_id), jname
        req_out = re.search(
            r'emit-requirements .*--out "([^"]+)"', body).group(1)
        req_in = re.search(r'--require-hashes -r "([^"]+)"', body).group(1)
        assert _render(req_out, job_id) == _render(req_in, job_id), jname
        smoke = re.search(r'd4-smoke .*--out "([^"]+)"', body).group(1)
        verdict = re.search(
            r'evaluate-smoke --outcome "([^"]+)"', body).group(1)
        assert _render(smoke, job_id) == _render(verdict, job_id), jname


def test_r2_s138_workflow_output_parent_prerequisites():
    """Every generated evidence destination used by a dep/env step on an
    enforced leg is created by that leg's init step."""
    text = CI_YML.read_text(encoding="utf-8")
    expected = {
        "backend-312": {"dep-run", "env-identity", "dep-resolver",
                        "dep-wheelhouse"},
        "backend-314": {"dep-run", "env-identity", "dep-resolver",
                        "dep-wheelhouse"},
        "package": {"dep-run", "env-identity", "dep-resolver",
                    "dep-wheelhouse", "ref-env-identity"},
    }
    for jname, dirs in expected.items():
        body = _job_body(text, jname)
        init_run = body.split(
            "Initialize dependency evidence workspace (enforce)")[1]
        init_run = init_run.split("run:")[1].split("- name:")[0]
        for d in dirs:
            assert d in init_run, (jname, d)
        # no --out/write into a generated dir may precede the init step
        init_pos = body.index(
            "Initialize dependency evidence workspace (enforce)")
        head = body[:init_pos]
        assert "dep_lock " not in head and "environment emit" not in head


def test_r2_s139_workflow_cli_and_upload_contracts():
    """Every governance/dep_lock subcommand referenced by the workflow is a
    registered CLI command, and every required upload path names a produced
    evidence directory."""
    text = CI_YML.read_text(encoding="utf-8")
    from governance import dep_lock as D
    subs = set(re.findall(r"governance\.dep_lock ([a-z0-9-]+)", text))
    # reconstruct the registry by parsing main()'s add_parser loop source
    src = pathlib.Path(D.__file__).read_text(encoding="utf-8")
    registered = set(re.search(
        r'for name in \(([^)]+)\)', src).group(1).replace('"', " ")
        .replace("'", " ").replace(",", " ").split())
    assert subs <= registered, subs - registered
    # required dep/env/governance uploads must name produced evidence dirs
    for b in text.split("- name: "):
        if "upload-artifact@" in b and (
                "dep-enforcement" in b or "environment-identity" in b
                or "governance-evidence" in b):
            m = re.search(r"path:\s*([^\n]+)", b)
            u = m.group(1).strip() if m else ""
            assert any(u == d or u.startswith(d + "/") for d in (
                "backend/dep-run", "backend/env-identity",
                "backend/ref-env-identity", "backend/governance-evidence")), b


def test_r2_s140_workflow_cross_job_binding():
    """REHP-3-A2 (F-2-591/627/628 correction): the matrix producer no longer
    carries the packaging reference. The backend-312-union job — a non-matrix
    transfer authority — republishes the designated shard-0 env-identity
    observation verbatim as its own declared job output ONLY after complete
    union verification, and the package leg consumes that union output. The
    producer outcome record binds the producer job identity AND the union
    transfer authority."""
    text = CI_YML.read_text(encoding="utf-8")
    union = _job_body(text, "backend-312-union")
    assert "id: refpub" in union
    assert "reference_env_identity_b64" in union
    assert re.search(r"outputs:\s*\n\s*reference_env_identity_b64:", union)
    # the published path is the designated shard-0 record only — no matrix
    # output, no completion-order selection, no shard-1 fallback
    assert "environment-identity-backend-312-shard-0-" in union
    assert "dep-ref-transfer/v1" in union
    assert "matrix.shard == 1" not in union
    b312 = _job_body(text, "backend-312")
    assert "env_identity_b64" not in b312
    assert "id: envid" not in b312
    pkg = _job_body(text, "package")
    assert "needs: [changes, backend-312, backend-312-union]" in pkg
    assert "needs.backend-312-union.outputs.reference_env_identity_b64" in pkg
    assert "needs.backend-312-union.result" in pkg
    assert "dep-ref-producer/v1" in pkg
    assert "needs.backend-312.outputs.env_identity_b64" not in pkg


def test_r2_s141_workflow_applicable_failure_handling():
    """Required evidence uploads fail closed and are retained on failure;
    no enforce step or required upload carries continue-on-error."""
    text = CI_YML.read_text(encoding="utf-8")
    blocks = text.split("- name: ")
    for b in blocks:
        if "(enforce)" in b.split("\n")[0]:
            assert "continue-on-error" not in b
        if "upload-artifact@" in b and (
                "governance-evidence" in b or "dep-enforcement" in b
                or "environment-identity" in b):
            assert "if-no-files-found: error" in b
            assert "if: always() && !cancelled()" in b


# ----------------- REHP-3-A2: union-gated acceptance + explicit shard identity
def test_rehp3a2_union_job_statics():
    """F-2-591/627/628 correction statics: each union job revalidates shard
    env-identity records by content; the 3.12 union is the designated
    shard-0 transfer authority; the 3.14 union has no designated producer;
    matrix jobs self-identify their shard in every emitted record."""
    text = CI_YML.read_text(encoding="utf-8")
    u312 = _job_body(text, "backend-312-union")
    u314 = _job_body(text, "backend-314-union")
    for body in (u312, u314):
        assert "--env-dir shard-env" in body
        assert "--expect-producer-job" in body
        assert "governance.verify partition-evidence" in body
        assert "--mode enforce" in body
        # same applicability guard as the matrix it fans in
        assert ("needs.changes.outputs.backend != 'false'" in body)
        assert "if: always() && !cancelled()" in body
    # only the 3.12 union designates (and transfers) the producer observation
    assert "--designated-shard 0" in u312
    assert "--designated-shard" not in u314
    assert "id: refpub" in u312 and "id: refpub" not in u314
    assert "outputs:" in u312 and "reference_env_identity_b64" in u312
    assert "outputs:" not in u314
    # union verification evidence is retained on all paths
    assert u312.count("union-verification-") >= 1
    assert u314.count("union-verification-") >= 1


def test_rehp3a2_matrix_shard_identity_statics():
    """Every matrix backend job embeds its shard identity in the emitted
    env-identity record and bounds D4 to the designated shard."""
    text = CI_YML.read_text(encoding="utf-8")
    for jname in ("backend-312", "backend-314"):
        body = _job_body(text, jname)
        emit = re.search(
            r'governance\.environment emit ([^\n]+)', body).group(1)
        assert '--shard-index "${{ matrix.shard }}"' in emit
        assert '--shard-count "2"' in emit
        check = re.search(
            r'governance\.environment check ([^\n]+)', body).group(1)
        assert '--expect-shard-index "${{ matrix.shard }}"' in check
        assert '--expect-shard-count "2"' in check
        # D4 designated-execution gating preserved
        assert body.count("if: matrix.shard == 0") == 2
        assert "GOVERNANCE_SHARD_INDEX" in body
        assert "GOVERNANCE_SHARD_COUNT" in body


def test_rehp3a2_package_union_gating_statics():
    """Package qualifies only through the union: producer-outcome enforces
    union success before matrix success (contradictory results fail), the
    materialize/compare steps bind the union output and the designated
    shard expectation, and the src-tauri-only inapplicable path remains."""
    text = CI_YML.read_text(encoding="utf-8")
    pkg = _job_body(text, "package")
    gate = pkg.split("Reference producer outcome (enforce)")[1].split(
        "- name:")[0]
    # union evaluated before matrix; skipped+skipped stays inapplicable
    assert gate.index('if ($u -ne "success")') < gate.index(
        'if ($m -ne "success")')
    assert 'if ($m -eq "skipped" -and $u -eq "skipped")' in gate
    assert "contradictory" in gate
    # a failed/cancelled/timed-out/surprising union always blocks packaging
    assert 'if ($u -ne "success")' in gate
    # consumer binding: union output, designated shard 0/2, producer job
    assert pkg.count(
        "if: needs.backend-312-union.result == 'success'") == 2
    assert "needs.backend-312-union.outputs.reference_env_identity_b64" in pkg
    assert "--expect-shard-index 0 --expect-shard-count 2" in pkg
    assert "--producer-job backend-312" in pkg
    # the matrix job is never the reference source
    assert "needs.backend-312.outputs" not in pkg


def test_rehp3a2_accept_union_gate_statics():
    """Aggregate acceptance depends on both unions and enforces their
    results for applicable occurrences while preserving legitimate
    classifier inapplicability."""
    text = CI_YML.read_text(encoding="utf-8")
    acc = _job_body(text, "governance-accept")
    assert ("needs: [changes, backend-312, backend-312-union, backend-314, "
            "backend-314-union, frontend, tauri-check, package]") in acc
    gate = acc.split("Union results (enforce)")[1].split("- name:")[0]
    assert 'needs.changes.outputs.backend' in gate
    assert '"$u312" != "success"' in gate or "$u312" in gate
    assert "$u314" in gate
    assert '"skipped"' in gate
    assert "exit 1" in gate
    # ordering: union gate precedes the evaluator
    assert acc.index("Union results (enforce)") < acc.index(
        "Aggregate acceptance (enforce)")
    assert "continue-on-error" not in acc
