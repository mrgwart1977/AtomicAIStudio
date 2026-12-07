"""ECG shared authorization lineage (ecg-lineage/v1).

Immutable lineage-root identity, create-only root initialization, exact
parent-child binding and shared stop / unresolved-execution / revocation /
recovery / continuation record families. Leaf module: depends only on
publication + stdlib. Caller-supplied authority fields are form-validated
assertions; no authenticated owner provenance is claimed (G1-R1 held).

Layout under evidence_root:
    lineage/<root_id>/root.json                  create-only root descriptor
    lineage/<root_id>/root.lock                  shared coordination lock file
    lineage/<root_id>/children/<ns_id>.json      namespace binding records
    lineage/<root_id>/stops/<stop_id>.json       committed stop records
    lineage/<root_id>/revocations/<target>.json  revocation records
    lineage/<root_id>/continuations/<id>.json    prospective continuation grants
    lineage/<root_id>/recoveries/<cap_id>.json   scoped recovery capabilities
    lineage/<root_id>/recoveries/<cap_id>.used/<exec_id>.json  consumption
"""

from __future__ import annotations

import json
import msvcrt
import os
import threading
import time

from . import publication

LINEAGE_SCHEMA = "ecg-lineage/v1"

# Bounded lineage limits (H12 numeric bounds; derived, not arbitrary).
LINEAGE_DEPTH_BOUND = 8
LINEAGE_CHILDREN_BOUND = 64
LINEAGE_RECORDS_BOUND = 256
RECOVERY_CAPABILITIES_BOUND = 64
CONTINUATION_GRANTS_BOUND = 64
RECORD_BYTES_BOUND = 65536


class LineageError(Exception):
    """Base class for lineage failures."""


class LineageConflict(LineageError):
    """Create-only lineage record already exists; never reset."""


class LineageCorrupt(LineageError):
    """Missing, unreadable, oversized or malformed lineage state; fail closed."""


class LockTimeout(LineageError):
    """Bounded root-coordination acquisition timed out; not engaged."""


class LockRefused(LineageError):
    """Root-coordination lock path refused (reparse/substitution)."""


# ---------------------------------------------------------------------------
# Root coordination lock (ECG-R33-amend)
#
# Effective stop commitment and applicable revocation commitment serialize
# with covered process creation through the lineage root coordination domain:
# the same root.lock byte-range used by the launch fence. The machinery
# mirrors the OS-backed lock semantics in budget_ledger and deliberately lives
# in this leaf module so lineage acquires no dependency on budget_ledger
# (which already imports this module). Mutual exclusion derives from the OS
# byte-range lock itself: an overlapping byte-range lock on the same file
# conflicts across handles, including handles within one process. The
# per-path in-process guard only orders same-class acquisitions. Callers must
# not hold the root lock or any namespace lock when invoking engage_stop or
# revoke; a caller doing so receives a bounded LockTimeout, never silent
# blocking. No universal deadlock freedom is claimed.
# ---------------------------------------------------------------------------

_thread_guards: dict[str, threading.Lock] = {}
_thread_guards_meta = threading.Lock()
_LOCK_POLL = 0.05
LOCK_ACQUIRE_TIMEOUT_BOUND = 300.0


def _reparse(path: str) -> bool:
    try:
        if os.path.islink(path):
            return True
        attrs = getattr(os.lstat(path), "st_file_attributes", 0) or 0
        return bool(attrs & 0x400)
    except OSError:
        return False


def _thread_lock_for(path: str) -> threading.Lock:
    key = os.path.normcase(os.path.realpath(path))
    with _thread_guards_meta:
        lk = _thread_guards.get(key)
        if lk is None:
            lk = threading.Lock()
            _thread_guards[key] = lk
    return lk


class _RootLock:
    """Bounded OS byte-range lock on the lineage root.lock coordination file.

    Same semantics as the launch fence's lock: LK_NBLCK with bounded retry,
    post-acquire substitution check, release on close. The kernel releases
    the byte-range lock when the owning process's handle closes (including
    process termination); a dead holder self-recovers. Unsupported or
    uncertain locking fails closed.
    """

    def __init__(self, lock_path: str, timeout_seconds: float = 30.0):
        self._lock_path = lock_path
        self.timeout = max(
            0.1, min(LOCK_ACQUIRE_TIMEOUT_BOUND, float(timeout_seconds))
        )
        self._fh = None
        self._tlock = None
        self._held = False

    def _open_lockfile(self):
        """Open the lock file (create-only init of the lock file itself;
        never deleted or truncated)."""
        if _reparse(self._lock_path):
            raise LockRefused("lock path is reparse/symlink")
        try:
            return os.open(self._lock_path, os.O_RDWR)
        except FileNotFoundError:
            try:
                fd = os.open(self._lock_path, os.O_RDWR | os.O_CREAT | os.O_EXCL)
                os.write(fd, b"\0")
                os.lseek(fd, 0, os.SEEK_SET)
                return fd
            except FileExistsError:
                if _reparse(self._lock_path):
                    raise LockRefused("lock path became reparse") from None
                return os.open(self._lock_path, os.O_RDWR)
            except FileNotFoundError as e:
                raise LockRefused(
                    f"lineage root not initialized: {e}"
                ) from e

    def acquire(self) -> None:
        if self._held:
            raise LockRefused("lock already held by this object")
        tlock = _thread_lock_for(self._lock_path)
        deadline = time.monotonic() + self.timeout
        if not tlock.acquire(timeout=self.timeout):
            raise LockTimeout("in-process lock contention timeout")
        self._tlock = tlock
        try:
            fd = self._open_lockfile()
            try:
                while True:
                    try:
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise LockTimeout(
                                "cross-process lock contention timeout"
                            )
                        time.sleep(_LOCK_POLL)
                try:
                    held = os.fstat(fd)
                    onpath = os.stat(self._lock_path)
                except OSError as e:
                    raise LockRefused(f"lock stat failed: {e}") from e
                if (held.st_dev, held.st_ino) != (onpath.st_dev, onpath.st_ino):
                    raise LockRefused(
                        "lock file substituted during acquisition"
                    )
                if _reparse(self._lock_path):
                    raise LockRefused("lock path became reparse")
            except BaseException:
                os.close(fd)
                raise
            self._fh = fd
            self._held = True
        except BaseException:
            tlock.release()
            self._tlock = None
            raise

    def release(self) -> None:
        if not self._held:
            return
        try:
            try:
                os.lseek(self._fh, 0, os.SEEK_SET)
                msvcrt.locking(self._fh, msvcrt.LK_UNLCK, 1)
            except (OSError, AttributeError):
                pass
        finally:
            try:
                os.close(self._fh)
            except (OSError, AttributeError):
                pass
            self._fh = None
            self._held = False
            tlock, self._tlock = self._tlock, None
            if tlock is not None:
                tlock.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release()
        return False


def root_dir(root_real: str, root_id: str) -> str:
    return os.path.join(root_real, "lineage", root_id)


def root_lock_path(root_real: str, root_id: str) -> str:
    return os.path.join(root_dir(root_real, root_id), "root.lock")


def _sub(root_real: str, root_id: str, name: str) -> str:
    return os.path.join(root_dir(root_real, root_id), name)


def _read_record(path: str) -> dict:
    try:
        st = os.stat(path)
    except OSError as e:
        raise LineageCorrupt(f"unreadable lineage record {path}: {e}") from e
    if st.st_size > RECORD_BYTES_BOUND:
        raise LineageCorrupt(f"oversize lineage record {path}")
    try:
        with open(path, "rb") as f:
            data = json.loads(f.read().decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise LineageCorrupt(f"corrupt lineage record {path}: {e}") from e
    if not isinstance(data, dict):
        raise LineageCorrupt(f"non-object lineage record {path}")
    return data


def _publish_record(dest: str, record: dict, root_real: str) -> dict:
    body = json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")
    tmp = publication.create_temp(
        os.path.dirname(dest), "lin-", body, max_bytes=RECORD_BYTES_BOUND
    )
    try:
        return publication.publish_final(tmp, dest, root_real)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _enumerate_records(directory: str, bound: int = LINEAGE_RECORDS_BOUND) -> list:
    """Bounded enumeration of committed records. Missing directory = empty;
    inaccessible or oversize directories fail closed."""
    if not os.path.isdir(directory):
        return []
    try:
        names = sorted(os.listdir(directory))
    except OSError as e:
        raise LineageCorrupt(f"lineage enumeration failed {directory}: {e}") from e
    if len(names) > bound:
        raise LineageCorrupt(f"lineage record bound exceeded in {directory}")
    out = []
    for name in names:
        path = os.path.join(directory, name)
        if os.path.isdir(path):
            continue
        out.append(_read_record(path))
    return out


def init_root(
    root_real: str,
    root_id: str,
    authorization_id: str,
    authorization_digest: str,
    issued_by: str | None = None,
) -> dict:
    """Create-only lineage-root initialization. Repeated initialization
    raises LineageConflict and never resets state."""
    rdir = root_dir(root_real, root_id)
    if os.path.lexists(os.path.join(rdir, "root.json")):
        raise LineageConflict(f"lineage root already initialized: {root_id}")
    os.makedirs(rdir, exist_ok=True)
    for sub in ("children", "stops", "revocations", "continuations", "recoveries"):
        os.makedirs(os.path.join(rdir, sub), exist_ok=True)
    descriptor = {
        "schema": LINEAGE_SCHEMA,
        "root_id": root_id,
        "initial_authorization_id": authorization_id,
        "initial_authorization_digest": authorization_digest,
        "shared_obligations": True,
        "issued_by": issued_by,
        "created": time.time(),
    }
    _publish_record(os.path.join(rdir, "root.json"), descriptor, root_real)
    return descriptor


def load_root(root_real: str, root_id: str) -> dict:
    """Resolve + revalidate an initialized root. Missing or corrupt fails."""
    desc = _read_record(os.path.join(root_dir(root_real, root_id), "root.json"))
    if desc.get("schema") != LINEAGE_SCHEMA or desc.get("root_id") != root_id:
        raise LineageCorrupt("lineage root identity mismatch")
    return desc


def register_child(
    root_real: str,
    root_id: str,
    ns_id: str,
    authorization_id: str,
    authorization_digest: str,
    parent_authorization_id: str | None = None,
) -> dict:
    """Bind a namespace as a child of the root. Create-only; a child record
    naming a different authorization digest refuses."""
    record = {
        "schema": "ecg-lineage-child/v1",
        "root_id": root_id,
        "ns_id": ns_id,
        "authorization_id": authorization_id,
        "authorization_digest": authorization_digest,
        "parent_authorization_id": parent_authorization_id,
        "created": time.time(),
    }
    dest = os.path.join(_sub(root_real, root_id, "children"), f"{ns_id}.json")
    if os.path.lexists(dest):
        existing = _read_record(dest)
        if (
            existing.get("authorization_id") != authorization_id
            or existing.get("authorization_digest") != authorization_digest
        ):
            raise LineageCorrupt("child binding conflicts with committed record")
        raise LineageConflict("child already bound")
    return _publish_record(dest, record, root_real)


def load_children(root_real: str, root_id: str) -> list:
    return _enumerate_records(
        _sub(root_real, root_id, "children"), LINEAGE_CHILDREN_BOUND
    )


def load_stops(root_real: str, root_id: str) -> list:
    return _enumerate_records(_sub(root_real, root_id, "stops"))


def load_revocations(root_real: str, root_id: str) -> list:
    return _enumerate_records(_sub(root_real, root_id, "revocations"))


def load_continuations(root_real: str, root_id: str) -> list:
    return _enumerate_records(
        _sub(root_real, root_id, "continuations"), CONTINUATION_GRANTS_BOUND
    )


def load_recoveries(root_real: str, root_id: str) -> list:
    return _enumerate_records(
        _sub(root_real, root_id, "recoveries"), RECOVERY_CAPABILITIES_BOUND
    )


def engage_stop(
    root_real: str,
    root_id: str,
    stop_id: str,
    scope: str,
    reason: str,
    triggering_exec: str | None = None,
    issued_by: str | None = None,
    lock_timeout: float = 30.0,
) -> dict:
    """Publish a committed stop record (create-only). scope is 'lineage'
    or 'namespace:<ns_id>'. Engagement is permanent: no disengage exists.

    ECG-R33-amend: commitment serializes with covered process creation
    through the root coordination domain (root.lock). The lock is acquired
    only for the publication section, never for an execution lifetime;
    bounded acquisition raises LockTimeout/LockRefused, which are not
    engagement. Caller must not hold the root lock or any namespace lock."""
    if scope != "lineage" and not scope.startswith("namespace:"):
        raise LineageError(f"invalid stop scope {scope!r}")
    record = {
        "schema": "ecg-stop/v1",
        "stop_id": stop_id,
        "root_id": root_id,
        "scope": scope,
        "reason": reason,
        "triggering_exec": triggering_exec,
        "issued_by": issued_by,
        "created": time.time(),
    }
    dest = os.path.join(_sub(root_real, root_id, "stops"), f"{stop_id}.json")
    with _RootLock(root_lock_path(root_real, root_id), lock_timeout):
        return _publish_record(dest, record, root_real)


def revoke(
    root_real: str,
    root_id: str,
    target: str,
    issued_by: str | None = None,
    reason: str | None = None,
    lock_timeout: float = 30.0,
) -> dict:
    """Publish a non-retractable revocation record. target is an
    authorization_id, 'root', or 'namespace:<ns_id>'.

    ECG-R33-amend: commitment serializes with covered process creation
    through the root coordination domain, identical to engage_stop."""
    record = {
        "schema": "ecg-revocation/v1",
        "root_id": root_id,
        "target": target,
        "reason": reason,
        "issued_by": issued_by,
        "created": time.time(),
    }
    safe = target.replace(":", "-").replace("/", "-")
    dest = os.path.join(_sub(root_real, root_id, "revocations"), f"{safe}.json")
    with _RootLock(root_lock_path(root_real, root_id), lock_timeout):
        return _publish_record(dest, record, root_real)


def grant_continuation(
    root_real: str,
    root_id: str,
    grant_id: str,
    covers_scope: str,
    issued_by: str | None = None,
    not_valid_after: float | None = None,
) -> dict:
    """Publish a prospective continuation grant: the only mechanism that
    permits normal governed execution in a scope covered by a stop. The
    stop record is preserved; the grant declares what it supersedes."""
    record = {
        "schema": "ecg-continuation/v1",
        "grant_id": grant_id,
        "root_id": root_id,
        "covers_scope": covers_scope,
        "issued_by": issued_by,
        "not_valid_after": not_valid_after,
        "created": time.time(),
    }
    dest = os.path.join(
        _sub(root_real, root_id, "continuations"), f"{grant_id}.json"
    )
    return _publish_record(dest, record, root_real)


def grant_recovery(
    root_real: str,
    root_id: str,
    capability_id: str,
    covers_scope: str,
    permitted_operation: str,
    allowed_exec_ids: list,
    reconciles: list | None = None,
    issued_by: str | None = None,
    not_valid_after: float | None = None,
) -> dict:
    """Publish an exact non-transitive scoped recovery capability bound to
    named execution identities. Never clears a stop or replenishes an
    original budget."""
    if len(allowed_exec_ids) > 100:
        raise LineageError("recovery exec binding oversized")
    record = {
        "schema": "ecg-recovery/v1",
        "capability_id": capability_id,
        "root_id": root_id,
        "covers_scope": covers_scope,
        "permitted_operation": permitted_operation,
        "allowed_exec_ids": list(allowed_exec_ids),
        "reconciles": list(reconciles or []),
        "issued_by": issued_by,
        "not_valid_after": not_valid_after,
        "created": time.time(),
    }
    dest = os.path.join(
        _sub(root_real, root_id, "recoveries"), f"{capability_id}.json"
    )
    return _publish_record(dest, record, root_real)


def recovery_consumption_path(root_real: str, root_id: str, capability_id: str, exec_id: str) -> str:
    return os.path.join(
        _sub(root_real, root_id, "recoveries"),
        f"{capability_id}.used",
    ) + os.sep + f"{exec_id}.json"


def consume_recovery(
    root_real: str,
    root_id: str,
    capability_id: str,
    exec_id: str,
    ns_id: str,
) -> dict:
    """Single-use consumption marker for a recovery capability. A second
    consumption for the same capability conflicts (replay refused)."""
    used_dir = os.path.join(
        _sub(root_real, root_id, "recoveries"), f"{capability_id}.used"
    )
    os.makedirs(used_dir, exist_ok=True)
    record = {
        "schema": "ecg-recovery-use/v1",
        "capability_id": capability_id,
        "exec_id": exec_id,
        "ns_id": ns_id,
        "consumed": time.time(),
    }
    dest = os.path.join(used_dir, f"{exec_id}.json")
    return _publish_record(dest, record, root_real)


def recovery_consumed(root_real: str, root_id: str, capability_id: str) -> bool:
    used_dir = os.path.join(
        _sub(root_real, root_id, "recoveries"), f"{capability_id}.used"
    )
    if not os.path.isdir(used_dir):
        return False
    try:
        return bool(os.listdir(used_dir))
    except OSError as e:
        raise LineageCorrupt(f"recovery consumption enumeration failed: {e}") from e


def recovery_consumptions(
    root_real: str, root_id: str, capability_id: str
) -> list:
    """Read all existing consumption markers for a capability. Each
    marker records which execution consumed it; callers must apply
    ownership validation (a boolean cannot distinguish own-consumption
    from another operation's)."""
    used_dir = os.path.join(
        _sub(root_real, root_id, "recoveries"), f"{capability_id}.used"
    )
    if not os.path.isdir(used_dir):
        return []
    try:
        names = sorted(os.listdir(used_dir))
    except OSError as e:
        raise LineageCorrupt(
            f"recovery consumption enumeration failed: {e}"
        ) from e
    if len(names) > LINEAGE_RECORDS_BOUND:
        raise LineageCorrupt("recovery consumption bound exceeded")
    return [
        _read_record(os.path.join(used_dir, name)) for name in names
    ]


# ---------------------------------------------------------------------------
# CI inherited-eligibility family (ECG-R52, H3-II additive)
#
# Inherited-eligibility evidence lives at lineage root scope:
#     lineage/<root_id>/ci_eligibility/<eligibility_id>.json       grant
#     lineage/<root_id>/ci_eligibility/<eid>.used/<binding_id>.json use
# These helpers only resolve directories and enumerate committed records;
# publication decisions (grant, consumption, single-use) belong to the
# caller inside the root coordination domain.
# ---------------------------------------------------------------------------


def ci_eligibility_dir(root_real: str, root_id: str) -> str:
    return _sub(root_real, root_id, "ci_eligibility")


def ci_eligibility_path(root_real: str, root_id: str, eligibility_id: str) -> str:
    return os.path.join(
        ci_eligibility_dir(root_real, root_id), f"{eligibility_id}.json"
    )


def ci_eligibility_use_dir(root_real: str, root_id: str, eligibility_id: str) -> str:
    return os.path.join(
        ci_eligibility_dir(root_real, root_id), f"{eligibility_id}.used"
    )


def ci_eligibility_use_path(
    root_real: str, root_id: str, eligibility_id: str, binding_id: str
) -> str:
    return os.path.join(
        ci_eligibility_use_dir(root_real, root_id, eligibility_id),
        f"{binding_id}.json",
    )


def load_ci_eligibility(root_real: str, root_id: str) -> list:
    """Committed inherited-eligibility grants. Missing directory = none;
    use-marker directories are name entries, not grants."""
    return _enumerate_records(ci_eligibility_dir(root_real, root_id))


def ci_eligibility_consumptions(
    root_real: str, root_id: str, eligibility_id: str
) -> list:
    """All consumption markers for an eligibility grant. Callers must
    apply ownership validation (own-consumption vs another operation's)."""
    used_dir = ci_eligibility_use_dir(root_real, root_id, eligibility_id)
    if not os.path.isdir(used_dir):
        return []
    try:
        names = sorted(os.listdir(used_dir))
    except OSError as e:
        raise LineageCorrupt(
            f"eligibility consumption enumeration failed: {e}"
        ) from e
    if len(names) > LINEAGE_RECORDS_BOUND:
        raise LineageCorrupt("eligibility consumption bound exceeded")
    return [
        _read_record(os.path.join(used_dir, name)) for name in names
    ]


def reconcile_execution(
    ns_dir: str,
    exec_id: str,
    root_real: str,
    disposition: str = "reconciled",
    issued_by: str | None = None,
    note: str | None = None,
) -> dict:
    """Publish an independently authorized reconciliation record that
    resolves an unresolved execution obligation without erasing it."""
    rdir = os.path.join(ns_dir, "reconciliations")
    os.makedirs(rdir, exist_ok=True)
    record = {
        "schema": "ecg-reconciliation/v1",
        "resolves": exec_id,
        "disposition": disposition,
        "issued_by": issued_by,
        "note": note,
        "created": time.time(),
    }
    dest = os.path.join(rdir, f"{exec_id}.json")
    return _publish_record(dest, record, root_real)
