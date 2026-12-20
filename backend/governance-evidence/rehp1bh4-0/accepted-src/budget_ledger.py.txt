"""ECG budget ledger: explicit authorization namespaces, OS-backed
cross-process locking, atomic budget reservation and launch ownership.

Implements ECG-R1/R3 (bounded reservation), R9 (Windows OS-backed
file-handle locking via msvcrt.locking, in-process thread coordination,
no O_EXCL fallback, no automatic stale deletion, no automatic refunds),
R10 (authorization-budget namespace integrity), R13 (explicit create-only
namespace initialization), R14 (bounded physical evidence accounting) and
R15 (single launch owner; committed reservations are not reusable launch
permits).

Layout under evidence_root:
    namespaces/<ns_id>/namespace.json   create-only descriptor
    namespaces/<ns_id>/lock             lock file (OS-backed)
    namespaces/<ns_id>/reservations/<exec_id>.json
    namespaces/<ns_id>/terminal/<exec_id>.json
    namespaces/<ns_id>/receipts/<exec_id>.json
    namespaces/<ns_id>/outputs/<exec_id>/stdout, stderr
"""

from __future__ import annotations

import json
import msvcrt
import os
import secrets
import stat
import threading
import time
from dataclasses import dataclass, field

from . import execution_custody, lineage, publication

NS_SCHEMA = "ecg-ledger/v1"
_LOCK_POLL = 0.05

# Protected mandatory-record headroom (DEC-296; evolved under
# DEC-REHP-432: 6 x bounded-max record size for launch + invocation
# occurrence + exit observation + output capture + terminal + receipt).
MANDATORY_HEADROOM_BYTES = 6 * 65536


class LedgerError(Exception):
    """Base class for ledger failures."""


class NamespaceError(LedgerError):
    """Missing, corrupted, substituted or conflicting namespace."""


class InitializationConflict(LedgerError):
    """Namespace already exists; repeated init never resets state."""


class LockTimeout(LedgerError):
    """Bounded lock acquisition deadline reached."""


class LockRefused(LedgerError):
    """Lock integrity cannot be established (substitution/reparse)."""


class BudgetExhausted(LedgerError):
    """Committed reservations have reached the authorized budget."""


class DuplicateExecution(LedgerError):
    """An identical or conflicting execution identity exists."""


class CorruptState(LedgerError):
    """Unreadable or inconsistent committed state; fail closed."""


class CapacityExhausted(LedgerError):
    """Bounded physical evidence capacity would be exceeded."""


class ReplayRefused(LedgerError):
    """Attempt to launch from a stored record or a different operation."""


class StopEngaged(LedgerError):
    """A committed lineage/namespace stop covers this scope (ECG-R28)."""


class UnresolvedBlocked(LedgerError):
    """A durable unresolved execution obligation blocks the scope (ECG-R38)."""


class AuthorityExpired(LedgerError):
    """Authorization expired or inside the declared uncertainty window."""


class AuthorityRevoked(LedgerError):
    """A non-retractable revocation covers this authority scope."""


class LineageViolation(LedgerError):
    """Lineage binding, scope or record integrity failure."""


def namespace_id(authorization_id: str, authorization_digest: str) -> str:
    """Namespace identity binds authorization identity + content digest."""
    import hashlib

    h = hashlib.sha256(
        f"{authorization_id}|{authorization_digest}".encode("utf-8")
    ).hexdigest()
    return "ns-" + h[:16]


def namespace_dir(evidence_root: str, authorization_id: str, authorization_digest: str) -> str:
    return os.path.join(
        evidence_root, "namespaces", namespace_id(authorization_id, authorization_digest)
    )


def _reparse(path: str) -> bool:
    try:
        if os.path.islink(path):
            return True
        attrs = getattr(os.lstat(path), "st_file_attributes", 0) or 0
        return bool(attrs & 0x400)
    except OSError:
        return False


def _bounded_read_json(path: str, max_bytes: int = 65536) -> dict:
    try:
        st = os.stat(path)
    except OSError as e:
        raise CorruptState(f"unreadable record {path}: {e}") from e
    if st.st_size > max_bytes:
        raise CorruptState(f"oversize record {path}")
    try:
        with open(path, "rb") as f:
            data = json.loads(f.read().decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise CorruptState(f"corrupt record {path}: {e}") from e
    if not isinstance(data, dict):
        raise CorruptState(f"non-object record {path}")
    return data


def init_namespace(
    evidence_root: str,
    authorization_id: str,
    authorization_digest: str,
    budget: int,
    schema: str = NS_SCHEMA,
) -> dict:
    """ECG-R13: explicit create-only namespace initialization.

    Creates the namespace directory and immutable descriptor. Repeated
    initialization raises InitializationConflict and never resets budget
    or committed state. Distinguishes genuinely new initialization from
    missing/corrupted/substituted existing state. Does not claim protection
    against unrestricted external filesystem manipulation.
    """
    root_real = os.path.realpath(evidence_root)
    ns_dir = namespace_dir(root_real, authorization_id, authorization_digest)
    if _reparse(root_real):
        raise NamespaceError("evidence root is a reparse point")
    ns_parent = os.path.join(root_real, "namespaces")
    os.makedirs(ns_parent, exist_ok=True)
    if _reparse(ns_parent) or _reparse(ns_dir):
        raise NamespaceError("namespace path is a reparse point")

    desc_path = os.path.join(ns_dir, "namespace.json")
    if os.path.lexists(desc_path):
        # Existing descriptor: distinguish valid re-init (conflict, no
        # reset) from corrupted/substituted state (refuse, also no reset).
        try:
            _bounded_read_json(desc_path)
        except CorruptState as e:
            raise NamespaceError(f"existing namespace corrupted: {e}") from e
        raise InitializationConflict("namespace already initialized")

    os.makedirs(ns_dir, exist_ok=True)
    for sub in ("reservations", "terminal", "receipts", "outputs"):
        os.makedirs(os.path.join(ns_dir, sub), exist_ok=True)

    descriptor = {
        "schema": schema,
        "ns_id": namespace_id(authorization_id, authorization_digest),
        "authorization_id": authorization_id,
        "authorization_digest": authorization_digest,
        "evidence_root": root_real,
        "budget": budget,
        "filesystem": "local",
        "created": time.time(),
    }
    body = json.dumps(descriptor, sort_keys=True, separators=(",", ":")).encode()
    tmp = publication.create_temp(ns_dir, "nsdesc-", body, max_bytes=65536)
    try:
        pub = publication.publish_final(tmp, desc_path, root_real)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return {"ns_dir": ns_dir, "descriptor": descriptor, "published": pub}


def _load_namespace(ns_dir: str, authorization_id: str, authorization_digest: str) -> dict:
    """Resolve and revalidate an initialized namespace. Missing,
    inaccessible, corrupted, substituted or mismatched state refuses."""
    desc_path = os.path.join(ns_dir, "namespace.json")
    if not os.path.lexists(desc_path):
        raise NamespaceError("namespace not initialized")
    desc = _bounded_read_json(desc_path)
    expected_id = namespace_id(authorization_id, authorization_digest)
    checks = {
        "ns_id": expected_id,
        "authorization_id": authorization_id,
        "authorization_digest": authorization_digest,
    }
    for k, v in checks.items():
        if desc.get(k) != v:
            raise NamespaceError(f"namespace {k} mismatch")
    root_real = os.path.realpath(desc.get("evidence_root", ""))
    if os.path.realpath(ns_dir) != os.path.join(root_real, "namespaces", expected_id):
        raise NamespaceError("namespace root substitution")
    return desc


# ---------------------------------------------------------------------------
# OS-backed locking (ECG-R9)
# ---------------------------------------------------------------------------

_thread_guards: dict[str, threading.Lock] = {}
_thread_guards_meta = threading.Lock()


def _thread_lock_for(path: str) -> threading.Lock:
    key = os.path.normcase(os.path.realpath(path))
    with _thread_guards_meta:
        lk = _thread_guards.get(key)
        if lk is None:
            lk = threading.Lock()
            _thread_guards[key] = lk
    return lk


class NamespaceLock:
    """Windows OS-backed file-handle lock (msvcrt.locking LK_NBLCK) with
    in-process thread coordination and bounded acquisition.

    - The kernel releases the byte-range lock when the owning process'
      handle closes (including on process termination); a dead holder's
      lock self-recovers without any stale deletion.
    - A released/acquirable lock does NOT prove an execution never ran.
    - No O_EXCL fallback, no automatic deletion, no refunds.
    - Unsupported or uncertain locking semantics fail closed.
    """

    def __init__(
        self,
        ns_dir: str,
        timeout_seconds: float = 30.0,
        lock_path: str | None = None,
    ):
        self.ns_dir = ns_dir
        self.timeout = max(0.1, float(timeout_seconds))
        self._lock_path = (
            lock_path if lock_path is not None else os.path.join(ns_dir, "lock")
        )
        self._fh = None
        self._tlock = None
        self._held = False

    def _open_lockfile(self):
        """Open the lock file. It may be created here (create-only init of
        the lock file itself), but never deleted or truncated."""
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
                            raise LockTimeout("cross-process lock contention timeout")
                        time.sleep(_LOCK_POLL)
                # Post-acquire substitution check: the file we hold must be
                # the file at the lock path (same device + inode).
                try:
                    held = os.fstat(fd)
                    onpath = os.stat(self._lock_path)
                except OSError as e:
                    raise LockRefused(f"lock stat failed: {e}") from e
                if (held.st_dev, held.st_ino) != (onpath.st_dev, onpath.st_ino):
                    raise LockRefused("lock file substituted during acquisition")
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
            try:
                os.close(self._fh)
            except OSError:
                pass
        finally:
            self._fh = None
            self._held = False
            if self._tlock is not None:
                self._tlock.release()
                self._tlock = None

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()
        return False


# ---------------------------------------------------------------------------
# Evidence capacity accounting (ECG-R14)
# ---------------------------------------------------------------------------


def account_namespace(ns_dir: str, dir_entries_bound: int = 10000) -> dict:
    """Bounded walk of the namespace. Counts each directory NAME entry at
    least once and sums per-name file sizes (conservative overcount under
    hard links is documented and acceptable). Inaccessible entries refuse
    rather than counting as absent."""
    total_bytes = 0
    total_entries = 0
    stack = [ns_dir]
    while stack:
        d = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError as e:
            raise CorruptState(f"namespace enumeration failed: {e}") from e
        for ent in entries:
            total_entries += 1
            if total_entries > dir_entries_bound:
                raise CapacityExhausted("dir_entries bound exceeded")
            try:
                if ent.is_dir(follow_symlinks=False):
                    stack.append(ent.path)
                elif ent.is_file(follow_symlinks=False):
                    total_bytes += ent.stat(follow_symlinks=False).st_size
                else:
                    raise CorruptState(f"unexpected entry type {ent.path}")
            except OSError as e:
                raise CorruptState(f"namespace entry stat failed: {e}") from e
    return {"entries": total_entries, "bytes": total_bytes}


# ---------------------------------------------------------------------------
# Reservation + launch ownership (ECG-R1/R3/R15)
# ---------------------------------------------------------------------------


@dataclass
class LaunchOwnership:
    """Single-use in-memory launch permit. Exists only for the operation
    that committed the reservation; a stored reservation file is never a
    token. Not serializable by design."""

    ns_dir: str
    exec_id: str
    operation_nonce: str = field(default_factory=lambda: secrets.token_hex(16))
    _consumed: bool = field(default=False, repr=False)

    def consume(self, operation_nonce: str) -> None:
        if self._consumed:
            raise ReplayRefused("launch ownership already consumed")
        if operation_nonce != self.operation_nonce:
            raise ReplayRefused("launch ownership bound to another operation")
        self._consumed = True


def _reservation_path(ns_dir: str, exec_id: str) -> str:
    return os.path.join(ns_dir, "reservations", f"{exec_id}.json")


def reservation_exists(ns_dir: str, exec_id: str) -> bool:
    return os.path.lexists(_reservation_path(ns_dir, exec_id))


def inspect_execution(ns_dir: str, exec_id: str) -> dict:
    """Read-only recovery observation. Enumerates committed records for an
    execution identity. NEVER launches a child and never mutates state."""
    found = {"reservation": None, "terminal": None, "receipt": None, "outputs": []}
    rp = _reservation_path(ns_dir, exec_id)
    if os.path.lexists(rp):
        found["reservation"] = _bounded_read_json(rp)
    tp = os.path.join(ns_dir, "terminal", f"{exec_id}.json")
    if os.path.lexists(tp):
        found["terminal"] = _bounded_read_json(tp)
    cp = os.path.join(ns_dir, "receipts", f"{exec_id}.json")
    if os.path.lexists(cp):
        found["receipt"] = _bounded_read_json(cp)
    outdir = os.path.join(ns_dir, "outputs", exec_id)
    if os.path.isdir(outdir):
        try:
            for e in os.scandir(outdir):
                if e.is_file(follow_symlinks=False):
                    found["outputs"].append(
                        {"path": e.path, "size": e.stat(follow_symlinks=False).st_size}
                    )
        except OSError as e:
            raise CorruptState(f"output enumeration failed: {e}") from e
    if found["reservation"] is None and found["terminal"] is None:
        found["state"] = "absent"
    elif found["reservation"] is not None and found["terminal"] is None:
        # Committed reservation without terminal evidence: consumed or
        # uncertain. Does NOT establish non-execution.
        found["state"] = "committed_no_terminal"
    else:
        found["state"] = "terminal_present"
    return found


# ---------------------------------------------------------------------------
# Shared lineage-scope coordination (v2): stops, revocations, expiry,
# unresolved obligations, recovery/continuation bypass, nested authority.
# ---------------------------------------------------------------------------


def _scope_covers(scope: str, ns_id: str) -> bool:
    return scope == "lineage" or scope == f"namespace:{ns_id}"


def _unresolved_execs(ns_dir: str, reconciled_exempt: set) -> list:
    """Committed reservations lacking both a terminal record and an
    authorized reconciliation record. Absence of a stop record is not
    permission while an obligation is unresolved."""
    res_dir = os.path.join(ns_dir, "reservations")
    if not os.path.isdir(res_dir):
        return []
    try:
        names = sorted(os.listdir(res_dir))
    except OSError as e:
        raise CorruptState(f"unresolved enumeration failed: {e}") from e
    out = []
    for name in names:
        rec = _bounded_read_json(os.path.join(res_dir, name))
        if rec.get("schema") != "ecg-reservation/v1":
            raise CorruptState(f"unrecognized reservation {name}")
        rid = rec.get("exec_id")
        if rid in reconciled_exempt:
            continue
        term = os.path.join(ns_dir, "terminal", f"{rid}.json")
        recon = os.path.join(ns_dir, "reconciliations", f"{rid}.json")
        if not os.path.lexists(term) and not os.path.lexists(recon):
            out.append(rid)
    return out


def _check_expiry(spec: dict) -> None:
    expiry = spec.get("expiry")
    if expiry is None:
        return
    nva = expiry.get("not_valid_after")
    unc = expiry.get("uncertainty_seconds", 0)
    now = time.time()
    if now > nva:
        raise AuthorityExpired(f"authority expired at {nva}")
    if now >= nva - unc:
        raise AuthorityExpired("expiry inside declared uncertainty window")


def _shared_prechecks(
    root_real: str,
    spec: dict,
    digest: str,
    exclude_exec: str | None = None,
) -> dict:
    """Evaluate lineage-scope obligations. MUST be called inside the root
    lock. Returns the bypass context (empty when no stop covers scope)."""
    lin = spec.get("lineage")
    if lin is None:
        return {}
    root_id = lin["root_id"]
    try:
        lineage.load_root(root_real, root_id)
    except lineage.LineageError as e:
        raise LineageViolation(f"lineage root unavailable: {e}") from e

    ns_dir = namespace_dir(root_real, spec["authorization_id"], digest)
    ns_id = os.path.basename(ns_dir)
    children = lineage.load_children(root_real, root_id)
    bound = [c for c in children if c.get("ns_id") == ns_id]
    if not bound:
        raise LineageViolation("namespace not bound to lineage root")
    if bound[0].get("authorization_digest") != digest:
        raise LineageViolation("lineage child digest mismatch")

    # Revocations: absolute refusal, no bypass.
    for rev in lineage.load_revocations(root_real, root_id):
        target = rev.get("target")
        if target in (
            "root",
            spec["authorization_id"],
            f"namespace:{ns_id}",
        ):
            raise AuthorityRevoked(f"authority revoked: {target}")

    _check_expiry(spec)

    # Stop coverage: refuse unless an exact recovery capability or
    # continuation grant covers this scope and identity.
    covering = [
        s
        for s in lineage.load_stops(root_real, root_id)
        if _scope_covers(s.get("scope", ""), ns_id)
    ]
    bypass = None
    if covering:
        cap_id = (spec.get("recovery") or {}).get("recovery_capability")
        for cap in lineage.load_recoveries(root_real, root_id):
            if cap.get("schema") != "ecg-recovery/v1":
                continue
            if cap_id and cap.get("capability_id") == cap_id:
                if spec["exec_id"] not in cap.get("allowed_exec_ids", []):
                    continue
                if not _scope_covers(cap.get("covers_scope", ""), ns_id):
                    continue
                nva = cap.get("not_valid_after")
                if nva is not None and time.time() > nva:
                    continue
                uses = lineage.recovery_consumptions(
                    root_real, root_id, cap_id
                )
                if uses:
                    # Own-consumption: the reservation committed by THIS
                    # operation already bound this capability (reserve ->
                    # fence revalidation). Require the marker set to be
                    # exactly this execution's AND the committed
                    # reservation to bind the same capability; any other
                    # or ambiguous consumption refuses (fail closed).
                    own = [
                        u
                        for u in uses
                        if u.get("schema") == "ecg-recovery-use/v1"
                        and u.get("capability_id") == cap_id
                        and u.get("exec_id") == spec["exec_id"]
                        and u.get("ns_id") == ns_id
                    ]
                    if len(uses) != 1 or len(own) != 1:
                        continue
                    res = os.path.join(
                        ns_dir, "reservations", f"{spec['exec_id']}.json"
                    )
                    if not os.path.lexists(res):
                        continue
                    bound = _bounded_read_json(res)
                    if (
                        bound.get("exec_id") != spec["exec_id"]
                        or bound.get("recovery_capability") != cap_id
                    ):
                        continue
                bypass = {"kind": "recovery", "capability": cap}
                break
        if bypass is None:
            now = time.time()
            for grant in lineage.load_continuations(root_real, root_id):
                nva = grant.get("not_valid_after")
                if nva is not None and now > nva:
                    continue
                if any(
                    _scope_covers(grant.get("covers_scope", ""), ns_id)
                    or grant.get("covers_scope") == s.get("scope")
                    for s in covering
                ):
                    bypass = {"kind": "continuation", "grant": grant}
                    break
        if bypass is None:
            raise StopEngaged(
                f"stop latched over scope: {[s.get('stop_id') for s in covering]}"
            )

    # Unresolved obligations: own namespace always; siblings because
    # shared_obligations is declared on the root. A recovery capability's
    # reconciles list exempts the named executions for this operation only.
    exempt = set()
    if exclude_exec:
        exempt.add(exclude_exec)
    if bypass and bypass["kind"] == "recovery":
        exempt.update(bypass["capability"].get("reconciles", []))
    scope_dirs = [ns_dir]
    for child in children:
        cdir = os.path.join(root_real, "namespaces", child.get("ns_id", ""))
        if cdir != ns_dir and os.path.isdir(cdir):
            scope_dirs.append(cdir)
    unresolved = []
    for d in scope_dirs:
        unresolved.extend(_unresolved_execs(d, exempt))
    if unresolved:
        raise UnresolvedBlocked(
            f"unresolved execution obligations: {sorted(unresolved)}"
        )
    return bypass or {}


def _check_nested(root_real: str, spec: dict, dir_bound: int) -> None:
    """Nested governed-operation authority (ECG-R34): explicit parent
    association + carved budget within the parent's declared allowance."""
    nested = spec.get("nested")
    if nested is None:
        return
    parent_exec = nested["parent_exec_id"]
    parent_ns = nested.get("parent_ns_id")
    parent_dir = None
    if parent_ns:
        cand = os.path.join(root_real, "namespaces", parent_ns)
        if os.path.isdir(cand):
            parent_dir = cand
    else:
        lin = spec.get("lineage")
        if lin:
            for child in lineage.load_children(root_real, lin["root_id"]):
                cand = os.path.join(
                    root_real, "namespaces", child.get("ns_id", "")
                )
                if os.path.lexists(
                    os.path.join(cand, "reservations", f"{parent_exec}.json")
                ):
                    parent_dir = cand
                    break
    if parent_dir is None:
        raise LineageViolation("nested parent namespace not found")
    pres = os.path.join(parent_dir, "reservations", f"{parent_exec}.json")
    if not os.path.lexists(pres):
        raise LineageViolation("nested parent reservation absent")
    prec = _bounded_read_json(pres)
    allowance = int(prec.get("nested_allowance", 0) or 0)
    carved_total = 0
    lin = spec.get("lineage")
    scan_dirs = [parent_dir]
    if lin:
        for child in lineage.load_children(root_real, lin["root_id"]):
            cand = os.path.join(root_real, "namespaces", child.get("ns_id", ""))
            if os.path.isdir(cand) and cand not in scan_dirs:
                scan_dirs.append(cand)
    for d in scan_dirs:
        rdir = os.path.join(d, "reservations")
        try:
            names = sorted(os.listdir(rdir))
        except OSError as e:
            raise CorruptState(f"nested enumeration failed: {e}") from e
        if len(names) > dir_bound:
            raise CapacityExhausted("nested enumeration bound exceeded")
        for name in names:
            rec = _bounded_read_json(os.path.join(rdir, name))
            n = rec.get("nested")
            if (
                isinstance(n, dict)
                and n.get("parent_exec_id") == parent_exec
                and rec.get("exec_id") != spec["exec_id"]
            ):
                carved_total += int(n.get("carved_budget", 0) or 0)
    if carved_total + int(nested["carved_budget"]) > allowance:
        raise BudgetExhausted(
            f"nested carved {carved_total + int(nested['carved_budget'])} "
            f"> parent allowance {allowance}"
        )


def _commit_reservation(
    spec: dict, digest: str, ns_dir: str, extra: dict | None = None
) -> dict:
    """Publish + verify the create-only reservation record."""
    desc = _bounded_read_json(os.path.join(ns_dir, "namespace.json"))
    record = {
        "schema": "ecg-reservation/v1",
        "status": "committed",
        "exec_id": spec["exec_id"],
        "authorization_id": spec["authorization_id"],
        "authorization_digest": digest,
        "ns_id": desc["ns_id"],
        "reserved_utc": time.time(),
    }
    if spec.get("nested_allowance") is not None:
        record["nested_allowance"] = spec["nested_allowance"]
    if spec.get("nested") is not None:
        record["nested"] = spec["nested"]
    if spec.get("lineage") is not None:
        record["lineage_root_id"] = spec["lineage"]["root_id"]
    if spec.get("operation_class") and spec["operation_class"] != "execution":
        record["operation_class"] = spec["operation_class"]
    if extra:
        record.update(extra)
    body = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    dest = _reservation_path(ns_dir, spec["exec_id"])
    tmp = publication.create_temp(
        os.path.join(ns_dir, "reservations"), "res-", body, max_bytes=65536
    )
    try:
        publication.publish_final(tmp, dest, os.path.realpath(spec["evidence_root"]))
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    back = _bounded_read_json(dest)
    if back != record:
        raise CorruptState("committed reservation verification failed")
    return record


def reserve(
    validated: dict,
    limits: dict | None = None,
    needed_evidence_bytes: int = 0,
    lock_timeout: float = 30.0,
) -> LaunchOwnership:
    """Atomic bounded reservation under coordination locks.

    v1 (no lineage): namespace-lock path unchanged.
    v2 (lineage): root lock -> shared prechecks (root validity, child
    binding, revocations, expiry, stop+bypass, unresolved) -> namespace
    lock -> revalidate, enumerate, budget, nested, capacity+headroom ->
    reservation publish -> release reverse order.
    """
    spec = validated["spec"]
    digest = validated["digest"]
    ns_dir = namespace_dir(spec["evidence_root"], spec["authorization_id"], digest)
    limits = limits or spec.get("limits", {})
    dir_bound = limits.get("dir_entries", 10000)
    total_cap = limits.get("total_evidence_bytes", 104857600)
    root_real = os.path.realpath(spec["evidence_root"])
    lin = spec.get("lineage")
    is_v2 = lin is not None

    root_lock = None
    try:
        bypass = {}
        if is_v2:
            if not os.path.isdir(lineage.root_dir(root_real, lin["root_id"])):
                raise LineageViolation(
                    f"lineage root missing: {lin['root_id']}"
                )
            root_lock = NamespaceLock(
                ns_dir,
                timeout_seconds=lock_timeout,
                lock_path=lineage.root_lock_path(root_real, lin["root_id"]),
            )
            root_lock.acquire()
            try:
                bypass = _shared_prechecks(root_real, spec, digest)
                _check_nested(root_real, spec, dir_bound)
            except BaseException:
                root_lock.release()
                root_lock = None
                raise

        lock = NamespaceLock(ns_dir, timeout_seconds=lock_timeout)
        lock.acquire()
        try:
            desc = _load_namespace(ns_dir, spec["authorization_id"], digest)
            res_dir = os.path.join(ns_dir, "reservations")
            try:
                names = sorted(os.listdir(res_dir))
            except OSError as e:
                raise CorruptState(f"reservation enumeration failed: {e}") from e
            if len(names) > dir_bound:
                raise CapacityExhausted("reservation enumeration bound exceeded")
            committed = 0
            seen_ids = set()
            for name in names:
                rec = _bounded_read_json(os.path.join(res_dir, name))
                if rec.get("schema") != "ecg-reservation/v1":
                    raise CorruptState(f"unrecognized reservation {name}")
                if rec.get("status") != "committed":
                    raise CorruptState(f"uncommitted reservation {name}")
                rid = rec.get("exec_id")
                if rid in seen_ids:
                    raise CorruptState("conflicting reservation identity")
                seen_ids.add(rid)
                committed += 1
                if rid == spec["exec_id"]:
                    raise DuplicateExecution(f"exec_id already reserved: {rid}")

            budget = int(desc.get("budget", spec["budget"]))
            if committed >= budget:
                raise BudgetExhausted(
                    f"committed {committed} >= budget {budget}"
                )

            usage = account_namespace(ns_dir, dir_bound)
            headroom = MANDATORY_HEADROOM_BYTES if is_v2 else 0
            projected = (
                usage["bytes"] + needed_evidence_bytes + 8192 + headroom
            )
            if projected > total_cap:
                raise CapacityExhausted(
                    f"projected {projected} > cap {total_cap}"
                )

            extra = None
            if bypass.get("kind") == "recovery":
                cap = bypass["capability"]
                lineage.consume_recovery(
                    root_real,
                    lin["root_id"],
                    cap["capability_id"],
                    spec["exec_id"],
                    os.path.basename(ns_dir),
                )
                extra = {"recovery_capability": cap["capability_id"]}
            elif bypass.get("kind") == "continuation":
                extra = {"continuation_grant": bypass["grant"]["grant_id"]}
            _commit_reservation(spec, digest, ns_dir, extra)
            if is_v2:
                execution_custody.publish_occurrence(
                    ns_dir,
                    spec,
                    _reservation_path(ns_dir, spec["exec_id"]),
                    root_real,
                )
                if spec.get("components"):
                    execution_custody.publish_components(
                        ns_dir, spec, root_real, first_sequence=2
                    )
        finally:
            lock.release()
    finally:
        if root_lock is not None:
            root_lock.release()
    return LaunchOwnership(ns_dir=ns_dir, exec_id=spec["exec_id"])


def launch_fence(
    validated: dict,
    ownership: LaunchOwnership,
    create,
    lock_timeout: float = 30.0,
) -> dict:
    """Lineage-scoped launch fence (ECG-R33, mechanism A).

    A single critical section spanning shared-state recheck + launch
    ownership consume + process creation + launch-disposition record.
    The fence is the linearization point: a committed stop engaged before
    section entry always wins; a launch committed first legitimately
    precedes the stop (no retroactive termination claim).

    ECG-R33-amend: effective stop and applicable revocation commitment
    serialize with covered process creation through this same root
    coordination domain (engage_stop/revoke publish under root.lock), so a
    durably committed stop can no longer be bypassed by a launch admitted
    into the precheck-to-creation interval.

    `create` is a zero-arg callable performing process creation; it must
    return {"proc": <object|None>, "pid": <int|None>, "error": <str|None>}.
    """
    spec = validated["spec"]
    digest = validated["digest"]
    ns_dir = ownership.ns_dir
    root_real = os.path.realpath(spec["evidence_root"])
    lin = spec.get("lineage")
    is_v2 = lin is not None

    if not is_v2:
        # Legacy path: identical to historical consume+create sequence.
        ownership.consume(ownership.operation_nonce)
        return {"launch": None, "created": create()}

    if not os.path.isdir(lineage.root_dir(root_real, lin["root_id"])):
        raise LineageViolation(
            f"lineage root missing: {lin['root_id']}"
        )
    root_lock = NamespaceLock(
        ns_dir,
        timeout_seconds=lock_timeout,
        lock_path=lineage.root_lock_path(root_real, lin["root_id"]),
    )
    ns_id = os.path.basename(ns_dir)
    root_lock.acquire()
    try:
        bypass = _shared_prechecks(
            root_real, spec, digest, exclude_exec=spec["exec_id"]
        )
        lock = NamespaceLock(ns_dir, timeout_seconds=lock_timeout)
        lock.acquire()
        try:
            ownership.consume(ownership.operation_nonce)
            outcome = None
            try:
                outcome = create()
            except Exception as e:  # creation failure recorded
                outcome = {"proc": None, "pid": None, "error": str(e)}
            record = {
                "schema": "ecg-launch/v1",
                "exec_id": spec["exec_id"],
                "ns_id": ns_id,
                "pid": outcome.get("pid"),
                "status": (
                    "created"
                    if outcome.get("proc")
                    else ("refused" if outcome.get("refused") else "launch_failed")
                ),
                "error": outcome.get("error"),
                "launched_utc": time.time(),
            }
            ldir = os.path.join(ns_dir, "launches")
            os.makedirs(ldir, exist_ok=True)
            dest = os.path.join(ldir, f"{spec['exec_id']}.json")
            body = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
            tmp = publication.create_temp(ldir, "lau-", body, max_bytes=65536)
            try:
                publication.publish_final(tmp, dest, root_real)
            finally:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            back = _bounded_read_json(dest)
            if back != record:
                raise CorruptState("launch record verification failed")
            return {"launch": record, "created": outcome}
        finally:
            lock.release()
    finally:
        root_lock.release()
