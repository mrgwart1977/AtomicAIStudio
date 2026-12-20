"""Unified Evidence Manifest foundation (unified-evidence-manifest/v1).

Pure representation layer for REHP-1C-I: strict bounded validation,
deterministic canonical encoding reusing ``evidence_schema`` primitives,
domain-separated record identities (UEM-R11), distinct content and
occurrence identities (UEM-R12), typed associations with integrity rules
(UEM-R13), supersession semantics (UEM-R14), independent classification
dimensions (UEM-R15), observation-point distinctions (UEM-R16), strict
canonical validation (UEM-R17), resource accounting (UEM-R18),
ordered/unordered semantics (UEM-R19), logical artifact references
(UEM-R20) and sensitive-evidence restrictions (UEM-R21).

No filesystem observation, no subprocess, no publication orchestration —
canonical bytes produced here are publication-compatible; actual bounded
artifact measurement is assigned to the later authorized observation
boundary (REHP-1C-III) and integrated evaluation to REHP-1C-IV. No
application-domain imports. Development-only governance infrastructure;
never imported by production backend modules.
"""

from __future__ import annotations

import math
import re

from . import evidence_schema as S

MANIFEST_SCHEMA = "unified-evidence-manifest/v1"
ARTIFACT_SCHEMA = "uem-artifact/v1"
ASSOC_SCHEMA = "uem-association/v1"
RECORD_IDENTITY_VERSION = "v1"
OCCURRENCE_DOMAIN = "uem-occurrence"

# Architectural ceilings (DEC-REHP-114): maximum bounds, not simultaneously
# achievable capacities. Ceilings whose record families are not carried by
# the v1 manifest (artifact measurement bytes, directory entries, findings,
# result size, requirements size) are declared for the composite program
# and enforced at their owning later stage.
CEILINGS = {
    "manifest_bytes": 1048576,
    "artifact_count": 4096,
    "association_count": 16384,
    "execution_refs": 1024,
    "ci_jobs": 64,
    "ci_attempts": 16,
    "temporal_event_refs": 8192,
    "exception_refs": 256,
    "metadata_depth": 16,
    "metadata_nodes": 4096,
    "string_bytes": 8192,
}

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_INT64_MAX = 9223372036854775807

# Strict logical locator (UEM-R20): lowercase relative path segments;
# no '..', no drive letters, no UNC, no leading slash, no empty segments.
_LOCATOR_RE = re.compile(r"^[a-z0-9][a-z0-9_./-]{0,511}$")

MANIFEST_REQUIRED = frozenset({"schema", "manifest_id", "artifacts"})
MANIFEST_OPTIONAL = frozenset(
    {"associations", "metadata", "created_utc_observed",
     "evidence_root_class", "manifest_digest"}
)
# A manifest can never carry acceptance authority over itself (A4 contract,
# DEC-REHP-101): these keys are structurally prohibited.
MANIFEST_PROHIBITED = frozenset(
    {"acceptance", "owner_acceptance", "accepted", "ratified",
     "ratification", "promotion", "promoted", "approved",
     "merge_authorized", "requirements", "acceptance_requirements"}
)

ARTIFACT_REQUIRED = frozenset(
    {"schema", "logical_id", "content", "occurrence", "classification",
     "locator"}
)
ARTIFACT_OPTIONAL = frozenset(
    {"occurrence_id", "observed_disposition", "metadata"}
)

CONTENT_FIELDS = frozenset({"sha256", "size_bytes"})
OCCURRENCE_FIELDS = frozenset({"exec_ref", "ci", "instance"})
CI_FIELDS = frozenset({"run", "attempt", "job"})
LOCATOR_FIELDS = frozenset({"root_class", "path"})
ROOT_CLASSES = frozenset(
    {"repo-relative", "evidence-root", "temp", "external"}
)

BYTE_AVAILABILITY = frozenset(
    {"complete", "partial", "recorded_identity_only", "derived_summary",
     "simulated", "missing", "unavailable"}
)
ORIGIN = frozenset(
    {"execution", "ci", "authored", "derived", "synthetic", "external"}
)
REPRESENTATION = frozenset(
    {"raw", "redacted_derivative", "identity_only", "summary"}
)
IDENTITY_VERIFICATION = frozenset(
    {"byte_verified", "identity_recorded", "claimed_only", "unverified"}
)
DISPOSITION_PROVENANCE = frozenset({"actual_observed", "inferred"})
SENSITIVITY = frozenset(
    {"public_safe", "redacted_derivative", "restricted"}
)
LIFECYCLE = frozenset(
    {"draft", "finalized", "verified_published", "superseded"}
)
CLASSIFICATION_DIMS = frozenset(
    {"byte_availability", "origin", "representation",
     "identity_verification", "disposition_provenance", "sensitivity",
     "lifecycle"}
)

ASSOC_TYPES = frozenset(
    {"supersedes", "derived_from", "archive_member_of", "produced_by",
     "receipt_for", "reservation_of", "verifies"}
)
ASSOC_FIELDS = frozenset(
    {"schema", "type", "from", "to", "resolution", "correction", "note"}
)
CORRECTION_FIELDS = frozenset({"reason", "scope"})
CORRECTION_SCOPES = frozenset({"this-instance-only"})
RESOLUTIONS = frozenset({"resolved", "unresolved_external"})
# Edges where an endpoint may be an external (non-artifact) reference.
_EXTERNAL_CAPABLE = frozenset({"produced_by"})
# Edges where self-reference is prohibited.
_NO_SELF_REF = frozenset(
    {"supersedes", "derived_from", "archive_member_of"}
)
# Edges whose targets must be declared artifact logical_ids.
_ART_TO_ART = frozenset(
    {"supersedes", "derived_from", "archive_member_of",
     "receipt_for", "reservation_of", "verifies"}
)


class UEMRejected(ValueError):
    """Raised when a UEM record is malformed, oversized, unsupported or
    structurally invalid. Fail-closed: no partial acceptance."""


def _rej(msg: str) -> None:
    raise UEMRejected(msg)


def _is_str(v) -> bool:
    return isinstance(v, str)


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _echo(v, limit: int = 128) -> str:
    """Bounded, type-tagged echo for finding messages — never reproduces
    more than `limit` chars of offending input (UEM-R21)."""
    try:
        text = repr(v)
    except Exception:  # pragma: no cover - defensive
        return "<unrepresentable>"
    if len(text) > limit:
        text = text[:limit] + "...<truncated>"
    return text


def _check_text(v, name: str) -> str:
    if not _is_str(v):
        _rej(f"{name}: must be a string")
    try:
        b = v.encode("utf-8")
    except UnicodeEncodeError:
        _rej(f"{name}: invalid Unicode")
    if len(b) > CEILINGS["string_bytes"]:
        _rej(f"{name}: exceeds string bound")
    return v


def _check_int(v, name: str, lo: int = 0, hi: int = _INT64_MAX) -> int:
    if not _is_int(v):
        _rej(f"{name}: integer required (bool/float/str refused)")
    if v < lo or v > hi:
        _rej(f"{name}: out of bounds")
    return v


def _check_number_nodes(v, depth: int, budget: list) -> None:
    if depth > CEILINGS["metadata_depth"]:
        _rej("metadata: depth bound exceeded")
    budget[0] += 1
    if budget[0] > CEILINGS["metadata_nodes"]:
        _rej("metadata: aggregate node budget exceeded")
    if isinstance(v, dict):
        for k, x in v.items():
            _check_text(k, "metadata key")
            _check_number_nodes(x, depth + 1, budget)
    elif isinstance(v, (list, tuple)):
        for x in v:
            _check_number_nodes(x, depth + 1, budget)
    elif isinstance(v, bool) or v is None or _is_str(v):
        return
    elif isinstance(v, int):
        _check_int(v, "metadata integer", -_INT64_MAX)
    elif isinstance(v, float):
        if not math.isfinite(v):
            _rej("metadata: non-finite number")
    else:
        _rej("metadata: unsupported node type")


def canonical_bytes(obj) -> bytes:
    """Deterministic canonical encoding (reuses the governance primitive)."""
    return S.canonical_json_bytes(obj)


def record_identity(record_type: str, version: str, content: dict) -> str:
    """Domain-separated record identity (UEM-R11): record type and schema
    version are part of the hashed content — identities from different
    record families can never collide."""
    return S.sha256_bytes(
        S.canonical_json_bytes(
            {
                "record_type": record_type,
                "version": version,
                "content": content,
            }
        )
    )


def manifest_digest(manifest: dict) -> str:
    """SHA-256 over the canonical manifest with the digest field itself
    excluded (UEM-R4 self-digest exclusion — same self-exclusion pattern
    as the authorization-content digest)."""
    payload = {k: v for k, v in manifest.items() if k != "manifest_digest"}
    return S.sha256_bytes(S.canonical_json_bytes(payload))


def occurrence_identity(artifact: dict) -> str:
    """Occurrence identity (UEM-R12): binds content identity to the
    declared occurrence association. Byte-identical artifacts from
    different executions, CI attempts or jobs yield distinct occurrence
    identities; occurrence is never collapsed by content deduplication."""
    occ = artifact["occurrence"]
    return record_identity(
        OCCURRENCE_DOMAIN,
        RECORD_IDENTITY_VERSION,
        {
            "content": artifact["content"],
            "occurrence": occ,
        },
    )


def _check_locator(locator) -> dict:
    if not isinstance(locator, dict) or set(locator) != LOCATOR_FIELDS:
        _rej("locator: bad fields")
    if locator["root_class"] not in ROOT_CLASSES:
        _rej("locator.root_class: unsupported")
    path = locator["path"]
    _check_text(path, "locator.path")
    if not _LOCATOR_RE.match(path):
        _rej("locator.path: malformed logical locator")
    if ".." in path.split("/") or "" in path.split("/"):
        _rej("locator.path: prohibited segment")
    return dict(locator)


def _check_classification(cls) -> dict:
    if not isinstance(cls, dict) or set(cls) != CLASSIFICATION_DIMS:
        _rej("classification: bad dimension set")
    vals = {
        "byte_availability": BYTE_AVAILABILITY,
        "origin": ORIGIN,
        "representation": REPRESENTATION,
        "identity_verification": IDENTITY_VERIFICATION,
        "disposition_provenance": DISPOSITION_PROVENANCE,
        "sensitivity": SENSITIVITY,
        "lifecycle": LIFECYCLE,
    }
    for k, allowed in vals.items():
        if cls[k] not in allowed:
            _rej(f"classification.{k}: unsupported {_echo(cls[k])}")
    # UEM-R15 combination rules — orthogonal properties must not be
    # conflated into impossible combinations.
    ba, iv = cls["byte_availability"], cls["identity_verification"]
    if ba in {"missing", "unavailable", "recorded_identity_only",
              "derived_summary"} and iv == "byte_verified":
        _rej("classification: byte_verified requires actual retained complete/simulated bytes")
    if ba in {"missing", "unavailable"} and iv != "unverified":
        _rej("classification: missing/unavailable evidence is unverified")
    if cls["representation"] == "raw" and cls["sensitivity"] != "public_safe":
        _rej("classification: raw representation requires public_safe")
    if cls["sensitivity"] == "restricted" and cls["representation"] == "raw":
        _rej("classification: restricted evidence cannot be raw")
    return dict(cls)


def _check_content(content, sensitivity: str) -> dict:
    if not isinstance(content, dict) or not set(content) <= CONTENT_FIELDS:
        _rej("content: bad fields")
    if "sha256" in content:
        v = content["sha256"]
        if not _is_str(v) or not S.HEX64_RE.match(v):
            _rej("content.sha256: malformed digest")
        # UEM-R21: a digest over restricted (potentially low-entropy)
        # content is not a redaction substitute — prohibited.
        if sensitivity == "restricted":
            _rej("content.sha256: prohibited on restricted evidence")
    if "size_bytes" in content:
        _check_int(content["size_bytes"], "content.size_bytes")
    return dict(content)


def _check_occurrence(occ) -> dict:
    if not isinstance(occ, dict) or not set(occ) <= OCCURRENCE_FIELDS:
        _rej("occurrence: bad fields")
    if not occ:
        _rej("occurrence: empty occurrence identity")
    out = dict(occ)
    if "exec_ref" in occ:
        v = _check_text(occ["exec_ref"], "occurrence.exec_ref")
        if not _ID_RE.match(v):
            _rej("occurrence.exec_ref: invalid identity")
        out["exec_ref"] = v
    if "ci" in occ:
        ci = occ["ci"]
        if not isinstance(ci, dict) or not set(ci) <= CI_FIELDS or not ci:
            _rej("occurrence.ci: bad fields")
        nci = {}
        if "run" in ci:
            nci["run"] = _check_int(ci["run"], "ci.run", 1)
        if "attempt" in ci:
            nci["attempt"] = _check_int(ci["attempt"], "ci.attempt", 1)
        if "job" in ci:
            nci["job"] = _check_text(ci["job"], "ci.job")
        out["ci"] = nci
    if "instance" in occ:
        out["instance"] = _check_int(occ["instance"], "occurrence.instance", 1)
    return out


def _check_disposition(disp) -> dict:
    if not isinstance(disp, dict):
        _rej("observed_disposition: must be an object")
    allowed = {"value", "provenance", "inference_basis"}
    if not set(disp) <= allowed or "value" not in disp or "provenance" not in disp:
        _rej("observed_disposition: bad fields")
    _check_text(disp["value"], "observed_disposition.value")
    if disp["provenance"] not in DISPOSITION_PROVENANCE:
        _rej("observed_disposition.provenance: unsupported")
    if disp["provenance"] == "inferred" and not disp.get("inference_basis"):
        _rej("observed_disposition: inferred requires inference_basis")
    return dict(disp)


def validate_artifact(obj, node_budget: list) -> dict:
    if not isinstance(obj, dict):
        _rej("artifact: not an object")
    missing = ARTIFACT_REQUIRED - set(obj)
    if missing:
        _rej(f"artifact: missing required fields {sorted(missing)}")
    unknown = set(obj) - ARTIFACT_REQUIRED - ARTIFACT_OPTIONAL
    if unknown:
        _rej(f"artifact: prohibited unknown fields {sorted(unknown)}")
    if obj["schema"] != ARTIFACT_SCHEMA:
        _rej(f"artifact.schema: unsupported {_echo(obj['schema'])}")
    out = {}
    lid = _check_text(obj["logical_id"], "artifact.logical_id")
    if not _ID_RE.match(lid):
        _rej("artifact.logical_id: invalid identity")
    out["logical_id"] = lid
    out["schema"] = ARTIFACT_SCHEMA
    cls = _check_classification(obj["classification"])
    out["classification"] = cls
    out["content"] = _check_content(obj["content"], cls["sensitivity"])
    out["occurrence"] = _check_occurrence(obj["occurrence"])
    out["locator"] = _check_locator(obj["locator"])
    if "observed_disposition" in obj:
        out["observed_disposition"] = _check_disposition(
            obj["observed_disposition"]
        )
    if "metadata" in obj:
        _check_number_nodes(obj["metadata"], 0, node_budget)
        out["metadata"] = obj["metadata"]
    if "occurrence_id" in obj:
        declared = obj["occurrence_id"]
        if not _is_str(declared) or not S.HEX64_RE.match(declared):
            _rej("occurrence_id: malformed")
        if declared != occurrence_identity(
            {**out, "schema": ARTIFACT_SCHEMA}
        ):
            _rej("occurrence_id: conflicts with content+occurrence identity")
        out["occurrence_id"] = declared
    else:
        out["occurrence_id"] = occurrence_identity(out)
    return out


def _check_association(edge, artifact_ids, node_budget) -> dict:
    if not isinstance(edge, dict):
        _rej("association: not an object")
    if edge.get("schema") != ASSOC_SCHEMA:
        _rej("association.schema: unsupported")
    missing = {"schema", "type", "from", "to"} - set(edge)
    if missing:
        _rej(f"association: missing required fields {sorted(missing)}")
    unknown = set(edge) - ASSOC_FIELDS
    if unknown:
        _rej(f"association: prohibited fields {sorted(unknown)}")
    etype = edge["type"]
    if etype not in ASSOC_TYPES:
        _rej(f"association.type: unsupported {_echo(etype)}")
    frm = _check_text(edge["from"], "association.from")
    to = _check_text(edge["to"], "association.to")
    if etype in _NO_SELF_REF and frm == to:
        _rej("association: prohibited self-reference")
    resolution = edge.get("resolution", "resolved")
    if resolution not in RESOLUTIONS:
        _rej("association.resolution: unsupported")
    out = {
        "schema": ASSOC_SCHEMA,
        "type": etype,
        "from": frm,
        "to": to,
        "resolution": resolution,
    }
    # Endpoint typing: artifact->artifact edges must resolve both ends;
    # external-capable edges may leave `to` unresolved explicitly — an
    # unresolved reference is represented, never inferred verified.
    if etype in _ART_TO_ART:
        if resolution == "unresolved_external":
            _rej("association: artifact-typed edge cannot be external")
        if frm not in artifact_ids or to not in artifact_ids:
            _rej("association: unresolved required reference")
    else:
        if frm not in artifact_ids:
            _rej("association: unresolved source reference")
        if resolution == "resolved" and to not in artifact_ids:
            _rej("association: resolved reference targets unknown identity")
    if etype == "supersedes":
        corr = edge.get("correction")
        if not isinstance(corr, dict) or set(corr) != CORRECTION_FIELDS:
            _rej("association: supersedes requires correction {reason,scope}")
        _check_text(corr["reason"], "correction.reason")
        if len(corr["reason"]) > 300:
            _rej("correction.reason: bound exceeded")
        if corr["scope"] not in CORRECTION_SCOPES:
            _rej("correction.scope: unsupported")
        out["correction"] = dict(corr)
    if "note" in edge:
        out["note"] = _check_text(edge["note"], "association.note")
    return out


def _check_supersession_graph(edges) -> None:
    """Reject supersession cycles, ambiguity and multiplicity violations.
    Bounded: at most association_count edges visited once each."""
    succ = {}
    pred = {}
    for e in edges:
        if e["type"] != "supersedes":
            continue
        if e["from"] in succ:
            _rej("supersedes: artifact supersedes multiple predecessors")
        if e["to"] in pred:
            _rej("supersedes: multiple successors claim same predecessor")
        succ[e["from"]] = e["to"]
        pred[e["to"]] = e["from"]
    for start in succ:
        seen = set()
        cur = start
        while cur in succ:
            if cur in seen:
                _rej("supersedes: cycle detected")
            seen.add(cur)
            cur = succ[cur]


def assemble_inventory(entries, self_path: str | None = None) -> dict:
    """Programmatic artifact inventory assembly (UEM-R3/R4): takes supplied
    {path, sha256, size_bytes} records (produced by the bounded observation
    layer, not here), validates them, orders deterministically by path and
    excludes the manifest's own file when self_path is supplied."""
    if not isinstance(entries, list):
        _rej("inventory: entries must be a list")
    if len(entries) > CEILINGS["artifact_count"]:
        _rej("inventory: artifact count bound exceeded")
    out = []
    seen = set()
    for e in entries:
        if not isinstance(e, dict) or not {"path", "sha256", "size_bytes"} <= set(e):
            _rej("inventory: entry missing required fields")
        p = _check_text(e["path"], "inventory.path")
        if self_path is not None and p == self_path:
            continue
        if not _is_str(e["sha256"]) or not S.HEX64_RE.match(e["sha256"]):
            _rej("inventory: malformed sha256")
        _check_int(e["size_bytes"], "inventory.size_bytes")
        if p in seen:
            _rej("inventory: duplicate path")
        seen.add(p)
        out.append({"path": p, "sha256": e["sha256"], "size_bytes": e["size_bytes"]})
    out.sort(key=lambda x: x["path"])
    return {"entries": out, "count": len(out)}


def validate_manifest(obj) -> dict:
    """Strictly validate a unified evidence manifest. Returns a normalized
    dict carrying the recomputed manifest_digest and resolved association
    set. Fail-closed: any violation raises UEMRejected."""
    if not isinstance(obj, dict):
        _rej("manifest: not an object")
    prohibited = set(obj) & MANIFEST_PROHIBITED
    if prohibited:
        _rej(f"manifest: prohibited acceptance-authority fields {sorted(prohibited)}")
    missing = MANIFEST_REQUIRED - set(obj)
    if missing:
        _rej(f"manifest: missing required fields {sorted(missing)}")
    unknown = set(obj) - MANIFEST_REQUIRED - MANIFEST_OPTIONAL
    if unknown:
        _rej(f"manifest: prohibited unknown fields {sorted(unknown)}")
    if obj["schema"] != MANIFEST_SCHEMA:
        _rej(f"manifest.schema: unsupported {_echo(obj['schema'])}")
    mid = _check_text(obj["manifest_id"], "manifest_id")
    if not _ID_RE.match(mid):
        _rej("manifest_id: invalid identity")
    if "created_utc_observed" in obj:
        _check_text(obj["created_utc_observed"], "created_utc_observed")
    if "evidence_root_class" in obj:
        if obj["evidence_root_class"] not in ROOT_CLASSES:
            _rej("evidence_root_class: unsupported")

    artifacts = obj["artifacts"]
    if not isinstance(artifacts, list):
        _rej("artifacts: must be a list")
    if len(artifacts) > CEILINGS["artifact_count"]:
        _rej("artifacts: count bound exceeded")

    node_budget = [0]
    if "metadata" in obj:
        _check_number_nodes(obj["metadata"], 0, node_budget)

    out_artifacts = []
    seen_ids, seen_occs = set(), set()
    exec_refs, ci_jobs, ci_attempts = set(), set(), set()
    for a in artifacts:
        na = validate_artifact(a, node_budget)
        if na["logical_id"] in seen_ids:
            _rej(f"duplicate artifact logical_id {na['logical_id']!r}")
        if na["occurrence_id"] in seen_occs:
            _rej("conflicting occurrence identity (duplicate occurrence_id)")
        seen_ids.add(na["logical_id"])
        seen_occs.add(na["occurrence_id"])
        occ = na["occurrence"]
        if "exec_ref" in occ:
            exec_refs.add(occ["exec_ref"])
            if len(exec_refs) > CEILINGS["execution_refs"]:
                _rej("execution_refs bound exceeded")
        ci = occ.get("ci", {})
        if "job" in ci:
            ci_jobs.add(ci["job"])
            if len(ci_jobs) > CEILINGS["ci_jobs"]:
                _rej("ci_jobs bound exceeded")
        if "attempt" in ci:
            ci_attempts.add(ci["attempt"])
            if len(ci_attempts) > CEILINGS["ci_attempts"]:
                _rej("ci_attempts bound exceeded")
        out_artifacts.append(na)

    edges = obj.get("associations", [])
    if not isinstance(edges, list):
        _rej("associations: must be a list")
    if len(edges) > CEILINGS["association_count"]:
        _rej("associations: count bound exceeded")
    out_edges = []
    seen_edges = set()
    for e in edges:
        ne = _check_association(e, seen_ids, node_budget)
        key = (ne["type"], ne["from"], ne["to"])
        if key in seen_edges:
            _rej("association: duplicate edge")
        seen_edges.add(key)
        out_edges.append(ne)
    # Unordered-collection semantics: associations canonicalize to a
    # deterministic order; artifact order is authored and preserved
    # (UEM-R19 — canonicalization never alters meaning).
    out_edges.sort(key=lambda e: (e["type"], e["from"], e["to"]))
    _check_supersession_graph(out_edges)

    out = {
        "schema": MANIFEST_SCHEMA,
        "manifest_id": mid,
        "artifacts": out_artifacts,
    }
    if out_edges:
        out["associations"] = out_edges
    for opt in ("metadata", "created_utc_observed", "evidence_root_class"):
        if opt in obj:
            out[opt] = obj[opt]
    # UEM-R4: declared digest must equal the recomputed self-excluded value.
    digest = manifest_digest(out)
    if "manifest_digest" in obj:
        declared = obj["manifest_digest"]
        if not _is_str(declared) or not S.HEX64_RE.match(declared):
            _rej("manifest_digest: malformed")
        if declared != digest:
            _rej("manifest_digest: self-digest mismatch")
    out["manifest_digest"] = digest
    if len(S.canonical_json_bytes(out)) > CEILINGS["manifest_bytes"]:
        _rej("manifest: byte bound exceeded")
    return out


def parse_manifest(text: str) -> dict:
    """Strict JSON parse + validate (reuses duplicate-key rejection)."""
    try:
        obj = S.strict_json_loads(text)
    except ValueError as e:
        _rej(f"manifest: malformed JSON ({S.bounded_reason(str(e), 128)})")
    return validate_manifest(obj)
