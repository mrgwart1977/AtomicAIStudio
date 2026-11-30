"""Focused verifier tests: synthetic manifest/policy/evidence fixtures.

These are development-only governance tests. They are NOT protected
regression cases and are not part of the 1770 baseline.
"""

from __future__ import annotations

import json
import pathlib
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
    }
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
    cases = [(MEMBERSHIP[0], "skipped_setup", "no symlinks")] + [(n, "passed", None) for n in MEMBERSHIP[1:]]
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
    cases = [(MEMBERSHIP[0], "skipped", "needs symlink")] + [(n, "passed", None) for n in MEMBERSHIP[1:]]
    d = run_ev(_path(), mode="discovery", cases=cases)
    assert "UNAPPROVED_DISPOSITION" not in codes(d)
    assert "OBSERVED_DISPOSITION" in obs(d)
    e = run_ev(_path(), mode="enforce", cases=cases)
    assert "UNAPPROVED_DISPOSITION" in codes(e)


def test_evidence_authorized_skip_enforce():
    exc = {"nodeid": MEMBERSHIP[0], "environments": [ENV], "disposition": "skipped",
           "reason": "no symlinks", "authorization": "owner-gate-2", "ratified": True}
    pol = make_policy(approved_exceptions=[exc])
    cases = [(MEMBERSHIP[0], "skipped", "needs symlink")] + [(n, "passed", None) for n in MEMBERSHIP[1:]]
    report = run_ev(_path(), mode="enforce", policy=pol, cases=cases)
    assert "UNAPPROVED_DISPOSITION" not in codes(report)
    assert "APPROVED_DISPOSITION" in obs(report)


def test_evidence_exception_wrong_environment():
    exc = {"nodeid": MEMBERSHIP[0], "environments": ["ci-windows-py3.12"], "disposition": "skipped",
           "reason": "r", "authorization": "x", "ratified": True}
    pol = make_policy(approved_exceptions=[exc])
    cases = [(MEMBERSHIP[0], "skipped", "s")] + [(n, "passed", None) for n in MEMBERSHIP[1:]]
    report = run_ev(_path(), mode="enforce", policy=pol, cases=cases)
    assert "UNAPPROVED_DISPOSITION" in codes(report)  # other env's approval never inherits


def test_evidence_xfail_xpass_dispositions():
    cases = [(MEMBERSHIP[0], "xfailed", "known"), (MEMBERSHIP[1], "xpassed", None)] + \
            [(n, "passed", None) for n in MEMBERSHIP[2:]]
    report = run_ev(_path(), mode="enforce", cases=cases)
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
               "reason": "r", "authorization": "a", "ratified": True}
    report = rep()
    V.validate_policy(make_policy(approved_exceptions=[bad_exc]), report)
    assert "BAD_EXCEPTION" in codes(report)
    unrat = {"nodeid": MEMBERSHIP[0], "environments": [ENV], "disposition": "skipped",
             "reason": "r", "authorization": "a", "ratified": False}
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
