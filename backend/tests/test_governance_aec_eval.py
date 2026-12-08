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
