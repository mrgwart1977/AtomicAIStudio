"""ECG semantic input profiles (ecg-input-profile/v1).

Pure semantic validation of verification inputs: observed collection C,
independently accepted expected membership E, exact intersection O = C & E.
Opaque identifiers are exact-match strings — never whitespace-tokenized.
A valid file digest alone does not establish correct semantic scope.

Leaf module: stdlib only. No execution, no publication, no side effects
beyond bounded reads of declared input artifacts.
"""

from __future__ import annotations

import hashlib
import os

PROFILE_SCHEMA = "ecg-input-profile/v1"

# Derived bounds (H12 numeric specification).
MAX_IDENTIFIERS = 10000
MAX_IDENTIFIER_BYTES = 1024
MAX_INPUT_BYTES = 10485760


class ProfileRejected(ValueError):
    """Semantic input validation failure (scope, identity, malformed)."""


def _reject(msg: str) -> None:
    raise ProfileRejected(msg)


def _validate_identifier(value, where: str) -> str:
    """Opaque identifier rules: string, non-empty, no NUL/newline; space-
    bearing values are preserved verbatim (never split)."""
    if not isinstance(value, str):
        _reject(f"{where}: non-string identifier")
    if not value:
        _reject(f"{where}: empty identifier")
    if len(value.encode("utf-8")) > MAX_IDENTIFIER_BYTES:
        _reject(f"{where}: identifier size bound exceeded")
    for ch in value:
        if ch in "\x00\n\r":
            _reject(f"{where}: control character in identifier")
    return value


def intersect_collection(
    observed: list,
    expected,
    normalization_domain: str = "opaque-identifier-set",
) -> dict:
    """Compute O = C & E with full anomaly classification.

    observed: list of opaque identifiers from the actual retained collection.
    expected: iterable of the independently accepted expected membership.
    normalization_domain: declared identity domain ('opaque-identifier-set'
        supported; other domains refuse rather than silently normalize).
    Returns {"intersection": [...], "missing": [...], "spurious": [...],
             "duplicates": [...], "anomalies": bool}.
    """
    if normalization_domain != "opaque-identifier-set":
        _reject(f"normalization_domain: unsupported {normalization_domain!r}")
    if not isinstance(observed, (list, tuple)):
        _reject("observed: must be a list")
    if len(observed) > MAX_IDENTIFIERS:
        _reject("observed: identifier count bound exceeded")
    try:
        exp_set = set(expected)
    except TypeError as e:
        _reject(f"expected: not iterable ({e})")
    if len(exp_set) > MAX_IDENTIFIERS:
        _reject("expected: identifier count bound exceeded")

    seen = set()
    duplicates = []
    malformed = []
    intersection = []
    spurious = []
    for i, item in enumerate(observed):
        try:
            ident = _validate_identifier(item, f"observed[{i}]")
        except ProfileRejected:
            malformed.append(i)
            continue
        if ident in seen:
            duplicates.append(ident)
            continue
        seen.add(ident)
        if ident in exp_set:
            intersection.append(ident)
        else:
            spurious.append(ident)
    missing = sorted(exp_set - seen)
    return {
        "intersection": intersection,
        "intersection_digest": hashlib.sha256(
            ("\n".join(sorted(intersection))).encode("utf-8")
        ).hexdigest(),
        "missing": missing,
        "spurious": spurious,
        "duplicates": duplicates,
        "malformed": malformed,
        "anomalies": bool(missing or spurious or duplicates or malformed),
    }


def verify_observation_point(path: str, expected_sha256: str) -> dict:
    """Observation-point re-hash of the prepared input bytes immediately
    before consumption. Detects mutation between preparation and the
    observation point. Does NOT claim the consumer's own subsequent reads
    see identical bytes — residual filesystem TOCTOU is declared."""
    try:
        st = os.stat(path)
    except OSError as e:
        _reject(f"input artifact unreadable: {e}")
    if st.st_size > MAX_INPUT_BYTES:
        _reject("input artifact size bound exceeded")
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                h.update(chunk)
    except OSError as e:
        _reject(f"input artifact read failed: {e}")
    actual = h.hexdigest()
    if actual != expected_sha256:
        _reject(
            f"input artifact identity mismatch: expected {expected_sha256}, "
            f"observed {actual}"
        )
    return {"path": path, "sha256": actual, "size": st.st_size}


def validate_profile(profile: dict) -> dict:
    """Validate a declared input-profile structure (spec-level checks)."""
    if not isinstance(profile, dict):
        _reject("input_profile: must be an object")
    allowed = {
        "profile_id",
        "input_path",
        "input_sha256",
        "expected_membership_sha256",
        "consumer_operation",
        "normalization_domain",
    }
    unknown = set(profile) - allowed
    if unknown:
        _reject(f"input_profile: unknown fields {sorted(unknown)}")
    out = dict(profile)
    for k in ("profile_id", "input_path", "input_sha256"):
        if not isinstance(out.get(k), str) or not out[k]:
            _reject(f"input_profile.{k}: required non-empty string")
    if len(out["input_sha256"]) != 64 or any(
        c not in "0123456789abcdef" for c in out["input_sha256"]
    ):
        _reject("input_profile.input_sha256: malformed digest")
    ems = out.get("expected_membership_sha256")
    if ems is not None and (
        not isinstance(ems, str)
        or len(ems) != 64
        or any(c not in "0123456789abcdef" for c in ems)
    ):
        _reject("input_profile.expected_membership_sha256: malformed")
    if not os.path.isabs(out["input_path"]):
        _reject("input_profile.input_path: must be absolute")
    out.setdefault("normalization_domain", "opaque-identifier-set")
    return out
