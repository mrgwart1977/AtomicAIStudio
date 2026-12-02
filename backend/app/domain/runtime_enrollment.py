"""renroll:v0 — explicit synthetic reference-to-generation enrollment.

Phase beta-3-B4-i. An isolated synthetic contract: an explicit,
authority-bound enrollment operation records that a specific verified
installation generation is the enrolled realization of a canonical
runtime reference under a declared policy — expressed as a single
authoritative, create-only, append-only filesystem event ledger.

NO production trust, NO execution eligibility, NO operational
qualification, NO actual trusted enrollment and NO production
publication semantics. Every envelope carries the preserved
non-activation declarations verbatim; the synthetic disposition is
reported only under the segregated ``synthetic_enrollment`` key.

The synthetic authority is an in-process, caller-supplied object —
exact-type validated like the integration coordinator requires. It is
NOT authenticated authority issuance, a credential, a signature check
or a defense against arbitrary in-process Python. Revocation inputs
are caller-supplied snapshots frozen at authority construction: an
absent entry is NOT proof of approval, and nothing arriving after
construction is observed.

Authoritative ledger layout under the caller-supplied enroll root::

    <enroll_root>/runtime-enroll/.enroll.lock          OS byte-range lock
    <enroll_root>/runtime-enroll/events/
        ev-<seq:08d>-<event_id tail 16 hex>.json       create-only events

Each event is the single authoritative artifact of its transition.
Publication = exclusive temporary write + fsync + create-only
os.link + post-publication identity/content verification (the rgen
publication-record discipline). Replay is a bounded deterministic
fold over the directory; completeness invariants are enforced on
read, never trusted from writer behavior.

Decisive transitions serialize under the module-global operation
mutex and the cross-process ``.enroll.lock``: fold, permit-
consumption, effective-enrollment, capacity, expiry, decisive
generation verification and publication all occur inside. The lock
protects LEDGER ordering only — it does not protect external
generation directories, and verification-to-execution custody is not
claimed. Generation verification consumes the public installation
revalidation boundary plus a bounded independent metadata read; the
acquisition foundation's provenance digest is carried verbatim as
opaque supporting evidence and is never recomputed here.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import secrets
import stat
import threading
import time
from pathlib import Path

from app.domain import runtime_installation as rti
from app.domain import runtime_reference as rr

RENROLL_VERSION = "renroll:v0"
CONTRACT = RENROLL_VERSION
AUTHORITY_CLASS = "synthetic_enrollment"

# Operation outcomes
S_ENROLLED = "enrolled"
S_REFUSED = "refused"
S_FAILED = "failed"
S_CANCELLED = "cancelled"
S_UNCERTAIN = "uncertain"
# Observational outcomes
S_VALID = "valid"
S_INVALID = "invalid"
S_RECONCILED = "reconciled"
# Event types — B4-i implements enroll only
EV_ENROLL = "enroll"
_SUPPORTED_EVENTS = frozenset({EV_ENROLL})
# Historical committed dispositions
D_ENROLLED = "enrolled"
D_SUPERSEDED = "superseded"
D_REVOKED = "revoked"
D_INVALIDATED = "invalidated"
# Segregated synthetic vocabulary (never folded into the preserved
# trusted_enrollment declaration)
SYNTH_NOT = "not_enrolled"
SYNTH_EN = "enrolled"
SYNTH_SUP = "superseded"
SYNTH_REV = "revoked"
SYNTH_INV = "invalidated"
# Identity prefixes
SUBJ_PREFIX = "enr-subj:"
INST_PREFIX = "enr-inst:"
EV_PREFIX = "enr-ev:"
POL_PREFIX = "enr-pol:"
PMT_PREFIX = "enr-pmt:"
AUTH_PREFIX = "enr-auth:"
OP_PREFIX = "op-"
# Permit operations supported in B4-i
OP_ENROLL = "enroll"
_SUPPORTED_OPS = frozenset({OP_ENROLL})

_NON_EXECUTABLE = {
    "production_trust": False,
    "execution_eligible": False,
    "operational_qualification": "unestablished",
    "trusted_enrollment": "unestablished",
    "installation_publication": "not_performed",
    "authority_class": AUTHORITY_CLASS,
}

# Representation-accounting bounds (not process-memory limits)
_MAX_REF_STRUCT_BYTES = 8 * 1024 ** 2      # integration parity
_MAX_POLICY_BYTES = 64 * 1024              # policy document
_MAX_PERMIT_BYTES = 8 * 1024               # permit structure
_MAX_META_NODES = 65536
_MAX_META_DEPTH = 48
_MAX_META_STRING = 1 << 20
_SCALAR_COST = 32
_CONTAINER_COST = 16
_MAX_PERMITS = 256
_MAX_REVOKED = 512
_MAX_EVENT_BYTES = 64 * 1024
_MAX_GEN_META = 64 * 1024
_MAX_EVENTS = 4096
_MAX_SUBJECT_EVENTS = 64
_MAX_REPLAY_BYTES = 32 * 1024 ** 2
_MAX_DIR_ENTRIES = 8192
_MAX_REFUSALS = 64
_MAX_REFUSAL_LEN = 160
_FOLD_CHECKPOINT = 256
_EVIDENCE_PAIRS = 64

_LOCK_FILE = ".enroll.lock"
_NAMESPACE = "runtime-enroll"
_EVENTS_DIR = "events"
_TMP_SUFFIX = ".tmp"
_EV_NAME_RE = re.compile(r"^ev-(\d{8})-([0-9a-f]{16})\.json$")
_GEN_ID_RE = re.compile(r"^gen-[0-9a-f]{64}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")

_PERMIT_FIELDS = frozenset({"authority_id", "nonce", "operation",
                            "subject_digest", "target_instance",
                            "not_after"})
_POLICY_FIELDS = frozenset({"contract", "record", "v",
                            "require_committed", "require_integrity",
                            "platform"})
_SUBJECT_FIELDS = frozenset({"contract", "reference_digest",
                             "generation_id", "selected", "omitted",
                             "policy_digest"})
_EVENT_FIELDS = frozenset({"contract", "seq", "event_id", "event_type",
                           "predecessor", "subject", "subject_digest",
                           "instance_id", "permit", "permit_digest",
                           "policy", "policy_digest", "authority_id",
                           "basis", "provenance", "operation",
                           "declarations"})

# Test seams — inert unless a test installs a callable
_TEST_SEAM = None
_TEST_SEAM_POINTS = frozenset({"pre_fold", "post_fold", "pre_write",
                               "pre_link", "post_link"})
_TEST_PLATFORM = None          # test override for os.name check


def _seam(point: str, **ctx) -> None:
    if _TEST_SEAM is not None and point in _TEST_SEAM_POINTS:
        _TEST_SEAM(point, **ctx)


class _Cancelled(Exception):
    pass


def _check_cancel(cancel_check) -> None:
    if cancel_check is None:
        return
    try:
        if cancel_check():
            raise _Cancelled
    except _Cancelled:
        raise
    except Exception as exc:
        if "Cancelled" in type(exc).__name__:
            raise _Cancelled
        raise


# ------------------------------------------------------------- custody


def _bounded_structure(obj, max_bytes=None):
    """Exact-type dispatch + cycle rejection + representation cost.
    Every visited node counts once against _MAX_META_NODES before any
    accumulation. Returns 'ok'|'cyclic'|'unsupported'|'over_bound'."""
    budget = [max_bytes] if max_bytes is not None else None
    nodes = [0]
    active = set()

    def walk(node, depth):
        nodes[0] += 1
        if nodes[0] > _MAX_META_NODES:
            return "over_bound"
        if depth > _MAX_META_DEPTH:
            return "over_bound"
        t = type(node)
        if t is dict:
            if id(node) in active:
                return "cyclic"
            if budget is not None:
                budget[0] -= _CONTAINER_COST + len(node)
            active.add(id(node))
            for k, v in node.items():
                if type(k) is not str:
                    active.discard(id(node))
                    return "unsupported"
                r = walk(v, depth + 1)
                if r != "ok":
                    active.discard(id(node))
                    return r
            active.discard(id(node))
            return "ok" if budget is None or budget[0] >= 0 else "over_bound"
        if t in (list, tuple):
            if id(node) in active:
                return "cyclic"
            if budget is not None:
                budget[0] -= _CONTAINER_COST + len(node)
            active.add(id(node))
            for v in node:
                r = walk(v, depth + 1)
                if r != "ok":
                    active.discard(id(node))
                    return r
            active.discard(id(node))
            return "ok" if budget is None or budget[0] >= 0 else "over_bound"
        if t is str:
            try:
                node.encode("utf-8")
            except UnicodeEncodeError:
                return "unsupported"
            if len(node) > _MAX_META_STRING:
                return "over_bound"
            if budget is not None:
                budget[0] -= _SCALAR_COST + len(node)
            return "ok" if budget is None or budget[0] >= 0 else "over_bound"
        if t is bool:
            pass
        elif t is int:
            if node < -(1 << 63) or node > (1 << 63) - 1:
                return "unsupported"
        elif t is float:
            if not math.isfinite(node):
                return "unsupported"
        elif node is None:
            pass
        else:
            return "unsupported"
        if budget is not None:
            budget[0] -= _SCALAR_COST
        return "ok" if budget is None or budget[0] >= 0 else "over_bound"

    return walk(obj, 0)


def _canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _is_str(v, bound=_MAX_META_STRING) -> bool:
    return type(v) is str and 0 < len(v) <= bound


def _is_hex64(v) -> bool:
    return type(v) is str and _HEX64.fullmatch(v) is not None


def _prefixed(v, prefix) -> bool:
    return type(v) is str and v.startswith(prefix) and \
        _is_hex64(v[len(prefix):])


class _DupKey(Exception):
    pass


def _no_dup(pairs):
    seen = set()
    out = {}
    for k, v in pairs:
        if k in seen:
            raise _DupKey
        seen.add(k)
        out[k] = v
    return out


def _read_bounded_json(path: Path, max_bytes: int):
    """Bounded metadata read: fstat size before read, strict parse,
    duplicate-key rejection. Returns (obj|None, why|None)."""
    try:
        fh = open(path, "rb")  # noqa: SIM115 — fstat-before-read, closed below
    except FileNotFoundError:
        return None, "absent"
    except OSError:
        return None, "unreadable"
    try:
        st = os.fstat(fh.fileno())
        if st.st_size > max_bytes:
            return None, "over_bound"
        raw = fh.read(max_bytes + 1)
    except OSError:
        return None, "unreadable"
    finally:
        fh.close()
    if len(raw) > max_bytes:
        return None, "over_bound"
    try:
        obj = json.loads(raw.decode("utf-8", "strict"),
                         object_pairs_hook=_no_dup)
    except _DupKey:
        return None, "duplicate_key"
    except (UnicodeDecodeError, ValueError):
        return None, "malformed"
    if _bounded_structure(obj) != "ok":
        return None, "structure_invalid"
    return obj, None


def _refusals(refusals: list, *codes) -> list:
    for c in codes:
        if len(refusals) < _MAX_REFUSALS:
            refusals.append(str(c)[:_MAX_REFUSAL_LEN])
    return refusals


def _env(result: dict) -> dict:
    out = dict(_NON_EXECUTABLE)
    out["contract"] = RENROLL_VERSION
    out.update(result)
    return out


def _op_env(op: dict, state: str, **extra) -> dict:
    out = {"ok": state in (S_ENROLLED, S_VALID, S_RECONCILED),
           "state": state,
           "refusals": op.get("refusals", []),
           "operation": {k: op.get(k) for k in sorted(op)
                         if k != "refusals"},
           "synthetic_enrollment": op.get("synthetic_enrollment",
                                          SYNTH_NOT)}
    out.update(extra)
    return _env(out)


def _refusal(op: dict, *codes):
    _refusals(op["refusals"], *codes)
    return _op_env(op, S_REFUSED)


def _failed(op: dict, cls: str):
    op["failure"] = {"class": "io", "code": cls}
    _refusals(op["refusals"], f"failure:{cls}")
    return _op_env(op, S_FAILED, failure=op["failure"])


def _cancelled(op: dict):
    _refusals(op["refusals"], "cancelled")
    return _op_env(op, S_CANCELLED)


# ----------------------------------------------------- identity layer


def subject_digest(subject: dict) -> str:
    return SUBJ_PREFIX + _sha(_canon(subject).encode())


def policy_digest(policy: dict) -> str:
    return POL_PREFIX + _sha(_canon(policy).encode())


def permit_digest(permit: dict) -> str:
    return PMT_PREFIX + _sha(_canon(
        {"contract": RENROLL_VERSION, "record": "permit",
         **permit}).encode())


def instance_digest(subject_d: str, permit_d: str) -> str:
    return INST_PREFIX + _sha(_canon(
        {"contract": RENROLL_VERSION, "record": "enrollment",
         "subject_digest": subject_d,
         "permit_digest": permit_d}).encode())


def authority_digest(label: str) -> str:
    return AUTH_PREFIX + _sha(_canon(
        {"contract": RENROLL_VERSION, "record": "authority",
         "label": label}).encode())


def _basis_digest(basis: dict) -> str:
    return _sha(_canon(basis).encode())


def _prov_digest(prov: dict) -> str:
    return _sha(_canon(prov).encode())


def event_digest(ev: dict) -> str:
    payload = {"policy_digest": ev["policy_digest"],
               "authority_id": ev["authority_id"],
               "basis_digest": _basis_digest(ev["basis"]),
               "provenance_digest": _prov_digest(ev["provenance"])}
    return EV_PREFIX + _sha(_canon(
        {"contract": RENROLL_VERSION, "record": "event",
         "seq": ev["seq"], "event_type": ev["event_type"],
         "predecessor": ev["predecessor"],
         "subject_digest": ev["subject_digest"],
         "instance_id": ev["instance_id"],
         "permit_digest": ev["permit_digest"],
         "payload": payload}).encode())


def default_policy() -> dict:
    """The single canonical B4-i policy document — deliberately
    narrow; no field may weaken a mandatory invariant."""
    return {"contract": RENROLL_VERSION, "record": "policy", "v": 1,
            "require_committed": True, "require_integrity": True,
            "platform": "windows_local"}


def _valid_policy(pol) -> tuple:
    if _bounded_structure(pol, _MAX_POLICY_BYTES) != "ok":
        return None, "policy_structure_invalid"
    if not isinstance(pol, dict) or \
            frozenset(pol) != _POLICY_FIELDS:
        return None, "policy_fields_unknown"
    if pol.get("contract") != RENROLL_VERSION:
        return None, "policy_contract_invalid"
    if pol.get("record") != "policy" or pol.get("v") != 1:
        return None, "policy_version_invalid"
    if pol.get("require_committed") is not True or \
            pol.get("require_integrity") is not True:
        return None, "policy_invariant_weakened"
    if pol.get("platform") != "windows_local":
        return None, "policy_platform_unsupported"
    return dict(pol), None


def _valid_permit(p) -> tuple:
    if _bounded_structure(p, _MAX_PERMIT_BYTES) != "ok":
        return None, "permit_structure_invalid"
    if not isinstance(p, dict) or frozenset(p) != _PERMIT_FIELDS:
        return None, "permit_fields_invalid"
    if not _prefixed(p.get("authority_id"), AUTH_PREFIX):
        return None, "permit_authority_invalid"
    if not _is_str(p.get("nonce"), 64):
        return None, "permit_nonce_invalid"
    if p.get("operation") not in _SUPPORTED_OPS:
        return None, "operation_not_permitted"
    if not _prefixed(p.get("subject_digest"), SUBJ_PREFIX):
        return None, "permit_subject_invalid"
    if p.get("target_instance") is not None and \
            not _prefixed(p["target_instance"], INST_PREFIX):
        return None, "permit_target_invalid"
    if type(p.get("not_after")) is not int:
        return None, "permit_expiry_invalid"
    return dict(p), None


class SyntheticEnrollmentAuthority:
    """In-process synthetic enrollment authority — exact-type checked,
    contents deep-frozen at construction. Permit recognition is exact
    canonical membership only; revocation snapshots are supplied once
    and never observe post-construction changes. NOT authenticated
    issuance and no in-process security boundary is claimed."""

    def __init__(self, authority_id, permits,
                 revoked_references=None, revoked_permits=None):
        if not _prefixed(authority_id, AUTH_PREFIX):
            raise ValueError("authority_id_invalid")
        self._authority_id = authority_id
        pf = set()
        for p in permits or ():
            if not isinstance(p, dict) or \
                    frozenset(p) != _PERMIT_FIELDS:
                raise ValueError("permit_fields_invalid")
            if p.get("authority_id") != authority_id:
                raise ValueError("permit_authority_mismatch")
            pf.add(_canon(p))
            if len(pf) > _MAX_PERMITS:
                raise ValueError("permits_over_bound")
        self._permits = frozenset(pf)
        rf, rp = set(), set()
        for d in revoked_references or ():
            if not _prefixed(d, "rref:v0:"):
                raise ValueError("revoked_reference_invalid")
            rf.add(d)
            if len(rf) > _MAX_REVOKED:
                raise ValueError("revoked_over_bound")
        for d in revoked_permits or ():
            if not _prefixed(d, PMT_PREFIX):
                raise ValueError("revoked_permit_invalid")
            rp.add(d)
            if len(rp) > _MAX_REVOKED:
                raise ValueError("revoked_over_bound")
        self._revoked_references = frozenset(rf)
        self._revoked_permits = frozenset(rp)
        self._snapshot_at = int(time.time())

    @property
    def authority_id(self) -> str:
        return self._authority_id

    @property
    def snapshot_at(self) -> int:
        return self._snapshot_at

    def permits(self, permit) -> bool:
        try:
            return _canon(permit) in self._permits
        except Exception:  # noqa: BLE001 — uncanonizable input is non-membership
            return False

    def is_revoked_reference(self, digest) -> bool:
        return digest in self._revoked_references

    def is_revoked_permit(self, digest) -> bool:
        return digest in self._revoked_permits


# ------------------------------------------------------------ locking


_LOCKS_GUARD = threading.Lock()
_ROOT_LOCKS: dict = {}            # canonical root -> file handle
_ACTIVE: set = set()              # canonical roots with active op
_OP_MUTEX = threading.Lock()      # same-process global op exclusion
_SUBJECT_LOCKS: dict = {}         # subject_digest -> threading.Lock


def _canonical_root(root) -> Path | None:
    try:
        p = Path(root).absolute()
    except (OSError, TypeError, ValueError):
        return None
    return p


def _reparse(path: Path) -> bool:
    try:
        return path.is_symlink() or path.is_junction()
    except OSError:
        return True


def _ancestor_reparse(path: Path) -> bool:
    cur = path
    for anc in [cur, *cur.parents]:
        if _reparse(anc):
            return True
    return False


_REPARSE_ATTR = 0x400                   # FILE_ATTRIBUTE_REPARSE_POINT


def _reparse_stat(st) -> bool:
    """True when a non-following stat result describes a reparse
    object — symlink, junction or any other reparse tag."""
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_file_attributes", 0) & _REPARSE_ATTR)


def _inspect_fs_object(path: Path) -> str:
    """Non-following filesystem object classification — the object at
    ``path`` itself is inspected, never resolved. Returns 'absent',
    'dir', 'file', 'reparse' (live target), 'reparse_dangling',
    'other' or 'inaccessible'. 'absent' is returned only when the
    object genuinely does not exist; an access error is never
    converted into absence."""
    try:
        st = path.lstat()
    except FileNotFoundError:
        return "absent"
    except OSError:
        return "inaccessible"
    if _reparse_stat(st):
        try:
            return "reparse" if path.exists() else "reparse_dangling"
        except OSError:
            return "inaccessible"
    if stat.S_ISDIR(st.st_mode):
        return "dir"
    if stat.S_ISREG(st.st_mode):
        return "file"
    return "other"


def _observe_namespace(er: Path):
    """Observational namespace classification — non-initializing and
    non-following. Returns (ns|None, cause|None): a namespace Path
    with cause None when safe to fold; cause 'absent' for a genuine
    point-in-time empty observation; otherwise the conservative
    uncertainty cause. The supplied root and its ancestors are
    assessed before traversal — an unsafe ancestor or an
    unclassifiable namespace is never silently reported as an
    ordinary absent ledger."""
    if _ancestor_reparse(er):
        return None, "namespace_unsafe"
    ns = er / _NAMESPACE
    cls = _inspect_fs_object(ns)
    if cls == "dir":
        return ns, None
    if cls == "absent":
        return None, "absent"
    if cls == "inaccessible":
        return None, "namespace_unreadable"
    return None, "namespace_unsafe"


def _lock_file_path(root: Path) -> Path:
    return root / _NAMESPACE / _LOCK_FILE


def _root_lock_acquire(root: Path, op: dict, create: bool = True):
    """Cross-process OS byte-range lock. Returns handle or None.
    With create=False the existing lock file is required; no namespace
    directory or lock file is ever created (observational callers).
    Non-following inspection precedes the open so a live-target or
    dangling reparse, directory substitution or unclassifiable object
    is refused — never followed or created through. After the open the
    handle is re-associated with the inspected path identity via
    device/inode comparison; a mismatch refuses and closes."""
    lf = _lock_file_path(root)
    if create:
        try:
            lf.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            return _failed(op, "enrollment_lock_unavailable"), None
    cls = _inspect_fs_object(lf)
    if cls == "absent":
        if not create:
            return _refusal(op, "enrollment_lock_absent"), None
    elif cls != "file":
        return _refusal(op, "enrollment_lock_unsafe"), None
    try:
        if create:
            fh = open(lf, "a+b")  # noqa: SIM115 — held open as the lock handle
        else:
            fh = open(lf, "r+b")  # noqa: SIM115 — existing lock only
    except FileNotFoundError:
        return _refusal(op, "enrollment_lock_absent"), None
    except OSError:
        return _failed(op, "enrollment_lock_unavailable"), None
    try:
        # opened-handle identity association — the handle must be a
        # regular file and must equal the identity now at the intended
        # path; this refuses check-to-open swaps and redirect-through
        # objects without claiming protection against arbitrary
        # external mutation after acquisition.
        fst = os.fstat(fh.fileno())
        post = lf.lstat()
        if not stat.S_ISREG(fst.st_mode) or _reparse_stat(post) or \
                (fst.st_dev, fst.st_ino) != (post.st_dev, post.st_ino):
            fh.close()
            return _refusal(op, "enrollment_lock_unsafe"), None
    except OSError:
        fh.close()
        return _failed(op, "enrollment_lock_unavailable"), None
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return _refusal(op, "enrollment_locked"), None
    except Exception:  # noqa: BLE001 — any lock-primitive failure is unsupported
        fh.close()
        return _failed(op, "enrollment_lock_unsupported"), None
    return None, fh


def _root_lock_release(root: Path, fh) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        fh.close()
    except OSError:
        pass


def reset_locks() -> dict:
    """Test seam — release all held root locks (process-local only).
    Refuses while an operation lease is active."""
    with _LOCKS_GUARD:
        if _ACTIVE:
            return _env({"ok": False, "state": S_REFUSED,
                         "refusals": ["active_operation"]})
        held = list(_ROOT_LOCKS.values())
        _ROOT_LOCKS.clear()
        _SUBJECT_LOCKS.clear()
    for fh in held:
        _root_lock_release(None, fh)
    return _env({"ok": True, "state": "reset", "refusals": []})


def release_root(enroll_root) -> dict:
    """Release the held lock for a root; refuses while an operation
    lease is active."""
    root = _canonical_root(enroll_root)
    if root is None:
        return _env({"ok": False, "state": S_REFUSED,
                     "refusals": ["enrollment_root_invalid"]})
    with _LOCKS_GUARD:
        if root in _ACTIVE:
            return _env({"ok": False, "state": S_REFUSED,
                         "refusals": ["active_operation"]})
        fh = _ROOT_LOCKS.pop(root, None)
    if fh is not None:
        _root_lock_release(root, fh)
    return _env({"ok": True, "state": "released", "refusals": []})


def _subject_lock(subject_d: str):
    with _LOCKS_GUARD:
        lk = _SUBJECT_LOCKS.get(subject_d)
        if lk is None:
            lk = threading.Lock()
            _SUBJECT_LOCKS[subject_d] = lk
        return lk


# ------------------------------------------------------------- ledger


def _events_dir(root: Path) -> Path:
    return root / _NAMESPACE / _EVENTS_DIR


def _fold(root: Path, cancel_check=None):
    """Bounded deterministic replay of the authoritative ledger.
    Returns (state|None, why|None, stats). state carries:
    events (seq-sorted), instances, permits_used, effective,
    subjects, seq_max, bytes_used, foreign, orphans, malformed."""
    st = {"events": [], "instances": {}, "permits_used": {},
          "effective": {}, "subjects": {}, "seq_max": 0,
          "bytes_used": 0, "foreign": [], "orphans": [],
          "malformed": []}
    ed = _events_dir(root)
    if not ed.is_dir():
        if ed.exists() or _reparse(ed):
            return None, "events_dir_unsafe", st
        return st, None, st          # empty ledger is valid
    if _reparse(ed):
        return None, "events_dir_reparse", st
    # Incremental bounded enumeration — every encountered entry counts
    # (events, temporaries, foreign and malformed names, directories);
    # enumeration aborts on the first entry beyond the ceiling instead
    # of materializing an arbitrarily large directory listing.
    cands = []
    try:
        for count, e in enumerate(ed.iterdir(), start=1):
            if count > _MAX_DIR_ENTRIES:
                return None, "ledger_scan_bound_exceeded", st
            name = e.name
            m = _EV_NAME_RE.fullmatch(name)
            if m:
                cands.append((int(m.group(1)), m.group(2), e))
            elif name.startswith("ev-") and name.endswith(_TMP_SUFFIX):
                st["orphans"].append(name)
            elif name.startswith("ev-"):
                st["malformed"].append(name)
            else:
                st["foreign"].append(name)
    except OSError:
        return None, "events_dir_unreadable", st
    st["foreign"].sort()
    st["orphans"].sort()
    st["malformed"].sort()
    evs = []
    for seq_name, tail, path in cands:
        if not path.is_file() or _reparse(path):
            return None, "ledger_event_unsafe", st
        obj, why = _read_bounded_json(path, _MAX_EVENT_BYTES)
        if why is not None:
            return None, f"ledger_event_malformed:{why}", st
        st["bytes_used"] += len(_canon(obj).encode())
        if st["bytes_used"] > _MAX_REPLAY_BYTES:
            return None, "ledger_replay_bytes_exceeded", st
        if frozenset(obj) != _EVENT_FIELDS:
            return None, "ledger_event_fields_invalid", st
        if obj["contract"] != RENROLL_VERSION:
            return None, "event_contract_unsupported", st
        if obj["event_type"] not in _SUPPORTED_EVENTS:
            return None, "event_type_unknown", st
        if type(obj["seq"]) is not int or obj["seq"] != seq_name:
            return None, "event_sequence_mismatch", st
        if type(obj["event_id"]) is not str or \
                not obj["event_id"].startswith(EV_PREFIX) or \
                obj["event_id"][-16:] != tail:
            return None, "event_identity_mismatch", st
        # identity recomputation — replay enforces, never trusts
        sd = subject_digest(obj["subject"])
        if sd != obj["subject_digest"] or \
                frozenset(obj["subject"]) != _SUBJECT_FIELDS:
            return None, "event_subject_invalid", st
        if policy_digest(obj["policy"]) != obj["policy_digest"] or \
                frozenset(obj["policy"]) != _POLICY_FIELDS:
            return None, "event_policy_invalid", st
        pd = permit_digest(obj["permit"])
        if pd != obj["permit_digest"] or \
                frozenset(obj["permit"]) != _PERMIT_FIELDS:
            return None, "event_permit_invalid", st
        if obj["instance_id"] != instance_digest(
                obj["subject_digest"], obj["permit_digest"]):
            return None, "event_instance_invalid", st
        if event_digest(obj) != obj["event_id"]:
            return None, "event_digest_mismatch", st
        # semantic cross-field consistency — correct digests alone do
        # not establish that the event's components agree with each
        # other under the supported schema
        _pv, pvw = _valid_policy(obj["policy"])
        if pvw is not None:
            return None, f"event_policy_semantics:{pvw}", st
        _pmv, pmw = _valid_permit(obj["permit"])
        if pmw is not None:
            return None, f"event_permit_semantics:{pmw}", st
        subj_v = obj["subject"]
        if subj_v.get("contract") != RENROLL_VERSION or \
                not _GEN_ID_RE.fullmatch(
                    subj_v.get("generation_id") or "") or \
                not _prefixed(subj_v.get("reference_digest"),
                              "rref:v0:") or \
                not _prefixed(subj_v.get("policy_digest"), POL_PREFIX) or \
                not isinstance(subj_v.get("selected"), list) or \
                not isinstance(subj_v.get("omitted"), list) or \
                not all(_is_str(s) for s in subj_v["selected"]) or \
                not all(_is_str(s) for s in subj_v["omitted"]):
            return None, "event_subject_semantics", st
        if subj_v["policy_digest"] != obj["policy_digest"]:
            return None, "event_subject_policy_mismatch", st
        if obj["permit"]["subject_digest"] != obj["subject_digest"]:
            return None, "event_permit_subject_mismatch", st
        if obj["permit"]["authority_id"] != obj["authority_id"]:
            return None, "event_permit_authority_mismatch", st
        evs.append(obj)
        if len(evs) > _MAX_EVENTS:
            return None, "ledger_event_count_exceeded", st
        if len(evs) % _FOLD_CHECKPOINT == 0:
            _check_cancel(cancel_check)
    evs.sort(key=lambda e: e["seq"])
    seen_seq, seen_ids = set(), set()
    for i, ev in enumerate(evs):
        if ev["seq"] in seen_seq or ev["event_id"] in seen_ids:
            return None, "ledger_conflict", st
        if ev["seq"] != i + 1:                    # genesis 1, contiguous
            return None, "ledger_incomplete", st
        seen_seq.add(ev["seq"])
        seen_ids.add(ev["event_id"])
        sd = ev["subject_digest"]
        chain = st["subjects"].setdefault(sd, [])
        if len(chain) >= _MAX_SUBJECT_EVENTS:
            return None, "ledger_subject_bound_exceeded", st
        pred = chain[-1] if chain else None
        if ev["predecessor"] != pred:
            return None, "ledger_predecessor_invalid", st
        chain.append(ev["event_id"])
        if ev["permit_digest"] in st["permits_used"]:
            return None, "ledger_permit_conflict", st
        if ev["instance_id"] in st["instances"]:
            return None, "ledger_instance_conflict", st
        rd = ev["subject"]["reference_digest"]
        prev = st["effective"].get(rd)
        if prev is not None:
            return None, "ledger_effective_conflict", st
        st["permits_used"][ev["permit_digest"]] = ev["instance_id"]
        st["instances"][ev["instance_id"]] = {
            "subject_digest": sd, "reference_digest": rd,
            "generation_id": ev["subject"]["generation_id"],
            "disposition": D_ENROLLED, "event_id": ev["event_id"],
            "event": ev}
        st["effective"][rd] = ev["instance_id"]
        st["events"].append(ev)
    st["seq_max"] = len(evs)
    return st, None, st


def _fsync_dir(path: Path) -> None:
    try:
        fh = os.open(str(path), os.O_RDONLY)
        try:
            os.fsync(fh)
        finally:
            os.close(fh)
    except OSError:
        pass


def _commit_event(ed: Path, ev: dict, serialized: bytes, nonce: str,
                  op: dict):
    """Single authoritative create-only publication: exclusive tmp,
    flush+fsync, os.link, post-link fstat-identity + byte compare.
    Returns {'state': 'committed'|'collision'|'unconfirmed', ...}."""
    tail = ev["event_id"][-16:]
    final = ed / f"ev-{ev['seq']:08d}-{tail}.json"
    tmp = ed / f"ev-{ev['seq']:08d}-{tail}.{nonce}.tmp"
    try:
        fh = open(tmp, "xb")  # noqa: SIM115 — held through write/fsync/rename
    except FileExistsError:
        return {"state": "collision", "cause": "tmp_exists"}
    except OSError as exc:
        return {"state": "unconfirmed", "cause": f"tmp_{exc.__class__.__name__}"}
    try:
        try:
            fh.write(serialized)
            fh.flush()
            os.fsync(fh.fileno())
        except OSError as exc:
            fh.close()
            try:
                os.unlink(tmp)
            except OSError:
                pass
            return {"state": "unconfirmed",
                    "cause": f"write_{exc.__class__.__name__}"}
        try:
            os.link(tmp, final)
        except FileExistsError:
            fh.close()
            try:
                os.unlink(tmp)
            except OSError:
                pass
            return {"state": "collision", "cause": "event_exists"}
        except OSError as exc:
            fh.close()
            try:
                os.unlink(tmp)
            except OSError:
                pass
            return {"state": "unconfirmed",
                    "cause": f"link_{exc.__class__.__name__}"}
        ident = os.fstat(fh.fileno())
        fh.close()
        _seam("post_link", tmp=str(tmp), final=str(final))
    finally:
        try:
            fh.close()
        except OSError:
            pass
    # post-publication verification: re-open the linked name and
    # require byte-identical content — never adopted merely because
    # bytes happen to match (identity is ours by fstat + link).
    try:
        st2 = os.stat(final)
        if (st2.st_dev, st2.st_ino) != (ident.st_dev, ident.st_ino):
            return {"state": "unconfirmed",
                    "cause": "post_commit_identity",
                    "cleanup": "tmp_retain"}
        if st2.st_size != len(serialized):
            return {"state": "unconfirmed",
                    "cause": "post_commit_size",
                    "cleanup": "tmp_retain"}
        with open(final, "rb") as rf:
            data = rf.read(len(serialized) + 1)
        if len(data) != len(serialized) or data != serialized:
            return {"state": "unconfirmed",
                    "cause": "post_commit_content",
                    "cleanup": "tmp_retain"}
    except OSError as exc:
        return {"state": "unconfirmed",
                "cause": f"post_commit_{exc.__class__.__name__}",
                "cleanup": "tmp_retain"}
    try:
        os.unlink(tmp)
    except OSError:
        return {"state": "committed", "cleanup": "tmp_retained"}
    _fsync_dir(ed)
    return {"state": "committed", "cleanup": "clean"}


# ------------------------------------------------------- root custody


def _platform_supported() -> bool:
    name = _TEST_PLATFORM if _TEST_PLATFORM is not None else os.name
    return name == "nt"


def _local_drive(root: Path) -> bool:
    """Windows local-filesystem check — os.name alone is not proof of
    local NTFS; UNC and mapped-remote drives are refused."""
    if os.name != "nt":
        return True
    try:
        import ctypes
        drive = str(root)[:3]
        if not drive.endswith("\\"):
            return False
        t = ctypes.windll.kernel32.GetDriveTypeW(drive)
        return t in (3, 6)     # DRIVE_FIXED | DRIVE_RAMDISK
    except (AttributeError, OSError):
        return False


def _volume_fs_name(root: Path):
    """Filesystem name of the volume containing root, or None when the
    query cannot be satisfied.  Pure query — creates no artifacts."""
    try:
        import ctypes
        volpath = ctypes.create_unicode_buffer(1024)
        if not ctypes.windll.kernel32.GetVolumePathNameW(
                str(root), volpath, 1024):
            return None
        fs = ctypes.create_unicode_buffer(1024)
        if not ctypes.windll.kernel32.GetVolumeInformationW(
                volpath.value, None, 0, None, None, None, fs, 1024):
            return None
        return fs.value or None
    except (AttributeError, OSError):
        return None


def _fs_supported(root: Path) -> bool:
    """B4-i publication policy: Windows-local NTFS only.  GetDriveTypeW
    identifies locality, not filesystem semantics — the volume's actual
    filesystem name is determined explicitly; FAT32/exFAT/ReFS and any
    undetermined filesystem are unsupported."""
    if os.name != "nt":
        return True                     # unreachable past the platform gate
    return _volume_fs_name(root) == "NTFS"


def _prepare_roots(enroll_root, install_root, op):
    er = _canonical_root(enroll_root)
    if er is None or str(er).startswith("\\\\") or \
            _ancestor_reparse(er):
        return _refusal(op, "enrollment_root_unsafe"), None, None
    if er.exists() and not er.is_dir():
        return _refusal(op, "enrollment_root_unsafe"), None, None
    ir = _canonical_root(install_root)
    if ir is None:
        return _refusal(op, "install_root_invalid"), None, None
    # ledger may never write into installation namespace
    try:
        re_r, re_i = os.path.realpath(er), os.path.realpath(ir)
        if re_r == re_i or re_r.startswith(re_i + os.sep) or \
                re_i.startswith(re_r + os.sep):
            return _refusal(op, "root_overlap"), None, None
    except OSError:
        return _refusal(op, "root_overlap"), None, None
    return None, er, ir


# ---------------------------------------------------------------- API


def enroll(ref, *, authority, permit, policy, install_root, enroll_root,
           generation_id, selection, cancel_check=None) -> dict:
    """Explicit synthetic enrollment: one authoritative create-only
    ledger event binding a verified generation to a canonical
    reference under policy + permit custody. Establishes NO actual
    trusted enrollment, qualification or execution eligibility."""
    op = {"nonce": OP_PREFIX + secrets.token_hex(8),
          "authority_class": AUTHORITY_CLASS,
          "refusals": [], "synthetic_enrollment": SYNTH_NOT}
    try:
        # ---- input custody: bounded exact-type walk before copies
        r = _bounded_structure(ref, _MAX_REF_STRUCT_BYTES)
        if r != "ok":
            return _refusal(op, f"reference_{r}")
        vres = rr.validate_reference(ref)
        if not vres.get("ok"):
            for c in vres.get("refusals", [])[:_MAX_REFUSALS]:
                _refusals(op["refusals"], f"reference_invalid:{c}")
            return _op_env(op, S_REFUSED)
        ref_owned = vres["reference"]
        ref_d = rr.reference_digest(ref_owned)
        _key, _flavor = ref_owned["runtime_key"], ref_owned["flavor"]
        op["reference_digest"] = ref_d
        # authority exact-type + ownership
        if authority is None:
            return _refusal(op, "authority_context_absent")
        if type(authority) is not SyntheticEnrollmentAuthority:
            op["authority"] = "unsupported"
            return _refusal(op, "authority_type_invalid")
        # policy normalization
        pol, why = _valid_policy(policy)
        if why is not None:
            return _refusal(op, why)
        pol = copy.deepcopy(pol)
        pol_d = policy_digest(pol)
        op["policy_digest"] = pol_d
        # permit normalization + binding
        pmt, why = _valid_permit(permit)
        if why is not None:
            return _refusal(op, why)
        pmt = copy.deepcopy(pmt)
        pmt_d = permit_digest(pmt)
        op["permit_digest"] = pmt_d
        if pmt["authority_id"] != authority.authority_id:
            return _refusal(op, "authority_binding_mismatch")
        if not isinstance(generation_id, str) or \
                not _GEN_ID_RE.fullmatch(generation_id):
            return _refusal(op, "generation_id_invalid")
        if _bounded_structure(selection) != "ok" or \
                type(selection) is not dict:
            return _refusal(op, "selection_invalid")
        sel_owned = copy.deepcopy(selection)
        sel, omit, swhy = _selection_partition(ref_owned, sel_owned)
        if swhy is not None:
            return _refusal(op, swhy)
        subj = {"contract": RENROLL_VERSION, "reference_digest": ref_d,
                "generation_id": generation_id, "selected": sel,
                "omitted": omit, "policy_digest": pol_d}
        subj_d = subject_digest(subj)
        op["subject_digest"] = subj_d
        if pmt["subject_digest"] != subj_d:
            return _refusal(op, "subject_binding_mismatch")
        if pmt["operation"] != OP_ENROLL:
            return _refusal(op, "operation_not_permitted")
        # exact permit membership — structure alone never authorizes
        if not authority.permits(pmt):
            return _refusal(op, "permit_unmatched")
        if authority.is_revoked_reference(ref_d):
            return _refusal(op, "reference_revoked")
        if authority.is_revoked_permit(pmt_d):
            return _refusal(op, "permit_revoked")
        now = int(time.time())
        if now >= pmt["not_after"]:
            return _refusal(op, "permit_expired")
        _check_cancel(cancel_check)
        # roots + platform
        bad, er, ir = _prepare_roots(enroll_root, install_root, op)
        if bad is not None:
            return bad
        if not _platform_supported():
            return _refusal(op, "enrollment_platform_unsupported")
        if not _local_drive(er):
            return _refusal(op, "enrollment_root_remote")
        if not _fs_supported(er):
            return _refusal(op, "enrollment_filesystem_unsupported")
        # same-process global op mutex
        if not _OP_MUTEX.acquire(blocking=False):
            return _refusal(op, "enrollment_locked")
        subj_lk = _subject_lock(subj_d)
        acquired = False
        try:
            if not subj_lk.acquire(blocking=False):
                return _refusal(op, "enrollment_locked")
            acquired = True
            with _LOCKS_GUARD:
                if er in _ACTIVE:
                    return _refusal(op, "active_operation")
            lres, fh = _root_lock_acquire(er, op)
            if lres is not None:
                return lres
            try:
                with _LOCKS_GUARD:
                    _ACTIVE.add(er)
                try:
                    return _enroll_under_lock(
                        op, ref_owned, subj, subj_d, pmt, pmt_d,
                        pol, pol_d, authority, er, ir,
                        generation_id, cancel_check)
                finally:
                    with _LOCKS_GUARD:
                        _ACTIVE.discard(er)
            finally:
                _root_lock_release(er, fh)
        finally:
            if acquired:
                subj_lk.release()
            _OP_MUTEX.release()
    except _Cancelled:
        return _cancelled(op)
    except Exception as exc:                       # noqa: BLE001
        return _failed(op, type(exc).__name__)


def _enroll_under_lock(op, ref_owned, subj, subj_d, pmt, pmt_d,
                       pol, pol_d, authority, er, ir,
                       generation_id, cancel_check):
    """Authoritative transition — entirely inside the op mutex and
    the cross-process root lock."""
    _seam("pre_fold", root=str(er))
    state, why, _stats = _fold(er, cancel_check)
    if why is not None:
        return _refusal(op, why)
    # ---- permit consumption / idempotent exact retry
    existing_inst = state["permits_used"].get(pmt_d)
    inst_id = instance_digest(subj_d, pmt_d)
    if existing_inst is not None:
        if existing_inst == inst_id:
            op["synthetic_enrollment"] = SYNTH_EN
            ev = state["instances"][inst_id]["event"]
            return _op_env(op, S_ENROLLED, idempotent=True,
                           historical=True,
                           current_validity="not_established",
                           instance_id=inst_id, event=ev)
        return _refusal(op, "permit_consumed")
    if inst_id in state["instances"]:
        return _refusal(op, "enrollment_instance_conflict")
    # ---- reference-level effective enrollment invariant
    if subj["reference_digest"] in state["effective"]:
        return _refusal(op, "effective_enrollment_conflict")
    _seam("post_fold", events=len(state["events"]))
    _check_cancel(cancel_check)
    # ---- decisive generation verification under the lock
    gres = _verify_generation(ir, ref_owned, subj, generation_id,
                              op, cancel_check)
    if gres is not None:
        return gres
    basis = op.pop("_basis")
    prov = op.pop("_prov")
    # ---- event construction
    seq = state["seq_max"] + 1
    chain = state["subjects"].get(subj_d, [])
    ev = {"contract": RENROLL_VERSION, "seq": seq,
          "event_id": None, "event_type": EV_ENROLL,
          "predecessor": chain[-1] if chain else None,
          "subject": subj, "subject_digest": subj_d,
          "instance_id": inst_id, "permit": pmt,
          "permit_digest": pmt_d, "policy": pol,
          "policy_digest": pol_d,
          "authority_id": authority.authority_id,
          "basis": basis, "provenance": prov,
          "operation": op["nonce"],
          "declarations": dict(_NON_EXECUTABLE)}
    ev["event_id"] = event_digest(ev)
    serialized = _canon(ev).encode()
    # ---- projected capacity prechecks
    if len(serialized) > _MAX_EVENT_BYTES:
        return _refusal(op, "event_over_bound")
    if state["bytes_used"] + len(serialized) > _MAX_REPLAY_BYTES:
        return _refusal(op, "ledger_capacity_exceeded")
    if len(state["events"]) + 1 > _MAX_EVENTS:
        return _refusal(op, "ledger_capacity_exceeded")
    if len(chain) + 1 > _MAX_SUBJECT_EVENTS:
        return _refusal(op, "ledger_subject_capacity_exceeded")
    # ---- final expiry check immediately before publication
    if int(time.time()) >= pmt["not_after"]:
        return _refusal(op, "permit_expired")
    # ---- authoritative publication
    ed = _events_dir(er)
    try:
        ed.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return _failed(op, f"events_dir_{exc.__class__.__name__}")
    if not ed.is_dir() or _reparse(ed):
        return _refusal(op, "events_dir_unsafe")
    _seam("pre_write", path=str(ed))
    _check_cancel(cancel_check)
    _seam("pre_link", path=str(ed))
    rc = _commit_event(ed, ev, serialized, op["nonce"], op)
    if rc["state"] == "collision":
        return _refusal(op, "event_collision")
    if rc["state"] != "committed":
        op["uncertain_cause"] = rc["cause"]
        op["synthetic_enrollment"] = SYNTH_NOT
        return _op_env(op, S_UNCERTAIN,
                       uncertain_cause=rc["cause"],
                       reconciliation_required=True,
                       instance_id=inst_id, event_id=ev["event_id"])
    op["synthetic_enrollment"] = SYNTH_EN
    return _op_env(op, S_ENROLLED, idempotent=False,
                   instance_id=inst_id, event=ev)


def _selection_partition(ref_owned, selection) -> tuple:
    """Every declared component must be explicitly selected or
    omitted; required components cannot be omitted (the acquisition
    foundation's partition rule, applied to enrollment)."""
    arch = ref_owned["archives"]
    declared = {a["component"] for a in arch}
    for c in selection:
        if c not in declared:
            return None, None, "selection_component_unknown"
        if type(selection[c]) is not bool:
            return None, None, "selection_value_invalid"
    missing = declared - set(selection)
    if missing:
        return None, None, "selection_incomplete"
    sel, omit = [], []
    for a in arch:
        c = a["component"]
        if selection[c]:
            sel.append(c)
        else:
            if a["required"]:
                return None, None, "selection_required_omitted"
            omit.append(c)
    return sorted(sel), sorted(omit), None


def _verify_generation(ir, ref_owned, subj, generation_id, op,
                       cancel_check):
    """Decisive generation verification — public revalidate() for
    content integrity + bounded independent metadata read for the
    reference-derived inventory association."""
    res = rti.revalidate(ir, ref_owned["runtime_key"],
                         ref_owned["flavor"], generation_id,
                         cancel_check=cancel_check)
    if not isinstance(res, dict):
        return _failed(op, "generation_verification_invalid")
    if res.get("state") == "cancelled":
        raise _Cancelled
    if res.get("state") != "revalidated":
        for c in (res.get("refusals") or [])[:_MAX_REFUSALS]:
            _refusals(op["refusals"], c)
        return _op_env(op, S_REFUSED)
    gen_v = res.get("generation") or {}
    if gen_v.get("id") != generation_id or \
            not _is_str(gen_v.get("digest")):
        return _refusal(op, "generation_identity_invalid")
    if res.get("publication", {}).get("state") != "committed":
        return _refusal(op, "publication_not_committed")
    gref = res.get("reference") or {}
    if gref.get("digest") != subj["reference_digest"] or \
            gref.get("runtime_key") != ref_owned["runtime_key"] or \
            gref.get("flavor") != ref_owned["flavor"]:
        return _refusal(op, "generation_reference_mismatch")
    # bounded independent metadata read — descriptor association is
    # never inferred from the digest alone
    meta_path = ir / "runtime-gens" / ref_owned["runtime_key"] / \
        ref_owned["flavor"] / ".generations" / generation_id / \
        "_generation.json"
    if _ancestor_reparse(meta_path):
        return _refusal(op, "generation_meta_reparse")
    meta, why = _read_bounded_json(meta_path, _MAX_GEN_META)
    if why is not None:
        return _refusal(op, f"generation_meta_{why}")
    if meta.get("record") != "generation" or \
            meta.get("contract") != "rgen:v0" or \
            meta.get("generation_id") != generation_id:
        return _refusal(op, "generation_foreign")
    desc = meta.get("descriptor")
    if not isinstance(desc, dict):
        return _refusal(op, "generation_descriptor_invalid")
    if rti.generation_digest(desc) != meta.get("descriptor_digest"):
        return _refusal(op, "generation_descriptor_invalid")
    if rti.generation_id(desc) != generation_id:
        return _refusal(op, "generation_descriptor_invalid")
    # the independently observed descriptor must be the same canonical
    # identity the verification call revalidated — a structurally valid
    # post-verification substitution cannot enter the basis
    if meta.get("descriptor_digest") != gen_v["digest"]:
        return _refusal(op, "generation_descriptor_invalid")
    if desc.get("reference_digest") != subj["reference_digest"]:
        return _refusal(op, "generation_reference_mismatch")
    comp = desc.get("components") or {}
    if sorted(comp.get("selected") or []) != subj["selected"] or \
            sorted(comp.get("omitted") or []) != subj["omitted"]:
        return _refusal(op, "component_partition_mismatch")
    # reference-derived expected inventory vs persisted descriptor
    expected = {m["name"].casefold(): (m["size"], m["sha256"])
                for m in ref_owned["members"]
                if m["component"] in set(subj["selected"])}
    actual = {m["name"].casefold(): (m["size"], m["sha256"])
              for m in desc.get("members") or []
              if isinstance(m, dict)}
    if expected != actual:
        return _refusal(op, "member_inventory_mismatch")
    pub_rec_path = meta_path.parent.parent / \
        f"{generation_id}.published.json"
    prec, pwhy = _read_bounded_json(pub_rec_path, _MAX_GEN_META)
    if pwhy is not None or prec.get("record") != "publication" or \
            prec.get("committed") is not True or \
            prec.get("generation_id") != generation_id or \
            prec.get("descriptor_digest") != \
            meta.get("descriptor_digest"):
        return _refusal(op, "publication_record_invalid")
    op["_basis"] = {
        "descriptor_digest": meta["descriptor_digest"],
        "publication_record_digest":
            _sha(_canon(prec).encode()),
        "generation_id": generation_id,
        "runtime_key": ref_owned["runtime_key"],
        "flavor": ref_owned["flavor"],
        "member_count": len(actual),
        "revalidated_at": int(time.time())}
    prov = (meta.get("provenance") or {})
    op["_prov"] = {
        "acquisition_digest": prov.get("acquisition_digest"),
        "acquisition_authority":
            (prov.get("authority") or {}).get("association"),
        "association_class": (prov.get("authority") or {}).get("class")}
    return None


# -------------------------------------------------- observational API


def verify_enrollment(enroll_root, instance_id=None, *,
                      authority=None, install_root=None,
                      cancel_check=None) -> dict:
    """Observational: folds the ledger and reports the historical
    committed disposition plus a current-validity observation. Never
    mutates the ledger; an observation may report invalid or
    uncertain without committing anything."""
    op = {"nonce": OP_PREFIX + secrets.token_hex(8),
          "authority_class": AUTHORITY_CLASS, "refusals": []}
    try:
        er = _canonical_root(enroll_root)
        if er is None:
            return _refusal(op, "enrollment_root_invalid")
        # Observational calls never initialize enrollment artifacts: a
        # missing namespace is a non-mutating point-in-time observation;
        # an existing namespace requires its existing lock file for a
        # consistent snapshot — a missing or unusable lock is uncertain,
        # never repaired or created. Classification is non-following:
        # an unsafe ancestor, reparse artifact or unclassifiable
        # namespace is uncertainty, never an ordinary empty ledger.
        _ns, obs = _observe_namespace(er)
        if obs == "absent":
            if instance_id:
                return _op_env(op, S_INVALID,
                               synthetic_enrollment=SYNTH_NOT,
                               observation="instance_absent",
                               ledger_events=0)
            return _op_env(op, S_VALID, synthetic_enrollment=SYNTH_NOT,
                           observation="ledger_empty_or_unspecified",
                           ledger_events=0)
        if obs is not None:
            return _op_env(op, S_UNCERTAIN, uncertain_cause=obs)
        if not _OP_MUTEX.acquire(blocking=False):
            return _op_env(op, S_UNCERTAIN,
                           uncertain_cause="ledger_busy")
        try:
            lres, fh = _root_lock_acquire(er, op, create=False)
            if lres is not None:
                refs = lres.get("refusals") or []
                cause = (refs[-1] if refs else
                         (lres.get("failure") or {}).get("code",
                                                        "ledger_busy"))
                if cause == "enrollment_locked":
                    cause = "ledger_busy"
                return _op_env(op, S_UNCERTAIN, uncertain_cause=cause)
            try:
                state, why, _stats = _fold(er, cancel_check)
            finally:
                _root_lock_release(er, fh)
        finally:
            _OP_MUTEX.release()
        if why is not None:
            return _op_env(op, S_UNCERTAIN,
                           uncertain_cause=why)
        inst = (state["instances"].get(instance_id)
                if instance_id else None)
        if instance_id and inst is None:
            return _op_env(op, S_INVALID,
                           synthetic_enrollment=SYNTH_NOT,
                           observation="instance_absent",
                           ledger_events=len(state["events"]))
        target = inst if inst else None
        if target is None and instance_id is None:
            return _op_env(op, S_VALID,
                           synthetic_enrollment=SYNTH_NOT,
                           observation="ledger_empty_or_unspecified",
                           ledger_events=len(state["events"]),
                           effective={
                               k: v for k, v in
                               list(state["effective"].items())[:64]})
        validity = "current_integrity_not_observed"
        if install_root is not None and target is not None:
            subj = target["event"]["subject"]
            basis = target["event"]["basis"]
            res = rti.revalidate(
                install_root, basis["runtime_key"], basis["flavor"],
                subj["generation_id"], cancel_check=cancel_check)
            validity = ("match"
                        if isinstance(res, dict)
                        and res.get("state") == "revalidated"
                        else f"invalid:{res.get('state')}")
        rev = ("revocation_status_unknown" if authority is None
               else ("reference_revoked"
                     if authority.is_revoked_reference(
                         target["reference_digest"])
                     else "reference_not_revoked_in_snapshot"))
        op["synthetic_enrollment"] = SYNTH_EN
        return _op_env(op, S_VALID,
                       synthetic_enrollment=target["disposition"],
                       instance_id=instance_id,
                       subject_digest=target["subject_digest"],
                       historical_disposition=target["disposition"],
                       current_validity=validity,
                       revocation_observation=rev,
                       committed_event=target["event"],
                       ledger_events=len(state["events"]))
    except _Cancelled:
        return _cancelled(op)
    except Exception as exc:                       # noqa: BLE001
        return _failed(op, type(exc).__name__)


def reconcile_enrollments(enroll_root, *, cancel_check=None) -> dict:
    """Foundational observational reconciliation — bounded scan
    classification only. destructive_actions is always 0; nothing is
    adopted, repaired or deleted."""
    op = {"nonce": OP_PREFIX + secrets.token_hex(8),
          "authority_class": AUTHORITY_CLASS, "refusals": []}
    try:
        er = _canonical_root(enroll_root)
        if er is None:
            return _refusal(op, "enrollment_root_invalid")
        # Non-initializing observation — same contract as
        # verify_enrollment: missing namespace reports ledger_empty
        # without creating anything. Classification is non-following
        # and ancestor-safe, identical to verify_enrollment.
        _ns, obs = _observe_namespace(er)
        if obs == "absent":
            return _op_env(op, S_RECONCILED,
                           classifications=["ledger_empty"],
                           ledger_events=0,
                           destructive_actions=0,
                           automatic_adoption=False,
                           fold_error=None)
        if obs is not None:
            return _op_env(op, S_UNCERTAIN, uncertain_cause=obs)
        if not _OP_MUTEX.acquire(blocking=False):
            return _op_env(op, S_UNCERTAIN,
                           uncertain_cause="ledger_busy")
        try:
            lres, fh = _root_lock_acquire(er, op, create=False)
            if lres is not None:
                refs = lres.get("refusals") or []
                cause = (refs[-1] if refs else
                         (lres.get("failure") or {}).get("code",
                                                        "ledger_busy"))
                if cause == "enrollment_locked":
                    cause = "ledger_busy"
                return _op_env(op, S_UNCERTAIN, uncertain_cause=cause)
            try:
                _state, why, stats = _fold(er, cancel_check)
            finally:
                _root_lock_release(er, fh)
        finally:
            _OP_MUTEX.release()
        classes = []
        if not _events_dir(er).exists():
            classes.append("ledger_empty")
        for n in stats.get("foreign", []):
            classes.append("foreign_artifact")
        for n in stats.get("orphans", []):
            classes.append("orphaned_temporary")
        for n in stats.get("malformed", []):
            classes.append("malformed_event_name")
        if why is not None:
            classes.append(f"ledger_{why.split(':')[0]}")
        if not classes:
            classes.append("ledger_consistent")
        return _op_env(op, S_RECONCILED,
                       classifications=classes[:64],
                       ledger_events=len(stats.get("events", [])),
                       destructive_actions=0,
                       automatic_adoption=False,
                       fold_error=why)
    except _Cancelled:
        return _cancelled(op)
    except Exception as exc:                       # noqa: BLE001
        return _failed(op, type(exc).__name__)


__all__ = [
    "AUTHORITY_CLASS",
    "AUTH_PREFIX",
    "CONTRACT",
    "D_ENROLLED",
    "D_INVALIDATED",
    "D_REVOKED",
    "D_SUPERSEDED",
    "EV_ENROLL",
    "EV_PREFIX",
    "INST_PREFIX",
    "OP_ENROLL",
    "OP_PREFIX",
    "PMT_PREFIX",
    "POL_PREFIX",
    "RENROLL_VERSION",
    "SUBJ_PREFIX",
    "SYNTH_EN",
    "SYNTH_INV",
    "SYNTH_NOT",
    "SYNTH_REV",
    "SYNTH_SUP",
    "S_CANCELLED",
    "S_ENROLLED",
    "S_FAILED",
    "S_INVALID",
    "S_RECONCILED",
    "S_REFUSED",
    "S_UNCERTAIN",
    "S_VALID",
    "SyntheticEnrollmentAuthority",
    "authority_digest",
    "default_policy",
    "enroll",
    "event_digest",
    "instance_digest",
    "permit_digest",
    "policy_digest",
    "reconcile_enrollments",
    "release_root",
    "reset_locks",
    "subject_digest",
    "verify_enrollment",
]
