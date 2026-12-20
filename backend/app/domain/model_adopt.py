"""OD221 — local catalog-model adoption (ops.model.adopt domain core).

Registers an already-on-disk copy of a CATALOG model under the same
verify-before-publish contract as downloads — no network, ever. Two
bounded modes:

  managed — every declared file already sits at the canonical managed
            location (models_root/<key>/<file>). Verified in place.
  path    — ONE user-pointed file is verified at the source, copied into
            managed storage via a ``.adopt-part`` stage, verified again,
            and only then promoted. Bounded to single-file specs.

Refusals are structured (``AdoptRefused`` with a taxonomy code): never a
silent fallback to download, never an overwrite of divergent canonical
bytes, never registration of unverified content. A failed attempt leaves
the install row ``failed`` with the refusal code — the honest state a
retry can build on.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ModelInstall
from app.domain import model_artifacts, model_files, model_import
from app.domain.model_catalog import ModelSpec

_CHUNK = 4 * 1024 * 1024


class AdoptRefused(Exception):
    """Structured refusal. `code` is the taxonomy code; `detail` is a
    short sanitized message that never embeds the source path."""

    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


# ------------------------------------------------------------- detection

def detect_local(session: Session, settings, spec: ModelSpec) -> dict[str, Any]:
    """Cheap presence probe for the UI affordance — existence + declared
    size only, no hashing. The job still verifies every byte."""
    dest_dir = model_files.model_dir(
        model_files.models_root(session, settings), spec)
    files = []
    for mf in spec.files:
        p = dest_dir / mf.name
        size = p.stat().st_size if p.is_file() else 0
        files.append({
            "name": mf.name,
            "role": mf.role,
            "present": p.is_file(),
            "size_bytes": size,
            "expected_bytes": mf.size_bytes,
            "size_match": bool(p.is_file()
                               and mf.size_bytes
                               and size == mf.size_bytes),
        })
    return {
        "model_key": spec.key,
        "files": files,
        "all_present": bool(files) and all(f["present"] for f in files),
    }


# ----------------------------------------------------------------- adopt

def _latest_row(session: Session, model_key: str) -> ModelInstall | None:
    return session.execute(
        select(ModelInstall).where(ModelInstall.model_key == model_key)
        .order_by(ModelInstall.created_at.desc())
    ).scalars().first()


def _stat_pair(p: Path) -> tuple[int, int]:
    st = p.stat()
    return (st.st_size, st.st_mtime_ns)


def _sha256_of(p: Path, cancel_check=None) -> str:
    sha = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(_CHUNK), b""):
            if cancel_check:
                cancel_check()
            sha.update(chunk)
    return sha.hexdigest()


def _verify_file(p: Path, mf, fmt: str, cancel_check=None) -> str:
    """Verify one managed file in place (reparse-guarded, stat-bracketed
    against mutation). Returns the content sha256 for provenance."""
    if model_import._is_reparse(p, is_dir=False):
        raise AdoptRefused(
            "path_is_link", f"{mf.name} is a link or reparse point")
    before = _stat_pair(p)
    ok, why = model_files.verify_component(p, mf, fmt)
    if not ok:
        raise AdoptRefused("verify_failed", f"{mf.name}: {why}")
    if _stat_pair(p) != before:
        raise AdoptRefused(
            "source_mutated", f"{mf.name} changed during verification")
    return mf.sha256 or _sha256_of(p, cancel_check)


def _adopt_managed(spec: ModelSpec, dest_dir: Path,
                   cancel_check=None, progress=None) -> dict[str, Any]:
    """Verify every declared component already at its canonical managed
    location. Nothing is copied or moved."""
    n = len(spec.files)
    missing = [mf.name for mf in spec.files
               if not (dest_dir / mf.name).is_file()]
    if missing:
        raise AdoptRefused(
            "artifact_missing",
            f"{len(missing)} declared file(s) absent from the models "
            f"folder: {', '.join(missing[:3])}")
    byte_size = 0
    sha = None
    for i, mf in enumerate(spec.files):
        if cancel_check:
            cancel_check()
        if progress:
            progress(0.05 + 0.85 * (i / n),
                     f"verifying {mf.name} ({i + 1}/{n})")
        got = _verify_file(dest_dir / mf.name, mf, spec.fmt, cancel_check)
        if mf.role == "diffusion" or sha is None:
            sha = got
        byte_size += (dest_dir / mf.name).stat().st_size
    return {"copied": False, "provenance": "verified_in_place",
            "byte_size": byte_size, "sha256": sha,
            "path": str(dest_dir / spec.files[0].name)}


def _adopt_path(spec: ModelSpec, dest_dir: Path, source_path: str,
                cancel_check=None, progress=None) -> dict[str, Any]:
    """Copy one user-pointed file through the .adopt-part staging
    contract: source-bracketed stat, streamed copy, post-copy source
    re-stat, part verification, atomic promote."""
    if len(spec.files) != 1:
        raise AdoptRefused(
            "multi_artifact_unsupported",
            "path adoption covers single-file models — place the files "
            "in the models folder and use the managed mode instead")
    mf = spec.files[0]
    try:
        rp = model_import.validate_source_path(source_path or "")
    except model_import.ImportRefused as exc:
        raise AdoptRefused(exc.code, exc.detail) from None
    dest = dest_dir / mf.name
    if rp == dest:
        # The user pointed at the managed copy itself — in-place
        # verification is the honest operation, no copy.
        return _adopt_managed(spec, dest_dir, cancel_check, progress)
    if progress:
        progress(0.05, f"verifying {rp.name}")
    # Refuse before copying when a canonical file already occupies dest:
    # identical content adopts in place, divergent content is never
    # overwritten.
    if dest.exists():
        if model_files.verify_component(dest, mf, spec.fmt)[0]:
            return _adopt_managed(spec, dest_dir, cancel_check, progress)
        raise AdoptRefused(
            "dest_conflict",
            "a different file already occupies the install location — "
            "it was left untouched")
    if cancel_check:
        cancel_check()
    src_before = _stat_pair(rp)
    ok, why = model_files.verify_component(rp, mf, spec.fmt)
    if not ok:
        raise AdoptRefused("verify_failed", f"{rp.name}: {why}")
    if _stat_pair(rp) != src_before:
        raise AdoptRefused(
            "source_mutated", f"{rp.name} changed during verification")

    dest_dir.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".adopt-part")
    total = rp.stat().st_size or 1
    sha = hashlib.sha256()
    copied = 0
    try:
        with open(rp, "rb") as src, open(part, "wb") as out:
            while True:
                if cancel_check:
                    cancel_check()
                chunk = src.read(_CHUNK)
                if not chunk:
                    break
                out.write(chunk)
                sha.update(chunk)
                copied += len(chunk)
                if progress:
                    progress(0.05 + 0.7 * (copied / total),
                             f"copying {copied / 1e9:.2f} / "
                             f"{total / 1e9:.2f} GB")
        if _stat_pair(rp) != src_before:
            raise AdoptRefused(
                "source_mutated",
                f"{rp.name} changed while it was being copied")
        if progress:
            progress(0.8, f"verifying copied {mf.name}")
        ok, why = model_files.verify_component(part, mf, spec.fmt)
        if not ok:
            raise AdoptRefused("verify_failed", f"{mf.name}: {why}")
        if dest.exists():
            raise AdoptRefused(
                "dest_conflict",
                "a file appeared at the install location mid-copy — "
                "it was left untouched")
        os.replace(part, dest)
    except Exception:
        part.unlink(missing_ok=True)
        raise
    if progress:
        progress(0.9, f"verifying installed {mf.name}")
    if _stat_pair(rp) != src_before:
        raise AdoptRefused(
            "source_mutated",
            f"{rp.name} changed after the copy finished")
    return {"copied": True, "provenance": "copied",
            "byte_size": dest.stat().st_size,
            "sha256": sha.hexdigest(), "path": str(dest)}


def adopt(session: Session, settings, spec: ModelSpec, *,
          mode: str = "managed", source_path: str | None = None,
          cancel_check: Callable[[], None] | None = None,
          progress: Callable[[float, str], None] | None = None,
          job_id: str | None = None) -> dict[str, Any]:
    """Verify + register catalog `spec` from on-disk bytes. Runs inside
    the caller's session; the caller commits. Refusals raise
    AdoptRefused (or JobCancelled) — the install row, once created, is
    left in the honest "failed" state by this function.
    """
    # --- refusals that never create an install row ---
    if spec.support == "planned":
        raise AdoptRefused(
            "unsupported",
            f"{spec.display_name} is a planned model — no local support "
            "in this build")
    if not spec.license.get("commercial_ok", True):
        raise AdoptRefused(
            "license_restricted",
            f"{spec.display_name} is license-restricted")
    if not spec.files:
        raise AdoptRefused(
            "no_artifact",
            f"{spec.display_name} declares no files to adopt")
    if mode not in ("managed", "path"):
        raise AdoptRefused("mode_not_supported", f"unknown mode {mode!r}")
    latest = _latest_row(session, spec.key)
    if latest is not None and latest.status == "installed":
        raise AdoptRefused("already_installed", "model is already installed")
    # A live job guards against a true race — the ROW status alone can't
    # be trusted (an interrupted download leaves "downloading" forever).
    from app.db.models import GenerationJob
    busy = session.execute(
        select(GenerationJob).where(
            GenerationJob.model_key == spec.key,
            GenerationJob.adapter_id.in_(
                ("ops.model.download", "ops.model.adopt")),
            GenerationJob.status.in_(("queued", "running")),
            GenerationJob.id != (job_id or ""),
        )
    ).scalars().first()
    if busy is not None:
        raise AdoptRefused(
            "in_flight", "another install is already running for this model")

    root = model_files.models_root(session, settings)
    dest_dir = model_files.model_dir(root, spec)

    # --- from here the attempt is tracked on an install row ---
    row = model_files.install_row(session, spec, root)
    session.flush()
    try:
        if mode == "managed":
            info = _adopt_managed(spec, dest_dir, cancel_check, progress)
        else:
            info = _adopt_path(spec, dest_dir, source_path or "",
                               cancel_check, progress)
    except Exception as exc:
        row.status = "failed"
        row.error = (getattr(exc, "detail", None) or str(exc)[:300]
                     or type(exc).__name__)
        session.flush()
        raise

    row.status = "installed"
    row.verified = True
    row.error = None
    row.byte_size = info["byte_size"]
    row.sha256 = info["sha256"]
    meta = dict(row.meta_json or {})
    meta["adoption"] = {
        "mode": mode,
        "provenance": info["provenance"],
        "verified_sha256": info["sha256"],
        "job_id": job_id,
    }
    row.meta_json = meta
    session.flush()
    model_artifacts.link_installs(session)
    session.flush()
    return {
        "model_key": spec.key, "adopted": True, "mode": mode,
        "copied": info["copied"], "provenance": info["provenance"],
        "byte_size": info["byte_size"], "sha256": info["sha256"],
        "install_id": row.id, "path": info["path"],
    }
