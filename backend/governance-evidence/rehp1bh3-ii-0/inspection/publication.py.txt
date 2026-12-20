"""Bounded non-replacing evidence publication primitives.

Create-only publication for the ECG evidence namespace. Final publication
uses os.link (same-filesystem hard-link), which cannot replace an existing
destination. No os.replace, no overwrite-capable rename fallback, no
destination deletion, no direct finalized-file writes, no rewriting of
finalized evidence. Namespace atomicity is distinguished from power-loss
durability; universal filesystem durability is not claimed.
"""

from __future__ import annotations

import hashlib
import os
import tempfile

_ATTR_REPARSE = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT (Windows)


class PublicationError(Exception):
    """Base class for publication failures."""


class PublicationConflict(PublicationError):
    """Destination already exists or a competing publication won."""


class PublicationRefused(PublicationError):
    """Refused: containment, reparse-point, unsupported or identity failure."""


class PublicationUnsupported(PublicationError):
    """Filesystem does not support the required publication semantics."""


def _reparse_or_symlink(path: str) -> bool:
    """True if path itself is a symlink or reparse point (Windows junctions
    and other reparse points included; POSIX falls back to islink)."""
    try:
        if os.path.islink(path):
            return True
        attrs = getattr(os.lstat(path), "st_file_attributes", 0) or 0
        return bool(attrs & _ATTR_REPARSE)
    except OSError:
        return False


def _check_containment(path: str, allowed_root: str) -> str:
    """Return the real path if contained under realpath(allowed_root),
    else refuse. Refuses when containment cannot be established."""
    root_real = os.path.realpath(allowed_root)
    real = os.path.realpath(path)
    if real != root_real and not real.startswith(root_real + os.sep):
        raise PublicationRefused(f"containment failure: {path}")
    return real


def _check_dest_path(dest_path: str, allowed_root: str) -> None:
    """Containment plus per-component reparse/symlink refusal below the
    root. Ancestor components above the root are trusted (root is a
    supplied engineering evidence root)."""
    root_real = os.path.realpath(allowed_root)
    if os.path.isabs(dest_path) is False:
        raise PublicationRefused("dest: must be absolute")
    if os.path.lexists(dest_path) and _reparse_or_symlink(dest_path):
        raise PublicationRefused("dest: reparse point or symlink")
    # Walk components from dest up to (but not including) root_real.
    cur = os.path.dirname(dest_path)
    seen = set()
    while True:
        real = os.path.realpath(cur)
        if real == root_real:
            break
        if not real.startswith(root_real + os.sep):
            raise PublicationRefused("dest: escapes evidence root")
        if cur in seen:
            raise PublicationRefused("dest: path cycle")
        seen.add(cur)
        if _reparse_or_symlink(cur):
            raise PublicationRefused(f"dest ancestor is reparse/symlink: {cur}")
        parent = os.path.dirname(cur)
        if parent == cur:
            raise PublicationRefused("dest: root not reached")
        cur = parent


def sha256_file(path: str, max_bytes: int | None = None) -> str:
    """Digest an existing file. Bounded read when max_bytes given —
    reads at most max_bytes+1 and marks nothing about intent."""
    h = hashlib.sha256()
    remaining = max_bytes + 1 if max_bytes is not None else None
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024) if remaining is None else f.read(min(1024 * 1024, remaining))
            if not chunk:
                break
            h.update(chunk)
            if remaining is not None:
                remaining -= len(chunk)
                if remaining <= 0:
                    break
    return h.hexdigest()


def verify_identity(path: str, expected_sha256: str, expected_size: int) -> bool:
    """Verify a published artifact's actual bytes against expected identity."""
    try:
        st = os.stat(path)
    except OSError:
        return False
    if st.st_size != expected_size:
        return False
    return sha256_file(path) == expected_sha256


def create_temp(dir_path: str, prefix: str, data: bytes, max_bytes: int) -> str:
    """Create a bounded temporary artifact inside dir_path (same
    filesystem as the final destination). Returns the temp path.
    Caller owns deletion; temps are never published in place."""
    if len(data) > max_bytes:
        raise PublicationRefused("temp: data exceeds bound")
    fd, tmp = tempfile.mkstemp(prefix=prefix, dir=dir_path)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return tmp


def publish_final(tmp_path: str, dest_path: str, allowed_root: str) -> dict:
    """Non-replacing atomic publication via os.link.

    tmp_path must already reside on the same filesystem as dest_path
    (the caller creates temps in the destination directory). Refuses:
    containment failure, reparse/symlink components, existing destination
    (conflict), unsupported link semantics. Never modifies an existing
    destination. Returns the verified identity record of the finalized
    artifact.
    """
    tmp_real = _check_containment(tmp_path, allowed_root)
    _check_dest_path(dest_path, allowed_root)
    if _reparse_or_symlink(tmp_real):
        raise PublicationRefused("tmp: reparse point or symlink")
    if not os.path.isfile(tmp_real):
        raise PublicationRefused("tmp: not a regular file")
    st = os.stat(tmp_real)
    expected = {"sha256": sha256_file(tmp_real), "size": st.st_size}

    if os.path.lexists(dest_path):
        raise PublicationConflict(f"destination exists: {dest_path}")
    try:
        os.link(tmp_real, dest_path)
    except FileExistsError:
        raise PublicationConflict(f"destination exists: {dest_path}") from None
    except NotImplementedError as e:
        raise PublicationUnsupported("os.link unsupported") from e
    except OSError as e:
        # EXDEV (cross-device) or unsupported filesystem semantics.
        if getattr(e, "winerror", None) in (17, 50, 5) or e.errno in (
            18,  # EXDEV
            1,   # EPERM
            45,  # ENOTSUP / EOPNOTSUPP on some platforms
            95,
        ):
            raise PublicationUnsupported(
                f"link unsupported: {e}"
            ) from e
        raise PublicationRefused(f"link failed: {e}") from e

    # Verify the actual finalized identity, not the intended one.
    if not verify_identity(dest_path, expected["sha256"], expected["size"]):
        raise PublicationRefused("post-publication identity verification failed")
    return {
        "path": dest_path,
        "sha256": expected["sha256"],
        "size": expected["size"],
        "publication": "link",
    }
