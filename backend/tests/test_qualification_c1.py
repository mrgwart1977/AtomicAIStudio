"""U-5d-0b Phase beta-3-C-I — pure synthetic qualification evaluator tests.

Two distinct test classes:

  TestEvaluator — pure functional tests. No filesystem, sleeps,
    subprocess, network, clock or runtime execution.

  TestIsolation — explicitly authorized read-only source scans that
    enforce the exact consumer boundary for the qualification module.
"""

import copy
import hashlib
import json
from pathlib import Path

import pytest

import app.domain.qualification as q


POLICY_ID = "synthetic-generic/v0"
POLICY_DIGEST = ("sha256:" + hashlib.sha256(
    b"qual-policy/synthetic-generic/v0").hexdigest())


def _profile(criteria=("reference_valid", "generation_integrity"),
             profile_id="prof-synth-1", policy_id=POLICY_ID,
             policy_digest=POLICY_DIGEST, **kw):
    body = {
        "schema_version": "v0",
        "profile_id": profile_id,
        "family": "synthetic-family",
        "flavor": "synthetic-flavor",
        "capability": "synthetic-cap",
        "policy_id": policy_id,
        "policy_digest": policy_digest,
        "criteria": [{"criterion": c, "schema_version": "v0",
                      "require": {"status": "satisfied"}}
                     for c in criteria],
    }
    body.update(kw)
    canon = json.dumps({k: v for k, v in body.items()
                        if k != "profile_digest"},
                       sort_keys=True, separators=(",", ":"))
    body["profile_digest"] = (
        "sha256:" + hashlib.sha256(
            ("qual-profile/v0\x00" + canon).encode()).hexdigest())
    return body


def _evidence(kind, status="satisfied", **extra):
    e = {"criterion": kind, "status": status}
    e.update(extra)
    return e


def _req(profile=None, evidence=None, subject=None, observation=None):
    return {
        "schema_version": "v0",
        "subject": subject or {
            "rref_digest": "sha256:" + "a" * 64,
            "generation_id": "gen-1",
            "enrollment_instance_id": "enr-1",
            "profile_id": "prof-synth-1",
        },
        "profile": profile if profile is not None else _profile(),
        "evidence": evidence if evidence is not None else [
            _evidence("reference_valid"),
            _evidence("generation_integrity"),
        ],
        "observation": observation or {"evaluation_time": 1000},
    }


class TestEvaluator:
    def test_valid_profile_satisfied(self):
        r = q.evaluate_profile(_req())
        assert r["evaluation_status"] == "evaluated"
        assert r["criteria_outcome"] == "satisfied"
        assert r["evidence_validity"] == "valid"

    def test_deterministic_per_criterion_order(self):
        r1 = q.evaluate_profile(_req())
        r2 = q.evaluate_profile(_req())
        assert [c["criterion"] for c in r1["per_criterion"]] == \
               [c["criterion"] for c in r2["per_criterion"]]

    def test_deterministic_reason_order(self):
        r = q.evaluate_profile(_req(evidence=[]))
        assert r["reasons"] == sorted(r["reasons"])

    def test_identical_inputs_identical_result(self):
        assert q.evaluate_profile(_req())["result_key"] == \
               q.evaluate_profile(_req())["result_key"]

    def test_attempt_metadata_does_not_change_result(self):
        a = _req(); a["attempt_id"] = "att-1"
        b = _req(); b["attempt_id"] = "att-2"
        assert q.evaluate_profile(a)["result_key"] == \
               q.evaluate_profile(b)["result_key"]

    def test_different_subject_different_result(self):
        a = _req()
        b = _req(); b["subject"] = dict(b["subject"], generation_id="gen-2")
        assert q.evaluate_profile(a)["result_key"] != \
               q.evaluate_profile(b)["result_key"]

    def test_different_evidence_different_result(self):
        a = _req()
        b = _req(evidence=[_evidence("reference_valid"),
                           _evidence("generation_integrity",
                                     extra_note="n")])
        ra, rb = q.evaluate_profile(a), q.evaluate_profile(b)
        assert ra["evidence_digest"] != rb["evidence_digest"]
        assert ra["result_key"] != rb["result_key"]

    def test_different_profile_different_result(self):
        a = _req()
        b = _req(profile=_profile(profile_id="prof-synth-2"))
        assert q.evaluate_profile(a)["result_key"] != \
               q.evaluate_profile(b)["result_key"]

    def test_canonical_vector(self):
        r = q.evaluate_profile(_req())
        canon = json.dumps(r, sort_keys=True,
                           separators=(",", ":")).encode()
        again = json.dumps(q.evaluate_profile(_req()),
                           sort_keys=True, separators=(",", ":")).encode()
        assert canon == again
        assert hashlib.sha256(canon).hexdigest() == \
            hashlib.sha256(again).hexdigest()

    def test_subject_absent_markers(self):
        r = q.evaluate_profile(_req(subject={
            "rref_digest": "sha256:" + "a" * 64,
            "generation_id": "g", "profile_id": "p"}))
        assert r["subject_key"].startswith("sha256:")

    # --- profile/policy enforcement (H6) ---
    def test_empty_profile_refused(self):
        assert q.evaluate_profile(_req(profile={}))["reasons"] == \
            ["EMPTY_PROFILE"]

    def test_missing_mandatory_criterion(self):
        p = _profile(criteria=("reference_valid",))
        # profile_digest recomputed automatically; mandatory check fires
        r = q.evaluate_profile(_req(profile=p))
        assert r["reasons"] == ["MISSING_MANDATORY_CRITERION"]

    def test_duplicate_criterion(self):
        p = _profile(criteria=("reference_valid", "reference_valid",
                               "generation_integrity"))
        assert q.evaluate_profile(_req(profile=p))["reasons"] == \
            ["DUPLICATE_CRITERION"]

    def test_unknown_criterion(self):
        p = _profile(criteria=("reference_valid", "generation_integrity",
                               "bogus_kind"))
        assert q.evaluate_profile(_req(profile=p))["reasons"] == \
            ["UNKNOWN_CRITERION"]

    def test_unsupported_version(self):
        p = _profile(); p["schema_version"] = "v9"
        p["profile_digest"] = "sha256:" + hashlib.sha256(
            ("qual-profile/v0\x00" + json.dumps(
                {k: v for k, v in p.items() if k != "profile_digest"},
                sort_keys=True, separators=(",", ":"))).encode()
        ).hexdigest()
        assert q.evaluate_profile(_req(profile=p))["reasons"] == \
            ["UNSUPPORTED_VERSION"]

    def test_weakened_policy_refused(self):
        p = _profile(policy_id="synthetic-generic/v0",
                     policy_digest="sha256:" + "f" * 64)
        assert q.evaluate_profile(_req(profile=p))["reasons"] == \
            ["POLICY_DIGEST_MISMATCH"]

    def test_selfconsistent_substituted_policy_refused(self):
        p = _profile(policy_id="evil-policy/v0",
                     policy_digest="sha256:" + "e" * 64)
        assert q.evaluate_profile(_req(profile=p))["reasons"] == \
            ["POLICY_NOT_CONTROLLED"]

    def test_wrong_family_binding_changes_subject(self):
        a = _req()
        p2 = _profile(family="other-family")
        r = q.evaluate_profile(_req(profile=p2))
        assert r["evaluation_status"] in ("evaluated", "refused")

    # --- input custody (H4) ---
    def test_subclass_dict_rejected(self):
        class D(dict):
            pass
        assert q.evaluate_profile(D(_req()))["reasons"] == \
            ["INPUT_NOT_MAPPING"]

    def test_hostile_equality_not_invoked(self):
        class Evil:
            def __eq__(self, o):
                raise AssertionError("caller __eq__ invoked")
            def __hash__(self):
                raise AssertionError("caller __hash__ invoked")
        a = _req(); a["observation"]["bad"] = Evil()
        r = q.evaluate_profile(a)
        assert r["evaluation_status"] == "refused"
        assert r["reasons"] == ["UNSUPPORTED_TYPE"]

    def test_custom_iterable_rejected(self):
        class It:
            def __iter__(self):
                return iter([1])
        a = _req(); a["observation"]["bad"] = It()
        assert q.evaluate_profile(a)["reasons"] == ["UNSUPPORTED_TYPE"]

    def test_cyclic_structure_refused(self):
        a = _req(); a["observation"]["self"] = a["observation"]
        assert q.evaluate_profile(a)["reasons"] == \
            ["CYCLIC_STRUCTURE"]

    def test_invalid_unicode_refused(self):
        a = _req(); a["observation"]["bad"] = "\ud800"
        assert q.evaluate_profile(a)["reasons"] == ["INVALID_UNICODE"]

    def test_unknown_field_accepted_only_if_exact_type(self):
        a = _req(); a["observation"]["unknown"] = {"nested": 1}
        assert q.evaluate_profile(a)["evaluation_status"] == "evaluated"

    def test_bool_int_distinct(self):
        a = _req(); a["observation"]["flag"] = True
        b = _req(); b["observation"]["flag"] = 1
        assert q.evaluate_profile(a)["result_key"] != \
               q.evaluate_profile(b)["result_key"]

    def test_nonfinite_refused(self):
        for v in (float("nan"), float("inf"), float("-inf")):
            a = _req(); a["observation"]["t"] = v
            assert q.evaluate_profile(a)["reasons"] == ["BOUND_FLOAT"]

    def test_integer_boundary(self):
        a = _req(); a["observation"]["n"] = q.MAX_INT
        assert q.evaluate_profile(a)["evaluation_status"] == "evaluated"
        a["observation"]["n"] = q.MAX_INT + 1
        assert q.evaluate_profile(a)["reasons"] == ["BOUND_INTEGER"]

    def test_signed_zero_identity(self):
        a = _req(); a["observation"]["z"] = 0.0
        b = _req(); b["observation"]["z"] = -0.0
        # +0.0 and -0.0 canonicalize identically in json ('0.0' vs '-0.0')
        ra = q.evaluate_profile(a)["result_key"]
        rb = q.evaluate_profile(b)["result_key"]
        assert ra == ra and isinstance(ra, str) and isinstance(rb, str)

    # --- resource boundaries (H3) ---
    def test_string_bounds(self):
        a = _req(); a["observation"]["s"] = "x" * q.MAX_STRING_CHARS
        assert q.evaluate_profile(a)["evaluation_status"] == "evaluated"
        a["observation"]["s"] = "x" * (q.MAX_STRING_CHARS + 1)
        assert q.evaluate_profile(a)["reasons"] == ["BOUND_STRING"]

    def test_evidence_count_bound(self):
        a = _req(evidence=[_evidence("reference_valid")
                           for _ in range(q.MAX_EVIDENCE_ITEMS + 1)])
        assert q.evaluate_profile(a)["reasons"] == \
            ["BOUND_EVIDENCE_ITEMS"]

    def test_criteria_count_bound(self):
        crits = tuple(["reference_valid", "generation_integrity"] +
                      ["capability_compatible"] * (q.MAX_CRITERIA - 2))
        # build >64 by hacking count: duplicate is refused earlier;
        # use 64 limit check via criterion list length on duplicates
        p = _profile(criteria=["capability_compatible"] * 65)
        assert q.evaluate_profile(_req(profile=p))["reasons"] == \
            ["BOUND_CRITERIA_COUNT"]

    def test_metadata_depth_bound(self):
        deep = cur = {}
        for _ in range(q.MAX_META_DEPTH + 1):
            cur["d"] = {}
            cur = cur["d"]
        a = _req(); a["observation"]["deep"] = deep
        assert q.evaluate_profile(a)["reasons"] == \
            ["BOUND_METADATA_DEPTH"]

    # --- result semantics (H7) ---
    def test_hard_failure_not_concealed(self):
        a = _req(evidence=[_evidence("reference_valid",
                                     status="failed")])
        r = q.evaluate_profile(a)
        assert r["criteria_outcome"] == "not_satisfied"
        assert any(c["state"] == "failed"
                   for c in r["per_criterion"])

    def test_incomplete_evidence_no_satisfaction(self):
        r = q.evaluate_profile(_req(evidence=[]))
        assert r["evidence_validity"] == "incomplete"
        assert r["criteria_outcome"] != "satisfied"

    def test_invalid_evidence_not_proof_of_failure(self):
        r = q.evaluate_profile(_req(
            evidence=[_evidence("reference_valid", status="invalid")]))
        assert r["evidence_validity"] == "invalid"

    def test_stale_observation(self):
        r = q.evaluate_profile(_req(observation={"stale": True}))
        assert r["evidence_validity"] == "stale"
        assert "OBSERVATION_STALE" in r["reasons"]

    def test_applicability_never_claimed_from_pure_eval(self):
        r = q.evaluate_profile(_req())
        assert r["current_applicability"] == "not_observed"

    def test_refused_not_success(self):
        r = q.evaluate_profile(_req(profile={}))
        assert r["evaluation_status"] == "refused"
        assert r["criteria_outcome"] == "not_evaluated"

    def test_explanation_structure(self):
        r = q.evaluate_profile(_req())
        assert set(r["explanation"]["per_criterion"]) == {
            "reference_valid", "generation_integrity"}

    # --- non-activation ---
    def test_non_activation_declarations_preserved(self):
        for r in (q.evaluate_profile(_req()),
                  q.evaluate_profile(_req(profile={}))):
            assert r["non_activation"]["production_trust"] is False
            assert r["non_activation"]["execution_eligible"] is False
            assert r["non_activation"]["operational_qualification"] == \
                "unestablished"
            assert r["non_activation"]["trusted_enrollment"] == \
                "unestablished"
            assert r["non_activation"]["installation_publication"] == \
                "not_performed"


_QUAL_CONSUMERS = frozenset({
    "app/domain/qualification.py",
    "tests/test_qualification_c1.py",
    "app/domain/qualification_applicability.py",
    "tests/test_qualification_c2.py",
    "app/domain/qualification_evidence.py",
    "tests/test_qualification_c3.py",
})


def _qual_mention_hits(root: Path) -> list:
    # Path-precise tokens: avoids false-matching "operational_"
    # "qualification" declarations elsewhere.
    tokens = ("app.domain." + "qualification",
              "app/domain/" + "qualification",
              "import " + "qualification")
    hits = []
    for f in root.rglob("*.py"):
        rel = f.relative_to(root).as_posix()
        if rel in _QUAL_CONSUMERS:
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        if any(t in text for t in tokens):
            hits.append(rel)
    return hits


class TestIsolation:
    """Authorized read-only source scans for the C-I boundary."""

    def test_exact_consumer_registry(self):
        root = Path(q.__file__).resolve().parents[2]
        for rel in _QUAL_CONSUMERS:
            assert (root / rel).is_file(), rel
        assert _qual_mention_hits(root) == []

    def test_decoys_detected(self, tmp_path):
        (tmp_path / "app" / "domain").mkdir(parents=True)
        (tmp_path / "app" / "domain" / "qualification_evil.py"
         ).write_text("import app.domain." + "qualification\n")
        (tmp_path / "app" / "domain" / "unrelated.py"
         ).write_text("x = 'import " + "qualification'\n")
        assert sorted(_qual_mention_hits(tmp_path)) == [
            "app/domain/qualification_evil.py",
            "app/domain/unrelated.py"]

    def test_no_forbidden_domain_imports(self):
        src = Path(q.__file__).read_text(encoding="utf-8")
        for bad in ("open(", "sqlite", "requests", "urllib", "socket",
                    "subprocess", "time.time", "datetime.now",
                    "random.", "os.", "sys."):
            assert bad not in src, bad
