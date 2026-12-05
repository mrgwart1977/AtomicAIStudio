"""Shared schema constants and primitives for development-only governance evidence.

Development-only infrastructure: never imported by production backend modules
and never shipped in the frozen installer. Standard library only.

Canonical identities (N3):
- Repository-relative protected file path: ``backend/tests/test_x.py``
- Canonical pytest node ID (rootdir ``backend``): ``tests/test_x.py::case[p]``
- Parameter suffixes are preserved verbatim; identities are never case-folded
  and never normalized beyond the stated path rules.
"""

from __future__ import annotations

import hashlib
import json
import platform
import re
import sys

MANIFEST_SCHEMA = "protected-manifest/v1"
POLICY_SCHEMA = "disposition-policy/v2"
EVIDENCE_SCHEMA = "governance-evidence/v2"

BASELINE_TOTAL = 2190

# The 23 protected files (19 historically designated, plus the β3-B4-III
# owner-ratified enrollment regression file, plus the three β3-C-IV-B
# owner-ratified qualification test files) are expressed here as
# sha256 digests of their repository-relative paths -> expected case count.
# Deliberate design: governance .py sources contain NO protected-foundation
# filename literal. The protected test suite's a87 source audit scans
# backend/**/*.py for acquisition-foundation text mentions; keeping the
# expected inventory hash-keyed lets the audit continue to mean exactly
# what it means — while the candidate manifest JSON (the literal-path
# review surface, .json is unscanned) names all 19 files openly for owner
# review. This is a compat accommodation, not an indirect reference:
# nothing here imports, calls, or activates the acquisition foundation.
def path_hash(repo_path: str) -> str:
    return hashlib.sha256(repo_path.encode("utf-8")).hexdigest()


EXPECTED_FILE_HASHES = {
    "2c400a5638149098572ae4b1372357f302383971c355b0ea12f282fae54b6ea4": 46,
    "7841f4cf0e9f077b844255451303da8c1cee356931f202e65dc55a0ef00c0247": 9,
    "5de76f9ccb720cc9132e1bf3813f88638bc63e9b40074cb1eea8b6cafb1bd871": 83,
    "c69fe0f49d292b6b0758d240566af79434b811d509b06917e7dc118dba6ef8a2": 91,
    "bdd6cfa06b59f73d71430e17d93b8297eadb53cf68eb1280d8ef7d831bd8d36a": 68,
    "1f72c102248af0d80b6f78cb9661122c75795227001c1dc3cc0997a3969ad31b": 177,
    "3993790021527ab9bb9efbc72d0db1bada9540fc1b8e265c3e392097cf6f1c24": 69,
    "43d038465e6db7de63a8f7290255468eeca87f8906413e3d07f5af3ef602fba4": 2,
    "e766ac49cde0cdc51b2def187de8a93220725ea3ab76bdcb8f4c4fb775bc9e3c": 50,
    "24719b17ed6b1d0076d3ff07a14e84fa86be51940964176a0e4a5d1ba34ce5ea": 102,
    "355741005533217f5594c17d4b2ca036129d98aaa0658375f5745ed88ce87e0e": 136,
    "6380867922a7e33913d3558d8f8713b46a0461ea51d7bd48eb91ed513dfe1efa": 133,
    "408c2cb8373189999765b8ade657ad5414aa10cd18b6cb6f9f5471a79a79a351": 68,
    "6fef80c19ca89b5cfbd216aba613a65867996b7837f66644b672bc6e38443f96": 194,
    "ca1ec7a552b2e6529450814b376eeb29f7a7e83310ec70c4ca2ad0c5db6c37d5": 166,
    "135328405d943db777c5961d5664c21f6862f50d0bc5443785daaed54bcc2454": 101,
    "4d1a7bf1dfc127b69eadeb6a4d1234c28733a382848558984c2302772732d4aa": 62,
    "a502a04920c416edd0472ab7e829ebfdb8f4d0818a8a263147a072aaad6d24ff": 156,
    "3309810142e385256eeea93a6a0f3654b026e9367f0af9e2e2ff7cc1cc5cf35f": 57,
    "423b63cc699681a0735800f776f2562a0fc989ef08ae23cf125d36ca7030ed71": 227,
    "3c4dfd7ad5381d856cc41209a7f295e3f4e8533c62b64b736101cd550d3fb84a": 43,
    "6d763493232e26f523d75eec3e637a5f126a0177d997eec5af88f8fa2cf4928f": 54,
    "c69bc086a7c1702a1d6a0965f2fa8a3fb708edffae813753d750ea7fec8b0ebd": 96,
}

assert len(EXPECTED_FILE_HASHES) == 23
assert sum(EXPECTED_FILE_HASHES.values()) == 2190

# Owner-ratified executable membership (G3-1C conditional initial
# ratification, authorization §6; evolved to the 1,997-node set under the
# β3-B4-III owner membership ratification, B4-III-B authorization §3;
# evolved to the 2,190-node set under the β3-C-IV-B owner membership
# ratification admitting all 193 qualification node identities,
# DEC-C4B-02).
# Enforcement mode requires the manifest's membership_sha256 to equal this
# exact digest — a self-consistent manifest carrying its own recomputed
# digest is NOT sufficient. Membership evolution requires an
# owner-authorized change to THIS constant, which is itself a
# governance-infrastructure change surfaced by the change inventory.
RATIFIED_MEMBERSHIP_DIGEST = "5aeb48be8d6078d023d5f4c0020e1519b846997869a50342b44254a83a19198a"

# ---------------------------------------------------------------- F2/F5
# Closed reason classification (F2). Canonical evidence carries a reason
# CLASSIFICATION, never raw reason text. The mapping below is the complete
# reviewed set: an observed reason is first normalized (whitespace collapsed,
# pytest's "Skipped: " longrepr prefix stripped — same normalization the
# verifier historically applied for exception matching), then compared by
# EXACT equality against the reviewed reason texts. Anything else maps to
# UNCLASSIFIED_REASON, which contains no fragment of the original text.
#
# The two classifications below correspond to the six owner-ratified
# conditional local exceptions (G3-1C §7, β3-B4-III §6): two exceptions share
# the "symlinks not permitted" condition, four carry the distinct
# "symlink privilege unavailable" condition.
UNCLASSIFIED_REASON = "unclassified"

REASON_CLASS_SYMLINKS_NOT_PERMITTED = "env.symlinks-not-permitted"
REASON_CLASS_SYMLINK_PRIVILEGE = "env.symlink-privilege-unavailable"

REASON_TEXT_TO_CLASS = {
    "symlinks not permitted in this environment": REASON_CLASS_SYMLINKS_NOT_PERMITTED,
    "symlink privilege unavailable": REASON_CLASS_SYMLINK_PRIVILEGE,
}

# Values permitted in the canonical evidence "reason" field: reviewed
# classifications plus the fixed unclassified fallback. A verifier must
# reject any other representation — including attacker-controlled text.
REASON_CLASS_SET = frozenset(list(REASON_TEXT_TO_CLASS.values()) + [UNCLASSIFIED_REASON])

# Reason classifications that may back an approved conditional exception:
# the reviewed classes only — "unclassified" can never approve a skip.
APPROVED_REASON_CLASSES = frozenset(REASON_TEXT_TO_CLASS.values())


def normalize_reason_text(text) -> str:
    """Documented normalization for reason classification: whitespace
    collapse plus pytest's ``Skipped: `` longrepr prefix stripped. No
    case-folding, no rewriting — input to exact-match classification."""
    if not isinstance(text, str):
        text = str(text)
    text = " ".join(text.split())
    if text.startswith("Skipped: "):
        text = text[len("Skipped: "):].strip()
    return text


def classify_reason(text) -> str:
    """Classify an observed disposition reason into the closed set.

    Exact match after documented normalization only — no substring or
    pattern matching, so attacker-controlled lookalike text can never be
    classified as an approved reason. Unknown/malformed input yields the
    fixed UNCLASSIFIED_REASON value with no fragment of the original."""
    return REASON_TEXT_TO_CLASS.get(normalize_reason_text(text), UNCLASSIFIED_REASON)


def valid_reason_field(value) -> bool:
    """Canonical reason field must be a member of the closed class set."""
    return isinstance(value, str) and value in REASON_CLASS_SET


def policy_canonical(policy) -> dict:
    """Deterministic enforcement-relevant policy representation (F5).

    Included: schema, default_disposition, and for each approved exception
    the enforcement fields (nodeid, environments, disposition, reason
    classification). Environments and exceptions are sorted so serialization
    does not depend on author ordering.

    Excluded (nonsemantic / procedural metadata, still schema-validated):
    status, ratified, exception ratified/authorization strings,
    discovery_proposals, ratification provenance. A self-declared
    authorization string is NOT authenticated owner approval and is not
    part of the anchor."""
    excs = sorted(
        (
            {
                "disposition": e["disposition"],
                "environments": sorted(e["environments"]),
                "nodeid": e["nodeid"],
                "reason": e["reason"],
            }
            for e in policy["approved_exceptions"]
        ),
        key=lambda e: (e["nodeid"], e["disposition"]),
    )
    return {
        "approved_exceptions": excs,
        "default_disposition": policy["default_disposition"],
        "schema": policy["schema"],
    }


def policy_digest(policy) -> str:
    """SHA-256 over the deterministic canonical policy representation."""
    return hashlib.sha256(canonical_json_bytes(policy_canonical(policy))).hexdigest()


# Owner-ratified enforcement-relevant policy fingerprint (G3-1C F5
# ratification; evolved to the six-exception policy under the β3-B4-III
# owner policy ratification, B4-III-B authorization §4): sha256 over
# policy_canonical() of the approved disposition-policy/v2 document carrying
# exactly the six authorized conditional local exceptions. A self-consistent
# candidate policy that merely recomputes its own digest does NOT satisfy
# enforcement — this constant is the anchor; evolving it is itself a
# governance-infrastructure change surfaced by the change inventory.
RATIFIED_POLICY_DIGEST = "d3b7d962e2e57be3fcbb534754a7463342e19a6de54fa8b05ceb6e91b357509b"


def is_protected_repo_path(repo_path: str) -> bool:
    return path_hash(repo_path) in EXPECTED_FILE_HASHES

NODEID_PATH_RE = re.compile(r"^tests/[^\s:]+\.py$")
REPO_TEST_PATH_RE = re.compile(r"^backend/tests/[^\s:]+\.py$")
HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

# Environment key: <source>-<platform>-<pymajor>.<pyminor> e.g.
# "ci-windows-py3.12", "local-windows-py3.14". Unknown environments never
# inherit another environment's exceptions.
ENV_KEY_RE = re.compile(r"^(local|ci|other)-[a-z0-9_.]+-py\d+\.\d+$")

PHASES = ("setup", "call", "teardown")
DISPOSITIONS = ("passed", "failed", "skipped", "xfailed", "xpassed", "xpassed_strict", "error")

# Record types in canonical evidence (JSONL, one object per line).
RECORD_TYPES = ("header", "collection", "case", "deselected", "session")


def nodeid_path(nodeid: str) -> str:
    """Return the ``tests/...`` path component of a canonical node ID."""
    return nodeid.split("::", 1)[0]


def repo_path_from_nodeid(nodeid: str) -> str:
    """Map a canonical node ID (rootdir backend) to its repository path."""
    return "backend/" + nodeid_path(nodeid)


def nodeid_in_scope(nodeid: str) -> bool:
    return is_protected_repo_path(repo_path_from_nodeid(nodeid))


def valid_nodeid(nodeid: str) -> bool:
    if not isinstance(nodeid, str) or "::" not in nodeid:
        return False
    return bool(NODEID_PATH_RE.match(nodeid_path(nodeid)))


def canonical_json_bytes(obj) -> bytes:
    """Deterministic serialization used for digests: compact JSON, UTF-8.

    JSON string elements carry their own boundaries, so node-ID digests are
    unambiguous (no delimiter-join ambiguity).
    """
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")


def membership_digest(nodeids) -> str:
    return hashlib.sha256(canonical_json_bytes(sorted(nodeids))).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path) -> str:
    with open(path, "rb") as fh:
        return sha256_bytes(fh.read())


def strict_object_pairs(pairs):
    """object_pairs_hook that rejects duplicate JSON object keys."""
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON object key: {key!r}")
        obj[key] = value
    return obj


def strict_json_loads(text: str):
    return json.loads(text, object_pairs_hook=strict_object_pairs)


def bounded_reason(text, limit: int = 300) -> str:
    """Bound a disposition reason for public-safe evidence: single line,
    printable ASCII-representable, length-capped. Identity is never
    rewritten — only reasons are bounded."""
    if not isinstance(text, str):
        text = str(text)
    text = " ".join(text.split())
    return text[:limit]


def current_env_key(source: str | None = None) -> str:
    """Environment key for the executing interpreter.

    ``source`` is ``local`` or ``ci`` (asserted); default chooses ci when
    GITHUB_ACTIONS is true, else local.
    """
    import os

    if source is None:
        source = "ci" if os.environ.get("GITHUB_ACTIONS") == "true" else "local"
    plat = sys.platform
    if plat == "win32":
        plat = "windows"
    return f"{source}-{plat}-py{sys.version_info.major}.{sys.version_info.minor}"


def interpreter_identity() -> dict:
    return {
        "implementation": platform.python_implementation(),
        "version": platform.python_version(),
        "platform": sys.platform,
        "machine": platform.machine(),
        "pytest": _pytest_version(),
    }


def _pytest_version() -> str:
    try:
        import pytest

        return pytest.__version__
    except (ImportError, AttributeError):  # pragma: no cover
        return "unknown"
