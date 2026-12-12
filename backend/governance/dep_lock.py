"""dep-lock/v1 — prospective dependency-lock contract, drift verification and
packaging consistency control (REHP-2, stage OD83-A foundation).

A dep-lock record is the *prospective* contract: the owner-accepted expected
resolved dependency set for one applicable interpreter/platform identity
(env_key), with declaration, resolver and per-entry provenance metadata. It
is distinct from the *observed* resolved-inventory/v1 that REHP-1D measures:
the lock is what SHOULD be resolved; the inventory is what WAS resolved.
Drift verification compares the two without ever regenerating either side.

Authority separation is preserved: entry names/versions do not establish
package-file integrity, artifact provenance or supply-chain attestation. An
entry whose artifact identity is not verified is never reported as verified.
Missing, malformed, unknown, cancelled or incomplete mandatory evidence never
produces a passing verdict. This module executes no resolver, performs no
network resolution and installs nothing.
"""

from __future__ import annotations

import re

from . import environment as E
from . import evidence_schema as S

LOCK_SCHEMA = "dep-lock/v1"
PIN_REGISTRY_SCHEMA = "dep-pin-registry/v1"
SMOKE_SCHEMA = "dep-smoke/v1"
DRIFT_SCHEMA = "dep-drift/v1"

MAX_LOCK_ENTRIES = 4096
MAX_NAME_LEN = 200
MAX_VERSION_LEN = 200
MAX_BOUNDED_FIELD = 512

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_HEX40 = re.compile(r"^[0-9a-f]{40}$")
_ENV_KEY = re.compile(r"^(local|ci)-[a-z0-9]+-py[0-9]+\.[0-9]+$")

ROLES = ("direct", "transitive")
INTEGRITY_STATES = ("verified", "declared", "unavailable", "mismatch", "not_applicable")
INSTALL_MODES = ("standard", "editable")
DRIFT_CLASSES = (
    "missing", "unexpected", "version_mismatch", "source_mismatch",
    "artifact_mismatch", "applicability_mismatch", "duplicate_conflict",
    "incomplete_evidence", "unknown_identity", "declared_difference",
    "pin_contradiction", "resolver_mismatch", "unauthorized_regeneration",
    "collision",
)
VERDICTS = ("pass", "fail", "inconclusive")

LOCK_LIMITATIONS = (
    (
        "Entry names and versions do not establish package-file integrity, "
        "artifact provenance or supply-chain attestation; a lock entry whose "
        "artifact identity is not verified is never reported as verified."
    ),
    (
        "A dep-lock record is the prospective expected resolution; the "
        "resolved-inventory of any environment remains separately observed."
    ),
    (
        "Lock applicability is bound to an env_key interpreter/platform "
        "identity; applying a lock to a different env_key is a mismatch, "
        "never a compatible substitution."
    ),
    (
        "Packaging environment inventory is not frozen executable inventory, "
        "an SBOM or build reproducibility proof."
    ),
)


class DepLockError(Exception):
    """Invalid dep-lock input; refuse rather than degrade."""


def _is_str(v) -> bool:
    return isinstance(v, str)


def _bounded(v, hi=MAX_BOUNDED_FIELD) -> bool:
    return isinstance(v, str) and 1 <= len(v) <= hi


def _bounded_opt(v, hi=MAX_BOUNDED_FIELD) -> bool:
    return v is None or _bounded(v, hi)


def _env_key_valid(v) -> bool:
    return isinstance(v, str) and bool(_ENV_KEY.match(v))


def _hex64_or_none(v) -> bool:
    return v is None or (isinstance(v, str) and bool(_HEX64.match(v)))


def _hex40_or_none(v) -> bool:
    return v is None or (isinstance(v, str) and bool(_HEX40.match(v)))


def normalize_name(name) -> str:
    return E.normalize_distribution_name(name)


def _entry(name, version, role, markers, applies_to, source, integrity,
           install_mode) -> dict:
    if not isinstance(name, str) or not name:
        raise DepLockError("lock entry missing name")
    if not isinstance(version, str) or not version:
        raise DepLockError(f"lock entry {name!r} missing version")
    if role not in ROLES:
        raise DepLockError(f"lock entry {name!r} invalid role {role!r}")
    if integrity not in INTEGRITY_STATES:
        raise DepLockError(f"lock entry {name!r} invalid integrity {integrity!r}")
    if install_mode not in INSTALL_MODES:
        raise DepLockError(f"lock entry {name!r} invalid install_mode {install_mode!r}")
    if markers is not None and not _bounded(markers):
        raise DepLockError(f"lock entry {name!r} invalid markers")
    if applies_to is None:
        applies_to = ["*"]
    if not isinstance(applies_to, list) or not applies_to or not all(
        _bounded(a) for a in applies_to
    ):
        raise DepLockError(f"lock entry {name!r} invalid applies_to")
    if source is None:
        source = {"index": None, "artifact_sha256": None}
    if not isinstance(source, dict) or set(source.keys()) != {"index", "artifact_sha256"}:
        raise DepLockError(f"lock entry {name!r} malformed source")
    if not _bounded_opt(source["index"]) or not _hex64_or_none(source["artifact_sha256"]):
        raise DepLockError(f"lock entry {name!r} invalid source fields")
    if integrity == "verified" and source["artifact_sha256"] is None:
        raise DepLockError(
            f"lock entry {name!r} claims verified integrity without artifact identity"
        )
    if integrity == "unavailable" and source["artifact_sha256"] is not None:
        raise DepLockError(
            f"lock entry {name!r} carries artifact identity under unavailable integrity"
        )
    return {
        "name": normalize_name(name),
        "version": version,
        "role": role,
        "markers": markers,
        "applies_to": sorted(applies_to),
        "source": dict(source),
        "integrity": integrity,
        "install_mode": install_mode,
    }


def make_entry(name, version, *, role="transitive", markers=None, applies_to=None,
               source=None, integrity="declared", install_mode="standard") -> dict:
    """Build one lock entry. Refuses verified-integrity claims without an
    artifact identity and artifact identities under unavailable integrity."""
    return _entry(name, version, role, markers, applies_to, source, integrity,
                  install_mode)


def _entry_sort_key(e):
    return (e["name"], e["version"], e["role"], e["install_mode"])


def build_lock(
    entries,
    *,
    lock_id,
    env_key,
    declaration,
    resolver,
    provenance,
) -> dict:
    """Assemble a dep-lock/v1 record. ``entries`` are make_entry() outputs;
    ``declaration`` {path, sha256-or-None}; ``resolver`` {name, version};
    ``provenance`` {class: accepted_provider_inventory|local_observed|
    owner_approved_selection, evidence_ref, authority_ref}."""
    if not isinstance(entries, list) or not entries:
        raise DepLockError("lock requires a nonempty entry list")
    if len(entries) > MAX_LOCK_ENTRIES:
        raise DepLockError("lock exceeds bounded entry count")
    norm = [_entry(e["name"], e["version"], e["role"], e["markers"],
                   e["applies_to"], e["source"], e["integrity"], e["install_mode"])
            for e in entries]
    by_name = {}
    for e in norm:
        by_name.setdefault(e["name"], set()).add(e["version"])
    conflicting = sorted(n for n, vs in by_name.items() if len(vs) > 1)
    if conflicting:
        raise DepLockError(f"conflicting lock entries: {conflicting}")
    norm.sort(key=_entry_sort_key)
    record = {
        "schema": LOCK_SCHEMA,
        "lock_id": lock_id,
        "applicability": {"env_key": env_key},
        "declaration": declaration,
        "resolver": resolver,
        "provenance": provenance,
        "entries": norm,
        "limitations": list(LOCK_LIMITATIONS),
    }
    record["lock_sha256"] = lock_digest(record)
    return validate_lock(record)


def _digest_scope(record) -> dict:
    return {k: v for k, v in record.items() if k != "lock_sha256"}


def lock_digest(record) -> str:
    """Deterministic lock digest over the record minus the digest field."""
    return S.sha256_bytes(S.canonical_json_bytes(_digest_scope(record)))


def lock_bytes(record) -> bytes:
    return S.canonical_json_bytes(record) + b"\n"


def validate_lock(record) -> dict:
    """Strict dep-lock/v1 validation: allowlist fields, supported schema,
    bounded fields, no conflicting or malformed entries, consistent
    applicability and digest. Raises DepLockError."""
    if not isinstance(record, dict):
        raise DepLockError("lock is not an object")
    allowed = {
        "schema", "lock_id", "applicability", "declaration", "resolver",
        "provenance", "entries", "limitations", "lock_sha256",
    }
    if set(record.keys()) != allowed:
        raise DepLockError("lock fields do not match schema allowlist")
    if record["schema"] != LOCK_SCHEMA:
        raise DepLockError("unrecognized or unsupported lock schema")
    if not _bounded(record["lock_id"], MAX_NAME_LEN):
        raise DepLockError("invalid lock_id")
    app = record["applicability"]
    if not isinstance(app, dict) or set(app.keys()) != {"env_key"}:
        raise DepLockError("malformed applicability")
    if not _env_key_valid(app["env_key"]):
        raise DepLockError("invalid applicability env_key")
    decl = record["declaration"]
    if not isinstance(decl, dict) or set(decl.keys()) != {"path", "sha256"}:
        raise DepLockError("malformed declaration identity")
    if not _bounded(decl["path"]) or not _hex64_or_none(decl["sha256"]):
        raise DepLockError("invalid declaration identity fields")
    res = record["resolver"]
    if not isinstance(res, dict) or set(res.keys()) != {"name", "version"}:
        raise DepLockError("malformed resolver identity")
    if not _bounded(res["name"], 64) or not _bounded_opt(res["version"], 64):
        raise DepLockError("invalid resolver identity fields")
    prov = record["provenance"]
    if not isinstance(prov, dict) or set(prov.keys()) != {
        "class", "evidence_ref", "authority_ref"
    }:
        raise DepLockError("malformed provenance")
    if prov["class"] not in (
        "accepted_provider_inventory", "local_observed", "owner_approved_selection"
    ):
        raise DepLockError("invalid provenance class")
    if not _bounded_opt(prov["evidence_ref"]) or not _bounded_opt(prov["authority_ref"]):
        raise DepLockError("invalid provenance references")
    entries = record["entries"]
    if not isinstance(entries, list) or not entries or len(entries) > MAX_LOCK_ENTRIES:
        raise DepLockError("invalid lock entry list")
    if entries != sorted(entries, key=_entry_sort_key):
        raise DepLockError("lock entries not in canonical order")
    names = {}
    for e in entries:
        if not isinstance(e, dict) or set(e.keys()) != {
            "name", "version", "role", "markers", "applies_to",
            "source", "integrity", "install_mode",
        }:
            raise DepLockError("malformed lock entry")
        _entry(e["name"], e["version"], e["role"], e["markers"], e["applies_to"],
               e["source"], e["integrity"], e["install_mode"])
        if e["name"] != normalize_name(e["name"]):
            raise DepLockError("entry name not normalized")
        names.setdefault(e["name"], set()).add(e["version"])
    if any(len(vs) > 1 for vs in names.values()):
        raise DepLockError("conflicting lock entries")
    if not isinstance(record["limitations"], list) or not all(
        _bounded(x) for x in record["limitations"]
    ):
        raise DepLockError("malformed limitations")
    if not isinstance(record["lock_sha256"], str) or not _HEX64.match(record["lock_sha256"]):
        raise DepLockError("invalid lock digest")
    if record["lock_sha256"] != lock_digest(record):
        raise DepLockError("lock digest mismatch")
    return record


def _applies(entry, env_key) -> bool:
    return "*" in entry["applies_to"] or env_key in entry["applies_to"]


def installer_lines(lock, *, env_key=None) -> list:
    """Deterministic installer representation: canonical constraint lines
    (``name==version`` with PEP-508 marker comment and ``--hash=sha256:``
    when verified integrity carries an artifact identity), sorted by name.
    Applicability filtered to the supplied env_key (or the lock's own).
    Incomplete mandatory metadata refuses rather than emitting a partial
    representation."""
    validate_lock(lock)
    key = env_key or lock["applicability"]["env_key"]
    lines = []
    for e in lock["entries"]:
        if not _applies(e, key):
            continue
        line = f"{e['name']}=={e['version']}"
        if e["markers"]:
            line += f" ; {e['markers']}"
        if e["integrity"] == "verified" and e["source"]["artifact_sha256"]:
            line += f" --hash=sha256:{e['source']['artifact_sha256']}"
        lines.append(line)
    return lines


def _drift(code, name, detail, *, lock_version=None, observed_version=None) -> dict:
    d = {"class": code, "name": name, "detail": detail}
    if lock_version is not None:
        d["lock_version"] = lock_version
    if observed_version is not None:
        d["observed_version"] = observed_version
    return d


def evaluate_drift(lock, observed_entries, *, env_key=None,
                   resolver=None, cancelled=False) -> dict:
    """Expected-vs-observed drift verification: lock entries vs
    resolved-inventory/v1 entries (REHP-1D shape). Returns dep-drift/v1
    verdict record. No failed, unknown, cancelled or incomplete mandatory
    condition produces PASS; identical-version editable-install duplicates
    are legitimate only when the lock entry declares install_mode editable."""
    validate_lock(lock)
    key = env_key or lock["applicability"]["env_key"]
    drift = []
    if cancelled:
        drift.append(_drift("incomplete_evidence", "*", "observation cancelled"))
    if resolver is not None:
        if not isinstance(resolver, dict) or set(resolver.keys()) != {"name", "version"}:
            raise DepLockError("malformed resolver observation")
        if resolver["name"] != lock["resolver"]["name"] or (
            resolver["version"] is not None
            and lock["resolver"]["version"] is not None
            and resolver["version"] != lock["resolver"]["version"]
        ):
            drift.append(_drift(
                "resolver_mismatch", "*",
                f"resolver {resolver.get('name')!r} {resolver.get('version')!r} "
                f"vs lock {lock['resolver']['name']!r} {lock['resolver']['version']!r}",
            ))
    if key != lock["applicability"]["env_key"]:
        drift.append(_drift(
            "applicability_mismatch", "*",
            f"lock bound to {lock['applicability']['env_key']} but evaluated "
            f"under {key}",
        ))
    no_evidence = observed_entries is None or cancelled
    if observed_entries is None:
        drift.append(_drift("incomplete_evidence", "*", "no observed inventory"))
        observed_entries = []
    if not isinstance(observed_entries, list):
        raise DepLockError("observed entries must be a resolved-inventory list")
    obs = {}
    obs_bad = []
    for e in observed_entries:
        if not isinstance(e, dict) or "name" not in e or "version" not in e:
            obs_bad.append(e)
            continue
        if e.get("status") not in (None, "ok"):
            obs_bad.append(e)
            continue
        obs.setdefault(e["name"], []).append(e["version"])
    for _ in obs_bad:
        drift.append(_drift("unknown_identity", "*",
                            "observed entry with unusable identity"))
    expected = {}
    for e in lock["entries"]:
        if not _applies(e, key):
            continue
        expected[e["name"]] = e
    if no_evidence:
        unknown = [d for d in drift if d["class"] in (
            "incomplete_evidence", "unknown_identity",
        )]
        return {
            "schema": DRIFT_SCHEMA,
            "verdict": "inconclusive",
            "env_key": key,
            "lock_sha256": lock["lock_sha256"],
            "drift": drift,
            "counts": {"expected": len(expected), "observed": 0,
                       "failures": 0, "inconclusive": len(unknown)},
        }
    for name, e in sorted(expected.items()):
        versions = obs.get(name)
        if versions is None:
            drift.append(_drift("missing", name, "expected by lock, absent in observation",
                                lock_version=e["version"]))
        elif e["version"] not in versions:
            drift.append(_drift("version_mismatch", name,
                                "observed version differs from lock",
                                lock_version=e["version"],
                                observed_version=min(versions)))
        else:
            distinct = set(versions)
            if len(distinct) > 1:
                drift.append(_drift("duplicate_conflict", name,
                                    "conflicting observed versions",
                                    lock_version=e["version"],
                                    observed_version=sorted(distinct)))
            elif len(versions) > 1 and e["install_mode"] != "editable":
                drift.append(_drift("duplicate_conflict", name,
                                    "undeclared identical duplicate",
                                    lock_version=e["version"]))
            if e["integrity"] == "mismatch":
                drift.append(_drift("artifact_mismatch", name,
                                    "lock entry artifact integrity is mismatched",
                                    lock_version=e["version"]))
        if e["integrity"] == "verified" and not e["source"]["artifact_sha256"]:
            drift.append(_drift("incomplete_evidence", name,
                                "verified claim without artifact identity"))
    for name in sorted(set(obs) - set(expected)):
        drift.append(_drift("unexpected", name,
                            "present in observation, absent from lock",
                            observed_version=min(obs[name])))
    failed = [d for d in drift if d["class"] in (
        "missing", "unexpected", "version_mismatch", "source_mismatch",
        "artifact_mismatch", "applicability_mismatch", "duplicate_conflict",
        "pin_contradiction", "resolver_mismatch", "unauthorized_regeneration",
    )]
    unknown = [d for d in drift if d["class"] in (
        "incomplete_evidence", "unknown_identity",
    )]
    if failed:
        verdict = "fail"
    elif unknown or cancelled:
        verdict = "inconclusive"
    else:
        verdict = "pass"
    return {
        "schema": DRIFT_SCHEMA,
        "verdict": verdict,
        "env_key": key,
        "lock_sha256": lock["lock_sha256"],
        "drift": drift,
        "counts": {
            "expected": len(expected),
            "observed": sum(len(v) for v in obs.values()),
            "failures": len(failed),
            "inconclusive": len(unknown),
        },
    }


def compare_packaging(ci_entries, pkg_entries, *, declared_ci_only=None,
                      declared_pkg_only=None) -> dict:
    """Packaging==CI equivalence per ratified interpretation: shared
    dependency identities and versions must match; every exclusion and
    addition must be declared. ``declared_ci_only`` names expected to exist
    only on CI (e.g. pytest/ruff); ``declared_pkg_only`` names expected only
    on packaging (e.g. pyinstaller). Undeclared differences fail closed."""
    declared_ci_only = set(declared_ci_only or [])
    declared_pkg_only = set(declared_pkg_only or [])
    cmp_ = E.compare_inventories(ci_entries, pkg_entries)
    problems = []
    for e in cmp_["removed"]:
        if e["name"] in declared_ci_only:
            continue
        problems.append({"class": "missing", "name": e["name"],
                         "version": e["version"],
                         "detail": "present in CI inventory, absent on packaging surface, undeclared"})
    for e in cmp_["added"]:
        if e["name"] in declared_pkg_only:
            continue
        problems.append({"class": "unexpected", "name": e["name"],
                         "version": e["version"],
                         "detail": "present on packaging surface, absent from CI inventory, undeclared"})
    for c in cmp_["changed_version"]:
        problems.append({"class": "version_mismatch", "name": c["name"],
                         "ci_versions": c["base_versions"],
                         "pkg_versions": c["other_versions"],
                         "detail": "shared dependency version differs across surfaces"})
    ci_names = {e["name"] for e in ci_entries}
    pkg_names = {e["name"] for e in pkg_entries}
    undeclared_ci = sorted(declared_ci_only - (ci_names - pkg_names))
    undeclared_pkg = sorted(declared_pkg_only - (pkg_names - ci_names))
    return {
        "schema": DRIFT_SCHEMA,
        "verdict": "pass" if not problems else "fail",
        "surface": "packaging-vs-ci",
        "problems": problems,
        "declared_but_absent": {
            "ci_only": undeclared_ci, "pkg_only": undeclared_pkg,
        },
        "note": "packaging environment inventory is not frozen executable "
                "inventory, SBOM or build reproducibility proof",
    }


def load_pin_registry(path) -> list:
    """Load and strictly validate dep-pin-registry/v1. Conflicting pin
    requirements refuse (never silently selected)."""
    with open(path, "r", encoding="utf-8") as fh:
        doc = S.strict_json_loads(fh.read())
    if not isinstance(doc, dict) or set(doc.keys()) != {"schema", "pins"}:
        raise DepLockError("malformed pin registry")
    if doc["schema"] != PIN_REGISTRY_SCHEMA:
        raise DepLockError("unrecognized pin registry schema")
    pins = doc["pins"]
    if not isinstance(pins, list):
        raise DepLockError("pin registry pins must be a list")
    out = []
    seen = set()
    for p in pins:
        if not isinstance(p, dict) or set(p.keys()) != {
            "name", "version", "mechanism", "authority", "retirement_condition",
        }:
            raise DepLockError("malformed pin entry")
        if not _bounded(p["name"], MAX_NAME_LEN) or not _bounded(
            p["version"], MAX_VERSION_LEN
        ):
            raise DepLockError("invalid pin identity")
        if not all(_bounded(p[k]) for k in
                   ("mechanism", "authority", "retirement_condition")):
            raise DepLockError("pin missing mechanism/authority/retirement")
        n = normalize_name(p["name"])
        if n in seen:
            raise DepLockError("conflicting pin entries")
        seen.add(n)
        out.append({**p, "name": n})
    return out


def check_pins(lock, pins) -> list:
    """Verify lock entries satisfy pin registry requirements. A pinned name
    must be present at the pinned version and marked direct-or-transitive
    role honestly; contradiction fails closed."""
    validate_lock(lock)
    drift = []
    by_name = {e["name"]: e for e in lock["entries"]}
    for p in pins:
        e = by_name.get(p["name"])
        if e is None:
            drift.append(_drift("pin_contradiction", p["name"],
                                f"pin requires =={p['version']} ({p['mechanism']}); "
                                "absent from lock"))
        elif e["version"] != p["version"]:
            drift.append(_drift("pin_contradiction", p["name"],
                                f"pin requires =={p['version']} ({p['mechanism']}); "
                                f"lock carries {e['version']}",
                                lock_version=e["version"]))
    return drift


def evaluate_smoke(outcome) -> dict:
    """D4 compatibility-smoke contract: evaluates a dep-smoke/v1 outcome
    record {schema, job, executed, import_ok, telemetry_ok, error}. Smoke
    success never implies universal application or runtime compatibility;
    failure, unknown or unexecuted smoke never yields pass."""
    if not isinstance(outcome, dict):
        raise DepLockError("smoke outcome is not an object")
    if outcome.get("schema") != SMOKE_SCHEMA:
        raise DepLockError("unrecognized smoke schema")
    if set(outcome.keys()) != {"schema", "job", "executed", "import_ok",
                               "telemetry_ok", "error"}:
        raise DepLockError("malformed smoke outcome")
    if not _bounded(outcome["job"], 64):
        raise DepLockError("invalid smoke job identity")
    if not isinstance(outcome["executed"], bool):
        raise DepLockError("invalid smoke executed flag")
    if not outcome["executed"]:
        return {"schema": DRIFT_SCHEMA, "verdict": "inconclusive",
                "surface": "compatibility-smoke",
                "detail": "smoke not executed - inconclusive, never a pass"}
    if outcome["error"] is not None and not _bounded(outcome["error"]):
        raise DepLockError("invalid smoke error field")
    ok = bool(outcome["import_ok"] and outcome["telemetry_ok"]
              and outcome["error"] is None)
    return {
        "schema": DRIFT_SCHEMA,
        "verdict": "pass" if ok else "fail",
        "surface": "compatibility-smoke",
        "detail": ("import+telemetry smoke ok"
                   if ok else f"smoke failure: {outcome.get('error')!r}"),
        "limitation": "smoke success does not imply universal application or "
                      "runtime compatibility",
    }


def evaluate_lock_update(existing_bytes, proposed_bytes, *,
                         authority=None) -> dict:
    """Controlled-update contract (D5): a lock may transition only under an
    explicit authority reference. Verification NEVER regenerates the
    existing lock to match unexpected dependencies; an unauthorized or
    colliding transition is reported, not applied."""
    if existing_bytes is None:
        raise DepLockError("existing lock bytes required for update evaluation")
    try:
        existing = validate_lock(S.strict_json_loads(existing_bytes.decode("utf-8")))
        proposed = validate_lock(S.strict_json_loads(proposed_bytes.decode("utf-8")))
    except (UnicodeDecodeError, ValueError) as exc:
        raise DepLockError(f"malformed lock bytes: {exc}")
    if existing_bytes == proposed_bytes:
        return {"schema": DRIFT_SCHEMA, "verdict": "fail",
                "surface": "lock-update",
                "detail": "proposed lock identical to existing - nothing to update",
                "transition": None}
    diff = E.compare_inventories(
        [{"name": e["name"], "version": e["version"], "name_reported": e["name"],
          "status": "ok"} for e in existing["entries"]],
        [{"name": e["name"], "version": e["version"], "name_reported": e["name"],
          "status": "ok"} for e in proposed["entries"]],
    )
    if existing["lock_id"] == proposed["lock_id"]:
        return {"schema": DRIFT_SCHEMA, "verdict": "fail",
                "surface": "lock-update",
                "detail": "proposed lock reuses existing lock_id - collision",
                "transition": None}
    if not _bounded(authority):
        return {"schema": DRIFT_SCHEMA, "verdict": "fail",
                "surface": "lock-update",
                "detail": "no owner authority supplied - unauthorized lock "
                          "regeneration is never performed",
                "transition": None}
    return {
        "schema": DRIFT_SCHEMA,
        "verdict": "pass",
        "surface": "lock-update",
        "authority": authority,
        "transition": {
            "from_lock_sha256": existing["lock_sha256"],
            "to_lock_sha256": proposed["lock_sha256"],
            "added": diff["added"],
            "removed": diff["removed"],
            "changed_version": diff["changed_version"],
        },
    }


def retain_bytes(data: bytes, path: str) -> str:
    """Create-only collision-safe publication (same mechanism as
    environment.retain_bytes): never overwrites an existing artifact."""
    return E.retain_bytes(data, path)
