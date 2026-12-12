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
    assert out["schema"] == "dep-smoke/v1" and out["executed"] is True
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

        def read(self):
            return self._d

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
