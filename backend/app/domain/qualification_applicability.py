"""U-5d-0b Phase beta-3-C-II — synthetic qualification association and
applicability layer (Alternative D+).

Determines whether a historical C-I synthetic result is associated with a
supplied subject and whether it remains applicable under supplied
lifecycle, integrity, hardware, configuration, policy and freshness
observations. Pure and deterministic: injected owned snapshots only —
no filesystem, enrollment-ledger, integrity-measurement, hardware,
clock, network or production behavior.

Internal dependency (ratified B4/R5): this module reuses accepted pure
C-I helpers — exact-type normalization, canonicalization, domain-
separated digests and the ``qual-subject/v0`` / ``qual-result/v0``
identity constructions — via explicit static import from
``app.domain.qualification``. The dependency direction is strictly
C-II -> C-I; no C-I source is modified and no mutable policy state
(``_SYNTHETIC_POLICY``) is imported.

An ``applicable`` verdict is NOT actual operational qualification,
NOT execution eligibility, NOT production trust.

Non-activation declarations (preserved on every result path):

    production_trust: false
    execution_eligible: false
    operational_qualification: "unestablished"
    trusted_enrollment: "unestablished"
    installation_publication: "not_performed"
"""

from __future__ import annotations

from app.domain.qualification import (
    EVALUATOR_VERSION,
    NON_ACTIVATION,
    MAX_INPUT_BYTES,
    MAX_INT,
    MAX_REASONS,
    MAX_RESULT_BYTES,
    Refusal,
    _ABSENT,
    _canon,
    _digest,
    _norm,
    _refuse,
    _result_key as _c1_result_key,
    _subject_key,
)

APP_VERSION = "app-eval/0.1"
APP_CONTRACT = "qual-app/v0"

# ---- C-II-specific bound ----------------------------------------------------
MAX_SNAPSHOT_GROUPS = 8


# ---- applicability inputs ----------------------------------------------------

_REQUIRED_RESULT_FIELDS = (
    "contract", "evaluator", "subject_key", "result_key",
    "evaluation_status", "evidence_validity", "criteria_outcome",
    "current_applicability", "per_criterion", "reasons",
    "evidence_digest", "inputs_digest", "profile_digest", "policy_id",
    "non_activation",
)

_ENROLLMENT_STATUS = frozenset({
    "effective", "revoked", "invalidated", "superseded",
    "absent_authoritative", "missing", "unrelated", "uncertain",
    "busy", "malformed",
})
_INTEGRITY_STATUS = frozenset({
    "match", "mismatch", "missing", "incomplete", "stale",
    "uncertain", "unrelated",
})
_ASSOC_STATUS = frozenset({"match", "mismatch", "not_required", "unknown",
                           "missing"})
_POLICY_STATUS = frozenset({"match", "mismatch", "unknown", "missing"})

_TERMINAL_ENROLLMENT = {"revoked": "ENROLLMENT_REVOKED",
                        "invalidated": "ENROLLMENT_INVALIDATED",
                        "absent_authoritative": "ENROLLMENT_ABSENT"}
_UNCERTAIN_ENROLLMENT = {"missing": "ENROLLMENT_MISSING",
                       "unrelated": "ENROLLMENT_MISSING",
                       "uncertain": "ENROLLMENT_UNCERTAIN",
                       "busy": "ENROLLMENT_UNCERTAIN",
                       "malformed": "ENROLLMENT_UNCERTAIN"}
_UNCERTAIN_INTEGRITY = {"missing": "INTEGRITY_UNCERTAIN",
                       "incomplete": "INTEGRITY_UNCERTAIN",
                       "uncertain": "INTEGRITY_UNCERTAIN",
                       "unrelated": "INTEGRITY_UNCERTAIN",
                       "stale": "STALE_OBSERVATION"}


def _result_key(result: dict) -> str:
    """Recompute the C-I result identity from embedded result fields.

    Thin adapter over the accepted C-I ``_result_key``: reconstructs the
    ``profile`` and ``aggregate_dims`` arguments from the flattened
    result so recomputation uses identical canonical fields.
    """
    return _c1_result_key(
        result["subject_key"],
        result["inputs_digest"],
        result["evidence_digest"],
        {"profile_digest": result["profile_digest"],
         "profile_id": result["profile_id"]},
        result["policy_id"],
        result["per_criterion"],
        {"evaluation_status": result["evaluation_status"],
         "evidence_validity": result["evidence_validity"],
         "criteria_outcome": result["criteria_outcome"],
         "current_applicability": result["current_applicability"]},
        result["reasons"],
    )


def _snap_norm(raw):
    """Bounded owned normalization of the applicability request."""
    if type(raw) is not dict:
        _refuse("INPUT_NOT_MAPPING")
    obs = raw.get("observations")
    if type(obs) is dict and len(obs) > MAX_SNAPSHOT_GROUPS:
        _refuse("BOUND_EVIDENCE_ITEMS")
    budget = {"work": 0, "nodes": 0, "active": set()}
    out = _norm(raw, 0, budget)
    if len(_canon(out).encode("utf-8")) > MAX_INPUT_BYTES:
        _refuse("BOUND_INPUT")
    return out


def _verify_result_integrity(result) -> dict:
    """Structural + recomputed-identity verification.

    The caller's assertion that a result 'evaluated successfully' is not
    trusted: embedded identity fields must be internally consistent, the
    evaluator version must match the controlled expectation and the
    recomputed result identity must equal the recorded one (any
    substantive field tampering invalidates the identity). Recomputed
    identity establishes internal content consistency, not
    authenticated provenance.
    """
    if not isinstance(result, dict):
        _refuse("RESULT_INVALID")
    for f in _REQUIRED_RESULT_FIELDS:
        if f not in result:
            _refuse("RESULT_INVALID")
    if result["contract"] != "qual-result/v0":
        _refuse("RESULT_INVALID")
    if result["evaluator"] != EVALUATOR_VERSION:
        _refuse("RESULT_INVALID")
    if result["non_activation"] != NON_ACTIVATION:
        _refuse("RESULT_INVALID")
    if result["evaluation_status"] not in (
            "not_evaluated", "evaluated", "refused", "cancelled"):
        _refuse("RESULT_INVALID")
    if not isinstance(result["subject_key"], str) \
            or not result["subject_key"].startswith("sha256:"):
        _refuse("RESULT_INVALID")
    if result["result_key"] != _result_key(result):
        _refuse("RESULT_INVALID")
    return result


def _obs_status(obs, allowed):
    if not isinstance(obs, dict) or "status" not in obs:
        _refuse("OBSERVATION_MALFORMED")
    s = obs["status"]
    if s not in allowed:
        _refuse("OBSERVATION_MALFORMED")
    return s


def _enrollment_map(obs) -> tuple:
    s = _obs_status(obs, _ENROLLMENT_STATUS)
    if s == "effective":
        return ("ok", None)
    if s == "superseded":
        return ("superseded", "ENROLLMENT_SUPERSEDED")
    if s in _TERMINAL_ENROLLMENT:
        return ("block", _TERMINAL_ENROLLMENT[s])
    return ("uncertain", _UNCERTAIN_ENROLLMENT[s])


def _integrity_map(obs) -> tuple:
    s = _obs_status(obs, _INTEGRITY_STATUS)
    if s == "match":
        return ("ok", None)
    if s == "mismatch":
        return ("block", "INTEGRITY_MISMATCH")
    return ("uncertain", _UNCERTAIN_INTEGRITY[s])


def _assoc_map(obs, block_code, uncertain_code) -> tuple:
    s = _obs_status(obs, _ASSOC_STATUS)
    if s in ("match", "not_required"):
        return ("ok", None)
    if s == "mismatch":
        return ("block", block_code)
    return ("uncertain", uncertain_code)


def _policy_map(obs) -> tuple:
    s = _obs_status(obs, _POLICY_STATUS)
    if s == "match":
        return ("ok", None)
    if s == "mismatch":
        return ("block", "POLICY_MISMATCH")
    return ("uncertain", "POLICY_UNCERTAIN")


def _freshness_map(obs) -> tuple:
    if not isinstance(obs, dict):
        _refuse("OBSERVATION_MALFORMED")
    if obs.get("contradictory") or obs.get("future") or obs.get("missing"):
        return ("uncertain", "FRESHNESS_UNCERTAIN")
    if obs.get("stale"):
        return ("uncertain", "STALE_OBSERVATION")
    for k in ("evaluation_time", "observation_time"):
        if k in obs:
            v = obs[k]
            if type(v) is not int or abs(v) > MAX_INT:
                _refuse("BOUND_INTEGER")
    return ("ok", None)


def _aggregate_app(result, checks, findings) -> dict:
    """Deterministic precedence: superseded enrollment > definitive
    block > historical-not-satisfied > uncertain > applicable.

    Definitive blocks are never hidden by incompleteness and all
    simultaneous findings are retained.
    """
    states = {dim: st for dim, (st, _c) in checks.items()}
    if states.get("enrollment") == "superseded":
        return {"applicability": "superseded"}
    if "block" in states.values():
        return {"applicability": "not_applicable"}
    if result["criteria_outcome"] != "satisfied":
        findings.append({"dimension": "result",
                         "code": "CRITERIA_NOT_SATISFIED"})
        return {"applicability": "not_applicable"}
    if "uncertain" in states.values():
        return {"applicability": "uncertain"}
    return {"applicability": "applicable"}


def _app_key(result, subject_key, obs_digest, verdict, findings) -> str:
    return _digest(APP_CONTRACT, {
        "result_key": result["result_key"],
        "subject_key": subject_key,
        "observations_digest": obs_digest,
        "policy_context": {"profile_digest": result["profile_digest"],
                           "policy_id": result["policy_id"]},
        "applicability_evaluator": APP_VERSION,
        "applicability": verdict["applicability"],
        "findings": findings,
    })


def assess_applicability(raw: dict) -> dict:
    """Pure deterministic association + applicability assessment.

    Refusals are returned as deterministic refused results rather than
    raised, so callers always receive an inspectable outcome.
    """
    try:
        normalized = _snap_norm(raw)
        result = _verify_result_integrity(normalized.get("result"))
        subject = normalized.get("subject")
        if not isinstance(subject, dict):
            _refuse("SUBJECT_MALFORMED")
        subject_key = _subject_key(subject)

        obs = normalized.get("observations", {})
        if not isinstance(obs, dict):
            _refuse("OBSERVATION_MALFORMED")
        ctx = {v.get("context_id") for v in obs.values()
               if isinstance(v, dict) and "context_id" in v}

        findings = []
        checks = {}
        checks["subject"] = (
            ("ok", None) if subject_key == result["subject_key"]
            else ("block", "SUBJECT_MISMATCH"))
        checks["enrollment"] = (
            _enrollment_map(obs["enrollment"])
            if "enrollment" in obs
            else ("uncertain", "ENROLLMENT_MISSING"))
        checks["integrity"] = (
            _integrity_map(obs["integrity"])
            if "integrity" in obs
            else ("uncertain", "INTEGRITY_UNCERTAIN"))

        hw_required = subject.get("hwid_context") not in (None, _ABSENT)
        cfg_required = subject.get("lcfg_context") not in (None, _ABSENT)
        hw_obs = obs.get("hardware", {"status": "not_required"}
                         if not hw_required else {"status": "missing"})
        cfg_obs = obs.get("config", {"status": "not_required"}
                          if not cfg_required else {"status": "missing"})
        if hw_required and isinstance(hw_obs, dict) \
                and hw_obs.get("status") == "not_required":
            hw_obs = {"status": "missing"}
        if cfg_required and isinstance(cfg_obs, dict) \
                and cfg_obs.get("status") == "not_required":
            cfg_obs = {"status": "missing"}
        checks["hardware"] = _assoc_map(
            hw_obs, "HW_MISMATCH", "HW_UNCERTAIN")
        checks["config"] = _assoc_map(
            cfg_obs, "CFG_MISMATCH", "CFG_UNCERTAIN")

        checks["policy"] = _policy_map(
            obs.get("policy", {"status": "match"}))
        prof_obs = obs.get("profile", {})
        checks["profile"] = (
            ("ok", None)
            if isinstance(prof_obs, dict)
            and prof_obs.get("status", "match") == "match"
            and prof_obs.get("profile_digest",
                             result["profile_digest"])
            == result["profile_digest"]
            else ("block", "PROFILE_MISMATCH"))
        checks["freshness"] = _freshness_map(
            obs.get("freshness", {}))
        checks["coherence"] = (
            ("ok", None) if len(ctx) <= 1
            else ("uncertain", "CONTEXT_INCOHERENT"))

        for dim, (_st, code) in checks.items():
            if code:
                findings.append({"dimension": dim, "code": code})
        verdict = _aggregate_app(result, checks, findings)
        findings = sorted(findings,
                          key=lambda f: (f["dimension"], f["code"]))
        if len(findings) > MAX_REASONS:
            _refuse("BOUND_REASONS")

        obs_digest = _digest("qual-app-obs/v0", obs)
        verdict["evaluation_status"] = "evaluated"
        out = {
            "contract": APP_CONTRACT,
            "applicability_evaluator": APP_VERSION,
            "result_key": result["result_key"],
            "subject_key": subject_key,
            "app_key": _app_key(result, subject_key, obs_digest,
                                verdict, findings),
            "applicability": verdict["applicability"],
            "historical_criteria_outcome": result["criteria_outcome"],
            "findings": findings,
            "observations_digest": obs_digest,
            "non_activation": dict(NON_ACTIVATION),
        }
        if len(_canon(out).encode("utf-8")) > MAX_RESULT_BYTES:
            _refuse("BOUND_RESULT")
        return out
    except Refusal as r:
        return {
            "contract": APP_CONTRACT,
            "applicability_evaluator": APP_VERSION,
            "evaluation_status": "refused",
            "applicability": "uncertain",
            "findings": [{"dimension": "structure", "code": r.reason}],
            "non_activation": dict(NON_ACTIVATION),
        }


__all__ = ["APP_VERSION", "APP_CONTRACT", "MAX_SNAPSHOT_GROUPS",
           "assess_applicability"]
