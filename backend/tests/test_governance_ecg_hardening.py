"""REHP-1B-H4 integrated synthetic safeguard verification (H4-IVS/v1).

Cross-layer hardening regressions: stop/revocation ordering against CI
association, eligibility single-use, bounded multiplicity, interrupted
publication, execution custody composition, temporal integrity, record
integrity, independent acceptance boundary, deterministic concurrency and
resource-characterization boundaries. Tests-only boundary: exercises the
accepted governance interfaces with isolated synthetic fixtures only —
no production consumers, no real external dispatch, no disk exhaustion,
no acceptance authority granted to evidence producers. Deterministic
synchronization (barriers/events/injected publish seams) is used wherever
ordering matters; no timing-only race assertions.
"""

from __future__ import annotations

import json
import os
import sys
import threading

import pytest

from governance import budget_ledger, ci_association as ci
from governance import ecg_runner, ecg_spec, lineage, publication, temporal


def _root(tmp_path):
    root = tmp_path / "evidence"
    root.mkdir(exist_ok=True)
    return os.path.realpath(str(root))


def _cwd(tmp_path):
    d = tmp_path / "cwd"
    d.mkdir(exist_ok=True)
    return str(d)


def _v2spec(tmp_path, exec_id="exec-1", root_id="lin-h4", auth="auth-h4", **over):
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


def _v2setup(tmp_path, spec, root_id="lin-h4", budget=None):
    root = _root(tmp_path)
    v = ecg_spec.validate_authorization(spec)
    if not os.path.lexists(
        os.path.join(lineage.root_dir(root, root_id), "root.json")
    ):
        lineage.init_root(root, root_id, spec["authorization_id"], v["digest"])
    ns_dir = budget_ledger.namespace_dir(
        root, spec["authorization_id"], v["digest"]
    )
    ns_id = os.path.basename(ns_dir)
    if not os.path.lexists(
        os.path.join(
            lineage.root_dir(root, root_id), "children", f"{ns_id}.json"
        )
    ):
        lineage.register_child(
            root, root_id, ns_id, spec["authorization_id"], v["digest"]
        )
    if not os.path.lexists(os.path.join(ns_dir, "namespace.json")):
        budget_ledger.init_namespace(
            root,
            spec["authorization_id"],
            v["digest"],
            budget=budget if budget is not None else spec["budget"],
        )
    return ns_id, v["digest"]


def _setup(tmp_path, root_id="lin-h4", auth="auth-h4"):
    spec = _v2spec(tmp_path, root_id=root_id, auth=auth)
    return _v2setup(tmp_path, spec, root_id=root_id)


def _ns_dir(tmp_path, spec):
    v = ecg_spec.validate_authorization(spec)
    return budget_ledger.namespace_dir(
        _root(tmp_path), spec["authorization_id"], v["digest"]
    )


def _bspec(ns_id, digest, binding_id="ci-1", auth="auth-h4", root_id="lin-h4",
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


def _subject(bid="ci-1"):
    return {"family": ci.BINDING_SCHEMA, "id": bid, "sha256": "0" * 64}


class TestH4StopCIAuthority:
    """S01/S24: stop ordering vs binding publish and marker commitment."""

    def test_stop_wins_over_binding_publish(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        lineage.engage_stop(root, "lin-h4", "stop-1", "lineage", "owner")
        with pytest.raises(budget_ledger.StopEngaged):
            ci.publish_binding(
                root, "lin-h4", ns_id, _bspec(ns_id, digest)
            )
        assert ci.open_obligations(root, "lin-h4", ns_id) == []

    def test_eligibility_single_use_double_binding_refused(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        _grant(root, "lin-h4", "elig-1")
        ci.publish_binding(
            root, "lin-h4", ns_id,
            _bspec(ns_id, digest, binding_id="ci-a", eligibility_id="elig-1"),
        )
        with pytest.raises(budget_ledger.LineageViolation):
            ci.publish_binding(
                root, "lin-h4", ns_id,
                _bspec(ns_id, digest, binding_id="ci-b",
                       eligibility_id="elig-1"),
            )
        assert ci.open_obligations(root, "lin-h4", ns_id) == ["ci-a"]

    def test_stop_between_binding_and_marker_refuses_marker(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        ci.publish_binding(root, "lin-h4", ns_id, _bspec(ns_id, digest))
        lineage.engage_stop(root, "lin-h4", "stop-2", "lineage", "owner")
        with pytest.raises(budget_ledger.StopEngaged):
            ci.publish_submission_marker(root, "lin-h4", ns_id, "ci-1")
        # Committed binding remains immutable evidence.
        assert ci.load_binding(root, "lin-h4", ns_id, "ci-1")[
            "binding_id"] == "ci-1"
        assert not os.path.lexists(
            os.path.join(
                ci.ci_ns_dir(root, "lin-h4", ns_id),
                "associations",
                "sub-ci-1.json",
            )
        )

    def test_marker_precedes_later_stop_no_retroactive_prevention(
        self, tmp_path
    ):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        ci.publish_binding(root, "lin-h4", ns_id, _bspec(ns_id, digest))
        out = ci.publish_submission_marker(root, "lin-h4", ns_id, "ci-1")
        lineage.engage_stop(root, "lin-h4", "stop-3", "lineage", "owner")
        assoc = ci.load_associations(root, "lin-h4", ns_id)
        assert any(
            a.get("association_id") == "sub-ci-1"
            and a.get("schema") == ci.ASSOCIATION_SCHEMA
            for a in assoc
        )
        assert out["marker"]["event_kind"] == "ci-submission-initiated"


class TestH4OutcomeIntegrity:
    """S05/S06: outcome classification and referential integrity."""

    def test_claimed_matched_contradicts_computed_mismatched(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        ci.publish_binding(root, "lin-h4", ns_id, _bspec(ns_id, digest))
        observed = {"run_id": "111", "tested_commit": "c" * 40,
                    "actual_attempt": 1}
        with pytest.raises(ci.CIValidationRefused):
            ci.publish_outcome(
                root, "lin-h4", ns_id, "ci-1",
                {"invoked": True, "exit_status": 0},
                observed,
                status="matched",
            )

    def test_outcome_for_absent_binding_fails_closed(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        with pytest.raises(ci.CICorrupt):
            ci.publish_outcome(
                root, "lin-h4", ns_id, "absent-binding",
                {"invoked": True, "exit_status": 0},
                {"run_id": "111", "tested_commit": "a" * 40},
            )


class TestH4BoundedMultiplicity:
    """S07-S10: bounded multiplicities and capacity projection."""

    def test_ninth_artifact_occurrence_refused(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        ci.publish_binding(root, "lin-h4", ns_id, _bspec(ns_id, digest))
        for i in range(8):
            ci.publish_artifact_occurrence(
                root, "lin-h4", ns_id, "ci-1", f"occ-{i}",
                "published", "digest-only",
            )
        with pytest.raises(ci.CICapacityExhausted):
            ci.publish_artifact_occurrence(
                root, "lin-h4", ns_id, "ci-1", "occ-8",
                "published", "digest-only",
            )

    def test_seventeenth_late_association_refused(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        ci.publish_binding(root, "lin-h4", ns_id, _bspec(ns_id, digest))
        for i in range(16):
            ci.publish_late_association(
                root, "lin-h4", ns_id, "ci-1", f"assoc-{i}",
                _subject(), "ci-observed",
            )
        with pytest.raises(ci.CICapacityExhausted):
            ci.publish_late_association(
                root, "lin-h4", ns_id, "ci-1", "assoc-16",
                _subject(), "ci-observed",
            )

    def test_fifth_open_binding_refused(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        for i in range(4):
            ci.publish_binding(
                root, "lin-h4", ns_id,
                _bspec(ns_id, digest, binding_id=f"ci-{i}"),
            )
        with pytest.raises(ci.CICapacityExhausted):
            ci.publish_binding(
                root, "lin-h4", ns_id,
                _bspec(ns_id, digest, binding_id="ci-4"),
            )

    def test_projection_exceeding_domain_cap_refused(self, tmp_path):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        ci_ns = ci.ci_ns_dir(root, "lin-h4", ns_id)
        os.makedirs(ci_ns, exist_ok=True)
        # Physical filler inside the CI domain: usage.bytes + headroom must
        # exceed CI_DOMAIN_CAP (7,405,568) for a first binding.
        with open(os.path.join(ci_ns, "filler.bin"), "wb") as f:
            f.write(b"x" * 6_000_000)
        with pytest.raises(ci.CICapacityExhausted):
            ci.publish_binding(
                root, "lin-h4", ns_id, _bspec(ns_id, digest)
            )


class TestH4ResourceCharacterization:
    """S11/F136: logical guards admit while physical failure closes."""

    def test_combined_logical_domains_admit_but_physical_failure_closes(
        self, tmp_path, monkeypatch
    ):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        # A first binding commits normally (logical capacity admitted).
        ci.publish_binding(
            root, "lin-h4", ns_id, _bspec(ns_id, digest, binding_id="ci-1")
        )
        # Injected physical write failure at the publication seam: the
        # second publish must fail closed with no partial record.
        def _enospc(tmp, dest, allowed_root):
            raise OSError(28, "No space left on device")
        monkeypatch.setattr(publication, "publish_final", _enospc)
        with pytest.raises(OSError):
            ci.publish_binding(
                root, "lin-h4", ns_id,
                _bspec(ns_id, digest, binding_id="ci-2"),
            )
        assert ci.open_obligations(root, "lin-h4", ns_id) == ["ci-1"]
        with pytest.raises(ci.CICorrupt):
            ci.load_binding(root, "lin-h4", ns_id, "ci-2")


class TestH4ExecCustodyComposition:
    """S12-S15: execution custody composition under interruption."""

    def test_stop_during_terminal_section_preserves_evidence_blocks_next(
        self, tmp_path
    ):
        root = _root(tmp_path)
        spec = _v2spec(tmp_path)
        _v2setup(tmp_path, spec)
        r1 = ecg_runner.execute(spec)
        assert r1["exit_code"] == 0
        assert r1["dispositions"]["publication"] == "COMMITTED"
        lineage.engage_stop(root, "lin-h4", "stop-term", "lineage", "owner")
        spec2 = _v2spec(tmp_path, exec_id="exec-2")
        r2 = ecg_runner.execute(spec2)
        assert r2["dispositions"]["reservation"] == "REFUSED"
        assert "StopEngaged" in " ".join(r2["errors"])
        # Prior committed custody evidence is preserved, not erased.
        found = budget_ledger.inspect_execution(_ns_dir(tmp_path, spec),
                                                "exec-1")
        assert found["reservation"] is not None
        assert found["terminal"] is not None
        assert found["receipt"] is not None

    def test_duplicate_exec_id_reservation_in_composite_flow(self, tmp_path):
        spec = _v2spec(tmp_path)
        _v2setup(tmp_path, spec)
        r1 = ecg_runner.execute(spec)
        assert r1["exit_code"] == 0
        r2 = ecg_runner.execute(dict(spec))
        assert r2["dispositions"]["reservation"] == "REFUSED"
        assert "DuplicateExecution" in " ".join(r2["errors"])
        ns = _ns_dir(tmp_path, spec)
        res_dir = os.path.join(ns, "reservations")
        assert sorted(os.listdir(res_dir)) == ["exec-1.json"]

    def test_stored_reservation_never_relaunches(self, tmp_path):
        spec = _v2spec(tmp_path)
        _v2setup(tmp_path, spec)
        v = ecg_spec.validate_authorization(spec)
        budget_ledger.reserve(v)  # committed reservation, never launched
        found = budget_ledger.inspect_execution(_ns_dir(tmp_path, spec),
                                              "exec-1")
        assert found["state"] == "committed_no_terminal"
        r = ecg_runner.execute(dict(spec))
        assert r["dispositions"]["reservation"] == "REFUSED"
        # The stored reservation is never a launch permit: the unresolved
        # obligation blocks any second attempt deterministically.
        assert "UnresolvedBlocked" in " ".join(r["errors"])

    def test_unknown_exit_with_complete_capture_stays_distinct(
        self, tmp_path
    ):
        spec = _v2spec(
            tmp_path, argv=["-c", "import sys;sys.exit(7)"]
        )
        _v2setup(tmp_path, spec)
        r = ecg_runner.execute(spec)
        assert r["dispositions"]["execution"] == "OBSERVED_EXIT"
        assert r["dispositions"]["cleanup"] == "CLEAN"
        assert r["dispositions"]["exit_status"] == "OBSERVED"
        assert r["exit_code"] == 7
        assert r["artifacts"]["terminal"] is not None
        assert r["artifacts"]["receipt"] is not None


class TestH4RecordIntegrity:
    """S16/S17: create-only immutability and corrupt fail-closed."""

    def test_conflicting_record_republish_refused_all_families(
        self, tmp_path
    ):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        # Same-id republication refused across record families.
        lineage.engage_stop(root, "lin-h4", "stop-x", "lineage", "owner")
        with pytest.raises(publication.PublicationConflict):
            lineage.engage_stop(
                root, "lin-h4", "stop-x", "lineage", "owner"
            )
        lineage.revoke(root, "lin-h4", "auth-x")
        with pytest.raises(publication.PublicationConflict):
            lineage.revoke(root, "lin-h4", "auth-x")
        lineage.grant_continuation(
            root, "lin-h4", "cont-1", covers_scope="lineage"
        )
        with pytest.raises(publication.PublicationConflict):
            lineage.grant_continuation(
                root, "lin-h4", "cont-1", covers_scope="lineage"
            )
        lineage.grant_recovery(
            root, "lin-h4", "cap-1", covers_scope="lineage",
            permitted_operation="recovery", allowed_exec_ids=["exec-a"],
        )
        with pytest.raises(publication.PublicationConflict):
            lineage.grant_recovery(
                root, "lin-h4", "cap-1", covers_scope="lineage",
                permitted_operation="recovery", allowed_exec_ids=["exec-a"],
            )
        with pytest.raises(lineage.LineageConflict):
            lineage.register_child(
                root, "lin-h4", ns_id, "auth-h4", digest
            )
        with pytest.raises(lineage.LineageConflict):
            lineage.init_root(root, "lin-h4", "auth-h4", digest)
        # Binding republish under a second root untouched by the stop.
        ns_id2, digest2 = _setup(tmp_path, root_id="lin-h4b", auth="auth-h4b")
        ci.publish_binding(
            root, "lin-h4b", ns_id2, _bspec(
                ns_id2, digest2, binding_id="ci-r", auth="auth-h4b",
                root_id="lin-h4b")
        )
        with pytest.raises(ci.CIBindingConflict):
            ci.publish_binding(
                root, "lin-h4b", ns_id2, _bspec(
                    ns_id2, digest2, binding_id="ci-r", auth="auth-h4b",
                    root_id="lin-h4b")
            )

    def test_corrupted_committed_record_fails_closed_all_families(
        self, tmp_path
    ):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        lineage.engage_stop(root, "lin-h4", "stop-c", "lineage", "owner")
        # Corrupt the committed stop record -> fail closed on read.
        spath = os.path.join(
            lineage.root_dir(root, "lin-h4"), "stops", "stop-c.json"
        )
        with open(spath, "wb") as f:
            f.write(b"not-json")
        with pytest.raises(lineage.LineageCorrupt):
            lineage.load_stops(root, "lin-h4")
        # Corrupt a committed binding record -> fail closed.
        ns_id2, digest2 = _setup(tmp_path, root_id="lin-h4c", auth="auth-h4c")
        ci.publish_binding(
            root, "lin-h4c", ns_id2,
            _bspec(ns_id2, digest2, auth="auth-h4c", root_id="lin-h4c")
        )
        bpath = os.path.join(
            ci.ci_ns_dir(root, "lin-h4c", ns_id2), "bindings",
            "ci-1.json"
        )
        with open(bpath, "wb") as f:
            f.write(b"corrupted-bytes")
        with pytest.raises(ci.CICorrupt):
            ci.load_binding(root, "lin-h4c", ns_id2, "ci-1")
        with pytest.raises(ci.CICorrupt):
            ci.load_bindings(root, "lin-h4c", ns_id2)
        # Corrupt a committed reservation record -> fail closed.
        spec3 = _v2spec(tmp_path, exec_id="exec-c", root_id="lin-h4d",
                        auth="auth-h4d")
        _v2setup(tmp_path, spec3, root_id="lin-h4d")
        v3 = ecg_spec.validate_authorization(spec3)
        budget_ledger.reserve(v3)
        ns3 = _ns_dir(tmp_path, spec3)
        rpath = os.path.join(ns3, "reservations", "exec-c.json")
        with open(rpath, "wb") as f:
            f.write(b"garbage")
        with pytest.raises(budget_ledger.CorruptState):
            budget_ledger.inspect_execution(ns3, "exec-c")


class TestH4TemporalIntegrity:
    """S18/S26: comparability refusal and overflow preservation."""

    def test_cross_domain_or_null_uncertainty_not_comparable(self):
        a = temporal.envelope(uncertainty_s=1.0, clock_domain="system")
        b = temporal.envelope(uncertainty_s=1.0, clock_domain="monotonic")
        assert temporal.comparable(a, b) is False
        c = temporal.envelope(uncertainty_s=None, clock_domain="system")
        d = temporal.envelope(uncertainty_s=1.0, clock_domain="system")
        assert temporal.comparable(c, d) is False
        assert temporal.comparable(a, d) is True

    def test_uncertainty_overflow_and_cross_domain_composite(
        self, tmp_path
    ):
        env = temporal.envelope(uncertainty_s=400.0, clock_domain="system")
        assert env["uncertainty_s"] == 400.0  # preserved, never clamped
        assert env["uncertainty_overflow"] is True
        other = temporal.envelope(uncertainty_s=1.0, clock_domain="system")
        assert temporal.comparable(env, other) is False
        mono = temporal.envelope(
            uncertainty_s=400.0, clock_domain="monotonic"
        )
        assert temporal.comparable(env, mono) is False
        # The overflow envelope remains legal record content: a real
        # binding publishes with its own machine-observed envelope.
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        out = ci.publish_binding(
            root, "lin-h4", ns_id, _bspec(ns_id, digest)
        )
        assert out["binding"]["temporal"]["clock_domain"] == "system"


class TestH4AcceptanceBoundary:
    """S19/S20: no acceptance authority from custody; nested budget."""

    def test_accepted_and_promoted_without_independent_source_refused(
        self, tmp_path
    ):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        ci.publish_binding(root, "lin-h4", ns_id, _bspec(ns_id, digest))
        for kind in ("accepted", "promoted"):
            with pytest.raises(ci.CIValidationRefused):
                ci.publish_late_association(
                    root, "lin-h4", ns_id, "ci-1", f"acc-{kind}",
                    _subject(), kind,
                )
        # With an independent authority source the association commits.
        out = ci.publish_late_association(
            root, "lin-h4", ns_id, "ci-1", "acc-ok",
            _subject(), "accepted",
            source={"family": "owner-authorization/v1", "id": "dec-1",
                    "sha256": "a" * 64},
        )
        assert out["association"]["event_kind"] == "accepted"

    def test_nested_carved_budget_beyond_allowance_refused(self, tmp_path):
        parent = _v2spec(tmp_path, exec_id="parent-1", nested_allowance=1)
        _v2setup(tmp_path, parent)
        # Parent fully executes so its reservation is resolved; the child's
        # carve is then refused purely on the allowance bound.
        assert ecg_runner.execute(parent)["exit_code"] == 0
        child = _v2spec(
            tmp_path, exec_id="child-1",
            nested={"parent_exec_id": "parent-1", "carved_budget": 2},
        )
        _v2setup(tmp_path, child)
        cv = ecg_spec.validate_authorization(child)
        with pytest.raises(budget_ledger.BudgetExhausted):
            budget_ledger.reserve(cv)


class TestH4ConcurrencyDeterminism:
    """S21: deterministic concurrent recovery consumption."""

    def test_concurrent_recovery_consumption_exactly_one_wins(
        self, tmp_path
    ):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        lineage.grant_recovery(
            root, "lin-h4", "cap-1", covers_scope="lineage",
            permitted_operation="recovery", allowed_exec_ids=["exec-r"],
        )
        barrier = threading.Barrier(2)
        results, errors = [], []

        def _consume():
            barrier.wait(timeout=10)
            try:
                results.append(
                    lineage.consume_recovery(
                        root, "lin-h4", "cap-1", "exec-r", ns_id
                    )
                )
            except Exception as e:  # noqa: BLE001 - collect for assertion
                errors.append(e)

        t1 = threading.Thread(target=_consume)
        t2 = threading.Thread(target=_consume)
        t1.start()
        t2.start()
        t1.join(timeout=15)
        t2.join(timeout=15)
        assert not t1.is_alive() and not t2.is_alive()
        assert len(results) + len(errors) == 2
        assert len(results) == 1
        assert len(errors) == 1
        assert isinstance(errors[0], publication.PublicationConflict)
        marks = lineage.recovery_consumptions(root, "lin-h4", "cap-1")
        assert len(marks) == 1
        assert marks[0]["exec_id"] == "exec-r"


class TestH4Interruption:
    """S22/S23/S25: interrupted consumption, non-replenishment, honesty."""

    def test_eligibility_consumed_then_binding_publish_fails_stays_consumed(
        self, tmp_path
    ):
        root = _root(tmp_path)
        ns_id, digest = _setup(tmp_path)
        for i in range(4):
            ci.publish_binding(
                root, "lin-h4", ns_id,
                _bspec(ns_id, digest, binding_id=f"ci-{i}"),
            )
        _grant(root, "lin-h4", "elig-x")
        # Eligibility is consumed inside the binding critical section;
        # the capacity refusal afterward must leave it consumed.
        with pytest.raises(ci.CICapacityExhausted):
            ci.publish_binding(
                root, "lin-h4", ns_id,
                _bspec(ns_id, digest, binding_id="ci-x",
                       eligibility_id="elig-x"),
            )
        marks = lineage.ci_eligibility_consumptions(
            root, "lin-h4", "elig-x"
        )
        assert len(marks) == 1
        assert marks[0]["binding_id"] == "ci-x"
        with pytest.raises(budget_ledger.LineageViolation):
            ci.publish_binding(
                root, "lin-h4", ns_id,
                _bspec(ns_id, digest, binding_id="ci-y",
                       eligibility_id="elig-x"),
            )

    def test_recovery_execution_does_not_replenish_budget(self, tmp_path):
        spec = _v2spec(tmp_path, budget=2)
        _v2setup(tmp_path, spec)
        r1 = ecg_runner.execute(spec)
        assert r1["exit_code"] == 0
        root = _root(tmp_path)
        lineage.engage_stop(root, "lin-h4", "stop-r", "lineage", "owner")
        lineage.grant_recovery(
            root, "lin-h4", "cap-1", covers_scope="lineage",
            permitted_operation="recovery", allowed_exec_ids=["exec-r1"],
        )
        spec_r = _v2spec(
            tmp_path, exec_id="exec-r1",
            recovery={"recovery_capability": "cap-1"},
        )
        _v2setup(tmp_path, spec_r)
        rr = ecg_runner.execute(spec_r)
        assert rr["exit_code"] == 0
        ns = _ns_dir(tmp_path, spec)
        with open(os.path.join(ns, "namespace.json"), encoding="utf-8") as f:
            desc = json.load(f)
        assert int(desc["budget"]) == 2  # budget not replenished
        # exec-1's committed reservation is not released by the recovery run.
        assert os.listdir(os.path.join(ns, "reservations")) == [
            "exec-1.json"
        ]
        # The latch remains: a normal exec still refuses under the stop.
        spec3 = _v2spec(tmp_path, exec_id="exec-3")
        _v2setup(tmp_path, spec3)
        r3 = ecg_runner.execute(spec3)
        assert r3["dispositions"]["reservation"] == "REFUSED"
        assert "StopEngaged" in " ".join(r3["errors"])
        # The consumed recovery capability is not re-enabled (single-use).
        spec_r2 = _v2spec(
            tmp_path, exec_id="exec-r2",
            recovery={"recovery_capability": "cap-1"},
        )
        _v2setup(tmp_path, spec_r2)
        r2 = ecg_runner.execute(spec_r2)
        assert r2["dispositions"]["reservation"] == "REFUSED"
        assert "StopEngaged" in " ".join(r2["errors"])

    def test_terminal_committed_receipt_failed_honest_unresolved(
        self, tmp_path, monkeypatch
    ):
        root = _root(tmp_path)
        spec = _v2spec(tmp_path)
        _v2setup(tmp_path, spec)
        real_publish = publication.publish_final

        def _fail_receipt(tmp, dest, allowed_root):
            if os.sep + "receipts" + os.sep in dest:
                raise publication.PublicationRefused("injected receipt fault")
            return real_publish(tmp, dest, allowed_root)

        monkeypatch.setattr(publication, "publish_final", _fail_receipt)
        r = ecg_runner.execute(spec)
        assert r["artifacts"]["terminal"] is not None
        assert r["artifacts"]["receipt"] is None
        assert any("receipt publication failed" in e for e in r["errors"])
        found = budget_ledger.inspect_execution(_ns_dir(tmp_path, spec),
                                              "exec-1")
        assert found["reservation"] is not None
        assert found["terminal"] is not None
        assert found["receipt"] is None
        # No implicit retry/refund/overwrite: receipts stay absent.
        receipts_dir = os.path.join(_ns_dir(tmp_path, spec), "receipts")
        if os.path.isdir(receipts_dir):
            assert "exec-1.json" not in os.listdir(receipts_dir)


class TestH4StopLinearization:
    """S24: durably committed stop wins linearization over creation."""

    def test_stop_inside_fence_prectl_window_wins_over_creation(
        self, tmp_path, monkeypatch
    ):
        root = _root(tmp_path)
        spec = _v2spec(tmp_path)
        _v2setup(tmp_path, spec)
        real_fence = budget_ledger.launch_fence

        def _fence_with_committed_stop(validated, ownership, create,
                                       lock_timeout=30.0):
            # Deterministic injection: the stop commits inside the
            # pre-creation window (before the fence's serialized
            # precheck). The fence must then refuse without creating.
            lineage.engage_stop(
                root, "lin-h4", "stop-fence", "lineage", "in-window"
            )
            return real_fence(validated, ownership, create,
                              lock_timeout=lock_timeout)

        monkeypatch.setattr(
            budget_ledger, "launch_fence", _fence_with_committed_stop
        )
        r = ecg_runner.execute(spec)
        assert r["dispositions"]["execution"] == "REFUSED"
        assert "StopEngaged" in " ".join(r["errors"])
        # Reservation stays committed (consumed); no launch or terminal.
        found = budget_ledger.inspect_execution(_ns_dir(tmp_path, spec),
                                              "exec-1")
        assert found["state"] == "committed_no_terminal"
        assert "launch_record" not in r["observations"]
