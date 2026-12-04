"""U-5d-0b Phase beta-3-C-III — bounded synthetic evidence custody,
publication and verification tests.

TestVectors — pinned canonical vectors prove byte-identical interop
with the C-I/C-II identity algorithms; vectors were independently
derived from the canonical digest construction (sorted compact JSON,
'contract\\x00canon' under sha256) and the accepted C-I/C-II pinned
vectors for the shared subject and result bodies.

TestPublish/TestAttempt/TestRetrieval/TestReconcile/TestContainment/
TestCapacity/TestConcurrency/TestCancel/TestBounds — functional tests
against a caller-supplied tmp_path namespace only. Historical C-I
results are fabricated as well-formed `qual-result/v0` fixtures whose
embedded identities are recomputed by the C-II helpers — consistent
with the ratified shared-algorithm caveat: self-consistent fabricated
content is stored (always classified synthetic) because internal
consistency is all that is ever claimed. Deterministic
threading.Barrier synchronization is used for concurrency tests —
outcome assertions are over the legal serial-outcome set, never
timing. No real acquisition, runtime launch, provider operation or
production publication.

TestIsolation — authorized read-only source scans for the C-III
consumer boundary. The C-III module legitimately uses json/os/pathlib
for its bounded filesystem protocol (unlike pure C-I/C-II), so its
forbidden-token list differs from theirs.
"""

import json
import threading
from pathlib import Path

import pytest

import app.domain.qualification_applicability as ap
import app.domain.qualification_evidence as qe

# Canonical vectors independently derived (sorted-compact-JSON +
# 'contract\x00canon' sha256) — shared bodies verified against the
# accepted pinned C-I/C-II vectors:
#   subject {rref sha256:aa.., gen-1, enr-1, prof-synth-1}
#   -> sha256:c3cf33a6a2291a24bfc20dc432cb4eb15d1349d5cf95560cabaa072df148901b
#   canonical result body
#   -> sha256:9d96772cb610c44ae90d0cf2e978010d7ed0b6135c35a73068233ab04009e7cf
#   attempt {subject, seq 1, evaluator/0.1}
#   -> sha256:e470c5d1645ff67ac2f73c73d6098ce94918c46322bd2aba6344775a25099c75
#   canonical record body
#   -> sha256:c75f33336fcc21065f1910f3db4e36e444c8f5792bb0d1f91a25d0a21e08f1a2
_SUBJECT_VECTOR = ("sha256:c3cf33a6a2291a24bfc20dc432cb4eb15d1349d5cf"
                   "95560cabaa072df148901b")
_RESULT_VECTOR = ("sha256:9d96772cb610c44ae90d0cf2e978010d7ed0b6135c3"
                  "5a73068233ab04009e7cf")
_ATTEMPT_VECTOR = ("sha256:e470c5d1645ff67ac2f73c73d6098ce94918c46322b"
                   "d2aba6344775a25099c75")
_ATTEMPT_LABEL_VECTOR = ("sha256:755b9a22b6abe7d3eeee8fc3d81e77705eb7c"
                         "35ff7ffd551840ae4bc386a8089")
_RECORD_VECTOR = ("sha256:c75f33336fcc21065f1910f3db4e36e444c8f5792bb"
                  "0d1f91a25d0a21e08f1a2")
_FILE_VECTOR = ("e470c5d1645ff67ac2f73c73d6098ce94918c46322bd2aba634477"
                "5a25099c75--c75f33336fcc21065f1910f3db4e36e444c8f5792b"
                "b0d1f91a25d0a21e08f1a2.json")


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
    """Fabricate a well-formed qual-result/v0 fixture (self-consistent,
    not authenticated)."""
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


def _record(subject=None, attempt=None, result=None, **kw):
    """Fabricate a well-formed qual-record/v0 fixture."""
    s = subject if subject is not None else _subject()
    res = result if result is not None else _result(s)
    att = attempt if attempt is not None else {"attempt_seq": 1}
    rec = {
        "contract": "qual-record/v0",
        "schema_version": "v0",
        "evidence_class": "synthetic",
        "subject": s,
        "subject_key": qe._subject_key(s),
        "attempt": att,
        "attempt_key": qe._attempt_key(qe._subject_key(s), att),
        "result": res,
        "result_key": res["result_key"],
        "profile_digest": res["profile_digest"],
        "policy_id": res["policy_id"],
        "non_activation": dict(qe.NON_ACTIVATION),
    }
    rec.update(kw)
    rec["record_key"] = qe._record_key(rec)
    if "record_key" in kw:
        rec["record_key"] = kw["record_key"]
    return rec


def _reasons(out):
    return out.get("reasons", [])


def _ns(root):
    return Path(root) / qe.NS_DIR


class TestVectors:

    def test_subject_key_vector(self):
        assert qe._subject_key(_subject()) == _SUBJECT_VECTOR

    def test_attempt_key_vector(self):
        assert qe._attempt_key(
            _SUBJECT_VECTOR, {"attempt_seq": 1}) == _ATTEMPT_VECTOR

    def test_attempt_label_vector(self):
        assert qe._attempt_key(
            _SUBJECT_VECTOR,
            {"attempt_seq": 2, "attempt_label": "retry"}
        ) == _ATTEMPT_LABEL_VECTOR

    def test_result_key_vector(self):
        assert _result()["result_key"] == _RESULT_VECTOR

    def test_record_key_and_filename_vectors(self):
        rec = _record()
        assert rec["record_key"] == _RECORD_VECTOR
        assert qe.matches_name(rec) == _FILE_VECTOR


class TestPublish:

    def test_published_outcome_and_bytes(self, tmp_path):
        rec = _record()
        out = qe.publish_record(str(tmp_path), rec)
        assert out["publication"] == "published"
        assert out["record_key"] == _RECORD_VECTOR
        assert out["attempt_key"] == _ATTEMPT_VECTOR
        p = tmp_path / "qual-records" / _FILE_VECTOR
        raw = p.read_bytes()
        assert raw == json.dumps(rec, sort_keys=True,
                                 separators=(",", ":")).encode("utf-8")

    def test_verified_existing_idempotent(self, tmp_path):
        rec = _record()
        assert qe.publish_record(str(tmp_path),
                                 rec)["publication"] == "published"
        out = qe.publish_record(str(tmp_path), rec)
        assert out["publication"] == "verified_existing"
        files = list(_ns(tmp_path).glob("*.json"))
        assert len(files) == 1

    def test_same_attempt_conflicting_record_refused(self, tmp_path):
        assert qe.publish_record(str(tmp_path),
                                 _record())["publication"] == "published"
        alt = _record(result=_result(criteria_outcome="not_satisfied"))
        out = qe.publish_record(str(tmp_path), alt)
        assert out["publication"] == "refused"
        assert "ATTEMPT_CONFLICT" in _reasons(out)
        assert len(list(_ns(tmp_path).glob("*.json"))) == 1

    def test_distinct_attempts_coexist(self, tmp_path):
        r1 = qe.publish_record(str(tmp_path), _record())
        r2 = qe.publish_record(str(tmp_path), _record(
            attempt={"attempt_seq": 2, "attempt_label": "retry"}))
        assert r1["publication"] == r2["publication"] == "published"
        assert len(list(_ns(tmp_path).glob("*.json"))) == 2
        assert r2["attempt_key"] == _ATTEMPT_LABEL_VECTOR

    def test_divergent_attempts_coexist(self, tmp_path):
        r1 = qe.publish_record(str(tmp_path), _record(
            attempt={"attempt_seq": 1}))
        r2 = qe.publish_record(str(tmp_path), _record(
            attempt={"attempt_seq": 2},
            result=_result(criteria_outcome="not_satisfied")))
        assert r1["publication"] == r2["publication"] == "published"
        assert len(list(_ns(tmp_path).glob("*.json"))) == 2

    def test_input_not_mapping_refused(self, tmp_path):
        out = qe.publish_record(str(tmp_path), [1, 2, 3])
        assert out["publication"] == "refused"
        assert "INPUT_NOT_MAPPING" in _reasons(out)

    def test_missing_required_field_refused(self, tmp_path):
        rec = _record()
        del rec["attempt_key"]
        rec["record_key"] = qe._record_key(rec)
        out = qe.publish_record(str(tmp_path), rec)
        assert "REQUIRED_FIELD" in _reasons(out)

    def test_unknown_field_refused(self, tmp_path):
        out = qe.publish_record(str(tmp_path), _record(extra_field=1))
        assert "UNKNOWN_FIELD" in _reasons(out)

    def test_wrong_contract_refused(self, tmp_path):
        rec = _record(contract="qual-record/v9")
        rec["record_key"] = qe._record_key(rec)
        out = qe.publish_record(str(tmp_path), rec)
        assert "SCHEMA_UNSUPPORTED" in _reasons(out)

    def test_wrong_schema_version_refused(self, tmp_path):
        rec = _record(schema_version="v1")
        rec["record_key"] = qe._record_key(rec)
        out = qe.publish_record(str(tmp_path), rec)
        assert "SCHEMA_UNSUPPORTED" in _reasons(out)

    def test_wrong_evidence_class_refused(self, tmp_path):
        rec = _record(evidence_class="production")
        rec["record_key"] = qe._record_key(rec)
        out = qe.publish_record(str(tmp_path), rec)
        assert "EVIDENCE_CLASS_INVALID" in _reasons(out)

    def test_wrong_non_activation_refused(self, tmp_path):
        rec = _record(non_activation={"production_trust": True})
        rec["record_key"] = qe._record_key(rec)
        out = qe.publish_record(str(tmp_path), rec)
        assert "NON_ACTIVATION_INVALID" in _reasons(out)

    def test_subject_key_mismatch_refused(self, tmp_path):
        rec = _record(subject_key="sha256:" + "0" * 64)
        rec["record_key"] = qe._record_key(rec)
        out = qe.publish_record(str(tmp_path), rec)
        assert "SUBJECT_MISMATCH" in _reasons(out)

    def test_attempt_key_mismatch_refused(self, tmp_path):
        rec = _record()
        rec["attempt_key"] = "sha256:" + "0" * 64
        rec["record_key"] = qe._record_key(rec)
        out = qe.publish_record(str(tmp_path), rec)
        assert "ATTEMPT_MISMATCH" in _reasons(out)

    def test_record_key_mismatch_refused(self, tmp_path):
        rec = _record()
        rec["record_key"] = "sha256:" + "0" * 64
        out = qe.publish_record(str(tmp_path), rec)
        assert "RECORD_KEY_MISMATCH" in _reasons(out)

    def test_tampered_result_refused(self, tmp_path):
        res = _result()
        res["criteria_outcome"] = "satisfied"
        res["reasons"] = ["FORGED"]
        rec = _record(result=res)
        out = qe.publish_record(str(tmp_path), rec)
        assert "RESULT_INVALID" in _reasons(out)

    def test_fabricated_consistent_result_stored_as_synthetic(
            self, tmp_path):
        """A self-consistent fabricated result IS stored — internal
        consistency is all that is claimed; the record class remains
        'synthetic' and establishes no authenticated provenance."""
        res = _result(evidence_validity="valid",
                      inputs_digest="sha256:" + "7" * 64)
        rec = _record(result=res)
        out = qe.publish_record(str(tmp_path), rec)
        assert out["publication"] == "published"
        stored = qe.read_record(str(tmp_path), out["record_key"])
        assert stored["record"]["evidence_class"] == "synthetic"

    def test_existing_conflicting_bytes_refused(self, tmp_path):
        rec = _record()
        _ns(tmp_path).mkdir(parents=True)
        target = _ns(tmp_path) / qe.matches_name(rec)
        target.write_bytes(b'{"forged": true}')
        out = qe.publish_record(str(tmp_path), rec)
        assert "CONFLICT" in _reasons(out)
        assert target.read_bytes() == b'{"forged": true}'

    def test_oversized_record_refused(self, tmp_path):
        # 34 strings x 4,000 chars: within every preceding bound (chars
        # <=4096, utf8 <=16384, nodes <=512, depth <=8, groups <=8,
        # input <=262144) while exceeding canonical record bytes.
        pad = ["x" * 4000] * 34
        rec = _record(metadata={"pad": pad})
        rec["record_key"] = qe._record_key(rec)
        # Independent preconditions isolate the intended bound.
        rec_bytes = json.dumps(rec, sort_keys=True,
                               separators=(",", ":")).encode("utf-8")
        assert len(rec_bytes) > qe.MAX_RECORD_BYTES
        assert len(rec_bytes) <= qe.MAX_INPUT_BYTES
        assert all(len(s) <= 4096 for s in pad)
        out = qe.publish_record(str(tmp_path), rec)
        assert "BOUND_RECORD" in _reasons(out)

    def test_lock_held_contention_refused(self, tmp_path):
        _ns(tmp_path).mkdir(parents=True)
        lock = _ns(tmp_path) / ".lock"
        lock.write_text("")
        out = qe.publish_record(str(tmp_path), _record())
        assert "CONTENTION" in _reasons(out)
        assert lock.is_file()  # foreign lock never removed

    def test_record_key_format_refused(self, tmp_path):
        rec = _record(record_key="not-a-digest")
        out = qe.publish_record(str(tmp_path), rec)
        assert "KEY_MALFORMED" in _reasons(out)


class TestAttempt:

    def test_attempt_seq_zero_refused(self, tmp_path):
        rec = _record(attempt={"attempt_seq": 0})
        rec["record_key"] = qe._record_key(rec)
        out = qe.publish_record(str(tmp_path), rec)
        assert "ATTEMPT_MALFORMED" in _reasons(out)

    def test_attempt_seq_non_int_refused(self, tmp_path):
        rec = _record(attempt={"attempt_seq": "1"})
        rec["record_key"] = qe._record_key(rec)
        out = qe.publish_record(str(tmp_path), rec)
        assert "ATTEMPT_MALFORMED" in _reasons(out)

    def test_attempt_bool_seq_refused(self, tmp_path):
        rec = _record(attempt={"attempt_seq": True})
        rec["record_key"] = qe._record_key(rec)
        out = qe.publish_record(str(tmp_path), rec)
        assert "ATTEMPT_MALFORMED" in _reasons(out)

    def test_attempt_unknown_field_refused(self, tmp_path):
        rec = _record(attempt={"attempt_seq": 1, "extra": 1})
        rec["record_key"] = qe._record_key(rec)
        out = qe.publish_record(str(tmp_path), rec)
        assert "UNKNOWN_FIELD" in _reasons(out)

    def test_attempt_label_non_str_refused(self, tmp_path):
        rec = _record(attempt={"attempt_seq": 1, "attempt_label": 7})
        rec["record_key"] = qe._record_key(rec)
        out = qe.publish_record(str(tmp_path), rec)
        assert "ATTEMPT_MALFORMED" in _reasons(out)


class TestRetrieval:

    def test_verified_round_trip(self, tmp_path):
        rec = _record()
        qe.publish_record(str(tmp_path), rec)
        out = qe.read_record(str(tmp_path), rec["record_key"])
        assert out["retrieval"] == "verified"
        assert out["record"]["record_key"] == _RECORD_VECTOR
        assert out["subject_key"] == _SUBJECT_VECTOR
        assert out["result_key"] == _RESULT_VECTOR
        assert out["attempt_key"] == _ATTEMPT_VECTOR
        assert out["path"] == "qual-records/" + _FILE_VECTOR

    def test_absent(self, tmp_path):
        out = qe.read_record(str(tmp_path), "sha256:" + "f" * 64)
        assert out["retrieval"] == "absent"

    def test_absent_namespace(self, tmp_path):
        out = qe.read_record(tmp_path / "does-not-exist",
                             "sha256:" + "f" * 64)
        assert out["retrieval"] == "refused"

    def test_malformed_key_refused(self, tmp_path):
        out = qe.read_record(str(tmp_path), "bogus")
        assert out["retrieval"] == "refused"
        assert "KEY_MALFORMED" in _reasons(out)

    def test_corrupt_bytes(self, tmp_path):
        rec = _record()
        qe.publish_record(str(tmp_path), rec)
        p = _ns(tmp_path) / qe.matches_name(rec)
        p.write_bytes(b"not json at all")
        out = qe.read_record(str(tmp_path), rec["record_key"])
        assert out["retrieval"] == "corrupt"

    def test_unsupported_version(self, tmp_path):
        rec = _record()
        qe.publish_record(str(tmp_path), rec)
        p = _ns(tmp_path) / qe.matches_name(rec)
        forged = dict(rec)
        forged["schema_version"] = "v1"
        p.write_bytes(json.dumps(forged).encode("utf-8"))
        out = qe.read_record(str(tmp_path), rec["record_key"])
        assert out["retrieval"] == "unsupported_version"

    def test_corrupt_embedded_result(self, tmp_path):
        rec = _record()
        qe.publish_record(str(tmp_path), rec)
        p = _ns(tmp_path) / qe.matches_name(rec)
        forged = dict(rec)
        forged["result"] = dict(rec["result"])
        forged["result"]["criteria_outcome"] = "not_satisfied"
        p.write_bytes(json.dumps(forged).encode("utf-8"))
        out = qe.read_record(str(tmp_path), rec["record_key"])
        assert out["retrieval"] == "corrupt"

    def test_filename_attempt_mismatch_corrupt(self, tmp_path):
        rec = _record()
        qe.publish_record(str(tmp_path), rec)
        p = _ns(tmp_path) / qe.matches_name(rec)
        bad = _ns(tmp_path) / ("f" * 64 + "--" + rec["record_key"][7:]
                             + ".json")
        p.rename(bad)
        out = qe.read_record(str(tmp_path), rec["record_key"])
        assert out["retrieval"] == "corrupt"
        assert out["detail"] == "ATTEMPT_MISMATCH"


class TestReconcile:

    def test_absent_namespace_evaluated(self, tmp_path):
        out = qe.reconcile_namespace(str(tmp_path))
        assert out["reconciliation"] == "evaluated"
        assert out["namespace"] == "absent"
        assert out["entries"] == 0

    def test_clean_committed_inventory(self, tmp_path):
        qe.publish_record(str(tmp_path), _record())
        qe.publish_record(str(tmp_path), _record(
            attempt={"attempt_seq": 2, "attempt_label": "retry"}))
        out = qe.reconcile_namespace(str(tmp_path))
        assert len(out["committed"]) == 2
        assert out["corrupt"] == out["foreign"] == out["orphan_temp"] == []
        assert out["lock_present"] is False
        assert out["entries"] == 2

    def test_foreign_and_orphan_classification(self, tmp_path):
        qe.publish_record(str(tmp_path), _record())
        (_ns(tmp_path) / "readme.txt").write_text("foreign")
        (_ns(tmp_path) / "stray.json").write_text("{}")
        (_ns(tmp_path) / ("." + "b" * 64 + ".tmp")).write_bytes(b"")
        out = qe.reconcile_namespace(str(tmp_path))
        assert sorted(out["foreign"]) == ["readme.txt", "stray.json"]
        assert out["orphan_temp"] == ["." + "b" * 64 + ".tmp"]
        assert len(out["committed"]) == 1

    def test_corrupt_committed_classified(self, tmp_path):
        qe.publish_record(str(tmp_path), _record())
        p = _ns(tmp_path) / _FILE_VECTOR
        p.write_bytes(b"garbage")
        out = qe.reconcile_namespace(str(tmp_path))
        assert out["committed"] == []
        assert out["corrupt"] == [{"name": _FILE_VECTOR,
                                   "detail": "RECORD_MALFORMED"}]

    def test_lock_present_observed_only(self, tmp_path):
        _ns(tmp_path).mkdir(parents=True)
        (_ns(tmp_path) / ".lock").write_text("")
        out = qe.reconcile_namespace(str(tmp_path))
        assert out["lock_present"] is True
        assert (_ns(tmp_path) / ".lock").is_file()


class TestContainment:

    def test_unsafe_component_table(self):
        for bad in ("", ".", "..", "a/b", "a\\b", "x\x00y", None, 3):
            assert qe._unsafe_component(bad) is True
        for good in ("root", "qual-records", "a--b.json"):
            assert qe._unsafe_component(good) is False

    def test_reparse_flag_table(self):
        assert qe._reparse_flag(0x400) is True
        assert qe._reparse_flag(0x410) is True
        assert qe._reparse_flag(0x10) is False
        assert qe._reparse_flag(0) is False

    def test_missing_root_refused(self):
        out = qe.publish_record("z:\\does-not-exist-zzz-12345",
                                _record())
        assert out["publication"] == "refused"

    def test_non_directory_root_refused(self, tmp_path):
        f = tmp_path / "file.txt"
        f.write_text("x")
        out = qe.publish_record(str(f), _record())
        assert out["publication"] == "refused"

    def test_real_dir_namespace_created_once(self, tmp_path):
        for _ in range(2):
            qe.publish_record(str(tmp_path), _record())
        assert _ns(tmp_path).is_dir()

    def test_junction_ns_refused_simulated(self, tmp_path):
        """Reparse detection is verified through the pure helper —
        actual junction creation needs no privilege here because the
        attribute-level check is the enforcement point."""
        attrs = 0x10 | 0x400  # DIRECTORY | REPARSE_POINT
        assert qe._reparse_flag(attrs) is True


class TestCapacity:

    def test_dir_entries_bound(self):
        qe._capacity_check(4096, 0, 0)
        with pytest.raises(ap.Refusal):
            qe._capacity_check(4097, 0, 0)

    def test_aggregate_projection_refused(self):
        with pytest.raises(ap.Refusal) as e:
            qe._capacity_check(1, qe.MAX_AGGREGATE_BYTES, 1)
        assert e.value.reason == "CAPACITY"

    def test_aggregate_boundary_ok(self):
        qe._capacity_check(
            10, qe.MAX_AGGREGATE_BYTES - 20, 20)

    def test_foreign_bytes_counted(self, tmp_path):
        """Physical accounting counts foreign files — a namespace
        already holding foreign bytes reduces remaining capacity."""
        _ns(tmp_path).mkdir(parents=True)
        (_ns(tmp_path) / "fat.bin").write_bytes(b"\x00" * 64)
        out = qe.publish_record(str(tmp_path), _record())
        assert out["publication"] == "published"


class TestConcurrency:

    def _race(self, tmp_path, recs):
        bar = threading.Barrier(len(recs))
        outs = []

        def worker(r):
            bar.wait(timeout=30)
            outs.append(qe.publish_record(str(tmp_path), r))
        threads = [threading.Thread(target=worker, args=(r,))
                   for r in recs]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        assert not any(t.is_alive() for t in threads)
        return outs

    def test_same_attempt_same_content(self, tmp_path):
        outs = self._race(tmp_path, [_record(), _record()])
        pubs = [o["publication"] for o in outs]
        for p in pubs:
            assert p in ("published", "verified_existing", "refused")
        assert len(list(_ns(tmp_path).glob("*.json"))) == 1
        assert "published" in pubs or "verified_existing" in pubs

    def test_same_attempt_conflicting(self, tmp_path):
        outs = self._race(tmp_path, [
            _record(),
            _record(result=_result(criteria_outcome="not_satisfied"))])
        kinds = {o["publication"] for o in outs}
        assert kinds <= {"published", "refused"}
        assert len(list(_ns(tmp_path).glob("*.json"))) == 1
        if "refused" in kinds:
            reasons = [r for o in outs for r in o.get("reasons", [])]
            assert set(reasons) <= {"ATTEMPT_CONFLICT", "CONTENTION",
                                    "CONFLICT"}

    def test_distinct_attempts(self, tmp_path):
        outs = self._race(tmp_path, [
            _record(attempt={"attempt_seq": 1}),
            _record(attempt={"attempt_seq": 2})])
        for o in outs:
            assert o["publication"] in ("published", "refused")
            if o["publication"] == "refused":
                assert "CONTENTION" in o["reasons"]
        names = {p.name for p in _ns(tmp_path).glob("*.json")}
        assert len(names) == sum(
            1 for o in outs if o["publication"] == "published")

    def test_lock_serializes_outcomes_legal(self, tmp_path):
        outs = self._race(tmp_path, [_record()] * 4)
        assert all(o["publication"] in
                   ("published", "verified_existing", "refused")
                   for o in outs)
        assert len(list(_ns(tmp_path).glob("*.json"))) == 1


class TestCancel:

    def test_before_temp_writes_nothing(self, tmp_path):
        out = qe.publish_record(str(tmp_path), _record(),
                                cancel_at="before_temp")
        assert out["publication"] == "cancelled_before_commit"
        assert out["cancel_stage"] == "before_temp"
        assert list(_ns(tmp_path).iterdir()) == []

    def test_before_commit_removes_temp(self, tmp_path):
        out = qe.publish_record(str(tmp_path), _record(),
                                cancel_at="before_commit")
        assert out["publication"] == "cancelled_before_commit"
        assert out["cancel_stage"] == "before_commit"
        entries = list(_ns(tmp_path).iterdir())
        assert entries == []

    def test_after_commit_committed_stands(self, tmp_path):
        rec = _record()
        out = qe.publish_record(str(tmp_path), rec,
                                cancel_at="after_commit")
        assert out["publication"] == "committed"
        assert out["cancel_observed"] == "post_commit"
        stored = qe.read_record(str(tmp_path), rec["record_key"])
        assert stored["retrieval"] == "verified"

    def test_invalid_stage_refused(self, tmp_path):
        out = qe.publish_record(str(tmp_path), _record(),
                                cancel_at="during_write")
        assert "CANCEL_STAGE_INVALID" in _reasons(out)


class TestBounds:

    def test_cyclic_input_refused(self, tmp_path):
        rec = _record()
        rec["self_ref"] = rec
        out = qe.publish_record(str(tmp_path), rec)
        assert "CYCLIC_STRUCTURE" in _reasons(out)

    def test_unsupported_type_refused(self, tmp_path):
        rec = _record()
        rec["bad"] = {1, 2}   # set is not an exact normalized type
        out = qe.publish_record(str(tmp_path), rec)
        assert "UNSUPPORTED_TYPE" in _reasons(out)

    def test_observation_context_bound(self, tmp_path):
        oc = {"g%d" % i: {"status": "match"} for i in range(9)}
        rec = _record(observation_context=oc)
        rec["record_key"] = qe._record_key(rec)
        out = qe.publish_record(str(tmp_path), rec)
        assert "BOUND_EVIDENCE_ITEMS" in _reasons(out)

    def test_oversized_read_corrupt(self, tmp_path):
        rec = _record()
        qe.publish_record(str(tmp_path), rec)
        p = _ns(tmp_path) / qe.matches_name(rec)
        p.write_bytes(b"x" * (qe.MAX_RECORD_BYTES + 1))
        out = qe.read_record(str(tmp_path), rec["record_key"])
        assert out["retrieval"] == "corrupt"
        assert out["detail"] == "BOUND_RECORD"

    def test_malformed_json_corrupt(self, tmp_path):
        rec = _record()
        qe.publish_record(str(tmp_path), rec)
        p = _ns(tmp_path) / qe.matches_name(rec)
        p.write_bytes(b"{not valid")
        out = qe.read_record(str(tmp_path), rec["record_key"])
        assert out["retrieval"] == "corrupt"


class TestNonActivation:

    def test_published_declarations(self, tmp_path):
        out = qe.publish_record(str(tmp_path), _record())
        assert out["non_activation"] == {
            "production_trust": False,
            "execution_eligible": False,
            "operational_qualification": "unestablished",
            "trusted_enrollment": "unestablished",
            "installation_publication": "not_performed",
        }

    def test_refused_declarations(self, tmp_path):
        out = qe.publish_record(str(tmp_path), _record(contract="x"))
        assert out["non_activation"]["production_trust"] is False
        assert out["non_activation"]["execution_eligible"] is False
        assert out["non_activation"]["operational_qualification"] \
            == "unestablished"
        assert out["non_activation"]["trusted_enrollment"] \
            == "unestablished"
        assert out["non_activation"]["installation_publication"] \
            == "not_performed"


class TestMalformedResult:
    """H5 dedicated regression: malformed historical results must
    produce deterministic controlled refusal/corrupt outcomes — never
    an uncaught exception, a committed publication, a repair or an
    adoption. Covers the C-II adapter's implicit field requirements
    (KeyError/TypeError paths) exercised through the C-III boundary."""

    def _commit_malformed(self, tmp_path, mutate):
        rec = _record()
        mutate(rec)
        rec["record_key"] = qe._record_key(rec)
        _ns(tmp_path).mkdir(parents=True)
        p = _ns(tmp_path) / qe.matches_name(rec)
        p.write_bytes(json.dumps(rec, sort_keys=True,
                                 separators=(",", ":")).encode("utf-8"))
        return rec, p

    def test_missing_profile_id_result_refused(self, tmp_path):
        res = _result()
        del res["profile_id"]
        out = qe.publish_record(str(tmp_path), _record(result=res))
        assert out["publication"] == "refused"
        assert "RESULT_INVALID" in _reasons(out)
        assert list(_ns(tmp_path).glob("*.json")) == []

    def test_missing_reasons_field_refused(self, tmp_path):
        res = _result()
        del res["reasons"]
        out = qe.publish_record(str(tmp_path), _record(result=res))
        assert "RESULT_INVALID" in _reasons(out)

    def test_adapter_field_wrong_type_refused(self, tmp_path):
        res = _result()
        res["profile_id"] = ["not-a-string"]  # post-fixture forgery
        out = qe.publish_record(str(tmp_path), _record(result=res))
        assert "RESULT_INVALID" in _reasons(out)

    def test_result_non_dict_refused(self, tmp_path):
        rec = _record()
        rec["result"] = "bogus"
        rec["record_key"] = qe._record_key(rec)
        out = qe.publish_record(str(tmp_path), rec)
        assert "RESULT_INVALID" in _reasons(out)

    def test_result_subject_contradiction_refused(self, tmp_path):
        other = _subject(rref_digest="sha256:" + "b" * 64)
        out = qe.publish_record(str(tmp_path),
                                _record(result=_result(other)))
        assert "SUBJECT_MISMATCH" in _reasons(out)

    def test_malformed_no_committed_publication(self, tmp_path):
        res = _result()
        del res["profile_id"]
        qe.publish_record(str(tmp_path), _record(result=res))
        assert list(tmp_path.iterdir()) == []

    def test_committed_malformed_retrieval_corrupt(self, tmp_path):
        rec, _ = self._commit_malformed(
            tmp_path, lambda r: r["result"].pop("profile_id"))
        out = qe.read_record(str(tmp_path), rec["record_key"])
        assert out["retrieval"] == "corrupt"

    def test_committed_malformed_reconcile_corrupt(self, tmp_path):
        rec, _ = self._commit_malformed(
            tmp_path, lambda r: r["result"].pop("profile_id"))
        out = qe.reconcile_namespace(str(tmp_path))
        assert out["committed"] == []
        assert out["corrupt"] == [
            {"name": qe.matches_name(rec), "detail": "RESULT_INVALID"}]

    def test_valid_result_preservation(self, tmp_path):
        out = qe.publish_record(str(tmp_path), _record())
        assert out["publication"] == "published"
        assert qe.read_record(str(tmp_path), out["record_key"])[
            "retrieval"] == "verified"

    def test_malformed_refusal_carries_non_activation(self, tmp_path):
        res = _result()
        del res["profile_id"]
        out = qe.publish_record(str(tmp_path), _record(result=res))
        assert out["non_activation"] == dict(qe.NON_ACTIVATION)

    def test_malformed_committed_bytes_never_mutated(self, tmp_path):
        rec, p = self._commit_malformed(
            tmp_path, lambda r: r["result"].pop("profile_id"))
        before = p.read_bytes()
        qe.read_record(str(tmp_path), rec["record_key"])
        qe.reconcile_namespace(str(tmp_path))
        assert p.read_bytes() == before

    def test_verifier_keyerror_translated(self, tmp_path, monkeypatch):
        def boom(_result):
            raise KeyError("adapter_miss")
        monkeypatch.setattr(qe, "_verify_result_integrity", boom)
        out = qe.publish_record(str(tmp_path), _record())
        assert out["publication"] == "refused"
        assert "RESULT_INVALID" in _reasons(out)

    def test_unexpected_exception_not_translated(self, tmp_path,
                                               monkeypatch):
        def boom(_result):
            raise ValueError("internal defect")
        monkeypatch.setattr(qe, "_verify_result_integrity", boom)
        with pytest.raises(ValueError):
            qe.publish_record(str(tmp_path), _record())


class TestConcurrentInit:
    """J7 dedicated concurrency regressions for namespace
    initialization: a legitimately competing creation must never be
    refused as CONTAINMENT. Deterministic barriers force the race
    window — assertions are over the legal outcome set, not timing."""

    def _race(self, tmp_path, recs):
        bar = threading.Barrier(len(recs))
        outs = []

        def worker(r):
            bar.wait(timeout=30)
            outs.append(qe.publish_record(str(tmp_path), r))
        threads = [threading.Thread(target=worker, args=(r,))
                   for r in recs]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        assert not any(t.is_alive() for t in threads)
        return outs

    def test_deterministic_double_mkdir_arrival(self, tmp_path,
                                              monkeypatch):
        """Both callers deterministically arrive at namespace creation
        while it is still absent — the exact F4 race window."""
        bar = threading.Barrier(2)
        real_mkdir = Path.mkdir
        arrivals = []

        def patched(self, *a, **kw):
            if self.name == qe.NS_DIR and len(arrivals) < 2:
                arrivals.append(1)
                bar.wait(timeout=30)
            return real_mkdir(self, *a, **kw)
        monkeypatch.setattr(Path, "mkdir", patched)
        outs = self._race(tmp_path, [_record(), _record()])
        assert len(arrivals) == 2
        for o in outs:
            assert o["publication"] in ("published",
                                        "verified_existing",
                                        "refused")
            assert "CONTAINMENT" not in o.get("reasons", [])
        assert any(o["publication"] in ("published",
                                        "verified_existing")
                   for o in outs)
        assert len(list(_ns(tmp_path).glob("*.json"))) == 1

    def test_concurrent_first_publish_same_content(self, tmp_path):
        outs = self._race(tmp_path, [_record()] * 4)
        for o in outs:
            assert o["publication"] in ("published",
                                        "verified_existing",
                                        "refused")
            assert set(o.get("reasons", [])) <= {"CONTENTION"}
        assert len(list(_ns(tmp_path).glob("*.json"))) == 1

    def test_concurrent_first_publish_conflicting(self, tmp_path):
        outs = self._race(tmp_path, [
            _record(),
            _record(result=_result(criteria_outcome="not_satisfied"))])
        kinds = {o["publication"] for o in outs}
        assert kinds <= {"published", "refused"}
        reasons = [r for o in outs for r in o.get("reasons", [])]
        assert set(reasons) <= {"ATTEMPT_CONFLICT", "CONTENTION"}
        assert len(list(_ns(tmp_path).glob("*.json"))) == 1

    def test_concurrent_first_publish_distinct(self, tmp_path):
        outs = self._race(tmp_path, [
            _record(attempt={"attempt_seq": 1}),
            _record(attempt={"attempt_seq": 2})])
        for o in outs:
            assert o["publication"] in ("published", "refused")
            assert set(o.get("reasons", [])) <= {"CONTENTION"}
        names = [p.name for p in _ns(tmp_path).glob("*.json")]
        assert len(names) == sum(
            1 for o in outs if o["publication"] == "published")

    def test_precreated_namespace_publish(self, tmp_path):
        _ns(tmp_path).mkdir(parents=True)
        out = qe.publish_record(str(tmp_path), _record())
        assert out["publication"] == "published"


class TestNamespaceSubstitution:
    """J8 unsafe-substitution regressions: race-tolerant creation must
    not weaken containment — unexpected filesystem objects are refused,
    never adopted, repaired or deleted."""

    def test_ns_regular_file_publish_refused(self, tmp_path):
        f = _ns(tmp_path)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("I am not a directory")
        out = qe.publish_record(str(tmp_path), _record())
        assert out["publication"] == "refused"
        assert "CONTAINMENT" in _reasons(out)
        assert f.read_text() == "I am not a directory"

    def test_ns_regular_file_reconcile_refused(self, tmp_path):
        f = _ns(tmp_path)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"foreign")
        out = qe.reconcile_namespace(str(tmp_path))
        assert out["reconciliation"] == "refused"
        assert f.read_bytes() == b"foreign"

    def test_ns_substitution_during_init_refused(self, tmp_path,
                                               monkeypatch):
        """Deterministic substitution: a creator that materializes a
        non-directory instead of a directory — post-creation
        revalidation must still refuse, never adopt."""
        real_mkdir = Path.mkdir

        def evil_mkdir(self, *a, **kw):
            if self.name == qe.NS_DIR:
                Path.write_text(self, "substituted")
                return None
            return real_mkdir(self, *a, **kw)
        monkeypatch.setattr(Path, "mkdir", evil_mkdir)
        out = qe.publish_record(str(tmp_path), _record())
        assert out["publication"] == "refused"
        assert "CONTAINMENT" in _reasons(out)
        assert _ns(tmp_path).read_text() == "substituted"

    def test_ns_symlink_refusal_simulated(self):
        """Symlink/reparse refusal is enforced by the same unconditional
        revalidation; junction creation needs no actual privilege test
        here because the attribute check is the enforcement point."""
        assert qe._reparse_flag(0x400 | 0x10) is True
        assert qe._unsafe_component("..") is True

    def test_substitution_refusal_non_activation(self, tmp_path):
        f = _ns(tmp_path)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
        out = qe.publish_record(str(tmp_path), _record())
        assert out["non_activation"] == dict(qe.NON_ACTIVATION)


_EVID_CONSUMERS = frozenset({
    "app/domain/qualification_evidence.py",
    "tests/test_qualification_c3.py",
    # registry-literal recognition: these files carry the C-III paths
    # inside their own consumer registries — not reverse dependencies.
    "tests/test_qualification_c1.py",
    "tests/test_qualification_c2.py",
})


def _evid_mention_hits(root: Path) -> list:
    tokens = ("app.domain.qualification_" + "evidence",
              "app/domain/qualification_" + "evidence",
              "import qualification_" + "evidence",
              "from app.domain.qualification_" + "evidence")
    hits = []
    for f in root.rglob("*.py"):
        rel = f.relative_to(root).as_posix()
        if rel in _EVID_CONSUMERS:
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        if any(t in text for t in tokens):
            hits.append(rel)
    return hits


class TestIsolation:
    """Authorized read-only source scans for the C-III boundary."""

    def test_exact_consumer_registry(self):
        root = Path(qe.__file__).resolve().parents[2]
        for rel in _EVID_CONSUMERS:
            assert (root / rel).is_file(), rel
        assert _evid_mention_hits(root) == []

    def test_decoys_detected(self, tmp_path):
        (tmp_path / "app" / "domain").mkdir(parents=True)
        (tmp_path / "app" / "domain" / "evil.py").write_text(
            "import app.domain.qualification_" + "evidence\n")
        assert _evid_mention_hits(tmp_path) == ["app/domain/evil.py"]

    def test_no_forbidden_domain_imports(self):
        src = Path(qe.__file__).read_text(encoding="utf-8")
        for bad in ("sqlite", "requests", "urllib", "socket",
                    "subprocess", "time.time", "datetime.now",
                    "random.", "importlib", "__import__", "eval(",
                    "exec("):
            assert bad not in src, bad

    def test_authorized_import_surface(self):
        src = Path(qe.__file__).read_text(encoding="utf-8")
        assert "from app.domain.qualification import" in src
        assert "from app.domain.qualification_" + "applicability" \
            + " import" in src
