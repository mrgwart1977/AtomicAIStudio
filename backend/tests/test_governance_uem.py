"""REHP-1C-I UEM foundation regressions (Tier-2, 12 nodes).

Independent canonical test vectors are literal constants computed directly
from the documented canonical recipe (sorted-key compact UTF-8 JSON +
domain-separated record identity) — not derived through the module under
test. Synthetic sentinels only; no real secrets, no operational evidence.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from governance import evidence_schema as S
from governance import uem

# --- Independent canonical vectors (computed outside the module) ----------
_OCC1 = "835b5e3d16dd77cfee75592e848b4c114e3fb2b40a33446581dc5098562009ad"
_OCC2 = "4dbb5d6a3f18cd0b39fd2aad72aafe9c4e11c00493ed3e26a0f8bea86158097d"
_MDIG = "30c3dfe9669898544b483e41f38f41f0b1dc0f8fb12a13ae46322098a6c5cd06"
_ART_ID = "816e8fdad6ce70b81458a9598d73ec86517369d8634cb7a2e10f701a082b220f"
_MAN_REC = "23cd7948f0e79159d75976c7af28ee2951849c18ffe4ebba4b946d6361fd1439"
_ART_REC = "4946b6af09d76ffcadc4b33f5f862e4945e6f0ca16c1a2054a6960996d5356e9"
_Z64 = "0" * 64
_C64 = "c" * 64


def _cls(**over):
    cls = {
        "byte_availability": "complete",
        "origin": "execution",
        "representation": "raw",
        "identity_verification": "byte_verified",
        "disposition_provenance": "actual_observed",
        "sensitivity": "public_safe",
        "lifecycle": "verified_published",
    }
    cls.update(over)
    return cls


def _art(logical_id="a1", exec_ref="exec-1", **over):
    a = {
        "schema": uem.ARTIFACT_SCHEMA,
        "logical_id": logical_id,
        "content": {"sha256": _Z64, "size_bytes": 4},
        "occurrence": {"exec_ref": exec_ref},
        "classification": _cls(),
        "locator": {"root_class": "repo-relative", "path": "backend/out1"},
    }
    a.update(over)
    return a


def _man(**over):
    m = {
        "schema": uem.MANIFEST_SCHEMA,
        "manifest_id": "m1",
        "artifacts": [_art()],
    }
    m.update(over)
    return m


# ---------------------------------------------------------------------------
def test_u01_canonical_identity_and_independent_vectors():
    # Deterministic canonical encoding: key order in source does not matter.
    a = _art()
    shuffled = {k: a[k] for k in reversed(list(a))}
    assert uem.canonical_bytes(a) == uem.canonical_bytes(shuffled)
    # Independent occurrence / manifest-digest / artifact-identity vectors.
    assert uem.occurrence_identity(a) == _OCC1
    a2 = _art("a2", "exec-2")
    assert uem.occurrence_identity(a2) == _OCC2
    norm = uem.validate_manifest(_man())
    assert norm["manifest_digest"] == _MDIG
    assert norm["artifacts"][0]["occurrence_id"] == _OCC1
    assert uem.record_identity("uem-artifact", "v1", norm["artifacts"][0]) == _ART_ID
    # Domain separation: identical content, different record families.
    assert uem.record_identity("uem-manifest", "v1", {"x": 1}) == _MAN_REC
    assert uem.record_identity("uem-artifact", "v1", {"x": 1}) == _ART_REC
    assert _MAN_REC != _ART_REC
    # Semantically significant change alters identity.
    b = _art()
    b["content"] = {"sha256": _C64, "size_bytes": 4}
    assert uem.occurrence_identity(b) != _OCC1
    # Publication compatibility: canonical bytes publish non-replacing.
    from governance import publication
    import os, tempfile
    with tempfile.TemporaryDirectory() as td:
        dest = os.path.join(td, "man.json")
        tmp = publication.create_temp(td, "man-", uem.canonical_bytes(norm),
                                      max_bytes=1048576)
        pub = publication.publish_final(tmp, dest, td)
        assert pub["sha256"] == hashlib.sha256(uem.canonical_bytes(norm)).hexdigest()
        with pytest.raises(publication.PublicationConflict):
            publication.publish_final(tmp, dest, td)


def test_u02_strict_validation_refusals():
    with pytest.raises(uem.UEMRejected):
        uem.parse_manifest('{"a":1,"a":2,"schema":"x","manifest_id":"m","artifacts":[]}')
    for bad in [
        _man(schema="unified-evidence-manifest/v2"),          # unknown version
        _man(schema="protected-manifest/v1"),                  # wrong family
        {"manifest_id": "m", "artifacts": []},                 # missing schema
        _man(extra_field=1),                                   # prohibited unknown
        _man(manifest_id=""),                                  # invalid identity
        _man(manifest_id="x" * 129),
        "not-a-dict", 42, [],                                  # non-object
        _man(artifacts={}),                                    # wrong type
        _man(associations={}),
    ]:
        with pytest.raises(uem.UEMRejected):
            uem.validate_manifest(bad)
    # Integer-only fields refuse bool/float/str; malformed digest refused.
    a = _art(); a["content"] = {"sha256": _Z64, "size_bytes": True}
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(_man(artifacts=[a]))
    a = _art(); a["content"] = {"sha256": _Z64, "size_bytes": 4.5}
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(_man(artifacts=[a]))
    a = _art(); a["content"] = {"sha256": "zz", "size_bytes": 4}
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(_man(artifacts=[a]))
    a = _art(); a["occurrence"] = {"instance": 0}
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(_man(artifacts=[a]))


def test_u03_content_vs_occurrence_identity():
    # Byte-identical artifacts from different executions stay distinguishable.
    m = _man(artifacts=[_art("a1", "exec-1"), _art("a2", "exec-2")])
    norm = uem.validate_manifest(m)
    assert norm["artifacts"][0]["content"]["sha256"] == norm["artifacts"][1]["content"]["sha256"]
    assert norm["artifacts"][0]["occurrence_id"] != norm["artifacts"][1]["occurrence_id"]
    # Same content + same occurrence -> conflicting occurrence identity
    # (logical label differs but the occurrence is identical).
    dup = _man(artifacts=[_art("a1", "exec-1"), _art("a9", "exec-1")])
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(dup)
    # Declared occurrence_id must equal recomputed.
    a = _art(); a["occurrence_id"] = _OCC1
    assert uem.validate_manifest(_man(artifacts=[a]))["artifacts"][0]["occurrence_id"] == _OCC1
    a = _art(); a["occurrence_id"] = _OCC2
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(_man(artifacts=[a]))


def test_u04_archive_extracted_distinct_identities():
    arch = _art("zip", exec_ref="exec-1",
                content={"sha256": "a" * 64, "size_bytes": 1000})
    member = _art("mem", exec_ref="exec-1",
                  content={"sha256": "b" * 64, "size_bytes": 40})
    edge = {"schema": uem.ASSOC_SCHEMA, "type": "archive_member_of",
            "from": "mem", "to": "zip"}
    norm = uem.validate_manifest(
        _man(artifacts=[arch, member], associations=[edge]))
    assert norm["artifacts"][0]["content"]["sha256"] != norm["artifacts"][1]["content"]["sha256"]
    # Member identity never substitutes for archive identity.
    bad = _man(artifacts=[member],
               associations=[{"schema": uem.ASSOC_SCHEMA, "type": "archive_member_of",
                              "from": "mem", "to": "zip"}])
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(bad)


def test_u05_association_integrity():
    arts = [_art("a1", "exec-1"), _art("a2", "exec-2"), _art("a3", "exec-3")]
    # Unresolved required reference refused.
    bad = _man(artifacts=arts, associations=[
        {"schema": uem.ASSOC_SCHEMA, "type": "verifies", "from": "a1", "to": "ghost"}])
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(bad)
    # Prohibited self-reference.
    bad = _man(artifacts=arts, associations=[
        {"schema": uem.ASSOC_SCHEMA, "type": "derived_from", "from": "a1", "to": "a1"}])
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(bad)
    # Duplicate identical edges refused.
    e = {"schema": uem.ASSOC_SCHEMA, "type": "verifies", "from": "a1", "to": "a2"}
    bad = _man(artifacts=arts, associations=[e, dict(e)])
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(bad)
    # Supersedes cycle refused.
    cyc = [
        {"schema": uem.ASSOC_SCHEMA, "type": "supersedes", "from": "a1", "to": "a2",
         "correction": {"reason": "r", "scope": "this-instance-only"}},
        {"schema": uem.ASSOC_SCHEMA, "type": "supersedes", "from": "a2", "to": "a1",
         "correction": {"reason": "r", "scope": "this-instance-only"}},
    ]
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(_man(artifacts=arts, associations=cyc))
    # Unresolved external reference represented explicitly (produced_by).
    ext = {"schema": uem.ASSOC_SCHEMA, "type": "produced_by", "from": "a1",
           "to": "exec-9", "resolution": "unresolved_external"}
    norm = uem.validate_manifest(_man(artifacts=arts, associations=[ext]))
    assert norm["associations"][0]["resolution"] == "unresolved_external"
    # Artifact-typed edge cannot be external.
    bad = _man(artifacts=arts, associations=[
        {"schema": uem.ASSOC_SCHEMA, "type": "verifies", "from": "a1", "to": "a2",
         "resolution": "unresolved_external"}])
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(bad)


def test_u06_supersession_preserves_original_no_ratification():
    orig = _art("orig", exec_ref="exec-1")
    fix = _art("fix", exec_ref="exec-2",
               content={"sha256": _C64, "size_bytes": 9})
    edge = {"schema": uem.ASSOC_SCHEMA, "type": "supersedes", "from": "fix",
            "to": "orig",
            "correction": {"reason": "digest corrected", "scope": "this-instance-only"}}
    norm = uem.validate_manifest(_man(artifacts=[orig, fix], associations=[edge]))
    # Original identity preserved verbatim — correction never rewrites it.
    assert norm["artifacts"][0]["content"]["sha256"] == _Z64
    assert norm["associations"][0]["correction"]["scope"] == "this-instance-only"
    # Supersession without correction refused; ambiguous multi-successor refused.
    nofix = _man(artifacts=[orig, fix], associations=[
        {"schema": uem.ASSOC_SCHEMA, "type": "supersedes", "from": "fix", "to": "orig"}])
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(nofix)
    third = _art("third", "exec-3")
    amb = _man(artifacts=[orig, fix, third], associations=[
        edge, {"schema": uem.ASSOC_SCHEMA, "type": "supersedes", "from": "third",
               "to": "orig",
               "correction": {"reason": "x", "scope": "this-instance-only"}}])
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(amb)


def test_u07_independent_classification_dimensions():
    # Valid orthogonal combinations accepted.
    for over in [
        {},
        {"byte_availability": "partial", "identity_verification": "claimed_only"},
        {"byte_availability": "recorded_identity_only",
         "identity_verification": "identity_recorded"},
        {"byte_availability": "missing", "identity_verification": "unverified"},
        {"byte_availability": "simulated", "origin": "synthetic",
         "identity_verification": "byte_verified"},
        {"byte_availability": "derived_summary", "representation": "summary",
         "identity_verification": "unverified"},
    ]:
        a = _art(); a["classification"] = _cls(**over)
        uem.validate_manifest(_man(artifacts=[a]))
    # Impossible combinations refused.
    for over in [
        {"byte_availability": "missing", "identity_verification": "byte_verified"},
        {"byte_availability": "recorded_identity_only",
         "identity_verification": "byte_verified"},
        {"byte_availability": "derived_summary",
         "identity_verification": "byte_verified"},
        {"byte_availability": "unavailable",
         "identity_verification": "claimed_only"},
        {"sensitivity": "restricted", "representation": "raw",
         "byte_availability": "missing", "identity_verification": "unverified"},
    ]:
        a = _art(); a["classification"] = _cls(**over)
        with pytest.raises(uem.UEMRejected):
            uem.validate_manifest(_man(artifacts=[a]))


def test_u08_observation_point_distinctions():
    # Recorded-identity-only: digest present, byte availability limited —
    # a recorded digest does not establish retained bytes or verification.
    a = _art(); a["classification"] = _cls(
        byte_availability="recorded_identity_only",
        representation="identity_only",
        identity_verification="identity_recorded")
    norm = uem.validate_manifest(_man(artifacts=[a]))
    assert norm["artifacts"][0]["classification"]["identity_verification"] == "identity_recorded"
    # Synthetic + complete + byte_verified is valid yet remains synthetic —
    # origin marks it; it never upgrades to operational evidence.
    a = _art(); a["classification"] = _cls(
        byte_availability="simulated", origin="synthetic")
    norm = uem.validate_manifest(_man(artifacts=[a]))
    assert norm["artifacts"][0]["classification"]["origin"] == "synthetic"
    # Inferred disposition requires basis; supplied claims are not promoted.
    a = _art(); a["observed_disposition"] = {
        "value": "success", "provenance": "inferred"}
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(_man(artifacts=[a]))
    a["observed_disposition"]["inference_basis"] = "log line"
    uem.validate_manifest(_man(artifacts=[a]))


def test_u09_self_digest_exclusion_and_no_self_acceptance():
    norm = uem.validate_manifest(_man())
    # Declared digest equal to recomputed accepted; wrong/tampered refused.
    m = _man(); m["manifest_digest"] = norm["manifest_digest"]
    assert uem.validate_manifest(m)["manifest_digest"] == _MDIG
    m = _man(); m["manifest_digest"] = _C64
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(m)
    m = _man(); m["manifest_digest"] = "zz"
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(m)
    # Prohibited acceptance-authority fields refused (manifest cannot carry
    # acceptance requirements or authority over itself).
    for field in ("acceptance", "owner_acceptance", "ratified", "promotion",
                  "requirements", "merge_authorized"):
        m = _man(); m[field] = "NOT_EVALUATED"
        with pytest.raises(uem.UEMRejected):
            uem.validate_manifest(m)
    # Manifest self-exclusion from programmatic inventory.
    inv = uem.assemble_inventory(
        [{"path": "m.json", "sha256": _Z64, "size_bytes": 1},
         {"path": "a.json", "sha256": _Z64, "size_bytes": 1}],
        self_path="m.json")
    assert inv["count"] == 1 and inv["entries"][0]["path"] == "a.json"


def test_u10_ordered_unordered_semantics():
    # Artifact order is authored and preserved.
    m = _man(artifacts=[_art("z1", "exec-1"), _art("a0", "exec-2")])
    norm = uem.validate_manifest(m)
    assert [a["logical_id"] for a in norm["artifacts"]] == ["z1", "a0"]
    # Associations are unordered: authored order does not change identity.
    e1 = {"schema": uem.ASSOC_SCHEMA, "type": "verifies", "from": "z1", "to": "a0"}
    e2 = {"schema": uem.ASSOC_SCHEMA, "type": "receipt_for", "from": "a0", "to": "z1"}
    n1 = uem.validate_manifest(_man(artifacts=[_art("z1", "exec-1"), _art("a0", "exec-2")],
                                  associations=[e1, e2]))
    n2 = uem.validate_manifest(_man(artifacts=[_art("z1", "exec-1"), _art("a0", "exec-2")],
                                  associations=[e2, e1]))
    assert n1["manifest_digest"] == n2["manifest_digest"]
    # Duplicate logical_id refused (uniqueness required).
    dup = _man(artifacts=[_art("a1", "exec-1"), _art("a1", "exec-2")])
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(dup)


def test_u11_resource_ceiling_refusals():
    # Artifact count.
    many = [_art(f"a{i}", f"e{i}") for i in range(uem.CEILINGS["artifact_count"] + 1)]
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(_man(artifacts=many))
    # Association count (checked before content work).
    edges = [{"schema": uem.ASSOC_SCHEMA, "type": "produced_by", "from": "a1",
              "to": f"x{i}", "resolution": "unresolved_external"}
             for i in range(uem.CEILINGS["association_count"] + 1)]
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(_man(associations=edges))
    # String bound.
    a = _art(); a["locator"] = {"root_class": "repo-relative", "path": "x" * 9000}
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(_man(artifacts=[a]))
    # Metadata depth + aggregate node budget.
    deep = cur = {}
    for _ in range(17):
        cur["x"] = {}
        cur = cur["x"]
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(_man(metadata=deep))
    big = {"items": ["v"] * 5000}
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(_man(metadata=big))
    # Execution refs aggregate bound.
    arts = [_art(f"a{i}", f"e{i}") for i in range(uem.CEILINGS["execution_refs"] + 1)]
    with pytest.raises(uem.UEMRejected):
        uem.validate_manifest(_man(artifacts=arts))


def test_u12_logical_reference_and_sensitive_restrictions():
    # Valid locators.
    for p in ["backend/out1", "a/b/c.json", "x"]:
        a = _art(); a["locator"] = {"root_class": "repo-relative", "path": p}
        uem.validate_manifest(_man(artifacts=[a]))
    # Malformed/prohibited locators refused.
    for p in ["../x", "a/../b", "C:/x", "//x", "/abs", "a//b", "UPPER", "a\\b"]:
        a = _art(); a["locator"] = {"root_class": "repo-relative", "path": p}
        with pytest.raises(uem.UEMRejected):
            uem.validate_manifest(_man(artifacts=[a]))
    # Restricted evidence: no published digest, no raw representation.
    a = _art(); a["classification"] = _cls(
        sensitivity="restricted", representation="identity_only",
        byte_availability="recorded_identity_only",
        identity_verification="identity_recorded")
    with pytest.raises(uem.UEMRejected):  # sha256 present -> refused
        uem.validate_manifest(_man(artifacts=[a]))
    a["content"] = {"size_bytes": 4}
    uem.validate_manifest(_man(artifacts=[a]))  # digest absent -> ok
    # Redacted derivative with public-safe classification may carry digest.
    a = _art(); a["classification"] = _cls(sensitivity="redacted_derivative",
                                           representation="redacted_derivative")
    uem.validate_manifest(_man(artifacts=[a]))
