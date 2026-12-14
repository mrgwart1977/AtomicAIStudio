"""REHP-2-H2: ratified collection-digest convention regression.

Known-answer and negative-control coverage for the ratified recipes
``nodeid-set-lf-utf8/v1`` and ``nodeid-order-lf-utf8/v1`` and for the
production derive-versus-assert comparison path in
``governance.integrated_verify``.

Origin: F-2-235 — OD91 asserted raw-file-byte SHA-256 values as the
"canonical" collection digests (convention confusion; corrected under
OD99).  These tests pin the EXACT convention so the same class of
defect cannot reach a ratified record again.

Fixture provenance: every expected constant below is an independently
established literal — the serialized payloads are listed verbatim in
comments so the constant can be hand-verified (UTF-8 bytes, LF-joined,
no trailing LF); they are NOT derived from the implementation under
test.
"""

import hashlib
import os

import pytest

from governance import integrated_verify as iv
from governance import publication as _pub

# ---------------------------------------------------------------- fixtures
# Fixed known-answer identity set (emitted order deliberately unsorted;
# includes a parametrized id and a non-ASCII id to pin UTF-8 handling).
FX_EMITTED = [
    "tests/test_h2b.py::test_zed",
    "tests/test_h2a.py::test_alpha[0]",
    "tests/test_h2b.py::test_aardvark",
    "tests/test_h2a.py::test_üñí_Ω",
    "tests/test_h2c.py::TestMid::test_m1",
    "tests/test_h2a.py::test_beta[param-x]",
]
FX_SORTED = sorted(FX_EMITTED)

# sha256 of the UTF-8 bytes of:
#   "tests/test_h2a.py::test_alpha[0]\ntests/test_h2a.py::test_beta[param-x]\n"
#   "tests/test_h2a.py::test_üñí_Ω\ntests/test_h2b.py::test_aardvark\n"
#   "tests/test_h2b.py::test_zed\ntests/test_h2c.py::TestMid::test_m1"
# (six identities, code-point sorted, LF-joined, NO trailing LF)
FX_SET_DIGEST = (
    "f1064cf57be91bcdebfad0cee492eeb4035ff58d4e0709f15b85ba38cd231acd")
# sha256 of the same six identities LF-joined in FX_EMITTED order.
FX_ORDER_DIGEST = (
    "acb6578fee2b8b3c5a5145eafb141b5f38fa360f741e068c61782e75f454b866")

# Tampered serializations of the same set (recorded so the negative
# controls assert these are DIFFERENT conventions, not equal results).
FX_SET_WITH_TRAILING_LF = (
    "d9d874ed7ead5d13995bd259baa46afc7eca38da67244e3066e9090ba66a106f")
FX_SET_WITH_CRLF = (
    "62341a9b98b5e95afedcf5c97313baae79f6c47fc3a1a5dcf78b867205b392c3")

# Reconstruction fixture: base population + increment (membership and
# order verified exactly, not arithmetic alone).
RECON_BASE = [f"tests/test_recon.py::test_b{i:02d}" for i in range(1, 9)]
RECON_INC = [f"tests/test_recon.py::test_i{i:02d}" for i in range(1, 5)]
RECON_ALL = RECON_BASE + RECON_INC
RECON_EMITTED = RECON_INC[:2] + RECON_BASE + RECON_INC[2:]
RECON_SET_DIGEST = (
    "60960548f76453741fb00e4aa39b3e3cf1f7d279e9b36ca173bf9907dff8721b")
RECON_ORDER_DIGEST = (
    "5da9aacbb2885ad2b27ce2e4e9f88020e23e75fa96771d4a6296f09abd30cdff")

# Ratified promotion authority for the active 5,138-node baseline
# (DEC-REHP2-C-R1-OD99) — recorded constants; the recipe functions are
# what produce these values from the canonical collection.
RATIFIED_SET_5138 = (
    "dd02126eca79bf52076457ce4ca28f54bc81c737a8b7e363a695c25203f34527")
RATIFIED_ORDER_5138 = (
    "30c7991a6dc3aa516fea4806f26ae31e235c1e910256d3fd761bd3c15fd2df1b")


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class TestKnownAnswerDigests:
    """H2-01..02, 06..09: exact recipe, unicode, whitespace, permutations."""

    def test_h2_known_answer_set_digest(self):
        assert iv.canonical_set_sha256(FX_EMITTED) == FX_SET_DIGEST

    def test_h2_known_answer_order_digest(self):
        assert iv.collection_order_sha256(FX_EMITTED) == FX_ORDER_DIGEST

    def test_h2_unicode_utf8_serialization(self):
        # The non-ASCII identity must be UTF-8 encoded — recompute the
        # expected set digest by hand-serializing the fixture.
        payload = "\n".join(FX_SORTED).encode("utf-8")
        assert _sha(payload) == FX_SET_DIGEST

    def test_h2_exact_whitespace_preserved(self):
        # A trailing-space identity is a DIFFERENT identity — no
        # normalization is applied to node-ID content.
        padded = FX_SORTED + ["tests/test_h2a.py::test_alpha[0] "]
        assert iv.canonical_set_sha256(padded) != FX_SET_DIGEST
        # and the padded identity itself is preserved verbatim in scope
        assert "test_alpha[0] " in padded[-1]

    def test_h2_set_permutation_invariance(self):
        shuffled = [FX_EMITTED[3], FX_EMITTED[0], FX_EMITTED[5],
                    FX_EMITTED[1], FX_EMITTED[4], FX_EMITTED[2]]
        assert shuffled != FX_SORTED
        assert iv.canonical_set_sha256(shuffled) == FX_SET_DIGEST

    def test_h2_order_permutation_sensitivity(self):
        rotated = FX_EMITTED[1:] + FX_EMITTED[:1]
        assert iv.collection_order_sha256(rotated) != FX_ORDER_DIGEST
        # set digest is unaffected by emitted order
        assert iv.canonical_set_sha256(rotated) == FX_SET_DIGEST


class TestNegativeControls:
    """H2-03..05, 10: convention-confusion and duplicate rejection."""

    def test_h2_trailing_lf_control(self):
        tampered = "\n".join(FX_SORTED) + "\n"
        assert _sha(tampered.encode("utf-8")) == FX_SET_WITH_TRAILING_LF
        assert FX_SET_WITH_TRAILING_LF != FX_SET_DIGEST
        # the ratified recipe itself emits no trailing LF
        manual = _sha("\n".join(FX_SORTED).encode("utf-8"))
        assert manual == FX_SET_DIGEST

    def test_h2_crlf_separator_substitution(self):
        # CRLF record separators are a different serialization — this
        # control is about separators, not node-ID content normalization.
        tampered = "\r\n".join(FX_SORTED)
        assert _sha(tampered.encode("utf-8")) == FX_SET_WITH_CRLF
        assert FX_SET_WITH_CRLF != FX_SET_DIGEST

    def test_h2_duplicate_identity_rejected(self):
        dup = FX_EMITTED + [FX_EMITTED[0]]
        with pytest.raises(iv.IVRejected):
            iv.canonical_set_sha256(dup)
        with pytest.raises(iv.IVRejected):
            iv.collection_order_sha256(dup)

    def test_h2_raw_file_digest_substitution(self, tmp_path):
        # sha256 of the FILE BYTES of a serialization is the wrong
        # convention — the F-2-235 defect class.
        f = tmp_path / "nodeids.txt"
        f.write_bytes("\n".join(FX_SORTED).encode("utf-8") + b"\n")
        file_digest = _pub.sha256_file(str(f))
        assert file_digest == FX_SET_WITH_TRAILING_LF  # this file has LF
        assert file_digest != FX_SET_DIGEST
        # and it is NOT what the recipe produces from the same identities
        assert iv.canonical_set_sha256(FX_SORTED) == FX_SET_DIGEST


class TestComparisonPathAndReconstruction:
    """H2-11..12 + supplemental: actual derive-vs-assert rejection and
    exact membership/order reconstruction."""

    def _minimal_input(self, collection, expected_bindings=None):
        return {
            "schema": "integrated-verify-input/v1",
            "verify_id": "iv-h2",
            "occurrence": {"commit": "c" * 40, "tree": "1" * 40,
                           "ci": {"run": "1", "attempt": "1",
                                  "job": "j"}},
            "requirements": {
                "schema": "acceptance-requirements/v1",
                "requirements_id": "req-h2",
                "authority_digest": "0" * 64,
                "authority_class": "owner_dec",
                "deliverable_requirements": [
                    {"deliverable_id": "d-1", "class": "required"}]},
            "expected_scope": {"scope_id": "scope-h2",
                               "plan_digest": "0" * 64,
                               "items": []},
            "supplied_records": {"execution_records": [],
                                 "ci_records": [],
                                 "exception_records": [],
                                 "stop_records": [],
                                 "limitation_records": [],
                                 "environment_records": [],
                                 "temporal_events": [],
                                 "uem_manifests": []},
            "expected_bindings": expected_bindings or {},
            "collection": collection,
        }

    def test_h2_incorrect_asserted_digest_rejected(self):
        # asserted collection_identity vs expected binding -> mismatched.
        coll = {"canonical_set_sha256": "0" * 64}
        expected = {"collection_identity": FX_SET_DIGEST}
        res = iv.verify_integrated(
            self._minimal_input(coll, expected_bindings=expected))
        report = res["component_results"]["binding_report"]
        assert report["collection_identity"]["state"] == "mismatched"
        assert res["verdict"] == "FAIL"
        assert any(f["code"] == "BINDING_MISMATCH"
                   and "collection_identity" in f["refs"]
                   for f in res["findings"])

    def test_h2_correct_asserted_digests_accepted(self):
        coll = {"canonical_set_sha256": FX_SET_DIGEST}
        expected = {"collection_identity": FX_SET_DIGEST}
        res = iv.verify_integrated(
            self._minimal_input(coll, expected_bindings=expected))
        report = res["component_results"]["binding_report"]
        assert report["collection_identity"]["state"] == "verified"
        assert not any(
            f["code"] == "BINDING_MISMATCH"
            and "collection_identity" in f["refs"]
            for f in res["findings"])

    def test_h2_raw_file_substitution_in_comparison(self):
        # Asserting the raw-file-byte digest as collection_identity is
        # rejected by the comparison (F-2-235 defect class).
        coll = {"canonical_set_sha256": FX_SET_WITH_TRAILING_LF}
        expected = {"collection_identity": FX_SET_DIGEST}
        res = iv.verify_integrated(
            self._minimal_input(coll, expected_bindings=expected))
        report = res["component_results"]["binding_report"]
        assert report["collection_identity"]["state"] == "mismatched"
        assert res["verdict"] == "FAIL"

    def test_h2_derived_order_digest_consistency(self):
        # Successor to the OD110 defect sentinel
        # (test_h2_derived_collection_path_defect_sentinel — renamed
        # under authorized transition; old identity reconciled in
        # rehp2ha2 custody).  F-2-396 corrected: order digests are now
        # consistency-checked as evidence fields through the actual
        # entry point — no unhandled KeyError, no false verification.
        order_ref = ["collection.collection_order_sha256"]

        # correct asserted order digest + nodeids -> consistent; no
        # order finding; set identity verified when expected binding
        # supplied
        coll = {"nodeids": list(FX_EMITTED),
                "canonical_set_sha256": FX_SET_DIGEST,
                "collection_order_sha256": FX_ORDER_DIGEST}
        res = iv.verify_integrated(self._minimal_input(
            coll, expected_bindings={
                "collection_identity": FX_SET_DIGEST}))
        report = res["component_results"]["binding_report"]
        assert report["collection_identity"]["state"] == "verified"
        assert not any(f["refs"] == order_ref for f in res["findings"])

        # incorrect asserted order digest -> structured mismatch + FAIL
        bad = dict(coll)
        bad["collection_order_sha256"] = "0" * 64
        res = iv.verify_integrated(self._minimal_input(bad))
        assert res["verdict"] == "FAIL"
        assert any(f["code"] == "BINDING_MISMATCH"
                   and f["refs"] == order_ref for f in res["findings"])

        # equal-membership reorder + unchanged asserted order -> FAIL
        reordered = {"nodeids": list(reversed(FX_EMITTED)),
                     "collection_order_sha256": FX_ORDER_DIGEST}
        res = iv.verify_integrated(self._minimal_input(reordered))
        assert res["verdict"] == "FAIL"

        # raw-file digest substitution as order digest -> FAIL
        raw = {"nodeids": list(FX_EMITTED),
               "collection_order_sha256": FX_SET_WITH_TRAILING_LF}
        res = iv.verify_integrated(self._minimal_input(raw))
        assert res["verdict"] == "FAIL"

        # trailing-LF / CRLF convention digests as order -> FAIL
        for sub in (FX_SET_WITH_TRAILING_LF, FX_SET_WITH_CRLF):
            res = iv.verify_integrated(self._minimal_input(
                {"nodeids": list(FX_EMITTED),
                 "collection_order_sha256": sub}))
            assert res["verdict"] == "FAIL", sub

        # order asserted without node IDs -> explicitly unverifiable,
        # never reported as verified, verdict not PASS
        res = iv.verify_integrated(self._minimal_input(
            {"collection_order_sha256": FX_ORDER_DIGEST}))
        assert res["verdict"] != "PASS"
        assert any(f["code"] == "UNSUPPORTED_INPUT"
                   and f["refs"] == order_ref for f in res["findings"])

        # node IDs without order assertion -> works; set identity
        # derived; no order finding
        res = iv.verify_integrated(self._minimal_input(
            {"nodeids": list(FX_EMITTED)}))
        assert not any(f["refs"] == order_ref for f in res["findings"])
        assert res["component_results"]["binding_report"][
            "collection_identity"]["state"] == "unverified"

    def test_h2_exact_membership_reconstruction(self):
        assert iv.canonical_set_sha256(RECON_ALL) == RECON_SET_DIGEST
        assert iv.collection_order_sha256(RECON_EMITTED) == \
            RECON_ORDER_DIGEST

    @pytest.mark.parametrize("mut", [
        "missing", "unexpected", "equal_count_sub", "duplicate",
        "wrong_increment", "wrong_order",
    ])
    def test_h2_reconstruction_negative_controls(self, mut):
        if mut == "missing":
            ids = RECON_ALL[:-1]
        elif mut == "unexpected":
            ids = RECON_ALL + ["tests/test_recon.py::test_x99"]
        elif mut == "equal_count_sub":
            ids = RECON_ALL[:-1] + ["tests/test_recon.py::test_x99"]
        elif mut == "duplicate":
            with pytest.raises(iv.IVRejected):
                iv.canonical_set_sha256(RECON_ALL + [RECON_ALL[0]])
            return
        elif mut == "wrong_increment":
            ids = RECON_BASE + ["tests/test_recon.py::test_i09",
                                "tests/test_recon.py::test_i10",
                                "tests/test_recon.py::test_i11",
                                "tests/test_recon.py::test_i12"]
        else:  # wrong_order
            assert iv.collection_order_sha256(
                list(reversed(RECON_EMITTED))) != RECON_ORDER_DIGEST
            return
        assert len(ids) != len(RECON_ALL) or \
            iv.canonical_set_sha256(ids) != RECON_SET_DIGEST
        assert iv.canonical_set_sha256(ids) != RECON_SET_DIGEST

    def test_h2_historical_baseline_reconstruction_evidence(self):
        # Evidence note (not the ratified values themselves): the
        # historical 5040+98=5138 reconstruction arithmetic is recorded
        # for traceability; the ratified constants pin the convention.
        retained, increment = 5040, 98
        assert retained + increment == 5138
        assert len(RATIFIED_SET_5138) == 64 and \
            len(RATIFIED_ORDER_5138) == 64
