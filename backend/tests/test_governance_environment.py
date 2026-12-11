"""env-identity:v1 contract tests (REHP-1D, ENV-T01..T24)."""

from __future__ import annotations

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
    assert cmp["environment_equivalence"] == "not-claimed"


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
    assert cmp["environment_equivalence"] == "not-claimed"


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
    assert not (tmp_path / "env.json.partial").exists()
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
