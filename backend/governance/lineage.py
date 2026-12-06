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
import os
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
) -> dict:
    """Publish a committed stop record (create-only). scope is 'lineage'
    or 'namespace:<ns_id>'. Engagement is permanent: no disengage exists."""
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
    return _publish_record(dest, record, root_real)


def revoke(
    root_real: str,
    root_id: str,
    target: str,
    issued_by: str | None = None,
    reason: str | None = None,
) -> dict:
    """Publish a non-retractable revocation record. target is an
    authorization_id, 'root', or 'namespace:<ns_id>'."""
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
