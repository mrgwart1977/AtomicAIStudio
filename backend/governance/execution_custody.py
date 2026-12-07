"""Execution custody core (REHP-1B-H3-I, ECG-R45..R56 H3-I scope).

Immutable invocation-occurrence, actual process-exit observation,
orthogonal output-capture and create-only association records inside the
accepted ECG evidence namespace. Local causal sequence indices are
allocated under namespace coordination within the (root, namespace,
execution) domain; no universal ordering is claimed. Terminal evidence
coordination uses the namespace lock only and never spans process
lifetime. Custody records are evaluator inputs only: they carry no
execution, recovery, continuation or acceptance authority.
"""

from __future__ import annotations

import json
import os
import time

from . import publication

OCCURRENCE_SCHEMA = "ecg-invocation-occurrence/v1"
EXIT_OBS_SCHEMA = "ecg-exit-observation/v1"
CAPTURE_SCHEMA = "ecg-output-capture/v1"
COMPONENT_SCHEMA = "ecg-component/v1"
ASSOCIATION_SCHEMA = "ecg-association/v1"
TERMINAL_V2_SCHEMA = "ecg-terminal/v2"

RECORD_BYTES_BOUND = 65536
CUSTODY_RECORDS_BOUND = 10000

CUSTODY_DIRS = (
    "occurrences",
    "components",
    "exit_observations",
    "captures",
    "associations",
)

EXIT_METHODS = (
    "proc-returncode",
    "wrapper-returncode",
    "component-reported",
    "creation-failed",
    "timeout-observed",
    "terminated",
    "killed",
    "cancellation",
    "unavailable",
)

COMPLETENESS = (
    "complete",
    "bounded-truncated-declared",
    "unexpected-truncated",
    "not-observed",
    "unknown",
)
CAPTURE_TERMINATION = (
    "eof-clean",
    "bounded-join-exceeded",
    "interrupted",
    "handle-retention",
    "never-started",
)
SENSITIVITY = ("public", "restricted", "sensitive-metadata-only", "unknown")
REPRESENTATION = (
    "original-bytes",
    "redacted-derivative",
    "digest-only",
    "metadata-only",
    "none",
)
AVAILABILITY = ("published", "recorded-only", "unavailable", "historical")
CAPTURE_PUBLICATION = ("committed", "partial", "failed", "not-attempted")


class CustodyError(Exception):
    """Base class for custody failures."""


class CustodyConflict(CustodyError):
    """Conflicting existing custody record; never overwritten."""


class CustodyCorrupt(CustodyError):
    """Existing custody record is unreadable or malformed."""


def _sub(ns_dir: str, name: str) -> str:
    return os.path.join(ns_dir, name)


def _read_record(path: str) -> dict:
    try:
        st = os.stat(path)
    except OSError as e:
        raise CustodyCorrupt(f"unreadable custody record {path}: {e}") from e
    if st.st_size > RECORD_BYTES_BOUND:
        raise CustodyCorrupt(f"oversize custody record {path}")
    try:
        with open(path, "rb") as f:
            data = json.loads(f.read().decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise CustodyCorrupt(f"corrupt custody record {path}: {e}") from e
    if not isinstance(data, dict):
        raise CustodyCorrupt(f"non-object custody record {path}")
    return data


def _publish(dest: str, record: dict, root_real: str) -> dict:
    """Create-only custody publication. Returns {"status", "identity"}:
    status is "committed" or "verified-identical"; an existing different
    record raises CustodyConflict (no overwrite, no retry)."""
    if os.path.lexists(dest):
        back = _read_record(dest)
        if back == record:
            return {"status": "verified-identical", "path": dest}
        raise CustodyConflict(f"conflicting custody record: {dest}")
    body = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    tmp = publication.create_temp(
        os.path.dirname(dest), "cus-", body, max_bytes=RECORD_BYTES_BOUND
    )
    try:
        ident = publication.publish_final(tmp, dest, root_real)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    back = _read_record(dest)
    if back != record:
        raise CustodyCorrupt("custody record verification failed")
    return {"status": "committed", "path": ident["path"],
            "sha256": ident["sha256"], "size": ident["size"]}


def custody_record_count(ns_dir: str, exec_id: str) -> int:
    """Bounded count of committed custody records for one execution."""
    total = 0
    for name in CUSTODY_DIRS:
        d = _sub(ns_dir, name)
        if not os.path.isdir(d):
            continue
        try:
            names = sorted(os.listdir(d))
        except OSError as e:
            raise CustodyCorrupt(f"custody enumeration failed {d}: {e}") from e
        if len(names) > CUSTODY_RECORDS_BOUND:
            raise CustodyCorrupt(f"custody record bound exceeded in {d}")
        for n in names:
            rec = _read_record(os.path.join(d, n))
            if rec.get("exec_id") == exec_id:
                total += 1
    return total


def next_sequence(ns_dir: str, exec_id: str) -> int:
    """Next local causal sequence index for (ns, exec). Caller MUST hold
    the namespace lock. Gaps in the sequence are preserved evidence."""
    return custody_record_count(ns_dir, exec_id) + 1


def _check_seq_record(record: dict) -> None:
    seq = record.get("sequence")
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
        raise CustodyError("custody record missing valid sequence")


def publish_occurrence(ns_dir: str, spec: dict, reservation_path: str,
                       root_real: str, sequence: int = 1) -> dict:
    """Immutable invocation-occurrence record (ECG-R47). Publishes inside
    the reservation critical section."""
    lin = spec.get("lineage") or {}
    record = {
        "schema": OCCURRENCE_SCHEMA,
        "occurrence_id": f"occ-{spec['exec_id']}",
        "exec_id": spec["exec_id"],
        "component_id": "primary",
        "root_id": lin.get("root_id"),
        "ns_id": os.path.basename(ns_dir),
        "authorization_id": spec["authorization_id"],
        "authorization_digest": spec["authorization_digest"],
        "reservation_path": reservation_path,
        "operation_class": spec.get("operation_class", "execution"),
        "allowance_id": reservation_path,
        "observed_utc": time.time(),
        "clock_domain": "system",
        "sequence": sequence,
    }
    dest = os.path.join(_sub(ns_dir, "occurrences"),
                        f"{spec['exec_id']}.json")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    return _publish(dest, record, root_real)


def publish_components(ns_dir: str, spec: dict, root_real: str,
                       first_sequence: int) -> list:
    """Declared component records (ECG-R46). A role never grants
    authority; 'reporting' binds the parent execution with no allowance."""
    out = []
    seq = first_sequence
    for comp in spec.get("components") or []:
        record = {
            "schema": COMPONENT_SCHEMA,
            "component_id": comp["component_id"],
            "exec_id": spec["exec_id"],
            "role": comp["role"],
            "authority": comp.get("authority"),
            "operation_class": comp.get("operation_class", "reporting"),
            "parent_exec_id": spec["exec_id"],
            "ns_id": os.path.basename(ns_dir),
            "root_id": (spec.get("lineage") or {}).get("root_id"),
            "observed_utc": time.time(),
            "clock_domain": "system",
            "sequence": seq,
        }
        dest = os.path.join(
            _sub(ns_dir, "components"),
            f"{spec['exec_id']}-{comp['component_id']}.json",
        )
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        out.append(_publish(dest, record, root_real))
        seq += 1
    return out


def publish_exit_observation(ns_dir: str, exec_id: str, method: str,
                             value, value_state: str, sequence: int,
                             root_real: str, termination_kind=None) -> dict:
    """Actual process-exit observation (ECG-R45). UNKNOWN is first-class;
    the record never infers an exit from output content."""
    if method not in EXIT_METHODS:
        raise CustodyError(f"invalid exit method {method!r}")
    if value_state not in ("observed", "unknown", "not-applicable"):
        raise CustodyError(f"invalid value_state {value_state!r}")
    record = {
        "schema": EXIT_OBS_SCHEMA,
        "exec_id": exec_id,
        "component_id": "primary",
        "method": method,
        "value": value,
        "value_state": value_state,
        "termination_kind": termination_kind,
        "observed_utc": time.time(),
        "clock_domain": "system",
        "uncertainty_s": None,
        "sequence": sequence,
    }
    _check_seq_record(record)
    dest = os.path.join(_sub(ns_dir, "exit_observations"), f"{exec_id}.json")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    return _publish(dest, record, root_real)


def publish_capture(ns_dir: str, exec_id: str, streams: dict,
                    sequence: int, root_real: str) -> dict:
    """Orthogonal output-custody record covering both streams in a single
    bounded record (ECG-R11-amend). Metadata only: raw bytes, when
    permitted, live under outputs/; restricted streams carry digests or
    metadata only and low-entropy digests are withheld."""
    for name, s in streams.items():
        for dim, allowed in (
            ("completeness", COMPLETENESS),
            ("termination", CAPTURE_TERMINATION),
            ("sensitivity", SENSITIVITY),
            ("representation", REPRESENTATION),
            ("availability", AVAILABILITY),
            ("publication", CAPTURE_PUBLICATION),
        ):
            if s.get(dim) not in allowed:
                raise CustodyError(f"stream {name}: invalid {dim}")
        for cnt in ("observed_bytes", "retained_bytes", "bound_bytes"):
            v = s.get(cnt)
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                raise CustodyError(f"stream {name}: invalid {cnt}")
        ob = s.get("omitted_bytes")
        if ob is not None and (
            not isinstance(ob, int) or isinstance(ob, bool) or ob < 0
        ):
            raise CustodyError(f"stream {name}: invalid omitted_bytes")
    record = {
        "schema": CAPTURE_SCHEMA,
        "exec_id": exec_id,
        "component_id": "primary",
        "streams": streams,
        "observed_utc": time.time(),
        "clock_domain": "system",
        "uncertainty_s": None,
        "sequence": sequence,
    }
    _check_seq_record(record)
    dest = os.path.join(_sub(ns_dir, "captures"), f"{exec_id}.json")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    return _publish(dest, record, root_real)


def publish_association(ns_dir: str, association_id: str, subject: dict,
                        event_kind: str, sequence: int, root_real: str,
                        uncertainty_s=None, source=None, note=None) -> dict:
    """Immutable subsequent-event association (ECG-R54): binds a later
    observation/publication/acceptance to an earlier record by identity
    and digest. Earlier records are never mutated."""
    if not isinstance(subject, dict) or not subject.get("sha256") or \
            not subject.get("family") or not subject.get("id"):
        raise CustodyError("association subject identity incomplete")
    if uncertainty_s is not None and (
        not isinstance(uncertainty_s, (int, float))
        or isinstance(uncertainty_s, bool)
        or not (uncertainty_s >= 0)
    ):
        raise CustodyError("invalid uncertainty_s")
    record = {
        "schema": ASSOCIATION_SCHEMA,
        "association_id": association_id,
        "subject": subject,
        "event_kind": event_kind,
        "event_utc": time.time(),
        "clock_domain": "system",
        "uncertainty_s": uncertainty_s,
        "source": source,
        "note": note,
        "sequence": sequence,
    }
    _check_seq_record(record)
    dest = os.path.join(_sub(ns_dir, "associations"),
                        f"{association_id}.json")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    return _publish(dest, record, root_real)
