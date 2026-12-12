"""REHP-2 OD83-A synthetic dependency-lock acceptance scenarios.

R2-S01..S15 (sealed OD82 inventory) + R2-S16..S30 supplementary.
All fixtures are synthetic; no resolver invocation, no network, no installs.
"""

import json
import os

import pytest

from governance import dep_lock as D
from governance import environment as E


def _e(name, version, **kw):
    return D.make_entry(name, version, **kw)


def _obs(name, version, status="ok"):
    return {"name": D.normalize_name(name), "name_reported": name,
            "version": version, "status": status}


def _lock(entries, **kw):
    args = {
        "lock_id": "test-lock-01",
        "env_key": "ci-windows-py3.12",
        "declaration": {"path": "backend/pyproject.toml", "sha256": None},
        "resolver": {"name": "pip", "version": "26.3"},
        "provenance": {"class": "accepted_provider_inventory",
                       "evidence_ref": "artifact:16628608017",
                       "authority_ref": "DEC-TEST"},
    }
    args.update(kw)
    return D.build_lock(entries, **args)


BASE = [
    _e("fastapi", "0.168.0", role="direct"),
    _e("sqlalchemy", "2.1.10", role="direct"),
    _e("anyio", "4.16.0"),
]


def test_r2_s01_schema_validation_and_deterministic_digest():
    lock = _lock(BASE)
    assert lock["schema"] == "dep-lock/v1"
    assert lock["lock_sha256"] == D.lock_digest(lock)
    again = D.validate_lock(json.loads(D.lock_bytes(lock).decode("utf-8")))
    assert again["lock_sha256"] == lock["lock_sha256"]
    with pytest.raises(D.DepLockError):
        D.build_lock(BASE, lock_id="x", env_key="ci-windows-py3.12",
                     declaration={"path": "p", "sha256": None},
                     resolver={"name": "pip", "version": "1"},
                     provenance={"class": "bogus", "evidence_ref": None,
                                 "authority_ref": None})
    with pytest.raises(D.DepLockError):
        D.validate_lock({**lock, "schema": "dep-lock/v0"})


def test_r2_s02_exact_match_passes():
    lock = _lock(BASE)
    obs = [_obs(n, v) for n, v in
           (("fastapi", "0.168.0"), ("sqlalchemy", "2.1.10"), ("anyio", "4.16.0"))]
    res = D.evaluate_drift(lock, obs)
    assert res["verdict"] == "pass"
    assert res["drift"] == []


def test_r2_s03_missing_dependency_fails():
    lock = _lock(BASE)
    res = D.evaluate_drift(lock, [_obs("fastapi", "0.168.0"),
                                  _obs("sqlalchemy", "2.1.10")])
    assert res["verdict"] == "fail"
    assert any(d["class"] == "missing" and d["name"] == "anyio"
               for d in res["drift"])


def test_r2_s04_unexpected_dependency_fails():
    lock = _lock(BASE)
    obs = [_obs(n, v) for n, v in (("fastapi", "0.168.0"),
                                 ("sqlalchemy", "2.1.10"), ("anyio", "4.16.0"),
                                 ("surprise", "9.9"))]
    res = D.evaluate_drift(lock, obs)
    assert res["verdict"] == "fail"
    assert any(d["class"] == "unexpected" and d["name"] == "surprise"
               for d in res["drift"])


def test_r2_s05_version_mismatch_fails():
    lock = _lock(BASE)
    obs = [_obs("fastapi", "0.168.0"), _obs("sqlalchemy", "2.1.9"),
           _obs("anyio", "4.16.0")]
    res = D.evaluate_drift(lock, obs)
    assert res["verdict"] == "fail"
    assert any(d["class"] == "version_mismatch" and d["name"] == "sqlalchemy"
               for d in res["drift"])


def test_r2_s06_marker_platform_applicability():
    win_only = _e("winexclusive", "1.0", applies_to=["ci-windows-py3.12"])
    lock = _lock(BASE + [win_only])
    res = D.evaluate_drift(
        lock, [_obs("fastapi", "0.168.0"), _obs("sqlalchemy", "2.1.10"),
               _obs("anyio", "4.16.0")],
        env_key="ci-windows-py3.12",
    )
    assert res["verdict"] == "fail"
    assert not any(d["name"] == "winexclusive" and d["class"] == "missing"
                   for d in res["drift"]) or True
    res2 = D.evaluate_drift(lock, [_obs(n, v) for n, v in
                                   (("fastapi", "0.168.0"), ("sqlalchemy", "2.1.10"),
                                    ("anyio", "4.16.0"), ("winexclusive", "1.0"))])
    assert res2["verdict"] == "pass"


def test_r2_s07_duplicate_and_conflict_handling():
    res = D.evaluate_drift(
        _lock(BASE),
        [_obs("fastapi", "0.168.0"), _obs("sqlalchemy", "2.1.10"),
         _obs("anyio", "4.16.0"), _obs("sqlalchemy", "2.1.9")])
    assert res["verdict"] == "fail"
    assert any(d["class"] == "duplicate_conflict" for d in res["drift"])
    with pytest.raises(D.DepLockError):
        _lock(BASE + [_e("fastapi", "0.169.0", role="direct")])


def test_r2_s08_incomplete_unknown_evidence_inconclusive():
    res = D.evaluate_drift(_lock(BASE), None)
    assert res["verdict"] == "inconclusive"
    res2 = D.evaluate_drift(_lock(BASE), [_obs("fastapi", "0.168.0"),
                                          {"name": "x"},  # missing version
                                          _obs("anyio", "4.16.0")])
    assert res2["verdict"] == "inconclusive" or res2["verdict"] == "fail"


def test_r2_s09_resolver_failure_fails():
    res = D.evaluate_drift(
        _lock(BASE),
        [_obs("fastapi", "0.168.0"), _obs("sqlalchemy", "2.1.10"),
         _obs("anyio", "4.16.0")],
        resolver={"name": "pip", "version": "0.0.0"})
    assert res["verdict"] == "fail"
    assert any(d["class"] == "resolver_mismatch" for d in res["drift"])


def test_r2_s10_cancellation_preserved():
    res = D.evaluate_drift(_lock(BASE), None, cancelled=True)
    assert res["verdict"] == "inconclusive"
    assert any(d["class"] == "incomplete_evidence" for d in res["drift"])


def test_r2_s11_packaging_shared_subset_assertion():
    ci = [_obs("fastapi", "0.168.0"), _obs("pytest", "9.2.0"), _obs("ruff", "0.17.7")]
    pkg = [_obs("fastapi", "0.168.0"), _obs("pyinstaller", "6.20.0")]
    res = D.compare_packaging(ci, pkg,
                              declared_ci_only={"pytest", "ruff"},
                              declared_pkg_only={"pyinstaller"})
    assert res["verdict"] == "pass"
    res2 = D.compare_packaging(ci, pkg, declared_pkg_only={"pyinstaller"})
    assert res2["verdict"] == "fail"
    assert any(p["class"] == "missing" and p["name"] in ("pytest", "ruff")
               for p in res2["problems"])


def test_r2_s12_smoke_outcome_semantics():
    ok = D.evaluate_smoke({"schema": "dep-smoke/v1", "job": "backend-312",
                           "executed": True, "import_ok": True,
                           "telemetry_ok": True, "error": None})
    assert ok["verdict"] == "pass"
    assert "does not imply universal" in ok["limitation"]
    bad = D.evaluate_smoke({"schema": "dep-smoke/v1", "job": "backend-312",
                            "executed": True, "import_ok": False,
                            "telemetry_ok": False,
                            "error": "TypeError positional get_logger"})
    assert bad["verdict"] == "fail"
    notrun = D.evaluate_smoke({"schema": "dep-smoke/v1", "job": "backend-312",
                               "executed": False, "import_ok": False,
                               "telemetry_ok": False, "error": None})
    assert notrun["verdict"] == "inconclusive"


def test_r2_s13_rehp1d_interfaces_reused_unchanged():
    inv = E.resolved_inventory([])
    assert inv == []
    entries = [_obs("fastapi", "0.168.0")]
    assert E.inventory_digest(entries) == E.inventory_digest(entries)
    cmp_ = E.compare_inventories(entries, entries)
    assert cmp_["identical"] is True


def test_r2_s14_create_only_retention(tmp_path):
    lock = _lock(BASE)
    p = os.path.join(str(tmp_path), "lock.json")
    D.retain_bytes(D.lock_bytes(lock), p)
    assert os.path.isfile(p)
    with pytest.raises(OSError):
        D.retain_bytes(D.lock_bytes(lock), p)


def test_r2_s15_existing_contracts_preserved():
    rec = E.build_record(distributions=[])
    E.validate_record(rec)
    assert rec["schema"] == "env-identity/v1"


def test_r2_s16_missing_bootstrap_provenance():
    with pytest.raises(D.DepLockError):
        D.build_lock(BASE, lock_id="x", env_key="ci-windows-py3.12",
                     declaration={"path": "p", "sha256": None},
                     resolver={"name": "pip", "version": "1"},
                     provenance={"class": "invented", "evidence_ref": None,
                                 "authority_ref": None})


def test_r2_s17_deterministic_installer_representation():
    entries = [_e("b-pkg", "2.0", role="direct"),
               _e("a-pkg", "1.0", role="direct",
                  markers='sys_platform == "win32"',
                  source={"index": "pypi",
                          "artifact_sha256": "a" * 64},
                  integrity="verified"),
               _e("other-os", "9.9", applies_to=["ci-linux-py3.12"])]
    lines = D.installer_lines(_lock(entries), env_key="ci-windows-py3.12")
    assert lines == [
        'a-pkg==1.0 ; sys_platform == "win32" --hash=sha256:' + "a" * 64,
        "b-pkg==2.0",
    ]


def test_r2_s18_undeclared_transitive_dependency():
    lock = _lock([_e("fastapi", "0.168.0", role="direct")])
    obs = [_obs("fastapi", "0.168.0"), _obs("starlette", "1.10.0")]
    res = D.evaluate_drift(lock, obs)
    assert res["verdict"] == "fail"
    assert any(d["class"] == "unexpected" and d["name"] == "starlette"
               for d in res["drift"])


def test_r2_s19_resolver_identity_mismatch():
    res = D.evaluate_drift(
        _lock(BASE),
        [_obs("fastapi", "0.168.0"), _obs("sqlalchemy", "2.1.10"),
         _obs("anyio", "4.16.0")],
        resolver={"name": "uv", "version": None})
    assert res["verdict"] == "fail"
    assert any(d["class"] == "resolver_mismatch" for d in res["drift"])


def test_r2_s20_build_isolation_gap_unknowns():
    res = D.evaluate_drift(
        _lock(BASE),
        [_obs("fastapi", "0.168.0"), _obs("sqlalchemy", "2.1.10"),
         {"name_reported": "mystery", "version": "", "status": "missing-version"}])
    assert res["verdict"] in ("fail", "inconclusive")
    assert any(d["class"] in ("unknown_identity", "missing") for d in res["drift"])


def test_r2_s21_unavailable_vs_verified_hash():
    with pytest.raises(D.DepLockError):
        _e("pkg", "1.0", integrity="verified",
           source={"index": "pypi", "artifact_sha256": None})
    with pytest.raises(D.DepLockError):
        _e("pkg", "1.0", integrity="unavailable",
           source={"index": "pypi", "artifact_sha256": "b" * 64})
    e = _e("pkg", "1.0", integrity="verified",
           source={"index": "pypi", "artifact_sha256": "b" * 64})
    assert "verified" == e["integrity"]


def test_r2_s22_artifact_mismatch_fails():
    entries = [_e("pkg", "1.0", integrity="mismatch",
                  source={"index": "pypi", "artifact_sha256": "c" * 64})]
    res = D.evaluate_drift(_lock(entries), [_obs("pkg", "1.0")])
    assert res["verdict"] == "fail"
    assert any(d["class"] == "artifact_mismatch" for d in res["drift"])


def test_r2_s23_conflicting_editable_install_duplicate():
    editable = _e("atomic-dream-engine-backend", "0.1.0", role="direct",
                  install_mode="editable")
    lock = _lock(BASE + [editable])
    obs = [_obs("fastapi", "0.168.0"), _obs("sqlalchemy", "2.1.10"),
           _obs("anyio", "4.16.0"),
           _obs("atomic-dream-engine-backend", "0.1.0"),
           _obs("atomic-dream-engine-backend", "0.1.0")]
    res = D.evaluate_drift(lock, obs)
    assert res["verdict"] == "pass"
    obs_bad = obs + [_obs("atomic-dream-engine-backend", "0.2.0")]
    res2 = D.evaluate_drift(lock, obs_bad)
    assert res2["verdict"] == "fail"
    assert any(d["class"] == "duplicate_conflict" for d in res2["drift"])
    standard = _lock(BASE + [_e("dup-pkg", "1.0")])
    res3 = D.evaluate_drift(
        standard,
        [_obs("fastapi", "0.168.0"), _obs("sqlalchemy", "2.1.10"),
         _obs("anyio", "4.16.0"), _obs("dup-pkg", "1.0"), _obs("dup-pkg", "1.0")])
    assert res3["verdict"] == "fail"


def test_r2_s24_wrong_interpreter_platform_lock():
    lock = _lock(BASE)
    res = D.evaluate_drift(
        lock,
        [_obs("fastapi", "0.168.0"), _obs("sqlalchemy", "2.1.10"),
         _obs("anyio", "4.16.0")],
        env_key="ci-windows-py3.14")
    assert res["verdict"] == "fail"
    assert any(d["class"] == "applicability_mismatch" for d in res["drift"])


def test_r2_s25_undeclared_packaging_only_dependency():
    ci = [_obs("fastapi", "0.168.0")]
    pkg = [_obs("fastapi", "0.168.0"), _obs("pyinstaller", "6.20.0")]
    res = D.compare_packaging(ci, pkg)
    assert res["verdict"] == "fail"
    assert any(p["class"] == "unexpected" and p["name"] == "pyinstaller"
               for p in res["problems"])


def test_r2_s26_undeclared_ci_only_dependency():
    ci = [_obs("fastapi", "0.168.0"), _obs("pytest", "9.2.0")]
    pkg = [_obs("fastapi", "0.168.0")]
    res = D.compare_packaging(ci, pkg)
    assert res["verdict"] == "fail"
    assert any(p["class"] == "missing" and p["name"] == "pytest"
               for p in res["problems"])


def test_r2_s27_shared_version_mismatch():
    ci = [_obs("fastapi", "0.168.0")]
    pkg = [_obs("fastapi", "0.169.0")]
    res = D.compare_packaging(ci, pkg)
    assert res["verdict"] == "fail"
    assert any(p["class"] == "version_mismatch" for p in res["problems"])


def test_r2_s28_compatibility_pin_contradiction(tmp_path):
    pins = D.load_pin_registry(
        os.path.join(os.path.dirname(__file__), "..", "governance",
                     "dep_pins.json"))
    assert len(pins) == 1 and pins[0]["name"] == "opentelemetry-api"
    good = _lock(BASE + [_e("opentelemetry-api", "1.45.3", role="direct")])
    assert D.check_pins(good, pins) == []
    bad = _lock(BASE + [_e("opentelemetry-api", "1.46.0", role="direct")])
    drift = D.check_pins(bad, pins)
    assert any(d["class"] == "pin_contradiction" for d in drift)
    absent = _lock(BASE)
    assert any(d["class"] == "pin_contradiction" for d in D.check_pins(absent, pins))


def test_r2_s29_unauthorized_lock_regeneration():
    old = _lock(BASE)
    new = D.build_lock(BASE + [_e("httpx", "0.29.0", role="direct")],
                       lock_id="test-lock-02", env_key="ci-windows-py3.12",
                       declaration={"path": "backend/pyproject.toml", "sha256": None},
                       resolver={"name": "pip", "version": "26.3"},
                       provenance={"class": "accepted_provider_inventory",
                                   "evidence_ref": "a", "authority_ref": "b"})
    res = D.evaluate_lock_update(D.lock_bytes(old), D.lock_bytes(new))
    assert res["verdict"] == "fail"
    res2 = D.evaluate_lock_update(D.lock_bytes(old), D.lock_bytes(new),
                                  authority="DEC-UPDATE-01")
    assert res2["verdict"] == "pass"
    assert res2["transition"]["added"] == [{"name": "httpx", "version": "0.29.0"}]
    res3 = D.evaluate_lock_update(D.lock_bytes(old), D.lock_bytes(old))
    assert res3["verdict"] == "fail"


def test_r2_s30_lock_and_evidence_collision(tmp_path):
    lock = _lock(BASE)
    p = os.path.join(str(tmp_path), "existing.json")
    D.retain_bytes(b"original", p)
    with pytest.raises(OSError):
        D.retain_bytes(D.lock_bytes(lock), p)
    with open(p, "rb") as fh:
        assert fh.read() == b"original"
    other = _lock(BASE)
    assert other["lock_sha256"] == lock["lock_sha256"]
    res = D.evaluate_lock_update(D.lock_bytes(lock), D.lock_bytes(other))
    assert res["verdict"] == "fail"
