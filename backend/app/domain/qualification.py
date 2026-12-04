"""U-5d-0b Phase beta-3-C-I — pure synthetic qualification evaluator.

ISOLATED FOUNDATION. Alternative D+ architecture: controlled profile and
policy association, bounded input normalization, pure deterministic
evaluation, orthogonal result dimensions and structured explanation.

This module performs NO filesystem, database, enrollment, integrity,
hardware, network, clock, scheduling or production behavior. All
observation context is supplied as bounded data. Synthetic criteria
satisfaction NEVER establishes actual operational qualification,
execution eligibility, trusted enrollment or production trust.

Non-activation declarations (preserved, never altered by any result):

    production_trust: false
    execution_eligible: false
    operational_qualification: "unestablished"
    trusted_enrollment: "unestablished"
    installation_publication: "not_performed"
"""

from __future__ import annotations

import hashlib
import json

QUAL_VERSION = "qual-eval/v0"
EVALUATOR_VERSION = "evaluator/0.1"

NON_ACTIVATION = {
    "production_trust": False,
    "execution_eligible": False,
    "operational_qualification": "unestablished",
    "trusted_enrollment": "unestablished",
    "installation_publication": "not_performed",
}

# ---- ratified C-I bounds (H3) ----------------------------------------------
MAX_PROFILE_BYTES = 65536
MAX_CRITERIA = 64
MAX_EVIDENCE_ITEMS = 256
MAX_META_DEPTH = 8
MAX_META_NODES = 512
MAX_STRING_CHARS = 4096
MAX_STRING_BYTES = 16384
MAX_INT = 9007199254740991          # 2**53 - 1
MAX_INPUT_BYTES = 262144
MAX_FINDINGS = 1024
MAX_REASONS = 512
MAX_RESULT_BYTES = 65536
WORK_BUDGET = 4194304               # deterministic counting model

SCHEMA_VERSION = "v0"
KNOWN_SCHEMA_VERSIONS = ("v0",)

_ABSENT = "unbound"
_NOT_ENROLLED = "not_enrolled"
_APPLICABILITY_DEFERRED = "not_observed"

# Controlled criterion implementation inventory (bounded; no caller code).
_CRITERION_KINDS = frozenset({
    "reference_valid",
    "generation_integrity",
    "enrollment_applicable",
    "capability_compatible",
    "configuration_available",
    "evidence_complete",
    "evidence_consistent",
    "policy_compliant",
    "unsupported_capability",
})

# Controlled synthetic policy expectation (H6). The smallest in-module
# mechanism: a policy_id is controlled iff it is declared here with its
# expected policy_digest and mandatory criterion inventory. Submitted
# material can never extend or weaken this table.
_SYNTHETIC_POLICY = {
    "synthetic-generic/v0": {
        "policy_digest": "sha256:" + hashlib.sha256(
            b"qual-policy/synthetic-generic/v0").hexdigest(),
        "mandatory_criteria": ("reference_valid", "generation_integrity"),
    },
}


class Refusal(Exception):
    """Deterministic controlled-refusal classification."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _refuse(reason: str):
    raise Refusal(reason)


# ---- exact-type input custody (H4) ------------------------------------------

def _norm(node, depth: int, budget: dict):
    """Recursively normalize to owned canonical structures.

    Exact built-in types only — dispatch on ``type(node) is T`` so caller
    subclasses, custom mappings/sequences and magic methods can never
    influence recognition. Depth, node and cycle limits are enforced
    incrementally before any serialization occurs.
    """
    budget["work"] += 1
    if budget["work"] > WORK_BUDGET:
        _refuse("BOUND_WORK")
    if depth > MAX_META_DEPTH:
        _refuse("BOUND_METADATA_DEPTH")
    budget["nodes"] += 1
    if budget["nodes"] > MAX_META_NODES:
        _refuse("BOUND_METADATA_NODES")

    t = type(node)
    if node is None or t is bool:
        return node
    if t is int:
        if abs(node) > MAX_INT:
            _refuse("BOUND_INTEGER")
        return node
    if t is float:
        if node != node or node in (float("inf"), float("-inf")):
            _refuse("BOUND_FLOAT")
        return node
    if t is str:
        if len(node) > MAX_STRING_CHARS:
            _refuse("BOUND_STRING")
        try:
            raw = node.encode("utf-8")
        except UnicodeEncodeError:
            _refuse("INVALID_UNICODE")
        if len(raw) > MAX_STRING_BYTES:
            _refuse("BOUND_STRING_BYTES")
        return raw.decode("utf-8")
    if t in (list, tuple):
        ident = id(node)
        if ident in budget["active"]:
            _refuse("CYCLIC_STRUCTURE")
        budget["active"].add(ident)
        out = [_norm(v, depth + 1, budget) for v in node]
        budget["active"].discard(ident)
        return out
    if t is dict:
        ident = id(node)
        if ident in budget["active"]:
            _refuse("CYCLIC_STRUCTURE")
        budget["active"].add(ident)
        out = {}
        for k, v in node.items():
            if type(k) is not str:
                _refuse("NON_STRING_KEY")
            out[_norm(k, depth + 1, budget)] = _norm(v, depth + 1, budget)
        budget["active"].discard(ident)
        return out
    _refuse("UNSUPPORTED_TYPE")


def _canon(obj) -> str:
    """Deterministic canonical representation (sorted keys, compact)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False)


def _digest(contract: str, obj) -> str:
    return "sha256:" + hashlib.sha256(
        (contract + "\x00" + _canon(obj)).encode("utf-8")).hexdigest()


# ---- identity construction (H1/H2) ------------------------------------------

def _subject_key(subject: dict) -> str:
    body = {
        "rref_digest": subject.get("rref_digest"),
        "generation_id": subject.get("generation_id"),
        "enrollment_instance_id":
            subject.get("enrollment_instance_id", _NOT_ENROLLED),
        "profile_id": subject.get("profile_id"),
        "hwid_context": subject.get("hwid_context", _ABSENT),
        "lcfg_context": subject.get("lcfg_context", _ABSENT),
    }
    return _digest("qual-subject/v0", body)


def _result_key(subject_key: str, inputs_digest: str, evidence_digest: str,
                profile: dict, policy_id: str, per_criterion: list,
                dims: dict, reasons: list) -> str:
    body = {
        "subject_key": subject_key,
        "normalized_inputs_digest": inputs_digest,
        "evidence_digest": evidence_digest,
        "profile_digest": profile["profile_digest"],
        "profile_id": profile["profile_id"],
        "policy_id": policy_id,
        "evaluator_version": EVALUATOR_VERSION,
        "per_criterion": per_criterion,
        "aggregate_dims": dims,
        "reasons": reasons,
    }
    return _digest("qual-result/v0", body)


# ---- controlled profile/policy association (H6) -----------------------------

def _control_profile(profile: dict):
    if not isinstance(profile, dict) or not profile:
        _refuse("EMPTY_PROFILE")
    policy_id = profile.get("policy_id")
    ctrl = _SYNTHETIC_POLICY.get(policy_id)
    if ctrl is None:
        _refuse("POLICY_NOT_CONTROLLED")
    if profile.get("policy_digest") != ctrl["policy_digest"]:
        _refuse("POLICY_DIGEST_MISMATCH")
    if profile.get("schema_version") not in KNOWN_SCHEMA_VERSIONS:
        _refuse("UNSUPPORTED_VERSION")
    criteria = profile.get("criteria")
    if not isinstance(criteria, list) or not criteria:
        _refuse("MISSING_MANDATORY_CRITERION")
    if len(criteria) > MAX_CRITERIA:
        _refuse("BOUND_CRITERIA_COUNT")
    seen = set()
    for c in criteria:
        cid = c.get("criterion") if isinstance(c, dict) else None
        if cid in seen:
            _refuse("DUPLICATE_CRITERION")
        seen.add(cid)
        if cid not in _CRITERION_KINDS:
            _refuse("UNKNOWN_CRITERION")
        if c.get("schema_version", SCHEMA_VERSION) not in KNOWN_SCHEMA_VERSIONS:
            _refuse("UNSUPPORTED_VERSION")
    for m in ctrl["mandatory_criteria"]:
        if m not in seen:
            _refuse("MISSING_MANDATORY_CRITERION")
    if profile.get("profile_digest") != _digest(
            "qual-profile/v0",
            {k: v for k, v in profile.items() if k != "profile_digest"}):
        _refuse("PROFILE_DIGEST_MISMATCH")


# ---- input normalization -----------------------------------------------------

def normalize_inputs(raw: dict) -> dict:
    """Bounded owned normalization of the evaluation request.

    Returns normalized structure or raises Refusal with a deterministic
    classification. Never invokes caller-controlled behavior for type
    recognition; never serializes before structural limits are applied.
    """
    if type(raw) is not dict:
        _refuse("INPUT_NOT_MAPPING")
    ev = raw.get("evidence")
    if type(ev) is list and len(ev) > MAX_EVIDENCE_ITEMS:
        _refuse("BOUND_EVIDENCE_ITEMS")
    prof = raw.get("profile")
    if type(prof) is dict:
        crits = prof.get("criteria")
        if type(crits) is list and len(crits) > MAX_CRITERIA:
            _refuse("BOUND_CRITERIA_COUNT")
    budget = {"work": 0, "nodes": 0, "active": set()}
    out = _norm(raw, 0, budget)
    enc = _canon(out)
    if len(enc.encode("utf-8")) > MAX_INPUT_BYTES:
        _refuse("BOUND_INPUT")
    return out


# ---- criterion evaluation (pure, deterministic) ------------------------------

def _crit(criterion: dict, evidence: list, profile: dict, budget: dict) -> dict:
    kind = criterion["criterion"]
    want = criterion.get("require", {})
    hits = [e for e in evidence
            if isinstance(e, dict) and e.get("criterion") == kind]
    budget["work"] += len(evidence) + 1
    if budget["work"] > WORK_BUDGET:
        _refuse("BOUND_WORK")
    if not hits:
        return {"criterion": kind, "state": "failed",
                "reason": "EVIDENCE_MISSING"}
    for e in hits:
        budget["work"] += 1
        ok = all(e.get(k) == v for k, v in want.items())
        if ok and e.get("status") == "satisfied":
            return {"criterion": kind, "state": "satisfied",
                    "reason": "OK"}
    return {"criterion": kind, "state": "failed",
            "reason": "EVIDENCE_UNSATISFIED"}


def _aggregate(per_criterion: list, evidence_validity: str,
               reasons: list) -> dict:
    """Deterministic precedence — hard block > invalid > incomplete >
    stale > uncertain > satisfied. Unknown never conceals a hard block."""
    if any(c["state"] == "failed" for c in per_criterion):
        return {"evaluation_status": "evaluated",
                "evidence_validity": evidence_validity,
                "criteria_outcome": "not_satisfied",
                "current_applicability": _APPLICABILITY_DEFERRED}
    if evidence_validity in ("incomplete", "invalid", "inconsistent"):
        return {"evaluation_status": "evaluated",
                "evidence_validity": evidence_validity,
                "criteria_outcome": "not_evaluated",
                "current_applicability": _APPLICABILITY_DEFERRED}
    return {"evaluation_status": "evaluated",
            "evidence_validity": evidence_validity,
            "criteria_outcome": "satisfied",
            "current_applicability": _APPLICABILITY_DEFERRED}


# ---- pure evaluation ---------------------------------------------------------

def pure_evaluate(normalized: dict) -> dict:
    """Pure deterministic evaluation of normalized inputs.

    Result carries orthogonal dimensions; satisfaction never implies
    actual qualification or applicability. Applicability is emitted as
    the explicit deferred marker ``not_observed`` — actual observation
    is a C-II responsibility.
    """
    profile = normalized.get("profile")
    if isinstance(profile, dict):
        enc = _canon(profile).encode("utf-8")
        if len(enc) > MAX_PROFILE_BYTES:
            _refuse("BOUND_PROFILE")
    _control_profile(profile)

    evidence = normalized.get("evidence", [])
    if not isinstance(evidence, list):
        _refuse("EVIDENCE_NOT_LIST")
    if len(evidence) > MAX_EVIDENCE_ITEMS:
        _refuse("BOUND_EVIDENCE_ITEMS")

    evidence_validity = "valid"
    reasons = []
    if any(e.get("status") == "invalid" for e in evidence
           if isinstance(e, dict)):
        evidence_validity = "invalid"
        reasons.append("EVIDENCE_INVALID")
    elif not evidence:
        evidence_validity = "incomplete"
        reasons.append("EVIDENCE_INCOMPLETE")
    obs = normalized.get("observation", {})
    if isinstance(obs, dict) and obs.get("stale"):
        evidence_validity = "stale"
        reasons.append("OBSERVATION_STALE")

    budget = {"work": 0, "nodes": 0, "active": set()}
    per_criterion = [_crit(c, evidence, profile, budget)
                     for c in profile["criteria"]]
    if len(per_criterion) > MAX_FINDINGS:
        _refuse("BOUND_FINDINGS")
    for c in per_criterion:
        if c["state"] == "failed" and c["reason"] not in reasons:
            reasons.append(c["reason"])
    reasons = sorted(set(reasons))
    if len(reasons) > MAX_REASONS:
        _refuse("BOUND_REASONS")

    dims = _aggregate(per_criterion, evidence_validity, reasons)
    subject_key = _subject_key(normalized.get("subject", {}))
    inputs_digest = _digest("qual-inputs/v0", {
        "criteria": [c["criterion"] for c in profile["criteria"]],
        "observation": obs,
    })
    evidence_digest = _digest("qual-evidence/v0", evidence)
    result_key = _result_key(subject_key, inputs_digest, evidence_digest,
                             profile, profile["policy_id"], per_criterion,
                             dims, reasons)

    result = {
        "contract": "qual-result/v0",
        "evaluator": EVALUATOR_VERSION,
        "subject_key": subject_key,
        "result_key": result_key,
        "evaluation_status": dims["evaluation_status"],
        "evidence_validity": dims["evidence_validity"],
        "criteria_outcome": dims["criteria_outcome"],
        "current_applicability": dims["current_applicability"],
        "per_criterion": per_criterion,
        "reasons": reasons,
        "evidence_digest": evidence_digest,
        "inputs_digest": inputs_digest,
        "profile_digest": profile["profile_digest"],
        "policy_id": profile["policy_id"],
        "non_activation": dict(NON_ACTIVATION),
        "explanation": {
            "summary": "%s/%s/%s" % (dims["criteria_outcome"],
                                     dims["evidence_validity"],
                                     dims["current_applicability"]),
            "per_criterion": {
                c["criterion"]: c["reason"] for c in per_criterion},
        },
    }
    if len(_canon(result).encode("utf-8")) > MAX_RESULT_BYTES:
        _refuse("BOUND_RESULT")
    return result


def evaluate_profile(raw: dict) -> dict:
    """Single entry point: normalize then pure-evaluate.

    Refusals are returned as deterministic refused results rather than
    raised, so callers always receive an inspectable outcome.
    """
    try:
        normalized = normalize_inputs(raw)
        return pure_evaluate(normalized)
    except Refusal as r:
        return {
            "contract": "qual-result/v0",
            "evaluator": EVALUATOR_VERSION,
            "evaluation_status": "refused",
            "evidence_validity": "not_evaluated",
            "criteria_outcome": "not_evaluated",
            "current_applicability": _APPLICABILITY_DEFERRED,
            "per_criterion": [],
            "reasons": [r.reason],
            "non_activation": dict(NON_ACTIVATION),
        }


__all__ = [
    "QUAL_VERSION", "EVALUATOR_VERSION", "NON_ACTIVATION", "Refusal",
    "MAX_PROFILE_BYTES", "MAX_CRITERIA", "MAX_EVIDENCE_ITEMS",
    "MAX_META_DEPTH", "MAX_META_NODES", "MAX_STRING_CHARS",
    "MAX_STRING_BYTES", "MAX_INT", "MAX_INPUT_BYTES", "MAX_FINDINGS",
    "MAX_REASONS", "MAX_RESULT_BYTES", "WORK_BUDGET",
    "normalize_inputs", "pure_evaluate", "evaluate_profile",
    "_subject_key", "_result_key", "_aggregate",
]
