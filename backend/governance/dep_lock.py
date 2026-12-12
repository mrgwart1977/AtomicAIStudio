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

import hashlib
import os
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
_ENV_KEY = re.compile(r"^(local|ci)-[a-z0-9]+(-[a-z0-9]+)*-py[0-9]+\.[0-9]+$")

ROLES = ("direct", "transitive")
# Integrity states (ratified DEC-REHP2-1B2-OD87): expected digest unavailable /
# declared / actual digest observed / actual verified against expected /
# mismatch. Digest presence alone never establishes verified integrity.
INTEGRITY_STATES = (
    "verified", "declared", "observed", "unavailable", "mismatch",
    "not_applicable",
)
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


_SOURCE_REQUIRED = {"index", "artifact_sha256"}
_SOURCE_OPTIONAL = {"artifact_filename", "observed_sha256"}


def _entry(name, version, role, markers, applies_to, source, integrity,
           install_mode, observation_allowance) -> dict:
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
    if not isinstance(source, dict) or not (
        _SOURCE_REQUIRED <= set(source.keys())
        <= _SOURCE_REQUIRED | _SOURCE_OPTIONAL
    ):
        raise DepLockError(f"lock entry {name!r} malformed source")
    if not _bounded_opt(source["index"]) or not _hex64_or_none(
        source["artifact_sha256"]
    ):
        raise DepLockError(f"lock entry {name!r} invalid source fields")
    if not _hex64_or_none(source.get("observed_sha256")) or not _bounded_opt(
        source.get("artifact_filename")
    ):
        raise DepLockError(f"lock entry {name!r} invalid source fields")
    exp = source["artifact_sha256"]
    obs = source.get("observed_sha256")
    if integrity == "unavailable" and (exp is not None or obs is not None):
        raise DepLockError(
            f"lock entry {name!r} carries artifact identity under unavailable integrity"
        )
    if integrity == "declared" and (exp is None or obs is not None):
        raise DepLockError(
            f"lock entry {name!r} declared integrity requires an expected artifact "
            "digest and no observed digest"
        )
    if integrity == "observed" and obs is None:
        raise DepLockError(
            f"lock entry {name!r} observed integrity requires an actual digest"
        )
    if integrity == "verified" and (exp is None or obs is None or exp != obs):
        raise DepLockError(
            f"lock entry {name!r} verified integrity requires expected and "
            "observed digests that match"
        )
    if integrity == "mismatch" and (exp is None or obs is None or exp == obs):
        raise DepLockError(
            f"lock entry {name!r} mismatch integrity requires expected and "
            "observed digests that differ"
        )
    if observation_allowance is not None and (
        not isinstance(observation_allowance, dict) or set(
            observation_allowance.keys()
        ) != {"identical_duplicates_max"} or not isinstance(
            observation_allowance["identical_duplicates_max"], int
        ) or observation_allowance["identical_duplicates_max"] < 2
    ):
        raise DepLockError(
            f"lock entry {name!r} malformed observation_allowance"
        )
    out = {
        "name": normalize_name(name),
        "version": version,
        "role": role,
        "markers": markers,
        "applies_to": sorted(applies_to),
        "source": dict(source),
        "integrity": integrity,
        "install_mode": install_mode,
    }
    if observation_allowance is not None:
        out["observation_allowance"] = dict(observation_allowance)
    return out


def make_entry(name, version, *, role="transitive", markers=None, applies_to=None,
               source=None, integrity="unavailable", install_mode="standard",
               observation_allowance=None) -> dict:
    """Build one lock entry. Enforces the ratified integrity-state contract:
    verified requires matching expected+observed digests; declared requires an
    expected digest only; observed requires an actual digest; unavailable and
    not_applicable carry no artifact identity. An explicit
    ``observation_allowance`` {identical_duplicates_max: N} is the only way an
    observed identical-duplicate inventory entry is legitimate."""
    return _entry(name, version, role, markers, applies_to, source, integrity,
                  install_mode, observation_allowance)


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
                   e["applies_to"], e["source"], e["integrity"], e["install_mode"],
                   e.get("observation_allowance"))
            for e in entries]
    by_name = {}
    for e in norm:
        by_name.setdefault(e["name"], set()).add(e["version"])
    conflicting = sorted(n for n, vs in by_name.items() if len(vs) > 1)
    if conflicting:
        raise DepLockError(f"conflicting lock entries: {conflicting}")
    identities = [(e["name"], e["version"], e["role"], e["install_mode"])
                  for e in norm]
    if len(identities) != len(set(identities)):
        raise DepLockError("duplicate lock entry identities")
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
        if not isinstance(e, dict) or not {
            "name", "version", "role", "markers", "applies_to",
            "source", "integrity", "install_mode",
        } <= set(e.keys()) or not set(e.keys()) <= {
            "name", "version", "role", "markers", "applies_to",
            "source", "integrity", "install_mode", "observation_allowance",
        }:
            raise DepLockError("malformed lock entry")
        _entry(e["name"], e["version"], e["role"], e["markers"], e["applies_to"],
               e["source"], e["integrity"], e["install_mode"],
               e.get("observation_allowance"))
        if e["name"] != normalize_name(e["name"]):
            raise DepLockError("entry name not normalized")
        names.setdefault(e["name"], set()).add(e["version"])
    if any(len(vs) > 1 for vs in names.values()):
        raise DepLockError("conflicting lock entries")
    identities = [(e["name"], e["version"], e["role"], e["install_mode"])
                  for e in entries]
    if len(identities) != len(set(identities)):
        raise DepLockError("duplicate lock entry identities")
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
                   resolver=None, cancelled=False, declared=None) -> dict:
    """Expected-vs-observed drift verification: lock entries vs
    resolved-inventory/v1 entries (REHP-1D shape). Returns dep-drift/v1
    verdict record. Verdict precedence (ratified): refusal > independently
    established FAIL > INCONCLUSIVE > PASS — an established failure survives
    subsequent cancellation; a cancelled or absent observation never
    manufactures failures. ``declared`` is an optional dep-declared-ambient/v1
    style record {"ambient_exclusions": {env_key: [names]}}; observed names
    matching a declared ambient allowance for the evaluated env_key are
    reported as declared_difference, never as unexpected — they cannot satisfy
    a missing locked dependency. The resolver identity is verified through the
    ``resolver`` observation, so the resolver's own distribution entry is not
    an unexpected lock drift. Identical observed duplicates are legitimate
    only under an explicit entry observation_allowance."""
    validate_lock(lock)
    key = env_key or lock["applicability"]["env_key"]
    ambient = set()
    if declared is not None:
        if not isinstance(declared, dict) or not isinstance(
            declared.get("ambient_exclusions"), dict
        ):
            raise DepLockError("malformed declared-ambient record")
        ambient = {
            normalize_name(n) for n in declared["ambient_exclusions"].get(key, [])
        }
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
    obs_raw = {}
    obs_bad = []
    for e in observed_entries:
        if not isinstance(e, dict) or "name" not in e or "version" not in e:
            obs_bad.append(e)
            continue
        if e.get("status") not in (None, "ok"):
            obs_bad.append(e)
            continue
        obs.setdefault(e["name"], []).append(e["version"])
        obs_raw.setdefault(e["name"], []).append(e)
    for _ in obs_bad:
        drift.append(_drift("unknown_identity", "*",
                            "observed entry with unusable identity"))
    expected = {}
    for e in lock["entries"]:
        if not _applies(e, key):
            continue
        expected[e["name"]] = e
    if not no_evidence:
        for name, e in sorted(expected.items()):
            versions = obs.get(name)
            if versions is None:
                drift.append(_drift(
                    "missing", name, "expected by lock, absent in observation",
                    lock_version=e["version"]))
                continue
            if e["version"] not in versions:
                drift.append(_drift("version_mismatch", name,
                                    "observed version differs from lock",
                                    lock_version=e["version"],
                                    observed_version=min(versions)))
                continue
            distinct = set(versions)
            allowance = (e.get("observation_allowance") or {}).get(
                "identical_duplicates_max", 1)
            if len(distinct) > 1:
                drift.append(_drift("duplicate_conflict", name,
                                    "conflicting observed versions",
                                    lock_version=e["version"],
                                    observed_version=sorted(distinct)))
            elif len(versions) > allowance:
                drift.append(_drift("duplicate_conflict", name,
                                    "undeclared identical duplicate",
                                    lock_version=e["version"]))
            if e["integrity"] == "mismatch":
                drift.append(_drift("artifact_mismatch", name,
                                    "lock entry artifact integrity is mismatched",
                                    lock_version=e["version"]))
            else:
                lock_sha = e["source"]["artifact_sha256"]
                obs_shas = {
                    o.get("artifact_sha256") or o.get("observed_sha256")
                    for o in obs_raw.get(name, [])
                } - {None}
                if lock_sha and obs_shas and lock_sha not in obs_shas:
                    drift.append(_drift(
                        "artifact_mismatch", name,
                        "observed artifact digest conflicts with lock",
                        lock_version=e["version"]))
        for name in sorted(set(obs) - set(expected)):
            if name == normalize_name(lock["resolver"]["name"]):
                continue
            if name in ambient:
                drift.append(_drift(
                    "declared_difference", name,
                    "declared ambient distribution present in observation",
                    observed_version=min(obs[name])))
                continue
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
    declared_n = [d for d in drift if d["class"] == "declared_difference"]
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
            "observed": 0 if no_evidence else sum(len(v) for v in obs.values()),
            "failures": len(failed),
            "inconclusive": len(unknown),
            "declared": len(declared_n),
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


WHEELHOUSE_SCHEMA = "dep-wheelhouse/v1"
AMBIENT_SCHEMA = "dep-declared-ambient/v1"
RUN_SCHEMA = "dep-run/v1"
APPROVED_HOSTS = ("pypi.org", "files.pythonhosted.org")
MAX_ARTIFACT_BYTES = 512 * 1024 * 1024
MAX_WHEELHOUSE_BYTES = 2 * 1024 * 1024 * 1024


def _applicable(lock, env_key=None):
    """Standard-install entries applicable to env_key (or the lock's own)."""
    key = env_key or lock["applicability"]["env_key"]
    return [e for e in lock["entries"]
            if _applies(e, key) and e["install_mode"] == "standard"]


def emit_requirements(lock, *, env_key=None) -> list:
    """Hash-verified installer requirements: one ``name==version
    --hash=sha256:<expected>`` line per applicable standard entry, sorted by
    name. Editable/local-project entries are excluded — the local project is
    installed separately. Any applicable standard entry without an expected
    artifact digest refuses rather than emitting an unverifiable line."""
    validate_lock(lock)
    lines = []
    for e in _applicable(lock, env_key):
        sha = e["source"]["artifact_sha256"]
        if not sha:
            raise DepLockError(
                f"entry {e['name']!r} lacks expected artifact digest - "
                "hash-verified requirements cannot be emitted")
        lines.append(f"{e['name']}=={e['version']} --hash=sha256:{sha}")
    return lines


def wheelhouse_plan(lock, *, env_key=None) -> list:
    """Exact artifact acquisition plan: one {name, version, filename,
    sha256, size_note} record per applicable standard entry. The plan is the
    complete approved wheelhouse content - nothing else may be fetched."""
    validate_lock(lock)
    plan = []
    for e in _applicable(lock, env_key):
        fname = e["source"].get("artifact_filename")
        sha = e["source"]["artifact_sha256"]
        if not fname or not sha:
            raise DepLockError(
                f"entry {e['name']!r} lacks artifact filename or expected "
                "digest - wheelhouse plan incomplete")
        plan.append({
            "name": e["name"], "version": e["version"],
            "filename": fname, "sha256": sha,
        })
    plan.sort(key=lambda p: p["filename"])
    return plan


def _sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _publish_atomic(src, dst) -> None:
    """Atomic no-replace publication via hard link: fails if dst exists."""
    if os.path.exists(dst):
        raise DepLockError(f"wheelhouse destination collision: {dst}")
    os.link(src, dst)


def stage_wheelhouse(lock, artifacts_dir, dest_dir, *, env_key=None) -> dict:
    """Local wheelhouse staging: hard-link exactly the approved artifact
    filenames from a qualified retained-artifact directory into a FRESH empty
    destination, verifying each byte stream against the expected lock digest
    before publication. No network, no acquisition. Returns dep-wheelhouse/v1
    record."""
    validate_lock(lock)
    plan = wheelhouse_plan(lock, env_key=env_key)
    if not os.path.isdir(artifacts_dir):
        raise DepLockError("artifacts source directory absent")
    if os.path.exists(dest_dir) and os.listdir(dest_dir):
        raise DepLockError("wheelhouse destination must be absent or empty")
    os.makedirs(dest_dir, exist_ok=True)
    staged, problems = [], []
    for p in plan:
        src = os.path.join(artifacts_dir, p["filename"])
        dst = os.path.join(dest_dir, p["filename"])
        if not os.path.isfile(src):
            problems.append({"class": "missing", "filename": p["filename"]})
            continue
        actual = _sha256_file(src)
        if actual != p["sha256"]:
            problems.append({"class": "digest_mismatch",
                             "filename": p["filename"], "expected": p["sha256"],
                             "observed": actual})
            continue
        _publish_atomic(src, dst)
        staged.append({"filename": p["filename"], "sha256": actual,
                       "bytes": os.path.getsize(dst)})
    return {
        "schema": WHEELHOUSE_SCHEMA,
        "mode": "stage-local-retained",
        "dest": os.path.abspath(dest_dir),
        "staged": staged,
        "problems": problems,
        "verdict": "pass" if not problems else "fail",
    }


def verify_wheelhouse(lock, dest_dir, *, env_key=None) -> dict:
    """Re-verification of a staged wheelhouse immediately before consumption:
    every file present must be an approved artifact whose observed digest
    equals the expected lock digest; every required artifact must be present.
    Unexpected files fail closed."""
    validate_lock(lock)
    plan = wheelhouse_plan(lock, env_key=env_key)
    expected = {p["filename"]: p["sha256"] for p in plan}
    problems, verified = [], []
    if not os.path.isdir(dest_dir):
        raise DepLockError("wheelhouse directory absent")
    for fname in sorted(os.listdir(dest_dir)):
        path = os.path.join(dest_dir, fname)
        if not os.path.isfile(path):
            problems.append({"class": "unexpected", "filename": fname})
            continue
        want = expected.get(fname)
        if want is None:
            problems.append({"class": "unexpected", "filename": fname})
            continue
        actual = _sha256_file(path)
        if actual != want:
            problems.append({"class": "digest_mismatch", "filename": fname,
                             "expected": want, "observed": actual})
            continue
        verified.append({"filename": fname, "sha256": actual,
                         "bytes": os.path.getsize(path)})
    for fname in sorted(set(expected) - {v["filename"] for v in verified}
                        - {p["filename"] for p in problems}):
        problems.append({"class": "missing", "filename": fname})
    return {
        "schema": WHEELHOUSE_SCHEMA,
        "mode": "verify",
        "dest": os.path.abspath(dest_dir),
        "verified": verified,
        "problems": problems,
        "verdict": "pass" if not problems else "fail",
    }


def _wheel_info(data: bytes, filename: str) -> dict:
    """Non-executing wheel inspection: top-level dist-info uniqueness,
    Name/Version, unsafe/absolute/traversal paths, duplicate members."""
    import io
    import zipfile
    problems = []
    info = {"name": None, "version": None}
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return {"problems": [{"class": "unsafe", "detail": "not a zip"}],
                "info": info}
    names = zf.namelist()
    if len(names) != len(set(names)):
        problems.append({"class": "duplicate_member"})
    for n in names:
        if n.startswith("/") or ".." in n.split("/") or ":" in n:
            problems.append({"class": "unsafe_path", "detail": n})
    metas = [n for n in names if n.count("/") == 1
             and n.endswith(".dist-info/METADATA")]
    if len(metas) != 1:
        problems.append({"class": "metadata_count", "detail": str(len(metas))})
    else:
        meta = zf.read(metas[0]).decode("utf-8", errors="replace")
        m = re.search(r"(?m)^Name:\s*(\S+)", meta)
        v = re.search(r"(?m)^Version:\s*(\S+)", meta)
        info["name"] = m.group(1) if m else None
        info["version"] = v.group(1) if v else None
    stem = filename[:-4].split("-")
    if info["name"] and normalize_name(info["name"]) != normalize_name(stem[0]):
        problems.append({"class": "metadata_identity",
                         "detail": f"Name {info['name']!r} != wheel {stem[0]!r}"})
    if info["version"] and info["version"] != stem[1]:
        problems.append({"class": "metadata_identity",
                         "detail": f"Version {info['version']!r} != {stem[1]!r}"})
    return {"problems": problems, "info": info}


def acquire_wheelhouse(lock, dest_dir, *, env_key=None, meta_base=None,
                       file_host=None, opener=None) -> dict:
    """Provider wheelhouse acquisition path (RATIFIED ARCHITECTURE,
    UNEXECUTED under OD87 local verification): per approved-artifact plan,
    fetch index JSON metadata from an approved host, locate the exact
    approved filename, download into exclusive .part staging, verify the
    observed sha256 against the expected lock digest, inspect archive safety,
    then publish via atomic no-replace os.link. Any deviation aborts the
    acquisition - no repair, retry beyond bounded transport retry, or
    fallback. ``opener`` is injectable for synthetic test seams."""
    import urllib.request
    validate_lock(lock)
    plan = wheelhouse_plan(lock, env_key=env_key)
    meta_base = (meta_base or "https://pypi.org/pypi").rstrip("/")
    file_host = file_host or "files.pythonhosted.org"
    if os.path.exists(dest_dir) and os.listdir(dest_dir):
        raise DepLockError("wheelhouse destination must be absent or empty")
    os.makedirs(dest_dir, exist_ok=True)
    results, problems = [], []

    def _open(url):
        if opener is not None:
            return opener(url)
        req = urllib.request.Request(url, headers={"User-Agent": "dep-lock/1"})
        return urllib.request.urlopen(req, timeout=60)

    def _host_ok(url):
        from urllib.parse import urlparse
        h = urlparse(url).hostname
        return h in APPROVED_HOSTS

    total = 0
    for p in plan:
        rec = {"filename": p["filename"], "name": p["name"]}
        try:
            meta_url = f"{meta_base}/{p['name']}/{p['version']}/json"
            if not _host_ok(meta_url):
                raise DepLockError("unapproved metadata host")
            meta = S.strict_json_loads(_open(meta_url).read().decode("utf-8"))
            urls = [u for u in meta.get("urls", [])
                    if u.get("filename") == p["filename"]]
            if len(urls) != 1:
                raise DepLockError(
                    f"index lists {len(urls)} matching artifacts, expected 1")
            url = urls[0]["url"]
            declared = (urls[0].get("digests") or {}).get("sha256")
            if not _host_ok(url):
                raise DepLockError("unapproved payload host")
            if declared != p["sha256"]:
                raise DepLockError("index digest diverges from lock expectation")
            part = os.path.join(dest_dir, p["filename"] + ".part")
            fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(_open(url).read())
            except BaseException:
                os.unlink(part)
                raise
            with open(part, "rb") as fh:
                data = fh.read()
            if len(data) > MAX_ARTIFACT_BYTES:
                os.unlink(part)
                raise DepLockError("artifact exceeds size ceiling")
            observed = hashlib.sha256(data).hexdigest()
            if observed != p["sha256"]:
                os.unlink(part)
                raise DepLockError(
                    f"observed digest {observed} != expected {p['sha256']}")
            wi = _wheel_info(data, p["filename"])
            if wi["problems"]:
                os.unlink(part)
                raise DepLockError(f"archive inspection: {wi['problems']}")
            total += len(data)
            if total > MAX_WHEELHOUSE_BYTES:
                os.unlink(part)
                raise DepLockError("wheelhouse aggregate size ceiling")
            _publish_atomic(part, os.path.join(dest_dir, p["filename"]))
            rec.update({"sha256": observed, "bytes": len(data),
                        "status": "acquired+verified"})
        except Exception as exc:  # noqa: BLE001 - abort on any deviation
            problems.append({"filename": p["filename"],
                             "detail": repr(exc)[:MAX_BOUNDED_FIELD]})
            break
        results.append(rec)
    verdict = "pass" if not problems and len(results) == len(plan) else "fail"
    return {
        "schema": WHEELHOUSE_SCHEMA,
        "mode": "acquire-provider",
        "dest": os.path.abspath(dest_dir),
        "planned": len(plan), "acquired": results, "problems": problems,
        "verdict": verdict,
    }


def verify_resolver(*, expect_name="pip", expect_version=None) -> dict:
    """Fail-closed resolver identity check for the CURRENT interpreter:
    observed resolver must exactly equal expectation; unexpected or missing
    identity fails (never upgrades/downgrades/acquires)."""
    import importlib.metadata as _md
    try:
        observed = _md.version(expect_name)
    except _md.PackageNotFoundError:
        observed = None
    drift = []
    if observed is None:
        drift.append(_drift("resolver_mismatch", "*",
                            f"resolver {expect_name!r} not installed"))
    elif expect_version is not None and observed != expect_version:
        drift.append(_drift(
            "resolver_mismatch", "*",
            f"resolver {expect_name}=={observed} != expected {expect_version}"))
    return {
        "schema": DRIFT_SCHEMA,
        "surface": "resolver-identity",
        "expected": {"name": expect_name, "version": expect_version},
        "observed": {"name": expect_name, "version": observed},
        "drift": drift,
        "verdict": "fail" if drift else "pass",
    }


def d4_smoke(job) -> dict:
    """D4 compatibility smoke: exercises the actual historically failing
    OpenTelemetry compatibility path - fastapi's ASGI telemetry middleware
    calls LoggerProvider.get_logger("fastapi", version=..., schema_url=...)
    with a positional name argument; opentelemetry-api 1.46.0 made those
    parameters keyword-only (PR #220 CI run 47395381228). The smoke binds the
    exact call pattern against the INSTALLED opentelemetry-api and also
    exercises the module-level opentelemetry._logs.get_logger positional
    signature. A pass here never implies universal compatibility."""
    out = {"schema": SMOKE_SCHEMA, "job": job, "executed": True,
           "import_ok": False, "telemetry_ok": False, "error": None}
    try:
        import fastapi
        from opentelemetry import _logs
        out["import_ok"] = True
        provider = _logs.get_logger_provider()
        logger = provider.get_logger(
            "fastapi", version=fastapi.__version__,
            schema_url="https://opentelemetry.io/schemas/1.21.0")
        module_logger = _logs.get_logger("d4-smoke", "0", provider)
        out["telemetry_ok"] = logger is not None and module_logger is not None
    except Exception as exc:  # noqa: BLE001 - smoke records the real failure
        out["error"] = f"{type(exc).__name__}: {exc}"[:MAX_BOUNDED_FIELD]
    return out


def load_declared_ambient(path) -> dict:
    """Load dep-declared-ambient/v1: explicit per-env ambient exclusions and
    packaging-equivalence declarations. No wildcards."""
    with open(path, "r", encoding="utf-8") as fh:
        doc = S.strict_json_loads(fh.read())
    if not isinstance(doc, dict) or doc.get("schema") != AMBIENT_SCHEMA:
        raise DepLockError("malformed declared-ambient record")
    amb = doc.get("ambient_exclusions")
    peq = doc.get("packaging_equivalence")
    if not isinstance(amb, dict) or not all(
        _env_key_valid(k) and isinstance(v, list)
        and all(_bounded(n, MAX_NAME_LEN) for n in v)
        for k, v in amb.items()
    ):
        raise DepLockError("malformed ambient_exclusions")
    if not isinstance(peq, dict) or not all(
        isinstance(peq.get(k), list)
        and all(_bounded(n, MAX_NAME_LEN) for n in peq[k])
        for k in ("ci_only", "pkg_only")
    ) or not _bounded(peq.get("reference_lock"), MAX_NAME_LEN):
        raise DepLockError("malformed packaging_equivalence")
    return doc


def compare_packaging_lock(reference_lock, pkg_entries, declared, *,
                           pkg_env_key="ci-windows-package-py3.12") -> dict:
    """Packaging-vs-reference-lock equivalence: the package-leg inventory must
    equal the locked shared surface plus declared pkg_only additions; ambient
    exclusions for the packaging env_key are stripped before comparison (they
    can never satisfy a locked dependency)."""
    peq = declared["packaging_equivalence"]
    amb = {normalize_name(n) for n in
           declared["ambient_exclusions"].get(pkg_env_key, [])}
    resolver_name = normalize_name(reference_lock["resolver"]["name"])
    pkg_filtered = [e for e in pkg_entries
                    if normalize_name(e["name"]) not in amb
                    and normalize_name(e["name"]) != resolver_name]
    ci_entries = [{"name": e["name"], "version": e["version"],
                   "name_reported": e["name"], "status": "ok"}
                  for e in reference_lock["entries"]]
    return compare_packaging(
        ci_entries, pkg_filtered,
        declared_ci_only=set(peq["ci_only"]),
        declared_pkg_only=set(peq["pkg_only"]) - amb)


def _load_lock(path) -> dict:
    with open(path, "rb") as fh:
        return validate_lock(S.strict_json_loads(fh.read().decode("utf-8")))


def _load_inventory(path) -> list:
    with open(path, "r", encoding="utf-8") as fh:
        doc = S.strict_json_loads(fh.read())
    if isinstance(doc, list):
        return doc
    if isinstance(doc, dict):
        if isinstance(doc.get("resolved_inventory"), dict) and isinstance(
            doc["resolved_inventory"].get("entries"), list
        ):
            return doc["resolved_inventory"]["entries"]
        for field in ("resolved_inventory", "distributions"):
            if isinstance(doc.get(field), list):
                return doc[field]
    raise DepLockError("unrecognized inventory record shape")


def _write_json(path, obj) -> None:
    with open(path, "wb") as fh:
        fh.write(S.canonical_json_bytes(obj) + b"\n")


def main(argv=None) -> int:
    import argparse
    import sys

    p = argparse.ArgumentParser(prog="governance.dep_lock")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("emit-requirements", "wheelhouse-plan", "verify-wheelhouse",
                 "stage-wheelhouse", "acquire-wheelhouse", "evaluate-drift",
                 "d4-smoke", "evaluate-smoke", "compare-packaging",
                 "verify-resolver", "verify-lock"):
        sp = sub.add_parser(name)
        sp.add_argument("--lock")
        sp.add_argument("--env-key")
        sp.add_argument("--out")
        sp.add_argument("--dest")
        sp.add_argument("--artifacts")
        sp.add_argument("--inventory")
        sp.add_argument("--ambient")
        sp.add_argument("--declared")
        sp.add_argument("--pkg-inventory")
        sp.add_argument("--reference-lock")
        sp.add_argument("--resolver-name")
        sp.add_argument("--resolver-version")
        sp.add_argument("--resolver-from-inventory", action="store_true")
        sp.add_argument("--expect-name", default="pip")
        sp.add_argument("--expect-version")
        sp.add_argument("--job", default="local")
        sp.add_argument("--outcome")
    args = p.parse_args(argv)
    try:
        if args.cmd == "verify-lock":
            rec = _load_lock(args.lock)
            obj = {"schema": DRIFT_SCHEMA, "surface": "lock-validation",
                   "verdict": "pass", "lock_sha256": rec["lock_sha256"]}
        elif args.cmd == "emit-requirements":
            lines = emit_requirements(_load_lock(args.lock),
                                      env_key=args.env_key)
            with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
                fh.write("\n".join(lines) + "\n")
            return 0
        elif args.cmd == "wheelhouse-plan":
            obj = {"schema": WHEELHOUSE_SCHEMA, "mode": "plan",
                   "plan": wheelhouse_plan(_load_lock(args.lock),
                                           env_key=args.env_key)}
        elif args.cmd == "stage-wheelhouse":
            obj = stage_wheelhouse(_load_lock(args.lock), args.artifacts,
                                   args.dest, env_key=args.env_key)
        elif args.cmd == "verify-wheelhouse":
            obj = verify_wheelhouse(_load_lock(args.lock), args.dest,
                                    env_key=args.env_key)
        elif args.cmd == "acquire-wheelhouse":
            obj = acquire_wheelhouse(_load_lock(args.lock), args.dest,
                                     env_key=args.env_key)
        elif args.cmd == "evaluate-drift":
            lock = _load_lock(args.lock)
            declared = load_declared_ambient(args.ambient) \
                if args.ambient else None
            inventory = _load_inventory(args.inventory)
            resolver = None
            if args.resolver_name:
                resolver = {"name": args.resolver_name,
                            "version": args.resolver_version}
            elif args.resolver_from_inventory:
                rn = normalize_name(lock["resolver"]["name"])
                obs = [e for e in inventory
                       if isinstance(e, dict)
                       and normalize_name(e.get("name", "")) == rn
                       and e.get("version")]
                if len(obs) == 1:
                    resolver = {"name": rn, "version": obs[0]["version"]}
                else:
                    raise DepLockError(
                        f"resolver observation ambiguous: {len(obs)} "
                        f"{rn!r} inventory entries")
            obj = evaluate_drift(lock, inventory,
                                 resolver=resolver, declared=declared)
        elif args.cmd == "d4-smoke":
            obj = d4_smoke(args.job)
        elif args.cmd == "evaluate-smoke":
            with open(args.outcome, "r", encoding="utf-8") as fh:
                obj = evaluate_smoke(S.strict_json_loads(fh.read()))
        elif args.cmd == "compare-packaging":
            declared = load_declared_ambient(args.declared)
            obj = compare_packaging_lock(
                _load_lock(args.reference_lock),
                _load_inventory(args.pkg_inventory), declared,
                pkg_env_key=args.env_key or "ci-windows-package-py3.12")
        elif args.cmd == "verify-resolver":
            obj = verify_resolver(expect_name=args.expect_name,
                                  expect_version=args.expect_version)
        if args.out:
            _write_json(args.out, obj)
        verdict = obj.get("verdict", "pass")
        print(f"{args.cmd}: {verdict}", file=sys.stderr)
        return 0 if verdict == "pass" else 2
    except DepLockError as exc:
        print(f"{args.cmd}: REFUSED - {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
