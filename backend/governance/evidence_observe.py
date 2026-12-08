"""REHP-1C-IV-A bounded evidence observer (observer-owned stage).

Read-only observation of an evidence inventory against an independently
supplied ``observe-plan/v1`` plan.  Emits ``observe-record/v1`` records plus
an internal session aggregate (consumed by the evaluator stage, IV-B).

Properties (ratified REHP-1C-IV contracts):
- Independently supplied scope: the plan alone defines expected items;
  observed evidence never defines its own completeness requirements.
- Classification before content access: restricted/prohibited bytes are
  never opened, read, hashed or parsed (F197).
- Restricted metadata allowlist only: logical name, kind, size, mtime,
  presence, containment; ``digest_disclosed`` is always false for
  restricted/prohibited items (F196).
- Containment: realpath must stay under the authorized root; symlinks
  and reparse points are refused (publication recipe).
- Streaming bounded hashing with cumulative accounting: every byte read
  and every byte hashed consumes the cumulative budget (F193); the
  supported mutation check re-hashes once and counts both passes.
- Bounded deterministic diagnostics: stable codes + opaque item
  references; no argv/env values, absolute paths, raw names for
  restricted items, or exception strings.
- Explicit dispositions: observed / recorded_only / restricted /
  unavailable / malformed / refused / resource_exhausted are distinct;
  inability to observe is never proof of absence (F1264).
- Read-only: this module never creates, modifies, deletes, publishes or
  repairs evidence, and holds no operational authority.
- Consistency limitation: per-file double-read detects some mutations;
  no atomic multi-file snapshot is claimed (residual TOCTOU).
"""

from __future__ import annotations

import hashlib
import json
import os
import stat

from .evidence_schema import bounded_reason, canonical_json_bytes

PLAN_SCHEMA = "observe-plan/v1"
RECORD_SCHEMA = "observe-record/v1"

_ATTR_REPARSE = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT


class BOUNDS:
    """B15 observer subset (bytes unless noted)."""

    RECORD = 16 * 1024
    AGGREGATE = 2 * 1024 ** 3
    FILES = 4096
    DEPTH = 16
    FILE = 256 * 1024 ** 2
    HASH = 2 * 1024 ** 3
    FINDINGS = 2048
    REASON = 4096
    PLAN = 64 * 1024
    NAME = 256
    ITEMS = 4096
    RESULT = 256 * 1024


CODES = frozenset(
    {
        "OBSERVATION_REFUSED",
        "PATH_ESCAPE",
        "REPARSE_DETECTED",
        "CONFLICTING_OBSERVATION",
        "OBSERVATION_LIMIT",
        "UNSUPPORTED_INPUT",
        "MALFORMED_INPUT",
        "RESTRICTED_EVIDENCE",
    })

STATUSES = frozenset(
    {
        "observed",
        "recorded_only",
        "restricted",
        "unavailable",
        "malformed",
        "refused",
        "resource_exhausted",
    })

READ_CLASSES = frozenset({"plain", "restricted", "prohibited"})
KINDS = frozenset({"file", "directory"})


class ObserveError(Exception):
    """Observer refusal/malformation with a stable bounded code."""

    def __init__(self, code: str, reason: str):
        assert code in CODES
        super().__init__(code)
        self.code = code
        self.reason = bounded_reason(reason, BOUNDS.REASON)


class ObserveMalformed(ObserveError):
    pass


class ObserveRefused(ObserveError):
    pass


def _rej(reason: str) -> None:
    raise ObserveMalformed("MALFORMED_INPUT", reason)


def _refuse(reason: str) -> None:
    raise ObserveRefused("OBSERVATION_REFUSED", reason)


def _sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _check_id(value, field):
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8", "surrogateescape")) > BOUNDS.NAME
    ):
        _rej(f"{field}: invalid identifier")
    return value


def _check_rel_path(value):
    if not isinstance(value, str) or not value:
        _rej("rel_path: must be a non-empty string")
    if len(value.encode("utf-8", "surrogateescape")) > 1024:
        _rej("rel_path: length bound exceeded")
    norm = value.replace("\\", "/")
    if norm.startswith("/") or (len(norm) > 1 and norm[1] == ":"):
        _rej("rel_path: absolute path not permitted")
    parts = [p for p in norm.split("/") if p not in ("", ".")]
    if not parts:
        _rej("rel_path: empty path")
    # ".." components are retained here and refused at resolution time so
    # the escape is recorded as a per-item refusal finding, not an abort.
    return parts


def validate_plan(plan) -> dict:
    """Strict ``observe-plan/v1`` validation; closed object, fail-closed."""
    if not isinstance(plan, dict):
        _rej("plan: must be an object")
    unknown = set(plan) - {"schema", "plan_id", "items"}
    if unknown:
        _rej(f"plan: unknown fields {sorted(unknown)}")
    if plan.get("schema") != PLAN_SCHEMA:
        raise ObserveMalformed("UNSUPPORTED_INPUT", "plan.schema: unsupported")
    pid = _check_id(plan.get("plan_id"), "plan_id")
    items = plan.get("items")
    if not isinstance(items, list) or len(items) > BOUNDS.ITEMS:
        _rej("items: must be a list within bound")
    out = []
    seen = set()
    for i, it in enumerate(items):
        if not isinstance(it, dict):
            _rej(f"items[{i}]: must be an object")
        u = set(it) - {"identity", "rel_path", "kind", "required",
                       "read_class", "content_check", "expected"}
        if u:
            _rej(f"items[{i}]: unknown fields {sorted(u)}")
        ident = _check_id(it.get("identity"), f"items[{i}].identity")
        if ident in seen:
            _rej(f"items[{i}].identity: duplicate")
        seen.add(ident)
        kind = it.get("kind")
        if kind not in KINDS:
            _rej(f"items[{i}].kind: unsupported")
        rc = it.get("read_class", "plain")
        if rc not in READ_CLASSES:
            _rej(f"items[{i}].read_class: unsupported")
        cc = it.get("content_check", "full")
        if cc not in ("full", "metadata"):
            _rej(f"items[{i}].content_check: unsupported")
        req = it.get("required")
        if not isinstance(req, bool):
            _rej(f"items[{i}].required: must be boolean")
        exp = it.get("expected")
        if exp is not None:
            if not isinstance(exp, dict) \
                    or set(exp) - {"sha256", "size_bytes"}:
                _rej(f"items[{i}].expected: unknown fields")
            d = exp.get("sha256")
            if d is not None and (
                not isinstance(d, str) or len(d) != 64
                or any(c not in "0123456789abcdef" for c in d)
            ):
                _rej(f"items[{i}].expected.sha256: malformed")
            s = exp.get("size_bytes")
            if s is not None and (
                not isinstance(s, int) or isinstance(s, bool) or s < 0
            ):
                _rej(f"items[{i}].expected.size_bytes: malformed")
        rel = _check_rel_path(it.get("rel_path"))
        out.append({
            "identity": ident, "parts": rel, "kind": kind,
            "required": req, "read_class": rc, "content_check": cc,
            "expected": exp,
        })
    return {"schema": PLAN_SCHEMA, "plan_id": pid, "items": out}


def plan_digest(plan) -> str:
    raw = canonical_json_bytes(plan)
    if len(raw) > BOUNDS.PLAN:
        _rej("plan: size bound exceeded")
    return _sha256(raw)


def _reparse_or_symlink(path: str) -> bool:
    try:
        if os.path.islink(path):
            return True
        attrs = getattr(os.lstat(path), "st_file_attributes", 0) or 0
        return bool(attrs & _ATTR_REPARSE)
    except OSError:
        # Non-existent (or otherwise unstat-able) component: not a reparse
        # point; existence is classified separately downstream.
        return False


def _contained(real: str, root_real: str) -> bool:
    return real == root_real or real.startswith(root_real + os.sep)


def _finding(code: str, ref: str, reason: str) -> dict:
    return {"code": code, "ref": ref, "reason": bounded_reason(reason)}


class _Accounting:
    """Cumulative work accounting: every byte read/hashed counts (F193)."""

    def __init__(self):
        self.files = 0
        self.read_bytes = 0
        self.hash_bytes = 0

    def add_file(self, n=1):
        self.files += n
        if self.files > BOUNDS.FILES:
            raise ObserveRefused("OBSERVATION_LIMIT", "file count bound")

    def add_read(self, n):
        self.read_bytes += n
        if self.read_bytes > BOUNDS.AGGREGATE:
            raise ObserveRefused("OBSERVATION_LIMIT", "aggregate read bound")

    def add_hash(self, n):
        self.hash_bytes += n
        if self.hash_bytes > BOUNDS.HASH:
            raise ObserveRefused("OBSERVATION_LIMIT", "hash bound")


def _hash_file(path: str, acct: _Accounting, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            acct.add_read(len(b))
            acct.add_hash(len(b))
            h.update(b)
    return h.hexdigest()


def _mtime_iso(st) -> str:
    import datetime

    return datetime.datetime.fromtimestamp(
        st.st_mtime, datetime.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%S.") + f"{int(st.st_mtime_ns % 1e9 // 1000):06d}Z"


def _record(identity: str, kind: str, seq: int) -> dict:
    return {
        "schema": RECORD_SCHEMA,
        "artifact_identity": identity,
        "kind": kind,
        "status": None,
        "observed_seq": seq,
        "size_bytes": None,
        "mtime_iso8601": None,
        "digest_algorithm": "sha256",
        "digest": None,
        "digest_disclosed": False,
        "containment_ok": None,
        "verification": "not_verified",
        "findings": [],
    }


def _resolve(root_real: str, parts) -> str:
    path = os.path.join(root_real, *parts)
    real = os.path.realpath(path)
    if not _contained(real, root_real):
        raise ObserveRefused("PATH_ESCAPE", "resolved path escapes root")
    for i in range(1, len(parts) + 1):
        comp = os.path.join(root_real, *parts[:i])
        if _reparse_or_symlink(comp):
            raise ObserveRefused("REPARSE_DETECTED", "symlink/reparse refused")
    return real


def _measure_file(real, item, rec, acct, findings):
    """Hash content (double-read mutation check). Restricted never here."""
    st = os.lstat(real)
    if not stat.S_ISREG(st.st_mode):
        rec["status"] = "malformed"
        findings.append(_finding("UNSUPPORTED_INPUT", item["identity"],
                                 "not a regular file"))
        return
    rec["size_bytes"] = st.st_size
    rec["mtime_iso8601"] = _mtime_iso(st)
    if st.st_size > BOUNDS.FILE:
        rec["status"] = "resource_exhausted"
        findings.append(_finding("OBSERVATION_LIMIT", item["identity"],
                                 "per-file bound exceeded"))
        return
    exp = item.get("expected") or {}
    if "size_bytes" in exp and st.st_size != exp["size_bytes"]:
        rec["status"] = "malformed"
        findings.append(_finding("MALFORMED_INPUT", item["identity"],
                                 "size mismatch vs plan"))
        return
    try:
        d1 = _hash_file(real, acct)
        d2 = _hash_file(real, acct)  # supported mutation detection
    except (PermissionError, FileNotFoundError, OSError):
        rec["status"] = "unavailable"
        findings.append(_finding("OBSERVATION_REFUSED", item["identity"],
                                 "content not readable"))
        return
    if d1 != d2:
        rec["status"] = "malformed"
        findings.append(_finding("CONFLICTING_OBSERVATION",
                                 item["identity"], "content mutated"))
        return
    rec["digest"] = d1
    rec["digest_disclosed"] = True
    rec["verification"] = "verified" if (
        not exp.get("sha256") or exp["sha256"] == d1) else "mismatch"
    if rec["verification"] == "mismatch":
        rec["status"] = "malformed"
        findings.append(_finding("CONFLICTING_OBSERVATION",
                                 item["identity"], "digest mismatch vs plan"))
        return
    rec["status"] = "observed"


def _measure_dir(real, item, rec, acct, findings):
    st = os.lstat(real)
    if not stat.S_ISDIR(st.st_mode):
        rec["status"] = "malformed"
        findings.append(_finding("UNSUPPORTED_INPUT", item["identity"],
                                 "not a directory"))
        return
    rec["status"] = "observed"
    rec["containment_ok"] = True


def observe(root: str, plan) -> dict:
    """Observe ``plan`` items under ``root``.  Read-only; bounded; strict."""
    vplan = validate_plan(plan)
    pdig = plan_digest(plan)
    root_real = os.path.realpath(root)
    if not os.path.isdir(root_real):
        raise ObserveRefused("OBSERVATION_REFUSED",
                             "authorized root not a directory")
    acct = _Accounting()
    records = []
    findings = []
    seq = 0
    for item in vplan["items"]:
        if len(findings) >= BOUNDS.FINDINGS:
            raise ObserveRefused("OBSERVATION_LIMIT", "findings bound")
        seq += 1
        rec = _record(item["identity"], item["kind"], seq)
        records.append(rec)
        try:
            real = _resolve(root_real, item["parts"])
        except ObserveRefused as e:
            rec["status"] = "refused"
            rec["containment_ok"] = False
            findings.append(_finding(e.code, item["identity"], e.reason))
            continue
        rec["containment_ok"] = True
        if not os.path.exists(real):
            rec["status"] = "unavailable"
            findings.append(_finding("OBSERVATION_REFUSED", item["identity"],
                                     "evidence absent"))
            continue
        if item["read_class"] in ("restricted", "prohibited"):
            # F197: classification decided before any content access; the
            # restricted bytes are never opened. Metadata allowlist only.
            st = os.lstat(real)
            if stat.S_ISREG(st.st_mode):
                rec["size_bytes"] = st.st_size
                rec["mtime_iso8601"] = _mtime_iso(st)
            elif not stat.S_ISDIR(st.st_mode):
                rec["status"] = "malformed"
                findings.append(_finding(
                    "UNSUPPORTED_INPUT", item["identity"],
                    "unsupported file type"))
                continue
            rec["status"] = "restricted"
            findings.append(_finding("RESTRICTED_EVIDENCE",
                                     item["identity"],
                                     "content withheld by policy"))
            continue
        acct.add_file()
        if item["kind"] == "directory":
            _measure_dir(real, item, rec, acct, findings)
        elif item["content_check"] == "metadata":
            st = os.lstat(real)
            if not stat.S_ISREG(st.st_mode):
                rec["status"] = "malformed"
                findings.append(_finding("UNSUPPORTED_INPUT",
                                         item["identity"],
                                         "not a regular file"))
            else:
                rec["size_bytes"] = st.st_size
                rec["mtime_iso8601"] = _mtime_iso(st)
                rec["status"] = "recorded_only"
        else:
            _measure_file(real, item, rec, acct, findings)

    coverage = {
        "observed": sum(1 for r in records if r["status"] == "observed"),
        "restricted": sum(1 for r in records if r["status"] == "restricted"),
        "unavailable": sum(1 for r in records if r["status"] == "unavailable"),
        "refused": sum(1 for r in records if r["status"] == "refused"),
        "malformed": sum(1 for r in records if r["status"] == "malformed"),
        "resource_exhausted": sum(
            1 for r in records if r["status"] == "resource_exhausted"),
        "recorded_only": sum(
            1 for r in records if r["status"] == "recorded_only"),
    }
    result = {
        "observation_plan_digest": pdig,
        "plan_id": vplan["plan_id"],
        "records": records,
        "coverage": coverage,
        "findings": findings,
        "bounds_used": {
            "files": acct.files, "read_bytes": acct.read_bytes,
            "hash_bytes": acct.hash_bytes, "findings": len(findings),
        },
        "consistency": {
            "snapshot": "not_claimed",
            "mutation_detection": "per-file double-read",
            "residual_toctou": True,
        },
        "authority": {
            "self_authorizing": False,
            "operational_authority": "none",
            "publication_authority": "none",
        },
    }
    raw = canonical_json_bytes(result)
    if len(raw) > BOUNDS.RESULT:
        raise ObserveRefused("OBSERVATION_LIMIT",
                             "serialized result bound exceeded")
    return result


def records_jsonlines(result: dict) -> bytes:
    """Deterministic session serialization (sorted record order = seq)."""
    return canonical_json_bytes(result)
