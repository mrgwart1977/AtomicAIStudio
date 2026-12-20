"""REHP-1C-III AEC completeness evaluator regressions (Tier-2, 53 nodes).

Pure deterministic evaluation over synthetic supplied records. Historical
incidents are represented as synthetic fixtures only — no replay of actual
executions, no real evidence, no filesystem, subprocess, network or clock
access. Identities match the predeclared rehp1c3 pre-source inventory.
"""

from __future__ import annotations

import hashlib
import inspect

import pytest

from governance import aec

_AUTH = "authz-1"
_AUTH_DIGEST = hashlib.sha256(b"owner-authorization-1").hexdigest()
_OTHER_DIGEST = hashlib.sha256(b"other-authority").hexdigest()
_COMMIT = "309b25cb7808c613726931366121c270dc5b7f7c"
_D1 = hashlib.sha256(b"artifact-a1").hexdigest()
_D2 = hashlib.sha256(b"artifact-a2").hexdigest()


def _d(did, cls="required", **kw):
    d = {"schema": aec.DELIVERABLE_SCHEMA, "deliverable_id": did,
         "class": cls}
    d.update(kw)
    return d


def _req(deliverables=None, **kw):
    r = {"schema": aec.REQ_SCHEMA, "authority_id": _AUTH,
         "authority_digest": _AUTH_DIGEST,
         "deliverables": deliverables if deliverables is not None
         else [_d("d1")]}
    r.update(kw)
    return r


def _art(aid, **kw):
    a = {"schema": aec.ARTIFACT_SCHEMA, "artifact_id": aid,
         "path": f"evidence/{aid}.json",
         "recorded_sha256": _D1, "recorded_size_bytes": 100,
         "measured_sha256": _D1, "measured_size_bytes": 100,
         "source_ref": _COMMIT}
    a.update(kw)
    return a


def _evidence(coverage=None, artifacts=None, **kw):
    e = {"artifacts": artifacts if artifacts is not None else [_art("a1")],
         "deliverable_coverage": coverage
         if coverage is not None else {"d1": ["a1"]}}
    e.update(kw)
    return e


def _ex(eid, tool="verify", **kw):
    e = {"schema": aec.EXEC_SCHEMA, "exec_id": eid, "tool": tool,
         "input_identity": "sha256:input1", "exit_status": 0,
         "exit_class": "observed", "authorization_ref": _AUTH,
         "authorization_digest": _AUTH_DIGEST,
         "attempt_ref": "at1", "terminal_evidence_ref": f"term-{eid}"}
    e.update(kw)
    return e


def _job(jid, attempt="at1", disposition="EXECUTED_SUCCESS", **kw):
    j = {"job_id": jid, "context": jid.split("-")[0], "attempt": attempt,
         "disposition": disposition, "canonical_ref": f"ev-{jid}"}
    j.update(kw)
    return j


def _ci(jobs, attempts=None, **kw):
    c = {"schema": aec.CI_SCHEMA,
         "attempts": attempts if attempts is not None else ["at1"],
         "jobs": jobs}
    c.update(kw)
    return c


def _vin(iid, exec_ref, **kw):
    v = {"schema": aec.VINPUT_SCHEMA, "input_id": iid, "exec_ref": exec_ref}
    v.update(kw)
    return v


def _exc(xid, target, **kw):
    x = {"schema": aec.EXCEPTION_SCHEMA, "exception_id": xid,
         "target_ref": target, "affected_requirement": "AEC-R6",
         "authorization_association": "owner-ratified-DEC-x",
         "ratification_scope": "this-instance-only"}
    x.update(kw)
    return x


def _stop(sid, trigger, covered=()):
    return {"schema": aec.STOP_SCHEMA, "stop_id": sid,
            "trigger_exec_ref": trigger, "covered_after": list(covered)}


def _lim(lid, cls, rep, preserved=True):
    return {"schema": aec.LIMITATION_SCHEMA, "limitation_id": lid,
            "class": cls, "represented_class": rep, "preserved": preserved}


def _inp(req=None, ev=None, **kw):
    i = {"schema": aec.INPUT_SCHEMA, "eval_id": "eval-1",
         "requirements": req if req is not None else _req(),
         "evidence": ev if ev is not None else _evidence()}
    i.update(kw)
    return i


def _codes(result):
    return [f["code"] for f in result["findings"]]


def _dims(result):
    return result["dimensions"]


def _happy():
    return _inp(
        req=_req(expected_execution_identities=["e1"],
                 invocation_budgets={"verify": 1},
                 checkpoint={"commit": _COMMIT}),
        executions=[_ex("e1")],
        ci=_ci([_job("backend-314")]))


# ---------------------------------------------------------------------------
def test_a01_complete_evaluation_all_satisfied():
    r = aec.evaluate(_happy())
    d = _dims(r)
    assert r["schema"] == aec.RESULT_SCHEMA
    assert d["evaluation_status"] == "COMPLETE"
    assert d["requirement_coverage"] == "ALL_SATISFIED"
    assert d["artifact_identity_association"] == "ALL_VERIFIED"
    assert d["execution_authorization_compliance"] == "COMPLIANT"
    assert d["technical_result"] == "REPRESENTED_SUCCESS"
    assert d["mandatory_stop_compliance"] == "COMPLIANT"
    assert d["historical_limitations"] == "PRESERVED"
    assert d["owner_acceptance"] == "NOT_EVALUATED"
    assert r["findings"] == []
    assert r["coverage_disclosure"]["evaluated"] == ["d1"]


def test_a02_determinism_byte_identical():
    r1 = aec.evaluate(_happy())
    r2 = aec.evaluate(_happy())
    assert aec.canonical_bytes(r1) == aec.canonical_bytes(r2)
    assert r1["result_digest"] == r2["result_digest"]


def test_a03_shared_artifact_multiple_deliverables_valid():
    inp = _inp(
        req=_req([_d("d1"), _d("d2")]),
        ev=_evidence(coverage={"d1": ["a1"], "d2": ["a1"]},
                     artifacts=[_art("a1", reuse_association=True)]))
    r = aec.evaluate(inp)
    assert "UNSUPPORTED_REUSE" not in _codes(r)
    assert _dims(r)["requirement_coverage"] == "ALL_SATISFIED"


def test_a04_authorized_cross_attempt_legitimate():
    inp = _inp(
        ci=_ci([_job("backend-314", attempt="at2",
                     inherited_from="at1",
                     claimed_executed_in_attempt="at1")],
               attempts=["at1", "at2"]))
    r = aec.evaluate(inp)
    assert "INHERITED_MISREPRESENTED" not in _codes(r)
    assert "CROSS_ATTEMPT_AGGREGATION" not in _codes(r)


def test_a05_owner_admissibility_preserves_violation():
    inp = _inp(
        req=_req(expected_execution_identities=["e1"],
                 invocation_budgets={"verify": 2}),
        executions=[
            _ex("e1"),
            _ex("e2", deviation_class="unauthorized",
                incident_associations=["rehp1b-j1"])],
        exceptions=[_exc("x1", "e2")])
    r = aec.evaluate(inp)
    codes = _codes(r)
    assert "UNAUTHORIZED_EXECUTION" in codes      # deviation preserved
    assert "NONCOMPLIANT_RATIFIED" in codes       # ratified = association
    assert "ASSOCIATED_RECURRENCE" in codes       # R23
    d = _dims(r)
    assert d["execution_authorization_compliance"] == "UNAUTHORIZED_EXECUTION"
    assert d["owner_admissibility"] == "REPRESENTED"
    assert d["owner_acceptance"] == "NOT_EVALUATED"


def test_a06_missing_required_deliverable():
    inp = _inp(req=_req([_d("d1"), _d("d2")]))
    r = aec.evaluate(inp)
    assert any(f["code"] == "REQUIRED_MISSING" and f["refs"] == ["d2"]
               for f in r["findings"])
    assert _dims(r)["requirement_coverage"] == "REQUIRED_MISSING"


def test_a07_duplicate_logical_identity_detected():
    inp = _inp(ev=_evidence(coverage={"d1": ["a1", "a1"]}))
    r = aec.evaluate(inp)
    assert "DUPLICATE_DELIVERABLE" in _codes(r)


def test_a08_unsupported_artifact_reuse_flagged():
    inp = _inp(
        req=_req([_d("d1"), _d("d2")]),
        ev=_evidence(coverage={"d1": ["a1"], "d2": ["a1"]}))
    r = aec.evaluate(inp)
    assert "UNSUPPORTED_REUSE" in _codes(r)


def test_a09_incorrect_source_association():
    inp = _inp(
        req=_req(checkpoint={"commit": _COMMIT}),
        ev=_evidence(artifacts=[_art("a1", source_ref="deadbeef" * 8)]))
    r = aec.evaluate(inp)
    assert "SOURCE_MISMATCH" in _codes(r)
    assert _dims(r)["source_association"] == "MISMATCH"


def test_a10_missing_failed_attempt_evidence():
    inp = _inp(ci=_ci([_job("backend-314", disposition="EXECUTED_FAILURE",
                            canonical_ref=None)]))
    r = aec.evaluate(inp)
    assert "MISSING_CANONICAL_EVIDENCE" in _codes(r)
    assert _dims(r)["technical_result"] == "REPRESENTED_FAILURE"


def test_a11_conditional_requirement_missing():
    inp = _inp(req=_req([_d("d1"),
                         _d("d2", "conditional", predicate_satisfied=True,
                            applicability_authority="authz-1")]))
    r = aec.evaluate(inp)
    assert any(f["code"] == "CONDITIONAL_MISSING" and f["refs"] == ["d2"]
               for f in r["findings"])


def test_a12_unsupported_not_applicable_disposition():
    inp = _inp(req=_req([_d("d1"),
                         _d("d2", "conditional", predicate_satisfied=False)]))
    r = aec.evaluate(inp)
    assert "UNSUPPORTED_NOT_APPLICABLE" in _codes(r)
    assert _dims(r)["applicability"] == "UNSUPPORTED_NOT_APPLICABLE"


def test_a13_conditional_non_applicability_justified_valid():
    inp = _inp(req=_req([_d("d1"),
                         _d("d2", "conditional", predicate_satisfied=False,
                            applicability_authority="authz-1")]))
    r = aec.evaluate(inp)
    assert "UNSUPPORTED_NOT_APPLICABLE" not in _codes(r)
    assert _dims(r)["applicability"] == "SATISFIED"
    assert r["coverage_disclosure"]["inapplicable"] == ["d2"]


def test_a14_missing_invocation_evidence():
    inp = _inp(req=_req(expected_execution_identities=["e1", "e2"]),
               executions=[_ex("e1")])
    r = aec.evaluate(inp)
    assert any(f["code"] == "MISSING_INVOCATION_EVIDENCE"
               and f["refs"] == ["e2"] for f in r["findings"])


def test_a15_unauthorized_additional_invocation():
    inp = _inp(req=_req(expected_execution_identities=["e1"]),
               executions=[_ex("e1"), _ex("e2", tool="pytest")])
    r = aec.evaluate(inp)
    assert any(f["code"] == "UNAUTHORIZED_EXECUTION" and f["refs"] == ["e2"]
               for f in r["findings"])
    assert _dims(r)["execution_authorization_compliance"] == \
        "UNAUTHORIZED_EXECUTION"


def test_a16_incorrect_semantic_input_scope():
    inp = _inp(
        req=_req(expected_execution_identities=["e1"],
                 expected_scope="protected_membership"),
        executions=[_ex("e1")],
        verification_inputs=[
            _vin("vin1", "e1", declared_scope="full_collection")])
    r = aec.evaluate(inp)
    assert "INPUT_SCOPE_MISMATCH" in _codes(r)


def test_a17_full_collection_substituted_for_protected():
    inp = _inp(
        req=_req(expected_execution_identities=["e1"],
                 expected_scope="protected_membership"),
        ev=_evidence(observed_collection=["t::a", "t::b", "t::c"],
                     expected_membership=["t::a", "t::b"]),
        executions=[_ex("e1")],
        verification_inputs=[
            _vin("vin1", "e1", declared_scope="full_collection",
                 derivation="observed_evidence",
                 observed_source_ref="col1", identity_set_ref="set1")])
    r = aec.evaluate(inp)
    assert "INPUT_SCOPE_MISMATCH" in _codes(r)


def test_a18_expected_membership_substituted_for_observed():
    inp = _inp(
        req=_req(expected_execution_identities=["e1"]),
        executions=[_ex("e1")],
        verification_inputs=[
            _vin("vin1", "e1", derivation="expected_membership",
                 declared_scope="protected_membership")])
    r = aec.evaluate(inp)
    assert "DERIVATION_UNSUPPORTED" in _codes(r)


def test_a19_unauthorized_corrected_input_repetition():
    # J1-shape: failed wrong-input run then corrected-input success — both
    # invocations count against budget 1; input error does not replenish.
    inp = _inp(
        req=_req(expected_execution_identities=["e1", "e2"],
                 invocation_budgets={"verify": 1}),
        executions=[
            _ex("e1", input_identity="sha256:wrong", exit_status=1),
            _ex("e2", input_identity="sha256:fixed", exit_status=0)])
    r = aec.evaluate(inp)
    assert "BUDGET_DEVIATION" in _codes(r)
    assert _dims(r)["technical_result"] == "REPRESENTED_FAILURE"


def test_a20_later_success_preserves_violation():
    inp = _inp(
        req=_req(expected_execution_identities=["e1"],
                 invocation_budgets={"verify": 2}),
        executions=[_ex("e1"), _ex("e2")])
    r = aec.evaluate(inp)
    assert "UNAUTHORIZED_EXECUTION" in _codes(r)
    assert _dims(r)["technical_result"] == "REPRESENTED_SUCCESS"


def test_a21_wrapper_success_child_exit_unavailable():
    inp = _inp(
        req=_req(expected_execution_identities=["wrap1", "child1"]),
        executions=[
            _ex("wrap1", tool="bash", child_exec_ref="child1"),
            _ex("child1", tool="pytest", exit_status=None,
                exit_class="masked")])
    r = aec.evaluate(inp)
    assert any(f["code"] == "MISSING_EXIT_STATUS" and f["refs"] == ["child1"]
               for f in r["findings"])
    assert _dims(r)["execution_authorization_compliance"] == \
        "MISSING_EXIT_STATUS"


def test_a22_unknown_actual_process_exit():
    inp = _inp(req=_req(expected_execution_identities=["e1"]),
               executions=[_ex("e1", exit_status=None,
                               exit_class="unavailable")])
    r = aec.evaluate(inp)
    assert "MISSING_EXIT_STATUS" in _codes(r)


def test_a23_execution_after_mandatory_stop():
    inp = _inp(
        req=_req(expected_execution_identities=["e1", "e2"]),
        executions=[_ex("e1", exit_status=1),
                    _ex("e2", post_trigger=True)],
        stop_records=[_stop("s1", "e1", covered=["e2"])])
    r = aec.evaluate(inp)
    assert "POST_STOP_EXECUTION" in _codes(r)
    assert _dims(r)["mandatory_stop_compliance"] == "POST_STOP_EXECUTION"


def test_a24_missing_recovery_authorization():
    inp = _inp(
        req=_req(expected_execution_identities=["e1"]),
        executions=[_ex("e1")],
        recovery=[{"recovery_id": "rec1", "original_exec_ref": "e1"}])
    r = aec.evaluate(inp)
    assert "MISSING_RECOVERY_AUTHORIZATION" in _codes(r)
    assert _dims(r)["recovery_association"] == "MISSING_AUTHORIZATION"


def test_a25_invalid_recovery_association():
    inp = _inp(
        req=_req(expected_execution_identities=["e1"]),
        executions=[_ex("e1")],
        recovery=[{"recovery_id": "rec1", "original_exec_ref": "ghost",
                   "authorization_ref": "authz-2"}])
    r = aec.evaluate(inp)
    assert "INVALID_RECOVERY_ASSOCIATION" in _codes(r)
    assert _dims(r)["recovery_association"] == "INVALID_ASSOCIATION"


def test_a26_missing_authorization_identity():
    inp = _inp(req=_req(expected_execution_identities=["e1"]),
               executions=[_ex("e1", authorization_ref=None,
                               authorization_digest=None)])
    r = aec.evaluate(inp)
    assert any(f["code"] == "DANGLING_REFERENCE" and f["refs"] == ["e1"]
               for f in r["findings"])


def test_a27_incorrect_authorization_association():
    inp = _inp(req=_req(expected_execution_identities=["e1"]),
               executions=[_ex("e1", authorization_ref="other",
                               authorization_digest=_OTHER_DIGEST)])
    r = aec.evaluate(inp)
    assert "AUTHORIZATION_MISMATCH" in _codes(r)


def test_a28_unsupported_cross_attempt_aggregation():
    inp = _inp(ci=_ci([_job("backend-314",
                            aggregated_from_attempts=["at9"])],
                      attempts=["at1"]))
    r = aec.evaluate(inp)
    assert "CROSS_ATTEMPT_AGGREGATION" in _codes(r)


def test_a29_inherited_context_misrepresented():
    inp = _inp(ci=_ci([_job("backend-314", attempt="at2",
                            inherited_from="at1",
                            claimed_executed_in_attempt="at2")],
                      attempts=["at1", "at2"]))
    r = aec.evaluate(inp)
    assert "INHERITED_MISREPRESENTED" in _codes(r)
    assert _dims(r)["temporal_integrity"] == "UNSUPPORTED_ORDERING"


def test_a30_parent_mismatch_equivalent_tree():
    tree = "de862b26fef5caaa8e6df8786bc824bf0b56b29f"
    inp = _inp(ci=_ci([_job("backend-314")],
                      candidate={"parent": "wrongparent",
                                 "expected_parent": _COMMIT,
                                 "tree": tree, "expected_tree": tree}))
    r = aec.evaluate(inp)
    assert "PARENT_MISMATCH" in _codes(r)


def test_a31_cancelled_attempt_missing_canonical():
    inp = _inp(ci=_ci([_job("backend-314", disposition="CANCELLED",
                            canonical_ref=None)]))
    r = aec.evaluate(inp)
    assert "MISSING_CANONICAL_EVIDENCE" in _codes(r)


def test_a32_limitation_escalation_detected():
    inp = _inp(limitations=[_lim("lim1", "unknown", "verified")])
    r = aec.evaluate(inp)
    assert "LIMITATION_ESCALATION" in _codes(r)
    assert _dims(r)["historical_limitations"] == "ESCALATION_DETECTED"


def test_a33_simulated_presented_as_actual():
    inp = _inp(ev=_evidence(artifacts=[
        _art("a1", origin="simulated", represented_as_actual=True)]))
    r = aec.evaluate(inp)
    assert "SIMULATED_AS_ACTUAL" in _codes(r)


def test_a34_recorded_only_identity_no_byte_verification():
    inp = _inp(
        req=_req([_d("d1", requires_byte_verification=True)]),
        ev=_evidence(artifacts=[_art("a1", measured_sha256=None,
                                   measured_size_bytes=None,
                                   byte_availability="recorded_identity_only")]))
    r = aec.evaluate(inp)
    codes = _codes(r)
    assert "IDENTITY_ONLY" in codes
    assert "BYTE_VERIFICATION_UNSATISFIED" in codes
    assert _dims(r)["artifact_identity_association"] == "UNVERIFIABLE"


def test_a35_digest_mismatch_detected():
    inp = _inp(ev=_evidence(artifacts=[_art("a1", measured_sha256=_D2)]))
    r = aec.evaluate(inp)
    assert "INTEGRITY_MISMATCH" in _codes(r)
    assert _dims(r)["artifact_identity_association"] == "MISMATCH"


def test_a36_size_mismatch_detected():
    inp = _inp(ev=_evidence(artifacts=[_art("a1", measured_size_bytes=999)]))
    r = aec.evaluate(inp)
    assert "INTEGRITY_MISMATCH" in _codes(r)


def test_a37_dangling_reference_detected():
    inp = _inp(ev=_evidence(coverage={"d1": ["ghost"]}))
    r = aec.evaluate(inp)
    assert "DANGLING_REFERENCE" in _codes(r)
    assert _dims(r)["source_association"] == "DANGLING_REFERENCE"


def test_a38_circular_or_self_acceptance_rejected():
    # Evidence must never carry its own requirement definitions or an
    # acceptance outcome (R1/R12/R24/R30; h20/n16/n17).
    with pytest.raises(aec.AECRejected):
        aec.evaluate(_inp(ev=_evidence(requirements_embedded={"x": 1})))
    with pytest.raises(aec.AECRejected):
        aec.evaluate(_inp(ev=_evidence(acceptance_field="ACCEPTED")))


def test_a39_missing_mandatory_prerequisite():
    inp = _inp(req=_req(acceptance_prerequisites=[
        {"prereq_id": "p1", "satisfied": False}]))
    r = aec.evaluate(inp)
    assert "MISSING_PREREQUISITE" in _codes(r)
    assert _dims(r)["acceptance_prerequisites"] == "MISSING_PREREQUISITE"


def test_a40_technical_success_with_authorization_noncompliance():
    inp = _inp(
        req=_req(expected_execution_identities=["e1"]),
        executions=[_ex("e1"), _ex("e2")])
    r = aec.evaluate(inp)
    d = _dims(r)
    assert d["technical_result"] == "REPRESENTED_SUCCESS"
    assert d["execution_authorization_compliance"] == \
        "UNAUTHORIZED_EXECUTION"


def test_a41_contradictory_dispositions_rejected():
    inp = _inp(req=_req(expected_execution_identities=["e1"]),
               executions=[_ex("e1", exit_status=0,
                               exit_class="unavailable")])
    r = aec.evaluate(inp)
    assert "CONTRADICTORY_DISPOSITIONS" in _codes(r)


def test_a42_resource_exhaustion_fails_closed(monkeypatch):
    inp = _inp(req=_req([_d("d1"), _d("d2"), _d("d3")]))
    monkeypatch.setitem(aec.BOUNDS, "findings", 1)
    r = aec.evaluate(inp)
    assert _dims(r)["evaluation_status"] == "REFUSED"
    assert "LIMIT_EXCEEDED" in _codes(r)
    monkeypatch.setitem(aec.BOUNDS, "deliverables", 1)
    with pytest.raises(aec.AECRejected):
        aec.evaluate(inp)


def test_a43_malformed_invalid_input_types_refused():
    with pytest.raises(aec.AECRejected):
        aec.evaluate("not-an-object")
    with pytest.raises(aec.AECRejected):
        aec.evaluate({"schema": "aec-input/v9", "eval_id": "x",
                      "requirements": {}, "evidence": {}})
    bad_del = _d("d1"); bad_del["bogus"] = 1
    with pytest.raises(aec.AECRejected):
        aec.evaluate(_inp(req=_req([bad_del])))
    with pytest.raises(aec.AECRejected):
        aec.evaluate(_inp(req=_req(),
                          executions=[_ex("e1", exit_class="half-seen")]))
    with pytest.raises(aec.AECRejected):
        aec.evaluate(_inp(req=_req(deliverables="notalist")))


def test_a44_unsupported_observation_claim_inventory_incomplete():
    inp = _inp(ev=_evidence(inventory_observation="incomplete"))
    r = aec.evaluate(inp)
    assert "INVENTORY_INCOMPLETE" in _codes(r)
    d = _dims(r)
    assert d["invocation_inventory"] == "INCOMPLETE"
    assert d["evaluation_status"] == "PARTIAL_INPUT"
    inp2 = _inp(ev=_evidence(inventory_observation="unobservable"))
    r2 = aec.evaluate(inp2)
    assert _dims(r2)["invocation_inventory"] == "UNOBSERVABLE"
    assert r2["coverage_disclosure"]["unobservable"] == \
        ["invocation_inventory"]


def test_a45_sensitive_disclosure_rejected():
    for cls in ("sensitive_raw_embedded", "low_entropy_digest"):
        inp = _inp(ev=_evidence(artifacts=[_art("a1", sensitivity=cls)]))
        r = aec.evaluate(inp)
        assert "SENSITIVE_DISCLOSURE" in _codes(r)


def test_a46_simultaneous_findings_deterministic_order():
    inp = _inp(
        req=_req([_d("d1"), _d("d2"), _d("d3", "optional")],
                 expected_execution_identities=["e1"]),
        ev=_evidence(coverage={"d1": ["a1"]}),
        executions=[_ex("e2")])
    r = aec.evaluate(inp)
    codes = _codes(r)
    assert codes == sorted(codes, key=lambda c: (
        aec.FINDING_RANKS[c], c))
    # favorable findings never suppress deficiencies: deficiency present
    assert "REQUIRED_MISSING" in codes
    assert "UNAUTHORIZED_EXECUTION" in codes
    # rank order: violation-class before gap-class
    assert codes.index("UNAUTHORIZED_EXECUTION") < \
        codes.index("REQUIRED_MISSING")


def test_a47_production_consumer_isolation():
    src = inspect.getsource(aec)
    for tok in ("import os", "import subprocess", "import socket",
                "import datetime", "import time", "import urllib",
                "open(", "system(", "Popen", "requests."):
        assert tok not in src
    assert aec.evaluate.__module__ == "governance.aec"


def test_a48_partial_output_classified():
    inp = _inp(
        req=_req([_d("d1", requires_byte_verification=True)]),
        ev=_evidence(artifacts=[_art("a1", byte_availability="partial")]))
    r = aec.evaluate(inp)
    codes = _codes(r)
    assert "IDENTITY_ONLY" in codes
    assert "BYTE_VERIFICATION_UNSATISFIED" in codes


def test_a49_stale_checkpoint_snapshot_flagged():
    inp = _inp(
        req=_req(checkpoint={"commit": _COMMIT, "label": "main"}),
        ev=_evidence(artifacts=[_art("a1", source_ref=_COMMIT)]))
    r = aec.evaluate(inp)
    assert "STALE_CHECKPOINT" in _codes(r)


def test_a50_required_context_skip_not_executed():
    inp = _inp(ci=_ci([_job("backend-314", disposition="PATH_SKIPPED",
                            required=True)]))
    r = aec.evaluate(inp)
    assert "REQUIRED_CONTEXT_NOT_EXECUTED" in _codes(r)
    # docs-only condition legitimizes the same disposition
    inp2 = _inp(req=_req(docs_only_claim=True),
                ci=_ci([_job("backend-314", disposition="PATH_SKIPPED",
                             required=True)]))
    assert "REQUIRED_CONTEXT_NOT_EXECUTED" not in _codes(aec.evaluate(inp2))


def test_a51_exception_wrong_target():
    # exception associated with a non-deviation target -> UNCERTAIN, not
    # silently accepted (h18)
    inp = _inp(
        req=_req(expected_execution_identities=["e1"]),
        executions=[_ex("e1", deviation_class="none")],
        exceptions=[_exc("x1", "e1")])
    r = aec.evaluate(inp)
    assert "UNCERTAIN_ASSOCIATION" in _codes(r)


def test_a52_wrong_ci_attempt_and_job_association():
    inp = _inp(ci=_ci([_job("backend-314", attempt="at2")],
                      attempts=["at1"]))
    r = aec.evaluate(inp)
    assert "WRONG_ATTEMPT_JOB" in _codes(r)
    assert _dims(r)["source_association"] == "UNRESOLVED"


def test_a53_invalid_exception_record():
    # scope-broadening record refused at intake; malformed record refused
    bad = _exc("x1", "e1"); bad["ratification_scope"] = "all-future-stages"
    inp = _inp(
        req=_req(expected_execution_identities=["e1"]),
        executions=[_ex("e1", deviation_class="unauthorized")],
        exceptions=[bad])
    with pytest.raises(aec.AECRejected):
        aec.evaluate(inp)
    bad2 = _exc("x2", "e1"); bad2["bogus_field"] = 1
    with pytest.raises(aec.AECRejected):
        aec.evaluate(_inp(exceptions=[bad2]))
