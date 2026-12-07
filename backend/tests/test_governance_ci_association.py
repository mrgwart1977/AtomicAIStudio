"""REHP-1B-H3-II governed CI-association regression: recovery bindings,
submission-marker linearization, outcomes, inherited eligibility,
artifact occurrences, bounded late associations, durable capacity
obligations. Tier-2 synthetic fixtures only — no real external dispatch.
"""

from __future__ import annotations

import os
import sys
import threading
import time

import pytest

from governance import budget_ledger, ci_association as ci
from governance import ecg_spec, lineage, publication


def _root(tmp_path):
    root = tmp_path / "evidence"
    root.mkdir(exist_ok=True)
    return os.path.realpath(str(root))


def _cwd(tmp_path):
    d = tmp_path / "cwd"
    d.mkdir(exist_ok=True)
    return str(d)


def _v2spec(tmp_path, exec_id="exec-1", root_id="lin-ci", auth="auth-ci", **over):
    s = {
        "schema": "ecg-spec/v2",
        "authorization_id": auth,
        "evidence_root": _root(tmp_path),
        "executable": sys.executable,
        "argv": ["-c", "pass"],
        "cwd": _cwd(tmp_path),
        "exec_id": exec_id,
        "env": {"SystemRoot": os.environ.get("SystemRoot", r"C:\Windows")},
        "budget": 5,
        "timeout_seconds": 30,
        "lineage": {"root_id": root_id},
    }
    s.update(over)
    return s


def _setup(tmp_path, root_id="lin-ci", auth="auth-ci"):
    """init root + child binding + namespace; return (ns_id, digest)."""
    v = ecg_spec.validate_authorization(
        _v2spec(tmp_path, root_id=root_id, auth=auth)
    )
    root = _root(tmp_path)
    lineage.init_root(root, root_id, auth, v["digest"])
    ns_dir = budget_ledger.namespace_dir(root, auth, v["digest"])
    ns_id = os.path.basename(ns_dir)
    lineage.register_child(root, root_id, ns_id, auth, v["digest"])
    budget_ledger.init_namespace(root, auth, v["digest"], budget=5)
    return ns_id, v["digest"]


def _spec(ns_id, digest, binding_id="ci-1", auth="auth-ci", root_id="lin-ci",
          **over):
    s = {
        "binding_id": binding_id,
        "authorization_id": auth,
        "authorization_digest": digest,
        "allowance_id": "allowance-1",
        "source": {"run_id": "111", "attempt": 1},
        "target": {
            "repository": "mrgwart1977/AtomicAIStudio",
            "workflow": "ci.yml",
            "job_name": "backend",
            "tested_commit": "a" * 40,
            "tested_tree": "b" * 40,
        },
        "lineage": {"root_id": root_id},
    }
    s.update(over)
    return s


def _grant(root, root_id, eid="elig-1", **over):
    kw = dict(
        source={"run_id": "100", "attempt": 2, "job_name": "backend"},
        grant_ref={"family": "aec-authorization/v1", "id": "aec-1",
                   "sha256": "0" * 64},
        acceptance_ref={"family": "aec-acceptance/v1", "id": "acc-1",
                        "sha256": "1" * 64},
    )
    kw.update(over)
    return ci.grant_ci_eligibility(root, root_id, eid, **kw)


class TestCIPositive:
    def test_binding_commits(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        out = ci.publish_binding(
            root, "lin-ci", ns_id, _spec(ns_id, digest)
        )
        rec = out["binding"]
        assert rec["schema"] == ci.BINDING_SCHEMA
        assert rec["sequence"] == 1
        assert rec["binding_id"] == "ci-1"
        assert out["published"]["sha256"]
        assert ci.open_obligations(root, "lin-ci", ns_id) == ["ci-1"]

    def test_marker_commits_after_binding(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        ci.publish_binding(root, "lin-ci", ns_id, _spec(ns_id, digest))
        out = ci.publish_submission_marker(root, "lin-ci", ns_id, "ci-1")
        mk = out["marker"]
        assert mk["event_kind"] == "ci-submission-initiated"
        assert mk["sequence"] == 3
        assert mk["subject"]["family"] == ci.BINDING_SCHEMA
        assert mk["subject"]["sha256"] == publication.sha256_file(
            ci._binding_path(root, "lin-ci", ns_id, "ci-1")
        )

    def test_outcome_commits_and_discharges_obligation(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        ci.publish_binding(root, "lin-ci", ns_id, _spec(ns_id, digest))
        out = ci.publish_outcome(
            root, "lin-ci", ns_id, "ci-1",
            {"invoked": True, "exit_status": 0, "error": None},
            {"run_id": "222", "tested_commit": "a" * 40},
        )
        assert out["outcome"]["status"] == "matched"
        assert out["outcome"]["sequence"] == 4
        assert ci.open_obligations(root, "lin-ci", ns_id) == []

    def test_eligibility_grant_consume_and_single_use(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        _grant(root, "lin-ci")
        spec = _spec(ns_id, digest, eligibility_id="elig-1")
        out = ci.publish_binding(root, "lin-ci", ns_id, spec)
        assert out["binding"]["eligibility_id"] == "elig-1"
        uses = lineage.ci_eligibility_consumptions(root, "lin-ci", "elig-1")
        assert len(uses) == 1
        assert uses[0]["schema"] == ci.ELIGIBILITY_USE_SCHEMA
        assert uses[0]["binding_id"] == "ci-1"
        with pytest.raises(budget_ledger.LineageViolation):
            ci.publish_binding(
                root, "lin-ci", ns_id,
                _spec(ns_id, digest, binding_id="ci-2",
                      eligibility_id="elig-1"),
            )


class TestCINegative:
    def test_nci01_namespace_stop_blocks_binding(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        lineage.engage_stop(
            root, "lin-ci", "stop-1", f"namespace:{ns_id}", "r"
        )
        with pytest.raises(budget_ledger.StopEngaged):
            ci.publish_binding(root, "lin-ci", ns_id, _spec(ns_id, digest))

    def test_nci02_lineage_stop_blocks_binding(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        lineage.engage_stop(root, "lin-ci", "stop-1", "lineage", "r")
        with pytest.raises(budget_ledger.StopEngaged):
            ci.publish_binding(root, "lin-ci", ns_id, _spec(ns_id, digest))

    def test_nci03_revocation_blocks_binding(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        lineage.revoke(root, "lin-ci", "auth-ci")
        with pytest.raises(budget_ledger.AuthorityRevoked):
            ci.publish_binding(root, "lin-ci", ns_id, _spec(ns_id, digest))

    def test_nci04_expired_authority_refused(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        spec = _spec(
            ns_id, digest,
            expiry={"not_valid_after": time.time() - 1},
        )
        with pytest.raises(budget_ledger.AuthorityExpired):
            ci.publish_binding(root, "lin-ci", ns_id, spec)

    def test_nci05_uncertainty_window_refused(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        spec = _spec(
            ns_id, digest,
            expiry={
                "not_valid_after": time.time() + 50,
                "uncertainty_seconds": 100,
            },
        )
        with pytest.raises(budget_ledger.AuthorityExpired):
            ci.publish_binding(root, "lin-ci", ns_id, spec)

    def test_nci06_stop_between_binding_and_marker_wins(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        ci.publish_binding(root, "lin-ci", ns_id, _spec(ns_id, digest))
        lineage.engage_stop(
            root, "lin-ci", "stop-1", f"namespace:{ns_id}", "r"
        )
        with pytest.raises(budget_ledger.StopEngaged):
            ci.publish_submission_marker(root, "lin-ci", ns_id, "ci-1")

    def test_nci07_marker_precedes_later_stop(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        ci.publish_binding(root, "lin-ci", ns_id, _spec(ns_id, digest))
        ci.publish_submission_marker(root, "lin-ci", ns_id, "ci-1")
        lineage.engage_stop(root, "lin-ci", "stop-1", "lineage", "r")
        assocs = ci.load_associations(root, "lin-ci", ns_id)
        assert any(a["association_id"] == "sub-ci-1" for a in assocs)

    def test_nci08_continuation_grant_bypass(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        lineage.engage_stop(root, "lin-ci", "stop-1", "lineage", "r")
        lineage.grant_continuation(
            root, "lin-ci", "cont-1", covers_scope="lineage"
        )
        out = ci.publish_binding(root, "lin-ci", ns_id, _spec(ns_id, digest))
        assert out["binding"]["continuation_grant"] == "cont-1"

    def test_nci09_recovery_capability_bypass_and_own_marker(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        lineage.engage_stop(root, "lin-ci", "stop-1", "lineage", "r")
        lineage.grant_recovery(
            root, "lin-ci", "cap-1", covers_scope="lineage",
            permitted_operation="ci-binding",
            allowed_exec_ids=["ci-1"],
        )
        spec = _spec(ns_id, digest,
                     recovery={"recovery_capability": "cap-1"})
        out = ci.publish_binding(root, "lin-ci", ns_id, spec)
        assert out["binding"]["recovery_capability"] == "cap-1"
        assert lineage.recovery_consumed(root, "lin-ci", "cap-1")
        ci.publish_submission_marker(root, "lin-ci", ns_id, "ci-1")
        with pytest.raises(budget_ledger.StopEngaged):
            ci.publish_binding(
                root, "lin-ci", ns_id,
                _spec(ns_id, digest, binding_id="ci-2",
                      recovery={"recovery_capability": "cap-1"}),
            )

    def test_nci10_capability_for_other_op_refused(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        lineage.engage_stop(root, "lin-ci", "stop-1", "lineage", "r")
        lineage.grant_recovery(
            root, "lin-ci", "cap-1", covers_scope="lineage",
            permitted_operation="ci-binding",
            allowed_exec_ids=["someone-else"],
        )
        spec = _spec(ns_id, digest,
                     recovery={"recovery_capability": "cap-1"})
        with pytest.raises(budget_ledger.StopEngaged):
            ci.publish_binding(root, "lin-ci", ns_id, spec)

    def test_nci11_marker_outcome_require_binding(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        with pytest.raises(ci.CICorrupt):
            ci.publish_submission_marker(root, "lin-ci", ns_id, "absent")
        with pytest.raises(ci.CICorrupt):
            ci.publish_outcome(
                root, "lin-ci", ns_id, "absent",
                {"invoked": False}, None,
            )

    def test_nci12_duplicate_binding_conflict(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        ci.publish_binding(root, "lin-ci", ns_id, _spec(ns_id, digest))
        with pytest.raises(ci.CIBindingConflict):
            ci.publish_binding(root, "lin-ci", ns_id, _spec(ns_id, digest))

    def test_nci13_outcome_conflict_then_discharge(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        ci.publish_binding(root, "lin-ci", ns_id, _spec(ns_id, digest))
        ci.publish_outcome(
            root, "lin-ci", ns_id, "ci-1", {"invoked": False}, None
        )
        with pytest.raises(ci.CIBindingConflict):
            ci.publish_outcome(
                root, "lin-ci", ns_id, "ci-1", {"invoked": False}, None
            )
        assert ci.open_obligations(root, "lin-ci", ns_id) == []
        ci.publish_binding(
            root, "lin-ci", ns_id, _spec(ns_id, digest, binding_id="ci-2")
        )

    def test_nci14_unbound_namespace_refused(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        with pytest.raises(budget_ledger.LineageViolation):
            ci.publish_binding(
                root, "lin-ci", "ns-unbound",
                _spec("ns-unbound", digest),
            )

    def test_nci15_outcome_classification_and_jobs(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        spec = _spec(
            ns_id, digest, expected_attempt=2,
            expected_jobs=["backend-3.12", "backend-3.14"],
        )
        ci.publish_binding(root, "lin-ci", ns_id, spec)
        binding = ci.load_binding(root, "lin-ci", ns_id, "ci-1")
        good = {
            "run_id": "9",
            "actual_attempt": 2,
            "tested_commit": "a" * 40,
            "jobs": [
                {"job_name": "backend-3.12", "job_id": "1",
                 "conclusion": "success"},
                {"job_name": "backend-3.14", "job_id": "2",
                 "conclusion": "success"},
            ],
        }
        assert ci.classify_outcome(binding, good) == "matched"
        assert ci.classify_outcome(
            binding, dict(good, tested_commit="c" * 40)
        ) == "mismatched"
        assert ci.classify_outcome(
            binding, dict(good, actual_attempt=3)
        ) == "mismatched"
        assert ci.classify_outcome(
            binding, dict(good, jobs=good["jobs"][:1])
        ) == "mismatched"
        assert ci.classify_outcome(binding, {"run_id": "9"}) == "indeterminate"
        assert ci.classify_outcome(binding, None) == "indeterminate"

    def test_nci16_open_operation_bound(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        for i in range(ci.CI_OPS_BOUND):
            ci.publish_binding(
                root, "lin-ci", ns_id,
                _spec(ns_id, digest, binding_id=f"ci-{i}"),
            )
        with pytest.raises(ci.CICapacityExhausted):
            ci.publish_binding(
                root, "lin-ci", ns_id,
                _spec(ns_id, digest, binding_id="ci-extra"),
            )

    def test_nci17_late_association_bound(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        ci.publish_binding(root, "lin-ci", ns_id, _spec(ns_id, digest))
        subject = {"family": ci.BINDING_SCHEMA, "id": "ci-1",
                   "sha256": "0" * 64}
        for i in range(ci.LATE_ASSOCIATIONS_BOUND):
            ci.publish_late_association(
                root, "lin-ci", ns_id, "ci-1", f"assoc-{i}",
                subject, "ci-observed",
            )
        with pytest.raises(ci.CICapacityExhausted):
            ci.publish_late_association(
                root, "lin-ci", ns_id, "ci-1", "assoc-over",
                subject, "ci-observed",
            )

    def test_nci18_artifact_occurrence_bound_and_enums(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        ci.publish_binding(root, "lin-ci", ns_id, _spec(ns_id, digest))
        with pytest.raises(ci.CIValidationRefused):
            ci.publish_artifact_occurrence(
                root, "lin-ci", ns_id, "ci-1", "occ-x",
                "bogus", "digest-only",
            )
        with pytest.raises(ci.CIValidationRefused):
            ci.publish_artifact_occurrence(
                root, "lin-ci", ns_id, "ci-1", "occ-x",
                "published", "bogus",
            )
        for i in range(ci.ARTIFACT_OCCURRENCES_BOUND):
            ci.publish_artifact_occurrence(
                root, "lin-ci", ns_id, "ci-1", f"occ-{i}",
                "published", "digest-only", archive_id=f"arc-{i}",
            )
        with pytest.raises(ci.CICapacityExhausted):
            ci.publish_artifact_occurrence(
                root, "lin-ci", ns_id, "ci-1", "occ-over",
                "published", "digest-only",
            )

    def test_nci19_expected_jobs_bound(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        spec = _spec(
            ns_id, digest,
            expected_jobs=[f"job-{i}" for i in range(ci.JOBS_BOUND + 1)],
        )
        with pytest.raises(ci.CIValidationRefused):
            ci.publish_binding(root, "lin-ci", ns_id, spec)
        ci.publish_binding(root, "lin-ci", ns_id, _spec(ns_id, digest))
        with pytest.raises(ci.CIValidationRefused):
            ci.publish_outcome(
                root, "lin-ci", ns_id, "ci-1",
                {"invoked": True},
                {"run_id": "1",
                 "jobs": [{"job_name": f"j{i}"}
                          for i in range(ci.JOBS_BOUND + 1)]},
            )

    def test_nci20_acceptance_requires_independent_source(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        ci.publish_binding(root, "lin-ci", ns_id, _spec(ns_id, digest))
        subject = {"family": ci.BINDING_SCHEMA, "id": "ci-1",
                   "sha256": "0" * 64}
        for kind in ("accepted", "promoted"):
            with pytest.raises(ci.CIValidationRefused):
                ci.publish_late_association(
                    root, "lin-ci", ns_id, "ci-1", f"a-{kind}",
                    subject, kind,
                )
            with pytest.raises(ci.CIValidationRefused):
                ci.publish_late_association(
                    root, "lin-ci", ns_id, "ci-1", f"a-{kind}b",
                    subject, kind, source={"family": "x", "id": "y"},
                )
        out = ci.publish_late_association(
            root, "lin-ci", ns_id, "ci-1", "a-ok",
            subject, "accepted",
            source={"family": "aec-acceptance/v1", "id": "acc-9",
                    "sha256": "2" * 64},
        )
        assert out["association"]["event_kind"] == "accepted"
        ci.publish_late_association(
            root, "lin-ci", ns_id, "ci-1", "a-pub",
            subject, "published",
        )


class TestCIConcurrencyAndObligations:
    def test_nr01_concurrent_eligibility_single_use(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        _grant(root, "lin-ci")
        results = []
        errors = []

        def attempt(bid):
            try:
                ci.publish_binding(
                    root, "lin-ci", ns_id,
                    _spec(ns_id, digest, binding_id=bid,
                          eligibility_id="elig-1"),
                )
                results.append(bid)
            except Exception as e:  # noqa: BLE001 - collect refusal class
                errors.append(type(e))

        threads = [
            threading.Thread(target=attempt, args=(f"ci-{i}",))
            for i in range(4)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        assert not any(t.is_alive() for t in threads)
        assert len(results) == 1
        assert len(errors) == 3
        assert all(e is budget_ledger.LineageViolation for e in errors)
        uses = lineage.ci_eligibility_consumptions(root, "lin-ci", "elig-1")
        assert len(uses) == 1
        assert uses[0]["binding_id"] == results[0]

    def test_unresolved_exec_blocks_then_reconciled(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        spec = _v2spec(tmp_path, exec_id="exec-unres")
        v = ecg_spec.validate_authorization(spec)
        ownership = budget_ledger.reserve(v)
        assert ownership.exec_id == "exec-unres"
        with pytest.raises(budget_ledger.UnresolvedBlocked):
            ci.publish_binding(root, "lin-ci", ns_id, _spec(ns_id, digest))
        ns_dir = budget_ledger.namespace_dir(root, "auth-ci", digest)
        lineage.reconcile_execution(ns_dir, "exec-unres", root)
        out = ci.publish_binding(root, "lin-ci", ns_id, _spec(ns_id, digest))
        assert out["binding"]["binding_id"] == "ci-1"
