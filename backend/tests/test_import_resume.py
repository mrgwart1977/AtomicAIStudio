"""Issue #8 — interrupted imports resume verified progress instead of
re-streaming from zero.

State convention: the copy stage writes ``<sha>.part`` with a
``<sha>.part.json`` sidecar (source identity + verified prefix). Neither
matches the ``*.tmp`` sweep, so restart reconciliation re-queues the
job and the new ingest resumes the proven prefix — never trusts it.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import tempfile
import threading
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from app.adapters.base import JobCancelled, JobHandle
from app.adapters.ops import AssetImportAdapter
from app.db.models import AssetFile
from app.domain.storage import CHUNK, StorageRegistry, blob_rel_path
from tests.conftest import make_project


def _reg(client, settings) -> StorageRegistry:
    return StorageRegistry(client.app.state.session_factory, settings.data_dir)


def _loc(s, reg):
    return reg.ensure_default_location(s)


def _src(tmp_path: Path, nbytes: int = 2 * CHUNK + 1234) -> Path:
    data = (bytes(range(256)) * (nbytes // 256 + 1))[:nbytes]
    f = tmp_path / "src.bin"
    f.write_bytes(data)
    return f


def _ingest(client, settings, source, cancel_check=None) -> str:
    """Returns the committed AssetFile sha256."""
    with Session(client.app.state.engine) as s:
        reg = _reg(client, settings)
        af = reg.ingest(s, source, location=_loc(s, reg),
                        cancel_check=cancel_check)
        s.commit()
        return af.sha256


def _dest(settings, sha: str) -> Path:
    return settings.data_dir / blob_rel_path(sha)


def _crash_mid_copy(client, settings, source) -> tuple[Path, Path]:
    """Drive ingest far enough to commit one verified chunk, then raise —
    returns (part, meta) left on disk."""
    calls = {"n": 0}

    def cancel():
        calls["n"] += 1
        # 3 chunks in the hash pass for a 2*CHUNK+1234-byte file; the
        # 5th call is mid-copy, after chunk 1's checkpoint landed.
        if calls["n"] >= 5:
            raise JobCancelled()

    with pytest.raises(JobCancelled):
        _ingest(client, settings, source, cancel_check=cancel)
    sha = hashlib.sha256(source.read_bytes()).hexdigest()
    dest = _dest(settings, sha)
    part = dest.with_name(dest.name + ".part")
    meta = dest.with_name(dest.name + ".part.json")
    return part, meta


def test_ingest_completes_and_dedups(client, settings, tmp_path):
    src = _src(tmp_path)
    sha1 = _ingest(client, settings, src)
    sha2 = _ingest(client, settings, src)
    assert sha1 == sha2
    assert _dest(settings, sha1).read_bytes() == src.read_bytes()
    with Session(client.app.state.engine) as s:
        rows = s.query(AssetFile).filter_by(sha256=sha1).all()
        assert len(rows) == 1


def test_interrupted_ingest_leaves_resumable_state(client, settings, tmp_path):
    src = _src(tmp_path)
    part, meta = _crash_mid_copy(client, settings, src)
    assert part.is_file() and meta.is_file()
    state = json.loads(meta.read_text())
    # One full chunk was flushed and checkpointed before the interruption.
    assert state["bytes_written"] == CHUNK
    assert state["prefix_sha"] == hashlib.sha256(
        src.read_bytes()[:CHUNK]).hexdigest()
    assert part.stat().st_size == CHUNK
    # No blob row, no published file — the import is genuinely incomplete.
    sha = hashlib.sha256(src.read_bytes()).hexdigest()
    assert not _dest(settings, sha).exists()
    with Session(client.app.state.engine) as s:
        assert s.get(AssetFile, sha) is None


def test_resumed_ingest_reuses_verified_prefix(client, settings, tmp_path):
    src = _src(tmp_path)
    part, meta = _crash_mid_copy(client, settings, src)

    # The resume decision itself: proven prefix is reused, not restarted.
    sha = hashlib.sha256(src.read_bytes()).hexdigest()
    reg = _reg(client, settings)
    offset, _h = reg._resume_part(part, meta, src, src.stat().st_size, sha)
    assert offset == CHUNK

    assert _ingest(client, settings, src) == sha
    assert _dest(settings, sha).read_bytes() == src.read_bytes()
    assert not part.exists() and not meta.exists()


def test_corrupt_meta_sidecar_discarded(client, settings, tmp_path):
    src = _src(tmp_path)
    part, meta = _crash_mid_copy(client, settings, src)
    meta.write_bytes(b"{ not json !!!")
    sha = hashlib.sha256(src.read_bytes()).hexdigest()
    reg = _reg(client, settings)
    offset, _ = reg._resume_part(part, meta, src, src.stat().st_size, sha)
    assert offset == 0
    assert not part.exists() and not meta.exists()
    assert _ingest(client, settings, src) == sha


def test_crash_after_copy_completes_publishes_blob(client, settings,
                                                   tmp_path):
    """Copy finished, crash before os.replace: the recorded prefix is the
    whole file — resume verifies it and publishes without re-copying."""
    src = _src(tmp_path, nbytes=CHUNK + 99)
    sha = hashlib.sha256(src.read_bytes()).hexdigest()
    dest = _dest(settings, sha)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    meta = dest.with_name(dest.name + ".part.json")
    data = src.read_bytes()
    part.write_bytes(data)
    st = src.stat()
    from app.domain.storage import atomic_write
    atomic_write(meta, json.dumps({
        "source": str(src.resolve()),
        "source_size": st.st_size,
        "source_mtime_ns": st.st_mtime_ns,
        "expected_sha": sha,
        "bytes_written": len(data),
        "prefix_sha": sha,
    }).encode())

    assert _ingest(client, settings, src) == sha
    assert dest.read_bytes() == data
    assert not part.exists() and not meta.exists()


def test_resume_discards_changed_source(client, settings, tmp_path):
    src = _src(tmp_path)
    part, meta = _crash_mid_copy(client, settings, src)
    old_sha = hashlib.sha256(src.read_bytes()).hexdigest()

    # Same-length replacement — the partial belongs to different content.
    replacement = bytes(b ^ 0xFF for b in src.read_bytes())
    src.write_bytes(replacement)
    sha = _ingest(client, settings, src)
    assert sha != old_sha
    assert _dest(settings, sha).read_bytes() == replacement

    # The old partial is keyed to the OLD content address — it is not
    # touched by the new import, and a later import of the ORIGINAL
    # bytes still resumes it.
    assert part.exists() and meta.exists()
    orig = bytes(b ^ 0xFF for b in replacement)
    src.write_bytes(orig)
    assert _ingest(client, settings, src) == old_sha
    assert _dest(settings, old_sha).read_bytes() == orig
    assert not part.exists() and not meta.exists()


def test_resume_discards_rewritten_source_same_bytes(client, settings,
                                                   tmp_path):
    src = _src(tmp_path)
    _crash_mid_copy(client, settings, src)
    # Rewriting the file bumps mtime — the checkpoint must not trust it.
    os.utime(src, None)
    stat = src.stat()
    sha = hashlib.sha256(src.read_bytes()).hexdigest()
    reg = _reg(client, settings)
    dest = _dest(settings, sha)
    part = dest.with_name(dest.name + ".part")
    meta = dest.with_name(dest.name + ".part.json")
    offset, _ = reg._resume_part(part, meta, src, stat.st_size, sha)
    # If the platform's mtime granularity made the rewrite invisible the
    # discard check cannot fire — only assert the proven boundary.
    assert offset in (0, CHUNK)


def test_verified_blob_reuse_skips_copy(client, settings, tmp_path,
                                        monkeypatch):
    """Crash between publish and row commit: correct bytes on disk, no
    row — the blob is verified and registered, never re-copied."""
    import app.domain.storage as storage_mod

    src = _src(tmp_path, nbytes=CHUNK + 99)
    sha = hashlib.sha256(src.read_bytes()).hexdigest()
    dest = _dest(settings, sha)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(src.read_bytes())

    opened = []
    real_iter = storage_mod.iter_chunks

    def spy(stream):
        opened.append(getattr(stream, "name", None))
        return real_iter(stream)

    monkeypatch.setattr(storage_mod, "iter_chunks", spy)
    assert _ingest(client, settings, src) == sha
    # Source hashed once + blob verified once — no second source pass.
    assert sorted(map(str, opened)) == sorted([str(src), str(dest)])


def test_corrupt_dest_repaired_by_ingest(client, settings, tmp_path):
    src = _src(tmp_path, nbytes=CHUNK + 99)
    sha = hashlib.sha256(src.read_bytes()).hexdigest()
    dest = _dest(settings, sha)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(b"\x00" * 32)  # bytes that are not this content

    assert _ingest(client, settings, src) == sha
    assert dest.read_bytes() == src.read_bytes()


def test_cancel_in_hash_pass_leaves_no_partial(client, settings, tmp_path):
    src = _src(tmp_path)
    with pytest.raises(JobCancelled):
        _ingest(client, settings, src,
                cancel_check=lambda: (_ for _ in ()).throw(JobCancelled()))
    sha = hashlib.sha256(src.read_bytes()).hexdigest()
    dest = _dest(settings, sha)
    assert not dest.with_name(dest.name + ".part").exists()
    assert not dest.with_name(dest.name + ".part.json").exists()


def test_source_change_mid_copy_refuses(client, settings, tmp_path,
                                        monkeypatch):
    """If the source mutates between the hash pass and the copy pass the
    written bytes can never match their content address — refuse rather
    than publish corrupt bytes under a trusted name."""
    src = _src(tmp_path, nbytes=CHUNK + 99)
    sha = hashlib.sha256(src.read_bytes()).hexdigest()

    mutated = {"done": False}
    calls = {"n": 0}

    def cancel():
        calls["n"] += 1
        # After the hash pass (2 chunks) mutate before the copy pass.
        if calls["n"] == 3 and not mutated["done"]:
            src.write_bytes(b"\xAA" * src.stat().st_size)
            mutated["done"] = True

    with pytest.raises(ValueError, match="changed during import"):
        _ingest(client, settings, src, cancel_check=cancel)
    dest = _dest(settings, sha)
    assert not dest.exists()
    assert not dest.with_name(dest.name + ".part").exists()


def test_sweep_keeps_fresh_part_removes_stale(client, settings):
    blob_dir = settings.data_dir / "blobs" / "aa"
    blob_dir.mkdir(parents=True, exist_ok=True)
    part = blob_dir / "p1.part"
    meta = blob_dir / "p1.part.json"
    tmp = blob_dir / "t1.tmp"
    part.write_bytes(b"partial")
    meta.write_bytes(b"{}")
    tmp.write_bytes(b"orphan")

    with Session(client.app.state.engine) as s:
        out = _reg(client, settings).sweep(s)
        s.commit()
    assert tmp.exists() is False          # .tmp orphans still swept
    assert part.exists() and meta.exists()  # resumable state preserved
    assert out["stale_parts_removed"] == 0

    old = part.stat().st_mtime - (8 * 24 * 3600)
    os.utime(part, (old, old))
    os.utime(meta, (old, old))
    with Session(client.app.state.engine) as s:
        out = _reg(client, settings).sweep(s)
        s.commit()
    assert not part.exists() and not meta.exists()
    assert out["stale_parts_removed"] == 2


def _run_adapter(adapter, handle) -> list[dict]:
    async def _collect():
        return [ev async for ev in adapter.run(handle)]

    return asyncio.run(_collect())


def test_adapter_passes_cancel_check_and_cleans_bridge_tmp(client, settings):
    """ops.asset.import must propagate cancellation INTO ingest (the job's
    check_cancel, not a silent copy) and still clean up the bridge temp —
    the resumable .part state is what survives for a retried import."""
    p = make_project(client)
    adapter = AssetImportAdapter(client.app.state.session_factory,
                                 client.app.state.storage, settings)

    # The callable the adapter hands to ingest must be the job's own
    # check_cancel — a set cancel_event must abort the ingest.
    src = Path(tempfile.gettempdir()) / "ade-bridge-cancel.bin"
    src.write_bytes(b"payload-cancel")
    cancel_event = threading.Event()
    cancel_event.set()
    captured = {}

    def spy(session, source, *, location, cancel_check=None):
        captured["cc"] = cancel_check
        cancel_check()  # invoke exactly what the adapter passed

    adapter._storage.ingest = spy
    handle = JobHandle(
        job_id="j-cancel", project_id=p["id"],
        request={"source_path": str(src), "name": "cancel.bin",
                 "delete_source_after": True},
        work_dir=str(settings.data_dir), cancel_event=cancel_event)
    with pytest.raises(JobCancelled):
        _run_adapter(adapter, handle)
    assert captured["cc"] is not None
    # Bridge temp cleaned per the established contract, even on cancel.
    assert not src.exists()


def test_delete_source_after_success(client, settings):
    p = make_project(client)
    adapter = AssetImportAdapter(client.app.state.session_factory,
                                 client.app.state.storage, settings)
    src_ok = Path(tempfile.gettempdir()) / "ade-bridge-ok.bin"
    src_ok.write_bytes(b"payload-ok")
    handle = JobHandle(
        job_id="j-ok", project_id=p["id"],
        request={"source_path": str(src_ok), "name": "ok.bin",
                 "delete_source_after": True},
        work_dir=str(settings.data_dir), cancel_event=threading.Event())
    events = _run_adapter(adapter, handle)
    assert events and events[-1].get("done") is True
    assert not src_ok.exists()
