"""Issue-batch coverage: #178 (download filesystem hardening — lock,
reparse-point refusals, opened-object verification), #15 (backup
estimate dedup + safety margin), #24 (redacted worker stderr tail in
the error surfaced to job detail).

Fully offline and deterministic: connections are scripted stubs — no
socket ever opens.
"""
import json
import os
import subprocess

import pytest
from sqlalchemy import select

from app.adapters import inference
from app.db.models import Asset, AssetFile, AssetVersion, StorageLocation
from app.domain import backup_dest, model_files
from app.domain import download_security as ds
from app.net.egress import EgressRefused

# ------------------------------------------------------------- fakes

class _Resp:
    def __init__(self, body: bytes):
        self.status = 200
        self._b = body
        self._pos = 0

    def getheader(self, name, default=None):
        return default

    def read(self, n=-1):
        if n is None or n < 0:
            n = len(self._b) - self._pos
        out = self._b[self._pos:self._pos + n]
        self._pos += len(out)
        return out


class _Conn:
    def __init__(self, plan, body):
        self.plan = plan
        self._resp = _Resp(body)
        self.closed = False

    def request(self, *a, **k):
        pass

    def getresponse(self):
        return self._resp

    def close(self):
        self.closed = True


def _public_resolver(host, port):
    return [(2, 1, 6, "", ("93.184.216.34", 443))]


# ------------------------------------------------- issue #178 — lock

def test_lock_payload_and_release(tmp_path):
    dest = tmp_path / "m.bin"
    lock = ds.acquire_download_lock(dest)
    try:
        assert lock.exists()
        payload = json.loads(lock.read_text())
        assert payload["pid"] == os.getpid()
    finally:
        ds.release_download_lock(lock)
    assert not lock.exists()


def test_lock_refuses_second_writer(tmp_path):
    dest = tmp_path / "m.bin"
    lock = ds.acquire_download_lock(dest)
    try:
        with pytest.raises(EgressRefused) as ei:
            ds.acquire_download_lock(dest)
        assert ei.value.code == "locked"
    finally:
        ds.release_download_lock(lock)


def test_download_to_refuses_while_locked(tmp_path):
    """A held lock makes download_to refuse before any transport opens."""
    dest = tmp_path / "models" / "m.gguf"
    dest.parent.mkdir()
    lock = ds.acquire_download_lock(dest)
    try:
        with pytest.raises(EgressRefused) as ei:
            model_files.download_to(
                dest, "https://huggingface.co/x/m.gguf",
                allowed_hosts=("huggingface.co",),
                conn_factory=lambda plan: _Conn(plan, b"GGUF"))
        assert ei.value.code == "locked"
    finally:
        ds.release_download_lock(lock)


def test_stale_lock_dead_holder_reclaimed(tmp_path):
    """A lock whose recorded holder no longer exists is stale — the next
    download reclaims it rather than refusing forever."""
    dest = tmp_path / "m.bin"
    lock = dest.with_suffix(dest.suffix + ".lock")
    lock.write_text(json.dumps({"pid": 4294967, "ts": 0}))  # dead/absurd pid
    acquired = ds.acquire_download_lock(dest)
    try:
        assert acquired == lock
        payload = json.loads(lock.read_text())
        assert payload["pid"] == os.getpid()  # ours now
    finally:
        ds.release_download_lock(acquired)


def test_lock_unreadable_payload_refused(tmp_path):
    """A lock with no readable holder can't prove staleness — refuse."""
    dest = tmp_path / "m.bin"
    lock = dest.with_suffix(dest.suffix + ".lock")
    lock.write_text("not json")
    try:
        with pytest.raises(EgressRefused) as ei:
            ds.acquire_download_lock(dest)
        assert ei.value.code == "locked"
    finally:
        lock.unlink(missing_ok=True)


def test_download_to_releases_lock_on_success(tmp_path):
    body = b"GGUF" + b"x" * 32
    dest = tmp_path / "models" / "m.gguf"
    out = model_files.download_to(
        dest, "https://huggingface.co/x/m.gguf",
        expected_size=len(body), allowed_hosts=("huggingface.co",),
        resolver=_public_resolver,
        conn_factory=lambda plan: _Conn(plan, body))
    assert out["bytes"] == len(body)
    assert dest.read_bytes() == body
    # Lock released, partial state cleaned, lock file itself is gone.
    assert not dest.with_suffix(dest.suffix + ".lock").exists()
    assert not dest.with_suffix(dest.suffix + ".part").exists()


# ------------------------------------------- issue #178 — reparse pts

def test_ensure_not_reparse_plain_paths(tmp_path):
    f = tmp_path / "f.bin"
    f.write_bytes(b"x")
    ds.ensure_not_reparse(f)                 # regular file: fine
    ds.ensure_not_reparse(tmp_path / "missing.bin")  # absent: fine


@pytest.mark.skipif(os.name != "nt", reason="junctions are Windows-only")
def test_ensure_not_reparse_junction(tmp_path):
    """A directory junction is a reparse point that is_symlink() misses."""
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "link"
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                       capture_output=True, check=False)
    if r.returncode != 0 or not link.exists():
        pytest.skip("junction creation unavailable in this environment")
    assert not link.is_symlink()             # the gap this fix closes
    with pytest.raises(EgressRefused) as ei:
        ds.ensure_not_reparse(link)
    assert ei.value.code == "symlink"


# --------------------------------------- issue #178 — open .part gate

def test_open_part_file_roundtrip(tmp_path):
    p = tmp_path / "a.part"
    with ds.open_part_file(p, append=False) as fh:
        fh.write(b"abc")
    with ds.open_part_file(p, append=True) as fh:
        fh.write(b"def")
    assert p.read_bytes() == b"abcdef"


def test_verify_opened_file_accepts_real_object(tmp_path):
    root = tmp_path / "models"
    root.mkdir()
    p = root / "a.part"
    with ds.open_part_file(p, append=False) as fh:
        ds.verify_opened_file(fh, p, root)   # same object, inside root
        fh.write(b"x")
    assert p.read_bytes() == b"x"


def test_verify_opened_file_rejects_wrong_object(tmp_path):
    """A handle whose object differs from the checked path refuses."""
    root = tmp_path / "models"
    root.mkdir()
    intended = root / "a.part"
    intended.write_bytes(b"1")
    other = root / "b.part"
    with ds.open_part_file(other, append=False) as fh:
        with pytest.raises(EgressRefused) as ei:
            ds.verify_opened_file(fh, intended, root)
        assert ei.value.code == "path_traversal"


def test_open_part_file_refuses_symlink_leaf(tmp_path):
    """Leaf-level TOCTOU: a symlinked .part must never yield a handle that
    follows to the target — refusal at open (POSIX O_NOFOLLOW) or at
    the post-open object check (Windows reparse-point open)."""
    target = tmp_path / "target.bin"
    target.write_bytes(b"secret")
    link = tmp_path / "link.part"
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as e:
        pytest.skip(f"symlinks unavailable: {e}")
    try:
        fh = ds.open_part_file(link, append=False)
    except OSError:
        return  # refused at open — correct
    with fh, pytest.raises(EgressRefused):
        ds.verify_opened_file(fh, link, tmp_path)


# ------------------------------------------------- issue #15 — sizing

def _add_blob(s, loc_id: str, sha: str, size: int) -> None:
    s.add(AssetFile(sha256=sha, storage_location_id=loc_id,
                    rel_path=f"blobs/{sha[:2]}/{sha}", byte_size=size,
                    status="ready"))


def _add_asset(s, project_id: str, sha: str, name: str) -> None:
    a = Asset(project_id=project_id, name=name)
    s.add(a)
    s.flush()
    s.add(AssetVersion(asset_id=a.id, version_no=1, sha256=sha))


def test_estimate_dedupes_blobs_and_adds_margin(client, tmp_path):
    from tests.conftest import make_project
    proj = make_project(client)
    sf = client.app.state.session_factory
    blob = 4 * 1024 * 1024
    with sf() as s:
        loc = s.execute(select(StorageLocation)).scalars().first()
        if loc is None:
            loc = StorageLocation(label="t", root_path=str(tmp_path))
            s.add(loc)
            s.flush()
        sha = "ab" * 32
        _add_blob(s, loc.id, sha, blob)
        # Two assets referencing the SAME blob — dedup counts it once.
        _add_asset(s, proj["id"], sha, "one")
        _add_asset(s, proj["id"], sha, "two")
        s.commit()
        est = backup_dest.estimate_package_bytes(s, proj["id"])
    margin = max(backup_dest.ESTIMATE_OVERHEAD, blob // 32)
    assert est == blob + backup_dest.ENTRY_OVERHEAD + margin


def test_estimate_margin_scales_with_payload(client, tmp_path):
    """Beyond the flat floor the margin grows with payload — issue #15's
    'incompressible media undershoot' can't approach the cap unnoticed."""
    from tests.conftest import make_project
    proj = make_project(client)
    sf = client.app.state.session_factory
    blob = 2 * 1024 ** 3  # 2 GiB → proportional margin exceeds 16 MiB floor
    with sf() as s:
        loc = s.execute(select(StorageLocation)).scalars().first()
        if loc is None:
            loc = StorageLocation(label="t", root_path=str(tmp_path))
            s.add(loc)
            s.flush()
        sha = "cd" * 32
        _add_blob(s, loc.id, sha, blob)
        _add_asset(s, proj["id"], sha, "big")
        s.commit()
        est = backup_dest.estimate_package_bytes(s, proj["id"])
    assert est >= blob + blob // 32  # margin is payload-proportional


# -------------------------------------------- issue #24 — worker tail

def test_friendly_error_redacts_paths_and_secrets():
    tail = ("io error writing C:\\models\\sd15\\unet.gguf "
            "api_key=sk-abcdef1234567890")
    msg = inference._friendly_error(tail, None)
    assert "<path>" in msg
    assert "[redacted]" in msg
    assert "sk-abcdef" not in msg
    assert "C:\\models" not in msg


def test_friendly_error_preserves_bounded_tail_context():
    tail = "init ok\nloading weights\nfatal: tensor shape mismatch"
    msg = inference._friendly_error(tail, None)
    assert msg.startswith("generation failed: fatal: tensor shape mismatch")
    assert "worker tail:" in msg
    assert "init ok" in msg and "loading weights" in msg


def test_friendly_error_oom_keeps_hint_and_tail():
    msg = inference._friendly_error(
        "ggml alloc\nfailed to allocate 8GiB cuda buffer", None)
    assert "out of memory" in msg
    assert "worker tail:" in msg


def test_friendly_error_empty_tail_fallback():
    assert inference._friendly_error("", None) == \
        "generation failed: worker exited with an error"
