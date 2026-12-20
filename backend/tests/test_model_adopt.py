"""OD221 — ops.model.adopt: offline catalog-model adoption tests.

Covers the QP/QN/QR contract matrix for registering an already-on-disk
catalog model copy: managed-mode verification in place, path-mode
staged copy, refusal taxonomy (missing/mismatch/conflict/unsafe path),
retry after failure, canonical-file preservation, and the no-network
guarantee — all with synthetic GGUF bytes substituted into a test spec
(dependency substitution per the test fixture convention). No network,
no real weights, no inference.
"""

from __future__ import annotations

import dataclasses
import hashlib
import struct
import time
from pathlib import Path

from sqlalchemy import select

from app.db.models import GenerationJob, ModelArtifact, ModelInstall
from app.domain import model_adopt, model_catalog, model_files

MODEL_KEY = "sd15.fp16"


# ---------------------------------------------------------------- helpers

def _gguf_bytes(n: int = 4096) -> bytes:
    return b"GGUF" + struct.pack("<IQQ", 3, 0, 1) + b"\x11" * n


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _spec_for(data: bytes, name: str = "model.gguf", sha=None):
    """sd15.fp16 reshaped around our fixture — the catalog identity and
    install contract stay real; only the file bytes/sha are synthetic."""
    base = model_catalog.get(MODEL_KEY)
    mf = model_catalog.ModelFile(
        name=name, size_bytes=len(data), url="", sha256=sha or _sha(data))
    return dataclasses.replace(base, files=(mf,))


def _patch_spec(monkeypatch, spec):
    monkeypatch.setattr(
        model_catalog, "get",
        lambda k: spec if k == MODEL_KEY else model_catalog.MODELS.get(k))


def _models_root(client):
    s = client.app.state.settings
    return s.data_dir / "models"


def _dest(client, spec) -> Path:
    return _models_root(client) / spec.key / spec.files[0].name


def _stage_managed(client, spec, data: bytes):
    dest = _dest(client, spec)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return dest


def _post_adopt(client, authed, **body):
    return client.post(f"/api/models/{MODEL_KEY}/adopt",
                       json=body or {"mode": "managed"}, headers=authed)


def _wait_app_job(client, job_id, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        for j in client.get("/api/jobs").json():
            if j["id"] == job_id and j["status"] in (
                    "succeeded", "failed", "cancelled"):
                return j
        time.sleep(0.1)
    raise TimeoutError(f"job {job_id} did not finish")


def _latest_install(client, key=MODEL_KEY):
    with client.app.state.session_factory() as s:
        return s.execute(
            select(ModelInstall).where(ModelInstall.model_key == key)
            .order_by(ModelInstall.created_at.desc())
        ).scalars().first()


def _artifact(client, aid=f"catalog:{MODEL_KEY}"):
    with client.app.state.session_factory() as s:
        return s.get(ModelArtifact, aid)


# ==================================================================== QP

def test_detect_reports_absent_then_present(client, authed, monkeypatch):
    data = _gguf_bytes()
    spec = _spec_for(data)
    _patch_spec(monkeypatch, spec)

    r = client.get(f"/api/models/{MODEL_KEY}/local-detect", headers=authed)
    assert r.status_code == 200
    d = r.json()
    assert d["all_present"] is False
    assert d["files"][0]["present"] is False

    _stage_managed(client, spec, data)
    d = client.get(f"/api/models/{MODEL_KEY}/local-detect",
                   headers=authed).json()
    assert d["all_present"] is True
    assert d["files"][0]["size_match"] is True


def test_adopt_managed_success(client, authed, monkeypatch):
    data = _gguf_bytes()
    spec = _spec_for(data)
    _patch_spec(monkeypatch, spec)
    _stage_managed(client, spec, data)

    r = _post_adopt(client, authed)
    assert r.status_code == 200, r.text
    job = _wait_app_job(client, r.json()["job_id"])
    assert job["status"] == "succeeded", job
    res = job["result_json"]
    assert res["adopted"] is True
    assert res["mode"] == "managed"
    assert res["copied"] is False
    assert res["sha256"] == _sha(data)

    row = _latest_install(client)
    assert row.status == "installed"
    assert row.verified is True
    assert row.sha256 == _sha(data)
    assert row.byte_size == len(data)
    assert row.meta_json["adoption"]["mode"] == "managed"
    assert row.meta_json["adoption"]["provenance"] == "verified_in_place"

    art = _artifact(client)
    assert art.install_id == row.id
    assert art.uri and art.uri.endswith(spec.files[0].name)

    view = client.get(f"/api/models/{MODEL_KEY}", headers=authed).json()
    assert view["install"]["status"] == "installed"


def test_adopt_path_copies_into_managed(client, authed, monkeypatch,
                                        tmp_path):
    data = _gguf_bytes()
    spec = _spec_for(data)
    _patch_spec(monkeypatch, spec)
    src = tmp_path / "elsewhere" / "weights.gguf"
    src.parent.mkdir(parents=True)
    src.write_bytes(data)

    r = _post_adopt(client, authed, mode="path", path=str(src))
    assert r.status_code == 200, r.text
    job = _wait_app_job(client, r.json()["job_id"])
    assert job["status"] == "succeeded", job
    res = job["result_json"]
    assert res["copied"] is True
    assert res["provenance"] == "copied"

    dest = _dest(client, spec)
    assert dest.read_bytes() == data          # promoted verified bytes
    assert src.read_bytes() == data           # source preserved
    assert not dest.with_name(dest.name + ".adopt-part").exists()

    row = _latest_install(client)
    assert row.status == "installed" and row.verified
    assert row.meta_json["adoption"]["mode"] == "path"


def test_adopt_path_self_target_is_inplace(client, authed, monkeypatch):
    """Pointing at the managed file itself degrades to in-place
    verification — no copy, honest provenance."""
    data = _gguf_bytes()
    spec = _spec_for(data)
    _patch_spec(monkeypatch, spec)
    dest = _stage_managed(client, spec, data)

    r = _post_adopt(client, authed, mode="path", path=str(dest))
    assert r.status_code == 200, r.text
    job = _wait_app_job(client, r.json()["job_id"])
    assert job["status"] == "succeeded", job
    assert job["result_json"]["copied"] is False


def test_adopt_path_existing_identical_no_copy(client, authed, monkeypatch,
                                               tmp_path):
    data = _gguf_bytes()
    spec = _spec_for(data)
    _patch_spec(monkeypatch, spec)
    dest = _stage_managed(client, spec, data)
    src = tmp_path / "dup.gguf"
    src.write_bytes(data)

    r = _post_adopt(client, authed, mode="path", path=str(src))
    job = _wait_app_job(client, r.json()["job_id"])
    assert job["status"] == "succeeded", job
    assert job["result_json"]["copied"] is False
    assert dest.read_bytes() == data


def test_adopt_removed_model_readopts(client, authed, monkeypatch):
    """Removal → re-adoption is a clean lifecycle, not an error path."""
    data = _gguf_bytes()
    spec = _spec_for(data)
    _patch_spec(monkeypatch, spec)
    _stage_managed(client, spec, data)

    job = _wait_app_job(client, _post_adopt(client, authed).json()["job_id"])
    assert job["status"] == "succeeded"

    r = client.post(f"/api/models/{MODEL_KEY}/remove", headers=authed)
    assert r.status_code == 200, r.text
    assert _latest_install(client).status == "removed"

    _stage_managed(client, spec, data)
    job = _wait_app_job(client, _post_adopt(client, authed).json()["job_id"])
    assert job["status"] == "succeeded", job
    assert _latest_install(client).status == "installed"


def test_adopt_validate_rejects_bad_requests(client):
    from app.adapters.adopt_adapter import ModelAdoptAdapter
    adapter = ModelAdoptAdapter(client.app.state.session_factory,
                              client.app.state.settings)
    import asyncio
    assert "unknown model_key" in asyncio.run(adapter.validate(
        {"model_key": "nope"}))
    assert asyncio.run(adapter.validate(
        {"model_key": MODEL_KEY, "mode": "path"})) == [
        "path adoption requires source_path"]
    # A complete managed-mode request validates clean.
    assert asyncio.run(adapter.validate(
        {"model_key": MODEL_KEY})) == []


# ==================================================================== QN

def test_adopt_unknown_key(client, authed):
    r = client.post("/api/models/no-such/adopt",
                    json={"mode": "managed"}, headers=authed)
    assert r.status_code == 404


def test_adopt_unknown_detect_key(client, authed):
    r = client.get("/api/models/no-such/local-detect", headers=authed)
    assert r.status_code == 404


def test_adopt_planned_model_refused(client, authed, monkeypatch):
    spec = _spec_for(_gguf_bytes())
    spec = dataclasses.replace(spec, support="planned")
    _patch_spec(monkeypatch, spec)
    r = _post_adopt(client, authed)
    assert r.status_code == 422


def test_adopt_restricted_license_refused(client, authed, monkeypatch):
    spec = _spec_for(_gguf_bytes())
    spec = dataclasses.replace(
        spec, license={**spec.license, "commercial_ok": False})
    _patch_spec(monkeypatch, spec)
    r = _post_adopt(client, authed)
    assert r.status_code == 422


def test_adopt_already_installed_409(client, authed, monkeypatch):
    data = _gguf_bytes()
    spec = _spec_for(data)
    _patch_spec(monkeypatch, spec)
    _stage_managed(client, spec, data)
    assert _wait_app_job(
        client, _post_adopt(client, authed).json()["job_id"]
    )["status"] == "succeeded"
    assert _post_adopt(client, authed).status_code == 409


def test_adopt_in_flight_409(client, authed, monkeypatch):
    """A queued download for the same key blocks adoption — the install
    surface is serialized per model."""
    spec = _spec_for(_gguf_bytes())
    _patch_spec(monkeypatch, spec)
    with client.app.state.session_factory() as s:
        s.add(GenerationJob(
            id="fake-dl", project_id=None, adapter_id="ops.model.download",
            kind="model_download", request_json={"model_key": MODEL_KEY},
            status="queued", idempotency_key="test:dl", model_key=MODEL_KEY))
        s.commit()
    r = _post_adopt(client, authed)
    assert r.status_code == 409


def test_adopt_managed_missing_files(client, authed, monkeypatch):
    spec = _spec_for(_gguf_bytes())
    _patch_spec(monkeypatch, spec)          # nothing staged on disk
    r = _post_adopt(client, authed)
    assert r.status_code == 200
    job = _wait_app_job(client, r.json()["job_id"])
    assert job["status"] == "failed"
    assert "artifact_missing" in (job["error"] or "")
    row = _latest_install(client)
    assert row.status == "failed"


def test_adopt_managed_wrong_bytes_refused(client, authed, monkeypatch):
    """Catalog-declared sha256 mismatch — refused, file left untouched,
    row honest-failed, no artifact link."""
    spec = _spec_for(_gguf_bytes())
    _patch_spec(monkeypatch, spec)
    dest = _stage_managed(client, spec, _gguf_bytes() + b"DIFFERENT")
    before = dest.read_bytes()

    job = _wait_app_job(client, _post_adopt(client, authed).json()["job_id"])
    assert job["status"] == "failed"
    assert "verify_failed" in (job["error"] or "")
    assert dest.read_bytes() == before      # never modified
    row = _latest_install(client)
    assert row.status == "failed"
    assert row.verified is not True
    # No link: a failed adoption never associates the catalog artifact.
    assert _artifact(client).install_id is None


def test_adopt_bad_mode_422(client, authed, monkeypatch):
    _patch_spec(monkeypatch, _spec_for(_gguf_bytes()))
    r = client.post(f"/api/models/{MODEL_KEY}/adopt",
                    json={"mode": "sideways"}, headers=authed)
    assert r.status_code == 422


def test_adopt_managed_with_path_422(client, authed, monkeypatch):
    _patch_spec(monkeypatch, _spec_for(_gguf_bytes()))
    r = client.post(f"/api/models/{MODEL_KEY}/adopt",
                    json={"mode": "managed", "path": "D:\\x.gguf"},
                    headers=authed)
    assert r.status_code == 422
    assert "unexpected_path" in r.text


def test_adopt_path_not_absolute_422(client, authed, monkeypatch):
    _patch_spec(monkeypatch, _spec_for(_gguf_bytes()))
    r = client.post(f"/api/models/{MODEL_KEY}/adopt",
                    json={"mode": "path", "path": "rel/file.gguf"},
                    headers=authed)
    assert r.status_code == 422
    assert "path_not_absolute" in r.text


def test_adopt_path_missing_422(client, authed, monkeypatch):
    _patch_spec(monkeypatch, _spec_for(_gguf_bytes()))
    r = client.post(f"/api/models/{MODEL_KEY}/adopt",
                    json={"mode": "path", "path": "D:\\definitely\\not-here.gguf"},
                    headers=authed)
    assert r.status_code == 422
    assert "path_not_found" in r.text


def test_adopt_path_multi_file_422(client, authed, monkeypatch, tmp_path):
    data = _gguf_bytes()
    base = model_catalog.get(MODEL_KEY)
    spec = dataclasses.replace(base, files=(
        model_catalog.ModelFile(name="a.gguf", size_bytes=len(data),
                                url="", sha256=_sha(data)),
        model_catalog.ModelFile(name="b.gguf", size_bytes=len(data),
                                url="", sha256=_sha(data), role="vae"),
    ))
    _patch_spec(monkeypatch, spec)
    src = tmp_path / "one.gguf"
    src.write_bytes(data)
    r = client.post(f"/api/models/{MODEL_KEY}/adopt",
                    json={"mode": "path", "path": str(src)},
                    headers=authed)
    assert r.status_code == 422
    assert "multi_artifact_unsupported" in r.text


def test_adopt_path_wrong_content_refused(client, authed, monkeypatch,
                                          tmp_path):
    spec = _spec_for(_gguf_bytes())
    _patch_spec(monkeypatch, spec)
    src = tmp_path / "bad.gguf"
    src.write_bytes(b"GGUF" + b"\x99" * 9999)   # passes magic, fails sha
    r = _post_adopt(client, authed, mode="path", path=str(src))
    job = _wait_app_job(client, r.json()["job_id"])
    assert job["status"] == "failed"
    assert "verify_failed" in (job["error"] or "")
    assert not _dest(client, spec).exists()
    row = _latest_install(client)
    assert row.status == "failed"


def test_adopt_path_dest_conflict_refused(client, authed, monkeypatch,
                                          tmp_path):
    """A divergent canonical file is NEVER overwritten — refused."""
    spec = _spec_for(_gguf_bytes())
    _patch_spec(monkeypatch, spec)
    dest = _stage_managed(client, spec, _gguf_bytes() + b"X")
    before = dest.read_bytes()
    src = tmp_path / "good.gguf"
    src.write_bytes(_gguf_bytes())

    r = _post_adopt(client, authed, mode="path", path=str(src))
    job = _wait_app_job(client, r.json()["job_id"])
    assert job["status"] == "failed"
    assert "dest_conflict" in (job["error"] or "")
    assert dest.read_bytes() == before      # preserved byte-for-byte


def test_adopt_magic_mismatch_refused(client, authed, monkeypatch):
    """sha256=None spec → size+magic fallback still refuses non-GGUF."""
    data = _gguf_bytes()
    spec = _spec_for(data, sha=None)
    _patch_spec(monkeypatch, spec)
    bad = b"NOT-GGUF" + b"\x00" * (len(data) - 8)
    dest = _stage_managed(client, spec, bad)

    job = _wait_app_job(client, _post_adopt(client, authed).json()["job_id"])
    assert job["status"] == "failed"
    assert "verify_failed" in (job["error"] or "")
    assert dest.read_bytes() == bad


# ==================================================================== QR

def test_adopt_retry_after_failure(client, authed, monkeypatch):
    """Failed adoption leaves an honest 'failed' row the retry reuses —
    no stuck state, no duplicated history."""
    data = _gguf_bytes()
    spec = _spec_for(data)
    _patch_spec(monkeypatch, spec)

    job1 = _wait_app_job(
        client, _post_adopt(client, authed).json()["job_id"])
    assert job1["status"] == "failed"
    assert _latest_install(client).status == "failed"

    _stage_managed(client, spec, data)
    job2 = _wait_app_job(
        client, _post_adopt(client, authed).json()["job_id"])
    assert job2["status"] == "succeeded", job2
    row = _latest_install(client)
    assert row.status == "installed" and row.verified


def test_adopt_never_calls_download(client, authed, monkeypatch,
                                    tmp_path):
    """No-network guarantee: adoption cannot silently fall back to a
    download — the download path is wired to explode if reached."""
    data = _gguf_bytes()
    spec = _spec_for(data)
    _patch_spec(monkeypatch, spec)

    def _boom(*a, **kw):
        raise AssertionError("network path reached during adoption")
    monkeypatch.setattr(model_files, "download_to", _boom)

    src = tmp_path / "src.gguf"
    src.write_bytes(data)
    job = _wait_app_job(
        client, _post_adopt(client, authed, mode="path",
                            path=str(src)).json()["job_id"])
    assert job["status"] == "succeeded", job


def test_adopt_failed_verify_leaves_no_part(client, authed, monkeypatch,
                                            tmp_path):
    """A .adopt-part that fails verification is discarded — no staged
    residue, no canonical file."""
    data = _gguf_bytes()
    spec = _spec_for(data)
    _patch_spec(monkeypatch, spec)
    src = tmp_path / "src.gguf"
    src.write_bytes(data)

    def _always_bad(p, f, fmt):
        return False, "forced test refusal"
    monkeypatch.setattr(model_files, "verify_component", _always_bad)

    job = _wait_app_job(
        client, _post_adopt(client, authed, mode="path",
                            path=str(src)).json()["job_id"])
    assert job["status"] == "failed"
    dest_dir = _dest(client, spec).parent
    if dest_dir.exists():
        assert not list(dest_dir.glob("*.adopt-part"))
        assert not _dest(client, spec).exists()


def test_adopt_source_mutation_refused(client, authed, monkeypatch,
                                       tmp_path):
    """A file that changes mid-verification is refused, not registered."""
    data = _gguf_bytes()
    spec = _spec_for(data)
    _patch_spec(monkeypatch, spec)
    src = tmp_path / "src.gguf"
    src.write_bytes(data)

    real_stat_pair = model_adopt._stat_pair
    calls = {"n": 0}

    def _flaky_stat_pair(p):
        calls["n"] += 1
        size, mtime = real_stat_pair(p)
        # First two probes pass unmodified; later probes report growth —
        # simulating a file that mutates mid-copy.
        return (size + 1 if calls["n"] > 2 else size, mtime)
    monkeypatch.setattr(model_adopt, "_stat_pair", _flaky_stat_pair)

    job = _wait_app_job(
        client, _post_adopt(client, authed, mode="path",
                            path=str(src)).json()["job_id"])
    assert job["status"] == "failed"
    assert "source_mutated" in (job["error"] or "")
    assert not _dest(client, spec).exists()


def test_adopt_link_visible_to_resolver_state(client, authed, monkeypatch):
    """Post-adoption the resolver-visible surface is coherent: install
    row installed+verified AND catalog artifact linked with a real URI
    — the two things execbind/lora_resolve require."""
    data = _gguf_bytes()
    spec = _spec_for(data)
    _patch_spec(monkeypatch, spec)
    _stage_managed(client, spec, data)

    job = _wait_app_job(client, _post_adopt(client, authed).json()["job_id"])
    assert job["status"] == "succeeded"

    with client.app.state.session_factory() as s:
        path = model_files.installed_file(s, client.app.state.settings, spec)
        assert path is not None and path.is_file()
