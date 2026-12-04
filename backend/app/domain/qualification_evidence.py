"""U-5d-0b Phase beta-3-C-III — bounded synthetic qualification
evidence custody, publication and verification layer (Alternative D+).

Constructs, publishes, retrieves and observationally reconciles bounded
synthetic qualification evidence records in an isolated caller-supplied
filesystem namespace. A record binds a historical C-I synthetic result
to a subject and a caller-declared evaluation attempt under
``qual-record/v0``. Publication is create-only: a committed record is
never overwritten, adopted, repaired or rewritten.

Internal dependency (ratified Stage-A Q2): this module reuses accepted
pure C-I helpers — exact-type normalization, canonicalization,
domain-separated digests, the ``qual-subject/v0`` subject identity —
via explicit static import from ``app.domain.qualification``, and the
accepted C-II ``_verify_result_integrity`` verifier via explicit static
import from ``app.domain.qualification_applicability``. The dependency
direction is strictly C-III -> C-II -> C-I; no accepted production
source is modified and no mutable policy state is imported.

A stored record asserts INTERNAL CONTENT CONSISTENCY ONLY. It is not
authenticated issuance, not proof that C-I executed at any historical
time, not evidence that a real runtime was measured, not actual
operational qualification and not production authorization. Every
record is permanently classified ``evidence_class: "synthetic"``.
Provenance limitation G1-R1 remains open.

Filesystem semantics are Windows-first local create-only semantics:
exclusive-create lock, temp-file write with flush, exclusive atomic
link as the single logical commit point, bounded reads independent of
reported size, and fail-closed refusal on unsupported filesystem
behavior. No ledger, no mutable index, no production consumer.

Non-activation declarations (preserved on every result path):

    production_trust: false
    execution_eligible: false
    operational_qualification: "unestablished"
    trusted_enrollment: "unestablished"
    installation_publication: "not_performed"
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from app.domain.qualification import (
    EVALUATOR_VERSION,
    MAX_INPUT_BYTES,
    MAX_INT,
    NON_ACTIVATION,
    Refusal,
    _canon,
    _digest,
    _norm,
    _refuse,
    _subject_key,
)
from app.domain.qualification_applicability import (
    _verify_result_integrity,
)

EVID_VERSION = "evidence/0.1"
EVID_CONTRACT = "qual-evid/v0"
RECORD_CONTRACT = "qual-record/v0"
ATTEMPT_CONTRACT = "qual-attempt/v0"
RECORD_SCHEMA = "v0"
NS_DIR = "qual-records"

# ---- C-III-specific bounds (ratified Stage-A table) -------------------------
MAX_RECORD_BYTES = 131072           # single committed record file
MAX_AGGREGATE_BYTES = 67108864      # committed + temp + foreign physical
MAX_DIR_ENTRIES = 4096            # namespace listing bound
MAX_OBS_GROUPS = 8                # observation_context groups
MAX_ATTEMPTS_PER_SUBJECT = 256    # bounded attempt-prefix scan

# Windows FILE_ATTRIBUTE_REPARSE_POINT — covers symlinks, junctions and
# any other reparse-carrying ancestor or namespace component.
_REPARSE_BIT = 0x400

_REQUIRED_RECORD_FIELDS = (
    "contract", "schema_version", "evidence_class",
    "subject", "subject_key",
    "attempt", "attempt_key",
    "result", "result_key",
    "profile_digest", "policy_id",
    "non_activation", "record_key",
)
_OPTIONAL_RECORD_FIELDS = ("observation_context", "metadata")
_CANCEL_STAGES = ("before_temp", "before_commit", "after_commit")
_HEX = frozenset("0123456789abcdef")


# ---- pure helpers ------------------------------------------------------------

def _unsafe_component(name) -> bool:
    """Pure path-component check: separators, traversal and empty names
    are never valid record-namespace components."""
    return (not isinstance(name, str) or name in ("", ".", "..")
            or "/" in name or "\\" in name or "\x00" in name)


def _reparse_flag(attrs) -> bool:
    """Pure reparse-attribute check — accepts a raw st_file_attributes
    integer so simulated coverage needs no privileged filesystem."""
    return bool(int(attrs) & _REPARSE_BIT)


def _key_hex(key) -> str:
    """Validate 'sha256:' + 64 lowercase hex and return the hex body."""
    if not isinstance(key, str) or len(key) != 71 \
            or not key.startswith("sha256:") \
            or any(c not in _HEX for c in key[7:]):
        _refuse("KEY_MALFORMED")
    return key[7:]


def _attempt_key(subject_key: str, attempt: dict) -> str:
    body = {
        "subject_key": subject_key,
        "attempt_seq": attempt["attempt_seq"],
        "evaluator": EVALUATOR_VERSION,
    }
    if "attempt_label" in attempt:
        body["attempt_label"] = attempt["attempt_label"]
    return _digest(ATTEMPT_CONTRACT, body)


def _record_key(record: dict) -> str:
    """Full record identity — binds every canonical field except its
    own digest field. No recursive self-digest."""
    body = {k: v for k, v in record.items() if k != "record_key"}
    return _digest(RECORD_CONTRACT, body)


def _capacity_check(entries: int, existing_bytes: int,
                    projected_new: int):
    """Pure physical-capacity projection — counts EVERY namespace entry
    (committed, temporary, foreign), not just parseable records."""
    if entries > MAX_DIR_ENTRIES:
        _refuse("BOUND_DIR_ENTRIES")
    if existing_bytes + projected_new > MAX_AGGREGATE_BYTES:
        _refuse("CAPACITY")


# ---- bounded input custody ---------------------------------------------------

def _snap_norm(raw) -> dict:
    if type(raw) is not dict:
        _refuse("INPUT_NOT_MAPPING")
    oc = raw.get("observation_context")
    if type(oc) is dict and len(oc) > MAX_OBS_GROUPS:
        _refuse("BOUND_EVIDENCE_ITEMS")
    md = raw.get("metadata")
    if type(md) is dict and len(md) > MAX_OBS_GROUPS:
        _refuse("BOUND_EVIDENCE_ITEMS")
    budget = {"work": 0, "nodes": 0, "active": set()}
    out = _norm(raw, 0, budget)
    if len(_canon(out).encode("utf-8")) > MAX_INPUT_BYTES:
        _refuse("BOUND_INPUT")
    return out


def _validate_record(rec) -> dict:
    """Closed-schema validation + recomputed-identity verification.

    A consistent record is internally coherent only — never
    authenticated. Recomputed digests establish content consistency,
    not provenance.
    """
    if not isinstance(rec, dict):
        _refuse("INPUT_NOT_MAPPING")
    for f in _REQUIRED_RECORD_FIELDS:
        if f not in rec:
            _refuse("REQUIRED_FIELD")
    allowed = set(_REQUIRED_RECORD_FIELDS) | set(_OPTIONAL_RECORD_FIELDS)
    for f in rec:
        if f not in allowed:
            _refuse("UNKNOWN_FIELD")
    if rec["contract"] != RECORD_CONTRACT:
        _refuse("SCHEMA_UNSUPPORTED")
    if rec["schema_version"] != RECORD_SCHEMA:
        _refuse("SCHEMA_UNSUPPORTED")
    if rec["evidence_class"] != "synthetic":
        _refuse("EVIDENCE_CLASS_INVALID")
    if rec["non_activation"] != NON_ACTIVATION:
        _refuse("NON_ACTIVATION_INVALID")

    subject = rec["subject"]
    if not isinstance(subject, dict):
        _refuse("SUBJECT_MALFORMED")
    if rec["subject_key"] != _subject_key(subject):
        _refuse("SUBJECT_MISMATCH")
    _key_hex(rec["subject_key"])

    attempt = rec["attempt"]
    if not isinstance(attempt, dict):
        _refuse("ATTEMPT_MALFORMED")
    seq = attempt.get("attempt_seq")
    if type(seq) is not int or seq < 1 or seq > MAX_INT:
        _refuse("ATTEMPT_MALFORMED")
    if "attempt_label" in attempt \
            and not isinstance(attempt["attempt_label"], str):
        _refuse("ATTEMPT_MALFORMED")
    for f in attempt:
        if f not in ("attempt_seq", "attempt_label"):
            _refuse("UNKNOWN_FIELD")
    _key_hex(rec["attempt_key"])
    if rec["attempt_key"] != _attempt_key(rec["subject_key"], attempt):
        _refuse("ATTEMPT_MISMATCH")

    try:
        _verify_result_integrity(rec["result"])
    except (KeyError, TypeError):
        # The C-II verifier's adapter indexes adapter-required result
        # fields (e.g. profile_id) that are not in its own required-field
        # list: on malformed historical input it can raise rather than
        # refuse. Translate to the controlled refusal class the record
        # schema requires — never let a raw defect escape to callers.
        _refuse("RESULT_INVALID")
    _key_hex(rec["result_key"])
    if rec["result_key"] != rec["result"]["result_key"]:
        _refuse("RESULT_INVALID")
    if rec["result"]["subject_key"] != rec["subject_key"]:
        _refuse("SUBJECT_MISMATCH")
    if rec["profile_digest"] != rec["result"]["profile_digest"]:
        _refuse("RESULT_INVALID")
    if rec["policy_id"] != rec["result"]["policy_id"]:
        _refuse("RESULT_INVALID")

    _key_hex(rec["record_key"])
    if rec["record_key"] != _record_key(rec):
        _refuse("RECORD_KEY_MISMATCH")
    return rec


# ---- filesystem containment --------------------------------------------------

def _component_attrs(path: Path) -> int:
    """Windows reparse attribute of one component; 0 where the
    attribute is unavailable (non-Windows) — islink still applies."""
    try:
        st = os.lstat(path)
    except OSError:
        _refuse("CONTAINMENT")
    return getattr(st, "st_file_attributes", 0)


def _resolve_namespace(root, create: bool = False) -> Path:
    """Containment-checked namespace path. Every ancestor component
    from the caller-supplied root through the namespace directory must
    be a real directory, not a symlink and not a reparse point.
    ``create`` is set only by publication — read-only paths never
    create the namespace."""
    if not isinstance(root, (str, os.PathLike)):
        _refuse("ROOT_MALFORMED")
    try:
        base = Path(root)
        if _unsafe_component(base.name):
            _refuse("TRAVERSAL")
        resolved = base.resolve()
    except (OSError, ValueError):
        _refuse("ROOT_MALFORMED")
    if not resolved.is_absolute():
        _refuse("ROOT_MALFORMED")
    node = Path(resolved.anchor)
    parts = resolved.relative_to(resolved.anchor).parts
    for comp in parts:
        if _unsafe_component(comp):
            _refuse("TRAVERSAL")
        node = node / comp
        try:
            if os.path.islink(node) or _reparse_flag(
                    _component_attrs(node)) or not node.is_dir():
                _refuse("CONTAINMENT")
        except OSError:
            _refuse("CONTAINMENT")
    ns = resolved / NS_DIR
    if not ns.exists() and create:
        # Race-tolerant creation: a competing publisher may create the
        # legitimate directory between the observation above and this
        # call — exist_ok tolerates that; an existing NON-directory
        # still raises FileExistsError and falls through to refusal.
        try:
            ns.mkdir(exist_ok=True)
        except FileExistsError:
            pass
        except OSError:
            _refuse("CONTAINMENT")
    # Unconditional post-observation containment revalidation — a
    # substituted file, symlink or reparse point is never adopted as
    # the namespace, and a creation that leaves nothing usable fails
    # closed. Revalidation bounds the observable window; it does not
    # claim to eliminate all filesystem races.
    if not ns.exists():
        if create:
            _refuse("CONTAINMENT")
    elif os.path.islink(ns) or _reparse_flag(
            _component_attrs(ns)) or not ns.is_dir():
        _refuse("CONTAINMENT")
    return ns


# ---- namespace observation (read-only) ----------------------------------------

_TMP_SUFFIX = ".tmp"
_LOCK_NAME = ".lock"


def _classify_entry(name: str) -> str:
    if name == _LOCK_NAME:
        return "lock"
    if name.startswith(".") and name.endswith(_TMP_SUFFIX):
        return "orphan_tmp"
    if name.endswith(".json") and "--" in name:
        return "record"
    return "foreign"


def _scan_namespace(ns: Path) -> dict:
    """Bounded read-only namespace listing: classify each physical
    entry. Never repairs, adopts, deletes or mutates."""
    out = {"record": [], "foreign": [], "orphan_tmp": [],
           "lock_present": False, "entries": 0}
    try:
        it = list(ns.iterdir())
    except OSError:
        _refuse("NAMESPACE_INACCESSIBLE")
    if len(it) > MAX_DIR_ENTRIES:
        _refuse("BOUND_DIR_ENTRIES")
    out["entries"] = len(it)
    for p in it:
        kind = _classify_entry(p.name)
        if kind == "lock":
            out["lock_present"] = True
        else:
            out[kind].append(p)
    return out


def _bounded_read(path: Path) -> bytes:
    """Read bounded independently of stat-reported size."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read(MAX_RECORD_BYTES + 1)
    except OSError:
        _refuse("READ_FAILED")
    if len(raw) > MAX_RECORD_BYTES:
        _refuse("BOUND_RECORD")
    return raw


def _parse_record(raw: bytes) -> dict:
    try:
        obj = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        _refuse("RECORD_MALFORMED")
    if not isinstance(obj, dict):
        _refuse("RECORD_MALFORMED")
    budget = {"work": 0, "nodes": 0, "active": set()}
    return _norm(obj, 0, budget)


# ---- publication -------------------------------------------------------------

def _envelope(**kw) -> dict:
    out = {"contract": EVID_CONTRACT, "evidence_version": EVID_VERSION}
    out.update(kw)
    out["non_activation"] = dict(NON_ACTIVATION)
    return out


def publish_record(root, raw_record, cancel_at=None) -> dict:
    """Create-only bounded publication of a synthetic evidence record.

    Legal outcomes: published | verified_existing | committed |
    committed_unconfirmed | cancelled_before_commit | refused.
    A caller-declared ``cancel_at`` stage (None | before_temp |
    before_commit | after_commit) models deterministic cancellation —
    post-commit cancellation never removes or invalidates a committed
    record. Returns inspectable outcome envelopes; Refusals become
    refused outcomes rather than raising.
    """
    try:
        if cancel_at is not None and cancel_at not in _CANCEL_STAGES:
            _refuse("CANCEL_STAGE_INVALID")
        rec = _validate_record(_snap_norm(raw_record))
        rec_bytes = _canon(rec).encode("utf-8")
        if len(rec_bytes) > MAX_RECORD_BYTES:
            _refuse("BOUND_RECORD")

        ns = _resolve_namespace(root, create=True)
        attempt_hex = _key_hex(rec["attempt_key"])
        record_hex = _key_hex(rec["record_key"])
        final_name = "%s--%s.json" % (attempt_hex, record_hex)
        tmp_name = "." + record_hex + _TMP_SUFFIX
        final_path = ns / final_name
        tmp_path = ns / tmp_name
        lock_path = ns / _LOCK_NAME

        if cancel_at == "before_temp":
            return _envelope(publication="cancelled_before_commit",
                             cancel_stage="before_temp",
                             record_key=rec["record_key"],
                             attempt_key=rec["attempt_key"])

        # Exclusive-create lock: single bounded acquisition attempt.
        lock_fd = None
        committed = False
        try:
            try:
                lock_fd = os.open(str(lock_path),
                                  os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                _refuse("CONTENTION")
            except OSError:
                _refuse("UNSUPPORTED_FS")

            # Conflict + capacity reconciliation INSIDE the lock —
            # pre-lock observation alone cannot prevent a racing
            # same-attempt commit between scan and acquisition.
            scan = _scan_namespace(ns)
            # Attempt-conflict detection within the bounded namespace:
            # a committed record sharing this attempt prefix with a
            # different record identity is a divergent publication of
            # one attempt.
            attempt_files = 0
            for p in scan["record"]:
                att, _, rhex = p.name[:-5].partition("--")
                if att == attempt_hex:
                    attempt_files += 1
                    if attempt_files > MAX_ATTEMPTS_PER_SUBJECT:
                        _refuse("BOUND_ATTEMPTS")
                    if rhex != record_hex:
                        _refuse("ATTEMPT_CONFLICT")
            # Physical capacity: every namespace byte counts, committed
            # or foreign; projected postpublication includes the temp.
            existing = 0
            for kind in ("record", "foreign", "orphan_tmp"):
                for p in scan[kind]:
                    try:
                        existing += p.stat().st_size
                    except OSError:
                        _refuse("NAMESPACE_INACCESSIBLE")
            _capacity_check(scan["entries"] + 2, existing,
                            len(rec_bytes) * 2)

            try:
                fd = os.open(str(tmp_path),
                             os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                _refuse("CONTENTION")
            except OSError:
                _refuse("UNSUPPORTED_FS")
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(rec_bytes)
                    fh.flush()
                    os.fsync(fh.fileno())
            except OSError:
                _refuse("UNSUPPORTED_FS")

            if cancel_at == "before_commit":
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                return _envelope(publication="cancelled_before_commit",
                                 cancel_stage="before_commit",
                                 record_key=rec["record_key"],
                                 attempt_key=rec["attempt_key"])

            existing_target = final_path.exists()
            if existing_target:
                prior = _bounded_read(final_path)
                if prior == rec_bytes:
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
                    return _envelope(
                        publication="verified_existing",
                        record_key=rec["record_key"],
                        attempt_key=rec["attempt_key"],
                        path=NS_DIR + "/" + final_name)
                _refuse("CONFLICT")

            try:
                os.link(str(tmp_path), str(final_path))
            except FileExistsError:
                _refuse("CONFLICT")
            except OSError:
                _refuse("UNSUPPORTED_FS")
            committed = True
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

            # Post-publication bounded confirmation.
            confirmed = False
            try:
                confirmed = _bounded_read(final_path) == rec_bytes
            except Refusal:
                confirmed = False
            if not confirmed:
                return _envelope(
                    publication="committed_unconfirmed",
                    record_key=rec["record_key"],
                    attempt_key=rec["attempt_key"],
                    path=NS_DIR + "/" + final_name)
            if cancel_at == "after_commit":
                return _envelope(
                    publication="committed",
                    cancel_observed="post_commit",
                    record_key=rec["record_key"],
                    attempt_key=rec["attempt_key"],
                    path=NS_DIR + "/" + final_name)
            return _envelope(publication="published",
                             record_key=rec["record_key"],
                             attempt_key=rec["attempt_key"],
                             path=NS_DIR + "/" + final_name)
        finally:
            if lock_fd is not None:
                try:
                    os.close(lock_fd)
                except OSError:
                    pass
            if lock_fd is not None:
                try:
                    os.unlink(lock_path)
                except OSError:
                    pass
            if not committed:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
    except Refusal as r:
        return _envelope(publication="refused",
                         reasons=[r.reason])


# ---- read-only retrieval -----------------------------------------------------

def matches_name(rec: dict) -> str:
    return _key_hex(rec["attempt_key"]) + "--" \
        + _key_hex(rec["record_key"]) + ".json"


def _read_record_status(ns: Path, record_hex: str) -> dict:
    scan = _scan_namespace(ns)
    suffix = "--" + record_hex + ".json"
    matches = [p for p in scan["record"] if p.name.endswith(suffix)]
    if not matches:
        return {"retrieval": "absent"}
    try:
        raw = _bounded_read(matches[0])
        rec = _parse_record(raw)
        _validate_record(rec)
    except Refusal as r:
        if r.reason == "SCHEMA_UNSUPPORTED":
            return {"retrieval": "unsupported_version"}
        return {"retrieval": "corrupt", "detail": r.reason}
    att_hex = _key_hex(rec["attempt_key"])
    if matches[0].name != att_hex + "--" + record_hex + ".json":
        return {"retrieval": "corrupt", "detail": "ATTEMPT_MISMATCH"}
    return {"retrieval": "verified", "record": rec}


def read_record(root, record_key) -> dict:
    """Read-only retrieval and verification of one committed record.

    Statuses: verified | absent | corrupt | unsupported_version |
    refused. Observational only — no repair, adoption, deletion or
    mutation.
    """
    try:
        key_hex = _key_hex(record_key)
        ns = _resolve_namespace(root)
        if not ns.exists():
            return _envelope(retrieval="absent")
        status = _read_record_status(ns, key_hex)
        out = _envelope(**status)
        if status["retrieval"] == "verified":
            rec = status["record"]
            out["path"] = NS_DIR + "/" + matches_name(rec)
            out["record_key"] = rec["record_key"]
            out["attempt_key"] = rec["attempt_key"]
            out["subject_key"] = rec["subject_key"]
            out["result_key"] = rec["result_key"]
        return out
    except Refusal as r:
        return _envelope(retrieval="refused", reasons=[r.reason])


def reconcile_namespace(root) -> dict:
    """Observational reconciliation of the whole bounded namespace.

    Classifies every physical entry: committed-verified, corrupt,
    foreign, orphan temporary and lock presence. Report-only —
    never mutates.
    """
    try:
        ns = _resolve_namespace(root)
        if not ns.exists():
            return _envelope(reconciliation="evaluated",
                             namespace="absent",
                             committed=[], corrupt=[], foreign=[],
                             orphan_temp=[], lock_present=False,
                             entries=0)
        scan = _scan_namespace(ns)
        committed, corrupt = [], []
        for p in scan["record"]:
            try:
                raw = _bounded_read(p)
                rec = _parse_record(raw)
                _validate_record(rec)
                if matches_name(rec) != p.name:
                    corrupt.append({"name": p.name,
                                    "detail": "ATTEMPT_MISMATCH"})
                else:
                    committed.append({"name": p.name,
                                      "record_key": rec["record_key"],
                                      "attempt_key": rec["attempt_key"]})
            except Refusal as r:
                corrupt.append({"name": p.name, "detail": r.reason})
        return _envelope(
            reconciliation="evaluated",
            committed=committed, corrupt=corrupt,
            foreign=[p.name for p in scan["foreign"]],
            orphan_temp=[p.name for p in scan["orphan_tmp"]],
            lock_present=scan["lock_present"],
            entries=scan["entries"])
    except Refusal as r:
        return _envelope(reconciliation="refused", reasons=[r.reason])


__all__ = [
    "ATTEMPT_CONTRACT", "EVID_CONTRACT", "EVID_VERSION",
    "MAX_AGGREGATE_BYTES", "MAX_ATTEMPTS_PER_SUBJECT",
    "MAX_DIR_ENTRIES", "MAX_OBS_GROUPS", "MAX_RECORD_BYTES",
    "NS_DIR", "RECORD_CONTRACT", "RECORD_SCHEMA",
    "publish_record", "read_record", "reconcile_namespace",
]
