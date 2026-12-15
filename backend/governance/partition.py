"""CIPR deterministic shard partition contract (REHP-3-A).

Deterministic assignment of exact pytest node IDs to provider job-level
shards. Assignment is a pure function of the exact UTF-8 node-ID bytes and
the shard count — identical on every shard, interpreter and platform.

Recipe ``partition-sha256-be64modn/v1``: the SHA-256 digest of the exact
UTF-8 node-ID bytes, whose first eight digest bytes are interpreted as an
unsigned big-endian 64-bit integer, modulo N.

The pytest plugin is inert unless BOTH ``GOVERNANCE_SHARD_INDEX`` and
``GOVERNANCE_SHARD_COUNT`` are set. Each shard still obtains the full
canonical collection itself (normal pytest collection); the plugin then
deselects the unassigned items so only the assigned subset executes. The
canonical collection and the exact assignment are recorded on the pytest
config for ``governance.reporter`` to emit as additive evidence fields.

No normalization, case folding, whitespace stripping or platform-dependent
hash function. No timing data is used for assignment (that is CIPR-D,
separately gated).
"""

from __future__ import annotations

import hashlib
import os
import sys

from . import evidence_schema as S

RECIPE = "partition-sha256-be64modn/v1"
MAX_SHARDS = 64

_ENV_INDEX = "GOVERNANCE_SHARD_INDEX"
_ENV_COUNT = "GOVERNANCE_SHARD_COUNT"
_CONFIG_ATTR = "_governance_partition"


# ------------------------------------------------------------------ digests
def canonical_set_sha256(nodeids) -> str:
    """Ratified ``nodeid-set-lf-utf8/v1``: codepoint sort, UTF-8, LF join,
    no trailing LF, no normalization."""
    return hashlib.sha256("\n".join(sorted(nodeids)).encode("utf-8")).hexdigest()


def canonical_order_sha256(nodeids) -> str:
    """Ratified ``nodeid-order-lf-utf8/v1``: emitted order, UTF-8, LF join,
    no trailing LF."""
    return hashlib.sha256("\n".join(nodeids).encode("utf-8")).hexdigest()


def plan_sha256(collection_set_digest: str, count: int) -> str:
    """Digest binding a partition plan to a canonical set digest + N."""
    payload = {"collection_set_sha256": collection_set_digest,
               "n": count, "recipe": RECIPE}
    return hashlib.sha256(S.canonical_json_bytes(payload)).hexdigest()


# -------------------------------------------------------------- assignment
def shard_index(nodeid: str, count: int) -> int:
    """Deterministic shard index for one exact node ID."""
    digest = hashlib.sha256(nodeid.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % count


def _validate_count(count) -> int:
    if isinstance(count, bool) or not isinstance(count, int):
        raise ValueError(f"shard count must be an integer, got {count!r}")
    if count < 1 or count > MAX_SHARDS:
        raise ValueError(f"shard count {count} outside [1, {MAX_SHARDS}]")
    return count


def _validate_index(index, count: int) -> int:
    if isinstance(index, bool) or not isinstance(index, int):
        raise ValueError(f"shard index must be an integer, got {index!r}")
    if index < 0 or index >= count:
        raise ValueError(f"shard index {index} outside [0, {count})")
    return index


def _validate_collection(nodeids):
    for nid in nodeids:
        if not S.valid_nodeid(nid):
            raise ValueError(f"malformed node identity: {nid!r}")
    if len(nodeids) != len(set(nodeids)):
        raise ValueError("collection contains duplicate node identities")


def assign(nodeids, count: int):
    """Deterministic order-preserving assignment of node IDs to N shards.

    Returns a list of ``count`` lists; the concatenation reproduces the
    canonical emitted order exactly (each shard's subset preserves
    relative canonical order).
    """
    _validate_count(count)
    nodeids = list(nodeids)
    _validate_collection(nodeids)
    shards = [[] for _ in range(count)]
    for nid in nodeids:
        shards[shard_index(nid, count)].append(nid)
    return shards


def plan_record(nodeids, count: int) -> dict:
    """Complete partition plan for a canonical collection."""
    _validate_count(count)
    nodeids = list(nodeids)
    _validate_collection(nodeids)
    set_sha = canonical_set_sha256(nodeids)
    shards = assign(nodeids, count)
    return {
        "schema": "partition-plan/v1",
        "recipe": RECIPE,
        "n": count,
        "collection_count": len(nodeids),
        "collection_set_sha256": set_sha,
        "collection_order_sha256": canonical_order_sha256(nodeids),
        "plan_sha256": plan_sha256(set_sha, count),
        "shards": [
            {"index": i, "count": len(shard),
             "assigned_set_sha256": canonical_set_sha256(shard)}
            for i, shard in enumerate(shards)
        ],
    }


# ------------------------------------------------------------- pytest hook
def _parse_env_int(name, value):
    try:
        return int(value)
    except (TypeError, ValueError):
        import pytest

        raise pytest.UsageError(
            f"governance partition: {name} must be an integer, got {value!r}")


def pytest_collection_modifyitems(config, items):
    """Deselect unassigned items when shard env vars are set.

    Inert when neither variable is set (unsharded execution unchanged).
    Requires both; a half-specified or malformed request is a hard error,
    never a silent fallback to full execution.
    """
    index_s = os.environ.get(_ENV_INDEX)
    count_s = os.environ.get(_ENV_COUNT)
    if index_s is None and count_s is None:
        return
    import pytest

    if index_s is None or count_s is None:
        raise pytest.UsageError(
            "governance partition: both GOVERNANCE_SHARD_INDEX and "
            "GOVERNANCE_SHARD_COUNT are required")
    try:
        count = _validate_count(_parse_env_int(_ENV_COUNT, count_s))
        index = _validate_index(_parse_env_int(_ENV_INDEX, index_s), count)
        canonical = [item.nodeid for item in items]
        _validate_collection(canonical)
    except ValueError as exc:
        raise pytest.UsageError(f"governance partition: {exc}")

    keep = [item for item in items if shard_index(item.nodeid, count) == index]
    drop = [item for item in items if shard_index(item.nodeid, count) != index]
    if drop:
        config.hook.pytest_deselected(items=drop)
    items[:] = keep

    canonical_set = canonical_set_sha256(canonical)
    assigned = [item.nodeid for item in keep]
    setattr(config, _CONFIG_ATTR, {
        "canonical_nodeids": canonical,
        "assigned_nodeids": assigned,
        "partition": {
            "recipe": RECIPE,
            "shard_index": index,
            "shard_count": count,
            "canonical_set_sha256": canonical_set,
            "canonical_order_sha256": canonical_order_sha256(canonical),
            "assigned_set_sha256": canonical_set_sha256(assigned),
            "plan_sha256": plan_sha256(canonical_set, count),
        },
    })


def active_partition(config):
    """Return the partition record the plugin placed on the config, if any."""
    return getattr(config, _CONFIG_ATTR, None)


# ---------------------------------------------------------------------- cli
def main(argv=None):
    import argparse
    import json

    ap = argparse.ArgumentParser(prog="governance.partition")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", help="Emit a deterministic partition plan.")
    p.add_argument("--collection", required=True,
                   help="file of exact node IDs, one per line (emitted order)")
    p.add_argument("--n", type=int, required=True)
    p.add_argument("--out", required=True)

    args = ap.parse_args(argv)
    if args.cmd == "plan":
        try:
            with open(args.collection, "r", encoding="utf-8") as fh:
                nodeids = [ln.rstrip("\n") for ln in fh if ln.strip()]
            rec = plan_record(nodeids, args.n)
        except (OSError, ValueError) as exc:
            print(f"partition plan failed: {exc}", file=sys.stderr)
            return 1
        out = json.dumps(rec, indent=2, sort_keys=True) + "\n"
        if args.out == "-":
            sys.stdout.write(out)
        else:
            with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(out)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
