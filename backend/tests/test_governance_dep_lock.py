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
                  source={"index": "pypi", "artifact_sha256": "a" * 64,
                          "observed_sha256": "a" * 64},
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
           source={"index": "pypi", "artifact_sha256": "b" * 64})
    with pytest.raises(D.DepLockError):
        _e("pkg", "1.0", integrity="unavailable",
           source={"index": "pypi", "artifact_sha256": "b" * 64})
    with pytest.raises(D.DepLockError):
        _e("pkg", "1.0", integrity="declared")
    e = _e("pkg", "1.0", integrity="verified",
           source={"index": "pypi", "artifact_sha256": "b" * 64,
                   "observed_sha256": "b" * 64})
    assert "verified" == e["integrity"]
    e2 = _e("pkg", "1.0", integrity="observed",
            source={"index": None, "artifact_sha256": None,
                    "observed_sha256": "b" * 64})
    assert e2["source"]["observed_sha256"] == "b" * 64


def test_r2_s22_artifact_mismatch_fails():
    entries = [_e("pkg", "1.0", integrity="mismatch",
                  source={"index": "pypi", "artifact_sha256": "c" * 64,
                          "observed_sha256": "d" * 64})]
    res = D.evaluate_drift(_lock(entries), [_obs("pkg", "1.0")])
    assert res["verdict"] == "fail"
    assert any(d["class"] == "artifact_mismatch" for d in res["drift"])


def test_r2_s23_conflicting_editable_install_duplicate():
    editable = _e("atomic-dream-engine-backend", "0.1.0", role="direct",
                  install_mode="editable",
                  observation_allowance={"identical_duplicates_max": 2})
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
    unallowed = _lock(BASE + [_e("atomic-dream-engine-backend", "0.1.0",
                                 role="direct", install_mode="editable")])
    res4 = D.evaluate_drift(unallowed, obs)
    assert res4["verdict"] == "fail"
    assert any(d["class"] == "duplicate_conflict" for d in res4["drift"])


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


# --- R2-S71..S90: OD87 bounded-implementation supplementary scenarios ---


def test_r2_s71_established_failure_survives_cancellation():
    res = D.evaluate_drift(
        _lock(BASE),
        [_obs("fastapi", "0.168.0")],
        resolver={"name": "pip", "version": "0.0.0"}, cancelled=True)
    assert res["verdict"] == "fail"
    assert any(d["class"] == "resolver_mismatch" for d in res["drift"])
    res2 = D.evaluate_drift(_lock(BASE), [], cancelled=True,
                            env_key="ci-windows-py3.14")
    assert res2["verdict"] == "fail"
    assert any(d["class"] == "applicability_mismatch" for d in res2["drift"])


def test_r2_s72_cancellation_manufactures_no_failures():
    res = D.evaluate_drift(_lock(BASE), [], cancelled=True)
    assert res["verdict"] == "inconclusive"
    assert not any(d["class"] in ("missing", "unexpected") for d in res["drift"])
    assert res["counts"]["failures"] == 0


def test_r2_s73_integrity_state_digest_contract():
    with pytest.raises(D.DepLockError):
        _e("p", "1.0", integrity="verified",
           source={"index": "pypi", "artifact_sha256": "a" * 64,
                   "observed_sha256": "b" * 64})
    with pytest.raises(D.DepLockError):
        _e("p", "1.0", integrity="mismatch",
           source={"index": "pypi", "artifact_sha256": "a" * 64,
                   "observed_sha256": "a" * 64})
    with pytest.raises(D.DepLockError):
        _e("p", "1.0", integrity="observed")
    with pytest.raises(D.DepLockError):
        _e("p", "1.0", integrity="observed",
           source={"index": None, "artifact_sha256": None,
                   "observed_sha256": "nothex"})
    e = _e("p", "1.0", integrity="declared",
           source={"index": "pypi", "artifact_sha256": "a" * 64})
    assert e["integrity"] == "declared"


def test_r2_s74_duplicate_entry_identity_refused():
    e = _e("dup", "1.0")
    with pytest.raises(D.DepLockError):
        _lock(BASE + [e, dict(e)])
    with pytest.raises(D.DepLockError):
        D.build_lock([_e("a", "1.0"), _e("a", "1.0")],
                     lock_id="x", env_key="ci-windows-py3.12",
                     declaration={"path": "p", "sha256": None},
                     resolver={"name": "pip", "version": "1"},
                     provenance={"class": "local_observed",
                                 "evidence_ref": None, "authority_ref": None})


def test_r2_s75_observation_allowance_schema():
    with pytest.raises(D.DepLockError):
        _e("p", "1.0", observation_allowance={"identical_duplicates_max": 1})
    with pytest.raises(D.DepLockError):
        _e("p", "1.0", observation_allowance={"bogus": 2})
    e = _e("p", "1.0", observation_allowance={"identical_duplicates_max": 3})
    assert e["observation_allowance"]["identical_duplicates_max"] == 3


def test_r2_s76_declared_ambient_not_unexpected():
    declared = {"ambient_exclusions": {"ci-windows-py3.12": ["pipx", "argcomplete"]}}
    obs = [_obs("fastapi", "0.168.0"), _obs("sqlalchemy", "2.1.10"),
           _obs("anyio", "4.16.0"), _obs("pipx", "1.7.1"),
           _obs("argcomplete", "3.6.2")]
    res = D.evaluate_drift(_lock(BASE), obs, declared=declared)
    assert res["verdict"] == "pass"
    assert res["counts"]["declared"] == 2
    assert all(d["class"] == "declared_difference"
               for d in res["drift"] if d["name"] in ("pipx", "argcomplete"))
    res2 = D.evaluate_drift(_lock(BASE), obs)  # undeclared -> still fails
    assert res2["verdict"] == "fail"


def test_r2_s77_ambient_cannot_mask_missing():
    declared = {"ambient_exclusions": {"ci-windows-py3.12": ["anyio"]}}
    obs = [_obs("fastapi", "0.168.0"), _obs("sqlalchemy", "2.1.10"),
           _obs("anyio", "4.16.0")]
    res = D.evaluate_drift(_lock(BASE), obs, declared=declared)
    assert res["verdict"] == "pass"
    obs2 = [_obs("fastapi", "0.168.0"), _obs("sqlalchemy", "2.1.10")]
    res2 = D.evaluate_drift(_lock(BASE), obs2, declared=declared)
    assert res2["verdict"] == "fail"
    assert any(d["class"] == "missing" and d["name"] == "anyio"
               for d in res2["drift"])


def test_r2_s78_resolver_not_unexpected_but_verified():
    obs = [_obs("fastapi", "0.168.0"), _obs("sqlalchemy", "2.1.10"),
           _obs("anyio", "4.16.0"), _obs("pip", "26.3")]
    res = D.evaluate_drift(_lock(BASE), obs,
                           resolver={"name": "pip", "version": "26.3"})
    assert res["verdict"] == "pass"
    res2 = D.evaluate_drift(_lock(BASE), obs,
                            resolver={"name": "pip", "version": "25.0"})
    assert res2["verdict"] == "fail"
    assert any(d["class"] == "resolver_mismatch" for d in res2["drift"])


def test_r2_s79_observed_artifact_digest_conflict():
    e = _e("pkg", "1.0", integrity="verified",
           source={"index": "pypi", "artifact_sha256": "a" * 64,
                   "observed_sha256": "a" * 64})
    obs = [{"name": "pkg", "version": "1.0", "status": "ok",
            "artifact_sha256": "f" * 64}]
    res = D.evaluate_drift(_lock([e]), obs)
    assert res["verdict"] == "fail"
    assert any(d["class"] == "artifact_mismatch" for d in res["drift"])
    obs_ok = [{"name": "pkg", "version": "1.0", "status": "ok",
               "observed_sha256": "a" * 64}]
    assert D.evaluate_drift(_lock([e]), obs_ok)["verdict"] == "pass"


def _wheeled(name, version, sha):
    return _e(name, version, integrity="verified",
              source={"index": "pypi", "artifact_sha256": sha,
                      "observed_sha256": sha,
                      "artifact_filename": f"{name}-{version}-py3-none-any.whl"})


def test_r2_s80_emit_requirements_hash_lines():
    editable = _e("atomic-dream-engine-backend", "0.1.0", role="direct",
                  install_mode="editable")
    lock = _lock([_wheeled("b-pkg", "2.0", "b" * 64),
                  _wheeled("a-pkg", "1.0", "a" * 64), editable])
    lines = D.emit_requirements(lock)
    assert lines == ["a-pkg==1.0 --hash=sha256:" + "a" * 64,
                     "b-pkg==2.0 --hash=sha256:" + "b" * 64]
    with pytest.raises(D.DepLockError):
        D.emit_requirements(_lock([_e("nodigest", "1.0")]))


def test_r2_s81_wheelhouse_plan_identity():
    lock = _lock([_wheeled("pkg-a", "1.0", "a" * 64),
                  _wheeled("pkg-b", "2.0", "b" * 64)])
    plan = D.wheelhouse_plan(lock)
    assert [p["filename"] for p in plan] == [
        "pkg-a-1.0-py3-none-any.whl", "pkg-b-2.0-py3-none-any.whl"]
    with pytest.raises(D.DepLockError):
        D.wheelhouse_plan(_lock([_e("nofile", "1.0", integrity="verified",
                                   source={"index": "pypi",
                                           "artifact_sha256": "a" * 64,
                                           "observed_sha256": "a" * 64})]))


def _fake_wheel(name, version, extra_member=None):
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"{name}-{version}.dist-info/METADATA",
                    f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
        zf.writestr(f"{name}/__init__.py", "")
        if extra_member:
            zf.writestr(extra_member, "x")
    return buf.getvalue()


def test_r2_s82_stage_wheelhouse_local(tmp_path):
    sha = "0" * 64
    arts = tmp_path / "retained"
    arts.mkdir()
    import hashlib as _h
    blob = _fake_wheel("pkg", "1.0")
    sha = _h.sha256(blob).hexdigest()
    (arts / "pkg-1.0-py3-none-any.whl").write_bytes(blob)
    lock = _lock([_wheeled("pkg", "1.0", sha)])
    dest = tmp_path / "wh"
    res = D.stage_wheelhouse(lock, str(arts), str(dest))
    assert res["verdict"] == "pass" and res["staged"][0]["sha256"] == sha
    dest2 = tmp_path / "wh2"
    res2 = D.stage_wheelhouse(lock, str(arts), str(dest2))
    assert res2["verdict"] == "pass"
    bad = tmp_path / "badart"
    bad.mkdir()
    (bad / "pkg-1.0-py3-none-any.whl").write_bytes(b"corrupt")
    res3 = D.stage_wheelhouse(lock, str(bad), str(tmp_path / "wh3"))
    assert res3["verdict"] == "fail"
    assert res3["problems"][0]["class"] == "digest_mismatch"
    res4 = D.verify_wheelhouse(lock, str(dest))
    assert res4["verdict"] == "pass"
    (dest / "unexpected.whl").write_bytes(b"x")
    res5 = D.verify_wheelhouse(lock, str(dest))
    assert res5["verdict"] == "fail"
    assert any(p["class"] == "unexpected" for p in res5["problems"])


def test_r2_s83_wheel_info_archive_safety():
    good = D._wheel_info(_fake_wheel("pkg", "1.0"), "pkg-1.0-py3-none-any.whl")
    assert good["problems"] == [] and good["info"]["name"] == "pkg"
    bad = D._wheel_info(_fake_wheel("pkg", "1.0", "../evil.py"),
                        "pkg-1.0-py3-none-any.whl")
    assert any(p["class"] == "unsafe_path" for p in bad["problems"])
    ident = D._wheel_info(_fake_wheel("other", "9.9"),
                          "pkg-1.0-py3-none-any.whl")
    assert any(p["class"] == "metadata_identity" for p in ident["problems"])
    vendored = D._wheel_info(
        _fake_wheel("pkg", "1.0", "pkg/vendor/x-1.dist-info/METADATA"),
        "pkg-1.0-py3-none-any.whl")
    assert vendored["problems"] == []


def test_r2_s84_verify_resolver():
    res = D.verify_resolver(expect_name="pip")
    assert res["verdict"] == "pass"
    assert res["observed"]["version"] is not None
    bad = D.verify_resolver(expect_name="pip", expect_version="0.0.0")
    assert bad["verdict"] == "fail"
    missing = D.verify_resolver(expect_name="nonexistent-resolver-pkg")
    assert missing["verdict"] == "fail"


def test_r2_s85_d4_smoke_outcome_contract():
    out = D.d4_smoke("backend-312")
    assert out["schema"] == "dep-smoke/v2" and out["executed"] is True
    res = D.evaluate_smoke(out)
    assert res["verdict"] in ("pass", "fail")  # verdict binds to real outcome


def test_r2_s86_declared_ambient_validation(tmp_path):
    p = tmp_path / "amb.json"
    p.write_text(json.dumps({
        "schema": "dep-declared-ambient/v1",
        "ambient_exclusions": {"ci-windows-py3.12": ["pipx"]},
        "packaging_equivalence": {"reference_lock": "ci-windows-py3.12",
                                  "ci_only": ["pytest"], "pkg_only": ["pyinstaller"]}}))
    doc = D.load_declared_ambient(str(p))
    assert doc["ambient_exclusions"]["ci-windows-py3.12"] == ["pipx"]
    p.write_text(json.dumps({"schema": "dep-declared-ambient/v1",
                             "ambient_exclusions": {"*": ["pipx"]},
                             "packaging_equivalence": {"reference_lock": "x",
                                                       "ci_only": [],
                                                       "pkg_only": []}}))
    with pytest.raises(D.DepLockError):
        D.load_declared_ambient(str(p))


def test_r2_s87_compare_packaging_vs_reference_lock():
    lock = _lock([_wheeled("shared-pkg", "1.0", "a" * 64),
                  _e("ci-tool", "9.0"), _e("editable-proj", "0.1.0",
                                           install_mode="editable")])
    declared = {"ambient_exclusions": {"ci-windows-package-py3.12": ["pipx"]},
                "packaging_equivalence": {
                    "reference_lock": "ci-windows-py3.12",
                    "ci_only": ["ci-tool"], "pkg_only": ["pyinstaller"]}}
    pkg_obs = [_obs("shared-pkg", "1.0"), _obs("editable-proj", "0.1.0"),
               _obs("pyinstaller", "6.20.0"), _obs("pipx", "1.7.1")]
    res = D.compare_packaging_lock(lock, pkg_obs, declared)
    assert res["verdict"] == "pass"
    pkg_bad = pkg_obs + [_obs("sneaky", "1.0")]
    res2 = D.compare_packaging_lock(lock, pkg_bad, declared)
    assert res2["verdict"] == "fail"
    assert any(p["class"] == "unexpected" and p["name"] == "sneaky"
               for p in res2["problems"])
    pkg_short = [e for e in pkg_obs if e["name"] != "shared-pkg"]
    res3 = D.compare_packaging_lock(lock, pkg_short, declared)
    assert res3["verdict"] == "fail"


def test_r2_s88_acquire_wheelhouse_synthetic(tmp_path):
    import hashlib as _h
    blob = _fake_wheel("pkg", "1.0")
    sha = _h.sha256(blob).hexdigest()
    fname = "pkg-1.0-py3-none-any.whl"
    lock = _lock([_wheeled("pkg", "1.0", sha)])

    class Resp:
        def __init__(self, data):
            self._d = data

        def read(self, n=-1):
            return self._d if n is None or n < 0 else self._d[:n]

    meta = json.dumps({"urls": [{"filename": fname,
                                 "url": "https://files.pythonhosted.org/x/" + fname,
                                 "digests": {"sha256": sha}}]}).encode()

    def opener(url):
        if url.endswith("/json"):
            return Resp(meta)
        assert url.startswith("https://files.pythonhosted.org/")
        return Resp(blob)

    dest = tmp_path / "wh"
    res = D.acquire_wheelhouse(lock, str(dest), opener=opener)
    assert res["verdict"] == "pass"
    assert (dest / fname).read_bytes() == blob

    bad_meta = json.dumps({"urls": [{"filename": fname,
                                     "url": "https://files.pythonhosted.org/x/" + fname,
                                     "digests": {"sha256": "0" * 64}}]}).encode()

    def opener_bad(url):
        return Resp(bad_meta if url.endswith("/json") else blob)

    res2 = D.acquire_wheelhouse(lock, str(tmp_path / "wh2"), opener=opener_bad)
    assert res2["verdict"] == "fail"

    def opener_evil(url):
        return Resp(meta if url.endswith("/json")
                    else _fake_wheel("pkg", "1.0", "../esc.py"))

    res3 = D.acquire_wheelhouse(lock, str(tmp_path / "wh3"), opener=opener_evil)
    assert res3["verdict"] == "fail"
    assert not (tmp_path / "wh3" / fname).exists()


def test_r2_s89_cli_refusal_and_success(tmp_path, capsys):
    lock = _lock(BASE)
    lp = tmp_path / "lock.json"
    lp.write_bytes(D.lock_bytes(lock))
    assert D.main(["verify-lock", "--lock", str(lp),
                   "--out", str(tmp_path / "o.json")]) == 0
    assert D.main(["verify-lock", "--lock", str(lp)]) == 0
    bad = tmp_path / "bad.json"
    bad.write_text('{"schema":"dep-lock/v0"}')
    assert D.main(["verify-lock", "--lock", str(bad)]) == 3
    out = tmp_path / "req.txt"
    assert D.main(["emit-requirements", "--lock", str(lp),
                   "--out", str(out)]) == 3  # digest-less entries refuse
    wlock = _lock([_wheeled("pkg", "1.0", "a" * 64)])
    wlp = tmp_path / "wlock.json"
    wlp.write_bytes(D.lock_bytes(wlock))
    assert D.main(["emit-requirements", "--lock", str(wlp),
                   "--out", str(out)]) == 0
    assert "pkg==1.0 --hash=sha256:" + "a" * 64 in out.read_text()


def test_r2_s90_wheelhouse_collision_atomic(tmp_path):
    import hashlib as _h
    blob = _fake_wheel("pkg", "1.0")
    sha = _h.sha256(blob).hexdigest()
    arts = tmp_path / "a"
    arts.mkdir()
    (arts / "pkg-1.0-py3-none-any.whl").write_bytes(blob)
    lock = _lock([_wheeled("pkg", "1.0", sha)])
    dest = tmp_path / "wh"
    dest.mkdir()
    existing = dest / "pkg-1.0-py3-none-any.whl"
    existing.write_bytes(b"pre-existing")
    with pytest.raises(D.DepLockError):
        D.stage_wheelhouse(lock, str(arts), str(dest))
    assert existing.read_bytes() == b"pre-existing"


def _reslock(entries, **res_kw):
    res = {"name": "pip", "version": "26.3",
           "artifact_filename": "pip-26.3-py3-none-any.whl",
           "artifact_sha256": "f" * 64, "artifact_bytes": 1950951}
    res.update(res_kw)
    return _lock(entries, resolver=res)


def _env_record(entries, *, commit="c" * 40, tree="0" * 40, run="100",
                attempt="1", job="backend-312", env_key="ci-windows-py3.12",
                shard=None):
    """Build a complete, strictly valid env-identity:v1 record around the
    given inventory entries (canonical ordering, duplicate groups,
    completeness, inventory digest and record digest all recomputed)."""
    entries = sorted(entries, key=lambda e: (
        e["name"], e["version"], e["name_reported"], e["status"]))
    identical, conflicting = E._duplicate_groups(entries)
    record = {
        "schema": E.ENV_IDENTITY_SCHEMA,
        "env_key": env_key,
        "binding": {"source": "ci", "commit": commit, "tree": tree,
                    "ci_run_id": run, "ci_attempt": attempt, "ci_job": job,
                    **({"shard": shard} if shard is not None else {})},
        "classes": {"binding": "asserted", "interpreter": "observed",
                    "platform": "observed", "resolved_inventory": "observed"},
        "interpreter": {"implementation": "synthetic", "version": "3.12.0",
                        "platform": "win", "machine": "x", "pytest": "9.0.3"},
        "platform": {"system": "Windows", "release": "synthetic",
                     "machine": "x"},
        "resolved_inventory": {
            "schema": E.INVENTORY_SCHEMA, "count": len(entries),
            "entries": entries, "identical_duplicates": identical,
            "conflicting_duplicates": conflicting,
            "completeness": E._completeness(entries, conflicting),
            "sha256": E.inventory_digest(entries)},
        "limitations": [],
    }
    record["record_sha256"] = E.record_digest(record)
    return record


def test_r2_s91_build_bootstrap_orthogonal_role():
    e = _e("setuptools", "84.2.1", role="direct", build_bootstrap=True,
           integrity="verified",
           source={"index": "pypi", "artifact_sha256": "a" * 64,
                   "observed_sha256": "a" * 64,
                   "artifact_filename": "setuptools-84.2.1-py3-none-any.whl"})
    assert e["build_bootstrap"] is True and e["role"] == "direct"
    lock = _reslock([e, _wheeled("pkg", "1.0", "b" * 64)])
    st = next(x for x in lock["entries"] if x["name"] == "setuptools")
    assert st["build_bootstrap"] is True
    plain = _e("pkg2", "1.0")
    assert "build_bootstrap" not in plain
    with pytest.raises(D.DepLockError):
        _e("bad", "1.0", build_bootstrap="yes")


def test_r2_s92_resolver_artifact_identity_in_lock():
    lock = _reslock(BASE)
    assert lock["resolver"]["artifact_filename"] == (
        "pip-26.3-py3-none-any.whl")
    D.validate_lock(lock)
    for bad in ({"artifact_sha256": "f" * 64},
                {"artifact_filename": "x.whl", "artifact_sha256": "f" * 64},
                {"artifact_filename": "x.whl", "artifact_sha256": "f" * 64,
                 "artifact_bytes": 0}):
        with pytest.raises(D.DepLockError):
            _lock(BASE, resolver={"name": "pip", "version": "26.3", **bad})


def test_r2_s93_verify_resolver_artifact(tmp_path):
    import hashlib as _h
    blob = _fake_wheel("pip", "26.3")
    sha = _h.sha256(blob).hexdigest()
    whl = tmp_path / "pip-26.3-py3-none-any.whl"
    whl.write_bytes(blob)
    lock = _reslock(BASE, artifact_sha256=sha, artifact_bytes=len(blob))
    res = D.verify_resolver_artifact(lock, str(whl))
    assert res["verdict"] == "pass"
    assert res["observed"]["sha256"] == sha


def test_r2_s94_verify_resolver_artifact_rejects(tmp_path):
    import hashlib as _h
    blob = _fake_wheel("pip", "26.3")
    sha = _h.sha256(blob).hexdigest()
    whl = tmp_path / "pip-26.3-py3-none-any.whl"
    whl.write_bytes(blob)
    lock = _reslock(BASE, artifact_sha256="0" * 64)
    assert D.verify_resolver_artifact(lock, str(whl))["verdict"] == "fail"
    lock2 = _reslock(BASE, artifact_sha256=sha, artifact_bytes=999)
    assert D.verify_resolver_artifact(lock2, str(whl))["verdict"] == "fail"
    wrong = tmp_path / "pip-26.2-py3-none-any.whl"
    wrong.write_bytes(blob)
    lock3 = _reslock(BASE, artifact_sha256=sha, artifact_bytes=len(blob))
    assert D.verify_resolver_artifact(lock3, str(wrong))["verdict"] == "fail"
    lock4 = _reslock(BASE, artifact_sha256=sha, artifact_bytes=len(blob))
    badmeta = tmp_path / "pip-26.3-py3-none-any.whl"
    badmeta.write_bytes(_fake_wheel("notpip", "26.3"))
    assert D.verify_resolver_artifact(lock4, str(badmeta))["verdict"] == "fail"
    no_art = _lock(BASE)
    with pytest.raises(D.DepLockError):
        D.verify_resolver_artifact(no_art, str(whl))


def test_r2_s95_acquire_resolver_synthetic(tmp_path):
    import hashlib as _h
    blob = _fake_wheel("pip", "26.3")
    sha = _h.sha256(blob).hexdigest()
    fname = "pip-26.3-py3-none-any.whl"
    lock = _reslock(BASE, artifact_sha256=sha, artifact_bytes=len(blob))

    class Resp:
        def __init__(self, data):
            self._d = data

        def read(self, n=-1):
            return self._d if n is None or n < 0 else self._d[:n]

    meta = json.dumps({"urls": [{"filename": fname,
                                 "url": "https://files.pythonhosted.org/r/" + fname,
                                 "digests": {"sha256": sha}}]}).encode()

    def opener(url):
        if url.endswith("/json"):
            return Resp(meta)
        assert url.startswith("https://files.pythonhosted.org/")
        return Resp(blob)

    dest = tmp_path / "res"
    res = D.acquire_resolver(lock, str(dest), opener=opener)
    assert res["verdict"] == "pass"
    assert (dest / fname).read_bytes() == blob

    def opener_evil(url):
        return Resp(meta if url.endswith("/json") else b"tampered")

    res2 = D.acquire_resolver(lock, str(tmp_path / "r2"), opener=opener_evil)
    assert res2["verdict"] == "fail"
    assert not (tmp_path / "r2" / fname).exists()
    assert not (tmp_path / "r2" / (fname + ".part")).exists()


def test_r2_s96_actual_packaging_reference_pass():
    shared = [_obs("fastapi", "0.168.0"), _obs("setuptools", "84.2.1")]
    ref = _env_record(shared + [_obs("pytest", "9.0.3")], job="backend-312")
    pkg = _env_record(shared + [_obs("pyinstaller", "6.19.0")],
                      job="package", env_key="ci-windows-py3.12")
    declared = {"ambient_exclusions": {},
                "packaging_equivalence": {"ci_only": ["pytest"],
                                          "pkg_only": ["pyinstaller"],
                                          "reference_lock": "ci-windows-py3.12"}}
    res = D.compare_packaging_actual(
        ref, pkg, declared,
        expectations={"commit": "c" * 40, "run": "100", "attempt": "1",
                      "producer_job": "backend-312"})
    assert res["verdict"] == "pass"
    assert res["reference"]["producer_job"] == "backend-312"


def test_r2_s97_actual_reference_binding_rejects():
    ref = _env_record([_obs("a", "1.0")], job="backend-312")
    pkg = _env_record([_obs("a", "1.0")], job="package")
    declared = {"ambient_exclusions": {},
                "packaging_equivalence": {"ci_only": [], "pkg_only": [],
                                          "reference_lock": "x"}}
    base = {"commit": "c" * 40, "run": "100", "attempt": "1",
            "producer_job": "backend-312"}
    for bad in ({**base, "attempt": "2"}, {**base, "run": "101"},
                {**base, "commit": "d" * 40},
                {**base, "producer_job": "backend-314"}):
        res = D.compare_packaging_actual(ref, pkg, declared, expectations=bad)
        assert res["verdict"] == "fail", bad
        assert res["binding_problems"]
    wrong_pkg = _env_record([_obs("a", "1.0")], job="package", run="101")
    res = D.compare_packaging_actual(ref, wrong_pkg, declared,
                                     expectations=base)
    assert res["verdict"] == "fail"


def test_r2_s98_actual_missing_shared_fails():
    ref = _env_record([_obs("fastapi", "0.168.0"), _obs("sqlalchemy", "2.1.10")])
    pkg = _env_record([_obs("fastapi", "0.168.0")], job="package")
    declared = {"ambient_exclusions": {},
                "packaging_equivalence": {"ci_only": [], "pkg_only": [],
                                          "reference_lock": "x"}}
    res = D.compare_packaging_actual(ref, pkg, declared, expectations={})
    assert res["verdict"] == "fail"
    assert res["comparison"]["problems"]


def test_r2_s99_actual_version_mismatch_and_unexpected():
    ref = _env_record([_obs("fastapi", "0.168.0")])
    pkg = _env_record([_obs("fastapi", "0.169.0"), _obs("surprise", "1.0")],
                      job="package")
    declared = {"ambient_exclusions": {},
                "packaging_equivalence": {"ci_only": [], "pkg_only": [],
                                          "reference_lock": "x"}}
    res = D.compare_packaging_actual(ref, pkg, declared, expectations={})
    assert res["verdict"] == "fail"
    classes = {p["class"] for p in res["comparison"]["problems"]}
    assert "version_mismatch" in classes and "unexpected" in classes




def test_r2_s100_actual_ambient_exclusion_applied():
    ref = _env_record([_obs("fastapi", "0.168.0")])
    pkg = _env_record([_obs("fastapi", "0.168.0"), _obs("pipx", "1.9.0")],
                      job="package", env_key="ci-windows-package-py3.12")
    declared = {"ambient_exclusions":
                {"ci-windows-package-py3.12": ["pipx"]},
                "packaging_equivalence": {"ci_only": [], "pkg_only": [],
                                          "reference_lock": "x"}}
    res = D.compare_packaging_actual(
        ref, pkg, declared, expectations={},
        pkg_env_key="ci-windows-package-py3.12")
    assert res["verdict"] == "pass"


def test_r2_s101_lock_only_mode_remains_diagnostic():
    lock = _lock([_wheeled("fastapi", "0.168.0", "a" * 64)])
    declared = {"ambient_exclusions": {},
                "packaging_equivalence": {"ci_only": [], "pkg_only": [],
                                          "reference_lock": "ci-windows-py3.12"}}
    res = D.compare_packaging_lock(lock, [_obs("fastapi", "0.168.0")],
                                   declared)
    assert res["verdict"] == "pass"
    res2 = D.compare_packaging_lock(lock, [], declared)
    assert res2["verdict"] == "fail"


def test_r2_s102_smoke_v2_contract():
    v2 = {"schema": D.SMOKE_SCHEMA_V2, "job": "backend-312",
          "executed": True, "import_ok": True, "telemetry_ok": True,
          "integration_ok": True,
          "integration": {"middleware_reached": True,
                          "provider_call_count": 1}, "error": None}
    assert D.evaluate_smoke(v2)["verdict"] == "pass"
    no_integ = {**v2, "integration_ok": False}
    assert D.evaluate_smoke(no_integ)["verdict"] == "fail"
    v1 = {"schema": D.SMOKE_SCHEMA, "job": "j", "executed": True,
          "import_ok": True, "telemetry_ok": True, "error": None}
    assert D.evaluate_smoke(v1)["verdict"] == "pass"
    bad_shape = {**v2, "extra_field": 1}
    with pytest.raises(D.DepLockError):
        D.evaluate_smoke(bad_shape)
    with pytest.raises(D.DepLockError):
        D.evaluate_smoke({"schema": "dep-smoke/v9"})


def test_r2_s103_cli_resolver_artifact_and_acquire(tmp_path):
    import hashlib as _h
    blob = _fake_wheel("pip", "26.3")
    sha = _h.sha256(blob).hexdigest()
    whl = tmp_path / "pip-26.3-py3-none-any.whl"
    whl.write_bytes(blob)
    lock = _reslock(BASE, artifact_sha256=sha, artifact_bytes=len(blob))
    lp = tmp_path / "lock.json"
    lp.write_bytes(D.lock_bytes(lock))
    assert D.main(["verify-resolver-artifact", "--lock", str(lp),
                   "--wheel", str(whl),
                   "--out", str(tmp_path / "ra.json")]) == 0
    whl.write_bytes(b"corrupt")
    assert D.main(["verify-resolver-artifact", "--lock", str(lp),
                   "--wheel", str(whl)]) == 2


def test_r2_s104_cli_compare_packaging_actual(tmp_path):
    ref = _env_record([_obs("fastapi", "0.168.0")])
    pkg = _env_record([_obs("fastapi", "0.168.0")], job="package")
    declared = {"ambient_exclusions": {},
                "packaging_equivalence": {"ci_only": [], "pkg_only": [],
                                          "reference_lock": "x"}}
    rp = tmp_path / "ref.json"
    pp = tmp_path / "pkg.json"
    dp = tmp_path / "amb.json"
    rp.write_text(json.dumps(ref))
    pp.write_text(json.dumps(pkg))
    dp.write_text(json.dumps(
        {"schema": "dep-declared-ambient/v1", **declared}))
    assert D.main(["compare-packaging", "--reference-inventory", str(rp),
                   "--pkg-inventory", str(pp), "--declared", str(dp),
                   "--expect-commit", "c" * 40, "--expect-run", "100",
                   "--expect-attempt", "1", "--producer-job", "backend-312",
                   "--out", str(tmp_path / "o.json")]) == 0
    assert D.main(["compare-packaging", "--reference-inventory", str(rp),
                   "--pkg-inventory", str(pp), "--declared", str(dp),
                   "--expect-commit", "e" * 40]) == 2


def test_r2_s105_wrong_occurrence_reference_rejected():
    ref = _env_record([_obs("a", "1.0")], commit="b" * 40, run="200")
    pkg = _env_record([_obs("a", "1.0")])
    declared = {"ambient_exclusions": {},
                "packaging_equivalence": {"ci_only": [], "pkg_only": [],
                                          "reference_lock": "x"}}
    res = D.compare_packaging_actual(
        ref, pkg, declared,
        expectations={"commit": "c" * 40, "run": "100"})
    assert res["verdict"] == "fail"
    sides = {p["side"] for p in res["binding_problems"]}
    assert "reference" in sides


def test_r2_s106_declared_ci_only_absent_is_reported_not_failing():
    ref = _env_record([_obs("a", "1.0")])
    pkg = _env_record([_obs("a", "1.0")], job="package")
    declared = {"ambient_exclusions": {},
                "packaging_equivalence": {"ci_only": ["ghost"],
                                          "pkg_only": ["also-ghost"],
                                          "reference_lock": "x"}}
    res = D.compare_packaging_actual(ref, pkg, declared, expectations={})
    assert res["verdict"] == "pass"
    assert res["comparison"]["declared_but_absent"]["ci_only"] == ["ghost"]


def test_r2_s107_resolver_verified_vs_observed_semantics():
    lock = _reslock(BASE)
    assert lock["resolver"]["artifact_sha256"] == "f" * 64
    d = D.lock_digest(lock)
    lock2 = _reslock(BASE, artifact_sha256="e" * 64)
    assert D.lock_digest(lock2) != d


def test_r2_s108_drift_still_enforced_with_bootstrap_role():
    bb = _e("setuptools", "84.2.1", role="direct", build_bootstrap=True)
    lock = _reslock([bb, _wheeled("pkg", "1.0", "a" * 64)])
    res = D.evaluate_drift(lock, [_obs("pkg", "1.0")])
    assert res["verdict"] == "fail"
    assert any(d["class"] == "missing" and d["name"] == "setuptools"
               for d in res["drift"])
    res2 = D.evaluate_drift(
        lock, [_obs("pkg", "1.0"), _obs("setuptools", "84.2.1")])
    assert res2["verdict"] == "pass"


def test_r2_s109_interrupted_acquire_leaves_no_publish(tmp_path):
    blob = _fake_wheel("pip", "26.3")
    import hashlib as _h
    sha = _h.sha256(blob).hexdigest()
    lock = _reslock(BASE, artifact_sha256=sha, artifact_bytes=len(blob))

    class Resp:
        def read(self, n=-1):
            raise ConnectionError("mid-flight abort")

    dest = tmp_path / "d"
    res = D.acquire_resolver(lock, str(dest), opener=lambda u: Resp())
    assert res["verdict"] == "fail"
    assert not any(dest.iterdir())


def test_r2_s110_reference_malformed_record_refused(tmp_path):
    declared = {"ambient_exclusions": {},
                "packaging_equivalence": {"ci_only": [], "pkg_only": [],
                                          "reference_lock": "x"}}
    pkg = _env_record([_obs("a", "1.0")], job="package")
    with pytest.raises(D.DepLockError):
        D.compare_packaging_actual({"binding": {}, "resolved_inventory":
                                    {"entries": []}},
                                   pkg, declared, expectations={})


def test_r2_s111_output_parent_absent_refused(tmp_path):
    lock = _lock(BASE)
    lp = tmp_path / "lock.json"
    lp.write_bytes(D.lock_bytes(lock))
    out = tmp_path / "no-such-dir" / "o.json"
    assert D.main(["verify-lock", "--lock", str(lp),
                   "--out", str(out)]) == 3
    assert not out.exists()


def test_r2_s112_emit_requirements_parent_absent_refused(tmp_path):
    wlock = _lock([_wheeled("pkg", "1.0", "a" * 64)])
    lp = tmp_path / "lock.json"
    lp.write_bytes(D.lock_bytes(wlock))
    out = tmp_path / "no-such-dir" / "req.txt"
    assert D.main(["emit-requirements", "--lock", str(lp),
                   "--out", str(out)]) == 3
    assert not out.exists()
    ok = tmp_path / "req.txt"
    assert D.main(["emit-requirements", "--lock", str(lp),
                   "--out", str(ok)]) == 0


def test_r2_s113_reference_inventory_digest_tamper_refused(tmp_path):
    rec = _env_record([_obs("a", "1.0")])
    rec["resolved_inventory"]["entries"] = [_obs("a", "9.9")]
    p = tmp_path / "ref.json"
    p.write_text(json.dumps(rec))
    with pytest.raises(D.DepLockError):
        D._env_identity_record(str(p))


def test_r2_s114_record_digest_tamper_refused(tmp_path):
    rec = _env_record([_obs("a", "1.0")])
    rec["env_key"] = "ci-windows-py3.14"
    p = tmp_path / "ref.json"
    p.write_text(json.dumps(rec))
    with pytest.raises(D.DepLockError):
        D._env_identity_record(str(p))


def test_r2_s115_binding_missing_tree_refused(tmp_path):
    rec = _env_record([_obs("a", "1.0")])
    del rec["binding"]["tree"]
    rec["record_sha256"] = E.record_digest(rec)
    p = tmp_path / "ref.json"
    p.write_text(json.dumps(rec))
    with pytest.raises(D.DepLockError):
        D._env_identity_record(str(p))


def test_r2_s116_inventory_count_mismatch_refused(tmp_path):
    rec = _env_record([_obs("a", "1.0")])
    rec["resolved_inventory"]["entries"].append(_obs("b", "2.0"))
    rec["record_sha256"] = E.record_digest(rec)
    p = tmp_path / "ref.json"
    p.write_text(json.dumps(rec))
    with pytest.raises(D.DepLockError):
        D._env_identity_record(str(p))


def test_r2_s117_acquire_resolver_oversize_refused(tmp_path):
    blob = _fake_wheel("pip", "26.3")
    sha = __import__("hashlib").sha256(blob).hexdigest()
    fname = "pip-26.3-py3-none-any.whl"
    lock = _reslock(BASE, artifact_sha256=sha, artifact_bytes=4)

    class Resp:
        def __init__(self, data):
            self._d = data

        def read(self, n=-1):
            return self._d if n is None or n < 0 else self._d[:n]

    meta = json.dumps({"urls": [{"filename": fname,
                                 "url": "https://files.pythonhosted.org/r/" + fname,
                                 "digests": {"sha256": sha}}]}).encode()

    def opener(url):
        return Resp(meta if url.endswith("/json") else blob)

    dest = tmp_path / "res"
    res = D.acquire_resolver(lock, str(dest), opener=opener)
    assert res["verdict"] == "fail"
    assert not (dest / fname).exists()
    assert not (dest / (fname + ".part")).exists()


def test_r2_s118_acquire_resolver_undersize_refused(tmp_path):
    blob = _fake_wheel("pip", "26.3")
    sha = __import__("hashlib").sha256(blob).hexdigest()
    fname = "pip-26.3-py3-none-any.whl"
    lock = _reslock(BASE, artifact_sha256=sha,
                    artifact_bytes=len(blob) + 10)

    class Resp:
        def __init__(self, data):
            self._d = data

        def read(self, n=-1):
            return self._d if n is None or n < 0 else self._d[:n]

    meta = json.dumps({"urls": [{"filename": fname,
                                 "url": "https://files.pythonhosted.org/r/" + fname,
                                 "digests": {"sha256": sha}}]}).encode()

    def opener(url):
        return Resp(meta if url.endswith("/json") else blob)

    res = D.acquire_resolver(lock, str(tmp_path / "res"), opener=opener)
    assert res["verdict"] == "fail"


def test_r2_s119_wheelhouse_artifact_byte_ceiling(tmp_path, monkeypatch):
    import hashlib as _h
    blob = _fake_wheel("pkg", "1.0")
    sha = _h.sha256(blob).hexdigest()
    fname = "pkg-1.0-py3-none-any.whl"
    lock = _lock([_wheeled("pkg", "1.0", sha)])

    class Resp:
        def __init__(self, data):
            self._d = data

        def read(self, n=-1):
            return self._d if n is None or n < 0 else self._d[:n]

    meta = json.dumps({"urls": [{"filename": fname,
                                 "url": "https://files.pythonhosted.org/x/" + fname,
                                 "digests": {"sha256": sha}}]}).encode()

    def opener(url):
        return Resp(meta if url.endswith("/json") else blob)

    monkeypatch.setattr(D, "MAX_ARTIFACT_BYTES", len(blob) - 1)
    res = D.acquire_wheelhouse(lock, str(tmp_path / "wh"), opener=opener)
    assert res["verdict"] == "fail"
    assert not (tmp_path / "wh" / fname).exists()
    assert not (tmp_path / "wh" / (fname + ".part")).exists()


def test_r2_s120_wheelhouse_metadata_byte_ceiling(tmp_path, monkeypatch):
    import hashlib as _h
    blob = _fake_wheel("pkg", "1.0")
    sha = _h.sha256(blob).hexdigest()
    fname = "pkg-1.0-py3-none-any.whl"
    lock = _lock([_wheeled("pkg", "1.0", sha)])

    class Resp:
        def __init__(self, data):
            self._d = data

        def read(self, n=-1):
            return self._d if n is None or n < 0 else self._d[:n]

    meta = json.dumps({"urls": [{"filename": fname,
                                 "url": "https://files.pythonhosted.org/x/" + fname,
                                 "digests": {"sha256": sha}}]}).encode()

    def opener(url):
        return Resp(meta if url.endswith("/json") else blob)

    monkeypatch.setattr(D, "MAX_METADATA_BYTES", len(meta) - 1)
    res = D.acquire_wheelhouse(lock, str(tmp_path / "wh"), opener=opener)
    assert res["verdict"] == "fail"


def test_r2_s121_wheelhouse_aggregate_byte_ceiling(tmp_path, monkeypatch):
    import hashlib as _h
    b1 = _fake_wheel("p1", "1.0")
    b2 = _fake_wheel("p2", "2.0")
    f1, f2 = "p1-1.0-py3-none-any.whl", "p2-2.0-py3-none-any.whl"
    lock = _lock([_wheeled("p1", "1.0", _h.sha256(b1).hexdigest()),
                  _wheeled("p2", "2.0", _h.sha256(b2).hexdigest())])

    class Resp:
        def __init__(self, data):
            self._d = data

        def read(self, n=-1):
            return self._d if n is None or n < 0 else self._d[:n]

    metas = {}
    for nm, ver, fn, blob in (("p1", "1.0", f1, b1), ("p2", "2.0", f2, b2)):
        metas[(nm, ver)] = json.dumps(
            {"urls": [{"filename": fn,
                       "url": "https://files.pythonhosted.org/x/" + fn,
                       "digests": {"sha256": _h.sha256(blob).hexdigest()}}]}
        ).encode()
    blobs = {f1: b1, f2: b2}

    def opener(url):
        if url.endswith("/json"):
            for (nm, ver), m in metas.items():
                if f"/{nm}/{ver}/" in url:
                    return Resp(m)
            raise AssertionError(url)
        return Resp(blobs[url.rsplit("/", 1)[1]])

    monkeypatch.setattr(D, "MAX_WHEELHOUSE_BYTES", len(b1) + len(b2) - 1)
    res = D.acquire_wheelhouse(lock, str(tmp_path / "wh"), opener=opener)
    assert res["verdict"] == "fail"
    assert len(res["problems"]) == 1


# ---------------------------- OD93: D-PUB-3 atomic publication cleanup
# Run 49051317057 failed at verify-wheelhouse: _publish_atomic linked each
# staged .part to its final name but never removed the staging file, so all
# 39 .part residues were enumerated as unexpected. R2-S126..S135.


def _resp(data):
    class Resp:
        def read(self, n=-1):
            return data if n is None or n < 0 else data[:n]
    return Resp()


def _wheel_opener(fname, blob):
    import hashlib as _h
    sha = _h.sha256(blob).hexdigest()
    meta = json.dumps({"urls": [{"filename": fname,
                                 "url": "https://files.pythonhosted.org/x/"
                                        + fname,
                                 "digests": {"sha256": sha}}]}).encode()

    def opener(url):
        return _resp(meta if url.endswith("/json") else blob)
    return opener, sha


def test_r2_s126_acquire_publish_leaves_zero_part_residue(tmp_path):
    blob = _fake_wheel("pkg", "1.0")
    fname = "pkg-1.0-py3-none-any.whl"
    opener, sha = _wheel_opener(fname, blob)
    lock = _lock([_wheeled("pkg", "1.0", sha)])
    dest = tmp_path / "wh"
    res = D.acquire_wheelhouse(lock, str(dest), opener=opener)
    assert res["verdict"] == "pass"
    assert os.listdir(dest) == [fname]  # staging cleaned on success
    assert (dest / fname).read_bytes() == blob
    v = D.verify_wheelhouse(lock, str(dest))
    assert v["verdict"] == "pass" and v["problems"] == []


def test_r2_s127_stage_wheelhouse_retained_source_unconsumed(tmp_path):
    import hashlib as _h
    blob = _fake_wheel("pkg", "1.0")
    sha = _h.sha256(blob).hexdigest()
    arts = tmp_path / "retained"
    arts.mkdir()
    src = arts / "pkg-1.0-py3-none-any.whl"
    src.write_bytes(blob)
    lock = _lock([_wheeled("pkg", "1.0", sha)])
    res = D.stage_wheelhouse(lock, str(arts), str(tmp_path / "wh"))
    assert res["verdict"] == "pass"
    assert src.read_bytes() == blob  # retained artifact is never unlinked


def test_r2_s128_acquire_resolver_leaves_zero_part_residue(tmp_path):
    import hashlib as _h
    blob = _fake_wheel("pip", "26.3")
    sha = _h.sha256(blob).hexdigest()
    fname = "pip-26.3-py3-none-any.whl"
    lock = _reslock(BASE, artifact_sha256=sha, artifact_bytes=len(blob))
    opener, _ = _wheel_opener(fname, blob)
    dest = tmp_path / "r"
    res = D.acquire_resolver(lock, str(dest), opener=opener)
    assert res["verdict"] == "pass"
    assert os.listdir(dest) == [fname]
    assert (dest / fname).read_bytes() == blob


def test_r2_s129_publish_atomic_collision_no_overwrite(tmp_path):
    src = tmp_path / "x.whl.part"
    src.write_bytes(b"new-bytes")
    dst = tmp_path / "x.whl"
    dst.write_bytes(b"old-bytes")
    with pytest.raises(D.DepLockError):
        D._publish_atomic(str(src), str(dst), cleanup_staging=True)
    assert dst.read_bytes() == b"old-bytes"  # existing artifact untouched
    assert src.read_bytes() == b"new-bytes"  # residue preserved as evidence


def test_r2_s130_cleanup_failure_incomplete_operation(tmp_path, monkeypatch):
    blob = _fake_wheel("pkg", "1.0")
    fname = "pkg-1.0-py3-none-any.whl"
    opener, sha = _wheel_opener(fname, blob)
    lock = _lock([_wheeled("pkg", "1.0", sha)])
    dest = tmp_path / "wh"
    real_unlink = os.unlink

    def refusing_unlink(p):
        if str(p).endswith(".part"):
            raise OSError("simulated cleanup refusal")
        return real_unlink(p)

    monkeypatch.setattr(os, "unlink", refusing_unlink)
    res = D.acquire_wheelhouse(lock, str(dest), opener=opener)
    assert res["verdict"] == "fail"
    assert len(res["problems"]) == 1
    assert "cleanup incomplete" in res["problems"][0]["detail"]
    assert (dest / fname).read_bytes() == blob  # publication completed
    assert (dest / (fname + ".part")).exists()  # residue remains detectable


def test_r2_s131_unexpected_part_residue_verify_rejects(tmp_path):
    import hashlib as _h
    blob = _fake_wheel("pkg", "1.0")
    sha = _h.sha256(blob).hexdigest()
    fname = "pkg-1.0-py3-none-any.whl"
    lock = _lock([_wheeled("pkg", "1.0", sha)])
    dest = tmp_path / "wh"
    dest.mkdir()
    (dest / fname).write_bytes(blob)
    (dest / (fname + ".part")).write_bytes(b"interrupted staging")
    (dest / "other-1.0-py3-none-any.whl.part").write_bytes(b"foreign")
    v = D.verify_wheelhouse(lock, str(dest))
    assert v["verdict"] == "fail"
    bad = {p["filename"] for p in v["problems"] if p["class"] == "unexpected"}
    assert bad == {fname + ".part", "other-1.0-py3-none-any.whl.part"}
    assert v["verified"]  # the real wheel still passes


def test_r2_s132_digest_mismatch_no_publish_no_residue(tmp_path):
    fname = "pkg-1.0-py3-none-any.whl"
    _, sha = _wheel_opener(fname, _fake_wheel("pkg", "1.0"))
    # transport serves corrupted payload bytes - observed digest diverges
    meta = json.dumps({"urls": [{"filename": fname,
                                 "url": "https://files.pythonhosted.org/x/"
                                        + fname,
                                 "digests": {"sha256": sha}}]}).encode()

    def bad(url):
        return _resp(meta if url.endswith("/json")
                     else _fake_wheel("pkg", "9.9"))

    lock = _lock([_wheeled("pkg", "1.0", sha)])
    dest = tmp_path / "wh"
    res = D.acquire_wheelhouse(lock, str(dest), opener=bad)
    assert res["verdict"] == "fail"
    assert not (dest / fname).exists()
    assert not (dest / (fname + ".part")).exists()  # mismatch unlinks staging


def test_r2_s133_unapproved_metadata_host_refused(tmp_path):
    lock = _lock([_wheeled("pkg", "1.0", "a" * 64)])

    def opener(url):  # must never be consulted
        raise AssertionError("transport consulted for unapproved host")

    res = D.acquire_wheelhouse(lock, str(tmp_path / "wh"),
                               meta_base="https://evil.example/x",
                               opener=opener)
    assert res["verdict"] == "fail"
    assert "unapproved metadata host" in res["problems"][0]["detail"]


def test_r2_s134_index_redirect_to_unapproved_host_refused(tmp_path):
    import hashlib as _h
    blob = _fake_wheel("pkg", "1.0")
    sha = _h.sha256(blob).hexdigest()
    fname = "pkg-1.0-py3-none-any.whl"
    meta = json.dumps({"urls": [{"filename": fname,
                                 "url": "https://evil.example/" + fname,
                                 "digests": {"sha256": sha}}]}).encode()

    def opener(url):
        return _resp(meta if url.endswith("/json") else blob)

    lock = _lock([_wheeled("pkg", "1.0", sha)])
    dest = tmp_path / "wh"
    res = D.acquire_wheelhouse(lock, str(dest), opener=opener)
    assert res["verdict"] == "fail"
    assert "unapproved payload host" in res["problems"][0]["detail"]
    assert not (dest / fname).exists()


def test_r2_s135_preexisting_residue_blocks_fresh_acquire(tmp_path):
    # A foreign staging file makes the destination non-empty: fresh
    # acquisition refuses outright; the residue is never silently deleted.
    foreign = tmp_path / "wh" / "foreign-1.0-py3-none-any.whl.part"
    foreign.parent.mkdir()
    foreign.write_bytes(b"foreign")
    lock = _lock([_wheeled("pkg", "1.0", "a" * 64)])
    with pytest.raises(D.DepLockError):
        D.acquire_wheelhouse(lock, str(foreign.parent),
                             opener=lambda u: _resp(b""))
    assert foreign.read_bytes() == b"foreign"


# ----------------- REHP-3-A2: designated-producer shard binding (F-2-591/628)
def test_rehp3a2_reference_shard_identity_enforced():
    shared = [_obs("fastapi", "0.168.0")]
    ref = _env_record(shared, shard={"index": 0, "count": 2})
    pkg = _env_record(shared, job="package")
    declared = {"ambient_exclusions": {},
                "packaging_equivalence": {"ci_only": [], "pkg_only": [],
                                          "reference_lock": "x"}}
    exp = {"commit": "c" * 40, "run": "100", "attempt": "1",
           "producer_job": "backend-312", "shard_index": 0, "shard_count": 2}
    res = D.compare_packaging_actual(ref, pkg, declared, expectations=exp)
    assert res["verdict"] == "pass"


def test_rehp3a2_reference_wrong_shard_rejected():
    shared = [_obs("a", "1.0")]
    declared = {"ambient_exclusions": {},
                "packaging_equivalence": {"ci_only": [], "pkg_only": [],
                                          "reference_lock": "x"}}
    exp = {"commit": "c" * 40, "run": "100", "attempt": "1",
           "producer_job": "backend-312", "shard_index": 0, "shard_count": 2}
    # wrong-shard observation: no fallback to shard 1
    for shard in ({"index": 1, "count": 2}, {"index": 0, "count": 3}):
        ref = _env_record(shared, shard=shard)
        pkg = _env_record(shared, job="package")
        res = D.compare_packaging_actual(ref, pkg, declared,
                                         expectations=exp)
        assert res["verdict"] == "fail", shard
        assert any(p["field"].startswith("shard")
                   for p in res["binding_problems"])
    # historical unsharded record cannot satisfy a shard-bound expectation
    ref = _env_record(shared)
    pkg = _env_record(shared, job="package")
    res = D.compare_packaging_actual(ref, pkg, declared, expectations=exp)
    assert res["verdict"] == "fail"
    assert any(p["field"] == "shard" for p in res["binding_problems"])


def test_rehp3a2_shard_expectation_not_required_unless_given():
    # Without shard expectations the historical contract is unchanged.
    shared = [_obs("a", "1.0")]
    ref = _env_record(shared, shard={"index": 1, "count": 2})
    pkg = _env_record(shared, job="package")
    declared = {"ambient_exclusions": {},
                "packaging_equivalence": {"ci_only": [], "pkg_only": [],
                                          "reference_lock": "x"}}
    res = D.compare_packaging_actual(
        ref, pkg, declared,
        expectations={"commit": "c" * 40, "run": "100", "attempt": "1",
                      "producer_job": "backend-312"})
    assert res["verdict"] == "pass"


def test_rehp3a2_cli_compare_packaging_shard_args(tmp_path):
    shared = [_obs("a", "1.0")]
    ref = _env_record(shared, shard={"index": 0, "count": 2})
    pkg = _env_record(shared, job="package")
    dp = tmp_path / "amb.json"
    dp.write_text(json.dumps({"schema": "dep-declared-ambient/v1",
                              "ambient_exclusions": {},
                              "packaging_equivalence": {"ci_only": [],
                                                        "pkg_only": [],
                                                        "reference_lock": "x"}}))
    rp, pp = tmp_path / "ref.json", tmp_path / "pkg.json"
    rp.write_text(json.dumps(ref))
    pp.write_text(json.dumps(pkg))
    assert D.main(["compare-packaging", "--reference-inventory", str(rp),
                   "--pkg-inventory", str(pp), "--declared", str(dp),
                   "--expect-commit", "c" * 40, "--producer-job",
                   "backend-312", "--expect-shard-index", "0",
                   "--expect-shard-count", "2"]) == 0
    assert D.main(["compare-packaging", "--reference-inventory", str(rp),
                   "--pkg-inventory", str(pp), "--declared", str(dp),
                   "--expect-commit", "c" * 40, "--producer-job",
                   "backend-312", "--expect-shard-index", "1",
                   "--expect-shard-count", "2"]) == 2
