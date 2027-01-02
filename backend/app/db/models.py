"""Milestone-0 relational model.

Project scoping is the invariant: every project-owned row carries
project_id with a real foreign key. Contract tables
(approved_shot_manifests, render_cache_entries) exist so later
milestones extend them instead of bolting on competing stores.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (DDL, JSON, Boolean, CheckConstraint, DateTime, Float,
                        ForeignKey, Index, Integer, String, Text,
                        UniqueConstraint, event, text)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def new_id() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | archived
    template: Mapped[str] = mapped_column(String(40), default="blank")
    # M1 format/production fields (columns, queryable for dashboard filters)
    kind: Mapped[str] = mapped_column(String(40), default="movie")  # movie|short|scene|image
    aspect_ratio: Mapped[str] = mapped_column(String(12), default="16:9")
    width: Mapped[int] = mapped_column(Integer, default=1920)
    height: Mapped[int] = mapped_column(Integer, default=1080)
    fps_num: Mapped[int] = mapped_column(Integer, default=24)
    fps_den: Mapped[int] = mapped_column(Integer, default=1)
    style: Mapped[str] = mapped_column(String(80), default="none")
    storage_location_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_locations.id", ondelete="SET NULL"), nullable=True
    )
    backup_dir: Mapped[str | None] = mapped_column(Text, nullable=True)  # M1.1 project override
    settings_json: Mapped[dict] = mapped_column(JSON, default=dict)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ProjectRevision(Base):
    """Immutable per-commit revision record; project.revision mirrors latest."""

    __tablename__ = "project_revisions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    command_id: Mapped[str | None] = mapped_column(ForeignKey("creative_commands.id"), nullable=True)
    summary: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PromptDraft(Base):
    """One editable prompt draft per project (survives mode switches/restarts)."""

    __tablename__ = "prompt_drafts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), unique=True, index=True
    )
    text: Mapped[str] = mapped_column(Text, default="")
    scope: Mapped[str] = mapped_column(String(40), default="this_take")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class CreativeCommand(Base):
    __tablename__ = "creative_commands"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    origin: Mapped[str] = mapped_column(String(40), default="prompt_bar")  # prompt_bar|api|assistant|...
    command_type: Mapped[str] = mapped_column(String(80))
    scope: Mapped[str] = mapped_column(String(40), default="this_take")
    target_type: Mapped[str | None] = mapped_column(String(60), nullable=True)
    target_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    expected_revision: Mapped[int] = mapped_column(Integer, default=0)
    idempotency_key: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="committed")  # committed|undone|rejected
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CommandTransaction(Base):
    __tablename__ = "command_transactions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    command_id: Mapped[str] = mapped_column(ForeignKey("creative_commands.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    before_revision: Mapped[int] = mapped_column(Integer)
    after_revision: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="applied")
    # Before/after values needed for undo plus a human-readable diff summary.
    audit_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GenerationJob(Base):
    """Durable job record. Status is the source of truth for the engine and UI."""

    __tablename__ = "generation_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    # NULL for app-level jobs (model downloads/runtime installs) — those are
    # not project-scoped and broadcast WS events with project_id=null.
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    adapter_id: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(40), default="image")
    request_json: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    message: Mapped[str] = mapped_column(String(400), default="")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    resumable: Mapped[bool] = mapped_column(Boolean, default=True)
    output_asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id"), nullable=True)
    command_id: Mapped[str | None] = mapped_column(ForeignKey("creative_commands.id"), nullable=True)
    # M3: GPU the job was scheduled onto (None = CPU/not GPU-bound).
    gpu_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # A7: VRAM bytes this job reserved on gpu_index at claim time
    # (None = exclusive/unknown-footprint or non-GPU claim).
    reserved_vram_bytes: Mapped[int | None] = mapped_column(
        Integer, nullable=True)
    # M3: catalog key of the model this job used/downloaded (provenance).
    model_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    result_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # non-asset op outputs
    progress_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # bytes/ETA detail
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    # M4.0 recovery contracts: attempt counter (retries are distinct
    # attempts), local vs future remote execution, reconciliation flag set
    # when a restart finds the job mid-flight with unknown outcome.
    attempt_no: Mapped[int] = mapped_column(Integer, default=1)
    execution_scope: Mapped[str] = mapped_column(String(16), default="local")
    recovery_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class StorageLocation(Base):
    """A named filesystem root that can hold media blobs (CAS) and other
    project files. Locations are app-level (not project-scoped); projects
    choose one as their default ingest target. root_path may point at a
    drive that is currently offline — status reflects the last probe."""

    __tablename__ = "storage_locations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    label: Mapped[str] = mapped_column(String(120))
    root_path: Mapped[str] = mapped_column(Text)  # absolute; location-relative rel_path lives on files
    kind: Mapped[str] = mapped_column(String(20), default="local")  # local | removable
    status: Mapped[str] = mapped_column(String(20), default="online")  # online | offline | missing
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AssetFile(Base):
    """Content-addressed file blob registry. One row per unique blob per
    storage location; bytes are immutable once status='ready'. Multiple
    assets/versions (and duplicated projects) can reference the same blob —
    that is what makes duplication and backup dedupe cheap."""

    __tablename__ = "asset_files"

    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    storage_location_id: Mapped[str] = mapped_column(
        ForeignKey("storage_locations.id", ondelete="RESTRICT"), index=True
    )
    rel_path: Mapped[str] = mapped_column(Text)  # relative to location root, e.g. blobs/ab/<sha>
    byte_size: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="ready", index=True)  # pending | ready | missing
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Asset(Base):
    """File-backed project asset. Bytes live on disk, never in SQLite.
    `uri`/`sha256` remain as a convenience mirror of the current version
    (set on write); the CAS records below are authoritative."""

    __tablename__ = "assets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(240), default="")
    kind: Mapped[str] = mapped_column(String(40), default="image", index=True)  # image|video|audio|other
    origin: Mapped[str] = mapped_column(String(40), default="generated")  # generated|imported|shared
    scope: Mapped[str] = mapped_column(String(20), default="project", index=True)  # project | shared
    status: Mapped[str] = mapped_column(String(20), default="ready", index=True)  # ready | missing | deleted
    uri: Mapped[str] = mapped_column(Text, default="")  # location-relative path of current version
    sha256: Mapped[str] = mapped_column(String(64), default="")
    byte_size: Mapped[int] = mapped_column(Integer, default=0)
    current_version_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    provenance_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AssetVersion(Base):
    """Immutable version of an asset's bytes + media metadata."""

    __tablename__ = "asset_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    asset_id: Mapped[str] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"), index=True)
    version_no: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(ForeignKey("asset_files.sha256", ondelete="RESTRICT"), index=True)
    media_json: Mapped[dict] = mapped_column(JSON, default=dict)
    command_id: Mapped[str | None] = mapped_column(ForeignKey("creative_commands.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("asset_id", "version_no", name="uq_asset_version"),)


class MediaProxy(Base):
    """P-3 — lifecycle row for one derived source-proxy artifact.

    The proxy is an H.264/MP4 re-encode of one immutable asset version's
    first video stream, produced under a versioned contract by the
    bundled FFmpeg job (`ops.asset.proxy`). `fingerprint` is the
    deterministic derivation key (source sha256 + contract); uniqueness
    is per (project, source content, fingerprint). The produced bytes
    live in CAS like any blob — `proxy_sha256` points at `asset_files`,
    so identical outputs dedupe and cross-project reuse shares the blob,
    not the row.

    Proxies are regenerable derived data: rows ride backup manifests for
    metadata continuity but blobs never enter backup payloads — a
    restored row without bytes reads 'missing' and can be regenerated.
    They never appear in asset_versions, so export plans and backups
    only ever reference original media.
    """

    __tablename__ = "media_proxies"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    source_asset_id: Mapped[str] = mapped_column(
        ForeignKey("assets.id", ondelete="CASCADE"), index=True)
    # The asset_versions row it was generated from — recorded for audit;
    # content binding is via source_sha256 inside the fingerprint.
    source_version_id: Mapped[str | None] = mapped_column(
        String(36), nullable=True)
    source_sha256: Mapped[str] = mapped_column(String(64), index=True)
    profile: Mapped[str] = mapped_column(String(10))      # p540|p720|p1080
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    contract_json: Mapped[dict] = mapped_column(JSON, default=dict)
    # generating | ready | failed | stale
    status: Mapped[str] = mapped_column(String(20), default="generating", index=True)
    proxy_sha256: Mapped[str] = mapped_column(String(64), default="", index=True)
    byte_size: Mapped[int] = mapped_column(Integer, default=0)
    media_json: Mapped[dict] = mapped_column(JSON, default=dict)  # probe of proxy
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    job_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    __table_args__ = (
        UniqueConstraint("project_id", "source_sha256", "fingerprint",
                         name="uq_media_proxy"),
    )


class PreviewSegment(Base):
    """P-4 — lifecycle row for one rendered preview segment.

    The segment is an H.264/MP4 render of a committed timeline's bounded
    half-open global-frame interval, produced under a versioned contract
    by the bundled FFmpeg job (`ops.preview.render`) through the
    canonical `i5render/v1` engine. `fingerprint` is the deterministic
    derivation key (project + timeline + pinned EDL sha + interval +
    geometry + contract); uniqueness is per (project, timeline,
    fingerprint). The produced bytes live in CAS like any blob —
    `segment_sha256` points at `asset_files`, so identical outputs
    dedupe.

    Segments are regenerable derived data: like media_proxies rows
    they never enter backup manifests or packages — a restored project
    re-derives them on demand. They never appear in asset_versions, so
    export plans and backups only ever reference original media. A
    cached segment is derived media, not authoritative project content.
    """

    __tablename__ = "preview_segments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    timeline_id: Mapped[str] = mapped_column(
        ForeignKey("timelines.id", ondelete="CASCADE"), index=True)
    # The committed timeline state the segment pins (audit; content
    # binding is edl_sha256 inside the fingerprint).
    timeline_revision: Mapped[int] = mapped_column(Integer, default=0)
    edl_sha256: Mapped[str] = mapped_column(String(64))
    start_frame: Mapped[int] = mapped_column(Integer)
    end_frame: Mapped[int] = mapped_column(Integer)
    fps_num: Mapped[int] = mapped_column(Integer)
    fps_den: Mapped[int] = mapped_column(Integer)
    profile: Mapped[str] = mapped_column(String(10))      # p540|p720|p1080
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    contract_json: Mapped[dict] = mapped_column(JSON, default=dict)
    # generating | ready | failed | stale
    status: Mapped[str] = mapped_column(String(20), default="generating",
                                        index=True)
    segment_sha256: Mapped[str] = mapped_column(String(64), default="",
                                                index=True)
    byte_size: Mapped[int] = mapped_column(Integer, default=0)
    media_json: Mapped[dict] = mapped_column(JSON, default=dict)  # probe
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    job_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    __table_args__ = (
        UniqueConstraint("project_id", "timeline_id", "fingerprint",
                         name="uq_preview_segment"),
    )


class SharedAssetLink(Base):
    """Explicit, approved sharing of an asset into another project.
    mode='link' references the origin asset's blob; mode='copy' points at a
    new asset row in the consuming project. Created only via the
    asset.share/asset.link commands — this is the sanctioned cross-project
    channel; nothing else may read another project's rows."""

    __tablename__ = "shared_asset_links"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    asset_id: Mapped[str] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"), index=True)
    source_project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    mode: Mapped[str] = mapped_column(String(10), default="link")  # link | copy
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("project_id", "asset_id", name="uq_shared_link"),)


class Character(Base):
    __tablename__ = "characters"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text, default="")
    profile_json: Mapped[dict] = mapped_column(JSON, default=dict)  # appearance|personality|backstory|voice|notes
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | archived
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class World(Base):
    __tablename__ = "worlds"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text, default="")
    lore_json: Mapped[dict] = mapped_column(JSON, default=dict)  # tone|era|rules|aesthetic|notes
    status: Mapped[str] = mapped_column(String(20), default="active")
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Location(Base):
    __tablename__ = "locations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    world_id: Mapped[str | None] = mapped_column(ForeignKey("worlds.id", ondelete="SET NULL"), nullable=True)
    name: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text, default="")
    details_json: Mapped[dict] = mapped_column(JSON, default=dict)  # geography|mood|visual_refs|notes
    status: Mapped[str] = mapped_column(String(20), default="active")
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class EntityRevision(Base):
    """Immutable snapshot of a versioned entity at one revision. Written on
    every committed mutation; revert creates a NEW revision copying an old
    snapshot — history is never rewritten."""

    __tablename__ = "entity_revisions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    entity_type: Mapped[str] = mapped_column(String(30), index=True)  # character | world | location
    entity_id: Mapped[str] = mapped_column(String(36), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    snapshot_json: Mapped[dict] = mapped_column(JSON, default=dict)
    summary: Mapped[str] = mapped_column(Text, default="")
    command_id: Mapped[str | None] = mapped_column(ForeignKey("creative_commands.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("entity_type", "entity_id", "revision", name="uq_entity_rev"),)


class Scene(Base):
    """Ordered scene within a project. position is a dense int per project;
    reorder renumbers. Version history rides entity_revisions (entity_type
    'scene'); snapshots also embed the scene cast so revert restores it."""

    __tablename__ = "scenes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(240))
    description: Mapped[str] = mapped_column(Text, default="")
    intent: Mapped[str] = mapped_column(Text, default="")  # cinematic intent
    position: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | archived
    world_id: Mapped[str | None] = mapped_column(ForeignKey("worlds.id", ondelete="SET NULL"), nullable=True)
    location_id: Mapped[str | None] = mapped_column(ForeignKey("locations.id", ondelete="SET NULL"), nullable=True)
    continuity_json: Mapped[dict] = mapped_column(JSON, default=dict)  # structured continuity metadata
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SceneCharacter(Base):
    """Scene-level cast membership — which characters the scene involves."""

    __tablename__ = "scene_characters"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    scene_id: Mapped[str] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"), index=True)
    character_id: Mapped[str] = mapped_column(ForeignKey("characters.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    role: Mapped[str] = mapped_column(String(120), default="")  # lead|supporting|background|...
    notes_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("scene_id", "character_id", name="uq_scene_character"),)


class Shot(Base):
    """One storyboard shot inside a scene. position is dense per scene.
    prompt stays user-editable at all times — generation reads it later;
    editing it never requires regeneration."""

    __tablename__ = "shots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    scene_id: Mapped[str] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(240), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    intent: Mapped[str] = mapped_column(Text, default="")
    prompt: Mapped[str] = mapped_column(Text, default="")
    shot_type: Mapped[str] = mapped_column(String(30), default="medium")
    duration_sec: Mapped[float] = mapped_column(Float, default=0.0)
    position: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="active")
    location_id: Mapped[str | None] = mapped_column(ForeignKey("locations.id", ondelete="SET NULL"), nullable=True)
    thumbnail_asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="SET NULL"), nullable=True)
    # C4-B — generation bindings: the character reference set to apply
    # (membership stays on entity_assets; SET NULL on set archive/drop)
    # and the source image for img2img shot generation.
    reference_set_id: Mapped[str | None] = mapped_column(ForeignKey("reference_sets.id", ondelete="SET NULL"), nullable=True)
    source_asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="SET NULL"), nullable=True)
    continuity_json: Mapped[dict] = mapped_column(JSON, default=dict)
    # A2 — shot planning (camera/framing/notes); outside the A1
    # scaffold-managed set, so screenplay sync never overwrites it.
    planning_json: Mapped[dict] = mapped_column(JSON, default=dict)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ShotCharacter(Base):
    """One character's per-shot assignment — every field is independent
    of the character bible and of other cast rows (identity/appearance
    come from the linked character; everything else is shot-local)."""

    __tablename__ = "shot_characters"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    shot_id: Mapped[str] = mapped_column(ForeignKey("shots.id", ondelete="CASCADE"), index=True)
    character_id: Mapped[str] = mapped_column(ForeignKey("characters.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    wardrobe_variant: Mapped[str] = mapped_column(String(200), default="")
    blocking: Mapped[str] = mapped_column(Text, default="")          # position & movement
    expression: Mapped[str] = mapped_column(String(200), default="") # facial expression
    emotion: Mapped[str] = mapped_column(String(120), default="")    # emotional state
    action_instructions: Mapped[str] = mapped_column(Text, default="")
    dialogue: Mapped[str] = mapped_column(Text, default="")
    voice_override: Mapped[str] = mapped_column(String(200), default="")
    model_ref: Mapped[str] = mapped_column(String(200), default="")  # model association override
    lora_json: Mapped[list] = mapped_column(JSON, default=list)      # LoRA associations
    continuity_json: Mapped[dict] = mapped_column(JSON, default=dict)
    # Identity/reference asset IDs used for this shot's look (M2.1 schema v1).
    reference_ids_json: Mapped[list] = mapped_column(JSON, default=list)
    # Forward-compatible extension bag — schema fields we don't model yet and
    # legacy keys from older writers survive here instead of being dropped.
    ext_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    __table_args__ = (UniqueConstraint("shot_id", "character_id", name="uq_shot_character"),)


class Keyframe(Base):
    """A3 — a shot-associated keyframe: a planned still-image beat
    (start/end/reference/intermediate) with its own prompt, generation
    settings, continuity refs, and a mock-produced result asset.

    prompt stays user-authored at all times — the continuity-aware
    draft fills it only on explicit request (compose) and never
    overwrites an edited prompt."""

    __tablename__ = "keyframes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    shot_id: Mapped[str] = mapped_column(ForeignKey("shots.id", ondelete="CASCADE"), index=True)
    scene_id: Mapped[str | None] = mapped_column(ForeignKey("scenes.id", ondelete="SET NULL"), nullable=True)
    role: Mapped[str] = mapped_column(String(20), default="start")
    position: Mapped[int] = mapped_column(Integer, default=0)
    # Rational timeline-frame position within the shot (e.g. 96 frames at
    # 24000/1001 fps → frame 0..95); NULL when unpositioned.
    frame_num: Mapped[int | None] = mapped_column(Integer, nullable=True)
    frame_den: Mapped[int | None] = mapped_column(Integer, nullable=True)
    prompt: Mapped[str] = mapped_column(Text, default="")
    negative_prompt: Mapped[str] = mapped_column(Text, default="")
    # {seed, model_key, steps, cfg, width, height, sampler} — all optional
    settings_json: Mapped[dict] = mapped_column(JSON, default=dict)
    # {refs:[{kind,id}], notes} — same project-scoped ref vocabulary as
    # A2 planning.
    continuity_json: Mapped[dict] = mapped_column(JSON, default=dict)
    result_asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="SET NULL"), nullable=True)
    # Durable job producing the current result; history comes from the
    # jobs table (request_json.keyframe_id), not denormalized here.
    generate_job_id: Mapped[str | None] = mapped_column(ForeignKey("generation_jobs.id", ondelete="SET NULL"), nullable=True)
    # Provenance for how the prompt was produced (compose draft vs
    # user-authored) — the audit trail lives in entity_revisions.
    prompt_origin: Mapped[str] = mapped_column(String(20), default="user")
    status: Mapped[str] = mapped_column(String(20), default="active")
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class MotionClip(Base):
    """A4 — a shot-associated motion clip: keyframe-to-video beat
    joining optional start/end keyframes, a motion-aware prompt,
    camera movement/follow settings (same vocabulary as A2 planning),
    rational duration + fps, resolution, generation settings, and a
    mock-produced video result asset placeable on the timeline."""

    __tablename__ = "motion_clips"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    shot_id: Mapped[str] = mapped_column(ForeignKey("shots.id", ondelete="CASCADE"), index=True)
    scene_id: Mapped[str | None] = mapped_column(ForeignKey("scenes.id", ondelete="SET NULL"), nullable=True)
    start_keyframe_id: Mapped[str | None] = mapped_column(ForeignKey("keyframes.id", ondelete="SET NULL"), nullable=True)
    end_keyframe_id: Mapped[str | None] = mapped_column(ForeignKey("keyframes.id", ondelete="SET NULL"), nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    prompt: Mapped[str] = mapped_column(Text, default="")
    negative_prompt: Mapped[str] = mapped_column(Text, default="")
    # {instructions, intensity, temporal_consistency} — user-authored
    # motion direction; never silently overwritten.
    motion_json: Mapped[dict] = mapped_column(JSON, default=dict)
    # {movement, follow_mode, follow_targets, follow_params, framing,
    #  subject_placement} — same validated vocabulary as A2 planning.
    camera_json: Mapped[dict] = mapped_column(JSON, default=dict)
    # Frame-accurate: duration in frames at fps_num/fps_den.
    duration_frames: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fps_num: Mapped[int] = mapped_column(Integer, default=24)
    fps_den: Mapped[int] = mapped_column(Integer, default=1)
    width: Mapped[int] = mapped_column(Integer, default=512)
    height: Mapped[int] = mapped_column(Integer, default=512)
    model_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    seed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    settings_json: Mapped[dict] = mapped_column(JSON, default=dict)
    continuity_json: Mapped[dict] = mapped_column(JSON, default=dict)
    result_asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="SET NULL"), nullable=True)
    generate_job_id: Mapped[str | None] = mapped_column(ForeignKey("generation_jobs.id", ondelete="SET NULL"), nullable=True)
    prompt_origin: Mapped[str] = mapped_column(String(20), default="user")
    status: Mapped[str] = mapped_column(String(20), default="active")
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Screenplay(Base):
    """A1 — one screenplay document inside a project (multiple per
    project supported; position is dense per project). Version history
    rides entity_revisions (entity_type 'screenplay'); snapshots embed
    every scene + element so revert restores the whole document."""

    __tablename__ = "screenplays"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(240))
    description: Mapped[str] = mapped_column(Text, default="")
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)  # author, genre, draft label, …
    position: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | archived
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ScreenplayScene(Base):
    """A1 — one screenplay scene: heading + optional action beat +
    notes + ordered dialogue/action elements. `scene_id` links the
    screenplay scene to the storyboard Scene whose shots it scaffolds
    (SET NULL — unlinking never deletes storyboard work)."""

    __tablename__ = "screenplay_scenes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    screenplay_id: Mapped[str] = mapped_column(ForeignKey("screenplays.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    heading: Mapped[str] = mapped_column(String(300), default="")   # e.g. INT. DOCK — NIGHT
    action: Mapped[str] = mapped_column(Text, default="")           # scene-level action description
    notes: Mapped[str] = mapped_column(Text, default="")
    location_id: Mapped[str | None] = mapped_column(ForeignKey("locations.id", ondelete="SET NULL"), nullable=True)
    scene_id: Mapped[str | None] = mapped_column(ForeignKey("scenes.id", ondelete="SET NULL"), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ScreenplayElement(Base):
    """A1 — one ordered element inside a screenplay scene.
    kind: 'action' (interleaved action beat), 'dialogue' (character_id
    speaker + text + optional parenthetical), 'note'. Speaker is a
    reference to an existing project-scoped Character (SET NULL —
    deleting a character keeps the text, speaker becomes unresolved)."""

    __tablename__ = "screenplay_elements"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    screenplay_scene_id: Mapped[str] = mapped_column(ForeignKey("screenplay_scenes.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    kind: Mapped[str] = mapped_column(String(20), default="action")  # action | dialogue | note
    character_id: Mapped[str | None] = mapped_column(ForeignKey("characters.id", ondelete="SET NULL"), nullable=True)
    text: Mapped[str] = mapped_column(Text, default="")
    parenthetical: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class DialogueSegment(Base):
    """A5 — one speakable dialogue segment inside a project. Binds a
    screenplay scene (+ optional dialogue element) and/or a storyboard
    scene/shot to a Character speaker with text, delivery direction,
    voice-profile resolution (the Character's profile_json['voice']
    stays the identity-of-record — this row only references it plus
    optional per-segment overrides), language/pronunciation metadata,
    planned rational timing, generation settings, and the produced
    audio result asset placeable on an audio timeline lane.

    All FK links are SET NULL — unlinking a speaker/element/shot
    keeps the segment text with an unresolved-ref flag, never a
    silent delete."""

    __tablename__ = "dialogue_segments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    sp_scene_id: Mapped[str | None] = mapped_column(ForeignKey("screenplay_scenes.id", ondelete="SET NULL"), nullable=True, index=True)
    element_id: Mapped[str | None] = mapped_column(ForeignKey("screenplay_elements.id", ondelete="SET NULL"), nullable=True)
    scene_id: Mapped[str | None] = mapped_column(ForeignKey("scenes.id", ondelete="SET NULL"), nullable=True)
    shot_id: Mapped[str | None] = mapped_column(ForeignKey("shots.id", ondelete="SET NULL"), nullable=True, index=True)
    character_id: Mapped[str | None] = mapped_column(ForeignKey("characters.id", ondelete="SET NULL"), nullable=True, index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(Text, default="")
    # Delivery direction — the screenplay parenthetical's audio-side
    # counterpart ('whispered', 'urgent', …); user-authored.
    direction: Mapped[str] = mapped_column(Text, default="")
    # {profile_override, style, delivery, emotion} — overrides layered
    # on the speaker's character voice profile; never a duplicate
    # identity system.
    voice_json: Mapped[dict] = mapped_column(JSON, default=dict)
    language: Mapped[str] = mapped_column(String(20), default="en")
    # {hints: [{word, say_as}]} — pronunciation metadata for later
    # real-synthesis milestones; stored verbatim, never interpreted.
    pronunciation_json: Mapped[dict] = mapped_column(JSON, default=dict)
    # {start_frames, fps_num, fps_den, timeline_id, duration_s} —
    # planned rational timing; the TimelineClip row is the actual
    # placement record.
    timing_json: Mapped[dict] = mapped_column(JSON, default=dict)
    seed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    settings_json: Mapped[dict] = mapped_column(JSON, default=dict)
    result_asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="SET NULL"), nullable=True)
    generate_job_id: Mapped[str | None] = mapped_column(ForeignKey("generation_jobs.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active")
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AssemblyPlan(Base):
    """A6 — a deterministic first-cut proposal for one timeline:
    ordered scenes → shots → motion clips, dialogue, and shot-linked
    audio mapped onto lanes. The plan is a proposal, never a silent
    rewrite — `applied` only after an approved `assembly.apply`, and
    every item keeps its stable source association."""

    __tablename__ = "assembly_plans"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    timeline_id: Mapped[str] = mapped_column(ForeignKey("timelines.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200), default="First cut")
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft|applied
    # The computed proposal — ordered item descriptors + warnings +
    # conflicts + lane resolution, exactly as previewed.
    plan_json: Mapped[dict] = mapped_column(JSON, default=dict)
    # Source fingerprint at last compute: scene/shot ordering,
    # revisions, durations, motion-clip + dialogue results, linked
    # audio. `assembly.apply` refuses when sources drifted —
    # re-run assembly.plan for a fresh proposal.
    sources_json: Mapped[dict] = mapped_column(JSON, default=dict)
    # What the last apply created: {fingerprint, created_track_ids,
    # items: {item_key: {timeline_clip_id}}}. Re-applying the same
    # plan on an unchanged timeline is an audited no-op.
    applied_json: Mapped[dict] = mapped_column(JSON, default=dict)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AssemblyItem(Base):
    """A6 — one ordered first-cut row: a shot's selected motion clip,
    a dialogue line, or a shot-linked audio asset mapped onto a
    timeline span. Source refs SET NULL so an unlinked source keeps
    the review record — the item flags it instead of disappearing."""

    __tablename__ = "assembly_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    plan_id: Mapped[str] = mapped_column(ForeignKey("assembly_plans.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    # Stable identity across re-plans: '{kind}:{source_id}' — review
    # state and applied records survive plan recomputes.
    item_key: Mapped[str] = mapped_column(String(80), default="", index=True)
    kind: Mapped[str] = mapped_column(String(20), default="shot")  # shot|dialogue|audio
    scene_id: Mapped[str | None] = mapped_column(ForeignKey("scenes.id", ondelete="SET NULL"), nullable=True, index=True)
    shot_id: Mapped[str | None] = mapped_column(ForeignKey("shots.id", ondelete="SET NULL"), nullable=True, index=True)
    dialogue_id: Mapped[str | None] = mapped_column(ForeignKey("dialogue_segments.id", ondelete="SET NULL"), nullable=True)
    motion_clip_id: Mapped[str | None] = mapped_column(ForeignKey("motion_clips.id", ondelete="SET NULL"), nullable=True)
    asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="SET NULL"), nullable=True)
    track_id: Mapped[str | None] = mapped_column(ForeignKey("timeline_tracks.id", ondelete="SET NULL"), nullable=True)
    # The clip this item produced at apply — the stable shot→clip
    # association revision-impact analysis matches on.
    timeline_clip_id: Mapped[str | None] = mapped_column(ForeignKey("timeline_clips.id", ondelete="SET NULL"), nullable=True)
    start_frames: Mapped[int] = mapped_column(Integer, default=0)
    extent_frames: Mapped[int] = mapped_column(Integer, default=0)
    review_status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|approved|rejected|skipped
    notes: Mapped[str] = mapped_column(Text, default="")
    # {missing, conflicts[], warnings[], reason} — surfaced verbatim.
    flags_json: Mapped[dict] = mapped_column(JSON, default=dict)
    # The source signature this row was computed from — drift vs the
    # live source marks the item stale on the next plan compute.
    source_json: Mapped[dict] = mapped_column(JSON, default=dict)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ReferenceSet(Base):
    """C4-A — named grouping of a character's entity-asset reference
    links plus per-set identity guidance. Membership lives on
    entity_assets.set_id (links keep role/weight/ordering); this row
    only carries set identity: name, optional pinned seed, notes.

    A pinned seed is GENERATION GUIDANCE, not an identity guarantee —
    it is recorded in job provenance and fed to workflows that accept
    a seed parameter, and the UI must say so."""

    __tablename__ = "reference_sets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    character_id: Mapped[str] = mapped_column(ForeignKey("characters.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    seed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    position: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="active")
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class EntityAssetLink(Base):
    """Explicit link between a bible entity and a project asset —
    character reference images, identity plates, wardrobe refs, world
    style frames. This is the sanctioned entity↔asset channel; role
    says what the asset is FOR."""

    __tablename__ = "entity_assets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    entity_type: Mapped[str] = mapped_column(String(30), index=True)  # character | world | location
    entity_id: Mapped[str] = mapped_column(String(36), index=True)
    asset_id: Mapped[str] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"), index=True)
    # C4-A — optional membership in a named ReferenceSet. SET NULL keeps
    # the link as an ungrouped reference when its set is deleted.
    set_id: Mapped[str | None] = mapped_column(
        ForeignKey("reference_sets.id", ondelete="SET NULL"), nullable=True)
    role: Mapped[str] = mapped_column(String(30), default="reference")  # reference|identity|wardrobe|voice|style
    label: Mapped[str] = mapped_column(String(200), default="")
    position: Mapped[int] = mapped_column(Integer, default=0)
    # C3-D1 — optional guidance strength (0.0–2.0; NULL = provider
    # default). Honored only by models declaring editing.reference_weights.
    weight: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (
        UniqueConstraint("entity_type", "entity_id", "asset_id", "role", name="uq_entity_asset"),
    )


class BackupRun(Base):
    """One backup/export/restore/import operation against a project."""

    __tablename__ = "backup_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    project_name: Mapped[str] = mapped_column(String(200), default="")  # survives project deletion
    kind: Mapped[str] = mapped_column(String(20))  # backup | export | import | restore
    status: Mapped[str] = mapped_column(String(20), default="running", index=True)  # running | succeeded | failed | cancelled
    package_path: Mapped[str] = mapped_column(Text, default="")  # absolute path of .atomicpkg
    package_sha256: Mapped[str] = mapped_column(String(64), default="")
    byte_size: Mapped[int] = mapped_column(Integer, default=0)
    destination_dir: Mapped[str] = mapped_column(Text, default="")  # dir the package was written to
    bytes_total: Mapped[int] = mapped_column(Integer, default=0)  # expected payload size
    stats_json: Mapped[dict] = mapped_column(JSON, default=dict)  # entity/file counts, verified hashes
    job_id: Mapped[str | None] = mapped_column(ForeignKey("generation_jobs.id", ondelete="SET NULL"), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ApprovedShotManifest(Base):
    """Contract table (Phase 0 schema). Sealed manifests arrive with shot approvals."""

    __tablename__ = "approved_shot_manifests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    digest: Mapped[str] = mapped_column(String(64), index=True)
    manifest_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RenderCacheEntry(Base):
    """Contract table (Phase 0 schema). Content-addressed cache lands with generation."""

    __tablename__ = "render_cache_entries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    cache_key: Mapped[str] = mapped_column(String(128), index=True)
    asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("project_id", "cache_key", name="uq_cache_project_key"),)


class ModelInstall(Base):
    """An installed model on local storage. App-level (not project-scoped):
    models live under the configured models root, separate from project
    assets, and may be shared by every project. Status lifecycle:
    downloading → verifying → installed | failed; removal deletes the row's
    files and marks status='removed' (row kept for audit)."""

    __tablename__ = "model_installs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    model_key: Mapped[str] = mapped_column(String(80), index=True)  # catalog key, e.g. "sd15.fp16"
    adapter_id: Mapped[str] = mapped_column(String(80))             # inference adapter that serves it
    version: Mapped[str] = mapped_column(String(60), default="")
    status: Mapped[str] = mapped_column(String(20), default="downloading", index=True)
    install_root: Mapped[str] = mapped_column(Text, default="")     # absolute models root used at install time
    rel_dir: Mapped[str] = mapped_column(Text, default="")          # model_key-relative dir under root
    file_name: Mapped[str] = mapped_column(String(240), default="") # primary weight file
    byte_size: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64), default="")     # verified checksum when available
    verified: Mapped[bool] = mapped_column(Boolean, default=False)  # passed integrity check
    license: Mapped[str] = mapped_column(String(120), default="")
    meta_json: Mapped[dict] = mapped_column(JSON, default=dict)     # source url, etag, extra files
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class RuntimeInstall(Base):
    """An installed inference runtime binary (e.g. stable-diffusion.cpp).
    Kept separate from models: runtimes are small executables, models are
    large weights; they download and version independently."""

    __tablename__ = "runtime_installs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    runtime_key: Mapped[str] = mapped_column(String(80), index=True)  # e.g. "sdcpp"
    version: Mapped[str] = mapped_column(String(60), default="")
    status: Mapped[str] = mapped_column(String(20), default="downloading", index=True)
    install_dir: Mapped[str] = mapped_column(Text, default="")        # absolute dir containing binaries
    exe_path: Mapped[str] = mapped_column(Text, default="")           # main executable
    byte_size: Mapped[int] = mapped_column(Integer, default=0)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    meta_json: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ModelArtifact(Base):
    """U-1 — universal model/adapter registry row. READ-ONLY PROJECTION:
    catalog-seeded rows mirror `model_catalog`; `install_id` associates
    the authoritative `model_installs` row without copying its state.
    Three distinct identity layers: `artifact_id` (registry identity,
    e.g. "catalog:sd15.fp16"), `content_sha256` (content identity, full
    checksum of the primary file, NULL when undeclared), `install_id`
    (installation identity). `managed_by` marks the ownership boundary:
    "atomic" = under the models root; "external" = referenced in place
    and never modified by the app."""

    __tablename__ = "model_artifacts"

    artifact_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(200), default="")
    kind: Mapped[str] = mapped_column(String(20), default="model")      # model | adapter | auxiliary
    arch: Mapped[str] = mapped_column(String(40), default="unknown", index=True)
    family: Mapped[str] = mapped_column(String(40), default="")
    modality: Mapped[str] = mapped_column(String(20), default="image")
    fmt: Mapped[str] = mapped_column(String(30), default="unknown")
    role: Mapped[str] = mapped_column(String(60), default="")
    version: Mapped[str] = mapped_column(String(60), default="")
    source_type: Mapped[str] = mapped_column(String(20), default="catalog")   # catalog|import|discovered|trained
    managed_by: Mapped[str] = mapped_column(String(20), default="atomic")     # atomic | external
    uri: Mapped[str | None] = mapped_column(Text, nullable=True)              # resolved file location
    content_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    byte_size: Mapped[int] = mapped_column(Integer, default=0)
    license_json: Mapped[dict] = mapped_column(JSON, default=dict)
    support_tier: Mapped[str] = mapped_column(String(20), default="unknown", index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    tags_json: Mapped[list] = mapped_column(JSON, default=list)
    meta_json: Mapped[dict] = mapped_column(JSON, default=dict)        # source, files manifest, runtime_key, adapter_id
    install_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # U-2a — import provenance. source_uri is the user's absolute source
    # path (Text — arbitrary-length Windows paths incl. \\?\ extended
    # form); never copied into list views, job events, or audit payloads.
    source_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    imported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    import_report_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class CompatVerdict(Base):
    """U-4b — latest compatibility verdict for one (artifact, runtime)
    pair. Written ONLY by the serialized ops.model.compat_eval job —
    the API surface never writes verdicts synchronously.

    Axes are independent: a missing runtime never downgrades the
    architecture axis, and insufficient VRAM never downgrades it either.
    `level` is a domain summary (max of domain_levels_json), never a
    bare "verified" claim; V5 does not exist in U-4.
    """

    __tablename__ = "compat_verdicts"
    __table_args__ = (
        UniqueConstraint("artifact_id", "runtime_key",
                         name="uq_compat_artifact_runtime"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    artifact_id: Mapped[str] = mapped_column(
        String(120),
        ForeignKey("model_artifacts.artifact_id", ondelete="CASCADE"),
        index=True)
    runtime_key: Mapped[str] = mapped_column(String(80))
    arch_axis: Mapped[str] = mapped_column(String(20))          # supported|unsupported|unknown
    arch_confidence: Mapped[str | None] = mapped_column(String(20), nullable=True)
    runtime_axis: Mapped[str] = mapped_column(String(24))       # operational|installed_unverified|not_installed|planned|unknown
    hardware_axis: Mapped[str] = mapped_column(String(20))      # fits|limited|insufficient|unknown
    policy_axis: Mapped[str] = mapped_column(String(20))        # eligible|restricted|blocked
    level: Mapped[int] = mapped_column(Integer, default=0)      # ≤4 — V5 deferred
    domain_levels_json: Mapped[dict] = mapped_column(JSON, default=dict)
    overall: Mapped[str] = mapped_column(String(20), index=True)  # compatible|limited|blocked|incompatible|unknown
    blocking_axes_json: Mapped[list] = mapped_column(JSON, default=list)
    confidence: Mapped[str] = mapped_column(String(20), default="unknown")
    reasons_json: Mapped[list] = mapped_column(JSON, default=list)
    warnings_json: Mapped[list] = mapped_column(JSON, default=list)
    missing_json: Mapped[list] = mapped_column(JSON, default=list)
    hardware_limits_json: Mapped[list] = mapped_column(JSON, default=list)
    actions_json: Mapped[list] = mapped_column(JSON, default=list)
    # Point-in-time evaluation evidence (probe samples recorded, never
    # consulted for staleness — that is inputs_fingerprint's job).
    evidence_json: Mapped[dict] = mapped_column(JSON, default=dict)
    inputs_fingerprint: Mapped[str] = mapped_column(String(64), default="")
    ruleset_version: Mapped[str] = mapped_column(String(40), default="")
    job_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AppSetting(Base):
    """Durable app-level key/value settings (backup default dir, etc.).
    Not project-scoped — survives restarts and migrations."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value_json: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AuditEvent(Base):
    """Append-only project-scoped audit log for command/job lifecycle."""

    __tablename__ = "audit_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(60), index=True)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---------- C2.0b spend ledger ----------
# Financial rows are the DOCUMENTED EXCEPTION to the project_id-FK rule:
# spend history must survive `project.delete` (which cascades
# generation_jobs) and remain attributable. project_id / job_id /
# command_id / remote_job_id are therefore plain snapshot values —
# isolation is still enforced at the query layer (values are present and
# indexed). Internal link reservation_id stays a real FK because
# reservations are never deleted.
#
# Monetary authority is INTEGER micro-USD (1 USD = 1_000_000 µUSD).
# No floating-point arithmetic anywhere in admission or consumption.

class SpendBudget(Base):
    """A budget cap for one scope. project_id NULL = global (all cloud
    spend); set = per-project. Scope semantics live in domain/spend.py —
    day/month are UTC calendar periods, session is the app-run billing
    session stored on ledger rows. Edits are forward-only and never
    mutate open reservations."""

    __tablename__ = "spend_budgets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    scope: Mapped[str] = mapped_column(String(12))          # session|day|month|lifetime
    limit_micro: Mapped[int] = mapped_column(Integer)       # CHECK >= 0
    label: Mapped[str] = mapped_column(String(160), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    __table_args__ = (
        CheckConstraint("limit_micro >= 0", name="ck_budget_limit_nonneg"),
        CheckConstraint("scope IN ('session','day','month','lifetime')",
                        name="ck_budget_scope"),
    )


class SpendReservation(Base):
    """One budget hold per remote job. open → settled | released (terminal,
    trigger-locked). Ambiguous remote outcomes stay open — worst-case
    exposure is held until explicit reconciliation."""

    __tablename__ = "spend_reservations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(String(36), unique=True, index=True)   # snapshot
    command_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    project_id: Mapped[str] = mapped_column(String(36), index=True)
    provider_key: Mapped[str] = mapped_column(String(60))
    environment: Mapped[str] = mapped_column(String(12), default="live")       # live|simulated
    status: Mapped[str] = mapped_column(String(10), default="open", index=True)  # open|settled|released
    reserved_micro: Mapped[int] = mapped_column(Integer)    # CHECK >= 0 — ceiling of est, capped by max
    remote_job_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    day_key: Mapped[str] = mapped_column(String(10), index=True)   # YYYY-MM-DD UTC
    month_key: Mapped[str] = mapped_column(String(7), index=True)  # YYYY-MM UTC
    reconcile_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reconcile_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__ = (
        CheckConstraint("reserved_micro >= 0", name="ck_res_reserved_nonneg"),
        CheckConstraint("status IN ('open','settled','released')", name="ck_res_status"),
        CheckConstraint("environment IN ('live','simulated')", name="ck_res_env"),
        CheckConstraint("reconcile_count >= 0", name="ck_res_reconcile_nonneg"),
    )


class SpendCharge(Base):
    """Append-only settled/actual charges. Corrections are NEW rows with
    source='adjustment' (may be negative — refunds); everything else is
    nonnegative. usage_json carries counters only — never prompts or
    secrets. UPDATE/DELETE are trigger-aborted."""

    __tablename__ = "spend_charges"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    reservation_id: Mapped[str] = mapped_column(
        ForeignKey("spend_reservations.id"), index=True)
    job_id: Mapped[str] = mapped_column(String(36), index=True)
    project_id: Mapped[str] = mapped_column(String(36), index=True)
    provider_key: Mapped[str] = mapped_column(String(60))
    environment: Mapped[str] = mapped_column(String(12), default="live")
    source: Mapped[str] = mapped_column(String(20))         # provider_reported|estimate_at_settle|reconciled|simulated|adjustment
    micro: Mapped[int] = mapped_column(Integer)             # >=0 unless source='adjustment'
    overage_micro: Mapped[int] = mapped_column(Integer, default=0)  # charged above reserved
    usage_json: Mapped[dict] = mapped_column(JSON, default=dict)
    remote_job_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    day_key: Mapped[str] = mapped_column(String(10), index=True)
    month_key: Mapped[str] = mapped_column(String(7), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (
        CheckConstraint("environment IN ('live','simulated')", name="ck_chg_env"),
        CheckConstraint("source IN ('provider_reported','estimate_at_settle',"
                        "'reconciled','simulated','adjustment')", name="ck_chg_source"),
        # Refunds/credits are negative ONLY via explicit adjustment rows.
        CheckConstraint("micro >= 0 OR source = 'adjustment'",
                        name="ck_chg_micro_sign"),
        CheckConstraint("overage_micro >= 0", name="ck_chg_overage_nonneg"),
    )


# Consumption indexes — sums are always (environment, <period key>)
# filtered; keep them composite so every scope query is covered.
Index("ix_res_scope", SpendReservation.environment, SpendReservation.status,
      SpendReservation.project_id)
Index("ix_res_day", SpendReservation.environment, SpendReservation.status,
      SpendReservation.day_key)
Index("ix_res_month", SpendReservation.environment, SpendReservation.status,
      SpendReservation.month_key)
Index("ix_res_session", SpendReservation.environment, SpendReservation.status,
      SpendReservation.session_id)
Index("ix_chg_project", SpendCharge.environment, SpendCharge.project_id)
Index("ix_chg_day", SpendCharge.environment, SpendCharge.day_key)
Index("ix_chg_month", SpendCharge.environment, SpendCharge.month_key)
Index("ix_chg_session", SpendCharge.environment, SpendCharge.session_id)
# One spend budget per scope per target — NULL project_id (global) needs
# a separate partial unique since SQL NULLs never compare equal.
Index("uq_spend_budget_global", SpendBudget.scope, unique=True,
      sqlite_where=SpendBudget.project_id.is_(None))
Index("uq_spend_budget_project", SpendBudget.project_id, SpendBudget.scope,
      unique=True, sqlite_where=SpendBudget.project_id.isnot(None))
# Exactly ONE primary settlement charge per reservation, regardless of
# source — a simulated engine settle and a manual 'reconciled' settle
# can never both exist. Adjustment/refund rows are unrestricted.
Index("uq_chg_res_primary", SpendCharge.reservation_id, unique=True,
      sqlite_where=text("spend_charges.source <> 'adjustment'"))

# Hard DB-level guards (also emitted by migration 0008 for existing DBs):
# terminal reservation states never transition; charges are append-only.
for _tbl, _ddl in (
    (SpendReservation.__table__,
     "CREATE TRIGGER trg_spend_res_terminal BEFORE UPDATE ON spend_reservations"
     " WHEN OLD.status <> 'open' AND NEW.status <> OLD.status"
     " BEGIN SELECT RAISE(ABORT, 'settled/released reservations are terminal'); END"),
    (SpendCharge.__table__,
     "CREATE TRIGGER trg_spend_chg_no_update BEFORE UPDATE ON spend_charges"
     " BEGIN SELECT RAISE(ABORT, 'spend charges are append-only'); END"),
    (SpendCharge.__table__,
     "CREATE TRIGGER trg_spend_chg_no_delete BEFORE DELETE ON spend_charges"
     " BEGIN SELECT RAISE(ABORT, 'spend charges are append-only'); END"),
):
    event.listen(_tbl, "after_create", DDL(_ddl))


class Timeline(Base):
    """C5-A — project-scoped edit decision list. Clips ride
    timeline_clips (dense integer position); version history rides
    entity_revisions (entity_type 'timeline') with the clip list
    embedded in each snapshot.

    Timebase is a rational fps (fps_num/fps_den); clip trims are
    integer SOURCE frames — no float drift anywhere in the edit data.
    """

    __tablename__ = "timelines"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(240))
    description: Mapped[str] = mapped_column(Text, default="")
    fps_num: Mapped[int] = mapped_column(Integer, default=24)
    fps_den: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | archived
    revision: Mapped[int] = mapped_column(Integer, default=0)
    # N1-E — undo/redo stacks: [{rev, label}] pointers into
    # entity_revisions snapshots, managed transactionally by _touch.
    undo_stack_json: Mapped[list] = mapped_column(JSON, default=list)
    redo_stack_json: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class TimelineTrack(Base):
    """N1-A — one lane on a timeline. ``position`` is the stack order
    (0 = bottom, higher composites on top at export). ``visible`` and
    ``muted`` are render decisions — never clip mutations — and
    ``locked`` refuses clip edits on the lane at the command layer.

    ``kind`` is the lane vocabulary: ``video`` (composite lanes),
    ``audio`` (clip-embedded sound lanes — detached audio is N2), and
    ``overlay`` (titles/graphics; declared for future milestones, no
    render support yet)."""

    __tablename__ = "timeline_tracks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    timeline_id: Mapped[str] = mapped_column(ForeignKey("timelines.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="video")
    position: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(String(120), default="")
    visible: Mapped[bool] = mapped_column(Boolean, default=True)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    muted: Mapped[bool] = mapped_column(Boolean, default=False)
    # N2-C — lane-level mix controls. ``gain_db`` is decibels
    # (0 = unity; linear = 10**(gain_db/20) at mix time, N2-E).
    # ``solo`` participates in the solo set: when ≥1 lane is soloed,
    # non-soloed lanes are silent regardless of their own mute/gain.
    gain_db: Mapped[float] = mapped_column(Float, default=0.0)
    solo: Mapped[bool] = mapped_column(Boolean, default=False)
    # N3-A — per-track gain automation: a bounded keyframe list
    # [{id, at_tl_frames, gain_db}] sorted by position, keyed in
    # ABSOLUTE timeline frames (unlike clip automation's clip-local
    # offsets, so clip moves/trims never orphan lane keyframes).
    # Interp is the same vocabulary as clips: 'linear' (dB ramp) |
    # 'step' (hold). Applied once, inside the shared dB sum.
    automation_json: Mapped[str] = mapped_column(Text, default="[]")
    automation_interp: Mapped[str] = mapped_column(
        String(10), default="linear")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TimelineClip(Base):
    """Ordered, pinned reference to ONE asset version. The clip keeps
    source_version_id + source_sha256 + the source's frame geometry
    (src_frames/src_fps_*) captured at insert — later asset versions
    never move a clip's pins, and trims keep validating against the
    pinned geometry.

    UNIT CONTRACT (N2-A): the "frame" columns are SOURCE-UNIT indices
    whose meaning depends on the source kind — VIDEO source: video
    frames at src_fps_num/src_fps_den; AUDIO source: SAMPLES at
    src_fps_num=sample_rate/src_fps_den=1 (src_frames=total samples,
    in/out_frame=sample indices). ``start_frames`` is always integer
    TIMELINE frames at the timeline's rate — the only unit that is
    media-independent. All source→timeline conversion goes through
    clip_tl_extent/clip_duration_frac (exact Fraction math).

    N1-A — ``track_id`` places the clip on a lane and ``start_frames``
    is its integer timeline-time position (frames at the timeline's
    fps_num/fps_den). ``position`` remains as the dense within-track
    sequence index — legacy sequential timelines map exactly: position
    order ≡ start_frames order with contiguous packing."""

    __tablename__ = "timeline_clips"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    timeline_id: Mapped[str] = mapped_column(ForeignKey("timelines.id", ondelete="CASCADE"), index=True)
    track_id: Mapped[str | None] = mapped_column(ForeignKey("timeline_tracks.id", ondelete="SET NULL"), nullable=True, index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    start_frames: Mapped[int] = mapped_column(Integer, default=0)
    source_asset_id: Mapped[str] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    source_version_id: Mapped[str] = mapped_column(ForeignKey("asset_versions.id", ondelete="RESTRICT"))
    source_sha256: Mapped[str] = mapped_column(String(64))
    in_frame: Mapped[int] = mapped_column(Integer, default=0)   # source frames, inclusive
    out_frame: Mapped[int] = mapped_column(Integer)             # source frames, exclusive
    src_frames: Mapped[int] = mapped_column(Integer)            # source total frames at insert
    src_fps_num: Mapped[int] = mapped_column(Integer, default=24)
    src_fps_den: Mapped[int] = mapped_column(Integer, default=1)
    src_duration_s: Mapped[float] = mapped_column(Float, default=0.0)
    # N2-F — whether the pinned source carries an audio stream
    # (probed at insert; backfilled 0018). The preview engine uses
    # this to decide whether a video-lane clip contributes embedded
    # audio; export ignores it (it probes fresh).
    src_has_audio: Mapped[bool] = mapped_column(Boolean, default=True)
    # N2-C — per-clip gain in decibels (0 = unity). Effective gain =
    # clip × track in linear amplitude, i.e. the dB values sum.
    # Meaningful on audio-source clips; video clips keep 0.0.
    gain_db: Mapped[float] = mapped_column(Float, default=0.0)
    # N2-D — fades in SOURCE units (samples for audio clips, per the
    # N2-A unit contract); 0 = no fade. Curves: 'linear' |
    # 'equal_power'. ``automation_json`` is a bounded keyframe list
    # [{id, tl_frame, gain_db}] sorted by tl_frame (linear-in-dB
    # interpolation at N2-E render time).
    fade_in_units: Mapped[int] = mapped_column(Integer, default=0)
    fade_in_curve: Mapped[str] = mapped_column(String(20), default="linear")
    fade_out_units: Mapped[int] = mapped_column(Integer, default=0)
    fade_out_curve: Mapped[str] = mapped_column(String(20), default="linear")
    automation_json: Mapped[str] = mapped_column(Text, default="[]")
    # N2-F — keyframe interpolation: 'linear' (dB-ramp between
    # neighbors) or 'step' (hold value until the next point).
    automation_interp: Mapped[str] = mapped_column(
        String(10), default="linear")
    shot_id: Mapped[str | None] = mapped_column(ForeignKey("shots.id", ondelete="SET NULL"), nullable=True)
    scene_id: Mapped[str | None] = mapped_column(ForeignKey("scenes.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TimelineCrossfade(Base):
    """N2-D — explicit overlap record between two clips on the same
    audio lane. Lanes still refuse grid overlap; the window
    [tl_start, tl_start+tl_frames) borrows source HANDLES at render
    time (out-clip tail extension + in-clip head reach), so lane
    occupancy, ripple, and packing are unchanged. ``satisfied`` is a
    read-time flag — a record whose window no longer fits both clips
    is reported inert, never silently dropped."""

    __tablename__ = "timeline_crossfades"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    timeline_id: Mapped[str] = mapped_column(ForeignKey("timelines.id", ondelete="CASCADE"), index=True)
    out_clip_id: Mapped[str] = mapped_column(ForeignKey("timeline_clips.id", ondelete="CASCADE"), index=True)
    in_clip_id: Mapped[str] = mapped_column(ForeignKey("timeline_clips.id", ondelete="CASCADE"), index=True)
    tl_start: Mapped[int] = mapped_column(Integer)
    tl_frames: Mapped[int] = mapped_column(Integer)
    curve: Mapped[str] = mapped_column(String(20), default="equal_power")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AnimChannel(Base):
    """AVEP-1-I2 — durable animation channel for one timeline clip.

    One row = one animated (or statically overridden) transform
    parameter on one clip; the canonical parameter registry and all
    evaluation semantics live in ``app.domain.animation`` (the I1
    contract layer) — this table is storage only. ``keys_json`` is the
    canonical JSON keyframe list ``[{id, frame, value, interp,
    curve?}]`` with stable per-key identities.

    ``origin_tl_frames`` is the channel coordinate origin expressed in
    clip-local timeline frames: channel frame 0 sits at clip-local
    frame ``origin_tl_frames`` (negative = the animation origin
    precedes the clip's own start — the right fragment of a split
    inherits the original coordinate space with a negative origin, so
    stored keyframes are never rewritten). Meaningful for the
    ``clip_local`` time domain; ``source_content`` keys are anchored
    to absolute source frames via the clip's in_frame and keep 0.
    """

    __tablename__ = "anim_channels"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    clip_id: Mapped[str] = mapped_column(ForeignKey("timeline_clips.id", ondelete="CASCADE"), index=True)
    param: Mapped[str] = mapped_column(String(40))
    time_domain: Mapped[str] = mapped_column(String(20), default="clip_local")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    static_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    origin_tl_frames: Mapped[int] = mapped_column(Integer, default=0)
    keys_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("clip_id", "param", name="uq_anim_channel"),)


class AnimPreset(Base):
    """AVEP-2-I4 — durable user animation preset definition.

    One row = one user-saved ``atomic-anim-preset/v1`` definition.
    Built-in presets are NOT rows — they live in the immutable code
    registry (``app.domain.anim_presets.BUILTINS``) and are reported
    alongside rows by the library endpoint. ``project_id`` NULL means
    the shared scope (visible to every project on this install, never
    project-owned, never packaged); a project id scopes the row to
    that project (cascade-delete, duplication, backup round-trip).

    ``template_json`` is the canonical template: {duration, channels,
    params, compatibility} — the definition minus row identity. Key
    offsets are template-relative frames at the declared template fps;
    identity fields of source capture live only in provenance_json.
    ``revision`` bumps on every metadata/template change — governed
    commands pin it so a stale library view refuses rather than
    overwriting."""

    __tablename__ = "anim_presets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    scope: Mapped[str] = mapped_column(String(10), default="project",
                                       index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(40), default="general")
    schema_version: Mapped[int] = mapped_column(Integer, default=1)
    template_json: Mapped[str] = mapped_column(Text, default="{}")
    provenance_json: Mapped[str] = mapped_column(Text, default="{}")
    favorite: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SpatialPath(Base):
    """AVEP-3-I1 — reusable ``spatialpath/v1`` path geometry.

    One row = one versioned path document (ordered named nodes joined
    by linear/cubic segments, open or closed) stored canonically in
    ``geometry_json``. Project-scoped, independently revisioned (own
    counter + ``entity_revisions`` trail) — paths are project entities,
    NOT timeline elements, so they do not ride the timeline undo stack.
    Clip duplication SHARES the row (geometry is reusable); path
    duplication copies the document under a new identity."""

    __tablename__ = "spatial_paths"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    contract: Mapped[str] = mapped_column(String(30), default="spatialpath/v1")
    closed: Mapped[bool] = mapped_column(Boolean, default=False)
    geometry_json: Mapped[str] = mapped_column(Text, default="{}")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SpatialBinding(Base):
    """AVEP-3-I1 — ``spatialbind/v1`` per-clip spatial motion binding.

    One row per clip (unique ``clip_id``): which path, enabled flag,
    progress mode (parametric|distance), direction, tangent
    orientation, the progress-channel time domain / origin, static
    progress, and ``keys_json`` — the canonical keyframe list with
    stable per-key identities, evaluated through the animation
    contract's channel machinery on the [0,1] progress domain.
    Bindings are clip-scoped timeline state: they ride the timeline
    snapshot/undo stack and clip lifecycle exactly like
    ``anim_channels``. ``path_id`` is RESTRICT so a bound path cannot
    be deleted out from under a binding."""

    __tablename__ = "spatial_bindings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    clip_id: Mapped[str] = mapped_column(ForeignKey("timeline_clips.id", ondelete="CASCADE"), unique=True)
    path_id: Mapped[str] = mapped_column(ForeignKey("spatial_paths.id", ondelete="RESTRICT"), index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    mode: Mapped[str] = mapped_column(String(20), default="parametric")
    direction: Mapped[str] = mapped_column(String(10), default="forward")
    orientation: Mapped[str] = mapped_column(String(10), default="none")
    orientation_offset_deg: Mapped[float] = mapped_column(Float, default=0.0)
    time_domain: Mapped[str] = mapped_column(String(20), default="clip_local")
    origin_tl_frames: Mapped[int] = mapped_column(Integer, default=0)
    static_progress: Mapped[float | None] = mapped_column(Float, nullable=True)
    keys_json: Mapped[str] = mapped_column(Text, default="[]")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CompositeLayer(Base):
    """AVEP-4-I5 — ``composite/v1`` per-clip compositing state.

    One row per clip (unique ``clip_id``): committed enabled flag,
    blend mode, composite-property lock (committed edit protection —
    render-inert by contract) and ``matte_json`` — the track-matte
    binding ``{"mode", "source_clip_id"}``. The matte source is a
    plain clip identity, no FK — a deleted or absent source is a
    declared evaluation/admission state (typed refusal), never a
    referential violation, exactly like trackcamera target
    identities. Rows are clip-scoped timeline state: they ride the
    timeline snapshot/undo stack and clip lifecycle exactly like
    ``spatial_bindings``."""

    __tablename__ = "composite_layers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    clip_id: Mapped[str] = mapped_column(ForeignKey("timeline_clips.id", ondelete="CASCADE"), unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    blend_mode: Mapped[str] = mapped_column(String(20), default="normal")
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    matte_json: Mapped[str] = mapped_column(Text, default="{}")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SpatialTemplate(Base):
    """AVEP-3-I2 — durable user spatial path template definition.

    One row = one user-captured ``spatialtemplate/v1`` definition —
    unit-box-normalized path geometry plus optional guided defaults —
    the DURABLE creative-asset counterpart of the editor's local
    presentation draft store. Built-in recipes are NOT rows — they
    live in the frontend code registry. ``project_id`` NULL means the
    shared scope (visible to every project on this install, never
    project-owned, never packaged); a project id scopes the row to
    that project (cascade-delete, duplication, backup round-trip).

    ``template_json`` is the canonical template document;
    ``provenance_json`` carries capture attribution (source path id
    etc.) as historical reference, not live FKs. ``revision`` bumps on
    every change — governed commands pin it so a stale library view
    refuses rather than overwriting."""

    __tablename__ = "spatial_templates"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    scope: Mapped[str] = mapped_column(String(10), default="project",
                                       index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    schema_version: Mapped[int] = mapped_column(Integer, default=1)
    template_json: Mapped[str] = mapped_column(Text, default="{}")
    provenance_json: Mapped[str] = mapped_column(Text, default="{}")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Camera(Base):
    """AVEP-3-I3 — canonical virtual camera (``cameraspec/v1``).

    One row = one versioned camera definition: the six channel-keyed
    scalar parameters (framing-center offset cx/cy, zoom, roll, pivot
    anchor) plus an optional embedded motion-path binding
    (``spatialbind/v1`` field shape), stored canonically in
    ``spec_json``. Project-scoped, independently revisioned (own
    counter + ``entity_revisions`` trail) — cameras are project
    entities, NOT timeline elements; shot activation lives on
    ``camera_assignments`` which rides the timeline snapshot. Row-level
    ``enabled`` is the master switch: a disabled camera resolves as
    neutral wherever it is referenced. Deletion is RESTRICTed while an
    assignment references the camera."""

    __tablename__ = "cameras"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    contract: Mapped[str] = mapped_column(String(30), default="cameraspec/v1")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    spec_json: Mapped[str] = mapped_column(Text, default="{}")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CameraFollow(Base):
    """AVEP-3-I4 — canonical camera-follow configuration
    (``camerafollow/v1``).

    One row binds one camera to one versioned deterministic
    camera-follow configuration — stable identity, own revision
    counter + ``entity_revisions`` trail; a project entity like the
    camera itself (not timeline state). ``camera_id`` is UNIQUE +
    RESTRICT: a follow is never silently rebound and a followed
    camera is never deleted out from under its configuration. Follow
    targets are authored timeline-clip identities inside the spec —
    resolution is deterministic (a foreign/deleted/out-of-range
    target is unavailable, never silently reassigned)."""

    __tablename__ = "camera_follows"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    camera_id: Mapped[str] = mapped_column(ForeignKey("cameras.id", ondelete="RESTRICT"), unique=True, index=True)
    contract: Mapped[str] = mapped_column(String(30), default="camerafollow/v1")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    spec_json: Mapped[str] = mapped_column(Text, default="{}")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TrackingCameraBinding(Base):
    """AVEP-4-I3 — canonical tracking-camera binding
    (``trackcamera/v1``).

    One row binds one camera to one versioned deterministic
    tracking-assisted camera configuration — stable identity, own
    revision counter + ``entity_revisions`` trail; a project entity
    like the camera itself (not timeline state). ``camera_id`` is
    UNIQUE + RESTRICT: a binding is never silently rebound and a
    tracked camera is never deleted out from under its configuration.
    ``timeline_id`` is an optional scoping association (SET NULL —
    deleting the timeline never silently re-scopes the binding).
    Targets are canonical ``atomic-track/v1`` identities (+ the clips
    they observe) inside the spec document — resolution is
    deterministic (a foreign/deleted/out-of-scope target is
    unavailable, never silently reassigned). Mutually exclusive with
    an enabled ``camerafollow/v1`` on the same camera — at most one
    automatic camera-motion contribution composes at once."""

    __tablename__ = "tracking_camera_bindings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    camera_id: Mapped[str] = mapped_column(ForeignKey("cameras.id", ondelete="RESTRICT"), unique=True, index=True)
    timeline_id: Mapped[str | None] = mapped_column(ForeignKey("timelines.id", ondelete="SET NULL"), nullable=True, index=True)
    contract: Mapped[str] = mapped_column(String(30), default="trackcamera/v1")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    spec_json: Mapped[str] = mapped_column(Text, default="{}")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CameraAssignment(Base):
    """AVEP-3-I3 — shot-level camera activation for one timeline.

    One row maps one ``shots.id`` (or the timeline-wide fallback, NULL
    ``shot_id``) to one camera on one timeline. Timeline-scoped state:
    assignments ride the timeline snapshot/undo stack and die with the
    timeline (CASCADE). ``camera_id`` is RESTRICT so an assigned camera
    cannot be deleted out from under a shot; ``shot_id`` CASCADEs —
    deleting the shot removes the now-dormant mapping. Shot-scope rows
    are unique per (timeline, shot); the single timeline-default row
    (``shot_id`` NULL) is enforced by the store because SQL NULL never
    participates in uniqueness."""

    __tablename__ = "camera_assignments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    timeline_id: Mapped[str] = mapped_column(ForeignKey("timelines.id", ondelete="CASCADE"), index=True)
    shot_id: Mapped[str | None] = mapped_column(ForeignKey("shots.id", ondelete="CASCADE"), nullable=True, index=True)
    camera_id: Mapped[str] = mapped_column(ForeignKey("cameras.id", ondelete="RESTRICT"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("timeline_id", "shot_id",
                                       name="uq_camera_assignment"),)


class TrackingTrack(Base):
    """AVEP-4-I1 — canonical tracked target (``atomic-track/v1``).

    One row = one tracked target bound to a pinned source asset: the
    contract metadata (kind/method/anchor/source geometry) lives in
    ``spec_json``; per-frame state lives in ``tracking_observations``
    (CASCADE — observations die with their track). ``source_asset_id``
    is RESTRICT so a tracked asset cannot be deleted out from under
    its measurements; ``timeline_id``/``clip_id`` are optional
    associations (SET NULL/CASCADE — clip deletion never rewrites
    source-frame observations, it just drops the association).
    Row-level ``enabled`` is the master switch (created disabled —
    governed enable is a separate op); own revision counter +
    ``entity_revisions`` trail (entity_type 'tracking_track')."""

    __tablename__ = "tracking_tracks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    timeline_id: Mapped[str | None] = mapped_column(ForeignKey("timelines.id", ondelete="SET NULL"), nullable=True, index=True)
    clip_id: Mapped[str | None] = mapped_column(ForeignKey("timeline_clips.id", ondelete="SET NULL"), nullable=True, index=True)
    source_asset_id: Mapped[str] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"), index=True)
    contract: Mapped[str] = mapped_column(String(30), default="atomic-track/v1")
    kind: Mapped[str] = mapped_column(String(10), default="point")  # point | rect
    name: Mapped[str] = mapped_column(String(120), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    spec_json: Mapped[str] = mapped_column(Text, default="{}")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    observations: Mapped[list["TrackingObservation"]] = relationship(
        cascade="all, delete-orphan")


class TrackingObservation(Base):
    """AVEP-4-I1 — one per-frame observation row for a tracked target.

    ``frame`` is the absolute SOURCE-frame index (never timeline or
    wall time); ``kind`` is the explicit observation vocabulary
    (observed/corrected/interpolated/predicted/occluded/lost/
    unavailable); ``geom_json`` carries the source-pixel geometry
    (point or rect) or a hint for absent positions; ``provenance_json``
    records auto/manual/derived origin (+job_id/correction linkage).
    At most one row per (track, frame, kind) — a manual corrected row
    coexists with the automatic row it supersedes and wins at eval."""

    __tablename__ = "tracking_observations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    track_id: Mapped[str] = mapped_column(ForeignKey("tracking_tracks.id", ondelete="CASCADE"), index=True)
    frame: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(14))
    visible: Mapped[bool] = mapped_column(Boolean, default=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    geom_json: Mapped[str] = mapped_column(Text, default="{}")
    provenance_json: Mapped[str] = mapped_column(Text, default="{}")
    correction_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("track_id", "frame", "kind",
                                       name="uq_track_obs"),)


class Mask(Base):
    """AVEP-4-I2 — one ordered mask row on a timeline clip.

    ``spec_json`` holds the full ``maskshape/v1`` member document
    (geometry + maskanim/v1 keyframes + maskbind/v1 binding); the
    ordered stack for a clip is its rows by ``position``. Clip-scoped
    by construction — clip deletion cascades its stack; ``track_id``
    lives inside the binding spec (a *reference*, not ownership) and
    is remapped on project duplication like every other document
    reference. ``revision`` is the per-entity optimistic-concurrency
    pin, with the same entity_revisions trail as tracks."""

    __tablename__ = "mask_masks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    clip_id: Mapped[str] = mapped_column(ForeignKey("timeline_clips.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(String(120), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    spec_json: Mapped[str] = mapped_column(Text, default="{}")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DiscoveryRoot(Base):
    """U-3 — a user-approved directory the model scanner may enumerate.

    `canonical_path` (normcase + resolved, component-aware) is the
    identity — `root_id` derives from it so re-adding the same path
    resurfaces the same row with its history. Removal is soft-archive
    only (`archived_at`): candidates and provenance are never erased
    and no model file is ever touched by root lifecycle changes."""

    __tablename__ = "discovery_roots"

    root_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    canonical_path: Mapped[str] = mapped_column(Text, unique=True)
    display_path: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    max_depth: Mapped[int] = mapped_column(Integer, default=4)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Per-root outcome of the LAST scan job that reached this root —
    # absence evidence only when last_scan_job_id == that scan's job.
    last_scan_job_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("generation_jobs.id", ondelete="SET NULL"),
        nullable=True)
    last_scan_outcome: Mapped[str | None] = mapped_column(String(20), nullable=True)  # complete|truncated|refused
    last_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    last_scan_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_entries_seen: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_candidates: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_detail_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class DiscoveryCandidate(Base):
    """U-3 — an unverified file observed inside an approved root.

    Identity is `resolved_path` (canonical absolute path — detail
    endpoint only). `presence` (filesystem observation) is orthogonal
    to `linked_artifact_id` (registration state); an import links the
    candidate but scans can never unlink it."""

    __tablename__ = "discovery_candidates"

    candidate_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    resolved_path: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(String(400), default="")
    fmt_guess: Mapped[str] = mapped_column(String(30), default="unknown")
    byte_size: Mapped[int] = mapped_column(Integer, default=0)
    mtime_ns: Mapped[int] = mapped_column(Integer, default=0)          # scan-time snapshot
    root_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("discovery_roots.root_id", ondelete="CASCADE"),
        index=True)
    presence: Mapped[str] = mapped_column(String(12), default="present", index=True)  # present|absent
    seen_count: Mapped[int] = mapped_column(Integer, default=1)         # distinct jobs observing it
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_scan_job_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    linked_artifact_id: Mapped[str | None] = mapped_column(
        String(120), ForeignKey("model_artifacts.artifact_id", ondelete="SET NULL"),
        nullable=True, index=True)
    linked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    meta_json: Mapped[dict] = mapped_column(JSON, default=dict)


project_children = relationship  # silence unused-import linters for future relationships
