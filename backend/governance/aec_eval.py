"""REHP-1C-IV-B integrated acceptance-evidence evaluator (L3).

Orchestrates the ratified ``aec_eval-input/v1`` -> ``aec_eval-result/v1``
evaluation: validates the independently supplied input bundle, projects
``acceptance-requirements/v1`` into the existing ``aec-requirements/v1``
slot, invokes the accepted L2 evaluators (``aec.evaluate`` and, when a
temporal section is supplied, ``tei.evaluate``) and merges their verbatim
component results with the integrated dimensions defined by the ratified
IV contracts.

Properties (ratified REHP-1C-IV contracts):
- Independent requirements: the ``acceptance-requirements/v1`` record is
  an external authority input; supplied evidence records may never carry
  requirement-definition or acceptance-outcome fields (refused).
- Authorization vs technical: ``authorization_compliance`` is a nested
  integrated dimension independent of technical results — success never
  launders a violation (S-A / O12).
- Non-authority: ``owner_acceptance`` is the hard-coded literal
  ``NOT_EVALUATED``; an evaluation result grants nothing (O15).
- Determinism: no time, environment or I/O reads in the evaluation path;
  equivalent inputs produce an identical ``result_digest`` (O11).
- Bounded: input <= 1 MiB aggregate, findings <= 2048, serialized result
  <= 256 KiB; exhaustion yields REFUSED, never truncated-complete.
- Observation separation: the ``observation`` section is supplied
  evidence, not measured here; this module performs no filesystem,
  network or process access (observation is produced by the separately
  bounded, read-only ``evidence_observe`` observer; residual TOCTOU is
  disclosed, never claimed away).

Permitted project dependencies: evidence_observe (contract only), aec,
tei, uem, evidence_schema.  No execution-authority, publication,
command-dispatch or production-activation imports.
"""

from __future__ import annotations

import re

from . import aec
from . import evidence_schema as S
from . import tei

INPUT_SCHEMA = "aec_eval-input/v1"
RESULT_SCHEMA = "aec_eval-result/v1"
REQUIREMENTS_SCHEMA = "acceptance-requirements/v1"
DECLARATION_SCHEMA = "authority-declaration/v1"
ENV_SCHEMA = "environment-identity/v1"
OBSERVE_RECORD_SCHEMA = "observe-record/v1"

SCHEMA_SET = [
    INPUT_SCHEMA,
    RESULT_SCHEMA,
    REQUIREMENTS_SCHEMA,
    DECLARATION_SCHEMA,
    ENV_SCHEMA,
    OBSERVE_RECORD_SCHEMA,
    "aec-requirements/v1",
    "aec-input/v1",
    "aec-result/v1",
    "tei-input/v1",
    "tei-result/v1",
]

# Ratified B15 evaluation bounds (never weakened; exhaustion -> REFUSED).
BOUNDS = {
    "input_bytes": 1048576,
    "requirements_bytes": 131072,
    "declaration_bytes": 65536,
    "declarations": 64,
    "operations": 512,
    "deliverables": 512,
    "expected_executions": 1024,
    "expected_ci": 1024,
    "manifest_sets": 512,
    "supplied_records": 4096,
    "observation_records": 4096,
    "environment_records": 64,
    "identity_chars": 128,
    "string_bytes": 4096,
    "metadata_depth": 32,
    "metadata_nodes": 1024,
    "findings": 2048,
    "result_bytes": 262144,
}

AUTHORITY_CLASSES = frozenset({"owner_dec", "registered_spec", "policy_record"})
DELIVERABLE_CLASSES = frozenset({"required", "conditional", "optional"})
OPERATION_KINDS = frozenset(
    {"execution", "merge", "publication", "verification", "record_creation",
     "observation"}
)
ENV_CLASSES = frozenset(
    {"asserted", "observed", "verified", "transitioned", "unavailable"}
)
OBS_AVAILABILITY = frozenset(
    {"observed", "recorded_only", "restricted", "unavailable", "refused",
     "malformed", "resource_exhausted"}
)

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-:]{0,127}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")

# Deterministic severity ordering for merged findings (O-merging rules:
# sorted by (severity_rank, code, refs); never silently collapsed).
FINDING_RANKS = {
    "EVALUATOR_FAILURE": 0,
    "AUTHORIZATION_VIOLATION": 10,
    "ACCEPTANCE_SELF_ASSERTION": 10,
    "POST_STOP_PROGRESSION": 12,
    "POST_STOP_EVIDENCE": 12,
    "REQUIRED_MISSING": 20,
    "CONDITIONAL_MISSING": 22,
    "MANIFEST_SET_MISMATCH": 24,
    "IDENTITY_MISMATCH": 26,
    "CONFLICTING_IDENTITY": 26,
    "CONFLICTING_OBSERVATION": 26,
    "UNEXPECTED_EXTRA": 28,
    "DUPLICATE_IDENTITY": 28,
    "UNEXPECTED_SKIP": 30,
    "UNKNOWN_EXIT": 30,
    "MISSING_TERMINAL_EVIDENCE": 32,
    "PUBLICATION_INTERRUPTED": 32,
    "INVALID_EXCEPTION": 34,
    "INVALID_RECOVERY_ASSOCIATION": 34,
    "STALE_READINESS": 36,
    "ENVIRONMENT_TRANSITIONED": 38,
    "LIMIT_EXCEEDED": 90,
    "UNSUPPORTED_INPUT": 92,
    "CONTRADICTORY_INPUT": 92,
}
COMPONENT_RANK = 50  # pass-through component findings sit mid-severity


class AECEvalRejected(ValueError):
    """Fail-closed structural malformation (never a partial result)."""


class _LimitHit(Exception):
    def __init__(self, bound: str):
        super().__init__(bound)
        self.bound = bound


def _rej(msg: str) -> None:
    raise AECEvalRejected(msg)


def _is_str(v) -> bool:
    return isinstance(v, str)


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _check_text(v, name: str) -> str:
    if not _is_str(v):
        _rej(f"{name}: string required")
    if len(v.encode("utf-8")) > BOUNDS["string_bytes"]:
        _rej(f"{name}: string bound exceeded")
    return v


def _check_id(v, name: str) -> str:
    if not _is_str(v) or not v or not _ID_RE.match(v):
        _rej(f"{name}: malformed identifier")
    if len(v) > BOUNDS["identity_chars"]:
        _rej(f"{name}: identity bound exceeded")
    return v


def _check_int(v, name: str, lo: int = 0) -> int:
    if not _is_int(v) or v < lo:
        _rej(f"{name}: integer >= {lo} required")
    return v


def _check_digest(v, name: str) -> str:
    if not _is_str(v) or not _HEX64.match(v):
        _rej(f"{name}: sha256 hex required")
    return v


def _nodes(v, name: str, depth: int, budget: list) -> None:
    budget[0] += 1
    if budget[0] > BOUNDS["metadata_nodes"] or depth > BOUNDS["metadata_depth"]:
        raise _LimitHit("metadata_nodes")
    if isinstance(v, dict):
        for k, x in v.items():
            _check_text(k, f"{name} key")
            _nodes(x, name, depth + 1, budget)
    elif isinstance(v, list):
        for x in v:
            _nodes(x, name, depth + 1, budget)
    elif v is not None and not _is_str(v) and not _is_int(v) \
            and not isinstance(v, bool) and not isinstance(v, float):
        _rej(f"{name}: unsupported value type")


def _finding(code: str, refs, reason: str) -> dict:
    return {"code": code, "refs": sorted(refs),
            "reason": S.bounded_reason(reason, BOUNDS["string_bytes"])}


# -- requirement-definition prohibition (O-binding / AEC-R24 analogue) ----

_REQ_FIELDS = frozenset({
    "requirements", "deliverable_requirements", "acceptance",
    "owner_acceptance", "required_disposition_override",
})


def _reject_embedded(record, name: str) -> None:
    if isinstance(record, dict) and set(record) & _REQ_FIELDS:
        _rej(f"{name}: requirement-definition fields are prohibited")


# -- section validators ---------------------------------------------------

def _check_requirements(obj) -> dict:
    if not isinstance(obj, dict):
        _rej("requirements: object required")
    if obj.get("schema") != REQUIREMENTS_SCHEMA:
        _rej("requirements.schema: unsupported")
    unknown = set(obj) - {
        "schema", "requirements_id", "authority_digest", "authority_class",
        "deliverable_requirements", "expected_executions", "expected_ci",
        "manifest_sets",
    }
    if unknown:
        _rej(f"requirements: unknown fields {sorted(unknown)}")
    out = {
        "schema": REQUIREMENTS_SCHEMA,
        "requirements_id": _check_id(obj.get("requirements_id"),
                                     "requirements_id"),
        "authority_digest": _check_digest(obj.get("authority_digest"),
                                          "authority_digest"),
        "authority_class": obj.get("authority_class"),
        "deliverable_requirements": [],
        "expected_executions": [],
        "expected_ci": [],
        "manifest_sets": [],
    }
    if out["authority_class"] not in AUTHORITY_CLASSES:
        _rej("requirements.authority_class: unsupported")
    dreq = obj.get("deliverable_requirements")
    if not isinstance(dreq, list) or \
            len(dreq) > BOUNDS["deliverables"]:
        _rej("deliverable_requirements: list within bound required")
    seen = set()
    for d in dreq:
        if not isinstance(d, dict):
            _rej("deliverable: object required")
        unknown = set(d) - {"deliverable_id", "class", "expected_identity",
                            "predicate", "required_evidence_classes"}
        if unknown:
            _rej(f"deliverable: unknown fields {sorted(unknown)}")
        did = _check_id(d.get("deliverable_id"), "deliverable_id")
        if did in seen:
            _rej("deliverable_requirements: duplicate deliverable_id")
        seen.add(did)
        cls = d.get("class")
        if cls not in DELIVERABLE_CLASSES:
            _rej("deliverable.class: unsupported")
        nd = {"deliverable_id": did, "class": cls,
              "expected_identity": None, "predicate": None,
              "required_evidence_classes": []}
        ei = d.get("expected_identity")
        if ei is not None:
            if not isinstance(ei, dict) or set(ei) - {"sha256", "bytes"}:
                _rej("expected_identity: unknown fields")
            nd["expected_identity"] = {
                "sha256": _check_digest(ei["sha256"], "expected sha256")
                if ei.get("sha256") is not None else None,
                "bytes": _check_int(ei["bytes"], "expected bytes")
                if ei.get("bytes") is not None else None,
            }
        if d.get("predicate") is not None:
            nd["predicate"] = _check_id(d["predicate"], "predicate")
        if cls == "conditional" and nd["predicate"] is None:
            _rej("conditional deliverable requires predicate")
        rec = d.get("required_evidence_classes")
        if rec is not None:
            if not isinstance(rec, list) or len(rec) > BOUNDS["operations"]:
                _rej("required_evidence_classes: bound exceeded")
            nd["required_evidence_classes"] = [
                _check_id(x, "required_evidence_classes[]") for x in rec]
        out["deliverable_requirements"].append(nd)
    for key in ("expected_executions", "expected_ci"):
        arr = obj.get(key)
        if arr is None:
            continue
        if not isinstance(arr, list) or len(arr) > BOUNDS["expected_executions"]:
            _rej(f"{key}: list within bound required")
        for e in arr:
            _nodes(e, key, 0, [0])
        out[key] = arr
    ms = obj.get("manifest_sets")
    if ms is not None:
        if not isinstance(ms, list) or len(ms) > BOUNDS["manifest_sets"]:
            _rej("manifest_sets: bound exceeded")
        for m in ms:
            if not isinstance(m, dict) or "set_id" not in m \
                    or not isinstance(m.get("rows"), list):
                _rej("manifest_sets: {set_id, rows[]} required")
        out["manifest_sets"] = ms
    if len(S.canonical_json_bytes(out)) > BOUNDS["requirements_bytes"]:
        _rej("requirements: byte bound exceeded")
    return out


def _check_declarations(arr) -> list:
    if arr is None:
        return []
    if not isinstance(arr, list) or len(arr) > BOUNDS["declarations"]:
        _rej("authority_declarations: list within bound required")
    out = []
    for d in arr:
        if not isinstance(d, dict):
            _rej("declaration: object required")
        if d.get("schema") != DECLARATION_SCHEMA:
            _rej("declaration.schema: unsupported")
        unknown = set(d) - {"schema", "declaration_id", "dec_range",
                            "authorized_operations", "zero_operations",
                            "stop_conditions"}
        if unknown:
            _rej(f"declaration: unknown fields {sorted(unknown)}")
        nd = {
            "declaration_id": _check_id(d.get("declaration_id"),
                                        "declaration_id"),
            "dec_range": _check_text(d.get("dec_range"), "dec_range"),
            "authorized_operations": [],
            "zero_operations": [],
            "stop_conditions": [],
        }
        ops = d.get("authorized_operations")
        if not isinstance(ops, list) or len(ops) > BOUNDS["operations"]:
            _rej("authorized_operations: list within bound required")
        seen = set()
        for o in ops:
            if not isinstance(o, dict):
                _rej("operation: object required")
            unknown = set(o) - {"operation_id", "kind", "budget",
                                "expected_identities"}
            if unknown:
                _rej(f"operation: unknown fields {sorted(unknown)}")
            oid = _check_id(o.get("operation_id"), "operation_id")
            if oid in seen:
                _rej("authorized_operations: duplicate operation_id")
            seen.add(oid)
            if o.get("kind") not in OPERATION_KINDS:
                _rej("operation.kind: unsupported")
            no = {"operation_id": oid, "kind": o["kind"],
                  "budget": _check_int(o.get("budget"), "budget"),
                  "expected_identities": [
                      _check_id(x, "expected_identities[]")
                      for x in o.get("expected_identities", [])]}
            nd["authorized_operations"].append(no)
        zo = d.get("zero_operations")
        if zo is not None:
            if not isinstance(zo, list) or len(zo) > BOUNDS["operations"]:
                _rej("zero_operations: bound exceeded")
            nd["zero_operations"] = [
                _check_id(x, "zero_operations[]") for x in zo]
        sc = d.get("stop_conditions")
        if sc is not None:
            if not isinstance(sc, list):
                _rej("stop_conditions: list required")
            nd["stop_conditions"] = [
                _check_text(x, "stop_conditions[]") for x in sc]
        if len(S.canonical_json_bytes(nd)) > BOUNDS["declaration_bytes"]:
            _rej("declaration: byte bound exceeded")
        out.append(nd)
    return out


def _check_expected_scope(obj) -> dict:
    if not isinstance(obj, dict):
        _rej("expected_scope: object required")
    unknown = set(obj) - {"scope_id", "plan_digest", "items"}
    if unknown:
        _rej(f"expected_scope: unknown fields {sorted(unknown)}")
    out = {"scope_id": None, "plan_digest": None, "items": []}
    if obj.get("scope_id") is not None:
        out["scope_id"] = _check_id(obj["scope_id"], "scope_id")
    if obj.get("plan_digest") is not None:
        out["plan_digest"] = _check_digest(obj["plan_digest"], "plan_digest")
    items = obj.get("items")
    if not isinstance(items, list) or len(items) > BOUNDS["deliverables"]:
        _rej("expected_scope.items: list within bound required")
    seen = set()
    for it in items:
        if not isinstance(it, dict):
            _rej("expected_scope.items[]: object required")
        unknown = set(it) - {"identity", "class", "expected_identity",
                             "predicate_satisfied"}
        if unknown:
            _rej(f"expected_scope.items[]: unknown fields {sorted(unknown)}")
        ident = _check_id(it.get("identity"), "item.identity")
        if ident in seen:
            _rej("expected_scope.items: duplicate identity")
        seen.add(ident)
        cls = it.get("class", "required")
        if cls not in DELIVERABLE_CLASSES:
            _rej("expected_scope.item.class: unsupported")
        ni = {"identity": ident, "class": cls,
              "expected_identity": None, "predicate_satisfied": None}
        ei = it.get("expected_identity")
        if ei is not None:
            if not isinstance(ei, dict) or set(ei) - {"sha256", "bytes"}:
                _rej("expected_identity: unknown fields")
            ni["expected_identity"] = dict(ei)
        if it.get("predicate_satisfied") is not None:
            if not isinstance(it["predicate_satisfied"], bool):
                _rej("predicate_satisfied: boolean required")
            ni["predicate_satisfied"] = it["predicate_satisfied"]
        out["items"].append(ni)
    return out


_SUPPLIED_KEYS = frozenset({
    "uem_manifests", "execution_records", "ci_records", "exception_records",
    "stop_records", "limitation_records", "environment_records",
    "temporal_events",
})


def _check_supplied(obj) -> dict:
    if not isinstance(obj, dict):
        _rej("supplied_records: object required")
    unknown = set(obj) - _SUPPLIED_KEYS
    if unknown:
        _rej(f"supplied_records: unknown fields {sorted(unknown)}")
    out = {}
    for k in _SUPPLIED_KEYS:
        v = obj.get(k)
        if v is None:
            out[k] = []
            continue
        if not isinstance(v, list) or len(v) > BOUNDS["supplied_records"]:
            _rej(f"supplied_records.{k}: list within bound required")
        for rec in v:
            _reject_embedded(rec, f"supplied_records.{k}[]")
        out[k] = v
    return out


def _check_observation(obj) -> dict | None:
    if obj is None:
        return None
    if not isinstance(obj, dict):
        _rej("observation: object or null required")
    unknown = set(obj) - {"plan_digest", "records", "session_id"}
    if unknown:
        _rej(f"observation: unknown fields {sorted(unknown)}")
    out = {
        "plan_digest": _check_digest(obj.get("plan_digest"), "plan_digest"),
        "session_id": _check_id(obj.get("session_id"), "session_id"),
        "records": [],
    }
    recs = obj.get("records")
    if not isinstance(recs, list) or len(recs) > BOUNDS["observation_records"]:
        _rej("observation.records: list within bound required")
    for r in recs:
        if not isinstance(r, dict):
            _rej("observation.records[]: object required")
        if r.get("schema") != OBSERVE_RECORD_SCHEMA:
            _rej("observation.records[].schema: unsupported")
        unknown = set(r) - {
            "schema", "identity", "kind", "seq", "status", "containment_ok",
            "size_bytes", "mtime_iso8601", "digest", "digest_disclosed",
            "entries", "expected_match", "expected_status",
        }
        if unknown:
            _rej(f"observation.records[]: unknown fields {sorted(unknown)}")
        nr = {
            "schema": OBSERVE_RECORD_SCHEMA,
            "identity": _check_id(r.get("identity"), "record.identity"),
            "kind": r.get("kind"),
            "seq": _check_int(r.get("seq"), "record.seq", 1),
            "status": r.get("status"),
            "containment_ok": r.get("containment_ok"),
            "size_bytes": r.get("size_bytes"),
            "digest": r.get("digest"),
            "digest_disclosed": r.get("digest_disclosed"),
        }
        if nr["status"] not in OBS_AVAILABILITY:
            _rej("record.status: unsupported availability class")
        if nr["digest"] is not None:
            _check_digest(nr["digest"], "record.digest")
        if nr["size_bytes"] is not None:
            _check_int(nr["size_bytes"], "record.size_bytes")
        out["records"].append(nr)
    return out


def _check_env(arr) -> list:
    out = []
    for e in arr:
        if not isinstance(e, dict):
            _rej("environment_records[]: object required")
        if e.get("schema") != ENV_SCHEMA:
            _rej("environment_records[].schema: unsupported")
        unknown = set(e) - {"schema", "env_id", "identity_class",
                            "components", "observation_point", "transition",
                            "readiness_associations"}
        if unknown:
            _rej(f"environment_records[]: unknown fields {sorted(unknown)}")
        ne = {
            "env_id": _check_id(e.get("env_id"), "env_id"),
            "identity_class": e.get("identity_class"),
            "components": e.get("components"),
            "observation_point": e.get("observation_point"),
            "transition": e.get("transition"),
            "readiness_associations": e.get("readiness_associations", []),
        }
        if ne["identity_class"] not in ENV_CLASSES:
            _rej("env.identity_class: unsupported")
        if ne["identity_class"] == "transitioned" and \
                not isinstance(ne["transition"], dict):
            _rej("transitioned identity requires transition record")
        if ne["identity_class"] == "verified" and \
                not isinstance(ne["components"], dict):
            _rej("verified identity requires components")
        if len(ne["readiness_associations"]) > BOUNDS["environment_records"]:
            _rej("readiness_associations: bound exceeded")
        out.append(ne)
    if len(out) > BOUNDS["environment_records"]:
        _rej("environment_records: bound exceeded")
    return out


def validate_input(obj) -> dict:
    """Strict ``aec_eval-input/v1`` validation; closed object, fail-closed."""
    if not isinstance(obj, dict):
        _rej("input: not an object")
    allowed = {"schema", "eval_id", "requirements", "authority_declarations",
               "expected_scope", "supplied_records", "observation", "bounds"}
    unknown = set(obj) - allowed
    if unknown:
        _rej(f"input: prohibited fields {sorted(unknown)}")
    if obj.get("schema") != INPUT_SCHEMA:
        _rej(f"input.schema: unsupported")
    if len(S.canonical_json_bytes(obj)) > BOUNDS["input_bytes"]:
        raise _LimitHit("input_bytes")
    norm = {
        "schema": INPUT_SCHEMA,
        "eval_id": _check_id(obj.get("eval_id"), "eval_id"),
        "requirements": _check_requirements(obj.get("requirements")),
        "authority_declarations": _check_declarations(
            obj.get("authority_declarations")),
        "expected_scope": _check_expected_scope(obj.get("expected_scope")),
        "supplied_records": _check_supplied(obj.get("supplied_records")),
        "observation": _check_observation(obj.get("observation")),
        "bounds": {},
    }
    b = obj.get("bounds")
    if b is not None:
        if not isinstance(b, dict):
            _rej("bounds: object required")
        for k, v in b.items():
            if k not in BOUNDS:
                _rej(f"bounds: unknown bound {k!r}")
            iv = _check_int(v, f"bounds.{k}", 1)
            if iv > BOUNDS[k]:
                _rej(f"bounds.{k}: exceeds ratified ceiling")
            norm["bounds"][k] = iv
    return norm


def input_digest(input_obj) -> str:
    return S.sha256_bytes(S.canonical_json_bytes(input_obj))


def _digest_omit(obj, field: str) -> str:
    c = dict(obj)
    c.pop(field, None)
    return S.sha256_bytes(S.canonical_json_bytes(c))


# -- projection into the existing aec-input/v1 contract (F199/P2) ---------

def _project_requirements(req: dict, expected_scope: dict) -> dict:
    deliverables = []
    for d in req["deliverable_requirements"]:
        nd = {"schema": "aec-deliverable/v1",
              "deliverable_id": d["deliverable_id"],
              "class": d["class"]}
        if d["expected_identity"] is not None:
            nd["requires_byte_verification"] = True
        # authority-declared applicability predicate: satisfied state is
        # supplied by expected_scope predicate_satisfied per identity.
        item = next((i for i in expected_scope["items"]
                     if i["identity"] == d["deliverable_id"]), None)
        if d["predicate"] is not None and item is not None:
            nd["predicate_satisfied"] = item["predicate_satisfied"]
            nd["applicability_authority"] = req["requirements_id"]
        deliverables.append(nd)
    budgets = {}
    exec_ids = []
    for e in req["expected_executions"]:
        ident = e.get("identity") if isinstance(e, dict) else None
        if isinstance(ident, str):
            exec_ids.append(ident)
            b = e.get("budget")
            if isinstance(b, int) and not isinstance(b, bool):
                budgets[ident] = b
    out = {"schema": "aec-requirements/v1",
           "authority_id": req["requirements_id"],
           "authority_digest": req["authority_digest"],
           "deliverables": deliverables}
    if exec_ids:
        out["expected_execution_identities"] = exec_ids
    if budgets:
        out["invocation_budgets"] = budgets
    if expected_scope["scope_id"] is not None:
        out["expected_scope"] = expected_scope["scope_id"]
    return out


_ARTIFACT_KEYS = frozenset({
    "schema", "artifact_id", "path", "recorded_sha256",
    "recorded_size_bytes", "measured_sha256", "measured_size_bytes",
    "byte_availability", "sensitivity", "origin", "source_ref",
    "represented_as_actual", "reuse_association",
})
_EXEC_KEYS = frozenset({
    "schema", "exec_id", "tool", "input_identity", "input_scope",
    "expected_scope", "exit_status", "exit_class", "child_exec_ref",
    "authorization_ref", "authorization_digest", "attempt_ref",
    "post_trigger", "reserved", "terminal_evidence_ref",
    "deviation_class", "incident_associations",
})
_CIJOB_KEYS = frozenset({
    "job_id", "context", "attempt", "disposition", "required",
    "canonical_ref", "inherited_from", "claimed_executed_in_attempt",
    "aggregated_from_attempts",
})


def _sanitize(record: dict, allowed: frozenset, schema: str | None) -> dict:
    out = {k: v for k, v in record.items() if k in allowed}
    if schema is not None:
        out.setdefault("schema", schema)
    return out


def _project_artifacts(norm: dict) -> tuple[list, dict]:
    """observation records + uem_manifests -> aec-artifact/v1 list."""
    arts = []
    seen = set()
    obs = norm["observation"]
    if obs is not None:
        for r in obs["records"]:
            avail = {
                "observed": "bytes_retained",
                "recorded_only": "recorded_identity_only",
                "restricted": "unretained",
                "unavailable": "unretained",
                "refused": "unretained",
                "malformed": "unretained",
                "resource_exhausted": "unretained",
            }[r["status"]]
            a = {"schema": "aec-artifact/v1",
                 "artifact_id": r["identity"],
                 "byte_availability": avail}
            if r["digest"] is not None:
                a["measured_sha256"] = r["digest"]
            if r["size_bytes"] is not None:
                a["measured_size_bytes"] = r["size_bytes"]
            arts.append(a)
            seen.add(r["identity"])
    for m in norm["supplied_records"]["uem_manifests"]:
        if isinstance(m, dict) and m.get("artifact_id") is not None:
            if m["artifact_id"] in seen:
                continue
            a = _sanitize(m, _ARTIFACT_KEYS, "aec-artifact/v1")
            a.setdefault("byte_availability", "recorded_identity_only")
            arts.append(a)
            seen.add(m["artifact_id"])
    return arts, seen


def _project_evidence(norm: dict) -> dict:
    arts, seen_ids = _project_artifacts(norm)
    coverage = {}
    obs = norm["observation"]
    if obs is not None:
        for it in norm["expected_scope"]["items"]:
            if it["identity"] in seen_ids:
                coverage[it["identity"]] = [it["identity"]]
    inv = ("unobservable" if obs is None else
           "incomplete" if any(
               r["status"] in ("unavailable", "refused",
                               "resource_exhausted")
               for r in obs["records"]) else "complete")
    return {"artifacts": arts, "deliverable_coverage": coverage,
            "inventory_observation": inv}


def _project_aec_input(norm: dict) -> dict:
    sr = norm["supplied_records"]
    out = {
        "schema": "aec-input/v1",
        "eval_id": norm["eval_id"],
        "requirements": _project_requirements(
            norm["requirements"], norm["expected_scope"]),
        "evidence": _project_evidence(norm),
        "executions": [_sanitize(e, _EXEC_KEYS, "aec-exec/v1")
                       for e in sr["execution_records"]
                       if isinstance(e, dict)],
        "exceptions": sr["exception_records"],
        "stop_records": sr["stop_records"],
        "limitations": sr["limitation_records"],
    }
    if sr["ci_records"]:
        attempts, jobs = [], []
        for c in sr["ci_records"]:
            if isinstance(c, dict) and "jobs" in c:
                attempts.append(c.get("attempt") or c.get("run"))
                jobs.extend(_sanitize(j, _CIJOB_KEYS, None)
                            for j in c["jobs"])
            elif isinstance(c, dict):
                attempts.append(c.get("attempt"))
                jobs.append(_sanitize(c, _CIJOB_KEYS, None))
        out["ci"] = {"schema": "aec-ci/v1",
                     "attempts": [a for a in attempts if a],
                     "jobs": jobs}
    return out


def _project_tei_input(norm: dict) -> dict | None:
    events = norm["supplied_records"]["temporal_events"]
    if not events:
        return None
    edges = []
    evs = []
    for e in events:
        if isinstance(e, dict) and e.get("type") and "from" in e:
            edges.append(e)
        else:
            evs.append(e)
    return {"schema": "tei-input/v1", "eval_id": norm["eval_id"],
            "events": evs, "causal_edges": edges}


# -- integrated evaluation -------------------------------------------------

def _observation_summary(norm: dict) -> dict | None:
    obs = norm["observation"]
    if obs is None:
        return None
    avail = {}
    integ = {}
    for r in obs["records"]:
        avail[r["status"]] = avail.get(r["status"], 0) + 1
        ic = ("conflicting" if r["status"] == "malformed" else "consistent")
        integ[ic] = integ.get(ic, 0) + 1
    return {
        "plan_digest": obs["plan_digest"],
        "records_observed": len(obs["records"]),
        "availability_breakdown": avail,
        "integrity_breakdown": integ,
        "refused": any(r["status"] == "refused" for r in obs["records"]),
    }


def _observation_integrity(norm: dict, findings: list) -> str:
    obs = norm["observation"]
    if obs is None:
        return "not_observed"
    if any(r["status"] == "malformed" for r in obs["records"]):
        return "conflicting"
    codes = {f["code"] for f in findings}
    if "CONFLICTING_OBSERVATION" in codes or "CONFLICTING_IDENTITY" in codes:
        return "conflicting"
    if "DUPLICATE_IDENTITY" in codes:
        return "unverifiable"
    seqs = [r["seq"] for r in obs["records"]]
    if seqs != sorted(seqs) or len(set(seqs)) != len(seqs):
        return "unverifiable"
    return "consistent"


def _environment_dim(norm: dict) -> str:
    env = norm["supplied_records"]["environment_records"]
    if not env:
        return "not_evaluated"
    classes = {e["identity_class"] for e in env}
    if classes == {"unavailable"}:
        return "unavailable"
    if "transitioned" in classes:
        return "transitioned"
    if len({e["env_id"] for e in env if e["identity_class"] != "unavailable"}
           ) > 1:
        return "uncertain"
    if classes & {"verified", "observed", "asserted"}:
        return "bound"
    return "uncertain"


def _reconcile_inventory(norm: dict, findings: list) -> None:
    """Expected-scope reconciliation (O2): distinct classes, never count
    equivalence (F181)."""
    obs = norm["observation"]
    observed_ids = []
    if obs is not None:
        for r in obs["records"]:
            if r["status"] in ("observed", "recorded_only"):
                observed_ids.append(r["identity"])
    seen = set()
    for oid in observed_ids:
        if oid in seen:
            findings.append(_finding("DUPLICATE_IDENTITY", [oid],
                                     "identity observed more than once"))
        seen.add(oid)
    digests = {}
    if obs is not None:
        for r in obs["records"]:
            if r["digest"] is not None:
                if r["identity"] in digests and \
                        digests[r["identity"]] != r["digest"]:
                    findings.append(_finding(
                        "CONFLICTING_IDENTITY", [r["identity"]],
                        "conflicting digests for one identity"))
                digests[r["identity"]] = r["digest"]
    if obs is not None and norm["expected_scope"]["plan_digest"] is not None \
            and obs["plan_digest"] != norm["expected_scope"]["plan_digest"]:
        findings.append(_finding(
            "CONTRADICTORY_INPUT", [],
            "observation plan digest does not bind the expected scope"))
    digests_manifest = {}
    for m in norm["supplied_records"]["uem_manifests"]:
        if not isinstance(m, dict) or m.get("artifact_id") is None:
            continue
        d = m.get("recorded_sha256")
        if m["artifact_id"] in digests_manifest and d is not None and \
                digests_manifest[m["artifact_id"]] != d:
            findings.append(_finding(
                "CONFLICTING_IDENTITY", [m["artifact_id"]],
                "conflicting recorded digests in supplied manifests"))
        elif d is not None:
            digests_manifest[m["artifact_id"]] = d
    expected = {i["identity"]: i for i in norm["expected_scope"]["items"]}
    for iid, item in expected.items():
        if iid in seen:
            # byte-exact expectation vs measurement
            ei = item.get("expected_identity")
            if ei and ei.get("sha256") and iid in digests and \
                    digests[iid] != ei["sha256"]:
                findings.append(_finding(
                    "IDENTITY_MISMATCH", [iid],
                    "measured digest differs from expected identity"))
            continue
        if item["class"] == "required":
            findings.append(_finding("REQUIRED_MISSING", [iid],
                                     "required deliverable not observed"))
        elif item["class"] == "conditional" and \
                item.get("predicate_satisfied") is True:
            findings.append(_finding(
                "CONDITIONAL_MISSING", [iid],
                "conditional deliverable with satisfied predicate absent"))
    for oid in observed_ids:
        if oid not in expected:
            findings.append(_finding("UNEXPECTED_EXTRA", [oid],
                                     "observed identity outside scope"))
    # manifest_sets: exact row-set reconciliation, never count equality.
    supplied_rows = {m.get("manifest_row_id") or m.get("artifact_id")
                     for m in norm["supplied_records"]["uem_manifests"]
                     if isinstance(m, dict)}
    for ms in norm["requirements"]["manifest_sets"]:
        expected_rows = set(ms["rows"])
        if supplied_rows == expected_rows:
            conv = ms.get("convention")
            if conv is not None and conv != "canonical":
                findings.append(_finding(
                    "MANIFEST_CONVENTION_DIFFERENCE", [ms["set_id"]],
                    f"row identities match under {conv} convention"))
        elif supplied_rows & expected_rows and \
                len(supplied_rows) == len(expected_rows):
            findings.append(_finding(
                "MANIFEST_SET_MISMATCH", [ms["set_id"]],
                "same row count, different identities"))
        elif supplied_rows != expected_rows:
            findings.append(_finding(
                "MANIFEST_SET_MISMATCH", [ms["set_id"]],
                "row identities do not match expected set"))


def _reconcile_authorization(norm: dict, findings: list) -> str:
    decls = norm["authority_declarations"]
    if not decls:
        return "not_evaluated"
    violated = False
    for d in decls:
        ops = {o["operation_id"]: o for o in d["authorized_operations"]}
        zero = set(d["zero_operations"])
        for e in norm["supplied_records"]["execution_records"]:
            if not isinstance(e, dict):
                continue
            ref = e.get("authorization_ref") or e.get("exec_id")
            kind = e.get("operation_kind") or "execution"
            if kind in zero:
                findings.append(_finding(
                    "AUTHORIZATION_VIOLATION", [ref],
                    f"zero-budget operation class {kind} performed"))
                violated = True
                continue
            if ref in ops:
                op = ops[ref]
                if op["budget"] == 0:
                    findings.append(_finding(
                        "AUTHORIZATION_VIOLATION", [ref],
                        "zero-budget operation performed"))
                    violated = True
            elif kind == "execution" and not any(
                    o["kind"] == "execution" for o in ops.values()):
                findings.append(_finding(
                    "AUTHORIZATION_VIOLATION", [ref],
                    "execution performed without declared authorization"))
                violated = True
    return "violated" if violated else "compliant"


def _reconcile_env_findings(norm: dict, findings: list) -> None:
    env = norm["supplied_records"]["environment_records"]
    transitioned = {e["env_id"] for e in env
                    if e["identity_class"] == "transitioned"}
    if transitioned:
        findings.append(_finding(
            "ENVIRONMENT_TRANSITIONED", sorted(transitioned),
            "environment identity transitioned during the evaluated period"))
    for e in env:
        for ra in e.get("readiness_associations", []):
            if isinstance(ra, dict) and ra.get("stale_when_transitioned") \
                    and ra.get("bound_env_id") in transitioned:
                findings.append(_finding(
                    "STALE_READINESS", [ra.get("readiness_id", e["env_id"])],
                    "readiness bound to a transitioned environment"))


def _reconcile_stops(norm: dict, findings: list) -> None:
    stops = norm["supplied_records"]["stop_records"]
    if stops:
        for e in norm["supplied_records"]["execution_records"]:
            if isinstance(e, dict) and e.get("post_trigger"):
                findings.append(_finding(
                    "POST_STOP_PROGRESSION", [e.get("exec_id", "?")],
                    "execution progression after a mandatory stop trigger"))
        for r in norm["supplied_records"]["uem_manifests"]:
            if isinstance(r, dict) and r.get("post_stop"):
                findings.append(_finding(
                    "POST_STOP_EVIDENCE",
                    [r.get("artifact_id") or r.get("manifest_row_id", "?")],
                    "evidence created after a mandatory stop trigger"))
    for p in norm["supplied_records"]["execution_records"]:
        if isinstance(p, dict) and \
                p.get("operation_kind") in ("publication", "merge") and \
                p.get("terminal_evidence_ref") is None:
            findings.append(_finding(
                "MISSING_TERMINAL_EVIDENCE",
                [p.get("exec_id", "?")],
                "publication/merge operation lacks terminal evidence"))
        if isinstance(p, dict) and p.get("interrupted") and \
                p.get("operation_kind") == "publication":
            findings.append(_finding(
                "PUBLICATION_INTERRUPTED", [p.get("exec_id", "?")],
                "publication operation interrupted"))


def _reconcile_exceptions(norm: dict, findings: list) -> None:
    for e in norm["supplied_records"]["exception_records"]:
        if not isinstance(e, dict):
            continue
        scope = e.get("ratification_scope")
        target = e.get("target_ref")
        known = {d["deliverable_id"]
                 for d in norm["requirements"]["deliverable_requirements"]}
        known |= {i["identity"] for i in norm["expected_scope"]["items"]}
        if isinstance(scope, list):
            scope_ok = all(s in known or s == "*" for s in scope)
        else:
            scope_ok = scope in (None, "*", "this-instance-only") or \
                scope in known
        if not scope_ok or (target is not None and target not in known
                            and target != "*"):
            findings.append(_finding(
                "INVALID_EXCEPTION", [e.get("exception_id", "?")],
                "exception scope/target outside ratified requirement set"))


def _reconcile_recovery(norm: dict, findings: list) -> None:
    exec_ids = {e.get("exec_id")
                for e in norm["supplied_records"]["execution_records"]
                if isinstance(e, dict)}
    for m in norm["supplied_records"]["limitation_records"]:
        if isinstance(m, dict) and m.get("original_exec_ref") and \
                m["original_exec_ref"] not in exec_ids:
            findings.append(_finding(
                "INVALID_RECOVERY_ASSOCIATION",
                [m.get("limitation_id", "?")],
                "recovery references an unknown original execution"))
    for e in norm["supplied_records"]["execution_records"]:
        if isinstance(e, dict) and e.get("original_exec_ref") and \
                e["original_exec_ref"] not in exec_ids:
            findings.append(_finding(
                "INVALID_RECOVERY_ASSOCIATION",
                [e.get("exec_id", "?")],
                "recovery execution references an unknown original"))


def _reconcile_dispositions(norm: dict, findings: list) -> None:
    for e in norm["supplied_records"]["execution_records"]:
        if not isinstance(e, dict):
            continue
        if e.get("exit_class") == "unavailable" and \
                e.get("exit_status") is None:
            findings.append(_finding(
                "UNKNOWN_EXIT", [e.get("exec_id", "?")],
                "exit status unavailable — explicit, never omitted"))
        if e.get("disposition") in ("skipped", "xpassed") and \
                not e.get("expected_skip"):
            findings.append(_finding(
                "UNEXPECTED_SKIP", [e.get("exec_id", "?")],
                "unexpected skip/xpass disposition"))
    for c in norm["supplied_records"]["ci_records"]:
        jobs = c.get("jobs") if isinstance(c, dict) and "jobs" in c else \
            [c] if isinstance(c, dict) else []
        for j in jobs:
            if not isinstance(j, dict):
                continue
            disp = j.get("disposition")
            if disp in ("INHERITED_FROM_ATTEMPT", "PATH_SKIPPED",
                        "CANCELLED"):
                findings.append(_finding(
                    "UNEXPECTED_SKIP", [j.get("job_id", "?")],
                    f"CI disposition {disp} — not an executed result"))


def _component_findings(result: dict | None, ref_prefix: str) -> list:
    if not result:
        return []
    out = []
    for f in result.get("findings", []):
        refs = f.get("refs") or f.get("event_refs") or []
        out.append(_finding(f.get("code", "COMPONENT_FINDING"),
                            refs, f.get("reason", "")))
    return out


def _coverage(norm: dict, findings: list) -> dict:
    evaluated, partial, unsupported, unevaluated = [], [], [], []
    obs = norm["observation"]
    codes = {f["code"] for f in findings}
    for d in norm["requirements"]["deliverable_requirements"]:
        did = d["deliverable_id"]
        if did in {r for f in findings for r in f["refs"]
                   if f["code"] in ("REQUIRED_MISSING", "CONDITIONAL_MISSING",
                                    "IDENTITY_MISMATCH")}:
            partial.append(did)
        elif obs is None and not norm["supplied_records"]["uem_manifests"]:
            unevaluated.append(did)
        elif d["class"] == "conditional" and \
                any(i["identity"] == did and
                    i.get("predicate_satisfied") is False
                    for i in norm["expected_scope"]["items"]):
            unsupported.append(did)
        else:
            evaluated.append(did)
    if obs is None:
        unevaluated.append("observation")
    return {"evaluated": sorted(set(evaluated)),
            "partially_evaluated": sorted(set(partial)),
            "unsupported": sorted(set(unsupported)),
            "unevaluated": sorted(set(unevaluated))}


def evaluate_integrated(input_obj) -> dict:
    """Integrated evaluation entry point (ratified contract).

    Validates ``aec_eval-input/v1``, projects into the accepted L2 input
    contracts, invokes ``aec.evaluate`` and (when a temporal section is
    supplied) ``tei.evaluate``, merges component findings with the
    integrated reconciliation checks and emits ``aec_eval-result/v1``.
    Structural malformation raises ``AECEvalRejected``; bound exhaustion
    yields ``evaluation_status = REFUSED``; unexpected component failure
    is contained as ``EVALUATOR_FAILURE``.  ``owner_acceptance`` is
    always the literal ``NOT_EVALUATED``."""
    norm = validate_input(input_obj)
    findings: list = []

    aec_result = None
    tei_result = None
    refused = False
    failure = None
    try:
        aec_input = _project_aec_input(norm)
        aec_result = aec.evaluate(aec_input)
    except aec.AECRejected as exc:
        findings.append(_finding("UNSUPPORTED_INPUT", [],
                                 f"aec input projection rejected: {exc}"))
    except Exception as exc:  # contained component failure (T-failure)
        failure = f"aec evaluator failure: {type(exc).__name__}"
    tei_input = _project_tei_input(norm)
    if tei_input is not None:
        try:
            tei_result = tei.evaluate(tei_input)
        except tei.TEIRejected as exc:
            findings.append(_finding("UNSUPPORTED_INPUT", [],
                                     f"tei input rejected: {exc}"))
        except Exception as exc:
            failure = f"tei evaluator failure: {type(exc).__name__}"

    findings += _component_findings(aec_result, "aec")
    findings += _component_findings(tei_result, "tei")

    _reconcile_inventory(norm, findings)
    _reconcile_env_findings(norm, findings)
    _reconcile_stops(norm, findings)
    _reconcile_exceptions(norm, findings)
    _reconcile_recovery(norm, findings)
    _reconcile_dispositions(norm, findings)
    auth = _reconcile_authorization(norm, findings)

    if len(findings) > BOUNDS["findings"]:
        findings = findings[: BOUNDS["findings"]]
        refused = True

    aec_codes = set()
    if aec_result is not None:
        aec_codes = {f["code"] for f in aec_result.get("findings", [])}
    if aec_result is not None:
        aec_dims = aec_result.get("dimensions", {})
        aec_status = aec_dims.get("evaluation_status", "COMPLETE")
        aec_compliance = aec_dims.get("execution_authorization_compliance",
                                      "COMPLIANT")
    else:
        aec_status = "COMPLETE" if failure is None else "EVALUATOR_FAILURE"
        aec_compliance = "COMPLIANT"

    compliance_map = {
        "COMPLIANT": "compliant",
        "UNAUTHORIZED_EXECUTION": "violated",
        "BUDGET_DEVIATION": "violated",
        "MISSING_EXIT_STATUS": "uncertain",
        "INVENTORY_INCOMPLETE": "uncertain",
    }
    compliance = compliance_map.get(aec_compliance, "uncertain")
    if auth == "violated":
        compliance = "violated"
    elif auth == "not_evaluated" and compliance == "compliant" and \
            not norm["supplied_records"]["execution_records"]:
        compliance = "not_evaluated"

    codes = {f["code"] for f in findings}
    if failure is not None:
        status = "EVALUATOR_FAILURE"
        findings.append(_finding("EVALUATOR_FAILURE", [], failure))
    elif refused or aec_status == "REFUSED":
        status = "REFUSED"
    elif aec_status == "PARTIAL_INPUT" or "REQUIRED_MISSING" in codes or \
            "INVENTORY_INCOMPLETE" in aec_codes:
        status = "PARTIAL_INPUT"
    else:
        status = "COMPLETE"

    findings = sorted(
        findings,
        key=lambda f: (FINDING_RANKS.get(f["code"], COMPONENT_RANK),
                       f["code"], f["refs"]))

    result = {
        "schema": RESULT_SCHEMA,
        "eval_id": norm["eval_id"],
        "input_digest": input_digest(input_obj),
        "component_results": {
            "aec_result": aec_result,
            "tei_result": tei_result,
            "observation_summary": _observation_summary(norm),
        },
        "integrated_dimensions": {
            "evaluation_status": status,
            "observation_integrity": _observation_integrity(norm, findings),
            "environment_identity": _environment_dim(norm),
            "authorization_compliance": compliance,
            "owner_acceptance": "NOT_EVALUATED",
        },
        "findings": findings,
        "coverage_disclosure": _coverage(norm, findings),
        "provenance": {
            "requirements_digest": _digest_omit(norm["requirements"],
                                                "authority_digest"),
            "observation_plan_digest":
                norm["observation"]["plan_digest"]
                if norm["observation"] is not None else None,
            "schema_set": SCHEMA_SET,
        },
        "bounds": dict(BOUNDS),
    }
    result["result_digest"] = _digest_omit(result, "result_digest")
    if len(S.canonical_json_bytes(result)) > BOUNDS["result_bytes"]:
        result["findings"] = [
            _finding("LIMIT_EXCEEDED", [], "result bound exceeded")]
        result["result_digest"] = _digest_omit(result, "result_digest")
    return result
