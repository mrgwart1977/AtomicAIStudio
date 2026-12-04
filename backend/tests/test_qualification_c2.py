"""U-5d-0b Phase beta-3-C-II — association and applicability tests.

TestAssociation — pure functional tests (no fs/sleeps/subprocess/
network/clock). Historical C-I results are fabricated as well-formed
`qual-result/v0` fixtures whose embedded identities are recomputed by
the C-II algorithms under test; pinned canonical vectors prove
byte-identical interop with the C-I identity algorithms without any
module import.

TestIsolation — authorized read-only source scans for the C-II
consumer boundary.
"""

import hashlib
import json
from pathlib import Path

import pytest

import app.domain.qualification_applicability as ap


# Canonical vectors produced by the real C-I evaluator (single source-
# grounded reference, recorded as constants — no runtime import):
#
#   subject {rref sha256:aa.., gen-1, enr-1, prof-synth-1}
#   -> sha256:c3cf33a6a2291a24bfc20dc432cb4eb15d1349d5cf95560cabaa072df148901b
#   subject + hwid_context="hw-1"
#   -> sha256:3b4b158eaaf3c9ecf9a08fecd459cd982f806184e2a4204416e6f54e54405294
#   result body -> sha256:9d96772cb610c44ae90d0cf2e978010d7ed0b6135c35a73068233ab04009e7cf

_SUBJECT_VECTOR = ("sha256:c3cf33a6a2291a24bfc20dc432cb4eb15d"
                   "1349d5cf95560cabaa072df148901b")
_SUBJECT_HW_VECTOR = ("sha256:3b4b158eaaf3c9ecf9a08fecd459cd"
                      "982f806184e2a4204416e6f54e54405294")
_RESULT_VECTOR = ("sha256:9d96772cb610c44ae90d0cf2e978010d7ed0"
                  "b6135c35a73068233ab04009e7cf")


def _subject(**kw):
    s = {
        "rref_digest": "sha256:" + "a" * 64,
        "generation_id": "gen-1",
        "enrollment_instance_id": "enr-1",
        "profile_id": "prof-synth-1",
    }
    s.update(kw)
    return s


def _result(subject=None, criteria_outcome="satisfied", **kw):
    """Fabricate a well-formed qual-result/v0 fixture."""
    subject_key = ap._subject_key(subject or _subject())
    r = {
        "contract": "qual-result/v0",
        "evaluator": "evaluator/0.1",
        "subject_key": subject_key,
        "evaluation_status": "evaluated",
        "evidence_validity": "valid",
        "criteria_outcome": criteria_outcome,
        "current_applicability": "not_observed",
        "per_criterion": [
            {"criterion": "reference_valid",
             "state": "satisfied" if criteria_outcome == "satisfied"
             else "failed",
             "reason": "OK" if criteria_outcome == "satisfied"
             else "EVIDENCE_MISSING"},
            {"criterion": "generation_integrity",
             "state": "satisfied" if criteria_outcome == "satisfied"
             else "failed",
             "reason": "OK" if criteria_outcome == "satisfied"
             else "EVIDENCE_MISSING"},
        ],
        "reasons": [],
        "evidence_digest": "sha256:" + "2" * 64,
        "inputs_digest": "sha256:" + "1" * 64,
        "profile_digest": "sha256:" + "3" * 64,
        "profile_id": "prof-synth-1",
        "policy_id": "synthetic-generic/v0",
        "non_activation": dict(ap.NON_ACTIVATION),
    }
    r.update(kw)
    r["result_key"] = ap._result_key(r)
    return r


def _obs(enrollment="effective", integrity="match", **groups):
    o = {
        "enrollment": {"status": enrollment},
        "integrity": {"status": integrity},
        "freshness": {"evaluation_time": 2000,
                      "observation_time": 1000},
    }
    o.update(groups)
    return o


def _app(result=None, subject=None, observations=None, **extra):
    req = {
        "schema_version": "v0",
        "result": result if result is not None else _result(),
        "subject": subject if subject is not None else _subject(),
        "observations": observations if observations is not None
        else _obs(),
    }
    req.update(extra)
    return ap.assess_applicability(req)


class TestInterop:
    """Pinned vectors prove byte-identical C-I identity algorithms."""

    def test_subject_key_vector(self):
        assert ap._subject_key(_subject()) == _SUBJECT_VECTOR

    def test_subject_key_hw_vector(self):
        assert ap._subject_key(_subject(hwid_context="hw-1")) == \
            _SUBJECT_HW_VECTOR

    def test_result_key_vector(self):
        r = _result()
        assert r["result_key"] == _RESULT_VECTOR


class TestAssociation:
    def test_exact_association_applicable(self):
        r = _app()
        assert r["applicability"] == "applicable"
        assert r["app_key"].startswith("sha256:")
        assert r["historical_criteria_outcome"] == "satisfied"

    def test_deterministic(self):
        assert _app()["app_key"] == _app()["app_key"]

    def test_wrong_generation_not_applicable(self):
        r = _app(subject=_subject(generation_id="gen-2"))
        assert r["applicability"] == "not_applicable"
        assert any(f["code"] == "SUBJECT_MISMATCH"
                   for f in r["findings"])

    def test_wrong_enrollment_instance(self):
        r = _app(subject=_subject(enrollment_instance_id="enr-2"))
        assert r["applicability"] == "not_applicable"

    def test_wrong_rref(self):
        r = _app(subject=_subject(rref_digest="sha256:" + "b" * 64))
        assert r["applicability"] == "not_applicable"

    def test_wrong_profile_in_subject(self):
        r = _app(subject=_subject(profile_id="prof-other"))
        assert r["applicability"] == "not_applicable"

    def test_tampered_result_refused(self):
        res = _result(); res["evaluator"] = "evaluator/9.9"
        r = _app(result=res)
        assert r["evaluation_status"] == "refused"

    def test_tampered_result_field_invalidates_identity(self):
        res = _result()
        res["criteria_outcome"] = "satisfied"
        res["evidence_validity"] = "inconsistent"  # not recomputed
        assert _app(result=res)["evaluation_status"] == "refused"

    def test_malformed_result_refused(self):
        assert _app(result={"contract": "qual-result/v0"})[
            "evaluation_status"] == "refused"

    def test_revoked_enrollment_not_applicable(self):
        r = _app(observations=_obs(enrollment="revoked"))
        assert r["applicability"] == "not_applicable"
        assert any(f["code"] == "ENROLLMENT_REVOKED"
                   for f in r["findings"])

    def test_invalidated_enrollment_not_applicable(self):
        assert _app(observations=_obs(enrollment="invalidated"))[
            "applicability"] == "not_applicable"

    def test_superseded_enrollment_superseded(self):
        r = _app(observations=_obs(enrollment="superseded"))
        assert r["applicability"] == "superseded"
        assert any(f["code"] == "ENROLLMENT_SUPERSEDED"
                   for f in r["findings"])

    def test_absent_vs_missing_distinct(self):
        ra = _app(observations=_obs(enrollment="absent_authoritative"))
        rm = _app(observations=_obs(enrollment="missing"))
        assert ra["applicability"] == "not_applicable"
        assert rm["applicability"] == "uncertain"

    def test_busy_ledger_uncertain(self):
        assert _app(observations=_obs(enrollment="busy"))[
            "applicability"] == "uncertain"

    def test_unrelated_enrollment_uncertain(self):
        assert _app(observations=_obs(enrollment="unrelated"))[
            "applicability"] == "uncertain"

    def test_malformed_enrollment_uncertain(self):
        assert _app(observations=_obs(enrollment="malformed"))[
            "applicability"] == "uncertain"

    def test_missing_enrollment_obs_uncertain(self):
        o = _obs(); del o["enrollment"]
        assert _app(observations=o)["applicability"] == "uncertain"

    def test_unknown_enrollment_status_refused(self):
        assert _app(observations=_obs(enrollment="bogus"))[
            "evaluation_status"] == "refused"

    def test_integrity_mismatch_not_applicable(self):
        r = _app(observations=_obs(integrity="mismatch"))
        assert r["applicability"] == "not_applicable"
        assert any(f["code"] == "INTEGRITY_MISMATCH"
                   for f in r["findings"])

    def test_stale_integrity_uncertain(self):
        assert _app(observations=_obs(integrity="stale"))[
            "applicability"] == "uncertain"

    def test_unrelated_integrity_uncertain(self):
        assert _app(observations=_obs(integrity="unrelated"))[
            "applicability"] == "uncertain"

    def test_missing_integrity_obs_uncertain(self):
        o = _obs(); del o["integrity"]
        assert _app(observations=o)["applicability"] == "uncertain"

    def test_hw_mismatch_not_applicable(self):
        s = _subject(hwid_context="hw-1")
        r = _app(result=_result(subject=s), subject=s,
                 observations=_obs(hardware={"status": "mismatch"}))
        assert r["applicability"] == "not_applicable"

    def test_hw_missing_when_required_uncertain(self):
        s = _subject(hwid_context="hw-1")
        r = _app(result=_result(subject=s), subject=s)
        assert r["applicability"] == "uncertain"
        assert any(f["code"] == "HW_UNCERTAIN" for f in r["findings"])

    def test_hw_not_required_bypass_blocked(self):
        s = _subject(hwid_context="hw-1")
        r = _app(result=_result(subject=s), subject=s,
                 observations=_obs(hardware={"status": "not_required"}))
        assert r["applicability"] == "uncertain"

    def test_hw_match_applicable(self):
        s = _subject(hwid_context="hw-1")
        r = _app(result=_result(subject=s), subject=s,
                 observations=_obs(hardware={"status": "match"}))
        assert r["applicability"] == "applicable"

    def test_cfg_mismatch_not_applicable(self):
        s = _subject(lcfg_context="lc-1")
        r = _app(result=_result(subject=s), subject=s,
                 observations=_obs(config={"status": "mismatch"}))
        assert r["applicability"] == "not_applicable"

    def test_multi_device_distinct_subject(self):
        s1 = _subject(hwid_context="hw-1")
        s2 = _subject(hwid_context="hw-1+hw-2")
        r1 = _app(result=_result(subject=s1), subject=s1,
                  observations=_obs(hardware={"status": "match"}))
        r2 = _app(result=_result(subject=s2), subject=s2,
                  observations=_obs(hardware={"status": "match"}))
        assert r1["subject_key"] != r2["subject_key"]

    def test_policy_mismatch_not_applicable(self):
        r = _app(observations=_obs(policy={"status": "mismatch"}))
        assert r["applicability"] == "not_applicable"
        assert any(f["code"] == "POLICY_MISMATCH" for f in r["findings"])

    def test_policy_unknown_uncertain(self):
        assert _app(observations=_obs(policy={"status": "unknown"}))[
            "applicability"] == "uncertain"

    def test_profile_mismatch_not_applicable(self):
        r = _app(observations=_obs(
            profile={"status": "match",
                     "profile_digest": "sha256:" + "0" * 64}))
        assert r["applicability"] == "not_applicable"
        assert any(f["code"] == "PROFILE_MISMATCH" for f in r["findings"])

    def test_stale_freshness_uncertain(self):
        o = _obs(); o["freshness"]["stale"] = True
        assert _app(observations=o)["applicability"] == "uncertain"

    def test_future_timestamp_uncertain(self):
        o = _obs(); o["freshness"]["future"] = True
        assert _app(observations=o)["applicability"] == "uncertain"

    def test_contradictory_chronology_uncertain(self):
        o = _obs(); o["freshness"]["contradictory"] = True
        assert _app(observations=o)["applicability"] == "uncertain"

    def test_missing_chronology_uncertain(self):
        o = _obs(); o["freshness"]["missing"] = True
        assert _app(observations=o)["applicability"] == "uncertain"

    def test_mixed_context_incoherent(self):
        o = _obs()
        o["enrollment"]["context_id"] = "ctx-1"
        o["integrity"]["context_id"] = "ctx-2"
        r = _app(observations=o)
        assert r["applicability"] == "uncertain"
        assert any(f["code"] == "CONTEXT_INCOHERENT"
                   for f in r["findings"])

    def test_coherent_context_accepted(self):
        o = _obs()
        o["enrollment"]["context_id"] = "ctx-1"
        o["integrity"]["context_id"] = "ctx-1"
        assert _app(observations=o)["applicability"] == "applicable"

    def test_simultaneous_block_and_uncertain(self):
        r = _app(observations=_obs(enrollment="revoked",
                                   integrity="uncertain"))
        assert r["applicability"] == "not_applicable"
        codes = {f["code"] for f in r["findings"]}
        assert "ENROLLMENT_REVOKED" in codes
        assert "INTEGRITY_UNCERTAIN" in codes

    def test_superseded_beats_uncertain(self):
        r = _app(observations=_obs(enrollment="superseded",
                                   integrity="uncertain"))
        assert r["applicability"] == "superseded"

    def test_failed_historical_not_applicable(self):
        r = _app(result=_result(criteria_outcome="not_satisfied"))
        assert r["applicability"] == "not_applicable"
        assert any(f["code"] == "CRITERIA_NOT_SATISFIED"
                   for f in r["findings"])

    def test_different_observations_different_key(self):
        a = _app()
        b = _app(observations=_obs(integrity="stale"))
        assert a["app_key"] != b["app_key"]

    def test_same_verdict_different_inputs_distinct_key(self):
        a = _app(observations=_obs(enrollment="busy"))
        b = _app(observations=_obs(enrollment="unrelated"))
        assert a["applicability"] == b["applicability"] == "uncertain"
        assert a["app_key"] != b["app_key"]

    def test_applicable_not_qualification(self):
        r = _app()
        assert r["applicability"] == "applicable"
        assert r["non_activation"]["operational_qualification"] == \
            "unestablished"
        assert r["non_activation"]["execution_eligible"] is False

    # --- custody + bounds ---
    def test_non_dict_input_refused(self):
        assert ap.assess_applicability(
            ["not", "a", "dict"])["evaluation_status"] == "refused"

    def test_cyclic_refused(self):
        req = {"result": _result(), "subject": _subject(),
               "observations": _obs()}
        req["observations"]["freshness"]["self"] = \
            req["observations"]["freshness"]
        assert ap.assess_applicability(
            req)["evaluation_status"] == "refused"

    def test_snapshot_count_bound(self):
        o = _obs()
        for i in range(7):
            o[f"extra{i}"] = {"status": "match"}
        assert _app(observations=o)["evaluation_status"] == "refused"

    def test_non_activation_on_refused(self):
        r = ap.assess_applicability({})
        assert r["non_activation"]["production_trust"] is False
        assert r["non_activation"]["installation_publication"] == \
            "not_performed"

    def test_findings_stable_order(self):
        r = _app(observations=_obs(enrollment="revoked",
                                   integrity="mismatch"))
        keys = [(f["dimension"], f["code"]) for f in r["findings"]]
        assert keys == sorted(keys)


_APP_CONSUMERS = frozenset({
    "app/domain/qualification_applicability.py",
    "tests/test_qualification_c2.py",
    "tests/test_qualification_c1.py",
    "app/domain/qualification_evidence.py",
    "tests/test_qualification_c3.py",
})


def _app_mention_hits(root: Path) -> list:
    tokens = ("app.domain.qualification_" + "applicability",
              "app/domain/qualification_" + "applicability",
              "import qualification_" + "applicability",
              "from app.domain.qualification_" + "applicability")
    hits = []
    for f in root.rglob("*.py"):
        rel = f.relative_to(root).as_posix()
        if rel in _APP_CONSUMERS:
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        if any(t in text for t in tokens):
            hits.append(rel)
    return hits


class TestIsolation:
    """Authorized read-only source scans for the C-II boundary."""

    def test_exact_consumer_registry(self):
        root = Path(ap.__file__).resolve().parents[2]
        for rel in _APP_CONSUMERS:
            assert (root / rel).is_file(), rel
        assert _app_mention_hits(root) == []

    def test_decoys_detected(self, tmp_path):
        (tmp_path / "app" / "domain").mkdir(parents=True)
        (tmp_path / "app" / "domain" / "evil.py").write_text(
            "import app.domain.qualification_" + "applicability\n")
        assert _app_mention_hits(tmp_path) == ["app/domain/evil.py"]

    def test_no_forbidden_domain_imports(self):
        src = Path(ap.__file__).read_text(encoding="utf-8")
        for bad in ("open(", "sqlite", "requests", "urllib", "socket",
                    "subprocess", "time.time", "datetime.now",
                    "random.", "os.", "sys."):
            assert bad not in src, bad
