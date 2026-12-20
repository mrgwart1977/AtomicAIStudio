"""REHP-1B-H12 semantic input profile regression: C/E/O intersection
semantics, opaque identifier handling, anomaly classification,
observation-point verification, consumer binding. Tier-2 synthetic
fixtures only; pure-function validation, no execution.
"""

from __future__ import annotations

import hashlib
import os

import pytest

from governance import input_profile as ip


class TestIntersection:
    def test_profile_exact_intersection(self):
        c = ["t::a", "t::b", "t::c"]
        e = {"t::a", "t::b"}
        out = ip.intersect_collection(c, e)
        assert out["intersection"] == ["t::a", "t::b"]
        assert out["spurious"] == ["t::c"]
        assert out["missing"] == []

    def test_wrong_scope_valid_digest_refused(self):
        # A valid full-suite artifact presented for a protected-subset
        # profile: identity may be valid but scope is wrong -> spurious.
        full_suite = [f"t::{i}" for i in range(50)]
        expected_subset = {"t::1", "t::2"}
        out = ip.intersect_collection(full_suite, expected_subset)
        assert out["anomalies"] is True
        assert len(out["spurious"]) == 48
        assert out["intersection"] == ["t::1", "t::2"]

    def test_duplicate_identifiers_detected(self):
        out = ip.intersect_collection(["a", "a", "b"], {"a", "b"})
        assert out["duplicates"] == ["a"]
        assert out["intersection"] == ["a", "b"]

    def test_malformed_identifier_detected(self):
        out = ip.intersect_collection(
            ["ok", "", None, "has\nnewline"], {"ok"}
        )
        assert sorted(out["malformed"]) == [1, 2, 3]
        assert out["intersection"] == ["ok"]

    def test_space_bearing_ids_preserved(self):
        # Opaque identifiers containing spaces are NEVER split.
        ids = ["tests/test_x.py::test with space[param 1]", "t::b"]
        e = {"tests/test_x.py::test with space[param 1]", "t::b"}
        out = ip.intersect_collection(ids, e)
        assert out["intersection"] == ids
        assert out["missing"] == []

    def test_missing_membership_classified(self):
        out = ip.intersect_collection(["a"], {"a", "b", "c"})
        assert out["missing"] == ["b", "c"]

    def test_spurious_membership_classified(self):
        out = ip.intersect_collection(["a", "x", "y"], {"a"})
        assert sorted(out["spurious"]) == ["x", "y"]

    def test_profile_size_bounds(self):
        with pytest.raises(ip.ProfileRejected):
            ip.intersect_collection(
                ["x"] * (ip.MAX_IDENTIFIERS + 1), {"x"}
            )
        big = "x" * (ip.MAX_IDENTIFIER_BYTES + 1)
        out = ip.intersect_collection([big], set())
        assert out["malformed"] == [0]


class TestConsumerBinding:
    def test_consumer_binding_verified(self):
        prof = ip.validate_profile(
            {
                "profile_id": "protected-collection",
                "input_path": os.path.abspath("x.txt"),
                "input_sha256": "0" * 64,
                "expected_membership_sha256": "1" * 64,
                "consumer_operation": "verify",
            }
        )
        assert prof["consumer_operation"] == "verify"
        assert prof["normalization_domain"] == "opaque-identifier-set"

    def test_observation_point_rehash_detects_mutation(self, tmp_path):
        p = tmp_path / "input.txt"
        p.write_bytes(b"original")
        digest = hashlib.sha256(b"original").hexdigest()
        obs = ip.verify_observation_point(str(p), digest)
        assert obs["sha256"] == digest
        p.write_bytes(b"mutated")
        with pytest.raises(ip.ProfileRejected):
            ip.verify_observation_point(str(p), digest)

    def test_preparation_cannot_authorize_execution(self):
        # A profile declaration carries no execution authority: it is a
        # pure structure — no executable, argv, cwd or budget fields are
        # accepted inside it.
        with pytest.raises(ip.ProfileRejected):
            ip.validate_profile(
                {
                    "profile_id": "p",
                    "input_path": os.path.abspath("x"),
                    "input_sha256": "0" * 64,
                    "executable": "C:/windows/system32/cmd.exe",
                }
            )

    def test_normalization_domain_declared(self):
        with pytest.raises(ip.ProfileRejected):
            ip.intersect_collection(
                ["a"], {"a"}, normalization_domain="raw-bytes"
            )
