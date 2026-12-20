"""ECG authorization specification validation (ecg-spec/v1).

Isolated synthetic execution-custody-guard primitives. Strict bounded
validation, deterministic canonical encoding and authorization-content
digest binding. No application-domain imports. Caller-supplied source
identity assertions are validated for form only; they are not independent
source observations and no authenticated owner provenance is claimed.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re

SCHEMA_VERSION = "ecg-spec/v1"
SCHEMA_VERSION_V2 = "ecg-spec/v2"
_SCHEMA_VERSIONS = {SCHEMA_VERSION, SCHEMA_VERSION_V2}

# Absolute architectural ceilings (DEC-REHP-75). Ceilings, not defaults;
# each authorization must carry explicit limits within these bounds.
CEILINGS = {
    "spec_size_bytes": 65536,
    "components_aggregate_bytes": 4096,
    "argv_count": 256,
    "arg_bytes": 8192,
    "env_entries": 256,
    "env_value_bytes": 8192,
    "metadata_depth": 16,
    "metadata_nodes": 4096,
    "exec_budget": 100,
    "exec_timeout_seconds": 5400,
    "lock_timeout_seconds": 300,
    "stdout_bytes": 10485760,
    "stderr_bytes": 10485760,
    "total_evidence_bytes": 104857600,
    "dir_entries": 10000,
    "cleanup_seconds": 60,
}

# Additional aggregate bounds (Windows CreateProcess limits).
MAX_COMMAND_LINE_CHARS = 32767
MAX_ENV_BLOCK_CHARS = 32767

_LIMIT_KEYS = (
    "exec_timeout_seconds",
    "lock_timeout_seconds",
    "stdout_bytes",
    "stderr_bytes",
    "total_evidence_bytes",
    "dir_entries",
    "cleanup_seconds",
)

REQUIRED_FIELDS = frozenset(
    {
        "schema",
        "authorization_id",
        "evidence_root",
        "executable",
        "argv",
        "cwd",
        "exec_id",
    }
)

OPTIONAL_FIELDS = frozenset(
    {
        "authorization_digest",
        "checkpoint_commit",
        "candidate",
        "interpreter",
        "env",
        "budget",
        "timeout_seconds",
        "limits",
        "sensitivity",
        "recovery",
        "metadata",
        # ecg-spec/v2 additive fields (valid only under schema v2)
        "lineage",
        "expiry",
        "operation_class",
        "nested",
        "nested_allowance",
        "input_profile",
        "stop_trigger",
        "components",
    }
)

_V2_ONLY_FIELDS = frozenset(
    {
        "lineage",
        "expiry",
        "operation_class",
        "nested",
        "nested_allowance",
        "input_profile",
        "stop_trigger",
        "components",
    }
)

_ALL_FIELDS = REQUIRED_FIELDS | OPTIONAL_FIELDS
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")


class SpecRejected(ValueError):
    """Raised when an authorization specification is malformed, ambiguous,
    oversized or unsupported."""


def _reject(msg: str) -> None:
    raise SpecRejected(msg)


def _is_str(v) -> bool:
    return isinstance(v, str)


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _check_number(v, name: str) -> None:
    if isinstance(v, bool):
        _reject(f"{name}: bool not permitted")
    if isinstance(v, int):
        return
    if isinstance(v, float):
        if not math.isfinite(v):
            _reject(f"{name}: non-finite value")
        return
    _reject(f"{name}: not a number")


def _count_metadata_nodes(v, depth: int, budget: list) -> None:
    if depth > CEILINGS["metadata_depth"]:
        _reject("metadata: depth bound exceeded")
    budget[0] += 1
    if budget[0] > CEILINGS["metadata_nodes"]:
        _reject("metadata: node bound exceeded")
    if isinstance(v, dict):
        for k, x in v.items():
            if not _is_str(k):
                _reject("metadata: non-string key")
            _count_metadata_nodes(x, depth + 1, budget)
    elif isinstance(v, (list, tuple)):
        for x in v:
            _count_metadata_nodes(x, depth + 1, budget)
    elif isinstance(v, (int, float)) and not isinstance(v, bool):
        _check_number(v, "metadata")
    elif not (v is None or isinstance(v, (bool, str))):
        _reject("metadata: unsupported node type")


def _check_abs_path(v, name: str) -> str:
    if not _is_str(v) or not v:
        _reject(f"{name}: must be a non-empty string")
    if v.startswith("\\\\") or v.startswith("//"):
        _reject(f"{name}: UNC/network paths unsupported")
    if not os.path.isabs(v):
        _reject(f"{name}: must be absolute")
    return v


def canonical_encode(spec: dict) -> bytes:
    """Deterministic canonical encoding: sorted keys, compact separators,
    ASCII-safe. Rejects non-serializable content."""
    try:
        return json.dumps(
            spec, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("ascii")
    except (TypeError, ValueError) as e:
        _reject(f"spec: not canonically serializable ({e})")


# Fields excluded from the authorization-content digest: the digest field
# itself (self-exclusion) and exec_id (the per-execution identity — the
# authorization governs up to `budget` executions, each recorded under a
# unique exec_id in its own reservation; the namespace binds the
# authorization, not any single execution).
_DIGEST_EXCLUDED = frozenset({"authorization_digest", "exec_id"})


def content_digest(spec: dict) -> str:
    """SHA-256 of canonical encoding with authorization_digest and exec_id
    self-excluded from the hashed content."""
    payload = {k: v for k, v in spec.items() if k not in _DIGEST_EXCLUDED}
    return hashlib.sha256(canonical_encode(payload)).hexdigest()


def validate_authorization(spec) -> dict:
    """Strictly validate an authorization spec. Returns a normalized dict:
    {"spec": <normalized>, "digest": <sha256 hex>}."""
    if not isinstance(spec, dict):
        _reject("spec: not an object")
    unknown = set(spec) - _ALL_FIELDS
    if unknown:
        _reject(f"spec: unknown fields {sorted(unknown)}")
    missing = REQUIRED_FIELDS - set(spec)
    if missing:
        _reject(f"spec: missing required fields {sorted(missing)}")
    if len(canonical_encode(spec)) > CEILINGS["spec_size_bytes"]:
        _reject("spec: size bound exceeded")
    if spec["schema"] not in _SCHEMA_VERSIONS:
        _reject(f"schema: unsupported version {spec['schema']!r}")
    if spec["schema"] == SCHEMA_VERSION and (set(spec) & _V2_ONLY_FIELDS):
        _reject("spec: v2 fields under ecg-spec/v1 schema")

    out = dict(spec)

    # Identity fields
    for name in ("authorization_id", "exec_id"):
        v = spec[name]
        if not _is_str(v) or not _ID_RE.match(v):
            _reject(f"{name}: invalid identity")

    # Content digest binding
    declared = spec.get("authorization_digest")
    if declared is not None:
        if not _is_str(declared) or not _HEX64_RE.match(declared):
            _reject("authorization_digest: malformed")
        if declared != content_digest(spec):
            _reject("authorization_digest: content mismatch")
    out["authorization_digest"] = content_digest(spec)

    # Paths
    out["evidence_root"] = _check_abs_path(spec["evidence_root"], "evidence_root")
    out["executable"] = _check_abs_path(spec["executable"], "executable")
    out["cwd"] = _check_abs_path(spec["cwd"], "cwd")

    # Argument vector
    argv = spec["argv"]
    if not isinstance(argv, list) or not argv:
        _reject("argv: must be a non-empty list")
    if len(argv) > CEILINGS["argv_count"]:
        _reject("argv: count bound exceeded")
    total_chars = len(spec["executable"]) + 1
    for a in argv:
        if not _is_str(a):
            _reject("argv: non-string argument")
        if len(a.encode("utf-8")) > CEILINGS["arg_bytes"]:
            _reject("argv: argument size bound exceeded")
        total_chars += len(a) + 1
    if total_chars > MAX_COMMAND_LINE_CHARS:
        _reject("argv: aggregate command-line bound exceeded")

    # Environment scope (allowlist only; ambient env never inherited implicitly)
    env = spec.get("env", {})
    if not isinstance(env, dict):
        _reject("env: must be an object")
    if len(env) > CEILINGS["env_entries"]:
        _reject("env: entry bound exceeded")
    env_chars = 0
    for k, v in env.items():
        if not _is_str(k) or not k or not _is_str(v):
            _reject("env: keys/values must be strings")
        if len(v.encode("utf-8")) > CEILINGS["env_value_bytes"]:
            _reject("env: value size bound exceeded")
        env_chars += len(k) + len(v) + 2
    if env_chars > MAX_ENV_BLOCK_CHARS:
        _reject("env: aggregate environment-block bound exceeded")
    out["env"] = dict(env)

    # Budget / timeout (explicit per-authorization values within ceilings)
    budget = spec.get("budget", 1)
    if not _is_int(budget) or not 1 <= budget <= CEILINGS["exec_budget"]:
        _reject("budget: out of bounds")
    out["budget"] = budget
    timeout = spec.get("timeout_seconds", 60)
    if not _is_int(timeout) or not 1 <= timeout <= CEILINGS["exec_timeout_seconds"]:
        _reject("timeout_seconds: out of bounds")
    out["timeout_seconds"] = timeout

    # Optional limits (must sit within ceilings)
    limits = spec.get("limits", {})
    if not isinstance(limits, dict):
        _reject("limits: must be an object")
    bad = set(limits) - set(_LIMIT_KEYS)
    if bad:
        _reject(f"limits: unsupported keys {sorted(bad)}")
    for k, v in limits.items():
        if not _is_int(v) or not 0 < v <= CEILINGS[k]:
            _reject(f"limits.{k}: out of bounds")
    out["limits"] = dict(limits)

    # Optional interpreter / checkpoint / candidate association
    if "interpreter" in spec and spec["interpreter"] is not None:
        out["interpreter"] = _check_abs_path(spec["interpreter"], "interpreter")
    if "checkpoint_commit" in spec and spec["checkpoint_commit"] is not None:
        if not _is_str(spec["checkpoint_commit"]) or not _HEX40_RE.match(
            spec["checkpoint_commit"]
        ):
            _reject("checkpoint_commit: malformed")
    cand = spec.get("candidate")
    if cand is not None:
        if not isinstance(cand, dict):
            _reject("candidate: must be an object")
        allowed = {"commit", "parent", "tree", "repo"}
        if set(cand) - allowed:
            _reject("candidate: unknown fields")
        for k in ("commit", "parent", "tree"):
            if k in cand and (
                not _is_str(cand[k]) or not _HEX40_RE.match(cand[k])
            ):
                _reject(f"candidate.{k}: malformed")
        if "repo" in cand:
            _check_abs_path(cand["repo"], "candidate.repo")
        out["candidate"] = dict(cand)

    # Sensitivity policy
    sens = spec.get("sensitivity", {})
    if not isinstance(sens, dict):
        _reject("sensitivity: must be an object")
    if set(sens) - {
        "sensitive_args",
        "restricted_output",
        "allowed_env",
    }:
        _reject("sensitivity: unknown fields")
    if "allowed_env" in sens:
        ae = sens["allowed_env"]
        if not isinstance(ae, list) or not all(_is_str(x) for x in ae):
            _reject("sensitivity.allowed_env: must be a list of strings")
        if set(env) - set(ae):
            _reject("sensitivity.allowed_env: does not cover supplied env")
    out["sensitivity"] = dict(sens)

    # Recovery restrictions
    rec = spec.get("recovery", {})
    if not isinstance(rec, dict):
        _reject("recovery: must be an object")
    if set(rec) - {
        "allow_recovery",
        "recovery_authorization",
        "recovery_capability",
    }:
        _reject("recovery: unknown fields")
    rc = rec.get("recovery_capability")
    if rc is not None and (not _is_str(rc) or not _ID_RE.match(rc)):
        _reject("recovery.recovery_capability: invalid identity")
    out["recovery"] = dict(rec)

    # Free-form metadata, bounded
    meta = spec.get("metadata", {})
    if meta is not None:
        _count_metadata_nodes(meta, 0, [0])
        out["metadata"] = meta

    # ecg-spec/v2 fields (validated only when present; all optional)
    lineage = spec.get("lineage")
    if lineage is not None:
        if not isinstance(lineage, dict):
            _reject("lineage: must be an object")
        if set(lineage) - {"root_id", "parent_auth_id", "parent_digest"}:
            _reject("lineage: unknown fields")
        if not _is_str(lineage.get("root_id")) or not _ID_RE.match(
            lineage["root_id"]
        ):
            _reject("lineage.root_id: invalid identity")
        if "parent_auth_id" in lineage and (
            not _is_str(lineage["parent_auth_id"])
            or not _ID_RE.match(lineage["parent_auth_id"])
        ):
            _reject("lineage.parent_auth_id: invalid identity")
        if "parent_digest" in lineage and (
            not _is_str(lineage["parent_digest"])
            or not _HEX64_RE.match(lineage["parent_digest"])
        ):
            _reject("lineage.parent_digest: malformed")
        out["lineage"] = dict(lineage)

    expiry = spec.get("expiry")
    if expiry is not None:
        if not isinstance(expiry, dict):
            _reject("expiry: must be an object")
        if set(expiry) - {"not_valid_after", "uncertainty_seconds"}:
            _reject("expiry: unknown fields")
        nva = expiry.get("not_valid_after")
        _check_number(nva, "expiry.not_valid_after")
        unc = expiry.get("uncertainty_seconds", 0)
        if not _is_int(unc) or not 0 <= unc <= 3600:
            _reject("expiry.uncertainty_seconds: out of bounds")
        out["expiry"] = dict(expiry)

    op_class = spec.get("operation_class", "execution")
    if op_class not in ("execution", "preparation", "recovery"):
        _reject("operation_class: unsupported value")
    out["operation_class"] = op_class

    nested = spec.get("nested")
    if nested is not None:
        if not isinstance(nested, dict):
            _reject("nested: must be an object")
        if set(nested) - {
            "parent_exec_id",
            "parent_ns_id",
            "carved_budget",
        }:
            _reject("nested: unknown fields")
        if not _is_str(nested.get("parent_exec_id")) or not _ID_RE.match(
            nested["parent_exec_id"]
        ):
            _reject("nested.parent_exec_id: invalid identity")
        if "parent_ns_id" in nested and (
            not _is_str(nested["parent_ns_id"])
            or not nested["parent_ns_id"].startswith("ns-")
        ):
            _reject("nested.parent_ns_id: malformed")
        cb = nested.get("carved_budget")
        if not _is_int(cb) or not 1 <= cb <= CEILINGS["exec_budget"]:
            _reject("nested.carved_budget: out of bounds")
        out["nested"] = dict(nested)

    nallow = spec.get("nested_allowance")
    if nallow is not None:
        if not _is_int(nallow) or not 0 <= nallow <= CEILINGS["exec_budget"]:
            _reject("nested_allowance: out of bounds")
        out["nested_allowance"] = nallow

    profile = spec.get("input_profile")
    if profile is not None:
        from . import input_profile as _ip

        out["input_profile"] = _ip.validate_profile(profile)

    trig = spec.get("stop_trigger")
    if trig is not None:
        if not isinstance(trig, dict):
            _reject("stop_trigger: must be an object")
        if set(trig) - {"on", "scope", "reason"}:
            _reject("stop_trigger: unknown fields")
        on = trig.get("on")
        if not isinstance(on, list) or not on or not all(
            x in ("nonzero_exit", "timeout", "launch_failed") for x in on
        ):
            _reject("stop_trigger.on: invalid trigger list")
        scope = trig.get("scope", "lineage")
        if scope != "lineage" and not scope.startswith("namespace:"):
            _reject("stop_trigger.scope: invalid")
        out["stop_trigger"] = dict(trig)

    comps = spec.get("components")
    if comps is not None:
        if not isinstance(comps, list) or len(comps) > 16:
            _reject("components: must be a bounded list")
        seen_ids = set()
        norm = []
        for comp in comps:
            if not isinstance(comp, dict):
                _reject("components: entries must be objects")
            if set(comp) - {
                "component_id",
                "role",
                "authority",
                "operation_class",
            }:
                _reject("components: unknown fields")
            cid = comp.get("component_id")
            if not _is_str(cid) or not _ID_RE.match(cid):
                _reject("components.component_id: invalid identity")
            if cid in seen_ids:
                _reject("components: duplicate component_id")
            seen_ids.add(cid)
            if comp.get("role") not in (
                "reporting",
                "authorized-component",
            ):
                _reject("components.role: unsupported value")
            auth = comp.get("authority")
            if comp["role"] == "authorized-component":
                if not isinstance(auth, dict) or not all(
                    _is_str(auth.get(k)) and _HEX64_RE.match(auth[k])
                    for k in ("authorization_digest",)
                ) or not _is_str(auth.get("authorization_id")):
                    _reject("components.authority: incomplete authority")
            elif auth is not None and not isinstance(auth, dict):
                _reject("components.authority: malformed")
            oc = comp.get("operation_class", "reporting")
            if oc not in ("reporting", "execution", "preparation"):
                _reject("components.operation_class: unsupported value")
            norm.append(dict(comp))
        out["components"] = norm
        # ECG-R14-amend: canonical aggregate of the normalized components
        # declaration must not exceed the bounded mandatory-headroom
        # precondition. Encoded bytes are measured, never character
        # count; refusal occurs before reservation, launch or any
        # execution-associated evidence side effect.
        if (
            len(canonical_encode(norm))
            > CEILINGS["components_aggregate_bytes"]
        ):
            _reject("components: canonical aggregate exceeds 4096 bytes")

    return {"spec": out, "digest": out["authorization_digest"]}
