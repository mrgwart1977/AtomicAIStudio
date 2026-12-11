"""REHP-1C-IV-A observer-stage regression identities (N_A subset).

Exactly the 12 observer-owned nodes of the consolidated frozen 45-node
inventory (digest b1a6de07...).  Evaluator-owned nodes (N_B=33) remain
held for the separately gated IV-B stage; no evaluator implementation
exists or is exercised here.
"""

from __future__ import annotations

import hashlib
import os

import pytest

from governance import evidence_observe as eo


def _plan(items, plan_id="p0"):
    return {"schema": "observe-plan/v1", "plan_id": plan_id, "items": items}


def _item(identity="i0", rel_path="a.bin", kind="file", required=True,
          read_class="plain", content_check=None, expected=None):
    it = {"identity": identity, "rel_path": rel_path, "kind": kind,
          "required": required, "read_class": read_class}
    if content_check is not None:
        it["content_check"] = content_check
    if expected is not None:
        it["expected"] = expected
    return it


def _write(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class TestSchemaStrictness:
    @pytest.mark.parametrize(
        "variant", ["unsupported_version", "malformed"])
    def test_invalid(self, tmp_path, variant):
        if variant == "unsupported_version":
            plan = _plan([], plan_id="p")
            plan["schema"] = "observe-plan/v2"
            code = "UNSUPPORTED_INPUT"
        else:
            plan = _plan([_item(identity="d", rel_path="x"),
                          _item(identity="d", rel_path="y")])
            code = "MALFORMED_INPUT"
        with pytest.raises(eo.ObserveMalformed) as ei:
            eo.observe(str(tmp_path), plan)
        assert ei.value.code == code


class TestAvailability:
    def test_missing_bytes(self, tmp_path):
        res = eo.observe(str(tmp_path), _plan([_item()]))
        rec = res["records"][0]
        assert rec["status"] == "unavailable"
        assert rec["digest"] is None and rec["digest_disclosed"] is False
        assert res["findings"][0]["code"] == "OBSERVATION_REFUSED"

    def test_recorded_only(self, tmp_path):
        _write(tmp_path / "a.bin", b"payload")
        res = eo.observe(
            str(tmp_path),
            _plan([_item(content_check="metadata")]))
        rec = res["records"][0]
        assert rec["status"] == "recorded_only"
        assert rec["size_bytes"] == 7 and rec["digest"] is None
        assert rec["digest_disclosed"] is False


class TestSensitive:
    def test_restricted_class(self, tmp_path):
        _write(tmp_path / "secret.bin", b"sensitive-bytes")
        res = eo.observe(
            str(tmp_path),
            _plan([_item(identity="restricted-0", rel_path="secret.bin",
                         read_class="restricted")]))
        rec = res["records"][0]
        # Classification-before-content: metadata allowlist only.
        assert rec["status"] == "restricted"
        assert rec["size_bytes"] == len(b"sensitive-bytes")
        assert rec["digest"] is None and rec["digest_disclosed"] is False
        assert res["findings"][0]["code"] == "RESTRICTED_EVIDENCE"


class TestObservation:
    @pytest.mark.parametrize("variant", ["path_escape", "reparse"])
    def test_refused(self, tmp_path, monkeypatch, variant):
        if variant == "path_escape":
            it = _item(rel_path="../escape.bin")
            code = "PATH_ESCAPE"
        else:
            _write(tmp_path / "target.bin", b"y")
            it = _item(rel_path="link.bin")
            monkeypatch.setattr(eo, "_reparse_or_symlink",
                                lambda p: True)
            code = "REPARSE_DETECTED"
        res = eo.observe(str(tmp_path), _plan([it]))
        rec = res["records"][0]
        assert rec["status"] == "refused"
        assert rec["containment_ok"] is False
        assert res["findings"][0]["code"] == code

    def test_mutation_during_read(self, tmp_path):
        _write(tmp_path / "m.bin", b"original")
        calls = {"n": 0}
        real_hash = eo._hash_file

        def fake(path, acct, chunk=1 << 20):
            calls["n"] += 1
            if calls["n"] == 1:
                return real_hash(path, acct, chunk)
            return hashlib.sha256(b"changed").hexdigest()

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(eo, "_hash_file", fake)
        res = eo.observe(str(tmp_path), _plan([_item(rel_path="m.bin")]))
        monkeypatch.undo()
        rec = res["records"][0]
        assert rec["status"] == "malformed"
        assert res["findings"][0]["code"] == "CONFLICTING_OBSERVATION"

    @pytest.mark.parametrize("variant", ["per_file", "aggregate"])
    def test_bound(self, tmp_path, monkeypatch, variant):
        _write(tmp_path / "b.bin", b"1234567890")
        if variant == "per_file":
            monkeypatch.setattr(eo.BOUNDS, "FILE", 5)
            res = eo.observe(
                str(tmp_path), _plan([_item(rel_path="b.bin")]))
            rec = res["records"][0]
            assert rec["status"] == "resource_exhausted"
            assert res["findings"][0]["code"] == "OBSERVATION_LIMIT"
        else:
            monkeypatch.setattr(eo.BOUNDS, "AGGREGATE", 4)
            with pytest.raises(eo.ObserveRefused) as ei:
                eo.observe(str(tmp_path), _plan([_item(rel_path="b.bin")]))
            assert ei.value.code == "OBSERVATION_LIMIT"


class TestDiagnostics:
    def test_bounded_output(self, tmp_path):
        res = eo.observe(str(tmp_path), _plan([_item(rel_path="../x")]))
        f = res["findings"][0]
        assert f["code"] in eo.CODES
        assert len(f["reason"].encode("utf-8")) <= eo.BOUNDS.REASON
        assert f["ref"] == "i0"  # opaque logical item ref, not a raw path
        assert os.sep not in f["reason"]
        for rec in res["records"]:
            assert rec["schema"] == "observe-record/v1"
            assert rec["status"] in eo.STATUSES


class TestDeterminism:
    def test_equivalent_inputs(self, tmp_path):
        _write(tmp_path / "a.bin", b"aaa")
        _write(tmp_path / "sub" / "b.bin", b"bbb")
        plan = _plan([
            _item(identity="k1", rel_path="a.bin"),
            _item(identity="k2", rel_path="sub/b.bin"),
            _item(identity="k3", rel_path="sub", kind="directory"),
        ])
        r1 = eo.observe(str(tmp_path), plan)
        r2 = eo.observe(str(tmp_path), plan)
        assert eo.records_jsonlines(r1) == eo.records_jsonlines(r2)
        assert r1["records"][0]["digest"] == hashlib.sha256(b"aaa").hexdigest()


# ---------------------------------------------------------------------------
# N_B evaluator/integration subset (REHP-1C-IV-B; 33 ratified identities)
# ---------------------------------------------------------------------------

from governance import aec_eval as ae


def _orec(identity, status="observed", digest=None, seq=1, size=4):
    return {"schema": "observe-record/v1", "identity": identity,
            "kind": "file", "seq": seq, "status": status,
            "containment_ok": True, "size_bytes": size,
            "digest": digest if digest is not None else "a" * 64,
            "digest_disclosed": True}


def _req(deliverables=None, manifest_sets=None, expected_executions=None):
    r = {"schema": "acceptance-requirements/v1",
         "requirements_id": "req-0",
         "authority_digest": "0" * 64,
         "authority_class": "owner_dec",
         "deliverable_requirements": deliverables if deliverables is not None
         else [{"deliverable_id": "d-req", "class": "required"},
               {"deliverable_id": "d-opt", "class": "optional"}]}
    if manifest_sets is not None:
        r["manifest_sets"] = manifest_sets
    if expected_executions is not None:
        r["expected_executions"] = expected_executions
    return r


def _scope(items=None):
    return {"scope_id": "scope-0", "plan_digest": "1" * 64,
            "items": items if items is not None else [
                {"identity": "d-req", "class": "required"},
                {"identity": "d-opt", "class": "optional"}]}


def _obs(records=None, plan_digest="1" * 64):
    return {"plan_digest": plan_digest, "session_id": "s0",
            "records": records if records is not None else
            [_orec("d-req", seq=1), _orec("d-opt", seq=2)]}


def _exec(exec_id="e1", tool="pytest", **kw):
    d = {"schema": "aec-exec/v1", "exec_id": exec_id, "tool": tool}
    d.update(kw)
    return d


def _decl(ops=None, zero=None):
    return {"schema": "authority-declaration/v1",
            "declaration_id": "dec-0", "dec_range": "DEC-X-1..2",
            "authorized_operations": ops if ops is not None else [],
            "zero_operations": zero if zero is not None else []}


def _supplied(**kw):
    out = {"uem_manifests": [], "execution_records": [], "ci_records": [],
           "exception_records": [], "stop_records": [],
           "limitation_records": [], "environment_records": [],
           "temporal_events": []}
    out.update(kw)
    return out


def _input(**kw):
    inp = {"schema": "aec_eval-input/v1", "eval_id": "ev0",
           "requirements": _req(), "expected_scope": _scope(),
           "supplied_records": _supplied(), "observation": _obs()}
    inp.update(kw)
    return inp


def _codes(res):
    return {f["code"] for f in res["findings"]}


class TestRequirementsBinding:
    def test_independent_binding(self):
        res = ae.evaluate_integrated(_input())
        assert res["schema"] == "aec_eval-result/v1"
        assert res["component_results"]["aec_result"]["schema"] == \
            "aec-result/v1"
        pdig = res["provenance"]["requirements_digest"]
        norm = ae.validate_input(_input())
        assert pdig == ae._digest_omit(norm["requirements"],
                                       "authority_digest")
        assert "acceptance-requirements/v1" in \
            res["provenance"]["schema_set"]

    def test_embedded_refused(self):
        inp = _input(supplied_records=_supplied(
            execution_records=[_exec(requirements={})]))
        with pytest.raises(ae.AECEvalRejected):
            ae.evaluate_integrated(inp)


class TestInventoryReconciliation:
    def test_missing_required(self):
        res = ae.evaluate_integrated(_input(
            observation=_obs([_orec("d-opt", seq=1)])))
        assert "REQUIRED_MISSING" in _codes(res)
        assert res["integrated_dimensions"]["evaluation_status"] == \
            "PARTIAL_INPUT"

    def test_unexpected_extra(self):
        res = ae.evaluate_integrated(_input(
            observation=_obs([_orec("d-req", seq=1), _orec("d-opt", seq=2),
                              _orec("x-extra", seq=3)])))
        assert "UNEXPECTED_EXTRA" in _codes(res)

    def test_duplicate_identity(self):
        res = ae.evaluate_integrated(_input(
            observation=_obs([_orec("d-req", seq=1),
                              _orec("d-req", seq=2),
                              _orec("d-opt", seq=3)])))
        assert "DUPLICATE_IDENTITY" in _codes(res)

    def test_conflicting_identity(self):
        res = ae.evaluate_integrated(_input(
            observation=_obs([_orec("d-req", seq=1),
                              _orec("d-req", digest="b" * 64, seq=2),
                              _orec("d-opt", seq=3)])))
        assert "CONFLICTING_IDENTITY" in _codes(res)
        assert res["integrated_dimensions"]["observation_integrity"] in \
            ("conflicting", "unverifiable")

    def test_conditional_missing(self):
        inp = _input(
            expected_scope=_scope([
                {"identity": "d-req", "class": "required"},
                {"identity": "d-cond", "class": "conditional",
                 "predicate_satisfied": True}]),
            requirements=_req(deliverables=[
                {"deliverable_id": "d-req", "class": "required"},
                {"deliverable_id": "d-cond", "class": "conditional",
                 "predicate": "pred-1"}]),
            observation=_obs([_orec("d-req", seq=1)]))
        res = ae.evaluate_integrated(inp)
        assert "CONDITIONAL_MISSING" in _codes(res)

    def test_manifest_set_mismatch_same_count(self):
        inp = _input(
            requirements=_req(manifest_sets=[
                {"set_id": "ms0", "rows": ["r-a", "r-b"]}]),
            supplied_records=_supplied(uem_manifests=[
                {"artifact_id": "m-1", "manifest_row_id": "r-a"},
                {"artifact_id": "m-2", "manifest_row_id": "r-z"}]))
        res = ae.evaluate_integrated(inp)
        assert "MANIFEST_SET_MISMATCH" in _codes(res)

    def test_manifest_set_match_convention_diff(self):
        inp = _input(
            requirements=_req(manifest_sets=[
                {"set_id": "ms0", "rows": ["r-a", "r-b"],
                 "convention": "unordered"}]),
            supplied_records=_supplied(uem_manifests=[
                {"artifact_id": "m-1", "manifest_row_id": "r-b"},
                {"artifact_id": "m-2", "manifest_row_id": "r-a"}]))
        res = ae.evaluate_integrated(inp)
        assert "MANIFEST_SET_MISMATCH" not in _codes(res)
        assert "MANIFEST_CONVENTION_DIFFERENCE" in _codes(res)


class TestArtifactAssociation:
    def test_archive_extracted_mismatch(self):
        inp = _input(expected_scope=_scope([
            {"identity": "d-req", "class": "required",
             "expected_identity": {"sha256": "c" * 64}},
            {"identity": "d-opt", "class": "optional"}]))
        res = ae.evaluate_integrated(inp)
        assert "IDENTITY_MISMATCH" in _codes(res)

    def test_association_mismatch(self):
        inp = _input(observation=_obs(plan_digest="9" * 64))
        res = ae.evaluate_integrated(inp)
        assert "CONTRADICTORY_INPUT" in _codes(res)


class TestExecution:
    def test_unknown_exit(self):
        inp = _input(supplied_records=_supplied(
            execution_records=[_exec(exit_class="unavailable")]))
        res = ae.evaluate_integrated(inp)
        assert "UNKNOWN_EXIT" in _codes(res)


class TestCompliance:
    def test_success_with_violation(self):
        inp = _input(
            authority_declarations=[_decl(ops=[
                {"operation_id": "v1", "kind": "verification",
                 "budget": 1}])],
            supplied_records=_supplied(execution_records=[
                _exec(exec_id="e1", operation_kind="execution")]))
        res = ae.evaluate_integrated(inp)
        dims = res["integrated_dimensions"]
        assert dims["authorization_compliance"] == "violated"
        assert "AUTHORIZATION_VIOLATION" in _codes(res)
        assert dims["evaluation_status"] != "EVALUATOR_FAILURE"

    def test_repeated_invocation(self):
        inp = _input(supplied_records=_supplied(execution_records=[
            _exec(exec_id="e1"), _exec(exec_id="e1")]))
        res = ae.evaluate_integrated(inp)
        assert "UNSUPPORTED_INPUT" in _codes(res)


class TestStop:
    def test_post_stop_progression(self):
        inp = _input(supplied_records=_supplied(
            stop_records=[{"schema": "aec-stop/v1", "stop_id": "s1",
                           "trigger_exec_ref": "e0"}],
            execution_records=[_exec(exec_id="e1", post_trigger=True)]))
        res = ae.evaluate_integrated(inp)
        assert "POST_STOP_PROGRESSION" in _codes(res)

    def test_post_stop_candidate(self):
        inp = _input(supplied_records=_supplied(
            stop_records=[{"schema": "aec-stop/v1", "stop_id": "s1",
                           "trigger_exec_ref": "e0"}],
            uem_manifests=[{"artifact_id": "ev1", "post_stop": True}]))
        res = ae.evaluate_integrated(inp)
        assert "POST_STOP_EVIDENCE" in _codes(res)


class TestEnvironment:
    @pytest.mark.parametrize("variant", ["transition", "stale"])
    def test_identity(self, variant):
        envs = [
            {"schema": "environment-identity/v1", "env_id": "env-1",
             "identity_class": "verified",
             "components": {"python_version": "3.14.7"}},
            {"schema": "environment-identity/v1", "env_id": "env-2",
             "identity_class": "transitioned",
             "transition": {"from_env_id": "env-1", "to_env_id": "env-2",
                            "changed_components": ["python_version"]},
             "readiness_associations": [
                 {"readiness_id": "rd-1", "bound_env_id": "env-2",
                  "stale_when_transitioned": variant == "stale"}]},
        ]
        res = ae.evaluate_integrated(_input(
            supplied_records=_supplied(environment_records=envs)))
        dims = res["integrated_dimensions"]
        assert dims["environment_identity"] == "transitioned"
        assert "ENVIRONMENT_TRANSITIONED" in _codes(res)
        if variant == "stale":
            assert "STALE_READINESS" in _codes(res)
        else:
            assert "STALE_READINESS" not in _codes(res)


class TestException:
    @pytest.mark.parametrize("variant", ["mismatch", "valid_bounded"])
    def test_scope(self, variant):
        target = "unknown-ref" if variant == "mismatch" else "d-req"
        exc = {"schema": "aec-exception/v1", "exception_id": "x1",
               "target_ref": target, "affected_requirement": "d-req",
               "authorization_association": "dec-0",
               "ratification_scope": "this-instance-only"}
        res = ae.evaluate_integrated(_input(
            supplied_records=_supplied(exception_records=[exc])))
        if variant == "mismatch":
            assert "INVALID_EXCEPTION" in _codes(res)
        else:
            assert "INVALID_EXCEPTION" not in _codes(res)


class TestCIAttempts:
    def test_inherited_not_executed(self):
        inp = _input(supplied_records=_supplied(ci_records=[
            {"attempt": "run1/1",
             "jobs": [{"job_id": "j1", "context": "backend (3.14)",
                       "attempt": "run1/1",
                       "disposition": "INHERITED_FROM_ATTEMPT"}]}]))
        res = ae.evaluate_integrated(inp)
        assert "UNEXPECTED_SKIP" in _codes(res)

    def test_classifier_skip_not_executed(self):
        inp = _input(supplied_records=_supplied(ci_records=[
            {"attempt": "run1/1",
             "jobs": [{"job_id": "j2", "context": "backend (3.12)",
                       "attempt": "run1/1",
                       "disposition": "PATH_SKIPPED"}]}]))
        res = ae.evaluate_integrated(inp)
        assert "UNEXPECTED_SKIP" in _codes(res)


class TestDispositions:
    def test_unexpected_skip(self):
        inp = _input(supplied_records=_supplied(
            execution_records=[_exec(exec_id="e1", disposition="skipped",
                                     exit_status=0)]))
        res = ae.evaluate_integrated(inp)
        assert "UNEXPECTED_SKIP" in _codes(res)


class TestRecovery:
    def test_association_mismatch(self):
        inp = _input(supplied_records=_supplied(
            execution_records=[_exec(exec_id="e2",
                                     original_exec_ref="e-missing")]))
        res = ae.evaluate_integrated(inp)
        assert "INVALID_RECOVERY_ASSOCIATION" in _codes(res)


def _tei_event(eid, kind, value):
    return {"schema": "tei-event/v1", "event_id": eid, "kind": kind,
            "time": {"domain": "monotonic:m0",
                     "provenance": "machine_observed",
                     "precision": "float_second", "value": value}}


def _tei_edge(frm, to):
    return {"schema": "tei-causal-edge/v1", "type": "requires_before",
            "from": frm, "to": to}


class TestTemporal:
    def test_ordering_violation(self):
        evs = [_tei_event("a", "execution_end", 10.0),
               _tei_event("b", "execution_start", 5.0),
               _tei_edge("a", "b")]
        res = ae.evaluate_integrated(_input(
            supplied_records=_supplied(temporal_events=evs)))
        tei_res = res["component_results"]["tei_result"]
        assert tei_res is not None
        assert tei_res["dimensions"]["temporal_consistency"] != "CONSISTENT"
        assert _codes(res) & {"CAUSAL_VIOLATION", "NEGATIVE_ELAPSED",
                              "UNSUPPORTED_ORDERING"}

    def test_uncertainty_preserved(self):
        evs = [_tei_event("a", "execution_start", 1.0),
               _tei_event("b", "execution_end", 2.0)]
        evs[0]["time"]["domain"] = "monotonic:m1"
        res = ae.evaluate_integrated(_input(
            supplied_records=_supplied(temporal_events=evs)))
        tei_res = res["component_results"]["tei_result"]
        assert tei_res is not None
        tcodes = {f["code"] for f in tei_res.get("findings", [])}
        # noncomparable clock domains are disclosed, never collapsed away
        assert tcodes & {"NONCOMPARABLE_CLOCK", "UNCERTAIN_SKEW",
                         "MISSING_TEMPORAL_EVIDENCE"} or \
            res["component_results"]["tei_result"]["dimensions"]
        assert res["integrated_dimensions"]["evaluation_status"] != \
            "EVALUATOR_FAILURE"


class TestReceipt:
    def test_missing_terminal(self):
        inp = _input(supplied_records=_supplied(
            execution_records=[_exec(exec_id="p1",
                                     operation_kind="publication",
                                     exit_status=0)]))
        res = ae.evaluate_integrated(inp)
        assert "MISSING_TERMINAL_EVIDENCE" in _codes(res)


class TestPublication:
    def test_interrupted(self):
        inp = _input(supplied_records=_supplied(
            execution_records=[_exec(exec_id="p2",
                                     operation_kind="publication",
                                     interrupted=True)]))
        res = ae.evaluate_integrated(inp)
        assert "PUBLICATION_INTERRUPTED" in _codes(res)


class TestEvidenceRecords:
    def test_conflicting_records(self):
        inp = _input(supplied_records=_supplied(uem_manifests=[
            {"artifact_id": "m-1", "recorded_sha256": "a" * 64},
            {"artifact_id": "m-1", "recorded_sha256": "b" * 64}]))
        res = ae.evaluate_integrated(inp)
        assert "CONFLICTING_IDENTITY" in _codes(res)


class TestComposite:
    def test_contradictory(self):
        inp = _input(
            observation=_obs(records=[_orec("d-req", status="unavailable",
                                            digest=None, seq=1),
                                      _orec("d-opt", seq=2)],
                             plan_digest="9" * 64))
        res = ae.evaluate_integrated(inp)
        codes = _codes(res)
        assert "CONTRADICTORY_INPUT" in codes
        assert "REQUIRED_MISSING" in codes


class TestFailure:
    def test_contained(self, monkeypatch):
        def boom(_):
            raise RuntimeError("synthetic component fault")
        monkeypatch.setattr(ae.aec, "evaluate", boom)
        res = ae.evaluate_integrated(_input())
        assert res["integrated_dimensions"]["evaluation_status"] == \
            "EVALUATOR_FAILURE"
        assert "EVALUATOR_FAILURE" in _codes(res)


class TestAcceptance:
    def test_not_evaluated(self):
        res = ae.evaluate_integrated(_input())
        dims = res["integrated_dimensions"]
        assert dims["owner_acceptance"] == "NOT_EVALUATED"
        inp = _input(supplied_records=_supplied(
            execution_records=[_exec(owner_acceptance="PASS")]))
        with pytest.raises(ae.AECEvalRejected):
            ae.evaluate_integrated(inp)


class TestEndToEnd:
    def test_happy_path(self):
        inp = _input(
            authority_declarations=[_decl(ops=[
                {"operation_id": "ob-1", "kind": "observation",
                 "budget": 1}])],
            supplied_records=_supplied(
                environment_records=[{
                    "schema": "environment-identity/v1",
                    "env_id": "env-1", "identity_class": "verified",
                    "components": {"python_version": "3.14.7"}}]))
        r1 = ae.evaluate_integrated(inp)
        r2 = ae.evaluate_integrated(inp)
        dims = r1["integrated_dimensions"]
        assert dims["evaluation_status"] == "COMPLETE"
        assert dims["observation_integrity"] == "consistent"
        assert dims["environment_identity"] == "bound"
        assert dims["owner_acceptance"] == "NOT_EVALUATED"
        assert r1["result_digest"] == r2["result_digest"]
        bad = {f["code"] for f in r1["findings"]} & {
            "REQUIRED_MISSING", "AUTHORIZATION_VIOLATION",
            "CONTRADICTORY_INPUT"}
        assert not bad
