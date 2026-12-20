"""Acceptance Evidence Completeness evaluator (aec-input/v1, aec-result/v1).

Pure deterministic completeness, integrity, association, invocation-inventory,
authorization-compliance, mandatory-stop, applicability, recovery-association,
historical-limitation and acceptance-prerequisite evaluation over SUPPLIED
representation-layer records (REHP-1C-III). Expected requirements are an
independent authority input (AEC-R1/R24) — the evaluator never derives
acceptance thresholds from the evidence it evaluates and refuses evidence
records that attempt to define their own requirements.

No filesystem observation, no subprocess, no network, no wall-clock
acquisition, no environment discovery, no publication orchestration and no
acceptance authority — the result's owner_acceptance dimension is always
NOT_EVALUATED. Supplied observations are values, not independently measured
facts; the bounded observation layer (evidence_observe.py) is deferred to the
accepted 1C-IV orchestration stage. Depends only on evidence_schema and uem
representation primitives. Development-only governance infrastructure.
"""

from __future__ import annotations

import hashlib
import re

from . import evidence_schema as S
from . import uem

INPUT_SCHEMA = "aec-input/v1"
REQ_SCHEMA = "aec-requirements/v1"
DELIVERABLE_SCHEMA = "aec-deliverable/v1"
ARTIFACT_SCHEMA = "aec-artifact/v1"
EXEC_SCHEMA = "aec-exec/v1"
CI_SCHEMA = "aec-ci/v1"
EXCEPTION_SCHEMA = "aec-exception/v1"
STOP_SCHEMA = "aec-stop/v1"
LIMITATION_SCHEMA = "aec-limitation/v1"
VINPUT_SCHEMA = "aec-verification-input/v1"
RESULT_SCHEMA = "aec-result/v1"

# Evaluator ceilings: shared classes reuse the accepted UEM/A14 ceilings;
# evaluator-specific ceilings are explicit and no weaker than the
# architecture constraints (a14, DEC-REHP-191).
BOUNDS = {
    "input_bytes": 262144,
    "requirements_bytes": 131072,
    "deliverables": uem.CEILINGS["artifact_count"],
    "artifact_records": uem.CEILINGS["artifact_count"],
    "associations": uem.CEILINGS["association_count"],
    "executions": uem.CEILINGS["execution_refs"],
    "ci_jobs": uem.CEILINGS["ci_jobs"],
    "ci_attempts": uem.CEILINGS["ci_attempts"],
    "exception_records": uem.CEILINGS["exception_refs"],
    "verification_inputs": 64,
    "stop_records": 64,
    "limitation_records": 512,
    "identity_chars": 128,
    "string_bytes": uem.CEILINGS["string_bytes"],
    "metadata_depth": uem.CEILINGS["metadata_depth"],
    "metadata_nodes": uem.CEILINGS["metadata_nodes"],
    "traversal_work": 65536,
    "findings": 2048,
    "result_bytes": 262144,
}

DELIVERABLE_CLASSES = frozenset({"required", "conditional", "optional"})
EXIT_CLASSES = frozenset({"observed", "unavailable", "masked"})
DERIVATIONS = frozenset(
    {"observed_evidence", "expected_membership", "unknown"}
)
JOB_DISPOSITIONS = frozenset(
    {
        "EXECUTED_SUCCESS",
        "EXECUTED_FAILURE",
        "CANCELLED",
        "PATH_SKIPPED",
        "INHERITED_FROM_ATTEMPT",
        "MISSING_RESULT",
        "UNKNOWN_RESULT",
    }
)
LIMITATION_CLASSES = frozenset(
    {"unknown", "incomplete", "recorded_only", "simulated", "unobservable"}
)
REPRESENTED_CLASSES = LIMITATION_CLASSES | {"verified", "complete"}
EXCEPTION_SCOPES = frozenset({"this-instance-only"})
EXCEPTION_DISPOSITIONS = frozenset(
    {
        "COMPLIANT",
        "NONCOMPLIANT_UNRATIFIED",
        "NONCOMPLIANT_RATIFIED",
        "DEVIATION_UNRATIFIED",
        "INVALID_EXCEPTION",
        "UNCERTAIN_ASSOCIATION",
    }
)

# Severity rank: refusal > violation > gap > informational. Findings sort by
# (rank, code, refs); favorable findings never suppress deficiencies (R32).
FINDING_RANKS = {
    "SELF_REQUIREMENT_REFUSED": 0,
    "AUTO_ACCEPTANCE_REFUSED": 0,
    "LIMIT_EXCEEDED": 0,
    "LIMITATION_ESCALATION": 1,
    "SIMULATED_AS_ACTUAL": 1,
    "SENSITIVE_DISCLOSURE": 1,
    "POST_STOP_EXECUTION": 1,
    "UNAUTHORIZED_EXECUTION": 1,
    "BUDGET_DEVIATION": 1,
    "AUTHORIZATION_MISMATCH": 1,
    "INVALID_RECOVERY_ASSOCIATION": 1,
    "MISSING_RECOVERY_AUTHORIZATION": 1,
    "INVALID_EXCEPTION": 1,
    "INTEGRITY_MISMATCH": 1,
    "SOURCE_MISMATCH": 1,
    "PARENT_MISMATCH": 1,
    "INHERITED_MISREPRESENTED": 1,
    "CROSS_ATTEMPT_AGGREGATION": 1,
    "REQUIRED_CONTEXT_NOT_EXECUTED": 1,
    "UNSUPPORTED_NOT_APPLICABLE": 1,
    "REQUIRED_MISSING": 2,
    "CONDITIONAL_MISSING": 2,
    "MISSING_JUSTIFICATION": 2,
    "MISSING_INVOCATION_EVIDENCE": 2,
    "MISSING_EXIT_STATUS": 2,
    "MISSING_ATTEMPT_EVIDENCE": 2,
    "MISSING_CANONICAL_EVIDENCE": 2,
    "MISSING_PREREQUISITE": 2,
    "INPUT_SCOPE_MISMATCH": 2,
    "DERIVATION_UNSUPPORTED": 2,
    "DUPLICATE_DELIVERABLE": 2,
    "UNSUPPORTED_REUSE": 2,
    "DANGLING_REFERENCE": 2,
    "AMBIGUOUS_ASSOCIATION": 2,
    "WRONG_ATTEMPT_JOB": 2,
    "BYTE_VERIFICATION_UNSATISFIED": 2,
    "STALE_CHECKPOINT": 2,
    "DEVIATION_UNRATIFIED": 2,
    "UNCERTAIN_ASSOCIATION": 2,
    "CONTRADICTORY_DISPOSITIONS": 2,
    "OPTIONAL_MISSING": 3,
    "INVENTORY_INCOMPLETE": 3,
    "IDENTITY_ONLY": 3,
    "NONCOMPLIANT_RATIFIED": 3,
    "ASSOCIATED_RECURRENCE": 3,
}
FINDING_CODES = frozenset(FINDING_RANKS)

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_INT64_MAX = 9223372036854775807


class AECRejected(ValueError):
    """Structural malformation or unsupported input — REFUSED at intake."""


class _LimitHit(Exception):
    def __init__(self, bound: str):
        super().__init__(bound)
        self.bound = bound


def _rej(msg: str) -> None:
    raise AECRejected(msg)


def _is_str(v) -> bool:
    return isinstance(v, str)


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _echo(v, limit: int = 128) -> str:
    s = str(v)
    return s if len(s) <= limit else s[:limit] + "..."


def _check_text(v, name: str) -> str:
    if not _is_str(v) or not v:
        _rej(f"{name}: must be a non-empty string")
    if len(v.encode("utf-8")) > BOUNDS["string_bytes"]:
        _rej(f"{name}: string bound exceeded")
    return v


def _check_id(v, name: str) -> str:
    v = _check_text(v, name)
    if len(v) > BOUNDS["identity_chars"] or not _ID_RE.match(v):
        _rej(f"{name}: invalid identity {_echo(v)}")
    return v


def _check_int(v, name: str, lo: int = 0, hi: int = _INT64_MAX) -> int:
    if not _is_int(v) or v < lo or v > hi:
        _rej(f"{name}: invalid integer {_echo(v)}")
    return v


def _check_number_nodes(v, depth: int, budget: list) -> None:
    budget[0] += 1
    if budget[0] > BOUNDS["metadata_nodes"]:
        _rej("metadata_nodes bound exceeded")
    if depth > BOUNDS["metadata_depth"]:
        _rej("metadata_depth bound exceeded")
    if isinstance(v, dict):
        for k, x in v.items():
            _check_text(k, "metadata key")
            _check_number_nodes(x, depth + 1, budget)
    elif isinstance(v, list):
        for x in v:
            _check_number_nodes(x, depth + 1, budget)
    elif isinstance(v, str):
        _check_text(v, "metadata value")
    elif v is None or isinstance(v, bool) or _is_int(v) or isinstance(v, float):
        pass
    else:
        _rej("metadata: unsupported value type")


def canonical_bytes(obj) -> bytes:
    return S.canonical_json_bytes(obj)


def result_digest(result: dict) -> str:
    body = {k: v for k, v in result.items() if k != "result_digest"}
    return hashlib.sha256(canonical_bytes(body)).hexdigest()


def _fields(obj, required: frozenset, optional: frozenset, name: str) -> dict:
    if not isinstance(obj, dict):
        _rej(f"{name}: not an object")
    unknown = set(obj) - required - optional
    if unknown:
        _rej(f"{name}: prohibited fields {sorted(unknown)}")
    for f in required:
        if f not in obj:
            _rej(f"{name}: missing required field {f}")
    return obj


def _check_digest(v, name: str) -> str:
    v = _check_text(v, name)
    if not _SHA_RE.match(v):
        _rej(f"{name}: invalid digest {_echo(v)}")
    return v


# --------------------------------------------------------------------------
# Record-family validators (strict: closed fields, closed enums, bounds).


def _check_deliverable(obj) -> dict:
    _fields(
        obj,
        required=frozenset(
            {"schema", "deliverable_id", "class"}
        ),
        optional=frozenset(
            {"predicate_satisfied", "applicability_authority",
             "artifact_refs", "source_ref", "requires_byte_verification"}
        ),
        name="deliverable",
    )
    if obj["schema"] != DELIVERABLE_SCHEMA:
        _rej(f"deliverable.schema: unsupported {_echo(obj['schema'])}")
    cls = obj["class"]
    if cls not in DELIVERABLE_CLASSES:
        _rej(f"deliverable.class: unsupported {_echo(cls)}")
    out = {
        "deliverable_id": _check_id(obj["deliverable_id"], "deliverable_id"),
        "class": cls,
        "predicate_satisfied": None,
        "applicability_authority": None,
        "artifact_refs": [],
        "source_ref": None,
        "requires_byte_verification": False,
    }
    if obj.get("predicate_satisfied") is not None:
        if not isinstance(obj["predicate_satisfied"], bool):
            _rej("predicate_satisfied: must be boolean")
        out["predicate_satisfied"] = obj["predicate_satisfied"]
    if obj.get("applicability_authority") is not None:
        out["applicability_authority"] = _check_id(
            obj["applicability_authority"], "applicability_authority")
    if obj.get("artifact_refs") is not None:
        if not isinstance(obj["artifact_refs"], list):
            _rej("artifact_refs: must be a list")
        out["artifact_refs"] = [
            _check_id(a, "artifact_refs[]") for a in obj["artifact_refs"]
        ]
    if obj.get("source_ref") is not None:
        out["source_ref"] = _check_text(obj["source_ref"], "source_ref")
    if obj.get("requires_byte_verification") is not None:
        if not isinstance(obj["requires_byte_verification"], bool):
            _rej("requires_byte_verification: must be boolean")
        out["requires_byte_verification"] = obj["requires_byte_verification"]
    return out


def _check_requirements(obj) -> dict:
    _fields(
        obj,
        required=frozenset(
            {"schema", "authority_id", "authority_digest", "deliverables"}
        ),
        optional=frozenset(
            {"expected_execution_identities", "invocation_budgets",
             "acceptance_prerequisites", "expected_scope",
             "checkpoint", "docs_only_claim"}
        ),
        name="requirements",
    )
    if obj["schema"] != REQ_SCHEMA:
        _rej(f"requirements.schema: unsupported {_echo(obj['schema'])}")
    out = {
        "schema": REQ_SCHEMA,
        "authority_id": _check_id(obj["authority_id"], "authority_id"),
        "authority_digest": _check_digest(
            obj["authority_digest"], "authority_digest"),
        "deliverables": [],
        "expected_execution_identities": [],
        "invocation_budgets": {},
        "acceptance_prerequisites": [],
        "expected_scope": None,
        "checkpoint": None,
        "docs_only_claim": False,
    }
    if not isinstance(obj["deliverables"], list):
        _rej("deliverables: must be a list")
    if len(obj["deliverables"]) > BOUNDS["deliverables"]:
        _rej("deliverables: count bound exceeded")
    seen = set()
    for d in obj["deliverables"]:
        nd = _check_deliverable(d)
        if nd["deliverable_id"] in seen:
            _rej(f"deliverables: duplicate identity {nd['deliverable_id']!r}")
        seen.add(nd["deliverable_id"])
        out["deliverables"].append(nd)
    if obj.get("expected_execution_identities") is not None:
        v = obj["expected_execution_identities"]
        if not isinstance(v, list):
            _rej("expected_execution_identities: must be a list")
        out["expected_execution_identities"] = [
            _check_id(e, "expected_execution_identities[]") for e in v
        ]
    if obj.get("invocation_budgets") is not None:
        v = obj["invocation_budgets"]
        if not isinstance(v, dict):
            _rej("invocation_budgets: must be an object")
        for tool, n in v.items():
            out["invocation_budgets"][_check_id(tool, "tool")] = _check_int(
                n, "budget", 0)
    if obj.get("acceptance_prerequisites") is not None:
        v = obj["acceptance_prerequisites"]
        if not isinstance(v, list):
            _rej("acceptance_prerequisites: must be a list")
        for p in v:
            _fields(
                p,
                required=frozenset({"prereq_id", "satisfied"}),
                optional=frozenset({"evidence_refs"}),
                name="prerequisite",
            )
            if not isinstance(p["satisfied"], bool):
                _rej("prereq.satisfied: must be boolean")
            np = {"prereq_id": _check_id(p["prereq_id"], "prereq_id"),
                  "satisfied": p["satisfied"],
                  "evidence_refs": [
                      _check_id(r, "prereq.evidence_refs[]")
                      for r in p.get("evidence_refs", [])
                  ]}
            out["acceptance_prerequisites"].append(np)
    if obj.get("expected_scope") is not None:
        out["expected_scope"] = _check_id(obj["expected_scope"],
                                          "expected_scope")
    if obj.get("checkpoint") is not None:
        c = obj["checkpoint"]
        _fields(c, required=frozenset({"commit"}),
                optional=frozenset({"tree", "label"}), name="checkpoint")
        out["checkpoint"] = {
            "commit": _check_text(c["commit"], "checkpoint.commit"),
            "tree": _check_text(c["tree"], "checkpoint.tree")
            if "tree" in c else None,
            "label": _check_text(c["label"], "checkpoint.label")
            if "label" in c else None,
        }
    if obj.get("docs_only_claim") is not None:
        if not isinstance(obj["docs_only_claim"], bool):
            _rej("docs_only_claim: must be boolean")
        out["docs_only_claim"] = obj["docs_only_claim"]
    if len(canonical_bytes(out)) > BOUNDS["requirements_bytes"]:
        _rej("requirements: byte bound exceeded")
    return out


def _check_artifact(obj) -> dict:
    _fields(
        obj,
        required=frozenset({"schema", "artifact_id"}),
        optional=frozenset(
            {"path", "recorded_sha256", "recorded_size_bytes",
             "measured_sha256", "measured_size_bytes", "byte_availability",
             "sensitivity", "origin", "source_ref",
             "represented_as_actual", "reuse_association"}
        ),
        name="artifact",
    )
    if obj["schema"] != ARTIFACT_SCHEMA:
        _rej(f"artifact.schema: unsupported {_echo(obj['schema'])}")
    out = {"artifact_id": _check_id(obj["artifact_id"], "artifact_id"),
           "path": None, "recorded_sha256": None, "recorded_size_bytes": None,
           "measured_sha256": None, "measured_size_bytes": None,
           "byte_availability": "bytes_retained", "sensitivity": "none",
           "origin": "observed", "source_ref": None,
           "represented_as_actual": False, "reuse_association": False}
    if obj.get("path") is not None:
        out["path"] = _check_text(obj["path"], "path")
    for k in ("recorded_sha256", "measured_sha256"):
        if obj.get(k) is not None:
            out[k] = _check_digest(obj[k], k)
    for k in ("recorded_size_bytes", "measured_size_bytes"):
        if obj.get(k) is not None:
            out[k] = _check_int(obj[k], k)
    if obj.get("byte_availability") is not None:
        v = obj["byte_availability"]
        if v not in ("bytes_retained", "recorded_identity_only",
                     "unretained", "partial"):
            _rej(f"byte_availability: unsupported {_echo(v)}")
        out["byte_availability"] = v
    if obj.get("sensitivity") is not None:
        v = obj["sensitivity"]
        if v not in ("none", "sensitive_raw_embedded",
                     "low_entropy_digest"):
            _rej(f"sensitivity: unsupported {_echo(v)}")
        out["sensitivity"] = v
    if obj.get("origin") is not None:
        v = obj["origin"]
        if v not in ("observed", "simulated", "inferred"):
            _rej(f"origin: unsupported {_echo(v)}")
        out["origin"] = v
    if obj.get("source_ref") is not None:
        out["source_ref"] = _check_text(obj["source_ref"], "source_ref")
    if obj.get("represented_as_actual") is not None:
        if not isinstance(obj["represented_as_actual"], bool):
            _rej("represented_as_actual: must be boolean")
        out["represented_as_actual"] = obj["represented_as_actual"]
    if obj.get("reuse_association") is not None:
        if not isinstance(obj["reuse_association"], bool):
            _rej("reuse_association: must be boolean")
        out["reuse_association"] = obj["reuse_association"]
    return out


def _check_evidence(obj) -> dict:
    _fields(
        obj,
        required=frozenset({"artifacts", "deliverable_coverage"}),
        optional=frozenset(
            {"observed_collection", "expected_membership",
             "inventory_observation", "requirements_embedded",
             "acceptance_field"}
        ),
        name="evidence",
    )
    # A4/R24: an evidence object may never define its own requirements or
    # acceptance outcome.
    if obj.get("requirements_embedded") is not None:
        _rej("evidence: embedded requirement definitions are prohibited")
    if obj.get("acceptance_field") is not None:
        _rej("evidence: embedded acceptance outcome is prohibited")
    out = {"artifacts": [], "deliverable_coverage": {},
           "observed_collection": None, "expected_membership": None,
           "inventory_observation": "complete"}
    arts = obj["artifacts"]
    if not isinstance(arts, list):
        _rej("artifacts: must be a list")
    if len(arts) > BOUNDS["artifact_records"]:
        _rej("artifacts: count bound exceeded")
    seen = set()
    for a in arts:
        na = _check_artifact(a)
        if na["artifact_id"] in seen:
            _rej(f"artifacts: duplicate identity {na['artifact_id']!r}")
        seen.add(na["artifact_id"])
        out["artifacts"].append(na)
    cov = obj["deliverable_coverage"]
    if not isinstance(cov, dict):
        _rej("deliverable_coverage: must be an object")
    if len(cov) > BOUNDS["deliverables"]:
        _rej("deliverable_coverage: count bound exceeded")
    for did, refs in cov.items():
        _check_id(did, "deliverable_coverage key")
        if not isinstance(refs, list):
            _rej("deliverable_coverage refs: must be a list")
        if len(refs) > BOUNDS["associations"]:
            _rej("deliverable_coverage refs: count bound exceeded")
        out["deliverable_coverage"][did] = [
            _check_id(r, "deliverable_coverage refs[]") for r in refs
        ]
    for k in ("observed_collection", "expected_membership"):
        if k in obj and obj[k] is not None:
            v = obj[k]
            if not isinstance(v, list):
                _rej(f"{k}: must be a list")
            if len(v) > BOUNDS["associations"]:
                _rej(f"{k}: count bound exceeded")
            out[k] = [_check_text(n, f"{k}[]") for n in v]
    if obj.get("inventory_observation") is not None:
        v = obj["inventory_observation"]
        if v not in ("complete", "incomplete", "unobservable"):
            _rej(f"inventory_observation: unsupported {_echo(v)}")
        out["inventory_observation"] = v
    return out


def _check_exec(obj) -> dict:
    _fields(
        obj,
        required=frozenset({"schema", "exec_id", "tool"}),
        optional=frozenset(
            {"input_identity", "input_scope", "expected_scope",
             "exit_status", "exit_class", "child_exec_ref",
             "authorization_ref", "authorization_digest",
             "attempt_ref", "post_trigger", "reserved",
             "terminal_evidence_ref", "deviation_class",
             "incident_associations"}
        ),
        name="exec",
    )
    if obj["schema"] != EXEC_SCHEMA:
        _rej(f"exec.schema: unsupported {_echo(obj['schema'])}")
    out = {"exec_id": _check_id(obj["exec_id"], "exec_id"),
           "tool": _check_id(obj["tool"], "tool"),
           "input_identity": None, "input_scope": None, "expected_scope": None,
           "exit_status": None, "exit_class": "observed",
           "child_exec_ref": None, "authorization_ref": None,
           "authorization_digest": None, "attempt_ref": None,
           "post_trigger": False, "reserved": True,
           "terminal_evidence_ref": None, "deviation_class": None,
           "incident_associations": []}
    if obj.get("input_identity") is not None:
        out["input_identity"] = _check_text(obj["input_identity"],
                                            "input_identity")
    for k in ("input_scope", "expected_scope"):
        if k in obj:
            out[k] = _check_id(obj[k], k)
    if obj.get("exit_status") is not None and obj["exit_status"] is not None:
        out["exit_status"] = _check_int(obj["exit_status"], "exit_status",
                                        -2147483648, 2147483647)
    if obj.get("exit_class") is not None:
        if obj["exit_class"] not in EXIT_CLASSES:
            _rej(f"exit_class: unsupported {_echo(obj['exit_class'])}")
        out["exit_class"] = obj["exit_class"]
    if obj.get("child_exec_ref") is not None:
        out["child_exec_ref"] = _check_id(obj["child_exec_ref"],
                                          "child_exec_ref")
    if obj.get("authorization_ref") is not None:
        out["authorization_ref"] = _check_id(obj["authorization_ref"],
                                             "authorization_ref")
    if obj.get("authorization_digest") is not None:
        out["authorization_digest"] = _check_digest(
            obj["authorization_digest"], "authorization_digest")
    if obj.get("attempt_ref") is not None:
        out["attempt_ref"] = _check_id(obj["attempt_ref"], "attempt_ref")
    for k in ("post_trigger", "reserved"):
        if k in obj:
            if not isinstance(obj[k], bool):
                _rej(f"{k}: must be boolean")
            out[k] = obj[k]
    if obj.get("terminal_evidence_ref") is not None:
        out["terminal_evidence_ref"] = _check_id(
            obj["terminal_evidence_ref"], "terminal_evidence_ref")
    if obj.get("deviation_class") is not None:
        v = obj["deviation_class"]
        if v not in ("none", "input_contract", "scope", "budget",
                     "unauthorized", "other"):
            _rej(f"deviation_class: unsupported {_echo(v)}")
        out["deviation_class"] = v
    if obj.get("incident_associations") is not None:
        v = obj["incident_associations"]
        if not isinstance(v, list):
            _rej("incident_associations: must be a list")
        out["incident_associations"] = [
            _check_id(i, "incident_associations[]") for i in v
        ]
    return out


def _check_ci(obj) -> dict:
    _fields(
        obj,
        required=frozenset({"schema", "attempts", "jobs"}),
        optional=frozenset({"candidate"}),
        name="ci",
    )
    if obj["schema"] != CI_SCHEMA:
        _rej(f"ci.schema: unsupported {_echo(obj['schema'])}")
    attempts = obj["attempts"]
    if not isinstance(attempts, list):
        _rej("ci.attempts: must be a list")
    if len(attempts) > BOUNDS["ci_attempts"]:
        _rej("ci.attempts: count bound exceeded")
    out_attempts = [_check_id(a, "ci.attempts[]") for a in attempts]
    jobs = obj["jobs"]
    if not isinstance(jobs, list):
        _rej("ci.jobs: must be a list")
    if len(jobs) > BOUNDS["ci_jobs"]:
        _rej("ci.jobs: count bound exceeded")
    out_jobs = []
    for j in jobs:
        _fields(
            j,
            required=frozenset(
                {"job_id", "context", "attempt", "disposition"}
            ),
            optional=frozenset(
                {"required", "canonical_ref", "inherited_from",
                 "claimed_executed_in_attempt", "aggregated_from_attempts"}
            ),
            name="ci.job",
        )
        if j["disposition"] not in JOB_DISPOSITIONS:
            _rej(f"job.disposition: unsupported {_echo(j['disposition'])}")
        nj = {"job_id": _check_id(j["job_id"], "job_id"),
              "context": _check_id(j["context"], "context"),
              "attempt": _check_id(j["attempt"], "attempt"),
              "disposition": j["disposition"],
              "required": bool(j.get("required", False)),
              "canonical_ref": j.get("canonical_ref"),
              "inherited_from": j.get("inherited_from"),
              "claimed_executed_in_attempt":
                  j.get("claimed_executed_in_attempt"),
              "aggregated_from_attempts":
                  j.get("aggregated_from_attempts")}
        if nj["canonical_ref"] is not None:
            nj["canonical_ref"] = _check_id(nj["canonical_ref"],
                                            "canonical_ref")
        if nj["inherited_from"] is not None:
            nj["inherited_from"] = _check_id(nj["inherited_from"],
                                             "inherited_from")
        if nj["claimed_executed_in_attempt"] is not None:
            nj["claimed_executed_in_attempt"] = _check_id(
                nj["claimed_executed_in_attempt"],
                "claimed_executed_in_attempt")
        if nj["aggregated_from_attempts"] is not None:
            if not isinstance(nj["aggregated_from_attempts"], list):
                _rej("aggregated_from_attempts: must be a list")
            nj["aggregated_from_attempts"] = [
                _check_id(a, "aggregated_from_attempts[]")
                for a in nj["aggregated_from_attempts"]
            ]
        out_jobs.append(nj)
    out = {"attempts": out_attempts, "jobs": out_jobs, "candidate": None}
    if obj.get("candidate") is not None:
        c = obj["candidate"]
        _fields(c,
                required=frozenset({"parent", "tree"}),
                optional=frozenset({"expected_parent", "expected_tree"}),
                name="ci.candidate")
        out["candidate"] = {
            "parent": _check_text(c["parent"], "candidate.parent"),
            "expected_parent": _check_text(c["expected_parent"],
                                           "expected_parent")
            if "expected_parent" in c else None,
            "tree": _check_text(c["tree"], "candidate.tree"),
            "expected_tree": _check_text(c["expected_tree"], "expected_tree")
            if "expected_tree" in c else None,
        }
    return out


def _check_exception_record(obj) -> dict:
    _fields(
        obj,
        required=frozenset({"schema", "exception_id", "target_ref",
                            "affected_requirement",
                            "authorization_association", "ratification_scope"}),
        optional=frozenset({"permanent_limitation"}),
        name="exception",
    )
    if obj["schema"] != EXCEPTION_SCHEMA:
        _rej(f"exception.schema: unsupported {_echo(obj['schema'])}")
    out = {"exception_id": _check_id(obj["exception_id"], "exception_id"),
           "target_ref": _check_id(obj["target_ref"], "target_ref"),
           "affected_requirement": _check_id(
               obj["affected_requirement"], "affected_requirement"),
           "authorization_association": _check_text(
               obj["authorization_association"], "authorization_association"),
           "ratification_scope": obj["ratification_scope"],
           "permanent_limitation": bool(
               obj.get("permanent_limitation", False))}
    if out["ratification_scope"] not in EXCEPTION_SCOPES:
        _rej(f"ratification_scope: unsupported "
             f"{_echo(out['ratification_scope'])}")
    return out


def _check_stop(obj) -> dict:
    _fields(
        obj,
        required=frozenset({"schema", "stop_id", "trigger_exec_ref"}),
        optional=frozenset({"covered_after"}),
        name="stop",
    )
    if obj["schema"] != STOP_SCHEMA:
        _rej(f"stop.schema: unsupported {_echo(obj['schema'])}")
    out = {"stop_id": _check_id(obj["stop_id"], "stop_id"),
           "trigger_exec_ref": _check_id(obj["trigger_exec_ref"],
                                         "trigger_exec_ref"),
           "covered_after": []}
    if obj.get("covered_after") is not None:
        if not isinstance(obj["covered_after"], list):
            _rej("covered_after: must be a list")
        out["covered_after"] = [
            _check_id(e, "covered_after[]") for e in obj["covered_after"]
        ]
    return out


def _check_limitation(obj) -> dict:
    _fields(
        obj,
        required=frozenset({"schema", "limitation_id", "class",
                            "represented_class"}),
        optional=frozenset({"preserved"}),
        name="limitation",
    )
    if obj["schema"] != LIMITATION_SCHEMA:
        _rej(f"limitation.schema: unsupported {_echo(obj['schema'])}")
    if obj["class"] not in LIMITATION_CLASSES:
        _rej(f"limitation.class: unsupported {_echo(obj['class'])}")
    if obj["represented_class"] not in REPRESENTED_CLASSES:
        _rej(f"limitation.represented_class: unsupported "
             f"{_echo(obj['represented_class'])}")
    return {"limitation_id": _check_id(obj["limitation_id"], "limitation_id"),
            "class": obj["class"],
            "represented_class": obj["represented_class"],
            "preserved": bool(obj.get("preserved", True))}


def _check_vinput(obj) -> dict:
    _fields(
        obj,
        required=frozenset({"schema", "input_id", "exec_ref"}),
        optional=frozenset({"declared_scope", "expected_scope",
                            "derivation", "observed_source_ref",
                            "identity_set_ref"}),
        name="verification_input",
    )
    if obj["schema"] != VINPUT_SCHEMA:
        _rej(f"verification_input.schema: unsupported {_echo(obj['schema'])}")
    out = {"input_id": _check_id(obj["input_id"], "input_id"),
           "exec_ref": _check_id(obj["exec_ref"], "exec_ref"),
           "declared_scope": None, "expected_scope": None,
           "derivation": "unknown", "observed_source_ref": None,
           "identity_set_ref": None}
    for k in ("declared_scope", "expected_scope", "observed_source_ref",
              "identity_set_ref"):
        if k in obj:
            out[k] = _check_id(obj[k], k)
    if obj.get("derivation") is not None:
        if obj["derivation"] not in DERIVATIONS:
            _rej(f"derivation: unsupported {_echo(obj['derivation'])}")
        out["derivation"] = obj["derivation"]
    return out


def _check_recovery(obj) -> dict:
    _fields(
        obj,
        required=frozenset({"recovery_id", "original_exec_ref"}),
        optional=frozenset({"authorization_ref"}),
        name="recovery",
    )
    return {"recovery_id": _check_id(obj["recovery_id"], "recovery_id"),
            "original_exec_ref": _check_id(obj["original_exec_ref"],
                                           "original_exec_ref"),
            "authorization_ref": _check_id(obj["authorization_ref"],
                                           "authorization_ref")
            if obj.get("authorization_ref") is not None else None}


def validate_input(obj) -> dict:
    """Strict structural validation of an aec-input/v1 record."""
    if not isinstance(obj, dict):
        _rej("input: not an object")
    allowed = {"schema", "eval_id", "requirements", "evidence", "executions",
               "ci", "exceptions", "recovery", "stop_records", "limitations",
               "verification_inputs", "metadata"}
    unknown = set(obj) - allowed
    if unknown:
        _rej(f"input: prohibited fields {sorted(unknown)}")
    for f in ("schema", "eval_id", "requirements", "evidence"):
        if f not in obj:
            _rej(f"input: missing required field {f}")
    if obj["schema"] != INPUT_SCHEMA:
        _rej(f"input.schema: unsupported {_echo(obj['schema'])}")
    out = {"schema": INPUT_SCHEMA,
           "eval_id": _check_id(obj["eval_id"], "eval_id")}
    node_budget = [0]
    if obj.get("metadata") is not None:
        _check_number_nodes(obj["metadata"], 0, node_budget)
        out["metadata"] = obj["metadata"]

    out["requirements"] = _check_requirements(obj["requirements"])
    out["evidence"] = _check_evidence(obj["evidence"])

    execs = obj.get("executions", [])
    if not isinstance(execs, list):
        _rej("executions: must be a list")
    if len(execs) > BOUNDS["executions"]:
        _rej("executions: count bound exceeded")
    seen = set()
    out["executions"] = []
    for e in execs:
        ne = _check_exec(e)
        if ne["exec_id"] in seen:
            _rej(f"executions: duplicate exec_id {ne['exec_id']!r}")
        seen.add(ne["exec_id"])
        out["executions"].append(ne)

    out["ci"] = _check_ci(obj["ci"]) if "ci" in obj else None

    excs = obj.get("exceptions", [])
    if not isinstance(excs, list):
        _rej("exceptions: must be a list")
    if len(excs) > BOUNDS["exception_records"]:
        _rej("exceptions: count bound exceeded")
    out["exceptions"] = [_check_exception_record(e) for e in excs]

    stops = obj.get("stop_records", [])
    if not isinstance(stops, list):
        _rej("stop_records: must be a list")
    if len(stops) > BOUNDS["stop_records"]:
        _rej("stop_records: count bound exceeded")
    out["stop_records"] = [_check_stop(s) for s in stops]

    lims = obj.get("limitations", [])
    if not isinstance(lims, list):
        _rej("limitations: must be a list")
    if len(lims) > BOUNDS["limitation_records"]:
        _rej("limitations: count bound exceeded")
    out["limitations"] = [_check_limitation(l) for l in lims]

    vins = obj.get("verification_inputs", [])
    if not isinstance(vins, list):
        _rej("verification_inputs: must be a list")
    if len(vins) > BOUNDS["verification_inputs"]:
        _rej("verification_inputs: count bound exceeded")
    out["verification_inputs"] = [_check_vinput(v) for v in vins]

    recs = obj.get("recovery", [])
    if not isinstance(recs, list):
        _rej("recovery: must be a list")
    out["recovery"] = [_check_recovery(r) for r in recs]

    if len(canonical_bytes(out)) > BOUNDS["input_bytes"]:
        _rej("input: byte bound exceeded")
    return out


# --------------------------------------------------------------------------
# Evaluation.


class _Eval:
    def __init__(self, norm: dict):
        self.n = norm
        self.findings = []
        self.work = 0

    def _step(self, n: int = 1) -> None:
        self.work += n
        if self.work > BOUNDS["traversal_work"]:
            raise _LimitHit("traversal_work")
        if len(self.findings) > BOUNDS["findings"]:
            raise _LimitHit("findings")

    def _find(self, code: str, refs, reason: str = "") -> None:
        if code not in FINDING_CODES:
            raise AssertionError(f"unknown finding code {code}")
        self._step()
        self.findings.append(
            {"code": code,
             "refs": sorted(_check_id(r, "refs[]") for r in refs),
             "reason": S.bounded_reason(reason)})
        if len(self.findings) > BOUNDS["findings"]:
            raise _LimitHit("findings")

    # -- coverage / cardinality (R2,R3,R25,R26) --
    def _coverage(self) -> None:
        reqs = {d["deliverable_id"]: d
                for d in self.n["requirements"]["deliverables"]}
        cov = self.n["evidence"]["deliverable_coverage"]
        artifact_ids = {a["artifact_id"] for a in self.n["evidence"]["artifacts"]}
        artifact_use = {}
        for did, refs in cov.items():
            self._step()
            if did not in reqs:
                self._find("DANGLING_REFERENCE", [did],
                           "coverage for undeclared deliverable")
            for r in refs:
                if r not in artifact_ids:
                    self._find("DANGLING_REFERENCE", [r],
                               f"coverage of {did} references unknown artifact")
                artifact_use.setdefault(r, []).append(did)
        # duplicate logical identity inside a single coverage list
        for did, refs in cov.items():
            if len(set(refs)) != len(refs):
                self._find("DUPLICATE_DELIVERABLE", [did],
                           "duplicate artifact identity within coverage")
        # unsupported reuse: same artifact on >1 deliverable without
        # an explicit reuse association on the artifact record
        arts = {a["artifact_id"]: a for a in self.n["evidence"]["artifacts"]}
        for ref, dids in artifact_use.items():
            if len(dids) > 1:
                art = arts.get(ref)
                if art is None or not art["reuse_association"]:
                    self._find("UNSUPPORTED_REUSE", [ref] + sorted(dids),
                               "artifact reused across deliverables without "
                               "explicit association")
        for did, d in reqs.items():
            self._step()
            present = did in cov and bool(cov[did])
            if d["class"] == "required":
                if not present:
                    self._find("REQUIRED_MISSING", [did],
                               "required deliverable without coverage")
            elif d["class"] == "conditional":
                if d["predicate_satisfied"] is True and not present:
                    self._find("CONDITIONAL_MISSING", [did],
                               "conditional predicate satisfied, coverage "
                               "absent")
                if (d["predicate_satisfied"] is False
                        and d["applicability_authority"] is None
                        and not present):
                    self._find("UNSUPPORTED_NOT_APPLICABLE", [did],
                               "not-applicable without declared authority")
                if (d["predicate_satisfied"] is False
                        and d["applicability_authority"] is None and present):
                    pass
            elif d["class"] == "optional" and not present:
                self._find("OPTIONAL_MISSING", [did],
                           "optional deliverable absent (informational)")

    # -- artifact integrity + sensitivity (R4,R27,R31; a14 sensitivity) --
    def _integrity(self) -> None:
        reqs = {d["deliverable_id"]: d
                for d in self.n["requirements"]["deliverables"]}
        cov = self.n["evidence"]["deliverable_coverage"]
        needs_bytes = {
            r for did, d in reqs.items() if d["requires_byte_verification"]
            for r in cov.get(did, [])
        }
        for a in self.n["evidence"]["artifacts"]:
            self._step()
            aid = a["artifact_id"]
            if (a["measured_sha256"] is not None
                    and a["recorded_sha256"] is not None
                    and a["measured_sha256"] != a["recorded_sha256"]):
                self._find("INTEGRITY_MISMATCH", [aid],
                           "recorded digest differs from measured digest")
            if (a["measured_size_bytes"] is not None
                    and a["recorded_size_bytes"] is not None
                    and a["measured_size_bytes"] != a["recorded_size_bytes"]):
                self._find("INTEGRITY_MISMATCH", [aid],
                           "recorded size differs from measured size")
            if a["byte_availability"] in ("recorded_identity_only",
                                          "unretained", "partial"):
                self._find("IDENTITY_ONLY", [aid],
                           f"artifact is {a['byte_availability']} — identity "
                           "only, never byte-verification evidence")
                if aid in needs_bytes:
                    self._find("BYTE_VERIFICATION_UNSATISFIED", [aid],
                               "deliverable requires byte verification")
            if a["sensitivity"] != "none":
                self._find("SENSITIVE_DISCLOSURE", [aid],
                           f"sensitivity class {a['sensitivity']} embedded "
                           "in evaluation input")
            if a["origin"] == "simulated" and a["represented_as_actual"]:
                self._find("SIMULATED_AS_ACTUAL", [aid],
                           "simulated-origin record represented as actual "
                           "observation")
            cp = self.n["requirements"].get("checkpoint")
            if cp and a["source_ref"] is not None \
                    and a["source_ref"] != cp["commit"]:
                self._find("SOURCE_MISMATCH", [aid],
                           "artifact source association differs from "
                           "declared checkpoint")
            if cp and cp["label"] is not None and a["source_ref"] is not None \
                    and a["source_ref"] != cp["label"]:
                self._find("STALE_CHECKPOINT", [aid],
                           "artifact source differs from labeled snapshot")

    # -- executions, budgets, exits, terminal evidence (R6,R7,R17,R21) --
    def _executions(self) -> None:
        reqs = self.n["requirements"]
        expected = set(reqs["expected_execution_identities"])
        budgets = reqs["invocation_budgets"]
        counts = {}
        exec_ids = set()
        for e in self.n["executions"]:
            self._step()
            eid = e["exec_id"]
            exec_ids.add(eid)
            counts[e["tool"]] = counts.get(e["tool"], 0) + 1
            if expected and eid not in expected:
                self._find("UNAUTHORIZED_EXECUTION", [eid],
                           "execution absent from expected identities")
            if e["authorization_ref"] is None:
                self._find("DANGLING_REFERENCE", [eid],
                           "execution missing authorization identity")
            elif (e["authorization_digest"] is not None
                  and e["authorization_digest"]
                  != reqs["authority_digest"]):
                self._find("AUTHORIZATION_MISMATCH", [eid],
                           "authorization identity digest mismatch")
            if e["exit_status"] is not None and e["exit_class"] != "observed":
                self._find("CONTRADICTORY_DISPOSITIONS", [eid],
                           "numeric exit status supplied while exit class "
                           "declares it unobserved — contradictory "
                           "dispositions")
            elif e["exit_class"] != "observed" or e["exit_status"] is None:
                self._find("MISSING_EXIT_STATUS", [eid],
                           f"actual exit {e['exit_class']} — never assumed")
            if e["child_exec_ref"] is not None:
                child = next(
                    (c for c in self.n["executions"]
                     if c["exec_id"] == e["child_exec_ref"]), None)
                if child is not None and (
                        child["exit_class"] != "observed"
                        or child["exit_status"] is None) \
                        and e["exit_status"] == 0:
                    self._find("MISSING_EXIT_STATUS",
                               [e["child_exec_ref"]],
                               "wrapper exit 0 with unavailable child exit — "
                               "child exit never assumed")
            if e["terminal_evidence_ref"] is None:
                self._find("MISSING_INVOCATION_EVIDENCE", [eid],
                           "no terminal/output evidence reference")
        for tool, n in counts.items():
            self._step()
            if tool in budgets and n > budgets[tool]:
                self._find("BUDGET_DEVIATION", [],
                           f"tool {tool} invoked {n}x vs budget "
                           f"{budgets[tool]} — input error does not "
                           "replenish budget")
        for eid in sorted(expected - exec_ids):
            self._step()
            self._find("MISSING_INVOCATION_EVIDENCE", [eid],
                       "expected execution identity without observed record")
        # invocation inventory completeness (R21): absent-from-evidence
        # executions are undetectable; declared partial observation is a
        # limitation finding, never fabricated completeness
        if self.n["evidence"]["inventory_observation"] != "complete":
            self._find("INVENTORY_INCOMPLETE", [],
                       f"declared inventory observation is "
                       f"{self.n['evidence']['inventory_observation']}")

    # -- verification input scope + derivation (R16,R20) --
    def _verification_inputs(self) -> None:
        reqs = self.n["requirements"]
        exec_ids = {e["exec_id"] for e in self.n["executions"]}
        obs = self.n["evidence"]["observed_collection"]
        exp = self.n["evidence"]["expected_membership"]
        for v in self.n["verification_inputs"]:
            self._step()
            if v["exec_ref"] not in exec_ids:
                self._find("DANGLING_REFERENCE", [v["exec_ref"]],
                           "verification input for unknown execution")
            scope = v["expected_scope"] or reqs["expected_scope"]
            if (v["declared_scope"] is not None and scope is not None
                    and v["declared_scope"] != scope):
                self._find("INPUT_SCOPE_MISMATCH", [v["input_id"]],
                           "declared input scope differs from expected "
                           "semantic scope")
            if v["derivation"] == "expected_membership":
                self._find("DERIVATION_UNSUPPORTED", [v["input_id"]],
                           "input derived from expected membership alone — "
                           "expected membership is not observed membership")
            if (v["derivation"] == "observed_evidence"
                    and v["observed_source_ref"] is None):
                self._find("DERIVATION_UNSUPPORTED", [v["input_id"]],
                           "claimed observed-evidence derivation without "
                           "observed source reference")
            # protected-vs-full substitution: membership-set comparison
            if v["identity_set_ref"] is not None and obs is not None \
                    and exp is not None:
                if v["declared_scope"] == "full_collection" and \
                        scope == "protected_membership":
                    self._find("INPUT_SCOPE_MISMATCH", [v["input_id"]],
                               "full collection substituted for protected "
                               "membership input")

    # -- mandatory stop chronology (R18,R19) --
    def _stops(self) -> None:
        exec_ids = {e["exec_id"] for e in self.n["executions"]}
        covered = set()
        for s in self.n["stop_records"]:
            self._step()
            if s["trigger_exec_ref"] not in exec_ids:
                self._find("DANGLING_REFERENCE", [s["trigger_exec_ref"]],
                           "stop trigger references unknown execution")
            covered.update(s["covered_after"])
        for e in self.n["executions"]:
            if e["post_trigger"] and e["exec_id"] in covered:
                self._find("POST_STOP_EXECUTION", [e["exec_id"]],
                           "covered invocation executed after mandatory-stop "
                           "trigger")

    # -- recovery association (R28 scope; h18-adjacent) --
    def _recovery(self) -> None:
        exec_ids = {e["exec_id"] for e in self.n["executions"]}
        for r in self.n["recovery"]:
            self._step()
            if r["authorization_ref"] is None:
                self._find("MISSING_RECOVERY_AUTHORIZATION",
                           [r["recovery_id"]],
                           "recovery record without separate authority")
            if r["original_exec_ref"] not in exec_ids:
                self._find("INVALID_RECOVERY_ASSOCIATION",
                           [r["recovery_id"]],
                           "recovery bound to unknown original execution")

    # -- exceptions (R9, a9 model) --
    def _exceptions(self) -> dict:
        """Resolve supplied exception records against deviation findings.

        Returns mapping target_ref -> disposition. A ratified exception never
        erases the deviation finding (NONCOMPLIANT_RATIFIED is informational
        association, not rewriting).
        """
        deviation_targets = set()
        for f in self.findings:
            deviation_targets.update(f["refs"])
        deviation_targets.update(
            e["exec_id"] for e in self.n["executions"]
            if e["deviation_class"] not in (None, "none"))
        dispositions = {}
        for x in self.n["exceptions"]:
            self._step()
            if x["target_ref"] not in deviation_targets:
                self._find("UNCERTAIN_ASSOCIATION", [x["exception_id"]],
                           "exception targets no observed deviation")
                dispositions[x["exception_id"]] = "UNCERTAIN_ASSOCIATION"
            else:
                dispositions[x["exception_id"]] = "NONCOMPLIANT_RATIFIED"
                self._find("NONCOMPLIANT_RATIFIED", [x["target_ref"]],
                           f"exception {x['exception_id']} associated — "
                           "deviation preserved, never rewritten")
        return dispositions

    # -- CI attempts / contexts / candidate (R8,R28,R31) --
    def _ci(self) -> None:
        ci = self.n["ci"]
        if ci is None:
            return
        attempt_ids = set(ci["attempts"])
        docs_only = self.n["requirements"]["docs_only_claim"]
        for j in ci["jobs"]:
            self._step()
            if j["attempt"] not in attempt_ids:
                self._find("WRONG_ATTEMPT_JOB", [j["job_id"]],
                           "job references undeclared attempt")
            if (j["disposition"] == "PATH_SKIPPED" and j["required"]
                    and not docs_only):
                self._find("REQUIRED_CONTEXT_NOT_EXECUTED", [j["job_id"]],
                           "required context path-skipped without docs-only "
                           "condition")
            if j["disposition"] == "CANCELLED" and j["canonical_ref"] is None:
                self._find("MISSING_CANONICAL_EVIDENCE", [j["job_id"]],
                           "cancelled job without canonical evidence — "
                           "cancellation does not excuse missing evidence")
            if j["disposition"] in ("EXECUTED_FAILURE", "MISSING_RESULT",
                                    "UNKNOWN_RESULT") \
                    and j["canonical_ref"] is None:
                self._find("MISSING_CANONICAL_EVIDENCE", [j["job_id"]],
                           f"{j['disposition']} without canonical evidence")
            if (j["inherited_from"] is not None
                    and j["claimed_executed_in_attempt"] is not None
                    and j["inherited_from"]
                    != j["claimed_executed_in_attempt"]):
                self._find("INHERITED_MISREPRESENTED", [j["job_id"]],
                           "inherited result claimed as executed in a "
                           "different attempt")
            if j["aggregated_from_attempts"]:
                for a in j["aggregated_from_attempts"]:
                    if a not in attempt_ids:
                        self._find("CROSS_ATTEMPT_AGGREGATION",
                                   [j["job_id"]],
                                   "aggregation combines unrelated attempts")
        cand = ci.get("candidate")
        if cand is not None:
            self._step()
            if (cand["expected_parent"] is not None
                    and cand["parent"] != cand["expected_parent"]):
                self._find(
                    "PARENT_MISMATCH", [],
                    "candidate parent mismatch — equivalent tree does not "
                    "satisfy the parent requirement")
            if (cand["expected_tree"] is not None
                    and cand["tree"] != cand["expected_tree"]):
                self._find("SOURCE_MISMATCH", [],
                           "candidate tree differs from expected tree")

    # -- historical limitations (R27) --
    def _limitations(self) -> None:
        for l in self.n["limitations"]:
            self._step()
            if (l["represented_class"] in ("verified", "complete")
                    and l["represented_class"] != l["class"]) or \
                    not l["preserved"]:
                self._find("LIMITATION_ESCALATION", [l["limitation_id"]],
                           f"{l['class']} limitation represented as "
                           f"{l['represented_class']} — later ratification "
                           "never fabricates unavailable observations")

    # -- acceptance prerequisites (R18,R29) --
    def _prerequisites(self) -> None:
        for p in self.n["requirements"]["acceptance_prerequisites"]:
            self._step()
            if not p["satisfied"]:
                self._find("MISSING_PREREQUISITE", [p["prereq_id"]],
                           "mandatory acceptance prerequisite not satisfied")

    # -- recurrence associations (R23) --
    def _recurrence(self) -> None:
        for e in self.n["executions"]:
            for inc in e["incident_associations"]:
                self._step()
                self._find("ASSOCIATED_RECURRENCE", [e["exec_id"], inc],
                           "explicitly associated historical incident — "
                           "recurrence represented without inferred shared "
                           "root cause")

    def run(self) -> None:
        self._coverage()
        self._integrity()
        self._executions()
        self._verification_inputs()
        self._stops()
        self._recovery()
        self._exceptions()
        self._ci()
        self._limitations()
        self._prerequisites()
        self._recurrence()


def _dispositions(result_findings, norm) -> dict:
    codes = {f["code"] for f in result_findings}
    reqs = norm["requirements"]
    cov = norm["evidence"]["deliverable_coverage"]
    execs = norm["executions"]

    # technical result: represented outcomes only; independent of compliance
    exits = [e for e in execs if e["exit_class"] == "observed"
             and e["exit_status"] is not None]
    jobs = (norm["ci"] or {}).get("jobs", [])
    if any(e["exit_status"] != 0 for e in exits) or any(
            j["disposition"] == "EXECUTED_FAILURE" for j in jobs):
        technical = "REPRESENTED_FAILURE"
    elif exits or jobs:
        technical = "REPRESENTED_SUCCESS"
    elif not execs and not jobs:
        technical = "NONE"
    else:
        technical = "INDETERMINATE"

    coverage = (
        "REQUIRED_MISSING" if "REQUIRED_MISSING" in codes
        else "CONDITIONAL_MISSING" if "CONDITIONAL_MISSING" in codes
        else "OPTIONAL_MISSING" if "OPTIONAL_MISSING" in codes
        else "ALL_SATISFIED")

    if "INTEGRITY_MISMATCH" in codes:
        integrity = "MISMATCH"
    elif "BYTE_VERIFICATION_UNSATISFIED" in codes:
        integrity = "UNVERIFIABLE"
    elif "IDENTITY_ONLY" in codes:
        integrity = "IDENTITY_ONLY"
    else:
        integrity = "ALL_VERIFIED" if norm["evidence"]["artifacts"] \
            else "UNVERIFIABLE"

    if codes & {"SOURCE_MISMATCH", "PARENT_MISMATCH"}:
        source = "MISMATCH"
    elif "DANGLING_REFERENCE" in codes:
        source = "DANGLING_REFERENCE"
    elif "AMBIGUOUS_ASSOCIATION" in codes or "WRONG_ATTEMPT_JOB" in codes:
        source = "UNRESOLVED"
    else:
        source = "RESOLVED"

    gaps = {"REQUIRED_MISSING", "CONDITIONAL_MISSING",
            "MISSING_INVOCATION_EVIDENCE", "MISSING_ATTEMPT_EVIDENCE",
            "MISSING_CANONICAL_EVIDENCE", "OPTIONAL_MISSING"}
    completeness = "GAPS" if codes & gaps else "COMPLETE"
    if codes & {"INVENTORY_INCOMPLETE"}:
        completeness = "INCOMPLETE" if completeness == "COMPLETE" \
            else completeness

    inventory = {
        "complete": "COMPLETE",
        "incomplete": "INCOMPLETE",
        "unobservable": "UNOBSERVABLE",
    }[norm["evidence"]["inventory_observation"]]

    if "UNAUTHORIZED_EXECUTION" in codes:
        compliance = "UNAUTHORIZED_EXECUTION"
    elif "BUDGET_DEVIATION" in codes:
        compliance = "BUDGET_DEVIATION"
    elif "MISSING_EXIT_STATUS" in codes:
        compliance = "MISSING_EXIT_STATUS"
    elif "INVENTORY_INCOMPLETE" in codes:
        compliance = "INVENTORY_INCOMPLETE"
    else:
        compliance = "COMPLIANT"

    stop = ("POST_STOP_EXECUTION" if "POST_STOP_EXECUTION" in codes
            else "STOP_SCOPE_UNRESOLVED"
            if any(s["trigger_exec_ref"] not in
                   {e["exec_id"] for e in execs}
                   for s in norm["stop_records"])
            else "COMPLIANT")

    if "UNSUPPORTED_NOT_APPLICABLE" in codes:
        applicability = "UNSUPPORTED_NOT_APPLICABLE"
    elif "MISSING_JUSTIFICATION" in codes:
        applicability = "MISSING_JUSTIFICATION"
    else:
        applicability = "SATISFIED"

    if "MISSING_RECOVERY_AUTHORIZATION" in codes:
        recovery = "MISSING_AUTHORIZATION"
    elif "INVALID_RECOVERY_ASSOCIATION" in codes or \
            "UNCERTAIN_ASSOCIATION" in codes:
        recovery = "INVALID_ASSOCIATION"
    elif norm["recovery"]:
        recovery = "VALID"
    else:
        recovery = "NONE"

    limitations = ("ESCALATION_DETECTED"
                   if codes & {"LIMITATION_ESCALATION",
                               "SIMULATED_AS_ACTUAL"} else "PRESERVED")

    prereq = ("MISSING_PREREQUISITE" if "MISSING_PREREQUISITE" in codes
              else "SATISFIED")
    admissibility = "REPRESENTED" if norm["exceptions"] else "NOT_REPRESENTED"

    temporal = ("LABEL_INCONSISTENCY" if "STALE_CHECKPOINT" in codes
                else "UNSUPPORTED_ORDERING"
                if codes & {"INHERITED_MISREPRESENTED",
                            "CROSS_ATTEMPT_AGGREGATION",
                            "WRONG_ATTEMPT_JOB"}
                else "CONSISTENT")

    return {
        "technical_result": technical,
        "requirement_coverage": coverage,
        "artifact_identity_association": integrity,
        "source_association": source,
        "evidence_completeness": completeness,
        "invocation_inventory": inventory,
        "execution_authorization_compliance": compliance,
        "mandatory_stop_compliance": stop,
        "temporal_integrity": temporal,
        "applicability": applicability,
        "recovery_association": recovery,
        "historical_limitations": limitations,
        "owner_admissibility": admissibility,
        "acceptance_prerequisites": prereq,
        "owner_acceptance": "NOT_EVALUATED",
    }


def _coverage_disclosure(norm) -> dict:
    """AEC-R33: evaluated / deferred / inapplicable / unobservable."""
    reqs = {d["deliverable_id"]: d
            for d in norm["requirements"]["deliverables"]}
    cov = norm["evidence"]["deliverable_coverage"]
    evaluated, inapplicable = [], []
    for did, d in reqs.items():
        if d["class"] == "conditional" and d["predicate_satisfied"] is False \
                and d["applicability_authority"] is not None:
            inapplicable.append(did)
        else:
            evaluated.append(did)
    unobservable = [] if norm["evidence"]["inventory_observation"] \
        == "complete" else ["invocation_inventory"]
    return {"evaluated": sorted(evaluated),
            "deferred": [],
            "inapplicable": sorted(inapplicable),
            "unobservable": sorted(unobservable)}


def evaluate(input_obj) -> dict:
    """Pure deterministic completeness evaluation. Structural malformation
    raises AECRejected; bound exhaustion yields a REFUSED result. The
    owner_acceptance dimension is always NOT_EVALUATED; a successful
    evaluation never implies technical success, authorization compliance or
    owner acceptance (AEC-R12/R30)."""
    norm = validate_input(input_obj)
    runner = _Eval(norm)
    refused = None
    try:
        runner.run()
    except _LimitHit as lh:
        refused = lh.bound
        runner.findings.append(
            {"code": "LIMIT_EXCEEDED", "refs": [],
             "reason": f"bound exhausted: {lh.bound}"}
        )

    # deterministic precedence: (severity rank, code, refs)
    findings = sorted(
        runner.findings,
        key=lambda f: (FINDING_RANKS[f["code"]], f["code"], f["refs"]))
    codes = {f["code"] for f in findings}
    status = ("REFUSED" if refused
              else "PARTIAL_INPUT" if "INVENTORY_INCOMPLETE" in codes
              else "COMPLETE")
    dims = _dispositions(findings, norm)
    result = {
        "schema": RESULT_SCHEMA,
        "eval_id": norm["eval_id"],
        "dimensions": {
            "evaluation_status": status,
            "input_structural_validity": "VALID",
            **dims,
        },
        "findings": findings,
        "coverage_disclosure": _coverage_disclosure(norm),
        "bounds": dict(BOUNDS),
    }
    result["result_digest"] = result_digest(result)
    if len(canonical_bytes(result)) > BOUNDS["result_bytes"]:
        result["findings"] = [
            {"code": "LIMIT_EXCEEDED", "refs": [],
             "reason": "result findings exceed result bound"}
        ]
        result["result_digest"] = result_digest(result)
    return result
