"""REHP-1E integrated foundation verification — acceptance inventory.

Maps the sealed OD77 scenario inventory IV-S01..IV-S22 onto the proposed
REQ-1E-01..REQ-1E-10 requirements.  All fixtures are synthetic; no
production execution, no network, no process containment is exercised
or claimed.
"""

import hashlib
import os

import pytest

from governance import aec_eval, uem
from governance import evidence_observe as eo
from governance import integrated_verify as iv

C = "c" * 40
T = "1" * 40
SHA_A = hashlib.sha256(b"alpha").hexdigest()
SHA_B = hashlib.sha256(b"beta").hexdigest()
ZERO64 = "0" * 64


# -- synthetic fixture builders --------------------------------------------


def _write_tree(root):
    """Create a synthetic evidence tree under root."""
    (root / "a.bin").write_bytes(b"alpha")
    sub = root / "sub"
    sub.mkdir()
    (sub / "b.bin").write_bytes(b"beta")


def _plan(root_entries=("a.bin", "sub/b.bin"), plan_id="p-1e"):
    items = []
    for i, rel in enumerate(root_entries, start=1):
        items.append({
            "identity": f"d-{i}",
            "rel_path": rel,
            "kind": "file",
            "required": True,
            "read_class": "plain",
            "content_check": "full",
            "expected": {
                "sha256": SHA_A if rel == "a.bin" else SHA_B,
                "size_bytes": 5 if rel == "a.bin" else 4,
            },
        })
    return {"schema": "observe-plan/v1", "plan_id": plan_id, "items": items}


def _plan_digest(plan):
    return eo.plan_digest(plan)


def _scope(plan, items=None):
    return {
        "scope_id": "scope-1e",
        "plan_digest": _plan_digest(plan),
        "items": items if items is not None else [
            {"identity": "d-1", "class": "required",
             "expected_identity": {"sha256": SHA_A, "bytes": 5}},
            {"identity": "d-2", "class": "required",
             "expected_identity": {"sha256": SHA_B, "bytes": 4}},
        ],
    }


def _req():
    return {
        "schema": "acceptance-requirements/v1",
        "requirements_id": "req-1e",
        "authority_digest": ZERO64,
        "authority_class": "owner_dec",
        "deliverable_requirements": [
            {"deliverable_id": "d-1", "class": "required"},
            {"deliverable_id": "d-2", "class": "required"},
        ],
    }


def _env_record(**kw):
    # environment-identity/v1 (IV contract): binding detail is carried
    # inside the free-form `components` section; the outer field set is
    # closed by the ratified evaluator contract.
    rec = {
        "schema": "environment-identity/v1",
        "env_id": "env-1",
        "identity_class": "verified",
        "components": {
            "env_key": "ci-backend-314",
            "commit": C, "tree": T,
            "ci_run_id": "48935595173", "ci_attempt": "1",
            "ci_job": "backend-314",
            "interpreter": {"implementation": "cpython",
                            "version": "3.14.3"},
            "resolved_inventory_sha256": "f" * 64,
        },
        "readiness_associations": [],
    }
    rec.update(kw)
    return rec


def _exec(exec_id="e-1", **kw):
    d = {"schema": "aec-exec/v1", "exec_id": exec_id, "tool": "pytest",
         "exit_status": 0, "exit_class": "observed",
         "authorization_ref": "auth-1", "authorization_digest": ZERO64,
         "terminal_evidence_ref": "ev-t1", "attempt_ref": "48935595173"}
    d.update(kw)
    return d


def _supplied(**kw):
    out = {
        "uem_manifests": [], "execution_records": [_exec()],
        "ci_records": [{"run": "48935595173", "attempt": "1",
                        "jobs": [{"job_id": "backend-314",
                                  "context": "backend-314",
                                  "attempt": "1",
                                  "disposition": "EXECUTED_SUCCESS",
                                  "required": True}]}],
        "exception_records": [], "stop_records": [],
        "limitation_records": [],
        "environment_records": [_env_record()],
        "temporal_events": [],
    }
    out.update(kw)
    return out


def _bindings(**kw):
    b = {
        "commit": C, "tree": T, "run": "48935595173", "attempt": "1",
        "job": "backend-314", "env_key": "ci-backend-314",
        "inventory_identity": "f" * 64,
        "evidence_schema": ["environment-identity/v1", "aec-exec/v1"],
    }
    b.update(kw)
    return b


def _input(tmp_path, **kw):
    plan = _plan()
    inp = {
        "schema": "integrated-verify-input/v1",
        "verify_id": "iv-0",
        "occurrence": {"exec_ref": "e-1",
                       "commit": C, "tree": T,
                       "ci": {"run": "48935595173", "attempt": "1",
                              "job": "backend-314"}},
        "requirements": _req(),
        "expected_scope": _scope(plan),
        "supplied_records": _supplied(),
        "expected_bindings": _bindings(),
        "observation": {"root": str(tmp_path), "plan": plan,
                        "session_id": "obs-1"},
    }
    inp.update(kw)
    return inp


def _codes(res):
    return {f["code"] for f in res["findings"]}


# -- IV-S01/02/03/04: positive paths ---------------------------------------


class TestValidIntegratedVerification:
    def test_happy_path_pass(self, tmp_path):
        _write_tree(tmp_path)
        res = iv.verify_integrated(_input(tmp_path))
        assert res["schema"] == "integrated-verify-result/v1"
        assert res["verdict"] == "PASS"
        assert res["evaluation_status"] == "COMPLETE"
        assert res["findings"] == []
        assert res["owner_acceptance"] == "NOT_EVALUATED"
        b = res["component_results"]["binding_report"]
        for dim in ("commit", "tree", "run", "attempt", "job",
                    "env_key", "inventory_identity", "evidence_schema"):
            assert b[dim]["state"] == "verified", dim

    def test_component_composition(self, tmp_path):
        _write_tree(tmp_path)
        inp = _input(tmp_path)
        inp["supplied_records"]["temporal_events"] = [
            {"event_id": "ev-1", "kind": "recorded", "seq": 1}]
        res = iv.verify_integrated(inp)
        assert res["component_results"]["aec_eval_result"] is not None
        assert res["component_results"]["observation_result"] is not None
        cr = res["component_results"]["aec_eval_result"]
        assert "coverage_disclosure" in cr
        assert res["component_results"]["observation_result"][
            "coverage"]["observed"] == 2

    def test_execution_binding_consistency(self, tmp_path):
        _write_tree(tmp_path)
        res = iv.verify_integrated(_input(tmp_path))
        b = res["component_results"]["binding_report"]
        assert b["commit"]["state"] == "verified"
        assert b["run"]["state"] == "verified"
        classes = {v["class"] for v in b["commit"]["values"]}
        assert "expected" in classes and "observed" in classes \
            and "asserted" in classes

    def test_environment_binding_consistency(self, tmp_path):
        _write_tree(tmp_path)
        res = iv.verify_integrated(_input(tmp_path))
        b = res["component_results"]["binding_report"]
        assert b["env_key"]["state"] == "verified"
        assert b["inventory_identity"]["state"] == "verified"


# -- IV-S05..13: negative mandatory/inconclusive coverage --------------------


class TestMandatoryEvidence:
    def test_missing_mandatory_evidence(self, tmp_path):
        _write_tree(tmp_path)
        plan = _plan(("a.bin", "sub/b.bin", "missing.bin"))
        inp = _input(tmp_path)
        inp["observation"]["plan"] = plan
        scope = _scope(plan)
        scope["items"].append({"identity": "d-3", "class": "required"})
        inp["expected_scope"] = scope
        res = iv.verify_integrated(inp)
        assert res["verdict"] != "PASS"
        assert "REQUIRED_MISSING" in _codes(res) or \
            res["verdict"] == "INCONCLUSIVE"

    def test_malformed_evidence_refused(self, tmp_path):
        inp = _input(tmp_path)
        inp["observation"]["plan"] = {"schema": "observe-plan/v2"}
        with pytest.raises(iv.IVRejected):
            iv.verify_integrated(inp)

    def test_malformed_supplied_record_rejected(self, tmp_path):
        inp = _input(tmp_path, observation=None)
        inp["supplied_records"]["execution_records"] = ["not-a-dict"]
        with pytest.raises(iv.IVRejected):
            iv.verify_integrated(inp)

    def test_embedded_requirement_definition_rejected(self, tmp_path):
        inp = _input(tmp_path, observation=None)
        inp["supplied_records"]["execution_records"] = [
            _exec(owner_acceptance="PASS")]
        with pytest.raises(iv.IVRejected):
            iv.verify_integrated(inp)


class TestIntegrityAndBindings:
    def test_digest_mismatch(self, tmp_path):
        _write_tree(tmp_path)
        (tmp_path / "a.bin").write_bytes(b"tampered")
        res = iv.verify_integrated(_input(tmp_path))
        assert res["verdict"] != "PASS"

    def test_incomplete_collection(self, tmp_path):
        _write_tree(tmp_path)
        plan = _plan(("a.bin",))
        inp = _input(tmp_path)
        inp["observation"]["plan"] = plan
        inp["expected_scope"] = _scope(plan, items=[
            {"identity": "d-1", "class": "required",
             "expected_identity": {"sha256": SHA_A, "bytes": 5}},
            {"identity": "d-2", "class": "required"},
        ])
        res = iv.verify_integrated(inp)
        assert res["verdict"] != "PASS"

    def test_policy_mismatch(self, tmp_path):
        _write_tree(tmp_path)
        inp = _input(tmp_path, expected_bindings=_bindings(
            policy_digest="1" * 64))
        inp["supplied_records"]["execution_records"][0]["policy_digest"] = \
            "2" * 64
        res = iv.verify_integrated(inp)
        assert res["verdict"] == "FAIL"
        assert "BINDING_MISMATCH" in _codes(res)

    def test_binding_mismatch(self, tmp_path):
        _write_tree(tmp_path)
        inp = _input(tmp_path, expected_bindings=_bindings(
            commit="d" * 40))
        res = iv.verify_integrated(inp)
        assert res["verdict"] == "FAIL"
        assert "BINDING_MISMATCH" in _codes(res)

    def test_required_binding_unverified(self, tmp_path):
        _write_tree(tmp_path)
        inp = _input(tmp_path, required_bindings=["custody_manifest_sha256"],
                     expected_bindings=_bindings(
                         custody_manifest_sha256="e" * 64))
        res = iv.verify_integrated(inp)
        assert res["verdict"] == "INCONCLUSIVE"
        assert "REQUIRED_BINDING_UNVERIFIED" in _codes(res)

    def test_cross_record_binding_conflict(self, tmp_path):
        _write_tree(tmp_path)
        inp = _input(tmp_path)
        inp["supplied_records"]["ci_records"] = [
            {"run": "999", "attempt": "1",
             "jobs": [{"job_id": "backend-314"}]}]
        res = iv.verify_integrated(inp)
        assert res["verdict"] == "FAIL"


class TestFailureAndUnknownStates:
    def test_component_failure_contained(self, tmp_path, monkeypatch):
        _write_tree(tmp_path)

        def boom(_):
            raise RuntimeError("synthetic component failure")

        monkeypatch.setattr(iv.aec_eval, "evaluate_integrated", boom)
        res = iv.verify_integrated(_input(tmp_path))
        assert res["verdict"] == "REFUSED"
        assert "EVALUATOR_FAILURE" in _codes(res)

    def test_observation_refusal_contained(self, tmp_path):
        inp = _input(tmp_path, observation={
            "root": str(tmp_path / "nonexistent"),
            "plan": _plan(), "session_id": "obs-1"})
        res = iv.verify_integrated(inp)
        assert res["verdict"] == "REFUSED"

    def test_cancellation_not_success(self, tmp_path):
        inp = _input(tmp_path, observation=None)
        inp["supplied_records"]["ci_records"] = [
            {"run": "48935595173", "attempt": "1",
             "jobs": [{"job_id": "backend-314", "context": "backend-314",
                       "attempt": "1", "disposition": "CANCELLED"}]}]
        res = iv.verify_integrated(inp)
        assert res["verdict"] == "FAIL"
        assert "UNEXPECTED_SKIP" in _codes(res)

    def test_unknown_exit_state(self, tmp_path):
        inp = _input(tmp_path, observation=None)
        inp["supplied_records"]["execution_records"] = [
            _exec(exit_status=None, exit_class="unavailable")]
        res = iv.verify_integrated(inp)
        assert res["verdict"] in ("INCONCLUSIVE", "FAIL")
        assert res["verdict"] != "PASS"

    def test_nonapplicability_in_scope(self, tmp_path):
        _write_tree(tmp_path)
        plan = _plan()
        inp = _input(tmp_path)
        scope = _scope(plan)
        scope["items"].append({"identity": "d-cond", "class": "conditional",
                               "predicate_satisfied": False})
        inp["expected_scope"] = scope
        res = iv.verify_integrated(inp)
        # declared-n/a conditional stays outside required coverage
        assert res["verdict"] != "REFUSED"
        assert "CONDITIONAL_MISSING" not in _codes(res)

    def test_conflicting_results_inconclusive(self, tmp_path):
        inp = _input(tmp_path, observation=None)
        inp["supplied_records"]["environment_records"] = [
            _env_record(env_id="env-a", identity_class="observed"),
            _env_record(env_id="env-b", identity_class="asserted",
                        env_key="other-key"),
        ]
        res = iv.verify_integrated(inp)
        assert res["verdict"] != "PASS"


class TestDeterminismAndPublication:
    def test_deterministic_semantic_result(self, tmp_path):
        _write_tree(tmp_path)
        r1 = iv.verify_integrated(_input(tmp_path))
        r2 = iv.verify_integrated(_input(tmp_path))
        assert iv.S.canonical_json_bytes(r1) == iv.S.canonical_json_bytes(r2)
        assert r1["result_digest"] == r2["result_digest"]

    def test_create_only_publication(self, tmp_path):
        _write_tree(tmp_path)
        pubdir = tmp_path / "out"
        pubdir.mkdir()
        inp = _input(tmp_path)
        inp["publish"] = {"dest_dir": str(pubdir),
                          "filename": "verdict.json"}
        res = iv.run(inp)
        out = res["publication_outcome"]
        assert out["status"] == "published"
        expected = dict(res)
        expected.pop("publication_outcome")
        assert (pubdir / "verdict.json").read_bytes() == \
            iv.result_bytes(expected)

    def test_publication_collision(self, tmp_path):
        _write_tree(tmp_path)
        pubdir = tmp_path / "out"
        pubdir.mkdir()
        inp = _input(tmp_path)
        inp["publish"] = {"dest_dir": str(pubdir),
                          "filename": "verdict.json"}
        iv.run(dict(inp))
        res2 = iv.run(dict(inp))
        assert res2["publication_outcome"]["status"] == "conflict"

    def test_publication_failure_separate(self, tmp_path):
        _write_tree(tmp_path)
        inp = _input(tmp_path)
        inp["publish"] = {"dest_dir": str(tmp_path / "no-such-dir"),
                          "filename": "v.json"}
        res = iv.run(inp)
        assert res["publication_outcome"]["status"] != "published"
        assert res["verdict"] == "PASS"  # eval verdict reported separately

    def test_owner_acceptance_separation(self, tmp_path):
        _write_tree(tmp_path)
        res = iv.verify_integrated(_input(tmp_path))
        assert res["owner_acceptance"] == "NOT_EVALUATED"
        assert res["component_results"]["aec_eval_result"][
            "integrated_dimensions"]["owner_acceptance"] == "NOT_EVALUATED"


class TestSyntheticBoundaryAndCompatibility:
    def test_synthetic_restrictions_no_process_import(self):
        src_path = os.path.join(os.path.dirname(iv.__file__),
                                "integrated_verify.py")
        with open(src_path, encoding="utf-8") as fh:
            src = fh.read()
        for banned in ("subprocess", "os.system", "multiprocessing",
                       "socket", "requests"):
            assert banned not in src

    def test_no_ratified_contract_drift(self):
        assert aec_eval.INPUT_SCHEMA == "aec_eval-input/v1"
        assert aec_eval.RESULT_SCHEMA == "aec_eval-result/v1"
        assert eo.PLAN_SCHEMA == "observe-plan/v1"
        assert eo.RECORD_SCHEMA == "observe-record/v1"
        assert iv.INPUT_SCHEMA == "integrated-verify-input/v1"
        assert iv.RESULT_SCHEMA == "integrated-verify-result/v1"

    def test_dual_digest_recipes(self):
        ids = ["tests/a.py::b", "tests/a.py::a", "tests/z.py::x"]
        assert iv.canonical_set_sha256(ids) == hashlib.sha256(
            "\n".join(sorted(ids)).encode("utf-8")).hexdigest()
        assert iv.collection_order_sha256(ids) == hashlib.sha256(
            "\n".join(ids).encode("utf-8")).hexdigest()
        assert iv.canonical_set_sha256(ids) != \
            iv.collection_order_sha256(ids)

    def test_collection_duplicate_rejected(self):
        with pytest.raises(iv.IVRejected):
            iv.canonical_set_sha256(["a", "a"])

    def test_uem_manifest_digest_binding(self, tmp_path):
        _write_tree(tmp_path)
        manifest = {
            "schema": "unified-evidence-manifest/v1", "manifest_id": "m-1",
            "artifacts": [{
                "schema": "uem-artifact/v1",
                "logical_id": "art-1",
                "classification": {
                    "byte_availability": "complete",
                    "origin": "execution",
                    "representation": "summary",
                    "identity_verification": "byte_verified",
                    "disposition_provenance": "actual_observed",
                    "sensitivity": "public_safe",
                    "lifecycle": "finalized",
                },
                "content": {"sha256": SHA_A, "size_bytes": 5},
                "occurrence": {"exec_ref": "e-1"},
                "locator": {"root_class": "evidence-root",
                            "path": "a.bin"},
            }],
        }
        md = uem.manifest_digest(manifest)
        inp = _input(tmp_path)
        inp["supplied_records"]["uem_manifests"] = [dict(manifest)]
        inp["expected_bindings"]["manifest_digest"] = md
        res = iv.verify_integrated(inp)
        assert res["component_results"]["binding_report"][
            "manifest_digest"]["state"] == "verified"


class TestCollectionSectionBinding:
    """REHP-2-HA2: collection-input coverage through the actual entry
    point — the historically absent path that left F-2-396 latent."""

    def test_collection_nodeids_and_digests_accepted(self, tmp_path):
        _write_tree(tmp_path)
        inp = _input(tmp_path)
        ids = [f"tests/x.py::n{i}" for i in range(4)]
        inp["collection"] = {
            "nodeids": ids,
            "canonical_set_sha256": iv.canonical_set_sha256(ids),
            "collection_order_sha256": iv.collection_order_sha256(ids),
        }
        inp["expected_bindings"]["collection_identity"] = \
            iv.canonical_set_sha256(ids)
        res = iv.verify_integrated(inp)
        report = res["component_results"]["binding_report"]
        assert report["collection_identity"]["state"] == "verified"
        assert not any(f["refs"] == ["collection.collection_order_sha256"]
                       for f in res["findings"])

    def test_collection_wrong_order_digest_fails(self, tmp_path):
        _write_tree(tmp_path)
        inp = _input(tmp_path)
        ids = [f"tests/x.py::n{i}" for i in range(4)]
        inp["collection"] = {"nodeids": ids,
                             "collection_order_sha256": "0" * 64}
        res = iv.verify_integrated(inp)
        assert res["verdict"] == "FAIL"
        assert any(f["code"] == "BINDING_MISMATCH"
                   and f["refs"] == ["collection.collection_order_sha256"]
                   for f in res["findings"])

    def test_collection_order_without_nodeids_unverifiable(self, tmp_path):
        _write_tree(tmp_path)
        inp = _input(tmp_path)
        ids = ["tests/x.py::a", "tests/x.py::b"]
        inp["collection"] = {
            "collection_order_sha256": iv.collection_order_sha256(ids)}
        res = iv.verify_integrated(inp)
        assert res["verdict"] != "PASS"
        assert any(f["code"] == "UNSUPPORTED_INPUT"
                   and f["refs"] == ["collection.collection_order_sha256"]
                   for f in res["findings"])

    def test_collection_nodeids_only_derives_set_identity(self, tmp_path):
        _write_tree(tmp_path)
        inp = _input(tmp_path)
        ids = ["tests/x.py::a", "tests/x.py::b"]
        inp["collection"] = {"nodeids": ids}
        res = iv.verify_integrated(inp)
        assert res["component_results"]["binding_report"][
            "collection_identity"]["state"] == "unverified"

    def test_collection_non_object_rejected(self, tmp_path):
        inp = _input(tmp_path)
        inp["collection"] = "not-an-object"
        with pytest.raises(iv.IVRejected):
            iv.verify_integrated(inp)

    def test_collection_malformed_digest_rejected(self, tmp_path):
        inp = _input(tmp_path)
        inp["collection"] = {"collection_order_sha256": "not-hex"}
        with pytest.raises(iv.IVRejected):
            iv.verify_integrated(inp)

    def test_collection_duplicate_nodeids_rejected(self, tmp_path):
        inp = _input(tmp_path)
        inp["collection"] = {"nodeids": ["tests/x.py::a",
                                       "tests/x.py::a"]}
        with pytest.raises(iv.IVRejected):
            iv.verify_integrated(inp)

    def test_collection_unknown_field_rejected(self, tmp_path):
        inp = _input(tmp_path)
        inp["collection"] = {"surprise": "x"}
        with pytest.raises(iv.IVRejected):
            iv.verify_integrated(inp)

    def test_unknown_expected_binding_dimension_rejected(self, tmp_path):
        inp = _input(tmp_path)
        inp["expected_bindings"]["collection_order_sha256"] = "0" * 64
        with pytest.raises(iv.IVRejected):
            iv.verify_integrated(inp)

    def test_unknown_required_binding_dimension_rejected(self, tmp_path):
        inp = _input(tmp_path)
        inp["required_bindings"] = ["collection_order_sha256"]
        with pytest.raises(iv.IVRejected):
            iv.verify_integrated(inp)

    def test_no_collection_input_unaffected(self, tmp_path):
        _write_tree(tmp_path)
        inp = _input(tmp_path)
        res = iv.verify_integrated(inp)
        assert res["component_results"]["binding_report"][
            "collection_identity"]["state"] == "not_supplied"
