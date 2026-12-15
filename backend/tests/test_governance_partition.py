"""CIPR deterministic partition tests (REHP-3-A).

Pure-function tests for the ``partition-sha256-be64modn/v1`` contract plus
subprocess tests for the pytest plugin behavior. These are development-only
governance tests — NOT protected regression cases.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import subprocess
import sys

import pytest

from governance import partition as P

BACKEND = pathlib.Path(__file__).resolve().parents[1]

NIDS = [
    "tests/test_a.py::test_one",
    "tests/test_a.py::test_two[p]",
    "tests/test_b.py::TestC::test_m",
    "tests/test_fx.py::test_café[]",
    "tests/test_fx.py::test_alpha",
    "tests/test_fx.py::test_beta",
    "tests/test_fx.py::test_gamma",
    "tests/test_fx.py::test_delta",
    "tests/test_fx.py::test_epsilon",
    "tests/test_fx.py::test_zeta",
]
# Known answers for NIDS under the ratified recipe (first 8 SHA-256 bytes
# big-endian mod N).
KAT_N2 = [0, 0, 1, 1, 1, 1, 0, 1, 1, 1]
KAT_N3 = [0, 1, 1, 2, 1, 0, 1, 1, 2, 0]
KAT_N4 = [2, 0, 3, 1, 1, 1, 2, 3, 1, 1]


# -------------------------------------------------------------- unit tests
def test_recipe_identity():
    assert P.RECIPE == "partition-sha256-be64modn/v1"


def test_known_answer_n2():
    assert [P.shard_index(n, 2) for n in NIDS] == KAT_N2


def test_known_answer_n3():
    assert [P.shard_index(n, 3) for n in NIDS] == KAT_N3


def test_known_answer_n4():
    assert [P.shard_index(n, 4) for n in NIDS] == KAT_N4


def test_integer_convention_is_unsigned_big_endian():
    # The spec is first-8-bytes unsigned big-endian; a little-endian or
    # signed reading must NOT be interchangeable. Lock the divergence.
    digest = hashlib.sha256(NIDS[0].encode("utf-8")).digest()[:8]
    assert P.shard_index(NIDS[0], 4) == int.from_bytes(digest, "big") % 4
    assert int.from_bytes(digest, "big") % 4 != int.from_bytes(digest, "little") % 4


def test_assignment_is_deterministic_and_stable():
    first = P.assign(NIDS, 2)
    assert first == P.assign(NIDS, 2)
    assert [s for s in first] == [first[0], first[1]]


def test_complete_disjoint_union_preserves_order():
    for n in (1, 2, 3, 4, 7):
        shards = P.assign(NIDS, n)
        seen = [nid for shard in shards for nid in shard]
        assert sorted(seen) == sorted(NIDS)
        assert len(seen) == len(set(seen))
        # Each shard's subset preserves relative canonical order.
        for shard in shards:
            assert shard == [nid for nid in NIDS if nid in set(shard)]


def test_single_shard_gets_everything():
    assert P.assign(NIDS, 1) == [list(NIDS)]


def test_unicode_and_exact_bytes():
    assert P.shard_index("tests/test_fx.py::test_café[]", 2) == KAT_N2[3]
    assert P.assign(["tests/test_fx.py::test_"], 2)


@pytest.mark.parametrize("bad", [0, -1, P.MAX_SHARDS + 1, "2", True, 2.0, None])
def test_invalid_shard_count(bad):
    with pytest.raises(ValueError):
        P.assign(NIDS, bad)


def test_duplicate_collection_rejected():
    with pytest.raises(ValueError):
        P.assign(NIDS + [NIDS[0]], 2)


def test_malformed_nodeid_rejected():
    with pytest.raises(ValueError):
        P.assign(["tests/test_x.py ::test_bad"], 2)
    with pytest.raises(ValueError):
        P.assign(["not_a_test_path::x"], 2)


def test_collection_growth_keeps_complete_union():
    grown = NIDS + ["tests/test_a.py::test_new_case", "tests/test_new.py::test_added"]
    shards = P.assign(grown, 2)
    assert sorted(s for sh in shards for s in sh) == sorted(grown)


def test_plan_record_binds_digests():
    plan = P.plan_record(NIDS, 2)
    assert plan["recipe"] == P.RECIPE
    assert plan["n"] == 2 and plan["collection_count"] == len(NIDS)
    assert plan["collection_set_sha256"] == P.canonical_set_sha256(NIDS)
    assert plan["collection_order_sha256"] == P.canonical_order_sha256(NIDS)
    assert plan["plan_sha256"] == P.plan_sha256(plan["collection_set_sha256"], 2)
    assert len(plan["shards"]) == 2
    for i, entry in enumerate(plan["shards"]):
        assert entry["index"] == i
        assert entry["count"] == len(P.assign(NIDS, 2)[i])
        assert entry["assigned_set_sha256"] == P.canonical_set_sha256(P.assign(NIDS, 2)[i])


def test_index_validation_bounds():
    with pytest.raises(ValueError):
        P._validate_index(2, 2)
    with pytest.raises(ValueError):
        P._validate_index(-1, 2)
    with pytest.raises(ValueError):
        P._validate_index(True, 2)
    assert P._validate_index(1, 2) == 1


def test_plan_cli(tmp_path):
    coll = tmp_path / "collection.txt"
    coll.write_text("\n".join(NIDS) + "\n", encoding="utf-8")
    out = tmp_path / "plan.json"
    rc = P.main(["plan", "--collection", str(coll), "--n", "2", "--out", str(out)])
    assert rc == 0
    plan = json.loads(out.read_text(encoding="utf-8"))
    assert plan["collection_set_sha256"] == P.canonical_set_sha256(NIDS)


# ------------------------------------------------- pytest plugin subprocess
# Node IDs must be valid ``tests/...`` identities, so the scratch suite lives
# under ``tests/`` relative to the scratch rootdir.
NIDS_SCRATCH = [
    "tests/test_shard_a.py::test_one",
    "tests/test_shard_a.py::test_two",
    "tests/test_shard_a.py::test_three",
    "tests/test_shard_b.py::test_four",
    "tests/test_shard_b.py::test_five",
]


def _write_suite(scratch):
    tdir = scratch / "tests"
    tdir.mkdir()
    (tdir / "test_shard_a.py").write_text(
        "def test_one():\n    pass\n\ndef test_two():\n    pass\n\ndef test_three():\n    pass\n",
        encoding="utf-8")
    (tdir / "test_shard_b.py").write_text(
        "def test_four():\n    pass\n\ndef test_five():\n    pass\n",
        encoding="utf-8")


def _run(scratch, env_extra=None, plugins=("-p", "governance.partition"), timeout=120):
    env = dict(os.environ)
    env.pop("GOVERNANCE_SHARD_INDEX", None)
    env.pop("GOVERNANCE_SHARD_COUNT", None)
    env["PYTHONPATH"] = str(BACKEND) + os.pathsep + env.get("PYTHONPATH", "")
    env.update(env_extra or {})
    cmd = [sys.executable, "-m", "pytest", "-q", "--collect-only"] + list(plugins)
    return subprocess.run(cmd, cwd=scratch, env=env, capture_output=True, text=True,
                          timeout=timeout, check=False)


def _collected(proc):
    return [ln.strip() for ln in proc.stdout.splitlines() if ln.startswith("tests/")]


def test_plugin_inert_without_env(tmp_path):
    _write_suite(tmp_path)
    proc = _run(tmp_path)
    assert proc.returncode in (0, 5), proc.stderr
    assert len(_collected(proc)) == 5


def test_plugin_requires_both_env_vars(tmp_path):
    _write_suite(tmp_path)
    proc = _run(tmp_path, {"GOVERNANCE_SHARD_INDEX": "0"})
    assert proc.returncode != 0
    assert "GOVERNANCE_SHARD_INDEX" in proc.stderr or "GOVERNANCE_SHARD" in proc.stderr


def test_plugin_bad_env_rejected(tmp_path):
    _write_suite(tmp_path)
    for env in ({"GOVERNANCE_SHARD_INDEX": "x", "GOVERNANCE_SHARD_COUNT": "2"},
                {"GOVERNANCE_SHARD_INDEX": "0", "GOVERNANCE_SHARD_COUNT": "0"},
                {"GOVERNANCE_SHARD_INDEX": "2", "GOVERNANCE_SHARD_COUNT": "2"}):
        proc = _run(tmp_path, env)
        assert proc.returncode != 0, env


def test_plugin_deselects_unassigned(tmp_path):
    _write_suite(tmp_path)
    want = P.assign(NIDS_SCRATCH, 2)
    got = []
    for i in (0, 1):
        proc = _run(tmp_path, {"GOVERNANCE_SHARD_INDEX": str(i), "GOVERNANCE_SHARD_COUNT": "2"})
        assert proc.returncode in (0, 5), proc.stderr
        got.append(sorted(_collected(proc)))
    assert sorted(got[0] + got[1]) == sorted(NIDS_SCRATCH)
    assert set(got[0]) == set(want[0])
    assert set(got[1]) == set(want[1])
    assert not set(got[0]) & set(got[1])

# ----------------- REHP-3-B-R4/R1: N=3 operational cardinality (OD129) ------
def test_n3_exact_membership_locked():
    # Exact synthetic membership under the ratified recipe: KAT_N3 =
    # [0,1,1,2,1,0,1,1,2,0] — complete disjoint three-way split.
    want = [[NIDS[i] for i in (0, 5, 9)],
            [NIDS[i] for i in (1, 2, 4, 6, 7)],
            [NIDS[i] for i in (3, 8)]]
    assert P.assign(NIDS, 3) == want
    plan = P.plan_record(NIDS, 3)
    assert [s["count"] for s in plan["shards"]] == [3, 5, 2]
    assert plan["plan_sha256"] == P.plan_sha256(P.canonical_set_sha256(NIDS), 3)


def test_plugin_n3_index_bounds_rejected(tmp_path):
    _write_suite(tmp_path)
    # shard_index must satisfy 0 <= index < count — index==count is invalid.
    for env in ({"GOVERNANCE_SHARD_INDEX": "3", "GOVERNANCE_SHARD_COUNT": "3"},
                {"GOVERNANCE_SHARD_INDEX": "-1", "GOVERNANCE_SHARD_COUNT": "3"}):
        proc = _run(tmp_path, env)
        assert proc.returncode != 0, env


def test_plugin_deselects_unassigned_n3(tmp_path):
    _write_suite(tmp_path)
    want = P.assign(NIDS_SCRATCH, 3)
    got = []
    for i in (0, 1, 2):
        proc = _run(tmp_path, {"GOVERNANCE_SHARD_INDEX": str(i),
                               "GOVERNANCE_SHARD_COUNT": "3"})
        assert proc.returncode in (0, 5), proc.stderr
        got.append(sorted(_collected(proc)))
    assert sorted(got[0] + got[1] + got[2]) == sorted(NIDS_SCRATCH)
    for i in (0, 1, 2):
        assert set(got[i]) == set(want[i])
    assert not (set(got[0]) & set(got[1]) or set(got[0]) & set(got[2])
                or set(got[1]) & set(got[2]))

