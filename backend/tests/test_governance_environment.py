"""env-identity:v1 contract tests (REHP-1D, ENV-T01..T24)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from governance import environment as E
from governance import evidence_schema as S


class FakeDist:
    """Minimal importlib.metadata Distribution stand-in (injected, no
    environment probing)."""

    def __init__(self, name, version):
        self.metadata = {"Name": name} if name is not None else {}
        self.version = version


def _dists(*pairs):
    return [FakeDist(n, v) for (n, v) in pairs]


def _rec(dists=None, **kw):
    kw.setdefault("env_key", "ci-windows-py3.12")
    kw.setdefault("source", "ci")
    return E.build_record(distributions=dists if dists is not None else _dists(("pytest", "9.2.0")), **kw)


C40 = "a" * 40
C40B = "b" * 40


def test_t01_valid_record_builds_and_validates():
    r = _rec(ci_run_id="1", ci_attempt="1", ci_job="backend-312", commit=C40, tree=C40B, source="ci")
    assert E.validate_record(r) is r


def test_t02_interpreter_binding_observed():
    r = _rec()
    for k in ("implementation", "version", "platform", "machine", "pytest"):
        assert isinstance(r["interpreter"][k], str) and r["interpreter"][k]
    assert r["classes"]["interpreter"] == "observed"


def test_t03_platform_and_env_key_binding():
    r = _rec(env_key="local-windows-py3.14", source="local")
    assert r["env_key"] == "local-windows-py3.14"
    assert set(r["platform"].keys()) == {"system", "release", "machine"}
    assert r["binding"]["source"] == "local"
    with pytest.raises(E.EnvironmentRecordError):
        E.validate_record(_rec(env_key="weird-key"))


@pytest.mark.parametrize(
    "given,expected",
    [
        ("Foo_Bar.Baz", "foo-bar-baz"),
        ("A--B", "a-b"),
        ("x.y__Z", "x-y-z"),
        ("simple", "simple"),
        ("Opentelemetry-API", "opentelemetry-api"),
    ],
)
def test_t04_distribution_name_normalization(given, expected):
    assert E.normalize_distribution_name(given) == expected


def test_t05_deterministic_sorting():
    entries = E.resolved_inventory(
        _dists(("b-pkg", "2.0"), ("a-pkg", "1.0"), ("a-pkg", "0.9"))
    )
    assert [(e["name"], e["version"]) for e in entries] == [
        ("a-pkg", "0.9"),
        ("a-pkg", "1.0"),
        ("b-pkg", "2.0"),
    ]


def test_t06_enumeration_order_independence():
    a = E.resolved_inventory(_dists(("x", "1"), ("y", "2"), ("z", "3")))
    b = E.resolved_inventory(_dists(("z", "3"), ("x", "1"), ("y", "2")))
    assert a == b
    assert E.inventory_digest(a) == E.inventory_digest(b)


def test_t07_inventory_digest_stable_and_hex64():
    d = E.inventory_digest(E.resolved_inventory(_dists(("x", "1"))))
    assert isinstance(d, str) and len(d) == 64
    assert d == E.inventory_digest(E.resolved_inventory(_dists(("x", "1"))))


def test_t08_inventory_digest_independent_of_execution_binding():
    a = _rec(commit=C40, ci_run_id="111", ci_attempt="1", ci_job="j1")
    b = _rec(commit=C40B, ci_run_id="999", ci_attempt="7", ci_job="j2")
    assert a["resolved_inventory"]["sha256"] == b["resolved_inventory"]["sha256"]
    assert a["record_sha256"] != b["record_sha256"]


def test_t09_complete_record_binding():
    r = _rec(commit=C40, tree=C40B, ci_run_id="r", ci_attempt="a", ci_job="j")
    assert r["binding"] == {
        "source": "ci",
        "commit": C40,
        "tree": C40B,
        "ci_run_id": "r",
        "ci_attempt": "a",
        "ci_job": "j",
    }
    assert E.validate_record(r)


def test_t10_exact_inventory_comparison_identical():
    a = _rec()
    b = _rec()
    cmp = E.compare_records(a, b)
    assert cmp["inventory"]["identical"] is True
    assert cmp["documented_equivalence"]["equal"] is True


def test_t11_added_distribution():
    a = _rec(dists=_dists(("x", "1")))
    b = _rec(dists=_dists(("x", "1"), ("new", "2")))
    cmp = E.compare_records(a, b)["inventory"]
    assert cmp["added"] == [{"name": "new", "version": "2"}]
    assert cmp["removed"] == []
    assert cmp["identical"] is False


def test_t12_removed_distribution():
    a = _rec(dists=_dists(("x", "1"), ("gone", "1")))
    b = _rec(dists=_dists(("x", "1")))
    cmp = E.compare_records(a, b)["inventory"]
    assert cmp["removed"] == [{"name": "gone", "version": "1"}]


def test_t13_changed_version():
    a = _rec(dists=_dists(("x", "1")))
    b = _rec(dists=_dists(("x", "2")))
    cmp = E.compare_records(a, b)["inventory"]
    assert cmp["changed_version"] == [
        {"name": "x", "base_versions": ["1"], "other_versions": ["2"]}
    ]


def test_t14_conflicting_and_identical_duplicates_preserved():
    d = _dists(("dup", "1"), ("dup", "1"), ("conf", "1"), ("conf", "2"))
    r = _rec(dists=d)
    inv = r["resolved_inventory"]
    assert inv["count"] == 4
    assert inv["identical_duplicates"] == ["dup"]
    assert inv["conflicting_duplicates"] == [
        {"name": "conf", "versions": ["1", "2"]}
    ]
    assert E.validate_record(r)


def test_t15_missing_and_malformed_metadata_statuses():
    d = _dists((None, "1"), ("named", None))
    r = _rec(dists=d)
    statuses = {e["status"] for e in r["resolved_inventory"]["entries"]}
    assert statuses == {"missing-name", "missing-version"}
    assert E.validate_record(r)


def test_t16_incomplete_inventory_rejected():
    r = _rec()
    r["resolved_inventory"]["count"] += 1
    r["record_sha256"] = E.record_digest(r)
    with pytest.raises(E.EnvironmentRecordError):
        E.validate_record(r)


def test_t17_digest_mismatch_rejected():
    r = _rec()
    r["resolved_inventory"]["sha256"] = "0" * 64
    r["record_sha256"] = E.record_digest(r)
    with pytest.raises(E.EnvironmentRecordError):
        E.validate_record(r)


def test_t18_invalid_execution_binding_rejected():
    r = _rec(commit="not-hex")
    r["record_sha256"] = E.record_digest(r)
    with pytest.raises(E.EnvironmentRecordError):
        E.validate_record(r)


def test_t19_interpreter_platform_differences_compared():
    a = _rec()
    b = _rec(interpreter={"implementation": "X", "version": "0", "platform": "y", "machine": "z", "pytest": "0"})
    cmp = E.compare_records(a, b)
    assert cmp["interpreter_equal"] is False
    assert cmp["inventory"]["identical"] is True
    assert cmp["documented_equivalence"]["equal"] is False


def test_t20_unknown_and_local_bindings_preserved_not_fabricated():
    r = _rec(source="local", env_key="local-windows-py3.14")
    assert r["binding"]["ci_run_id"] is None
    assert r["binding"]["ci_job"] is None
    assert E.validate_record(r)
    r2 = _rec(source="local", env_key="local-windows-py3.14", ci_run_id="x")
    with pytest.raises(E.EnvironmentRecordError):
        E.validate_record(r2)


def test_t21_sensitive_fields_excluded():
    r = _rec()
    text = S.canonical_json_bytes(r).decode("utf-8")
    for forbidden in ("username", "user", "node", "hostname", "home", "path", "token", "secret", "credential", "url"):
        assert f'"{forbidden}"' not in text
    assert "uname" not in r["platform"]


def test_t22_create_only_retention_collision_safe(tmp_path):
    dest = tmp_path / "env.json"
    data = E.record_bytes(_rec())
    E.retain_bytes(data, str(dest))
    assert dest.read_bytes() == data
    with pytest.raises(FileExistsError):
        E.retain_bytes(data, str(dest))
    assert not list(tmp_path.glob("env.json.partial-*"))
    with open(dest, encoding="utf-8") as fh:
        E.validate_record(S.strict_json_loads(fh.read()))


def test_t23_bounded_and_malformed_inputs_rejected():
    r = _rec()
    r["resolved_inventory"]["entries"] = [
        {"name": "x" * 300, "name_reported": "x" * 300, "version": "1", "status": "ok"}
    ]
    r["resolved_inventory"]["sha256"] = E.inventory_digest(
        E.resolved_inventory(_dists(("x", "1")))
    )
    r["record_sha256"] = E.record_digest(r)
    with pytest.raises(E.EnvironmentRecordError):
        E.validate_record(r)
    r2 = _rec()
    r2["extra"] = 1
    with pytest.raises(E.EnvironmentRecordError):
        E.validate_record(r2)
    with pytest.raises(E.EnvironmentRecordError):
        E.validate_record({"schema": "other/v9"})


def test_t24_canonical_serialization_strict_roundtrip(tmp_path):
    r = _rec(commit=C40)
    dest = tmp_path / "r.json"
    E.retain_bytes(E.record_bytes(r), str(dest))
    raw = dest.read_text(encoding="utf-8")
    assert raw.endswith("\n")
    loaded = S.strict_json_loads(raw)
    assert E.validate_record(loaded) == r
    with pytest.raises(ValueError):
        S.strict_json_loads('{"a":1,"a":2}')


def test_t25_check_record_independent_binding(tmp_path):
    r = _rec(commit=C40, ci_run_id="run1", ci_attempt="2", ci_job="j")
    dest = tmp_path / "r.json"
    E.retain_bytes(E.record_bytes(r), str(dest))
    assert E.check_record(
        str(dest), expect_commit=C40, expect_run="run1",
        expect_attempt="2", expect_job="j", expect_env_key="ci-windows-py3.12",
    )
    with pytest.raises(E.EnvironmentRecordError):
        E.check_record(str(dest), expect_job="other")
    with pytest.raises(E.EnvironmentRecordError):
        E.check_record(str(dest), expect_env_key="local-windows-py3.14")


def test_t26_duplicate_key_rejected_in_record_parse(tmp_path):
    dest = tmp_path / "dup.json"
    dest.write_text('{"schema":"env-identity/v1","schema":"env-identity/v1"}', encoding="utf-8")
    with pytest.raises(ValueError):
        E.check_record(str(dest))


def test_t27_compare_interpreter_platform_envkey_fields():
    a = _rec(env_key="ci-windows-py3.12")
    b = _rec(env_key="ci-windows-py3.14")
    cmp = E.compare_records(a, b)
    assert cmp["env_key_equal"] is False
    assert cmp["platform_equal"] is True


# ------------------------- OD72 / ENV-R1 corrective coverage -----------------

CI_YML = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"


def test_r1_03_upload_retention_statics():
    """ENV-R1-02/R1-03 static: required env uploads fail closed and are
    retained on failure paths (static check - provider behavior pending)."""
    text = CI_YML.read_text(encoding="utf-8")
    blocks = [b for b in text.split("- name: ")
              if "upload-artifact@" in b and "environment-identity-" in b]
    assert len(blocks) == 3
    assert all("if-no-files-found: error" in b for b in blocks)
    assert all("if: always() && !cancelled()" in b for b in blocks)
    emits = [b for b in text.split("- name: ") if "governance.environment emit" in b]
    assert len(emits) == 3
    assert all("governance.environment check" in b for b in emits)


def test_r1_04_normalized_spelling_variants_in_inventory():
    entries = E.resolved_inventory(_dists(("Foo_Bar.Baz", "1"), ("foo-bar-baz", "1")))
    names = [e["name"] for e in entries]
    assert names == ["foo-bar-baz", "foo-bar-baz"]
    assert entries[0]["name_reported"] != entries[1]["name_reported"]
    # same normalized name + same version -> identical duplicate group member
    r = _rec(dists=_dists(("Foo_Bar.Baz", "1"), ("foo-bar-baz", "1")))
    assert "foo-bar-baz" in r["resolved_inventory"]["identical_duplicates"]


def test_r1_05_raw_metadata_in_record_digest_scope():
    a = _rec(dists=_dists(("Foo_Bar", "1")))
    b = _rec(dists=_dists(("foo-bar", "1")))
    assert a["resolved_inventory"]["sha256"] != b["resolved_inventory"]["sha256"]
    assert a["record_sha256"] != b["record_sha256"]


def test_r1_06_conflicting_duplicates_not_acceptance_eligible():
    r = _rec(dists=_dists(("conf", "1"), ("conf", "2")))
    inv = r["resolved_inventory"]
    assert inv["completeness"] == "incomplete"
    assert E.validate_record(r)  # structurally valid diagnostic record


def test_r1_07_missing_metadata_completeness():
    r = _rec(dists=_dists((None, "1"), ("named", None)))
    assert r["resolved_inventory"]["completeness"] == "incomplete"
    assert E.validate_record(r)


def test_r1_08_documented_equivalence_boundary():
    a = _rec(commit=C40)
    b = _rec(commit=C40B)  # same interpreter version, inventory, source
    eq = E.compare_records(a, b)["documented_equivalence"]
    assert eq["equal"] is True
    assert "documented equivalence class only" in eq["claim"]
    c = _rec(source="local", env_key="local-windows-py3.14")
    eq2 = E.compare_records(a, c)["documented_equivalence"]
    assert eq2["equal"] is False  # different source


def test_r1_09_concurrent_retention_writers(tmp_path):
    dest = tmp_path / "env.json"
    E.retain_bytes(E.record_bytes(_rec(commit=C40)), str(dest))
    with pytest.raises(FileExistsError):
        E.retain_bytes(E.record_bytes(_rec(commit=C40B)), str(dest))
    # first writer's bytes preserved; no partials left behind
    assert dest.read_bytes() == E.record_bytes(_rec(commit=C40))
    assert not list(tmp_path.glob("env.json.partial-*"))


def test_r1_10_interrupted_partial_identifiable_not_blocking(tmp_path):
    dest = tmp_path / "env.json"
    (tmp_path / "env.json.partial-999999").write_bytes(b"interrupted")
    E.retain_bytes(E.record_bytes(_rec()), str(dest))
    assert dest.exists()
    # foreign leftover partial is identifiable, not silently consumed
    assert (tmp_path / "env.json.partial-999999").read_bytes() == b"interrupted"


def test_r1_11_local_vs_ci_binding_semantics():
    local = _rec(source="local", env_key="local-windows-py3.14", commit=C40, tree=C40B)
    assert E.validate_record(local)
    assert local["binding"]["commit"] == C40  # local provenance preserved
    ci = _rec(commit=C40, tree=C40B)  # ci source, fields asserted-unavailable
    assert E.validate_record(ci)


def test_r1_12_independent_binding_rejection(tmp_path):
    r = _rec(commit=C40, tree=C40B, ci_run_id="r", ci_attempt="1", ci_job="j")
    dest = tmp_path / "r.json"
    E.retain_bytes(E.record_bytes(r), str(dest))
    assert E.check_record(str(dest), expect_commit=C40, expect_tree=C40B)
    for bad in ("expect_commit", "expect_tree"):
        kw = {bad: "f" * 40}
        with pytest.raises(E.EnvironmentRecordError):
            E.check_record(str(dest), **kw)


def test_r1_13_incomplete_flag_validated_for_consistency():
    r = _rec(dists=_dists(("conf", "1"), ("conf", "2")))
    r["resolved_inventory"]["completeness"] = "complete"  # tamper
    r["record_sha256"] = E.record_digest(r)
    with pytest.raises(E.EnvironmentRecordError):
        E.validate_record(r)


# ----------------- REHP-3-A2: explicit shard identity binding (F-2-628)

def test_env_t25_shard_binding_roundtrip(tmp_path):
    rec = _rec(commit=C40, tree=C40B, ci_run_id="1", ci_attempt="1",
               ci_job="backend-312", shard_index=0, shard_count=2)
    E.validate_record(rec)
    assert rec["binding"]["shard"] == {"index": 0, "count": 2}
    dest = tmp_path / "s.json"
    E.retain_bytes(E.record_bytes(rec), str(dest))
    checked = E.check_record(
        str(dest), expect_commit=C40, expect_tree=C40B, expect_run="1",
        expect_attempt="1", expect_job="backend-312",
        expect_env_key="ci-windows-py3.12",
        expect_shard_index=0, expect_shard_count=2)
    assert checked["binding"]["shard"]["index"] == 0


def test_env_t26_wrong_shard_identity_rejected(tmp_path):
    rec = _rec(commit=C40, tree=C40B, shard_index=0, shard_count=2)
    dest = tmp_path / "s.json"
    E.retain_bytes(E.record_bytes(rec), str(dest))
    for kw in ({"expect_shard_index": 1, "expect_shard_count": 2},
               {"expect_shard_index": 0, "expect_shard_count": 3},
               {"expect_shard_count": 4}):
        with pytest.raises(E.EnvironmentRecordError):
            E.check_record(str(dest), **kw)


def test_env_t27_shard_expectation_requires_binding(tmp_path):
    # Historical unsharded record + shard expectation = fail, not reinterpret.
    rec = _rec(commit=C40, tree=C40B)
    assert "shard" not in rec["binding"]
    dest = tmp_path / "s.json"
    E.retain_bytes(E.record_bytes(rec), str(dest))
    with pytest.raises(E.EnvironmentRecordError, match="shard"):
        E.check_record(str(dest), expect_shard_index=0)


def test_env_t28_partial_shard_args_rejected():
    with pytest.raises(E.EnvironmentRecordError):
        _rec(shard_index=0)                    # index without count
    with pytest.raises(E.EnvironmentRecordError):
        _rec(shard_count=2)                    # count without index


def test_env_t29_shard_bounds_enforced():
    for kw in ({"shard_index": -1, "shard_count": 2},
               {"shard_index": 2, "shard_count": 2},
               {"shard_index": 0, "shard_count": 0},
               {"shard_index": 0, "shard_count": 65},
               {"shard_index": True, "shard_count": 2},
               {"shard_index": "0", "shard_count": 2}):
        with pytest.raises(E.EnvironmentRecordError):
            _rec(**kw)


def test_env_t30_malformed_shard_binding_rejected():
    rec = _rec(commit=C40, tree=C40B, shard_index=1, shard_count=2)
    for bad in ({"index": 1},                          # missing count
                {"index": 1, "count": 2, "extra": 1},  # extra key
                {"index": 5, "count": 2},              # index >= count
                "not-a-dict"):
        tampered = json.loads(json.dumps(rec))
        tampered["binding"]["shard"] = bad
        tampered["record_sha256"] = E.record_digest(tampered)
        with pytest.raises(E.EnvironmentRecordError):
            E.validate_record(tampered)


def test_env_t31_historical_unsharded_record_preserved():
    # Binding without a shard key remains schema-valid and unmodified.
    rec = _rec(commit=C40, tree=C40B, ci_run_id="1", ci_attempt="1",
               ci_job="backend-312")
    assert E.validate_record(rec) is rec
    assert set(rec["binding"].keys()) == {
        "source", "commit", "tree", "ci_run_id", "ci_attempt", "ci_job"}


def test_env_t32_record_digest_covers_shard():
    a = _rec(commit=C40, tree=C40B, shard_index=0, shard_count=2)
    b = _rec(commit=C40, tree=C40B, shard_index=1, shard_count=2)
    c = _rec(commit=C40, tree=C40B)
    assert len({a["record_sha256"], b["record_sha256"],
                c["record_sha256"]}) == 3
