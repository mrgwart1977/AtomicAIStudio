"""REHP-1B-H12 lineage regression: shared lineage-root coordination,
stop/revocation/expiry evaluation, continuation grants, recovery
capabilities, unresolved-execution reconciliation. Tier-2 synthetic
fixtures only; isolated evidence roots; no production consumers.
"""

from __future__ import annotations

import json
import os
import sys
import time

import pytest

from governance import budget_ledger, ecg_spec, lineage


def _root(tmp_path):
    root = tmp_path / "evidence"
    root.mkdir(exist_ok=True)
    return os.path.realpath(str(root))


def _cwd(tmp_path):
    d = tmp_path / "cwd"
    d.mkdir(exist_ok=True)
    return str(d)


def _v2spec(tmp_path, exec_id="exec-1", root_id="lin-test", **over):
    s = {
        "schema": "ecg-spec/v2",
        "authorization_id": "auth-lin",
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


def _setup(tmp_path, spec, root_id="lin-test", auth=None):
    """Initialize root + child binding + namespace for a v2 spec."""
    v = ecg_spec.validate_authorization(spec)
    auth = auth or spec["authorization_id"]
    lineage.init_root(_root(tmp_path), root_id, auth, v["digest"])
    ns_dir = budget_ledger.namespace_dir(
        _root(tmp_path), auth, v["digest"]
    )
    ns_id = os.path.basename(ns_dir)
    lineage.register_child(_root(tmp_path), root_id, ns_id, auth, v["digest"])
    budget_ledger.init_namespace(
        _root(tmp_path), auth, v["digest"], budget=spec["budget"]
    )
    return v


class TestLineageRoot:
    def test_root_init_creates_descriptor(self, tmp_path):
        spec = _v2spec(tmp_path)
        _setup(tmp_path, spec)
        desc = lineage.load_root(_root(tmp_path), "lin-test")
        assert desc["root_id"] == "lin-test"
        assert desc["schema"] == lineage.LINEAGE_SCHEMA
        assert desc["shared_obligations"] is True

    def test_repeated_root_init_conflict(self, tmp_path):
        spec = _v2spec(tmp_path)
        _setup(tmp_path, spec)
        with pytest.raises(lineage.LineageConflict):
            lineage.init_root(
                _root(tmp_path), "lin-test", "a", "0" * 64
            )

    def test_missing_root_v2_refused(self, tmp_path):
        spec = _v2spec(tmp_path, root_id="lin-absent")
        v = ecg_spec.validate_authorization(spec)
        ns_dir = budget_ledger.namespace_dir(
            _root(tmp_path), spec["authorization_id"], v["digest"]
        )
        # Namespace exists but no lineage root: shared prechecks fail.
        budget_ledger.init_namespace(
            _root(tmp_path), spec["authorization_id"], v["digest"], budget=5
        )
        os.makedirs(os.path.dirname(lineage.root_lock_path(_root(tmp_path), "lin-absent")), exist_ok=True)
        with pytest.raises(budget_ledger.LineageViolation):
            budget_ledger.reserve(v)

    def test_child_association_binding(self, tmp_path):
        spec = _v2spec(tmp_path)
        _setup(tmp_path, spec)
        v = ecg_spec.validate_authorization(spec)
        ns_id = os.path.basename(
            budget_ledger.namespace_dir(
                _root(tmp_path), spec["authorization_id"], v["digest"]
            )
        )
        children = lineage.load_children(_root(tmp_path), "lin-test")
        assert any(c["ns_id"] == ns_id for c in children)
        with pytest.raises(lineage.LineageCorrupt):
            lineage.register_child(
                _root(tmp_path), "lin-test", ns_id, spec["authorization_id"], "0" * 64
            )

    def test_root_substitution_refused(self, tmp_path):
        spec = _v2spec(tmp_path)
        _setup(tmp_path, spec)
        v = ecg_spec.validate_authorization(spec)
        root_file = os.path.join(
            lineage.root_dir(_root(tmp_path), "lin-test"), "root.json"
        )
        desc = json.loads(open(root_file, encoding="utf-8").read())
        assert desc["root_id"] == "lin-test"
        # A different root id => different root dir => missing root refuses.
        spec2 = _v2spec(tmp_path, root_id="lin-other")
        v2 = ecg_spec.validate_authorization(spec2)
        with pytest.raises(budget_ledger.LineageViolation):
            budget_ledger.reserve(v2)

    def test_corrupt_root_refused(self, tmp_path):
        spec = _v2spec(tmp_path)
        _setup(tmp_path, spec)
        v = ecg_spec.validate_authorization(spec)
        root_file = os.path.join(
            lineage.root_dir(_root(tmp_path), "lin-test"), "root.json"
        )
        with open(root_file, "wb") as f:
            f.write(b"{corrupt-not-json")
        with pytest.raises(lineage.LineageCorrupt):
            lineage.load_root(_root(tmp_path), "lin-test")

    def test_lineage_children_bound(self, tmp_path):
        spec = _v2spec(tmp_path)
        _setup(tmp_path, spec)
        for i in range(lineage.LINEAGE_CHILDREN_BOUND + 1):
            ns_id = f"ns-extra{i:04d}"
            lineage.register_child(
                _root(tmp_path), "lin-test", ns_id, f"auth-{i}", "0" * 64
            )
        with pytest.raises(lineage.LineageCorrupt):
            lineage.load_children(_root(tmp_path), "lin-test")

    def test_unrelated_root_new_lineage(self, tmp_path):
        spec = _v2spec(tmp_path)
        _setup(tmp_path, spec)
        # Stop on the test root...
        lineage.engage_stop(
            _root(tmp_path), "lin-test", "stop-1", "lineage", "test"
        )
        # ...does not cover a DIFFERENT root's lineage (boundary honesty).
        spec2 = _v2spec(
            tmp_path, exec_id="exec-b", root_id="lin-separate",
            authorization_id="auth-sep",
        )
        _setup(tmp_path, spec2, root_id="lin-separate")
        v2 = ecg_spec.validate_authorization(spec2)
        ownership = budget_ledger.reserve(v2)
        assert ownership.exec_id == "exec-b"


class TestSharedObligations:
    def test_revocation_blocks_reserve(self, tmp_path):
        spec = _v2spec(tmp_path)
        _setup(tmp_path, spec)
        lineage.revoke(_root(tmp_path), "lin-test", "auth-lin")
        v = ecg_spec.validate_authorization(spec)
        with pytest.raises(budget_ledger.AuthorityRevoked):
            budget_ledger.reserve(v)

    def test_expiry_refuses_reserve(self, tmp_path):
        spec = _v2spec(
            tmp_path, expiry={"not_valid_after": time.time() - 10}
        )
        _setup(tmp_path, spec)
        v = ecg_spec.validate_authorization(spec)
        with pytest.raises(budget_ledger.AuthorityExpired):
            budget_ledger.reserve(v)

    def test_clock_uncertainty_refuses(self, tmp_path):
        spec = _v2spec(
            tmp_path,
            expiry={
                "not_valid_after": time.time() + 30,
                "uncertainty_seconds": 60,
            },
        )
        _setup(tmp_path, spec)
        v = ecg_spec.validate_authorization(spec)
        with pytest.raises(budget_ledger.AuthorityExpired):
            budget_ledger.reserve(v)

    def test_continuation_grant_covers_scope(self, tmp_path):
        spec = _v2spec(tmp_path)
        _setup(tmp_path, spec)
        lineage.engage_stop(
            _root(tmp_path), "lin-test", "stop-1", "lineage", "test"
        )
        v = ecg_spec.validate_authorization(spec)
        with pytest.raises(budget_ledger.StopEngaged):
            budget_ledger.reserve(v)
        lineage.grant_continuation(
            _root(tmp_path), "lin-test", "grant-1", "lineage"
        )
        ownership = budget_ledger.reserve(v)
        assert ownership.exec_id == "exec-1"

    def test_recovery_capability_scope_mismatch(self, tmp_path):
        spec = _v2spec(
            tmp_path, recovery={"recovery_capability": "cap-other"}
        )
        _setup(tmp_path, spec)
        lineage.engage_stop(
            _root(tmp_path), "lin-test", "stop-1", "lineage", "test"
        )
        # Capability scoped to a DIFFERENT namespace must not bypass.
        lineage.grant_recovery(
            _root(tmp_path), "lin-test", "cap-other",
            covers_scope="namespace:ns-other", permitted_operation="op",
            allowed_exec_ids=["exec-1"],
        )
        v = ecg_spec.validate_authorization(spec)
        with pytest.raises(budget_ledger.StopEngaged):
            budget_ledger.reserve(v)

    def test_reconciliation_clears_unresolved(self, tmp_path):
        spec = _v2spec(tmp_path)
        _setup(tmp_path, spec)
        v = ecg_spec.validate_authorization(spec)
        budget_ledger.reserve(v)  # exec-1 committed, never launched
        spec2 = _v2spec(tmp_path, exec_id="exec-2")
        v2 = ecg_spec.validate_authorization(spec2)
        with pytest.raises(budget_ledger.UnresolvedBlocked):
            budget_ledger.reserve(v2)
        ns_dir = budget_ledger.namespace_dir(
            _root(tmp_path), spec["authorization_id"], v["digest"]
        )
        lineage.reconcile_execution(ns_dir, "exec-1", _root(tmp_path))
        ownership = budget_ledger.reserve(v2)
        assert ownership.exec_id == "exec-2"
